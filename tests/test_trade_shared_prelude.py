"""Lua 5.1 regressions for the selective trade prelude."""

import asyncio

from civ_api import GameState
from civ_api import build_observer_install, build_trade_deal_receipt
from test_trade_progress import AsyncDiplomacyConn


def test_scope_read_failure_preserves_the_previous_observer():
    conn = AsyncDiplomacyConn()
    conn.setup('''
__civmcp_diplomacy={nonce="existing-owner"}
GameConfiguration.GetValue=function() error("world unavailable") end
''')

    rows = asyncio.run(conn.execute_write(build_observer_install("replacement")))

    assert rows == ["DIPLO_OBSERVER|UNKNOWN|WORLD"]
    assert conn.lua.eval('__civmcp_diplomacy.nonce') == "existing-owner"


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


def test_deal_receipt_requires_its_token_without_changing_native_state():
    conn = AsyncDiplomacyConn()
    conn.setup('''
ContextPtr.GetID=function() return "DiplomacyDealView" end
ContextPtr.IsHidden=function() return false end
__civmcp_trade_deal={token="other-attempt",sent=true,original="foreign-terms"}
''')
    scope = "0|CIVILIZATION_SUMERIA|7"

    rejected = asyncio.run(conn.execute_write(build_trade_deal_receipt(scope, "expected-attempt")))
    conn.setup('__civmcp_trade_deal={token="expected-attempt",sent=true,original="owned-terms"}')
    accepted = asyncio.run(conn.execute_write(build_trade_deal_receipt(scope, "expected-attempt")))

    assert rejected == ["TRADE_RECEIPT|UNKNOWN"]
    assert accepted == ["TRADE_ORIGINAL|owned-terms", "TRADE_VIEW|VISIBLE"]
    assert list(conn.lua.globals().mutations.values()) == []
