"""Remove heresy through public MCP/GameState and executed native Lua adapters."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


class PurgeConn(EffectConn):
    def __init__(self):
        super().__init__('spread')
        self.lua.execute('''
u.kind=5;u.religion=12;u.spreads=3;u.x=35;u.y=22
GameInfo.Units[5]={UnitType='UNIT_INQUISITOR'}
GameInfo.UnitOperations.UNITOPERATION_REMOVE_HERESY={OperationType='UNITOPERATION_REMOVE_HERESY',Hash=77}
OperationResultsTypes={NO_TARGETS=0}
-- First-party constants observed by native T142 request #101.
UnitOperationResults={PLOTS=1933683541,MODIFIERS=628984671,MODIFIER_IS_TARGET=889110605,
 ADDITIONAL_DESCRIPTION=-1554772595,FAILURE_REASONS=-2028665063}
targets={[1933683541]={300},[628984671]={889110605}}
city.owner=0;city.x=35;city.y=22
religionRows={{Religion=-1,Pressure=40},{Religion=8,Pressure=400},{Religion=9,Pressure=200},{Religion=12,Pressure=100}}
city.GetReligion=function() return {GetReligionsInCity=function() return religionRows end} end
Map.GetPlotByIndex=function(id)
 if id==300 then return {GetX=function() return 35 end,GetY=function() return 22 end} end
end
UnitManager.GetOperationTargets=function(actor,op) assert(actor==u and op==77);return targets end
UnitManager.CanStartOperation=function(actor,op,unused,params,resultType)
 assert(actor==u and op==77 and unused==nil and params==false and resultType==0)
 return u.allowed
end
function applyPurge()
 Events.UnitOperationStarted.Fire(0,196608,77)
 u.spreads=u.spreads-1
 religionRows={{Religion=-1,Pressure=40},{Religion=8,Pressure=120},{Religion=9,Pressure=60},{Religion=12,Pressure=100}}
 if u.spreads==0 then removeUnit() end
end
UnitManager.RequestOperation=function(actor,op,...)
 assert(actor==u and op==77 and select('#',...)==0)
 table.insert(submissions,{id=actor.id,op=op})
 if not deferred then applyPurge() end
 if fail_request then error('native purge entered then failed') end
end
''')


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


def test_known_city_disappearance_cannot_be_restored_to_confirm_original_purge():
    conn = PurgeConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('savedCity=city;city=nil')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('city=savedCity;applyPurge()')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup', [
    'u.spreads=3', 'u.spreads=1',
    'religionRows={{Religion=8,Pressure=400},{Religion=9,Pressure=200},{Religion=12,Pressure=999}}',
    'religionRows={{Religion=8,Pressure=401},{Religion=9,Pressure=60}}',
    'religionRows={{Religion=8,Pressure=120},{Religion=9,Pressure=60},{Religion=10,Pressure=10}}',
    'religionRows=nil',
    'religionRows={{Religion=8,Pressure=120},{Religion=8,Pressure=60}}',
])
def test_charge_and_bound_foreign_pressure_effects_are_required(setup):
    conn = PurgeConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    conn.lua.execute('applyPurge();' + setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('reverse_events', [False, True])
def test_final_charge_requires_original_consuming_event_and_both_unit_views_absent(reverse_events):
    conn = PurgeConn(); state = GameState(conn); conn.lua.execute('u.spreads=1;deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(196608))
    if reverse_events:
        conn.lua.execute('''
units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,196608)
Events.UnitOperationStarted.Fire(0,196608,77)
religionRows={{Religion=8,Pressure=100},{Religion=9,Pressure=50}}
for k,v in pairs(u) do if type(v)=='function' then u[k]=function() error('consumed userdata') end end end
''')
    else:
        conn.lua.execute('applyPurge()')
    result = asyncio.run(state.remove_heresy(196608))
    assert result.startswith('HERESY_REMOVED|unit:196608|religion:12|charges_remaining:0|')
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is None


def test_pending_purge_blocks_other_actor_action_save_and_end_turn():
    conn = PurgeConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    ctx = make_ctx(game=state)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 196608, 'remove_heresy'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.remove_heresy(262144))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx, 196608, 'spread_religion'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.skip_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('pending_purge'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    assert conn.lua.eval('#submissions') == 1
    conn.lua.execute('applyPurge()')
    assert asyncio.run(server.unit_action(ctx, 196608, 'remove_heresy')).startswith('HERESY_REMOVED|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup', [
    'u.x=34',
    'city.owner=1',
    'city=nil',
    'city.id=nil',
    "city.GetOwner=function() error('unknown owner') end",
    'CityManager.GetCityAt=function() return city end;city.x=36',
    'u.allowed=false', 'u.allowed=nil',
    "UnitManager.CanStartOperation=function() error('unknown eligibility') end",
    'UnitManager.CanStartOperation=function() u.x=34;return true end',
    'UnitManager.CanStartOperation=function() city.id=131075;return true end',
    'UnitManager.CanStartOperation=function() city.GetID=function() return nil end;return true end',
    'UnitManager.CanStartOperation=function() city=nil;return true end',
    'UnitManager.CanStartOperation=function() city.owner=1;return true end',
    'UnitManager.CanStartOperation=function() targets={[1933683541]={300}};return true end',
])
def test_description_only_purge_requires_exact_stable_owned_center_and_native_permission(setup):
    conn = PurgeConn(); state = GameState(conn)
    conn.lua.execute("targets={[-1554772595]={'10 followers'}};" + setup)
    result = asyncio.run(server.unit_action(make_ctx(game=state), 196608, 'remove_heresy'))
    assert result.startswith('Error: REMOVE_HERESY_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'UnitOperationResults.PLOTS=nil;UnitOperationResults.MODIFIERS=nil',
    'UnitOperationResults.PLOTS=nil',
    "UnitOperationResults.PLOTS='unknown'",
    "UnitOperationResults.MODIFIERS='unknown'",
    'UnitOperationResults.PLOTS=1.5',
    'UnitOperationResults.MODIFIERS=UnitOperationResults.PLOTS',
    'UnitOperationResults.MODIFIER_IS_TARGET=UnitOperationResults.PLOTS',
    'UnitOperationResults.MODIFIER_IS_TARGET=UnitOperationResults.MODIFIERS',
    'UnitOperationResults.MODIFIERS=nil',
    "UnitOperationResults.PLOTS='unknown';UnitOperationResults.MODIFIERS='unknown'",
    'UnitOperationResults.PLOTS=false;UnitOperationResults.MODIFIERS={}',
    'UnitOperationResults.PLOTS=0/0',
    "UnitOperationResults.PLOTS=''",
    'UnitOperationResults.MODIFIER_IS_TARGET=nil',
    'UnitOperationResults.MODIFIER_IS_TARGET=false',
    'UnitOperationResults.MODIFIER_IS_TARGET=math.huge',
    'UnitOperationResults.ADDITIONAL_DESCRIPTION=UnitOperationResults.PLOTS',
    'UnitOperationResults.ADDITIONAL_DESCRIPTION=UnitOperationResults.MODIFIERS',
])
@pytest.mark.parametrize('target_rows', [
    '{[1933683541]={999},[628984671]={889110605}}',
    "{[-1554772595]={'10 followers'}}",
])
def test_unknown_or_conflicting_native_target_keys_cannot_hide_coordinate_targets(setup, target_rows):
    conn = PurgeConn(); state = GameState(conn)
    conn.lua.execute('targets=' + target_rows + ';' + setup)
    result = asyncio.run(server.unit_action(make_ctx(game=state), 196608, 'remove_heresy'))
    assert result.startswith('Error: REMOVE_HERESY_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None
