import asyncio
import json

from civ_api import lua as lq
from civ_api import narrate_overview
from civ_api import decode_rows
from test_civilization_identity import IdentityConn
from test_terminal_boundary_lua import TerminalConn


MAIN = "50|0|Sumeria|Gilgamesh|136|4|5.5|5.5|13|Wheel|None|1|7|72|10|2|27|119|47"
LEGACY_ROWS = [
    MAIN,
    "IDENTITY|0|CIVILIZATION_SUMERIA|LEADER_GILGAMESH",
    "SCORECATEGORY|CATEGORY_CIVICS|Civics|3|21",
    "SCORECATEGORY|CATEGORY_EMPIRE|Empire|1|18",
    "SCORECATEGORIES|2|50|0",
    "RANK|1|Sweden|70",
    "EXPLORE|200|1000",
    "REL|0|Sumeria|Enlil",
    "REL|1|Sweden|Freya",
    "RELSLOTS|2|3",
    "ERA|Classical|15|12|24|Golden",
    "MAXTURNS|250",
    "DIFFICULTY|Deity",
    "UNITBREAKDOWN|Warrior:2,Builder:1|4",
    "SPEED|GAMESPEED_STANDARD|Standard|100",
    "VENABLED|VICTORY_TECHNOLOGY,VICTORY_CONQUEST",
]
JSON_ROWS = [
    ["OVERVIEW", 50, 0, "Sumeria", "Gilgamesh", 136, 4, 5.5, 5.5, 13,
     "Wheel", "None", 1, 7, 72, 10, 2, 27, 119, 47],
    ["IDENTITY", 0, "CIVILIZATION_SUMERIA", "LEADER_GILGAMESH"],
    ["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 3, 21],
    ["SCORECATEGORY", "CATEGORY_EMPIRE", "Empire", 1, 18],
    ["SCORECATEGORIES", 2, 50, 0],
    ["RANK", 1, "Sweden", 70],
    ["EXPLORE", 200, 1000],
    ["REL", 0, "Sumeria", "Enlil"],
    ["REL", 1, "Sweden", "Freya"],
    ["RELSLOTS", 2, 3],
    ["ERA", "Classical", 15, 12, 24, "Golden"],
    ["MAXTURNS", 250],
    ["DIFFICULTY", "Deity"],
    ["UNITBREAKDOWN", ["Warrior:2", "Builder:1"], 4],
    ["SPEED", "GAMESPEED_STANDARD", "Standard", 100],
    ["VENABLED", ["VICTORY_TECHNOLOGY", "VICTORY_CONQUEST"]],
]


def frame(prefix, rows):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"{prefix}|{payload}", lq.SENTINEL]


def test_json_overview_matches_every_legacy_dto_value_and_narration():
    legacy = lq.parse_overview_response(LEGACY_ROWS)
    native = lq.parse_overview_response(frame("OVERVIEW_JSON", JSON_ROWS))
    assert native == legacy
    assert narrate_overview(native) == narrate_overview(legacy)


def test_json_overview_preserves_minimal_defaults_and_unknown_categories():
    legacy = lq.parse_overview_response([MAIN])
    native = lq.parse_overview_response(frame("OVERVIEW_JSON", [JSON_ROWS[0]]))
    assert native == legacy
    assert native.score_categories is None
    unknown = [JSON_ROWS[0], ["SCORECATEGORIES", "unknown", 50, 0]]
    assert lq.parse_overview_response(frame("OVERVIEW_JSON", unknown)).score_categories is None


def test_overview_builder_emits_one_strict_json_frame_under_lua51():
    lines = asyncio.run(IdentityConn().execute_write(lq.build_overview_query()))
    rows = decode_rows(lines, "OVERVIEW_JSON")
    assert len(lines) == 1 and lines[0].startswith("OVERVIEW_JSON|{")
    assert rows[0][:4] == ["OVERVIEW", 1, 0, "巴比伦"]
    overview = lq.parse_overview_response(lines)
    assert overview.civilization_type == "CIVILIZATION_BABYLON_STK"
    assert overview.leader_type == "LEADER_HAMMURABI"


def test_gameover_builder_emits_strict_active_and_terminal_frames_under_lua51():
    conn = TerminalConn()
    terminal = asyncio.run(conn.execute_write(lq.build_gameover_check()))
    assert terminal[0].startswith("GAME_OVER|{") and len(terminal) == 1
    status = lq.observe_gameover_response(terminal).require_complete()
    assert status.is_defeat and status.winner_name == "Sweden"
    assert status.victory_type == "VICTORY_TECHNOLOGY"

    conn.lua.execute("winner=nil")
    active = asyncio.run(conn.execute_write(lq.build_gameover_check()))
    assert decode_rows(active, "GAME_OVER") == [["GAME_ACTIVE"]]
    assert lq.observe_gameover_response(active).require_complete() is None


def test_gameover_parser_ignores_unrelated_metadata_but_observer_rejects_it():
    terminal = asyncio.run(TerminalConn().execute_write(lq.build_gameover_check()))
    with_metadata = [*terminal, "VP_DATA|2|336|420|36|33.5|12"]
    assert lq.parse_gameover_response(with_metadata) == lq.parse_gameover_response(terminal)
    assert not lq.observe_gameover_response(with_metadata).complete


def test_conflicting_or_malformed_gameover_json_remains_unknown():
    valid = ["GAME_OVER", "VICTORY", "Rome", "VICTORY_DOMINATION", "alive", "Trajan", 0]
    assert not lq.observe_gameover_response(frame("GAME_OVER", [valid, valid])).complete
    malformed = ["GAME_OVER|{\"schema_version\":1,\"rows\":[],\"rows\":[]}"]
    assert not lq.observe_gameover_response(malformed).complete
