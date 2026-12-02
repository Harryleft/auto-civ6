"""Read tools must fail fast instead of hanging until the CLI RPC deadline.

A 300-second hung read latches the CLI's transport-unknown gate and leaves the
session usable only for reads. Bounding game-backed read tools converts that
into an explicit, non-pending error the caller can act on.
"""

from __future__ import annotations

import asyncio

import pytest

from civ_api import server


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def short_budget(monkeypatch):
    monkeypatch.setattr(server, "READ_TIMEOUT_SECONDS", 0.05)


def test_slow_read_is_cancelled_with_explicit_error():
    async def slow():
        await asyncio.sleep(5)
        return "never"

    result = run(server._bounded_read("get_game_overview", slow))

    assert result.startswith("ERR:TOOL_TIMEOUT|get_game_overview exceeded")
    assert "No new game action was submitted" in result
    assert result.outcome["data"] == {"submitted": False, "next_command": "pending"}
    assert "turn status" in result
