"""Lost write RPCs use exact journal identity and retain independently verifiable results."""

import json

import pytest

from civ_mcp.runtime_journal import RuntimeJournal
from test_debug_cli import run_fake


def test_city_list_recovers_production_without_a_native_crash_probe(tmp_path):
    status, _, events, engine, evidence = run_fake(
        tmp_path, "city set-production 65536 UNIT UNIT_SCOUT\npending\ncity list\npending\nquit\n",
        scenario="production-receipt", drop_reply="set_city_production")
    assert status == "PASS" and engine["submissions"] == 2  # One production and one city list.
    original, = next(e["runtime"]["pending_requests"] for e in events if e["event"] == "pending")
    proof = json.loads((evidence.path / "transport-recovered.json").read_text())
    row, = proof["runtime_receipt"]["requests"]
    confirmation = proof["runtime_receipt"]["outcome"]["data"]["action_confirmation"]
    assert proof["lost_write"]["client_request_id"] == row["client_request_id"] == original["client_request_id"]
    assert confirmation["data"]["request_id"] == row["action_request_id"] == original["request_id"]
    assert confirmation["status"] == "confirmed"


def test_lost_native_refusal_is_delivered_without_a_purchase(tmp_path):
    status, _, _, engine, evidence = run_fake(
        tmp_path, "city buy-tile 65537 44 10\npending\nquit\n",
        scenario="purchase-confirm", drop_reply="purchase_tile")
    assert status == "PASS" and engine["purchases"] == 0
    proof = json.loads((evidence.path / "transport-recovered.json").read_text())
    assert proof["runtime_receipt"]["outcome"]["status"] == "not_submitted"


@pytest.mark.parametrize("wrong_action", [False, True])
def test_lost_purchase_confirmation_uses_original_native_id(tmp_path, wrong_action):
    def corrupt(_, receipt):
        receipt["outcome"]["data"]["request_id"] = "previous-action"

    command = "city buy-tile 65537 11 10 --execute\n"
    status, _, _, engine, evidence = run_fake(
        tmp_path, command * 2 + "pending\nquit\nquit --abandon\n", scenario="purchase-confirm",
        drop_reply="purchase_tile", drop_occurrence=2, corrupt_delivery=corrupt if wrong_action else None)
    assert engine["purchases"] == 1
    saved = evidence.path / "transport-recovered.json"
    if wrong_action:
        assert status == "BLOCKED" and not saved.exists()
        assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    else:
        proof = json.loads(saved.read_text())
        row, = proof["runtime_receipt"]["requests"]
        assert proof["lost_write"]["client_request_id"] != row["client_request_id"]
        assert row["confirmation_client_request_ids"] == [proof["lost_write"]["client_request_id"]]
        assert proof["runtime_receipt"]["outcome"]["data"]["request_id"] == row["action_request_id"]
        assert status == "PASS"


def test_proof_write_failure_keeps_durable_delivery_and_blocks_new_gameplay(tmp_path, monkeypatch):
    from civ_mcp.devtools.evidence import Evidence

    write = Evidence.json
    def fail(self, name, value):
        if name == "transport-recovered":
            raise OSError("evidence disk full")
        return write(self, name, value)

    monkeypatch.setattr(Evidence, "json", fail)
    status, _, events, engine, _ = run_fake(
        tmp_path, "unit attack 2 12 20\nunit list\npending\nunit skip 2\nquit --abandon\n",
        scenario="attack-receipt", drop_reply="unit_action")
    assert status == "BLOCKED" and engine["attack_writes"] == 1
    assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    assert {e.get("code") for e in events} >= {"EVIDENCE_UNAVAILABLE", "TRANSPORT_UNRESOLVED"}


@pytest.mark.parametrize(("scenario", "confirmation", "ack_fault"), [
    ("attack-immediate", "pending\n", None),
    ("attack-receipt", "unit list\npending\n", None),
    ("attack-receipt", "unit list\npending --ack 1\n", None),
    ("attack-receipt", "unit list\npending\npending\n", "before"),
    ("attack-receipt", "unit list\npending\npending\n", "after"),
])
def test_exact_lost_write_is_delivered_once_and_the_session_can_continue(tmp_path, scenario, confirmation, ack_fault):
    commands = ("unit attack 2 12 20 --execute\n" + confirmation +
                "pending\ncity set-production 65536 UNIT UNIT_SCOUT --execute\nquit\n")
    status, state, events, engine, evidence = run_fake(
        tmp_path, commands, scenario=scenario, drop_reply="unit_action", ack_fault=ack_fault)
    proof = json.loads((evidence.path / "transport-recovered.json").read_text())
    receipt = proof["runtime_receipt"]
    original, = receipt["requests"]
    assert original["client_request_id"] == proof["lost_write"]["client_request_id"]
    assert engine["attack_writes"] == 1
    assert original["session_id"] == state["runtime"]["session_id"]
    if scenario == "attack-immediate":
        assert receipt["tool"] == "unit_action" and receipt["outcome"]["status"] == "confirmed"
    else:
        observed = receipt["outcome"]["data"]["action_confirmation"]
        assert receipt["tool"] == "get_units" and observed["status"] == "confirmed"
        assert original["action_request_id"] == observed["data"]["request_id"]
    production, = [e for e in events if e["event"] == "tool_result" and e["tool"] == "set_city_production"]
    assert production["disposition"]["status"] == "confirmed"
    assert not any(e.get("code") in {"TRANSPORT_UNRESOLVED", "PENDING_ON_EXIT"} for e in events)
    if ack_fault:
        assert sum(e.get("code") == "RUNTIME_ACK_FAILED" for e in events) == 1
    assert status == "PASS" and state["exit_reason"] == "quit" and not state["context_lost"]


@pytest.mark.parametrize("fault", ["old-token", "different-session", "changed-runtime", "wrong-action", "unknown-action",
                                    "duplicate-original", "other-tool", "missing-outcome", "wrong-receipt-id"])
def test_unrelated_or_inconclusive_receipt_cannot_release_or_ack_a_write(tmp_path, fault):
    def corrupt(runtime, receipt):
        row, = receipt["requests"]
        if fault == "old-token":
            row["client_request_id"] = "0" * 32
        elif fault == "different-session":
            row["session_id"] = "old-runtime"
        elif fault == "changed-runtime":
            runtime["session_id"] = "new-runtime"
        elif fault == "wrong-action":
            row["action_request_id"] = "old-attack"
        elif fault == "unknown-action":
            receipt["outcome"]["data"]["action_confirmation"]["status"] = "unknown"
        elif fault == "duplicate-original":
            receipt["requests"].append(row)
        elif fault == "other-tool":
            row["tool"] = "spy_action"
        elif fault == "missing-outcome":
            receipt["outcome"] = None
        elif fault == "wrong-receipt-id":
            receipt["journal_id"] += 1

    status, state, events, engine, evidence = run_fake(
        tmp_path, "unit attack 2 12 20\nunit list\npending\nunit skip 2\nquit\nquit --abandon\n",
        scenario="attack-receipt", drop_reply="unit_action", corrupt_delivery=corrupt)
    assert status == "BLOCKED" and state["context_lost"] and engine["attack_writes"] == 1
    assert not (evidence.path / "transport-recovered.json").exists()
    assert RuntimeJournal(tmp_path / "runtime-journal").delivery() is not None
    assert any(e.get("code") == "TRANSPORT_UNRESOLVED" for e in events)
    assert not any(e["event"] == "tool_started" and e["arguments"].get("action") == "skip" for e in events)
