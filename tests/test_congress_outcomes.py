"""Native chosen labels, not Winner numbers, determine the displayed effect."""

import asyncio

import pytest

from civ_api import GameState
from civ_api import narrate_world_congress
from test_congress_eligibility import CongressConn


def outcome_conn():
    conn = CongressConn({}, stage="NONE", resolutions=[{
        "Type": 13, "Winner": 0, "ChosenLabel": "B", "ChosenThing": "Production",
    }])
    conn.lua.execute('''
in_session=false
GameInfo.Resolutions[13].Effect1Description="Military production costs more"
GameInfo.Resolutions[13].Effect2Description="Military production costs less"
''')
    return conn


@pytest.mark.parametrize("turns_left", [0, 15])
@pytest.mark.parametrize("winner", [0, 1, 42])
@pytest.mark.parametrize("label,effect", [
    ("A", "Military production costs more"),
    ("B", "Military production costs less"),
])
def test_native_label_alone_selects_effect_in_both_post_session_views(turns_left, winner, label, effect):
    conn = outcome_conn()
    conn.lua.globals().resolutions[1].Winner = winner
    conn.lua.globals().resolutions[1].ChosenLabel = label
    conn.lua.globals().turns_left = turns_left
    conn.lua.execute('''
local world=Game.GetWorldCongress()
world.GetMeetingStatus=function() return {TurnsLeft=turns_left} end
Game.GetWorldCongress=function() return world end
''')
    status = asyncio.run(GameState(conn).get_world_congress())
    assert status.resolutions[0].chosen_label == label
    assert status.resolutions[0].winner == winner
    assert f"Outcome {label} (Production): {effect}" in narrate_world_congress(status)
    assert conn.operations == conn.actions == conn.opens == []
