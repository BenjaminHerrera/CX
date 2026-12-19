// Archive lifecycle fixtures. Native checks use disposable homes without providers.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {spawnSync} from 'node:child_process';
import {archiveSession,codexClient,listSessions} from '../container/cx-session-menu.mjs';
import ownership from '../container/cx-workflow-sessions.cjs';
import {removeSession} from '../container/cx-sessions.mjs';

const root=fs.mkdtempSync(path.join(os.tmpdir(),'cx22-archive-'));
const id='11111111-1111-4111-8111-111111111111';
const other='22222222-2222-4222-8222-222222222222';
let checks=0;
async function test(name,run) {await run();console.log('ok '+(++checks)+' - '+name);}
try {
  const claude=path.join(root,'claude');
  const project=path.join(claude,'projects','project');
  fs.mkdirSync(project,{recursive:true});
  const transcript=path.join(project,id+'.jsonl');
  const contents=JSON.stringify({type:'custom-title',sessionId:id,customTitle:'Archive fixture'})+'\n';
  fs.writeFileSync(transcript,contents);
  const index=path.join(project,'sessions-index.json');
  const indexData=JSON.stringify({originalPath:'/project',entries:[{sessionId:id,customTitle:'Original'}]});
  fs.writeFileSync(index,indexData);
  const claudeRows=()=>listSessions({claudeRoot:claude});
  await test('Claude archive survives a fresh helper and restores without touching native data',async()=>{
    let rows=await claudeRows();
    await archiveSession({agent:'claude',id,archived:true,root:claude,rows});
    await archiveSession({agent:'claude',id,archived:true,root:claude,rows:await claudeRows()});
    const result=spawnSync(process.execPath,['container/cx-session-menu.mjs'],{
      input:'{"op":"list"}\n',encoding:'utf8',env:{...process.env,CX_SESSION_CODEX_HISTORY:'',CX_SESSION_CLAUDE_HISTORY:claude},
    });
    assert.equal(result.status,0,result.stdout+result.stderr);
    rows=JSON.parse(result.stdout).rows;
    assert.equal(rows[0].archived,true);
    assert.equal(rows[0].id,id);
    assert.equal(rows[0].name,'Archive fixture');
    await archiveSession({agent:'claude',id,archived:false,root:claude,rows});
    assert.equal((await claudeRows())[0].archived,false);
    assert.equal(fs.readFileSync(transcript,'utf8'),contents);
    assert.equal(fs.readFileSync(index,'utf8'),indexData);
  });
  await test('authoritative workflow ownership blocks archive and direct removal without a projection',async()=>{
    ownership.claim({root:claude,agent:'claude',id,workflowId:other});
    assert(fs.existsSync(path.join(claude,'cx-live','workflow-'+other+'.json')));
    const rows=await claudeRows();
    await assert.rejects(archiveSession({agent:'claude',id,archived:true,root:claude,rows}),/owned by a workflow/);
    await assert.rejects(removeSession({id,agent:'claude',claudeRoot:claude,deferClaude:true}),/owned by a workflow/);
    assert.equal(fs.readFileSync(transcript,'utf8'),contents);
    ownership.release({root:claude,agent:'claude',id,workflowId:other});
    assert(!fs.existsSync(path.join(claude,'cx-live','workflow-'+other+'.json')));
  });
  await test('archive rejects unknown, running, unsafe and pending-deletion conversations',async()=>{
    const rows=await claudeRows();
    await assert.rejects(archiveSession({agent:'claude',id:other,archived:true,root:claude,rows}),/no longer exists/);
    await assert.rejects(archiveSession({agent:'claude',id,archived:true,root:claude,rows,protectedSessions:[{agent:'claude',id}]}),/running/);
    const archive=path.join(claude,'cx-archive',id+'.json');
    fs.unlinkSync(archive);fs.symlinkSync(transcript,archive);
    await assert.rejects(archiveSession({agent:'claude',id,archived:true,root:claude,rows}),/symlink/);
    fs.unlinkSync(archive);
    const live=path.join(claude,'cx-live');fs.mkdirSync(live,{recursive:true});fs.writeFileSync(path.join(live,'instance.json'),'{}');
    await removeSession({id,agent:'claude',claudeRoot:claude,deferClaude:true});
    await assert.rejects(archiveSession({agent:'claude',id,archived:false,root:claude,rows}),/pending deletion/);
    assert.equal((await claudeRows()).length,0);
    assert.equal(fs.readFileSync(transcript,'utf8'),contents);
  });
  const store=path.join(root,'codex');
  for(const dir of ['sessions/2026/11/15','archived_sessions','thread-writer-locks','sqlite'])fs.mkdirSync(path.join(store,dir),{recursive:true});
  for(const file of ['history.jsonl','session_index.jsonl'])fs.writeFileSync(path.join(store,file),'');
  const rollout=path.join(store,'sessions/2026/11/15',`rollout-2026-11-15T00-00-00-${id}.jsonl`);
  const timestamp='2026-11-15T00:00:00Z';
  const nativeData=[
    {timestamp,type:'session_meta',payload:{id,timestamp,cwd:'/project',originator:'codex-tui',cli_version:'0.174.0',source:'cli',model_provider:'openai'}},
    {timestamp,type:'event_msg',payload:{type:'user_message',message:'Archive preservation fixture',images:[],local_images:[],text_elements:[]}},
    {timestamp,type:'response_item',payload:{type:'message',role:'user',content:[{type:'input_text',text:'Archive preservation fixture'}]}},
  ].map(value=>JSON.stringify(value)).join('\n')+'\n';
  fs.writeFileSync(rollout,nativeData);
  await test('Codex uses exact-ID native RPCs and preserves CLI namespaces and failure outcomes',async()=>{
    const calls=[];
    const client={async rpc(method,params) {
      calls.push({method,params});
      if(method==='thread/read')return {thread:{id,path:rollout}};
      if(method==='thread/archive')throw Error('native writer busy');
      return {};
    }};
    const row={agent:'codex',id,archived:false};
    await assert.rejects(archiveSession({agent:'codex',id,archived:true,root:store,rows:[row],client}),/native writer busy/);
    assert.deepEqual(calls.map(call=>call.method),['thread/read','thread/archive']);
    assert.deepEqual(calls[1].params,{threadId:id});
    assert.equal(fs.readFileSync(rollout,'utf8'),nativeData);
    await assert.rejects(archiveSession({agent:'codex',id,archived:true,root:store,rows:[{agent:'claude',id}],client}),/no longer exists/);
    client.rpc=async()=>({thread:{id:other,path:rollout}});
    await assert.rejects(archiveSession({agent:'codex',id,archived:true,root:store,rows:[row],client}),/different conversation/);
    client.rpc=async()=>({thread:{id,path:'/outside/sessions/'+path.basename(rollout)}});
    await assert.rejects(archiveSession({agent:'codex',id,archived:true,root:store,rows:[row],client}),/Cannot verify/);
  });
  if(process.env.CX_NATIVE_HISTORY==='1')await test('native Codex archive and unarchive preserve UUID, title, and transcript contents',async()=>{
    const home=path.join(root,'native-home');
    let client=await codexClient(store,home);
    let original;
    try {
      let rows=await listSessions({codexRoot:store,client});
      assert.ok(rows.some(row=>row.id===id));
      await client.rpc('thread/name/set',{threadId:id,name:'Keep archive title'});
      rows=await listSessions({codexRoot:store,client});
      original=fs.readFileSync((await client.rpc('thread/read',{threadId:id,includeTurns:false})).thread.path,'utf8');
      await archiveSession({agent:'codex',id,archived:true,root:store,rows,client});
    } finally {await client.close();}
    client=await codexClient(store,home);
    try {
      let rows=await listSessions({codexRoot:store,client});
      assert.equal(rows.find(row=>row.id===id)?.archived,true);
      assert.equal(rows.find(row=>row.id===id)?.name,'Keep archive title');
      await archiveSession({agent:'codex',id,archived:false,root:store,rows,client});
      rows=await listSessions({codexRoot:store,client});
      assert.equal(rows.find(row=>row.id===id)?.archived,false);
      assert.equal(rows.find(row=>row.id===id)?.name,'Keep archive title');
      const result=await client.rpc('thread/read',{threadId:id,includeTurns:false});
      assert.equal(result.thread.id,id);
      assert.equal(fs.readFileSync(result.thread.path,'utf8'),original);
    } finally {await client.close();}
  });
  else console.log('SKIP native archive checks. Set CX_NATIVE_HISTORY=1.');
  console.log(checks+' archive checks passed.');
} finally {fs.rmSync(root,{recursive:true,force:true});}
