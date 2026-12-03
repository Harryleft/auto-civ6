"""Confirm alliance state/type after the unchanged native deal submission sequence."""

import asyncio

import pytest

from civ_api import GameState
from test_friendship_confirmation_lua import FriendshipConn, short_confirmation, checked_rows


class AllianceConn(FriendshipConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
DiplomaticStates.ALLIED=7000
GameInfo.DiplomaticStates[1]=GameInfo.DiplomaticStates[87]
GameInfo.Civics={CIVIC_DIPLOMATIC_SERVICE={Index=67}}
local research={Index=23,AllianceType="ALLIANCE_RESEARCH"}
local military={Index=9,AllianceType="ALLIANCE_MILITARY"}
GameInfo.Alliances={ALLIANCE_RESEARCH=research, [23]=research,
                   ALLIANCE_MILITARY=military, [9]=military}
GameInfo.DiplomaticActions={
 DIPLOACTION_ALLIANCE_RESEARCH={DiplomaticActionType="DIPLOACTION_ALLIANCE_RESEARCH",Hash=430927667},
 DIPLOACTION_ALLIANCE_MILITARY={DiplomaticActionType="DIPLOACTION_ALLIANCE_MILITARY",Hash=123},
}
GameInfo.DiplomaticActions_XP1={
 DIPLOACTION_ALLIANCE_RESEARCH={DiplomaticActionType="DIPLOACTION_ALLIANCE_RESEARCH",AllianceType="ALLIANCE_RESEARCH"},
 DIPLOACTION_ALLIANCE_MILITARY={DiplomaticActionType="DIPLOACTION_ALLIANCE_MILITARY",AllianceType="ALLIANCE_MILITARY"},
}
has_civic=true
Players[0].GetCulture=function() return {HasCivic=function() return has_civic end} end
submitted, pre_state, observations=false,1,0
alliance_steps={{[0]=1,[1]=1,alliance=23},{[0]=44,[1]=44,alliance=23}}
for owner=0,1 do
    local playerOwner=owner
    Players[owner].GetDiplomaticAI=function() return {
        GetDiplomaticStateIndex=function(_, target)
            assert(target==1-playerOwner)
            if not submitted then return pre_state end
            if playerOwner==0 then observations=observations+1 end
            return alliance_steps[math.max(1,math.min(observations,#alliance_steps))][playerOwner]
        end,
    } end
end
Players[0]:GetDiplomacy().GetAllianceType=function(_, target)
    assert(target==1)
    return alliance_steps[math.max(1,math.min(observations,#alliance_steps))].alliance
end
DealAgreementTypes={ALLIANCE=77}
DealProposalAction.PROPOSED=3
alliance_sends={}
DealManager.HasPendingDeal=function() return false end
DealManager.AreWorkingDealsEqual=function() return true end
local outgoing={AddItemOfType=function(_, itemType, owner)
    return {SetSubType=function(_, value) submitted_subtype=value end,
            SetValueType=function(_, value) submitted_alliance=value end}
end}
local incoming=deal
DealManager.GetWorkingDeal=function(direction)
    reads=reads+1
    return direction==DealDirection.OUTGOING and outgoing or incoming
end
DealManager.SendWorkingDeal=function(action, owner, target)
    table.insert(alliance_sends, {action=action,owner=owner,target=target})
    table.insert(mutations,"send:"..action)
    if action==DealProposalAction.PROPOSED then submitted=true end
end
''')


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.mark.parametrize("blocking_context", ["target dialogue", "other player's dialogue", "queued dialogue"])
def test_alliance_preserves_blocking_dialogue_before_mutating_the_working_deal(blocking_context):
    conn = AllianceConn()
    if blocking_context == "queued dialogue":
        conn.lua.execute("DiplomacyManager.HasQueuedSession=function() return true end")
    else:
        player = 1 if blocking_context == "target dialogue" else 2
        conn.lua.execute(f"sessions[{player}]=71; infos[71]={{FromPlayer={player},ToPlayer=0}}")
    state = GameState(conn)

    result = run(state.form_alliance(1, "RESEARCH"))

    assert result.startswith("Error: RELATIONSHIP_REFUSED|DIPLOMACY_SESSION_"), result
    assert "diplomacy pending" in result
    assert len(conn.lua.globals().mutations) == 0
    assert len(conn.lua.globals().friendship_requests) == 0
    assert not state.pending_action_summary


@pytest.mark.parametrize("setup, error", [
    ('GameInfo.Alliances.ALLIANCE_RESEARCH=nil', "UNKNOWN_ALLIANCE_TYPE"),
    ('GameInfo.Alliances.ALLIANCE_RESEARCH.Index=nil', "UNKNOWN_ALLIANCE_TYPE"),
    ('GameInfo.Alliances.ALLIANCE_RESEARCH.Index=0/0', "UNKNOWN_ALLIANCE_TYPE"),
    ('GameInfo.Alliances.ALLIANCE_RESEARCH.Index=-1', "UNKNOWN_ALLIANCE_TYPE"),
    ('GameInfo.Alliances.ALLIANCE_RESEARCH.AllianceType="ALLIANCE_MILITARY"', "UNKNOWN_ALLIANCE_TYPE"),
    ('pre_state=44;alliance_steps={{[0]=44,[1]=44,alliance=9}}', "ALREADY_ALLIED"),
    ('pre_state=60', "NOT_FRIENDS"),
    ('pre_state=999', "RELATIONSHIP_UNKNOWN"),
    ('Players[1].IsAlive=function() return false end', "INVALID_PLAYER"),
    ('Players[0]:GetDiplomacy().HasMet=function() return false end', "NOT_MET"),
    ('Players[0]:GetDiplomacy().IsAtWarWith=function() return true end', "AT_WAR"),
    ('valid=false', "ALLIANCE_NOT_ELIGIBLE"),
])
def test_native_prechecks_reject_before_any_deal_mutation_or_confirmation(setup, error):
    conn = AllianceConn()
    conn.lua.execute(setup)
    result = run(GameState(conn).form_alliance(1, "RESEARCH"))
    assert result.startswith("Error: RELATIONSHIP_REFUSED|") and error in result, result
    assert len(conn.calls) == 2
    assert len(conn.lua.globals().friendship_requests) == len(conn.lua.globals().alliance_sends) == 0
    assert conn.lua.globals().reads == conn.lua.globals().observations == 0
    assert list(conn.lua.globals().mutations.values()) == []
