"""Counterexamples at the native receipt and auxiliary file boundaries."""

import asyncio
import json
from pathlib import Path
import runpy
import struct
import sys

import pytest

from civ_api import checkpoints, diplomacy, game_launcher, game_lifecycle as lifecycle
from civ_api import GameState
from civ_api import envoys
from test_congress_confirmation import PLAN, setup
from test_congress_hotseat import hotseat_connection
from test_game_lifecycle import FakeConn, menu_conn


@pytest.mark.parametrize("fault", ["mixed_refusal", "impossible_finish"])
def test_congress_only_retires_a_consistent_original_plan(fault):
    conn, state, _ = setup()
    execute = conn.execute_write

    async def corrupt(code):
        rows = await execute(code)
        if fault == "mixed_refusal" and any(row.startswith("OK:WC_") for row in rows):
            return rows + ["ERR:WC_PAUSED|contradictory report"]
        if fault == "impossible_finish":
            return [row.replace("|CONTINUE_REQUESTED|", "|FINISHED|") for row in rows]
        return rows

    conn.execute_write = corrupt
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes(PLAN))
    assert state.congress_pending
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes(PLAN))
    assert len(conn.operations) == 2 and conn.actions == ["continue"]


@pytest.mark.parametrize("field", ["token", "from", "to", "turn"])
def test_hotseat_handoff_must_match_original_receipt(field):
    conn = hotseat_connection()
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.queue_wc_votes([]))
    execute = conn.execute_write

    async def corrupt(code):
        rows = await execute(code)
        return ["|".join(part if not part.startswith(field + ":") else f"{field}:999"
                         for part in row.split("|")) if row.startswith("HS_HANDOFF|") else row for row in rows]

    conn.execute_write = corrupt
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.confirm_hotseat_congress_handoff())
    assert state.congress_pending and conn.actions == ["continue"]


def test_diplomatic_response_cannot_replay_on_a_conflicting_refusal(monkeypatch):
    owner = diplomacy.DiplomacyProgress()
    calls = []

    async def choices(*args):
        return [diplomacy.lq.DiplomacyChoice("CHOICE_GOODBYE", "Goodbye")], 1

    class Connection:
        async def execute_in_named_state(self, context, code):
            if "DIPLO_RESPONSE|REQUESTED" in code:
                calls.append(code)
                return ["DIPLO_RESPONSE|REQUESTED", "DIPLO_RESPONSE|NOT_SUBMITTED|STATEMENT_CHANGED"]
            return ["DIPLO_RESPONSE|UNKNOWN"]

    monkeypatch.setattr(owner, "choices", choices)
    monkeypatch.setattr(diplomacy, "RESPONSE_CONFIRM_SECONDS", 0)
    for _ in range(2):
        assert "OUTCOME_UNKNOWN" in asyncio.run(owner.respond(Connection(), 7, 1, "GOODBYE"))
        assert owner.pending
    assert len(calls) == 1


def test_conflicting_save_completion_does_not_certify_a_new_file(tmp_path, monkeypatch):
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", tmp_path)
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "registry")
    monkeypatch.setattr(checkpoints, "_completed", {})
    monkeypatch.setattr(lifecycle, "SAVE_CONFIRM_TIMEOUT", 0.05)
    monkeypatch.setattr(lifecycle, "SAVE_POLL_INTERVAL", 0.001)
    saved = tmp_path / "fresh.Civ6Save"

    class ContradictoryCompletion(FakeConn):
        async def execute_write(self, lua, timeout=5.0):
            if "MCP_SAVE_COMPLETION_STATUS" in lua:
                return ["MCP_SAVE_COMPLETE|true", "MCP_SAVE_COMPLETE|false"]
            return await super().execute_write(lua, timeout)

    def native_save(lua):
        saved.write_bytes(b"fresh bytes")
        return ["MCP_SAVE|true"]

    conn = ContradictoryCompletion(on_write=native_save)
    result = asyncio.run(lifecycle.save_game_result(conn, "fresh"))
    assert result.status == "unknown"
    assert sum("Network.SaveGame" in lua for lua in conn.writes) == 1
    assert saved.read_bytes() == b"fresh bytes" and not checkpoints._completed


def test_non_decimal_envoy_count_is_not_evidence():
    rows = ["ENVOY_CONFIRMED|original|0|3|2|1|5|²", "ENVOY_WITNESS|original|0|3|2|5"]
    assert envoys.parse_envoy_confirmation(rows, "original", 0, 3, (2, 5, "CIVILIZATION_TEST")) is None


def test_log_split_preserves_order_and_existing_files_after_invalid_rows(tmp_path, monkeypatch):
    central = tmp_path / "game_log.jsonl"
    first = '  {"session":"a", "value":1} '
    second = json.dumps({"session": "a", "value": 2})
    original = f'{first}\n[]\n{{"session":["a"]}}\n{{"session":"b/x"}}\n{second}\n{{"session":"b"}}\n'
    central.write_text(original, encoding="utf-8")
    existing = tmp_path / "game_log_b.jsonl"
    existing.write_text("existing\n", encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "scripts/split_game_log.py"
    main = runpy.run_path(str(script))["main"]
    monkeypatch.setitem(main.__globals__, "CENTRAL_LOG", central)
    monkeypatch.setitem(main.__globals__, "LOG_DIR", tmp_path)
    main()
    assert central.read_text(encoding="utf-8") == original
    assert existing.read_text(encoding="utf-8") == "existing\n"
    assert (tmp_path / "game_log_a.jsonl").read_text(encoding="utf-8") == f"{first}\n{second}\n"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["game_log.jsonl", "game_log_a.jsonl", "game_log_b.jsonl"]


@pytest.fixture
def sparse_timelines():
    script = Path(__file__).resolve().parents[1] / "scripts/parse_save.py"
    module = runpy.run_path(str(script))
    entry = module["TimelineEntry"]
    player = module["PlayerTimelines"](1, "Sumeria", {
        "Score": [entry(8, 80), entry(10, 100)],
        "Gold": [entry(7, 70), entry(10, 25), entry(12, 120)],
    })
    return module, module["SaveMetadata"](filename="snapshot"), player


def test_timeline_scan_finds_small_records_and_rejects_declared_overrun(sparse_timelines):
    module, _, _ = sparse_timelines
    start = struct.pack("<I", 5) + b"Score" + struct.pack("<III", 3, 0, 1)
    record = struct.pack("<Ii", 241, -5)
    assert module["find_timeline_blocks"](start + record, "Score") == [4]
    assert module["find_timeline_blocks"](start + record[:-1], "Score", 4) == []
    entry, = module["read_timeline"](start + record, 4, 5)
    assert (entry.turn, entry.value) == (241, -5)


def test_save_timeline_rejects_conflicting_observations_of_one_turn(sparse_timelines):
    module, metadata, player = sparse_timelines
    player.timelines["Gold"].append(module["TimelineEntry"](10, 99))
    with pytest.raises(ValueError, match="Conflicting"):
        module["timelines_to_diary_rows"]([player], metadata)


def test_sparse_csv_honors_raw_field_names(tmp_path, monkeypatch, sparse_timelines):
    module, metadata, player = sparse_timelines
    source, output = tmp_path / "input.Civ6Save", tmp_path / "result.csv"
    source.touch()
    main = module["main"]
    monkeypatch.setitem(main.__globals__, "parse_save", lambda _: (metadata, [player]))
    monkeypatch.setattr(sys, "argv", ["parse_save.py", str(source), "--csv", "--raw", "-o", str(output)])
    main()
    columns = output.read_text(encoding="utf-8").splitlines()[0].split(",")
    assert "Score" in columns and "Gold" in columns and "turn" in columns
    assert "score" not in columns and "gold" not in columns


def test_save_parser_cannot_overwrite_the_input_via_an_equal_inode(tmp_path, monkeypatch, sparse_timelines):
    module, _, _ = sparse_timelines
    source, alias = tmp_path / "input.Civ6Save", tmp_path / "alias.csv"
    source.write_bytes(b"original save")
    alias.hardlink_to(source)
    monkeypatch.setattr(sys, "argv", ["parse_save.py", str(source), "-o", str(alias)])
    with pytest.raises(SystemExit) as error:
        module["main"]()
    assert error.value.code == 2
    assert source.read_bytes() == alias.read_bytes() == b"original save"
