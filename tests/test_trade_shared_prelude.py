"""Lua 5.1 regressions for the selective trade prelude."""

import asyncio

from civ_api import GameState
from test_trade_progress import AsyncDiplomacyConn


def test_choice_lookup_failure_keeps_meaning_unknown_without_submitting():
    conn = AsyncDiplomacyConn()
    state = GameState(conn)
    asyncio.run(state.get_diplomacy_sessions())
    conn.setup('''
local lookup=Locale.Lookup
Locale.Lookup=function(value)
 if value=="LOC_RESPONSE" or value=="LOC_TOOLTIP" then error("localization unavailable") end
 return lookup(value)
end
native_selections={{Key="CHOICE_POSITIVE",Text="LOC_RESPONSE",Tooltip="LOC_TOOLTIP"}}
''')
    conn.statement()

    context = asyncio.run(state.get_diplomacy_sessions())

    choice = context.sessions[0].choices[0]
    assert choice.text == "" and choice.tooltip is None
    assert list(conn.lua.globals().mutations.values()) == []
