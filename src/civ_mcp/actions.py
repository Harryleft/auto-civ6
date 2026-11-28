"""Single submission and evidence-based confirmation for tracked game actions.

This module owns the pending intent. A transport acknowledgement is neither
completion nor permission to replay; each action keeps its native evidence.
"""
from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from contextvars import ContextVar
from uuid import uuid4
from dataclasses import dataclass, field
from typing import Callable
from collections.abc import Awaitable, Mapping
from types import MappingProxyType

from civ_mcp import lua as lq
from civ_mcp.lua._helpers import native_civilization, native_game_identity, native_integer
from civ_mcp.connection import GameConnection, LuaError
from civ_mcp.results import ResultText
from civ_mcp.submission import complete_submission, continue_submission, enter_submission, observe_submission
from civ_mcp.native_action_recovery import NativePurchaseWitness
from civ_mcp.crash_effects import NativeEffectWitness

# Bind a single native action to the currently executing CLI write. Direct
# GameState callers and read-only confirmations have no dispatch context.
bind_live_action: ContextVar[Callable[[str, str], None] | None] = ContextVar("bind_live_action", default=None)


@dataclass(frozen=True)
class _ActionEvidence:
    """Domain receipt rules; the lifecycle alone owns submission and retirement.

    The confirmation callbacks interpret native rows. They must not submit
    commands or change lifecycle state. An explicit confirmation entry blocks
    other tools from consuming a pending receipt.
    """
    tool: str
    entrypoint: str
    accepted: tuple[str, ...]
    refused: str | None
    confirm: Callable[[list[str], str], str | None]
    guidance: str = "Run pending for the original confirmation route. Do not resubmit. "
    explicit_confirmation: bool = False
    tool_action: str | None = None
    noops: tuple[str, ...] = ()
    legacy_terminal: tuple[str, ...] = ()
    prepare_confirmation: Callable[[str, list[str]], str | None] | None = None
    invalidates_scope: Callable[[list[str]], bool] | None = None
    probe_without_ack: bool = True
    ack_proves_submission: bool = True
    completes_journal_request: bool = True


@dataclass(frozen=True)
class ActionIntent:
    """Facts needed to identify reentry before preparing another native action."""
    kind: str
    entity: tuple[str, int] | None
    intent: tuple | None = None
    details: Mapping = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))


@dataclass(frozen=True)
class ActionContinuation:
    """An explicit owner's unstarted native stage; never used by confirm()."""
    ready: Callable[[list[str]], bool]
    code: str
    steps: int
    label: str


@dataclass(frozen=True)
class ActionPlan:
    """Domain observations and evidence, without mutable lifecycle state.

    Scope is captured by execute and bound by this owner. Domains supply only
    their native observation/submission protocols; they cannot initialize or
    mutate pending observations, confirmation or invalidation flags.
    """
    kind: str
    entity: tuple[str, int]
    query: str
    context: str = "read"
    success: str = ""
    details: Mapping = field(default_factory=dict)
    intent: tuple | None = None
    evidence: _ActionEvidence = field(kw_only=True)
    submit_context: str = "write"
    gamecore_query: str | None = None
    continuation: ActionContinuation | None = None
    recovery: NativePurchaseWitness | NativeEffectWitness | None = None

    def __post_init__(self):
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))


@dataclass(frozen=True)
class PendingActionView:
    kind: str
    entity: tuple[str, int]
    owner: int | None
    intent: tuple | None
    acknowledged: bool
    request_id: str
    submitted: bool | None


@dataclass
class _PendingAction:
    kind: str
    entity: tuple[str, int]
    query: str
    context: str = "read"
    success: str = ""
    acknowledged: bool = False
    identity: tuple[str, int] | None = None
    turn: int | None = None
    owner: int | None = None
    details: dict = field(default_factory=dict)
    observed: list[str] = field(default_factory=list)
    scope_confirmable: bool = False
    confirmed: str | None = None
    intent: tuple | None = None
    evidence: _ActionEvidence | None = None
    # FireTuner names contexts read (GameCore) / write (InGame); a GameCore
    # mutation still uses the same pending owner and single-submission guard.
    submit_context: str = "write"
    # Inquisition's authoritative flag lives in GameCore while its exact
    # command/removal receipt lives in InGame. None keeps the ordinary path.
    gamecore_query: str | None = None
    continuation: ActionContinuation | None = None
    request_id: str = field(default_factory=lambda: uuid4().hex)
    journal_id: int | None = None
    recovery: NativePurchaseWitness | NativeEffectWitness | None = None

    @property
    def submitted(self) -> bool | None:
        if self.acknowledged and (self.evidence is None or self.evidence.ack_proves_submission):
            return True
        return None


@dataclass(frozen=True)
class _ActionScope:
    civilization: str
    seed: int
    turn: int
    owner: int

    @classmethod
    def from_fields(cls, civilization: str, seed: str, turn: str, owner: str) -> _ActionScope:
        """Validate native facts before either capturing or invalidating scope."""
        _, seed_value = native_game_identity(civilization, seed)
        return cls(civilization, seed_value, native_integer(turn, minimum=0),
                   native_integer(owner, minimum=0, maximum=63))

    @property
    def identity(self) -> tuple[str, int]:
        return self.civilization.removeprefix("CIVILIZATION_").lower(), self.seed

    def guard(self, code: str) -> str:
        # A fresh read alone cannot prevent a turn/world change before dispatch.
        # This guard must precede even witness/listener installation.
        return f'''-- ACTION_SUBMIT_SCOPE|{self.civilization}|{self.seed}|{self.turn}|{self.owner}
do
    local ok, scope = pcall(function()
        local owner = Game.GetLocalPlayer()
        return {{PlayerConfigurations[owner]:GetCivilizationTypeName(),
                GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),
                Game.GetCurrentGameTurn(), owner}}
    end)
    if not ok or scope[1] ~= "{self.civilization}" or scope[2] ~= {self.seed}
            or scope[3] ~= {self.turn} or scope[4] ~= {self.owner} then
        print("ERR:ACTION_SCOPE_NO_SUBMIT|Native action scope changed or unavailable")
        print("{lq.SENTINEL}")
        return
    end
end
{code}'''


def _scope_probe(tag: str, *, bound_owner: int | None = None, game_identity: bool = False) -> str:
    # Preserve native types before serialization: tostring("42") otherwise
    # makes an unavailable numeric getter indistinguishable from a valid fact.
    # Read independently: an unavailable seed must not hide a changed turn.
    identity_row = 'print("GAMESEED|" .. civ .. "|" .. tostring(seed))' if game_identity else ''
    # Confirmation already knows whose civilization the request belongs to.
    # Reading that player does not depend on a readable current local player.
    civilization_owner = 'owner' if bound_owner is None else str(bound_owner)
    return f'''
do
    local function integer(value)
        return type(value)=="number" and value==value and math.abs(value)<math.huge and value==math.floor(value)
    end
    local function read(getter, valid)
        local ok,value=pcall(getter)
        if ok and valid(value) then return value end
        return ""
    end
    local owner=read(function() return Game.GetLocalPlayer() end,
        function(value) return integer(value) and value>=0 and value<=63 end)
    local civ=read(function() return PlayerConfigurations[{civilization_owner}]:GetCivilizationTypeName() end,
        function(value) return type(value)=="string" and value:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil end)
    local seed=read(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") end,integer)
    local turn=read(function() return Game.GetCurrentGameTurn() end,
        function(value) return integer(value) and value>=0 end)
    print("{tag}|" .. civ .. "|" .. tostring(seed) .. "|" .. tostring(turn) .. "|" .. tostring(owner))
    {identity_row}
end
'''


_SCOPE_REFUSAL = "ERR:ACTION_SCOPE_NO_SUBMIT|Native action scope changed or unavailable"


def _submission_receipt(lines: list[str]) -> str | None:
    receipts = [line for line in lines if line.startswith(("OK:", "ERR:", "MAYBE:"))]
    if len(receipts) != 1:
        return None
    receipt = receipts[0]
    if receipt.startswith("ERR:ACTION_SCOPE_NO_SUBMIT") and lines != [_SCOPE_REFUSAL]:
        return None
    return receipt


def _native_refusal_code(receipt: str) -> str | None:
    if receipt.startswith("ERR:"):
        match = re.match(r"^ERR:(?:ERR:)?([A-Z][A-Z0-9_]*)(?=[|\s]|$)", receipt)
        return match[1] if match else "TOOL_REPORTED_ERROR"
    return None


def preparation_refusal(lines: list[str]) -> ResultText:
    """Interpret a refused or incomplete native read before the target action."""
    receipt = _submission_receipt(lines)
    code = _native_refusal_code(receipt) if receipt else None
    message = (f"Error: {receipt[4:]}" if code else
               "Error: ACTION_PREPARATION_FAILED|Native preparation facts missing or ambiguous.")
    return ResultText(message, kind="action", status="not_submitted",
                      code=code or "ACTION_PREPARATION_FAILED", data={"submitted": False})


class ActionLifecycle:
    def __init__(self, connection: GameConnection):
        self.conn = connection
        self.pending: _PendingAction | None = None
        self.last_confirmation: ResultText | None = None
        self.record_native_action = None

    @property
    def view(self) -> PendingActionView | None:
        pending = self.pending
        return (PendingActionView(pending.kind, pending.entity, pending.owner, pending.intent,
                                  pending.acknowledged, pending.request_id, pending.submitted)
                if pending is not None else None)

    @property
    def tool(self) -> str | None:
        pending = self.pending
        if pending is None:
            return None
        if pending.evidence is not None:
            return pending.evidence.tool
        return "unit_action" if pending.entity[0] == "unit" else None

    @property
    def explicit_confirmation_entry(self) -> tuple[str, str | None] | None:
        evidence = self.pending.evidence if self.pending is not None else None
        if evidence is not None and evidence.explicit_confirmation:
            return evidence.tool, evidence.tool_action
        return None

    async def execute(
        self, intent: ActionIntent,
        prepare: Callable[[_ActionScope], Awaitable[tuple[ActionPlan, str] | str]],
        *, gate: Callable[[], Awaitable[str | None]],
        known_identity: Callable[[], tuple[str, int] | None], timeout: float, interval: float,
        preflight: Callable[[], Awaitable[str | None]] | None = None,
        mismatch: Callable[[PendingActionView], str | None] | None = None,
        present: Callable[[str], Awaitable[str]] | None = None,
        scope: _ActionScope | None = None,
    ) -> str:
        """Resume the original intent or prepare and submit one new request.

        Domain preflight runs only after reentry and dependency checks. The
        native scope guard and submit's second check remain necessary because
        preparation may await and another caller can arrive meanwhile.
        """
        if self.matches(intent.kind, intent.entity, intent=intent.intent, **intent.details):
            pending = self.pending
            result = await self.confirm(wait=pending.continuation is None, timeout=timeout, interval=interval)
            return await self._continue(pending, result, timeout=timeout, interval=interval)
        if mismatch is not None and self.view is not None:
            blocked = mismatch(self.view)
            if blocked is not None:
                return blocked
        blocked = await gate()
        if blocked is not None:
            return blocked
        if preflight is not None:
            blocked = await preflight()
            if blocked is not None:
                return blocked
        if scope is None:
            scope = await self.prepare_scope(known_identity())
        if isinstance(scope, str):
            return scope
        # Domain preparation only reads facts and builds the plan. Earlier
        # preflight may dismiss a popup, and submit may already mutate the
        # game. Neither belongs inside this zero-submission boundary.
        try:
            prepared = await prepare(scope)
        except (OSError, LuaError, ValueError, IndexError, KeyError, TypeError) as exc:
            return ResultText(f"Error: ACTION_PREPARATION_FAILED|{exc}", kind="action",
                              status="not_submitted", code="ACTION_PREPARATION_FAILED",
                              data={"action": intent.kind, "submitted": False})
        if isinstance(prepared, str):
            return prepared
        plan, code = prepared
        pending = _PendingAction(
            plan.kind, plan.entity, plan.query, context=plan.context, success=plan.success,
            identity=scope.identity, turn=scope.turn, owner=scope.owner, details=dict(plan.details),
            intent=plan.intent, evidence=plan.evidence, submit_context=plan.submit_context,
            gamecore_query=plan.gamecore_query, continuation=plan.continuation, recovery=plan.recovery,
        )
        result = await self.submit(pending, scope, code, intent, timeout=timeout, interval=interval)
        result = await self._continue(pending, result, timeout=timeout, interval=interval)
        return await present(result) if present is not None else result

    async def _continue(self, pending: _PendingAction, result: str, *, timeout: float, interval: float) -> str:
        continuation = pending.continuation
        if continuation is None:
            return result
        for _ in range(continuation.steps):
            if self.pending is not pending or pending.details.get("scope_invalid"):
                return result
            if not pending.scope_confirmable or not continuation.ready(pending.observed):
                return result
            try:
                continue_submission(pending.journal_id)
                await self.conn.execute_write(continuation.code)
            except (OSError, TimeoutError, LuaError) as exc:
                return pending.confirmed or self._unknown_pending(
                    pending, f"{continuation.label} continuation acknowledgement unavailable: {exc}")
            result = await self._confirm(pending, wait=True, timeout=timeout, interval=interval)
        return result

    def matches(self, kind: str, entity: tuple[str, int], *, intent: tuple | None = None, **details) -> bool:
        pending = self.pending
        return bool(pending and pending.kind == kind and pending.entity == entity
                    and (intent is None or pending.intent == intent)
                    and all(pending.details.get(key) == value for key, value in details.items()))

    async def submit(self, pending: _PendingAction, scope: _ActionScope, code: str, intent: ActionIntent,
                     *, timeout: float, interval: float) -> str:
        # Recheck after asynchronous preparation. Two callers can both pass
        # GameState's gate while reading scope, but only one may submit.
        if self.pending is not None:
            same_intent = self.matches(intent.kind, intent.entity, intent=intent.intent, **intent.details)
            if not same_intent and self.explicit_confirmation_entry is not None:
                return self.unknown("a different action cannot confirm this request; no new action submitted",
                                    new_operation_blocked=True)
            confirmed = await self.confirm(timeout=timeout, interval=interval)
            if same_intent:
                return confirmed
            if self.pending is not None:
                return self.unknown("dependent action was not submitted", new_operation_blocked=True)
        evidence = pending.evidence
        if evidence is None:
            raise RuntimeError("Action submission requires receipt evidence")
        try:
            if pending.recovery is not None and self.record_native_action is not None:
                self.record_native_action(pending.recovery, pending.request_id, scope)
            elif pending.kind == "purchase_tile" and getattr(pending.recovery, "journal_id", None) is not None:
                raise ValueError("Missing tile purchase journal writer")
            elif pending.recovery is None and (bind := bind_live_action.get()) is not None:
                bind(evidence.tool, pending.request_id)
        except (OSError, sqlite3.Error, ValueError) as exc:
            return ResultText(f"ERR:NOT_SUBMITTED|Native readback witness could not be recorded: {exc}",
                              kind="action", status="not_submitted", code="NOT_SUBMITTED",
                              data={"submitted": False})
        pending.journal_id = enter_submission()
        self.pending = pending
        try:
            execute = self.conn.execute_read if pending.submit_context == "read" else self.conn.execute_write
            lines = await execute(scope.guard(code))
        except (OSError, TimeoutError, LuaError) as exc:
            return pending.confirmed or self._unknown_pending(pending, f"submission acknowledgement unavailable: {exc}")
        retired = self._retired_result(pending)
        if retired is not None:
            return retired
        receipt = _submission_receipt(lines)
        acknowledged = receipt is not None and receipt.startswith("OK:") and receipt[3:].startswith(evidence.accepted)
        if acknowledged:
            result = receipt[3:]
            if evidence.prepare_confirmation is not None:
                try:
                    query = evidence.prepare_confirmation(result, lines)
                except ValueError as exc:
                    return self.unknown(str(exc))
                if query is not None:
                    pending.query = query
            pending.success = result
            pending.acknowledged = True
        elif receipt is not None:
            code = _native_refusal_code(receipt)
            tag = receipt.partition("|")[0]
            noop = tag in evidence.noops
            if evidence.refused is None:
                # Legacy builders use ERR with a machine code for pre-entry refusals.
                refused = (noop or tag in evidence.legacy_terminal
                           or code not in {None, "OUTCOME_UNKNOWN", "TOOL_REPORTED_ERROR"})
            else:
                refused = len(lines) == 1 and (receipt == _SCOPE_REFUSAL or receipt.startswith(evidence.refused))
            if refused:
                if self.pending is pending:
                    if evidence.completes_journal_request:
                        complete_submission(pending.journal_id)
                    self.pending = None
                return ResultText(_action_result([receipt]), kind="action", status="not_submitted", code=code,
                                  data={"action": pending.kind, "entity": list(pending.entity), "noop": noop})
        if not acknowledged and not evidence.probe_without_ack:
            return self.unknown("submission acknowledgement missing")
        # Keep the captured intent when a concurrent observer completed it
        # before its acknowledgement arrived; never report a different action.
        return await self._confirm(pending, wait=True, timeout=timeout, interval=interval)

    @property
    def summary(self) -> str | None:
        pending = self.pending
        if pending is None:
            return None
        return f"{pending.kind} {pending.entity[0]}:{pending.entity[1]} {pending.details}"

    @property
    def entity(self) -> tuple[str, int] | None:
        if self.pending is None:
            return None
        kind, identifier = self.pending.entity
        return (kind, identifier % 65536 if kind == "unit" else identifier)

    @property
    def blocks_mutations(self) -> bool:
        return self.pending is not None

    @property
    def entrypoint(self) -> str | None:
        """Original protocols keep their owner without replacing their receipts."""
        pending = self.pending
        if pending is None:
            return None
        return pending.evidence.entrypoint if pending.evidence is not None else None

    async def prepare_scope(self, known_identity: tuple[str, int] | None) -> _ActionScope | str:
        """Read submission identity without touching the narration baseline."""
        code = _scope_probe("ACTION_SCOPE") + f'print("{lq.SENTINEL}")'
        try:
            lines = await self.conn.execute_write(code)
            rows = [row.split("|") for row in lines if row.startswith("ACTION_SCOPE|")]
            if len(rows) != 1 or len(rows[0]) != 5:
                raise ValueError("missing or ambiguous native scope")
            scope = _ActionScope.from_fields(*rows[0][1:])
            if known_identity is not None and scope.identity != known_identity:
                raise ValueError("world changed; read the current game before acting")
            return scope
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            # A compound command may already have attempted popup dismissal.
            # The dispatcher has the evidence needed to classify the whole call.
            return ResultText(f"Error: ACTION_SCOPE_UNAVAILABLE|{exc}; no action submitted.",
                              kind="action", status="error", code="ACTION_SCOPE_UNAVAILABLE",
                              data={"submitted": None})

    def observe_identity(self, civilization: str, seed: str) -> tuple[str, int]:
        """Only a valid native identity can invalidate a retained request."""
        self.observe_scope(civilization, seed)
        return native_game_identity(civilization, seed)

    def observe_scope(self, civilization: str, seed: str,
                      turn: str | None = None, owner: str | None = None) -> bool:
        """Retain each valid mismatch even when another native field is unknown."""
        pending = self.pending
        identity = pending.identity if pending is not None else None
        fields = [
            (civilization, native_civilization, identity[0] if identity else None),
            (seed, native_integer, identity[1] if identity else None),
            (turn, lambda value: native_integer(value, minimum=0), pending.turn if pending else None),
            (owner, lambda value: native_integer(value, minimum=0, maximum=63), pending.owner if pending else None),
        ]
        known = True
        for value, parse, expected in fields:
            if value is None:
                continue
            try:
                observed = parse(value)
            except ValueError:
                known = False
            else:
                if identity is not None and expected is not None and observed != expected:
                    pending.details["scope_invalid"] = True
        return known

    def observe_scope_rows(self, rows: list[list[str]]) -> bool:
        """Latch valid mismatches even if the response cannot confirm a request."""
        complete = len(rows) == 1
        for row in rows:
            if len(row) != 5 or not self.observe_scope(*row[1:]):
                complete = False
        return complete

    def unknown(self, reason: str = "confirmation deadline reached", *, new_operation_blocked: bool = False) -> str:
        pending = self.pending
        if pending is None:
            return ResultText("CONFIRMED|No pending action", kind="action", status="confirmed")
        return self._unknown_pending(pending, reason, new_operation_blocked=new_operation_blocked)

    @staticmethod
    def _unknown_pending(pending: _PendingAction, reason: str, *, new_operation_blocked: bool = False) -> str:
        observed = "; ".join(pending.observed) or "no confirmed observation"
        guidance = (pending.evidence.guidance if pending.evidence is not None
                    else "Run pending for the original confirmation route. Do not resubmit. ")
        submitted = pending.submitted
        summary = f"{pending.kind} {pending.entity[0]}:{pending.entity[1]} {pending.details}"
        return ResultText(f"ERR:OUTCOME_UNKNOWN|{summary}|{reason}|observed:{observed}. "
                          f"{guidance}Explicit recovery is available if confirmation remains impossible.",
                          kind="action", status="not_submitted" if new_operation_blocked else "unknown", code="OUTCOME_UNKNOWN",
                          data={"action": pending.kind, "entity": list(pending.entity),
                                "request_id": pending.request_id, "acknowledged": pending.acknowledged,
                                "submitted": False if new_operation_blocked else submitted,
                                "original_submitted": submitted})

    def _retired_result(self, pending: _PendingAction) -> str | None:
        if pending.confirmed is not None:
            return pending.confirmed
        if self.pending is not pending:
            return self._unknown_pending(pending, "the original request no longer owns this readback")
        return None

    async def confirm(self, *, wait: bool = True, timeout: float = 5.0, interval: float = 0.15) -> str:
        """Only observe a previously submitted action; never replay its mutation.

        The deadline includes connection and Lua time. Reconnection by itself
        cannot clear this state. Explicit session replacement is the only reset.
        """
        pending = self.pending
        if pending is None:
            return ResultText("CONFIRMED|No pending action", kind="action", status="confirmed")
        observe_submission(pending.journal_id)
        return await self._confirm(pending, wait=wait, timeout=timeout, interval=interval)

    async def _confirm(self, pending: _PendingAction, *, wait: bool, timeout: float, interval: float) -> str:
        deadline = time.monotonic() + timeout
        try:
            async with asyncio.timeout(timeout):
                while True:
                    retired = self._retired_result(pending)
                    if retired is not None:
                        return retired
                    pending.scope_confirmable = False
                    execute = self.conn.execute_write if pending.context == "write" else self.conn.execute_read
                    identity_probe = ""
                    if pending.identity is not None:
                        identity_probe = _scope_probe("ACTION_IDENTITY", bound_owner=pending.owner)
                    rows = await execute(identity_probe + pending.query)
                    retired = self._retired_result(pending)
                    if retired is not None:
                        return retired
                    pending.observed = rows
                    if pending.gamecore_query is not None:
                        # Consume readable scope history before another await
                        # or overwriting this response. This never interprets
                        # completion or retires the pending owner.
                        self.observe_scope_rows(_identity_rows(pending.observed))
                        core_rows = await self.conn.execute_read(pending.gamecore_query)
                        retired = self._retired_result(pending)
                        if retired is not None:
                            return retired
                        # The original InGame witness is re-read after the core
                        # getters. No partial or lost intermediate response can
                        # retire the owner or authorize another submission.
                        rows = await execute(identity_probe + pending.query)
                        retired = self._retired_result(pending)
                        if retired is not None:
                            return retired
                        pending.observed = rows
                        self.observe_scope_rows(_identity_rows(pending.observed))
                        pending.observed += core_rows
                    confirmed = self._confirmed_action(pending)
                    if confirmed is not None:
                        data = {"action": pending.kind, "entity": list(pending.entity),
                                "request_id": pending.request_id, "submitted": True}
                        if isinstance(confirmed, ResultText) and confirmed.outcome["data"].get("noop") is True:
                            data.update(submitted=False, noop=True)
                        confirmed = ResultText(confirmed, kind="action", status="confirmed",
                                               data=data)
                        pending.confirmed = confirmed
                        if self.pending is pending:
                            if pending.evidence is not None and pending.evidence.completes_journal_request:
                                complete_submission(pending.journal_id)
                            self.last_confirmation = confirmed
                            self.pending = None
                        return confirmed
                    if not wait or time.monotonic() >= deadline:
                        return self.unknown()
                    await asyncio.sleep(min(interval, max(0, deadline - time.monotonic())))
        except (OSError, TimeoutError, LuaError, ValueError) as exc:
            return pending.confirmed or self._unknown_pending(pending, f"confirmation unavailable: {exc}")

    def _confirmed_action(self, pending: _PendingAction) -> str | None:
        if (pending.evidence is not None and pending.evidence.invalidates_scope is not None
                and pending.evidence.invalidates_scope(pending.observed)):
            pending.details["scope_invalid"] = True
        scoped = pending.identity is not None
        if scoped:
            complete = self.observe_scope_rows(_identity_rows(pending.observed))
            pending.scope_confirmable = complete and not pending.details.get("scope_invalid", False)
            if not pending.scope_confirmable:
                return None
        if pending.evidence is not None:
            return pending.evidence.confirm(pending.observed, pending.success)
        return None


def _identity_rows(lines: list[str]) -> list[list[str]]:
    return [line.split("|") for line in lines if line.startswith("ACTION_IDENTITY|")]


def _action_result(lines: list[str]) -> str:
    """Parse OK:/ERR: prefixed action responses.

    Scans all lines for the first OK:/ERR: prefix, since LuaEvent
    callbacks (e.g. ShowIngameUI → BulkHide debug prints) can inject
    spurious output before the actual result line.
    """
    if not lines:
        return "Error: OUTCOME_UNKNOWN — no action confirmation; read game state before retrying."
    for line in lines:
        if line.startswith("OK:"):
            return line[3:]
        if line.startswith("ERR:"):
            return f"Error: {line[4:]}"
    return "Error: OUTCOME_UNKNOWN — no action confirmation; read game state before retrying.\n" + "\n".join(lines)
