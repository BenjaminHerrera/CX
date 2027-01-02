// Stable service owner for one workflow. Restart stays idle pending explicit recovery.
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const {randomUUID} = require('node:crypto');
const {persist,publish}=require('./cx-workflow-sessions.cjs');
const {redact,withShutdownGuard}=require('./cx-workflow');
const {closureReview}=require('./cx-workflow-github.cjs');
const LOG_LIMIT=256*1024;

// Redact whole lines, including secrets split across pipe reads. Discard an
// oversized line through its delimiter instead of storing an unredacted suffix.
function capture(root,stream){
  if(!stream)return;
  const file=path.join(root,'consumer.log');
  let pending='',overflow=false;
  function append(text){
    const fd=fs.openSync(file,fs.constants.O_RDWR|fs.constants.O_CREAT|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK,0o600);
    try{
      const st=fs.fstatSync(fd);
      if(!st.isFile()||st.uid!==process.getuid()||st.nlink!==1)throw Error('Unsafe consumer log');
      fs.fchmodSync(fd,0o600);
      const data=Buffer.from(text).subarray(-LOG_LIMIT);
      let offset=st.size;
      if(offset+data.length>LOG_LIMIT){
        const tail=Buffer.alloc(Math.min(LOG_LIMIT/2,LOG_LIMIT-data.length));
        fs.readSync(fd,tail,0,tail.length,offset-tail.length);
        fs.ftruncateSync(fd,0);
        offset=fs.writeSync(fd,tail);
      }
      fs.writeSync(fd,data,0,data.length,offset);
    }finally{fs.closeSync(fd);}
  }
  function consume(chunk){
    let output='';
    const lines=chunk.split('\n');
    for(const [index,line] of lines.entries()){
      if(!overflow)pending+=line;
      if(pending.length>LOG_LIMIT){pending='';overflow=true;}
      if(index===lines.length-1)break;
      output+=(overflow?'[oversized line omitted]':redact(pending))+'\n';
      pending='';overflow=false;
    }
    if(output)try{append(output);}catch{console.error('Unable to write workflow consumer log');}
  }
  try{append('');}catch{console.error('Unable to initialize workflow consumer log');}
  stream.setEncoding('utf8');
  stream.on('data',consume);
  stream.on('end',()=>{if(pending||overflow)consume('\n');});
  stream.on('error',()=>console.error('Unable to read workflow consumer output'));
}
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
function runnableAfterRecovery(state){
  const intent=state.github?.intent;
  const uncertain=intent&&!(intent.kind==='merge'&&intent.request);
  return ['ready','waiting'].includes(state.status)&&!state.active&&!state.watcher&&!uncertain&&!state.requestedControl&&!state.cancelRequested;
}
function startService({root,id,instance,spawnChild=spawn,runtime='/usr/local/bin/cx-workflow'}) {
  process.umask(0o077);
  const address=path.join(root,'host-control.sock');
  const marker=path.join(root,'host-service.json'),boot=randomUUID();
  const restarted=fs.existsSync(marker);
  const previous=restarted?JSON.parse(fs.readFileSync(marker,'utf8')):null;
  if(restarted&&(!previous||typeof previous!=='object'||Array.isArray(previous)||previous.instance!==instance))throw Error('Service instance mismatch');
  const terminal=status=>['completed','cancelled','failed'].includes(status);
  let state,prior;
  if(restarted){
    state=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
    if(state.id!==id||!state.brief)throw Error('Invalid persisted workflow state');
    const recordedStop=state.status==='needs-recovery'&&(terminal(state.serviceRestart?.previousStatus)||state.serviceRestart?.previousStatus==='paused');
    if(recordedStop&&(typeof previous.boot!=='string'||!previous.boot.trim()||state.serviceRestart.boot!==previous.boot))throw Error('Stopped restart provenance is unverified; reconcile artifacts before retry');
    prior=recordedStop?state.serviceRestart.previousStatus:state.status;
    // Migrate a legacy pause before normalizing status, including a single verified
    // older boot. Carry it in the same state save so later boots cannot erase it.
    if(prior==='paused'&&!state.cancelRequested){
      if(state.requestedControl!=null&&state.requestedControl!=='pause')throw Error('Paused workflow control is inconsistent; reconcile artifacts before retry');
      state.requestedControl='pause';
    }
  }
  const metadata={schema:1,instance,boot,restarted,listenerReady:false,consumerStarted:false};
  const update=values=>{Object.assign(metadata,values);persist(marker,metadata);};
  update({});
  if(restarted){
    persist(path.join(root,'host-restart.json'),{schema:1,instance,boot,restarted});
    // Preserve a verified stopped outcome across repeated same-instance boots.
    state.serviceRestart={boot,previousStatus:prior};
    state.status=terminal(prior)?prior:'needs-recovery';
    state.saves=(state.saves||0)+1;  // See save() in cx-workflow.
    persist(path.join(root,'state.json'),state);publish(state);
  }
  let child=null;
  async function run(request){
    const afterRecovery=request==='after-recovery';
    const state=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
    const fresh=request==='resume-fresh-checks';
    if(fresh && (child || !['paused','waiting-for-user'].includes(state.status)))
      throw Error('Pause the workflow before requesting fresh checks');
    if(child){
      if(!afterRecovery)fs.rmSync(path.join(root,'hold.json'),{force:true});  // It goes on, so a pause that waits for the end of the step is over.
      if(!afterRecovery&&metadata.consumerStarted&&state.consumer===child.pid&&child.exitCode===null&&child.signalCode===null)
        return {alreadyRunning:true,status:state.status};
      throw Error('Workflow consumer ownership transition in progress');
    }
    if(afterRecovery&&!runnableAfterRecovery(state))
      return {consumerStarted:false,status:state.status};
    const closure=request==='resume' && !state.consumer && !state.consumerIdentity && !state.watcher && closureReview(state);
    if((!closure && !['ready','waiting','paused','waiting-for-user'].includes(state.status))||fs.existsSync(path.join(root,'host-restart.json')))throw Error('Explicit recovery required before dispatch');
    const operation=closure || ['paused','waiting-for-user'].includes(state.status)?'resume':'run';
    const launch=randomUUID();
    const current=spawnChild(process.execPath,[runtime,operation,id,...(fresh?['--fresh-checks']:[])],{stdio:['ignore','pipe','pipe'],env:{...process.env,CX_WORKFLOW_SHUTDOWN_ID:launch}});
    capture(root,current.stdout);capture(root,current.stderr);
    child=current;let exited=false,confirmed=false;
    async function stopped(code,signal){
      if(child!==current||exited)return;
      exited=true;
      try{
        update({consumerStarted:false,consumerPid:null});
        await withShutdownGuard(root,()=>{
          child=null;
          const lock=path.join(root,'consumer.lock');
          if(fs.existsSync(lock)){
            if(fs.readFileSync(lock,'utf8').trim()!==String(current.pid))return;
            fs.unlinkSync(lock);
          }
          const file=path.join(root,'state.json'),saved=JSON.parse(fs.readFileSync(file,'utf8'));
          if(saved.id!==id||terminal(saved.status)||['blocked','needs-recovery'].includes(saved.status))return;
          if(['paused','waiting-for-user'].includes(saved.status)&&!saved.active&&!saved.consumer&&!saved.watcher)return;
          // A control or recovery may have finished while cleanup waited.
          if(confirmed&&!saved.consumer&&['ready','waiting','paused'].includes(saved.status))return;
          if(saved.consumer&&saved.consumer!==current.pid)return;
          const reason=signal?'signal '+signal:'exit code '+code;
          if(saved.status==='paused'&&!saved.cancelRequested)saved.requestedControl='pause';
          saved.status='needs-recovery';saved.error='Workflow consumer exited unexpectedly ('+reason+')';
          saved.consumer=null;delete saved.consumerIdentity;saved.updated=new Date().toISOString();
          saved.saves=(saved.saves||0)+1;
          persist(file,saved);
          fs.appendFileSync(path.join(root,'events.jsonl'),JSON.stringify({at:saved.updated,kind:'consumer-exited',pid:current.pid,code,signal})+'\n',{mode:0o600});
          publish(saved);
        },launch);
      }catch{console.error('Unable to record workflow consumer exit; inspect recovery.lock and reconcile');}
      finally{if(child===current)child=null;}
    }
    current.once('error',error=>stopped(error.code||'unknown',null));
    current.once('exit',stopped);
    update({consumerStarted:false,consumerPid:null,startupError:null});
    const deadline=Date.now()+5000;
    while(Date.now()<deadline){
      try {
        const observed=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
        const locked=fs.readFileSync(path.join(root,'consumer.lock'),'utf8').trim();
        if(Number.isSafeInteger(current.pid)&&current.pid>1&&observed.consumer===current.pid&&locked===String(current.pid)){
          confirmed=true;update({consumerStarted:true,consumerPid:current.pid});
          return {accepted:true,consumerStarted:true,pid:current.pid,instance,boot};
        }
      }catch(error){if(!['ENOENT'].includes(error.code))throw error;}
      if(exited)throw Error('Workflow consumer exited before ownership confirmation; inspect status before retry');
      await new Promise(resolve=>setTimeout(resolve,20));
    }
    throw Error('Workflow consumer ownership unconfirmed; inspect status before retry');
  }
  if(fs.existsSync(address))fs.unlinkSync(address);
  const server=net.createServer({allowHalfOpen:true},socket=>{
    let data='';socket.setTimeout(15000,()=>socket.destroy());
    socket.on('data',chunk=>{data+=chunk;if(data.length>4096)socket.destroy();});
    socket.on('end',async()=>{let result;try{const req=JSON.parse(data);if(!['resume','resume-fresh-checks','after-recovery'].includes(req.op)||req.instance!==instance)throw Error('Invalid service request');result=await run(req.op);}catch(error){result={error:error.message};}socket.end(JSON.stringify(result)+'\n');});
  });
  // Cancellation can also be requested after a paused consumer has gone.
  // Keep checking while a separate parent receiver drains its durable queue.
  function exitIfIdle(){
    if(child||!server.listening)return;
    const exists=name=>fs.existsSync(path.join(root,name));
    const read=file=>JSON.parse(fs.readFileSync(file,'utf8'));
    try{
      const saved=read(path.join(root,'state.json'));
      if(saved.id!==id||!terminal(saved.status)||saved.active||saved.consumer||saved.watcher||saved.github?.intent)return;
      if(['consumer.lock','recovery.lock','parent-run.lock','parent-notices.lock'].some(exists))return;
      if(exists('parent-control.lock')||exists('parent-notices-error.json'))return;
      const parent=exists('parent.json')?read(path.join(root,'parent.json')):null;
      if(parent?.intent||parent?.receiver)return;
      const ledger=exists('parent-notices.json')?read(path.join(root,'parent-notices.json')):null;
      if((parent&&!ledger)||ledger?.error||ledger?.pending.some(row=>parent||row.delivery!=='ui-only'))return;
      const dir=process.env.CX_WORKFLOW_PROJECTION_DIR;
      if(dir){
        const outbox=path.join(dir,id+'.outbox.json');
        // Older projection entries can predate their native receipts.
        const delivered=new Set([...(ledger?.received||[]),...(ledger?.observed||[])].map(row=>row.id));
        if(fs.existsSync(outbox)&&read(outbox).entries.some(row=>row.delivery==='pending'&&!delivered.has(row.id)))return;
      }
      fs.appendFileSync(path.join(root,'events.jsonl'),JSON.stringify({at:new Date().toISOString(),kind:'service-exited',status:saved.status,boot})+'\n',{mode:0o600});
      server.close();
    }catch{ /* Missing or unreadable evidence is never proof of idleness. */ }
  }
  const idleTimer=setInterval(exitIfIdle,1000);
  idleTimer.unref();
  server.once('close',()=>clearInterval(idleTimer));
  let readyResolve;
  const ready=new Promise(resolve=>{readyResolve=resolve;});
  server.listen(address,async()=>{
    fs.chmodSync(address,0o600);update({listenerReady:true});
    if(!restarted){try{await run();}catch(error){update({startupError:error.message});}}
    readyResolve({...metadata});
  });
  return {server,ready,exitIfIdle,pause(){return spawnChild(process.execPath,[runtime,'pause',id],{stdio:'ignore'});}};
}
function request(address,instance,op='resume') {
  return new Promise((resolve,reject)=>{
    let data='';const socket=net.createConnection(address);
    socket.setTimeout(10000,()=>socket.destroy(Error('Service dispatch outcome unknown')));
    socket.on('connect',()=>socket.end(JSON.stringify({op,instance})+'\n'));
    socket.on('data',chunk=>{data+=chunk;if(data.length>16384)socket.destroy(Error('Response too large'));});
    socket.on('error',reject);socket.on('end',()=>{try{resolve(JSON.parse(data));}catch(error){reject(error);}});
  });
}
async function main(){
  const resume=['--resume','--resume-fresh-checks','--after-recovery'].includes(process.argv[2]),id=process.argv[resume?3:2];
  if(!UUID.test(id||''))throw Error('Invalid workflow ID');
  const root=path.join(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows',id),instance=process.env.CX_WORKFLOW_SERVICE_INSTANCE;
  if(resume){const response=await request(path.join(root,'host-control.sock'),instance,process.argv[2].slice(2));if(response.error)throw Error(response.error);console.log(JSON.stringify(response));return;}
  const service=startService({root,id,instance});
  for(const signal of ['SIGINT','SIGTERM'])process.on(signal,()=>{
    const pause=service.pause();pause.on('exit',()=>setTimeout(()=>process.exit(0),2000));
    setTimeout(()=>process.exit(1),5000).unref();
  });
}
module.exports={startService,request,runnableAfterRecovery};
if(require.main===module)main().catch(error=>{console.error('cx-workflow: '+redact(error.message));process.exitCode=1;});
