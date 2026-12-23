import test from 'node:test'
import assert from 'node:assert/strict'
import { completePromptOrder } from '../plugin/lib/index.js'

test('late memory and expression sections have lossless system message metadata', async () => {
  const names = ['mnemon:strategy', 'mnemon:routing', 'dsh-expression:companion']
  const original = Object.freeze({
    sections: Object.freeze(names.map(name => Object.freeze({ name, text: 'fixture', interpolate: false }))),
    contexts: [], variables: {}
  })
  let calls = 0
  const result = await completePromptOrder(null, null, async () => { calls++; return original })
  assert.equal(calls, 1)
  assert.equal(result.contexts, original.contexts)
  assert.equal(result.variables, original.variables)
  assert.deepEqual(result.sections, original.sections.map((section, i) => ({ ...section, order: 149 + i })))
  const source = result.sections.map(({ name, order }) => ({ name, order }))
  assert.deepEqual(JSON.parse(JSON.stringify(source)), source)
  assert.equal(await completePromptOrder(null, null, async () => result), result)
})

test('keep explicit ordering, unfamiliar contributions and upstream failures intact', async () => {
  const original = { sections: [
    { name: 'mnemon:routing', text: 'custom', order: 0 },
    { name: 'dsh-expression:companion', text: 'custom', order: 450 },
    { name: 'unrelated', text: 'untouched' }
  ] }
  assert.equal(await completePromptOrder(null, null, async () => original), original)
  await assert.rejects(completePromptOrder(null, null, async () => { throw new Error('fixture') }), /fixture/)
})
