from __future__ import annotations

import argparse
from dataclasses import dataclass
import shlex
import re

from civ_mcp.devtools.evidence import CommandError
from civ_mcp.operations import operation, validate_arguments, UNIT_ACTIONS, CITY_ACTIONS


GROUPS = {
    "unit": "List units or explicitly issue one unit command.",
    "city": "Inspect owned cities, per-city religion, workforce and production.",
    "research": "Inspect technologies/civics or choose research.",
    "turn": "Inspect or explicitly submit/confirm one end-turn request.",
    "save": "List, create or load saves through existing lifecycle tools.",
    "knowledge": "Search static rules and inspect one entry at a chosen depth.",
    "map": "Inspect known terrain and GameCore plot yields; city-worked yields use city workforce.",
    "victory": "Read current victory progress and known rival progress.",
    "policy": "Inspect government slots or explicitly assign policy cards.",
    "city-state": "Inspect known city-states or explicitly send one envoy.",
    "governor": "Inspect, appoint, assign or promote governors.",
    "congress": "Read World Congress phase, resolutions and voting options.",
    "notifications": "Read current notifications without dismissing them.",
    "government": "Inspect government/policy slots or explicitly change government.",
    "religion": "Inspect religion/pantheon beliefs or explicitly choose a pantheon.",
    "great-person": "Inspect candidates, recruit with points or patronize with gold/faith.",
    "empire": "Inspect empire yields, resource stocks and city status.",
    "era": "Inspect current era score, thresholds and dedication choices.",
    "ranking": "Inspect public score and all enabled victory rankings.",
    "civilization": "List encountered civilizations or inspect cached civilization/leader rules.",
    "technology": "Inspect live research, search cached technology unlocks/effects or select research.",
    "civic": "Inspect live civics, search cached unlocks/effects or select a civic.",
    "climate": "Read public native climate overview and known event history.",
    "history": "Read the local civilization's native historical timeline.",
    "resources": "Read the native global resource panel's public/tradable resources.",
    "session": "Read the owned Runtime identity and pending facts without game I/O.",
    "game": "Inspect the current game or explicitly launch, stop or recover it.",
    "diplomacy": "Inspect and explicitly respond to native diplomatic sessions.",
    "trade": "Inspect routes/deals or explicitly evaluate and respond to a deal.",
    "spy": "Inspect spies and explicitly select a mission or destination.",
    "popup": "Explicitly close an information popup or finished session view.",
    "developer": "Advanced diagnostics; requires civ6 debug --developer.",
    "hotseat": "Native two-human-seat experiment; requires --hotseat-seat and --hotseat-run.",
}


ENTITY_CONFIRMATION = (
    "Ordinary unit/city reads may confirm an existing action. Inspect pending afterwards: "
    "use the exact original action only while it remains pending; after confirmation another action call is a new intent."
)
CITY_FACTS = (
    "Includes each owned city's majority religion ID/name from InGame: -1=none, 0=valid ID, null/unknown=unknown. "
    "An unknown name does not erase a known ID. GameCore freshness is unverified; player majority/global religion-city statistics do not replace per-city facts. "
    "For pressure/followers or visible religious threats use religion show."
)
GOVERNMENT_WINDOW = (
    "can_change_at_all is a general switch; can_change_now and each can_select_now/refusal_reasons describe the current window. "
    "Keep-current ACK confirms continued adoption, separately from choosing a new government. "
    "Paid policy unlock and its gold cost are separate; enough gold does not create a government-change window."
)
RESTORE_CHECKS = (
    "Normal restores use confirmed registered checkpoints from the current run; preserve the original baseline and retained saves. "
    "Save verification results separately before restoring. After confirmed loading read state overview, unit list, city list, "
    "then pending; check transport_unknown too before dependent writes or exit. Do not end another turn just to clear a restored queue."
)
SHORT_HELP = {
    ("city", "list"): f"{CITY_FACTS} {ENTITY_CONFIRMATION} Guide: docs/cli/cities.md.",
    ("empire", "cities"): f"{CITY_FACTS} {ENTITY_CONFIRMATION} Guide: docs/cli/cities.md.",
    ("unit", "list"): f"{ENTITY_CONFIRMATION} Guide: docs/cli/units.md.",
    ("unit", "move"): f"{ENTITY_CONFIRMATION} Guide: docs/cli/units.md; docs/agent-recovery.md.",
    ("map", "area"): (
        "Yields are GameCore_Tuner Plot:GetYield, retaining native decimals and negative values. "
        "InGame city workforce is a different context; causes of integer differences, modifier completeness and native data age are unverified. "
        "Within a yield block F/P zeros are explicit and omitted G/S/C/Fa=0; no yield block=unknown. "
        "Guide: docs/cli/map-knowledge.md."
    ),
    ("government", "list"): f"{GOVERNMENT_WINDOW} Guide: docs/cli/government.md.",
    ("government", "change"): f"{GOVERNMENT_WINDOW} Guide: docs/cli/government.md.",
    ("unit", "combat-preview"): (
        "Native dynamic strength/damage estimate for physical melee/ranged/bombard only; theology and AIR are unsupported. "
        "Runtime preflight may refuse before CanStartOperation: refusal is not proof the engine forbids combat. "
        "Missing data stays unknown; estimates do not guarantee actual damage or survival. No attack or pending confirmation is submitted. "
        "For a read-only comparison check public HP/MP/positions, resources, queues and pending before/after; hidden state/RNG is not proven unchanged. "
        "Guide: docs/cli/units.md."
    ),
    ("save", "reload"): f"Responsive active-game reload returns through the menu; it discards unsaved changes. {RESTORE_CHECKS} Guide: docs/cli/turns-saves.md; docs/agent-recovery.md.",
    ("save", "load"): f"Menu-only load does not leave an active game. Explicit --source-run/--sha256 is the authorized historical-test exception and creates a new run. {RESTORE_CHECKS} Guide: docs/cli/turns-saves.md; docs/agent-recovery.md.",
    ("save", "menu-load"): f"Menu-only confirmed-checkpoint load. {RESTORE_CHECKS} Guide: docs/cli/turns-saves.md; docs/agent-recovery.md.",
    ("save", "load-index"): f"Index must identify a confirmed checkpoint in the latest save listing. {RESTORE_CHECKS} Guide: docs/cli/turns-saves.md; docs/agent-recovery.md.",
    ("game", "restart-run"): "Defaults to a static preview. Use --execute only with explicit current-task authorization to abandon the old run. The new run starts after verified loading; old effects remain unknown. Guide: docs/agent-recovery.md.",
    ("game", "recover"): f"Only explicit authorized fault recovery restarts the game; a slow turn alone is not authorization. {RESTORE_CHECKS} Guide: docs/agent-recovery.md.",
}


@dataclass(frozen=True)
class Intent:
    tool: str
    arguments: dict
    dry_run: bool = False
    execute: bool = False
    changes: bool = False
    since: str | None = None


class HelpRequested(Exception):
    def __init__(self, document):
        self.document = document


_SIMPLE_COMMANDS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "unit": (
        ("list", "get_units", "List current units and native IDs."),
    ),
    "city": (("list", "get_cities", "Read owned city IDs/status and each city's native majority religion; pressure is separate."),),
    "research": (("show", "get_tech_civics", "Read available and current technologies/civics."),),
    "turn": (
        ("status", "get_turn_status", "Read native turn phase and pending diagnostics."),
        ("end", "end_turn", "Submit or confirm exactly one turn request; no blocker auto-resolution."),
    ),
    "save": (("list", "list_saves", "List saves; the filesystem fallback currently scans Single, not Hotseat."),),
    "map": (("strategic", "get_strategic_map", "Read the visible strategic map; hidden information stays unknown."),),
    "victory": (("show", "get_victory_progress", "Read victory progress; hidden rival facts remain unknown."),),
    "city-state": (("list", "get_city_states", "Read known city-states, player IDs, revealed capital city IDs, envoys and suzerains. Use governor assign TYPE CITY_ID --owner PLAYER_ID for Amani."),),
    "congress": (
        ("show", "get_world_congress", "Read native stage and choices; never opens voting or submits votes."),
        ("open", "open_world_congress", "Explicitly enter a verified native voting stage."),
    ),
    "notifications": (("show", "get_notifications", "Read notifications; never dismisses popups or chooses responses."),),
    "government": (("show", "get_policies", "Read current government and policy slots."),),
    "religion": (
        ("show", "get_religion_defense", "Read religion majority, pressure and visible religious threats."),
        ("pantheon", "get_pantheon_beliefs", "Read current pantheon, faith threshold and available bonuses."),
        ("beliefs", "get_religion_beliefs", "Read founded religion and available belief choices."),
        ("spread", "get_religion_spread", "Read religion breakdown across currently visible cities."),
    ),
    "empire": (
        ("resources", "get_empire_resources", "Read known resource stocks, accumulation and consumption."),
        ("cities", "get_cities", "Read owned city status and each city's native majority religion; alias of city list."),
    ),
    "era": (
        ("show", "get_game_overview", "Read current era, age, era score and next-era thresholds."),
        ("dedications", "get_dedications", "Read current selectable dedication bonuses."),
    ),
    "ranking": (("show", "get_victory_progress", "Read public score, science, culture, domination, religion and diplomacy progress."),),
    "civilization": (("list", "get_diplomacy", "Read encountered civilizations, leaders and current relationships."),),
    "technology": (("status", "get_tech_civics", "Read current research, civic progress and available live choices."),),
    "civic": (("status", "get_tech_civics", "Read current research, civic progress and available live choices."),),
    "session": (("status", "get_runtime_status", "Read this owner's in-memory pending and process identity; no game access."),),
    "game": (
        ("snapshot", "get_game_snapshot", "Read a consistent current-player snapshot; refuses any pending."),
        ("launch", "launch_game", "Explicitly launch Civ6; does not choose or load a save."),
        ("menu", "return_to_main_menu", "Return to the native main menu; keeps the process, never loads or saves."),
        ("stop", "kill_game", "Explicitly stop Civ6; pending lifecycle gates still apply."),
    ),
    "diplomacy": (
        ("list", "get_diplomacy", "Read encountered civilizations and native diplomatic actions."),
        ("pending", "get_pending_diplomacy", "Read current statements and verified response choices."),
    ),
    "trade": (
        ("pending", "get_pending_trades", "Read incoming terms and their native fingerprint before evaluating/responding."),
        ("routes", "get_trade_routes", "Read active routes and current route capacity."),
    ),
    "spy": (("list", "get_spies", "Read spies and their current missions."),),
    "popup": (("dismiss", "dismiss_popup", "Close a verified popup, or read the original close receipt when pending."),),
    "hotseat": (
        ("begin", "begin_hotseat_turn", "Explicitly confirm the bound native human seat's PlayerChange."),
        ("end", "end_hotseat_turn", "Submit/confirm native handoff for the bound seat; does not use normal end_turn."),
    ),
}
_SIMPLE_REPORTS: dict[str, tuple[tuple[str, str, str, dict], ...]] = {
    "government": (("list", "governments", "Read unlocked governments, general permission and current per-target window/refusal reasons.", {}),),
    "great-person": (("history", "great-people-history", "Read native past recruitment; currency/payment may be unknown.", {"player": True}),),
    "empire": (
        ("show", "empire", "Read per-turn science/culture/faith/gold, favor and available envoys.", {"pagination": False}),
        ("gossip", "gossip", "Read only native visible gossip about encountered civilizations.", {"since": True, "player": True}),
    ),
    "climate": (
        ("show", "climate", "Read native carbon footprint and climate; no physical ppm inference.", {"pagination": False}),
        ("history", "climate-history", "Read global or revealed-location events, as in the native climate UI.", {"since": True}),
    ),
    "history": (("show", "history", "Read local historic moments, descriptions, turns and era score.", {"since": True}),),
    "resources": (("global", "world-resources", "Read own stocks and known civilizations' native tradable resources.", {"player": True}),),
}


def argument(*names, **kwargs):
    return names, kwargs


def add_arguments(parser, *specs):
    for names, kwargs in specs:
        parser.add_argument(*names, **kwargs)


def entity_argument(name):
    return argument(name, type=int, help="Native ID from this session's current state query")


def domain_parser(group: str):
    from civ_mcp.cli import Parser

    class SessionParser(Parser):
        def print_help(self, file=None):
            raise HelpRequested(self.help_document())

        def error(self, message):
            raise CommandError("INVALID_DEBUG_ARGUMENT", message,
                hint=f"In this debug session run {self.prog} --help, then correct the reported argument.")

    root = SessionParser(prog=group, description=GROUPS[group],
        epilog="Foreground session command; retains the same MCP process. Use help TOPIC COMMAND or TOPIC COMMAND --help; docs/cli.md is the short guide index.")
    commands = root.add_subparsers(required=True)

    def command(name, tool, description, *arguments):
        mutation = not operation(tool).readonly
        basic_notes = ("Query current state first. Preview with --dry-run; actual execution sends once through Runtime. "
                       "Unknown outcomes require inspection of pending, never automatic replay." if mutation else
                       "Returns a JSONL tool_result event; explicit CLI display options may losslessly project its text. The original MCP response remains in evidence.")
        child = commands.add_parser(name, help=description, description=description,
            epilog=" ".join(filter(None, (basic_notes, SHORT_HELP.get((group, name))))))
        child.set_defaults(tool=tool)
        if mutation:
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--dry-run", action="store_true", help="Validate schema and emit a plan; never send the target tool")
            mode.add_argument("--execute", action="store_true", help="Explicitly authorize static preview followed by one call; Runtime still checks pending and game rules, never retries")
        add_arguments(child, *arguments)
        return child

    def coordinates(child):
        add_arguments(child,
            argument("--x", dest="target_x", type=int, default=argparse.SUPPRESS, help="Target X; requires --y"),
            argument("--y", dest="target_y", type=int, default=argparse.SUPPRESS, help="Target Y; requires --x"))

    def entity(child, name):
        add_arguments(child, entity_argument(name))

    def action_arguments(child, tool, action):
        spec = (UNIT_ACTIONS if tool == "unit_action" else CITY_ACTIONS)[action]
        for field in spec.required:
            child.add_argument(field, **({"type": int} if field.startswith("target_") else {}))
        if action == "improve":
            coordinates(child)
        elif spec.optional_coordinates:
            for field in ("target_x", "target_y"):
                child.add_argument(field, type=int, nargs="?", default=argparse.SUPPRESS,
                                   help="Expected visible city coordinate; supply both coordinates")

    def report(name, section, description, *arguments, pagination=True, since=False, player=False):
        child = command(name, "get_public_report", description)
        child.set_defaults(section=section)
        if pagination:
            child.add_argument("--limit", type=int, default=50)
            child.add_argument("--offset", type=int, default=0)
        if since:
            child.add_argument("--since-turn", dest="since_turn", type=int, default=0)
        if player:
            child.add_argument("--player", dest="target_player", type=int, default=-1)
        add_arguments(child, *arguments)
        return child

    def unit_act(name, description, action_name=None):
        child = command(name, "unit_action", description, entity_argument("unit_id"))
        act = action_name or name.replace("-", "_")
        child.set_defaults(action=act)
        action_arguments(child, "unit_action", act)
        return child

    for name, tool, desc in _SIMPLE_COMMANDS.get(group, ()):
        command(name, tool, desc)
    for name, section, desc, kw in _SIMPLE_REPORTS.get(group, ()):
        report(name, section, desc, **kw)

    if group == "unit":
        command("combat-preview", "get_combat_preview", "Read native strength/damage estimates and Runtime current-turn preflight; never attack or confirm pending.",
            entity_argument("unit_id"), argument("target_x", type=int), argument("target_y", type=int),
            argument("--dry-run", action="store_true", help="Validate schema only; do not query native eligibility or simulate combat"))
        for name in ("move", "rebase"):
            unit_act(name, "Move one unit to a queried coordinate." if name == "move"
                     else "Rebase one aircraft to a native eligible city, airfield or carrier.", name)
        action = command("action", "unit_action", "Issue one explicit native unit action; prefer a specific unit subcommand when available.",
            entity_argument("unit_id"), argument("action", help="Native action name; specific unit subcommands cover the common supported actions"))
        coordinates(action)
        action.add_argument("--improvement", default=argparse.SUPPRESS, help="Improvement ID for construction")
        for name, desc in (
            ("attack", "Attack a visible hostile unit or city; city combat confirms defense damage or capture."),
            ("skip", "Skip one unit."),
            ("fortify", "Fortify one unit."),
            ("heal", "Fortify one unit until healed."),
            ("improve", "Build on the unit's tile, or supply --x and --y for adjacent construction such as a mountain tunnel."),
        ):
            unit_act(name, desc, name)
        command("skip-remaining", "skip_remaining_units", "Skip current ready units; preserve standing orders and inspect each native outcome.")
        for name, tool, desc in (
            ("promotions", "get_unit_promotions", "Read this unit's native promotion options."),
            ("promote", "promote_unit", "Choose one promotion returned by unit promotions."),
            ("upgrade", "upgrade_unit", "Upgrade this unit; costs gold/resources and movement."),
            ("path", "get_pathing_estimate", "Estimate a path to a queried coordinate; does not move the unit."),
        ):
            child = command(name, tool, desc, entity_argument("unit_id"))
            if name == "promote":
                child.add_argument("promotion_type", help="Native promotion type from unit promotions")
            elif name == "path":
                child.add_argument("target_x", type=int)
                child.add_argument("target_y", type=int)
        command("tasks", "get_builder_tasks", "Read builder tasks and current improvements.")
        for name in ("cancel-move", "pillage", "excavate", "found-city", "repair", "remove-improvement",
                     "remove-feature", "build-route", "automate", "alert", "sleep", "delete",
                     "activate", "sacrifice-charges", "spread-religion", "launch-inquisition",
                     "condemn-heretic", "remove-heresy", "trade-route", "teleport", "religious-attack"):
            unit_act(name, "Permanently disband this unit; native removal must be confirmed." if name == "delete"
                     else f"Explicitly {name} with one unit through the existing Runtime.")
        command("artifact-choices", "get_artifact_choices", "Read the next native artifact choice; no automatic selection or pending confirmation.")
        command("choose-artifact", "choose_artifact", "Explicitly choose a player for the exact pending artifact; confirms its new owned slot.",
            entity_argument("unit_id"), argument("artifact_index", type=int), argument("player_id", type=int))
        command("formations", "get_unit_formations", "Read escort/military formation state and native eligible target IDs.", entity_argument("unit_id"))
        for name in ("link", "unlink", "corps", "army"):
            child = command(name, "set_unit_formation",
                            "Merge two eligible units into a corps/army; consumes one unit." if name in {"corps", "army"}
                            else "Link or unlink an escort formation; preserves the units.", entity_argument("unit_id"))
            child.set_defaults(action=name)
            if name != "unlink":
                entity(child, "target_unit_id")
    elif group == "city":
        command("workforce", "get_city_workforce", "Read native working/locked citizens, plot capacity and yields for one city; no assignments.",
            entity_argument("city_id"), argument("--view", choices=("brief", "structured", "evidence"), default=argparse.SUPPRESS))
        for name, tool, desc in (
            ("growth", "get_city_growth", "Explain native growth turns, housing/amenities and modifier units; no city ID reads all owned cities."),
            ("yields", "get_city_yields", "Read built-district native yields and current Rationalism conditions; no city ID reads all owned cities."),
        ):
            command(name, tool, desc, argument("city_id", nargs="?", type=int, default=argparse.SUPPRESS),
                        argument("--view", choices=("brief", "structured", "evidence"), default=argparse.SUPPRESS))
        command("production", "get_city_production", "Read production and currency-specific purchase prices, eligibility and reasons.",
            entity_argument("city_id"), argument("--item-type", choices=("UNIT", "BUILDING"), default=argparse.SUPPRESS),
            argument("--item", dest="item_name", default=argparse.SUPPRESS,
                     help="Inspect this exact item, including currently unavailable items; pair with --item-type"),
            argument("--view", choices=("brief", "structured"), default=argparse.SUPPRESS))
        set_prod = command("set-production", "set_city_production", "Choose one production item.", entity_argument("city_id"),
            argument("item_type", choices=("UNIT", "BUILDING", "DISTRICT", "PROJECT")),
            argument("item_name", help="Native item ID from city production"))
        coordinates(set_prod)
        attack = command("attack", "city_action", "Fire once at a visible target; requires eligible city defenses.", entity_argument("city_id"))
        action_arguments(attack, "city_action", "attack")
        attack.set_defaults(action="attack")
        command("decision", "city_action", "Explicitly keep, reject, raze or liberate a city with a current native decision.",
            entity_argument("city_id"), argument("action", choices=tuple(n for n in CITY_ACTIONS if n != "attack")))
        command("district", "get_district_advisor", "Read native district placement candidates and adjacency.",
            entity_argument("city_id"), argument("district_type", help="Native district type, for example DISTRICT_CAMPUS"))
        command("focus", "set_city_focus", "Change citizen yield priority; default clears focus.", entity_argument("city_id"),
            argument("focus", choices=("food", "production", "gold", "science", "culture", "faith", "default")))
        command("buy", "purchase_item", "Purchase an item immediately; spends gold or faith.", entity_argument("city_id"),
            argument("item_type", choices=("UNIT", "BUILDING")), argument("item_name", help="Native item ID from city production"),
            argument("--yield", dest="yield_type", choices=("YIELD_GOLD", "YIELD_FAITH"), default="YIELD_GOLD"))
        command("wonder", "get_wonder_advisor", "Read native placement candidates for one wonder.",
            entity_argument("city_id"), argument("wonder_name"))
        command("tiles", "get_purchasable_tiles", "Read purchasable tiles and native gold costs.", entity_argument("city_id"))
        command("buy-tile", "purchase_tile", "Buy a currently purchasable tile with gold.",
            entity_argument("city_id"), argument("x", type=int), argument("y", type=int))
    elif group == "research":
        command("set", "set_research", "Choose a technology or civic.",
            argument("tech_or_civic", help="Native technology/civic ID from research show"),
            argument("--category", choices=("tech", "civic"), default="tech"))
    elif group == "save":
        for name, tool, desc in (
            ("create", "save_game", "Save to an independent name; existing ordinary files may be overwritten."),
            ("reload", "reload_game_save", "Return to menu and load a verified save; discards unsaved changes."),
            ("load", "load_game_save", "Load a verified save from the main menu; does not exit an active game."),
        ):
            child = command(name, tool, desc,
                argument("save_name", help="Exact save name; keep baselines and retained checkpoints unchanged"))
            if name == "load":
                child.add_argument("--source-run", dest="source_run_id", default=argparse.SUPPRESS,
                                   help="Explicit authorized historical test: original registered run ID; requires --sha256")
                child.add_argument("--sha256", dest="expected_sha256", default=argparse.SUPPRESS,
                                   help="Exact historical checkpoint fingerprint; requires --source-run; starts a new test run")
        command("load-index", "load_save", "Load a confirmed checkpoint from the latest save listing.", argument("save_index", type=int))
        command("menu-load", "load_save_from_menu", "Load an explicit confirmed checkpoint through native FrontEnd.", argument("save_name"))
    elif group == "knowledge":
        command("search", "search_knowledge", "Search rules by name or native ID; quote queries containing spaces.",
            argument("query"), argument("--topic", default=argparse.SUPPRESS, help="Knowledge topic; validated against the real tool schema"),
            argument("--limit", type=int, default=5, help="Maximum results (1..20); default 5"),
            argument("--view", choices=("brief", "evidence"), default="brief",
                     help="brief retains results and references environment catalogs; evidence expands the full profile"))
        command("show", "get_knowledge", "Read one static entry; does not establish game eligibility.", argument("entry_id"),
            argument("--level", choices=("summary", "brief", "rule", "evidence"), default="summary"))
    elif group == "map":
        command("area", "get_map_area", "Read known terrain and GameCore plot yields; decimals/unknown stay distinct. Radius 1..4.",
            argument("center_x", type=int), argument("center_y", type=int),
            argument("--radius", type=int, choices=range(1, 5), default=2))
        command("settle", "get_settle_advisor", "Read settlement candidates for a currently queried settler.", entity_argument("unit_id"))
        command("settle-global", "get_global_settle_advisor", "Read unranked settlement terrain candidates with explicit pages and optional region.",
            *(argument(flag, type=int, default=argparse.SUPPRESS)
              for flag in ("--limit", "--offset", "--center-x", "--center-y", "--radius")))
        from civ_mcp.lua.public_reports import MAP_KINDS
        report("search", "map-search", "Locate visible villages and revealed, resource-visible deposits/sites.",
            argument("search_kind", choices=sorted(MAP_KINDS)),
            argument("--query", default="", help="Localized name or native resource type fragment"),
            argument("--view", choices=("brief", "structured"), default="brief", help="brief shares repeated scope once; structured retains the full native report"))
    elif group == "policy":
        command("show", "get_policies", "Read policy change restrictions and current candidates; inspect one unavailable card with --policy.",
            argument("--policy", dest="policy_type", default=argparse.SUPPRESS))
        command("set", "set_policies", "Assign explicit SLOT=POLICY_ID pairs; a changed plan must fill every final slot. Omitted slots stay unchanged.",
            argument("assignments", nargs="+", help="Pairs separated by spaces or commas; for example 0=POLICY_DISCIPLINE 1=POLICY_URBAN_PLANNING. NONE may not leave an empty changed plan."))
    elif group == "city-state":
        command("envoy", "send_envoy", "Send one envoy; consumes one available token when confirmed.",
            argument("player_id", type=int, help="City-state player ID from city-state list"))
    elif group == "governor":
        command("list", "get_governors", "Read native eligible governor appointments/promotions; expand blocked choices explicitly.",
            argument("--include-ineligible", action="store_true", default=argparse.SUPPRESS))
        for name, tool, desc in (
            ("appoint", "appoint_governor", "Appoint one governor; spends an available title."),
            ("assign", "assign_governor", "Reassign one appointed governor to an identified city."),
            ("promote", "promote_governor", "Choose one promotion; spends an available title."),
        ):
            child = command(name, tool, desc, argument("governor_type", help="Native governor type from governor list"))
            if name == "assign":
                entity(child, "city_id")
                child.add_argument("--owner", dest="target_owner", type=int, default=argparse.SUPPRESS, help="Destination player ID (0..63); omit for the local player")
            elif name == "promote":
                child.add_argument("promotion_type", help="Native governor promotion from governor list")
    elif group == "congress":
        command("votes", "queue_wc_votes", "Register or submit a complete explicit JSON vote plan; unknown never replays.",
            argument("votes", help="One quoted JSON array; inspect congress show for native identifiers and costs"))
    elif group == "government":
        command("change", "change_government", "Choose an unlocked government explicitly.", argument("government_type"))
    elif group == "religion":
        command("choose-pantheon", "choose_pantheon", "Choose one available pantheon bonus; native eligibility required.", argument("belief_type"))
        command("found", "found_religion", "Found a religion using explicitly selected native religion and belief IDs.",
            *(argument(name) for name in ("religion_type", "follower_belief", "founder_belief")))
    elif group == "great-person":
        command("list", "get_great_people", "Read current Great People; optionally inspect one individual/class with complete timeline coverage.",
            argument("--individual", dest="individual_id", type=int, default=argparse.SUPPRESS),
            argument("--class", dest="class_type", default=argparse.SUPPRESS))
        command("advisor", "get_gp_advisor", "Read native activation-city suggestions for a Great Person unit.", entity_argument("unit_index"))
        for name, tool in (("recruit", "recruit_great_person"), ("buy", "patronize_great_person"), ("reject", "reject_great_person")):
            child = command(name, tool, "Explicitly select one current Great Person; Runtime retains unknown outcomes.",
                entity_argument("individual_id"))
            if name == "buy":
                child.add_argument("--currency", choices=("gold", "faith"), default="gold")
    elif group == "era":
        command("choose", "choose_dedication", "Choose an index returned by era dedications.", argument("dedication_index", type=int))
    elif group == "civilization":
        command("abilities", "get_knowledge", "Read a cached civilization/leader rule; current activation remains unverified.",
            argument("entry_id", help="Civilization/leader ID from current civilization list and knowledge search"),
            argument("--level", choices=("summary", "brief", "rule", "evidence"), default="brief"))
        show = report("show", "encountered", "Read an encountered civilization/leader with cached ability rules.",
            entity_argument("target_player"), pagination=False)
        show.set_defaults(include_rules=True)
    elif group in {"technology", "civic"}:
        from civ_mcp.research_catalog import FILTERS, ALIASES
        select = command("set", "set_research", "Select one currently available research target.", argument("tech_or_civic"))
        select.set_defaults(category="tech" if group == "technology" else "civic")
        search = command("search", "search_research", "Search cached names, unlocks and positive effect associations; no live eligibility claim.",
            argument("query", nargs="?", default=""),
            argument("--filter", dest="filters", choices=tuple(FILTERS) + tuple(ALIASES), action="append", default=None),
            argument("--match", choices=("any", "all"), default="any"),
            argument("--limit", type=int, default=20), argument("--offset", type=int, default=0))
        search.set_defaults(kind=group)
    elif group == "game":
        command("decision", "get_decision_context", "Read current decision facts in one request; refuses pending and never chooses actions.",
            argument("--include", nargs="+", choices=("research", "diplomacy", "trade"), default=argparse.SUPPRESS),
            argument("--city", dest="city_ids", nargs="+", type=int, default=argparse.SUPPRESS, help="Native owned city IDs whose production choices to include"),
            argument("--view", choices=("brief", "compact", "structured", "changes"), default=argparse.SUPPRESS,
                     help="brief: existing reports; compact: shared headings; structured: parsed data; changes: freshly read compact facts with explicit lossless display baseline"),
            argument("--since", default=argparse.SUPPRESS, help="With --view changes only: exact token from the previous decoded display; omitted/mismatched tokens return full current facts"))
        command("recover", "restart_and_load", "Explicit fault recovery: restart Civ6 and load a confirmed checkpoint.", argument("save_name"))
        command("restart-run", "restart_run", "Start a new run on an original baseline and abandon the old run, including unresolved intents.",
            argument("baseline", help="Exact original baseline authorized by the user for this task"))
    elif group == "diplomacy":
        for name, tool in (("respond", "respond_to_diplomacy"), ("close", "close_diplomacy_session"),
                           ("action", "send_diplomatic_action"), ("peace", "propose_peace"), ("alliance", "form_alliance")):
            child = command(name, tool, "Explicit native diplomacy; inspect current options, then retain any unknown request.",
                entity_argument("other_player_id"))
            if name == "respond":
                child.add_argument("response", help="Exact current native choice from diplomacy pending")
            elif name == "action":
                child.add_argument("action", help="Native action from diplomacy list or trade options")
            elif name == "alliance":
                child.add_argument("--type", dest="alliance_type", choices=("MILITARY", "RESEARCH", "CULTURAL", "ECONOMIC", "RELIGIOUS"), default="MILITARY")
    elif group == "trade":
        command("destinations", "get_trade_destinations", "Read this trader's currently valid destination coordinates.", entity_argument("unit_id"))
        command("options", "get_trade_options", "Read native deal/relationship options for an encountered civilization.", entity_argument("other_player_id"))
        response = command("respond", "respond_to_trade", "Explicitly accept or reject current verified terms; unknown retains the original terms.",
            entity_argument("other_player_id"))
        choice = response.add_mutually_exclusive_group(required=True)
        choice.add_argument("--accept", dest="accept", action="store_true")
        choice.add_argument("--reject", dest="accept", action="store_false")
        response.add_argument("--fingerprint", dest="expected_fingerprint", default=argparse.SUPPRESS, help="Reviewed fingerprint from trade pending, required with --accept")
        negotiate = command("negotiate", "negotiate_incoming_trade", "Evaluate/edit existing incoming gold entries; never concludes a deal.",
            entity_argument("other_player_id"), argument("--fingerprint", dest="expected_fingerprint", required=True),
            argument("--mode", choices=("inspect", "equalize"), default="inspect"))
        for name in ("our_gold", "their_gold", "our_gpt", "their_gpt"):
            negotiate.add_argument("--" + name.replace("_", "-"), dest=name, type=int, default=argparse.SUPPRESS)
        propose = command("propose", "propose_trade", "Explicitly preview or send a complete AI-country deal; human seats are unsupported.",
            entity_argument("other_player_id"), argument("--mode", choices=("test", "send"), default="send"))
        for side in ("offer", "request"):
            for field in ("gold", "gold_per_turn", "favor"):
                name = side + "_" + field
                propose.add_argument("--" + name.replace("_", "-"), dest=name, type=int, default=0)
            propose.add_argument("--" + side + "-resources", dest=side + "_resources", default="")
            propose.add_argument("--" + side + "-open-borders", dest=side + "_open_borders", action="store_true")
        propose.add_argument("--joint-war-target", type=int, default=0)
        propose.add_argument("--joint-war-type", type=int, default=argparse.SUPPRESS)
    elif group == "spy":
        command("action", "spy_action", "Explicitly assign a native spy action and destination.",
            entity_argument("unit_id"), argument("action", help="Native mission/action from spy list"),
            argument("target_x", type=int), argument("target_y", type=int))
    elif group == "developer":
        command("lua", "run_lua", "Run arbitrary diagnostic Lua only in an explicitly enabled developer session.", argument("code"),
            argument("--context", choices=("gamecore", "ingame"), default="gamecore"))
    elif group == "hotseat":
        command("actions", "hotseat_actions", "Execute a quoted JSON list of independent explicit actions; inspect every receipt.", argument("actions_json"))
    return root


def public_report_retry_command(section: str, *, target_player: int, limit: int, offset: int,
                                since_turn: int, search_kind: str, query: str, view: str) -> str:
    routes = {
        "empire": "empire show", "governments": "government list", "climate": "climate show",
        "climate-history": "climate history", "history": "history show", "great-people-history": "great-person history",
        "gossip": "empire gossip", "world-resources": "resources global", "encountered": "civilization show",
        "map-search": "map search",
    }
    if section not in routes or (section == "encountered" and target_player < 0):
        return "civilization list" if section == "encountered" else "help"
    words = routes[section].split()
    if section == "map-search":
        words += [search_kind, f"--query={query}", "--view", view]
    elif section == "encountered":
        words.append(str(target_player))
    if section not in {"empire", "climate", "encountered"}:
        words += ["--limit", str(limit), "--offset", str(offset)]
    if section in {"climate-history", "history", "gossip"} and since_turn:
        words += ["--since-turn", str(since_turn)]
    if section in {"great-people-history", "gossip", "world-resources"} and target_player >= 0:
        words += ["--player", str(target_player)]
    return shlex.join(words)


def parse_command(line: str) -> Intent:
    try:
        words = shlex.split(line)
    except ValueError as exc:
        raise CommandError("INVALID_DEBUG_ARGUMENT", str(exc),
            hint="Close the quoted argument; use double quotes around names with spaces. No shell expansion is performed.") from exc
    values = vars(domain_parser(words[0]).parse_args(words[1:]))
    tool, dry_run = values.pop("tool"), values.pop("dry_run", False)
    execute = values.pop("execute", False)
    if tool == "restart_run":
        dry_run = not execute
        values["abandon_current_run"] = True
    changes, since = False, None
    if tool == "get_decision_context":
        changes = values.get("view") == "changes"
        since = values.pop("since", None)
        if since is not None and not changes:
            raise CommandError("INVALID_DEBUG_ARGUMENT", "--since requires --view changes")
        if changes:
            values["view"] = "compact"
    issues = validate_arguments(tool, values)
    if issues:
        raise CommandError("INVALID_DEBUG_ARGUMENT", issues[0]["message"],
                           hint=f"Use {words[0]} COMMAND --help and correct the fields in details.issues.",
                           details={"tool": tool, "issues": issues})
    if ("target_x" in values) != ("target_y" in values):
        raise CommandError("INVALID_DEBUG_ARGUMENT", "Target coordinates must include both --x and --y",
                           hint=f"Use {words[0]} COMMAND --help and supply both coordinates or neither.")
    if tool == "set_policies":
        pairs = re.split(r"\s*,\s*|\s+", " ".join(values["assignments"]).strip())
        slots = set()
        normalized = []
        for pair in pairs:
            match = re.fullmatch(r"([0-9]+)=(POLICY_[A-Z0-9_]+|NONE)", pair.strip())
            if match is None or int(match[1]) in slots:
                raise CommandError("INVALID_DEBUG_ARGUMENT", f"Malformed or duplicate policy slot assignment: {pair}",
                    hint="Use policy show, then policy set SLOT=POLICY_ID [SLOT=NONE] --dry-run; assign each slot only once.")
            slots.add(int(match[1]))
            normalized.append(f"{int(match[1])}={match[2]}")
        values["assignments"] = ",".join(normalized)
    if tool == "patronize_great_person":
        values["yield_type"] = "YIELD_" + values.pop("currency").upper()
    return Intent(tool, values, dry_run, execute, changes, since)
