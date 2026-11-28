"""Replay event ordering and evidence loss through the named CLI commands."""

import asyncio
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from lupa.lua51 import LuaRuntime
from mcp.types import CallToolResult, TextContent
import pytest

from civ_mcp import checkpoints, game_launcher, game_lifecycle, server
from civ_mcp.devtools.debug import DebugSession
from civ_mcp.devtools.evidence import Evidence
from civ_mcp.game_state import GameState
from test_end_turn import GameStateConn, clock
from test_server import make_ctx
from test_terminal_boundary_lua import SaveBoundaryConn, save_environment


class LocalRuntime:
    """Use MCP's registered entry points and schema without opening a socket."""

    def __init__(self, state):
        self.ctx = make_ctx(game=state)

    async def list_tools(self):
        return SimpleNamespace(
            tools=await server.mcp.list_tools(),
            model_dump=lambda **kwargs: {},
        )

    async def call_tool(self, name, arguments):
        tool = server.mcp._tool_manager.get_tool(name)
        reply = await tool.run(arguments, context=self.ctx)
        if isinstance(reply, CallToolResult):
            return reply
        return CallToolResult(content=[TextContent(type="text", text=reply)])


def debug(state, directory):
    evidence = Evidence(Path.cwd(), ["p1-offline"], str(directory))
    events = []
    return DebugSession(LocalRuntime(state), evidence, {"tool_calls": 0}, events.append, False), events


async def command(cli, events, text):
    start = len(events)
    await cli.execute_command(text)
    return next(event for event in events[start:] if event["event"] in {"tool_result", "pending"})


class PopupAfterTurn(GameStateConn):
    is_connected = True
    lua_states = {42: "TechCivicCompletedPopup"}

    def __init__(self, failure):
        super().__init__()
        self.popup = LuaRuntime()
        self.ingame = LuaRuntime()
        self.rows = []
        self.failure = failure
        for runtime in (self.popup, self.ingame):
            runtime.globals().print = self.rows.append
        self.popup.globals().hide_after_callback = failure != "still_visible"
        self.popup.execute("""
visible, closes = true, 0
function OnClose()
    closes = closes + 1
    if hide_after_callback then visible = false end
end
ContextPtr = {
    GetID = function() return "TechCivicCompletedPopup" end,
    IsHidden = function() return not visible end
}
""")
        self.ingame.execute("""
Game = {GetLocalPlayer = function() return 0 end}
NotificationManager = {GetList = function() return {} end}
EndTurnBlockingTypes = {}
InterfaceModeTypes = {CINEMATIC = 2}
UI = {GetInterfaceMode = function() return 1 end}
ContextPtr = {LookUpControl = function() return nil end}
""")

    def native(self, runtime, source):
        self.rows.clear()
        runtime.execute(source)
        return [row for row in self.rows if row != "---END---"]

    async def execute_write(self, source, **kwargs):
        if "INFORMATION_POPUPS" in source:
            return (["INFORMATION_POPUPS|VISIBLE|TechCivicCompletedPopup"]
                    if self.requests and self.popup.globals().visible else []) + ["INFORMATION_POPUPS|DONE"]
        if "DIPLOMACY_VIEW_PRESENT" in source or "POPUP_RECEIPT_READ" in source:
            return self.native(self.ingame, source)
        return await super().execute_write(source)

    async def execute_in_state(self, index, source, **kwargs):
        assert index == 42
        if "POPUP_RECEIPT_READ" in source:
            if self.failure == "read_unavailable":
                raise TimeoutError("receipt query reply lost")
            return self.native(self.popup, source)
        self.native(self.popup, source)
        raise TimeoutError("native Close reply lost after callback entry")


@pytest.mark.parametrize("failure", ["reply_only", "still_visible", "read_unavailable"])
def test_turn_and_popup_follow_reported_commands_without_resubmitting(
        tmp_path, monkeypatch, clock, failure):
    connection = PopupAfterTurn(failure)
    state = GameState(connection)

    async def no_crash_dialogs():
        return []

    monkeypatch.setattr(game_launcher, "dismiss_crash_dialogs", no_crash_dialogs)

    async def scenario():
        cli, events = debug(state, tmp_path / "evidence")
        await cli.start()
        turn = await command(cli, events, "turn end")
        assert turn["disposition"]["submitted"] is True and turn["disposition"]["next_command"] == "popup dismiss"
        lost = await command(cli, events, turn["disposition"]["next_command"])
        pending = await command(cli, events, "pending")
        popup, advance = pending["runtime"]["pending_requests"]
        assert popup["owner"] == "popup" and advance["owner"] == "turn" and advance["submitted"] is True
        assert pending["next_command"] == "popup dismiss"
        assert lost["disposition"]["submitted"] is None and lost["disposition"]["next_command"] == pending["next_command"]
        phase = await command(cli, events, "turn status")
        assert phase["disposition"]["next_command"] == pending["next_command"]
        resolved = await command(cli, events, phase["disposition"]["next_command"])
        assert resolved["disposition"]["submitted"] is False
        assert len(connection.requests) == connection.popup.globals().closes == 1
        if failure != "reply_only":
            assert resolved["disposition"]["next_command"] == "save list"
            assert resolved["disposition"]["status"] == "pending"
            data = resolved["result"]["structuredContent"]["outcome"]["data"]
            assert data["original_submitted"] is (True if failure == "still_visible" else None)
            assert state.popup_pending and state.turn_pending
            return

        receipt = resolved["result"]["structuredContent"]["outcome"]["data"]["popup_confirmation"]
        assert receipt == {"request_id": popup["request_id"], "context": "TechCivicCompletedPopup",
                           "status": "closed", "submitted": True}
        assert not state.popup_pending and state.turn_pending
        assert resolved["disposition"]["next_command"] == "turn end"
        advance = await command(cli, events, resolved["disposition"]["next_command"])
        data = advance["result"]["structuredContent"]["outcome"]["data"]
        assert advance["disposition"]["status"] == "confirmed"
        assert data["submitted"] is True and (data["from_turn"], data["to_turn"]) == (50, 51)
        assert len(connection.requests) == connection.popup.globals().closes == 1
        assert not (await command(cli, events, "pending"))["runtime"]["has_pending"]

    asyncio.run(scenario())


def test_lost_ingame_batch_receipt_confirms_generic_popup_without_closing_again(tmp_path):
    connection = PopupAfterTurn("reply_only")
    connection.ingame.execute("""
closes, hidden = 0, false
local popup = {
    IsHidden = function() return hidden end,
    SetHide = function(_, value) closes = closes + 1; hidden = value end
}
ContextPtr.LookUpControl = function(_, path)
    if path == "/InGame/GenericPopup" then return popup end
end
""")
    execute = connection.execute_write

    async def lose_batch_reply(source, **kwargs):
        reply = await execute(source, **kwargs)
        if "DIPLOMACY_VIEW_PRESENT" in source:
            raise TimeoutError("InGame popup batch reply lost after completion")
        return reply

    connection.execute_write = lose_batch_reply

    async def scenario():
        cli, events = debug(GameState(connection), tmp_path / "evidence")
        await cli.start()
        failed = await command(cli, events, "popup dismiss")
        assert failed["disposition"]["submitted"] is None
        recovered = await command(cli, events, failed["disposition"]["next_command"])
        assert recovered["disposition"]["submitted"] is False
        original = recovered["result"]["structuredContent"]["outcome"]["data"]["popup_confirmation"]
        assert original["context"] == "InGame" and original["submitted"] is True
        assert connection.ingame.globals().closes == 1
        assert not (await command(cli, events, "pending"))["runtime"]["has_pending"]

    asyncio.run(scenario())


def checkpoint_in_new_process(directory, name):
    code = """import json, sys
from pathlib import Path
from civ_mcp import checkpoints, game_launcher
directory = Path(sys.argv[1])
game_launcher.SINGLE_SAVE_DIR = directory
checkpoints.CHECKPOINT_DIR = directory / "metadata"
print(json.dumps(checkpoints.expected_checkpoint(sys.argv[2])))
"""
    return json.loads(subprocess.check_output(
        [sys.executable, "-c", code, str(directory), name], text=True, timeout=15))


@pytest.mark.parametrize("fault", ["metadata_failure", "no_completion", "lost_native_reply"])
def test_overwrite_fault_across_process_restart_and_recovery_cli(
        save_environment, monkeypatch, fault):
    metadata_failure = fault == "metadata_failure"
    connection = SaveBoundaryConn(save_environment)
    connection.is_connected = True
    connection.lua.execute("winner=nil")
    state = GameState(connection)
    safe_name = "safe checkpoint"
    load_attempts = []

    async def disconnect():
        return None

    async def process_changed():
        return SimpleNamespace(confirmed=True, message="fixture process transition")

    async def in_menu(conn):
        return True

    async def load_from_menu(conn, name, *, verify_target):
        assert verify_target()
        load_attempts.append(name)
        return game_lifecycle.NativeTransition("submitted", "fixture menu submitted")

    async def ready_turn(state):
        return 244, True

    async def reconnect():
        return None

    async def overview(**kwargs):
        return await GameState.get_game_overview(state)

    connection.disconnect = disconnect
    connection.reconnect = reconnect
    connection.lua_states = {1: "MainMenu", 2: "InGame", 3: "GameCore"}
    connection.gamecore_index, connection.ingame_index = 3, 2
    monkeypatch.setattr(state, "get_game_overview", overview)
    monkeypatch.setattr(game_launcher, "stop_game", process_changed)
    monkeypatch.setattr(game_launcher, "start_game", process_changed)
    monkeypatch.setattr(game_lifecycle, "is_in_frontend", in_menu)
    monkeypatch.setattr(game_lifecycle, "load_save_from_frontend_result", load_from_menu)
    monkeypatch.setattr("civ_mcp.end_turn.read_turn_state", ready_turn)

    async def scenario():
        cli, events = debug(state, save_environment / "evidence")
        await cli.start()
        for filename in ("checkpoint", safe_name):
            initial = await command(cli, events, f'save create "{filename}"')
            assert initial["result"]["content"][0]["text"].startswith("Saved:")
        assert checkpoint_in_new_process(save_environment, "checkpoint") == ["sumeria", 719665280, 244]
        preserved = (save_environment / "checkpoint.Civ6Save").read_bytes()
        connection.lua.execute("finish_save=false")
        if fault == "lost_native_reply":
            native_write = connection.execute_write

            async def lose_reply(source, **kwargs):
                reply = await native_write(source, **kwargs)
                if "Network.SaveGame(gf)" in source:
                    raise TimeoutError("native save reply lost after entry")
                return reply

            connection.execute_write = lose_reply

        if metadata_failure:
            real_unlink = Path.unlink

            def denied(path, *args, **kwargs):
                if path.parent == checkpoints.CHECKPOINT_DIR:
                    raise PermissionError("cannot remove old registration")
                return real_unlink(path, *args, **kwargs)

            monkeypatch.setattr(Path, "unlink", denied)
        overwrite = await command(cli, events, "save create checkpoint")
        result = overwrite["disposition"]
        count = connection.lua.globals().save_requests
        fresh = checkpoint_in_new_process(save_environment, "checkpoint")
        assert count == (2 if metadata_failure else 3)
        assert fresh == (["sumeria", 719665280, 244] if metadata_failure else None)
        assert result["next_command"] == "save list"
        submitted = {"metadata_failure": False, "no_completion": True, "lost_native_reply": None}[fault]
        assert result["submitted"] is submitted
        assert result["status"] == ("not_submitted" if metadata_failure else "unknown")
        assert (save_environment / "checkpoint.Civ6Save").read_bytes() == preserved
        listing = await command(cli, events, result["next_command"])
        available = listing["result"]["structuredContent"]["outcome"]["data"]["verified_checkpoints"]
        if metadata_failure:
            assert load_attempts == [] and "checkpoint" in available
            assert not state.save_pending
            monkeypatch.setattr(Path, "unlink", real_unlink)
            connection.lua.execute("finish_save=true")
            retry = await command(cli, events, "save create checkpoint")
            assert retry["disposition"]["status"] == "confirmed" and retry["disposition"]["submitted"] is True
            assert connection.lua.globals().save_requests == count + 1
        else:
            assert available == [safe_name]
            pending = await command(cli, events, "pending")
            attempted, = pending["runtime"]["pending_requests"]
            assert attempted["name"] == "checkpoint" and attempted["submitted"] is submitted
            assert state.save_pending and load_attempts == []
            refused = await command(cli, events, "game recover checkpoint")
            assert "UNREGISTERED_CHECKPOINT" in refused["result"]["content"][0]["text"]
            assert load_attempts == []
            recover = listing["disposition"]["next_command"]
            assert recover == "game recover 'safe checkpoint'"
            loaded = await command(cli, events, recover)
            assert "Loaded safe checkpoint: sumeria, seed 719665280, turn 244" in loaded["result"]["content"][0]["text"]
            assert load_attempts == [safe_name] and connection.lua.globals().save_requests == count
            assert not (await command(cli, events, "pending"))["runtime"]["has_pending"]

    asyncio.run(scenario())
