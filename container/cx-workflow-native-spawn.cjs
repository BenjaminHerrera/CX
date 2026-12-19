// Native dispatch guard. An accepted call consumes a durable intent before creation.
// Same-UID native application code remains trusted; this is not a shell sandbox.
const fs=require('node:fs'),path=require('node:path');
const {createHash}=require('node:crypto');
const {spawnSync}=require('node:child_process');
const common=require('./cx-workflow-parent.cjs');
const UUID=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
const TOOL='collaborationspawn_agent',DENIED='CX_NATIVE_DISPATCH_DENIED';
function canonical(value){if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(key=>JSON.stringify(key)+':'+canonical(value[key])).join(',')+'}';return JSON.stringify(value);}
const digest=value=>createHash('sha256').update(canonical(value)).digest('hex');
function enabled(brief){return brief.workers?.dispatch==='native';}
function validate(brief){if(brief.workers===undefined)return;if(!brief.workers||Array.isArray(brief.workers)||!['dispatch,hookAuthorization','dispatch,hookAuthorization,maxConcurrent'].includes(Object.keys(brief.workers).sort().join(','))||brief.workers.dispatch!=='native'||brief.workers.hookAuthorization!=='authorize'||!['codex','claude'].includes(brief.platform)||brief.workers.maxConcurrent!==undefined&&![1,2].includes(brief.workers.maxConcurrent))throw Error('Native worker preview requires workers {dispatch:"native",hookAuthorization:"authorize",maxConcurrent?:1|2}');}
function argumentsFor(message,action,worker){if(typeof message!=='string'||Buffer.byteLength(message)>65536||action!==undefined&&!UUID.test(action)||worker!==undefined&&!/^[A-Za-z0-9_-]{1,32}$/.test(worker))throw Error('Focused native handoff exceeds bound or action is invalid');return {task_name:action?'cx_'+action.replaceAll('-','').slice(0,20)+(worker?'_'+worker:''):'cx_implementer',message,fork_turns:'none'};}
function isSpawn(name){return typeof name==='string'&&(/spawn_agent/i.test(name)||['Agent','Task'].includes(name));}
function matches(pattern,name=TOOL){if(pattern==null||pattern===''||pattern==='*')return true;if(typeof pattern!=='string'||pattern.length>256)throw Error('Unsupported native hook matcher');if(/^[A-Za-z0-9_|]+$/.test(pattern))return pattern.split('|').includes(name);if(/^\^?[A-Za-z0-9_]+\$?$/.test(pattern))return new RegExp(pattern).test(name);throw Error('Ambiguous native spawn hook matcher; explicit composition required');}
function declaration(command){return [{matcher:'*',hooks:[{type:'command',command,timeout:5,onFailure:'block'}]}];}
function toml(value){if(Array.isArray(value))return '['+value.map(toml).join(',')+']';if(value&&typeof value==='object')return '{'+Object.entries(value).map(([key,v])=>JSON.stringify(key)+'='+toml(v)).join(',')+'}';return JSON.stringify(value);}
const quote=value=>"'"+value.replaceAll("'","'\\''")+"'";
function command(file){return [fs.realpathSync(process.execPath),fs.realpathSync(__filename),'hook',file].map(quote).join(' ');}
function flags(file,maxConcurrent=1){if(![1,2].includes(maxConcurrent))throw Error('Invalid native concurrency');return ['-c','features.multi_agent_v2=true','-c','agents.max_concurrent_threads_per_session='+maxConcurrent,'-c','agents.max_depth=1','-c','hooks.PreToolUse='+toml(declaration(command(file)))];}
function entries(response){if(!Array.isArray(response?.data)||response.data.length!==1||!Array.isArray(response.data[0].hooks)||response.data[0].hooks.length>256)throw Error('Unsupported native hook listing');return response.data[0].hooks;}
function select(rows,file){const own=rows.filter(row=>row.command===command(file)&&row.eventName==='preToolUse');if(own.length!==1)throw Error('Exactly one workflow native guard is required');const guard=own[0];if(guard.key!=='/<session-flags>/config.toml:pre_tool_use:0:0'||guard.matcher!=='*'||guard.enabled!==true||guard.handlerType!=='command'||!/^sha256:[a-f0-9]{64}$/.test(guard.currentHash||''))throw Error('Native workflow guard identity/configuration unavailable');for(const row of rows)if(row!==guard&&row.eventName==='preToolUse'&&row.enabled!==false&&matches(row.matcher))throw Error('Another matching native spawn hook can rewrite arguments; explicit composition required');return guard;}
async function codexFlags(file,{cwd,baseFlags=[],createClient,coordinator,maxConcurrent=1}={}){
  const {historyClient}=await import('./cx-codex-resume.mjs');createClient ||= historyClient;
  const config=[...baseFlags,...flags(file,maxConcurrent)];let client;
  const inspect=async extra=>{client=createClient({config:[...config,...extra]});try{await client.rpc('initialize',{clientInfo:{name:'cx-native-dispatch-preflight',version:'1'},capabilities:{experimentalApi:true}});client.notify('initialized');const effective=await client.rpc('config/read',{cwd,includeLayers:false}),states=effective?.config?.hooks?.state||{};if(typeof states!=='object'||Array.isArray(states))throw Error('Unsupported native hook trust state');if(effective?.config?.agents?.max_depth!==1||effective?.config?.agents?.max_concurrent_threads_per_session!==maxConcurrent)throw Error('Native worker/depth limits unverified');const guard=select(entries(await client.rpc('hooks/list',{cwds:[cwd]})),file),boundary=coordinator?(await client.rpc('thread/turns/list',{threadId:coordinator,limit:1,sortDirection:'desc',itemsView:'notLoaded'})).data?.[0]:null;if(coordinator&&(!UUID.test(boundary?.id||'')||boundary.status!=='completed'))throw Error('Native coordinator dispatch boundary unavailable');return {guard,states,boundary:boundary?.id||null};}finally{await client.close();client=null;}};
  const before=await inspect([]);if(!['trusted','untrusted'].includes(before.guard.trustStatus))throw Error('Native guard activation is restricted by native policy');
  // Explicit brief authorization activates only this invocation's declaration. No config file write.
  // Native -c splits dotted paths, including dots inside quoted filenames. Supply
  // the complete trust map as one TOML value, preserving every unrelated entry.
  const states={...before.states,[before.guard.key]:{...before.states[before.guard.key],trusted_hash:before.guard.currentHash}},trusted=['-c','hooks.state='+toml(states)];
  const after=await inspect(trusted);if(after.guard.currentHash!==before.guard.currentHash||after.guard.trustStatus!=='trusted'||digest(after.states)!==digest(states)||after.boundary!==before.boundary)throw Error('Native workflow guard activation unverified');return {flags:[...flags(file,maxConcurrent),...trusted],boundary:before.boundary};
}
function record(file){return common.record(file);}
function same(left,right){return left&&right&&['pid','start','boot','namespace'].every(k=>left[k]===right[k]);}
function caller(config){
  if(!config.launcher||!common.live(config.launcher)||process.env.CX_WORKFLOW_ID!==config.workflow)throw Error('Native action generation unavailable');
  for(let pid=process.ppid,n=0;pid>1&&n<64;n++){
    const current=common.processIdentity(pid);if(!current)throw Error('Native caller identity unavailable');
    if(fs.statSync('/proc/'+pid).uid!==process.getuid())throw Error('Native caller UID changed');
    if(same(current,config.launcher))return;
    const raw=fs.readFileSync('/proc/'+pid+'/stat','utf8');pid=Number(raw.slice(raw.lastIndexOf(')')+2).split(' ')[1]);
  }
  throw Error('Native hook is outside the recorded action process');
}
function check(event,config,state){
  if(event.hook_event_name!=='PreToolUse')throw Error('Unexpected native hook event');
  if(typeof event.tool_name==='string'&&/(?:send_input|send_message|followup_task|interrupt_agent)/i.test(event.tool_name))throw Error('Native child follow-up is outside the focused handoff');
  if(!isSpawn(event.tool_name))return null;
  if(config.phase!=='implement'||event.tool_name!==TOOL||event.session_id!==config.coordinator||event.agent_id||event.parent_tool_use_id||!UUID.test(config.coordinator||'')||typeof event.tool_use_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(event.tool_use_id)||digest(event.tool_input)!==config.argumentsDigest)throw Error('Native spawn is outside the accepted dispatch');
  if(state.id!==config.workflow||state.revision!==config.revision||state.coordinator!==config.coordinator||state.active?.id!==config.action||state.active?.phase!=='implement'||state.active.head!==config.head||state.worktree!==config.worktree||digest(state.identity)!==config.identityDigest||state.corrections!==config.corrections||digest(state.brief)!==config.briefDigest||!enabled(state.brief)||state.status!=='ready')throw Error('Native dispatch authority changed');
  return {schema:1,workflow:config.workflow,action:config.action,revision:config.revision,coordinator:config.coordinator,head:config.head,toolUseId:event.tool_use_id,argumentsDigest:config.argumentsDigest,permissionMode:typeof event.permission_mode==='string'?event.permission_mode:null};
}
function consume(file,event,{verifyCaller=caller}={}){
  const config=record(file);if(config.schema!==1||!UUID.test(config.workflow||'')||!UUID.test(config.action||'')||path.dirname(file)!==path.join(config.workflowDirectory,'native-'+config.action))throw Error('Invalid native dispatch configuration');verifyCaller(config);
  if(config.batch)return require('./cx-workflow-native-batch.cjs').pretool(config,file,event);
  const state=record(path.join(config.workflowDirectory,'state.json')),intent=check(event,config,state);if(!intent)return;
  const head=spawnSync('git',['-C',state.worktree,'rev-parse','HEAD'],{encoding:'utf8',timeout:5000,maxBuffer:4096});if(head.status!==0||head.stdout.trim()!==config.head)throw Error('Native dispatch implementation head changed');
  if(fs.existsSync(path.join(config.workflowDirectory,'control.json'))||fs.existsSync(path.join(config.workflowDirectory,'host-restart.json')))throw Error('Native dispatch stopped');
  const lock=path.join(path.dirname(file),'spawn-intent.json'),fd=fs.openSync(lock,'wx',0o600);
  try{fs.writeSync(fd,JSON.stringify(intent)+'\n');fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  const directory=fs.openSync(path.dirname(file),'r');try{fs.fsyncSync(directory);}finally{fs.closeSync(directory);}
  // No permission-allow JSON: the native CLI still applies its own policy.
}
async function hook(file){const chunks=[];let size=0;for await(const chunk of process.stdin){size+=chunk.length;if(size>131072)throw Error('Native hook input exceeds bound');chunks.push(chunk);}await consume(file,JSON.parse(Buffer.concat(chunks).toString('utf8')));}
function recordIntent(file){const config=record(file),value=record(path.join(path.dirname(file),'spawn-intent.json'));for(const key of ['workflow','action','revision','coordinator','head','argumentsDigest'])if(value[key]!==config[key])throw Error('Native spawn intent identity changed');if(!/^[A-Za-z0-9_-]{1,128}$/.test(value.toolUseId||''))throw Error('Native spawn tool identity unavailable');return value;}
async function verifyCompletion(file,{cwd,baseFlags=[],dispatchText,workerText,child,createClient,slot}={}){
  const config=record(file),intent=slot?require('./cx-workflow-native-batch.cjs').intent(config,file,slot):recordIntent(file);if(!UUID.test(child||'')||child===config.coordinator||!UUID.test(config.boundary||'')||digest(argumentsFor(workerText,config.action,slot?.name))!==(slot?.argumentsDigest||config.argumentsDigest)||digest(dispatchText)!==config.dispatchDigest)throw Error('Native child identity or authorized input unavailable');
  const {historyClient}=await import('./cx-codex-resume.mjs');createClient ||= historyClient;const client=createClient({config:baseFlags});
  try{
    await client.rpc('initialize',{clientInfo:{name:'cx-native-dispatch-completion',version:'1'},capabilities:{experimentalApi:true}});client.notify('initialized');
    const parent=(await client.rpc('thread/read',{threadId:config.coordinator,includeTurns:false})).thread,worker=(await client.rpc('thread/read',{threadId:child,includeTurns:false})).thread;
    if(parent?.id!==config.coordinator||worker?.id!==child||worker.parentThreadId!==config.coordinator||worker.forkedFromId!==null||worker.cwd!==cwd||worker.cliVersion!=='0.178.0')throw Error('Native child lineage, freshness or worktree changed');
    async function turn(id,only=false){const page=await client.rpc('thread/turns/list',{threadId:id,limit:only?2:1,sortDirection:'desc',itemsView:'notLoaded'});if(!Array.isArray(page.data)||!page.data.length||page.data.length>(only?2:1)||only&&(page.data.length!==1||page.nextCursor)||typeof page.itemsRevision!=='string'||!page.itemsRevision||page.data[0].status!=='completed'||!UUID.test(page.data[0].id||''))throw Error('Native completed turn evidence unavailable');return page;}
    const parentTurn=await turn(config.coordinator),childTurn=await turn(child,true);
    if(parentTurn.data[0].id===config.boundary)throw Error('Native dispatch did not complete a new coordinator turn');
    for(const [id,before,only]of [[config.coordinator,parentTurn,false],[child,childTurn,true]]){const after=await turn(id,only);if(after.itemsRevision!==before.itemsRevision||after.data[0].id!==before.data[0].id)throw Error('Native completion history changed during verification');}
    // The pre-tool intent owns the exact no-history arguments; native metadata
    // owns lineage and completion. No child transcript or reasoning is loaded.
    return {coordinator:config.coordinator,child,parentTurn:parentTurn.data[0].id,childTurn:childTurn.data[0].id,boundary:config.boundary,toolUseId:intent.toolUseId,authorizedWorkerInputDigest:digest(workerText)};
  }finally{await client.close();}
}
function completion(state){if(state.active?.nativeSpawn?.batch)return require('./cx-workflow-native-batch.cjs').completion(state);if(state.brief?.platform==='claude')return require('./cx-workflow-native-claude.cjs').completion(state);const active=state.active,info=active?.nativeSpawn;if(!info||info.phase!=='implement')return null;const directory=path.join(path.resolve(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows'),state.id,'native-'+active.id);if(info.file!==path.join(directory,'config.json'))throw Error('Native dispatch recovery path changed');if(!fs.existsSync(path.join(directory,'spawn-intent.json')))return null;const intent=recordIntent(info.file);if(!fs.existsSync(path.join(directory,'completion.json')))throw Error('Native child outcome unresolved; retained intent cannot be replayed or automatically resumed');const value=record(path.join(directory,'completion.json'));if(value.schema!==1||value.workflow!==state.id||value.action!==active.id||value.revision!==state.revision||value.coordinator!==state.coordinator||value.toolUseId!==intent.toolUseId||value.child!==info.child||!info.childCompleted||!info.parentCompleted||!value.proof||value.proof.child!==value.child||value.proof.coordinator!==state.coordinator||value.proof.toolUseId!==intent.toolUseId||!UUID.test(value.proof.parentTurn||'')||!UUID.test(value.proof.childTurn||'')||digest(value.proof)!==digest(info.completionProof)||typeof value.report!=='string'||value.report.length>8000)throw Error('Native dispatch completion requires reconciliation');return value;}
// Owner abandonment evidence. Inspect consumed intents and native start/stop
// records without treating them as completion. A valid completion, or no
// consumed intent, refuses: ordinary recovery handles both without abandonment.
function abandonable(state){
  const active=state.active,info=active?.nativeSpawn;
  if(!info||info.phase!=='implement')throw Error('No native worker action to abandon');
  const directory=path.join(path.resolve(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows'),state.id,'native-'+active.id),file=path.join(directory,'config.json');
  if(info.file!==file)throw Error('Native abandonment path changed');
  const config=record(file),platform=state.brief.platform,batch=!!info.batch,tool=value=>typeof value==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(value)?value:null,exists=name=>fs.existsSync(path.join(directory,name));
  let slots;
  if(batch){const group=require('./cx-workflow-native-batch.cjs');slots=(config.batch?.slots||[]).map(slot=>{const intent=group.target(file,slot,'intent');let toolUseId=null;try{toolUseId=tool(group.intent(config,file,slot).toolUseId);}catch{}return {name:slot.name,consumed:fs.existsSync(intent)||fs.existsSync(intent+'.lock'),toolUseId,started:fs.existsSync(group.target(file,slot,'start')),stopped:platform==='claude'?fs.existsSync(group.target(file,slot,'stop')):null};});}
  else{let toolUseId=null;try{const intent=record(path.join(directory,'spawn-intent.json'));toolUseId=tool(platform==='claude'?intent.parentToolUseId:intent.toolUseId);}catch{}
    slots=[{name:'implementer',consumed:exists('spawn-intent.json'),toolUseId,started:platform==='claude'?exists('child-start.json'):!!info.child,stopped:platform==='claude'?exists('child-stop.json'):null}];}
  if(!slots.length||!slots.some(slot=>slot.consumed))throw Error('No consumed native worker intent; recover without --abandon-native');
  let resolved=null,reason=null;try{resolved=completion(state);}catch(error){reason=String(error.message).slice(0,240);}
  if(resolved)throw Error('Native worker outcome is resolved; recover without --abandon-native');
  const started=slots.filter(slot=>slot.consumed).every(slot=>slot.started)&&slots.every(slot=>slot.consumed);
  const window=!started?'before-native-start':slots.every(slot=>slot.stopped===true)?'child-stopped':info.parentCompleted?'parent-completed':'child-started';
  return {directory,config,platform,batch,window,slots,completionRecord:exists('completion.json')?'unverified':'absent',reason,flags:{waitObserved:!!info.waitObserved,parentCompleted:!!info.parentCompleted,childCompleted:!!info.childCompleted}};
}
module.exports={abandonable,validate,enabled,argumentsFor,isSpawn,matches,declaration,toml,flags,command,select,entries,codexFlags,digest,check,consume,recordIntent,verifyCompletion,completion,caller,UUID,TOOL,DENIED};
if(require.main===module){const [mode,file,...extra]=process.argv.slice(2);if(mode!=='hook'||!path.isAbsolute(file||'')||extra.length){process.stderr.write(DENIED+'\n');process.exitCode=2;}else hook(file).catch(()=>{process.stderr.write(DENIED+'\n');process.exitCode=2;});}
