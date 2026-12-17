"""Conservative field tracking using verified identities and camera calibration."""
import json
import logging
import math
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from backend.autonomous import finite, save_route
from backend.db import connect
from capture.visual_debug import ManualFeatureTracker

LOG = logging.getLogger(__name__)
LOCK = threading.RLock()
STOP = threading.Event()
WORKER = None


def homography(config):
    points = np.asarray(config.get('cameraPoints'), dtype=np.float64)
    if points.shape != (4,2) or not np.isfinite(points).all() or (points<0).any() or (points>1).any():
        raise ValueError('Marca cuatro esquinas normalizadas de cámara: superior izquierda/derecha, inferior derecha/izquierda de la cancha')
    # Order is semantic field order, and remains valid for a rotated broadcast.
    hull = cv2.convexHull(points.astype(np.float32))
    if len(hull)!=4 or cv2.contourArea(hull)<.005:
        raise ValueError('Cuatro puntos distintos deben delimitar una cancha visible')
    if not cv2.isContourConvex(points.astype(np.float32)):
        raise ValueError('Las esquinas deben seguir el perímetro de la cancha')
    matrix, _ = cv2.findHomography(points,np.array([[0,0],[100,0],[100,100],[0,100]],np.float64))
    if matrix is None or not np.isfinite(matrix).all() or abs(np.linalg.det(matrix))<1e-8:
        raise ValueError('Homografía degenerada')
    return matrix


def project(matrix,x,y):
    p = cv2.perspectiveTransform(np.array([[[x,y]]],np.float64),matrix)[0,0]
    if not np.isfinite(p).all() or not (-1e-5<=p[0]<=100+1e-5 and -1e-5<=p[1]<=100+1e-5):
        return None
    return [round(float(np.clip(p[0],0,100)),3),round(float(np.clip(p[1],0,100)),3)]


def detect_start(readings,audio=None):
    """Use repeated countdown estimates, never the file's first frame or a frozen clock."""
    previous = None
    for second,r in readings:
        timer = r.get('timer')
        text = r.get('text','').upper()
        limit = 30 if 'AUTO' in text else 150
        context = r.get('match_number') or len(r.get('teams',[]))==4 or r.get('clock_context')
        if not context or not finite(timer) or not 0<timer<=limit or (limit==150 and timer<120):
            previous = None
            continue
        if previous:
            t,old,old_limit = previous
            estimate = second-(limit-timer)
            if old_limit==limit and 0<second-t<=3 and 0<old-timer and abs(old-timer-(second-t))<=.75 and estimate>=0:
                if audio is not None and abs(audio-estimate)>2:
                    previous = (second,timer,limit)
                    continue
                return {'second':round(estimate,3),'confidence':.9 if audio is not None else .8,
                    'source':'clock-scoreboard-audio' if audio is not None else 'clock-scoreboard',
                    'evidence':[{'second':t,'timer':old},{'second':second,'timer':timer}]}
        previous = (second,timer,limit)
    return None


def validate_config(config,roster=None):
    homography(config)
    second = config.get('second')
    if not finite(second) or second<0 or not config.get('evidence'):
        raise ValueError('La calibración requiere segundo del MP4 y evidencia de verificación')
    for name in ('physicalWidth','physicalHeight'):
        if config.get(name) is not None and (not finite(config[name]) or config[name]<=0):
            raise ValueError('Dimensiones físicas inválidas')
    if any(config.get(k) is not None for k in ('physicalWidth','physicalHeight')) and not config.get('unit'):
        raise ValueError('Las dimensiones físicas requieren unidad')
    seeds = config.get('robots') or []
    if len(seeds)>4 or len({r.get('teamNumber') for r in seeds})!=len(seeds):
        raise ValueError('Máximo cuatro robots distintos')
    for r in seeds:
        if type(r.get('teamNumber')) is not int or r['teamNumber']<=0 or r.get('alliance') not in ('red','blue') or not r.get('evidence'):
            raise ValueError('Cada robot requiere equipo, alianza y evidencia de identidad')
        if roster and roster.get(r['teamNumber']) != r['alliance']:
            raise ValueError('Identidad o alianza no coincide con el marcador validado')
        box = r.get('box')
        if not isinstance(box,list) or len(box)!=4 or not all(finite(v) for v in box) or not 0<=box[0]<box[2]<=1 or not 0<=box[1]<box[3]<=1:
            raise ValueError('Rectángulo del robot inválido')
    start = config.get('autoStartMp4Seconds')
    if start is not None and (not finite(start) or start<0 or not config.get('startEvidence') or not start<=second<=start+30):
        raise ValueError('Inicio real requiere evidencia y calibración dentro de AUTO')


def analyze(clip,match_id,config,report,progress=None):
    cap = cv2.VideoCapture(str(clip))
    if not cap.isOpened():
        raise ValueError('No se puede abrir MP4')
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        duration = cap.get(cv2.CAP_PROP_FRAME_COUNT)/fps if fps>0 else 0
        if not duration:
            raise ValueError('MP4 sin duración verificable')
        start = config.get('autoStartMp4Seconds')
        evidence = config.get('startEvidence')
        if start is None:
            from capture.scoreboard_ocr import ScoreboardOCR
            reader = ScoreboardOCR()
            readings = []
            audio = None
            from capture.signal_scout import PROFILE, pcm, spectrum, RATE, HOP
            if PROFILE.is_file():
                try:
                    with np.load(PROFILE,allow_pickle=False) as data:
                        horn = data['horn']
                    spec = spectrum(pcm(clip,start=0,duration=min(duration,90)))
                    if spec.shape[1]>=horn.shape[1]:
                        scores = cv2.matchTemplate(spec,horn,cv2.TM_CCOEFF_NORMED)[0]
                        hits = np.flatnonzero(scores>=.84)
                        if len(hits):audio=float(hits[0]*HOP/RATE)
                except Exception:
                    LOG.info('No hay corroboración de audio disponible')
            for t in np.arange(0,min(duration,90),1):
                cap.set(cv2.CAP_PROP_POS_MSEC,float(t)*1000)
                ok,frame = cap.read()
                if not ok:break
                readings.append((float(t),reader.read(frame)))
                detected = detect_start(readings[-2:],audio)
                if detected:
                    start,evidence = detected['second'],detected
                    break
        if start is None:
            return {'state':'NEEDS_START','autoStartMp4Seconds':None,'routes':[],
                'reason':'No se confirmó un reloj decreciente con contexto de marcador; se requiere revisar inicio'}
        if start>=duration:
            raise ValueError('Inicio fuera del MP4')
        if not config.get('cameraPoints') or not config.get('robots'):
            return {'state':'NEEDS_CALIBRATION','autoStartMp4Seconds':start,'startEvidence':evidence,'routes':[]}
        validate_config(dict(config,autoStartMp4Seconds=start,startEvidence=evidence))
        matrix = homography(config)
        seed_second = config['second']
        if not start<=seed_second<=start+30:
            raise ValueError('La calibración no corresponde a AUTO')
        tracker = ManualFeatureTracker()
        cap.set(cv2.CAP_PROP_POS_MSEC,seed_second*1000)
        ok,frame = cap.read()
        if not ok:raise ValueError('No hay imagen en el instante calibrado')
        h,w = frame.shape[:2]
        routes = []
        for seed in config['robots']:
            x1,y1,x2,y2 = seed['box']
            tracker.mark(frame,(int(x1*w),int(y1*h),int((x2-x1)*w),int((y2-y1)*h)),str(seed['teamNumber']))
            routes.append({'matchId':match_id,'matchNumber':(report.get('analysis') or {}).get('matchNumber'),
                'event':report.get('event_code'),'teamNumber':seed['teamNumber'],'alliance':seed['alliance'],
                'source':'opencv-local','autoStartMp4Seconds':start,'startEvidence':evidence,
                'identityEvidence':seed['evidence'],'track':[],'gaps':[],'actions':[],
                'calibration':dict(config,valid=True,matrix=matrix.tolist()),'outcomes':{},'status':'PRELIMINARY'})
        # Initial frame is verified by a person; subsequent frames use forward/backward LK.
        for tr in tracker.tracks:tr.confidence=1
        previous = None
        previous_gray = None
        anchors = None
        camera_drift = np.zeros(2)
        last_sample = -math.inf
        t = seed_second
        while t<=min(start+30,duration-1/fps)+1e-6:
            moved = None
            ok = None
            thumb = cv2.cvtColor(cv2.resize(frame,(64,36)),cv2.COLOR_BGR2GRAY)
            cut = previous is not None and (frame.shape[:2]!=(h,w) or float(np.mean(cv2.absdiff(thumb,previous)))/255>.27)
            gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            # Static field/background anchors detect pans that a hard-cut test misses.
            if previous_gray is not None and not cut and anchors is not None and len(anchors)>=12:
                moved,ok,_=cv2.calcOpticalFlowPyrLK(previous_gray,gray,anchors,None,winSize=(21,21),maxLevel=3)
                if moved is not None and ok is not None:
                    valid=ok.reshape(-1)==1
                    if valid.sum()>=12:
                        delta=moved.reshape(-1,2)[valid]-anchors.reshape(-1,2)[valid]
                        median=np.median(delta,axis=0)
                        camera_drift+=median
                        if np.linalg.norm(camera_drift)>4:
                            cut=True
            if anchors is None:
                mask=np.full(gray.shape,255,np.uint8)
                for tr in tracker.tracks:
                    x,y,bw,bh=tr.box
                    cv2.rectangle(mask,(max(0,x-20),max(0,y-20)),(min(w,x+bw+20),min(h,y+bh+20)),0,-1)
                # Scoreboard changes are not camera movement.
                mask[int(h*.78):]=0
                anchors=cv2.goodFeaturesToTrack(gray,maxCorners=160,qualityLevel=.05,minDistance=12,mask=mask)
            elif previous_gray is not None and moved is not None and not cut:
                anchors=moved[ok.reshape(-1)==1].reshape(-1,1,2)
            if previous is not None:tracker.update(frame,camera_cut=cut)
            elif tracker.previous is None:tracker.previous=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
            previous = thumb
            previous_gray=gray
            if cut:
                for r in routes:
                    r['calibration']['valid']=False
                    r['calibration']['invalidAfterMp4Second']=round(t,3)
            if t-last_sample >= .25-1/fps/2:
                last_sample=t
                for tr,r in zip(tracker.tracks,routes):
                    x,y,bw,bh=tr.box
                    # Ground contact proxy (bottom centre), not the top of the robot.
                    xy = project(matrix,(x+bw/2)/w,(y+bh)/h) if tr.status=='TRACKING' else None
                    if xy and tr.confidence>=.35:
                        r['track'].append({'second':round(t,4),'phase':'AUTO','x':xy[0],'y':xy[1],
                            'confidence':round(tr.confidence,3),'source':'opencv-local',
                            'evidence':f'{match_id}#t={t:.4f}','orientation':None,'calibrationStatus':'VALID'})
                    elif not r['gaps'] or r['gaps'][-1]['end'] < t-.4:
                        r['gaps'].append({'start':round(t,4),'end':round(t,4),'reason':tr.status if xy is None else 'LOW_CONFIDENCE'})
                    else:r['gaps'][-1]['end']=round(t,4)
                if progress and round(t*4)%8==0:progress({'state':'RUNNING','second':t,'routes':routes})
            ok,frame=cap.read()
            if not ok:break
            t += 1/fps
        for r in routes:
            if seed_second>start+.25:r['gaps'].insert(0,{'start':start,'end':seed_second,'reason':'BEFORE_IDENTITY_SEED'})
            pts=r['track']
            for a,b,c in zip(pts,pts[1:],pts[2:]):
                if c['second']-a['second']>.6:continue
                dx,dy=b['x']-a['x'],b['y']-a['y']
                if math.hypot(dx,dy)>.3:b['direction']=round(math.degrees(math.atan2(dy,dx))%360,2)
                if math.hypot(c['x']-a['x'],c['y']-a['y'])<.3 and c['second']-a['second']>=.4:
                    if not r['actions'] or b['second']-r['actions'][-1]['second']>1:
                        r['actions'].append({'type':'STOP','second':b['second'],'x':b['x'],'y':b['y'],'source':'opencv-local','confidence':b['confidence'],'evidence':b['evidence']})
            r['status']='NEEDS_REVIEW'
            r['zonesVisited']=sorted({f'{min(9,int(p["x"]//10))},{min(9,int(p["y"]//10))}' for p in pts})
            for a,b in zip(pts,pts[1:]):
                if a.get('direction') is not None and b.get('direction') is not None and b['second']-a['second']<=.6:
                    angle=abs((b['direction']-a['direction']+180)%360-180)
                    if angle>=35:r['actions'].append({'type':'TURN','second':b['second'],'x':b['x'],'y':b['y'],'source':'opencv-local','confidence':b['confidence'],'evidence':b['evidence']})
        return {'state':'COMPLETED','autoStartMp4Seconds':start,'startEvidence':evidence,'routes':routes,
            'provider':'OpenCV CPU optical flow; no compatible trained robot identity model configured'}
    finally:cap.release()


def stamp():return datetime.now(timezone.utc).isoformat()


def enqueue(match_id,config=None,force=False):
    with LOCK,closing(connect()) as c,c:
        old=c.execute('SELECT state FROM autonomous_jobs WHERE match_id=?',(match_id,)).fetchone()
        if old and not force:return
        if old and old[0]=='RUNNING':raise ValueError('El seguimiento ya está en proceso')
        c.execute('INSERT INTO autonomous_jobs VALUES(?,?,?,?,?,?) ON CONFLICT(match_id) DO UPDATE SET state=excluded.state,config_json=excluded.config_json,error=NULL,updated_at=excluded.updated_at',
            (match_id,'QUEUED',json.dumps(config or {}),None,None,stamp()))


def job(match_id):
    with closing(connect()) as c:
        row=c.execute('SELECT * FROM autonomous_jobs WHERE match_id=?',(match_id,)).fetchone()
    if not row:return None
    return {'matchId':match_id,'state':row['state'],'config':json.loads(row['config_json']),
        'result':json.loads(row['result_json']) if row['result_json'] else None,'error':row['error']}


def write_job(mid,state,result=None,error=None):
    with closing(connect()) as c,c:
        c.execute('UPDATE autonomous_jobs SET state=?,result_json=?,error=?,updated_at=? WHERE match_id=?',
            (state,json.dumps(result,allow_nan=False) if result else None,error,stamp(),mid))


def start_worker():
    global WORKER
    if WORKER and WORKER.is_alive():return
    STOP.clear()
    def work():
        from backend.config import ROOT,settings
        from integrations.drive_bridge import read_json,atomic_json,ID
        # Recover work after an interrupted process; saved routes remain immutable.
        with closing(connect()) as c,c:c.execute("UPDATE autonomous_jobs SET state='QUEUED' WHERE state='RUNNING'")
        while not STOP.is_set():
            folder=ROOT/settings.recordings_dir
            for path in folder.glob('partido_*.json'):
                if ID.fullmatch(path.stem) and path.with_suffix('.mp4').is_file():
                    enqueue(path.stem)
                    # A Gemini first pass can finish while local boundary detection runs.
                    # Pick its references up after that scan without asking for manual setup.
                    current=job(path.stem)
                    if current and current['state'] in {'NEEDS_START','NEEDS_CALIBRATION','FAILED'}:
                        early=path.with_suffix('.autonomous-gemini-result')
                        if early.is_file():
                            try:
                                from integrations.autonomous_exchange import schedule_from_analysis
                                schedule_from_analysis(path,{'analysis':read_json(early)})
                            except (OSError,ValueError,KeyError,TypeError):
                                LOG.info('Referencias de cámara todavía no verificables para %s',path.stem)
            with closing(connect()) as c:
                pending=c.execute("SELECT match_id,config_json FROM autonomous_jobs WHERE state='QUEUED' ORDER BY updated_at LIMIT 1").fetchone()
            if not pending:
                STOP.wait(2);continue
            mid=pending[0]
            path=folder/(mid+'.json')
            try:
                write_job(mid,'RUNNING')
                result=analyze(path.with_suffix('.mp4'),mid,json.loads(pending[1]),read_json(path),
                    lambda p:write_job(mid,'RUNNING',p))
                for r in result['routes']:save_route(r)
                atomic_json(folder/(mid+'.autonomous-result'),result)
                write_job(mid,result['state'],result)
            except Exception as exc:
                LOG.exception('Seguimiento local falló: %s',mid)
                write_job(mid,'FAILED',error=str(exc)[:500])
    WORKER=threading.Thread(target=work,daemon=True,name='autonomous-scouting');WORKER.start()
