import asyncio
import json
import logging
import os
import re
import sqlite3
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from typing import Annotated, Any, AsyncIterator, Awaitable, Callable, Literal, Optional
from uuid import uuid4

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field
from civ_mcp import knowledge
from civ_mcp import lua as lq
from civ_mcp import narrate as nr
from civ_mcp.submission import SubmissionTracker, audited_observation, track_submission
from civ_mcp.actions import bind_live_action
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.gate import Gate
from civ_mcp.game_state import GameState
from civ_mcp.logger import GameLogger
from civ_mcp.snapshot import pending_facts, pending_requests, read_snapshot
from civ_mcp.results import JournaledText, ResultText, query_result, result_tool
from civ_mcp.runtime_journal import RuntimeJournal, unresolved_without_owner, runtime_directory
from civ_mcp.native_action_recovery import NativePurchaseWitness, confirm_original_purchase
from civ_mcp.crash_effects import confirm_original_effect
from civ_mcp.operations import operation, tool_annotations, validate_arguments

log = logging.getLogger(__name__)

EntityId = Annotated[int, Field(ge=0, strict=True)]


@dataclass
class AppContext:
    game: GameState
    logger: GameLogger
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    session_id: str = field(default_factory=lambda: uuid4().hex)
    journal: RuntimeJournal | None = None


@asynccontextmanager
async def lifespan(server: FastMCP) -> AsyncIterator[AppContext]:
    conn = GameConnection()
    journal = RuntimeJournal(runtime_directory())
    try:
        game = GameState(conn)
        game.record_native_action = journal.record_native_action
        yield AppContext(game=game, logger=GameLogger(), journal=journal)
    finally:
        try:
            await conn.disconnect()
        finally:
            journal.close()


mcp = FastMCP(
    "Civilization VI",
    instructions="Internal Runtime for civ6 CLI; AI clients use the CLI as their only operation entrypoint. Keep one foreground civ6 debug session and use named commands. Read state overview before actions, knowledge search/show for uncertain rules, and pending for unresolved requests. Static knowledge does not establish current eligibility. A lost response may mean an action already ran; retain the original owner and confirm without replay. Save reload is a normal swap; game recover is explicit full-process recovery to a current-run checkpoint. Only explicit task authorization may abandon the run with game restart-run BASELINE --execute. Direct MCP registration and arbitrary Lua are not normal gameplay interfaces.",
    lifespan=lifespan,
)


def _get_game(ctx: Context) -> GameState:
    return ctx.request_context.lifespan_context.game


def _param_summary(params: dict[str, Any]) -> str:
    if not params:
        return ""
    parts = []
    for k, v in params.items():
        s = str(v)
        if len(s) > 40:
            s = s[:37] + "..."
        parts.append(f"{k}={s}")
    return " ".join(parts)


def _result_summary(result: str) -> str:
    line = result.split("\n", 1)[0].strip()
    return line[:120] + "..." if len(line) > 120 else line


READ_TIMEOUT_SECONDS = 45.0


def _is_read_tool(tool_name: str) -> bool:
    return operation(tool_name).bounded_read


async def _bounded_read(tool_name: str, fn: Callable[[], Awaitable[str]]) -> str:
    try:
        async with asyncio.timeout(READ_TIMEOUT_SECONDS):
            return await fn()
    except TimeoutError:
        return ResultText(
            f"ERR:TOOL_TIMEOUT|{tool_name} exceeded the {READ_TIMEOUT_SECONDS:.0f}s read budget; "
            "the query did not return complete data. No new game action was submitted. "
            "Run pending, then turn status if the game is paused or waiting, before retrying the query.",
            kind="query", status="unknown", code="TOOL_TIMEOUT",
            data={"submitted": False, "next_command": "pending"},
        )


def _journal_error(message: str, *, submitted: bool | None) -> ResultText:
    return ResultText(f"ERR:OUTCOME_UNKNOWN|{message}", kind="action",
                      status="not_submitted" if submitted is False else "unknown", code="OUTCOME_UNKNOWN",
                      data={"submitted": submitted, "blocked_by": "runtime_journal", "next_command": "pending"})


def _uncertain_result(result: str) -> bool:
    if isinstance(result, ResultText):
        outcome = result.outcome
        if outcome["kind"] == "action" and outcome["data"].get("submitted") is False:
            return False
        confirmation = outcome["data"].get("action_confirmation")
        if (isinstance(confirmation, dict) and confirmation.get("status") == "confirmed"
                and confirmation.get("data", {}).get("request_id")
                and (confirmation["data"].get("submitted") is True or confirmation["data"].get("noop") is True)):
            return False
        return outcome["status"] in {"pending", "unknown"} or (
            outcome["status"] == "error" and outcome["data"].get("submitted") is None)
    return result.startswith(("ERR:OUTCOME_UNKNOWN", "Error: OUTCOME_UNKNOWN"))


def _client_request_id(ctx: Context) -> str | None:
    meta = getattr(ctx.request_context, "meta", None)
    value = getattr(meta, "civ6/requestId", None)
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) else None


def _pending_purchase_record(app: AppContext, records: list[dict], tool_name: str, params: dict) -> dict | None:
    if tool_name not in {"purchase_tile", "purchase_item"} or app.game.pending_action_tool != tool_name:
        return None
    action = app.game.pending_recovery_facts["action"]
    for row in records:
        if (row["tool"] == tool_name and row["session_id"] == app.session_id
                and row.get("action_request_id") == action["request_id"]):
            witness = NativePurchaseWitness.decode(app.journal.native_action(row["journal_id"]))
            return row if witness.command_matches(tool_name, params) else None
    return None


def _owner_ids(game) -> set[int]:
    ids = getattr(game, "owned_journal_ids", None)
    return ids if isinstance(ids, set) else set()


def _zero_submission(tracker: SubmissionTracker, before: int | None, conn) -> bool:
    if tracker.external:
        return False
    if tracker.state == "not_entered" and tracker.audited:
        return True
    return type(before) is int and conn.send_attempts == before


def _finish_request(app, tool: str, result: str, tracker: SubmissionTracker, before: int | None,
                    client_id: str | None) -> str:
    journal = app.journal
    current = tracker.journal_id
    outcome = result.outcome if isinstance(result, ResultText) else {}
    data = outcome.get("data", {})
    zero_submission = (current is not None and not tracker.continued and data.get("submitted") is not True
                      and _zero_submission(tracker, before, app.game.conn))
    if zero_submission and _uncertain_result(result) and current in _owner_ids(app.game):
        app.game.release_unsubmitted(current)
    owners = _owner_ids(app.game)
    completed = tracker.completed - owners
    reason = None
    if outcome.get("status") == "confirmed":
        if tool == "restart_and_load" and data.get("checkpoint_verified") is True:
            reason = "verified_checkpoint"
        elif tool == "restart_run" and data.get("run_restarted") is True:
            reason = "abandoned_run"
    if reason and current is not None:
        completed = {row["journal_id"] for row in journal.requests()}
    elif current is not None:
        if current in owners:
            if tracker.state == "not_entered":
                tracker.enter()
            journal.unknown(current)
        elif tracker.state == "not_entered" and (tracker.continued or (owners and client_id is None)):
            journal.discard(current)
        elif (client_id is None and tool in {"restart_and_load", "restart_run"}
              and tracker.state == "not_entered" and data.get("submitted") is False
              and any(row["journal_id"] != current for row in journal.requests())):
            journal.discard(current)
        elif _uncertain_result(result):
            completed.discard(current)
            if zero_submission:
                journal.discard(current, zero_sends=tracker.state == "entered")
                result = ResultText(str(result), kind="action", status="not_submitted", code="NOT_SUBMITTED",
                                    data={"submitted": False})
            else:
                if tracker.state == "not_entered":
                    tracker.enter()
                journal.unknown(current)
        else:
            completed.add(current)
    if completed:
        receipt = journal.deliver(tool, result, completed, retirement_reason=reason,
                                  discard_id=current if tracker.state == "not_entered" else None)
        if not isinstance(result, ResultText):
            result = JournaledText(result)
        result.runtime_receipt = receipt
    return result


async def _logged(
    ctx: Context,
    tool_name: str,
    params: dict[str, Any],
    fn: Callable[..., Awaitable[str]],
    *, pass_journal_id: bool = False, validation_error: str | None = None, confirmations: list[str] | None = None,
) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        start = time.monotonic()
        capability = operation(tool_name)
        journal = app.journal if capability.game_io and validation_error is None else None
        recover = tool_name in {"restart_and_load", "restart_run"}
        journal_id = None
        client_id = None
        purchase_record = None
        if journal is not None:
            try:
                app.game.conn.controller_epoch = journal.claim()
                records = journal.requests_before_dispatch()
                detached = unresolved_without_owner(records, journal.epoch, _owner_ids(app.game))
                if not capability.readonly and journal.delivery() is not None:
                    return _journal_error("A previous result is awaiting delivery. Inspect pending.", submitted=False)
                if detached and not capability.readonly and not recover:
                    return _journal_error(
                        "An earlier request has no live owner. Inspect pending and use explicit verified checkpoint recovery.",
                        submitted=False)
                if not capability.readonly:
                    client_id = _client_request_id(ctx)
                    purchase_record = _pending_purchase_record(app, records, tool_name, params)
                    if purchase_record is None:
                        journal_id = journal.record(app.session_id, tool_name, params, client_id)
                    elif client_id is not None:
                        journal.bind_confirmation(purchase_record, client_id)
            except (OSError, sqlite3.Error, ValueError) as exc:
                return _journal_error(f"Runtime request journal unavailable: {exc}", submitted=False)

        async def execute_call() -> str:
            if purchase_record is not None:
                return await app.game.confirm_pending_action()
            if pass_journal_id:
                return await fn(journal_id)
            if _is_read_tool(tool_name):
                return await _bounded_read(tool_name, fn)
            if journal_id is None or client_id is None:
                return await fn()

            def bind(action_tool: str, request_id: str) -> None:
                if action_tool == tool_name:
                    journal.bind_action_request(journal_id, request_id)

            context = bind_live_action.set(bind)
            try:
                return await fn()
            finally:
                bind_live_action.reset(context)

        async def dispatch():
            if validation_error is not None:
                return ResultText(validation_error, kind="action", status="not_submitted", code="INVALID_TOOL_ARGUMENT",
                                  data={"submitted": False})
            if not capability.game_io:
                return await fn()
            with audited_observation():
                blocked = await Gate(app.game).check(tool_name, params)
            if blocked:
                return blocked
            return await execute_call()

        tracker = SubmissionTracker(journal_id, journal.submitting if journal is not None else None)
        sends_before = getattr(app.game.conn, "send_attempts", None) if journal_id is not None else None
        try:
            with track_submission(tracker):
                result = await dispatch()
        except (LuaError, ValueError, OSError, IndexError, TypeError) as exc:
            if capability.readonly and isinstance(exc, (IndexError, TypeError)) and confirmations is None:
                raise
            result = ResultText(f"Error: {exc}", kind="query" if capability.readonly else "action",
                                status="error", code="TOOL_REPORTED_ERROR",
                                data={"submitted": False if capability.readonly else None, "next_command": "pending"})
        except BaseException:
            if journal_id is not None:
                if not tracker.continued and _zero_submission(tracker, sends_before, app.game.conn):
                    if journal_id in _owner_ids(app.game):
                        app.game.release_unsubmitted(journal_id)
                    journal.discard(journal_id, zero_sends=tracker.state == "entered")
                else:
                    if tracker.state == "not_entered":
                        tracker.enter()
                    journal.unknown(journal_id)
            raise
        if confirmations:
            confirmation = confirmations[0]
            receipt = (confirmation.outcome if isinstance(confirmation, ResultText)
                       else {"kind": "action", "status": "confirmed"})
            data = {"submitted": False, "action_confirmation": {**receipt, "message": str(confirmation)}}
            message = result + "\n\nAction confirmation: " + confirmation
            if isinstance(result, ResultText):
                outcome = result.outcome
                result = ResultText(message, kind=outcome["kind"], status=outcome["status"],
                                    code=outcome["code"], data={**outcome["data"], **data})
            else:
                result = ResultText(message, kind="query", status="observed", data=data)
        if journal is not None:
            try:
                result = _finish_request(app, tool_name, result, tracker, sends_before, client_id)
            except (OSError, sqlite3.Error, ValueError) as exc:
                return _journal_error(f"Runtime request finalization failed: {exc}", submitted=None)
        ms = int((time.monotonic() - start) * 1000)
        log.info("%s(%s) %dms: %s", tool_name, _param_summary(params), ms, _result_summary(result))
        try:
            await app.logger.log_tool_call(tool_name, params, result, ms)
        except OSError:
            log.warning("Local action log could not be written", exc_info=True)
        return result


@result_tool(mcp, annotations=tool_annotations("get_runtime_status"))
async def get_runtime_status(ctx: Context) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        game = app.game
        pending = pending_facts(game)
        owners = pending_requests(game, pending)
        confirmation = getattr(game, "last_action_confirmation", None)
        crash_recovery = None
        if app.journal is not None:
            try:
                records = app.journal.requests()
                for owner in owners:
                    if owner["owner"] == "action" and owner.get("request_id"):
                        row = next((r for r in records if r["session_id"] == app.session_id
                                    and r.get("action_request_id") == owner["request_id"]), None)
                        if row is not None:
                            owner["journal_id"] = row["journal_id"]
                            for field in ("client_request_id", "confirmation_client_request_ids"):
                                if field in row:
                                    owner[field] = row[field]
                for owner in owners:
                    row = next((r for r in records if r["journal_id"] == owner.get("journal_id")), None)
                    if row is not None:
                        owner["state"] = row["state"]
                detached = unresolved_without_owner(records, app.journal.epoch, _owner_ids(game))
                if detached:
                    candidate = next((row for row in detached if row["tool"] in {"purchase_tile", "purchase_item", "end_turn", "city_attack"}
                                      or (row["tool"] == "unit_action"
                                          and str(row["arguments"].get("action")).lower() in {"move", "attack"})), None)
                    crash_recovery = {"status": "pending", "requests": detached, "submitted": None,
                                      "next_command": f"pending --probe {candidate['journal_id']}" if candidate else "save list"}
                delivery = app.journal.delivery()
                if delivery is not None:
                    crash_recovery = {"status": "settled", "receipt": delivery,
                                      "next_command": f"pending --ack {delivery['journal_id']}"}
            except (OSError, sqlite3.Error, ValueError) as exc:
                crash_recovery = {"status": "unavailable", "error": str(exc), "next_command": "pending"}
        return json.dumps({
            "schema_version": 1, "session_id": app.session_id, "process_id": os.getpid(),
            "connected": game.conn.is_connected, "pending": pending,
            "action": {"summary": game.pending_action_summary, "tool": game.pending_action_tool,
                       "entity": game.pending_action_entity},
            "has_pending": any(pending.values()), "pending_requests": owners,
            "supports_client_request_id": app.journal is not None,
            "last_action_confirmation": confirmation if isinstance(confirmation, dict) else None,
            "crash_recovery": crash_recovery,
            "scope": "server_memory",
        }, ensure_ascii=False)


@result_tool(mcp, annotations=tool_annotations("ack_runtime_result"))
async def ack_runtime_result(ctx: Context, receipt_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        if app.journal is not None:
            try:
                app.game.conn.controller_epoch = app.journal.claim()
                if app.journal.acknowledge(receipt_id):
                    return query_result({"status": "observed", "acknowledged": receipt_id})
            except (OSError, sqlite3.Error) as exc:
                return _journal_error(f"Could not acknowledge the Runtime result: {exc}", submitted=False)
        return _journal_error("No settled Runtime result matches this receipt.", submitted=False)


_REPLACEMENT_TOOLS = {"load_save", "load_game_save", "reload_game_save", "kill_game", "return_to_main_menu",
                      "launch_game", "load_save_from_menu", "restart_and_load", "restart_run"}


@result_tool(mcp, annotations=tool_annotations("probe_runtime_action"))
async def probe_runtime_action(ctx: Context, journal_id: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]) -> str:
    app = ctx.request_context.lifespan_context
    async with app.lock:
        journal = app.journal
        if journal is not None:
            try:
                app.game.conn.controller_epoch = journal.claim()
                records = journal.requests()
                original = next((row for row in records if row["journal_id"] == journal_id), None)
                if (original is not None and original["controller_epoch"] != journal.epoch
                        and journal.delivery() is None and not any(pending_facts(app.game).values())
                        and not any(row["tool"] in _REPLACEMENT_TOOLS for row in records)):
                    witness = journal.native_action(journal_id)
                    if witness is not None:
                        if original["tool"] in {"purchase_tile", "purchase_item"}:
                            result = await confirm_original_purchase(app.game.conn, witness, original)
                        else:
                            result = await confirm_original_effect(app.game, witness, original)
                        if result is not None:
                            result.runtime_receipt = journal.settle_request(original, result)
                            return result
            except (OSError, LuaError, sqlite3.Error, ValueError, TypeError, KeyError):
                pass
        return _journal_error("No conclusive native evidence for the original action; its outcome remains unknown.",
                              submitted=None)


def _tool(name: str):
    return result_tool(mcp, annotations=tool_annotations(name))


async def _json_read(
    ctx: Context, name: str, params: dict[str, Any], fn: Callable[[], Awaitable[dict[str, Any]]],
    *, exc_types: tuple[type[BaseException], ...] = (LuaError, OSError, ValueError, TimeoutError),
    extra: dict[str, Any] | None = None,
) -> str:
    async def read():
        try:
            return query_result(await fn())
        except exc_types as exc:
            return query_result({"schema_version": 1, **(extra or {}), "status": "unknown", "error": f"{type(exc).__name__}: {exc}"})
    return await _logged(ctx, name, params, read)


async def _narrate_tool(
    ctx: Context, name: str, params: dict[str, Any], fn: Callable[[], Awaitable[Any]],
    narrator: Callable[..., str], *narrate_args: Any, str_err: bool = False,
) -> str:
    async def run():
        res = await fn()
        if str_err and isinstance(res, str):
            return f"Error: {res}"
        return narrator(res, *narrate_args)
    return await _logged(ctx, name, params, run)


@_tool("get_game_snapshot")
async def get_game_snapshot(ctx: Context) -> str:
    return await _json_read(ctx, "get_game_snapshot", {}, lambda: read_snapshot(_get_game(ctx)), extra={"scope": "current_player"})


@_tool("get_decision_context")
async def get_decision_context(
    ctx: Context, include: list[Literal["research", "diplomacy", "trade"]] | None = None,
    city_ids: list[EntityId] | None = None, view: Literal["brief", "compact", "structured"] = "brief",
) -> str:
    return await _json_read(
        ctx, "get_decision_context", {"include": include, "city_ids": city_ids, "view": view},
        lambda: _get_game(ctx).get_decision_context(include or (), city_ids or (), view),
    )


@_tool("get_city_yields")
async def get_city_yields(ctx: Context, city_id: EntityId | None = None, view: Literal["brief", "structured", "evidence"] = "brief") -> str:
    return await _json_read(
        ctx, "get_city_yields", {"city_id": city_id, "view": view},
        lambda: _get_game(ctx).get_city_yields(city_id, view),
        exc_types=(LuaError, OSError, ValueError, KeyError, IndexError, TimeoutError),
    )


@_tool("get_city_growth")
async def get_city_growth(ctx: Context, city_id: EntityId | None = None, view: Literal["brief", "structured", "evidence"] = "brief") -> str:
    return await _json_read(
        ctx, "get_city_growth", {"city_id": city_id, "view": view},
        lambda: _get_game(ctx).get_city_growth(city_id, view),
        exc_types=(LuaError, OSError, ValueError, KeyError, TimeoutError),
    )


@_tool("get_city_workforce")
async def get_city_workforce(ctx: Context, city_id: EntityId, view: Literal["brief", "structured", "evidence"] = "brief") -> str:
    return await _json_read(
        ctx, "get_city_workforce", {"city_id": city_id, "view": view},
        lambda: _get_game(ctx).get_city_workforce(city_id, view),
        exc_types=(LuaError, OSError, ValueError, KeyError, TimeoutError),
    )


@result_tool(mcp, annotations=tool_annotations("search_knowledge"))
async def search_knowledge(
    ctx: Context,
    query: Annotated[str, Field(min_length=1)],
    topic: Optional[knowledge.KnowledgeTopic] = None,
    limit: Annotated[int, Field(ge=1, le=20, strict=True)] = 5,
    view: knowledge.KnowledgeSearchView = 'evidence',
) -> str:
    return await _logged(ctx, "search_knowledge", {"query": query, "topic": topic, "limit": limit, "view": view},
                         lambda: knowledge.search(query, topic, limit, view))


@result_tool(mcp, annotations=tool_annotations("search_research"))
async def search_research(ctx: Context, kind: str, query: str = "", filters: Optional[list[str]] = None,
                          match: str = "any", limit: int = 20, offset: int = 0) -> str:
    params = dict(kind=kind, query=query, filters=filters, match=match, limit=limit, offset=offset)
    return await _logged(ctx, "search_research", params, lambda: knowledge.research(**params))


@result_tool(mcp, annotations=tool_annotations("get_knowledge"))
async def get_knowledge(
    ctx: Context,
    entry_id: Annotated[str, Field(min_length=1)],
    level: knowledge.KnowledgeLevel = 'summary',
) -> str:
    return await _logged(ctx, "get_knowledge", {"entry_id": entry_id, "level": level},
                         lambda: knowledge.get(entry_id, level))


@result_tool(mcp, annotations=tool_annotations("get_public_report"))
async def get_public_report(ctx: Context, section: str, target_player: Annotated[int, Field(ge=-1, strict=True)] = -1,
                            limit: int = 50, offset: int = 0, since_turn: int = 0,
                            search_kind: str = "resource", query: str = "", include_rules: bool = False,
                            view: Literal['brief','structured'] = 'structured') -> str:
    params = dict(section=section, target_player=target_player, limit=limit, offset=offset,
                  since_turn=since_turn, search_kind=search_kind, query=query)
    async def run():
        if view=='brief'and section!='map-search':
            return json.dumps(dict(status='error',error='brief view is available only for map-search; use structured for other reports'))
        result = await _get_game(ctx).get_public_report(**params)
        if include_rules and section == "encountered" and result.get("data"):
            for civilization in result["data"].get("civilizations", []):
                civilization["cached_rules"] = {key: json.loads(await knowledge.get(civilization[key], "rule"))
                                                  for key in ("civilization", "leader") if civilization.get(key)}
                for key, rule in civilization["cached_rules"].items():
                    if rule.get("status") == "error":
                        result["status"] = "partial"
                        result.setdefault("unknown_fields", []).append("cached_rules." + civilization[key])
        if view=='brief':
            from civ_mcp.resource_search import brief
            result=brief(result,search_kind=search_kind,query=query,limit=limit,offset=offset)
        if result["status"] == "unknown":
            from civ_mcp.devtools.commands import public_report_retry_command
            result.update(section=section, submitted=False,
                          next_command=public_report_retry_command(**params, view=view))
        return query_result(result)
    return await _logged(ctx, "get_public_report", params | {"include_rules": include_rules,"view":view}, run)


@result_tool(mcp, annotations=tool_annotations("get_game_overview"))
async def get_game_overview(ctx: Context) -> str:
    gs = _get_game(ctx)

    async def _run():
        await gs.get_game_identity()
        ov = await gs.get_game_overview()
        text = nr.narrate_overview(ov)
        gameover = await gs.check_game_over()
        if gameover is not None:
            text += f"\n\nGAME OVER: {'DEFEAT' if gameover.is_defeat else 'VICTORY'} — {gameover.winner_name}, {gameover.victory_type}"
        return ResultText(text, kind="query", status="observed", data={"turn": ov.turn})

    return await _logged(ctx, "get_game_overview", {}, _run)


@result_tool(mcp, annotations=tool_annotations("get_combat_preview"))
async def get_combat_preview(ctx: Context, unit_id: EntityId, target_x: int, target_y: int) -> str:
    gs = _get_game(ctx)
    return await _logged(ctx, "get_combat_preview",
                         {"unit_id": unit_id, "target_x": target_x, "target_y": target_y},
                         lambda: gs.get_combat_preview(unit_id, target_x, target_y))


@result_tool(mcp, annotations=tool_annotations("get_units"))
async def get_units(ctx: Context) -> str:
    gs = _get_game(ctx)
    confirmations: list[str] = []

    async def _run():
        units = await gs.get_units(on_confirmation=confirmations.append)
        try:
            threats = await gs.get_threat_scan()
        except Exception:
            threats = None
        trade_status = None
        try:
            trade_status = await gs.get_trade_routes()
        except Exception:
            pass
        text = nr.narrate_units(units, threats, trade_status)
        return text

    return await _logged(ctx, "get_units", {}, _run, confirmations=confirmations)


@result_tool(mcp, annotations=tool_annotations("get_unit_formations"))
async def get_unit_formations(ctx: Context, unit_id: EntityId) -> str:
    async def run():
        return json.dumps(await _get_game(ctx).get_unit_formations(unit_id), ensure_ascii=False)
    return await _logged(ctx, "get_unit_formations", {"unit_id": unit_id}, run)


@result_tool(mcp, annotations=tool_annotations("set_unit_formation"))
async def set_unit_formation(ctx: Context, unit_id: EntityId, action: str,
                             target_unit_id: EntityId | None = None) -> str:
    params = {"unit_id": unit_id, "action": action, "target_unit_id": target_unit_id}
    return await _logged(ctx, "set_unit_formation", params,
                         lambda: _get_game(ctx).change_unit_formation(**params))


@result_tool(mcp, annotations=tool_annotations("get_spies"))
async def get_spies(ctx: Context) -> str:
    gs = _get_game(ctx)

    async def _run():
        spies = await gs.get_spies()
        return nr.narrate_spies(spies)

    return await _logged(ctx, "get_spies", {}, _run)


@result_tool(mcp, annotations=tool_annotations("spy_action"))
async def spy_action(
    ctx: Context,
    unit_id: EntityId,
    action: str,
    target_x: int,
    target_y: int,
) -> str:
    gs = _get_game(ctx)
    params = {
        "unit_id": unit_id,
        "action": action,
        "target_x": target_x,
        "target_y": target_y,
    }

    async def _run():
        if action.lower().startswith("escape:"):
            return await gs.spy_escape(unit_id, action.split(":", 1)[1].strip().upper())
        if action.lower() == "travel":
            return await gs.spy_travel(unit_id, target_x, target_y)
        return await gs.spy_mission(unit_id, action.upper(), target_x, target_y)

    issues = validate_arguments("spy_action", params)
    result = await _logged(ctx, "spy_action", params, _run,
                           validation_error="Error: " + issues[0]["message"] if issues else None)
    return result


@result_tool(mcp, annotations=tool_annotations("get_cities"))
async def get_cities(ctx: Context) -> str:
    gs = _get_game(ctx)
    confirmations: list[str] = []

    async def _run():
        observation = await gs.observe_cities(on_confirmation=confirmations.append)
        cities, distances = observation.value
        if observation.complete:
            return nr.narrate_cities(cities, distances)
        status = "partial" if cities else "unknown"
        problems = "; ".join(observation.problems)
        details = "\n\n" + nr.narrate_cities(cities, distances) if cities else ""
        return ResultText(f"City list {status}: {problems}. No new game action was submitted. Run city list to recheck."
                          + details, kind="query", status=status, code="CITY_LIST_INCOMPLETE",
                          data={"submitted": False, "next_command": "city list", "problems": list(observation.problems),
                                "observed_city_ids": [city.city_id for city in cities]})

    return await _logged(ctx, "get_cities", {}, _run, confirmations=confirmations)


@result_tool(mcp, annotations=tool_annotations("get_city_production"))
async def get_city_production(ctx: Context, city_id: EntityId,
                              item_type: Literal['UNIT', 'BUILDING'] | None = None,
                              item_name: str | None = None,
                              view: Literal['brief','structured'] = 'brief') -> str:
    gs = _get_game(ctx)

    async def _run():
        if item_type is not None or item_name is not None:
            options = await gs.list_city_production(city_id, item_type, item_name)
        else:
            options = await gs.list_city_production(city_id)
        if view=='structured':
            return json.dumps(dict(schema_version=1,city_id=city_id,options=[asdict(o)for o in options],
                scope='native current cost/progress/turns; static base cost separate; quotes are observations, not submissions'),ensure_ascii=False,allow_nan=False)
        return nr.narrate_city_production(options)

    params = {"city_id": city_id, "item_type": item_type, "item_name": item_name, "view": view}
    issues = validate_arguments("get_city_production", params)
    return await _logged(ctx, "get_city_production", params, _run,
                         validation_error=issues[0]["message"] if issues else None)


@result_tool(mcp, annotations=tool_annotations("get_map_area"))
async def get_map_area(
    ctx: Context, center_x: int, center_y: int, radius: int = 2
) -> str:
    radius = max(1, min(radius, 4))
    gs = _get_game(ctx)

    async def _run():
        tiles = await gs.get_map_area(center_x, center_y, radius)
        return nr.narrate_map(tiles)

    result = await _logged(
        ctx,
        "get_map_area",
        {"center_x": center_x, "center_y": center_y, "radius": radius},
        _run,
    )
    return result


@_tool("get_settle_advisor")
async def get_settle_advisor(ctx: Context, unit_id: EntityId) -> str:
    return await _logged(ctx, "get_settle_advisor", {"unit_id": unit_id}, lambda: _get_game(ctx).get_settle_advisor(unit_id))


@_tool("get_pathing_estimate")
async def get_pathing_estimate(ctx: Context, unit_id: EntityId, target_x: int, target_y: int) -> str:
    return await _narrate_tool(
        ctx, "get_pathing_estimate", {"unit_id": unit_id, "target_x": target_x, "target_y": target_y},
        lambda: _get_game(ctx).get_pathing_estimate(unit_id % 65536, target_x, target_y), nr.narrate_pathing_estimate,
    )


@_tool("get_global_settle_advisor")
async def get_global_settle_advisor(ctx: Context,
    limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 20,
    offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    center_x: Annotated[int, Field(strict=True)] | None = None,
    center_y: Annotated[int, Field(strict=True)] | None = None,
    radius: Annotated[int, Field(ge=0, le=20, strict=True)] | None = None,
) -> str:
    async def _run():
        region = {} if all(v is None for v in (center_x, center_y, radius)) else dict(center_x=center_x, center_y=center_y, radius=radius)
        candidates = await _get_game(ctx).get_global_settle_scan(**region)
        page, total = candidates[offset:offset + limit], len(candidates)
        return json.dumps(dict(
            schema_version=1, total=total, shown=len(page), offset=offset, limit=limit,
            omitted=total - len(page), truncated=offset + len(page) < total,
            next_offset=offset + len(page) if offset + len(page) < total else None,
            scope=region or 'revealed terrain possibilities; ownership may be unknown',
            scope_note='Current dynamic yields/resources require visibility; incomplete coverage has observed subtotals, not complete yields.',
            order='map scan order; unranked',
            report=nr.narrate_settle_candidates(page) if page else 'No candidates in this page; inspect total and offset.',
        ), ensure_ascii=False)
    return await _logged(ctx, "get_global_settle_advisor", dict(limit=limit, offset=offset, center_x=center_x, center_y=center_y, radius=radius), _run)


@_tool("get_builder_tasks")
async def get_builder_tasks(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_builder_tasks", {}, _get_game(ctx).get_builder_tasks, nr.narrate_builder_tasks)


@_tool("get_empire_resources")
async def get_empire_resources(ctx: Context) -> str:
    async def _run():
        stockpiles, owned, nearby, luxuries, known = await _get_game(ctx).get_empire_resources()
        return nr.narrate_empire_resources(stockpiles, owned, nearby, luxuries, visibility_known=known)
    return await _logged(ctx, "get_empire_resources", {}, _run)


@_tool("get_strategic_map")
async def get_strategic_map(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_strategic_map", {}, _get_game(ctx).get_strategic_map, nr.narrate_strategic_map)


@_tool("get_diplomacy")
async def get_diplomacy(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_diplomacy", {}, _get_game(ctx).get_diplomacy, nr.narrate_diplomacy)


@_tool("get_tech_civics")
async def get_tech_civics(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_tech_civics", {}, _get_game(ctx).get_tech_civics, nr.narrate_tech_civics)


@_tool("get_pending_trades")
async def get_pending_trades(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_pending_trades", {}, _get_game(ctx).get_pending_deals, nr.narrate_pending_deals)


@_tool("get_policies")
async def get_policies(ctx: Context, policy_type: Annotated[str, Field(pattern=r"^POLICY_[A-Z0-9_]+$")] | None = None) -> str:
    gs = _get_game(ctx)
    return await _narrate_tool(ctx, "get_policies", {}, gs.get_policies if policy_type is None else lambda: gs.get_policies(policy_type), nr.narrate_policies)


@_tool("get_notifications")
async def get_notifications(ctx: Context) -> str:
    async def read():
        observation = await _get_game(ctx).observe_notifications()
        if observation.complete:
            return nr.narrate_notifications(observation.value)
        status = "partial" if observation.value else "unknown"
        problems = "; ".join(observation.problems)
        details = "\n\n" + nr.narrate_notifications(observation.value) if observation.value else ""
        return ResultText(
            f"Notifications {status}: {problems}. No new game action was submitted. Run notifications show to recheck." + details,
            kind="query", status=status, code="NOTIFICATIONS_INCOMPLETE",
            data={"submitted": False, "next_command": "notifications show", "problems": list(observation.problems)},
        )
    return await _logged(ctx, "get_notifications", {}, read)


@_tool("get_pending_diplomacy")
async def get_pending_diplomacy(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_pending_diplomacy", {}, _get_game(ctx).get_diplomacy_sessions, nr.narrate_diplomacy_sessions)


@_tool("get_governors")
async def get_governors(ctx: Context, include_ineligible: bool = False) -> str:
    gs = _get_game(ctx)
    return await _narrate_tool(
        ctx, "get_governors", {"include_ineligible": True} if include_ineligible else {},
        gs.get_governors if not include_ineligible else lambda: gs.get_governors(include_ineligible=True), nr.narrate_governors,
    )


@_tool("appoint_governor")
async def appoint_governor(ctx: Context, governor_type: str) -> str:
    return await _logged(ctx, "appoint_governor", {"governor_type": governor_type}, lambda: _get_game(ctx).appoint_governor(governor_type))


@_tool("assign_governor")
async def assign_governor(
    ctx: Context, governor_type: str, city_id: EntityId,
    target_owner: Annotated[int, Field(ge=0, le=63, strict=True)] | None = None,
) -> str:
    return await _logged(
        ctx, "assign_governor", {"governor_type": governor_type, "city_id": city_id, "target_owner": target_owner},
        lambda: _get_game(ctx).assign_governor(governor_type, city_id, target_owner=target_owner),
    )


@_tool("promote_governor")
async def promote_governor(ctx: Context, governor_type: str, promotion_type: str) -> str:
    return await _logged(ctx, "promote_governor", {"governor_type": governor_type, "promotion_type": promotion_type}, lambda: _get_game(ctx).promote_governor(governor_type, promotion_type))


@_tool("get_unit_promotions")
async def get_unit_promotions(ctx: Context, unit_id: EntityId) -> str:
    return await _narrate_tool(ctx, "get_unit_promotions", {"unit_id": unit_id}, lambda: _get_game(ctx).get_unit_promotions(unit_id), nr.narrate_unit_promotions)


@_tool("promote_unit")
async def promote_unit(ctx: Context, unit_id: EntityId, promotion_type: str) -> str:
    return await _logged(ctx, "promote_unit", {"unit_id": unit_id, "promotion_type": promotion_type}, lambda: _get_game(ctx).promote_unit(unit_id, promotion_type))


@_tool("get_city_states")
async def get_city_states(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_city_states", {}, _get_game(ctx).get_city_states, nr.narrate_city_states)


@_tool("send_envoy")
async def send_envoy(ctx: Context, player_id: EntityId) -> str:
    return await _logged(ctx, "send_envoy", {"player_id": player_id}, lambda: _get_game(ctx).send_envoy(player_id))


@_tool("get_pantheon_beliefs")
async def get_pantheon_beliefs(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_pantheon_beliefs", {}, _get_game(ctx).get_pantheon_status, nr.narrate_pantheon_status)


@_tool("choose_pantheon")
async def choose_pantheon(ctx: Context, belief_type: str) -> str:
    return await _logged(ctx, "choose_pantheon", {"belief_type": belief_type}, lambda: _get_game(ctx).choose_pantheon(belief_type))


@_tool("get_religion_beliefs")
async def get_religion_beliefs(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_religion_beliefs", {}, _get_game(ctx).get_religion_founding_status, nr.narrate_religion_founding_status)


@_tool("found_religion")
async def found_religion(ctx: Context, religion_type: str, follower_belief: str, founder_belief: str) -> str:
    return await _logged(
        ctx, "found_religion", {"religion_type": religion_type, "follower_belief": follower_belief, "founder_belief": founder_belief},
        lambda: _get_game(ctx).found_religion(religion_type, follower_belief, founder_belief),
    )


@_tool("upgrade_unit")
async def upgrade_unit(ctx: Context, unit_id: EntityId) -> str:
    return await _logged(ctx, "upgrade_unit", {"unit_id": unit_id}, lambda: _get_game(ctx).upgrade_unit(unit_id))


@_tool("get_dedications")
async def get_dedications(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_dedications", {}, _get_game(ctx).get_dedications, nr.narrate_dedications)


@_tool("choose_dedication")
async def choose_dedication(ctx: Context, dedication_index: EntityId) -> str:
    return await _logged(ctx, "choose_dedication", {"dedication_index": dedication_index}, lambda: _get_game(ctx).choose_dedication(dedication_index))


@_tool("get_trade_options")
async def get_trade_options(ctx: Context, other_player_id: EntityId) -> str:
    return await _narrate_tool(ctx, "get_trade_options", {"other_player_id": other_player_id}, lambda: _get_game(ctx).get_deal_options(other_player_id), nr.narrate_deal_options)


@result_tool(mcp, annotations=tool_annotations("respond_to_trade"))
async def respond_to_trade(ctx: Context, other_player_id: EntityId, accept: bool, expected_fingerprint: str | None = None) -> str:
    gs = _get_game(ctx)
    params = {"other_player_id": other_player_id, "accept": accept, "expected_fingerprint": expected_fingerprint}
    issues = validate_arguments("respond_to_trade", params)
    return await _logged(
        ctx, "respond_to_trade", params,
        lambda: gs.respond_to_deal(other_player_id, accept, expected_fingerprint),
        validation_error=issues[0]["message"] if issues else None,
    )


@result_tool(mcp, annotations=tool_annotations("negotiate_incoming_trade"))
async def negotiate_incoming_trade(
    ctx: Context,
    other_player_id: EntityId,
    expected_fingerprint: str,
    our_gold: int | None = None,
    their_gold: int | None = None,
    our_gpt: int | None = None,
    their_gpt: int | None = None,
    mode: str = "inspect",
) -> str:
    gs = _get_game(ctx)
    params = {"other_player_id": other_player_id, "expected_fingerprint": expected_fingerprint,
              "our_gold": our_gold, "their_gold": their_gold, "our_gpt": our_gpt,
              "their_gpt": their_gpt, "mode": mode}
    return await _logged(
        ctx, "negotiate_incoming_trade", params,
        lambda: gs.negotiate_incoming_trade(other_player_id, expected_fingerprint,
                                            our_gold=our_gold, their_gold=their_gold,
                                            our_gpt=our_gpt, their_gpt=their_gpt, mode=mode),
    )


@result_tool(mcp, annotations=tool_annotations("propose_trade"))
async def propose_trade(
    ctx: Context,
    other_player_id: EntityId,
    offer_gold: int = 0,
    offer_gold_per_turn: int = 0,
    offer_resources: str = "",
    offer_favor: int = 0,
    offer_open_borders: bool = False,
    request_gold: int = 0,
    request_gold_per_turn: int = 0,
    request_resources: str = "",
    request_favor: int = 0,
    request_open_borders: bool = False,
    joint_war_target: EntityId = 0,
    mode: str = "send",
    joint_war_type: int | None = None,
) -> str:
    if joint_war_type is not None and joint_war_target <= 0:
        return "Error: joint_war_type requires an explicit joint_war_target"
    gs = _get_game(ctx)

    offer_items: list[dict] = []
    request_items: list[dict] = []
    if offer_gold > 0:
        offer_items.append({"type": "GOLD", "amount": offer_gold, "duration": 0})
    if offer_gold_per_turn > 0:
        offer_items.append(
            {"type": "GOLD", "amount": offer_gold_per_turn, "duration": 30}
        )
    for res in (r.strip() for r in offer_resources.split(",") if r.strip()):
        offer_items.append(
            {"type": "RESOURCE", "name": res, "amount": 1, "duration": 30}
        )
    if offer_favor > 0:
        offer_items.append({"type": "FAVOR", "amount": offer_favor})
    if offer_open_borders:
        offer_items.append({"type": "AGREEMENT", "subtype": "OPEN_BORDERS"})
    if request_gold > 0:
        request_items.append({"type": "GOLD", "amount": request_gold, "duration": 0})
    if request_gold_per_turn > 0:
        request_items.append(
            {"type": "GOLD", "amount": request_gold_per_turn, "duration": 30}
        )
    for res in (r.strip() for r in request_resources.split(",") if r.strip()):
        request_items.append(
            {"type": "RESOURCE", "name": res, "amount": 1, "duration": 30}
        )
    if request_favor > 0:
        request_items.append({"type": "FAVOR", "amount": request_favor})
    if request_open_borders:
        request_items.append({"type": "AGREEMENT", "subtype": "OPEN_BORDERS"})
    if joint_war_target > 0:
        war_item = {"type": "WAR_AGREEMENT", "target": joint_war_target}
        if joint_war_type is not None:
            war_item["war_type"] = joint_war_type
        request_items.append(war_item)

    if not offer_items and not request_items:
        return "Error: must specify at least one offer or request item"

    if mode == "test":
        return await _logged(
            ctx,
            "test_trade",
            {
                "other_player_id": other_player_id,
                "offer_items": offer_items,
                "request_items": request_items,
            },
            lambda: gs.test_trade(other_player_id, offer_items, request_items),
        )

    return await _logged(
        ctx,
        "propose_trade",
        {
            "other_player_id": other_player_id,
            "offer_items": offer_items,
            "request_items": request_items,
        },
        lambda: gs.propose_trade(other_player_id, offer_items, request_items),
    )


@result_tool(mcp, annotations=tool_annotations("propose_peace"))
async def propose_peace(ctx: Context, other_player_id: EntityId) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "propose_peace",
        {"other_player_id": other_player_id},
        lambda: gs.propose_peace(other_player_id),
    )


@result_tool(mcp, annotations=tool_annotations("set_policies"))
async def set_policies(ctx: Context, assignments: str) -> str:
    gs = _get_game(ctx)

    parsed: dict[int, str] = {}
    error = None
    try:
        for pair in assignments.split(","):
            idx, separator, policy = pair.partition("=")
            if separator:
                parsed[int(idx.strip())] = policy.strip()
        if not parsed:
            error = "Error: no valid assignments. Format: '0=POLICY_AGOGE,1=POLICY_URBAN_PLANNING'"
    except ValueError as exc:
        error = f"Error: Invalid policy slot: {exc}"
    return await _logged(ctx, "set_policies", {"assignments": assignments}, lambda: gs.set_policies(parsed),
                         validation_error=error)


@result_tool(mcp, annotations=tool_annotations("respond_to_diplomacy"))
async def respond_to_diplomacy(
    ctx: Context, other_player_id: EntityId, response: str
) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "respond_to_diplomacy",
        {"other_player_id": other_player_id, "response": response},
        lambda: gs.diplomacy_respond(other_player_id, response),
    )


@result_tool(mcp, annotations=tool_annotations("close_diplomacy_session"))
async def close_diplomacy_session(ctx: Context, other_player_id: EntityId) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx, "close_diplomacy_session", {"other_player_id": other_player_id},
        lambda: gs.close_diplomacy_session(other_player_id),
    )


@result_tool(mcp, annotations=tool_annotations("send_diplomatic_action"))
async def send_diplomatic_action(
    ctx: Context, other_player_id: EntityId, action: str
) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "propose_trade" if action.upper() == "OPEN_BORDERS" else "send_diplomatic_action",
        {"other_player_id": other_player_id, "action": action},
        lambda: gs.send_diplomatic_action(other_player_id, action),
    )


@result_tool(mcp, annotations=tool_annotations("form_alliance"))
async def form_alliance(
    ctx: Context, other_player_id: EntityId, alliance_type: str = "MILITARY"
) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "form_alliance",
        {"other_player_id": other_player_id, "alliance_type": alliance_type},
        lambda: gs.form_alliance(other_player_id, alliance_type.upper()),
    )


@result_tool(mcp, annotations=tool_annotations("city_action"))
async def city_action(
    ctx: Context,
    city_id: EntityId,
    action: str,
    target_x: Optional[int] = None,
    target_y: Optional[int] = None,
) -> str:
    issues = validate_arguments("city_action", {"action": action, "target_x": target_x, "target_y": target_y})
    if issues:
        return ResultText("Error: " + issues[0]["message"], kind="action", status="not_submitted", code="INVALID_TOOL_ARGUMENT")
    gs = _get_game(ctx)
    match action:
        case "attack":
            result = await _logged(
                ctx,
                "city_attack",
                {"city_id": city_id, "x": target_x, "y": target_y},
                lambda: gs.city_attack(city_id, target_x, target_y),
            )
            return result
        case "keep" | "reject" | "raze" | "liberate_founder" | "liberate_previous":
            return await _logged(
                ctx,
                "resolve_city_capture",
                {"city_id": city_id, "action": action},
                lambda: gs.resolve_city_capture(city_id, action),
            )
        case _:
            return f"Error: Unknown city action '{action}'. Available: attack, keep, reject, raze, liberate_founder, liberate_previous"


_UNIT_SIMPLE_ACTIONS = {
    "cancel_move": "cancel_unit_move", "pillage": "pillage_unit", "excavate": "excavate_unit",
    "fortify": "fortify_unit", "skip": "skip_unit", "found_city": "found_city",
    "repair": "repair_improvement", "remove_improvement": "remove_improvement",
    "remove_feature": "remove_feature", "build_route": "build_route", "automate": "automate_explore",
    "heal": "heal_unit", "alert": "alert_unit", "sleep": "sleep_unit", "delete": "delete_unit",
    "activate": "activate_great_person", "sacrifice_charges": "sacrifice_builder_charges",
    "remove_heresy": "remove_heresy", "launch_inquisition": "launch_inquisition", "condemn_heretic": "condemn_heretic",
}
_UNIT_XY_ACTIONS = {
    "move": "move_unit", "rebase": "rebase_unit", "attack": "attack_unit",
    "trade_route": "make_trade_route", "religious_attack": "religious_attack", "teleport": "teleport_to_city",
}


@_tool("unit_action")
async def unit_action(
    ctx: Context, unit_id: EntityId, action: str,
    target_x: Optional[int] = None, target_y: Optional[int] = None, improvement: Optional[str] = None,
) -> str:
    """Unit action (remove_heresy, religious_attack)."""
    gs = _get_game(ctx)
    params: dict[str, Any] = {"unit_id": unit_id, "action": action}
    if target_x is not None:
        params["target_x"] = target_x
    if target_y is not None:
        params["target_y"] = target_y
    if improvement:
        params["improvement"] = improvement

    async def _run():
        unit_index = unit_id % 65536
        act = action.lower()
        if (
            getattr(gs, "pending_action_tool", None) != "unit_action"
            and act not in {"move", "rebase", "attack", "found_city", "cancel_move", "pillage", "sacrifice_charges", "delete"}
            and (getattr(gs, "pending_action_entity", None) == ("unit", unit_index)
                 or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution"))
        ):
            confirmation = await gs.confirm_pending_action()
            if (gs.pending_action_entity == ("unit", unit_index)
                    or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution")):
                return confirmation
        if act in _UNIT_SIMPLE_ACTIONS:
            return await getattr(gs, _UNIT_SIMPLE_ACTIONS[act])(unit_id)
        if act in _UNIT_XY_ACTIONS:
            return await getattr(gs, _UNIT_XY_ACTIONS[act])(unit_id, target_x, target_y)
        if act == "improve":
            return await (gs.improve_tile(unit_id, improvement, target_x=target_x, target_y=target_y) if target_x is not None else gs.improve_tile(unit_id, improvement))
        if act == "spread_religion":
            return await (gs.spread_religion(unit_id) if target_x is None and target_y is None else gs.spread_religion(unit_id, target_x, target_y))
        return f"Error: Unknown action '{action}'. Valid: move, rebase, cancel_move, pillage, excavate, attack, fortify, skip, found_city, improve, repair, remove_improvement, remove_feature, build_route, automate, heal, alert, sleep, delete, trade_route, activate, sacrifice_charges, teleport, spread_religion, launch_inquisition, condemn_heretic, remove_heresy, religious_attack"

    issues = validate_arguments("unit_action", params)
    return await _logged(ctx, "unit_action", params, _run,
                         validation_error="Error: " + issues[0]["message"] if issues else None)


@result_tool(mcp, annotations=tool_annotations("get_artifact_choices"))
async def get_artifact_choices(ctx: Context) -> str:
    return await _logged(ctx, "get_artifact_choices", {}, lambda: _get_game(ctx).get_artifact_choices())


@result_tool(mcp, annotations=tool_annotations("choose_artifact"))
async def choose_artifact(ctx: Context, unit_id: EntityId, artifact_index: EntityId,
                          player_id: Annotated[int, Field(ge=0, le=63, strict=True)]) -> str:
    return await _logged(ctx, "choose_artifact", {"unit_id": unit_id, "artifact_index": artifact_index, "player_id": player_id},
                         lambda: _get_game(ctx).choose_artifact(unit_id, artifact_index, player_id))


@result_tool(mcp, annotations=tool_annotations("skip_remaining_units"))
async def skip_remaining_units(ctx: Context) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx, "skip_remaining_units", {}, lambda: gs.skip_remaining_units()
    )


@result_tool(mcp, annotations=tool_annotations("set_city_production"))
async def set_city_production(
    ctx: Context,
    city_id: EntityId,
    item_type: str,
    item_name: str,
    target_x: int | None = None,
    target_y: int | None = None,
) -> str:
    gs = _get_game(ctx)
    params: dict = {"city_id": city_id, "item_type": item_type, "item_name": item_name}
    if target_x is not None:
        params["target_x"] = target_x
        params["target_y"] = target_y
    return await _logged(
        ctx,
        "set_city_production",
        params,
        lambda: gs.set_city_production(
            city_id, item_type, item_name, target_x, target_y
        ),
    )


@result_tool(mcp, annotations=tool_annotations("purchase_item"))
async def purchase_item(
    ctx: Context,
    city_id: EntityId,
    item_type: str,
    item_name: str,
    yield_type: str = "YIELD_GOLD",
) -> str:
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "purchase_item",
        {
            "city_id": city_id,
            "item_type": item_type,
            "item_name": item_name,
            "yield_type": yield_type,
        },
        lambda: gs.purchase_item(city_id, item_type, item_name, yield_type),
    )


@result_tool(mcp, annotations=tool_annotations("set_research"))
async def set_research(ctx: Context, tech_or_civic: str, category: str = "tech") -> str:
    gs = _get_game(ctx)

    async def _run():
        if category.lower() == "civic":
            return await gs.set_civic(tech_or_civic)
        return await gs.set_research(tech_or_civic)

    return await _logged(
        ctx,
        "set_research",
        {"tech_or_civic": tech_or_civic, "category": category},
        _run,
    )


@result_tool(mcp, annotations=tool_annotations("get_turn_status"))
async def get_turn_status(ctx: Context) -> str:
    return await _logged(ctx, "get_turn_status", {}, _get_game(ctx).get_turn_status)


@result_tool(mcp, annotations=tool_annotations("end_turn"))
async def end_turn(ctx: Context) -> str:
    return await _logged(ctx, "end_turn", {}, _get_game(ctx).end_turn)


@_tool("get_trade_routes")
async def get_trade_routes(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_trade_routes", {}, _get_game(ctx).get_trade_routes, nr.narrate_trade_routes)


@_tool("get_trade_destinations")
async def get_trade_destinations(ctx: Context, unit_id: EntityId) -> str:
    return await _narrate_tool(ctx, "get_trade_destinations", {"unit_id": unit_id}, lambda: _get_game(ctx).get_trade_destinations(unit_id % 65536), nr.narrate_trade_destinations)


@_tool("get_district_advisor")
async def get_district_advisor(ctx: Context, city_id: EntityId, district_type: str) -> str:
    return await _narrate_tool(ctx, "get_district_advisor", {"city_id": city_id, "district_type": district_type}, lambda: _get_game(ctx).get_district_advisor(city_id, district_type), nr.narrate_district_advisor, district_type, str_err=True)


@_tool("get_wonder_advisor")
async def get_wonder_advisor(ctx: Context, city_id: EntityId, wonder_name: str) -> str:
    return await _narrate_tool(ctx, "get_wonder_advisor", {"city_id": city_id, "wonder_name": wonder_name}, lambda: _get_game(ctx).get_wonder_advisor(city_id, wonder_name), nr.narrate_wonder_advisor, wonder_name, str_err=True)


@_tool("get_purchasable_tiles")
async def get_purchasable_tiles(ctx: Context, city_id: EntityId) -> str:
    return await _narrate_tool(ctx, "get_purchasable_tiles", {"city_id": city_id}, lambda: _get_game(ctx).get_purchasable_tiles(city_id), nr.narrate_purchasable_tiles, str_err=True)


@_tool("purchase_tile")
async def purchase_tile(ctx: Context, city_id: EntityId, x: int, y: int) -> str:
    return await _logged(ctx, "purchase_tile", {"city_id": city_id, "x": x, "y": y}, lambda journal_id: _get_game(ctx).purchase_tile(city_id, x, y, journal_id=journal_id), pass_journal_id=True)


@_tool("change_government")
async def change_government(ctx: Context, government_type: str) -> str:
    return await _logged(ctx, "change_government", {"government_type": government_type}, lambda: _get_game(ctx).change_government(government_type))


@_tool("get_great_people")
async def get_great_people(ctx: Context, individual_id: EntityId | None = None, class_type: Annotated[str, Field(pattern=r'^GREAT_PERSON_CLASS_[A-Z0-9_]+$')] | None = None) -> str:
    return await _narrate_tool(ctx, "get_great_people", {"individual_id": individual_id, "class_type": class_type}, lambda: _get_game(ctx).get_great_people_report(individual_id, class_type), lambda r: nr.narrate_great_people(r.people, report=r))


@_tool("get_gp_advisor")
async def get_gp_advisor(ctx: Context, unit_index: EntityId) -> str:
    async def _run():
        result = await _get_game(ctx).get_gp_advisor(unit_index)
        if isinstance(result, str):
            return f"Error: {result}"
        return "Could not get GP advisor info. Is this a Great Person unit?" if result is None else nr.narrate_gp_advisor(result)
    return await _logged(ctx, "get_gp_advisor", {"unit": unit_index}, _run)


@_tool("recruit_great_person")
async def recruit_great_person(ctx: Context, individual_id: EntityId) -> str:
    return await _logged(ctx, "recruit_great_person", {"id": individual_id}, lambda: _get_game(ctx).recruit_great_person(individual_id))


@_tool("patronize_great_person")
async def patronize_great_person(ctx: Context, individual_id: EntityId, yield_type: str = "YIELD_GOLD") -> str:
    return await _logged(ctx, "patronize_great_person", {"id": individual_id, "yield": yield_type}, lambda: _get_game(ctx).patronize_great_person(individual_id, yield_type))


@_tool("reject_great_person")
async def reject_great_person(ctx: Context, individual_id: EntityId) -> str:
    return await _logged(ctx, "reject_great_person", {"id": individual_id}, lambda: _get_game(ctx).reject_great_person(individual_id))


@_tool("get_world_congress")
async def get_world_congress(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_world_congress", {}, _get_game(ctx).get_world_congress, nr.narrate_world_congress)


@_tool("open_world_congress")
async def open_world_congress(ctx: Context) -> str:
    return await _logged(ctx, "open_world_congress", {}, _get_game(ctx).open_world_congress)


@_tool("queue_wc_votes")
async def queue_wc_votes(ctx: Context, votes: str) -> str:
    params = {"votes": votes}
    issues = validate_arguments("queue_wc_votes", params)
    return await _logged(ctx, "queue_wc_votes", params, lambda: _get_game(ctx).queue_wc_votes(json.loads(votes)),
                         validation_error=f"Error: {issues[0]['message']}" if issues else None)


@_tool("get_victory_progress")
async def get_victory_progress(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_victory_progress", {}, _get_game(ctx).get_victory_progress, nr.narrate_victory_progress)


@_tool("get_religion_defense")
async def get_religion_defense(ctx: Context) -> str:
    from civ_mcp.lua.religion_defense import narrate
    return await _narrate_tool(ctx, "get_religion_defense", {}, _get_game(ctx).get_religion_defense, narrate)


@_tool("get_religion_spread")
async def get_religion_spread(ctx: Context) -> str:
    return await _narrate_tool(ctx, "get_religion_spread", {}, _get_game(ctx).get_religion_status, nr.narrate_religion_status)


@_tool("set_city_focus")
async def set_city_focus(ctx: Context, city_id: EntityId, focus: str) -> str:
    return await _logged(ctx, "set_city_focus", {"city_id": city_id, "focus": focus}, lambda: _get_game(ctx).set_city_focus(city_id, focus))


@_tool("dismiss_popup")
async def dismiss_popup(ctx: Context) -> str:
    return await _logged(ctx, "dismiss_popup", {}, _get_game(ctx).dismiss_popup)


@_tool("run_lua")
async def run_lua(ctx: Context, code: str, context: str = "gamecore") -> str:
    return await _logged(ctx, "run_lua", {"context": context}, lambda: _get_game(ctx).execute_lua(code, context))


@_tool("save_game")
async def save_game(ctx: Context, save_name: str) -> str:
    return await _logged(ctx, "save_game", {"save_name": save_name}, lambda: _get_game(ctx).save_game(save_name))


@_tool("list_saves")
async def list_saves(ctx: Context) -> str:
    return await _logged(ctx, "list_saves", {}, _get_game(ctx).list_saves)


@_tool("load_save")
async def load_save(ctx: Context, save_index: EntityId) -> str:
    return await _logged(ctx, "load_save", {"save_index": save_index}, lambda: _get_game(ctx).load_save(save_index))


@_tool("load_game_save")
async def load_game_save(ctx: Context, save_name: str,
                         source_run_id: Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')] | None = None,
                         expected_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None) -> str:
    options = {k: v for k, v in {'source_run_id': source_run_id, 'expected_sha256': expected_sha256}.items() if v is not None}
    return await _logged(ctx, "load_game_save", {"save_name": save_name, **options}, lambda: _get_game(ctx).load_game_save(save_name, **options))


@_tool("reload_game_save")
async def reload_game_save(ctx: Context, save_name: str) -> str:
    return await _logged(ctx, "reload_game_save", {"save_name": save_name}, lambda: _get_game(ctx).reload_game_save(save_name))


@_tool("kill_game")
async def kill_game(ctx: Context) -> str:
    return await _logged(ctx, "kill_game", {}, _get_game(ctx).kill_game)


@_tool("return_to_main_menu")
async def return_to_main_menu(ctx: Context) -> str:
    return await _logged(ctx, "return_to_main_menu", {}, _get_game(ctx).return_to_main_menu)


@_tool("launch_game")
async def launch_game(ctx: Context) -> str:
    return await _logged(ctx, "launch_game", {}, _get_game(ctx).launch_game)


@_tool("load_save_from_menu")
async def load_save_from_menu(ctx: Context, save_name: str | None = None) -> str:
    if not save_name:
        return "Error: Provide an explicit confirmed checkpoint save_name; autosave guessing is disabled."
    return await _logged(ctx, "load_save_from_menu", {"save_name": save_name}, lambda: _get_game(ctx).load_game_save(save_name))


@_tool("restart_run")
async def restart_run(ctx: Context, baseline: str, abandon_current_run: Annotated[bool, Field(strict=True)]) -> str:
    params = {"baseline": baseline, "abandon_current_run": abandon_current_run}
    issues = validate_arguments("restart_run", params)
    return await _logged(ctx, "restart_run", params, lambda: _get_game(ctx).restart_run(baseline, abandon_current_run=abandon_current_run),
                         validation_error="Error: " + issues[0]["message"] if issues else None)


@_tool("restart_and_load")
async def restart_and_load(ctx: Context, save_name: str | None = None) -> str:
    return await _logged(ctx, "restart_and_load", {"save_name": save_name}, lambda: _get_game(ctx).restart_and_load(save_name))


async def _narrate(query_fn: Callable[[], Awaitable[Any]], narrate_fn: Callable[..., str]) -> str:
    return narrate_fn(await query_fn())


def main():
    import signal

    logging.basicConfig(level=logging.INFO)

    if hasattr(signal, "SIGTERM"):
        signal.signal(
            signal.SIGTERM, lambda sig, frame: os.kill(os.getpid(), signal.SIGINT)
        )

    if os.environ.get("CIV_MCP_DISABLE_LUA"):
        mcp._tool_manager.remove_tool("run_lua")

    mcp.run(transport="stdio")
