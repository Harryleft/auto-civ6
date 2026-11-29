import asyncio
import json

import pytest

from civ_api import lua as lq
from civ_api import narrate_world_congress
from civ_api import decode_rows
from test_congress_proposals_lua import FAIR_KEY, ProposalConn


JSON_ROWS = [
    ["WC_COST_STATUS", "KNOWN"],
    ["WC_STATUS", True, 0, 25, 3, [2, 7, 15]],
    ["WC_RES", 13, "TEST", "Resolution", "YIELD", "Effect A", "Effect B", False, -1, "", ["0:YIELD_SCIENCE"], ""],
    ["WC_PROP", FAIR_KEY, "COMPETITION", "WC_EMERGENCY_WORLD_FAIR", 61, None, "NONE", -1,
     "Generic target -1", "World's Fair", "Competition description", "91", False, True, True, True, "", "",
     3, [2, 7, 15], "Competition", ""],
    ["WC_PROPOSAL_STATUS", "CHOICES"],
    ["WC_PROPOSAL_ERROR", ""],
]
NATIVE_RECEIPTS = [
    "WC_PHASE|true|STAGE1|67|NONE|TURNSEG_WORLDCONGRESS_1",
    "WC_ALLOCATION|STAGE1 cost=18; favor=7/25",
    "WC_BALLOT|token|STAGE1|resolution|13|1|3|1|3",
]


def json_lines(rows, suffix=()):
    payload = json.dumps({"schema_version": 1, "rows": rows}, separators=(",", ":"))
    return [f"WC_STATUS|{payload}", *suffix]


def test_json_world_congress_preserves_dto_allocation_review_and_narration():
    native = lq.parse_world_congress_response(json_lines(JSON_ROWS, NATIVE_RECEIPTS), vote_tokens={"token"})
    expected = lq.WorldCongressStatus(
        is_in_session=True, turns_until_next=0, favor=25, max_votes=3, favor_costs=[2, 7, 15],
        resolutions=[lq.CongressResolution(
            resolution_type="TEST", resolution_hash=13, name="Resolution", target_kind="YIELD",
            effect_a="Effect A", effect_b="Effect B", possible_targets=["0:YIELD_SCIENCE"],
        )],
        proposals=[lq.CongressProposal(
            proposal_key=FAIR_KEY, category="COMPETITION", type_name="WC_EMERGENCY_WORLD_FAIR",
            proposal_type=61, sender_id=None, sender_name="NONE", target_id=-1,
            target_name="Generic target -1", name="World's Fair", description="Competition description",
            emergency_type="91", eligible=True, can_upvote=True, can_downvote=True,
            max_votes=3, favor_costs=[2, 7, 15], category_name="Competition",
        )],
        native_stage="STAGE1", local_request="NONE", proposal_status="CHOICES", vote_cost_status="KNOWN",
        vote_allocation="STAGE1 cost=18; favor=7/25", vote_review=native.vote_review,
    )
    assert native == expected
    assert native.vote_allocation == "STAGE1 cost=18; favor=7/25"
    assert native.vote_review[0].status == "RECORDED"
    narration = narrate_world_congress(native)
    assert FAIR_KEY in narration and "World's Fair" in narration


def test_world_congress_lua51_emits_one_json_frame_and_independent_phase_protocol():
    lines = asyncio.run(ProposalConn().execute_write(lq.build_world_congress_query()))
    frames = [line for line in lines if line.startswith("WC_STATUS|{")]
    assert len(frames) == 1
    rows = decode_rows(frames, "WC_STATUS")
    assert {row[0] for row in rows} >= {"WC_STATUS", "WC_RES", "WC_PROP", "WC_PROPOSAL_STATUS"}
    assert any(line.startswith("WC_PHASE|true|STAGE1|67|NONE|") for line in lines)
    assert not any(line.startswith(("WC_RES|", "WC_PROP|", "WC_COST_STATUS|KNOWN")) for line in lines)
    status = lq.parse_world_congress_response(lines)
    assert status.proposals[0].proposal_key == FAIR_KEY
    assert status.proposals[0].favor_costs == [2, 7, 15]
    assert FAIR_KEY in narrate_world_congress(status)


def test_json_empty_and_malformed_proposals_keep_unknown_semantics():
    empty = json_lines([JSON_ROWS[0], JSON_ROWS[1], ["WC_PROPOSAL_STATUS", "EMPTY"], ["WC_PROPOSAL_ERROR", ""]])
    status = lq.parse_world_congress_response(empty)
    assert status.proposal_status == "EMPTY" and status.proposals == []
    malformed = lq.parse_world_congress_response(json_lines([JSON_ROWS[0], JSON_ROWS[1], ["WC_PROP", "truncated"]]))
    assert malformed.proposal_status == "UNKNOWN"
    assert malformed.proposal_error == "Malformed proposal row"
    with pytest.raises(ValueError, match="Expected one WC_STATUS JSON frame"):
        lq.parse_world_congress_response([*empty, *empty])
