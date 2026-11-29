import re
from dataclasses import dataclass

from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua import crash_effects as native
from civ_mcp.results import ResultText


_UNIT_INTENTS = {"move", "attack"}


@dataclass(frozen=True)
class NativeEffectWitness:
    kind: str
    args: tuple
    token: str

    def command_matches(self, tool: str, arguments: dict) -> bool:
        if not isinstance(arguments, dict):
            return False
        if self.kind in _UNIT_INTENTS:
            action = arguments.get("action")
            values = (arguments.get("unit_id"), arguments.get("target_x"), arguments.get("target_y"))
            return (tool == "unit_action" and isinstance(action, str) and action.lower() == self.kind
                    and all(type(value) is int for value in values) and self.args == values)
        if self.kind == "city_attack":
            values = (arguments.get("city_id"), arguments.get("x"), arguments.get("y"))
            return tool == self.kind and all(type(value) is int for value in values) and self.args == values
        return self.kind == "end_turn" and tool == self.kind and self.args == () and arguments == {}


def _witness_value(rows, tag, token, args):
    records = [line.split("|") for line in rows if line.startswith(tag + "|")]
    if len(records) != 1 or len(records[0]) != 6:
        return None
    _, observed, actor, x, y, value = records[0]
    if observed != token or (actor, x, y) != tuple(map(str, args)):
        return None
    return native_integer(value, minimum=0 if tag == "DETACHED_MOVE" else 1, maximum=4294967295)


def _interrupted_move(rows, token, args):
    if len(rows) != 1:
        return None
    fields = rows[0].split("|")
    if len(fields) != 8 or fields[:5] != ["DETACHED_INTERRUPTED", token, *map(str, args)]:
        return None
    return tuple(native_integer(field, minimum=0, maximum=4294967295) for field in fields[5:])


async def confirm_original_effect(game, record, intent):
    from civ_mcp.actions import _ActionScope
    from civ_mcp.end_turn import read_turn_status
    from civ_mcp.game_lifecycle import visible_information_popups
    from civ_mcp.lua.siege import parse_city_attack

    if not isinstance(record, dict) or not isinstance(record.get("args"), list):
        return None
    token, request = record.get("token"), record.get("request_id")
    if any(not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key) for key in (token, request)):
        return None
    kind, args = record.get("kind"), tuple(record["args"])
    witness = NativeEffectWitness(kind, args, token)
    if not witness.command_matches(intent["tool"], intent["arguments"]):
        return None
    scope = _ActionScope.from_fields(*record["scope"])
    conn = game.conn
    data = {"submitted": True, "probe_submitted": False, "request_id": request,
            "journal_id": intent["journal_id"], "action": kind, "native_effect": "observed"}
    if kind == "end_turn":
        world = (scope.civilization, scope.seed, scope.owner)
        before, after = scope.turn, scope.turn + 1
        query = native.turn_receipt(token, world, before)
        expected = [f"DETACHED_TURN|{token}|{before}|{after}"]
        if await conn.execute_write(query) != expected:
            return None
        status = await read_turn_status(game)
        if (status.world != world or status.observed_turn != after or status.ready is not True or status.errors
                or any(seen != world for seen in status.world_observations)):
            return None
        if await visible_information_popups(conn) != [] or await conn.execute_write(query) != expected:
            return None
        data.update(from_turn=before, to_turn=after)
        message = f"TURN_ADVANCED|{before}|{after}|original native turn lifecycle verified"
    else:
        if len(args) != 3 or any(type(value) is not int or not 0 <= value <= 4294967295 for value in args):
            return None
        actor, x, y = args
        if kind == "move":
            rows = await conn.execute_write(scope.guard(native.move_receipt(actor, x, y, token)))
            observed = _witness_value(rows, "DETACHED_MOVE", token, args)
            position = (x, y)
            if observed is None:
                rows = await conn.execute_write(scope.guard(native.interrupted_move_receipt(actor, x, y, token)))
                partial = _interrupted_move(rows, token, args)
                if partial is None:
                    return None
                observed, *position = partial
            if observed % 65536 != actor % 65536 or (actor >= 65536 and observed != actor):
                return None
            interrupted = tuple(position) != (x, y)
            data.update(unit_id=observed, x=position[0], y=position[1], interrupted=interrupted)
            tag = "MOVE_INTERRUPTED" if interrupted else "MOVE_CONFIRMED"
            message = f"{tag}|unit:{observed}|now_at:{position[0]},{position[1]}"
        else:
            message = None
            if kind == "attack":
                rows = await conn.execute_write(scope.guard(native.siege_receipt(actor, x, y, token)))
                message = parse_city_attack(rows, actor, token)
            if message is None:
                rows = await conn.execute_write(scope.guard(native.attack_receipt(kind, actor, x, y, token)))
                damage = _witness_value(rows, "DETACHED_DAMAGE", token, args)
                if damage is None:
                    return None
                data["damage"] = damage
                message = f"COMBAT_CONFIRMED|source:{actor}|target:{x},{y}|damage:{damage}"
    return ResultText(message, kind="action", status="confirmed", data=data)
