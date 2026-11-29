import copy
import json

import pytest

from civ_api import lua as lq


def frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def path_row():
    return [
        "PATH", 1, 2, 1, ["(17,19)", "(18,18)"], "native", [1, 2],
        2, 1, True, False, True, 16384, "",
    ]


def test_json_path_preserves_native_arrays_and_movement_facts():
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", [path_row()]))
    assert result.turns == 1 and result.path_turns == [1, 2]
    assert result.waypoints == ["(17,19)", "(18,18)"]
    assert result.moves_remaining == 2 and result.movement_moves_remaining == 1
    assert result.moved_into_zoc is True and result.game_core_busy is False
    assert result.can_start_target is True and result.move_flags == 16384


def test_json_path_retains_unknown_optional_facts():
    row = ["PATH", None, 0, 0, [], "native", [], None, None, None, None, None, None, "unknown"]
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", [row]))
    assert result.turns is None and result.observation_reason == "unknown"
    for field in ("moves_remaining", "movement_moves_remaining", "moved_into_zoc",
                  "game_core_busy", "can_start_target", "move_flags"):
        assert getattr(result, field) is None


def test_inconsistent_json_path_retains_facts_without_certifying_turns():
    row = path_row()
    row[10] = True
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", [row]))
    assert result.turns is None
    assert result.moved_into_zoc is True and result.movement_moves_remaining == 1


@pytest.mark.parametrize("rows", [[], [path_row(), path_row()], [path_row()[:-1]]])
def test_missing_or_malformed_json_path_is_unknown(rows):
    result = lq.parse_pathing_estimate(frame("PATHING_JSON", rows))
    assert result.turns is None and result.total_tiles == 0


def threat_row():
    return ["THREAT", "UNIT|ARCHER", 8, 12, 80, 100, 25, 25, 2, 10, "Zan|zibar", True, 5]


def test_json_threat_preserves_text_identity_and_city_state_flag():
    threat, = lq.observe_threat_scan_response(frame("THREATS_JSON", [threat_row()])).require_complete()
    assert threat.unit_type == "UNIT|ARCHER" and threat.owner_name == "Zan|zibar"
    assert (threat.owner_id, threat.unit_id) == (10, 5)
    assert threat.is_city_state is True and threat.distance == 2


def test_json_threat_empty_and_partial_observation_remain_distinct():
    assert lq.observe_threat_scan_response(frame("THREATS_JSON", [])).require_complete() == []
    assert not lq.observe_threat_scan_response([]).complete
    bad = threat_row()
    bad[11] = "true"
    observation = lq.observe_threat_scan_response(frame("THREATS_JSON", [threat_row(), bad]))
    assert len(observation.value) == 1 and not observation.complete


def builder_rows(ready=None):
    return [
        ["TASK", "high", 1, 0, "IMPROVEMENT_MINE", "IRON", "strategic", "Kish|North", 65537, 2, "PREREQUISITE_TECH_LOCKED"],
        ["BUILDER", 65537, 1, 0, 0, 3, 2, ready],
        ["RESOURCE_VISIBILITY", False],
    ]


@pytest.mark.parametrize("ready", [True, False, None])
def test_json_builder_report_preserves_task_notes_identity_and_readiness(ready):
    report = lq.parse_builder_tasks(frame("BUILDERS_JSON", builder_rows(ready)))
    assert report.resource_visibility_known is False
    task, builder = report.tasks[0], report.builders[0]
    assert task.city_name == "Kish|North" and task.eligibility_note == "PREREQUISITE_TECH_LOCKED"
    assert (task.nearest_builder_id, task.distance) == (65537, 2)
    assert (builder.unit_id, builder.unit_index) == (65537, 1)
    assert builder.moves == 2 and builder.ready is ready


def test_json_builder_defaults_and_partial_rows_are_retained():
    rows = builder_rows()
    visibility_missing = lq.parse_builder_tasks(frame("BUILDERS_JSON", rows[:1]))
    assert visibility_missing.resource_visibility_known is None
    malformed = copy.deepcopy(rows)
    malformed[0] = malformed[0][:-1]
    partial = lq.parse_builder_tasks(frame("BUILDERS_JSON", malformed))
    assert partial.tasks == [] and len(partial.builders) == 1
    assert partial.resource_visibility_known is False
