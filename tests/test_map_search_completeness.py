"""A partial map scan preserves sightings without claiming a complete count."""

from test_public_reports import execute
from test_resource_plot_facts import MAP


def assert_incomplete(value, observed):
    assert value['status'] == 'partial'
    assert value['count_complete'] is False
    assert value['observed_total'] == observed
    assert value['total'] is None and value['truncated'] is None
    assert value['unknown_fields']


def test_later_village_getter_exception_keeps_earlier_and_later_sightings():
    value, _ = execute('map-search', MAP + '''
Map.GetPlotCount=function()return 5 end
PlayersVisibility[0].IsVisible=function()return true end
GameInfo.Improvements[1]={ImprovementType='IMPROVEMENT_GOODY_HUT',Name='村庄',Goody=1}
Map.GetPlotByIndex=(function(old)return function(i)local plot=old(i)
 plot.GetImprovementType=function()if i==3 then error('hut unavailable')end;return 1 end
 return plot end end)(Map.GetPlotByIndex)
''', search_kind='village')
    assert_incomplete(value, 3)
    assert [row['x'] for row in value['data']['locations']] == [1, 2, 4]


def test_missing_resource_visibility_means_matching_total_is_unknown():
    value, _ = execute('map-search', MAP + '''
Players[0].GetResources=function()return{IsResourceVisible=function()return nil end}end
''')
    assert_incomplete(value, 0)
    assert value['data']['locations'] == []


def test_unknown_revealed_state_cannot_establish_complete_empty_search():
    value, _ = execute('map-search', MAP + '''
PlayersVisibility[0].IsRevealed=function()return nil end
''')
    assert_incomplete(value, 0)
    assert value['data']['locations'] == []
