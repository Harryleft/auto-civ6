"""Incoming terms identify native agreement subtypes without changing deals."""

import pytest
from civ_api import GameState
from test_diplomacy_context_lua import DiplomacyConn, incoming, run


def agreement_connection(setup=""):
    conn = DiplomacyConn()
    incoming(conn)
    conn.setup('''
DealAgreementTypes={OPEN_BORDERS=11,JOINT_WAR=12,ALLIANCE=13}
GameInfo={DiplomaticActions={[547027585]={Name="LOC_PEACE"}}}
Locale.Lookup=function(value) if value=="LOC_PEACE" then return "Peace treaty" end return value end
agreement={GetFromPlayerID=function() return 1 end,
 GetType=function() return DealItemTypes.AGREEMENTS end,
 GetSubType=function() return 547027585 end,
 GetValueType=function() return -1 end,
 GetAmount=function() return 0 end,GetDuration=function() return 9 end,
 GetSubTypeNameID=function() return "LOC_PEACE" end}
deal.Items=function() local used=false; return function()
 if not used then used=true;return agreement end end end
''')
    conn.setup(setup)
    return conn


@pytest.mark.parametrize("subtype,value,name", [(11,-1,"Open Borders"),(12,-1,"Joint War"),(13,4,"Religious Alliance")])
def test_existing_agreement_labels_remain_unchanged(subtype,value,name):
    conn = agreement_connection(f'''agreement.GetSubType=function() return {subtype} end
agreement.GetValueType=function() return {value} end
agreement.GetSubTypeNameID=function() error("must not read") end
GameInfo=nil''')
    item = run(GameState(conn).get_pending_deals()).deals[0].items_from_them[0]
    assert item.name == name
    assert list(conn.lua.globals().mutations.values()) == []
