from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Generic, TypeVar


T = TypeVar("T")


@dataclass(frozen=True)
class Observation(Generic[T]):
    value: T
    problems: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return not self.problems

    def require_complete(self) -> T:
        if self.problems:
            raise ValueError("; ".join(self.problems))
        return self.value


def observed(parser: Callable[[list[str]], T]) -> Callable[[list[str]], Observation[T]]:
    def read(rows: list[str]) -> Observation[T]:
        return Observation(parser(rows))
    return read
