import asyncio
import json

import pytest

from civ_api import GameState, great_people
from test_gp_advisor_native import connection as advisor_connection
from test_great_people_filter import connection as people_connection
from test_great_people_filter import read


def _frame(prefix, *rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": list(rows)})]


def test_native_people_json_preserves_text_null_false_and_zero():
    conn = people_connection()
    conn.lua.execute(r'''
GameInfo.GreatPersonIndividuals[42].Name='Ein|"\\\n世界'
current[2].ActionUsageText='Use | "now"\\\nnext'
goldCost=0
points=0
gp.GetPatronizeCost=function(_,owner,id,y)if y==2 then return 0 else error('unknown')end end
gp.CanPatronizePerson=function()return false end
''')
    report = read(conn, individual_id=42)
    person, = report.people
    assert report.scan_complete
    assert person.individual_name == 'Ein|"\\\n世界'
    assert person.ability.startswith('usage: Use | "now"\\\nnext')
    assert (person.player_points, person.gold_cost, person.faith_cost) == (0, 0, None)
    assert person.can_patronize_gold is False and person.can_patronize_faith is False
    frames = [row for row in conn.rows if row.startswith('GP_JSON|')]
    assert len(frames) == 1 and '\\n' in frames[0]
    assert not any(row.startswith(('GP|', 'GP_EXHAUSTED|', 'GP_TIMELINE|', 'GP_TIMELINE_ERROR|'))
                   for row in conn.rows)
    assert great_people.parse_great_people_response(conn.rows) == [person]


def test_native_advisor_json_preserves_names_and_unknown_yield():
    conn = advisor_connection()
    conn.lua.execute(r'''
local person=unit:GetGreatPerson()
unit.GetName=function()return 'Scientist|"\\\n世界'end
city.GetName=function()return 'City|"\\\n世界'end
city.GetYield=function()return nil end
person.GetActionCharges=function()return 0 end
person.GetActivationHighlightPlots=function()return {}end
''')
    result = asyncio.run(GameState(conn).get_gp_advisor(5))
    assert result.gp_name == 'Scientist|"\\\n世界'
    assert result.charges == 0 and result.cities_known is True
    city, = result.cities
    assert city.city_name == 'City|"\\\n世界'
    assert city.can_activate is False and city.city_yield is None
    assert sum(row.startswith('GP_ADVISOR_JSON|') for row in conn.output) == 1


@pytest.mark.parametrize('parser,prefix', [
    (great_people.parse_great_people_report, 'GP_JSON'),
    (great_people.parse_gp_advisor_response, 'GP_ADVISOR_JSON'),
])
@pytest.mark.parametrize('payload', [
    '{}',
    '{"schema_version":1,"rows":{}}',
    '{"schema_version":1,"rows":[[]]}',
    '{"schema_version":1,"rows":[],"extra":true}',
    '{"schema_version":1,"rows":[],"rows":[]}',
])
def test_json_envelopes_are_strict(parser, prefix, payload):
    with pytest.raises(ValueError):
        parser([prefix + '|' + payload])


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
