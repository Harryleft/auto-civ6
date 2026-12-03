"""Unknown native scope reads may recover; observed changes remain invalid.

Exercise public MCP/GameState and generated Lua. Faults replace only native
identity getters at the outer identity probe or at the retained Lua receipt.
"""
from civ_api import patch_runtime
import asyncio

import pytest
from civ_api import GameState
from test_tile_purchase_confirmation import TileConn
from test_item_purchase_confirmation import PurchaseConn
from test_unit_transforms import TransformConn, PromotionConn
from test_unit_tasks import TaskConn
from test_tile_actions import TileActionConn
from test_trader_confirmation import TraderConn
from test_great_person_pool_confirmation import GreatPeopleConn
from test_unit_effect_confirmation import EffectConn
from test_city_decisions import DecisionConn
from test_spy_assignments import AssignmentConn
from test_religion_plan_confirmation import ReligionConn
from test_envoy_confirmation import EnvoyConn
from test_royal_contribution import ContributionConn


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


GETTERS = {
    'owner': 'Game.GetLocalPlayer',
    'turn': 'Game.GetCurrentGameTurn',
    'civ': 'PlayerConfigurations[0].GetCivilizationTypeName',
    'seed': 'GameConfiguration.GetValue',
}


def interrupt_scope(conn, field, fault):
    getter = GETTERS[field]
    behavior = {'throw': "error('native identity temporarily unavailable')",
                'nil': 'return nil', 'missing': 'return nil',
                'malformed': "return 'unavailable'", 'nan': 'return 0/0',
                'changed': 'return ' + {'owner': '1', 'turn': '42',
                                       'civ': "'CIVILIZATION_ROME'", 'seed': '123'}[field]}[fault]
    conn.lua.execute(f'''
scope_original={getter};scope_reads=0
{getter}=function(...)
 scope_reads=scope_reads+1
 if scope_reads>1 then {behavior} end
 local value=scope_original(...)
 {'%s=nil' % getter if fault == 'missing' else ''}
 return value
end
''')


DOMAINS = [
    (TileConn, 'purchase_tile', (65537, 11, 10), 'TILE_PURCHASED|'),
    (PurchaseConn, 'purchase_item', (65537, 'UNIT', 'UNIT_WARRIOR'), 'PURCHASED|'),
    (TransformConn, 'upgrade_unit', (196608,), 'UPGRADED|'),
    (PromotionConn, 'promote_unit', (196608, 'PROMOTION_VOLLEY'), 'PROMOTED|'),
    (TaskConn, 'automate_explore', (196608,), 'AUTOMATED|'),
    (TileActionConn, 'improve_tile', (196608, 'IMPROVEMENT_FARM'), 'IMPROVED|'),
    (TraderConn, 'make_trade_route', (196608, 30, 30), 'TRADE_ROUTE_STARTED|'),
    (GreatPeopleConn, 'patronize_great_person', (42,), 'PATRONIZED|'),
    (EffectConn, 'activate_great_person', (196608,), 'GP_ACTIVATED|'),
    (DecisionConn, 'resolve_city_capture', (65537, 'keep'), 'KEEP|'),
    (AssignmentConn, 'spy_travel', (196608, 10, 10), 'SPY_ASSIGNMENT_STARTED|'),
    (ReligionConn, 'choose_pantheon', ('BELIEF_SPARK',), 'PANTHEON_FOUNDED|'),
    (EnvoyConn, 'send_envoy', (3,), 'ENVOY_SENT|'),
    (ContributionConn, 'sacrifice_builder_charges', (196608,), 'SACRIFICED|'),
]


def pending_domain(domain):
    adapter, method, args, prefix = domain

    class LostReply(adapter):
        async def execute_write(self, code):
            before = self.lua.eval('#submissions')
            rows = await super().execute_write(code)
            if self.lua.eval('#submissions') > before:
                raise OSError('native operation completed; response lost')
            return rows

    conn = LostReply()
    state = GameState(conn)
    result = asyncio.run(getattr(state, method)(*args))
    assert 'OUTCOME_UNKNOWN' in result, result
    assert conn.lua.eval('#submissions') == 1
    return conn, state, prefix


@pytest.mark.parametrize('domain', DOMAINS, ids=[d[1] for d in DOMAINS])
@pytest.mark.parametrize('field,fault', [
    ('seed', 'throw'), ('seed', 'nil'), ('civ', 'missing'),
])
def test_domain_scope_unknown_can_recover_without_resubmission(domain, field, fault):
    conn, state, prefix = pending_domain(domain)
    interrupt_scope(conn, field, fault)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute(f'{GETTERS[field]}=scope_original')
    result = asyncio.run(state.confirm_pending_action(wait=False))
    assert result.startswith(prefix), result
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions') == 1


@pytest.mark.parametrize('domain', DOMAINS, ids=[d[1] for d in DOMAINS])
@pytest.mark.parametrize('field', GETTERS)
def test_observed_native_scope_change_remains_invalid_after_original_returns(domain, field):
    conn, state, _ = pending_domain(domain)
    interrupt_scope(conn, field, 'changed')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    conn.lua.execute(f'{GETTERS[field]}=scope_original')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.confirm_pending_action(wait=False))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions') == 1
