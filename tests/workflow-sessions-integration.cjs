#!/usr/bin/env node
'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path'),net=require('node:net');
const {spawn,spawnSync}=require('node:child_process'),{randomUUID}=require('node:crypto');
const runtime=require('../container/cx-workflow'),ownership=require('../container/cx-workflow-sessions.cjs');
const parentEnv={...process.env};
const temporary=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'wh-'));
const home=path.join(temporary,'state'),bin=path.join(temporary,'bin'),repo=path.join(temporary,'repo'),projection=path.join(temporary,'projection');
for(const dir of [home,bin,repo,projection])fs.mkdirSync(dir,{mode:0o700});
const git=args=>{const r=spawnSync('git',['-C',repo,...args],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);return r.stdout.trim();};
git(['init','-q']);git(['config','user.name','Fixture']);git(['config','user.email','fixture@example.invalid']);fs.writeFileSync(path.join(repo,'source'),'fixture');git(['add','.']);git(['commit','-qm','Initial']);const head=git(['rev-parse','HEAD']);
process.env.CX_WORKFLOW_HOME=home;process.env.CX_WORKFLOW_PROJECTION_DIR=projection;process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);process.env.CX_ACCOUNT='fixture';process.env.CX_AUTH_MODE='subscription';process.env.CX_AGENT='codex';
for(const cli of ['codex','claude']){const root=path.join(temporary,cli+'-history');fs.mkdirSync(root,{mode:0o700});process.env['CX_WORKFLOW_'+cli.toUpperCase()+'_HISTORY']=root;}
process.env.CX_HOOK_INPUTS=path.join(temporary,'inputs');process.env.CX_HOOK_GATE=path.join(temporary,'gate');process.env.CX_HOOK_HEAD=head;
const fake=String.raw`#!/usr/bin/env node
const fs=require('node:fs'),{randomUUID}=require('node:crypto'),path=require('node:path');
const cli=path.basename(process.argv[1]);
if(process.argv.includes('--version')){console.log(cli+' fixture');process.exit();}
if(process.argv.includes('--help')){console.log(cli==='codex'?'--json resume':'--print --output-format --resume '+(process.env.CX_HOOK_OLD?'':'--session-id'));process.exit();}
let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{
 const args=process.argv.slice(2),index=args.indexOf(cli==='codex'?'resume':'--resume');
 const assigned=args.indexOf('--session-id');const id=index>=0?args[index+1]:assigned>=0?args[assigned+1]:randomUUID();
 fs.appendFileSync(process.env.CX_HOOK_INPUTS,JSON.stringify({cli,args,input,id})+'\n');
 if(process.env.CX_HOOK_DIRTY&&input.includes('role implementer.'))fs.writeFileSync(process.env.CX_HOOK_DIRTY,'Interrupted implementation work');
 if(process.env.CX_HOOK_FAIL)process.exit(1);
 const text=input.includes('role coordinator.')?JSON.stringify({action:process.env.CX_HOOK_ACTION||'wait',head:process.env.CX_HOOK_HEAD,summary:'Bounded fixture decision',feedback:''}):'Fixture implementation';
 const done=()=>{if(cli==='codex')console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text}}));else console.log(JSON.stringify({session_id:id,result:text}));};
 if(cli==='codex')console.log(JSON.stringify({type:'thread.started',thread_id:id}));
 if(cli==='codex'&&process.env.CX_HOOK_OUTPUT_BYTES)for(let n=Number(process.env.CX_HOOK_OUTPUT_EVENTS||1);n>0;n--)console.log(JSON.stringify({type:'item.completed',item:{type:'command_execution',aggregated_output:'RAW_TOOL_TRANSCRIPT_MARKER'+ 'x'.repeat(Number(process.env.CX_HOOK_OUTPUT_BYTES))}}));
 if(process.env.CX_HOOK_STREAM){const timer=setInterval(()=>{if(fs.existsSync(process.env.CX_HOOK_GATE)){clearInterval(timer);done();}},10);}else done();
});
`;
for(const cli of ['codex','claude'])fs.writeFileSync(path.join(bin,cli),fake,{mode:0o700});
const githubCalls=path.join(temporary,'github-calls');
fs.writeFileSync(path.join(bin,'gh'),`#!/usr/bin/env node\nrequire('node:fs').appendFileSync(${JSON.stringify(githubCalls)},'unexpected call\\n');process.exit(42);\n`,{mode:0o700});
assert.equal(spawnSync(path.join(bin,'codex'),['--version'],{encoding:'utf8'}).status,0,'Executable fixture required; never fall back to installed CLI');
process.env.PATH=bin+path.delimiter+process.env.PATH;
function state(platform='codex'){
 process.env.CX_AGENT=platform;const id=randomUUID();fs.mkdirSync(path.join(home,id),{mode:0o700});
 const value={id,revision:1,identity:runtime.captureIdentity(platform),base:head,worktree:repo,brief:{task:'fixture-'+id,objective:'Fixture',repository:repo,base:head,platform,scope:['Fixture'],exclusions:[],constraints:[],acceptance:['Fixture reviewed'],decisions:[],actions:['implement'],checks:[],limits:{retries:0}},status:'ready',next:'review',coordinator:null,decisions:'',corrections:0,active:{id:randomUUID(),phase:'review'},pending:[],seen:[]};
 write(value);return value;
}
function file(s){return path.join(home,s.id,'state.json');}
function write(s){fs.writeFileSync(file(s),JSON.stringify(s),{mode:0o600});}
function rows(){return fs.existsSync(process.env.CX_HOOK_INPUTS)?fs.readFileSync(process.env.CX_HOOK_INPUTS,'utf8').split('\n').slice(0,-1).filter(Boolean).map(JSON.parse):[];}
const history=cli=>process.env['CX_WORKFLOW_'+cli.toUpperCase()+'_HISTORY'];
const claims=(cli,s)=>{const dir=path.join(history(cli),'cx-workflow-owned');return fs.existsSync(dir)?fs.readdirSync(dir).filter(name=>name.endsWith('.json')&&ownership.record(path.join(dir,name)).workflowId===s.id):[];};
const starts=(cli,s)=>{const dir=path.join(history(cli),'cx-workflow-owned');return fs.existsSync(dir)?fs.readdirSync(dir).filter(name=>name.endsWith('.starting')&&ownership.record(path.join(dir,name)).workflowId===s.id):[];};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function quiet(fn){const log=console.log;console.log=()=>{};try{return await fn();}finally{console.log=log;}}
async function restartService(s,instance){
 // Keep host-control.sock within the Unix socket limit under a workflow TMPDIR.
 const cwd=process.cwd();process.chdir(home);
 try{
  const service=require('../container/cx-workflow-service.cjs').startService({root:s.id,id:s.id,instance,spawnChild(){throw Error('A restarted workflow must remain idle');}});
  try{await service.ready;return JSON.parse(fs.readFileSync(file(s)));}finally{await new Promise(resolve=>service.server.close(resolve));}
 }finally{process.chdir(cwd);}
}
async function assertLiveWorkerBlocksRecovery(interrupted){
 const refusal=new RegExp(`Workflow child remains alive|Recorded worker group ${interrupted.active.pid} is still alive.*--stop-leftovers`);
 await assert.rejects(runtime.main(['recover',interrupted.id,'--reconciled']),refusal);
}
async function killRuntimeAt(s,predicate,environment={}){
 const hook=path.join(temporary,'kill-'+s.id+'.cjs');
 fs.writeFileSync(hook,`const fs=require('node:fs'),rename=fs.renameSync;fs.renameSync=function(from,to){const result=rename.call(fs,from,to);if(to===${JSON.stringify(file(s))}){const state=JSON.parse(fs.readFileSync(to));if((${predicate})(state))process.kill(process.pid,'SIGKILL');}return result;};`);
 const child=spawn(process.execPath,['--require',hook,path.resolve(__dirname,'../container/cx-workflow'),'run',s.id],{env:{...process.env,...environment},stdio:'ignore'});
 const exited=new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>resolve(signal));});
 let timer,succeeded=false;
 try{
  const signal=await Promise.race([exited,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Crash boundary not reached')),10000);})]);
  assert.equal(signal,'SIGKILL','Crash boundary must terminate with SIGKILL');const interrupted=JSON.parse(fs.readFileSync(file(s)));succeeded=true;return interrupted;
 }finally{
  clearTimeout(timer);
  if(!succeeded){
   if(child.exitCode===null&&child.signalCode===null)child.kill('SIGKILL');
   await exited.catch(()=>{}); // Reap the consumer before inspecting its final recorded child.
   await stopFixtureWorker(JSON.parse(fs.readFileSync(file(s))));
  }
 }
}
function runnable(pid){try{const text=fs.readFileSync('/proc/'+pid+'/stat','utf8');return text.slice(text.lastIndexOf(')')+2).split(' ')[0]!=='Z';}catch(error){if(error.code==='ENOENT')return false;throw error;}}
async function stopFixtureWorker(s){
 const pid=s.active?.pid;if(!pid||!runnable(pid))return;
 const environment=fs.readFileSync('/proc/'+pid+'/environ').toString().split('\0');assert(environment.includes('CX_WORKFLOW_ID='+s.id),'Only the recorded fixture-owned group may be stopped');
 process.kill(-pid,'SIGKILL');for(let i=0;i<200&&runnable(pid);i++)await pause(10);assert(!runnable(pid),'Fixture worker must stop before recovery');
}
let passed=0;async function test(name,fn){await fn();console.log('PASS '+name);passed++;}
(async()=>{try{
await test('Codex streaming UUID claims protect history before final output',async()=>{
 const s=state();process.env.CX_HOOK_STREAM='1';fs.rmSync(process.env.CX_HOOK_GATE,{force:true});const native=runtime.native(s,'coordinator',{});
 for(let i=0;i<100&&!s.coordinator;i++)await pause(10);
 assert(s.coordinator);assert.equal(s.sessions[0].id,s.coordinator);assert.equal(claims('codex',s).length,1);assert.equal(starts('codex',s).length,0);assert.throws(()=>ownership.mutation(history('codex'),'codex',[s.coordinator]),/owned by a workflow/);
 const release=ownership.mutation(history('codex'),'codex',[randomUUID()]);release();
 const projected=ownership.record(path.join(projection,s.id+'.json'));assert.equal(projected.sessions[0].id,s.coordinator);assert.equal(projected.sessions[0].status,'running');
 fs.writeFileSync(process.env.CX_HOOK_GATE,'finish');await native;delete process.env.CX_HOOK_STREAM;assert.equal(s.sessions[0].status,'waiting');
 const coordinator=s.coordinator;s.active={id:randomUUID(),phase:'review'};await runtime.native(s,'coordinator',{});assert.equal(s.coordinator,coordinator);assert.equal(s.sessions.length,1);
 s.active={id:randomUUID(),phase:'implement'};await runtime.native(s,'implementer',{});assert.equal(s.sessions.length,2);assert.notEqual(s.sessions[1].id,coordinator);assert.equal(s.sessions[1].status,'completed');
});
await test('Claude preassigns native UUIDs and rejects unsupported fresh-session capability',async()=>{
 const s=state('claude');await runtime.capabilities('claude');await runtime.native(s,'coordinator',{});const first=rows().at(-1);assert(first.args.includes('--session-id'));assert.equal(first.id,s.coordinator);assert.equal(claims('claude',s).length,1);
 s.active={id:randomUUID(),phase:'review'};await runtime.native(s,'coordinator',{});assert(rows().at(-1).args.includes('--resume'));assert.equal(s.sessions.length,1);
 s.active={id:randomUUID(),phase:'implement'};await runtime.native(s,'implementer',{});assert.notEqual(s.sessions[1].id,s.coordinator);assert(fs.existsSync(path.join(history('claude'),'cx-live','workflow-'+s.id+'.json')));
 process.env.CX_HOOK_OLD='1';await assert.rejects(runtime.capabilities('claude'),/required fresh/);delete process.env.CX_HOOK_OLD;
});
await test('ambiguous native startup blocks mutation until explicit stopped recovery',async()=>{
 const s=state();process.env.CX_HOOK_FAIL='1';await assert.rejects(runtime.native(s,'coordinator',{}),/worker failed/);delete process.env.CX_HOOK_FAIL;assert.equal(starts('codex',s).length,1);assert.throws(()=>ownership.mutation(history('codex'),'codex',[randomUUID()]),/starting/);
 await runtime.main(['recover',s.id,'--reconciled']);assert.equal(starts('codex',s).length,0);assert.equal(JSON.parse(fs.readFileSync(file(s))).status,'ready');
});
await test('waiting/paused ownership persists and safe terminal completion releases exact claims',async()=>{
 const s=state();await runtime.native(s,'coordinator',{});s.active=null;s.status='paused';write(s);assert.equal(claims('codex',s).length,1);assert.throws(()=>ownership.mutation(history('codex'),'codex',[s.coordinator]),/owned/);await runtime.main(['cancel',s.id]);assert.equal(claims('codex',s).length,0);assert.equal(JSON.parse(fs.readFileSync(file(s))).status,'cancelled');
 const completed=state('claude');completed.active=null;completed.implemented=true;write(completed);process.env.CX_HOOK_ACTION='approve';const result=await runtime.run(completed.id);delete process.env.CX_HOOK_ACTION;assert.equal(result.status,'completed');assert.equal(claims('claude',result).length,0);assert(!fs.existsSync(path.join(history('claude'),'cx-live','workflow-'+result.id+'.json')));const projectionState=ownership.record(path.join(projection,result.id+'.json'));assert.equal(projectionState.sessions[0].status,'completed');assert.equal(projectionState.notice.status,'completed');
});
await test('busy history cleanup retains ownership and never leaks the consumer lease',async()=>{
 const s=state();s.active=null;s.implemented=true;write(s);process.env.CX_HOOK_STREAM='1';process.env.CX_HOOK_ACTION='approve';fs.rmSync(process.env.CX_HOOK_GATE,{force:true});const running=runtime.run(s.id);
 let current;for(let i=0;i<200;i++){await pause(10);current=JSON.parse(fs.readFileSync(file(s)));if(current.coordinator)break;}assert(current.coordinator);
 const release=ownership.mutation(history('codex'),'codex',[randomUUID()]);fs.writeFileSync(process.env.CX_HOOK_GATE,'finish');let result;try{result=await running;}finally{release();delete process.env.CX_HOOK_STREAM;delete process.env.CX_HOOK_ACTION;}
 assert.equal(result.status,'needs-recovery');assert.equal(claims('codex',s).length,1);assert(!fs.existsSync(path.join(home,s.id,'consumer.lock')));await runtime.main(['recover',s.id,'--reconciled']);assert.throws(()=>ownership.mutation(history('codex'),'codex',[current.coordinator]),/owned/);await runtime.main(['cancel',s.id]);assert.equal(claims('codex',s).length,0);
});
await test('SIGKILL after a committed third correction preserves its unlaunched dispatch',async()=>{
 for(const cli of ['codex','claude']){
 const s=state(cli);s.active=null;s.implemented=true;s.corrections=2;s.revision=4;write(s);
 const hook=path.join(temporary,'dispatch-kill.cjs');
 fs.writeFileSync(hook,`const fs=require('node:fs'),rename=fs.renameSync;fs.renameSync=function(from,to){const result=rename.call(fs,from,to);if(to===${JSON.stringify(file(s))}){const state=JSON.parse(fs.readFileSync(to));if(state.next==='implement'&&!state.active&&state.dispatch?.correction===true)process.kill(process.pid,'SIGKILL');}return result;};`);
 const before=rows().length;
 const killed=spawnSync(process.execPath,['--require',hook,path.resolve(__dirname,'../container/cx-workflow'),'run',s.id],{env:{...process.env,CX_HOOK_ACTION:'revise'},encoding:'utf8',timeout:15000,maxBuffer:256*1024});
 assert.equal(killed.signal,'SIGKILL',killed.stderr);const committed=JSON.parse(fs.readFileSync(file(s)));
 assert.equal(committed.next,'implement');assert.equal(committed.active,null);assert.equal(committed.corrections,2);assert(committed.coordinator);
 runtime.enqueue(committed,{event:'review',deliveryId:'reserved-feedback',data:{body:'RESERVED_FEEDBACK'}});const pending=structuredClone(committed.pending),seen=[...committed.seen],dirty=path.join(repo,'reserved-dirty');fs.writeFileSync(dirty,'Keep unlaunched work');
 await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));
 assert.equal(recovered.next,'implement','the committed third correction must execute before another verdict');assert.equal(recovered.corrections,2);assert.equal(recovered.revision,4);assert.equal(recovered.coordinator,committed.coordinator);assert.deepEqual(recovered.pending,pending);assert.deepEqual(recovered.seen,seen);assert.equal(fs.readFileSync(dirty,'utf8'),'Keep unlaunched work');fs.unlinkSync(dirty);
 await runtime.main(['pause',s.id]);assert.equal(JSON.parse(fs.readFileSync(file(s))).status,'paused');
 process.env.CX_HOOK_ACTION='approve';try{await quiet(()=>runtime.main(['resume',s.id]));}finally{delete process.env.CX_HOOK_ACTION;}const result=JSON.parse(fs.readFileSync(file(s)));
 assert.equal(result.status,'completed');assert.equal(result.corrections,3);assert.equal(result.coordinator,committed.coordinator);assert.equal(result.dispatch,null);
 const inputs=rows().slice(before);assert.equal(inputs.length,3);assert(inputs[1].input.includes('role implementer.'));assert(inputs[2].input.includes('role coordinator.'));assert.equal(inputs[0].id,inputs[2].id);assert.notEqual(inputs[0].id,inputs[1].id);assert(!inputs[1].input.includes('RESERVED_FEEDBACK'));assert(inputs[2].input.includes('RESERVED_FEEDBACK'));
 }
});
await test('SIGKILL at action intent/native start/identity/dirty implementation never replays an uncertain worker',async()=>{
 for(const stage of ['intent','start','identity','dirty']){
  const s=state();await runtime.native(s,'coordinator',{});s.active=null;s.next='implement';s.implemented=true;s.corrections=3;s.revision=2;s.dispatch={reviewAction:randomUUID(),head,revision:2,coordinator:s.coordinator,corrections:3};write(s);
  runtime.enqueue(s,{event:'review',deliveryId:'crash-feedback-'+stage,data:{body:'RETAIN_CRASH_FEEDBACK'}});const pending=structuredClone(s.pending),seen=[...s.seen],dirty=path.join(repo,'dirty-'+stage),before=rows().length;
  const condition=stage==='intent'?"s=>s.active?.phase==='implement'&&!s.active.pid":stage==='start'?"s=>s.active?.phase==='implement'&&s.active.pid&&!s.active.session":"s=>s.active?.phase==='implement'&&!!s.active.session";
  let interrupted;
  try{
   interrupted=await killRuntimeAt(s,condition,{CX_HOOK_STREAM:'1',CX_HOOK_GATE:path.join(temporary,'missing-gate-'+s.id),...(stage==='dirty'?{CX_HOOK_DIRTY:dirty}:{})});
   assert.equal(interrupted.dispatch,null);assert.equal(interrupted.active.phase,'implement');assert.equal(interrupted.corrections,3);assert.equal(interrupted.coordinator,s.coordinator);
   if(stage!=='intent'){
    // The original marked child must block recovery until its group is explicitly reconciled.
    await assertLiveWorkerBlocksRecovery(interrupted);
    if(stage==='start')assert.equal(starts('codex',s).length,1);
    else{assert.notEqual(interrupted.active.session,s.coordinator);assert.equal(claims('codex',s).length,2);assert.equal(starts('codex',s).length,1); /* Killed after claim save, before startup-guard release. */}
   }
   await stopFixtureWorker(interrupted);await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));
   assert.equal(recovered.next,'review');assert.equal(recovered.dispatch,null);assert.equal(recovered.coordinator,s.coordinator);assert.equal(recovered.corrections,3);assert.equal(recovered.revision,2);assert.deepEqual(recovered.pending,pending);assert.deepEqual(recovered.seen,seen);assert.equal(starts('codex',s).length,0);
   if(stage==='dirty'){assert.equal(fs.readFileSync(dirty,'utf8'),'Interrupted implementation work');fs.unlinkSync(dirty);}
   process.env.CX_HOOK_ACTION='approve';let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;}
   assert.equal(result.status,'completed');assert.equal(result.coordinator,s.coordinator);assert.equal(rows().slice(before).filter(row=>row.input.includes('role coordinator.')).length,1);assert(rows().at(-1).input.includes('RETAIN_CRASH_FEEDBACK'));assert.equal(claims('codex',s).length,0);
  }finally{if(interrupted)await stopFixtureWorker(interrupted);fs.rmSync(dirty,{force:true});}
 }
});
await test('a missed SIGKILL boundary stops/reaps only its recorded fixture worker before failing',async()=>{
 const s=state();s.active=null;write(s);
 await assert.rejects(killRuntimeAt(s,'s=>{if(s.active?.session)process.exit(42);return false;}',{CX_HOOK_STREAM:'1',CX_HOOK_GATE:path.join(temporary,'never-open-'+s.id)}),/Crash boundary must terminate with SIGKILL/);
 const interrupted=JSON.parse(fs.readFileSync(file(s)));assert(interrupted.active.pid);assert(interrupted.active.session);assert(!runnable(interrupted.active.pid));assert(!runnable(interrupted.consumer));
 await runtime.main(['recover',s.id,'--reconciled']);await runtime.main(['cancel',s.id]);assert.equal(claims('codex',s).length,0);assert.equal(starts('codex',s).length,0);
});
await test('SIGKILL after a native review result replays feedback with the same coordinator before acceptance',async()=>{
 const s=state();await runtime.native(s,'coordinator',{});s.active=null;s.implemented=true;s.corrections=3;s.revision=2;write(s);runtime.enqueue(s,{event:'review',deliveryId:'review-result-crash',data:{body:'RESULT_CRASH_FEEDBACK'}});const pending=structuredClone(s.pending),seen=[...s.seen],before=rows().length;
 const interrupted=await killRuntimeAt(s,"s=>s.active?.phase==='review'&&s.sessions.some(row=>row.id===s.coordinator&&row.status==='waiting'&&row.actionId===s.active.id)",{CX_HOOK_ACTION:'revise'});
 assert.equal(interrupted.active.phase,'review');assert.equal(interrupted.active.events[0].event.deliveryId,'review-result-crash');assert.equal(interrupted.corrections,3);assert(!interrupted.accepted);
 await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));assert.deepEqual(recovered.pending,pending);assert.deepEqual(recovered.seen,seen);assert.equal(recovered.coordinator,s.coordinator);assert.equal(recovered.next,'review');assert.equal(recovered.corrections,3);
 process.env.CX_HOOK_ACTION='approve';let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;}
 assert.equal(result.status,'completed');assert.equal(result.corrections,3);const turns=rows().slice(before);assert.equal(turns.length,2);assert(turns.every(row=>row.id===s.coordinator&&row.input.includes('RESULT_CRASH_FEEDBACK')));assert.equal(result.pending.length,0);
});
await test('SIGKILL during a fresh Claude coordinator preserves the preassigned native context',async()=>{
 const s=state('claude');s.active=null;s.implemented=true;s.corrections=2;s.decisions='OWN_CLAUDE_CONTEXT';write(s);runtime.enqueue(s,{event:'review',deliveryId:'claude-start-crash',data:{body:'CLAUDE_PENDING_CONTEXT'}});const pending=structuredClone(s.pending),seen=[...s.seen],before=rows().length;
 const child=spawn(process.execPath,[path.resolve(__dirname,'../container/cx-workflow'),'run',s.id],{env:{...process.env,CX_HOOK_STREAM:'1',CX_HOOK_GATE:path.join(temporary,'claude-never-open-'+s.id)},stdio:'ignore'}),exited=new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',(code,signal)=>resolve(signal));});let interrupted;
 try{
  const deadline=Date.now()+10000;while(rows().length===before){assert(Date.now()<deadline,'Claude fixture must receive its own context');await pause(10);}
  const first=rows().at(-1);assert(first.input.includes('role coordinator.'));assert(first.args.includes('--session-id'));const assigned=first.id;
  child.kill('SIGKILL');assert.equal(await exited,'SIGKILL');interrupted=JSON.parse(fs.readFileSync(file(s)));assert.equal(interrupted.sessions[0].id,assigned);assert.equal(interrupted.sessions[0].role,'coordinator');
  await assertLiveWorkerBlocksRecovery(interrupted);await stopFixtureWorker(interrupted);
  await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));
  assert.equal(recovered.coordinator,assigned,'Recovery must retain the preassigned coordinator UUID');assert.deepEqual(recovered.pending,pending);assert.deepEqual(recovered.seen,seen);assert.equal(recovered.decisions,'OWN_CLAUDE_CONTEXT');assert.equal(recovered.corrections,2);
  process.env.CX_HOOK_FAIL='1';let failed;try{failed=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_FAIL;}
  assert.equal(failed.status,'needs-recovery');assert.equal(failed.coordinator,assigned);assert.equal(rows().length,before+2);assert(rows().at(-1).args.includes('--resume'));assert(!rows().at(-1).args.includes('--session-id'));
  await runtime.main(['recover',s.id,'--reconciled']);process.env.CX_HOOK_ACTION='approve';let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;}
  assert.equal(result.status,'completed');assert.equal(result.coordinator,assigned);assert.equal(result.corrections,2);const turns=rows().slice(before);assert.equal(turns.length,3);assert(turns.every(row=>row.id===assigned&&row.input.includes('OWN_CLAUDE_CONTEXT')&&row.input.includes('CLAUDE_PENDING_CONTEXT')));for(const turn of turns.slice(1)){assert(turn.args.includes('--resume'));assert(!turn.args.includes('--session-id'));}assert.equal(claims('claude',s).length,0);assert(!fs.existsSync(githubCalls));
 }finally{if(child.exitCode===null&&child.signalCode===null)child.kill('SIGKILL');await exited.catch(()=>{});await stopFixtureWorker(interrupted||JSON.parse(fs.readFileSync(file(s))));}
});
await test('SIGKILL in quiet wait and after watcher spool fsync preserves one stable observation',async()=>{
 const s=state();s.active=null;s.implemented=true;s.corrections=3;s.revision=2;write(s);
 const waiting=await killRuntimeAt(s,"s=>s.status==='waiting'&&!s.active",{CX_HOOK_ACTION:'wait'});assert(waiting.coordinator);assert.equal(waiting.active,null);const before=rows().length;
 const watched=path.join(temporary,'crash-watched'),watchState=path.join(temporary,'crash-watch.json'),spool=path.join(home,s.id,'watch-events.jsonl'),watcher=path.resolve(__dirname,'../container/cx-watch');fs.writeFileSync(watched,'baseline');
 const args=[watcher,'file','--path',watched,'--state',watchState,'--json','--once'],environment={...process.env,CX_WATCH_SPOOL:spool};
 const baseline=spawnSync(process.execPath,args,{env:environment,encoding:'utf8',timeout:5000});assert.equal(baseline.status,0,baseline.stderr);fs.writeFileSync(watched,'CHANGED_DURABLE_CRASH');
 const hook=path.join(temporary,'spool-kill.cjs');fs.writeFileSync(hook,`const fs=require('node:fs'),sync=fs.fsyncSync;fs.fsyncSync=function(fd){const result=sync.call(fs,fd);if(fs.readlinkSync('/proc/self/fd/'+fd)===${JSON.stringify(spool)}){const lines=fs.readFileSync(${JSON.stringify(spool)},'utf8').trim().split('\\n');if(JSON.parse(lines.at(-1)).event==='changed')process.kill(process.pid,'SIGKILL');}return result;};`);
 const killed=spawnSync(process.execPath,['--require',hook,...args],{env:environment,encoding:'utf8',timeout:5000});assert.equal(killed.signal,'SIGKILL',killed.stderr);assert(!killed.stdout.includes('changed'));
 const record=fs.readFileSync(spool,'utf8').trim().split('\n').map(JSON.parse).find(event=>event.event==='changed');assert(record?.deliveryId);
 // A duplicate producer delivery after restart must retain identity and consume only once.
 const saved=JSON.parse(fs.readFileSync(watchState));assert.equal(saved.queue.length,1);assert.equal(saved.queue[0].deliveryId,record.deliveryId);const replay=spawnSync(process.execPath,args,{env:environment,encoding:'utf8',timeout:5000});assert.equal(replay.status,0,replay.stderr);assert.equal(fs.readFileSync(spool,'utf8').trim().split('\n').map(JSON.parse).filter(event=>event.deliveryId===record.deliveryId).length,2);
 await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));assert.equal(recovered.coordinator,waiting.coordinator);assert.equal(recovered.corrections,3);assert.equal(recovered.revision,2);
 process.env.CX_HOOK_ACTION='approve';let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;}
 assert.equal(result.status,'completed');assert.equal(result.pending.length,0);assert.equal(result.seen.length,1);const inputs=rows().slice(before);assert.equal(inputs.length,1);assert.equal(inputs[0].id,waiting.coordinator);const handoff=JSON.parse(inputs[0].input.split('Focused handoff:\n')[1]);assert.equal(handoff.events.length,1);assert.equal(handoff.events[0].event.deliveryId,record.deliveryId);assert.equal(claims('codex',s).length,0);assert(!fs.existsSync(githubCalls));
});
await test('SIGKILL completion cleanup survives repeated service restarts without reopening work',async()=>{
 const originalInstance=process.env.CX_WORKFLOW_SERVICE_INSTANCE;
 try{for(const cli of ['codex','claude'])for(const restarted of [false,true]){
  const s=state(cli);s.active=null;s.implemented=true;s.corrections=2;write(s);
  const hook=path.join(temporary,'completion-kill.cjs');
  fs.writeFileSync(hook,`const fs=require('node:fs'),rename=fs.renameSync;fs.renameSync=function(from,to){const result=rename.call(fs,from,to);if(to===${JSON.stringify(file(s))}){const state=JSON.parse(fs.readFileSync(to));if(state.status==='completed'&&!state.active&&state.consumer)process.kill(process.pid,'SIGKILL');}return result;};`);
  const killed=spawnSync(process.execPath,['--require',hook,path.resolve(__dirname,'../container/cx-workflow'),'run',s.id],{env:{...process.env,CX_HOOK_ACTION:'approve'},encoding:'utf8',timeout:15000,maxBuffer:256*1024});
  assert.equal(killed.signal,'SIGKILL',killed.stderr);const completed=JSON.parse(fs.readFileSync(file(s)));
  assert.equal(completed.status,'completed');assert.equal(completed.active,null);assert.equal(completed.accepted.head,head);assert.equal(claims(cli,s).length,1);assert(fs.existsSync(path.join(home,s.id,'consumer.lock')));
  completed.pending=[{key:'post-crash',event:{event:'review',data:{body:'Preserve observation'}}}];completed.seen=['post-crash'];write(completed);
  const dirty=path.join(repo,'dirty-work');fs.writeFileSync(dirty,'Preserve dirty work');const calls=rows().length;
  const instance='terminal-crash-fixture';
  if(restarted){
   process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;
   ownership.persist(path.join(home,s.id,'host-service.json'),{schema:1,instance,boot:'before-crash'});
   for(let boot=0;boot<2;boot++){const current=await restartService(s,instance);assert.equal(current.status,'completed');assert.equal(current.serviceRestart.previousStatus,'completed');assert.deepEqual(current.accepted,completed.accepted);await assert.rejects(runtime.run(s.id),/service restarted/);}
  }
  await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/cleanup-only/);
  const before=fs.readFileSync(file(s),'utf8');await assert.rejects(runtime.main(['recover',s.id,'--cleanup-only']),/reconcile/);assert.equal(fs.readFileSync(file(s),'utf8'),before);
  for(let attempt=0;attempt<2;attempt++){
   if(restarted&&attempt){const current=await restartService(s,instance);assert.equal(current.status,'completed');assert.equal(current.serviceRestart.previousStatus,'completed');}
   await runtime.main(['recover',s.id,'--reconciled','--cleanup-only']);const after=JSON.parse(fs.readFileSync(file(s)));
   for(const key of Object.keys(completed).filter(key=>!['consumer','consumerIdentity','watcher','sessions','saves','updated'].includes(key)))assert.deepEqual(after[key],completed[key],key);
   assert.equal(after.consumer,null);assert.equal(after.consumerIdentity,undefined);assert.equal(after.watcher,null);assert.equal(after.sessions[0].status,'completed');assert.equal(claims(cli,s).length,0);assert.equal(starts(cli,s).length,0);
   assert.equal(rows().length,calls);assert(!fs.existsSync(githubCalls));assert.equal(fs.readFileSync(dirty,'utf8'),'Preserve dirty work');assert(!fs.existsSync(path.join(home,s.id,'consumer.lock')));assert(!fs.existsSync(path.join(home,s.id,'recovery.lock')));
  }
  if(cli==='claude')assert(!fs.existsSync(path.join(history(cli),'cx-live','workflow-'+s.id+'.json')));
  assert.equal(ownership.record(path.join(projection,s.id+'.json')).status,'completed');fs.unlinkSync(dirty);
 }}finally{if(originalInstance===undefined)delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;else process.env.CX_WORKFLOW_SERVICE_INSTANCE=originalInstance;}
});
await test('cancelled outcomes and verified legacy terminal provenance survive repeated service boots',async()=>{
 const oldInstance=process.env.CX_WORKFLOW_SERVICE_INSTANCE,instance='cancelled-restart-fixture';process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;
 try{for(const cli of ['codex','claude'])for(const outcome of ['completed','cancelled']){
  const s=state(cli);await runtime.native(s,'coordinator',{});s.active=null;s.consumer=null;s.watcher=null;s.status='needs-recovery';s.implemented=true;s.corrections=2;s.accepted={head,revision:s.revision,coordinator:s.coordinator};s.decisions='Retain terminal decision';s.pending=[{key:'retained',event:{event:'review'}}];s.seen=['retained'];
  s.serviceRestart={boot:'legacy-terminal-boot',previousStatus:outcome};write(s);ownership.persist(path.join(home,s.id,'host-service.json'),{schema:1,instance,boot:'legacy-terminal-boot'});
  const before=rows().length;
  for(let boot=0;boot<2;boot++){const current=await restartService(s,instance);assert.equal(current.status,outcome);assert.equal(current.serviceRestart.previousStatus,outcome);assert.deepEqual(current.accepted,s.accepted);}
  await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/cleanup-only/);assert.equal(claims(cli,s).length,1);
  await runtime.main(['recover',s.id,'--reconciled','--cleanup-only']);
  const cleaned=JSON.parse(fs.readFileSync(file(s)));for(const key of ['accepted','coordinator','corrections','decisions','pending','seen'])assert.deepEqual(cleaned[key],s[key],key);
  assert.equal(cleaned.status,outcome);assert.equal(claims(cli,s).length,0);assert.equal(rows().length,before);assert(!fs.existsSync(githubCalls));
  const again=await restartService(s,instance);assert.equal(again.status,outcome);await runtime.main(['recover',s.id,'--reconciled','--cleanup-only']);assert.equal(rows().length,before);
 }}finally{if(oldInstance===undefined)delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;else process.env.CX_WORKFLOW_SERVICE_INSTANCE=oldInstance;}
});
await test('direct/current/verified-normalized pauses survive repeated same-instance service boots',async()=>{
 const oldInstance=process.env.CX_WORKFLOW_SERVICE_INSTANCE,instance='paused-service-fixture';process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;
 try{for(const cli of ['codex','claude'])for(const mode of ['direct','current','normalized']){
  const s=state(cli);s.active=null;s.status=mode==='normalized'?'needs-recovery':'paused';s.coordinator=randomUUID();s.corrections=3;s.revision=4;s.pending=[{key:'preserved',event:{event:'review'}}];s.seen=['preserved'];s.decisions='Retain owner pause';
  if(mode==='current')s.requestedControl='pause';if(mode==='normalized')s.serviceRestart={boot:'verified-prior-pause',previousStatus:'paused'};write(s);ownership.persist(path.join(home,s.id,'host-service.json'),{schema:1,instance,boot:'verified-prior-pause'});
  const before=rows().length,dirty=path.join(repo,'paused-service-work');fs.writeFileSync(dirty,'Preserve dirty work');
  try{
   for(let boot=0;boot<2;boot++){const current=await restartService(s,instance);assert.equal(current.status,'needs-recovery');assert.equal(current.serviceRestart.previousStatus,'paused');assert.equal(current.requestedControl,'pause');for(const key of ['brief','revision','coordinator','corrections','pending','seen','decisions'])assert.deepEqual(current[key],s[key],key);await assert.rejects(runtime.run(s.id),/service restarted/);}
   await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));assert.equal(recovered.status,'paused');assert.equal(recovered.requestedControl,'pause');assert.equal(recovered.corrections,3);assert.equal(recovered.coordinator,s.coordinator);assert.deepEqual(recovered.pending,s.pending);assert.deepEqual(recovered.seen,s.seen);assert.equal(fs.readFileSync(dirty,'utf8'),'Preserve dirty work');await assert.rejects(runtime.run(s.id),/not runnable/);assert.equal(rows().length,before);assert(!fs.existsSync(githubCalls));
  }finally{fs.rmSync(dirty,{force:true});}
 }}finally{if(oldInstance===undefined)delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;else process.env.CX_WORKFLOW_SERVICE_INSTANCE=oldInstance;}
});
await test('unverified paused boot provenance and inconsistent controls reject before any normalization write',async()=>{
 const instance='pause-provenance-fixture';
 for(const [recordedBoot,serviceBoot,control]of [['wrong','actual',undefined],[undefined,undefined,undefined],['','',undefined],[' ',' ',undefined],[17,17,undefined],['same','same','invalid-control']]){
  const s=state();s.active=null;s.status='needs-recovery';s.serviceRestart={boot:recordedBoot,previousStatus:'paused'};if(control)s.requestedControl=control;write(s);const marker=path.join(home,s.id,'host-service.json');ownership.persist(marker,{schema:1,instance,boot:serviceBoot});
  const before=fs.readFileSync(file(s),'utf8'),metadata=fs.readFileSync(marker,'utf8'),calls=rows().length;
  assert.throws(()=>require('../container/cx-workflow-service.cjs').startService({root:path.join(home,s.id),id:s.id,instance,spawnChild(){throw Error('No dispatch');}}),/provenance is unverified|control is inconsistent/);assert.equal(fs.readFileSync(file(s),'utf8'),before);assert.equal(fs.readFileSync(marker,'utf8'),metadata);assert(!fs.existsSync(path.join(home,s.id,'host-restart.json')));assert(!fs.existsSync(path.join(home,s.id,'host-control.sock')));assert.equal(rows().length,calls);assert(!fs.existsSync(githubCalls));
 }
});
await test('already-erased restart history cannot fabricate pause; owner can re-establish it explicitly',async()=>{
 const old=process.env.CX_WORKFLOW_SERVICE_INSTANCE,instance='erased-pause-fixture';process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;
 try{
  const s=state();s.active=null;s.status='needs-recovery';s.serviceRestart={boot:'older-normalized-boot',previousStatus:'needs-recovery'};write(s);ownership.persist(path.join(home,s.id,'host-service.json'),{schema:1,instance,boot:'older-normalized-boot'});const before=rows().length;
  for(let boot=0;boot<2;boot++){const current=await restartService(s,instance);assert.equal(current.status,'needs-recovery');assert.equal(current.serviceRestart.previousStatus,'needs-recovery');assert(!current.requestedControl);await assert.rejects(runtime.run(s.id),/service restarted/);}
  const snapshot=fs.readFileSync(file(s),'utf8');
  await assert.rejects(runtime.main(['pause',s.id]),/needs recovery.*--reconciled/);assert.equal(fs.readFileSync(file(s),'utf8'),snapshot);
  await runtime.main(['recover',s.id,'--reconciled']);assert.equal(JSON.parse(fs.readFileSync(file(s))).status,'ready');
  await runtime.main(['pause',s.id]);assert.equal(JSON.parse(fs.readFileSync(file(s))).status,'paused');assert.equal(rows().length,before);assert(!fs.existsSync(githubCalls));
 }finally{if(old===undefined)delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;else process.env.CX_WORKFLOW_SERVICE_INSTANCE=old;}
});
await test('unverified legacy terminal provenance cannot change service or workflow authority',async()=>{
 for(const [recordedBoot,serviceBoot]of [['unmatched-boot','actual-previous-boot'],[undefined,undefined],['','']]){
 const s=state();await runtime.native(s,'coordinator',{});s.active=null;s.status='needs-recovery';s.serviceRestart={boot:recordedBoot,previousStatus:'completed'};s.accepted={head,coordinator:s.coordinator,revision:1};write(s);
 const marker=path.join(home,s.id,'host-service.json');ownership.persist(marker,{schema:1,instance:'verified-instance',boot:serviceBoot});
 const snapshot=fs.readFileSync(file(s),'utf8'),serviceSnapshot=fs.readFileSync(marker,'utf8'),before=rows().length;
 assert.throws(()=>require('../container/cx-workflow-service.cjs').startService({root:path.join(home,s.id),id:s.id,instance:'verified-instance',spawnChild(){throw Error('No dispatch permitted');}}),/provenance is unverified/);
 assert.equal(fs.readFileSync(file(s),'utf8'),snapshot);assert.equal(fs.readFileSync(marker,'utf8'),serviceSnapshot);assert(!fs.existsSync(path.join(home,s.id,'host-restart.json')));assert.equal(claims('codex',s).length,1);assert.equal(rows().length,before);
 }
});
await test('malformed previous service records cannot establish restart identity',async()=>{
 for(const previous of [null,false,0,'',[]]){
  const s=state();s.active=null;write(s);const marker=path.join(home,s.id,'host-service.json');ownership.persist(marker,previous);
  const snapshot=fs.readFileSync(file(s),'utf8'),serviceSnapshot=fs.readFileSync(marker,'utf8'),before=rows().length;
  assert.throws(()=>require('../container/cx-workflow-service.cjs').startService({root:path.join(home,s.id),id:s.id,instance:'verified-instance',spawnChild(){throw Error('No dispatch permitted');}}),/instance mismatch/);
  assert.equal(fs.readFileSync(file(s),'utf8'),snapshot);assert.equal(fs.readFileSync(marker,'utf8'),serviceSnapshot);assert(!fs.existsSync(path.join(home,s.id,'host-restart.json')));assert.equal(rows().length,before);
 }
});
await test('cleanup-only recovery fails closed on unsafe terminal cleanup attempts',async()=>{
 const s=state();await runtime.native(s,'coordinator',{});s.active=null;s.status='cancelled';s.corrections=2;s.accepted={head,revision:1};s.consumer=null;write(s);
 const second=randomUUID();ownership.claim({root:history('codex'),agent:'codex',id:second,workflowId:s.id});s.sessions.push({id:second,agent:'codex',role:'implementer',status:'completed'});write(s);
 const claimFile=path.join(history('codex'),'cx-workflow-owned',second+'.json'),originalClaim=fs.readFileSync(claimFile,'utf8'),calls=rows().length;
 const reject=async(pattern)=>{
  const before=fs.readFileSync(file(s),'utf8'),claim=fs.readFileSync(claimFile,'utf8');
  await assert.rejects(runtime.main(['recover',s.id,'--reconciled','--cleanup-only']),pattern);
  assert.equal(fs.readFileSync(file(s),'utf8'),before);assert.equal(fs.readFileSync(claimFile,'utf8'),claim);assert.equal(rows().length,calls);assert(!fs.existsSync(githubCalls));
  assert(fs.existsSync(path.join(history('codex'),'cx-workflow-owned',s.coordinator+'.json')));assert(!fs.existsSync(path.join(home,s.id,'recovery.lock')));
 };
 s.active={id:randomUUID(),phase:'review',events:[]};write(s);await reject(/Unresolved action/);s.active=null;
 for(const kind of ['merge','push']){s.github={intent:{id:randomUUID(),kind}};write(s);await reject(/GitHub intent/);}delete s.github;
 s.status='waiting';write(s);await reject(/terminal workflow/);s.status='cancelled';write(s);
 const release=ownership.mutation(history('codex'),'codex',[randomUUID()]);try{await reject(/busy/);}finally{release();}
 fs.writeFileSync(claimFile,JSON.stringify({...JSON.parse(originalClaim),workflowId:randomUUID()}));await reject(/ownership mismatch/);fs.writeFileSync(claimFile,originalClaim);
 const account=process.env.CX_ACCOUNT;process.env.CX_ACCOUNT='other-fixture';try{await reject(/identity changed/);}finally{process.env.CX_ACCOUNT=account;}
 const lock=path.join(home,s.id,'consumer.lock');fs.writeFileSync(lock,String(process.pid));
 // A command that works on a workflow holds this lock as long as it lives.
 const held=fs.openSync(path.join(home,s.id,'consumer.flock'),'a+',0o600);assert.equal(require('node:child_process').spawnSync('flock',['-n','3'],{stdio:['ignore','ignore','ignore',held]}).status,0);
 try{await reject(/Consumer is still alive/);}finally{fs.closeSync(held);fs.unlinkSync(lock);}
 for(const key of ['consumer','watcher']){s[key]=process.pid;write(s);await reject(/consumer is still alive|watcher is still alive/);s[key]=null;}
 const worktree=s.worktree;s.worktree=path.join(temporary,'missing-worktree');write(s);await reject(/Missing worktree/);s.worktree=worktree;write(s);
 const ready=path.join(temporary,'marked-child-ready');
 const child=spawn(process.execPath,['-e',"require('node:fs').writeFileSync(process.argv[1],'ready');setInterval(()=>{},1000)",ready],{env:{...process.env,CX_WORKFLOW_ID:s.id},stdio:'ignore'});
 const exited=new Promise(resolve=>child.once('exit',resolve));
 try{for(let i=0;i<200&&!fs.existsSync(ready);i++)await pause(10);assert(fs.existsSync(ready));await reject(/Workflow child remains alive/);}finally{child.kill('SIGKILL');await exited;}
 // Terminal remote history is preserved, with no backend calls even if a GitHub brief exists.
 s.brief.github={repository:'fixture/repo',branch:'fixture',pr:1};s.github={intent:null,writes:[{id:'past-write',outcome:'confirmed'}],review:{head}};write(s);
 await runtime.main(['recover',s.id,'--reconciled','--cleanup-only']);const after=JSON.parse(fs.readFileSync(file(s)));
 assert.equal(after.status,'cancelled');assert.deepEqual(after.accepted,s.accepted);assert.deepEqual(after.github,s.github);assert.equal(after.corrections,2);assert.equal(claims('codex',s).length,0);assert.equal(rows().length,calls);assert(!fs.existsSync(githubCalls));
});
await test('native structured tool output above 256 KiB succeeds without wire transcripts in CX artifacts',async()=>{
 const s=state();s.active=null;s.implemented=true;s.corrections=1;write(s);process.env.CX_HOOK_ACTION='approve';process.env.CX_HOOK_OUTPUT_BYTES=String(384*1024);
 let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;delete process.env.CX_HOOK_OUTPUT_BYTES;}
 assert.equal(result.status,'completed');assert.equal(result.corrections,1);assert(result.coordinator);assert.equal(result.decisions,'Bounded fixture decision');
 for(const artifact of [file(s),path.join(home,s.id,'events.jsonl'),path.join(projection,s.id+'.json'),path.join(projection,s.id+'.outbox.json')])assert(!fs.readFileSync(artifact,'utf8').includes('RAW_TOOL_TRANSCRIPT_MARKER'));
 assert.equal(claims('codex',s).length,0);
});
await test('a long turn with far more than 2 MiB in many events finishes and keeps no wire transcript',async()=>{
 const s=state();s.active=null;s.implemented=true;s.corrections=1;write(s);Object.assign(process.env,{CX_HOOK_ACTION:'approve',CX_HOOK_OUTPUT_BYTES:String(256*1024),CX_HOOK_OUTPUT_EVENTS:'96'});
 let result;try{result=await runtime.run(s.id);}finally{for(const key of ['CX_HOOK_ACTION','CX_HOOK_OUTPUT_BYTES','CX_HOOK_OUTPUT_EVENTS'])delete process.env[key];}
 assert.equal(result.status,'completed');assert.equal(result.corrections,1);assert.equal(result.decisions,'Bounded fixture decision');
 for(const artifact of [file(s),path.join(home,s.id,'events.jsonl'),path.join(projection,s.id+'.json')])assert(!fs.readFileSync(artifact,'utf8').includes('RAW_TOOL_TRANSCRIPT_MARKER'));
 assert.equal(claims('codex',s).length,0);
});
await test('one native event above 16 MiB retains context, budget and ownership for explicit recovery',async()=>{
 const s=state();s.active=null;s.implemented=true;s.corrections=1;write(s);process.env.CX_HOOK_ACTION='approve';process.env.CX_HOOK_OUTPUT_BYTES=String(16*1024*1024);
 let result;try{result=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;delete process.env.CX_HOOK_OUTPUT_BYTES;}
 assert.equal(result.status,'needs-recovery');assert.match(result.error,/^One event of the assistant is larger than 16 MiB.*write long output to a file/);assert.equal(result.corrections,1);assert(result.coordinator);assert.equal(result.active.session,result.coordinator);assert.equal(claims('codex',s).length,1);assert.equal(starts('codex',s).length,0);
 assert.throws(()=>ownership.mutation(history('codex'),'codex',[result.coordinator]),/owned/);assert(!fs.readFileSync(file(s),'utf8').includes('RAW_TOOL_TRANSCRIPT_MARKER'));assert(!fs.existsSync(path.join(home,s.id,'consumer.lock')));
 const release=ownership.mutation(history('codex'),'codex',[randomUUID()]);try{await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/busy/);}finally{release();}
 assert.equal(JSON.parse(fs.readFileSync(file(s))).error,result.error);
 await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));assert.equal(recovered.coordinator,result.coordinator);assert.equal(recovered.corrections,1);assert.equal(recovered.status,'ready');assert.equal(recovered.error,null);
 const events=fs.readFileSync(path.join(home,s.id,'events.jsonl'),'utf8').trim().split('\n').map(JSON.parse);assert(events.some(event=>event.kind==='error'&&event.message===result.error));assert(events.some(event=>event.kind==='explicit-recovery'&&event.previousError===result.error));
 process.env.CX_HOOK_ACTION='approve';let completed;try{completed=await runtime.run(s.id);}finally{delete process.env.CX_HOOK_ACTION;}assert.equal(completed.status,'completed');assert.equal(completed.error,null);assert.equal(completed.coordinator,result.coordinator);assert.equal(completed.corrections,1);assert.equal(ownership.record(path.join(projection,s.id+'.json')).summary,'Bounded fixture decision');
});
await test('event reader keeps selected lines, whole characters and its bounds',async()=>{
 const run=(code,options)=>runtime.execute([process.execPath,'-e',code],{timeout:20000,...options}),seen=[];
 const kept=await run("const fs=require('fs'),b=Buffer.from('keep äöü🧪\\n\\ndrop one\\nkeep last');for(const c of b){fs.writeSync(1,Buffer.from([c]));}fs.writeSync(2,'e'.repeat(300*1024));",{onEvent:line=>{seen.push(line);return line.startsWith('keep');}});
 assert.deepEqual(seen,['keep äöü🧪','drop one']);assert.equal(kept.out,'keep äöü🧪\nkeep last\n');
 await assert.rejects(run("for(let n=0;n<300;n++)console.log('k'.repeat(1023))",{onEvent:()=>true}),/more than 0.25 MiB of messages in one turn/);
 await assert.rejects(run("for(let n=0;n<17;n++)process.stdout.write('k'.repeat(1024*1024))",{onEvent:()=>true}),/One event of the assistant is larger than 16 MiB/);
 await assert.rejects(run("console.log('x');setInterval(()=>{},1000)",{onEvent:()=>{throw Error('Invalid fixture event');}}),/Invalid fixture event/);
});
await test('ordinary executor keeps 256 KiB bound and refuses unbounded overrides',async()=>{
 await assert.rejects(runtime.execute([process.execPath,'-e',"process.stdout.write('x'.repeat(300*1024))"]),/output limit reached \(262144 bytes\)/);
 for(const outputLimit of [Infinity,2*1024*1024+1])await assert.rejects(runtime.execute([process.execPath,'-e','process.exit(0)'],{outputLimit}),/bounded at 2 MiB/);
});
await test('verified service restart clears stale namespace PIDs only through explicit recovery',async()=>{
 const s=state();s.status='ready';s.watcher=process.pid;s.consumer=process.pid;s.active={pid:process.pid,events:[{key:'saved',event:{event:'review'}}]};write(s);fs.writeFileSync(path.join(home,s.id,'consumer.lock'),String(process.pid),{mode:0o600});
 const instance='fixture-instance';process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;const marker={schema:1,instance,boot:'new-boot',restarted:true};ownership.persist(path.join(home,s.id,'host-service.json'),marker);ownership.persist(path.join(home,s.id,'host-restart.json'),marker);
 const before=rows().length;await assert.rejects(runtime.run(s.id),/service restarted/);await assert.rejects(runtime.main(['resume',s.id]),/EEXIST|resume|restart/);assert.equal(rows().length,before);
 process.env.CX_WORKFLOW_SERVICE_INSTANCE='wrong-instance';await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/Unverified service restart/);assert(fs.existsSync(path.join(home,s.id,'host-restart.json')));
 process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;await runtime.main(['recover',s.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(file(s)));assert.equal(recovered.status,'ready');assert.equal(recovered.watcher,null);assert.equal(recovered.active,null);assert.equal(recovered.pending.length,1);assert(!fs.existsSync(path.join(home,s.id,'host-restart.json')));assert(!fs.existsSync(path.join(home,s.id,'consumer.lock')));assert.equal(rows().length,before);delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;
});
await test('managed data-root context drift is refused before dispatch or recovery',async()=>{
 const s=state();s.active=null;write(s);const before=rows().length,snapshot=fs.readFileSync(file(s),'utf8');process.env.CX_WORKFLOW_CONTEXT='b'.repeat(64);
 try{await assert.rejects(runtime.run(s.id),/identity changed/);await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/identity changed/);assert.equal(fs.readFileSync(file(s),'utf8'),snapshot);assert.equal(rows().length,before);}finally{process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);}
});
await test('history and projection mapping drift is rejected before touching ownership',async()=>{
 const s=state();s.active=null;write(s);const snapshot=fs.readFileSync(file(s),'utf8'),count=rows().length;
 for(const key of ['CX_WORKFLOW_CODEX_HISTORY','CX_WORKFLOW_PROJECTION_DIR','CX_WORKFLOW_NATIVE_ADAPTER']){
  const old=process.env[key];process.env[key]=path.join(temporary,'different-mapping');try{await assert.rejects(runtime.run(s.id),/identity changed/);await assert.rejects(runtime.main(['recover',s.id,'--reconciled']),/identity changed/);assert.equal(fs.readFileSync(file(s),'utf8'),snapshot);assert.equal(rows().length,count);}finally{if(old===undefined)delete process.env[key];else process.env[key]=old;}
 }
 const old=process.env.CX_WORKFLOW_CODEX_HISTORY;delete process.env.CX_WORKFLOW_CODEX_HISTORY;try{await assert.rejects(runtime.run(s.id),/identity changed/);}finally{process.env.CX_WORKFLOW_CODEX_HISTORY=old;}
});
await test('managed native adapter receives unchanged policy arguments',async()=>{
 const adapter=path.join(bin,'managed-adapter');fs.writeFileSync(adapter,String.raw`#!/usr/bin/env node
const cp=require('node:child_process'),fs=require('node:fs');fs.writeFileSync(process.env.CX_HOOK_ADAPTER_LOG,JSON.stringify(process.argv.slice(2)));if(process.argv[2]!=='--cx-workflow-native')process.exit(2);const r=cp.spawnSync(process.env.CX_HOOK_BINARY,process.argv.slice(3),{stdio:'inherit'});process.exit(r.status||0);
`,{mode:0o700});process.env.CX_WORKFLOW_NATIVE_ADAPTER=adapter;process.env.CX_HOOK_ADAPTER_LOG=path.join(temporary,'adapter-log');process.env.CX_HOOK_BINARY=path.join(bin,'codex');const s=state();s.brief.sandbox='read-only';await runtime.native(s,'coordinator',{});const args=JSON.parse(fs.readFileSync(process.env.CX_HOOK_ADAPTER_LOG));assert.equal(args[0],'--cx-workflow-native');assert(args.includes('sandbox_mode="read-only"'));assert(!args.includes('--dangerously-bypass-approvals-and-sandbox'));delete process.env.CX_WORKFLOW_NATIVE_ADAPTER;
});
await test('background host handoff retains service state and never falls back after unknown outcome',async()=>{
 process.env.CX_AGENT='codex';const address=path.join(temporary,'host.sock');process.env.CX_WORKFLOW_HOST_SOCKET=address;let rejectResponse=false;
 const server=net.createServer({allowHalfOpen:true},socket=>{let data='';socket.on('data',chunk=>data+=chunk);socket.on('end',()=>{const request=JSON.parse(data),target=path.join(home,request.id,'state.json'),s=JSON.parse(fs.readFileSync(target));s.status='waiting';s.decisions='service owns the latest state';s.consumer=54321;fs.writeFileSync(target,JSON.stringify(s));if(rejectResponse)socket.end('bad response');else socket.end(JSON.stringify({accepted:true,started:true,id:request.id,container:'fixture-service'})+'\n');});});
 await new Promise(resolve=>server.listen(address,resolve));try{
  for(const unknown of [false,true]){rejectResponse=unknown;const task='handoff-'+randomUUID();const brief=state().brief;brief.task=task;const briefFile=path.join(temporary,task+'.json');fs.writeFileSync(briefFile,JSON.stringify(brief));const count=rows().length;
   if(unknown)await assert.rejects(quiet(()=>runtime.main(['start','--brief',briefFile,'--authorize','--background'])),/handoff failed or outcome unknown/);else await quiet(()=>runtime.main(['start','--brief',briefFile,'--authorize','--background']));
   const id=fs.readdirSync(home).filter(x=>/^[a-f0-9-]{36}$/.test(x)).find(x=>JSON.parse(fs.readFileSync(path.join(home,x,'state.json'))).brief.task===task);const saved=JSON.parse(fs.readFileSync(path.join(home,id,'state.json')));assert.equal(saved.consumer,54321);assert.equal(saved.decisions,'service owns the latest state');assert.equal(saved.capabilities.background,'independent-host-service');assert.equal(rows().length,count);assert(fs.existsSync(path.join(home,id,'handoff.json')));
  }
 }finally{await new Promise(resolve=>server.close(resolve));delete process.env.CX_WORKFLOW_HOST_SOCKET;}
});
console.log(passed+' workflow Sessions integration checks passed; fake native/service only');
}finally{for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,parentEnv);fs.rmSync(temporary,{recursive:true,force:true});}await require('./workflow-joint-restart.cjs').runJoint();})().catch(error=>{console.error(error);process.exitCode=1;});
