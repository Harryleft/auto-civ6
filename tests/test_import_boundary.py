"""Guard that tests/ stays decoupled from civ_mcp internal module layout."""
from __future__ import annotations

import ast
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
ALLOWED_BOUNDARY_FILES = {"civ_api.py", "test_import_boundary.py"}


def test_no_direct_civ_mcp_imports_in_tests():
    violations: list[str] = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        if path.name in ALLOWED_BOUNDARY_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "civ_mcp" or alias.name.startswith("civ_mcp."):
                        violations.append(f"{path.name}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "civ_mcp" or node.module.startswith("civ_mcp."):
                    violations.append(f"{path.name}:{node.lineno}: from {node.module} import ...")
    assert not violations, "Direct civ_mcp imports found outside tests/civ_api.py:\n" + "\n".join(violations)


def test_no_hardcoded_civ_mcp_monkeypatch_targets_in_tests():
    violations: list[str] = []
    for path in sorted(TESTS_DIR.glob("*.py")):
        if path.name in ALLOWED_BOUNDARY_FILES:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setattr":
                if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    if node.args[0].value.startswith("civ_mcp."):
                        violations.append(f"{path.name}:{node.lineno}: setattr({node.args[0].value!r}, ...)")
    assert not violations, "Hardcoded civ_mcp.* monkeypatch targets found:\n" + "\n".join(violations)
