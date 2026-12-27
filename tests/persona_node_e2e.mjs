// Explicit integration test. Run on Linux with the official v0.26.0 SDK
// and personad. Uses its isolated disposable HOME, never the configured Hub.
import assert from 'node:assert/strict'
import { pathToFileURL } from 'node:url'
import { isAbsolute, join } from 'node:path'
import { viewer, report } from '../scripts/persona_runtime.mjs'

const sdkDir = process.env.PERSONA_SDK_DIR
const personad = process.env.PERSONAD_BIN
assert(process.platform === 'linux' && isAbsolute(sdkDir) && isAbsolute(personad))
const sdk = await import(pathToFileURL(join(sdkDir, 'index.js')))
const { startNode, until } = await import(pathToFileURL(join(sdkDir, 'testing/node-harness.mjs')))
const node = await startNode({ personad })
const reports = []
let brief = null
const runtime = sdk.createRuntime(viewer(sdk, () => reports, () => brief), {
  socketPath:node.runtimeSocket, runtime:'lanya-checks', name:'Lanya', version:'1', retryMs:100,
})
try {
  await runtime.start()
  await until('runtime ready', () => runtime.ready, 10000)
  const at = Date.now()
  reports.push(report({v:1, at, goal:2000, rounds:2,
    tests:[{id:'map', ok:2, failed:0, median:180, p95:200, worst:200}]}))
  await runtime.listNow()
  const sessions = async () => (await node.call('sessions.list')).sessions ?? []
  const find = async () => (await sessions()).find(s => s.source_instance_id === 'lanya-checks')
  const session = await until('validation visible', find, 6000)
  const session_id = session.session_id
  assert.equal(session.source_kind, 'runtime')
  assert.equal(session.title, '电脑实测 · 2/2 通过')
  assert(!session.capabilities?.send && !session.capabilities?.interrupt)
  const page = await node.call('session.items', {session_id, turns:1})
  assert.equal(page.items.length, 1)
  assert.match(page.items[0].text, /OpenSky.*180.*200/u)
  assert.equal(page.items[0].role,'assistant')
  await assert.rejects(node.call('session.send', {session_id, text:'test'}))
  assert.equal((await node.call('session.items', {session_id, turns:1})).items.length, 1)
  reports.pop()
  await runtime.listNow()
  await until('removed validation', async () => !(await find()), 6000)
  brief={v:1, at, done:1, failed:1, active:0, other:0, timed:1, median:233, worst:233}
  await runtime.listNow()
  const work=await until('work snapshot visible', find, 6000)
  const data=await node.call('session.items',{session_id:work.session_id,turns:1})
  assert.match(data.items[0].text, /完成 1.*失败或中断 1/u)
  assert.match(data.items[0].text, /233 毫秒/u)
  assert(!work.capabilities?.send && !work.capabilities?.interrupt)
  await assert.rejects(node.call('session.send', {session_id:work.session_id,text:'test'}))
  brief=null
  await runtime.listNow()
  await until('work snapshot withdrawn',async()=>!(await find()),6000)
  await assert.rejects(node.call('session.items',{session_id:work.session_id,turns:1}))
  console.log('Persona node verified: checks and work snapshots, reading, refusal of writes, removal')
} finally {
  runtime.stop()
  await node.stopAndWait()
}
