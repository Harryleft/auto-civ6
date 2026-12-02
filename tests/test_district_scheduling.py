"""District scheduling at the approved GameState / FireTuner boundary.

The fake records the outgoing Lua contract; native result meaning comes from
installed UI sources documented in the scheduling-repair native-facts note.
These checks do not claim to execute Civ6 Lua or validate native availability.
"""

import asyncio

from civ_api import LuaError
from civ_api import GameState
from action_scope_support import scope_rows, with_action_identity


class DistrictConnection:
    def __init__(self, writes=(), reads=()):
        self.writes = list(writes)
        self.reads = list(reads)
        self.calls = []

    async def execute_write(self, lua):
        if 'print("ACTION_SCOPE|' in lua:
            return scope_rows()
        self.calls.append(("write", lua))
        # execute_write selects InGame, including read-only district queries.
        responses = self.reads if 'print("PRODUCTION|"' in lua else self.writes
        value = responses.pop(0) if responses else ConnectionError("no observation")
        if isinstance(value, Exception):
            raise value
        return with_action_identity(lua, value)

    async def execute_read(self, lua):
        self.calls.append(("read", lua))
        if "pCity:GetDistricts():Members()" in lua:
            raise LuaError("function expected instead of nil (GameCore district entities)")
        value = self.reads.pop(0) if self.reads else ConnectionError("no observation")
        if isinstance(value, Exception):
            raise value
        return with_action_identity(lua, value)


def test_missing_queue_evidence_does_not_accept_an_existing_district():
    conn = DistrictConnection(
        writes=[["OK:PRODUCING|DISTRICT_CAMPUS"]],
        reads=[
            ["PRODUCTION|UNIT_WARRIOR", "DISTRICT|DISTRICT_CAMPUS|19|16"],
            ConnectionError("queue unavailable"),
            ["PRODUCTION|DISTRICT_CAMPUS", "DISTRICT|DISTRICT_CAMPUS|bad|16"],
            ConnectionError("placement unavailable"),
        ],
    )
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.set_city_production(65536, "DISTRICT", "DISTRICT_CAMPUS", 19, 16))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.purchase_item(65536, "UNIT", "UNIT_WARRIOR"))
    assert state.pending_action_summary is not None
    assert sum("CityManager.RequestOperation" in lua for _, lua in conn.calls) == 1
    query = next(lua for _, lua in conn.calls if 'print("PRODUCTION|"' in lua)
    assert "pCity:GetDistricts():Members()" in query
    assert 'print("PRODUCTION|"' in query
    assert "RequestOperation" not in query and "RequestCommand" not in query
