"""Typed foreground commands; translate arguments only, never own game state."""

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


# Help describes existing contracts; it never queries native eligibility or
# owns another copy of Runtime state. Shared notes keep aliases consistent.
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


def domain_parser(group: str):
    # Import lazily: the top-level CLI imports DebugSession only at dispatch.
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

    def command(name, tool, description):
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
        return child

    def coordinates(child):
        child.add_argument("--x", dest="target_x", type=int, default=argparse.SUPPRESS, help="Target X; requires --y")
        child.add_argument("--y", dest="target_y", type=int, default=argparse.SUPPRESS, help="Target Y; requires --x")

    def entity(child, name):
        child.add_argument(name, type=int, help="Native ID from this session's current state query")

    def action_arguments(child, tool, action):
        spec = (UNIT_ACTIONS if tool == "unit_action" else CITY_ACTIONS)[action]
        for field in spec.required:
            child.add_argument(field, **({"type": int} if field.startswith("target_") else {}))
        if spec.optional_coordinates:
            for field in ("target_x", "target_y"):
                child.add_argument(field, type=int, nargs="?", default=argparse.SUPPRESS,
                                   help="Expected visible city coordinate; supply both coordinates")

    def report(name, section, description, *, pagination=True, since=False, player=False):
        child = command(name, "get_public_report", description)
        child.set_defaults(section=section)
        if pagination:
            child.add_argument("--limit", type=int, default=50)
            child.add_argument("--offset", type=int, default=0)
        if since:
            child.add_argument("--since-turn", dest="since_turn", type=int, default=0)
        if player:
            child.add_argument("--player", dest="target_player", type=int, default=-1)
        return child

    if group == "unit":
        command("list", "get_units", "List current units and native IDs.")
        preview = command("combat-preview", "get_combat_preview", "Read native strength/damage estimates and Runtime current-turn preflight; never attack or confirm pending.")
        entity(preview, "unit_id")
        preview.add_argument("target_x", type=int)
        preview.add_argument("target_y", type=int)
        preview.add_argument("--dry-run", action="store_true", help="Validate schema only; do not query native eligibility or simulate combat")
        move = command("move", "unit_action", "Move one unit to a queried coordinate.")
        entity(move, "unit_id")
        action_arguments(move, "unit_action", "move")
        move.set_defaults(action="move")
        rebase = command("rebase", "unit_action", "Rebase one aircraft to a native eligible city, airfield or carrier.")
        entity(rebase, "unit_id")
        action_arguments(rebase, "unit_action", "rebase")
        rebase.set_defaults(action="rebase")
        action = command("action", "unit_action", "Issue one explicit native unit action; prefer a specific unit subcommand when available.")
        entity(action, "unit_id")
        action.add_argument("action", help="Native action name; specific unit subcommands cover the common supported actions")
        coordinates(action)
        action.add_argument("--improvement", default=argparse.SUPPRESS, help="Improvement ID for builder actions")
        for name in ("attack", "skip", "fortify", "heal", "improve"):
            description = ("Attack a visible hostile unit or city; city combat confirms defense damage or capture."
                           if name == "attack" else f"Explicitly {name} one unit; native eligibility is checked at execution.")
            child = command(name, "unit_action", description)
            entity(child, "unit_id")
            child.set_defaults(action=name)
            action_arguments(child, "unit_action", name)
        command("skip-remaining", "skip_remaining_units", "Skip current ready units; preserve standing orders and inspect each native outcome.")
        for name, tool, description in (
            ("promotions", "get_unit_promotions", "Read this unit's native promotion options."),
            ("promote", "promote_unit", "Choose one promotion returned by unit promotions."),
            ("upgrade", "upgrade_unit", "Upgrade this unit; costs gold/resources and movement."),
            ("path", "get_pathing_estimate", "Estimate a path to a queried coordinate; does not move the unit."),
        ):
            child = command(name, tool, description)
            entity(child, "unit_id")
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
            description = ("Permanently disband this unit; native removal must be confirmed." if name == "delete"
                           else f"Explicitly {name} with one unit through the existing Runtime.")
            child = command(name, "unit_action", description)
            entity(child, "unit_id")
            child.set_defaults(action=name.replace("-", "_"))
            action_arguments(child, "unit_action", name.replace("-", "_"))
        command("artifact-choices", "get_artifact_choices", "Read the next native artifact choice; no automatic selection or pending confirmation.")
        artifact = command("choose-artifact", "choose_artifact", "Explicitly choose a player for the exact pending artifact; confirms its new owned slot.")
        entity(artifact, "unit_id")
        artifact.add_argument("artifact_index", type=int)
        artifact.add_argument("player_id", type=int)
        formations = command("formations", "get_unit_formations", "Read escort/military formation state and native eligible target IDs.")
        entity(formations, "unit_id")
        for name in ("link", "unlink", "corps", "army"):
            description = ("Merge two eligible units into a corps/army; consumes one unit." if name in {"corps", "army"}
                           else "Link or unlink an escort formation; preserves the units.")
            child = command(name, "set_unit_formation", description)
            entity(child, "unit_id")
            child.set_defaults(action=name)
            if name != "unlink":
                entity(child, "target_unit_id")
    elif group == "city":
        command("list", "get_cities", "Read owned city IDs/status and each city's native majority religion; pressure is separate.")
        workforce=command("workforce","get_city_workforce","Read native working/locked citizens, plot capacity and yields for one city; no assignments.")
        entity(workforce,"city_id")
        workforce.add_argument('--view',choices=('brief','structured','evidence'),default=argparse.SUPPRESS)
        growth = command("growth", "get_city_growth", "Explain native growth turns, housing/amenities and modifier units; no city ID reads all owned cities.")
        growth.add_argument("city_id", nargs="?", type=int, default=argparse.SUPPRESS)
        growth.add_argument("--view", choices=("brief", "structured", "evidence"), default=argparse.SUPPRESS)
        yields = command("yields", "get_city_yields", "Read built-district native yields and current Rationalism conditions; no city ID reads all owned cities.")
        yields.add_argument("city_id", nargs="?", type=int, default=argparse.SUPPRESS)
        yields.add_argument("--view", choices=("brief", "structured", "evidence"), default=argparse.SUPPRESS)
        production = command("production", "get_city_production", "Read production and currency-specific purchase prices, eligibility and reasons.")
        entity(production, "city_id")
        production.add_argument('--item-type', choices=('UNIT', 'BUILDING'), default=argparse.SUPPRESS)
        production.add_argument('--item', dest='item_name', default=argparse.SUPPRESS,
                                help='Inspect this exact item, including currently unavailable items; pair with --item-type')
        production.add_argument('--view',choices=('brief','structured'),default=argparse.SUPPRESS)
        production = command("set-production", "set_city_production", "Choose one production item.")
        entity(production, "city_id")
        production.add_argument("item_type", choices=("UNIT", "BUILDING", "DISTRICT", "PROJECT"))
        production.add_argument("item_name", help="Native item ID from city production")
        coordinates(production)
        attack = command("attack", "city_action", "Fire once at a visible target; requires eligible city defenses.")
        entity(attack, "city_id")
        action_arguments(attack, "city_action", "attack")
        attack.set_defaults(action="attack")
        decision = command("decision", "city_action", "Explicitly keep, reject, raze or liberate a city with a current native decision.")
        entity(decision, "city_id")
        decision.add_argument("action", choices=tuple(name for name in CITY_ACTIONS if name != "attack"))
        district = command("district", "get_district_advisor", "Read native district placement candidates and adjacency.")
        entity(district, "city_id")
        district.add_argument("district_type", help="Native district type, for example DISTRICT_CAMPUS")
        focus = command("focus", "set_city_focus", "Change citizen yield priority; default clears focus.")
        entity(focus, "city_id")
        focus.add_argument("focus", choices=("food", "production", "gold", "science", "culture", "faith", "default"))
        buy = command("buy", "purchase_item", "Purchase an item immediately; spends gold or faith.")
        entity(buy, "city_id")
        buy.add_argument("item_type", choices=("UNIT", "BUILDING"))
        buy.add_argument("item_name", help="Native item ID from city production")
        buy.add_argument("--yield", dest="yield_type", choices=("YIELD_GOLD", "YIELD_FAITH"), default="YIELD_GOLD")
        wonder = command("wonder", "get_wonder_advisor", "Read native placement candidates for one wonder.")
        entity(wonder, "city_id")
        wonder.add_argument("wonder_name")
        tiles = command("tiles", "get_purchasable_tiles", "Read purchasable tiles and native gold costs.")
        entity(tiles, "city_id")
        tile = command("buy-tile", "purchase_tile", "Buy a currently purchasable tile with gold.")
        entity(tile, "city_id")
        tile.add_argument("x", type=int)
        tile.add_argument("y", type=int)
    elif group == "research":
        command("show", "get_tech_civics", "Read available and current technologies/civics.")
        choose = command("set", "set_research", "Choose a technology or civic.")
        choose.add_argument("tech_or_civic", help="Native technology/civic ID from research show")
        choose.add_argument("--category", choices=("tech", "civic"), default="tech")
    elif group == "turn":
        command("status", "get_turn_status", "Read native turn phase and pending diagnostics.")
        command("end", "end_turn", "Submit or confirm exactly one turn request; no blocker auto-resolution.")
    elif group == "save":
        command("list", "list_saves", "List saves; the filesystem fallback currently scans Single, not Hotseat.")
        for name, tool, description in (
            ("create", "save_game", "Save to an independent name; existing ordinary files may be overwritten."),
            ("reload", "reload_game_save", "Return to menu and load a verified save; discards unsaved changes."),
            ("load", "load_game_save", "Load a verified save from the main menu; does not exit an active game."),
        ):
            child = command(name, tool, description)
            child.add_argument("save_name", help="Exact save name; keep baselines and retained checkpoints unchanged")
            if name == "load":
                child.add_argument("--source-run", dest="source_run_id", default=argparse.SUPPRESS,
                                   help="Explicit authorized historical test: original registered run ID; requires --sha256")
                child.add_argument("--sha256", dest="expected_sha256", default=argparse.SUPPRESS,
                                   help="Exact historical checkpoint fingerprint; requires --source-run; starts a new test run")
        index = command("load-index", "load_save", "Load a confirmed checkpoint from the latest save listing.")
        index.add_argument("save_index", type=int)
        menu = command("menu-load", "load_save_from_menu", "Load an explicit confirmed checkpoint through native FrontEnd.")
        menu.add_argument("save_name")
    elif group == "knowledge":
        search = command("search", "search_knowledge", "Search rules by name or native ID; quote queries containing spaces.")
        search.add_argument("query")
        search.add_argument("--topic", default=argparse.SUPPRESS, help="Knowledge topic; validated against the real tool schema")
        search.add_argument("--limit", type=int, default=5, help="Maximum results (1..20); default 5")
        search.add_argument("--view", choices=("brief", "evidence"), default="brief",
                            help="brief retains results and references environment catalogs; evidence expands the full profile")
        show = command("show", "get_knowledge", "Read one static entry; does not establish game eligibility.")
        show.add_argument("entry_id")
        show.add_argument("--level", choices=("summary", "brief", "rule", "evidence"), default="summary")
    elif group == "map":
        area = command("area", "get_map_area", "Read known terrain and GameCore plot yields; decimals/unknown stay distinct. Radius 1..4.")
        area.add_argument("center_x", type=int)
        area.add_argument("center_y", type=int)
        area.add_argument("--radius", type=int, choices=range(1, 5), default=2)
        settle = command("settle", "get_settle_advisor", "Read settlement candidates for a currently queried settler.")
        entity(settle, "unit_id")
        global_settle=command("settle-global", "get_global_settle_advisor", "Read unranked settlement terrain candidates with explicit pages and optional region.")
        global_settle.add_argument('--limit',type=int,default=argparse.SUPPRESS)
        global_settle.add_argument('--offset',type=int,default=argparse.SUPPRESS)
        global_settle.add_argument('--center-x',type=int,default=argparse.SUPPRESS)
        global_settle.add_argument('--center-y',type=int,default=argparse.SUPPRESS)
        global_settle.add_argument('--radius',type=int,default=argparse.SUPPRESS)
        command("strategic", "get_strategic_map", "Read the visible strategic map; hidden information stays unknown.")
    elif group == "victory":
        command("show", "get_victory_progress", "Read victory progress; hidden rival facts remain unknown.")
    elif group == "policy":
        policy=command("show", "get_policies", "Read policy change restrictions and current candidates; inspect one unavailable card with --policy.")
        policy.add_argument("--policy", dest="policy_type", default=argparse.SUPPRESS)
        assign = command("set", "set_policies", "Assign explicit SLOT=POLICY_ID pairs; a changed plan must fill every final slot. Omitted slots stay unchanged.")
        assign.add_argument("assignments", nargs="+", help="Pairs separated by spaces or commas; for example 0=POLICY_DISCIPLINE 1=POLICY_URBAN_PLANNING. NONE may not leave an empty changed plan.")
    elif group == "city-state":
        command("list", "get_city_states", "Read known city-states, player IDs, revealed capital city IDs, envoys and suzerains. Use governor assign TYPE CITY_ID --owner PLAYER_ID for Amani.")
        envoy = command("envoy", "send_envoy", "Send one envoy; consumes one available token when confirmed.")
        envoy.add_argument("player_id", type=int, help="City-state player ID from city-state list")
    elif group == "governor":
        governors=command("list", "get_governors", "Read native eligible governor appointments/promotions; expand blocked choices explicitly.")
        governors.add_argument("--include-ineligible", action="store_true", default=argparse.SUPPRESS)
        for name, tool, description in (
            ("appoint", "appoint_governor", "Appoint one governor; spends an available title."),
            ("assign", "assign_governor", "Reassign one appointed governor to an identified city."),
            ("promote", "promote_governor", "Choose one promotion; spends an available title."),
        ):
            child = command(name, tool, description)
            child.add_argument("governor_type", help="Native governor type from governor list")
            if name == "assign":
                entity(child, "city_id")
                child.add_argument("--owner", dest="target_owner", type=int, default=argparse.SUPPRESS,
                                   help="Destination player ID (0..63); omit for the local player")
            elif name == "promote":
                child.add_argument("promotion_type", help="Native governor promotion from governor list")
    elif group == "congress":
        command("show", "get_world_congress", "Read native stage and choices; never opens voting or submits votes.")
        command("open", "open_world_congress", "Explicitly enter a verified native voting stage.")
        votes = command("votes", "queue_wc_votes", "Register or submit a complete explicit JSON vote plan; unknown never replays.")
        votes.add_argument("votes", help="One quoted JSON array; inspect congress show for native identifiers and costs")
    elif group == "notifications":
        command("show", "get_notifications", "Read notifications; never dismisses popups or chooses responses.")
    elif group == "government":
        command("show", "get_policies", "Read current government and policy slots.")
        report("list", "governments", "Read unlocked governments, general permission and current per-target window/refusal reasons.")
        change = command("change", "change_government", "Choose an unlocked government explicitly.")
        change.add_argument("government_type")
    elif group == "religion":
        command("show", "get_religion_defense", "Read religion majority, pressure and visible religious threats.")
        command("pantheon", "get_pantheon_beliefs", "Read current pantheon, faith threshold and available bonuses.")
        command("beliefs", "get_religion_beliefs", "Read founded religion and available belief choices.")
        choose = command("choose-pantheon", "choose_pantheon", "Choose one available pantheon bonus; native eligibility required.")
        choose.add_argument("belief_type")
        found = command("found", "found_religion", "Found a religion using explicitly selected native religion and belief IDs.")
        for name in ("religion_type", "follower_belief", "founder_belief"):
            found.add_argument(name)
        command("spread", "get_religion_spread", "Read religion breakdown across currently visible cities.")
    elif group == "great-person":
        gp=command("list", "get_great_people", "Read current Great People; optionally inspect one individual/class with complete timeline coverage.")
        gp.add_argument('--individual',dest='individual_id',type=int,default=argparse.SUPPRESS)
        gp.add_argument('--class',dest='class_type',default=argparse.SUPPRESS)
        advisor = command("advisor", "get_gp_advisor", "Read native activation-city suggestions for a Great Person unit.")
        entity(advisor, "unit_index")
        for name, tool in [("recruit", "recruit_great_person"), ("buy", "patronize_great_person"), ("reject", "reject_great_person")]:
            child = command(name, tool, "Explicitly select one current Great Person; Runtime retains unknown outcomes.")
            entity(child, "individual_id")
            if name == "buy":
                child.add_argument("--currency", choices=("gold", "faith"), default="gold")
    elif group == "empire":
        report("show", "empire", "Read per-turn science/culture/faith/gold, favor and available envoys.", pagination=False)
        command("resources", "get_empire_resources", "Read known resource stocks, accumulation and consumption.")
        command("cities", "get_cities", "Read owned city status and each city's native majority religion; alias of city list.")
    elif group == "era":
        command("show", "get_game_overview", "Read current era, age, era score and next-era thresholds.")
        command("dedications", "get_dedications", "Read current selectable dedication bonuses.")
        choose = command("choose", "choose_dedication", "Choose an index returned by era dedications.")
        choose.add_argument("dedication_index", type=int)
    elif group == "ranking":
        command("show", "get_victory_progress", "Read public score, science, culture, domination, religion and diplomacy progress.")
    elif group == "civilization":
        command("list", "get_diplomacy", "Read encountered civilizations, leaders and current relationships.")
        ability = command("abilities", "get_knowledge", "Read a cached civilization/leader rule; current activation remains unverified.")
        ability.add_argument("entry_id", help="Civilization/leader ID from current civilization list and knowledge search")
        ability.add_argument("--level", choices=("summary", "brief", "rule", "evidence"), default="brief")
    elif group in {"technology", "civic"}:
        from civ_mcp.research_catalog import FILTERS, ALIASES
        command("status", "get_tech_civics", "Read current research, civic progress and available live choices.")
        select = command("set", "set_research", "Select one currently available research target.")
        select.add_argument("tech_or_civic")
        select.set_defaults(category="tech" if group == "technology" else "civic")
        search = command("search", "search_research", "Search cached names, unlocks and positive effect associations; no live eligibility claim.")
        search.add_argument("query", nargs="?", default="")
        search.set_defaults(kind=group)
        search.add_argument("--filter", dest="filters", choices=tuple(FILTERS)+tuple(ALIASES), action="append", default=None)
        search.add_argument("--match", choices=("any", "all"), default="any")
        search.add_argument("--limit", type=int, default=20)
        search.add_argument("--offset", type=int, default=0)
    elif group == "climate":
        report("show", "climate", "Read native carbon footprint and climate; no physical ppm inference.", pagination=False)
        report("history", "climate-history", "Read global or revealed-location events, as in the native climate UI.", since=True)
    elif group == "history":
        report("show", "history", "Read local historic moments, descriptions, turns and era score.", since=True)
    elif group == "resources":
        report("global", "world-resources", "Read own stocks and known civilizations' native tradable resources.", player=True)
    elif group == "session":
        command("status", "get_runtime_status", "Read this owner's in-memory pending and process identity; no game access.")
    elif group == "game":
        command("snapshot", "get_game_snapshot", "Read a consistent current-player snapshot; refuses any pending.")
        decision = command("decision", "get_decision_context", "Read current decision facts in one request; refuses pending and never chooses actions.")
        decision.add_argument("--include", nargs="+", choices=("research", "diplomacy", "trade"), default=argparse.SUPPRESS)
        decision.add_argument("--city", dest="city_ids", nargs="+", type=int, default=argparse.SUPPRESS,
                              help="Native owned city IDs whose production choices to include")
        decision.add_argument("--view", choices=("brief", "compact", "structured", "changes"), default=argparse.SUPPRESS,
                              help="brief: existing reports; compact: shared headings; structured: parsed data; changes: freshly read compact facts with explicit lossless display baseline")
        decision.add_argument("--since", default=argparse.SUPPRESS,
                              help="With --view changes only: exact token from the previous decoded display; omitted/mismatched tokens return full current facts")
        command("launch", "launch_game", "Explicitly launch Civ6; does not choose or load a save.")
        command("menu", "return_to_main_menu", "Return to the native main menu; keeps the process, never loads or saves.")
        command("stop", "kill_game", "Explicitly stop Civ6; pending lifecycle gates still apply.")
        recovery = command("recover", "restart_and_load", "Explicit fault recovery: restart Civ6 and load a confirmed checkpoint.")
        recovery.add_argument("save_name")
        restart = command("restart-run", "restart_run", "Start a new run on an original baseline and abandon the old run, including unresolved intents.")
        restart.add_argument("baseline", help="Exact original baseline authorized by the user for this task")
    elif group == "diplomacy":
        command("list", "get_diplomacy", "Read encountered civilizations and native diplomatic actions.")
        command("pending", "get_pending_diplomacy", "Read current statements and verified response choices.")
        for name, tool in (("respond", "respond_to_diplomacy"), ("close", "close_diplomacy_session"),
                           ("action", "send_diplomatic_action"), ("peace", "propose_peace"), ("alliance", "form_alliance")):
            child = command(name, tool, "Explicit native diplomacy; inspect current options, then retain any unknown request.")
            entity(child, "other_player_id")
            if name == "respond":
                child.add_argument("response", help="Exact current native choice from diplomacy pending")
            elif name == "action":
                child.add_argument("action", help="Native action from diplomacy list or trade options")
            elif name == "alliance":
                child.add_argument("--type", dest="alliance_type", choices=("MILITARY", "RESEARCH", "CULTURAL", "ECONOMIC", "RELIGIOUS"), default="MILITARY")
    elif group == "trade":
        command("pending", "get_pending_trades", "Read incoming terms and their native fingerprint before evaluating/responding.")
        command("routes", "get_trade_routes", "Read active routes and current route capacity.")
        destinations = command("destinations", "get_trade_destinations", "Read this trader's currently valid destination coordinates.")
        entity(destinations, "unit_id")
        options = command("options", "get_trade_options", "Read native deal/relationship options for an encountered civilization.")
        entity(options, "other_player_id")
        response = command("respond", "respond_to_trade", "Explicitly accept or reject current verified terms; unknown retains the original terms.")
        entity(response, "other_player_id")
        choice = response.add_mutually_exclusive_group(required=True)
        choice.add_argument("--accept", dest="accept", action="store_true")
        choice.add_argument("--reject", dest="accept", action="store_false")
        response.add_argument("--fingerprint", dest="expected_fingerprint", default=argparse.SUPPRESS,
                              help="Reviewed fingerprint from trade pending, required with --accept")
        negotiate = command("negotiate", "negotiate_incoming_trade", "Evaluate/edit existing incoming gold entries; never concludes a deal.")
        entity(negotiate, "other_player_id")
        negotiate.add_argument("--fingerprint", dest="expected_fingerprint", required=True)
        negotiate.add_argument("--mode", choices=("inspect", "equalize"), default="inspect")
        for name in ("our_gold", "their_gold", "our_gpt", "their_gpt"):
            negotiate.add_argument("--" + name.replace("_", "-"), dest=name, type=int, default=argparse.SUPPRESS)
        propose = command("propose", "propose_trade", "Explicitly preview or send a complete AI-country deal; human seats are unsupported.")
        entity(propose, "other_player_id")
        propose.add_argument("--mode", choices=("test", "send"), default="send")
        for side in ("offer", "request"):
            for field in ("gold", "gold_per_turn", "favor"):
                name = side + "_" + field
                propose.add_argument("--" + name.replace("_", "-"), dest=name, type=int, default=0)
            propose.add_argument("--" + side + "-resources", dest=side + "_resources", default="")
            propose.add_argument("--" + side + "-open-borders", dest=side + "_open_borders", action="store_true")
        propose.add_argument("--joint-war-target", type=int, default=0)
        propose.add_argument("--joint-war-type", type=int, default=argparse.SUPPRESS)
    elif group == "spy":
        command("list", "get_spies", "Read spies and their current missions.")
        action = command("action", "spy_action", "Explicitly assign a native spy action and destination.")
        entity(action, "unit_id")
        action.add_argument("action", help="Native mission/action from spy list")
        action.add_argument("target_x", type=int)
        action.add_argument("target_y", type=int)
    elif group == "popup":
        command("dismiss", "dismiss_popup", "Close a verified popup, or read the original close receipt when pending.")
    elif group == "developer":
        lua = command("lua", "run_lua", "Run arbitrary diagnostic Lua only in an explicitly enabled developer session.")
        lua.add_argument("code")
        lua.add_argument("--context", choices=("gamecore", "ingame"), default="gamecore")
    elif group == "hotseat":
        command("begin", "begin_hotseat_turn", "Explicitly confirm the bound native human seat's PlayerChange.")
        command("end", "end_hotseat_turn", "Submit/confirm native handoff for the bound seat; does not use normal end_turn.")
        batch = command("actions", "hotseat_actions", "Execute a quoted JSON list of independent explicit actions; inspect every receipt.")
        batch.add_argument("actions_json")
    if group == "great-person":
        report("history", "great-people-history", "Read native past recruitment; currency/payment may be unknown.", player=True)
    elif group == "empire":
        report("gossip", "gossip", "Read only native visible gossip about encountered civilizations.", since=True, player=True)
    elif group == "civilization":
        show = report("show", "encountered", "Read an encountered civilization/leader with cached ability rules.", pagination=False)
        entity(show, "target_player")
        show.set_defaults(include_rules=True)
    elif group == "map":
        from civ_mcp.lua.public_reports import MAP_KINDS
        search = report("search", "map-search", "Locate visible villages and revealed, resource-visible deposits/sites.")
        search.add_argument("search_kind", choices=sorted(MAP_KINDS))
        search.add_argument("--query", default="", help="Localized name or native resource type fragment")
        search.add_argument('--view',choices=('brief','structured'),default='brief',help='brief shares repeated scope once; structured retains the full native report')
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
        # --execute represents current-task authorization; the bare command previews.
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
