import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'

const html = fs.readFileSync(new URL('../panel/phone.html', import.meta.url), 'utf8')
const script = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)][0][1]
const serial = 'emulator-fixture'
const frame = {ok:true, status:'observed', serial, seq:2, shot_id:'a'.repeat(32),
  width:2, height:3, captured_at:1000, age_seconds:0, max_age:30}

class Element {
  constructor() { this.hidden = false; this.disabled = true; this.value = ''; this.textContent = ''; this.handlers = new Map(); this.dataset = {} }
  addEventListener(name, fn) { this.handlers.set(name, fn) }
  removeAttribute(name) { if (name === 'src') this._src = null }
  set src(value) { this._src = value }
  get src() { return this._src }
  getBoundingClientRect() { return {left:10, top:20, width:200, height:300} }
  setPointerCapture() {}
}

async function fixture(initial={ok:false, status:'error', serial, code:'capture_required', error:'Capture a new screenshot'}) {
  const elements = new Map()
  for (const id of ['shot', 'capture', 'refresh', 'placeholder', 'frameInfo', 'status', 'claimWait', 'error', 'serial', 'gesture', 'text', 'package', 'textForm', 'startForm']) {
    elements.set(id, new Element())
  }
  const image = elements.get('shot'); image.hidden = true; image.naturalWidth = 2; image.naturalHeight = 3
  elements.get('gesture').value = 'tap'
  const keys = ['BACK','HOME','APP_SWITCH'].map(key => { const button = new Element(); button.dataset.key = key; return button })
  const buttons = [...keys, new Element(), new Element()]
  const requests = [], intervals = [], timers = new Map()
  let status = initial, post = {ok:false, status:'pending', serial, seq:2}, clock = 1000000
  class FixtureDate extends Date { static now() { return clock } }
  const sandbox = {
    Date:FixtureDate, URLSearchParams, encodeURIComponent, console, AbortController,
    setTimeout(fn, ms) { const key = Symbol(); timers.set(key, {fn, ms}); return key },
    clearTimeout:key => timers.delete(key),
    window:{},
    document:{getElementById:id => elements.get(id), querySelectorAll:selector => selector === '[data-key]' ? keys : buttons},
    setInterval:(fn, ms) => { intervals.push({fn, ms}); return intervals.length },
    fetch:async (url, options) => {
      requests.push({url, options, body:options.body ? JSON.parse(options.body) : null})
      const value = await (url.includes('/job') ? post : status)
      if (value instanceof Error) throw value
      return {ok:!value.httpError, status:value.httpError || 200, json:async () => {
        if (value.bodyError) throw value.bodyError
        return value
      }}
    }
  }
  vm.runInNewContext(script, sandbox)
  const flush = () => new Promise(resolve => setImmediate(resolve))
  await flush()
  return {elements, image, buttons, keys, requests, functions:sandbox.window.__androidPhone, intervals, timers,
    status(value) { status = value }, post(value) { post = value }, advance(ms) { clock += ms },
    load() { assert.equal(typeof image.onload, 'function'); image.onload() }, flush,
    async capture() {
      status = {ok:false, status:'pending', serial, seq:2, code:'pending', error:'queued'}
      await sandbox.window.__androidPhone.submit('shot')
      status = {...frame}; await sandbox.window.__androidPhone.refreshStatus(); this.load()
    }
  }
}

function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

test('job acknowledgement has a longer deadline, status stays short and neither is reissued on timeout', async () => {
  const f = await fixture()
  const ack = deferred(), status = deferred()
  f.post(ack.promise); f.status(status.promise)
  const job = f.functions.submit('shot')
  await f.flush()
  assert.deepEqual([...f.timers.values()].map(t => t.ms), [30000])
  f.advance(15000)
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('capture').disabled, true)
  ack.resolve({ok:false, status:'pending', serial, seq:2})
  await f.flush()
  assert.deepEqual([...f.timers.values()].map(t => t.ms), [10000])
  const reading = f.requests.at(-1)
  assert.match(reading.url, /\/status/)
  const [deadline] = f.timers.values()
  deadline.fn()
  assert.equal(reading.options.signal.aborted, true)
  status.resolve(Object.assign(new Error('timeout'), {name:'AbortError'}))
  await job
  assert.equal(f.timers.size, 0)
  assert.equal(f.requests.filter(r => r.body).length, 1)
  assert.equal(f.image.hidden, true)
  assert.equal(f.elements.get('capture').disabled, true)
  f.status({...frame}); await f.functions.refreshStatus(); f.load()
  assert.equal(f.image.hidden, false)
  assert.equal(f.timers.size, 0)
})

test('body interrupted after response headers keeps status and submission failures distinct', async () => {
  for (const bodyError of [new TypeError('stream lost'), Object.assign(new Error('aborted'), {name:'AbortError'})]) {
    const f = await fixture()
    f.status({bodyError})
    await f.functions.submit('shot')
    assert.match(f.elements.get('status').textContent, /继续等/)
    f.status({...frame}); await f.functions.refreshStatus(); f.load()
    assert.equal(f.image.hidden, false)
    f.post({bodyError})
    await f.functions.submit('key', {key:'BACK'})
    assert.match(f.elements.get('error').textContent, /结果未确认/)
    assert.equal(f.image.hidden, true)
    assert.equal(f.requests.filter(r => r.body?.action === 'key').length, 1)
    assert.equal(f.timers.size, 0)
  }
})

test('polls cannot discard a slow job acknowledgement or bind another queue item', async () => {
  for (const outcome of ['pending', 'observed', 'capture_required']) {
    const f = await fixture()
    const ack = deferred()
    f.post(ack.promise)
    const job = f.functions.submit('shot')
    await f.flush()
    const submitted = f.requests.length
    f.status(outcome === 'observed' ? {...frame, seq:37} :
      {ok:false, serial, seq:2, status:outcome === 'pending' ? 'pending' : 'error', code:outcome})
    f.intervals.find(timer => timer.ms === 1500).fn()
    await f.functions.refreshStatus()
    await f.functions.submit('shot')
    assert.equal(f.requests.length, submitted)
    assert.equal(f.elements.get('capture').disabled, true)
    assert.equal(f.image.hidden, true)
    f.status({...frame})
    ack.resolve({ok:false, status:'pending', serial, seq:2})
    await job
    f.load()
    assert.equal(f.image.hidden, false)
    assert.equal(f.requests.filter(r => r.body).length, 1)
  }
})

test('a slow prior poll cannot hold up or invalidate the new frame', async () => {
  const f = await fixture()
  const old = deferred()
  f.status(old.promise)
  const previous = f.functions.refreshStatus()
  await f.flush()
  f.status({...frame})
  await f.functions.submit('shot')
  f.load()
  old.resolve({ok:false, status:'pending', serial, code:'pending', seq:1})
  await previous
  assert.equal(f.image.hidden, false)
  assert.ok(f.functions.controls())
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a short status outage after a gesture keeps only the acknowledged sequence, with no replay', async () => {
  const f = await fixture()
  await f.capture()
  f.post({ok:false, status:'pending', serial, seq:3})
  f.status(new TypeError('fetch failed'))
  await f.functions.submit('key', {key:'HOME'})
  assert.equal(f.image.hidden, true)
  assert.equal(f.elements.get('capture').disabled, true)
  assert.ok(f.buttons.every(b => b.disabled))
  f.status({...frame, seq:3, shot_id:'b'.repeat(32)})
  await f.functions.refreshStatus()
  f.load()
  assert.ok(f.functions.controls())
  assert.equal(f.requests.filter(r => r.body).length, 2)
})

test('a status outage is bounded and a later cached success cannot silently restore the lost command', async () => {
  const f = await fixture()
  f.status(new TypeError('fetch failed'))
  await f.functions.submit('shot')
  await f.functions.refreshStatus()
  await f.functions.refreshStatus()
  assert.match(f.elements.get('error').textContent, /结果未确认/)
  f.status({...frame})
  await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.equal(f.elements.get('capture').disabled, false)
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('no job receipt means no adoption of another frame and no retry of the command', async () => {
  const f = await fixture()
  f.post(new TypeError('lost acknowledgement'))
  await f.functions.submit('shot')
  f.status({ok:false, status:'pending', serial, seq:2, code:'pending', error:'internal worker note'})
  await f.functions.refreshStatus()
  assert.doesNotMatch(f.elements.get('error').textContent, /internal worker note/)
  f.status({...frame})
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('capture').disabled, false)
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(b => b.disabled))
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a different pending sequence ends the current wait without authorizing a later result', async () => {
  const f = await fixture()
  f.status({ok:false, status:'pending', serial, seq:5, code:'pending', error:'internal worker note'})
  await f.functions.submit('shot')
  assert.equal(f.elements.get('capture').disabled, true)
  assert.doesNotMatch(f.elements.get('error').textContent, /internal worker note/)
  f.status({...frame})
  await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a delayed status reply consumes the remaining frame lifetime instead of granting a fresh window', async () => {
  const f = await fixture()
  const late = deferred()
  f.status(late.promise)
  const job = f.functions.submit('shot')
  await f.flush()
  f.advance(2500)
  late.resolve({...frame, age_seconds:29})
  await job
  assert.equal(f.image.hidden, true)
  assert.ok(!f.image.onload)
  assert.ok(f.buttons.every(b => b.disabled))
  assert.match(f.elements.get('error').textContent, /过期/)
  assert.equal(f.elements.get('capture').disabled, false)
})

test('screen expiry, a changed frame and offline devices have distinct labels without losing recovery', async () => {
  const f = await fixture()
  await f.capture()
  f.advance(30001)
  f.intervals.find(timer => timer.ms === 250).fn()
  assert.match(f.elements.get('placeholder').textContent, /过期/)
  assert.doesNotMatch(f.elements.get('placeholder').textContent, /离线|失败/)
  f.status({ok:false, status:'error', serial, seq:2, code:'stale_view'})
  await f.functions.refreshStatus()
  assert.match(f.elements.get('placeholder').textContent, /失效|更新|过期/)
  assert.doesNotMatch(f.elements.get('placeholder').textContent, /离线/)
  assert.equal(f.elements.get('capture').disabled, false)
  f.status({ok:false, status:'offline', serial, code:'device_offline'})
  await f.functions.refreshStatus()
  assert.match(f.elements.get('placeholder').textContent, /未连接/)
  assert.equal(f.elements.get('capture').disabled, false)
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a real device error during a confirmed job is final even after an intermittent read failure', async () => {
  const f = await fixture()
  f.status(new TypeError('temporary'))
  await f.functions.submit('shot')
  f.status({ok:false, status:'offline', serial, seq:2, code:'worker_offline'})
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('capture').disabled, true)
  assert.match(f.elements.get('error').textContent, /设备服务未在线/)
  f.status({...frame})
  await f.functions.refreshStatus()
  assert.ok(f.image.hidden)
  assert.ok(f.buttons.every(b => b.disabled))
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a finished prior poll cannot release the newer pending status read', async () => {
  const f = await fixture()
  const old = deferred(), live = deferred()
  f.status(old.promise)
  const slow = f.functions.refreshStatus()
  await f.flush()
  f.status(live.promise)
  const job = f.functions.submit('shot')
  await f.flush()
  old.resolve({ok:false, status:'offline', serial, code:'worker_offline'})
  await slow
  const count = f.requests.length
  f.intervals.find(t => t.ms === 1500).fn()
  await f.flush()
  assert.equal(f.requests.length, count)
  live.resolve({...frame})
  await job
  f.load()
  assert.ok(f.functions.controls())
})

test('polling an unchanged image cannot extend its original lifetime', async () => {
  const f = await fixture()
  await f.capture()
  f.advance(28000)
  f.status({...frame})
  await f.functions.refreshStatus()
  assert.ok(f.functions.controls())
  f.advance(2001)
  await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.equal(f.functions.controls(), false)
  assert.equal(f.requests.filter(r => r.body).length, 1)
})

test('a busy queue during submit keeps commands off until it clears', async () => {
  const f = await fixture()
  f.post({httpError:409, status:'error', serial, code:'busy', error:'internal queue note'})
  await f.functions.submit('shot')
  assert.match(f.elements.get('error').textContent, /设备忙/)
  assert.equal(f.elements.get('capture').disabled, true)
  f.status({ok:false, status:'pending', serial, seq:1, code:'pending'})
  await f.functions.refreshStatus()
  await f.functions.submit('shot')
  assert.equal(f.requests.filter(r => r.body).length, 1)
  f.status({...frame, seq:1})
  await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.equal(f.elements.get('capture').disabled, false)
  assert.equal(f.elements.get('error').hidden, true)
})

test('known terminal queue and image failures allow a fresh observation, never another action', async () => {
  for (const code of ['request_timeout','request_expired','view_changed','queue_failed','bad_png',
    'bad_dimensions','capture_failed','action_failed','bad_job']) {
    const failed = {ok:false, status:'error', serial, seq:2, code, error:'internal device note'}
    const f = await fixture(failed)
    assert.equal(f.elements.get('capture').disabled, false, code)
    assert.doesNotMatch(f.elements.get('error').textContent, /internal device note/)
    assert.ok(f.buttons.every(b => b.disabled))
    f.status({...failed, claim_wait:{present:true}})
    await f.functions.refreshStatus()
    await f.functions.submit('shot')
    assert.equal(f.requests.filter(r => r.body).length, 0)
    f.status(failed)
    await f.functions.refreshStatus()
    f.post({ok:false, status:'pending', serial, seq:3})
    f.status({...frame, seq:3})
    await f.functions.submit('shot')
    assert.deepEqual(f.requests.filter(r => r.body).map(r => r.body), [{action:'shot', serial}])
    assert.ok(f.buttons.every(b => b.disabled))
    f.load()
    assert.ok(f.functions.controls())
  }
})

test('invalid state, configuration, identity or access errors never permit manual recovery via a shot', async () => {
  for (const code of ['invalid_state','configuration','wrong_serial','android_operator_private_screen','unknown','constructor']) {
    const f = await fixture({ok:false, status:'error', serial, code})
    await f.functions.submit('shot')
    assert.ok(f.buttons.every(b => b.disabled))
    assert.equal(f.elements.get('capture').disabled, true)
    assert.equal(f.requests.filter(r => r.body).length, 0)
  }
})

test('phone contains one real image surface and no synthetic apps or device indicators', () => {
  new vm.Script(script)
  assert.match(html, /<img id="shot"/)
  assert.doesNotMatch(html, /localStorage|Math\.random|canvas|snBest|openChat|APPS|qq\/send|qq\/message|[●]{2,}|70%/)
  assert.match(html, /data-needs-view disabled/)
  assert.match(html, /\/api\/android\//)
})

test('opening page never displays cached successful results or automatically operates a device', async () => {
  const f = await fixture({...frame, seq:99})
  assert.equal(f.elements.get('serial').value, serial)
  assert.equal(f.image.hidden, true)
  assert.equal(f.image.src, undefined)
  assert.ok(f.buttons.every(button => button.disabled))
  assert.equal(f.requests.filter(request => request.options.method === 'POST').length, 0)
  assert.match(f.elements.get('status').textContent, /获取新的设备画面/)
})

test('offline response explains the unavailable worker and blocks capture and device actions', async () => {
  const f = await fixture({ok:false, status:'offline', serial, code:'worker_offline', error:'fixture worker offline'})
  assert.equal(f.image.hidden, true)
  assert.match(f.elements.get('error').textContent, /设备服务未在线/)
  assert.equal(f.elements.get('capture').disabled, true)
  assert.ok(f.buttons.every(button => button.disabled))
  await f.functions.submit('key', {key:'HOME'})
  await f.functions.submit('shot')
  assert.equal(f.requests.filter(request => request.options.method === 'POST').length, 0)
})

test('a fresh status permits capture again only after the worker is available and no claim is pending', async () => {
  const f = await fixture({ok:false, status:'offline', serial, code:'worker_offline'})
  assert.equal(f.elements.get('capture').disabled, true)
  f.status({ok:false, status:'error', serial, code:'capture_required'})
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('capture').disabled, false)
  assert.equal(f.elements.get('error').hidden, true)
  assert.equal(f.elements.get('error').textContent, '')
  f.status({ok:false, status:'pending', serial, seq:99, code:'pending', claim_wait:{present:true}})
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('capture').disabled, true)
  await f.functions.submit('shot')
  assert.equal(f.requests.filter(request => request.body).length, 0)
})

test('a live worker can request a new screenshot after its Android device disconnects', async () => {
  const f = await fixture({ok:false, status:'offline', serial, code:'offline'})
  assert.match(f.elements.get('error').textContent, /重新截取屏幕/)
  assert.equal(f.elements.get('capture').disabled, false)
  assert.ok(f.buttons.every(button => button.disabled))
  f.post({ok:false, status:'pending', serial, seq:3})
  f.status({ok:false, status:'pending', serial, seq:3, code:'pending'})
  await f.functions.submit('shot')
  assert.deepEqual(f.requests.filter(request => request.body).map(request => request.body), [{action:'shot', serial}])
})

test('verified expired or invalid screenshots allow an explicit fresh capture while device actions stay disabled', async () => {
  for (const code of ['stale_view','invalid_frame']) {
    const f = await fixture(); await f.capture()
    const before = f.requests.filter(request => request.body).length
    f.status({ok:false, status:'error', serial, seq:2, code})
    await f.functions.refreshStatus()
    assert.equal(f.elements.get('capture').disabled, false)
    assert.equal(f.image.hidden, true)
    assert.ok(f.buttons.every(button => button.disabled))
    assert.equal(f.requests.filter(request => request.body).length, before)
    f.post({ok:false, status:'pending', serial, seq:3})
    f.status({ok:false, status:'pending', serial, seq:3, code:'pending'})
    await f.functions.submit('shot')
    const jobs = f.requests.filter(request => request.body)
    assert.equal(jobs.length, before + 1)
    assert.equal(jobs.at(-1).body.action, 'shot')
  }
})

test('pending is not success; actions enable only after matching screenshot actually loads', async () => {
  const f = await fixture()
  f.status({ok:false, status:'pending', serial, seq:2, code:'pending'})
  await f.functions.submit('shot')
  const job = f.requests.find(request => request.body)
  assert.deepEqual(job.body, {action:'shot', serial})
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(button => button.disabled))
  f.status({...frame}); await f.functions.refreshStatus()
  assert.match(f.image.src, /serial=emulator-fixture&shot_id=a{32}$/)
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(button => button.disabled))
  f.load()
  assert.equal(f.image.hidden, false)
  assert.ok(f.buttons.every(button => !button.disabled))
  assert.match(f.elements.get('status').textContent, /真实截图/)
})

test('fresh and old claims show read-only unknown-result diagnostics without replay or enabling actions', async () => {
  for (const age of [2, 86400]) {
    const f = await fixture()
    f.status({ok:false, status:'pending', serial, seq:2, code:'pending', claim_wait:{
      present:true, count:1, age_seconds:age, detail:'waiting', result:'unknown'}})
    await f.functions.submit('shot')
    const before = f.requests.filter(request => request.body).length
    assert.equal(f.elements.get('claimWait').hidden, false)
    assert.match(f.elements.get('claimWait').textContent, new RegExp('等待 ' + age + ' 秒'))
    assert.match(f.elements.get('claimWait').textContent, /仍有操作结果未确认.*先核对设备状态/)
    assert.doesNotMatch(f.elements.get('claimWait').textContent, /claim|worker|处理中|已停止|自动重试/)
    assert.equal(f.elements.get('capture').disabled, true)
    assert.ok(f.buttons.every(button => button.disabled))
    assert.equal(f.image.hidden, true)
    f.intervals.find(timer => timer.ms === 1500).fn(); await f.flush()
    await f.functions.submit('key', {key:'HOME'})
    await f.functions.submit('shot')
    assert.equal(f.requests.filter(request => request.body).length, before)
  }
})

test('unverifiable claim age is explicit and its diagnostics clear after queue completion', async () => {
  const f = await fixture({ok:false, status:'offline', serial, code:'worker_offline', error:'offline',
    claim_wait:{present:true, count:1, age_seconds:null, detail:'clock_anomaly', result:'unknown'}})
  assert.match(f.elements.get('claimWait').textContent, /等待时长暂无法确认/)
  assert.match(f.elements.get('claimWait').textContent, /仍有操作结果未确认/)
  assert.match(f.elements.get('error').textContent, /设备服务未在线/)
  assert.ok(f.buttons.every(button => button.disabled))
  f.status({ok:false, status:'error', serial, code:'capture_required', claim_wait:null})
  await f.functions.refreshStatus()
  assert.equal(f.elements.get('claimWait').hidden, true)
  assert.equal(f.elements.get('claimWait').textContent, '')
  assert.ok(f.buttons.every(button => button.disabled))
})

test('an action carries the displayed serial and shot id and immediately removes the old image', async () => {
  const f = await fixture(); await f.capture()
  f.post({ok:false, status:'pending', serial, seq:3})
  f.status({ok:false, status:'pending', serial, seq:3, code:'pending'})
  await f.functions.submit('key', {key:'HOME'})
  const jobs = f.requests.filter(request => request.body)
  assert.deepEqual(jobs[1].body, {key:'HOME', action:'key', serial, expected_shot_id:frame.shot_id})
  assert.equal(f.image.hidden, true)
  assert.equal(f.image.src, null)
  assert.ok(f.buttons.every(button => button.disabled))
  assert.match(f.elements.get('status').textContent, /等待/)
})

test('a failed action stays visible and later cached status cannot resurrect its old image', async () => {
  const f = await fixture(); await f.capture()
  f.post({httpError:409, ok:false, status:'error', serial, code:'stale_view', error:'fixture action refused'})
  await f.functions.submit('key', {key:'BACK'})
  assert.equal(f.elements.get('error').textContent, 'fixture action refused')
  assert.equal(f.image.hidden, true)
  f.status({...frame}); await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(button => button.disabled))
  assert.equal(f.elements.get('error').textContent, 'fixture action refused')
  const count = f.requests.filter(request => request.body).length
  await f.functions.submit('tap', {x:0, y:0})
  assert.equal(f.requests.filter(request => request.body).length, count)
})

test('old image load callbacks cannot restore a frame after a newer failure', async () => {
  const f = await fixture()
  f.status({ok:false, status:'pending', serial, seq:2}); await f.functions.submit('shot')
  f.status({...frame}); await f.functions.refreshStatus()
  const lateLoad = f.image.onload
  f.status(new Error('fixture status unavailable')); await f.functions.refreshStatus()
  lateLoad()
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(button => button.disabled))
  assert.equal(f.elements.get('error').textContent, 'fixture status unavailable')
})

test('expired frames and wrong serial responses fail closed without old-frame operations', async () => {
  const f = await fixture(); await f.capture()
  f.advance(30001)
  f.intervals.find(timer => timer.ms === 250).fn()
  assert.equal(f.image.hidden, true)
  assert.ok(f.buttons.every(button => button.disabled))
  assert.match(f.elements.get('error').textContent, /过期/)
  f.status({...frame, serial:'another-device'}); await f.functions.refreshStatus()
  assert.equal(f.image.hidden, true)
  assert.match(f.elements.get('error').textContent, /serial/)
})

test('screenshot coordinates map to real pixels and gestures stay within worker protocol', async () => {
  const f = await fixture(); await f.capture()
  f.post({ok:false, status:'pending', serial, seq:3}); f.status({ok:false, status:'pending', serial, seq:3})
  f.elements.get('gesture').value = 'swipe'
  f.image.handlers.get('pointerdown')({button:0, clientX:11, clientY:21, pointerId:1, preventDefault(){}})
  f.image.handlers.get('pointerup')({clientX:160, clientY:270, pointerId:1})
  await f.flush()
  const job = f.requests.filter(request => request.body).at(-1).body
  assert.deepEqual(job, {action:'swipe', serial, expected_shot_id:frame.shot_id, x1:0, y1:0, x2:1, y2:2, ms:300})
})
