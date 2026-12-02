"""Unit tests for Lua response parsers using strict versioned JSON rows."""

import copy

import pytest

from civ_api import parse_overview_response
from civ_api import parse_units_response
from civ_api import parse_map_response
from civ_api import parse_end_turn_blocking
from test_units_aux_json_wire import frame
from test_units_json_wire import unit_row


# ---------------------------------------------------------------------------
# parse_overview_response
# ---------------------------------------------------------------------------


class TestParseOverview:
    MAIN_ROW = [
        "OVERVIEW", 42, 0, "CIVILIZATION_INDIA", "Gandhi", 500.0, 10.5,
        25.0, 18.0, 12.0, "TECH_POTTERY", "CIVIC_CODE_OF_LAWS", 3, 5,
        120, 10, 2, 15, 35.0, 24.5,
    ]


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


    def test_multiple_units(self):
        units = parse_units_response(frame("UNITS_JSON", [self.WARRIOR, self.BUILDER]))
        assert len(units) == 2

    def test_unrelated_row_tag_skipped(self):
        units = parse_units_response(frame("UNITS_JSON", [["too", "few", "fields"]]))
        assert len(units) == 0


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
