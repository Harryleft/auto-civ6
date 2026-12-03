import pytest

from civ_api import pending


@pytest.mark.parametrize("invalid,has_pending", [
    (False, False),
    (False, True),
    (True, False),
    (True, True),
])
def test_scope_invalidation_latches_only_for_pending_and_never_clears(invalid, has_pending):
    assert pending.latch_scope_invalidation(invalid, has_pending) is (invalid or has_pending)
