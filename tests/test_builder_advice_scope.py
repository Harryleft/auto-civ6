"""Builder hints are complete observations, not action or priority guarantees."""
import asyncio

from civ_api import GameState
from civ_api import narrate_builder_tasks
from test_resource_hint_visibility import ResourceConn


def test_moves_do_not_prove_builder_ready_or_task_reachable():
    conn=ResourceConn()
    conn.lua.execute('''
GameInfo.Units[99]={UnitType='UNIT_BUILDER'}
local builder={GetType=function()return 99 end,GetBuildCharges=function()return 2 end,
 GetX=function()return 2 end,GetY=function()return 0 end,GetID=function()return 65537 end,
 GetMovesRemaining=function()return 2 end,IsReadyToMove=function()return false end}
Players[0].GetUnits=function()return {Members=function()return ipairs({builder})end}end
''')
    report=asyncio.run(GameState(conn).get_builder_tasks())
    assert report.builders[0].ready is False
    text=narrate_builder_tasks(report)
    assert 'idle builders' not in text and 'IDLE BUILDERS' not in text
    assert 'ready no' in text and 'hex distance' in text
    assert 'URGENT' not in text and 'HIGH:' not in text
