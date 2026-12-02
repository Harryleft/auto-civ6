import asyncio
import copy
import json

import pytest

from civ_api import cities
from civ_api import GameState, SENTINEL
from civ_api import CityInfo, decode_rows
from test_city_religion_majority import MajorityConn
from city_fixtures import city_row, frame


@pytest.mark.parametrize("lines", [
    [],
    ["CITY_JSON|{broken"],
    ["CITY_JSON|" + json.dumps({"schema_version": 2, "rows": []})],
    ["CITY_JSON|" + json.dumps({"schema_version": 1, "rows": [["CITY"]]})],
])
def test_missing_or_malformed_json_is_not_an_observed_empty_roster(lines):
    observed = cities.observe_cities_response(lines)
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
