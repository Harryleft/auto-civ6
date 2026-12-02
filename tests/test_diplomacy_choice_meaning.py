"""Current native choice meaning must survive the Lua -> GameState -> CLI path."""

import asyncio

import pytest

from civ_api import narrate
from civ_api import GameState
from test_trade_progress import AsyncDiplomacyConn


@pytest.mark.parametrize("text", ['nil', '"LOC_UNRESOLVED"', '17'])
def test_missing_native_meaning_is_explicitly_unknown(text):
    conn = AsyncDiplomacyConn()
    state = GameState(conn)
    asyncio.run(state.get_diplomacy_sessions())
    conn.setup('native_selections={{Key="CHOICE_NEGATIVE",Text=' + text + '}}')
    conn.statement()
    context = asyncio.run(state.get_diplomacy_sessions())
    assert context.sessions[0].choice_keys == ["CHOICE_NEGATIVE"]
    assert context.sessions[0].choices[0].text == ""
    assert "Meaning UNKNOWN" in narrate.narrate_diplomacy_sessions(context)
    assert list(conn.lua.globals().mutations.values()) == []


@pytest.mark.parametrize("row", [
    "DIPLO_CHOICE|CHOICE_NEGATIVE|not-hex||",
    "DIPLO_CHOICE|CHOICE_NEGATIVE|ff||",
    "DIPLO_CHOICE|CHOICE_NEGATIVE|41|",
    "DIPLO_CHOICE|NOT_A_CHOICE|41||",
])
def test_malformed_meaning_does_not_authorize_a_response(row):
    from civ_api import DiplomacyProgress
    from test_diplomacy_response_confirmation import ScriptedConn

    conn = ScriptedConn([], ["DIPLO_CHOICES|KNOWN|5", row])
    progress = DiplomacyProgress()
    assert "UNKNOWN" in asyncio.run(progress.respond(conn, 2, 1, "NEGATIVE"))
    assert not any("OnSelectionButtonClicked" in source for source in conn.calls)
    assert progress.response is None
