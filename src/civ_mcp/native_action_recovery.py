"""Reconstruct only the native readbacks that carry an exact purchase witness."""

import re
from dataclasses import dataclass

from civ_mcp import lua
from civ_mcp.results import ResultText


@dataclass(frozen=True)
class NativePurchaseWitness:
    kind: str
    args: tuple
    token: str
    journal_id: int | None = None  # Assigned by the dispatcher for a live tile purchase.

    def command_matches(self, tool: str, arguments: dict) -> bool:
        if tool != self.kind or not isinstance(arguments, dict):
            return False
        fields = ("city_id", "x", "y") if tool == "purchase_tile" else (
            "city_id", "item_type", "item_name", "yield_type")
        values = tuple(arguments.get(field) for field in fields)
        if tool == "purchase_tile":
            return all(type(value) is int for value in values) and self.args == values
        return self.args == tuple(value.upper() if isinstance(value, str) else value for value in values)

    @classmethod
    def decode(cls, record: dict):
        if not isinstance(record, dict):
            raise ValueError("Invalid stored native purchase witness")
        kind, args, token = record.get("kind"), record.get("args"), record.get("token")
        if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token) or not isinstance(args, list):
            raise ValueError("Invalid stored native purchase witness")
        def integer(value):
            return type(value) is int and 0 <= value <= 4294967295

        if kind == "purchase_tile" and len(args) == 3 and all(integer(value) for value in args):
            return cls(kind, tuple(args), token)
        if (kind == "purchase_item" and len(args) == 4 and integer(args[0])
                and args[1] in ("UNIT", "BUILDING") and isinstance(args[2], str)
                and re.fullmatch(r"[A-Z][A-Z0-9_]*", args[2])
                and args[3] in ("YIELD_GOLD", "YIELD_FAITH")):
            return cls(kind, tuple(args), token)
        raise ValueError("Unsupported stored native purchase witness")

    async def read_effect(self, conn, scope):
        if self.kind == "purchase_tile":
            city, x, y = self.args
            rows = await conn.execute_write(scope.guard(lua.build_tile_purchase_query(city, x, y, self.token)))
            return lua.parse_tile_purchase_confirmation(rows, self.token, city, x, y)
        city, kind, name, currency = self.args
        rows = await conn.execute_write(scope.guard(lua.build_item_purchase_query(city, kind, name, currency, self.token)))
        return lua.parse_item_purchase_confirmation(rows, self.token, city, name, currency)


async def confirm_original_purchase(conn, record: dict, intent: dict) -> ResultText | None:
    from civ_mcp.actions import _ActionScope

    scope = _ActionScope.from_fields(*record["scope"])
    request_id = record["request_id"]
    if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
        return None
    witness = NativePurchaseWitness.decode(record)
    if not witness.command_matches(intent["tool"], intent["arguments"]):
        return None
    result = await witness.read_effect(conn, scope)
    if result is None:
        return None
    return ResultText(result, kind="action", status="confirmed", data={
        "submitted": True, "probe_submitted": False, "request_id": request_id,
        "journal_id": intent["journal_id"], "action": intent["tool"], "native_effect": "observed",
    })
