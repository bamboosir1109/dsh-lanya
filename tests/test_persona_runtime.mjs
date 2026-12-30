import assert from 'node:assert/strict'
import { test } from 'node:test'
import { activity, add, report, viewer } from '../scripts/persona_runtime.mjs'

const entry = (at=Date.now()) => ({
  v:1, at, goal:1000, rounds:2,
  tests:[{id:'excel', ok:2, failed:0, median:100, p95:150, worst:150},
         {id:'persona', ok:0, failed:2, median:0, p95:0, worst:0}],
})

test('accepts only bounded measurements, never arbitrary text or targets', () => {
  const r=entry()
  assert.deepEqual(report(r),r)
  const chain={...r,tests:[{...r.tests[0],id:'workflow'}]}
  assert.deepEqual(report(chain),chain)
  assert.throws(()=>report({...r,tests:[{...chain.tests[0],steps:[20,30,50]}]}))
  for (const change of [{note:'test'}, {v:0}, {at:Date.now()/1000}, {rounds:6}, {goal:0},
                         {goal:false}, {tests:[r.tests[0],r.tests[0]]}, {tests:[]}, {tests:null}])
    assert.throws(()=>report({...r,...change}))
  for (const change of [{id:'send'}, {id:'constructor'}, {at:0}, {text:'test'}, {cwd:'test'},
      {failed:2}, {ok:-1}, {median:151}, {p95:190}, {worst:700000}, {median:NaN},
      {ok:0,failed:2}, {ok:true}, {median:0.2}])
    assert.throws(()=>report({...r,tests:[{...r.tests[0],...change}]}))
})

test('work snapshot has only totals, can be replaced and withdrawn without erasing checks', async () => {
  const at=Date.now()
  const valid={v:1,at,done:2,failed:0,other:1,active:0,timed:2,median:101,worst:150}
  assert.deepEqual(activity(valid),valid)
  for (const diff of [{v:2},{at:1},{active:true},{active:7},{timed:4},{timed:0},{median:151},
      {worst:86400000},{job:'private'},{note:'private'},{at:-1},{other:-1},{active:0.2}])
    assert.throws(()=>activity({...valid,...diff}))
  const sdk={page:items=>({items}),RpcError:class extends Error{}}
  let brief=valid
  const driver=viewer(sdk,()=>[entry(at)],()=>brief)
  const [row,check]=await driver.listSessions()
  assert.equal(row.session_id,'work-'+at)
  assert.equal(check.session_id,'check-'+at)
  assert.match((await driver.items(row)).items[0].text,/完成 2.*其他 1/u)
  brief={...valid,at:at+1}
  await assert.rejects(driver.cursor(row.session_id))
  assert.equal((await driver.listSessions()).length,2)
  brief=null
  assert.deepEqual(await driver.listSessions(),[check])
  await assert.rejects(driver.items(row))
})

test('deduplicate a lost acknowledgment and reject a conflicting summary', () => {
  const first=entry()
  const rows=add([],first)
  assert.equal(add(rows,first), rows)
  assert.throws(()=>add(rows,{...first,goal:2000}))
  let recent=rows
  for(let i=1;i<=6;i++)recent=add(recent,entry(first.at+i))
  assert.equal(recent.length,5)
  assert.deepEqual(recent.map(r=>r.at-first.at),[6,5,4,3,2])
  assert.throws(()=>add(recent,first))
  assert.equal(rows.length,1)
})

test('read only, no model, message, approval or desktop operation endpoint', async () => {
  const r=entry()
  let reports=[r]
  const sdk={page:(items,_,meta)=>({items,...meta}),RpcError:class extends Error{}}
  const driver=viewer(sdk,()=>reports)
  assert.deepEqual(Object.keys(driver).sort(),['cursor','item','items','listSessions'])
  const [row]=await driver.listSessions()
  const {session_id}=row
  const page=await driver.items({session_id})
  assert.equal(page.items.length,1)
  assert.equal(await driver.cursor(session_id),1)
  assert.equal(page.history,session_id)
  const item=await driver.item({session_id,item_id:'1'})
  assert.deepEqual(item,page.items[0])
  assert.match(item.text,/Excel.*100.*150/u)
  assert.match(item.text,/Persona.*0\/2/u)
  assert.match(row.title,/2\/4/u)
  assert.doesNotMatch(item.text,/中位 0 毫秒/u)
  assert.equal(row.status,'done')
  assert.equal(row.cwd,undefined)
  await assert.rejects(driver.item({session_id,item_id:'2'}))
  await assert.rejects(driver.items({session_id:'different'}))
  reports=[]
  await assert.rejects(driver.cursor(session_id))
  assert.deepEqual(await driver.listSessions(),[])
})
