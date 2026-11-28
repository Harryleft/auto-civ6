"""Check a command against the current owners without submitting a new intent."""

from collections.abc import Mapping
from typing import Protocol

from civ_mcp.operations import Operation, operation
from civ_mcp.results import ResultText
from civ_mcp.snapshot import pending_requests


class GateState(Protocol):
    """Live owner views and the only probes the dispatch gate can request."""

    @property
    def popup_pending(self) -> bool: ...

    @property
    def replacement_pending(self) -> bool: ...

    @property
    def save_pending(self) -> bool: ...

    @property
    def diplomacy_pending(self) -> bool: ...

    @property
    def turn_pending(self) -> bool: ...

    @property
    def congress_pending(self) -> bool: ...

    @property
    def pending_action_entity(self) -> tuple[str, int] | None: ...

    @property
    def pending_action_confirmation_entry(self) -> tuple[str, str | None] | None: ...

    @property
    def pending_action_tool(self) -> str | None: ...

    @property
    def pending_action_kind(self) -> str | None: ...

    @property
    def pending_action_blocks_mutations(self) -> bool: ...

    @property
    def pending_action_entrypoint(self) -> str | None: ...

    @property
    def _popup_unknown(self) -> str | None: ...

    async def congress_gate(self) -> str | None: ...
    async def confirm_pending_action(self) -> str: ...
    def explicit_action_confirmation_required(self) -> str: ...
    async def _action_gate(self) -> str | None: ...


_DIRECT_GUIDANCE = {
    "replacement": "Load or save completion is not confirmed; inspect or recover before gameplay.",
    "save": "Load or save completion is not confirmed; inspect or recover before gameplay.",
    "diplomacy": "Native diplomacy attempt is pending; confirm its original request or use explicit recovery.",
    "turn": "End-turn outcome is pending; confirm end_turn before gameplay.",
}


class Gate:
    def __init__(self, game: GateState):
        self.game = game

    def _blocked(self, domain: str, direct: bool, detail: str | None = None) -> str:
        if direct:
            if domain == "popup":
                return self.game._popup_unknown or "ERR:OUTCOME_UNKNOWN|Popup dismissal remains unconfirmed."
            return detail or "ERR:OUTCOME_UNKNOWN|" + _DIRECT_GUIDANCE[domain]
        request, = pending_requests(self.game, {domain: True})
        message = (detail or request["message"]).removeprefix("ERR:OUTCOME_UNKNOWN|")
        command = request["next_command"]
        return ResultText(
            f"ERR:OUTCOME_UNKNOWN|{message} The requested new operation was not submitted. Run {command}.",
            kind="action", status="not_submitted", code="OUTCOME_UNKNOWN",
            data={"submitted": False, "blocked_by": domain, "next_command": command, "pending_request": request},
        )

    async def check(self, name: str, params: Mapping[str, object] | None = None, *, direct: bool = False) -> str | None:
        game, capability = self.game, operation(name)
        if capability.readonly or not capability.game_io:
            return None
        if game.popup_pending and not capability.allows_pending("popup"):
            return self._blocked("popup", direct)
        if game.replacement_pending and not capability.allows_pending("replacement"):
            return self._blocked("replacement", direct)
        if game.save_pending and not capability.allows_pending("save"):
            return self._blocked("save", direct)

        # MCP may confirm Congress before consulting turn/diplomacy owners. A
        # direct method must not touch Congress when an earlier owner blocks it.
        domains = ("diplomacy", "turn", "congress") if direct else ("congress", "diplomacy", "turn")
        for domain in domains:
            if capability.allows_pending(domain):
                continue
            if domain == "congress":
                if (game.congress_pending is True and not game.replacement_pending
                        and not game.save_pending and not game.popup_pending):
                    result = await game.congress_gate()
                    if result:
                        return self._blocked(domain, direct, result) if game.congress_pending is True else result
            elif (domain == "diplomacy" and game.diplomacy_pending) or (domain == "turn" and game.turn_pending):
                return self._blocked(domain, direct)

        if direct:
            if game.pending_action_entity is not None and game.pending_action_entrypoint != name:
                return await game._action_gate()
            return None
        return await self._check_action(name, capability, params or {})

    async def _check_action(self, name: str, capability: Operation, params: Mapping[str, object]) -> str | None:
        game = self.game
        entity = game.pending_action_entity
        confirmation_entry = game.pending_action_confirmation_entry
        action = params.get("action")
        subcommand = action.lower() if isinstance(action, str) else action
        if (isinstance(confirmation_entry, tuple) and not capability.allows_pending("action")
                and confirmation_entry != (name, subcommand)):
            return game.explicit_action_confirmation_required()
        if not isinstance(entity, tuple):
            return None
        unit = entity[0] == "unit"
        if name == game.pending_action_tool or name == "set_city_production" or (name == "unit_action" and unit):
            return None  # Its own entrypoint checks the full original intent.
        unit_id = params.get("unit_id")
        kind = game.pending_action_kind
        dependent = (
            ((game.pending_action_blocks_mutations is True or kind == "contribution")
             and not capability.allows_pending("action"))
            or (unit and isinstance(unit_id, int) and (entity[1] == unit_id % 65536 or kind in ("pillage", "contribution")))
            or (entity[0] == "city" and entity[1] == params.get("city_id"))
            or name == "run_lua" or (unit and name == "skip_remaining_units")
        )
        if dependent:
            confirmation = await game.confirm_pending_action()
            if game.pending_action_entity == entity:
                return self._blocked("action", False, confirmation)
        return None
