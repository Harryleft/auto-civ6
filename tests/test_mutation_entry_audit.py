"""Cross-entry acceptance through public MCP/GameState and the actual Lua builders."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn

run = asyncio.run


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def context(state):
    ctx = make_ctx()
    app_of(ctx).game = state
    return ctx


class ProductionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
city_id=65537; production="UNIT_OLD"; production_deferred=false
city={GetID=function() return city_id end,GetOwner=function() return 0 end}
city.GetBuildQueue=function() return {CanProduce=function() return true end,
 GetTurnsLeft=function() return 3 end,CurrentlyBuilding=function() return production end} end
Players[0].GetCities=function() return {FindID=function() return city end} end
GameInfo.Units={UNIT_WARRIOR={Hash=10}}
CityOperationTypes={BUILD=1,PARAM_UNIT_TYPE='unit',PARAM_INSERT_MODE='insert',VALUE_EXCLUSIVE=1}
CityManager={GetCity=function() return city end,CanStartOperation=function() return true end,
 RequestOperation=function() table.insert(submissions,'production');if not production_deferred then production='UNIT_WARRIOR' end end}
''')

    async def execute_read(self, code):
        return await self.execute_write(code)


def test_production_readback_rejects_same_queue_in_replacement_city():
    conn = ProductionConn(); state = GameState(conn)
    conn.lua.execute('production_deferred=true')
    assert 'OUTCOME_UNKNOWN' in run(state.set_city_production(65537, 'UNIT', 'UNIT_WARRIOR'))
    conn.lua.execute('city_id=131073; production="UNIT_WARRIOR"')
    assert 'OUTCOME_UNKNOWN' in run(state.set_city_production(65537, 'UNIT', 'UNIT_WARRIOR'))
    assert conn.lua.eval('#submissions') == 1

from test_terminal_boundary_lua import SaveBoundaryConn, save_environment
from test_trade_progress import OpenBordersTradeConn, TradeConn, quick_trade


@pytest.fixture
def process_adapter(monkeypatch):
    """Only the native process boundary is replaced; no real game can start/stop."""
    from civ_api import game_launcher
    calls = []
    async def start():
        calls.append('start')
        return game_launcher.ProcessResult(False, 'adapter startup unconfirmed')
    async def stop():
        calls.append('stop')
        return game_launcher.ProcessResult(False, 'adapter shutdown unconfirmed')
    monkeypatch.setattr(game_launcher, 'start_game', start)
    monkeypatch.setattr(game_launcher, 'stop_game', stop)
    return calls


def isolate_disconnect(conn, calls):
    async def disconnect():
        calls.append('disconnect')
    conn.disconnect = disconnect


LIFECYCLE_MUTATIONS = [
    ('kill_game', ()), ('launch_game', ()), ('execute_lua', ('intrusion=true', 'ingame')),
    ('load_game_save', ('checkpoint',)), ('reload_game_save', ('checkpoint',)),
    ('open_world_congress', ()), ('queue_wc_votes', ([],)),
]


@pytest.mark.parametrize('method,args', LIFECYCLE_MUTATIONS + [('dismiss_popup', ()), ('end_turn', ())])
def test_direct_calls_preserve_unknown_save_barrier(method, args, save_environment, process_adapter):
    conn = SaveBoundaryConn(save_environment); state = GameState(conn)
    isolate_disconnect(conn, process_adapter)
    conn.lua.execute('winner=nil; finish_save=false')
    assert 'OUTCOME_UNKNOWN' in run(state.save_game('pending'))
    calls = len(conn.calls)
    assert 'OUTCOME_UNKNOWN' in run(getattr(state, method)(*args))
    assert len(conn.calls) == calls and process_adapter == []
    assert conn.lua.globals().save_requests == 1 and state.save_pending


@pytest.mark.parametrize('method,args', LIFECYCLE_MUTATIONS + [('dismiss_popup', ()), ('end_turn', ())])
def test_direct_calls_preserve_unknown_replacement_barrier(method, args, process_adapter):
    conn = ReadyConn(); state = GameState(conn)
    isolate_disconnect(conn, process_adapter)
    assert 'shutdown unconfirmed' in run(state.kill_game())
    assert state.replacement_pending
    process_adapter.clear()
    assert 'OUTCOME_UNKNOWN' in run(getattr(state, method)(*args))
    assert process_adapter == [] and state.replacement_pending


@pytest.mark.parametrize('mcp_entry', [False, True])
def test_open_borders_alias_reenters_its_original_trade_owner(mcp_entry, quick_trade):
    conn = OpenBordersTradeConn(); state = GameState(conn); ctx = context(state)
    conn.deliver_events = False
    def call():
        return (server.send_diplomatic_action(ctx, 1, 'OPEN_BORDERS') if mcp_entry
                else state.send_diplomatic_action(1, 'OPEN_BORDERS'))
    assert 'OUTCOME_UNKNOWN' in run(call())
    assert state.diplomacy_pending and conn.lua.globals().requests == 1
    other = (server.send_diplomatic_action(ctx, 2, 'OPEN_BORDERS') if mcp_entry
             else state.send_diplomatic_action(2, 'OPEN_BORDERS'))
    assert 'PENDING_TRADE_MISMATCH' in run(other)
    unrelated = (server.send_diplomatic_action(ctx, 1, 'DENOUNCE') if mcp_entry
                 else state.send_diplomatic_action(1, 'DENOUNCE'))
    assert 'OUTCOME_UNKNOWN' in run(unrelated)
    conn.deliver_events = True
    assert run(call()).startswith('ACCEPTED|')
    assert conn.lua.globals().requests == 1
    assert list(conn.lua.globals().sent_actions.values()) == [9, 1]
