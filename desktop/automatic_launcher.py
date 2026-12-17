"""One executable: local backend, dashboard, OCR, queue and dedicated Gemini browser."""
import argparse,os,sys,threading,time,socket,webbrowser,shutil,json
from pathlib import Path

def main():
    frozen=getattr(sys,'frozen',False)
    bundle=Path(getattr(sys,'_MEIPASS',Path(__file__).resolve().parents[1]))
    default=Path(sys.executable).parent/'TamanKeetData' if frozen else bundle
    root=Path(os.environ.get('TAMAN_KEET_DATA_ROOT',str(default))).resolve()
    root.mkdir(parents=True,exist_ok=True)
    os.environ['TAMAN_KEET_DATA_ROOT']=str(root)
    if '--bridge-self-test' in sys.argv:
        from integrations.gemini_browser_agent import self_test
        self_test()
        return
    if sys.argv[1:3]==['-m','yt_dlp']:
        import yt_dlp
        yt_dlp.main(sys.argv[3:])
        return
    # Launch child bridge after preserving the data root selected by the parent.
    if '--bridge' in sys.argv:
        from integrations.gemini_browser_agent import run,stopping,report_status
        try:run()
        finally:
            if stopping():report_status("STOPPED","Puente detenido")
        return
    p=argparse.ArgumentParser();p.add_argument('--url');p.add_argument('--port',type=int,default=8001);p.add_argument('--no-browser',action='store_true');p.add_argument('--self-test',action='store_true');args=p.parse_args()
    if frozen or root != bundle:
        tools=bundle/'tools';os.environ['PATH']=str(tools)+os.pathsep+os.environ.get('PATH','')
        for folder in ['frontend','Scouts/dist']:
            source=bundle/folder;target=root/folder
            if source.exists():shutil.copytree(source,target,dirs_exist_ok=True)
    # Reopen this installation instead of starting duplicate backend/browser processes.
    instance_mutex=None
    if sys.platform=='win32' and not args.self_test:
        import ctypes,hashlib,re
        mutex_name='Local\\TamanKeetScouting-'+hashlib.sha256((str(root)+str(os.getpid())).encode()).hexdigest()[:16]
        instance_mutex=ctypes.windll.kernel32.CreateMutexW(None,False,mutex_name)
        if not instance_mutex:raise OSError('No se pudo reservar la instancia local')
        if ctypes.windll.kernel32.GetLastError()==183:
            for _ in range(20):
                try:
                    origin=json.loads((root/'server.json').read_text(encoding='utf-8'))['origin']
                    if re.fullmatch(r'http://127\.0\.0\.1:\d{1,5}',origin):
                        webbrowser.open(origin+'/control')
                    break
                except (OSError,ValueError,KeyError):time.sleep(0.2)
            print('La aplicacion ya esta abierta.',flush=True)
            return
    # Choose a free loopback port instead of stopping an existing installation.
    port=args.port
    for candidate in range(port,port+30):
        with socket.socket() as s:
            try:s.bind(('127.0.0.1',candidate));port=candidate;break
            except OSError:continue
    else:raise RuntimeError('No hay puerto local disponible')
    os.environ['PORT']=str(port)
    os.environ['ANALYSIS_MODE']='GEMINI_WEB_LOCAL'
    os.environ['ALLOW_PAID_API_FALLBACK']='false'
    os.environ['PAID_BUDGET_USD']='0'
    from backend.config import settings
    settings.port=port
    from backend.app import app
    from fastapi.staticfiles import StaticFiles
    if (root/'Scouts/dist').exists():app.mount('/app',StaticFiles(directory=str(root/'Scouts/dist'),html=True),name='scouting-app')
    from backend.db import db_path
    if db_path().exists():
        import sqlite3
        from datetime import datetime
        backups=root/'backups';backups.mkdir(exist_ok=True)
        with sqlite3.connect(db_path()) as src,sqlite3.connect(backups/('scout-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.db')) as dst:src.backup(dst)
    if args.self_test:
        from backend.db import init_db
        init_db()
        from capture.scoreboard_ocr import ScoreboardOCR
        import numpy as np
        ScoreboardOCR().read(np.zeros((180,320,3),dtype=np.uint8))
        from capture.encoding import encoder
        print(json.dumps({'ok':True,'encoder':encoder(),'data':str(root)}),flush=True);return
    origin=f'http://127.0.0.1:{port}'
    frontend=origin+'/app/?vista=automatica'
    try:
        import urllib.request
        with urllib.request.urlopen('http://127.0.0.1:5173/',timeout=2) as response:
            if b'Scouting' in response.read():frontend='http://127.0.0.1:5173/?vista=automatica'
    except Exception:pass
    os.environ['TAMAN_KEET_FRONTEND']=frontend
    (root/'server.json').write_text(json.dumps({'origin':origin}),encoding='utf-8')
    def open_app():
        import urllib.request
        for _ in range(120):
            try:
                with urllib.request.urlopen(origin+'/api/health',timeout=1) as r:
                    if r.status==200:break
            except Exception:time.sleep(0.5)
        else:return
        if args.url:
            from capture.automated import start
            try:start(args.url)
            except Exception:pass
        if not args.no_browser:
            # Try to open in Chrome explicitly, fallback to default
            chrome_opened = False
            for browser_name in ('chrome', 'google-chrome', 'chromium', 'chromium-browser'):
                try:
                    browser = webbrowser.get(browser_name)
                    browser.open(origin+'/control')
                    chrome_opened = True
                    break
                except webbrowser.Error:
                    continue
            if not chrome_opened:
                webbrowser.open(origin+'/control')
            # Start managed Gemini bridge (opens Chrome with Gemini profile)
            from integrations.browser_manager import start as start_bridge
            start_bridge()
            # Fallback: also open Gemini Web directly in default browser
            import threading, time
            def open_gemini_fallback():
                time.sleep(3)
                try:
                    webbrowser.open('https://gemini.google.com/app')
                except Exception:
                    pass
            threading.Thread(target=open_gemini_fallback, daemon=True).start()
    threading.Thread(target=open_app,daemon=True).start()
    import uvicorn
    print('Tamán Keet: '+origin+'/control',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=port,loop='asyncio')

if __name__=='__main__':
    try:main()
    except Exception:
        import traceback
        traceback.print_exc()
        if getattr(sys,'frozen',False) and not any(arg in sys.argv for arg in ['--bridge','--self-test','-m']):input('No se pudieron iniciar los servicios. Presiona Enter para cerrar.')
        raise
