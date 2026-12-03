"""Destination-owner binding through public MCP/GameState and native Lua 5.1."""
from civ_api import patch_runtime

import asyncio
import pytest
from civ_api import GameState
from test_governor_confirmation import GovernorConn


AMANI = "GOVERNOR_THE_AMBASSADOR"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


class ForeignGovernorConn(GovernorConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=91;seed=-1896272000
local amani={GovernorType='GOVERNOR_THE_AMBASSADOR',Index=3,Hash=103}
GameInfo.Governors.GOVERNOR_THE_AMBASSADOR=amani
GameInfo.Governors[3]=amani;GameInfo.Governors[103]=amani
function destination(owner,id,x,y)
 local c={owner=owner,id=id,x=x,y=y}
 c.GetOwner=function(self) return self.owner end;c.GetID=function(self) return self.id end
 c.GetX=function(self) return self.x end;c.GetY=function(self) return self.y end
 return c
end
own=destination(0,65536,40,25)
foreign=destination(5,65536,40,6)
destinations={[0]={own},[5]={foreign}}
CityManager.GetCity=function(owner,index)
 for _,c in pairs(destinations[owner] or {}) do if c.id%65536==index then return c end end
end
addGovernor(103).assigned=own
Players[0]:GetGovernors().CanAssignGovernor=function(_,hash,city,check)
 assert(hash==103 and check==true)
 eligibility_owner=city:GetOwner();eligibility_id=city:GetID()
 return eligible
end
function applyDestination(req)
 governors[103].assigned=CityManager.GetCity(req.owner,req.city%65536)
end
UI.RequestPlayerOperation=function(actor,op,params)
 assert(actor==0 and op==3 and params.governor==3)
 params.op=op;table.insert(submissions,params)
 if not deferred then applyDestination(params) end
 if fail_request then error('assignment failed after native entry') end
end
''')

    async def disconnect(self):
        pass


@pytest.mark.parametrize("change",[
    "governors[103].assigned=own",  # Same full ID, wrong owner.
    "foreign.id=131072","foreign.owner=0","foreign.x=41","foreign.y=7",
    "governors[103].assigned.GetOwner=function() return nil end",
    "__civmcpGovernor.targetOwner=0","__civmcpGovernor.city=131072",
    "__civmcpGovernor.cityX=41","__civmcpGovernor.token='stale'",
])
def test_confirmation_preserves_original_owner_city_position_and_receipt(change):
    conn=ForeignGovernorConn();state=GameState(conn);conn.lose_reply=True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(AMANI,65536,target_owner=5))
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(AMANI,65536,target_owner=5))
    assert state.pending_action_summary is not None
    assert conn.lua.eval("#submissions")==1


def test_changed_owner_cannot_silently_confirm_then_retarget_within_one_call():
    conn=ForeignGovernorConn();state=GameState(conn);conn.lose_reply=True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(AMANI,65536,target_owner=5))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(AMANI,65536,target_owner=0))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.assign_governor(AMANI,65536))
    assert conn.lua.eval("#submissions")==1
    result=asyncio.run(state.assign_governor(AMANI,65536,target_owner=5))
    assert result.startswith("ASSIGNED|") and "target_owner:5" in result
