import { useId } from 'react'
import { pointAt,splitTrack,type AutoRoute } from '../lib/autonomous'
const colors=['#34d399','#fbbf24','#a78bfa','#fb7185','#38bdf8','#fb923c']
export function AutonomousField({routes,time,onSeek,heat=[],fieldImage='./field-placeholder.svg'}:{routes:AutoRoute[];time:number;onSeek:(time:number,route:AutoRoute)=>void;heat?:{x:number;y:number;count:number}[];fieldImage?:string}) {
 const arrow='arrow-'+useId().replace(/:/g,'')
 const max=Math.max(1,...heat.map(c=>c.count))
 return <svg role="img" aria-label="Cancha FTC BIOBUZZ: trayectorias observadas" viewBox="0 0 100 100" className="w-full rounded-xl bg-n24" style={{maxHeight:520}}>
 <defs><marker id={arrow} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="3" markerHeight="3" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="context-stroke"/></marker></defs>
 <image href={fieldImage} x="0" y="0" width="100" height="100" preserveAspectRatio="none"/>
 {heat.map(c=><rect key={c.x+','+c.y} x={c.x-2.5} y={c.y-2.5} width="5" height="5" fill="#ff541f" opacity={.15+.65*c.count/max}><title>{c.count} observaciones</title></rect>)}
 {routes.map((r,i)=>{const color=colors[i%colors.length],p=pointAt(r,time)
 return <g key={r.id}>
 {splitTrack(r.track,r.gaps).map((s,j)=><polyline key={j} points={s.map(p=>p.x+','+p.y).join(' ')} fill="none" stroke={color} strokeWidth=".55" markerEnd={s.length>1?`url(#${arrow})`:undefined}/>)}
 {r.track.map((p,j)=><circle key={j} cx={p.x} cy={p.y} r=".6" fill={color} tabIndex={0} role="button" aria-label={`Equipo ${r.teamNumber}, MP4 ${p.second} segundos`} onClick={()=>onSeek(r.autoStartMp4Seconds===null?0:p.second-r.autoStartMp4Seconds,r)} onKeyDown={e=>{if(e.key==='Enter')onSeek(r.autoStartMp4Seconds===null?0:p.second-r.autoStartMp4Seconds,r)}}><title>{p.second.toFixed(2)} s MP4 · confianza {p.confidence??'desconocida'}</title></circle>)}
 {r.track.length>0&&<><circle cx={r.track[0].x} cy={r.track[0].y} r="1.5" fill={color} stroke="#fff" strokeWidth=".3"/><text x={r.track[0].x+2} y={r.track[0].y} fontSize="2.5" fill={color}>I · {r.teamNumber}</text><rect x={r.track.at(-1)!.x-1} y={r.track.at(-1)!.y-1} width="2" height="2" fill={color}/></>}
 {r.actions.filter(a=>typeof a.x==='number'&&typeof a.y==='number').map((a,j)=><g key={'a'+j} onClick={()=>onSeek(a.second-(r.autoStartMp4Seconds??0),r)}><circle cx={a.x!} cy={a.y!} r="1.1" fill="none" stroke="#fff" strokeWidth=".4"/><title>{a.type} · MP4 {a.second}s</title></g>)}
 {p&&<g><circle cx={p.x} cy={p.y} r="2" fill={color} stroke="#fff" strokeWidth=".5"/>{p.direction!=null&&<line x1={p.x} y1={p.y} x2={p.x+4*Math.cos(p.direction*Math.PI/180)} y2={p.y+4*Math.sin(p.direction*Math.PI/180)} stroke={color} strokeWidth=".7" markerEnd={`url(#${arrow})`}/>}</g>}
 </g>})}
 </svg>
}
