/** Synthetic private and configured group inputs, no platform or model calls. */
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

export function registerFriendCases(fixture, backendFixture, driverFixture, settled, listeningGroup) {
  const friend = '202'
  const incoming = (time, message_id, text, extra = {}) => ({
    time, message_id, message_type: 'private', sub_type: 'friend', user_id: Number(friend),
    sender: { user_id: Number(friend) }, message: [{ type: 'text', data: { text } }], ...extra,
  })
  function outgoing(time) {
    return incoming(time, 300, 'earlier reply', { user_id: 999, sender: { user_id: 999 }, target_id: 202 })
  }
  async function setup(t, provider = 'snowluma') {
    const h = await fixture(t, { peer: friend }), adapter = h.bridge.lanyaPolicy
    const backend = backendFixture(h, provider)
    h.agent.status = 'idle'
    adapter.startRequested = true
    adapter.noteConnectionStatus(true)
    // Let the normal startup check finish before simulating a missed socket event.
    await adapter.reconnectReviewAttempt
    assert.equal(adapter.reconnectReview, null)
    const first = Math.floor(adapter.now() / 1000)
    h.advance(30_000)
    const feed = { reads: [], list: [202], history: () => [] }
    const call = h.deps.connection.call
    h.deps.connection.call = async (action, params) => {
      if (action === 'get_friend_list') return feed.list.map(user_id => ({ user_id }))
      if (action !== 'get_friend_msg_history') return call(action, params)
      feed.reads.push(params.user_id)
      return { messages: await feed.history(params.user_id) }
    }
    const check = () => adapter.checkOnlineFriends()
    const sends = () => h.calls.filter(x => /^send_/.test(x.action))
    return { h, adapter, feed, check, first, backend, sends }
  }
  // Start with a healthy socket and an empty reconnect window. The next
  // record exists only on the backend, never on the live inbound route.
  async function missed(t, group, provider = 'snowluma') {
    const h = await (group ? listeningGroup(t) : fixture(t))
    const a = h.bridge.lanyaPolicy, scope = h.chat.chatId
    const backend = backendFixture(h, provider)
    if (group) h.deps.policy.dmPolicy = 'disabled'
    else {
      a.config.autonomousPrivateScope = scope
      h.deps.policy.allowAllUsers = false
    }
    h.agent.status = 'idle'
    const call = h.deps.connection.call, reads = []
    const feed = { list: [101], rows: [] }
    h.deps.connection.call = async (action, params) => {
      if (action === 'get_friend_list') return feed.list.map(user_id => ({ user_id }))
      if (action !== (group ? 'get_group_msg_history' : 'get_friend_msg_history')) return call(action, params)
      reads.push({ ...params })
      await feed.intercept?.()
      return { messages: feed.rows }
    }
    a.startRequested = true
    a.noteConnectionStatus(true)
    await a.reconnectReviewAttempt
    assert.equal(a.reconnectReview, null)
    reads.length = 0
    const at = Math.floor(a.now() / 1000) + 3
    const question = incoming(at, -57, 'missed question', group
      ? { message_type: 'group', sub_type: 'normal', group_id: 303 }
      : { sender: { user_id: 101 }, user_id: 101, target_id: 999 })
    if (group) question.message.unshift({ type: 'at', data: { qq: '999' } })
    feed.rows.push(question)
    h.advance(30_000)
    return { h, a, scope, backend, feed, reads, question, check: () => a.checkOnlineFriends() }
  }
  for (const group of [false, true]) {
    const channel = group ? 'configured mention' : 'primary private'
    test('online gap repairs ' + channel + ' once as historical member input', async t => {
      const { h, a, scope, feed, reads, question, check } = await missed(t, group)
      if (group) feed.rows.push({ ...question, time: question.time + 20, message_id: 62,
        message: [{ type: 'text', data: { text: 'unrelated chatter' } }] })
      await Promise.all([check(), check()])
      assert.deepEqual(reads, [group ? { group_id: 303, count: 12 } : { user_id: 101, count: 12 }])
      assert.equal(h.pending.length, 1)
      assert.match(h.pending[0].content[0].text, /missed question/)
      assert.doesNotMatch(h.pending[0].content[0].text, /unrelated chatter/)
      const { current } = await a.policy.snapshot(scope)
      assert.equal(current.controlAllowed, false)
      assert.equal(current.replyReview.attempted, true)
      assert.equal(current.replyReview.recoveredFromHistory, true)
      h.start(); assert.equal((await h.preStep()).kind, 'enter')
      assert.equal(h.chat.activeTurnRole, 'member')
      assert.equal((await h.decide('reply', { text: 'one answer' })).sent, true)
      await h.end()
      await h.receive('late socket copy', { message_id: question.message_id, message: question.message })
      h.advance(30_000); await check()
      assert.equal(h.pending.length, 0)
      assert.equal(h.calls.filter(x => /^send_/.test(x.action)).length, 1)
      const log = fs.readFileSync(path.join(h.directory, 'interaction-health.jsonl'), 'utf8')
      const stages = log.trim().split('\n').map(JSON.parse).filter(r => r.phase.endsWith('_history_staged'))
      assert.equal(stages.length, 1)
      assert.equal(stages[0].reason, 'online_gap')
      assert.equal(group ? stages[0].direct_at : stages[0].operator, true)
      assert.doesNotMatch(log, /missed question|one answer|unrelated chatter/)
    })
    test('online gap respects ' + channel + ' boundaries', async t => {
      const cases = ['grace', 'already answered', 'command', 'recent live input', 'before socket', 'mixed accounts',
        'duplicate id', 'reselected', 'revoked', 'busy', 'listing failed', 'wrong sender', 'silent', 'disabled']
      if (group) cases.push('at all', 'another person', 'text only', 'mixed targets', 'another group', 'anonymous', 'quote only')
      else cases.push('not a friend', 'removed during read', 'not primary', 'temporary', 'no admin', 'not allowlisted')
      for (const reason of cases) await t.test(reason, async t => {
        const { h, a, scope, backend, feed, reads, question, check } = await missed(t, group, 'napcat')
        const policy = h.deps.policy
        if (reason === 'grace') feed.rows.push({ ...question, message_id: 62, time: question.time + 25 })
        if (reason === 'already answered') feed.rows.push({ ...question, message_id: 60, time: question.time + 20,
          sender: { user_id: 999 }, user_id: 999, target_id: group ? undefined : 101 })
        if (reason === 'command') question.message.at(-1).data.text = ' /reset'
        if (reason === 'recent live input') feed.intercept = () => group ? h.mention() : h.receive('fresh')
        if (reason === 'before socket') question.time -= 10
        if (reason === 'mixed accounts') question.self_id = 888
        if (reason === 'duplicate id') feed.rows.push({ ...question, time: question.time + 1 })
        if (reason === 'reselected') feed.intercept = () => backend.select('snowluma', 2)
        if (reason === 'revoked') feed.intercept = () => {
          if (group) policy.groupPolicy = 'disabled'
          else policy.adminUsers.length = 0
        }
        if (reason === 'busy') h.agent.status = 'running'
        if (reason === 'listing failed') feed.intercept = () => { throw Error('temporary') }
        if (reason === 'wrong sender') question.user_id = 505
        if (reason === 'silent') {
          if (group) {
            policy.adminUsers.push('202')
            await h.mention()
          } else await h.receive('pause')
          h.start(); await h.preStep()
          assert.equal((await h.decide('silence', { control_update: true })).accepted, true)
          await h.end(); await Promise.all([...a.replyReviewWrites])
          question.time += 31; h.advance(30_000)
        }
        if (reason === 'disabled') policy[group ? 'groupPolicy' : 'dmPolicy'] = 'disabled'
        if (reason === 'at all') question.message[0].data.qq = 'all'
        if (reason === 'another person') question.message[0].data.qq = 101
        if (reason === 'text only') question.message = [{ type: 'text', data: { text: '@999 in a sentence' } }]
        if (reason === 'mixed targets') question.message.push({ type: 'at', data: { qq: '101' } })
        if (reason === 'another group') question.group_id = 404
        if (reason === 'anonymous') question.sub_type = 'anonymous'
        if (reason === 'quote only') question.message[0] = { type: 'reply', data: { id: '61' } }
        if (reason === 'not a friend') feed.list = []
        if (reason === 'removed during read') feed.intercept = () => { feed.list = [] }
        if (reason === 'not primary') a.config.autonomousPrivateScope = 'private:202'
        if (reason === 'temporary') question.sub_type = 'group'
        if (reason === 'no admin') policy.adminUsers.length = 0
        if (reason === 'not allowlisted') { policy.dmPolicy = 'allowlist'; policy.allowFrom = ['202'] }
        await check()
        assert.equal(h.pending.length, Number(reason === 'recent live input'))
        assert.equal(h.calls.filter(x => /^send_/.test(x.action)).length, 0)
        assert.equal(Boolean((await a.policy.snapshot(scope))?.current?.replyReview?.recoveredFromHistory), false)
        if (['not a friend', 'not primary', 'disabled', 'silent', 'busy', 'no admin', 'not allowlisted'].includes(reason)) {
          assert.equal(reads.length, 0)
        }
      })
    })
  }
  test('online friend check repairs missed private questions once without a reconnect', async t => {
    const { h, adapter, feed, first, check, sends } = await setup(t)
    feed.history = () => [incoming(first + 5, -55, 'other question'), incoming(first + 2, 53, 'first question')]
    await Promise.all([check(), check()])
    assert.deepEqual(feed.reads, [202])
    assert.equal(h.pending.length, 1)
    assert.match(h.pending[0].content[0].text, /first question[\s\S]*other question/)
    const state = await adapter.policy.snapshot(h.chat.chatId)
    assert.equal(state.current.controlAllowed, false)
    assert.equal(state.current.replyReview.attempted, true)
    assert.equal(sends().length, 0)
    h.start(); assert.equal((await h.preStep()).kind, 'enter')
    assert.equal(h.chat.activeTurnRole, 'member')
    assert.equal((await h.decide('reply', { text: 'one answer' })).sent, true)
    await h.end()
    await h.receive('late socket copy', { message_id: -55 })
    h.advance(90_000)
    await check()
    assert.equal(sends().length, 1)
    assert.equal(String(sends()[0].params.user_id), friend)
    assert.equal(h.pending.length, 0)
    const log = fs.readFileSync(path.join(h.directory, 'interaction-health.jsonl'), 'utf8')
    const stages = log.trim().split('\n').map(JSON.parse).filter(r => r.phase === 'friend_history_staged')
    assert.deepEqual(stages.map(r => r.reason), ['online_gap', 'online_gap'])
    assert.equal(stages[0].batch_input, stages[1].input)
    const checks = log.trim().split('\n').map(JSON.parse).filter(r => r.phase === 'friend_history_check')
    assert.deepEqual(checks.map(r => [r.checked, r.failed, r.roster_ok]), [[1, 0, true], [1, 0, true]])
    assert.doesNotMatch(log, /first question|other question|one answer|late socket copy/)
  })
  test('online friend check respects intention, freshness and the active channel', async t => {
    for (const reason of ['recent burst', 'answered', 'same second', 'before start', 'command', 'expired',
      'temporary', 'missing identity', 'wrong user', 'wrong account', 'wrong target', 'wrong peer', 'conflicting id',
      'not a friend', 'busy', 'disabled', 'allowlist', 'admin', 'changed policy', 'changed socket',
      'changed provider', 'new input', 'idle', 'defer', 'silence', 'unknown delivery']) {
      await t.test(reason, async t => {
        const { h, adapter, feed, first, check, backend, sends } = await setup(t)
        const { policy, connection } = h.deps
        const item = incoming(first + 2, 42, 'earlier')
        const rows = [item]
        if (reason === 'recent burst') rows.push(incoming(first + 27, 43, 'still typing'))
        if (reason === 'answered') rows.push(outgoing(first + 3))
        if (reason === 'same second') rows.push(outgoing(item.time))
        if (reason === 'before start') item.time = first - 1
        if (reason === 'command') rows.push(incoming(first + 5, 43, ' /reset'))
        if (reason === 'expired') h.advance(180_000)
        if (reason === 'temporary') item.sub_type = 'group'
        if (reason === 'missing identity') delete item.sender
        if (reason === 'wrong user') item.user_id = 303
        if (reason === 'wrong account') item.self_id = 303
        if (reason === 'wrong target') item.target_id = 303
        if (reason === 'wrong peer') item.peer_id = 303
        if (reason === 'conflicting id') rows.push(incoming(first + 6, 42, 'different'))
        if (reason === 'not a friend') feed.list = []
        if (reason === 'busy') h.agent.status = 'running'
        if (reason === 'disabled') policy.dmPolicy = 'disabled'
        if (reason === 'allowlist') { policy.dmPolicy = 'allowlist'; policy.allowFrom = ['303'] }
        if (reason === 'admin') policy.adminUsers.push(friend)
        if (['idle', 'defer', 'silence', 'unknown delivery'].includes(reason)) {
          if (reason === 'silence') policy.adminUsers.push(friend)
          await h.receive('original input', { message_id: 42 })
          h.start(); assert.equal((await h.preStep()).kind, 'enter')
          if (reason === 'unknown delivery') {
            h.deps.onTransmit = async () => { throw Error('lost acknowledgement') }
            await h.decide('reply', { text: 'attempt' })
            assert.equal(sends().length, 1)
          } else assert.equal((await h.decide(reason, reason === 'silence' ? { control_update: true } : {})).accepted, true)
          await h.end()
          await Promise.all([...adapter.replyReviewWrites])
          if (reason === 'silence') {
            policy.adminUsers.pop()
            rows.push(incoming(first + 34, 43, 'later'))
          }
          h.advance(60_000)
        }
        feed.history = async () => {
          if (reason === 'changed policy') policy.allowAllUsers = false
          if (reason === 'changed socket') connection.socket = {}
          if (reason === 'changed provider') backend.select('napcat', 2)
          if (reason === 'new input') await h.receive('genuinely new', { message_id: 99 })
          return rows
        }
        await check()
        assert.equal(sends().length, Number(reason === 'unknown delivery'))
        assert.equal(h.pending.length, Number(reason === 'new input'))
        if (reason === 'new input') assert.match(h.pending[0].content[0].text, /genuinely new/)
        if (['not a friend','disabled','allowlist','admin','busy','silence'].includes(reason)) assert.equal(feed.reads.length, 0)
        const state = await adapter.policy.snapshot(h.chat.chatId)
        assert.equal(Boolean(state?.current?.replyReview?.recoveredFromHistory), false)
      })
    }
  })
  test('online friend check rotates across known and new peers with bounded reads and retries', async t => {
    const { h, feed, check } = await setup(t)
    feed.list = ['0', 'bad', 999, 101, 202, 202, ...Array.from({ length: 13 }, (_,i) => 301 + i)]
    let active = 0, peak = 0
    feed.history = async peer => {
      active++; peak = Math.max(active, peak)
      await new Promise(r => setTimeout(r, 5)); active--
      if (peer === 202) throw Error('transient')
      return []
    }
    for (let i=0; i<3; ++i) {
      feed.list.reverse()
      const before = feed.reads.length
      await check(); await check()
      assert.ok(feed.reads.length - before <= 5)
      h.advance(30_000)
    }
    assert.ok(peak <= 2 && peak > 0)
    assert.deepEqual([...new Set(feed.reads)].sort(), [202,...Array.from({ length:13 }, (_,i) => 301 + i)])
    assert.equal(feed.reads.filter(user => user === 202).length, 1)
    await check()
    assert.equal(feed.reads.filter(user => user === 202).length, 2)
    assert.equal(h.pending.length, 0)
  })
  test('online friend check yields to a live turn, then catches up once it is idle', async t => {
    const { h, feed, first, check, sends } = await setup(t, 'napcat')
    feed.history = () => [incoming(first + 17, 77, 'missed')]
    h.agent.status = 'running'
    await check(); assert.equal(h.pending.length, 0)
    h.advance(30_000); h.agent.status = 'idle'
    await check()
    assert.equal(h.pending.length, 1)
    assert.match(h.pending[0].content[0].text, /missed/)
    h.start(); assert.equal((await h.preStep()).kind, 'enter')
    assert.equal((await h.decide('idle')).accepted, true)
    await h.end()
    h.advance(30_000); await check()
    assert.equal(h.pending.length, 0)
    assert.equal(sends().length, 0)
  })
  test('online friend ignores file-transfer devices by complete backend record only', async t => {
    for (const provider of ['snowluma', 'napcat']) {
      const { h, adapter } = await setup(t, provider)
      const devices = ['我的电脑', '我的手机', '我的Pad'].map((name, i) =>
        ({ user_id: 0x7e000001 + i, nickname: name, remark: name }))
      const people = [{ ...devices[0], user_id: 202 }, { ...devices[1], nickname: 'person' },
        { ...devices[2], category: 3 }]
      const rows = devices.concat(people)
      h.deps.connection.call = async action => { assert.equal(action, 'get_friend_list'); return rows }
      assert.deepEqual(await adapter.intentPlanner.friendRows(), provider === 'snowluma' ? people : rows)
    }
  })
  test('online friend stages only a new conversation with a verified incoming message', async t => {
    const { h, feed, check, first, adapter } = await setup(t)
    const scope = h.chat.chatId
    h.bridge.chats.delete(scope)
    let opened = 0
    const ensure = h.bridge.ensureChat.bind(h.bridge)
    h.bridge.ensureChat = async key => {
      assert.equal(key, scope)
      if (h.bridge.chats.has(key)) return ensure(key)
      opened++; h.bridge.chats.set(key, h.chat)
      return h.chat
    }
    feed.list = [202, 303]
    feed.history = peer => peer === 202 ? [incoming(first + 1, 81, 'hello')] : []
    await check()
    assert.equal(opened, 1)
    assert.equal(h.pending.length, 1)
    assert.equal(await adapter.policy.snapshot('private:303'), null)
    h.start(); assert.equal((await h.preStep()).kind, 'enter')
    assert.equal(h.chat.activeTurnRole, 'member')
    assert.equal((await h.decide('idle')).accepted, true)
    await h.end()
  })
  test('online friend ignores an earlier command or unsupported item without dropping a later question', async t => {
    const { h, feed, check, first, adapter } = await setup(t)
    feed.history = () => [incoming(first + 8, 81, 'new question'),
      incoming(first + 7, 80, ' /command'), incoming(first + 3, 76, 'too old'),
      incoming(first + 4, 77, '', { message: [{ type: 'unsupported' }] })]
    await check()
    assert.equal((await adapter.policy.snapshot(h.chat.chatId))?.current?.replyReview.text, 'new question')
    assert.equal(h.pending.length, 1)
  })
  test('online friend rechecks access before staging, running the model and delivering', async t => {
    for (const phase of ['removed', 'stopped', 'before model', 'before reply']) await t.test(phase, async t => {
      const { h, feed, check, first, adapter, sends } = await setup(t)
      feed.history = () => {
        if (phase === 'removed') feed.list = []
        if (phase === 'stopped') adapter.startRequested = false
        return [incoming(first + 6, 82, 'answer me')]
      }
      await check()
      if (phase === 'removed' || phase === 'stopped') {
        assert.equal(h.pending.length, 0)
        assert.equal(await adapter.policy.snapshot(h.chat.chatId), null)
      } else {
        assert.equal(h.pending.length, 1)
        h.start()
        if (phase === 'before model') {
          h.deps.policy.dmPolicy = 'disabled'
          assert.equal((await h.preStep()).kind, 'reject')
        } else {
          assert.equal((await h.preStep()).kind, 'enter')
          h.deps.policy.dmPolicy = 'disabled'
          assert.notEqual((await h.decide('reply', { text: 'later' })).sent, true)
        }
        await h.end()
      }
      assert.equal(sends().length, 0)
    })
  })
  test('online friend checks keep simultaneous peers isolated even with identical message numbers', async t => {
    const { h, feed, first, check, sends } = await setup(t)
    const peer = 303, scope = 'private:' + peer, pending = []
    const agent = { ...h.agent, session: { ...h.agent.session, id: 'second-session' },
      inbox: { get nextTurn() { return pending.slice() }, nextStep: [],
        replace() { assert.fail('cannot replace the other session') } },
      followup: message => pending.push(structuredClone(message)) }
    const chat = h.bridge.registry.createChatAgent(scope, { agent, dispose: () => {} }, {}, 'other')
    h.bridge.chats.set(scope, chat); h.bridge.bySession.set(agent.session.id, scope)
    const slow = Promise.withResolvers(), started = Promise.withResolvers()
    feed.list = [peer, 202]
    feed.history = async id => {
      if (id === peer) { started.resolve(); await slow.promise }
      return [incoming(first + 4, 44, id === peer ? 'second chat' : 'first chat',
        { user_id: id, sender: { user_id: id } })]
    }
    const work = check()
    try {
      await Promise.race([started.promise, work.then(() => assert.fail('second history never requested'))])
      // A blocked history read for one peer must not delay the other.
      const end = Date.now() + 1800
      while (!h.pending.length && Date.now() < end) await new Promise(r => setTimeout(r, 5))
      assert.equal(h.pending.length, 1)
      assert.match(h.pending[0].content[0].text, /first chat/)
      assert.doesNotMatch(h.pending[0].content[0].text, /second chat/)
      assert.equal(pending.length, 0)
    } finally { slow.resolve(); await work }
    assert.equal(pending.length, 1)
    assert.match(pending[0].content[0].text, /second chat/)
    assert.doesNotMatch(pending[0].content[0].text, /first chat/)
    assert.equal(sends().length, 0)
  })
  test('online friend review keeps the longer local threshold for operators and groups', async t => {
    const { h, adapter } = await setup(t)
    const owner = { cwd: '/fixture', preset: 'fixture', workspace_key: '/fixture', agent_key: 'fixture' }
    for (const scope of ['private:101', 'group:404']) {
      const record = await adapter.policy.recordInbound({ scope, messageId: 'first',
        sender: '101', origin: 'live', controlAllowed: scope === 'private:101' })
      assert.equal(await adapter.policy.rememberReplyInput({ scope, expectedRevision: record.revision,
        messageId: 'first', owner, text: 'question' }), true)
    }
    h.advance(59_999)
    assert.deepEqual(await adapter.policy.replyReviewCandidates(), [])
    h.advance(1)
    assert.deepEqual((await adapter.policy.replyReviewCandidates()).map(row => row.scope).sort(),
      ['group:404', 'private:101'])
  })
  test('online friend can recover once after two confirmed model errors with no outgoing attempt', async t => {
    for (const mode of ['recovered', 'keeps failing', 'quiet', 'lost ack', 'manual reply', 'new question',
      'expired', 'missing friend', 'missing history', 'history timeout', 'wrong account', 'newer live', 'now an admin']) {
      await t.test(mode, async t => {
        const h = await driverFixture(t, { peer: friend, currentSDK: true })
        const adapter = h.bridge.lanyaPolicy, scope = h.chat.chatId
        backendFixture(h)
        adapter.startRequested = true; adapter.startEpoch++
        const restartPolicy = async () => {
          const { createDecisionPolicy } = await import(pathToFileURL(path.join(h.plugin, 'lib/lanya-decision-policy.js')).href)
          adapter.policy = createDecisionPolicy({ stateFile: path.join(h.directory, 'state.json'), now: () => adapter.now() })
        }
        const first = Math.floor(adapter.now() / 1000)
        const rows = [incoming(first, 71, 'missed input')]
        const call = h.deps.connection.call
        let reads = 0, turns = 0
        h.deps.connection.call = async (action, params) => {
          if (action === 'get_friend_list') return mode === 'missing friend' ? [] : [{ user_id: 202 }]
          if (action !== 'get_friend_msg_history') return call(action, params)
          reads++
          assert.equal(params.user_id, 202)
          if (mode === 'missing history') return { messages: [] }
          if (mode === 'history timeout') throw Error('offline')
          return { messages: rows }
        }
        const done = async () => {
          await settled(h, () => h.agent.status === 'idle' && !adapter.state(h.chat).turns.size)
          await Promise.all([...adapter.replyReviewWrites])
        }
        const sends = () => h.calls.filter(x => /^send_/.test(x.action)).length
        h.agent.step = async () => {
          turns++
          if (turns === 2 && mode === 'quiet') await h.decide('idle')
          if (turns === 2 && mode === 'lost ack') {
            h.deps.onTransmit = () => { throw Error('transport result unknown') }
            await h.decide('reply', { text: 'attempted' })
          }
          if (turns < 3 || mode === 'keeps failing') throw Error('model failed')
          if (mode === 'newer live') return { kind: 'completed' }
          if (mode === 'recovered') await h.decide('reply', { text: 'one reply after recovery' })
          return { kind: 'completed' }
        }
        await h.receive('missed input', { message_id: 71 })
        await done()
        assert.equal(turns, 1)
        h.advance(15_000)
        await adapter.reviewUnansweredInputs(); await done()
        assert.equal(turns, 2)
        const retry = !['quiet', 'lost ack'].includes(mode)
        const evidence = (await adapter.policy.snapshot(scope)).current.replyReview
        assert.equal(evidence.retryAfterErrorAt, retry ? adapter.now() + 120_000 : undefined)
        assert.equal(reads, 0)
        await restartPolicy()
        h.advance(119_999)
        await adapter.reviewUnansweredInputs()
        assert.equal(reads, 0)
        assert.equal(turns, 2)
        h.advance(1)
        if (mode === 'manual reply') rows.unshift(outgoing(first + 40))
        if (mode === 'new question') rows.push(incoming(first + 50, 72, 'later'))
        if (mode === 'expired') h.advance(600_000)
        if (mode === 'wrong account') rows[0].self_id = 123
        if (mode === 'now an admin') h.deps.policy.adminUsers.push(friend)
        if (mode === 'newer live') {
          await h.receive('later message', { message_id: 72 })
          await done()
        }
        await Promise.all([adapter.reviewUnansweredInputs(), adapter.reviewUnansweredInputs()])
        await done()
        assert.equal(turns, ['recovered', 'keeps failing', 'newer live'].includes(mode) ? 3 : 2)
        assert.equal(sends(), ['recovered', 'lost ack'].includes(mode) ? 1 : 0)
        if (mode === 'recovered' || mode === 'keeps failing') {
          assert.equal(reads, 1)
          const timing = fs.readFileSync(path.join(h.directory, 'interaction-health.jsonl'), 'utf8')
          assert.equal(timing.split('model_error_backoff').length - 1, 1)
          assert.equal(h.requests.filter(r => r.operation === 'reserve').length, 3)
          await restartPolicy()
          h.advance(180_000)
          await adapter.reviewUnansweredInputs(); await done()
          assert.equal(turns, 3)
          assert.equal(reads, 1)
          assert.equal(sends(), mode === 'recovered' ? 1 : 0)
        }
      })
    }
  })
  test('online friend local review is eligible at 15 seconds only for a direct unanswered non-admin input', async t => {
    const { h, adapter, sends } = await setup(t)
    await h.receive('one question', { message_id: 56 })
    await Promise.all([...adapter.replyReviewWrites])
    h.start(); assert.equal((await h.preStep()).kind, 'enter')
    assert.match(adapter.nativeCapabilityContext(h.agent), /对方在私聊里直接找你/)
    h.advance(14_999)
    assert.equal((await adapter.policy.replyReviewCandidates()).length, 0)
    h.advance(1); h.agent.status = 'running'
    await adapter.reviewUnansweredInputs()
    assert.equal(h.pending.length, 0)
    await h.end(); h.agent.status = 'idle'
    await adapter.reviewUnansweredInputs()
    assert.equal(h.pending.length, 1)
    assert.equal(sends().length, 0)
    h.start(); assert.equal((await h.preStep()).kind, 'enter')
    assert.equal((await h.decide('reply', { text: 'catch up' })).sent, true)
    await h.end(); h.advance(60_000)
    await adapter.reviewUnansweredInputs()
    assert.equal(sends().length, 1)
    assert.equal(h.pending.length, 0)
  })
}
