"""Managed dedicated browser process. Stops via cooperative marker, never kills personal browsers."""
import json,os,subprocess,sys
from pathlib import Path
from backend.config import ROOT,settings
PROCESS=None
HOME=ROOT/'browser-state'

def status():
    try:
        value=json.loads((HOME/'gemini-bridge-status.json').read_text(encoding='utf-8'))
        if PROCESS is not None and PROCESS.poll() is not None and value.get('state')!='ERROR':
            return {'state':'STOPPED','message':'Puente detenido'}
        return value
    except (OSError,ValueError):return {'state':'STOPPED','message':'Inicia Gemini para analizar los MP4 pendientes'}
def start():
    global PROCESS
    if PROCESS and PROCESS.poll() is None:return status()
    HOME.mkdir(parents=True,exist_ok=True);(HOME/'gemini-bridge-stop').unlink(missing_ok=True)
    env=dict(os.environ,TAMAN_KEET_ORIGIN=f'http://127.0.0.1:{settings.port}',TAMAN_KEET_MANAGED_BRIDGE='1',TAMAN_KEET_PROFILE=str(HOME/'gemini-profile'))
    cmd=[sys.executable,'--bridge'] if getattr(sys,'frozen',False) else [sys.executable,'-m','integrations.gemini_browser_agent']
    log=(HOME/'process.log').open('a',encoding='utf-8')
    try:PROCESS=subprocess.Popen(cmd,cwd=ROOT,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    finally:log.close()
    return {'state':'STARTING','message':'Abriendo el navegador dedicado de Gemini'}
def stop():
    HOME.mkdir(parents=True,exist_ok=True);(HOME/'gemini-bridge-stop').touch()
    return {'state':'STOPPING','message':'El navegador terminará su operación actual'}
