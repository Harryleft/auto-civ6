"""Isolated checks for one-shot turn advancement and explicit uncertainty."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from civ_api import end_turn as et
from civ_api import lua as lq
from civ_api import LuaError
from civ_api import GameState
from test_units_json_wire import frame as unit_frame


def _json_frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def _game_active():
    return _json_frame("GAME_OVER", [["GAME_ACTIVE"]])


def _game_over(result="DEFEAT", winner="Rome", victory="Unknown", leader="Trajan", player=2):
    return _json_frame("GAME_OVER", [["GAME_OVER", result, winner, victory, "alive", leader, player]])


def _victory_rows(turn):
    return [
        ["VICTORY_CONTEXT", turn, 0], ["VICTORY_ENABLED_KNOWN", True],
        ["VENABLED", "VICTORY_TECHNOLOGY"], ["DIPLO_REQUIRED", 25],
        ["VFACT", 0, "Babylon", 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 3, 0],
        ["VFACT", 1, "Known rival", 0, 33.5, 1, 2, 0, 1, 41, 0, 0, 3, 0],
        ["VICTORY_COMPLETE"],
    ]


class FakeConn:
    """Only returns scripted memory state; never connects to a game."""

    def __init__(self):
        self.turn = 50
        self.seed = 1
        self.civ = "CIVILIZATION_SUMERIA"
        self.player = 0
        self.calls = []
        self.advance = True
        self.send_error = None
        self.send_reply = ["END_TURN|SUBMITTED"]
        self.read_error = None
        self.blocking = ["NONE"]
        self.handler = ["HANDLER_SET"]
        self.congress_phase = ["WC_PHASE|false|NONE|50|NONE"]
        self.game_over_status = _game_active()
        self.ready = True
        self.readiness = None
        self.diplomacy_probe = ["DIPLOMACY_NONE"]
        self.ui_processing = False
        self.local_readiness = None
        self.information_popups = ["INFORMATION_POPUPS|DONE"]

    def world_rows(self):
        return [f"TURN_WORLD|{self.civ}|{self.seed}|{self.player}|{self.turn}"]

    async def execute_read(self, lua):
        self.calls.append(lua)
        if self.read_error:
            raise self.read_error
        if "Game.GetWinningTeam" in lua:
            return (self.game_over_status(self) if callable(self.game_over_status) else self.game_over_status) + self.world_rows()
        if "TURN_STATE|" in lua:
            ready = self.readiness(self) if self.readiness else self.ready
            return [f"TURN_STATE|{self.turn}|{"?" if ready is None else int(ready)}|{"?" if ready is None else int(ready)}"] + self.world_rows()
        return [str(self.turn)]

    async def execute_write(self, lua):
        self.calls.append(lua)
        if lua == lq.build_victory_proximity_query():
            return _json_frame("VICTORY_JSON", [
                ["VICTORY_CONTEXT", self.turn, 0],
                ["VICTORY_ENABLED_KNOWN", True], ["VICTORY_COMPLETE"],
            ])
        if "TURN_LOCAL|" in lua:
            if self.local_readiness is not None:
                return self.local_readiness(self) if callable(self.local_readiness) else self.local_readiness
            return [f"TURN_LOCAL|{self.turn}|NONE|auto_end_turn=0|city_range_turn_blocking=0|allow_tactical_commands=1|core_busy=0|first_ready_unit_present=0|city_range_notification=0|native_blocker=0|units_have_moves=0|city_range_attack=0|queued_move_current=0", "TURN_LOCAL_DONE"]
        if "TURN_UI_READY|" in lua:
            processing = self.ui_processing(self) if callable(self.ui_processing) else self.ui_processing
            return [f"TURN_UI_READY|{self.turn}|{int(not processing)}|0|1|0|1"] + self.world_rows()
        if "INFORMATION_POPUPS" in lua:
            return self.information_popups
        if "DIPLOMACY_PROBE" in lua:
            return self.diplomacy_probe(self) if callable(self.diplomacy_probe) else self.diplomacy_probe
        if "WC_PHASE|" in lua:
            return self.congress_phase(self) if callable(self.congress_phase) else self.congress_phase
        if "TURN_REOPENED|" in lua:
            return ["TURN_REOPENED|UNKNOWN"]
        if "ACTION_ENDTURN" in lua:
            if self.advance:
                self.turn += 1
            if self.send_error:
                raise self.send_error
            return self.send_reply
        if "BLOCKING|" in lua:
            return self.blocking
        if "__civmcp_wc_handler" in lua:
            return self.handler
        if "NOTIF|" in lua:
            return _json_frame("NOTIF", [
                ["NOTIF", "NOTIFICATION_CHOOSE_TECH", "Choose research", 51, -1, -1, ""],
                ["TOTAL", 1, 1],
            ])
        raise AssertionError(f"Unexpected write: {lua}")

    @property
    def requests(self):
        return [c for c in self.calls if "ACTION_ENDTURN" in c]


class FakeGameState:
    save_pending = False
    popup_pending = False
    _pending_end_turn = GameState._pending_end_turn
    _pending_end_turn_from = GameState._pending_end_turn_from
    turn_pending = GameState.turn_pending
    capture_turn_snapshot = GameState.capture_turn_snapshot
    report_turn_advance = GameState.report_turn_advance
    end_turn = GameState.end_turn

    def __init__(self):
        self._turn_progress = et.TurnProgress()
        self.conn = FakeConn()
        self._pending_end_turn = False
        self._pending_end_turn_from = None
        self._last_snapshot = None
        self._local_player_id = 0
        self.sessions = []
        self.sessions_calls = 0
        self.sessions_error = None
        self.deals = []
        self.wc = SimpleNamespace(is_in_session=False, turns_until_next=5, resolutions=[])
        self.game_over = None
        self.snapshot_error = False
        self.diff_baselines = []
        self.pending_action_summary = None
        self.action_confirmed = False

    async def confirm_pending_action(self):
        if self.action_confirmed:
            self.pending_action_summary = None
            return "CONFIRMED|move"
        return "ERR:OUTCOME_UNKNOWN|move unit 123"

    async def get_diplomacy_sessions(self):
        self.sessions_calls += 1
        if self.sessions_error:
            raise self.sessions_error
        return lq.DiplomacyContext(status="DIALOGUE" if self.sessions else "NONE", sessions=self.sessions)

    async def get_pending_deals(self):
        return lq.DiplomacyContext(status="INCOMING" if self.deals else "NONE", deals=self.deals)

    async def get_world_congress(self):
        return self.wc

    async def check_game_over(self):
        return self.game_over

    async def _take_snapshot(self):
        if self.snapshot_error:
            raise LuaError("Snapshot unavailable")
        return lq.TurnSnapshot(self.conn.turn, {}, {}, "", "")

    def _diff_snapshots(self, before, after):
        self.diff_baselines.append((before.turn, after.turn))
        return [lq.TurnEvent(2, "city", "Rome population increased")]

    def _build_turn_report(self, before, after, events, notifications, stockpiles=None):
        lines = [f"Turn {before} -> {after}"]
        lines += [event.message for event in events]
        lines += [notification.message for notification in notifications]
        return "\n".join(lines)


@pytest.fixture
def clock(monkeypatch):
    """Advance a local clock so timeout paths run without real waiting."""
    timer = SimpleNamespace(now=0.0, sleeps=[])

    async def sleep(seconds):
        timer.sleeps.append(seconds)
        timer.now += seconds

    monkeypatch.setattr(et.time, "monotonic", lambda: timer.now)
    monkeypatch.setattr(et.asyncio, "sleep", sleep)
    return timer


def play(gs):
    return asyncio.run(gs.end_turn())


def session(**changes):
    defaults = dict(session_id=71, buttons="", other_civ_name="Rome", other_leader_name="Trajan", other_player_id=2,
                    dialogue_text="Proposal", reason_text="", deal_summary="", is_at_war=False)
    return SimpleNamespace(**(defaults | changes))


@pytest.mark.parametrize("rows", [
    ["NONE", "BLOCKING|ENDTURN_BLOCKING_PRODUCTION|Select production"],
    ["BLOCKING|ENDTURN_BLOCKING_PRODUCTION"],
    [],
])
def test_invalid_blocker_scan_cannot_submit_a_turn(clock, rows):
    gs = FakeGameState()
    gs.conn.blocking = rows
    result = asyncio.run(gs.end_turn())
    assert result.outcome["code"] == "TURN_BLOCKERS_UNVERIFIED"
    assert result.outcome["data"]["submitted"] is False
    assert result.outcome["data"]["next_command"] == "turn status"
    assert not gs.turn_pending and gs.conn.requests == []


def test_advancement_uses_one_request_and_actual_snapshot_difference(clock):
    gs = FakeGameState()
    result = play(gs)
    assert "Turn 50 -> 51" in result
    assert "Rome population increased" in result
    assert "Choose research" in result
    assert gs.diff_baselines == [(50, 51)]
    assert len(gs.conn.requests) == 1
    assert gs._pending_end_turn is False
    assert gs._pending_end_turn_from is None
    assert not any("Network.SaveGame" in c for c in gs.conn.calls)


@pytest.mark.parametrize("reply", [
    ["END_TURN|NOT_SUBMITTED|"],
    ["END_TURN|NOT_SUBMITTED|UNRECOGNIZED"],
    ["END_TURN|NOT_SUBMITTED|BLOCKED", "END_TURN|SUBMITTED|partial"],
])
def test_malformed_refusal_does_not_retire_a_possibly_submitted_turn(clock, reply):
    gs = FakeGameState()
    gs.conn.send_reply = reply
    assert play(gs).outcome["status"] == "unknown"
    assert gs.turn_pending
    assert play(gs).outcome["status"] == "confirmed"
    assert len(gs.conn.requests) == 1


def test_known_native_refusal_with_details_retires_pending_without_submitting(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    gs.conn.send_reply = ["END_TURN_DETAIL|unit_id=6", "END_TURN|NOT_SUBMITTED|UNITS_HAVE_MOVES"]
    result = play(gs)
    assert result.outcome["status"] == "not_submitted"
    assert "unit_id=6" in result
    assert not gs.turn_pending


@pytest.mark.parametrize("blocker", [
    "CONSIDER_RAZE_CITY", "CONSIDER_DISLOYAL_CITY", "UNIT_PROMOTION",
    "WORLD_CONGRESS_SESSION", "GIVE_INFLUENCE_TOKEN", "PRODUCTION", "UNKNOWN",
])
def test_strategy_blockers_do_not_trigger_automatic_choices(clock, blocker):
    gs = FakeGameState()
    gs.conn.blocking = [f"BLOCKING|ENDTURN_BLOCKING_{blocker}|Player choice required"]
    assert "Cannot end turn" in play(gs)
    assert not gs.conn.requests
    assert not gs._pending_end_turn
    assert len([c for c in gs.conn.calls if "BLOCKING|" not in c and "GetCurrentGameTurn" not in c]) == 0


@pytest.mark.parametrize("response", [[], ["UNKNOWN"], ["unrelated output"]])
def test_unknown_blocker_query_does_not_mean_no_blockers(clock, response):
    gs = FakeGameState()
    gs.conn.blocking = response
    assert "Cannot confirm" in play(gs)
    assert not gs.conn.requests


def test_diplomacy_requires_explicit_response(clock):
    gs = FakeGameState()
    gs.sessions = [session()]
    assert "diplomacy pending" in play(gs)
    assert not gs.conn.requests


def test_world_congress_requires_registered_player_votes(clock):
    gs = FakeGameState()
    gs.wc.is_in_session = True
    gs.conn.handler = ["NO_HANDLER"]
    gs.conn.congress_phase = ["WC_PHASE|true|STAGE1|50|NONE"]
    assert "congress votes" in play(gs)
    assert not gs.conn.requests


@pytest.mark.parametrize("error", [ConnectionError("offline"), LuaError("unknown"), TimeoutError("timeout")])
def test_failed_prerequisites_do_not_send_request(clock, error):
    gs = FakeGameState()
    gs.sessions_error = error
    assert "Cannot confirm" in play(gs)
    assert not gs.conn.requests


def test_unknown_current_turn_prevents_send(clock):
    gs = FakeGameState()
    gs.conn.read_error = LuaError("read unavailable")
    assert "current turn is unknown" in play(gs)
    assert not gs.conn.requests


def test_send_exception_keeps_pending_before_confirmation(clock):
    gs = FakeGameState()
    gs.conn.send_error = ConnectionError("reply lost")
    first = play(gs)
    assert "result unknown" in first
    assert gs._pending_end_turn
    assert gs._pending_end_turn_from == 50
    assert gs._last_snapshot.turn == 50
    second = play(gs)
    assert "Turn 50 -> 51" in second
    assert len(gs.conn.requests) == 1


def test_timeout_budget_is_three_minutes_and_pending_is_never_resent(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    first = play(gs)
    assert "WAITING:" in first
    assert "after 180s" in first
    assert clock.now == 180
    assert gs._pending_end_turn
    assert gs._pending_end_turn_from == 50
    assert len(gs.conn.requests) == 1
    assert gs.sessions_calls == 1  # Full UI dialogue only during preflight.
    second = play(gs)
    assert "WAITING:" in second
    assert clock.now == 360
    assert len(gs.conn.requests) == 1


def test_pending_request_can_confirm_without_querying_in_game_blockers(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 49
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs._turn_progress.baseline = lq.TurnSnapshot(49, {}, {}, "", "")
    gs.sessions_error = AssertionError("Must not re-enter preflight while AI is processing")
    assert "Turn 49 -> 50" in play(gs)
    assert not gs.conn.requests
    assert gs.diff_baselines == [(49, 50)]


def test_poll_query_failure_is_reported_and_preserves_pending(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.read_error = LuaError("GameCore unavailable")
    assert "cannot be reliably confirmed" in play(gs)
    assert gs._pending_end_turn
    assert not gs.conn.requests


def test_mid_turn_diplomacy_never_replays_or_makes_war_choice(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.diplomacy_probe = ["DIPLOMACY|2"]
    result = play(gs)
    assert "Turn paused" in result
    assert "player_id=2" in result
    assert clock.now == 0
    assert gs._pending_end_turn
    assert not gs.conn.requests
    assert not any("AddResponse" in c or "CloseSession" in c for c in gs.conn.calls)
    assert all("ContextPtr" not in c or "INFORMATION_POPUPS" in c for c in gs.conn.calls)


def test_turn_regression_does_not_clear_pending(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 51
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    assert "turn changed from 51 to 50" in play(gs)
    assert gs._pending_end_turn
    assert not gs.conn.requests


def test_game_over_returns_without_sending_request(clock):
    gs = FakeGameState()
    gs.game_over = SimpleNamespace(victory_type="VICTORY_CULTURE", is_defeat=False)
    assert "GAME OVER — VICTORY" in play(gs)
    assert not gs.conn.requests


def test_missing_snapshots_do_not_obscure_confirmed_advance(clock):
    gs = FakeGameState()
    gs.snapshot_error = True
    result = play(gs)
    assert "Turn 50 -> 51" in result
    assert "snapshot unavailable" in result
    assert gs._pending_end_turn is False


def test_polling_hard_timeout_includes_slow_read(monkeypatch):
    # Use real asyncio here: a read that never returns must consume the same
    # deadline as polling, rather than adding its own timeout afterward.
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)

    async def stuck_read(lua):
        await asyncio.Event().wait()

    gs.conn.execute_read = stuck_read
    monkeypatch.setattr(et, "END_TURN_TIMEOUT_SECONDS", 0.01)
    assert "WAITING:" in play(gs)
    assert gs._pending_end_turn
    assert not gs.conn.requests


def test_pending_terminal_game_is_confirmed_without_turn_advance(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.game_over_status = _game_over()
    result = play(gs)
    assert "GAME OVER — DEFEAT" in result
    assert "Trajan of Rome" in result
    assert gs._pending_end_turn is False
    assert gs._pending_end_turn_from is None
    assert not gs.conn.requests
    assert gs.sessions_calls == 0
    assert not any("ContextPtr" in code for code in gs.conn.calls)


def test_terminal_game_during_polling_does_not_wait_for_timeout(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    gs.conn.game_over_status = lambda conn: (
        _game_over("VICTORY", player=0)
        if clock.now >= 10 else _game_active()
    )
    result = play(gs)
    assert "GAME OVER — VICTORY" in result
    assert clock.now == 10
    assert len(gs.conn.requests) == 1
    assert gs._pending_end_turn is False


def test_unknown_gamecore_terminal_status_does_not_invent_game_over(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.game_over_status = ["UNKNOWN"]
    result = play(gs)
    assert "WAITING:" in result
    assert "cannot be reliably confirmed" in result
    assert gs._pending_end_turn
    assert not gs.conn.requests


def test_turn_counter_advances_before_local_player_is_ready(clock):
    gs = FakeGameState()
    gs.conn.readiness = lambda conn: not conn.requests or clock.now >= 6
    result = play(gs)
    assert "Turn 50 -> 51" in result
    assert clock.now >= 6
    assert len(gs.conn.requests) == 1


def test_inactive_local_turn_does_not_submit_new_request(clock):
    gs = FakeGameState()
    gs.conn.ready = False
    assert "not ready" in play(gs)
    assert not gs.conn.requests


def test_unconfirmed_action_prevents_turn_submission(clock):
    gs = FakeGameState()
    gs.pending_action_summary = "move unit 123"
    result = play(gs)
    assert "OUTCOME_UNKNOWN" in result
    assert "unit 123" in result
    assert not gs.conn.requests


@pytest.mark.parametrize("case,status,marker,error", [
    ("action_blocked", "not_submitted", "ERR:OUTCOME_UNKNOWN", True),
    ("not_ready", "not_submitted", "Cannot end turn", False),
    ("waiting", "pending", "WAITING:", False),
    ("diplomacy", "pending", "Turn paused", False),
    ("popup", "pending", "information popup visible", False),
    ("lost_response", "unknown", "End-turn result unknown", False),
    ("world_changed", "unknown", "ERR:OUTCOME_UNKNOWN", True),
])
def test_turn_owner_preserves_cli_error_semantics_with_explicit_outcomes(clock, case, status, marker, error):
    """Known pending interactions and legacy non-error unknowns stay distinct."""
    from mcp.server.fastmcp import FastMCP
    from mcp.types import CallToolResult
    from civ_api import result_tool, result_error

    gs = FakeGameState()
    if case == "action_blocked":
        gs.pending_action_summary = "move unit 123"
    elif case == "not_ready":
        gs.conn.ready = False
    elif case in {"waiting", "diplomacy", "popup"}:
        gs.conn.advance = False
        if case == "diplomacy":
            gs.conn.diplomacy_probe = ["DIPLOMACY|2"]
        elif case == "popup":
            gs.conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|HistoricMoments", "INFORMATION_POPUPS|DONE"]
    else:
        gs.conn.send_error = ConnectionError("reply lost")
        if case == "world_changed":
            assert "result unknown" in play(gs)
            gs.conn.send_error = None
            gs.conn.seed += 1

    mcp = FastMCP("turn-outcome")

    @result_tool(mcp)
    async def advance() -> str:
        return await gs.end_turn()

    result = asyncio.run(mcp.call_tool("advance", {}))
    assert marker in result.content[0].text
    outcome = result.structuredContent["outcome"]
    assert outcome["status"] == status
    assert outcome["data"]["pending"] is gs.turn_pending
    current = result_error("end_turn", result)
    legacy = result_error("end_turn", CallToolResult(content=result.content))
    assert (current is not None) is (legacy is not None) is error
    if error:
        assert current["code"] == legacy["code"] == "OUTCOME_UNKNOWN"
    if case == "action_blocked":
        assert outcome["data"]["blocked_by"] == "action"
        assert not gs.turn_pending and not gs.conn.requests
    elif case == "not_ready":
        assert not gs.turn_pending and not gs.conn.requests
    else:
        assert gs.turn_pending and len(gs.conn.requests) == 1


def test_confirmed_pending_action_allows_turn_submission(clock):
    gs = FakeGameState()
    gs.pending_action_summary = "move unit 123"
    gs.action_confirmed = True
    assert "Turn 50 -> 51" in play(gs)
    assert gs.pending_action_summary is None
    assert len(gs.conn.requests) == 1


def test_diplomacy_appearing_after_first_probe_is_found_without_replay(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    gs.conn.diplomacy_probe = lambda conn: (
        ["DIPLOMACY|2"] if clock.now >= 20 else ["DIPLOMACY_NONE"]
    )
    result = play(gs)
    assert "Turn paused" in result
    assert "player_id=2" in result
    assert clock.now < 45
    assert gs._pending_end_turn
    assert len(gs.conn.requests) == 1


@pytest.mark.parametrize("appears_at", [0, 1, 3, 9])
def test_diplomacy_pause_returns_within_one_poll_without_extra_submission(clock, appears_at):
    gs = FakeGameState()
    gs.conn.advance = False
    probes = []

    def observe(conn):
        probes.append(clock.now)
        return ["DIPLOMACY|2"] if clock.now >= appears_at else ["DIPLOMACY_NONE"]

    gs.conn.diplomacy_probe = observe
    result = play(gs)
    assert "diplomacy response required" in result
    assert appears_at <= clock.now <= appears_at + 2
    assert all(b - a >= 2 for a, b in zip(probes, probes[1:]))
    assert gs.turn_pending and len(gs.conn.requests) == 1
    assert not any("AddResponse" in code or "CloseSession" in code for code in gs.conn.calls)


def test_immediate_advance_does_not_pay_for_diplomacy_probe(clock):
    gs = FakeGameState()
    assert "Turn 50 -> 51" in play(gs)
    assert not any("DIPLOMACY_PROBE" in code for code in gs.conn.calls)
    assert not clock.sleeps


def test_message_processing_must_finish_after_turn_activation(clock):
    gs = FakeGameState()
    gs.conn.ui_processing = lambda conn: bool(conn.requests) and clock.now < 4
    assert "Turn 50 -> 51" in play(gs)
    assert clock.now >= 4
    assert len(gs.conn.requests) == 1


def test_readiness_unknown_keeps_request_pending_until_later_confirmation(clock):
    gs = FakeGameState()
    gs.conn.readiness = lambda conn: True if not conn.requests else None
    first = play(gs)
    assert "WAITING:" in first
    assert gs._pending_end_turn
    assert len(gs.conn.requests) == 1
    gs.conn.readiness = None
    second = play(gs)
    assert "Turn 50 -> 51" in second
    assert len(gs.conn.requests) == 1


def test_external_turn_advance_during_inspection_waits_without_new_request(clock):
    gs = FakeGameState()
    async def snapshot():
        gs.conn.turn = 51
        return lq.TurnSnapshot(50, {}, {}, "", "")
    gs._take_snapshot = snapshot
    gs.conn.readiness = lambda conn: conn.turn == 50 or clock.now >= 4
    assert "Turn 50 -> 51" in play(gs)
    assert clock.now >= 4
    assert not gs.conn.requests


def test_diplomacy_resume_confirms_original_request_only(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    gs.conn.diplomacy_probe = ["DIPLOMACY|2"]
    assert "Turn paused" in play(gs)
    gs.conn.diplomacy_probe = ["DIPLOMACY_NONE"]
    gs.conn.turn = 51
    assert "Turn 50 -> 51" in play(gs)
    assert len(gs.conn.requests) == 1
    assert not any("AddResponse" in code or "CloseSession" in code for code in gs.conn.calls)


def test_probe_queries_count_against_total_deadline(clock):
    gs = FakeGameState()
    gs.conn.advance = False
    def slow_probe(conn):
        clock.now += 25
        return ["DIPLOMACY_NONE"]
    gs.conn.diplomacy_probe = slow_probe
    assert "WAITING:" in play(gs)
    assert 180 <= clock.now <= 205
    assert len(gs.conn.requests) == 1


@pytest.mark.parametrize("ready", [True, False, None])
def test_visible_disaster_pauses_promptly_without_replay_or_dismissal(clock, ready):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 49
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.ready = ready
    gs.conn.ui_processing = True
    gs.conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup", "INFORMATION_POPUPS|DONE"]
    result = play(gs)
    assert "NaturalDisasterPopup" in result
    assert "popup dismiss" in result
    assert "requested from turn 49" in result
    assert clock.now <= 15
    assert gs._pending_end_turn
    assert gs._pending_end_turn_from == 49
    assert not gs.conn.requests
    assert not any("pcall(Close)" in c or "SetHide" in c for c in gs.conn.calls)


def test_diplomacy_takes_priority_when_information_popup_is_also_visible(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 49
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.ui_processing = True
    gs.conn.diplomacy_probe = ["DIPLOMACY|2"]
    gs.conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup", "INFORMATION_POPUPS|DONE"]
    result = play(gs)
    assert "diplomacy response required" in result
    assert gs._pending_end_turn
    assert not gs.conn.requests


def test_popup_closure_confirms_original_request_without_another_submission(clock):
    gs = FakeGameState()
    gs.conn.ui_processing = lambda conn: bool(conn.requests)
    gs.conn.information_popups = [
        "INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup",
        "INFORMATION_POPUPS|VISIBLE|HistoricMoments", "INFORMATION_POPUPS|DONE",
    ]
    first = play(gs)
    assert "NaturalDisasterPopup, HistoricMoments" in first
    assert gs._pending_end_turn and len(gs.conn.requests) == 1
    gs.conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    gs.conn.ui_processing = False
    assert "Turn 50 -> 51" in play(gs)
    assert not gs._pending_end_turn and len(gs.conn.requests) == 1


@pytest.mark.parametrize("popup", ["ProjectBuiltPopup", "NaturalDisasterPopup"])
def test_advanced_ready_turn_keeps_pending_until_native_popup_is_explicitly_closed(clock, popup):
    gs = FakeGameState()
    gs.conn.information_popups = [f"INFORMATION_POPUPS|VISIBLE|{popup}", "INFORMATION_POPUPS|DONE"]
    result = play(gs)
    assert popup in result and "popup dismiss" in result
    assert gs.conn.turn == 51 and gs.turn_pending
    assert gs._pending_end_turn_from == 50 and len(gs.conn.requests) == 1
    assert gs.diff_baselines == []
    assert not any("pcall(Close)" in c or "SetHide" in c for c in gs.conn.calls)
    gs.conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    assert "Turn 50 -> 51" in play(gs)
    assert not gs.turn_pending and len(gs.conn.requests) == 1


@pytest.mark.parametrize("visibility", [[], ["INFORMATION_POPUPS|UNKNOWN"]])
def test_advanced_ready_turn_with_unknown_popup_visibility_cannot_confirm(clock, visibility):
    gs = FakeGameState()
    gs.conn.information_popups = visibility
    result = play(gs)
    assert "WAITING:" in result and gs.turn_pending
    assert gs.diff_baselines == [] and len(gs.conn.requests) == 1
    gs.conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    assert "Turn 50 -> 51" in play(gs)
    assert len(gs.conn.requests) == 1


def test_advanced_ready_turn_popup_probe_timeout_does_not_fall_through_to_confirmation(clock):
    gs = FakeGameState()
    original = gs.conn.execute_write

    async def timeout_popup_query(lua):
        if "INFORMATION_POPUPS" in lua:
            clock.now += et.END_TURN_TIMEOUT_SECONDS + 1
            raise TimeoutError("popup visibility timed out")
        return await original(lua)

    gs.conn.execute_write = timeout_popup_query
    assert "WAITING:" in play(gs)
    assert gs.turn_pending and len(gs.conn.requests) == 1
    assert gs.diff_baselines == []


def test_native_terminal_outcome_precedes_advanced_turn_popup_visibility(clock):
    gs = FakeGameState()
    gs.conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|ProjectBuiltPopup", "INFORMATION_POPUPS|DONE"]
    gs.conn.game_over_status = _game_over("VICTORY", "Sumeria", "VICTORY_TECHNOLOGY", "Gilgamesh", 0)
    result = play(gs)
    assert "VICTORY" in result and not gs.turn_pending
    assert not any("INFORMATION_POPUPS" in c for c in gs.conn.calls)


@pytest.mark.parametrize("visibility", [[], ["INFORMATION_POPUPS|UNKNOWN"],
    ["INFORMATION_POPUPS|VISIBLE|UnrecognizedPopup", "INFORMATION_POPUPS|DONE"]])
def test_unknown_popup_visibility_never_authorizes_advancement(clock, visibility):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 49
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.ui_processing = True
    gs.conn.information_popups = visibility
    result = play(gs)
    assert "WAITING:" in result and "queries failed" in result
    assert gs._pending_end_turn and not gs.conn.requests


def test_visible_disaster_is_reported_when_ui_turn_temporarily_lags(clock):
    gs = FakeGameState()
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 49
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    original = gs.conn.execute_write
    async def delayed_ui(lua):
        if "TURN_UI_READY|" in lua:
            return ["TURN_UI_READY|49|1"]
        return await original(lua)
    gs.conn.execute_write = delayed_ui
    gs.conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup", "INFORMATION_POPUPS|DONE"]
    assert "NaturalDisasterPopup" in play(gs)
    assert clock.now <= 15 and gs._pending_end_turn
    assert not gs.conn.requests


def test_pending_turn_reports_midturn_world_congress_without_resending(clock):
    gs = FakeGameState()
    gs.conn.turn = 67
    gs.conn.ready = False
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 67
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.wc.is_in_session = True
    gs.conn.congress_phase = ["WC_PHASE|true|STAGE1|67|NONE"]
    result = play(gs)
    assert "World Congress" in result and "congress votes" in result
    assert not gs.conn.requests
    assert clock.now < 10


@pytest.mark.parametrize("phase", ["WC_PHASE|true|UNKNOWN|67|NONE", "WC_PHASE|true|STAGE1|67|SUBMIT_REQUESTED", "WC_PHASE|true|STAGE1|67|FAILED"])
def test_uncertain_congress_phase_is_reported_without_replaying_or_guessing(phase, clock):
    gs = FakeGameState()
    gs.conn.ready = False
    gs.conn.turn = 67
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 67
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.congress_phase = [phase]
    assert "World Congress phase/result unknown" in play(gs)
    assert clock.now < 10 and not gs.conn.requests


def test_requested_congress_continuation_only_observes_original_turn_until_ready(clock):
    gs = FakeGameState()
    gs.conn.turn = 67
    gs.conn.ready = False
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 67
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)

    def phase(conn):
        conn.turn, conn.ready = 68, True
        return ["WC_PHASE|true|STAGE1|67|CONTINUE_REQUESTED"]

    gs.conn.congress_phase = phase
    assert "Turn 67 -> 68" in play(gs)
    assert not gs.conn.requests
    assert not gs._pending_end_turn


def test_malformed_congress_read_reports_unknown_instead_of_claiming_no_session(clock):
    gs = FakeGameState()
    gs.conn.ready = False
    gs._pending_end_turn = True
    gs._pending_end_turn_from = 50
    gs._turn_progress.world = ("CIVILIZATION_SUMERIA", 1, 0)
    gs.conn.congress_phase = ["WC_PHASE|truncated"]
    result = play(gs)
    assert "World Congress phase unavailable" in result
    assert clock.now < 10 and not gs.conn.requests


class GameStateConn(FakeConn):
    """The native protocol, exercised through the real GameState interface."""

    def __init__(self):
        super().__init__()
        self.snapshot_turn = None
        self.snapshot_error = False
        self.notification_error = False
        self.victory_error = None
        self.victory_rows = None

    async def execute_write(self, lua):
        if lua == lq.build_overview_query():
            self.calls.append(lua)
            if self.snapshot_error:
                raise LuaError("Snapshot unavailable")
            turn = self.turn if self.snapshot_turn is None else self.snapshot_turn
            research = "Writing" if turn == 50 else "Currency"
            return _json_frame("OVERVIEW_JSON", [[
                "OVERVIEW", turn, 0, "Babylon", "Hammurabi", 100, 5, 10, 5, 0,
                research, "Craftsmanship", 0, 0, 20, 0, 0, 0, 100, 0,
            ]])
        if lua == lq.build_victory_proximity_query():
            self.calls.append(lua)
            if self.victory_error:
                raise self.victory_error
            return _json_frame("VICTORY_JSON", self.victory_rows or _victory_rows(self.turn))
        responses = {
            lq.build_gameover_check(): _game_active(),
            lq.build_diplomacy_session_query(): ["CONTEXT_COMPLETE", *_json_frame(
                "DIPLOMACY_SESSION_JSON",
                [["CONTEXT", "NONE", "NO_OPEN_SESSION"], ["CONTEXT_COMPLETE"]],
            )],
            lq.build_units_query(): unit_frame([]),
            lq.build_cities_query(): _json_frame("CITY_JSON", [["CITY_COUNT", 0]]),
            lq.build_stockpile_query(): [],
        }
        if lua in responses:
            self.calls.append(lua)
            return responses[lua]
        if lua == lq.build_notifications_query() and self.notification_error:
            self.calls.append(lua)
            raise LuaError("Notifications unavailable")
        return await super().execute_write(lua)


def test_real_game_state_keeps_original_baseline_when_overview_observes_pending_turn(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    # An ordinary observation can refresh its cache but cannot rewrite the
    # submitted request's turn-50 facts.
    asyncio.run(gs.get_game_overview(require_snapshot=True))
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert "Research complete: Writing! Now: Currency." in report
    assert len(conn.requests) == 1


@pytest.mark.parametrize("snapshot_turn", [50, 52])
def test_real_game_state_does_not_describe_stale_or_future_snapshot_as_confirmed_turn(clock, snapshot_turn):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.snapshot_turn = snapshot_turn
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert "snapshot unavailable" in report
    assert "Research complete:" not in report
    assert not gs.turn_pending
    assert len(conn.requests) == 1


@pytest.mark.parametrize("failure", ["snapshot", "notifications", "both"])
def test_real_game_state_report_failure_keeps_confirmed_request_retired(clock, failure):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.snapshot_error = failure in {"snapshot", "both"}
    conn.notification_error = failure in {"notifications", "both"}
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert "unavailable" in report
    assert not gs.turn_pending
    conn.ready = False
    assert "not ready" in asyncio.run(gs.end_turn())
    assert len(conn.requests) == 1


def test_real_game_state_unknown_request_blocks_actions_and_saves_until_ready(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.readiness = lambda conn: not conn.requests
    assert "after 180s" in asyncio.run(gs.end_turn())
    assert gs.turn_pending
    calls = len(conn.calls)
    assert "End-turn outcome is pending" in asyncio.run(gs.move_unit(123, 4, 5))
    assert "End-turn outcome is pending" in asyncio.run(gs.save_game("offline_turn_test"))
    assert len(conn.calls) == calls
    conn.readiness = None
    assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending
    assert len(conn.requests) == 1


@pytest.mark.parametrize("pause", ["diplomacy", "congress", "disaster"])
def test_real_game_state_resumes_paused_request_without_resubmitting(clock, pause):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.readiness = lambda conn: not conn.requests
    if pause == "diplomacy":
        conn.diplomacy_probe = ["DIPLOMACY|2"]
    elif pause == "congress":
        conn.congress_phase = lambda conn: [
            f"WC_PHASE|true|STAGE1|{conn.turn}|NONE" if conn.requests
            else "WC_PHASE|false|NONE|50|NONE"
        ]
    else:
        conn.information_popups = ["INFORMATION_POPUPS|VISIBLE|NaturalDisasterPopup", "INFORMATION_POPUPS|DONE"]
    assert "Turn paused" in asyncio.run(gs.end_turn())
    assert gs.turn_pending
    conn.readiness = None
    conn.diplomacy_probe = ["DIPLOMACY_NONE"]
    conn.congress_phase = ["WC_PHASE|false|NONE|51|NONE"]
    conn.information_popups = ["INFORMATION_POPUPS|DONE"]
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert "Research complete: Writing! Now: Currency." in report
    assert not gs.turn_pending
    assert len(conn.requests) == 1


def test_real_game_state_identity_refresh_cannot_retire_or_confirm_an_old_turn_request(clock, monkeypatch):
    from civ_api import game_launcher

    class ChangedWorldConn(GameStateConn):
        seed = 1

        async def execute_write(self, code):
            if "GAMESEED|" in code:
                return [f"GAMESEED|CIVILIZATION_SUMERIA|{self.seed}"]
            return await super().execute_write(code)

        async def disconnect(self):
            pass

    conn = ChangedWorldConn()
    gs = GameState(conn)
    assert asyncio.run(gs.get_game_identity()) == ("sumeria", 1)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    assert gs.turn_pending
    conn.send_error = None
    conn.seed, conn.turn = 2, 100
    assert asyncio.run(gs.get_game_identity()) == ("sumeria", 2)
    assert gs.turn_pending
    result = asyncio.run(gs.end_turn())
    assert "OUTCOME_UNKNOWN" in result
    assert "Turn 50 -> 100" not in result
    assert gs.turn_pending and len(conn.requests) == 1
    assert "End-turn outcome is pending" in asyncio.run(gs.save_game("another_checkpoint"))

    async def stopped():
        raise AssertionError("An ordinary process stop must not bypass the pending turn")

    monkeypatch.setattr(game_launcher, "stop_game", stopped)
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.kill_game())
    assert gs.turn_pending
    # Direct callers use the same explicit checkpoint recovery path as MCP.
    assert "explicit confirmed checkpoint" in asyncio.run(gs.restart_and_load())
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.end_turn())
    assert len(conn.requests) == 1


def test_identity_change_during_pending_read_cannot_confirm_new_world_readiness(clock):
    class PausedObservationConn(GameStateConn):
        seed = 1
        pause = False

        def __init__(self):
            super().__init__()
            self.observing = asyncio.Event()
            self.resume = asyncio.Event()

        async def execute_write(self, code):
            if "GAMESEED|" in code:
                return [f"GAMESEED|CIVILIZATION_SUMERIA|{self.seed}"]
            return await super().execute_write(code)

        async def execute_read(self, code):
            if self.pause and "TURN_STATE|" in code:
                self.observing.set()
                await self.resume.wait()
            return await super().execute_read(code)

    async def scenario():
        conn = PausedObservationConn()
        gs = GameState(conn)
        await gs.get_game_identity()
        conn.send_error = ConnectionError("reply lost")
        assert "result unknown" in await gs.end_turn()
        conn.send_error, conn.pause = None, True
        confirmation = asyncio.create_task(gs.end_turn())
        await conn.observing.wait()
        conn.seed, conn.turn = 2, 100
        await gs.get_game_identity()
        conn.resume.set()
        assert "OUTCOME_UNKNOWN" in await confirmation
        assert gs.turn_pending and len(conn.requests) == 1

    asyncio.run(scenario())


def test_unknown_diplomacy_context_never_releases_end_turn(clock):
    gs = FakeGameState()

    async def unknown_context():
        return lq.DiplomacyContext(reason="MULTIPLE_SESSIONS")

    gs.get_diplomacy_sessions = unknown_context
    assert "UNKNOWN" in play(gs)
    assert not gs.conn.requests


def test_dialogue_appearing_during_the_second_context_read_blocks_end_turn(clock):
    gs = FakeGameState()

    async def dialogue_context():
        return lq.DiplomacyContext(status="DIALOGUE", reason="CURRENT_DIALOGUE_VIEW", sessions=[session()])

    gs.get_pending_deals = dialogue_context
    assert "DIALOGUE" in play(gs)
    assert not gs.conn.requests


def test_current_incoming_blocker_preserves_trade_response_guidance(clock):
    gs = FakeGameState()
    current = session()
    current.deal_summary = "They offer: Great Work x1"

    async def incoming_context():
        return lq.DiplomacyContext(status="INCOMING", sessions=[current])

    gs.get_diplomacy_sessions = incoming_context
    assert "trade pending" in play(gs)
    assert not gs.conn.requests


def test_confirmed_turn_report_adds_readonly_early_victory_warning_once(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    report = play(gs)
    assert "Turn 50 -> 51" in report
    assert "Known rival: space race observed" in report
    assert "0/33.5 VP" in report
    assert not gs.turn_pending and len(conn.requests) == 1
    assert conn.calls.count(lq.build_victory_proximity_query()) == 1
    assert not any("Network.SaveGame" in code or "RequestOperation" in code for code in conn.calls)


@pytest.mark.parametrize("error", [OSError("read dropped"), LuaError("unavailable"), TimeoutError("late")])
def test_victory_read_failure_cannot_undo_confirmed_turn_or_resend(clock, error):
    conn = GameStateConn()
    conn.victory_error = error
    gs = GameState(conn)
    report = play(gs)
    assert "Turn 50 -> 51" in report and "Victory warnings unavailable" in report
    assert not gs.turn_pending and len(conn.requests) == 1
    conn.ready = False
    assert "not ready" in play(gs)
    assert len(conn.requests) == 1
    assert conn.calls.count(lq.build_victory_proximity_query()) == 1


@pytest.mark.parametrize("invalid", ["wrong_turn", "wrong_player", "incomplete", "duplicate", "malformed"])
def test_unbound_or_incomplete_victory_read_is_unknown_after_confirmed_turn(clock, invalid):
    conn = GameStateConn()
    conn.victory_rows = _victory_rows(51)
    if invalid == "wrong_turn": conn.victory_rows[0] = ["VICTORY_CONTEXT", 52, 0]
    if invalid == "wrong_player": conn.victory_rows[0] = ["VICTORY_CONTEXT", 51, 2]
    if invalid == "incomplete": conn.victory_rows.pop()
    if invalid == "duplicate": conn.victory_rows.insert(0, ["VICTORY_CONTEXT", 51, 0])
    if invalid == "malformed": conn.victory_rows[4] = ["VFACT", 1, "Known rival", "truncated"]
    gs = GameState(conn)
    report = play(gs)
    assert "Turn 50 -> 51" in report and "Victory warnings unavailable" in report
    assert "Known rival: space race observed" not in report
    assert not gs.turn_pending and len(conn.requests) == 1


@pytest.mark.parametrize("state", ["unknown", "paused", "terminal"])
def test_unconfirmed_paused_and_terminal_turns_do_not_read_victory_warnings(clock, state):
    conn = GameStateConn()
    gs = GameState(conn)
    if state == "terminal":
        conn.game_over_status = lambda conn: (_game_over(victory="VICTORY_TECHNOLOGY")
                                               if conn.requests else _game_active())
    else:
        conn.readiness = lambda conn: not conn.requests
        if state == "paused": conn.diplomacy_probe = ["DIPLOMACY|2"]
    report = play(gs)
    assert "Turn 50 -> 51" not in report
    assert conn.calls.count(lq.build_victory_proximity_query()) == 0
    assert len(conn.requests) == 1
    assert gs.turn_pending is (state != "terminal")


def test_stalled_victory_read_is_bounded_and_does_not_reopen_confirmed_turn(monkeypatch):
    from civ_api import game_state

    class StalledVictoryConn(GameStateConn):
        async def execute_write(self, code):
            if code == lq.build_victory_proximity_query():
                self.calls.append(code)
                await asyncio.Event().wait()
            return await super().execute_write(code)

    monkeypatch.setattr(game_state, "VICTORY_REPORT_TIMEOUT", .001)
    conn = StalledVictoryConn()
    gs = GameState(conn)
    report = play(gs)
    assert "Turn 50 -> 51" in report and "Victory warnings unavailable" in report
    assert not gs.turn_pending and len(conn.requests) == 1
    assert conn.calls.count(lq.build_victory_proximity_query()) == 1


def test_pending_request_checks_native_world_without_prior_identity_refresh(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.send_error = None
    conn.seed, conn.turn = 2, 100
    result = asyncio.run(gs.end_turn())
    assert "OUTCOME_UNKNOWN" in result
    assert "Turn 50 -> 100" not in result
    assert gs.turn_pending and len(conn.requests) == 1
    assert "End-turn outcome is pending" in asyncio.run(gs.save_game("new_world"))


@pytest.mark.parametrize("field,value", [("seed", 2), ("civ", "CIVILIZATION_BABYLON"), ("player", 1)])
@pytest.mark.parametrize("turn,terminal", [(50, False), (100, False), (100, True)])
def test_changed_world_or_player_never_confirms_original_request(clock, field, value, turn, terminal):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    baseline = gs._turn_progress.baseline
    conn.send_error, conn.turn = None, turn
    setattr(conn, field, value)
    if terminal:
        conn.game_over_status = _game_over()
    result = asyncio.run(gs.end_turn())
    assert "OUTCOME_UNKNOWN" in result and "GAME OVER" not in result
    assert gs.turn_pending and gs._turn_progress.baseline is baseline
    assert len(conn.requests) == 1


def test_status_latches_world_change_even_if_original_identity_reappears(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.send_error, conn.seed = None, 2
    result = asyncio.run(gs.get_turn_status())
    assert "world_identity=mismatch" in result
    assert gs.turn_pending and len(conn.requests) == 1
    conn.seed = 1
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.end_turn())
    assert gs.turn_pending and len(conn.requests) == 1


@pytest.mark.parametrize("rows", [[], ["TURN_WORLD|UNKNOWN"], ["TURN_WORLD|CIVILIZATION_SUMERIA|bad|0|51"],
    ["TURN_WORLD|CIVILIZATION_SUMERIA|1|0|51"] * 2])
def test_missing_or_malformed_identity_preserves_pending_until_original_world_returns(clock, rows):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.send_error = None
    original = conn.world_rows
    conn.world_rows = lambda: rows
    assert "Turn 50 -> 51" not in asyncio.run(gs.end_turn())
    assert gs.turn_pending and len(conn.requests) == 1
    assert "world_identity=unknown" in asyncio.run(gs.get_turn_status())
    conn.world_rows = original
    assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending and len(conn.requests) == 1


def test_pending_without_original_world_is_never_bound_to_first_new_read(clock):
    conn = GameStateConn()
    conn.seed, conn.turn = 2, 100
    gs = GameState(conn)
    gs._pending_end_turn, gs._pending_end_turn_from = True, 50
    assert "world_identity=unknown" in asyncio.run(gs.get_turn_status())
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.end_turn())
    assert gs.turn_pending and not conn.requests


def test_new_request_does_not_combine_worlds_observed_during_preflight(clock):
    conn = GameStateConn()
    original = conn.execute_write
    async def changed_after_snapshot(code):
        result = await original(code)
        if code == lq.build_stockpile_query():
            conn.seed = 2
        return result
    conn.execute_write = changed_after_snapshot
    gs = GameState(conn)
    assert "world identity changed" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending and not conn.requests


def test_pending_read_does_not_combine_gamecore_and_ingame_worlds(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    conn.send_error = None
    original = conn.execute_write
    async def changed_ui(code):
        if "TURN_UI_READY|" in code:
            conn.seed = 2
        return await original(code)
    conn.execute_write = changed_ui
    assert "OUTCOME_UNKNOWN" in asyncio.run(gs.end_turn())
    assert gs.turn_pending and len(conn.requests) == 1


def test_stale_cached_identity_cannot_invalidate_a_request_bound_to_current_world(clock):
    class IdentityConn(GameStateConn):
        async def execute_write(self, code):
            if "GAMESEED|" in code:
                return [f"GAMESEED|{self.civ}|{self.seed}"]
            return await super().execute_write(code)
    conn = IdentityConn()
    gs = GameState(conn)
    assert asyncio.run(gs.get_game_identity()) == ("sumeria", 1)
    conn.seed = 2
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    assert asyncio.run(gs.get_game_identity()) == ("sumeria", 2)
    conn.send_error = None
    assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending and len(conn.requests) == 1


@pytest.mark.parametrize("rows", [[], ["TURN_WORLD|UNKNOWN"], ["TURN_WORLD|CIVILIZATION_SUMERIA|1|not_a_player|50"]])
def test_new_request_requires_original_native_world_identity(clock, rows):
    gs = FakeGameState()
    gs.conn.world_rows = lambda: rows
    assert "world identity unavailable" in play(gs)
    assert not gs.turn_pending and not gs.conn.requests


def test_temporary_identity_read_failure_can_resume_same_world_without_resending(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    baseline, started = gs._turn_progress.baseline, gs._turn_progress.submitted_at
    conn.send_error, conn.read_error = None, ConnectionError("identity temporarily unavailable")
    assert "WAITING:" in asyncio.run(gs.end_turn())
    assert gs.turn_pending and gs._turn_progress.baseline is baseline
    assert gs._turn_progress.submitted_at == started and len(conn.requests) == 1
    conn.read_error = None
    assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending and len(conn.requests) == 1


@pytest.mark.parametrize("world_state", ["original", "foreign", "changes_during_outcome"])
def test_terminal_outcome_requires_original_world_in_same_native_block(clock, world_state):
    from test_terminal_boundary_lua import TerminalConn
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    native = TerminalConn()
    native.lua.execute('''
seed=1
GameConfiguration={GetValue=function() return seed end}
PlayerConfigurations[0].GetCivilizationTypeName=function() return 'CIVILIZATION_SUMERIA' end
''')
    if world_state == "foreign":
        native.lua.execute('seed=2')
    elif world_state == "changes_during_outcome":
        native.lua.execute('Game.GetWinningTeam=function() seed=2;return winner,selector end')
    original = conn.execute_read
    async def native_terminal(code):
        if "Game.GetWinningTeam" in code:
            return await native.execute_read(code)
        return await original(code)
    conn.execute_read = native_terminal
    result = asyncio.run(gs.end_turn())
    if world_state == "original":
        assert "GAME OVER — DEFEAT" in result
        assert not gs.turn_pending
    else:
        assert "OUTCOME_UNKNOWN" in result and "GAME OVER" not in result
        assert gs.turn_pending
    assert len(conn.requests) == 1


def test_matching_readonly_status_cannot_retire_or_rebind_pending_request(clock):
    conn = GameStateConn()
    gs = GameState(conn)
    conn.send_error = ConnectionError("reply lost")
    assert "result unknown" in asyncio.run(gs.end_turn())
    result = asyncio.run(gs.get_turn_status())
    assert "world_identity=match" in result
    assert gs.turn_pending and len(conn.requests) == 1
    conn.send_error = None
    assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert not gs.turn_pending and len(conn.requests) == 1
