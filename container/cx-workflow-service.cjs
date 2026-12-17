// Stable service owner for one workflow. Restart stays idle pending explicit recovery.
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const {randomUUID} = require('node:crypto');
const {persist,publish}=require('./cx-workflow-sessions.cjs');
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
function startService({root,id,instance,spawnChild=spawn,runtime='/usr/local/bin/cx-workflow'}) {
  process.umask(0o077);
  const address=path.join(root,'host-control.sock');
  const marker=path.join(root,'host-service.json'),boot=randomUUID();
  const restarted=fs.existsSync(marker);
  const previous=restarted?JSON.parse(fs.readFileSync(marker,'utf8')):null;
  if(restarted&&(!previous||typeof previous!=='object'||Array.isArray(previous)||previous.instance!==instance))throw Error('Service instance mismatch');
  const terminal=status=>['completed','cancelled'].includes(status);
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
    persist(path.join(root,'state.json'),state);publish(state);
  }
  let child=null;
  async function run(){
    if(child)throw Error('Workflow consumer already running');
    const state=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
    if(!['ready','waiting','paused','waiting-for-user'].includes(state.status)||fs.existsSync(path.join(root,'host-restart.json')))throw Error('Explicit recovery required before dispatch');
    const operation=['paused','waiting-for-user'].includes(state.status)?'resume':'run';
    const current=spawnChild(process.execPath,[runtime,operation,id],{stdio:'ignore',env:process.env});
    child=current;let exited=false;
    current.on('error',()=>{exited=true;if(child===current)child=null;});
    current.on('exit',()=>{exited=true;if(child===current)child=null;});
    update({consumerStarted:false,consumerPid:null,startupError:null});
    const deadline=Date.now()+5000;
    while(Date.now()<deadline){
      try {
        const observed=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
        const locked=fs.readFileSync(path.join(root,'consumer.lock'),'utf8').trim();
        if(Number.isSafeInteger(current.pid)&&current.pid>1&&observed.consumer===current.pid&&locked===String(current.pid)){
          update({consumerStarted:true,consumerPid:current.pid});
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
    socket.on('end',async()=>{let result;try{const req=JSON.parse(data);if(req.op!=='resume'||req.instance!==instance)throw Error('Invalid service request');result=await run();}catch(error){result={error:error.message};}socket.end(JSON.stringify(result)+'\n');});
  });
  let readyResolve;
  const ready=new Promise(resolve=>{readyResolve=resolve;});
  server.listen(address,async()=>{
    fs.chmodSync(address,0o600);update({listenerReady:true});
    if(!restarted){try{await run();}catch(error){update({startupError:error.message});}}
    readyResolve({...metadata});
  });
  return {server,ready,pause(){return spawnChild(process.execPath,[runtime,'pause',id],{stdio:'ignore'});}};
}
function request(address,instance) {
  return new Promise((resolve,reject)=>{
    let data='';const socket=net.createConnection(address);
    socket.setTimeout(10000,()=>socket.destroy(Error('Service dispatch outcome unknown')));
    socket.on('connect',()=>socket.end(JSON.stringify({op:'resume',instance})+'\n'));
    socket.on('data',chunk=>{data+=chunk;if(data.length>16384)socket.destroy(Error('Response too large'));});
    socket.on('error',reject);socket.on('end',()=>{try{resolve(JSON.parse(data));}catch(error){reject(error);}});
  });
}
async function main(){
  const resume=process.argv[2]==='--resume',id=process.argv[resume?3:2];
  if(!UUID.test(id||''))throw Error('Invalid workflow ID');
  const root=path.join(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows',id),instance=process.env.CX_WORKFLOW_SERVICE_INSTANCE;
  if(resume){const response=await request(path.join(root,'host-control.sock'),instance);console.log(JSON.stringify(response));if(response.error)process.exitCode=1;return;}
  const service=startService({root,id,instance});
  for(const signal of ['SIGINT','SIGTERM'])process.on(signal,()=>{
    const pause=service.pause();pause.on('exit',()=>setTimeout(()=>process.exit(0),2000));
    setTimeout(()=>process.exit(1),5000).unref();
  });
}
module.exports={startService,request};
if(require.main===module)main().catch(()=>{process.exitCode=1;});
