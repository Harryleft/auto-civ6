"""Aircraft rebasing through the public action and real Lua; isolated native APIs."""

import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_action_lua_execution import MovementConn
from test_server import app_of, make_ctx


pytestmark = pytest.mark.usefixtures('fast_action_confirmation')


class RebaseConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lose_reply = False
        self.lua.execute('''
moves, allowed, deferred, fail_request = 10, true, false, false
unit.GetOwner=function() return 0 end
unit.GetMovesRemaining=function() return moves end
GameInfo.Units[1].Domain='DOMAIN_AIR'
UnitOperationTypes.REBASE=9
UnitOperationResults={PLOTS='plots'}
targets={18018}
UnitManager.GetOperationTargets=function(u,operation)
 assert(u==unit and operation==9)
 return {plots=targets}
end
UnitManager.CanStartOperation=function(u,operation,exclusions,params)
 assert(u==unit and operation==9 and exclusions==nil)
 assert(params[2]==18 and params[3]==18 and params[4]==nil)
 checked=params
 return allowed
end
function applyRebase() x,y,moves=18,18,0 end
UnitManager.RequestOperation=function(u,operation,params)
 assert(u==unit and operation==9 and params==checked)
 submissions=submissions+1
 if not deferred then applyRebase() end
 if fail_request then error('native threw after entry') end
end
''')

    async def execute_write(self, code):
        before = self.lua.eval('submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('submissions') > before:
            self.lose_reply = False
            raise OSError('rebase reply lost')
        return rows


def action(state, x=18, y=18):
    ctx = make_ctx()
    app_of(ctx).game = state
    return asyncio.run(server.unit_action(ctx, 851974, 'rebase', x, y))


def test_lost_reply_confirms_original_without_replaying():
    conn = RebaseConn()
    state = GameState(conn)
    conn.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert action(state).startswith('REBASED|')
    assert conn.lua.eval('submissions') == 1


@pytest.mark.parametrize('change', [
    'unit.GetID=function() return 917510 end',
    'turn=55', 'seed=1', 'moves=10', 'x=17',
])
def test_rebase_does_not_confirm_wrong_scope_unit_position_or_moves(change):
    conn = RebaseConn()
    state = GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in action(state)
    conn.lua.execute('applyRebase();' + change)
    assert 'OUTCOME_UNKNOWN' in action(state)
    assert conn.lua.eval('submissions') == 1
