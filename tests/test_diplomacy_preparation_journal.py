"""Diplomacy preparation failures may settle only a request with no native submission."""

import asyncio

import pytest

from civ_mcp import server
from civ_mcp.connection import LuaError
from civ_mcp.game_state import GameState
from civ_mcp.runtime_journal import RuntimeJournal
from test_server import make_ctx
from test_trade_progress import AsyncDiplomacyConn, TradeConn


@pytest.mark.parametrize("failure", ["unreadable", "no-dialogue", "unknown-choices"])
def test_dialogue_lookup_settles_zero_submissions(tmp_path, monkeypatch, failure):
    conn = AsyncDiplomacyConn()
    game = GameState(conn)
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=game, journal=journal)

    async def unreadable():
        raise LuaError("session read unavailable")

    try:
        with monkeypatch.context() as before:
            if failure == "unreadable":
                before.setattr(game, "_read_diplomacy_context", unreadable)
            elif failure == "no-dialogue":
                conn.setup("sessions={}")
            refused = asyncio.run(server.respond_to_diplomacy(ctx, 1, "EXIT"))
        assert refused.outcome["status"] == "not_submitted" and refused.outcome["data"]["submitted"] is False
        assert not game.diplomacy_pending and list(conn.lua.globals().mutations.values()) == []
        assert journal.requests() == [] and journal.delivery()["journal_id"] == refused.runtime_receipt
        asyncio.run(server.ack_runtime_result(ctx, refused.runtime_receipt))
        conn.setup('sessions={[1]=71};native_selections={{Key="CHOICE_EXIT"}}')
        conn.statement()
        assert asyncio.run(server.respond_to_diplomacy(ctx, 1, "EXIT")) == "OK:RESPONDED|SESSION_CLOSED"
        assert list(conn.lua.globals().mutations.values()) == ["close"]
    finally:
        journal.close()


@pytest.mark.parametrize(("tool", "args"), [
    (server.respond_to_trade, (1, False)),
    (server.negotiate_incoming_trade, (1, "reviewed")),
    (server.propose_trade, (1, 1)),
])
def test_trade_discovery_failure_keeps_no_detached_owner(tmp_path, monkeypatch, tool, args):
    conn = TradeConn()
    game = GameState(conn)
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=game, journal=journal)

    async def unavailable(*args):
        raise ConnectionError("native view unavailable")

    monkeypatch.setattr(conn, "execute_in_named_state", unavailable)
    monkeypatch.setattr(game, "_read_diplomacy_context", unavailable)
    try:
        result = asyncio.run(tool(ctx, *args))
        assert result.outcome["status"] == "not_submitted" and result.outcome["data"]["submitted"] is False
        assert not game.diplomacy_pending and conn.lua.eval("requests + #sent_actions") == 0
        assert not journal.requests() and journal.delivery()["journal_id"] == result.runtime_receipt
    finally:
        journal.close()


def test_lost_native_diplomacy_response_keeps_owner_and_never_resends(tmp_path, monkeypatch):
    conn = AsyncDiplomacyConn()
    game = GameState(conn)
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(game=game, journal=journal)
    asyncio.run(game.get_diplomacy_sessions())
    conn.statement()
    native_call = conn.execute_in_named_state
    monkeypatch.setattr("civ_mcp.diplomacy.RESPONSE_CONFIRM_SECONDS", 0)

    async def lose_selection_reply(name, source):
        rows = await native_call(name, source)
        if rows == ["DIPLO_RESPONSE|REQUESTED"]:
            raise ConnectionError("reply lost after selection")
        return rows

    async def lose_context_read():
        raise ConnectionError("context lookup unavailable during confirmation")

    monkeypatch.setattr(conn, "execute_in_named_state", lose_selection_reply)
    try:
        for _ in range(2):
            assert "OUTCOME_UNKNOWN" in asyncio.run(server.respond_to_diplomacy(ctx, 1, "POSITIVE"))
            assert journal.requests() and journal.delivery() is None and game.diplomacy_pending
            assert list(conn.lua.globals().mutations.values()) == ["response"]
            monkeypatch.setattr(game, "_read_diplomacy_context", lose_context_read)
    finally:
        journal.close()
