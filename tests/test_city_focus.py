"""Explicit citizen yield targets through GameState and a Lua 5.1 native seam."""
import asyncio
import pytest
from test_unit_readiness import ReadyConn
from civ_api import GameState

run = asyncio.run


class FocusConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
favored,ignored,commands,focus_queue={},{},{},{}
focus_deferred=false;city_missing=false
local names={"YIELD_FOOD","YIELD_PRODUCTION","YIELD_GOLD","YIELD_SCIENCE","YIELD_CULTURE","YIELD_FAITH"}
local yieldRows={}
GameInfo.Yields=setmetatable({}, {__call=function()
 local i=0;return function() i=i+1;return yieldRows[i] end
end})
for i,name in ipairs(names) do
 local row={Index=i-1,YieldType=name};yieldRows[i]=row;GameInfo.Yields[name]=row
 favored[i-1]=false;ignored[i-1]=false
end
citizens={IsFavoredYield=function(_,i) return favored[i] end,
 IsDisfavoredYield=function(_,i) return ignored[i] end}
city={id=262147,owner=0,x=26,y=17,GetID=function(self) return self.id end,
 GetOwner=function(self) return self.owner end,GetX=function(self) return self.x end,
 GetY=function(self) return self.y end,GetCitizens=function() return citizens end}
CityCommandTypes={SET_FOCUS=12,PARAM_FLAGS=1,PARAM_YIELD_TYPE=2,PARAM_DATA0=3}
function applyFocus(command)
 if command.flag==0 then favored[command.yield]=command.value==1
 elseif command.flag==1 then ignored[command.yield]=command.value==1 end
end
CityManager={GetCity=function(owner,id) if not city_missing and owner==city.owner and id==city.id%65536 then return city end end,
 RequestCommand=function(c,kind,params)
  if kind~=12 or (params[3]~=0 and params[3]~=1) then error("official SET_FOCUS requires PARAM_DATA0") end
  local command={flag=params[1],yield=params[2],value=params[3]}
  table.insert(commands,command)
  if focus_deferred then table.insert(focus_queue,command) else applyFocus(command) end
 end}
''')


@pytest.fixture
def quick_focus(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", .015)
    monkeypatch.setattr(module, "ACTION_CONFIRM_INTERVAL", .001)


def test_default_clears_all_favored_and_ignored_then_is_noop():
    conn = FocusConn();state = GameState(conn)
    conn.lua.execute('favored[0]=true;favored[1]=true;ignored[5]=true')
    assert run(state.set_city_focus(262147, "default")).startswith("FOCUS_CLEARED|")
    assert conn.lua.eval('not favored[0] and not favored[1] and not ignored[5]') is True
    assert conn.lua.eval('#commands') == 3
    assert all(command.value == 0 for command in conn.lua.globals().commands.values())
    assert run(state.set_city_focus(262147, "default")).startswith("NO_CHANGE|")
    assert conn.lua.eval('#commands') == 3


@pytest.mark.parametrize('change', [
    'seed=99', 'turn=42', 'city.id=327683', 'city.owner=1', 'city.x=27',
    'city_missing=true', 'favored[0]=nil', '__civmcpCityFocus[3].token="other"',
])
def test_unknown_confirmation_preserves_gate_after_world_city_or_receipt_changes(change, quick_focus):
    conn = FocusConn();state = GameState(conn)
    conn.lua.execute('focus_deferred=true')
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    assert state.pending_action_summary
    assert conn.lua.eval('#commands') == 1
