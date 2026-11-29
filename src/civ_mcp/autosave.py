import glob
import logging
import os
import sys

log = logging.getLogger(__name__)

_IS_LINUX = sys.platform == "linux"


def get_latest_autosave() -> str | None:
    from .game_launcher import SAVE_DIR, SINGLE_SAVE_DIR

    if _IS_LINUX:
        pattern = os.path.join(SAVE_DIR, "AutoSave_*.Civ6Save")
    else:
        pattern = os.path.join(SINGLE_SAVE_DIR, "0_MCP_*.Civ6Save")

    saves = glob.glob(pattern)
    if not saves:
        alt_pattern = os.path.join(
            SAVE_DIR if not _IS_LINUX else SINGLE_SAVE_DIR,
            ("0_MCP_*.Civ6Save" if _IS_LINUX else "AutoSave_*.Civ6Save"),
        )
        saves = glob.glob(alt_pattern)

    if not saves:
        return None

    saves.sort(key=os.path.getmtime, reverse=True)
    return os.path.splitext(os.path.basename(saves[0]))[0]


def get_autosave_for_turn(turn: int) -> str:
    if _IS_LINUX:
        return f"AutoSave_{turn:04d}"
    return f"0_MCP_{turn:04d}"


def saves_work_on_this_platform() -> bool:
    return not _IS_LINUX
