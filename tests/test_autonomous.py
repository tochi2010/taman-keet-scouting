import copy
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from backend import autonomous as store
from backend.db import connect,init_db
from capture.autonomous import homography,project,detect_start,validate_config,analyze
from integrations.drive_bridge import fictional_result_example,validate_result


def route():
    return {'matchId':'partido_000000000000','teamNumber':3933,'alliance':'red','source':'test',
        'event':'TEST','matchNumber':'1','autoStartMp4Seconds':7.5,'track':[
            {'second':round(7.5+i/4,2),'phase':'AUTO','x':10+i/4,'y':20,'confidence':.9,'evidence':'test'} for i in range(121)],
        'gaps':[],'actions':[],'outcomes':{'autoPark':None},'calibration':None}


def test_migration_repeatable_and_revision_dedup():
    init_db();r=route();first=store.save_route(r)
    assert store.save_route(r)==first
    r['track'][0]['x']=9
    assert store.save_route(r)!=first
    assert len(store.routes(team=3933))==1
    assert len(store.routes(team=3933,revisions=True))==2
    with connect() as c:
        rows=c.execute('SELECT mp4_second,relative_second FROM autonomous_points WHERE route_id=? ORDER BY ordinal',(first,)).fetchall()
        assert tuple(rows[0])==(7.5,0)
        assert tuple(rows[-1])==(37.5,30)


@pytest.mark.parametrize('change',[lambda r:r['track'][0].update(x=101),lambda r:r['track'][0].update(x=float('nan')),lambda r:r['track'][0].update(second=0),lambda r:r['track'][0].update(confidence=2),lambda r:r['track'][0].update(phase='TELEOP')])
def test_rejects_invalid_evidence_coordinates_or_phase(change):
    r=route();change(r)
    with pytest.raises(ValueError):store.save_route(r)


def test_gaps_never_join_distance_or_coverage():
    r=route();r['track']=[r['track'][0],r['track'][-1]]
    assert store.distance(r)==0
    assert not store.coverage(r)['complete']
    assert store.statistics([r])['averageObservedDistance'] is None
    r=route();r['gaps']=[{'start':10,'end':20,'reason':'OCCLUSION'}]
    assert len(store.segments(r['track'],r['gaps']))>1
    assert not store.coverage(r)['complete']


def test_unknown_start_does_not_assume_zero():
    r=route();r['autoStartMp4Seconds']=None
    assert store.coverage(r)['complete'] is False
    assert store.statistics([r])['valid']==0
    assert store.heatmap([r])==[]


def test_homography_rotated_field():
    matrix=homography({'cameraPoints':[[.9,.9],[.1,.9],[.1,.1],[.9,.1]]})
    assert project(matrix,.9,.9)==pytest.approx([0,0],abs=.001)
    assert project(matrix,.5,.5)==pytest.approx([50,50],abs=.001)
    assert project(matrix,0,0) is None
    with pytest.raises(ValueError):homography({'cameraPoints':[[0,0],[.1,.1],[.2,.2],[.3,.3]]})


def test_start_requires_countdown_not_frozen_pre_match():
    reading=lambda t:{'timer':t,'match_number':'1','teams':[1,2,3,4],'text':'MATCH 1'}
    assert detect_start([(0,reading(150)),(1,reading(150))]) is None
    result=detect_start([(9,reading(149)),(10,reading(148))])
    assert result['second']==8
    assert detect_start([(9,reading(149)),(10,reading(148))],audio=50) is None
    assert detect_start([(9,reading(149)),(10,reading(148))],audio=8)['confidence']==.9


def test_normalization_rotates_only_blue_and_preserves_timestamps():
    r=route();r['alliance']='blue'
    n=store.normalized(r,True)
    assert n['track'][0]['x']==90 and n['track'][0]['y']==80
    assert n['track'][0]['second']==7.5
    assert r['track'][0]['x']==10


def test_comparison_uses_real_start_offsets_and_observed_time():
    a=route();b=copy.deepcopy(a)
    b['autoStartMp4Seconds']=100
    for p in b['track']:p['second']+=92.5
    assert len(store.compare(a,b)['interferences'])==121
    b['track']=[dict(p,second=p['second']+.2) for p in b['track'][:1]]
    assert store.compare(a,b)['interferences'][0]['relativeSecond']==.25
    b['track'][0]['second']=200
    assert store.compare(a,b)['interferences']==[]


def test_physical_distance_requires_valid_dimensions():
    r=route()
    assert store.distance(r,True) is None
    r['calibration']={'valid':True,'physicalWidth':360,'physicalHeight':360,'unit':'cm'}
    assert store.distance(r,True)==pytest.approx(108)
    r['calibration']['valid']=False
    assert store.distance(r,True) is None


def test_incomplete_routes_do_not_become_failures_or_extra_matches():
    r=route();r['track']=r['track'][:5]
    duplicate=dict(r,source='other')
    stats=store.statistics([r,duplicate])
    assert stats['matches']==1
    assert stats['incomplete']==1
    assert stats['parkingFrequency'] is None
    assert stats['averageObservedDistance'] is None


def test_old_gemini_contract_still_imports_and_new_start_is_preserved():
    r=fictional_result_example()
    assert validate_result(r,r['matchId'],r['replyToken'],160)['robots'][0]['track']==r['robots'][0]['track']
    r['autoStartMp4Seconds']=.5
    r['autoStartEvidence']={'seconds':[.5,1.5],'source':'clock','confidence':.9}
    analysis=validate_result(r,r['matchId'],r['replyToken'],160)
    assert analysis['autoStartMp4Seconds']==.5
    r['robots'][0]['track'][0]['second']=0
    with pytest.raises(ValueError,match='período real'):validate_result(r,r['matchId'],r['replyToken'],160)


def test_local_tracker_synthetic_video_and_camera_cut(tmp_path):
    # Synthetic input tests coordinate and discontinuity handling, not robot accuracy.
    clip=tmp_path/'synthetic.avi'
    writer=cv2.VideoWriter(str(clip),cv2.VideoWriter_fourcc(*'MJPG'),20,(320,240))
    rng=np.random.default_rng(4)
    patch=rng.integers(0,255,(35,35,3),dtype=np.uint8)
    for i in range(60):
        frame=np.zeros((240,320,3),dtype=np.uint8)
        frame[100:135,70+i//4:105+i//4]=patch
        if i>=40:frame[:]=255
        writer.write(frame)
    writer.release()
    config={'cameraPoints':[[0,0],[1,0],[1,1],[0,1]],'second':0,'autoStartMp4Seconds':0,'startEvidence':'synthetic known start','evidence':'synthetic fixture',
        'robots':[{'teamNumber':3933,'alliance':'red','box':[70/320,100/240,105/320,135/240],'evidence':'synthetic fixture'}]}
    result=analyze(clip,'partido_000000000000',config,{})
    r=result['routes'][0]
    assert len(r['track'])>=3
    assert all(0<=p['second']<2 for p in r['track'])
    assert r['gaps']
    assert r['calibration']['valid'] is False
    assert all(0<=p['x']<=100 and 0<=p['y']<=100 for p in r['track'])


def test_export_api_formats_and_physical_gate():
    from fastapi.testclient import TestClient
    from backend.app import app
    client=TestClient(app)
    rid=store.save_route(route())
    assert client.get(f'/api/autonomous/routes/{rid}/export/json').json()['track'][0]['second']==7.5
    assert 'relative_second' in client.get(f'/api/autonomous/routes/{rid}/export/csv').text
    assert '<svg' in client.get(f'/api/autonomous/routes/{rid}/export/svg').text
    assert client.get(f'/api/autonomous/routes/{rid}/export/png').content.startswith(b'\x89PNG')
    assert client.get(f'/api/autonomous/routes/{rid}/export/pedro').status_code==409
    assert client.get('/api/autonomous/routes?team=3933&event=OTHER').json()==[]


def test_job_survives_new_connections():
    from capture.autonomous import enqueue,job,write_job
    enqueue('partido_000000000000',{'test':True})
    write_job('partido_000000000000','NEEDS_CALIBRATION',{'routes':[]})
    init_db()
    assert job('partido_000000000000')['state']=='NEEDS_CALIBRATION'
    assert job('partido_000000000000')['config']['test'] is True


def test_complete_local_route_combines_gemini_actions_without_double_counting():
    local=route();local['actions']=[{'type':'STOP','second':8}]
    gemini=copy.deepcopy(local);gemini['source']='gemini-web'
    gemini['track']=gemini['track'][:5]
    gemini['actions']=[{'type':'LAUNCH','second':12,'completed':True}]
    stats=store.statistics([local,gemini,copy.deepcopy(gemini)])
    assert stats['matches']==1
    assert stats['actionsCompleted']=={'LAUNCH':1}
    assert stats['averageFirstActionSeconds']==4.5
