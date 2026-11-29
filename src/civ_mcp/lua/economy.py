from __future__ import annotations

from civ_mcp.lua._helpers import (
    SENTINEL,
    _LUA_FMT_FLAT,
    _LUA_FMT_Y,
    _LUA_YIELD_LABELS,
    _lua_get_unit,
)
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows
from civ_mcp.lua.models import TradeDestination, TraderInfo, TradeRouteStatus


def build_trade_capacity_check() -> str:
    return """
local me = Game.GetLocalPlayer()
local tr = Players[me]:GetTrade()
local cap = tr:GetOutgoingRouteCapacity()
local active = 0
for _, city in Players[me]:GetCities():Members() do
    pcall(function()
        local routes = city:GetTrade():GetOutgoingRoutes()
        if routes then active = active + #routes end
    end)
end
print("TRCAP|" .. cap .. "|" .. active)
print("{SENTINEL}")
""".replace("{SENTINEL}", SENTINEL)


def build_trade_routes_query() -> str:
    return (LUA_JSON + _LUA_YIELD_LABELS + "\n" + _LUA_FMT_Y + r"""
local rows,emit=rowSink()
local me = Game.GetLocalPlayer()
local pTrade = Players[me]:GetTrade()
local cap = pTrade:GetOutgoingRouteCapacity()
local tm = Game.GetTradeManager()
local qm = Game.GetQuestsManager()
local tradeQI = GameInfo.Quests["QUEST_SEND_TRADE_ROUTE"]
local tradeQIdx = tradeQI and tradeQI.Index or -1
local traderUIDs = {}
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 then
        local uType = unit:GetType()
        if uType then
            local uInfo = GameInfo.Units[uType]
            if uInfo and uInfo.MakeTradeRoute then
                traderUIDs[unit:GetID()] = true
            end
        end
    end
end
local seenRoutes = {}
local activeCount = 0
local ghostCount = 0
for _, city in Players[me]:GetCities():Members() do
    pcall(function()
        local routes = city:GetTrade():GetOutgoingRoutes()
        if not routes then return end
        for _, r in ipairs(routes) do
            local tid = r.TraderUnitID
            local key = tid .. "_" .. r.DestinationCityPlayer .. "_" .. r.DestinationCityID
            if seenRoutes[key] then return end
            seenRoutes[key] = true
            if not traderUIDs[tid] then
                ghostCount = ghostCount + 1
            else
                activeCount = activeCount + 1
                local origCity = Players[r.OriginCityPlayer]:GetCities():FindID(r.OriginCityID)
                local origName = origCity and Locale.Lookup(origCity:GetName()) or "?"
                local destCity = Players[r.DestinationCityPlayer]:GetCities():FindID(r.DestinationCityID)
                local destName = destCity and Locale.Lookup(destCity:GetName()) or "?"
                local isDom = r.DestinationCityPlayer == me
                local ownerName = "Domestic"
                if not isDom then
                    pcall(function()
                        ownerName = Locale.Lookup(PlayerConfigurations[r.DestinationCityPlayer]:GetCivilizationShortDescription())
                    end)
                end
                local isCS = false
                pcall(function() isCS = Players[r.DestinationCityPlayer]:GetInfluence():CanReceiveInfluence() end)
                local hasQ = false
                if isCS and tradeQIdx >= 0 then
                    pcall(function() hasQ = qm:HasActiveQuestFromPlayer(me, r.DestinationCityPlayer, tradeQIdx) end)
                end
                local hasTP = false
                if destCity then pcall(function() hasTP = destCity:GetTrade():HasActiveTradingPost(me) end) end
                local pOut, relOut, pIn, relIn = 0, "", 0, ""
                if origCity then
                    local majRel = origCity:GetReligion():GetMajorityReligion()
                    if majRel >= 0 then
                        pcall(function() relOut = Locale.Lookup(GameInfo.Religions[majRel].Name) end)
                        pcall(function()
                            pOut = tm:CalculateDestinationReligiousPressureFromPotentialRoute(r.OriginCityPlayer, r.OriginCityID, r.DestinationCityPlayer, r.DestinationCityID, majRel)
                        end)
                    end
                end
                if destCity then
                    local destRel = destCity:GetReligion():GetMajorityReligion()
                    if destRel >= 0 then
                        pcall(function() relIn = Locale.Lookup(GameInfo.Religions[destRel].Name) end)
                        pcall(function()
                            pIn = tm:CalculateOriginReligiousPressureFromPotentialRoute(r.OriginCityPlayer, r.OriginCityID, r.DestinationCityPlayer, r.DestinationCityID, destRel)
                        end)
                    end
                end
                local oy = fmtY(r.OriginYields)
                local dy = fmtY(r.DestinationYields)
                emit("ROUTE", tid, origName, destName, ownerName, isDom, isCS, hasQ, hasTP, pOut, relOut, pIn, relIn, oy, dy)
            end
        end
    end)
end
local routedTraders = {}
for k, _ in pairs(seenRoutes) do
    local tid = tonumber(k:match("^(%d+)_"))
    if tid then routedTraders[tid] = true end
end
for _, unit in Players[me]:GetUnits():Members() do
    local x = unit:GetX()
    if x ~= -9999 then
        local uType = unit:GetType()
        if uType then
            local uInfo = GameInfo.Units[uType]
            if uInfo and uInfo.MakeTradeRoute then
                local uid = unit:GetID()
                if not routedTraders[uid] then
                    emit("IDLE_TRADER", uid, x .. "," .. unit:GetY())
                end
            end
        end
    end
end
emit("TRADE_STATUS", cap, activeCount, ghostCount)
print("TRADE_ROUTES_JSON|"..encode({schema_version=1,rows=rows}))
print("{SENTINEL}")
""").replace("{SENTINEL}", SENTINEL)


def build_trade_destinations_query(unit_index: int) -> str:
    return (LUA_JSON + f"""
local rows,emit=rowSink()
local destRows,emitDest=rowSink()
local function nativeBoolean(value)
    if type(value) ~= "boolean" then error("Native boolean is unknown") end
    return value
end
local function collectDestinations()
local me = Game.GetLocalPlayer()
local unit = UnitManager.GetUnit(me, {unit_index})
if unit == nil then return "UNAVAILABLE", "Trader no longer exists" end
local unitInfo = GameInfo.Units[unit:GetType()]
if not unitInfo or not unitInfo.MakeTradeRoute then return "UNAVAILABLE", "Unit is not a trader" end
local moves = unit:GetMovesRemaining()
local activity = UnitManager.GetActivityType(unit)
if type(moves) ~= "number" or type(activity) ~= "number" or type(ActivityTypes.ACTIVITY_AWAKE) ~= "number" then
    error("Trader readiness is unknown")
end
if moves <= 0 or activity ~= ActivityTypes.ACTIVITY_AWAKE then
    return "UNAVAILABLE", "Trader is not ready (no moves or active orders)"
end
local playerTrade = Players[me]:GetTrade()
if playerTrade:GetNumOutgoingRoutes() >= playerTrade:GetOutgoingRouteCapacity() then
    return "UNAVAILABLE", "Trade route capacity is full"
end
local opInfo = GameInfo.UnitOperations["UNITOPERATION_MAKE_TRADE_ROUTE"]
if opInfo == nil then error("Trade operation unavailable") end
local opHash = opInfo.Hash
local ux, uy = unit:GetX(), unit:GetY()
local tm = Game.GetTradeManager()
local qm = Game.GetQuestsManager()
local tradeQI = GameInfo.Quests["QUEST_SEND_TRADE_ROUTE"]
local tradeQIdx = tradeQI and tradeQI.Index or -1
{_LUA_YIELD_LABELS}
{_LUA_FMT_FLAT}
local origCity = CityManager.GetCityAt(ux, uy)
if not origCity or origCity:GetOwner() ~= me then return "UNAVAILABLE", "Trader must stand in its own city" end
local origCID = origCity:GetID()
local majRel = -1
local relName = ""
if origCity then
    majRel = origCity:GetReligion():GetMajorityReligion()
    if majRel >= 0 then
        pcall(function() relName = Locale.Lookup(GameInfo.Religions[majRel].Name) end)
    end
end
local function enrichDest(i, city, cx, cy, isDom)
    local civ = "Domestic"
    if not isDom then
        pcall(function() civ = Locale.Lookup(PlayerConfigurations[i]:GetCivilizationShortDescription()) end)
    end
    local isCS = false
    pcall(function() isCS = Players[i]:GetInfluence():CanReceiveInfluence() end)
    local hasQ = false
    if isCS and tradeQIdx >= 0 then
        pcall(function() hasQ = qm:HasActiveQuestFromPlayer(me, i, tradeQIdx) end)
    end
    local hasTP = false
    pcall(function() hasTP = city:GetTrade():HasActiveTradingPost(me) end)
    local pOut, pIn, relIn = 0, 0, ""
    if majRel >= 0 then
        pcall(function()
            pOut = tm:CalculateDestinationReligiousPressureFromPotentialRoute(me, origCID, i, city:GetID(), majRel)
        end)
    end
    local destRel = city:GetReligion():GetMajorityReligion()
    if destRel >= 0 then
        pcall(function() relIn = Locale.Lookup(GameInfo.Religions[destRel].Name) end)
        pcall(function()
            pIn = tm:CalculateOriginReligiousPressureFromPotentialRoute(me, origCID, i, city:GetID(), destRel)
        end)
    end
    local oy, dy = "", ""
    pcall(function()
        local y1 = tm:CalculateOriginYieldsFromPotentialRoute(me, origCID, i, city:GetID())
        local y2 = tm:CalculateOriginYieldsFromPath(me, origCID, i, city:GetID())
        local y3 = tm:CalculateOriginYieldsFromModifiers(me, origCID, i, city:GetID())
        oy = fmtFlat(sumFlat(y1, y2, y3))
    end)
    pcall(function()
        local d1 = tm:CalculateDestinationYieldsFromPotentialRoute(me, origCID, i, city:GetID())
        local d2 = tm:CalculateDestinationYieldsFromPath(me, origCID, i, city:GetID())
        local d3 = tm:CalculateDestinationYieldsFromModifiers(me, origCID, i, city:GetID())
        dy = fmtFlat(sumFlat(d1, d2, d3))
    end)
    emitDest("TDEST", Locale.Lookup(city:GetName()), civ, cx .. "," .. cy, isDom, isCS, hasQ, hasTP, pOut, relName, pIn, relIn, oy, dy)
end
local diplo = Players[me]:GetDiplomacy()
local visibility = PlayersVisibility[me]
for i = 0, 62 do
    local player = Players[i]
    if player and player:IsAlive() and (i == me or nativeBoolean(diplo:HasMet(i))) then
        for _, city in player:GetCities():Members() do
            local cx, cy = city:GetX(), city:GetY()
            if not (i == me and city:GetID() == origCID) and nativeBoolean(visibility:IsRevealed(cx, cy)) then
                local tParams = {{}}
                tParams[UnitOperationTypes.PARAM_X0] = cx
                tParams[UnitOperationTypes.PARAM_Y0] = cy
                tParams[UnitOperationTypes.PARAM_X1] = ux
                tParams[UnitOperationTypes.PARAM_Y1] = uy
                if nativeBoolean(UnitManager.CanStartOperation(unit, opHash, nil, tParams)) then
                    local path = tm:GetTradeRoutePath(me, origCID, i, city:GetID())
                    if path ~= nil and type(path) ~= "table" then error("Trade path is unknown") end
                    if path and next(path) ~= nil then
                        enrichDest(i, city, cx, cy, i == me)
                    end
                end
            end
        end
    end
end
return #destRows > 0 and "AVAILABLE" or "EMPTY", ""
end
local ok, status, reason = pcall(collectDestinations)
if not ok then
    emit("TDEST_STATUS", "UNKNOWN", "Native candidate facts could not be read; no destinations returned")
else
    emit("TDEST_STATUS", status, reason)
    for _, row in ipairs(destRows) do rows[#rows+1]=row end
end
print("TRADE_DESTINATIONS_JSON|"..encode({{schema_version=1,rows=rows}}))
print("{{SENTINEL}}")
""").replace("{SENTINEL}", SENTINEL)


def _parse_compact_yields(s: str) -> str:
    if not s:
        return ""
    _names = {
        "F": "Food",
        "P": "Prod",
        "G": "Gold",
        "S": "Sci",
        "C": "Cul",
        "A": "Faith",
    }
    totals: dict[str, float] = {}
    i = 0
    while i < len(s):
        letter = s[i]
        i += 1
        num = ""
        while i < len(s) and (s[i].isdigit() or s[i] == "."):
            num += s[i]
            i += 1
        if letter in _names and num:
            totals[letter] = totals.get(letter, 0) + float(num)
    parts = []
    for letter in "FPGSCA":
        if letter in totals:
            val = totals[letter]
            if val == int(val):
                parts.append(f"{_names[letter]}:{int(val)}")
            else:
                parts.append(f"{_names[letter]}:{val}")
    return " ".join(parts)


def _records(lines: list[str], prefix: str) -> list[list]:
    if any(line.startswith(prefix + "|") for line in lines):
        return decode_rows(lines, prefix)
    return [line.split("|") for line in lines]


def _flag(value) -> bool:
    return value is True or value == "1"


def _pressure(value) -> float:
    return float(value) if value not in ("", None) else 0.0


def _xy(value: str) -> tuple[int, int]:
    parts = value.split(",")
    return int(parts[0]), int(parts[1])


def _trade_facts(parts: list, start: int) -> dict:
    return {
        "is_domestic": _flag(parts[start]),
        "is_city_state": _flag(parts[start + 1]),
        "has_quest": _flag(parts[start + 2]),
        "pressure_out": _pressure(parts[start + 4]),
        "religion_out": parts[start + 5],
        "pressure_in": _pressure(parts[start + 6]),
        "religion_in": parts[start + 7],
        "origin_yields": _parse_compact_yields(parts[start + 8]),
        "dest_yields": _parse_compact_yields(parts[start + 9]),
    }


def _destination(parts: list) -> TradeDestination:
    if len(parts) < 5 or len(parts[3].split(",")) != 2:
        raise ValueError("Malformed destination row")
    x, y = _xy(parts[3])
    base = {"city_name": parts[1], "owner_name": parts[2], "x": x, "y": y}
    if len(parts) < 14:
        return TradeDestination(**base, is_domestic=_flag(parts[4]))
    return TradeDestination(
        **base, has_trading_post=_flag(parts[7]), **_trade_facts(parts, 4)
    )


def parse_trade_routes_response(lines: list[str]) -> TradeRouteStatus:
    capacity = active = ghost = 0
    traders: list[TraderInfo] = []
    for parts in _records(lines, "TRADE_ROUTES_JSON"):
        tag = parts[0]
        if tag == "TRADE_STATUS" and len(parts) >= 4:
            capacity, active, ghost = int(parts[1]), int(parts[2]), int(parts[3])
        elif tag == "ROUTE" and len(parts) >= 15:
            traders.append(TraderInfo(
                unit_id=int(parts[1]), x=0, y=0, has_moves=False, on_route=True,
                route_origin=parts[2], route_dest=parts[3], route_owner=parts[4],
                **_trade_facts(parts, 5),
            ))
        elif tag == "IDLE_TRADER" and len(parts) >= 3:
            x, y = _xy(parts[2])
            traders.append(TraderInfo(
                unit_id=int(parts[1]), x=x, y=y, has_moves=True, on_route=False
            ))
    return TradeRouteStatus(
        capacity=capacity, active_count=active, traders=traders, ghost_count=ghost
    )


def parse_trade_destinations_response(lines: list[str]) -> list[TradeDestination]:
    records = _records(lines, "TRADE_DESTINATIONS_JSON")
    receipts = [parts for parts in records if parts[0] == "TDEST_STATUS"]
    if len(receipts) > 1:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Conflicting native query receipts")
    status = None
    if receipts:
        parts = receipts[0]
        status = parts[1] if len(parts) > 1 else ""
        reason = ("|".join(str(value) for value in parts[2:]) if len(parts) > 2
                  else "Native candidate facts are unknown")
        if status == "UNAVAILABLE":
            raise ValueError("TRADE_DESTINATIONS_UNAVAILABLE|" + reason)
        if status not in {"AVAILABLE", "EMPTY"}:
            raise ValueError("TRADE_DESTINATIONS_UNKNOWN|" + reason)
    results: list[TradeDestination] = []
    try:
        results = [_destination(parts) for parts in records if parts[0] == "TDEST"]
    except (ValueError, IndexError, TypeError) as exc:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Malformed native destination row") from exc
    if status == "EMPTY" and results:
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Empty receipt contains destinations")
    if not results and status != "EMPTY":
        raise ValueError("TRADE_DESTINATIONS_UNKNOWN|Native candidate response is incomplete")
    return results
