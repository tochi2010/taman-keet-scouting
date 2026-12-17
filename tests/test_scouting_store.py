import json
import sqlite3
import pytest
from backend import scouting_store as store
from backend.db import rows,connect

def report():
    analysis={'matchNumber':1,'redTeams':[1,2],'blueTeams':[3,4], 'redScore':None,'blueScore':0,'robots':[{'teamNumber':i,'alliance':'red' if i<3 else 'blue','autoLaunched':None if i==1 else 0,'evidence':{},'track':None} for i in range(1,5)]}
    return {'analysis':analysis,'raw_analysis':{**analysis,'replyToken':'secret'},'web_job':{'token':'secret'},'source':'authorized'}

def test_atomic_idempotent_revisions_and_null():
    r=report();p='partido_abcdef123456.json'
    assert store.persist(p,r)
    assert not store.persist(p,r)
    assert rows('SELECT COUNT(*) n FROM gemini_robots')[0]['n']==4
    assert store.matches()[0]['analysis']['redScore'] is None
    assert 'secret' not in rows('SELECT raw_json FROM gemini_matches')[0]['raw_json']
    r['analysis']['redScore']=10
    assert store.persist(p,r)
    assert rows('SELECT COUNT(*) n FROM analysis_revisions')[0]['n']==1
    assert store.teams(team=1)[0]['metrics']['autoLaunched']['mean'] is None
    assert store.teams(team=2)[0]['metrics']['autoLaunched']['mean']==0
    c=connect();assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok';c.close()

def test_invalid_roster_rolls_back():
    r=report();r['analysis']['robots'].pop()
    with pytest.raises(ValueError):store.persist('partido_abcdef123456.json',r)
    assert not store.matches()

def test_save_failure_keeps_report_and_retries(tmp_path,monkeypatch):
    from integrations import web_queue_local as q
    r=report();r['web_job']['state']='SAVING_DATABASE';p=tmp_path/'partido_abcdef123456.json'
    original=store.persist
    def fail(*a):raise sqlite3.OperationalError('locked')
    monkeypatch.setattr(store,'persist',fail);q.save_database(p,r)
    assert not r['database']['stored'] and r['web_job']['state']=='SAVING_DATABASE'
    assert json.loads(p.read_text())['raw_analysis']
    monkeypatch.setattr(store,'persist',original);q.save_database(p,r)
    assert r['database']['stored'] and r['web_job']['state']=='VALIDATED'

def test_api():
    from fastapi.testclient import TestClient
    from backend.app import app
    c=TestClient(app)
    for endpoint in ['health','dashboard','gemini/matches','gemini/teams','schema','jobs']:
        assert c.get('/api/scouting/'+endpoint).status_code==200

def test_first_optional_and_verified_routes(monkeypatch):
    from integrations import first_api
    from backend.config import settings
    monkeypatch.setattr(settings,'first_api_username',None)
    assert first_api.query('events')['available'] is False
    monkeypatch.setattr(settings,'first_api_username','user')
    monkeypatch.setattr(settings,'first_api_token','secret')
    first_api.CACHE.clear()
    calls=[]
    class Response:
        def raise_for_status(self):pass
        def json(self):return {'Matches':[]}
    class Client:
        def __init__(self,**kwargs):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def get(self,url,params):calls.append((url,params));return Response()
    monkeypatch.setattr(first_api.httpx,'Client',Client)
    assert first_api.query('scores','ABC',2026,'qual',match=2)['available']
    assert calls[0]==('https://ftc-api.firstinspires.org/v2.0/2026/scores/ABC/qual',{'matchNumber':2})


def test_historical_reconcile_idempotent(tmp_path,monkeypatch):
    from backend.config import settings
    from integrations.drive_bridge import atomic_json,fictional_result_example
    from integrations import web_queue_local as q
    monkeypatch.setattr(settings,'recordings_dir',str(tmp_path))
    raw=fictional_result_example();raw.update(matchId='partido_123456abcdef',replyToken='a'*48)
    r={'analysis_mode':'GEMINI_WEB_LOCAL','web_job':{'token':'a'*48,'state':'VALIDATED'},'clip_duration':160,'raw_analysis':raw}
    atomic_json(tmp_path/'partido_123456abcdef.json',r)
    result=store.reconcile()
    assert result['saved']==1,result
    assert store.reconcile()['unchanged']==1
    assert len(store.matches())==1
    assert rows('SELECT COUNT(*) n FROM gemini_robots')[0]['n']==4
