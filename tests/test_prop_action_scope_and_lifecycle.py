"""Property-based tests for action scope, sticky invalidation, receipts, and journal invariants.

Bug families covered:
- Sticky scope invalidation across multi-probe / cross-context observations (c0076cbc, 35ba185c, 907e25bb)
- Lua 5.1 sameScope and _ActionScope.guard exact four-tuple & latch semantics (S1/S2)
- Submission receipt uniqueness and exact ACTION_SCOPE_NO_SUBMIT isolation (d1bc0497, cc339659)
- Unconfirmed ack vs ack_proves_submission and confirmed noop request_id matching (working-tree policy fix, S3/S4)
- Native purchase/effect witness binding to exact dispatch journal_id despite identical intents (d1bc0497)
"""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, settings, strategies as st
from lupa.lua51 import LuaRuntime
import pytest

from civ_api import ActionLifecycle, _ActionEvidence, _ActionScope, _PendingAction, _SCOPE_REFUSAL, _native_refusal_code, _submission_receipt, preparation_refusal
from civ_api import _matches_action_confirmation
from civ_api import _LUA_ACTION_SCOPE
from civ_api import NativePurchaseWitness
from civ_api import RuntimeJournal
from civ_api import SubmissionTracker, track_submission


CIV_NAMES = st.sampled_from(["CIVILIZATION_SUMERIA", "CIVILIZATION_ROME", "CIVILIZATION_CHINA", "CIVILIZATION_BRAZIL"])
SEEDS = st.integers(min_value=-2_000_000_000, max_value=2_000_000_000)
TURNS = st.integers(min_value=0, max_value=500)
OWNERS = st.integers(min_value=0, max_value=63)


def _scope_line(civ: str, seed: str, turn: str, owner: str) -> str:
    return f"ACTION_IDENTITY|{civ}|{seed}|{turn}|{owner}"


@st.composite
def scope_observation_row(draw, bound: _ActionScope):
    """Generate an ACTION_IDENTITY row (matching, conflicting, incomplete, or malformed) or noise."""
    kind = draw(st.sampled_from(["match", "conflict", "missing_field", "malformed", "noise"]))
    if kind == "noise":
        return draw(st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-:", min_size=0, max_size=24)), "noise"
    if kind == "malformed":
        extra = draw(st.sampled_from(["ACTION_IDENTITY|only_one", _scope_line(bound.civilization, str(bound.seed), str(bound.turn), str(bound.owner)) + "|EXTRA"]))
        return extra, "malformed"

    # Build 4 fields: each is exact, different-valid, or invalid/empty
    fields = []
    has_conflict = False
    has_missing = False
    for idx in range(4):
        if kind == "match":
            mode = "exact"
        elif kind == "conflict":
            mode = draw(st.sampled_from(["exact", "diff", "missing"]))
        else:
            mode = draw(st.sampled_from(["exact", "missing"]))

        if idx == 0:
            if mode == "exact":
                fields.append(bound.civilization)
            elif mode == "diff":
                other = draw(CIV_NAMES.filter(lambda c: c != bound.civilization))
                fields.append(other)
                has_conflict = True
            else:
                fields.append(draw(st.sampled_from(["", "INVALID_CIV", "sumeria"])))
                has_missing = True
        elif idx == 1:
            if mode == "exact":
                fields.append(str(bound.seed))
            elif mode == "diff":
                other = draw(SEEDS.filter(lambda s: s != bound.seed))
                fields.append(str(other))
                has_conflict = True
            else:
                fields.append(draw(st.sampled_from(["", "nan", "1.5"])))
                has_missing = True
        elif idx == 2:
            if mode == "exact":
                fields.append(str(bound.turn))
            elif mode == "diff":
                other = draw(TURNS.filter(lambda t: t != bound.turn))
                fields.append(str(other))
                has_conflict = True
            else:
                fields.append(draw(st.sampled_from(["", "-1", "abc"])))
                has_missing = True
        else:
            if mode == "exact":
                fields.append(str(bound.owner))
            elif mode == "diff":
                other = draw(OWNERS.filter(lambda o: o != bound.owner))
                fields.append(str(other))
                has_conflict = True
            else:
                fields.append(draw(st.sampled_from(["", "-1", "64", "xyz"])))
                has_missing = True

    if kind == "conflict" and not has_conflict:
        # Force at least one conflicting valid field
        other_turn = bound.turn + 1
        fields[2] = str(other_turn)
        has_conflict = True
    if kind == "missing_field" and not has_missing:
        fields[1] = ""
        has_missing = True

    line = _scope_line(*fields)
    if has_conflict:
        tag = "conflict"
    elif has_missing:
        tag = "missing"
    else:
        tag = "match"
    return line, tag


@given(
    civ=CIV_NAMES,
    seed=SEEDS,
    turn=TURNS,
    owner=OWNERS,
    initial_invalid=st.booleans(),
    has_receipt=st.booleans(),
    data=st.data(),
)
@settings(max_examples=120, deadline=None)
def test_action_scope_sticky_invalidation_across_arbitrary_rows(
    civ, seed, turn, owner, initial_invalid, has_receipt, data
):
    """Any valid conflicting field latches scope_invalid=True permanently; confirmation requires unique exact scope."""
    bound = _ActionScope(civ, seed, turn, owner)
    tagged_rows = data.draw(st.lists(scope_observation_row(bound), min_size=0, max_size=8))
    rows = [r for r, _ in tagged_rows]
    tags = [t for _, t in tagged_rows]

    evidence = _ActionEvidence(
        "unit_action",
        "unit_action",
        (),
        None,
        lambda obs, _: "CONFIRMED" if "DOMAIN_RECEIPT" in obs else None,
    )
    lifecycle = ActionLifecycle(None)
    pending = _PendingAction(
        "move",
        ("unit", 1),
        "query",
        identity=bound.identity,
        turn=bound.turn,
        owner=bound.owner,
        evidence=evidence,
        details={"scope_invalid": initial_invalid},
        observed=rows + (["DOMAIN_RECEIPT"] if has_receipt else []),
    )
    lifecycle.pending = pending

    scope_rows = [t for t in tags if t != "noise"]
    any_conflict = any(t == "conflict" for t in scope_rows)
    exact_single = len(scope_rows) == 1 and scope_rows[0] == "match"
    expected_invalid = initial_invalid or any_conflict
    expected_confirmable = exact_single and not expected_invalid

    result = lifecycle._confirmed_action(pending)
    assert pending.details["scope_invalid"] is expected_invalid
    assert pending.scope_confirmable is expected_confirmable
    assert (result == "CONFIRMED") is (expected_confirmable and has_receipt)


@given(
    civ=CIV_NAMES,
    seed=SEEDS,
    turn=TURNS,
    owner=OWNERS,
    probes=st.lists(
        st.tuples(
            st.one_of(st.none(), CIV_NAMES),
            st.one_of(st.none(), SEEDS),
            st.one_of(st.none(), TURNS),
            st.one_of(st.none(), OWNERS),
        ),
        min_size=1,
        max_size=10,
    ),
)
@settings(max_examples=80, deadline=None)
def test_lua_same_scope_sticky_latch_and_guard(civ, seed, turn, owner, probes):
    """In real Lua 5.1, sameScope latches r.invalid on any valid mismatch and never recovers even if scope returns."""
    lua = LuaRuntime()
    g = lua.globals()
    g.print = lambda *args: None
    lua.execute(
        """
        Game = {
            GetLocalPlayer = function() return _owner end,
            GetCurrentGameTurn = function() return _turn end,
        }
        GameConfiguration = {
            GetValue = function() return _seed end,
        }
        PlayerConfigurations = setmetatable({}, {
            __index = function(_, k)
                if k == _owner then
                    return { GetCivilizationTypeName = function() return _civ end }
                end
                return nil
            end,
        })
        """
    )
    same_scope = lua.execute(_LUA_ACTION_SCOPE + "return sameScope")
    guard_fn = lua.compile(_ActionScope(civ, seed, turn, owner).guard("_entered = true"))
    record = lua.eval(f'{{civ="{civ}", seed={seed}, turn={turn}, owner={owner}}}')

    latched_invalid = False
    for p_civ, p_seed, p_turn, p_owner in probes:
        g._civ = p_civ
        g._seed = p_seed
        g._turn = p_turn
        g._owner = p_owner

        # Check guard: enters iff all four fields are present and exact
        exact = (p_civ == civ and p_seed == seed and p_turn == turn and p_owner == owner)
        g._entered = False
        guard_fn()
        assert g._entered is exact

        # Note: in Lua, PlayerConfigurations[owner] is only readable when p_owner is not None
        effective_civ = p_civ if p_owner is not None else None
        mismatch = (
            (effective_civ is not None and effective_civ != civ)
            or (p_seed is not None and p_seed != seed)
            or (p_turn is not None and p_turn != turn)
            or (p_owner is not None and p_owner != owner)
        )
        latched_invalid = latched_invalid or mismatch
        ok = same_scope(record)
        assert bool(record.invalid) is latched_invalid
        assert ok is (exact and not latched_invalid)


@given(
    lines=st.lists(
        st.one_of(
            st.just(_SCOPE_REFUSAL),
            st.just("ERR:ACTION_SCOPE_NO_SUBMIT|different detail"),
            st.from_regex(r"(OK|ERR|MAYBE):[A-Z][A-Z0-9_]{0,12}(\|[a-z0-9_]{0,10})?", fullmatch=True),
            st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789|_ ", min_size=0, max_size=24).filter(
                lambda s: not s.startswith(("OK:", "ERR:", "MAYBE:"))
            ),
        ),
        min_size=0,
        max_size=8,
    )
)
@settings(max_examples=150, deadline=None)
def test_submission_receipt_uniqueness_and_scope_refusal_isolation(lines):
    """_submission_receipt returns a receipt iff there is exactly one protocol line, and scope refusal must be the sole line."""
    protocol_lines = [line for line in lines if line.startswith(("OK:", "ERR:", "MAYBE:"))]
    receipt = _submission_receipt(lines)

    if len(protocol_lines) != 1:
        assert receipt is None
    elif protocol_lines[0].startswith("ERR:ACTION_SCOPE_NO_SUBMIT"):
        assert receipt == (_SCOPE_REFUSAL if lines == [_SCOPE_REFUSAL] else None)
    else:
        assert receipt == protocol_lines[0]

    # preparation_refusal ALWAYS marks submitted=False and status="not_submitted"
    refusal = preparation_refusal(lines)
    assert refusal.outcome["status"] == "not_submitted"
    assert refusal.outcome["data"]["submitted"] is False
    if receipt is not None and receipt.startswith("ERR:"):
        assert refusal.outcome["code"] == _native_refusal_code(receipt)
    else:
        assert refusal.outcome["code"] == "ACTION_PREPARATION_FAILED"


@given(
    ack=st.booleans(),
    ack_proves=st.booleans(),
    req_id=st.text(alphabet="abcdef0123456789", min_size=4, max_size=16),
    other_id=st.text(alphabet="abcdef0123456789", min_size=4, max_size=16),
    noop=st.booleans(),
    submitted=st.one_of(st.none(), st.booleans()),
    status=st.sampled_from(["confirmed", "unknown", "not_submitted", "blocked"]),
)
@settings(max_examples=120, deadline=None)
def test_ack_proves_submission_and_noop_cli_confirmation_matching(
    ack, ack_proves, req_id, other_id, noop, submitted, status
):
    """Unconfirmed acks with ack_proves_submission=False keep submitted=None; CLI noop matches only exact request_id."""
    evidence = _ActionEvidence(
        "set_policies", "set_policies", (), None, lambda *_: None, ack_proves_submission=ack_proves
    )
    pending = _PendingAction("policies", ("player", 0), "query", acknowledged=ack, evidence=evidence, request_id=req_id)
    assert pending.submitted is (True if (ack and ack_proves) else None)

    receipt = {
        "kind": "action",
        "status": status,
        "data": {"request_id": other_id, "submitted": submitted, "noop": noop},
    }
    expected_match = (
        status == "confirmed"
        and other_id == req_id
        and (submitted is True or (submitted is False and noop is True))
    )
    assert _matches_action_confirmation(receipt, req_id) is expected_match


@given(
    count=st.integers(min_value=2, max_value=5),
    target_idx=st.integers(min_value=0, max_value=4),
    city_id=st.integers(min_value=1, max_value=100),
    currency=st.sampled_from(["GOLD", "FAITH"]),
)
@settings(max_examples=50, deadline=None)
def test_native_witness_binds_only_its_own_journal_dispatch(count, target_idx, city_id, currency):
    """Recording a native purchase witness binds strictly to the tracked journal_id even with identical intents."""
    target_idx = target_idx % count
    args = {"city_id": city_id, "item_type": "unit", "item_name": "UNIT_SCOUT", "yield_type": currency.lower()}
    scope = _ActionScope("CIVILIZATION_SUMERIA", 1, 10, 0)
    witness = NativePurchaseWitness("purchase_item", (city_id, "UNIT", "UNIT_SCOUT", currency), "a" * 32)

    with TemporaryDirectory() as directory:
        journal = RuntimeJournal(Path(directory))
        try:
            journal.claim()
            ids = [journal.record("session", "purchase_item", args) for _ in range(count)]
            chosen = ids[target_idx]
            with track_submission(SubmissionTracker(chosen)):
                journal.record_native_action(witness, "b" * 32, scope)
            for jid in ids:
                if jid == chosen:
                    assert journal.native_action(jid)["request_id"] == "b" * 32
                else:
                    assert journal.native_action(jid) is None
        finally:
            journal.close()
