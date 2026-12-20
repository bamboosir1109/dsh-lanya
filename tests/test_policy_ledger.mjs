import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { createDecisionPolicy, createJsonPolicyStorage, preparePolicyLedger, repairPolicyLocks } from '../plugin/lib/decision-policy.js'
import { OneBotDecisionAdapter } from '../plugin/lib/onebot-policy-adapter.js'

const input = { scope: 'private:101', sender: '101', messageId: 'first', controlAllowed: true, origin: 'live' }
const mention = { ...input, scope: 'group:202', messageId: 'question' }
const load = name => JSON.parse(fs.readFileSync(name, 'utf8'))
const save = (name, value) => fs.writeFileSync(name, JSON.stringify(value))

async function move(t) {
  const root = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), 'policy-location-')))
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const stateFile = path.join(root, 'state.json')
  const file = path.join(root, 'fast', 'active.json')
  fs.mkdirSync(path.dirname(file))
  const policyLedger = { file, id: '1a'.repeat(16) }
  const config = { stateFile, policyLedger }
  const policy = createDecisionPolicy({ stateFile })
  await policy.recordInbound(input)
  await policy.decide({ ...input, expectedRevision: 1, verdict: 'silence', controlUpdate: true })
  await policy.recordInbound(mention)
  const { ticket } = await policy.decide({ ...mention, expectedRevision: 1, verdict: 'reply' })
  const op = { scope: mention.scope, kind: 'text', operationId: 'in-flight' }
  const output = await policy.runGuarded(ticket, op, () => { throw new Error('ambiguous acknowledgement') })
  assert.equal(output.status, 'unknown')
  const before = load(stateFile)
  const { marker, ledger } = preparePolicyLedger({ ...config, state: before })
  assert.deepEqual(load(stateFile), before)
  assert.equal(fs.existsSync(file), false)
  save(file, ledger)
  save(stateFile, marker)
  return { root, config, file, stateFile, ledger, marker, policy, ticket, op, before, active: createDecisionPolicy(config) }
}

test('relocation keeps live silence, uncertain deliveries and later turns through rollback', async t => {
  const { active, stateFile, file, config, ticket, op, marker, before } = await move(t)
  assert.equal((await active.snapshot(input.scope)).mode, 'silent')
  assert.equal((await active.recordInbound(input)).reason, 'duplicate')
  let count = 0
  assert.equal((await active.runGuarded(ticket, op, () => { count++ })).status, 'duplicate')
  assert.equal(count, 0)
  assert.deepEqual(preparePolicyLedger({ ...config, state: load(file), restore: true }).ledger, before)
  const later = { ...input, messageId: 'later' }
  assert.equal((await active.recordInbound(later)).revision, 2)
  assert.equal((await active.decide({ ...later, expectedRevision: 2, verdict: 'reply' })).reason, 'silent')
  assert.deepEqual(load(stateFile), marker)
  const latest = preparePolicyLedger({ ...config, state: load(file), restore: true })
  save(stateFile, latest.ledger)
  const restored = createDecisionPolicy({ stateFile })
  assert.equal((await restored.recordInbound(later)).reason, 'duplicate')
  assert.equal((await restored.snapshot(input.scope)).mode, 'silent')
  assert.equal((await restored.runGuarded(ticket, op, () => { count++ })).status, 'duplicate')
  assert.equal(count, 0)
  await assert.rejects(active.snapshot(input.scope), /anchor mismatch/)
})

test('a missing, wrong or partly migrated ledger cannot bootstrap an empty policy', async t => {
  const { active, policy, file, config, stateFile, ledger, marker, before } = await move(t)
  await assert.rejects(policy.snapshot(input.scope), /corrupt/)
  await assert.rejects(createDecisionPolicy({ stateFile: file }).snapshot(input.scope), /binding mismatch/)
  for (const policyLedger of [null, {}, { ...config.policyLedger, file: stateFile },
    { ...config.policyLedger, file: 'relative' }, { file, id: 'untrusted' }]) {
    assert.throws(() => createDecisionPolicy({ stateFile, policyLedger }), /ledger|Ledger/)
  }
  const other = { ...config, policyLedger: { file, id: 'b'.repeat(32) } }
  await assert.rejects(createDecisionPolicy(other).snapshot(input.scope), /anchor mismatch/)
  assert.throws(() => preparePolicyLedger({ ...other, state: ledger, restore: true }), /binding mismatch/)
  assert.throws(() => createDecisionPolicy({ ...config, storage: createJsonPolicyStorage(config) }), /built-in/)
  for (const [target, wrong, original] of [[stateFile, before, marker], [file, before, ledger]]) {
    fs.unlinkSync(target)
    await assert.rejects(active.recordInbound(mention))
    assert.equal(fs.existsSync(target), false)
    save(target, wrong)
    await assert.rejects(active.recordInbound(mention), /mismatch/)
    assert.deepEqual(load(target), wrong)
    save(target, original)
  }
  const moved = { ...config, policyLedger: { ...config.policyLedger, file: file + '.copy' } }
  save(moved.policyLedger.file, ledger)
  await assert.rejects(createDecisionPolicy(moved).snapshot(input.scope), /anchor mismatch/)
  const store = createJsonPolicyStorage(config)
  await assert.rejects(store.transact(s => { delete s.ledgerBinding }), /binding mismatch/)
  assert.deepEqual(load(file), ledger)
  assert.equal((await active.snapshot(input.scope)).mode, 'silent')
})

test('ledger changes during a slow flush are not overwritten and repair inspects the active lock', async t => {
  const { active, file, config, stateFile, ledger, marker } = await move(t)
  const lock = file + '.lock'
  for (const [target, original] of [[stateFile, marker], [file, ledger]]) {
    const flush = fs.fsync
    const changed = { ...original, replaced: true }
    const alter = t.mock.method(fs, 'fsync', (fd, done) => {
      if (fs.existsSync(lock)) save(target, changed)
      flush(fd, done)
    })
    await assert.rejects(active.recordInbound({ ...input, messageId: 'blocked' }), /mismatch|changed/)
    alter.mock.restore()
    assert.deepEqual(load(target), changed)
    save(target, original)
    assert.deepEqual(fs.readdirSync(path.dirname(file)), [path.basename(file)])
  }
  save(lock, { pid: process.pid, nonce: 'alive' })
  assert.equal(repairPolicyLocks(config).status, 'blocked')
  assert.equal(fs.existsSync(stateFile + '.lock'), false)
})

test('a reused event object cannot change identity or gain control during asynchronous admission', async t => {
  const { active } = await move(t)
  const original = { ...mention, messageId: 'followup', controlAllowed: false, quoted: true }
  const pending = active.recordInbound(original)
  Object.assign(original, { messageId: 'swapped', controlAllowed: true, quoted: false, sender: '800' })
  assert.equal((await pending).messageId, 'followup')
  const { current } = await active.snapshot(mention.scope)
  assert.equal(current.sender, mention.sender)
  assert.equal(current.quoted, true)
  assert.equal(current.controlAllowed, false)
  const result = await active.decide({ scope: mention.scope, messageId: 'followup', expectedRevision: 2,
    verdict: 'silence', controlUpdate: true })
  assert.equal(result.reason, 'unauthorized_control')
})

test('OneBot reads the explicit ledger but keeps queue and bot identity rooted at stateFile', async t => {
  const { config, root, stateFile, file, marker } = await move(t)
  const configFile = path.join(root, 'config.json')
  save(configFile, config)
  let inbox
  const adapter = new OneBotDecisionAdapter({}, { config: { workspacePath: root }, policy: { adminUsers: [] } }, {
    configFile, pumpFactory: options => { inbox = options.directory; return {} },
  })
  assert.equal(adapter.stateFile, stateFile)
  assert.equal(inbox, path.join(root, 'decision-inbox'))
  assert.equal((await adapter.policy.snapshot(input.scope)).mode, 'silent')
  await adapter.policy.recordInbound({ ...mention, messageId: 'next' })
  assert.equal(load(file).scopes[mention.scope].revision, 2)
  assert.deepEqual(load(stateFile), marker)
})
