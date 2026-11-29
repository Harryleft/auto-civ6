from __future__ import annotations

import math
import json
import re
from urllib.parse import unquote

from civ_mcp.lua._helpers import SENTINEL, _bail, _int, _lua_get_unit
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua.models import GPAdvisorCity, GPAdvisorResult, GreatPersonInfo, GreatPeopleReport


def build_great_people_query(individual_id: int | None = None, class_type: str | None = None) -> str:
    if individual_id is not None and (type(individual_id) is not int or individual_id < 0):
        raise ValueError('individual_id must be a nonnegative integer')
    if class_type is not None and (not isinstance(class_type, str) or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', class_type)):
        raise ValueError('class_type must be a GREAT_PERSON_CLASS_ identifier')
    return LUA_JSON + f"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local requestedId = {json.dumps(str(individual_id)) if individual_id is not None else 'nil'}
local requestedClass = {json.dumps(class_type) if class_type is not None else 'nil'}
local gp = Game.GetGreatPeople()
if gp == nil then {_bail("ERR:NO_GP_SYSTEM|Great People system not available")} end
local timelineOK,timeline = pcall(function()return gp:GetTimeline()end)
if not timelineOK or type(timeline)~='table' then {_bail("ERR:NO_TIMELINE|No complete great people timeline")} end
""" + r'''
local function number(fn)
 local ok,v=pcall(fn)
 if ok and type(v)=='number' and v==v and v>=0 and v<2147483647 then return v end
end
local function boolean(fn)
 local ok,v=pcall(fn);if ok and type(v)=='boolean'then return v end
end
local function name(row)
 local ok,value=pcall(function()return Locale.Lookup(row.Name)end)
 return ok and type(value)=='string' and value or 'Unknown'
end
local function integer(v)return type(v)=='number'and v==v and v>=0 and v<2147483647 and v==math.floor(v)end
local scanComplete=true
local reasons={}
local function incomplete(reason)
 scanComplete=false
 if not reasons[reason]then reasons[reason]=true;emit('GP_TIMELINE_ERROR',reason)end
end
local function getAbility(entry,ind)
    local parts={}
    for _,pair in ipairs({{"action",entry.ActionNameText},{"usage",entry.ActionUsageText},
        {"effect",entry.ActionEffectText},{"passive",entry.PassiveEffectText}}) do
        if type(pair[2])=="string" and pair[2]~="" then parts[#parts+1]=pair[1]..": "..pair[2] end
    end
    if ind.ActionCharges~=nil then parts[#parts+1]="definition action charges "..tostring(ind.ActionCharges) end
    local ok,conditions=pcall(function()return gp:GetEarnConditionsText(me,entry.Individual)end)
    if ok and type(conditions)=="string" and conditions~="" then parts[#parts+1]="earn conditions: "..conditions end
    if #parts==0 then parts[1]="Native timeline description unavailable; expand current rules before judging effects" end
    return table.concat(parts,"; ")
end
local slots={};local nativeTotal=0
for key in pairs(timeline)do
 nativeTotal=nativeTotal+1
 if integer(key)and key>=1 then slots[#slots+1]=key else incomplete('TIMELINE_SHAPE_UNKNOWN')end
end
table.sort(slots)
for index,key in ipairs(slots)do if index~=key then incomplete('TIMELINE_SHAPE_UNKNOWN')end end
local matched,shown=0,0
local seen={}
local exhaustedCount=0
local exhaustedClasses={}
for _,key in ipairs(slots)do
 local entry=timeline[key]
 if type(entry)~='table'or not integer(entry.Class)then
  incomplete('ENTRY_IDENTITY_UNKNOWN')
 elseif entry.Individual==nil and entry.Cost==2147483647 then
  local bound,classInfo=pcall(function()return GameInfo.GreatPersonClasses[entry.Class]end)
  local currentClass=bound and classInfo and classInfo.GreatPersonClassType
  if type(currentClass)~='string'or not currentClass:match('^GREAT_PERSON_CLASS_[A-Z0-9_]+$')then
   incomplete('EXHAUSTED_CLASS_BINDING_UNKNOWN')
  elseif exhaustedClasses[currentClass]then incomplete('DUPLICATE_EXHAUSTED_CLASS')
  else
   exhaustedClasses[currentClass]=true;exhaustedCount=exhaustedCount+1
   emit('GP_EXHAUSTED',entry.Class,currentClass)
  end
 elseif not integer(entry.Individual)then
  incomplete('ENTRY_IDENTITY_UNKNOWN')
 elseif seen[entry.Individual]then incomplete('DUPLICATE_INDIVIDUAL')
 else
  seen[entry.Individual]=true
  local bound,classInfo,indivInfo=pcall(function()return GameInfo.GreatPersonClasses[entry.Class],GameInfo.GreatPersonIndividuals[entry.Individual]end)
  if not bound or not classInfo or not indivInfo then incomplete('ENTRY_BINDING_UNKNOWN')
  else
   local currentClass=classInfo.GreatPersonClassType
   local classKnown=type(currentClass)=='string'and currentClass:match('^GREAT_PERSON_CLASS_[A-Z0-9_]+$')~=nil
   if not classKnown then incomplete('CLASS_TYPE_UNKNOWN')end
   local classConsistent=indivInfo.GreatPersonClassType==nil or indivInfo.GreatPersonClassType==currentClass
   local idConsistent=indivInfo.Index==nil or indivInfo.Index==entry.Individual
   if not classConsistent or not idConsistent then incomplete('ENTRY_BINDING_MISMATCH')
   elseif (requestedId==nil or requestedId==string.format('%.17g',entry.Individual))and
       (requestedClass==nil or(classKnown and requestedClass==currentClass))then
    matched=matched+1
    local observed=pcall(function()
        local className=name(classInfo)
        local indivName=name(indivInfo)
        local eraInfo=entry.Era~=nil and GameInfo.Eras and GameInfo.Eras[entry.Era]
        local eraName=eraInfo and name(eraInfo)or 'Unknown'
        local claimant = "Unclaimed"
        if entry.Claimant and entry.Claimant >= 0 then
            local cfg = PlayerConfigurations[entry.Claimant]
            if cfg then claimant = Locale.Lookup(cfg:GetCivilizationShortDescription()) end
        end
        local myPoints=number(function()return Players[me]:GetGreatPeoplePoints():GetPointsTotal(entry.Class)end)
        local threshold=number(function()return entry.Cost end)
        local ability=getAbility(entry,indivInfo)
        local goldCost=number(function()return gp:GetPatronizeCost(me,entry.Individual,YieldTypes.GOLD)end)
        local faithCost=number(function()return gp:GetPatronizeCost(me,entry.Individual,YieldTypes.FAITH)end)
        local canRecruit=boolean(function()return gp:CanRecruitPerson(me,entry.Individual)end)
        local canGold=boolean(function()return gp:CanPatronizePerson(me,entry.Individual,YieldTypes.GOLD)end)
        local canFaith=boolean(function()return gp:CanPatronizePerson(me,entry.Individual,YieldTypes.FAITH)end)
        local goldBalance=number(function()return Players[me]:GetTreasury():GetGoldBalance()end)
        local faithBalance=number(function()return Players[me]:GetReligion():GetFaithBalance()end)
        emit('GP',className,indivName,eraName,threshold,claimant,myPoints,ability,goldCost,faithCost,
          canRecruit,entry.Individual,canGold,canFaith,goldBalance,faithBalance,currentClass)
    end)
    if observed then shown=shown+1 else incomplete('ENTRY_OBSERVATION_UNKNOWN')end
   end
  end
 end
end
emit('GP_TIMELINE',nativeTotal,matched,shown,scanComplete,requestedId,requestedClass,exhaustedCount)
local function escape(value)
 return tostring(value):gsub('%%','%%25'):gsub('|','%%7C'):gsub('\r','%%0D'):gsub('\n','%%0A')
end
local function wire(value)
 if value==nil or value==NULL then return '?' end
 if type(value)=='number' then return string.format('%.17g',value) end
 return escape(value)
end
for _,row in ipairs(rows) do
 local tag=row[1]
 if tag=='GP_TIMELINE_ERROR' then print('GP_TIMELINE_ERROR|'..wire(row[2]))
 elseif tag=='GP_EXHAUSTED' then print('GP_EXHAUSTED|'..wire(row[2])..'|'..wire(row[3]))
 elseif tag=='GP' then
  local costs='gold:'..wire(row[9])..',faith:'..wire(row[10])..',recruit:'..wire(row[11])
    ..',can_gold:'..wire(row[13])..',can_faith:'..wire(row[14])..',gold_balance:'..wire(row[15])..',faith_balance:'..wire(row[16])
  print('GP|'..wire(row[2])..'|'..wire(row[3])..'|'..wire(row[4])..'|'..wire(row[5])..'|'..wire(row[6])..'|'..wire(row[7])..'|'..wire(row[8])..'|'..costs..'|'..wire(row[12])..'|'..wire(row[17]))
 elseif tag=='GP_TIMELINE' then
  print('GP_TIMELINE|'..wire(row[2])..'|'..wire(row[3])..'|'..wire(row[4])..'|'..wire(row[5])..'|'..wire(row[6])..'|'..wire(row[7])..'|'..wire(row[8]))
 end
end
print('GP_JSON|'..encode({schema_version=1,rows=rows}))
''' + f'print("{SENTINEL}")'


def _records(lines: list[str], prefix: str) -> list[list]:
    if any(line.startswith(prefix + "|") for line in lines):
        return decode_rows([line for line in lines if line == SENTINEL or line.startswith(prefix + "|")], prefix)
    return [line.split("|") for line in lines]


def _person(parts: list, native: bool = False) -> GreatPersonInfo:
    if native:
        if (len(parts) != 17 or not valid_cells(parts[1:16], "sssNsNsNNBiBBNN")
                or type(parts[11]) is not int or parts[11] < 0
                or any(isinstance(parts[i], str) for i in (4, 6, 8, 9, 10, 12, 13, 14, 15))):
            raise ValueError('malformed candidate')
        if parts[16] is not None and (type(parts[16]) is not str
                                      or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', parts[16])):
            raise ValueError('invalid candidate class')
        if any(parts[i] is not None and not 0 <= parts[i] < 2147483647 for i in (4, 6, 8, 9, 14, 15)):
            raise ValueError('invalid candidate number')
        values = parts[1:]
    else:
        text = unquote if len(parts) > 10 else lambda value: value
        costs = {}
        if len(parts) >= 10:
            for kv in parts[8].split(","):
                key, _, value = kv.partition(":")
                if key in ('recruit', 'can_gold', 'can_faith'):
                    costs[key] = {'true': True, 'false': False}.get(value)
                else:
                    try:
                        number = float(value)
                        costs[key] = number if math.isfinite(number) and 0 <= number < 2147483647 else None
                    except ValueError:
                        costs[key] = None
        values = [
            text(parts[1]), text(parts[2]), text(parts[3]),
            None if parts[4] == "?" else float(parts[4]), text(parts[5]),
            None if parts[6] == "?" else float(parts[6]),
            unquote(parts[7]) if len(parts) >= 8 else "", costs.get('gold'), costs.get('faith'),
            costs.get('recruit'), _int(parts[9]) if len(parts) >= 10 else 0,
            costs.get("can_gold"), costs.get("can_faith"), costs.get("gold_balance"),
            costs.get("faith_balance"), unquote(parts[10]) if len(parts) > 10 and parts[10] != '?' else None,
        ]
    return GreatPersonInfo(*values)


def parse_great_people_response(lines: list[str]) -> list[GreatPersonInfo]:
    native = any(line.startswith("GP_JSON|") for line in lines)
    return [_person(row, native) for row in _records(lines, "GP_JSON")
            if row[0] == "GP" and (native or len(row) >= 7)]


def _index(value) -> int:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    raise ValueError('nonnegative integer required')


def parse_great_people_report(lines: list[str]) -> GreatPeopleReport:
    native = any(line.startswith("GP_JSON|") for line in lines)
    mirror = None
    if native:
        legacy = [line for line in lines if line.startswith(
            ('GP|', 'GP_EXHAUSTED|', 'GP_TIMELINE|', 'GP_TIMELINE_ERROR|'))]
        if legacy:
            mirror = parse_great_people_report(legacy)
    def finish(result):
        if mirror:
            result.errors.extend(error for error in mirror.errors if error not in result.errors)
            result.scan_complete = result.scan_complete and mirror.scan_complete
        return result
    records = _records(lines, "GP_JSON")
    people, errors = [], []
    markers = [row for row in records if row[0] == 'GP_TIMELINE']
    for row in records:
        tag = row[0]
        if tag == 'GP_TIMELINE_ERROR':
            if not native:
                errors.append(unquote(row[1]))
            elif len(row) == 2 and isinstance(row[1], str):
                errors.append(row[1])
            else:
                errors.append('TIMELINE_ERROR_INVALID')
        elif tag == 'GP':
            try:
                parsed = _person(row, native)
                people.append(parsed)
                if markers and ((native and parsed.class_type is None) or
                                (not native and (len(row) != 11 or not row[9].isdigit()
                                                 or parsed.class_type is None))):
                    errors.append('CANDIDATE_IDENTITY_INCOMPLETE')
            except (ValueError, TypeError, IndexError, OverflowError):
                errors.append('CANDIDATE_ROW_INVALID')
    result = GreatPeopleReport(people=people, shown=len(people), errors=errors)
    for row in records:
        if row[0] != 'GP_EXHAUSTED':
            continue
        try:
            class_type = row[2] if native else unquote(row[2]) if len(row) == 3 else ''
            if len(row) != 3 or not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', class_type):
                raise ValueError('invalid exhausted class')
            _index(row[1])
        except (ValueError, TypeError):
            result.errors.append('EXHAUSTED_CLASS_INVALID')
        else:
            if class_type in result.exhausted_classes:
                result.errors.append('EXHAUSTED_CLASS_DUPLICATED')
            else:
                result.exhausted_classes.append(class_type)
    if len(markers) != 1 or len(markers[0]) not in (7, 8) or (native and len(markers[0]) != 8):
        result.errors.append('TIMELINE_COMPLETENESS_UNKNOWN')
        return finish(result)
    meta = markers[0]
    try:
        result.native_total, result.matched, native_shown = [_index(value) for value in meta[1:4]]
        complete = meta[4] is True if native else meta[4] == 'true'
        if (native and type(meta[4]) is not bool) or (not native and meta[4] not in ('true', 'false')):
            raise ValueError('invalid completeness')
    except (ValueError, TypeError, IndexError):
        result.errors.append('TIMELINE_METADATA_INVALID')
        return finish(result)
    if len(meta) == 8:
        try:
            result.exhausted_count = _index(meta[7])
        except (ValueError, TypeError):
            result.errors.append('TIMELINE_METADATA_INVALID')
    if meta[5] not in (None, '?'):
        try:
            result.individual_id = _index(meta[5])
        except (ValueError, TypeError):
            result.errors.append('TIMELINE_FILTER_INVALID')
    if meta[6] not in (None, '?'):
        try:
            if not isinstance(meta[6], str):
                raise ValueError('invalid class filter')
            class_type = meta[6] if native else unquote(meta[6])
            result.class_type = class_type
            if not re.fullmatch(r'GREAT_PERSON_CLASS_[A-Z0-9_]+', class_type):
                raise ValueError('invalid class filter')
        except (ValueError, TypeError):
            result.errors.append('TIMELINE_FILTER_INVALID')
    if result.exhausted_count != len(result.exhausted_classes):
        result.errors.append('EXHAUSTED_COUNT_MISMATCH')
    if (not result.native_total >= result.matched + result.exhausted_count
            or not result.matched >= native_shown or native_shown != len(people)):
        result.errors.append('TIMELINE_COUNT_MISMATCH')
    if len({p.individual_id for p in people}) != len(people):
        result.errors.append('TIMELINE_IDENTITY_DUPLICATED')
    if any((result.individual_id is not None and p.individual_id != result.individual_id)
           or (result.class_type is not None and p.class_type != result.class_type) for p in people):
        result.errors.append('TIMELINE_FILTER_MISMATCH')
    result.scan_complete = complete and not result.errors
    return finish(result)


def build_gp_advisor_query(unit_index: int) -> str:
    sentinel = SENTINEL
    return LUA_JSON + f"""
local rows,emit=rowSink()
{_lua_get_unit(unit_index)}
local uInfo = GameInfo.Units[unit:GetType()]
if not uInfo then {_bail("ERR:UNIT_INFO_NOT_FOUND")} end
local gp=unit:GetGreatPerson()
if not gp then {_bail("ERR:NOT_A_GREAT_PERSON")} end
local classInfo=GameInfo.GreatPersonClasses[gp:GetClass()]
local gpClass=classInfo and classInfo.GreatPersonClassType
if not gpClass then {_bail("ERR:UNKNOWN_GP_CLASS")} end
local classFacts = {{
    GREAT_PERSON_CLASS_SCIENTIST = {{"DISTRICT_CAMPUS", "YIELD_SCIENCE"}},
    GREAT_PERSON_CLASS_ENGINEER = {{"DISTRICT_INDUSTRIAL_ZONE", "YIELD_PRODUCTION"}},
    GREAT_PERSON_CLASS_MERCHANT = {{"DISTRICT_COMMERCIAL_HUB", "YIELD_GOLD"}},
    GREAT_PERSON_CLASS_WRITER = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_ARTIST = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_MUSICIAN = {{"DISTRICT_THEATER", "YIELD_CULTURE"}},
    GREAT_PERSON_CLASS_PROPHET = {{"DISTRICT_HOLY_SITE", "YIELD_FAITH"}},
    GREAT_PERSON_CLASS_GENERAL = {{"DISTRICT_ENCAMPMENT", "YIELD_PRODUCTION"}},
    GREAT_PERSON_CLASS_ADMIRAL = {{"DISTRICT_HARBOR", "YIELD_GOLD"}},
}}
local facts = classFacts[gpClass]
if not facts then {_bail("ERR:UNKNOWN_GP_CLASS")} end
local targetDist,yieldType = facts[1],facts[2]
local charges = -1
if gp then pcall(function() charges = gp:GetActionCharges() end) end
emit("GP_INFO",Locale.Lookup(unit:GetName()),gpClass,targetDist,unit:GetX(),unit:GetY(),charges)
local validPlotSet = {{}}
local highlightKnown = pcall(function()
    local plots = gp:GetActivationHighlightPlots()
    assert(type(plots)=="table")
    for _,index in ipairs(plots) do assert(type(index)=="number");validPlotSet[index]=true end
end)
local citiesKnown=true
local yieldIdx = -1
if yieldType then pcall(function() yieldIdx = GameInfo.Yields[yieldType].Index end) end
local isCultural = gpClass == "GREAT_PERSON_CLASS_WRITER" or gpClass == "GREAT_PERSON_CLASS_ARTIST" or gpClass == "GREAT_PERSON_CLASS_MUSICIAN"
local targetDistInfo = GameInfo.Districts[targetDist]
if not targetDistInfo then {_bail("ERR:DISTRICT_NOT_FOUND")} end
for i, city in Players[me]:GetCities():Members() do
    local cityOK = pcall(function()
        local districts = city:GetDistricts()
        if districts:HasDistrict(targetDistInfo.Index, true) then
            local dObj = districts:GetDistrict(targetDistInfo.Index)
            if dObj then
                local dx, dy = dObj:GetX(), dObj:GetY()
                local pPlot = Map.GetPlot(dx, dy)
                local plotIdx = pPlot:GetIndex()
                local canAct = nil
                if highlightKnown then canAct = validPlotSet[plotIdx] == true end
                local dist = Map.GetPlotDistance(unit:GetX(), unit:GetY(), dx, dy)
                local cityYield = nil
                if yieldIdx >= 0 then
                    pcall(function() local v=city:GetYield(yieldIdx);if type(v)=="number" and v==v and math.abs(v)<math.huge then cityYield=v end end)
                end
                local slotsFree = -1
                local slotsTotal = -1
                if isCultural then
                    pcall(function()
                        local bldgs = city:GetBuildings()
                        local free = 0
                        local total = 0
                        for bld in GameInfo.Buildings() do
                            local has=bldgs:HasBuilding(bld.Index)
                            assert(type(has)=="boolean", "BUILDING_PRESENCE_UNKNOWN")
                            if has then
                                local count=bldgs:GetNumGreatWorkSlots(bld.Index)
                                assert(type(count)=="number" and count>=0 and count<math.huge and count==math.floor(count), "GREAT_WORK_SLOT_COUNT_UNKNOWN")
                                for slot=0,count-1 do
                                    local typ=bldgs:GetGreatWorkSlotType(bld.Index,slot)
                                    local work=bldgs:GetGreatWorkInSlot(bld.Index,slot)
                                    assert(type(typ)=="number" and typ>=0 and typ<math.huge and typ==math.floor(typ), "GREAT_WORK_SLOT_TYPE_UNKNOWN")
                                    assert(type(work)=="number" and work>=-1 and work<math.huge and work==math.floor(work), "GREAT_WORK_SLOT_UNKNOWN")
                                    total=total+1
                                    if work==-1 then free=free+1 end
                                end
                            end
                        end
                        slotsFree = free
                        slotsTotal = total
                    end)
                end
                emit("GP_CITY",Locale.Lookup(city:GetName()),city:GetID(),dx,dy,canAct,dist,cityYield,slotsFree,slotsTotal)
            end
        end
    end)
    if not cityOK then citiesKnown=false end
end
emit("GP_SCAN",citiesKnown)
print("GP_ADVISOR_JSON|"..encode({{schema_version=1,rows=rows}}))
print("{sentinel}")
"""


def parse_gp_advisor_response(lines: list[str]) -> GPAdvisorResult | None:
    native = any(line.startswith("GP_ADVISOR_JSON|") for line in lines)
    gp_name = gp_class = target_district = ""
    gp_x = gp_y = 0
    charges = -1
    cities: list[GPAdvisorCity] = []
    cities_known = None
    for row in _records(lines, "GP_ADVISOR_JSON"):
        tag = row[0]
        if tag == "GP_INFO" and (native or len(row) >= 7):
            if native and (len(row) != 7 or not valid_cells(row[1:], "sssiii")):
                raise ValueError('Malformed GP advisor identity')
            gp_name, gp_class, target_district = row[1:4]
            gp_x, gp_y, charges = int(row[4]), int(row[5]), int(row[6])
        elif tag == "GP_SCAN":
            if native and (len(row) != 2 or type(row[1]) is not bool):
                raise ValueError('Malformed GP advisor scan marker')
            if len(row) == 2 or not native:
                cities_known = row[1] if native else {"true": True, "false": False}.get(row[1])
        elif tag == "GP_CITY" and (native or len(row) >= 10):
            try:
                if native:
                    if len(row) != 10 or not valid_cells(row[1:], "siiiBiNii"):
                        raise ValueError('malformed advisor city')
                    if row[5] is not None and type(row[5]) is not bool:
                        raise ValueError('unknown activation eligibility')
                    if row[7] is not None and type(row[7]) not in (int, float):
                        raise ValueError('invalid city yield')
                    can_activate, city_yield = row[5], row[7]
                else:
                    can_activate = {"true": True, "false": False}.get(row[5])
                    city_yield = None if row[7] == "?" else float(row[7])
                cities.append(GPAdvisorCity(
                    city_name=row[1], city_id=int(row[2]), district_x=int(row[3]), district_y=int(row[4]),
                    can_activate=can_activate, distance=int(row[6]), city_yield=city_yield,
                    slots_free=int(row[8]), slots_total=int(row[9]),
                ))
            except (ValueError, TypeError, IndexError):
                if native:
                    raise
    if not gp_name:
        return None
    return GPAdvisorResult(
        gp_name=gp_name, gp_class=gp_class, target_district=target_district,
        gp_x=gp_x, gp_y=gp_y, charges=charges, cities=cities, cities_known=cities_known,
    )
