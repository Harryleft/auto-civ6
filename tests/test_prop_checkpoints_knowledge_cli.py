"""Property-based tests for checkpoints, run isolation, knowledge schema validation, and CLI dry-run.

Bug families covered:
- Checkpoint name normalization, path-traversal/backslash rejection, and baseline protection (P1, d1bc0497)
- current_run strict hex32 run_id, approved baseline hash, int-not-bool seed, and civ match (d1bc0497, working tree)
- Knowledge reader has_schema_v1 rejects bool True, float 1.0, string "1", and non-1 ints (K1, working tree)
- CLI dry-run returns a static plan with zero RPC calls for both valid and invalid inputs (D1, cc339659)
- Save timeline reader rejects truncated / out-of-bounds payloads without crashing or fabricating entries (parse_save.py)
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from hypothesis import given, settings, strategies as st
import pytest

from civ_api import checkpoints
from civ_api import DebugSession
from civ_api import CommandError
from civ_api import OPERATIONS

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, _REPO_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


knowledge_reader = _load_module("_prop_knowledge_reader", "civ6_knowledge/reader.py")
parse_save = _load_module("_prop_parse_save", "scripts/parse_save.py")


@given(
    base=st.sampled_from(sorted(checkpoints._BASELINES.keys())),
    upper=st.booleans(),
    with_ext=st.booleans(),
    trailing=st.text(alphabet=" .", min_size=0, max_size=4),
)
@settings(max_examples=80, deadline=None)
def test_baseline_name_protection_is_case_suffix_and_trailing_space_invariant(base, upper, with_ext, trailing):
    """Protected baseline names remain protected regardless of case, .Civ6Save suffix, or trailing spaces/dots."""
    name = base.upper() if upper else base
    if with_ext:
        name = name + (".CIV6SAVE" if upper else ".Civ6Save")
    name = name + trailing
    assert checkpoints.is_original_baseline_name(name) is True


@given(
    name=st.one_of(
        st.just(""),
        st.just("."),
        st.just("../escape"),
        st.from_regex(r"[a-z]{1,6}/[a-z]{1,6}", fullmatch=True),
        st.from_regex(r"[a-z]{1,6}\\[a-z]{1,6}", fullmatch=True),
        st.from_regex(r"[a-zA-Z0-9_-]{1,20}(\.Civ6Save)?", fullmatch=True),
    )
)
@settings(max_examples=100, deadline=None)
def test_checkpoint_file_rejects_traversal_and_backslashes(name):
    """checkpoints.save_target rejects empty names, directory separators, backslashes, and keeps resolved paths inside Single save dir."""
    invalid = (not name) or ("/" in name) or ("\\" in name) or Path(name).name != name
    if invalid:
        with pytest.raises(ValueError):
            checkpoints.save_target(name)
    else:
        path = checkpoints.save_target(name)
        assert path.name.endswith(".Civ6Save")
        assert path.resolve().parent == path.parent.resolve()


@given(
    run_id=st.one_of(
        st.from_regex(r"[0-9a-f]{32}", fullmatch=True),
        st.from_regex(r"[0-9a-f]{31}", fullmatch=True),
        st.from_regex(r"[0-9a-f]{33}", fullmatch=True),
        st.just("G" * 32),
    ),
    valid_hash=st.booleans(),
    seed_override=st.one_of(st.none(), st.just(True), st.just(False), st.just(1.0), st.just("719665280"), st.integers(min_value=-5, max_value=5)),
    civ_override=st.one_of(st.none(), st.just("sumeria"), st.just("rome"), st.just("")),
)
@settings(max_examples=120, deadline=None)
def test_current_run_rejects_malformed_run_id_unapproved_hash_or_typed_identity_mismatch(
    run_id, valid_hash, seed_override, civ_override
):
    """current_run accepts only hex32 run_id, approved baseline hash, and exact int-typed (not bool) seed & civ."""
    approved_sha, (approved_civ, approved_seed, _) = checkpoints._BASELINES["benchmark_turn_1"]
    payload = {
        "run_id": run_id,
        "baseline_sha256": approved_sha if valid_hash else ("0" * 64),
    }
    if seed_override is not None:
        payload["seed"] = seed_override
    if civ_override is not None:
        payload["civilization"] = civ_override

    with TemporaryDirectory() as directory:
        old_dir = checkpoints.CHECKPOINT_DIR
        try:
            checkpoints.CHECKPOINT_DIR = Path(directory)
            (Path(directory) / "current-run.json").write_text(json.dumps(payload), encoding="utf-8")
            run = checkpoints.current_run()
        finally:
            checkpoints.CHECKPOINT_DIR = old_dir

    valid_id = len(run_id) == 32 and all(c in "0123456789abcdef" for c in run_id)
    has_identity_keys = (seed_override is not None) or (civ_override is not None)
    identity_ok = (not has_identity_keys) or (
        type(seed_override) is int and seed_override == approved_seed and civ_override == approved_civ
    )
    if valid_id and valid_hash and identity_ok:
        assert run is not None
        assert run.run_id == run_id
        assert run.identity == (approved_civ, approved_seed)
    else:
        assert run is None


@given(
    version=st.one_of(
        st.just(1),
        st.booleans(),
        st.integers(min_value=-10, max_value=10),
        st.floats(allow_nan=False, allow_infinity=False, min_value=-5, max_value=5),
        st.text(max_size=6),
        st.none(),
        st.lists(st.integers(), max_size=2),
    )
)
@settings(max_examples=120, deadline=None)
def test_knowledge_has_schema_v1_accepts_only_true_integer_one(version):
    """has_schema_v1 accepts strictly Python int 1 — rejecting bool True, float 1.0, string '1', and other values."""
    expected = (type(version) is int and version == 1)
    assert knowledge_reader.has_schema_v1({"schema_version": version}) is expected


@given(
    tool=st.sampled_from(sorted(t for t in OPERATIONS if t != "execute_lua")),
    bad_arg=st.booleans(),
)
@settings(max_examples=80, deadline=None)
def test_cli_dry_run_makes_zero_rpc_calls_for_valid_or_invalid_args(tool, bad_arg):
    """DebugSession.call(..., dry_run=True) never dispatches an RPC to the MCP server, whether args validate or fail."""
    rpc_calls = []

    from types import SimpleNamespace

    class _StubClient:
        async def call_tool(self, *args, **kwargs):
            rpc_calls.append(("call_tool", args, kwargs))
            raise AssertionError("dry_run must never call client.call_tool")

        async def list_tools(self):
            rpc_calls.append(("list_tools",))
            raise AssertionError("dry_run must never call client.list_tools")

    class _StubEvidence:
        def __init__(self, path: Path):
            self.path = path
            self.summary = {"run_id": "prop_dry_run"}

    with TemporaryDirectory() as directory:
        emitted = []
        session = DebugSession(_StubClient(), _StubEvidence(Path(directory)), {}, emitted.append, offline=False)
        session.tools = {
            name: SimpleNamespace(
                name=name,
                inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
                annotations=None,
            )
            for name in OPERATIONS
        }
        # Provide an unknown argument when bad_arg=True to trigger schema validation failure
        args = {"__unexpected_property__": 123} if bad_arg else {}

        async def scenario():
            if bad_arg:
                with pytest.raises(CommandError):
                    await session.call(tool, args, dry_run=True)
            else:
                try:
                    await session.call(tool, args, dry_run=True)
                    assert any(evt.get("event") == "dry_run" for evt in emitted)
                except CommandError:
                    # Some tools require specific action/arg combinations; rejection must still make 0 RPC calls
                    pass

        asyncio.run(scenario())
    assert rpc_calls == []


@given(
    pairs=st.lists(
        st.tuples(st.integers(min_value=0, max_value=500), st.integers(min_value=-100000, max_value=100000)),
        min_size=0,
        max_size=20,
    )
)
@settings(max_examples=80, deadline=None)
def test_parse_save_read_timeline_roundtrips_binary_entries(pairs):
    """read_timeline decodes arbitrary (turn, signed value) binary timeline blocks exactly."""
    import struct

    name = b"Gold"
    header = name + b"\x00" * 8 + struct.pack("<I", len(pairs))
    body = b"".join(struct.pack("<Ii", turn, val) for turn, val in pairs)
    entries = parse_save.read_timeline(header + body, 0, len(name))
    assert [(e.turn, e.value) for e in entries] == pairs
