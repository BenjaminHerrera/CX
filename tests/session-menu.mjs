// Menu history discovery/names in disposable stores; never uses account homes.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
import {DatabaseSync} from 'node:sqlite';
import {zstdCompressSync} from 'node:zlib';
import {codexClient,compressedStarts,listSessions,readMessages,renameSession,clean,repairMenuPaths} from '../container/cx-session-menu.mjs';
import {removeSession} from '../container/cx-sessions.mjs';
const root=fs.mkdtempSync(path.join(path.dirname(fileURLToPath(import.meta.url)),'../.cx-test-menu-'));
const id='11111111-1111-4111-8111-111111111111',other='22222222-2222-4222-8222-222222222222';
let count=0;const test=async(name,fn)=>{await fn();console.log(`ok ${++count} - ${name}`);};
try {
  const codexRoot=path.join(root,'codex'),claudeRoot=path.join(root,'claude'),project=path.join(claudeRoot,'projects','fixture');
  fs.mkdirSync(codexRoot);fs.mkdirSync(project,{recursive:true});
  const transcript=path.join(project,id+'.jsonl');
  fs.writeFileSync(transcript,JSON.stringify({type:'user',message:{content:'Changing chat preview'}})+'\n'+JSON.stringify({type:'custom-title',sessionId:id,customTitle:'Native Name'})+'\n');
  fs.writeFileSync(path.join(project,'sessions-index.json'),JSON.stringify({originalPath:'/project',entries:[{sessionId:id,summary:'Never a name'}]}));
  const calls=[];
  const client={async rpc(method,params){calls.push({method,params});if(method==='thread/list')return params.cursor?{data:[{id:other,name:'Duplicate',updatedAt:1}],nextCursor:null}:{data:[{id,preview:'Changing Codex message',cwd:'/project',updatedAt:2}],nextCursor:'next'};return {};}};
  await test('native pagination and CLI namespaces keep duplicate UUIDs distinct',async()=>{
    const rows=await listSessions({codexRoot,claudeRoot,client});assert.equal(rows.length,3);
    assert.equal(rows.find(x=>x.agent==='codex'&&x.id===id).name,'Untitled Session [11111111]');
    assert.equal(rows.find(x=>x.agent==='claude').name,'Native Name');
    assert.ok(calls.some(x=>x.params.cursor==='next'));
    assert.ok(calls.some(x=>x.params.archived===true));
  });
  await test('Discord and terminal listings retain Claude creation time and later renames in long histories',async()=>{
    const saved=fs.readFileSync(transcript);
    const indexFile=path.join(project,'sessions-index.json'),savedIndex=fs.readFileSync(indexFile);
    const title=customTitle=>JSON.stringify({type:'custom-title',sessionId:id,customTitle})+'\n';
    const timestamp='2026-01-01T00:00:00Z';
    const opening=JSON.stringify({type:'user',message:{content:'x'.repeat(300000)},timestamp})+'\n';
    const reply=JSON.stringify({type:'assistant',message:{content:'x'.repeat(4096)}})+'\n';
    async function checkListing(expected) {
      const [terminal]=await listSessions({claudeRoot});
      assert.equal(terminal.created,Date.parse(timestamp)/1000);
      assert.equal(terminal.name,expected);
      assert.deepEqual(await listSessions({claudeRoot,includeInternal:true}),[terminal]);
    }
    fs.writeFileSync(indexFile,JSON.stringify({entries:[]}));
    fs.writeFileSync(transcript,title('Old title')+opening+title('New title'));
    await checkListing('New title');
    fs.appendFileSync(transcript,reply.repeat(75));
    await checkListing('New title');
    fs.writeFileSync(indexFile,JSON.stringify({entries:[{sessionId:id,customTitle:'Stale index'}]}));
    await checkListing('New title');
    fs.appendFileSync(transcript,title('Latest'));
    await checkListing('Latest');
    fs.writeFileSync(indexFile,savedIndex);
    fs.writeFileSync(transcript,saved);
  });
  await test('internal reviewer threads are hidden by source, with an explicit opt-in',async()=>{
    const guardian='33333333-3333-4333-8333-333333333333';
    const queries=[];
    const internalClient={async rpc(method,params){queries.push(params);return {data:[
      {id,name:'Guardian review',source:'cli'},
      {id:guardian,name:'Guardian review',source:{subagent:{other:'guardian_review'}}},
      {id:other,name:'A helper',source:'subAgentReview'}
    ],nextCursor:null};}};
    const visible=await listSessions({codexRoot,client:internalClient});
    assert.deepEqual(visible.map(x=>x.id),[id],'a real user conversation with the same name remains visible');
    assert.equal(visible[0].internal,false);
    assert.ok(queries.every(x=>!x.sourceKinds.includes('subAgentOther')));
    queries.length=0;
    const all=await listSessions({codexRoot,client:internalClient,includeInternal:true});
    assert.equal(all.length,3);assert.equal(all.find(x=>x.id===guardian).internal,true);
    assert.ok(queries.every(x=>x.sourceKinds.includes('subAgentOther')));
  });
  await test('assistants that decided a question of a queue are internal, and other untitled conversations are not',async()=>{
    const words='CX looks after a queue of issues, and #5 has stopped with a question.';
    const ids=[3,4,5,6,7,8].map(number=>String(number).repeat(8)+'-3333-4333-8333-333333333333');
    const codex={async rpc(){return {data:[{id:ids[0],source:'exec',preview:words},{id:ids[1],source:'exec',preview:'What does this mean: '+words},
      {id:ids[2],source:'cli',preview:words},{id:ids[3],source:'exec'},{id:ids[4],source:'exec',preview:words,name:'Kept'},{id:ids[5],source:'exec',preview:words}],nextCursor:null};}};
    const claude=path.join(path.dirname(codexRoot),'decides'),folder=path.join(claude,'projects/x');fs.mkdirSync(folder,{recursive:true,mode:0o700});
    const write=(id,...rows)=>fs.writeFileSync(path.join(folder,id+'.jsonl'),rows.map(row=>JSON.stringify(row)).join('\n')+'\n',{mode:0o600});
    const user=content=>({type:'user',message:{content}});
    write(ids[0],{type:'queue-operation'},user([{type:'text',text:words}]));write(ids[1],user('Look at this'),user(words));
    write(ids[2],user(words),{type:'custom-title',sessionId:ids[2],customTitle:'Kept'});write(ids[3],user(words));write(ids[5],user(words));
    for(const root of [codexRoot,claude]){const dir=path.join(root,'cx-names');fs.mkdirSync(dir,{recursive:true,mode:0o700});fs.writeFileSync(path.join(dir,ids[5]+'.json'),JSON.stringify({name:'Renamed in CX'}),{mode:0o600});}
    const shown=rows=>rows.map(row=>row.agent[1]+ids.indexOf(row.id)).sort();
    assert.deepEqual(shown(await listSessions({codexRoot,client:codex,claudeRoot:claude})),['l1','l2','l5','o1','o2','o3','o4','o5']);
    const all=await listSessions({codexRoot,client:codex,claudeRoot:claude,includeInternal:true});
    assert.equal(all.length,11);fs.rmSync(path.join(codexRoot,'cx-names',ids[5]+'.json'));assert.deepEqual(shown(all.filter(row=>row.internal)),['l0','l3','o0']);
  });
  await test('a pending workflow start guards native and local renames for both CLIs',async()=>{
    for(const agent of ['codex','claude']){
      const root=path.join(path.dirname(codexRoot),'rename-'+agent);
      const claims=path.join(root,'cx-workflow-owned'),marker=path.join(claims,other+'.starting');
      const file=path.join(root,agent==='codex'?'sessions/rollout-'+id+'.jsonl':'projects/fixture/'+id+'.jsonl');
      fs.mkdirSync(claims,{recursive:true,mode:0o700});
      fs.mkdirSync(path.dirname(file),{recursive:true});
      fs.writeFileSync(marker,'{}');
      fs.writeFileSync(file,'');
      const request={agent,id,value:'Rename',root,client,rows:[{agent,id}]};
      const before=calls.length;
      await assert.rejects(renameSession(request),/starting/);
      assert.equal(calls.length,before);
      assert.ok(!fs.existsSync(path.join(root,'cx-names',id+'.json')));
      const later=new Date(Date.now()+10000);
      fs.utimesSync(marker,later,later);
      await renameSession(request);
      assert.ok(!fs.existsSync(path.join(claims,'.mutation')));
    }
  });
  await test('explicit Unicode names persist over new messages/native titles and CLI restarts',async()=>{
    let rows=await listSessions({codexRoot,claudeRoot,client});
    const before=fs.readFileSync(transcript,'utf8');
    await renameSession({agent:'claude',id,value:'計画 🐈',root:claudeRoot,rows});
    assert.equal(fs.readFileSync(transcript,'utf8'),before);
    fs.appendFileSync(transcript,JSON.stringify({type:'custom-title',sessionId:id,customTitle:'A later imported title'})+'\n');
    rows=await listSessions({codexRoot,claudeRoot,client});assert.equal(rows.find(x=>x.agent==='claude').name,'計画 🐈');
    assert.equal(rows.find(x=>x.agent==='codex'&&x.id===id).name,'Untitled Session [11111111]');
    await renameSession({agent:'codex',id,value:'Duplicate',root:codexRoot,client,rows});
    assert.ok(calls.some(x=>x.method==='thread/name/set'&&x.params.threadId===id&&x.params.name==='Duplicate'));
    rows=await listSessions({codexRoot,claudeRoot,client});assert.equal(rows.filter(x=>x.name==='Duplicate').length,2);
  });
  await test('stale IDs, terminal escapes and symlinked metadata cannot be renamed',async()=>{
    const rows=await listSessions({codexRoot,claudeRoot,client});
    for(const value of ['','evil\x1b[31m','spoof\u202e'])await assert.rejects(renameSession({agent:'claude',id,value,root:claudeRoot,rows}));
    await assert.rejects(renameSession({agent:'claude',id:other,value:'stale',root:claudeRoot,rows}));
    assert.equal(clean('evil\x1b[31m').includes('\x1b'),false);
    const file=path.join(claudeRoot,'cx-names',id+'.json');fs.unlinkSync(file);fs.symlinkSync(transcript,file);
    await assert.rejects(listSessions({claudeRoot}),/symlink/);fs.unlinkSync(file);
  });
  await test('Claude writer leases and deletion locks protect active histories',async()=>{
    const live=path.join(claudeRoot,'cx-live');fs.mkdirSync(live);fs.writeFileSync(path.join(live,'instance.json'),'{}');
    await assert.rejects(removeSession({id,agent:'claude',claudeRoot}),/writing/);assert.ok(fs.existsSync(transcript));
    fs.rmSync(live,{recursive:true});
    const lock=path.join(claudeRoot,'cx-delete-lock');fs.mkdirSync(lock);
    await assert.rejects(removeSession({id,agent:'claude',claudeRoot}));assert.ok(fs.existsSync(lock));assert.ok(fs.existsSync(transcript));
    fs.rmdirSync(lock);await removeSession({id,agent:'claude',claudeRoot});assert.equal(fs.existsSync(transcript),false);
    assert.equal(fs.existsSync(lock),false);
  });
  await test('menu deletion restores stable Codex paths in a fresh helper for active and archived sessions',async()=>{
    const store=path.join(root,'remove-history'),home=path.join(root,'remove-home'),bin=path.join(root,'remove-bin');
    fs.mkdirSync(bin);
    for(const name of ['sessions','archived_sessions','sqlite','thread-writer-locks'])fs.mkdirSync(path.join(store,name),{recursive:true});
    for(const name of ['history.jsonl','session_index.jsonl'])fs.writeFileSync(path.join(store,name),'');
    const relative=(uuid,archived)=>`${archived?'archived_sessions':'sessions'}/rollout-2026-11-15T00-00-00-${uuid}.jsonl`;
    const active=relative(id,false),archived=relative(other,true);
    for(const [file,uuid] of [[active,id],[archived,other]])
      fs.writeFileSync(path.join(store,file),JSON.stringify({type:'session_meta',payload:{id:uuid}})+'\n');
    const rows=[{id,path:active,archived:false},{id:other,path:archived,archived:true}];
    fs.writeFileSync(path.join(bin,'codex'),'#!'+process.execPath+'\n'+`
const fs=require('node:fs'),path=require('node:path'),readline=require('node:readline');
const rows=JSON.parse(process.env.CX_TEST_ROWS),home=process.env.CX_TEST_STABLE_HOME;
readline.createInterface({input:process.stdin}).on('line',line=>{
  const message=JSON.parse(line);if(!message.id)return;
  fs.appendFileSync(process.env.CX_TEST_CALLS,JSON.stringify({method:message.method,params:message.params,home:process.env.CODEX_HOME})+'\\n');
  const row=rows.find(row=>row.id===message.params.threadId);
  let result={};
  if(message.method==='thread/list')result={data:rows.filter(row=>row.archived===message.params.archived).map(row=>({id:row.id,cwd:'/',updatedAt:1})),nextCursor:null};
  if(message.method==='thread/read')result={thread:{id:row.id,path:path.join(home,row.path)}};
  if(message.method==='thread/delete')fs.unlinkSync(path.join(home,row.path));
  console.log(JSON.stringify({id:message.id,result}));
});\n`,{mode:0o755});
    const env={...process.env,PATH:bin+path.delimiter+process.env.PATH,CX_SESSION_CODEX_HISTORY:store,
      CX_SESSION_CLAUDE_HISTORY:'',CX_SESSION_CODEX_HOME:home,CX_TEST_STABLE_HOME:home,CX_TEST_ROWS:JSON.stringify(rows),CX_TEST_CALLS:path.join(root,'remove-calls')};
    const request=req=>{
      const result=spawnSync(process.execPath,['container/cx-session-menu.mjs'],{
        input:JSON.stringify(req)+'\n',encoding:'utf8',env,timeout:5000,
      });
      assert.equal(result.status,0,result.stdout+result.stderr);
      return JSON.parse(result.stdout);
    };
    assert.equal(request({op:'list'}).rows.length,2,fs.existsSync(env.CX_TEST_CALLS)?fs.readFileSync(env.CX_TEST_CALLS,'utf8'):'Fixture CLI was not called');
    // Both menu and command callers use these helpers. Each successful
    // mutation replaces one private marker. Reads never publish changes.
    env.CX_SESSION_CLAUDE_HISTORY=claudeRoot;
    fs.writeFileSync(transcript,'{}\n');
    for(const [agent,history] of [['codex',store],['claude',claudeRoot]]){
      const marker=path.join(history,'.cx-session-change');
      let previous;
      for(const op of ['rename','archive','restore']){
        assert.equal(request({op,agent,id,value:'Updated'}).ok,true);
        const stat=fs.statSync(marker);
        assert.equal(stat.mode&0o777,0o600);
        assert.notEqual(stat.ino,previous);
        previous=stat.ino;
      }
    }
    const absent=[['codex',other],['claude',other]];
    env.CX_TEST_ROWS='[]'; // A native filter hides real Codex rollouts.
    const check=()=>request({op:'list',includeInternal:true,checkAbsent:absent}).absent;
    assert.deepEqual(check(),[['claude',other]]);
    env.CX_SESSION_CLAUDE_HISTORY='';
    assert.deepEqual(check(),[]);
    env.CX_TEST_ROWS=JSON.stringify(rows);
    for(const row of rows){
      // Every menu operation starts a new container with an empty /codex-home tmpfs.
      fs.rmSync(home,{recursive:true});fs.mkdirSync(home);
      assert.deepEqual(request({op:'remove',agent:'codex',id:row.id}),{ok:true});
      assert.equal(fs.existsSync(path.join(store,row.path)),false);
      if(row.id===id)assert.ok(fs.existsSync(path.join(store,archived)));
    }
    env.CX_TEST_ROWS='[]';
    assert.deepEqual(check(),[['codex',other]]);
    const deletes=fs.readFileSync(env.CX_TEST_CALLS,'utf8').trim().split('\n').map(line=>JSON.parse(line)).filter(call=>call.method==='thread/delete');
    assert.deepEqual(deletes.map(call=>call.params.threadId),[id,other]);
    assert.ok(deletes.every(call=>call.home===home));
  });
  await test('compressed rollouts of workers name their first folder',async()=>{
    const store=path.join(root,'starts'),day=path.join(store,'sessions/2026/12/01'),archive=path.join(store,'archived_sessions');
    fs.mkdirSync(day,{recursive:true});fs.mkdirSync(archive,{recursive:true});
    const ids=[...'123456789'].map(digit=>digit.repeat(8)+'-3333-4333-8333-333333333333');
    const write=(dir,id,payload,{suffix='',plain=false}={})=>{
      const lines=JSON.stringify({type:'session_meta',payload:{id,source:'exec',cwd:'/work/'+ids.indexOf(id),...payload}})+'\n'+JSON.stringify({type:'turn_context',payload:{cwd:'/later'}})+'\n';
      const file=path.join(dir,`rollout-2026-12-01T00-00-00-${id}${suffix}.jsonl`);
      fs.writeFileSync(plain?file:file+'.zst',plain?lines:zstdCompressSync(lines));return file;
    };
    write(day,ids[0],{base_instructions:{text:'x'.repeat(200000)}});
    write(archive,ids[1],{source:{subagent:{other:'review'}}},{suffix:'_'+other});
    write(day,ids[2],{source:'cli'});                                       // With a terminal, so it belongs to the user.
    write(day,ids[3]);write(archive,ids[3]);                                // Two files for one conversation
    write(day,ids[4]);write(day,ids[4],{},{plain:true});                    // The bot reads the plain one.
    write(day,ids[5],{id:other});                                           // Another conversation
    fs.writeFileSync(write(day,ids[6])+'.zst','Not a Zstandard frame');
    fs.symlinkSync(write(archive,ids[7])+'.zst',path.join(store,'link'));fs.renameSync(path.join(store,'link'),write(archive,ids[7])+'.zst');
    write(day,ids[8],{base_instructions:{text:'x'.repeat(5000000)}});       // Larger than any real header
    const expected={[ids[0]]:'/work/0',[ids[1]]:'/work/1'};
    assert.deepEqual(await compressedStarts(store),expected);
    // What was read once is not opened again, as long as its size and time are the same.
    const opened=[],real=fs.createReadStream;
    fs.createReadStream=(file,...rest)=>{opened.push(path.basename(file));return real(file,...rest);};
    try {
      assert.deepEqual(await compressedStarts(store),expected);assert.deepEqual(opened,[]);
      const other=write(day,ids[0],{cwd:'/work/new'})+'.zst';
      assert.deepEqual(await compressedStarts(store),{...expected,[ids[0]]:'/work/new'});assert.deepEqual(opened,[path.basename(other)]);
      fs.rmSync(other);opened.length=0;
      assert.deepEqual(await compressedStarts(store),{[ids[1]]:'/work/1'});assert.deepEqual(opened,[]);
      const cache=path.join(store,'cx-compressed-starts.json');
      assert.equal(fs.statSync(cache).mode&0o777,0o600);assert.ok(!fs.readFileSync(cache,'utf8').includes(ids[0]));
      // A damaged or foreign cache is read again and never followed.
      const outside=path.join(root,'outside.json');fs.writeFileSync(outside,'keep');
      for(const damage of [()=>fs.writeFileSync(cache,'null'),()=>fs.writeFileSync(cache,'{"x'),()=>{fs.rmSync(cache);fs.symlinkSync(outside,cache);}]) {
        damage();assert.deepEqual(await compressedStarts(store),{[ids[1]]:'/work/1'});
      }
      assert.equal(fs.readFileSync(outside,'utf8'),'keep');assert.ok(fs.lstatSync(cache).isFile());
      assert.deepEqual(fs.readdirSync(store).filter(name=>name.startsWith('.cx-')),[]);
    } finally {fs.createReadStream=real;}
    assert.deepEqual(await compressedStarts(path.join(root,'nowhere')),{});
  });
  await test('repair skips corrupt or truncated rollouts and requires a verified full ID',async()=>{
    const store=path.join(root,'repair'),home=path.join(root,'stable'),dir=path.join(store,'archived_sessions');
    fs.mkdirSync(dir,{recursive:true});fs.mkdirSync(path.join(store,'sqlite'));
    const dbFile=path.join(store,'sqlite/state_5.sqlite'),db=new DatabaseSync(dbFile);
    const relative=uuid=>`archived_sessions/rollout-2026-11-15T00-00-00-${uuid}.jsonl.zst`;
    const stale=uuid=>'/tmp/cx-menu-gone01/codex/'+relative(uuid);
    for(const uuid of [id,other]) {
      fs.writeFileSync(path.join(store,relative(uuid)),zstdCompressSync(
        JSON.stringify({type:'session_meta',payload:{id}})+'\n'));
    }
    try {
      db.exec('CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, title TEXT)');
      const add=db.prepare('INSERT INTO threads VALUES (?, ?, ?)');
      const unrelated='33333333-3333-4333-8333-333333333333';
      const traversal='44444444-4444-4444-8444-444444444444';
      const symlink='55555555-5555-4555-8555-555555555555';
      const corrupt='66666666-6666-4666-8666-666666666666';
      const truncated='77777777-7777-4777-8777-777777777777';
      fs.writeFileSync(path.join(store,relative(corrupt)),'Not a Zstandard frame');
      const compressed=zstdCompressSync(JSON.stringify({type:'session_meta',payload:{id:truncated}})+'\n');
      fs.writeFileSync(path.join(store,relative(truncated)),compressed.subarray(0,5));
      fs.writeFileSync(path.join(root,'outside.zst'),zstdCompressSync(
        JSON.stringify({type:'session_meta',payload:{id:symlink}})+'\n'));
      fs.symlinkSync(path.join(root,'outside.zst'),path.join(store,relative(symlink)));
      add.run(corrupt,stale(corrupt),'Corrupt frame');
      add.run(truncated,stale(truncated),'Truncated frame');
      add.run(id,stale(id),'Keep this title');add.run(other,stale(other),'Wrong metadata ID');
      add.run(unrelated,'/some/other/history.jsonl','Other store');
      add.run(traversal,'/tmp/cx-menu-gone01/codex/sessions/../'+relative(traversal),'Traversal');
      add.run(symlink,stale(symlink),'Symlink');
      await repairMenuPaths(store,home);
      await repairMenuPaths(store,home);
      const read=db.prepare('SELECT * FROM threads WHERE id=?');
      assert.equal(read.get(id).rollout_path,path.join(home,relative(id)));
      assert.equal(read.get(id).title,'Keep this title');
      assert.equal(read.get(other).rollout_path,stale(other));
      assert.equal(read.get(unrelated).rollout_path,'/some/other/history.jsonl');
      assert.match(read.get(traversal).rollout_path,/sessions\/\.\.\//);
      assert.equal(read.get(symlink).rollout_path,stale(symlink));
      assert.equal(read.get(corrupt).rollout_path,stale(corrupt));
      assert.equal(read.get(truncated).rollout_path,stale(truncated));
    } finally {db.close();}
  });
  if(process.env.CX_NATIVE_HISTORY==='1')await test('native Codex listing and naming use supported RPCs without model requests',async()=>{
    const nativeRoot=path.join(root,'native');
    for(const name of ['sessions/2026/11/15','archived_sessions','thread-writer-locks','sqlite'])fs.mkdirSync(path.join(nativeRoot,name),{recursive:true});
    for(const name of ['history.jsonl','session_index.jsonl'])fs.writeFileSync(path.join(nativeRoot,name),'');
    const timestamp='2026-11-15T00:00:00Z';
    const relative=threadId=>`sessions/2026/11/15/rollout-2026-11-15T00-00-00-${threadId}.jsonl`;
    const writeTranscript=threadId=>fs.writeFileSync(path.join(nativeRoot,relative(threadId)),[
      {timestamp,type:'session_meta',payload:{id:threadId,timestamp,cwd:root,originator:'codex-tui',cli_version:'0.169.0',source:'cli',model_provider:'openai'}},
      {timestamp,type:'event_msg',payload:{type:'user_message',message:'Menu fixture',images:[],local_images:[],text_elements:[]}},
      {timestamp,type:'response_item',payload:{type:'message',role:'user',content:[{type:'input_text',text:'Menu fixture'}]}}
    ].map(x=>JSON.stringify(x)).join('\n')+'\n');
    writeTranscript(other);
    writeTranscript(id);
    const client=await codexClient(nativeRoot,path.join(root,'native-work'));
    try {
      const rows=await listSessions({codexRoot:nativeRoot,client});assert.ok(rows.some(x=>x.id===id),'Native listing must discover the fixture');
      await renameSession({agent:'codex',id,value:'Native Menu Name',root:nativeRoot,client,rows});
      const page=await client.rpc('thread/list',{limit:100,modelProviders:[],currentAccountOnly:false});
      assert.equal(page.data.find(x=>x.id===id)?.name,'Native Menu Name');
    } finally {await client.close();}
    const home=path.join(root,'native-work');
    const db=new DatabaseSync(path.join(nativeRoot,'sqlite',
      fs.readdirSync(path.join(nativeRoot,'sqlite')).find(name=>/^state_\d+\.sqlite$/.test(name))));
    try {
      const read=db.prepare('SELECT rollout_path FROM threads WHERE id=?');
      const original=read.get(id).rollout_path;
      assert.ok(original.startsWith(home+'/sessions/'));
      const launch=()=>{
        // A new utility container has an empty tmpfs at the same path.
        fs.rmSync(home,{recursive:true,force:true});
        const result=spawnSync(process.execPath,['container/cx-session-menu.mjs'],{
          encoding:'utf8',input:'{"op":"list"}\n',timeout:15000,
          env:{...process.env,CX_SESSION_CODEX_HISTORY:nativeRoot,CX_SESSION_CODEX_HOME:home}
        });
        assert.equal(result.status,0,result.stdout+result.stderr);
        assert.ok(JSON.parse(result.stdout).rows.some(row=>row.id===id));
        assert.equal(read.get(id).rollout_path,original);
      };
      launch();launch();
      assert.ok(read.get(other),'Native listing must index the second fixture');
      const corruptRelative=relative(other)+'.zst';
      fs.unlinkSync(path.join(nativeRoot,relative(other)));
      fs.writeFileSync(path.join(nativeRoot,corruptRelative),'Not a Zstandard frame');
      const corruptPath='/tmp/cx-menu-gone99/codex/'+corruptRelative;
      const stale=db.prepare('UPDATE threads SET rollout_path=? WHERE id=?');
      stale.run(corruptPath,other);
      stale.run('/tmp/cx-menu-gone99/codex/'+path.relative(home,original),id);
      launch();launch();
      assert.equal(read.get(other).rollout_path,corruptPath);
    } finally {db.close();}
  });
  if(process.env.CX_NATIVE_HISTORY==='1')await test('native menu deletion removes active and archived chats after a fresh helper launch',async()=>{
    for(const archived of [false,true]) {
      const store=path.join(root,`native-remove-${archived}`),home=path.join(root,`native-remove-home-${archived}`);
      for(const name of ['sessions','archived_sessions','sqlite','thread-writer-locks'])fs.mkdirSync(path.join(store,name),{recursive:true});
      for(const name of ['history.jsonl','session_index.jsonl'])fs.writeFileSync(path.join(store,name),'');
      const relative=uuid=>`${archived?'archived_sessions':'sessions'}/rollout-2026-11-15T00-00-00-${uuid}.jsonl`;
      const timestamp='2026-11-15T00:00:00Z';
      for(const uuid of [id,other])fs.writeFileSync(path.join(store,relative(uuid)),[
        {timestamp,type:'session_meta',payload:{id:uuid,timestamp,cwd:root,originator:'codex-tui',cli_version:'0.169.0',source:'cli',model_provider:'openai'}},
        {timestamp,type:'event_msg',payload:{type:'user_message',message:'Disposable deletion fixture',images:[],local_images:[],text_elements:[]}},
        {timestamp,type:'response_item',payload:{type:'message',role:'user',content:[{type:'input_text',text:'Disposable deletion fixture'}]}}
      ].map(row=>JSON.stringify(row)).join('\n')+'\n');
      const env={PATH:process.env.PATH,HOME:home,CODEX_HOME:home,CODEX_SQLITE_HOME:path.join(store,'sqlite'),
        CX_SESSION_CODEX_HISTORY:store,CX_SESSION_CODEX_HOME:home,
        HTTP_PROXY:'http://127.0.0.1:9',HTTPS_PROXY:'http://127.0.0.1:9',ALL_PROXY:'http://127.0.0.1:9'};
      const request=req=>{
        const result=spawnSync(process.execPath,['container/cx-session-menu.mjs'],{
          input:JSON.stringify(req)+'\n',encoding:'utf8',env,timeout:15000,
        });
        assert.equal(result.status,0,result.stdout+result.stderr);
        return JSON.parse(result.stdout);
      };
      const rows=request({op:'list'}).rows;
      assert.ok(rows.some(row=>row.id===id&&row.archived===archived));
      const state=path.join(store,'sqlite',fs.readdirSync(path.join(store,'sqlite')).find(file=>/^state_\d+\.sqlite$/.test(file)));
      const storedPath=()=>{
        const db=new DatabaseSync(state,{readOnly:true});
        try{return db.prepare('SELECT rollout_path FROM threads WHERE id=?').get(id)?.rollout_path;}
        finally{db.close();}
      };
      assert.equal(storedPath(),path.join(home,relative(id)));
      // The next Docker helper has an empty tmpfs at the very same home path.
      fs.rmSync(home,{recursive:true});fs.mkdirSync(home);
      assert.deepEqual(request({op:'remove',agent:'codex',id}),{ok:true});
      assert.equal(fs.existsSync(path.join(store,relative(id))),false);
      assert.equal(storedPath(),undefined);
      assert.ok(fs.existsSync(path.join(store,relative(other))));
      assert.ok(request({op:'list'}).rows.some(row=>row.id===other));
    }
  });
  await test('the last messages leave out tools, reminders and agents',async()=>{
    const root=path.join(codexRoot,'..','claude-messages'),dir=path.join(root,'projects','p');fs.mkdirSync(dir,{recursive:true});
    const line=(type,content,extra={})=>JSON.stringify({type,sessionId:id,uuid:'u',timestamp:'2026-12-25T10:00:00Z',message:{content},...extra});
    fs.writeFileSync(path.join(dir,id+'.jsonl'),[
      line('user','First'),line('assistant',[{type:'thinking',thinking:'hidden'},{type:'text',text:'One'},{type:'tool_use',name:'Bash',input:{command:'hidden'}}]),
      line('user',[{type:'tool_result',content:'hidden'}]),line('user','<command-name>/hidden</command-name>'),line('user','hidden',{isMeta:true}),
      line('assistant',[{type:'text',text:'hidden'}],{isSidechain:true}),'not json "user"',
      // Claude Code marks an update between two steps that it saves as thinking.
      line('assistant',[{type:'thinking',thinking:'hidden'}],{thinkingDisplay:'summarized'}),line('assistant',[{type:'thinking',thinking:''}],{thinkingDisplay:'updates'}),
      line('assistant',[{type:'thinking',thinking:'Update'}],{thinkingDisplay:'updates'}),
      line('user',[{type:'text',text:'Second <system-reminder>hidden</system-reminder>\n\n<pasted_content id="07d2">\na\nb\n</pasted_content id="07d2">\n'}]),line('assistant',[{type:'text',text:'x'.repeat(7000)}]),
    ].join('\n')+'\n');
    const all=await readMessages({agent:'claude',id,claudeRoot:root});
    assert.deepEqual(all.rows.map(row=>[row.role,row.text.slice(0,6)]),[['user','First'],['assistant','One'],['assistant','Update'],['user','Second'],['assistant','xxxxxx']]);
    assert.equal(all.more,false);assert.equal(all.rows[4].cut,true);assert.equal(all.rows[0].at,Date.parse('2026-12-25T10:00:00Z')/1000);
    const part=await readMessages({agent:'claude',id,claudeRoot:root,limit:2,skip:1});
    assert.deepEqual([part.more,part.rows.map(row=>row.text)],[true,['Update','Second \na\nb']]);
    const turns=[5,4,3,2,1].map(n=>({startedAt:n,items:[{type:'userMessage',id:'q'+n,content:[{type:'text',text:'q'+n}]},{type:'commandExecution',id:'c'},{type:'agentMessage',id:'a'+n,text:'a'+n}]}));
    const pages={async rpc(method,params){assert.equal(method,'thread/turns/list');const at=Number(params.cursor??0);return {data:turns.slice(at,at+2),nextCursor:at+2<turns.length?String(at+2):null};}};
    const codex=await readMessages({agent:'codex',id,client:pages,limit:3});
    assert.deepEqual([codex.more,codex.rows.map(row=>row.text)],[true,['a4','q5','a5']]);
    assert.deepEqual((await readMessages({agent:'codex',id,client:pages,limit:50})).rows.map(row=>row.text),['q1','a1','q2','a2','q3','a3','q4','a4','q5','a5']);
    await assert.rejects(readMessages({agent:'claude',id:other,claudeRoot:root}),/no longer exists/);
    await assert.rejects(readMessages({agent:'claude',id,claudeRoot:root,limit:500}),/Invalid message range/);
  });
  console.log(`${count} menu backend checks passed; no provider calls.`);
} finally {fs.rmSync(root,{recursive:true,force:true});}
