"""Compare independently identified FIRST match rosters; never replace robot observations."""
import re
from integrations.first_api import query

def compare(report):
    event=report.get('event_code');analysis=report['analysis']
    number=str(analysis.get('matchNumber',''))
    match=re.fullmatch(r'(?:Q(?:M)?[- ]?)?(\d+)',number,re.I)
    if not event or not match:return {'state':'UNAVAILABLE','reason':'Falta evento o número de partido de clasificación'}
    try:response=query('matches',event,report.get('season'),match=int(match[1]))
    except Exception:return {'state':'UNAVAILABLE','reason':'FIRST no respondió; se conserva el resultado local'}
    if not response['available']:return {'state':'UNAVAILABLE','reason':'Sin credenciales FIRST'}
    candidates=response['data'].get('matches',[])
    for official in candidates:
        roster={r.get('teamNumber'):str(r.get('station','')).lower() for r in official.get('teams',[])}
        expected={t:side for side in ('red','blue') for t in analysis[side+'Teams']}
        if set(roster)!=set(expected):continue
        mismatches=[]
        for side,key in [('red','scoreRedFinal'),('blue','scoreBlueFinal')]:
            actual=analysis.get(side+'Score');value=official.get(key)
            if actual is not None and value is not None and actual!=value:mismatches.append(side+'Score')
        if any(not roster[t].startswith(side) for t,side in expected.items()):mismatches.append('alliances')
        return {'state':'CONFLICT' if mismatches else 'MATCHED','mismatches':mismatches,'official':official}
    return {'state':'NEEDS_REVIEW','reason':'FIRST no confirmó el mismo roster'}
