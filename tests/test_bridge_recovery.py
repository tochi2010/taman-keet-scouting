import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend.config import settings
from integrations import web_queue_local as q
from integrations.drive_bridge import atomic_json,read_json
from integrations.bridge_recovery import BridgeJournal,conversation_url,safe_error
from integrations import resilient_bridge as bridge

MID='partido_123456abcdef'
WORKER='a'*48
URL='https://gemini.google.com/app/abcdef123456'


@pytest.fixture
def claimed(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,'analysis_mode','GEMINI_WEB_LOCAL')
    monkeypatch.setattr(settings,'recordings_dir',str(tmp_path))
    path=tmp_path/(MID+'.json');path.with_suffix('.mp4').write_bytes(b'fixture')
    report={'source':'fixture','clip_duration':180,'analysis_mode':'GEMINI_WEB_LOCAL','analysis':None}
    atomic_json(path,report);q.enqueue(path,report);q.tick()
    return path,q.claim_next(worker_id=WORKER)


def test_restart_recovers_same_claim_and_rejects_second_worker(claimed):
    path,job=claimed
    resumed=q.claim_next(worker_id=WORKER)
    assert resumed['claimId']==job['claimId']
    assert q.claim_next(worker_id='b'*48) is None
    assert q.claim_next() is None


def test_checkpoint_survives_failure_and_new_claim_without_uploading_again(claimed):
    path,job=claimed
    cp={'phase':'FULL_PENDING','conversationUrl':URL,'sendIntent':True,'submitted':True,'previousResponses':1}
    q.checkpoint_agent_job(path,job['claimId'],cp)
    q.fail_agent_job(path,job['claimId'],'TargetClosedError',recoverable=True)
    report=read_json(path)
    assert report['web_job']['state']=='QUEUED'
    report['web_job']['retry_at']=0;atomic_json(path,report);q.tick()
    resumed=q.claim_next(worker_id=WORKER)
    assert resumed['checkpoint']==cp and resumed['claimId']!=job['claimId']


def test_ambiguous_send_holds_only_that_match_instead_of_resending_it(claimed):
    path,job=claimed
    q.checkpoint_agent_job(path,job['claimId'],{'phase':'AUTO_PENDING','sendIntent':True,'submitted':False})
    q.fail_agent_job(path,job['claimId'],'Browser closed',recoverable=True)
    assert read_json(path)['web_job']['state']=='AWAITING_USER'
    assert q.claim_next(worker_id=WORKER) is None


def test_checkpoint_heartbeat_extends_lease_and_is_owned(claimed):
    path,job=claimed
    with pytest.raises(ValueError):q.checkpoint_agent_job(path,'wrong',{'phase':'UPLOADED'})
    q.checkpoint_agent_job(path,job['claimId'],{'phase':'UPLOADED'})
    assert read_json(path)['web_job']['agent_heartbeat']>0


def test_final_result_replay_is_idempotent_after_lost_http_ack(claimed):
    path,job=claimed
    raw={'matchId':MID,'replyToken':read_json(path)['web_job']['token'],'robots':[]}
    calls=[]
    def handler(request):
        calls.append(request)
        q.complete_agent_job(path,job['claimId'],raw)
        if len(calls)==1:raise httpx.ReadTimeout('Acknowledgment lost',request=request)
        return httpx.Response(202,json={'state':'RECEIVED'})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response=bridge.local_request(client,'POST','http://localhost/complete',pause=lambda _:None,json=raw)
    assert response.status_code==202 and len(calls)==2
    assert read_json(path.with_suffix('.gemini-result'))==raw
    assert read_json(path)['web_job']['state']=='RECEIVED'
    with pytest.raises(ValueError):q.complete_agent_job(path,job['claimId'],dict(raw,notes='different'))


def test_manual_retry_creates_a_new_generation_and_retains_checkpoint_history(claimed):
    path,job=claimed
    q.checkpoint_agent_job(path,job['claimId'],{'phase':'FULL_PENDING','conversationUrl':URL})
    q.fail_agent_job(path,job['claimId'],'review required',needs_user=True)
    q.retry_job(path)
    saved=read_json(path)['web_job']
    assert saved['agent_generation']==1
    assert 'agent_checkpoint' not in saved
    assert saved['agent_checkpoint_history'][0]['conversationUrl']==URL


def test_outbox_survives_restart_but_never_reuses_another_token(tmp_path):
    j=BridgeJournal(tmp_path)
    raw={'matchId':MID,'replyToken':'token','robots':[]}
    j.result(MID,'token',raw,'claim')
    restarted=BridgeJournal(tmp_path)
    assert restarted.pending_result(MID,'token')==raw
    assert restarted.pending_result(MID,'other') is None
    restarted.save(MID,'token',delivered=True)
    assert restarted.pending_result(MID,'token') is None
    assert len(list(tmp_path.glob('*-response-*.json')))==1


def test_new_generation_does_not_replay_an_old_outbox(tmp_path):
    j=BridgeJournal(tmp_path);j.result(MID,'token',{'matchId':MID,'replyToken':'token'},'old')
    agent=SimpleNamespace(BASE='http://localhost',touch_status=lambda:None)
    cp=bridge.Checkpoint(agent,None,j,{'id':MID,'claimId':'new','generation':1,'checkpoint':{}},'token')
    assert cp.value=={} and j.pending_result(MID,'token') is None
    assert len(list(tmp_path.glob('*-response-*.json')))==1


def test_recovering_a_pending_conversation_does_not_click_send(monkeypatch):
    calls=[]
    cp=SimpleNamespace(value={'phase':'FULL_PENDING','sendIntent':True,'conversationUrl':URL},job={'id':MID})
    agent=SimpleNamespace(report_status=lambda *a:None)
    monkeypatch.setattr(bridge,'wait_response',lambda *a,**kw:(calls.append(kw) or {'redScore':0}))
    result=bridge.stage(object(),agent,cp,'FULL_PENDING','must not resend','full',10)
    assert result=={'redScore':0} and calls[0]['resume'] is True


def test_send_intent_is_durable_before_a_lost_browser_ack(monkeypatch):
    events=[]
    class CP:
        value={};job={'id':MID}
        def save(self,page,**values):self.value.update(values,conversationUrl=URL);events.append('checkpoint')
    class Send:
        first=None
        def __init__(self):self.first=self
        def click(self,**kw):events.append('send');raise bridge.BrowserError('Target closed after click')
    page=SimpleNamespace(get_by_role=lambda *a,**kw:Send())
    box=SimpleNamespace(fill=lambda *a,**kw:events.append('fill'))
    agent=SimpleNamespace(composer=lambda p:box,report_status=lambda *a:None,stopping=lambda:False)
    monkeypatch.setattr(bridge,'wait_ready',lambda *a:None)
    monkeypatch.setattr(bridge,'responses',lambda p:SimpleNamespace(count=lambda:0))
    cp=CP()
    with pytest.raises(bridge.BrowserError):bridge.stage(page,agent,cp,'AUTO_PENDING','prompt','auto',10)
    assert events==['fill','checkpoint','send']
    assert cp.value['sendIntent'] is True
    monkeypatch.setattr(bridge,'wait_response',lambda *a,**kw:{'limitations':[]})
    bridge.stage(page,agent,cp,'AUTO_PENDING','prompt','auto',10)
    assert events.count('send')==1


def test_institutional_login_waits_without_navigating_or_submitting(monkeypatch):
    events=[];ticks=[0]
    page=SimpleNamespace(url='https://institution.example/sso?SAMLRequest=private',is_closed=lambda:False)
    agent=SimpleNamespace(stopping=lambda:ticks[0]>=3,report_status=lambda state,*a:events.append(state),pause=lambda s:ticks.__setitem__(0,ticks[0]+1))
    monkeypatch.setattr(bridge,'app_ready',lambda *a:False)
    monkeypatch.setattr(bridge,'sign_in_visible',lambda p:False)
    monkeypatch.setattr(bridge,'challenge_visible',lambda p:False)
    with pytest.raises(bridge.BridgeStopped):bridge.wait_ready(page,agent)
    assert events==['LOGIN_REQUIRED']*3


def test_http_retries_are_bounded_and_forbidden_actions_do_not_retry():
    count=[0]
    def handler(request):count[0]+=1;return httpx.Response(503)
    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(httpx.HTTPStatusError):bridge.local_request(c,'GET','http://local',pause=lambda _:None)
    assert count[0]==4
    count[0]=0
    def denied(request):count[0]+=1;return httpx.Response(403)
    with httpx.Client(transport=httpx.MockTransport(denied)) as c:
        with pytest.raises(httpx.HTTPStatusError):bridge.local_request(c,'GET','http://local',pause=lambda _:None)
    assert count[0]==1


@pytest.mark.parametrize('value',[URL,URL+'?unused=private#fragment','https://gemini.google.com/u/1/app/abcdef123456'])
def test_recovery_urls_are_limited_to_gemini_conversations(value):
    assert conversation_url(value).startswith('https://gemini.google.com/')
    assert '?' not in conversation_url(value)


@pytest.mark.parametrize('value',['https://accounts.google.com/login?token=secret','https://evil.example/app/abcdef123456','https://gemini.google.com/app','file:///private'])
def test_authentication_and_unrelated_urls_are_never_saved_as_conversations(value):
    assert conversation_url(value) is None


def test_saml_secrets_are_not_copied_into_diagnostic_errors():
    message=safe_error(RuntimeError('Navigation interrupted https://institution.example/sso?SAMLRequest=secret&RelayState=private'))
    assert 'secret' not in message and 'private' not in message and '?' not in message


def test_supervisor_restarts_dead_worker_with_backoff_and_respects_stop(tmp_path,monkeypatch):
    from integrations import browser_manager as m
    monkeypatch.setattr(m,'HOME',tmp_path)
    monkeypatch.setattr(m,'PROCESS',SimpleNamespace(poll=lambda:1))
    monkeypatch.setattr(m,'RESTARTS',0);monkeypatch.setattr(m,'RETRY_AT',0)
    calls=[]
    def launch():calls.append('launch');monkeypatch.setattr(m,'PROCESS',SimpleNamespace(poll=lambda:None))
    monkeypatch.setattr(m,'_launch',launch)
    atomic_json(tmp_path/'bridge-enabled.json',{'enabled':True})
    assert m.supervise_once(100) is False
    assert m.supervise_once(104) is False
    assert m.supervise_once(106) is True
    assert calls==['launch'] and m.RESTARTS==1
    m.stop();monkeypatch.setattr(m,'PROCESS',SimpleNamespace(poll=lambda:1))
    assert m.supervise_once(500) is False and calls==['launch']


def test_whole_worker_recovers_browser_crash_and_delivers_same_match(claimed,tmp_path,monkeypatch):
    path,previous=claimed
    # Return the fixture claim to READY so the real worker loop can own it.
    report=read_json(path);report['web_job']['state']='READY';atomic_json(path,report)
    finished=[False];contexts=[];states=[];attempts=[]
    class Page:
        url=URL
        def is_closed(self):return False
    class Context:
        pages=[]
        def new_page(self):return Page()
        def close(self):pass
    class Driver:
        chromium=None
        def __init__(self):self.chromium=self
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def launch_persistent_context(self,*a,**kw):c=Context();contexts.append(c);return c
    monkeypatch.setattr(bridge,'sync_playwright',Driver)
    real_client=httpx.Client
    def handler(request):
        payload=json.loads(request.content) if request.content else {}
        if request.url.path.endswith('/next'):
            q.tick();return httpx.Response(200,json={'job':q.claim_next(worker_id=request.headers['X-Scouting-Worker'])})
        if request.url.path.endswith('/checkpoint'):
            return httpx.Response(200,json={'checkpoint':q.checkpoint_agent_job(path,payload['claimId'],payload['checkpoint'])})
        if request.url.path.endswith('/fail'):
            q.fail_agent_job(path,payload['claimId'],payload['error'],recoverable=True)
            report=read_json(path);report['web_job']['retry_at']=0;atomic_json(path,report)
            return httpx.Response(202,json={})
        if request.url.path.endswith('/complete'):
            q.complete_agent_job(path,payload['claimId'],payload['result']);finished[0]=True
            return httpx.Response(202,json={'state':'RECEIVED'})
        raise AssertionError(request.url)
    monkeypatch.setattr(bridge.httpx,'Client',lambda **kw:real_client(transport=httpx.MockTransport(handler),**kw))
    def analyze(page,agent,cp):
        attempts.append(cp.job['id'])
        if len(attempts)==1:
            cp.save(page,phase='FULL_PENDING',sendIntent=True,submitted=True)
            raise bridge.BrowserError('TargetClosedError injected')
        assert cp.value['conversationUrl']==URL and cp.value['phase']=='FULL_PENDING'
        return {'matchId':MID,'replyToken':cp.token,'redScore':None,'robots':[]}
    monkeypatch.setattr(bridge,'analyze',analyze)
    agent=SimpleNamespace(PROFILE=tmp_path/'profile',BASE='http://local/api/gemini-web-local',HEADERS={},
        LOG=SimpleNamespace(warning=lambda *a:None),stopping=lambda:finished[0],touch_status=lambda:None,
        pause=lambda _:None,report_status=lambda state,*a:states.append(state))
    bridge.run(agent)
    assert attempts==[MID,MID] and len(contexts)==2
    assert 'RECOVERING' in states
    assert read_json(path)['web_job']['state']=='RECEIVED'
    assert path.with_suffix('.mp4').read_bytes()==b'fixture'


def test_finished_malformed_reply_triggers_correction_without_waiting_eight_minutes(monkeypatch):
    tick=[0]
    monkeypatch.setattr(bridge,'time',SimpleNamespace(monotonic=lambda:tick[0]))
    monkeypatch.setattr(bridge,'sign_in_visible',lambda p:False)
    monkeypatch.setattr(bridge,'challenge_visible',lambda p:False)
    reply=SimpleNamespace(inner_text=lambda **kw:'{"matchId":"partido_123456abcdef","robots":[')
    items=SimpleNamespace(count=lambda:1,last=reply)
    monkeypatch.setattr(bridge,'responses',lambda p:items)
    page=SimpleNamespace(is_closed=lambda:False,url=URL,get_by_role=lambda *a,**kw:SimpleNamespace(all=lambda:[]))
    cp=SimpleNamespace(job={'id':MID},token='token',value={'phase':'FULL_PENDING'},sync=lambda p:None)
    agent=SimpleNamespace(stopping=lambda:False,extract_result=lambda *a,**kw:None,pause=lambda _:tick.__setitem__(0,tick[0]+1))
    with pytest.raises(bridge.IncompleteReply):bridge.wait_response(page,agent,cp,'full',0,480)
    assert tick[0]<=21


def test_one_corrupted_queue_file_does_not_hide_other_jobs(claimed):
    path,job=claimed
    atomic_json(path.parent/'partido_aaaaaaaaaaaa.json',[])
    atomic_json(path.parent/'partido_bbbbbbbbbbbb.json',{'analysis_mode':'GEMINI_WEB_LOCAL','web_job':'broken'})
    assert [p for p,r in q.jobs()]==[path]


def test_missing_mp4_isolated_without_blocking_the_next_job(claimed):
    path,job=claimed
    report=read_json(path);report['web_job']['state']='READY';atomic_json(path,report)
    path.with_suffix('.mp4').unlink()
    other=path.parent/'partido_cccccccccccc.json'
    other.with_suffix('.mp4').write_bytes(b'next fixture')
    atomic_json(other,{'source':'fixture','clip_duration':180,'analysis_mode':'GEMINI_WEB_LOCAL','analysis':None})
    q.enqueue(other,read_json(other));q.tick()
    claimed_next=q.claim_next(worker_id=WORKER)
    assert claimed_next['id']==other.stem
    assert read_json(path)['web_job']['state']=='AWAITING_USER'


def test_start_during_a_cooperative_stop_can_restart_after_worker_exit(tmp_path,monkeypatch):
    from integrations import browser_manager as m
    monkeypatch.setattr(m,'HOME',tmp_path);monkeypatch.setattr(m,'PROCESS',SimpleNamespace(poll=lambda:0))
    monkeypatch.setattr(m,'RETRY_AT',0);monkeypatch.setattr(m,'RESTARTS',0)
    atomic_json(tmp_path/'bridge-enabled.json',{'enabled':True})
    (tmp_path/'gemini-bridge-stop').touch()
    launched=[]
    monkeypatch.setattr(m,'_launch',lambda:launched.append(True))
    m.supervise_once(100)
    assert m.supervise_once(106) is True and launched==[True]


def test_local_dashboard_is_not_mistaken_for_an_authentication_redirect():
    assert bridge.auth_destination('http://127.0.0.1:8002/app/') is False
    assert bridge.auth_destination('http://localhost:5173/') is False
    assert bridge.auth_destination('https://institution.example/sso') is True
