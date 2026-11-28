"""End-turn execution: blockers, one request, bounded confirmation, and events."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
import uuid
from typing import Callable, Protocol
from dataclasses import dataclass, field

import civ_mcp.narrate as nr
from civ_mcp import lua as lq
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.results import ResultText
from civ_mcp.submission import complete_submission, enter_submission, observe_submission
from civ_mcp.game_lifecycle import visible_information_popups
from civ_mcp.lua.congress import build_congress_phase_query, parse_congress_phase
from civ_mcp.lua.turn_readiness import build_turn_readiness_query
from civ_mcp.lua.notifications import LUA_TURN_WORLD, build_turn_reopened_query, observe_end_turn_blocking

class TurnContext(Protocol):
    """The deliberate collaboration used by turn advancement, not all GameState."""

    conn: GameConnection

    @property
    def pending_action_summary(self) -> str | None: ...
    async def confirm_pending_action(self) -> str: ...
    async def check_game_over(self) -> lq.GameOverStatus | None: ...
    async def get_diplomacy_sessions(self) -> lq.DiplomacyContext: ...
    async def get_pending_deals(self) -> lq.DiplomacyContext: ...
    async def capture_turn_snapshot(self) -> lq.TurnSnapshot: ...
    async def report_turn_advance(
        self, before: int, after: int, baseline: lq.TurnSnapshot | None,
    ) -> str: ...

END_TURN_TIMEOUT_SECONDS = 180.0
POLL_INTERVAL_SECONDS = 2.0
# A dialogue stops AI processing until the model responds. Check on the normal
# bounded polling cadence instead of adding a separate ten-second blind window.
# Already-completed turns break before this read-only probe, so pay no extra I/O.
DIPLOMACY_PROBE_SECONDS = POLL_INTERVAL_SECONDS
INFORMATION_PROBE_SECONDS = 5.0
CONGRESS_PROBE_SECONDS = 5.0


LOCAL_READINESS_FACTS = (
    "auto_end_turn", "city_range_turn_blocking", "allow_tactical_commands", "core_busy",
    "first_ready_unit_present", "city_range_notification", "native_blocker",
    "units_have_moves", "city_range_attack", "queued_move_current",
)
LOCAL_ACTION_REASONS = {"BLOCKED", "QUEUED_MOVE_CURRENT", "UNITS_HAVE_MOVES", "CITY_RANGE_ATTACK"}
_TURN_REFUSAL_REASONS = LOCAL_ACTION_REASONS | {
    "WORLD_UNKNOWN", "WORLD_CHANGED", "TURN_CHANGED", "NOT_READY", "UNKNOWN",
    "ALREADY_SENT", "UI_PROCESSING", "CANNOT_END_TURN", "READINESS_UNKNOWN",
}


def _native_turn_refusal(rows: list[str]) -> str | None:
    """Recognize only a complete pre-request receipt from build_end_turn."""
    replies = [row for row in rows if not row.startswith("END_TURN_DETAIL|")]
    if len(replies) == 1:
        prefix = "END_TURN|NOT_SUBMITTED|"
        if replies[0].startswith(prefix):
            reason = replies[0][len(prefix):]
            if reason in _TURN_REFUSAL_REASONS:
                return reason
    return None


@dataclass
class LocalTurnReadiness:
    reason: str
    facts: dict[str, bool | None]
    details: list[str]


async def read_local_readiness(gs: TurnContext, expected_turn: int) -> LocalTurnReadiness:
    rows = await gs.conn.execute_write(build_turn_readiness_query())
    headers = [row.split("|") for row in rows if row.startswith("TURN_LOCAL|")]
    if len(headers) != 1 or "TURN_LOCAL_DONE" not in rows:
        raise ValueError("Native local-turn readiness unavailable")
    _, turn, reason, *fields = headers[0]
    if int(turn) != expected_turn or reason not in LOCAL_ACTION_REASONS | {"NONE", "READINESS_UNKNOWN"}:
        raise ValueError("Native local-turn readiness does not match the observed turn")
    values = dict(field.split("=", 1) for field in fields)
    if set(values) != set(LOCAL_READINESS_FACTS) or len(fields) != len(values) or any(value not in {"0", "1", "?"} for value in values.values()):
        raise ValueError("Malformed native local-turn readiness")
    return LocalTurnReadiness(reason, {key: {"0": False, "1": True}.get(value) for key, value in values.items()},
                              [row.split("|", 1)[1] for row in rows if row.startswith("TURN_LOCAL_DETAIL|")])


WorldIdentity = tuple[str, int, int]


def _world_observation(rows: list[str]) -> tuple[WorldIdentity, int]:
    records = [row.split("|") for row in rows if row.startswith("TURN_WORLD|")]
    if len(records) != 1 or len(records[0]) != 5:
        raise ValueError("Native world identity unavailable")
    _, civ, seed, player, turn = records[0]
    if not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", civ) or any(not re.fullmatch(r"-?\d+", value) for value in (seed, player, turn)):
        raise ValueError("Malformed native world identity")
    if not 0 <= int(player) <= 63 or int(turn) < 0:
        raise ValueError("Invalid native world identity")
    return (civ, int(seed), int(player)), int(turn)


def _world_evidence(rows: list[str]) -> list[WorldIdentity]:
    """Retain witnessed changes even when a native block cannot certify stability."""
    worlds = []
    for row in rows:
        if row.startswith(("TURN_WORLD|", "TURN_WORLD_SEEN|")):
            try:
                world, _ = _world_observation([row.replace("TURN_WORLD_SEEN|", "TURN_WORLD|", 1)])
                worlds.append(world)
            except ValueError:
                pass
    return worlds


@dataclass
class TurnStatus:
    world: WorldIdentity | None = None
    world_observations: list[WorldIdentity] = field(default_factory=list)
    observed_turn: int | None = None
    local_turn_active: bool | None = None
    local_turn_complete: bool | None = None
    ui_processing: bool | None = None
    has_sent_turn_complete: bool | None = None
    can_end_turn: bool | None = None
    can_unready_turn: bool | None = None
    interface_mode: int | None = None
    local_readiness: LocalTurnReadiness | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool | None:
        facts = (self.local_turn_active, self.local_turn_complete)
        if False in facts or self.ui_processing is True:
            return False
        if all(fact is True for fact in facts) and self.ui_processing is False:
            return True
        return None

    @property
    def phase(self) -> str:
        if self.local_turn_active is False:
            return "WAITING_FOR_PLAYERS"
        if self.local_turn_active is True and self.local_turn_complete is False:
            return "LOCAL_TURN_STARTING"
        if self.local_turn_active is True and self.local_turn_complete is True:
            if self.ui_processing is True:
                return "UI_PROCESSING"
            if self.ui_processing is False:
                if self.local_readiness is not None and self.local_readiness.reason in LOCAL_ACTION_REASONS:
                    return "LOCAL_ACTION_REQUIRED"
                return "LOCAL_READY"
        return "UNKNOWN"

    @property
    def signature(self) -> tuple:
        return (self.observed_turn, self.local_turn_active, self.local_turn_complete,
                self.ui_processing, self.has_sent_turn_complete, self.can_end_turn,
                self.can_unready_turn, self.interface_mode,
                self.local_readiness.reason if self.local_readiness else None)


async def read_turn_status(
    gs: TurnContext, *, world_observer: Callable[[list[WorldIdentity]], None] | None = None,
) -> TurnStatus:
    """Pure observations; hand known worlds to their owner before another await."""
    status = TurnStatus()
    try:
        lines = await gs.conn.execute_read(LUA_TURN_WORLD + f"""
local worldBefore = turnWorld()
local p = Players[Game.GetLocalPlayer()]
local function fact(fn)
    local ok, value = pcall(fn)
    if ok and type(value) == "boolean" then return value and "1" or "0" end
    return "?"
end
print("TURN_STATE|" .. tostring(Game.GetCurrentGameTurn()) .. "|" ..
    fact(function() return p:IsTurnActive() end) .. "|" ..
    fact(function() return p:IsTurnActiveComplete() end))
printTurnWorld(worldBefore)
print("{lq.SENTINEL}")
""")
        status.world_observations.extend(_world_evidence(lines))
        if world_observer is not None:
            world_observer(status.world_observations)
        core_world, core_turn = _world_observation(lines)
        rows = [line.split("|") for line in lines if line.startswith("TURN_STATE|")]
        if len(rows) != 1 or len(rows[0]) != 4:
            raise ValueError("Malformed native turn state")
        _, turn, active, complete = rows[0]
        status.observed_turn = int(turn)
        if status.observed_turn < 0 or status.observed_turn != core_turn:
            raise ValueError("Invalid native turn")
        status.local_turn_active = {"1": True, "0": False}.get(active)
        status.local_turn_complete = {"1": True, "0": False}.get(complete)
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc:
        status.errors.append(f"GameCore: {exc}")
        return status
    try:
        lines = await gs.conn.execute_write(LUA_TURN_WORLD + f"""
local worldBefore = turnWorld()
local function fact(fn)
    local ok, value = pcall(fn)
    if ok and type(value) == "boolean" then return value and "1" or "0" end
    return "?"
end
local mode = "?"
local ok, value = pcall(UI.GetInterfaceMode)
if ok and type(value) == "number" then mode = tostring(value) end
print("TURN_UI_READY|" .. tostring(Game.GetCurrentGameTurn()) .. "|" ..
    fact(function()
        local processing = UI.IsProcessingMessages()
        if type(processing) ~= "boolean" then return nil end
        return not processing
    end) .. "|" ..
    fact(UI.HasSentTurnComplete) .. "|" .. fact(UI.CanEndTurn) .. "|" ..
    fact(function() return Players[Game.GetLocalPlayer()]:CanUnreadyTurn() end) .. "|" .. mode)
printTurnWorld(worldBefore)
print("{lq.SENTINEL}")
""")
        status.world_observations.extend(_world_evidence(lines))
        if world_observer is not None:
            world_observer(status.world_observations)
        ui_world, ui_turn = _world_observation(lines)
        rows = [line.split("|") for line in lines if line.startswith("TURN_UI_READY|")]
        if len(rows) != 1 or len(rows[0]) != 7:
            raise ValueError("Malformed native UI turn state")
        _, turn, ready, sent, can_end, can_unready, mode = rows[0]
        if int(turn) != status.observed_turn or ui_turn != status.observed_turn or ui_world != core_world:
            raise ValueError("Native contexts observed different worlds or turns")
        status.ui_processing = {"1": False, "0": True}.get(ready)
        status.has_sent_turn_complete = {"1": True, "0": False}.get(sent)
        status.can_end_turn = {"1": True, "0": False}.get(can_end)
        status.can_unready_turn = {"1": True, "0": False}.get(can_unready)
        status.interface_mode = None if mode == "?" else int(mode)
        status.world = core_world
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc:
        status.errors.append(f"InGame: {exc}")
    try:
        status.local_readiness = await read_local_readiness(gs, status.observed_turn)
    except (OSError, TimeoutError, LuaError, ValueError, IndexError) as exc:
        status.errors.append(f"InGame local readiness: {exc}")
    return status


async def read_turn_state(gs: TurnContext) -> tuple[int | None, bool | None]:
    """Compatibility view used by loading; detailed facts remain available above."""
    status = await read_turn_status(gs)
    return status.observed_turn, status.ready


def _game_over_message(gameover: lq.GameOverStatus) -> str:
    victory = gameover.victory_type.replace("VICTORY_", "").replace("_", " ").title()
    if gameover.is_defeat:
        return (
            f"GAME OVER — DEFEAT. {gameover.winner_leader} of "
            f"{gameover.winner_name} won a {victory} victory."
        )
    return f"GAME OVER — VICTORY! You won a {victory} victory!"


def _game_over_result(gameover: lq.GameOverStatus) -> str:
    return ResultText(_game_over_message(gameover), kind="action", status="confirmed",
                      data={"terminal": True, "is_defeat": gameover.is_defeat,
                            "victory_type": gameover.victory_type})


async def _check_mid_turn_diplomacy(
    gs: TurnContext, lua: str, turn_before: int | None,
) -> tuple[str | None, bool]:
    """Report a paused encounter; leave its response and original request intact.

    The signature is retained for callers that previously shared this probe.
    Nothing here reissues ACTION_ENDTURN or chooses a diplomatic response.
    """
    # Civ6Common.lua uses these pure session lookups. Avoid the full dialogue
    # query's ContextPtr/UI control traversal while other players are active.
    # InGame context availability still needs platform-specific live validation.
    observed = await gs.conn.execute_write(f"""
-- DIPLOMACY_PROBE: read-only, no session response or UI control traversal
local me = Game.GetLocalPlayer()
local found = false
for i = 0, 62 do
    if i ~= me and Players[i] and Players[i]:IsAlive() then
        local sid = DiplomacyManager.FindOpenSessionID(me, i)
        if sid and sid >= 0 then
            print("DIPLOMACY|" .. i)
            found = true
        end
    end
end
if not found then
    print(DiplomacyManager.HasQueuedSession(me) and "DIPLOMACY_QUEUED" or "DIPLOMACY_NONE")
end
print("{lq.SENTINEL}")
""")
    players = []
    for line in observed:
        if line.startswith("DIPLOMACY|"):
            players.append(int(line.split("|", 1)[1]))
    queued = "DIPLOMACY_QUEUED" in observed
    if not players and not queued:
        if "DIPLOMACY_NONE" not in observed:
            raise LuaError("Diplomacy probe returned no valid status")
        return None, False
    lines = ["Turn paused — diplomacy response required:"]
    lines.extend(f"  - player_id={player}" for player in players)
    if queued:
        lines.append("  - A diplomacy session is queued; inspect pending diplomacy.")
    lines.append(
        "Run diplomacy pending for a dialogue or trade pending for an offer, then choose an explicit "
        "response. After the interaction closes, run turn end to confirm the existing request."
    )
    return "\n".join(lines), False


async def _check_congress_phase(gs: TurnContext, *, pending: bool) -> str | None:
    session, stage, turn, receipt = parse_congress_phase(
        await gs.conn.execute_write(build_congress_phase_query())
    )
    if not session and stage == "NONE":
        return None
    prefix = "Turn paused —" if pending else "Cannot end turn:"
    if stage == "UNKNOWN" or (not session and stage != "NONE") or receipt in ("VOTES_REQUESTED", "SUBMIT_REQUESTED", "FAILED", "STALE"):
        return (f"{prefix} World Congress phase/result unknown (turn {turn}, {stage}, {receipt}). "
                "Run congress show to inspect the current stage. Keep the original vote and turn requests.")
    if stage in ("STAGE1", "STAGE2") and receipt == "NONE":
        return (f"{prefix} World Congress voting stage active (turn {turn}, {stage}); no local tool request recorded. "
                "Start with congress show. Use congress open for a verified nonempty Intro, then "
                "congress votes only for a new explicit vote plan. "
                + ("Run turn end afterward to confirm the existing request." if pending
                   else "Run turn end only after the active stage is resolved."))
    if not pending:
        return (f"{prefix} World Congress {stage}, local request {receipt}. "
                "The congress stage is already processing; no ordinary end-turn request was sent.")
    return None


def _turn_blocked(message: str, code: str, next_command: str, **facts) -> ResultText:
    return ResultText(
        f"{message} No end-turn request was sent. Run {next_command} before trying again.",
        kind="action", status="not_submitted", code=code,
        data={"submitted": False, "next_command": next_command, **facts},
    )


async def _check_blockers(gs: TurnContext, turn: int) -> ResultText | None:
    """Check actual game prerequisites; leave all selections to the model."""
    sessions = await gs.get_diplomacy_sessions()
    if sessions.status != "NONE":
        return _turn_blocked("Cannot end turn: diplomacy must be inspected.\n" + nr.narrate_diplomacy_sessions(sessions),
                             "TURN_DIPLOMACY_BLOCKED", "trade pending" if sessions.status == "INCOMING" else "diplomacy pending")
    deals = await gs.get_pending_deals()
    if deals.status != "NONE":
        return _turn_blocked("Cannot end turn: " + nr.narrate_pending_deals(deals),
                             "TURN_TRADE_BLOCKED", "trade pending")

    congress = await _check_congress_phase(gs, pending=False)
    if congress:
        return _turn_blocked(congress, "TURN_CONGRESS_BLOCKED", "congress show")

    lines = await gs.conn.execute_write(lq.build_end_turn_blocking_query())
    blockers = observe_end_turn_blocking(lines)
    entries = [
        {"type": kind, "message": message, "next_command": lq.BLOCKING_TOOL_MAP.get(kind, "notifications show")}
        for kind, message in blockers.value
    ]
    if not blockers.complete:
        return _turn_blocked("Cannot confirm end-turn blockers: the native notification rows are incomplete or conflicting.",
                             "TURN_BLOCKERS_UNVERIFIED", "turn status", problems=list(blockers.problems), blockers=entries)
    if not blockers.value:
        local = await read_local_readiness(gs, turn)
        if local.reason == "NONE":
            return None
        details = "\n".join(local.details)
        command = lq.BLOCKING_TOOL_MAP.get(local.reason, "turn status")
        return _turn_blocked(f"Cannot end turn: NOT_SUBMITTED ({local.reason}).\n{details}",
                             local.reason, command)
    lines = ["Cannot end turn — resolve these blockers:"]
    for entry in entries:
        display = entry["type"].removeprefix("ENDTURN_BLOCKING_").replace("_", " ").title()
        lines.append(f"  - {display}: {entry['message']} -> {entry['next_command']}")
    return _turn_blocked("\n".join(lines), "TURN_BLOCKED", entries[0]["next_command"], blockers=entries)


class TurnProgress:
    """Own one submitted turn and its immutable reporting baseline.

    Cache refreshes belong to observations; only this module may retire a
    submitted request after later-turn readiness, terminal outcome, or the
    exact native same-turn reopening cycle confirms its result.
    """

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.journal_id: int | None = None
        self.pending = False
        self.from_turn: int | None = None
        self.attempt_token: str | None = None
        self.baseline: lq.TurnSnapshot | None = None
        self._scope_invalid = False
        self.world: WorldIdentity | None = None
        self.submitted_at: float | None = None
        self.submission_confirmed: bool | None = None
        self.last_observed_at: float | None = None
        self.phase_changed_at: float | None = None
        self.last_status: TurnStatus | None = None
        self.read_failures = 0

    def _observe_worlds(self, worlds: list[WorldIdentity]) -> None:
        if self.pending and self.world is not None and any(world != self.world for world in worlds):
            self.invalidate_scope()

    def observe(self, status: TurnStatus) -> None:
        now = time.monotonic()
        self._observe_worlds(status.world_observations)
        if status.observed_turn is not None:
            if self.last_status is None or status.signature != self.last_status.signature:
                self.phase_changed_at = now
            self.last_observed_at = now
        self.last_status = status
        self.read_failures += len(status.errors)

    def describe(self, status: TurnStatus) -> str:
        now = time.monotonic()
        def value(fact):
            if fact is None:
                return "unknown"
            if isinstance(fact, bool):
                return str(fact).lower()
            return str(fact)
        facts = [f"{name}={value(getattr(status, name))}" for name in (
            "observed_turn", "local_turn_active", "local_turn_complete", "ui_processing",
            "has_sent_turn_complete", "can_end_turn", "can_unready_turn", "interface_mode")]
        elapsed = now - self.submitted_at if self.submitted_at is not None else None
        facts += [f"world_identity={self.scope_state(status)}", f"pending={str(self.pending).lower()}", f"from_turn={value(self.from_turn)}",
                  f"attempt_token={value(self.attempt_token)}",
                  f"elapsed={elapsed:g}s" if elapsed is not None else "elapsed=unknown",
                  f"phase_unchanged={now-self.phase_changed_at:g}s" if self.phase_changed_at is not None else "phase_unchanged=unknown",
                  f"last_observed_age={now-self.last_observed_at:g}s" if self.last_observed_at is not None else "last_observed_age=unknown",
                  f"read_failures={self.read_failures}"]
        if (self.pending and status.observed_turn == self.from_turn and status.ready is True
                and status.has_sent_turn_complete is False and status.can_unready_turn is False):
            facts.append("request_state=LOCAL_COMPLETION_UNCONFIRMED")
        if status.local_readiness is not None:
            facts += [f"{key}={value(status.local_readiness.facts[key])}" for key in LOCAL_READINESS_FACTS]
            facts.append("local_actions=" + status.local_readiness.reason)
        if status.errors:
            facts.append("read_errors=" + "; ".join(status.errors))
        details = status.local_readiness.details if status.local_readiness else []
        return status.phase + " | " + " | ".join(facts) + "".join("\nlocal_action: " + detail for detail in details)

    def scope_state(self, status: TurnStatus) -> str:
        if self._scope_invalid:
            return "mismatch"
        if self.world is None or status.world is None:
            return "unknown"
        return "match" if status.world == self.world else "mismatch"

    def allows_diplomacy_world(self, world: WorldIdentity | None) -> bool:
        """Permit pending-turn interactions only in the request's original world.

        Fresh query caches cannot establish or repair an old request's binding.
        A witnessed mismatch latches exactly as it does during turn confirmation.
        """
        if not self.pending:
            return True
        if self._scope_invalid or self.world is None or self.from_turn is None or world is None:
            return False
        self._observe_worlds([world])
        return not self._scope_invalid

    async def get_status(self, gs: TurnContext) -> str:
        status = await read_turn_status(gs, world_observer=self._observe_worlds)
        self.observe(status)
        interactions = []
        active = {}
        for name, probe in (
            ("diplomacy", lambda: _check_mid_turn_diplomacy(gs, "", self.from_turn)),
            ("congress", lambda: _check_congress_phase(gs, pending=self.pending)),
            ("information", lambda: visible_information_popups(gs.conn)),
        ):
            try:
                value = await probe()
                if name == "diplomacy":
                    value = value[0]
                active[name] = bool(value)
                if name == "information":
                    value = "visibility unknown" if value is None else ", ".join(value)
                interactions.append(name + ": " + (value or "none"))
            except (OSError, TimeoutError, LuaError, ValueError) as exc:
                self.read_failures += 1
                interactions.append(name + ": read error: " + str(exc))
        if active.get("diplomacy"):
            command = "diplomacy pending"
        elif active.get("congress"):
            command = "congress show"
        elif active.get("information"):
            command = "popup dismiss"
        elif self.pending and self.scope_state(status) == "match":
            command = "turn end"
        elif status.local_readiness and status.phase == "LOCAL_ACTION_REQUIRED":
            command = lq.BLOCKING_TOOL_MAP.get(status.local_readiness.reason, "notifications show")
        elif status.phase == "LOCAL_READY":
            command = "state decision"
        else:
            command = "pending"
        return ResultText(
            self.describe(status) + "\n" + "\n".join(interactions),
            kind="query", status="unknown" if status.phase == "UNKNOWN" else "observed",
            data={"submitted": False, "pending": self.pending, "phase": status.phase,
                  "next_command": command},
        )

    def invalidate_scope(self, identity: tuple[str, int] | None = None) -> None:
        """Invalidate against the request, never against a stale observation cache."""
        if not self.pending:
            return
        if identity is not None:
            if self.world is None:
                return  # A legacy request stays unknown; never backfill its owner.
            civ, seed, _ = self.world
            if identity == (civ.removeprefix("CIVILIZATION_").lower(), seed):
                return
        self._scope_invalid = True

    def _scope_error(self) -> str:
        return self._outcome("ERR:OUTCOME_UNKNOWN|Pending end-turn belongs to a changed game. "
                "New-world readiness cannot confirm the original request; "
                "use explicit recovery. No request was resent.",
                status="unknown", code="OUTCOME_UNKNOWN")

    def _outcome(self, message: str, *, status: str, code: str | None = None,
                 **facts) -> ResultText:
        """The returning branch declares its outcome; pending alone is insufficient.

        Another owner may block an unsubmitted turn, while our own pending can
        simply be waiting for players or an explicit interaction. Neither prose
        nor a single pending flag can distinguish these cases.
        """
        return ResultText(message, kind="action", status=status, code=code,
                          data={"pending": self.pending, "from_turn": self.from_turn,
                                "submitted": False if status == "not_submitted" else self.submission_confirmed,
                                "next_command": "turn status", **facts})

    async def _report_advance(self, gs: TurnContext, before: int, after: int) -> str:
        if self._scope_invalid:
            return self._scope_error()
        # Retire the request before presentation. No report failure may restore
        # a confirmed mutation or cause it to be sent again.
        previous = self.baseline
        complete_submission(self.journal_id)
        self.reset()
        try:
            message = await gs.report_turn_advance(before, after, previous)
        except (OSError, TimeoutError, LuaError, ValueError):
            message = f"Turn {before} -> {after}\nPost-turn report unavailable; read game state to confirm changes."
        return ResultText(message, kind="action", status="confirmed",
                          data={"from_turn": before, "to_turn": after, "submitted": True,
                                "next_command": "state decision"})

    async def execute(self, gs: TurnContext) -> str:
        """Send at most one request and preserve uncertainty until advancement is seen."""
        confirming = self.pending
        if confirming:
            observe_submission(self.journal_id)
        if self._scope_invalid:
            return self._scope_error()
        if gs.pending_action_summary:
            confirmation = await gs.confirm_pending_action()
            if gs.pending_action_summary:
                return self._outcome(
                    f"ERR:OUTCOME_UNKNOWN|Cannot end turn while {gs.pending_action_summary}. "
                    f"{confirmation} Read the affected unit/city before continuing.",
                    status="pending" if self.pending else "not_submitted",
                    code="OUTCOME_UNKNOWN", blocked_by="action",
                )
        if not self.pending:
            try:
                gameover = await gs.check_game_over()
                if gameover is not None:
                    self.reset()
                    return _game_over_result(gameover)
                initial_status = await read_turn_status(gs)
                turn_before, ready = initial_status.observed_turn, initial_status.ready
                if initial_status.world is None:
                    return self._outcome("Cannot end turn: current turn is unknown or native world identity unavailable. Read game state before retrying.", status="not_submitted")
                if turn_before is None:
                    return self._outcome("Cannot end turn: current turn is unknown. Read game state before retrying.", status="not_submitted")
                if ready is not True:
                    return self._outcome("Cannot end turn: local player is not ready or readiness is unknown. Read game state before retrying.", status="not_submitted")
                blocked = await _check_blockers(gs, turn_before)
                if blocked:
                    return blocked
                # A missing snapshot limits the report, but must not hide whether
                # the request was sent. Store the baseline before writing it.
                try:
                    self.baseline = await gs.capture_turn_snapshot()
                except (OSError, TimeoutError, LuaError, ValueError):
                    self.baseline = None
                # Queries can race an external UI action. Never send from an old
                # turn after taking its snapshot and inspecting its notifications.
                current_status = await read_turn_status(gs)
                current, ready = current_status.observed_turn, current_status.ready
                if current_status.world != initial_status.world:
                    return self._outcome("Cannot end turn: native world identity changed or is unknown; no request was sent.", status="not_submitted")
                self.world = initial_status.world
                if current is None:
                    return self._outcome("Cannot end turn: current turn cannot be confirmed. Read game state before retrying.", status="not_submitted")
                if current > turn_before:
                    # An external UI request advanced the game during inspection.
                    # Confirm its readiness below without sending another request.
                    self.pending = True
                    self.from_turn = turn_before
                    self.submitted_at = None  # External submit time was not observed.
                elif current != turn_before:
                    return self._outcome("Cannot end turn: game turn changed during inspection. Read game state before retrying.", status="not_submitted")
                elif ready is not True:
                    return self._outcome("Cannot end turn: local player is not ready or readiness is unknown. Read game state before retrying.", status="not_submitted")
            except (OSError, TimeoutError, LuaError, ValueError) as exc:
                return self._outcome(f"Cannot confirm end-turn prerequisites: {exc}. Read game state before retrying.", status="not_submitted")

            if not self.pending:
                self.pending = True
                self.from_turn = turn_before
                self.submitted_at = time.monotonic()
                self.attempt_token = uuid.uuid4().hex
                record = getattr(gs, "record_native_action", None)
                if record is not None:
                    from civ_mcp.actions import _ActionScope
                    from civ_mcp.crash_effects import NativeEffectWitness

                    try:
                        scope = _ActionScope(self.world[0], self.world[1], turn_before, self.world[2])
                        record(NativeEffectWitness("end_turn", (), self.attempt_token), self.attempt_token, scope)
                    except (OSError, sqlite3.Error, ValueError):
                        self.reset()
                        return self._outcome("Native end-turn witness could not be recorded; no request sent.",
                                             status="not_submitted")
                try:
                    source = lq.build_end_turn(turn_before, self.world, request_token=self.attempt_token)
                    self.journal_id = enter_submission()
                    receipt = await gs.conn.execute_write(source)
                    reason = _native_turn_refusal(receipt)
                    if reason is not None:
                        if reason != "ALREADY_SENT":
                            complete_submission(self.journal_id)
                            self.reset()
                            details = [row.split("|", 1)[1] for row in receipt if row.startswith("END_TURN_DETAIL|")]
                            return self._outcome(f"Cannot end turn: NOT_SUBMITTED ({reason}); no end-turn request was sent. Run turn status." + "".join("\n" + detail for detail in details), status="not_submitted")
                        # The native UI has already sent complete. Preserve a
                        # monitor; its original submission time is unknown.
                        self.submitted_at = None
                    elif receipt != ["END_TURN|SUBMITTED"]:
                        return (self._outcome(f"End-turn result unknown (from turn {turn_before}): no authoritative submission receipt. "
                                "The pending request is preserved; run turn end only to confirm it.", status="unknown"))
                    else:
                        self.submission_confirmed = True
                except (OSError, TimeoutError, LuaError) as exc:
                    return (
                        self._outcome(f"End-turn result unknown (from turn {turn_before}): {exc}. "
                        "The request may have executed. Run turn status, then turn end "
                        "to confirm; it will not be sent again. Use explicit recovery if needed.", status="unknown")
                    )
        else:
            turn_before = self.from_turn
            if turn_before is None:
                return self._outcome("End-turn result unknown: request has no baseline. Read game state or use explicit recovery; no request was resent.", status="unknown")

        if self.world is None:
            return self._outcome("ERR:OUTCOME_UNKNOWN|Pending end-turn has no original world identity; use explicit recovery. No request was resent.", status="unknown", code="OUTCOME_UNKNOWN")

        started = time.monotonic()
        deadline = started + END_TURN_TIMEOUT_SECONDS
        next_diplomacy_probe = started
        next_information_probe = started
        next_congress_probe = started
        turn_after = None
        ready = None
        advance_confirmed = False
        reads_failed = False
        next_game_over_check = started
        try:
            # Deadline covers both polling and bounded read-only session probes. Query
            # duration counts toward the budget, not only the sleep intervals.
            async with asyncio.timeout(END_TURN_TIMEOUT_SECONDS):
                while time.monotonic() < deadline:
                    # A victory/elimination can finish AI processing without
                    # advancing the counter. Keep this probe in GameCore so a
                    # pending request never switches into the InGame UI to check.
                    if time.monotonic() >= next_game_over_check:
                        next_game_over_check = time.monotonic() + 10.0
                        try:
                            status = await gs.conn.execute_read(LUA_TURN_WORLD + "\nlocal worldBefore = turnWorld()\nlocal function outcome()\n"
                                + lq.build_gameover_check_gamecore() + "\nend\noutcome()\nprintTurnWorld(worldBefore)")
                            if any(world != self.world for world in _world_evidence(status)):
                                self.invalidate_scope()
                            if self._scope_invalid:
                                return self._scope_error()
                            _world_observation(status)  # Require a stable identity, not only separate sightings.
                            if not any(line == "GAME_ACTIVE" or line.startswith("GAME_OVER|") for line in status):
                                reads_failed = True
                                self.read_failures += 1
                            else:
                                gameover = lq.parse_gameover_response(status)
                                if gameover is not None:
                                    complete_submission(self.journal_id)
                                    self.reset()
                                    return _game_over_result(gameover)
                        except (OSError, TimeoutError, LuaError, ValueError):
                            reads_failed = True
                            self.read_failures += 1
                    status = await read_turn_status(gs, world_observer=self._observe_worlds)
                    self.observe(status)
                    turn_after, ready = status.observed_turn, status.ready
                    if status.errors:
                        reads_failed = True
                    if self._scope_invalid:
                        return self._scope_error()
                    if turn_after is None:
                        reads_failed = True
                    elif turn_after < turn_before:
                        return (
                            self._outcome(f"End-turn result unknown: turn changed from {turn_before} "
                            f"to {turn_after}. Read game state or use explicit recovery; "
                            "the pending request was not resent.", status="unknown")
                        )
                    advance_ready = turn_after is not None and turn_after > turn_before and ready is True and status.world == self.world
                    if (turn_after == turn_before and status.phase == "LOCAL_ACTION_REQUIRED"
                            and status.has_sent_turn_complete is False):
                        if confirming and self.attempt_token is not None:
                            try:
                                rows = await gs.conn.execute_write(build_turn_reopened_query(
                                    self.attempt_token, turn_before, self.world))
                                expected = ["TURN_REOPENED", self.attempt_token, str(turn_before), "ENDTURN_BLOCKING_UNITS"]
                                evidence = [row.split("|") for row in rows if row.startswith("TURN_REOPENED|")]
                                if (len(evidence) == 1 and len(evidence[0]) == 5
                                        and evidence[0][:4] == expected and evidence[0][4].isdigit()):
                                    unit = evidence[0][4]
                                    complete_submission(self.journal_id)
                                    self.reset()
                                    return ResultText(f"REOPENED_LOCAL|Turn {turn_before} remains active; no turn advanced. "
                                            f"ENDTURN_BLOCKING_UNITS: unit {unit} is ready. "
                                            "This attempt is confirmed and retired; choose a unit action, then request end_turn separately.",
                                            kind="action", status="confirmed", data={"reopened": True,
                                                "from_turn": turn_before, "to_turn": turn_before,
                                                "submitted": True, "next_command": "unit list"})
                            except (OSError, TimeoutError, LuaError, ValueError):
                                self.read_failures += 1
                        return (self._outcome("Turn paused — local action required while native turn completion remains unconfirmed. "
                                + self.describe(status)
                                + "\nThe existing request is preserved and was not resent. Run turn status; use explicit recovery if completion cannot be confirmed.", status="pending"))
                    if not advance_ready and time.monotonic() >= next_congress_probe:
                        next_congress_probe = time.monotonic() + CONGRESS_PROBE_SECONDS
                        try:
                            congress = await _check_congress_phase(gs, pending=True)
                            if congress:
                                return self._outcome(congress, status="pending", blocked_by="congress", next_command="congress show")
                        except ValueError:
                            return (self._outcome("End-turn result unknown: World Congress phase unavailable. "
                                    "Run congress show; the original request is preserved and was not resent.", status="unknown"))
                        except (OSError, TimeoutError, LuaError):
                            reads_failed = True
                            self.read_failures += 1
                    diplomacy_checked = False
                    if not advance_ready and time.monotonic() >= next_diplomacy_probe:
                        diplomacy_checked = True
                        next_diplomacy_probe = time.monotonic() + DIPLOMACY_PROBE_SECONDS
                        try:
                            message, _ = await _check_mid_turn_diplomacy(gs, "", turn_before)
                            if message:
                                return self._outcome(message, status="pending", blocked_by="diplomacy", next_command="diplomacy pending")
                        except (OSError, TimeoutError, LuaError, ValueError):
                            reads_failed = True
                            self.read_failures += 1
                    if advance_ready or time.monotonic() >= next_information_probe:
                        next_information_probe = time.monotonic() + INFORMATION_PROBE_SECONDS
                        try:
                            popups = await visible_information_popups(gs.conn)
                            if popups:
                                # A simultaneous information overlay must not hide
                                # a pending encounter or choose its response.
                                if not diplomacy_checked:
                                    message, _ = await _check_mid_turn_diplomacy(gs, "", turn_before)
                                    if message:
                                        return self._outcome(message, status="pending", blocked_by="diplomacy", next_command="diplomacy pending")
                                return (
                                    self._outcome(f"Turn paused — information popup visible: {', '.join(popups)} "
                                    f"(requested from turn {turn_before}, last observed turn {turn_after}). "
                                    "Run popup dismiss to close it, then turn end to confirm the existing request.",
                                    status="pending", blocked_by="popup", next_command="popup dismiss")
                                )
                            if popups is None:
                                reads_failed = True
                                self.read_failures += 1
                            elif advance_ready:
                                # Project completion can leave active/complete
                                # true and UI processing false while its native
                                # popup still pauses next-turn entity updates.
                                # Only this fresh, complete empty visibility
                                # observation permits retiring the request.
                                advance_confirmed = True
                                break
                        except (OSError, TimeoutError, LuaError, ValueError):
                            reads_failed = True
                            self.read_failures += 1
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        await asyncio.sleep(min(POLL_INTERVAL_SECONDS, remaining))
        except TimeoutError:
            pass  # Observation budget expiry is not an actual failed native read.
        if self._scope_invalid:
            return self._scope_error()
        if advance_confirmed:
            return await self._report_advance(gs, turn_before, turn_after)
        detail = " Some game queries failed; the current turn cannot be reliably confirmed." if reads_failed else ""
        return (
            self._outcome(f"WAITING: end-turn result unconfirmed after {END_TURN_TIMEOUT_SECONDS:g}s "
            f"(requested from turn {turn_before}, last observed turn {turn_after})."
            f"{detail} {self.describe(self.last_status or TurnStatus())}. Run turn status to inspect diplomacy/popups, or use explicit recovery. "
            "The pending request is preserved; another end_turn call will only confirm it.", status="pending")
        )
