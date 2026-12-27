// Run from the source root with a Python interpreter that has mcp installed.
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'

const python = process.argv[2] || 'python3'
const folder = mkdtempSync(join(tmpdir(), 'reconcile-'))
const db = join(folder, 'sandbox.sqlite')
const base = ['--db', db, '--name', 'sample']
const env = { PATH: process.env.PATH, HOME: folder, PYTHONDONTWRITEBYTECODE: '1' }
const cli = (verb, value) => JSON.parse(execFileSync(python, [
  '-B', '-m', 'roamloop_reconcile', verb, ...base, '--client-id', 'cli'
], { env, timeout: 15000, input: value ? JSON.stringify(value) : '' }))

async function withClient(id, options, work) {
  const client = new Client({name: id, version: '1.0.0'})
  const transport = new StdioClientTransport({
    command: python, env,
    args: ['-B', '-m', 'roamloop_reconcile.mcp_server', ...base, '--client-id', id, ...options]
  })
  try {
    await client.connect(transport)
    const tools = (await client.listTools()).tools.map(t => t.name)
    const call = async (name, args = {}) => {
      const r = await client.callTool({name, arguments: args})
      assert.equal(Boolean(r.isError), false)
      assert.deepEqual(JSON.parse(r.content[0].text), r.structuredContent)
      return r.structuredContent
    }
    await work(tools, call)
  } finally {
    await client.close()
  }
}

try {
  cli('reset')
  cli('step', {type:'intent', op:'ship', version:1, id:'dispatch'})
  const queued = cli('step', {type:'prepare'})
  assert.equal(queued.pending.write, 'wms.ship')

  await withClient('support', [], async (tools, call) => {
    assert.deepEqual(tools.sort(), ['reset','state','step'])
    assert.deepEqual(await call('state'), queued)
    const action = {type:'intent', op:'cancel', version:2, id:'stop', refund_to:2500,
      expected_revision:queued.revision, episode_id:queued.episode_id, request_id:'stable-2'}
    assert.equal((await call('step', {action})).pending, null)
    assert.equal((await call('step', {action})).revision, queued.revision + 1)
  })

  await withClient('next-shift', [], async (_, call) => {
    let state = await call('state')
    assert.equal(state.last_client, 'support')
    for (let i = 0; i < 9 && !state.done; ++i) {
      state = await call('step', {action:{type:'tick', expected_revision:state.revision,
        episode_id:state.episode_id, request_id:'work-' + i}})
    }
    assert.equal(state.status, 'verified')
  })

  await withClient('buyer', ['--orders-only'], async (tools, call) => {
    assert.deepEqual(tools, ['get_order'])
    const order = await call('get_order', {id:'gid://shopify/Order/701',
      meta:{'ucp-agent':{profile:'https://agent.invalid/ucp/profile'}}})
    assert.deepEqual(order.adjustments.map(item => item.type), ['cancellation','refund_transaction'])
  })
  const audit = cli('audit')
  assert.equal(audit.truth.wms.phase, 'cancelled')
  assert.deepEqual(audit.truth.payment.entries.map(e => e.amount), [2500])
  assert.deepEqual(audit.truth.notification.sent.map(n => n.version), [2])
  assert.equal(audit.effects.some(e => e.effect === 'wms.shipped'), false)
  console.log('CLI → MCP → restarted MCP → read-only get_order. One refund, one notice, no dispatch.')
} finally {
  rmSync(folder, {recursive: true, force: true})
}
