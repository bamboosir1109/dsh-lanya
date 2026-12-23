import { test } from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import os from 'node:os'
import { fileURLToPath } from 'node:url'
import { OneBotDecisionAdapter, compactQqGuides, retirePrivateScreens } from '../plugin/lib/onebot-policy-adapter.js'

const scope = 'private:42'
const owner = { workspace_key: 'example', agent_key: '' }
function fixture() {
  const events = [], nodes = []
  const session = { surface: { nodes }, eventAt: seq => events[seq],
    append(type, data, extra) {
      const seq = events.length
      if (extra.surfaceOp === 'append') nodes.push(seq)
      else {
        const start = nodes.indexOf(extra.surfaceOp.startSeq)
        const end = nodes.indexOf(extra.surfaceOp.endSeq)
        assert.ok(start >= 0 && end >= start)
        assert.deepEqual(nodes.splice(start, end - start + 1, seq), extra.sourceEventSeqs)
      }
      events.push({ type, seq, data, ...extra })
      return seq
    } }
  const add = (kind, text, type = 'user/message') => session.append(type,
    { role: 'user', source: { kind }, content: [{ type: 'text', text }] }, { surfaceOp: 'append' })
  const guide = (prefix = '') => add('plugin:dsh-lanya-turn-context', prefix + 'QQ delivery protocol:' + 'g'.repeat(70_000))
  const opportunity = (changes = {}) => add('plugin:dsh-lanya-observation', '<system_observation>\n' + JSON.stringify({
    ...owner, scope, origin: 'observation', version: 1, kind: 'activity.opportunity', producer: 'mind', created_at: 100,
    event_id: 'example', control_allowed: false, payload: {}, ...changes }) + '\n</system_observation>')
  return { session, events, nodes, add, guide, opportunity }
}

test('private screen images leave the next model context without erasing receipts or other images', () => {
  const {session,nodes,events,add} = fixture()
  const keep = [add('plugin:dsh-onebot', 'plugin:dsh-lanya-private-screen'),add('plugin:dsh-lanya-turn-context', 'guide')]
  const image = kind => session.append('user/message',{role:'user',source:{kind},
    content:[{type:'image',attachment:{attachmentId:'private-fixture'}}]}, {surfaceOp:'append'})
  const original = image('plugin:dsh-lanya-private-screen')
  keep.push(image('plugin:dsh-onebot'))
  keep.push(add('plugin:dsh-lanya-private-screen','receipt','tool/result'))
  const copy = structuredClone(events)
  assert.equal(retirePrivateScreens(session),1)
  assert.equal(retirePrivateScreens(session),0)
  assert.ok(!nodes.includes(original))
  for(const seq of keep) assert.ok(nodes.includes(seq))
  assert.deepEqual(events.slice(0,copy.length),copy)
  assert.equal(events.at(-1).data.content[0].type,'text')
})

test('a week of failed timer calls collapses without changing history, actors, tools or the current request', () => {
  const { session, events, nodes, guide, opportunity, add } = fixture()
  const keep = [
    add('compact-checkpoint', 'previous summary'),
    add('plugin:dsh-onebot', 'QQ delivery protocol: <system_observation>'),
    add('plugin:dsh-lanya-turn-context', 'QQ delivery protocol:', 'tool/result'),
    guide('<interrupted_private_context>'),
    guide('<earlier_group_text>'),
  ]
  for (const changes of [{ scope: 'group:42' }, { agent_key: 'other' }, { kind: 'reminder.due' }]) {
    keep.push(opportunity(changes))
    guide()
  }
  keep.push(add('plugin:dsh-lanya-observation', 'invalid'))
  guide()
  for (let i = 0; i < 239; i++) { opportunity(); guide() }
  keep.push(nodes.at(-1), nodes.at(-2))
  const before = events.length
  keep.push(guide(), add('plugin:dsh-onebot', 'current'))
  const raw = [...events]
  assert.equal(compactQqGuides(session, scope, owner, before), 242)
  assert.deepEqual(events.slice(0, raw.length), raw)
  for (const seq of keep) assert.ok(nodes.includes(seq))
  assert.ok(nodes.length < 25)
  assert.equal(compactQqGuides(session, scope, owner, before), 0)
  assert.ok(events.slice(raw.length).every(e => e.surfaceOp.op === 'replace' && e.data.source.kind === 'plugin:dsh-lanya-turn-context'))
})

test('short context and missing turn boundaries never modify the session', () => {
  const { session, events, guide } = fixture()
  guide(); guide()
  assert.equal(compactQqGuides(session, scope, owner, events.length), 0)
  guide()
  assert.equal(compactQqGuides(session, scope, owner, undefined), 0)
  assert.equal(events.length, 3)
})

function helpers(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'reply-pipe-'))
  const script = path.join(dir, 'memory_context.py')
  for (const name of ['memory_context.py', 'memory_metadata.py', 'memory_index.py', 'reply_worker.py'])
    fs.copyFileSync(new URL('../scripts/' + name, import.meta.url), path.join(dir, name))
  const adapter = Object.assign(Object.create(OneBotDecisionAdapter.prototype),
    { config: { pythonExecutable: process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3') } })
  t.after(async () => { await adapter.closeHelpers(); fs.rmSync(dir, { recursive: true, force: true }) })
  // limit=0 prevents a read of the operator's actual store.
  const read = (conversation_key, options) => adapter.readTrustedHelper(script,
    { cwd: dir, agent_preset: '', conversation_key, query: 'hello\nworld', limit: 0 }, options)
  return { dir, script, adapter, read }
}

test('concurrent replies are isolated, helpers retire on code change and oversized input is refused', async t => {
  const { adapter, read, script } = helpers(t)
  const keys = ['private:42', 'group:42', 'private:43']
  assert.deepEqual((await Promise.all(keys.map(k => read(k)))).map(v => v.conversation_key), keys)
  const pool = adapter.replyHelpers.get('memory_context.py')
  assert.equal(pool.size, 2)
  const original = [...pool]
  assert.equal((await read('group:77')).conversation_key, 'group:77')
  assert.ok(pool.has(original[0]))
  fs.appendFileSync(script, '\n# changed\n')
  assert.equal((await read(scope)).conversation_key, scope)
  assert.equal(pool.size, 1)
  assert.equal(pool.has(original[0]), false)
  await assert.rejects(read('x'.repeat(262144)), /Oversized/)
  await assert.rejects(adapter.readTrustedHelper(script, { db_path: 'invalid' }), /unavailable/)
  assert.equal(pool.size, 0)
  assert.equal((await read(scope)).conversation_key, scope)
})

test('warm three-way helper bursts never cross scopes or replay a failed frame', async t => {
  const { dir, script, adapter, read } = helpers(t)
  fs.writeFileSync(script, [
    'import json, sys, time, uuid',
    'from reply_worker import serve',
    'def run(raw):',
    '    key = json.loads(raw)["conversation_key"]',
    '    with open("seen-" + uuid.uuid4().hex, "x", encoding="ascii") as log: log.write(key)',
    '    if key.startswith("hold"): time.sleep(.2)',
    '    if key == "uncertain": raise ValueError("fixture")',
    '    return {"scope": key}',
    'if sys.argv[1] == "--reply-worker": serve(run, 262144)',
    'else: print(json.dumps(run(sys.stdin.buffer.read())))',
  ].join('\n'))
  const ask = key => read(key, { cwd:dir })
  await Promise.all(['warm-a','warm-b'].map(ask))
  const pool = adapter.replyHelpers.get('memory_context.py')
  assert.equal(pool.size, 2)
  assert.ok([...pool].every(worker => worker.warm))
  const keys = ['group:42','private:42','private:43','private:44','group:43','hold-a','hold-b']
  assert.deepEqual((await Promise.all(keys.map(ask))).map(row => row.scope), keys)
  const failed = await Promise.allSettled(['ordinary','other','uncertain'].map(ask))
  assert.deepEqual(failed.map(r => r.status), ['fulfilled','fulfilled','rejected'])
  const seen = fs.readdirSync(dir).filter(name => name.startsWith('seen-'))
    .map(name => fs.readFileSync(path.join(dir, name), 'utf8'))
  assert.deepEqual(seen.sort(), ['warm-a','warm-b',...keys,'ordinary','other','uncertain'].sort())
})

test('timeout and mismatched response never trigger a transparent second request', async t => {
  const { dir, script, read } = helpers(t)
  fs.writeFileSync(script, "import sys,time\nline=sys.stdin.buffer.readline()\nopen('calls','a').write('x')\nprint('wrong {}',flush=True)\ntime.sleep(5)\n")
  await assert.rejects(read(scope, { cwd: dir }), /unavailable/)
  assert.equal(fs.readFileSync(path.join(dir, 'calls'), 'utf8'), 'x')
  fs.writeFileSync(script, 'import time\ntime.sleep(5)\n')
  await assert.rejects(read(scope, { timeout: 150 }), /unavailable/)
})

test('cold live context overlaps budget imports without submitting or duplicating a transaction', async t => {
  const { dir, adapter } = helpers(t)
  const capability = path.join(dir, 'runtime_capabilities.py')
  const ledger = path.join(dir, 'budget_runtime.py')
  adapter.config.budgetRuntimeScript = ledger
  for (const name of ['project_conf.py', 'panel_autonomy.py', 'life_brief.py', 'life_state.py']) {
    fs.writeFileSync(path.join(dir, name), '')
  }
  const fake = [
    'import os,sys,json',
    'from pathlib import Path',
    'from reply_worker import serve',
    'def run(raw):',
    '    with open(Path(__file__).with_suffix(".calls"), "a") as f: f.write("x")',
    '    return {"pid":os.getpid()}',
    'serve(run,65536)',
  ].join('\n')
  for (const script of [capability, ledger]) fs.writeFileSync(script, fake)
  await Promise.all([1, 2].map(() => adapter.readTrustedHelper(capability, { context_mode: 'live_chat' })))
  const pool = adapter.replyHelpers.get('budget_runtime.py')
  assert.equal(pool.size, 1)
  const expectedPid = [...pool][0].child.pid
  const marker = path.join(dir, 'budget_runtime.calls')
  assert.equal(fs.existsSync(marker), false)
  const response = await adapter.readTrustedHelper(ledger, { operation: 'reserve' })
  assert.equal(response.pid, expectedPid)
  assert.equal(fs.readFileSync(marker, 'utf8'), 'x')
})

test('a running budget helper rechecks its owner even when the script did not change', async t => {
  const { dir, adapter } = helpers(t)
  const config = path.join(dir, 'project.json')
  const env = { LANYA_WORKDIR: dir, LANYA_PROJECT_CONFIG: config }
  for (const [key, value] of Object.entries(env)) {
    const prior = process.env[key]
    process.env[key] = value
    t.after(() => { if (prior === undefined) delete process.env[key]; else process.env[key] = prior })
  }
  const writeOwner = agentPreset => fs.writeFileSync(config,
    JSON.stringify({ dataDirName: 'fixture', decisions: { agentPreset } }))
  writeOwner('first')
  const script = fileURLToPath(new URL('../scripts/budget_runtime.py', import.meta.url))
  const reserve = agent_preset => adapter.readTrustedHelper(script, {
    cwd: dir, conversation_key: 'private:42', origin: 'live', agent_preset, operation: 'reserve',
    instance_id: 'a'.repeat(64), turn_key: agent_preset === 'first' ? 'b'.repeat(64) : 'c'.repeat(64),
    meter_available: true, budget_contract: { schema: 'unified-budget/v2', currency: 'CNY',
      basis: 'owner_confirmed_numeric_cny_estimate', source_estimate_currency: 'USD',
      source_estimate_basis: 'cost_meter_default_price_estimate', numeric_scale: 1 },
  }, { cwd: dir })
  assert.equal((await reserve('first')).allowed, true)
  const pool = adapter.replyHelpers.get('budget_runtime.py')
  assert.equal(pool.size, 1)
  writeOwner('second')
  await assert.rejects(reserve('first'), /unavailable/)
  assert.equal((await reserve('second')).allowed, true)
})
