"""Property-based tests for end-turn readiness, refusals, result contracts, and FireTuner transport.

Bug families covered:
- TurnStatus three-valued readiness and _native_turn_refusal detail-projection & uniqueness (T1, 87deee9b, cc339659)
- Strict v1 ResultText / explicit_outcome / observed_turn / confirmed_advance / command_disposition (R1, 87deee9b, d1bc0497)
- FireTuner context index collision fails before any CMD send and clears cached indices (F1, e2fca1cd)
- FireTuner _locked_execute request-prefix isolation, sentinel filtering, and single-send on ERR: (F1, cc339659)
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

from hypothesis import example, given, settings, strategies as st
import pytest

from fake_tuner import FakeWriter
from civ_api import tuner_client
from civ_api import GameConnection, LuaError
from civ_api import TurnStatus, _TURN_REFUSAL_REASONS, _native_turn_refusal
from civ_api import SENTINEL
from civ_api import command_disposition, confirmed_advance, explicit_outcome, observed_turn


JSON_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-10, max_value=500),
    st.floats(allow_nan=False, allow_infinity=False, min_value=-10, max_value=500),
    st.text(max_size=16),
    st.lists(st.integers(), max_size=3),
    st.dictionaries(st.text(max_size=5), st.integers(), max_size=2),
)


@given(
    active=st.one_of(st.none(), st.booleans()),
    complete=st.one_of(st.none(), st.booleans()),
    processing=st.one_of(st.none(), st.booleans()),
)
@settings(max_examples=50, deadline=None)
def test_turn_status_three_valued_readiness(active, complete, processing):
    """TurnStatus.ready is False on any blocking fact, None on remaining uncertainty, True iff all three confirm ready."""
    status = TurnStatus(local_turn_active=active, local_turn_complete=complete, ui_processing=processing)
    if active is False or complete is False or processing is True:
        assert status.ready is False
    elif None in (active, complete, processing):
        assert status.ready is None
    else:
        assert status.ready is True


@given(
    rows=st.lists(
        st.one_of(
            st.sampled_from(sorted(_TURN_REFUSAL_REASONS)).map(lambda r: f"END_TURN|NOT_SUBMITTED|{r}"),
            st.just("END_TURN|NOT_SUBMITTED|UNKNOWN_INVENTED_REASON"),
            st.just("END_TURN|NOT_SUBMITTED|"),
            st.just("END_TURN|SUBMITTED"),
            st.from_regex(r"END_TURN_DETAIL\|[a-z0-9_=]{1,16}", fullmatch=True),
            st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789|_", min_size=0, max_size=20).filter(
                lambda s: not s.startswith(("END_TURN_DETAIL|", "END_TURN|NOT_SUBMITTED|"))
            ),
        ),
        min_size=0,
        max_size=10,
    )
)
@settings(max_examples=200, deadline=None)
def test_native_turn_refusal_projects_details_and_requires_unique_known_reason(rows):
    """Detail lines never hide extra/conflicting lines; only a unique known NOT_SUBMITTED line is accepted."""
    non_details = [r for r in rows if not r.startswith("END_TURN_DETAIL|")]
    actual = _native_turn_refusal(rows)
    if len(non_details) == 1 and non_details[0].startswith("END_TURN|NOT_SUBMITTED|"):
        reason = non_details[0].removeprefix("END_TURN|NOT_SUBMITTED|")
        expected = reason if reason in _TURN_REFUSAL_REASONS else None
    else:
        expected = None
    assert actual == expected


@given(
    version=JSON_SCALARS,
    kind=JSON_SCALARS,
    status=JSON_SCALARS,
    code=JSON_SCALARS,
    turn=JSON_SCALARS,
    is_error=st.booleans(),
)
@settings(max_examples=200, deadline=None)
def test_observed_turn_strict_envelope_never_falls_back_to_prose(version, kind, status, code, turn, is_error):
    """When structuredContent.outcome exists, malformed or non-int/bool/negative turn NEVER falls back to text."""
    payload = {
        "content": [{"type": "text", "text": "Turn 42 | Sumeria"}],
        "isError": is_error,
        "structuredContent": {
            "outcome": {
                "version": version,
                "kind": kind,
                "status": status,
                "code": code,
                "data": {"turn": turn},
            }
        },
    }
    valid_envelope = (
        type(version) is int
        and version == 1
        and kind in ("query", "action", "protocol")
        and isinstance(status, str)
        and (code is None or isinstance(code, str))
    )
    assert (explicit_outcome(payload) is not None) is valid_envelope

    expected = (
        turn
        if (
            not is_error
            and valid_envelope
            and code is None
            and kind == "query"
            and status == "observed"
            and type(turn) is int
            and turn >= 0
        )
        else None
    )
    assert observed_turn(payload) == expected


@given(
    before=JSON_SCALARS,
    after=JSON_SCALARS,
    kind=st.sampled_from(["action", "query", "protocol", "bad"]),
    status=st.sampled_from(["confirmed", "observed", "unknown", "not_submitted"]),
    code=st.one_of(st.none(), st.just("OUTCOME_UNKNOWN")),
    is_error=st.booleans(),
)
@settings(max_examples=200, deadline=None)
def test_confirmed_advance_requires_strict_monotonic_nonnegative_ints(before, after, kind, status, code, is_error):
    """confirmed_advance accepts strictly 0 <= before < after as true Python ints (no bools/floats) with no fallback."""
    payload = {
        "content": [{"type": "text", "text": "Turn 8 -> 9"}],
        "isError": is_error,
        "structuredContent": {
            "outcome": {
                "version": 1,
                "kind": kind,
                "status": status,
                "code": code,
                "data": {"from_turn": before, "to_turn": after},
            }
        },
    }
    expected = (
        (before, after)
        if (
            not is_error
            and code is None
            and kind == "action"
            and status == "confirmed"
            and type(before) is int
            and type(after) is int
            and 0 <= before < after
        )
        else None
    )
    assert confirmed_advance(payload) == expected


@given(
    readonly=st.booleans(),
    status=st.sampled_from(["confirmed", "observed", "unknown", "not_submitted", "blocked"]),
    submitted_field=st.one_of(st.none(), st.booleans(), st.just("yes"), st.just(1)),
)
@settings(max_examples=100, deadline=None)
def test_command_disposition_never_claims_submitted_on_readonly_or_refusal(readonly, status, submitted_field):
    """Readonly, blocked, and not_submitted dispositions always report submitted=False regardless of data payload."""
    payload = {
        "structuredContent": {
            "outcome": {
                "version": 1,
                "kind": "query" if readonly else "action",
                "status": status,
                "code": "OUTCOME_UNKNOWN" if status == "unknown" else None,
                "data": {"submitted": submitted_field},
            }
        }
    }
    error = {"code": "OUTCOME_UNKNOWN", "message": "Outcome unknown"} if status == "unknown" else None
    disp = command_disposition("unit_action", {}, payload, error, readonly=readonly)
    if readonly or status in {"blocked", "not_submitted"}:
        assert disp["submitted"] is False
    elif type(submitted_field) is bool:
        assert disp["submitted"] is submitted_field
    else:
        assert disp["submitted"] is None


@given(
    entries=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=12),
            st.sampled_from(["GameCore_Tuner", "InGame", "DiplomacyActionView", "WorldCongress", "FrontEnd"]),
        ),
        min_size=1,
        max_size=12,
    )
)
@example(entries=[(0, "InGame"), (1, "InGame")])
@example(entries=[(1, "GameCore_Tuner"), (0, "GameCore_Tuner")])
@example(entries=[(0, "GameCore_Tuner"), (0, "FrontEnd")])
@example(entries=[(0, "InGame"), (0, "InGame"), (1, "FrontEnd"), (2, "FrontEnd")])
@settings(max_examples=100, deadline=None)
def test_firetuner_context_discovery_rejects_index_collisions_before_send(entries):
    """A context index has one name, and each primary game context has at most one index."""
    states = dict(entries)
    raw_states = [value for index, name in entries for value in (str(index), name)]
    primary_indices = {primary: {i for i, name in entries if name == primary}
                       for primary in ("GameCore_Tuner", "InGame")}
    reasons = []
    if len(set(entries)) != len(states):
        reasons.append("conflicting Lua context names")
    reasons.extend(f"ambiguous {name} context" for name, indices in primary_indices.items() if len(indices) > 1)
    conn, writer = GameConnection(), FakeWriter()

    async def scenario():
        with patch.object(tuner_client, "connect", AsyncMock(return_value=(object(), writer))), \
             patch.object(tuner_client, "handshake", AsyncMock(return_value=("Civ6", raw_states))):
            if reasons:
                with pytest.raises(ConnectionError, match="|".join(reasons)):
                    await conn.connect()
                assert writer.closed and not conn.is_connected
                assert conn.lua_states == {}
                assert conn.gamecore_index is None and conn.ingame_index is None
            else:
                await conn.connect()
                assert conn.is_connected and conn.lua_states == states
                assert conn.gamecore_index == next(iter(primary_indices["GameCore_Tuner"]), None)
                assert conn.ingame_index == next(iter(primary_indices["InGame"]), None)
            assert conn.send_attempts == 0 and writer.sent == b""

    asyncio.run(scenario())


@given(
    frames=st.lists(
        st.one_of(
            st.tuples(st.just("own"), st.text(alphabet="abcdef0123456789|_- ", min_size=1, max_size=20)),
            st.tuples(st.just("foreign"), st.text(alphabet="abcdef0123456789|_- ", min_size=1, max_size=20)),
            st.tuples(st.just("sentinel"), st.just(SENTINEL)),
        ),
        min_size=0,
        max_size=10,
    ),
    fail_with_err=st.booleans(),
)
@settings(max_examples=80, deadline=None)
def test_locked_execute_isolates_prefix_and_never_resends(frames, fail_with_err):
    """_locked_execute sends exactly once, collects only matching-prefix OUT payloads in order, and filters SENTINEL."""
    conn = GameConnection()
    conn._reader = object()
    conn._writer = object()
    sent_payloads = []
    tag_holder = []

    async def fake_send(_writer, _tag, payload):
        import re

        sent_payloads.append(payload)
        match = re.search(r"(CIVMCP\|[0-9a-f]+)\|END", payload)
        assert match is not None
        tag_holder.append(match.group(1))

    messages = []

    async def scenario():
        idx = 0

        async def fake_recv(_reader):
            nonlocal idx
            if not messages:
                prefix = tag_holder[0]
                for kind, text in frames:
                    if kind == "own":
                        messages.append(tuner_client.Message(tuner_client.TAG_COMMAND, f"O\x00InGame: {prefix}|OUT|{text}"))
                    elif kind == "foreign":
                        messages.append(tuner_client.Message(tuner_client.TAG_COMMAND, f"O\x00InGame: CIVMCP|other|OUT|{text}"))
                    else:
                        messages.append(tuner_client.Message(tuner_client.TAG_COMMAND, f"O\x00InGame: {prefix}|OUT|{SENTINEL}"))
                if fail_with_err:
                    messages.append(tuner_client.Message(tuner_client.TAG_COMMAND, "ERR:Lua syntax error"))
                else:
                    messages.append(tuner_client.Message(tuner_client.TAG_COMMAND, f"O\x00InGame: {prefix}|END"))
            msg = messages[idx]
            idx += 1
            return msg

        with patch.object(tuner_client, "send_message", fake_send), \
             patch.object(tuner_client, "recv_message", fake_recv):
            if fail_with_err:
                with pytest.raises(LuaError):
                    await conn._locked_execute(1, 'print("hi")', 5.0)
            else:
                out = await conn._locked_execute(1, 'print("hi")', 5.0)
                expected = [text for kind, text in frames if kind == "own"]
                assert out == expected
        assert len(sent_payloads) == 1
        assert conn.send_attempts == 1

    asyncio.run(scenario())
