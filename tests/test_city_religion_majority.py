"""Owned city religion facts share the existing city/decision query, never a scan."""
import asyncio
import json

from civ_api import decision, narrate
from civ_api import GameState
from test_resource_hint_visibility import ResourceConn


class MajorityConn(ResourceConn):
    def __init__(self, patch=""):
        super().__init__()
        self.calls = []
        self.lua.execute('''
Game.GetCurrentGameTurn=function()return 77 end
GameConfiguration={GetValue=function()return -1896272000 end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function()return 'CIVILIZATION_SUMERIA'end}}
counts={city_religion=0,majority=0,game_religion=0,name=0}
majorities={[1]=11,[2]=8,[3]=11}
names={[11]='Taoism',[8]='Protestantism',[0]='Pantheon'}
Game.GetReligion=function()
 counts.game_religion=counts.game_religion+1
 return{GetName=function(_,id)counts.name=counts.name+1;return names[id]end}
end
owned={}
for i,id in ipairs({65536,131073,196610})do
 local pos,full=i,id
 local clone={};for key,value in pairs(city)do clone[key]=value end
 clone.GetID=function()return full end
 clone.GetName=function()return ({'Uruk','Eridu','Bad-tibira'})[pos]end
 clone.GetX=function()return pos end
 clone.GetReligion=function()
  counts.city_religion=counts.city_religion+1
  return{GetMajorityReligion=function()counts.majority=counts.majority+1;return majorities[pos]end}
 end
 owned[i]=clone
end
Players[0].GetCities=function()return{Members=function()return ipairs(owned)end}end
''' + patch)

    async def execute_write(self, source, timeout=None):
        self.calls.append(source)
        return await super().execute_write(source)


def read(conn):
    values, _ = asyncio.run(GameState(conn).get_cities())
    assert len(conn.calls) == 1 and conn.lua.eval("native_requests") == 0
    return values


def test_missing_name_preserves_known_native_id():
    values = read(MajorityConn("names[8]=nil"))
    assert values[1].religion_majority_id == 8 and values[1].religion_majority_name is None
    assert "Religion:name unknown (id:8)" in narrate.narrate_cities(values)


STDIO_DRIVER = '''
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[2])
from test_city_religion_majority import MajorityConn
from civ_mcp import server
conn=MajorityConn();conn.is_connected=True
def persist():
 Path(sys.argv[1]).write_text(json.dumps({'queries':len(conn.calls),
  'counts':dict(conn.lua.globals().counts.items()),'writes':conn.lua.eval('native_requests'),
  'pending':game.pending_action_summary}))
async def disconnect():persist()
conn.disconnect=disconnect
server.GameConnection=lambda:conn
game=server.GameState(conn)
server.GameState=lambda connection:game
class Logger:
 async def log_tool_call(self,*args):persist()
server.GameLogger=Logger
server.runtime_directory=lambda:Path(sys.argv[1]).resolve().parent / "runtime-journal"
server.main()
'''


def test_named_city_list_real_stdio_shows_each_majority_without_an_extra_query(tmp_path):
    from io import StringIO
    from pathlib import Path
    import sys
    from mcp import StdioServerParameters
    from civ_api import serve
    from civ_api import Evidence
    project = Path(__file__).resolve().parents[1]
    driver = tmp_path / "driver.py"
    driver.write_text(STDIO_DRIVER)
    receipt = tmp_path / "receipt.json"
    evidence = Evidence(project, ["city-majority-stdio"], str(tmp_path / "evidence"))
    state, events = {}, []
    status = asyncio.run(serve(evidence, state, offline=False, timeout=5,
        source=StringIO("city list\npending\nquit\n"), emit=events.append,
        server=StdioServerParameters(command=sys.executable,
            args=[str(driver), str(receipt), str(project / "tests")], cwd=str(project))))
    engine = json.loads(receipt.read_text())
    assert status == "PASS" and state["tool_calls"] == 1
    assert engine["queries"] == 1 and engine["writes"] == 0 and engine["pending"] is None
    assert engine["counts"] == {"city_religion": 3, "majority": 3, "game_religion": 1, "name": 2}
    result = next(row for row in events if row["event"] == "tool_result" and row["tool"] == "get_cities")
    text = next(row["text"] for row in result["result"]["content"] if row["type"] == "text")
    assert "Religion:Taoism (id:11)" in text and "Religion:Protestantism (id:8)" in text
