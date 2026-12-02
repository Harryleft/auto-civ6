"""Validate explicit vote input before the fake connection can send any Lua."""

import asyncio
import json

import pytest

from civ_api import GameState
from civ_api import build_register_wc_voter


VOTE = {"hash": -513644209, "option": 2, "target": 7, "votes": 3}


class FakeConn:
    def __init__(self):
        self.calls = []

    async def execute_write(self, lua):
        self.calls.append(lua)
        return ["OK:WC_VOTER_REGISTERED"]


@pytest.mark.parametrize("votes", [None, {}, "[]", [None], [1]])
def test_empty_or_non_object_votes_never_reach_connection(votes):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes(votes))
    assert conn.calls == []


@pytest.mark.parametrize(("field", "value"), [
    ("hash", "-513644209"), ("hash", True), ("hash", 1.0),
    ("option", 0), ("option", 3), ("option", True), ("option", "1"),
    ("votes", 0), ("votes", -1), ("votes", 1.5), ("votes", True),
    ("target", None), ("target", []), ("target", True), ("target", -1),
    ("target", ""), ("target", "A\nB"),
])
def test_invalid_values_never_send(field, value):
    conn = FakeConn()
    with pytest.raises(ValueError):
        asyncio.run(GameState(conn).queue_wc_votes([VOTE | {field: value}]))
    assert conn.calls == []


@pytest.mark.parametrize("target", [0, 2, "YIELD_SCIENCE", 'DISTRICT_"QUOTED"'])
def test_non_player_target_accepts_query_index_or_escaped_raw_value(target):
    lua = build_register_wc_voter([VOTE | {"target": target}])
    assert f"t={json.dumps(target, ensure_ascii=False)}" in lua
    assert 'elseif type(pref.t) == "number" then' in lua
    assert "pref.t < #targets then targetIdx = pref.t" in lua
    assert "tostring(tgt) == pref.t" in lua
