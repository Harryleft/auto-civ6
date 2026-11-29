from __future__ import annotations

import json

from civ_mcp import lua as lq
from civ_mcp.render import (
    append_rows,
    append_section,
    belief_row,
    boost_suffix,
    fields,
    fragment,
    list_report,
    match,
    number,
    render_lines,
    research_option_row,
    research_turns,
    section,
    trade_suffix,
    yes_no_unknown,
)


def _compact_row(*values: object) -> str:
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"))


def _compact_rounded(value: float) -> int | str:
    text = f"{value:.0f}"
    return text if text in {"nan", "inf", "-inf", "-0"} else int(text)


_VICTORY_NAMES = {
    "VICTORY_TECHNOLOGY": "Science",
    "VICTORY_CONQUEST": "Domination",
    "VICTORY_CULTURE": "Culture",
    "VICTORY_RELIGIOUS": "Religious",
    "VICTORY_DIPLOMATIC": "Diplomatic",
    "VICTORY_SCORE": "Score",
}
_VICTORY_ORDER = tuple(name for name in _VICTORY_NAMES if name != "VICTORY_SCORE")


def narrate_score_comparison(saved: dict | None, current: dict) -> str:
    if saved is None:
        return (
            "Score comparison: save-time score evidence unavailable (legacy checkpoint); "
            f"current official GetScore: {current['official']}; category comparison unknown."
        )
    text = f"Score comparison: official GetScore: {saved['official']} -> {current['official']}; "
    before, after = saved["categories"], current["categories"]
    if before is None or after is None:
        text += "positive-weight category comparison unknown (complete native evidence unavailable)."
    elif before == after:
        text += "positive-weight categories unchanged."
        if saved["official"] != current["official"]:
            text += " Native total changed while the complete category vector stayed identical."
    else:
        changes = [
            f"{key}: {before.get(key, 'unreported')} -> {after.get(key, 'unreported')}"
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)
        ]
        text += "positive-weight categories changed: " + "; ".join(changes) + "."
    return text + " Score evidence alone does not establish full world-state equality."


def narrate_overview(ov: lq.GameOverview) -> str:
    def score_lines():
        if ov.score_categories is None:
            return "Score categories (GetCategoryScore): unknown; complete native evidence unavailable."
        categories = "; ".join(
            f"{category.name} [{category.category_type}]: {category.score}"
            for category in ov.score_categories
        )
        consistency = (
            "matches official GetScore" if ov.score_category_total == ov.score
            else f"differs from official GetScore: {ov.score}; native aggregate and category readings are inconsistent"
        )
        return [
            f"Score categories (GetCategoryScore, positive-weight): {categories}",
            f"Diagnostic category sum: {ov.score_category_total} ({consistency}).",
        ]

    def religion_line():
        if ov.religions_max <= 0:
            return None
        if ov.our_religion:
            return f"Religion: {ov.our_religion} ({ov.religions_founded}/{ov.religions_max} slots)"
        if ov.religions_founded >= ov.religions_max:
            others = ", ".join(f"{r.civ_name}: {r.religion_name}" for r in (ov.founded_religions or []))
            return f"Religion: NONE — all {ov.religions_max} slots filled ({others})"
        remaining = ov.religions_max - ov.religions_founded
        return f"Religion: none yet ({remaining}/{ov.religions_max} slots remaining — Great Prophet needed)"

    def victory_line():
        if not ov.enabled_victories:
            return None
        enabled = [_VICTORY_NAMES[v] for v in _VICTORY_ORDER if v in ov.enabled_victories]
        disabled = [_VICTORY_NAMES[v] for v in _VICTORY_ORDER if v not in ov.enabled_victories]
        return fields(
            f"Victory: {', '.join(enabled)} only",
            fragment(f" (disabled: {', '.join(disabled)})", bool(disabled)),
        )

    def ranking_line():
        if not ov.rankings:
            return None
        scores = [(ov.civ_name, ov.score)] + [(r.civ_name, r.score) for r in ov.rankings]
        scores.sort(key=lambda item: item[1], reverse=True)
        return "Rankings: " + " > ".join(f"{name} {score}" for name, score in scores)

    speed = None
    if ov.game_speed_name:
        speed = f" | {ov.game_speed_name} speed" + (
            f" ({ov.speed_cost_multiplier}% costs)" if ov.speed_cost_multiplier != 100 else ""
        )
    breakdown = ", ".join(
        f"{count} {name}" for name, count in sorted((ov.unit_breakdown or {}).items(), key=lambda item: item[1], reverse=True)
    )
    explored = ov.explored_land * 100 // ov.total_land if ov.total_land > 0 else 0
    return render_lines(
        fields(
            f"Turn {ov.turn}{f'/{ov.max_turns}' if ov.max_turns else ''} | {ov.civ_name} ({ov.leader_name}) | Score: {ov.score}",
            fragment(f" | {ov.difficulty}", bool(ov.difficulty)), speed,
        ),
        fields(
            f"Gold: {ov.gold:.0f} ({ov.gold_per_turn:+.0f}/turn)",
            fragment(
                f" | Income: {ov.gold_income:.0f} | Maintenance: -{ov.total_maintenance:.0f} (units: {ov.unit_maintenance})",
                ov.gold_income > 0 or ov.total_maintenance > 0,
            ),
            f" | Science: {ov.science_yield:.1f} | Culture: {ov.culture_yield:.1f} | Faith: {ov.faith:.0f} | Favor: {ov.diplomatic_favor} ({ov.favor_per_turn:+d}/turn)",
        ),
        f"Research: {ov.current_research} | Civic: {ov.current_civic}",
        fields(
            f"Cities: {ov.num_cities} | Population: {ov.total_population} | Units: {ov.num_units}",
            fragment(f" — {breakdown}", bool(ov.unit_breakdown)),
        ),
        f"Identity: civilization_type={ov.civilization_type or 'unknown'} | leader_type={ov.leader_type or 'unknown'}",
        score_lines,
        fragment(f"Explored: {explored}% of land ({ov.explored_land}/{ov.total_land} tiles)", ov.total_land > 0),
        religion_line, victory_line,
        fragment(f"Era: {ov.era_name} | Current age: {ov.current_age or 'unknown'}", bool(ov.era_name)),
        fragment(
            f"Era score: {ov.era_score} | Next-era thresholds (Dark: {ov.era_dark_threshold}, Golden: {ov.era_golden_threshold})",
            bool(ov.era_name),
        ),
        ranking_line,
    )


_RANK_NAMES = {1: "Recruit", 2: "Agent", 3: "Special Agent", 4: "Senior Agent"}


def narrate_spies(spies: list[lq.SpyInfo]) -> str:
    if not spies:
        return "No spies available yet."

    def spy_row(spy):
        rank = _RANK_NAMES.get(spy.rank, f"Rank {spy.rank}")
        location = f"({spy.x},{spy.y})"
        if spy.city_name != "none":
            owner = " [own]" if spy.city_owner == 0 else ""
            location = f"{spy.city_name}{owner} ({spy.x},{spy.y})"
        if spy.unit_id is None:
            return f"  [{rank}] {spy.name} — in transit to {location} | return_turn:{spy.return_turn} | unit ID unavailable until arrival"
        operations = ", ".join(spy.available_ops) if spy.available_ops else "none"
        escape_routes = ", ".join(spy.escape_routes) or "UNKNOWN"
        return fields(
            f"  id:{spy.unit_id} [{rank}] {spy.name} — at {location} | moves:{spy.moves} | xp:{spy.xp}",
            fragment(f" | mission: {spy.current_mission}", spy.current_mission != "none"),
            f" | ops: {operations}",
            fragment(f" ** [ESCAPING — needs escape route] ** routes: {escape_routes}", spy.is_escaping),
        )

    def actions():
        if not any(spy.unit_id is not None for spy in spies):
            return None
        return [
            "", "Actions:",
            fragment(
                "  Escape: spy_action(unit_id, action='escape:<listed district>', target_x=0, target_y=0) — choose one legal route; route selection does not confirm completed travel.",
                any(spy.is_escaping for spy in spies),
            ),
            "  Travel: spy_action(unit_id, action='travel', target_x, target_y) — send spy to own city or city-state",
            "  Mission: spy_action(unit_id, action=MISSION_TYPE, target_x, target_y) — spy must already be in target city",
            "  Mission types: COUNTERSPY, GAIN_SOURCES, SIPHON_FUNDS, STEAL_TECH_BOOST, DISRUPT_ROCKETRY,"
            " SABOTAGE_PRODUCTION, GREAT_WORK_HEIST, RECRUIT_PARTISANS,"
            " NEUTRALIZE_GOVERNOR, FABRICATE_SCANDAL",
        ]

    return render_lines(f"Spies ({len(spies)}):", section(None, spies, spy_row), actions)


def narrate_units(
    units: list[lq.UnitInfo],
    threats: list[lq.ThreatInfo] | None = None,
    trade_status: lq.TradeRouteStatus | None = None,
    *, compact: bool = False,
) -> str:
    if not units:
        return "No units."
    trader_routes = {
        trader.unit_id: trader for trader in (trade_status.traders if trade_status else []) if trader.on_route
    }

    def unit_row(unit):
        strength = fields(
            fragment(f" CS:{unit.combat_strength}", unit.combat_strength > 0),
            fragment(f" RS:{unit.ranged_strength}", unit.combat_strength > 0 and unit.ranged_strength > 0),
        )
        readiness = "unknown" if unit.ready_to_move is None else str(unit.ready_to_move).lower()
        status = fields(
            fragment(f" [HP: {unit.health}/{unit.max_health}]", unit.health < unit.max_health),
            fragment(" (no moves)", unit.moves_remaining < 0.01),
            fragment(f" [ready:{readiness}]", not compact),
        )
        route = None
        if unit.unit_id in trader_routes:
            trader = trader_routes[unit.unit_id]
            route_type = "Domestic" if trader.is_domestic else "International"
            route = f" [ON ROUTE: {trader.route_origin} -> {trader.route_dest} ({route_type})]"
        charges = fragment(f" charges:{unit.build_charges}", unit.build_charges > 0)
        religion = fragment(f" [{(unit.religion or '').replace('RELIGION_', '')}]", bool(unit.religion))
        promotion = fragment(" **NEEDS PROMOTION**", unit.needs_promotion)
        upgrade = None
        if unit.can_upgrade:
            if compact:
                upgrade = f" upgrade:{unit.upgrade_target} ({unit.upgrade_cost}g)" if unit.upgrade_target else f" upgrade:(target unknown; {unit.upgrade_cost}g)"
            else:
                upgrade = f" **CAN UPGRADE to {unit.upgrade_target} ({unit.upgrade_cost}g)**" if unit.upgrade_target else f" **CAN UPGRADE (target unknown; {unit.upgrade_cost}g)**"
        moves = (
            f"{int(unit.moves_remaining)}/{int(unit.max_moves)}"
            if unit.moves_remaining == int(unit.moves_remaining)
            else f"{unit.moves_remaining:.1f}/{int(unit.max_moves)}"
        )
        details = fields(charges, religion, status, route, promotion, upgrade)
        row = _compact_row(
            unit.unit_id, unit.unit_index, unit.name, unit.unit_type, [unit.x, unit.y],
            f"{unit.combat_strength}/{unit.ranged_strength}", moves, readiness, details.strip(),
        ) if compact else fields(
            f"  {unit.name} ({unit.unit_type}) at ({unit.x},{unit.y}) —{strength} moves {moves}",
            details, f" [id:{unit.unit_id}, idx:{unit.unit_index}]",
        )
        return [
            row,
            section(None, unit.targets or [], lambda target: f"    >> CAN ATTACK: {target}"),
            fragment(f"    >> Can build: {', '.join(unit.valid_improvements or [])}", bool(unit.valid_improvements)),
        ]

    def threat_row(threat):
        ranged = fragment(f" RS:{threat.ranged_strength}", threat.ranged_strength > 0)
        return f"    {threat.unit_type} at ({threat.x},{threat.y}) — CS:{threat.combat_strength}{ranged or ''} HP:{threat.hp}/{threat.max_hp} ({threat.distance} tiles away)"

    def threat_blocks():
        if not threats:
            return None
        from collections import defaultdict

        by_owner = defaultdict(list)
        for threat in threats:
            by_owner[threat.owner_id].append(threat)

        def owner_block(owner_id):
            owner_threats = by_owner[owner_id]
            suffix = "" if len(owner_threats) == 1 else "s"
            if owner_id == 63:
                label = f"Barbarian ({len(owner_threats)} unit{suffix}):"
            else:
                city_state = " (city-state)" if owner_threats[0].is_city_state else ""
                label = f"{owner_threats[0].owner_name}{city_state} ({len(owner_threats)} unit{suffix}):"
            return [f"  {label}", section(None, sorted(owner_threats, key=lambda threat: threat.distance), threat_row)]

        owners = sorted(by_owner, key=lambda owner_id: (0 if owner_id == 63 else 1, -len(by_owner[owner_id])))
        return ["", f"Nearby threats ({len(threats)}):", section(None, owners, owner_block)]

    return render_lines(
        f"{len(units)} units:",
        fragment("JSON rows: [id,idx,name,type,[x,y],CS/RS,moves,ready,details]; HP omitted=full; upgrade=CAN UPGRADE.", compact),
        section(None, units, unit_row), threat_blocks,
    )


def narrate_builder_tasks(report: lq.BuilderTaskReport) -> str:
    tasks, builders = report.tasks, report.builders
    ready = [b for b in builders if b.ready is True]
    def builders_section(when=True):
        return section(
            f'BUILDERS ({len(builders)}):', builders,
            lambda b: f'  id:{b.unit_id} at ({b.x},{b.y}) — {b.charges} charges, {b.moves:g} moves; native ready {yes_no_unknown(b.ready)}',
            when=when,
        )
    header = [
        f"=== BUILDER TASKS ({len(tasks)} tasks, {len(ready)} native-ready builders) ===",
        fragment(
            "Resource advice incomplete: native resource visibility unknown; safe terrain and repair candidates retained.",
            report.resource_visibility_known is not True,
        ),
        "Advisory candidates; confirm current native eligibility before acting.",
        fragment("No builders with charges available.", not builders),
    ]
    if not tasks:
        empty_message = (
            "No improvement candidates identified in your territory."
            if report.resource_visibility_known is True
            else "No confirmed improvement candidates identified; resource advice is incomplete."
        )
        return render_lines(
            header, empty_message, fragment("", bool(builders)), builders_section(bool(builders)),

        )

    def task_row(task):
        if task.resource_class == 'pillaged':
            action = f'repair {task.resource}'
        else:
            improvement = task.improvement.removeprefix('IMPROVEMENT_')
            action = fields(fragment(f'{task.resource} — ', bool(task.resource)), f'build {improvement}')
        nearest = fragment(
            f' — nearest builder id:{task.nearest_builder_id}, hex distance {task.distance} (reachability unknown)',
            task.nearest_builder_id >= 0,
        )
        return f'  ({task.x},{task.y}): {action} [city: {task.city_name}]{nearest or ""}; {task.eligibility_note}'

    return render_lines(
        header,
        'Terrain/resource mapping is advisory; no remote operation checks. Distances are geometric, not path or reachability.',
        section(None, tasks, task_row), "", builders_section,
    )


def narrate_cities(
    cities: list[lq.CityInfo], distances: list[str] | None = None, *, compact: bool = False,
) -> str:
    if not cities:
        return "No cities."

    def city_row(city):
        building = city.currently_building if city.currently_building not in ("NONE", "nothing") else "nothing"
        production = fields(
            f"Building: {building}",
            fragment(f" ({city.production_turns_left} turns)", building != "nothing" and city.production_turns_left > 0),
        )
        if city.wall_max_hp > 0:
            defense = f" | Walls {city.wall_hp}/{city.wall_max_hp} Garrison {city.garrison_hp}/{city.garrison_max_hp} Def:{city.defense_strength}"
        elif city.garrison_max_hp > 0:
            defense = f" | HP:{city.garrison_hp}/{city.garrison_max_hp} Def:{city.defense_strength}"
        elif city.defense_strength > 0:
            defense = f" | Def:{city.defense_strength}"
        else:
            defense = ""
        garrison = city.garrison_unit.replace("UNIT_", "") if city.garrison_unit else "none"
        defense += f" Gar:{garrison}" if defense else f" | Gar:{garrison}"
        loyalty = None
        if city.loyalty_per_turn < 0 or city.loyalty < 75:
            flip = fragment(f", flips in {city.turns_to_loyalty_flip} turns", city.turns_to_loyalty_flip > 0)
            loyalty = f" | !! Loyalty: {city.loyalty:.0f}/{city.loyalty_max:.0f} ({city.loyalty_per_turn:+.1f}/turn{flip or ''})"
        growth = (
            f"STAGNANT ({city.food_surplus:+.1f} food/t)"
            if city.turns_to_grow <= 0 or city.food_surplus <= 0
            else f"{city.food_stored:.0f}/{city.growth_threshold} food ({city.turns_to_grow}t, {city.food_surplus:+.1f}/t)"
        )
        religion = "unknown"
        if city.religion_majority_id == -1:
            religion = "none (id:-1)"
        elif city.religion_majority_id is not None:
            religion = f"{city.religion_majority_name or 'name unknown'} (id:{city.religion_majority_id})"
        row = _compact_row(
            city.city_id, city.name, city.population, [city.x, city.y],
            [_compact_rounded(v) for v in (city.food, city.production, city.gold, city.science, city.culture)],
            _compact_rounded(city.housing), city.amenities, growth,
            production.removeprefix("Building: "), (defense + (loyalty or "")).removeprefix(" | "), religion,
        ) if compact else (
            f"  {city.name} (pop {city.population}) at ({city.x},{city.y}) — "
            f"Food {city.food:.0f} Prod {city.production:.0f} Gold {city.gold:.0f} "
            f"Sci {city.science:.0f} Cul {city.culture:.0f} | Housing {city.housing:.0f} Amenities {city.amenities} | "
            f"Growth: {growth} | {production}{defense}{loyalty or ''} | Religion:{religion} [id:{city.city_id}]"
        )

        def growth_warning():
            if city.food_surplus < 0:
                return f"    !! STARVING: {city.food_surplus:+.1f} food/t — city will lose population!"
            if city.food_surplus == 0 and city.turns_to_grow <= 0:
                return "    !! STAGNANT: 0 food surplus; cause not established by this query"
            if city.turns_to_grow > 15:
                return f"    !! SLOW GROWTH: {city.turns_to_grow} turns to next pop; inspect food, housing and native growth modifiers"
            return None

        def district_line():
            if not city.districts:
                return None
            values = " ".join(
                f"{kind.replace('DISTRICT_', '')}({coords})"
                for value in city.districts for kind, coords in [value.split("@")]
            )
            return f"    Districts: {values}"

        def pillaged_line():
            if not (city.pillaged_districts or city.pillaged_buildings):
                return None
            names = [value.replace("DISTRICT_", "") for value in city.pillaged_districts]
            names += [value.replace("BUILDING_", "") for value in city.pillaged_buildings]
            return f"    !! PILLAGED: {', '.join(names)} (repair via set_city_production)"

        target_label = "NATIVE RANGED TARGET" if city.attack_targets_known is True else "UNVERIFIED TARGET"
        pillaged_tiles = [value.replace("@", " (") + ")" for value in (city.pillaged_improvements or [])]
        resources = [value.replace("@", " (") + ")" for value in (city.unimproved_resources or [])]
        return [
            row, growth_warning,
            fragment("    !! INVALID QUEUE (nonempty, zero item hash; unchanged) — inspect production before choosing a new item", city.currently_building == "CORRUPTED_QUEUE"),
            fragment("    City ranged targets: unknown (native observation unavailable)", city.attack_targets_known is False),
            section(None, city.attack_targets or [], lambda target: f"    >> {target_label}: {target}"),
            district_line,
            fragment(f"    Buildings: {', '.join(city.buildings or [])}", bool(city.buildings)),
            pillaged_line,
            fragment(f"    !! PILLAGED TILES: {', '.join(pillaged_tiles)} (send builder to repair)", bool(city.pillaged_improvements)),
            fragment("    Resource advice incomplete: native resource visibility unknown.", city.resource_visibility_known is False),
            fragment(f"    Unimproved owned resources (eligibility unchecked): {', '.join(resources)}", bool(city.unimproved_resources)),
            fragment(f"    Archaeology sites (not builder tasks): {', '.join(city.archaeology_sites or [])}", bool(city.archaeology_sites)),
        ]

    return render_lines(
        f"{len(cities)} cities:",
        fragment(
            "Religion majority: InGame native getter; GameCore freshness unverified.",
            any(city.religion_majority_source == "InGame" for city in cities),
        ),
        fragment("JSON rows: [id,name,pop,[x,y],[Food,Prod,Gold,Sci,Cul],Housing,Amenities,Growth,Building,Defense/Loyalty,Religion].", compact),
        section(None, cities, city_row),
        fragment("", bool(distances)),
        section("City Distances:", distances or [], lambda distance: f"  {distance}", when=bool(distances)),
    )


def narrate_pathing_estimate(est: lq.PathingEstimate) -> str:
    def native_summary():
        timing = "current turn" if est.turns == 0 else f"{est.turns} future turn(s)"
        return (
            f"Native path preview: destination labeled {timing}; "
            f"{est.reachable_this_turn}/{est.total_tiles} path tiles labeled current turn (includes origin)."
        )

    summary = match(
        (est.turns is None, "Path/reachability unknown: native observation missing or inconsistent."),
        (est.turns == -2, "Unit has no moves remaining this turn."),
        (est.turns == -1 and est.source == "native", "No native path returned for the currently visible destination."),
        (est.turns is not None and est.turns < 0, "No native path to the destination returned. It may be in fog, behind foreign borders, or blocked by impassable terrain."),
        (est.source == "native", native_summary),
        default=lambda: (
            f"Legacy heuristic preview: ~{est.turns} turns; {est.total_tiles} path tiles, "
            f"{est.reachable_this_turn} in the geometric/reachable set. Actual movement eligibility unknown."
        ),
    )

    def fact(value):
        if value is None:
            return "unknown"
        if isinstance(value, bool):
            return str(value).lower()
        return f"{value:g}" if isinstance(value, (int, float)) else str(value)

    has_path = est.turns is not None and est.turns >= 0 and any(est.waypoints)
    return render_lines(
        summary,
        fragment("  Path preview: " + " -> ".join(est.waypoints), has_path),
        fragment("  Native turn labels (1=current): " + " -> ".join(map(str, est.path_turns or [])), has_path and bool(est.path_turns)),
        fragment(
            f"  Movement facts: moves={fact(est.moves_remaining)}, "
            f"effective_moves={fact(est.movement_moves_remaining)}, ZOC={fact(est.moved_into_zoc)}, "
            f"busy={fact(est.game_core_busy)}, target_can_start={fact(est.can_start_target)}, "
            f"flags={fact(est.move_flags)}.", est.source == "native",
        ),
        fragment(f"  Observation: {est.observation_reason}.", est.source == "native" and bool(est.observation_reason)),
        fragment("  ZOC records entry this turn; it alone does not establish whether this move can execute.", est.source == "native"),
        fragment(
            "  Preview does not guarantee displacement or route: move submits the destination and flags; "
            "the engine chooses the executed route. Read back the result.",
            est.source == "native" or (est.turns is not None and est.turns >= 0),
        ),
    )


def narrate_combat_estimate(est: lq.CombatEstimate) -> str:
    attack_type = "Ranged" if est.is_ranged else "Melee"
    modifiers = ", ".join(est.modifiers) if est.modifiers else "none"
    return render_lines(
        f"Native combat preview ({attack_type}):",
        f"  {est.attacker_type} (CS:{est.attacker_cs}, HP:{est.attacker_hp}) vs "
        f"{est.defender_type} (CS:{est.defender_cs}, HP:{est.defender_hp})",
        f"  Modifiers: {modifiers}",
        f"  Est damage to defender: ~{est.est_damage_to_defender}",
        fragment(f"  Est damage to attacker: ~{est.est_damage_to_attacker}", not est.is_ranged),
        fragment("  -> LIKELY KILL", est.est_damage_to_defender >= est.defender_hp),
        fragment(
            "  -> WARNING: attacker likely dies!",
            est.est_damage_to_defender < est.defender_hp
            and not est.is_ranged and est.est_damage_to_attacker >= est.attacker_hp,
        ),
    )


def narrate_city_production(options: list[lq.ProductionOption]) -> str:
    if not options:
        return "No production options available."
    units = [o for o in options if o.category == "UNIT" and not o.is_repair]
    buildings = [o for o in options if o.category == "BUILDING" and not o.is_repair]
    districts = [o for o in options if o.category == "DISTRICT" and not o.is_repair]
    projects = [o for o in options if o.category == "PROJECT"]
    repairs = [o for o in options if o.is_repair]

    def _fmt(o: lq.ProductionOption) -> str:
        t = f", {o.turns} turns" if o.turns is not None else ", turns unknown"
        purchases = []
        for q in o.purchases:
            currency = 'gold' if q.currency == 'YIELD_GOLD' else 'faith'
            price = number(q.cost) if q.cost is not None else 'unavailable'
            state = {True: 'can buy', False: 'cannot buy', None: 'eligibility unknown'}[q.can_purchase]
            balance = f"; balance {number(q.balance)}" if q.balance is not None else '; balance unknown'
            if q.cost is not None and q.balance is not None and q.balance < q.cost:
                balance += f"; shortfall {number(q.cost-q.balance)}"
            reasons = '; ' + '; '.join(q.reasons).replace('[NEWLINE]', ' / ').replace('\n', ' / ') if q.reasons else ''
            purchases.append(f"{currency} {price} [{state}{balance}{reasons}]")
        if not o.purchases and o.gold_cost >= 0:
            purchases.append(f"gold {number(o.gold_cost)} [eligibility unknown; legacy price only]")
        buy = '; ' + '; '.join(purchases) if purchases else ''
        production = f"production {number(o.cost)}{t}" if o.can_produce is True else (
            'production unavailable' if o.can_produce is False else 'production eligibility unknown')
        if o.can_produce is True:
            production+=f", invested {number(o.production_progress)}"
        if o.base_cost is not None and o.base_cost!=o.cost:
            production+=f", static base {number(o.base_cost)}"
        tag = " [REPAIR]" if o.is_repair else ""
        coords = ""
        if o.is_repair and o.repair_x is not None:
            coords = f" at ({o.repair_x},{o.repair_y})"
        return f"  {o.item_name}{tag}{coords} ({production}{buy})"

    lines = []
    for heading, rows in (
        ("Units:", units),
        ("Buildings:", buildings),
        ("Districts:", districts),
        ("Projects:", projects),
        ("Repairs (pillaged — queue to fix):", repairs),
    ):
        if rows:
            append_section(lines, heading, rows, _fmt)
    return "\n".join(lines)


def narrate_map(tiles: list[lq.TileInfo]) -> str:
    def yield_number(value):
        return str(int(value)) if value == int(value) else str(value)

    def tile_row(tile):
        resource = None
        if tile.resource:
            marker = {"strategic": "*", "luxury": "+"}.get(tile.resource_class, "")
            resource = f"[{tile.resource.replace('RESOURCE_', '')}{marker}]"
        improvement = None
        if tile.improvement:
            pillaged = " PILLAGED" if tile.is_pillaged else ""
            improvement = f"({tile.improvement.replace('IMPROVEMENT_', '')}{pillaged})"
        route = "Railroad" if tile.route_type == 4 else "Road"

        def yield_block():
            if not tile.yields:
                return None
            food, production, gold = tile.yields[:3]
            values = fields(
                f"F:{yield_number(food)} P:{yield_number(production)}",
                fragment(f" G:{yield_number(gold)}", gold != 0),
                *(
                    fragment(f" {label}:{yield_number(value)}", value != 0)
                    for label, value in zip(("S", "C", "Fa"), tile.yields[3:])
                ),
            )
            return "{" + values + "}"

        if tile.owner_id < 0:
            owner = None
        elif tile.owner_name:
            owner = f" (owned by {tile.owner_name.replace(':CS', ' [City-State]')})"
        else:
            owner = f" (owned by player {tile.owner_id})"
        terrain = fields(
            tile.terrain.replace("TERRAIN_", ""), fragment("Hills", tile.is_hills),
            fragment((tile.feature or "").replace("FEATURE_", ""), bool(tile.feature)),
            resource, fragment("River", tile.is_river), fragment("Coast", tile.is_coastal),
            fragment("FreshWater", tile.is_fresh_water and not tile.is_river), improvement,
            fragment(f"({route})", tile.route_type >= 0),
            fragment(f"[{(tile.district or '').replace('DISTRICT_', '')}]", bool(tile.district)),
            yield_block, sep=" ",
        )
        return fields(
            f"  ({tile.x},{tile.y}): {terrain}", owner,
            fragment(" [fog]", tile.visibility == "revealed"),
            fragment(f" [mv:{tile.movement_cost}]", tile.movement_cost > 1),
            fragment(f" [my: {', '.join(tile.own_units or [])}]", bool(tile.own_units)),
            fragment(f" **[{', '.join(tile.units or [])}]**", bool(tile.units)),
        )

    return list_report(
        tiles, "No tiles.", f"{len(tiles)} tiles:", tile_row,
        before="Yield source: GameCore_Tuner Plot:GetYield; modifier completeness/native age unverified; "
        "not interchangeable with InGame city-worked yields. Within yield blocks, unlisted G/S/C/Fa=0; no yield block=unknown.",
    )


def narrate_strategic_map(data: lq.StrategicMapData) -> str:
    dir_names = ["N", "NE", "SE", "S", "SW", "NW"]
    lines = ["=== STRATEGIC MAP ===", ""]

    lines.append("FOG BOUNDARIES (distance to unexplored, -1 = fully explored):")
    for fb in data.fog_boundaries:
        dir_strs = []
        explore_dirs = []
        for i, d in enumerate(fb.fog_distances):
            label = dir_names[i] if i < len(dir_names) else f"D{i}"
            if d == -1:
                dir_strs.append(f"{label}:clear")
            else:
                dir_strs.append(f"{label}:{d}")
                if d <= 5:
                    explore_dirs.append(label)
        suffix = ""
        if explore_dirs:
            suffix = f" <- EXPLORE {'/'.join(explore_dirs)}!"
        lines.append(
            f"  {fb.city_name} ({fb.city_x},{fb.city_y}): {' '.join(dir_strs)}{suffix}"
        )

    luxuries = [r for r in data.unclaimed_resources if "LUXURY" in r.resource_class]
    strategics = [
        r for r in data.unclaimed_resources if "STRATEGIC" in r.resource_class
    ]
    if luxuries or strategics:
        lines.extend(["", "UNCLAIMED RESOURCES (revealed, unowned):"])
        append_rows(lines, luxuries, lambda r: f"  {r.resource_type.replace('RESOURCE_', '')}+ at ({r.x},{r.y}) — luxury")
        append_rows(lines, strategics, lambda r: f"  {r.resource_type.replace('RESOURCE_', '')}* at ({r.x},{r.y}) — strategic")
    elif not data.fog_boundaries:
        lines.append("\nNo data available.")

    return "\n".join(lines)


def narrate_settle_candidates(candidates: list[lq.SettleCandidate]) -> str:
    water_names = {"fresh": "fresh water", "coast": "coast", "none": "no water"}
    text = lambda value: 'unknown' if value is None else str(value)

    def candidate_row(indexed):
        index, candidate = indexed
        water = water_names.get(candidate.water_type, candidate.water_type)
        loyalty = 'unknown' if candidate.loyalty_pressure is None else f'{candidate.loyalty_pressure:g}'
        owner = 'unknown' if candidate.owner_id is None else ('unclaimed' if candidate.owner_id == -1 else str(candidate.owner_id))
        incomplete = '' if candidate.resource_visibility_known is True else '; resource observations incomplete'
        header = f"  #{index} ({candidate.x},{candidate.y}): F:{text(candidate.total_food)} P:{text(candidate.total_prod)} — {water}, revealed defense terrain:{candidate.defense_score}; owner {owner}, visible now {yes_no_unknown(candidate.visible_now)}; native loyalty warning {loyalty}{incomplete}"
        subtotal = fragment(
            f"     Current observed subtotal F:{text(candidate.observed_food_subtotal)} ({candidate.food_observed_tiles}/{candidate.dynamic_tiles_total} tiles), "
            f"P:{text(candidate.observed_prod_subtotal)} ({candidate.production_observed_tiles}/{candidate.dynamic_tiles_total}); "
            f"resource observations {candidate.resource_observed_tiles}/{candidate.dynamic_tiles_total}; visible tiles {candidate.current_visible_tiles}/{candidate.dynamic_tiles_total}.",
            candidate.dynamic_tiles_total is not None,
        )
        resources = [
            f"[{value.split(':', 1)[0]}] {value.split(':', 1)[1]}" if ":" in value else value
            for value in (candidate.resources or [])
        ]
        return [header, subtotal, fragment(f"     {', '.join(resources)}", bool(candidate.resources))]

    return list_report(
        candidates, "No settlement terrain candidates confirmed in the requested scope.",
        f"{len(candidates)} settlement terrain possibilities (unranked; native founding eligibility unverified):",
        candidate_row, indexed=True,
        before="Current F/P totals cover the revealed radius-3 footprint only when every tile is observed. Fogged dynamic yields/resources stay unknown; subtotals are current observations, not worked-city or net yields. Center ownership may be unknown; loyalty is the native settler warning, not a full forecast.",
    )


def resource_plot_description(resource) -> str:
    owner='unknown' if resource.owner_id is None else ('unclaimed' if resource.owner_id==-1 else f'player {resource.owner_id}')
    return (f"owner {owner}; visible now {yes_no_unknown(resource.visible_now)}; "
        f"facility {resource.improvement_type or 'unknown'}; pillaged {yes_no_unknown(resource.pillaged)}; "
        f"work unit {resource.work_unit or 'unknown'} (type hint, eligibility unchecked)")


def narrate_empire_resources(
    stockpiles: list[lq.ResourceStockpile],
    owned: list[lq.OwnedResource],
    nearby: list[lq.NearbyResource],
    luxuries: dict[str, int],
    *, visibility_known: bool | None = None,
) -> str:
    if not stockpiles and not owned and not nearby and not luxuries:
        return ("No resources found in the completed empire resource scan." if visibility_known is True else
            "Resource scan incomplete/unknown; no complete resource absence established.")
    class_prefix = {"strategic": "S", "luxury": "L", "bonus": "B"}

    def stockpile_row(stockpile):
        net = stockpile.per_turn - stockpile.demand
        details = fields(
            fragment(f"income {stockpile.per_turn}", stockpile.per_turn > 0),
            fragment(f"import {stockpile.imported}", stockpile.imported > 0),
            fragment(f"demand {stockpile.demand}", stockpile.demand > 0), sep=", ",
        )
        return fields(
            f"  {stockpile.name}: {stockpile.amount}/{stockpile.cap} ({'+' if net >= 0 else ''}{net}/turn)",
            fragment(f" [{details}]", bool(details)),
        )

    def luxury_row(item):
        name, count = item
        return f"  {name}: {count}" + (f" ({count - 1} tradeable)" if count > 1 else "")

    def owned_section(spec):
        resource_class, label = spec
        items = [resource for resource in owned if resource.resource_class == resource_class]
        return section(
            f"\n{label}:", items,
            lambda resource: f"  {resource.name} at ({resource.x},{resource.y}) — " + resource_plot_description(resource),
            when=bool(items),
        )

    class_sections = (
        ("strategic", "Strategic Tiles"), ("luxury", "Luxury Tiles"),
        ("bonus", "Bonus Tiles"), ("artifact", "Archaeology Sites"),
        ("unknown", "Other Resource Observations"),
    )
    return render_lines(
        "Empire Resources:",
        fragment('Resource visibility/scan completeness unknown; partial observations follow.', visibility_known is not True),
        section("\nStrategic Stockpiles:", stockpiles, stockpile_row, when=bool(stockpiles)),
        section("\nLuxury Resources:", sorted(luxuries.items()), luxury_row, when=bool(luxuries)),
        section(None, class_sections, owned_section),
        section(
            "\nNearby Resource Observations (ownership shown separately):", nearby,
            lambda r: f"  [{class_prefix.get(r.resource_class, '?')}] {r.name} at ({r.x},{r.y}) — {r.distance} tiles from {r.nearest_city}; " + resource_plot_description(r),
            when=bool(nearby),
        ),
        'Facility presence/pillage does not confirm resource supply or yields. Purchase/development eligibility unchecked; fogged foreign plot details stay unknown.',
    )


def narrate_diplomacy(civs: list[lq.CivInfo]) -> str:
    if not civs:
        return "No known civilizations."
    lines = [f"{len(civs)} civilizations:"]
    for c in civs:
        if not c.has_met:
            lines.append(f"  {c.civ_name} ({c.leader_name}) — not met")
            continue
        war_str = " **AT WAR**" if c.is_at_war else ""
        if c.alliance_type:
            level_str = f" Lv{c.alliance_level}" if c.alliance_level > 0 else ""
            alliance_str = f" ({c.alliance_type} alliance{level_str})"
        else:
            alliance_str = ""
        lines.append(
            f"  {c.civ_name} ({c.leader_name}) — {c.diplomatic_state} ({c.relationship_score:+d}){war_str}{alliance_str} [player {c.player_id}]"
        )
        lines.append(f"    Identity: civilization_type={c.civilization_type or 'unknown'} | leader_type={c.leader_type or 'unknown'}")
        if c.num_cities > 0:
            if c.visible_cities:
                city_parts = []
                for vc in c.visible_cities:
                    loy_warn = ""
                    if vc.loyalty_per_turn < -0.5 or vc.loyalty < 50:
                        loy_warn = (
                            f" !! loy {vc.loyalty:.0f} ({vc.loyalty_per_turn:+.1f}/t)"
                        )
                    walls_str = " [walls]" if vc.has_walls else ""
                    city_parts.append(
                        f"{vc.name} pop {vc.population} ({vc.x},{vc.y}){walls_str}{loy_warn}"
                    )
                hidden = c.num_cities - len(c.visible_cities)
                fog_str = f" + {hidden} in fog" if hidden > 0 else ""
                lines.append(
                    f"    Cities ({c.num_cities}): {'; '.join(city_parts)}{fog_str}"
                )
            else:
                lines.append(f"    Cities: {c.num_cities} (all in fog)")
        if c.military_strength > 0:
            our_mil = getattr(c, "_our_military", 0)
            if our_mil > 0:
                ratio = c.military_strength / our_mil
                ratio_str = f" ({ratio:.1f}x)" if ratio >= 1.2 or ratio <= 0.8 else ""
                threat_flag = ""
                if ratio >= 1.5 and c.diplomatic_state in (
                    "UNFRIENDLY",
                    "DENOUNCED",
                    "WAR",
                ):
                    threat_flag = " !! MILITARY THREAT"
                elif ratio >= 2.0:
                    threat_flag = " !! MUCH STRONGER"
                lines.append(
                    f"    Military: {c.military_strength} vs our {our_mil}{ratio_str}{threat_flag}"
                )
            else:
                lines.append(f"    Military: {c.military_strength}")
        access = []
        if c.has_delegation:
            access.append("we have delegation")
        if c.they_have_delegation:
            access.append("they have delegation")
        if c.has_embassy:
            access.append("we have embassy")
        if c.they_have_embassy:
            access.append("they have embassy")
        if c.grievances > 0:
            access.append(f"grievances: {c.grievances}")
        if access:
            lines.append(f"    Access: {', '.join(access)}")
        if c.modifiers:
            append_rows(lines, c.modifiers, lambda m: f"    {m.score:+d} {m.text}")
        if c.defensive_pacts:
            pact_names = []
            for pid in c.defensive_pacts:
                pact_civ = next((ci for ci in civs if ci.player_id == pid), None)
                if pact_civ:
                    pact_names.append(f"{pact_civ.civ_name} (player {pid})")
                else:
                    pact_names.append(f"player {pid}")
            lines.append(f"    !! DEFENSIVE PACTS with: {', '.join(pact_names)}")
        if c.agendas:
            for a in c.agendas:
                if a.name == "???":
                    lines.append(f"    Agenda: [Hidden] — {a.description}")
                else:
                    prefix = "[Hidden] " if a.category == "HIDDEN" else ""
                    lines.append(f"    Agenda: {prefix}{a.name} — {a.description}")
        if c.available_actions:
            actions_str = ", ".join(
                a.replace("_", " ").title() for a in c.available_actions
            )
            lines.append(f"    Can: {actions_str}")
    return "\n".join(lines)


def narrate_diplomacy_sessions(context: lq.DiplomacyContext) -> str:
    if context.status == "UNKNOWN":
        identities = ", ".join(s.other_civ_name for s in context.sessions)
        return (f"Diplomacy context UNKNOWN: {context.reason}. "
                f"Verified session participants: {identities or 'unavailable'}. "
                "Read again before responding; current dialogue and incoming proposal are unverified.")
    sessions = context.sessions
    if context.status == "NONE":
        return "No pending diplomacy sessions."
    lines = [f"Diplomacy context {context.status}: {len(sessions)} pending session(s):"]
    if context.negotiation_summary:
        lines.append(context.negotiation_summary)
    for s in sessions:
        lines.append(
            f"  {s.other_civ_name} ({s.other_leader_name}) — "
            f"session {s.session_id}, player {s.other_player_id}"
        )
        if s.dialogue_text:
            lines.append(f'  Says: "{s.dialogue_text}"')
        if s.reason_text:
            lines.append(f"  Reason: {s.reason_text}")
        if s.buttons:
            lines.append(f"  Buttons: {s.buttons}")
        if s.deal_summary:
            summary = s.deal_summary
            if context.negotiation_summary and context.negotiation_phase != "ACCEPTABLE":
                summary = summary.replace("They offer:", "Native incoming items from them:").replace("You offer:", "Native incoming items from us:")
            lines.append(f"  Deal: {summary}")
            lines.append(
                f"  Current incoming deal or demand; inspect negotiation eligibility before respond_to_trade(other_player_id={s.other_player_id}, accept=True/False)"
            )
        elif getattr(s, "choice_status", "UNKNOWN") == "KNOWN":
            choices = ", ".join(key.removeprefix("CHOICE_") for key in s.choice_keys)
            lines.append("  Current native choices: " + (choices or "none"))
            for choice in s.choices:
                meaning = choice.text or "Meaning UNKNOWN; do not infer an effect from this key."
                lines.append(f"    {choice.key.removeprefix('CHOICE_')}: {meaning}")
                if choice.diplomatic_action_type:
                    lines.append(f"      Native action: {choice.diplomatic_action_type}")
                if choice.tooltip:
                    lines.append(f"      Native description: {choice.tooltip}")
        else:
            lines.append("  Current native choices UNKNOWN; no response is authorized by visible text alone.")
    return "\n".join(lines)


def narrate_tech_civics(tc: lq.TechCivicStatus) -> str:
    completed = fragment(
        f" | Completed: {tc.completed_tech_count} techs, {tc.completed_civic_count} civics",
        tc.completed_tech_count > 0 or tc.completed_civic_count > 0,
    ) or ""
    research = (
        f"Researching: {tc.current_research} ({research_turns(tc.current_research_turns)}){completed}"
        if tc.current_research != "None" else f"No technology being researched!{completed}"
    )

    def civic_line():
        if tc.current_civic == "None":
            return "No civic being progressed!"
        turns = research_turns(tc.current_civic_turns, tc.current_civic_turns_source)
        progress = f"{tc.current_civic_progress_pct}%, " if tc.current_civic_progress_pct is not None else ""
        if tc.current_civic_progress_pct is None and tc.current_civic_turns_source is not None:
            progress = "progress unknown, "
        return f"Civic: {tc.current_civic} ({progress}{turns})"

    techs = sorted(tc.available_techs or [], key=lambda option: option.turns if option.turns >= 0 else float("inf"))
    civics = sorted(tc.available_civics or [], key=lambda option: option.turns if option.turns is not None and option.turns >= 0 else float("inf"))
    era_order = ("ERA_ANCIENT", "ERA_CLASSICAL", "ERA_MEDIEVAL", "ERA_RENAISSANCE", "ERA_INDUSTRIAL", "ERA_MODERN", "ERA_ATOMIC", "ERA_INFORMATION", "ERA_FUTURE")
    era_rank = {era: index for index, era in enumerate(era_order)}

    def locked_section(heading, options, type_attribute):
        if not options:
            return None
        by_era = {}
        for option in options:
            option_type = getattr(option, type_attribute)
            row = f"  {option.name} ({option_type}) — needs: {', '.join(option.missing_prereqs)}{boost_suffix(option)}"
            by_era.setdefault(option.era or "UNKNOWN", []).append(row)

        def era_block(era):
            return [f"  -- {era.replace('ERA_', '')} --", by_era[era]]

        return [heading, section(None, sorted(by_era, key=lambda era: era_rank.get(era, 99)), era_block)]

    return render_lines(
        research, civic_line,
        section("\nAvailable techs:", techs, research_option_row, when=bool(techs)),
        section("\nAvailable civics:", civics, lambda option: research_option_row(option, civic=True), when=bool(civics)),
        locked_section("\nLocked techs (prerequisites missing):", tc.locked_techs, "tech_type"),
        locked_section("\nLocked civics (prerequisites missing):", tc.locked_civics, "civic_type"),
    )


def narrate_pending_deals(context: lq.DiplomacyContext) -> str:
    if context.outgoing_summary:
        return context.outgoing_summary + "\nReview this counteroffer, then use trade respond PLAYER_ID --accept --fingerprint FINGERPRINT --dry-run, or trade respond PLAYER_ID --reject --dry-run."
    if context.status == "UNKNOWN":
        return (f"Incoming proposal context UNKNOWN: {context.reason}. "
                "Run diplomacy pending before responding.")
    if context.status == "DIALOGUE":
        return "Diplomacy context DIALOGUE: the current encounter is a dialogue. Run diplomacy pending."
    if context.status == "NONE":
        return "No pending trade deals (NONE: no open diplomacy session)."
    deals = context.deals
    lines = [f"Current INCOMING deal or demand: {len(deals)} proposal(s):"]

    def item_row(item, symbol, show_amount):
        duration = f" for {item.duration} turns" if item.duration > 0 else ""
        amount = f" x{item.amount}" if show_amount and (item.amount > 1 or item.item_type == "GOLD") else ""
        return f"    {symbol} {item.name}{amount}{duration}"

    if context.negotiation_summary:
        lines.append(context.negotiation_summary)
    for d in deals:
        lines.append(
            f"\n  From: {d.other_player_name} ({d.other_leader_name}) [player {d.other_player_id}]"
        )

        their_names = {i.name for i in d.items_from_them}
        our_names = {i.name for i in d.items_from_us}
        mutual_names = their_names & our_names

        mutual = [i for i in d.items_from_them if i.name in mutual_names]
        their_only = [i for i in d.items_from_them if i.name not in mutual_names]
        our_only = [i for i in d.items_from_us if i.name not in mutual_names]

        if mutual:
            lines.append("  Mutual:")
            append_rows(lines, mutual, lambda item: item_row(item, "=", False))
        if their_only:
            lines.append("  Native incoming items from them:" if context.negotiation_summary and context.negotiation_phase != "ACCEPTABLE" else "  They offer:")
            append_rows(lines, their_only, lambda item: item_row(item, "+", True))
        if our_only:
            lines.append("  Native incoming items from us:" if context.negotiation_summary and context.negotiation_phase != "ACCEPTABLE" else "  They want:")
            append_rows(lines, our_only, lambda item: item_row(item, "-", True))
        lines.append(
            f"  -> Inspect native negotiation eligibility before respond_to_trade(other_player_id={d.other_player_id}, accept=True/False)"
        )
    return "\n".join(lines)


def narrate_deal_options(opts: lq.DealOptions) -> str:
    def resource_section(spec):
        side, luxuries, strategics = spec
        if not (luxuries or strategics):
            return None
        return [
            f"\n{side} tradeable resources:",
            fragment(f"  Luxuries: {', '.join(luxuries)}", bool(luxuries)),
            fragment(f"  Strategics: {', '.join(strategics)}", bool(strategics)),
        ]

    def city_section(spec):
        side, cities = spec

        def row(city):
            capital = " (CAPITAL)" if city.is_capital else ""
            return f"  {city.name} (id={city.city_id}, pop {city.population}){capital}"

        return section(f"\n{side} cities ({len(cities)}):", cities, row, when=bool(cities))

    alliance = match(
        (bool(opts.current_alliance), lambda: f"  Alliance: {opts.current_alliance} (active)"),
        (opts.alliance_eligible, "  Alliance: at least one native type is eligible; form_alliance checks the selected type"),
        default="  Alliance: no currently verified eligible native type",
    )
    return render_lines(
        f"Trade options with {opts.other_civ_name} (player {opts.other_player_id}):",
        "\nEconomy:",
        f"  Our gold: {opts.our_gold} ({opts.our_gpt:+d}/turn) | Favor: {opts.our_favor}",
        f"  Their gold: {opts.their_gold} ({opts.their_gpt:+d}/turn) | Favor: {opts.their_favor}",
        section(None, (
            ("Our", opts.our_luxuries, opts.our_strategics),
            ("Their", opts.their_luxuries, opts.their_strategics),
        ), resource_section),
        section(None, (("Our", opts.our_cities), ("Their", opts.their_cities)), city_section),
        "\nAgreements:",
        f"  Open borders: {'active' if opts.has_open_borders else 'not active (available)'}", alliance,
    )


def _describe_trade_item(item: lq.TestTradeItem) -> str:
    if item.item_type == "GOLD":
        if item.duration > 0:
            return f"{item.amount} gold/turn ({item.duration} turns)"
        return f"{item.amount} gold"
    elif item.item_type == "RESOURCE":
        name = (f"Resource (id={item.value_id})" if item.value_id.lstrip("-").isdigit()
                else item.value_id.replace("RESOURCE_", "").replace("_", " ").title())
        dur = f" ({item.duration} turns)" if item.duration > 0 else ""
        amt = f" x{item.amount}" if item.amount > 1 else ""
        return f"{name}{amt}{dur}"
    elif item.item_type == "AGREEMENT":
        if item.subtype_id.lstrip("-").isdigit():
            return f"Agreement (subtype={item.subtype_id}, value={item.value_id}, duration={item.duration} turns)"
        name = item.subtype_id.replace("DIPLOACTION_", "").replace("_", " ").title()
        return f"{name} (duration={item.duration} turns)"
    elif item.item_type == "FAVOR":
        return f"{item.amount} diplomatic favor"
    elif item.item_type == "CITY":
        return f"City (id={item.value_id})"
    elif item.item_type == "GREAT_WORK":
        return f"Great Work (id={item.value_id or 'UNKNOWN'})"
    return f"{item.item_type} ({item.amount})"


def narrate_test_trade(result: lq.TestTradeResult, *, preview: bool = True, include_guidance: bool = True) -> str:
    def side(items, owner):
        return [item for item in items if item.side == owner]

    def offer(label, items):
        return fragment(
            f"  {label}: " + ", ".join(_describe_trade_item(item) for item in items),
            bool(items),
        )

    def response():
        if result.rejected:
            return "\nAI response: REJECTED — these terms were not accepted"
        proposed_key = sorted((item.side, item.item_type, item.amount, item.duration) for item in result.proposed)
        counter_key = sorted((item.side, item.item_type, item.amount, item.duration) for item in result.counter)
        if proposed_key == counter_key:
            return "\nAI response: ACCEPTABLE — this deal would be accepted as-is"
        return [
            "\nAI counter-offer (what they consider fair):",
            offer("We give", side(result.counter, "US")),
            offer("They give", side(result.counter, "THEM")),
            fragment("\nAdjust your proposal to match or exceed the counter-offer, then use mode='send' to commit.", include_guidance),
        ]

    return render_lines(
        f"{'Trade test' if preview else 'Native trade response'} with {result.other_civ_name} (player {result.other_player_id}):",
        fragment("\nYour proposal:", bool(result.proposed)),
        offer("We offer", side(result.proposed, "US")),
        offer("We request", side(result.proposed, "THEM")), response,
    )


def narrate_policies(gov: lq.GovernmentStatus) -> str:
    def cost_line():
        if gov.policy_unlock_cost == 0:
            return "Policy change cost: free"
        if gov.policy_unlock_cost is None:
            return "Policy change cost: unknown"
        currency = gov.policy_unlock_currency or "unknown currency"
        balance = f"{gov.policy_unlock_balance:g}" if gov.policy_unlock_balance is not None else "unknown"
        return f"Policy change cost: {gov.policy_unlock_cost:g} {currency}; balance: {balance}"

    def slot_row(slot):
        label = slot.slot_type.replace("SLOT_", "").title()
        current = f"{slot.current_policy_name} ({slot.current_policy})" if slot.current_policy else "EMPTY"
        return f"  Slot {slot.slot_index} ({label}): {current}"

    def policy_group(slot_type):
        policies = [policy for policy in (gov.available_policies or []) if policy.slot_type == slot_type]
        label = slot_type.replace("SLOT_", "").title()
        return section(
            f"  {label}:", policies,
            lambda p: f"    {p.name} ({p.policy_type}): {p.description} [can add now {yes_no_unknown(p.can_use_now)}; {p.reason}]",
            when=bool(policies),
        )

    slot_types = ("SLOT_MILITARY", "SLOT_ECONOMIC", "SLOT_DIPLOMATIC", "SLOT_WILDCARD")
    return render_lines(
        f"Government: {gov.government_name} ({gov.government_type})", cost_line,
        f"Changed plan allowed by general checks: {yes_no_unknown(gov.can_change_now)}; {gov.change_reason}. Complete slot plan still requires native validation.",
        fragment(f"Candidate coverage: {gov.coverage}; excludes obsolete/no-add-slot cards by default. Inspect one with policy show --policy POLICY_ID.", bool(gov.coverage)),
        section(f"\n{len(gov.slots)} policy slots:", gov.slots, slot_row, when=bool(gov.slots)),
        fragment("\nPolicy candidates (current change restrictions apply):", bool(gov.available_policies)),
        section(None, slot_types, policy_group),
        "\nUse set_policies with slot assignments, e.g. '0=POLICY_AGOGE,1=POLICY_URBAN_PLANNING'",
        "Wildcard slots can accept any policy type.",
    )


def narrate_governors(gov: lq.GovernorStatus) -> str:
    def appointed_row(governor):
        if governor.assigned_city_id >= 0:
            established = " (established)" if governor.is_established else f" ({governor.turns_to_establish} turns to establish)"
            row = f"  {governor.name} ({governor.governor_type}) — {governor.assigned_city_name}{established}"
        else:
            row = f"  {governor.name} ({governor.governor_type}) — Unassigned"
        return [
            row,
            fragment("    Unacquired promotions with native eligibility:", bool(governor.available_promotions)),
            section(None, governor.available_promotions or [], lambda p: f"      {p.name} ({p.promotion_type}): {p.description}; native can earn {yes_no_unknown(p.can_earn)}"),
        ]

    def candidate_row(governor):
        return [
            f"  {governor.name} — {governor.title} ({governor.governor_type}); native can appoint {yes_no_unknown(governor.can_appoint)}",
            fragment(f"    {governor.description}", bool(governor.description)),
            fragment(f"    Base: {governor.base_ability} — {governor.base_ability_desc}", bool(governor.base_ability)),
            section(None, sorted(governor.promotions or [], key=lambda p: (p.level, p.column)), lambda p: f"    L{p.level}: {p.name} ({p.promotion_type}) — {p.description}"),
        ]

    return render_lines(
        f"Governor Points: {gov.points_available} available, {gov.points_spent} spent",
        f"Native-ineligible choices omitted: {gov.omitted_promotions} promotions, {gov.omitted_appointments} appointments. Full current tree: governor list --include-ineligible.",
        fragment("** Can appoint a new governor! **", gov.can_appoint),
        section(f"\nAppointed ({len(gov.appointed)}):", gov.appointed, appointed_row, when=bool(gov.appointed)),
        section(f"\nUnappointed candidates ({len(gov.available_to_appoint)}):", gov.available_to_appoint, candidate_row, when=bool(gov.available_to_appoint)),
        "\nUse appoint_governor/assign_governor/promote_governor(governor_type, promotion_type).",
    )


def narrate_unit_promotions(status: lq.UnitPromotionStatus) -> str:
    flag = yes_no_unknown

    if status.status == "unknown":
        return f"Promotion observation unknown (requested unit id:{status.unit_id}): {status.error or 'native facts unavailable'}."
    identity = status.identity or {}
    lines = [f"Native promotions for {status.unit_type} (id:{status.unit_id}, owner:{identity.get('player_id', 'unknown')}, turn:{identity.get('turn', 'unknown')}):",
             f"  UI check: {flag(status.can_offer_promotions)}; execute command now: {flag(status.can_promote_now)}; core busy: {flag(status.core_busy)}."]
    for label, values in (("UI candidate indices", status.ui_candidates), ("Current candidate indices", status.current_candidates)):
        lines.append(f"  {label}: {'unknown' if values is None else ','.join(str(i) for i in values) if values else 'none (known empty)' }.")
    lines.append(f"  References: moves:{status.moves if status.moves is not None else 'unknown'}; XP:{status.xp if status.xp is not None else 'unknown'}/{status.xp_needed if status.xp_needed is not None else 'unknown'}; owned promotions:{status.promotion_count if status.promotion_count is not None else 'unknown'}.")
    append_rows(lines, status.promotions or [], lambda p: f"  {p.name or p.promotion_type} ({p.promotion_type}, index:{p.index}): UI candidate:{flag(p.ui_candidate)}, current candidate:{flag(p.current_candidate)}, owned:{flag(p.has_promotion)}, selectable now:{flag(p.can_select_now)}; {p.description or 'description unknown'}")
    if status.unknown_fields:
        lines.append("  Unknown fields: " + ", ".join(status.unknown_fields) + ".")
    lines.append("InGame native UI/current checks; Runtime pending gates still apply. MP/XP do not establish a refusal reason. Execution rechecks current native qualification.")
    return "\n".join(lines)


def narrate_city_states(status: lq.EnvoyStatus) -> str:
    def city_state_row(city_state):
        suzerain = fragment(f" (Suzerain: {city_state.suzerain_name})", city_state.suzerain_id >= 0)
        can_send = fragment(" [can send]", city_state.can_send_envoy and status.tokens_available > 0)
        capital = city_state.capital_city_id if city_state.capital_city_id is not None else "unknown"
        return fields(
            f"  {city_state.name} ({city_state.city_state_type}) — {city_state.envoys_sent} envoys",
            suzerain, can_send, f" [player {city_state.player_id}] [capital city id:{capital}]",
        )

    city_states = status.city_states or []
    return render_lines(
        f"Envoy tokens available: {status.tokens_available}",
        fragment("No known city-states.", not city_states),
        section(f"\n{len(city_states)} known city-states:", city_states, city_state_row, when=bool(city_states)),
        fragment("\nUse send_envoy(player_id) to send an envoy.", status.tokens_available > 0),
    )


def narrate_pantheon_status(status: lq.PantheonStatus) -> str:
    if status.has_pantheon:
        return render_lines(
            f"Pantheon: {status.current_belief_name} ({status.current_belief})",
            f"Faith: {status.faith_balance:.0f}",
        )
    available = status.available_beliefs or []
    return render_lines(
        f"No pantheon selected. Faith: {status.faith_balance:.0f}",
        section(f"\n{len(available)} available beliefs:", available, belief_row, when=bool(available)),
        fragment("\nUse choose_pantheon(belief_type) to found a pantheon.", bool(available)),
        fragment("No beliefs available (all taken or insufficient faith).", not available),
    )


def narrate_religion_founding_status(status: lq.ReligionFoundingStatus) -> str:
    if status.has_religion:
        return render_lines(
            f"Religion: {status.religion_name} ({status.religion_type})",
            f"Faith: {status.faith_balance:.0f}",
            "You have already founded a religion.",
        )
    religions = status.available_religions or []

    def belief_group(group):
        name, beliefs = group
        heading = f"\n{name.replace('BELIEF_CLASS_', '').title()} beliefs ({len(beliefs)}):"
        return section(heading, beliefs, belief_row)

    return render_lines(
        f"No religion founded. Faith: {status.faith_balance:.0f}",
        f"Pantheon: index {status.pantheon_index}" if status.pantheon_index >= 0 else "No pantheon selected.",
        section(f"\nAvailable religions ({len(religions)}):", religions, lambda religion: f"  {religion[1]} ({religion[0]})", when=bool(religions)),
        section(None, status.beliefs_by_class.items(), belief_group),
        fragment(
            "\nUse found_religion(religion_type, follower_belief, founder_belief) "
            "after your Great Prophet has activated on a Holy Site.",
            bool(religions and status.beliefs_by_class),
        ),
    )


def narrate_dedications(status: lq.DedicationStatus) -> str:
    era_names = ("Ancient", "Classical", "Medieval", "Renaissance", "Industrial", "Modern", "Atomic", "Information")
    era_name = era_names[status.era] if 0 <= status.era < len(era_names) else f"Era {status.era}"
    choosing = status.selections_allowed > 0

    def choice_row(choice):
        description = (
            choice.golden_desc if status.age_type in ("Golden", "Heroic")
            else choice.dark_desc if status.age_type == "Dark" else choice.normal_desc
        )
        return f"  [{choice.index}] {choice.name}: {description}"

    return render_lines(
        f"{status.age_type} Age — {era_name} Era",
        f"Era score: {status.era_score} | Next-era thresholds (Dark: {status.dark_threshold}, Golden: {status.golden_threshold})",
        fragment(f"\nActive dedications: {', '.join(status.active or [])}", bool(status.active)),
        section(f"\n{status.selections_allowed} dedication(s) to choose:", status.choices, choice_row, when=choosing),
        fragment("\nUse choose_dedication(dedication_index=N) to select.", choosing),
        fragment("\nNo dedications available or required.", not choosing and not status.active),
    )


def narrate_district_advisor(
    placements: list[lq.DistrictPlacement], district_type: str
) -> str:
    def placement_row(indexed):
        index, placement = indexed
        adjacency = ", ".join(
            f"{key} unknown" if value is None else f"{value:g} {key}"
            for key, value in placement.adjacency.items()
        ) or "no adjacency"
        total = "unknown" if placement.total_adjacency is None else f"{placement.total_adjacency:g}"
        return f"  #{index} ({placement.x},{placement.y}) Native plot adjacency: {total} ({adjacency}) — {placement.terrain_desc}"

    return list_report(
        placements, f"No valid placement tiles for {district_type}.",
        f"{district_type} placement options ({len(placements)} native available tiles; unranked):",
        placement_row, indexed=True,
    )


def narrate_wonder_advisor(
    placements: list[lq.WonderPlacement], wonder_name: str
) -> str:
    def placement_row(indexed):
        index, placement = indexed
        terrain = placement.terrain.replace("TERRAIN_", "").replace("_", " ").lower()
        feature = fragment(" " + placement.feature.replace("FEATURE_", "").replace("_", " ").lower(), placement.feature != "none")
        tags = fields(fragment("river", placement.has_river), fragment("coastal", placement.is_coastal), sep=", ")
        improvement = placement.improvement.replace("IMPROVEMENT_", "").replace("_", " ").lower()
        resource = placement.resource.replace("RESOURCE_", "").replace("_", " ").lower()
        warnings = fields(
            fragment(f"⚠ REMOVES {improvement}", placement.improvement != "none"),
            fragment(f"⚠ DISPLACES {resource}", placement.resource != "none"), sep=", ",
        )
        return fields(
            "!!" if warnings else "  ", f" #{index} ({placement.x},{placement.y}) {terrain}", feature,
            fragment(f" [{tags}]", bool(tags)), fragment(f" — {warnings}", bool(warnings)),
        )

    return list_report(
        placements, f"No valid placement tiles for {wonder_name} in this city.",
        f"{wonder_name} placement options ({len(placements)} native available tiles; unranked):",
        placement_row, indexed=True,
    )


def narrate_purchasable_tiles(tiles: list[lq.PurchasableTile]) -> str:
    def tile_row(tile):
        marker = {"strategic": "*", "luxury": "+", "bonus": ""}.get(tile.resource_class or "", "")
        resource = fragment(f" [{tile.resource}{marker}]", bool(tile.resource))
        short = match(
            (tile.cost is not None and tile.balance is not None and tile.balance < tile.cost,
             lambda: '; short ' + str(tile.cost-tile.balance).removesuffix('.0')),
        )
        return fields(
            f"  ({tile.x},{tile.y}): gold {number(tile.cost)}; balance {number(tile.balance)}; "
            f"can buy {yes_no_unknown(tile.can_purchase)}; {tile.reason}", short,
            f" — {tile.terrain}", resource,
        )

    return list_report(tiles, "No purchasable tiles.", f"{len(tiles)} native tile purchase candidates (unranked):", tile_row)


def narrate_great_people(gp: list[lq.GreatPersonInfo], *, report=None) -> str:
    lines=[]
    if report is not None:
        complete='yes' if report.scan_complete else 'unknown'
        lines.append(f"Current Great People timeline: native total {number(report.native_total)}; matched {number(report.matched)}; shown {len(gp)}; scan complete {complete}.")
        filters=[]
        if report.individual_id is not None:filters.append(f'individual_id={report.individual_id}')
        if report.class_type is not None:filters.append(f'class_type={report.class_type}')
        if filters:lines.append('Filter: '+', '.join(filters)+' (AND; current timeline only).')
        if report.exhausted_classes:
            lines.append(f'Exhausted native classes ({report.exhausted_count}): '+', '.join(report.exhausted_classes)+'. No current individual in these classes.')
        if report.errors:lines.append('Incomplete observation: '+', '.join(report.errors))
    if not gp:
        if report is None:
            return "No Great People in timeline."
        lines.append('No current timeline candidate matches this filter.' if report.scan_complete and (report.individual_id is not None or report.class_type is not None) else
            ('No current timeline candidates; all observed classes are exhausted.' if report.scan_complete and report.exhausted_count else
             ('Current timeline is empty.' if report.scan_complete else 'Candidate absence is unknown; no complete timeline result established.')))
        return '\n'.join(lines)
    lines.append(f"{len(gp)} Great People:")
    shared={}
    if len(gp)>1:
        for label,attribute in (('gold','gold_balance'),('faith','faith_balance')):
            values=[getattr(person,attribute) for person in gp]
            if all(value is not None and value==values[0] for value in values):
                shared[label]=values[0]
    if shared:
        lines.append('Shared balances in this response: '+'; '.join(f'{label} {number(value)}' for label,value in shared.items())+'.')
    for g in gp:
        progress = f"{number(g.player_points)}/{number(g.cost)}"
        recruit_tag = " [CAN RECRUIT]" if g.can_recruit else ""
        entry = f"  {g.class_name}: {g.individual_name} ({g.era_name}) — {g.claimant} — your points: {progress}{recruit_tag}"
        if g.ability:
            entry += f"\n    Ability: {g.ability}"
        def quote(label, cost, balance, eligible):
            state = yes_no_unknown(eligible)
            reason = ''
            if cost is not None and balance is not None and balance < cost:
                reason = '; INSUFFICIENT_RESOURCE, short ' + str(cost-balance).removesuffix('.0')
            elif eligible is False:
                reason = '; NATIVE_INELIGIBLE (native API gives no detailed reason)'
            elif cost is None or eligible is None or balance is None:
                reason = '; OBSERVATION_UNAVAILABLE'
            balance_text='' if label in shared else f'; balance {number(balance)}'
            return f'{label} {number(cost)}{balance_text}; can patronize {state}{reason}'
        entry += '\n    Patronage quote: ' + quote('gold', g.gold_cost, g.gold_balance, g.can_patronize_gold)
        entry += ' / ' + quote('faith', g.faith_cost, g.faith_balance, g.can_patronize_faith)
        if g.can_recruit is None:
            entry += '\n    Recruitment eligibility: unknown'
        class_text=f'; class_type: {g.class_type}' if g.class_type is not None else ''
        entry += f"\n    (individual_id: {g.individual_id}{class_text})"
        lines.append(entry)
    return "\n".join(lines)


def narrate_gp_advisor(result: lq.GPAdvisorResult) -> str:
    district = result.target_district.replace("DISTRICT_", "").replace("_", " ").title()
    gp_class = result.gp_class.replace("GREAT_PERSON_CLASS_", "").replace("_", " ").title()

    def city_row(indexed):
        index, city = indexed
        artistic = result.gp_class in {"GREAT_PERSON_CLASS_WRITER", "GREAT_PERSON_CLASS_ARTIST", "GREAT_PERSON_CLASS_MUSICIAN"}
        slots = match(
            (city.slots_free >= 0, lambda: f", {city.slots_free}/{city.slots_total} great work slots free"),
            (artistic, ", great work slots unknown"), default="",
        )
        return (
            f"  {index}. {city.city_name} ({city.district_x},{city.district_y}) — "
            f"native highlight {yes_no_unknown(city.can_activate)}; distance {city.distance}"
            f", current city yield {number(city.city_yield)}{slots}"
        )

    charges = fragment(f" [{result.charges} charge(s)]", result.charges > 0) or ""
    return render_lines(
        f"Activation city observations for {result.gp_name} ({gp_class} -> {district}):{charges}",
        'Unranked native highlights; current unit readiness and activation effects require separate checks.',
        fragment('City scan: unknown or incomplete.', result.cities_known is not True),
        fragment('  No matching city confirmed in this observation.', not result.cities),
        section(None, enumerate(result.cities or [], 1), city_row),
    )


def narrate_religion_status(rs: lq.ReligionStatus) -> str:
    if not rs.cities and not rs.summary:
        return "No religion data available."
    lines: list[str] = []
    if rs.summary:
        lines.append("Religious Victory Tracker:")
        for s in rs.summary:
            warning = ""
            if s.civs_with_majority >= s.total_majors:
                warning = " !! VICTORY ACHIEVED"
            elif s.civs_with_majority >= s.total_majors - 1:
                warning = " !! IMMINENT"
            lines.append(
                f"  {s.religion_name}: majority in {s.civs_with_majority}/{s.total_majors} civilizations{warning}"
            )
    if rs.cities:
        by_civ: dict[str, list[lq.CityReligionInfo]] = {}
        for c in rs.cities:
            by_civ.setdefault(c.civ_name, []).append(c)
        lines.append("")
        for civ_name, cities in by_civ.items():
            lines.append(f"{civ_name}:")
            for c in cities:
                follower_str = ""
                if c.followers:
                    parts = [f"{name}:{count}" for name, count in c.followers.items()]
                    follower_str = f" ({', '.join(parts)})"
                lines.append(
                    f"  {c.city_name} (pop {c.population}) — {c.majority_religion}{follower_str}"
                )
    return "\n".join(lines)


def narrate_trade_routes(status: lq.TradeRouteStatus) -> str:
    on_route = [trader for trader in status.traders if trader.on_route]
    idle = [trader for trader in status.traders if not trader.on_route]

    def route_row(trader):
        label = match(
            (trader.is_domestic, "Domestic"), (trader.is_city_state, "City-State"),
            default=trader.route_owner or "?",
        )
        return f"  Trader (id:{trader.unit_id}) {trader.route_origin or '?'} -> {trader.route_dest or '?'} ({label}){trade_suffix(trader)}"

    free_slots = status.capacity - status.active_count
    return render_lines(
        f"Trade Routes: {status.active_count}/{status.capacity} active",
        section(f"\nOn route ({len(on_route)}):", on_route, route_row, when=bool(on_route)),
        section(f"\nIdle ({len(idle)}):", idle, lambda t: f"  Trader (id:{t.unit_id}) at ({t.x},{t.y}) — needs trade_route or teleport", when=bool(idle)),
        fragment("\nNo trader units.", not status.traders),
        fragment(f"\n{free_slots} free route slot(s) — build/buy a Trader to fill.", free_slots > 0),
        fragment(
            f"\nWARNING: {status.ghost_count} ghost route record(s) in engine "
            f"(engine reports {status.active_count + status.ghost_count}, only {status.active_count} have living traders).",
            status.ghost_count > 0,
        ),
    )


def narrate_trade_destinations(dests: list[lq.TradeDestination]) -> str:
    if not dests:
        return "No legal trade route destinations for this ready trader (native checks completed)."
    domestic = [d for d in dests if d.is_domestic]
    foreign = [d for d in dests if not d.is_domestic]
    lines = [f"{len(dests)} trade route destinations:"]

    def _fmt_dest(d: lq.TradeDestination, show_owner: bool = False) -> str:
        owner = f" ({d.owner_name})" if show_owner and d.owner_name else ""
        return f"  {d.city_name}{owner} at ({d.x},{d.y}){trade_suffix(d, include_trading_post=True)}"

    if domestic:
        append_section(lines, "\nDomestic (food + production to origin):", domestic, _fmt_dest)
    if foreign:
        append_section(lines, "\nInternational (gold to origin):", foreign, lambda d: _fmt_dest(d, show_owner=True))
    quest_cs = [d.city_name for d in dests if d.has_quest]
    if quest_cs:
        lines.append(
            f"\nCity-state quests (send trade route for envoy): {', '.join(quest_cs)}"
        )
    lines.append("\nUse unit_action with action='trade_route', target_x=X, target_y=Y")
    return "\n".join(lines)


def narrate_world_congress(status: lq.WorldCongressStatus) -> str:
    vote_review = []
    for vote in status.vote_review:
        observed = "UNKNOWN" if vote.observed is None else f"option={vote.observed[0]}, votes={vote.observed[1]}"
        target = ("; individual resolution target unverified"
                  if vote.kind == "resolution" and not any(fact.kind == "target" and fact.stage == vote.stage
                      and fact.key == vote.key and fact.status != "UNKNOWN" for fact in status.review_facts) else "")
        vote_review.append(
            f"Native vote review {vote.stage} {vote.kind} {vote.key}: {vote.status}; "
            f"planned option={vote.expected[0]}, votes={vote.expected[1]}; observed {observed}{target}"
        )
    for fact in status.review_facts:
        fields = ", ".join(f"{key}={value if value is not None else 'UNKNOWN'}" for key, value in fact.data.items())
        subject = {"target": "individual target", "debit": "favor balance debit",
                   "rule": "final active rule", "effect": "active native modifier", "numeric": "measured numeric change"}[fact.kind]
        vote_review.append(f"Native Congress {subject} {fact.stage} {fact.key}: {fact.status}"
                           + (f" ({fields})" if fields else ""))
    if status.local_request in ("CONTINUE_REQUESTED", "FINISHED"):
        lines = [f"World Congress: local request {status.local_request} | native stage: {status.native_stage}"]
        lines.append("Local request recorded, not a receipt of vote acceptance. Do not repeat votes, submission or continuation.")
        lines.append("Use end_turn only to confirm the original ordinary turn request; this recorded window needs no new voting plan.")
        if status.vote_allocation:
            lines.append(f"Local plan allocation (not acceptance): {status.vote_allocation}")
        lines.append(f"Favor: {status.favor}")
        return "\n".join(lines + vote_review)
    lines = vote_review.copy()
    imminent = not status.is_in_session and status.turns_until_next <= 0

    if status.is_in_session or imminent:
        if status.is_in_session:
            lines.append(f"World Congress: IN SESSION | native stage: {status.native_stage} | local request: {status.local_request}")
            if status.local_request in ("VOTES_REQUESTED", "SUBMIT_REQUESTED", "CONTINUE_REQUESTED"):
                lines.append("Local operations requested, not a receipt of acceptance or meeting completion. Do not repeat votes.")
            elif status.native_stage in ("STAGE1", "STAGE2") and status.local_request == "NONE":
                lines.append("No local tool request recorded; this is not proof votes are absent. Use queue_wc_votes only for new explicit choices; [] requires a verified no-choice stage.")
            eligibility = {
                "EMPTY": "EMPTY (no eligible proposals)",
                "CHOICES": "CHOICES (eligible proposals require explicit votes)",
            }.get(status.proposal_status, "UNKNOWN (eligibility not verified)")
            lines.append(f"Native proposal eligibility: {eligibility}; no default proposal votes are supplied.")
        else:
            lines.append(
                "World Congress: FIRES THIS TURN — use queue_wc_votes() before end_turn()!"
            )
        costs_str = ", ".join(f"{i+1}={cost}" for i, cost in enumerate(status.favor_costs))
        if status.vote_cost_status != "KNOWN": costs_str = "UNKNOWN"
        lines.append(f"Favor: {status.favor} | Resolution vote costs (cumulative): {costs_str}")
        if status.proposal_error:
            lines.append(f"Proposal details UNKNOWN: {status.proposal_error}")
        if status.vote_allocation:
            lines.append(f"Local plan allocation (not acceptance): {status.vote_allocation}")
    else:
        if status.turns_until_next >= 0:
            lines.append(
                f"World Congress: Next session in {status.turns_until_next} turns"
            )
        else:
            lines.append("World Congress: Not yet convened")
        lines.append(f"Favor: {status.favor}")

    if status.resolutions:
        lines.append("")
        for i, r in enumerate(status.resolutions, 1):
            if status.is_in_session:
                lines.append(f"Resolution #{i}: {r.name} (hash: {r.resolution_hash})")
                lines.append(f"  Target type: {r.target_kind}")
                if r.effect_a:
                    lines.append(f"  Option A: {r.effect_a}")
                if r.effect_b:
                    lines.append(f"  Option B: {r.effect_b}")
                if r.possible_targets:
                    tgt_strs = []
                    for t in r.possible_targets:
                        if ":" in t:
                            tid, tname = t.split(":", 1)
                            tgt_strs.append(f"[target={tid}] {tname}")
                        else:
                            tgt_strs.append(t)
                    lines.append(f"  Targets: {', '.join(tgt_strs)}")
                lines.append(
                    f'  -> queue_wc_votes(votes=\'[{{"hash": {r.resolution_hash}, "option": 1or2, "target": 0, "votes": 1}}]\')'
                )
            else:
                outcome = r.chosen_label if r.chosen_label in ("A", "B") else "UNKNOWN"
                effect = (
                    r.effect_a if outcome == "A" else r.effect_b if outcome == "B" else ""
                )
                chosen = f" ({r.chosen_thing})" if r.chosen_thing else ""
                lines.append(f"  {r.name} — Outcome {outcome}{chosen}: {effect}")

        if imminent:
            lines.append("")
            lines.append(
                "NOTE: Above are ACTIVE EFFECTS from last session. Upcoming resolutions will be different."
            )
            lines.append(
                "The handler resolves targets at runtime during the WC session."
            )
            lines.append("")
            lines.append(
                'To vote: queue_wc_votes(votes=\'[{"hash": <hash>, "option": 1or2, "target": <player_id>, "votes": N}, ...]\')'
            )
            lines.append(
                "Common hashes: Diplomatic Victory = 334823573. Use get_diplomacy for player IDs."
            )
            lines.append("Then call end_turn() — handler fires during WC processing.")

    if status.proposals:
        lines.append("\nProposals:")
        for p in status.proposals:
            lines.append(f"  {p.name} [{p.category_name} ({p.category}), {p.type_name}, type={p.proposal_type}, emergency={p.emergency_type}]")
            lines.append(f"  proposal_key: {p.proposal_key}; sender={p.sender_id if p.sender_id is not None else 'NONE'} ({p.sender_name}); target={p.target_id} ({p.target_name})")
            lines.append(f"  {p.description}")
            directions = ", ".join(label for allowed, label in ((p.can_upvote, '1=up'), (p.can_downvote, '2=down')) if allowed)
            lines.append(f"  Eligible: {p.eligible}; Disabled: {p.disabled}; options: {directions or 'none'}; restriction: {p.voting_restriction or p.proposal_blocker_type or 'none'} {p.restriction_reason}")
            lines.append("  Cumulative favor: " + ", ".join(f"{i+1}={cost}" for i, cost in enumerate(p.favor_costs)) + f"; max votes: {p.max_votes}")
            if p.eligible:
                option = 1 if p.can_upvote else 2
                lines.append(f'  Explicit choice format (choose option/votes): {{"proposal_key": "{p.proposal_key}", "option": {option}, "votes": 1}}')
        lines.append("Provide every eligible resolution/proposal once in one votes array. Reserve every first-vote cost, then allocate extra votes in input order within one favor budget; send resolutions before proposals.")

    return "\n".join(lines)


def _victory_number(value: float | int | None) -> str:
    return "unknown" if value is None else f"{value:g}"


def narrate_victory_warnings(vp: lq.VictoryProgress) -> str:
    if not vp.complete or not vp.enabled_known:
        return "Victory warnings unavailable: victory facts or enabled types unknown; use get_victory_progress."
    warnings: list[str] = []
    unknown: set[str] = set() if vp.contacts_known else {"contact status"}
    for player in vp.players:
        if player.player_id == vp.local_player_id:
            continue
        if "VICTORY_TECHNOLOGY" in vp.enabled_victories:
            values = (player.spaceports, player.science_vp, player.completed_space_projects)
            if any(value is None for value in (*values, player.science_vp_needed)):
                unknown.add("science")
            if player.spaceports_verified > 0 or any(value is not None and value > 0 for value in values):
                near = (player.science_vp is not None and player.science_vp_needed is not None
                        and player.science_vp_needed > 0 and player.science_vp / player.science_vp_needed >= .75)
                warnings.append(
                    f"{player.name}: space race observed | {_victory_number(player.spaceports)} completed spaceport(s) | "
                    f"{_victory_number(player.science_vp)}/{_victory_number(player.science_vp_needed)} VP"
                    + (" | near requirement (>=75%)" if near else "")
                    + f" | completed milestones {_victory_number(player.completed_space_projects)}"
                    + (f" | at least {_victory_number(player.spaceports_verified)} verified completed spaceport(s)"
                       if player.spaceports is None and player.spaceports_verified > 0 else "")
                )
        if "VICTORY_CULTURE" in vp.enabled_victories:
            visiting, required = player.culture_visiting, player.culture_required
            if visiting is None or required is None or required <= 0:
                unknown.add("culture")
            elif visiting / required >= .75:
                warnings.append(f"{player.name}: visiting tourists {_victory_number(visiting)}/{_victory_number(required)} (>=75%)")
        if "VICTORY_DIPLOMATIC" in vp.enabled_victories:
            points, required = player.diplomatic_vp, vp.diplomatic_vp_needed
            if points is None or required is None or required <= 0:
                unknown.add("diplomatic")
            elif points / required >= .5:
                warnings.append(f"{player.name}: diplomatic {_victory_number(points)}/{_victory_number(required)} VP (>=50%)")
        if "VICTORY_RELIGIOUS" in vp.enabled_victories:
            count, required = player.religion_civilizations, player.religion_civilizations_required
            if count is None or required is None or required <= 0:
                unknown.add("religious")
            elif count > 0 and count >= required - 1:
                warnings.append(f"{player.name}: founded religion is majority in {_victory_number(count)}/{_victory_number(required)} civilizations")
    if not warnings and not unknown:
        return ""
    lines = ["Victory risk (heuristic; not a terminal result):", *("  " + item for item in warnings)]
    if unknown:
        lines.append("  Unknown observations: " + ", ".join(sorted(unknown)) + ".")
    lines.append("Inspect get_victory_progress and reassess the victory route; no exact remaining-turn estimate.")
    return "\n".join(lines)


def narrate_victory_progress(vp: lq.VictoryProgress, *, compact: bool = False) -> str:
    if not vp.players:
        return "No victory data available."
    names = {
        "VICTORY_TECHNOLOGY": "Science",
        "VICTORY_CONQUEST": "Domination",
        "VICTORY_CULTURE": "Culture",
        "VICTORY_RELIGIOUS": "Religious",
        "VICTORY_DIPLOMATIC": "Diplomatic",
        "VICTORY_SCORE": "Score",
    }
    enabled = vp.enabled_victories
    lines = ["=== VICTORY PROGRESS ==="]
    if vp.enabled_known and not enabled:
        lines.append("Enabled: none.")
    elif enabled:
        lines.append("Enabled: " + ", ".join(names.get(key, key) for key in sorted(enabled)))
        if not vp.enabled_known:
            lines.append("Enabled victory set: incomplete/unknown.")
    else:
        lines.append("Enabled victory types: not reported.")

    if (not vp.enabled_known and not enabled) or "VICTORY_TECHNOLOGY" in enabled:
        lines.append("\nSCIENCE")
        if compact:
            lines.append("JSON rows: [player,VP/needed,techs,spaceports,native progress/turn,space progress]; empty rate/progress=not reported.")
        for player in sorted(vp.players, key=lambda p: p.science_vp if p.science_vp is not None else -1, reverse=True):
            if compact:
                lines.append(_compact_row(
                    player.name, f"{_victory_number(player.science_vp)}/{_victory_number(player.science_vp_needed)}",
                    player.techs_researched, _victory_number(player.spaceports),
                    _victory_number(player.science_rate) if player.science_rate is not None else "",
                    player.space_progress,
                ))
            else:
                lines.append(
                    f"  {player.name}: {_victory_number(player.science_vp)}/{_victory_number(player.science_vp_needed)} VP | "
                    f"{player.techs_researched} techs | {_victory_number(player.spaceports)} spaceports"
                    + (f" | native progress/turn {_victory_number(player.science_rate)}" if player.science_rate is not None else "")
                    + (f" | space progress {player.space_progress}" if player.space_progress else "")
                )
        for project in vp.space_projects:
            detail = f"  {project.name}: {project.status}"
            if project.status == "building":
                detail += f" | {_victory_number(project.progress_pct)}% | {_victory_number(project.turns_remaining)} turns | {project.city_name}"
            if project.tech_prereq:
                detail += f" | prerequisite {project.tech_prereq} (researched={project.has_tech})"
            if project.cost:
                detail += f" | cost {_victory_number(project.cost)}"
            lines.append(detail)

    if (not vp.enabled_known and not enabled) or "VICTORY_CONQUEST" in enabled:
        lines.append("\nDOMINATION (original capitals)")
        if compact:
            lines.append("JSON rows: [player,original capital status].")
        for player in vp.players:
            held = vp.capitals_held.get(player.name)
            status = "unknown" if held is None else "held" if held else "lost"
            lines.append(_compact_row(player.name, status) if compact else f"  {player.name}: original capital {status}")

    if (not vp.enabled_known and not enabled) or "VICTORY_CULTURE" in enabled:
        lines.append("\nCULTURE")
        if compact:
            lines.append("JSON rows: [player,tourism,domestic tourists,visiting tourists/required].")
        for player in vp.players:
            if compact:
                lines.append(_compact_row(
                    player.name, player.tourism, _victory_number(player.staycationers),
                    f"{_victory_number(player.culture_visiting)}/{_victory_number(player.culture_required)}",
                ))
            else:
                lines.append(
                    f"  {player.name}: tourism {player.tourism} | domestic tourists {_victory_number(player.staycationers)}"
                    + f" | visiting tourists {_victory_number(player.culture_visiting)}/{_victory_number(player.culture_required)}"
                )
        if compact and vp.our_tourists_from:
            lines.append("JSON rows: [player,our tourists from player,their domestic tourists].")
        for name, tourists in vp.our_tourists_from.items():
            domestic = vp.their_staycationers.get(name)
            lines.append(_compact_row(name, _victory_number(tourists), _victory_number(domestic)) if compact else
                         f"  Our tourists from {name}: {_victory_number(tourists)} | their domestic tourists: {_victory_number(domestic)}")
        if vp.culture_turns_until_victory or vp.culture_dominance:
            lines.append("Native culture observations: met alive civilizations only; same known teams omitted from dominance. Unknown team/API remains unknown; forecasts are not victory confirmation.")
            if compact:
                lines.append("JSON rows: [player,native turns until victory,forecast status]. Nonpositive raw values mean no positive forecast reported.")
            for player in vp.players:
                if player.player_id not in vp.culture_turns_until_victory:
                    continue
                turns = vp.culture_turns_until_victory[player.player_id]
                forecast_status = "unknown" if turns is None else "native estimate" if turns > 0 else "no positive forecast reported"
                lines.append(_compact_row(player.name, turns, forecast_status) if compact else
                             f"  {player.name}: native turns until victory {_victory_number(turns)} ({forecast_status})")
            if compact and vp.culture_dominance:
                lines.append("JSON rows: [source,target,native cultural dominance]; null=unknown.")
            names = {player.player_id: player.name for player in vp.players}
            for source, targets in vp.culture_dominance.items():
                if source not in names:
                    continue
                for target, dominant in targets.items():
                    if target not in names:
                        continue
                    status = "unknown" if dominant is None else str(dominant).lower()
                    lines.append(_compact_row(names[source], names[target], dominant) if compact else
                                 f"  {names[source]} -> {names[target]}: native cultural dominance {status}")

    if (not vp.enabled_known and not enabled) or "VICTORY_RELIGIOUS" in enabled:
        lines.append(f"\nRELIGION (founded {_victory_number(vp.religions_founded)}/{vp.religions_max})")
        if compact:
            lines.append("JSON rows: [player,majority,native religion cities,founded religion,religion name]; cities=engine statistic; not owned-city count; empty name=not reported.")
        for player in vp.players:
            majority = vp.religion_majority.get(player.name, "unknown")
            founded = vp.religion_founded_names.get(player.name)
            detail = (
                f"  {player.name}: majority={majority} | "
                f"native religion cities {player.religion_cities} (engine statistic; not owned-city count) | founded religion={player.has_religion if player.has_religion is not None else 'unknown'}"
            )
            if founded:
                detail += f" ({founded})"
            lines.append(_compact_row(player.name, majority, player.religion_cities,
                                     player.has_religion if player.has_religion is not None else "unknown",
                                     founded or "") if compact else detail)

    if (not vp.enabled_known and not enabled) or "VICTORY_DIPLOMATIC" in enabled:
        lines.append("\nDIPLOMATIC")
        if compact:
            lines.append("JSON rows: [player,VP/needed].")
        for player in sorted(vp.players, key=lambda p: p.diplomatic_vp if p.diplomatic_vp is not None else -1, reverse=True):
            score = f"{_victory_number(player.diplomatic_vp)}/{_victory_number(vp.diplomatic_vp_needed)}"
            lines.append(_compact_row(player.name, score) if compact else f"  {player.name}: {score} VP")

    lines.append("\nSCORE AND CIVILIZATION DATA")
    if compact:
        lines.append("JSON rows: [player,score,cities,science yield,culture yield,gold yield,military,civics].")
    for player in sorted(vp.players, key=lambda p: p.score, reverse=True):
        if compact:
            lines.append(_compact_row(player.name, player.score, player.num_cities,
                                     f"{player.science_yield:g}", f"{player.culture_yield:g}",
                                     f"{player.gold_yield:+g}", player.military_strength, player.civics_completed))
        else:
            lines.append(
                f"  {player.name}: score {player.score} | {player.num_cities} cities | "
                f"science {player.science_yield:g} | culture {player.culture_yield:g} | "
                f"gold {player.gold_yield:+g} | military {player.military_strength} | "
                f"civics {player.civics_completed}"
            )
    if vp.demographics:
        lines.append("\nDEMOGRAPHICS")
        if compact:
            lines.append("JSON rows: [metric,rank,ours,best,average,worst].")
        for name, metric in vp.demographics.items():
            lines.append(_compact_row(name, metric.rank, f"{metric.value:g}", f"{metric.best:g}",
                                     f"{metric.average:g}", f"{metric.worst:g}") if compact else
                         f"  {name}: rank {metric.rank} | ours {metric.value:g} | best {metric.best:g} | average {metric.average:g} | worst {metric.worst:g}")
    warnings = narrate_victory_warnings(vp)
    if warnings:
        lines.append("\n" + warnings)
    return "\n".join(lines)


def narrate_notification_message(notification: lq.GameNotification) -> str:
    message = notification.message.strip()
    summary = notification.summary.strip()
    if not summary or summary in message:
        return message
    if not message or message in summary:
        return summary
    return f"{message} — {summary}"


def narrate_notifications(notifs: list[lq.GameNotification]) -> str:
    if not notifs:
        return "No active notifications."

    action_required = [n for n in notifs if n.is_action_required]
    info_notifs = [n for n in notifs if not n.is_action_required]

    lines = []

    def notification_row(notification, marker, hint_label):
        hint = f"  -> {hint_label}{notification.resolution_hint}" if notification.resolution_hint else ""
        location = f" at ({notification.x},{notification.y})" if notification.x >= 0 else ""
        return f"  {marker} {narrate_notification_message(notification)}{location}{hint}"

    if action_required:
        append_section(lines, f"== Action Required ({len(action_required)}) ==", action_required, lambda n: notification_row(n, "*", "Use: "))

    if info_notifs:
        if lines:
            lines.append("")
        append_section(lines, f"== Notifications ({len(info_notifs)}) ==", info_notifs, lambda n: notification_row(n, "-", ""))

    return "\n".join(lines)


def narrate_move_discoveries(
    newly_revealed: list[tuple[int, int, dict]],
    total_new: int,
) -> str:
    if total_new == 0:
        return ""

    notable: list[str] = []
    for x, y, m in newly_revealed:
        parts: list[str] = []
        terrain = m.get("terrain", "").replace("TERRAIN_", "").replace("_", " ").title()
        if m.get("hills"):
            terrain += " Hills"
        parts.append(terrain)
        if m.get("feature"):
            feat = m["feature"].replace("FEATURE_", "").replace("_", " ").title()
            parts.append(feat)
        is_notable = False
        if m.get("resource"):
            res = m["resource"].replace("RESOURCE_", "").replace("_", " ").title()
            cls = m.get("resource_class", "")
            marker = "*" if cls == "strategic" else "+" if cls == "luxury" else ""
            parts.append(f"[{res}{marker}]")
            is_notable = True
        if m.get("units"):
            append_rows(parts, m["units"], lambda unit: f"**[{unit}]**")
            is_notable = True
        if m.get("camp"):
            parts.append("**[Barbarian Camp!]**")
            is_notable = True
        if m.get("city"):
            parts.append(f"**[City: {m['city']}]**")
            is_notable = True
        if is_notable:
            notable.append(f"  ({x},{y}): {' '.join(parts)}")

    n_notable = len(notable)
    n_mundane = total_new - n_notable
    lines: list[str] = []
    if n_notable:
        lines.append(f"Revealed {total_new} new tiles ({n_notable} notable):")
        lines.extend(notable)
        if n_mundane > 0:
            lines.append(f"  + {n_mundane} mundane tiles")
    else:
        lines.append(f"Revealed {total_new} new tiles (no notable features)")
    return "\n".join(lines)
