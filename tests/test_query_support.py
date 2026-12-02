"""Shared wire support is exercised in the actual Lua 5.1 query readers."""

from test_city_growth import GrowthConn, read as read_growth


def test_lost_final_world_witness_returns_unknown_instead_of_mixed_city_facts():
    change = "city.GetPopulation=function()Game.GetLocalPlayer=function()error('lost world')end;return 12 end"
    result = read_growth(GrowthConn(change))
    assert result["status"] == "unknown" and result["cities"] is None
    assert result["error"] == "World identity incomplete or changed during read"
