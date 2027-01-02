// Shared workflow/native-history ownership protocol. Display projections never authorize writes.
const fs = require('node:fs');
const path = require('node:path');
const {randomUUID,createHash} = require('node:crypto');
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
function privateDir(dir) {
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  const st=fs.lstatSync(dir);
  if(fs.realpathSync(dir)!==path.resolve(dir)||!st.isDirectory()||st.isSymbolicLink()||st.uid!==process.getuid()||(st.mode&0o077))throw Error('Unsafe workflow ownership directory');
}
function record(file) {
  const st=fs.lstatSync(file);
  if(!st.isFile()||st.isSymbolicLink()||st.uid!==process.getuid()||(st.mode&0o077)||st.size>65536)throw Error('Unsafe workflow record');
  return JSON.parse(fs.readFileSync(file,'utf8'));
}
function atomic(file,data) {
  const temp=file+'.'+randomUUID();
  try {
    const fd=fs.openSync(temp,'wx',0o600);
    try {fs.writeFileSync(fd,JSON.stringify(data)+'\n');fs.fsyncSync(fd);}finally{fs.closeSync(fd);}
    fs.renameSync(temp,file);
    const parent=fs.openSync(path.dirname(file),'r');try{fs.fsyncSync(parent);}finally{fs.closeSync(parent);}
  }
  finally {fs.rmSync(temp,{force:true});}
}
function identity(agent,id) {if(!['codex','claude'].includes(agent)||!UUID.test(id||''))throw Error('Invalid native workflow identity');return id.toLowerCase();}
function gate(root,deleting,recoverOnly=false) {
  const dir=path.join(root,'cx-workflow-owned');privateDir(dir);
  const lock=path.join(dir,'.mutation');
  // flock on inherited fd 3 stays held by this process until close or death.
  // Publish both gates with the same recoverable identity as host claim release.
  const marker=path.join(dir,'.release.lock'),links=[];
  const fd=fs.openSync(marker,fs.constants.O_CREAT|fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK,0o600);
  const close=()=>{try{for(const file of links.reverse())fs.unlinkSync(file);}finally{fs.closeSync(fd);}};
  try{
    const st=fs.fstatSync(fd);
    if(!st.isFile()||st.uid!==process.getuid()||(st.mode&0o077))throw Error('Unsafe history release lock');
    if(require('node:child_process').spawnSync('flock',[...(deleting?['-n']:['-w','3']),'3'],{stdio:['ignore','ignore','ignore',fd]}).status!==0)
      throw Error('History ownership is busy or locking is unavailable');
    if(recoverOnly){
      // A queued cleanup may have lost its last transcript before the
      // helper died. Only reclaim links to this exclusively locked inode.
      const held=fs.fstatSync(fd,{bigint:true});
      const stale=[];
      for(const file of [lock,path.join(root,'cx-delete-lock')]){
        const entry=fs.lstatSync(file,{bigint:true,throwIfNoEntry:false});
        if(!entry)continue;
        if(entry.dev!==held.dev||entry.ino!==held.ino)throw Error('History ownership is busy or requires reconciliation');
        stale.push(file);
      }
      links.push(...stale);
      return {dir,close};
    }
    const publish=file=>{fs.linkSync(marker,file);links.push(file);};
    // All new writers share the inode lock. A hard link left by a dead
    // writer is already our gate. Older CX versions still use mkdir, so
    // wait briefly for a directory but never remove one on their behalf.
    const deadline=performance.now()+3000;
    for(;;){
      try{publish(lock);break;}catch(error){
        if(error.code!=='EEXIST')throw error;
        const entry=fs.lstatSync(lock,{bigint:true,throwIfNoEntry:false});
        const held=fs.fstatSync(fd,{bigint:true});
        if(entry?.dev===held.dev && entry.ino===held.ino){links.push(lock);break;}
        if(deleting || performance.now()>=deadline || (entry && !entry.isDirectory()))
          throw Error('Workflow ownership is busy or requires reconciliation; retry after inspection');
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,25);
      }
    }
    if(deleting==='claude')publish(path.join(root,'cx-delete-lock'));
    return {dir,close};
  }catch(error){close();throw error;}
}
function claim({root,agent,id,workflowId,actionId}) {
  id=identity(agent,id);if(!UUID.test(workflowId||''))throw Error('Invalid workflow identity');
  const lock=gate(root);
  try {
    const file=path.join(lock.dir,id+'.json');
    if(fs.existsSync(file)&&record(file).workflowId!==workflowId)throw Error('Native context already belongs to another workflow');
    if(agent==='claude'){
      const live=path.join(root,'cx-live');privateDir(live);
      if(fs.existsSync(path.join(root,'cx-delete-lock')))throw Error('Claude deletion in progress');
      atomic(path.join(live,'workflow-'+workflowId+'.json'),{schema:1,kind:'workflow',workflowId});
    }
    atomic(file,{schema:1,agent,id,workflowId,actionId:actionId||null});
  }finally {lock.close();}
}
// What one workflow owns. Another one can change its own claims at the same moment, so this waits for it like every claim.
function claims({root,workflowId}) {
  const lock=gate(root);
  try {
    return fs.readdirSync(lock.dir).filter(name=>/\.(starting|json)$/.test(name)).sort()
      .map(name=>({name,claim:record(path.join(lock.dir,name))})).filter(row=>row.claim.workflowId===workflowId);
  }finally {lock.close();}
}
function release({root,agent,id,workflowId}) {
  id=identity(agent,id);const lock=gate(root);
  try {const file=path.join(lock.dir,id+'.json');if(fs.existsSync(file)){if(record(file).workflowId!==workflowId)throw Error('Workflow ownership mismatch');fs.unlinkSync(file);}
    if(agent==='claude'&&!fs.readdirSync(lock.dir).filter(name=>name.endsWith('.json')||name.endsWith('.starting')).some(name=>record(path.join(lock.dir,name)).workflowId===workflowId))fs.rmSync(path.join(root,'cx-live','workflow-'+workflowId+'.json'),{force:true});
  }
  finally {lock.close();}
}
function beginNative({root,workflowId,actionId}) {
  if(!UUID.test(workflowId||''))throw Error('Invalid workflow identity');
  const lock=gate(root),file=path.join(lock.dir,randomUUID()+'.starting');
  // The consumer can clear its active session on exit before host inspection.
  const sessionContainer=process.env.CX_WORKFLOW_SERVICE_INSTANCE?undefined:process.env.CX_BATCH_SERVICE;
  try {atomic(file,{schema:1,workflowId,actionId:clean(actionId),sessionContainer});}finally {lock.close();}
  return ()=>{const end=gate(root);try{fs.unlinkSync(file);}finally{end.close();}};
}
// Cleanup-only recovery: validate every claim before releasing any, under one history gate.
// Do not restore/overwrite claims here: a foreign owner must veto the entire cleanup.
function releaseStopped({root,workflowId,sessions}) {
  if(!UUID.test(workflowId||''))throw Error('Invalid workflow identity');
  const lock=gate(root);
  try {
    const files=[];
    for(const row of sessions)if(row.id){
      const id=identity(row.agent,row.id),file=path.join(lock.dir,id+'.json');
      if(fs.existsSync(file)){
        const claim=record(file);
        if(claim.workflowId!==workflowId||claim.agent!==row.agent||claim.id!==id)throw Error('Workflow ownership mismatch');
        files.push(file);
      }
    }
    const records=fs.readdirSync(lock.dir).filter(name=>name.endsWith('.json')||name.endsWith('.starting')).map(name=>({file:path.join(lock.dir,name),claim:record(path.join(lock.dir,name))}));
    for(const row of records)if(row.file.endsWith('.starting')&&row.claim.workflowId===workflowId)files.push(row.file);
    const releasing=new Set(files),retained=records.some(row=>row.claim.workflowId===workflowId&&!releasing.has(row.file));
    for(const file of releasing)fs.unlinkSync(file);
    if(!retained)fs.rmSync(path.join(root,'cx-live','workflow-'+workflowId+'.json'),{force:true});
  }finally {lock.close();}
}
// The history-only helper sees neither Docker nor the workflow store. The
// launcher supplies exact stale marker names. Every later start gets a new UUID.
function checkStarts(root,dir,agent,ids) {
  const stale=new Set(),stops=new Map();
  for(const item of (process.env['CX_SESSION_'+agent.toUpperCase()+'_STALE_STARTS']||'').split(',')){
    const [name,end]=item.split('=');
    if(end===undefined)stale.add(name);
    else if(/^[1-9]\d{0,11}$/.test(end))stops.set(name,BigInt(end));
  }
  const starts=fs.readdirSync(dir).filter(name=>name.endsWith('.starting')&&!stale.has(name));
  if(!starts.length)return;
  const intervals=starts.map(name=>{
    const st=fs.lstatSync(path.join(dir,name),{bigint:true});
    if(!st.isFile()||st.uid!==BigInt(process.getuid()))throw Error('Unsafe workflow start marker');
    return {name,start:st.mtimeNs,stop:stops.get(name)};
  });
  const pending=new Set(ids.map(id=>id.toLowerCase()));
  let blocker=intervals.find(row=>!row.stop)||intervals[0];
  const patterns=agent==='codex'?['sessions/**/*.jsonl*','archived_sessions/**/*.jsonl*']:['projects/*/*.jsonl'];
  for(const entry of fs.globSync(patterns,{cwd:root})){
    const name=path.basename(entry);
    const id=agent==='codex'?name.match(/^rollout-(?:\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-)?([0-9a-f-]{36})(?:_[0-9a-f-]{36})?\.jsonl(?:\.zst)?$/i)?.[1]:name.slice(0,-6);
    if(!id||!pending.has(id.toLowerCase()))continue;
    const file=path.join(root,entry),st=fs.lstatSync(file,{bigint:true});
    const inside=intervals.find(({start,stop})=>!(st.mtimeNs<start||
      (st.birthtimeNs>0n&&(st.birthtimeNs<start||stop&&st.birthtimeNs/1000000000n>stop))));
    if(inside)blocker=inside;
    if(!inside&&st.isFile()&&st.uid===BigInt(process.getuid())&&st.nlink===1n&&fs.realpathSync(file)===path.resolve(file))
      pending.delete(id.toLowerCase());
    if(!pending.size)return;
  }
  let owner='';
  try{owner=record(path.join(dir,blocker.name)).workflowId;}catch{}
  throw Error(UUID.test(owner)
    ? 'Workflow '+owner.slice(0,8)+' is starting a conversation. Try again in a moment. If this stays, run: cx workflows status '+owner.slice(0,8)
    : 'A workflow is starting a conversation. Try again in a moment. If this stays, check the workflow');
}
function mutation(root,agent,ids,{deleting=false}={}) {
  const lock=gate(root,deleting&&agent);
  try {
    for(const id of ids){
      const file=path.join(lock.dir,identity(agent,id)+'.json');
      if(fs.existsSync(file)){record(file);throw Error('Conversation is owned by a workflow; cancel or reconcile the workflow before history changes');}
    }
    checkStarts(root,lock.dir,agent,ids);
  }
  catch(error){lock.close();throw error;}
  return lock.close;
}
// Projection text loses secret environment values and token-shaped strings.
function clean(value) {let text=String(value||'');for(const [key,secret] of Object.entries(process.env))if(/(TOKEN|SECRET|PASSWORD|API_KEY)$/.test(key)&&secret&&secret.length>=8)text=text.split(secret).join('[redacted]');return text.replace(/(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|github_pat_[A-Za-z0-9_]{8,}|bearer\s+\S+)/gi,'[redacted]').replace(/((?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*)\S+/gi,'$1[redacted]').replace(/[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g,' ').slice(0,240);}
const nativeId = value=>typeof value==='string'&&value.length>0&&value.length<=128&&!/[^A-Za-z0-9_-]/.test(value);
const exactUUID = value=>typeof value==='string'&&value.length===36&&UUID.test(value);
function validateSubagent(row) {
  if(row.agent!=='claude'||row.kind!=='claude-subagent'||row.id!==null||row.role!=='implementer'||
      !nativeId(row.nativeId)||!exactUUID(row.parentSession)||!nativeId(row.parentToolUseId)||!exactUUID(row.actionId)||typeof row.status!=='string'||row.status.length>240)throw Error('Invalid Claude subagent membership');
}
// Consumer-side membership only. The caller must authenticate native events and
// join creation/completion evidence; an entry itself grants no dispatch authority.
function observeClaudeSubagent(state,{nativeId,parentSession,parentToolUseId,actionId}) {
  const row={agent:'claude',id:null,kind:'claude-subagent',nativeId,parentSession:typeof parentSession==='string'?parentSession.toLowerCase():parentSession,parentToolUseId,actionId,role:'implementer',status:'running'};
  validateSubagent(row);
  if(!exactUUID(state.id)||state.brief?.platform!=='claude'||state.active?.phase!=='implement'||state.active.id!==actionId||state.coordinator!==row.parentSession||
      !state.sessions?.some(s=>s.agent==='claude'&&s.id===row.parentSession&&s.role==='coordinator'))throw Error('Claude subagent parent/action is unavailable');
  const existing=state.sessions.find(s=>s.kind==='claude-subagent'&&s.parentSession===row.parentSession&&(s.nativeId===nativeId||s.actionId===actionId&&s.parentToolUseId===parentToolUseId));
  if(existing){validateSubagent(existing);if(existing.nativeId!==nativeId||existing.actionId!==actionId||existing.parentToolUseId!==parentToolUseId)throw Error('Claude subagent identity changed');return existing;}
  if(state.sessions.length>=1024)throw Error('Workflow participant limit reached');
  state.sessions.push(row);return row;
}
function projectSessions(state) {
  const rows=state.sessions||[],seen=new Set(),calls=new Set();
  for(const row of rows)if(row.kind!==undefined||['nativeId','parentSession','parentToolUseId'].some(key=>Object.hasOwn(row,key)))validateSubagent(row);
  return rows.filter(s=>(s.id==null||UUID.test(s.id))&&['codex','claude'].includes(s.agent)).map(s=>{
    const result={agent:s.agent,id:s.id?s.id.toLowerCase():null,role:clean(s.role),status:clean(s.status),actionId:clean(s.actionId)};
    if(s.kind!==undefined||['nativeId','parentSession','parentToolUseId'].some(key=>Object.hasOwn(s,key))){
      validateSubagent(s);
      if(state.brief.platform!=='claude'||!rows.some(p=>p.agent==='claude'&&p.id===s.parentSession&&p.role==='coordinator'))throw Error('Claude subagent parent membership is unavailable');
      const identity=s.parentSession+':'+s.nativeId,call=s.actionId+':'+s.parentToolUseId;
      if(seen.has(identity)||calls.has(call))throw Error('Duplicate Claude subagent membership');seen.add(identity);calls.add(call);
      Object.assign(result,{kind:s.kind,nativeId:s.nativeId,parentSession:s.parentSession.toLowerCase(),parentToolUseId:s.parentToolUseId,actionId:s.actionId.toLowerCase()});
    }
    return result;
  });
}
// Guidance only. Recovery still validates the intent and proves the generation stopped.
function unresolvedChild(state) {
  const spawn=state.active?.nativeSpawn;
  if(spawn?.phase!=='implement' || state.github?.intent)return false;
  if(spawn.childFailed)return true;  // Its turn has ended without a result, so nothing can prove one any more.
  if(spawn.parentCompleted){
    // Only Codex with an observed wait can reverify missing completion evidence.
    if(state.brief.platform==='codex'&&spawn.waitObserved)return false;
    const dir=path.join(path.resolve(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows'),state.id,'native-'+state.active.id);
    if(spawn.childCompleted&&(fs.existsSync(path.join(dir,'completion.json'))||
      spawn.batch&&fs.existsSync(path.join(dir,'proven.json'))))return false;
  }
  if(spawn.child || spawn.children?.length)return true;
  // The hook may have consumed the call before the consumer saw a child.
  try{require('./cx-workflow-native-spawn.cjs').abandonable(state);return true;}
  catch{return false;}
}
function publish(state) {
  // History-only utilities mount this ownership helper without delivery/runtime.
  const parentDelivery=require('./cx-workflow-parent.cjs');
  const durable=parentDelivery.observe(state);
  const dir=process.env.CX_WORKFLOW_PROJECTION_DIR,context=process.env.CX_WORKFLOW_CONTEXT;
  if(!dir||!context)return;
  if(!UUID.test(state.id)||!/^[a-f0-9]{64}$/.test(context))throw Error('Invalid projection context');
  privateDir(dir);
  if((state.sessions||[]).length>1024)throw Error('Workflow participant limit reached; explicit reconciliation required');
  const sessions=projectSessions(state);
  const summary=clean(state.error||state.decisions);
  // Bounded recovery facts for Sessions details; full evidence stays in events.
  const abandoned=state.nativeAbandonment,recovery=clean([abandoned?'Native worker outcome abandoned by owner ('+abandoned.window+(abandoned.batch?', batch':'')+')':'',state.gitLocks?.length?'Git lock: '+state.gitLocks.slice(0,5).join(', '):''].filter(Boolean).join('; ')).slice(0,240);
  const outboxFile=path.join(dir,state.id+'.outbox.json');
  let outbox=fs.existsSync(outboxFile)?record(outboxFile):{schema:1,entries:[]};
  if(outbox.schema!==1||!Array.isArray(outbox.entries)||outbox.entries.length>32)throw Error('Invalid workflow notification outbox');
  const candidate=state.accepted?.head||state.github?.snapshot?.head;
  const head=/^[a-f0-9]{40,64}$/.test(candidate||'')?candidate:null;
  const signature=createHash('sha256').update(JSON.stringify([state.id,state.revision,state.status,head,summary])).digest('hex');
  const durableNotice=durable?.notice;
  const missingNotice=durableNotice&&outbox.entries.at(-1)?.id!==durableNotice.id;
  if(outbox.lastSignature!==signature||missingNotice){
    const sequence=(outbox.sequence||0)+1;
    if(!Number.isSafeInteger(sequence)||sequence<=0)throw Error('Workflow notification sequence requires reconciliation');
    outbox.lastSignature=signature;outbox.sequence=sequence;
    if(durableNotice||parentDelivery.attention(state.status)){
      const notice=durableNotice;
      const deliveryId=notice?.id||createHash('sha256').update(signature+':'+sequence).digest('hex');
      if((!durable||notice)&&outbox.entries.at(-1)?.id!==deliveryId)outbox.entries.push(notice?{id:notice.id,status:notice.status,summary:notice.summary,head:notice.head,delivery:notice.delivery}:{id:deliveryId,status:clean(state.status),summary,head,delivery:'ui-only'});
      outbox.entries=outbox.entries.slice(-32);
    }
    atomic(outboxFile,outbox);
  }
  // Native evidence changes delivery without changing the workflow/UI read signature.
  if(durableNotice){const entry=outbox.entries.find(row=>row.id===durableNotice.id);if(entry&&entry.delivery!==durableNotice.delivery){entry.delivery=durableNotice.delivery;atomic(outboxFile,outbox);}}
  const parent=durable?parentDelivery.projection(state.id):{delivery:'awaiting-user-interaction',parent:null};
  atomic(path.join(dir,state.id+'.json'),{schema:1,id:state.id,context,revision:state.revision||1,
    startingSession:state.startingSession,sessionContainer:state.sessionContainer,batchId:state.batchId,authorizedAt:state.authorizedAt,reportedAt:state.updated,
    phase:clean(state.active?.phase||state.next),action:state.active?.id,
    busy:!!(state.consumer || state.github?.intent || state.status==='interrupted' && !state.idleStop),
    unresolvedChild:unresolvedChild(state),
    checkFailures:(state.lastFailures || []).slice(-4).flatMap(row=>[
      clean('Failed '+row.name+' @ '+row.head.slice(0,10)+' ('+(row.timedOut?'timeout':row.code ?? 'no exit code')+')'),
      ...row.tail.split('\n').slice(-2).filter(Boolean).map(line=>'  '+clean(line))]),
    updated:Date.now()/1000,title:clean(state.brief.task),platform:state.brief.platform,status:clean(state.status),sessions,archived:!!state.cleanup?.finished&&state.cleanup.sessions.every(row=>row.outcome!=='unverified'),summary,...(recovery?{recovery}:{}),notice:outbox.entries.at(-1)||null,...parent});
}
module.exports={unresolvedChild,claim,claims,release,releaseStopped,beginNative,mutation,publish,record,persist:atomic,observeClaudeSubagent};
module.exports.recoverClaudeDeletion = function(root) {
  gate(root,'claude',true).close();
};

// Only an already-authorized, persisted workflow UUID crosses the host boundary.
module.exports.handoff = function handoff(id) {
  if(!UUID.test(id||''))throw Error('Invalid workflow identity');
  const address=process.env.CX_WORKFLOW_HOST_SOCKET;
  if(!address)throw Error('Independent workflow host unavailable');
  return new Promise((resolve,reject)=>{
    const socket=require('node:net').createConnection(address);let data='';
    socket.setTimeout(30000,()=>socket.destroy(Error('Workflow handoff outcome unknown; inspect status before retry')));
    socket.on('connect',()=>socket.end(JSON.stringify({op:'start',id})+'\n'));
    socket.on('data',chunk=>{data+=chunk;if(data.length>16384)socket.destroy(Error('Workflow host response exceeded limit'));});
    socket.on('error',reject);socket.on('end',()=>{try{const response=JSON.parse(data);if(response.error)reject(Object.assign(Error(String(response.error).slice(0,240)),{hostReplied:true}));else resolve(response);}catch(error){reject(error);}});
  });
};
// A queue belongs to the host, so that it outlives this session. The host fixes its project and account.
module.exports.supervision = function supervision(op, args, policy, session, place, text) {
  const address=process.env.CX_WORKFLOW_HOST_SOCKET;
  if(!address)throw Error('A session can only start a queue if CX started it on your computer. Use cx workflows '+op+' there');
  return new Promise((resolve,reject)=>{
    const socket=require('node:net').createConnection(address);let data='';
    socket.setTimeout(1220000,()=>socket.destroy(Error('No answer from the computer. Look at cx-workflow supervision-status before you try again')));
    socket.on('connect',()=>socket.end(JSON.stringify({op,arguments:args,policy,session,place,text})+'\n'));
    socket.on('data',chunk=>{data+=chunk;if(data.length>4*1024*1024)socket.destroy(Error('The answer is too long'));});
    socket.on('error',reject);
    socket.on('end',()=>{try{const response=JSON.parse(data);if(response.error)reject(Error(String(response.error).slice(0,4000)));else resolve(String(response.output));}
      catch{reject(Error('This session was started by an older CX version. Open it again, or use cx workflows '+op+' on your computer'));}});
  });
};
// Call only after cancellation/recovery proved this workflow's native groups stopped.
module.exports.reconcileStarts = function({root,workflowId}) {
  const lock=gate(root);
  try {for(const name of fs.readdirSync(lock.dir).filter(name=>name.endsWith('.starting'))){const file=path.join(lock.dir,name);if(record(file).workflowId===workflowId)fs.unlinkSync(file);}}
  finally {lock.close();}
};
// The host holds a fresh proof open while batch-control owns the scheduler
// lock. Check the exact child and action under the consumer lifetime lock.
module.exports.verifyBatchStop = function(state,name) {
  const file=path.join(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows',state.id,name);
  const proof=record(file);
  if(!UUID.test(state.batchId||'') || proof.batch!==state.batchId || proof.workflow!==state.id ||
     !UUID.test(state.active?.id||'') || proof.action!==state.active.id ||
     !/^cx-\d+-\d+\/[a-f0-9]{32}$/.test(proof.service) || proof.service!==state.sessionContainer)
    throw Error('Batch stop proof does not match the interrupted action');
  const fd=fs.openSync(file,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW);
  try {
    if(require('node:child_process').spawnSync('flock',['-n','-E','75','3'],{stdio:['ignore','ignore','ignore',fd]}).status!==75)
      throw Error('Batch stop proof expired or locking unavailable');
    return true;
  } finally {fs.closeSync(fd);}
};
// A verified restart of the same Docker instance invalidates its former PID namespace.
// The caller must already require explicit recover --reconciled and still reconcile external writes.
module.exports.reconcileRestart = function(state) {
  const base=path.join(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows',state.id);
  const file=path.join(base,'host-restart.json');
  if(!fs.existsSync(file))return false;
  const restart=record(file),current=record(path.join(base,'host-service.json'));
  if(!process.env.CX_WORKFLOW_SERVICE_INSTANCE||restart.instance!==process.env.CX_WORKFLOW_SERVICE_INSTANCE||current.boot!==restart.boot||!restart.restarted)throw Error('Unverified service restart');
  state.consumer=null;state.watcher=null;
  if(state.active)state.active.pid=null;
  fs.rmSync(path.join(base,'consumer.lock'),{force:true});
  // Preserve marker until recovery completes; caller calls acknowledgeRestart after save.
  return true;
};
module.exports.acknowledgeRestart = function(state) {
  const file=path.join(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows',state.id,'host-restart.json');
  if(fs.existsSync(file)){const data=record(file);if(data.instance!==process.env.CX_WORKFLOW_SERVICE_INSTANCE)throw Error('Service identity mismatch');fs.unlinkSync(file);}
};
