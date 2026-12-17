"""Managed dedicated browser process. Stops via cooperative marker, never kills personal browsers."""
import json,os,subprocess,sys,threading,time
from integrations.drive_bridge import atomic_json
from pathlib import Path
from backend.config import ROOT,settings
PROCESS=None
HOME=ROOT/'browser-state'
LOCK=threading.RLock()
WATCHDOG=None
WATCH_STOP=threading.Event()
RESTARTS=0
RETRY_AT=0

def status():
    try:
        value=json.loads((HOME/'gemini-bridge-status.json').read_text(encoding='utf-8'))
        if PROCESS is not None and PROCESS.poll() is not None:
            return {'state':'RECOVERING' if enabled() else 'STOPPED','message':'Recuperando puente' if enabled() else 'Puente detenido','restartCount':RESTARTS}
        value.update(autoRestart=enabled(),restartCount=RESTARTS,retryAt=RETRY_AT or None)
        if isinstance(value.get('updatedAt'),(int,float)):value['heartbeatAgeSeconds']=round(max(0,time.time()-value['updatedAt']),1)
        return value
    except (OSError,ValueError):return {'state':'STOPPED','message':'Inicia Gemini para analizar los MP4 pendientes'}
def _launch():
    global PROCESS
    HOME.mkdir(parents=True,exist_ok=True);(HOME/'gemini-bridge-stop').unlink(missing_ok=True)
    env=dict(os.environ,TAMAN_KEET_ORIGIN=f'http://127.0.0.1:{settings.port}',TAMAN_KEET_MANAGED_BRIDGE='1',TAMAN_KEET_PROFILE=str(HOME/'gemini-profile'))
    cmd=[sys.executable,'--bridge'] if getattr(sys,'frozen',False) else [sys.executable,'-m','integrations.gemini_browser_agent']
    log=(HOME/'process.log').open('a',encoding='utf-8')
    try:PROCESS=subprocess.Popen(cmd,cwd=ROOT,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    finally:log.close()
    atomic_json(HOME/'gemini-bridge-status.json',{'state':'STARTING','message':'Iniciando puente supervisado','updatedAt':time.time(),'processId':PROCESS.pid})

def stop():
    global RETRY_AT
    with LOCK:
        HOME.mkdir(parents=True,exist_ok=True)
        atomic_json(HOME/'bridge-enabled.json',{'enabled':False})
        (HOME/'gemini-bridge-stop').touch()
        RETRY_AT=0
    return {'state':'STOPPING','message':'El navegador terminará su operación actual'}


def enabled():
    try:return json.loads((HOME/'bridge-enabled.json').read_text(encoding='utf-8')).get('enabled') is True
    except (OSError,ValueError):return False


def start():
    global RETRY_AT
    with LOCK:
        HOME.mkdir(parents=True,exist_ok=True)
        atomic_json(HOME/'bridge-enabled.json',{'enabled':True})
        if PROCESS and PROCESS.poll() is None:return status()
        RETRY_AT=0
        _launch()
    start_watchdog()
    return {'state':'STARTING','message':'Abriendo Gemini con recuperación automática'}


def supervise_once(now=None):
    global RETRY_AT,RESTARTS
    now=time.time() if now is None else now
    with LOCK:
        if not enabled():return False
        if PROCESS is not None and PROCESS.poll() is None:return False
        if not RETRY_AT:
            RETRY_AT=now+min(120,5*2**min(RESTARTS,5));return False
        if now<RETRY_AT:return False
        try:_launch()
        except OSError:
            RESTARTS+=1;RETRY_AT=now+min(120,5*2**min(RESTARTS,5));return False
        RESTARTS+=1;RETRY_AT=0
        return True


def start_watchdog():
    global WATCHDOG
    with LOCK:
        if WATCHDOG and WATCHDOG.is_alive():return
        WATCH_STOP.clear()
        def monitor():
            while not WATCH_STOP.wait(5):
                try:supervise_once()
                except Exception:pass
        WATCHDOG=threading.Thread(target=monitor,daemon=True,name='gemini-supervisor');WATCHDOG.start()
