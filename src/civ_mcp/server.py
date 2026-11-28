"""本机 Civ6 MCP：游戏工具、单一连接和本地动作日志。"""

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
    # 一次工具可能包含检查、执行、回读；整体串行，防止并发工具插入。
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
    """Compact one-line summary of tool params for console logging."""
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
    """First meaningful line of a result, truncated."""
    line = result.split("\n", 1)[0].strip()
    return line[:120] + "..." if len(line) > 120 else line


READ_TIMEOUT_SECONDS = 45.0


def _is_read_tool(tool_name: str) -> bool:
    """Read tools are bounded so an unresponsive game fails fast instead of hanging."""
    return operation(tool_name).bounded_read


async def _bounded_read(tool_name: str, fn: Callable[[], Awaitable[str]]) -> str:
    """Cancel an over-budget read without submitting a new game action."""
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
            # An invalid recovery attempt must leave the original available to probe.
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
    """整体串行调用并记录结果；连接异常不会触发重启或重放。"""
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
                # Only the original purchase's readback can run without a new write-ahead record.
                return await app.game.confirm_pending_action()
            if pass_journal_id:
                return await fn(journal_id)
            if _is_read_tool(tool_name):
                return await _bounded_read(tool_name, fn)
            if journal_id is None or client_id is None:
                return await fn()

            def bind(action_tool: str, request_id: str) -> None:
                # A batch may contain a unit action. Its confirmation cannot
                # stand in for the entire batch's result.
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


# ---------------------------------------------------------------------------
# Query tools (read-only)
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_runtime_status"))
async def get_runtime_status(ctx: Context) -> str:
    """Read this MCP process/session and pending-owner facts without game I/O.

    Reads live owners and separately reports detached pre-submit records.
    """
    app = ctx.request_context.lifespan_context
    # Keep this snapshot outside _logged's dispatch: status inspection must
    # never grow into a confirmation path when domain gates change.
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
    """Internal CLI delivery acknowledgement for one exact settled journal result. Performs no game I/O."""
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
    """Read a detached native effect by original journal ID. Never dispatch any gameplay action."""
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


@result_tool(mcp, annotations=tool_annotations("get_game_snapshot"))
async def get_game_snapshot(ctx: Context) -> str:
    """Read structured current-player identity, overview, units and cities.

    Refuses all pending operations before game I/O. Checks identity/player/turn
    across the reads and entity counts/scopes. Not an atomic engine snapshot;
    off-map units and hidden foreign entities are outside its listed scope.
    Does not submit actions, dismiss UI, load saves or confirm pending requests.
    """
    async def read():
        try:
            return query_result(await read_snapshot(_get_game(ctx)))
        except (LuaError, OSError, ValueError, TimeoutError) as exc:
            return query_result({"schema_version": 1, "scope": "current_player", "status": "unknown",
                               "error": f"{type(exc).__name__}: {exc}"})
    return await _logged(ctx, "get_game_snapshot", {}, read)


@result_tool(mcp, annotations=tool_annotations("get_decision_context"))
async def get_decision_context(
    ctx: Context,
    include: list[Literal["research", "diplomacy", "trade"]] | None = None,
    city_ids: list[EntityId] | None = None,
    view: Literal["brief", "compact", "structured"] = "brief",
) -> str:
    """Read decision facts in one bounded InGame request; never select actions.

    Core: overview, owned units/cities, visible threats, public victory progress,
    notifications, native notification blockers and outcome. Optional research,
    diplomacy, trade and production for explicitly queried city IDs. Brief keeps
    existing domain reports; compact shares table headings for units, cities and
    victory without dropping their facts; structured exposes parsed data. All check scope
    and preserve section failures. Not atomic, no cache, no pending confirmation.
    Missing optional sections are unqueried, not empty. End-turn still checks its
    own readiness, diplomacy and congress; no blockers here does not permit it.
    """
    async def read():
        try:
            result = await _get_game(ctx).get_decision_context(include or (), city_ids or (), view)
            return query_result(result)
        except (LuaError, OSError, ValueError, TimeoutError) as exc:
            result = {"schema_version": 1, "status": "unknown", "error": f"{type(exc).__name__}: {exc}"}
        return query_result(result)
    return await _logged(ctx, "get_decision_context", {"include": include, "city_ids": city_ids, "view": view}, read)


@result_tool(mcp, annotations=tool_annotations("get_city_yields"))
async def get_city_yields(ctx: Context,
    city_id: EntityId | None = None,
    view: Literal["brief", "structured", "evidence"] = "brief",
) -> str:
    """Read native built-district yields and current Rationalism conditions.

    Omit city_id for all owned cities. Includes unfinished/pillaged districts,
    policy unlock/slot facts and separate current rule branches. Threshold
    comparisons are observations, not native modifier confirmation or a net
    science forecast. Structured retains current GameInfo rules and native
    observations. Equipped policies also read GameCore requirement instances,
    exact owned-city component bindings and a final InGame scope witness.
    District/plot adjacency stay separate. Evidence adds science tooltips.
    Refuses pending before game I/O; does not select policies or alter cities.
    """
    async def read():
        try:
            result = await _get_game(ctx).get_city_yields(city_id, view)
        except (LuaError, OSError, ValueError, KeyError, IndexError, TimeoutError) as exc:
            result = dict(schema_version=1, status="unknown", error=f"{type(exc).__name__}: {exc}")
        return query_result(result)
    return await _logged(ctx, "get_city_yields", {"city_id": city_id, "view": view}, read)


@result_tool(mcp, annotations=tool_annotations("get_city_growth"))
async def get_city_growth(ctx: Context,
    city_id: EntityId | None = None,
    view: Literal["brief", "structured", "evidence"] = "brief",
) -> str:
    """Read native growth turns and modifiers for current owned cities.

    Separate percent/fraction/multiplier units, food consumption derived from
    yield minus surplus, and native overall growth from component observations.
    Evidence adds native six-yield tooltips and advice. Refuses all pending;
    never changes citizens, policies or priorities. Omit city_id for all cities.
    """
    async def read():
        try:
            result=await _get_game(ctx).get_city_growth(city_id, view)
        except (LuaError, OSError, ValueError, KeyError, TimeoutError) as exc:
            result=dict(schema_version=1,status="unknown",error=f"{type(exc).__name__}: {exc}")
        return query_result(result)
    return await _logged(ctx,"get_city_growth",{"city_id":city_id,"view":view},read)


@result_tool(mcp, annotations=tool_annotations("get_city_workforce"))
async def get_city_workforce(ctx: Context,
    city_id: EntityId,
    view: Literal["brief", "structured", "evidence"] = "brief",
) -> str:
    """Read one owned city's native citizen targets, workers, locks and yields.

    Pairs native MANAGE arrays; reports unknown/incomplete observations instead
    of assuming all radius-three plots are workable. Refuses pending before I/O.
    Never assigns citizens or changes city focus. Use current city list IDs.
    """
    async def read():
        try:
            result=await _get_game(ctx).get_city_workforce(city_id,view)
        except (LuaError,OSError,ValueError,KeyError,TimeoutError) as exc:
            result=dict(schema_version=1,status="unknown",error=f"{type(exc).__name__}: {exc}")
        return query_result(result)
    return await _logged(ctx,"get_city_workforce",{"city_id":city_id,"view":view},read)


@result_tool(mcp, annotations=tool_annotations("search_knowledge"))
async def search_knowledge(
    ctx: Context,
    query: Annotated[str, Field(min_length=1)],
    topic: Optional[knowledge.KnowledgeTopic] = None,
    limit: Annotated[int, Field(ge=1, le=20, strict=True)] = 5,
    view: knowledge.KnowledgeSearchView = 'evidence',
) -> str:
    """Search static Civ6 rules by a Chinese/English name or internal ID fragment.

    Matches names/IDs case-insensitively, not semantic text. Optionally filter
    a topic, including civilizations for civilization/leader/trait identities;
    returns bounded summaries and total/truncated metadata. Brief factors known
    environment catalogs into a hashed reference with exact evidence expansion;
    evidence (the API default) retains the complete profile.
    At setup, use the overview's civilization/leader IDs to understand your
    abilities before choosing a route; query newly met opponents by visible IDs.
    Use get_knowledge(level='rule') for prerequisites, unlocks and mechanics;
    evidence for source conflicts. Snapshot rules do not establish current-game
    eligibility or DLC ownership. Installed-definition catalog entries remain
    conditional and unapplied. Available offline and during pending operations.
    """
    return await _logged(ctx, "search_knowledge", {"query": query, "topic": topic, "limit": limit, "view": view},
                         lambda: knowledge.search(query, topic, limit, view))


@result_tool(mcp, annotations=tool_annotations("search_research"))
async def search_research(ctx: Context, kind: str, query: str = "", filters: Optional[list[str]] = None,
                          match: str = "any", limit: int = 20, offset: int = 0) -> str:
    """Search cached technology/civic names, unlocks and positive effect associations.

    kind: technology or civic. Filters: food, science, production, culture,
    gold, faith, housing, unit, improvement, wonder (Chinese names accepted).
    match any/all; offset/limit paginate. Returns evidence for matched categories.
    Static associations do not verify current unlock eligibility or conditions.
    """
    params = dict(kind=kind, query=query, filters=filters, match=match, limit=limit, offset=offset)
    return await _logged(ctx, "search_research", params, lambda: knowledge.research(**params))


@result_tool(mcp, annotations=tool_annotations("get_knowledge"))
async def get_knowledge(
    ctx: Context,
    entry_id: Annotated[str, Field(min_length=1)],
    level: knowledge.KnowledgeLevel = 'summary',
) -> str:
    """Read a static knowledge entry ID from search_knowledge as UTF-8 JSON.

    summary gives identity/overview; brief losslessly factors repeated records
    and source links, with common fields applying to every grouped row and a
    fingerprinted profile reference (full metadata at evidence). No conditions
    or records are discarded; rule expands the same facts. rule gives prerequisites, conditions and
    relations; evidence gives source references and facts. Read only the depth
    needed. Profile/snapshot identify static data; current session, active mods
    and action applicability remain unverified. Civilization entries distinguish
    direct/inherited abilities and cached rules from unapplied installed records.
    Stable definitions inform choices; current benefits, opponent intent and
    victory-route judgments still require fresh facts and remain revisable.
    Check game tools for current
    candidates, costs and progress. No game connection is required.
    """
    return await _logged(ctx, "get_knowledge", {"entry_id": entry_id, "level": level},
                         lambda: knowledge.get(entry_id, level))


@result_tool(mcp, annotations=tool_annotations("get_public_report"))
async def get_public_report(ctx: Context, section: str, target_player: Annotated[int, Field(ge=-1, strict=True)] = -1,
                            limit: int = 50, offset: int = 0, since_turn: int = 0,
                            search_kind: str = "resource", query: str = "", include_rules: bool = False,
                            view: Literal['brief','structured'] = 'structured') -> str:
    """Read JSON public UI reports without opening views or making choices.

    Sections: empire, governments, climate, climate-history, history, great-people-history,
    gossip, world-resources, encountered, map-search. Map kinds: resource,
    luxury, strategic, antiquity, village. Foreign identities require contact;
    map results obey revealed terrain and native resource visibility.
    include_rules attaches cached abilities for encountered civilizations only.
    Missing fields are unknown/null; carbon footprint is not ppm concentration.
    """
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
    """Get current turn, civilization, yields, research, cities, units and game outcome."""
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
    """Read a native current-turn unit combat estimate without attacking.

    Supports the existing melee, ranged and bombard simulation mappings only.
    Binds current visible hostile target, actor/component identity and world/turn.
    Current-turn preflight combines native facts with Runtime constraints; its
    refusal can precede CanStartOperation. Estimates do not guarantee actual
    damage or next-turn state. Any pending operation blocks this reader without
    game I/O, confirmation, dismissal or cleanup. Use unit combat-preview ID X Y.
    """
    gs = _get_game(ctx)
    return await _logged(ctx, "get_combat_preview",
                         {"unit_id": unit_id, "target_x": target_x, "target_y": target_y},
                         lambda: gs.get_combat_preview(unit_id, target_x, target_y))


@result_tool(mcp, annotations=tool_annotations("get_units"))
async def get_units(ctx: Context) -> str:
    """List all your units with position, type, movement, and health.

    Each unit shows its id and idx (needed for action commands).
    Consumed units (e.g. settlers that founded cities) are excluded.
    """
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
    """Read one owned unit's escort/military formation and native eligible targets.

    Returns JSON link/unlink/corps/army eligibility and exact native target IDs.
    No selection, movement, formation changes or pending confirmation occurs.
    Unknown APIs return null rather than ineligible/empty. Query fresh targets
    before using set_unit_formation; the engine decides military prerequisites.
    """
    async def run():
        return json.dumps(await _get_game(ctx).get_unit_formations(unit_id), ensure_ascii=False)
    return await _logged(ctx, "get_unit_formations", {"unit_id": unit_id}, run)


@result_tool(mcp, annotations=tool_annotations("set_unit_formation"))
async def set_unit_formation(ctx: Context, unit_id: EntityId, action: str,
                             target_unit_id: EntityId | None = None) -> str:
    """Explicitly link/unlink escorts or form a corps/army through native commands.

    action: link, unlink, corps, army. link/corps/army require a distinct owned
    target_unit_id from get_unit_formations. unlink accepts no target. Escort
    linking preserves units; military merging consumes one unit. Native rules
    decide availability, type, formation level, distance and civic requirements.
    Submits once; confirms exact native events plus resulting unit state. Lost
    responses remain pending; repeat the same complete intent to confirm only.
    """
    params = {"unit_id": unit_id, "action": action, "target_unit_id": target_unit_id}
    return await _logged(ctx, "set_unit_formation", params,
                         lambda: _get_game(ctx).change_unit_formation(**params))


@result_tool(mcp, annotations=tool_annotations("get_spies"))
async def get_spies(ctx: Context) -> str:
    """List all your spy units with position, rank, city, and available missions.

    Shows each spy's composite id (needed for spy_action), current location,
    rank (Recruit/Agent/Special Agent/Senior Agent), XP, and which operations
    are available at their current position.
    Native off-map travellers show destination and return turn, with no
    actionable unit ID until the engine creates their on-map unit again.

    Note: offensive missions only become available once the spy has physically
    arrived in the target city. Use spy_action with action='travel' first.
    """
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
    """Send a spy to a city, launch a mission, or choose an explicit escape route.

    Args:
        unit_id: The spy's composite ID (from get_spies output)
        action: 'travel' to move spy to a city, or a mission type to launch a mission.
            For a caught spy, use 'escape:DISTRICT_AERODROME',
            'escape:DISTRICT_HARBOR', 'escape:DISTRICT_COMMERCIAL_HUB', or
            'escape:DISTRICT_CITY_CENTER'. No route is chosen automatically.
            Mission types: COUNTERSPY, GAIN_SOURCES, SIPHON_FUNDS, STEAL_TECH_BOOST,
            SABOTAGE_PRODUCTION, DISRUPT_ROCKETRY, GREAT_WORK_HEIST, RECRUIT_PARTISANS,
            NEUTRALIZE_GOVERNOR, FABRICATE_SCANDAL
        target_x: X coordinate of the city center for travel, or native mission target tile; ignored for escape
        target_y: Y coordinate of that target; ignored for escape

    Travel notes:
        - Native eligibility determines valid destinations; target the city center.
        - SPY_ASSIGNMENT_STARTED confirms the bound assignment, not arrival.
        - Travel may take multiple turns. Use end_turn and get_spies to observe it.
        - An idle spy already at the destination needs no new travel command.

    Mission notes:
        - The spy must be in the target city. Supply the exact native target tile.
        - Some missions require a district; a refused city-center request lists native candidates.
        - Confirmation reports the assignment and native end turn, not success or rewards.
        - After startup is confirmed, end_turn remains available while the mission runs.
    """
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
    """List all your cities with yields, population, production, growth, and loyalty.

    Each city shows its id (needed for production commands).
    Cities losing loyalty show warnings with flip timers.
    """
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
    """List production options and native GOLD/FAITH prices, eligibility and refusal reasons.

    Args:
        city_id: City ID (from get_cities output)

    Pair item_type and item_name to inspect even a currently unavailable item.
    A price alone is not purchase eligibility; unknown facts stay unknown.
    Call this when a city finishes building or to decide what to produce next.
    """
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
    """Get terrain info for tiles around a point.

    Args:
        center_x: X coordinate of center tile
        center_y: Y coordinate of center tile
        radius: How many tiles out from center (default 2, max 4)
    """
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


@result_tool(mcp, annotations=tool_annotations("get_settle_advisor"))
async def get_settle_advisor(ctx: Context, unit_id: EntityId) -> str:
    """List observed settlement terrain candidates near a settler unit.

    Args:
        unit_id: The settler's composite ID (from get_units output)

    Returns all candidates without ranking; native founding eligibility is unverified.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_settle_advisor",
        {"unit_id": unit_id},
        lambda: gs.get_settle_advisor(unit_id),
    )


@result_tool(mcp, annotations=tool_annotations("get_pathing_estimate"))
async def get_pathing_estimate(
    ctx: Context, unit_id: EntityId, target_x: int, target_y: int
) -> str:
    """Estimate how many turns a unit needs to reach a destination.

    Args:
        unit_id: The unit's composite ID (from get_units output)
        target_x: Destination X coordinate
        target_y: Destination Y coordinate

    Returns estimated turns, path length, and reachable tiles this turn.
    """
    gs = _get_game(ctx)
    unit_index = unit_id % 65536

    async def _run():
        est = await gs.get_pathing_estimate(unit_index, target_x, target_y)
        return nr.narrate_pathing_estimate(est)

    return await _logged(
        ctx,
        "get_pathing_estimate",
        {"unit_id": unit_id, "target_x": target_x, "target_y": target_y},
        _run,
    )


@result_tool(mcp, annotations=tool_annotations("get_global_settle_advisor"))
async def get_global_settle_advisor(ctx: Context,
    limit: Annotated[int, Field(ge=1, le=200, strict=True)] = 20,
    offset: Annotated[int, Field(ge=0, strict=True)] = 0,
    center_x: Annotated[int, Field(strict=True)] | None = None,
    center_y: Annotated[int, Field(strict=True)] | None = None,
    radius: Annotated[int, Field(ge=0, le=20, strict=True)] | None = None,
) -> str:
    """Read unranked settlement terrain candidates across the revealed map.

    Unlike get_settle_advisor (which searches near a specific settler),
    This scans revealed terrain possibilities; current ownership may be unknown.
    Optional center_x/center_y/radius must
    be supplied together. Pages retain native map order; no scoring or ranking.
    Reports total/shown/omitted and next_offset; use subsequent pages to recover
    all candidates in the same scope. A new query observes current state again.
    Use this when deciding WHERE to send a settler, not just where to settle.
    """
    gs = _get_game(ctx)

    async def _run():
        region={} if all(v is None for v in (center_x,center_y,radius)) else dict(center_x=center_x,center_y=center_y,radius=radius)
        candidates = await gs.get_global_settle_scan(**region)
        page=candidates[offset:offset+limit]
        total=len(candidates)
        return json.dumps(dict(schema_version=1,total=total,shown=len(page),offset=offset,limit=limit,
            omitted=total-len(page),truncated=offset+len(page)<total,
            next_offset=offset+len(page) if offset+len(page)<total else None,
            scope=region or 'revealed terrain possibilities; ownership may be unknown',
            scope_note='Current dynamic yields/resources require visibility; incomplete coverage has observed subtotals, not complete yields.',
            order='map scan order; unranked',
            report=nr.narrate_settle_candidates(page) if page else 'No candidates in this page; inspect total and offset.'),ensure_ascii=False)

    params=dict(limit=limit,offset=offset,center_x=center_x,center_y=center_y,radius=radius)
    return await _logged(ctx, "get_global_settle_advisor", params, _run)


@result_tool(mcp, annotations=tool_annotations("get_builder_tasks"))
async def get_builder_tasks(ctx: Context) -> str:
    """Read improvement hints and native builder readiness.

    Returns all observed improvement hints and native builder readiness.
    Repair/resource/terrain are observations, without fixed priorities. Remote
    operation checks are unsafe in this installation and are never issued.
    Geometric nearest builders do not prove reachability or eligibility.
    """
    gs = _get_game(ctx)

    async def _run():
        report = await gs.get_builder_tasks()
        return nr.narrate_builder_tasks(report)

    return await _logged(ctx, "get_builder_tasks", {}, _run)


@result_tool(mcp, annotations=tool_annotations("get_empire_resources"))
async def get_empire_resources(ctx: Context) -> str:
    """Get a summary of all resources in and near your empire.

    Shows owned resources and nearby sightings with separately observed
    ownership, facility/pillage and work-unit type hints. Fogged foreign
    dynamic facts stay unknown; no purchase/development guarantee.
    """
    gs = _get_game(ctx)

    async def _run():
        stockpiles, owned, nearby, luxuries, known = await gs.get_empire_resources()
        return nr.narrate_empire_resources(stockpiles, owned, nearby, luxuries, visibility_known=known)

    return await _logged(ctx, "get_empire_resources", {}, _run)


@result_tool(mcp, annotations=tool_annotations("get_strategic_map"))
async def get_strategic_map(ctx: Context) -> str:
    """Get fog-of-war boundaries and unclaimed resources across the map.

    Shows how far explored territory extends from each city (in 6 directions),
    highlighting directions that need exploration. Also lists unclaimed luxury
    and strategic resources on revealed but unowned land.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_strategic_map",
        {},
        lambda: _narrate(gs.get_strategic_map, nr.narrate_strategic_map),
    )


@result_tool(mcp, annotations=tool_annotations("get_diplomacy"))
async def get_diplomacy(ctx: Context) -> str:
    """Get diplomatic status with all known civilizations.

    Shows diplomatic state (Friendly/Neutral/Unfriendly), relationship modifiers
    with scores and reasons, grievances, delegations/embassies, and available
    diplomatic actions you can take. Also shows visible enemy city details
    (name, population, loyalty, walls).
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_diplomacy",
        {},
        lambda: _narrate(gs.get_diplomacy, nr.narrate_diplomacy),
    )


@result_tool(mcp, annotations=tool_annotations("get_tech_civics"))
async def get_tech_civics(ctx: Context) -> str:
    """Get technology and civic research status.

    Shows current research, current civic, turns remaining,
    and lists of available technologies and civics to choose from.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_tech_civics",
        {},
        lambda: _narrate(gs.get_tech_civics, nr.narrate_tech_civics),
    )


@result_tool(mcp, annotations=tool_annotations("get_pending_trades"))
async def get_pending_trades(ctx: Context) -> str:
    """Read a verified current incoming deal or demand.

    Returns NONE, DIALOGUE, INCOMING, or UNKNOWN. Cached working items alone
    are not a current proposal. Read again on UNKNOWN; use respond_to_trade
    only for a verified INCOMING proposal and an explicit accept/reject choice.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_pending_trades",
        {},
        lambda: _narrate(gs.get_pending_deals, nr.narrate_pending_deals),
    )


@result_tool(mcp, annotations=tool_annotations("get_policies"))
async def get_policies(ctx: Context, policy_type: Annotated[str, Field(pattern=r"^POLICY_[A-Z0-9_]+$")] | None = None) -> str:
    """Read policy slots, native change restrictions and current candidates.

    Shows current government type, each policy slot with its type and current
    policy (if any), and all unlocked policies grouped by compatible slot type.
    Wildcard slots accept any policy type.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "get_policies", {}, lambda: _narrate(gs.get_policies if policy_type is None else lambda: gs.get_policies(policy_type), nr.narrate_policies)
    )


@result_tool(mcp, annotations=tool_annotations("get_notifications"))
async def get_notifications(ctx: Context) -> str:
    """Get all active game notifications.

    Shows action-required items (need your decision) and informational
    notifications. Action-required items include which MCP tool to use
    to resolve them. Call this to check what needs attention without
    ending the turn.
    """
    gs = _get_game(ctx)

    async def read():
        observation = await gs.observe_notifications()
        if observation.complete:
            return nr.narrate_notifications(observation.value)
        status = "partial" if observation.value else "unknown"
        problems = "; ".join(observation.problems)
        details = "\n\n" + nr.narrate_notifications(observation.value) if observation.value else ""
        return ResultText(f"Notifications {status}: {problems}. No new game action was submitted. "
                          "Run notifications show to recheck." + details,
                          kind="query", status=status, code="NOTIFICATIONS_INCOMPLETE",
                          data={"submitted": False, "next_command": "notifications show",
                                "problems": list(observation.problems)})

    return await _logged(ctx, "get_notifications", {}, read)


@result_tool(mcp, annotations=tool_annotations("get_pending_diplomacy"))
async def get_pending_diplomacy(ctx: Context) -> str:
    """Check for pending diplomacy encounters (e.g. first meeting with a civ).

    Diplomacy encounters block turn progression. Call this if end_turn
    reports the turn didn't advance. Returns any open sessions with their
    dialogue text, visible buttons, and response guidance.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_pending_diplomacy",
        {},
        lambda: _narrate(gs.get_diplomacy_sessions, nr.narrate_diplomacy_sessions),
    )


# ---------------------------------------------------------------------------
# Action tools (mutating)
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_governors"))
async def get_governors(ctx: Context, include_ineligible: bool = False) -> str:
    """Read native governor appointment/promotion eligibility and assignments.

    Shows governor points, currently appointed governors with assignments,
    and governors available to appoint. Use appoint_governor to appoint one.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_governors",
        {} if not include_ineligible else {"include_ineligible":True},
        lambda: _narrate(gs.get_governors if not include_ineligible else lambda: gs.get_governors(include_ineligible=True), nr.narrate_governors),
    )


@result_tool(mcp, annotations=tool_annotations("appoint_governor"))
async def appoint_governor(ctx: Context, governor_type: str) -> str:
    """Appoint a new governor.

    Args:
        governor_type: e.g. GOVERNOR_THE_EDUCATOR (Pingala), GOVERNOR_THE_DEFENDER (Victor)

    Requires available governor points. Use get_governors to see options.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "appoint_governor",
        {"governor_type": governor_type},
        lambda: gs.appoint_governor(governor_type),
    )


@result_tool(mcp, annotations=tool_annotations("assign_governor"))
async def assign_governor(
    ctx: Context, governor_type: str, city_id: EntityId,
    target_owner: Annotated[int, Field(ge=0, le=63, strict=True)] | None = None,
) -> str:
    """Assign an appointed governor to a city.

    Args:
        governor_type: The governor type (from get_governors output)
        city_id: Full city ID belonging to target_owner. get_cities lists your cities;
            inspect foreign city GetID/GetOwner/coordinates with read-only run_lua.
        target_owner: Destination player ID (get_city_states lists city-state player IDs).
            Omit to use your local player. Native rules decide assignment eligibility.

    Governor must already be appointed. Takes several turns to establish.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "assign_governor",
        {"governor_type": governor_type, "city_id": city_id, "target_owner": target_owner},
        lambda: gs.assign_governor(governor_type, city_id, target_owner=target_owner),
    )


@result_tool(mcp, annotations=tool_annotations("promote_governor"))
async def promote_governor(
    ctx: Context, governor_type: str, promotion_type: str
) -> str:
    """Promote a governor with a new ability.

    Args:
        governor_type: The governor type (from get_governors output)
        promotion_type: The promotion type (from get_governors output, shown under each governor)

    Requires available governor points. Use get_governors to see available promotions.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "promote_governor",
        {"governor_type": governor_type, "promotion_type": promotion_type},
        lambda: gs.promote_governor(governor_type, promotion_type),
    )


@result_tool(mcp, annotations=tool_annotations("get_unit_promotions"))
async def get_unit_promotions(ctx: Context, unit_id: EntityId) -> str:
    """Read native UI promotion candidates and current execution eligibility.

    Args:
        unit_id: The unit's composite ID (from get_units output)

    Native UI/current candidate sets are separate; unknown is not an empty set.
    XP and movement are references, not inferred refusal reasons or filters.
    No command is submitted and pending operations remain unresolved.
    """
    gs = _get_game(ctx)

    async def _run():
        status = await gs.get_unit_promotions(unit_id)
        return nr.narrate_unit_promotions(status)

    return await _logged(ctx, "get_unit_promotions", {"unit_id": unit_id}, _run)


@result_tool(mcp, annotations=tool_annotations("promote_unit"))
async def promote_unit(ctx: Context, unit_id: EntityId, promotion_type: str) -> str:
    """Apply a promotion to a unit.

    Args:
        unit_id: The unit's composite ID (from get_units output)
        promotion_type: e.g. PROMOTION_BATTLECRY, PROMOTION_TORTOISE

    Use get_unit_promotions first; choose a current native candidate only when
    its current eligibility is true. Eligibility can change before submission.
    Unknown outcomes retain the original promotion; repeating only confirms.
    Use dismiss_popup for a stale promotion notification after confirmation.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "promote_unit",
        {"unit_id": unit_id, "promotion_type": promotion_type},
        lambda: gs.promote_unit(unit_id, promotion_type),
    )


@result_tool(mcp, annotations=tool_annotations("get_city_states"))
async def get_city_states(ctx: Context) -> str:
    """List known city-states with envoy counts and types.

    Shows envoy tokens available, each city-state's type (Scientific,
    Industrial, etc.), how many envoys you've sent, and who is suzerain.
    Includes the full capital city ID when its tile is revealed; pair it with
    the player ID as target_owner for assign_governor. Unknown is not zero.
    Use send_envoy to send an envoy.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_city_states",
        {},
        lambda: _narrate(gs.get_city_states, nr.narrate_city_states),
    )


@result_tool(mcp, annotations=tool_annotations("send_envoy"))
async def send_envoy(ctx: Context, player_id: EntityId) -> str:
    """Send an envoy to a city-state.

    Args:
        player_id: The city-state's player ID (from get_city_states)

    Requires available envoy tokens. Use get_city_states to see options.
    If OUTCOME_UNKNOWN, repeat with the same player_id to confirm the original
    request only. A new envoy requires a separate call after confirmation.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "send_envoy", {"player_id": player_id}, lambda: gs.send_envoy(player_id)
    )


@result_tool(mcp, annotations=tool_annotations("get_pantheon_beliefs"))
async def get_pantheon_beliefs(ctx: Context) -> str:
    """Get pantheon status and available beliefs for selection.

    Shows current pantheon (if any), faith balance, and all available
    pantheon beliefs with their bonuses. Use choose_pantheon to found one.
    """
    gs = _get_game(ctx)

    async def _run():
        status = await gs.get_pantheon_status()
        return nr.narrate_pantheon_status(status)

    return await _logged(ctx, "get_pantheon_beliefs", {}, _run)


@result_tool(mcp, annotations=tool_annotations("choose_pantheon"))
async def choose_pantheon(ctx: Context, belief_type: str) -> str:
    """Found a pantheon with the specified belief.

    Args:
        belief_type: e.g. BELIEF_GOD_OF_THE_FORGE, BELIEF_DIVINE_SPARK

    Use get_pantheon_beliefs first to see options. Requires enough faith
    and native eligibility. An existing matching pantheon is unchanged.
    If the outcome is unknown, repeat the original belief to confirm without resubmitting.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "choose_pantheon",
        {"belief_type": belief_type},
        lambda: gs.choose_pantheon(belief_type),
    )


@result_tool(mcp, annotations=tool_annotations("get_religion_beliefs"))
async def get_religion_beliefs(ctx: Context) -> str:
    """Get religion founding status, available religions, and available beliefs.

    Shows whether you've founded a religion, available religion types to choose,
    and beliefs grouped by class (Follower, Founder, Enhancer, Worship).
    Use found_religion to found a religion after your Great Prophet activates.
    """
    gs = _get_game(ctx)

    async def _run():
        status = await gs.get_religion_founding_status()
        return nr.narrate_religion_founding_status(status)

    return await _logged(ctx, "get_religion_beliefs", {}, _run)


@result_tool(mcp, annotations=tool_annotations("found_religion"))
async def found_religion(
    ctx: Context, religion_type: str, follower_belief: str, founder_belief: str
) -> str:
    """Found a religion with a chosen name, follower belief, and founder belief.

    Args:
        religion_type: e.g. RELIGION_HINDUISM, RELIGION_BUDDHISM, RELIGION_ISLAM
        follower_belief: e.g. BELIEF_WORK_ETHIC, BELIEF_CHORAL_MUSIC
        founder_belief: e.g. BELIEF_STEWARDSHIP, BELIEF_CHURCH_PROPERTY

    Requires your Great Prophet to have already activated on a Holy Site
    (via UNITOPERATION_FOUND_RELIGION). Use get_religion_beliefs
    first to see available options. Creation and both beliefs are confirmed separately.
    Unknown results retain completed stages; repeat the same religion and both beliefs
    to confirm or continue only a stage that has never been submitted.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "found_religion",
        {
            "religion_type": religion_type,
            "follower_belief": follower_belief,
            "founder_belief": founder_belief,
        },
        lambda: gs.found_religion(religion_type, follower_belief, founder_belief),
    )


@result_tool(mcp, annotations=tool_annotations("upgrade_unit"))
async def upgrade_unit(ctx: Context, unit_id: EntityId) -> str:
    """Upgrade a unit to its next type (e.g. Slinger -> Archer).

    Args:
        unit_id: The unit's composite ID (from get_units output)

    Requires the right technology, enough gold, and the unit must have
    moves remaining. The unit's movement is consumed by upgrading.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "upgrade_unit", {"unit_id": unit_id}, lambda: gs.upgrade_unit(unit_id)
    )


@result_tool(mcp, annotations=tool_annotations("get_dedications"))
async def get_dedications(ctx: Context) -> str:
    """Get current era age, available dedications, and active ones.

    Shows era score thresholds, whether you're in a Golden/Dark/Normal age,
    and lists available dedication choices with their bonuses.
    Use choose_dedication to select one when required.
    """
    gs = _get_game(ctx)

    async def _run():
        status = await gs.get_dedications()
        return nr.narrate_dedications(status)

    return await _logged(ctx, "get_dedications", {}, _run)


@result_tool(mcp, annotations=tool_annotations("choose_dedication"))
async def choose_dedication(ctx: Context, dedication_index: EntityId) -> str:
    """Choose a dedication/commemoration for the current era.

    Args:
        dedication_index: The index of the dedication (from get_dedications output)

    Use get_dedications first to see available options and their bonuses.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "choose_dedication",
        {"dedication_index": dedication_index},
        lambda: gs.choose_dedication(dedication_index),
    )


@result_tool(mcp, annotations=tool_annotations("get_trade_options"))
async def get_trade_options(ctx: Context, other_player_id: EntityId) -> str:
    """See what both sides can trade — like opening the trade screen.

    Args:
        other_player_id: The player ID (from get_diplomacy output)

    Shows gold, resources, favor, open borders status, and alliance eligibility
    for both you and the other civilization. Use before propose_trade to see
    what's available.
    """
    gs = _get_game(ctx)

    async def _run():
        opts = await gs.get_deal_options(other_player_id)
        return nr.narrate_deal_options(opts)

    return await _logged(
        ctx, "get_trade_options", {"other_player_id": other_player_id}, _run
    )


@result_tool(mcp, annotations=tool_annotations("respond_to_trade"))
async def respond_to_trade(ctx: Context, other_player_id: EntityId, accept: bool, expected_fingerprint: str | None = None) -> str:
    """Accept/reject a verified incoming offer or the owned current outgoing counter.

    Rechecks the visible view, unique session, participants, and incoming data.
    Final incoming responses retain their original terms and session until native
    completion is witnessed. OUTCOME_UNKNOWN means repeat the same response only
    to confirm. Unknown context or a different target submits nothing.

    Args:
        other_player_id: The player ID of the civilization (from get_pending_trades)
        accept: True to accept the deal, False to reject it
        expected_fingerprint: Reviewed fingerprint from trade pending, required for acceptance

    Read get_pending_trades first. Edited/rejected/unknown native terms cannot be
    finally accepted. Use negotiate_incoming_trade to test a current incoming offer.
    """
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
    """Evaluate a current incoming offer without final acceptance or opening a session.

    Read get_pending_trades for its fingerprint first. Explicit positive amounts
    edit existing gold/GPT entries only; omitted entries, durations and all other
    assets are preserved. Missing, ambiguous or locked entries submit nothing.
    inspect reports native willingness/rejection; equalize asks for a native
    counteroffer, which may change other terms. Neither mode concludes a deal.
    Normal end-turn pending is allowed only for its verified incoming session.
    Unknown outcomes remain pending; repeating only confirms the original attempt.
    Read again before another offer. Final accept/reject uses respond_to_trade.
    """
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
    """Propose or test a trade deal with an AI civilization.

    Human seats are unsupported in both modes; no session or deal is submitted.

    Args:
        other_player_id: The player ID (from get_diplomacy output)
        offer_gold: Lump sum gold to give them
        offer_gold_per_turn: Gold per turn to give them (30-turn duration)
        offer_resources: Comma-separated resource types to offer, e.g. "RESOURCE_SILK,RESOURCE_TEA"
        offer_favor: Diplomatic favor to offer
        offer_open_borders: True to offer our open borders
        request_gold: Lump sum gold to request from them
        request_gold_per_turn: Gold per turn to request (30-turn duration)
        request_resources: Comma-separated resource types to request
        request_favor: Diplomatic favor to request from them
        request_open_borders: True to request their open borders
        joint_war_target: Third-party target for native joint war or joining an existing war
        joint_war_type: Explicit native WarType hash if multiple eligible options exist; omitted requires a unique option
        mode: "send" to commit the deal, "test" to preview AI's counter-offer without committing

    Examples: Gift 100 gold: offer_gold=100. Trade silk for 3 gpt: offer_resources="RESOURCE_SILK", request_gold_per_turn=3.
    Mutual open borders: offer_open_borders=True, request_open_borders=True.
    Test a deal first: mode="test" to see what the AI thinks is fair, then mode="send" to commit.
    """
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
        # Keep the chosen target. Native options distinguish a request to join
        # an existing war from a mutual declaration; neither is guessed here.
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
    """Propose white peace to a civilization you're at war with.

    Args:
        other_player_id: The player ID (from get_diplomacy output)

    Requires being at war and past the 10-turn war cooldown.
    Submits once and confirms bilateral peace in the original game and turn.
    Already peaceful is a no-op. OUTCOME_UNKNOWN retains the original request;
    repeat this tool only to confirm, without submitting another proposal.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "propose_peace",
        {"other_player_id": other_player_id},
        lambda: gs.propose_peace(other_player_id),
    )


@result_tool(mcp, annotations=tool_annotations("set_policies"))
async def set_policies(ctx: Context, assignments: str) -> str:
    """Set policy cards in government slots.

    Args:
        assignments: Comma-separated slot assignments, e.g.
            "0=POLICY_AGOGE,1=POLICY_URBAN_PLANNING"
            Slots not listed keep their current policy. A changed final plan
            must fill every slot; incomplete plans are refused before payment
            or submission. NONE remains valid for unchanged empty slots.
            Use get_policies to see available policies and slot indices.

    Wildcard slots can accept any policy type. Military slots accept
    military policies, economic slots accept economic policies, etc.
    """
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
    """Respond to a pending diplomacy encounter.

    Args:
        other_player_id: The player ID of the other civilization (from get_pending_diplomacy)
        response: A currently verified native choice: e.g. "POSITIVE", "NEGATIVE", or "EXIT".

    Read get_pending_diplomacy first. UNKNOWN choices authorize no response.
    Identical text never closes a conversation. An unconfirmed response is only
    observed on retry; new native statement choices require an explicit choice.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "respond_to_diplomacy",
        {"other_player_id": other_player_id, "response": response},
        lambda: gs.diplomacy_respond(other_player_id, response),
    )


@result_tool(mcp, annotations=tool_annotations("close_diplomacy_session"))
async def close_diplomacy_session(ctx: Context, other_player_id: EntityId) -> str:
    """明确放弃一个已核验参与者的现有原生外交会话。

    先读取 get_pending_diplomacy。没有当前语句或界面时也可明确取消，
    不代选对话、不接受交易。既有未知动作必须先确认或显式恢复。
    重复调用只确认原始关闭事件与会话缺席，不再次提交关闭。
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "close_diplomacy_session", {"other_player_id": other_player_id},
        lambda: gs.close_diplomacy_session(other_player_id),
    )


@result_tool(mcp, annotations=tool_annotations("send_diplomatic_action"))
async def send_diplomatic_action(
    ctx: Context, other_player_id: EntityId, action: str
) -> str:
    """Send a proactive diplomatic action to another civilization.

    Args:
        other_player_id: The player ID (from get_diplomacy output)
        action: One of: DIPLOMATIC_DELEGATION, DECLARE_FRIENDSHIP, DENOUNCE,
                RESIDENT_EMBASSY, OPEN_BORDERS,
                DECLARE_SURPRISE_WAR, DECLARE_FORMAL_WAR, DECLARE_HOLY_WAR,
                DECLARE_LIBERATION_WAR, DECLARE_RECONQUEST_WAR,
                DECLARE_PROTECTORATE_WAR, DECLARE_COLONIAL_WAR,
                DECLARE_TERRITORIAL_WAR

    Each relationship request submits once and retains its original game, turn,
    target and stages. OUTCOME_UNKNOWN means repeat the same call to confirm only.
    Friendship requires bilateral DECLARED_FRIEND; delegation/embassy require our
    native presence at the target and the exact native gold cost. War and peace
    require bilateral state. Use dismiss_popup for a remaining diplomacy view;
    no delayed task will close a later session.

    Delegations cost 25 gold and can be rejected if the civ dislikes you.
    Embassies require Writing tech. Use get_diplomacy to see available actions.
    Surprise war is always available if not allied/friends. Other war types
    (casus belli) require specific civics and conditions.
    """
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
    """Form an alliance with another civilization.

    Args:
        other_player_id: The player ID (from get_diplomacy output)
        alliance_type: One of: MILITARY, RESEARCH, CULTURAL, ECONOMIC, RELIGIOUS

    Requires declared friendship and native eligibility for the selected type. Submits the
    proposal sequence once, then confirms bilateral ALLIED and the exact native
    alliance type. OUTCOME_UNKNOWN retains the request; repeat this tool with the
    same target/type to confirm only. Existing exact alliances are a no-op.
    Use get_trade_options to check alliance eligibility first.
    """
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
    """Issue a command to a city.

    Args:
        city_id: City ID (from get_cities output)
        action: attack, keep, reject, raze, liberate_founder, or liberate_previous
        target_x: Target X coordinate (required for attack)
        target_y: Target Y coordinate (required for attack)

    For attack: city must have walls and not have fired this turn.
    Range is 2 tiles from city center.

    For captured/disloyal city decisions, city_id must match the original pending city. Unknown results retain that city; repeating the same decision only confirms it:
    - 'keep': Keep the city (works for both captured and loyalty-flipped cities)
    - 'reject': Reject/free a disloyal city (loyalty flip only)
    - 'raze': Raze a captured city (military conquest only)
    - 'liberate_founder': Liberate to original founder
    - 'liberate_previous': Liberate to previous owner
    """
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


@result_tool(mcp, annotations=tool_annotations("unit_action"))
async def unit_action(
    ctx: Context,
    unit_id: EntityId,
    action: str,
    target_x: Optional[int] = None,
    target_y: Optional[int] = None,
    improvement: Optional[str] = None,
) -> str:
    """Issue a command to a unit.

    Args:
        unit_id: The unit's composite ID (from get_units output)
        action: One of: move, rebase, cancel_move, pillage, excavate, attack, fortify, skip, found_city, improve, repair, remove_improvement, remove_feature, build_route, automate, heal, alert, sleep, delete, trade_route, activate, sacrifice_charges, teleport, spread_religion, launch_inquisition, condemn_heretic, remove_heresy, religious_attack
        target_x: Target X coordinate (required for move/rebase/attack/religious_attack/trade_route/teleport)
        target_y: Target Y coordinate (required for move/rebase/attack/religious_attack/trade_route/teleport)
        improvement: Improvement type for builders (required for improve), e.g.
            IMPROVEMENT_FARM, IMPROVEMENT_MINE, IMPROVEMENT_QUARRY,
            IMPROVEMENT_PLANTATION, IMPROVEMENT_CAMP, IMPROVEMENT_PASTURE,
            IMPROVEMENT_FISHING_BOATS, IMPROVEMENT_LUMBER_MILL

    For move/attack: provide target_x and target_y.
    For rebase: aircraft only; provide target base coordinates. Native operation
    targets and eligibility decide range, access and capacity, including carriers.
    Confirms the original aircraft's relocation and movement consumption; unknown never replays.
    attack binds a visible hostile city before its garrison. Native city combat
    confirms exact combat participants and wall/garrison damage or melee capture.
    Use attack, not move, to assault an enemy city. Unknown results retain the
    original request; repeat only confirms and never attacks again.
    For cancel_move: explicitly cancel only a verified non-trade movement queue,
    keeping the current position. Then independently choose fortify/heal/skip or
    another strategic action; remaining movement is not a reason to spend it.
    For pillage: explicitly pillage the current tile once; native eligibility
    decides whether this is legal. Each call damages one improvement, building
    or district layer. Unknown outcomes remain pending; repeat only confirms
    that attempt. No target coordinates, automatic movement or follow-up.
    For excavate: an eligible archaeologist excavates its current tile once.
    Confirms native artifact selection readiness; choose the artifact player separately.
    Unknown results retain the original request; repeat only confirms.
    For trade_route: provide target_x and target_y of destination city.
    For teleport: provide target_x and target_y of destination city. Traders only, must be idle (not on active route).
    For improve: provide improvement name. Builder must be on the tile.
    For repair: repairs a pillaged improvement on the builder's current tile. No improvement name needed.
    For remove_improvement: demolishes an improvement on the builder's current tile; confirms the tile result and actual charge change.
    For activate: ordinary Great People confirm the original activation and action charge consumption.
    Great Prophets confirm founding readiness; choose religion and beliefs separately.
    作家、艺术家、音乐家的普通行动次数为零不代表不能创作，以原生激活资格为准。
    创作成功须同时确认原单位激活、新巨作创建及匹配作品进入本方原空槽位。
    Other rewards are not measured. Unknown results retain the original request; repeat only confirms.
    For sacrifice_charges: Royal Society contribution — submit once with the full native builder ID, then confirm consumed charges and project progress/completion. Builder must be on its own district with an active matching project. Unknown results retain the gate; repeat only confirms.
    For spread_religion: optional paired target_x/target_y bind an expected visible current/adjacent city.
    Explicit targets require a complete observable local area and a unique matching city; coordinates do not steer the SDK.
    Without coordinates, retains the current-city/unique-native-target lookup.
    Confirms pressure growth for that unit's religion in the exact city; majority conversion is not required.
    For remove_heresy: an eligible inquisitor removes foreign pressure from its unique native owned-city target.
    Confirms the original operation, charge consumption and actual accumulated pressure decrease.
    For launch_inquisition: an eligible owned apostle launches its founded religion's inquisition.
    Confirms the GameCore false-to-true launch flag and consumption of that exact apostle.
    Ambiguous or unavailable city targets are refused. Unknown results retain the request; repeat only confirms.
    For religious_attack: attacks the unique visible foreign religious target at target_x/target_y.
    Native religious preview, immediate reachability and no war-state change are required.
    Confirmation requires exact combat witnesses and actual HP loss or verified native removal.
    For condemn_heretic: native eligibility is required for the unique visible foreign religious unit on the actor's tile.
    Submits once and confirms the original command and target removal; rewards are not measured. Unknown results retain the request; repeat only confirms.
    For build_route: builds the native eligible road/railroad on the current tile. Confirms the new route and its native charge/resource costs (ordinary roads use a charge; railroads use Iron and Coal).
    For fortify/skip/found_city/automate/heal/alert/sleep/delete: no target needed.
    heal = fortify until healed (auto-wake at full HP).
    alert = sleep but auto-wake when enemy enters sight range.
    delete = permanently disband the unit.
    """
    gs = _get_game(ctx)
    params: dict[str, Any] = {"unit_id": unit_id, "action": action}
    if target_x is not None:
        params["target_x"] = target_x
    if target_y is not None:
        params["target_y"] = target_y
    if improvement:
        params["improvement"] = improvement

    async def _run():
        # Move/attack/founding reconcile their own pending requests. Other
        # commands must not change that unit before its outcome is known.
        unit_index = unit_id % 65536
        if (
            getattr(gs, "pending_action_tool", None) != "unit_action"
            and action.lower() not in {"move", "rebase", "attack", "found_city", "cancel_move", "pillage", "sacrifice_charges", "delete"}
            and (getattr(gs, "pending_action_entity", None) == ("unit", unit_index)
                 or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution"))
        ):
            confirmation = await gs.confirm_pending_action()
            if (gs.pending_action_entity == ("unit", unit_index)
                    or getattr(gs, "pending_action_kind", None) in ("pillage", "contribution")):
                return confirmation
        match action.lower():
            case "move":
                return await gs.move_unit(unit_id, target_x, target_y)
            case "rebase":
                return await gs.rebase_unit(unit_id, target_x, target_y)
            case "cancel_move":
                return await gs.cancel_unit_move(unit_id)
            case "pillage":
                return await gs.pillage_unit(unit_id)
            case "excavate":
                return await gs.excavate_unit(unit_id)
            case "attack":
                return await gs.attack_unit(unit_id, target_x, target_y)
            case "fortify":
                return await gs.fortify_unit(unit_id)
            case "skip":
                return await gs.skip_unit(unit_id)
            case "found_city":
                return await gs.found_city(unit_id)
            case "improve":
                return await gs.improve_tile(unit_id, improvement)
            case "repair":
                return await gs.repair_improvement(unit_id)
            case "remove_improvement":
                return await gs.remove_improvement(unit_id)
            case "remove_feature":
                return await gs.remove_feature(unit_id)
            case "build_route":
                return await gs.build_route(unit_id)
            case "automate":
                return await gs.automate_explore(unit_id)
            case "heal":
                return await gs.heal_unit(unit_id)
            case "alert":
                return await gs.alert_unit(unit_id)
            case "sleep":
                return await gs.sleep_unit(unit_id)
            case "delete":
                return await gs.delete_unit(unit_id)
            case "trade_route":
                return await gs.make_trade_route(unit_id, target_x, target_y)
            case "activate":
                return await gs.activate_great_person(unit_id)
            case "sacrifice_charges":
                return await gs.sacrifice_builder_charges(unit_id)
            case "remove_heresy":
                return await gs.remove_heresy(unit_id)
            case "spread_religion":
                if target_x is None and target_y is None:
                    return await gs.spread_religion(unit_id)
                return await gs.spread_religion(unit_id, target_x, target_y)
            case "launch_inquisition":
                return await gs.launch_inquisition(unit_id)
            case "religious_attack":
                return await gs.religious_attack(unit_id, target_x, target_y)
            case "condemn_heretic":
                return await gs.condemn_heretic(unit_id)
            case "teleport":
                return await gs.teleport_to_city(unit_id, target_x, target_y)
            case _:
                return f"Error: Unknown action '{action}'. Valid: move, rebase, cancel_move, pillage, excavate, attack, fortify, skip, found_city, improve, repair, remove_improvement, remove_feature, build_route, automate, heal, alert, sleep, delete, trade_route, activate, sacrifice_charges, teleport, spread_religion, launch_inquisition, condemn_heretic, remove_heresy, religious_attack"

    issues = validate_arguments("unit_action", params)
    result = await _logged(ctx, "unit_action", params, _run,
                           validation_error="Error: " + issues[0]["message"] if issues else None)
    return result


@result_tool(mcp, annotations=tool_annotations("get_artifact_choices"))
async def get_artifact_choices(ctx: Context) -> str:
    """Read the next native artifact choice and exact archaeologist/artifact/player IDs; never chooses or confirms pending."""
    return await _logged(ctx, "get_artifact_choices", {}, lambda: _get_game(ctx).get_artifact_choices())


@result_tool(mcp, annotations=tool_annotations("choose_artifact"))
async def choose_artifact(ctx: Context, unit_id: EntityId, artifact_index: EntityId,
                          player_id: Annotated[int, Field(ge=0, le=63, strict=True)]) -> str:
    """Choose one native artifact civilization explicitly. Bind the exact next extracting archaeologist and artifact index.

    Single submit; confirmation requires the original creator event and a new matching artifact in an owned slot.
    Unknown retains the original choice; repeat identical arguments only to confirm, never to replay.
    """
    return await _logged(ctx, "choose_artifact", {"unit_id": unit_id, "artifact_index": artifact_index, "player_id": player_id},
                         lambda: _get_game(ctx).choose_artifact(unit_id, artifact_index, player_id))


@result_tool(mcp, annotations=tool_annotations("skip_remaining_units"))
async def skip_remaining_units(ctx: Context) -> str:
    """Skip currently ready units through native InGame operations.

    Preserve existing standing orders. Check a finite candidate list once;
    confirm each request and stop on refusal or unknown outcome.
    """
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
    """Set what a city should produce.

    Args:
        city_id: City ID (from get_cities output)
        item_type: UNIT, BUILDING, DISTRICT, or PROJECT
        item_name: e.g. UNIT_WARRIOR, BUILDING_MONUMENT, DISTRICT_CAMPUS, PROJECT_LAUNCH_EARTH_SATELLITE
        target_x: X coordinate for district/wonder placement (required for districts — use get_district_advisor to find best tile)
        target_y: Y coordinate for district/wonder placement

    Tip: call get_cities first to see your cities and their IDs.
    """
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
    """Purchase a unit or building instantly with gold or faith.

    Args:
        city_id: City ID (from get_cities output)
        item_type: UNIT or BUILDING
        item_name: e.g. UNIT_WARRIOR, BUILDING_MONUMENT
        yield_type: YIELD_GOLD (default) or YIELD_FAITH

    Costs gold/faith immediately. Use get_city_production to see what's available.
    """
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
    """Choose a technology or civic to research.

    Args:
        tech_or_civic: The type name, e.g. TECH_POTTERY or CIVIC_CRAFTSMANSHIP
        category: "tech" or "civic" (default: tech)

    Tip: call get_tech_civics first to see available options.
    """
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
    """Read native turn/UI phases and cumulative wait without clearing pending.

    LOCAL_ACTION_REQUIRED reports native unit/city facts and queued movement
    that needs an explicit decision. Remaining moves do not require movement;
    choose whether the old order still serves the current plan.
    WAITING_FOR_PLAYERS is local inactivity, not proof of a particular AI's
    computation. Time alone never proves deadlock. Resolve reported interaction
    through its explicit tools; end_turn only confirms an existing request.
    """
    return await _logged(ctx, "get_turn_status", {}, _get_game(ctx).get_turn_status)


@result_tool(mcp, annotations=tool_annotations("end_turn"))
async def end_turn(ctx: Context) -> str:
    """Advance once and confirm the next turn. Resolve reported blockers first.

    If a response is lost or the AI takes too long, the request stays pending:
    a later call confirms it instead of sending another ACTION_ENDTURN.
    REOPENED_LOCAL confirms the original attempt returned to the same local
    turn with a ready-unit blocker. Handle that unit, then request a new turn
    separately; the confirmation call never submits another action.
    Use restart_and_load explicitly when recovery is required.
    """
    return await _logged(ctx, "end_turn", {}, _get_game(ctx).end_turn)


# ---------------------------------------------------------------------------
# Diary
# ---------------------------------------------------------------------------




# ---------------------------------------------------------------------------
# Trade routes
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_trade_routes"))
async def get_trade_routes(ctx: Context) -> str:
    """Get trade route capacity, active routes, and trader status.

    Shows how many routes are active vs capacity, and lists all trader
    units with their positions and whether they're idle or on a route.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "get_trade_routes",
        {},
        lambda: _narrate(gs.get_trade_routes, nr.narrate_trade_routes),
    )


@result_tool(mcp, annotations=tool_annotations("get_trade_destinations"))
async def get_trade_destinations(ctx: Context, unit_id: EntityId) -> str:
    """List valid trade route destinations for a trader unit.

    Args:
        unit_id: The trader's composite ID (from get_units output)

    Shows domestic and international destinations. Use unit_action
    with action='trade_route' and target_x/target_y to start a route.
    """
    gs = _get_game(ctx)
    unit_index = unit_id % 65536

    async def _run():
        dests = await gs.get_trade_destinations(unit_index)
        return nr.narrate_trade_destinations(dests)

    return await _logged(ctx, "get_trade_destinations", {"unit_id": unit_id}, _run)


# ---------------------------------------------------------------------------
# District advisor
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_district_advisor"))
async def get_district_advisor(ctx: Context, city_id: EntityId, district_type: str) -> str:
    """Read all native available district plots and native adjacency, unranked.

    Args:
        city_id: City ID (from get_cities)
        district_type: e.g. DISTRICT_CAMPUS, DISTRICT_HOLY_SITE, DISTRICT_INDUSTRIAL_ZONE

    Returns valid placement tiles ranked by adjacency bonus.
    Use set_city_production with target_x/target_y to build the district.
    """
    gs = _get_game(ctx)

    async def _run():
        result = await gs.get_district_advisor(city_id, district_type)
        if isinstance(result, str):
            return f"Error: {result}"  # propagate specific error reason
        narrated = nr.narrate_district_advisor(result, district_type)
        return narrated

    return await _logged(
        ctx,
        "get_district_advisor",
        {"city_id": city_id, "district_type": district_type},
        _run,
    )


@result_tool(mcp, annotations=tool_annotations("get_wonder_advisor"))
async def get_wonder_advisor(ctx: Context, city_id: EntityId, wonder_name: str) -> str:
    """Show all native available wonder tiles and displaced features.

    Args:
        city_id: City ID (from get_cities output)
        wonder_name: Wonder building type, e.g. BUILDING_CHICHEN_ITZA, BUILDING_ORSZAGHAZ

    Returns every native available placement tile without a strategy ranking.
    Also shows terrain, feature, river/coastal status, and any resources/improvements
    that would be removed by placing the wonder there.
    Use set_city_production with target_x/target_y to build the wonder.
    """
    gs = _get_game(ctx)

    async def _run():
        placements = await gs.get_wonder_advisor(city_id, wonder_name)
        if isinstance(placements, str):
            return f"Error: {placements}"  # propagate placement error
        narrated = nr.narrate_wonder_advisor(placements, wonder_name)
        return narrated

    return await _logged(
        ctx,
        "get_wonder_advisor",
        {"city_id": city_id, "wonder_name": wonder_name},
        _run,
    )


# ---------------------------------------------------------------------------
# Tile purchase tools
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_purchasable_tiles"))
async def get_purchasable_tiles(ctx: Context, city_id: EntityId) -> str:
    """List tiles a city can purchase with gold.

    Args:
        city_id: City ID (from get_cities)

    Shows cost, terrain, and resources for each purchasable tile.
    All native candidates are returned without a strategy ranking; price and eligibility are separate.
    """
    gs = _get_game(ctx)

    async def _run():
        tiles = await gs.get_purchasable_tiles(city_id)
        if isinstance(tiles, str):
            return f"Error: {tiles}"
        return nr.narrate_purchasable_tiles(tiles)

    return await _logged(ctx, "get_purchasable_tiles", {"city_id": city_id}, _run)


@result_tool(mcp, annotations=tool_annotations("purchase_tile"))
async def purchase_tile(ctx: Context, city_id: EntityId, x: int, y: int) -> str:
    """Buy a tile for a city with gold.

    Args:
        city_id: City ID
        x: Tile X coordinate
        y: Tile Y coordinate

    Use get_purchasable_tiles first to see costs and options.
    """
    gs = _get_game(ctx)
    result = await _logged(
        ctx,
        "purchase_tile",
        {"city_id": city_id, "x": x, "y": y},
        lambda journal_id: gs.purchase_tile(city_id, x, y, journal_id=journal_id),
        pass_journal_id=True,
    )
    return result


# ---------------------------------------------------------------------------
# Government change
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("change_government"))
async def change_government(ctx: Context, government_type: str) -> str:
    """Switch to a different government type.

    Args:
        government_type: e.g. GOVERNMENT_CLASSICAL_REPUBLIC, GOVERNMENT_OLIGARCHY

    Use get_policies to see current government. First switch after
    unlocking a new tier is free (no anarchy).
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "change_government",
        {"government_type": government_type},
        lambda: gs.change_government(government_type),
    )


# ---------------------------------------------------------------------------
# Great People
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_great_people"))
async def get_great_people(ctx: Context,
    individual_id: EntityId | None = None,
    class_type: Annotated[str, Field(pattern=r'^GREAT_PERSON_CLASS_[A-Z0-9_]+$')] | None = None,
) -> str:
    """See available Great People and recruitment progress.

    Shows which Great People are available, their recruitment cost,
    and which civilization (if any) is recruiting them.
    """
    gs = _get_game(ctx)

    async def _run():
        report = await gs.get_great_people_report(individual_id,class_type)
        return nr.narrate_great_people(report.people,report=report)

    return await _logged(ctx, "get_great_people", {"individual_id":individual_id,"class_type":class_type}, _run)


@result_tool(mcp, annotations=tool_annotations("get_gp_advisor"))
async def get_gp_advisor(ctx: Context, unit_index: EntityId) -> str:
    """Read native Great Person activation highlights and current city facts, unranked.

    Args:
        unit_index: The Great Person unit's index (from get_units output).

    Lists all cities with the matching district (e.g., campuses for Great Scientists),
    showing which ones the GP can activate on, distance, city yield, and great work
    slot availability for cultural GPs.
    """
    gs = _get_game(ctx)

    async def _run():
        result = await gs.get_gp_advisor(unit_index)
        if isinstance(result, str):
            return f"Error: {result}"
        if result is None:
            return "Could not get GP advisor info. Is this a Great Person unit?"
        return nr.narrate_gp_advisor(result)

    return await _logged(ctx, "get_gp_advisor", {"unit": unit_index}, _run)


@result_tool(mcp, annotations=tool_annotations("recruit_great_person"))
async def recruit_great_person(ctx: Context, individual_id: EntityId) -> str:
    """Recruit a Great Person using accumulated GP points.

    Args:
        individual_id: The individual's ID (from get_great_people output, shown after ability)

    Requires enough Great Person points for that class.
    Confirms points spent and a new unit of the requested individual.
    Use get_great_people to check [CAN RECRUIT] status.
    If the outcome is unknown, repeat the same request to confirm without resubmitting.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "recruit_great_person",
        {"id": individual_id},
        lambda: gs.recruit_great_person(individual_id),
    )


@result_tool(mcp, annotations=tool_annotations("patronize_great_person"))
async def patronize_great_person(
    ctx: Context, individual_id: EntityId, yield_type: str = "YIELD_GOLD"
) -> str:
    """Buy a Great Person instantly with gold or faith.

    Args:
        individual_id: The individual's ID (from get_great_people output)
        yield_type: YIELD_GOLD (default) or YIELD_FAITH

    Costs shown in get_great_people output under "Patronize:".
    Requires enough gold/faith to cover the cost. Confirms the original cost and new individual.
    If the outcome is unknown, repeat the same request to confirm without paying again.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "patronize_great_person",
        {"id": individual_id, "yield": yield_type},
        lambda: gs.patronize_great_person(individual_id, yield_type),
    )


@result_tool(mcp, annotations=tool_annotations("reject_great_person"))
async def reject_great_person(ctx: Context, individual_id: EntityId) -> str:
    """Pass on the specified Great Person using points from that class.

    Args:
        individual_id: The individual's ID (from get_great_people output)

    Costs Great Person points, as determined by the native rejection cost.
    The original candidate can remain available to other players.
    If the outcome is unknown, repeat the same individual to confirm without another rejection.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "reject_great_person",
        {"id": individual_id},
        lambda: gs.reject_great_person(individual_id),
    )


# ---------------------------------------------------------------------------
# World Congress
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_world_congress"))
async def get_world_congress(ctx: Context) -> str:
    """Get World Congress status, active resolutions, and voting options.

    Shows whether congress is in session, resolutions to vote on (with options A/B
    and possible targets), turns until next session, and your diplomatic favor.
    Use open_world_congress to explicitly enter voting; this query never opens UI.
    Native stage and local request status distinguish voting from processing;
    an active session alone does not mean the local player must vote.
    """
    gs = _get_game(ctx)

    async def _run():
        status = await gs.get_world_congress()
        return nr.narrate_world_congress(status)

    return await _logged(ctx, "get_world_congress", {}, _run)


@result_tool(mcp, annotations=tool_annotations("open_world_congress"))
async def open_world_congress(ctx: Context) -> str:
    """Explicitly open native Congress voting, then read get_world_congress.

    Opens only a verified STAGE1/2 with native eligible choices. Already open
    only reports visibility. Empty/unknown stages and submitted requests never
    trigger the Intro event; no votes, submission, or continuation are chosen.
    A lost response only permits inspection of the existing start, not replay.
    The original start remains a gameplay gate until its exact UI receipt is
    confirmed. A repeated call only confirms that start.
    """
    gs = _get_game(ctx)
    return await _logged(ctx, "open_world_congress", {}, gs.open_world_congress)


@result_tool(mcp, annotations=tool_annotations("queue_wc_votes"))
async def queue_wc_votes(ctx: Context, votes: str) -> str:
    """Submit a complete explicit World Congress resolution/proposal plan.

    Args:
        votes: JSON array. Resolutions retain {"hash": ..., "option": 1 or 2,
            "target": ..., "votes": N}. Proposals use {"proposal_key": "exact key
            from get_world_congress", "option": 1 (up) or 2 (down), "votes": N}.
            Resolution target is the shown player ID for PlayerType, otherwise
            the shown zero-based index or exact raw value. Never mix identifiers.

    Cover every eligible item once: Stage1 resolutions and proposals, Stage2
    proposals only. Disabled/both-direction-blocked items need no vote. Unknown
    identities, costs, restrictions, incomplete plans and illegal choices submit
    nothing. [] is allowed only for a verified native stage with no choices.

    Votes are maxima: reserve every required first-vote cost, then allocate extra
    votes in input order using one favor budget and each native category's cost
    table/limit. The result reports actual requested counts and cumulative costs.
    Native operations send resolutions first, proposals second, then one submit
    and one stage continuation. This is not an acceptance receipt.

    Before a session the plan registers for its native stage event. In session it
    executes immediately. Repeats/lost replies inspect the existing request;
    partial or unknown submissions never replay votes or continuation. Read
    get_world_congress before voting and choose every option explicitly.
    The original plan remains pending until its native stage advances. A query
    never resumes or retires it. REGISTERED permits explicit end_turn to trigger
    the native stage event; registration does not mean any vote was cast.
    """
    gs = _get_game(ctx)

    async def _run():
        vote_list = json.loads(votes)
        return await gs.queue_wc_votes(vote_list)

    params = {"votes": votes}
    issues = validate_arguments("queue_wc_votes", params)
    return await _logged(ctx, "queue_wc_votes", params, _run,
                         validation_error=f"Error: {issues[0]['message']}" if issues else None)


# ---------------------------------------------------------------------------
# Victory progress
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_victory_progress"))
async def get_victory_progress(ctx: Context) -> str:
    """Get victory condition progress for all civilizations.

    Shows progress toward Science, Domination, Culture, Religious,
    Diplomatic, and Score victories. Includes space race VP, diplomatic VP,
    tourism vs domestic tourists, religion spread, capital ownership,
    and military strength. Uses active native project prerequisites and
    production eligibility; unknown observations remain unknown. After a
    spaceport or space progress appears, inspect relevant facts each turn.
    Confirmed end-turn reports include lightweight risk warnings; these are
    heuristics, not game outcomes or exact remaining-turn predictions.
    """
    gs = _get_game(ctx)

    async def _run():
        vp = await gs.get_victory_progress()
        return nr.narrate_victory_progress(vp)

    return await _logged(ctx, "get_victory_progress", {}, _run)


# ---------------------------------------------------------------------------
# Religion status
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("get_religion_defense"))
async def get_religion_defense(ctx: Context) -> str:
    """Read owned-city religion pressure stocks/flow, visible religious units,
    exact current native condemn qualifications, faith and scoped inquisition facts.
    Hidden units/cities are excluded; partial/conflicting facts remain explicit.
    This query does not execute defense or change pending actions.
    """
    from civ_mcp.lua.religion_defense import narrate
    gs = _get_game(ctx)

    async def _run():
        return narrate(await gs.get_religion_defense())

    return await _logged(ctx, "get_religion_defense", {}, _run)


@result_tool(mcp, annotations=tool_annotations("get_religion_spread"))
async def get_religion_spread(ctx: Context) -> str:
    """Read owned/revealed city religion facts for met major civilizations.

    Shows majority religion, followers and religious victory proximity.
    Excludes city-states and city pressure. Revealed does not imply current
    visibility or verified freshness. Missing cities are not proven absent.
    """
    gs = _get_game(ctx)

    async def _run():
        rs = await gs.get_religion_status()
        return nr.narrate_religion_status(rs)

    return await _logged(ctx, "get_religion_spread", {}, _run)


# ---------------------------------------------------------------------------
# City yield focus
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("set_city_focus"))
async def set_city_focus(ctx: Context, city_id: EntityId, focus: str) -> str:
    """Set a city's citizen yield priority.

    Args:
        city_id: City ID
        focus: One of: food, production, gold, science, culture, faith, default
               'default' clears all focus settings.

    Cities automatically assign citizens to tiles. This biases the AI
    toward the chosen yield type when assigning new citizens.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx,
        "set_city_focus",
        {"city_id": city_id, "focus": focus},
        lambda: gs.set_city_focus(city_id, focus),
    )


# ---------------------------------------------------------------------------
# Utility tools
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("dismiss_popup"))
async def dismiss_popup(ctx: Context) -> str:
    """Dismiss any blocking popup in the game UI.

    Call this if you suspect a popup (e.g. historic moment, boost notification)
    is blocking interaction.
    """
    gs = _get_game(ctx)
    return await _logged(ctx, "dismiss_popup", {}, gs.dismiss_popup)


@result_tool(mcp, annotations=tool_annotations("run_lua"))
async def run_lua(ctx: Context, code: str, context: str = "gamecore") -> str:
    """Run arbitrary Lua code in the game. Advanced escape hatch — prefer built-in tools.

    Args:
        code: Lua code to execute. Use print() for output; transport completion is automatic.
        context: "gamecore" (default) for read-only state queries.
                 "ingame" for commands and UI-dependent queries.

    Context differences:
      gamecore: Players[], GameInfo.*, Map.*, Game.* — safe read-only access.
                CANNOT use: UI.*, UnitManager.*, CityManager.*, notifications.
      ingame:   All APIs including UI.*, UnitManager.*, CityManager.*.
                Use for: moving units, setting research, diplomacy actions.

    Always use print() for output (not return).
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "run_lua", {"context": context}, lambda: gs.execute_lua(code, context)
    )


# ---------------------------------------------------------------------------
# Save / Load
# ---------------------------------------------------------------------------


@result_tool(mcp, annotations=tool_annotations("save_game"))
async def save_game(ctx: Context, save_name: str) -> str:
    """Save a confirmed active single-player turn under a local filename.

    Known terminal outcomes are refused before saving; retain the last
    confirmed checkpoint and terminal evidence. Active saves require a fresh
    nonempty file, native completion, civilization, seed and unchanged turn.
    An existing filename is overwritten; use unique names for checkpoints.
    An unknown result is never resent automatically. Confirm pending end-turn
    results before saving, and explicitly name a confirmed save for recovery.
    """
    gs = _get_game(ctx)
    return await _logged(
        ctx, "save_game", {"save_name": save_name}, lambda: gs.save_game(save_name)
    )


@result_tool(mcp, annotations=tool_annotations("list_saves"))
async def list_saves(ctx: Context) -> str:
    """List available save files (normal, autosave).

    Returns indexed list of saves. Use load_save(save_index=N) to load one.
    Call this before load_save to see what's available.
    """
    gs = _get_game(ctx)
    return await _logged(ctx, "list_saves", {}, gs.list_saves)


@result_tool(mcp, annotations=tool_annotations("load_save"))
async def load_save(ctx: Context, save_index: EntityId) -> str:
    """Load a confirmed checkpoint from the latest displayed listing, once.

    The same MainMenu, expected identity and readiness checks apply to named
    and index-based loads. Unknown legacy files cannot bypass those checks.
    """
    gs = _get_game(ctx)
    return await _logged(ctx, "load_save", {"save_index": save_index}, lambda: gs.load_save(save_index))


@result_tool(mcp, annotations=tool_annotations("load_game_save"))
async def load_game_save(ctx: Context, save_name: str,
                         source_run_id: Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')] | None = None,
                         expected_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None) -> str:
    """Load a named save once through native FrontEnd APIs, from the main menu.

    Confirms identity, turn and a fresh complete snapshot. Use reload_game_save
    for a normal in-game swap. No OCR, restart or automatic resend.
    Explicitly authorized historical testing requires BOTH the archived source
    run ID and exact SHA-256; validates its original record and file, then starts
    an independent run only after native load confirmation. Preserve the source
    and create a new named checkpoint before actions; ordinary loading still
    rejects other runs. This does not resume or rewrite historical results.
    """
    options = {key: value for key, value in {'source_run_id': source_run_id, 'expected_sha256': expected_sha256}.items() if value is not None}
    return await _logged(ctx, "load_game_save", {"save_name": save_name, **options},
                         lambda: _get_game(ctx).load_game_save(save_name, **options))


@result_tool(mcp, annotations=tool_annotations("reload_game_save"))
async def reload_game_save(ctx: Context, save_name: str) -> str:
    """Normally swap to a verified named checkpoint through the main menu.

    Keeps Civ6 running. Rejects unresolved actions/save/load/end-turn, exits
    once, clears old session state, then fully verifies the loaded world.
    Unknown results are never resent; restart_and_load is explicit fault recovery.
    """
    return await _logged(ctx, "reload_game_save", {"save_name": save_name},
                         lambda: _get_game(ctx).reload_game_save(save_name))


# ---------------------------------------------------------------------------
# Game Lifecycle (kill / launch / load from menu)
# ---------------------------------------------------------------------------
# These tools do NOT require a FireTuner connection — they manage the game
# process itself. Hardcoded to Civ 6 only (no arbitrary system commands).


@result_tool(mcp, annotations=tool_annotations("kill_game"))
async def kill_game(ctx: Context) -> str:
    """Explicitly stop Civ6 and release its FireTuner session."""
    return await _logged(ctx, "kill_game", {}, _get_game(ctx).kill_game)


@result_tool(mcp, annotations=tool_annotations("return_to_main_menu"))
async def return_to_main_menu(ctx: Context) -> str:
    """Return to the native main menu without loading or saving a game."""
    return await _logged(ctx, "return_to_main_menu", {}, _get_game(ctx).return_to_main_menu)


@result_tool(mcp, annotations=tool_annotations("launch_game"))
async def launch_game(ctx: Context) -> str:
    """Launch Civ6 through Steam; load a save explicitly from the main menu."""
    return await _logged(ctx, "launch_game", {}, _get_game(ctx).launch_game)


@result_tool(mcp, annotations=tool_annotations("load_save_from_menu"))
async def load_save_from_menu(ctx: Context, save_name: str | None = None) -> str:
    """Load an explicitly named confirmed checkpoint through native FrontEnd APIs."""
    name = save_name
    if not name:
        return "Error: Provide an explicit confirmed checkpoint save_name; autosave guessing is disabled."
    return await _logged(ctx, "load_save_from_menu", {"save_name": name}, lambda: _get_game(ctx).load_game_save(name))


@result_tool(mcp, annotations=tool_annotations("restart_run"))
async def restart_run(ctx: Context, baseline: str, abandon_current_run: Annotated[bool, Field(strict=True)]) -> str:
    """Explicitly abandon the old run and restart Civ6 on a verified original baseline.

    Requires the user's authorization for this task. A confirmed new run retires old
    intents as abandoned and does not confirm their effects. Inspect pending first.
    """
    params = {"baseline": baseline, "abandon_current_run": abandon_current_run}
    issues = validate_arguments("restart_run", params)
    return await _logged(ctx, "restart_run", params,
                         lambda: _get_game(ctx).restart_run(baseline, abandon_current_run=abandon_current_run),
                         validation_error="Error: " + issues[0]["message"] if issues else None)


@result_tool(mcp, annotations=tool_annotations("restart_and_load"))
async def restart_and_load(ctx: Context, save_name: str | None = None) -> str:
    """Explicit full-process fault recovery: stop Civ6, launch, then load once.

    Prefer reload_game_save for normal swaps while Civ6 responds.
    Unknown load results are confirmed by reading state, never by reloading.
    """
    return await _logged(ctx, "restart_and_load", {"save_name": save_name},
                         lambda: _get_game(ctx).restart_and_load(save_name))


async def _narrate(
    query_fn: Callable[[], Awaitable[Any]], narrate_fn: Callable[..., str]
) -> str:
    """Helper: call a query function then narrate the result."""
    data = await query_fn()
    return narrate_fn(data)


def main():
    """Entry point for the MCP server."""
    import signal

    logging.basicConfig(level=logging.INFO)

    # Remap SIGTERM → SIGINT so asyncio's existing SIGINT handler triggers a
    # graceful shutdown (cancels all tasks → lifespan finally block runs →
    # conn.disconnect() closes the FireTuner TCP connection cleanly).
    # Without this, SIGTERM kills the process immediately, leaving the game
    # with an abrupt TCP RST which can cause it to crash.
    # SIGTERM is not available on Windows, so skip the remap there.
    if hasattr(signal, "SIGTERM"):
        signal.signal(
            signal.SIGTERM, lambda sig, frame: os.kill(os.getpid(), signal.SIGINT)
        )

    if os.environ.get("CIV_MCP_DISABLE_LUA"):
        mcp._tool_manager.remove_tool("run_lua")

    mcp.run(transport="stdio")
