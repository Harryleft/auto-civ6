"""Cumulative spread pressure through public MCP/GameState and native Lua."""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_unit_effect_confirmation import EffectConn


class SpreadPressureConn(EffectConn):
    def __init__(self):
        super().__init__('spread')
        self.lua.execute('''
turn=128;seed=-1896272000
units[196608]=nil;u.id=2686987;units[u.id]=u
u.x=34;u.y=26;u.spreads=3;u.religion=12
city.id=327684;city.owner=0;city.x=34;city.y=26
incomingPressure=5.96875
religionRows={{Religion=-1,Followers=2,Pressure=50},{Religion=8,Followers=1,Pressure=26.078125},{Religion=12,Followers=0,Pressure=17.90625}}
city.GetReligion=function(self) return {
 GetTotalPressureOnCity=function(_,religion) assert(religion==12);return incomingPressure end,
 GetReligionsInCity=function() return religionRows end,
 GetMajorityReligion=function() return self.majority end,
} end
UnitManager.CanStartOperation=function(actor,operation,unused,params,check)
 assert(actor==u and operation==32 and unused==nil and params==false and check==OperationResultsTypes.NO_TARGETS)
 return u.allowed
end
function applySpread()
 Events.UnitOperationStarted.Fire(0,2686987,32)
 u.spreads=u.spreads-1
 religionRows={{Religion=-1,Followers=1,Pressure=50},{Religion=8,Followers=0,Pressure=23.46875},{Religion=12,Followers=2,Pressure=217.90625}}
 if u.spreads==0 then
  units[2686987]=nil;Events.UnitRemovedFromMap.Fire(0,2686987)
 end
end
UnitManager.RequestOperation=function(actor,operation,params)
 table.insert(submissions,{id=actor.id,op=operation,params=params})
 if not deferred then applySpread() end
 if fail_request then error('native spread entered then failed') end
end
''')


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


BAD_RECORDS = [
    'nil', 'false', '17.90625', "'unknown'", '{false}', '{unknown={}}',
    '{{Religion=12,Pressure=17.90625},{Religion=12,Pressure=17.90625}}',
    '{{Religion=8,Pressure=2},{Religion=8,Pressure=2}}',
    '{{Religion=-2,Pressure=0}}', '{{Religion=12.5,Pressure=2}}',
    '{{Pressure=2}}', '{{Religion=12}}', '{{Religion=12,Pressure=-1}}',
    '{{Religion=12,Pressure=0/0}}', '{{Religion=12,Pressure=math.huge}}',
    "{{Religion=12,Pressure='217.90625'}}", '{{Religion=8,Pressure=nil}}',
]


@pytest.mark.parametrize('records', BAD_RECORDS)
def test_incomplete_or_malformed_native_collection_never_becomes_zero_baseline(records):
    conn = SpreadPressureConn(); state = GameState(conn)
    conn.lua.execute('religionRows=' + records)
    assert asyncio.run(state.spread_religion(2686987)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('records', BAD_RECORDS + [
    '{{Religion=12,Pressure=17.90625}}', '{{Religion=12,Pressure=1}}',
    '{{Religion=8,Pressure=500}}', '{}',
])
def test_wrong_or_unconfirmed_cumulative_pressure_cannot_borrow_a_higher_directional_reading(records):
    conn = SpreadPressureConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('applySpread();incomingPressure=999;religionRows=' + records)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_kind == 'spread_religion'


def test_pending_spread_blocks_other_mutations_save_and_turn():
    conn = SpreadPressureConn(); state = GameState(conn); conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert 'PENDING_SPREAD_MISMATCH' in asyncio.run(state.spread_religion(2752523))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.skip_unit(2686987))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('pending_spread'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    conn.lua.execute('applySpread()')
    assert asyncio.run(state.spread_religion(2686987)).startswith('RELIGION_SPREAD|')
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('setup', ['u.kind=nil', 'city.owner=100'])
def test_unreadable_actor_type_or_invalid_city_owner_refuses_before_native_spread(setup):
    conn = SpreadPressureConn(); state = GameState(conn); conn.lua.execute(setup)
    assert asyncio.run(state.spread_religion(2686987)).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions') == 0
