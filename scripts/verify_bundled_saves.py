"""Check bundled original saves against their manifests and the runtime trust registry."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))

from civ_mcp.checkpoints import registered_original


def _identity_claims(data: dict) -> Iterator[tuple[str, object, object, object]]:
    """Extract each supplied identity, including the independent native readback."""
    layouts = 0
    if "confirmed_game" in data:
        section = data["confirmed_game"]
        yield "confirmed_game", section["civilization"], section["game_seed"], section["turn"]
        layouts += 1
    if "native_menu_metadata" in data or "expected_configuration" in data:
        menu = data["native_menu_metadata"]
        yield "native_menu_metadata/expected_configuration", menu["civilization"], data["expected_configuration"]["game_seed"], menu["turn"]
        layouts += 1
    if any(key in data for key in ("civilization", "game_seed", "turn")):
        yield "manifest", data["civilization"], data["game_seed"], data["turn"]
        layouts += 1
    if not layouts:
        raise ValueError("missing original civilization, game_seed and turn")
    readback = data.get("verification", {})
    if not isinstance(readback, dict):
        raise ValueError("verification must be an object")
    if any(key in readback for key in ("loaded_civilization", "loaded_seed", "loaded_turn")):
        yield "verification", readback["loaded_civilization"], readback["loaded_seed"], readback["loaded_turn"]


def _check_pair(manifest: Path, save: Path) -> None:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    if data.get("save_name") != manifest.stem or data.get("file") != save.name:
        raise ValueError(f"expected save_name={manifest.stem!r} and file={save.name!r}")
    trusted = registered_original(manifest.stem)
    if trusted is None:
        raise ValueError(f"{save.name} is not a registered original")
    civilization, seed, turn = trusted.identity
    size = data.get("size_bytes")
    if type(size) is not int or size != save.stat().st_size:
        raise ValueError(f"size_bytes disagrees with {save.name}")
    with save.open("rb") as stream:
        actual_digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual_digest != data.get("sha256") or actual_digest != trusted.sha256:
        raise ValueError(f"sha256 of {save.name}, manifest and trusted original must match")
    for section, civ, actual_seed, actual_turn in _identity_claims(data):
        if civ not in (civilization, f"CIVILIZATION_{civilization.upper()}"):
            raise ValueError(f"{section} civilization disagrees with {civilization}")
        if type(actual_seed) is not int or actual_seed != seed:
            raise ValueError(f"{section} game seed disagrees with {seed}")
        if type(actual_turn) is not int or actual_turn != turn:
            raise ValueError(f"{section} starting turn disagrees with {turn}")


def verify(root: Path) -> list[str]:
    """Validate all pairs provided in a bundle or a nonempty subset."""
    try:
        entries = {entry.name: entry for entry in root.iterdir()
                   if entry.suffix.lower() in (".json", ".civ6save")}
    except OSError as exc:
        return [f"{root}: {exc}"]
    if not entries:
        return [f"{root}: no bundled .json or .Civ6Save files"]
    problems: list[str] = []
    for name, entry in sorted(entries.items()):
        if entry.suffix not in (".json", ".Civ6Save"):
            problems.append(f"{name}: expected .json or .Civ6Save extension")
    for stem in sorted({path.stem for path in entries.values()}):
        manifest = root / f"{stem}.json"
        save = root / f"{stem}.Civ6Save"
        pair_valid = True
        for path in (manifest, save):
            if path.name not in entries or path.is_symlink() or not path.is_file():
                problems.append(f"{path.name}: missing regular file with this exact spelling")
                pair_valid = False
        if pair_valid:
            try:
                _check_pair(manifest, save)
            except (OSError, TypeError, ValueError, KeyError) as exc:
                problems.append(f"{manifest.name}: {exc}")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=ROOT / "fixtures" / "saves")
    errors = verify(parser.parse_args().directory)
    for error in errors:
        print(error, file=sys.stderr)
    sys.exit(bool(errors))
