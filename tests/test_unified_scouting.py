import pytest
from capture.urls import capture_url,download_format
@pytest.mark.parametrize('url,expected',[
 ('https://twitch.tv/first_mx','https://www.twitch.tv/first_mx'),
 ('https://www.twitch.tv/videos/123456?t=1h','https://www.twitch.tv/videos/123456'),
 ('https://youtu.be/sDwerHJt-Xg','https://www.youtube.com/watch?v=sDwerHJt-Xg')])
def test_public_source_urls(url,expected):assert capture_url(url)==expected
@pytest.mark.parametrize('url',['https://twitch.tv.evil.test/first_mx','https://user:pass@twitch.tv/first_mx','file:///tmp/a','https://twitch.tv/directory','https://twitch.tv/name/videos','https://twitch.tv:443/name'])
def test_invalid_sources(url):
 with pytest.raises(ValueError):capture_url(url)
def test_twitch_format_is_muxed():assert download_format('https://www.twitch.tv/first_mx')=='best[height<=720]/best'
def test_sqlite_projection_preserves_unknowns(monkeypatch):
 from backend import scouting_projection as p
 a={'matchNumber':'1','redTeams':[1,2],'blueTeams':[3,4],'redScore':None,'blueScore':0,'robots':[{'teamNumber':1,'alliance':'red','autoLaunched':None,'autoLeave':False,'evidence':{'autoLeave':[2]},'notes':None}]}
 monkeypatch.setattr(p,'matches',lambda:[{'analysis':a,'match_id':'partido_123456abcdef','source_url':'https://twitch.tv/first_mx','created_at':'2026-12-15T12:00:00+00:00'}])
 row=p.scouting_entries()[0]
 assert row['values']['autoLeave'] is False
 assert 'autoLaunched' not in row['values'] and 'allianceScore' not in row['values']
 assert row['values']['opponentAllianceScore']==0
 assert row['gameId']=='ftc-biobuzz-2026'


def test_projection_includes_full_autonomous_report(monkeypatch):
 from backend import scouting_projection as p
 robot={'teamNumber':1,'alliance':'red','autoLaunched':2,'autoTips':0,'autoPark':False,'evidence':{'autoLaunched':[3,5],'autoTips':[1,29],'autoPark':[29]},'count_coverage':{'autoLaunched':{'reviewed':6,'required':6,'observed':2}},'pitCanLaunch':True}
 a={'matchNumber':'2','redTeams':[1,2],'blueTeams':[3,4],'robots':[robot],'redAutoPoints':23,'officialReview':{'robots':[{'teamNumber':1,'autoLeave':True}],'alliances':{'red':{'officialAutoPoints':25}}}}
 monkeypatch.setattr(p,'matches',lambda:[{'analysis':a,'match_id':'partido_abcdef','source_url':'https://twitch.tv/a','created_at':'2026-12-15T12:00:00+00:00','updated_at':'2026-12-15T13:00:00+00:00'}])
 row=p.scouting_entries()[0]
 assert row['values']['autoLaunched']==2 and row['values']['autoTips']==0
 assert row['values']['autoPark'] is False and row['values']['autoLeave'] is True
 assert row['values']['officialAutoPoints']==25 and row['values']['observedAllianceAutoPoints']==23
 assert row['capture']['robot']==robot
 assert row['capture']['syncedValues']==row['values']
 assert row['capture']['updatedAt']=='2026-12-15T13:00:00+00:00'


def test_projection_uses_latest_capture_for_same_source_match_and_team(monkeypatch):
 from backend import scouting_projection as p
 def row(value):
  return {'analysis':{'matchNumber':'1','redTeams':[1,2],'blueTeams':[3,4],'robots':[{'teamNumber':1,'alliance':'red','autoLaunched':value,'evidence':{'autoLaunched':[2]}}]},'match_id':str(value),'source_url':'https://twitch.tv/test','created_at':'2026-12-15T12:00:00+00:00'}
 monkeypatch.setattr(p,'matches',lambda:[row(3),row(2)])
 rows=p.scouting_entries()
 assert len(rows)==1 and rows[0]['values']['autoLaunched']==3
