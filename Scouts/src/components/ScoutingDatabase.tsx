import { openTeam } from '../lib/autonomous'
import { useEffect, useState } from 'react'
const API = import.meta.env.VITE_SCOUT_API ?? '/ai-api'
type Metric = {mean: number | null; observations: number; coverage: number}
type Team = {team_number: number; matches: number; metrics: Record<string, Metric>}
type Match = {match_id: string; match_number: string | null; validation_status: string; analysis: unknown}
type Job = {match_id: string; state: string; error?: string; database?: {stored?: boolean; error?: string}}
export function ScoutingDatabase() {
 const [data,setData]=useState<{matches:number;robots:number;teams:Team[]}|null>(null)
 const [matches,setMatches]=useState<Match[]>([])
 const [jobs,setJobs]=useState<Job[]>([])
 const [error,setError]=useState('')
 const [selected,setSelected]=useState<Match|null>(null)
 const [section,setSection]=useState('Team Analytics')
 useEffect(()=>{
  let active=true
  async function poll(){try{
   const values=await Promise.all(['/dashboard','/gemini/matches','/jobs'].map(async p=>{
    const r=await fetch(API+'/api/scouting'+p,{cache:'no-store'});if(!r.ok)throw Error('SQLite no disponible');return r.json()
   }))
   if(active){setData(values[0]);setMatches(values[1]);setJobs(values[2]);setError('')}
  }catch(e){if(active)setError(String(e))}}
  void poll();const timer=setInterval(poll,5000);return()=>{active=false;clearInterval(timer)}
 },[])
 function download(){const blob=new Blob([JSON.stringify(matches,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='gemini-matches.json';a.click();URL.revokeObjectURL(url)}
 return <section className="rounded-2xl border border-n27 p-4 space-y-4">
 <h2 className="font-bold">Scouting persistente · SQLite</h2>
 <nav className="flex flex-wrap gap-3">{['Live Control Center','Match Monitor','Team Analytics','Database Manager'].map(s=><button key={s} onClick={()=>setSection(s)} className="rounded-xl bg-n27 px-3 py-2">{s}</button>)}</nav>
 {error&&<p role="alert">{error}</p>}
 {data&&<p>{data.matches} partidos · {data.robots} robots almacenados</p>}
 {section==='Live Control Center'&&<div>{jobs.length===0&&<p>Sin trabajos pendientes.</p>}{jobs.map(j=><p key={j.match_id}>{j.match_id} · {j.state} · {j.database?.stored?'En SQLite':j.database?.error||j.error||'Pendiente'}</p>)}</div>}
 {section==='Team Analytics'&&<div className="overflow-auto"><p>Promedios de observaciones disponibles; los valores desconocidos no cuentan como cero.</p>{data?.teams.map(t=><div key={t.team_number}><h3><button onClick={()=>openTeam(t.team_number)}>Equipo {t.team_number}</button> · {t.matches} partidos</h3><table><thead><tr><th>Métrica</th><th>Promedio</th><th>Observaciones</th><th>Cobertura</th></tr></thead><tbody>{Object.entries(t.metrics).filter(([,m])=>m.observations>0).map(([k,m])=><tr key={k}><td>{k}</td><td>{m.mean?.toFixed(2)??'Desconocido'}</td><td>{m.observations}</td><td>{Math.round(m.coverage*100)}%</td></tr>)}</tbody></table></div>)}</div>}
 {section==='Match Monitor'&&<div>{matches.map(m=><button className="block" key={m.match_id} onClick={()=>setSelected(m)}>{m.match_number??m.match_id} · {m.validation_status}</button>)}{selected&&<pre className="overflow-auto max-h-96">{JSON.stringify(selected.analysis,null,2)}</pre>}</div>}
 {section==='Database Manager'&&<div className="space-y-3"><button onClick={download}>Exportar JSON</button><a className="ml-4" href={API+'/api/scouting/export.csv'} download>Exportar CSV</a><button className="ml-4" onClick={async()=>{try{const r=await fetch(API+'/api/scouting/reconcile',{method:'POST'});if(!r.ok)throw Error('Falló reconciliación');const result=await r.json();setError(result.errors.length?`${result.errors.length} archivos requieren revisión`:'')}catch(e){setError(String(e))}}}>Reconciliar archivos</button><p>La cola reintenta los errores de almacenamiento automáticamente.</p></div>}
 </section>
}
