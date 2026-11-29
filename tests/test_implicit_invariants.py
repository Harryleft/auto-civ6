"""Offline regression tests for implicit cross-module invariants I-1 through I-6."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from civ_api import checkpoints
from civ_api import CongressProgress, CongressRequest
from civ_api import NativeEffectWitness
from civ_api import DebugSession
from civ_api import Evidence
from civ_api import DiplomacyProgress, TradeAttempt
from civ_api import TurnProgress, TurnStatus
from civ_api import GameState
from civ_api import GameLogger
from civ_api import NativePurchaseWitness
from civ_api import RuntimeJournal
from civ_api import AppContext, _logged


def _ready_turn_status(world: tuple[str, int, int], turn: int) -> TurnStatus:
    return TurnStatus(
        world=world,
        observed_turn=turn,
        local_turn_active=True,
        local_turn_complete=True,
        ui_processing=False,
        has_sent_turn_complete=False,
        errors=[],
    )


# ---------------------------------------------------------------------------
# I-1: Journal-Owner Consistency when end_turn observes external advance
# ---------------------------------------------------------------------------


def test_i1_external_turn_advance_retains_journal_row_and_pending_status(tmp_path, monkeypatch):
    from civ_api import end_turn as et_mod

    journal = RuntimeJournal(tmp_path / "runtime")
    conn = SimpleNamespace(send_attempts=0, controller_epoch=None, is_connected=True)
    game = GameState(conn)
    game.record_native_action = journal.record_native_action

    world = ("CIVILIZATION_SUMERIA", 719665280, 0)
    statuses = [_ready_turn_status(world, 5), _ready_turn_status(world, 6), _ready_turn_status(world, 6)]

    async def fake_read(_gs, world_observer=None):
        return statuses.pop(0) if statuses else _ready_turn_status(world, 6)

    game.check_game_over = AsyncMock(return_value=None)
    game.capture_turn_snapshot = AsyncMock(return_value=None)
    game._diplomacy_progress.ensure_observer = AsyncMock(return_value=True)
    conn.execute_read = AsyncMock(return_value=["GAME_OVER|" + json.dumps({"schema_version": 1, "rows": [["GAME_ACTIVE"]]}), "TURN_WORLD|0|CIVILIZATION_SUMERIA|719665280"])

    monkeypatch.setattr(et_mod, "read_turn_status", fake_read)
    monkeypatch.setattr(et_mod, "_check_blockers", AsyncMock(return_value=None))
    monkeypatch.setattr(et_mod, "visible_information_popups", AsyncMock(return_value=["EraCompletePopup"]))
    monkeypatch.setattr(et_mod, "_check_mid_turn_diplomacy", AsyncMock(return_value=(None, False)))

    logger = GameLogger(path=tmp_path / "actions.jsonl")
    app = AppContext(game=game, logger=logger, journal=journal)
    ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app, meta=None))
    try:
        result = asyncio.run(_logged(ctx, "end_turn", {}, lambda: game.end_turn()))
        active_rows = journal.requests()

        assert game.turn_pending is True
        assert game._turn_progress.journal_id is not None
        assert len(active_rows) == 1
        assert active_rows[0]["journal_id"] == game._turn_progress.journal_id
        assert active_rows[0]["state"] == "unknown"
        assert result.outcome["status"] == "pending"
        assert result.outcome["data"].get("blocked_by") == "popup"
    finally:
        journal.close()


# ---------------------------------------------------------------------------
# I-2: Congress confirm_hotseat_handoff respects world_invalidated latch
# ---------------------------------------------------------------------------


def test_i2_congress_hotseat_handoff_respects_scope_invalidation():
    cp = CongressProgress()
    cp.request = CongressRequest(
        kind="votes",
        token="abcd1234",
        intent='{"a":1}',
        world=("0", "CIVILIZATION_SUMERIA", "719665280"),
        turn=30,
        stage="STAGE1",
        journal_id=7,
    )
    cp.invalidate_scope()
    assert cp.request.invalidated is True
    assert cp.request.world_invalidated is True

    conn = SimpleNamespace(
        execute_write=AsyncMock(
            return_value=["HS_HANDOFF|from:0|to:1|turn:30|both_human:true|via:WORLD_CONGRESS|token:abcd1234"]
        )
    )
    result = asyncio.run(cp.confirm_hotseat_handoff(conn))

    assert result.startswith("ERR:OUTCOME_UNKNOWN|")
    assert cp.pending is True
    assert conn.execute_write.await_count == 0


def test_i2_congress_seed_change_in_confirm_blocks_later_hotseat_handoff():
    cp = CongressProgress()
    cp.request = CongressRequest(
        kind="votes",
        token="abcd1234",
        intent='{"a":1}',
        world=("0", "CIVILIZATION_SUMERIA", "719665280"),
        turn=30,
        stage="STAGE1",
        journal_id=7,
    )
    # Observe a different seed during confirm()
    foreign_conn = SimpleNamespace(
        execute_write=AsyncMock(return_value=["WC_SCOPE|1|CIVILIZATION_SWEDEN|999999|30|STAGE1"])
    )
    assert asyncio.run(cp.confirm(foreign_conn)).startswith("ERR:OUTCOME_UNKNOWN|")
    assert cp.request.world_invalidated is True

    # Even if a matching handoff receipt appears later, it must be rejected without I/O.
    handoff_conn = SimpleNamespace(
        execute_write=AsyncMock(
            return_value=["HS_HANDOFF|from:0|to:1|turn:30|both_human:true|via:WORLD_CONGRESS|token:abcd1234"]
        )
    )
    assert asyncio.run(cp.confirm_hotseat_handoff(handoff_conn)).startswith("ERR:OUTCOME_UNKNOWN|")
    assert cp.pending is True
    assert handoff_conn.execute_write.await_count == 0


# ---------------------------------------------------------------------------
# I-3: TurnProgress latches _scope_invalid on turn regression
# ---------------------------------------------------------------------------


def test_i3_turn_regression_latches_scope_invalid_permanently(monkeypatch):
    from civ_api import end_turn as et_mod

    world = ("CIVILIZATION_SUMERIA", 719665280, 0)
    tp = TurnProgress()
    tp.pending = True
    tp.from_turn = 10
    tp.world = world
    tp.submission_confirmed = True

    gs = SimpleNamespace(
        pending_action_summary=None,
        conn=SimpleNamespace(
            execute_read=AsyncMock(return_value=["GAME_OVER|" + json.dumps({"schema_version": 1, "rows": [["GAME_ACTIVE"]]}), "TURN_WORLD|0|CIVILIZATION_SUMERIA|719665280"])
        ),
        report_turn_advance=AsyncMock(return_value="Turn 10 -> 11"),
    )

    # Step 1: Observe turn regression in the same world (e.g. earlier save loaded).
    monkeypatch.setattr(et_mod, "read_turn_status", AsyncMock(return_value=_ready_turn_status(world, 3)))
    first = asyncio.run(tp.execute(gs))
    assert first.outcome["status"] == "unknown"
    assert tp._scope_invalid is True
    assert tp.pending is True

    # Step 2: Even if an alternate timeline later reaches turn 11, confirmation stays refused.
    monkeypatch.setattr(et_mod, "read_turn_status", AsyncMock(return_value=_ready_turn_status(world, 11)))
    monkeypatch.setattr(et_mod, "visible_information_popups", AsyncMock(return_value=[]))
    second = asyncio.run(tp.execute(gs))
    assert second.outcome["status"] == "unknown"
    assert second.outcome["code"] == "OUTCOME_UNKNOWN"
    assert tp.pending is True
    assert gs.report_turn_advance.await_count == 0


# ---------------------------------------------------------------------------
# I-4: DebugSession retains transport_unknown if recovery proof cannot be written
# ---------------------------------------------------------------------------


def test_i4_pending_retains_transport_unknown_when_evidence_write_fails(tmp_path):
    ev = Evidence(tmp_path, "test-run")
    runtime_payload = {
        "schema_version": 1,
        "scope": "server_memory",
        "session_id": "sess1",
        "process_id": 12345,
        "connected": True,
        "pending": {k: False for k in ("action", "turn", "diplomacy", "congress", "save", "replacement", "popup")},
        "has_pending": False,
        "pending_requests": [],
        "supports_client_request_id": True,
        "last_action_confirmation": {
            "version": 1,
            "kind": "action",
            "status": "confirmed",
            "code": None,
            "data": {"request_id": "a" * 32, "submitted": True},
        },
        "crash_recovery": None,
    }
    fake_result = SimpleNamespace(
        isError=False,
        content=[SimpleNamespace(type="text", text=json.dumps(runtime_payload))],
    )
    client = SimpleNamespace(call_tool=AsyncMock(return_value=fake_result))
    events = []
    sess = DebugSession(client, ev, {"tool_calls": 0}, events.append, offline=False)
    sess.identity = ("sess1", 12345)
    original_unknown = {"tool": "get_units", "arguments": {}, "action_request_id": "a" * 32}
    sess.transport_unknown = original_unknown
    sess.state["transport_unknown"] = original_unknown

    orig_record = sess._record_receipt

    def failing_record(name, value):
        if name == "transport-recovered":
            return sess._evidence_error(name + ".json", OSError("disk full"))
        return orig_record(name, value)

    sess._record_receipt = failing_record

    asyncio.run(sess.command("pending"))
    ev_pending = [event for event in events if event["event"] == "pending"][-1]

    assert ev_pending["evidence_error"]["file"] == "transport-recovered.json"
    assert ev_pending["recovered_confirmation"] is None
    assert sess.transport_unknown == original_unknown
    assert sess.state["transport_unknown"] == original_unknown


# ---------------------------------------------------------------------------
# I-5: Strict integer checks reject bool/float in witnesses and checkpoints
# ---------------------------------------------------------------------------


def test_i5_strict_int_type_checks_reject_bool_and_float(tmp_path, monkeypatch):
    pw = NativePurchaseWitness("purchase_item", (1, "UNIT", "UNIT_WARRIOR", "YIELD_GOLD"), "a" * 32)
    assert pw.command_matches(
        "purchase_item",
        {"city_id": 1, "item_type": "unit", "item_name": "unit_warrior", "yield_type": "yield_gold"},
    ) is True
    assert pw.command_matches(
        "purchase_item",
        {"city_id": True, "item_type": "UNIT", "item_name": "UNIT_WARRIOR", "yield_type": "YIELD_GOLD"},
    ) is False
    assert pw.command_matches(
        "purchase_item",
        {"city_id": 1.0, "item_type": "UNIT", "item_name": "UNIT_WARRIOR", "yield_type": "YIELD_GOLD"},
    ) is False

    move_w = NativeEffectWitness("move", (1, 0, 1), "b" * 32)
    assert move_w.command_matches("unit_action", {"action": "move", "unit_id": 1, "target_x": 0, "target_y": 1}) is True
    assert move_w.command_matches("unit_action", {"action": "move", "unit_id": True, "target_x": False, "target_y": True}) is False
    assert move_w.command_matches("unit_action", {"action": "move", "unit_id": 1.0, "target_x": 0, "target_y": 1}) is False

    city_w = NativeEffectWitness("city_attack", (1, 0, 1), "c" * 32)
    assert city_w.command_matches("city_attack", {"city_id": 1, "x": 0, "y": 1}) is True
    assert city_w.command_matches("city_attack", {"city_id": True, "x": False, "y": True}) is False

    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path)
    run_id = "1" * 32
    (tmp_path / "current-run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "baseline_sha256": checkpoints.BASELINE_SHA256,
                "civilization": "sumeria",
                "seed": 719665280,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "bool_turn.json").write_text(
        json.dumps(
            {
                "name": "bool_turn_save",
                "run_id": run_id,
                "civilization": "sumeria",
                "seed": 719665280,
                "turn": True,
                "sha256": "d" * 64,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "int_turn.json").write_text(
        json.dumps(
            {
                "name": "valid_turn_save",
                "run_id": run_id,
                "civilization": "sumeria",
                "seed": 719665280,
                "turn": 5,
                "sha256": "e" * 64,
            }
        ),
        encoding="utf-8",
    )
    assert checkpoints.registered_names() == ["valid_turn_save"]


# ---------------------------------------------------------------------------
# I-6: DiplomacyProgress.respond_counter guards against scope_invalid
# ---------------------------------------------------------------------------


def test_i6_respond_counter_rejects_invalidated_scope_without_io_or_mutation():
    dp = DiplomacyProgress()
    dp.observer_scope = "0|CIVILIZATION_SUMERIA|719665280"
    attempt = TradeAttempt(
        token="t1",
        target=2,
        preview=False,
        offer=[],
        request=[],
        phase="COUNTER",
        sid=5,
        original="orig",
        counter="ctr",
        result="COUNTER_OFFER|original",
    )
    dp.trade = attempt
    dp.invalidate_scope()
    assert dp.scope_invalid is True

    conn = SimpleNamespace(execute_in_named_state=AsyncMock(return_value=["TRADE_COUNTER|ctr"]))
    gs = SimpleNamespace(conn=conn)

    res = asyncio.run(dp.respond_counter(gs, target=2, accept=False, expected_fingerprint=None))

    assert res.startswith("ERR:OUTCOME_UNKNOWN|Diplomacy world changed;")
    assert conn.execute_in_named_state.await_count == 0
    assert attempt.phase == "COUNTER"
    assert attempt.result == "COUNTER_OFFER|original"
