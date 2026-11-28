"""Zero-submission refusals and the native submission boundary, with real SQLite."""

import asyncio

from mcp.types import RequestParams
import pytest

from civ_mcp import server
from civ_mcp.devtools.commands import parse_command
from civ_mcp.devtools.evidence import CommandError
from civ_mcp.game_state import GameState
from civ_mcp.runtime_journal import RuntimeJournal
from test_royal_contribution import ContributionConn
from test_server import app_of, make_ctx


@pytest.mark.parametrize(("command", "tool", "args", "field"), [
    ("unit sacrifice-charges -1", server.unit_action, (-1, "sacrifice_charges"), "unit_id"),
    ("spy action -1 escape:DISTRICT_HARBOR 0 0", server.spy_action,
     (-1, "escape:DISTRICT_HARBOR", 0, 0), "unit_id"),
    ("spy action 0 escape:DISTRICT_CAMPUS 0 0", server.spy_action,
     (0, "escape:DISTRICT_CAMPUS", 0, 0), "action"),
])
def test_static_refusal_reaches_neither_game_nor_journal(tmp_path, command, tool, args, field):
    for suffix in (" --dry-run", " --execute"):
        with pytest.raises(CommandError) as error:
            parse_command(command + suffix)
        assert error.value.details["issues"][0]["path"] == [field]
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(journal=journal)
    result = asyncio.run(tool(ctx, *args))
    assert result.outcome["status"] == "not_submitted"
    assert result.outcome["data"]["submitted"] is False
    assert app_of(ctx).game.calls == []
    assert not journal.path.exists()


@pytest.mark.parametrize("failure", ["prepare-timeout", "prepare-empty", "after-native-effect"])
def test_lost_reply_retains_only_potentially_submitted_action(tmp_path, monkeypatch, failure):
    conn = ContributionConn()
    game = GameState(conn)
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=game, journal=journal)
    execute = conn.execute_write

    async def lose_reply(code):
        rows = await execute(code)
        prefix = "OK:CONTRIBUTION_REQUESTED" if failure == "after-native-effect" else "CONTRIBUTION_PREPARED"
        if any(row.startswith(prefix) for row in rows):
            if failure == "prepare-empty":
                return []
            raise ConnectionError("reply lost")
        return rows

    monkeypatch.setattr(conn, "execute_write", lose_reply)
    try:
        original = asyncio.run(server.unit_action(ctx, 196608, "sacrifice_charges"))
        if failure == "after-native-effect":
            assert original.outcome["status"] == "unknown"
            assert conn.lua.eval("#submissions") == 1
            assert game.pending_action_entity is not None
            assert len(journal.requests()) == 1 and journal.delivery() is None
        else:
            assert original.outcome["status"] == "not_submitted"
            assert original.outcome["data"]["submitted"] is False
            assert conn.lua.eval("#submissions") == 0 and game.pending_action_entity is None
            assert journal.requests() == [] and journal.delivery()["journal_id"] == original.runtime_receipt
            ack = asyncio.run(server.ack_runtime_result(ctx, original.runtime_receipt))
            assert ack.outcome["data"]["acknowledged"] == original.runtime_receipt
            monkeypatch.setattr(conn, "execute_write", execute)
            corrected = asyncio.run(server.unit_action(ctx, 196608, "sacrifice_charges"))
            assert corrected.outcome["status"] == "confirmed" and conn.lua.eval("#submissions") == 1
    finally:
        journal.close()


def test_action_blocked_by_live_turn_leaves_only_original_request(tmp_path):
    journal = RuntimeJournal(tmp_path)
    try:
        ctx = make_ctx(journal=journal)
        app = app_of(ctx)
        journal.claim()
        turn_id = journal.record(app.session_id, "end_turn", {})
        journal.submitting(turn_id)
        journal.unknown(turn_id)
        app.game.owned_journal_ids = {turn_id}
        ctx.request_context.meta = RequestParams.Meta.model_validate({"civ6/requestId": "f" * 32})
        app.game._pending_end_turn = True
        refusal = asyncio.run(server.unit_action(ctx, 196608, "sacrifice_charges"))
        assert refusal.outcome["data"]["blocked_by"] == "turn"
        assert refusal.outcome["data"]["submitted"] is False
        assert app.game.calls == []
        assert [row["journal_id"] for row in journal.requests()] == [turn_id]
        assert journal.delivery()["journal_id"] == refusal.runtime_receipt != turn_id
        asyncio.run(server.ack_runtime_result(ctx, refusal.runtime_receipt))
    finally:
        journal.close()
    restarted = RuntimeJournal(tmp_path)
    try:
        restarted.claim()
        assert restarted.delivery() is None
        assert [row["journal_id"] for row in restarted.requests()] == [turn_id]
    finally:
        restarted.close()


def test_invalid_commands_leave_same_stdio_session_available(tmp_path):
    from test_debug_cli import run_fake

    status, _, events, engine, _ = run_fake(tmp_path,
        "unit sacrifice-charges -1 --execute\nspy action -1 escape:DISTRICT_HARBOR 0 0 --execute\n"
        "pending\nunit move 0 22 9 --execute\nunit move 0 22 9 --execute\nquit\n")
    assert status == "PASS" and engine["submissions"] == 1
    assert [e["code"] for e in events if e["event"] == "command_blocked"] == ["INVALID_DEBUG_ARGUMENT"] * 2
    runtime, = [e["runtime"] for e in events if e["event"] == "pending"]
    assert not runtime["has_pending"] and runtime["crash_recovery"] is None


def test_batch_write_cannot_be_signed_off_by_confirming_a_single_unit(tmp_path, fast_action_confirmation):
    from test_unit_readiness import ReadyConn

    conn = ReadyConn()
    conn.lua.execute("deferred=true")
    journal = RuntimeJournal(tmp_path)
    try:
        ctx = make_ctx(game=GameState(conn), journal=journal)
        ctx.request_context.meta = RequestParams.Meta.model_validate({"civ6/requestId": "e" * 32})
        asyncio.run(server.skip_remaining_units(ctx))
        assert conn.lua.eval("#submissions") == 1
        assert app_of(ctx).game.pending_action_kind == "skip"
        row, = journal.requests()
        assert row["client_request_id"] == "e" * 32 and "action_request_id" not in row
    finally:
        journal.close()
