// Consumer membership and display projection; no native CLI or provider requests.
const assert=require('node:assert/strict'),fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {randomUUID}=require('node:crypto');
const api=require('../container/cx-workflow-sessions.cjs');
const root=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-claude-membership-'));
const workflow=randomUUID(),coordinator=randomUUID(),action=randomUUID(),nativeId='ad89cc3343a1a13f5';
let checks=0;
function check(name,fn){fn();console.log('ok '+(++checks)+' - '+name);}
function fixture(){return {id:workflow,brief:{platform:'claude',task:'Typed membership'},revision:1,status:'ready',coordinator,active:{id:action,phase:'implement'},sessions:[{agent:'claude',id:coordinator,role:'coordinator',status:'running',actionId:action}]};}
const input={nativeId,parentSession:coordinator,parentToolUseId:'toolu_native_agent',actionId:action};
const saved={...process.env};
try {
  process.env.CX_WORKFLOW_PROJECTION_DIR=path.join(root,'projections');process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);
  const projection=()=>JSON.parse(fs.readFileSync(path.join(root,'projections',workflow+'.json')));
  check('observed Claude agent has a typed native ID and no conversation UUID',()=>{
    const state=fixture(),row=api.observeClaudeSubagent(state,input);
    assert.deepEqual(row,{agent:'claude',id:null,kind:'claude-subagent',...input,role:'implementer',status:'running'});
    row.status='interrupted';assert.equal(api.observeClaudeSubagent(state,input),row);assert.equal(row.status,'interrupted');assert.equal(state.sessions.length,2);
    row.status='completed';assert.equal(api.observeClaudeSubagent(state,input).status,'completed');
  });
  check('parent, role, action and platform must match the existing issue coordinator',()=>{
    for(const modify of [s=>s.coordinator=randomUUID(),s=>s.active.id=randomUUID(),s=>s.active.phase='review',s=>s.brief.platform='codex',s=>s.sessions=[],s=>s.sessions[0].role='implementer']){
      const state=fixture();modify(state);const before=JSON.stringify(state);assert.throws(()=>api.observeClaudeSubagent(state,input));assert.equal(JSON.stringify(state),before);
    }
  });
  check('native identities are bounded strings; invalid data never creates a partial member',()=>{
    for(const fields of [{nativeId:''},{nativeId:'a'.repeat(129)},{nativeId:'a\n'},{nativeId:['agent']},{parentToolUseId:['tool']},{parentToolUseId:'../call'},{parentSession:['session']},{parentSession:coordinator+'\n'},{actionId:[action]}]){
      const state=fixture();assert.throws(()=>api.observeClaudeSubagent(state,{...input,...fields}));assert.equal(state.sessions.length,1);
    }
  });
  check('one native identity and one tool invocation cannot be rebound',()=>{
    const state=fixture();api.observeClaudeSubagent(state,input);
    for(const changed of [{parentToolUseId:'another_call'},{nativeId:'another_agent'},{actionId:randomUUID()}]){
      if(changed.actionId)state.active.id=changed.actionId;
      assert.throws(()=>api.observeClaudeSubagent(state,{...input,...changed}),/identity changed/);assert.equal(state.sessions.length,2);
    }
    state.active.id=action;api.observeClaudeSubagent(state,{...input,nativeId:'another_agent',parentToolUseId:'another_call'});assert.equal(state.sessions.length,3);
  });
  check('the existing participant bound includes typed children',()=>{
    const state=fixture();state.sessions.push(...Array.from({length:1023},()=>({agent:'claude',id:null,role:'implementer'})));
    assert.throws(()=>api.observeClaudeSubagent(state,input),/limit/);assert.equal(state.sessions.length,1024);
  });
  check('projection preserves only typed identity and status, never native payloads',()=>{
    const state=fixture(),row=api.observeClaudeSubagent(state,input);row.transcript='PRIVATE_PAYLOAD';row.prompt='PRIVATE_PAYLOAD';row.agent_transcript_path='PRIVATE_PAYLOAD';
    api.publish(state);assert.deepEqual(projection().sessions[1],{agent:'claude',id:null,role:'implementer',status:'running',actionId:action,kind:'claude-subagent',nativeId,parentSession:coordinator,parentToolUseId:input.parentToolUseId});assert(!JSON.stringify(projection()).includes('PRIVATE_PAYLOAD'));
  });
  check('malformed, missing-parent and duplicate typed projections cannot flatten into ordinary history',()=>{
    for(const modify of [s=>s.sessions[1].id=nativeId,s=>s.sessions[1].id=randomUUID(),s=>s.sessions[1].kind='conversation',s=>s.sessions[1].agent='codex',s=>s.sessions[1].status={},s=>s.sessions[1].parentSession=randomUUID(),s=>s.sessions.shift(),s=>s.sessions.push({...s.sessions[1]}),s=>s.sessions.push({...s.sessions[1],nativeId:'other'})]){
      const state=fixture();api.observeClaudeSubagent(state,input);modify(state);assert.throws(()=>api.publish(state));
    }
  });
  check('history protection belongs to the parent UUID, including UUID-shaped native agent IDs',()=>{
    const state=fixture(),history=path.join(root,'history'),other=randomUUID();fs.mkdirSync(history,{mode:0o700});
    const row=api.observeClaudeSubagent(state,{...input,nativeId:other});assert.equal(row.id,null);
    api.claim({root:history,agent:'claude',id:coordinator,workflowId:workflow,actionId:action});
    api.publish(state);assert.equal(projection().sessions[1].nativeId,other);assert.equal(projection().sessions[1].id,null);
    assert.throws(()=>api.mutation(history,'claude',[coordinator]),/owned/);
    assert.throws(()=>api.mutation(history,'claude',[nativeId]),/identity/);
    api.mutation(history,'claude',[other])();assert(!fs.existsSync(path.join(history,'cx-workflow-owned',other+'.json')));
    api.releaseStopped({root:history,workflowId:workflow,sessions:state.sessions});api.mutation(history,'claude',[coordinator])();
    assert(!fs.existsSync(path.join(history,'cx-live','workflow-'+workflow+'.json')));
  });
  console.log(checks+' Claude membership checks passed; no native dispatch or completion claim');
}finally{process.env=saved;fs.rmSync(root,{recursive:true,force:true});}
