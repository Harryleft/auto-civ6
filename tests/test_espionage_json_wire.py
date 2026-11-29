import asyncio
import json

from civ_api import GameState
from civ_api import lua as lq
from civ_api import narrate_spies
from civ_api import SENTINEL, decode_rows
from test_spy_escape import EscapeConn


def test_spy_json_preserves_text_and_available_operation_array():
    conn = EscapeConn()
    spy_name = 'Spy | "quoted" \\ path\n☾'
    city_name = 'City | "quoted" \\ path\n☾'
    conn.lua.execute(
        "blocked=false;GameInfo.UnitOperations[1]={OperationType='UNITOPERATION_SPY_STEAL_TECH_BOOST'};"
        f"spy.GetName=function() return {json.dumps(spy_name, ensure_ascii=False)} end;"
        f"city.GetName=function() return {json.dumps(city_name, ensure_ascii=False)} end"
    )
    lines = asyncio.run(conn.execute_write(lq.build_get_spies_query()))
    rows = decode_rows(lines, "SPY_JSON")
    row = next(item for item in rows if item[0] == "SPY")
    assert row[2] == spy_name and row[8] == city_name
    assert isinstance(row[10], list) and len(row[10]) == 11
    assert row[11:13] == ["STEAL_TECH_BOOST", "on_mission"]
    assert row[13] == []

    spy = lq.parse_spies_response(lines)[0]
    assert spy.name == spy_name and spy.city_name == city_name
    assert len(spy.available_ops) == 11
    assert spy.current_mission == "STEAL_TECH_BOOST" and spy.status == "on_mission"
    assert spy_name in narrate_spies([spy])


def test_escape_json_uses_typed_route_array():
    conn = EscapeConn()
    lines = asyncio.run(conn.execute_write(lq.build_get_spies_query()))
    row = next(item for item in decode_rows(lines, "SPY_JSON") if item[0] == "SPY")
    assert row[10] == []
    assert row[11:13] == ["none", "escaping"]
    assert set(row[13]) == {"DISTRICT_CITY_CENTER", "DISTRICT_HARBOR"}
    spy = asyncio.run(GameState(conn).get_spies())[0]
    assert spy.is_escaping and set(spy.escape_routes) == set(row[13])


def test_json_rows_keep_defaults_skip_malformed_and_allow_unknown_markers():
    envelope = {
        "schema_version": 1,
        "rows": [
            ["OFFMAP_SPY", "Traveller", 10, 11, 2, 49, "Target|City", 3],
            ["SPY", 65537, "Spy", 1, 2, 1, 0, 2.9, "none", -1, []],
            ["SPY", 65538, "Bad operations", 1, 2, 1, 0, 0, "none", -1, "GAIN_SOURCES"],
            ["OFFMAP_SPY", "Missing fields"],
        ],
    }
    lines = [
        "SPY_ESCAPE_QUERY_UNKNOWN",
        "SPY_JSON|" + json.dumps(envelope),
        "SPY_TRAVEL_QUERY_UNKNOWN",
        SENTINEL,
    ]
    travelling, spy = lq.parse_spies_response(lines)
    assert travelling.unit_id is travelling.unit_index is None
    assert travelling.xp is None and travelling.moves is None
    assert travelling.current_mission == "TRAVEL" and travelling.status == "in_transit"
    assert travelling.return_turn == 49 and travelling.city_name == "Target|City"
    assert spy.unit_index == 1 and spy.moves == 2
    assert spy.available_ops == [] and spy.current_mission == "none"
    assert spy.status == "idle" and not spy.is_escaping and spy.escape_routes == []


def test_legacy_short_roster_row_keeps_optional_defaults():
    spy = lq.parse_spies_response(["65537|Legacy|1|2|3|4|2.9|none|-1|"])[0]
    assert spy.unit_index == 1 and spy.moves == 2
    assert spy.available_ops == [] and spy.current_mission == "none"
    assert spy.status == "idle" and not spy.is_escaping
    assert spy.escape_routes == [] and spy.return_turn is None
