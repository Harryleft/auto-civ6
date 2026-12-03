from __future__ import annotations

import time

from civ_mcp.lua._helpers import native_game_identity, native_integer

WorldIdentity = tuple[str, int, int]


def world_identity(civilization: str, seed: str, player: str) -> WorldIdentity:
    _, seed_number = native_game_identity(civilization, seed)
    return civilization, seed_number, native_integer(player, minimum=0, maximum=63)


def world_conflict(expected: tuple | None, observed: tuple | None) -> bool:
    return expected is not None and observed is not None and observed != expected


def latch_scope_invalidation(invalid: bool, pending: bool) -> bool:
    return invalid or pending


class ObserverTiming:
    def __init__(self, timeout: float = 0.0) -> None:
        self.started = time.monotonic()
        self.deadline = self.started + timeout
        self._next: dict[str, float] = {}

    @property
    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def due(self, name: str, interval: float) -> bool:
        now = time.monotonic()
        if now < self._next.get(name, self.started):
            return False
        self._next[name] = now + interval
        return True
