"""Unregistered checkpoint names must explain themselves.

The live run could not recover from the native T60 autosave because only
CLI-registered checkpoints carry verifiable identity. The refusal is correct;
the message must say so and list what is usable, instead of an opaque
"checkpoint completion and expected identity are unavailable".
"""

from __future__ import annotations

from civ_api import checkpoints, game_launcher


def prepare(monkeypatch, tmp_path):
    monkeypatch.setattr(checkpoints, "CHECKPOINT_DIR", tmp_path / "records")
    monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
    assert checkpoints.begin_baseline_run("benchmark_gold_tun_1") is None
    for name, payload, turn in (("run_t51", b"t51", 51), ("run_t60", b"t60", 60)):
        (tmp_path / f"{name}.Civ6Save").write_bytes(payload)
        checkpoints.mark_complete(name)
        assert checkpoints.record_checkpoint(name, ("sumeria", -1896272000), turn) is None


def test_native_autosave_name_is_never_registered(monkeypatch, tmp_path):
    prepare(monkeypatch, tmp_path)
    (tmp_path / "AutoSave_0100.Civ6Save").write_bytes(b"native autosave")

    assert checkpoints.expected_checkpoint("AutoSave_0100") is None
    assert "AutoSave_0100" not in checkpoints.registered_names()
