"""Current baseline-run ownership at the checkpoint and public loader seams."""
import importlib
import json

from civ_api import checkpoints, game_launcher


def test_old_record_for_other_world_cannot_be_used_as_current_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    (tmp_path / "result.Civ6Save").write_bytes(b"completed checkpoint")
    checkpoints.mark_complete("result")
    assert checkpoints.record_checkpoint("result", ("sumeria", 719665280), 21) is None
    record = next(p for p in checkpoints.CHECKPOINT_DIR.glob("*.json") if p.name != "current-run.json")
    original = json.loads(record.read_text())
    record.write_text(json.dumps(dict(original, seed=-1896272000)))
    assert checkpoints.verified_checkpoint("result") is None
    assert "result" not in checkpoints.registered_names()
    assert checkpoints.archived_checkpoint("result", original["run_id"], original["sha256"]) is None

    checkpoints.mark_complete("result")
    assert "OUTCOME_UNKNOWN" in checkpoints.record_checkpoint("result", ("sumeria", -1896272000), 21)


def test_starting_same_baseline_again_rejects_prior_run_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    (tmp_path / "result.Civ6Save").write_bytes(b"complete run A")
    assert checkpoints.begin_baseline_run() is None
    checkpoints.mark_complete("result")
    assert checkpoints.record_checkpoint("result", ("sumeria", 719665280), 21) is None
    assert checkpoints.expected_checkpoint("result") == ("sumeria", 719665280, 21)
    assert checkpoints.begin_baseline_run() is None
    assert checkpoints.expected_checkpoint("result") is None


def test_run_ownership_survives_in_memory_completion_loss(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    (tmp_path / "result.Civ6Save").write_bytes(b"completed checkpoint")
    checkpoints.mark_complete("result")
    assert checkpoints.record_checkpoint("result", ("sumeria", 719665280), 21) is None
    importlib.reload(checkpoints)
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    assert checkpoints.expected_checkpoint("result") == ("sumeria", 719665280, 21)


def test_run_marker_reads_legacy_hash_and_rejects_conflicting_identity(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path)
    assert checkpoints.begin_baseline_run() is None
    run = checkpoints.current_run()
    marker = tmp_path / "current-run.json"
    data = json.loads(marker.read_text())
    assert (data["civilization"], data["seed"]) == run.identity
    del data["civilization"], data["seed"]
    marker.write_text(json.dumps(data))
    assert checkpoints.current_run() == run
    data["civilization"], data["seed"] = run.civilization, run.seed + 1
    marker.write_text(json.dumps(data))
    assert checkpoints.current_run() is None


def test_deity_run_survives_restart_and_isolated_from_old_baseline(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run() is None
    (tmp_path / "old.Civ6Save").write_bytes(b"old run checkpoint")
    checkpoints.mark_complete("old")
    assert checkpoints.record_checkpoint("old", ("sumeria", 719665280), 21) is None
    assert checkpoints.begin_baseline_run("benchmark_gold_tun_1") is None
    assert checkpoints.expected_checkpoint("old") is None
    (tmp_path / "deity.Civ6Save").write_bytes(b"deity run checkpoint")
    checkpoints.mark_complete("deity")
    assert checkpoints.record_checkpoint("deity", ("sumeria", -1896272000), 2) is None
    importlib.reload(checkpoints)
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    assert checkpoints.expected_checkpoint("deity") == ("sumeria", -1896272000, 2)
    assert checkpoints.begin_baseline_run("benchmark_gold_tun_1") is None
    assert checkpoints.expected_checkpoint("deity") is None
    assert checkpoints.begin_baseline_run() is None
    assert checkpoints.expected_checkpoint("deity") is None
