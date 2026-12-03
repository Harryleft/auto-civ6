"""Read-only religious defense via public MCP/GameState and executed Lua 5.1."""
import asyncio
from lupa.lua51 import LuaRuntime, LuaError as NativeLuaError

from civ_api import server
from civ_api import GameState
from civ_api import LuaError
from test_server import app_of, make_ctx


class DefenseConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.context = 'InGame'
        self.after_core = None
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.globals().nativeContext = lambda: self.context
        self.lua.execute('''
turn,seed,owner=139,-1896272000,0
coreTurn,coreSeed,coreOwner=139,-1896272000,0
faith,created,inquisition=77,12,false
coreCreated,coreInquisition=12,true
mutations=0
Game={GetLocalPlayer=function() if nativeContext()=='GameCore' then return coreOwner else return owner end end,
 GetCurrentGameTurn=function() if nativeContext()=='GameCore' then return coreTurn else return turn end end}
GameConfiguration={GetValue=function() if nativeContext()=='GameCore' then return coreSeed else return seed end end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return 'CIVILIZATION_SUMERIA' end}}
Locale={Lookup=function(s) return s end}
GameInfo={Religions={[12]={ReligionType='RELIGION_ZOROASTRIANISM'},[7]={ReligionType='RELIGION_PROTESTANTISM'}},
 Units={[1]={UnitType='UNIT_MUSKETMAN',TrackReligion=false,ReligiousStrength=0},
 [2]={UnitType='UNIT_MISSIONARY',TrackReligion=true,ReligiousStrength=100}},
 UnitCommands={UNITCOMMAND_CONDEMN_HERETIC={CommandType='UNITCOMMAND_CONDEMN_HERETIC',Hash=99}}}
religion={GetReligionTypeCreated=function() if nativeContext()=='GameCore' then return coreCreated else return created end end,
 HasLaunchedInquisition=function() if nativeContext()=='GameCore' then return coreInquisition else return inquisition end end,
 GetFaithBalance=function() return faith end,GetReligionInMajorityOfCities=function() return 12 end}
function makeCity(id,name,majority,rows)
 local c={id=id,name=name,majority=majority,rows=rows}
 c.GetID=function(self) return self.id end;c.GetOwner=function() return 0 end
 c.GetName=function(self) return self.name end;c.GetX=function() return 34 end;c.GetY=function() return 26 end
 c.GetPopulation=function() return 5 end
 c.rel={GetMajorityReligion=function() return c.majority end,GetReligionsInCity=function() return c.rows end,
 GetTotalPressureOnCity=function(_,rel) return rel==7 and 6 or 2 end}
 c.GetReligion=function() return c.rel end
 return c
end
cities={makeCity(65536,'Uruk',12,{{Religion=12,Followers=4,Pressure=1200},{Religion=7,Followers=1,Pressure=100}}),
 makeCity(327684,'Lagash',12,{{Religion=12,Followers=3,Pressure=400},{Religion=7,Followers=2,Pressure=350}})}
function makeUnit(id,pid,typ,x,y)
 local u={id=id,owner=pid,typ=typ,x=x,y=y,visible=true,charges=3}
 u.GetID=function(self) return self.id end;u.GetOwner=function(self) return self.owner end
 u.GetType=function(self) return self.typ end;u.GetX=function(self) return self.x end;u.GetY=function(self) return self.y end
 u.GetReligionType=function() return 7 end;u.GetSpreadCharges=function(self) return self.charges end
 u.GetMovesRemaining=function() return 2 end;u.IsReadyToMove=function() return true end
 return u
end
ownUnits={makeUnit(196608,0,1,34,26)}
foreignUnits={makeUnit(262145,1,2,34,26),makeUnit(327682,1,2,80,80)}
Players={[0]={GetCities=function() return {Members=function() return ipairs(cities) end} end,
 GetUnits=function() return {Members=function() return ipairs(ownUnits) end} end,GetReligion=function() return religion end,
 GetStats=function() return {GetNumCitiesFollowingReligion=function() return 9 end} end,
 GetDiplomacy=function() return {IsAtWarWith=function() return false end} end},
 [1]={GetUnits=function() return {Members=function() return ipairs(foreignUnits) end} end}}
PlayersVisibility={[0]={IsVisible=function(_,x,y) return x~=80 end,IsUnitVisible=function() return true end}}
UnitManager={CanStartCommand=function(u,cmd,a,b) assert(cmd==99 and a==false and b==true);return true end,
 RequestOperation=function() mutations=mutations+1;error('read query mutated') end,
 RequestCommand=function() mutations=mutations+1;error('read query mutated') end}
UI={RequestPlayerOperation=function() mutations=mutations+1;error('read query mutated') end,
 SetInterfaceMode=function() mutations=mutations+1;error('read query changed UI') end}
''')

    async def execute_write(self, code):
        self.context = 'InGame'
        self.rows.clear()
        try:
            self.lua.execute(code)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc
        return [r for r in self.rows if r != '---END---']

    async def execute_read(self, code):
        self.context = 'GameCore'
        self.rows.clear()
        self.lua.execute(code)
        rows = [r for r in self.rows if r != '---END---']
        if self.after_core:
            self.lua.execute(self.after_core)
        return rows


def query(conn):
    ctx = make_ctx(); app_of(ctx).game = GameState(conn)
    return asyncio.run(server.get_religion_defense(ctx))


def test_scope_change_is_exposed_even_beside_unknown_field_and_final_restoration():
    conn = DefenseConn()
    conn.lua.execute('coreSeed=4;coreTurn=nil')
    result = query(conn)
    assert 'context_scope=conflicting' in result
    assert 'scope seed mismatch' in result
    assert 'GameCore:start owner=0' in result and 'turn=unknown' in result


def test_unknown_visibility_and_city_getter_report_partial_scan():
    conn = DefenseConn()
    conn.lua.execute('''
PlayersVisibility[0].IsUnitVisible=function() return nil end
Players[0].GetCities=function() error('unavailable') end
''')
    result = query(conn)
    assert 'visible_religious_units_scan=partial' in result
    assert 'unit=262145' not in result
    assert 'owned_city_majorities:' not in result
    assert 'owned_cities_scan=partial' in result


def test_active_congress_raw_rows_are_not_historical_permission_or_guessed_target():
    conn = DefenseConn()
    conn.lua.execute('''
GameInfo.Resolutions={[6]={ResolutionType='WC_RES_WORLD_RELIGION'}}
Game.GetWorldCongress=function() return {
 GetResolutions=function(_,pid) assert(pid==0);return {Stage=2,{Type=6,ChosenOption='LOC_RES_B',ChosenThing='LOC_PROTESTANT',ChosenLabel='LOC_RELIGION'}} end,
 GetMeetingStatus=function() return {TurnsLeft=9} end,
 GetReview=function() mutations=mutations+1;error('historical review must not be used') end} end
UnitManager.CanStartCommand=function() return false end
''')
    result = query(conn)
    assert 'active_world_religion=present' in result
    assert 'ChosenOption=LOC_RES_B ChosenThing=LOC_PROTESTANT ChosenLabel=LOC_RELIGION' in result
    assert 'meeting_turns_left_raw=9 ui_turns_remaining=10' in result
    assert 'native_can_condemn=false' in result
    assert 'target_religion=unknown effect=unknown' in result
    assert 'permission_source=unknown expiry=unknown' in result
    assert conn.lua.eval('mutations') == 0


def test_missing_core_context_remains_partial_without_erasing_ingame_facts():
    class UnavailableCore(DefenseConn):
        async def execute_read(self, code):
            raise OSError('GameCore unavailable')
    conn = UnavailableCore()
    result = query(conn)
    assert 'context_scope=partial' in result
    assert 'inquisition: InGame=false GameCore=unknown' in result
    assert 'unavailable: GameCore: OSError' in result
    assert 'accumulated_pressure=350 incoming_pressure=6' in result
    assert conn.lua.eval('mutations') == 0


def test_native_command_failure_reasons_do_not_become_inferred_permission_source():
    conn = DefenseConn()
    conn.lua.execute("UnitOperationResults={FAILURE_REASONS=4};UnitManager.CanStartCommand=function() return false,{[4]={'LOC_RELIGION_SAME_AS_CITY'}} end")
    result = query(conn)
    assert 'actor=196608 failure_reason=LOC_RELIGION_SAME_AS_CITY' in result
    assert 'permission_source=unknown expiry=unknown' in result


def test_half_owned_city_count_does_not_overrule_native_majority():
    conn = DefenseConn()
    conn.lua.execute('cities[2].majority=7;cities[2].rows[1].Followers=2;cities[2].rows[2].Followers=3')
    result = query(conn)
    assert 'owned_city_majorities: religion=12 count=1 / owned_cities=2' in result
    assert 'owned_city_majorities: religion=7 count=1 / owned_cities=2' in result
    assert 'disagrees with native_majority=12' not in result
    assert 'owned_city_majority_consistency=unknown' in result
