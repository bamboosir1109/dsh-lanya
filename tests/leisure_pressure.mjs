/** Three independent SDK sessions on one patched QQ bridge. Synthetic transport and model. */
import assert from 'node:assert/strict'
import { performance } from 'node:perf_hooks'

const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
async function until(predicate, why) {
  const deadline = performance.now() + 10000
  while (!predicate()) {
    if (performance.now() > deadline) throw new Error('Fixture timeout: ' + why())
    await pause(4)
  }
}
const summary = values => {
  const sorted = values.slice().sort((a,b) => a-b)
  return { n: values.length, median: Math.round(sorted[Math.ceil(values.length / 2)-1]),
    p95: Math.round(sorted[Math.ceil(values.length * .95)-1]) }
}

export async function pressure(t, makeHost, { rounds = 1 } = {}) {
  const h = await makeHost(t, { currentSDK: true, contextualGroupScope: 'group:303' })
  const adapter = h.bridge.lanyaPolicy, scope = h.chat.chatId
  const peers = { owner:h }
  for (const [key, peer] of [['friend','private:202'], ['direct_at','group:303']]) {
    const agent = { ctx:h.agent.ctx, session:{ ...h.agent.session, id: 'fixture-' + key } }
    const chat = h.bridge.registry.createChatAgent(peer,{ agent, dispose() {} },{},'synthetic')
    h.bridge.chats.set(peer, chat)
    h.bridge.bySession.set(agent.session.id, peer)
    peers[key] = await makeHost(t, { currentSDK:true, host:{ ...h, chat, agent } })
  }
  let seq = 0, active, running, times, latest, sent, errors, release
  const exec = agent => ({ agent, callId: 'pressure-' + ++seq, signal: new AbortController().signal })
  const output = {}
  for (const [key, lane] of Object.entries(peers)) {
    const normal = lane.agent.step
    lane.agent.step = async decision => {
      try {
        const result = await normal(decision)
        const record = adapter.state(lane.chat).active
        if (record.binding.origin === 'observation') {
          assert.equal(key, 'owner')
          const verdict = await adapter.policy.decide({ scope, expectedRevision:record.binding.revision,
            messageId:record.binding.messageId, verdict:'tool_action' })
          assert.equal(verdict.accepted, true)
          record.ticket = verdict.ticket
          record.decision = { verdict:'tool_action' }
          record.decisionId = verdict.decisionId
          const interrupted = await h.tools.get('life_activity').execute({ device: active, action:'observe' }, exec(lane.agent))
          assert.equal(interrupted.code, 'interrupted')
          return lane.agent.inbox.hasPending ? null : result
        }
        await release.promise
        if (record.binding.messageId !== latest[key]) return null
        assert.ok(JSON.stringify(decision.messages).includes('last-' + key), 'last input is visible to the model')
        const answer = await h.tools.get('qq_decide').execute({ verdict:'reply', text:'answer ' + key }, exec(lane.agent))
        assert.equal(answer.sent, true, answer.reason)
        sent[key] = performance.now() - times[key]
        return result
      } catch (err) {
        errors.push(err)
        throw err
      }
    }
  }
  const helper = adapter.readTrustedHelper
  adapter.readTrustedHelper = async (script, request, options) => {
    if (!script.endsWith('life_executor.py')) return helper.call(adapter, script, request, options)
    if (request.job.action === 'interrupt') return {}
    assert.equal(request.job.device, active)
    running = true
    await new Promise((_, reject) => options.signal.addEventListener('abort', () => {
      running = false
      reject(new Error('fixture interrupted'))
    }, { once: true }))
  }
  const send = async (key, label) => {
    const text = label + '-' + key
    const input = { message_id: ++seq }
    if (key === 'direct_at') Object.assign(input, { message_type:'group', group_id:303, user_id:202,
      message:[{ type:'at', data:{ qq:'999' } }, { type:'text', data:{ text } }] })
    if (key === 'friend') input.user_id = 202
    latest[key] = String(input.message_id)
    await h.receive(text, input)
  }
  for (const device of ['idle','browser','android','desktop']) {
    const values = { owner:[], friend:[], direct_at:[] }
    for (let index=0; index<rounds; index++) {
      active = device
      const offset = h.calls.length
      times = {}; latest = {}; sent = {}; errors = []; running = false
      release = Promise.withResolvers()
      h.advance(180000)
      if (active !== 'idle') {
        const event = { scope, eventId:'load-' + ++seq, kind:'activity.opportunity', producer:'mind', createdAt:adapter.now() }
        const observed = await adapter.policy.recordObservation(event)
        assert.equal(observed.accepted,true)
        await adapter.context.run({ binding:Object.freeze({ ...observed, origin:'observation', leisureEpoch:adapter.leisureEpoch,
          observationKind:event.kind, observationProducer:event.producer, observationCreatedAt:event.createdAt }) }, async () => {
          const body = await adapter.enrichContext(scope, 'leisure fixture')
          adapter.dispatchNative(h.chat,{ id:'leisure-' + seq, source:{kind:'plugin:dsh-lanya-observation'},
            content:[{type:'text',text:body}] },'admin','leisure fixture')
        })
        await until(() => running || errors.length, () => 'activity failed to enter a tool')
        if (errors.length) throw errors[0]
      }
      try {
        await Promise.all(Object.keys(peers).map(async key => {
          times[key] = performance.now()
          if (index % 3 === 1) {
            await send(key, 'first')
            await send(key, 'middle')
          }
          await send(key, 'last')
        }))
        // A short connection drop between intake and the provider completing.
        // Missing-at-ingress history repair is exercised separately in the native suite.
        if (index % 4 === 2) {
          h.deps.connection.connected = false
          await pause(80)
          h.deps.connection.connected = true
        }
        h.deps.onTransmit = index % 4 === 3 ? async () => pause(120) : null
      } finally { release.resolve() }
      await until(() => errors.length || !running && Object.values(peers).every(lane =>
        lane.agent.status === 'idle' && !lane.agent.inbox.hasPending && !adapter.state(lane.chat).turns.size),
        () => JSON.stringify({device,index,running,sent,lanes:Object.values(peers).map(lane =>
          [lane.agent.status,lane.agent.inbox.hasPending,lane.nativeEvents.at(-1)?.data?.reason?.kind])}))
      if (errors.length) throw errors[0]
      const calls = h.calls.slice(offset).filter(x => /^send_/.test(x.action))
      assert.equal(calls.length,3,JSON.stringify(calls))
      for (const [key, lane] of Object.entries(peers)) {
        const packets = calls.filter(call => JSON.stringify(call.params.message).includes('answer ' + key))
        assert.equal(packets.length,1)
        assert.equal(Number(packets[0].params[key === 'direct_at' ? 'group_id' : 'user_id']), Number(lane.chat.chatId.split(':')[1]))
        assert.ok(Number.isFinite(sent[key]))
        values[key].push(sent[key])
      }
    }
    output[device] = Object.fromEntries(Object.entries(values).map(([kind, samples]) => [kind, summary(samples)]))
  }
  t.diagnostic('leisure-load ' + JSON.stringify(output))
  if (rounds >= 30) for (const group of Object.keys(peers)) {
    for (const device of ['browser','android','desktop']) assert.ok(output[device][group].p95 <= output.idle[group].p95 + 1000)
  }
}
