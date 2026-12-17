import copy
import pytest
from integrations.drive_bridge import fictional_result_example, validate_result, instructions
from integrations.scouting_quality import quality_report, unresolved_paths, review_until_done, ReviewBlocked

MID='partido_123456abcdef'
TOKEN='a'*48

def sample():
    raw=fictional_result_example()
    raw.update(matchId=MID,replyToken=TOKEN)
    raw['reviewAudit']={'reviewedPhases':['AUTO','TELEOP','ENDGAME','SCOREBOARD','PIT'],'unresolved':[]}
    return raw

def test_every_null_requires_reason_but_is_never_coerced_to_zero():
    raw=sample();raw['robots'][0]['launchAccuracy']=None
    paths=unresolved_paths(raw)
    assert paths==['/robots/0/launchAccuracy']
    assert quality_report(raw,160)['status']=='NEEDS_REVIEW'
    raw['reviewAudit']['unresolved']=[{'path':paths[0],'reason':'No se ven los resultados de los lanzamientos','reviewedSeconds':[43,55]}]
    q=quality_report(raw,160)
    assert q['status']=='LIMITED_BY_VIDEO' and not q['issues']
    assert validate_result(raw,MID,TOKEN,160)['robots'][0]['launchAccuracy'] is None

def test_repair_revalidates_new_result_and_stops_on_complete():
    broken=sample();broken['robots'][0]['autoLaunched']=3
    calls=[]
    def repair(message,round_number):
        calls.append(message);return sample()
    raw,q,rounds=review_until_done(broken,repair,MID,TOKEN,160)
    assert rounds==1 and q['status']=='COMPLETE' and raw['robots'][0]['autoLaunched']==2
    assert 'marcas por acción' in calls[0]

def test_repair_is_bounded_and_keeps_valid_evidence():
    valid=sample();valid.pop('reviewAudit')
    calls=[]
    def repair(message,round_number):
        calls.append(round_number);return {'matchId':MID,'replyToken':TOKEN,'robots':[]}
    raw,q,rounds=review_until_done(valid,repair,MID,TOKEN,160)
    assert raw==valid and rounds==3 and calls==[1,2,3] and q['status']=='NEEDS_REVIEW'

def test_invalid_identity_does_not_become_fake_completed_report():
    raw=sample();raw['robots'][0]['notes']='equipo placeholder 99999'
    with pytest.raises(ValueError,match='Identidad provisional'):validate_result(raw,MID,TOKEN,160)
    with pytest.raises(ReviewBlocked):review_until_done(raw,lambda *_:raw,MID,TOKEN,160)

def test_audit_cannot_invent_seconds_outside_video():
    raw=sample();raw['robots'][0]['autoPark']=None
    raw['reviewAudit']['unresolved']=[{'path':'/robots/0/autoPark','reason':'La zona está fuera de cámara','reviewedSeconds':[999]}]
    with pytest.raises(ValueError,match='fuera del MP4'):validate_result(raw,MID,TOKEN,160)

def test_prompt_has_phase_checklist_no_placeholders_and_null_audit():
    text=instructions(MID,TOKEN,160)
    for word in ('reviewAudit','pitCanFlower','launchAccuracy','placeholder','/robots/0/launchAccuracy','REVISIÓN EXHAUSTIVA'):
        assert word in text
    assert 'no asignes 3 por defecto' in text


def test_timeout_does_not_discard_the_valid_result():
    raw=sample();raw.pop('reviewAudit')
    def timeout(*_):raise TimeoutError()
    result,quality,rounds=review_until_done(raw,timeout,MID,TOKEN,160)
    assert result==raw and quality['status']=='NEEDS_REVIEW' and rounds==1
    assert 'última versión válida' in quality['issues'][-1]


def test_incomplete_correlated_response_can_enter_repair_loop():
    from integrations.gemini_browser_agent import extract_result
    text='{"matchId":"'+MID+'","replyToken":"'+TOKEN+'","robots":[{}]}'
    assert extract_result(text,MID,TOKEN) is None
    assert extract_result(text,MID,TOKEN,require_four=False) is not None
