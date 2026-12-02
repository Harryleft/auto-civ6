import json

import pytest

from civ_api import (
    parse_diplomacy_response,
    parse_diplomacy_sessions,
)


def envelope(prefix, rows):
    return [prefix + "|" + json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))]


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
