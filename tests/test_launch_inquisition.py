"""Public inquisition action with executed Lua and a native engine adapter."""
from civ_api import patch_runtime
import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_server import app_of, make_ctx
from test_unit_readiness import ReadyConn


class InquisitionConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
turn=139;seed=-1896272000;units={}
u=addUnit(3145737,true,0,0)
u.owner=0;u.kind=4;u.religion=12;u.x=34;u.y=24;u.moves=4;u.charges=3
u.GetOwner=function(self) return self.owner end
u.GetType=function(self) return self.kind end
u.GetReligionType=function(self) return self.religion end
u.GetX=function(self) return self.x end;u.GetY=function(self) return self.y end
u.GetSpreadCharges=function(self) return self.charges end
GameInfo.Units={[4]={UnitType='UNIT_APOSTLE',LaunchInquisition=true,SpreadCharges=3}}
GameInfo.UnitOperations.UNITOPERATION_LAUNCH_INQUISITION={
 Hash=-1128148313,OperationType='UNITOPERATION_LAUNCH_INQUISITION'}
UnitOperationTypes={}
launched=false;founded=12
religion={HasLaunchedInquisition=function() return launched end,
 GetReligionTypeCreated=function() return founded end}
Players[0].GetReligion=function() return religion end
Players[0].GetUnits=function() return {Members=function() return pairs(units) end,
 FindID=function(_,id) return units[id] end} end
function event()
 local handlers={}
 return {Add=function(f) handlers[f]=true end,Remove=function(f) handlers[f]=nil end,
 Fire=function(...) for f in pairs(handlers) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitRemovedFromMap=event()}
UnitManager.CanStartOperation=function(unit,op,target,params,...)
 assert(unit==u and op==-1128148313 and target==nil and type(params)=='table'
  and next(params)==nil and select('#',...)==0)
 return unit.allowed
end
function applyLaunch()
 local function remove()
  if keep_native~=true then units[3145737]=nil end
  if emitRemoved~=false then Events.UnitRemovedFromMap.Fire(removeOwner or 0,removeId or 3145737) end
 end
 if removedFirst then remove() end
 if emitStarted~=false then Events.UnitOperationStarted.Fire(startOwner or 0,startId or 3145737,startOp or -1128148313,0) end
 if not removedFirst then remove() end
 if setFlag~=false then launched=true end
end
UnitManager.RequestOperation=function(unit,op,params)
 assert(unit==u and op==-1128148313 and next(params)==nil)
 table.insert(submissions,{id=unit.id,op=op})
 if not deferred then applyLaunch() end
 if fail_request then error('entered launch failed after effect') end
end
''')
        self.core=ReadyConn()
        self.core.lua.globals().readNativeFlag=lambda: self.lua.eval('religion:HasLaunchedInquisition()')
        self.core.lua.globals().readNativeCreated=lambda: self.lua.eval('founded')
        self.core.lua.globals().readNativeSeed=lambda: self.lua.eval('seed')
        self.core.lua.globals().readNativeTurn=lambda: self.lua.eval('turn')
        self.core.lua.globals().readNativeOwner=lambda: self.lua.eval('Game.GetLocalPlayer()')
        self.core.lua.globals().readNativeCiv=lambda: self.lua.eval('PlayerConfigurations[0]:GetCivilizationTypeName()')
        self.core.lua.execute('''
Game.GetLocalPlayer=function() return readNativeOwner() end
Game.GetCurrentGameTurn=function() return readNativeTurn() end
GameConfiguration.GetValue=function() return readNativeSeed() end
PlayerConfigurations[0].GetCivilizationTypeName=function() return readNativeCiv() end
coreReligion={HasLaunchedInquisition=function() return readNativeFlag() end,
 GetReligionTypeCreated=function() return readNativeCreated() end}
Players[0].GetReligion=function() return coreReligion end
''')

    async def execute_read(self,code):
        return await self.core.execute_write(code)

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('native launch ran; acknowledgement lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize('phase', ['preflight','confirmation'])
def test_lost_gamecore_reply_never_replays_the_consuming_operation(phase):
    class LostCoreConn(InquisitionConn):
        async def execute_read(self,code):
            rows=await super().execute_read(code)
            tag='INQUISITION_CORE_PREPARED|' if phase=='preflight' else 'INQUISITION_CORE_CONFIRMED|'
            if not getattr(self,'dropped',False) and any(row.startswith(tag) for row in rows):
                self.dropped=True
                raise OSError('GameCore reply lost')
            return rows
    conn=LostCoreConn();state=GameState(conn)
    result=asyncio.run(state.launch_inquisition(3145737))
    if phase=='preflight':
        assert result.startswith('Error: UNIT_EFFECT_REFUSED|')
        assert conn.lua.eval('#submissions')==0 and state.pending_action_summary is None
    else:
        assert 'OUTCOME_UNKNOWN' in result and state.pending_action_summary is not None
    assert asyncio.run(state.launch_inquisition(3145737)).startswith('INQUISITION_LAUNCHED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('receipt', ['core','ingame'])
def test_missing_original_context_receipt_cannot_be_replaced_by_the_other_context(receipt):
    conn=InquisitionConn();state=GameState(conn);conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    if receipt=='core':conn.core.lua.execute('__civmcpInquisitionCore=nil')
    else:conn.lua.execute('__civmcpUnitEffect=nil')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval('#submissions')==1 and state.pending_action_summary is not None


@pytest.mark.parametrize('corruption', ['token','owner','religion','turn','seed','duplicate','unknown'])
def test_mismatched_or_ambiguous_core_proof_cannot_confirm_the_ingame_request(corruption):
    class CorruptCoreReplyConn(InquisitionConn):
        async def execute_read(self,code):
            rows=await super().execute_read(code)
            if not getattr(self,'clean',False) and any(row.startswith('INQUISITION_CORE_CONFIRMED|') for row in rows):
                if corruption=='duplicate':return rows+rows
                if corruption=='unknown':return rows+['INQUISITION_CORE_OBSERVED|unknown|CORE_RELIGION_OR_FLAG_UNKNOWN']
                parts=rows[0].split('|')
                index={'token':1,'owner':3,'religion':4,'seed':6,'turn':7}[corruption]
                parts[index]='other' if corruption=='token' else '99'
                return ['|'.join(parts)]
            return rows
    conn=CorruptCoreReplyConn();state=GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    assert state.pending_action_summary is not None and conn.lua.eval('#submissions')==1
    conn.clean=True
    assert asyncio.run(state.launch_inquisition(3145737)).startswith('INQUISITION_LAUNCHED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('setup', [
    'u.allowed=false','u.allowed=nil','launched=true','launched=nil','launched="false"',
    'religion.HasLaunchedInquisition=nil','religion.GetReligionTypeCreated=nil',
    'u.owner=1','u.id=3211273','u.kind=5','u.religion=13','u.religion=nil',
    'founded=13','founded=-1','founded=nil','u.x=nil',
    'GameInfo.Units[4].LaunchInquisition=false','GameInfo.Units[4].UnitType="UNIT_MISSIONARY"',
    'GameInfo.UnitOperations.UNITOPERATION_LAUNCH_INQUISITION=nil',
    'GameInfo.UnitOperations.UNITOPERATION_LAUNCH_INQUISITION.Hash=nil',
    'GameInfo.UnitOperations.UNITOPERATION_LAUNCH_INQUISITION.OperationType="OTHER"',
    'UnitManager.RequestOperation=nil','UnitManager.CanStartOperation=nil',
    'Events.UnitOperationStarted=nil','Events.UnitRemovedFromMap=nil',
    'Players[0].GetUnits=function() return {FindID=function() return nil end} end',
])
def test_unknown_ineligible_or_wrong_pre_identity_refuses_with_zero_submission(setup):
    conn=InquisitionConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute(setup)
    assert asyncio.run(server.unit_action(ctx,3145737,'launch_inquisition')).startswith('Error: UNIT_EFFECT_REFUSED|')
    assert conn.lua.eval('#submissions')==0 and state.pending_action_summary is None


@pytest.mark.parametrize('setup', [
    'emitStarted=false','emitRemoved=false','startOwner=1','startId=3211273','startOp=42',
    'removeOwner=1','removeId=3211273','setFlag=false','keep_native=true',
    'local apply=applyLaunch;applyLaunch=function() apply();launched=nil end',
    'local apply=applyLaunch;applyLaunch=function() apply();Players[0].GetUnits=function() return {FindID=function() return u end} end end',
])
@pytest.mark.parametrize('removed_first', [False, True])
def test_partial_or_wrong_native_result_never_confirms_from_flag_or_absence_alone(setup, removed_first):
    conn=InquisitionConn();state=GameState(conn)
    conn.lua.execute(f'removedFirst={str(removed_first).lower()}')
    conn.lua.execute(setup)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval('#submissions')==1 and state.pending_action_summary is not None


@pytest.mark.parametrize('change,restore', [
    ('u.owner=1','u.owner=0'),('u.id=3211273','u.id=3145737'),
    ('u.kind=5','u.kind=4'),('u.religion=13','u.religion=12'),('u.religion=-1','u.religion=12'),
    ('u.x=35','u.x=34'),('u.y=25','u.y=24'),('founded=13','founded=12'),
    ('founded=-1','founded=12'),
    ('u.religion=13;u.GetOwner=function() return nil end','u.religion=12;u.GetOwner=function(self) return self.owner end'),
    ('founded=13;religion.HasLaunchedInquisition=function() return nil end','founded=12;religion.HasLaunchedInquisition=function() return launched end'),
    ('u.religion=13;seed=nil','u.religion=12;seed=-1896272000'),
    ('seed=9;u.GetOwner=function() return nil end','seed=-1896272000;u.GetOwner=function(self) return self.owner end'),
])
def test_known_identity_or_scope_change_stays_invalid_even_with_an_unknown_peer(change, restore):
    conn=InquisitionConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(restore+';applyLaunch()')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    assert conn.lua.eval('#submissions')==1 and state.pending_action_summary is not None


@pytest.mark.parametrize('change,restore', [
    ('u.religion=nil','u.religion=12'),('founded=nil','founded=12'),
    ('religion.HasLaunchedInquisition=function() return nil end','religion.HasLaunchedInquisition=function() return launched end'),
    ('seed=nil','seed=-1896272000'),
    ('UnitManager.GetUnit=function() error("lookup unknown") end','UnitManager.GetUnit=function() return nil end'),
])
def test_unknown_result_field_can_recover_without_resubmitting(change, restore):
    conn=InquisitionConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.launch_inquisition(3145737))
    conn.lua.execute(restore+';applyLaunch()')
    assert asyncio.run(state.launch_inquisition(3145737)).startswith('INQUISITION_LAUNCHED|')
    assert conn.lua.eval('#submissions')==1 and state.pending_action_summary is None
