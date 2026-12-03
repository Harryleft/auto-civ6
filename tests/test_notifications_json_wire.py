import asyncio

from civ_api import SENTINEL, lua
from test_notification_details import NotificationConn


def test_native_query_emits_one_json_frame_with_complete_notification_fields():
    rows = asyncio.run(NotificationConn().execute_write(lua.build_notifications_query()))

    assert len(rows) == 2 and rows[0].startswith("NOTIF|{") and rows[1] == SENTINEL
    notification, = lua.observe_notifications_response(rows).require_complete()
    assert notification == lua.parse_notifications_response(rows)[0]
    assert notification.summary == "一名未相遇的城邦已被击败。"
    assert (notification.turn, notification.x, notification.y) == (60, -1, -1)
