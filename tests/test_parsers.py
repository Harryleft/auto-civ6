"""Unit tests for Lua response parsers using strict versioned JSON rows."""

import copy

import pytest

from civ_api import parse_gameover_response, parse_overview_response
from civ_api import parse_combat_estimate, parse_threat_scan_response, parse_units_response
from civ_api import parse_cities_response
from civ_api import parse_map_response
from civ_api import parse_end_turn_blocking
from test_cities_json_wire import city_row
from test_units_aux_json_wire import frame
from test_units_json_wire import unit_row


# ---------------------------------------------------------------------------
# parse_gameover_response
# ---------------------------------------------------------------------------


class TestParseGameover:
    def test_game_active(self):
        assert parse_gameover_response(frame("GAME_OVER", [["GAME_ACTIVE"]])) is None

    def test_victory(self):
        lines = frame("GAME_OVER", [["GAME_OVER", "VICTORY", "Gandhi", "SCIENCE", "alive", "Gandhi", 0]])
        result = parse_gameover_response(lines)
        assert result is not None
        assert result.is_game_over is True
        assert result.is_defeat is False
        assert result.winner_name == "Gandhi"
        assert result.victory_type == "SCIENCE"
        assert result.player_alive is True
        assert result.winner_leader == "Gandhi"

    def test_defeat(self):
        lines = frame("GAME_OVER", [["GAME_OVER", "DEFEAT", "Gilgamesh", "DOMINATION", "dead", "Gilgamesh", 0]])
        result = parse_gameover_response(lines)
        assert result is not None
        assert result.is_defeat is True
        assert result.victory_type == "DOMINATION"
        assert result.player_alive is False

    def test_empty_lines_rejected(self):
        with pytest.raises(ValueError):
            parse_gameover_response([])

    def test_legacy_minimal_row_rejected(self):
        with pytest.raises(ValueError):
            parse_gameover_response(["GAME_OVER|VICTORY"])


# ---------------------------------------------------------------------------
# parse_overview_response
# ---------------------------------------------------------------------------


class TestParseOverview:
    MAIN_ROW = [
        "OVERVIEW", 42, 0, "CIVILIZATION_INDIA", "Gandhi", 500.0, 10.5,
        25.0, 18.0, 12.0, "TECH_POTTERY", "CIVIC_CODE_OF_LAWS", 3, 5,
        120, 10, 2, 15, 35.0, 24.5,
    ]

    def test_basic_fields(self):
        result = parse_overview_response(frame("OVERVIEW_JSON", [self.MAIN_ROW]))
        assert result.turn == 42
        assert result.player_id == 0
        assert result.civ_name == "CIVILIZATION_INDIA"
        assert result.leader_name == "Gandhi"
        assert result.gold == 500.0
        assert result.gold_per_turn == 10.5
        assert result.science_yield == 25.0
        assert result.culture_yield == 18.0
        assert result.faith == 12.0
        assert result.current_research == "TECH_POTTERY"
        assert result.current_civic == "CIVIC_CODE_OF_LAWS"
        assert result.num_cities == 3
        assert result.num_units == 5
        assert result.score == 120

    def test_rankings(self):
        lines = frame("OVERVIEW_JSON", [
            self.MAIN_ROW,
            ["RANK", 0, "India", 120],
            ["RANK", 1, "Sumeria", 95],
        ])
        result = parse_overview_response(lines)
        assert result.rankings is not None
        assert len(result.rankings) == 2
        assert result.rankings[0].civ_name == "India"
        assert result.rankings[1].score == 95

    def test_era_info(self):
        lines = frame("OVERVIEW_JSON", [self.MAIN_ROW, ["ERA", "Classical", 15, 12, 24]])
        result = parse_overview_response(lines)
        assert result.era_name == "Classical"
        assert result.era_score == 15
        assert result.era_dark_threshold == 12
        assert result.era_golden_threshold == 24

    def test_exploration(self):
        lines = frame("OVERVIEW_JSON", [self.MAIN_ROW, ["EXPLORE", 200, 1000]])
        result = parse_overview_response(lines)
        assert result.explored_land == 200
        assert result.total_land == 1000

    def test_empty_raises(self):
        with pytest.raises(ValueError, match="Expected one OVERVIEW_JSON JSON frame"):
            parse_overview_response([])

    def test_too_few_fields_raises(self):
        with pytest.raises(ValueError, match="expected 19"):
            parse_overview_response(frame("OVERVIEW_JSON", [["OVERVIEW", 1, 2]]))


# ---------------------------------------------------------------------------
# parse_units_response
# ---------------------------------------------------------------------------


class TestParseUnits:
    WARRIOR = unit_row()
    WARRIOR[1:14] = [0, 0, "Warrior", "UNIT_WARRIOR", 10, 24, 2.0, 2.0, 100, 100, 20, 0, 0]
    BUILDER = unit_row()
    BUILDER[1:14] = [1, 1, "Builder", "UNIT_BUILDER", 12, 22, 2.0, 2.0, 100, 100, 0, 0, 3]
    BUILDER[19] = ["IMPROVEMENT_FARM", "IMPROVEMENT_MINE"]

    def test_basic_warrior(self):
        units = parse_units_response(frame("UNITS_JSON", [self.WARRIOR]))
        assert len(units) == 1
        u = units[0]
        assert u.unit_id == 0
        assert u.name == "Warrior"
        assert u.unit_type == "UNIT_WARRIOR"
        assert u.x == 10
        assert u.y == 24
        assert u.moves_remaining == 2.0
        assert u.health == 100
        assert u.combat_strength == 20
        assert u.ranged_strength == 0
        assert u.build_charges == 0

    def test_builder_with_improvements(self):
        units = parse_units_response(frame("UNITS_JSON", [self.BUILDER]))
        u = units[0]
        assert u.build_charges == 3
        assert "IMPROVEMENT_FARM" in u.valid_improvements
        assert "IMPROVEMENT_MINE" in u.valid_improvements

    def test_multiple_units(self):
        units = parse_units_response(frame("UNITS_JSON", [self.WARRIOR, self.BUILDER]))
        assert len(units) == 2

    def test_unrelated_row_tag_skipped(self):
        units = parse_units_response(frame("UNITS_JSON", [["too", "few", "fields"]]))
        assert len(units) == 0

    def test_targets(self):
        row = unit_row()
        row[1:14] = [2, 2, "Archer", "UNIT_ARCHER", 5, 5, 2.0, 2.0, 100, 100, 25, 25, 0]
        row[14] = ["14,6", "15,7"]
        units = parse_units_response(frame("UNITS_JSON", [row]))
        assert units[0].targets == ["14,6", "15,7"]


# ---------------------------------------------------------------------------
# parse_combat_estimate
# ---------------------------------------------------------------------------


class TestParseCombat:
    def test_melee_combat(self):
        # Native side DAMAGE_TO values are authoritative, not a strength formula.
        line = "NATIVE_ESTIMATE|UNIT_WARRIOR|UNIT_WARRIOR|20|20|0|100|100|17|31"
        result = parse_combat_estimate([line], att_cs=20, def_cs=20)
        assert result is not None
        assert result.attacker_type == "UNIT_WARRIOR"
        assert result.defender_type == "UNIT_WARRIOR"
        assert result.attacker_cs == 20
        assert result.defender_cs == 20
        assert result.is_ranged is False
        assert result.est_damage_to_defender == 31
        assert result.est_damage_to_attacker == 17

    def test_ranged_no_counter(self):
        line = "NATIVE_ESTIMATE|UNIT_ARCHER|UNIT_WARRIOR|25|20|1|100|100|0|33"
        result = parse_combat_estimate([line], att_cs=25, def_cs=20)
        assert result is not None
        assert result.is_ranged is True
        assert result.est_damage_to_attacker == 0  # ranged = no counter
        assert result.est_damage_to_defender == 33

    def test_no_estimate_line(self):
        assert parse_combat_estimate(["some other line"], att_cs=20, def_cs=20) is None


# ---------------------------------------------------------------------------
# parse_threat_scan_response
# ---------------------------------------------------------------------------


class TestParseThreatScan:
    def test_standard_threat(self):
        row = ["THREAT", "UNIT_WARRIOR", 15, 30, 100, 100, 20, 0, 3, 63, "Barbarian", False, 42]
        threats = parse_threat_scan_response(frame("THREATS_JSON", [row]))
        assert len(threats) == 1
        t = threats[0]
        assert t.owner_id == 63
        assert t.owner_name == "Barbarian"
        assert t.unit_type == "UNIT_WARRIOR"
        assert t.x == 15
        assert t.y == 30
        assert t.hp == 100
        assert t.combat_strength == 20
        assert t.distance == 3
        assert t.unit_id == 42

    def test_city_state_threat(self):
        row = ["THREAT", "UNIT_ARCHER", 8, 12, 80, 100, 25, 25, 2, 10, "Zanzibar", True, 5]
        threats = parse_threat_scan_response(frame("THREATS_JSON", [row]))
        assert threats[0].is_city_state is True

    def test_non_threat_rows_skipped(self):
        threats = parse_threat_scan_response(frame("THREATS_JSON", [["SOME_OTHER_LINE"], ["ALSO_NOT_THREAT"]]))
        assert len(threats) == 0

    def test_legacy_format_rejected(self):
        line = "THREAT|UNIT_WARRIOR|15,30|100/100|CS:20|RS:0|dist:3"
        with pytest.raises(ValueError):
            parse_threat_scan_response([line])


# ---------------------------------------------------------------------------
# parse_cities_response
# ---------------------------------------------------------------------------


class TestParseCities:
    CITY_ROW = city_row(0, "Delhi")
    CITY_ROW[3:34] = [
        10, 24, 4, 8.0, 5.0, 3.0, 2.0, 1.5, 0.0, 6.0, 3, 12,
        "BUILDING_GRANARY", 5, 15, 200, 200, 0, 0, [], [],
        ["DISTRICT_CITY_CENTER", "DISTRICT_CAMPUS"],
        100.0, 100.0, 5.0, 0, 3.5, 20.0, 36, [], "Warrior",
    ]

    def test_basic_city(self):
        cities, distances = parse_cities_response(frame("CITY_JSON", [self.CITY_ROW]))
        assert len(cities) == 1
        c = cities[0]
        assert c.city_id == 0
        assert c.name == "Delhi"
        assert c.x == 10
        assert c.y == 24
        assert c.population == 4
        assert c.food == 8.0
        assert c.production == 5.0
        assert c.currently_building == "BUILDING_GRANARY"
        assert c.production_turns_left == 5

    def test_districts_parsed(self):
        cities, _ = parse_cities_response(frame("CITY_JSON", [self.CITY_ROW]))
        assert "DISTRICT_CITY_CENTER" in cities[0].districts
        assert "DISTRICT_CAMPUS" in cities[0].districts

    def test_distances(self):
        lines = frame("CITY_JSON", [self.CITY_ROW, ["DIST", "Delhi", "Agra", 8]])
        cities, distances = parse_cities_response(lines)
        assert len(cities) == 1
        assert len(distances) == 1
        assert "8 tiles" in distances[0]

    def test_short_row_skipped(self):
        cities, _ = parse_cities_response(frame("CITY_JSON", [["too", "short"]]))
        assert len(cities) == 0


# ---------------------------------------------------------------------------
# parse_map_response
# ---------------------------------------------------------------------------


class TestParseMap:
    PLAINS_ROW = [
        "TILE", 10, 24, "TERRAIN_PLAINS", None, None, False, True, False,
        None, -1, "visible", True, [2, 1, 0, 0, 0, 0], None, None, None,
        False, None, None, -1, 1,
    ]
    HILLS_WITH_MINE = [
        "TILE", 12, 22, "TERRAIN_PLAINS", None, "RESOURCE_IRON", True, False,
        False, "IMPROVEMENT_MINE", 0, "visible", False, [1, 3, 0, 0, 0, 0],
        None, None, "RESOURCECLASS_STRATEGIC", False, None, "India", -1, 2,
    ]

    def test_basic_tile(self):
        tiles = parse_map_response(frame("MAP_JSON", [self.PLAINS_ROW]))
        assert len(tiles) == 1
        t = tiles[0]
        assert t.x == 10
        assert t.y == 24
        assert t.terrain == "TERRAIN_PLAINS"
        assert t.feature is None
        assert t.resource is None
        assert t.is_hills is False
        assert t.is_river is True
        assert t.owner_id == -1
        assert t.visibility == "visible"
        assert t.is_fresh_water is True

    def test_resource_with_class(self):
        tiles = parse_map_response(frame("MAP_JSON", [self.HILLS_WITH_MINE]))
        t = tiles[0]
        assert t.resource == "RESOURCE_IRON"
        assert t.resource_class == "strategic"
        assert t.is_hills is True
        assert t.improvement == "IMPROVEMENT_MINE"
        assert t.owner_name == "India"
        assert t.movement_cost == 2

    def test_pillaged_improvement(self):
        row = copy.deepcopy(self.PLAINS_ROW)
        row[1:3] = [5, 5]
        row[3] = "TERRAIN_GRASSLAND"
        row[7] = False
        row[9] = "IMPROVEMENT_FARM"
        row[10] = 0
        row[12] = False
        row[13] = [0, 0, 0, 0, 0, 0]
        row[17] = True
        tiles = parse_map_response(frame("MAP_JSON", [row]))
        assert tiles[0].improvement == "IMPROVEMENT_FARM"
        assert tiles[0].is_pillaged is True

    def test_yields_parsing(self):
        tiles = parse_map_response(frame("MAP_JSON", [self.PLAINS_ROW]))
        assert tiles[0].yields == (2, 1, 0, 0, 0, 0)

    def test_fractional_and_negative_yields_are_not_truncated(self):
        row = copy.deepcopy(self.PLAINS_ROW)
        row[13] = [4.75, 2.5, -0.75, 0.125, -0.5, 0]
        tiles = parse_map_response(frame("MAP_JSON", [row]))
        assert tiles[0].yields == (4.75, 2.5, -0.75, 0.125, -0.5, 0)

    def test_visible_zero_and_fog_unknown_yields_remain_distinct(self):
        visible = copy.deepcopy(self.PLAINS_ROW)
        visible[13] = [0, 0, 0, 0, 0, 0]
        fog = copy.deepcopy(visible)
        fog[11] = "revealed"
        fog[13] = None
        visible_tile, fog_tile = parse_map_response(frame("MAP_JSON", [visible, fog]))
        assert visible_tile.yields == (0, 0, 0, 0, 0, 0)
        assert fog_tile.yields is None
        assert fog_tile.visibility == "revealed" and fog_tile.owner_id == -1

    def test_missing_yields_are_not_native_zero(self):
        row = copy.deepcopy(self.PLAINS_ROW)
        row[13] = None
        assert parse_map_response(frame("MAP_JSON", [row]))[0].yields is None

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf", "?"])
    def test_invalid_yield_does_not_become_zero(self, value):
        row = copy.deepcopy(self.PLAINS_ROW)
        row[13] = [value, 1, 0, 0, 0, 0]
        with pytest.raises((ValueError, OverflowError)):
            parse_map_response(frame("MAP_JSON", [row]))

    def test_short_row_skipped(self):
        tiles = parse_map_response(frame("MAP_JSON", [["too", "few", "fields"]]))
        assert len(tiles) == 0


# ---------------------------------------------------------------------------
# parse_end_turn_blocking
# ---------------------------------------------------------------------------


class TestParseEndTurnBlocking:
    def test_none(self):
        assert parse_end_turn_blocking(["NONE"]) == []

    def test_single_blocker(self):
        blockers = parse_end_turn_blocking(
            ["BLOCKING|UNIT_NEEDS_ORDERS|Warrior at 10,24"]
        )
        assert len(blockers) == 1
        assert blockers[0] == ("UNIT_NEEDS_ORDERS", "Warrior at 10,24")

    def test_multiple_blockers(self):
        lines = [
            "BLOCKING|UNIT_NEEDS_ORDERS|Warrior at 10,24",
            "BLOCKING|CHOOSE_PRODUCTION|Delhi needs production",
        ]
        blockers = parse_end_turn_blocking(lines)
        assert len(blockers) == 2

    def test_empty_lines(self):
        assert parse_end_turn_blocking([]) == []
