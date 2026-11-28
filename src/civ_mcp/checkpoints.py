"""Identity expectations for explicit recovery, bound to exact file contents.

Only our native-completion-confirmed saves can create records. Explicitly
authorized originals are trusted by their archived SHA-256, never by name alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from civ_mcp.lua.models import GameOverview

CHECKPOINT_DIR = Path.home() / ".civ6-mcp" / "checkpoints"
BASELINE_SHA256 = "688b12eddbf1ec6bdb44da4f558d39191e96a6893a538f57ccc531beb5339ffd"
# Names select an approved original; exact file contents establish trust.
_BASELINES = {
    "benchmark_gold_v2": (
        "cb84122718eac4e4e21514de1e6cb9fa2f850d9036c2180656cf92b354f85dff",
        ("china", 1501391872, 1),
    ),
    "benchmark_turn_1": (BASELINE_SHA256, ("sumeria", 719665280, 1)),
    "benchmark_gold_tun_1": (
        "0d25d557e68b0efbd1aed7e66de9b8434f3a9ac9d321291d45cbe9df83fe3abf",
        ("sumeria", -1896272000, 1),
    ),
}
# Short-lived evidence between native completion and GameState post-checks.
_completed: dict[str, str] = {}


def is_original_baseline_name(name: str) -> bool:
    """Protect approved original names; this alone never authorizes loading."""
    normalized = name.rstrip(" .").casefold().removesuffix(".civ6save").rstrip(" .")
    return normalized in _BASELINES


@dataclass(frozen=True)
class Run:
    run_id: str
    baseline_sha256: str
    civilization: str
    seed: int
    source_name: str | None = None

    @property
    def identity(self) -> tuple[str, int]:
        return self.civilization, self.seed


def _historical_baseline(identity: tuple[str, int]) -> str | None:
    origins = {name for name, (_, world) in _BASELINES.items()
               if world[:2] == identity}
    return _BASELINES[origins.pop()][0] if len(origins) == 1 else None


def current_run() -> Run | None:
    """Read the committed run marker; legacy markers derive identity from the approved hash."""
    try:
        data = json.loads((CHECKPOINT_DIR / "current-run.json").read_text(encoding="utf-8"))
        run_id, digest = data["run_id"], data["baseline_sha256"]
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            return None
        identity = next((world[:2] for sha, world in _BASELINES.values() if sha == digest), None)
        if identity is None:
            return None
        if "civilization" in data or "seed" in data:
            if type(data.get("seed")) is not int or (data.get("civilization"), data["seed"]) != identity:
                return None
        source_name = None
        if "source_checkpoint" in data:
            source = data["source_checkpoint"]
            source_name = source["name"]
            if (_historical_baseline(identity) != digest or not isinstance(source_name, str)
                    or not source_name or source["run_id"] == run_id
                    or not re.fullmatch(r"[0-9a-f]{32}", source["run_id"])
                    or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"])
                    or type(source["turn"]) is not int or source["turn"] <= 0
                    or type(source["seed"]) is not int or (source["civilization"], source["seed"]) != identity):
                return None
            # The original registration is retained when branching from a historical save.
            original = json.loads(_record_path(source_name).read_text(encoding="utf-8"))
            if (type(original["seed"]) is not int or type(original["turn"]) is not int
                    or any(original[key] != source[key] for key in ("name", "run_id", "sha256", "civilization", "seed", "turn"))):
                return None
        return Run(run_id, digest, *identity, source_name)
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _write_run(baseline_sha256: str, identity: tuple[str, int], source: dict | None = None) -> None:
    CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    target = CHECKPOINT_DIR / "current-run.json"
    value = {"run_id": uuid.uuid4().hex, "baseline_sha256": baseline_sha256,
             "civilization": identity[0], "seed": identity[1]}
    if source is not None:
        value["source_checkpoint"] = {key: source[key] for key in ("name", "run_id", "sha256", "civilization", "seed", "turn")}
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    temporary.replace(target)
    _completed.clear()


def current_run_for(identity: tuple[str, int]) -> str | None:
    run = current_run()
    return run.run_id if run is not None and run.identity == identity else None


def begin_baseline_run(name: str = "benchmark_turn_1") -> str | None:
    """Rotate ownership only after the loader verifies the original baseline.

    This small durable marker survives an MCP restart and checkpoint recovery;
    loading the baseline starts a new attempt even when civ and seed match.
    """
    baseline = _BASELINES.get(name.removesuffix(".Civ6Save"))
    if baseline is None:
        return "Error: Unregistered original cannot establish run ownership."
    try:
        _write_run(baseline[0], baseline[1][:2])
    except OSError as exc:
        return f"ERR:OUTCOME_UNKNOWN|Baseline loaded but run ownership could not be recorded: {exc}"
    return None


def _file(name: str) -> Path:
    from civ_mcp.game_launcher import SINGLE_SAVE_DIR
    if not name or Path(name).name != name or "\\" in name:
        raise ValueError("Checkpoint name must identify one file in the Single save directory")
    return Path(SINGLE_SAVE_DIR) / (name.removesuffix(".Civ6Save") + ".Civ6Save")


def save_target(name: str) -> Path:
    path = _file(name)
    try:
        if path.resolve().parent != path.parent.resolve():
            raise ValueError("Save target resolves outside the Single save directory")
    except RuntimeError as exc:
        raise ValueError("Save target has a circular link") from exc
    return path


def check_overwrite_target(name: str) -> Path:
    path = save_target(name)
    run = current_run()
    if run is not None and run.source_name is not None and _same_slot(path, run.source_name):
        raise ValueError("The historical source checkpoint of this run cannot be overwritten")
    try:
        target = path.stat()
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError("Save target is a dangling link")
        return path
    if not stat.S_ISREG(target.st_mode):
        raise ValueError("Save target is not a regular file")
    # Even a different name must not overwrite an original or a file outside Single.
    for original in _BASELINES:
        try:
            if os.path.samestat(target, _file(original).stat()):
                raise ValueError("An original baseline cannot be overwritten")
        except FileNotFoundError:
            continue
    if target.st_nlink > 1:
        links_in_single = sum(os.path.samestat(target, entry.lstat()) for entry in path.parent.iterdir())
        if links_in_single != target.st_nlink:
            raise ValueError("Save target also has a hard link outside the Single save directory")
    return path


def _digest(name: str) -> str:
    path = save_target(name)
    before = path.stat()
    data = path.read_bytes()
    after = path.stat()
    fingerprint = lambda stat: (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    if fingerprint(before) != fingerprint(after) or len(data) != after.st_size or not data:
        raise ValueError("Checkpoint changed while reading or is empty")
    return hashlib.sha256(data).hexdigest()


def _record_path(name: str) -> Path:
    return CHECKPOINT_DIR / (hashlib.sha256(name.encode()).hexdigest() + ".json")


def _same_slot(target: Path, name: str) -> bool:
    try:
        candidate = save_target(name)
    except ValueError:
        return False  # No registration outside Single can authorize a load.
    if target.name == candidate.name:
        return True
    try:
        return target.samefile(candidate)
    except FileNotFoundError:
        # No inode is available for a removed file. A late native write can
        # recreate it under either spelling on a case/normalization-insensitive volume.
        return (not target.exists() and not candidate.exists()
                and unicodedata.normalize("NFC", target.resolve().name).casefold()
                == unicodedata.normalize("NFC", candidate.resolve().name).casefold())


def disarm_checkpoint(name: str) -> dict[Path, bytes]:
    """Retire every registered spelling before the engine can mutate the file."""
    target = _file(name)
    for completed_name in list(_completed):
        if _same_slot(target, completed_name):
            _completed.pop(completed_name)

    try:
        paths = list(CHECKPOINT_DIR.iterdir())
    except FileNotFoundError:
        return {}
    backups = {}
    for path in paths:
        if not re.fullmatch(r"[0-9a-f]{64}\.json", path.name):
            continue
        previous = path.read_bytes()
        if path != _record_path(name):
            try:
                data = json.loads(previous)
                other = data.get("name") if isinstance(data, dict) else None
                if not isinstance(other, str) or path != _record_path(other) or not _same_slot(target, other):
                    continue
            except ValueError:
                continue  # An unreadable registration cannot authorize recovery.
        backups[path] = previous

    removed = {}
    try:
        for path, previous in backups.items():
            path.unlink()
            removed[path] = previous
    except OSError:
        restore_unsubmitted_checkpoint(removed)
        raise
    return backups


def restore_unsubmitted_checkpoint(previous: dict[Path, bytes]) -> None:
    """Restore the exact legacy registrations after a proven zero submission."""
    for target, contents in previous.items():
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(contents)
        temporary.replace(target)


def mark_complete(name: str) -> None:
    _completed[name.removesuffix(".Civ6Save")] = _digest(name)


def score_evidence(overview: GameOverview) -> dict:
    """Official native total and an optional complete positive-weight vector."""
    return {
        "official": overview.score,
        "categories": (
            None if overview.score_categories is None else {
                category.category_type: category.score
                for category in overview.score_categories
            }
        ),
    }


def _validated_score(value: object) -> dict | None:
    if (
        not isinstance(value, dict)
        or type(value.get("official")) is not int
        or value["official"] < 0
        or "categories" not in value
    ):
        return None
    categories = value["categories"]
    if categories is not None and (
        not isinstance(categories, dict) or not categories or any(
            not isinstance(key, str) or not key.isidentifier()
            or type(score) is not int or score < 0
            for key, score in categories.items()
        )
    ):
        return None
    return {"official": value["official"], "categories": categories}


def record_checkpoint(
    name: str, identity: tuple[str, int], turn: int, score: dict | None = None, *, expected_run_id: str | None = None,
) -> str | None:
    """Finish a checkpoint only after the caller verified identity and turn."""
    name = name.removesuffix(".Civ6Save")
    digest = _completed.pop(name, None)
    try:
        run_id = current_run_for(identity)
        if (not run_id or (expected_run_id is not None and run_id != expected_run_id)
                or not digest or digest != _digest(name) or turn <= 0):
            return "ERR:OUTCOME_UNKNOWN|Checkpoint completion, identity or current-run ownership evidence was lost; recovery is unavailable."
        CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
        record = {"name": name, "sha256": digest, "civilization": identity[0], "seed": identity[1], "turn": turn, "run_id": run_id}
        evidence = _validated_score(score)
        if evidence is not None:
            record["score"] = evidence
        target = _record_path(name)
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)
    except (OSError, ValueError) as exc:
        return f"ERR:OUTCOME_UNKNOWN|Checkpoint record could not be confirmed: {exc}"
    return None


def _verified_record(name: str, *, source_run_id: str | None = None) -> dict | None:
    name = name.removesuffix(".Civ6Save")
    try:
        digest = _digest(name)
        target = _record_path(name)
        data = json.loads(target.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("civilization"), str)
            or not data["civilization"] or data["civilization"] == "unknown"
            or type(data.get("seed")) is not int or type(data.get("turn")) is not int
        ):
            return None
        run = current_run()
        run_id = source_run_id
        if run_id is None and run is not None:
            run_id = run.run_id
        if run is not None and run_id == run.run_id and (data["civilization"], data["seed"]) != run.identity:
            return None
        if run_id and data.get("run_id") == run_id and data["name"] == name and data["sha256"] == digest and data["turn"] > 0:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def archived_checkpoint(name: str, source_run_id: str, expected_sha256: str) -> dict | None:
    """Explicit historical source; never change normal current-run eligibility."""
    if (not isinstance(source_run_id, str) or not isinstance(expected_sha256, str)
            or not re.fullmatch(r'[0-9a-f]{32}', source_run_id) or not re.fullmatch(r'[0-9a-f]{64}', expected_sha256)):
        return None
    data = _verified_record(name.removesuffix('.Civ6Save'), source_run_id=source_run_id)
    if data is None or data['sha256'] != expected_sha256:
        return None
    origin = _historical_baseline((data["civilization"], data["seed"]))
    if origin is None:
        return None
    return data | {'baseline_sha256': origin, 'score': _validated_score(data.get('score'))}


def begin_archived_run(name: str, source_run_id: str, expected_sha256: str) -> str | None:
    """Called only after full native load confirmation; preserve the source record."""
    data = archived_checkpoint(name, source_run_id, expected_sha256)
    if data is None:
        return 'ERR:OUTCOME_UNKNOWN|Historical source changed during load; new test run not established.'
    try:
        _write_run(data["baseline_sha256"], (data["civilization"], data["seed"]), data)
    except OSError as exc:
        return f'ERR:OUTCOME_UNKNOWN|Historical load confirmed but new run record failed: {exc}'
    return None


def registered_names() -> list[str]:
    """Checkpoint names recorded for the current run, earliest turn first.

    Only a hint for error messages: names here still need expected_checkpoint
    verification before any load; native game autosaves are never recorded.
    """
    run = current_run()
    if run is None:
        return []
    found: list[tuple[int, str]] = []
    try:
        paths = sorted(CHECKPOINT_DIR.glob("*.json"))
    except OSError:
        return []
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (not isinstance(data, dict) or data.get("run_id") != run.run_id
                or (data.get("civilization"), data.get("seed")) != run.identity):
            continue
        name, turn = data.get("name"), data.get("turn")
        if isinstance(name, str) and isinstance(turn, int) and data.get("sha256"):
            found.append((turn, name))
    return [name for _turn, name in sorted(found)]


@dataclass(frozen=True)
class CheckpointSource:
    identity: tuple[str, int, int]
    sha256: str
    run_id: str | None

    @classmethod
    def from_record(cls, data: dict) -> CheckpointSource:
        return cls((data["civilization"], data["seed"], data["turn"]), data["sha256"], data["run_id"])


def verified_checkpoint(name: str, *, allow_baseline: bool = True) -> CheckpointSource | None:
    """Bind the verified file contents, run ownership and expected world."""
    name = name.removesuffix(".Civ6Save")
    try:
        baseline = _BASELINES.get(name)
        if baseline is not None:
            if allow_baseline and _digest(name) == baseline[0]:
                return CheckpointSource(baseline[1], baseline[0], None)
            return None
        data = _verified_record(name)
        if data is not None:
            return CheckpointSource.from_record(data)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def expected_checkpoint(name: str) -> tuple[str, int, int] | None:
    """Return verified expected civ/seed/turn for callers that only display identity."""
    source = verified_checkpoint(name)
    return source.identity if source is not None else None


def expected_score(name: str) -> dict | None:
    """Optional save-time evidence, trusted only with the same file/run record."""
    record = _verified_record(name)
    return None if record is None else _validated_score(record.get("score"))
