// No model code runs in Node. A fresh, offline sandboxed browser receives
// just the selected inputs, after closing even its in-memory asset route.
import {createRequire} from 'node:module'
import {readFileSync,realpathSync,lstatSync,existsSync} from 'node:fs'
import {createHash} from 'node:crypto'
import {join,resolve,extname} from 'node:path'
import {createInterface} from 'node:readline'
import {performance} from 'node:perf_hooks'

const lines = createInterface({input:process.stdin, terminal:false})
const input = lines[Symbol.asyncIterator]()
const say = value => process.stdout.write(JSON.stringify(value)+'\n')
const ORIGIN='https://lab.invalid/'
const CSP="default-src 'none';base-uri 'none';form-action 'none';frame-ancestors 'none';script-src 'self' 'wasm-unsafe-eval';worker-src 'self';connect-src 'self'"
const headers={'Content-Security-Policy':CSP,'X-Content-Type-Options':'nosniff','Cache-Control':'no-store'}
const types={'.wasm':'application/wasm','.mjs':'text/javascript','.json':'application/json'}
function asset(root,name,hash) {
  const file=join(root,name), info=lstatSync(file)
  if(!info.isFile()||info.nlink!==1||info.size>32*1024*1024 ||
     realpathSync.native(file).toLowerCase()!==resolve(file).toLowerCase()) throw Error('bad_asset')
  const body=readFileSync(file)
  if(createHash('sha256').update(body).digest('hex')!==hash) throw Error('bad_asset')
  return body
}

async function evaluate(page,op,data,timeout) {
  return page.evaluate(async ({op,data,timeout})=>{
    if(op==='boot')window.w=new Worker('/worker.mjs',{type:'module'})
    const w=window.w
    return new Promise(resolve=>{
      let done=false
      const end=value=>{
        if(done)return
        done=true
        if(op!=='boot'||value?.ready!==true)w.terminate()
        clearTimeout(timer)
        resolve(value)
      }
      const timer=setTimeout(()=>end({timeout:true}),timeout)
      w.onerror=()=>end({failed:true})
      w.onmessage=({data})=>{
        if(op==='boot')end(data?.ready===true?{ready:true}:{failed:true})
        else if(typeof data?.result==='string'&&data.result.length<4500000)end({result:data.result})
        else end({failed:true})
      }
      w.postMessage(data)
    })
  },{op,data,timeout})
}

let browser, failure='lab_boot_failed'
// Closing the parent pipe revokes a running guest, including a busy CPU loop.
// This gives Playwright time to release only this task's temporary profile.
process.stdin.once('end',()=>{ void browser?.close().catch(()=>{}) })
try {
  const req=JSON.parse((await input.next()).value)
  const base=join(req.root,'driver')
  for (const [name,hash] of Object.entries(req.driver))asset(base,name,hash)
  const {chromium}=createRequire(join(base,'kit.cjs'))('./index.js')
  failure='lab_browser_unavailable'
  const options={headless:true,chromiumSandbox:true,timeout:12000}
  const channels=[...(existsSync(chromium.executablePath())?['chromium']:[]),'msedge','chrome']
  for(const channel of channels){
    try {browser=await chromium.launch({...options,channel});break} catch {}
  }
  if(!browser)throw Error()
  failure='lab_boot_failed'
  const ctx=await browser.newContext({offline:true,acceptDownloads:false,serviceWorkers:'block',permissions:[]})
  let boot=true
  await ctx.route('**/*', async route=>{
    const request=route.request(), url=request.url()
    if(!boot||request.method()!=='GET'||!url.startsWith(ORIGIN))return route.abort()
    const name=url.slice(ORIGIN.length)
    try {
      let body, contentType
      if(name==='index'){
        body='<!doctype html><title>DSH lab</title>';contentType='text/html'
      }else if(name==='worker.mjs'){
        body=req.worker;contentType='text/javascript'
      }else if(Object.hasOwn(req.assets,name)){
        body=asset(req.root,name,req.assets[name]);contentType=types[extname(name)]||'application/octet-stream'
      }else return route.abort()
      return await route.fulfill({status:200,contentType,body,headers})
    }catch{await route.abort().catch(()=>{})}
  })
  const page=await ctx.newPage()
  await page.goto(ORIGIN+'index',{timeout:6000})
  const ready=await evaluate(page,'boot',{packages:req.packages},32000)
  if(!ready.ready)throw Error()
  boot=false
  say({guard:true})
  if((await input.next()).value!=='continue')throw Error()
  const start=performance.now()
  const value=await evaluate(page,'run',req.payload,req.timeout)
  if(value.timeout){failure='experiment_timeout';throw Error()}
  if(!value.result){failure='invalid_lab_result';throw Error()}
  say({result:{output:value.result,seconds:(performance.now()-start)/1000}})
}catch{
  say({error:failure})
}finally{
  await browser?.close().catch(()=>{})
  lines.close()
  process.stdin.destroy()
}
