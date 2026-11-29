"""Domain readers own completeness; callers need not interpret wire markers."""
import copy

import pytest

from civ_api import observe_end_turn_blocking, observe_notifications_response
from civ_api import observe_gameover_response, parse_gameover_response
from civ_api import observe_threat_scan_response, observe_units_response, parse_units_response
from civ_api import observe_victory_progress_response
from test_units_aux_json_wire import frame, threat_row
from test_units_json_wire import unit_row


UNIT = unit_row()


def test_units_keep_available_values_without_certifying_a_dropped_row():
    truncated = unit_row()[:-1]
    rows = frame("UNITS_JSON", [UNIT, truncated])
    observation = observe_units_response(rows)
    assert observation.value == parse_units_response(frame("UNITS_JSON", [UNIT]))
    assert len(observation.value) == 1 and not observation.complete
    with pytest.raises(ValueError, match="Unit rows"):
        observation.require_complete()
    assert observe_units_response(frame("UNITS_JSON", [UNIT])).require_complete() == parse_units_response(frame("UNITS_JSON", [UNIT]))
    assert observe_units_response(frame("UNITS_JSON", [])).require_complete() == []
    assert not observe_units_response([]).complete


@pytest.mark.parametrize("reader,empty", [
    (observe_threat_scan_response, frame("THREATS_JSON", [])),
    (observe_notifications_response, frame("NOTIF", [["TOTAL", 0, 0]])),
    (observe_end_turn_blocking, ["NONE"]),
])
def test_observed_empty_is_distinct_from_absent_response(reader, empty):
    assert reader(empty).require_complete() == []
    missing = reader([])
    assert missing.value == [] and not missing.complete
    with pytest.raises(ValueError):
        missing.require_complete()


def test_threat_truncation_cannot_become_an_observed_empty_scan():
    malformed = frame("THREATS_JSON", [["THREAT", "unreadable"]])
    assert not observe_threat_scan_response(malformed).complete
    assert not observe_threat_scan_response(["THREATS_JSON|{"]).complete
    assert not observe_threat_scan_response(frame("THREATS_JSON", [["NO_THREATS"], ["unexpected"]])).complete
    assert not observe_threat_scan_response(frame("THREATS_JSON", []) + ["unexpected"]).complete


@pytest.mark.parametrize("rows", [
    ["THREAT|unreadable"], ["NO_THREATS"], ["NO_THREATS", "unexpected"],
])
def test_legacy_threat_rows_cannot_become_an_observed_empty_scan(rows):
    assert not observe_threat_scan_response(rows).complete


def test_active_game_and_missing_outcome_have_different_completeness():
    with pytest.raises(ValueError):
        parse_gameover_response([])
    active = frame("GAME_OVER", [["GAME_ACTIVE"]])
    assert observe_gameover_response(active).require_complete() is None
    assert not observe_gameover_response([]).complete
    terminal = ["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]
    assert not observe_gameover_response(frame("GAME_OVER", [["GAME_ACTIVE"], terminal])).complete
    rows = frame("GAME_OVER", [terminal])
    assert observe_gameover_response(rows).require_complete() == parse_gameover_response(rows)


def test_victory_reader_keeps_native_partial_facts_without_certifying_completion():
    partial = observe_victory_progress_response(frame("VICTORY_JSON", [["VICTORY_CONTEXT", 12, 0]]))
    assert partial.value.turn == 12 and not partial.complete
    with pytest.raises(ValueError, match="Victory response incomplete"):
        partial.require_complete()


@pytest.mark.parametrize('rows', [
    [["TOTAL", "broken"], ["NOTIF", "truncated"]],
    [["TOTAL", 1, 1]],
    [["TOTAL", 0, 0], ["TOTAL", 0, 0]],
    [["TOTAL", 0, 1]],
    [["TOTAL", 1, 0], ["NOTIF", "TYPE", "message", "bad", 0, 0, ""]],
    [["TOTAL", 1, 1], ["NOTIF", "truncated"]],
    [["TOTAL", 0, 0], ["unexpected"]],
])
def test_notification_counts_and_bad_rows_never_certify_an_empty_list(rows):
    assert not observe_notifications_response(frame("NOTIF", rows)).complete


def test_notification_total_includes_dismissed_entries_and_preserves_valid_neighbours():
    row = ["NOTIF", "NOTIFICATION_CHOOSE_TECH", "Choose a technology", 12, -1, -1, "Research"]
    complete = frame("NOTIF", [["TOTAL", 4, 1], row])
    assert len(observe_notifications_response(complete).require_complete()) == 1
    partial = observe_notifications_response(frame("NOTIF", [["TOTAL", 4, 2], row, ["NOTIF", "truncated"]]))
    assert len(partial.value) == 1 and not partial.complete


@pytest.mark.parametrize('rows', [
    ['NONE', 'BLOCKING|CHOOSE_TECH|Choose tech'],
    ['NONE', 'NONE'], ['BLOCKING|'], ['BLOCKING||unknown'],
    ['BLOCKING|CHOOSE_TECH|First', 'BLOCKING|CHOOSE_TECH|Again'],
])
def test_blocker_conflicts_or_truncation_do_not_clear_decisions(rows):
    observation = observe_end_turn_blocking(rows)
    assert not observation.complete
    with pytest.raises(ValueError, match='Blocker completeness'):
        observation.require_complete()


@pytest.mark.parametrize('rows', [
    [["GAME_OVER"]],
    [["GAME_OVER", "garbage", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "unknown", "Trajan", 0]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0, "bad"]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0], ["GAME_ACTIVE"]],
    [["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0], ["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]],
])
def test_terminal_witness_must_be_unique_and_complete(rows):
    observation = observe_gameover_response(frame("GAME_OVER", rows))
    assert not observation.complete and observation.value is None


def changed_row(row, index, value):
    changed = copy.deepcopy(row)
    changed[index] = value
    return changed


@pytest.mark.parametrize('row', [
    changed_row(UNIT, 7, 'nan'), changed_row(UNIT, 7, 'inf'),
    changed_row(UNIT, 15, 'maybe'), changed_row(UNIT, 18, 'unknown'),
])
def test_bad_unit_types_retain_other_entities_without_claiming_completion(row):
    observation = observe_units_response(frame("UNITS_JSON", [UNIT, row]))
    assert len(observation.value) == 1 and not observation.complete


@pytest.mark.parametrize('row', [
    changed_row(threat_row(), 6, 'unknown'),
    changed_row(threat_row(), 11, 'unknown'),
    changed_row(threat_row(), 12, 'bad:1'),
])
def test_bad_threat_fields_do_not_default_to_zero_or_false(row):
    assert not observe_threat_scan_response(frame("THREATS_JSON", [row])).complete


@pytest.mark.parametrize('bad', [
    ["PLAYER", "truncated"],
    ["DEMO", "science", 0, "nan", 0, 0, 0],
    ["VICTORY_CONTACTS_KNOWN", "unknown"],
    ["CAPITAL", "Rome", "unknown"],
    ["VFACT", 1, "Rival", "garbage", 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
])
def test_victory_completion_marker_cannot_hide_malformed_facts(bad):
    rows = [
        ["VICTORY_CONTEXT", 12, 0],
        ["VICTORY_ENABLED_KNOWN", True],
        ["VFACT", 0, "Rome", 0, 33.5, 0, 0, 0, 0, 1, 0, 0, 0, 0],
        ["VICTORY_COMPLETE"],
    ]
    assert observe_victory_progress_response(frame("VICTORY_JSON", rows)).complete
    assert not observe_victory_progress_response(frame("VICTORY_JSON", [*rows, bad])).complete


def test_complete_native_lua_victory_rows_keep_optional_unknown_facts():
    import asyncio
    from test_victory_lua_execution import VictoryConn
    from civ_api import build_victory_progress_query

    conn = VictoryConn()
    conn.lua.execute('Players[0]:GetStats().GetScienceVictoryPoints=function()return nil end')
    rows = asyncio.run(conn.execute_write(build_victory_progress_query()))
    observation = observe_victory_progress_response(rows)
    facts = observation.require_complete()
    assert facts.players[0].science_vp is None
    assert facts.players[0].science_vp_needed == 33.5


def test_complete_native_notification_rows_keep_summary_and_negative_location():
    import asyncio
    from test_notification_details import NotificationConn
    from civ_api import build_notifications_query
    from civ_api import SENTINEL

    rows = asyncio.run(NotificationConn().execute_write(build_notifications_query()))
    notification, = observe_notifications_response([row for row in rows if row != SENTINEL]).require_complete()
    assert notification.summary == '一名未相遇的城邦已被击败。'
    assert (notification.x, notification.y) == (-1, -1)


@pytest.mark.parametrize('failure', [
    'entry.GetMessage=function() error("native read failed") end',
    'NotificationManager.Find=function() error("native lookup failed") end',
    'NotificationManager.Find=function() return nil end',
    'entry.IsDismissed=function() error("dismissal unavailable") end',
    'entry.IsDismissed=function() return nil end',
])
def test_native_notification_entry_failure_cannot_certify_an_empty_list(failure):
    import asyncio
    from test_notification_details import NotificationConn
    from civ_api import build_notifications_query
    from civ_api import SENTINEL

    conn = NotificationConn()
    conn.lua.execute(failure)
    rows = asyncio.run(conn.execute_write(build_notifications_query()))
    observation = observe_notifications_response([row for row in rows if row != SENTINEL])
    assert observation.value == []
    assert not observation.complete


def test_dismissed_native_notification_is_still_a_known_empty_list():
    import asyncio
    from test_notification_details import NotificationConn
    from civ_api import build_notifications_query
    from civ_api import SENTINEL

    conn = NotificationConn()
    conn.lua.execute('entry.IsDismissed=function() return true end')
    rows = asyncio.run(conn.execute_write(build_notifications_query()))
    assert observe_notifications_response([row for row in rows if row != SENTINEL]).require_complete() == []


def test_native_notification_failure_keeps_valid_neighbours_and_partial_value():
    import asyncio
    from test_notification_details import NotificationConn
    from civ_api import build_notifications_query, parse_notifications_response
    from civ_api import SENTINEL

    conn = NotificationConn()
    conn.lua.execute('''
NotificationManager.GetList=function() return {294,295} end
NotificationManager.Find=function(_, id)
    if id==295 then error("native lookup failed") end
    return entry
end
''')
    rows = asyncio.run(conn.execute_write(build_notifications_query()))
    observation = observe_notifications_response([row for row in rows if row != SENTINEL])
    assert not observation.complete and len(observation.value) == 1
    assert observation.value == parse_notifications_response(rows)
    assert observation.value[0].message == '失败！'
