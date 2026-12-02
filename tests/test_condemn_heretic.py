"""Condemn heretic through public MCP/GameState and the native Lua boundary."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


class CondemnConn(EffectConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=127;seed=-1896272000
units[196608]=nil;u.id=2424845;units[u.id]=u
u.kind=51;u.x=34;u.y=23;u.moves=1
GameInfo.Units[51]={UnitType='UNIT_MUSKETMAN',TrackReligion=false,ReligiousStrength=0}
GameInfo.Units[4]={UnitType='UNIT_APOSTLE',TrackReligion=true,ReligiousStrength=110}
GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC={CommandType='UNITCOMMAND_CONDEMN_HERETIC',Hash=-597630620,Index=15}
Events.UnitCommandStarted=event()
enemy={id=5767168,owner=1,kind=4,religion=8,x=34,y=23}
for _,name in ipairs({'GetID','GetOwner','GetType','GetReligionType','GetX','GetY'}) do enemy[name]=u[name] end
units[enemy.id]=enemy
Players[1]={GetUnits=function() return {FindID=function(_,id) local unit=units[id];if unit and unit.owner==1 then return unit end end} end}
UnitManager.GetUnit=function(owner,id)
 for _,unit in pairs(units) do if unit.owner==owner and unit.id%65536==id then return unit end end
end
visible=true
PlayersVisibility={[0]={IsVisible=function(_,x,y) assert(x==34 and y==23);return visible end}}
MapLayers={ANY=-1,RELIGIOUS=3}
Units={GetUnitsInPlotLayerID=function(x,y,layer)
 assert(x==34 and y==23 and layer==-1)
 local result={}
 for _,unit in pairs(units) do if unit.x==x and unit.y==y then table.insert(result,unit) end end
 return result
end}
UnitManager.CanStartCommand=function(actor,command,visibleOnly,results)
 assert(actor==u and command==-597630620 and visibleOnly==false and results==true)
 return u.allowed
end
function applyCondemn()
 Events.UnitCommandStarted.Fire(0,2424845,-597630620,0)
 units[5767168]=nil
 Events.UnitRemovedFromMap.Fire(1,5767168)
end
UnitManager.RequestCommand=function(actor,command,params)
 assert(actor==u and params==nil)
 table.insert(submissions,{id=actor.id,op=command})
 if not deferred then applyCondemn() end
 if fail_request then error('native command entered then failed') end
end
''')


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('setup', [
    'u.allowed=false', 'u.allowed=nil', 'u.allowed=1', 'busy=true',
    'UnitManager.CanStartCommand=nil',
    "UnitManager.CanStartCommand=function() error('unreadable') end",
    'UnitManager.RequestCommand=nil', 'GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC=nil',
    'GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC.Hash=nil',
    'GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC.Hash=0/0',
    'GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC.Index=nil',
    "GameInfo.UnitCommands.UNITCOMMAND_CONDEMN_HERETIC.CommandType='UNITCOMMAND_DELETE'",
    'visible=false', 'visible=nil', 'Units.GetUnitsInPlotLayerID=nil', 'units[5767168]=nil',
    'enemy.owner=0', 'enemy.owner=nil', 'enemy.kind=51', 'enemy.kind=999',
    'enemy.religion=nil', 'enemy.religion=0', 'enemy.x=35',
    'GameInfo.Units[4].TrackReligion=nil', 'GameInfo.Units[4].ReligiousStrength=nil',
    'u.owner=1', 'u.id=2490381', 'u.kind=nil', 'u.x=nil', 'u.y=nil',
    'Events.UnitCommandStarted=nil', 'Events.UnitRemovedFromMap=nil',
    "another={};for k,v in pairs(enemy) do another[k]=v end;another.id=5832704;units[another.id]=another",
])
def test_unavailable_ambiguous_or_native_ineligible_condemnation_is_zero_submission(setup):
    conn = CondemnConn(); state = GameState(conn); conn.lua.execute(setup)
    result = asyncio.run(server.unit_action(make_ctx(game=state), 2424845, 'condemn_heretic'))
    assert result.startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


def test_native_command_throw_after_entry_stays_unknown_and_does_not_replay():
    conn = CondemnConn(); state = GameState(conn); conn.lua.execute('fail_request=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.condemn_heretic(2424845))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.condemn_heretic(2424845))
    assert conn.lua.eval('#submissions') == 1


def test_pending_condemnation_blocks_other_mutations_save_and_turn_without_retargeting():
    conn = CondemnConn(); state = GameState(conn); ctx = make_ctx(game=state)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 2424845, 'condemn_heretic'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.condemn_heretic(2490381))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 2424845, 'activate'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.skip_unit(2424845))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('pending_condemn'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    conn.lua.execute('applyCondemn()')
    assert asyncio.run(state.condemn_heretic(2424845)).startswith('HERETIC_CONDEMNED|')
    assert conn.lua.eval('#submissions') == 1
