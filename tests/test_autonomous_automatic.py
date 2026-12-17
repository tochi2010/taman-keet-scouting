import copy
import pytest
from backend import autonomous as store
from capture.autonomous import job
from integrations.autonomous_exchange import accept,prompt

MID='partido_123456abcdef'
TOKEN='a'*48


def result():
    robots=[{'teamNumber':t,'alliance':s,'track':[{'second':7+i/4,'phase':'AUTO','x':20+i,'y':30,'confidence':.9,'evidence':f'MP4 {7+i/4}s'} for i in range(4)]} for s,teams in [('red',[1001,1002]),('blue',[1003,1004])] for t in teams]
    return {'matchId':MID,'replyToken':TOKEN,'matchNumber':'1','redTeams':[1001,1002],'blueTeams':[1003,1004],
        'autoStartMp4Seconds':7,'autoStartEvidence':{'seconds':[7,8],'source':'clock-scoreboard','confidence':.9,'notes':'countdown and robot identity visible'},
        'robots':robots,'limitations':['Synthetic protocol fixture; no real match observations'],
        'autoCalibration':{'cameraPoints':[[.1,.1],[.9,.1],[.9,.9],[.1,.9]],'second':7,'evidence':'Four visible field corners, synthetic fixture','confidence':.9,
            'robots':[{'teamNumber':1001,'alliance':'red','box':[.15,.15,.25,.25],'evidence':'Visible jersey 1001 and red marker, synthetic fixture'}]}}


def test_gemini_first_pass_saves_routes_and_queues_local_without_human_input(tmp_path):
    path=tmp_path/(MID+'.json')
    r=result()
    outcome=accept(path,{'event_code':'TEST'},r,180,TOKEN)
    assert outcome['localQueued'] is True
    assert len(store.routes())==4
    saved=store.routes(team=1001)[0]
    assert saved['source']=='gemini-web-auto'
    assert saved['track'][0]['second']==7
    assert saved['autoStartMp4Seconds']==7
    assert job(MID)['state']=='QUEUED'
    assert job(MID)['config']['robots'][0]['teamNumber']==1001
    assert path.with_suffix('.autonomous-gemini-result').exists()
    assert TOKEN not in str(saved)


def test_gemini_route_works_without_local_calibration(tmp_path):
    r=result();r['autoCalibration']=None
    outcome=accept(tmp_path/(MID+'.json'),{},r,180,TOKEN)
    assert outcome['localQueued'] is False
    assert len(store.routes())==4
    assert job(MID) is None


@pytest.mark.parametrize('mutate',[
    lambda r:r.update(replyToken='b'*48),
    lambda r:r['robots'][0].update(alliance='blue'),
    lambda r:r['robots'][0]['track'][0].update(second=0),
    lambda r:r['autoCalibration']['robots'][0].update(teamNumber=99999),
    lambda r:r.update(autoStartEvidence=None),
])
def test_bad_auto_pass_never_saves_invented_routes(tmp_path,mutate):
    r=result();mutate(r)
    with pytest.raises(ValueError):accept(tmp_path/(MID+'.json'),{},r,180,TOKEN)
    assert store.routes()==[]


def test_paste_link_starts_capture_and_gemini_together(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import app
    from capture import automated
    from integrations import browser_manager
    calls=[]
    monkeypatch.setattr(automated,'start',lambda url,event:(calls.append(('capture',url)) or {'id':'test','state':'CONNECTING'}))
    monkeypatch.setattr(browser_manager,'start',lambda:(calls.append(('gemini',None)) or {'state':'STARTING'}))
    c=TestClient(app)
    response=c.post('/api/automatic/start',params={'url':'https://www.youtube.com/watch?v=sDwerHJt-Xg'},headers={'X-Scouting-Action':'automatic-scouting'})
    assert response.status_code==200
    assert [name for name,value in calls]==['capture','gemini']


def test_agent_receives_auto_before_complete_match_with_same_attachment(monkeypatch,tmp_path):
    from integrations import gemini_browser_agent as agent
    calls=[]
    class Box:
        first=None
        def __init__(self):self.first=self
        def click(self,**kw):calls.append('send')
        def count(self):return 0
    class Keyboard:
        def insert_text(self,s):calls.append('AUTO prompt' if 'primera pasada' in s else 'other')
    class Page:
        keyboard=Keyboard()
        def locator(self,s):return Box()
    class Response:
        def raise_for_status(self):pass
        def json(self):return {'state':'OBSERVATIONS_SAVED'}
    class Client:
        def post(self,url,json):calls.append(('post',url,json));return Response()
    monkeypatch.setattr(agent,'composer',lambda p:Box())
    monkeypatch.setattr(agent,'wait_for_model_result',lambda *a:result())
    monkeypatch.setattr(agent,'report_status',lambda *a:None)
    j={'id':MID,'claimId':'lease','durationSeconds':180}
    agent.autonomous_first_pass(Page(),j,TOKEN,Box(),Client())
    assert j['submitted'] is True
    assert 'AUTO prompt' in calls
    posted=next(v for v in calls if isinstance(v,tuple))
    assert posted[1].endswith('/autonomous') and posted[2]['claimId']=='lease'
