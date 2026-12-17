import pytest
from capture.scoreboard_ocr import Boundaries

def reading(timer,match='3'):
 return {'timer':timer,'match_number':match,'teams':[417,9880,23849,37028],'results':False}
def test_boundaries_use_clock_and_context():
 b=Boundaries()
 assert b.observe(10,reading(150)) is None
 assert b.observe(12,reading(150)) is None
 assert b.start is None
 b.observe(14,reading(148));assert b.start is not None
 assert b.observe(50,reading(0)) is None
 interval=b.observe(164,reading(0))
 assert interval and interval[0]<14 and interval[1]>164

def test_unrelated_clocks_do_not_create_match():
 b=Boundaries()
 for sec in range(0,30,2):b.observe(sec,{'timer':150-sec,'teams':[],'match_number':None})
 assert b.start is None

def test_existing_browser_result_extractor():
 from integrations.gemini_browser_agent import extract_result
 assert extract_result('{"matchId":"x","replyToken":"t","robots":[{},{},{},{}]}','x','t')
 assert extract_result('{"matchId":"x","replyToken":"bad","robots":[{},{},{},{}]}','x','t') is None

def test_packaged_frontend_api_prefix_and_local_action_guard():
 from fastapi.testclient import TestClient
 from backend.app import app
 c=TestClient(app)
 assert c.get('/ai-api/api/health').json()['scouting_sqlite'] is True
 assert c.post('/api/automatic/start',params={'url':'https://www.youtube.com/watch?v=sDwerHJt-Xg'}).status_code==403

def test_start_resumes_stopped_url_without_new_download_folder(monkeypatch):
 from capture import automated as a
 old={'id':'existing','url':'https://www.youtube.com/watch?v=sDwerHJt-Xg','state':'STOPPED','clips':['partido_123456abcdef'],'analysis_seconds':1000,'retries':0}
 monkeypatch.setattr(a,'jobs',lambda:[old]);monkeypatch.setattr(a,'WORKER',None)
 monkeypatch.setattr(a,'save',lambda job:None);monkeypatch.setattr(a,'start_worker',lambda:None)
 result=a.start(old['url'])
 assert result['id']=='existing' and result['analysis_seconds']==1000
 assert result['clips']==['partido_123456abcdef'] and result['retries']==1

def test_stopped_browser_process_is_not_reported_as_idle(tmp_path,monkeypatch):
 import json
 from integrations import browser_manager as b
 class Process:
  def poll(self):return 0
 monkeypatch.setattr(b,'HOME',tmp_path);monkeypatch.setattr(b,'PROCESS',Process())
 (tmp_path/'gemini-bridge-status.json').write_text(json.dumps({'state':'IDLE','message':'old'}),encoding='utf-8')
 assert b.status()['state']=='STOPPED'


def test_calibrated_physical_clock_requires_three_consistent_observations():
 b=Boundaries()
 def clock(timer):return {'timer':timer,'match_number':None,'teams':[],'results':False,'clock_context':True}
 b.observe(0,clock(150));b.observe(6,clock(150));assert b.start is None
 b.observe(12,clock(144));assert b.start is None
 b.observe(18,clock(138));assert b.start==4
 interval=b.observe(156,clock(0));assert interval==(4,164)

def test_clock_ocr_jumps_do_not_confirm_match():
 b=Boundaries()
 b.observe(0,reading(150));b.observe(2,reading(135));assert b.start is None


def test_physical_clock_can_recover_start_after_early_occlusion():
 b=Boundaries()
 def clock(timer):return {'timer':timer,'teams':[],'clock_context':True,'results':False}
 b.observe(0,clock(150));b.observe(60,clock(90));b.observe(64,clock(86));b.observe(68,clock(82))
 assert b.start==0
 assert b.observe(150,clock(0))==(0,158)

def test_partial_countdown_without_ready_screen_is_not_a_match():
 b=Boundaries()
 for s in range(0,40,4):b.observe(s,{'timer':100-s,'teams':[],'clock_context':True})
 assert b.start is None


def test_physical_clock_finishes_after_two_consistent_near_zero_readings():
 b=Boundaries();b.start=8
 def clock(t):return {'timer':t,'teams':[],'clock_context':t is not None}
 b.observe(150,clock(8));b.observe(154,clock(4))
 assert b.observe(160,clock(None)) is None
 assert b.observe(162,clock(None))==(8,170)

def test_one_near_zero_reading_cannot_close_hidden_clock():
 b=Boundaries();b.start=8
 b.observe(154,{'timer':4,'clock_context':True})
 assert b.observe(162,{'timer':None,'clock_context':False}) is None
