import { useEffect,useRef,useState } from 'react'
import { biobuzzConfig } from '../data/biobuzzConfig'
import { useScoutStore } from '../store/useScoutStore'
import { AUTO_API,autoFetch,type AutoRoute } from '../lib/autonomous'
import { AutonomousField } from './AutonomousField'
import { AutonomousCalibration } from './AutonomousCalibration'

const tabs=['Resumen','Autónomo','TeleOp','Endgame','Estadísticas','Historial','Videos']
type Stats={matches:number;valid:number;complete:number;incomplete:number;usualStart:{x:number|null;y:number|null;samples:number};usualEnd:{x:number|null;y:number|null;samples:number};averageObservedDistance:number|null;distanceSamples:number;averageFirstActionSeconds:number|null;firstActionSamples:number;parkingFrequency:number|null;parkingSamples:number;consistency:number|null;strategyVariants:number|null;mostUsedRoute:unknown;byAlliance:unknown;byStartZone:unknown;actionsCompleted:unknown;method:string}
type Heat={cells:{x:number;y:number;count:number}[]}
type Tactical={status:string;interferences:{relativeSecond:number;distanceFieldUnits:number}[];note?:string}
const button='rounded-lg border border-n33 px-3 py-2'
export function TeamDetail({team,onClose}:{team:string;onClose:()=>void}) {
 const matches=useScoutStore(s=>s.matches).filter(m=>m.teamNumber===team)
 const currentConfig=useScoutStore(s=>s.config)
 const config=currentConfig.gameId==='ftc-biobuzz-2026'?currentConfig:biobuzzConfig
 const [tab,setTab]=useState('Resumen'),[routes,setRoutes]=useState<AutoRoute[]>([]),[other,setOther]=useState<AutoRoute[]>([]),[selected,setSelected]=useState<number[]>([])
 const [primary,setPrimary]=useState<number|null>(null),[otherId,setOtherId]=useState(''),[otherTeam,setOtherTeam]=useState('')
 const [event,setEvent]=useState(''),[match,setMatch]=useState(''),[alliance,setAlliance]=useState(''),[normalize,setNormalize]=useState(false),[heatKind,setHeatKind]=useState('none')
 const [heat,setHeat]=useState<Heat>({cells:[]}),[stats,setStats]=useState<Stats|null>(null),[tactical,setTactical]=useState<Tactical|null>(null)
 const [time,setTime]=useState(0),[speed,setSpeed]=useState(1),[playing,setPlaying]=useState(false),[error,setError]=useState(''),[revision,setRevision]=useState(false)
 const video=useRef<HTMLVideoElement>(null)
 const route=routes.find(r=>r.id===primary)??routes[0]
 const visible=routes.filter(r=>selected.includes(r.id))
 const comparison=other.find(r=>String(r.id)===otherId)
 const params=new URLSearchParams({team,normalize:String(normalize),revisions:String(revision),...(event?{event}:{}),...(match?{match}:{}),...(alliance?{alliance}:{})}).toString()
 useEffect(()=>{let live=true;async function poll(){try{
  const [r,s]=await Promise.all([autoFetch<AutoRoute[]>('/routes?'+params),autoFetch<Stats>('/statistics?'+params)])
  if(live){setRoutes(r);setStats(s);setError('');setSelected(prev=>prev.length?prev.filter(id=>r.some(x=>x.id===id)):r.slice(0,1).map(x=>x.id))}
 }catch(e){if(live)setError(String(e))}}
 void poll();const timer=setInterval(poll,3000);return()=>{live=false;clearInterval(timer)}},[params])
 useEffect(()=>{if(heatKind==='none'){setHeat({cells:[]});return}let live=true;autoFetch<Heat>('/heatmap?'+params+'&kind='+heatKind).then(v=>{if(live)setHeat(v)}).catch(e=>{if(live)setError(String(e))});return()=>{live=false}},[params,heatKind,routes.length])
 useEffect(()=>{if(!/^\d+$/.test(otherTeam)){setOther([]);return}let live=true;autoFetch<AutoRoute[]>('/routes?team='+otherTeam+'&normalize='+normalize).then(r=>{if(live)setOther(r)}).catch(e=>{if(live)setError(String(e))});return()=>{live=false}},[otherTeam,normalize])
 useEffect(()=>{if(!route||!comparison){setTactical(null);return}let live=true;autoFetch<Tactical>(`/compare?first=${route.id}&second=${comparison.id}&normalize=${normalize}`).then(r=>{if(live)setTactical(r)}).catch(e=>{if(live)setError(String(e))});return()=>{live=false}},[route?.id,comparison?.id,normalize])
 useEffect(()=>{setPlaying(false);setTime(0)},[route?.id])
 useEffect(()=>{const v=video.current;if(!v)return;v.playbackRate=speed;if(playing)void v.play().catch(()=>setPlaying(false));else v.pause()},[playing,speed,route?.id,tab])
 useEffect(()=>{function key(e:KeyboardEvent){if(e.key==='Escape')onClose()}window.addEventListener('keydown',key);const prev=document.body.style.overflow;document.body.style.overflow='hidden';return()=>{window.removeEventListener('keydown',key);document.body.style.overflow=prev}},[onClose])
 function seek(t:number,r=route){if(!r||r.autoStartMp4Seconds===null)return;setPrimary(r.id);setTime(Math.max(0,Math.min(30,t)));if(video.current){video.current.currentTime=r.autoStartMp4Seconds+Math.max(0,Math.min(30,t))}}
 const latest=matches.at(-1)
 const phaseFields=(phase:string)=>config.fields.filter(f=>f.phase===phase)
 const showPhase=(phase:string)=><div className="space-y-3">{matches.map(m=><article key={m.id} className="rounded-xl border border-n33 p-3"><h3>Partido {m.matchNumber}</h3><dl>{phaseFields(phase).map(f=><div key={f.id} className="flex justify-between gap-4"><dt>{f.label}</dt><dd>{String(m.values[f.id]??'Desconocido')}</dd></div>)}</dl></article>)}</div>
 const player=route&&<video ref={video} className="w-full rounded-xl" controls preload="metadata" src={`${AUTO_API}/api/streams/reports/${route.matchId}/video`} onLoadedMetadata={()=>{if(video.current&&route.autoStartMp4Seconds!==null)video.current.currentTime=route.autoStartMp4Seconds+time}} onTimeUpdate={()=>{
  if(!video.current||route.autoStartMp4Seconds===null)return
  const t=video.current.currentTime-route.autoStartMp4Seconds
  if(t>=30){video.current.pause();setPlaying(false);setTime(30)}else setTime(Math.max(0,t))
 }} onPlay={()=>setPlaying(true)} onPause={()=>setPlaying(false)} onEnded={()=>setPlaying(false)}/>
 return <div className="fixed inset-0 z-50 overflow-auto bg-n19 p-3 sm:p-7" role="dialog" aria-modal="true" aria-label={`Ficha del equipo ${team}`}>
 <div className="mx-auto max-w-6xl space-y-4"><header className="flex items-center justify-between"><div><p className="text-n75">AUTONOMOUS SCOUTING · FTC BIOBUZZ</p><h1 className="text-3xl font-bold">Equipo {team}</h1></div><button autoFocus className={button} onClick={onClose}>Cerrar ficha</button></header>
 <nav className="flex flex-wrap gap-2" aria-label="Secciones del equipo">{tabs.map(t=><button key={t} className={button+(tab===t?' bg-acc text-on-acc':'')} onClick={()=>setTab(t)}>{t}</button>)}</nav>
 {error&&<p role="alert">{error}</p>}
 {tab==='Resumen'&&<><p>{matches.length} registros de scouting · {stats?.matches??0} partidos con datos de ruta · alianza del último registro: {latest?.alliance??'desconocida'}.</p><p>{latest?.values.notes??'No hay observaciones guardadas de este equipo.'}</p><button className={button} onClick={()=>setTab('Autónomo')}>Explorar autónomos</button></>}
 {tab==='TeleOp'&&showPhase('teleop')}{tab==='Endgame'&&showPhase('endgame')}
 {tab==='Historial'&&<><label><input type="checkbox" checked={revision} onChange={e=>setRevision(e.target.checked)}/> Incluir revisiones de trayectoria</label>{routes.map(r=><p key={r.id}>#{r.id} · partido {r.matchNumber??r.matchId} · {r.source} · {r.track.length} puntos · {r.coverage.complete?'completa':'incompleta'}</p>)}{matches.map(m=><article key={m.id}><h3>Partido {m.matchNumber} · {m.scoutName}</h3><p className="whitespace-pre-wrap">{m.values.notes}</p></article>)}</>}
 {tab==='Estadísticas'&&<><p>Se muestran las observaciones disponibles. Los datos incompletos no cuentan como fallos ni como rutas completas.</p>{stats&&<dl className="grid grid-cols-2 gap-3">{Object.entries({'Partidos válidos':stats.valid,'Partidos completos':stats.complete,'Partidos incompletos':stats.incomplete,'Distancia media observada (0–100)':stats.averageObservedDistance?.toFixed(2)??'Desconocida','Muestras de distancia':stats.distanceSamples,'Tiempo medio primera acción (s)':stats.averageFirstActionSeconds?.toFixed(2)??'Desconocido','Muestras primera acción':stats.firstActionSamples,'Frecuencia PARK':stats.parkingFrequency==null?'Desconocida':(stats.parkingFrequency*100).toFixed(1)+'%','Muestras PARK':stats.parkingSamples,'Consistencia de ruta':stats.consistency==null?'Datos insuficientes':(stats.consistency*100).toFixed(1)+'%','Variantes de estrategia':stats.strategyVariants??'Desconocidas','Inicio habitual':stats.usualStart.x==null?'Desconocido':`${stats.usualStart.x.toFixed(1)}, ${stats.usualStart.y?.toFixed(1)}`,'Final habitual':stats.usualEnd.x==null?'Desconocido':`${stats.usualEnd.x.toFixed(1)}, ${stats.usualEnd.y?.toFixed(1)}`}).map(([k,v])=><div key={k}><dt className="text-n75">{k}</dt><dd>{v}</dd></div>)}</dl>}<p>Método de consistencia: tres celdas de 10×10 (inicio, punto medio y final), solo en rutas completas.</p><pre className="overflow-auto">{JSON.stringify({porAlianza:stats?.byAlliance,porPosicionInicial:stats?.byStartZone,accionesCompletadas:stats?.actionsCompleted,rutaHabitual:stats?.mostUsedRoute},null,2)}</pre></>}
 {(tab==='Autónomo'||tab==='Videos')&&<>
 <div className="flex flex-wrap gap-3"><label>Evento <input className="w-28" value={event} onChange={e=>setEvent(e.target.value)}/></label><label>Partido <input className="w-20" value={match} onChange={e=>setMatch(e.target.value)}/></label><select aria-label="Filtrar alianza" value={alliance} onChange={e=>setAlliance(e.target.value)}><option value="">Ambas alianzas</option><option value="red">Roja</option><option value="blue">Azul</option></select><label><input type="checkbox" checked={normalize} onChange={e=>setNormalize(e.target.checked)}/> Normalizar azul: rotación de 180°</label></div>
 <label>Partido del reproductor <select value={route?.id??''} onChange={e=>{const id=Number(e.target.value);setPrimary(id);setSelected(s=>s.includes(id)?s:[...s,id])}}>{routes.map(r=><option key={r.id} value={r.id}>{r.matchNumber??r.matchId} · {r.source} · {r.alliance}</option>)}</select></label>
 {tab==='Autónomo'&&<>
 <p>{stats?.valid??0} partidos con trayectoria válida · {stats?.incomplete??0} incompletos. Las interrupciones indican zonas no observadas.</p>
 <div className="flex flex-wrap gap-3">{routes.map(r=><label key={r.id}><input type="checkbox" checked={selected.includes(r.id)} onChange={e=>setSelected(s=>e.target.checked?[...s,r.id]:s.filter(id=>id!==r.id))}/> Partido {r.matchNumber??r.matchId} · {r.source} · {Math.round(r.coverage.fraction*100)}% observado</label>)}</div>
 <label>Mapa de calor <select value={heatKind} onChange={e=>setHeatKind(e.target.value)}>{[['none','Sin mapa'],['transit','Zonas transitadas'],['launch','Lanzamientos'],['start','Inicio'],['end','Final'],['stop','Detenciones'],['score','Acciones de puntuación']].map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
 <div className="grid gap-4 md:grid-cols-2"><AutonomousField routes={[...visible,...(comparison?[comparison]:[])]} time={time} heat={heat.cells} fieldImage={config.fields.filter(f=>f.type==='fieldMap').find(f=>f.id==='startSpot')?.imageUrl} onSeek={(t,r)=>{if(r.teamNumber===Number(team))seek(t,r);else seek(t)}}/><div className="space-y-3">{player}<p>Origen superior izquierdo · coordenadas 0–100. Flechas: dirección del desplazamiento observado.</p>{route&&<p>Inicio real: {route.autoStartMp4Seconds??'sin verificar'} s MP4 · {route.coverage.observedSeconds.toFixed(2)} s observados · calibración {route.calibration?.valid?'válida':'sin verificar o invalidada'}.</p>}</div></div>
 <div className="flex gap-3 items-center"><button className={button} disabled={!route||route.autoStartMp4Seconds===null} onClick={()=>{if(time>=30)seek(0);setPlaying(!playing)}}>{playing?'Pausar':'Reproducir'}</button><select aria-label="Velocidad" value={speed} onChange={e=>setSpeed(Number(e.target.value))}>{[.25,.5,1,1.5,2].map(s=><option key={s} value={s}>{s}×</option>)}</select><output>{time.toFixed(2)} / 30 s</output><input aria-label="Tiempo del autónomo" className="flex-1" type="range" min="0" max="30" step=".01" value={time} disabled={route?.autoStartMp4Seconds==null} onChange={e=>seek(Number(e.target.value))}/></div>
 <div className="flex flex-wrap gap-3">{route&&['json','csv','svg','png','roadrunner','pedro'].map(f=><a className={button} key={f} href={`${AUTO_API}/api/autonomous/routes/${route.id}/export/${f}?normalize=${normalize}`} download>{f.toUpperCase()}</a>)}</div><p>Waypoints experimentales: una ruta observada no es un programa autónomo listo para ejecutar. Se requieren dimensiones y calibración válidas para unidades físicas.</p>
 <details className="border border-n33 rounded-xl p-4"><summary>Comparación táctica sincronizada entre equipos</summary><label>Segundo equipo <input className="w-24" inputMode="numeric" value={otherTeam} onChange={e=>{setOtherTeam(e.target.value);setOtherId('')}}/></label><select value={otherId} onChange={e=>setOtherId(e.target.value)}><option value="">Seleccionar ruta histórica</option>{other.map(r=><option key={r.id} value={r.id}>{r.matchNumber??r.matchId} · {r.source} · {r.alliance}</option>)}</select><p>{tactical?.note??'Selecciona dos rutas con inicio verificado.'}</p><p>{tactical?.interferences.length??0} coincidencias espaciales y temporales observadas. Una coincidencia puede indicar uso simultáneo de zona o riesgo de interferencia.</p>{tactical?.interferences.slice(0,30).map((p,i)=><button key={i} className={button} onClick={()=>seek(p.relativeSecond)}>{p.relativeSecond.toFixed(2)} s · separación {p.distanceFieldUnits.toFixed(1)}</button>)}</details>
 <AutonomousCalibration onSaved={()=>{}}/>
 </>}
 {tab==='Videos'&&<>{player}<p>Video original del partido seleccionado; tiempos en segundos del MP4.</p>{matches.map(m=>m.capture?.sourceUrl&&<p key={m.id}><a href={m.capture.sourceUrl} target="_blank" rel="noreferrer">Fuente del partido {m.matchNumber}</a></p>)}</>}
 {!routes.length&&<p>Este equipo todavía no tiene rutas almacenadas. El proceso automático guardará los puntos que pueda verificar; consulta su avance en Captura automática.</p>}
 </>}
 </div></div>
}

export function AutonomousScouting() {
 const matches=useScoutStore(s=>s.matches)
 const [team,setTeam]=useState('')
 const [lookup,setLookup]=useState(''),[url,setUrl]=useState(''),[message,setMessage]=useState(''),[busy,setBusy]=useState(false)
 const [storedTeams,setStoredTeams]=useState<number[]>([])
 useEffect(()=>{autoFetch<AutoRoute[]>('/routes').then(rs=>setStoredTeams([...new Set(rs.map(r=>r.teamNumber))])).catch(()=>{})},[])
 const teams=[...new Set([...matches.map(m=>m.teamNumber),...storedTeams.map(String)])].sort((a,b)=>Number(a)-Number(b))
 return <section className="p-5 space-y-4"><h1 className="text-2xl font-bold">AUTONOMOUS SCOUTING</h1><p>Pega el enlace y comienza. El programa detecta partidos, envía el video a Gemini, obtiene trayectorias y guarda los resultados automáticamente.</p>
 <form className="flex flex-wrap gap-3" onSubmit={async e=>{e.preventDefault();setBusy(true);setMessage('Iniciando captura y Gemini…');try{
  const r=await fetch(AUTO_API+'/api/automatic/start?'+new URLSearchParams({url}),{method:'POST',headers:{'X-Scouting-Action':'automatic-scouting'}});const data=await r.json();if(!r.ok)throw Error(data.detail||'No se pudo iniciar');setMessage('Proceso automático iniciado. Puedes consultar el avance en Captura automática. En el primer uso puede ser necesario iniciar sesión en Gemini.')
 }catch(e){setMessage(String(e))}finally{setBusy(false)}}}><input aria-label="Enlace del video" className="flex-1 rounded-xl border border-n33 bg-n19 p-3" required type="url" value={url} onChange={e=>setUrl(e.target.value)} placeholder="Enlace de YouTube o Twitch"/><button className={button} disabled={busy}>Comenzar</button></form><p role="status">{message}</p>
 <p>Gemini hace la identificación y la primera reconstrucción; OpenCV amplía el seguimiento cuando recibe referencias de cámara verificables. No necesitas marcar robots, calibrar ni copiar JSON.</p>
 <div className="flex flex-wrap gap-3">{teams.map(t=><button className={button} key={t} onClick={()=>setTeam(t)}>Equipo {t}</button>)}</div><form onSubmit={e=>{e.preventDefault();setTeam(lookup)}}><label>Consultar equipo <input className="w-28" type="number" min="1" value={lookup} onChange={e=>setLookup(e.target.value)}/></label><button className={button}>Abrir ficha</button></form><AutonomousCalibration onSaved={()=>{}}/>{/^\d+$/.test(team)&&Number(team)>0&&<TeamDetail key={team} team={team} onClose={()=>setTeam('')}/>}</section>
}
