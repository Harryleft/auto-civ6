"""Policy candidates must agree with the existing native plan preflight."""
import asyncio
from civ_api import GameState
from test_policy_lua_execution import PolicyConn


def read(conn, policy=None):
    game=GameState(conn)
    return asyncio.run(game.get_policies() if policy is None else game.get_policies(policy))


def test_obsolete_cards_are_excluded_from_default_and_explicit_inspection_explains_why():
    conn=PolicyConn();conn.lua.execute('obsolete[2]=true;culture.CanSlotPolicy=function()return true end')
    result=read(conn)
    assert 'POLICY_CIVIL_PRESTIGE' not in [p.policy_type for p in result.available_policies]
    candidate=read(conn,'POLICY_CIVIL_PRESTIGE').available_policies[0]
    assert candidate.obsolete is True and candidate.can_use_now is False
    assert candidate.reason=='POLICY_OBSOLETE'
