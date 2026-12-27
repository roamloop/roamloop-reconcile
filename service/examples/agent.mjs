// From service/, run node examples/agent.mjs /path/to/python-with-mcp
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { createHmac } from 'node:crypto'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'

const python = process.argv[2] || 'python3'
const dir = mkdtempSync(join(tmpdir(), 'order-readback-'))
const db = join(dir, 'inbox.sqlite')
const env = { PATH: process.env.PATH, HOME: dir }
const args = ['--bindings', 'examples/bindings.json', '--db', db]
const read = name => readFileSync(join('examples', name))
const hook = read('hook.json')
const hmac = createHmac('sha256', 'not-a-production-key-for-http-tests').update(hook).digest('base64')
const seen = []
let busy = false
const upstream = createServer(async (req, res) => {
  for await (const chunk of req) { /* drain the request */ }
  const warehouse = req.method === 'GET' && req.url === '/2026-07/order/9001'
  const store = req.method === 'POST' && req.url === '/admin/api/2026-07/graphql.json'
  assert.ok(warehouse || store)
  seen.push(req.url)
  const retry = warehouse && busy
  res.writeHead(retry ? 429 : 200, {'content-type':'application/json','retry-after':'1'})
  res.end(retry ? '{}' : read(warehouse ? 'warehouse.json' : 'store.json'))
})
let receiver
const client = new Client({name:'roamloop-example', version:'1.0.0'})
try {
  upstream.listen(0,'127.0.0.1')
  await once(upstream,'listening')
  receiver = spawn(python, ['-EB','-m','roamloop_http','serve',...args,
      '--mock-port',String(upstream.address().port),'--port','0'], {env,stdio:['ignore','pipe','inherit']})
  const lines = createInterface({input:receiver.stdout})
  const start = await lines[Symbol.asyncIterator]().next()
  assert.equal(start.done,false)
  const base = 'http://127.0.0.1:' + JSON.parse(start.value).port
  const api = async (path,options) => {
    const r = await fetch(base + path, {...options, signal:AbortSignal.timeout(5000)})
    assert.equal(r.status,200)
    return r.json()
  }
  const enqueue = id => api('/hooks/shopify', {method:'POST',body:hook,headers:{
    'Content-Type':'application/json','X-Shopify-Hmac-Sha256':hmac,
    'X-Shopify-Shop-Domain':'fixture-green.myshopify.com',
    'X-Shopify-Topic':'orders/cancelled','X-Shopify-Webhook-Id':id}})
  await client.connect(new StdioClientTransport({command:python,env,
    args:['-EB','-m','roamloop_http','mcp',...args,'--fixture']}))
  const tools = (await client.listTools()).tools
  assert.deepEqual(tools.map(t=>t.name).sort(),['check_cancel_clear','list_reviews','order_status'])
  const call = async (name, params = {}) => {
    const r = await client.callTool({name,arguments:params})
    assert.equal(Boolean(r.isError),false)
    assert.deepEqual(JSON.parse(r.content[0].text),r.structuredContent)
    return r.structuredContent
  }
  const step = () => api('/_test/run',{method:'POST'})
  async function check(phase, clear) {
    const count = seen.length
    const http = await api('/_test/orders/501')
    const status = await call('order_status',{order_id:'501'})
    const decision = await call('check_cancel_clear',{order_id:501})
    const reviews = await call('list_reviews')
    assert.equal(status.phase,phase)
    assert.equal(status.phase,http.phase)
    assert.equal(decision.generation,http.generation)
    assert.equal(decision.cancel_clear,Boolean(http.result?.cancel_clear))
    assert.equal(status.cancel_clear,clear)
    assert.equal(decision.cancel_clear,clear)
    assert.equal(reviews.reviews.length,clear?0:1)
    assert.equal(count,seen.length)
    console.log(phase, 'generation', status.generation, 'cancel_clear', clear)
  }
  await enqueue('first')
  await check('waiting',false)
  assert.equal(seen.length,0)
  await step()
  await check('done',true)
  await enqueue('second')
  await check('waiting',false)
  busy = true
  await step()
  await check('retry',false)
  busy = false
  await enqueue('third')
  await step()
  await check('done',true)
  const stale = await call('check_cancel_clear',{order_id:501,expected_generation:1})
  assert.equal(stale.cancel_clear,false)
  assert.deepEqual(stale.reasons,['generation_changed'])
} finally {
  await client.close()
  if (receiver && receiver.exitCode === null && !receiver.signalCode) {
    const done = once(receiver, 'exit')
    receiver.kill()
    await done
  }
  upstream.closeAllConnections()
  upstream.close()
  rmSync(dir,{recursive:true,force:true})
}
