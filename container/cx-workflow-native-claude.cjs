// Claude foreground Agent guard and metadata protocol. Native policy remains
// authoritative; this helper never returns a permission-allow decision.
const fs=require('node:fs'),path=require('node:path'),{spawnSync}=require('node:child_process'),{randomUUID}=require('node:crypto');
const native=require('./cx-workflow-native-spawn.cjs'),common=require('./cx-workflow-parent.cjs');
const id=value=>typeof value==='string'&&value.length>0&&value.length<=128&&!/[^A-Za-z0-9_-]/.test(value);
const uuid=value=>typeof value==='string'&&value.length===36&&native.UUID.test(value);
// Matches the limit for one event in cx-workflow, plus its line break.
const EVENT_LIMIT=16*1024*1024+1;
// A hook usually needs less than a second. On a busy computer, 8 seconds were not always enough, and the
// worker then failed at its start.
const TIMEOUT=30;
const quote=value=>"'"+value.replaceAll("'","'\\''")+"'";
function argumentsFor(prompt,action,worker){native.argumentsFor(prompt,action,worker);return {description:action?'CX '+action.replaceAll('-','').slice(0,20)+(worker?' '+worker:''):'Focused CX implementer',prompt,subagent_type:'general-purpose',run_in_background:false};}
function hooks(file){
  const command=[fs.realpathSync(process.execPath),fs.realpathSync(__filename),'hook',file].map(quote).join(' ');
  return Object.fromEntries(['SessionStart','PreToolUse','SubagentStart','SubagentStop'].map(event=>[event,[{...(event==='PreToolUse'?{matcher:'*'}:{}),hooks:[{type:'command',command,timeout:TIMEOUT,onFailure:'block'}]}]]));
}
function configuration(file){
  const config=common.record(file);
  if(config.schema!==1||config.platform!=='claude'||config.nativeVersion!=='2.1.358'||!uuid(config.workflow)||!uuid(config.action)||!uuid(config.coordinator)||!['review','implement'].includes(config.phase)||!path.isAbsolute(config.worktree||'')||!path.isAbsolute(config.workflowDirectory||'')||!path.isAbsolute(file)||path.dirname(file)!==path.join(config.workflowDirectory,'native-'+config.action)||path.basename(file)!=='config.json')throw Error('Invalid Claude callback configuration');
  return config;
}
function authority(config,state,recovery=false){
  if(state.id!==config.workflow||state.revision!==config.revision||state.coordinator!==config.coordinator||state.active?.id!==config.action||state.active.phase!==config.phase||state.active.head!==config.head||state.worktree!==config.worktree||state.corrections!==config.corrections||native.digest(state.identity)!==config.identityDigest||native.digest(state.brief)!==config.briefDigest||state.brief.platform!=='claude'||!native.enabled(state.brief)||!recovery&&state.status!=='ready')throw Error('Claude callback action changed');
}
function identity(config){return {schema:1,platform:'claude',workflow:config.workflow,action:config.action,revision:config.revision,parentSession:config.coordinator,head:config.head,argumentsDigest:config.argumentsDigest,generationDigest:native.digest(config.launcher)};}
function same(value,expected){return native.digest(value)===native.digest(expected);}
function once(file,value,exclusive=false){
  if(!exclusive&&fs.existsSync(file)){if(!same(common.record(file),value))throw Error('Claude callback identity changed');return;}
  // Keep a creation sentinel even if publication fails. A partial or uncertain
  // callback must never be silently replaced by a later native generation.
  const fd=fs.openSync(file+'.lock','wx',0o600);try{fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  common.atomic(file,value);
}
function session(config,file){const value=common.record(path.join(path.dirname(file),'session-start.json'));if(!same(value,identity(config)))throw Error('Claude session generation changed');return value;}
function intent(config,file){
  const value=common.record(path.join(path.dirname(file),'spawn-intent.json'));
  if(!id(value.parentToolUseId)||!same(value,{...identity(config),parentToolUseId:value.parentToolUseId,permissionMode:value.permissionMode})||value.permissionMode!==null&&(typeof value.permissionMode!=='string'||value.permissionMode.length>120))throw Error('Claude spawn intent changed');
  return value;
}
function child(config,file,name='child-start.json'){
  const expected=intent(config,file),value=common.record(path.join(path.dirname(file),name));
  if(!id(value.nativeId)||!same(value,{...expected,kind:'claude-subagent',nativeId:value.nativeId}))throw Error('Claude child callback changed');
  return value;
}
function auditFile(file,toolUseId){if(!id(toolUseId))throw Error('Invalid Claude tool identity');return path.join(path.dirname(file),'audit-'+native.digest(toolUseId)+'.json');}
async function waitAudit(config,file,toolUseId){
  const target=auditFile(file,toolUseId),expected={...identity(config),parentToolUseId:toolUseId,compositionVerified:true},deadline=Date.now()+(TIMEOUT-10)*1000;
  for(;;){if(fs.existsSync(target)){if(!same(common.record(target),expected))throw Error('Claude hook audit changed');return;}if(Date.now()>=deadline)throw Error('Claude native hook audit unavailable');await new Promise(resolve=>setTimeout(resolve,20));}
}
async function consume(file,event,{verifyCaller=native.caller}={}){
  const config=configuration(file);verifyCaller(config);const state=common.record(path.join(config.workflowDirectory,'state.json'));authority(config,state);
  if(event.session_id!==config.coordinator||event.cwd!==config.worktree)throw Error('Claude callback parent/worktree changed');
  const directory=path.dirname(file),base=identity(config);
  if(event.hook_event_name==='SessionStart'){
    if(event.agent_id!=null||event.parent_tool_use_id!=null)throw Error('Claude startup is not the coordinator');once(path.join(directory,'session-start.json'),base);return;
  }
  session(config,file);
  if(event.hook_event_name==='PreToolUse'){
    if(typeof event.tool_name!=='string'||event.tool_name.length>256)throw Error('Claude tool identity unavailable');
    // Skill activation can register additional hooks. Activation/composition is
    // deliberately unsupported in this primitive, along with child follow-ups.
    if(typeof event.tool_name==='string'&&(/(?:send_input|send_message|followup_task|interrupt_agent)/i.test(event.tool_name)||['Skill','SendMessage','TaskOutput','TaskStop'].includes(event.tool_name)))throw Object.assign(Error('Claude handoff cannot activate hooks or send child follow-ups'),{check:event.tool_name==='Skill'?'guard':'follow-up'});
    if(config.batch){if(native.isSpawn(event.tool_name))await waitAudit(config,file,event.tool_use_id);return require('./cx-workflow-native-batch.cjs').pretool(config,file,event);}
    if(!native.isSpawn(event.tool_name))return;
    if(config.phase!=='implement'||event.tool_name!=='Agent'||event.agent_id!=null||event.parent_tool_use_id!=null||!id(event.tool_use_id)||native.digest(event.tool_input)!==config.argumentsDigest)throw Error('Claude spawn is outside the focused handoff');
    await waitAudit(config,file,event.tool_use_id);
    authority(config,common.record(path.join(config.workflowDirectory,'state.json')));
    const head=spawnSync('git',['-C',config.worktree,'rev-parse','HEAD'],{encoding:'utf8',timeout:5000,maxBuffer:4096});if(head.status!==0||head.stdout.trim()!==config.head)throw Error('Claude implementation head changed');
    if(fs.existsSync(path.join(config.workflowDirectory,'control.json'))||fs.existsSync(path.join(config.workflowDirectory,'host-restart.json')))throw Error('Claude dispatch stopped');
    // Creation is never idempotent: even the same tool call cannot consume twice.
    const target=path.join(directory,'spawn-intent.json');if(fs.existsSync(target)||fs.existsSync(target+'.lock'))throw Error('Claude spawn intent is already consumed');
    once(target,{...base,parentToolUseId:event.tool_use_id,permissionMode:typeof event.permission_mode==='string'?event.permission_mode.slice(0,120):null},true);return;
  }
  if(!['SubagentStart','SubagentStop'].includes(event.hook_event_name)||config.phase!=='implement'||event.agent_type!=='general-purpose'||!id(event.agent_id))throw Error('Unexpected Claude child callback');
  if(config.batch){const batch=require('./cx-workflow-native-batch.cjs');if(event.hook_event_name==='SubagentStart')return batch.start(config,file,event.agent_id,event.parent_tool_use_id);const start=batch.starts(config,file).find(row=>row.nativeId===event.agent_id);if(!start||event.parent_tool_use_id&&event.parent_tool_use_id!==start.toolUseId)throw Error('Concurrent stop has no matching start');const {slot,...record}=start;batch.once(batch.target(file,slot,'stop'),record);return;}
  const accepted=intent(config,file);
  if(event.parent_tool_use_id&&event.parent_tool_use_id!==accepted.parentToolUseId)throw Error('Claude child tool invocation changed');
  const member={...accepted,kind:'claude-subagent',nativeId:event.agent_id};
  if(event.hook_event_name==='SubagentStop'&&!same(child(config,file),member))throw Error('Claude stop has no matching native start');
  once(path.join(directory,event.hook_event_name==='SubagentStart'?'child-start.json':'child-stop.json'),member);
  // Ordinary exit success only. Native permission policy still applies, and
  // SubagentStop is an observation, not foreground completion.
}
function observed(file){const config=configuration(file);session(config,file);const value=child(config,file);return {nativeId:value.nativeId,parentSession:value.parentSession,parentToolUseId:value.parentToolUseId,actionId:value.action};}
function foregroundChild(file,event,slot){
  const config=configuration(file);session(config,file);let start,stop;
  if(slot){const batch=require('./cx-workflow-native-batch.cjs'),value=batch.starts(config,file).find(row=>row.name===slot.name);if(!value)throw Error('Concurrent start missing');const {slot:ignored,...record}=value;start={...record,parentToolUseId:record.toolUseId};stop={...common.record(batch.target(file,slot,'stop')),parentToolUseId:record.toolUseId};}else{start=child(config,file);stop=child(config,file,'child-stop.json');}
  if(!same(start,stop)||event?.type!=='user'||event.session_id!==config.coordinator||event.parent_tool_use_id!==null||event.tool_use_result?.agentId!==start.nativeId||event.tool_use_result.isAsync!==undefined&&event.tool_use_result.isAsync!==false||event.tool_use_result.status!==undefined&&event.tool_use_result.status!=='completed'||!Array.isArray(event.message?.content)||event.message.content.filter(block=>block.type==='tool_result'&&block.tool_use_id===start.parentToolUseId&&(block.is_error===undefined||block.is_error===false)).length!==1)throw Error('Claude foreground completion is unverified');
  return {start,config};
}
function foregroundProof(file,event,result,slot){
  const {start,config}=foregroundChild(file,event,slot);
  if(result?.type!=='result'||result.subtype!=='success'||result.is_error!==false||result.session_id!==config.coordinator)throw Error('Claude foreground completion is unverified');
  return {kind:'claude-foreground-agent',...(slot?{nativeId:start.nativeId,parentSession:config.coordinator,parentToolUseId:start.parentToolUseId,toolUseId:start.parentToolUseId,actionId:config.action}:observed(file)),generationDigest:start.generationDigest,argumentsDigest:start.argumentsDigest};
}
function audit(file,settings,listing,initialized){
  if(initialized?.claude_code_version!=='2.1.358'||initialized.hook_on_failure_supported!==true||!Array.isArray(listing?.hooks)||listing.hooks.length>256||!Array.isArray(listing.events)||listing.events.length>64||!listing.policy||['disabledByPolicy','managedOnly','pluginOnly','allDisabled'].some(key=>listing.policy[key]!==false))throw Error('Claude native hook policy is unavailable');
  const expected=hooks(file),effective=settings?.effective?.hooks;
  if(!effective||typeof effective!=='object'||Array.isArray(effective))throw Error('Claude effective hooks unavailable');
  for(const [event,groups]of Object.entries(expected)){
    const command=groups[0].hooks[0].command,own=listing.hooks.filter(row=>row.event===event&&row.source==='flagSettings'&&row.commandText===command);
    if(own.length!==1||own[0].type!=='command'||own[0].timeout!==TIMEOUT||(event==='PreToolUse'&&own[0].matcher!=='*'))throw Error('Claude native workflow hook identity unavailable');
    const declarations=(effective[event]||[]).flatMap(group=>(group.hooks||[]).filter(handler=>handler.command===command).map(handler=>({group,handler})));
    if(declarations.length!==1||!same(declarations[0].handler,groups[0].hooks[0])||(event==='PreToolUse'&&declarations[0].group.matcher!=='*'))throw Error('Claude native guard failure policy unverified');
    if(event==='PreToolUse')for(const row of listing.hooks)if(row!==own[0]&&row.event===event&&native.matches(row.matcher,'Agent'))throw Error('Another matching Claude hook can rewrite Agent arguments');
  }
}
function customAgents(file){
  const config=configuration(file),state=common.record(path.join(config.workflowDirectory,'state.json'));
  const locations=new Set([path.join(process.env.CLAUDE_CONFIG_DIR||path.join(process.env.HOME||'','.claude'),'agents')]);
  for(let root of [config.worktree,state.brief.repository])if(typeof root==='string')for(;;){locations.add(path.join(root,'.claude','agents'));const parent=path.dirname(root);if(root===parent)break;root=parent;if(locations.size>256)throw Error('Claude agent lookup bound exceeded');}
  for(const directory of locations)if(fs.existsSync(directory)){const handle=fs.opendirSync(directory);try{if(handle.readSync())throw Error('Custom Claude agent definitions require explicit native provenance support');}finally{handle.closeSync();}}
}
// One native CLI owns both the read-only metadata requests and eventual prompt.
// The caller retains process-group ownership/limits and supplies the only pipe.
function protocol({file,input,onEvent=()=>{}}){
  let stream,fail,initialized,buffer='',closed=false,admitted=false,requests=0,audits=0;
  const pending=new Map();
  function send(value){if(closed)throw Error('Claude protocol is closed');stream.write(JSON.stringify(value)+'\n');}
  function request(subtype){
    if(++requests>40)throw Error('Claude metadata request bound exceeded');const request_id=randomUUID();
    return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{pending.delete(request_id);reject(Error('Claude metadata request timed out'));},2000);pending.set(request_id,{resolve,reject,timer});send({type:'control_request',request_id,request:{subtype}});});
  }
  async function inspect(){const settings=await request('get_settings'),listing=await request('get_hooks_listing');audit(file,settings,listing,initialized);}
  function failed(error){if(!closed)fail(error);}
  return {
    start(stdin,reject){stream=stdin;fail=reject;(async()=>{customAgents(file);initialized=await request('initialize');await inspect();admitted=true;send({type:'user',session_id:configuration(file).coordinator,parent_tool_use_id:null,message:{role:'user',content:input}});})().catch(failed);},
    feed(chunk){buffer+=chunk;if(Buffer.byteLength(buffer)>EVENT_LIMIT)throw Error('Claude native event exceeds bound');while(buffer.includes('\n')){const i=buffer.indexOf('\n'),line=buffer.slice(0,i);buffer=buffer.slice(i+1);if(!line)continue;const event=JSON.parse(line);
      if(event.type==='control_response'){
        const response=event.response,item=pending.get(response?.request_id);if(!item)throw Error('Unexpected Claude metadata response');pending.delete(response.request_id);clearTimeout(item.timer);if(response.subtype!=='success')item.reject(Error('Claude native metadata request failed'));else item.resolve(response.response);continue;
      }
      if(event.type==='control_request')throw Error('Unsupported Claude permission/control host request');
      if(!admitted&&['user','assistant','result'].includes(event.type))throw Error('Claude conversation output preceded authorized prompt admission');
      if(event.type==='assistant'&&event.parent_tool_use_id==null)for(const block of event.message?.content||[])if(block.type==='tool_use'&&block.name==='Agent'){
        const config=configuration(file);
        if(event.session_id!==config.coordinator)throw Error('Claude audit session changed');
        if(id(block.id)&&(native.digest(block.input)===config.argumentsDigest||config.batch?.slots.some(slot=>native.digest(block.input)===slot.argumentsDigest))){
          if(++audits>16)throw Error('Claude native audit bound exceeded');
          (async()=>{await inspect();once(auditFile(file,block.id),{...identity(config),parentToolUseId:block.id,compositionVerified:true});})().catch(failed);
        }
      }
      onEvent(event);
      if(event.type==='result'){closed=true;stream.end();}
    }},
    close(){closed=true;for(const item of pending.values()){clearTimeout(item.timer);item.reject(Error('Claude native action ended'));}pending.clear();}
  };
}
function completion(state){
  const info=state.active?.nativeSpawn;if(info?.phase!=='implement')return null;
  const directory=path.join(path.resolve(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows'),state.id,'native-'+state.active.id);
  if(info.file!==path.join(directory,'config.json'))throw Error('Claude recovery path changed');
  if(!fs.existsSync(path.join(directory,'spawn-intent.json')))return null;
  const config=configuration(info.file);authority(config,state,true);const accepted=intent(config,info.file);
  if(!fs.existsSync(path.join(directory,'completion.json')))throw Error('Claude child outcome unresolved; consumed spawn cannot be replayed or automatically resumed');
  const value=common.record(path.join(directory,'completion.json')),start=child(config,info.file),stop=child(config,info.file,'child-stop.json');session(config,info.file);
  const proof={kind:'claude-foreground-agent',...observed(info.file),generationDigest:start.generationDigest,argumentsDigest:start.argumentsDigest};
  if(!same(start,stop)||value.schema!==1||value.workflow!==state.id||value.action!==state.active.id||value.revision!==state.revision||value.coordinator!==state.coordinator||value.child!==start.nativeId||value.child!==info.child||value.toolUseId!==accepted.parentToolUseId||!info.childCompleted||!info.parentCompleted||!same(value.proof,proof)||!same(info.completionProof,proof)||typeof value.report!=='string'||value.report.length>8000)throw Error('Claude completion requires reconciliation');
  return value;
}
// Same bounded input and denial record as the Codex guard.
function hook(file){return native.hook(file,consume);}
module.exports={argumentsFor,hooks,consume,observed,foregroundChild,foregroundProof,audit,protocol,completion};
if(require.main===module){const [mode,file,...extra]=process.argv.slice(2);if(mode!=='hook'||!path.isAbsolute(file||'')||extra.length){process.stderr.write(native.DENIED+'\n');process.exitCode=2;}else hook(file).catch(()=>{process.stderr.write(native.DENIED+'\n');process.exitCode=2;});}
