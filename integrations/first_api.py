"""Optional FIRST client. Routes verified against the official v2.0 OpenAPI schema."""
import re
import time
import threading
import httpx
from backend.config import settings

CACHE={}
LOCK=threading.Lock()

def query(resource, event=None, season=None, level='qual', team=None, match=None):
    if not settings.first_api_username or not settings.first_api_token:
        return {'available':False,'reason':'FIRST credentials not configured','data':None}
    if resource not in {'events','teams','schedule','matches','rankings','scores','alliances'}:
        raise ValueError('Recurso FIRST inválido')
    if event is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,32}',event):
        raise ValueError('Código de evento inválido')
    if resource not in {'events','teams'} and not event:
        raise ValueError('Se requiere evento')
    if level not in {'qual','playoff'}: raise ValueError('Nivel inválido')
    season=season or settings.first_season
    if not 2007 <= int(season) <= 2100: raise ValueError('Temporada inválida')
    path=f'/v2.0/{season}/{resource}'
    params={}
    if resource in {'events','teams'}:
        if event:params['eventCode']=event
    else:path+='/'+event
    if resource=='scores':path+='/'+level
    if resource in {'schedule','matches'}:params['tournamentLevel']=level
    if team is not None and resource in {'events','teams','schedule','matches','rankings','scores'}:params['teamNumber']=team
    if match is not None and resource in {'matches','scores'}:params['matchNumber']=match
    key=(path,tuple(params.items()))
    with LOCK:
        cached=CACHE.get(key)
        if cached and cached[0]>time.monotonic(): return cached[1]
    base=settings.first_api_base_url.rstrip('/')
    if not base.startswith('https://'):raise ValueError('FIRST requiere HTTPS')
    with httpx.Client(timeout=20,auth=(settings.first_api_username,settings.first_api_token)) as client:
        response=client.get(base+path,params=params)
        response.raise_for_status()
        result={'available':True,'data':response.json(),'source':'FIRST FTC Events API'}
    with LOCK:
        if len(CACHE)>256:CACHE.clear()
        CACHE[key]=(time.monotonic()+60,result)
    return result
