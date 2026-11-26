"""Readback for one native movement request."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re

from civ_mcp.lua._helpers import native_game_identity, native_integer
from civ_mcp.lua.units import parse_blocked_diagnostic


@dataclass(frozen=True)
class MovementEvidence:
    unit_id: int
    owner: int
    identity: tuple[str, int]
    turn: int
    token: str
    target: tuple[int, int]

    def invalidates_scope(self, rows: list[str]) -> bool:
        # Native callbacks can observe an identity change between Python probes.
        return f"MOVE_SCOPE_INVALID|{self.token}" in rows

    def confirm(self, rows: list[str], receipt: str) -> str | None:
        match = re.search(r"\|from:(-?\d+),(-?\d+)", receipt)
        origin_from_receipt = (int(match[1]), int(match[2])) if match else None
        for line in rows:
            if not line.startswith("POS|") or "GONE" in line:
                continue
            fields = line.split("|")
            if len(fields) < 3:
                continue
            x, y = int(fields[1]), int(fields[2])
            meta = dict(field.split(":", 1) for field in fields[3:] if ":" in field)
            moves = float(meta["moves"]) if "moves" in meta else None
            busy = meta.get("busy", "unknown")
            target = self.target
            origin = origin_from_receipt
            # The pre-submission record survives a lost acknowledgement;
            # never install a listener retrospectively to fill that gap.
            witness = self._move_witness(rows, meta)
            interrupted = self._interrupted_move_witness(rows, meta)
            if origin is None and witness is not None:
                origin = witness[0]
            if origin is None and interrupted is not None:
                origin = interrupted[0]
            suffix = f"|now_at:{x},{y}"
            if origin:
                suffix += f"|(moved dx:{x-origin[0]:+d} dy:{y-origin[1]:+d})"
            suffix += _move_observation_suffix(meta)
            if (x, y) == target and busy == "false":
                return receipt + suffix
            if moves is not None and moves <= 0 and busy == "false":
                return receipt + suffix + "|STOPPED_MID_PATH (moves exhausted)"
            # Civ6's effective movement and ZOC facts can stop a segment
            # while ordinary moves remain. Path-preview turn labels alone
            # do not prove completion; missing native facts stay unknown.
            movement_moves = float(meta["movement_moves"]) if "movement_moves" in meta else None
            native_stop = None
            if movement_moves is not None and movement_moves <= 0:
                native_stop = "native movement exhausted"
            elif meta.get("zoc") == "true":
                native_stop = "entered zone of control"
            if origin is not None and (x, y) != origin and busy == "false" and native_stop:
                return receipt + suffix + f"|STOPPED_MID_PATH ({native_stop})"
            queued = [row for row in rows if row.startswith("QUEUED_TARGET|")]
            # 控制区内再次移动可能原地结束本段；仅凭控制区或队列不能确认。
            # 要求原请求的完整身份事件、原位置和目标队列同时匹配。
            if (witness is not None and witness[1] and witness[0] == origin
                    and origin is not None and (x, y) == origin and (x, y) != target
                    and busy == "false" and meta.get("zoc") == "true"
                    and moves is not None and moves > 0
                    and queued == [f"QUEUED_TARGET|{target[0]}|{target[1]}"]):
                return (receipt + suffix
                        + "|BLOCKED (native segment complete in zone of control; no displacement)"
                        + "|" + "|".join(witness[2]))
            # A native MOVE_TO can move, then clear its path without a
            # SegmentComplete event. Report interruption, not arrival.
            if (interrupted is not None and interrupted == (origin, (x, y))
                    and origin is not None and (x, y) != origin and (x, y) != target
                    and busy == "false" and moves is not None and moves > 0 and not queued):
                return (receipt + suffix
                        + "|PATH_INTERRUPTED (native move cleared)")
            # Completion belongs to the submitted segment. A new path
            # may backtrack or disappear after units block its route;
            # its turn labels cannot invalidate the native event.
            # Keep the full request identity and queued target checks.
            if (witness is not None and witness[1] and witness[0] == origin
                    and len(queued) == 1
                    and origin is not None and (x, y) != origin and busy == "false"
                    and moves is not None and moves > 0
                    and queued[0] == f"QUEUED_TARGET|{target[0]}|{target[1]}"):
                return (receipt + suffix
                        + "|STOPPED_MID_PATH (native segment complete)"
                        + "|" + "|".join(witness[2]))
            impassable = any(line.startswith(("DIAG|MOUNTAIN|", "DIAG|IMPASSABLE|")) for line in rows)
            if (x, y) == origin and busy == "false" and impassable:
                return receipt + suffix + f"|BLOCKED ({parse_blocked_diagnostic(rows)})"
        return None

    def _interrupted_move_witness(
        self, rows: list[str], meta: dict[str, str],
    ) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """Only the request-bound native event chain proves a cleared partial move."""
        records = [row.split("|") for row in rows if row.startswith("MOVE_INTERRUPTED|")]
        if len(records) != 1 or len(records[0]) != 17:
            return None
        row = records[0]
        try:
            identifier = native_integer(row[3], minimum=0)
            if (row[1] != self.token
                    or row[2] != str(self.owner) or row[2] != meta.get("owner") or row[3] != meta.get("id")
                    or identifier % 65536 != self.unit_id % 65536
                    or self.unit_id >= 65536 and identifier != self.unit_id
                    or native_game_identity(row[4], row[5]) != self.identity
                    or native_integer(row[6], minimum=0) != self.turn
                    or tuple(native_integer(v, minimum=0) for v in row[9:11]) != self.target
                    or row[13:] != ["entered:true", "returned:true", "chain:CLEARED", "queue:nil"]):
                return None
            origin = tuple(native_integer(v, minimum=0) for v in row[7:9])
            position = tuple(native_integer(v, minimum=0) for v in row[11:13])
            return origin, position
        except ValueError:
            return None

    def _move_witness(self, rows: list[str], meta: dict[str, str]) -> tuple[tuple[int, int], bool, list[str]] | None:
        """Validate the native request record, including the full runtime ID."""
        records = [row.split("|") for row in rows if row.startswith("MOVE_WITNESS|")]
        if len(records) != 1 or len(records[0]) != 14:
            return None
        row = records[0]
        try:
            identity = (row[4].replace("CIVILIZATION_", "").lower(), int(row[5]))
            if (row[1] != self.token
                    or row[2] != str(self.owner) or row[2] != meta.get("owner")
                    or row[3] != meta.get("id")
                    or int(row[3]) % 65536 != self.unit_id % 65536
                    or identity != self.identity or int(row[6]) != self.turn
                    or tuple(map(int, row[9:11])) != self.target
                    or row[11] not in ("true", "false")):
                return None
            return (int(row[7]), int(row[8])), row[11] == "true", row[12:14]
        except ValueError:
            return None


def _move_observation_suffix(meta: dict[str, str]) -> str:
    """Display the existing POS observation; this never grants action eligibility."""
    def number(key):
        try:
            value = float(meta[key])
            return f"{value:g}" if math.isfinite(value) else "unknown"
        except (KeyError, ValueError):
            return "unknown"

    zoc = meta.get("zoc")
    return (f"|moves_remaining:{number('moves')}"
            f"|movement_moves_remaining:{number('movement_moves')}"
            f"|zoc:{zoc if zoc in {'true', 'false'} else 'unknown'}")
