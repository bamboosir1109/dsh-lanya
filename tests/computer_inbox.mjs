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

function isolatedPython(h,repo,adapter) {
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
save(p/'state.json',dict(revision=1,enabled=True,status='ready',actor=store.actor,version=VERSION))
`,base])
  const seen=[]
  adapter.readTrustedHelper = async (script, request) => {
    assert.equal(path.basename(script),'computer_tasks.py')
    assert.equal(request.cwd,h.directory)
    seen.push(structuredClone(request))
    const result=JSON.parse(py([path.join(base,'computer_tasks.py'),'--stdin-json'],JSON.stringify(request)))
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

export function registerComputerCases(fixture,repo) {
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
    const listed=await call(h,{action:'list'})
    assert.equal(listed.ok,true,JSON.stringify(listed))
    assert.equal(listed.items.length,1)
    assert.equal(listed.items[0].name,'linear.csv')
    const ids=[listed.items[0].id], read=await call(h,{action:'read',ids})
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
    assert.match(adapter.nativeCapabilityContext(h.agent),/不能操作本机/)
    for(const name of ['bash','pwsh','read','read_image','qq_send_image','qq_send_file','qq_send_voice',
        'unknown','qq_computer','qq_napcat_api','android_phone','life_activity','bili_reply','memory']) {
      assert.equal(deny(h,name),'qq_local_access_denied',name)
    }
    assert.equal((await call(h,{action:'list'})).code,'primary_private_request_required')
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
