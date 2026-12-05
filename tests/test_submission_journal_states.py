"""Persistent request transitions and the zero-send boundary on real SQLite."""
import asyncio
import json
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, patch

from hypothesis import given, settings, strategies as st
import pytest

from civ_api import server, tuner_client
from civ_api import GameState
from civ_api import GameConnection
from civ_api import RuntimeJournal
from civ_api import ResultText
from civ_api import begin_preparation, enter_submission
from test_server import app_of, make_ctx


@pytest.mark.parametrize("damaged", ["null", "{}", '{"journal_id":true}', '{"journal_id":2}'])
def test_damaged_delivery_blocks_dispatch_and_ack(tmp_path, damaged):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(journal=journal)
    app_of(ctx).game = GameState(GameConnection())
    try:
        journal.claim()
        number = journal.record("session", "unit_action", {})
        journal.submitting(number)
        journal.deliver("unit_action", "done", {number})
        with journal._db:
            journal._db.execute("UPDATE delivery SET receipt=?", (damaged,))
        send = AsyncMock(return_value="applied")
        result = asyncio.run(server._logged(ctx, "set_research", {}, send))
        send.assert_not_awaited()
        assert result.outcome["status"] == "not_submitted"
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        assert status["crash_recovery"]["status"] == "unavailable"
        ack = asyncio.run(server.ack_runtime_result(ctx, number))
        assert ack.outcome["status"] == "not_submitted"
        assert journal._db.execute("SELECT receipt FROM delivery").fetchone() == (damaged,)
    finally:
        journal.close()


@pytest.mark.parametrize("failure", ["zero", "sent", "lua-reply", "read-only-preflight", "external"])
def test_error_retains_only_possible_submission(tmp_path, failure):
    journal = RuntimeJournal(tmp_path)
    ctx = make_ctx(journal=journal)
    conn = GameConnection()
    app_of(ctx).game.conn = conn
    conn._reader = object()
    conn._writer = object()

    async def broken():
        if failure == "lua-reply":
            reply = tuner_client.Message(tuner_client.TAG_COMMAND, "ERR:failed after dispatch")
            with patch.object(tuner_client, "send_message", new_callable=AsyncMock) as send, \
                 patch.object(tuner_client, "recv_message", AsyncMock(return_value=reply)):
                try:
                    await conn._locked_execute(7, 'print("CHECK")', 1)
                finally:
                    send.assert_awaited_once()
        if failure == "external":
            enter_submission(external=True)
        if failure in {"read-only-preflight", "sent"}:
            if failure == "read-only-preflight":
                begin_preparation()
            async def send(*args):
                assert conn.send_attempts == 1
                raise OSError("wire unavailable")
            with patch.object(tuner_client, "send_message", send):
                await conn._locked_execute(7, 'print("CHECK")', 1)
        raise ValueError("preflight failed")

    async def corrected():
        return "OK"

    async def scenario():
        result = await server._logged(ctx, "unit_action", {}, broken)
        uncertain = failure in {"sent", "lua-reply", "external"}
        assert (result.outcome["data"]["submitted"] is None) == uncertain
        assert bool(journal.requests()) == uncertain
        if uncertain:
            assert journal.requests()[0]["state"] == "unknown"
            assert (await server._logged(ctx, "unit_action", {}, corrected)).outcome["data"]["submitted"] is False
        else:
            assert result.outcome["status"] == "not_submitted" and journal.delivery() is None
            assert await server._logged(ctx, "unit_action", {}, corrected) == "OK"
            assert journal.acknowledge(journal.delivery()["journal_id"])
        journal.close()
        fresh = RuntimeJournal(tmp_path)
        try:
            fresh_ctx = make_ctx(journal=fresh, game=GameState(GameConnection()))
            status = json.loads(await server.get_runtime_status(fresh_ctx))
            assert bool(status["crash_recovery"]) == uncertain
        finally:
            fresh.close()
    try:
        asyncio.run(scenario())
    finally:
        journal.close()


@given(st.lists(st.sampled_from(["enter", "unknown", "discard", "settle", "ack", "restart"]),
                min_size=1, max_size=24))
@settings(max_examples=100, deadline=None)
def test_transition_sequences_keep_original_until_discard_or_ack(steps):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    result = ResultText("OK", kind="action", status="confirmed", data={"submitted": True})
    with TemporaryDirectory() as directory:
        journal = RuntimeJournal(Path(directory))
        journal.claim()
        number = journal.record("session", "unit_action", {})
        state, own = "recorded", True
        try:
            for step in steps:
                if step == "restart":
                    journal.close()
                    journal.claim()
                    if state in {"recorded", "submitting"}:
                        state = "unknown"
                    own = False
                elif step == "ack":
                    assert journal.acknowledge(number) == (state == "settled")
                    if state == "settled":
                        state = None
                else:
                    valid = {"enter": own and state == "recorded", "unknown": own and state == "submitting",
                             "discard": own and state == "recorded",
                             "settle": state in {"submitting", "unknown"}}[step]
                    def attempt():
                        if step == "settle":
                            journal.deliver("unit_action", result, {number}, probe=not own)
                        else:
                            {"enter": journal.submitting, "unknown": journal.unknown,
                             "discard": journal.discard}[step](number)
                    if valid:
                        attempt()
                        state = {"enter": "submitting", "unknown": "unknown", "discard": None,
                                 "settle": "settled"}[step]
                    else:
                        with pytest.raises(ValueError):
                            attempt()
                with closing(sqlite3.connect(journal.path)) as check:
                    row = check.execute("SELECT state FROM pending WHERE id=?", (number,)).fetchone()
                assert row == ((state,) if state else None)
        finally:
            journal.close()


@pytest.mark.parametrize(("tool", "data", "status"), [
    ("restart_and_load", {"checkpoint_verified": True}, "confirmed"),
    ("restart_run", {"run_restarted": False}, "confirmed"),
    ("restart_run", {"run_restarted": True}, "unknown"),
])
def test_retirement_rejects_mismatched_recovery_evidence(tmp_path, tool, data, status):
    journal = RuntimeJournal(tmp_path)
    try:
        journal.claim()
        original = journal.record("prior", "end_turn", {})
        journal.close()
        journal.claim()
        recovery = journal.record("current", tool, {})
        journal.submitting(recovery)
        requests = journal.requests()
        evidence = ResultText("Recovery", kind="action", status=status, data=data)
        with pytest.raises(ValueError, match="verified result"):
            journal.deliver(tool, evidence, {original, recovery}, retirement_reason="abandoned_run")
        assert journal.requests() == requests
        assert journal.delivery() is None
    finally:
        journal.close()


def test_existing_item_witness_binds_its_dispatch_even_with_a_newer_identical_intent(tmp_path):
    from civ_api import _ActionScope
    from civ_api import NativePurchaseWitness
    from civ_api import SubmissionTracker, track_submission

    journal = RuntimeJournal(tmp_path)
    args = {"city_id": 3, "item_type": "unit", "item_name": "UNIT_SCOUT", "yield_type": "gold"}
    try:
        journal.claim()
        first, second = [journal.record("session", "purchase_item", args) for _ in range(2)]
        witness = NativePurchaseWitness("purchase_item", (3, "UNIT", "UNIT_SCOUT", "GOLD"), "a" * 32)
        scope = _ActionScope("CIVILIZATION_SUMERIA", 1, 41, 0)
        with track_submission(SubmissionTracker(first)):
            journal.record_native_action(witness, "b" * 32, scope)
        assert journal.native_action(first)["request_id"] == "b" * 32
        assert journal.native_action(second) is None
    finally:
        journal.close()


@pytest.mark.parametrize("interrupted", ["recorded", "submitting"])
def test_interrupted_finalization_blocks_next_mutation_in_same_epoch(tmp_path, interrupted):
    journal = RuntimeJournal(tmp_path)
    state = GameState(GameConnection())
    ctx = make_ctx(journal=journal, game=state)
    try:
        async def original_call():
            if interrupted == "submitting":
                enter_submission()
            return "OK"

        with patch.object(journal, "deliver", side_effect=sqlite3.OperationalError("disk full")):
            failure = asyncio.run(server._logged(ctx, "end_turn", {}, original_call))
        assert failure.outcome["data"]["submitted"] is None
        original, = journal.requests()
        assert original["state"] == interrupted
        status = json.loads(asyncio.run(server.get_runtime_status(ctx)))
        assert status["crash_recovery"]["requests"] == [original]
        execute = AsyncMock(return_value="OK")
        blocked = asyncio.run(server._logged(ctx, "unit_action", {}, execute))
        assert blocked.outcome["data"]["blocked_by"] == "runtime_journal"
        execute.assert_not_awaited()
        row, = journal.requests()
        assert row == dict(original, state="unknown")
    finally:
        journal.close()


@given(initial=st.sampled_from(["recorded", "submitting", "unknown"]),
       restart_before=st.booleans(), restart_after=st.booleans(), abandon=st.booleans())
def test_only_unknown_originals_retire_and_survive_ack(initial, restart_before, restart_after, abandon):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as directory:
        journal = RuntimeJournal(Path(directory))
        try:
            journal.claim()
            original = journal.record("old", "end_turn", {})
            if initial != "recorded":
                journal.submitting(original)
            if initial == "unknown":
                journal.unknown(original)
            if restart_before:
                journal.close()
                journal.claim()
            tool, reason, flag = (("restart_run", "abandoned_run", "run_restarted") if abandon else
                                  ("restart_and_load", "verified_checkpoint", "checkpoint_verified"))
            current = journal.record("new", tool, {})
            journal.submitting(current)
            result = ResultText("OK", kind="action", status="confirmed", data={flag: True})
            prior = journal.requests()
            if initial != "unknown" and not restart_before:
                with pytest.raises(ValueError):
                    journal.deliver(tool, result, {original, current}, retirement_reason=reason)
                assert journal.delivery() is None and journal.requests() == prior
                return
            journal.deliver(tool, result, {original, current}, retirement_reason=reason)
            if restart_after:
                journal.close()
                journal.claim()
            assert journal.acknowledge(current)
            with closing(sqlite3.connect(journal.path)) as db:
                assert db.execute("SELECT id, state, retirement_reason FROM pending").fetchall() == [
                    (original, "retired", reason)]
                assert json.loads(db.execute("SELECT receipt FROM retirement WHERE id=?", (current,)).fetchone()[0])["requests"] == prior
        finally:
            journal.close()
