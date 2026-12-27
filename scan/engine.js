// Same code in a local HTML file and the Node CLI. No requests or storage.
;(() => {
  'use strict'
  const maxBytes = 24 * 1024 * 1024
  const maxRows = 60000
  const shopFields = ['Name', 'Id', 'Cancelled at']
  const warehouseFields = ['Store Order ID', 'Shipment ID', 'Order Status', 'Ship Date',
    'Ingestion Channel Store', 'Sales Channel', 'ShipBob Master Order ID', 'Source', 'Ingestion Channel']
  const buckets = ['later', 'uncertain', 'before', 'cancelled', 'unmatched']
  const labels = ['unreviewed', 'additional', 'known', 'benign', 'undecided']
  function need(ok, code, file = '', row = 0) {
    if (!ok) throw Object.assign(new Error(code), {code, file, row})
  }
  function decode(bytes, file) {
    need(bytes.byteLength <= maxBytes, 'limit', file)
    try { return new TextDecoder('utf-8', {fatal:true}).decode(bytes) }
    catch { need(false, 'encoding', file) }
  }
  const clean = s => s.trim().toLowerCase()
  // CSV record numbers include the header, and count quoted newlines as part of a record.
  // Discard non-input columns immediately. Reject ambiguous parses rather than shifting IDs.
  function table(text, file, wanted, required) {
    need(typeof text === 'string' && text.length <= maxBytes, 'limit', file)
    need(!text.includes('\0'), 'encoding', file)
    let fields, positions, n = 0, line = [], s = '', quoted = false, ended = false
    const out = []
    const field = () => {
      need(line.length < 256 && s.length <= 131072, 'limit', file, n+1)
      line.push(s)
      s = ''
      ended = false
    }
    const record = () => {
      n++
      need(n <= maxRows + 1, 'limit', file)
      if (line.length === 1 && !line[0].trim()) { line = []; return }
      if (!fields) {
        fields = line.map(clean)
        positions = new Map()
        for (const f of wanted) {
          const i = fields.indexOf(clean(f))
          if (i < 0) continue
          need(i === fields.lastIndexOf(clean(f)), 'duplicate_header', file, n)
          positions.set(f, i)
        }
        need(required.every(f => positions.has(f)), 'headers', file)
      } else {
        need(line.length === fields.length, 'columns', file, n)
        if (line.some(x=>x.trim())) {
          const projected = {row:n}
          for (const [f, i] of positions) {
            need(line[i].length <= 512, 'limit', file, n)
            const v = line[i].trim()
            if (v && ['Name','Id','Store Order ID','Shipment ID','ShipBob Master Order ID','Ingestion Channel Store'].includes(f)) {
              need(v === line[i], 'bad_key', file, n)
            }
            projected[f] = v
          }
          out.push(projected)
        }
      }
      line = []
    }
    for (let i = text.charCodeAt(0) === 0xfeff ? 1 : 0; i < text.length; i++) {
      const c = text[i]
      if (quoted) {
        if (c === '"') {
          if (text[i+1] === '"') { i++; s += '"' }
          else { quoted = false; ended = true }
        } else s += c
      } else if (c === ',') field()
      else if (c === '\r' || c === '\n') {
        if (c === '\r' && text[i+1] === '\n') i++
        field()
        record()
      } else if (c === '"') {
        need(!s && !ended, 'quotes', file, n+1)
        quoted = true
      } else {
        need(!ended, 'quotes', file, n+1)
        s += c
      }
      if (s.length > 131072) need(false, 'limit', file, n+1)
    }
    need(!quoted, 'quotes', file, n+1)
    if (line.length || s || ended) { field(); record() }
    need(fields && out.length, 'empty', file)
    return out
  }

  // Return half-open intervals at the precision in the CSV. No Date.parse or local zone.
  // A bare Shopify clock is indeterminate. ShipBob documents its CSV time as UTC.
  function instant(raw, warehouse = false, mdy = false) {
    let str = raw.trim()
    if (mdy && warehouse && str.includes('/')) {
      const u = /^(\d\d?)\/(\d\d?)\/(\d{4})(?: +(\d\d?):(\d\d)(?::(\d\d))? *(AM|PM)?)?$/i.exec(str)
      if (!u) return
      const [,month,day,year,hour,min,sec,meridian] = u
      let hh = Number(hour)
      if (meridian) {
        if (hh < 1 || hh > 12) return
        hh = hh % 12 + (meridian.toUpperCase() === 'PM' ? 12 : 0)
      }
      str = [year, month.padStart(2,'0'), day.padStart(2,'0')].join('-')
      if (hour) str += ' ' + [String(hh).padStart(2,'0'),min,...(sec ? [sec] : [])].join(':')
    }
    const parts = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)? *(Z|UTC|[+-]\d{2}:?\d{2})?)?$/i.exec(str)
    if (!parts) return
    const [,y,m,d,h,min,s,frac,tz] = parts
    if (!warehouse && !tz) return
    const yy = +y, mm = +m, dd = +d
    if (yy < 1970 || yy > 2199 || mm < 1 || mm > 12 || dd < 1 ||
        dd > new Date(Date.UTC(yy,mm,0)).getUTCDate() || +h > 23 || +min > 59 || +s > 59) return
    let offset = 0
    if (tz && /^[+-]/.test(tz)) {
      const oh = +tz.slice(1,3), om = +tz.slice(-2)
      if (oh > 14 || om > 59 || oh === 14 && om || tz[0] === '-' && oh === 0 && om === 0) return
      offset = (oh * 60 + om) * (tz[0] === '-' ? -1 : 1)
    }
    const ms = +((frac || '') + '000').slice(0,3)
    const lo = Date.UTC(yy,mm-1,dd,+(h||0),+(min||0)-offset,+(s||0),ms)
    const quantum = frac ? 10 ** (3 - Math.min(3,frac.length)) : s ? 1000 : h ? 60000 : 86400000
    return [lo, lo + quantum]
  }
  function id(s, file, row) {
    need(s && !/[\p{Cc}\p{Cf}]/u.test(s) &&
      !/^[+-]?(?:\d+\.?\d*|\.\d+)[eE][+-]?\d+$/.test(s), 'bad_key', file, row)
    return s
  }
  const unique = (m,k,v,file,row) => {
    if (!k || !v) return
    need(!m.has(k) || m.get(k) === v, 'collision',file,row)
    m.set(k,v)
  }
  function store(text, key) {
    const col = key === 'id' ? 'Id' : 'Name'
    const rows = table(text, 'shopify', shopFields, [col, 'Cancelled at'])
    const orders = new Map(), names = new Map(), ids = new Map()
    let sparse = 0
    for (const r of rows) {
      const at = r['Cancelled at']
      const name = r.Name || '', native = r.Id || ''
      unique(names,name,native,'shopify',r.row)
      unique(ids,native,name,'shopify',r.row)
      if (!r[col] && !at) { sparse++; continue }
      let ref = id(r[col],'shopify',r.row)
      if (key === 'digits') {
        need(/^#\d+$/.test(ref),'prefix','shopify',r.row)
        ref = ref.slice(1)
      }
      if (!orders.has(ref)) orders.set(ref,{ref,row:r.row,at:'',display:r[col]})
      const o = orders.get(ref)
      if (at) {
        need(!o.at || o.at === at,'collision','shopify',r.row)
        o.at = at
        o.row = r.row
      }
    }
    // A fully matched numeric key may also be another order's name.
    // Mark the chosen record at a collision. Multiple aliases of the same order are fine.
    for (const [name,native] of names) {
      const chosen = key==='id' ? native : key==='name' ? name : name.slice(1)
      for (const alt of [name,native,...(/^#\d+$/.test(name)?[name.slice(1)]:[])]) {
        if (alt !== chosen && orders.has(alt)) orders.get(alt).keyConflict = true
      }
    }
    if (key === 'name') {
      for (const name of orders.keys()) {
        const alt=name.slice(1)
        if (/^#\d+$/.test(name) && orders.has(alt)) orders.get(alt).keyConflict=true
      }
    }
    return {orders,sparse,rows:rows.length}
  }
  function warehouse(text) {
    const rows = table(text,'shipbob',warehouseFields,warehouseFields.slice(0,4))
    const routes = new Set(), groups = new Map(), byID = new Map(), scopes = new Set(), sellers = new Map()
    let ignored = 0
    for (const r of rows) {
      const k = r['Store Order ID']
      for (const ch of [r['Sales Channel'],r.Source]) {
        if (ch) need(clean(ch) === 'shopify','source','shipbob',r.row)
      }
      if ('Ingestion Channel' in r) routes.add(clean(r['Ingestion Channel']))
      need(routes.size <= 1,'channel','shipbob',r.row)
      if ('Ingestion Channel Store' in r) scopes.add(r['Ingestion Channel Store'])
      need(scopes.size <= 1, 'mixed_store','shipbob',r.row)
      const rawSid = r['Shipment ID']
      if (rawSid) {
        if (byID.has(rawSid)) need(byID.get(rawSid) === k,'collision','shipbob',r.row)
        byID.set(rawSid,k)
      }
      const master = r['ShipBob Master Order ID']
      if (master) {
        id(master,'shipbob',r.row)
        if (sellers.has(master)) need(sellers.get(master) === k,'collision','shipbob',r.row)
        sellers.set(master,k)
      }
      if (!k) { ignored++; continue }
      id(k,'shipbob',r.row)
      const sid = id(r['Shipment ID'],'shipbob',r.row)
      if (!groups.has(k)) groups.set(k,{parcels:new Map(),masters:new Set()})
      const g = groups.get(k)
      if (master) g.masters.add(master)
      if (!g.parcels.has(sid)) {
        g.parcels.set(sid,{row:r.row,sid,at:'',status:'',conflict:false})
      }
      const p = g.parcels.get(sid)
      const status = clean(r['Order Status'])
      const at = r['Ship Date']
      if ((status && p.status && status !== p.status) || (at && p.at && p.at !== at)) p.conflict = true
      if (status && at) p.completeRow = true
      if (at && !p.at) { p.at = at; p.row = r.row }
      p.status ||= status
    }
    return {groups,ignored,rows:rows.length}
  }
  function classify(p,cancel,mdy) {
    if (p.conflict) return 'conflict'
    const stopped = /^(canceled|cancelled)$/.test(p.status)
    if (!p.at) return stopped ? 'cancelled' : 'no_clock'
    if (!p.completeRow || !['shipped','completed','fulfilled','delivered'].includes(p.status)) return 'conflict'
    const ship = instant(p.at,true,mdy)
    if (!ship || !cancel) return 'bad_clock'
    if (ship[0] >= cancel[1]) return 'later'
    if (ship[1] <= cancel[0]) return 'before'
    return 'overlap'
  }
  function analyze(shopText, warehouseText, options) {
    const {key,mdy=false,oneStore} = options || {}
    need(oneStore === true,'single')
    need(['name','id','digits'].includes(key),'key')
    need(typeof mdy === 'boolean','mdy')
    const shop = store(shopText,key)
    const wh = warehouse(warehouseText)
    const cases = []
    let matchedAll = 0
    for (const o of shop.orders.values()) {
      const g = wh.groups.get(o.ref)
      if (g) matchedAll++
      if (!o.at) continue
      const cancel = instant(o.at)
      const parcels = Array.from(g?.parcels.values() || [],p=>({
        ...p,kind:classify(p,cancel,mdy)
      }))
      const multiple = (g?.masters.size || 0)>1
      const bad = k=>!['later','cancelled','before'].includes(k)
      const pending = parcels.some(p=>bad(p.kind)) || !cancel || multiple || !!o.keyConflict
      let bucket = 'unmatched'
      if (g) {
        if (multiple || o.keyConflict) bucket = 'uncertain'
        else if (parcels.some(p=>p.kind==='later')) bucket = 'later'
        else if (pending) bucket = 'uncertain'
        else if (parcels.some(p=>p.kind==='before')) bucket = 'before'
        else bucket = 'cancelled'
      }
      cases.push({...o,parcels,bucket,multiple,pending})
    }
    const totals = {
      shop_records:shop.rows,shop_orders:shop.orders.size,shop_blank_key_rows:shop.sparse,
      warehouse_records:wh.rows,warehouse_keys:wh.groups.size,warehouse_blank_key_rows:wh.ignored,
      matched_all:matchedAll,cancel_records:cases.length,
      matched_cancelled:cases.filter(c=>c.parcels.length).length,
      ambiguous_key:cases.filter(c=>c.keyConflict && c.parcels.length).length,
      split:cases.filter(c=>c.parcels.length>1).length,
      first_shipment_later:cases.filter(c=>c.bucket==='later' && c.parcels[0].kind==='later').length,
      later_with_gaps:cases.filter(c=>c.bucket==='later' && c.pending).length
    }
    const classified = Object.fromEntries(buckets.map(k=>[k,0]))
    for (const c of cases) classified[c.bucket]++
    const usable = totals.cancel_records===0 ? 'no_cancellations' :
      totals.matched_cancelled===0 ? 'no_matches' : 'observations'
    return {cases,totals,classified,key,mdy,usable}
  }
  // Keep an allow-list here. Never serialize a merchant row, file name, free text or identifier.
  function summary(data, reviews = new Map(), sample = false) {
    const paired = {}
    for (const bucket of buckets) paired[bucket] = Object.fromEntries(labels.map(k=>[k,0]))
    for (const entry of data.cases) {
      const label = reviews.get(entry.row) ?? 'unreviewed'
      need(labels.includes(label),'label')
      paired[entry.bucket][label]++
    }
    return {
      schema:'roamloop.cancel-scan.v1',input:sample?'synthetic':'local_unverified',
      status:data.usable,match_by:data.key,warehouse_slash_mdy:data.mdy,
      counts:{...data.totals},groups:{...data.classified},review_by_group:paired
    }
  }
  globalThis.CancelScan = Object.freeze({maxBytes,maxRows,buckets,labels,decode,instant,analyze,summary})
})()
