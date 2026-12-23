// Offline measurement only: synthetic facts and ledger in an isolated directory.
// Run in a separate Node process. Nothing crosses the QQ or model boundary.
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { randomBytes } from 'node:crypto'
import { DatabaseSync } from 'node:sqlite'
import { OneBotDecisionAdapter } from '../plugin/lib/onebot-policy-adapter.js'

const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'lanya-bench-'))
const scripts = path.join(cwd, 'napcat')
const configFile = path.join(cwd, 'config', 'project.json')
const memory = path.join(cwd, '.dsh', 'dsh-memento')
const config = { pythonExecutable: process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
  memoryContextScript: path.join(scripts, 'memory_context.py'),
  runtimeCapabilitiesScript: path.join(scripts, 'runtime_capabilities.py'),
  budgetRuntimeScript: path.join(scripts, 'budget_runtime.py') }
const adapter = Object.assign(Object.create(OneBotDecisionAdapter.prototype), { config })
const contract = { schema: 'unified-budget/v2', currency: 'CNY', basis: 'owner_confirmed_numeric_cny_estimate',
  source_estimate_currency: 'USD', source_estimate_basis: 'cost_meter_default_price_estimate', numeric_scale: 1 }
const hex = () => randomBytes(32).toString('hex')
const instance = hex()
const rows = []
async function round(kind, id = 42) {
  const start = performance.now()
  const request = { cwd, agent_preset: '', conversation_key: kind + ':' + id }
  const ledger = { ...request, instance_id: instance, origin: 'live', turn_key: hex(), budget_contract: contract }
  const budget = (operation, extra) => adapter.readTrustedHelper(config.budgetRuntimeScript,
    { ...ledger, operation, ...extra }, { timeout: 7000 })
  let lookup
  const [context, guide] = await Promise.all([
    adapter.readTrustedHelper(config.memoryContextScript, { ...request, query: '上次约定的蓝色雨伞', recent_events: [], limit: 8 })
      .then(value => { lookup = performance.now() - start; return value }),
    adapter.readTrustedHelper(config.runtimeCapabilitiesScript, { ...request, context_mode: 'live_chat' }, { cwd }),
  ])
  const prepare = performance.now() - start
  assert.equal(context.memories[0].id, 'match')
  assert.equal(context.retrieval.total_visible, 91)
  assert.equal(guide.conversation_key, request.conversation_key)
  assert.equal(context.conversation_key, request.conversation_key)
  assert.equal((await budget('reserve', { meter_available: true })).allowed, true)
  assert.equal((await budget('check')).allowed, true)
  const local = performance.now() - start
  assert.equal((await budget('settle', { receipt: { api_cost_cny: 0, start_seq: 1, end_seq: 2, calls: 1,
    priced: true, budget_contract: contract } })).settled, true)
  return { kind, lookup, prepare, local, total: performance.now() - start }
}

try {
  Object.assign(process.env, { LANYA_WORKDIR: cwd, LANYA_PROJECT_CONFIG: configFile, HOME: cwd, USERPROFILE: cwd })
  for (const dir of [scripts, path.dirname(configFile), memory]) fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(configFile, JSON.stringify({ dataDirName: 'fixture' }))
  for (const file of fs.readdirSync(new URL('../scripts/', import.meta.url)).filter(f => f.endsWith('.py'))) {
    fs.copyFileSync(new URL('../scripts/' + file, import.meta.url), path.join(scripts, file))
  }
  const db = new DatabaseSync(path.join(memory, 'memory.db'))
  db.exec('CREATE TABLE entries(id TEXT PRIMARY KEY,track TEXT,scope TEXT,workspace_key TEXT,agent_key TEXT,text TEXT,tags TEXT,created_at INTEGER,updated_at INTEGER,version INTEGER);BEGIN')
  const insert = db.prepare("INSERT INTO entries VALUES(?,'agent','workspace',?,'',?,'[]',1,1,1)")
  for (let i = 0; i <= 90; i++) insert.run(i ? 'other' + i : 'match',
    process.platform === 'win32' ? cwd.toLowerCase() : cwd, i ? '一段无关的旅行记录。'.repeat(8) + i : '约定明天拿蓝色雨伞')
  db.exec('COMMIT')
  db.close()
  const cold = await round('private')
  const width = Number(process.argv[2] || 1)
  if (![1, 3, 6].includes(width)) throw new Error('Set simultaneous conversations to 1, 3 or 6')
  if (width === 1) {
    for (let i = 0; i < 10; i++) for (const kind of ['private', 'group']) rows.push(await round(kind))
    console.log(JSON.stringify({ cold, rows }))
  } else {
    // Include both private lanes and group mentions. Each row measures time
    // until all independent conversations in that burst reached a phase.
    for (let i = -1; i < 12; i++) {
      const burst = await Promise.all(Array.from({ length: width }, (_, j) =>
        round(j % 3 === 2 ? 'group' : 'private', 42 + j)))
      if (i >= 0) rows.push(Object.fromEntries(['lookup', 'prepare', 'local', 'total'].map(phase =>
        [phase, Math.max(...burst.map(row => row[phase]))])))
    }
    console.log(JSON.stringify({ cold, width, rows }))
  }
} finally {
  await adapter.closeHelpers?.()
  fs.rmSync(cwd, { recursive: true, force: true })
}
