/** Exercise the durable control path against a populated synthetic ledger.
 * No bridge connection, real QQ identifiers, or production state is used. */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'
import { createDecisionPolicy } from '../plugin/lib/decision-policy.js'

export async function measure(factory = createDecisionPolicy, trials = 24) {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'lanya-bench-policy-'))
  const stateFile = path.join(directory, 'fixture.json')
  const scope = 'group:301'
  const state = {version:1, scopes:{}}
  for (let n = 301; n <= 309; n++) {
    const seen = [], deliveries = []
    for (let i = 1; i <= 512; i++) {
      seen.push({messageId:'synthetic-' + i, origin:'live', revision:i, at:i})
      deliveries.push({key:(n + '-' + i).padEnd(50,'x'), status:'sent', revision:i, at:i})
    }
    state.scopes['group:' + n] = {mode:'open', revision:512, current:null, seen, deliveries}
  }
  const timings = { intake:[], snapshot:[], review:[], decide:[], permit:[] }
  const sample = async (key, i, call) => {
    const start = performance.now()
    const result = await call()
    if (i >= 0) timings[key].push(performance.now()-start)
    return result
  }
  try {
    fs.writeFileSync(stateFile, JSON.stringify(state), {flag:'wx'})
    const bytes = fs.statSync(stateFile).size
    const store = factory({stateFile})
    for (let i = -3; i < trials; i++) {
      const messageId = 'question-' + i
      const event = {scope, messageId, sender:'101', controlAllowed:false, origin:'live'}
      const received = await sample('intake', i, () => store.recordInbound(event))
      assert.equal(received.accepted, true)
      const view = await sample('snapshot', i, () => store.snapshot(scope))
      assert.equal(view.current.messageId, messageId)
      assert.deepEqual(await sample('review', i, () => store.replyReviewCandidates()), [])
      const answer = await sample('decide', i, () => store.decide({
        scope, messageId, expectedRevision:received.revision, verdict:'reply'
      }))
      assert.equal(answer.accepted, true)
      const permit = await sample('permit', i, () => store.check(answer.ticket, {scope}))
      assert.equal(permit.allowed, true)
    }
    const disk = JSON.parse(fs.readFileSync(stateFile, 'utf8'))
    assert.equal(disk.scopes[scope].revision, 512+trials+3)
    assert.deepEqual(disk.scopes['group:302'], state.scopes['group:302'])
    return {bytes, timings}
  } finally {
    fs.rmSync(directory, {recursive:true,force:true})
  }
}

export function summarize(timings) {
  return Object.fromEntries(Object.entries(timings).map(([k, v]) => {
    const sorted = [...v].sort((a,b) => a-b)
    const at = p => +sorted[Math.ceil(p*sorted.length)-1].toFixed(2)
    return [k, {samples:v.length, median_ms:at(.5), p95_ms:at(.95)}]
  }))
}

if (path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const {bytes, timings} = await measure()
  console.log(JSON.stringify({bytes, times:summarize(timings)}))
}
