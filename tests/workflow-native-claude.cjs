// Fixtures must never appear in the Sessions list of the CX session running this suite.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT;
// Offline callback/protocol checks. No native CLI, model or provider requests.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawnSync,spawn}=require('node:child_process'),{randomUUID}=require('node:crypto');
const native=require('../container/cx-workflow-native-spawn.cjs'),claude=require('../container/cx-workflow-native-claude.cjs'),common=require('../container/cx-workflow-parent.cjs');
const root=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-cl-Ω ')),saved={...process.env},workflow=randomUUID(),coordinator=randomUUID();
const git=args=>{const r=spawnSync('git',['-C',root,...args],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);return r.stdout.trim();};
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));let count=0;
async function check(name,fn){await fn();console.log('PASS '+name);count++;}
// Owner abandonment through the real recover CLI. The live test process is the
// launcher while hooks run; a reaped process replaces it before abandonment.
async function reaped(){const child=spawn('sleep',['30'],{detached:true,stdio:'ignore'});await new Promise(r=>child.once('spawn',r));const identity=common.processIdentity(child.pid),exited=new Promise(r=>child.once('exit',r));process.kill(-child.pid,'SIGKILL');await exited;return identity;}
function recoverable(f){const runtime=require('../container/cx-workflow');process.env.CX_AGENT='claude';process.env.CX_WORKFLOW_HOME=root;f.state.identity=runtime.captureIdentity('claude',null);f.config.identityDigest=native.digest(f.state.identity);Object.assign(f.state,{next:'review',pending:[],seen:[],decisions:''});f.save();
  const dir=f.config.workflowDirectory;return {recover:(...flags)=>runtime.main(['recover',workflow,'--reconciled',...flags]),saved:()=>common.record(path.join(dir,'state.json')),events:()=>{try{return fs.readFileSync(path.join(dir,'events.jsonl'),'utf8').split('\n').filter(Boolean).map(JSON.parse).filter(row=>row.kind==='native-abandoned'&&row.action===f.config.action);}catch(error){if(error.code==='ENOENT')return [];throw error;}},interrupt(extra={}){f.state.status='needs-recovery';f.state.active.nativeSpawn={file:f.file,phase:'implement',...extra};f.save();}};}
async function until(fn){const deadline=Date.now()+60000;while(!fn()){assert(Date.now()<deadline,'Offline protocol timed out');await pause(5);}}
function fixture(){
  const action=randomUUID(),directory=path.join(root,workflow,'native-'+action);fs.mkdirSync(directory,{recursive:true,mode:0o700});
  const state={id:workflow,revision:1,coordinator,corrections:2,status:'ready',worktree:root,identity:{selected:'fixture'},brief:{platform:'claude',repository:root,workers:{dispatch:'native',hookAuthorization:'authorize'}},sessions:[{agent:'claude',id:coordinator,role:'coordinator',status:'running',actionId:action}],active:{id:action,phase:'implement',head:git(['rev-parse','HEAD'])}};
  const input=claude.argumentsFor('Focused accepted brief B; no parent history.',action),config={schema:1,platform:'claude',nativeVersion:'2.1.358',workflow,workflowDirectory:path.dirname(directory),action,coordinator,revision:1,head:state.active.head,phase:'implement',worktree:root,corrections:2,identityDigest:native.digest(state.identity),briefDigest:native.digest(state.brief),argumentsDigest:native.digest(input),launcher:common.processIdentity()},file=path.join(directory,'config.json');
  const save=()=>{common.atomic(file,config);common.atomic(path.join(config.workflowDirectory,'state.json'),state);};save();
  const base={session_id:coordinator,cwd:root},event={...base,hook_event_name:'PreToolUse',tool_name:'Agent',tool_use_id:'toolu_focused',tool_input:input,permission_mode:'default'};
  return {state,config,file,directory,input,event,base,save,audit:path.join(directory,'audit-'+native.digest(event.tool_use_id)+'.json'),intent:path.join(directory,'spawn-intent.json')};
}
function call(f,event,env={}){return spawnSync(process.execPath,[path.resolve(__dirname,'../container/cx-workflow-native-claude.cjs'),'hook',f.file],{env:{...process.env,CX_WORKFLOW_ID:workflow,...env},input:typeof event==='string'?event:JSON.stringify(event),encoding:'utf8',timeout:10000,maxBuffer:8192});}
function startup(f){const r=call(f,{...f.base,hook_event_name:'SessionStart'});assert.equal(r.status,0,r.stderr);assert.equal(r.stdout,'');}
function metadata(f){const declaration=claude.hooks(f.file);return {initialized:{claude_code_version:'2.1.358',hook_on_failure_supported:true},settings:{effective:{hooks:declaration}},listing:{events:Object.keys(declaration).map(name=>({name,hookCount:1})),hooks:Object.entries(declaration).map(([event,[group]])=>({event,matcher:group.matcher,source:'flagSettings',type:'command',commandText:group.hooks[0].command,timeout:30})),policy:{disabledByPolicy:false,managedOnly:false,pluginOnly:false,allDisabled:false}}};}
async function protocol(f,{mutate=()=>{},hold=false}={}){
  const data=metadata(f);mutate(data);const messages=[],failures=[],events=[];let held;
  const p=claude.protocol({file:f.file,input:'DISPATCH_PROMPT_B',onEvent:event=>events.push(event.type)});
  const answer=(v,response)=>p.feed(JSON.stringify({type:'control_response',response:{subtype:'success',request_id:v.request_id,response}})+'\n');
  p.start({write:line=>{const v=JSON.parse(line);messages.push(v);if(v.type==='control_request'){
    const response=v.request.subtype==='initialize'?data.initialized:v.request.subtype==='get_settings'?data.settings:data.listing;
    if(hold&&messages.filter(x=>x.type==='control_request').length>3){held=()=>answer(v,response);return;}queueMicrotask(()=>answer(v,response));
  }},end:()=>{}},error=>failures.push(error));
  await until(()=>messages.some(v=>v.type==='user')||failures.length);
  return {p,data,messages,failures,events,release:()=>{hold=false;held?.();},agent:()=>p.feed(JSON.stringify({type:'assistant',session_id:coordinator,parent_tool_use_id:null,message:{content:[{type:'tool_use',id:f.event.tool_use_id,name:'Agent',input:f.input}]}})+'\n')};
}
async function admitted(f){startup(f);const client=await protocol(f);assert.equal(client.failures.length,0);client.agent();await until(()=>fs.existsSync(f.audit)||client.failures.length);assert.equal(client.failures.length,0);client.p.close();return f;}
function started(f,nativeId='a_native_non_uuid'){const r=call(f,{...f.base,hook_event_name:'SubagentStart',agent_type:'general-purpose',agent_id:nativeId,prompt:'PRIVATE_NATIVE_PAYLOAD'});assert.equal(r.status,0,r.stderr);return nativeId;}
function stopped(f,nativeId){const r=call(f,{...f.base,hook_event_name:'SubagentStop',agent_type:'general-purpose',agent_id:nativeId,last_assistant_message:'PRIVATE_NATIVE_PAYLOAD'});assert.equal(r.status,0,r.stderr);}
function foreground(f,nativeId){return {event:{type:'user',session_id:coordinator,parent_tool_use_id:null,tool_use_result:{agentId:nativeId,output:'PRIVATE_NATIVE_PAYLOAD'},message:{content:[{type:'tool_result',tool_use_id:f.event.tool_use_id,content:'PRIVATE_NATIVE_PAYLOAD'}]}},result:{type:'result',subtype:'success',is_error:false,session_id:coordinator,result:'bounded handoff'}};}
(async()=>{try{
  process.env.CLAUDE_CONFIG_DIR=path.join(root,'profile');fs.mkdirSync(process.env.CLAUDE_CONFIG_DIR,{mode:0o700});
  // The worktree is this suite's root; keep its own state directories out of Git status.
  git(['init','-q']);fs.appendFileSync(path.join(root,'.git/info/exclude'),'/'+workflow+'/\n');git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initialize','--allow-empty']);
  await check('focused Claude arguments are foreground and have no model/policy/history overrides',()=>{const f=fixture();assert.deepEqual(Object.keys(f.input).sort(),['description','prompt','run_in_background','subagent_type']);assert.equal(f.input.subagent_type,'general-purpose');assert.equal(f.input.run_in_background,false);assert.throws(()=>claude.argumentsFor('x'.repeat(65537)));for(const groups of Object.values(claude.hooks(f.file)))assert.equal(groups[0].hooks[0].onFailure,'block');});
  await check('the declared native shell command preserves source/config path boundaries',()=>{const f=fixture(),command=claude.hooks(f.file).SessionStart[0].hooks[0].command,r=spawnSync('bash',['-c',command],{env:{...process.env,CX_WORKFLOW_ID:workflow},input:JSON.stringify({...f.base,hook_event_name:'SessionStart'}),encoding:'utf8',timeout:10000,maxBuffer:8192});assert.equal(r.status,0,r.stderr);assert.equal(r.stdout,'');assert(fs.existsSync(path.join(f.directory,'session-start.json')));});
  await check('one native protocol withholds the prompt until effective settings and hooks pass',async()=>{const f=fixture(),c=await protocol(f);assert.deepEqual(c.messages.slice(0,3).map(v=>v.request.subtype),['initialize','get_settings','get_hooks_listing']);assert.equal(c.messages[3].message.content,'DISPATCH_PROMPT_B');c.p.close();});
  await check('one large tool result passes, an event above 16 MiB refuses',async()=>{const f=fixture(),c=await protocol(f),row=size=>JSON.stringify({type:'user',session_id:coordinator,parent_tool_use_id:null,message:{role:'user',content:[{type:'tool_result',content:'x'.repeat(size)}]}})+'\n';for(let n=0;n<4;n++)c.p.feed(row(3*1024*1024));assert.equal(c.failures.length,0);assert.throws(()=>c.p.feed(row(16*1024*1024)),/event exceeds bound/);c.p.close();});
  await check('conversation output before the controlled prompt cannot establish a result',()=>{const f=fixture(),messages=[],p=claude.protocol({file:f.file,input:'not yet admitted'});p.start({write:line=>messages.push(JSON.parse(line)),end:()=>{}},()=>{});assert.throws(()=>p.feed(JSON.stringify({type:'result',subtype:'success',is_error:false,session_id:coordinator})+'\n'),/preceded authorized prompt/);assert(!messages.some(v=>v.type==='user'));p.close();});
  await check('disabled policy, unavailable failure blocking and changed guard declarations refuse before prompt',async()=>{for(const mutate of [d=>d.initialized.hook_on_failure_supported=false,d=>d.initialized.claude_code_version='other',d=>d.listing.policy.allDisabled=true,d=>d.listing.policy.managedOnly=true,d=>d.listing.hooks.shift(),d=>d.settings.effective.hooks.PreToolUse[0].hooks[0].onFailure='continue']){const c=await protocol(fixture(),{mutate});assert.equal(c.failures.length,1);assert(!c.messages.some(v=>v.type==='user'));c.p.close();}});
  await check('matching rewrite hooks refuse while unrelated native hooks remain effective',()=>{const f=fixture();for(const matcher of ['*','Agent','Agent|Bash','.*']){const d=metadata(f);d.listing.hooks.push({event:'PreToolUse',matcher,type:'command',commandText:'other',source:'userSettings'});assert.throws(()=>claude.audit(f.file,d.settings,d.listing,d.initialized));}const d=metadata(f);d.listing.hooks.push({event:'PreToolUse',matcher:'Bash',type:'command',commandText:'other',source:'userSettings'});claude.audit(f.file,d.settings,d.listing,d.initialized);});
  await check('custom agent definitions refuse without running a model or changing native policy',async()=>{const dir=path.join(process.env.CLAUDE_CONFIG_DIR,'agents');fs.mkdirSync(dir);fs.writeFileSync(path.join(dir,'custom.md'),'---\nname: general-purpose\n---\n');try{const c=await protocol(fixture());assert.equal(c.failures.length,1);assert.equal(c.messages.length,0);c.p.close();}finally{fs.rmSync(dir,{recursive:true});}});
  await check('an Agent call receives its own composition audit before immutable consumption',async()=>{const f=fixture();startup(f);const c=await protocol(f,{hold:true});c.agent();await pause(20);assert(!fs.existsSync(f.audit));assert(!fs.existsSync(f.intent));c.release();await until(()=>fs.existsSync(f.audit));assert.equal(c.messages.filter(v=>v.type==='control_request').length,5);const r=call(f,f.event);assert.equal(r.status,0,r.stderr);assert.equal(r.stdout,'');assert.equal(JSON.parse(fs.readFileSync(f.intent)).permissionMode,'default');c.p.close();});
  await check('duplicate calls cannot consume the same intent even with a valid audit',async()=>{const f=await admitted(fixture());assert.equal(call(f,f.event).status,0);const before=fs.readFileSync(f.intent);assert.equal(call(f,f.event).status,2);assert.deepEqual(fs.readFileSync(f.intent),before);});
  await check('concurrent callback processes can consume only one durable spawn intent',async()=>{const f=await admitted(fixture());const run=()=>new Promise((resolve,reject)=>{const child=spawn(process.execPath,[path.resolve(__dirname,'../container/cx-workflow-native-claude.cjs'),'hook',f.file],{env:{...process.env,CX_WORKFLOW_ID:workflow},stdio:['pipe','ignore','ignore']});child.on('error',reject);child.on('close',resolve);child.stdin.end(JSON.stringify(f.event));});assert.deepEqual((await Promise.all([run(),run()])).sort(),[0,2]);assert(fs.existsSync(f.intent));});
  await check('authority is reread after a blocked native composition audit',async()=>{const f=fixture();startup(f);const c=await protocol(f,{hold:true});const accepted=claude.consume(f.file,f.event,{verifyCaller:()=>{}});c.agent();f.state.corrections++;f.save();c.release();await assert.rejects(accepted,/action changed/);assert(!fs.existsSync(f.intent));c.p.close();});
  await check('foreign, recursive, background and argument-changing calls refuse without creation',async()=>{for(const mutate of [e=>e.session_id=randomUUID(),e=>e.cwd=root+'/other',e=>e.agent_id='nested',e=>e.parent_tool_use_id='parent',e=>e.tool_name='Task',e=>e.tool_input={...e.tool_input,run_in_background:true},e=>e.tool_input={...e.tool_input,subagent_type:'Explore'},e=>e.tool_input={...e.tool_input,prompt:'unrelated history'},e=>e.tool_input={...e.tool_input,model:'override'},e=>e.tool_use_id=['bad']]){const f=await admitted(fixture()),event=structuredClone(f.event);mutate(event);assert.equal(call(f,event).status,2);assert(!fs.existsSync(f.intent));}});
  await check('Claude dispatch waits without follow-ups and records SendMessage denials',()=>{
    const f=fixture();startup(f);
    const prompt=require('../container/cx-workflow').prompt(f.state,'dispatcher',{});
    assert.match(prompt,/unavailable and denied/);assert.match(prompt,/cx-workflow checks/);
    assert.equal(call(f,{...f.event,tool_name:'SendMessage'}).status,2);
    assert.equal(native.denials(f.file).denials.at(-1).check,'follow-up');
  });
  await check('ordinary native tools pass, but Skill activation and child context follow-ups refuse',()=>{const f=fixture();startup(f);assert.equal(call(f,{...f.event,tool_name:'Read'}).status,0);for(const tool_name of ['Skill','SendMessage','TaskOutput','TaskStop','send_input'])assert.equal(call(f,{...f.event,tool_name}).status,2);assert(!fs.existsSync(f.intent));});
  await check('missing startup, stale launcher and malformed/oversized callbacks refuse',()=>{const f=fixture();assert.equal(call(f,f.event).status,2);startup(f);assert.equal(call(f,f.event,{CX_WORKFLOW_ID:'other'}).status,2);f.config.launcher.start='0';f.save();assert.equal(call(f,f.event).status,2);for(const input of ['{','x'.repeat(131073)])assert.equal(call(f,input).status,2);assert(!fs.existsSync(f.intent));});
  await check('changed action, brief, correction, phase, head or identity cannot consume',async()=>{for(const mutate of [f=>f.state.active.id=randomUUID(),f=>f.state.revision++,f=>f.state.corrections++,f=>f.state.brief.task='changed',f=>f.state.identity.selected='other',f=>f.config.phase='review',f=>f.state.active.head='a'.repeat(40)]){const f=await admitted(fixture());mutate(f);f.save();assert.equal(call(f,f.event).status,2);assert(!fs.existsSync(f.intent));}});
  await check('HEAD and stop markers are checked after composition verification',async()=>{for(const marker of ['control.json','host-restart.json']){const f=await admitted(fixture()),target=path.join(f.config.workflowDirectory,marker);common.atomic(target,{});assert.equal(call(f,f.event).status,2);assert(!fs.existsSync(f.intent));fs.unlinkSync(target);}const f=await admitted(fixture());git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Changed','--allow-empty']);assert.equal(call(f,f.event).status,2);assert(!fs.existsSync(f.intent));});
  await check('watch isolates native assistant output by action and parent tool use',async()=>{
    const f=await admitted(fixture());recoverable(f);
    assert.equal(call(f,f.event).status,0);
    started(f);
    const {nativeId,parentToolUseId}=claude.observed(f.file);
    const children=[{nativeId,toolUseId:parentToolUseId},{nativeId:'sibling',toolUseId:'second'}];
    f.state.active.nativeSpawn={batch:true,children};
    const publish=require('../container/cx-workflow').nativeOutput(f.state,f.state.sessions[0],true);
    const say=(parent_tool_use_id,text,extra={})=>publish({type:'assistant',session_id:coordinator,
      parent_tool_use_id,message:{content:[{type:'text',text},{type:'thinking',text:'private'}]},...extra});
    say(parentToolUseId,'x'.repeat(5000));
    say('second','other');
    say(parentToolUseId,'first sk-PRIVATE123456');
    say(null,'dispatcher');
    say('second','mismatch',{agent_id:nativeId});
    say('unknown','unmatched');
    say(parentToolUseId,'foreign',{session_id:randomUUID()});
    const reader=spawnSync('python3',['-B','-c',`
import sys,json
sys.path.insert(0,sys.argv[1])
from cx_workflows import output_lines
with open(sys.argv[2]) as stream:
    snapshot=json.load(stream)
action,child=sys.argv[3:]
assert output_lines(snapshot,action,child)[-1]=='first [REDACTED]'
assert output_lines(snapshot,action,'sibling')==['other']
assert not output_lines(snapshot,'stale',child)
assert not output_lines(snapshot,action,'missing')
assert len(snapshot['children'][0]['text'])<=4096
`,path.resolve(__dirname,'../bin'),path.join(root,workflow,'output.json'),f.config.action,nativeId],{encoding:'utf8'});
    assert.equal(reader.status,0,reader.stderr);
    stopped(f,nativeId);
  });
  await check('lifecycle records require the exact consumed intent and native child',async()=>{const f=await admitted(fixture());assert.equal(call(f,{...f.base,hook_event_name:'SubagentStart',agent_type:'general-purpose',agent_id:'a_native'}).status,2);assert.equal(call(f,f.event).status,0);for(const fields of [{agent_type:'Explore'},{agent_id:['bad']},{parent_tool_use_id:'foreign'}])assert.equal(call(f,{...f.base,hook_event_name:'SubagentStart',agent_type:'general-purpose',agent_id:'a_native',...fields}).status,2);const child=started(f);assert.equal(call(f,{...f.base,hook_event_name:'SubagentStart',agent_type:'general-purpose',agent_id:'another'}).status,2);assert.equal(call(f,{...f.base,hook_event_name:'SubagentStop',agent_type:'general-purpose',agent_id:'another'}).status,2);stopped(f,child);assert.deepEqual(claude.observed(f.file),{nativeId:child,parentSession:coordinator,parentToolUseId:f.event.tool_use_id,actionId:f.config.action});assert(!fs.readFileSync(path.join(f.directory,'child-stop.json'),'utf8').includes('PRIVATE_NATIVE_PAYLOAD'));});
  await check('a partial lifecycle publication is retained and cannot be silently replaced',async()=>{const f=await admitted(fixture());assert.equal(call(f,f.event).status,0);fs.writeFileSync(path.join(f.directory,'child-start.json.lock'),'');assert.equal(call(f,{...f.base,hook_event_name:'SubagentStart',agent_type:'general-purpose',agent_id:'a_native'}).status,2);assert(!fs.existsSync(path.join(f.directory,'child-start.json')));assert(fs.existsSync(path.join(f.directory,'child-start.json.lock')));});
  await check('SubagentStop alone never proves foreground completion or retains native payload',async()=>{const f=await admitted(fixture());assert.equal(call(f,f.event).status,0);const child=started(f);stopped(f,child);assert.throws(()=>claude.foregroundProof(f.file));const proof=foreground(f,child),expected=claude.foregroundProof(f.file,proof.event,proof.result);assert.equal(expected.kind,'claude-foreground-agent');assert(!JSON.stringify(expected).includes('PRIVATE_NATIVE_PAYLOAD'));for(const change of [p=>p.event.parent_tool_use_id='nested',p=>p.event.session_id=randomUUID(),p=>p.event.tool_use_result.agentId='other',p=>p.event.message.content[0].tool_use_id='other',p=>p.event.message.content[0].is_error=true,p=>p.event.message.content[0].is_error='false',p=>p.event.tool_use_result.isAsync=true,p=>p.event.tool_use_result.status='async_launched',p=>p.result.is_error=true,p=>p.result.subtype='error',p=>p.result.session_id=randomUUID()]){const p=structuredClone(proof);change(p);assert.throws(()=>claude.foregroundProof(f.file,p.event,p.result));}});
  await check('consumed unknown outcomes refuse explicit recovery without replay or budget changes',async()=>{const f=await admitted(fixture());assert.equal(call(f,f.event).status,0);f.state.active.nativeSpawn={file:f.file,phase:'implement'};process.env.CX_WORKFLOW_HOME=root;const before=fs.readFileSync(f.intent);assert.throws(()=>native.completion(f.state),/unresolved/);assert(require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));assert.equal(f.state.corrections,2);assert.deepEqual(fs.readFileSync(f.intent),before);});
  await check('exact saved foreground completion recovers to review without inventing a child UUID',async()=>{const f=await admitted(fixture());assert.equal(call(f,f.event).status,0);const child=started(f);stopped(f,child);const p=foreground(f,child),proof=claude.foregroundProof(f.file,p.event,p.result);f.state.active.nativeSpawn={file:f.file,phase:'implement',child,childCompleted:true,parentCompleted:true,completionProof:proof};const value={schema:1,workflow,action:f.config.action,revision:1,coordinator,child,toolUseId:f.event.tool_use_id,proof,report:'bounded handoff'};common.atomic(path.join(f.directory,'completion.json'),value);process.env.CX_WORKFLOW_HOME=root;assert.deepEqual(native.completion(f.state),value);process.env.CX_WORKFLOW_HOME=path.relative(process.cwd(),root);assert.deepEqual(native.completion(f.state),value);f.state.active.nativeSpawn.parentCompleted=false;assert.throws(()=>native.completion(f.state),/reconciliation/);});
  await check('single Claude unknown outcomes refuse, then abandon only after a verified reap',async()=>{
    for(const window of ['before-native-start','child-started','child-stopped']){
      const f=fixture(),r=recoverable(f);await admitted(f);assert.equal(call(f,f.event).status,0);let child=null;
      if(window!=='before-native-start')child=started(f);if(window==='child-stopped')stopped(f,child);
      r.interrupt(child?{child,parentCompleted:window==='child-stopped'}:{});
      assert(require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));
      const before=fs.readFileSync(f.intent);
      await assert.rejects(r.recover(),/unresolved/);await assert.rejects(r.recover('--abandon-native'),/still live/);assert.equal(r.events().length,0);
      f.config.launcher=await reaped();f.save();await r.recover('--abandon-native');
      const s=r.saved(),[event]=r.events();assert.equal(r.events().length,1);assert.equal(s.active,null);assert.equal(s.status,'ready');assert.equal(s.next,'review');assert.equal(s.corrections,2);assert.equal(s.nativeAbandonment.window,window);
      assert.equal(event.platform,'claude');assert.deepEqual(event.slots,[{name:'implementer',consumed:true,toolUseId:f.event.tool_use_id,started:!!child,stopped:window==='child-stopped'}]);
      assert(s.sessions.every(row=>row.status!=='running'));assert.deepEqual(fs.readFileSync(f.intent),before);
      await assert.rejects(r.recover('--abandon-native'),/No native worker action/);assert.equal(r.events().length,1);
    }
  });
  await check('recovery retains the Claude coordinator and permits one newly audited dispatch',async()=>{
    for(const consumed of [false,true]){
      const old=fixture(),r=recoverable(old);await admitted(old);
      if(consumed)assert.equal(call(old,old.event).status,0);
      old.config.launcher=old.state.active.group=await reaped();r.interrupt();
      await r.recover(...(consumed?['--abandon-native']:[]));
      const recovered=r.saved(),fresh=fixture();
      Object.assign(fresh.state,recovered,{active:fresh.state.active});
      fresh.config.identityDigest=native.digest(fresh.state.identity);fresh.save();
      await admitted(fresh);assert.equal(call(fresh,fresh.event).status,0);assert.equal(call(fresh,fresh.event).status,2);
      assert.equal(fs.existsSync(old.intent),consumed);
    }
  });
  await check('single Claude valid completion refuses abandonment and recovers to review',async()=>{
    const f=fixture(),r=recoverable(f);await admitted(f);assert.equal(call(f,f.event).status,0);const child=started(f);stopped(f,child);const p=foreground(f,child),proof=claude.foregroundProof(f.file,p.event,p.result);
    common.atomic(path.join(f.directory,'completion.json'),{schema:1,workflow,action:f.config.action,revision:1,coordinator,child,toolUseId:f.event.tool_use_id,proof,report:'bounded handoff'});
    r.interrupt({child,childCompleted:true,parentCompleted:true,completionProof:proof});
    assert(!require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));
    await assert.rejects(r.recover('--abandon-native'),/resolved/);
    await r.recover();const s=r.saved();assert.equal(s.active,null);assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.equal(r.events().length,0);
  });
  console.log(count+' Claude native guard/protocol checks passed; offline only');
}finally{process.env=saved;fs.rmSync(root,{recursive:true,force:true});}})().catch(error=>{console.error(error.stack);process.exitCode=1;});
