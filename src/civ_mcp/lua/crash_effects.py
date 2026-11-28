"""Fixed readbacks for effects whose original native context is still alive."""

import json

from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE
from civ_mcp.lua.notifications import LUA_TURN_WORLD


# Optional evidence. Missing native event APIs must not change attack eligibility.
UNIT_ATTACK_WITNESS = _LUA_ACTION_SCOPE + r'''
local function trackedAttack(token, owner, actor, defender, x, y, operation, params)
 local prior=__civmcpUnitAttack
 if prior and prior.handler then pcall(function() Events.CombatVisEnd.Remove(prior.handler) end) end
 local r={token=token,owner=owner,civ=PlayerConfigurations[owner]:GetCivilizationTypeName(),
  seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),turn=Game.GetCurrentGameTurn(),
  actor=actor:GetID(),defender=defender:GetID(),targetOwner=defender:GetOwner(),x=x,y=y,
  preHP=defender:GetMaxDamage()-defender:GetDamage()}
 __civmcpUnitAttack=r
 local armed=pcall(function()
  local a,b=actor:GetComponentID(),defender:GetComponentID()
  assert(a.type==ComponentType.UNIT and a.player==owner and b.type==ComponentType.UNIT and b.player==r.targetOwner)
  local at,ap,ai,bt,bp,bi=a.type,a.player,a.id,b.type,b.player,b.id
  assert(scopeIndex(ai) and scopeIndex(bi))
  r.handler=function(data)
   if __civmcpUnitAttack~=r or r.entered~=true or not sameScope(r) or type(data)~="table" then return end
   local src,dst=data[CombatVisType.ATTACKER],data[CombatVisType.DEFENDER]
   if type(src)=="table" and src.componentType==at and src.playerID==ap and src.componentID==ai then
    if type(dst)=="table" and dst.componentType==bt and dst.playerID==bp and dst.componentID==bi then
     r.combat=true
    else r.invalid=true end
   end
  end
  Events.CombatVisEnd.Add(r.handler)
 end)
 r.armed=armed
 r.entered=true
 r.returned=UnitManager.RequestOperation(actor,operation,params)~=false
 return r.returned
end
'''


def move_receipt(unit: int, x: int, y: int, token: str) -> str:
    return _LUA_ACTION_SCOPE + f'''
local r=__civmcpMoveSegment
local ok,id=pcall(function()
 assert(r and r.token=={json.dumps(token)} and r.targetX=={x} and r.targetY=={y} and sameScope(r))
 assert(r.entered==true and r.returned==true and r.done==true and UI.IsGameCoreBusy()==false)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and u:GetOwner()==r.owner and u:GetID()==r.id and r.id%65536=={unit}%65536
  and ({unit}<65536 or r.id=={unit}))
 assert((r.fromX~={x} or r.fromY~={y}) and u:GetX()=={x} and u:GetY()=={y} and sameScope(r))
 return r.id
end)
if ok then
 r.closed=true
 pcall(function() Events.UnitOperationSegmentComplete.Remove(r.handler) end)
 for name,handler in pairs(r.moveHandlers or {{}}) do pcall(function() Events[name].Remove(handler) end) end
 print("DETACHED_MOVE|{token}|{unit}|{x}|{y}|"..id)
end
'''


def interrupted_move_receipt(unit: int, x: int, y: int, token: str) -> str:
    return _LUA_ACTION_SCOPE + f'''
local r=__civmcpMoveSegment
local ok,id,px,py=pcall(function()
 assert(r and r.token=={json.dumps(token)} and r.targetX=={x} and r.targetY=={y} and sameScope(r))
 assert(r.entered==true and r.returned==true and r.moveCapable==true and r.moveStage=="CLEARED"
  and not r.uncertain and not r.chainInvalid and UI.IsGameCoreBusy()==false)
 local u=UnitManager.GetUnit(r.owner,r.id%65536)
 assert(u and u:GetOwner()==r.owner and u:GetID()==r.id and r.id%65536=={unit}%65536
  and ({unit}<65536 or r.id=={unit}))
 local px,py=u:GetX(),u:GetY()
 assert(px==r.moveX and py==r.moveY and (px~=r.fromX or py~=r.fromY) and (px~={x} or py~={y}))
 assert(UnitManager.GetQueuedDestination(u)==nil and u:GetMovesRemaining()>0 and sameScope(r))
 return r.id,px,py
end)
if ok then
 r.closed=true
 pcall(function() Events.UnitOperationSegmentComplete.Remove(r.handler) end)
 for name,handler in pairs(r.moveHandlers or {{}}) do pcall(function() Events[name].Remove(handler) end) end
 print("DETACHED_INTERRUPTED|{token}|{unit}|{x}|{y}|"..id.."|"..px.."|"..py)
end
'''


def attack_receipt(kind: str, actor: int, x: int, y: int, token: str) -> str:
    city = kind == "city_attack"
    record = "__civmcpCityAttack" if city else "__civmcpUnitAttack"
    coordinates = f"r.targetX=={x} and r.targetY=={y}" if city else f"r.x=={x} and r.y=={y}"
    source = f'''
 local city=CityManager.GetCity(r.owner,{actor}%65536)
 assert(city and city:GetOwner()==r.owner and city:GetID()=={actor} and city:GetID()==r.cityId)
 local found=0
 for _,district in city:GetDistricts():Members() do
  if district:GetType()==GameInfo.Districts.DISTRICT_CITY_CENTER.Index
    and district:GetOwner()==r.districtOwner and district:GetID()==r.districtId then found=found+1 end
 end
 assert(found==1 and r.started==true and r.command==CityCommandTypes.RANGE_ATTACK)
''' if city else f'''
 local unit=UnitManager.GetUnit(r.owner,r.actor%65536)
 assert(unit and unit:GetOwner()==r.owner and unit:GetID()==r.actor and r.actor%65536=={actor}%65536
  and ({actor}<65536 or r.actor=={actor}) and r.armed==true and r.combat==true)
'''
    defender = "r.targetId" if city else "r.defender"
    close = ("r.closed=true;pcall(function() Events.CityCommandStarted.Remove(r.handler) end)" if city
             else "pcall(function() Events.CombatVisEnd.Remove(r.handler) end)")
    return _LUA_ACTION_SCOPE + f'''
local r={record}
local ok,damage=pcall(function()
 assert(r and r.token=={json.dumps(token)} and {coordinates} and sameScope(r))
 assert(r.entered==true and r.returned==true and UI.IsGameCoreBusy()==false)
 {source}
 assert(PlayersVisibility[r.owner]:IsVisible({x},{y})==true and r.targetOwner~=r.owner)
 local target=Players[r.targetOwner]:GetUnits():FindID({defender})
 assert(target and target:GetOwner()==r.targetOwner and target:GetID()=={defender}
  and target:GetX()=={x} and target:GetY()=={y})
 local after=target:GetMaxDamage()-target:GetDamage()
 assert(scopeIndex(after) and scopeIndex(r.preHP) and after<r.preHP and sameScope(r))
 return r.preHP-after
end)
if ok then
 {close}
 print("DETACHED_DAMAGE|{token}|{actor}|{x}|{y}|"..damage)
end
'''


def siege_receipt(unit: int, x: int, y: int, token: str) -> str:
    from civ_mcp.lua.siege import build_city_attack_observation

    return f'''
local r=__civmcpSiege
if not r or r.token~={json.dumps(token)} or r.x~={x} or r.y~={y} then return end
''' + build_city_attack_observation(unit, token)


def turn_receipt(token: str, world: tuple[str, int, int], before: int) -> str:
    key = "|".join(map(str, (*world, before)))
    return LUA_TURN_WORLD + f'''
local r=__civmcpAdvance
if r and r.token=={json.dumps(token)} and r.original=={json.dumps(key)} and r.entered==true
 and r.returned==true and r.armed==true and r.ended==true and r.began==true and not r.invalid
 and turnWorld()=={json.dumps("|".join(map(str, (*world, before + 1))))} then
 local player=Players[{world[2]}]
 if player:IsTurnActive()==true and player:IsTurnActiveComplete()==true
  and UI.IsProcessingMessages()==false and UI.HasSentTurnComplete()==false then
  print("DETACHED_TURN|{token}|{before}|{before+1}")
 end
end
'''
