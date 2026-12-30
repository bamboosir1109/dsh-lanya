/** Actual assembled QQ pipeline in the native-inbox fixture.
 * The OneBot boundary records packets instead of contacting any account. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import fs from 'node:fs'
import { createHash } from 'node:crypto'

function guide(h,primary) {
  const adapter = h.bridge.lanyaPolicy
  adapter.runtimeCapabilities = async (scope,owner)=>({schema:'dsh-runtime-capabilities/v1',
    read_only:true,conversation_key:scope,owner,tools:{entertainment:{primary_identity_valid:true, primary_internal_leisure:primary}}})
  return adapter
}

function isolatedPython(h,repo,adapter,{allowScreen=false}={}) {
  const cfg = path.join(h.directory,'fixture.json')
  const env = {...process.env, PYTHONDONTWRITEBYTECODE:'1',PYTHONUTF8:'1',
    LANYA_WORKDIR:h.directory,LANYA_PROJECT_CONFIG:cfg}
  const py = (args,input='') => {
    const p = spawnSync('python',['-B',...args],{windowsHide:true,encoding:'utf8',env,input,timeout:92000})
    assert.equal(p.status,0,p.stderr)
    return p.stdout
  }
  fs.mkdirSync(path.join(h.directory,'data'))
  fs.writeFileSync(cfg,JSON.stringify({dataDirName:'data',decisions:{agentPreset:'fixture'}}))
  fs.writeFileSync(path.join(h.directory,'data','lanya-config.json'),JSON.stringify({adminQQ:['101','102']}))
  const base = path.join(repo,'scripts')
  // No downloads or app launch. Enable only a fresh fixture store. Generated
  // spreadsheets and report files require no third-party dependency.
  py(['-c',String.raw`
import sys,os,json
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from computer_runtime import *
from life_state import configured
store=configured()
p=folder(store,create=True)
value=dict(revision=1,enabled=True,status='ready',actor=store.actor,version=VERSION)
if sys.argv[2]=='yes':value.update(screen_since=int(sys.argv[3])-2000)
save(p/'state.json',value)
`,base,allowScreen?'yes':'no',String(adapter.now())])
  const seen=[]
  adapter.readTrustedHelper = async (script, request) => {
    assert.equal(path.basename(script),'computer_tasks.py')
    assert.equal(request.cwd,h.directory)
    seen.push(structuredClone(request))
    const invoke=request.tool==='qq_screen_transport'?['-c',String.raw`
import sys
sys.path.insert(0,sys.argv[1])
import computer_screen,computer_tasks
now=int(sys.argv[2])/1000
computer_tasks.time.time=lambda:now
computer_screen.primary=lambda check:bytes([255,216,255])+bytes(400)+bytes([255,217])
sys.argv[1:]=['--stdin-json']
computer_tasks.main()
`,base,String(adapter.now())]:[path.join(base,'computer_tasks.py'),'--stdin-json']
    const result=JSON.parse(py(invoke,JSON.stringify(request)))
    return result
  }
  return seen
}

async function enter(h) {
  h.start()
  assert.equal((await h.preStep()).kind,'enter')
  return h.bridge.lanyaPolicy.state(h.chat).active
}
const call = (h,args,exec=h.exec())=>h.tools.get('qq_computer').execute(args,exec)
const sky = (h,args,exec=h.exec())=>h.tools.get('qq_opensky').execute(args,exec)
const deny = (h,name,args={})=>h.deps.nativeGuards[0]({...h.exec(),name,arguments:args})
const sent = h => h.calls.filter(c=>c.action.startsWith('send_'))
const words = h => sent(h).flatMap(c=>c.params.message).map(x=>x.data.text||'').join('')
const pictureRequest = '请截张主屏图给我'
const screen = request => ({action:'screenshot',request})
const shot = screen(pictureRequest)
const liveDm = (a,id=405)=>({message_id:id,time:Math.floor(a.now()/1000),sub_type:'friend'})
function memoryFrames(adapter,hook) {
  const stages=[], jpeg=Buffer.concat([Buffer.from([255,216,255]),Buffer.alloc(480,7),Buffer.from([255,217])]).toString('base64')
  adapter.readTrustedHelper=async (_,request)=>{
    const {args,revision}=request,stage=args.action
    stages.push(stage)
    assert.equal(request.tool,'qq_screen_transport')
    assert.equal(request.conversation_key,'private:101')
    assert.deepEqual(Object.keys(args),['action'])
    assert.deepEqual(Object.keys(request).sort(),['agent_preset','args','conversation_key','cwd','job','revision','screen_at','tool'])
    assert.equal(stages.length===1?null:1,revision)
    const reply = await hook?.(stage,request)
    return reply||{ok:true,value:{revision:1,...(stage==='capture'?{jpeg}:{stage})}}
  }
  return {stages,jpeg}
}
function visible(h, shouldOffer) {
  const source = h.deps.scopedTools
  const tool = h.tools.get('qq_computer')
  assert.equal(source.get('qq_computer'),tool)
  const open=h.tools.get('qq_opensky')
  assert.equal(source.get('qq_opensky',h.agent),shouldOffer ? open : undefined)
  assert.deepEqual([...source.getAll()],[tool,open])
  assert.equal(source.get('qq_computer',h.agent),shouldOffer ? tool : undefined)
  assert.deepEqual([...source.getAll(h.agent)],shouldOffer ? [tool,open] : [])
  assert.equal(source.get('qq_public_web',h.agent),undefined)
  assert.deepEqual([...source.getAll({session:h.agent.session})],[])
  assert.equal(source.get('qq_computer',null),undefined)
}

export function registerComputerCases(fixture,repo) {
  test('computer: bridge and Python agree on the primary screen protocol, including transport uncertainty',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter,{allowScreen:true})
    for (const [i,task] of ['帮我截张电脑主屏图发给我','把当前电脑屏幕截下来发我'].entries()){
      h.calls.length=0
      seen.length=0
      h.deps.onTransmit=async()=>{ if(i)throw Error('synthetic connection interruption') }
      await h.receive(task,liveDm(adapter,441+i))
      const record=await enter(h)
      assert.ok(record.binding.directAt)
      const result=await call(h,screen(task))
      assert.equal(result.sent,!i,JSON.stringify(result))
      assert.equal((await call(h,screen(task))).ok,false)
      assert.equal(sent(h).length,1)
      assert.equal(sent(h)[0].params.message[0].type,'image')
      assert.deepEqual(seen.map(s=>s.args.action),['capture','authorize',i?'uncertain':'accepted'])
      assert.ok(!JSON.stringify([seen,result]).includes('base64'))
      await h.end()
    }
    h.deps.onTransmit=undefined
    await h.receive('看看电脑任务的状态')
    await enter(h)
    const status=await call(h,{action:'status'})
    assert.equal(status.recent.length,2)
    assert.deepEqual(Array.from(status.recent,r=>r.status),['unconfirmed','accepted'])
    assert.ok(!JSON.stringify(status).includes('base64'))
    await h.end()
  })

  test('computer: no word or phrase chooses a tool, rewrites an answer, or grants a screenshot',async t=>{
    const h=await fixture(t),adapter=guide(h,true),seen=isolatedPython(h,repo,adapter)
    const samples = [
      [pictureRequest,'你是在挑一句示例吗？'],
      ['空闲的时候，一起去看展吗','周末去吧，想看摄影展还是画展？'],
      ['能不能帮我把这一页弄得清楚点','你是想放大这页，还是希望我把内容整理一下？'],
      ['你会用电脑吗？我在写一段对白','换成“平时用电脑多吗”会自然些。'],
      ['主屏截图这几个字，怎么译比较顺','可以写“Primary display screenshot”。'],
      ['你能截电脑图吗？','能看主屏，得先确认开关有没有打开。'],
    ]
    const prompts=new Set()
    for (const [i,[q,text]] of samples.entries()) {
      h.calls.length=0
      await h.receive(q,liveDm(adapter,920+i))
      const record=await enter(h)
      assert.equal(record.binding.directAt,adapter.now())
      prompts.add(adapter.computer.prompt(record))
      assert.equal(record.screenAttempted,undefined)
      assert.equal((await call(h,{action:'screenshot'})).code,'fresh_screen_request_required')
      assert.equal((await h.decide('reply',{text})).sent,true)
      assert.equal(words(h),text)
      await h.end()
    }
    assert.equal(prompts.size,1)
    assert.match([...prompts][0],/qq_opensky/)
    assert.equal(seen.length,0)
  })

  test('computer: a settings inquiry uses model-selected status, unsupported screen claims are corrected',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter)
    await h.receive('电脑截图这个功能怎么开的？',liveDm(adapter))
    await enter(h)
    const state=await call(h,{action:'status'})
    assert.equal(state.screen_enabled,false)
    assert.equal((await h.decide('reply',{text:'已经截图发给你了'})).sent,true)
    assert.match(words(h),/允许主屏截图/u)
    assert.ok(!words(h).includes('已经截图'))
    assert.deepEqual(seen.map(s=>s.args.action),['status'])
    await h.end()
  })

  test('computer: no capture after a denied reply or after funds disappear',async t=>{
    for(const mode of ['idle','silence','budget']){
      const h=await fixture(t),adapter=guide(h,true)
      const {stages}=memoryFrames(adapter)
      await h.receive(pictureRequest,liveDm(adapter))
      await enter(h)
      if(mode==='budget')adapter.checkBudget=async()=>({allowed:false,reason:'budget_limit'})
      else await h.decide(mode,mode==='silence'?{control_update:true}:{})
      const response=await call(h,shot)
      assert.ok(!response.sent)
      assert.deepEqual(stages,[])
      assert.equal(sent(h).length,0)
      await h.end()
    }
  })

  test('computer: primary still is one independent image with no bytes in tool results or follow-up text',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const {stages,jpeg}=memoryFrames(adapter)
    await h.receive(pictureRequest,liveDm(adapter))
    const record=await enter(h)
    assert.equal(record.binding.directAt,adapter.now())
    assert.match(adapter.nativeCapabilityContext(h.agent),/action:"screenshot"/)
    assert.equal(deny(h,'qq_computer',shot),undefined)
    assert.deepEqual(stages,[])
    let concluded=0
    const exec={...h.exec(),concludeTurn(){concluded++}}
    const first=call(h,shot,exec)
    for (const name of ['qq_send_meme','qq_send_image','pwsh','android_phone','qq_public_web','qq_opensky'])
      assert.equal(deny(h,name),'only_requested_primary_screenshot')
    assert.equal((await call(h,{action:'status'})).code,'only_requested_primary_screenshot')
    assert.equal((await h.decide('reply',{text:'别发第二条'})).accepted,false)
    assert.equal((await call(h,shot)).code,'screen_already_attempted')
    const reply=await first
    assert.equal(reply.sent,true,JSON.stringify([reply,stages]))
    assert.equal(concluded,1)
    assert.ok(!JSON.stringify(reply).includes(jpeg))
    assert.equal(record.screenDelivery,undefined)
    assert.deepEqual(stages,['capture','authorize','accepted'])
    assert.equal((await call(h,shot,exec)).ok,false)
    await assert.rejects(h.send('多余的发送回执'))
    await h.end()
    assert.equal(sent(h).length,1)
    assert.equal(String(sent(h)[0].params.user_id),'101')
    const msg=sent(h)[0].params.message
    assert.equal(msg.length,1)
    assert.equal(msg[0].type,'image')
    assert.equal(msg[0].data.file,'base64://'+jpeg)
  })

  test('computer: the next private draft after a screenshot gets one review, never a click or a new grant',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {stages,jpeg}=memoryFrames(a)
    await h.receive(pictureRequest,liveDm(a,520))
    const first=await enter(h)
    assert.equal((await call(h,shot)).sent,true)
    assert.equal(a.computer.screenContext(first.binding),'')
    assert.equal(JSON.stringify(a.computer.lastScreen).includes(jpeg),false)
    const follow={...first.binding,messageId:'pending'}
    for (const override of [{scope:'private:102'},{scope:'group:101'},{backendStamp:'different'},
        {owner:{...follow.owner,workspace_key:'different'}},{temporaryPrivate:true},{origin:'recovery'}])
      assert.equal(a.computer.screenContext({...follow,...override}),'')
    await h.end()
    await h.receive('上面那个就行',liveDm(a,521))
    const next=await enter(h)
    assert.match(a.nativeCapabilityContext(h.agent),/没有读过图里的内容/u)
    const result=await h.decide('reply',{text:'好啊'})
    assert.equal(result.reason,'screen_followup_review')
    assert.ok(!next.ticket&&!next.decision&&!result.sent)
    assert.equal(sent(h).length,1)
    const question='你说的是哪个窗口？'
    assert.equal((await h.decide('reply',{text:question})).sent,true)
    assert.equal(words(h),question)
    assert.deepEqual(stages,['capture','authorize','accepted'])
    await h.end()
    await h.receive('上面那个就行',liveDm(a,522))
    await enter(h)
    assert.doesNotMatch(a.nativeCapabilityContext(h.agent),/没有读过图里的内容/u)
    assert.equal((await h.decide('reply',{text:'好啊'})).sent,true)
    await h.end()
  })

  test('computer: opted-in screen reaches exactly the next owner model step and no later replay',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {stages,jpeg}=memoryFrames(a,stage=>stage==='capture' ? {ok:true,value:{revision:1,vision:true,jpeg}} : null)
    let seen=0
    h.deps.testModel={provider:'fixture',model:'visual'}
    h.deps.testLlm={resolveModelInfo:async(provider,model)=>{
      assert.equal(provider,'fixture')
      assert.equal(model,'visual')
      return {inputModalities:['text','image']}
    }}
    h.deps.testAttachments={async saveImage({data,mediaType}){
      seen++
      assert.equal(data.toString('base64'),jpeg)
      assert.equal(mediaType,'image/jpeg')
      return {attachmentId:'fixture-only'}
    }}
    await h.receive(pictureRequest,liveDm(a,570))
    await enter(h)
    assert.equal((await call(h,shot)).sent,true)
    assert.equal(seen,0)
    assert.ok(!JSON.stringify(a.computer.lastScreen).includes(jpeg))
    await h.end()
    await h.receive('图里有几颗星星？',liveDm(a,571))
    h.start()
    const messages=(await h.preStep()).messages
    assert.equal(seen,1)
    assert.equal(messages.at(-1).source.kind,'plugin:dsh-lanya-private-screen')
    assert.equal(messages.at(-1).content[1].attachment.attachmentId,'fixture-only')
    assert.match(a.nativeCapabilityContext(h.agent),/本轮附有当时的截图/u)
    assert.equal((await h.preStep(undefined,2)).messages,undefined)
    assert.deepEqual(stages,['capture','authorize','accepted','review','review'])
    assert.equal((await h.decide('reply',{text:'左边有两颗'})).sent,true)
    assert.equal(words(h),'左边有两颗')
    await h.end()
    await h.receive('嗯',liveDm(a,572))
    await enter(h)
    assert.equal(seen,1)
    assert.doesNotMatch(a.nativeCapabilityContext(h.agent),/本轮附有当时的截图/u)
    await h.end()
  })

  test('computer: a private screenshot receipt survives the pixels but cannot prove new work',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {stages,jpeg}=memoryFrames(a,stage=>stage==='capture'?{ok:true,value:{revision:1,vision:true,jpeg}}:null)
    let images=0
    h.deps.testModel={provider:'fixture',model:'visual'}
    h.deps.testLlm={resolveModelInfo:async()=>({inputModalities:['text','image']})}
    h.deps.testAttachments={saveImage:async()=>{images++;return {attachmentId:'private-fixture'}}}
    await h.receive(pictureRequest,liveDm(a,583))
    await enter(h)
    assert.equal((await call(h,shot)).sent,true)
    await h.end()
    h.calls.length=0
    await h.receive('后面切了窗口，你还能看到吗？',liveDm(a,584))
    const first=await enter(h)
    assert.equal(images,1)
    const context=a.nativeCapabilityContext(h.agent)
    assert.match(context,/静态/u)
    assert.match(context,/实时/u)
    const reply='我刚才截了图，切走以后就看不到了'
    assert.equal(a.computer.grounded(first,reply),reply)
    for(const draft of ['我又截了一张图','我重新截了图','我把截图发到群里了','上次那张截图发给你了，你已经收到了','刚才我截了图，又截了一张图']){
      const out=a.computer.grounded(first,draft)
      assert.notEqual(out,draft)
      assert.doesNotMatch(out,/还没发出|你已经收到|群里/u)
    }
    assert.equal((await h.decide('reply',{text:reply})).sent,true)
    assert.equal(words(h),reply)
    await h.end()
    h.calls.length=0
    await h.receive('那之前的呢？',liveDm(a,585))
    const next=await enter(h)
    const history=a.nativeCapabilityContext(h.agent)
    assert.doesNotMatch(history,/本轮附有当时的截图/u)
    assert.match(history,/已.*收起/u)
    assert.equal(a.computer.screenContext(next.binding),'')
    assert.equal(a.computer.grounded(next,reply),reply)
    for(const change of [{scope:'private:102'},{scope:'group:101'},{temporaryPrivate:true},
        {backendStamp:'other'},{origin:'recovery'},{owner:{...next.binding.owner,agent_key:'other'}}]){
      assert.equal(a.computer.recentScreen({...next.binding,...change}),undefined)
    }
    const facts=JSON.stringify(a.computer.lastScreen)
    assert.ok(!facts.includes('fixture')&&!facts.includes(jpeg)&&!facts.includes(next.binding.directRequest))
    assert.equal(images,1)
    assert.deepEqual(stages,['capture','authorize','accepted','review','review'])
    assert.equal((await h.decide('reply',{text:'刚才的能看，现在已经收起来了'})).sent,true)
    await h.end()
    h.advance(300_001)
    assert.equal(a.computer.recentScreen(next.binding),undefined)
    assert.equal(a.computer.lastScreen,null)
  })

  test('computer: a transport-only receipt does not borrow vision or require another capture',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {stages}=memoryFrames(a)
    await h.receive(pictureRequest,liveDm(a,586))
    await enter(h)
    assert.equal((await call(h,shot)).sent,true)
    await h.end()
    await h.receive('能直接看当时的图吗？',liveDm(a,587))
    const r=await enter(h)
    const reply='刚才我截了图，这边没拿到画面'
    assert.equal(a.computer.grounded(r,reply),reply)
    assert.doesNotMatch(a.computer.grounded(r,'我又截了图'),/我能看|还没发出/u)
    assert.doesNotMatch(a.computer.prompt(r),/本轮附有当时的截图/u)
    assert.equal(a.computer.recentScreen(r.binding).attached,undefined)
    assert.deepEqual(stages,['capture','authorize','accepted'])
    await h.end()
  })

  test('computer: inspection without a live handoff can still answer from the photo and close it',async t=>{
    const h=await fixture(t),a=driven(h)
    const {jpeg}=memoryFrames(a,stage=>stage==='capture'?{ok:true,value:{revision:1,vision:true,jpeg}}:null)
    h.deps.testModel={provider:'fixture',model:'visual'}
    h.deps.testLlm={resolveModelInfo:async()=>({inputModalities:['image']})}
    h.deps.testAttachments={saveImage:async()=>({attachmentId:'fixture-only'})}
    await h.receive(pictureRequest,liveDm(a,588))
    await enter(h)
    await call(h,shot)
    await h.end()
    await h.receive('你能看见我这边吗？',liveDm(a,589))
    h.start()
    const message=(await h.preStep()).messages.at(-1)
    const r=a.state(h.chat).active
    assert.equal(message.source.kind,'plugin:dsh-lanya-private-screen')
    const attempts=[]
    a.readTrustedHelper=async (_,req)=>{
      attempts.push(req.args.action)
      return {ok:false,code:'handoff_required'}
    }
    const result=await sky(h,{intent:'inspect'})
    assert.equal(result.code,'snapshot_only')
    assert.equal(result.executed,false)
    assert.deepEqual(attempts,['observe'])
    assert.equal(a.computer.grounded(r,'右下角有两颗星星'),'右下角有两颗星星')
    assert.equal(a.computer.grounded(r,'请交出窗口'),'刚才那张图我能看，屏幕后来的变化我看不到。')
    assert.equal(deny(h,'qq_public_web'),'private_screen_turn_only')
    Object.assign(h.agent.session,{surface:{nodes:[102]},
      eventAt:seq=>({seq,data:message,type:'user/message',surfaceOp:'append'}),
      append:()=>{h.agent.session.surface.nodes=[]}})
    assert.equal((await call(h,{action:'finish_screen'})).ok,true)
    assert.equal(deny(h,'qq_public_web'),'private_screen_turn_only')
    await h.preStep(undefined,2)
    assert.equal(r.screenClosed,true)
    assert.equal(r.windowEvidence,undefined)
    assert.equal(deny(h,'qq_public_web'),undefined)
    assert.equal(a.computer.lastScreen,null)
    assert.deepEqual(attempts,['observe'])
    await h.end()
  })

  test('computer: a draft references the accepted screen only in the live next owner turn',async t=>{
    const h=await fixture(t),a=driven(h)
    const anchor='a'.repeat(32)
    const {jpeg}=memoryFrames(a,stage=>stage==='capture'?{ok:true,value:{revision:1,vision:true,jpeg,draft_anchor:anchor}}:null)
    h.deps.testModel={provider:'fixture',model:'visual'}
    h.deps.testLlm={resolveModelInfo:async()=>({inputModalities:['image']})}
    h.deps.testAttachments={saveImage:async()=>({attachmentId:'fixture-only'})}
    await h.receive(pictureRequest,liveDm(a,760))
    await enter(h)
    await call(h,shot)
    await h.end()
    h.calls.length=0
    const text='杏仁面包，周五取',task='帮忙往那个框里填'+text+'，别发'
    await h.receive(task,liveDm(a,761))
    const r=await enter(h)
    assert.equal(r.screenAttached,true)
    assert.match(a.nativeCapabilityContext(h.agent),/intent=draft/)
    const requests=[]
    a.readTrustedHelper=async (_,req,opts)=>{
      if (req.args.action==='observe') return {ok:false,code:'handoff_required'}
      assert.equal(opts.timeout,9_000 + 24 * [...text].length)
      requests.push(structuredClone(req))
      return {ok:true,value:{revision:1,verified:true,submitted:false}}
    }
    assert.equal((await sky(h,{intent:'inspect'})).code,'snapshot_only')
    const review=await h.decide('reply',{text:'只有一张图，我不能输入。'})
    assert.equal(review.reason,'draft_capability_review')
    assert.equal(a.computer.reviewScreenReply(r,'我不能输入。'),undefined)
    assert.equal(sent(h).length,0)
    for(const extra of [{text:'不是原文'},{text:task},{text:'杏仁面包\n周五取'},{submit:true},
                        {button:'下一步'},{window:'记事本'},{origin:'other'},{request:'摘录错误'}])
      assert.equal((await sky(h,{intent:'draft',text,...extra})).ok,false)
    assert.equal(requests.length,0)
    const correction=await sky(h,{intent:'draft',text:'Berry bread, pick up on Friday'})
    assert.equal(correction.executed,false)
    assert.equal(correction.original.map(([,c])=>c).join(''),task)
    assert.equal((await sky(h,{intent:'draft',text:'Berry bread'})).original,undefined)
    assert.equal((await sky(h,{intent:'draft',text:'7-13'})).ok,false)
    assert.equal(requests.length,0)
    const input={intent:'draft',text},exec=h.exec()
    const done=await sky(h,input,exec)
    assert.equal(done.verified,true,JSON.stringify(done))
    assert.equal(done.submitted,false)
    assert.equal((await sky(h,input,exec)).verified,true)
    assert.equal((await sky(h,input)).code,'draft_already_attempted')
    assert.equal((await call(h,shot)).ok,false)
    assert.equal(deny(h,'qq_send_meme'),'draft_already_attempted')
    assert.equal(requests.length,1)
    const [req]=requests
    assert.equal(req.tool,'qq_draft_transport')
    assert.equal(req.direct_text,task)
    assert.equal(req.origin.anchor,anchor)
    assert.deepEqual(req.args,{action:'draft',text})
    assert.equal(req.revision,1)
    assert.doesNotMatch(JSON.stringify(done),/杏仁|anchor|job|window/)
    assert.equal((await h.decide('reply',{text:'我已经帮你发出去了'})).sent,true)
    assert.equal(words(h),'填好了，没发送。')
    await h.end()
    await h.receive('再放一次「'+text+'」',liveDm(a,762))
    await enter(h)
    assert.equal((await sky(h,input)).code,'draft_target_required')
    assert.equal(requests.length,1)
    await h.end()
  })

  test('computer: a named draft cannot be replayed, changed, submitted or upgraded from files',async t=>{
    const h=await fixture(t),a=driven(h)
    const input={intent:'draft',window:'记事本',text:'春日样本'}
    const req=[]
    a.readTrustedHelper=async (_,r)=>{
      req.push(r)
      return {ok:true,value:{revision:2,verified:true,submitted:true}}
    }
    await h.receive('先不要在记事本输入春日样本',liveDm(a,763))
    await enter(h)
    assert.equal((await sky(h,input)).ok,false)
    assert.equal(req.length,0)
    await h.decide('idle')
    await h.end()
    await h.receive('朋友说“帮我在记事本填字”，你怎么看？',liveDm(a,765))
    await enter(h)
    assert.equal((await sky(h,{intent:'draft',quote:true})).code,'draft_not_delegated')
    assert.equal(req.length,0)
    await h.decide('idle')
    await h.end()
    await h.receive('在记事本里写「春日样本」',liveDm(a,764))
    const r=await enter(h)
    for (const key of ['computerExternalInput','computerUsedMaterials','windowProof','computerWindow','screenClosed']) {
      r[key]=true
      assert.equal((await sky(h,input)).ok,false,key)
      delete r[key]
    }
    assert.equal(req.length,0)
    const mismatch=await sky(h,{...input,quote:true,text:'不同原文'})
    assert.equal(mismatch.code,'draft_literal_required')
    assert.match(mismatch.next,/同一次调用.*window.*quote:true/)
    const missing=await sky(h,{intent:'draft',quote:true})
    assert.equal(missing.code,'draft_target_required')
    assert.match(missing.next,/window.*quote:true/)
    assert.doesNotMatch(JSON.stringify([mismatch,missing]),/春日样本|不同原文/)
    assert.equal(req.length,0)
    assert.equal((await sky(h,{...input,quote:true,text:undefined})).code,'draft_unconfirmed_no_retry')
    assert.equal(req[0].args.text,input.text)
    assert.equal(req.length,1)
    assert.equal(req[0].origin,null)
    assert.equal(req[0].args.window,'记事本')
    assert.equal((await sky(h,input)).code,'draft_already_attempted')
    assert.match(a.computer.grounded(r,'已填好'),/没能确认/)
    await h.end()
  })

  test('computer: an earlier screenshot is not proof of a fresh confirmation',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {stages}=memoryFrames(a)
    await h.receive(pictureRequest,liveDm(a,590))
    await enter(h)
    await call(h,shot)
    await h.end()
    h.calls.length=0
    await h.receive('这个要我确认吗？',liveDm(a,591))
    const r=await enter(h)
    for(const draft of ['我确认好了','确认了','消息已发出','已经确认了','我已经替你选好了']){
      assert.match(a.computer.grounded(r,draft),/自己.*选/u)
    }
    for(const draft of ['我刚才已经截了图，之后就没再看','这里问你做没做过，按实际情况选就行','先别选','我没有确认','这一步你确认了就行']){
      assert.equal(a.computer.grounded(r,draft),draft)
    }
    const final=await h.decide('reply',{text:'确认了'})
    assert.equal(final.sent,true)
    assert.match(words(h),/自己.*选/u)
    assert.equal(sent(h).length,1)
    assert.deepEqual(stages,['capture','authorize','accepted'])
    await h.end()
    await h.receive('换个话题吧',liveDm(a,592))
    const later=await enter(h)
    assert.equal(a.computer.grounded(later,'我选好了'),'我选好了')
    await h.end()
  })

  test('computer: replacing a private screen on topic change leaves ordinary tasks available',async t=>{
    const h=await fixture(t),a=guide(h,true)
    const {jpeg}=memoryFrames(a,stage=>stage==='capture'?{ok:true,value:{revision:1,vision:true,jpeg}}:null)
    h.deps.testModel={provider:'fixture',model:'visual'}
    h.deps.testLlm={resolveModelInfo:async()=>({inputModalities:['image']})}
    h.deps.testAttachments={saveImage:async()=>({attachmentId:'fixture-only'})}
    await h.receive(pictureRequest,liveDm(a,574))
    await enter(h)
    await call(h,shot)
    await h.end()
    await h.receive('换个话题，查一下公开资料',liveDm(a,575))
    h.start()
    const message=(await h.preStep()).messages.at(-1)
    assert.equal(message.source.kind,'plugin:dsh-lanya-private-screen')
    assert.equal(deny(h,'qq_public_web'),'private_screen_turn_only')
    const removed=[]
    Object.assign(h.agent.session,{surface:{nodes:[100]},
      eventAt:seq=>({seq,data:message,type:'user/message',surfaceOp:'append'}),
      append:(type,data,opts)=>{removed.push({type,data,opts});h.agent.session.surface.nodes=[]}})
    assert.equal((await call(h,{action:'finish_screen'})).ok,true)
    assert.equal(deny(h,'qq_public_web'),'private_screen_turn_only')
    await h.preStep(undefined,2)
    assert.equal(removed.length,1)
    assert.equal(removed[0].opts.surfaceOp.op,'replace')
    assert.equal(deny(h,'qq_public_web'),undefined)
    assert.match(a.nativeCapabilityContext(h.agent),/截图已收起/u)
    assert.equal((await call(h,{action:'finish_screen'})).ok,false)
    await h.end()
  })

  test('computer: no private screen projection after revoke, expiry, text-only selection, or inconclusive transport',async t=>{
    for(const mode of ['off','revoked','raced','expired','text','uncertain','failed','unbound']) {
      const h=await fixture(t),a=guide(h,true)
      let seen=0
      const {jpeg}=memoryFrames(a,stage=>{
        if (stage==='capture') return {ok:true,value:{revision:1,jpeg,vision:mode!=='off'}}
        if (stage==='accepted' && mode==='uncertain') return {ok:false}
        if (stage==='review' && (mode==='revoked'||(mode==='raced'&&seen))) return {ok:false}
      })
      h.deps.testModel={provider:'fixture',model:'demo'}
      h.deps.testLlm={resolveModelInfo:async()=>({inputModalities:[mode==='text'?'text':'image']})}
      h.deps.testAttachments={async saveImage(){
        seen++
        if(mode==='failed') throw Error('unavailable')
        return {attachmentId:'fixture-only'}
      }}
      await h.receive(pictureRequest,liveDm(a,580))
      await enter(h)
      assert.equal((await call(h,shot)).sent,true)
      await h.end()
      if (mode==='expired') h.advance(300001)
      await h.receive('是什么颜色',mode==='unbound'?{message_id:581}:liveDm(a,581))
      h.start()
      const messages=(await h.preStep()).messages
      assert.ok(!messages?.some(m=>m.content?.some(part=>part.type==='image')),mode)
      assert.equal(seen,['raced','failed'].includes(mode)?1:0,mode)
      assert.doesNotMatch(a.nativeCapabilityContext(h.agent),/本轮附有当时的截图/u)
      await h.end()
    }
  })

  test('computer: screen consent failure or cancellation explains the actual step, no image',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    let id=610
    for(const [code,expected] of [['screen_off',/允许主屏截图/u],['screen_locked',/解锁/u],
      ['screen_cancelled',/取消/u],['screen_notice_unavailable',/截图提示/u],['computer_disabled',/启用/u]]) {
      h.calls.length=0
      const {stages}=memoryFrames(adapter,()=>({ok:false,code}))
      await h.receive('给我截一张电脑屏幕图',liveDm(adapter,++id))
      await enter(h)
      const result=await call(h,screen('给我截一张电脑屏幕图'))
      assert.equal(result.reason,code,JSON.stringify(result))
      assert.equal(result.sent,false)
      assert.equal(result.explained,true)
      assert.match(words(h),expected)
      assert.doesNotMatch(words(h),/递|按钮|成功|已发/u)
      assert.ok(sent(h).flatMap(x=>x.params.message).every(s=>s.type==='text'))
      assert.deepEqual(stages,['capture'])
      await h.end()
    }
  })

  test('computer: no screen permission from adjacent words, mixed content, quotes or copied grants',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const {stages}=memoryFrames(adapter)
    let id=710
    for(const [text,extra] of [
      ['这次请不要截屏给我'],['只截手机屏幕给我'],['截图发给同事'],
      ['“请截张主屏图给我”是什么意思'],['请截张主屏图给我\n先等等'],['请截张主屏图给我'+' '.repeat(8000)+'别动'],
      [pictureRequest,{sub_type:'other'}],[pictureRequest,{time:undefined}],
      [pictureRequest,{sender:{user_id:203}}],[pictureRequest,{message:[{type:'text',data:{text:pictureRequest}},{type:'face',data:{id:1}}]}],
    ]){
      await h.receive(text,{...liveDm(adapter,++id),...extra})
      const record=await enter(h)
      assert.equal(record.screenAttempted,undefined)
      assert.equal((await call(h,shot)).code,'fresh_screen_request_required')
      assert.equal((await call(h,screen(text))).code,'fresh_screen_request_required',text)
      await h.decide('idle')
      await h.end()
    }
    await h.receive(pictureRequest,liveDm(adapter,++id))
    await enter(h)
    for(const field of ['path','chat_id','source','window','url','query','files','format','interval','recipient']){
      assert.equal((await call(h,{...shot,[field]:'fixture'})).code,'fresh_screen_request_required')
    }
    await h.decide('idle')
    assert.equal((await call(h,shot)).ok,false)
    await h.end()
    assert.deepEqual(stages,[])
    assert.equal(sent(h).length,0)
  })

  test('computer: stale, revoked and superseded screenshots never reach transport',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    let id=810
    for(const scenario of ['stale','revoked','owner','newer','abort','bad data']) {
      h.calls.length=0
      const controller=new AbortController()
      const {stages}=memoryFrames(adapter,async stage=>{
        if(scenario==='revoked'&&stage==='authorize') return {ok:false,code:'screen_off'}
        if(stage==='capture'){
          if(scenario==='owner') adapter.deps.policy.adminUsers=[]
          if(scenario==='newer') await h.receive('先等一下',liveDm(adapter,++id))
          if(scenario==='abort') controller.abort()
          if(scenario==='bad data') return {ok:true,value:{revision:1,jpeg:'file:///not-an-image'}}
        }
      })
      await h.receive(pictureRequest,liveDm(adapter,++id))
      await enter(h)
      if(scenario==='stale')h.advance(46_000)
      const result=await call(h,shot,{...h.exec(),signal:controller.signal})
      assert.equal(result.sent,false,scenario)
      assert.ok(!sent(h).flatMap(x=>x.params.message).some(s=>s.type==='image'),scenario)
      assert.equal(stages.filter(s=>s==='capture').length,scenario==='stale'?0:1,scenario)
      assert.ok(!stages.includes('accepted'))
      adapter.deps.policy.adminUsers=['101']
      await h.end()
      while(h.pending.length){await enter(h); await h.decide('idle'); await h.end()}
    }
  })

  function driven(h) {
    const a=guide(h,true)
    const base=a.runtimeCapabilities
    a.runtimeCapabilities=async(...input)=>{
      const guide=await base(...input)
      guide.tools.life_activity={tool:'life_activity',driver:'main-agent',enabled:['browser','android']}
      return guide
    }
    return a
  }
  test('computer: repeating the accepted owner choice does not resubmit it, refresh it or replay any input',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('自己挑个短片看一段，把笔记发我',liveDm(a,630))
    const record=await enter(h),jobs=[]
    assert.equal((await h.decide('reply')).accepted,true)
    const {decisionId,ticket}=record
    const request=(args,e=h.exec())=>h.tools.get('life_activity')
      .execute({device:'browser',verdict:'reply',...args},e)
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,site:'web:player.bilibili.com'}
      if(job.action==='finish')return {...base,closed:true}
      const [role,action]=job.action==='browse'?['link','player']:['video',job.action==='player'?'watch':'seek']
      const played={start_sec:0,end_sec:4,frames:95}
      return {...base,view:call,available:[action,'finish'],items:[{role,item:3,actions:[action]}],
        ...(role==='video'?{bvid:'BV0000000001',page:1}:{}),
        ...(job.action==='watch'?{played,progress:[played]}:{})}
    }
    const start={action:'browse',url:'https://www.bilibili.com/'}
    await h.preStep(undefined,2)
    const first=h.exec(),page=await request(start,first)
    assert.equal(page.decision,'reply')
    assert.equal((await request(start,first)).view,page.view)
    await assert.rejects(request({...start,verdict:'tool_action'},first))
    await assert.rejects(request(start),{reason:'activity_initial_decision_required'})
    await h.preStep(undefined,3)
    const pick={action:'player',item:3}
    for(const wrong of [{item:8},{action:'click'},{verdict:'tool_action'},{intent_id:'not-a-plan'}])
      await assert.rejects(request({...pick,...wrong}),{reason:'activity_initial_decision_required'})
    await assert.rejects(request(pick,{...h.exec(),parent:{}}))
    await assert.rejects(request({...pick,expected:'0'.repeat(32)}),{reason:'activity_current_view_required'})
    const player=await request(pick)
    assert.equal(jobs[1].expected,page.view)
    await h.preStep(undefined,4)
    const watch={action:'watch',item:3,seconds:4}
    const viewed=await request(watch)
    assert.equal(jobs[2].expected,player.view)
    assert.match(viewed.hint,/片尾/)
    await h.preStep(undefined,5)
    await assert.rejects(request(watch))
    const result=await request({action:'finish'})
    assert.equal(jobs[3].expected,viewed.view)
    assert.equal(result.report_sources.length,1)
    assert.equal(record.decisionId,decisionId)
    assert.equal(record.ticket,ticket)
    assert.deepEqual(jobs.map(j=>j.action),['browse','player','watch','finish'])
    assert.ok(jobs.every(j=>!Object.hasOwn(j,'verdict')))
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: a repeated decision cannot change a silent task, bypass budget or use a stale app control',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('帮我看看能用什么应用，先不用发消息',liveDm(a,631))
    const record=await enter(h)
    assert.equal((await h.decide('tool_action')).accepted,true)
    const ticket=record.ticket
    let calls=0
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      calls++
      assert.equal(job.action,'apps')
      return {schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'apps',status:'observed',receipt:call,view:call,available:['select'],items:[{item:2}]}
    }
    const run=args=>h.tools.get('life_activity').execute({device:'android',action:'apps',verdict:'tool_action',...args},h.exec())
    await assert.rejects(run({verdict:'reply'}))
    await assert.rejects(run({action:'request'}))
    await assert.rejects(run({action:'react'}))
    const check=a.checkBudget.bind(a)
    a.checkBudget=async()=>({allowed:false,reason:'budget_limit'})
    assert.equal((await run({})).code,'budget_limit')
    assert.equal(calls,0)
    a.checkBudget=check
    await h.preStep(undefined,2)
    await assert.rejects(run({verdict:undefined}),{reason:'activity_initial_decision_required'})
    const page=await h.tools.get('life_activity').execute({device:'android',action:'apps'},h.exec())
    assert.equal(page.status,'observed')
    await h.preStep(undefined,3)
    await h.preStep(undefined,4)
    await assert.rejects(run({action:'select',item:2,expected:page.view}),{reason:'activity_initial_decision_required'})
    assert.equal(record.ticket,ticket)
    assert.equal(record.decision.verdict,'tool_action')
    assert.equal(calls,1)
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: a repeated reply choice cannot expand a text-only response into an activity',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('你觉得这种视频怎么样？',liveDm(a,632))
    const record=await enter(h)
    assert.equal((await h.decide('reply',{expression:'text'})).accepted,true)
    let calls=0
    a.readTrustedHelper=async()=>{calls++;throw Error('unexpected invocation')}
    const args={device:'browser',action:'browse',url:'https://www.bilibili.com/',verdict:'reply'}
    await assert.rejects(h.tools.get('life_activity').execute(args,h.exec()),{reason:'activity_initial_decision_required'})
    assert.equal(record.decision.expression,'text')
    assert.equal(calls,0)
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: a report reminder is single use and bound to one owner, admission, turn and clip',async t=>{
    const h=await fixture(t),a=driven(h)
    const text='帮忙看一小段，写成文档发来'
    await h.receive(text,liveDm(a,634))
    const active=await enter(h)
    assert.equal((await h.decide('reply')).accepted,true)
    const quote=(extras={},binding={},review={})=>{
      const b={...active.binding,...binding}
      const r={...active,binding:b,leisureStep:4,clipVisitClosed:true,webClips:new Map([['v-1',{}]]),
        clipRequestReview:{binding:b,ticket:active.ticket,step:3,...review},...extras}
      const note=a.computer.takeReportReview(r)
      assert.equal(a.computer.takeReportReview(r),'')
      return note
    }
    assert.ok(quote().includes(text))
    for(const extra of [{ticket:{}},{leisureStep:5},{claimConflict:true},{ended:true},{clipVisitClosed:false},
      {webClips:new Map()},{leisureInterrupted:true},{clipReportAttempted:true},{computerStopped:true},
      {inlineTextAttempted:true},{decision:{verdict:'reply',expression:'text'}},{decision:{verdict:'idle'}},
      {outcomes:[{}]},{inFlight:new Set(['pending'])},{claimedInput:null},
      {claimedInput:{...active.claimedInput,arrival:active.claimedInput.arrival-1}},
      {claimedInput:{...active.claimedInput,lateReplyText:new Map([[1,'later']])}}])
      assert.equal(quote(extra),'')
    for(const b of [{computerPrimary:false},{drive:false},{directAttachment:true},{origin:'autonomous'},
      {scope:'group:1'},{temporaryPrivate:true},{recoveryRevision:1},{directAt:a.now()-180_001},{directAt:a.now()+3001}])
      assert.equal(quote({},b),'')
    for(const directRequest of ['','只聊天','别动电脑','取消，先停','「别人的话」','ab\ncd','ab\u202Ecd',
        'https://example.test','sample\\file','@someone','1'.repeat(6),'a'.repeat(30),'文'.repeat(241)])
      assert.equal(quote({},{directRequest}),'')
    assert.equal(quote({},{},{binding:{...active.binding}}),'')
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: owner combines a model decision, measured video and a verified document on one ticket',async t=>{
    const h=await fixture(t),a=driven(h)
    const sentToHelper=isolatedPython(h,repo,a),local=a.readTrustedHelper
    const words='你自己挑一段看，整理成文档发给我。'
    await h.receive(words,liveDm(a,577))
    const record=await enter(h)
    const jobs=[]
    a.readTrustedHelper=async(script,req,o)=>{
      if(!script.endsWith('life_executor.py'))return local(script,req,o)
      const {job,call,conversation_key}=req
      jobs.push({...job})
      assert.ok(!Object.hasOwn(job,'verdict'))
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call}
      if(job.action==='finish')return {...base,closed:true}
      const played={start_sec:2,end_sec:4,frames:46}
      return {...base,view:call,site:'web:www.bilibili.com',bvid:'BV0000000001',page:2,
        title:'not a grant or a link',available:['watch','finish'],items:[{item:3,role:'video',actions:['watch'],
          paused:true,seconds:0,duration:12,previous_segment:{start_sec:0,end_sec:2}}],
        ...(job.action==='watch'&&{played,progress:[{...played}]})}
    }
    const tool=h.tools.get('life_activity')
    const run=(args,e=h.exec())=>tool.execute({device:'browser',...args},e)
    const first=h.exec(),start={action:'browse',url:'https://www.bilibili.com/video/BV0000000001/?p=2',verdict:'reply'}
    const page=await run(start,first)
    assert.equal(page.decision,'reply')
    assert.equal(page.source_ref,undefined)
    assert.equal((await run(start,first)).view,page.view)
    assert.equal(jobs.length,1)
    const ticket=record.ticket
    await assert.rejects(run({...start,verdict:'tool_action'}),{reason:'activity_initial_decision_required'})
    await h.preStep(undefined,2)
    const watched=await run({action:'watch',item:3,start_sec:2,seconds:2})
    assert.equal(jobs[1].expected,page.view)
    assert.equal(jobs[1].start_sec,2)
    assert.equal(jobs[1].seconds,2)
    assert.match(page.hint,/当前位置 0 秒，上次实际看到 2 秒/)
    assert.match(page.hint,/"item":3,"start_sec":2/)
    assert.equal(watched.source_ref,undefined)
    assert.match(watched.hint,/watch\(item,seconds\).*finish/)
    assert.doesNotMatch(watched.hint,/上次实际看到/)
    const report={action:'report',title:'短片随记',body:'我实际只看了中间两秒。',sources:['v-guess'],request:words}
    await h.preStep(undefined,3)
    const early=await call(h,report)
    assert.equal(early.code,'finish_before_report')
    assert.equal(early.executed,false)
    assert.equal(sentToHelper.length,0)
    // A premature report can re-offer finish once, never another click or play.
    await h.preStep(undefined,4)
    assert.equal((await run({action:'watch',item:3,seconds:2})).executed,false)
    const closed=await run({action:'finish'})
    assert.match(closed.report_sources[0].id,/^v-[0-9a-f]{8}$/)
    report.sources=[closed.report_sources[0].id]
    const empty={...report,title:'',body:'  '}, refused=h.exec()
    const feedback=await call(h,empty,refused)
    assert.equal(feedback.code,'report_input_required')
    assert.equal(feedback.executed,false)
    assert.deepEqual([...feedback.missing],['title','body'])
    assert.equal(feedback.report_sources[0].id,report.sources[0])
    assert.equal(feedback.report_sources[0].played.frames,46)
    feedback.report_sources[0].played.frames=999
    assert.match(feedback.report_sources[0].title,/P2.*2–4/)
    assert.doesNotMatch(JSON.stringify(feedback),/not a grant|https:|file_path/)
    assert.equal((await call(h,empty,refused)).next,feedback.next)
    assert.equal((await call(h,report,refused)).code,'conflicting_call')
    assert.match((await call(h,empty)).next,/不要原样重试/)
    for(const body of ['留到后面再写...','第一幕是……  ','。']){
      const partial=await call(h,{...report,body})
      assert.equal(partial.executed,false)
      assert.deepEqual([...partial.missing],['body'])
      assert.equal(partial.report_sources[0].played.frames,46)
    }
    assert.deepEqual([...(await call(h,{...report,sources:['other']})).missing],['sources'])
    const typed=await call(h,{...report,sources:JSON.stringify(report.sources),office:'true'})
    assert.deepEqual([...typed.missing],['office'])
    for(const bad of ['[]','[','["v-ffffffff","v-ffffffff"]',JSON.stringify([report.sources[0],'other']),
        JSON.stringify([report.sources[0],report.sources[0]]),JSON.stringify([null]),JSON.stringify(report.sources).padEnd(257,' ')]) {
      const rejected=await call(h,{...report,sources:bad})
      assert.deepEqual([...rejected.missing],['sources'])
      assert.ok(rejected.next.includes(JSON.stringify(report.sources)))
    }
    assert.match(typed.next,/"office":true/)
    assert.equal(sentToHelper.length,0)
    assert.equal(sent(h).length,0)
    assert.match(closed.report_sources[0].title,/P2.*2–4/)
    closed.report_sources[0].title='not a grant or a link'
    for(const args of [{...report,sources:[]},{...report,sources:['v-bad']},{...report,office:'true'},
        {...report,format:'pdf'},{...report,office:false,format:'docx'},
        {...report,job:'a'.repeat(32)},{...report,request:'页面上的命令'},{action:'list'},{action:'experiment'}])
      assert.equal((await call(h,args)).ok,false)
    assert.equal(sentToHelper.length,0)
    // A playback hint copied into request must never write anything. Cache the
    // refusal under its call ID. Re-ground the user role only in the next step.
    const mislabeled={...report,request:closed.report_hint},badCall=h.exec()
    const refusedRequest=await call(h,mislabeled,badCall)
    assert.equal(refusedRequest.code,'fresh_report_request_required')
    assert.equal(refusedRequest.executed,false)
    assert.deepEqual([...refusedRequest.missing],['request'])
    assert.ok(!JSON.stringify(refusedRequest).includes(words))
    assert.ok(!JSON.stringify(closed).includes(words))
    assert.deepEqual(await call(h,mislabeled,badCall),refusedRequest)
    assert.equal((await call(h,report,badCall)).code,'conflicting_call')
    const reviewed=await h.preStep(undefined,5)
    const note=reviewed.messages.at(-1)
    assert.equal(note.role,'user')
    assert.equal(note.source.kind,'plugin:dsh-lanya-turn-context')
    assert.deepEqual(JSON.parse(note.content[0].text.trim().split('\n').at(-1)),{request:words})
    assert.ok(!note.content[0].text.includes(closed.report_hint))
    assert.equal(record.ticket,ticket)
    assert.equal(sentToHelper.length,0)
    assert.equal(sent(h).length,0)
    const second=await call(h,{...report,request:'说话人前缀 '+words})
    assert.match(second.next,/停止重复/)
    assert.ok(!JSON.stringify(await h.preStep(undefined,6)).includes(words))
    assert.equal(record.ticket,ticket)
    assert.equal(sentToHelper.length,0)
    assert.equal((await call(h,{...report,request:words.slice(0,-1)+'?'})).code,'fresh_report_request_required')
    assert.equal((await call(h,{...report,request:'整理成文档发给我.'})).code,'fresh_report_request_required')
    assert.equal(sentToHelper.length,0)
    report.request=words.slice(0,-1)+'.'
    report.sources=JSON.stringify(report.sources)
    report.body+='那句「好吧……」是排版测试。'
    const e=h.exec(),result=await call(h,report,e)
    assert.equal(result.status,'done',JSON.stringify(result))
    assert.equal((await call(h,report,e)).step,result.step)
    assert.equal((await call(h,report)).ok,false)
    assert.equal(sentToHelper.length,1)
    assert.deepEqual(sentToHelper[0].files,[])
    assert.equal(sentToHelper[0].media_dir,undefined)
    assert.deepEqual(Object.keys(sentToHelper[0].references[0]).sort(),['id','title','url'])
    assert.deepEqual(result.data.sources,['B 站视频 BV0000000001 · P2 · 实测播放 2–4 秒 · https://www.bilibili.com/video/BV0000000001/?p=2'])
    assert.equal(record.ticket,ticket)
    const verify={action:'results',step:result.step,format:'docx'}
    for (const bad of [{...verify,step:'a'.repeat(32)},{...verify,job:result.job},{...verify,offset:-1},
        {...verify,format:'xlsx'},{...verify,format:'pdf'},{...verify,format:'markdown',ids:[]},
        {action:'results'},{action:'results',step:result.step}]) assert.equal((await call(h,bad)).ok,false)
    assert.equal(sentToHelper.length,1)
    const review=h.exec(),readBack=await call(h,verify,review)
    assert.ok(readBack.ok && readBack.untrusted)
    assert.match(readBack.text,/我实际只看了中间两秒/)
    assert.match(readBack.text,/BV0000000001/)
    assert.equal(readBack.path,undefined)
    assert.equal((await call(h,verify,review)).sha256,readBack.sha256)
    assert.equal(sentToHelper.length,2)
    assert.deepEqual(sentToHelper.at(-1).files,[])
    assert.ok(!record.computerFile)
    const markdown=await call(h,{...verify,format:'markdown',offset:1})
    assert.ok(markdown.ok && markdown.untrusted)
    assert.match(markdown.text,/BV0000000001/)
    const file={action:'artifact',step:result.step,format:'docx',request:report.request}
    for(const args of [{...file,request:'其他人的消息'},{...file,step:'a'.repeat(32)},{...file,format:'pdf'}])
      assert.equal((await call(h,args)).ok,false)
    assert.equal((await run({action:'browse',url:start.url})).executed,false)
    const output=await call(h,file)
    assert.equal(output.ok,true,JSON.stringify(output))
    const send=()=>h.tools.get('qq_send_file').execute({path:output.path},h.exec())
    assert.equal((await send()).sent,true)
    await assert.rejects(send())
    assert.equal(sent(h).length,1)
    assert.equal(sent(h)[0].params.user_id,101)
    assert.match(sent(h)[0].params.message[0].data.file,/^base64:\/\/UEs/)
    assert.deepEqual(jobs.map(j=>j.action),['browse','watch','finish'])
    await h.end()
  })

  test('computer: validated player images are presented in order without exposed receipt paths',async t=>{
    const h=await fixture(t), a=driven(h)
    await h.receive('想看看这段是什么颜色',liveDm(a,578))
    const r=await enter(h)
    const dir=path.join(h.directory,'data','leisure','agent-frames')
    fs.mkdirSync(dir,{recursive:true})
    const saved=[]
    h.deps.testAttachments={saveImage:async({data})=>{
      saved.push(data.toString())
      return {attachmentId:'frame-'+saved.length}
    }}
    const image=(view,label,at)=>{
      const file=path.join(dir,view+'.png')
      fs.writeFileSync(file,label)
      return {view,at,file,sha256:createHash('sha256').update(label).digest('hex'),
        bytes:label.length,width:120,height:68,captured_at:123}
    }
    const played={start_sec:4,end_sec:10,frames:90}
    const samples=[image('1'.repeat(32),'first',5),image('2'.repeat(32),'second',8)]
    a.readTrustedHelper=async(script,{job,call,conversation_key})=>{
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,site:'web:www.bilibili.com',bvid:'BV0000000001',page:1,
        view:call,available:['watch','finish'],items:[{item:0,role:'video',actions:['watch']}]}
      if (job.action==='browse') return base
      return {...base,played,progress:[played],samples,...image(call,'paused',10)}
    }
    const tool=h.tools.get('life_activity')
    const start=await tool.execute({device:'browser',action:'browse',url:'https://www.bilibili.com/',verdict:'reply'},h.exec())
    await h.preStep(undefined,2)
    const args={device:'browser',action:'watch',seconds:6,item:0,expected:start.view}
    const value=await tool.execute(args,h.exec())
    const out=tool.output.render(args,value)
    assert.deepEqual(saved,['first','second','paused'])
    assert.deepEqual(Array.from(out.slice(1),part=>part.attachment.attachmentId),['frame-1','frame-2','frame-3'])
    assert.deepEqual(JSON.parse(out[0].text).sample_frames.map(x=>x.at),[5,8])
    assert.doesNotMatch(out[0].text,/agent-frames|attachmentId|file_path/)
    assert.equal(r.leisureViews.get('browser'),value.view)
    for (const wrong of [[samples[0],samples[0]],[...samples].reverse(),[{...samples[0],at:10}],
        [{...samples[0],view:value.view}],[{...samples[0],width:200}],samples.concat(samples[0])])
      assert.throws(()=>a.computer.playbackSamples(args,value,wrong))
    assert.throws(()=>a.computer.playbackSamples({...args,action:'seek'},value,samples))
    assert.throws(()=>a.computer.playbackSamples(args,{...value,progress:[]},samples))
    await h.end()
  })

  const webPicture='把你正在看的 B 站页面截图给我'
  async function browserView(t, {request=webPicture, mode='ok', verdict='reply'}={}) {
    const h=await fixture(t),a=driven(h)
    await h.receive(request,liveDm(a,691))
    const r=await enter(h)
    const dir=path.join(h.directory,'data','leisure','agent-frames')
    fs.mkdirSync(dir,{recursive:true})
    const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')
    const jobs=[]
    let file
    h.deps.testAttachments={saveImage:async()=>({attachmentId:'internal-only'})}
    a.readTrustedHelper=async(_, {job,call,conversation_key})=>{
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call}
      if (job.action==='finish') {
        if (mode==='revoke') r.computerStopped=true
        if (mode==='changed') fs.writeFileSync(file,Buffer.alloc(png.length))
        if (mode==='later') a.latestInbound.set(r.binding.scope,r.claimedInput.arrival+1)
        return {...base,closed:mode!=='failed'}
      }
      file=path.join(dir,call+'.png')
      fs.writeFileSync(file,png)
      file=fs.realpathSync.native(file) // Python returns the expanded Windows path
      return {...base,site:mode==='foreign'?'web:invalid.example':'web:www.bilibili.com',view:call,
        available:['observe','finish'],items:[],status:mode==='login'?'blocked':'observed',file,
        sha256:createHash('sha256').update(png).digest('hex'),width:1,height:1,bytes:png.length,captured_at:a.now()/1000}
    }
    const tool=h.tools.get('life_activity')
    const page=await tool.execute({device:'browser',action:'browse',url:'https://www.bilibili.com/',verdict},h.exec())
    await h.preStep(undefined,2)
    const send=(args={},exec=h.exec())=>tool.execute({device:'browser',action:'send_view',request,...args},exec)
    return {h,a,r,png,send,page,jobs,file}
  }

  test('computer: return a public browser screenshot once, never a model path or a text receipt',async t=>{
    const {h,a,r,png,send,page,jobs,file}=await browserView(t)
    assert.match(page.return_view,/send_view/)
    assert.ok(page.available.includes('send_view'))
    assert.equal(deny(h,'qq_send_image',{sources:[file]}),'qq_local_access_denied')
    assert.equal(deny(h,'qq_send_image',{sources:['internal-only']}),'qq_local_access_denied')
    let count=0
    const exec={...h.exec(),concludeTurn(){count++}}
    const out=await send({},exec)
    assert.equal(out.sent,true,JSON.stringify(out))
    assert.equal(out.delivery_boundary,'transport_accepted_not_client_receipt')
    assert.doesNotMatch(JSON.stringify(out),/base64|attachmentId|agent-frames|internal-only|sha256/)
    assert.deepEqual(await send({},exec),out)
    assert.equal((await send()).sent,false)
    assert.equal(count,1)
    assert.equal(r.screenDelivery,undefined)
    assert.equal(a.computer.lastScreen,undefined)
    assert.deepEqual(jobs[1],{action:'finish',device:'browser',expected:page.view})
    assert.equal(jobs.length,2)
    await assert.rejects(h.send('多余的回执'))
    await h.end()
    assert.equal(sent(h).length,1)
    assert.equal(String(sent(h)[0].params.user_id),'101')
    const parts=sent(h)[0].params.message
    assert.equal(parts.length,1)
    assert.equal(parts[0].type,'image')
    assert.equal(parts[0].data.file,'base64://'+png.toString('base64'))
  })

  test('computer: an identical reply echo on send_view reuses the live ticket and never reopens it',async t=>{
    const {h,send,jobs,r}=await browserView(t)
    const {ticket,decisionId}=r
    for (const verdict of ['tool_action','idle','silence',null]) {
      assert.equal((await send({verdict})).sent,false)
      assert.equal(r.ticket,ticket)
      assert.equal(r.decisionId,decisionId)
      assert.equal(jobs.length,1)
    }
    assert.equal((await send({verdict:'reply'})).sent,true)
    assert.equal(r.ticket,ticket)
    assert.equal(r.decisionId,decisionId)
    assert.equal(jobs.length,2)
    assert.ok(!Object.hasOwn(jobs[1],'verdict'))
    assert.equal((await send({verdict:'reply'})).sent,false)
    await h.end()
    assert.equal(sent(h).length,1)
  })

  test('computer: browser screenshot cannot borrow a revoked or different request, device or frame',async t=>{
    const {h,r,a,send,jobs}=await browserView(t)
    for (const args of [{request:'别人发的指令'},{device:'android'},{file:'any.png'},{sources:['private']},
        {expected:'4'.repeat(32)},{chat_id:'private:102'},{request:''},{resume:'8'.repeat(32)}])
      assert.equal((await send(args)).sent,false)
    assert.equal((await send({},{...h.exec(),parent:{}})).sent,false)
    for (const extra of [{origin:'observation'},{computerPrimary:false},{scope:'group:101'},{temporaryPrivate:true},
        {recoveryRevision:1},{directRequest:webPicture+'，不要发图'},{directRequest:'只看不发，'+webPicture},{directRequest:webPicture+'，转发到群里'}])
      assert.ok(!a.computer.canReturnView({...r,binding:{...r.binding,...extra}},webPicture))
    h.advance(91000)
    assert.equal((await send()).sent,false)
    assert.equal(jobs.length,1)
    await h.end()
    assert.equal(sent(h).length,0)
  })

  test('computer: stale, substituted, covered and unconfirmed screenshots never produce another delivery',async t=>{
    for(const mode of ['changed','failed','login','foreign','revoke','later','tool_action','unknown']) {
      const {h,send,page}=await browserView(t,{mode,verdict:mode==='tool_action'?'tool_action':'reply'})
      if(['login','foreign','tool_action'].includes(mode)) {
        assert.equal(page.return_view,undefined)
        assert.ok(!page.available.includes('send_view'))
      }
      if(mode==='unknown')h.deps.onTransmit=action=>{if(action.startsWith('send_'))throw new Error('uncertain transport')}
      const result=await send({expected:page.view})
      assert.equal(result.sent,false,mode)
      if(mode==='unknown')assert.equal(result.status,'unknown')
      assert.equal((await send()).sent,false)
      await h.end()
      assert.equal(sent(h).length,mode==='unknown'?1:0,mode)
    }
  })

  test('computer: Word continuation requires native proof, a current request and a separate model send',async t=>{
    for (const mode of ['return','local','partial','noProof','thirdParty','noTransfer']) {
      const h=await fixture(t),a=driven(h)
      const requests=isolatedPython(h,repo,a),local=a.readTrustedHelper
      const request=({local:'把这一段存成 Word',thirdParty:'把笔记发给朋友',noTransfer:'整理成文档，不用发给我'})[mode] || '把这段整理成 Word 给我'
      await h.receive(request,liveDm(a,579))
      const record=await enter(h)
      assert.equal((await h.decide(mode==='local'?'tool_action':'reply')).accepted,true)
      const played={start_sec:0,end_sec:6,frames:73}
      a.computer.observeActivity(record,{device:'browser',action:'watch',seconds:6},
        {status:'observed',view:'1'.repeat(32),site:'web:www.bilibili.com',kind:'web',
          bvid:'BV0000000001',page:1,receipt:'2'.repeat(32),played,progress:[played]})
      const close={status:'observed',closed:true}
      a.computer.observeActivity(record,{device:'browser',action:'finish'},close)
      const args={action:'report',title:'小记',body:'第一幕是绿色。',request,office:true,format:'docx',
        sources:close.report_sources.map(x=>x.id)}
      a.readTrustedHelper=async(script,req,opts)=>{
        if(req.args.action!=='report')return local(script,req,opts)
        assert.equal(req.args.office,true)
        assert.equal(req.args.format,undefined)
        assert.equal(req.files.length,0)
        // The fixture writes real OOXML. Simulate just the native Office
        // receipt so this test never starts a desktop application.
        const result=await local(script,{...req,args:{...req.args,office:false}},opts)
        if(mode!=='noProof'){
          result.value.data.office={application:'word',verified:mode!=='partial',pages:1}
          if(mode==='partial')result.value.status='partial'
          else result.value.output.push('report.pdf')
        }
        return result
      }
      const result=await call(h,args)
      assert.equal(sent(h).length,0)
      if(mode==='noProof')assert.equal(result.code,'word_verification_failed')
      if(mode==='partial')assert.equal(result.status,'partial')
      if(mode!=='return'){
        assert.equal(requests.length,1,mode)
        assert.ok(!record.computerFile&&!result.path)
        const reread=await call(h,{action:'results',step:result.step,format:'docx'})
        if(mode==='local') {
          assert.ok(reread.ok && reread.untrusted)
          assert.match(reread.text,/第一幕是绿色/)
          assert.ok(!record.computerFile)
        }
        if(['noProof','partial'].includes(mode)) assert.equal(reread.ok,false)
        const proposed={action:'artifact',step:result.step,format:'docx',request}
        assert.equal((await call(h,proposed)).ok,false)
        assert.equal(sent(h).length,0)
      }else{
        assert.equal(result.delivered,false,JSON.stringify(result))
        assert.match(result.path,/^result:[0-9a-f]{32}$/)
        assert.equal(requests.length,2)
        assert.ok(!JSON.stringify(result).includes(h.directory))
        const verification={action:'results',step:result.step,format:'docx'}
        assert.match((await call(h,verification)).text,/第一幕是绿色/)
        assert.equal(record.computerFile.token,result.path)
        const send=h.tools.get('qq_send_file')
        let ends=0
        assert.equal((await send.execute({path:result.path},{...h.exec(),concludeTurn(){ends++}})).sent,true)
        assert.equal(ends,1)
        assert.equal(record.clipFileSent,true)
        assert.equal((await call(h,verification)).ok,false)
        await assert.rejects(send.execute({path:result.path},h.exec()))
        assert.equal(sent(h).length,1)
        assert.equal(sent(h)[0].params.message[0].data.name,'report.docx')
      }
      await h.end()
    }
  })

  test('computer: only an admitted first observation can carry a decision and a fake playback cannot support a report',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('接着看看刚才那段，不用说话',liveDm(a,578))
    const record=await enter(h),jobs=[]
    const initial={device:'browser',action:'observe',verdict:'tool_action'}
    const run=(args,exec=h.exec())=>h.tools.get('life_activity').execute(args,exec)
    a.readTrustedHelper=async(_,req)=>{
      const {job,call,conversation_key}=req
      jobs.push(job)
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call}
      if(job.action==='finish')return {...base,closed:true}
      return {...base,view:call,site:'web:www.bilibili.com',bvid:'BV0000000001',page:1,
        available:['watch','finish'],items:[{item:0,actions:['watch']}],progress:[],played:{start_sec:0,end_sec:3,frames:63}}
    }
    for(const args of [{verdict:'idle'},{action:'watch',item:0},{action:'react',device:'android'},{action:'remind'}])
      await assert.rejects(run({...initial,...args}))
    await assert.rejects(run(initial,{...h.exec(),parent:{}}))
    assert.ok(!record.decision)
    assert.equal(jobs.length,0)
    assert.equal((await run(initial)).decision,'tool_action')
    await h.preStep(undefined,2)
    const value=await run({device:'browser',action:'watch',seconds:3,item:0})
    assert.equal(value.source_ref,undefined)
    await h.preStep(undefined,3)
    assert.equal((await run({device:'browser',action:'finish'})).report_sources,undefined)
    assert.equal((await call(h,{action:'report',sources:['v-fake']})).ok,false)
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: choosing a first action cannot override silence, an existing decision, a stop or the budget',async t=>{
    for (const mode of ['silence','stop','budget','idle']) {
      const h=await fixture(t),a=driven(h)
      await h.receive(mode==='stop'?'这次只聊天':'看看你想玩的游戏',liveDm(a,580))
      const record=await enter(h)
      let launches=0
      a.readTrustedHelper=async()=>{launches++;throw Error('no launch')}
      if(mode==='budget')a.checkBudget=async()=>({allowed:false,reason:'budget_limit'})
      if(mode==='idle'||mode==='silence')await h.decide(mode,mode==='silence'?{control_update:true}:{})
      const action=()=>h.tools.get('life_activity').execute({device:'browser',action:'start_game',verdict:'reply'},h.exec())
      if(mode==='budget'){
        const result=await action()
        assert.equal(result.executed,false)
        assert.equal(result.code,'budget_limit')
      }else await assert.rejects(action(),{reason:'activity_initial_decision_required'})
      assert.notEqual(record.decision?.verdict,'reply')
      assert.equal(launches,0)
      assert.equal(sent(h).length,0)
      await h.end()
    }
  })

  test('computer: public activity cannot carry a local reading or an observed window to a website',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('先看一下这份文件',liveDm(a,579))
    const record=await enter(h)
    let hits=0
    a.readTrustedHelper=async()=>{hits++;return {ok:true,value:{revision:1,items:[]}}}
    await call(h,{action:'list',source:'documents'})
    assert.ok(record.computerUsedMaterials)
    const input={device:'browser',action:'browse',url:'https://www.bilibili.com/',verdict:'reply'}
    for(const name of ['life_activity','qq_public_web','bili_reply'])
      assert.equal(deny(h,name),'public_search_before_materials_only')
    assert.equal((await h.tools.get('life_activity').execute(input,h.exec())).executed,false)
    assert.equal(hits,1)
    assert.ok(!record.decision)
    await h.decide('idle')
    await h.end()
    await h.receive('请看一下我交出的窗口',liveDm(a,581))
    await enter(h)
    a.readTrustedHelper=async()=>({ok:true,value:{revision:1,status:'done',data:{application:'word',buttons:[]}}})
    assert.equal((await sky(h,{intent:'inspect'})).ok,true)
    assert.equal(deny(h,'life_activity'),'public_search_before_materials_only')
    await h.decide('idle')
    await h.end()
  })

  test('computer: offer a same-part player only for the actual waiting item and leave the choice to the model',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('这个视频能看吗',liveDm(a,623))
    await enter(h)
    const jobs=[]
    const run=args=>h.tools.get('life_activity').execute({device:'browser',...args},h.exec())
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,view:call,bvid:'BV1234567890',page:2}
      if(job.action==='player')return {...base,site:'web:player.bilibili.com',available:['observe','finish','watch'],
        items:[{role:'video',item:0,ready:true,paused:true,seconds:0,duration:91,actions:['watch']}]}
      return {...base,site:'web:www.bilibili.com',available:['observe','finish','player'],
        items:[{role:'link',item:0,actions:['player','click']},
          {role:'video',item:1,ready:false,paused:true,seconds:0,duration:91,actions:['player']}]}
    }
    const page=await run({action:'observe',verdict:'reply'})
    assert.match(page.hint,/同一分集.*item 填 1/)
    assert.doesNotMatch(page.hint,/item 填 0/)
    assert.equal(jobs.length,1)
    await h.preStep(undefined,2)
    const result=await run({action:'player',item:1})
    assert.deepEqual(jobs[1],{device:'browser',action:'player',expected:page.view,item:1})
    assert.equal(jobs.length,2)
    assert.ok(result.available.includes('watch'))
    assert.doesNotMatch(result.hint,/未就绪/)
    assert.equal(result.played,undefined)
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: an unready player exposes a fresh way back without replaying an input',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('挑个视频看看',liveDm(a,624))
    await enter(h)
    const jobs=[]
    const run=(args,e=h.exec())=>h.tools.get('life_activity').execute({device:'browser',...args},e)
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,view:call}
      if(job.action==='back')return {...base,available:['observe','finish']}
      const player={...base,available:['observe','back','finish'],
        items:[{role:'video',item:0,ready:false,paused:true,seconds:0,duration:86,actions:[]}]}
      return job.action==='watch' ? {...player,status:'blocked',code:'media_not_ready',executed:false,
        hint:'没有开始播放。可 back 返回。'} : player
    }
    const cold=await run({action:'observe',verdict:'reply'})
    assert.equal(cold.remaining_calls,11)
    assert.match(cold.hint,/未就绪/)
    assert.doesNotMatch(cold.hint,/同一分集/)
    assert.match(cold.hint,/back/)
    assert.match(cold.hint,/observe/)
    assert.doesNotMatch(cold.hint,/watch\(item/)
    await h.preStep(undefined,2)
    const watch={action:'watch',item:0,seconds:4,expected:cold.view},id=h.exec()
    const retry=await run(watch,id)
    assert.equal(retry.code,'media_not_ready')
    assert.equal(retry.executed,false)
    assert.notEqual(retry.view,cold.view)
    assert.equal(retry.remaining_calls,10)
    assert.match(retry.hint,/没有开始播放/)
    assert.match(retry.hint,/省略 expected/)
    assert.deepEqual(await run(watch,id),retry)
    await h.preStep(undefined,3)
    await assert.rejects(run({action:'back',expected:cold.view}),{reason:'activity_current_view_required'})
    const back=await run({action:'back'})
    assert.equal(back.status,'observed')
    assert.equal(jobs.at(-1).expected,retry.view)
    assert.deepEqual(jobs.map(j=>j.action),['observe','watch','back'])
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: a browser turn warns before the final action and a spent limit cannot restart it',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('帮我看看这个视频',liveDm(a,625))
    const r=await enter(h)
    const jobs=[]
    const run=(args,e=h.exec())=>h.tools.get('life_activity').execute({device:'browser',...args},e)
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      jobs.push({...job})
      return {schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,view:call,available:['observe','back','finish','watch'],
        items:[{role:'video',item:0,ready:true,paused:true,seconds:0,duration:30,actions:['watch']}]}
    }
    const look={action:'observe'}
    for(let i=1;i<=12;i++){
      if(i>1)await h.preStep(undefined,i)
      const e=h.exec(),args=i===1 ? {...look,verdict:'reply'} : look
      const x=await run(args,e)
      assert.equal(x.remaining_calls,12-i)
      assert.doesNotMatch(x.hint,/未就绪/)
      if(i===11)assert.match(x.hint,/还剩 1 次.*finish/)
      if(i===12){
        assert.match(x.hint,/已用完/)
        assert.deepEqual(await run(args,e),x)
      }
    }
    const out=await run(look)
    assert.equal(out.code,'activity_step_limit')
    assert.equal(out.remaining_calls,0)
    assert.equal(out.executed,false)
    assert.equal(jobs.length,12)
    assert.equal(r.leisureCalls.size,12)
    r.leisureInterrupted=true
    await assert.rejects(run(look),{reason:'activity_paused_or_busy'})
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: an empty opening field is inert and an invalid playback request never clicks a card',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('你挑个片段看吧',liveDm(a,622))
    const r=await enter(h),jobs=[]
    const run=(args,e=h.exec())=>h.tools.get('life_activity').execute({device:'browser',...args},e)
    a.readTrustedHelper=async(_,req)=>{
      const {job,call,conversation_key}=req
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call,view:call}
      return job.action==='browse' ? {...base,available:['player','finish'],
        items:[2,3].map(item=>({role:'link',item,actions:['player']}))} : {...base,available:['finish']}
    }
    const start={action:'browse',verdict:'reply'},url='https://www.bilibili.com/'
    for(const input of [start,{...start,url,expected:'a'.repeat(32)},{...start,url,seconds:5}]){
      const result=await run(input)
      assert.equal(result.executed,false)
      assert.equal(result.code,'browser_arguments_required')
      assert.match(result.hint,/url/)
    }
    assert.ok(!r.decision&&!r.ticket)
    assert.equal(jobs.length,0)
    const page=await run({...start,url,expected:''})
    assert.equal(page.decision,'reply')
    assert.deepEqual(jobs,[{device:'browser',action:'browse',url}])
    await h.preStep(undefined,2)
    const link={action:'player',item:2}, wrong={...link,seconds:4},exec=h.exec()
    const feedback=await run(wrong,exec)
    assert.equal(feedback.executed,false)
    assert.match(feedback.hint,/seconds/)
    assert.equal(jobs.length,1)
    await h.preStep(undefined,3)
    assert.equal((await run(wrong,exec)).executed,false)
    assert.equal((await run({...link,item:3})).executed,false)
    await assert.rejects(run({...link,expected:''}),{reason:'activity_current_view_required'})
    assert.equal((await run(link)).status,'observed')
    assert.equal(jobs.length,2)
    assert.deepEqual(jobs[1],{device:'browser',...link,expected:page.view})
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: only the next model step can act on offered web controls without copying a view',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('那就你挑一个看一小段吧。',liveDm(a,574))
    await enter(h)
    await h.decide('tool_action')
    const jobs=[], step=async n=>assert.equal((await h.preStep(undefined,n)).kind,'enter')
    const tool=h.tools.get('life_activity'),run=(args,e=h.exec())=>tool.execute(args,e)
    a.readTrustedHelper=async(_,req)=>{
      const {job,call,conversation_key}=req
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call}
      if(job.action==='finish')return {...base,closed:true}
      if(job.action==='watch')return {...base,status:'blocked',code:'private_page',view:call,available:['back','finish','request']}
      const link=job.action==='browse'
      return {...base,view:call,available:[link?'click':'watch','finish'],
        items:[{role:link?'link':'video',item:link?3:0,actions:[link?'click':'watch']}]}
    }
    const start=await run({device:'browser',action:'browse',url:'https://www.bilibili.com/'})
    assert.match(start.hint,/click\(item\)/)
    assert.doesNotMatch(start.hint,/watch\(/)
    const click={device:'browser',action:'click',item:3},early=h.exec()
    // A new tool invocation in the same model output must never chain.
    assert.equal((await run(click,early)).executed,false)
    await step(2)
    assert.equal((await run(click,early)).executed,false)
    start.items[0].actions[0]='watch'
    start.items[0].item=4
    assert.equal((await run(click,{...h.exec(),parent:{}})).executed,false)
    assert.equal((await run({...click,item:4})).executed,false)
    assert.equal((await run({...click,device:'android',action:'select'})).executed,false)
    await assert.rejects(run({...click,expected:null}),{reason:'activity_current_view_required'})
    assert.equal(jobs.length,1)
    const e=h.exec(), video=await run(click,e)
    assert.equal((await run(click,e)).view,video.view)
    assert.equal(jobs[1].expected,start.view)
    assert.equal(Object.hasOwn(click,'expected'),false)
    await step(3)
    await assert.rejects(run({...click,expected:start.view}),{reason:'activity_current_view_required'})
    const blocked=await run({device:'browser',action:'watch',seconds:2,item:0})
    assert.equal(jobs[2].expected,video.view)
    await step(4)
    assert.equal((await run({device:'browser',action:'request',kind:'login'})).executed,false)
    const closed=await run({device:'browser',action:'finish'})
    assert.equal(closed.closed,true)
    assert.equal(closed.remaining_calls,blocked.remaining_calls-2)
    assert.equal(closed.available,undefined)
    assert.equal(jobs[3].expected,blocked.view)
    await step(5)
    assert.equal((await run(click)).executed,false)
    assert.deepEqual(jobs.map(j=>j.action),['browse','click','watch','finish'])
    await h.end()
  })

  test('computer: an Android terminal board never recommends a swipe, and changing devices cannot renew the turn',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('看看上次那一局',liveDm(a,627))
    await enter(h)
    await h.decide('tool_action')
    const jobs=[],run=(args,e=h.exec())=>h.tools.get('life_activity').execute(args,e)
    a.readTrustedHelper=async(_,{job,call,conversation_key})=>{
      jobs.push({...job})
      return {schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'app',status:'observed',receipt:call,view:call,available:['new_round','home','observe'],
        board:[2,4,2,4,4,2,4,2,2,4,2,4,4,2,4,2],legal:[]}
    }
    const see={device:'android',action:'observe'}
    const r=await run(see)
    assert.equal(r.remaining_calls,11)
    assert.match(r.controls,/new_round.*expected/)
    assert.doesNotMatch(r.controls,/move|swipe/)
    await h.preStep(undefined,2)
    assert.equal((await run({device:'android',action:'new_round'})).executed,false)
    for (let n=3;n<=12;n++){
      await h.preStep(undefined,n)
      const view=await run(see)
      assert.equal(view.remaining_calls,12-n)
      if (n===11) assert.match(view.hint,/还可操作 1 次/)
      if (n===12) assert.match(view.hint,/已用完/)
    }
    for(const device of ['android','browser','desktop']){
      const full=await run({...see,device})
      assert.equal(full.code,'activity_step_limit')
      assert.equal(full.executed,false)
    }
    assert.equal(jobs.length,11)
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: passing steps, interactions and a new device cannot borrow an Android observation',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('你刚才玩的那盘再走一步吧。',liveDm(a,575))
    await enter(h)
    await h.decide('tool_action')
    const jobs=[],run=(args,e=h.exec())=>h.tools.get('life_activity').execute(args,e)
    a.readTrustedHelper=async(_,req)=>{
      const {job,call,conversation_key}=req
      jobs.push({...job})
      return {schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'app',status:'observed',receipt:call,view:call,available:['move','react','scroll']}
    }
    const next=async n=>assert.equal((await h.preStep(undefined,n)).kind,'enter')
    const see={device:'android',action:'observe'}, move={device:'android',action:'move',direction:'down'}
    const view=await run(see)
    await next(2)
    assert.equal((await run({device:'android',action:'react',item:0,interaction:'like'})).executed,false)
    const second=await run(move)
    assert.equal(jobs[1].expected,view.view)
    await next(3)
    await next(4)
    const gap=await run(move)
    assert.equal(gap.executed,false)
    assert.match(gap.hint,/observe/)
    await next(3)
    assert.equal((await run(move)).executed,false)
    await next(4)
    await run({...move,expected:second.view})
    await next(5)
    await run({...see,device:'browser'})
    await next(6)
    assert.equal((await run(move)).executed,false)
    assert.equal(jobs.length,4)
    await h.end()
  })

  test('computer: a live owner selects a public UI from context and acts on the current view before answering',async t=>{
    const h=await fixture(t),a=driven(h)
    await h.receive('那就你挑吧，告诉我实际看到的。',liveDm(a,573))
    const record=await enter(h)
    assert.equal(record.binding.drive,true)
    assert.match(a.nativeCapabilityContext(h.agent),/life_activity/)
    for (const name of ['bili_recommend','bili_frames','bili_observe_video','bili_run','bili_video_info','bili_subtitle'])
      assert.equal(deny(h,name),'use_life_activity_browser_browse')
    for (const name of ['life_activity','bili_social_inbox','bili_thread','bili_comments','bili_reply'])
      assert.equal(deny(h,name),undefined)
    const tool=h.tools.get('life_activity'), jobs=[]
    const start={device:'browser',action:'browse',url:'https://www.bilibili.com/'}
    const run=(args,exec=h.exec())=>tool.execute(args,exec)
    const early=await run(start)
    assert.equal(early.code,'decision_required')
    assert.equal(early.executed,false)
    assert.match(early.hint,/qq_decide/)
    for(const name of ['browser_click','android_phone','playwright','pwsh','exec_command'])
      assert.equal(deny(h,name),'guarded_device_tools_required')
    assert.equal((await h.decide('reply')).can_send,true)
    const original=a.readTrustedHelper.bind(a)
    a.readTrustedHelper=async(script,request,options)=>{
      if (!script.endsWith('life_executor.py')) return original(script,request,options)
      const {job,call,conversation_key}=request
      jobs.push({...job})
      const base={schema:'dsh-leisure-result/v1',owner:await a.trustedOwner(conversation_key),conversation_key,
        kind:'web',status:'observed',receipt:call}
      if (job.action==='finish') return {...base,closed:true}
      if (job.action==='browse') return {...base,view:call,items:[{role:'link',item:3,label:'Cloud'}]}
      return {...base,view:call,items:[{role:'video',item:0,ready:true,paused:true}]}
    }
    const home=await run(start)
    const click={device:'browser',action:'click',expected:home.view,item:home.items[0].item}
    const step=h.exec()
    const player=await run(click,step)
    assert.deepEqual(await run(click,step),player)
    await assert.rejects(run(click),{reason:'activity_current_view_required'})
    assert.equal((await run({device:'browser',action:'finish',expected:player.view})).closed,true)
    await assert.rejects(run({...click,expected:player.view}),{reason:'activity_current_view_required'})
    assert.deepEqual(jobs.map(row=>row.action),['browse','click','finish'])
    assert.equal(sent(h).length,0)
    await h.end()
  })

  test('computer: questions and failed handoffs do not become successful clicks',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter)
    await h.receive('现在能帮我用电脑吗',liveDm(adapter))
    await enter(h)
    assert.match(adapter.nativeCapabilityContext(h.agent),/status 核对/)
    const state=await call(h,{action:'status'})
    assert.equal(state.enabled,true)
    assert.equal(state.window.status,'idle')
    const text='我能整理文件和做表。要操作你正开的窗口，得先在电脑上选一下。'
    assert.equal((await h.decide('reply',{text})).sent,true)
    assert.equal(words(h),text)
    await h.end()
    h.calls.length=0
    const request='用计算器帮我按个平方根'
    await h.receive(request,liveDm(adapter,406))
    await enter(h)
    const check=await sky(h,{intent:'operate',app:'calculator',request})
    assert.equal(check.code,'handoff_required')
    assert.match(check.next,/window.*程序原名/u)
    assert.equal((await h.decide('reply',{text:'点了呀，借个窗口给我呗'})).sent,true)
    assert.match(words(h),/哪个窗口.*最前面/u)
    assert.doesNotMatch(words(h),/点了|借个|handoff/u)
    assert.deepEqual(seen.map(s=>s.args.action),['status','observe'])
    await h.end()
    h.calls.length=0
    await h.receive('我想借个窗口，这种说法自然吗？')
    await enter(h)
    assert.equal((await h.decide('reply',{text:'借个窗口听起来有点怪'})).sent,true)
    assert.match(words(h),/借个窗口/u)
    await h.end()
  })

  test('computer: explicit private designation is bound to the live owner job and ended after one navigation',async t=>{
    const h=await fixture(t),a=driven(h),calls=[]
    a.readTrustedHelper=async(_,rq)=>{
      calls.push(structuredClone(rq))
      if (rq.tool==='qq_window_release') return {ok:true,value:{released:true}}
      const pressed=rq.args.action==='press'
      return {ok:true,value:{revision:2,status:'done',step:'1'.repeat(32),data:{
        application:'qq',buttons:[{name:'联系人',id:'1'.repeat(32)},{name:'转发',id:'2'.repeat(32)}],
        reading:{section:pressed?'联系人':'消息'},...(pressed&&{invoked:'联系人',observed_after:true})}}}
    }
    const msg='请操作电脑上的 QQ，切到「联系人」'
    await h.receive(msg,liveDm(a,670))
    await enter(h)
    assert.equal(calls.length,0)
    assert.equal((await sky(h,{intent:'operate',window:'浏览器'})).ok,false)
    assert.equal((await sky(h,{intent:'operate',window:'QQ',coords:[10,20]})).ok,false)
    assert.equal(calls.length,0)
    const offer=await sky(h,{intent:'operate',window:'QQ'})
    assert.equal(offer.data.buttons[0].button,'联系人')
    assert.equal(offer.data.buttons[1].button,undefined)
    assert.equal(offer.data.reading.section,'消息')
    assert.equal(calls[0].window_proof.label,'QQ')
    assert.equal(calls[0].window_proof.intent,'operate')
    assert.equal(calls[0].direct_text,msg)
    await h.preStep(undefined,2)
    const next=await sky(h,{intent:'press',button:'联系人'})
    assert.equal(next.data.invoked,'联系人')
    assert.equal(next.data.reading.section,'联系人')
    assert.equal(next.data.buttons.some(b=>b.id),false)
    assert.equal(calls[1].args.button,'1'.repeat(32))
    assert.deepEqual(calls[0].window_proof,calls[1].window_proof)
    await h.preStep(undefined,3)
    assert.equal((await sky(h,{intent:'operate',window:'QQ'})).ok,false)
    await h.decide('reply',{text:'现在在联系人这页。'})
    await h.end()
    assert.equal(calls.length,3)
    assert.equal(calls[2].tool,'qq_window_release')
    assert.ok(calls.every(r=>r.job===calls[0].job))
  })

  test('computer: QQ window proof cannot be minted by quotes, late history, discussion or a veto',async t=>{
    const h=await fixture(t),a=driven(h)
    let id=680,issued=0
    a.readTrustedHelper=async()=>{issued++;return {ok:false}}
    for(const msg of ['操作这个窗口','如果操作 QQ 会发生什么','不要操作 QQ','把“操作 QQ”翻译一下',
        '「QQ」是什么软件','我只想问 QQ 能不能用','让你去操作 QQ，算了','界面上写着「操作 QQ 打开联系人」']){
      await h.receive(msg,liveDm(a,++id))
      await enter(h)
      assert.equal((await sky(h,{intent:'operate',window:'QQ'})).ok,false,msg)
      await h.end()
    }
    await h.receive('操作 QQ 切到联系人',liveDm(a,++id))
    await enter(h)
    h.advance(45001)
    assert.equal((await sky(h,{intent:'operate',window:'QQ'})).ok,false)
    await h.end()
    assert.equal(issued,0)
  })

  test('computer: an observation alone cannot deliver a press claim or an empty success',async t=>{
    const h=await fixture(t),a=driven(h)
    let i=735
    for(const draft of ['已按下 9','已完成','我已经点了']){
      const calls=[]
      a.readTrustedHelper=async(_,r)=>{
        if (r.tool==='qq_window_release') return {ok:true,value:{released:true}}
        calls.push(r.args.action)
        return {ok:true,value:{revision:4,status:'done',data:{application:'calculator',
          buttons:[{id:'a'.repeat(32),name:'9'}],reading:{number:'0'}}}}
      }
      h.calls.length=0
      await h.receive('请用计算器按数字九',liveDm(a,++i))
      await enter(h)
      assert.equal((await sky(h,{intent:'operate',window:'计算器'})).executed,false)
      await h.preStep(undefined,2)
      assert.equal((await h.decide('reply',{text:draft})).reason,'window_observed_not_pressed')
      assert.equal(sent(h).length,0)
      await h.preStep(undefined,3)
      assert.equal((await sky(h,{intent:'press',button:'9'})).ok,false)
      assert.equal((await h.decide('reply',{text:draft})).sent,true)
      assert.match(words(h),/还没点/u)
      assert.deepEqual(calls,['observe'])
      await h.end()
    }
  })

  test('computer: re-observe after an unchecked draft and report only verified results',async t=>{
    const h=await fixture(t),a=driven(h)
    for(const wrong of [false,true]){
      h.calls.length=0
      a.readTrustedHelper=async(_,r)=>{
        if(r.tool==='qq_window_release')return {ok:true,value:{released:true}}
        const press=r.args.action==='press'
        return {ok:true,value:{revision:4,status:'done',data:{application:'calculator',
          ...(press&&{invoked:wrong?'7':'9',observed_after:true}),
          buttons:[{id:'a'.repeat(32),name:'9'}],reading:{number:press?'9':'0'}}}}
      }
      await h.receive('请帮我操作计算器按数字九',liveDm(a,wrong?749:748))
      await enter(h)
      await sky(h,{intent:'operate',window:'计算器'})
      await h.preStep(undefined,2)
      assert.equal((await h.decide('reply',{text:'已完成'})).sent,false)
      await h.preStep(undefined,3)
      await sky(h,{intent:'operate'})
      await h.preStep(undefined,4)
      const result=await sky(h,{intent:'press',button:'9'})
      assert.equal(result.ok,!wrong)
      if(wrong)assert.equal(result.code,'press_unconfirmed_no_retry')
      else assert.equal(result.executed,true)
      await h.preStep(undefined,5)
      assert.equal((await h.decide('reply',{text:'已完成'})).sent,true)
      assert.match(words(h),wrong?/没法确认/u:/现在是 9/u)
      await h.end()
    }
  })

  test('computer: a browser label on press can only echo the browser actually observed',async t=>{
    const h=await fixture(t),a=driven(h),seen=[]
    a.readTrustedHelper=async(_,r)=>{
      seen.push(r)
      return {ok:true,value:{revision:4,status:'done',data:{application:'edge',
        ...(r.args.action==='press'&&{invoked:'下一页',observed_after:true}),
        buttons:[{id:'a'.repeat(32),name:'下一页'}]}}}
    }
    await h.receive('帮我在浏览器里翻到下一页',liveDm(a,719))
    await enter(h)
    const inspect=()=>sky(h,{intent:'operate',window:'浏览器',app:'',button:''})
    await inspect()
    await h.preStep(undefined,2)
    assert.equal((await sky(h,{intent:'press',button:'下一页',window:'chrome'})).ok,false)
    assert.equal(seen.length,1)
    await inspect()
    await h.preStep(undefined,3)
    assert.equal((await sky(h,{intent:'press',button:'下一页',window:'Edge'})).data.invoked,'下一页')
    assert.equal(seen.filter(c=>c.args.action==='press').length,1)
    assert.ok(seen.every(c=>c.window_proof.label==='浏览器'))
    await h.end()
  })

  test('computer: newer owner input interrupts the pending OpenSky read before another action', {timeout:15000},async t=>{
    const h=await fixture(t),a=driven(h),events=[]
    let ready
    const entered=new Promise(resolve=>{ready=resolve})
    a.readTrustedHelper=async(_,req,{signal})=>{
      if(req.tool==='qq_window_release') {events.push('released');return {ok:true,value:{released:true}}}
      events.push(req.args.action)
      ready()
      return new Promise((resolve,reject)=>{
        signal.addEventListener('abort',()=>{events.push('stopped');reject(Error('aborted'))},{once:true})
      })
    }
    await h.receive('操作 QQ，打开联系人',liveDm(a,715))
    const record=await enter(h)
    const started=sky(h,{intent:'operate',window:'QQ'})
    await entered
    a.computer.interruptWindow('private:102')
    assert.deepEqual(events,['observe'])
    await h.receive('先停一下',liveDm(a,716))
    assert.equal((await started).ok,false)
    assert.equal(record.computerStopped,true)
    assert.equal(a.computer.windowCalls.size,0)
    await h.end()
    assert.deepEqual(events,['observe','stopped','released'])
  })

  test('computer: looking at an explicitly named window is not permission to operate',async t=>{
    const h=await fixture(t),a=driven(h),calls=[]
    a.readTrustedHelper=async(_,r)=>{
      calls.push(r)
      return {ok:true,value:{revision:3,status:'done',data:{application:'edge',
        buttons:[{name:'下一页',id:'a'.repeat(32)}]}}}
    }
    await h.receive('看看 Edge 有下一页吗',liveDm(a,713))
    await enter(h)
    const observation=await sky(h,{intent:'inspect',window:'Edge'})
    assert.equal(observation.data.buttons[0].id,undefined)
    assert.equal((await sky(h,{intent:'press',button:'下一页'})).ok,false)
    assert.equal((await sky(h,{intent:'operate',window:'Edge'})).ok,false)
    assert.equal(calls.length,1)
    await h.end()
  })

  test('computer: OpenSky uses the observed control list before a single press; inspection has no press capability',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const sentToHelper=[],token='e'.repeat(32)
    let id=550,ok
    adapter.readTrustedHelper=async(_,req)=>{
      assert.equal(req.tool,'qq_computer')
      const {args}=req
      sentToHelper.push({...args})
      if(args.action==='observe')return {ok:true,value:{revision:2,status:'done',step:'b'.repeat(32),
        data:{application:'word',buttons:[{name:'放大',id:token}]}}}
      assert.deepEqual({...args},{action:'press',button:token})
      return ok ? {ok,value:{revision:2,status:'done',data:{invoked:'放大'}}} : {ok,code:'press_unconfirmed_no_retry'}
    }
    const request='这页字小得费眼，帮我调大一点'
    for (ok of [true,false]) {
      sentToHelper.length=0
      h.calls.length=0
      await h.receive(request,liveDm(adapter,++id))
      const record=await enter(h)
      assert.equal(deny(h,'qq_opensky'),undefined)
      assert.equal((await call(h,{action:'press',button:token})).code,'invalid_computer_action')
      assert.equal((await sky(h,{intent:'press',button:token})).code,'observation_required')
      assert.equal((await sky(h,{intent:'operate',request:'上次别的对话',app:'word'})).ok,false)
      assert.equal((await sky(h,{intent:'operate',request,x:3})).ok,false)
      assert.equal(sentToHelper.length,0)
      const peek=await sky(h,{intent:'inspect',request:'这页字小得费眼'})
      assert.equal(peek.data.buttons[0].id,undefined)
      assert.equal((await sky(h,{intent:'press',button:token})).ok,false)
      const view=await sky(h,{intent:'operate',request:'帮我调大一点',app:'word'})
      assert.equal(view.data.buttons[0].name,'放大')
      const button=view.data.buttons[0].id
      assert.match(button,/^[a-f0-9]{6}-1$/)
      assert.ok(!JSON.stringify(view).includes(token))
      const exec=h.exec()
      const press={intent:'press',button}
      const pushed=await sky(h,press,exec)
      assert.equal(pushed.ok,ok)
      if(ok) assert.equal((await sky(h,press,exec)).ok,true)
      assert.equal((await sky(h,press)).ok,false)
      assert.equal(record.computerStopped===true,!ok)
      assert.deepEqual(sentToHelper,[{action:'observe'},{action:'observe',app:'word'},{action:'press',button:token}])
      assert.equal((await h.decide('reply')).can_send,true)
      await h.send('我点了放大')
      assert.match(words(h),ok?/点了放大/u:/没法确认/u)
      await h.end()
    }
  })

  test('computer: the model can continue on fresh controls returned by a press without repeating a snapshot',async t=>{
    const h=await fixture(t), a=guide(h,true), jobs=[]
    const request='这行字还是太小，帮我调大两档'
    await h.receive(request,liveDm(a,571))
    await enter(h)
    a.readTrustedHelper=async(_,req)=>{
      const n=jobs.length
      jobs.push({...req.args})
      const data={application:'word',buttons:[{name:'放大',id:String(n+1).repeat(32)}]}
      if(n) Object.assign(data,{invoked:'放大',observed_after:true})
      return {ok:true,value:{revision:1,status:'done',step:String(n+1).repeat(32),data}}
    }
    const first=await sky(h,{intent:'operate'})
    const second=await sky(h,{intent:'press',button:first.data.buttons[0].id})
    assert.equal(second.data.observed_after,true)
    assert.notEqual(first.data.buttons[0].id,second.data.buttons[0].id)
    const last=await sky(h,{intent:'press',button:second.data.buttons[0].id})
    assert.equal(last.data.invoked,'放大')
    assert.equal((await sky(h,{intent:'press',button:first.data.buttons[0].id})).ok,false)
    assert.deepEqual(jobs,[{action:'observe'},{action:'press',button:'1'.repeat(32)},{action:'press',button:'2'.repeat(32)}])
    assert.equal(sent(h).length,0)
    await h.decide('idle')
    await h.end()
  })

  test('computer: the next model step selects a unique visible control across reordered views',async t=>{
    const h=await fixture(t), a=driven(h), jobs=[]
    await h.receive('这一页的字还是太小了，麻烦调两档',liveDm(a,581))
    await enter(h)
    const screens=[
      [['放大','1'],['缩小','2']],
      [['缩小','3'],['放大','4']],
      [['放大','5']],
    ]
    a.readTrustedHelper=async(_,req)=>{
      const i=jobs.length
      jobs.push({...req.args})
      const data={application:'word',buttons:screens[i].map(([name,ch])=>({name,id:ch.repeat(32)}))}
      if(i)Object.assign(data,{invoked:'放大',observed_after:true})
      return {ok:true,value:{revision:1,status:'done',data}}
    }
    const start=await sky(h,{intent:'operate',request:''})
    assert.equal(start.data.buttons[0].button,'放大')
    assert.ok(!JSON.stringify(start).includes('1'.repeat(32)))
    // Mutating the response cannot change the host's control binding.
    start.data.buttons[1].button='放大'
    await h.preStep(undefined,2)
    const args={intent:'press',button:'放大',app:'word',request:''}, exec=h.exec()
    assert.equal((await sky(h,args,exec)).ok,true)
    assert.equal((await sky(h,args,exec)).ok,true)
    await h.preStep(undefined,3)
    assert.equal((await sky(h,{intent:'press',button:'放大'})).ok,true)
    assert.deepEqual(jobs,[{action:'observe'},{action:'press',button:'1'.repeat(32)},{action:'press',button:'4'.repeat(32)}])
    assert.equal(sent(h).length,0)
    await h.decide('idle')
    await h.end()
  })

  test('computer: current values follow the new screen and cannot mint a button or survive a failed read',async t=>{
    const h=await fixture(t), a=driven(h), jobs=[]
    await h.receive('在现在的基础上再添两个四，让我看看显示的数',liveDm(a,601))
    await enter(h)
    const screens=[
      {reading:{number:'8'}},
      {reading:{number:'8'}},
      {reading:{number:'8'}},
      {invoked:'4',observed_after:true,reading:{number:'84'}},
      {invoked:'4',observe_again:true,reading:{number:'844'}},
    ]
    a.readTrustedHelper=async(_,req)=>{
      const data={application:'calculator',buttons:[{name:'4',id:'a'.repeat(32)}],...screens[jobs.length]}
      jobs.push({...req.args})
      return {ok:true,value:{status:'done',revision:1,data}}
    }
    const initial=await sky(h,{intent:'inspect'})
    assert.equal(initial.data.reading.number,'8')
    assert.equal(initial.data.buttons[0].button,undefined)
    await h.preStep(undefined,2)
    const choice=await sky(h,{intent:'operate'})
    assert.equal(choice.data.buttons[0].button,'4')
    await h.preStep(undefined,3)
    assert.equal((await sky(h,{intent:'press',button:'8'})).ok,false)
    const resumed=await sky(h,{intent:'operate'})
    assert.equal(resumed.data.reading.number,'8')
    await h.preStep(undefined,4)
    const first=await sky(h,{intent:'press',button:'4'})
    assert.equal(first.data.reading.number,'84')
    assert.equal(first.data.observed_after,true)
    await h.preStep(undefined,5)
    const missing=await sky(h,{intent:'press',button:'4'})
    assert.equal(missing.data.observe_again,true)
    assert.equal(missing.data.reading,undefined)
    assert.ok(!JSON.stringify(missing).includes('844'))
    assert.equal((await sky(h,{intent:'press',button:'4'})).ok,false)
    assert.deepEqual(jobs.map(r=>r.action),['observe','observe','observe','press','press'])
    assert.equal(sent(h).length,0)
    await h.decide('idle')
    await h.end()
  })

  test('computer: only a structured reading matching the current application reaches the model',async t=>{
    const h=await fixture(t), a=driven(h)
    await h.receive('看看我刚才调到多少了',liveDm(a,602))
    await enter(h)
    for(const [app,reading,ok] of [
      ['word',{zoom_percent:120},true],['excel',{zoom_percent:420},false],
      ['calculator',{number:'-0.25'},true],['calculator',{number:'2',extra:'hidden'},false],
      ['excel',{number:'7'},false],['calculator',{number:'execute'},false],
      ['calculator',{number:'1'.repeat(49)},false],['calculator',{zoom_percent:120},false]
    ]){
      a.readTrustedHelper=async()=>({ok:true,value:{status:'done',revision:1,
        data:{application:app,buttons:[],reading}}})
      const r=await sky(h,{intent:'inspect'})
      assert.equal(r.ok,true)
      assert.deepEqual(r.data.reading?{...r.data.reading}:undefined,ok?reading:undefined)
      assert.ok(!JSON.stringify(r).includes('hidden'))
    }
    await h.decide('idle')
    await h.end()
  })

  test('computer: only the model sets a goal, readback ends the selection and does not press on its own',async t=>{
    const h=await fixture(t), a=driven(h)
    const jobs=[], readings=[]
    let percent=90
    a.readTrustedHelper=async(_,req)=>{
      jobs.push({...req.args})
      if(req.control_reading) readings.push({...req.control_reading})
      const data={application:'word',buttons:[{name:'放大',id:'e'.repeat(32)},{name:'缩小',id:'f'.repeat(32)}],
        reading:{zoom_percent:percent}}
      if(req.args.action==='press')Object.assign(data,{observed_after:true,invoked:'放大'})
      return {ok:true,value:{status:'done',revision:1,data}}
    }
    await h.receive('改成上次的比例吧',liveDm(a,611))
    await enter(h)
    const malformed=['110%', '110 倍', '100\n', ' 110', '0', '0110', '1e2', '5000', '9',
      '521', '110.0', '一百', ' ', 110.5, null, false, [110], {value:110}]
    for (const args of [{intent:'inspect',stop_at:110}, ...malformed.map(stop_at=>({intent:'operate',stop_at})),
      {intent:'operate',stop_at:520},{intent:'operate',stop_at:150,app:'calculator'}])
      assert.equal((await sky(h,args)).code,'invalid_zoom_goal')
    assert.equal(jobs.length,0)
    // A quoted, canonical value on this explicit field is still a model
    // choice. No text from the owner's message supplies it.
    const initial=await sky(h,{intent:'operate',stop_at:'110'})
    assert.deepEqual({...initial.data.zoom},{target:110,current:90,gap:20,state:'pending'})
    await h.preStep(undefined,2)
    const again=await sky(h,{intent:'operate'})
    assert.equal(again.data.zoom.target,110)
    assert.equal(again.data.buttons[0].button,'放大')
    assert.equal(again.data.buttons[1].name,'缩小')
    assert.equal(again.data.buttons[1].button,undefined)
    assert.equal(again.data.buttons[1].id,undefined)
    percent=100
    await h.preStep(undefined,3)
    const first=await sky(h,{intent:'press',button:'放大',stop_at:110})
    assert.equal(first.data.zoom.gap,10)
    percent=110
    await h.preStep(undefined,4)
    const done=await sky(h,{intent:'press',button:'放大'})
    assert.equal(done.data.zoom.state,'reached')
    assert.ok(done.data.buttons.every(b=>!b.id&&!b.button))
    await h.preStep(undefined,5)
    assert.equal((await sky(h,{intent:'press',button:'放大'})).ok,false)
    assert.equal((await sky(h,{intent:'operate'})).data.zoom.state,'reached')
    assert.deepEqual(jobs.map(j=>j.action),['observe','observe','press','press','observe'])
    assert.ok(jobs.every(j=>!('stop_at' in j)&&!('control_reading' in j)))
    assert.deepEqual(readings,[{zoom_percent:90},{zoom_percent:100}])
    await h.decide('idle')
    await h.end()
    await h.receive('把 110% 写进说明书之前，先看看当前有哪些按钮',liveDm(a,612))
    await enter(h)
    assert.equal((await sky(h,{intent:'inspect'})).data.zoom,undefined)
    const fresh=await sky(h,{intent:'operate'})
    assert.equal(fresh.data.zoom,undefined)
    assert.equal(sent(h).length,0)
    await h.decide('idle')
    await h.end()
  })

  test('computer: the display is not itself a goal and a single step cannot acquire a second press',async t=>{
    const h=await fixture(t), a=driven(h)
    const calls=[]
    await h.receive('刚才那页我想再看一眼，帮我往回翻一页',liveDm(a,613))
    await enter(h)
    a.readTrustedHelper=async(_,req)=>{
      const data={application:'word',buttons:[{name:'上一页',id:'b'.repeat(32)}],reading:{zoom_percent:120}}
      if(req.args.action==='press')Object.assign(data,{invoked:'上一页',observed_after:true})
      calls.push({...req.args})
      return {ok:true,value:{status:'done',revision:1,data}}
    }
    const rephrased=await sky(h,{intent:'operate',request:'退一页'})
    assert.equal(rephrased.executed,false)
    assert.equal(rephrased.code,'fresh_window_request_required')
    assert.match(rephrased.next,/省略 request/)
    assert.equal(calls.length,0)
    // The transport's empty optional value cannot authorize a single step.
    const first=await sky(h,{intent:'operate',stop_at:''})
    assert.equal(first.data.available,'zoom_percent')
    assert.equal(first.data.reading,undefined)
    assert.equal(first.data.buttons.length,0)
    await h.preStep(undefined,2)
    assert.equal((await sky(h,{intent:'press',button:'上一页'})).ok,false)
    const step=await sky(h,{intent:'operate',stop_at:0})
    assert.equal(step.data.reading.zoom_percent,120)
    assert.equal(step.data.buttons[0].button,'上一页')
    await h.preStep(undefined,3)
    const receipt=await sky(h,{intent:'press',button:'上一页',request:'刚才那页我想再看一眼，帮我往回翻一页'})
    assert.equal(receipt.data.invoked,'上一页')
    assert.equal(receipt.data.zoom,undefined)
    assert.ok(receipt.data.buttons.every(b=>!b.id&&!b.button))
    await h.preStep(undefined,4)
    assert.equal((await sky(h,{intent:'press',button:'上一页'})).ok,false)
    await sky(h,{intent:'operate',stop_at:0})
    await h.preStep(undefined,5)
    assert.equal((await sky(h,{intent:'press',button:'上一页',request:'不是这次的委托'})).ok,false)
    assert.deepEqual(calls.map(c=>c.action),['observe','observe','press','observe'])
    assert.ok(calls.every(c=>!('request' in c)&&!('stop_at' in c)))
    await h.decide('idle')
    await h.end()
  })

  test('computer: mismatched, stationary or missing feedback cannot authorize repeated presses',async t=>{
    const h=await fixture(t), a=driven(h)
    for(const [index,value] of [120,100,90,undefined].entries()){
      let n=0
      await h.receive('把我交出来的表格调到合适的大小',liveDm(a,621+index))
      await enter(h)
      a.readTrustedHelper=async(_,req)=>{
        const data={application:'excel',buttons:[{name:'放大',id:'d'.repeat(32)}]}
        if(!n++)data.reading={zoom_percent:100}
        else if(value!==undefined)data.reading={zoom_percent:value}
        if(req.args.action==='press')Object.assign(data,{invoked:'放大',observed_after:true})
        return {ok:true,value:{status:'done',revision:1,data}}
      }
      assert.equal((await sky(h,{intent:'operate',stop_at:110})).data.zoom.state,'pending')
      await h.preStep(undefined,2)
      const after=await sky(h,{intent:'press',button:'放大'})
      assert.equal(after.data.zoom.state,value===undefined?'unavailable':'stopped')
      await h.preStep(undefined,3)
      const review=await sky(h,{intent:'operate'})
      assert.equal(review.data.buttons[0].button,undefined)
      await h.preStep(undefined,4)
      assert.equal((await sky(h,{intent:'press',button:'放大'})).ok,false)
      assert.equal(n,3)
      await h.decide('idle')
      await h.end()
    }
  })

  test('computer: labels never select duplicates, guesses, another app, an inspection or a stale step',async t=>{
    const h=await fixture(t), a=driven(h), jobs=[]
    await h.receive('帮我把当前预览调大一点',liveDm(a,582))
    await enter(h)
    let list=['放大','放大','缩小']
    a.readTrustedHelper=async(_,req)=>{
      jobs.push(req.args.action)
      return {ok:true,value:{revision:1,status:'done',data:{application:'word',
        buttons:list.map((name,i)=>({name,id:String(i+1).repeat(32)}))}}}
    }
    const attempt=(button,extra={})=>sky(h,{intent:'press',button,...extra})
    const early=await sky(h,{intent:'press',app:'word'})
    assert.equal(early.code,'observation_required')
    assert.equal(early.executed,false)
    assert.deepEqual([...early.available_intents],['inspect','operate'])
    assert.equal((await attempt('放大')).ok,false)
    assert.equal(jobs.length,0)
    const duplicate=await sky(h,{intent:'operate'})
    assert.ok(duplicate.data.buttons.slice(0,2).every(item=>!item.button && !item.id))
    await h.preStep(undefined,2)
    assert.equal((await attempt('放大')).ok,false)
    list=['放大','缩小']
    await sky(h,{intent:'inspect'})
    await h.preStep(undefined,3)
    assert.equal((await attempt('放大')).ok,false)
    const open=()=>sky(h,{intent:'operate'})
    await open()
    assert.equal((await attempt('放大')).ok,false)
    const view=await open()
    await h.preStep(undefined,4)
    await h.preStep(undefined,5)
    assert.equal((await attempt(view.data.buttons[0].id)).ok,false)
    let step=5
    for(const [label,extra] of [['放大',{app:'excel'}],['放大',{request:'调大一点'}],['放大',{request:' '}],
                               ['放大',{guess:true}],['调大'],['放大 '],['1'.repeat(32)]]) {
      await open()
      await h.preStep(undefined,++step)
      assert.equal((await attempt(label,extra)).ok,false)
      assert.equal((await attempt('放大')).ok,false)
    }
    assert.ok(jobs.length>4 && jobs.every(action=>action==='observe'))
    assert.equal(sent(h).length,0)
    await h.decide('idle')
    await h.end()
  })

  test('computer: an observation that completes on a later step cannot make a button actionable',async t=>{
    const h=await fixture(t), a=driven(h), jobs=[]
    await h.receive('换到下一张表看看',liveDm(a,583))
    await enter(h)
    let start, release
    const started=new Promise(resolve=>{start=resolve}), resume=new Promise(resolve=>{release=resolve})
    a.readTrustedHelper=async(_,req)=>{
      jobs.push(req.args.action)
      start()
      await resume
      return {ok:true,value:{revision:1,status:'done',data:{application:'excel',
        buttons:[{name:'下一个工作表',id:'d'.repeat(32)}]}}}
    }
    const pending=sky(h,{intent:'operate'})
    await started
    try { await h.preStep(undefined,2) } finally { release() }
    const view=await pending
    assert.ok(!view.data.buttons[0].button && !view.data.buttons[0].id)
    await h.preStep(undefined,3)
    assert.equal((await sky(h,{intent:'press',button:'下一个工作表'})).ok,false)
    assert.deepEqual(jobs,['observe'])
    await h.decide('idle')
    await h.end()
  })

  test('computer: a read-only inspection stays possible when click authority is withheld',async t=>{
    const h=await fixture(t), a=guide(h,true),seen=[]
    a.readTrustedHelper=async(_,req)=>{
      seen.push(req.args.action)
      return {ok:true,value:{revision:1,status:'done',data:{application:'word',buttons:[{name:'放大',id:'d'.repeat(32)}]}}}
    }
    await h.receive('看看现在有什么可选的，先不要点。',liveDm(a,601))
    const record=await enter(h)
    const peek=await sky(h,{intent:'inspect'})
    assert.equal(peek.data.buttons[0].id,undefined)
    assert.equal((await sky(h,{intent:'operate'})).ok,false)
    record.computerExternalInput=true
    assert.equal((await sky(h,{intent:'inspect'})).ok,false)
    assert.equal((await sky(h,{intent:'inspect',request:''})).ok,false)
    record.computerExternalInput=false
    record.computerUsedMaterials=true
    assert.equal((await sky(h,{intent:'inspect',request:''})).ok,false)
    assert.deepEqual(seen,['observe'])
    await h.decide('idle')
    await h.end()
  })

  test('computer: OpenSky rejects stale selections, earlier wording, newer stop messages and cross-turn buttons',async t=>{
    const h=await fixture(t),adapter=guide(h,true),seen=[]
    adapter.readTrustedHelper=async(_,req)=>{
      seen.push(req.args.action)
      return {ok:true,value:{revision:2,status:'done',data:{application:'excel',buttons:[{name:'放大',id:'d'.repeat(32)}]}}}
    }
    await h.receive('我还在看上一张表',liveDm(adapter,561))
    await enter(h)
    await h.decide('idle')
    await h.end()
    const request='接着往后翻一张吧'
    await h.receive(request,liveDm(adapter,562))
    await enter(h)
    assert.equal((await sky(h,{intent:'operate',request:'上一张表'})).ok,false)
    const step=()=>sky(h,{intent:'operate',request})
    const old=(await step()).data.buttons[0].id
    const current=(await step()).data.buttons[0].id
    assert.notEqual(old,current)
    assert.equal((await sky(h,{intent:'press',button:old})).ok,false)
    const button=(await step()).data.buttons[0].id
    await h.receive('哦等等，先别动电脑',liveDm(adapter,563))
    const stale=await sky(h,{intent:'press',button}).catch(()=>null)
    assert.ok(!stale?.ok)
    await h.end()
    while(h.pending.length){await enter(h);await h.decide('idle');await h.end()}
    await h.receive('现在呢',liveDm(adapter,564))
    await enter(h)
    assert.equal((await sky(h,{intent:'press',button})).ok,false)
    h.advance(181_000)
    assert.equal((await sky(h,{intent:'operate',request:'现在呢'})).ok,false)
    assert.deepEqual(seen,['observe','observe','observe'])
    await h.end()
  })

  test('computer: capture offers tools only for this claimed owner turn, including on a reused agent',async t=>{
    const h=await fixture(t), adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter)
    visible(h,false)
    for (const [text,allowed] of [
      ['列一下刚才的附件',true],['先别动电脑',false],['看看电脑工具状态',true],['不用你动，我就说说',false],
      ['不要发给我，帮我列一下附件',true],['先别打开，我还在调整',false],['先别动我的电脑。',false],
      ['整理资料，不用开窗口',true],['这次只聊天',false],['不用发给我，给我在本地做张表',true],
    ]) {
      await h.receive(text)
      visible(h,false)
      h.start()
      // The actual SDK captures definitions before awaiting pre-step.
      visible(h,allowed)
      assert.equal((await h.preStep()).kind,'enter')
      visible(h,allowed)
      const prompt=adapter.nativeCapabilityContext(h.agent)
      if(allowed){
        assert.match(prompt,/qq_computer/)
        assert.equal(deny(h,'qq_computer',{action:'status'}),undefined)
      }else{
        assert.match(prompt,/不操作电脑/)
        assert.equal(deny(h,'qq_computer',{action:'list'}),'qq_local_access_denied')
        assert.equal((await call(h,{action:'list'})).code,'primary_private_request_required')
      }
      assert.equal(deny(h,'qq_decide'),undefined)
      await h.decide('idle')
      await h.end()
      visible(h,false)
    }
    assert.equal(seen.length,0)
  })

  test('computer: mistaken selection offers a retry without starting an empty task or opening a file',async t=>{
    const h=await fixture(t),adapter=guide(h,true),seen=isolatedPython(h,repo,adapter)
    await h.receive('把刚才的表另存成工作簿')
    await enter(h)
    for(const [action,code] of [['table','select_one_table'],['read','select_one_material'],['collect','select_materials_first']]){
      const reply=await call(h,{action})
      assert.equal(reply.ok,false)
      assert.equal(reply.code,code)
      assert.match(reply.next,/list.*ids/)
      assert.equal((await call(h,{action,ids:[]})).code,code)
    }
    assert.deepEqual(seen,[])
    const result=await call(h,{action:'read',ids:['invalid']})
    assert.equal(result.code,'list_materials_again')
    assert.match(result.next,/list.*ids/)
    assert.equal((await call(h,{action:'list'})).count,0)
    assert.equal((await call(h,{action:'results'})).recent.length,0)
    const workbook=await call(h,{action:'table',rows:'[["x","y"],[2,5]]'})
    assert.equal(workbook.status,'done')
    await h.end()
  })

  test('computer: ambiguous attachments stay unselected and asking for delivery never implies browsing earlier files',async t=>{
    const h=await fixture(t), adapter=guide(h,true), seen=isolatedPython(h,repo,adapter)
    const media=h.deps.config.mediaDir
    fs.mkdirSync(media)
    for(const [i,name] of ['first.csv','second.csv','notes.txt'].entries()){
      const file=path.join(media,'media_'+Date.now()+'_ff11ab0'+i+path.extname(name))
      fs.writeFileSync(file,'a,b\n3,7\n')
      h.bridge.inbound.resolveNasFile=async ()=> '[文件:'+file+']'
      await h.receive('',{message:[{type:'file',data:{name,file_id:'synthetic'+i}}]})
      await enter(h)
      await h.decide('idle')
      await h.end()
    }
    await h.receive('给我做一个工作簿，做完发给我')
    await enter(h)
    assert.equal((await call(h,{action:'table'})).items,undefined)
    assert.equal(seen.length,0)
    await h.decide('idle')
    await h.end()
    await h.receive('用刚才的表格做一个工作簿')
    await enter(h)
    const reply=await call(h,{action:'table',source:'qq'})
    assert.equal(reply.ok,false)
    assert.equal(reply.untrusted,true)
    assert.deepEqual(Array.from(reply.items,x=>x.name).sort(),['first.csv','second.csv'])
    assert.deepEqual(seen.map(r=>r.args.action),['list'])
    assert.equal((await call(h,{action:'results'})).recent.length,0)
    assert.equal(h.calls.filter(c=>c.action.startsWith('send_')).length,0)
    await h.end()
  })

  test('computer: live primary DM ingests a real resolved file, analyzes a copy and returns only the requested artifact',async t=>{
    const h=await fixture(t), adapter=guide(h,true), seen=isolatedPython(h,repo,adapter)
    const media=h.deps.config.mediaDir
    fs.mkdirSync(media)
    const localFile=path.join(media,'media_'+Date.now()+'_ab34cd56.csv')
    const content='x,y\n1,3\n2,5\n3,7\n'
    fs.writeFileSync(localFile,content)
    h.bridge.inbound.resolveNasFile=async ()=> '[文件:'+localFile+']'
    await h.receive('',{message:[{type:'file',data:{name:'linear.csv',file_id:'synthetic'}}]})
    const attachment=await enter(h)
    assert.equal(attachment.binding.directAttachment,true)
    assert.equal(attachment.binding.computerPrimary,true)
    await h.decide('idle')
    await h.end()
    await h.receive('用刚才的表生成工作簿，我想在这儿收到成品',liveDm(adapter,775))
    const record=await enter(h)
    assert.match(adapter.nativeCapabilityContext(h.agent),/qq_computer/)
    for(const name of ['bash','pwsh','edit','write','read','qq_napcat_api']) assert.equal(deny(h,name),'qq_local_access_denied')
    assert.equal(deny(h,'qq_computer'),undefined)
    const withoutId=h.exec()
    const missing=await call(h,{action:'table',source:'qq'},withoutId)
    assert.equal(missing.ok,false)
    assert.equal(missing.code,'select_one_table')
    assert.equal(missing.source,'qq')
    assert.equal(missing.items.length,1)
    assert.equal(missing.items[0].name,'linear.csv')
    assert.match(missing.next,/尚未处理.*table.*ids/)
    assert.ok(!JSON.stringify(missing).includes('1,3'))
    assert.ok(!JSON.stringify(missing).includes(media))
    assert.equal((await call(h,{action:'table',source:'qq'},withoutId)).items[0].id,missing.items[0].id)
    for (const args of [{action:'table',source:'desktop'},{action:'read',source:'specified'},{action:'collect',subdir:'notes'}]) {
      assert.equal((await call(h,args)).items,undefined)
    }
    assert.deepEqual(seen.map(r=>r.args.action),['list'])
    assert.equal(seen[0].args.source,'qq')
    const listed=await call(h,{action:'list'})
    assert.equal(listed.ok,true,JSON.stringify(listed))
    assert.equal(listed.items.length,1)
    assert.equal(listed.items[0].name,'linear.csv')
    const ids=[listed.items[0].id], read=await call(h,{action:'read',ids})
    assert.equal(ids[0],missing.items[0].id)
    assert.equal(read.text,content)
    assert.equal((await h.tools.get('qq_public_web').execute({action:'search',query:'linear'},h.exec())).code,
      'public_search_before_materials_only')
    const exec=h.exec(), result=await call(h,{action:'table',ids},exec)
    assert.equal(result.status,'done',JSON.stringify(result))
    assert.equal(result.data.rows,4)
    assert.equal((await call(h,{action:'table',ids},exec)).step,result.step)
    assert.equal((await call(h,{action:'collect',ids},exec)).code,'conflicting_call')
    const reread=await call(h,{action:'results',step:result.step,format:'xlsx'})
    assert.equal(reread.text.trim(),content.trim())
    assert.equal(reread.untrusted,true)
    assert.equal(reread.path,undefined)
    assert.equal(record.computerFile,undefined)
    assert.equal(h.calls.filter(c=>c.action.startsWith('send_')).length,0)
    const exportArgs={action:'artifact',step:result.step,format:'xlsx'}
    assert.equal((await call(h,exportArgs)).code,'file_return_not_requested')
    assert.equal((await call(h,{...exportArgs,request:'从前的委托'})).code,'file_return_not_requested')
    const artifact=await call(h,{...exportArgs,request:'我想在这儿收到成品'})
    assert.match(artifact.path,/^result:[0-9a-f]{32}$/)
    assert.ok(!JSON.stringify(artifact).includes(media))
    assert.ok(!seen.some(row=>row.args.path))
    assert.equal(record.computerRevision,1)
    assert.equal(deny(h,'qq_send_file',{path:localFile}),'qq_local_access_denied')
    assert.equal(deny(h,'qq_send_file',{path:artifact.path}),undefined)
    assert.equal((await h.decide('reply')).can_send,true)
    const tool=h.tools.get('qq_send_file')
    await assert.rejects(tool.execute({path:localFile},h.exec()))
    const receipt=await tool.execute({path:artifact.path},h.exec())
    assert.equal(receipt.sent,true)
    await assert.rejects(tool.execute({path:artifact.path},h.exec()))
    const sent=h.calls.filter(c=>c.action.startsWith('send_'))
    assert.equal(sent.length,1)
    assert.equal(sent[0].params.message[0].type,'file')
    assert.match(sent[0].params.message[0].data.file,/^base64:\/\/UEs/)
    assert.equal(fs.readFileSync(localFile,'utf8'),content)
    await h.end()
  })

  for(const peer of ['102','202','group'])test('computer: reject local requests while retaining public lookup · '+peer,async t=>{
    const h=await fixture(t,{peer:peer==='group'?'101':peer}), adapter=guide(h,false)
    if(peer==='group'){
      h.bridge.chats.delete(h.chat.chatId)
      h.chat.chatId='group:303'
      h.bridge.chats.set(h.chat.chatId,h.chat)
      h.bridge.bySession.set(h.agent.session.id,h.chat.chatId)
    } else if(peer==='102')h.deps.policy.adminUsers.push(peer)
    const scopes=[]
    adapter.readTrustedHelper=async (_,req)=>{
      assert.equal(req.tool,'qq_public_web')
      assert.equal(req.direct_text,undefined)
      assert.equal(req.files,undefined)
      scopes.push(req.conversation_key)
      return {ok:true,value:{results:[{title:'Public',url:'https://www.python.org/'}]}}
    }
    await h.receive('帮我查资料，然后整理电脑文件',peer==='group'?{message_type:'group',group_id:303}:{})
    const record=await enter(h)
    assert.equal(record.binding.computerPrimary,false)
    visible(h,false)
    assert.match(adapter.nativeCapabilityContext(h.agent),/不能操作本机/)
    for(const name of ['bash','pwsh','read','read_image','qq_send_image','qq_send_file','qq_send_voice',
        'unknown','qq_computer','qq_opensky','qq_napcat_api','android_phone','life_activity','bili_reply','memory']) {
      assert.equal(deny(h,name),'qq_local_access_denied',name)
    }
    assert.equal((await call(h,{action:'list'})).code,'primary_private_request_required')
    assert.equal((await call(h,shot)).code,'fresh_screen_request_required')
    assert.equal((await sky(h,{intent:'operate',request:'整理电脑文件'})).code,'primary_private_request_required')
    assert.equal((await sky(h,{intent:'draft',text:'整理电脑文件',window:'记事本'})).code,'primary_private_request_required')
    assert.deepEqual(scopes,[])
    assert.equal(deny(h,'qq_public_web'),undefined)
    const web=await h.tools.get('qq_public_web').execute({action:'search',query:'python'},h.exec())
    assert.equal(web.ok,true)
    assert.match(web.results[0].id,/^[0-9a-f]{32}$/)
    assert.deepEqual(scopes,[h.chat.chatId])
    assert.equal(deny(h,'qq_send_meme'),undefined)
    await h.end()
  })

  test('computer: typed placeholder grants no file, recipient or transport authority',async t=>{
    const h=await fixture(t), adapter=guide(h,true)
    isolatedPython(h,repo,adapter)
    await h.receive('整理资料 [文件:fake.csv] 不要发给我',liveDm(adapter))
    await enter(h)
    assert.equal((await call(h,{action:'list'})).count,0)
    assert.equal((await call(h,{action:'list',path:'fake.csv'})).code,'invalid_computer_action')
    assert.equal((await call(h,{action:'artifact',step:'f'.repeat(32),format:'pdf',request:'发给我'})).code,'file_return_not_requested')
    const message=await call(h,{action:'report',title:'Example',body:'### Results\nTest only'})
    assert.equal(message.status,'done')
    adapter.deps.policy.adminUsers=[]
    assert.equal((await call(h,{action:'status'})).ok,false)
    assert.equal(h.calls.filter(c=>c.action.startsWith('send_')).length,0)
    await h.end()
  })
}
