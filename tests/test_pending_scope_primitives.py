import pytest

from civ_api import pending


def test_world_identity_uses_one_strict_native_parser():
    assert pending.world_identity("CIVILIZATION_SUMERIA", "-42", "63") == (
        "CIVILIZATION_SUMERIA", -42, 63,
    )


@pytest.mark.parametrize("fields", [
    ("SUMERIA", "1", "0"),
    ("CIVILIZATION_SUMERIA", "1.0", "0"),
    ("CIVILIZATION_SUMERIA", "1", "64"),
    ("CIVILIZATION_SUMERIA", "1", "-1"),
])
def test_world_identity_rejects_malformed_or_out_of_range_fields(fields):
    with pytest.raises(ValueError):
        pending.world_identity(*fields)


@pytest.mark.parametrize("expected,observed,conflict", [
    (None, ("CIVILIZATION_SUMERIA", 1, 0), False),
    (("CIVILIZATION_SUMERIA", 1, 0), None, False),
    (("CIVILIZATION_SUMERIA", 1, 0), ("CIVILIZATION_SUMERIA", 1, 0), False),
    (("CIVILIZATION_SUMERIA", 1, 0), ("CIVILIZATION_SUMERIA", 2, 0), True),
])
def test_world_conflict_requires_two_known_different_identities(expected, observed, conflict):
    assert pending.world_conflict(expected, observed) is conflict


@pytest.mark.parametrize("invalid,has_pending", [
    (False, False),
    (False, True),
    (True, False),
    (True, True),
])
def test_scope_invalidation_latches_only_for_pending_and_never_clears(invalid, has_pending):
    assert pending.latch_scope_invalidation(invalid, has_pending) is (invalid or has_pending)


def test_observer_timing_uses_monotonic_deadlines_and_independent_probe_schedules(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(pending.time, "monotonic", lambda: now[0])
    timing = pending.ObserverTiming(10.0)

    assert timing.remaining == 10.0
    assert timing.due("diplomacy", 2.0)
    assert timing.due("information", 5.0)
    assert not timing.due("diplomacy", 2.0)

    now[0] = 12.0
    assert timing.remaining == 8.0
    assert timing.due("diplomacy", 2.0)
    assert not timing.due("information", 5.0)

    now[0] = 15.0
    assert timing.remaining == 5.0
    assert timing.due("information", 5.0)
    now[0] = 21.0
    assert timing.remaining == -1.0
