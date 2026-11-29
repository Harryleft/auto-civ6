"""Strategic-map and empire-resource JSON rows through Lua 5.1."""

import json

from lupa.lua51 import LuaRuntime

from civ_api import lua as lq
from test_public_reports import engine


def test_strategic_json_rows_escape_names_and_keep_fog_and_resource_filters():
    lua = LuaRuntime()
    output = []
    lua.globals().print = lambda value: output.append(str(value))
    lua.execute(r'''
Game={GetLocalPlayer=function()return 0 end}
Locale={Lookup=function(value)return value end}
local city={GetX=function()return 0 end,GetY=function()return 0 end,
 GetName=function()return "Kish|\"North\"\nCity"end}
Players={[0]={GetCities=function()return{Members=function()return ipairs({city})end}end,
 GetTechs=function()return{HasTech=function()return false end}end}}
GameInfo={Resources={
 [1]={ResourceType="RESOURCE_IRON",ResourceClassType="RESOURCECLASS_STRATEGIC"},
 [2]={ResourceType="RESOURCE_BANANAS",ResourceClassType="RESOURCECLASS_BONUS"},
},Technologies={}}
local function plot(resource)
 return{GetIndex=function()return 0 end,GetOwner=function()return -1 end,
  GetResourceType=function()return resource end}
end
local plots={["0,0"]=plot(1),["1,0"]=plot(2)}
Map={GetGridSize=function()return 2,1 end,GetPlot=function(x,y)return plots[x..","..y]end}
PlayersVisibility={[0]={IsRevealed=function()return true end}}
''')
    lua.execute(lq.build_strategic_map_query())
    result = lq.parse_strategic_map_response(output)
    assert len(result.fog_boundaries) == 1
    fog = result.fog_boundaries[0]
    assert fog.city_name == 'Kish|"North"\nCity'
    assert (fog.city_x, fog.city_y) == (0, 0)
    assert fog.fog_distances == [3, 3, 3, 3, 3, 3]
    assert result.unclaimed_resources == [
        lq.UnclaimedResource("RESOURCE_IRON", 0, 0, "RESOURCECLASS_STRATEGIC")
    ]
    assert output[-2].startswith("STRATEGIC_JSON|")


def test_strategic_typed_rows_preserve_coordinates_and_fog_distances():
    payload = json.dumps({"schema_version": 1, "rows": [
        ["FOG", "Kish", 0, 0, [3, -1, 4, 3, -1, 4]],
        ["UNCLAIMED", "RESOURCE_IRON", 2, 5, "RESOURCECLASS_STRATEGIC"],
    ]})
    result = lq.parse_strategic_map_response([f"STRATEGIC_JSON|{payload}"])
    assert result.fog_boundaries == [lq.FogBoundary("Kish", 0, 0, [3, -1, 4, 3, -1, 4])]
    assert result.unclaimed_resources == [
        lq.UnclaimedResource("RESOURCE_IRON", 2, 5, "RESOURCECLASS_STRATEGIC")
    ]


def test_empire_json_rows_escape_city_names_and_keep_scan_marker_and_details():
    lua, output = engine(r'''
local tea={Index=1,ResourceType="RESOURCE_TEA",ResourceClassType="RESOURCECLASS_LUXURY"}
GameInfo.Resources=setmetatable({[1]=tea},{__call=function()local done=false;return function()
 if not done then done=true;return tea end end end})
Players[0].GetResources=function()return{IsResourceVisible=function()return true end,
 GetResourceAmount=function()return 2 end}end
local city={GetX=function()return 0 end,GetY=function()return 0 end,
 GetName=function()return "Kish|\"North\"\nCity"end}
Players[0].GetCities=function()return{Members=function()return ipairs({city})end}end
PlayersVisibility[0].IsRevealed=function()return true end
PlayersVisibility[0].IsVisible=function()return true end
local function plot(owner,resource,x)return{GetOwner=function()return owner end,
 GetResourceType=function()return resource end,GetImprovementType=function()return -1 end,
 GetIndex=function()return x end,GetX=function()return x end,GetY=function()return 0 end}end
Map={GetGridSize=function()return 2,1 end,
 GetPlot=function(x,y)if y==0 and (x==0 or x==1)then return plot(x==0 and 0 or 1,x==0 and -1 or 1,x)end end,
 GetPlotDistance=function(a,b,c,d)return math.abs(a-c)+math.abs(b-d)end}
''')
    lua.execute(lq.build_empire_resources_query())
    stock, owned, nearby, luxuries = lq.parse_empire_resources_response(output)
    assert stock == [] and owned == [] and luxuries == {"TEA": 2}
    assert len(nearby) == 1
    resource = nearby[0]
    assert resource.name == "TEA" and resource.resource_class == "luxury"
    assert resource.nearest_city == 'Kish|"North"\nCity' and resource.distance == 1
    assert resource.owner_id == 1 and resource.visible_now is True
    assert resource.improvement_type == "NONE" and resource.pillaged is False
    assert resource.work_unit == "UNIT_BUILDER"
    assert "RESOURCE_SCAN|true|true" in output
    assert output[-3].startswith("EMPIRE_JSON|")
    assert not any(row.startswith("RESOURCE_DETAIL|") for row in output)
