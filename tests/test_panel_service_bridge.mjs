import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { request } from 'node:http'
import { startPanelServiceBridge } from '../plugin/lib/panel-service-bridge.js'

async function fixture(t) {
  const calls = []
  const server = startPanelServiceBridge({
    status: async role => ({ role, healthy: true }),
    ensure: async role => {
      calls.push(role)
      return { ok: true, status: 'healthy', healthy: true, service_check: true, extra: 'internal' }
    }
  }, { port: 0 })
  t.after(() => server.close())
  await once(server, 'listening')
  const { address, port } = server.address()
  assert.equal(address, '127.0.0.1')
  const call = (path, data, headers = {}) => new Promise((resolve, reject) => {
    const body = data === undefined ? undefined : JSON.stringify(data)
    const req = request({ host: address, port, path: '/dsh-lanya/api/' + path,
      method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json', ...headers } },
    res => {
      let text = ''
      res.on('data', chunk => { text += chunk })
      res.on('end', () => resolve({ code: res.statusCode, data: JSON.parse(text), headers: res.headers }))
    })
    req.on('error', reject)
    req.end(body)
  })
  return { calls, call }
}

test('the panel can inspect both services and ask the existing owner to ensure works', async t => {
  const { call, calls } = await fixture(t)
  const reply = await call('services')
  assert.equal(reply.code, 200)
  assert.equal(reply.headers['access-control-allow-origin'], undefined)
  assert.deepEqual(reply.data.services, { works: { role: 'works', healthy: true }, api: { role: 'api', healthy: true } })
  const result = await call('action', { target: 'works', op: 'ensure' })
  assert.equal(result.code, 200)
  assert.deepEqual(result.data, { ok: true, service_check: true, status: 'healthy', healthy: true })
  assert.deepEqual(calls, ['works'])
})

test('the loopback listener cannot relay DSH routes, browser requests or arbitrary commands', async t => {
  const { call, calls } = await fixture(t)
  const action = { target: 'works', op: 'ensure' }
  for (const headers of [{ Host: 'example.invalid' }, { Origin: 'null' }, { 'Sec-Fetch-Site': 'same-origin' },
    { Referer: 'https://example.invalid/' }, { 'Content-Type': 'text/plain' }]) {
    assert.ok((await call('action', action, headers)).code >= 400)
  }
  for (const path of ['persona', 'state', 'services?extra', 'plugin', 'plugin-toggle', 'action']) {
    assert.equal((await call(path)).code, 404)
  }
  for (const body of [{ ...action, op: 'stop' }, { ...action, target: 'api' }, { ...action, extra: true },
    { ...action, large: 'x'.repeat(300) }, null]) {
    assert.ok((await call('action', body)).code >= 400)
  }
  assert.deepEqual(calls, [])
})
