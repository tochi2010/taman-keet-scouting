"""Atomic, idempotent storage of validated Gemini results. No browser credentials."""
import json
import math
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from .db import connect


def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS gemini_matches (
      match_id TEXT PRIMARY KEY, match_number TEXT, official_match_id TEXT, event_code TEXT,
      season TEXT, source_url TEXT, clip_path TEXT, start_seconds REAL, end_seconds REAL,
      red_score INTEGER, blue_score INTEGER, raw_json TEXT NOT NULL, analysis_json TEXT NOT NULL,
      validation_status TEXT NOT NULL, publication_status TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS gemini_robots (
      match_id TEXT NOT NULL REFERENCES gemini_matches(match_id), team_number INTEGER NOT NULL,
      alliance TEXT NOT NULL, robot_json TEXT NOT NULL, updated_at TEXT NOT NULL,
      PRIMARY KEY(match_id,team_number));
    CREATE TABLE IF NOT EXISTS analysis_revisions (
      id INTEGER PRIMARY KEY, match_id TEXT NOT NULL REFERENCES gemini_matches(match_id),
      raw_json TEXT NOT NULL, analysis_json TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS capture_jobs (
      id TEXT PRIMARY KEY, state TEXT NOT NULL, progress_json TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_gemini_event ON gemini_matches(event_code,season,match_number);
    CREATE INDEX IF NOT EXISTS idx_gemini_team ON gemini_robots(team_number,alliance);
    ''')
    # Keep the legacy integer match FK. Local file jobs use an additional nullable identifier.
    columns = {r[1] for r in c.execute('PRAGMA table_info(analysis_jobs)')}
    if 'gemini_match_id' not in columns:
        c.execute('ALTER TABLE analysis_jobs ADD COLUMN gemini_match_id TEXT')
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_analysis_gemini ON analysis_jobs(gemini_match_id) WHERE gemini_match_id IS NOT NULL')


def public(value):
    if isinstance(value, dict):
        return {k: public(v) for k,v in value.items() if k not in {'replyToken','token','claimId','agent_claim_id'}}
    if isinstance(value, list):
        return [public(v) for v in value]
    return value


def encode(v):
    return json.dumps(public(v), ensure_ascii=False, sort_keys=True, allow_nan=False)


def persist(path, report):
    """Caller validates with the canonical schema before entering this transaction."""
    analysis = report['analysis']
    raw = report['raw_analysis']
    robots = analysis['robots']
    expected = {t: side for side in ('red','blue') for t in analysis[side+'Teams']}
    if len(expected) != 4 or len(robots) != 4 or {r['teamNumber']:r['alliance'] for r in robots} != expected:
        raise ValueError('Se requieren cuatro robots con alianzas coincidentes')
    stamp = datetime.now(timezone.utc).isoformat()
    analysis = dict(analysis, officialReview=report.get('official_review'), qualityReview=report.get('quality_review'))
    raw_json, analysis_json = encode(raw), encode(analysis)
    mid = Path(path).stem
    with closing(connect()) as c, c:
        old = c.execute('SELECT raw_json,analysis_json FROM gemini_matches WHERE match_id=?',(mid,)).fetchone()
        unchanged = old is not None and tuple(old) == (raw_json, analysis_json)
        if old and not unchanged:
            c.execute('INSERT INTO analysis_revisions(match_id,raw_json,analysis_json,created_at) VALUES(?,?,?,?)',(mid,*tuple(old),stamp))
        values = (mid,analysis.get('matchNumber'),report.get('official_match_id'),report.get('event_code') or report.get('event'),str(report.get('season',2026)),report.get('source'),str(report.get('clip') or Path(path).with_suffix('.mp4')),report.get('start_seconds', (report.get('youtube_range') or [None])[0]),report.get('end_seconds',report.get('results_seconds')),analysis.get('redScore'),analysis.get('blueScore'),raw_json,analysis_json,'VALIDATED','NEEDS_REVIEW',stamp,stamp)
        c.execute('''INSERT INTO gemini_matches VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(match_id) DO UPDATE SET match_number=excluded.match_number,
        official_match_id=excluded.official_match_id,event_code=excluded.event_code,season=excluded.season,
        source_url=excluded.source_url,clip_path=excluded.clip_path,start_seconds=excluded.start_seconds,
        end_seconds=excluded.end_seconds,red_score=excluded.red_score,blue_score=excluded.blue_score,
        raw_json=excluded.raw_json,analysis_json=excluded.analysis_json,
        validation_status=excluded.validation_status,publication_status=excluded.publication_status,updated_at=excluded.updated_at''',values)
        c.execute('DELETE FROM gemini_robots WHERE match_id=?',(mid,))
        c.executemany('INSERT INTO gemini_robots VALUES(?,?,?,?,?)',[(mid,r['teamNumber'],r['alliance'],encode(r),stamp) for r in robots])
    from backend.autonomous import ingest_report
    ingest_report(Path(path),report)
    from integrations.autonomous_exchange import schedule_from_analysis
    schedule_from_analysis(Path(path),report)
    return not unchanged


def reconcile():
    from integrations.web_queue_local import jobs, clip_duration
    from integrations.drive_bridge import validate_result
    result = {'saved':0,'unchanged':0,'errors':[]}
    for path,report in jobs():
        if not report.get('raw_analysis'):
            continue
        try:
            raw = report['raw_analysis']
            report['analysis'] = validate_result(raw,path.stem,report['web_job']['token'],clip_duration(report))
            result['saved' if persist(path,report) else 'unchanged'] += 1
        except Exception as exc:
            result['errors'].append({'match_id':path.stem,'error':type(exc).__name__})
    return result


def matches(team=None,event=None,season=None,match=None,alliance=None):
    sql = 'SELECT DISTINCT m.* FROM gemini_matches m JOIN gemini_robots r USING(match_id) WHERE 1=1'
    args=[]
    for column,value in [('r.team_number',team),('m.event_code',event),('m.season',season),('m.match_number',match),('r.alliance',alliance)]:
        if value is not None:
            sql += f' AND {column}=?'; args.append(value)
    with closing(connect()) as c:
        result=[dict(r) for r in c.execute(sql+' ORDER BY m.updated_at DESC',args)]
    for r in result:
        r['analysis']=json.loads(r.pop('analysis_json')); r.pop('raw_json')
    return result


def teams(**filters):
    grouped={}
    for match in matches(**filters):
        for robot in match['analysis']['robots']:
            if filters.get('team') is not None and robot['teamNumber'] != filters['team']: continue
            if filters.get('alliance') and robot['alliance'] != filters['alliance']: continue
            grouped.setdefault(robot['teamNumber'],[]).append(robot)
    result=[]
    for team,robots in grouped.items():
        metrics={}
        for key in set().union(*(r.keys() for r in robots)) - {'teamNumber'}:
            vals=[r[key] for r in robots if isinstance(r.get(key),(int,float)) and math.isfinite(r[key])]
            metrics[key]={'mean':sum(vals)/len(vals) if vals else None,'observations':len(vals),'coverage':len(vals)/len(robots)}
        result.append({'team_number':team,'matches':len(robots),'metrics':metrics,'history':robots})
    return result

def sync_analysis_job(path,report):
    """Link the file queue to the existing relational job table without changing its FK."""
    mid=Path(path).stem;stamp=datetime.now(timezone.utc).isoformat()
    clip=str(report.get('clip') or Path(path).with_suffix('.mp4'))
    with closing(connect()) as c,c:
        previous=c.execute('SELECT id,match_id FROM analysis_jobs WHERE gemini_match_id=?',(mid,)).fetchone()
        if previous:
            c.execute('UPDATE analysis_jobs SET state=?,error=?,updated_at=? WHERE id=?',
                (report['web_job']['state'],report['web_job'].get('error'),stamp,previous['id']))
            return
        recording=c.execute('SELECT id FROM recordings WHERE path=?',(clip,)).fetchone()
        rid=recording[0] if recording else c.execute('INSERT INTO recordings(source,path,duration_seconds,status,created_at) VALUES(?,?,?,?,?)',
            (report.get('source','local'),clip,report.get('clip_duration'),'CAPTURED',stamp)).lastrowid
        match=c.execute('INSERT INTO matches(recording_id,match_number,start_seconds,end_seconds,status,created_at) VALUES(?,?,?,?,?,?)',
            (rid,(report.get('analysis') or {}).get('matchNumber'),report.get('start_seconds'),report.get('end_seconds',report.get('results_seconds')),'NEEDS_REVIEW',stamp)).lastrowid
        c.execute('INSERT INTO analysis_jobs(match_id,state,error,created_at,updated_at,gemini_match_id) VALUES(?,?,?,?,?,?)',
            (match,report['web_job']['state'],report['web_job'].get('error'),stamp,stamp,mid))
