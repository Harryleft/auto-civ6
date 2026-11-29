import asyncio
import json

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import LUA_JSON, decode_frame, decode_rows
from civ_api import (
    build_victory_progress_query,
    build_victory_proximity_query,
    observe_victory_progress_response,
    parse_victory_progress_response,
)
from test_victory_lua_execution import VictoryConn


def execute(source):
    lua = LuaRuntime()
    rows = []
    lua.globals().print = lambda row: rows.append(str(row))
    lua.execute(source)
    return rows


def envelope(rows):
    return ["VICTORY_JSON|" + json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))]


def test_lua_json_distinguishes_empty_collections_and_escapes_utf8_and_controls():
    rows = execute(LUA_JSON + r'''
print("TEST|"..encode({array=A(),object={},text="世界|"..string.char(34)..string.char(92)..string.char(10),null=NULL,number=1.25}))
''')
    value = decode_frame(rows, "TEST")
    assert value == {"array": [], "object": {}, "text": '世界|"\\\n',
                     "null": None, "number": 1.25}
    assert len(rows) == 1 and "\\n" in rows[0] and "世界" in rows[0]


def test_lua_row_sink_preserves_empty_rows_null_false_and_zero():
    rows = execute(LUA_JSON + r'''
local rows,emit=rowSink()
emit("ROW",nil,false,0,A())
print("TEST|"..encode({schema_version=1,rows=rows}))
''')
    assert decode_rows(rows, "TEST") == [["ROW", None, False, 0, []]]
    rows = execute(LUA_JSON + 'local rows,emit=rowSink(); print("TEST|"..encode({schema_version=1,rows=rows}))')
    assert decode_rows(rows, "TEST") == []


@pytest.mark.parametrize("payload", [
    '{"schema_version":1,"rows":[],"rows":[]}',
    '{"schema_version":1,"rows":[NaN]}',
    '{"schema_version":1,"rows":[Infinity]}',
    '{"schema_version":1,"rows":[-Infinity]}',
    '{"schema_version":1,"rows":[1e999]}',
    '{"schema_version":1,"rows":[' + '9' * 400 + ']}',
    '{"schema_version":1,"rows":[],}',
])
def test_python_decoder_rejects_duplicate_keys_nonfinite_numbers_and_malformed_json(payload):
    with pytest.raises(ValueError):
        decode_rows(["VICTORY_JSON|" + payload], "VICTORY_JSON")


@pytest.mark.parametrize("rows", [
    [], ["VICTORY_JSON|{}", "VICTORY_JSON|{}"], ["OTHER|{}"], ["VICTORY_JSON|null"],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":{}}'],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":[{}]}'],
    ["VICTORY_JSON|" + '{"schema_version":1,"rows":[],"extra":true}'],
])
def test_json_envelope_requires_one_versioned_array_of_tagged_arrays(rows):
    with pytest.raises(ValueError):
        decode_rows(rows, "VICTORY_JSON")


@pytest.mark.parametrize("builder", [build_victory_progress_query, build_victory_proximity_query])
def test_native_victory_builders_emit_one_strict_json_frame(builder):
    conn = VictoryConn()
    rows = asyncio.run(conn.execute_write(builder()))
    assert len(rows) == 1 and rows[0].startswith("VICTORY_JSON|")
    assert conn.rows[-1] == "---END---"
    facts = parse_victory_progress_response(rows)
    assert facts.complete and observe_victory_progress_response(rows).require_complete() == facts


def test_native_json_preserves_unknown_false_and_zero_without_legacy_defaults():
    rows = envelope([
        ["VICTORY_CONTEXT", 12, 0], ["VICTORY_ENABLED_KNOWN", True],
        ["VICTORY_CONTACTS_KNOWN", False],
        ["PLAYER", 0, "Rome", 0, None, 0, None, 0, 0, 0, 0, 0, None, False, 0, 0.0, 0.0, 0.0],
        ["VFACT", 0, "Rome", None, 0, None, 0, None, 0, 1, 0, 0, 1, 0],
        ["VICTORY_COMPLETE"],
    ])
    facts = observe_victory_progress_response(rows).require_complete()
    player = facts.players[0]
    assert player.science_vp is None and player.science_vp_needed == 0
    assert player.spaceports is None and player.culture_required == 1
    assert player.has_religion is False and facts.contacts_known is False
    assert facts.enabled_victories == set() and facts.diplomatic_vp_needed is None


def test_truncated_native_rows_cannot_use_legacy_trailing_defaults():
    player = ["PLAYER", 0, "Rome", 0, None, 0, None, 0, 0, 0, 0, 0, None, False]
    with pytest.raises(ValueError, match="truncated"):
        parse_victory_progress_response(envelope([player]))
    assert observe_victory_progress_response(envelope([player])).problems
    legacy = parse_victory_progress_response(["PLAYER|" + "|".join(
        "unknown" if value is None else str(value).lower() for value in player[1:])])
    assert legacy.players[0].num_cities == 0 and legacy.players[0].science_yield == 0


def test_direct_native_parser_rejects_unknown_required_booleans_and_duplicate_singletons():
    rows = [["VICTORY_CONTEXT", 12, 0], ["VICTORY_ENABLED_KNOWN", True],
            ["CAPITAL", "Rome", None], ["VICTORY_COMPLETE"]]
    with pytest.raises(ValueError, match="malformed"):
        parse_victory_progress_response(envelope(rows))
    rows = [rows[0], ["VICTORY_CONTACTS_KNOWN", False],
            ["VICTORY_CONTACTS_KNOWN", True], rows[3]]
    with pytest.raises(ValueError, match="duplicate singleton"):
        parse_victory_progress_response(envelope(rows))


def test_observer_keeps_valid_native_neighbours_when_one_row_is_malformed():
    rows = envelope([
        ["VICTORY_CONTEXT", 12, 0], ["VICTORY_ENABLED_KNOWN", True],
        ["CAPITAL", "Rome", None],
        ["VFACT", 0, "Rome", None, 0, None, 0, None, 0, 1, 0, 0, 1, 0],
        ["VICTORY_COMPLETE"],
    ])
    observation = observe_victory_progress_response(rows)
    assert observation.problems and observation.value.players[0].name == "Rome"
    assert observation.value.players[0].culture_required == 1
