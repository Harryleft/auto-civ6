"""Read a bounded current-player snapshot; never confirm pending operations."""

from dataclasses import asdict


def pending_facts(game) -> dict[str, bool]:
    return {
        "action": game.pending_action_summary is not None,
        "turn": game.turn_pending, "diplomacy": game.diplomacy_pending,
        "congress": game.congress_pending, "save": game.save_pending,
        "replacement": game.replacement_pending,
        "popup": getattr(game, "popup_pending", False),
    }


_PENDING_GUIDANCE = {
    "popup": ("The previous popup dismiss may have run. Use the original command to read its receipt without closing again.",
              "popup dismiss"),
    "replacement": ("The previous game or save replacement is unverified. Inspect the current game before any explicit checkpoint recovery.",
                     "state overview"),
    "save": ("The original save is unverified. Inspect available saves without submitting another save.",
             "save list"),
    "diplomacy": ("An original diplomacy interaction is unresolved. Inspect the current session before choosing a response.",
                  "diplomacy pending"),
    "congress": ("The original Congress operation remains unresolved. Inspect the active stage and receipt before casting any votes.",
                 "congress show"),
    "turn": ("The original turn request is retained. Inspect its phase and any active interactions.",
             "turn status"),
    "action": ("The original action is unresolved. Inspect its receipt and current entities.",
               "unit list"),
}


def pending_requests(game, facts: dict[str, bool]) -> list[dict]:
    """Read owner diagnostics from memory, in the order used to resolve gates."""
    details = getattr(game, "pending_recovery_facts", None)
    if not isinstance(details, dict):
        details = {}
    return [
        {"owner": owner, "status": "pending", "message": message,
         "submitted": None, "next_command": command, **details.get(owner, {})}
        for owner, (message, command) in _PENDING_GUIDANCE.items() if facts.get(owner)
    ]


def overview_data(value) -> dict:
    result = asdict(value)
    result["enabled_victories"] = sorted(value.enabled_victories)
    return result


async def read_snapshot(game) -> dict:
    # get_units/get_cities may reconcile a pending action. Refuse before any
    # engine I/O so this verification surface cannot consume that confirmation.
    pending = pending_facts(game)
    result = {"schema_version": 1, "scope": "current_player", "status": "blocked",
              "pending": pending, "data": {}, "checks": {}}
    if any(pending.values()):
        result.update(error="Snapshot was not collected because the Runtime has a pending request. Run pending to see its recovery route.",
                      submitted=False, next_command="pending")
        return result
    identity = await game.get_game_identity()
    before = await game.get_game_overview()
    units = await game.get_units()
    cities, _ = await game.get_cities()
    after = await game.get_game_overview()
    final_identity = await game.get_game_identity()
    result["data"] = {
        "identity": {"civilization": identity[0], "seed": identity[1],
                     "player_id": before.player_id, "turn": before.turn},
        "overview": overview_data(before), "overview_after": overview_data(after),
        "units": [asdict(unit) for unit in units], "cities": [asdict(city) for city in cities],
        "entity_scope": "Current player's listed on-map units and owned cities; not a whole-map census.",
    }
    checks = {
        "identity_known": identity[0] != "unknown" and bool(before.civilization_type) and before.player_id >= 0 and before.turn >= 0,
        "world_stable": identity == final_identity,
        "player_turn_stable": (before.player_id, before.turn, before.civilization_type, before.leader_type)
            == (after.player_id, after.turn, after.civilization_type, after.leader_type),
        "city_count": len(cities) == before.num_cities == after.num_cities,
        # Off-map spies can be counted by overview but omitted by get_units.
        "unit_count_range": len(units) <= before.num_units == after.num_units,
        "unit_ids_unique": len({unit.unit_id for unit in units}) == len(units),
        "city_ids_unique": len({city.city_id for city in cities}) == len(cities),
        "city_scope": all(city.owner_id == before.player_id and city.game_identity == identity for city in cities),
        "identity_matches_overview": before.civilization_type == "CIVILIZATION_" + identity[0].upper(),
    }
    result["checks"] = checks
    result["status"] = "ready" if all(checks.values()) else "unknown"
    return result
