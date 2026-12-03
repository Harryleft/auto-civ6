"""Religious-layer movement through GameState with generated Lua executed."""
from civ_api import GameState
from test_move_target_lua import TargetMovementConn, run, short_confirmation


def religious_mover():
    conn = TargetMovementConn()
    conn.lua.execute('''
x,y,turn=35,24,139
unit.GetID=function() return 3145737 end
unit.GetOwner=function() return 0 end
GameInfo.Units[1]={UnitType="UNIT_APOSTLE",FormationClass="FORMATION_CLASS_CIVILIAN",
 TrackReligion=true,ReligiousStrength=110}
GameInfo.Units[2]={UnitType="UNIT_BUILDER",FormationClass="FORMATION_CLASS_CIVILIAN",
 TrackReligion=false,ReligiousStrength=0}
local builder={GetOwner=function() return 0 end,GetID=function() return 3211267 end,
 GetType=function() return 2 end,GetX=function() return 35 end,GetY=function() return 22 end}
builder_unit=builder
Map.GetUnitsAt=function() return {Units=function()
 local used=false
 return function() if not used then used=true;return builder end end
end} end
-- TunerMapPanel.lua explicitly identifies GameCore's religious layer as 3.
-- Reproduce actual #20 source/intermediate/destination path and #18 city builder.
local function plot(px,py)
 return {GetIndex=function() return px+60*py end,GetX=function() return px end,
 GetY=function() return py end,GetOwner=function() return 0 end,
 IsWater=function() return false end,IsMountain=function() return false end,
 IsImpassable=function() return false end}
end
Map.GetPlot=plot
Map.GetPlotByIndex=function(i) return plot(i%60,math.floor(i/60)) end
Units={GetUnitsInPlotLayerID=function(p,layer)
 assert(layer==3)
 if p:GetX()==x and p:GetY()==y then return {unit} end
 return {}
end}
PlayersVisibility[0].IsUnitVisible=function() return true end
can_target=true
UnitManager.GetMoveToPathEx=function(_,destination)
 assert(destination==1355)
 return {plots={1475,1415,1355},turns={1,1,1}}
end
''')
    return conn


def test_lost_religious_move_ack_confirms_original_without_replaying_or_rereading_new_layer():
    conn = religious_mover()
    original_write = conn.execute_write

    async def lost_ack(code):
        rows = await original_write(code)
        if "RequestOperation" in code:
            raise ConnectionError("lost religious move acknowledgement")
        return rows

    conn.execute_write = lost_ack
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in run(state.move_unit(3145737, 35, 22))
    assert state.pending_action_summary is not None
    conn.lua.execute("Units=nil; can_target=false")
    result = run(state.move_unit(3145737, 35, 22))
    assert "now_at:35,22" in result, result
    assert conn.lua.globals().submissions == 1
    assert state.pending_action_summary is None
