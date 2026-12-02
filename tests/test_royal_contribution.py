"""Royal Society contributions through GameState and the native Lua boundary."""
import asyncio
import pytest

from test_unit_readiness import ReadyConn
from civ_api import GameState

run = asyncio.run


class ContributionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
builder=units[196608];builder.charges=6
builder.GetType=function() return 1 end
builder.GetBuildCharges=function(self) return self.charges end
GameInfo.Units={[1]={UnitType="UNIT_BUILDER"}}
GameInfo.Buildings={BUILDING_GOV_SCIENCE={Index=8}}
GameInfo.Districts={[2]={DistrictType="DISTRICT_SPACEPORT"}}
project={Index=4,Hash=44,ProjectType="PROJECT_LAUNCH_MOON_LANDING",PrereqDistrict="DISTRICT_SPACEPORT"}
GameInfo.Projects=setmetatable({[4]=project},{__call=function() local done=false;return function() if not done then done=true;return project end end end})
progress=100;cost=1000;current=44;royal=true;allowed=true;cityID=65539;cityOwner=0;districtID=9;districtType=2
plot={GetOwner=function() return cityOwner end,GetIndex=function() return 77 end,GetDistrictType=function() return districtType end}
Map={GetPlot=function() return plot end}
district={GetID=function() return districtID end,GetType=function() return districtType end,GetOwner=function() return cityOwner end,GetX=function() return 19 end,GetY=function() return 17 end}
bq={GetCurrentProductionTypeHash=function() return current end,GetProjectProgress=function(_,id) assert(id==4);return progress end,GetProjectCost=function(_,id) assert(id==4);return cost end}
city={GetID=function() return cityID end,GetOwner=function() return cityOwner end,
 GetBuildings=function() return {HasBuilding=function() return royal end} end,
 GetDistricts=function() return {Members=function() return ipairs({district}) end} end,
 GetBuildQueue=function() return bq end}
Cities={GetPlotPurchaseCity=function() return city end}
Players[0].GetCities=function() return {Members=function() return ipairs({city}) end} end
Players[0].GetUnits=function() return {FindID=function(_,id) return units[id] end} end
GameInfo.UnitCommands={UNITCOMMAND_PROJECT_PRODUCTION={Hash=55}}
UnitManager.CanStartCommand=function(u,hash,visible,results) assert(hash==55 and visible==false and results==true);return allowed end
handlers={removed={},completed={},command={},charges={}}
local function event(key) return {Add=function(h) table.insert(handlers[key],h);if event_on_arm then h(0,196608) end end,
 Remove=function(h) for i=#handlers[key],1,-1 do if handlers[key][i]==h then table.remove(handlers[key],i) end end end} end
Events={UnitRemovedFromMap=event('removed'),CityProjectCompleted=event('completed'),UnitCommandStarted=event('command'),UnitChargesChanged=event('charges')}
function emit(key,...) local args={...};local copy={};for _,h in ipairs(handlers[key]) do table.insert(copy,h) end;for _,h in ipairs(copy) do h(unpack(args)) end end
function applyContribution()
 emit('command',0,196608,55);emit('charges',0,196608,0,builder.charges)
 if remove_builder then units[196608]=nil;emit('removed',0,196608)
 else builder.charges=0 end
 if complete_project then progress=0;current=0;emit('completed',0,65539,4)
 else progress=220 end
end
UnitManager.RequestCommand=function(u,hash,params)
 assert(hash==55 and params==nil,'standard UI command has no parameters')
 table.insert(submissions,{id=u:GetID(),op=hash})
 if fail_request then error('native failure after entry') end
 if not deferred then applyContribution() end
 if fail_after_effect then error('native failure before return') end
end
''')


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, 'ACTION_CONFIRM_TIMEOUT', .008)
    monkeypatch.setattr(module, 'ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('setup', [
    'allowed=false', 'allowed=nil', 'royal=false', 'builder.charges=0', 'builder.moves=0',
    'busy=true', 'busy=nil', 'builder.id=262144', 'builder.GetOwner=function() return 1 end',
    'cityOwner=1', 'current=99', 'project.PrereqDistrict="DISTRICT_CAMPUS"',
    'UnitManager.CanStartCommand=nil', 'UnitManager.RequestCommand=nil',
    'Events=nil', 'Events.CityProjectCompleted=nil', 'Events.UnitRemovedFromMap=nil',
    'progress=nil', 'cost=nil', 'bq.GetProjectProgress=function() error("unknown") end',
])
def test_ineligible_or_missing_native_capabilities_never_submit(setup):
    conn = ContributionConn();state = GameState(conn);conn.lua.execute(setup)
    assert run(state.sacrifice_builder_charges(196608)).startswith('Error:')
    assert conn.lua.eval('#submissions') == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change', [
    'builder.id=262144', 'builder.GetOwner=function() return 1 end',
    'cityID=65540', 'cityOwner=1', 'districtID=10', 'districtType=3', 'current=99',
    'seed=99', 'turn=42', 'busy=true', 'busy=nil',
    '__civmcpContribution=nil', '__civmcpContribution.token="other"',
    '__civmcpContribution.returned=false', 'bq.GetProjectProgress=function() error("unknown") end',
])
def test_changed_identity_target_scope_or_missing_receipt_retains_gate(change):
    conn = ContributionConn();state = GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    conn.lua.execute('applyContribution();'+change)
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    assert 'OUTCOME_UNKNOWN' in run(state.skip_unit(65537))
    assert 'OUTCOME_UNKNOWN' in run(state.save_game('no_unknown_contribution'))
    assert 'OUTCOME_UNKNOWN' in run(state.end_turn())
    assert state.pending_action_summary and conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('event', [
    '', "emit('completed',1,65539,4)", "emit('completed',0,65540,4)",
    "emit('completed',0,65539,5)",
])
def test_consumed_builder_and_empty_queue_require_exact_project_completion(event):
    conn = ContributionConn();state = GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    conn.lua.execute("emit('command',0,196608,55);emit('charges',0,196608,0,6);units[196608]=nil;emit('removed',0,196608);current=0;progress=0;"+event)
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    assert state.pending_action_summary
    conn.lua.execute("emit('completed',0,65539,4)")
    assert 'completed:event' in run(state.sacrifice_builder_charges(196608))
    assert conn.lua.eval('#submissions') == 1


def test_events_before_request_entry_do_not_attribute_external_removal():
    conn = ContributionConn();state = GameState(conn);conn.lua.execute('deferred=true;event_on_arm=true')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    conn.lua.execute('units[196608]=nil;progress=220')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('events', [
    "emit('charges',0,196608,0,6)",
    "emit('command',0,0,55);emit('charges',0,196608,0,6)",
    "emit('command',1,196608,55);emit('charges',0,196608,0,6)",
    "emit('command',0,262144,55);emit('charges',0,196608,0,6)",
    "emit('command',0,196608,56);emit('charges',0,196608,0,6)",
    "emit('command',0,196608,55)",
    "emit('command',0,196608,55);emit('charges',1,196608,0,6)",
    "emit('command',0,196608,55);emit('charges',0,0,0,6)",
    "emit('command',0,196608,55);emit('charges',0,262144,0,6)",
    "emit('command',0,196608,55);emit('charges',0,196608,0,5)",
    "emit('command',0,196608,55);emit('charges',0,196608,nil,6)",
    "emit('command',0,196608,55);emit('charges',0,196608,6,6)",
    "emit('command',0,196608,55);emit('charges',0,196608,-1,6)",
    "emit('command',0,196608,55);emit('charges',0,196608,0,6);emit('command',0,196608,56)",
    "seed=99;emit('command',0,196608,55);emit('charges',0,196608,0,6);seed=719665280",
])
def test_missing_or_mismatched_command_consumption_events_cannot_attribute_removal(events):
    conn = ContributionConn();state = GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    conn.lua.execute(events+";units[196608]=nil;emit('removed',0,196608);progress=101")
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    assert state.pending_action_summary and conn.lua.eval('#submissions') == 1


def test_counter_increase_still_confirms_exact_completed_project_after_removal():
    conn = ContributionConn();state = GameState(conn);conn.lua.execute('deferred=true;builder.charges=5')
    assert 'OUTCOME_UNKNOWN' in run(state.sacrifice_builder_charges(196608))
    conn.lua.execute("emit('charges',0,196608,12,7);units[196608]=nil;emit('removed',0,196608);emit('command',0,196608,55);progress=0;current=0;emit('completed',0,65539,4)")
    assert 'SACRIFICED|unit:196608|charges:5|completed:event' == run(state.sacrifice_builder_charges(196608))
    assert conn.lua.eval('#submissions') == 1
