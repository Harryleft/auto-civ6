"""通过 GameState 和实际 Lua 验证多个原生会话的读取与响应归属。"""

import asyncio

from civ_api import GameState
from test_diplomacy_context_lua import DiplomacyConn, incoming
from test_trade_progress import AsyncDiplomacyConn


class MultiSessionConn(AsyncDiplomacyConn):
    def __init__(self):
        super().__init__()
        self.setup('''
sessions={}; infos={}; selected=2; native_context="InGame"
ContextPtr.GetID=function() return native_context end
GetSelectedPlayerID=function() return selected end
local handler=GetStatementHandler()
handler.OnSelectionButtonClicked=function(key)
 local sid=sessions[selected]
 table.insert(mutations,"response:"..selected..":"..key)
 sessions[selected]=nil; infos[sid]=nil
 Events.DiplomacySessionClosed.Emit(sid)
 selected=selected==2 and 1 or 2
 if not sessions[selected] then controls["/InGame/DiplomacyActionView"].hidden=true end
end
''')

    async def execute_write(self, source):
        self.lua.globals().native_context = "InGame"
        return await DiplomacyConn.execute_write(self, source)

    async def execute_in_named_state(self, name, source, timeout=5):
        assert name in {"DiplomacyActionView", "DiplomacyDealView"}
        self.lua.globals().native_context = name
        try:
            return await DiplomacyConn.execute_write(self, source)
        finally:
            self.lua.globals().native_context = "InGame"

    def meet_both(self, selected=2):
        self.setup('''
sessions={[1]=71,[2]=72}; infos={[71]={FromPlayer=1,ToPlayer=0},[72]={FromPlayer=2,ToPlayer=0}}
controls["/InGame/DiplomacyActionView"].hidden=false
for other,sid in pairs(sessions) do
 Events.DiplomacyStatement.Emit(other,0,{SessionID=sid,StatementType="GREETING",
 StatementSubType="INITIAL",FromPlayer=other,FromPlayerMood=0,Initiator=0})
end
''')
        self.lua.globals().selected = selected


def prepared(selected=2):
    conn = MultiSessionConn()
    state = GameState(conn)
    # 原生事件必须来自观察器安装之后，不能伪造已经丢失的会面语句。
    assert asyncio.run(state.get_diplomacy_sessions()).status == "NONE"
    conn.meet_both(selected)
    return conn, state


def test_queued_target_cannot_receive_current_dialogue_response():
    conn, state = prepared()
    assert "UNKNOWN" in asyncio.run(state.diplomacy_respond(1, "POSITIVE"))
    assert list(conn.lua.globals().mutations.values()) == []
