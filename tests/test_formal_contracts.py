"""Executable checks on the input partitions in docs/specs/2026-11-26-formal-verification."""

from itertools import product
from civ_api import confirmed_advance, observed_turn


def test_structured_timing_partition():
    kinds = ("query", "action", "protocol", "invalid", [], {})
    statuses = ("observed", "confirmed", "unknown", "pending", None, [])
    turns = (-1, 0, 1, 2, None, False, True, 1.0, "1", [])
    for kind, status, code, error in product(kinds, statuses, (None, "OUTCOME_UNKNOWN", []), (False, True)):
        result = {"content": [{"type": "text", "text": "Turn 8 |\nTurn 8 -> 9\n"}], "isError": error}
        for turn in turns:
            result["structuredContent"] = {"outcome": {"version": 1, "kind": kind, "status": status,
                                                       "code": code, "data": {"turn": turn}}}
            expected = turn if not error and code is None and kind == "query" and status == "observed" and type(turn) is int and turn >= 0 else None
            assert observed_turn(result) == expected, result
        for before, after in product(turns, repeat=2):
            result["structuredContent"]["outcome"]["data"] = {"from_turn": before, "to_turn": after}
            expected = ((before, after) if not error and code is None and kind == "action" and status == "confirmed"
                        and isinstance(before, int) and not isinstance(before, bool)
                        and isinstance(after, int) and not isinstance(after, bool) and after > before >= 0 else None)
            assert confirmed_advance(result) == expected, result
