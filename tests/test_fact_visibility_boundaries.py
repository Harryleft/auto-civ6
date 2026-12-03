"""Current dynamic observations must not depend on hidden or missing facts."""
import pytest
from test_settle_advice_scope import SettleConn, read


def target(conn, x=10):
    return next(c for c in read(conn) if c.x==x and c.y==0)


@pytest.mark.parametrize('resource_class,prefix',[('RESOURCECLASS_ARTIFACT','A:'),('RESOURCECLASS_MODDED','?:')])
def test_settlement_resource_classes_do_not_default_to_bonus(resource_class,prefix):
    conn=SettleConn();conn.lua.globals().resource_class=resource_class
    conn.lua.execute('''
GameInfo.Resources[1]={ResourceType='RESOURCE_ANTIQUITY_SITE',ResourceClassType=resource_class}
Players[0].GetResources=function()return{IsResourceVisible=function()return true end}end
local original=Map.GetPlot
Map.GetPlot=function(x,y)local p=original(x,y);if p and x==10 then p.GetResourceType=function()return 1 end end;return p end
''')
    assert target(conn).resources==[prefix+'ANTIQUITY_SITE']
