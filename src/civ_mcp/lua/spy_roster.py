SPY_ROSTER = '''
local function spyInteger(v,m)
 assert(type(v)=="number" and v<math.huge and v>-math.huge and v==math.floor(v) and v>=m,"SPY_ROSTER_NUMBER_UNAVAILABLE");return v
end
local function spyName(v) assert(type(v)=="string" and #v>0 and not v:find("[|\\r\\n]"),"SPY_NAME_UNAVAILABLE");return v end
local function spyIdentity(u) return {name=spyName(u:GetName()),level=spyInteger(u:GetExperience():GetLevel(),1),unitType=u:GetType()} end
local function mapSpyRoster(owner)
 local r={}
 for _,u in Players[owner]:GetUnits():Members() do
  local info=GameInfo.Units[u:GetType()];assert(info,"SPY_ROSTER_TYPE_UNAVAILABLE")
  if info.UnitType=="UNIT_SPY" then
   local id=spyInteger(u:GetID(),0);assert(u:GetOwner()==owner and r[id]==nil,"SPY_ROSTER_ID_UNAVAILABLE");r[id]=spyIdentity(u)
  end
 end
 return r
end
local function offMapSpyRoster(owner,observeRow,observeKeys)
 local d=Players[owner]:GetDiplomacy()
 assert(type(d.GetNumSpiesOffMap)=="function" and type(d.GetNthOffMapSpy)=="function","SPY_OFFMAP_API_UNAVAILABLE")
 local count,rows,complete=spyInteger(d:GetNumSpiesOffMap(),0),{},true
 for i=0,count-1 do
  if not pcall(function()
   local row=d:GetNthOffMapSpy(owner,i);assert(type(row)=="table","SPY_OFFMAP_ROW_UNAVAILABLE")
   local key=spyInteger(row.NameIndex,0);if observeRow then observeRow(key,row) end
   assert(rows[key]==nil,"SPY_OFFMAP_DUPLICATE_IDENTITY");rows[key]=row
  end) then complete=false end
 end
 if complete and observeKeys then observeKeys(rows) end
 assert(complete,"SPY_OFFMAP_ROSTER_UNKNOWN")
 local r={}
 for k,row in pairs(rows) do
  r[k]={name=spyName(row.Name),level=spyInteger(row.Level,1),x=spyInteger(row.XLocation,-9999),y=spyInteger(row.YLocation,-9999),finish=spyInteger(row.ReturnTurn,-1)}
 end
 return r,count
end
local function sameSpyIdentity(a,b) return a and b and a.name==b.name and a.level==b.level end
local function sameOffMapSpy(a,b) return sameSpyIdentity(a,b) and a.x==b.x and a.y==b.y and a.finish==b.finish end
'''
