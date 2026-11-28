"""Dispatch-local evidence of possible native submission and owner completion."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class SubmissionTracker:
    journal_id: int | None
    on_enter: Callable[[int], None] | None = None
    state: Literal["not_entered", "entered"] = field(default="not_entered", init=False)
    audited: bool = field(default=False, init=False)
    external: bool = field(default=False, init=False)
    completed: set[int] = field(default_factory=set, init=False)
    continued: set[int] = field(default_factory=set, init=False)

    def enter(self, *, external: bool = False) -> int | None:
        if self.state == "not_entered":
            # Persist the boundary before granting permission for the native call.
            if self.on_enter is not None and self.journal_id is not None:
                self.on_enter(self.journal_id)
            self.state = "entered"
        self.external |= external
        return self.journal_id


_current: ContextVar[SubmissionTracker | None] = ContextVar("submission_tracker", default=None)


@contextmanager
def track_submission(tracker: SubmissionTracker) -> Iterator[None]:
    token = _current.set(tracker)
    try:
        yield
    finally:
        _current.reset(token)


@contextmanager
def audited_observation() -> Iterator[None]:
    """Dispatch gates may read original receipts before admitting an opaque tool."""
    tracker = _current.get()
    if tracker is None:
        yield
        return
    audited_before = tracker.audited
    tracker.audited = True
    yield
    # If observation raised, the opaque target never ran. Its failure still
    # has the proven read-only boundary.
    tracker.audited = audited_before


def begin_preparation() -> None:
    """The real owner has taken control and marks its own native writes."""
    tracker = _current.get()
    if tracker is not None:
        tracker.audited = True


def current_journal_id() -> int | None:
    tracker = _current.get()
    return tracker.journal_id if tracker is not None else None


def enter_submission(*, external: bool = False) -> int | None:
    tracker = _current.get()
    return tracker.enter(external=external) if tracker is not None else None


def enter_untracked_send() -> None:
    """Opaque Lua has no proven read-only preparation phase."""
    tracker = _current.get()
    if tracker is not None and tracker.journal_id is not None and not tracker.audited:
        tracker.enter()


def continue_submission(journal_id: int | None) -> None:
    """A later native stage still belongs to the original persisted request."""
    tracker = _current.get()
    if tracker is None:
        return
    if journal_id is None or tracker.journal_id == journal_id:
        tracker.enter()
    else:
        tracker.continued.add(journal_id)


def observe_submission(journal_id: int | None) -> None:
    """Read back someone else's attempt without assigning its effect to this call."""
    tracker = _current.get()
    if tracker is not None and journal_id is not None and tracker.journal_id != journal_id:
        tracker.continued.add(journal_id)


def complete_submission(journal_id: int | None) -> None:
    tracker = _current.get()
    if tracker is not None and journal_id is not None:
        tracker.completed.add(journal_id)
