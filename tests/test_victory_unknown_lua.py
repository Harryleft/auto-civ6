"""Unknown native facts stay visible through full and confirmed-turn views."""

import asyncio

import pytest

from civ_api import lua as lq
from civ_api import GameState
from civ_api import narrate_victory_progress
from test_end_turn import GameStateConn
from test_victory_lua_execution import VictoryConn


class VictoryReportConn(GameStateConn):
    def __init__(self, native):
        super().__init__()
        self.native = native

    async def execute_write(self, source):
        if source == lq.build_victory_proximity_query():
            self.calls.append(source)
            self.native.lua.globals().turn = self.turn
            return await self.native.execute_write(source)
        return await super().execute_write(source)


def read_full_and_report(native):
    facts = asyncio.run(GameState(native).get_victory_progress())
    conn = VictoryReportConn(native)
    gs = GameState(conn)
    report = asyncio.run(gs.end_turn())
    assert "Turn 50 -> 51" in report
    assert not gs.turn_pending and len(conn.requests) == 1
    assert conn.calls.count(lq.build_victory_proximity_query()) == 1
    assert not any("Network.SaveGame" in source or "RequestOperation" in source for source in conn.calls)
    return facts, narrate_victory_progress(facts), report


@pytest.mark.parametrize("method", ["GetReligionInMajorityOfCities", "GetReligionTypeCreated"])
@pytest.mark.parametrize("result", [
    "return 0/0", "return math.huge", "return -math.huge", "return -2", "return 1.5",
    "return nil", "return true", "return '1'", "error('unavailable')", "return 999",
])
def test_invalid_religion_ids_remain_unknown_without_erasing_known_science_risk(method, result):
    native = VictoryConn()
    native.lua.execute("""
Game.IsVictoryEnabled = function(id) return id == 1 or id == 4 end
GameInfo.Religions[1] = {ReligionType = 'RELIGION_TEST', Name = 'Known religion'}
Players[1].GetReligion = function()
    return {GetReligionTypeCreated = function() return 1 end,
            GetReligionInMajorityOfCities = function() return 1 end}
end
local original = Players[1].GetReligion
Players[1].GetReligion = function()
    local religion = original()
    religion.%s = function() %s end
    return religion
end
""" % (method, result))
    facts, full, report = read_full_and_report(native)
    rival = next(player for player in facts.players if player.player_id == 1)
    assert rival.religion_civilizations is None
    if method == "GetReligionInMajorityOfCities":
        assert facts.religion_majority["Known rival"] == "unknown"
        assert rival.religion_civilizations_required is None
    else:
        assert rival.has_religion is None
        assert facts.religions_founded is None
    for text in (full, report):
        assert "Unknown observations: religious" in text
        assert "Known rival: space race observed" in text
        assert "founded religion is majority in 0/3" not in text


def test_native_no_religion_sentinel_and_active_zero_id_are_valid_distinct_facts():
    native = VictoryConn()
    native.lua.execute("Game.IsVictoryEnabled = function(id) return id == 4 end")
    facts, full, report = read_full_and_report(native)
    rival = next(player for player in facts.players if player.player_id == 1)
    assert rival.has_religion is False
    assert rival.religion_civilizations == 0 and rival.religion_civilizations_required == 3
    assert facts.religion_majority["Known rival"] == "none"
    assert "Unknown observations" not in full and "Unknown observations" not in report

    native.lua.execute("""
GameInfo.Religions[0] = {ReligionType = 'RELIGION_TEST', Name = 'Active religion'}
Players[1].GetReligion = function()
    return {GetReligionTypeCreated = function() return 0 end,
            GetReligionInMajorityOfCities = function() return 0 end}
end
""")
    facts, full, report = read_full_and_report(native)
    rival = next(player for player in facts.players if player.player_id == 1)
    assert rival.has_religion is True
    assert rival.religion_civilizations == 1 and rival.religion_civilizations_required == 3
    assert facts.religion_majority["Known rival"] == "RELIGION_TEST"
    assert "Unknown observations" not in full and "Unknown observations" not in report
