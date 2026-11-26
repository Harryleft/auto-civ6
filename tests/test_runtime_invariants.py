"""Bounded combinations of actual CLI dispatch and offline clock/evidence failures."""

import asyncio
import json
from pathlib import Path

import pytest

from civ_mcp.devtools.turn_timing import TurnTiming
from civ_mcp.game_state import GameState
from test_action_confirmation import Engine, no_dismiss
from test_p1_recovery import command, debug


class MovementEngine(Engine):
    is_connected = True


@pytest.mark.parametrize("fault", ["none", "start_log", "response_file", "result_log", "unknown_file"])
@pytest.mark.parametrize("native_reply", ["confirmed", "pending", "rpc_lost"])
def test_evidence_and_reply_faults_cannot_change_the_original_submission(tmp_path, monkeypatch, fault, native_reply):
    read = (ConnectionError("native receipt unavailable") if native_reply == "pending"
            else ["POS|22|9|moves:1|busy:false"])
    engine = MovementEngine(writes=[["OK:MOVING_TO|22,9|from:22,11"]], reads=[read])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss

    async def scenario():
        session, events = debug(state, tmp_path / "evidence")
        await session.start()
        originals = session.client.call_tool, session.evidence.json, Path.open
        count = 0

        async def call(name, arguments):
            reply = await originals[0](name, arguments)
            if name == "unit_action" and native_reply == "rpc_lost":
                raise TimeoutError("reply lost after the Runtime returned")
            return reply

        def save(name, value):
            if (fault == "response_file" and name.startswith("debug-response-")) or (
                    fault == "unknown_file" and name == "transport-unknown"):
                raise OSError("injected evidence write failure")
            return originals[1](name, value)

        def file(path, mode="r", *args, **kwargs):
            nonlocal count
            if path == session.evidence.path / "debug.jsonl" and mode == "a":
                count += 1
                if (fault == "start_log" and count == 2) or (fault == "result_log" and count == 3):
                    raise OSError("injected journal append failure")
            return originals[2](path, mode, *args, **kwargs)

        monkeypatch.setattr(session.client, "call_tool", call)
        monkeypatch.setattr(session.evidence, "json", save)
        monkeypatch.setattr(Path, "open", file)
        started = len(events)
        await session.execute_command("unit move 0 22 9")
        reply = events[-1]
        has_pending = (await command(session, events, "pending"))["runtime"]["has_pending"]

        if fault == "start_log":
            assert reply["event"] == "command_blocked" and reply["submitted"] is False
            assert reply["code"] == "EVIDENCE_UNAVAILABLE" and not has_pending
            assert len(engine.submissions) == 0
            return

        assert len(engine.submissions) == 1 and events[started + 1]["event"] == "tool_started"
        if native_reply == "rpc_lost":
            assert reply["event"] == "tool_outcome_unknown" and reply["submitted"] is None
            assert not has_pending  # Server has a result; client still lacks the original write reply.
            assert session.transport_unknown["tool"] == "unit_action"
            await session.execute_command("unit move 0 23 9")
            assert events[-1]["code"] == "TRANSPORT_UNRESOLVED"
            assert events[-1]["submitted"] is False and len(engine.submissions) == 1
            if fault == "unknown_file":
                assert reply["evidence_error"]["file"] == "transport-unknown.json"
        else:
            assert reply["event"] == "tool_result"
            assert reply["disposition"]["submitted"] is True
            assert reply["disposition"]["status"] == ("unknown" if has_pending else "confirmed")
            assert has_pending is (native_reply == "pending")
            if fault == "response_file":
                assert reply["evidence_error"]["file"].startswith("debug-response-")
        if fault == "result_log":
            assert reply["event_log_error"]["file"] == "debug.jsonl"

    asyncio.run(scenario())


@pytest.mark.parametrize("fault", ["lost_owners", "duplicate_owners", "invalid_submitted",
                                   "changed_session_bad_pid", "changed_pid_bad_session"])
def test_partial_runtime_corruption_cannot_authorize_a_write(tmp_path, fault):
    engine = MovementEngine(writes=[["OK:MOVING_TO|22,9|from:22,11"]],
                            reads=[["POS|22|9|moves:1|busy:false"]])
    state = GameState(engine)
    state.dismiss_popup = no_dismiss

    async def scenario():
        session, events = debug(state, tmp_path / "evidence")
        await session.start()
        call = session.client.call_tool

        async def malformed(name, arguments):
            reply = await call(name, arguments)
            if name != "get_runtime_status":
                return reply
            value = json.loads(reply.content[0].text)
            if fault == "changed_session_bad_pid":
                value.update(session_id="different", process_id=None)
            elif fault == "changed_pid_bad_session":
                value.update(session_id=None, process_id=value["process_id"] + 1)
            else:
                value["pending"]["action"] = value["has_pending"] = True
                row = {"owner": "action", "next_command": "unit list",
                       "submitted": "true" if fault == "invalid_submitted" else True}
                value["pending_requests"] = {"lost_owners": [], "duplicate_owners": [row, row],
                                             "invalid_submitted": [row]}[fault]
            reply.content[0].text = json.dumps(value)
            return reply

        session.client.call_tool = malformed
        await session.execute_command("unit move 0 22 9")
        identity_changed = fault.startswith("changed_")
        assert events[-1]["code"] == ("SESSION_CHANGED" if identity_changed else "RUNTIME_STATUS_INVALID")
        assert events[-1]["submitted"] is False and engine.submissions == []
        session.client.call_tool = call
        await session.execute_command("unit move 0 22 9")
        if identity_changed:
            assert events[-1]["code"] == "TRANSPORT_UNRESOLVED" and engine.submissions == []
        else:
            assert events[-1]["disposition"]["status"] == "confirmed" and len(engine.submissions) == 1

    asyncio.run(scenario())


def test_growing_timing_history_is_written_incrementally_and_can_be_exported(tmp_path, monkeypatch):
    counts = []
    export = TurnTiming.export

    def measure(timing, directory):
        counts.append(len(timing.commands))
        return export(timing, directory)

    monkeypatch.setattr(TurnTiming, "export", measure)

    async def scenario():
        engine = MovementEngine()
        session, events = debug(GameState(engine), tmp_path / "evidence")
        await session.start()
        for _ in range(95):
            await session.execute_command("help city list")
        assert counts == [1, 2, 4, 8, 16, 32, 64]
        await session.execute_command("timing export")
        assert events[-1]["event"] == "timing_exported" and events[-1]["command_count"] == 95
        assert counts[-1] == 95 and sum(counts) < 3 * 95
        ledger = [json.loads(row) for row in (session.evidence.path / "command-timing.jsonl").read_text().splitlines()]
        snapshot = json.loads((session.evidence.path / "command-timing.json").read_text())["commands"]
        assert len(ledger) == 96 and snapshot == ledger[:95]
        assert engine.submissions == []

    asyncio.run(scenario())
