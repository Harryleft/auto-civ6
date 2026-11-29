LUA_GOVERNMENT_CONDITIONS = r'''
local function governmentBool(v) if type(v)=="function" then v=v() end;if type(v)=="boolean" then return v end end
local function governmentAnd(a,b)
 a=governmentBool(a);if a==false then return false end
 b=governmentBool(b);if b==false then return false end
 if a==true and b==true then return true end
end
local function governmentNot(v) v=governmentBool(v);if v~=nil then return not v end end
local function governmentTurnAllowed(a,s) return governmentAnd(a,s) end
local function governmentFreeChangeWindow(cur,cc)
 if type(cur)~="number" or cur~=math.floor(cur) then return nil end
 return cur==-1 or governmentBool(cc)
end
local function governmentNewChangeAllowed(can,made,win)
 return governmentAnd(can,function() return governmentAnd(governmentNot(made),win) end)
end
'''
