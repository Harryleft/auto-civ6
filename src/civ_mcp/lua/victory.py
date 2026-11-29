from __future__ import annotations

import math

from civ_mcp.observation import Observation
from civ_mcp.lua._helpers import SENTINEL, _int
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua.models import (
    DemographicEntry,
    SpaceProject,
    VictoryPlayerProgress,
    VictoryProgress,
)


def _number(value: str) -> float | None:
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None
    except (ValueError, TypeError):
        return None


def _forecast(value: str) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


_LUA_READ = LUA_JSON + r"""
local rows,emit=rowSink()
local function observed(fn)
    local ok, value = pcall(fn)
    if ok then return value end
end
local function number(value)
    if type(value) == "number" and value == value and value >= 0 and value < math.huge then return value end
end
local function religionID(value)
    if type(value) ~= "number" or value ~= value or math.abs(value) == math.huge
        or value % 1 ~= 0 or value < -1 then return nil end
    if value == -1 or observed(function() return GameInfo.Religions[value] end) then return value end
end
local function wire(value)
    if value == nil then return "unknown" end
    local result = tostring(value):gsub("|", "/"):gsub(".", function(c)
        local byte = string.byte(c)
        return (byte < 32 or byte == 127) and " " or c
    end)
    return result
end
local function projectTypes()
    local types = {"PROJECT_LAUNCH_EARTH_SATELLITE", "PROJECT_LAUNCH_MOON_LANDING"}
    if GameInfo.Projects["PROJECT_LAUNCH_MARS_BASE"] then
        table.insert(types, "PROJECT_LAUNCH_MARS_BASE")
    else
        for _, key in ipairs({"PROJECT_LAUNCH_MARS_REACTOR", "PROJECT_LAUNCH_MARS_HABITATION", "PROJECT_LAUNCH_MARS_HYDROPONICS"}) do
            table.insert(types, key)
        end
    end
    table.insert(types, "PROJECT_LAUNCH_EXOPLANET_EXPEDITION")
    return types
end
"""

_LUA_PROJECTS = r"""
for _, projType in ipairs(projectTypes()) do
    local row = GameInfo.Projects[projType]
    if row then
        local techType = row.PrereqTech or ""
        local tech = GameInfo.Technologies[techType]
        local hasTech = techType == "" or observed(function() return p:GetTechs():HasTech(tech.Index) end)
        local completed = number(observed(function() return p:GetStats():GetNumProjectsAdvanced(row.Index) end))
        local status, pct, turns, cost, cityName = "unknown", nil, nil, nil, ""
        local building, queuesKnown, eligibilityKnown, canProduce = false, true, true, false
        local okCities = pcall(function()
            for _, city in p:GetCities():Members() do
                local bq = city:GetBuildQueue()
                local okHash, hash = pcall(function() return bq:GetCurrentProductionTypeHash() end)
                if not okHash or (hash ~= nil and (type(hash) ~= "number" or hash ~= hash or math.abs(hash) == math.huge)) then
                    queuesKnown = false
                end
                if okHash and hash == row.Hash then
                    building = true
                    cityName = Locale.Lookup(city:GetName())
                    cost = number(observed(function() return bq:GetProjectCost(row.Index) end))
                    local progress = number(observed(function() return bq:GetProjectProgress(row.Index) end))
                    if cost and cost > 0 and progress then pct = math.floor(progress * 100 / cost) end
                    turns = number(observed(function() return bq:GetTurnsLeft(row.Hash) end))
                end
                local listed = observed(function() return bq:CanProduce(row.Hash, true) end)
                local ready = observed(function() return bq:CanProduce(row.Hash, false, true) end)
                if type(listed) ~= "boolean" or type(ready) ~= "boolean" then
                    eligibilityKnown = false
                elseif listed and ready then
                    canProduce = true
                    if not cost then cost = number(observed(function() return bq:GetProjectCost(row.Index) end)) end
                end
            end
        end)
        if not okCities then queuesKnown, eligibilityKnown = false, false end
        if not canProduce and not eligibilityKnown then canProduce = nil end
        if building then status = "building"
        elseif completed and completed > 0 then status = "completed"
        elseif queuesKnown and completed == 0 then
            if hasTech == false then status = "locked"
            elseif hasTech == true and canProduce ~= nil then status = canProduce and "ready" or "unlocked" end
        end
        emit("SPACEPROJ", wire(projType), wire(Locale.Lookup(row.Name)), status, pct, turns, cost, wire(techType), hasTech, wire(cityName), canProduce, completed)
    end
end
"""

_LUA_VICTORY_FACTS = r"""
do
local me = Game.GetLocalPlayer()
local diplo = Players[me]:GetDiplomacy()
emit("VICTORY_CONTEXT", Game.GetCurrentGameTurn(), me)
local enabledKnown = true
local enabled = {}
local okVictories = pcall(function()
    for row in GameInfo.Victories() do
        local value = observed(function() return Game.IsVictoryEnabled(row.Index) end)
        if type(value) ~= "boolean" then enabledKnown = false
        elseif value then table.insert(enabled, row.VictoryType) end
    end
end)
if not okVictories then enabledKnown = false end
emit("VICTORY_ENABLED_KNOWN", enabledKnown)
for _, key in ipairs(enabled) do emit("VENABLED", wire(key)) end
emit("DIPLO_REQUIRED", (number(observed(function() return GlobalParameters.DIPLOMATIC_VICTORY_POINTS_REQUIRED end))))
local majors, religionCount, religionKnown = {}, {}, true
for id = 0, 62 do
    local p = Players[id]
    if p and p:IsMajor() and p:IsAlive() then
        table.insert(majors, id)
        local religion = religionID(observed(function() return p:GetReligion():GetReligionInMajorityOfCities() end))
        if religion == nil then religionKnown = false
        elseif religion >= 0 then religionCount[religion] = (religionCount[religion] or 0) + 1 end
    end
end
local contactsKnown = true
for _, id in ipairs(majors) do
    local p = Players[id]
    local met = id == me
    if not met then
        local value = observed(function() return diplo:HasMet(id) end)
        if type(value) == "boolean" then met = value else contactsKnown = false end
    end
    if met then
        local name = observed(function() return Locale.Lookup(PlayerConfigurations[id]:GetCivilizationShortDescription()) end)
        local stats = p:GetStats()
        local science = number(observed(function() return stats:GetScienceVictoryPoints() end))
        local needed = number(observed(function() return stats:GetScienceVictoryPointsTotalNeeded() end))
        local rate = number(observed(function() return stats:GetScienceVictoryPointsPerTurn() end))
        local diplomatic = number(observed(function() return stats:GetDiplomaticVictoryPoints() end))
        local spaceports, portsKnown = 0, true
        local okPorts = pcall(function()
            for _, city in p:GetCities():Members() do
                for _, district in city:GetDistricts():Members() do
                    local row = GameInfo.Districts[district:GetType()]
                    if row and row.DistrictType == "DISTRICT_SPACEPORT" then
                        local complete = observed(function() return district:IsComplete() end)
                        if type(complete) ~= "boolean" then portsKnown = false
                        elseif complete then spaceports = spaceports + 1 end
                    end
                end
            end
        end)
        local portsVerified = spaceports
        if not okPorts or not portsKnown then spaceports = nil end
        local advanced, advancedKnown = 0, true
        for _, key in ipairs(projectTypes()) do
            local row = GameInfo.Projects[key]
            if row then
                local count = number(observed(function() return stats:GetNumProjectsAdvanced(row.Index) end))
                if count then advanced = advanced + count else advancedKnown = false end
            end
        end
        if not advancedKnown then advanced = nil end
        local visiting = number(observed(function() return p:GetCulture():GetTouristsTo() end))
        local required, cultureKnown = 0, true
        local team = observed(function() return p:GetTeam() end)
        if type(team) ~= "number" then cultureKnown = false end
        for _, other in ipairs(majors) do
            if other ~= id then
                local otherTeam = observed(function() return Players[other]:GetTeam() end)
                if type(otherTeam) ~= "number" then cultureKnown = false
                elseif otherTeam ~= team then
                    local domestic = number(observed(function() return Players[other]:GetCulture():GetStaycationers() end))
                    if domestic then required = math.max(required, domestic) else cultureKnown = false end
                end
            end
        end
        if cultureKnown then required = required + 1 else required = nil end
        local founded = religionID(observed(function() return p:GetReligion():GetReligionTypeCreated() end))
        local converted = nil
        if religionKnown and founded ~= nil then converted = founded >= 0 and (religionCount[founded] or 0) or 0 end
        emit("VFACT", id, wire(name), science, needed, spaceports, rate, diplomatic, visiting, required, advanced, converted, religionKnown and #majors or nil, portsVerified)
    end
end
emit("VICTORY_CONTACTS_KNOWN", contactsKnown)
emit("VICTORY_COMPLETE")
end
"""


def build_victory_proximity_query() -> str:
    return _LUA_READ + _LUA_VICTORY_FACTS + f'\nprint("VICTORY_JSON|"..encode({{schema_version=1,rows=rows}}))\nprint("{SENTINEL}")\n'


def build_victory_progress_query() -> str:
    return f"""
{_LUA_READ}
local me = Game.GetLocalPlayer()
local pDiplo = Players[me]:GetDiplomacy()
local pCul = Players[me]:GetCulture()
local culturePlayers = {{}}

local dPop, dMil, dFood, dGold, dLand, dProd = {{}}, {{}}, {{}}, {{}}, {{}}, {{}}
for i = 0, 62 do
    local p = Players[i]
    if p and p:IsMajor() and p:IsAlive() then
        local met = i == me or observed(function() return pDiplo:HasMet(i) end) == true
        if met then
            table.insert(culturePlayers, i)
            local cfg = PlayerConfigurations[i]
            local name = wire(Locale.Lookup(cfg:GetCivilizationShortDescription()))
            local st = p:GetStats()
            local sciVP = number(observed(function() return st:GetScienceVictoryPoints() end))
            local sciNeeded = number(observed(function() return st:GetScienceVictoryPointsTotalNeeded() end))
            local diploVP = number(observed(function() return st:GetDiplomaticVictoryPoints() end))
            local tourism = st:GetTourism()
            local milStr = st:GetMilitaryStrength()
            local techs = st:GetNumTechsResearched()
            local civics = st:GetNumCivicsCompleted()
            local relCities = st:GetNumCitiesFollowingReligion()
            local stay = number(observed(function() return p:GetCulture():GetStaycationers() end))
            local createdRel = religionID(observed(function() return p:GetReligion():GetReligionTypeCreated() end))
            local hasRel = nil
            if createdRel ~= nil then hasRel = createdRel >= 0 end
            local nCities = 0; for _ in p:GetCities():Members() do nCities = nCities + 1 end
            local pSci = p:GetTechs():GetScienceYield()
            local pCulYield = p:GetCulture():GetCultureYield()
            local pGold2 = p:GetTreasury():GetGoldYield() - p:GetTreasury():GetTotalMaintenance()
            emit("PLAYER", i, name, p:GetScore(), sciVP, sciNeeded, diploVP, tourism, milStr, techs, civics, relCities, stay, hasRel, nCities, tonumber(string.format("%.1f", pSci)), tonumber(string.format("%.1f", pCulYield)), tonumber(string.format("%.1f", pGold2)))
            if i == me then
                {_LUA_PROJECTS}
            end
            if i ~= me then
                local ourTourists = number(observed(function() return pCul:GetTouristsFrom(i) end))
                local theirStay = number(observed(function() return p:GetCulture():GetStaycationers() end))
                local dominant = observed(function() return pCul:IsDominantOver(i) end)
                if type(dominant) ~= "boolean" then dominant = nil end
                emit("CULTURE", name, ourTourists, theirStay, dominant)
            end
            local cap = p:GetCities():GetCapitalCity()
            local holdsOwn = cap and cap:IsOriginalCapital() or false
            emit("CAPITAL", name, holdsOwn)
            local majRel = religionID(observed(function() return p:GetReligion():GetReligionInMajorityOfCities() end))
            local relName = "unknown"
            if majRel == -1 then relName = "none"
            elseif majRel ~= nil then
                local r = GameInfo.Religions[majRel]
                if r then relName = r.ReligionType end
            end
            emit("RELMAJ", name, relName)
            if createdRel ~= nil and createdRel >= 0 then
                local rEntry = GameInfo.Religions[createdRel]
                local fName = rEntry and Locale.Lookup(rEntry.Name) or "Unknown"
                emit("RELFOUNDED", name, fName)
            end
        end
        local totalPop = 0
        local totalFood, totalProd = 0, 0
        local ownedPlots = 0
        for _, c in p:GetCities():Members() do
            totalPop = totalPop + c:GetPopulation()
            totalFood = totalFood + c:GetYield(0)
            totalProd = totalProd + c:GetYield(1)
            local ok, pp = pcall(function() return Map.GetCityPlots():GetPurchasedPlots(c) end)
            if ok and pp then ownedPlots = ownedPlots + #pp end
        end
        local milVal = p:GetStats():GetMilitaryStrength()
        local netGold = p:GetTreasury():GetGoldYield() - p:GetTreasury():GetTotalMaintenance()
        table.insert(dPop, {{v=totalPop, mine=(i==me)}})
        table.insert(dMil, {{v=milVal, mine=(i==me)}})
        table.insert(dFood, {{v=totalFood, mine=(i==me)}})
        table.insert(dGold, {{v=netGold, mine=(i==me)}})
        table.insert(dLand, {{v=ownedPlots, mine=(i==me)}})
        table.insert(dProd, {{v=totalProd, mine=(i==me)}})
    end
end
for _, sourceID in ipairs(culturePlayers) do
    local source = Players[sourceID]
    local culture = observed(function() return source:GetCulture() end)
    local forecast = observed(function() return culture:GetTurnsUntilVictory() end)
    if type(forecast) ~= "number" or forecast ~= forecast or math.abs(forecast) == math.huge then forecast = nil end
    emit("CULTURE_NATIVE", sourceID, forecast)
    local sourceTeam = observed(function() return source:GetTeam() end)
    for _, targetID in ipairs(culturePlayers) do
        if sourceID ~= targetID then
            local targetTeam = observed(function() return Players[targetID]:GetTeam() end)
            local teamsKnown = number(sourceTeam) ~= nil and number(targetTeam) ~= nil
                and sourceTeam % 1 == 0 and targetTeam % 1 == 0
            if not teamsKnown or sourceTeam ~= targetTeam then
                local dominant = nil
                if teamsKnown then dominant = observed(function() return culture:IsDominantOver(targetID) end) end
                if type(dominant) ~= "boolean" then dominant = nil end
                emit("CULTURE_DOMINANCE", sourceID, targetID, dominant)
            end
        end
    end
end
local function emitDemo(label, arr)
    table.sort(arr, function(a, b) return a.v > b.v end)
    local best, worst, total = arr[1].v, arr[#arr].v, 0
    local myRank, myVal = 0, 0
    for idx, e in ipairs(arr) do
        total = total + e.v
        if e.mine then myRank = idx; myVal = e.v end
    end
    local avg = total / #arr
    emit("DEMO", label, myRank, tonumber(string.format("%.1f", myVal)), tonumber(string.format("%.1f", best)), tonumber(string.format("%.1f", avg)), tonumber(string.format("%.1f", worst)))
end
emitDemo("Population", dPop)
emitDemo("Soldiers", dMil)
emitDemo("CropYield", dFood)
emitDemo("GNP", dGold)
emitDemo("Land", dLand)
emitDemo("Goods", dProd)
local nMajors = 0
local nRels, foundedKnown = 0, true
for i = 0, 62 do
    if Players[i] and Players[i]:IsMajor() and Players[i]:IsAlive() then
        nMajors = nMajors + 1
        local created = religionID(observed(function() return Players[i]:GetReligion():GetReligionTypeCreated() end))
        if created == nil then foundedKnown = false
        elseif created >= 0 then nRels = nRels + 1 end
    end
end
if not foundedKnown then nRels = nil end
emit("RELSLOTS", nRels, math.floor(nMajors / 2) + 1)
{_LUA_VICTORY_FACTS}
print("VICTORY_JSON|"..encode({{schema_version=1,rows=rows}}))
print("{SENTINEL}")
"""


def _bool(value):
    return value if type(value) is bool else {"true": True, "false": False}.get(value)


def _same(value):
    return value


def _fields(row, converters, defaults=None):
    defaults = defaults or {}
    return [convert(row[index]) if index < len(row) else defaults.get(index)
            for index, convert in enumerate(converters, 1)]


_PLAYER_FIELDS = (
    int, _same, _int, _number, _number, _number, _int, _int, _int, _int, _int,
    _number, _bool, _int, float, float, float,
)
_PROJECT_FIELDS = (_same, _same, _same, _number, _number, _number, _same, _bool,
                   _same, _bool, _number)
_SCHEMA = {
    "PLAYER": "isnNNNnnnnnNBnnnn", "SPACE": "sns", "CULTURE": "sNNB",
    "CULTURE_NATIVE": "iN", "CULTURE_DOMINANCE": "iiB", "CAPITAL": "sb",
    "RELMAJ": "ss", "RELFOUNDED": "ss", "RELSLOTS": "Nn",
    "SPACEPROJ": "sssNNNsBsBN", "DEMO": "snnnnn", "VICTORY_CONTEXT": "nn",
    "VICTORY_ENABLED_KNOWN": "b", "VICTORY_CONTACTS_KNOWN": "b",
    "DIPLO_REQUIRED": "N", "VFACT": "isNNNNNNNNNNN", "VICTORY_COMPLETE": "",
    "VENABLED": "s",
}
_MIN_SIZES = {"PLAYER": 14, "SPACEPROJ": 9, "DEMO": 6, "VFACT": 13}
_SINGLETONS = {"VICTORY_CONTEXT", "VICTORY_ENABLED_KNOWN", "VICTORY_CONTACTS_KNOWN",
               "VICTORY_COMPLETE", "DIPLO_REQUIRED", "RELSLOTS"}


def _records(lines, strict=True):
    if lines and isinstance(lines[0], list):
        return lines
    if any(isinstance(line, str) and line.startswith("VICTORY_JSON|") for line in lines):
        records = decode_rows(lines, "VICTORY_JSON")
        if strict:
            if any(row[0] in _SCHEMA and len(row) != len(_SCHEMA[row[0]]) + 1 for row in records):
                raise ValueError("Native victory JSON contains truncated rows")
            if any(not _valid_victory_row(row) for row in records):
                raise ValueError("Native victory JSON contains a malformed row")
            singletons = [row[0] for row in records if row[0] in _SINGLETONS]
            if len(set(singletons)) != len(singletons):
                raise ValueError("Native victory JSON contains a duplicate singleton row")
        return records
    return [line.split("|") for line in lines]


def _parse_records(records) -> VictoryProgress:
    players, facts, space_projects = [], [], []
    our_tourists, their_stay, culture_forecasts = {}, {}, {}
    culture_dominance, capitals, rel_majority, rel_founded_names = {}, {}, {}, {}
    demographics, enabled_victories = {}, set()
    religions_founded = religions_max = 0
    turn = local_player_id = diplomatic_vp_needed = None
    enabled_known = complete = contacts_known = False
    contexts = completions = enabled_markers = 0
    for p in records:
        tag = p[0]
        if tag != "VFACT" and len(p) < _MIN_SIZES.get(tag, len(_SCHEMA.get(tag, "")) + 1):
            continue
        if tag == "PLAYER":
            players.append(VictoryPlayerProgress(*_fields(
                p, _PLAYER_FIELDS, {14: 0, 15: 0.0, 16: 0.0, 17: 0.0})))
        elif tag == "SPACE":
            for player in players:
                if player.name == p[1]:
                    player.spaceports, player.space_progress = int(p[2]), p[3]
                    break
        elif tag == "CULTURE":
            our_tourists[p[1]], their_stay[p[1]] = _number(p[2]), _number(p[3])
        elif tag == "CULTURE_NATIVE":
            culture_forecasts[int(p[1])] = _forecast(p[2])
        elif tag == "CULTURE_DOMINANCE":
            culture_dominance.setdefault(int(p[1]), {})[int(p[2])] = _bool(p[3])
        elif tag == "CAPITAL":
            capitals[p[1]] = p[2] is True or p[2] == "true"
        elif tag == "RELMAJ":
            rel_majority[p[1]] = p[2]
        elif tag == "RELFOUNDED":
            rel_founded_names[p[1]] = p[2]
        elif tag == "RELSLOTS":
            religions_founded, religions_max = _number(p[1]), int(p[2])
        elif tag == "SPACEPROJ":
            space_projects.append(SpaceProject(*_fields(
                p, _PROJECT_FIELDS, {9: "", 10: None, 11: None})))
        elif tag == "DEMO":
            values = _fields(p, (_same, int, float, float, float, float),
                             {6: float(p[5])})
            demographics[p[1]] = DemographicEntry(*values[1:])
        elif tag == "VICTORY_CONTEXT":
            contexts += 1
            if len(p) == 3:
                turn, local_player_id = _number(p[1]), _number(p[2])
        elif tag == "VICTORY_ENABLED_KNOWN":
            enabled_markers += 1
            enabled_known = p[1] is True or p[1] == "true"
        elif tag == "VICTORY_CONTACTS_KNOWN":
            contacts_known = p[1] is True or p[1] == "true"
        elif tag == "DIPLO_REQUIRED":
            diplomatic_vp_needed = _number(p[1])
        elif tag == "VFACT":
            facts.append(p)
        elif tag == "VICTORY_COMPLETE":
            completions += 1
            complete = True
        elif tag == "VENABLED":
            enabled_victories.add(p[1])
    seen = set()
    for fact in facts:
        identifier = _number(fact[1]) if len(fact) > 1 else None
        if (len(fact) not in (13, 14) or identifier is None or not identifier.is_integer()
                or identifier > 62 or identifier in seen):
            complete = False
            continue
        player_id = int(identifier)
        seen.add(player_id)
        player = next((item for item in players if item.player_id == player_id), None)
        if player is None:
            player = VictoryPlayerProgress(player_id, fact[2], 0, None, None, None, 0, 0, 0, 0, 0)
            players.append(player)
        (player.science_vp, player.science_vp_needed, player.spaceports,
         player.science_rate, player.diplomatic_vp, player.culture_visiting,
         player.culture_required, player.completed_space_projects,
         player.religion_civilizations, player.religion_civilizations_required) = map(_number, fact[3:13])
        player.spaceports_verified = (_number(fact[13]) or 0) if len(fact) == 14 else 0
    complete = (complete and contexts == completions == enabled_markers == 1
                and turn is not None and turn.is_integer()
                and local_player_id is not None and local_player_id.is_integer()
                and local_player_id in seen)
    return VictoryProgress(
        players=players, turn=turn, local_player_id=local_player_id, complete=complete,
        enabled_known=enabled_known, diplomatic_vp_needed=diplomatic_vp_needed,
        contacts_known=contacts_known, culture_turns_until_victory=culture_forecasts,
        culture_dominance=culture_dominance, our_tourists_from=our_tourists,
        their_staycationers=their_stay, capitals_held=capitals,
        religion_majority=rel_majority, religion_founded_names=rel_founded_names,
        religions_founded=religions_founded, religions_max=religions_max,
        demographics=demographics, space_projects=space_projects,
        enabled_victories=enabled_victories,
    )


def parse_victory_progress_response(lines: list[str]) -> VictoryProgress:
    return _parse_records(_records(lines))


def _valid_victory_row(row) -> bool:
    fields = row.split("|") if isinstance(row, str) else row
    if not fields or not isinstance(fields[0], str) or fields[0] not in _SCHEMA:
        return False
    tag, values = fields[0], fields[1:]
    schema = _SCHEMA[tag]
    if not _MIN_SIZES.get(tag, len(schema) + 1) - 1 <= len(values) <= len(schema):
        return False
    if not valid_cells(values, schema):
        return False
    try:
        if tag == "VICTORY_CONTEXT":
            return int(values[0]) >= 0 and 0 <= int(values[1]) <= 63
        if tag in {"PLAYER", "VFACT", "CULTURE_NATIVE"}:
            return 0 <= int(values[0]) <= 62
        if tag == "CULTURE_DOMINANCE":
            return all(0 <= int(values[index]) <= 62 for index in (0, 1)) and int(values[0]) != int(values[1])
    except (ValueError, TypeError, OverflowError):
        return False
    return True


def observe_victory_progress_response(lines: list[str]) -> Observation[VictoryProgress]:
    native = any(isinstance(line, str) and line.startswith("VICTORY_JSON|") for line in lines)
    try:
        records = _records(lines, strict=False)
    except (ValueError, TypeError, IndexError, OverflowError) as exc:
        return Observation(_parse_records([]), (f"Victory response incomplete: {exc}",))
    valid, problems, singletons = [], [], set()
    for row in records:
        tag = row[0] if row else ""
        if ((native and tag in _SCHEMA and len(row) != len(_SCHEMA[tag]) + 1)
                or not _valid_victory_row(row)):
            problems.append(f"Victory response incomplete: malformed {tag} row")
            continue
        if tag in _SINGLETONS:
            if tag in singletons:
                problems.append(f"Victory response incomplete: duplicate {tag}")
            singletons.add(tag)
        valid.append(row)
    try:
        value = _parse_records(valid)
    except (ValueError, TypeError, IndexError, OverflowError) as exc:
        value = _parse_records([])
        problems.append(f"Victory response incomplete: {exc}")
    if not value.complete:
        problems.append("Victory response incomplete")
    return Observation(value, tuple(problems))
