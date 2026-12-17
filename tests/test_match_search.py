import numpy as np
import pytest
from capture.match_search import MatchSearch
from capture.scoreboard_ocr import Boundaries,ScoreboardOCR


def simulate(start_at=0,freeze=False):
    search=MatchSearch();bounds=Boundaries();t=start_at;samples=[];intervals=[]
    while t<400 and len(samples)<300:
        if t<180:
            r={'timer':None,'match_number':None,'teams':[1,2,3,4],'text':'Robot Inspection','screen':'INSPECTION'}
        elif t<190:
            r={'timer':None,'match_number':'1','teams':[1,2,3,4],'screen':'OTHER'}
        else:
            r={'timer':150 if freeze else max(0,150-(t-190)),'match_number':'1','teams':[1,2,3,4],'screen':'MATCH'}
        interval=bounds.observe(t,r)
        samples.append(t)
        if interval:intervals.append(interval)
        t=search.advance(t,r,bounds,interval)
        if interval:break
    return search,samples,intervals


def test_inspection_skips_are_bounded_and_do_not_trigger_refinement():
    s=MatchSearch();b=Boundaries()
    r={'screen':'INSPECTION','teams':[1,2,3,4],'timer':None}
    assert s.advance(120,r,b)==150
    assert s.mode=='SKIP_INSPECTION' and s.candidates==0


def test_coarse_scan_rewinds_and_preserves_actual_auto_start():
    s,samples,intervals=simulate()
    assert samples[:6]==[0,30,60,90,120,150]
    assert any(b<a for a,b in zip(samples,samples[1:]))
    assert len(intervals)==1
    assert intervals[0][0]<=190 and intervals[0][1]>=340
    assert len(samples)<40


def test_discovery_in_teleop_recovers_the_start_instead_of_trimming_auto():
    s,samples,intervals=simulate(start_at=250)
    assert min(samples)<190
    assert intervals and intervals[0][0]<=190
    assert intervals[0][1]>=340


def test_ready_clock_does_not_create_a_fake_match_or_loop_forever():
    s,samples,intervals=simulate(freeze=True)
    assert not intervals
    assert len(samples)<300


def test_refinement_never_goes_before_an_already_completed_match():
    s=MatchSearch(floor=300);b=Boundaries()
    r={'timer':20,'teams':[1,2,3,4],'match_number':'2'}
    assert s.advance(350,r,b)>=300


def test_complete_match_clears_search_state_and_advances_past_the_clip():
    s=MatchSearch();s.refine_until=200;s.anchor=180
    next_t=s.advance(350,{},Boundaries(),(190,358))
    assert next_t>=358 and s.floor==358 and s.refine_until is None


class FakeEngine:
    def __init__(self,**kwargs):
        self.options=kwargs
        self.text='Robot Inspection'
        self.calls=0
    def __call__(self,image,**kw):
        self.calls+=1
        return [[[[10,10],[100,10],[100,25],[10,25]],word,.99] for word in self.text.split()],None


def reader(monkeypatch):
    import rapidocr_onnxruntime
    monkeypatch.setattr(rapidocr_onnxruntime,'RapidOCR',FakeEngine)
    return ScoreboardOCR()


def test_ocr_limits_max_dimension_instead_of_enlarging_narrow_bands(monkeypatch):
    r=reader(monkeypatch)
    assert r.engine.options['det_limit_type']=='max'
    assert r.engine.options['det_limit_side_len']==960


def test_only_confirmed_inspection_is_cached_and_a_camera_change_invalidates_it(monkeypatch):
    r=reader(monkeypatch);f=np.zeros((360,640,3),np.uint8)
    first=r.read(f);calls=r.engine.calls
    assert first['screen']=='INSPECTION'
    assert r.read(f)['cached_inspection'] is True
    assert r.engine.calls==calls
    r.engine.text='Practice 1 of 7 2:29 1234 2345 3456 4567'
    changed=r.read(np.full_like(f,255))
    assert changed['timer']==149 and changed['match_number']=='1'
    assert changed['screen']=='MATCH' and r.engine.calls>calls


def test_cache_refreshes_after_three_inspection_hits(monkeypatch):
    r=reader(monkeypatch);f=np.zeros((360,640,3),np.uint8)
    r.read(f);calls=r.engine.calls
    for _ in range(3):r.read(f)
    assert r.engine.calls==calls
    r.read(f)
    assert r.engine.calls>calls


def test_inspection_clocks_and_team_tables_never_become_match_context(monkeypatch):
    r=reader(monkeypatch);r.engine.text='Robot Inspection 2:30 1234 2345 3456 4567'
    result=r.read(np.zeros((360,640,3),np.uint8))
    assert result['screen']=='INSPECTION'
    assert result['timer'] is None and result['match_number'] is None


def test_resume_reuses_the_download_without_calling_youtube(tmp_path,monkeypatch):
    from capture import automated as a
    import yt_dlp
    source=tmp_path/'recordings'/'sessions'/'test'/'source.mp4'
    source.parent.mkdir(parents=True);source.write_bytes(b'already downloaded')
    monkeypatch.setattr(a,'ROOT',tmp_path)
    monkeypatch.setattr(a.settings,'recordings_dir','recordings')
    monkeypatch.setattr(a,'update',lambda *args,**kwargs:None)
    called=[]
    monkeypatch.setattr(a,'analyze_source',lambda job,path:called.append(path))
    monkeypatch.setattr(yt_dlp,'YoutubeDL',lambda *a,**k:pytest.fail('Must not re-query YouTube for an existing download'))
    a.run_job({'id':'test','duration_seconds':300,'is_live':False})
    assert called==[source]
