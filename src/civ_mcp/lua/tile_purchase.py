"""Native tile purchase receipt: exact city, target plot, and gold consumption."""
import json
import math
import re

from civ_mcp.lua._helpers import SENTINEL, _LUA_ACTION_SCOPE
from civ_mcp.lua.tile_facts import LUA_TILE_PURCHASE_FACTS


_CONTEXT = _LUA_ACTION_SCOPE + LUA_TILE_PURCHASE_FACTS + '''
local function number(value)
 assert(type(value)=="number" and value==value and value~=math.huge and value~=-math.huge,"NUMBER_UNAVAILABLE")
 return value
end
local function cityFor(owner,id)
 local city=CityManager.GetCity(owner,id%65536)
 assert(city and city:GetOwner()==owner and city:GetID()==id,"CITY_ID_CHANGED")
 return city
end
'''


def build_purchase_tile(city_id: int, x: int, y: int, token: str) -> str:
    return _CONTEXT + f'''
local token={json.dumps(token)}
local ok,r,targetCity=pcall(function()
 local owner=Game.GetLocalPlayer()
 local scope={{owner=owner,civ=PlayerConfigurations[owner]:GetCivilizationTypeName(),
  seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),turn=Game.GetCurrentGameTurn()}}
 assert(__civmcpTilePurchase==nil or type(__civmcpTilePurchase)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local city=cityFor(owner,{city_id})
 local plot=Map.GetPlot({x},{y})
 assert(plot and plot:GetX()=={x} and plot:GetY()=={y} and plot:GetOwner()==-1,"PLOT_UNAVAILABLE_OR_OWNED")
 local targets=CityManager.GetCommandTargets(city,CityCommandTypes.PURCHASE,{{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1}})
 local indices=targets and targets[CityCommandResults.PLOTS]
 assert(type(indices)=="table","PURCHASABLE_PLOTS_UNAVAILABLE")
 local eligible=false
 for _,index in pairs(indices) do if index==plot:GetIndex() then eligible=true end end
 assert(eligible,"PLOT_NOT_PURCHASABLE")
 -- Native PlotInfo.OnClickPurchasePlot uses this exact command and parameter set.
 local params={{[CityCommandTypes.PARAM_PLOT_PURCHASE]=1,[CityCommandTypes.PARAM_X]={x},[CityCommandTypes.PARAM_Y]={y}}}
 assert(CityManager.CanStartCommand(city,CityCommandTypes.PURCHASE,params)==true,"CANNOT_PURCHASE")
 local cost,balance,allowed=tilePurchaseQuote(city,owner,plot)
 assert(cost~=nil and balance~=nil and cost>=0 and balance>=cost,"INSUFFICIENT_GOLD_OR_COST_UNAVAILABLE")
 assert(allowed==true,"CANNOT_PURCHASE")
 assert(type(CityManager.RequestCommand)=="function" and CityCommandTypes.PURCHASE~=nil
  and CityCommandTypes.PARAM_X~=nil and CityCommandTypes.PARAM_Y~=nil,"COMMAND_UNAVAILABLE")
 local record={{token=token,owner=owner,city={city_id},cityX=number(city:GetX()),cityY=number(city:GetY()),
  x={x},y={y},index=number(plot:GetIndex()),cost=cost,balance=balance,params=params,
  civ=scope.civ,seed=scope.seed,turn=scope.turn}}
 assert(sameScope(scope),"SCOPE_CHANGED")
 return record,city
end)
if not ok then
 print("ERR:TILE_PURCHASE_REFUSED|"..tostring(r));print("{SENTINEL}");return
end
if not (__civmcpTilePurchase and __civmcpTilePurchase.token==token) then
 __civmcpTilePurchase=r
 r.entered=true
 r.returned=CityManager.RequestCommand(targetCity,CityCommandTypes.PURCHASE,r.params)~=false
end
print("OK:TILE_PURCHASE_REQUESTED|city:{city_id}|({x},{y})")
print("{SENTINEL}")
'''


def build_tile_purchase_query(city_id: int, x: int, y: int, token: str) -> str:
    return _CONTEXT + f'''
local r=__civmcpTilePurchase
local reason="RECEIPT_MISSING_OR_MISMATCHED"
local ok,balance=pcall(function()
 assert(type(r)=="table" and r.token=={json.dumps(token)} and r.city=={city_id} and r.x=={x} and r.y=={y})
 reason="SCOPE_CHANGED";assert(sameScope(r))
 reason="REQUEST_NOT_RETURNED";assert(r.entered==true and r.returned==true)
 reason="CORE_BUSY_OR_UNKNOWN";assert(UI.IsGameCoreBusy()==false)
 reason="CITY_CHANGED"
 local city=cityFor(r.owner,r.city)
 assert(city:GetX()==r.cityX and city:GetY()==r.cityY)
 reason="PLOT_OWNERSHIP_UNCONFIRMED"
 local plot=Map.GetPlot(r.x,r.y)
 assert(plot and plot:GetIndex()==r.index and plot:GetOwner()==r.owner)
 local purchaseCity=Cities.GetPlotPurchaseCity(plot)
 assert(purchaseCity and purchaseCity:GetID()==r.city and purchaseCity:GetOwner()==r.owner
  and purchaseCity:GetX()==r.cityX and purchaseCity:GetY()==r.cityY)
 reason="GOLD_DELTA_UNCONFIRMED"
 local balance=number(Players[r.owner]:GetTreasury():GetGoldBalance())
 assert(balance==r.balance-r.cost)
 return balance
end)
if type(r)=="table" and r.token=={json.dumps(token)} and not sameScope(r) then
 ok=false;reason="SCOPE_CHANGED"
end
if ok then
 print("TILE_PURCHASE_CONFIRMED|"..r.token.."|"..r.city.."|"..r.x.."|"..r.y.."|cost:"..string.format("%.17g",r.cost).."|gold:"..string.format("%.17g",r.balance).."->"..string.format("%.17g",balance))
else print("TILE_PURCHASE_OBSERVED|{token}|"..reason) end
print("{SENTINEL}")
'''


# Lua emits finite decimal numbers with %.17g (including scientific notation).
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"


def parse_tile_purchase_confirmation(lines: list[str], token: str, city_id: int, x: int, y: int) -> str | None:
    rows = [line.split("|") for line in lines if line.startswith(("TILE_PURCHASE_CONFIRMED|", "TILE_PURCHASE_OBSERVED|"))]
    if len(rows) != 1 or len(rows[0]) != 7:
        return None
    row = rows[0]
    if row[:5] != ["TILE_PURCHASE_CONFIRMED", token, str(city_id), str(x), str(y)]:
        return None
    cost = re.fullmatch(rf"cost:({_NUMBER})", row[5])
    balance = re.fullmatch(rf"gold:({_NUMBER})->({_NUMBER})", row[6])
    if cost is None or balance is None:
        return None
    price = float(cost[1])
    before, after = map(float, balance.groups())
    if not all(map(math.isfinite, (price, before, after))) or price < 0 or before - price != after:
        return None
    return f"TILE_PURCHASED|({x},{y})|city:{city_id}|{row[5]}|{row[6]}"
