"""Durable URL orchestration; capture continues independently of Gemini availability."""
import json
import logging
import threading
import time
import uuid
import hashlib
import subprocess
from contextlib import closing
from pathlib import Path
from datetime import datetime,timezone
from backend.config import ROOT,settings
from backend.db import connect
from integrations.drive_bridge import atomic_json
from integrations import web_queue_local as queue

LOG=logging.getLogger(__name__)
LOCK=threading.RLock()
STOP=threading.Event()
WORKER=None
PROCESS=None

def stamp():return datetime.now(timezone.utc).isoformat()
def save(job):
    with closing(connect()) as c,c:
        c.execute('INSERT INTO capture_jobs VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,progress_json=excluded.progress_json,updated_at=excluded.updated_at',
                  (job['id'],job['state'],json.dumps(job,ensure_ascii=False),stamp()))
def jobs():
    with closing(connect()) as c:return [json.loads(r[0]) for r in c.execute('SELECT progress_json FROM capture_jobs ORDER BY updated_at DESC')]
def update(job,state=None,**values):
    with LOCK:
        if (state and state!=job.get('state')) or values.get('last_log'):
            job['logs']=(job.get('logs',[])+[{'time':stamp(),'message':values.get('last_log') or state}])[-100:]
        if state:job['state']=state
        job.update(values);job['updated_at']=stamp();save(job)
def start(url,event=None):
    from capture.urls import capture_url
    url=capture_url(url)
    with LOCK:
        if STOP.is_set() and WORKER and WORKER.is_alive():
            raise ValueError('La captura anterior aun se esta deteniendo; espera un momento')
        previous=jobs()
        if any(j['state'] not in {'COMPLETED','FAILED','STOPPED','NEEDS_REVIEW'} for j in previous):
            raise ValueError('Ya existe una captura pendiente o activa')
        job=next((j for j in previous if j['url']==url and j['state'] in {'STOPPED','FAILED'}),None)
        if job:
            job.update(state='CONNECTING',event=event or job.get('event'),retries=job.get('retries',0)+1)
        else:
            job={'id':uuid.uuid4().hex,'url':url,'event':event,'state':'CONNECTING','created_at':stamp(),
                 'capture_seconds':None,'analysis_seconds':0,'clips':[],'errors':[],'retries':0}
        save(job)
    start_worker();return job

def stop():
    STOP.set()
    if PROCESS and PROCESS.poll() is None:PROCESS.terminate()
    return {'state':'STOPPED'}

def run_job(job):
    global PROCESS
    import yt_dlp
    folder=ROOT/settings.recordings_dir/'sessions'/job['id'];folder.mkdir(parents=True,exist_ok=True)
    source=folder/'source.mp4'
    if source.is_file() and job.get('duration_seconds') and not job.get('is_live'):
        # Resuming a local VOD needs neither another download nor another network
        # metadata extraction. The detector rechecks the actual file duration.
        update(job,'DETECTING_MATCH',capture_seconds=job['duration_seconds'])
        analyze_source(job,source)
        return
    last_progress=[0.0]
    def progress(d):
        if STOP.is_set():raise RuntimeError('STOPPED')
        if d['status']=='downloading' and time.monotonic()-last_progress[0]>=1:
            last_progress[0]=time.monotonic()
            update(job,'DOWNLOADING',downloaded_bytes=d.get('downloaded_bytes'),total_bytes=d.get('total_bytes') or d.get('total_bytes_estimate'),speed_bytes=d.get('speed'),eta_seconds=d.get('eta'))
    from capture.urls import download_format
    options={'quiet':True,'no_warnings':True,'noplaylist':True,'format':download_format(job['url']),
             'outtmpl':str(source),'merge_output_format':'mp4','progress_hooks':[progress],
             'socket_timeout':20,'retries':2,'max_filesize':20_000_000_000,'js_runtimes':{'node':{}}}
    with yt_dlp.YoutubeDL(options) as ydl:
        info=ydl.extract_info(job['url'],download=False)
        update(job,title=info.get('title'),duration_seconds=info.get('duration'),is_live=bool(info.get('is_live')))
        if info.get('is_live'):
            # Process finite closed segments immediately during the live capture.
            from capture.signal_scout import monitor,segment_command,SignalScout,PROFILE
            stream_url=info.get('url') or next((f['url'] for f in info.get('requested_formats',[]) if f.get('vcodec')!='none'),None)
            if not stream_url:raise ValueError('La plataforma no proporciono una fuente de video accesible')
            command=segment_command(stream_url);command[1:1]=['-progress','pipe:1','-nostats']
            PROCESS=subprocess.Popen(command,cwd=folder,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
            update(job,'RECORDING')
            def read_progress():
                for line in PROCESS.stdout:
                    key,_,value=line.strip().partition('=')
                    if key=='out_time_us':
                        try:update(job,capture_seconds=int(value)/1e6)
                        except ValueError:pass
            threading.Thread(target=read_progress,daemon=True).start()
            detector=HybridDetector(job)
            monitor(PROCESS,folder,detector,job['url'],lambda msg:update(job,last_log=msg),event=job.get('event'),
                    on_clip=lambda p:update(job,clips=job['clips']+[p.stem]),source_name=job.get('title'))
            if STOP.is_set():update(job,'STOPPED')
            else:update(job,'NEEDS_REVIEW',last_log='La transmisión terminó; revisa la cola de clips')
            return
        if not source.exists():ydl.download([job['url']])
    if STOP.is_set():update(job,'STOPPED');return
    update(job,'DETECTING_MATCH',capture_seconds=job.get('duration_seconds'))
    analyze_source(job,source)

def make_clip(job,source,start,end):
    from capture.youtube import mp4_duration
    # The same match can already exist from manual import or a previous capture session.
    absolute_start=start+job.get('source_offset_seconds',0)
    absolute_end=end+job.get('source_offset_seconds',0)
    with closing(connect()) as c:
        existing=c.execute('SELECT match_id FROM gemini_matches WHERE source_url=? AND ABS(start_seconds-?)<=2 AND ABS(end_seconds-?)<=2',
                           (job['url'],absolute_start,absolute_end)).fetchone()
    if existing:
        existing_path=ROOT/settings.recordings_dir/(existing[0]+'.json')
        if existing_path.is_file() and existing_path.with_suffix('.mp4').is_file():
            update(job,'DETECTING_MATCH',clips=list(dict.fromkeys(job['clips']+[existing[0]])))
            return existing[0]
    mid='partido_'+hashlib.sha256(f"{job['url']}:{start+job.get('source_offset_seconds',0):.3f}:{end+job.get('source_offset_seconds',0):.3f}".encode()).hexdigest()[:12];path=ROOT/settings.recordings_dir/(mid+'.mp4')
    if path.is_file() and path.with_suffix('.json').is_file():
        update(job,'DETECTING_MATCH',clips=list(dict.fromkeys(job['clips']+[mid])))
        return mid
    update(job,'CLIPPING')
    from capture.encoding import encode_clip
    encode_clip(source,path,start,end)
    report={'source':job['url'],'source_name':job.get('title'),'event_code':job.get('event'),
            'capture_job_id':job['id'],'start_seconds':start+job.get('source_offset_seconds',0),'end_seconds':end+job.get('source_offset_seconds',0),'results_seconds':end+job.get('source_offset_seconds',0),
            'clip':str(path),'clip_duration':mp4_duration(path),'analysis_mode':'GEMINI_WEB_LOCAL'}
    queue.enqueue(path.with_suffix('.json'),report)
    update(job,'DETECTING_MATCH',clips=list(dict.fromkeys(job['clips']+[mid])))
    return mid

def analyze_source(job,source):
    import cv2
    from capture.scoreboard_ocr import ScoreboardOCR,Boundaries
    from capture.match_search import MatchSearch
    reader=ScoreboardOCR(clock_region=job.get('clock_region'));bounds=Boundaries();cap=cv2.VideoCapture(str(source))
    duration=cap.get(cv2.CAP_PROP_FRAME_COUNT)/max(1,cap.get(cv2.CAP_PROP_FPS))
    last_end=float(job.get('last_completed_seconds') or 0)
    search=MatchSearch(last_end)
    started=time.monotonic();last_update=0;high_water=0;previous_mode=None
    base_samples=job.get('search_samples',0);base_inspections=job.get('inspection_samples_skipped',0)
    try:
        second=max(0,int(job.get('active_match_start_seconds') or job.get('last_completed_seconds') or ((job.get('analysis_seconds') or 0)-330)))
        scan_start=second
        high_water=second
        while second<int(duration):
            if STOP.is_set():update(job,'STOPPED');return
            cap.set(cv2.CAP_PROP_POS_MSEC,second*1000);ok,frame=cap.read()
            if not ok:
                second+=6
                continue
            reading=reader.read(frame);interval=bounds.observe(second,reading)
            high_water=max(high_water,second)
            following=search.advance(second,reading,bounds,interval)
            now=time.monotonic()
            values=dict(analysis_seconds=high_water,scan_position_seconds=second,
                active_match_start_seconds=bounds.start,detected_match=reading['match_number'],
                detected_teams=reading['teams'],last_ocr=reading['text'][:600],
                scan_mode=search.mode,search_step_seconds=search.step,
                search_samples=base_samples+search.samples,inspection_samples_skipped=base_inspections+search.inspections,
                search_video_seconds_per_wall_second=round(max(0,high_water-scan_start)/max(.001,now-started),2))
            if search.mode!=previous_mode:
                labels={'SKIP_INSPECTION':'Saltando pantallas de inspección · muestras cada 30 s',
                    'SEARCH':'Búsqueda rápida de partidos',
                    'VERIFY_START':'Marcador encontrado · retrocediendo para verificar inicio',
                    'MATCH_END':'Inicio confirmado · buscando final sin releer toda la fase de juego'}
                values['last_log']=labels[search.mode]
                previous_mode=search.mode
            if now-last_update>=.75 or interval or values.get('last_log'):
                update(job,**values);last_update=now
            if interval and interval[0]>=last_end:
                make_clip(job,source,interval[0],min(duration,interval[1]));last_end=interval[1]
                update(job,last_completed_seconds=last_end,active_match_start_seconds=None)
            second=following
        update(job,'COMPLETED' if job['clips'] else 'NEEDS_REVIEW',last_log='Detección local terminada; Gemini tiene su propia cola' if job['clips'] else 'No se confirmaron límites; usa corrección manual del segmento')
    finally:cap.release()

class HybridDetector:
    def __init__(self,job):
        from capture.scoreboard_ocr import ScoreboardOCR,Boundaries
        from capture.signal_scout import SignalScout,PROFILE
        self.reader=ScoreboardOCR();self.bounds=Boundaries();self.signal=SignalScout() if PROFILE.exists() else None
        self.job=job;self.tail=[];self.playing_since=None
    def inspect(self,path,start,end):
        import cv2
        interval=self.signal.inspect(path,start,end) if self.signal else None
        cap=cv2.VideoCapture(str(path));ok,frame=cap.read();cap.release()
        detected=None
        if ok:
            reading=self.reader.read(frame);detected=self.bounds.observe(start,reading)
            update(self.job,analysis_seconds=end,detected_match=reading['match_number'],detected_teams=reading['teams'])
        self.playing_since=self.bounds.start if self.bounds.start is not None else (self.signal.playing_since if self.signal else None)
        # Closed segment is the latest safe endpoint; retain additional post-match frames on VOD.
        if detected:detected=(detected[0],end)
        return interval or detected

def start_worker():
    global WORKER
    with LOCK:
        if WORKER and WORKER.is_alive():return
        STOP.clear()
        def work():
            while not STOP.is_set():
                pending=[j for j in reversed(jobs()) if j['state'] not in {'COMPLETED','FAILED','STOPPED','NEEDS_REVIEW'}]
                if not pending:
                    STOP.wait(1)
                    continue
                job=pending[0]
                try:run_job(job)
                except Exception as exc:
                    LOG.exception('URL job failed %s',job['id'])
                    update(job,'STOPPED' if STOP.is_set() else 'FAILED',errors=job['errors']+[str(exc)[:500]])
        WORKER=threading.Thread(target=work,daemon=True,name='automated-scouting');WORKER.start()
