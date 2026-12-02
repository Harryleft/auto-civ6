"""Great Person prices and eligibility through the real query and action seams."""
import asyncio

from civ_api import GameState
from civ_api import narrate_great_people
from test_great_person_pool_confirmation import GreatPeopleConn


def connection():
    conn=GreatPeopleConn()
    conn.lua.execute('''
GameInfo.GreatPersonClasses={[3]={Name='Scientist'}}
GameInfo.Eras={[0]={Name='Modern'}}
current[1].Era=0
GameInfo.GreatPersonIndividuals[42].GreatPersonIndividualType='GREAT_PERSON_INDIVIDUAL_EINSTEIN'
GameInfo.GreatPersonIndividualActionModifiers=function()return function()end end
GameInfo.GreatPersonIndividualBirthModifiers=function()return function()end end
''')
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_great_people())[0]


def test_independent_currency_failures_keep_other_quote_and_eligibility():
    conn=connection();conn.lua.execute("gp.GetPatronizeCost=function(_,owner,id,y)if y==2 then error('gold unknown')end;return faithCost end")
    person=read(conn)
    assert person.gold_cost is None
    assert person.faith_cost==250
    assert person.can_recruit is True
    assert 'gold unknown' in narrate_great_people([person])
    assert conn.lua.eval('#submissions')==0
