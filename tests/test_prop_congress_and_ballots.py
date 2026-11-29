"""Property-based tests for World Congress ballot review, review facts, and numeric effect parsing.

Bug families covered:
- Foreign/duplicate ballot rows cannot certify a vote (test_congress_ballot_review.py, working tree)
- Review fact parser rejects foreign tokens, malformed target keys, and duplicate slots (working tree)
- WC_EFFECT requires a matching ACTIVE WC_RULE for the same (token, stage, key) (working tree)
- Numeric effect rows require unique original token, valid metric-object pairing, and strict decimals (working tree)
"""
from __future__ import annotations

from decimal import Decimal
import re

from hypothesis import given, settings, strategies as st

from civ_api import parse_numeric_review
from civ_api import parse_ballot_review, parse_review_facts


TOKENS = st.sampled_from(["tok_a", "tok_b", "foreign_tok"])
STAGES = st.sampled_from(["STAGE1", "STAGE2", "STAGE3"])
KINDS = st.sampled_from(["resolution", "proposal", "other"])
KEYS = st.sampled_from(["101", "202", "RES_A"])


@given(
    valid_tokens=st.sets(st.sampled_from(["tok_a", "tok_b"]), min_size=1, max_size=2),
    rows=st.lists(
        st.tuples(
            TOKENS,
            STAGES,
            KINDS,
            KEYS,
            st.sampled_from(["1", "2", "0", "3", "bad"]),
            st.sampled_from(["1", "2", "5", "0", "-1", "bad"]),
            st.sampled_from(["?", "0", "1", "2", "3", "bad"]),
            st.sampled_from(["?", "0", "1", "2", "5", "-1", "bad"]),
        ),
        min_size=0,
        max_size=12,
    ),
)
@settings(max_examples=150, deadline=None)
def test_parse_ballot_review_rejects_foreign_malformed_and_duplicate_slots(valid_tokens, rows):
    """Only unique, well-typed, own-token ballot rows survive; duplicates or malformed duplicates poison the slot."""
    lines = [
        f"WC_BALLOT|{tok}|{stage}|{kind}|{key}|{opt}|{cnt}|{sopt}|{scnt}"
        for tok, stage, kind, key, opt, cnt, sopt, scnt in rows
    ]
    parsed = parse_ballot_review(lines, valid_tokens)

    # Compute expected slots from specification
    seen_slots: dict[tuple[str, str, str, str], int] = {}
    valid_entries: dict[tuple[str, str, str, str], tuple[tuple[int, int], tuple[int, int] | None]] = {}
    poisoned: set[tuple[str, str, str, str]] = set()

    for tok, stage, kind, key, opt, cnt, sopt, scnt in rows:
        if tok not in valid_tokens or stage not in {"STAGE1", "STAGE2"} or kind not in {"resolution", "proposal"} or not key:
            continue
        slot = (tok, stage, kind, key)
        if slot in seen_slots:
            poisoned.add(slot)
            continue
        seen_slots[slot] = 1
        try:
            o = int(opt)
            c = int(cnt)
            assert 1 <= o <= 2 and 1 <= c <= 2147483647
            if (sopt, scnt) == ("?", "?"):
                obs = None
            else:
                so = int(sopt)
                sc = int(scnt)
                min_o = 0 if kind == "proposal" else 1
                assert min_o <= so <= 2 and 0 <= sc <= 2147483647
                obs = (so, sc)
        except (ValueError, AssertionError):
            poisoned.add(slot)
            continue
        valid_entries[slot] = ((o, c), obs)

    expected_slots = {s: v for s, v in valid_entries.items() if s not in poisoned}
    assert len(parsed) == len(expected_slots)
    for item in parsed:
        # Must match one of the surviving slots and have exact status semantics
        if item.observed is None:
            assert item.status == "UNKNOWN"
        elif item.observed == item.expected:
            assert item.status == "RECORDED"
        else:
            assert item.status == "MISMATCH"


@given(
    valid_tokens=st.sets(st.sampled_from(["tok_a", "tok_b"]), min_size=1, max_size=2),
    rule_active=st.booleans(),
    duplicate_rule=st.booleans(),
    effect_instance=st.sampled_from(["42", "?", "-1", "bad"]),
    effect_token=st.sampled_from(["tok_a", "tok_b", "foreign_tok"]),
    target_val=st.sampled_from(["P:0", "P:63", "P:64", "P:-1", "K:CIV_A", "K:bad!key", "?"]),
    turns_val=st.sampled_from(["30", "1", "0", "-5", "bad"]),
)
@settings(max_examples=150, deadline=None)
def test_parse_review_facts_effect_requires_active_rule_and_valid_target(
    valid_tokens, rule_active, duplicate_rule, effect_instance, effect_token, target_val, turns_val
):
    """WC_EFFECT is emitted iff the exact (token, stage, key) has a unique ACTIVE WC_RULE."""
    lines = []
    rule_line = f"WC_RULE|tok_a|STAGE1|101|2|{target_val}|{turns_val}" if rule_active else "WC_RULE|tok_a|STAGE1|101|?|?|?"
    lines.append(rule_line)
    if duplicate_rule:
        lines.append(rule_line)
    lines.append(f"WC_EFFECT|{effect_token}|STAGE1|101|{effect_instance}")

    facts = parse_review_facts(lines, valid_tokens)
    by_kind = {f.kind: f for f in facts}

    valid_target = bool(re.fullmatch(r"K:[A-Za-z0-9_-]+", target_val)) or (
        target_val.startswith("P:") and target_val[2:].isdigit() and 0 <= int(target_val[2:]) <= 63
    )
    valid_turns = turns_val.isdigit() and int(turns_val) >= 1
    rule_is_active = (
        "tok_a" in valid_tokens
        and not duplicate_rule
        and rule_active
        and valid_target
        and valid_turns
    )
    valid_effect = effect_instance == "?" or (effect_instance.isdigit() and int(effect_instance) >= 0)

    if rule_is_active and effect_token == "tok_a" and valid_effect:
        assert "effect" in by_kind
        assert by_kind["effect"].status == ("UNKNOWN" if effect_instance == "?" else "OBSERVED")
    else:
        assert "effect" not in by_kind


@given(
    valid_tokens=st.sets(st.sampled_from(["tok_a"]), min_size=1, max_size=1),
    token=st.sampled_from(["tok_a", "foreign"]),
    stage=st.sampled_from(["STAGE1", "STAGE2", "BAD"]),
    key=st.sampled_from(["101", "-5", "abc"]),
    metric=st.sampled_from([
        "diplomatic_victory_points",
        "outgoing_trade_capacity",
        "wildcard_slots",
        "city_loyalty_per_turn",
        "great_person_points_per_turn",
        "unknown_metric",
    ]),
    object_id=st.sampled_from([
        "player",
        "cities",
        "city:7",
        "class:GREAT_PERSON_CLASS_SCIENTIST",
        "city:bad",
    ]),
    before=st.sampled_from(["10", "?", "-2.5", "NaN", "inf", "1e999"]),
    after=st.sampled_from(["12", "?", "0.5", "bad"]),
    expected=st.sampled_from(["2", "?", "3.0", "NaN"]),
    duplicate=st.booleans(),
)
@settings(max_examples=200, deadline=None)
def test_parse_numeric_review_enforces_token_pairing_decimal_and_uniqueness(
    valid_tokens, token, stage, key, metric, object_id, before, after, expected, duplicate
):
    """parse_numeric_review rejects foreign tokens, mismatched metric/object pairs, non-decimals, and duplicate slots."""
    line = f"WC_NUMERIC|{token}|{stage}|{key}|{metric}|{object_id}|{before}|{after}|{expected}"
    lines = [line, line] if duplicate else [line]
    facts = parse_numeric_review(lines, valid_tokens)

    dec_re = re.compile(r"-?\d{1,10}(?:\.\d{1,20})?(?:e[+-]\d{1,3})?")
    valid_nums = all(v == "?" or bool(dec_re.fullmatch(v)) for v in (before, after, expected))
    valid_pair = (
        metric in {
            "diplomatic_victory_points",
            "outgoing_trade_capacity",
            "wildcard_slots",
            "city_loyalty_per_turn",
            "great_person_points_per_turn",
        }
        and bool(re.fullmatch(r"(player|cities|city:[0-9]+|class:GREAT_PERSON_CLASS_[A-Z0-9_]+)", object_id))
        and (metric == "city_loyalty_per_turn") == object_id.startswith("cit")
        and (metric == "great_person_points_per_turn") == object_id.startswith("class:")
    )
    should_emit = (
        token in valid_tokens
        and stage in {"STAGE1", "STAGE2"}
        and bool(re.fullmatch(r"-?[0-9]+", key))
        and valid_pair
        and valid_nums
        and not duplicate
    )

    assert len(facts) == (1 if should_emit else 0)
    if should_emit:
        fact = facts[0]
        if "?" in (before, after, expected):
            assert fact.status == "UNKNOWN"
        else:
            delta = Decimal(after) - Decimal(before)
            assert fact.status == ("MATCH" if delta == Decimal(expected) else "MISMATCH")
