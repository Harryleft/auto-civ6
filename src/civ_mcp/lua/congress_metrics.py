from decimal import Decimal, InvalidOperation, localcontext
import re

from civ_mcp.lua.models import CongressReviewFact


CONGRESS_METRICS_LUA = r'''
local numericRules={
 WC_RES_DIPLOVICTORY={metric="diplomatic_victory_points",
  {"APPLY_INCREASED_DIPLO_VP_TO_PLAYER","ADD_DIPLOMATIC_VICTORY_POINTS"},
  {"APPLY_DECREASED_DIPLO_VP_TO_PLAYER","SUBTRACT_DIPLOMATIC_VICTORY_POINTS"}},
 WC_RES_TRADE_TREATY={metric="outgoing_trade_capacity",
  {"APPLY_TARGET_FREE_TRADE_ROUTE","TARGET_ADD_TRADE_ROUTE"}},
 WC_RES_WORLD_IDEOLOGY={metric="wildcard_slots",{"GOVT_ADD_WILDCARD_SLOT"},{"GOVT_LOSE_WILDCARD_SLOT"}},
 WC_RES_PATRONAGE={metric="great_person_points_per_turn",[2]={"NO_GREAT_PERSON_POINTS"}},
 WC_RES_MIGRATION_TREATY={metric="city_loyalty_per_turn",
  {"APPLY_LOYALTY_PENALTY_TO_PLAYER","WC_RES_CITY_LOYALTY_PENALTY"},
  {"APPLY_LOYALTY_BONUS_TO_PLAYER","WC_RES_CITY_LOYALTY_BONUS"}},
}
local function metricNumber(n)
 assert(type(n)=="number" and n==n and math.abs(n)<=2147483647)
 return n
end
local function congressMetricSample(ruleType,owner)
 if not numericRules[ruleType] then return nil end
 local ok,result=pcall(function()
  assert(Game.GetLocalPlayer()==owner and UI.IsGameCoreBusy()==false)
  local player=Players[owner]
  if ruleType=="WC_RES_DIPLOVICTORY" then
   return {player=metricNumber(player:GetStats():GetDiplomaticVictoryPoints())}
  elseif ruleType=="WC_RES_TRADE_TREATY" then
   return {player=metricNumber(player:GetTrade():GetOutgoingRouteCapacity())}
  elseif ruleType=="WC_RES_WORLD_IDEOLOGY" then
   local culture=player:GetCulture()
   local government=GameInfo.Governments[culture:GetCurrentGovernment()]
   local slots=metricNumber(culture:GetNumPolicySlots())
   assert(government and type(government.GovernmentType)=="string" and type(government.Name)=="string"
    and slots>=0 and slots<=128 and slots==math.floor(slots))
   local count=0
   for i=0,slots-1 do
    local slot=GameInfo.GovernmentSlots[culture:GetSlotType(i)]
    assert(slot and type(slot.GovernmentSlotType)=="string")
    if slot.GovernmentSlotType=="SLOT_WILDCARD" then count=count+1 end
   end
   return {player=count,government=government.GovernmentType,governmentName=government.Name}
  elseif ruleType=="WC_RES_PATRONAGE" then
   local classes,names={},{}
   for row in GameInfo.GreatPersonClasses() do
    local key,name=row.GreatPersonClassType,row.Name
    assert(type(key)=="string" and key:match("^GREAT_PERSON_CLASS_[A-Z0-9_]+$") and not classes[key])
    assert(type(name)=="string" and not names[name])
    names[name]=key
    classes[key]=metricNumber(player:GetGreatPeoplePoints():GetPointsPerTurn(row.Index))
   end
   return {classes=classes,names=names}
  else
   local cities={}
   for _, city in player:GetCities():Members() do
    local id,x,y=metricNumber(city:GetID()),metricNumber(city:GetX()),metricNumber(city:GetY())
    assert(city:GetOwner()==owner and not cities[id] and id>=0 and id==math.floor(id))
    cities[id]={x=x,y=y,value=metricNumber(city:GetCulturalIdentity():GetLoyaltyPerTurn())}
   end
   return {cities=cities}
  end
 end)
 if ok then return result end
end
local function congressMetricAmount(ruleType,option,definition)
 local ok,amount=pcall(function()
  local root,leaf=definition[1],definition[2]
  local found=false
  for row in GameInfo.ResolutionEffects() do
   if row.ResolutionType==ruleType and row.WhichEffect==option and row.ModifierId==root then
    assert(not found); found=true
   end
  end
  assert(found)
  if ruleType=="WC_RES_PATRONAGE" and option==2 then
   local row=GameInfo.Modifiers[root]
   assert(row and row.ModifierType=="MODIFIER_MAJOR_PLAYERS_ADJUST_NO_GREAT_PERSON_POINTS")
   return true
  end
  local linked,value=false,nil
  for row in GameInfo.ModifierArguments() do
   if leaf and row.ModifierId==root and row.Name=="ModifierId" then
    assert(not linked and row.Value==leaf); linked=true
   elseif row.ModifierId==(leaf or root) and row.Name=="Amount" then
    assert(value==nil); value=metricNumber(tonumber(row.Value))
   end
  end
  assert((not leaf or linked) and value~=nil and value==math.floor(value) and value~=0)
  return value
 end)
 if ok then return amount end
end
local function printCongressMetrics(q,stage,ballot,rule,owner,stable)
 local typeName=ballot.ruleType
 local spec=numericRules[typeName]
 if not spec or not spec[rule.option] then return end
 local before=ballot.metrics
 if typeName~="WC_RES_WORLD_IDEOLOGY" and typeName~="WC_RES_PATRONAGE" and rule.target~="P:"..owner then return end
 local after=congressMetricSample(typeName,owner)
 local amount=congressMetricAmount(typeName,rule.option,spec[rule.option])
 if not stable() then return end
 local function emit(object,a,b,expected)
  local function v(n) return n==nil and "?" or string.format("%.17g",n) end
  print("WC_NUMERIC|"..q.token.."|"..stage.."|"..ballot.key.."|"..spec.metric.."|"..object
    .."|"..v(a).."|"..v(b).."|"..v(expected))
 end
 if typeName=="WC_RES_WORLD_IDEOLOGY" then
  local selected=before and ("K:"..tostring(before.government)==rule.target
   or "K:"..tostring(before.governmentName)==rule.target)
  if not selected or not after or before.government~=after.government then
   emit("player",nil,nil,amount);return
  end
 end
 if typeName=="WC_RES_MIGRATION_TREATY" then
  if not before or not after then emit("cities",nil,nil,amount);return end
  for id,a in pairs(before.cities) do
   local b=after.cities[id]
   if b and a.x==b.x and a.y==b.y then emit("city:"..id,a.value,b.value,amount)
   else emit("city:"..id,a.value,nil,amount) end
  end
 elseif typeName=="WC_RES_PATRONAGE" then
  local target=rule.target:match("^K:(.+)$")
  local key=before and (before.names[target] or target)
  if not key or not before.classes[key] then return end
  local a,b=before.classes[key],after and after.classes[key]
  if after and after.names[target] and after.names[target]~=key then b=nil end
  emit("class:"..key,a,b,amount==true and a>0 and -a or nil)
 else
  emit("player",before and before.player,after and after.player,amount)
 end
end
'''


def parse_numeric_review(lines: list[str], tokens: set[str]) -> list[CongressReviewFact]:
    facts, seen = {}, set()
    for line in lines:
        fields = line.split("|")
        if len(fields) != 9 or fields[0] != "WC_NUMERIC" or fields[1] not in tokens:
            continue
        _, token, stage, key, metric, object_id, a, b, expected = fields
        if (stage not in {"STAGE1", "STAGE2"} or not re.fullmatch(r"-?[0-9]+", key)
                or metric not in {"diplomatic_victory_points", "outgoing_trade_capacity", "wildcard_slots",
                                  "city_loyalty_per_turn", "great_person_points_per_turn"}
                or not re.fullmatch(r"(player|cities|city:[0-9]+|class:GREAT_PERSON_CLASS_[A-Z0-9_]+)", object_id)
                or (metric == "city_loyalty_per_turn") != object_id.startswith("cit")
                or (metric == "great_person_points_per_turn") != object_id.startswith("class:")):
            continue
        slot = token, stage, key, metric, object_id
        if slot in seen:
            facts.pop(slot, None)
            continue
        seen.add(slot)
        try:
            if any(value != "?" and not re.fullmatch(r"-?\d{1,10}(?:\.\d{1,20})?(?:e[+-]\d{1,3})?", value)
                   for value in (a, b, expected)):
                continue
            before, after, wanted = [None if value == "?" else Decimal(value) for value in (a, b, expected)]
            if any(value is not None and abs(value) > 2147483647 for value in (before, after, wanted)):
                continue
            with localcontext() as context:
                context.prec = 1100
                difference = None if None in (before, after) else after - before
        except InvalidOperation:
            continue
        status = "UNKNOWN" if difference is None or wanted is None else "MATCH" if difference == wanted else "MISMATCH"
        facts[slot] = CongressReviewFact(stage, "numeric", key, status, {
            "metric": metric, "object": object_id, "before": a, "after": b,
            "expected_change": expected, "observed_change": None if difference is None else str(difference),
        })
    return list(facts.values())
