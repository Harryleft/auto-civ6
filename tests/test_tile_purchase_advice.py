"""Tile quote precision, native eligibility and exact purchase receipts."""
import asyncio

from civ_api import GameState
from civ_api import narrate_purchasable_tiles
from test_tile_purchase_confirmation import TileConn


def connection():
    conn = TileConn()
    conn.lua.execute('''
Locale={Lookup=function(v)return v end}
GameInfo.Terrains={[0]={Name='Grass'}}
GameInfo.Resources={};GameInfo.Features={};GameInfo.Technologies={}
Players[0].GetTechs=function()return {}end
for _,p in pairs(plots)do
 p.GetTerrainType=function()return 0 end;p.IsHills=function()return false end
 p.GetResourceType=function()return -1 end
end
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_purchasable_tiles(65537))


def test_unaffordable_and_native_refused_quotes_show_distinct_reasons():
    conn=connection();conn.lua.execute('balance=10;commandAllowed=false')
    tile=read(conn)[0]
    assert tile.can_purchase is False
    assert tile.reason=='INSUFFICIENT_GOLD'
    assert 'short 25.25' in narrate_purchasable_tiles([tile])
    conn.lua.execute('balance=120.5')
    tile=read(conn)[0]
    assert tile.reason=='NATIVE_INELIGIBLE'
