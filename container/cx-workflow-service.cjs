// Stable service owner for one workflow. Restart stays idle pending explicit recovery.
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const {randomUUID} = require('node:crypto');
const {persist}=require('./cx-workflow-sessions.cjs');
const UUID=/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
function startService({root,id,instance,spawnChild=spawn,runtime='/usr/local/bin/cx-workflow'}) {
  process.umask(0o077);
  const address=path.join(root,'host-control.sock');
  const marker=path.join(root,'host-service.json'),boot=randomUUID();
  const restarted=fs.existsSync(marker);
  if(restarted&&JSON.parse(fs.readFileSync(marker,'utf8')).instance!==instance)throw Error('Service instance mismatch');
  const metadata={schema:1,instance,boot,restarted};
  persist(marker,metadata);
  if(restarted)persist(path.join(root,'host-restart.json'),metadata);
  let child=null;
  function run(){
    if(child)throw Error('Workflow consumer already running');
    const state=JSON.parse(fs.readFileSync(path.join(root,'state.json'),'utf8'));
    if(!['ready','waiting','paused','waiting-for-user'].includes(state.status)||fs.existsSync(path.join(root,'host-restart.json')))throw Error('Explicit recovery required before dispatch');
    const operation=['paused','waiting-for-user'].includes(state.status)?'resume':'run';
    child=spawnChild(process.execPath,[runtime,operation,id],{stdio:'ignore',env:process.env});
    child.on('error',()=>{child=null;});child.on('exit',()=>{child=null;});
    return {accepted:true,pid:child.pid,instance,boot};
  }
  if(fs.existsSync(address))fs.unlinkSync(address);
  const server=net.createServer(socket=>{
    let data='';socket.setTimeout(5000,()=>socket.destroy());
    socket.on('data',chunk=>{data+=chunk;if(data.length>4096)socket.destroy();});
    socket.on('end',()=>{let result;try{const req=JSON.parse(data);if(req.op!=='resume'||req.instance!==instance)throw Error('Invalid service request');result=run();}catch(error){result={error:error.message};}socket.end(JSON.stringify(result)+'\n');});
  });
  server.listen(address,()=>{fs.chmodSync(address,0o600);if(!restarted)run();});
  return {server,pause(){return spawnChild(process.execPath,[runtime,'pause',id],{stdio:'ignore'});}};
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
