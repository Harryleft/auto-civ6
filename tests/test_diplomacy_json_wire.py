import asyncio
import json

import pytest

from civ_api import (
    build_deal_options_query,
    build_diplomacy_query,
    build_diplomacy_session_query,
    parse_deal_options_response,
    parse_diplomacy_response,
    parse_diplomacy_sessions,
)
from test_alliance_eligibility import EligibleAllianceConn
from test_civilization_identity import IdentityConn
from test_diplomacy_context_lua import DiplomacyConn, incoming


def run(awaitable):
    return asyncio.run(awaitable)


def envelope(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))]


def test_public_diplomacy_query_emits_json_and_preserves_identity_and_unmet_scope():
    conn = IdentityConn()
    rows = run(conn.execute_write(build_diplomacy_query()))
    assert len(rows) == 1 and rows[0].startswith("DIPLOMACY_JSON|")
    first, variant, hidden = parse_diplomacy_response(rows)
    assert first.civilization_type == variant.civilization_type == "CIVILIZATION_EGYPT"
    assert variant.leader_type == "LEADER_CLEOPATRA_ALT"
    assert hidden.has_met is False and hidden.civilization_type is None
    assert "civ:3" not in list(conn.lua.globals().identity_reads.values())


def test_deal_options_query_emits_typed_booleans_and_preserves_economy_and_alliance():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    rows = run(conn.execute_write(build_deal_options_query(2)))
    assert len(rows) == 1 and rows[0].startswith("DEAL_OPTIONS_JSON|")
    options = parse_deal_options_response(rows)
    assert options.other_player_id == 2 and options.other_civ_name == "Brazil"
    assert options.our_gold == options.their_gold == 100
    assert options.our_gpt == options.their_gpt == 9
    assert options.alliance_eligible is True and options.has_open_borders is False


def test_session_query_emits_json_and_keeps_dialogue_buttons_and_war_flag():
    conn = DiplomacyConn()
    rows = run(conn.execute_write(build_diplomacy_session_query()))
    assert len(rows) == 2 and rows[0] == "CONTEXT_COMPLETE"
    assert rows[1].startswith("DIPLOMACY_SESSION_JSON|")
    context = parse_diplomacy_sessions(rows)
    assert context.status == "DIALOGUE" and context.reason == "CURRENT_DIALOGUE_VIEW"
    session = context.sessions[0]
    assert session.session_id == 71 and session.other_player_id == 1
    assert session.dialogue_text == "May we establish an embassy?"
    assert session.buttons == "Welcome" and session.is_at_war is False
    assert session.choice_status == "UNKNOWN" and session.choice_keys == []


def test_incoming_session_json_preserves_pending_deal_items():
    conn = DiplomacyConn()
    incoming(conn)
    context = parse_diplomacy_sessions(run(conn.execute_write(build_diplomacy_session_query())))
    assert context.status == "INCOMING"
    item = context.deals[0].items_from_them[0]
    assert item.item_type == "GREAT_WORK" and item.name == "Great Work"
    assert item.from_player_id == 1 and item.is_from_us is False
    assert context.sessions[0].deal_summary == "They offer: Great Work x1"


def test_json_identity_conflicts_and_malformed_session_rows_keep_error_reasons():
    rows = envelope("DIPLOMACY_JSON", [
        ["CIV", 1, "Egypt", "Cleopatra", True, False, "NEUTRAL", 0, 1, False, False, False, False],
        ["IDENTITY", 1, "CIVILIZATION_EGYPT", "LEADER_CLEOPATRA"],
        ["IDENTITY", 1, "CIVILIZATION_EGYPT", "LEADER_CLEOPATRA_ALT"],
    ])
    rival, = parse_diplomacy_response(rows)
    assert rival.civilization_type is None and rival.leader_type is None
    incomplete = envelope("DIPLOMACY_SESSION_JSON", [["CONTEXT", "NONE", "NO_OPEN_SESSION"]])
    assert parse_diplomacy_sessions(incomplete).reason == "INCOMPLETE_RESPONSE"
    malformed = envelope("DIPLOMACY_SESSION_JSON", [
        ["CONTEXT", "INCOMING", "CURRENT_INCOMING_VIEW"], ["ITEM", 1], ["CONTEXT_COMPLETE"],
    ])
    assert parse_diplomacy_sessions(malformed).reason == "MALFORMED_RESPONSE"


@pytest.mark.parametrize("payload", [
    '{"schema_version":1,"rows":[],"rows":[]}',
    '{"schema_version":1,"rows":[NaN]}',
    '{"schema_version":1,"rows":{}}',
])
def test_malformed_session_json_is_incomplete_not_an_absent_session(payload):
    context = parse_diplomacy_sessions(["DIPLOMACY_SESSION_JSON|" + payload])
    assert context.status == "UNKNOWN" and context.reason == "INCOMPLETE_RESPONSE"
    assert context.sessions == context.deals == []
