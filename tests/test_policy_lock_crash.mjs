import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { spawn, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { createDecisionPolicy, createJsonPolicyStorage, repairPolicyLocks } from '../plugin/lib/decision-policy.js'

const modulePath = fileURLToPath(new URL('../plugin/lib/decision-policy.js', import.meta.url))
const event = { scope: 'group:200', sender: '300', controlAllowed: false, origin: 'live', messageId: 'after-crash' }

function temporary(t) {
  const prefix = path.join(os.tmpdir(), 'lanya-lock-crash-')
  const dir = fs.mkdtempSync(prefix)
  t.after(() => {
    assert.ok(path.resolve(dir).startsWith(path.resolve(prefix)))
    fs.rmSync(dir, { recursive: true, force: true })
  })
  return { dir, stateFile: path.join(dir, 'policy.json') }
}

// Real filesystem operations are intercepted only at the chosen crash point in
// this disposable child. The parent kills that exact child while it is paused;
// recovery uses the ordinary process-liveness check, not an injected dead owner.
const crashChild = `
  import fs from 'node:fs';
  import { pathToFileURL } from 'node:url';
  const [modulePath,stateFile,point]=process.argv.slice(1);
  const lock=stateFile+'.lock';
  const pause=(candidate,target)=>{
    process.send({point,candidate,target,pid:process.pid});
    Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0);
  };
  const open=fs.openSync,link=fs.linkSync,flush=fs.fsync;
  let staged;
  fs.openSync=(file,flags,...args)=>{
    const fd=open(file,flags,...args);
    if(point==='state-flush' && String(file).startsWith(stateFile+'.tmp-')) staged={fd,file};
    if(point==='candidate-created' && String(file).startsWith(lock+'.owner-') && flags==='wx') pause(file,null);
    return fd;
  };
  fs.fsync=(fd,cb)=>{
    if(staged?.fd===fd) pause(staged.file,lock);
    return flush(fd,cb);
  };
  fs.linkSync=(candidate,target)=>{
    if(point==='before-publish' && target===lock) pause(candidate,target);
    const result=link(candidate,target);
    if(point==='after-publish' && target===lock) pause(candidate,target);
    if(point==='claim-published' && String(target).startsWith(lock+'.reclaim-')) pause(candidate,target);
    return result;
  };
  const {createDecisionPolicy}=await import(pathToFileURL(modulePath).href);
  await createDecisionPolicy({stateFile}).recordInbound(${JSON.stringify(event)});
  throw new Error('crash point was not reached');
`

async function pausedChild(t, stateFile, point) {
  const child = spawn(process.execPath, ['--input-type=module', '-e', crashChild, modulePath, stateFile, point], {
    windowsHide: true, stdio: ['ignore', 'ignore', 'pipe', 'ipc'],
  })
  let stderr = ''
  child.stderr.on('data', chunk => { stderr += chunk })
  const exited = new Promise(resolve => child.once('exit', (code, signal) => resolve({ code, signal })))
  const stop = async () => {
    if (child.exitCode === null && child.signalCode === null) assert.equal(child.kill('SIGKILL'), true)
    await exited
  }
  t.after(stop)
  const ready = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('crash fixture did not reach ' + point)), 10_000)
    child.once('message', message => { clearTimeout(timer); resolve(message) })
    child.once('error', error => { clearTimeout(timer); reject(error) })
    child.once('exit', () => { clearTimeout(timer); reject(new Error(stderr || 'crash fixture exited before pause')) })
  })
  assert.equal(ready.point, point)
  assert.equal(ready.pid, child.pid)
  return { ...ready, stop }
}

test('process death before publishing an owner cannot leave an active empty lock', async t => {
  for (const point of ['candidate-created', 'before-publish']) await t.test(point, async t => {
    const { dir, stateFile } = temporary(t)
    const paused = await pausedChild(t, stateFile, point)
    assert.equal(fs.existsSync(stateFile + '.lock'), false)
    const abandoned = fs.readFileSync(paused.candidate)
    if (point === 'candidate-created') assert.equal(abandoned.length, 0)
    else assert.equal(JSON.parse(abandoned).pid, paused.pid)
    await paused.stop()
    const policy = createDecisionPolicy({ stateFile })
    assert.equal((await policy.recordInbound(event)).accepted, true)
    assert.equal((await policy.snapshot(event.scope)).revision, 1)
    assert.equal(fs.existsSync(stateFile + '.lock'), false)
    // A crashed unique candidate is inert and retained, never glob-deleted.
    assert.deepEqual(fs.readFileSync(paused.candidate), abandoned)
    assert.deepEqual(fs.readdirSync(dir).sort(), [path.basename(paused.candidate), 'policy.json'].sort())
  })
})

test('process death after publication leaves a complete dead owner that recovers normally', async t => {
  const { dir, stateFile } = temporary(t)
  const paused = await pausedChild(t, stateFile, 'after-publish')
  const lock = stateFile + '.lock'
  const owner = fs.readFileSync(lock)
  assert.equal(JSON.parse(owner).pid, paused.pid)
  assert.ok(JSON.parse(owner).nonce)
  assert.equal(fs.statSync(lock, { bigint: true }).ino, fs.statSync(paused.candidate, { bigint: true }).ino)
  await paused.stop()
  const policy = createDecisionPolicy({ stateFile })
  assert.equal((await policy.recordInbound(event)).accepted, true)
  assert.equal(fs.existsSync(lock), false)
  assert.deepEqual(fs.readFileSync(paused.candidate), owner)
  assert.equal(fs.readdirSync(dir).some(name => name.includes('.reclaim-')), false)
})

test('death before asynchronous state publication preserves the last revision and allows recovery', async t => {
  const { stateFile } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  await policy.recordInbound({ ...event, messageId: 'durable-before' })
  const baseline = fs.readFileSync(stateFile)
  const paused = await pausedChild(t, stateFile, 'state-flush')
  assert.equal(JSON.parse(fs.readFileSync(paused.target)).pid, paused.pid)
  assert.deepEqual(fs.readFileSync(stateFile), baseline)
  await paused.stop()
  assert.equal((await policy.recordInbound(event)).revision, 2)
  assert.equal(fs.existsSync(paused.target), false)
  assert.equal(fs.existsSync(paused.candidate), true)
  assert.deepEqual((await policy.snapshot(event.scope)).seen.map(row => row.messageId), ['durable-before', event.messageId])
})

test('a published reclaimer owner is complete and remains fail-closed after a real crash', async t => {
  const { stateFile } = temporary(t)
  const departed = spawnSync(process.execPath, ['-e', ''], { windowsHide: true })
  assert.equal(departed.status, 0)
  const lock = stateFile + '.lock'
  const original = JSON.stringify({ pid: departed.pid, nonce: 'departed-fixture' })
  fs.writeFileSync(lock, original)
  const claim = lock + '.reclaim-' + createHash('sha256').update(original).digest('hex')
  const paused = await pausedChild(t, stateFile, 'claim-published')
  assert.equal(paused.target, claim)
  const claimOwner = fs.readFileSync(claim)
  assert.equal(JSON.parse(claimOwner).pid, paused.pid)
  assert.ok(JSON.parse(claimOwner).nonce)
  await paused.stop()
  const store = createJsonPolicyStorage({ stateFile, lockTimeoutMs: 30, retryMs: 1 })
  await assert.rejects(() => store.transact(() => assert.fail('abandoned claim must block')), { code: 'POLICY_LOCK_UNAVAILABLE' })
  assert.equal(fs.readFileSync(lock, 'utf8'), original)
  assert.deepEqual(fs.readFileSync(claim), claimOwner)
  const preview = repairPolicyLocks({ stateFile })
  assert.equal(preview.status, 'repair_preview')
  assert.deepEqual(preview.files.map(file => file.ownerState), ['dead', 'dead'])
})

test('candidate cleanup failure releases only its own published lock before any transaction', async t => {
  const { dir, stateFile } = temporary(t)
  const unlink = fs.unlinkSync
  const denied = Object.assign(new Error('fixture candidate cleanup denied'), { code: 'EACCES' })
  t.mock.method(fs, 'unlinkSync', file => {
    if (String(file).startsWith(stateFile + '.lock.owner-')) throw denied
    return unlink(file)
  })
  const store = createJsonPolicyStorage({ stateFile })
  await assert.rejects(() => store.transact(() => assert.fail('cleanup must precede transaction')), error => error === denied)
  assert.equal(fs.existsSync(stateFile + '.lock'), false)
  assert.equal(fs.existsSync(stateFile), false)
  assert.equal(fs.readdirSync(dir).length, 1)
})

test('a filesystem without hard-link support refuses entry without creating a partial public lock', async t => {
  const { dir, stateFile } = temporary(t)
  const refused = Object.assign(new Error('fixture hard links unavailable'), { code: 'ENOTSUP' })
  t.mock.method(fs, 'linkSync', () => { throw refused })
  const store = createJsonPolicyStorage({ stateFile })
  await assert.rejects(() => store.transact(() => assert.fail('unsupported filesystem must not enter')), error => error === refused)
  assert.deepEqual(fs.readdirSync(dir), [])
})

test('failed cleanup never unlinks a foreign live lock and preserves both errors', async t => {
  const { stateFile } = temporary(t)
  const lock = stateFile + '.lock'
  const foreign = JSON.stringify({ pid: process.pid, nonce: 'existing-owner' })
  fs.writeFileSync(lock, foreign)
  const unlink = fs.unlinkSync
  const denied = Object.assign(new Error('fixture candidate cleanup denied'), { code: 'EACCES' })
  t.mock.method(fs, 'unlinkSync', file => {
    if (String(file).startsWith(lock + '.owner-')) throw denied
    assert.notEqual(file, lock, 'this contender never acquired the public lock')
    return unlink(file)
  })
  const store = createJsonPolicyStorage({ stateFile, lockTimeoutMs: 20, retryMs: 1 })
  await assert.rejects(() => store.transact(() => assert.fail('living lock must block')), error => {
    assert.ok(error instanceof AggregateError)
    assert.equal(error.errors[0].code, 'POLICY_LOCK_UNAVAILABLE')
    assert.equal(error.errors[1], denied)
    return true
  })
  assert.equal(fs.readFileSync(lock, 'utf8'), foreign)
})

test('denied candidate cleanup and denied own-lock release are both reported without entering a transaction', async t => {
  const { stateFile } = temporary(t)
  const candidateError = Object.assign(new Error('fixture candidate cleanup denied'), { code: 'EACCES' })
  const lockError = Object.assign(new Error('fixture own-lock release denied'), { code: 'EPERM' })
  const unlink = fs.unlinkSync
  t.mock.method(fs, 'unlinkSync', file => {
    if (String(file).startsWith(stateFile + '.lock.owner-')) throw candidateError
    if (file === stateFile + '.lock') throw lockError
    return unlink(file)
  })
  const store = createJsonPolicyStorage({ stateFile })
  await assert.rejects(() => store.transact(() => assert.fail('cleanup must precede entry')), error => {
    assert.ok(error instanceof AggregateError)
    assert.deepEqual(error.errors, [candidateError, lockError])
    return true
  })
  assert.equal(JSON.parse(fs.readFileSync(stateFile + '.lock')).pid, process.pid)
  assert.equal(fs.existsSync(stateFile), false)
})

test('slow owner and state flushes yield to the event loop without exposing a partial revision', async t => {
  const { stateFile, dir } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  await policy.recordInbound(event)
  const baseline = fs.readFileSync(stateFile)
  const flush = fs.fsync
  const stages = []
  t.mock.method(fs, 'fsync', (fd, done) => {
    const locked = fs.existsSync(stateFile + '.lock')
    const stat = fs.fstatSync(fd)
    assert.ok(stat.size)
    setImmediate(() => {
      assert.equal(fs.existsSync(stateFile + '.lock'), locked)
      assert.deepEqual(fs.readFileSync(stateFile), baseline)
      stages.push(locked ? 'state' : 'owner')
      flush(fd, done)
    })
  })
  const result = await policy.recordInbound({ ...event, messageId: 'second' })
  assert.equal(result.revision, 2)
  assert.deepEqual(stages, ['owner', 'state'])
  assert.equal(JSON.parse(fs.readFileSync(stateFile)).scopes[event.scope].revision, 2)
  assert.deepEqual(fs.readdirSync(dir), ['policy.json'])
})

test('queued callers keep file order across instances while a different policy keeps moving', async t => {
  const { stateFile, dir } = temporary(t)
  const a = createDecisionPolicy({ stateFile })
  const b = createDecisionPolicy({ stateFile })
  const other = createDecisionPolicy({ stateFile: path.join(dir, 'other.json') })
  const flush = fs.fsync
  let resume, signal
  const held = new Promise(resolve => { signal = resolve })
  t.mock.method(fs, 'fsync', (fd, done) => {
    if (resume || !fs.existsSync(stateFile + '.lock')) return flush(fd, done)
    resume = () => flush(fd, done)
    signal(true)
  })
  const first = a.recordInbound(event)
  assert.equal(await Promise.race([held, first.then(() => false)]), true)
  const second = b.recordInbound({ ...event, messageId: 'second' })
  const third = a.snapshot(event.scope)
  const fourth = b.recordInbound({ ...event, messageId: 'last' })
  try {
    assert.equal((await other.recordInbound(event)).revision, 1)
    assert.equal(fs.existsSync(stateFile), false)
  } finally { resume() }
  const results = await Promise.all([first, second, third, fourth])
  assert.deepEqual(results.map(r => r.revision), [1, 2, 2, 3])
  assert.equal(results[2].current.messageId, 'second')
  assert.deepEqual((await a.snapshot(event.scope)).seen.map(e => e.messageId), [event.messageId, 'second', 'last'])
  assert.deepEqual(fs.readdirSync(dir).sort(), ['other.json', 'policy.json'])
})

test('failed owner or state flush leaves the previous receipt durable and unblocks the next writer', async t => {
  for (const failAt of [1, 2]) await t.test(String(failAt), async t => {
    const { stateFile, dir } = temporary(t)
    const policy = createDecisionPolicy({ stateFile })
    await policy.recordInbound(event)
    const flush = fs.fsync
    let rejected = false
    const injected = Object.assign(new Error('fixture flush failed'), { code: 'EIO' })
    t.mock.method(fs, 'fsync', (fd, done) => {
      if (!rejected && (failAt === 1 || fs.fstatSync(fd).size > 100)) {
        rejected = true
        return setImmediate(() => done(injected))
      }
      flush(fd, done)
    })
    const failed = policy.recordInbound({ ...event, messageId: 'failed' })
    const next = policy.recordInbound({ ...event, messageId: 'next' })
    const [firstResult, secondResult] = await Promise.allSettled([failed, next])
    assert.equal(firstResult.status, 'rejected')
    assert.equal(firstResult.reason, injected)
    assert.equal(secondResult.status, 'fulfilled')
    assert.equal(secondResult.value.revision, 2)
    assert.deepEqual((await policy.snapshot(event.scope)).seen.map(e => e.messageId), [event.messageId, 'next'])
    assert.deepEqual(fs.readdirSync(dir), ['policy.json'])
  })
})

test('an owner replaced after publication cannot enter even a read-only callback', async t => {
  const { stateFile } = temporary(t)
  const store = createJsonPolicyStorage({ stateFile })
  const lock = stateFile + '.lock', link = fs.linkSync
  const foreign = JSON.stringify({ pid: process.pid, nonce: 'intervening-owner' })
  let entered = false
  t.mock.method(fs, 'linkSync', (from, to) => {
    link(from, to)
    if (to === lock) fs.writeFileSync(to, foreign)
  })
  await assert.rejects(store.transact(() => { entered = true }), /Lost policy lock ownership/)
  assert.equal(entered, false)
  assert.equal(fs.readFileSync(lock, 'utf8'), foreign)
})

test('a changed owner during state flush prevents publication and preserves the foreign lock', async t => {
  const { stateFile, dir } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  await policy.recordInbound(event)
  const prior = fs.readFileSync(stateFile)
  const foreign = JSON.stringify({ pid: process.pid, nonce: 'other-lock' })
  const flush = fs.fsync
  t.mock.method(fs, 'fsync', (fd, done) => flush(fd, error => {
    if (!error && fs.existsSync(stateFile + '.lock')) fs.writeFileSync(stateFile + '.lock', foreign)
    done(error)
  }))
  await assert.rejects(policy.recordInbound({ ...event, messageId: 'next' }), /ownership/)
  assert.deepEqual(fs.readFileSync(stateFile), prior)
  assert.equal(fs.readFileSync(stateFile + '.lock', 'utf8'), foreign)
  assert.deepEqual(fs.readdirSync(dir).sort(), ['policy.json', 'policy.json.lock'])
})

test('pre-send reserve is still synchronous under the lock and failed acknowledgement storage cannot cause replay', async t => {
  const { stateFile, dir } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  const obs = await policy.recordInbound(event)
  const { ticket } = await policy.decide({ scope: event.scope, messageId: event.messageId, expectedRevision: obs.revision, verdict: 'reply' })
  const flush = fs.fsync, sync = fs.fsyncSync
  let synchronous = 0, submitted = 0, yielded = false
  t.mock.method(fs, 'fsyncSync', fd => {
    synchronous++
    queueMicrotask(() => { yielded = true })
    return sync(fd)
  })
  let rejected = false
  t.mock.method(fs, 'fsync', (fd, done) => {
    if (submitted && !rejected && fs.existsSync(stateFile + '.lock')) {
      rejected = true
      return setImmediate(() => done(new Error('fixture receipt flush failed')))
    }
    return flush(fd, done)
  })
  const options = { operationId: 'answer', scope: event.scope }
  const result = await policy.runGuarded(ticket, options, () => {
    assert.equal(synchronous, 1)
    assert.equal(yielded, false)
    assert.equal(JSON.parse(fs.readFileSync(stateFile)).scopes[event.scope].deliveries[0].status, 'reserved')
    assert.equal(JSON.parse(fs.readFileSync(stateFile + '.lock')).pid, process.pid)
    submitted++
  })
  assert.equal(result.reason, 'ack_persistence_failed')
  assert.equal(result.status, 'unknown')
  assert.equal(submitted, 1)
  const afterRestart = createDecisionPolicy({ stateFile })
  assert.equal((await afterRestart.runGuarded(ticket, options, () => assert.fail('no replay'))).status, 'duplicate')
  assert.equal(synchronous, 1)
  assert.deepEqual(fs.readdirSync(dir), ['policy.json'])
})

const peer = n => ({ scope: 'private:' + n, sender: String(n), messageId: 'live-' + n, controlAllowed: false, origin: 'live' })

test('distinct chats may share one save per phase without sharing the answer or the permission', async t => {
  const { stateFile, dir } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  const original = fs.renameSync
  let saves = 0
  t.mock.method(fs, 'renameSync', (source, dest) => {
    if (dest === stateFile) saves++
    return original(source, dest)
  })
  const chats = [event, peer(101), peer(102)]
  const reports = []
  const inputs = await Promise.all(chats.map(e => policy.recordInbound(e, fields => reports.push(fields))))
  assert.equal(saves, 1)
  assert.equal(reports.length, chats.length)
  for (const fields of reports) {
    assert.deepEqual(Object.keys(fields).sort(), ['policy_lock_ms', 'policy_owner_ms', 'policy_prepare_ms', 'policy_queue_ms', 'policy_save_ms'])
    assert.ok(Object.values(fields).every(v => Number.isSafeInteger(v) && v >= 0))
  }
  assert.deepEqual(inputs.map(r => r.scope), chats.map(e => e.scope))
  const snapshots = await Promise.all(chats.map(e => policy.snapshot(e.scope)))
  assert.deepEqual(snapshots.map(r => r.current.messageId), chats.map(e => e.messageId))
  const replies = await Promise.all(chats.map(e => policy.decide({ ...e, expectedRevision: 1, verdict: 'reply' })))
  assert.equal(saves, 2)
  assert.equal(new Set(replies.map(r => r.ticket.id)).size, 3)
  const calls = []
  await Promise.all(replies.map(({ ticket }, i) => policy.runGuarded(ticket,
    { scope: chats[(i+1)%3].scope, operationId: 'wrong' }, () => calls.push('wrong'))))
  assert.equal(saves, 2)
  assert.deepEqual(calls, [])
  await Promise.all(replies.map(({ ticket }, i) => policy.runGuarded(ticket,
    { scope: chats[i].scope, operationId: 'answer' }, () => calls.push(i))))
  assert.deepEqual(calls, [0, 1, 2])
  assert.equal(saves, 8, 'three separate reservations and three acknowledgement commits')
  assert.deepEqual(fs.readdirSync(dir), ['policy.json'])
  assert.doesNotMatch(fs.readFileSync(stateFile, 'utf8'), /policy_.*_ms/)
})

test('a repeated scope, a control change and the batch size bound keep their place in the queue', async t => {
  const { stateFile } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  const original = fs.renameSync
  const versions = []
  t.mock.method(fs, 'renameSync', (source, dest) => {
    original(source, dest)
    if (dest === stateFile) {
      const { scopes } = JSON.parse(fs.readFileSync(dest))
      versions.push([Object.keys(scopes).length, scopes['private:101'].revision, scopes['private:101'].mode])
    }
  })
  const first = { ...peer(101), controlAllowed: true }
  const second = { ...first, messageId: 'again' }
  const [one, muted, next] = await Promise.all([
    policy.recordInbound(first, () => { throw new Error('telemetry unavailable') }),
    policy.decide({ ...first, expectedRevision: 1, verdict: 'silence', controlUpdate: true }),
    policy.recordInbound(second),
    ...Array.from({ length: 8 }, (_, i) => policy.recordInbound(peer(201+i))),
    policy.recordInbound({ ...second, messageId: 'third' }),
    policy.recordInbound({ ...second, messageId: 'fourth' }),
  ])
  assert.equal(one.revision, 1)
  assert.equal(muted.mode, 'silent')
  assert.equal(next.mode, 'silent')
  assert.deepEqual(versions, [[1,1,'open'],[1,1,'silent'],[4,2,'silent'],[8,2,'silent'],[9,3,'silent'],[9,4,'silent']])
  const check = await policy.snapshot(first.scope)
  assert.equal(check.mode, 'silent')
  assert.equal(check.current.messageId, 'fourth')
  assert.equal((await policy.snapshot(peer(201).scope)).mode, 'open')
})

test('a failed chat mutation rolls back its changes before the next independent chat is validated', async t => {
  const { stateFile } = temporary(t)
  let timeCalls = 0
  const policy = createDecisionPolicy({ stateFile, now: () => {
    if (++timeCalls === 4) throw new Error('fixture timestamp unavailable')
    return 100
  } })
  const results = await Promise.allSettled([101,102,103].map(n => policy.recordInbound(peer(n))))
  assert.deepEqual(results.map(r => r.status), ['fulfilled', 'rejected', 'fulfilled'])
  assert.match(results[1].reason.message, /timestamp/)
  assert.equal(await policy.snapshot(peer(102).scope), null)
  assert.equal((await policy.snapshot(peer(103).scope)).revision, 1)
  assert.equal((await policy.snapshot(peer(101).scope)).revision, 1)
})

test('a rejected shared flush accepts no chat and the next fresh admission still works', async t => {
  const { stateFile, dir } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  const flush = fs.fsync
  const broken = new Error('fixture disk full')
  const failure = t.mock.method(fs, 'fsync', (fd, done) => {
    if (fs.existsSync(stateFile + '.lock')) return setImmediate(() => done(broken))
    flush(fd, done)
  })
  const results = await Promise.allSettled([101,102,103].map(n => policy.recordInbound(peer(n))))
  assert.ok(results.every(r => r.status === 'rejected' && r.reason === broken))
  assert.deepEqual(fs.readdirSync(dir), [])
  failure.mock.restore()
  assert.equal((await policy.recordInbound(peer(101))).revision, 1)
})

test('a leaked callback cannot commit later or reopen a saved silence', async t => {
  const { stateFile } = temporary(t)
  const policy = createDecisionPolicy({ stateFile })
  const storage = createJsonPolicyStorage({ stateFile })
  await policy.recordInbound(event)
  let late
  await storage.transact((state, commit) => {
    state.scopes[event.scope].mode = 'silent'
    late = () => { state.scopes[event.scope].mode = 'open'; commit() }
  })
  assert.throws(late, /active storage callback/)
  assert.equal((await policy.snapshot(event.scope)).mode, 'silent')
})
