import json

import pytest

from civ_api import GameState, lua as lq, narrate, observe_units_response, parse_units_response


def frame(rows):
    return ["UNITS_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]


def unit_row(ready=None):
    return [
        "UNIT", 131073, 1, 'War|rior "\n', "UNIT_WARRIOR", 20, 16, 2, 2,
        100, 100, 20, 0, 0, ["UNIT_ENEMY@19,16(6hp)"], False, True,
        "UNIT_MAN_AT_ARMS", 80, ["IMPROVEMENT_FARM"], "RELIGION_TEST", ready,
    ]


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
