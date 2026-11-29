"""Property-based tests for city queries, purchase facts, religion defense UTF-8, and spread preflight.

Bug families covered:
- Shared JSON observation parser preserves cities/plots/data payload isolation and rejects non-finite / bad schema (Q1, 907e25bb)
- Lua 5.1 queryWorldKnown / queryWorldStable rejects unknown or mid-query-mutated world identity (Q1)
- Gold vs faith purchase currency eligibility & cost gating before CanStartCommand (495949de)
- Tile purchase quote three-valued eligibility and insufficient gold refusal (d1bc0497)
- Religion defense wire() preserves arbitrary UTF-8 names across locales while sanitizing pipe/control chars (52177ec0)
- Spread followers preflight parser enforces exact token/unit/owner/nonnegative integers (4bbf6d72, f3aceb28)
"""
from __future__ import annotations

import json

from hypothesis import given, settings, strategies as st
from lupa.lua51 import LuaRuntime
import pytest

from civ_api import purchase_facts, query_support, religion_defense, spread_followers, tile_facts


@given(
    payload_spec=st.sampled_from([("cities", list), ("plots", list), ("data", dict)]),
    status=st.sampled_from(["ready", "partial", "unknown", "bad_status"]),
    schema_version=st.sampled_from([1, True, 1.0, 2, "1", None]),
    payload_val=st.sampled_from([None, [], [1, 2], {}, {"a": 1}, "wrong"]),
    error_val=st.sampled_from([None, "", "World changed"]),
    row_count=st.sampled_from([0, 1, 2]),
)
@settings(max_examples=200, deadline=None)
def test_parse_json_observation_isolates_payload_shapes_and_unknown_contract(
    payload_spec, status, schema_version, payload_val, error_val, row_count
):
    """parse_json_observation returns unknown on 0 or >1 rows, and strictly enforces schema_version===1 and payload type."""
    payload_key, payload_type = payload_spec
    doc = {
        "schema_version": schema_version,
        "status": status,
        "identity": {"civilization": "CIVILIZATION_SUMERIA", "seed": 42, "player_id": 0, "turn": 5},
        "unknown_fields": [],
        payload_key: payload_val,
    }
    if error_val is not None:
        doc["error"] = error_val
    row = "PUBLIC_REPORT|" + json.dumps(doc)
    rows = [row] * row_count

    if row_count != 1:
        res = query_support.parse_json_observation(rows, payload_key=payload_key, payload_type=payload_type)
        assert res["status"] == "unknown"
        assert res[payload_key] is None
        return

    valid_header = type(schema_version) is int and schema_version == 1 and status in ("ready", "partial", "unknown")
    valid_body = (
        (payload_val is None and isinstance(error_val, str) and bool(error_val))
        if status == "unknown"
        else isinstance(payload_val, payload_type)
    )
    if valid_header and valid_body:
        res = query_support.parse_json_observation(rows, payload_key=payload_key, payload_type=payload_type)
        assert res["status"] == status
        assert res[payload_key] == payload_val
    else:
        with pytest.raises(ValueError):
            query_support.parse_json_observation(rows, payload_key=payload_key, payload_type=payload_type)


@given(
    player=st.integers(min_value=-2, max_value=66),
    turn=st.integers(min_value=-2, max_value=200),
    seed=st.integers(min_value=-100000, max_value=100000),
    civ=st.sampled_from(["CIVILIZATION_SUMERIA", "CIVILIZATION_CHINA", "INVALID", ""]),
    mutate_turn=st.booleans(),
)
@settings(max_examples=100, deadline=None)
def test_lua_query_world_stable_checks_validity_and_end_to_end_equality(player, turn, seed, civ, mutate_turn):
    """In real Lua 5.1, queryWorldStable() holds iff initial identity is valid and unchanged at final check."""
    lua = LuaRuntime()
    g = lua.globals()
    g._p, g._t, g._s, g._c = player, turn, seed, civ
    lua.execute(
        """
        Game = { GetLocalPlayer = function() return _p end, GetCurrentGameTurn = function() return _t end }
        GameConfiguration = { GetValue = function() return _s end }
        PlayerConfigurations = setmetatable({}, {
            __index = function() return { GetCivilizationTypeName = function() return _c end } end,
        })
        Players = {}
        PlayersVisibility = {}
        """
    )
    stable_fn = lua.execute(query_support.json_query_header() + "return queryWorldStable")
    if mutate_turn:
        g._t = turn + 1
    valid_init = (0 <= player <= 63) and (turn >= 0) and civ.startswith("CIVILIZATION_")
    assert stable_fn() is (valid_init and not mutate_turn)


@given(
    currency=st.sampled_from(["YIELD_GOLD", "YIELD_FAITH"]),
    item_yield=st.sampled_from(["YIELD_GOLD", "YIELD_FAITH", "NONE"]),
    faith_enabled=st.booleans(),
    native_visible=st.booleans(),
    native_allowed=st.booleans(),
    cost=st.integers(min_value=10, max_value=500),
    balance=st.integers(min_value=0, max_value=600),
    already_present=st.booleans(),
    kind=st.sampled_from(["UNIT", "BUILDING"]),
)
@settings(max_examples=120, deadline=None)
def test_lua_purchase_facts_gates_currency_before_can_start_and_enforces_balance(
    currency, item_yield, faith_enabled, native_visible, native_allowed, cost, balance, already_present, kind
):
    """In real Lua 5.1, purchaseFacts filters unsupported currency before CanStartCommand and enforces balance & presence."""
    lua = LuaRuntime()
    g = lua.globals()
    g._faith_enabled = faith_enabled
    g._visible = native_visible
    g._allowed = native_allowed
    g._cost = cost
    g._balance = balance
    g._present = already_present
    g._can_start_calls = 0
    lua.execute(
        """
        GameInfo = {
            Yields = { YIELD_GOLD = { Index = 0 }, YIELD_FAITH = { Index = 5 } },
            Unit_BuildingPrereqs = function() return function() return nil end end,
            Buildings = {},
        }
        CityCommandTypes = { PARAM_YIELD_TYPE = 1, PARAM_UNIT_TYPE = 2, PARAM_MILITARY_FORMATION_TYPE = 3, PARAM_BUILDING_TYPE = 4, PURCHASE = 9 }
        MilitaryFormationTypes = { STANDARD_MILITARY_FORMATION = 0 }
        CityManager = {
            CanStartCommand = function(_, _, loose)
                _can_start_calls = _can_start_calls + 1
                return loose and _visible or _allowed
            end,
        }
        Players = {
            [0] = {
                GetTreasury = function() return { GetGoldBalance = function() return _balance end } end,
                GetReligion = function() return { GetFaithBalance = function() return _balance end } end,
            },
        }
        _city = {
            GetOwner = function() return 0 end,
            GetGold = function()
                return {
                    IsUnitFaithPurchaseEnabled = function() return _faith_enabled end,
                    IsBuildingFaithPurchaseEnabled = function() return _faith_enabled end,
                    GetPurchaseCost = function() return _cost end,
                }
            end,
            GetBuildings = function() return { HasBuilding = function() return _present end } end,
        }
        """
    )
    fn = lua.execute(purchase_facts.LUA_PURCHASE_FACTS + "return purchaseFacts")
    item = lua.table(Hash=77, Index=3, PurchaseYield=item_yield, UnitType="UNIT_WARRIOR")
    q = fn(g._city, kind, item, currency, True)

    currency_ok = (item_yield == currency) if (currency == "YIELD_GOLD" or item_yield == currency) else faith_enabled
    if not currency_ok:
        assert g._can_start_calls == 0
        assert q.can_purchase is False
        assert q.cost is None
    else:
        assert g._can_start_calls == 2
        if not native_visible and not native_allowed:
            assert q.cost is None
        else:
            assert q.cost == cost
        if (q.cost is not None and balance < cost) or (kind == "BUILDING" and already_present):
            assert q.can_purchase is False
        else:
            assert q.can_purchase is native_allowed


@given(
    cost=st.one_of(st.none(), st.integers(min_value=-5, max_value=500)),
    balance=st.one_of(st.none(), st.integers(min_value=-5, max_value=500)),
    eligible=st.one_of(st.none(), st.booleans()),
)
@settings(max_examples=100, deadline=None)
def test_lua_tile_purchase_quote_three_valued_eligibility(cost, balance, eligible):
    """In real Lua 5.1, tilePurchaseQuote distinguishes INSUFFICIENT_GOLD, NATIVE_INELIGIBLE, ELIGIBLE, and OBSERVATION_UNAVAILABLE."""
    lua = LuaRuntime()
    g = lua.globals()
    g._cost, g._bal, g._elig = cost, balance, eligible
    lua.execute(
        """
        CityCommandTypes = { PARAM_PLOT_PURCHASE = 1, PARAM_X = 2, PARAM_Y = 3, PURCHASE = 9 }
        CityManager = { CanStartCommand = function() return _elig end }
        Players = { [0] = { GetTreasury = function() return { GetGoldBalance = function() return _bal end } end } }
        _city = { GetGold = function() return { GetPlotPurchaseCost = function() return _cost end } end }
        _plot = { GetX = function() return 4 end, GetY = function() return 5 end }
        """
    )
    fn = lua.execute(tile_facts.LUA_TILE_PURCHASE_FACTS + "return tilePurchaseQuote")
    out_cost, out_bal, allowed, reason = fn(g._city, 0, g._plot)

    vc = cost if (cost is not None and cost >= 0) else None
    vb = balance if (balance is not None and balance >= 0) else None
    assert out_cost == vc and out_bal == vb
    if vc is not None and vb is not None and vb < vc:
        assert allowed is False and reason == "INSUFFICIENT_GOLD"
    elif eligible is False:
        assert allowed is False and reason == "NATIVE_INELIGIBLE"
    elif eligible is True and vc is not None and vb is not None:
        assert allowed is True and reason == "ELIGIBLE"
    else:
        assert allowed is None and reason == "OBSERVATION_UNAVAILABLE"


@given(text=st.text(min_size=0, max_size=40))
@settings(max_examples=120, deadline=None)
def test_lua_religion_defense_wire_preserves_utf8_and_sanitizes_delimiters(text):
    """In real Lua 5.1, religion_defense wire() preserves arbitrary UTF-8 (CJK/accented/emoji) without corrupting continuation bytes."""
    # Filter lone surrogates which aren't valid UTF-8
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return
    lua = LuaRuntime()
    wire = lua.execute(religion_defense._READ + "return function(v) local s = wire(v); return s end")
    encoded = wire(text)
    assert "|" not in encoded
    expected = "".join(
        "/" if ch == "|" else (" " if (ord(ch) <= 31 or ord(ch) == 127) else ch)
        for ch in text
    )
    assert encoded == expected


@given(
    token=st.sampled_from(["tok1", "tok2"]),
    row_token=st.sampled_from(["tok1", "tok2"]),
    unit_id=st.integers(min_value=1, max_value=100000),
    owner=st.integers(min_value=0, max_value=63),
    nums=st.lists(st.integers(min_value=0, max_value=500), min_size=7, max_size=7),
    corrupt_num=st.booleans(),
    duplicate=st.booleans(),
)
@settings(max_examples=100, deadline=None)
def test_spread_followers_parse_preflight_requires_unique_bound_nonnegative_ints(
    token, row_token, unit_id, owner, nums, corrupt_num, duplicate
):
    """parse_preflight accepts only a unique row matching token, unit_id, owner, and 7 non-negative integer fields."""
    tail = [str(n) for n in nums]
    if corrupt_num:
        tail[3] = "-1"
    line = f"SPREAD_CORE_PREPARED|{row_token}|{unit_id}|{owner}|" + "|".join(tail)
    lines = [line, line] if duplicate else [line]
    parsed = spread_followers.parse_preflight(lines, unit_id, token, owner)
    if row_token == token and not corrupt_num and not duplicate:
        assert parsed == tuple(nums)
    else:
        assert parsed is None
