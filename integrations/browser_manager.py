"""Managed dedicated browser process. Stops via cooperative marker, never kills personal browsers."""
import json,os,shutil,subprocess,sys,threading,time
from integrations.drive_bridge import atomic_json
from pathlib import Path
from backend.config import ROOT,settings
PROCESS=None
HOME=ROOT/'browser-state'
PROFILE=HOME/'gemini-profile'
PROFILE_BACKUP=HOME/'gemini-profile.backup'
CURRENT_PROFILE=None  # Will be set to temp profile on each launch
LOCK=threading.RLock()
WATCHDOG=None
WATCH_STOP=threading.Event()
RESTARTS=0
RETRY_AT=0
LAST_HEARTBEAT=0
HEARTBEAT_TIMEOUT=45  # seconds without bridge heartbeat before force-restart
MAX_RESTARTS_PER_HOUR=12

def status():
    try:
        value=json.loads((HOME/'gemini-bridge-status.json').read_text(encoding='utf-8'))
        proc_alive = PROCESS is not None and PROCESS.poll() is None
        heartbeat_age = max(0, time.time() - value.get('updatedAt', 0)) if isinstance(value.get('updatedAt'), (int,float)) else 999
        stale = heartbeat_age > HEARTBEAT_TIMEOUT
        if not proc_alive:
            state = 'RECOVERING' if enabled() else 'STOPPED'
            msg = 'Recuperando puente' if enabled() else 'Puente detenido'
        elif stale:
            state = 'STALE_HEARTBEAT'
            msg = f'Sin heartbeat {heartbeat_age:.0f}s — forzando reinicio'
        else:
            state = value.get('state', 'UNKNOWN')
            msg = value.get('message', '')
        value.update(
            autoRestart=enabled(),
            restartCount=RESTARTS,
            retryAt=RETRY_AT or None,
            heartbeatAgeSeconds=round(heartbeat_age, 1),
            processAlive=proc_alive,
            profileExists=PROFILE.exists(),
            profileBackupExists=PROFILE_BACKUP.exists(),
            currentProfilePath=str(CURRENT_PROFILE) if CURRENT_PROFILE else None,
        )
        return value
    except (OSError,ValueError):
        return {'state':'STOPPED','message':'Inicia Gemini para analizar los MP4 pendientes','autoRestart':enabled(),'restartCount':RESTARTS,'processAlive':False,'currentProfilePath':None}
def _launch(attempt=0):
    global PROCESS, LAST_HEARTBEAT, RESTARTS, CURRENT_PROFILE
    HOME.mkdir(parents=True,exist_ok=True)
    (HOME/'gemini-bridge-stop').unlink(missing_ok=True)
    
    # Create a FRESH temporary profile for each launch (clean Chrome every time)
    import tempfile
    CURRENT_PROFILE = Path(tempfile.mkdtemp(prefix='gemini-profile-', dir=HOME))
    
    # Profile recovery strategy (only for persistent profile, not temp)
    if attempt == 1 and _restore_profile():
        atomic_json(HOME/'gemini-bridge-status.json',{'state':'PROFILE_RESTORED','message':'Perfil restaurado desde backup','updatedAt':time.time()})
    elif attempt >= 2:
        _nuke_profile()
        atomic_json(HOME/'gemini-bridge-status.json',{'state':'PROFILE_NUKED','message':'Perfil corrupto eliminado, creando nuevo','updatedAt':time.time()})
    
    env=dict(os.environ,
        TAMAN_KEET_ORIGIN=f'http://127.0.0.1:{settings.port}',
        TAMAN_KEET_MANAGED_BRIDGE='1',
        TAMAN_KEET_PROFILE=str(CURRENT_PROFILE)
    )
    cmd=[sys.executable,'--bridge'] if getattr(sys,'frozen',False) else [sys.executable,'-m','integrations.gemini_browser_agent']
    log=(HOME/'process.log').open('a',encoding='utf-8')
    try:
        PROCESS=subprocess.Popen(cmd,cwd=ROOT,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    finally:
        log.close()
    LAST_HEARTBEAT=time.time()
    atomic_json(HOME/'gemini-bridge-status.json',{
        'state':'STARTING',
        'message':'Iniciando puente supervisado (perfil limpio)',
        'updatedAt':time.time(),
        'processId':PROCESS.pid,
        'launchAttempt':attempt,
        'profilePath':str(CURRENT_PROFILE)
    })

def stop():
    global RETRY_AT, PROCESS, CURRENT_PROFILE
    with LOCK:
        HOME.mkdir(parents=True,exist_ok=True)
        atomic_json(HOME/'bridge-enabled.json',{'enabled':False})
        (HOME/'gemini-bridge-stop').touch()
        RETRY_AT=0
        if PROCESS and PROCESS.poll() is None:
            try:
                PROCESS.terminate()
                PROCESS.wait(timeout=10)
            except subprocess.TimeoutExpired:
                PROCESS.kill()
                PROCESS.wait(timeout=5)
            except Exception:
                pass
            PROCESS=None
        # Clean up temporary profile
        if CURRENT_PROFILE and CURRENT_PROFILE.exists():
            try:
                shutil.rmtree(CURRENT_PROFILE, ignore_errors=True)
            except Exception:
                pass
            CURRENT_PROFILE=None
    return {'state':'STOPPING','message':'El navegador terminará su operación actual'}

def force_restart():
    """External trigger: stop + nuke profile + restart."""
    stop()
    _nuke_profile()
    time.sleep(1)
    return start()

def enabled():
    try:return json.loads((HOME/'bridge-enabled.json').read_text(encoding='utf-8')).get('enabled') is True
    except (OSError,ValueError):return False


def start():
    global RETRY_AT, RESTARTS
    with LOCK:
        HOME.mkdir(parents=True,exist_ok=True)
        atomic_json(HOME/'bridge-enabled.json',{'enabled':True})
        if PROCESS and PROCESS.poll() is None:
            return status()
        RETRY_AT=0
        RESTARTS=0  # reset on manual start
        _launch(0)
    start_watchdog()
    return {'state':'STARTING','message':'Abriendo Gemini con recuperación automática'}

def _backup_profile():
    """Backup clean profile after successful start."""
    if PROFILE.exists() and not PROFILE_BACKUP.exists():
        try:
            shutil.copytree(PROFILE, PROFILE_BACKUP, dirs_exist_ok=True)
        except Exception:
            pass

def _restore_profile():
    """Restore profile from backup if current is corrupted."""
    if PROFILE_BACKUP.exists():
        try:
            if PROFILE.exists():
                shutil.rmtree(PROFILE, ignore_errors=True)
            shutil.copytree(PROFILE_BACKUP, PROFILE, dirs_exist_ok=True)
            return True
        except Exception:
            pass
    return False

def _nuke_profile():
    """Delete profile completely (last resort)."""
    try:
        if PROFILE.exists():
            shutil.rmtree(PROFILE, ignore_errors=True)
    except Exception:
        pass


def supervise_once(now=None):
    global RETRY_AT, RESTARTS, LAST_HEARTBEAT
    now=time.time() if now is None else now
    with LOCK:
        if not enabled():
            return False
        
        proc_alive = PROCESS is not None and PROCESS.poll() is None
        
        # Read bridge heartbeat from status file
        try:
            st=json.loads((HOME/'gemini-bridge-status.json').read_text(encoding='utf-8'))
            hb_age = max(0, now - st.get('updatedAt', 0)) if isinstance(st.get('updatedAt'), (int,float)) else 999
        except Exception:
            hb_age = 999
        
        # Process dead OR heartbeat stale
        if proc_alive and hb_age <= HEARTBEAT_TIMEOUT:
            LAST_HEARTBEAT = now
            return False
        
        # Rate limit restarts
        if RESTARTS >= MAX_RESTARTS_PER_HOUR:
            atomic_json(HOME/'gemini-bridge-status.json',{
                'state':'RATE_LIMITED',
                'message':f'Demasiados reinicios ({RESTARTS}/h). Revisa logs.',
                'updatedAt':now,
                'restartCount':RESTARTS
            })
            return False
        
        # Schedule restart with backoff
        if not RETRY_AT:
            RETRY_AT = now + min(60, 3 * 2**min(RESTARTS, 4))
            return False
        if now < RETRY_AT:
            return False
        
        # Launch with recovery attempt
        attempt = min(RESTARTS, 2)
        try:
            _launch(attempt)
        except OSError as e:
            RESTARTS += 1
            RETRY_AT = now + min(60, 3 * 2**min(RESTARTS, 4))
            atomic_json(HOME/'gemini-bridge-status.json',{
                'state':'LAUNCH_FAILED',
                'message':f'Error al lanzar: {e}',
                'updatedAt':now,
                'restartCount':RESTARTS
            })
            return False
        
        RESTARTS += 1
        RETRY_AT = 0
        return True

def start_watchdog():
    global WATCHDOG
    with LOCK:
        if WATCHDOG and WATCHDOG.is_alive():
            return
        WATCH_STOP.clear()
        def monitor():
            while not WATCH_STOP.wait(3):  # check every 3s instead of 5
                try:
                    supervise_once()
                except Exception:
                    pass
        WATCHDOG=threading.Thread(target=monitor,daemon=True,name='gemini-supervisor')
        WATCHDOG.start()
