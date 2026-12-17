import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import ts from 'typescript'

async function load(file){
 const source=(await fs.readFile(new URL(file,import.meta.url),'utf8')).replaceAll('import.meta.env','({})')
 const {outputText}=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}})
 return import('data:text/javascript;base64,'+Buffer.from(outputText).toString('base64'))
}
const {pointAt,splitTrack}=await load('../src/lib/autonomous.ts')
const {importCaptureReports}=await load('../src/lib/aiBridge.ts')
const p=(second,x=20)=>({second,x,y:30,phase:'AUTO'})

test('video offset selects observed sample; a gap never creates a position',()=>{
 const r={autoStartMp4Seconds:7.5,track:[p(7.5),p(7.75),p(10)],gaps:[{start:8,end:9.9}]}
 assert.equal(pointAt(r,.25).second,7.75)
 assert.equal(pointAt(r,1),null)
 assert.equal(pointAt({...r,autoStartMp4Seconds:null},0),null)
})
test('path is split after an occlusion even when spatial endpoints are nearby',()=>{
 assert.equal(splitTrack([p(1),p(1.25),p(10)]).length,2)
 assert.equal(splitTrack([{...p(1),segment:1},{...p(1.25),segment:2}]).length,2)
 assert.equal(splitTrack([p(1),p(1.25)],[{start:1.1,end:1.2}]).length,2)
})
test('legacy capture import retains the original MP4 track and real AUTO start',async()=>{
 const originalFetch=globalThis.fetch,originalWindow=globalThis.window
 const track=[p(7.5),p(7.75)]
 const report={source:'test://fixture',analysis:{matchNumber:'16',redTeams:[8988,6545],blueTeams:[37059,24296],redScore:null,blueScore:null,autoStartMp4Seconds:7.5,robots:[{teamNumber:8988,track,evidence:{}}]}}
 globalThis.window={location:{origin:'http://127.0.0.1'}}
 globalThis.fetch=async(url)=>({ok:true,json:async()=>url.includes('?all_reports=true')?[{id:'partido_000000000000',status:'NEEDS_REVIEW'}]:report})
 try{
  const {matches}=await importCaptureReports()
  const robot=matches.find(m=>m.teamNumber==='8988')
  assert.deepEqual(robot.track,track)
  assert.equal(robot.autoStartMp4Seconds,7.5)
  assert.equal(robot.values.autoLaunched,undefined)
 }finally{globalThis.fetch=originalFetch;globalThis.window=originalWindow}
})
