"""Public input boundaries and owner ordering on direct and MCP gameplay paths."""

import asyncio

import pytest

from civ_mcp import server
from civ_mcp.devtools.commands import parse_command
from civ_mcp.devtools.evidence import CommandError
from civ_mcp.game_state import GameState
from test_knowledge_mcp import session_run
from test_server import FakeConn, FakeGameState, make_ctx


def test_entity_ids_rejected_by_wire_before_journal_or_game(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    monkeypatch.setattr(server, "runtime_directory", lambda: runtime)

    async def scenario(session):
        for tool, arguments in [
            ("unit_action", {"unit_id": -1, "action": "sacrifice_charges"}),
            ("spy_action", {"unit_id": True, "action": "travel", "target_x": 1, "target_y": 2}),
            ("city_action", {"city_id": "1", "action": "keep"}),
            ("get_gp_advisor", {"unit_index": -3}),
            ("set_unit_formation", {"unit_id": 0, "action": "corps", "target_unit_id": -1}),
            ("respond_to_diplomacy", {"other_player_id": False, "response": "accept"}),
            ("get_decision_context", {"city_ids": [0, -1]}),
            ("choose_artifact", {"unit_id": 1, "artifact_index": 2, "player_id": 64}),
        ]:
            result = await session.call_tool(tool, arguments)
            assert result.isError, tool
            assert not runtime.exists()

    logger = session_run(monkeypatch, FakeGameState(), scenario)
    assert logger.tool_calls == []


@pytest.mark.parametrize(("command", "field"), [
    ("city production 0 --item UNIT_SETTLER", "item_type"),
    ("city production 0 --item-type UNIT", "item_name"),
    ("city production 0 --item-type UNIT --item bad", "item_name"),
    ("spy action 0 escape: 0 0 --execute", "action"),
    ("spy action 0 escape 0 0 --execute", "action"),
    ("city focus -1 food --execute", "city_id"),
])
def test_named_command_rejects_bad_entity_or_incomplete_selection(command, field):
    with pytest.raises(CommandError) as error:
        parse_command(command)
    assert error.value.details["issues"][0]["path"] == [field]


def test_direct_owner_and_mcp_preserve_confirmation_order(monkeypatch):
    calls = []
    game = GameState(FakeConn())

    async def congress():
        calls.append("congress")
        return "ERR:OUTCOME_UNKNOWN|original Congress request"

    monkeypatch.setattr(type(game), "congress_pending", property(lambda _: True))
    monkeypatch.setattr(game, "congress_gate", congress)
    game._pending_end_turn = True
    ctx = make_ctx(game=game)

    direct = asyncio.run(game.upgrade_unit(0))
    assert "End-turn outcome is pending" in direct
    assert calls == []

    wire = asyncio.run(server.upgrade_unit(ctx, 0))
    assert wire.outcome["data"]["blocked_by"] == "congress"
    assert calls == ["congress"]

    game._pending_load = True
    wire = asyncio.run(server.upgrade_unit(ctx, 0))
    assert wire.outcome["data"]["blocked_by"] == "replacement"
    assert calls == ["congress"]
