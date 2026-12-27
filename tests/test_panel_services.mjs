/** Service supervision with synthetic metadata, child events and clock only. */
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { EventEmitter } from 'node:events'
import { createServer } from 'node:http'
import { createPanelServiceSupervisor, panelServiceConfig, panelProcessPattern, readPanelRuntime, panelProbeCommand,
  inspectPanelService, requestPanelHealth, decoratePanelServices, componentAction } from '../plugin/lib/index.js'

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'lanya-service-'))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  fs.mkdirSync(path.join(root, 'napcat'))
  const runtime = { napcatDir: path.join(root, 'napcat'), dataDir: path.join(root, 'role'), project: {} }
  const settings = panelServiceConfig(runtime)
  fs.writeFileSync(settings.script, '# synthetic panel program\n')
  const sourceHash = createHash('sha256').update(fs.readFileSync(settings.script)).digest('hex')
  let clock = 100000, current = { processes: [], listeners: [] }, mode = 'ok', spawns = []
  const child = () => Object.assign(new EventEmitter(), { unref() {} })
  const fetchImpl = async url => ({ ok: mode !== '500', text: async () => {
    if (mode === 'timeout') throw new Error('timeout')
    if (mode === 'html') return '<html>not the panel</html>'
    const port = Number(new URL(url).port), owner = current.listeners.find(row => row.port === port)
    return JSON.stringify({ ok: true, service: 'lanya-panel', version: 1, pid: owner?.pid,
      port, role: port === settings.works ? 'works' : 'api', script_sha256: mode === 'old' ? '0'.repeat(64) : sourceHash })
  } })
  const options = { now: () => clock, readRuntime: async () => current, fetchImpl, acquire: () => () => {},
    spawnImpl: (...args) => { const c = child(); spawns.push({ args, child: c }); return c } }
  const supervisor = createPanelServiceSupervisor(runtime, options)
  t.after(() => supervisor.close())
  return { runtime, settings, sourceHash, options, supervisor, spawns, fetchImpl,
    set(rows) { current = rows }, mode(value) { mode = value }, advance(ms) { clock += ms } }
}
const one = (port, pid = 101) => ({ processes: [{ port, pid, ws: 10 * 1048576 }], listeners: [{ port, pid }] })

test('the isolated reader respects configured Python and can use a system launcher independent of PATH', t => {
  const { runtime } = fixture(t)
  const root = runtime.napcatDir
  assert.deepEqual(panelProbeCommand(undefined, root), ['python'])
  assert.deepEqual(panelProbeCommand(undefined, 'relative'), ['python'])
  const file = path.join(root, 'py.exe')
  fs.writeFileSync(file, '# synthetic file, never executed')
  assert.deepEqual(panelProbeCommand(undefined, root), [file, '-3'])
  assert.deepEqual(panelProbeCommand('configured-python', root), ['configured-python'])
  assert.deepEqual(panelProbeCommand('python', root), ['python'])
})

test('positive owner pairs use the bounded isolated reader and an independent health request', async t => {
  const f = fixture(t)
  const helper = path.join(f.runtime.napcatDir, 'panel_runtime.py')
  fs.writeFileSync(helper, '# local fixture')
  const rows = { version: 1, processes: [one(19388).processes[0], one(19389, 102).processes[0]],
    listeners: [one(19389, 102).listeners[0], one(19388).listeners[0]] }
  f.set(rows)
  let calls = 0
  const run = async (exe, args, opts) => {
    calls++
    assert.equal(exe, 'configured-python')
    assert.deepEqual(args, ['-I', '-S', '-B', helper, '19389', '19388'])
    assert.deepEqual(opts, { windowsHide: true, timeout: 1600, maxBuffer: 4096 })
    return { stdout: JSON.stringify(rows) }
  }
  const view = await readPanelRuntime(f.settings, { pythonExecutable: 'configured-python', run })
  assert.equal(calls, 1)
  assert.equal((await inspectPanelService(f.settings, 'works', view, { fetchImpl: f.fetchImpl, sourceHash: f.sourceHash })).healthy, true)
  f.mode('old')
  assert.equal((await inspectPanelService(f.settings, 'works', view, { fetchImpl: f.fetchImpl, sourceHash: f.sourceHash })).healthy, false)
  assert.equal(f.spawns.length, 0)
})

test('missing, conflicting and incomplete native observations cannot authorize a launch', async t => {
  const f = fixture(t)
  const helper = path.join(f.runtime.napcatDir, 'panel_runtime.py')
  const rows = { version: 1, processes: [one(19388).processes[0], one(19389, 102).processes[0]],
    listeners: [one(19389, 102).listeners[0], one(19388).listeners[0]] }
  const fallback = one(19388, 987)
  const check = async (data, python = true) => {
    const seen = []
    const run = async (exe, args, opts) => {
      seen.push(exe)
      assert.equal(opts.windowsHide, true)
      if (exe === 'powershell.exe') return { stdout: JSON.stringify(fallback) }
      if (!data) throw new Error('WMI unavailable')
      return { stdout: data }
    }
    assert.deepEqual(await readPanelRuntime(f.settings, { pythonExecutable: 'python', run }), fallback)
    assert.deepEqual(seen, python ? ['python', 'powershell.exe'] : ['powershell.exe'])
  }
  await check(null, false)
  fs.writeFileSync(helper, '# local fixture')
  await check(null)
  await check('bad JSON')
  for (const item of [one(19388), { ...rows, version: 2 }, { ...rows, listeners: [] },
    { ...rows, listeners: rows.listeners.map(row => ({ ...row, pid: 102 })) },
    { ...rows, listeners: rows.listeners.map(row => ({ ...row, pid: row.pid + 1 })) },
    { ...rows, processes: rows.processes.map(row => ({ ...row, ws: -1 })) },
    { ...rows, processes: rows.processes.concat(one(19389).processes) }]) {
    await check(JSON.stringify(item))
  }
})

test('healthy existing services keep genuine separate counts and never spawn', async t => {
  const f = fixture(t)
  f.set({ processes: [...one(19388).processes, ...one(19389, 102).processes], listeners: [...one(19388).listeners, ...one(19389, 102).listeners] })
  const works = await f.supervisor.status('works'), api = await f.supervisor.status('api')
  assert.equal(works.healthy, true); assert.equal(works.count, 1); assert.equal(works.mb, 10)
  assert.equal(api.count, 1)
  await f.supervisor.ensure('works'); await f.supervisor.ensure('api'); await f.supervisor.ensure('works')
  assert.equal(f.spawns.length, 0)
  const state = decoratePanelServices({ memory: { lanyaMb: 20 }, components: [{ tag: 'works', count: 2, mb: 20 }] }, { works, api })
  assert.equal(state.components.find(row => row.tag === 'works').count, 1)
  assert.equal(state.memory.lanyaMb, 20)
})

test('concurrent works controls share one launch and never start the API port', async t => {
  const f = fixture(t); f.set(one(19389))
  const result = await Promise.all(Array.from({ length: 8 }, () => f.supervisor.ensure('works')))
  assert.equal(f.spawns.length, 1)
  assert.deepEqual(f.spawns[0].args.slice(0, 2), ['python', [f.settings.script, '--port', '19388']])
  assert.equal(f.spawns[0].args[2].windowsHide, true)
  assert.ok(result.every(row => row.status === 'starting' && row.healthy === false))
  assert.equal((await f.supervisor.ensure('works')).status, 'starting')
  assert.equal(f.spawns.length, 1)
})

test('single owner and lock-time recheck prevent independent supervisors from double launch', async t => {
  const f = fixture(t); let owner = false
  const acquire = () => { if (owner) return null; owner = true; return () => { owner = false } }
  const first = createPanelServiceSupervisor(f.runtime, { ...f.options, acquire })
  const second = createPanelServiceSupervisor(f.runtime, { ...f.options, acquire })
  t.after(() => { first.close(); second.close() })
  assert.equal((await first.ensure('works')).status, 'starting')
  assert.equal((await second.ensure('works')).status, 'owned_elsewhere')
  assert.equal(f.spawns.length, 1)
  first.close(); second.close()
  const third = createPanelServiceSupervisor(f.runtime, { ...f.options, acquire: () => {
    f.set(one(19388)); return () => {}
  } })
  t.after(() => third.close())
  assert.equal((await third.ensure('works')).healthy, true)
  assert.equal(f.spawns.length, 1)
})

test('disposing during the final probe releases ownership and cannot spawn afterward', async t => {
  const f = fixture(t)
  let reads = 0, unblock, reached, released = 0
  const waiting = new Promise(resolve => { reached = resolve })
  const s = createPanelServiceSupervisor(f.runtime, { ...f.options,
    acquire: () => () => { released++ }, readRuntime: async () => {
      if (++reads === 2) { reached(); return new Promise(resolve => { unblock = resolve }) }
      return { processes: [], listeners: [] }
    } })
  t.after(() => s.close())
  const pending = s.ensure('works'); await waiting; s.close()
  unblock({ processes: [], listeners: [] })
  assert.equal((await pending).status, 'closed')
  assert.equal(released, 1); assert.equal(f.spawns.length, 0)
  await s.ensure('works'); assert.equal(reads, 2)
})

test('unknown listener, bad HTTP, old module and duplicate processes never become green or spawn', async t => {
  const f = fixture(t)
  f.set({ processes: [], listeners: [{ port: 19388, pid: 999 }] })
  assert.equal((await f.supervisor.ensure('works')).status, 'blocked')
  f.set(one(19388))
  for (const mode of ['500', 'html', 'timeout', 'old']) {
    f.mode(mode); const value = await f.supervisor.status('works')
    assert.equal(value.healthy, false); assert.equal(value.count, 1)
    assert.equal((await f.supervisor.ensure('works')).ok, false)
  }
  f.mode('ok'); f.set({ processes: [...one(19388).processes, { port: 19388, pid: 102, ws: 1 }], listeners: one(19388).listeners })
  assert.equal((await f.supervisor.status('works')).healthy, false)
  assert.equal(f.spawns.length, 0)
})

test('natural exit and startup failure obey backoff before one later recovery', async t => {
  const f = fixture(t)
  await f.supervisor.ensure('works')
  f.spawns[0].child.emit('exit', 1)
  assert.equal((await f.supervisor.ensure('works')).status, 'backoff')
  f.advance(29999); await f.supervisor.ensure('works'); assert.equal(f.spawns.length, 1)
  f.advance(1); await f.supervisor.ensure('works'); assert.equal(f.spawns.length, 2)
  f.spawns[1].child.emit('error', new Error('synthetic start failure'))
  assert.equal((await f.supervisor.ensure('works')).status, 'backoff')
  f.advance(30000); await f.supervisor.ensure('works'); assert.equal(f.spawns.length, 3)
  f.set(one(19388, 303)); assert.equal((await f.supervisor.status('works')).healthy, true)
})

test('synchronous spawn errors and unavailable process metadata fail closed without loops', async t => {
  const f = fixture(t); let calls = 0
  const s = createPanelServiceSupervisor(f.runtime, { ...f.options, spawnImpl: () => { calls++; throw new Error('failed') } })
  t.after(() => s.close())
  await s.ensure('works'); await s.ensure('works'); assert.equal(calls, 1)
  const unavailable = createPanelServiceSupervisor(f.runtime, { ...f.options, readRuntime: async () => { throw new Error('denied') } })
  t.after(() => unavailable.close())
  assert.equal((await unavailable.ensure('works')).status, 'unknown')
  assert.equal(f.spawns.length, 0)
  const denied = createPanelServiceSupervisor(f.runtime, { ...f.options, acquire: () => { throw new Error('synthetic ACL refusal') } })
  t.after(() => denied.close())
  assert.equal((await denied.ensure('works')).status, 'unknown')
  assert.equal(f.spawns.length, 0)
})

test('fixed Windows argv distinguishes static/API instances and excludes other workspaces', () => {
  const settings = { script: 'E:\\fixture space\\napcat\\lanya-panel-server.py' }
  const re = new RegExp(panelProcessPattern(settings), 'i')
  assert.equal(re.exec('"C:\\Python314\\python.exe" "' + settings.script + '" --port 19388').groups.port, '19388')
  const deployed = re.exec('"C:\\Python314\\python.exe" -B "' + settings.script + '" --port 19388')
  assert.equal(deployed.groups.port, '19388'); assert.equal(deployed.groups.pythonflag, '-B')
  assert.equal(re.test('python -c "' + settings.script + '" --port 19388'), false)
  assert.equal(re.test('python -m "' + settings.script + '" --port 19388'), false)
  assert.equal(re.exec('python "' + settings.script + '" --port 19389').groups.port, '19389')
  assert.equal(re.exec('python "' + settings.script + '"').groups.port, undefined)
  assert.equal(re.test('python "E:\\other\\napcat\\lanya-panel-server.py" --port 19388'), false)
  assert.equal(re.test('python "' + settings.script + '" --port 19388 --extra'), false)
  assert.throws(() => panelServiceConfig({ ...settings, project: { panelPort: 19388, panelStaticPort: 19388 } }), /Invalid/)
})

test('Works button delegates to the shared supervisor and refuses stop in both modes', async () => {
  let calls = 0
  for (const mode of ['unified', 'legacy']) {
    const runtime = { project: { decisions: { mode } } }
    const deps = { ensureWorks: async () => { calls++; return { ok: true, service_check: true, healthy: false } },
      launch() { throw new Error('old script forbidden') }, stop() { throw new Error('stop forbidden') } }
    assert.equal((await componentAction(runtime, { target: 'works', op: 'restart' }, deps)).service_check, true)
    await assert.rejects(componentAction(runtime, { target: 'works', op: 'stop' }, deps), /不停止/)
  }
  assert.equal(calls, 2)
})

async function localHealthServer(t, handler) {
  const server = createServer(handler)
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  t.after(() => new Promise(resolve => { server.closeAllConnections(); server.close(resolve) }))
  return { port: server.address().port, url: 'http://127.0.0.1:' + server.address().port + '/api/service-health' }
}

test('real local health probes work without host fetch and still verify exact process and source', async t => {
  let health
  const server = await localHealthServer(t, (request, response) => {
    assert.equal(request.url, '/api/service-health')
    response.writeHead(200, { 'content-type': 'application/json' }); response.end(JSON.stringify(health))
  })
  const previous = globalThis.fetch
  globalThis.fetch = undefined
  t.after(() => { globalThis.fetch = previous })
  health = { ok: true, service: 'lanya-panel', version: 1, pid: 101, port: server.port,
    role: 'works', script_sha256: 'a'.repeat(64) }
  const inspect = () => inspectPanelService({ works: server.port }, 'works', one(server.port), { sourceHash: 'a'.repeat(64) })
  assert.equal((await inspect()).healthy, true)
  health.pid = 102; assert.equal((await inspect()).healthy, false)
  health.pid = 101; health.script_sha256 = 'b'.repeat(64); assert.equal((await inspect()).healthy, false)
})

test('real health transport does not follow redirects or accept oversized responses', async t => {
  let mode = 'redirect', requests = 0
  const server = await localHealthServer(t, (request, response) => {
    requests++
    if (mode === 'redirect') { response.writeHead(302, { location: '/elsewhere' }); response.end(); return }
    response.writeHead(200); response.end('x'.repeat(4097))
  })
  assert.equal((await requestPanelHealth(server.url)).ok, false); assert.equal(requests, 1)
  mode = 'large'; await assert.rejects(requestPanelHealth(server.url), /too large|interrupted/)
})

test('health deadline covers an unfinished response body', async t => {
  const server = await localHealthServer(t, (request, response) => {
    response.writeHead(200); response.write('{')
  })
  await assert.rejects(requestPanelHealth(server.url, { timeoutMs: 40 }), /timed out|interrupted/)
})

test('health transport rejects nonlocal and nonhealth targets before networking', () => {
  for (const url of ['http://example.invalid:1234/api/service-health', 'https://127.0.0.1:1234/api/service-health',
    'http://user:pass@127.0.0.1:1234/api/service-health', 'http://127.0.0.1:1234/other',
    'http://127.0.0.1:1234/api/service-health?next=1']) {
    assert.throws(() => requestPanelHealth(url), /Invalid local/)
  }
})
