"""Check the published originals offline, including all three historical manifest layouts."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "fixtures" / "saves"
verify = runpy.run_path(str(ROOT / "scripts" / "verify_bundled_saves.py"))["verify"]


def test_published_bundle_contains_each_tracked_partner_and_valid_original():
    # The runtime also trusts machine-local saves. Only published files belong in the bundle.
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "fixtures/saves/*.json", "fixtures/saves/*.Civ6Save"],
        cwd=ROOT,
    ).decode("utf-8").split("\0")
    files = {ROOT / name for name in tracked if name}
    assert files
    for file in files:
        assert file.is_file(), file
        assert file.with_suffix(".Civ6Save" if file.suffix == ".json" else ".json") in files
    assert verify(BUNDLE) == []


def copy_pair(target, name):
    manifest = target / f"{name}.json"
    save = target / f"{name}.Civ6Save"
    for file in (manifest, save):
        shutil.copyfile(BUNDLE / file.name, file)
    return manifest, save


def assert_diagnostic(tmp_path, name):
    errors = verify(tmp_path)
    assert any(name in error for error in errors), errors


@pytest.mark.parametrize("name,container,seed_container", [
    ("benchmark_gold_v2", None, None),
    ("benchmark_turn_1", "confirmed_game", "confirmed_game"),
    ("benchmark_gold_tun_1", "native_menu_metadata", "expected_configuration"),
])
@pytest.mark.parametrize("key,value", [
    ("turn", 2), ("turn", True), ("turn", 1.0),
    ("game_seed", 0), ("game_seed", None), ("civilization", "CIVILIZATION_SWEDEN"),
])
def test_real_layouts_bind_complete_identity_and_leave_files_unchanged(tmp_path, name, container, seed_container, key, value):
    manifest, save = copy_pair(tmp_path, name)
    before = (manifest.read_bytes(), save.read_bytes())
    assert verify(tmp_path) == []
    assert (manifest.read_bytes(), save.read_bytes()) == before
    data = json.loads(before[0])
    location = seed_container if key == "game_seed" else container
    fields = data if location is None else data[location]
    fields[key] = value
    manifest.write_text(json.dumps(data), encoding="utf-8")
    changed = manifest.read_bytes()
    assert_diagnostic(tmp_path, manifest.name)
    assert (manifest.read_bytes(), save.read_bytes()) == (changed, before[1])


@pytest.mark.parametrize("change", [
    "corrupt", "self_consistent", "size", "file", "name", "unknown",
    "missing_manifest", "missing_save", "invalid_json", "non_object", "readback",
])
def test_rejects_broken_pair(tmp_path, change):
    manifest, save = copy_pair(tmp_path, "benchmark_gold_v2")
    data = json.loads(manifest.read_bytes())
    if change in ("corrupt", "self_consistent"):
        raw = bytearray(save.read_bytes())
        raw[-1] ^= 1
        save.write_bytes(raw)
        if change == "self_consistent":
            data["sha256"] = hashlib.sha256(raw).hexdigest()
    elif change == "size":
        data["size_bytes"] += 1
    elif change == "file":
        data["file"] = "../" + save.name
    elif change == "name":
        data["save_name"] = save.stem.upper()
    elif change == "unknown":
        manifest = manifest.rename(tmp_path / "unregistered.json")
        save = save.rename(tmp_path / "unregistered.Civ6Save")
        data.update(file=save.name, save_name=save.stem)
    elif change == "readback":
        data["verification"]["loaded_turn"] = True
    elif change == "non_object":
        data = []
    manifest.write_text("{" if change == "invalid_json" else json.dumps(data), encoding="utf-8")
    if change == "missing_manifest":
        manifest.unlink()
    elif change == "missing_save":
        save.unlink()
    assert_diagnostic(tmp_path, save.name if change == "missing_save" else manifest.name)


def test_empty_bundle_is_a_failure(tmp_path):
    assert_diagnostic(tmp_path, str(tmp_path))


def test_trust_follows_runtime_registration_not_copied_manifest(tmp_path, monkeypatch):
    from civ_api import checkpoints

    manifest, save = copy_pair(tmp_path, "benchmark_turn_1")
    name = "another_registered_original"
    renamed = tmp_path / (name + ".json")
    save.rename(tmp_path / (name + ".Civ6Save"))
    data = json.loads(manifest.read_bytes())
    data.update(save_name=name, file=name + ".Civ6Save")
    manifest.unlink()
    renamed.write_text(json.dumps(data), encoding="utf-8")
    assert_diagnostic(tmp_path, name)
    original = checkpoints._BASELINES["benchmark_turn_1"]
    monkeypatch.setitem(checkpoints._BASELINES, name, original)
    assert verify(tmp_path) == []
    monkeypatch.setitem(checkpoints._BASELINES, name, ("0" * 64, original[1]))
    assert_diagnostic(tmp_path, name)
