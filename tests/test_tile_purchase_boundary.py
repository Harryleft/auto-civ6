"""Regressions at the transport and SQLite boundaries of a tile purchase."""
import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from civ_mcp import lua, server
from civ_mcp.game_state import GameState
from civ_mcp.native_action_recovery import NativePurchaseWitness
from civ_mcp.runtime_journal import RuntimeJournal
from test_server import app_of, make_ctx
from test_tile_purchase_confirmation import TileConn


@pytest.mark.parametrize("lose_reply", [False, True])
def test_purchase_send_callback_is_called_and_awaited_once(lose_reply):
    ctx = make_ctx()
    conn = TileConn()
    conn.lose_reply = lose_reply
    app_of(ctx).game = GameState(conn)
    execute = conn.execute_write
    send = AsyncMock(wraps=execute)

    # Purchases and readbacks share the InGame connection. Count only sends.
    def route(code):
        if "CityManager.RequestCommand(" in code:
            return send(code)
        return execute(code)

    conn.execute_write = route
    result = asyncio.run(server.purchase_tile(ctx, 65537, 11, 10))
    if lose_reply:
        assert result.outcome["status"] == "unknown"
        result = asyncio.run(server.purchase_tile(ctx, 65537, 11, 10))
    assert result.outcome["status"] == "confirmed"
    send.assert_called_once()
    send.assert_awaited_once_with(*send.call_args.args)
    assert conn.lua.eval("#submissions") == 1


def test_journal_write_error_stops_tile_before_native_dispatch(tmp_path):
    ctx = make_ctx()
    app = app_of(ctx)
    conn = TileConn()
    conn.is_connected = True
    app.game = GameState(conn)
    app.journal = RuntimeJournal(tmp_path)
    app.game.record_native_action = Mock(side_effect=OSError("journal full"))
    try:
        result = asyncio.run(server.purchase_tile(ctx, 65537, 11, 10))
        assert result.outcome["status"] == "not_submitted"
        assert conn.lua.eval("#submissions") == 0
    finally:
        app.journal.close()


def test_tile_witness_binds_exact_id_even_among_identical_intents(tmp_path):
    from civ_mcp.actions import _ActionScope

    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        args = {"city_id": 65537, "x": 11, "y": 10}
        first, second = [journal.record("session", "purchase_tile", args) for _ in range(2)]
        witness = NativePurchaseWitness("purchase_tile", (65537, 11, 10), "a" * 32, first)
        journal.record_native_action(witness, "b" * 32, _ActionScope("CIVILIZATION_SUMERIA", 1, 41, 0))
        assert journal.native_action(first)["request_id"] == "b" * 32
        assert journal.native_action(second) is None
    finally:
        journal.close()


def test_legacy_witness_can_only_observe_matching_effect():
    token = "a" * 32
    record = {"kind": "purchase_tile", "args": [65537, 11, 10], "token": token,
              "request_id": "b" * 32, "scope": ["CIVILIZATION_SUMERIA", "719665280", "41", "0"]}
    witness = NativePurchaseWitness.decode(record)
    assert witness.command_matches("purchase_tile", {"city_id": 65537, "x": 11, "y": 10})
    assert not witness.command_matches("purchase_tile", {"city_id": 1, "x": 11, "y": 10})
    assert not witness.command_matches("purchase_tile", {"city_id": 65537.0, "x": 11, "y": 10})
    row = f"TILE_PURCHASE_CONFIRMED|{token}|65537|11|10|cost:35.25|gold:120.5->85.25"

    def confirm(rows):
        return lua.parse_tile_purchase_confirmation(rows, witness.token, *witness.args)

    assert confirm([row]) == "TILE_PURCHASED|(11,10)|city:65537|cost:35.25|gold:120.5->85.25"
    assert confirm([row, row]) is None
    assert confirm([row, f"TILE_PURCHASE_OBSERVED|{token}|CORE_BUSY_OR_UNKNOWN"]) is None
    assert confirm([row.replace("85.25", "85.5")]) is None
    assert confirm([row.replace("65537", "1")]) is None
    assert confirm([row.replace("120.5->85.25", "1e999->1e999")]) is None
