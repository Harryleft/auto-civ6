"""One foreground client and one owned MCP process for a complete debug session."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import signal
import shlex
import sys
import threading
import time
from typing import Callable, TextIO
from uuid import uuid4

from civ_mcp.devtools.evidence import CommandError, Evidence, now
from civ_mcp.devtools.knowledge import check_interpreter
from civ_mcp.devtools.commands import GROUPS, HelpRequested, domain_parser, parse_command


from civ_mcp.operations import OFFLINE_TOOLS, OPERATIONS, operation, validate_arguments
STATES = {"overview": "get_game_overview", "units": "get_units", "cities": "get_cities",
          "turn": "get_turn_status", "snapshot": "get_game_snapshot", "decision": "get_decision_context"}
HELP = {
    "overview": {"description": "Choose a named command topic; help TOPIC COMMAND or TOPIC COMMAND --help reads its local arguments/boundaries. docs/cli.md is the short guide index. tools/call are protocol diagnostics only.",
                 "topics": ["tools", "pending", "state", *GROUPS, "verify", "timing", "call", "quit"],
                 "usage": "help [TOPIC [COMMAND]]", "output": "One JSON object per line; prompts use stderr."},
    "tools": {"usage": "tools [NAME]", "description": "Protocol diagnostics: list internal names, or inspect one tool's inputSchema and annotations. Normal gameplay uses named commands.",
              "examples": ["tools", "tools get_runtime_status"]},
    "pending": {"usage": "pending [--probe JOURNAL_ID | --ack RECEIPT_ID]",
                "description": "Read live and recovered requests. Acknowledge an exact stored result without game I/O."},
    "state": {"usage": "state overview|units|cities|turn|snapshot|decision", "aliases": STATES,
              "description": "Query current game state through MCP. These queries are unavailable in --offline mode."},
    "verify": {"usage": "verify state", "description": "Run a bounded live read-only snapshot check in this same MCP session; no game mutations or retries."},
    "timing": {"usage": "timing export", "description": "Refresh local timing snapshots for preceding commands; no game I/O."},
    "call": {"usage": "call [--dry-run] TOOL [JSON_OBJECT]",
             "description": "Protocol compatibility diagnostics only; normal gameplay uses named commands. Validate against tools TOOL inputSchema, then explicitly send once.",
             "dry_run": "Returns a schema-checked plan without sending the target tool or reading game state. Does not check gameplay prerequisites or confirm pending.",
             "examples": ['call get_runtime_status {}', 'call --dry-run get_units {}'],
             "json_input": "One strict JSON object; default {}. No shell expansion. Feed one command per line through stdin to compose scripts."},
    "quit": {"usage": "quit [--abandon] [--dry-run]",
             "description": "Normal quit refuses pending/unknown context. --abandon is the explicit escape: it closes the session, records the lost context and never retires or replays the game-side request.",
             "dry_run": "Shows whether exit would lose unresolved context; retains the session.",
             "examples": ["quit --abandon --dry-run", "quit"]},
}


def _command_help(line: str) -> str:
    words = line.split(maxsplit=2)
    if words and words[0] in GROUPS:
        if len(words) > 1 and re.fullmatch(r"[a-z][a-z-]*", words[1]):
            return f"help {words[0]} {words[1]}"
        return f"help {words[0]}"
    return "help state" if words and words[0] == "state" else "help"


class ObservedRead:
    """Expose stream closure while the foreground is waiting for terminal input."""
    def __init__(self, stream, closed: asyncio.Event):
        self.stream, self.closed = stream, closed

    async def __aenter__(self):
        await self.stream.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self.stream.__aexit__(*args)

    def __aiter__(self):
        return self

    async def __anext__(self):
        import anyio
        try:
            return await self.stream.receive()
        except (anyio.EndOfStream, anyio.ClosedResourceError, anyio.BrokenResourceError):
            self.closed.set()
            raise StopAsyncIteration


async def next_line(source: TextIO, closed: asyncio.Event, interrupted: threading.Event | None = None) -> str:
    reading = asyncio.create_task(readline(source, interrupted))
    disconnected = asyncio.create_task(closed.wait())
    try:
        done, _ = await asyncio.wait({reading, disconnected}, return_when=asyncio.FIRST_COMPLETED)
        if disconnected in done:
            raise CommandError("MCP_CLOSED", "MCP process/pipe closed; context cannot be resumed automatically", "FAIL")
        return reading.result()
    finally:
        reading.cancel()
        disconnected.cancel()
        await asyncio.gather(reading, disconnected, return_exceptions=True)


async def readline(source: TextIO, interrupted: threading.Event | None = None) -> str:
    # A daemon input reader lets a broken MCP transport unwind while stdin is
    # still open. The default executor would wait for that blocked read at exit.
    loop = asyncio.get_running_loop()
    future = loop.create_future()

    def deliver(value, error):
        if not future.done():
            if error:
                future.set_exception(error)
            else:
                future.set_result(value)

    def read():
        try:
            while True:
                try:
                    value = source.readline()
                except InterruptedError:
                    continue
                signalled = interrupted is not None and interrupted.is_set()
                if signalled:
                    interrupted.clear()
                # Windows console ^C can return zero bytes instead of raising.
                # Retry that terminal read; real EOF and piped EOF keep their
                # original explicit shutdown semantics. Never replace the MCP.
                if value == "" and source.isatty() and signalled:
                    continue
                break
            error = None
        except Exception as exc:
            value, error = None, exc
        try:
            loop.call_soon_threadsafe(deliver, value, error)
        except RuntimeError:
            pass

    threading.Thread(target=read, daemon=True, name="civ6-debug-input").start()
    return await future


def strict_json(value: str) -> dict:
    def pairs(items):
        result = {}
        for key, item in items:
            if key in result:
                raise ValueError(f"Duplicate key: {key}")
            result[key] = item
        return result

    def constant(value):
        raise ValueError(f"Non-JSON number: {value}")

    def number(value):
        import math
        result = float(value)
        if not math.isfinite(result):
            raise ValueError(f"Non-finite JSON number: {value}")
        return result

    try:
        result = json.loads(value, object_pairs_hook=pairs, parse_constant=constant, parse_float=number)
        if not isinstance(result, dict):
            raise ValueError("Arguments must be a JSON object")
        return result
    except ValueError as exc:
        raise CommandError("INVALID_JSON", str(exc)) from exc


def compact_result(result: dict) -> dict:
    """Drop only a provable duplicate; retain structured-only fields and errors."""
    content = result.get("content", [])
    structured = result.get("structuredContent")
    if (len(content) == 1 and content[0].get("type") == "text"
            and isinstance(structured, dict) and "result" in structured
            and structured["result"] == content[0].get("text")):
        remaining = {key: value for key, value in structured.items() if key != "result"}
        compact = {key: value for key, value in result.items() if key != "structuredContent"}
        if remaining:
            compact["structuredContent"] = remaining
        return compact
    return result


# Compatibility import for callers; interpretation has one owner.
from civ_mcp.results import command_disposition, explicit_outcome, result_error as tool_error


def _matches_action_confirmation(receipt, request_id) -> bool:
    if not request_id or not isinstance(receipt, dict):
        return False
    facts = receipt.get("data")
    return (receipt.get("kind") == "action" and receipt.get("status") == "confirmed"
            and isinstance(facts, dict) and facts.get("request_id") == request_id
            and (facts.get("submitted") is True
                 or (facts.get("submitted") is False and facts.get("noop") is True)))


def _owns_client_request(row: dict, token: str) -> bool:
    confirmations = row.get("confirmation_client_request_ids", [])
    return row.get("client_request_id") == token or (isinstance(confirmations, list) and token in confirmations)


def _matches_write_delivery(receipt, unknown: dict, session_id: str) -> bool:
    """Bind delivery to this RPC, and a confirming query to its original native action."""
    token = unknown.get("client_request_id")
    if (not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None or not isinstance(receipt, dict)
            or type(receipt.get("journal_id")) is not int or receipt["journal_id"] < 1
            or not isinstance(receipt.get("requests"), list)):
        return False
    rows = receipt["requests"]
    if (not all(isinstance(row, dict) and type(row.get("journal_id")) is int for row in rows)
            or not any(row["journal_id"] == receipt["journal_id"] for row in rows)):
        return False
    originals = [row for row in rows if _owns_client_request(row, token)]
    if len(originals) != 1 or originals[0].get("session_id") != session_id:
        return False
    original = originals[0]
    if (not isinstance(original.get("tool"), str)
            or original["journal_id"] <= 0 or operation(original["tool"]) is not operation(unknown["tool"])):
        return False
    outcome = explicit_outcome({"structuredContent": {"outcome": receipt.get("outcome")}})
    if outcome is None:
        return False
    action_id = original.get("action_request_id")
    if receipt.get("tool") == original.get("tool") and receipt["journal_id"] == original["journal_id"]:
        if outcome["kind"] != "action":
            return False
        if token != original.get("client_request_id"):
            return outcome["code"] is None and _matches_action_confirmation(outcome, action_id)
        if outcome["status"] == "not_submitted":
            return outcome["data"].get("submitted", False) is False
        if receipt["tool"] == "restart_run" and (receipt.get("retirement_reason") != "abandoned_run"
                                                 or outcome["data"].get("run_restarted") is not True):
            return False
        if action_id and "request_id" in outcome["data"] and outcome["data"]["request_id"] != action_id:
            return False
        return outcome["status"] == "confirmed" and outcome["code"] is None
    # An entity list may fail to parse *after* its independent owner already
    # confirmed the native action. Only the nested action outcome can prove it.
    confirmation = explicit_outcome({"structuredContent": {"outcome": outcome["data"].get("action_confirmation")}})
    return (receipt.get("tool") in {"get_units", "get_cities"} and receipt.get("checkpoint_recovery") is False
            and outcome["kind"] == "query" and confirmation is not None and confirmation["code"] is None
            and _matches_action_confirmation(confirmation, action_id))


@contextmanager
def keep_session_on_interrupt():
    previous = signal.getsignal(signal.SIGINT)
    interrupted = threading.Event()

    def interrupt(signum, frame):
        # The SDK isolates the child process group on POSIX. Do not cancel an
        # in-flight MCP call or replace its process when the terminal sends ^C.
        interrupted.set()
        print("\nSession retained; the current request continues. Use pending or quit when it returns.",
              file=sys.stderr, flush=True)

    signal.signal(signal.SIGINT, interrupt)
    try:
        yield interrupted
    finally:
        signal.signal(signal.SIGINT, previous)


class DebugSession:
    def __init__(self, client, evidence: Evidence, state: dict, emit: Callable[[dict], None], offline: bool,
                 *, developer: bool = False, shared_pending_path: Path | None = None, compact: bool = False):
        self.client, self.evidence, self.state, self.emit = client, evidence, state, emit
        self.offline = offline
        self.developer = developer
        self.compact = compact
        self.shared_pending_path = shared_pending_path
        self.sequence = 0
        self.tools = {}
        self.identity = None
        self.transport_unknown = None
        self.saved_write_delivery = None
        self.identity_lost = False
        from civ_mcp.devtools.turn_timing import TurnTiming
        self.timing = TurnTiming()
        self.command_events = None
        from civ_mcp.devtools.decision_display import DecisionDisplay
        self.decision_display = DecisionDisplay(evidence.summary["run_id"])

    def _evidence_error(self, name: str, error: OSError) -> dict:
        issue = {"file": name, "error": str(error)}
        count = self.state.get("evidence_write_failures", 0)
        self.state["evidence_write_failures"] = count + 1
        self.state["last_evidence_error"] = issue
        if count == 0:
            print(f"Evidence write failed for {name}: {error}", file=sys.stderr)
        return issue

    def _record_receipt(self, name: str, value: dict) -> dict | None:
        try:
            self.evidence.json(name, value)
        except OSError as error:
            return self._evidence_error(name + ".json", error)
        return None

    def event(self, event: str, **data) -> dict:
        if event in {"command_blocked", "tool_outcome_unknown"}:
            self.decision_display.invalidate("command_unconfirmed")
        self.sequence += 1
        value = {"event": event, "sequence": self.sequence, "run_id": self.evidence.summary["run_id"],
                 "timestamp": now(), **data}
        if self.command_events is not None:
            self.command_events.append(value)
        try:
            with (self.evidence.path / "debug.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        except OSError as error:
            value["event_log_error"] = self._evidence_error("debug.jsonl", error)
        self.emit(value)
        return value

    async def runtime(self) -> dict:
        try:
            result = await self.client.call_tool("get_runtime_status", {})
        except Exception as exc:
            raise CommandError(
                "RUNTIME_STATUS_UNAVAILABLE", f"Runtime identity and pending could not be verified ({exc}).",
                hint="Run pending again in this session once the Runtime responds. Keep any original uncertain write.",
            ) from exc
        value = strict_json("\n".join(item.text for item in result.content if item.type == "text"))
        if result.isError or value.get("schema_version") != 1 or value.get("scope") != "server_memory":
            raise CommandError("RUNTIME_STATUS_INVALID", "Server did not return its Runtime status envelope")
        session_id, process_id = value.get("session_id"), value.get("process_id")
        known_session = isinstance(session_id, str) and bool(session_id.strip())
        known_process = type(process_id) is int and process_id > 0
        if self.identity is not None and (
                (known_session and session_id != self.identity[0]) or
                (known_process and process_id != self.identity[1])):
            self.identity_lost = True
        if self.identity_lost:
            self.decision_display.invalidate("owner_changed")
            raise CommandError("SESSION_CHANGED", "Original server identity was lost; do not continue game commands")

        flags = value.get("pending")
        if (type(value.get("connected")) is not bool or not known_session or not known_process or not isinstance(flags, dict)
                or set(flags) != {"action", "turn", "diplomacy", "congress", "save", "replacement", "popup"}
                or any(type(flag) is not bool for flag in flags.values())
                or type(value.get("has_pending")) is not bool or value["has_pending"] != any(flags.values())):
            raise CommandError("RUNTIME_STATUS_INVALID", "Server did not return complete pending facts")
        requests = value.get("pending_requests", [])
        if not isinstance(requests, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("owner"), str)
                or not isinstance(row.get("next_command"), str) or not row["next_command"].strip()
                or "submitted" not in row or (row["submitted"] is not None and type(row["submitted"]) is not bool)
                for row in requests):
            raise CommandError("RUNTIME_STATUS_INVALID", "Server returned malformed pending recovery instructions")
        owners = [row["owner"] for row in requests]
        if len(set(owners)) != len(owners) or set(owners) != {owner for owner, active in flags.items() if active}:
            raise CommandError("RUNTIME_STATUS_INVALID", "Pending flags do not match the original request owners")
        recovery = value.get("crash_recovery")
        if recovery is not None and (not isinstance(recovery, dict)
                or recovery.get("status") not in {"pending", "settled", "unavailable"}
                or not isinstance(recovery.get("next_command"), str)):
            raise CommandError("RUNTIME_STATUS_INVALID", "Server returned malformed crash recovery facts")
        if self.identity is None:
            self.identity = (session_id, process_id)
        if self.shared_pending_path is not None:
            # Experimental hotseat has an additional cross-seat owner on disk.
            # Inspect it without clearing it or relabelling it as server memory.
            try:
                shared = json.loads(self.shared_pending_path.read_text(encoding="utf-8"))
                if not isinstance(shared, dict) or not shared:
                    raise ValueError("Expected a nonempty hotseat request")
            except FileNotFoundError:
                shared = None
            except (OSError, ValueError) as exc:
                raise CommandError("HOTSEAT_PENDING_UNKNOWN", f"Shared pending is unreadable: {exc}") from exc
            value["shared_pending"] = shared
        self.state["runtime"] = value
        if self.transport_unknown:
            self.decision_display.invalidate("transport_unknown")
        self._record_receipt("runtime-status", value)
        return value

    async def start(self):
        tools = await self.client.list_tools()
        self.evidence.json("debug-tools", tools.model_dump(mode="json"))
        self.tools = {tool.name: tool for tool in tools.tools if self.developer or tool.name != "run_lua"}
        if "get_runtime_status" not in self.tools:
            raise CommandError("RUNTIME_STATUS_MISSING", "Reload the current server code before debugging")
        value = await self.runtime()
        self.event("session_ready", runtime=value, offline=self.offline, compact=self.compact, help="help [TOPIC [COMMAND]]")

    async def acknowledge_runtime_result(self, receipt_id: int):
        try:
            result = await self.client.call_tool("ack_runtime_result", {"receipt_id": receipt_id})
        except Exception as exc:
            raise CommandError("RUNTIME_ACK_FAILED", "The Runtime delivery acknowledgement was interrupted",
                               hint="Run pending to inspect the retained receipt before any new write.") from exc
        outcome = explicit_outcome(result.model_dump(mode="json"))
        if result.isError or not outcome or outcome["data"].get("acknowledged") != receipt_id:
            raise CommandError("RUNTIME_ACK_FAILED", "Runtime did not acknowledge the exact stored result",
                               hint="Run pending to inspect the retained receipt before any new write.")

    async def recover_write_delivery(self, runtime: dict) -> dict | None:
        if runtime.get("supports_client_request_id") is not True or "crash_recovery" not in runtime:
            return None
        recovery = runtime["crash_recovery"]
        proof = self.saved_write_delivery
        if recovery is not None:
            receipt = recovery.get("receipt")
            original = self.transport_unknown
            abandonment = original.get("abandonment") if original else None
            if abandonment and isinstance(receipt, dict) and receipt.get("retirement_reason") == "abandoned_run":
                original = abandonment
            if (recovery["status"] != "settled"
                    or not _matches_write_delivery(receipt, original, runtime["session_id"])):
                return None
            proof = {"lost_write": self.transport_unknown, "runtime_receipt": receipt}
            if self._record_receipt("transport-recovered", proof) is not None:
                raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the original write result. Run pending.")
            self.saved_write_delivery = proof
            await self.acknowledge_runtime_result(receipt["journal_id"])
        elif proof is None:
            return None
        # With no receipt, only our already recorded proof can resolve a lost
        # acknowledgement reply. runtime() verifies the same process/session.
        self.transport_unknown = None
        self.saved_write_delivery = None
        self.state.pop("transport_unknown", None)
        return proof

    async def call(self, tool: str, arguments: dict, *, dry_run: bool = False,
                   changes: bool = False, since: str | None = None, help_command: str = "help"):
        if tool == "run_lua" and not self.developer:
            raise CommandError("DEVELOPER_MODE_REQUIRED", "Arbitrary Lua is unavailable in gameplay sessions",
                               hint="Use named gameplay commands. Only an explicitly authorized diagnostic session starts with civ6 debug --developer.")
        if tool in {"begin_hotseat_turn", "end_hotseat_turn", "hotseat_actions"} and tool not in self.tools:
            raise CommandError("HOTSEAT_MODE_REQUIRED", "Native hotseat commands require the dedicated controller",
                               hint="Use the authorized existing run with civ6 debug --hotseat-seat N --hotseat-run DIR; normal turn end cannot hand off a human seat.")
        if tool not in self.tools:
            raise CommandError("UNKNOWN_TOOL", f"Unknown tool: {tool}; use tools")
        # Validate before sending even for normal calls, so invalid arguments have
        # stable field paths and repair instructions rather than opaque RPC text.
        from jsonschema import Draft202012Validator
        from referencing import Registry
        schema = self.tools[tool].inputSchema
        errors = list(Draft202012Validator(schema, registry=Registry()).iter_errors(arguments))
        issues = [{"path": list(error.absolute_path), "rule": error.validator,
                   "message": error.message} for error in errors]
        if not issues:
            issues.extend(validate_arguments(tool, arguments))
        if issues:
            raise CommandError("INVALID_TOOL_ARGUMENT", f"{tool}: {issues[0]['message']}",
                hint=f"No game action was submitted. Run {help_command}; correct the fields in details.issues and preview again.",
                details={"tool": tool, "issues": issues})
        capability = operation(tool)
        readonly = (capability.readonly if tool in OPERATIONS else
                    bool(self.tools[tool].annotations and self.tools[tool].annotations.readOnlyHint is True))
        abandonment = tool == "restart_run" and arguments.get("abandon_current_run") is True
        transport_blocked = self.identity_lost or (self.transport_unknown and (
            not abandonment or self.transport_unknown.get("abandonment") or self.transport_unknown["tool"] == "restart_run"))
        if dry_run:
            self.event("dry_run", tool=tool, arguments=arguments, schema_valid=True, static_arguments_valid=True,
                       potentially_mutating=not bool(readonly), would_send=False,
                       local_policy_allows_execution=not (self.offline and tool not in OFFLINE_TOOLS)
                           and not bool(transport_blocked and not readonly),
                       scope="schema_only", pending_checked=False,
                       hint="Preview checks input schema and static argument combinations only. Query current state before using IDs/coordinates; Runtime still enforces pending and game rules.")
            return
        if self.offline and tool not in OFFLINE_TOOLS:
            raise CommandError("OFFLINE_ONLY", f"{tool} is unavailable in --offline sessions")
        if transport_blocked and not readonly:
            raise CommandError(
                "TRANSPORT_UNRESOLVED",
                "An RPC outcome/identity is unknown; only read-only inspection is allowed",
                hint="Inspect current state with reads; if the original outcome cannot be confirmed, "
                     "close this session explicitly with quit --abandon (records the lost context) "
                     "or keep it for evidence. Never start a second controller for the same game.",
            )
        runtime = await self.runtime()
        if abandonment and (runtime.get("crash_recovery") or {}).get("status") == "settled":
            raise CommandError("RUNTIME_ACK_REQUIRED", "Deliver the previous terminal result before starting a new run.",
                               hint="Run pending and acknowledge the retained receipt first.")
        self.decision_display.before_call(tool)
        if operation(tool).reject_shared_pending and runtime.get("shared_pending"):
            raise CommandError("VERIFY_PENDING", "A shared hotseat request still owns this run",
                               hint="Inspect pending and confirm its original intent; a snapshot cannot retire or bypass the shared request.")
        binding = {}
        if (not readonly and capability.game_io and tool in OPERATIONS
                and runtime.get("supports_client_request_id") is True):
            binding["client_request_id"] = uuid4().hex
        request = self.event("tool_started", tool=tool, arguments=arguments, **binding)
        if "event_log_error" in request and capability.may_confirm_pending:
            raise CommandError("EVIDENCE_UNAVAILABLE", "The operation was stopped before sending because its start could not be recorded.",
                               hint="Restore write access to debug.jsonl, then use pending to check the same session.")
        if abandonment and self.transport_unknown:
            if not binding:
                raise CommandError("TRANSPORT_UNRESOLVED", "This Runtime cannot bind an explicit restart to its delivery.")
            restart = {"tool": tool, "arguments": arguments, "request_sequence": request["sequence"], **binding}
            if self._record_receipt("transport-unknown", {**self.transport_unknown, "abandonment": restart}):
                raise CommandError("EVIDENCE_UNAVAILABLE", "Could not retain the original uncertain intent before abandoning the run.")
            self.transport_unknown["abandonment"] = restart
        self.state["tool_calls"] += 1
        try:
            # No retries, process replacement or client-side action confirmation.
            metadata = {"meta": {"civ6/requestId": binding["client_request_id"]}} if binding else {}
            result = await self.client.call_tool(tool, arguments, **metadata)
        except Exception as exc:
            unknown = {"tool": tool, "arguments": arguments, "request_sequence": request["sequence"], **binding,
                       "error": f"{type(exc).__name__}: {exc}"}
            if readonly and not capability.may_confirm_pending:
                self.event("tool_outcome_unknown", request=request["sequence"], **unknown,
                           status="query_unavailable", submitted=False, next_command="pending",
                           hint="The query reply was lost. No game action was submitted or confirmed. "
                                "Run pending in this session to check the same Runtime before continuing.")
                return None
            if readonly:
                action = next((item for item in runtime.get("pending_requests", [])
                               if item["owner"] == "action"), {})
                if action.get("request_id"):
                    unknown["action_request_id"] = action["request_id"]
            evidence_error = None
            if self.transport_unknown is None:
                self.transport_unknown = unknown
                self.state["transport_unknown"] = unknown
                evidence_error = self._record_receipt("transport-unknown", unknown)
            self.event("tool_outcome_unknown", request=request["sequence"], **unknown,
                       status="confirmation_unknown" if readonly else "submission_unknown",
                       submitted=False if readonly else None, next_command="pending",
                       **({"evidence_error": evidence_error} if evidence_error is not None else {}),
                       hint="Run pending in this session and inspect the original request. "
                            "A confirming query may have confirmed an earlier action; a write may have run. "
                            "Do not replay the original action blindly.")
            return None
        displayed = result.model_dump(mode="json")
        evidence_error = self._record_receipt(f"debug-response-{request['sequence']:06}", displayed)
        error = tool_error(tool, result)
        outcome = explicit_outcome(displayed)
        disposition = command_disposition(tool, arguments, displayed, error, readonly=readonly, help_command=help_command)
        if self.transport_unknown and outcome and capability.may_confirm_pending and readonly:
            action_id = self.transport_unknown.get("action_request_id")
            receipt = outcome["data"].get("action_confirmation")
            if _matches_action_confirmation(receipt, action_id):
                disposition.update(next_command="pending",
                                   hint="No new action was submitted. Run pending to verify the original receipt and release the CLI gate.")
        if ((tool == "get_decision_context" and (error or not outcome or outcome["status"] != "ready"))
                or (outcome and outcome["status"] == "unknown")):
            self.decision_display.invalidate("command_unconfirmed")
        if changes and tool == "get_decision_context" and not self.transport_unknown and not self.identity_lost:
            from civ_mcp.devtools.decision_display import project_result
            displayed = project_result(self.decision_display, displayed, arguments=arguments,
                                       owner=self.identity, since=since)
        if self.compact:
            displayed = compact_result(displayed)
        event = self.event("tool_result", request=request["sequence"], tool=tool,
                           is_error=error is not None, protocol_is_error=bool(result.isError),
                           error=error, result=displayed, disposition=disposition, hint=disposition["hint"],
                           **({"evidence_error": evidence_error} if evidence_error is not None else {}))
        receipt_id = (result.structuredContent or {}).get("runtime_receipt")
        if abandonment and self.transport_unknown:
            if outcome and outcome["status"] == "not_submitted" and outcome["data"].get("submitted") is False:
                self.transport_unknown.pop("abandonment", None)
            elif outcome and outcome["data"].get("run_restarted") is True and evidence_error is None and "event_log_error" not in event:
                await self.recover_write_delivery(await self.runtime())
            return result
        if (type(receipt_id) is int and evidence_error is None and "event_log_error" not in event
                and not (self.transport_unknown or {}).get("client_request_id")):
            await self.acknowledge_runtime_result(receipt_id)
        return result

    async def verify_state(self, *, expected_turn: int | None = None, expected_civilization: str | None = None):
        from civ_mcp.devtools.live import verify_session
        return await verify_session(self, expected_turn=expected_turn, expected_civilization=expected_civilization)

    async def close_request(self, abandon: bool, eof: bool = False, *, dry_run: bool = False) -> bool:
        try:
            runtime = await self.runtime()
            unresolved = (runtime["has_pending"] or bool(runtime.get("shared_pending"))
                          or bool(runtime.get("crash_recovery")) or bool(self.transport_unknown))
        except Exception as exc:
            unresolved = True
            self.state["close_status_error"] = f"{type(exc).__name__}: {exc}"
        if dry_run:
            self.event("dry_run", operation="quit", abandon=abandon, would_exit=abandon or not unresolved,
                       would_lose_context=unresolved, would_send=False, session_retained=True)
            return False
        if unresolved and not abandon and not eof:
            error = CommandError("PENDING_ON_EXIT", "Session retained; unresolved context prevents normal exit")
            self.event("command_blocked", **(error.as_dict() | {
                "submitted": False, "next_command": "pending",
                "hint": "The session is still open. Run pending to inspect the original request before retrying quit.",
            }))
            return False
        self.state.update(unresolved_on_exit=unresolved,
                          exit_reason="eof_unresolved" if eof and unresolved else "abandoned" if abandon and unresolved else "eof" if eof else "quit")
        self.event("session_closing", unresolved=unresolved, reason=self.state["exit_reason"],
                   transport_unknown=self.transport_unknown)
        return True

    async def execute_command(self, line: str) -> bool:
        """Frame timing around the entire command, including verification RPCs."""
        started, tick = time.time(), time.monotonic()
        self.command_events = []
        first = self.event("command", input=line.rstrip("\r\n"))
        try:
            return await self.command(line)
        except Exception as exc:
            error = exc if isinstance(exc, CommandError) else CommandError(type(exc).__name__, str(exc))
            may_have_submitted = any(event["event"] == "tool_started" and "event_log_error" not in event
                                     and not operation(event["tool"]).readonly
                                     for event in self.command_events)
            command = _command_help(line) if error.code.startswith("INVALID_") else "pending"
            submission = "Submission is unverified." if may_have_submitted else "No game action was submitted."
            self.event("command_blocked", **(error.as_dict() | {
                "submitted": None if may_have_submitted else False, "next_command": command,
                "hint": f"{submission} {error.hint} Run {command}.",
            }))
            return False
        finally:
            events, self.command_events = self.command_events, None
            try:
                previous = len(self.timing.commands)
                self.timing.observe({"request_id": f"{first['run_id']}:{first['sequence']}", "actor": "cli",
                                     "command": line.rstrip("\r\n"), "started": started, "finished": time.time(),
                                     "started_monotonic": tick, "finished_monotonic": time.monotonic(),
                                     "state": "response_received", "events": events})
                if len(self.timing.commands) > previous:
                    with (self.evidence.path / "command-timing.jsonl").open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(self.timing.commands[-1], ensure_ascii=False, allow_nan=False) + "\n")
                self.timing.checkpoint(self.evidence.path)
            except Exception as error:
                # Never change a game receipt, discard pending, or append an
                # unframed stdout event because optional statistics failed.
                print(f"Timing export failed: {error}", file=sys.stderr)

    async def command(self, line: str) -> bool:
        parts = line.strip().split(maxsplit=2)
        if not parts:
            return False
        head = parts[0]
        if head in GROUPS:
            try:
                intent = parse_command(line)
            except HelpRequested as help_request:
                self.event("help", topic=head, **help_request.document)
            else:
                if intent.execute:
                    # A single explicit intent: schema failure raises before submission.
                    # The real call retains every policy and Runtime gate.
                    await self.call(intent.tool, intent.arguments, dry_run=True, help_command=_command_help(line))
                await self.call(intent.tool, intent.arguments, dry_run=intent.dry_run,
                                changes=intent.changes, since=intent.since, help_command=_command_help(line))
        elif head == "verify" and parts == ["verify", "state"]:
            await self.verify_state()
        elif head == "timing" and parts == ["timing", "export"]:
            try:
                report = self.timing.checkpoint(self.evidence.path, force=True)
            except OSError as error:
                raise CommandError("EVIDENCE_UNAVAILABLE", f"Cannot write timing snapshots: {error}",
                                   hint="Restore access to the evidence directory, then run timing export.") from error
            self.event("timing_exported", command_count=report["command_count"],
                       directory=str(self.evidence.path))
        elif head in HELP and parts == [head, "--help"]:
            self.event("help", topic=head, **HELP[head])
        elif head in {"help", "--help"}:
            try:
                help_words = shlex.split(line)
            except ValueError as error:
                raise CommandError("INVALID_DEBUG_ARGUMENT", str(error),
                                   hint="Close the quoted help name; for example: help city list.") from error
            if len(help_words) > 3:
                raise CommandError("INVALID_DEBUG_COMMAND", "Use help [TOPIC [COMMAND]] without action arguments",
                                   hint="For example: help city list. Help only inspects local command syntax.")
            topic = help_words[1] if len(help_words) >= 2 else "overview"
            if topic in GROUPS:
                if len(help_words) == 3:
                    try:
                        parse_command(shlex.join([topic, help_words[2], "--help"]))
                    except HelpRequested as help_request:
                        self.event("help", topic=topic, **help_request.document)
                else:
                    self.event("help", topic=topic, **domain_parser(topic).help_document())
                return False
            if topic not in HELP or len(help_words) == 3:
                raise CommandError("INVALID_DEBUG_COMMAND", f"Unknown help topic: {topic}")
            self.event("help", topic=topic, **HELP[topic])
        elif head == "tools" and len(parts) <= 2:
            if len(parts) == 1:
                self.event("tools", tools=sorted(self.tools))
            elif parts[1] in self.tools:
                self.event("tool_schema", tool=self.tools[parts[1]].model_dump(mode="json"))
            else:
                raise CommandError("UNKNOWN_TOOL", f"Unknown tool: {parts[1]}")
        elif head == "pending" and len(parts) == 3 and parts[1] == "--probe" and re.fullmatch(r"[1-9][0-9]{0,18}", parts[2]):
            await self.call("probe_runtime_action", {"journal_id": int(parts[2])})
        elif head == "pending" and len(parts) == 3 and parts[1] == "--ack" and re.fullmatch(r"[1-9][0-9]{0,18}", parts[2]):
            receipt_id = int(parts[2])
            runtime = await self.runtime()
            recovery = runtime.get("crash_recovery") or {}
            receipt = recovery.get("receipt") if recovery.get("status") == "settled" else None
            if not isinstance(receipt, dict) or receipt.get("journal_id") != receipt_id:
                raise CommandError("RUNTIME_ACK_FAILED", "No exact settled result for this ID. Run pending.")
            if self._record_receipt(f"runtime-recovered-{receipt_id}", receipt) is not None:
                raise CommandError("EVIDENCE_UNAVAILABLE", "Could not save the recovered Runtime result. Run pending.")
            recovered = None
            if self.transport_unknown and (self.transport_unknown.get("client_request_id") or self.transport_unknown.get("abandonment")):
                recovered = await self.recover_write_delivery(runtime)
            if recovered is None:
                await self.acknowledge_runtime_result(receipt_id)
            self.event("runtime_result_acknowledged", journal_id=receipt_id, recovered_confirmation=recovered)
        elif head == "pending" and len(parts) == 1:
            runtime = await self.runtime()
            requests = runtime.get("pending_requests", [])
            command = requests[0]["next_command"] if requests else "turn status" if runtime["has_pending"] else None
            if runtime.get("crash_recovery"):
                command = runtime["crash_recovery"]["next_command"]
            recovered = None
            evidence_error = None
            if self.transport_unknown and (self.transport_unknown.get("client_request_id") or self.transport_unknown.get("abandonment")):
                recovered = await self.recover_write_delivery(runtime)
                if recovered is not None:
                    runtime = await self.runtime()
                    remaining = runtime.get("crash_recovery") or next(iter(runtime["pending_requests"]), {})
                    command = remaining.get("next_command")
                elif not runtime.get("crash_recovery"):
                    command = next((row["next_command"] for row in requests
                                    if self.transport_unknown.get("client_request_id") and _owns_client_request(row, self.transport_unknown["client_request_id"])
                                    and row["next_command"] in {"unit list", "city list"}), "state overview")
            elif self.transport_unknown:
                unknown = self.transport_unknown
                action_id = unknown.get("action_request_id")
                receipt = runtime.get("last_action_confirmation")
                same_action_pending = action_id and any(
                    item["owner"] == "action" and item.get("request_id") == action_id for item in requests)
                if not same_action_pending and _matches_action_confirmation(receipt, action_id):
                    recovered = {"lost_query": unknown, "action_confirmation": receipt}
                    self.transport_unknown = None
                    self.state.pop("transport_unknown", None)
                    evidence_error = self._record_receipt("transport-recovered", recovered)
                    recovery = runtime.get("crash_recovery")
                    if recovery and recovery["status"] == "settled" and evidence_error is None:
                        stored = recovery["receipt"]
                        delivery = (stored["outcome"] or {}).get("data", {}).get("action_confirmation")
                        if _matches_action_confirmation(delivery, action_id):
                            await self.acknowledge_runtime_result(stored["journal_id"])
                            runtime = await self.runtime()
                            command = None
                elif same_action_pending:
                    command = "city list" if unknown["tool"] == "get_cities" else "unit list"
                else:
                    command = (requests[0].get("inspect_command", "turn status") if requests else "state overview")
            self.event("pending", runtime=runtime, transport_unknown=self.transport_unknown, next_command=command,
                       recovered_confirmation=recovered,
                       **({"evidence_error": evidence_error} if evidence_error is not None else {}))
        elif head == "state" and len(parts) == 2 and parts[1] in STATES:
            await self.call(STATES[parts[1]], {})
        elif head == "call" and len(parts) >= 2:
            tail = line.strip()[len(head):].strip()
            dry_run = tail.split(maxsplit=1)[0] == "--dry-run"
            if dry_run:
                tail = tail[len("--dry-run"):].strip()
            call_parts = tail.split(maxsplit=1)
            if not call_parts:
                raise CommandError("INVALID_DEBUG_COMMAND", "Missing TOOL after call --dry-run")
            await self.call(call_parts[0], strict_json(call_parts[1]) if len(call_parts) == 2 else {}, dry_run=dry_run)
        elif head == "quit":
            options = line.strip().split()[1:]
            if len(options) != len(set(options)) or set(options) - {"--abandon", "--dry-run"}:
                raise CommandError("INVALID_DEBUG_COMMAND", "quit accepts --abandon and --dry-run at most once")
            return await self.close_request("--abandon" in options, dry_run="--dry-run" in options)
        else:
            raise CommandError("INVALID_DEBUG_COMMAND", "Use help for foreground session commands")
        return False


async def serve(evidence: Evidence, state: dict, *, offline: bool, timeout: float,
                source: TextIO | None, emit: Callable[[dict], None], server=None, driver=None,
                developer: bool = False, shared_pending_path: Path | None = None, compact: bool = False,
                interrupted: threading.Event | None = None) -> str:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    state.update(tool_calls=0, mcp_session_closed=False, offline=offline, developer=developer, compact=compact)
    params = server or StdioServerParameters(command=sys.executable,
        args=["-X", "utf8", "-B", "-m", "civ_mcp"], cwd=str(evidence.project),
        env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                 CIV6_KNOWLEDGE_DIR=str(evidence.project / "civ6_knowledge")))
    evidence.json("debug-process", {"command": [params.command, *params.args], "cwd": str(params.cwd),
                                   "rpc_timeout_seconds": timeout, "offline": offline})
    opened = False
    debug = None
    try:
        with (evidence.path / "debug-stderr.log").open("w", encoding="utf-8") as errors:
            async with stdio_client(params, errlog=errors) as (read, write):
                opened = True
                closed = asyncio.Event()
                async with ClientSession(ObservedRead(read, closed), write, read_timeout_seconds=timedelta(seconds=timeout)) as client:
                    initialized = await client.initialize()
                    evidence.json("debug-initialize", initialized.model_dump(mode="json"))
                    debug = DebugSession(client, evidence, state, emit, offline,
                                         developer=developer, shared_pending_path=shared_pending_path, compact=compact)
                    await debug.start()
                    if driver is not None:
                        status = await driver(debug)
                        await debug.close_request(False, eof=True)
                        return "BLOCKED" if state["unresolved_on_exit"] else status
                    while True:
                        if source.isatty():
                            print("civ6> ", file=sys.stderr, end="", flush=True)
                        line = await next_line(source, closed, interrupted)
                        if not line:
                            if await debug.close_request(False, eof=not source.isatty()):
                                break
                            continue
                        if await debug.execute_command(line):
                            break
    finally:
        state["mcp_session_closed"] = opened
        state["context_lost"] = state.get("unresolved_on_exit", True)
        if debug is not None:
            try:
                debug.timing.checkpoint(evidence.path, force=True)
            except Exception as error:
                print(f"Timing export failed: {error}", file=sys.stderr)
    return "BLOCKED" if state["unresolved_on_exit"] else "PASS"


def hotseat_server(project: Path, seat: int, run: Path):
    """Reuse the existing experiment; never replace it with single-player end_turn."""
    from mcp import StdioServerParameters

    run = run.expanduser().resolve()
    if not (run / "evidence/patch-manifest.json").is_file():
        raise CommandError("HOTSEAT_MANIFEST_REQUIRED", "Hotseat requires its existing verified experimental run",
                           hint="Choose the authorized two-human-seat run containing evidence/patch-manifest.json; this command does not create or apply patches.")
    pending = run / "evidence/shared-pending.json"
    if pending.exists():
        raise CommandError("HOTSEAT_PENDING_UNKNOWN", "An existing hotseat request still owns this run",
                           hint="Retain its original CLI/controller and confirm the original request; a new process cannot take ownership.")
    return StdioServerParameters(command=sys.executable,
        args=["-X", "utf8", "-B", str(project / "scripts/hotseat_agent.py"), "--seat", str(seat), "--run", str(run)],
        cwd=str(project), env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                                  CIV6_KNOWLEDGE_DIR=str(project / "civ6_knowledge"))), pending


def run_debug(evidence: Evidence, state: dict, *, offline: bool, timeout: float,
              developer: bool = False, hotseat_seat: int | None = None, hotseat_run: Path | None = None,
              compact: bool = False) -> str:
    check_interpreter(evidence.project)
    server, shared_pending = None, None
    if (hotseat_seat is None) != (hotseat_run is None):
        raise CommandError("INVALID_ARGUMENT", "--hotseat-seat and --hotseat-run must be supplied together")
    if hotseat_seat is not None:
        if offline or developer:
            raise CommandError("INVALID_ARGUMENT", "Hotseat cannot be combined with --offline or --developer")
        server, shared_pending = hotseat_server(evidence.project, hotseat_seat, hotseat_run)
    evidence.summary.update(mode="offline" if offline else "debug", game_verification="not_run" if offline else "unverified",
                            event="session_closed")
    evidence.save()

    def emit(value):
        print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)

    with keep_session_on_interrupt() as interrupted:
        options = {"developer": developer, "shared_pending_path": shared_pending, "interrupted": interrupted,
                   "compact": compact}
        if server is not None:
            options["server"] = server
        return run_session(serve(evidence, state, offline=offline, timeout=timeout, source=sys.stdin, emit=emit,
                                 **options))


def run_session(operation):
    """Keep actionable protocol errors when the SDK wraps task groups."""
    try:
        return asyncio.run(operation)
    except ExceptionGroup as group:
        def leaf(error):
            if isinstance(error, CommandError):
                return error
            if isinstance(error, BaseExceptionGroup):
                for child in error.exceptions:
                    found = leaf(child)
                    if found:
                        return found
            return None
        error = leaf(group)
        if error:
            raise error from group
        raise
