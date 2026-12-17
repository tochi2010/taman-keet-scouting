export const AUTO_API = import.meta.env.VITE_SCOUT_API ?? '/ai-api'
export type TrackPoint = { second:number; phase:string; x:number; y:number; segment?:number; orientation?:number|null; direction?:number|null; confidence?:number|null; evidence?:string; action?:string|null }
export type AutoAction = {type:string; second:number; x?:number|null; y?:number|null; confidence?:number|null; evidence?:string}
export type AutoRoute = {
 id:number; matchId:string; matchNumber:string|null; teamNumber:number; alliance:'red'|'blue'; event?:string|null
 source:string; autoStartMp4Seconds:number|null; track:TrackPoint[]; gaps:{start:number;end:number;reason:string}[]
 actions:AutoAction[]; calibration?:{valid:boolean; physicalWidth?:number;physicalHeight?:number;unit?:string}|null
 coverage:{complete:boolean;observedSeconds:number;fraction:number;segments:number}; status:string
}
export function splitTrack(points:TrackPoint[],gaps:AutoRoute['gaps']=[]) {
 const parts:TrackPoint[][]=[]
 for(const p of points){const last=parts.at(-1)?.at(-1)
  if(!last||p.second-last.second>.6||p.segment!==last.segment||gaps.some(g=>g.start<p.second&&g.end>last.second))parts.push([])
  parts.at(-1)!.push(p)
 }return parts
}
export function pointAt(route:AutoRoute,time:number) {
 if(route.autoStartMp4Seconds===null)return null
 const t=route.autoStartMp4Seconds+time
 // Show observed samples only; hide during every gap. No synthetic interpolation.
 if(route.gaps.some(g=>g.start<=t&&g.end>=t))return null
 return route.track.reduce<TrackPoint|null>((a,p)=>Math.abs(p.second-t)<=.13&&(!a||Math.abs(p.second-t)<Math.abs(a.second-t))?p:a,null)
}
export function openTeam(team:string|number){window.dispatchEvent(new CustomEvent('scouting:team',{detail:String(team)}))}
export async function autoFetch<T>(path:string,init?:RequestInit):Promise<T>{
 const r=await fetch(AUTO_API+'/api/autonomous'+path,init)
 const data=await r.json()
 if(!r.ok)throw Error(data.detail||`Autónomo: ${r.status}`)
 return data as T
}
