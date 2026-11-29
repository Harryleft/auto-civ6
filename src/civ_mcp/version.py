import importlib.metadata, subprocess
from pathlib import Path


def _get_version() -> str:
    try: return importlib.metadata.version("civ6-mcp")
    except importlib.metadata.PackageNotFoundError: pass
    pyproject = Path(__file__).resolve().parent.parent.parent / "pyproject.toml"
    if pyproject.exists():
        for line in pyproject.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(("version =", "version=")):
                return line.split("=", 1)[1].strip().strip("\"'")
    return "0.0.0-dev"


def _git(*args: str) -> str:
    try:
        return subprocess.check_output(
            ["git", *args], stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", timeout=5,
        ).strip()
    except Exception:
        return ""


def _get_git_sha() -> str: return _git("rev-parse", "--short", "HEAD")
def _get_git_describe() -> str: return _git("describe", "--tags", "--always", "--dirty")


VERSION, GIT_SHA, GIT_DESCRIBE = _get_version(), _get_git_sha(), _get_git_describe()
