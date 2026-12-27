import assert from 'node:assert/strict'
import {test} from 'node:test'
import {spawnSync} from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import {fileURLToPath} from 'node:url'
import './engine.js'
import './example.js'
const {summary,analyze,instant,decode,maxBytes} = CancelScan
const opts = {oneStore:true,key:'name'}
const {shop,warehouse} = CancelExample
const shop1 = 'Name,Id,Cancelled at\n#1,007,2026-10-02 10:00:00 +0000'
const base = 'Store Order ID,Shipment ID,Order Status,Ship Date'
const single = '#1,80,Shipped,2026-10-02 10:00:01'
const trial = (row=single,extra={})=>analyze(shop1,base+'\n'+row,{...opts,...extra})
const cli = (...args)=>spawnSync(process.execPath,[fileURLToPath(new URL('./scan.mjs',import.meta.url)),...args],
  {encoding:'utf8',env:{}})
const code = c=>e=>e.code===c
test('six cancellations, five joined, one appears only after the first shipment',()=>{
  const data=analyze(shop,warehouse,opts)
  assert.deepEqual(data.classified,{later:1,uncertain:2,before:1,cancelled:1,unmatched:1})
  assert.equal(data.totals.matched_cancelled,5)
  assert.equal(data.totals.first_shipment_later,0)
  assert.equal(data.cases[0].parcels.length,2)
  assert.equal(data.cases[1].bucket,'before')
  assert.equal(data.cases[4].parcels[0].kind,'overlap')
  assert.equal(summary(data,new Map(),true).input,'synthetic')
})
test('exact joins, preserve zeroes, explicit hash removal and no fallback',()=>{
  assert.equal(trial('007,17,Cancelled,',{key:'id'}).classified.cancelled,1)
  assert.equal(trial('7,17,Cancelled,',{key:'id'}).usable,'no_matches')
  assert.equal(trial('1,17,Cancelled,').usable,'no_matches')
  assert.equal(trial('1,17,Cancelled,',{key:'digits'}).classified.cancelled,1)
  assert.throws(()=>trial(single,{key:'auto'}),code('key'))
  assert.throws(()=>trial(single,{oneStore:false}),code('single'))
  assert.throws(()=>analyze(shop1.replace('#1','O1'),warehouse,{...opts,key:'digits'}),code('prefix'))
  assert.throws(()=>trial('1.22E+14,40,shipped,'),code('bad_key'))
})
test('unmatched also counts unmapped and sparse product rows',()=>{
  const d=analyze(shop,warehouse+'\n1234,,Shipped,\n',{...opts,key:'id'})
  assert.equal(d.totals.shop_blank_key_rows,1)
  assert.equal(d.totals.warehouse_blank_key_rows,1)
  assert.equal(d.cases.length,6)
  assert.equal(d.usable,'no_matches')
  assert.equal(analyze('Name,Cancelled at\n#301,', warehouse,opts).usable,'no_cancellations')
})
test('repeated product lines do not multiply orders or shipments',()=>{
  assert.equal(trial([single,single,single].join('\n')).cases[0].parcels.length,1)
  const d=trial(single+'\n#1,80,Shipped,2026-10-07 20:30')
  assert.equal(d.classified.uncertain,1)
  assert.equal(d.cases[0].parcels[0].kind,'conflict')
  assert.equal(trial('#1,80,Cancelled,2026-10-02 10:32').classified.uncertain,1)
  assert.equal(trial('#1,80,Completed,').classified.uncertain,1)
  assert.equal(trial('#1,80,Completed,\n#1,81,Completed,2026-10-04').totals.later_with_gaps,1)
})
test('cross-order collisions and mixed shops fail before a result',()=>{
  assert.throws(()=>analyze(shop1+'\n#2,007,',warehouse,opts),code('collision'))
  assert.throws(()=>analyze(shop1+'\n#1,008,',warehouse,opts),code('collision'))
  assert.throws(()=>analyze(shop1+'\n#1,007,2026-10-09',warehouse,opts),code('collision'))
  assert.throws(()=>trial(single+'\n#2,80,Cancelled,'),code('collision'))
  const raw=(fields,values)=>analyze(shop1,base+','+fields+'\n'+values,opts)
  assert.throws(()=>raw('Ingestion Channel Store',single+',A\n#2,81,Cancelled,,B'),code('mixed_store'))
  assert.throws(()=>raw('Sales Channel',single+',Amazon'),code('source'))
  assert.throws(()=>raw('Ingestion Channel',single+',API\n#2,81,Cancelled,,Shopify'),code('channel'))
  assert.throws(()=>raw('ShipBob Master Order ID',single+',101\n#2,81,Cancelled,,101'),code('collision'))
  const d=raw('ShipBob Master Order ID',single+',101\n#1,81,Cancelled,,102')
  assert.equal(d.classified.uncertain,1)
  assert.equal(d.classified.later,0)
  assert.equal(d.cases[0].multiple,true)
})
test('RFC quotes, CRLF, doubled quotes, BOM and multiline fields',()=>{
  const csv='\ufeffName,Cancelled at,Email,Notes\r\n"#3,1",2026-06-01T10:11:11+00:00,PRIVATE,"multi \r\nline ""quoted"", text"\r\n'
  const result=analyze(csv,base+'\r\n"#3,1",80,Shipped,2026-06-01T10:11:12Z',opts)
  assert.equal(result.classified.later,1)
  assert.doesNotMatch(JSON.stringify(result),/PRIVATE|multi |quoted/)
})
test('strict headers, field counts, encoding and truncation',()=>{
  assert.throws(()=>analyze('Name,Id\nA,B',warehouse,opts),code('headers'))
  assert.throws(()=>analyze('Name,Name,Cancelled at\nA,B,',warehouse,opts),code('duplicate_header'))
  assert.throws(()=>analyze(shop,base,opts),code('empty'))
  assert.throws(()=>trial('#1,123,Cancelled'),code('columns'))
  assert.throws(()=>trial('#1,123,Cancelled,"oops'),code('quotes'))
  assert.throws(()=>trial('#1,123,Cancelled,""oops'),code('quotes'))
  assert.throws(()=>trial('a'.repeat(131075)),code('limit'))
  assert.throws(()=>decode(new Uint8Array([255]),'shopify'),code('encoding'))
  assert.throws(()=>decode({byteLength:maxBytes+1},'shopify'),code('limit'))
})
test('no offset guess, invalid calendars and minute/day precision',()=>{
  assert.equal(instant('2026-04-15 08:00:00'),undefined)
  for (const x of ['2026-02-29','2026-03-32','2026-07-00','2026-02-20 00:00:60Z',
    '2026-05-01 24:00:00','2026-02-01T09:03+1459','10/02/2026']) assert.equal(instant(x,true),undefined)
  assert.deepEqual(instant('2024-02-29 14:00:01.1 +1400'),instant('2024-02-29 00:00:01.1Z'))
  assert.equal(trial('#1,77,Shipped,2026-10-02 10:00').classified.uncertain,1)
  assert.equal(trial('#1,77,Shipped,2026-10-02 10:00:00.5').classified.uncertain,1)
  assert.equal(trial('#1,77,Shipped,2026-10-01').classified.before,1)
  assert.equal(trial('#1,77,Shipped,2026-10-03').classified.later,1)
  assert.equal(trial('#1,77,Shipped,10/2/2026 12:30 PM').classified.uncertain,1)
  assert.equal(trial('#1,77,Shipped,10/2/2026 12:30 PM',{mdy:true}).classified.later,1)
  assert.equal(trial('#1,77,Shipped,10/2/2026 12:30 AM',{mdy:true}).classified.before,1)
  assert.equal(trial('#1,77,Shipped,10/2/2026 24:30 PM',{mdy:true}).classified.uncertain,1)
})
test('aggregate export has no row, ID, timestamp or free notes',()=>{
  const d=trial()
  const s=summary(d,new Map([[2,'known']]))
  assert.equal(s.review_by_group.later.known,1)
  assert.doesNotMatch(JSON.stringify(s),/#1|007|80\b|2026|Shipped|shipment_id|shop_domain/)
  assert.throws(()=>summary(d,new Map([[2,'notes']])),code('label'))
})
test('permutation invariance except the deliberately naive baseline',()=>{
  const d=analyze(shop,warehouse,opts)
  const [header,...rows]=warehouse.trim().split('\n')
  const e=analyze(shop,[header,...rows.reverse()].join('\n'),opts)
  assert.deepEqual(d.classified,e.classified)
  assert.equal(e.totals.first_shipment_later,1)
})
test('independent latest-timestamp baseline agrees for 2,000 clean UTC cases',()=>{
  const sh=['Name,Cancelled at'], wh=[base]
  let after=0, state=663
  function rng(){ state = (Math.imul(state,1664525)+1013904223)>>>0;return state }
  const t=Date.UTC(2026,5,5)
  for (let i=0;i<2000;i++) {
    const order='order'+i, n=1+rng()%4
    sh.push(order+','+new Date(t).toISOString())
    const stamps=[]
    for (let j=0;j<n;j++) {
      const v = t+(rng()%2000-1000)*1000
      stamps.push(v)
      wh.push([order,10*i+j,'Shipped',new Date(v).toISOString()].join(','))
    }
    after += Number(Math.max(...stamps)>t)
  }
  assert.equal(analyze(sh.join('\n'),wh.join('\n'),opts).classified.later,after)
})
test('CLI exits distinctly and never returns file names or raw merchant rows',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'cancel-test-'))
  try {
    const shopFile=path.join(dir,'secret-shop.csv'), wareFile=path.join(dir,'secret-ware.csv')
    const args=['--shopify',shopFile,'--shipbob',wareFile,'--single-store','--key','name']
    const result=cli('--demo')
    assert.equal(result.status,0)
    assert.equal(JSON.parse(result.stdout).input,'synthetic')
    fs.writeFileSync(shopFile,shop1.replace('#1','LOCALREF'))
    fs.writeFileSync(wareFile,base+'\n'+single)
    assert.equal(cli(...args).status,3)
    fs.writeFileSync(wareFile,base+'\n'+single.replace('#1','LOCALREF'))
    assert.equal(cli(...args).status,0)
    assert.doesNotMatch(cli(...args).stdout,/LOCALREF|secret-|2026/)
    fs.writeFileSync(wareFile,'junk')
    assert.equal(cli(...args).status,2)
    assert.doesNotMatch(cli(...args).stderr,/junk|secret-|LOCALREF/)
    const bad=cli('--key','name','--key','id')
    assert.equal(bad.status,2)
  } finally { fs.rmSync(dir,{recursive:true,force:true}) }
})
test('missing keys cannot silently override evidence with the same shipment or parent',()=>{
  for(const rows of [['#1,80,Cancelled,',',80,Shipped,2026-10-03'],[',80,Shipped,2026-10-03','#1,80,Cancelled,']]){
    assert.throws(()=>trial(rows.join('\n')),code('collision'))
  }
  const overlaps=base+',ShipBob Master Order ID\n#1,80,Cancelled,,200\n,81,Shipped,2026-10-03,200'
  assert.throws(()=>analyze(shop1,overlaps,opts),code('collision'))
  assert.equal(trial('#1,80,Shipped,\n#1,80,,2026-10-03').classified.uncertain,1)
})
test('no whitespace normalization, conflicting channels or shipment inference',()=>{
  assert.throws(()=>trial('" #1",80,Shipped,2026-10-03'),code('bad_key'))
  assert.throws(()=>analyze(shop1,base+',Source,Sales Channel\n'+single+',Amazon,Shopify',opts),code('source'))
  for (const status of ['Processing','On-Hold','', 'Exception','Cancelled'])
    assert.equal(trial('#1,80,'+status+',2026-10-03').classified.uncertain,1)
})
test('a complete but ambiguous cross-key join cannot produce a later finding',()=>{
  const shop2='Name,Id,Cancelled at\n#7,8,2026-06-01T00:00Z\n#8,7,'
  for(const key of ['id','digits']) {
    const d=analyze(shop2,base+'\n7,5,Shipped,2026-06-10\n8,6,Cancelled,',{...opts,key})
    assert.equal(d.totals.matched_all,2)
    assert.equal(d.totals.ambiguous_key,1)
    assert.equal(d.classified.uncertain,1)
  }
  const self=analyze(shop2.replace('#7,8','#7,7').replace('#8,7','#8,8'),base+'\n7,5,Shipped,2026-06-10',{...opts,key:'id'})
  assert.equal(self.classified.later,1)
})
test('hash collision also works when the Id column was intentionally removed',()=>{
  const s='Name,Cancelled at\n#7,\n7,2026-01-01T00:00Z'
  const d=analyze(s,base+'\n7,17,Shipped,2026-11-11',opts)
  assert.equal(d.totals.ambiguous_key,1)
  assert.equal(d.classified.later,0)
})
