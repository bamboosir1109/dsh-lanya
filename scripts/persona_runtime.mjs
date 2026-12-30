// An optional, read-only Persona runtime. The SDK and its Unix socket live on
// the node, outside the QQ profile. No launcher, send, MCP or input handler.
import { createConnection, createServer } from 'node:net'
import { constants as C, chmodSync, closeSync, fstatSync, lstatSync, mkdirSync, openSync,
  readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { pathToFileURL } from 'node:url'

const labels = new Map([
  ['map', 'OpenSky 定位'], ['browser', '独立浏览器'], ['files', '文件读写'],
  ['lab', '离线实验'], ['excel', 'Excel 实算'], ['word', 'Word 转 PDF'],
  ['calculator', '计算器实按'], ['workflow', '跨应用报告'], ['persona', 'Persona 连接'],
])
const LIMIT = 4096
const MAX_RUNS = 5
const EARLIEST = Date.UTC(2020,0,1), LATEST = Date.UTC(2100,0,1)
const bounded = (x, max = 600_000) => Number.isSafeInteger(x) && x >= 0 && x <= max
const fields = (x, keys) => x && typeof x === 'object' && !Array.isArray(x)
  && Object.keys(x).sort().join(' ') === keys

// Only counters and millisecond timings can be imported. Drop nothing silently.
export function report(x) {
  if (!fields(x, 'at goal rounds tests v') || x.v !== 1 || !bounded(x.at, LATEST) ||
      x.at < EARLIEST || !bounded(x.goal, 60000) || x.goal < 100 || !bounded(x.rounds, 5) ||
      !x.rounds || !Array.isArray(x.tests) || !x.tests.length || x.tests.length > labels.size) throw Error()
  const seen = new Set()
  const tests = x.tests.map(t => {
    if (!fields(t, 'failed id median ok p95 worst') || !labels.has(t.id) || seen.has(t.id) ||
        !bounded(t.ok, x.rounds) || !bounded(t.failed, x.rounds) || t.ok + t.failed !== x.rounds ||
        ![t.median,t.p95,t.worst].every(n => bounded(n)) || t.median > t.p95 || t.p95 > t.worst ||
        (!t.ok && t.worst !== 0)) throw Error()
    seen.add(t.id)
    return { id:t.id, ok:t.ok, failed:t.failed, median:t.median, p95:t.p95, worst:t.worst }
  })
  return { v:1, at:x.at, rounds:x.rounds, goal:x.goal, tests }
}

function entry(x) {
  const total = x.rounds*x.tests.length
  const passed = x.tests.reduce((n,t) => n+t.ok, 0)
  const title = '电脑实测 · '+passed+'/'+total+' 通过'
  const stamp = new Date(x.at).toISOString()
  const text = ['每项 '+x.rounds+' 轮，单轮目标 '+x.goal+' 毫秒。耗时仅统计成功轮次。',
    ...x.tests.map(t => labels.get(t.id)+'　'+t.ok+'/'+x.rounds+' 通过'+(t.ok
      ? '，中位 '+t.median+' 毫秒，最慢 '+t.worst+' 毫秒'+(t.worst>x.goal?'，有超时样本':'') : '')),
    '仅显示本机主动分享的测试摘要。在本机控制台重新验证。'].join('\n\n')
  return { id:'check-'+x.at, stamp, title, item:{id:'1',seq:1,ts:stamp,role:'assistant',kind:'text',text} }
}

// A work snapshot is intentionally volatile. It has no free-form fields,
// identifiers from QQ or DSH, tool arguments, filenames or per-job times.
export function activity(x) {
  if (!fields(x,'active at done failed median other timed v worst') || x.v!==1 ||
      !bounded(x.at,LATEST) || x.at<EARLIEST) throw Error()
  const {at,active,done,failed,other,timed,median,worst}=x
  const counts=[active,done,failed,other]
  if (!counts.every(n=>bounded(n,8))) throw Error()
  const total=active+done+failed+other
  if (!total || total>8 || !bounded(timed,total) || !bounded(median,86_399_999) ||
      !bounded(worst,86_399_999) || median>worst || (!timed && worst)) throw Error()
  return {v:1,at,active,done,failed,other,timed,median,worst}
}

function workEntry(snapshot) {
  const x=activity(snapshot)
  const stamp=new Date(x.at).toISOString()
  const title='Lanya · 电脑近况'
  const lines=[
    '本机手动分享的最近 '+(x.active+x.done+x.failed+x.other)+' 条任务状态。',
    '完成 '+x.done+'，进行中 '+x.active+'，失败或中断 '+x.failed+'，其他 '+x.other+'。',
    x.timed ? '有耗时记录的 '+x.timed+' 个末次步骤，中位 '+x.median+' 毫秒，最慢 '+x.worst+' 毫秒。' :
      '这批任务还没有可用的步骤耗时。',
    '不计入模型等待和 QQ 传输时间。此条随本机节点停止或撤回而移除。'
  ]
  return {id:'work-'+x.at,stamp,title,item:{id:'1',seq:1,ts:stamp,role:'assistant',kind:'text',text:lines.join('\n\n')}}
}

export function viewer(sdk, reports, current=()=>null) {
  const entries=()=>{
    const rows=reports().map(entry)
    const brief=current()
    if (brief) rows.unshift(workEntry(brief))
    return rows
  }
  const get = id => {
    const item = entries().find(r => r.id===id)
    if (!item) throw new sdk.RpcError('Unknown validation', 'not_found')
    return item
  }
  return {
    async listSessions() {
      return entries().map(r => ({
        session_id:r.id, title:r.title, status:'done', rev:1, updated_at:r.stamp, started_at:r.stamp,
        last_text:r.title, space_id:'lanya-checks', space_name:'Lanya · 电脑工具',
      }))
    },
    async items(params) {
      const r = get(params.session_id)
      return sdk.page([r.item], params, {history:r.id, toSeq:1})
    },
    async item(params) {
      if (params.item_id !== '1') throw new sdk.RpcError('Unknown result','not_found')
      return get(params.session_id).item
    },
    async cursor(id) { get(id); return 1 },
  }
}

export function add(reports, incoming) {
  const clean = report(incoming)
  const same = reports.find(r => r.at===clean.at)
  if (same) {
    if (JSON.stringify(same)!==JSON.stringify(clean)) throw Error()
    return reports
  }
  const next = [clean,...reports].sort((a,b)=>b.at-a.at).slice(0,MAX_RUNS)
  if (!next.includes(clean)) throw Error()
  return next
}

async function limited(stream, max = LIMIT) {
  let size = 0, chunks = []
  for await (const chunk of stream) {
    if ((size+=chunk.length)>max) throw Error()
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}

function local(st) {
  return st.uid===process.getuid() && (st.mode & 0o077)===0
}
function checkedSocket(path) {
  const st = lstatSync(path)
  if (!local(st) || !st.isSocket()) throw Error()
}

function load(file) {
  let fd
  try {
    fd=openSync(file, C.O_RDONLY|C.O_NOFOLLOW|C.O_NONBLOCK)
    const stat=fstatSync(fd)
    if (!local(stat) || !stat.isFile() || stat.nlink!==1 || stat.size>MAX_RUNS*LIMIT) throw Error()
    const all=JSON.parse(readFileSync(fd, 'utf8'))
    if (!Array.isArray(all) || all.length>MAX_RUNS) throw Error()
    return all.map(report)
  } catch (err) {
    if (err.code==='ENOENT') return []
    throw err
  } finally { if (fd!==undefined) closeSync(fd) }
}

function receive(conn) {
  return new Promise((resolve, reject) => {
    let chunks = [], size = 0
    conn.once('error',reject)
    conn.once('close',()=>reject(new Error()))
    conn.on('data',chunk=>{
      if ((size+=chunk.length)>LIMIT) { conn.destroy(); return }
      chunks.push(chunk)
      if (chunk.includes(10)) {
        conn.pause()
        try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))) }
        catch { reject(new Error()) }
      }
    })
  })
}

async function exchange(socket, request) {
  checkedSocket(socket)
  const conn = createConnection(socket)
  conn.setTimeout(3000,()=>conn.destroy(new Error()))
  conn.write(JSON.stringify(request)+'\n')
  return limited(conn, 256)
}

async function serve(directory, socket) {
  const home = join(homedir(),'.persona')
  const peer = join(home,'runtime.sock')
  checkedSocket(peer)
  // Fixed relative path to the official SDK installed on the node.
  const sdk = await import('../integrations/runtime-sdk/index.js')
  const file = join(directory,'reports.json')
  let reports = load(file)
  let brief = null
  const driver = viewer(sdk,()=>reports,()=>brief)
  const runtime = sdk.createRuntime(driver,{
    socketPath:peer, runtime:'lanya-checks', name:'Lanya · 电脑工具', version:'2',
  })
  const online = ()=>runtime.ready && runtime.hubConnected
  const handle = async x => {
    if (x===null) return {online:online(), reports:reports.length}
    if (!online()) throw Error()
    if (fields(x, 'inspect') && x.inspect === true)
      return {online:true,activity:brief?.at ?? 0}
    if (fields(x,'activity previous')) {
      const next = x.activity===null ? null : activity(x.activity)
      if (!bounded(x.previous,LATEST) || x.previous!==(brief?.at ?? 0) ||
          (next && next.at<=x.previous)) throw Error()
      brief=next
      await runtime.listNow()
      if (!online() || brief!==next) throw Error()
      const listed=(await driver.listSessions()).filter(r=>r.session_id.startsWith('work-'))
      if (next) {
        const session_id='work-'+next.at
        if (listed.length!==1 || listed[0].session_id!==session_id ||
            !(await driver.item({session_id,item_id:'1'})).text) throw Error()
      } else if (listed.length) throw Error()
      return {online:true,activity:next?.at ?? 0}
    }
    const next = add(reports,x)
    if (next!==reports) {
      const temp = join(directory,'.'+randomUUID())
      writeFileSync(temp,JSON.stringify(next),{flag:'wx',mode:0o600})
      renameSync(temp,file)
      reports=next
    }
    // listNow is an SDK dispatch, not a read receipt from a paired phone.
    await runtime.listNow()
    if (!online()) throw Error()
    const session_id='check-'+x.at
    const listed=(await driver.listSessions()).some(r=>r.session_id===session_id)
    if (!listed || !(await driver.item({session_id,item_id:'1'})).text) throw Error()
    return {online:true, listed:true, at:x.at}
  }
  const server = createServer(conn => {
    conn.on('error',()=>{})
    conn.setTimeout(3000,()=>conn.destroy())
    receive(conn).then(handle).then(
      result=>conn.end(JSON.stringify(result)),
      ()=>conn.end('{"online":false}'))
  })
  server.maxConnections=4
  try {
    await exchange(socket,null)
    throw Error('already serving')
  } catch (e) {
    if (e.code==='ECONNREFUSED') { checkedSocket(socket); unlinkSync(socket) }
    else if (e.code!=='ENOENT') throw e
  }
  await new Promise((resolve,reject)=>{
    server.once('error',reject)
    server.listen(socket,resolve)
  })
  chmodSync(socket,0o600)
  await runtime.start()
  for (const signal of ['SIGTERM','SIGINT']) process.once(signal,()=>{
    runtime.stop()
    server.close(()=>process.exit(0))
  })
}

async function main() {
  process.umask(0o077)
  const directory=join(homedir(),'.persona','lanya-checks')
  const socket=join(directory,'reports.sock')
  const command=process.argv[2]
  if (process.argv.length!==3 || !['serve','status','publish','inspect','work'].includes(command)) throw Error()
  if (command==='serve') mkdirSync(directory,{recursive:true,mode:0o700})
  const dir=lstatSync(directory)
  if (!dir.isDirectory() || !local(dir)) throw Error()
  if (command==='serve') return serve(directory,socket)
  if (command==='inspect' || command==='work') {
    const body=command==='inspect'?{inspect:true}:await limited(process.stdin)
    if (command==='work' && !fields(body,'activity previous')) throw Error()
    const result=await exchange(socket,body)
    if (!fields(result,'activity online') || result.online!==true || !bounded(result.activity,LATEST)) throw Error()
    console.log(JSON.stringify({online:true,activity:result.activity}))
    return
  }
  const x=command==='publish'?report(await limited(process.stdin)):null
  const response=await exchange(socket,x)
  if (response.online!==true || (x && !(response.listed===true && response.at===x.at))) throw Error()
  console.log(JSON.stringify(x ? {online:true,listed:true,at:x.at} : {online:true}))
}
if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href)
  main().catch(()=>{console.error('Persona validation runtime unavailable');process.exitCode=1})
