from __future__ import annotations

import re
import json
import math
from urllib.parse import unquote

from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua._helpers import (
    _ITEM_PARAM_MAP,
    _LUA_KNOWN_RESOURCE,
    _ITEM_TABLE_MAP,
    SENTINEL,
    _bail,
    _bail_lua,
    _lua_get_city,
)
from civ_mcp.lua.models import CityInfo, ProductionOption, PurchaseQuote
from civ_mcp.lua.purchase_facts import LUA_PURCHASE_FACTS
from civ_mcp.lua.resource_facts import LUA_RESOURCE_FACTS
from civ_mcp.observation import Observation


_LUA_CITY_MAJORITY = r'''
local majorityNames = {}
local majorityGameRead, majorityGame = false, nil
local function majorityName(id)
    if id == nil or id < 0 then return nil end
    if majorityNames[id] ~= nil then return majorityNames[id] or nil end
    local value = nil
    pcall(function()
        if not majorityGameRead then majorityGameRead = true; majorityGame = Game.GetReligion() end
        local name = majorityGame:GetName(id)
        if type(name) == "string" and #name > 0 then value = name end
    end)
    majorityNames[id] = value or false
    return value
end
'''


def build_cities_query() -> str:
    return LUA_JSON + _LUA_KNOWN_RESOURCE + LUA_RESOURCE_FACTS + _LUA_CITY_MAJORITY + """
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local hashName = {}
for u in GameInfo.Units() do hashName[u.Hash] = u.UnitType end
for b in GameInfo.Buildings() do hashName[b.Hash] = b.BuildingType end
for d in GameInfo.Districts() do hashName[d.Hash] = d.DistrictType end
for p in GameInfo.Projects() do hashName[p.Hash] = p.ProjectType end
local cityCoords = {}
local cityCount = 0
for i, c in Players[me]:GetCities():Members() do
    cityCount = cityCount + 1
    local nm = Locale.Lookup(c:GetName()):gsub("|", "/"):gsub("[\\r\\n]", " ")
    local bq = c:GetBuildQueue()
    local producing = "nothing"
    local turnsLeft = 0
    if bq:GetSize() > 0 then
        local h = bq:GetCurrentProductionTypeHash()
        if h == 0 then
            producing = "CORRUPTED_QUEUE"
        else
            producing = hashName[h] or "UNKNOWN"
        end
        turnsLeft = bq:GetTurnsLeft()
    end
    local g = c:GetGrowth()
    local amTotal = g:GetAmenities()
    local defStr, garHP, garMax, wallHP, wallMax = 0, 0, 0, 0, 0
    local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
    for _, d in c:GetDistricts():Members() do
        if d:GetType() == ccIdx then
            local ok, _ = pcall(function()
                defStr = d:GetDefenseStrength() or 0
                garMax = d:GetMaxDamage(DefenseTypes.DISTRICT_GARRISON) or 0
                garHP = garMax - (d:GetDamage(DefenseTypes.DISTRICT_GARRISON) or 0)
                wallMax = d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0
                wallHP = wallMax - (d:GetDamage(DefenseTypes.DISTRICT_OUTER) or 0)
            end)
            break
        end
    end
    local cityTargets = {}
    local cityTargetsKnown = wallMax == 0
    if wallMax > 0 then
        local ok = pcall(function()
            local result = CityManager.GetCommandTargets(c, CityCommandTypes.RANGE_ATTACK, {})
            assert(type(result) == "table")
            local plots = result[CityCommandResults.PLOTS]
            local modifiers = result[CityCommandResults.MODIFIERS]
            assert(type(plots) == "table" and type(modifiers) == "table" and #plots == #modifiers)
            for index, plotIndex in ipairs(plots) do
                if modifiers[index] == CityCommandResults.MODIFIER_IS_TARGET then
                    local plot = Map.GetPlotByIndex(plotIndex)
                    assert(plot and PlayersVisibility[me]:IsVisible(plotIndex) ~= nil)
                    if PlayersVisibility[me]:IsVisible(plotIndex) then
                        local tx, ty = plot:GetX(), plot:GetY()
                        local params = {[CityCommandTypes.PARAM_X]=tx,[CityCommandTypes.PARAM_Y]=ty}
                        local allowed = CityManager.CanStartCommand(c, CityCommandTypes.RANGE_ATTACK, params)
                        assert(type(allowed) == "boolean")
                        if allowed then
                            local units = Map.GetUnitsAt(tx, ty)
                            if units then for other in units:Units() do
                                local atWar = Players[me]:GetDiplomacy():IsAtWarWith(other:GetOwner())
                                assert(type(atWar) == "boolean")
                                local visible=PlayersVisibility[me]:IsUnitVisible(other)
                                assert(type(visible)=="boolean", "UNIT_VISIBILITY_UNKNOWN")
                                if other:GetOwner() ~= me and atWar and visible then
                                    local info = GameInfo.Units[other:GetType()]
                                    local name = info and info.UnitType or "UNKNOWN"
                                    local hp = other:GetMaxDamage() - other:GetDamage()
                                    table.insert(cityTargets, name .. "@" .. tx .. "," .. ty .. "(" .. hp .. "hp)")
                                end
                            end end
                        end
                    end
                end
            end
        end)
        cityTargetsKnown = ok
        if not ok then cityTargets = {} end
    end
    local pillDistricts = {}
    local distLocs = {}
    for _, d in c:GetDistricts():Members() do
        local dInfo = GameInfo.Districts[d:GetType()]
        if dInfo and dInfo.DistrictType ~= "DISTRICT_CITY_CENTER" then
            table.insert(distLocs, dInfo.DistrictType .. "@" .. d:GetX() .. "," .. d:GetY())
        end
        if d:IsPillaged() then
            if dInfo then table.insert(pillDistricts, dInfo.DistrictType) end
        end
    end
    local pillBuildings = {}
    local allBuildings = {}
    local pBuildings = c:GetBuildings()
    for bldg in GameInfo.Buildings() do
        if pBuildings:HasBuilding(bldg.Index) then
            table.insert(allBuildings, (bldg.BuildingType:gsub("BUILDING_", "")))
            if pBuildings:IsPillaged(bldg.Index) then
                table.insert(pillBuildings, bldg.BuildingType)
            end
        end
    end
    local unimproved = {}
    local archaeology = {}
    local resourceVisibilityKnown = true
    local pillImprov = {}
    local cx2, cy2 = c:GetX(), c:GetY()
    for dy = -3, 3 do for dx = -3, 3 do
        local px, py = cx2 + dx, cy2 + dy
        local plot = Map.GetPlot(px, py)
        if plot and plot:GetOwner() == me then
            local okDistrict, district = pcall(function() return plot:GetDistrictType() end)
            if (px ~= cx2 or py ~= cy2) and okDistrict and district == -1 then
                local res = knownResourceIndex(me, plot)
                if res == nil then resourceVisibilityKnown = false end
                local imp = plot:GetImprovementType()
                if res and res >= 0 and imp < 0 then
                    local resInfo = GameInfo.Resources[res]
                    if resInfo then
                        local hint=resInfo.ResourceType:gsub("RESOURCE_","") .. "@" .. px .. "," .. py
                        if resourceWorkUnit(resInfo)=='UNIT_ARCHAEOLOGIST'then table.insert(archaeology,hint)
                        else table.insert(unimproved,hint)end
                    end
                end
                if imp >= 0 then
                    local okP, pil = pcall(function() return plot:IsImprovementPillaged() end)
                    if okP and pil then
                        local impInfo = GameInfo.Improvements[imp]
                        if impInfo then
                            table.insert(pillImprov, impInfo.ImprovementType:gsub("IMPROVEMENT_","") .. "@" .. px .. "," .. py)
                        end
                    end
                end
            end
        end
    end end
    table.insert(cityCoords, {name=nm, x=c:GetX(), y=c:GetY()})
    local loy, loyMax, loyPT, loyFlip = 100, 100, 0, 0
    local cult = c:GetCulturalIdentity()
    if cult then
        loy = cult:GetLoyalty()
        loyMax = cult:GetMaxLoyalty()
        loyPT = cult:GetLoyaltyPerTurn()
        loyFlip = cult:GetTurnsToConversion()
    end
    local garrisonUnit = ""
    local garFound = false
    local garUnitsAt = Map.GetUnitsAt(c:GetX(), c:GetY())
    if garUnitsAt then
        for gu in garUnitsAt:Units() do
            if not garFound and gu:GetOwner() == me then
                local guInfo = GameInfo.Units[gu:GetType()]
                if guInfo then
                    local fc = guInfo.FormationClass
                    if fc == "FORMATION_CLASS_LAND_COMBAT" or fc == "FORMATION_CLASS_NAVAL_COMBAT" then
                        garrisonUnit = guInfo.UnitType
                        garFound = true
                    end
                end
            end
        end
    end
    local function rounded(value) return tonumber(string.format("%.1f", value)) end
    emit("CITY", c:GetID(), nm, c:GetX(), c:GetY(), c:GetPopulation(),
        rounded(c:GetYield(0)), rounded(c:GetYield(1)), rounded(c:GetYield(2)),
        rounded(c:GetYield(3)), rounded(c:GetYield(4)), rounded(c:GetYield(5)), rounded(g:GetHousing()),
        amTotal, g:GetTurnsUntilGrowth(), producing, turnsLeft, defStr, garHP, garMax, wallHP, wallMax,
        A(cityTargets), A(pillDistricts), A(distLocs), rounded(loy), rounded(loyMax), rounded(loyPT), loyFlip,
        rounded(g:GetFoodSurplus()), rounded(g:GetFood()), g:GetGrowthThreshold(), A(pillBuildings), garrisonUnit)
    emit("CITYATTACKS", c:GetID(), cityTargetsKnown)
    emit("CITYRESOURCES", c:GetID(), resourceVisibilityKnown)
    if #archaeology>0 then emit("CITYSITES",c:GetID(),A(archaeology))end
    if #unimproved > 0 or #pillImprov > 0 then emit("CITYTILES",c:GetID(),A(unimproved),A(pillImprov)) end
    if #allBuildings > 0 then emit("CITYBLDG",c:GetID(),A(allBuildings)) end
    pcall(function()
        local completed = {}
        for _, d in c:GetDistricts():Members() do
            local info = GameInfo.Districts[d:GetType()]
            if info and d:IsComplete() then
                table.insert(completed, info.DistrictType .. "@" .. d:GetX() .. "," .. d:GetY())
            end
        end
        local civ = PlayerConfigurations[me]:GetCivilizationTypeName()
        local seed = GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
        local cityId, cityOwner = c:GetID(), c:GetOwner()
        emit("CITYFACTS", cityId, cityOwner, civ, seed, A(completed))
        local majority = nil
        if cityOwner == me then
            pcall(function()
                local value = c:GetReligion():GetMajorityReligion()
                if type(value) == "number" and value == value and math.abs(value) < math.huge
                    and value == math.floor(value) and value >= -1 then majority = value end
            end)
        end
        emit("CITYRELIGION", cityId, cityOwner, me, civ, seed, majority, majorityName(majority))
    end)
end
for i = 1, #cityCoords do for j = i + 1, #cityCoords do
    local d = Map.GetPlotDistance(cityCoords[i].x, cityCoords[i].y, cityCoords[j].x, cityCoords[j].y)
    emit("DIST", cityCoords[i].name, cityCoords[j].name, d)
end end
emit("CITY_COUNT", cityCount)
print("CITY_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_city_attack(city_id: int, target_x: int, target_y: int, *, witness_token: str | None = None) -> str:
    witness = ""
    if witness_token is not None:
        witness = f'''
local prior = __civmcpCityAttack
if prior and not prior.closed then
    {_bail("ERR:OUTCOME_UNKNOWN|Prior native city attack witness is unresolved; no shot submitted.")}
end
if prior and prior.handler then
    pcall(function() Events.CityCommandStarted.Remove(prior.handler) end)
end
local cfg = PlayerConfigurations[me]
local q = {{token="{witness_token}", owner=me, cityId=pCity:GetID(),
    districtOwner=cityCenter:GetOwner(), districtId=cityCenter:GetID(),
    civ=cfg:GetCivilizationTypeName(), seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),
    turn=Game.GetCurrentGameTurn(), command=CityCommandTypes.RANGE_ATTACK,
    targetX={target_x}, targetY={target_y}, targetOwner=enemy:GetOwner(),
    targetId=enemy:GetID(), preHP=eHP, started=false, closed=false}}
__civmcpCityAttack = q
q.handler = function(cityOwnerID, cityID, districtOwnerID, districtID, commandType, iData1)
    pcall(function()
        if __civmcpCityAttack ~= q or q.entered ~= true or q.closed or q.started then return end
        if cityOwnerID ~= q.owner or cityID ~= q.cityId
            or districtOwnerID ~= q.districtOwner or districtID ~= q.districtId
            or commandType ~= q.command then return end
        if Game.GetLocalPlayer() ~= q.owner or Game.GetCurrentGameTurn() ~= q.turn then return end
        local currentCfg = PlayerConfigurations[q.owner]
        if currentCfg:GetCivilizationTypeName() ~= q.civ
            or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") ~= q.seed then return end
        q.started = true
        q.rawCommand, q.rawData = tostring(commandType), tostring(iData1)
        pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
    end)
end
local armed = pcall(function() Events.CityCommandStarted.Add(q.handler) end)
if not armed then
    q.closed = true
    pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
    {_bail("ERR:CITY_ATTACK_WITNESS_UNAVAILABLE|Native command witness unavailable; no shot submitted.")}
end
'''
    return f"""
{_lua_get_city(city_id)}
local cx, cy = pCity:GetX(), pCity:GetY()
local dist = Map.GetPlotDistance(cx, cy, {target_x}, {target_y})
local enemy = nil
local pu = Map.GetUnitsAt({target_x}, {target_y})
if pu then for other in pu:Units() do if other:GetOwner() ~= me then enemy = other end end end
if not enemy then {_bail("ERR:NO_ENEMY|No hostile unit at target tile")} end
local eInfo = GameInfo.Units[enemy:GetType()]
local eName = eInfo and eInfo.UnitType or "UNKNOWN"
local eHP = enemy:GetMaxDamage() - enemy:GetDamage()
local targetTag = "|target_owner:" .. enemy:GetOwner() .. "|target_id:" .. enemy:GetID()
local params = {{}}
params[CityCommandTypes.PARAM_X] = {target_x}
params[CityCommandTypes.PARAM_Y] = {target_y}
local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
local hasWalls = false
local cityCenter = nil
for _, d in pCity:GetDistricts():Members() do
    if d:GetType() == ccIdx then
        cityCenter = d
        local wHP = d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER)
        if wHP and wHP > 0 then hasWalls = true end
        break
    end
end
if not hasWalls then
    {_bail("ERR:NO_WALLS|City has no walls — build Ancient Walls first")}
end
if dist > 2 then
    {_bail_lua('"ERR:OUT_OF_RANGE|Target is " .. dist .. " tiles away (city attack range is 2)"')}
end
local validTargets = CityManager.GetCommandTargets(pCity, CityCommandTypes.RANGE_ATTACK, {{}})
local plots = validTargets and validTargets[CityCommandResults.PLOTS]
local modifiers = validTargets and validTargets[CityCommandResults.MODIFIERS]
if type(plots) ~= "table" or type(modifiers) ~= "table" or #plots ~= #modifiers then
    {_bail("ERR:TARGETS_UNKNOWN|Native city ranged targets unavailable; no shot submitted")}
end
local targetPlotIdx = {target_y} * Map.GetGridSize() + {target_x}
local inTargets = false
for i,idx in ipairs(plots) do
    if idx == targetPlotIdx and modifiers[i] == CityCommandResults.MODIFIER_IS_TARGET then inTargets=true end
end
if not inTargets then
    {_bail("ERR:TARGET_NOT_AVAILABLE|Native ranged targets do not allow this tile; cause not reported")}
end
local canAttack = CityManager.CanStartCommand(pCity, CityCommandTypes.RANGE_ATTACK, params)
if not canAttack then
    {_bail("ERR:CANNOT_ATTACK|City cannot attack this target (unknown reason)")}
end
{witness}
{"q.entered = true" if witness_token is not None else ""}
{"q.returned = " if witness_token is not None else ""}CityManager.RequestCommand(pCity, CityCommandTypes.RANGE_ATTACK, params){" ~= false" if witness_token is not None else ""}
{('if not q.returned then ' + _bail("ERR:OUTCOME_UNKNOWN|Native city attack returned false after entry.") + ' end') if witness_token else ""}
print("OK:CITY_RANGE_ATTACK|" .. Locale.Lookup(pCity:GetName()) .. " -> " .. eName .. "@{target_x},{target_y}|pre_hp:" .. eHP .. "/" .. enemy:GetMaxDamage() .. targetTag)
print("{SENTINEL}")
"""


def build_city_attack_followup(city_id: int, target_x: int, target_y: int, witness_token: str) -> str:
    from civ_mcp.lua.units import build_attack_followup_query

    return f'''
pcall(function()
    local q = __civmcpCityAttack
    local me = Game.GetLocalPlayer()
    if not q or q.token ~= "{witness_token}" or q.owner ~= me
        or q.turn ~= Game.GetCurrentGameTurn() then return end
    local cfg = PlayerConfigurations[me]
    if q.civ ~= cfg:GetCivilizationTypeName()
        or q.seed ~= GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
        or q.command ~= CityCommandTypes.RANGE_ATTACK
        or q.targetX ~= {target_x} or q.targetY ~= {target_y} then return end
    local city = CityManager.GetCity(me, {city_id} % 65536)
    if not city or city:GetID() ~= q.cityId or city:GetOwner() ~= q.owner then return end
    local center = nil
    local ccIdx = GameInfo.Districts["DISTRICT_CITY_CENTER"].Index
    for _, d in city:GetDistricts():Members() do
        if d:GetType() == ccIdx then center = d; break end
    end
    if not center or center:GetID() ~= q.districtId or center:GetOwner() ~= q.districtOwner
        or center:GetCity():GetID() ~= q.cityId then return end
    print("CITY_ATTACK_SOURCE|" .. me .. "|" .. city:GetID() .. "|" .. center:GetOwner() .. "|" .. center:GetID())
    print("CITY_ATTACK_WITNESS|" .. q.token .. "|" .. q.owner .. "|" .. q.cityId
        .. "|" .. q.districtOwner .. "|" .. q.districtId .. "|" .. q.civ .. "|" .. q.seed
        .. "|" .. q.turn .. "|" .. q.targetX .. "|" .. q.targetY .. "|" .. q.targetOwner .. "|" .. q.targetId
        .. "|started:" .. tostring(q.started) .. "|command_matches:" .. tostring(q.command == CityCommandTypes.RANGE_ATTACK)
        .. "|rawCommand:" .. tostring(q.rawCommand) .. "|rawData:" .. tostring(q.rawData))
    if UI.IsGameCoreBusy() ~= false then return end
    local changedHP = false
    if not q.started then
        local plot = Map.GetPlot(q.targetX, q.targetY)
        local visibility = PlayersVisibility[me]
        if plot and visibility and visibility:IsVisible(plot:GetIndex()) then
            local target = Players[q.targetOwner] and Players[q.targetOwner]:GetUnits():FindID(q.targetId)
            changedHP = target and target:GetID() == q.targetId
                and target:GetX() == q.targetX and target:GetY() == q.targetY
                and target:GetMaxDamage() - target:GetDamage() ~= q.preHP
        end
    end
    if q.started or changedHP then
        q.closed = true
        pcall(function() Events.CityCommandStarted.Remove(q.handler) end)
    end
end)
''' + build_attack_followup_query(target_x, target_y)


def build_city_production_query(city_id: int, item_type: str | None = None, item_name: str | None = None) -> str:
    return f"""
{_lua_get_city(city_id)}
{LUA_PURCHASE_FACTS}
if pCity:GetOwner()~=me then print("ERR:CITY_NOT_OWNED");print("{SENTINEL}");return end
local bq = pCity:GetBuildQueue()
local filterKind={json.dumps(item_type) if item_type else 'nil'}
local filterName={json.dumps(item_name) if item_name else 'nil'}
local productionReadUnknown=false
local function productionNumber(fn,integer)
 local ok,v=pcall(fn)
 if ok and type(v)=='number'and v==v and math.abs(v)<math.huge and v>=0 and (not integer or v==math.floor(v))then return v end
end
local function productionWire(v)if v==nil then return 'nil'end;return string.format('%.17g',v)end
local productionPrefix={{UNIT='Unit',BUILDING='Building',DISTRICT='District',PROJECT='Project'}}
local productionName={{UNIT='UnitType',BUILDING='BuildingType',DISTRICT='DistrictType',PROJECT='ProjectType'}}
local function printProduction(kind,item,canProduce,goldCost,repair,x,y)
 local prefix=productionPrefix[kind];local name=item[productionName[kind]]
 local cost=productionNumber(function()return bq['Get'..prefix..'Cost'](bq,item.Index)end)
 local progress=productionNumber(function()return bq['Get'..prefix..'Progress'](bq,item.Index)end)
 local turns=nil
 if canProduce==true then turns=productionNumber(function()return bq:GetTurnsLeft(name)end,true)end
 local base=productionNumber(function()return item.Cost end)
 local suffix=repair and ('|REPAIR'..(x~=nil and ('|'..x..','..y)or ''))or ''
 print(kind..'|'..name..'|'..productionWire(cost)..'|'..productionWire(turns)..'|'..productionWire(goldCost)..suffix)
 print('PRODUCTION_FACTS|'..kind..'|'..name..'|'..productionWire(base)..'|'..productionWire(progress))
end
local function candidate(kind,item)
 local name=kind=="UNIT" and item.UnitType or item.BuildingType
 if filterName and (filterKind~=kind or filterName~=name) then return end
 if not filterName and kind=="BUILDING" and pCity:GetBuildings():HasBuilding(item.Index) then return end
 local prodOK,prodVisible=pcall(function() return bq:CanProduce(item.Hash,true) end)
 if not prodOK or type(prodVisible)~="boolean" then productionReadUnknown=true end
 local canProduce=nil
 if prodOK and type(prodVisible)=="boolean" then
  canProduce=false
  if prodVisible and item.MustPurchase~=1 and item.MustPurchase~=true then
   local params={{}}
   params[kind=="UNIT" and CityOperationTypes.PARAM_UNIT_TYPE or CityOperationTypes.PARAM_BUILDING_TYPE]=item.Hash
   local ok,value=pcall(CityManager.CanStartOperation,pCity,CityOperationTypes.BUILD,params,true)
   if ok and type(value)=="boolean" then canProduce=value else canProduce=nil end
  end
 end
 local gold=purchaseFacts(pCity,kind,item,"YIELD_GOLD",true)
 local faith=purchaseFacts(pCity,kind,item,"YIELD_FAITH",true)
 if gold.capacity_reached or faith.capacity_reached then
  canProduce=false
 end
 if not filterName and prodVisible~=true and gold.visible~=true and faith.visible~=true then return end
 printProduction(kind,item,canProduce,gold.cost or -1)
 print("PRODUCIBLE|"..kind.."|"..name.."|"..tostring(canProduce))
 printPurchase(kind,name,gold);printPurchase(kind,name,faith)
end
if filterName then
 local item=(filterKind=="UNIT" and GameInfo.Units or GameInfo.Buildings)[filterName]
 if not item then print("ERR:ITEM_UNAVAILABLE");print("{SENTINEL}");return end
 candidate(filterKind,item)
else
 for unit in GameInfo.Units() do candidate("UNIT",unit) end
 for bldg in GameInfo.Buildings() do candidate("BUILDING",bldg) end
end
if not filterName and productionReadUnknown then
 print("ERR:PRODUCTION_OPTIONS_INCOMPLETE");print("{SENTINEL}");return
end
if not filterName then
print("DISTRICTS:")
for dist in GameInfo.Districts() do
    if bq:CanProduce(dist.Hash, true) then
        printProduction('DISTRICT',dist,true,-1)
    end
end
print("PROJECTS:")
for proj in GameInfo.Projects() do
    if bq:CanProduce(proj.Hash, true) then
        printProduction('PROJECT',proj,true,-1)
    end
end
print("REPAIRS:")
local pBuildings = pCity:GetBuildings()
for _, d in pCity:GetDistricts():Members() do
    if d:IsPillaged() then
        local dInfo = GameInfo.Districts[d:GetType()]
        if dInfo and dInfo.DistrictType ~= "DISTRICT_CITY_CENTER" then
            local repParams = {{}}
            repParams[CityOperationTypes.PARAM_DISTRICT_TYPE] = dInfo.Hash
            repParams[CityOperationTypes.PARAM_X] = d:GetX()
            repParams[CityOperationTypes.PARAM_Y] = d:GetY()
            local canRepair = CityManager.CanStartOperation(pCity, CityOperationTypes.BUILD, repParams, true)
            if canRepair then
                printProduction('DISTRICT',dInfo,true,-1,true,d:GetX(),d:GetY())
            end
        end
    end
end
for bldg in GameInfo.Buildings() do
    if pBuildings:HasBuilding(bldg.Index) and pBuildings:IsPillaged(bldg.Index) then
        local repCheck = {{}}
        repCheck[CityOperationTypes.PARAM_BUILDING_TYPE] = bldg.Hash
        local canRepair = CityManager.CanStartOperation(pCity, CityOperationTypes.BUILD, repCheck, true)
        if canRepair then
            printProduction('BUILDING',bldg,true,-1,true)
        end
    end
end
end
print("{SENTINEL}")
"""


def build_produce_item(
    city_id: int,
    item_type: str,
    item_name: str,
    target_x: int | None = None,
    target_y: int | None = None,
    *, building_token: str | None = None,
) -> str:
    itype = item_type.upper()
    table_name = _ITEM_TABLE_MAP.get(itype, "Units")
    param_key = _ITEM_PARAM_MAP.get(itype, "PARAM_UNIT_TYPE")
    if itype == "DISTRICT" and (target_x is None or target_y is None):
        return (
            f'print("ERR:MISSING_COORDS|{item_name} is a district and requires '
            f"target_x/target_y for placement. Use get_district_advisor(city_id, "
            f"'{item_name}') to find the best tile.\")\n"
            f'print("{SENTINEL}")'
        )
    xy_params = ""
    if target_x is not None and target_y is not None:
        xy_params = f"tParams[CityOperationTypes.PARAM_X] = {target_x}\ntParams[CityOperationTypes.PARAM_Y] = {target_y}"
    submit = "CityManager.RequestOperation(pCity, CityOperationTypes.BUILD, tParams)"
    if building_token is not None:
        submit = f"""
local placement = {{token={json.dumps(building_token)}, returned=false}}
__civmcpBuildingPlacement = placement
placement.returned = {submit} ~= false
if not placement.returned then {_bail("ERR:OUTCOME_UNKNOWN|Native production returned false after entry")} end
"""
    return f"""
{_lua_get_city(city_id)}
local item = GameInfo.{table_name}["{item_name}"]
if item == nil then {_bail(f"ERR:ITEM_NOT_FOUND|{item_name}")} end
local bq = pCity:GetBuildQueue()
if "{itype}" ~= "DISTRICT" and not bq:CanProduce(item.Hash, true) then
    local reason = ""
    pcall(function()
        if item.PrereqDistrict then
            local hasDistrict = false
            for _, d in pCity:GetDistricts():Members() do
                local dInfo = GameInfo.Districts[d:GetType()]
                if dInfo and dInfo.DistrictType == item.PrereqDistrict then hasDistrict = true; break end
            end
            if not hasDistrict then reason = " (requires " .. item.PrereqDistrict .. " district)" end
        end
        if reason == "" and item.PrereqBuildingType then
            reason = " (requires " .. item.PrereqBuildingType .. ")"
        end
        if reason == "" then
            local buildings = pCity:GetBuildings()
            if buildings and buildings:HasBuilding(item.Index) then
                reason = " (already built)"
            end
        end
    end)
    {
        _bail_lua(
            f'"ERR:CANNOT_PRODUCE|{item_name} cannot be produced in this city" .. reason'
        )
    }
end
{
        ""
        if itype != "BUILDING" or (target_x is not None and target_y is not None)
        else f'''if item.IsWonder then
    {_bail(f"ERR:MISSING_COORDS|{item_name} is a wonder and requires target_x/target_y for placement. Use get_wonder_advisor(city_id, '{item_name}') to find valid tiles.")}
end'''
    }
-- Trader cap check: game silently rejects when count >= route capacity
if "{item_name}" == "UNIT_TRADER" then
    local pTrade = Players[me]:GetTrade()
    local traderCount = 0
    for _, u in Players[me]:GetUnits():Members() do
        if GameInfo.Units[u:GetType()].UnitType == "UNIT_TRADER" then traderCount = traderCount + 1 end
    end
    local routeCap = pTrade:GetOutgoingRouteCapacity()
    if traderCount >= routeCap then
        print("ERR:TRADER_CAP|Cannot build Trader: you have " .. traderCount .. " Traders but only " .. routeCap .. " trade route capacity. Build Markets or Lighthouses to increase capacity.")
        print("{SENTINEL}")
        return
    end
end
local tParams = {{}}
tParams[CityOperationTypes.{param_key}] = item.Hash
{xy_params}
tParams[CityOperationTypes.PARAM_INSERT_MODE] = CityOperationTypes.VALUE_EXCLUSIVE
local checkOk, canStart, checkResults = pcall(function()
    return CityManager.CanStartOperation(pCity, CityOperationTypes.BUILD, tParams, true)
end)
local target = "{f'target:{target_x},{target_y}|' if target_x is not None and target_y is not None else ''}"
if not checkOk or type(canStart) ~= "boolean" then
    print("ERR:PREFLIGHT_UNAVAILABLE|{item_name}|" .. target .. "not submitted|native eligibility unknown")
    print("{SENTINEL}")
    return
end
if canStart == false then
    local facts = {{}}
    pcall(function()
        local reasonKey = CityOperationResults and CityOperationResults.FAILURE_REASONS
        local reasons = reasonKey and type(checkResults) == "table" and checkResults[reasonKey]
        if type(reasons) == "table" then
            for _, reason in ipairs(reasons) do
                if type(reason) == "string" then
                    table.insert(facts, "native:" .. Locale.Lookup(reason):gsub("|", "/"))
                end
            end
        end
    end)
    pcall(function()
        local x, y = tParams[CityOperationTypes.PARAM_X], tParams[CityOperationTypes.PARAM_Y]
        local plot = x ~= nil and y ~= nil and Map.GetPlot(x, y)
        if plot then
            table.insert(facts, "owner:" .. tostring(plot:GetOwner()))
            local terrain = GameInfo.Terrains[plot:GetTerrainType()]
            if terrain then table.insert(facts, "terrain:" .. terrain.TerrainType) end
            local feature = GameInfo.Features[plot:GetFeatureType()]
            if feature then table.insert(facts, "feature:" .. feature.FeatureType) end
            local district = GameInfo.Districts[plot:GetDistrictType()]
            if district then table.insert(facts, "existing_district:" .. district.DistrictType) end
        end
    end)
    pcall(function()
        local tech = item.PrereqTech and GameInfo.Technologies[item.PrereqTech]
        if tech then
            table.insert(facts, "prereq_tech:" .. item.PrereqTech .. "|has_tech:" .. tostring(Players[me]:GetTechs():HasTech(tech.Index)))
        end
    end)
    if #facts == 0 then table.insert(facts, "native reason unavailable") end
    print("ERR:CANNOT_START|{item_name}|" .. target .. "not submitted|" .. table.concat(facts, "|"))
    print("{SENTINEL}")
    return
end
{submit}
local turnsLeft = bq:GetTurnsLeft(item.Hash)
print("OK:PRODUCING|{item_name}|" .. turnsLeft .. " turns")
print("{SENTINEL}")
"""


def build_verify_building_at(city_id: int, item_name: str, position: tuple[int, int], token: str) -> str:
    x, y = position
    return f"""
{_lua_get_city(city_id)}
local request = __civmcpBuildingPlacement
if not request or request.token ~= {json.dumps(token)} or request.returned ~= true then return end
local item = GameInfo.Buildings[{json.dumps(item_name)}]
if not item or type(item.Hash) ~= "number" or item.Hash == 0
    or pCity:GetBuildQueue():GetCurrentProductionTypeHash() ~= item.Hash then return end
if item.IsWonder == true or item.IsWonder == 1 then
    local plot = Map.GetPlot({x}, {y})
    if not plot or plot:GetX() ~= {x} or plot:GetY() ~= {y} or plot:GetOwner() ~= me
        or type(item.Index) ~= "number" or item.Index < 0 or plot:GetWonderType() ~= item.Index then return end
    local city = Cities.GetPlotPurchaseCity(plot)
    if not city or city:GetOwner() ~= me or city:GetID() ~= pCity:GetID() then return end
elseif item.IsWonder ~= false and item.IsWonder ~= 0 then
    return
end
print("BUILDING_PRODUCTION|" .. request.token)
print("{SENTINEL}")
"""


def build_verify_production(
    city_id: int, item_name: str, district_position: tuple[int, int] | None = None
) -> str:
    if district_position is not None:
        current_item = '''
local productionHash = bq:GetCurrentProductionTypeHash()
local row = productionHash and productionHash ~= 0 and GameInfo.Districts[productionHash]
local cur = row and row.DistrictType
'''
        verification = '''
print("PRODUCTION|" .. tostring(cur))
for _, district in pCity:GetDistricts():Members() do
    local row = GameInfo.Districts[district:GetType()]
    if row then
        print("DISTRICT|" .. row.DistrictType .. "|" .. district:GetX() .. "|" .. district:GetY())
    end
end
'''
    else:
        current_item = "local cur = bq:CurrentlyBuilding()"
        verification = f'''
if cur == "{item_name}" then
    print("CONFIRMED|production queue verified")
else
    print("NOT_SET|current=" .. tostring(cur) .. "|expected={item_name}")
end
'''
    return f"""
local me = Game.GetLocalPlayer()
local pCity = Players[me]:GetCities():FindID({city_id} % 65536)
if pCity == nil or pCity:GetID() ~= {city_id} then print("NOT_FOUND"); print("{SENTINEL}"); return end
local bq = pCity:GetBuildQueue()
{current_item}
-- GameCore GetTurnsLeft is not implemented on macOS. Confirmation uses
-- queue/placement facts; the submission response supplies the estimate.
{verification}
print("{SENTINEL}")
"""


def _city_focus_state(city_id: int, focus: str) -> str:
    return f"""
{_lua_get_city(city_id)}
local focus={json.dumps(focus)}
local ok,state=pcall(function()
 local owner,id,x,y=pCity:GetOwner(),pCity:GetID(),pCity:GetX(),pCity:GetY()
 local identity={{id,owner,x,y}}
 for i=1,4 do local value=identity[i];if type(value)~="number" or value%1~=0 then error("city identity unknown") end end
 if owner~=me or ({city_id}>=65536 and id~={city_id}) then error("city identity changed") end
 local citizens=pCity:GetCitizens()
 local result={{city=table.concat({{id,owner,x,y}},","),rows={{}},current={{}},goal={{}}}}
 local indices,names={{}},{{}}
 local targetFound=focus=="DEFAULT"
 for row in GameInfo.Yields() do
  local index,name=row.Index,row.YieldType
  if type(index)~="number" or index%1~=0 or index<0 or type(name)~="string" or not name:match("^YIELD_[A-Z0-9_]+$") or indices[index] or names[name] then error("yield identity unknown") end
  indices[index]=true;names[name]=true
  local favored,ignored=citizens:IsFavoredYield(index),citizens:IsDisfavoredYield(index)
  if type(favored)~="boolean" or type(ignored)~="boolean" then error("citizen focus unknown") end
  local wantedFavored=focus==name
  local wantedIgnored=focus~="DEFAULT" and focus~=name and ignored
  if focus==name then targetFound=true end
  local prefix=index..","..name..","
  table.insert(result.current,prefix..(favored and "1" or "0")..","..(ignored and "1" or "0"))
  table.insert(result.goal,prefix..(wantedFavored and "1" or "0")..","..(wantedIgnored and "1" or "0"))
  table.insert(result.rows,{{index=index,name=name,favored=favored,ignored=ignored,wantedFavored=wantedFavored,wantedIgnored=wantedIgnored}})
 end
 if #result.rows==0 or not targetFound then error("yield unavailable") end
 table.sort(result.current);table.sort(result.goal)
 result.current=table.concat(result.current,";");result.goal=table.concat(result.goal,";")
 return result
end)
if not ok then print("ERR:FOCUS_STATE_UNKNOWN|City identity or complete Citizens preferences unavailable"); print("{SENTINEL}"); return end
"""


def build_city_yield_focus_query(city_id: int, focus: str = "DEFAULT", *, witness_token: str | None = None, expected_city: str = "", expected_goal: str = "") -> str:
    code = _city_focus_state(city_id, focus)
    if witness_token is not None:
        return code + f"""
local receipt=type(__civmcpCityFocus)=="table" and __civmcpCityFocus[{city_id}%65536]
if receipt and receipt.token=={json.dumps(witness_token)} and receipt.complete==true and receipt.city==state.city and receipt.goal==state.current and state.city=={json.dumps(expected_city)} and state.current=={json.dumps(expected_goal)} then
 print("CITY_FOCUS_CONFIRMED|"..receipt.token.."|"..pCity:GetID().."|"..state.current)
else print("CITY_FOCUS_OBSERVED|"..pCity:GetID().."|"..state.current) end
print("{SENTINEL}")
"""
    return code + f"""
print("CITY_FOCUS_CITY|"..state.city)
print("CITY_FOCUS_CURRENT|"..state.current)
print("CITY_FOCUS_GOAL|"..state.goal)
for _,row in ipairs(state.rows) do print("FOCUS|"..row.name.."|"..(row.favored and "favored" or (row.ignored and "disfavored" or "neutral"))) end
print("{SENTINEL}")
"""


def build_set_yield_focus(city_id: int, yield_type: str, *, expected_city: str, expected_current: str, expected_goal: str, witness_token: str) -> str:
    return _city_focus_state(city_id, yield_type) + f"""
if state.city~={json.dumps(expected_city)} or state.current~={json.dumps(expected_current)} or state.goal~={json.dumps(expected_goal)} then print("ERR:FOCUS_CHANGED_NO_SUBMIT|City or citizen preferences changed"); print("{SENTINEL}"); return end
if type(CityManager.RequestCommand)~="function" or CityCommandTypes.SET_FOCUS==nil or CityCommandTypes.PARAM_FLAGS==nil or CityCommandTypes.PARAM_DATA0==nil or CityCommandTypes.PARAM_YIELD_TYPE==nil then print("ERR:FOCUS_COMMAND_NO_SUBMIT|Native SET_FOCUS unavailable"); print("{SENTINEL}"); return end
if __civmcpCityFocus~=nil and type(__civmcpCityFocus)~="table" then print("ERR:FOCUS_COMMAND_NO_SUBMIT|Receipt unavailable"); print("{SENTINEL}"); return end
__civmcpCityFocus=__civmcpCityFocus or {{}}
local receipt={{token={json.dumps(witness_token)},city=state.city,goal=state.goal,complete=false}}
__civmcpCityFocus[{city_id}%65536]=receipt
local function setFlag(index,flag,value)
 local params={{}}
 params[CityCommandTypes.PARAM_FLAGS]=flag
 params[CityCommandTypes.PARAM_YIELD_TYPE]=index
 params[CityCommandTypes.PARAM_DATA0]=value and 1 or 0
 CityManager.RequestCommand(pCity,CityCommandTypes.SET_FOCUS,params)
end
for _,row in ipairs(state.rows) do
 if row.ignored~=row.wantedIgnored then setFlag(row.index,1,row.wantedIgnored) end
 if row.favored~=row.wantedFavored then setFlag(row.index,0,row.wantedFavored) end
end
receipt.complete=true
print("OK:CITY_FOCUS_REQUESTED|"..pCity:GetID())
print("{SENTINEL}")
"""


def _parse_tile_hints(value: str) -> list[str]:
    return re.findall(r"(?:^|[;,])([A-Z][A-Z0-9_]*@-?\d+,-?\d+)(?=$|[;,])", value)


def _record_id(parts: list) -> int | None:
    if len(parts) < 2:
        return None
    value = parts[1]
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _record_bool(value) -> bool | None:
    if type(value) is bool:
        return value
    if isinstance(value, str):
        return {"true": True, "false": False}.get(value)
    return None


def _record_list(value, separator: str) -> list[str]:
    if type(value) is list:
        if any(type(item) is not str for item in value):
            raise ValueError("Native JSON list must contain strings")
        return list(value)
    if type(value) is str:
        return [item for item in value.split(separator) if item]
    raise ValueError("Expected a native string list")


def _tile_hints(value) -> list[str]:
    if type(value) is str:
        return _parse_tile_hints(value)
    return [item for item in _record_list(value, ";")
            if re.fullmatch(r"[A-Z][A-Z0-9_]*@-?\d+,-?\d+", item)]


def _json_int(value) -> int:
    if type(value) is bool:
        raise ValueError("Boolean is not an integer")
    number = float(value)
    if not math.isfinite(number) or number != math.floor(number):
        raise ValueError("Expected a finite integer")
    return int(number)


def _json_number(value) -> float:
    if type(value) is bool:
        raise ValueError("Boolean is not a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Expected a finite number")
    return number


def _json_city_parts(row: list) -> list:
    if len(row) != 34 or row[0] != "CITY":
        raise ValueError("Truncated city JSON row")
    values = list(row)
    for index in (1, 3, 4, 5, 13, 14, 16, 17, 18, 19, 20, 21, 28, 31):
        values[index] = str(_json_int(values[index]))
    for index in (6, 7, 8, 9, 10, 11, 12, 25, 26, 27, 29, 30):
        values[index] = str(_json_number(values[index]))
    for index in (2, 15, 33):
        if type(values[index]) is not str:
            raise ValueError("City JSON text field is invalid")
    for index in (22, 23, 24, 32):
        if type(values[index]) is not list:
            raise ValueError("City JSON list field is invalid")
        values[index] = ";".join(_record_list(values[index], ";"))
    return [
        values[1], values[2], values[3] + "," + values[4], *values[5:18],
        values[18] + "/" + values[19], values[20] + "/" + values[21],
        values[22], values[23], values[24], *values[25:32], values[32], values[33],
    ]


def _city_records(lines: list[str]) -> tuple[list[list], bool]:
    if any(line.startswith("CITY_JSON|") for line in lines):
        return decode_rows(lines, "CITY_JSON"), True
    return [line.split("|", 7) if line.startswith("CITYRELIGION|") else line.split("|")
            for line in lines], False


def _attach_city_majorities(records: list[list], cities: list[CityInfo], *, encoded: bool = False) -> None:
    records_by_city: dict[int, list[list]] = {}
    facts: dict[int, int] = {}
    counts: dict[int, int] = {}
    for city in cities:
        counts[city.city_id] = counts.get(city.city_id, 0) + 1
    for parts in records:
        tag = parts[0]
        if tag.startswith(("ERR:", "Error:", "DECISION_ERROR")):
            return
        if tag not in ("CITYRELIGION", "CITYFACTS"):
            continue
        cid = _record_id(parts)
        if cid is None:
            return
        if tag == "CITYFACTS":
            facts[cid] = facts.get(cid, 0) + 1
        else:
            records_by_city.setdefault(cid, []).append(parts)
    if records_by_city.keys() - counts.keys():
        return
    for city in cities:
        entries = records_by_city.get(city.city_id, [])
        if len(entries) != 1 or facts.get(city.city_id) != 1 or counts[city.city_id] != 1:
            continue
        parts = entries[0]
        try:
            if len(parts) != 8:
                continue
            if encoded:
                owner, observer, seed = (_json_int(parts[i]) for i in (2, 3, 5))
            else:
                if any(not re.fullmatch(r"-?\d+", parts[i]) for i in (2, 3, 5)):
                    continue
                owner, observer, seed = int(parts[2]), int(parts[3]), int(parts[5])
            identity = (parts[4].removeprefix("CIVILIZATION_").lower(), seed)
            if (not 0 <= owner <= 63 or owner != observer or owner != city.owner_id
                    or not parts[4].startswith("CIVILIZATION_") or identity != city.game_identity):
                continue
            if encoded:
                religion = parts[6]
                if religion is not None:
                    religion = _json_int(religion)
                    if religion < -1:
                        continue
                name = parts[7]
            else:
                religion = None
                if parts[6] != "unknown":
                    if not re.fullmatch(r"-?\d+", parts[6]):
                        continue
                    religion = int(parts[6])
                    if religion < -1:
                        continue
                name = json.loads(parts[7])
            if name is not None and (type(name) is not str or not name or religion is None or religion < 0):
                continue
            city.religion_majority_id = religion
            city.religion_majority_name = name
            city.religion_majority_source = "InGame"
        except (ValueError, TypeError, AttributeError):
            continue


def parse_cities_response(lines: list[str]) -> tuple[list[CityInfo], list[str]]:
    return observe_cities_response(lines).value


def observe_cities_response(lines: list[str], *, require_count: bool = False) -> Observation[tuple[list[CityInfo], list[str]]]:
    try:
        records, encoded = _city_records(lines)
    except (ValueError, TypeError, OverflowError):
        return Observation(([], []), ("City response contains an invalid JSON frame",))
    cities = []
    distances: list[str] = []
    problems: list[str] = []
    city_by_id: dict[int, CityInfo] = {}
    counts: list[int] = []
    for parts in records:
        tag = parts[0]
        if tag == "CITY_COUNT":
            try:
                if len(parts) != 2:
                    raise ValueError("Invalid city count")
                if encoded:
                    count = _json_int(parts[1])
                    if count < 0:
                        raise ValueError("Negative city count")
                else:
                    raw = parts[1]
                    if not raw.isascii() or not raw.isdigit():
                        raise ValueError("Invalid city count")
                    count = int(raw)
                counts.append(count)
            except (ValueError, TypeError, OverflowError):
                problems.append("City count is invalid")
            continue
        if tag == "CITYRELIGION":
            continue
        if tag == "DIST":
            if len(parts) >= 4:
                distances.append(f"{parts[1]} <-> {parts[2]}: {parts[3]} tiles")
            continue
        if tag == "CITYATTACKS":
            cid = _record_id(parts)
            if len(parts) == 3 and cid in city_by_id:
                city_by_id[cid].attack_targets_known = _record_bool(parts[2])
            continue
        if tag == "CITYRESOURCES":
            cid = _record_id(parts)
            if len(parts) == 3 and cid in city_by_id:
                known = _record_bool(parts[2])
                if known is not None:
                    city_by_id[cid].resource_visibility_known = known
            continue
        if tag == "CITYSITES":
            cid = _record_id(parts)
            if len(parts) == 3 and cid in city_by_id:
                try:
                    city_by_id[cid].archaeology_sites = _tile_hints(parts[2])
                except ValueError:
                    pass
            continue
        if tag == "CITYTILES":
            cid = _record_id(parts)
            if len(parts) >= 4 and cid in city_by_id:
                try:
                    city_by_id[cid].unimproved_resources = _tile_hints(parts[2])
                    city_by_id[cid].pillaged_improvements = _tile_hints(parts[3])
                except ValueError:
                    pass
            continue
        if tag == "CITYFACTS":
            try:
                convert = _json_int if encoded else int
                cid, owner, seed = convert(parts[1]), convert(parts[2]), convert(parts[4])
                if len(parts) == 6 and parts[3].startswith("CIVILIZATION_") and cid in city_by_id:
                    city = city_by_id[cid]
                    city.owner_id = owner
                    city.game_identity = (parts[3].removeprefix("CIVILIZATION_").lower(), seed)
                    city.completed_districts = _record_list(parts[5], ";")
            except (IndexError, ValueError, TypeError, AttributeError):
                pass
            continue
        if tag == "CITYBLDG":
            cid = _record_id(parts)
            if len(parts) >= 3 and cid in city_by_id:
                try:
                    city_by_id[cid].buildings = _record_list(parts[2], ",")
                except ValueError:
                    pass
            continue
        if encoded:
            if tag != "CITY":
                problems.append("City response contains a truncated or unrecognized row")
                continue
            try:
                parts = _json_city_parts(parts)
            except (ValueError, TypeError, OverflowError):
                problems.append("City response contains invalid city fields")
                continue
        if len(parts) < 14 or (require_count and len(parts) != 30):
            problems.append("City response contains a truncated or unrecognized row")
            continue
        try:
            x_str, y_str = parts[2].split(",")

            def _split_hp(s: str) -> tuple[int, int]:
                if "/" in s:
                    a, b = s.split("/")
                    return int(a), int(b)
                return 0, 0

            def_str = int(parts[15]) if len(parts) > 15 and parts[15].isdigit() else 0
            gar_hp, gar_max = _split_hp(parts[16]) if len(parts) > 16 else (0, 0)
            wall_hp, wall_max = _split_hp(parts[17]) if len(parts) > 17 else (0, 0)
            city = CityInfo(
                city_id=int(parts[0]),
                name=parts[1],
                x=int(x_str),
                y=int(y_str),
                population=int(parts[3]),
                food=float(parts[4]),
                production=float(parts[5]),
                gold=float(parts[6]),
                science=float(parts[7]),
                culture=float(parts[8]),
                faith=float(parts[9]),
                housing=float(parts[10]),
                amenities=int(parts[11]),
                turns_to_grow=int(parts[12]),
                currently_building=parts[13],
                production_turns_left=int(parts[14]) if len(parts) > 14 else 0,
                defense_strength=def_str,
                garrison_hp=gar_hp,
                garrison_max_hp=gar_max,
                wall_hp=wall_hp,
                wall_max_hp=wall_max,
                attack_targets=[t for t in (parts[18].split(";") if len(parts) > 18 else []) if t],
                pillaged_districts=[d for d in (parts[19].split(";") if len(parts) > 19 else []) if d],
                districts=[d for d in (parts[20].split(";") if len(parts) > 20 else []) if d],
                loyalty=float(parts[21]) if len(parts) > 21 else 100.0,
                loyalty_max=float(parts[22]) if len(parts) > 22 else 100.0,
                loyalty_per_turn=float(parts[23]) if len(parts) > 23 else 0.0,
                turns_to_loyalty_flip=int(parts[24]) if len(parts) > 24 else 0,
                food_surplus=float(parts[25]) if len(parts) > 25 else 0.0,
                food_stored=float(parts[26]) if len(parts) > 26 else 0.0,
                growth_threshold=int(parts[27]) if len(parts) > 27 else 0,
                pillaged_buildings=[b for b in (parts[28].split(";") if len(parts) > 28 else []) if b],
                garrison_unit=parts[29] if len(parts) > 29 else "",
            )
            if any(isinstance(value, float) and not math.isfinite(value) for value in vars(city).values()):
                raise ValueError("non-finite city metric")
        except (ValueError, OverflowError):
            problems.append("City response contains invalid city fields")
            continue
        city_id = city.city_id
        if city_id in city_by_id:
            problems.append(f"City response repeats city ID {city_id}")
            continue
        city_by_id[city_id] = city
        cities.append(city)
    if (require_count or counts) and counts != [len(cities)]:
        problems.append("City count missing, duplicated or inconsistent with the observed cities")
    _attach_city_majorities(records, cities, encoded=encoded)
    return Observation((cities, distances), tuple(problems))


def parse_city_production_response(lines: list[str]) -> list[ProductionOption]:
    options = []
    indexed = {}
    def number(value):
        try:
            result=float(value)
            return result if math.isfinite(result) and result>=0 else None
        except (TypeError,ValueError):return None
    for line in lines:
        if line.startswith('ERR:'):
            raise ValueError(line)
        if line.startswith(
            ("UNITS:", "BUILDINGS:", "DISTRICTS:", "PROJECTS:", "REPAIRS:")
        ):
            continue
        parts = line.split("|")
        if parts[0]=='PRODUCTION_FACTS':
            if len(parts)!=5 or not options or (options[-1].category,options[-1].item_name)!=(parts[1],parts[2]):
                raise ValueError('Malformed or unbound production facts')
            options[-1].base_cost=number(parts[3])
            options[-1].production_progress=number(parts[4])
            continue
        if parts[0] == 'PRODUCIBLE':
            indexed[(parts[1], parts[2])].can_produce = {'true': True, 'false': False, 'nil': None}[parts[3]]
            continue
        if parts[0] == 'PURCHASE':
            if len(parts) != 9:
                raise ValueError('Malformed purchase quote')
            quote = PurchaseQuote(
                currency=parts[3], cost=float(parts[4]) if parts[4] != 'nil' else None,
                balance=float(parts[5]) if parts[5] != 'nil' else None,
                can_purchase={'true': True, 'false': False, 'nil': None}[parts[6]],
                visible={'true': True, 'false': False, 'nil': None}[parts[7]],
                reasons=[unquote(value) for value in parts[8].split(';') if value],
            )
            indexed[(parts[1], parts[2])].purchases.append(quote)
            continue
        if len(parts) >= 3 and parts[0] in ("UNIT", "BUILDING", "DISTRICT", "PROJECT"):
            is_repair = len(parts) > 5 and parts[5] == "REPAIR"
            repair_x = None
            repair_y = None
            if is_repair and parts[0] == "DISTRICT" and len(parts) > 6:
                coords = parts[6].split(",")
                if len(coords) == 2:
                    repair_x, repair_y = int(coords[0]), int(coords[1])
            options.append(
                ProductionOption(
                    category=parts[0],
                    item_name=parts[1],
                    cost=number(parts[2]),
                    turns=int(parts[3]) if len(parts)>3 and re.fullmatch(r'\d+',parts[3]) else None,
                    gold_cost=float(parts[4]) if len(parts) > 4 else -1,
                    is_repair=is_repair,
                    repair_x=repair_x,
                    repair_y=repair_y,
                )
            )
            if not is_repair:
                indexed[(parts[0], parts[1])] = options[-1]
    return options


def confirm_city_focus(rows: list[str], city: str, name: str, token: str, goal: str) -> str | None:
    expected = "|".join(("CITY_FOCUS_CONFIRMED", token, city, goal))
    matches = [row for row in rows if row.startswith("CITY_FOCUS_CONFIRMED|")]
    if matches == [expected]:
        label = "FOCUS_CLEARED" if name == "DEFAULT" else "FOCUS_SET"
        return f"{label}|city:{city}|{name}|Native Citizens confirmed."
    return None


def confirm_production(rows: list[str], receipt: str, item: str, target: tuple[int, int] | None,
                       *, building_token: str | None = None) -> str | None:
    if building_token is not None:
        records = [row for row in rows if row.startswith("BUILDING_PRODUCTION|")]
        return receipt if records == [f"BUILDING_PRODUCTION|{building_token}"] else None
    if target is None:
        return receipt if any(line.startswith("CONFIRMED|") for line in rows) else None
    if f"PRODUCTION|{item}" not in rows:
        return None
    for line in rows:
        fields = line.split("|")
        if len(fields) != 4 or fields[:2] != ["DISTRICT", item]:
            continue
        try:
            position = tuple(float(value) for value in fields[2:])
        except ValueError:
            continue
        if position == target:
            return receipt
    return None
