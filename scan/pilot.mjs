/** Pair an incumbent process with a time screen. Everything stays on the operator's device. */
import fs from 'node:fs'
import path from 'node:path'
import {createHash} from 'node:crypto'
import {parseArgs} from 'node:util'
import {pathToFileURL} from 'node:url'
import './engine.js'
import './example.js'
const {analyze,maxBytes,decode}=globalThis.CancelScan
const example=globalThis.CancelExample
const sha=s=>createHash('sha256').update(s).digest('hex')
const want=(v,k='format')=>{if (!v) throw Object.assign(Error(k),{field:k})}
const exact=(obj,keys)=>!!obj && typeof obj==='object' && !Array.isArray(obj) &&
  Object.keys(obj).length===keys.length && keys.every(k=>Object.hasOwn(obj,k))
const read=(file,label)=>{
  const info=fs.lstatSync(file)
  want(info.isFile()&&info.size<=maxBytes,label)
  return decode(fs.readFileSync(file),label)
}
const canonical=o=>JSON.stringify(o,null,2)+'\n'
const save=(dir,file,o)=>fs.writeFileSync(path.join(dir,file),canonical(o),{flag:'wx',mode:0o600})
const local=(dir,file)=>JSON.parse(read(path.join(dir,file),'worksheet'))
const options=d=>({key:d.key,mdy:d.mdy,oneStore:true})
function fixture(shop,wh,opt){
  const input=analyze(shop,wh,opt)
  want(input.usable==='observations','no_comparable_cancellations')
  const sample=[shop.trim(),wh.trim()].some((s,i)=>s.replaceAll('\r\n','\n')===[example.shop,example.warehouse][i].trim())
  const signature=sha(JSON.stringify([sha(shop),sha(wh),opt.key,opt.mdy,'v1']))
  const ids=input.cases.map(x=>x.row)
  return {input,signature,ids,sample}
}
const minutes=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0&&x<=1000000
function validate(sheet,pack,field,allowed) {
  want(exact(sheet,['cohort','minutes','rows'])&&sheet.cohort===pack.signature,'cohort')
  want(minutes(sheet.minutes),'minutes')
  want(Array.isArray(sheet.rows)&&sheet.rows.length===pack.ids.length,'coverage')
  for (const [i,row] of sheet.rows.entries()){
    want(exact(row,['shop_record',field])&&row.shop_record===pack.ids[i],'row_order')
    want(allowed.includes(row[field]),field)
  }
  return sha(JSON.stringify([sheet.cohort,sheet.minutes,sheet.rows.map(r=>[r.shop_record,r[field]])]))
}
function matrix(pack,baseline,review){
  validate(baseline,pack,'existing',['flag','quiet','unknown'])
  validate(review,pack,'evidence',['action','no_action','unresolved'])
  const counts=()=>({both:0,existing_only:0,screen_only:0,neither:0,existing_unknown:0})
  const byEvidence={action:counts(),no_action:counts(),unresolved:counts()}
  let later=0,uncertain=0,unmatched=0
  for (const [i,item] of pack.input.cases.entries()){
    const b=baseline.rows[i].existing, evidence=review.rows[i].evidence
    const flagged=item.bucket==='later'
    if (flagged)later++
    if (item.bucket==='uncertain')uncertain++
    if (item.bucket==='unmatched')unmatched++
    const cell=b==='unknown'?'existing_unknown':b==='flag'?(flagged?'both':'existing_only'):(flagged?'screen_only':'neither')
    byEvidence[evidence][cell]++
  }
  const sum=r=>Object.values(r).reduce((x,y)=>x+y,0)
  const unresolved=sum(byEvidence.unresolved), total=pack.ids.length
  want(Object.values(byEvidence).reduce((n,row)=>n+sum(row),0)===total,'coverage')
  return {version:'paired.v1',input:pack.sample?'synthetic':'operator_supplied',
    evidence_source:'operator_labels',screen_rule:'later_only',cancellations:total,later,uncertain,unmatched,
    later_with_gaps:pack.input.totals.later_with_gaps,
    unresolved,by_evidence:byEvidence,
    baseline_minutes:baseline.minutes,screen_minutes:review.minutes,
    additional_confirmed:byEvidence.action.screen_only,
    additional_cleared:byEvidence.no_action.screen_only,
    existing_exclusive_actions:byEvidence.action.existing_only,
    missed_by_both:byEvidence.action.neither,
    full_pairing:unresolved===0&&baseline.rows.every(row=>row.existing!=='unknown')}
}
const sheet=(pack,field)=>({cohort:pack.signature,minutes:null,rows:pack.ids.map(shop_record=>({shop_record,[field]:null}))})
const baselineHash=(b,pack)=>validate(b,pack,'existing',['flag','quiet','unknown'])
const cohort=(shop,wh,key,mdy)=>fixture(shop,wh,{key,mdy,oneStore:true})
function demo(){
  const pack=cohort(example.shop,example.warehouse,'name',false)
  const b=sheet(pack,'existing'),v=sheet(pack,'evidence')
  b.minutes=4; v.minutes=6
  const prior=['quiet','flag','quiet','quiet','unknown','quiet']
  const outcome=['action','no_action','unresolved','no_action','unresolved','no_action']
  b.rows.forEach((r,i)=>r.existing=prior[i])
  v.rows.forEach((r,i)=>r.evidence=outcome[i])
  return {...matrix(pack,b,v),evidence_source:'invented_for_demo'}
}
const usage=`node scan/pilot.mjs --demo
node scan/pilot.mjs --prepare DIR --shopify shop.csv --shipbob shipments.csv --key name --single-store
node scan/pilot.mjs --record DIR --shopify shop.csv --shipbob shipments.csv
node scan/pilot.mjs --compare DIR --shopify shop.csv --shipbob shipments.csv --frozen DIGEST
Only use approved local files and a new private directory. Keep the digest separate.
See scan/PILOT.md for definitions. No operation is authorized by a result.`
function main(){
  const str={type:'string'},bool={type:'boolean'}
  const {values:a,tokens}=parseArgs({tokens:true,options:{help:bool,demo:bool,prepare:str,record:str,
    compare:str,frozen:str,shopify:str,shipbob:str,key:str,'single-store':bool,mdy:bool}})
  want(tokens.length===new Set(tokens.map(t=>t.name)).size,'options')
  if(!tokens.length || a.help){console.log(usage);return}
  if(a.demo){want(tokens.length===1,'options');return demo()}
  const dirs=['prepare','record','compare'].filter(k=>a[k])
  want(dirs.length===1&&a.shopify&&a.shipbob,'options')
  const mode=dirs[0],dir=path.resolve(a[mode])
  const allowed=['shopify','shipbob',mode,...(mode==='prepare'?['single-store','key','mdy']:mode==='compare'?['frozen']:[])]
  want(Object.keys(a).every(x=>allowed.includes(x)),'options')
  if (mode==='prepare')want(a['single-store']&&a.key,'scope')
  else want(fs.lstatSync(dir).isDirectory(),'worksheet')
  const cfg=mode==='prepare'?{key:a.key,mdy:!!a.mdy}:local(dir,'format.json')
  want(exact(cfg,['key','mdy']),'format')
  const pack=fixture(read(a.shopify,'shopify'),read(a.shipbob,'shipbob'),options(cfg))
  if(mode==='prepare'){
    fs.mkdirSync(dir,{mode:0o700})
    save(dir,'format.json',cfg)
    save(dir,'existing.json',sheet(pack,'existing'))
    save(dir,'evidence.json',sheet(pack,'evidence'))
    return {cancellations:pack.ids.length,next:'Fill existing.json before viewing the screen.'}
  }
  const b=local(dir,'existing.json')
  const digest=baselineHash(b,pack)
  if(mode==='record'){
    save(dir,'frozen.json',{digest})
    return {frozen:digest,next:'Keep this digest separately. Independently label evidence.json.'}
  }
  want(a.frozen===digest&&local(dir,'frozen.json').digest===digest,'changed_baseline')
  return matrix(pack,b,local(dir,'evidence.json'))
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href){
  try { const result=main();if(result)console.log(canonical(result).trimEnd()) }
  catch(err){
    const input=Object.hasOwn(err,'file')
    console.error(JSON.stringify({error:err.field||(input?err.code:'input_or_workspace'),record:input?err.row:null}))
    process.exitCode=2
  }
}
export {cohort,sheet,matrix,demo,baselineHash}
