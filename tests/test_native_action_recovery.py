"""Crash persistence with real purchase builders and the original native Lua state."""

import asyncio
import json
import subprocess
import sys

import pytest

from civ_api import server
from civ_api import GameState
from civ_api import RuntimeJournal
from test_item_purchase_confirmation import PurchaseConn
from test_server import app_of, make_ctx
from test_tile_purchase_confirmation import TileConn


def test_repeating_pending_tile_purchase_leaves_one_recoverable_request(tmp_path, fast_action_confirmation):
    from mcp.types import RequestParams

    conn = TileConn()
    conn.is_connected = True
    conn.lua.execute("deferred=true")

    def controller():
        journal = RuntimeJournal(tmp_path)
        game = GameState(conn)
        game.record_native_action = journal.record_native_action
        return make_ctx(game=game, journal=journal), journal

    async def scenario():
        ctx, journal = controller()
        try:
            client_id = "b" * 32
            ctx.request_context.meta = RequestParams.Meta.model_validate({"civ6/requestId": client_id})
            first = await server.purchase_tile(ctx, 65537, 11, 10)
            original, = journal.requests()
            confirmation_ids = []
            for client_repeat in ("c" * 32, "d" * 32):
                ctx.request_context.meta = RequestParams.Meta.model_validate({"civ6/requestId": client_repeat})
                confirmation_ids.append(client_repeat)
                repeated = await server.purchase_tile(ctx, 65537, 11, 10)
                assert repeated.outcome["data"]["request_id"] == first.outcome["data"]["request_id"]
                assert journal.requests() == [original | {"confirmation_client_request_ids": confirmation_ids}]
            status = json.loads(await server.get_runtime_status(ctx))
            owner, = status["pending_requests"]
            assert owner["client_request_id"] == original["client_request_id"] == client_id
            assert owner["request_id"] == original["action_request_id"] == first.outcome["data"]["request_id"]
            assert owner["confirmation_client_request_ids"] == confirmation_ids
            assert status["supports_client_request_id"] and owner["journal_id"] == original["journal_id"]
        finally:
            journal.close()
        conn.lua.execute("applyPurchase(11);deferred=false")
        ctx, journal = controller()
        try:
            confirmed = await server.probe_runtime_action(ctx, original["journal_id"])
            assert confirmed.outcome["status"] == "confirmed"
            assert journal.delivery()["requests"] == [original | {"confirmation_client_request_ids": confirmation_ids}]
            await server.ack_runtime_result(ctx, confirmed.runtime_receipt)
            assert not journal.requests() and journal.delivery() is None
            assert conn.lua.eval("#submissions") == 1
            assert (await server.purchase_tile(ctx, 65537, 12, 10)).outcome["status"] == "confirmed"
            assert conn.lua.eval("#submissions") == 2
        finally:
            journal.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["tile", "item"])
@pytest.mark.parametrize("fault", [None, "lost_witness", "wrong_token", "wrong_world", "wrong_effect", "native_false",
                                   "other_pending", "replacement_pending", "refused_recovery", pytest.param("identical_pending", id="identical-pending")])
def test_restarted_controller_reads_only_the_original_purchase(tmp_path, kind, fault):
    directory = tmp_path / "runtime"
    conn = TileConn() if kind == "tile" else PurchaseConn()
    conn.is_connected = True
    action, args = ((server.purchase_tile, (65537, 11, 10)) if kind == "tile"
                    else (server.purchase_item, (65537, "UNIT", "UNIT_WARRIOR")))
    current = "_civmcpTilePurchase" if kind == "tile" else "_civmcpItemPurchase"
    if fault == "native_false":
        conn.lua.execute("""local request=CityManager.RequestCommand
            CityManager.RequestCommand=function(...) request(...); return false end""")

    def new_runtime():
        ctx = make_ctx()
        app = app_of(ctx)
        app.game = GameState(conn)
        app.journal = RuntimeJournal(directory)
        app.game.record_native_action = app.journal.record_native_action
        return ctx, app

    async def scenario():
        ctx, prior = new_runtime()
        conn.lose_reply = True
        try:
            assert "OUTCOME_UNKNOWN" in await action(ctx, *args)
            original, = prior.journal.requests()
            witness = prior.journal.native_action(original["journal_id"])
            assert witness["request_id"] == prior.game._actions.view.request_id
            if fault in {"other_pending", "replacement_pending"}:
                prior.journal.record(prior.session_id, "save_game" if fault == "other_pending" else "restart_and_load", {})
            if fault == "identical_pending":
                prior.journal.record(prior.session_id, original["tool"], original["arguments"])
            originals = [dict(row, state="unknown") for row in prior.journal.requests()]
        finally:
            prior.journal.close()
        if fault == "lost_witness":
            conn.lua.execute(f"_{current}=nil")
        elif fault == "wrong_token":
            conn.lua.execute(f"_{current}.token=string.rep('0',32)")
        elif fault == "wrong_world":
            conn.lua.execute("GameConfiguration.GetValue=function() return 98765 end")
        elif fault == "wrong_effect":
            conn.lua.execute("plots[11].owner=-1" if kind == "tile" else "units[262144]=nil")

        ctx, restarted = new_runtime()
        try:
            assert (await action(ctx, *args)).outcome["data"]["submitted"] is False
            assert (await server.probe_runtime_action(ctx, original["journal_id"] + 1)).outcome["status"] == "unknown"
            if fault == "refused_recovery":
                # Empty input is refused before disconnect or any checkpoint/file read.
                refusal = await server.restart_and_load(ctx, "")
                assert refusal.outcome["status"] == "not_submitted"
                assert restarted.journal.delivery() is None
                assert restarted.journal.requests() == [original]
            result = await server.probe_runtime_action(ctx, original["journal_id"])
            assert conn.lua.eval("#submissions") == 1
            if fault not in {None, "other_pending", "identical_pending", "refused_recovery"}:
                assert result.outcome["status"] == "unknown"
                assert restarted.journal.requests() == originals
                assert restarted.journal.delivery() is None
            else:
                assert result.outcome["data"]["probe_submitted"] is False
                assert result.outcome["data"]["request_id"] == witness["request_id"]
                assert result.runtime_receipt == original["journal_id"]
                assert restarted.journal.requests() == originals[1:]
                assert restarted.journal.delivery()["requests"] == [original]
        finally:
            restarted.journal.close()

    asyncio.run(scenario())


_PROCESS = r"""
import asyncio
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from civ_mcp import end_turn, server

directory, phase = Path(sys.argv[1]), sys.argv[2]
kind = sys.argv[3] if len(sys.argv)>3 else "tile"
class Connection:
    is_connected = True
    async def disconnect(self):
        pass
    async def execute_write(self, code):
        print(json.dumps({"lua": code}), flush=True)
        entry = {"tile": "local ok,r,targetCity=pcall",
                 "move": "UnitManager.RequestOperation(unit,UnitOperationTypes.MOVE_TO,",
                 "attack": "if not trackedAttack",
                 "turn": "advance.returned=UI.RequestAction"}[kind]
        if phase == "crash" and entry in ("".join(code.split()) if kind == "move" else code):
            input()  # The parent has executed the submitted Lua, but no Python receipt is consumed.
            os._exit(73)
        return json.loads(input())
    execute_read = execute_write

async def exercise():
    server.runtime_directory = lambda: directory
    server.GameConnection = Connection
    async with server.lifespan(None) as app:
        async def log(*args):
            pass
        app.logger = SimpleNamespace(log_tool_call=log)
        app.game.dismiss_popup = log
        app.game.check_game_over = log
        app.game.capture_turn_snapshot = log
        end_turn._check_blockers = log
        ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))
        if phase == "intent_only":
            # The common journal has committed, but the native witness has not been recorded.
            app.game.record_native_action = lambda *args: os._exit(74)
        if phase == "witness_only":
            def persist_then_exit(*args):
                app.journal.record_native_action(*args)
                os._exit(76)
            app.game.record_native_action = persist_then_exit
        if phase in {"crash", "intent_only", "witness_only", "settled"}:
            if kind=="tile":
                result = await server.purchase_tile(ctx, 65537, 11, 10)
                if phase == "settled":
                    assert result.runtime_receipt == app.journal.delivery()["journal_id"]
                    os._exit(75)
            elif kind=="move":
                await server.unit_action(ctx, 6, "move", 20, 17)
            elif kind=="attack":
                await server.unit_action(ctx, 1245192, "attack", 19, 16)
            else:
                await server._logged(ctx, "end_turn", {}, lambda: app.game._turn_progress.execute(app.game))
            raise AssertionError("Crash injection did not run")
        status = json.loads(await server.get_runtime_status(ctx))
        recovery = status["crash_recovery"]
        if recovery["status"] == "settled":
            receipt_id = recovery["receipt"]["journal_id"]
            assert (await server.purchase_tile(ctx, 65537, 11, 10)).outcome["data"]["submitted"] is False
            assert (await server.ack_runtime_result(ctx, receipt_id + 1)).outcome["status"] == "not_submitted"
            result = await server.ack_runtime_result(ctx, receipt_id)
            assert result.outcome["data"]["acknowledged"] == receipt_id
        else:
            original, = recovery["requests"]
            result = await server.probe_runtime_action(ctx, original["journal_id"])
            if result.outcome["status"] == "unknown":
                assert app.journal.requests() == [dict(original, state="unknown")] and app.journal.delivery() is None
        print(json.dumps(result.outcome), flush=True)

asyncio.run(exercise())
"""


@pytest.mark.parametrize(("kind", "phase"), [
    ("tile", "crash"), ("tile", "intent_only"), ("tile", "witness_only"), ("tile", "settled"),
    ("move", "crash"), ("attack", "crash"), ("turn", "crash"),
])
def test_two_python_processes_keep_one_native_submission(tmp_path, kind, phase):
    if kind == "tile":
        conn = TileConn()
    elif kind == "move":
        from test_move_target_lua import TargetMovementConn

        conn = TargetMovementConn()
        conn.lua.execute("can_target=true;unit.GetOwner=function() return 0 end")
    elif kind == "attack":
        from test_crash_gameplay_effects import attack_connection

        conn = attack_connection()
    else:
        from test_crash_gameplay_effects import turn_connection

        conn = turn_connection()

    tile_sends = []

    def exercise(phase):
        with subprocess.Popen([sys.executable, "-B", "-c", _PROCESS, str(tmp_path), phase, kind],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, encoding="utf-8") as child:
            result = None
            for line in child.stdout:
                row = json.loads(line)
                if "lua" in row:
                    if kind == "tile" and "CityManager.RequestCommand(" in row["lua"]:
                        tile_sends.append(phase)
                    rows = asyncio.run(conn.execute_write(row["lua"]))
                    child.stdin.write(json.dumps(rows) + "\n")
                    child.stdin.flush()
                else:
                    result = row
            assert child.wait(timeout=5) == {"crash": 73, "intent_only": 74, "settled": 75, "witness_only": 76, "read": 0}[phase], child.stderr.read()
            return result

    assert exercise(phase) is None
    result = exercise("read")
    if kind == "tile":
        assert tile_sends == ([] if phase in {"intent_only", "witness_only"} else [phase])
    if phase in {"intent_only", "witness_only"}:
        assert result["status"] == "unknown" and conn.lua.eval("#submissions") == 0
        return
    if phase == "settled":
        assert result["data"]["acknowledged"] == 1
    else:
        assert result["status"] == "confirmed" and result["data"]["probe_submitted"] is False
    if kind == "attack":
        assert len(conn.operations) == 1
    else:
        source = {"tile": "#submissions", "move": "submissions", "turn": "requests"}[kind]
        assert conn.lua.eval(source) == 1
