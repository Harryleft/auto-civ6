from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ScoreEntry:
    player_id: int
    civ_name: str
    score: int


@dataclass
class ScoreCategory:
    category_type: str
    name: str
    multiplier: int
    score: int


@dataclass
class ReligionInfo:

    player_id: int
    civ_name: str
    religion_name: str


@dataclass
class GameOverview:
    turn: int
    player_id: int
    civ_name: str
    leader_name: str
    gold: float
    gold_per_turn: float
    science_yield: float
    culture_yield: float
    faith: float
    current_research: str
    current_civic: str
    num_cities: int
    num_units: int
    score: int = 0
    diplomatic_favor: int = 0
    favor_per_turn: int = 0
    explored_land: int = 0
    total_land: int = 0
    rankings: list[ScoreEntry] | None = None
    religions_founded: int = 0
    religions_max: int = 0
    our_religion: str | None = None
    founded_religions: list[ReligionInfo] | None = None
    total_population: int = 0
    era_name: str = ""
    era_score: int = 0
    era_dark_threshold: int = 0
    era_golden_threshold: int = 0
    max_turns: int = 0
    difficulty: str = ""
    gold_income: float = 0.0
    total_maintenance: float = 0.0
    unit_maintenance: int = 0
    unit_breakdown: dict[str, int] | None = None
    game_speed: str = ""
    game_speed_name: str = ""
    speed_cost_multiplier: int = 100
    enabled_victories: set[str] = field(default_factory=set)
    score_categories: list[ScoreCategory] | None = None
    civilization_type: str | None = None
    leader_type: str | None = None
    current_age: str | None = None

    @property
    def score_category_total(self) -> int | None:
        if self.score_categories is None:
            return None
        return sum(category.score for category in self.score_categories)


@dataclass
class UnitInfo:
    unit_id: int
    unit_index: int
    name: str
    unit_type: str
    x: int
    y: int
    moves_remaining: float
    max_moves: float
    health: int
    max_health: int
    combat_strength: int = 0
    ranged_strength: int = 0
    build_charges: int = 0
    targets: list[str] = field(default_factory=list)
    needs_promotion: bool = False
    can_upgrade: bool = False
    upgrade_target: str = ""
    upgrade_cost: int = 0
    valid_improvements: list[str] = field(default_factory=list)
    religion: str = ""
    ready_to_move: bool | None = None


@dataclass
class SpyInfo:
    unit_id: int | None
    unit_index: int | None
    name: str
    x: int
    y: int
    rank: int
    xp: int | None
    moves: int | None
    city_name: str
    city_owner: int
    available_ops: list[str]
    current_mission: str = "none"
    is_escaping: bool = False
    status: str = "idle"
    escape_routes: list[str] = field(default_factory=list)
    return_turn: int | None = None


@dataclass
class CityInfo:
    city_id: int
    name: str
    x: int
    y: int
    population: int
    food: float
    production: float
    gold: float
    science: float
    culture: float
    faith: float
    housing: float
    amenities: int
    turns_to_grow: int
    food_surplus: float = 0.0
    food_stored: float = 0.0
    growth_threshold: int = 0
    currently_building: str = "NONE"
    production_turns_left: int = 0
    defense_strength: int = 0
    garrison_hp: int = 0
    garrison_max_hp: int = 0
    wall_hp: int = 0
    wall_max_hp: int = 0
    attack_targets: list[str] = field(default_factory=list)
    attack_targets_known: bool | None = None
    pillaged_districts: list[str] = field(default_factory=list)
    pillaged_buildings: list[str] = field(default_factory=list)
    districts: list[str] = field(default_factory=list)
    loyalty: float = 100.0
    loyalty_max: float = 100.0
    loyalty_per_turn: float = 0.0
    turns_to_loyalty_flip: int = 0
    garrison_unit: str = ""
    unimproved_resources: list[str] = field(
        default_factory=list
    )
    pillaged_improvements: list[str] = field(default_factory=list)
    buildings: list[str] = field(
        default_factory=list
    )
    owner_id: int | None = None
    game_identity: tuple[str, int] | None = None
    completed_districts: list[str] | None = None
    resource_visibility_known: bool | None = None
    archaeology_sites: list[str] = field(default_factory=list)
    religion_majority_id: int | None = None
    religion_majority_name: str | None = None
    religion_majority_source: str | None = None


@dataclass
class PurchaseQuote:
    currency: str
    cost: float | None
    balance: float | None
    can_purchase: bool | None
    visible: bool | None
    reasons: list[str] = field(default_factory=list)


@dataclass
class ProductionOption:
    category: str
    item_name: str
    cost: float | None
    turns: int | None = None
    gold_cost: float = -1
    is_repair: bool = False
    repair_x: int | None = None
    repair_y: int | None = None
    can_produce: bool | None = True
    purchases: list[PurchaseQuote] = field(default_factory=list)
    base_cost: float | None = None
    production_progress: float | None = None


@dataclass
class TileInfo:
    x: int
    y: int
    terrain: str
    feature: str | None
    resource: str | None
    is_hills: bool
    is_river: bool
    is_coastal: bool
    improvement: str | None
    owner_id: int
    visibility: str = "visible"
    is_fresh_water: bool = False
    yields: tuple[float, ...] | None = None
    units: list[str] | None = None
    own_units: list[str] | None = (
        None
    )
    resource_class: str | None = None
    is_pillaged: bool = False
    district: str | None = None
    owner_name: str | None = (
        None
    )
    route_type: int = (
        -1
    )
    movement_cost: int = 1


@dataclass
class DiplomacyModifier:
    score: int
    text: str


@dataclass
class VisibleCity:
    name: str
    x: int
    y: int
    population: int
    loyalty: float = 100.0
    loyalty_per_turn: float = 0.0
    has_walls: bool = False
    defense_strength: int = 0


@dataclass
class AgendaInfo:

    category: str
    name: str
    description: str


@dataclass
class CivInfo:
    player_id: int
    civ_name: str
    leader_name: str
    has_met: bool
    is_at_war: bool
    diplomatic_state: str = "UNKNOWN"
    relationship_score: int = 0
    modifiers: list[DiplomacyModifier] | None = None
    grievances: int = 0
    access_level: int = 0
    has_delegation: bool = False
    has_embassy: bool = False
    they_have_delegation: bool = False
    they_have_embassy: bool = False
    available_actions: list[str] | None = None
    alliance_type: str | None = None
    alliance_level: int = 0
    defensive_pacts: list[int] = field(
        default_factory=list
    )
    military_strength: int = 0
    num_cities: int = 0
    visible_cities: list[VisibleCity] = field(default_factory=list)
    agendas: list[AgendaInfo] = field(default_factory=list)
    civilization_type: str | None = None
    leader_type: str | None = None


@dataclass
class LockedCivic:
    name: str
    civic_type: str
    missing_prereqs: list[str]
    era: str = ""
    boosted: bool = False
    boost_desc: str = ""


@dataclass
class LockedTech:
    name: str
    tech_type: str
    missing_prereqs: list[str]
    era: str = ""
    boosted: bool = False
    boost_desc: str = ""


@dataclass
class TechOption:

    name: str
    tech_type: str
    cost: int
    progress_pct: int
    turns: int
    boosted: bool
    boost_desc: str
    unlocks: str
    prereqs: str = ""
    era: str = ""


@dataclass
class CivicOption:

    name: str
    civic_type: str
    cost: int | None
    progress_pct: int | None
    turns: int | None
    boosted: bool
    boost_desc: str
    prereqs: str = ""
    era: str = ""
    turns_source: str | None = None


@dataclass
class TechCivicStatus:
    current_research: str
    current_research_turns: int
    current_civic: str
    current_civic_turns: int | None
    available_techs: list[TechOption]
    available_civics: list[CivicOption]
    completed_tech_count: int = 0
    completed_civic_count: int = 0
    locked_civics: list[LockedCivic] | None = None
    locked_techs: list[LockedTech] | None = None
    current_civic_progress_pct: int | None = None
    current_civic_turns_source: str | None = None


@dataclass
class DiplomacyChoice:
    key: str
    text: str
    tooltip: str | None = None
    diplomatic_action_type: str | None = None


@dataclass
class DiplomacySession:
    session_id: int
    other_player_id: int
    other_civ_name: str
    other_leader_name: str
    choices: list[DiplomacyChoice]
    dialogue_text: str = ""
    reason_text: str = ""
    buttons: str = (
        ""
    )
    deal_summary: str = ""
    is_at_war: bool = (
        False
    )
    choice_status: str = "UNKNOWN"

    @property
    def choice_keys(self) -> list[str]:
        return [choice.key for choice in self.choices]

@dataclass
class CitySnapshot:

    city_id: int
    name: str
    population: int
    currently_building: str
    food_surplus: float = 0.0
    turns_to_grow: int = 0
    loyalty: float = 100.0
    loyalty_per_turn: float = 0.0
    x: int | None = None
    y: int | None = None
    owner_id: int | None = None
    game_identity: tuple[str, int] | None = None
    buildings: list[str] | None = None
    completed_districts: list[str] | None = None


@dataclass
class TurnSnapshot:

    turn: int
    units: dict[int, UnitInfo]
    cities: dict[int, CitySnapshot]
    current_research: str
    current_civic: str
    stockpiles: list[ResourceStockpile] = field(default_factory=list)


@dataclass
class TurnEvent:

    priority: int
    category: str
    message: str


@dataclass
class GameNotification:

    type_name: str
    message: str
    turn: int
    x: int
    y: int
    is_action_required: bool = False
    resolution_hint: str | None = None
    summary: str = ""


@dataclass
class CombatEstimate:

    attacker_type: str
    defender_type: str
    attacker_cs: int | float
    defender_cs: int | float
    is_ranged: bool
    modifiers: list[str]
    est_damage_to_defender: int | float
    est_damage_to_attacker: int | float
    defender_hp: int | float
    attacker_hp: int | float


@dataclass
class PathingEstimate:

    turns: int | None
    total_tiles: int
    reachable_this_turn: int
    waypoints: list[str] = field(default_factory=list)
    source: str = "legacy_heuristic"
    path_turns: list[int] = field(default_factory=list)
    moves_remaining: float | None = None
    movement_moves_remaining: float | None = None
    moved_into_zoc: bool | None = None
    game_core_busy: bool | None = None
    can_start_target: bool | None = None
    move_flags: int | None = None
    observation_reason: str = ""


@dataclass
class SettleCandidate:

    x: int
    y: int
    score: float
    total_food: float | None
    total_prod: float | None
    water_type: str
    resources: list[str]
    defense_score: int = 0
    luxury_count: int = 0
    strategic_count: int = 0
    loyalty_pressure: float | None = None
    resource_visibility_known: bool | None = None
    owner_id: int | None = None
    visible_now: bool | None = None
    dynamic_tiles_total: int | None = None
    current_visible_tiles: int | None = None
    food_observed_tiles: int | None = None
    production_observed_tiles: int | None = None
    resource_observed_tiles: int | None = None
    observed_food_subtotal: float | None = None
    observed_prod_subtotal: float | None = None


@dataclass
class FogBoundary:

    city_name: str
    city_x: int
    city_y: int
    fog_distances: list[int]


@dataclass
class UnclaimedResource:

    resource_type: str
    x: int
    y: int
    resource_class: str


@dataclass
class StrategicMapData:

    fog_boundaries: list[FogBoundary]
    unclaimed_resources: list[UnclaimedResource]


@dataclass
class ResourceStockpile:

    name: str
    amount: int
    cap: int
    per_turn: int
    demand: int
    imported: int


@dataclass
class OwnedResource:

    name: str
    resource_class: str
    improved: bool | None
    x: int
    y: int
    owner_id: int | None = None
    visible_now: bool | None = None
    improvement_type: str | None = None
    pillaged: bool | None = None
    work_unit: str | None = None


@dataclass
class NearbyResource:

    name: str
    resource_class: str
    x: int
    y: int
    nearest_city: str
    distance: int
    owner_id: int | None = None
    visible_now: bool | None = None
    improvement_type: str | None = None
    pillaged: bool | None = None
    work_unit: str | None = None


@dataclass
class ThreatInfo:

    unit_type: str
    x: int
    y: int
    hp: int
    max_hp: int
    combat_strength: int
    ranged_strength: int
    distance: int
    owner_id: int = 63
    owner_name: str = "Barbarian"
    is_city_state: bool = False
    unit_id: int = 0


@dataclass
class VictoryPlayerProgress:

    player_id: int
    name: str
    score: int
    science_vp: float | None
    science_vp_needed: float | None
    diplomatic_vp: float | None
    tourism: int
    military_strength: int
    techs_researched: int
    civics_completed: int
    religion_cities: int
    staycationers: float | None = 0
    has_religion: bool | None = False
    num_cities: int = 0
    science_yield: float = 0.0
    culture_yield: float = 0.0
    gold_yield: float = 0.0
    spaceports: float | None = 0
    space_progress: str = ""
    science_rate: float | None = None
    completed_space_projects: float | None = None
    culture_visiting: float | None = None
    culture_required: float | None = None
    religion_civilizations: float | None = None
    religion_civilizations_required: float | None = None
    spaceports_verified: float = 0


@dataclass
class DemographicEntry:

    rank: int
    value: float
    best: float
    average: float
    worst: float


@dataclass
class VictoryProgress:

    players: list[VictoryPlayerProgress]
    our_tourists_from: dict[str, float | None] = field(
        default_factory=dict
    )
    their_staycationers: dict[str, float | None] = field(
        default_factory=dict
    )
    capitals_held: dict[str, bool] = field(
        default_factory=dict
    )
    religion_majority: dict[str, str] = field(
        default_factory=dict
    )
    religion_founded_names: dict[str, str] = field(
        default_factory=dict
    )
    religions_founded: float | None = 0
    religions_max: int = 0
    demographics: dict[str, DemographicEntry] = field(default_factory=dict)
    space_projects: list[SpaceProject] = field(default_factory=list)
    enabled_victories: set[str] = field(default_factory=set)
    enabled_known: bool = False
    turn: float | None = None
    local_player_id: float | None = None
    complete: bool = False
    diplomatic_vp_needed: float | None = None
    contacts_known: bool = False
    culture_turns_until_victory: dict[int, float | None] = field(default_factory=dict)
    culture_dominance: dict[int, dict[int, bool | None]] = field(default_factory=dict)


@dataclass
class SpaceProject:

    project_type: str
    name: str
    status: str
    progress_pct: float | None = 0
    turns_remaining: float | None = 0
    cost: float | None = 0
    tech_prereq: str = ""
    has_tech: bool | None = False
    city_name: str = ""
    can_produce: bool | None = None
    completed_count: float | None = None


@dataclass
class DealItem:

    from_player_id: int
    from_player_name: str
    item_type: str
    name: str
    amount: int
    duration: int
    is_from_us: bool


@dataclass
class PendingDeal:

    other_player_id: int
    other_player_name: str
    other_leader_name: str
    items_from_them: list[DealItem] = field(default_factory=list)
    items_from_us: list[DealItem] = field(default_factory=list)


@dataclass
class DiplomacyContext:

    status: str = "UNKNOWN"
    reason: str = ""
    sessions: list[DiplomacySession] = field(default_factory=list)
    deals: list[PendingDeal] = field(default_factory=list)
    outgoing_summary: str = ""
    negotiation_fingerprint: str = ""
    negotiation_phase: str = "UNKNOWN"
    negotiation_summary: str = ""


@dataclass
class TradeableCity:
    city_id: int
    name: str
    population: int
    is_capital: bool


@dataclass
class DealOptions:

    other_player_id: int
    other_civ_name: str
    our_gold: int = 0
    our_gpt: int = 0
    our_favor: int = 0
    their_gold: int = 0
    their_gpt: int = 0
    their_favor: int = 0
    our_luxuries: list[str] = field(default_factory=list)
    our_strategics: list[str] = field(default_factory=list)
    their_luxuries: list[str] = field(default_factory=list)
    their_strategics: list[str] = field(default_factory=list)
    our_cities: list[TradeableCity] = field(default_factory=list)
    their_cities: list[TradeableCity] = field(default_factory=list)
    has_open_borders: bool = False
    alliance_eligible: bool = False
    current_alliance: str | None = None


@dataclass
class TestTradeItem:
    side: str
    item_type: str
    amount: int
    duration: int
    value_id: str
    subtype_id: str


@dataclass
class TestTradeResult:
    other_player_id: int
    other_civ_name: str
    proposed: list[TestTradeItem] = field(default_factory=list)
    counter: list[TestTradeItem] = field(default_factory=list)
    rejected: bool = False


@dataclass
class PolicySlot:

    slot_index: int
    slot_type: (
        str
    )
    current_policy: str | None
    current_policy_name: str | None


@dataclass
class PolicyInfo:

    policy_type: str
    name: str
    description: str
    slot_type: str
    obsolete: bool | None = None
    can_use_now: bool | None = None
    reason: str = "OBSERVATION_UNAVAILABLE"


@dataclass
class GovernmentStatus:

    government_name: str
    government_type: str
    slots: list[PolicySlot] = field(default_factory=list)
    available_policies: list[PolicyInfo] = field(default_factory=list)
    policy_unlock_cost: float | None = None
    policy_unlock_currency: str | None = None
    policy_unlock_balance: float | None = None
    can_change_now: bool | None = None
    change_reason: str = "OBSERVATION_UNAVAILABLE"
    changed_this_turn: bool | None = None
    coverage: dict[str, int] = field(default_factory=dict)


@dataclass
class GovernorInfo:

    governor_type: str
    name: str
    title: str
    description: str = ""
    base_ability: str = ""
    base_ability_desc: str = ""
    promotions: list["GovernorPromotion"] = field(default_factory=list)

    can_appoint: bool | None = None

@dataclass
class GovernorPromotion:

    promotion_type: str
    name: str
    description: str
    level: int = 0
    column: int = 0

    can_earn: bool | None = None

@dataclass
class AppointedGovernor:

    governor_type: str
    name: str
    assigned_city_id: int
    assigned_city_name: str
    is_established: bool
    turns_to_establish: int = 0
    available_promotions: list[GovernorPromotion] = field(default_factory=list)


@dataclass
class GovernorStatus:

    points_available: int
    points_spent: int
    can_appoint: bool
    appointed: list[AppointedGovernor] = field(default_factory=list)
    available_to_appoint: list[GovernorInfo] = field(default_factory=list)

    omitted_promotions: int = 0
    omitted_appointments: int = 0

@dataclass
class PromotionOption:

    promotion_type: str
    name: str | None
    description: str | None
    index: int | None = None
    ui_candidate: bool | None = None
    current_candidate: bool | None = None
    has_promotion: bool | None = None
    can_select_now: bool | None = None


@dataclass
class UnitPromotionStatus:

    unit_id: int
    unit_index: int
    unit_type: str
    promotions: list[PromotionOption] | None = None
    xp: float | None = None
    xp_needed: float | None = None
    promotion_count: int | None = None
    status: str = "unknown"
    identity: dict | None = None
    can_offer_promotions: bool | None = None
    can_promote_now: bool | None = None
    ui_candidates: list[int] | None = None
    current_candidates: list[int] | None = None
    moves: float | None = None
    core_busy: bool | None = None
    unknown_fields: list[str] = field(default_factory=list)
    error: str | None = None


@dataclass
class CityStateInfo:

    player_id: int
    name: str
    city_state_type: str
    envoys_sent: int
    suzerain_id: int
    suzerain_name: str
    can_send_envoy: bool
    capital_city_id: int | None = None


@dataclass
class EnvoyStatus:

    tokens_available: int
    city_states: list[CityStateInfo] = field(default_factory=list)


@dataclass
class BeliefInfo:

    belief_type: str
    name: str
    description: str


@dataclass
class PantheonStatus:

    has_pantheon: bool
    current_belief: str | None
    current_belief_name: str | None
    faith_balance: float
    available_beliefs: list[BeliefInfo] = field(default_factory=list)


@dataclass
class UnitUpgradeInfo:

    unit_id: int
    current_type: str
    upgrade_type: str
    upgrade_name: str
    gold_cost: int
    can_upgrade: bool
    reason: str = ""


@dataclass
class DedicationChoice:

    index: int
    name: str
    normal_desc: str
    golden_desc: str
    dark_desc: str


@dataclass
class DedicationStatus:

    age_type: str
    era: int
    era_score: int
    dark_threshold: int
    golden_threshold: int
    selections_allowed: int
    active: list[str] = field(default_factory=list)
    choices: list[DedicationChoice] = field(default_factory=list)


@dataclass
class DistrictPlacement:

    x: int
    y: int
    adjacency: dict[str, float | None]
    total_adjacency: float | None
    terrain_desc: str


@dataclass
class WonderPlacement:

    x: int
    y: int
    terrain: str
    feature: str
    has_river: bool
    is_coastal: bool
    resource: str
    improvement: str
    displacement_score: (
        int
    )


@dataclass
class PurchasableTile:

    x: int
    y: int
    cost: float | None
    terrain: str
    resource: str | None
    resource_class: str | None

    balance: float | None = None
    can_purchase: bool | None = None
    reason: str = "OBSERVATION_UNAVAILABLE"

@dataclass
class StaticMapTile:

    terrain: int
    feature: int
    hills: bool
    river: bool
    coastal: bool
    resource: int


@dataclass
class StaticMapDump:

    grid_w: int
    grid_h: int
    tiles: list[StaticMapTile]
    initial_owners: list[int]
    initial_routes: list[int]
    initial_cities: list[tuple[int, int, int, int, str]]
    players: list[tuple[int, str, str | None]]


@dataclass
class OwnershipDelta:

    owner_changes: list[tuple[int, int]]
    road_changes: list[tuple[int, int]]
    cities: list[tuple[int, int, int, int, str]]


@dataclass
class GreatPersonInfo:

    class_name: str
    individual_name: str
    era_name: str
    cost: float | None
    claimant: str
    player_points: float | None
    ability: str = ""
    gold_cost: float | None = None
    faith_cost: float | None = None
    can_recruit: bool | None = None
    individual_id: int = 0
    can_patronize_gold: bool | None = None
    can_patronize_faith: bool | None = None
    gold_balance: float | None = None
    faith_balance: float | None = None
    class_type: str | None = None


@dataclass
class GreatPeopleReport:

    people: list[GreatPersonInfo]
    native_total: int | None = None
    matched: int | None = None
    shown: int = 0
    scan_complete: bool = False
    individual_id: int | None = None
    class_type: str | None = None
    errors: list[str] = field(default_factory=list)
    exhausted_count: int = 0
    exhausted_classes: list[str] = field(default_factory=list)

    @property
    def no_current_match(self) -> bool | None:
        return self.matched == 0 if self.scan_complete else None


@dataclass
class GPAdvisorCity:

    city_name: str
    city_id: int
    district_x: int
    district_y: int
    can_activate: bool | None
    distance: int
    city_yield: float | None = None
    slots_free: int = -1
    slots_total: int = -1


@dataclass
class GPAdvisorResult:

    gp_name: str
    gp_class: str
    target_district: str
    gp_x: int
    gp_y: int
    charges: int
    cities: list[GPAdvisorCity]
    cities_known: bool | None = None


@dataclass
class TradeDestination:

    city_name: str
    owner_name: str
    x: int
    y: int
    is_domestic: bool
    is_city_state: bool = False
    has_quest: bool = False
    has_trading_post: bool = False
    origin_yields: str = ""
    dest_yields: str = ""
    pressure_out: float = 0.0
    religion_out: str = ""
    pressure_in: float = 0.0
    religion_in: str = ""


@dataclass
class TraderInfo:

    unit_id: int
    x: int
    y: int
    has_moves: bool
    on_route: bool = False
    route_origin: str = ""
    route_dest: str = ""
    route_owner: str = ""
    is_domestic: bool = False
    origin_yields: str = ""
    dest_yields: str = ""
    pressure_out: float = 0.0
    religion_out: str = ""
    pressure_in: float = 0.0
    religion_in: str = ""
    has_quest: bool = False
    is_city_state: bool = False


@dataclass
class TradeRouteStatus:

    capacity: int
    active_count: int
    traders: list[TraderInfo] = field(default_factory=list)
    ghost_count: int = 0


@dataclass
class CongressResolution:

    resolution_type: str
    resolution_hash: int
    name: str
    target_kind: str
    effect_a: str
    effect_b: str
    possible_targets: list[str]
    is_passed: bool = False
    winner: int = -1
    chosen_thing: str = ""
    chosen_label: str = ""


@dataclass
class CongressProposal:

    sender_id: int | None
    sender_name: str
    target_id: int
    target_name: str
    proposal_type: int | None
    description: str
    proposal_key: str = ""
    category: str = ""
    category_name: str = ""
    proposal_blocker_type: str = ""
    type_name: str = ""
    name: str = ""
    emergency_type: str = ""
    disabled: bool = False
    eligible: bool = False
    can_upvote: bool = False
    can_downvote: bool = False
    voting_restriction: str = ""
    restriction_reason: str = ""
    max_votes: int = 0
    favor_costs: list[int] = field(default_factory=list)


@dataclass
class CongressVoteEvidence:
    stage: str
    kind: str
    key: str
    expected: tuple[int, int]
    observed: tuple[int, int] | None
    status: str


@dataclass
class CongressReviewFact:
    stage: str
    kind: str
    key: str
    status: str
    data: dict


@dataclass
class WorldCongressStatus:

    is_in_session: bool
    turns_until_next: int
    favor: int
    max_votes: int
    favor_costs: list[int]
    resolutions: list[CongressResolution]
    proposals: list[CongressProposal]
    native_stage: str = "UNKNOWN"
    local_request: str = "UNKNOWN"
    proposal_status: str = "UNKNOWN"
    proposal_error: str = ""
    vote_cost_status: str = "UNKNOWN"
    vote_allocation: str = ""
    vote_review: list[CongressVoteEvidence] = field(default_factory=list)
    review_facts: list[CongressReviewFact] = field(default_factory=list)


@dataclass
class GameOverStatus:
    is_game_over: bool
    is_defeat: bool
    winner_name: str
    winner_leader: str
    victory_type: str
    player_alive: bool


@dataclass
class ReligionBeliefOption:

    belief_class: str
    belief_type: str
    name: str
    description: str


@dataclass
class ReligionFoundingStatus:

    has_religion: bool
    religion_type: str | None
    religion_name: str | None
    pantheon_index: int
    faith_balance: float
    available_religions: list[tuple[str, str]] = field(
        default_factory=list
    )
    beliefs_by_class: dict[str, list[ReligionBeliefOption]] = field(
        default_factory=dict
    )


@dataclass
class CityReligionInfo:
    player_id: int
    civ_name: str
    city_name: str
    majority_religion: str
    population: int
    followers: dict[str, int]


@dataclass
class ReligionSummary:
    religion_name: str
    civs_with_majority: int
    total_majors: int


@dataclass
class ReligionStatus:
    cities: list[CityReligionInfo]
    summary: list[ReligionSummary]


@dataclass
class BuilderTask:
    priority: str
    x: int
    y: int
    improvement: str
    resource: str
    resource_class: str
    city_name: str
    nearest_builder_id: int = -1
    distance: int = 999
    eligibility_note: str = "NATIVE_ELIGIBILITY_UNCHECKED"


@dataclass
class BuilderInfo:
    unit_id: int
    unit_index: int
    x: int
    y: int
    charges: int
    moves: float
    ready: bool | None = None


@dataclass
class BuilderTaskReport:
    tasks: list[BuilderTask]
    builders: list[BuilderInfo]
    resource_visibility_known: bool | None = None
