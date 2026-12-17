from fastapi import APIRouter, HTTPException
from . import scouting_store as store
from .db import rows, connect
from .config import ROOT
import shutil
router=APIRouter(prefix='/api/scouting')

@router.get('/gemini/matches')
def matches(team: int | None=None,event: str | None=None,season: str | None=None,match: str | None=None,alliance: str | None=None):
    return store.matches(team,event,season,match,alliance)

@router.get('/gemini/matches/{match_id}')
def detail(match_id: str):
    for item in store.matches():
        if item['match_id']==match_id: return item
    raise HTTPException(404,'Partido no encontrado')

@router.get('/gemini/teams')
def teams(team: int | None=None,event: str | None=None,season: str | None=None,match: str | None=None,alliance: str | None=None):
    return store.teams(team=team,event=event,season=season,match=match,alliance=alliance)

@router.get('/gemini/teams/{team_number}')
def team_detail(team_number: int):
    return {'team_number':team_number,'statistics':store.teams(team=team_number),'matches':store.matches(team=team_number)}

@router.get('/schema')
def schema():
    from integrations.drive_bridge import result_schema
    return result_schema()

@router.post('/reconcile')
def reconcile(): return store.reconcile()

@router.get('/dashboard')
def dashboard():
    return {'matches':rows('SELECT COUNT(*) n FROM gemini_matches')[0]['n'],'robots':rows('SELECT COUNT(*) n FROM gemini_robots')[0]['n'],'teams':store.teams(),'disk_free_bytes':shutil.disk_usage(ROOT).free}

@router.get('/jobs')
def jobs():
    from integrations.web_queue_local import jobs,snapshot
    return [{'match_id':p.stem,**snapshot(r),'database':r.get('database',{}),'quality':r.get('quality_review')} for p,r in jobs() if r.get('web_job')]

@router.get('/health')
def health():
    from contextlib import closing
    with closing(connect()) as c:
        integrity=c.execute('PRAGMA quick_check').fetchone()[0]
    return {'ok':integrity=='ok','sqlite':integrity,'disk_free_bytes':shutil.disk_usage(ROOT).free}

@router.get('/first/{resource}')
def first(resource: str,event: str | None=None,season: int | None=None,level: str='qual',team: int | None=None,match: int | None=None):
    from integrations.first_api import query
    import httpx
    try: return query(resource,event,season,level,team,match)
    except ValueError as exc: raise HTTPException(422,str(exc)) from exc
    except httpx.HTTPError as exc: raise HTTPException(502,'FIRST no disponible; se conserva el scouting local') from exc

@router.get('/export.csv')
def export_csv():
    import csv, io
    from fastapi.responses import Response
    buffer=io.StringIO(newline='')
    writer=csv.writer(buffer)
    writer.writerow(['match_id','match_number','team_number','alliance','robot_json'])
    for match in store.matches():
        for robot in match['analysis']['robots']:
            writer.writerow([match['match_id'],match['match_number'],robot['teamNumber'],robot['alliance'],store.encode(robot)])
    return Response(buffer.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="gemini-robots.csv"'})

@router.get('/entries')
def entries():
    from backend.scouting_projection import scouting_entries
    return scouting_entries()
