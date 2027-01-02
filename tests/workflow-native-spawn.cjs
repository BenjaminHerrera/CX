// Fixtures must never appear in the Sessions list of the CX session running this suite.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT;
// Offline native dispatch authority/consumption checks. No native CLI or model calls.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawnSync,spawn}=require('node:child_process'),{randomUUID,randomBytes}=require('node:crypto');
// Live Codex 0.180.0 shape: the OpenAI server returns spawn_agent.message as a Fernet token.
const ciphertext=(bytes=1500)=>'gAAAAAB'+randomBytes(bytes).toString('base64url');
const native=require('../container/cx-workflow-native-spawn.cjs'),common=require('../container/cx-workflow-parent.cjs');
const root=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-spawn-'));fs.chmodSync(root,0o700);
let checks=0;const check=async(name,fn)=>{await fn();checks++;console.log('PASS '+name);};
const git=args=>{const result=spawnSync('git',['-C',root,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};
const message='Focused accepted task; no unrelated history.',workflow=randomUUID(),coordinator=randomUUID();let args=native.argumentsFor(message),config,state,file;
function fixture(){const action=randomUUID();args=native.argumentsFor(message,action);const directory=path.join(root,workflow),dir=path.join(directory,'native-'+action);fs.mkdirSync(dir,{recursive:true,mode:0o700});state={id:workflow,revision:1,coordinator,corrections:2,worktree:root,identity:{fixture:'selected'},brief:{platform:'codex',workers:{dispatch:'native',hookAuthorization:'authorize'}},status:'ready',active:{id:action,phase:'implement',head:git(['rev-parse','HEAD'])}};config={schema:1,boundary:randomUUID(),workflow,workflowDirectory:directory,action,phase:'implement',coordinator,revision:1,head:state.active.head,worktree:root,corrections:2,identityDigest:native.digest(state.identity),dispatchDigest:native.digest('dispatch'),briefDigest:native.digest(state.brief),argumentsDigest:native.digest(args),envelopeDigest:native.envelope(args),launcher:common.processIdentity()};file=path.join(dir,'config.json');save();return {event:{hook_event_name:'PreToolUse',session_id:coordinator,tool_name:native.TOOL,tool_use_id:'call_native_fixture',tool_input:args,permission_mode:'default'},intent:path.join(dir,'spawn-intent.json')};}
function save(){common.atomic(file,config);common.atomic(path.join(config.workflowDirectory,'state.json'),state);}
function call(event,env={}){return spawnSync(process.execPath,[path.resolve(__dirname,'../container/cx-workflow-native-spawn.cjs'),'hook',file],{env:{...process.env,CX_WORKFLOW_ID:workflow,...env},input:typeof event==='string'?event:JSON.stringify(event),encoding:'utf8',timeout:10000,maxBuffer:8192});}
function listed(){return {key:'/<session-flags>/config.toml:pre_tool_use:0:0',command:native.command(file),eventName:'preToolUse',matcher:'*',enabled:true,handlerType:'command',currentHash:'sha256:'+'a'.repeat(64),trustStatus:'untrusted'};}
// Owner abandonment through the real recover CLI. The live test process is the
// launcher while the hook consumes; a reaped process replaces it afterwards.
async function reaped(){const child=spawn('sleep',['30'],{detached:true,stdio:'ignore'});await new Promise(r=>child.once('spawn',r));const identity=common.processIdentity(child.pid),exited=new Promise(r=>child.once('exit',r));process.kill(-child.pid,'SIGKILL');await exited;return identity;}
function recoverable(){const runtime=require('../container/cx-workflow');process.env.CX_AGENT='codex';process.env.CX_WORKFLOW_HOME=root;state.identity=runtime.captureIdentity('codex',null);config.identityDigest=native.digest(state.identity);Object.assign(state,{next:'review',pending:[],seen:[],sessions:[],decisions:''});save();
  const dir=config.workflowDirectory,action=config.action;return {recover:(...flags)=>runtime.main(['recover',workflow,'--reconciled',...flags]),saved:()=>common.record(path.join(dir,'state.json')),events:()=>{try{return fs.readFileSync(path.join(dir,'events.jsonl'),'utf8').split('\n').filter(Boolean).map(JSON.parse).filter(row=>row.kind==='native-abandoned'&&row.action===action);}catch(error){if(error.code==='ENOENT')return [];throw error;}},interrupt(extra={}){state.status='needs-recovery';state.active.nativeSpawn={file,phase:'implement',...extra};save();}};}
(async()=>{try{
  // The worktree is this suite's root; keep its own state directories out of Git status.
  git(['init','-q']);fs.appendFileSync(path.join(root,'.git/info/exclude'),'/'+workflow+'/\n/fake-app-server/\n');git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initialize','--allow-empty']);
  await check('explicit native hook authorization is required for either platform',()=>{native.validate({platform:'codex'});native.validate({platform:'codex',workers:{dispatch:'native',hookAuthorization:'authorize'}});for(const workers of [null,[],{}, {dispatch:'native'},{dispatch:'native',hookAuthorization:'authorize',concurrency:2}])assert.throws(()=>native.validate({platform:'codex',workers}));native.validate({platform:'claude',workers:{dispatch:'native',hookAuthorization:'authorize'}});assert.throws(()=>native.validate({platform:'unknown',workers:{dispatch:'native',hookAuthorization:'authorize'}}));});
  await check('fresh arguments explicitly omit history and all model/policy overrides',()=>{assert.deepEqual(native.argumentsFor(message),{task_name:'cx_implementer',message,fork_turns:'none'});assert.notEqual(native.argumentsFor(message,randomUUID()).task_name,native.argumentsFor(message,randomUUID()).task_name);assert.throws(()=>native.argumentsFor('x'.repeat(65537)));});
  await check('native pre-tool guard consumes a durable exact intent without permission allow',()=>{const f=fixture(),result=call(f.event);assert.equal(result.status,0,result.stderr);assert.equal(result.stdout,'');const intent=native.recordIntent(file);assert.equal(intent.action,config.action);assert.equal(intent.toolUseId,f.event.tool_use_id);assert.equal(intent.argumentsDigest,native.digest(args));assert.equal(intent.permissionMode,'default');assert.equal(fs.statSync(f.intent).mode&0o777,0o600);});
  await check('duplicate native call refuses and preserves the first intent bytes',()=>{const f=fixture();assert.equal(call(f.event).status,0);const before=fs.readFileSync(f.intent);assert.equal(call(f.event).status,2);assert.deepEqual(fs.readFileSync(f.intent),before);});
  await check('forked, changed, recursive, foreign and unapproved tool arguments never reserve',()=>{for(const change of [{tool_input:{...args,fork_turns:'all'}},{tool_input:{...args,model:'override'}},{tool_input:{...args,message:message+' unrelated history'}},{session_id:randomUUID()},{agent_id:'child'},{parent_tool_use_id:'parent'},{tool_use_id:''},{tool_name:'spawn_agent'},{tool_name:'Agent'}]){const f=fixture();assert.equal(call({...f.event,...change}).status,2);assert(!fs.existsSync(f.intent));}});
  await check('review and changed action/brief/revision/head/counters/identity refuse',()=>{for(const mutate of [()=>config.phase='review',()=>state.active.id=randomUUID(),()=>state.brief.decisions=['new'],()=>state.revision++,()=>state.active.head='f'.repeat(40),()=>state.corrections++,()=>state.identity.fixture='different',()=>state.worktree=root+'/other',()=>state.status='paused']){const f=fixture();mutate();save();assert.equal(call(f.event).status,2);assert(!fs.existsSync(f.intent));}});
  await check('actual repository head changes refuse before consuming the intent',()=>{const f=fixture();git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Change','--allow-empty']);assert.equal(call(f.event).status,2);assert(!fs.existsSync(f.intent));});
  await check('stop and restarted service markers refuse without consuming',()=>{for(const name of ['control.json','host-restart.json']){const f=fixture(),marker=path.join(config.workflowDirectory,name);common.atomic(marker,{});assert.equal(call(f.event).status,2);assert(!fs.existsSync(f.intent));fs.unlinkSync(marker);}});
  await check('unbound and stale action processes cannot authenticate the guard',()=>{const f=fixture();assert.equal(call(f.event,{CX_WORKFLOW_ID:'other'}).status,2);config.launcher.start='0';save();assert.equal(call(f.event).status,2);assert(!fs.existsSync(f.intent));});
  await check('a Codex encrypted spawn message is admitted only inside the exact authorized envelope, single use',()=>{
    const f=fixture(),token=ciphertext(),result=call({...f.event,tool_input:{...args,message:token}});assert.equal(result.status,0,result.stderr);
    const intent=native.recordIntent(file);assert.equal(intent.messageForm,'encrypted');assert.equal(intent.messageDigest,native.digest(token));assert.equal(intent.messageBytes,Buffer.byteLength(token));assert.equal(intent.argumentsDigest,config.argumentsDigest);
    assert(!fs.readFileSync(f.intent,'utf8').includes(token.slice(8,40)));assert.equal(call({...f.event,tool_input:{...args,message:ciphertext()},tool_use_id:'call_second'}).status,2);
    const plain=fixture();assert.equal(call(plain.event).status,0);assert.equal(native.recordIntent(file).messageForm,'plaintext');
  });
  await check('encrypted-shaped messages refuse with any other argument change, a non-ciphertext message or no Codex envelope',()=>{
    const token=ciphertext();
    for(const input of [{...args,message:token,fork_turns:'all'},{...args,message:token,task_name:'cx_other'},{...args,message:token,model:'override'},{task_name:args.task_name,message:token},{...args,message:'gAAAAAB short'},{...args,message:'gAAAAAB'+'A'.repeat(20)},{...args,message:'Plain substitute task '+token},{...args,message:{encrypted:token}},{...args,message:'gAAAAAB'+'A'.repeat(120000)}]){const f=fixture();assert.equal(call({...f.event,tool_input:input}).status,2,JSON.stringify(input).slice(0,80));assert(!fs.existsSync(f.intent));}
    // Claude and review configurations carry no envelope: plaintext only.
    const f=fixture();config.envelopeDigest=null;save();assert.equal(call({...f.event,tool_input:{...args,message:token}}).status,2);assert(!fs.existsSync(f.intent));assert.equal(call(f.event).status,0);
  });
  await check('a guard denial records a bounded check name without tool input, and the runtime reads it',()=>{
    const f=fixture(),secret='CX_PRIVATE_PROMPT_'+randomUUID(),denied=path.join(path.dirname(file),native.DENIAL_FILE);
    assert.equal(native.denials(file),null);
    assert.equal(call({...f.event,tool_input:{...args,message:secret,fork_turns:'all'}}).status,2);
    const raw=fs.readFileSync(denied,'utf8');assert(!raw.includes(secret)&&!raw.includes(root));assert.equal(fs.statSync(denied).mode&0o777,0o600);
    let read=native.denials(file);assert.equal(read.count,1);assert.deepEqual({check:read.denials[0].check,tool:read.denials[0].tool,toolUseId:read.denials[0].toolUseId},{check:'arguments',tool:native.TOOL,toolUseId:'call_native_fixture'});assert.match(read.denials[0].reason,/outside the accepted dispatch/);
    assert.equal(call({...f.event,session_id:randomUUID()}).status,2);assert.equal(call('{').status,2);assert.equal(call({...f.event,tool_name:'collaborationsend_message'}).status,2);
    config.launcher.start='0';save();assert.equal(call(f.event).status,2);
    read=native.denials(file);assert.deepEqual(read.denials.map(row=>row.check),['arguments','session','input-json','follow-up','guard']);assert.match(read.denials[4].reason,/generation unavailable/);
    for(let n=0;n<6;n++)call('{');read=native.denials(file);assert.equal(read.count,11);assert.equal(read.denials.length,8);assert(!fs.existsSync(f.intent));
    for(let n=0;n<9;n++)native.recordDenial(file,{...f.event,session_id:randomUUID(),tool_name:'send_message'},Object.assign(Error('x'),{check:'follow-up'}));
    assert.deepEqual(native.denials(file).denials.map(row=>row.agent),[...Array(6).fill(false),true,true]);  // Messages of a worker push nothing else out.
    // Unsafe or foreign locations are never written.
    const other=path.join(root,'not-native','config.json');fs.mkdirSync(path.dirname(other),{recursive:true});native.recordDenial(other,null,native.denial('arguments','x'));assert(!fs.existsSync(path.join(path.dirname(other),native.DENIAL_FILE)));
    // A system error keeps only its code.
    const g=fixture();native.recordDenial(file,null,Object.assign(Error('ENOENT: open '+root+'/secret'),{code:'ENOENT'}));assert.deepEqual(native.denials(file).denials.map(row=>[row.check,row.reason]),[['internal','ENOENT']]);void g;
  });
  await check('malformed input and oversized native payloads refuse',()=>{const f=fixture();for(const input of ['{',JSON.stringify({...f.event,padding:'x'.repeat(262144)})])assert.equal(call(input).status,2);assert(!fs.existsSync(f.intent));assert.deepEqual(native.denials(file).denials.map(row=>row.check),['input-json','input-bound']);});
  await check('ordinary native tools are preserved and context injection follow-ups refuse',()=>{const f=fixture();assert.equal(call({...f.event,tool_name:'exec_command',tool_input:{cmd:'fixture'}}).status,0);assert(!fs.existsSync(f.intent));for(const tool_name of ['collaborationsend_input','collaborationfollowup_task','collaborationsend_message','collaborationinterrupt_agent'])assert.equal(call({...f.event,tool_name}).status,2);});
  await check('ambiguous or additional matching rewrite handlers refuse while unrelated hooks stay',()=>{fixture();const guard=listed();assert.equal(native.select([guard,{eventName:'preToolUse',matcher:'exec_command',enabled:true}],file),guard);for(const matcher of ['*','collaborationspawn_agent','spawn_agent|collaborationspawn_agent','.*spawn.*'])assert.throws(()=>native.select([guard,{eventName:'preToolUse',matcher,enabled:true}],file));assert.throws(()=>native.select([guard,guard],file));assert.throws(()=>native.select([{...guard,enabled:false}],file));});
  await check('invocation-only trust preserves unrelated native state without config writes',async()=>{fixture();const requests=[],clients=[],existing={'/selected/config.toml:stop:0:0':{trusted_hash:'sha256:existing',enabled:false}};let count=0;const createClient=request=>{clients.push(request);const trusted=count++===1,states=trusted?{...existing,[listed().key]:{trusted_hash:listed().currentHash}}:existing;return {rpc:async(method,params)=>{requests.push({method,params});if(method==='initialize')return {};if(method==='config/read')return {config:{agents:{max_depth:1,max_concurrent_threads_per_session:1},hooks:{state:states}}};assert.equal(method,'hooks/list');return {data:[{hooks:[{...listed(),trustStatus:trusted?'trusted':'untrusted'}]}]};},notify:method=>assert.equal(method,'initialized'),close:async()=>{}};};const {flags}=await native.codexFlags(file,{cwd:root,baseFlags:['--profile','selected'],createClient});assert(flags.includes('features.multi_agent_v2=true'));assert(flags.includes('agents.max_depth=1'));assert(flags.includes('agents.max_concurrent_threads_per_session=1'));assert(flags.some(flag=>flag.startsWith('hooks.state={')&&flag.includes('/selected/config.toml:stop:0:0')&&flag.includes('trusted_hash')));assert.deepEqual(clients[0].config.slice(0,2),['--profile','selected']);assert.equal(requests.filter(r=>r.method==='hooks/list').length,2);assert(!requests.some(r=>/Write|turn|thread/.test(r.method)));});
  await check('only stable completed or interrupted coordinator headers fence a fresh dispatch',async()=>{
    fixture();
    const id=randomUUID(),interrupted={id,status:'interrupted'};
    async function preflight(first,second=first){
      let pass=0;
      return native.codexFlags(file,{cwd:root,coordinator,createClient:()=>{
        const trusted=pass++===1,guard=listed();
        return {notify:()=>{},close:async()=>{},rpc:async(method,params)=>{
          if(method==='initialize')return {};
          if(method==='config/read')return {config:{agents:{max_depth:1,max_concurrent_threads_per_session:1},
            hooks:{state:trusted?{[guard.key]:{trusted_hash:guard.currentHash}}:{}}}};
          if(method==='hooks/list')return {data:[{hooks:[{...guard,trustStatus:trusted?'trusted':'untrusted'}]}]};
          assert.equal(method,'thread/turns/list');assert.equal(params.threadId,coordinator);
          return {data:[trusted?second:first]};
        }};
      }});
    }
    // A turn that the provider refused has ended as well. Before CX 2.7.4, nothing could be dispatched after it.
    for(const status of ['interrupted','completed','failed'])assert.equal((await preflight({id,status})).boundary,id);
    for(const header of [null,{id:'bad',status:'interrupted'},{id,status:'inProgress'}])
      await assert.rejects(preflight(header),/boundary unavailable/);
    for(const header of [{...interrupted,id:randomUUID()},{id,status:'completed'}])
      await assert.rejects(preflight(interrupted,header),/activation unverified/);
    const saved={...process.env};
    try{
      for(const consumed of [false,true]){
        const old=fixture(),r=recoverable();
        if(consumed)assert.equal(call(old.event).status,0);
        config.launcher=state.active.group=await reaped();r.interrupt();
        await r.recover(...(consumed?['--abandon-native']:[]));
        const recovered=r.saved(),fresh=fixture();
        state={...recovered,active:state.active};config.identityDigest=native.digest(state.identity);
        config.boundary=(await preflight(interrupted)).boundary;save();
        assert.equal(call(fresh.event).status,0);assert.equal(call(fresh.event).status,2);
        assert.equal(fs.existsSync(old.intent),consumed);
      }
    }finally{process.env=saved;}
  });
  await check('unverified native hook trust activation refuses',async()=>{fixture();await assert.rejects(native.codexFlags(file,{cwd:root,createClient:()=>({rpc:async method=>method==='initialize'?{}:method==='config/read'?{config:{agents:{max_depth:1,max_concurrent_threads_per_session:1}}}:{data:[{hooks:[listed()]}]},notify:()=>{},close:async()=>{}})}),/activation unverified/);});
  async function nativeProof(mutate=()=>{},{token}={}){const f=fixture();assert.equal(call(token?{...f.event,tool_input:{...args,message:token}}:f.event).status,0);const child=randomUUID(),parentTurn=randomUUID(),childTurn=randomUUID(),reads=new Map(),records={worker:{id:child,parentThreadId:coordinator,forkedFromId:null,cwd:root,cliVersion:'0.180.0'},parent:{id:coordinator},parentItems:[{type:'userMessage',content:[{type:'text',text:'dispatch'}]},{type:'subAgentActivity',id:'native_started',kind:'started',agentThreadId:child},{type:'subAgentActivity',id:'native_completed',kind:'completed',agentThreadId:child}],childItems:[{type:'userMessage',content:[{type:'text',text:message}]},{type:'reasoning',content:['DO_NOT_RETAIN_NATIVE_REASONING']}],status:'completed',extraTurn:false,revisionChanges:false,sameParentTurn:false,workerText:message,dispatchText:'dispatch'};mutate(records);let closed=false;const createClient=()=>({notify:()=>{},close:async()=>{closed=true;},rpc:async(method,p)=>{if(method==='initialize')return {};if(method==='thread/read')return {thread:p.threadId===child?records.worker:records.parent};if(method==='thread/turns/list'){const count=(reads.get(p.threadId)||0)+1;reads.set(p.threadId,count);return {data:[{id:p.threadId===child?childTurn:records.sameParentTurn?config.boundary:parentTurn,status:p.threadId===child&&records.childStatus||records.status,...(p.threadId===child&&records.childError&&{error:records.childError})},...(records.extraTurn&&p.threadId===child?[{id:randomUUID(),status:'completed'}]:[])],itemsRevision:records.revisionChanges&&count>1?'changed':'initial',nextCursor:null};}assert.equal(method,'thread/items/list');const isChild=p.threadId===child;return {data:(isChild?records.childItems:records.parentItems).map(item=>({turnId:isChild?childTurn:parentTurn,item})),nextCursor:null};}});try{const proof=await native.verifyCompletion(file,{cwd:root,dispatchText:records.dispatchText,workerText:records.workerText,child,createClient});assert.equal(proof.child,child);assert.equal(proof.coordinator,coordinator);assert.equal(proof.childTurn,childTurn);assert(!JSON.stringify(proof).includes('DO_NOT_RETAIN_NATIVE_REASONING'));return proof;}finally{assert(closed);}}
  await check('completion joins exact native lineage, authorized input and a new completed parent turn',async()=>{assert.deepEqual((await nativeProof()).deliveredInput,{form:'plaintext'});const token=ciphertext(),proof=await nativeProof(()=>{},{token});assert.deepEqual(proof.deliveredInput,{form:'encrypted',ciphertextDigest:native.digest(token),ciphertextBytes:Buffer.byteLength(token)});assert.equal(proof.authorizedWorkerInputDigest,native.digest(message));assert(!JSON.stringify(proof).includes(token));});
  await check('wait alone, stale history, wrong child lineage or input cannot prove completion',async()=>{for(const mutate of [r=>r.worker.parentThreadId=randomUUID(),r=>r.worker.forkedFromId=coordinator,r=>r.worker.cwd=root+'/other',r=>r.status='inProgress',r=>r.extraTurn=true,r=>r.revisionChanges=true,r=>r.sameParentTurn=true,r=>r.workerText='unrelated history',r=>r.dispatchText='another dispatch'])await assert.rejects(nativeProof(mutate));});
  await check('a worker that its provider has ended is known as ended, and never as completed',async()=>{
    const error={message:'This content was flagged for possible cybersecurity risk.\n  Try rephrasing.',codexErrorInfo:'cyberPolicy'},failed=more=>nativeProof(r=>Object.assign(r,{childStatus:'failed',childError:error},more));
    await assert.rejects(failed(),found=>{assert.equal(found.message,'The provider has ended the worker with an error: This content was flagged for possible cybersecurity risk. Try rephrasing.');
      assert.deepEqual(found.endedTurn,{kind:'cyberPolicy',reason:'This content was flagged for possible cybersecurity risk. Try rephrasing.'});return true;});
    await assert.rejects(failed({childError:{message:'',codexErrorInfo:{responseStreamDisconnected:{httpStatusCode:502}}}}),found=>{assert.deepEqual(found.endedTurn,{kind:'responseStreamDisconnected'});return true;});
    // A second turn, another lineage or a history that can belong to a worker that still runs stays uncertain.
    // A coordinator that was cut off or still ends does not hide it.
    for(const status of ['interrupted','inProgress','failed'])await assert.rejects(failed({status}),found=>{assert.equal(found.endedTurn?.kind,'cyberPolicy');return true;});
    for(const more of [{extraTurn:true},{childStatus:'interrupted'},{childStatus:'inProgress'}])await assert.rejects(failed(more),found=>{assert.equal(found.endedTurn,undefined);assert.match(found.message,/evidence unavailable/);return true;});
    await assert.rejects(failed({worker:{id:randomUUID()}}),found=>{assert.equal(found.endedTurn,undefined);return true;});
  });
  await check('unknown consumed spawn blocks recovery without refund or replay',()=>{const f=fixture();assert.equal(call(f.event).status,0);state.active.nativeSpawn={file,phase:'implement'};const before=fs.readFileSync(f.intent),saved=process.env.CX_WORKFLOW_HOME;process.env.CX_WORKFLOW_HOME=root;try{assert.throws(()=>native.completion(state),/unresolved/);assert(require('../container/cx-workflow-sessions.cjs').unresolvedChild(state));assert.equal(state.corrections,2);assert.deepEqual(fs.readFileSync(f.intent),before);}finally{saved===undefined?delete process.env.CX_WORKFLOW_HOME:process.env.CX_WORKFLOW_HOME=saved;}});
  await check('exact completed action can recover to review without dispatching a child',()=>{const f=fixture();assert.equal(call(f.event).status,0);const child=randomUUID(),proof={child,coordinator,toolUseId:f.event.tool_use_id,parentTurn:randomUUID(),childTurn:randomUUID()};state.active.nativeSpawn={file,phase:'implement',child,childCompleted:true,parentCompleted:true,completionProof:proof};const value={schema:1,workflow,action:config.action,revision:1,coordinator,child,toolUseId:f.event.tool_use_id,proof,report:'bounded implementation handoff'};common.atomic(path.join(path.dirname(file),'completion.json'),value);const saved=process.env.CX_WORKFLOW_HOME;process.env.CX_WORKFLOW_HOME=root;try{assert.deepEqual(native.completion(state),value);process.env.CX_WORKFLOW_HOME=path.relative(process.cwd(),root);assert.deepEqual(native.completion(state),value);process.env.CX_WORKFLOW_HOME=root;state.active.nativeSpawn.childCompleted=false;assert.throws(()=>native.completion(state),/reconciliation/);}finally{saved===undefined?delete process.env.CX_WORKFLOW_HOME:process.env.CX_WORKFLOW_HOME=saved;}});
  await check('single Codex unknown outcomes refuse, then abandon only after a verified reap',async()=>{const saved={...process.env};try{
    for(const [window,extra] of [['before-native-start',{}],['child-started',{child:randomUUID()}],['parent-completed',{child:randomUUID(),parentCompleted:true}],['parent-completed',{child:randomUUID(),parentCompleted:true,waitObserved:true}]]){
      const f=fixture(),r=recoverable();assert.equal(call(f.event).status,0);r.interrupt(extra);const before=fs.readFileSync(f.intent);
      assert.equal(require('../container/cx-workflow-sessions.cjs').unresolvedChild(state),!extra.waitObserved);
      await assert.rejects(r.recover(),/Consumed native worker without validated completion.*owner.*--abandon-native.*unresolved/);await assert.rejects(r.recover('--abandon-native'),/still live/);assert.equal(r.events().length,0);
      config.launcher=await reaped();save();await r.recover('--abandon-native');
      const s=r.saved(),[event]=r.events();assert.equal(r.events().length,1);assert.equal(s.active,null);assert.equal(s.status,'ready');assert.equal(s.next,'review');assert.equal(s.corrections,2);assert.equal(s.nativeAbandonment.window,window);
      assert.equal(event.window,window);assert.equal(event.platform,'codex');assert.deepEqual(event.slots,[{name:'implementer',consumed:true,toolUseId:f.event.tool_use_id,started:window!=='before-native-start',stopped:null}]);assert.equal(event.liveness.launcherLive,false);
      assert.deepEqual(fs.readFileSync(f.intent),before);await assert.rejects(r.recover('--abandon-native'),/No native worker action/);assert.equal(r.events().length,1);
      // The coordinator and the next dispatch hear that nobody is left to wait for. Nobody else has to know.
      const {prompt}=require('../container/cx-workflow'),next={...s,active:{id:randomUUID(),phase:'implement'}},told=role=>/every agent from it has ended.*Never wait for it/.test(prompt(next,role,{head:config.head}));
      assert.deepEqual(['coordinator','dispatcher','implementer','reviewer'].map(told),[true,true,false,false]);
    }}finally{process.env=saved;}});
  await check('single Codex valid completion refuses abandonment and recovers to review',async()=>{const saved={...process.env};try{
    const f=fixture(),r=recoverable();assert.equal(call(f.event).status,0);const child=randomUUID(),proof={child,coordinator,toolUseId:f.event.tool_use_id,parentTurn:randomUUID(),childTurn:randomUUID()};
    common.atomic(path.join(path.dirname(file),'completion.json'),{schema:1,workflow,action:config.action,revision:1,coordinator,child,toolUseId:f.event.tool_use_id,proof,report:'bounded handoff'});
    r.interrupt({child,childCompleted:true,parentCompleted:true,completionProof:proof});await assert.rejects(r.recover('--abandon-native'),/resolved/);
    await r.recover();const s=r.saved();assert.equal(s.active,null);assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.equal(s.endedAgents,undefined);assert.equal(r.events().length,0);
  }finally{process.env=saved;}});
  await check('single Codex ordinary recovery re-reads completion evidence and reaches review',async()=>{const saved={...process.env};try{
    const runtime=require('../container/cx-workflow'),f=fixture(),r=recoverable(),context={head:state.active.head,feedback:undefined,decisions:''};
    const workerText=runtime.prompt(state,'implementer',context),workerArgs=native.argumentsFor(workerText,config.action);config.argumentsDigest=native.digest(workerArgs);config.dispatchDigest=native.digest(runtime.prompt(state,'dispatcher',context));save();
    assert.equal(call({...f.event,tool_input:workerArgs}).status,0);const child=randomUUID();r.interrupt({child,toolUseId:f.event.tool_use_id,parentCompleted:true,waitObserved:true});
    const bin=path.join(root,'fake-app-server'),data=path.join(bin,'data.json');fs.mkdirSync(bin);
    fs.writeFileSync(path.join(bin,'codex'),'#!'+process.execPath+'\n'+"const fs=require('fs');let b='';process.stdin.on('data',c=>{b+=c;while(b.includes('\\n')){const n=b.indexOf('\\n'),l=b.slice(0,n);b=b.slice(n+1);const m=JSON.parse(l);if(m.id===undefined)continue;const d=JSON.parse(fs.readFileSync(process.env.CX_FAKE_APP_SERVER,'utf8'));const result=m.method==='thread/read'?{thread:d.threads[m.params.threadId]}:m.method==='thread/turns/list'?d.turns[m.params.threadId]:{};process.stdout.write(JSON.stringify({id:m.id,result})+'\\n');}});",{mode:0o755});
    const thread=(id,parent)=>({id,parentThreadId:parent,forkedFromId:null,cwd:root,cliVersion:'0.180.0'}),turns={[coordinator]:randomUUID(),[child]:randomUUID()};
    const serve=(status,error)=>fs.writeFileSync(data,JSON.stringify({threads:{[coordinator]:thread(coordinator,null),[child]:thread(child,coordinator)},turns:Object.fromEntries(Object.entries(turns).map(([id,turn])=>[id,{data:[{id:turn,status:id===child?status:'completed',error:id===child?error:null}],itemsRevision:'r1',nextCursor:null}]))}));
    process.env.PATH=bin+path.delimiter+process.env.PATH;process.env.CX_FAKE_APP_SERVER=data;
    serve('inProgress');await assert.rejects(r.recover(),/re-verification: Native completed turn evidence unavailable/);assert(!fs.existsSync(path.join(path.dirname(file),'completion.json')));
    // The provider ended it. The first look notes that, and then only giving it up leads on.
    const {unresolvedChild}=require('../container/cx-workflow-sessions.cjs'),flagged={message:'This content was flagged for possible cybersecurity risk.',codexErrorInfo:'cyberPolicy'};
    assert.equal(unresolvedChild(state),false);serve('failed',flagged);
    await assert.rejects(r.recover(),/re-verification: The provider has ended the worker with an error: This content was flagged/);
    assert.deepEqual([r.saved().active.nativeSpawn.childFailed,r.saved().refusals],[{kind:'cyberPolicy',reason:flagged.message},{dispatcher:1}]);assert.equal(unresolvedChild(r.saved()),true);
    assert.match(r.saved().error,/^The provider has ended the worker with an error: This content was flagged/);
    await assert.rejects(r.recover());assert.deepEqual(r.saved().refusals,{dispatcher:1},'The same worker counts once');
    Object.assign(state,r.saved());delete state.active.nativeSpawn.childFailed;delete state.refusals;r.interrupt({child,toolUseId:f.event.tool_use_id,parentCompleted:true,waitObserved:true});
    serve('completed');await r.recover();const s=r.saved();assert.equal(s.active,null);assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.equal(s.corrections,2);assert.equal(r.events().length,0);
  }finally{process.env=saved;}});
  await check('a failed dispatch preflight leaves no pending conversation start',async()=>{
    const runtime=require('../container/cx-workflow'),saved={...process.env},flags=native.codexFlags;
    try{
      const history=process.env.CX_WORKFLOW_CODEX_HISTORY=path.join(root,workflow,'history');
      fixture();recoverable();state.capabilities={version:'codex-cli 0.180.0'};
      native.codexFlags=async()=>{throw Error('Native coordinator dispatch boundary unavailable');};
      await assert.rejects(runtime.native(state,'dispatcher',{head:config.head}),/boundary unavailable/);
      const names=fs.readdirSync(path.join(history,'cx-workflow-owned'));
      assert(names.includes(coordinator+'.json'));assert(!names.some(name=>name.endsWith('.starting')));
    }finally{native.codexFlags=flags;process.env=saved;}
  });
  await check('denied follow-up bounds stalled dispatch and still requires a completed parent turn',async()=>{
    const runtime=require('../container/cx-workflow'),saved={...process.env},flags=native.codexFlags,timer=global.setTimeout;
    try{
      const adapter=path.join(root,workflow,'stall-adapter');
      fs.writeFileSync(adapter,'#!'+process.execPath+'\n'+`
        const fs=require('fs'),native=require(${JSON.stringify(require.resolve('../container/cx-workflow-native-spawn.cjs'))});
        if(process.env.CX_STALL_EXIT)process.on('SIGTERM',()=>process.exit(Number(process.env.CX_STALL_EXIT)));
        const file=process.env.CX_STALL_FILE,config=JSON.parse(fs.readFileSync(file));
        const emit=value=>console.log(JSON.stringify(value));
        let text='';process.stdin.on('data',chunk=>text+=chunk).on('end',()=>{
          const args=JSON.parse(text.trim().split('\\n').at(-1));
          const event={hook_event_name:'PreToolUse',session_id:config.coordinator,tool_name:native.TOOL,tool_use_id:'stall',tool_input:args};
          native.consume(file,event,{verifyCaller:()=>{}});
          emit({type:'thread.started',thread_id:config.coordinator});
          for(const tool of ['spawn_agent','wait'])emit({type:'item.completed',item:{type:'collab_tool_call',tool,status:'completed',sender_thread_id:config.coordinator,receiver_thread_ids:[process.env.CX_STALL_CHILD]}});
          const message=(thread_id,text)=>emit({type:'item.completed',thread_id,item:{type:'agent_message',text}});
          message(process.env.CX_STALL_CHILD,'worker sk-PRIVATE123456');
          message(config.coordinator,'dispatcher');
          message(undefined,'unknown');
          message(require('node:crypto').randomUUID(),'foreign');
          event.tool_name='send_message';
          if(process.env.CX_STALL_WORKER)event.session_id=process.env.CX_STALL_CHILD;
          try{native.check(event,config);}catch(error){native.recordDenial(file,event,error);}
          setTimeout(()=>process.exit(2),process.env.CX_STALL_WORKER?1500:10000);
        });
      `,{mode:0o755});
      process.env.CX_WORKFLOW_NATIVE_ADAPTER=adapter;
      native.codexFlags=async file=>{process.env.CX_STALL_FILE=file;return {flags:[],boundary:randomUUID()};};
      global.setTimeout=(fn,ms,...args)=>timer(fn,ms===60000?20:ms,...args);
      // The last one: the worker itself wanted to report its progress. That neither ends the wait earlier nor hides the real reason.
      for(const [code,proven,worker] of [['',true],['143',true],['130',false],['130',false,true]]){
        process.env.CX_STALL_EXIT=code;process.env.CX_STALL_WORKER=worker?'1':'';
        fixture();recoverable();state.capabilities={version:'codex-cli 0.180.0'};
        const context={head:config.head},child=process.env.CX_STALL_CHILD=randomUUID();
        assert.match(runtime.prompt(state,'dispatcher',context),/unavailable and denied/);
        const probe=native.childFinished,verify=native.verifyCompletion;
        let observed=false,verified=false;
        native.childFinished=async(_,options)=>{assert.equal(options.child,child);observed=true;};
        native.verifyCompletion=async()=>{verified=true;if(!proven)throw Error('Native completed turn evidence unavailable');return {child,coordinator,toolUseId:'stall',parentTurn:randomUUID(),childTurn:randomUUID()};};
        try{
          if(proven){
            state.endedAgents=true;
            await runtime.native(state,'dispatcher',context);  // The proof needs the same prompt until the end.
            assert.equal(state.endedAgents,undefined);
            assert.equal(native.completion(state).child,child);
            const snapshot=JSON.parse(fs.readFileSync(path.join(root,workflow,'output.json')));
            assert.deepEqual(snapshot,{action:config.action,children:[{participant:child,text:'worker [REDACTED]\n'}]});
          }else{
            state.dispatch={reviewAction:randomUUID(),head:config.head,revision:1,coordinator,corrections:2};
            state.next='implement';state.active=null;save();
            const result=await runtime.run(workflow);
            assert.equal(result.status,'needs-recovery');
            if(worker){
              assert.doesNotMatch(result.error,/follow-up|send_message/);
              assert.equal(result.nativeDenial.denials[0].agent,true);
            }else assert.match(result.error,/^Native completed turn evidence unavailable\. Native follow-up denied.*--abandon-native.*guard denied send_message/);  // The real reason comes first.
            assert(!result.active.nativeSpawn.parentCompleted);
          }
          assert(worker?!observed:observed&&verified);
        }finally{native.childFinished=probe;native.verifyCompletion=verify;}
      }
    }finally{global.setTimeout=timer;native.codexFlags=flags;process.env=saved;}
  });
  await check('a validated single completion whose runtime commit was refused commits on ordinary recovery',async()=>{const saved={...process.env};try{
    const f=fixture(),r=recoverable();assert.equal(call(f.event).status,0);
    const child=randomUUID(),proof={child,coordinator,toolUseId:f.event.tool_use_id,parentTurn:randomUUID(),childTurn:randomUUID()};
    common.atomic(path.join(path.dirname(file),'completion.json'),{schema:1,workflow,action:config.action,revision:1,coordinator,child,toolUseId:f.event.tool_use_id,proof,report:'bounded handoff'});
    r.interrupt({child,childCompleted:true,parentCompleted:true,completionProof:proof});fs.writeFileSync(path.join(root,'single-dirty.txt'),'writer left this uncommitted');
    const head=git(['rev-parse','HEAD']);Object.assign(process.env,{GIT_CONFIG_GLOBAL:'/dev/null',GIT_CONFIG_NOSYSTEM:'1'});
    await assert.rejects(r.recover(),/No Git author identity is configured/);assert.equal(git(['rev-parse','HEAD']),head);assert.equal(r.saved().status,'needs-recovery');
    git(['config','user.name','Fixture Owner']);git(['config','user.email','owner@example.invalid']);await r.recover();
    const s=r.saved();assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.notEqual(git(['rev-parse','HEAD']),head);assert.equal(git(['show','--name-only','--format=','HEAD']),'single-dirty.txt');assert.equal(s.lastRuntimeCommit.slot,null);
    git(['config','--unset','user.name']);git(['config','--unset','user.email']);
  }finally{process.env=saved;}});
  console.log(checks+' native dispatch checks passed; offline fixtures only');
}finally{fs.rmSync(root,{recursive:true,force:true});}})().catch(error=>{console.error(error.stack);process.exitCode=1;});
