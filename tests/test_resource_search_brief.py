"""A domain brief shares scope without dropping decision fields or unknowns."""

from civ_api import brief


def report():
    return dict(schema_version=1,status='partial',identity=dict(turn=200,player_id=0,seed=7,civilization='CIVILIZATION_SUMERIA'),
        total=2,offset=0,limit=2,truncated=False,unknown_fields=['map.1.pillaged'],data=dict(scope='native visibility boundary',locations=[
            dict(x=-2,y=4,type='RESOURCE_TEA',name='茶',class_='unused',**{'class':'RESOURCECLASS_LUXURY'},owner_id=0,visible_now=True,
                 improvement_type='IMPROVEMENT_PLANTATION',pillaged=False,work_unit='UNIT_BUILDER',details_status='current',scope='long repeated scope'),
            dict(x=3,y=0,type='RESOURCE_SPICES',name='香料',**{'class':'RESOURCECLASS_LUXURY'},owner_id=None,visible_now=False,
                 improvement_type=None,pillaged=None,work_unit='UNIT_BUILDER',details_status='withheld_fog',scope='long repeated scope')]))


def test_differing_scope_and_future_fields_are_not_dropped():
    data=report();data['data']['locations'][1]['scope']='different native scope'
    data['data']['new_fact']={'known':False}
    out=brief(data);text=out['report']
    assert 'scope=S1'in text and 'scope=S2'in text and 'different native scope'in text
    assert out['data_extra']=={'new_fact':{'known':False}}


def test_unknown_locations_never_claim_absence():
    out=brief(dict(schema_version=1,status='unknown',data=None,error='native unavailable'))
    assert out['status']=='unknown' and out['shown'] is None
    assert 'no complete absence established'in out['report']
