"""Unit task selection through public MCP/GameState and real native Lua."""
from civ_api import patch_runtime
import asyncio
import pytest

from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class TaskConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply=False
        self.lua.execute('''
ActivityTypes.ACTIVITY_HEAL=4;ActivityTypes.ACTIVITY_SENTRY=5
GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE={Hash=20,Index=1}
GameInfo.UnitOperations.UNITOPERATION_HEAL={Hash=21,Index=2}
GameInfo.UnitOperations.UNITOPERATION_ALERT={Hash=22,Index=3}
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitOperationAdded=event()}
GameInfo.UnitOperations.UNITOPERATION_SLEEP.Index=4
u=units[196608];u.damage=25
u.GetDamage=function(self) return self.damage end
u.GetMaxDamage=function() return 100 end
UnitManager.CanStartOperation=function(unit,op,params,check)
 assert(params==nil and check==false)
 return unit.allowed
end
function applyTask(op)
 u.ready=false
 u.activity=({[12]=1,[20]=3,[21]=3,[22]=3})[op]
 if op==20 then Events.UnitOperationAdded.Fire(0,u.id,0,1)
 else Events.UnitOperationStarted.Fire(0,u.id,op) end
end
UnitManager.RequestOperation=function(unit,op,params)
 table.insert(submissions,{id=unit.id,op=op})
 if not deferred then applyTask(op) end
 if fail_request then error('native request threw after entry') end
end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        rows=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('task applied but response lost')
        return rows


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


@pytest.mark.parametrize("lost_reply",[False,True])
def test_deity_exploration_acceptance_can_finish_immediately_while_ready(lost_reply):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    # T29 exact native acceptance, with ready=true, AWAKE, no movement spent.
    conn.lua.execute('''
turn=29;seed=-1896272000;u.id=262146
ActivityTypes.ACTIVITY_AWAKE=1797587246
GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE={Hash=-1676983098,Index=1}
function applyTask(op)
 assert(op==-1676983098)
 u.ready=true;u.activity=1797587246
 Events.UnitOperationAdded.Fire(0,u.id,0,1)
end
''')
    if lost_reply:
        conn.lose_reply=True
        assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,262146,'automate'))
    result=asyncio.run(server.unit_action(ctx,262146,'automate'))
    assert result.startswith('AUTOMATED|unit:262146')
    assert 'request accepted' in result
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==3
    assert state.pending_action_summary is None


def test_ready_automate_still_needs_exact_native_acceptance_event():
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('Events.UnitOperationAdded.Fire(0,196608,0,19)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('Events.UnitOperationAdded.Fire(0,262144,0,1)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('Events.UnitOperationAdded.Fire(0,196608,0,1)')
    assert asyncio.run(state.automate_explore(196608)).startswith('AUTOMATED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('unknown',[
    'u.ready=nil',
    'u.IsReadyToMove=function() error("unreadable readiness") end',
])
def test_accepted_automate_with_unknown_readiness_cannot_confirm_or_replay(unknown):
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);'+unknown+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('kind,op',[('alert',22),('heal',21),('sleep',12)])
def test_other_started_tasks_still_require_nonready_state(kind,op):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);u.ready=true end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


def test_deity_heal_start_confirms_native_operation_activity_without_claiming_hp_gain():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    # T48: exact HEAL start, ready=false, OPERATION, existing 15 damage.
    conn.lua.execute('''
turn=48;seed=-1896272000;u.id=262146;u.damage=15
ActivityTypes.ACTIVITY_OPERATION=1225574625
ActivityTypes.ACTIVITY_HEAL=-1298237662
GameInfo.UnitOperations.UNITOPERATION_HEAL={Hash=2126026491,Index=13}
function applyTask(op)
 assert(op==2126026491)
 u.ready=false;u.activity=1225574625
 Events.UnitOperationStarted.Fire(0,u.id,op)
end
''')
    result=asyncio.run(server.unit_action(ctx,262146,'heal'))
    assert result.startswith('HEALING|unit:262146')
    assert 'completion not measured' in result
    assert conn.lua.eval('u.damage')==15
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is None


def test_deity_alert_start_confirms_native_operation_activity():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    # T16 actual alert: exact start seen, nonready, OPERATION rather than SENTRY.
    conn.lua.execute('''
turn=16;seed=-1896272000;u.id=262146
ActivityTypes.ACTIVITY_OPERATION=1225574625
ActivityTypes.ACTIVITY_SENTRY=-793848223
GameInfo.UnitOperations.UNITOPERATION_ALERT={Hash=-448283625,Index=54}
function applyTask(op)
 assert(op==-448283625)
 u.ready=false;u.activity=1225574625
 Events.UnitOperationAdded.Fire(0,u.id,0,54)
end
''')
    assert asyncio.run(server.unit_action(ctx,262146,'alert')).startswith('ALERT|unit:262146')
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is None


@pytest.mark.parametrize('kind,op,label',[('alert',22,'ALERT'),('heal',21,'HEALING')])
@pytest.mark.parametrize('event',['missing','wrong_unit','wrong_operation'])
def test_operation_activity_without_exact_task_start_stays_unknown(kind,op,label,event):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute('u.ready=false;u.activity=3')
    if event=='wrong_unit': conn.lua.execute(f'Events.UnitOperationStarted.Fire(0,262144,{op})')
    if event=='wrong_operation': conn.lua.execute('Events.UnitOperationStarted.Fire(0,196608,999)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute(f'Events.UnitOperationStarted.Fire(0,196608,{op})')
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('kind,activity,label',[('alert',5,'ALREADY_ALERT'),('heal',4,'ALREADY_HEALING')])
@pytest.mark.parametrize("change",["u.activity=3","u.activity=ActivityTypes.ACTIVITY_HOLD","u.ready=true"])
def test_existing_task_noop_requires_exact_activity_and_nonready_readback(kind,activity,label,change):
    class ChangedAfterNoopConn(TaskConn):
        async def execute_write(self,code):
            rows=await super().execute_write(code)
            if any(row.startswith('OK:UNIT_TASK_NOOP|') for row in rows):
                self.lua.execute(change)
            return rows
    conn=ChangedAfterNoopConn();state=GameState(conn)
    ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute(f'u.ready=false;u.activity={activity};u.allowed=false')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==0
    conn.lua.execute(f'u.activity={activity};u.ready=false')
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('kind,op',[('sleep',12)])
def test_operation_activity_does_not_relax_other_task_activity_guards(kind,op):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute(f'applyTask({op});u.activity=3')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('unconfirmed',[
    'u.ready=true', 'u.ready=nil', 'u.IsReadyToMove=function() error("ready unknown") end',
    'u.activity=2', 'UnitManager.GetActivityType=function() return nil end',
    'UnitManager.GetActivityType=function() error("activity unreadable") end',
    'ActivityTypes.ACTIVITY_OPERATION=nil', 'ActivityTypes.ACTIVITY_OPERATION="3"',
    'seed=9', 'turn=42', 'u.id=262144', '__civmcpUnitTask.token="other"',
])
def test_native_heal_start_retains_unknown_readback_and_ownership_without_replay(unconfirmed):
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);'+unconfirmed+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(196608))
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is not None


def test_deity_added_event_confirms_native_operation_index_in_fourth_field():
    conn=TaskConn();state=GameState(conn)
    # T11 native capture: Added(0,196608,0,1), no Started event.
    conn.lua.execute('''
GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE={Hash=-1676983098,Index=1}
function applyTask(op)
 assert(op==-1676983098)
 u.ready=false;u.activity=3;u.moves=0
 Events.UnitOperationAdded.Fire(0,u.id,0,1)
end
''')
    assert asyncio.run(state.automate_explore(196608)).startswith('AUTOMATED|unit:196608')
    assert conn.lua.eval('#submissions')==1
    assert state.pending_action_summary is None


def test_added_event_requires_exact_owner_full_unit_and_fourth_field_task_index():
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('u.ready=false;u.activity=3;u.moves=0')
    for event in [
        '1,196608,0,1',  # another owner
        '0,262144,0,1',  # replacement with the same low unit index
        '0,0,0,1',       # low index cannot stand in for the full unit ID
        '0,196608,1,19', # right index in the wrong field, different task
        '0,196608,20',   # old fake hash payload is not a native Added witness
        '0,196608,0,20', # hash cannot replace the fourth field row Index
    ]:
        conn.lua.execute('Events.UnitOperationAdded.Fire('+event+')')
        assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('Events.UnitOperationAdded.Fire(0,196608,0,1)')
    assert asyncio.run(state.automate_explore(196608)).startswith('AUTOMATED|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('changed,restored',[('turn=42','turn=41'),('seed=9','seed=719665280')])
def test_added_event_from_changed_scope_cannot_confirm_after_scope_returns(changed,restored):
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute(changed+';u.ready=false;Events.UnitOperationAdded.Fire(0,196608,0,1)')
    conn.lua.execute(restored+';Events.UnitOperationAdded.Fire(0,196608,0,1)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==1


def test_lost_automate_reply_is_confirmed_without_replacing_native_task():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,'automate'))
    assert asyncio.run(server.unit_action(ctx,196608,'automate')).startswith('AUTOMATED|unit:196608')
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==3
    assert state.pending_action_summary is None


@pytest.mark.parametrize('kind,label',[('heal','HEALING'),('alert','ALERT'),('sleep','SLEEPING')])
def test_native_task_event_and_activity_complete_requested_selection(kind,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    result=asyncio.run(server.unit_action(ctx,196608,kind))
    assert result.startswith(label+'|unit:196608')
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==3
    assert conn.lua.eval('u.damage')==25


@pytest.mark.parametrize('kind,setup,label',[
    ('heal','u.damage=0','ALREADY_HEALTHY'),
    ('heal','u.ready=false;u.activity=4','ALREADY_HEALING'),
    ('alert','u.ready=false;u.activity=5','ALREADY_ALERT'),
    ('sleep','u.ready=false;u.activity=1','ALREADY_SLEEPING'),
])
def test_already_satisfied_native_goal_is_noop(kind,setup,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute(setup+';u.allowed=false')
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==0
    assert conn.lua.eval('u.moves')==3
    assert state.pending_action_summary is None


TASKS=[('automate',20,'AUTOMATED'),('heal',21,'HEALING'),('alert',22,'ALERT'),('sleep',12,'SLEEPING')]


@pytest.mark.parametrize('kind,op,label',TASKS)
def test_delayed_task_needs_exact_native_start_and_fresh_nonready_state(kind,op,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute('u.ready=false;u.activity=2')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute(f'Events.UnitOperationStarted.Fire(0,262144,{op});Events.UnitOperationAdded.Fire(0,196608,999)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.upgrade_unit(196608))
    conn.lua.execute(f'applyTask({op})')
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==3


@pytest.mark.parametrize('kind,op,label',TASKS[1:])
def test_correct_event_cannot_substitute_for_wrong_native_activity(kind,op,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    conn.lua.execute(f'applyTask({op});u.activity=999')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


def test_ui_visible_but_currently_ineligible_task_is_not_submitted():
    conn=TaskConn();state=GameState(conn)
    # Native UnitPanel distinguishes the loose UI check (true) from real
    # eligibility (false); a visible action can still be disabled.
    conn.lua.execute('UnitManager.CanStartOperation=function(unit,op,params,uiCheck) return uiCheck==true end')
    assert 'CANNOT_OPERATE' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('setup',[
    'u.allowed=false','u.allowed=nil','UnitManager.CanStartOperation=nil',
    'UnitManager.CanStartOperation=function() error("unknown") end',
    'UnitManager.RequestOperation=nil','Events={}','u.id=262144',
    'u.IsReadyToMove=nil','busy=true','busy=nil',
    'GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE=nil',
    'GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Index=nil',
    'GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Index=-1',
    'GameInfo.UnitOperations.UNITOPERATION_AUTOMATE_EXPLORE.Index=1.5',
    'Events.UnitOperationAdded=nil',
])
def test_task_preflight_refusal_is_zero_submission(setup):
    conn=TaskConn();state=GameState(conn);conn.lua.execute(setup)
    assert 'UNIT_TASK_REFUSED' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('kind,op,label',TASKS)
def test_native_throw_after_task_start_never_releases_or_replays(kind,op,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('fail_request=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('kind,op,label',TASKS)
def test_cancellation_after_native_task_retains_original_request(kind,op,label):
    class CancelConn(TaskConn):
        async def execute_write(self,code):
            before=self.lua.eval('#submissions')
            rows=await super().execute_write(code)
            if self.lua.eval('#submissions')>before: raise asyncio.CancelledError()
            return rows
    conn=CancelConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    with pytest.raises(asyncio.CancelledError): asyncio.run(server.unit_action(ctx,196608,kind))
    assert state.pending_action_summary is not None
    assert asyncio.run(server.unit_action(ctx,196608,kind)).startswith(label+'|')
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('kind,op,label',TASKS)
def test_stale_full_id_never_selects_task_on_replacement(kind,op,label):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('u.id=262144')
    assert 'UNIT_ID_CHANGED' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==0


@pytest.mark.parametrize('kind,activity',[('heal','ACTIVITY_HEAL'),('alert','ACTIVITY_SENTRY')])
def test_missing_optional_activity_enum_confirms_only_observed_task_start(kind,activity):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('ActivityTypes.'+activity+'=nil')
    assert 'Native task started; completion not measured.' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


def test_missing_sleep_activity_prevents_unverifiable_task_submission():
    conn=TaskConn();state=GameState(conn);conn.lua.execute('ActivityTypes.ACTIVITY_SLEEP=nil')
    assert 'ACTIVITY_UNAVAILABLE' in asyncio.run(state.sleep_unit(196608))
    assert conn.lua.eval('#submissions')==0


def test_added_event_can_prove_start_when_started_event_is_unavailable():
    conn=TaskConn();state=GameState(conn)
    conn.lua.execute('''
Events.UnitOperationStarted=nil
function applyTask(op)
 u.ready=false;u.activity=3;Events.UnitOperationAdded.Fire(0,u.id,0,1)
end
''')
    assert asyncio.run(state.automate_explore(196608)).startswith('AUTOMATED|')
    assert conn.lua.eval('#submissions')==1


def test_unknown_task_blocks_other_unit_intents_and_empire_mutations():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true;addUnit(196609,true,0,0)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196609,'sleep'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.set_research('TECH_POTTERY'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.end_turn())
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.save_game('task_pending'))
    assert conn.lua.eval('#submissions')==1


def test_scope_change_before_native_entry_proves_no_submission():
    class ChangedConn(TaskConn):
        async def execute_write(self,code):
            if '-- ACTION_SUBMIT_SCOPE|' in code: self.lua.execute('turn=42')
            return await super().execute_write(code)
    conn=ChangedConn();state=GameState(conn)
    assert 'ACTION_SCOPE_NO_SUBMIT' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


def test_observed_changed_world_stays_invalid_after_original_world_returns():
    conn=TaskConn();state=GameState(conn);conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('seed=9')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    conn.lua.execute('seed=719665280')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==1


def test_confirmation_read_error_cannot_turn_into_a_second_request():
    class ReadErrorConn(TaskConn):
        async def execute_write(self,code):
            if self.lua.eval('#submissions'): raise OSError('readback unavailable')
            return await super().execute_write(code)
    conn=ReadErrorConn();state=GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.automate_explore(196608))
    assert conn.lua.eval('#submissions')==1


def test_legacy_low_id_mcp_repeat_only_confirms_original_task():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state;conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,0,'automate'))
    assert asyncio.run(server.unit_action(ctx,0,'automate')).startswith('AUTOMATED|unit:196608')
    assert conn.lua.eval('#submissions')==1


def test_legacy_low_id_requires_readable_full_native_identity_before_submit():
    conn=TaskConn();state=GameState(conn);conn.lua.execute('u.GetID=function() return nil end')
    assert 'UNIT_TASK_REFUSED' in asyncio.run(state.automate_explore(0))
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions')==0


class AlertHoldConn(TaskConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=57;seed=-1896272000;u.id=786437;u.moves=0
ActivityTypes.ACTIVITY_HOLD=75236491
ActivityTypes.ACTIVITY_SENTRY=-793848223
GameInfo.UnitOperations.UNITOPERATION_ALERT={Hash=-448283625,Index=54}
function applyTask(op)
 assert(op==-448283625)
 u.ready=false;u.activity=75236491
 Events.UnitOperationAdded.Fire(0,u.id,0,54)
end
''')


@pytest.mark.parametrize('lost_reply',[False,True])
def test_deity_alert_exact_start_hold_after_movement_confirms_without_replay(lost_reply):
    conn=AlertHoldConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    if lost_reply:
        conn.lose_reply=True
        assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    result=asyncio.run(server.unit_action(ctx,786437,'alert'))
    assert result.startswith('ALERT|unit:786437')
    assert 'Native task started; completion not measured.' in result
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.moves')==0
    assert conn.lua.eval('u.activity')==75236491
    assert state.pending_action_summary is None


@pytest.mark.parametrize('change',[
    'u.ready=true','u.ready=nil','u.IsReadyToMove=function() error("readiness unavailable") end',
    'u.activity=999','UnitManager.GetActivityType=function() return nil end',
    'UnitManager.GetActivityType=function() return "75236491" end',
    'UnitManager.GetActivityType=function() error("activity unavailable") end',
    'ActivityTypes.ACTIVITY_HOLD=nil','ActivityTypes.ACTIVITY_HOLD="75236491"',
    'ActivityTypes.ACTIVITY_HOLD=0/0','ActivityTypes.ACTIVITY_HOLD=75236491.5',
    'seed=9','turn=58','u.id=851973','u.GetOwner=function() return 1 end',
    '__civmcpUnitTask.token="another"',
])
def test_started_alert_hold_still_requires_readable_facts_and_original_scope_without_replay(change):
    conn=AlertHoldConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);'+change+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('event',[
    '',
    'Events.UnitOperationStarted.Fire(1,786437,-448283625)',
    'Events.UnitOperationStarted.Fire(0,851973,-448283625)',
    'Events.UnitOperationStarted.Fire(0,786437,999)',
    'Events.UnitOperationAdded.Fire(0,786437,0,999)',
    'Events.UnitOperationAdded.Fire(0,851973,0,54)',
])
def test_alert_hold_without_exact_start_remains_unknown_until_bound_event(event):
    conn=AlertHoldConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    conn.lua.execute('u.ready=false;u.activity=75236491;'+event)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,786437,-448283625)')
    assert asyncio.run(server.unit_action(ctx,786437,'alert')).startswith('ALERT|unit:786437')
    assert conn.lua.eval('#submissions')==1


def test_unrelated_hold_is_not_an_already_alert_noop():
    conn=AlertHoldConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('u.ready=false;u.activity=75236491;u.allowed=false')
    assert 'CANNOT_OPERATE' in asyncio.run(server.unit_action(ctx,786437,'alert'))
    assert conn.lua.eval('#submissions')==0
    assert state.pending_action_summary is None


@pytest.mark.parametrize('kind',['heal','sleep'])
def test_fresh_hold_does_not_relax_other_task_activity_guards(kind):
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);u.activity=ActivityTypes.ACTIVITY_HOLD end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,196608,kind))
    assert conn.lua.eval('#submissions')==1


def test_automate_exact_start_acceptance_remains_independent_of_hold_activity():
    conn=TaskConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);u.activity=ActivityTypes.ACTIVITY_HOLD end')
    assert asyncio.run(server.unit_action(ctx,196608,'automate')).startswith('AUTOMATED|')
    assert conn.lua.eval('#submissions')==1


class HealHoldConn(TaskConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=89;seed=-1896272000;u.id=1376259;u.moves=0;u.damage=61
u.GetX=function() return 35 end;u.GetY=function() return 22 end
ActivityTypes.ACTIVITY_HEAL=-1298237662
ActivityTypes.ACTIVITY_OPERATION=1225574625
ActivityTypes.ACTIVITY_HOLD=75236491
GameInfo.UnitOperations.UNITOPERATION_HEAL={Hash=2126026491,Index=13}
function applyTask(op)
 assert(op==2126026491)
 u.ready=false;u.activity=75236491
 Events.UnitOperationStarted.Fire(0,u.id,2126026491)
end
''')


@pytest.mark.parametrize('lost_reply',[False,True])
def test_t89_fresh_exact_heal_start_in_zero_move_hold_confirms_without_claiming_recovery(lost_reply):
    conn=HealHoldConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    if lost_reply:
        conn.lose_reply=True
        assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,1376259,'heal'))
    result=asyncio.run(server.unit_action(ctx,1376259,'heal'))
    assert result.startswith('HEALING|unit:1376259|')
    assert 'Native task started; completion not measured.' in result
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('u.damage')==61 and conn.lua.eval('u.moves')==0


def test_heal_hold_move_read_cannot_bypass_scope_invalidation_before_reply():
    conn=HealHoldConn();state=GameState(conn)
    conn.lua.execute('''
u.GetMovesRemaining=function()
 seed=1
 Events.UnitOperationStarted.Fire(0,1376259,2126026491)
 seed=-1896272000
 return 0
end
''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('change',[
    'u.moves=1','u.moves=-1','u.moves=nil','u.moves="0"','u.moves=false',
    'u.moves=0/0','u.moves=math.huge',
    'u.GetMovesRemaining=function() error("moves unavailable") end',
    'u.GetMovesRemaining=nil','u.ready=true','u.ready=nil','u.activity=999',
    'ActivityTypes.ACTIVITY_HOLD=nil','ActivityTypes.ACTIVITY_HOLD="75236491"',
    '__civmcpUnitTask.started=nil','__civmcpUnitTask.entered=false',
    '__civmcpUnitTask.token="stale"','u.id=1441795','u.GetOwner=function() return 1 end',
    'seed=1','turn=90',
])
def test_fresh_heal_hold_requires_zero_moves_and_the_original_readable_witness(change):
    conn=HealHoldConn();state=GameState(conn)
    conn.lua.execute('nativeTask=applyTask;function applyTask(op) nativeTask(op);'+change+' end')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    assert state.pending_action_summary is not None
    assert conn.lua.eval('#submissions')==1


@pytest.mark.parametrize('event',[
    '',
    'Events.UnitOperationStarted.Fire(1,1376259,2126026491)',
    'Events.UnitOperationStarted.Fire(0,1441795,2126026491)',
    'Events.UnitOperationStarted.Fire(0,1376259,-448283625)',
    'Events.UnitOperationAdded.Fire(0,1376259,0,54)',
])
def test_zero_move_hold_alone_cannot_confirm_heal_or_authorize_a_replay(event):
    conn=HealHoldConn();state=GameState(conn)
    conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    conn.lua.execute('u.ready=false;u.activity=75236491;'+event)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    conn.lua.execute('Events.UnitOperationStarted.Fire(0,1376259,2126026491)')
    assert asyncio.run(state.heal_unit(1376259)).startswith('HEALING|unit:1376259|')
    assert conn.lua.eval('#submissions')==1


def test_zero_move_hold_does_not_become_an_already_healing_noop():
    conn=HealHoldConn();state=GameState(conn)
    conn.lua.execute('u.ready=false;u.activity=75236491;u.allowed=false')
    assert 'CANNOT_OPERATE' in asyncio.run(state.heal_unit(1376259))
    assert state.pending_action_summary is None
    assert conn.lua.eval('#submissions')==0


def test_already_healing_noop_cannot_use_the_fresh_hold_alternative():
    class ChangedAfterNoopConn(HealHoldConn):
        async def execute_write(self,code):
            rows=await super().execute_write(code)
            if any(row.startswith('OK:UNIT_TASK_NOOP|') for row in rows):
                self.lua.execute('u.activity=75236491')
            return rows
    conn=ChangedAfterNoopConn();state=GameState(conn)
    conn.lua.execute('u.ready=false;u.activity=-1298237662;u.allowed=false')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.heal_unit(1376259))
    assert conn.lua.eval('#submissions')==0
    conn.lua.execute('u.activity=-1298237662')
    assert asyncio.run(state.heal_unit(1376259)).startswith('ALREADY_HEALING|')


def test_healthy_noop_stays_available_in_zero_move_hold_without_a_native_request():
    conn=HealHoldConn();state=GameState(conn)
    conn.lua.execute('u.damage=0;u.ready=false;u.activity=75236491;u.allowed=false')
    assert asyncio.run(state.heal_unit(1376259)).startswith('ALREADY_HEALTHY|')
    assert conn.lua.eval('#submissions')==0
