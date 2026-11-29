import asyncio
import json

from civ_api import GameState
from civ_api import lua as lq
from civ_api import decode_rows
from test_governor_confirmation import GovernorConn
from test_policy_lua_execution import PolicyConn


def frame(prefix, rows):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"{prefix}|{payload}", lq.SENTINEL]


def test_policy_json_preserves_text_and_typed_unknown_eligibility():
    conn = PolicyConn()
    description = 'Culture | "quoted" \\ path\nnext\t☾'
    conn.lua.execute(
        f"GameInfo.Policies[2].Description={json.dumps(description, ensure_ascii=False)};"
        "culture.IsPolicyObsolete=nil;culture.CanSlotPolicy=nil"
    )
    lines = asyncio.run(conn.execute_write(lq.build_policies_query("POLICY_CIVIL_PRESTIGE")))
    rows = decode_rows(lines, "POLICY_JSON")
    available = next(row for row in rows if row[0] == "AVAIL")
    plan = next(row for row in rows if row[0] == "POLICY_PLAN")
    assert available[3] == description
    assert available[5:7] == [None, None]
    assert plan[1] is True and plan[3] is False

    status = lq.parse_policies_response(lines)
    candidate = status.available_policies[0]
    assert candidate.description == description
    assert candidate.obsolete is None and candidate.can_use_now is None
    assert candidate.reason == "OBSERVATION_UNAVAILABLE"
    assert status.policy_unlock_cost == 140
    assert status.can_change_now is True and status.changed_this_turn is False


def test_governor_json_preserves_text_and_typed_unknown_eligibility():
    conn = GovernorConn()
    description = 'Science | "quoted" \\ path\nnext\t☾'
    conn.lua.execute(
        "addGovernor(101);Players[0]:GetGovernors().CanEarnPromotion=nil;"
        f"GameInfo.GovernorPromotions[11].Description={json.dumps(description, ensure_ascii=False)}"
    )
    lines = asyncio.run(conn.execute_write(lq.build_governors_query()))
    rows = decode_rows(lines, "GOVERNOR_JSON")
    native_status = next(row for row in rows if row[0] == "STATUS")
    promotions = [row for row in rows if row[0] == "GOV_PROMO"]
    assert native_status[3] is True
    assert len(promotions) == 2
    assert promotions[0][4] == description
    assert all(row[7] is None for row in promotions)

    status = lq.parse_governors_response(lines)
    appointed = status.appointed[0]
    assert appointed.available_promotions[0].description == description
    assert all(item.can_earn is None for item in appointed.available_promotions)
    assert status.available_to_appoint[0].description == ""
    assert status.can_appoint is True


def test_typed_rows_keep_exact_optional_defaults():
    policy = lq.parse_policies_response(frame("POLICY_JSON", [
        ["AVAIL", "POLICY_TEST", "Name", "Description", "SLOT_WILDCARD", None, None, "OBSERVATION_UNAVAILABLE"],
    ]))
    candidate = policy.available_policies[0]
    assert candidate.obsolete is None and candidate.can_use_now is None
    assert candidate.reason == "OBSERVATION_UNAVAILABLE"

    governors = lq.parse_governors_response(frame("GOVERNOR_JSON", [
        ["APPOINTED", "GOVERNOR_TEST", "Name", "Title", -1, "Unassigned", False, 0],
        ["GOV_PROMO", "GOVERNOR_TEST", "PROMOTION_TEST", "Base", "Description", 0, 0],
        ["AVAILABLE", "GOVERNOR_TEST", "Name", "Title", "", None],
    ]))
    assert governors.appointed[0].turns_to_establish == 0
    promotion = governors.available_to_appoint[0]
    assert promotion.description == "" and promotion.can_appoint is None
    assert promotion.base_ability == "Base" and promotion.base_ability_desc == "Description"
    appointed_promotion = governors.appointed[0].available_promotions[0]
    assert (appointed_promotion.level, appointed_promotion.column) == (0, 0)
    assert appointed_promotion.can_earn is None
