import json

import pytest

from civ_api import great_people


def _frame(prefix, *rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": list(rows)})]


def test_native_rows_reject_truncation_and_stringified_booleans():
    candidate = ['GP', 'Scientist', 'Einstein', 'Modern', 100, 'Unclaimed', 0, '', 0, None,
                 False, 42, False, None, 0, None, 'GREAT_PERSON_CLASS_SCIENTIST']
    with pytest.raises(ValueError, match='malformed candidate'):
        great_people.parse_great_people_response(_frame('GP_JSON', candidate[:-1]))
    advisor = [
        ['GP_INFO', 'Scientist', 'GREAT_PERSON_CLASS_SCIENTIST', 'DISTRICT_CAMPUS', 0, 0, 0],
        ['GP_CITY', 'City', 1, 2, 3, 'false', 4, None, -1, -1], ['GP_SCAN', True],
    ]
    with pytest.raises(ValueError, match='malformed advisor city'):
        great_people.parse_gp_advisor_response(_frame('GP_ADVISOR_JSON', *advisor))
