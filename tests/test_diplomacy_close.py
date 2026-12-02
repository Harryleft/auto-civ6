"""公开 MCP、GameState 与真实 Lua 的指定会话取消验证。"""
from civ_api import patch_runtime

import asyncio

import pytest
from civ_api import GameState
from test_unit_readiness import ReadyConn


class CloseConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
Players[2]={};targetCiv="CIVILIZATION_BRAZIL"
PlayerConfigurations[2]={GetCivilizationTypeName=function() return targetCiv end}
infos={[2]={FromPlayer=2,ToPlayer=0}}
open=true;current=2;eventID=2;emit=true
local listeners={}
Events={DiplomacySessionClosed={
 Add=function(fn) listeners[fn]=true end,
 Remove=function(fn) listeners[fn]=nil end}}
function finishClose()
 open=false;current=nil
 if emit then for fn in pairs(listeners) do fn(eventID) end end
end
DiplomacyManager={
 FindOpenSessionID=function(owner,target) assert(owner==0 and target==2);return current end,
 IsSessionIDOpen=function(sid) assert(sid==2);return open end,
 GetSessionInfo=function(sid) return infos[sid] end,
 CloseSession=function(sid)
  table.insert(submissions,sid)
  if not deferred then finishClose() end
  if fail_request then error("原生关闭进入后报错") end
 end}
''')

    async def execute_write(self, code):
        before = self.lua.eval("#submissions")
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval("#submissions") > before:
            self.lose_reply = False
            raise OSError("关闭完成后的回应丢失")
        return rows


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


def test_lost_reply_only_confirms_existing_close():
    conn = CloseConn()
    state = GameState(conn)
    conn.lose_reply = True
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.close_diplomacy_session(2))
    assert asyncio.run(state.close_diplomacy_session(2)).startswith("DIPLOMACY_SESSION_CLOSED|")
    assert conn.lua.eval("#submissions") == 1


def test_replacement_session_cannot_be_closed_by_retry():
    conn = CloseConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.close_diplomacy_session(2))
    conn.lua.execute("finishClose();current=3")
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.close_diplomacy_session(2))
    assert conn.lua.eval("#submissions") == 1
