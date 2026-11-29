"""Semantic boundaries are independent of FireTuner's read/write context names."""
import ast
import asyncio
import inspect
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from civ_api import checkpoints, game_launcher, game_lifecycle, game_state, server
from civ_api import _ActionScope
from civ_api import GameConnection
from civ_api import GameState, _AUDITED_GAME_METHODS, _guard_pending_mutation
from civ_api import OPERATIONS
from civ_api import RuntimeJournal
from civ_api import SubmissionTracker, enter_submission, track_submission
from test_congress_confirmation import PLAN, setup
from test_diplomacy_cleanup import NativeDiplomacy
from test_end_turn import FakeGameState as TurnGame
from test_server import make_ctx


class ReadThenFail:
    def __init__(self):
        self.calls = 0
        self.lua_states = {1: "InGame"}

    async def execute_write(self, *args, **kwargs):
        self.calls += 1
        raise ValueError("fixture read returned malformed facts")

    execute_read = execute_in_state = execute_in_named_state = execute_write


@pytest.mark.parametrize("name, args", [
    ("skip_unit", (1,)), ("end_turn", ()), ("propose_trade", (1, [], [])),
    ("queue_wc_votes", (PLAN,)), ("save_game", ("boundary",)), ("return_to_main_menu", ()),
])
def test_preparation_read_failure_never_crosses_submission(name, args, monkeypatch):
    conn = ReadThenFail()
    state = GameState(conn)
    if name == "return_to_main_menu":
        monkeypatch.setattr(game_lifecycle, "is_in_frontend", conn.execute_read)
    tracker = SubmissionTracker(18)
    try:
        with track_submission(tracker):
            asyncio.run(getattr(state, name)(*args))
    except ValueError as exc:
        assert "fixture read" in str(exc)
    assert conn.calls >= 1
    assert tracker.audited and tracker.state == "not_entered"


@pytest.mark.parametrize("tool, args", [
    ("unit_action", {"unit_id": 1, "action": "skip"}),
    ("end_turn", {}),
    ("propose_trade", {"other_player_id": 1, "offer_gold": 10}),
    ("queue_wc_votes", {"votes": json.dumps(PLAN)}),
    ("save_game", {"save_name": "boundary"}),
    ("load_game_save", {"save_name": "boundary"}),
    ("return_to_main_menu", {}),
])
def test_public_preflight_failure_reports_no_submission_and_releases_intent(tool, args, tmp_path, monkeypatch):
    conn = ReadThenFail()
    journal = RuntimeJournal(tmp_path)
    state = GameState(conn)
    ctx = make_ctx(game=state, journal=journal)
    monkeypatch.setattr(game_lifecycle, "is_in_frontend", conn.execute_read)
    if tool == "load_game_save":
        source = checkpoints.CheckpointSource(("sumeria", 7, 1), "a" * 64, "b" * 32)
        monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "checkpoints")
        monkeypatch.setattr(checkpoints, "verified_checkpoint", lambda *args, **kw: source)
        monkeypatch.setattr(game_state, "LOAD_TIMEOUT", 0.02)
        monkeypatch.setattr(conn, "disconnect", AsyncMock(), raising=False)
    try:
        result = asyncio.run(getattr(server, tool)(ctx, **args))
        assert conn.calls > 0
        assert result.outcome["status"] == "not_submitted"
        assert result.outcome["data"]["submitted"] is False
        assert not state.owned_journal_ids and journal.requests() == []
    finally:
        journal.close()


def test_failed_scope_read_cannot_discard_an_earlier_popup_write(tmp_path, monkeypatch):
    conn = ReadThenFail()
    journal = RuntimeJournal(tmp_path)
    state = GameState(conn)

    async def dismiss():
        enter_submission()  # The move entrypoint may dismiss a popup before reading its scope.

    monkeypatch.setattr(state, "dismiss_popup", dismiss)
    try:
        ctx = make_ctx(game=state, journal=journal)
        result = asyncio.run(server.unit_action(ctx, 1, "move", 1, 1))
        assert result.outcome["data"]["submitted"] is None
        assert conn.calls == 1
        original, = journal.requests()
        assert original["tool"] == "unit_action" and original["state"] == "unknown"
        assert journal.delivery() is None
    finally:
        journal.close()


@pytest.mark.parametrize("entry", ["launch_game", "kill_game"])
def test_process_attempt_survives_zero_lua_sends(entry, monkeypatch):
    conn = GameConnection()
    state = GameState(conn)
    method = "start_game" if entry == "launch_game" else "stop_game"
    monkeypatch.setattr(game_launcher, method, AsyncMock(side_effect=OSError("lost OS reply")))
    transitions = []
    tracker = SubmissionTracker(19, transitions.append)
    with track_submission(tracker), pytest.raises(OSError):
        asyncio.run(getattr(state, entry)())
    assert transitions == [19]
    assert tracker.external and conn.send_attempts == 0


def test_original_congress_owner_completes_on_its_exact_readback():
    conn, state, _ = setup()
    start, observe = SubmissionTracker(7), SubmissionTracker(8)
    with track_submission(start):
        assert "CONTINUE_REQUESTED" in asyncio.run(state.queue_wc_votes(PLAN))
    assert start.state == "entered" and state.owned_journal_ids == {7}
    assert state.pending_recovery_facts["congress"]["journal_id"] == 7
    conn.lua.globals().segment = "TURNSEG_WORLDCONGRESS_2"
    with track_submission(observe):
        assert "WC_STAGE_FINISHED" in asyncio.run(state.queue_wc_votes(PLAN))
    assert observe.completed == {7} and observe.state == "not_entered"
    assert not state.owned_journal_ids and conn.actions == ["continue"]


def test_turn_and_diplomacy_cleanup_confirm_the_original_id():
    gs = TurnGame()
    gs.conn.send_error = ConnectionError("lost")
    start, observe = SubmissionTracker(31), SubmissionTracker(None)
    with track_submission(start):
        asyncio.run(gs.end_turn())
    assert gs._turn_progress.journal_id == 31
    with track_submission(observe):
        assert "Turn 50 -> 51" in asyncio.run(gs.end_turn())
    assert observe.completed == {31} and len(gs.conn.requests) == 1

    conn = NativeDiplomacy()
    cleanup = game_lifecycle.DiplomacyViewCleanup()
    conn.lose_reply = True
    with track_submission(SubmissionTracker(32)):
        assert asyncio.run(cleanup.close(conn)).status == "unknown"
    with track_submission(observe):
        assert asyncio.run(cleanup.close(conn)).status == "confirmed"
    assert observe.completed == {31, 32}
    assert conn.lua.globals().closes == 1


def test_zero_wire_sends_remove_matching_real_action_latch_and_persisted_row(tmp_path, monkeypatch):
    conn = GameConnection()
    monkeypatch.setattr(conn, "ensure_connected", AsyncMock(side_effect=OSError("offline before send")))
    state = GameState(conn)
    monkeypatch.setattr(state._actions, "prepare_scope", AsyncMock(return_value=_ActionScope("CIVILIZATION_SUMERIA", 7, 1, 0)))
    journal = RuntimeJournal(tmp_path)
    try:
        ctx = make_ctx(game=state, journal=journal)
        for _ in range(2):
            result = asyncio.run(server.unit_action(ctx, 1, "skip"))
            assert result.outcome["status"] == "not_submitted"
            assert state.pending_action_kind is None and state.owned_journal_ids == set()
            assert journal.requests() == [] and conn.send_attempts == 0
        assert conn.ensure_connected.await_count == 2
    finally:
        journal.close()


def test_unreviewed_game_method_enters_the_conservative_boundary():
    @_guard_pending_mutation
    async def new_native_tool(self):
        raise ValueError("possibly applied outside FireTuner")

    tracker = SubmissionTracker(17)
    with track_submission(tracker), pytest.raises(ValueError):
        asyncio.run(new_native_tool(GameState(ReadThenFail())))
    assert tracker.state == "entered" and tracker.external


def test_every_public_mutating_dispatch_has_a_submission_owner():
    # Check the methods actually named by each public tool, including the many
    # actions inside unit_action. A newly introduced route needs a reviewed owner
    # or the conservative native wrapper.
    cold = {"restart_and_load", "restart_run"}
    handoff = Path(__file__).resolve().parents[1] / "scripts" / "hotseat_agent.py"
    hotseat = {fn.name: fn for fn in ast.parse(handoff.read_text()).body if isinstance(fn, ast.AsyncFunctionDef)}
    for name, operation in OPERATIONS.items():
        if operation.readonly:
            continue
        if name == "ack_runtime_result":
            assert not operation.game_io
            continue
        if name in {"begin_hotseat_turn", "end_hotseat_turn", "hotseat_actions"}:
            target = "call_tool" if name == "hotseat_actions" else "submit_handoff"
            assert target in ast.unparse(hotseat[name])
            if target == "submit_handoff":
                assert "enter_submission(external=True)" in handoff.read_text()
            continue
        public_fn = getattr(server, name)
        if method := getattr(public_fn, "__game_state_method__", None):
            methods = {method}
        else:
            public = ast.parse(inspect.getsource(public_fn))
            methods = {attr.attr for attr in ast.walk(public) if isinstance(attr, ast.Attribute)
                       and inspect.iscoroutinefunction(getattr(GameState, attr.attr, None))}
        assert methods, name
        for method in methods:
            if method == "confirm_pending_action":
                continue
            if method in cold:
                assert "_cold_load" in inspect.getsource(getattr(GameState, method))
                assert "enter_submission(external=True)" in inspect.getsource(GameState._cold_load)
            elif method in {"end_turn", "dismiss_popup", "save_game"}:
                assert "begin_preparation()" in inspect.getsource(getattr(GameState, method))
            else:
                assert method in _AUDITED_GAME_METHODS or hasattr(getattr(GameState, method), "__wrapped__"), (name, method)


def test_audited_game_methods_reach_a_native_boundary():
    # Follow the owner's actual Python call graph instead of trusting its entry
    # in the reviewed-method list. FireTuner context names say nothing about
    # whether a chunk submits an action.
    from civ_api import ActionLifecycle
    from civ_api import CongressProgress
    from civ_api import DiplomacyProgress
    from civ_api import TurnProgress

    owners = {
        "_actions": ActionLifecycle, "_turn_progress": TurnProgress,
        "_diplomacy_progress": DiplomacyProgress, "_congress_progress": CongressProgress,
    }
    graph = {}
    boundaries = set()
    for owner in [GameState, *owners.values(), game_lifecycle]:
        parsed = ast.parse(inspect.getsource(owner))
        body = parsed.body if owner is game_lifecycle else parsed.body[0].body
        for fn in body:
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            key = owner, fn.name
            edges = graph[key] = set()
            for call in (n.func for n in ast.walk(fn) if isinstance(n, ast.Call)):
                if isinstance(call, ast.Name):
                    if call.id == "enter_submission":
                        boundaries.add(key)
                    edges.add((game_lifecycle, call.id))  # local lifecycle import
                elif isinstance(call, ast.Attribute):
                    target = ast.unparse(call.value)
                    if target == "self":
                        edges.add((owner, call.attr))
                    elif target.removeprefix("self.") in owners:
                        edges.add((owners[target.removeprefix("self.")], call.attr))
                    elif target == "game_lifecycle":
                        edges.add((game_lifecycle, call.attr))
    reachable = set(boundaries)
    while new := {key for key, calls in graph.items() if calls & reachable} - reachable:
        reachable.update(new)
    # The two partial Congress APIs refuse before any I/O. The supported vote
    # entrypoint is queue_wc_votes, which submits one complete explicit plan.
    expected = _AUDITED_GAME_METHODS - {"submit_congress", "vote_world_congress"}
    assert expected <= {name for owner, name in reachable if owner == GameState}


@pytest.mark.parametrize("audited, expected", [(False, "entered"), (True, "not_entered")])
def test_only_opaque_wire_sends_cross_the_conservative_boundary(monkeypatch, audited, expected):
    from civ_api import tuner_client
    from civ_api import begin_preparation

    conn = GameConnection()
    conn._reader = conn._writer = object()
    tracker = SubmissionTracker(4)
    seen = []

    async def lose_reply(*args):
        seen.append((tracker.state, conn.send_attempts))
        raise OSError("fixture transport failure")

    monkeypatch.setattr(tuner_client, "send_message", lose_reply)
    with track_submission(tracker), pytest.raises(OSError):
        if audited:
            begin_preparation()
        asyncio.run(conn._locked_execute(1, "return", 1))
    assert seen == [(expected, 1)]


def test_zero_send_release_cannot_clear_another_owners_request():
    _, state, _ = setup()
    with track_submission(SubmissionTracker(22)):
        asyncio.run(state.queue_wc_votes(PLAN))
    state._turn_progress.journal_id = 21
    state._turn_progress.pending = True
    assert state.owned_journal_ids == {21, 22}
    state.release_unsubmitted(21)
    assert not state.turn_pending and state.congress_pending
    assert state.owned_journal_ids == {22}
