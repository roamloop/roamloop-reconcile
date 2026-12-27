
;(() => {
'use strict'
const $ = id => document.getElementById(id)
const byId = Object.keys(trial.cases)
let pos = 0, chosen = {}, impact = {}
let chinese = location.hash.endsWith('zh') || (!location.hash.endsWith('en') && /^zh/i.test(navigator.language))
const t = (en,zh) => chinese ? zh : en
const put = (id,en,zh) => $(id).textContent = t(en,zh)
function add(parent,tag,text,cls){
  const node = document.createElement(tag)
  if(cls) node.className = cls
  node.textContent = text || ''
  parent.append(node)
  return node
}
function labels(){
  return {
    choices:{
      evidence_clear:[t('Confirm from records','记录支持确认'),t('Both parcels match this cancellation.','两箱都与本次撤单记录一致。')],
      review:[t('Hold for review','暂缓确认'),t('Check one more fact or ask the warehouse.','还需补查，或请仓库复核。')],
      observe:[t('No cancellation to confirm','照常跟进'),t('This is a routine update.','普通更新，无需确认撤单。')],
      no_result:[t('Our process can’t tell','现有流程无法判断')]
    },
    ratings:{
      unsure:t('Still deciding','还没决定'),
      add_test:t('Add to release tests','加入发版验收'),
      already_covered:t('We test this already','已经覆盖'),
      extra_work:t('Unnecessary review','多余的复查'),
      different_scope:t('Outside our scope','不适用')
    },
    routes:{
      full_order:t('Full cancellation','整单撤销'),
      shipment_api:t('Shipment lookup after cancellation','撤单后查货件'),
      native_request:t('A request for fulfillment 301 only','只请求撤销履约单 301'),
      update:t('Order update','订单更新')
    },
    short:[
      t('Allocation changed','分箱变更'), t('Full match','整单一致'), t('One completed','一箱完成'),
      t('Earlier timestamp','仓库时间较早'), t('Partial request','局部请求'), t('Order update','普通更新'),
      t('Missing row','缺失履约单'), t('Conflicting reads','两次读回冲突')
    ],
    notes:[
      t('Six items in both records. Box 11 should hold one A and two B. The warehouse reports the reverse. Recheck the mapping before confirming.',
        '两边都是六件。11 号箱计划装一件 A、两件 B，仓库记录却是一件 B、两件 A。先核对分箱关系。'),
      t('Both fulfillment orders and both parcels match. The records support a full cancellation at this check. They cannot prove a physical stop.',
        '两张履约单和两箱明细都匹配。此刻的记录支持整单撤销，货物是否实际停发仍由仓库确认。'),
      t('Box 12 reads Completed. Check handoff with the warehouse. A carrier may still be waiting to collect it.',
        '12 号箱显示 Completed。仓库可能仍在等承运商取件，需先核对交接。'),
      t('The warehouse reads 15:09, before the store cancellation at 15:10. The worker asks for another check. A warehouse-first workflow may already have good evidence.',
        '仓库在 15:09 更新，早于店铺 15:10 撤单。对账器要求复核。若流程本来就先撤仓，这可能是多余的工作。'),
      t('The request covers 301. Fulfillment 302 is still open. Two cancelled boxes alone cannot establish a full store cancellation.',
        '请求只涉及 301，302 仍在处理。仓库两箱已撤也不能确认店铺整单撤销。'),
      t('The order is open and the warehouse is processing both boxes. There is no cancellation to confirm.',
        '订单仍在处理，仓库两箱都在备货，尚无撤单需要确认。'),
      t('The independent plan expects 301 and 302. Only 301 came back. Check scope and pagination before treating an absent row as closed.',
        '计划包含 301 和 302，只查到 301。先检查权限和分页，缺行不能视为已撤。'),
      t('Box 12 was Completed on the first read and Cancelled on the second. Reconcile the earlier fulfillment signal even if the latest view looks clear.',
        '12 号箱首次读回是 Completed，再查变成 Cancelled。需要核实先前的履约记录。')
    ]
  }
}
const fmt = x => x.slice(11,16)
function showCard(card,l){
  const order=card.reads[0].shopify.data.order
  put('order','Order 501 · Two parcels','501 号订单 · 两个包裹')
  $('route').textContent=l.routes[card.route]+' · '+t('Expected 301 + 302','预计履约单 301、302')
  $('store').replaceChildren()
  add($('store'),'span',order.cancelledAt?t('Store cancelled ','店铺已撤 ')+fmt(order.cancelledAt):t('Store open','店铺未撤'))
  for(const f of order.fulfillmentOrders.nodes) add($('store'),'span',f.id.split('/').pop()+' '+f.status)
  $('warehouse').replaceChildren()
  card.reads.forEach(({shipbob:wh},i)=>{
    const r=add($('warehouse'),'section','','read')
    add(r,'div',(card.reads.length>1?t('Read ','读回 ')+(i+1)+' · ':'')+t('Warehouse','仓库')+' · '+wh.status,'name')
    const head=add(r,'div','','head')
    for(const h of [t('Box · UTC','箱号 · UTC'),t('Planned','计划装箱'),t('Reported','仓库明细')])add(head,'span',h)
    for(const s of wh.shipments){
      const tr=add(r,'div','','box')
      const first=add(tr,'div')
      add(first,'b','#'+s.id+' · '+fmt(s.last_update_at))
      add(first,'small',s.status)
      const plan=trial.mapping.orders[0].allocations.filter(a=>a.shipment===s.id)
      for(const field of ['planned','observed']){
        const cell=add(tr,'div')
        const quantities=plan.map(a=>field==='planned'?a.qty:s.products.find(p=>p.id===a.product).inventory_items.find(j=>j.id===a.inventory).quantity)
        add(cell,'span',quantities.map((q,j)=>(plan[j].product===401?'A':'B')+'×'+q).join('  '))
      }
    }
  })
  put('foot','A and B are products. All times are on the same day. Each case starts fresh.','A、B 为两种商品。各题独立，同日计时。')
}
function reveal(l,key){
  const e=trial.evidence[key]
  const cmp=chosen[key]==='no_result'?'unknown':chosen[key]===e.result?'same':'diff'
  $('choices').hidden=true
  $('feedback').hidden=false
  $('decide').hidden=true
  $('headline').textContent=cmp==='same'?t('Same decision','结论一致'):cmp==='diff'?t('Different decisions','结论有分歧'):t('No comparison','未能对比')
  $('answer').replaceChildren()
  for(const [label,value] of [[t('Your process','你的流程'),chosen[key]],[t('Order totals¹','汇总法¹'),e.rollup],['Reconcile',e.result]]){
    const line=add($('answer'),'div','','result')
    add(line,'span',label)
    add(line,'b',l.choices[value][0])
  }
  add($('answer'),'p',l.notes[pos])
  put('why','What would you do before the next release?','下次上线前，你会怎么做？')
  $('impact').replaceChildren()
  for(const [code,name] of Object.entries(l.ratings))add($('impact'),'option',name).value=code
  $('impact').value=impact[key]
  $('impact').onchange=()=>{impact[key]=$('impact').value}
  if(pos+1===byId.length)put('next','See my review','查看结果')
  else put('next','Next case →','下一单 →')
  put('help','¹ A rule using aggregate quantities and statuses. Both results were computed locally when the page was built.','¹ 汇总法核对订单总数和状态。两组结果均在生成页面时本地算出。')
}
function save(name,type,body){
  const url=URL.createObjectURL(new Blob([body],{type}))
  const link=add(document.body,'a')
  link.download=name;link.href=url;link.click();link.remove()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}
function wrap(l){
  const picked=byId.filter(k=>impact[k]==='add_test')
  const matches=byId.filter(k=>chosen[k]===trial.evidence[k].result).length
  const missing=byId.filter(k=>chosen[k]==='no_result').length
  const diff=byId.length-missing-matches
  const n=picked.length
  put('kicker','Review complete · 8 synthetic cases','复核完成 · 8 个合成案例')
  put('summary',n?`${n} ${n===1?'case':'cases'} for your next release`:'No new tests selected',n?`选了 ${n} 项发版验收案例`:'未选新增验收案例')
  put('totals',`${matches} matched Reconcile · ${diff} differed · ${missing} unavailable. Agreement measures consistency, not correctness.`,
    `与 Reconcile 一致 ${matches} 项，分歧 ${diff} 项，无法比较 ${missing} 项。一致也可能一起判断错。`)
  $('table').replaceChildren()
  const headings=[t('Case','案例'),t('Your process','你的流程'),'Reconcile',t('Release','下一步')]
  const head=add($('table'),'div','','row')
  for(const h of headings)add(head,'b',h)
  byId.forEach((k,i)=>{
    const row=add($('table'),'div','','row')
    add(row,'b',k+' · '+l.short[i],chosen[k]!==trial.evidence[k].result && chosen[k]!=='no_result'?'diff':'')
    const values=[l.choices[chosen[k]][0],l.choices[trial.evidence[k].result][0],l.ratings[impact[k]]]
    values.forEach((v,j)=>add(row,'span',v).dataset.head=headings[j+1])
  })
  put('hint','Download your choices to replay them. Only the case version and your labels are saved. Nothing is sent.','可下载选择记录供复算。文件仅含案例版本和标签，页面不会提交任何内容。')
  put('download','Save decisions · JSON','保存选择 · JSON')
  put('list','Save checklist · Markdown','导出验收清单 · Markdown')
  put('repeat','Recompute from the same source version','用相同版本源码复算')
  put('post','Run from the project root with Python 3.11+. The worker will run again on the synthetic fixtures.', '在项目根目录使用 Python 3.11+。对账器会重新运行这些合成案例。')
  $('download').onclick=()=>save('handoff.json','application/json',JSON.stringify({schema:trial.schema,version:trial.version,decisions:chosen,impact},null,2)+'\n')
  $('list').hidden=!n
  $('list').onclick=()=>{
    const lines=['# '+t('Cancellation checks','撤单验收清单'),'','Reconcile '+trial.worker+' · '+t('Synthetic orders','合成订单'),'',
      t('Set an expected decision in your runbook before replaying each case.','复跑前先按自己的操作手册确定每项预期结果。'),'']
    for(const k of picked){
      const j=byId.indexOf(k)
      lines.push('- [ ] '+k+' · '+l.short[j]+' — '+l.notes[j])
    }
    lines.push('','Deck '+trial.version,'')
    save('release-checks.md','text/markdown;charset=utf-8',lines.join('\n'))
  }
}

let versions=new URLSearchParams(location.search).get('view')==='versions', pair=null, reading=0
function tab(){
  put('single','Try an order','试一单')
  put('two','Compare releases','比较两个版本')
  $('single').setAttribute('aria-pressed',String(!versions))
  $('two').setAttribute('aria-pressed',String(versions))
  $('changes').hidden=!versions
  if(versions)$('wrap').hidden=$('play').hidden=true
}
function switchPane(use){
  versions=use
  render()
  window.scrollTo(0,0)
}
$('single').onclick=()=>switchPane(false)
$('two').onclick=()=>switchPane(true)

function parseAnswer(raw){
  if(raw.length>4096)throw Error()
  const x=JSON.parse(raw)
  // Every export has a flat header and two fixed-size string maps.
  // This also rejects repeated members silently collapsed by JSON.parse.
  const count=raw.match(/"(?:[^"\\]|\\.)*"\s*:/g)?.length
  if(count!==4+byId.length*2 || Object.keys(x).sort().join()!=='decisions,impact,schema,version'
     || x.schema!==trial.schema || x.version!==trial.version)throw Error()
  const l=labels()
  for(const [name,opts] of [['decisions',l.choices],['impact',l.ratings]]){
    if(Object.keys(x[name]).sort().join()!==byId.join() ||
       byId.some(k=>typeof x[name][k]!=='string'||!Object.hasOwn(opts,x[name][k])))throw Error()
  }
  return x.decisions
}
function clearPair(){
  reading++
  pair=null
  $('firstFile').value=$('secondFile').value=''
  $('compareError').textContent=''
  $('comparePair').disabled=false
}
$('clearPair').onclick=()=>{clearPair();switchPane(true)}
for(const id of ['firstFile','secondFile'])$(id).onchange=()=>{
  reading++
  if(pair){pair=null;render()}
  $('comparePair').disabled=false
  $('compareError').textContent=''
}
$('comparePair').onclick=async()=>{
  const index=++reading
  try{
    const files=[$('firstFile').files[0],$('secondFile').files[0]]
    if(files.some(f=>!f || f.size>4096))throw Error()
    $('comparePair').disabled=true
    const items=await Promise.all(files.map(async f=>parseAnswer(new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer()))))
    if(index!==reading)return
    pair=items
    $('compareError').textContent=''
    $('compareMore').open=false
    switchPane(true)
    $('changeTitle').focus({preventScroll:true})
  } catch{
    if(index!==reading)return
    put('compareError','Choose two original decision files from this deck.','请选择同一题组的两份原始选择记录。')
  } finally{if(index===reading)$('comparePair').disabled=false}
}
function changes(l){
  const data=byId.map((key,i)=>{
    const e=trial.evidence[key], sample=diffDemo.cases.find(r=>r.case===e.name)
    const a=pair?pair[0][key]:sample.before
    const b=pair?pair[1][key]:sample.after
    return {key,i,a,b,c:e.result,case:e.name}
  })
  const same=k=>data.filter(r=>r[k]===r.c).length
  const na=k=>data.filter(r=>r[k]==='no_result').length
  const newly=data.filter(r=>r.b==='evidence_clear' && r.a!==r.b && r.c!=='evidence_clear')
  const rows=data.filter(r=>r.a!==r.b || r.b!==r.c)
  const count=data.filter(r=>r.a!==r.b).length
  const n=data.length
  const scores=`${same('a')}/${n} → ${same('b')}/${n}`
  $('changeMode').textContent=pair?t('Two local files · Synthetic decisions','本机两份文件 · 合成题组'):t('Example · Two synthetic connector rules','演示 · 两版模拟连接器规则')
  $('changeTitle').textContent=pair?t(`Agreement  ${scores}`,`与参考结果一致  ${scores}`):t('Both scored 7/8. Which order got worse?','两版都是 7/8，哪一单退步了？')
  if(pair)put('changeSub',`${count} decisions changed. Missing responses  ${na('a')} → ${na('b')}. New full-cancellation conflicts  ${newly.length}.`,
    `判断变化 ${count} 项，无法比较 ${na('a')} → ${na('b')} 项，新出现的整单撤销确认分歧 ${newly.length} 项。`)
  else put('changeSub','A new timing check fixes one disagreement. The revised rule also stops after the first box. Compare both releases with the same Reconcile worker.',
    '新版加了时间校验，修正了一处分歧。它也只看了第一箱。用同一版 Reconcile 对比，下面两单的判断变了。')
  const grid=$('sideBySide')
  grid.replaceChildren()
  const headers=[t('Order','订单'),t('Before','旧版'),t('After','新版'),'Reconcile']
  const head=add(grid,'div','','caseRow')
  headers.forEach(h=>add(head,'span',h))
  for(const r of rows){
    const row=add(grid,'div','','caseRow')
    add(row,'b',r.key+' · '+l.short[r.i])
    for(const [k,v] of [r.a,r.b,r.c].entries()){
      const cls=k===1 && r.a!==r.b ? (r.b===r.c?'mended':'new'):''
      add(row,'span',l.choices[v][0],cls).dataset.head=headers[k+1]
    }
    add(row,'p',l.notes[r.i])
  }
  grid.hidden=!rows.length
  if(!pair)put('changeNote','The second box still reads Completed. A customer could get an unsupported confirmation even though the total score stayed flat.',
    '12 号箱仍显示 Completed。总分没变，客服却可能在证据不足时确认整单已撤。')
  else if(rows.length)put('changeNote','Showing changes and outstanding disagreements. Check each decision against your own handoff policy.','列出所有变化和仍未解决的分歧。请按照自己的交付约定逐项复核。')
  else put('changeNote','All eight decisions stayed the same and match the reference.','八项判断均未变化，且与参考结果一致。')
  if(pos===0&&!chosen.R01)put('showOrder','Try an order yourself →','自己试一单 →')
  else put('showOrder','Back to my review →','回到我的复核 →')
  $('showOrder').onclick=()=>switchPane(false)
  $('clearPair').hidden=!pair
  put('clearPair','Clear files','清空文件')
  put('exportDelta','Save the comparison','下载差异')
  $('exportDelta').onclick=()=>save('differences.json','application/json',JSON.stringify({
    schema:'roamloop.display-diff.v1', deck:trial.version,synthetic_only:true,external_execution_verified:false,
    mode:pair?'walkthrough':'synthetic_rule_demo',new_clear_conflicts:newly.map(r=>r.case),
    cases:data.map(r=>({case:r.case,before:r.a,after:r.b,reference:r.c}))
  },null,2)+'\n')
  put('choosePair','Compare two saved reviews','比较自己的两次判断')
  put('uploadHint','Use two handoff.json files saved after the eight cases, one per version. They stay in this tab.','选择两次分别答完八题后保存的 handoff.json。只在当前页面读取。')
  put('firstLabel','Before','旧版')
  put('secondLabel','After','新版')
  put('comparePair','Compare files','查看差异')
  put('howBuilt','Reproduce from the Reconcile source','使用 Reconcile 源码复算')
  put('demoExplained','Use Python 3.11+ in the source folder. Released examples always use synthetic inputs.','在源码根目录使用 Python 3.11+ 运行。示例只用合成输入。')
  $('compute').textContent='python3 -IB acceptance/release.py '+(pair?'--before first.json --after second.json':'--demo')
  put('exits','Exit 1 flags a disagreement. The example produces it on purpose. A match cannot prove that a physical shipment stopped.',
      '退出码 1 表示存在分歧，演示会故意触发。记录一致也不能证明货物已实际停发。')
}

function render(){
  const l=labels()
  document.documentElement.lang=chinese?'zh-CN':'en'
  document.title=t('Two boxes · RoamLoop','两箱货 · 漫游回路')
  put('lang','中文','English')
  put('restart','Restart','重来')
  put('scope','Local exercise · No store, warehouse or customer is contacted.','本地演练 · 不连接店铺、仓库或顾客。')
  put('source','Repository ↗','项目源码 ↗')
  const over=pos===byId.length
  $('play').hidden=over
  $('wrap').hidden=!over
  tab()
  if(versions)return changes(l)
  if(over)return wrap(l)
  const key=byId[pos]
  $('position').textContent=key+' / '+byId.length
  put('mode','Release review · Synthetic orders','发版验收 · 合成订单')
  put('title','Can support confirm the whole order was cancelled?','客服能确认整单已撤吗？')
  put('sub','Pick what your team would say. Compare the evidence, then save the cases worth adding to your release checks.',
    '先按现有流程判断，再核对两种方法的依据。最后可带走一份发版验收清单。')
  showCard(trial.cases[key],l)
  if(chosen[key])return reveal(l,key)
  $('choices').hidden=false
  $('choices').replaceChildren()
  $('decision').setAttribute('aria-label',t('Decision','判断'))
  $('feedback').hidden=true
  $('decide').hidden=false
  put('decide','What does your process say?','按你的流程会怎么判？')
  for(const [code,[heading,note]] of Object.entries(l.choices)){
    const btn=add($('choices'),'button')
    btn.dataset.value=code
    add(btn,'b',heading)
    if(note)add(btn,'span',note)
    btn.onclick=()=>{
      if(key!==byId[pos] || chosen[key])return
      chosen[key]=code
      impact[key]='unsure'
      reveal(l,key)
      $('headline').focus({preventScroll:true})
      if(innerWidth<741)$('decision').scrollIntoView({block:'start'})
    }
  }
  put('help','Your choice reveals the comparison. This page keeps no record after you close it.',
    '选定后显示对照。关闭页面后不保留记录。')
}
function start(){
  render()
  const target=pos===byId.length?'summary':'title'
  $(target).setAttribute('tabindex','-1');$(target).focus({preventScroll:true})
  window.scrollTo(0,0)
}
$('next').onclick=()=>{if(chosen[byId[pos]]){pos++;start()}}
$('restart').onclick=()=>{pos=0;chosen={};impact={};versions=false;clearPair();start()}
$('lang').onclick=()=>{chinese=!chinese;render()}
render()
})()
