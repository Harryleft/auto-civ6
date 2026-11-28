"""Domain outcomes travel beside presentation; legacy text has one adapter.

ResultText preserves the in-process string interface during migration. The MCP
adapter carries its explicit outcome separately, so consumers never need to
recover a migrated owner's decision from its prose. It owns no pending state.
"""
from __future__ import annotations

from functools import wraps
import json
import re


class ResultText(str):
    def __new__(cls, message: str, *, kind: str, status: str, code: str | None = None,
                data: dict | None = None):
        value = super().__new__(cls, message)
        value.outcome = {"version": 1, "kind": kind, "status": status,
                         "code": code, "data": data or {}}
        return value

    def append(self, suffix: str) -> ResultText:
        return ResultText(str(self) + suffix, **{key: self.outcome[key]
                          for key in ("kind", "status", "code", "data")})


class JournaledText(str):
    """A legacy response with a durable delivery receipt and unchanged outcome."""


def query_result(payload: dict) -> ResultText:
    status = payload.get("status", "observed")
    # Outcome certainty and CLI error signalling are separate. Existing brief
    # reports can be incomplete without declaring a tool error.
    code = ("QUERY_UNCONFIRMED" if status == "unknown" else "TOOL_REPORTED_ERROR") if (
        status in {"unknown", "error"} and payload.get("error")) else None
    return ResultText(json.dumps(payload, ensure_ascii=False, allow_nan=False),
                      kind="query", status=status, code=code, data=payload)


def result_tool(mcp, **options):
    """Register the wire adapter while retaining direct-call compatibility."""
    def decorate(fn):
        @wraps(fn)
        async def wire(*args, **kwargs):
            result = await fn(*args, **kwargs)
            receipt_id = getattr(result, "runtime_receipt", None)
            if not isinstance(result, ResultText) and receipt_id is None:
                return result
            from mcp.types import CallToolResult, TextContent
            data = {"result": str(result)}
            if isinstance(result, ResultText):
                data["outcome"] = result.outcome
            if receipt_id is not None:
                data["runtime_receipt"] = receipt_id
            return CallToolResult(content=[TextContent(type="text", text=str(result))],
                                  structuredContent=data)
        mcp.tool(**options)(wire)
        return fn
    return decorate


def explicit_outcome(result: dict) -> dict | None:
    structured = result.get("structuredContent")
    value = structured.get("outcome") if isinstance(structured, dict) else None
    if (isinstance(value, dict) and type(value.get("version")) is int and value["version"] == 1
            and value.get("kind") in ("query", "action", "protocol")
            and isinstance(value.get("status"), str) and isinstance(value.get("data"), dict)
            and "code" in value and (value["code"] is None or isinstance(value["code"], str))):
        return value
    return None


def _has_outcome(result: dict) -> bool:
    return isinstance(result.get("structuredContent"), dict) and "outcome" in result["structuredContent"]


def result_error(tool: str, result) -> dict | None:
    """One compatibility adapter for old MCP text and explicit domain outcomes."""
    payload = result.model_dump(mode="json")
    texts = [item.text for item in result.content if item.type == "text"]
    outcome = explicit_outcome(payload)
    if outcome is None and _has_outcome(payload):
        return {"code": "INVALID_DOMAIN_RESULT", "message": "Malformed domain outcome; result is unconfirmed",
                "hint": "Inspect the original response and pending; do not replay the request.",
                "details": {"tool": tool, "source": "domain_outcome"}}
    if outcome is not None:
        if not result.isError and outcome["code"] is None:
            return None
        code = outcome["code"] or "MCP_TOOL_ERROR"
        message = "\n".join(texts) or code
        source = "domain_outcome"
    else:
        legacy = next((text for text in texts if text.startswith(("Error:", "ERR:"))), None)
        structured = None
        for text in texts:
            try:
                value = json.loads(text)
                if isinstance(value, dict) and value.get("status") in ("error", "unknown") and value.get("error"):
                    structured = value
                    break
            except ValueError:
                pass
        if not result.isError and legacy is None and structured is None:
            return None
        message = legacy or (str(structured["error"]) if structured else None) or "\n".join(texts) or "MCP reported a tool error without text"
        match = re.match(r"^(?:Error:\s*(?:ERR:)?|ERR:)([A-Z][A-Z0-9_]*)(?=\||$|\s)", message)
        code = match[1] if match else "MCP_TOOL_ERROR" if result.isError else "TOOL_REPORTED_ERROR"
        if structured and structured.get("status") == "unknown":
            code = "QUERY_UNCONFIRMED" if tool.startswith(("get_", "search_")) else "OUTCOME_UNKNOWN"
        source = "protocol" if result.isError else "structured_json" if structured else "legacy_text"
    hint = "Run pending to inspect the current request. Correct known input or eligibility errors before issuing a new command; keep any unknown write."
    if code == "QUERY_UNCONFIRMED":
        hint = "Run turn status and inspect identity, unknown_fields and error before retrying the read."
    elif code == "NO_TILES":
        hint = "Use city production CITY_ID and current state to choose a different eligible city/district, then query city district CITY_ID DISTRICT_TYPE. No construction was submitted."
    elif code == "OUTCOME_UNKNOWN":
        hint = "Retain this session and run pending. Use the named confirmation route and the original arguments; do not resubmit a new intent."
    if outcome is not None and isinstance(outcome["data"].get("next_command"), str):
        hint = f"Run {outcome['data']['next_command']} before deciding whether to continue."
    return {"code": code, "message": message, "hint": hint,
            "details": {"tool": tool, "source": source}}


_MOVE_ERRORS = {"NO_MOVES", "MOVE_DEFERRED", "NO_PATH", "PATH_UNKNOWN", "CANNOT_MOVE",
                "CANNOT_MOVE_TARGET", "STACKING_CONFLICT", "ATTACK_DEFERRED", "ZOC", "NO_ENEMY"}
_PRODUCTION_ERRORS = {"NO_TILES", "CANNOT_PRODUCE", "CANNOT_START", "ITEM_NOT_FOUND",
                      "ITEM_PURCHASE_REFUSED", "PREFLIGHT_UNAVAILABLE"}
_RESEARCH_ERRORS = {"CHOICE_REFUSED", "INVALID_RESEARCH", "TECH_NOT_FOUND", "CIVIC_NOT_FOUND"}
_KNOWN_REFUSALS = _MOVE_ERRORS | _PRODUCTION_ERRORS | _RESEARCH_ERRORS | {
    "NOT_SUBMITTED", "ACTION_SCOPE_NO_SUBMIT", "ACTION_SCOPE_UNAVAILABLE", "INVALID_TOOL_ARGUMENT",
    "NOT_ACCEPTABLE", "TRADE_FINGERPRINT_REQUIRED", "TRADE_QUOTE_CHANGED", "GAME_OVER",
}


def command_disposition(tool: str, arguments: dict, payload: dict, error: dict | None,
                        *, readonly: bool, help_command: str = "help") -> dict:
    """Tell the next model what the reported operation did and how to proceed."""
    outcome = explicit_outcome(payload)
    data = outcome["data"] if outcome is not None else {}
    code = error["code"] if error else None
    if outcome is not None:
        status = outcome["status"]
    elif code in _KNOWN_REFUSALS:
        status = "not_submitted"
    elif code == "OUTCOME_UNKNOWN":
        status = "unknown"
    elif error:
        status = "error"
    else:
        status = "observed" if readonly else "reported"
    submitted = data.get("submitted") if type(data.get("submitted")) is bool else None
    if readonly or status in {"blocked", "not_submitted"}:
        submitted = False
    next_command = data.get("next_command")
    explanation = None
    if not isinstance(next_command, str):
        if status == "blocked" or code == "OUTCOME_UNKNOWN":
            next_command = "pending"
        elif code in _MOVE_ERRORS and tool == "unit_action":
            coordinates = [arguments.get(key) for key in ("unit_id", "target_x", "target_y")]
            if code in {"MOVE_DEFERRED", "NO_PATH", "PATH_UNKNOWN", "CANNOT_MOVE_TARGET", "ATTACK_DEFERRED"} and all(type(value) is int for value in coordinates):
                next_command = "unit path {} {} {}".format(*coordinates)
            else:
                next_command = "unit list"
            if code == "MOVE_DEFERRED":
                explanation = "The native first movement step is after the current turn. Inspect the path, choose a different reachable target, or wait."
        elif code == "NO_TILES" or (code in _PRODUCTION_ERRORS and tool in {"set_city_production", "purchase_item"}):
            city_id = arguments.get("city_id")
            next_command = f"city production {city_id}" if type(city_id) is int else "city list"
            if code == "NO_TILES":
                explanation = "Choose a different eligible city/district after reviewing the available placements."
        elif code in _RESEARCH_ERRORS and tool == "set_research":
            next_command = "civic status" if arguments.get("category") == "civic" else "technology status"
        elif tool in {"respond_to_trade", "negotiate_incoming_trade"} and error:
            next_command = "trade pending"
        elif tool == "end_turn" and status in {"unknown", "pending", "not_submitted", "error"}:
            next_command = "turn status"
        elif code in {"ACTION_SCOPE_UNAVAILABLE", "ACTION_SCOPE_NO_SUBMIT", "GAME_OVER"}:
            next_command = "state overview"
        elif code == "INVALID_TOOL_ARGUMENT":
            next_command = help_command
        elif status in {"unknown", "pending", "error", "stopped"}:
            next_command = "pending"
        elif status == "not_submitted" and error:
            next_command = help_command
        else:
            next_command = None
    message = data.get("error") or (error["message"] if error else None)
    if message is None and status in {"pending", "unknown", "blocked", "not_submitted", "stopped", "error"}:
        message = next((item["text"] for item in payload.get("content", []) if item.get("type") == "text"), None)
    hint = None
    if next_command is not None:
        submission = ("No new game action was submitted." if submitted is False else
                      "The reported game action was submitted." if submitted is True else
                      "Submission is unverified. Keep the original request.")
        hint = f"{submission} Run {next_command}."
        if code == "OUTCOME_UNKNOWN" and next_command == "pending":
            hint += " Confirm only through the reported route and original arguments."
        if explanation:
            hint += " " + explanation
    return {"status": status, "submitted": submitted, "code": code, "message": message,
            "next_command": next_command, "hint": hint}


def observed_turn(result: dict) -> int | None:
    if result.get("isError", False) is not False:
        return None
    outcome = explicit_outcome(result)
    if outcome is not None:
        turn = outcome["data"].get("turn") if outcome["kind"] == "query" else None
        if outcome["status"] == "observed" and outcome["code"] is None and type(turn) is int and turn >= 0:
            return turn
        return None
    if _has_outcome(result):
        return None
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    match = re.search(r"^Turn (\d+) \|", text, re.M)
    try:
        return int(match[1]) if match else None
    except ValueError:
        return None


def confirmed_advance(result: dict) -> tuple[int, int] | None:
    if result.get("isError", False) is not False:
        return None
    outcome = explicit_outcome(result)
    if outcome is not None:
        data = outcome["data"]
        before, after = data.get("from_turn"), data.get("to_turn")
        if (outcome["kind"] == "action" and outcome["status"] == "confirmed" and outcome["code"] is None
                and type(before) is int and type(after) is int and 0 <= before < after):
            return before, after
        return None
    if _has_outcome(result):
        return None
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    match = re.search(r"^Turn (\d+) -> (\d+)(?:\n|$)", text)
    if match is None:
        return None
    try:
        before, after = map(int, match.groups())
    except ValueError:
        return None
    return (before, after) if before < after else None
