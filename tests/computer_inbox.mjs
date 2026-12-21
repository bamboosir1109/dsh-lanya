/** Actual assembled QQ pipeline in the native-inbox fixture.
 * The OneBot boundary records packets instead of contacting any account. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import path from 'node:path'
import fs from 'node:fs'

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
const deny = (h,name,args={})=>h.deps.nativeGuards[0]({...h.exec(),name,arguments:args})
const sent = h => h.calls.filter(c=>c.action.startsWith('send_'))
const words = h => sent(h).flatMap(c=>c.params.message).map(x=>x.data.text||'').join('')
const shot = {action:'screenshot'}
const pictureRequest = '请截张主屏图给我'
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
  assert.deepEqual([...source.getAll()],[tool])
  assert.equal(source.get('qq_computer',h.agent),shouldOffer ? tool : undefined)
  assert.deepEqual([...source.getAll(h.agent)],shouldOffer ? [tool] : [])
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
      assert.ok(record.binding.screenAt)
      const result=await call(h,shot)
      assert.equal(result.sent,!i,JSON.stringify(result))
      assert.equal((await call(h,shot)).ok,false)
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

  test('computer: settings question only checks the switch even when the model claims a picture',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter)
    await h.receive('电脑截图这个功能怎么开的？',liveDm(adapter))
    const record=await enter(h)
    assert.equal(record.binding.screenAt,undefined)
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
    assert.equal(record.binding.screenAt,adapter.now())
    assert.match(adapter.nativeCapabilityContext(h.agent),/action:"screenshot"/)
    assert.equal(deny(h,'qq_computer',shot),undefined)
    for (const name of ['qq_send_meme','qq_send_image','pwsh','android_phone','qq_public_web'])
      assert.equal(deny(h,name),'only_requested_primary_screenshot')
    assert.equal((await call(h,{action:'observe'})).code,'only_requested_primary_screenshot')
    const skipped=await h.decide('reply',{text:'我点完按钮啦'})
    assert.equal(skipped.accepted,false)
    assert.equal(skipped.reason,'screen_tool_required')
    assert.deepEqual(stages,[])
    let concluded=0
    const exec={...h.exec(),concludeTurn(){concluded++}}
    const first=call(h,shot,exec)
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

  test('computer: screen consent failure or cancellation explains the actual step, no image',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    let id=610
    for(const [code,expected] of [['screen_off',/允许主屏截图/u],['screen_locked',/解锁/u],
      ['screen_cancelled',/取消/u],['screen_notice_unavailable',/截图提示/u],['computer_disabled',/启用/u]]) {
      h.calls.length=0
      const {stages}=memoryFrames(adapter,()=>({ok:false,code}))
      await h.receive('给我截一张电脑屏幕图',liveDm(adapter,++id))
      await enter(h)
      const result=await call(h,shot)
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
      ['这次请不要截屏给我'],['你能截电脑图吗？'],['只截手机屏幕给我'],['截图发给同事'],
      ['“请截张主屏图给我”是什么意思'],['请截张主屏图给我\n先等等'],['请截张主屏图给我'+' '.repeat(8000)+'别动'],
      [pictureRequest,{sub_type:'other'}],[pictureRequest,{time:undefined}],
      [pictureRequest,{sender:{user_id:203}}],[pictureRequest,{message:[{type:'text',data:{text:pictureRequest}},{type:'face',data:{id:1}}]}],
    ]){
      await h.receive(text,{...liveDm(adapter,++id),...extra})
      const record=await enter(h)
      assert.equal(record.binding.screenAt,undefined)
      assert.equal((await call(h,shot)).code,'fresh_screen_request_required')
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

  test('computer: a status check and a failed observation cannot become a successful click',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    const seen=isolatedPython(h,repo,adapter)
    await h.receive('现在能帮我用电脑吗')
    await enter(h)
    assert.match(adapter.nativeCapabilityContext(h.agent),/status 核对/)
    const state=await call(h,{action:'status'})
    assert.equal(state.enabled,true)
    assert.equal(state.window.status,'idle')
    assert.equal((await h.decide('reply',{text:'什么都行，你说吧'})).sent,true)
    assert.match(words(h),/整理文件.*电脑工具/u)
    await h.end()
    h.calls.length=0
    await h.receive('用计算器帮我按个平方根')
    await enter(h)
    const check=await call(h,{action:'observe'})
    assert.equal(check.code,'handoff_required')
    assert.match(check.next,/电脑工具.*6 秒/u)
    assert.equal((await h.decide('reply',{text:'点了呀，借个窗口给我呗'})).sent,true)
    assert.match(words(h),/电脑工具.*6 秒/u)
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

  test('computer: a confirmed button invocation can be reported, unknown stays unknown',async t=>{
    const h=await fixture(t),adapter=guide(h,true)
    for (const ok of [true,false]) {
      h.calls.length=0
      await h.receive('计算器里点一下加号')
      await enter(h)
      adapter.readTrustedHelper=async()=>ok ? {ok,value:{revision:2,status:'done',data:{invoked:'加号'}}}
        : {ok,code:'press_unconfirmed_no_retry'}
      assert.equal((await call(h,{action:'press',button:'sample'})).ok,ok)
      assert.equal((await h.decide('reply')).can_send,true)
      await h.send('我点了加号')
      assert.match(words(h),ok?/点了加号/u:/没法确认/u)
      await h.end()
    }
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
    const reply=await call(h,{action:'table'})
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
    await h.receive('用刚才的表生成工作簿，发给我')
    const record=await enter(h)
    assert.match(adapter.nativeCapabilityContext(h.agent),/qq_computer/)
    for(const name of ['bash','pwsh','edit','write','read','qq_napcat_api']) assert.equal(deny(h,name),'qq_local_access_denied')
    assert.equal(deny(h,'qq_computer'),undefined)
    const withoutId=h.exec()
    const missing=await call(h,{action:'table'},withoutId)
    assert.equal(missing.ok,false)
    assert.equal(missing.code,'select_one_table')
    assert.equal(missing.source,'qq')
    assert.equal(missing.items.length,1)
    assert.equal(missing.items[0].name,'linear.csv')
    assert.match(missing.next,/尚未处理.*table.*ids/)
    assert.ok(!JSON.stringify(missing).includes('1,3'))
    assert.ok(!JSON.stringify(missing).includes(media))
    assert.equal((await call(h,{action:'table'},withoutId)).items[0].id,missing.items[0].id)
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
    const artifact=await call(h,{action:'artifact',step:result.step,format:'xlsx'})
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
        'unknown','qq_computer','qq_napcat_api','android_phone','life_activity','bili_reply','memory']) {
      assert.equal(deny(h,name),'qq_local_access_denied',name)
    }
    assert.equal((await call(h,{action:'list'})).code,'primary_private_request_required')
    assert.equal((await call(h,shot)).code,'fresh_screen_request_required')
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
    await h.receive('整理资料 [文件:fake.csv] 不要发给我')
    await enter(h)
    assert.equal((await call(h,{action:'list'})).count,0)
    assert.equal((await call(h,{action:'list',path:'fake.csv'})).code,'invalid_computer_action')
    assert.equal((await call(h,{action:'artifact',step:'f'.repeat(32),format:'pdf'})).code,'file_return_not_requested')
    const message=await call(h,{action:'report',title:'Example',body:'### Results\nTest only'})
    assert.equal(message.status,'done')
    adapter.deps.policy.adminUsers=[]
    assert.equal((await call(h,{action:'status'})).ok,false)
    assert.equal(h.calls.filter(c=>c.action.startsWith('send_')).length,0)
    await h.end()
  })
}
