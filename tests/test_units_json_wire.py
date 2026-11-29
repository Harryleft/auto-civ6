import asyncio
import copy
import json

import pytest

from civ_api import GameState, lua as lq, narrate, observe_units_response, parse_units_response
from test_unit_upgrade_hint import UpgradeHintConn


def frame(rows):
    return ["UNITS_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]


def unit_row(ready=None):
    return [
        "UNIT", 131073, 1, 'War|rior "\n', "UNIT_WARRIOR", 20, 16, 2, 2,
        100, 100, 20, 0, 0, ["UNIT_ENEMY@19,16(6hp)"], False, True,
        "UNIT_MAN_AT_ARMS", 80, ["IMPROVEMENT_FARM"], "RELIGION_TEST", ready,
    ]


def test_lua_json_roster_preserves_escaping_identity_upgrade_and_readiness():
    conn = UpgradeHintConn()
    conn.lua.globals().unit_name = 'War|rior "\n'
    conn.lua.execute('''
unit.GetName=function() return unit_name end
unit.IsReadyToMove=function() return false end
''')
    rows = asyncio.run(conn.execute_write(lq.build_units_query()))
    assert len(rows) == 1 and rows[0].startswith("UNITS_JSON|")
    unit, = observe_units_response(rows).require_complete()
    assert (unit.unit_id, unit.unit_index) == (131073, 1)
    assert unit.name == 'War|rior "\n'
    assert unit.ready_to_move is False
    assert (unit.upgrade_target, unit.upgrade_cost) == ("UNIT_MAN_AT_ARMS", 80)
    assert "CAN UPGRADE to UNIT_MAN_AT_ARMS (80g)" in narrate.narrate_units([unit])


@pytest.mark.parametrize("ready", [True, False, None])
def test_json_roster_preserves_ready_to_move_tri_state(ready):
    unit, = parse_units_response(frame([unit_row(ready)]))
    assert unit.ready_to_move is ready


def test_json_roster_keeps_targets_and_improvements_as_typed_lists():
    row = unit_row()
    row[14] = ["first;target", "second|target"]
    row[19] = ["IMPROVEMENT_FARM", "IMPROVEMENT_SPECIAL;|"]
    unit, = observe_units_response(frame([row])).require_complete()
    assert unit.targets == ["first;target", "second|target"]
    assert unit.valid_improvements == ["IMPROVEMENT_FARM", "IMPROVEMENT_SPECIAL;|"]


def test_malformed_json_unit_retains_valid_neighbours_without_certifying_completion():
    good = unit_row(True)
    bad = copy.deepcopy(good)
    bad[21] = "?"
    observation = observe_units_response(frame([good, bad]))
    assert len(observation.value) == 1 and not observation.complete
    with pytest.raises(ValueError, match="Unit rows"):
        observation.require_complete()


@pytest.mark.parametrize("rows", [
    [],
    ["UNITS_JSON|{"],
    ["65536|0|Warrior|UNIT_WARRIOR|1,2|2/2|100/100"],
    frame([unit_row()]) + ["unexpected"],
    frame([unit_row()[:-1]]),
])
def test_missing_or_malformed_json_frame_is_not_an_observed_empty_roster(rows):
    observation = observe_units_response(rows)
    assert observation.value == [] and not observation.complete


def test_json_empty_roster_is_complete():
    assert observe_units_response(frame([])).require_complete() == []


def test_game_state_consumes_json_roster_without_changing_public_unit_fields():
    conn = UpgradeHintConn()
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.unit_type == "UNIT_WARRIOR"
    assert unit.can_upgrade is True and unit.needs_promotion is False
    assert unit.ready_to_move is None
    assert unit.targets == [] and unit.valid_improvements == []
