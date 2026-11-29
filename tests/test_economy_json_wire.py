import asyncio
import json

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, SENTINEL, lua, narrate


class RouteConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute(r'''
local function city(id,name,routes)
 return {GetID=function() return id end,GetName=function() return name end,
  GetTrade=function() return {GetOutgoingRoutes=function() return routes end,
   HasActiveTradingPost=function() return false end} end,
  GetReligion=function() return {GetMajorityReligion=function() return -1 end} end}
end
local function citySet(items)
 return {Members=function() return ipairs(items) end,
  FindID=function(_,id) for _,c in ipairs(items) do if c:GetID()==id then return c end end end}
end
local originYields={{YieldIndex=0,Amount=1},{YieldIndex=2,Amount=2.5}}
local destinationYields={{YieldIndex=1,Amount=3}}
local active={TraderUnitID=101,OriginCityPlayer=0,OriginCityID=10,
 DestinationCityPlayer=1,DestinationCityID=20,OriginYields=originYields,DestinationYields=destinationYields}
local ghost={TraderUnitID=999,DestinationCityPlayer=1,DestinationCityID=20}
local origin=city(10,'Origin|"City"',{active,ghost})
local destination=city(20,'Dest|"City"',{})
local originCities=citySet({origin})
local destinationCities=citySet({destination})
local units={{GetID=function() return 101 end,GetType=function() return 7 end,
  GetX=function() return 0 end,GetY=function() return 0 end},
 {GetID=function() return 102 end,GetType=function() return 7 end,
  GetX=function() return 4 end,GetY=function() return 5 end}}
Players={[0]={GetTrade=function() return {GetOutgoingRouteCapacity=function() return 3 end} end,
  GetCities=function() return originCities end,
  GetUnits=function() return {Members=function() return ipairs(units) end} end},
 [1]={GetCities=function() return destinationCities end,
  GetInfluence=function() return {CanReceiveInfluence=function() return false end} end}}
PlayerConfigurations={[1]={GetCivilizationShortDescription=function() return 'Remote|"Civ"' end}}
Game={GetLocalPlayer=function() return 0 end,GetTradeManager=function() return {} end,
 GetQuestsManager=function() return {} end}
GameInfo={Units={[7]={MakeTradeRoute=true}},Quests={},Religions={}}
Locale={Lookup=function(value) return value end}
''')

    async def execute_read(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return list(self.rows)

    async def execute_write(self, source):
        return await self.execute_read(source)


def _frame(prefix, *rows):
    payload = json.dumps({"schema_version": 1, "rows": list(rows)})
    return [f"{prefix}|{payload}", SENTINEL]


def test_route_lua_json_preserves_ghosts_idle_traders_labels_and_yields():
    status = asyncio.run(GameState(RouteConn()).get_trade_routes())

    assert (status.capacity, status.active_count, status.ghost_count) == (3, 1, 1)
    active, idle = status.traders
    assert active.unit_id == 101 and active.on_route is True
    assert active.route_origin == 'Origin|"City"'
    assert active.route_dest == 'Dest|"City"'
    assert active.route_owner == 'Remote|"Civ"'
    assert active.origin_yields == "Food:1 Gold:2.5"
    assert active.dest_yields == "Prod:3"
    assert (idle.unit_id, idle.x, idle.y, idle.on_route) == (102, 4, 5, False)
    text = narrate.narrate_trade_routes(status)
    assert "1 ghost route record" in text
    assert 'Origin|"City" -> Dest|"City"' in text


def test_destination_json_preserves_labels_booleans_and_compact_yield_conversion():
    result = lua.parse_trade_destinations_response(_frame(
        "TRADE_DESTINATIONS_JSON",
        ["TDEST_STATUS", "AVAILABLE", ""],
        ["TDEST", 'City "|\\\n', 'Owner "|\\\n', "20,21", False, True, True, True,
         1.5, "Religion A", 2.5, "Religion B", "F1F2P2.5", "G2S1"],
    ))

    destination = result[0]
    assert destination.city_name == 'City "|\\\n'
    assert destination.owner_name == 'Owner "|\\\n'
    assert (destination.x, destination.y) == (20, 21)
    assert destination.is_domestic is False
    assert destination.is_city_state is True
    assert destination.has_quest is True
    assert destination.has_trading_post is True
    assert (destination.pressure_out, destination.pressure_in) == (1.5, 2.5)
    assert destination.origin_yields == "Food:3 Prod:2.5"
    assert destination.dest_yields == "Gold:2 Sci:1"


def test_short_json_destination_keeps_model_defaults():
    result = lua.parse_trade_destinations_response(_frame(
        "TRADE_DESTINATIONS_JSON", ["TDEST", "Known", "Civ", "20,20", True]
    ))

    destination = result[0]
    assert destination.is_domestic is True
    assert destination.is_city_state is False
    assert destination.has_quest is False
    assert destination.has_trading_post is False
    assert destination.origin_yields == destination.dest_yields == ""
    assert destination.pressure_out == destination.pressure_in == 0.0


def test_json_unavailable_reason_can_contain_delimiters():
    with pytest.raises(ValueError, match="not ready \\| active orders"):
        lua.parse_trade_destinations_response(_frame(
            "TRADE_DESTINATIONS_JSON",
            ["TDEST_STATUS", "UNAVAILABLE", "not ready | active orders"],
        ))


@pytest.mark.parametrize("prefix,parser", [
    ("TRADE_ROUTES_JSON", lua.parse_trade_routes_response),
    ("TRADE_DESTINATIONS_JSON", lua.parse_trade_destinations_response),
])
def test_trade_json_envelope_is_strict(prefix, parser):
    with pytest.raises(ValueError, match=f"Malformed {prefix} row envelope"):
        parser([f"{prefix}|{{}}", SENTINEL])
