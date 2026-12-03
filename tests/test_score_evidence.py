"""Native score facts remain distinct from their diagnostic category sum."""
import json

import pytest

from civ_api import checkpoints
from civ_api import parse_overview_response
from civ_api import narrate_overview, narrate_score_comparison


MAIN = [
    "OVERVIEW", 50, 0, "Sumeria", "Gilgamesh", 136, 4, 5.5, 5.5, 13,
    "Wheel", "None", 1, 7, 72, 0, 0, 0, 0, 0,
]
CATEGORIES = [
    ["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 3, 21],
    ["SCORECATEGORY", "CATEGORY_EMPIRE", "Empire", 1, 18],
    ["SCORECATEGORY", "CATEGORY_GREAT_PEOPLE", "Great People", 1, 0],
    ["SCORECATEGORY", "CATEGORY_RELIGION", "Religion", 1, 0],
    ["SCORECATEGORY", "CATEGORY_TECH", "Technology", 1, 16],
    ["SCORECATEGORY", "CATEGORY_WONDER", "Wonders", 1, 0],
    ["SCORECATEGORY", "CATEGORY_ERA_SCORE", "Era Score", 1, 21],
    ["SCORECATEGORIES", 7, 50, 0],
]


def overview_response(categories=CATEGORIES, main=MAIN):
    rows = [main, *categories]
    return ["OVERVIEW_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]


@pytest.mark.parametrize("categories", [
    [],
    CATEGORIES[:-1],
    CATEGORIES[1:],
    [*CATEGORIES, CATEGORIES[0]],
    [*CATEGORIES, CATEGORIES[-1]],
    [*CATEGORIES[:-1], ["SCORECATEGORIES", None, 50, 0]],
    [*CATEGORIES[:-1], ["SCORECATEGORIES", 7, 49, 0]],
    [*CATEGORIES[:-1], ["SCORECATEGORIES", 7, 50, 1]],
    [["SCORECATEGORY", " ", "Civics", 1, 21], *CATEGORIES[1:]],
    [["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 0, 21], *CATEGORIES[1:]],
    [["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 1, None], *CATEGORIES[1:]],
    [["SCORECATEGORY", "CATEGORY_CIVICS", "Civics", 1, -3], *CATEGORIES[1:]],
])
def test_incomplete_or_invalid_categories_remain_unknown(categories):
    overview = parse_overview_response(overview_response(categories))
    assert overview.score == 72
    assert overview.score_category_total is None
    text = narrate_overview(overview)
    assert "Score categories (GetCategoryScore): unknown" in text
    assert "category sum:" not in text


def test_same_total_does_not_hide_native_category_changes():
    before = checkpoints.score_evidence(parse_overview_response(overview_response()))
    changed = [row.copy() for row in CATEGORIES]
    changed[0][4], changed[1][4] = 24, 15
    after = checkpoints.score_evidence(parse_overview_response(overview_response(changed)))
    text = narrate_score_comparison(before, after)
    assert "official GetScore: 72 -> 72" in text
    assert "categories changed" in text
    assert "CATEGORY_CIVICS: 21 -> 24" in text
    assert "CATEGORY_EMPIRE: 18 -> 15" in text
    assert "categories unchanged" not in text
