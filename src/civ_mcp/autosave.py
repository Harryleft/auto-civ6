import glob, logging, os, sys

log = logging.getLogger(__name__)
_IS_LINUX = sys.platform == "linux"


def get_latest_autosave() -> str | None:
    from .game_launcher import SAVE_DIR, SINGLE_SAVE_DIR

    pairs = ((SAVE_DIR, "AutoSave_*.Civ6Save"), (SINGLE_SAVE_DIR, "0_MCP_*.Civ6Save"))
    if not _IS_LINUX:
        pairs = pairs[::-1]
    saves = glob.glob(os.path.join(*pairs[0])) or glob.glob(os.path.join(*pairs[1]))
    if not saves:
        return None
    return os.path.splitext(os.path.basename(max(saves, key=os.path.getmtime)))[0]
