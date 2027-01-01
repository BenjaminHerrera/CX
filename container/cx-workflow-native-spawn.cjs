// Native dispatch guard. An accepted call consumes a durable intent before creation.
// Same-UID native application code remains trusted; this is not a shell sandbox.
const fs=require('node:fs'),path=require('node:path');
const {createHash}=require('node:crypto');
const {spawnSync}=require('node:child_process');
const common=require('./cx-workflow-parent.cjs');
const UUID=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i;
const TOOL='collaborationspawn_agent',DENIED='CX_NATIVE_DISPATCH_DENIED';
// Codex 0.180.0 declares spawn_agent.message `encrypted: true`. With the OpenAI
// provider the Responses server may return that argument as opaque ciphertext
// that only the server decrypts; the hook and the child then hold the same
// ciphertext and the plaintext never exists client-side. Observed live shape:
// a Fernet token. Nothing else about the call is opaque.
const CIPHERTEXT=/^gAAAAA[A-Za-z0-9_-]{64,}={0,2}$/,CIPHERTEXT_LIMIT=4*Math.ceil((65536+256)/3);
const denial=(check,message)=>Object.assign(Error(message),{check});
function canonical(value){if(Array.isArray(value))return '['+value.map(canonical).join(',')+']';if(value&&typeof value==='object')return '{'+Object.keys(value).sort().map(key=>JSON.stringify(key)+':'+canonical(value[key])).join(',')+'}';return JSON.stringify(value);}
const digest=value=>createHash('sha256').update(canonical(value)).digest('hex');
function enabled(brief){return brief.workers?.dispatch==='native';}
function validate(brief){if(brief.workers===undefined)return;if(!brief.workers||Array.isArray(brief.workers)||!['dispatch,hookAuthorization','dispatch,hookAuthorization,maxConcurrent'].includes(Object.keys(brief.workers).sort().join(','))||brief.workers.dispatch!=='native'||brief.workers.hookAuthorization!=='authorize'||!['codex','claude'].includes(brief.platform)||brief.workers.maxConcurrent!==undefined&&![1,2].includes(brief.workers.maxConcurrent))throw Error('Native worker preview requires workers {dispatch:"native",hookAuthorization:"authorize",maxConcurrent?:1|2}');}
// The authorized arguments with the message slot blanked. An encrypted call
// must match it exactly, so only the message may differ from the plaintext.
function envelope(args){return digest({...args,message:null});}
// 'plaintext': exactly the authorized arguments. 'encrypted' (Codex only): the
// authorized task_name and fork_turns, no other key, and an opaque ciphertext
// message. Anything else is refused.
function inputForm(input,{argumentsDigest,envelopeDigest}){
  if(digest(input)===argumentsDigest)return 'plaintext';
  if(!envelopeDigest||!input||typeof input!=='object'||Array.isArray(input)||Object.keys(input).sort().join(',')!=='fork_turns,message,task_name'||typeof input.message!=='string'||input.message.length>CIPHERTEXT_LIMIT||!CIPHERTEXT.test(input.message))return null;
  return digest({...input,message:null})===envelopeDigest?'encrypted':null;
}
function delivered(input,form){const text=typeof input.message==='string'?input.message:typeof input.prompt==='string'?input.prompt:canonical(input);return {messageForm:form,messageDigest:digest(text),messageBytes:Buffer.byteLength(text)};}
function argumentsFor(message,action,worker){if(typeof message!=='string'||Buffer.byteLength(message)>65536||action!==undefined&&!UUID.test(action)||worker!==undefined&&!/^[A-Za-z0-9_-]{1,32}$/.test(worker))throw Error('Focused native handoff exceeds bound or action is invalid');return {task_name:action?'cx_'+action.replaceAll('-','').slice(0,20)+(worker?'_'+worker:''):'cx_implementer',message,fork_turns:'none'};}
function isSpawn(name){return typeof name==='string'&&(/spawn_agent/i.test(name)||['Agent','Task'].includes(name));}
function matches(pattern,name=TOOL){if(pattern==null||pattern===''||pattern==='*')return true;if(typeof pattern!=='string'||pattern.length>256)throw Error('Unsupported native hook matcher');if(/^[A-Za-z0-9_|]+$/.test(pattern))return pattern.split('|').includes(name);if(/^\^?[A-Za-z0-9_]+\$?$/.test(pattern))return new RegExp(pattern).test(name);throw Error('Ambiguous native spawn hook matcher; explicit composition required');}
function declaration(command){return [{matcher:'*',hooks:[{type:'command',command,timeout:30,onFailure:'block'}]}];}  // Seconds. A busy computer needs more than usual.
function toml(value){if(Array.isArray(value))return '['+value.map(toml).join(',')+']';if(value&&typeof value==='object')return '{'+Object.entries(value).map(([key,v])=>JSON.stringify(key)+'='+toml(v)).join(',')+'}';return JSON.stringify(value);}
const quote=value=>"'"+value.replaceAll("'","'\\''")+"'";
function command(file){return [fs.realpathSync(process.execPath),fs.realpathSync(__filename),'hook',file].map(quote).join(' ');}
function flags(file,maxConcurrent=1){if(![1,2].includes(maxConcurrent))throw Error('Invalid native concurrency');return ['-c','features.multi_agent_v2=true','-c','agents.max_concurrent_threads_per_session='+maxConcurrent,'-c','agents.max_depth=1','-c','hooks.PreToolUse='+toml(declaration(command(file)))];}
function entries(response){if(!Array.isArray(response?.data)||response.data.length!==1||!Array.isArray(response.data[0].hooks)||response.data[0].hooks.length>256)throw Error('Unsupported native hook listing');return response.data[0].hooks;}
function select(rows,file){const own=rows.filter(row=>row.command===command(file)&&row.eventName==='preToolUse');if(own.length!==1)throw Error('Exactly one workflow native guard is required');const guard=own[0];if(guard.key!=='/<session-flags>/config.toml:pre_tool_use:0:0'||guard.matcher!=='*'||guard.enabled!==true||guard.handlerType!=='command'||!/^sha256:[a-f0-9]{64}$/.test(guard.currentHash||''))throw Error('Native workflow guard identity/configuration unavailable');for(const row of rows)if(row!==guard&&row.eventName==='preToolUse'&&row.enabled!==false&&matches(row.matcher))throw Error('Another matching native spawn hook can rewrite arguments; explicit composition required');return guard;}
async function codexFlags(file,{cwd,baseFlags=[],createClient,coordinator,maxConcurrent=1}={}){
  const {historyClient}=await import('./cx-codex-resume.mjs');createClient ||= historyClient;
  const config=[...baseFlags,...flags(file,maxConcurrent)];let client;
  // The previous turn only fences dispatch, so it must have ended, in whatever way. Codex calls it failed if the
  // provider had no capacity, for example. Completion still requires a
  // distinct completed parent turn and a completed child in verifyCompletion.
  const inspect=async extra=>{client=createClient({config:[...config,...extra]});try{await client.rpc('initialize',{clientInfo:{name:'cx-native-dispatch-preflight',version:'1'},capabilities:{experimentalApi:true}});client.notify('initialized');const effective=await client.rpc('config/read',{cwd,includeLayers:false}),states=effective?.config?.hooks?.state||{};if(typeof states!=='object'||Array.isArray(states))throw Error('Unsupported native hook trust state');if(effective?.config?.agents?.max_depth!==1||effective?.config?.agents?.max_concurrent_threads_per_session!==maxConcurrent)throw Error('Native worker/depth limits unverified');const guard=select(entries(await client.rpc('hooks/list',{cwds:[cwd]})),file),boundary=coordinator?(await client.rpc('thread/turns/list',{threadId:coordinator,limit:1,sortDirection:'desc',itemsView:'notLoaded'})).data?.[0]:null;if(coordinator&&(!UUID.test(boundary?.id||'')||!['completed','interrupted','failed'].includes(boundary.status)))throw Error('Native coordinator dispatch boundary unavailable');return {guard,states,boundary:boundary?.id||null,status:boundary?.status};}finally{await client.close();client=null;}};
  const before=await inspect([]);if(!['trusted','untrusted'].includes(before.guard.trustStatus))throw Error('Native guard activation is restricted by native policy');
  // Explicit brief authorization activates only this invocation's declaration. No config file write.
  // Native -c splits dotted paths, including dots inside quoted filenames. Supply
  // the complete trust map as one TOML value, preserving every unrelated entry.
  const states={...before.states,[before.guard.key]:{...before.states[before.guard.key],trusted_hash:before.guard.currentHash}},trusted=['-c','hooks.state='+toml(states)];
  const after=await inspect(trusted);if(after.guard.currentHash!==before.guard.currentHash||after.guard.trustStatus!=='trusted'||digest(after.states)!==digest(states)||after.boundary!==before.boundary||after.status!==before.status)throw Error('Native workflow guard activation unverified');return {flags:[...flags(file,maxConcurrent),...trusted],boundary:before.boundary};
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
  if(event.hook_event_name!=='PreToolUse')throw denial('event','Unexpected native hook event');
  if(typeof event.tool_name==='string'&&/(?:send_input|send_message|followup_task|interrupt_agent)/i.test(event.tool_name))throw denial('follow-up','Native child follow-up is outside the focused handoff');
  if(!isSpawn(event.tool_name))return null;
  const outside=check=>denial(check,'Native spawn is outside the accepted dispatch');
  if(config.phase!=='implement')throw outside('phase');
  if(event.tool_name!==TOOL)throw outside('tool');
  if(event.session_id!==config.coordinator||!UUID.test(config.coordinator||''))throw outside('session');
  if(event.agent_id||event.parent_tool_use_id)throw outside('nested');
  if(typeof event.tool_use_id!=='string'||!/^[A-Za-z0-9_-]{1,128}$/.test(event.tool_use_id))throw outside('tool-use-id');
  const form=inputForm(event.tool_input,config);if(!form)throw outside('arguments');
  if(state.id!==config.workflow||state.revision!==config.revision||state.coordinator!==config.coordinator||state.active?.id!==config.action||state.active?.phase!=='implement'||state.active.head!==config.head||state.worktree!==config.worktree||digest(state.identity)!==config.identityDigest||state.corrections!==config.corrections||digest(state.brief)!==config.briefDigest||!enabled(state.brief)||state.status!=='ready')throw denial('authority','Native dispatch authority changed');
  return {schema:1,workflow:config.workflow,action:config.action,revision:config.revision,coordinator:config.coordinator,head:config.head,toolUseId:event.tool_use_id,argumentsDigest:config.argumentsDigest,...delivered(event.tool_input,form),permissionMode:typeof event.permission_mode==='string'?event.permission_mode:null};
}
function consume(file,event,{verifyCaller=caller}={}){
  const config=record(file);if(config.schema!==1||!UUID.test(config.workflow||'')||!UUID.test(config.action||'')||path.dirname(file)!==path.join(config.workflowDirectory,'native-'+config.action))throw Error('Invalid native dispatch configuration');verifyCaller(config);
  if(config.batch)return require('./cx-workflow-native-batch.cjs').pretool(config,file,event);
  const state=record(path.join(config.workflowDirectory,'state.json')),intent=check(event,config,state);if(!intent)return;
  const head=spawnSync('git',['-C',state.worktree,'rev-parse','HEAD'],{encoding:'utf8',timeout:5000,maxBuffer:4096});if(head.status!==0||head.stdout.trim()!==config.head)throw denial('head','Native dispatch implementation head changed');
  if(fs.existsSync(path.join(config.workflowDirectory,'control.json'))||fs.existsSync(path.join(config.workflowDirectory,'host-restart.json')))throw denial('stopped','Native dispatch stopped');
  const lock=path.join(path.dirname(file),'spawn-intent.json');let fd;try{fd=fs.openSync(lock,'wx',0o600);}catch(error){if(error.code==='EEXIST')throw denial('consumed','Native dispatch intent was already consumed');throw error;}
  try{fs.writeSync(fd,JSON.stringify(intent)+'\n');fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
  const directory=fs.openSync(path.dirname(file),'r');try{fs.fsyncSync(directory);}finally{fs.closeSync(directory);}
  // No permission-allow JSON: the native CLI still applies its own policy.
}
async function input(){const chunks=[];let size=0;for await(const chunk of process.stdin){size+=chunk.length;if(size>262144)throw denial('input-bound','Native hook input exceeds bound');chunks.push(chunk);}try{return JSON.parse(Buffer.concat(chunks).toString('utf8'));}catch{throw denial('input-json','Native hook input is not JSON');}}
async function hook(file,run=consume){let event=null;try{event=await input();await run(file,event);}catch(error){recordDenial(file,event,error);throw error;}}
// Bounded, diagnostic-only denial record next to the dispatch configuration.
// It names the failing check and the tool, never tool input, prompts or paths.
// Only our own static guard messages are kept; anything else is 'internal'.
const DENIAL_FILE='hook-denied.json',DENIAL_LIMIT=8;
function denialReason(error){if(typeof error?.check==='string'&&/^[a-z-]{1,32}$/.test(error.check))return {check:error.check,reason:String(error.message).slice(0,160)};if(error?.constructor===Error&&!error.code&&/^[\x20-\x7e]{1,160}$/.test(String(error.message))&&!/[\/]|sk-|gh[pousr]_|bearer|token|key=/i.test(error.message))return {check:'guard',reason:error.message};return {check:'internal',reason:typeof error?.code==='string'&&/^[A-Z0-9_]{1,32}$/.test(error.code)?error.code:'Native guard error'};}
// A worker that wants to report its progress is refused as well, but that says nothing about the coordinator that waits for it.
function fromWorker(file,event){
  try{const {coordinator}=common.record(file);return UUID.test(event?.session_id||'')&&UUID.test(coordinator||'')&&event.session_id!==coordinator;}catch{return false;}
}
function recordDenial(file,event,error){
  try{
    const directory=path.dirname(file);if(!path.isAbsolute(file)||path.basename(file)!=='config.json'||!/^native-[a-f0-9-]{36}$/i.test(path.basename(directory)))return;
    const st=fs.lstatSync(directory);if(!st.isDirectory()||st.uid!==process.getuid())return;
    const target=path.join(directory,DENIAL_FILE);let previous={denials:[],count:0};try{const value=common.record(target);if(Array.isArray(value.denials)&&Number.isInteger(value.count))previous=value;}catch{}
    const clean=value=>typeof value==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(value)?value:null;
    const row={at:new Date().toISOString(),...denialReason(error),tool:clean(event?.tool_name),toolUseId:clean(event?.tool_use_id),agent:!!event?.agent_id||fromWorker(file,event)};
    // A worker can try to send any number of messages. That must not push out what the coordinator was refused.
    const rows=[...previous.denials,row],messages=rows.filter(old=>old.agent&&old.check==='follow-up').slice(0,-2);
    common.atomic(target,{schema:1,count:previous.count+1,denials:rows.filter(old=>!messages.includes(old)).slice(-DENIAL_LIMIT)});
  }catch{}
}
// Read by the runtime only after a failed native action; bounded and validated.
function denials(file){try{const value=common.record(path.join(path.dirname(file),DENIAL_FILE));if(value.schema!==1||!Number.isInteger(value.count)||!Array.isArray(value.denials))return null;const rows=value.denials.slice(-DENIAL_LIMIT).map(row=>({at:String(row.at).slice(0,32),check:/^[a-z-]{1,32}$/.test(row.check)?row.check:'internal',reason:String(row.reason||'').slice(0,160),tool:typeof row.tool==='string'?row.tool.slice(0,128):null,toolUseId:typeof row.toolUseId==='string'?row.toolUseId.slice(0,128):null,agent:row.agent===true}));return rows.length?{count:value.count,denials:rows}:null;}catch{return null;}}
function recordIntent(file){const config=record(file),value=record(path.join(path.dirname(file),'spawn-intent.json'));for(const key of ['workflow','action','revision','coordinator','head','argumentsDigest'])if(value[key]!==config[key])throw Error('Native spawn intent identity changed');if(!/^[A-Za-z0-9_-]{1,128}$/.test(value.toolUseId||''))throw Error('Native spawn tool identity unavailable');if(value.messageForm!==undefined&&(!['plaintext','encrypted'].includes(value.messageForm)||!/^[a-f0-9]{64}$/.test(value.messageDigest||'')||!Number.isInteger(value.messageBytes)))throw Error('Native spawn input record changed');return value;}
// Child observation only starts a grace period. Never return a completion proof here.
async function childFinished(file,options){try{await inspectTurns(file,options,true);}catch(error){if(!error.endedTurn)throw error;}}
async function verifyCompletion(file,options){return inspectTurns(file,options,false);}
// The provider has ended the only turn of the worker with an error. That proves that nothing more comes, and never a result.
// Not for `interrupted`: a history that is read from outside can say that of a turn that still runs.
function endedWorker(row){
  if(row?.status!=='failed'||!UUID.test(row.id||''))return null;
  const info=row.error?.codexErrorInfo,kind=typeof info==='string'?info:info&&typeof info==='object'?Object.keys(info)[0]:null,reason=String(row.error?.message||'').replace(/\s+/g,' ').trim().slice(0,300);
  return Object.assign(Error('The provider has ended the worker with an error'+(reason?': '+reason:'')),{endedTurn:{...(/^[A-Za-z]{1,60}$/.test(kind||'')&&{kind}),...(reason&&{reason})}});
}
async function inspectTurns(file,{cwd,baseFlags=[],dispatchText,workerText,child,createClient,slot}={},childOnly){
  const config=record(file),intent=slot?require('./cx-workflow-native-batch.cjs').intent(config,file,slot):recordIntent(file);if(!UUID.test(child||'')||child===config.coordinator||!UUID.test(config.boundary||'')||digest(argumentsFor(workerText,config.action,slot?.name))!==(slot?.argumentsDigest||config.argumentsDigest)||digest(dispatchText)!==config.dispatchDigest)throw Error('Native child identity or authorized input unavailable');
  const {historyClient}=await import('./cx-codex-resume.mjs');createClient ||= historyClient;const client=createClient({config:baseFlags});
  try{
    await client.rpc('initialize',{clientInfo:{name:'cx-native-dispatch-completion',version:'1'},capabilities:{experimentalApi:true}});client.notify('initialized');
    const parent=(await client.rpc('thread/read',{threadId:config.coordinator,includeTurns:false})).thread,worker=(await client.rpc('thread/read',{threadId:child,includeTurns:false})).thread;
    if(parent?.id!==config.coordinator||worker?.id!==child||worker.parentThreadId!==config.coordinator||worker.forkedFromId!==null||worker.cwd!==cwd||worker.cliVersion!=='0.180.0')throw Error('Native child lineage, freshness or worktree changed');
    async function turn(id,only=false){const page=await client.rpc('thread/turns/list',{threadId:id,limit:only?2:1,sortDirection:'desc',itemsView:'notLoaded'});const ended=only&&Array.isArray(page.data)&&page.data.length===1&&!page.nextCursor&&endedWorker(page.data[0]);if(ended)throw ended;if(!Array.isArray(page.data)||!page.data.length||page.data.length>(only?2:1)||only&&(page.data.length!==1||page.nextCursor)||typeof page.itemsRevision!=='string'||!page.itemsRevision||page.data[0].status!=='completed'||!UUID.test(page.data[0].id||''))throw Error('Native completed turn evidence unavailable');return page;}
    if(childOnly){await turn(child,true);return;}
    const childTurn=await turn(child,true),parentTurn=await turn(config.coordinator);  // The worker first: that it has ended says more than an uncertain coordinator.
    if(parentTurn.data[0].id===config.boundary)throw Error('Native dispatch did not complete a new coordinator turn');
    for(const [id,before,only]of [[config.coordinator,parentTurn,false],[child,childTurn,true]]){const after=await turn(id,only);if(after.itemsRevision!==before.itemsRevision||after.data[0].id!==before.data[0].id)throw Error('Native completion history changed during verification');}
    // The pre-tool intent owns the exact no-history arguments; native metadata
    // owns lineage and completion. No child transcript or reasoning is loaded.
    // Delivered input: 'plaintext' is the exact authorized prompt. 'encrypted' is
    // the exact ciphertext the guard admitted for this single-use call; the
    // client cannot decrypt it, so its plaintext fidelity is the coordinator's.
    return {coordinator:config.coordinator,child,parentTurn:parentTurn.data[0].id,childTurn:childTurn.data[0].id,boundary:config.boundary,toolUseId:intent.toolUseId,authorizedWorkerInputDigest:digest(workerText),deliveredInput:intent.messageForm==='encrypted'?{form:'encrypted',ciphertextDigest:intent.messageDigest,ciphertextBytes:intent.messageBytes}:{form:'plaintext'}};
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
module.exports={abandonable,validate,enabled,argumentsFor,envelope,inputForm,delivered,denial,hook,recordDenial,denials,DENIAL_FILE,isSpawn,matches,declaration,toml,flags,command,select,entries,codexFlags,digest,check,consume,recordIntent,childFinished,verifyCompletion,completion,caller,UUID,TOOL,DENIED};
if(require.main===module){const [mode,file,...extra]=process.argv.slice(2);if(mode!=='hook'||!path.isAbsolute(file||'')||extra.length){process.stderr.write(DENIED+'\n');process.exitCode=2;}else hook(file).catch(()=>{process.stderr.write(DENIED+'\n');process.exitCode=2;});}
