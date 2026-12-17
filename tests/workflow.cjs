#!/usr/bin/env node
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync,spawn}=require('node:child_process');
const {randomUUID}=require('node:crypto');
const workflow=require('../container/cx-workflow');
const temp=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP || os.tmpdir(),'cx-workflow-test-'));
const storage=path.join(temp,'state');fs.mkdirSync(storage,{mode:0o700});
process.env.CX_WORKFLOW_HOME=storage;
const repo=path.join(temp,'project');fs.mkdirSync(repo);
function git(args){const r=spawnSync('git',['-C',repo,...args],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);return r.stdout.trim();}
git(['init','-q']);git(['config','user.email','fixture@example.invalid']);git(['config','user.name','Fixture']);
fs.writeFileSync(path.join(repo,'README'),'fixture');git(['add','.']);git(['commit','-qm','Initial']);
const head=git(['rev-parse','HEAD']);
const bin=path.join(temp,'bin');fs.mkdirSync(bin);
fs.writeFileSync(path.join(bin,'codex'),`#!/usr/bin/env node
const fs=require('node:fs'),cp=require('node:child_process'),path=require('node:path');
if(process.argv.includes('--version')){console.log('codex-cli fixture');process.exit();}
if(process.argv.includes('--help')){console.log('--json resume');process.exit();}
let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{
 const role=input.includes('role coordinator.')?'coordinator':'implementer';
 fs.appendFileSync(process.env.CX_FIXTURE_INPUT,JSON.stringify({role,args:process.argv.slice(2),input,account:process.env.CX_ACCOUNT,auth:process.env.CX_AUTH_MODE,platform:process.env.CX_AGENT,nativeHome:process.env.CODEX_HOME})+'\\n');
 if(process.env.CX_FIXTURE_MODE==='descendant' && role==='implementer'){require('node:child_process').spawn(process.execPath,['-e',"process.on('SIGTERM',()=>{});require('node:fs').writeFileSync(process.env.CX_FIXTURE_DESCENDANT,String(process.pid));setInterval(()=>{},1000)"],{stdio:'ignore'});setInterval(()=>{},1000);return;}
 if(process.env.CX_FIXTURE_MODE==='sleep' && role==='implementer'){setInterval(()=>{},1000);return;}
 if(process.env.CX_FIXTURE_MODE==='fail' && role==='implementer')process.exit(1);
 const head=cp.execFileSync('git',['rev-parse','HEAD'],{encoding:'utf8'}).trim();
 let text='Implemented no-op fixture at '+head;
 if(role==='coordinator'){
 const countFile=path.join(process.cwd(),'.git-fixture-review');
 const count=Number(fs.existsSync(process.env.CX_FIXTURE_COUNT)?fs.readFileSync(process.env.CX_FIXTURE_COUNT):0);
 fs.writeFileSync(process.env.CX_FIXTURE_COUNT,String(count+1));
 if((process.env.CX_FIXTURE_MODE==='review-feedback'&&count===0)||(process.env.CX_FIXTURE_MODE==='approval-feedback'&&count===1))fs.appendFileSync(process.env.CX_FIXTURE_SPOOL,JSON.stringify({event:'review_comment',deliveryId:'arrived-during-review',data:{body:'PENDING_REVIEW_MARKER'}})+'\\n');
 const action=count===0?'implement':process.env.CX_FIXTURE_MODE==='corrections'?'revise':process.env.CX_FIXTURE_MODE==='wait'&&count===1?'wait':'approve';
 text=JSON.stringify({action,head,summary:'Fixture verdict',feedback:'Stay in accepted scope'});
 }
 console.log(JSON.stringify({type:'thread.started',thread_id:process.argv.includes('resume')?process.argv[process.argv.indexOf('resume')+1]:require('node:crypto').randomUUID()}));
 console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text}}));
});
`,{mode:0o755});
process.env.PATH=bin+path.delimiter+process.env.PATH;
process.env.CX_FIXTURE_INPUT=path.join(temp,'inputs');process.env.CX_FIXTURE_COUNT=path.join(temp,'count');
const baseBrief={task:'local-task',objective:'Fixture',repository:repo,base:head,platform:'codex',scope:['No-op'],exclusions:[],constraints:[],acceptance:['Reviewed no-op'],decisions:['PROJECT_DECISION'],actions:['implement','check'],checks:[{name:'node',argv:[process.execPath,'-e','process.exit(0)']}]};
let passed=0;
async function test(name,fn){await fn();console.log('PASS '+name);passed++;}
function fixture(brief={...baseBrief}){
 const id=randomUUID(),dir=path.join(storage,id);fs.mkdirSync(dir,{mode:0o700});
 const state={id,identity:workflow.captureIdentity(brief.platform,brief.profile || null),revision:1,brief,base:head,worktree:repo,status:'ready',next:'review',coordinator:null,decisions:'',corrections:0,pending:[],seen:[],active:null};
 fs.writeFileSync(path.join(dir,'state.json'),JSON.stringify(state));return state;
}
function reset(mode=''){fs.writeFileSync(process.env.CX_FIXTURE_COUNT,'0');fs.writeFileSync(process.env.CX_FIXTURE_INPUT,'');process.env.CX_FIXTURE_MODE=mode;}
(async()=>{
try{
await test('discussion requires authorization and validates scope/actions',async()=>{
 await assert.rejects(workflow.main(['start','--brief','unused']),/authorize/);
 assert.throws(()=>workflow.validateBrief({...baseBrief,actions:['merge']}),/Preview|implementation/);
 assert.throws(()=>workflow.validateBrief({...baseBrief,acceptance:[]}),/Scope/);
 assert.throws(()=>workflow.validateBrief({...baseBrief,checks:[{name:'same',argv:['true']},{name:'same',argv:['false']}]}),/unique/);
 process.env.CX_FIXTURE_SECRET_TOKEN='private-fixture-secret';
 assert.throws(()=>workflow.validateBrief({...baseBrief,objective:process.env.CX_FIXTURE_SECRET_TOKEN}),/credential/);delete process.env.CX_FIXTURE_SECRET_TOKEN;
});
await test('fresh implementer and resumed coordinator complete exact-SHA review',async()=>{
 reset();assert.match(spawnSync('codex',['--version'],{encoding:'utf8'}).stdout,/fixture/);const state=fixture();const result=await workflow.run(state.id);
 assert.equal(result.status,'completed');assert.equal(result.accepted.head,head);
 const rows=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8').trim().split('\n').map(JSON.parse);
 assert.deepEqual(rows.map(x=>x.role),['coordinator','implementer','coordinator']);
 assert(!rows[0].args.includes('resume'));assert(rows[2].args.includes('resume'));assert(!rows[1].args.includes('resume'));
 assert(rows[1].input.includes('PROJECT_DECISION'));assert(!rows[1].input.includes('UNRELATED_PARENT_HISTORY'));
});
await test('all three correction rounds run, fourth verdict escalates',async()=>{
 reset('corrections');const result=await workflow.run(fixture().id);
 assert.equal(result.status,'blocked');assert.match(result.error,/Correction/);
 const inputs=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8').trim().split('\n').map(JSON.parse);
 assert.equal(inputs.filter(x=>x.role==='implementer').length,4);
});
await test('duplicate delivery ignores observation time, same-head CI attempts differ',async()=>{
 const state=fixture();const event={source:'github',target:'pr:1',event:'ci',data:{sha:head,generation:'1',status:'done'},time:'a'};
 assert.equal(workflow.enqueue(state,event),true);assert.equal(workflow.enqueue(state,{...event,time:'b'}),false);
 assert.equal(workflow.enqueue(state,{...event,data:{...event.data,generation:'2'}}),true);
 assert.equal(JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json'))).pending.length,2);
 assert.equal(workflow.enqueue(state,{...event,deliveryId:'first-transition'}),true);
 assert.equal(workflow.enqueue(state,{...event,deliveryId:'second-transition'}),true);
 assert.equal(workflow.enqueue(state,{...event,deliveryId:'first-transition',time:'retry'}),false);
});
await test('stale head, dirty work, missing checks, approval before implementation refused',async()=>{
 const state=fixture();state.implemented=true;
 assert.throws(()=>workflow.accept(state,{head:'0'.repeat(40)},head),/head/);
 assert.throws(()=>workflow.accept(state,{head},head),/checks/);
 state.checks=[{name:'node',head,code:0}];state.implemented=false;
 assert.throws(()=>workflow.accept(state,{head},head),/Implementation/);
 state.implemented=true;fs.writeFileSync(path.join(repo,'dirty'),'keep');
 assert.throws(()=>workflow.accept(state,{head},head),/clean/);fs.unlinkSync(path.join(repo,'dirty'));
});
await test('recovery requires reconciliation, preserves dirty tree and pending action events',async()=>{
 const state=fixture();state.status='needs-recovery';state.active={phase:'implement',events:[{key:'pending',event:{event:'changed'}}]};
 fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(state));
 fs.writeFileSync(path.join(repo,'dirty'),'keep');
 await assert.rejects(workflow.main(['recover',state.id]),/reconcile/);
 await workflow.main(['recover',state.id,'--reconciled']);
 const recovered=JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json')));
 assert.equal(recovered.status,'ready');assert.equal(recovered.pending.length,1);assert.equal(fs.readFileSync(path.join(repo,'dirty'),'utf8'),'keep');fs.unlinkSync(path.join(repo,'dirty'));
});
await test('unlaunched correction recovery refuses missing/stale bindings and preserves owner controls',async()=>{
 const coordinator=randomUUID();
 function reserved(){const s=fixture();s.next='implement';s.coordinator=coordinator;s.corrections=3;s.revision=2;s.dispatch={reviewAction:randomUUID(),head,revision:2,coordinator,corrections:3};s.pending=[{key:'retained',event:{event:'review',data:{body:'Preserve feedback'}}}];s.seen=['retained'];return s;}
 const dirty=path.join(repo,'reserved-dirty');fs.writeFileSync(dirty,'Preserve dirty work');
 try{
  for(const change of [s=>delete s.dispatch,s=>s.dispatch.head='0'.repeat(40),s=>s.dispatch.revision++,s=>s.dispatch.coordinator=randomUUID(),s=>s.dispatch.corrections--,s=>s.dispatch.reviewAction='-'.repeat(36)]){
   const s=reserved();change(s);const file=path.join(storage,s.id,'state.json');fs.writeFileSync(file,JSON.stringify(s));const before=fs.readFileSync(file,'utf8');
   await assert.rejects(workflow.main(['recover',s.id,'--reconciled']),/dispatch is missing or stale/);assert.equal(fs.readFileSync(file,'utf8'),before);assert(!fs.existsSync(path.join(storage,s.id,'consumer.lock')));assert(!fs.existsSync(path.join(storage,s.id,'recovery.lock')));
   await assert.rejects(workflow.main(['run',s.id]),/dispatch is missing or stale/);assert.equal(fs.readFileSync(file,'utf8'),before);assert(!fs.existsSync(path.join(storage,s.id,'consumer.lock')));
   s.status='paused';fs.writeFileSync(file,JSON.stringify(s));const paused=fs.readFileSync(file,'utf8');await assert.rejects(workflow.main(['resume',s.id]),/dispatch is missing or stale/);assert.equal(fs.readFileSync(file,'utf8'),paused);assert(!fs.existsSync(path.join(storage,s.id,'consumer.lock')));
  }
  assert.equal(fs.readFileSync(dirty,'utf8'),'Preserve dirty work');
  const paused=reserved(),pausedFile=path.join(storage,paused.id,'state.json');fs.writeFileSync(pausedFile,JSON.stringify(paused));await workflow.main(['pause',paused.id]);const afterPause=JSON.parse(fs.readFileSync(pausedFile));assert.equal(afterPause.status,'paused');assert.deepEqual(afterPause.dispatch,paused.dispatch);assert.equal(afterPause.corrections,3);
  const cancelled=reserved(),cancelFile=path.join(storage,cancelled.id,'state.json');fs.writeFileSync(cancelFile,JSON.stringify(cancelled));await workflow.main(['cancel',cancelled.id]);assert.equal(JSON.parse(fs.readFileSync(cancelFile)).status,'cancelled');await assert.rejects(workflow.run(cancelled.id),/not runnable/);
  const revision=path.join(temp,'reserved-revision.json');fs.writeFileSync(revision,JSON.stringify({...baseBrief,acceptance:['Owner clarified acceptance']}));const output=console.log;console.log=()=>{};try{await workflow.main(['revise',paused.id,'--brief',revision,'--authorize']);}finally{console.log=output;}
  const revised=JSON.parse(fs.readFileSync(pausedFile));assert.equal(revised.revision,3);assert.equal(revised.next,'review');assert.equal(revised.dispatch,null);assert.equal(revised.corrections,3);assert.equal(revised.coordinator,coordinator);assert.deepEqual(revised.pending,paused.pending);assert.deepEqual(revised.seen,paused.seen);
 }finally{fs.unlinkSync(dirty);}
});
await test('busy worker group prevents recovery',async()=>{
 const worker=spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{detached:true,stdio:'ignore'});
 try{const state=fixture();state.status='needs-recovery';state.active={pid:worker.pid};fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(state));await assert.rejects(workflow.main(['recover',state.id,'--reconciled']),/alive/);}finally{worker.kill();}
});
await test('quiet waits create no periodic model turns and spool replay causes review',async()=>{
 reset('wait');const state=fixture();let result=await workflow.run(state.id);assert.equal(result.status,'waiting-for-user');
 const count=fs.readFileSync(process.env.CX_FIXTURE_COUNT,'utf8');await new Promise(resolve=>setTimeout(resolve,150));assert.equal(fs.readFileSync(process.env.CX_FIXTURE_COUNT,'utf8'),count);
 result.status='waiting';fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(result));
 fs.writeFileSync(path.join(storage,state.id,'watch-events.jsonl'),JSON.stringify({event:'changed',source:'file',target:'fixture',data:{digest:'new'}})+'\n');
 result=await workflow.run(state.id);assert.equal(result.status,'completed');
});
await test('failed required check cannot be accepted',async()=>{
 reset();const state=fixture({...baseBrief,checks:[{name:'fails',argv:[process.execPath,'-e','process.exit(1)']}]});
 const result=await workflow.run(state.id);assert.equal(result.status,'needs-recovery');assert.match(result.error,/checks/);assert(!result.accepted);
});
await test('pause and cancel interrupt owned workers and preserve dirty work',async()=>{
 for(const action of ['pause','cancel']){
 reset('sleep');const state=fixture();const running=workflow.run(state.id);
 for(let i=0;i<100;i++){await new Promise(r=>setTimeout(r,20));const current=JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json')));if(current.active?.phase==='implement'&&current.active.pid)break;}
 fs.writeFileSync(path.join(repo,'dirty'),'preserved');await workflow.main([action,state.id]);
 const result=await running;assert.equal(result.status,action==='pause'?'paused':'cancelled');assert.equal(fs.readFileSync(path.join(repo,'dirty'),'utf8'),'preserved');fs.unlinkSync(path.join(repo,'dirty'));
 if(action==='pause'){await workflow.main(['recover',state.id,'--reconciled']);}
 }
});
await test('terminal controls and rejected runs preserve recorded watcher identity',async()=>{
 const state=fixture();state.status='completed';fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(state));await assert.rejects(workflow.main(['pause',state.id]),/Terminal/);await assert.rejects(workflow.main(['resume',state.id]),/cannot resume/);
 state.status='needs-recovery';state.watcher=123456789;fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(state));await assert.rejects(workflow.run(state.id),/recovery/);assert.equal(JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json'))).watcher,state.watcher);
});
await test('worker failure retains interrupted action for explicit recovery',async()=>{
 reset('fail');const result=await workflow.run(fixture().id);assert.equal(result.status,'needs-recovery');assert.equal(result.active.phase,'implement');assert(!result.accepted);
});
await test('task ownership prevents duplicate coordinator starts',async()=>{
 reset();const briefFile=path.join(temp,'brief.json');fs.writeFileSync(briefFile,JSON.stringify({...baseBrief,task:'unique-start'}));
 const output=console.log;console.log=()=>{};try{await workflow.main(['start','--brief',briefFile,'--authorize']);await assert.rejects(workflow.main(['start','--brief',briefFile,'--authorize']),/already owned/);}finally{console.log=output;}
});
await test('watcher durable spool retains replay identity and repeated transitions',async()=>{
 const watched=path.join(temp,'watched');const watchState=path.join(temp,'watch.json');const spool=path.join(temp,'spool.jsonl');fs.writeFileSync(watched,'A');
 const command=[path.resolve(__dirname,'../container/cx-watch'),'file','--path',watched,'--state',watchState,'--json','--once'];
 const invoke=()=>{const result=spawnSync(process.execPath,command,{env:{...process.env,CX_WATCH_SPOOL:spool},encoding:'utf8'});assert.equal(result.status,0,result.stderr);};
 invoke();fs.writeFileSync(watched,'B');invoke();fs.writeFileSync(watched,'A');invoke();
 const records=fs.readFileSync(spool,'utf8').trim().split('\n').map(JSON.parse).filter(x=>x.event==='changed');assert.equal(records.length,2);assert.notEqual(records[0].deliveryId,records[1].deliveryId);
 const persisted=JSON.parse(fs.readFileSync(watchState));
 persisted.queue.push({key:'replay',deliveryId:records[0].deliveryId,target:records[0].target,event:'changed',data:records[0].data,due:0});fs.writeFileSync(watchState,JSON.stringify(persisted));invoke();
 const replayed=fs.readFileSync(spool,'utf8').trim().split('\n').map(JSON.parse).filter(x=>x.deliveryId===records[0].deliveryId);assert.equal(replayed.length,2);
 const state=fixture();assert(workflow.enqueue(state,replayed[0]));assert(!workflow.enqueue(state,replayed[1]));
});
await test('read-only brief validation records original instructions without dispatch',async()=>{
 const ancestor=path.join(temp,'AGENTS.md');fs.writeFileSync(ancestor,'Original ancestor instructions');
 const briefFile=path.join(temp,'validate.json');fs.writeFileSync(briefFile,JSON.stringify(baseBrief));
 const before=fs.readdirSync(storage);const inputBefore=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8');let validated;
 const output=console.log;console.log=text=>validated=JSON.parse(text);try{await workflow.main(['validate','--brief',briefFile]);}finally{console.log=output;}
 assert.equal(validated.base,head);assert(validated.instructions.some(x=>x.path===ancestor));assert.deepEqual(fs.readdirSync(storage),before);assert.equal(fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8'),inputBefore);
 const state=fixture();state.instructions=validated.instructions;assert(workflow.prompt(state,'implementer',{}).includes(ancestor));assert(!workflow.prompt(state,'implementer',{}).includes('Original ancestor instructions'));
 fs.writeFileSync(ancestor,'Changed');assert.throws(()=>workflow.prompt(state,'implementer',{}),/instructions changed/);fs.unlinkSync(ancestor);
});
await test('failure to persist spawned action terminates the child',async()=>{
 await assert.rejects(workflow.execute([process.execPath,'-e','setInterval(()=>{},1000)'],{onSpawn(){throw Error('fixture');}}),/persist/);
});
await test('pending feedback remains for the coordinator across implementer dispatch',async()=>{
 reset();fs.writeFileSync(process.env.CX_FIXTURE_COUNT,'1');const state=fixture();state.next='implement';state.coordinator=randomUUID();state.dispatch={reviewAction:randomUUID(),head,revision:state.revision,coordinator:state.coordinator,corrections:0};workflow.enqueue(state,{event:'review_comment',deliveryId:'queued-before-implementation',data:{body:'PENDING_REVIEW_MARKER'}});
 const result=await workflow.run(state.id);assert.equal(result.status,'completed');
 const rows=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8').trim().split('\n').map(JSON.parse);assert(!rows[0].input.includes('PENDING_REVIEW_MARKER'));assert(rows[1].input.includes('PENDING_REVIEW_MARKER'));
 for(const mode of ['review-feedback','approval-feedback']){
 reset(mode);const current=fixture();process.env.CX_FIXTURE_SPOOL=path.join(storage,current.id,'watch-events.jsonl');
 const completed=await workflow.run(current.id);assert.equal(completed.status,'completed');assert.equal(completed.pending.length,0);
 const prompts=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8').trim().split('\n').map(JSON.parse);const reviews=prompts.filter(x=>x.role==='coordinator');
 assert.equal(reviews.length,mode==='review-feedback'?2:3);assert(reviews.at(-1).input.includes('PENDING_REVIEW_MARKER'));
 }
 delete process.env.CX_FIXTURE_SPOOL;
});
await test('public controls bind the selected account, auth mode and platform before mutation',async()=>{
 const keys=['CX_AGENT','CX_ACCOUNT','CX_AUTH_MODE','CODEX_HOME','HOME'];const original=Object.fromEntries(keys.map(key=>[key,process.env[key]]));
 try{
 process.env.CX_AGENT='codex';process.env.CX_ACCOUNT='account-a';process.env.CX_AUTH_MODE='subscription';
 reset('wait');const briefFile=path.join(temp,'bound-brief.json');fs.writeFileSync(briefFile,JSON.stringify({...baseBrief,task:'bound-account'}));
 const output=console.log;let authorized;console.log=text=>{const value=JSON.parse(text);if(value.id)authorized=value;};try{await workflow.main(['start','--brief',briefFile,'--authorize']);}finally{console.log=output;}
 const id=authorized.id,file=path.join(storage,id,'state.json');const initial=fs.readFileSync(file,'utf8');const inputs=fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8');const bound=JSON.parse(initial);
 assert.equal(bound.identity.account,'account-a');assert.equal(bound.identity.authMode,'subscription');assert.equal(bound.status,'waiting-for-user');
 for(const [key,changed] of [['CX_ACCOUNT','account-b'],['CX_AUTH_MODE','api-key'],['CX_AGENT','claude'],['CODEX_HOME','/different-native-home'],['HOME','/different-home']]){
 const before=process.env[key];process.env[key]=changed;
 for(const command of ['run','resume','recover'])await assert.rejects(workflow.main([command,id,...(command==='recover'?['--reconciled']:[])]),/identity changed/);
 assert.equal(fs.readFileSync(file,'utf8'),initial);assert.equal(fs.readFileSync(process.env.CX_FIXTURE_INPUT,'utf8'),inputs);assert(!fs.existsSync(path.join(storage,id,'consumer.lock')));assert(!fs.existsSync(path.join(storage,id,'recovery.lock')));
 if(before===undefined)delete process.env[key];else process.env[key]=before;
 }
 const rows=inputs.trim().split('\n').map(JSON.parse);assert(rows.every(row=>row.account==='account-a'&&row.auth==='subscription'&&row.platform==='codex'));
 const legacy=fixture();delete legacy.identity;fs.writeFileSync(path.join(storage,legacy.id,'state.json'),JSON.stringify(legacy));await assert.rejects(workflow.main(['recover',legacy.id,'--reconciled']),/identity changed or missing/);
 }finally{for(const key of keys){if(original[key]===undefined)delete process.env[key];else process.env[key]=original[key];}}
});
await test('abort waits for TERM-ignoring descendants after the group leader exits',async()=>{
 const pidFile=path.join(temp,'descendant-pid');const script=path.join(temp,'leader.cjs');
 fs.writeFileSync(script,`const cp=require('node:child_process');cp.spawn(process.execPath,['-e',"process.on('SIGTERM',()=>{});require('node:fs').writeFileSync(process.argv[1],String(process.pid));setInterval(()=>{},1000)",process.argv[2]],{stdio:'ignore'});setInterval(()=>{},1000);`);
 const controller=new AbortController();const action=workflow.execute([process.execPath,script,pidFile],{signal:controller.signal});
 for(let i=0;i<100&&!fs.existsSync(pidFile);i++)await new Promise(r=>setTimeout(r,20));assert(fs.existsSync(pidFile));const descendant=Number(fs.readFileSync(pidFile,'utf8'));const started=Date.now();
 try{controller.abort();await assert.rejects(action,/interrupted/);assert(Date.now()-started>=1900);assert(Date.now()-started<4500);
 let running=false;try{const stat=fs.readFileSync('/proc/'+descendant+'/stat','utf8');running=stat.slice(stat.lastIndexOf(')')+2).split(' ')[0]!=='Z';}catch(error){if(error.code!=='ENOENT')throw error;}assert.equal(running,false);
 }finally{try{process.kill(descendant,'SIGKILL');}catch{}}
});
await test('public pause/cancel finish owned descendant termination before returning state',async()=>{
 for(const action of ['pause','cancel']){
 reset('descendant');const state=fixture();const pidFile=path.join(temp,action+'-descendant');process.env.CX_FIXTURE_DESCENDANT=pidFile;const running=workflow.run(state.id);
 for(let i=0;i<100&&!fs.existsSync(pidFile);i++)await new Promise(r=>setTimeout(r,20));assert(fs.existsSync(pidFile));const pid=Number(fs.readFileSync(pidFile,'utf8'));
 try{await workflow.main([action,state.id]);const result=await running;assert.equal(result.status,action==='pause'?'paused':'cancelled');
 let live=false;try{const stat=fs.readFileSync('/proc/'+pid+'/stat','utf8');live=stat.slice(stat.lastIndexOf(')')+2).split(' ')[0]!=='Z';}catch(error){if(error.code!=='ENOENT')throw error;}assert.equal(live,false);
 if(action==='pause'){await workflow.main(['recover',state.id,'--reconciled']);const recovered=JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json')));assert.equal(recovered.status,'ready');}
 }finally{try{process.kill(pid,'SIGKILL');}catch{}}
 }
 delete process.env.CX_FIXTURE_DESCENDANT;
});
await test('explicit brief revisions retain context and pending intents while invalidating acceptance',async()=>{
 const brief={...baseBrief,actions:['implement','check','push','merge'],github:{repository:'owner/repo',branch:'feature/task',pr:7,requiredChecks:[]}};const state=fixture(brief);state.coordinator='11111111-1111-1111-1111-111111111111';state.github={intent:{id:'unknown-write',kind:'merge'},review:{head}};state.accepted={head};state.checks=[{name:'node',head,code:0}];state.pending=[{key:'feedback',event:{event:'review'}}];state.status='needs-recovery';fs.writeFileSync(path.join(storage,state.id,'state.json'),JSON.stringify(state));
 const revised={...brief,acceptance:['Clarified scope'],actions:['implement','check','push','merge']};const file=path.join(temp,'revision.json');fs.writeFileSync(file,JSON.stringify(revised));await assert.rejects(workflow.main(['revise',state.id,'--brief',file]),/authorize/);
 const output=console.log;console.log=()=>{};try{await workflow.main(['revise',state.id,'--brief',file,'--authorize']);}finally{console.log=output;}
 const updated=JSON.parse(fs.readFileSync(path.join(storage,state.id,'state.json')));assert.equal(updated.revision,2);assert.equal(updated.coordinator,state.coordinator);assert.equal(updated.pending.length,1);assert.equal(updated.github.intent.id,'unknown-write');assert.equal(updated.status,'needs-recovery');assert.equal(updated.accepted,null);assert.equal(updated.github.review,null);assert.deepEqual(updated.checks,[]);assert(fs.existsSync(path.join(storage,state.id,'revisions','1.json')));
 fs.writeFileSync(file,JSON.stringify({...revised,github:{...revised.github,pr:8}}));await assert.rejects(workflow.main(['revise',state.id,'--brief',file,'--authorize']),/retarget/);
});
await test('abort escalates immediately for TERM-ignoring native worker',async()=>{
 const controller=new AbortController();setTimeout(()=>controller.abort(),200);const begin=Date.now();
 await assert.rejects(workflow.execute([process.execPath,'-e',"process.on('SIGTERM',()=>{});setInterval(()=>{},1000)"],{signal:controller.signal}),/interrupted/);
 assert(Date.now()-begin<4000);
});
console.log(passed+' workflow checks passed');
}finally{fs.rmSync(temp,{recursive:true,force:true});}
})().catch(error=>{console.error(error);process.exitCode=1;});
