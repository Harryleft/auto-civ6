"""Compatibility entry point for the named, read-only state verification CLI."""

import sys

from civ_mcp.cli import main as civ6_main


if __name__ == "__main__":
    raise SystemExit(civ6_main(["verify", "state", *sys.argv[1:]]))
