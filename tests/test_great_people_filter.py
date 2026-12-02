"""Current timeline membership precedes GP filters and detail getter work."""
from dataclasses import replace
import json

import pytest

from civ_api import decode_rows, great_people
from civ_api import narrate_great_people
from test_great_person_pool_confirmation import GreatPeopleConn


def frame(rows):
    return ['GP_JSON|' + json.dumps({'schema_version': 1, 'rows': rows})]


def connection():
    conn=GreatPeopleConn()
    conn.lua.execute('''
GameInfo.GreatPersonClasses={
 [3]={Name='Scientist',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'},
 [4]={Name='Admiral',GreatPersonClassType='GREAT_PERSON_CLASS_ADMIRAL'}}
GameInfo.GreatPersonIndividuals[0]={Name='Zero',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST',ActionCharges=1}
GameInfo.GreatPersonIndividuals[42]={Name='Ein|stein',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST',ActionCharges=2}
GameInfo.GreatPersonIndividuals[43]={Name='Admiral',GreatPersonClassType='GREAT_PERSON_CLASS_ADMIRAL'}
GameInfo.GreatPersonIndividuals[500]={Name='Static-only',GreatPersonClassType='GREAT_PERSON_CLASS_SCIENTIST'}
GameInfo.Eras={[0]={Name='Modern'}}
current={{Individual=0,Class=3,Cost=100,Era=0,ActionUsageText='Completed district required'},
 {Individual=42,Class=3,Cost=100,Era=0,PassiveEffectText='In range only'},
 {Individual=43,Class=4,Cost=100,Era=0}}
quote_ids={};point_classes={};condition_ids={}
local old_cost=gp.GetPatronizeCost
gp.GetPatronizeCost=function(self,owner,id,y)table.insert(quote_ids,id);return old_cost(self,owner,id,y)end
gp.GetEarnConditionsText=function(_,owner,id)table.insert(condition_ids,id);return 'native conditions'end
Players[0].GetGreatPeoplePoints=function()return {GetPointsTotal=function(_,class)table.insert(point_classes,class);return points end}end
''')
    return conn


def read(conn,**filters):
    conn.rows=[]
    conn.lua.globals().print=lambda value:conn.rows.append(str(value))
    conn.lua.execute(great_people.build_great_people_query(**filters))
    return great_people.parse_great_people_report(conn.rows)


def test_malformed_or_sparse_timeline_cannot_establish_no_current_match():
    conn=connection();conn.lua.execute('current[2]={Class=3}')
    r=read(conn,individual_id=500)
    assert r.people==[] and not r.scan_complete and r.no_current_match is None
    assert 'unknown'in narrate_great_people(r.people,report=r).lower()
    sparse=connection();sparse.lua.execute('current[2]=nil')
    r=read(sparse,individual_id=500)
    assert not r.scan_complete and r.native_total==2


def test_exhausted_native_class_filter_and_all_exhausted_timeline_are_explicit():
    conn=connection();conn.lua.execute('current={{Class=4,Cost=2147483647}}')
    r=read(conn,class_type='GREAT_PERSON_CLASS_ADMIRAL')
    assert r.scan_complete and r.no_current_match is True and r.exhausted_count==1
    assert not r.people
    r=read(conn)
    assert 'all observed classes are exhausted'in narrate_great_people(r.people,report=r)


@pytest.mark.parametrize('change',[
    'current[3]={Class=4}',
    'current[3]={Class=4,Cost=100}',
    'current[3]={Class=4,Cost=2147483647,Individual=-1}',
    'current[3]={Class=4,Cost=2147483647};GameInfo.GreatPersonClasses[4]=nil',
    'current[3]={Class=4,Cost=2147483647};current[4]=current[3]',
])
def test_unknown_or_duplicate_exhausted_shape_still_prevents_absence_proof(change):
    conn=connection();conn.lua.execute(change)
    r=read(conn,individual_id=500)
    assert not r.scan_complete and r.no_current_match is None


def test_missing_exhausted_class_row_keeps_report_incomplete():
    conn=connection();conn.lua.execute('current[3]={Class=4,Cost=2147483647}')
    r=read(conn)
    assert r.scan_complete
    truncated=frame([row for row in decode_rows(conn.rows, 'GP_JSON') if row[0] != 'GP_EXHAUSTED'])
    r=great_people.parse_great_people_report(truncated)
    assert not r.scan_complete and 'EXHAUSTED_COUNT_MISMATCH'in r.errors


def test_unknown_class_binding_and_duplicate_identity_keep_partial_known_records():
    conn=connection();conn.lua.execute('GameInfo.GreatPersonClasses[4]=nil')
    r=read(conn)
    assert [p.individual_id for p in r.people]==[0,42] and not r.scan_complete
    duplicate=connection();duplicate.lua.execute('current[3]=current[2]')
    r=read(duplicate)
    assert len({p.individual_id for p in r.people})==len(r.people)
    assert not r.scan_complete


def test_truncated_or_missing_scan_metadata_never_claims_complete_timeline():
    conn=connection();r=read(conn)
    assert r.scan_complete
    rows=decode_rows(conn.rows, 'GP_JSON')
    without_row=frame([row for row in rows if row[0] != 'GP' or row[1:3] != ['Scientist', 'Zero']])
    assert not great_people.parse_great_people_report(without_row).scan_complete
    candidates=frame([row for row in rows if row[0] == 'GP'])
    assert len(great_people.parse_great_people_response(candidates))==3
    assert not great_people.parse_great_people_report(candidates).scan_complete


def test_parsed_candidate_identity_must_match_the_echoed_native_filter():
    conn=connection();read(conn)
    rows=decode_rows(conn.rows, 'GP_JSON')
    for row in rows:
        if row[0] == 'GP_TIMELINE':
            row[5]='0'
    report=great_people.parse_great_people_report(frame(rows))
    assert not report.scan_complete and 'TIMELINE_FILTER_MISMATCH'in report.errors


def test_identical_known_balances_are_shared_but_unknown_or_changed_balances_are_not():
    r=read(connection());text=narrate_great_people(r.people,report=r)
    assert 'Shared balances in this response: gold 1000; faith 700'in text
    assert 'balance 1000'not in text and 'balance 700'not in text
    changed=[replace(p,gold_balance=900 if p.individual_id==42 else 1000)for p in r.people]
    text=narrate_great_people(changed,report=r)
    assert 'balance 900'in text and 'balance 1000'in text
    unknown=[replace(p,gold_balance=None if p.individual_id==42 else 1000)for p in r.people]
    text=narrate_great_people(unknown,report=r)
    assert 'balance unknown'in text and 'OBSERVATION_UNAVAILABLE'in text


@pytest.mark.parametrize('filters',[{'individual_id':True},{'individual_id':-1},{'individual_id':1.0},
    {'class_type':'Scientist'},{'class_type':"GREAT_PERSON_CLASS_SCIENTIST';error('write')"}])
def test_invalid_filters_are_rejected_before_native_source_construction(filters):
    with pytest.raises(ValueError):great_people.build_great_people_query(**filters)
