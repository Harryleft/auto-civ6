LUA_RESOURCE_FACTS = r'''
local function resourceWorkUnit(r)
 local c=r.ResourceClassType
 if c=='RESOURCECLASS_ARTIFACT' or r.ResourceType=='RESOURCE_ANTIQUITY_SITE' or r.ResourceType=='RESOURCE_SHIPWRECK' then return 'UNIT_ARCHAEOLOGIST' end
 if c=='RESOURCECLASS_BONUS' or c=='RESOURCECLASS_LUXURY' or c=='RESOURCECLASS_STRATEGIC' then return 'UNIT_BUILDER' end
end
local function resourcePlotFacts(me,plot,row)
 local function rd(fn) local ok,v=pcall(fn);if ok then return v end end
 local unk={}
 local function miss(f) unk[#unk+1]=f end
 local owner,vis=rd(function()return plot:GetOwner()end),rd(function()return PlayersVisibility[me]:IsVisible(plot:GetIndex())end)
 if type(vis)~='boolean' then vis=nil;miss('visible_now') end
 local res={visible_now=vis,work_unit=resourceWorkUnit(row),unknown_fields=unk}
 if owner==me or vis==true then
  if type(owner)=='number' and owner==owner and owner>=-1 and owner<=63 and owner==math.floor(owner) then res.owner_id=owner else miss('owner_id') end
  local idx=rd(function()return plot:GetImprovementType()end)
  if type(idx)=='number' and idx==idx and math.abs(idx)<math.huge and idx==math.floor(idx) then
   if idx<0 then res.improvement_type,res.pillaged='NONE',false
   else
    local info=rd(function()return GameInfo.Improvements[idx]end)
    res.improvement_type=info and info.ImprovementType or nil
    if type(res.improvement_type)~='string' or res.improvement_type=='' then res.improvement_type=nil;miss('improvement_type') end
    local p=rd(function()return plot:IsImprovementPillaged()end)
    if type(p)=='boolean' then res.pillaged=p else miss('pillaged') end
   end
  else miss('improvement_type');miss('pillaged') end
  res.details_status=#unk==0 and 'current' or 'unknown'
 else res.details_status=vis==false and 'withheld_fog' or 'unknown' end
 return res
end
local function printResourceFacts(scope,me,plot,row,obs)
 local f=obs or resourcePlotFacts(me,plot,row)
 local function w(v) return v==nil and '?' or tostring(v) end
 print('RESOURCE_DETAIL|'..scope..'|'..plot:GetX()..','..plot:GetY()..'|'..w(f.owner_id)..'|'..w(f.visible_now)..'|'..w(f.improvement_type)..'|'..w(f.pillaged)..'|'..w(f.work_unit))
end
'''
