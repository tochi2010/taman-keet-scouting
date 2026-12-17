"""Projection used by the existing React scouting views; SQLite is the AI source."""
from datetime import datetime
from urllib.parse import quote
from backend.scouting_store import matches

def scouting_entries():
    fields=['autoLeave','autoPark','autoLaunched','autoTips','teleopLaunched','teleopTips','gardenElements','launchAccuracy','defensePlayed','flowerElements','flowerNectar','endPark','driverSkill','robotSpeed']
    result=[]
    seen=set()
    stored_matches=matches()
    for match in stored_matches:
        a=match['analysis'];number=str(a.get('matchNumber') or '')
        if not number:continue
        for r in a['robots']:
            values={k:r[k] for k in fields if isinstance(r.get(k),(int,float,bool)) and (r.get('evidence') or {}).get(k)}
            side=r['alliance'];own=a[side+'Teams'];other=a[('blue' if side=='red' else 'red')+'Teams']
            ally=next((n for n in own if n!=r['teamNumber']),None)
            if ally is not None:values['allyTeam1']=ally
            if a.get(side+'Score') is not None:values['allianceScore']=a[side+'Score']
            opposing='blue' if side=='red' else 'red'
            if a.get(opposing+'Score') is not None:values['opponentAllianceScore']=a[opposing+'Score']
            if r.get('startSpot') is not None:values['startSpot']=r['startSpot']
            if r.get('tags'):values['tags']=','.join(r['tags'])
            official=a.get('officialReview') or {}
            official_robot=next((row for row in (official.get('robots') or []) if row.get('teamNumber')==r['teamNumber']),{})
            for k in ('autoLeave','autoPark','endPark'):
                if isinstance(official_robot.get(k),bool):values[k]=official_robot[k]
            alliance=(official.get('alliances') or {}).get(side) or {}
            if isinstance(alliance.get('officialAutoPoints'),(int,float)):values['officialAutoPoints']=alliance['officialAutoPoints']
            if isinstance(a.get(side+'AutoPoints'),(int,float)):values['observedAllianceAutoPoints']=a[side+'AutoPoints']
            values['notes']=(r.get('notes') or '')+'\nGemini · evidencia y cobertura disponibles en Captura automatica · '+match['match_id']
            safe="~()*!.'-_"
            key='capture-ai-'+quote(match.get('source_url') or match['match_id'],safe=safe)+'-'+quote(number,safe=safe)+'-'+str(r['teamNumber'])
            if key in seen:continue
            seen.add(key)
            result.append({'id':key,'gameId':'ftc-biobuzz-2026','matchNumber':number,'teamNumber':str(r['teamNumber']),'alliance':side,'scoutName':'Gemini · SQLite · revision pendiente','createdAt':int(datetime.fromisoformat(match['created_at']).timestamp()*1000),'values':values,'capture':{'matchId':match['match_id'],'sourceUrl':match.get('source_url'),'updatedAt':match.get('updated_at',match['created_at']),'status':match['validation_status'] if 'validation_status' in match else 'VALIDATED','robot':r,'allianceAutoPoints':a.get(side+'AutoPoints'),'allianceTeleopPoints':a.get(side+'TeleopPoints'),'allianceEndgamePoints':a.get(side+'EndgamePoints'),'scoreboardEvidence':a.get('scoreboardEvidence'),'reviewAudit':a.get('reviewAudit'),'qualityReview':a.get('qualityReview'),'officialReview':a.get('officialReview'),'syncedValues':dict(values)}})
    for entry in result:
        robot=entry['capture']['robot']
        entry['track']=robot.get('track')
        match=next((m for m in stored_matches if m['match_id']==entry['capture']['matchId']),None)
        entry['autoStartMp4Seconds']=match['analysis'].get('autoStartMp4Seconds') if match else None
    return result
