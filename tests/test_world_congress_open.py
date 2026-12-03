"""Explicit native Congress UI entry at the GameState/FireTuner boundary."""
import asyncio

from civ_api import GameState
from action_scope_support import scope_rows


class OpenConn:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def execute_write(self, code):
        if 'print("ACTION_SCOPE|' in code:
            return scope_rows()
        self.calls.append(code)
        value = self.responses.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value


def test_unknown_or_empty_native_response_does_not_claim_open():
    state = GameState(OpenConn([[]]))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.open_world_congress())
