import asyncio
import json

from civ_api import lua as lq
from civ_api import narrate_overview
from civ_api import decode_rows
from test_civilization_identity import IdentityConn
from test_terminal_boundary_lua import TerminalConn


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


def test_json_overview_preserves_every_dto_value_and_narration():
    native = lq.parse_overview_response(frame("OVERVIEW_JSON", JSON_ROWS))
    expected = lq.GameOverview(
        turn=50, player_id=0, civ_name="Sumeria", leader_name="Gilgamesh",
        gold=136, gold_per_turn=4, science_yield=5.5, culture_yield=5.5, faith=13,
        current_research="Wheel", current_civic="None", num_cities=1, num_units=7,
        score=72, diplomatic_favor=10, favor_per_turn=2, total_population=27,
        gold_income=119, total_maintenance=47,
        civilization_type="CIVILIZATION_SUMERIA", leader_type="LEADER_GILGAMESH",
        score_categories=[
            lq.ScoreCategory("CATEGORY_CIVICS", "Civics", 3, 21),
            lq.ScoreCategory("CATEGORY_EMPIRE", "Empire", 1, 18),
        ],
        rankings=[lq.ScoreEntry(1, "Sweden", 70)], explored_land=200, total_land=1000,
        founded_religions=[lq.ReligionInfo(0, "Sumeria", "Enlil"),
                           lq.ReligionInfo(1, "Sweden", "Freya")],
        our_religion="Enlil", religions_founded=2, religions_max=3,
        era_name="Classical", era_score=15, era_dark_threshold=12,
        era_golden_threshold=24, current_age="Golden", max_turns=250,
        difficulty="Deity", unit_breakdown={"Warrior": 2, "Builder": 1},
        unit_maintenance=4, game_speed="GAMESPEED_STANDARD", game_speed_name="Standard",
        speed_cost_multiplier=100,
        enabled_victories={"VICTORY_TECHNOLOGY", "VICTORY_CONQUEST"},
    )
    assert native == expected
    assert narrate_overview(native) == narrate_overview(expected)


def test_json_overview_preserves_minimal_defaults_and_unknown_categories():
    native = lq.parse_overview_response(frame("OVERVIEW_JSON", [JSON_ROWS[0]]))
    expected = lq.GameOverview(
        turn=50, player_id=0, civ_name="Sumeria", leader_name="Gilgamesh",
        gold=136, gold_per_turn=4, science_yield=5.5, culture_yield=5.5, faith=13,
        current_research="Wheel", current_civic="None", num_cities=1, num_units=7,
        score=72, diplomatic_favor=10, favor_per_turn=2, total_population=27,
        gold_income=119, total_maintenance=47,
    )
    assert native == expected
    assert native.score_categories is None
    unknown = [JSON_ROWS[0], ["SCORECATEGORIES", None, 50, 0]]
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
