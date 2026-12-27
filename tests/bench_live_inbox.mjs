/** Opt-in latency sample for the isolated native inbox harness.
 * Uses the real local helpers and a populated synthetic ledger. Both the model
 * and QQ are inert. Run alone, because the helpers need an isolated home.
 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { performance } from 'node:perf_hooks'
import { OneBotDecisionAdapter } from '../plugin/lib/onebot-policy-adapter.js'

function populate(root, repo) {
  const file = path.join(root, 'fast', 'ledger.json')
  const ledger = JSON.parse(fs.readFileSync(file))
  for (let n = 401; n <= 409; n++) {
    const seen = [], deliveries = []
    for (let i = 1; i <= 512; i++) {
      seen.push({ messageId:'synthetic-' + i, origin:'live', revision:i, at:i })
      deliveries.push({ key:(n + '-' + i).padEnd(50, 'x'), status:'sent', revision:i, at:i })
    }
    ledger.scopes['group:' + n] = { mode:'open', revision:512, current:null, seen, deliveries }
  }
  fs.writeFileSync(file, JSON.stringify(ledger))
  const scripts = path.join(root, 'napcat'), cfg = path.join(scripts, 'config', 'project.json')
  fs.mkdirSync(path.dirname(cfg), { recursive:true })
  fs.mkdirSync(path.join(root, 'FixtureRole'), { recursive:true })
  fs.writeFileSync(cfg, JSON.stringify({ dataDirName:'FixtureRole', decisions:{ agentPreset:'fixture' } }))
  fs.writeFileSync(path.join(root, 'FixtureRole', 'lanya-config.json'), JSON.stringify({ adminQQ:['101'] }))
  for (const name of fs.readdirSync(path.join(repo, 'scripts')).filter(n => n.endsWith('.py'))) {
    fs.copyFileSync(path.join(repo, 'scripts', name), path.join(scripts, name))
  }
  return { scripts, cfg }
}

function stats(rows) {
  const values = rows.slice(1).sort((a, b) => a - b)
  const half = Math.floor(values.length / 2)
  const median = (values[half] + values[Math.ceil(values.length / 2) - 1]) / 2
  return { cold:rows[0], n:values.length, mean:values.reduce((a,b) => a+b,0) / values.length,
    median, p95:values[Math.ceil(.95 * values.length) - 1] }
}

export async function measureLive(t, fixture, repo, count = 16) {
  for (const lane of ['friend', 'mention', 'owner']) {
    const group = lane === 'mention', peer = lane === 'owner' ? '101' : '202'
    const h = await fixture(t, { currentSDK:true, pinned:true, peer, ...(group && { contextualGroupScope:'group:303' }) })
    const adapter = h.bridge.lanyaPolicy, scope = group ? 'group:303' : 'private:' + peer
    if (group) {
      h.bridge.chats.delete(h.chat.chatId)
      h.chat.chatId = scope
      h.bridge.chats.set(scope, h.chat)
      h.bridge.bySession.set(h.agent.session.id, scope)
    }
    const { scripts, cfg } = populate(h.directory, repo)
    const environment = { LANYA_WORKDIR:h.directory, LANYA_PROJECT_CONFIG:cfg, HOME:h.directory, USERPROFILE:h.directory }
    const previous = { ...process.env }
    const helpers = Object.assign(Object.create(OneBotDecisionAdapter.prototype), { config: {
      pythonExecutable:process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3'),
      budgetRuntimeScript:path.join(scripts, 'budget_runtime.py'),
    } })
    const request = { cwd:h.directory, agent_preset:'fixture', conversation_key:scope }
    const read = (name, data, options) => helpers.readTrustedHelper(path.join(scripts, name + '.py'), data, options)
    const rows = [], ops = []
    adapter.memoryContext = () => read('memory_context', { ...request, query:'什么天气', recent_events:[], limit:8 })
    adapter.runtimeCapabilities = () => read('runtime_capabilities', { ...request, context_mode:'live_chat' }, { cwd:h.directory })
    adapter.budgetProvider = async data => { ops.push(data.operation); return read('budget_runtime', data) }
    // Replace only the fixture's virtual sleep. Real admission and group timing still apply.
    adapter.groupBufferPause = (ms, signal) => new Promise(resolve => { signal.throwIfAborted(); setTimeout(resolve, ms) })
    try {
      Object.assign(process.env, environment)
      let start, sample
      h.deps.onTransmit = async action => {
        if (/^send_/.test(action)) sample.transmit = performance.now() - start
      }
      h.agent.step = async decision => {
        const msg = decision.messages.find(m => m.source?.kind === 'plugin:dsh-lanya-turn-context')
        const text = msg.content[0].text
        assert.match(text, /trusted_runtime_capabilities/)
        assert.match(text, /scoped_memory_context/)
        sample.ready = performance.now() - start
        sample.chars = text.length
        sample.bytes = Buffer.byteLength(text)
        const result = await h.decide('reply', { expression:'text', text:'这边刚停雨，路面还是湿的' })
        sample.accepted = performance.now() - start
        assert.equal(result.sent, true)
        return { kind:'completed' }
      }
      for (let i = 0; i <= count; i++) {
        const text = '你那边雨停了吗 ' + (i + 1)
        sample = {}
        start = performance.now()
        await h.receive(text, group ? { message_type:'group', group_id:303, user_id:202, sender:{user_id:202, nickname:'fixture'},
          message:[{type:'at', data:{qq:'999'}}, {type:'text', data:{text}}] } : {sub_type:'friend', time:Math.floor(Date.now()/1000)})
        await h.agent.whenIdle()
        for (let j = 0; j < 1200 && adapter.state(h.chat).turns.size; j++) await new Promise(r => setTimeout(r, 3))
        assert.equal(adapter.state(h.chat).turns.size, 0)
        assert.ok(sample.transmit >= sample.ready && sample.accepted >= sample.transmit)
        assert.equal(h.calls.filter(call => /^send_/.test(call.action)).length, i + 1)
        rows.push(sample)
      }
      assert.equal(ops.filter(x => x === 'reserve').length, count + 1)
      const metrics = Object.fromEntries(Object.keys(rows[0]).map(name => [name, stats(rows.map(row => row[name]))]))
      t.diagnostic('synthetic-live ' + JSON.stringify({ lane, metrics }))
    } finally {
      await helpers.closeHelpers()
      for (const key of Object.keys(environment)) {
        if (key in previous) process.env[key] = previous[key]
        else delete process.env[key]
      }
    }
  }
}
