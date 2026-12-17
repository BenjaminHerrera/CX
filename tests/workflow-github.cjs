#!/usr/bin/env node
'use strict';
const assert=require('node:assert/strict');
const {createBackend,validateGitHub,parseResponse,ghTransport,closingReferences}=require('../container/cx-workflow-github.cjs');
const {randomUUID}=require('node:crypto');
const a='a'.repeat(40),b='b'.repeat(40),c='c'.repeat(40),uuid='11111111-1111-1111-1111-111111111111';
function fixture({existing=true,head=a}={}){
 const state={id:randomUUID(),revision:1,base:b,coordinator:uuid,active:{phase:'review'},worktree:'/fixture',implemented:true,pending:[],seen:[],checks:[],brief:{actions:['implement','check','push','draft-pr','merge'],github:{repository:'owner/repo',branch:'feature/task',baseBranch:'main',pr:existing?7:undefined,issue:25,title:'Fix the Parser',body:'Refs #25',requiredChecks:[{context:'ci',appId:10}]}}};
 const world={remote:existing?head:null,local:head,pr:existing,body:'Refs #25',draft:false,merged:false,attempt:1,runStatus:'completed',runConclusion:'success',checkStatus:'completed',checkConclusion:'success',checkApp:10,feedback:[],requiredApp:10,queue:false,async:'immediate',issueClosed:false,requests:[],saves:[],fail:null,pushes:0,commitMessage:'Refs #25'};
 const save=()=>world.saves.push(structuredClone(state));
 function enqueue(s,event){if(s.seen.includes(event.deliveryId))return;s.seen.push(event.deliveryId);s.pending.push({key:event.deliveryId,event});}
 const git=(cwd,args)=>{switch(args[0]){case'branch':return'feature/task';case'rev-parse':return world.local;case'status':return world.dirty?'dirty':'';case'remote':return'https://github.com/owner/repo.git';case'merge-base':return'';case'log':return world.commitMessage;default:throw Error('Unexpected fixture git '+args);}};
 const response=(status,body)=>({status,body});
 async function request(method,url,body){world.requests.push({method,url,body});if(world.fail&&url.includes(world.fail.path))return response(world.fail.status,{});const pathname=url.split('?')[0];
  if(method!=='GET')assert(world.saves.at(-1).github.intent,'write must be durable before transport');
  if(method==='GET'){
   if(pathname.endsWith('/git/ref/heads/feature%2Ftask'))return world.remote?response(200,{object:{sha:world.remote}}):response(404,{});
   if(pathname.endsWith('/branches/main/protection'))return response(200,{required_status_checks:{checks:[{context:'ci',app_id:world.requiredApp}]}});
   if(pathname.endsWith('/rules/branches/main'))return response(200,[{type:'required_status_checks',parameters:{required_status_checks:[{context:'ci',integration_id:world.requiredApp}]}},...(world.queue?[{type:'merge_queue'}]:[])]);
   if(pathname.endsWith('/branches/main'))return response(200,{protected:true});
   if(pathname.endsWith('/status'))return response(200,{sha:world.remote,state:'success'});
   if(pathname.endsWith('/statuses'))return response(200,[]);
   if(pathname.endsWith('/check-runs'))return response(200,{check_runs:[{id:100,name:'ci',app:{id:world.checkApp},head_sha:world.remote,status:world.checkStatus,conclusion:world.checkConclusion,started_at:'2026-01-01T00:00:00Z'}]});
   if(pathname.endsWith('/actions/runs'))return response(200,{workflow_runs:[{id:50,workflow_id:1,run_attempt:world.attempt,head_sha:world.remote,status:world.runStatus,conclusion:world.runConclusion}]});
   if(pathname.endsWith('/pulls/7'))return response(200,{number:7,node_id:'PR_fixture',html_url:'https://github.com/owner/repo/pull/7',head:{sha:world.remote,ref:'feature/task',repo:{full_name:'owner/repo'}},base:{ref:'main',sha:world.merged?c:b},body:world.body,title:'Fix the Parser',draft:world.draft,state:world.merged?'closed':'open',merged:world.merged,merge_commit_sha:world.merged?c:null,mergeable_state:'clean'});
   if(pathname.endsWith('/pulls'))return response(200,world.pr?[{number:7,body:world.body}]:[]);
   if(pathname.endsWith('/issues/25'))return response(200,{state:world.issueClosed?'closed':'open'});
   if(pathname.includes('/merge-async/')){if(world.async==='merged')world.merged=true;return response(200,{status:world.async,details:{uuid,expected_head_sha:world.remote,bypass_rules:false}});}
   if(pathname.endsWith('/issues/7/comments'))return response(200,world.feedback);
   if(pathname.endsWith('/comments')||pathname.endsWith('/reviews'))return response(200,[]);
  }else{
   if(pathname.endsWith('/pulls')){world.pr=true;world.body=body.body;world.draft=true;if(world.throwPR)throw Error('lost PR response');return response(201,{number:7});}
   if(pathname==='graphql'){world.draft=false;return response(200,{data:{markPullRequestReadyForReview:{pullRequest:{id:'PR_fixture',isDraft:false}}}});}
   if(pathname.endsWith('/merge-async')){assert.equal(body.sha,world.local);assert.equal(body.bypass_rules,false);assert.equal(body.merge_action,'direct_merge');if(world.async==='immediate')world.merged=true;if(world.lateMergeFeedback)world.feedback=[{id:999,body:'New finding after merge confirmation',updated_at:'late'}];if(world.lateMergeCheck)world.checkConclusion='failure';if(world.throwMerge)throw Error('lost response');return response(202,{status:world.merged?'merged':'pending',details:{uuid}});}
   if(pathname.endsWith('/issues/25')){world.issueClosed=true;return response(200,{state:'closed'});}
  }
  throw Error('Unexpected fake GitHub operation '+method+' '+url);
 }
 const execute=async()=>{assert(state.github.intent);world.pushes++;world.remote=world.local;if(world.throwPush)throw Error('lost push response');return {code:0,out:''};};
 const backend=createBackend({request,execute,git,save,journal(){},enqueue,redact:text=>text});
 const approve=()=>backend.advance(state,{head:world.local,completeIssue:state.brief.github.completeIssue===true},{role:'coordinator',localAccept(s,d,h){assert.equal(d.head,h);assert(!s.pending.length);s.accepted={head:h,revision:s.revision,coordinator:s.coordinator};s.status='completed';}});
 const consume=()=>{state.pending=[];state.active={phase:'review'};};
 return {state,world,backend,approve,consume,request};
}
let passed=0;async function test(name,fn){await fn();console.log('PASS '+name);passed++;}
module.exports={fixture};
if(require.main===module)(async()=>{
await test('schema requires explicit remote scope and prevents closing keywords',async()=>{const f=fixture();validateGitHub(f.state.brief);for(const text of ['Closes #25','fixes owner/repo#26','resolves https://github.com/owner/repo/issues/25'])assert(closingReferences(text));assert(!closingReferences('Refs #25'));assert.throws(()=>validateGitHub({...f.state.brief,github:{...f.state.brief.github,body:'Closes #25'}}),/Refs/);assert.throws(()=>validateGitHub({...f.state.brief,actions:[...f.state.brief.actions,'close-issue']}),/closure/);});
await test('full-SHA checks, app identities and same-head attempts are authoritative',async()=>{const f=fixture();let snapshot=await f.backend.reconcile(f.state);assert(snapshot.checks.successful);const first=f.state.github.fingerprint;f.world.attempt=2;f.world.runStatus='queued';f.world.runConclusion=null;snapshot=await f.backend.reconcile(f.state);assert(!snapshot.checks.successful);assert.notEqual(f.state.github.fingerprint,first);assert.equal(snapshot.checks.actions[0].attempt,2);assert.equal(f.state.pending.length,1);f.consume();f.world.runStatus='completed';f.world.runConclusion='success';f.world.checkApp=20;snapshot=await f.backend.reconcile(f.state);assert(!snapshot.checks.successful);assert.equal(snapshot.checks.missing[0].appId,10);});
await test('feedback edits and lost notifications reconcile durably without duplicate dispatch',async()=>{const f=fixture();await f.backend.reconcile(f.state);f.world.feedback=[{id:1,body:'UNTRUSTED FEEDBACK',updated_at:'time',user:{login:'owner'}}];await f.backend.reconcile(f.state);const count=f.state.pending.length;assert(count>=1);f.consume();await f.backend.reconcile(f.state);assert.equal(f.state.pending.length,0);f.world.feedback[0].body='Edited same-timestamp feedback';await f.backend.reconcile(f.state);assert(f.state.pending.some(x=>x.event.data.body==='Edited same-timestamp feedback'));});
await test('only coordinator can accept or merge; newer heads invalidate review',async()=>{const f=fixture();await f.backend.reconcile(f.state);await assert.rejects(f.backend.advance(f.state,{head:a},{role:'implementer'}),/coordinator/);f.world.remote=c;await f.backend.reconcile(f.state);assert.equal(f.state.github.snapshot.head,c);assert(f.state.pending.length);assert(!f.state.accepted);await assert.rejects(f.backend.advance(f.state,{head:b},{role:'coordinator'}),/another head/);});
await test('coordinator exact-head acceptance issues one rules-enforced merge, not issue closure',async()=>{const f=fixture();await f.backend.reconcile(f.state);assert(await f.approve());assert.equal(f.state.status,'completed');assert(f.world.merged);assert(!f.world.issueClosed);assert.equal(f.world.requests.filter(x=>x.method==='PUT').length,1);assert.equal(f.state.github.writes.at(-1).kind,'merge');assert.equal(f.state.github.merge.head,a);});
await test('changed check generation or pending feedback during review blocks stale approval',async()=>{const f=fixture();await f.backend.reconcile(f.state);f.world.attempt=2;assert.equal(await f.approve(),false);assert(!f.world.merged);assert.equal(f.state.status,'ready');f.consume();await f.backend.reconcile(f.state);f.world.feedback=[{id:2,body:'Late finding',updated_at:'new'}];assert.equal(await f.approve(),false);assert(!f.world.merged);});
await test('auth, transient errors and inaccessible protection rules stop without writes',async()=>{for(const status of [401,403,429,503]){const f=fixture();f.world.fail={path:'/protection',status};await assert.rejects(f.backend.reconcile(f.state),new RegExp(String(status)));assert.equal(f.world.requests.filter(x=>x.method!=='GET').length,0);}});
await test('publish creates one marked draft and waits for a new exact-head coordinator review',async()=>{const f=fixture({existing:false});await f.backend.reconcile(f.state);assert.equal(await f.approve(),false);assert.equal(f.world.pushes,1);assert(f.world.pr);assert(f.world.draft);assert(f.world.body.includes('cx-workflow:'+f.state.id));assert(!f.world.merged);f.consume();assert(await f.approve());assert(!f.world.draft);assert(f.world.merged);assert.equal(f.world.requests.filter(x=>x.method==='POST'&&x.url.endsWith('/pulls')).length,1);});
await test('unknown push and PR outcomes reconcile without duplicate writes or replay',async()=>{const f=fixture({existing:false});await f.backend.reconcile(f.state);f.world.throwPush=true;await assert.rejects(f.approve(),/outcome unknown/);assert.equal(f.state.github.intent.kind,'push');assert.equal(f.world.pushes,1);assert(await f.backend.reconcileIntent(f.state));assert.equal(f.state.github.expectedRemote,a);assert.equal(f.world.pushes,1);const g=fixture({existing:false});await g.backend.reconcile(g.state);g.state.github.intent={id:uuid,kind:'draft-pr',payload:{head:a}};assert.equal(await g.backend.reconcileIntent(g.state),false);assert.equal(g.world.requests.filter(x=>x.method==='POST').length,0);g.world.remote=a;g.world.pr=true;g.world.body='<!-- cx-workflow:'+g.state.id+' -->';assert(await g.backend.reconcileIntent(g.state));});
await test('lost draft creation response is confirmed once without replay',async()=>{const f=fixture({existing:false});await f.backend.reconcile(f.state);f.world.throwPR=true;await assert.rejects(f.approve(),/draft-pr outcome unknown/);assert.equal(f.state.github.intent.kind,'draft-pr');assert(f.world.pr);assert(await f.backend.reconcileIntent(f.state));assert.equal(f.world.requests.filter(x=>x.method==='POST'&&x.url.endsWith('/pulls')).length,1);});
await test('repeated metadata A to B to A remains deliverable and revision changes revoke approval',async()=>{const f=fixture();await f.backend.reconcile(f.state);f.world.remote=c;await f.backend.reconcile(f.state);f.consume();f.world.remote=a;await f.backend.reconcile(f.state);assert(f.state.pending.length);f.consume();f.world.async='pending';await f.approve();const review=f.state.github.review;f.state.active=null;f.state.revision++;f.world.merged=true;assert.equal(await f.backend.finish(f.state,{role:'coordinator'}),false);assert.equal(f.state.status,'blocked');assert(!f.world.issueClosed);assert.equal(review.revision,1);});
await test('unknown merge result and asynchronous pending state never count as merged',async()=>{const f=fixture();await f.backend.reconcile(f.state);f.world.throwMerge=true;await assert.rejects(f.approve(),/outcome unknown/);assert(f.state.github.intent);assert(await f.backend.reconcileIntent(f.state));assert.equal(f.state.github.merge.commit,c);assert.equal(f.world.requests.filter(x=>x.method==='PUT').length,1);const g=fixture();await g.backend.reconcile(g.state);g.world.async='pending';assert.equal(await g.approve(),false);assert.equal(g.state.status,'waiting');assert(!g.world.merged);assert(g.state.github.intent);g.state.active=null;assert.equal(await g.backend.finish(g.state,{role:'coordinator'}),false);assert.equal(g.world.requests.filter(x=>x.method==='PUT').length,1);g.world.merged=true;assert(await g.backend.finish(g.state,{role:'coordinator'}));assert.equal(g.world.requests.filter(x=>x.method==='PUT').length,1);});
await test('merge queue and automatic closing commit messages are blocked',async()=>{const f=fixture();await f.backend.reconcile(f.state);f.world.queue=true;await assert.rejects(f.approve(),/queue/);assert(!f.world.merged);const g=fixture();await g.backend.reconcile(g.state);g.world.commitMessage='Fixes #99';await assert.rejects(g.approve(),/closing/);assert(!g.world.merged);});
await test('full issue closure needs explicit accepted scope and coordinator completion evidence',async()=>{const f=fixture();f.state.brief.actions.push('close-issue');f.state.brief.github.completeIssue=true;await f.backend.reconcile(f.state);assert(await f.approve());assert(f.world.issueClosed);assert.equal(f.state.github.writes.at(-1).kind,'close-issue');const g=fixture();g.state.brief.actions.push('close-issue');g.state.brief.github.completeIssue=true;await g.backend.reconcile(g.state);await assert.rejects(g.backend.advance(g.state,{head:a,completeIssue:false},{role:'coordinator',localAccept(s){s.accepted={head:a};}}),/Full issue/);assert(!g.world.issueClosed);});
await test('runtime resumes an async merge across a forced stale transport write without another model turn',async()=>{
 const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),{spawnSync}=require('node:child_process');const runtime=require('../container/cx-workflow');
 for(const mode of ['merge','cancel-idle','cancel-pending','quiet-pause','quiet-cancel']){
 const cancelIdle=mode==='cancel-idle',cancelPending=mode==='cancel-pending',quiet=mode.startsWith('quiet-');
 const dir=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-gh-runtime-')),old={...process.env};
 const repository=path.join(dir,'repo');fs.mkdirSync(repository);let running=null,started=false;
 const control=path.join(dir,'control');fs.mkdirSync(control);
 const bounded=async(promise,label,ms=20000)=>{let timer;try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Timed out: '+mode+' '+label)),ms);})]);}finally{clearTimeout(timer);}};
 const waitFor=async(predicate,label)=>{const deadline=Date.now()+5000;while(!predicate()){assert(Date.now()<deadline,'Timed out: '+mode+' '+label);await new Promise(r=>setTimeout(r,10));}};
 const git=(args)=>{const result=spawnSync('git',['-C',repository,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};
 try{
 git(['init','-q']);git(['config','user.name','Fixture']);git(['config','user.email','fixture@example.invalid']);fs.writeFileSync(path.join(repository,'source'),'fixture');git(['add','source']);git(['commit','-qm','Initial']);git(['branch','-m','feature/task']);const head=git(['rev-parse','HEAD']);
 const home=path.join(dir,'private'),bin=path.join(dir,'bin');fs.mkdirSync(home,{mode:0o700});fs.mkdirSync(bin);process.env.CX_WORKFLOW_HOME=home;process.env.CX_AGENT='codex';process.env.CX_TEST_GITHUB_WORLD=path.join(dir,'world.json');process.env.CX_TEST_GITHUB_RUNTIME=path.join(dir,'runtime-file');process.env.CX_TEST_NATIVE_CALLS=path.join(dir,'calls');process.env.CX_TEST_GITHUB_CONTROL=control;
 const f=fixture({head});f.state.base=head;f.state.worktree=repository;f.state.brief.platform='codex';f.state.brief.checks=[];if(cancelIdle||cancelPending){f.state.brief.actions.push('close-issue');f.state.brief.github.completeIssue=true;}f.state.brief.watch=['file','--path',path.join(dir,'signal'),'--interval','10','--debounce','0'];f.state.identity=runtime.captureIdentity('codex');f.state.status=quiet?'waiting':'ready';f.state.next='review';f.state.corrections=0;f.state.active=null;
 const stateDirectory=path.join(home,f.state.id);fs.mkdirSync(stateDirectory,{mode:0o700});const stateFile=path.join(stateDirectory,'state.json');fs.writeFileSync(process.env.CX_TEST_GITHUB_RUNTIME,stateFile);fs.writeFileSync(path.join(dir,'signal'),'baseline');
 f.world.async='pending';fs.writeFileSync(process.env.CX_TEST_GITHUB_WORLD,JSON.stringify({...f.world,saves:[]}));
 const fixturePath=__filename;
 fs.writeFileSync(path.join(bin,'gh'),String.raw`#!/usr/bin/env node
const fs=require('node:fs'),path=require('node:path'),{fixture}=require(${JSON.stringify(fixturePath)});
const file=process.env.CX_TEST_GITHUB_WORLD,control=process.env.CX_TEST_GITHUB_CONTROL;
const marker=name=>path.join(control,name);let input='';
process.stdin.on('data',x=>input+=x);process.stdin.on('end',async()=>{
 const world=JSON.parse(fs.readFileSync(file)),f=fixture({head:world.local});Object.assign(f.world,world);
 // External completion is parent-owned and never rewritten with the transport snapshot.
 if(fs.existsSync(marker('merged')))f.world.merged=true;
 const runtime=JSON.parse(fs.readFileSync(fs.readFileSync(process.env.CX_TEST_GITHUB_RUNTIME,'utf8')));
 f.state.id=runtime.id;f.state.github=runtime.github;f.world.saves=[runtime];
 const args=process.argv.slice(2),method=args[args.indexOf('--method')+1],url=args.find(x=>x.startsWith('/'))||'graphql';
 if(fs.existsSync(marker('cancel-on-pr'))&&method==='GET'&&url.endsWith('/pulls/7')&&!fs.existsSync(marker('cancel-fired'))){
  fs.writeFileSync(marker('cancel-fired'),'once',{flag:'wx'});await require(${JSON.stringify(require.resolve('../container/cx-workflow'))}).main(['cancel',runtime.id]);
 }
 const result=await f.request(method,url,input?JSON.parse(input):undefined);f.world.saves=[];
 let barrier=false;
 if(method==='GET'&&fs.existsSync(marker('arm'))){
  fs.renameSync(marker('arm'),marker('claimed'));barrier=true;
  fs.writeFileSync(marker('read'),JSON.stringify({merged:f.world.merged}));
  const deadline=Date.now()+5000;
  while(!fs.existsSync(marker('release'))){if(Date.now()>deadline)throw Error('Fixture barrier timed out');await new Promise(r=>setTimeout(r,10));}
 }
 const temporary=file+'.'+process.pid+'.tmp';fs.writeFileSync(temporary,JSON.stringify(f.world));fs.renameSync(temporary,file);
 if(barrier)fs.writeFileSync(marker('stale-write'),JSON.stringify({merged:f.world.merged}));
 process.stdout.write('HTTP/2.0 '+result.status+' Fixture\r\nContent-Type: application/json\r\n\r\n'+JSON.stringify(result.body));process.exitCode=result.status>=400?1:0;
});`,{mode:0o700});
 fs.writeFileSync(path.join(bin,'codex'),String.raw`#!/usr/bin/env node
const fs=require('node:fs');let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{fs.appendFileSync(process.env.CX_TEST_NATIVE_CALLS,input+'\n');console.log(JSON.stringify({type:'thread.started',thread_id:${JSON.stringify(uuid)}}));console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text:JSON.stringify({action:'approve',head:${JSON.stringify(head)},summary:'Exact head accepted',feedback:'',completeIssue:true})}}));});`,{mode:0o700});
 process.env.PATH=bin+path.delimiter+process.env.PATH;
 // Fail closed if this temporary directory cannot execute fixtures; never fall through to a real CLI.
 const guard=spawnSync(path.join(bin,'codex'),[],{input:'',encoding:'utf8'});assert.equal(guard.status,0,guard.error?.message||guard.stderr);fs.unlinkSync(process.env.CX_TEST_NATIVE_CALLS);
 fs.writeFileSync(stateFile,JSON.stringify(f.state));started=true;const first=running=runtime.run(f.state.id);
 if(quiet){
  for(let i=0;i<500;i++){await new Promise(r=>setTimeout(r,10));if(JSON.parse(fs.readFileSync(stateFile)).github?.snapshot)break;}
  const action=mode==='quiet-pause'?'pause':'cancel';await runtime.main([action,f.state.id]);const stopped=await bounded(first,'quiet control');running=null;
  assert.equal(stopped.status,action==='pause'?'paused':'cancelled');assert(!fs.existsSync(path.join(stateDirectory,'control.json')));assert(!fs.existsSync(process.env.CX_TEST_NATIVE_CALLS));continue;
 }
 for(let i=0;i<500;i++){await new Promise(r=>setTimeout(r,10));const current=JSON.parse(fs.readFileSync(stateFile));if(current.github?.intent?.request&&!current.active)break;}
 let current=JSON.parse(fs.readFileSync(stateFile));assert(current.github.intent.request);assert.equal(current.active,null);assert.equal(fs.readFileSync(process.env.CX_TEST_NATIVE_CALLS,'utf8').split('role coordinator.').length-1,1);
 await runtime.main([cancelPending?'cancel':'pause',f.state.id]);const paused=await bounded(first,'pause pending merge');running=null;assert.equal(paused.status,'needs-recovery');assert.equal(paused.requestedControl,cancelPending?'cancel':'pause');assert.equal(paused.active,null);
 // Explicit recovery preserves the durable coordinator's pending request, not a new approval.
 await runtime.main(['recover',f.state.id,'--reconciled']);current=JSON.parse(fs.readFileSync(stateFile));assert.equal(current.status,cancelPending?'cancelled':'paused');assert(current.github.intent.request);
 if(cancelPending){await assert.rejects(runtime.run(f.state.id),/recovery|runnable/);fs.writeFileSync(path.join(control,'merged'),'confirmed');await runtime.main(['recover',f.state.id,'--reconciled']);const cancelled=JSON.parse(fs.readFileSync(stateFile));assert.equal(cancelled.status,'cancelled');assert.equal(cancelled.github.intent,null);const actual=JSON.parse(fs.readFileSync(process.env.CX_TEST_GITHUB_WORLD));assert(!actual.issueClosed);assert.equal(actual.requests.filter(x=>x.method==='PUT').length,1);assert.equal(fs.readFileSync(process.env.CX_TEST_NATIVE_CALLS,'utf8').split('role coordinator.').length-1,1);continue;}
 if(cancelIdle){fs.writeFileSync(path.join(control,'merged'),'confirmed');fs.writeFileSync(path.join(control,'cancel-on-pr'),'once');}
 else fs.writeFileSync(path.join(control,'arm'),'force stale snapshot');
 const output=console.log;console.log=()=>{};const resumed=running=runtime.main(['resume',f.state.id]).then(()=>JSON.parse(fs.readFileSync(stateFile))).finally(()=>{console.log=output;});
 if(!cancelIdle){
  await waitFor(()=>fs.existsSync(path.join(control,'read')),'stale GET barrier');
  assert.equal(JSON.parse(fs.readFileSync(path.join(control,'read'))).merged,false);
  assert.equal(fs.readFileSync(process.env.CX_TEST_NATIVE_CALLS,'utf8').split('role coordinator.').length-1,1);
  fs.writeFileSync(path.join(control,'merged'),'confirmed');fs.writeFileSync(path.join(control,'release'),'continue stale write');
  fs.writeFileSync(path.join(dir,'signal'),'merge confirmed');
 }
 const completed=await bounded(resumed,'merge completion');running=null;
 if(!cancelIdle){assert.equal(JSON.parse(fs.readFileSync(path.join(control,'stale-write'))).merged,false);assert(fs.existsSync(path.join(control,'merged')));}
 if(cancelIdle){assert(['cancelled','needs-recovery'].includes(completed.status));assert.equal(JSON.parse(fs.readFileSync(process.env.CX_TEST_GITHUB_WORLD)).issueClosed,false);assert(!fs.existsSync(path.join(stateDirectory,'control.json')));}
 else{assert.equal(completed.status,'completed');assert.equal(completed.github.merge.head,head);}
 const finalWorld=JSON.parse(fs.readFileSync(process.env.CX_TEST_GITHUB_WORLD));assert.equal(finalWorld.requests.filter(x=>x.method==='PUT').length,1);assert.equal(fs.readFileSync(process.env.CX_TEST_NATIVE_CALLS,'utf8').split('role coordinator.').length-1,1);
 }finally{
  try{
   // Release a forced stale GET even if a preceding assertion fails, then stop the owned consumer.
   fs.writeFileSync(path.join(control,'release'),'cleanup');
   if(running){const id=fs.readdirSync(path.join(dir,'private')).find(name=>fs.existsSync(path.join(dir,'private',name,'state.json')));if(id)await runtime.main(['pause',id]);await bounded(running,'consumer cleanup',5000);}
   if(started)for(const id of fs.readdirSync(path.join(dir,'private'))){const stateFile=path.join(dir,'private',id,'state.json');if(!fs.existsSync(stateFile))continue;const state=JSON.parse(fs.readFileSync(stateFile));assert.equal(state.consumer,null,'fixture must stop its consumer');assert.equal(state.watcher,null,'fixture must stop its watcher');assert(!fs.existsSync(path.join(dir,'private',id,'consumer.lock')),'fixture must release its consumer lease');}
  }finally{for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,old);fs.rmSync(dir,{recursive:true,force:true});}
 }
 }
});
await test('immediate confirmed merge rechecks feedback and checks before issue closure',async()=>{for(const flag of ['lateMergeFeedback','lateMergeCheck']){const f=fixture();f.state.brief.actions.push('close-issue');f.state.brief.github.completeIssue=true;await f.backend.reconcile(f.state);f.world[flag]=true;assert.equal(await f.approve(),false);assert(f.world.merged);assert(!f.world.issueClosed);assert.equal(f.state.status,'blocked');}});
await test('stop signal prevents further backend writes and partial closure is invalid',async()=>{const f=fixture(),controller=new AbortController();const backend=createBackend({request:async(method,url,body)=>{const response=await f.request(method,url,body);if(url.endsWith('/graphql'))controller.abort();return response;},execute:async()=>{throw Error('unexpected push');},git:(cwd,args)=>args[0]==='rev-parse'?a:args[0]==='status'?'':args[0]==='log'?'Refs #25':'feature/task',save(){},journal(){},enqueue(s,e){s.pending.push({event:e});},signal:controller.signal});
 await backend.reconcile(f.state);controller.abort();await assert.rejects(backend.advance(f.state,{head:a},{role:'coordinator',localAccept(){}}),/stopped/);assert.equal(f.world.requests.filter(x=>x.method!=='GET').length,0);
 assert.throws(()=>validateGitHub({...f.state.brief,actions:['implement','close-issue'],github:{...f.state.brief.github,completeIssue:true}}),/closure/);
});
await test('gh2.23 transport uses structured stdin/status parsing and rejects ambiguous output',async()=>{let called;const transport=ghTransport(async(args,opts)=>{called={args,opts};return {code:0,out:'HTTP/2.0 202 Accepted\r\nContent-Type: application/json\r\n\r\n{"status":"pending"}'};});const body={sha:a,bypass_rules:false};assert.equal((await transport('PUT','/pulls/7/merge-async',body)).status,202);assert(!called.args.includes('--slurp'));assert(called.args.includes('--input'));assert.deepEqual(JSON.parse(called.opts.input),body);assert.throws(()=>parseResponse('unauthenticated raw output'),/HTTP/);});
console.log(passed+' GitHub workflow checks passed; fake GitHub only');
})().catch(error=>{console.error(error);process.exitCode=1;});
