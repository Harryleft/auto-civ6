"""复现压力未变化时的信徒增加和末次传播消耗现场。"""
from civ_api import patch_runtime

import asyncio

import pytest
from civ_api import GameState
from test_spread_pressure import SpreadPressureConn
from test_unit_readiness import ReadyConn


class CoreFollowersConn(SpreadPressureConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
core=false;coreFollowers=3;afterFollowers=4;coreRetainsActor=false;delayedDeath=false
u.spreads=1
u.GetReligion=function(self) return {
 GetReligionType=function() return self.religion end,
 GetSpreadCharges=function() if not missingCoreCharges then return self.spreads end end} end
u.IsDelayedDeath=function() return delayedDeath end
local ownedUnits=Players[0].GetUnits
Players[0].GetUnits=function(self)
 if core and coreRetainsActor then return {FindID=function() return u end} end
 return ownedUnits(self)
end
Players[0].GetCities=function() return {
 Members=function() return ipairs({city}) end,
 FindID=function(_,id) if id==327684 then return city end end} end
local uiReligion=city.GetReligion
city.GetReligion=function(self)
 if core then return {GetNumFollowers=function(_,religion)
  assert(religion==12);return coreFollowers
 end} end
 return uiReligion(self)
end
function applySpread()
 Events.UnitOperationStarted.Fire(0,2686987,32)
 u.spreads=u.spreads-1;coreFollowers=afterFollowers
 if u.spreads==0 then units[u.id]=nil;Events.UnitRemovedFromMap.Fire(0,u.id) end
end
''')

    async def execute_read(self, code):
        self.lua.execute("core=true;savedReligionGetter=u.GetReligionType;u.GetReligionType=nil")
        try:
            return await ReadyConn.execute_write(self, code)
        finally:
            self.lua.execute("core=false;u.GetReligionType=savedReligionGetter")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


@pytest.mark.parametrize('core_charges', ['2', '0', '"1"', 'nil'])
def test_live_spread_requires_core_charge_to_match_original_decrement(core_charges):
    conn = CoreFollowersConn()
    conn.lua.execute('''u.spreads=2;afterFollowers=3
u.GetReligion=function(self) return {
 GetReligionType=function() return self.religion end,
 GetSpreadCharges=function() return ''' + core_charges + ''' end} end
''')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1
    assert state.pending_action_summary is not None


@pytest.mark.parametrize('change,restore', [
    ('u.id=123', 'u.id=2686987'), ('u.owner=1', 'u.owner=0'),
    ('u.religion=13', 'u.religion=12'),
])
def test_delayed_death_actor_identity_mismatch_stays_invalid_after_restore(change, restore):
    conn = CoreFollowersConn()
    conn.lua.execute('afterFollowers=3;coreRetainsActor=true;delayedDeath=true;deferred=true')
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute('applySpread();' + change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    conn.lua.execute(restore)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.spread_religion(2686987))
    assert conn.lua.eval('#submissions') == 1
