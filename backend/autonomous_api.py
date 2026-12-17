import json
from pathlib import Path
import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from backend import autonomous as store
from backend.config import ROOT,settings
from capture import autonomous as tracker
from integrations.drive_bridge import ID,read_json

router=APIRouter(prefix='/api/autonomous')


def clip_path(mid):
    if not ID.fullmatch(mid):raise HTTPException(404,'Partido no encontrado')
    path=ROOT/settings.recordings_dir/(mid+'.json')
    if not path.is_file() or not path.with_suffix('.mp4').is_file():raise HTTPException(404,'MP4 no disponible')
    return path


@router.get('/routes')
def routes(team:int|None=None,event:str|None=None,match:str|None=None,alliance:str|None=None,revisions:bool=False,normalize:bool=False):
    return [store.normalized(r,normalize) for r in store.routes(team,event,match,alliance,revisions)]


@router.get('/statistics')
def statistics(team:int,event:str|None=None,match:str|None=None,alliance:str|None=None,normalize:bool=False):
    return store.statistics([store.normalized(r,normalize) for r in store.routes(team,event,match,alliance)])


@router.get('/heatmap')
def heatmap(team:int,kind:str='transit',event:str|None=None,match:str|None=None,alliance:str|None=None,normalize:bool=False):
    if kind not in {'transit','launch','start','end','stop','score'}:raise HTTPException(422,'Mapa desconocido')
    items=store.routes(team,event,match,alliance)
    # Use the most complete provider per match, avoiding source duplication.
    chosen={}
    for r in items:
        if r['matchId'] not in chosen or r['coverage']['fraction']>chosen[r['matchId']]['coverage']['fraction']:chosen[r['matchId']]=r
    if kind in {'launch','score','stop'}:
        for mid,selected in list(chosen.items()):
            actions={}
            for r in items:
                if r['matchId']!=mid:continue
                for a in r.get('actions') or []:
                    actions.setdefault((a['type'],round(a['second']*4)),a)
            chosen[mid]=dict(selected,actions=list(actions.values()))
    return {'cells':store.heatmap(list(chosen.values()),kind,normalize),'coverage':store.statistics(items)}


@router.get('/compare')
def compare(first:int,second:int,normalize:bool=False,radius:float=8):
    if not store.finite(radius) or not 0<radius<=50:raise HTTPException(422,'Radio inválido')
    try:return store.compare(store.normalized(store.get_route(first),normalize),store.normalized(store.get_route(second),normalize),radius)
    except ValueError as e:raise HTTPException(404,str(e)) from e


@router.get('/clips')
def clips():
    result=[]
    for p in (ROOT/settings.recordings_dir).glob('partido_*.json'):
        if not ID.fullmatch(p.stem) or not p.with_suffix('.mp4').is_file():continue
        try:r=read_json(p)
        except (ValueError,OSError):continue
        a=r.get('analysis') or {}
        result.append({'matchId':p.stem,'matchNumber':a.get('matchNumber'),'event':r.get('event_code'),
            'robots':[{'teamNumber':x['teamNumber'],'alliance':x['alliance']} for x in a.get('robots',[])],
            'job':tracker.job(p.stem)})
    return result


@router.get('/jobs/{mid}')
def job(mid:str):
    clip_path(mid)
    return tracker.job(mid)


@router.get('/frame/{mid}')
def frame(mid:str,at:float=0):
    path=clip_path(mid).with_suffix('.mp4')
    if not store.finite(at) or at<0:raise HTTPException(422,'Segundo inválido')
    cap=cv2.VideoCapture(str(path))
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC,at*1000)
        ok,image=cap.read()
        if not ok:raise HTTPException(422,'No hay fotograma en ese segundo')
        ok,data=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,90])
        if not ok:raise HTTPException(422,'No se pudo codificar imagen')
        return Response(data.tobytes(),media_type='image/jpeg',headers={'Cache-Control':'no-store'})
    finally:cap.release()


@router.post('/jobs/{mid}',status_code=202)
async def calibrate(mid:str,request:Request):
    origin=request.headers.get('origin')
    if origin and origin not in {f'http://127.0.0.1:{settings.port}',f'http://localhost:{settings.port}','http://127.0.0.1:5173','http://localhost:5173'}:
        raise HTTPException(403,'Usa el panel de esta computadora')
    if request.headers.get('X-Scouting-Action')!='autonomous':raise HTTPException(403,'Acción local requerida')
    path=clip_path(mid)
    body=await request.body()
    if len(body)>64000:raise HTTPException(413,'Configuración demasiado grande')
    try:
        config=json.loads(body)
        if not isinstance(config,dict):raise ValueError('Se requiere configuración')
        roster={r['teamNumber']:r['alliance'] for r in (read_json(path).get('analysis') or {}).get('robots',[])}
        tracker.validate_config(config,roster)
        tracker.enqueue(mid,config,force=True)
    except (ValueError,TypeError,KeyError) as e:raise HTTPException(422,str(e)) from e
    return {'state':'QUEUED'}


def draw_svg(r):
    parts=store.segments(r['track'],r.get('gaps') or [])
    lines=''.join('<polyline points="'+ ' '.join(f'{p["x"]},{p["y"]}' for p in s)+'" fill="none" stroke="#34d399" stroke-width=".6"/>' for s in parts)
    # Reuse the app's field asset, embedded so the exported SVG is standalone.
    field=ROOT/'Scouts'/'dist'/'field-placeholder.svg'
    if not field.exists():field=Path(__file__).resolve().parents[1]/'Scouts'/'public'/'field-placeholder.svg'
    import base64
    bg='<rect width="100" height="100" fill="#18242d"/>'
    if field.is_file():bg='<image width="100" height="100" preserveAspectRatio="none" href="data:image/svg+xml;base64,'+base64.b64encode(field.read_bytes()).decode()+'"/>'
    ends=''
    if r['track']:
        for p,c in [(r['track'][0],'#4ade80'),(r['track'][-1],'#f97316')]:ends+=f'<circle cx="{p["x"]}" cy="{p["y"]}" r="1.2" fill="{c}"/>'
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="800" height="800">'+bg+lines+ends+'</svg>'


@router.get('/routes/{rid}/export/{format}')
def export(rid:int,format:str,normalize:bool=False):
    try:r=store.normalized(store.get_route(rid),normalize)
    except ValueError as e:raise HTTPException(404,str(e)) from e
    if format=='json':content,mime=json.dumps(r,ensure_ascii=False,indent=2),'application/json'
    elif format=='csv':content,mime=store.export_csv(r),'text/csv; charset=utf-8'
    elif format=='svg':content,mime=draw_svg(r),'image/svg+xml'
    elif format=='png':
        # Rasterize the same self-contained field SVG; CPU renderer has no network access.
        import resvg_py
        content,mime=resvg_py.svg_to_bytes(svg_string=draw_svg(r)),'image/png'
    elif format in {'roadrunner','pedro'}:
        cal=r.get('calibration') or {}
        if not cal.get('valid') or not all(cal.get(k) for k in ('physicalWidth','physicalHeight','unit')):
            raise HTTPException(409,'Waypoints físicos requieren calibración válida y dimensiones verificadas')
        parts=store.segments(r['track'],r.get('gaps') or [])
        content=json.dumps({'experimental':True,'planner':format,'unit':cal['unit'],
            'coordinateFrame':'origin top-left; +x right; +y down. Convert to your robot frame before use.',
            'warning':'Trayectoria observada: no es un programa autónomo listo para ejecutar. Huecos separados; revisar cinemática y colisiones.',
            'segments':[[{'x':p['x']*cal['physicalWidth']/100,'y':p['y']*cal['physicalHeight']/100,'heading':p.get('orientation'),'relativeSecond':p['second']-r['autoStartMp4Seconds']} for p in s] for s in parts]},indent=2)
        mime='application/json'
    else:raise HTTPException(404,'Formato no disponible')
    suffix='json' if format in {'roadrunner','pedro'} else format
    return Response(content,media_type=mime,headers={'Content-Disposition':f'attachment; filename="auto-{r["teamNumber"]}-{rid}.{suffix}"'})
