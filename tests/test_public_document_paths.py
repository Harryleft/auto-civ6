"""Public Markdown must not publish a named user's home or a tenant document token."""
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOME = re.compile(r'(?<![\w/])(?:/Users/|/home/|[A-Za-z]:[\\/]Users[\\/])([\w.-]+)(?=[/\\])', re.I)
EXAMPLES = {"your_username", "username", "user", "shared", "public", "runner"}
DRIVE = re.compile(r'https?://[\w-]+\.(?:feishu\.cn|larksuite\.com)/(?:docx|docs|wiki|base|sheets)/[A-Za-z0-9]{10,}\b')


def personal_reference(text):
    return any(m[1].casefold() not in EXAMPLES for m in HOME.finditer(text)) or bool(DRIVE.search(text))


@pytest.mark.parametrize("sample,private", [
    ("/Users/alice/Documents/game", True), (r"C:\Users\alice\Documents", True),
    ("/home/alice/.config", True), ("/Users/YOUR_USERNAME/Library", False),
    ("%USERPROFILE%/Documents", False), ("~/.civ6-mcp", False),
    ("https://example.feishu.cn/docx/" + "x" * 22, True),
    ("https://open.feishu.cn/document/server-docs", False),
])
def test_private_and_example_references(sample, private):
    assert personal_reference(sample) == private


def test_published_markdown_uses_portable_examples():
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT)
    problems = []
    for rel in tracked.decode().split("\0"):
        path = ROOT / rel
        if rel and path.is_file() and not path.is_symlink():
            problems.extend(f"{rel}:{n}" for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                            if personal_reference(line))
    assert not problems, problems
