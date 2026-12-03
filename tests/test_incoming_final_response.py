"""Final incoming responses use the same native observer and retained attempt."""
import asyncio
import pytest
from test_incoming_negotiation import IncomingConn
from test_trade_progress import quick_trade
from civ_api import GameState


async def reviewed_fingerprint(state, accept=True):
    if not accept:
        return None
    return (await state.get_pending_deals()).negotiation_fingerprint

@pytest.mark.parametrize('accept',[True,False])
def test_changed_world_cannot_finish_old_final_response_even_when_restored(accept,quick_trade):
    async def scenario():
        conn=IncomingConn();state=GameState(conn);conn.deliver_events=False
        fingerprint = await reviewed_fingerprint(state, accept)
        assert 'OUTCOME_UNKNOWN' in await state.respond_to_deal(1,accept,fingerprint)
        conn.setup('GameConfiguration.GetValue=function() return 99 end')
        assert 'OUTCOME_UNKNOWN' in await state.respond_to_deal(1,accept,fingerprint)
        conn.setup('GameConfiguration.GetValue=function() return 7 end')
        conn.deliver_events=True
        assert 'OUTCOME_UNKNOWN' in await state.respond_to_deal(1,accept,fingerprint)
        assert state.diplomacy_pending
        assert list(conn.lua.globals().sent_actions.values())==[1 if accept else 2]
    asyncio.run(scenario())


def test_reviewed_offer_changed_before_accept_sends_nothing_then_accepts_fresh_quote(quick_trade):
    async def scenario():
        conn = IncomingConn()
        state = GameState(conn)
        original = await reviewed_fingerprint(state)
        conn.setup("working_outgoing[4]:SetAmount(100)")
        stale = await state.respond_to_deal(1, True, original)
        assert stale.outcome["code"] == "TRADE_QUOTE_CHANGED"
        assert stale.outcome["data"] == {"submitted": False, "next_command": "trade pending"}
        assert not state.diplomacy_pending
        assert list(conn.lua.globals().sent_actions.values()) == []
        missing = await state.respond_to_deal(1, True)
        assert missing.outcome["code"] == "TRADE_FINGERPRINT_REQUIRED"
        fresh = await reviewed_fingerprint(state)
        assert original != fresh
        assert (await state.respond_to_deal(1, True, fresh)).startswith("DEAL_ACCEPTED|")
        assert list(conn.lua.globals().sent_actions.values()) == [1]

    asyncio.run(scenario())
