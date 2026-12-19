// Ownership survives projection loss; mutations and writer claims serialize.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {randomUUID}=require('node:crypto');
const api=require('../container/cx-workflow-sessions.cjs');
async function main(){
const root=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-workflow-sessions-'));
const id=randomUUID(),workflowId=randomUUID();
try {
  const utility=path.join(root,'history-only-tools');fs.mkdirSync(utility,{mode:0o700});
  for(const file of ['cx-workflow-sessions.cjs','cx-sessions.mjs','cx-codex-resume.mjs','cx-session-menu.mjs'])fs.copyFileSync(path.join(__dirname,'../container',file),path.join(utility,file));
  await import(require('node:url').pathToFileURL(path.join(utility,'cx-session-menu.mjs')).href);
  const standalone=require(path.join(utility,'cx-workflow-sessions.cjs'));
  const utilityHistory=path.join(root,'utility-history');fs.mkdirSync(utilityHistory,{mode:0o700});standalone.claim({root:utilityHistory,agent:'codex',id,workflowId});assert.throws(()=>standalone.mutation(utilityHistory,'codex',[id]),/owned/);standalone.release({root:utilityHistory,agent:'codex',id,workflowId});standalone.mutation(utilityHistory,'codex',[id])();assert(!fs.existsSync(path.join(utility,'cx-workflow-parent.cjs')));
  const starting=api.beginNative({root,workflowId,actionId:randomUUID()});
  assert.throws(()=>api.mutation(root,'codex',[id]),/starting/);
  api.claim({root,agent:'codex',id,workflowId});starting();
  assert.throws(()=>api.mutation(root,'codex',[id]),/owned/);
  const close=api.mutation(root,'codex',[randomUUID()]);
  assert.throws(()=>api.claim({root,agent:'codex',id,workflowId}),/busy/);close();
  assert.throws(()=>api.release({root,agent:'codex',id,workflowId:randomUUID()}),/mismatch/);
  api.release({root,agent:'codex',id,workflowId});api.mutation(root,'codex',[id])();
  const dir=path.join(root,'projection');process.env.CX_WORKFLOW_PROJECTION_DIR=dir;process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);
  api.publish({id:workflowId,brief:{task:'Task\x1b[31m',platform:'codex',objective:'SECRET'},revision:2,status:'waiting',sessions:[{id,agent:'codex',role:'coordinator',status:'waiting',transcript:'SECRET'}]});
  const data=fs.readFileSync(path.join(dir,workflowId+'.json'),'utf8');
  assert(!data.includes('SECRET'));assert(!data.includes('\\u001b'));assert.equal(JSON.parse(data).sessions[0].id,id);
  const state={id:workflowId,brief:{task:'Task',platform:'codex'},revision:2,status:'blocked',sessions:[],error:'password=sensitive ghp_abcdefghijklmno'};
  api.publish(state);api.publish(state);
  const outbox=()=>JSON.parse(fs.readFileSync(path.join(dir,workflowId+'.outbox.json'),'utf8'));
  assert.equal(outbox().entries.length,1);assert(!JSON.stringify(outbox()).includes('sensitive'));
  const priorNotice=outbox().entries.at(-1).id;
  state.status='ready';api.publish(state);state.status='blocked';api.publish(state);api.publish(state);
  assert.equal(outbox().entries.length,2);assert.notEqual(outbox().entries.at(-1).id,priorNotice);
  for(let index=0;index<40;index++){state.error='Decision '+index;api.publish(state);}
  assert.equal(outbox().entries.length,32);
  // Recovery facts are bounded display text; full abandonment evidence stays in events.
  const projected=()=>JSON.parse(fs.readFileSync(path.join(dir,workflowId+'.json'),'utf8'));assert.equal(projected().recovery,undefined);
  state.nativeAbandonment={action:randomUUID(),window:'child-started',platform:'codex',batch:true,at:'x',slots:'SECRET'};state.gitLocks=['index.lock','HEAD.lock','config.lock','packed-refs.lock','refs/heads/x.lock','extra.lock'];api.publish(state);
  assert.equal(projected().recovery,'Native worker outcome abandoned by owner (child-started, batch); Git lock: index.lock, HEAD.lock, config.lock, packed-refs.lock, refs/heads/x.lock');assert(projected().recovery.length<=240);
  delete state.nativeAbandonment;state.gitLocks=[];api.publish(state);assert.equal(projected().recovery,undefined);
  // A planted secret environment value never reaches the projection or the outbox.
  process.env.FIXTURE_PLANTED_TOKEN='PlantedProjectionSecret-'+randomUUID();state.error='Failure mentioning '+process.env.FIXTURE_PLANTED_TOKEN;state.status='blocked';api.publish(state);
  assert(!fs.readFileSync(path.join(dir,workflowId+'.json'),'utf8').includes(process.env.FIXTURE_PLANTED_TOKEN));assert(!JSON.stringify(outbox()).includes(process.env.FIXTURE_PLANTED_TOKEN));assert.match(projected().summary,/\[redacted\]/);delete process.env.FIXTURE_PLANTED_TOKEN;
  api.beginNative({root,workflowId});
  api.reconcileStarts({root,workflowId:randomUUID()});
  assert.throws(()=>api.mutation(root,'codex',[id]),/starting/);
  api.reconcileStarts({root,workflowId});api.mutation(root,'codex',[id])();
  fs.symlinkSync('/tmp',path.join(root,'bad'));
  assert.throws(()=>api.claim({root:path.join(root,'bad'),agent:'codex',id,workflowId}),/Unsafe|owned|permission/i);
  const serviceApi=require('../container/cx-workflow-service.cjs');
  const {EventEmitter,once}=require('node:events');
  const serviceRoot=path.join(root,'service');fs.mkdirSync(serviceRoot);
  const stateFile=path.join(serviceRoot,'state.json');
  fs.writeFileSync(stateFile,JSON.stringify({id:workflowId,brief:{task:'Service fixture',platform:'codex'},status:'ready'}));
  const calls=[],children=[];
  const spawnChild=(exe,args)=>{calls.push(args);const child=new EventEmitter();child.pid=123;children.push(child);fs.writeFileSync(stateFile,JSON.stringify({id:workflowId,brief:{task:'Service fixture',platform:'codex'},status:'running',consumer:123}));fs.writeFileSync(path.join(serviceRoot,'consumer.lock'),'123');return child;};
  const service=serviceApi.startService({root:serviceRoot,id:workflowId,instance:'instance',spawnChild});
  await service.ready;
  assert.equal(calls[0][1],'run');children[0].emit('exit');
  fs.writeFileSync(stateFile,JSON.stringify({id:workflowId,brief:{task:'Service fixture',platform:'codex'},status:'paused'}));
  const response=await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance');
  assert.equal(response.accepted,true);assert.equal(calls[1][1],'resume');
  assert.match((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).error,/already running/);
  children[1].emit('exit');
  fs.writeFileSync(stateFile,JSON.stringify({id:workflowId,brief:{task:'Service fixture',platform:'codex'},status:'ready'}));
  assert.equal((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).accepted,true);
  assert.equal(calls[2][1],'run');children[2].emit('exit');
  await new Promise(resolve=>service.server.close(resolve));
  const restart=serviceApi.startService({root:serviceRoot,id:workflowId,instance:'instance',spawnChild});
  await restart.ready;
  assert.equal(calls.length,3);
  assert.equal(JSON.parse(fs.readFileSync(stateFile,'utf8')).status,'needs-recovery');
  assert.match((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).error,/recovery/);
  await new Promise(resolve=>restart.server.close(resolve));
  const failedRoot=path.join(root,'failed-service');fs.mkdirSync(failedRoot);
  fs.writeFileSync(path.join(failedRoot,'state.json'),JSON.stringify({id:workflowId,brief:{task:'Service fixture',platform:'codex'},status:'ready'}));
  const failed=serviceApi.startService({root:failedRoot,id:workflowId,instance:'failed',spawnChild:()=>{const child=new EventEmitter();child.pid=456;process.nextTick(()=>child.emit('exit',1));return child;}});
  const failedReceipt=await failed.ready;
  assert.equal(failedReceipt.listenerReady,true);assert.equal(failedReceipt.consumerStarted,false);assert.match(failedReceipt.startupError,/exited before ownership/);
  await new Promise(resolve=>failed.server.close(resolve));
  console.log('ok - native start guard, ownership persistence, serialization, exact IDs, projection allowlist');
} finally {fs.rmSync(root,{recursive:true,force:true});}

}
main().catch(error=>{console.error(error);process.exitCode=1;});
