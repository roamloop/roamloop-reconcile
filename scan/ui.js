'use strict'
;(() => {
const $ = id=>document.getElementById(id)
const D = globalThis.CancelScan, demo = globalThis.CancelExample
let zh = location.hash === '#zh' || (location.hash !== '#en' && (document.documentElement.lang.startsWith('zh') || navigator.language.toLowerCase().startsWith('zh')))
const l = (en,cn)=>zh?cn:en
const copy = {
  task:['Shopify × ShipBob','Shopify × ShipBob'],
  title:['Was a shipment recorded after cancellation?','撤单后，第二箱还有发货记录吗？'],
  lead:['Compare exported orders with every visible parcel. Confirm any gap with the warehouse.','对照两份导出表，按订单查看每一箱。日期有先后，是否造成损失还要查仓。'],
  sample:['Try six examples','试用六笔样单'],your:['Check my CSVs','用自己的表查'],clear:['Clear data','清空文件'],
  local:['Use this file offline on an approved device. Pick one shop, one import channel and all shipment statuses.','在获准使用的设备上离线打开。每次限一家商店、一个导入渠道，仓库导出要包含全部状态。'],
  orders:['Orders','订单'],shipments:['Shipments','货件'],prep:['Which fields should I keep?','如何准备这两份表？'],
  jlabel:['Store Order ID equals','仓库 Store Order ID 对应'],
  choose:['Check one pair, then choose','先手工核一笔，再选字段'],
  name:['Name exactly  (#301 → #301)','Name 原文（#301 → #301）'],
  id:['Id exactly  (7801 → 7801)','Id 原文（7801 → 7801）'],
  digits:['Name without #  (#301 → 301)','Name 去掉首个 #（#301 → 301）'],
  mdy:['I checked that ShipBob slash dates are month/day/year (UTC).','我已确认仓库斜杠日期按月 / 日 / 年记录，使用 UTC。'],
  one:['I confirmed the same shop, channel and key on both sides.','我已核对两边属于同一店铺、同一导入渠道，且选定的键能对应。'],
  run:['Compare exports','开始核对'],
  verdict:['Manual finding','人工复核'],
  unreviewed:['Not checked yet','未复核'],
  additional:['New action missed by our process','原流程漏过，需要处理'],
  known:['Our process already caught this','原流程已发现'],
  benign:['Checked, no action needed','已核实，无需处理'],
  undecided:['Still waiting for evidence','证据不足，待跟进'],
  save:['Save counts only','只下载汇总数'],
  baseline:['What a first-match lookup misses','只查第一箱会漏掉什么？'],
  caveat:['The first parcel in file order is a deliberately simple comparison. A grouped maximum can also find later timestamps on clean data. Confirm each new issue against your usual checks and warehouse records.','第一箱取文件中首个货件，换行顺序会改变这项对照。数据干净时，按单取最大发货时间也能找到晚发记录。只有与原流程和仓库证据逐单对照，才能确认新增问题。'],
  foot:['Works locally. No upload or account. Review labels last until inputs change or you close the page. The JSON contains counts, which can still be commercially sensitive.','文件仅在本页处理。切换文件或关页会清空标记。导出的 JSON 只有统计信息，仍可能涉及经营隐私。'],
  later:['Later date','更晚记录'],uncertain:['Check details','需核实'],before:['Earlier date','更早记录'],
  cancelled:['Cancelled rows','所见均撤'],unmatched:['No match','未匹配'],all:['All','全部'],
  no_clock:['No ship time','缺少发货时间'],overlap:['Times overlap','时间精度不足'],
  bad_clock:['Check time format','核对时间格式'],conflict:['Conflicting fields','字段矛盾'],
  file:['Check the selected file.','请检查选中的文件。'],limit:['Use UTF-8 CSV, up to 24 MiB and 60,000 data rows per file.','请用 UTF-8 CSV，每份最多 24 MiB、60,000 行数据。'],
  encoding:['Save the original as UTF-8 CSV.','请将原表另存为 UTF-8 CSV。'],
  duplicate_header:['Two columns have the same name. Keep one.','识别到重复列名。请核实后保留一列。'],
  headers:['Check the column names shown above. Use comma-separated files.','请按上方字段核对列名，使用英文逗号分隔。'],
  columns:['The number of fields differs from the header.','字段数量与表头不符。'],
  quotes:['Check the CSV quotes.','请检查 CSV 引号是否成对。'],empty:['No data rows found.','没有找到数据行。'],
  bad_key:['An ID is missing or damaged. Use unmodified text IDs.','编号缺失、首尾多空格或被改为科学记数法，请保留原始文本。'],
  prefix:['Use this option only for Shopify names like #301.','此选项仅适用于形如 #301 的 Shopify 订单名。'],
  collision:['An ID points to conflicting orders, shipments or cancellation times. Check the original exports.','同一编号指向冲突的订单、货件或撤单时间，请查原表。'],
  source:['Filter Sales Channel and Source to Shopify.','请把 Sales Channel 与 Source 限定为 Shopify。'],
  channel:['Filter to one ingestion channel.','请只保留一个导入渠道。'],
  mixed_store:['Filter to one ingestion store.','请只保留同一家导入店铺。'],
  chooseFile:['Select two CSV files and confirm the match key.','请选两份表并确认匹配方式。']
}
const t = key=>l(...(copy[key]||copy.file))
const node=(tag,text,cls='')=>{const x=document.createElement(tag); x.textContent=text; x.className=cls; return x}
const count = n=>n.toLocaleString(zh?'zh-CN':'en-US')
let sample=true, revision=0, data, current, pos, filter, reveal=false, reviews=new Map(), error
function language() {
  document.documentElement.lang=zh?'zh-CN':'en'
  document.title=t('title')+' · RoamLoop'
  $('lang').textContent=zh?'English':'简体中文'
  for (const x of document.querySelectorAll('[data-t]')) x.textContent=t(x.dataset.t)
  $('pick').setAttribute('aria-label',l('Select order by record','按记录选择订单'))
  $('prev').setAttribute('aria-label',l('Previous order','上一单'))
  $('next').setAttribute('aria-label',l('Next order','下一单'))
  $('filter').setAttribute('aria-label',l('Order groups','订单分组'))
  $('find').placeholder=l('Shopify record number','输入 Shopify 记录序号')
  $('find').setAttribute('aria-label',$('find').placeholder)
  $('form-help').replaceChildren(...[
    l('Use a local copy. Remove names of people, addresses, email, notes and phone numbers first. Keep the Shopify order Name and Id as text, plus Cancelled at with its UTC offset.','先在本地副本中移除姓名、地址、邮箱、备注和电话。保留订单 Name 和 Id 文本、含时区偏移的 Cancelled at。'),
    l('Include every warehouse status. Keep the four fields above and, if present, Shipment ID’s parent ShipBob Master Order ID, Source, Ingestion Channel, Ingestion Channel Store and Sales Channel. A copied order may have no Store Order ID.','仓库要选全部状态，保留上述四列。有这些列时请一并保留：ShipBob Master Order ID、Source、Ingestion Channel、Ingestion Channel Store、Sales Channel。手工复制的订单可能缺 Store Order ID。'),
    l('Shopify date filters can select by creation, so include older orders. Use UTC for ShipBob. For example, 2026-06-14 12:07:00. Slash dates require the checkbox below. Unknown formats stay unresolved.','Shopify 可能按下单日筛选，请覆盖更早的订单。ShipBob 时间用 UTC，例如 2026-06-14 12:07:00。斜杠日期需手工确认，无法判定的格式保留待核。'),
    t('limit')
  ].map(x=>node('p',x)))
  if (data) show()
  if (error) showError(error)
}
function showError(e) {
  error=e
  const origin=e.file==='shopify'?'Shopify':e.file==='shipbob'?'ShipBob':''
  const row=e.row?l('record '+e.row,'记录 '+e.row):''
  $('message').textContent=[origin,row,t(e.code)].filter(Boolean).join(' · ')
}
function wipe() {
  revision++
  data=null
  current=[]
  error=null
  reveal=false
  reviews.clear()
  $('panel').hidden=true
  for (const i of ['message','status','pick','why','trace','strip','statlines','filter','action']) $(i).replaceChildren()
  $('find').value=''
  $('run').disabled=false
}
function mode(demoMode) {
  wipe()
  sample=demoMode
  $('sample').setAttribute('aria-pressed',String(sample))
  $('your').setAttribute('aria-pressed',String(!sample))
  $('files').reset()
  $('files').hidden=sample
  $('clear').hidden=sample
  if(sample) {
    data=D.analyze(demo.shop,demo.warehouse,{key:'name',oneStore:true})
    start()
  }
}
function start() {
  filter=(sample?'all':D.buckets.find(k=>data.classified[k]))||'all'
  pos=0
  show()
}
function show() {
  $('panel').hidden=false
  const n=data.totals, a=count(n.cancel_records), b=count(n.matched_cancelled)
  $('status').textContent=[sample?l('Synthetic examples','合成样例'):l('Local files','本地文件'),
    l(b+' of '+a+' cancellations matched',a+' 笔撤单，匹配 '+b+' 笔'),
    l(count(n.split)+' with multiple shipments',count(n.split)+' 笔有多个货件')].join(' · ')
  $('filter').replaceChildren()
  for(const k of [...D.buckets,'all']){
    const btn=node('button',t(k))
    const amount=k==='all'?n.cancel_records:data.classified[k]
    btn.append(node('b',count(amount)))
    btn.setAttribute('aria-pressed',String(filter===k))
    btn.disabled=!amount
    btn.onclick=()=>{ filter=k;pos=0;$('find').value='';show() }
    $('filter').append(btn)
  }
  const selected=filter==='all'?data.cases:data.cases.filter(c=>c.bucket===filter)
  const q=$('find').value.trim()
  current=q?selected.filter(c=>String(c.row).startsWith(q)):selected
  if(pos>=current.length)pos=0
  $('work').hidden=!n.cancel_records
  const warnings=[]
  if (!n.cancel_records) warnings.push(l('No nonempty Cancelled at values. Check the export filter.','没有非空撤单时间，请检查导出范围。'))
  if (data.usable==='no_matches') warnings.push(l('No keys matched. Check Name vs Id and the export window.','没有匹配的撤单。请检查 Name、Id 的选择和导出范围。'))
  if (n.ambiguous_key) warnings.push(l(n.ambiguous_key+' matched keys could point to another order. Confirm the mapping outside this report.',n.ambiguous_key+' 个键也能匹配其他订单，请先独立核对编号。'))
  if (n.warehouse_blank_key_rows) warnings.push(l(n.warehouse_blank_key_rows+' shipment rows have no store key. Check manually created replacements.',n.warehouse_blank_key_rows+' 行缺商店键，请另查人工补发。'))
  if (n.shop_blank_key_rows) warnings.push(l(n.shop_blank_key_rows+' Shopify records lack the selected key. They may be extra item rows.',n.shop_blank_key_rows+' 行缺选定商店键，可能是商品续行。'))
  $('message').textContent=warnings.join(' ')
  $('find').hidden=selected.length<=12 && !q
  $('strip').textContent=l('First shipment only '+n.first_shipment_later+' · All shipments '+data.classified.later+' · Later with gaps '+n.later_with_gaps,
    '只查第一箱 '+n.first_shipment_later+' 笔 · 查全部货件 '+data.classified.later+' 笔 · 其中仍有缺口 '+n.later_with_gaps+' 笔')
  detail()
}
function detail(){
  $('prev').disabled=pos<=0
  $('next').disabled=pos>=current.length-1
  $('pick').disabled=!current.length
  $('pick').replaceChildren()
  $('pos').textContent=l('Order ','订单 ')+(current.length?pos+1:0)+' / '+count(current.length)
  $('detail').hidden=!current.length
  $('reveal').hidden=sample || !current.length
  $('reveal').textContent=reveal?l('Hide IDs','隐藏编号'):l('Show IDs','显示编号')
  const index=Math.floor(pos/100)*100
  for(let i=index; i<Math.min(index+100,current.length);i++){
    const record=current[i]
    $('pick').add(new Option((reviews.has(record.row)?'✓ ':'')+ (sample||reveal?record.display:l('Record ','记录 ')+record.row),String(i)))
  }
  $('pick').value=String(pos)
  stats()
  if (!current.length) return
  const c=current[pos]
  const row=(n)=>l('record '+n,'记录 '+n)
  const reasons={
    later:[l('Later ship date','出现更晚的发货时间'),l('Compare the warehouse log and first carrier scan. Dates alone don’t prove a preventable loss.','核对仓库日志和承运商首扫。仅凭时间先后，无法断定损失或责任。')],
    before:[l('Shipment recorded first','先记录发货，后撤单'),l('Review the return or interception process separately.','如需拦截或退件，请单独核实。')],
    cancelled:[l('All visible rows say cancelled','可见货件均标为取消'),l('Missing or reissued parcels may be outside this export.','本次导出可能没有覆盖漏行或补发件。')],
    unmatched:[l('No matching shipment','找不到对应货件'),l('Check import delay, channel, key and manually created replacements.','请检查导入延迟、渠道、编号与人工补发。')],
    uncertain:[l('More evidence needed','还需补证'),c.keyConflict?l('The same key could identify another order. Verify Name and Id independently.','同一键也可能指向另一张订单，请分别核实 Name 和 Id。'):c.multiple?l('Several warehouse orders share this key. Confirm the mapping.','同一键对应多张仓库主单，请核实。'):l('Check the original times and statuses before deciding.','核对时间精度、时区和货件状态后再判断。')]
  }
  const [heading,hint]=reasons[c.bucket]
  const cancel=D.instant(c.at)
  let difference=''
  if (c.bucket==='later') {
    const spans=c.parcels.filter(p=>p.kind==='later').map(p=>D.instant(p.at,true,data.mdy))
    const first=spans.sort((a,b)=>a[0]-b[0])[0]
    if(cancel && first && cancel[1]-cancel[0]<=1000 && first[1]-first[0]<=1000){
      const seconds=(first[0]-cancel[0])/1000
      const unit=seconds%3600===0?[3600,' h',' 小时']:seconds%60===0?[60,' min',' 分钟']:[1,' s',' 秒']
      if(Number.isInteger(seconds)) difference=' · +'+count(seconds/unit[0])+l(unit[1],unit[2])
    }
  }
  $('why').textContent=heading+difference
  $('action').textContent=hint
  $('trace').replaceChildren()
  const trace=(a,b,desc,hot=false)=>{
    const div=node('div','',hot?'trace hot':'trace')
    const left=node('div','')
    left.append(node('span',a),node('strong',b))
    div.append(left,node('div',desc))
    $('trace').append(div)
  }
  const utc=(stamp)=>new Date(stamp[0]).toISOString().replace('T',' ').replace(/\.000Z$/,' UTC')
  const shown=(v,time)=>!v?'':time?(time[1]-time[0]<=1000?utc(time):v+(data.mdy||!/[+-]\d{2}:?\d{2}$/.test(v)?' · UTC':'')):l('Check original','查原表')
  trace('Shopify · '+(reveal?c.display+' · ':'')+row(c.row),l('Cancelled','商店撤单'),shown(c.at,cancel))
  const ordered=c.parcels
  const visible=ordered.length<=20?ordered:[...ordered].sort((a,b)=>Number(b.kind==='later')-Number(a.kind==='later')).slice(0,20)
  for (const p of visible) {
    const tag=sample||reveal?l('Box ','货件 ')+p.sid:'ShipBob'
    const canonical=/^(shipped|fulfilled|completed|processing|delivered|cancelled|canceled|exception|on[- ]hold|partially fulfilled)$/.test(p.status)
    const value=[canonical?p.status:'',shown(p.at,D.instant(p.at,true,data.mdy))].filter(Boolean).join(' · ')
    trace(tag+' · '+row(p.row),p.kind==='cancelled'?l('Cancelled','已撤销'):t(p.kind),value||'—',p.kind==='later')
  }
  if(ordered.length>20)$('trace').append(node('p',l('Showing 20 of ','展示前 20 个货件，共 ')+ordered.length))
  $('verdict').value=reviews.get(c.row)||'unreviewed'
}
function stats(){
  const after=[...reviews.values()].filter(k=>k==='additional').length
  $('statlines').textContent=l(reviews.size+' marked  ·  '+after+' reported as new actions', '已标记 '+reviews.size+' 笔 · 人工认定原流程漏过 '+after+' 笔')
}
$('verdict').onchange=()=>{
  const r=current[pos].row
  if($('verdict').value==='unreviewed') reviews.delete(r)
  else reviews.set(r,$('verdict').value)
  detail()
}
$('find').oninput=()=>{pos=0;show()}
$('pick').onchange=()=>{pos=Number($('pick').value);detail()}
$('prev').onclick=()=>{if(pos>0){pos--;detail()}}
$('next').onclick=()=>{if(pos<current.length-1){pos++;detail()}}
$('reveal').onclick=()=>{reveal=!reveal;detail()}
$('sample').onclick=()=>{if(!sample)mode(true)}
$('your').onclick=()=>{if(sample)mode(false)}
$('clear').onclick=()=>mode(false)
$('lang').onclick=()=>{zh=!zh;language()}
$('files').onchange=wipe
$('files').onsubmit=async e=>{
  e.preventDefault()
  wipe()
  const rev=revision
  const load=async(id,side)=>{
    const f=$(id).files[0]
    if(!f)throw {code:'chooseFile'}
    if(f.size>D.maxBytes) throw {code:'limit',file:side}
    return D.decode(new Uint8Array(await f.arrayBuffer()),side)
  }
  try{
    $('run').disabled=true
    const opts={key:$('join').value,mdy:$('mdy').checked,oneStore:$('one').checked}
    const [s,w]=await Promise.all([load('shop','shopify'),load('warehouse','shipbob')])
    if(rev!==revision)return
    data=D.analyze(s,w,opts)
    start()
    $('status').scrollIntoView({block:'nearest'})
  } catch(err){ if(rev===revision)showError(err) }
  finally { if(rev===revision)$('run').disabled=false }
}
$('save').onclick=()=>{
  if(!data)return
  const report=D.summary(data,reviews,sample)
  const a=node('a','')
  const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)+'\n'],{type:'application/json'}))
  a.href=url
  a.download=sample?'example-counts.json':'cancellation-counts.json'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),2000)
}
language()
mode(true)
})()
