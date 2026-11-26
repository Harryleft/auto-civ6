"""Static rules and the real Git commit gate, using temporary repositories."""

from pathlib import Path
import runpy
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
LINT = ROOT / "scripts" / "runtime_lint.py"
inspect = runpy.run_path(str(LINT))["inspect_source"]


@pytest.mark.parametrize("source,code", [
    ("from civ_mcp.connection import GameConnection as Wire\nwire = Wire()", "CIV601"),
    ("from civ_mcp import tuner_client as tuner\nasync def launch():\n  await tuner.connect()", "CIV602"),
    ("from civ_mcp.server import mcp as app\n@app.tool()\nasync def tool(): pass", "CIV603"),
    ("from mcp.server.fastmcp import FastMCP\nother = FastMCP('second runtime')", "CIV603"),
    ("from asyncio import run as start\nstart(main())", "CIV604"),
])
def test_common_bypasses_have_a_line_number_and_remedy(source, code):
    issue, = inspect("scripts/new_controller.py", source.encode())
    assert issue.startswith("scripts/new_controller.py:")
    assert f": {code} " in issue and issue.endswith(".")


def test_main_guard_and_dependencies_are_import_inert():
    source = b"""from asyncio import run as start
from civ_mcp.connection import GameConnection
async def main(connection: GameConnection): pass
if __name__ == "__main__":
    start(main(None))
"""
    assert inspect("scripts/diagnostic.py", source) == []


def test_pre_commit_reads_the_index_and_rejects_staged_shortcuts(tmp_path):
    root = tmp_path / "work tree with spaces"
    (root / "scripts").mkdir(parents=True)
    (root / ".githooks").mkdir()
    shutil.copyfile(LINT, root / "scripts" / LINT.name)
    hook = root / ".githooks" / "pre-commit"
    shutil.copy2(ROOT / ".githooks" / "pre-commit", hook)
    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=root, capture_output=True, check=check, timeout=20)

    git("init")
    git("config", "user.name", "Runtime lint fixture")
    git("config", "user.email", "runtime-lint@example.invalid")
    git("config", "core.hooksPath", ".githooks")
    source = root / "scripts" / "controller.py"
    bad = "from civ_mcp.connection import GameConnection\ncontroller = GameConnection()\n"
    source.write_text(bad)
    git("add", "scripts/controller.py")
    source.write_text("controller = None\n")
    failed = git("commit", "-m", "reject fixture", check=False)
    assert failed.returncode and b"CIV601" in failed.stderr
    git("add", "scripts/controller.py")
    source.write_text(bad)
    git("commit", "-m", "allow staged fixture")
    assert "controller = None" in git("show", "HEAD:scripts/controller.py").stdout.decode()
