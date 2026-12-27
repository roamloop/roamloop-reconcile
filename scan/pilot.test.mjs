import test from 'node:test'
import A from 'node:assert/strict'
import {cohort,sheet,matrix,demo,baselineHash} from './pilot.mjs'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {spawnSync} from 'node:child_process'
import {fileURLToPath} from 'node:url'
const ex=CancelExample
const pack=cohort(ex.shop,ex.warehouse,'name',false)
const b=sheet(pack,'existing'),e=sheet(pack,'evidence')
b.minutes=4.5;e.minutes=10
b.rows.forEach(r=>r.existing='quiet')
e.rows.forEach(r=>r.evidence='action')
test('separates unresolved, excess review and missed actions',()=>{
 const r=demo()
 A.equal(r.input,'synthetic')
 A.equal(r.evidence_source,'invented_for_demo')
 A.equal(r.unresolved,2)
 A.equal(r.by_evidence.no_action.existing_only,1)
 A.equal(r.additional_confirmed,1)
 A.equal(r.full_pairing,false)
 const all=matrix(pack,b,e)
 A.equal(all.missed_by_both,5)
 A.equal(all.additional_confirmed,1)
 A.equal(all.full_pairing,true)
 const noAction=structuredClone(e)
 noAction.rows.forEach(x=>x.evidence='no_action')
 A.equal(matrix(pack,b,noAction).additional_cleared,1)
 const unknown=structuredClone(b)
 unknown.rows[0].existing='unknown'
 A.equal(matrix(pack,unknown,e).additional_confirmed,0)
 A.equal(matrix(pack,unknown,e).by_evidence.action.existing_unknown,1)
})
test('rejects blanks, incomplete, extra, reordered and cross-file pairs',()=>{
 for(const corrupt of [v=>v.minutes=null,v=>v.minutes=-1,v=>v.minutes=Infinity,v=>v.rows.pop(),
  v=>v.rows[2].evidence='clear',v=>v.rows[1].evidence=null,v=>v.rows[1]=v.rows[2],
  v=>v.rows.reverse(),v=>v.notes='xxx',v=>v.rows[1].customer='x']){
   const bad=structuredClone(e);corrupt(bad);A.throws(()=>matrix(pack,b,bad))
 }
 A.throws(()=>matrix(cohort(ex.shop+'\n',ex.warehouse,'name',false),b,e))
 A.throws(()=>matrix(cohort(ex.shop,ex.warehouse,'name',true),b,e))
 A.throws(()=>matrix(pack,{...b,rows:[]},e))
 A.throws(()=>cohort(ex.shop,ex.warehouse.replaceAll('#3','#9'),'name',false))
})
test('CLI freezes first pass, refuses tampering and never exports the key or row numbers',t=>{
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'pair test '))
 t.after(()=>fs.rmSync(root,{recursive:true,force:true}))
 const write=(file,x)=>fs.writeFileSync(path.join(root,file),typeof x==='string'?x:JSON.stringify(x))
 const read=file=>JSON.parse(fs.readFileSync(path.join(root,file)))
 const cli=fileURLToPath(new URL('pilot.mjs',import.meta.url))
 const args=['--shopify','private-shop.csv','--shipbob','carrier.csv']
 const run=(c,...opts)=>{
   const r=spawnSync(process.execPath,[cli,...args,...opts],{cwd:root,encoding:'utf8'})
   A.doesNotMatch(r.stdout+r.stderr,/private-shop|\.csv|#30[0-9]|secret|2100[0-9]/)
   A.equal(r.status,c,r.stdout+r.stderr)
   return JSON.parse(c?r.stderr:r.stdout)
 }
 write('private-shop.csv',ex.shop);write('carrier.csv',ex.warehouse)
 const prep=['--prepare','round','--key','name','--single-store']
 A.equal(run(0,...prep).cancellations,6)
 run(2,...prep)
 A.deepEqual(read('round/existing.json'),sheet(pack,'existing'))
 A.equal(Object.hasOwn(read('round/evidence.json').rows[0],'bucket'),false)
 run(2,'--record','round')
 write('round/existing.json',b)
 const digest=run(0,'--record','round').frozen
 A.equal(digest,baselineHash(b,pack))
 run(2,'--record','round')
 const compare=['--compare','round','--frozen',digest]
 run(2,...compare)
 write('round/evidence.json',e)
 const out=run(0,...compare)
 A.deepEqual(out,matrix(pack,b,e))
 A.doesNotMatch(JSON.stringify(out),/shop_record|cohort|digest/)
 write('round/existing.json',{...b,minutes:100})
 A.equal(run(2,...compare).error,'changed_baseline')
 write('round/existing.json',b)
 run(2,'--compare','round','--frozen','secret')
 write('carrier.csv',ex.warehouse+' \n')
 run(2,...compare)
})
