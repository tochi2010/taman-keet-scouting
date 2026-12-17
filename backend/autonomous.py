"""Versioned observations. Never interpolate across unobserved intervals."""
import csv
import hashlib
import io
import json
import math
from contextlib import closing
from datetime import datetime, timezone
from collections import Counter

from backend.db import connect


def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS autonomous_routes (
      id INTEGER PRIMARY KEY, match_id TEXT NOT NULL, team_number INTEGER NOT NULL,
      alliance TEXT NOT NULL, event_code TEXT, match_number TEXT, source TEXT NOT NULL,
      digest TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
      UNIQUE(match_id,team_number,source,digest));
    CREATE TABLE IF NOT EXISTS autonomous_points (
      route_id INTEGER NOT NULL REFERENCES autonomous_routes(id), ordinal INTEGER NOT NULL,
      phase TEXT NOT NULL, mp4_second REAL NOT NULL, relative_second REAL,
      x REAL NOT NULL, y REAL NOT NULL, orientation REAL, action TEXT,
      confidence REAL, evidence TEXT, calibration_status TEXT NOT NULL,
      PRIMARY KEY(route_id,ordinal));
    CREATE TABLE IF NOT EXISTS autonomous_jobs (
      match_id TEXT PRIMARY KEY, state TEXT NOT NULL, config_json TEXT NOT NULL,
      result_json TEXT, error TEXT, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_auto_team ON autonomous_routes(team_number,event_code,match_number,alliance);
    CREATE INDEX IF NOT EXISTS idx_auto_latest ON autonomous_routes(match_id,team_number,source,id);
    CREATE INDEX IF NOT EXISTS idx_auto_time ON autonomous_points(route_id,relative_second);
    ''')


def finite(v):
    return type(v) in (float, int) and math.isfinite(v)


def segments(points, gaps=(), max_gap=0.6):
    result = []
    for p in points:
        last = result[-1][-1] if result else None
        interrupted = last and (p['second'] - last['second'] > max_gap or
            p.get('segment') != last.get('segment') or any(
                g['start'] < p['second'] and g['end'] > last['second'] for g in gaps))
        if last is None or interrupted:
            result.append([])
        result[-1].append(p)
    return result


def validate_route(route):
    start = route.get('autoStartMp4Seconds')
    if start is not None and (not finite(start) or start < 0):
        raise ValueError('Inicio autónomo inválido')
    previous = -1
    for p in route.get('track') or []:
        if not all(finite(p.get(k)) for k in ('second','x','y')) or not previous < p['second']:
            raise ValueError('Trayectoria inválida o tiempos duplicados')
        if not 0 <= p['x'] <= 100 or not 0 <= p['y'] <= 100 or p['second'] < 0:
            raise ValueError('Coordenadas fuera de la cancha')
        if p.get('phase') != 'AUTO':
            raise ValueError('Una ruta autónoma solo admite fase AUTO')
        if start is not None and not 0 <= p['second'] - start <= 30 + 1e-6:
            raise ValueError('Punto fuera de los primeros 30 segundos reales')
        if p.get('confidence') is not None and (not finite(p['confidence']) or not 0 <= p['confidence'] <= 1):
            raise ValueError('Confianza inválida')
        previous = p['second']


def save_route(route):
    validate_route(route)
    payload = json.dumps(route, ensure_ascii=False, sort_keys=True, allow_nan=False)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with closing(connect()) as c, c:
        c.execute('INSERT OR IGNORE INTO autonomous_routes(match_id,team_number,alliance,event_code,match_number,source,digest,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
            (route['matchId'],route['teamNumber'],route['alliance'],route.get('event'),route.get('matchNumber'),route['source'],digest,payload,datetime.now(timezone.utc).isoformat()))
        row = c.execute('SELECT id FROM autonomous_routes WHERE match_id=? AND team_number=? AND source=? AND digest=?',
            (route['matchId'],route['teamNumber'],route['source'],digest)).fetchone()
        rid = row[0]
        start = route.get('autoStartMp4Seconds')
        for i,p in enumerate(route.get('track') or []):
            c.execute('INSERT OR IGNORE INTO autonomous_points VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (rid,i,'AUTO',p['second'],p['second']-start if start is not None else None,p['x'],p['y'],p.get('orientation'),p.get('action'),p.get('confidence'),json.dumps(p.get('evidence')),p.get('calibrationStatus','UNVERIFIED')))
    return rid


def coverage(route):
    start = route.get('autoStartMp4Seconds')
    pts = route.get('track') or []
    parts = segments(pts, route.get('gaps') or [])
    duration = sum(s[-1]['second']-s[0]['second'] for s in parts)
    complete = start is not None and duration >= 28.5 and bool(pts) and pts[0]['second']-start <= .5 and start+30-pts[-1]['second'] <= .5
    return {'complete':complete,'observedSeconds':round(duration,3),'fraction':round(duration/30,4),'segments':len(parts)}


def routes(team=None,event=None,match=None,alliance=None,revisions=False):
    sql = 'SELECT r.* FROM autonomous_routes r WHERE 1=1'
    args = []
    for key,value in [('team_number',team),('event_code',event),('match_number',match),('alliance',alliance)]:
        if value is not None:
            sql += f' AND r.{key}=?'
            args.append(value)
    if not revisions:
        sql += ' AND r.id=(SELECT MAX(n.id) FROM autonomous_routes n WHERE n.match_id=r.match_id AND n.team_number=r.team_number AND n.source=r.source)'
    with closing(connect()) as c:
        records = c.execute(sql+' ORDER BY r.id DESC',args).fetchall()
    return [dict(json.loads(r['payload_json']),id=r['id'],createdAt=r['created_at'],coverage=coverage(json.loads(r['payload_json']))) for r in records]


def get_route(rid):
    with closing(connect()) as c:
        r = c.execute('SELECT payload_json FROM autonomous_routes WHERE id=?',(rid,)).fetchone()
    if not r:
        raise ValueError('Ruta no encontrada')
    route = json.loads(r[0])
    return dict(route,id=rid,coverage=coverage(route))


def ingest_report(path,report,source='gemini-web'):
    a = report.get('analysis') or {}
    start = a.get('autoStartMp4Seconds',report.get('auto_start_mp4_seconds'))
    for robot in a.get('robots') or []:
        points = []
        for point in robot.get('track') or []:
            if point['phase'] != 'AUTO':
                continue
            # An old JSON lacks the start. Retain it but never assume MP4 t=0 is match start.
            if start is not None and not 0 <= point['second']-start <= 30:
                continue
            points.append(dict(point,source=source,evidence=point.get('evidence') or f'{path.stem}#t={point["second"]}',calibrationStatus='UNVERIFIED'))
        save_route({'matchId':path.stem,'matchNumber':a.get('matchNumber'),'teamNumber':robot['teamNumber'],
            'alliance':robot['alliance'],'event':report.get('event_code'),'source':source,
            'autoStartMp4Seconds':start,'startEvidence':a.get('autoStartEvidence'),
            'track':points,'gaps':robot.get('trackingGaps') or [],'calibration':None,
            'outcomes':{k:robot.get(k) for k in ('autoPark','autoLeave','autoLaunched','autoTips')},
            'actions':robot.get('autonomousActions') or [],'status':'NEEDS_REVIEW'})


def normalized(route, enabled=False):
    if not enabled or route['alliance'] != 'blue':
        return route
    def transform(p):
        return dict(p,x=100-p['x'],y=100-p['y'],**({'orientation':(p['orientation']+180)%360} if finite(p.get('orientation')) else {}))
    return dict(route,track=[transform(p) for p in route['track']],actions=[transform(p) if finite(p.get('x')) and finite(p.get('y')) else p for p in route.get('actions',[])],normalization='blue rotated 180 degrees')


def distance(route,physical=False):
    parts = segments(route['track'],route.get('gaps') or [])
    cal = route.get('calibration') or {}
    if physical and (not cal.get('valid') or not cal.get('physicalWidth') or not cal.get('physicalHeight')):
        return None
    sx,sy = (cal['physicalWidth']/100,cal['physicalHeight']/100) if physical else (1,1)
    return sum(math.hypot((b['x']-a['x'])*sx,(b['y']-a['y'])*sy) for part in parts for a,b in zip(part,part[1:]))


def statistics(items):
    # Multiple providers for a match are separate revisions, never extra matches.
    by_match = {}
    for r in items:
        key = (r['matchId'],r['teamNumber'])
        if key not in by_match or coverage(r)['fraction'] > coverage(by_match[key])['fraction']:
            by_match[key] = dict(r,outcomes=dict(r.get('outcomes') or {}),actions=[])
    for r in items:
        selected=by_match[(r['matchId'],r['teamNumber'])]
        for k,v in (r.get('outcomes') or {}).items():
            if selected['outcomes'].get(k) is None and v is not None:selected['outcomes'][k]=v
        for action in r.get('actions') or []:
            if not any(a['type']==action['type'] and abs(a['second']-action['second'])<.125 for a in selected['actions']):
                selected['actions'].append(action)
    items = list(by_match.values())
    complete = [r for r in items if coverage(r)['complete']]
    valid = [r for r in items if r.get('autoStartMp4Seconds') is not None and len(r['track']) >= 2]
    def mean(v):
        return sum(v)/len(v) if v else None
    def endpoints(which):
        ps = [r['track'][which] for r in complete]
        return {'x':mean([p['x'] for p in ps]),'y':mean([p['y'] for p in ps]),'samples':len(ps)}
    signatures = [tuple((round(p['x']/10),round(p['y']/10)) for p in [r['track'][0],r['track'][len(r['track'])//2],r['track'][-1]]) for r in complete]
    counts = Counter(signatures)
    park = [r['outcomes']['autoPark'] for r in items if isinstance((r.get('outcomes') or {}).get('autoPark'),bool)]
    first=[]
    for r in complete:
        observed=[a['second']-r['autoStartMp4Seconds'] for a in r.get('actions',[]) if a['type'] not in {'STOP','TURN'} and 0<=a['second']-r['autoStartMp4Seconds']<=30]
        if observed:first.append(min(observed))
    groups={}
    for r in complete:
        p=r['track'][0]
        key=f'{int(p["x"]//10)*10},{int(p["y"]//10)*10}'
        groups.setdefault(key,[]).append(r)
    physical=[(distance(r,True),(r.get('calibration') or {}).get('unit')) for r in complete]
    physical_units={u for d,u in physical if d is not None}
    return {'matches':len(items),'valid':len(valid),'complete':len(complete),'incomplete':len(items)-len(complete),
        'usualStart':endpoints(0),'usualEnd':endpoints(-1),
        'averageObservedDistance':mean([distance(r) for r in complete]),'distanceSamples':len(complete),
        'averagePhysicalDistance':mean([d for d,u in physical if d is not None]) if len(physical_units)==1 else None,
        'physicalDistanceUnit':next(iter(physical_units)) if len(physical_units)==1 else None,
        'averageFirstActionSeconds':mean(first),'firstActionSamples':len(first),
        'parkingFrequency':mean(park),'parkingSamples':len(park),
        'mostUsedRoute':counts.most_common(1)[0][0] if counts else None,
        'consistency':counts.most_common(1)[0][1]/len(complete) if len(complete)>1 else None,
        'strategyVariants':len(counts) if counts else None,
        'byAlliance':{s:{'matches':sum(r['alliance']==s for r in items),'complete':sum(r['alliance']==s for r in complete),
            'averageObservedDistance':mean([distance(r) for r in complete if r['alliance']==s]),
            'parkingFrequency':mean([r['outcomes']['autoPark'] for r in items if r['alliance']==s and isinstance(r['outcomes'].get('autoPark'),bool)])} for s in ('red','blue')},
        'byStartZone':{k:{'completeMatches':len(rs),'averageObservedDistance':mean([distance(r) for r in rs]),
            'parkingFrequency':mean([r['outcomes']['autoPark'] for r in rs if isinstance(r['outcomes'].get('autoPark'),bool)])} for k,rs in groups.items()},
        'method':'10x10 grid: start, midpoint and end; complete observed routes only',
        'actionsCompleted':dict(Counter(a['type'] for r in items for a in r.get('actions',[]) if a.get('completed') is True))}


def heatmap(items,kind='transit',normalize=False):
    bins = Counter()
    for r in items:
        r = normalized(r,normalize)
        if r.get('autoStartMp4Seconds') is None:
            continue
        if kind in ('start','end'):
            target = r['autoStartMp4Seconds']+(30 if kind=='end' else 0)
            points = [p for p in r['track'] if abs(p['second']-target)<=.5][:1]
        elif kind=='transit':
            # One observation per quarter second so source FPS cannot bias the map.
            points = list({int((p['second']-r['autoStartMp4Seconds'])*4):p for p in r['track']}.values())
        elif kind=='stop':
            points = [a for a in r.get('actions',[]) if a.get('type')=='STOP' and finite(a.get('x')) and finite(a.get('y'))]
        else:
            points = [a for a in r.get('actions',[]) if a.get('type') in ({'LAUNCH'} if kind=='launch' else {'LAUNCH','HIVE_TIP','SCORE'}) and finite(a.get('x')) and finite(a.get('y'))]
        bins.update((min(19,int(p['x']/5)),min(19,int(p['y']/5))) for p in points)
    return [{'x':x*5+2.5,'y':y*5+2.5,'count':n} for (x,y),n in bins.items()]


def compare(a,b,radius=8):
    if a.get('autoStartMp4Seconds') is None or b.get('autoStartMp4Seconds') is None:
        return {'status':'INSUFFICIENT_TIMING','interferences':[]}
    pairs = []
    for p in a['track']:
        t = p['second']-a['autoStartMp4Seconds']
        candidates = [q for q in b['track'] if abs(q['second']-b['autoStartMp4Seconds']-t)<=.125]
        if candidates:
            q = min(candidates,key=lambda q:abs(q['second']-b['autoStartMp4Seconds']-t))
            d = math.hypot(p['x']-q['x'],p['y']-q['y'])
            if d<=radius:
                pairs.append({'relativeSecond':t,'x':(p['x']+q['x'])/2,'y':(p['y']+q['y'])/2,'distanceFieldUnits':d})
    return {'status':'TACTICAL_ESTIMATE','radiusFieldUnits':radius,'interferences':pairs,
        'note':'Coincidencias de muestras observadas en ±0.125 s; no predice colisiones. Sin coincidencias no demuestra compatibilidad.'}


def export_csv(r):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(['match','event','team','alliance','mp4_second','relative_second','phase','x','y','orientation','action','source','confidence','evidence','calibration'])
    for p in r['track']:
        writer.writerow([r.get('matchNumber'),r.get('event'),r['teamNumber'],r['alliance'],p['second'],p['second']-r['autoStartMp4Seconds'] if r.get('autoStartMp4Seconds') is not None else None,'AUTO',p['x'],p['y'],p.get('orientation'),p.get('action'),p.get('source',r['source']),p.get('confidence'),p.get('evidence'),p.get('calibrationStatus','UNVERIFIED')])
    return stream.getvalue()
