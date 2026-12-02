"""A prearmed, scoped native command event confirms the shot, not a kill.

The raw CityCommandStarted callback is in shipped ActionPanel.lua:844.
No count/CanAttack/empty-target heuristic is substituted for this evidence.
"""
import asyncio
import re

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, cities


def test_city_shot_tracks_knight_stacked_with_great_general():
    lua = LuaRuntime()
    rows = []
    lua.globals().print = rows.append
    lua.execute('''
local center = {GetType=function() return 1 end, GetMaxDamage=function() return 100 end,
 GetOwner=function() return 0 end, GetID=function() return 65536 end}
local city = {GetID=function() return 65536 end, GetName=function() return "Uruk" end,
 GetX=function() return 19 end, GetY=function() return 17 end, GetOwner=function() return 0 end,
 GetDistricts=function() return {Members=function() return ipairs({center}) end} end}
local knightHP = 41
local function enemy(id, kind, hp)
 return {GetOwner=function() return 2 end, GetType=function() return kind end,
  GetID=function() return id end, GetMaxDamage=function() return 100 end,
  GetDamage=function() return 100-hp() end, GetX=function() return 19 end, GetY=function() return 18 end}
end
local knight = enemy(4128775, 1, function() return knightHP end)
local general = enemy(4653062, 2, function() return 100 end)
local stack = {knight, general}
Players = {[2]={IsAlive=function() return true end,
 GetUnits=function() return {Members=function() return ipairs(stack) end} end}}
Map = {GetGridSize=function() return 32 end, GetPlotDistance=function() return 1 end,
 GetUnitsAt=function() local i=0; return {Units=function() return function() i=i+1; return stack[i] end end} end,
 GetPlot=function() return {GetIndex=function() return 595 end} end}
GameInfo = {Districts={DISTRICT_CITY_CENTER={Index=1}},
 Units={{UnitType="UNIT_KNIGHT", Combat=50}, {UnitType="UNIT_GREAT_GENERAL", Combat=0}}}
Game = {GetLocalPlayer=function() return 0 end, GetCurrentGameTurn=function() return 105 end}
PlayerConfigurations = {[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
GameConfiguration = {GetValue=function() return 719665280 end}
PlayersVisibility = {[0]={IsVisible=function() return true end, IsUnitVisible=function() return true end}}
UI = {IsGameCoreBusy=function() return false end}
CityCommandTypes = {RANGE_ATTACK=1, PARAM_X=2, PARAM_Y=3}
CityCommandResults = {PLOTS=1, MODIFIERS=2, MODIFIER_IS_TARGET=3}
DefenseTypes = {DISTRICT_OUTER=1}
Locale = {Lookup=function(value) return value end}
local callback
Events = {CityCommandStarted={Add=function(listener) callback=listener end, Remove=function() end}}
CityManager = {GetCity=function() return city end,
 GetCommandTargets=function() return {{595}, {3}} end, CanStartCommand=function() return true end,
 RequestCommand=function() knightHP=12; callback(0,65536,0,65536,1,595) end}
center.GetCity = function() return city end
''')
    token = "stacked-knight"
    lua.execute(cities.build_city_attack(65536, 19, 18, witness_token=token))
    assert any("UNIT_KNIGHT@19,18|pre_hp:41/100|target_owner:2|target_id:4128775" in row for row in rows)
    lua.execute(cities.build_city_attack_followup(65536, 19, 18, token))
    assert any("|19|18|2|4128775|started:true|" in row for row in rows)
    assert "UNIT|UNIT_KNIGHT|12/100|owner:2|id:4128775" in rows


class CityAttackEngine:
    def __init__(self, *, witness=True):
        self.submissions = []
        self.witness = witness
        self.token = "missing-prearmed-token"
        self.ack_error = None
        self.read_error = None
        self.ack_rows = None
        self.observations = []

    async def execute_write(self, code):
        if 'print("ACTION_SCOPE|' in code:
            return ["ACTION_SCOPE|CIVILIZATION_SUMERIA|719665280|79|0"]
        if "CityManager.RequestCommand" in code:
            self.submissions.append(code)
            token = re.search(r'token="([a-f0-9]+)"', code)
            if token:
                self.token = token[1]
            if self.ack_error:
                raise self.ack_error
            if self.ack_rows is not None:
                return self.ack_rows
            return ["OK:CITY_RANGE_ATTACK|Uruk -> UNIT_WARRIOR@18,19|pre_hp:13/100"
                    "|target_owner:2|target_id:1769487"]
        if self.read_error:
            raise self.read_error
        self.observations.append(code)
        rows = ["ACTION_IDENTITY|CIVILIZATION_SUMERIA|719665280|79|0",
                "CORE_BUSY|false", "EMPTY"]
        if self.witness:
            # Proposed wire contract: scoped native CityCommandStarted facts.
            # Listener validates native RANGE_ATTACK; raw iData1 stays untyped.
            rows.append("CITY_ATTACK_SOURCE|0|65536|0|65536")
            rows.append(f"CITY_ATTACK_WITNESS|{self.token}|0|65536|0|65536"
                        "|CIVILIZATION_SUMERIA|719665280|79|18|19|2|1769487"
                        "|started:true|command_matches:true|rawCommand:sample|rawData:untyped")
        return rows


def test_native_city_command_witness_confirms_shot_without_claiming_missing_target_killed(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", 0.01)
    engine = CityAttackEngine()
    state = GameState(engine)
    result = asyncio.run(state.city_attack(65536, 18, 19))
    assert "OUTCOME_UNKNOWN" not in result, result
    assert "CITY_RANGE_ATTACK" in result
    assert "Target state unknown" in result
    assert "killed" not in result.lower()
    assert "damage dealt:" not in result
    assert state.pending_action_summary is None
    assert len(engine.submissions) == 1


def test_empty_target_and_idle_without_native_witness_remain_unknown(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", 0.01)
    engine = CityAttackEngine(witness=False)
    state = GameState(engine)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.city_attack(65536, 18, 19))
    assert state.pending_action_summary
    assert len(engine.submissions) == 1


def test_non_numeric_city_center_identity_cannot_confirm_shot(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", 0.01)
    class MalformedCenter(CityAttackEngine):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            result = []
            for row in rows:
                fields = row.split("|")
                if fields[0] == "CITY_ATTACK_SOURCE":
                    fields[4] = "NaN"
                if fields[0] == "CITY_ATTACK_WITNESS":
                    fields[5] = "NaN"
                result.append("|".join(fields))
            return result
    state = GameState(MalformedCenter())
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.city_attack(65536, 18, 19))
    assert state.pending_action_summary


@pytest.fixture
def fast_confirmation(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", 0.01)


@pytest.mark.parametrize("index,value", [
    (1, "old-token"), (2, "1"), (3, "131072"), (4, "1"), (5, "131072"),
    (6, "CIVILIZATION_ROME"), (7, "11"), (8, "80"), (9, "17"), (10, "20"),
    (11, "3"), (12, "1835023"), (13, "started:false"), (14, "command_matches:false"),
    (15, "unknown-command"), (16, "unknown-data"),
])
def test_foreign_old_or_incomplete_native_record_cannot_confirm_shot(fast_confirmation, index, value):
    class AlteredRecord(CityAttackEngine):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            result = []
            for row in rows:
                if row.startswith("CITY_ATTACK_WITNESS|"):
                    fields = row.split("|")
                    fields[index] = value
                    row = "|".join(fields)
                result.append(row)
            return result
    engine = AlteredRecord()
    state = GameState(engine)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.city_attack(65536, 18, 19))
    assert state.pending_action_summary and len(engine.submissions) == 1


def test_lost_ack_cannot_accept_a_record_targeting_our_own_unit(fast_confirmation):
    class WrongTargetOwner(CityAttackEngine):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            result = []
            for row in rows:
                if row.startswith("CITY_ATTACK_WITNESS|"):
                    fields = row.split("|")
                    fields[11] = "0"
                    row = "|".join(fields)
                result.append(row)
            return result
    engine = WrongTargetOwner()
    engine.ack_error = ConnectionError("ack lost")
    state = GameState(engine)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.city_attack(65536, 18, 19))
    engine.ack_error = None
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.confirm_pending_action(wait=False))
    assert state.pending_action_summary and len(engine.submissions) == 1
