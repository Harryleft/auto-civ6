import asyncio
import json

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, LuaError, narrate
from civ_api import lua as lq
from civ_api import decode_rows
from test_religion_belief_availability import query_conn


def frame(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows})]


def test_pantheon_json_preserves_localization_rounding_dto_and_narration():
    conn = query_conn()
    conn.lua.globals().belief_name = 'Sky | "Pantheon" \\ ☾'
    conn.lua.globals().belief_description = 'First line\nSecond\tline | ☾'
    conn.lua.execute("pantheon=-1;faith=100.24;GameInfo.Beliefs[1].Name=belief_name;GameInfo.Beliefs[1].Description=belief_description")

    lines = asyncio.run(conn.execute_write(lq.build_pantheon_status_query()))
    rows = decode_rows(lines, "PANTHEON_JSON")
    status = lq.parse_pantheon_status_response(lines)

    assert rows[0] == ["STATUS", False, "None", "None", 100.2]
    assert rows[1] == ["BELIEF", "BELIEF_SPARK", 'Sky | "Pantheon" \\ ☾', 'First line\nSecond\tline | ☾']
    assert not status.has_pantheon and status.faith_balance == 100.2
    assert status.available_beliefs[0].name == 'Sky | "Pantheon" \\ ☾'
    assert status.available_beliefs[0].description == 'First line\nSecond\tline | ☾'
    assert 'No pantheon selected. Faith: 100' in narrate.narrate_pantheon_status(status)
    assert conn.lua.eval("#submissions") == 0


def test_religion_choices_json_preserves_founded_and_available_text():
    conn = query_conn()
    conn.lua.globals().religion_name = 'Dharma | "Eightfold" \\ ☾'
    conn.lua.globals().belief_description = 'Follower\npath | ☾'
    conn.lua.execute("created=4;pantheon=1;faith=88.6;GameInfo.Religions[4].Name=religion_name;GameInfo.Beliefs[10].Description=belief_description")

    founded_lines = asyncio.run(conn.execute_write(lq.build_religion_beliefs_query()))
    founded = lq.parse_religion_beliefs_response(founded_lines)
    assert founded.has_religion and founded.religion_name == 'Dharma | "Eightfold" \\ ☾'
    assert founded.faith_balance == 89.0 and founded.pantheon_index == 1
    assert 'Religion: Dharma | "Eightfold" \\ ☾ (RELIGION_BUDDHISM)' in narrate.narrate_religion_founding_status(founded)

    conn.lua.execute("created=-1")
    lines = asyncio.run(conn.execute_write(lq.build_religion_beliefs_query()))
    rows = decode_rows(lines, "RELIGION_BELIEFS_JSON")
    status = lq.parse_religion_beliefs_response(lines)
    belief = next(row for row in rows if row[0] == "BELIEF" and row[2] == "BELIEF_WORK")
    assert belief[4] == 'Follower\npath | ☾'
    assert not status.has_religion and status.religion_type is None
    assert status.available_religions[0] == ("RELIGION_BUDDHISM", 'Dharma | "Eightfold" \\ ☾')
    assert status.beliefs_by_class["BELIEF_CLASS_FOLLOWER"][0].description == 'Follower\npath | ☾'
    assert conn.lua.eval("#submissions") == 0


class SpreadConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.globals().local_civ = 'Sumer | ☾'
        self.lua.globals().local_city = 'Uruk | "first"\n☾'
        self.lua.globals().majority_name = 'Enlil: path, | ☾'
        self.lua.globals().other_name = 'Other\npath | ☾'
        self.lua.execute('''
Game={GetLocalPlayer=function() return 0 end}
GameInfo={Religions={
 [0]={Name=majority_name,ReligionType='RELIGION_CUSTOM_ZERO'},
 [1]={Name=other_name,ReligionType='RELIGION_CUSTOM_ONE'}}}
Locale={Lookup=function(value) return value end}
PlayerConfigurations={
 [0]={GetCivilizationShortDescription=function() return local_civ end},
 [1]={GetCivilizationShortDescription=function() return 'Babylon' end},
 [2]={GetCivilizationShortDescription=function() return 'Hidden civ' end}}
PlayersVisibility={[0]={IsRevealed=function(_,x,y) return y<90 end}}
function playerReligion(majority)
 return {GetReligionInMajorityOfCities=function() return majority end}
end
function makeCity(name,x,y,majority,rels)
 local city={GetX=function() return x end,GetY=function() return y end,
  GetName=function() return name end,GetPopulation=function() return 9 end}
 city.GetReligion=function() return {
  GetMajorityReligion=function() return majority end,
  GetReligionsInCity=function() return rels end} end
 return city
end
ownCities={makeCity(local_city,1,2,0,{
 {Religion=0,Followers=4},{Religion=1,Followers=2},{Religion=-1,Followers=3}})}
foreignCities={makeCity('Visible foreign',3,4,-1,nil),
 makeCity('Hidden foreign',5,99,0,{})}
foreignCities[2].GetReligion=function() error('hidden city religion read') end
unmetCities={makeCity('Unmet city',6,7,0,{})}
unmetCities[1].GetReligion=function() error('unmet city religion read') end
function makePlayer(cities,majority,alive)
 return {IsMajor=function() return true end,IsAlive=function() return alive end,
  GetCities=function() return {Members=function() return ipairs(cities) end} end,
  GetReligion=function() return playerReligion(majority) end}
end
Players={[0]=makePlayer(ownCities,0,true),[1]=makePlayer(foreignCities,0,true),
 [2]=makePlayer(unmetCities,1,true),[3]=makePlayer({},1,false)}
Players[0].GetDiplomacy=function() return {HasMet=function(_,pid) return pid==1 end} end
''')

    async def execute_write(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != lq.SENTINEL]


def test_religion_spread_json_preserves_followers_visibility_and_narration():
    conn = SpreadConn()
    status = asyncio.run(GameState(conn).get_religion_status())
    rows = decode_rows(conn.rows, "RELIGION_STATUS_JSON")

    assert len(rows) == 4 and len(status.cities) == 2
    own = status.cities[0]
    assert own.civ_name == 'Sumer | ☾' and own.city_name == 'Uruk | "first"\n☾'
    assert own.majority_religion == 'Enlil: path, | ☾'
    assert own.followers == {'Enlil: path, | ☾': 4, 'Other\npath | ☾': 2}
    assert status.cities[1].majority_religion == 'none' and status.cities[1].followers == {}
    assert len(status.summary) == 2
    summary = next(item for item in status.summary if item.religion_name == 'Enlil: path, | ☾')
    assert (summary.civs_with_majority, summary.total_majors) == (2, 3)
    text = narrate.narrate_religion_status(status)
    assert 'Enlil: path, | ☾: majority in 2/3 civilizations' in text
    assert 'Uruk | "first"\n☾ (pop 9)' in text
    assert 'Hidden foreign' not in text and 'Unmet city' not in text


def test_json_pantheon_rows_keep_dto_and_narration():
    encoded = frame("PANTHEON_JSON", [
        ["STATUS", True, "BELIEF_SPARK", "Spark", 12.0],
        ["BELIEF", "IGNORED", "Legacy", "Rows"],
    ])
    expected = lq.PantheonStatus(
        has_pantheon=True,
        current_belief="BELIEF_SPARK",
        current_belief_name="Spark",
        faith_balance=12.0,
        available_beliefs=[lq.BeliefInfo("IGNORED", "Legacy", "Rows")],
    )
    status = lq.parse_pantheon_status_response(encoded)
    assert status == expected
    assert narrate.narrate_pantheon_status(status) == narrate.narrate_pantheon_status(expected)


def test_json_founding_rows_keep_dto_and_narration():
    encoded = frame("RELIGION_BELIEFS_JSON", [
        ["MYRELIGION", "RELIGION_BUDDHISM", "Dharma"],
        ["STATUS", 4, 1, 89],
        ["RELIGION", "RELIGION_HINDUISM", "Hinduism"],
        ["BELIEF", "BELIEF_CLASS_FOLLOWER", "BELIEF_WORK", "Work", "Description"],
    ])
    expected = lq.ReligionFoundingStatus(
        has_religion=True,
        religion_type="RELIGION_BUDDHISM",
        religion_name="Dharma",
        pantheon_index=1,
        faith_balance=89.0,
        available_religions=[("RELIGION_HINDUISM", "Hinduism")],
        beliefs_by_class={
            "BELIEF_CLASS_FOLLOWER": [
                lq.ReligionBeliefOption("BELIEF_CLASS_FOLLOWER", "BELIEF_WORK", "Work", "Description")
            ]
        },
    )
    status = lq.parse_religion_beliefs_response(encoded)
    assert status == expected
    assert narrate.narrate_religion_founding_status(status) == narrate.narrate_religion_founding_status(expected)


def test_json_spread_rows_keep_dto_and_narration():
    encoded = frame("RELIGION_STATUS_JSON", [
        ["RCITY", 0, "Sumer", "Uruk", "Enlil", 9, [["Enlil", 4], ["Other", 2]]],
        ["RSUMMARY", "Enlil", 1, 2],
    ])
    expected = lq.ReligionStatus(
        cities=[lq.CityReligionInfo(0, "Sumer", "Uruk", "Enlil", 9, {"Enlil": 4, "Other": 2})],
        summary=[lq.ReligionSummary("Enlil", 1, 2)],
    )
    status = lq.parse_religion_status_response(encoded)
    assert status == expected
    assert narrate.narrate_religion_status(status) == narrate.narrate_religion_status(expected)


@pytest.mark.parametrize("prefix,parser", [
    ("PANTHEON_JSON", lq.parse_pantheon_status_response),
    ("RELIGION_BELIEFS_JSON", lq.parse_religion_beliefs_response),
    ("RELIGION_STATUS_JSON", lq.parse_religion_status_response),
])
def test_malformed_or_mixed_json_frames_are_rejected(prefix, parser):
    with pytest.raises(ValueError):
        parser([prefix + "|{broken"])
    with pytest.raises(ValueError):
        parser([*frame(prefix, []), prefix + "|" + json.dumps({"schema_version": 1, "rows": []})])


def test_unknown_native_belief_availability_still_fails_under_lua51():
    conn = query_conn()
    conn.lua.execute("religion.IsInSomeReligion=function() return nil end")
    with pytest.raises(LuaError, match="BELIEF_AVAILABILITY_UNKNOWN"):
        asyncio.run(GameState(conn).get_religion_founding_status())


def test_founded_majority_and_follower_unknowns_keep_existing_sentinels():
    founding_conn = query_conn()
    founding_conn.lua.execute("created=4;GameInfo.Religions[4]=nil")
    founded = asyncio.run(GameState(founding_conn).get_religion_founding_status())
    assert founded.has_religion
    assert founded.religion_type is None and founded.religion_name is None

    spread_conn = SpreadConn()
    spread_conn.lua.execute("GameInfo.Religions[0]=nil")
    spread = asyncio.run(GameState(spread_conn).get_religion_status())
    own = spread.cities[0]
    assert own.majority_religion == "none"
    assert own.followers["Unknown"] == 4
    assert own.followers['Other\npath | ☾'] == 2
    unknown_summary = next(item for item in spread.summary if item.religion_name == "Unknown")
    assert (unknown_summary.civs_with_majority, unknown_summary.total_majors) == (2, 3)
