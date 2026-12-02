"""Tests for set_city_production silent-failure detection.

The game's CityManager.RequestOperation is fire-and-forget; even when
CanStartOperation returned true, it can silently no-op if the queue is
in a degenerate state. The OK-path verification catches this.
"""

import asyncio

from civ_api import GameState
from action_scope_support import scope_rows, with_action_identity


class _StubConnection:
    """Stubs execute_write and execute_read with queued responses."""

    def __init__(self, write_lines, read_lines):
        self._write = list(write_lines)
        self._read = list(read_lines)
        self.submissions = 0

    async def execute_write(self, lua):
        if 'print("ACTION_SCOPE|' in lua:
            return scope_rows()
        self.submissions += 1
        return self._write.pop(0)

    async def execute_read(self, lua):
        if not self._read:
            raise ConnectionError("confirmation unavailable")
        return with_action_identity(lua, self._read.pop(0))


def _gs(write_lines, read_lines) -> GameState:
    return GameState(_StubConnection(write_lines, read_lines))


class TestSetCityProductionVerification:
    def test_ok_path_verified(self):
        """CanStartOperation=true, verify confirms → return original OK."""
        gs = _gs(
            write_lines=[["OK:PRODUCING|BUILDING_MONUMENT|6 turns"]],
            read_lines=[["CONFIRMED|6 turns"]],
        )
        result = asyncio.run(
            gs.set_city_production(65536, "BUILDING", "BUILDING_MONUMENT")
        )
        assert result == "PRODUCING|BUILDING_MONUMENT|6 turns"
