import assert from 'node:assert/strict'
import vm from 'node:vm'

// Test only. Use the caller's explicit, read-only SDK fixture. Keep the
// installed inbox operations intact and supply a local queue projection.
export function createSdkInbox(raw, state, session, dispatch) {
  const start = raw.indexOf('var ReactLoopInbox = class {')
  const end = raw.indexOf('//#endregion', start)
  assert.ok(start >= 0 && end > start)
  const source = raw.slice(start, end)
  const readsQueues = source.includes('this.readState()')
  let helper = ''
  if (readsQueues) {
    // The 0.3 inbox delegates splices to a shared helper.
    const first = raw.indexOf('function spliceQueue('), close = raw.indexOf('\n}', first)
    assert.ok(first >= 0 && close > first)
    helper = raw.slice(first, close + 2) + '\n'
  }
  const Inbox = vm.runInNewContext(helper + source + '\nReactLoopInbox')
  return new Inbox(readsQueues ? () => ({ queues: state }) : { stateOf: () => state }, session, dispatch)
}
