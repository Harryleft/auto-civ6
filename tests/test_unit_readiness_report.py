"""Readiness is an observed fact, never inferred from MP or a command hint."""
from test_units_json_wire import frame, unit_row


def test_decision_context_retains_readiness_in_brief_and_structured_views():
    from test_decision_context import read as decision_read, response

    row = unit_row(False)
    rows = response({"units": frame([row])})
    structured, _, conn = decision_read(rows, view="structured")
    assert len(conn.calls) == 1 and structured["status"] == "ready"
    assert structured["sections"]["units"]["data"][0]["ready_to_move"] is False
    brief, _, _ = decision_read(rows)
    assert "[ready:false]" in brief["sections"]["units"]["data"]
