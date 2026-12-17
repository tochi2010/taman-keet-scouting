import { useEffect,useRef,useState } from 'react'
import { AUTO_API,autoFetch } from '../lib/autonomous'
type Clip={matchId:string;matchNumber:string|null;robots:{teamNumber:number;alliance:string}[];job:{state:string;result?:{autoStartMp4Seconds?:number;startEvidence?:unknown};error?:string}|null}
type Seed={teamNumber:number;alliance:string;box:number[];evidence:string}
export function AutonomousCalibration({onSaved}:{onSaved:()=>void}) {
 const [clips,setClips]=useState<Clip[]>([]),[mid,setMid]=useState(''),[second,setSecond]=useState(0),[start,setStart]=useState('')
 const [points,setPoints]=useState<number[][]>([]),[seeds,setSeeds]=useState<Seed[]>([]),[mode,setMode]=useState('field'),[team,setTeam]=useState(''),[alliance,setAlliance]=useState('red')
 const [corner,setCorner]=useState<number[]|null>(null),[msg,setMsg]=useState(''),[evidence,setEvidence]=useState(''),[width,setWidth]=useState(''),[height,setHeight]=useState(''),[unit,setUnit]=useState('in')
 const image=useRef<HTMLImageElement>(null)
 const clip=clips.find(c=>c.matchId===mid)
 useEffect(()=>{let live=true;const poll=()=>autoFetch<Clip[]>('/clips').then(c=>{if(live)setClips(c)}).catch(e=>{if(live)setMsg(String(e))});void poll();const timer=setInterval(poll,4000);return()=>{live=false;clearInterval(timer)}},[])
 const labels=['superior izquierda','superior derecha','inferior derecha','inferior izquierda']
 return <details className="rounded-xl border border-n33 p-4 space-y-3"><summary>Avanzado · calibración manual opcional</summary>
 <p>Marca las esquinas en el orden de la cancha vista desde arriba, aunque la cámara esté rotada. Usa el punto de contacto con el suelo de cada robot. Tras un corte se necesita otra calibración.</p>
 <label>MP4 <select value={mid} onChange={e=>{setMid(e.target.value);setPoints([]);setSeeds([]);setStart('');setCorner(null)}}><option value="">Seleccionar partido</option>{clips.map(c=><option key={c.matchId} value={c.matchId}>{c.matchNumber??c.matchId} · {c.job?.state??'pendiente'}</option>)}</select></label>
 {mid&&<>
 <div className="flex flex-wrap gap-3"><label>Segundo de calibración MP4 <input className="w-24" type="number" min="0" step=".01" value={second} onChange={e=>{setSecond(Number(e.target.value));setPoints([]);setSeeds([]);setCorner(null)}}/></label><label>Inicio real AUTO (s MP4) <input className="w-24" type="number" min="0" step=".01" value={start} onChange={e=>setStart(e.target.value)} placeholder={String(clip?.job?.result?.autoStartMp4Seconds??'Desconocido')}/></label></div>
 <p>{clip?.job?.state} {clip?.job?.error}</p>
 <div className="flex flex-wrap gap-3"><button onClick={()=>{setMode('field');setPoints([])}}>Repetir 4 esquinas</button><button onClick={()=>setMode('robot')}>Marcar robot (2 esquinas)</button><label>Equipo <input className="w-24" value={team} onChange={e=>setTeam(e.target.value)} list="calibration-roster"/></label><datalist id="calibration-roster">{clip?.robots.map(r=><option key={r.teamNumber} value={r.teamNumber}/>)}</datalist><select value={alliance} onChange={e=>setAlliance(e.target.value)}><option value="red">Roja</option><option value="blue">Azul</option></select></div>
 <p>{mode==='field'?(points.length<4?`Marca esquina ${points.length+1}: ${labels[points.length]}`:'Cuatro esquinas registradas'):`Robot ${team}: ${corner?'esquina inferior derecha':'esquina superior izquierda'}`}</p>
 <div className="relative"><img ref={image} className="w-full cursor-crosshair" alt="Fotograma de calibración" src={`${AUTO_API}/api/autonomous/frame/${mid}?at=${second}`} onClick={e=>{
  const rect=e.currentTarget.getBoundingClientRect(),p=[(e.clientX-rect.left)/rect.width,(e.clientY-rect.top)/rect.height]
  if(mode==='field'){if(points.length<4)setPoints([...points,p]);return}
  if(!corner){setCorner(p);return}
  if(!/^\d+$/.test(team)||Number(team)<=0||!evidence.trim()){setMsg('Introduce equipo y evidencia de identidad antes de marcar');setCorner(null);return}
  const box=[Math.min(corner[0],p[0]),Math.min(corner[1],p[1]),Math.max(corner[0],p[0]),Math.max(corner[1],p[1])]
  setSeeds([...seeds.filter(s=>s.teamNumber!==Number(team)),{teamNumber:Number(team),alliance,box,evidence}]);setCorner(null)
 }}/><svg className="pointer-events-none absolute inset-0 h-full w-full" viewBox="0 0 100 100" preserveAspectRatio="none">{points.map((p,i)=><g key={i}><circle cx={p[0]*100} cy={p[1]*100} r="1" fill="#34d399"/><text x={p[0]*100+1} y={p[1]*100} fontSize="3" fill="#fff">{i+1}</text></g>)}{seeds.map(s=><g key={s.teamNumber}><rect x={s.box[0]*100} y={s.box[1]*100} width={(s.box[2]-s.box[0])*100} height={(s.box[3]-s.box[1])*100} fill="none" stroke={s.alliance==='red'?'#fb7185':'#38bdf8'} strokeWidth=".5"/><text x={s.box[0]*100} y={s.box[1]*100} fontSize="3" fill="#fff">{s.teamNumber}</text></g>)}</svg></div>
 <p>Esquinas: {points.map(p=>p.map(v=>v.toFixed(3)).join(',')).join(' · ')}. Robots: {seeds.map(s=>s.teamNumber).join(', ')||'sin marcar'}.</p>
 <label className="block">Evidencia: reloj, marcador, dorsal e identidad <input className="w-full" value={evidence} onChange={e=>setEvidence(e.target.value)} placeholder="Describe lo verificado en este fotograma y el inicio"/></label>
 <p>Dimensiones físicas opcionales: solo si están verificadas.</p><div className="flex gap-3"><input aria-label="Ancho físico" className="w-24" placeholder="Ancho" type="number" value={width} onChange={e=>setWidth(e.target.value)}/><input aria-label="Alto físico" className="w-24" placeholder="Alto" type="number" value={height} onChange={e=>setHeight(e.target.value)}/><select value={unit} onChange={e=>setUnit(e.target.value)}><option value="in">pulgadas</option><option value="cm">cm</option><option value="m">m</option></select></div>
 <button className="rounded-lg bg-acc px-4 py-2 text-on-acc" disabled={points.length!==4||!seeds.length||!evidence.trim()} onClick={async()=>{try{
  await autoFetch('/jobs/'+mid,{method:'POST',headers:{'Content-Type':'application/json','X-Scouting-Action':'autonomous'},body:JSON.stringify({cameraPoints:points,robots:seeds,second,evidence,autoStartMp4Seconds:start===''?clip?.job?.result?.autoStartMp4Seconds??null:Number(start),startEvidence:{source:'human-reviewed',notes:evidence,second},physicalWidth:width?Number(width):null,physicalHeight:height?Number(height):null,unit})})
  setMsg('En cola: el seguimiento se ejecuta en segundo plano. Los resultados aparecerán automáticamente.');onSaved()
 }catch(e){setMsg(String(e))}}}>Guardar calibración y procesar AUTO</button>
 </>}{msg&&<p role="status">{msg}</p>}
 </details>
}
