"""Explicit abandonment through the named CLI, real dispatcher and isolated process/save seams."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.types import CallToolResult, TextContent

from civ_mcp import checkpoints, game_launcher, server
from civ_mcp.devtools.commands import parse_command
from civ_mcp.devtools.debug import DebugSession
from civ_mcp.devtools.evidence import CommandError, Evidence
from civ_mcp.runtime_journal import RuntimeJournal
from test_server import TestSaveTools as SaveTools, app_of, isolated_server


BASELINE = "benchmark_turn_1"


@pytest.fixture
def ready(tmp_path, monkeypatch):
    import subprocess

    def local_git(args, **kwargs):
        assert args[0] == "git"
        return subprocess.CompletedProcess(args, 0, stdout="isolated")
    monkeypatch.setattr(subprocess, "run", local_git)
    ctx, game = SaveTools().prepare_menu_load()
    app = app_of(ctx)
    app.journal = RuntimeJournal(tmp_path / "runtime")
    app.journal.claim()
    filename = BASELINE + ".Civ6Save"
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "saves" / filename
    (tmp_path / filename).write_bytes(fixture.read_bytes())
    conn = game.conn
    conn.is_connected = True
    conn.identity = ("sumeria", 719665280)
    conn.overview_turn = 1
    conn.reconnect_states = [0]
    read, write = conn.execute_read, conn.execute_write

    async def read_turn(query, timeout=None):
        if "TURN_STATE|" in query:
            return ["TURN_STATE|1|1|1", *conn.world_rows(1)]
        return await read(query, timeout)

    async def write_turn(query, timeout=None):
        if "TURN_UI_READY|" in query:
            return ["TURN_UI_READY|1|1|0|1|0|1", *conn.world_rows(1)]
        return await write(query, timeout)

    conn.execute_read, conn.execute_write = read_turn, write_turn
    calls = []
    async def stop():
        calls.append("stop")
        return game_launcher.ProcessResult(True, "stopped")
    async def start():
        calls.append("start")
        return game_launcher.ProcessResult(True, "started")
    monkeypatch.setattr(game_launcher, "stop_game", stop)
    monkeypatch.setattr(game_launcher, "start_game", start)
    try:
        yield ctx, app, calls
    finally:
        app.journal.close()


def pending(app, token):
    request = app.journal.record(app.session_id, "unit_action", {"unit_id": 7, "action": "skip"}, token)
    app.journal.submitting(request)
    app.journal.unknown(request)
    return request


class Client:
    def __init__(self, ctx):
        self.ctx = ctx
        self.calls = []

    async def list_tools(self):
        return SimpleNamespace(tools=await server.mcp.list_tools(), model_dump=lambda **_: {})

    async def call_tool(self, name, arguments, meta=None):
        self.calls.append(name)
        self.ctx.request_context.meta = SimpleNamespace(**(meta or {}))
        tool = server.mcp._tool_manager.get_tool(name)
        result = await tool.run(arguments, context=self.ctx)
        if isinstance(result, CallToolResult):
            return result
        return CallToolResult(content=[TextContent(type="text", text=result)])


def test_restart_run_requires_explicit_intent_and_retains_every_abandoned_request(ready, tmp_path):
    ctx, app, calls = ready
    marker = checkpoints.current_run()
    assert checkpoints.verified_checkpoint("MySave").run_id == marker.run_id
    token = "3" * 32
    request = pending(app, token)
    client = Client(ctx)
    events = []
    cli = DebugSession(client, Evidence(Path.cwd(), ["isolated"], str(tmp_path / "evidence")),
                       {"tool_calls": 0}, events.append, False)

    async def scenario():
        await cli.start()
        cli.transport_unknown = {"tool": "unit_action", "arguments": {"unit_id": 7, "action": "skip"},
                                 "client_request_id": token, "request_sequence": 1}
        await cli.command("game restart-run " + BASELINE)
        assert events[-1]["event"] == "dry_run"
        assert not calls and "restart_run" not in client.calls
        assert checkpoints.current_run() == marker and len(app.journal.requests()) == 1
        assert (await server.restart_run(ctx, BASELINE, False)).outcome["status"] == "not_submitted"
        assert app.journal.delivery() is None

        await cli.command("game restart-run " + BASELINE + " --execute")
        assert calls == ["stop", "start"] and len(app.game.conn.load_calls) == 1
        assert cli.transport_unknown is None
        assert app.journal.requests() == [] and app.journal.delivery() is None
        proof = json.loads((cli.evidence.path / "transport-recovered.json").read_text())
        assert proof["lost_write"]["client_request_id"] == token
        receipt = proof["runtime_receipt"]
        assert receipt["retirement_reason"] == "abandoned_run" and not receipt["checkpoint_recovery"]
        assert receipt["outcome"]["data"]["run_restarted"] is True
        old, new = receipt["requests"]
        assert old["journal_id"] == request and old["arguments"] == {"unit_id": 7, "action": "skip"}
        assert new["tool"] == "restart_run" and new["arguments"]["baseline"] == BASELINE
        assert app.journal._db.execute("SELECT state, retirement_reason FROM pending WHERE id=?", (request,)).fetchone() == ("retired", "abandoned_run")
        archived, = app.journal._db.execute("SELECT receipt FROM retirement WHERE id=?", (receipt["journal_id"],)).fetchone()
        assert json.loads(archived) == receipt
        run = checkpoints.current_run()
        assert run.run_id == receipt["outcome"]["data"]["run_id"] and run.run_id != marker.run_id
        assert run.identity == ("sumeria", 719665280) and checkpoints.verified_checkpoint("MySave") is None

    asyncio.run(scenario())


def test_failed_restart_run_preserves_marker_and_unknown_original(ready):
    ctx, app, calls = ready
    request = pending(app, "4" * 32)
    before = checkpoints.current_run()
    app.game.conn.identity = ("rome", 4242)
    result = asyncio.run(server.restart_run(ctx, BASELINE, True))
    assert "OUTCOME_UNKNOWN" in result
    assert checkpoints.current_run() == before and checkpoints.expected_checkpoint("MySave") is not None
    assert [row["journal_id"] for row in app.journal.requests()][0] == request
    assert app.journal.delivery() is None and app.game.replacement_pending
    assert calls == ["stop", "start"] and len(app.game.conn.load_calls) == 1


def test_existing_delivery_must_be_retained_before_restart(ready, tmp_path):
    ctx, app, calls = ready
    number = app.journal.record(app.session_id, "unit_action", {"unit_id": 7, "action": "skip"})
    app.journal.submitting(number)
    app.journal.deliver("unit_action", "confirmed", {number})
    before = app.journal.delivery()
    cli = DebugSession(Client(ctx), Evidence(Path.cwd(), ["isolated"], str(tmp_path / "evidence")),
                       {"tool_calls": 0}, lambda event: None, False)

    async def scenario():
        await cli.start()
        with pytest.raises(CommandError, match="Deliver the previous terminal result"):
            await cli.command("game restart-run " + BASELINE + " --execute")
        assert (await server.restart_run(ctx, BASELINE, True)).outcome["data"]["submitted"] is False
        assert app.journal.delivery() == before and calls == []
        await cli.command(f"pending --ack {number}")
        await cli.command("game restart-run " + BASELINE + " --execute")
        assert calls == ["stop", "start"]

    asyncio.run(scenario())


def test_restart_run_rejects_checkpoint_as_baseline(ready):
    ctx, app, calls = ready
    result = asyncio.run(server.restart_run(ctx, "MySave", True))
    assert result.outcome["status"] == "not_submitted" and app.game.conn.disconnect_calls == 0 and not calls
    assert parse_command("game restart-run MySave").dry_run


@pytest.mark.parametrize("same_run", [True, False])
def test_recover_rejects_both_originals_before_touching_unknown_owner(ready, same_run):
    ctx, app, calls = ready
    assert checkpoints.begin_baseline_run(BASELINE if same_run else "benchmark_gold_tun_1") is None
    run = checkpoints.current_run()
    original_id = pending(app, "5" * 32)
    original = app.journal.requests()
    result = asyncio.run(server.restart_and_load(ctx, BASELINE))
    assert result.outcome["status"] == "not_submitted" and "game restart-run" in result
    assert calls == [] and app.game.conn.disconnect_calls == 0 and not app.game.conn.load_calls
    assert app.journal.requests() == original and original[0]["journal_id"] == original_id
    assert app.journal.delivery() is None
    assert checkpoints.current_run() == run


def test_lost_restart_reply_reconciles_both_intents_without_another_restart(ready, tmp_path):
    ctx, app, calls = ready
    token = "e" * 32
    pending(app, token)
    class LostRestart(Client):
        async def call_tool(self, name, arguments, meta=None):
            response = await super().call_tool(name, arguments, meta)
            if name == "restart_run":
                raise ConnectionError("reply lost after verified restart")
            return response
    client = LostRestart(ctx)
    cli = DebugSession(client, Evidence(Path.cwd(), ["isolated"], str(tmp_path / "evidence")),
                       {"tool_calls": 0}, lambda event: None, False)
    async def scenario():
        await cli.start()
        cli.transport_unknown = {"tool": "unit_action", "arguments": {"unit_id": 7, "action": "skip"},
                                 "client_request_id": token}
        await cli.command("game restart-run " + BASELINE + " --execute")
        assert cli.transport_unknown["abandonment"]["client_request_id"]
        with pytest.raises(CommandError, match="unknown"):
            await cli.command("game restart-run " + BASELINE + " --execute")
        await cli.command("pending")
        assert cli.transport_unknown is None and app.journal.delivery() is None
        assert calls == ["stop", "start"] and client.calls.count("restart_run") == 1
    asyncio.run(scenario())
