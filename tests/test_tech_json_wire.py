import json

import pytest

from civ_api import SENTINEL, lua


def _frame(*rows):
    payload = json.dumps({"schema_version": 1, "rows": list(rows)})
    return [f"TECH_JSON|{payload}", SENTINEL]


def test_json_rows_preserve_labels_nulls_and_locked_prerequisites():
    status = lua.parse_tech_civics_response(_frame(
        ["CURRENT", 'Research "|\\\n', 4, "Civic", None, None, "unknown"],
        ["TECH", 'Tech "|\\\n', "TECH_A", 40, 25, 7, True,
         'Boost "|\\\n', 'Granary, "Library"|\\\n', "TECH_ROOT", "ERA_ANCIENT"],
        ["CIVIC", "Civic", "CIVIC_A", None, None, None, False,
         'Inspiration "|\\\n', "CIVIC_ROOT", "ERA_ANCIENT", "unknown"],
        ["COMPLETED", 3, 2],
        ["LOCKED_CIVIC", "Locked civic", "CIVIC_B", ['Pre "|,\\\n'], "ERA_ANCIENT", True, "Boost"],
        ["LOCKED_TECH", "Locked tech", "TECH_B", ["Pre A", "Pre B"], "ERA_ANCIENT", False, ""],
    ))

    assert status.current_research == 'Research "|\\\n'
    assert status.current_civic_turns is None
    assert status.current_civic_progress_pct is None
    assert status.current_civic_turns_source == "unknown"
    tech = status.available_techs[0]
    assert (tech.name, tech.boost_desc, tech.unlocks) == (
        'Tech "|\\\n', 'Boost "|\\\n', 'Granary, "Library"|\\\n')
    assert (tech.boosted, tech.prereqs, tech.era) == (True, "TECH_ROOT", "ERA_ANCIENT")
    civic = status.available_civics[0]
    assert (civic.cost, civic.progress_pct, civic.turns) == (None, None, None)
    assert civic.turns_source == "unknown"
    assert (status.completed_tech_count, status.completed_civic_count) == (3, 2)
    assert status.locked_civics[0].missing_prereqs == ['Pre "|,\\\n']
    assert status.locked_techs[0].missing_prereqs == ["Pre A", "Pre B"]


def test_eligibility_error_remains_explicit_inside_json_envelope():
    with pytest.raises(ValueError, match="^ERR:ELIGIBILITY_UNKNOWN\\|CIVIC_A$"):
        lua.parse_tech_civics_response(_frame(["ERR:ELIGIBILITY_UNKNOWN", "CIVIC_A"]))


@pytest.mark.parametrize("payload", [
    "{}",
    '{"schema_version":1,"rows":{}}',
    '{"schema_version":1,"rows":[[]]}',
    '{"schema_version":1,"rows":[],"extra":true}',
])
def test_json_envelope_is_strict(payload):
    with pytest.raises(ValueError, match="Malformed TECH_JSON row envelope"):
        lua.parse_tech_civics_response([f"TECH_JSON|{payload}", SENTINEL])
