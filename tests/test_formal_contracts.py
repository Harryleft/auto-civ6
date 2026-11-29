"""Executable checks on the input partitions in docs/specs/2026-11-26-formal-verification."""

from itertools import product

from lupa.lua51 import LuaRuntime

from civ_api import ActionLifecycle, _ActionEvidence, _ActionScope, _PendingAction
from civ_api import _matches_action_confirmation
from civ_api import _native_turn_refusal, TurnStatus
from civ_api import _LUA_ACTION_SCOPE
from civ_api import confirmed_advance, observed_turn


SCOPE_FIELDS = (
    ("CIVILIZATION_SUMERIA", "CIVILIZATION_ROME", ""),
    ("42", "43", ""),
    ("8", "9", ""),
    ("0", "1", ""),
)
SCOPE_CLASSES = tuple(product(range(3), repeat=4))
MATCH = (0, 0, 0, 0)


def scope_row(classes):
    return "ACTION_IDENTITY|" + "|".join(values[index] for values, index in zip(SCOPE_FIELDS, classes))


def test_action_confirmation_scope_partition():
    evidence = _ActionEvidence("tool", "tool", (), None,
                               lambda rows, _: "proved" if "RECEIPT" in rows else None)
    action = ActionLifecycle(None)
    valid_rows = [(scope_row(classes), 1 in classes) for classes in SCOPE_CLASSES]
    malformed = [("ACTION_IDENTITY|partial", False), (scope_row(MATCH) + "|extra", False)]
    cases = [([], False, False)]
    cases += [([row], row == scope_row(MATCH), mismatch) for row, mismatch in valid_rows + malformed]
    cases += [([left, right], False, a or b)
              for (left, a), (right, b) in product(valid_rows + malformed, repeat=2)]
    for (rows, eligible, mismatch), invalid, receipt in product(cases, (False, True), (False, True)):
        action.pending = pending = _PendingAction("action", ("unit", 6), "query", identity=("sumeria", 42),
                                                  turn=8, owner=0, evidence=evidence,
                                                  details={"scope_invalid": invalid},
                                                  observed=rows + (["RECEIPT"] if receipt else []))
        assert (action._confirmed_action(pending) == "proved") == (eligible and not invalid and receipt), rows
        assert pending.scope_confirmable is (eligible and not invalid), rows
        assert pending.details["scope_invalid"] is (invalid or mismatch), rows


def test_native_scope_guard_and_sticky_latch_partition():
    lua = LuaRuntime()
    state = lua.globals()
    state.print = lambda *values: None
    lua.execute('''
        Game = {GetLocalPlayer=function() return owner end,GetCurrentGameTurn=function() return turn end}
        GameConfiguration = {GetValue=function() return seed end}
        local row = {GetCivilizationTypeName=function() return civ end}
        PlayerConfigurations = {[0]=row,[1]=row}
    ''')
    record = '{civ="CIVILIZATION_SUMERIA",seed=42,turn=8,owner=0}'
    observe = lua.execute(_LUA_ACTION_SCOPE + 'return sameScope')
    guard = lua.compile(_ActionScope("CIVILIZATION_SUMERIA", 42, 8, 0).guard("entered = true"))
    for classes in SCOPE_CLASSES:
        civ, seed, turn, owner = (values[i] or None for values, i in zip(SCOPE_FIELDS, classes))
        state.civ = civ
        state.seed, state.turn, state.owner = (int(value) if value is not None else None for value in (seed, turn, owner))
        state.entered = False
        guard()
        assert state.entered is (classes == MATCH), classes
        receipt = lua.eval(record)
        assert observe(receipt) is (classes == MATCH), classes
        assert bool(receipt.invalid) is (1 in classes), classes
        state.civ, state.seed, state.turn, state.owner = "CIVILIZATION_SUMERIA", 42, 8, 0
        assert observe(receipt) is (1 not in classes), classes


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


def test_turn_readiness_and_refusal_partitions():
    for active, complete, processing in product((False, True, None), repeat=3):
        status = TurnStatus(local_turn_active=active, local_turn_complete=complete, ui_processing=processing)
        if active is False or complete is False or processing is True:
            assert status.ready is False
        elif None in (active, complete, processing):
            assert status.ready is None
        else:
            assert status.ready is True

    reasons = ("WORLD_UNKNOWN", "WORLD_CHANGED", "TURN_CHANGED", "NOT_READY", "UNKNOWN", "ALREADY_SENT",
               "UI_PROCESSING", "BLOCKED", "CANNOT_END_TURN", "READINESS_UNKNOWN", "QUEUED_MOVE_CURRENT",
               "UNITS_HAVE_MOVES", "CITY_RANGE_ATTACK")
    refusals = {f"END_TURN|NOT_SUBMITTED|{reason}": reason for reason in reasons}
    nonrefusals = ("END_TURN|SUBMITTED", "END_TURN|SUBMITTED|extra", "END_TURN|NOT_SUBMITTED|",
                   "END_TURN|NOT_SUBMITTED|OTHER", "unrelated", "END_TURN_DETAIL|unit=9")
    symbols = tuple(refusals) + nonrefusals
    for count in range(4):
        for rows in product(symbols, repeat=count):
            received = [row for row in rows if row != nonrefusals[-1]]
            expected = refusals.get(received[0]) if len(received) == 1 else None
            assert _native_turn_refusal(list(rows)) == expected, rows


def test_confirmed_noop_resolves_only_the_matching_cli_request():
    receipt = {"kind": "action", "status": "confirmed",
               "data": {"request_id": "original", "submitted": False, "noop": True}}
    assert _matches_action_confirmation(receipt, "original")
    assert not _matches_action_confirmation(receipt, "different")
    del receipt["data"]["noop"]
    assert not _matches_action_confirmation(receipt, "original")
