import asyncio
import json

import pytest

from civ_api import SENTINEL, lua
from test_notification_details import NotificationConn


def _frame(*rows):
    payload = json.dumps({"schema_version": 1, "rows": list(rows)})
    return [f"NOTIF|{payload}", SENTINEL]


def test_native_query_emits_one_json_frame_with_complete_notification_fields():
    rows = asyncio.run(NotificationConn().execute_write(lua.build_notifications_query()))

    assert len(rows) == 2 and rows[0].startswith("NOTIF|{") and rows[1] == SENTINEL
    notification, = lua.observe_notifications_response(rows).require_complete()
    assert notification == lua.parse_notifications_response(rows)[0]
    assert notification.summary == "一名未相遇的城邦已被击败。"
    assert (notification.turn, notification.x, notification.y) == (60, -1, -1)


def test_json_rows_preserve_text_and_action_resolution_without_wire_splitting():
    message = 'Choose "|/\\\n'
    summary = 'Research "|\\\n'
    rows = _frame(
        ["NOTIF", "NOTIFICATION_CHOOSE_TECH", message, 12, 19, -1, summary],
        ["TOTAL", 4, 1],
    )

    notification, = lua.observe_notifications_response(rows).require_complete()
    assert (notification.message, notification.summary) == (message, summary)
    assert notification.is_action_required
    assert notification.resolution_hint == "technology status"
    assert (notification.turn, notification.x, notification.y) == (12, 19, -1)


def test_native_failure_marker_and_valid_neighbour_survive_json_envelope():
    conn = NotificationConn()
    conn.lua.execute('''
NotificationManager.GetList=function() return {294,295} end
NotificationManager.Find=function(_, id)
    if id==295 then error("native lookup failed") end
    return entry
end
''')
    rows = asyncio.run(conn.execute_write(lua.build_notifications_query()))

    observation = lua.observe_notifications_response(rows)
    assert len(observation.value) == 1 and not observation.complete
    assert observation.value == lua.parse_notifications_response(rows)
    assert any("native notification entry could not be read" in problem for problem in observation.problems)


@pytest.mark.parametrize("rows", [
    ["NOTIF|{}", "NOTIF|{}"],
    ["NOTIF|" + '{"schema_version":1,"rows":{}}'],
    ["NOTIF|" + '{"schema_version":1,"rows":[[]]}'],
    ["NOTIF|" + '{"schema_version":1,"rows":[],"extra":true}'],
])
def test_json_envelope_is_strict_and_unknown_on_malformed_frames(rows):
    with pytest.raises(ValueError):
        lua.parse_notifications_response(rows)
    observation = lua.observe_notifications_response(rows)
    assert observation.value == [] and not observation.complete


def test_bad_native_rows_and_counts_keep_valid_partial_values():
    valid = ["NOTIF", "NOTIFICATION_PLAYER_DEFEATED", "Defeated", 60, -1, -1, ""]
    observation = lua.observe_notifications_response(_frame(
        valid,
        ["NOTIF", "BROKEN", "missing fields"],
        ["TOTAL", 2, 2],
    ))

    assert len(observation.value) == 1 and not observation.complete
    assert any("truncated or unexpected notification fields" in problem for problem in observation.problems)
    assert any("mismatched counts" in problem for problem in observation.problems)
