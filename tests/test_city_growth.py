"""Native growth getters through GameState; never recompute engine rules."""
import asyncio
import json

from civ_api import GameState
from test_public_reports import engine


class GrowthConn:
    def __init__(self, extra=''):
        self.lua,self.output=engine('''
turn=200;calls=0
Game.GetCurrentGameTurn=function()return turn end
GameInfo.Yields={};for i,k in ipairs({'FOOD','PRODUCTION','GOLD','SCIENCE','CULTURE','FAITH'})do GameInfo.Yields['YIELD_'..k]={Index=i-1}end
g={GetFoodSurplus=function()return 8 end,GetFood=function()return 24 end,GetGrowthThreshold=function()return 93 end,
 GetTurnsUntilGrowth=function()return 41 end,GetTurnsUntilStarvation=function()return -1 end,
 GetHousing=function()return 12 end,GetAmenities=function()return 5 end,GetAmenitiesNeeded=function()return 6 end,
 GetHappinessGrowthModifier=function()return -15 end,GetHappinessNonFoodYieldModifier=function()return -10 end,
 GetHousingGrowthModifier=function()return .25 end,GetOccupationGrowthModifier=function()return 1 end,
 GetLoyaltyGrowthModifier=function()return 1 end,GetOtherGrowthModifier=function()return 0 end,
 GetOverallGrowthModifier=function()return .2125 end}
source_reads=0
for _,name in ipairs({'GetHousingFromWater','GetHousingFromBuildings','GetHousingFromImprovements','GetHousingFromDistricts','GetHousingFromCivics','GetHousingFromGreatPeople','GetHousingFromStartingEra','GetHousingFromGreatWorks',
 'GetAmenitiesFromLuxuries','GetAmenitiesFromEntertainment','GetAmenitiesFromCivics','GetAmenitiesFromGreatPeople','GetAmenitiesFromCityStates','GetAmenitiesFromReligion','GetAmenitiesFromNationalParks','GetAmenitiesFromStartingEra','GetAmenitiesFromImprovements','GetAmenitiesFromGovernors','GetAmenitiesFromDistricts','GetAmenitiesFromNaturalWonders','GetAmenitiesFromTraits','GetAmenitiesLostFromWarWeariness','GetAmenitiesLostFromBankruptcy'})do
 g[name]=function()source_reads=source_reads+1;return 0 end
end
g.GetHousingFromWater=function()source_reads=source_reads+1;return 2 end
g.GetHousingFromBuildings=function()source_reads=source_reads+1;return 10 end
g.GetHousingFromImprovements=function()source_reads=source_reads+1;return .5 end
g.GetAmenitiesFromLuxuries=function()source_reads=source_reads+1;return 6 end
g.GetAmenitiesLostFromWarWeariness=function()source_reads=source_reads+1;return -1 end
city={GetID=function()return 262147 end,GetOwner=function()return 0 end,GetName=function()return '乌尔|100%\\n本城'end,
 GetGrowth=function()return g end,GetPopulation=function()return 12 end,GetYield=function()return 32 end,IsOccupied=function()return false end,
 GetYieldToolTip=function(_,i)return '来源|'..i..'\\n100%'end,GetHousingAdvice=function()return '住房建议'end,GetAmenityAdvice=function()return '宜居度建议'end}
Players[0].GetCities=function()return {Members=function()return ipairs({city})end}end
'''+extra)
        self.calls=0

    async def execute_write(self,code,**options):
        self.calls+=1;self.output.clear();self.lua.execute(code);return list(self.output)


def read(conn,city_id=None,view='structured'):
    return asyncio.run(GameState(conn).get_city_growth(city_id,view))


def test_evidence_preserves_tooltips_and_brief_has_units_and_all_limiters():
    e=read(GrowthConn(),262147,'evidence');b=read(GrowthConn(),262147,'brief')
    assert len(e['cities'][0]['yield_tooltips'])==6
    assert e['cities'][0]['yield_tooltips']['SCIENCE']=='来源|3\n100%'
    for token in ('41t','housing x0.25','loyalty x1','occupation x1','happiness -15%','other fraction 0','balance -1'):
        assert token in b['report']
    assert len(json.dumps(b,ensure_ascii=False))<len(json.dumps(e,ensure_ascii=False))


def test_scope_mismatch_or_unknown_city_discards_city_facts():
    assert read(GrowthConn(),65536)['cities'] is None
    d=read(GrowthConn('city.GetPopulation=function()turn=201;return 12 end'))
    assert d['status']=='unknown' and d['cities'] is None
    assert read(GrowthConn('city.GetOwner=function()return 1 end'))['cities'] is None


def test_pending_rejected_before_any_native_io():
    conn=GrowthConn();game=GameState(conn);game._pending_load=True
    d=asyncio.run(game.get_city_growth())
    assert d['status']=='blocked' and conn.calls==0
