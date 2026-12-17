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
  for(let index=0;index<40;index++){state.error='Decision '+index;api.publish(state);}
  assert.equal(outbox().entries.length,32);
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
  fs.writeFileSync(stateFile,JSON.stringify({status:'ready'}));
  const calls=[],children=[];
  const spawnChild=(exe,args)=>{calls.push(args);const child=new EventEmitter();child.pid=123;children.push(child);return child;};
  const service=serviceApi.startService({root:serviceRoot,id:workflowId,instance:'instance',spawnChild});
  await once(service.server,'listening');
  assert.equal(calls[0][1],'run');children[0].emit('exit');
  fs.writeFileSync(stateFile,JSON.stringify({status:'paused'}));
  const response=await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance');
  assert.equal(response.accepted,true);assert.equal(calls[1][1],'resume');
  assert.match((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).error,/already running/);
  children[1].emit('exit');
  fs.writeFileSync(stateFile,JSON.stringify({status:'ready'}));
  assert.equal((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).accepted,true);
  assert.equal(calls[2][1],'run');children[2].emit('exit');
  await new Promise(resolve=>service.server.close(resolve));
  const restart=serviceApi.startService({root:serviceRoot,id:workflowId,instance:'instance',spawnChild});
  await once(restart.server,'listening');
  assert.equal(calls.length,3);
  assert.match((await serviceApi.request(path.join(serviceRoot,'host-control.sock'),'instance')).error,/recovery/);
  await new Promise(resolve=>restart.server.close(resolve));
  console.log('ok - native start guard, ownership persistence, serialization, exact IDs, projection allowlist');
} finally {fs.rmSync(root,{recursive:true,force:true});}

}
main().catch(error=>{console.error(error);process.exitCode=1;});
