import asyncio
import copy
import json

import pytest

from civ_api import cities
from civ_api import GameState, SENTINEL
from civ_api import CityInfo, decode_rows
from test_city_religion_majority import MajorityConn


def frame(rows):
    return ["CITY_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]


def city_row(city_id=65536, name="Kish"):
    return [
        "CITY", city_id, name, 10, 20, 4, 5.5, 6.5, 7.5, 8.5, 9.5, 10.5,
        11.5, 12, 13, "BUILDING_GRANARY", 14, 15, 16, 17, 18, 19,
        ["UNIT_ARCHER@1,2(20hp)"], ["DISTRICT_CAMPUS"], ["DISTRICT_CAMPUS@1,2"],
        20.5, 21.5, 22.5, 23, 24.5, 25.5, 26, ["BUILDING_GRANARY"], "UNIT_WARRIOR",
    ]


def test_complete_json_roster_preserves_all_fields_extensions_and_distances():
    rows = [
        city_row(),
        ["CITYATTACKS", 65536, False],
        ["CITYRESOURCES", 65536, False],
        ["CITYSITES", 65536, ["ANTIQUITY_SITE@3,4"]],
        ["CITYTILES", 65536, ["IRON@3,4"], ["MINE@5,6"]],
        ["CITYBLDG", 65536, ["PALACE", "GRANARY"]],
        ["CITYFACTS", 65536, 0, "CIVILIZATION_SUMERIA", 42, ["DISTRICT_CAMPUS@1,2"]],
        ["CITYRELIGION", 65536, 0, 0, "CIVILIZATION_SUMERIA", 42, 11, "Tao|ism\n"],
        ["DIST", "Kish", "Eridu", 7],
        ["CITY_COUNT", 1],
    ]
    observed = cities.observe_cities_response(frame(rows), require_count=True)
    values, distances = observed.require_complete()
    assert values == [CityInfo(
        city_id=65536, name="Kish", x=10, y=20, population=4,
        food=5.5, production=6.5, gold=7.5, science=8.5, culture=9.5, faith=10.5,
        housing=11.5, amenities=12, turns_to_grow=13,
        currently_building="BUILDING_GRANARY", production_turns_left=14,
        defense_strength=15, garrison_hp=16, garrison_max_hp=17, wall_hp=18, wall_max_hp=19,
        attack_targets=["UNIT_ARCHER@1,2(20hp)"], attack_targets_known=False,
        pillaged_districts=["DISTRICT_CAMPUS"], districts=["DISTRICT_CAMPUS@1,2"],
        loyalty=20.5, loyalty_max=21.5, loyalty_per_turn=22.5, turns_to_loyalty_flip=23,
        food_surplus=24.5, food_stored=25.5, growth_threshold=26,
        pillaged_buildings=["BUILDING_GRANARY"], garrison_unit="UNIT_WARRIOR",
        unimproved_resources=["IRON@3,4"], pillaged_improvements=["MINE@5,6"],
        buildings=["PALACE", "GRANARY"], owner_id=0, game_identity=("sumeria", 42),
        completed_districts=["DISTRICT_CAMPUS@1,2"], resource_visibility_known=False,
        archaeology_sites=["ANTIQUITY_SITE@3,4"], religion_majority_id=11,
        religion_majority_name="Tao|ism\n", religion_majority_source="InGame",
    )]
    assert distances == ["Kish <-> Eridu: 7 tiles"]


def test_native_lua_emits_one_versioned_frame_with_typed_rows():
    conn = MajorityConn()
    values, _ = asyncio.run(GameState(conn).get_cities())
    assert len(conn.rows) == 2 and conn.rows[0].startswith("CITY_JSON|") and conn.rows[1] == SENTINEL
    rows = decode_rows(conn.rows, "CITY_JSON")
    city_rows = [row for row in rows if row[0] == "CITY"]
    assert len(city_rows) == len(values) == 3
    assert all(type(row[22]) is list and type(row[24]) is list for row in city_rows)
    assert all(type(row[2]) is bool for row in rows if row[0] == "CITYATTACKS")
    assert rows[-1] == ["CITY_COUNT", 3]


@pytest.mark.parametrize("damage", ["truncate", "invalid", "duplicate"])
def test_bad_json_city_retains_valid_neighbour_without_certifying_count(damage):
    first, second = city_row(), city_row(65537, "Eridu")
    if damage == "truncate":
        second = second[:-1]
    elif damage == "invalid":
        second[6] = "not-a-number"
    else:
        second[1] = first[1]
    observed = cities.observe_cities_response(
        frame([first, second, ["CITY_COUNT", 2]]), require_count=True,
    )
    assert [city.city_id for city in observed.value[0]] == [65536]
    assert observed.value == cities.parse_cities_response(
        frame([first, second, ["CITY_COUNT", 2]])
    )
    assert not observed.complete
    with pytest.raises(ValueError, match="City"):
        observed.require_complete()


@pytest.mark.parametrize("lines", [
    [],
    ["CITY_JSON|{broken"],
    ["CITY_JSON|" + json.dumps({"schema_version": 2, "rows": []})],
    ["CITY_JSON|" + json.dumps({"schema_version": 1, "rows": [["CITY"]]})],
])
def test_missing_or_malformed_json_is_not_an_observed_empty_roster(lines):
    observed = cities.observe_cities_response(lines)
    if not lines:
        assert observed.require_complete() == ([], [])
        return
    assert observed.value == ([], []) and not observed.complete


def test_json_count_zero_is_complete_but_missing_required_count_is_not():
    assert cities.observe_cities_response(frame([["CITY_COUNT", 0]]), require_count=True).complete
    observed = cities.observe_cities_response(frame([]), require_count=True)
    assert observed.value == ([], []) and not observed.complete


def native_rows():
    conn = MajorityConn()
    asyncio.run(GameState(conn).get_cities())
    return decode_rows(conn.rows, "CITY_JSON")


def religion(rows, city_id=65536):
    return next(row for row in rows if row[0] == "CITYRELIGION" and row[1] == city_id)


@pytest.mark.parametrize("tamper", [
    lambda rows: rows.append(copy.deepcopy(religion(rows))),
    lambda rows: rows.append(religion(rows)[:6] + [8] + religion(rows)[7:]),
    lambda rows: rows.remove(religion(rows)),
    lambda rows: religion(rows).__setitem__(2, 1),
    lambda rows: religion(rows).__setitem__(5, 7),
    lambda rows: rows.append(["CITYRELIGION", 999, 0, 0, "CIVILIZATION_SUMERIA", -1896272000, 11, "Taoism"]),
    lambda rows: rows.append(["ERR:CITY_ID_CHANGED"]),
])
def test_json_majority_ambiguity_or_identity_mismatch_stays_unknown(tamper):
    rows = native_rows()
    tamper(rows)
    values, _ = cities.parse_cities_response(frame(rows))
    assert values[0].population == 3
    assert values[0].religion_majority_id is None
    assert values[0].religion_majority_name is None


def test_json_majority_can_be_absent_without_discarding_city_facts():
    rows = [row for row in native_rows() if row[0] != "CITYRELIGION"]
    values, _ = cities.parse_cities_response(frame(rows))
    assert len(values) == 3
    assert all(city.religion_majority_id is None and city.religion_majority_source is None
               for city in values)
