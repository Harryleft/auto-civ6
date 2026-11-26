"""Readback for one native combat request."""

from __future__ import annotations

from dataclasses import dataclass
import re

from civ_mcp.lua.siege import parse_city_attack


@dataclass(frozen=True)
class CombatEvidence:
    entity: tuple[str, int]
    owner: int
    identity: tuple[str, int]
    turn: int
    target: tuple[int, int]
    city_token: str | None
    siege_token: str | None

    def confirm(self, rows: list[str], receipt: str) -> str | None:
        pre_hp = _extract_pre_hp(receipt)
        metadata_before = {}
        for name in ("target_owner", "target_id", "attacks_before", "civilian_entry",
                     "origin_x", "origin_y", "moves_before"):
            match = re.search(rf"\|{name}:(\d+)", receipt)
            if match:
                metadata_before[name] = int(match[1])
        if receipt.startswith("UNIT_CITY_ATTACK_REQUESTED|") or any(
                row.startswith(("UNIT_CITY_ATTACK_OBSERVED|", "UNIT_CITY_ATTACK_CONFIRMED|"))
                for row in rows):
            return parse_city_attack(rows, self.entity[1], self.siege_token) if self.siege_token else None
        target_line = None
        for line in rows:
            if not line.startswith("UNIT|"):
                continue
            fields = line.split("|")
            metadata = dict(field.split(":", 1) for field in fields[3:] if ":" in field)
            if metadata.get("owner") == str(self.owner):
                continue
            if metadata_before.get("target_owner") is not None:
                if metadata.get("owner") != str(metadata_before["target_owner"]) or metadata.get("id") != str(metadata_before["target_id"]):
                    continue
            target_line = line
            break
        post_hp = _extract_post_hp([target_line], attacker_owner=self.owner) if target_line else None
        attacker = next((line for line in rows if line.startswith("ATTACKER|")), "")
        metadata = dict(field.split(":", 1) for field in attacker.split("|")[1:] if ":" in field)
        attacks_before = metadata_before.get("attacks_before")
        consumed = (attacks_before is not None and "attacks" in metadata
                    and int(metadata["attacks"]) < attacks_before and metadata.get("busy") == "false")
        changed = pre_hp is not None and post_hp is not None and pre_hp != post_hp
        core_status = next((line.split("|", 1)[1] for line in rows if line.startswith("CORE_BUSY|")), metadata.get("busy", "unknown"))
        core_rows = [line for line in rows if line.startswith("CORE_BUSY|")]
        city_started = core_rows == ["CORE_BUSY|false"] and self._city_attack_witness(rows, metadata_before)
        civilian_entry = False
        if (self.entity[0] == "unit" and receipt.startswith("MELEE_ATTACK|")
                and metadata_before.get("civilian_entry") == 1 and metadata.get("busy") == "false"
                and core_rows == ["CORE_BUSY|false"]):
            try:
                origin = (metadata_before["origin_x"], metadata_before["origin_y"])
                position = (int(metadata["x"]), int(metadata["y"]))
                civilian_entry = (origin != self.target
                                  and position == self.target
                                  and 0 <= float(metadata["moves"]) < metadata_before["moves_before"])
            except (KeyError, ValueError):
                pass
        if civilian_entry:
            # 只确认原指令已进入平民所在格，不将目标消失推断为击杀或俘获。
            return receipt + "|CIVILIAN_TILE_ENTERED|Target fate unknown; no kill or capture reward measured."
        if (changed or consumed or city_started) and core_status == "false":
            damage = f"|damage dealt:{pre_hp-post_hp}" if pre_hp is not None and post_hp is not None else ""
            # Missing from the original tile is not evidence of death. The
            # consumed attack can be confirmed while the target stays unknown.
            observed = _format_attack_followup([target_line] if target_line else [], attacker_owner=self.owner)
            return receipt + damage + "\n  Post-combat: " + observed
        return None

    def _city_attack_witness(self, rows: list[str], metadata_before: dict[str, int]) -> bool:
        """Only a pre-submission native record can confirm a missing target."""
        token = self.city_token
        if self.entity[0] != "city" or not token:
            return False
        records = [line.split("|") for line in rows if line.startswith("CITY_ATTACK_WITNESS|")]
        sources = [line.split("|") for line in rows if line.startswith("CITY_ATTACK_SOURCE|")]
        if len(records) != 1 or len(records[0]) != 17 or len(sources) != 1 or len(sources[0]) != 5:
            return False
        row, source = records[0], sources[0]
        try:
            if not all(re.fullmatch(r"\d+", row[index]) for index in (2, 3, 4, 5, 8, 11, 12)):
                return False
            if (row[1] != token or int(row[2]) != self.owner or int(row[3]) != self.entity[1]
                    or int(row[4]) != self.owner or row[2:6] != source[1:5]
                    or (row[6].removeprefix("CIVILIZATION_").lower(), int(row[7])) != self.identity
                    or int(row[8]) != self.turn or tuple(map(int, row[9:11])) != self.target
                    or int(row[11]) == self.owner
                    or row[13:15] != ["started:true", "command_matches:true"]
                    or not row[15].startswith("rawCommand:") or not row[16].startswith("rawData:")):
                return False
            for key, index in (("target_owner", 11), ("target_id", 12)):
                if key in metadata_before and int(row[index]) != metadata_before[key]:
                    return False
            return True
        except ValueError:
            return False


def _format_attack_followup(lines: list[str], attacker_owner: int = 0) -> str:
    """Format the GameCore follow-up read after an attack.

    Filters out units belonging to ``attacker_owner`` so that after a melee
    kill (where the attacker moves onto the target tile) we don't misreport
    our own unit's HP as the defender's.

    Also includes city wall/garrison HP when attacking a walled city.
    """
    parts = []
    for line in lines:
        if line.startswith("UNIT|"):
            fields = line.split("|")
            if len(fields) >= 4:
                # fields: UNIT|TYPE|hp/max|owner:N
                owner_str = fields[3]  # "owner:N"
                try:
                    owner_id = int(owner_str.split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                label = "(yours) " if owner_id == attacker_owner else ""
                parts.append(f"{label}{fields[1]} {fields[2]}")
            elif len(fields) >= 3:
                parts.append(f"{fields[1]} {fields[2]}")
    city_def = _extract_city_defense(lines)
    if city_def:
        wall_hp, wall_max, gar_hp, gar_max = city_def
        if wall_max > 0:
            parts.append(f"Walls {wall_hp}/{wall_max}")
        if gar_max > 0:
            parts.append(f"City garrison {gar_hp}/{gar_max}")
    if not parts:
        return "Target state unknown (not visible at the original tile; elimination unconfirmed)"
    return ", ".join(parts)


def _extract_pre_hp(result: str) -> int | None:
    """Extract pre-attack enemy HP from attack result line."""
    # Native ranged/city acknowledgement includes pre_hp:80/100.
    m = re.search(r"pre_hp:(\d+)/", result)
    if m:
        return int(m.group(1))
    # Melee: enemy HP:100 -> 80/100
    m = re.search(r"enemy HP:(\d+) ->", result)
    if m:
        return int(m.group(1))
    return None


def _extract_post_hp(followup_lines: list[str], attacker_owner: int = 0) -> int | None:
    """Extract post-combat *enemy* HP from followup query lines.

    Followup format: UNIT|UNIT_TYPE|hp/max|owner:N
    Skips units belonging to ``attacker_owner`` (after melee kill, attacker
    occupies the target tile and would otherwise be misread as defender).
    Returns HP of first enemy unit found (None if eliminated).
    """
    for line in followup_lines:
        if line.startswith("UNIT|"):
            parts = line.split("|")
            if len(parts) >= 4:
                try:
                    owner_id = int(parts[3].split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                if owner_id == attacker_owner:
                    continue  # our unit, not the target
            if len(parts) >= 3:
                hp_part = parts[2].split("/")[0]
                try:
                    return int(hp_part)
                except ValueError:
                    pass
    return None


def _extract_city_defense(
    followup_lines: list[str],
) -> tuple[int, int, int, int] | None:
    """Extract wall and garrison HP from CITY_DEF followup line.

    Returns ``(wall_hp, wall_max, garrison_hp, garrison_max)`` or *None*
    when the target tile has no city defenses.
    """
    for line in followup_lines:
        if line.startswith("CITY_DEF|"):
            # CITY_DEF|wall:74/100|garrison:197/200
            wall_hp = wall_max = gar_hp = gar_max = 0
            for part in line.split("|")[1:]:
                if part.startswith("wall:"):
                    hp, mx = part[5:].split("/")
                    wall_hp, wall_max = int(hp), int(mx)
                elif part.startswith("garrison:"):
                    hp, mx = part[9:].split("/")
                    gar_hp, gar_max = int(hp), int(mx)
            return (wall_hp, wall_max, gar_hp, gar_max)
    return None
