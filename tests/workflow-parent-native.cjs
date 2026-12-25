// Fixtures must never appear in the Sessions list of the CX session running this suite.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT;
// Actual Codex TUI/queue against a disposable loopback provider; no live account.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {spawn,spawnSync}=require('node:child_process'),{randomUUID}=require('node:crypto');
const parent=require('../container/cx-workflow-parent.cjs'),runtime=require('../container/cx-workflow'),{connect}=require('../container/cx-workflow-parent-rpc.cjs');
if(process.env.CX_NATIVE_WORKFLOW!=='1'){console.log('SKIP native parent delivery: set CX_NATIVE_WORKFLOW=1 for disposable Codex loopback fixture.');process.exit(0);}
function executable(name){for(const dir of (process.env.PATH||'').split(path.delimiter)){const file=path.resolve(dir,name);try{fs.accessSync(file,fs.constants.X_OK);if(fs.statSync(file).isFile())return file;}catch{}}throw Error('Required native fixture executable missing from trusted PATH: '+name);}
const python=executable('python3'),codex=executable('codex');
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(test,label,ms=20000){const start=Date.now();while(Date.now()-start<ms){const value=await test();if(value)return value;await delay(50);}throw Error('Bounded native fixture wait: '+label);}
const ptyCode=String.raw`#!/usr/bin/env python3
"""Disposable native TUI bridge; does not retain terminal contents."""
import os, pty, select, signal, sys, json, time, struct, fcntl, termios

child, master = pty.fork()
if child == 0:
    os.execvpe(sys.argv[1], sys.argv[1:], os.environ)
print(json.dumps({'kind':'native-pid','pid':child}), flush=True)
fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 160, 0, 0))
stopped = False
def stop(*_):
    global stopped
    stopped = True
signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
try:
    while not stopped:
        readable, _, _ = select.select([master, sys.stdin], [], [], .1)
        if master in readable:
            try: data = os.read(master, 65536)
            except OSError: break
            if not data: break
            # Respond only to the terminal's native cursor query, not a prompt.
            if b'\x1b[6n' in data: os.write(master,b'\x1b[1;1R')
            # Raw terminal output is deliberately discarded. Only byte counts.
            print(json.dumps({'kind':'terminal-bytes','count':len(data),'hints':[w.decode() for w in [b'error',b'failed',b'reconnecting',b'connection',b'unknown',b'invalid',b'trust',b'press enter',b'cursor',b'position',b'timeout',b'protocol',b'resume',b'file',b'directory',b'thread',b'persist',b'rollout',b'connect',b'parse',b'parameter',b'model',b'config',b'auth',b'http',b'found'] if w in data.lower()]}),flush=True)
        if sys.stdin in readable:
            data=os.read(sys.stdin.fileno(),65536)
            if not data: break
            os.write(master,data)
finally:
    try: os.killpg(child,signal.SIGTERM)
    except ProcessLookupError: pass
    for _ in range(10):
        result,status=os.waitpid(child,os.WNOHANG)
        if result: break
        time.sleep(.05)
    else:
        try: os.killpg(child,signal.SIGKILL)
        except ProcessLookupError: pass
        os.waitpid(child,0)
    os.close(master)
`;
function reply(res,text){const id='resp_'+randomUUID(),item={id:'msg_'+randomUUID(),type:'message',role:'assistant',status:'completed',content:[{type:'output_text',text,annotations:[]}]};res.writeHead(200,{'Content-Type':'text/event-stream'});for(const event of [{type:'response.created',response:{id,object:'response',status:'in_progress',output:[]}},{type:'response.output_item.added',output_index:0,item:{...item,status:'in_progress',content:[]}},{type:'response.content_part.added',item_id:item.id,output_index:0,content_index:0,part:{type:'output_text',text:'',annotations:[]}},{type:'response.output_text.delta',item_id:item.id,output_index:0,content_index:0,delta:text},{type:'response.output_item.done',output_index:0,item},{type:'response.completed',response:{id,object:'response',status:'completed',output:[item],usage:{input_tokens:10,output_tokens:10,total_tokens:20}}}])res.write('data: '+JSON.stringify(event)+'\n\n');res.end();}
function replyTool(res,tool,command,options={}){const id='resp_'+randomUUID(),item={id:'fc_'+randomUUID(),type:'function_call',call_id:'call_'+randomUUID(),name:tool.name,namespace:tool.namespace,arguments:JSON.stringify({...options,...(tool.name==='exec_command'?{cmd:command}:{command})}),status:'completed'};res.writeHead(200,{'Content-Type':'text/event-stream'});for(const event of [{type:'response.created',response:{id,object:'response',status:'in_progress',output:[]}},{type:'response.output_item.added',output_index:0,item:{...item,arguments:'',status:'in_progress'}},{type:'response.function_call_arguments.delta',item_id:item.id,output_index:0,delta:item.arguments},{type:'response.output_item.done',output_index:0,item},{type:'response.completed',response:{id,object:'response',status:'completed',output:[item]}}])res.write('data: '+JSON.stringify(event)+'\n\n');res.end();return item.call_id;}
async function main(){
 const saved={...process.env},dir=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-parent-native-')),marker=randomUUID(),children=[],requests=[];let observer,server,running,releaseOrigin,releaseOwner,ownerGate=false,statusDispatched=false,statusSeen=false,statusMetadata=[];const controller=new AbortController();
 const home=path.join(dir,'home'),storage=path.join(dir,'workflows'),id=randomUUID(),work=path.join(dir,'work');for(const name of [home,storage,work,path.join(dir,'tmp'),path.join(storage,id)])fs.mkdirSync(name,{recursive:true,mode:0o700});
 const env={PATH:[...new Set([path.dirname(codex),path.dirname(python),path.dirname(process.execPath),'/usr/bin','/bin'])].join(path.delimiter),HOME:home,CODEX_HOME:path.join(home,'codex'),TMPDIR:path.join(dir,'tmp'),TERM:'xterm-256color',LANG:'C.UTF-8',CX_WORKFLOW_HOME:storage,CX_AGENT:'codex',CX_ACCOUNT:'disposable-parent',CX_AUTH_MODE:'fixture',CX_FIXTURE_KEY:'fixture-only',CX_PARENT_NATIVE_TEST:marker,DISABLE_AUTOUPDATER:'1',DISABLE_UPDATES:'1'};
 const diagnostics=[];const child=argv=>{const p=spawn(argv[0],argv.slice(1),{cwd:work,env,detached:true,stdio:['pipe','pipe','pipe']});children.push(p);p.stdout.on('data',chunk=>{if(argv[0]===python)try{diagnostics.push(...chunk.toString().trim().split('\n').map(JSON.parse));if(diagnostics.length>30)diagnostics.splice(0,diagnostics.length-30);}catch{}});p.stderr.on('data',()=>{});p.on('error',error=>diagnostics.push({error:error.code}));return p;};
 fs.mkdirSync(env.CODEX_HOME,{mode:0o700});
 let nativeError;
 try{
  for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,env);
  assert.equal(spawnSync(codex,['--version'],{env,encoding:'utf8'}).status,0);assert.equal(spawnSync(python,['-c','import pty'],{env}).status,0);
  server=http.createServer(async(req,res)=>{try{assert(req.url.includes('responses'));assert.equal(req.headers.authorization,'Bearer fixture-only');let chunks=[],bytes=0;for await(const chunk of req){bytes+=chunk.length;assert(bytes<=2*1024*1024);chunks.push(chunk);}const body=JSON.parse(Buffer.concat(chunks));const input=JSON.stringify(body.input),last=(body.input||[]).filter(item=>item.role==='user').at(-1);requests.push({origin:input.includes('CX_ACTIVE_ORIGIN'),notice:JSON.stringify(last||{}).includes('CX_WORKFLOW_NOTICE'),profile:input.includes('PARENT_SELECTED_PROFILE'),body:JSON.stringify(last||{})});assert(requests.length<=10);
   if(input.includes('CX_ACTIVE_ORIGIN')&&!input.includes('CX_WORKFLOW_NOTICE')&&requests.length===1)await new Promise(resolve=>{releaseOrigin=resolve;});if(JSON.stringify(last||{}).includes('CX_LATER_OWNER_TURN')&&!ownerGate){ownerGate=true;await new Promise(resolve=>{releaseOwner=resolve;});}if(statusDispatched){if(input.includes('registration'))statusSeen=true;const outputs=(body.input||[]).filter(x=>String(x.type).includes('output'));statusMetadata.push({kinds:outputs.map(x=>x.type),flags:['denied','sandbox','not permitted','bwrap','not found','cannot find','ENOENT','undefined','not defined','unknown tool','unexpected','exit code 1','exit code 127'].filter(x=>JSON.stringify(outputs).toLowerCase().includes(x.toLowerCase()))});}
   if(JSON.stringify(last||{}).includes('CX_WORKFLOW_NOTICE')&&!statusDispatched){const tools=(body.tools||[]).flatMap(t=>t.tools?t.tools.map(tool=>({...tool,namespace:t.name})):[t]),tool=tools.find(t=>['exec_command','shell_command'].includes(t.name));if(tool){statusDispatched=true;const quote=value=>"'"+value.replace(/'/g,"'\"'\"'")+"'";replyTool(res,tool,'CX_WORKFLOW_HOME='+quote(storage)+' '+quote(process.execPath)+' '+quote(require.resolve('../container/cx-workflow'))+' parent status '+id);return;}}
   reply(res,JSON.stringify(last||{}).includes('CX_WORKFLOW_NOTICE')?'NOTICE_RECEIVED':'PARENT_ORIGIN_COMPLETE');
  }catch(error){nativeError=error;res.destroy();}});
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));fs.writeFileSync(path.join(env.CODEX_HOME,'config.toml'),`model_provider="fixture"\nmodel="fixture"\nsandbox_mode="read-only"\napproval_policy="never"\ndeveloper_instructions="PARENT_SELECTED_PROFILE"\n[model_providers.fixture]\nname="Disposable parent"\nbase_url="http://127.0.0.1:${server.address().port}/v1"\nenv_key="CX_FIXTURE_KEY"\nwire_api="responses"\nsupports_websockets=false\n[projects.${JSON.stringify(work)}]\ntrust_level="trusted"\n`);
  const socket=path.join(dir,'server.sock'),url='unix://'+socket;child([codex,'app-server','--listen',url]);await until(()=>fs.existsSync(socket),'owned native socket');observer=await connect(socket);
  const started=await observer.call('thread/start',{cwd:work,model:'fixture',modelProvider:'fixture',approvalPolicy:'never',sandbox:'read-only'}),thread=started.thread.id;await observer.call('turn/start',{threadId:thread,input:[{type:'text',text:'CX_ACTIVE_ORIGIN'}]});child([python,'-c',ptyCode,codex,'--remote',url,'--no-alt-screen','resume',thread]);
  let lastTurns;try{await until(async()=>{if(releaseOrigin)return releaseOrigin;try{const page=await observer.call('thread/turns/list',{threadId:thread,limit:1,itemsView:'notLoaded'});lastTurns=page.data.map(t=>({id:t.id,status:t.status,error:t.error?.message?.slice(0,160)}));}catch(error){lastTurns=[{rpc:error.message}];}return releaseOrigin;},'actual active native origin request');}catch(error){console.error(JSON.stringify({nativeTerminalMetadata:diagnostics,turns:lastTurns,requests:requests.length,children:children.map(p=>({code:p.exitCode,signal:p.signalCode})),simulatorError:nativeError?.message}));throw error;}const state={id,revision:1,identity:runtime.captureIdentity('codex'),brief:{platform:'codex',task:'Native parent source fixture'},status:'waiting',decisions:'',sessions:[]};const file=path.join(storage,id,'state.json');parent.atomic(file,state);
  const reg=await parent.register(state,{schema:1,mode:'codex-unix-idle',endpoint:url,threadId:thread,idleParentOnly:true},runtime.captureIdentity,{authorize:true});
  running=parent.run(id,{read:()=>parent.record(file),captureIdentity:runtime.captureIdentity,execute:runtime.execute,signal:controller.signal});
  const before=requests.length;await delay(500);assert.equal(requests.length,before,'Active origin cannot be steered or queued early');assert.equal(parent.record(path.join(storage,id,'parent.json')).intent,null);releaseOrigin();await until(async()=>{const rows=await parent.headers(observer,thread,{latestOnly:true});return rows[0]?.status==='completed';},'origin completed');const owner=await observer.call('turn/start',{threadId:thread,input:[{type:'text',text:'CX_LATER_OWNER_TURN'}]});await until(()=>releaseOwner,'later owner request');state.status='completed';state.decisions='Complete bounded body including native source evidence';parent.atomic(file,state);await delay(1000);const quiet=requests.length;await delay(1000);assert.equal(requests.length,quiet,'Quiet wait after native ancillary initialization makes zero model requests');assert.equal(parent.record(path.join(storage,id,'parent.json')).intent,null);releaseOwner();
  let deadline;try{await Promise.race([running,new Promise((_,reject)=>{deadline=setTimeout(()=>reject(Error('Native source receiver exceeded30s')),30000);})]);}finally{clearTimeout(deadline);}running=null;
  const received=parent.record(path.join(storage,id,'parent.json')),ledger=parent.record(path.join(storage,id,'parent-notices.json'));assert.equal(received.status,'received');assert.equal(received.lastReceipt.threadId,thread);assert.equal(received.lastReceipt.boundary,owner.turn.id);assert.notEqual(received.lastReceipt.turnId,reg.target.originTurnId);assert.equal(received.lastReceipt.matched,true);assert.equal(ledger.pending.length,0);assert.equal(ledger.received.length,1);assert(requests.some(row=>row.notice));assert(requests[0].profile,'Selected parent developer instructions retained');assert(!fs.existsSync(path.join(env.CODEX_HOME,'cx-workflow-owned')),'Parent history never receives workflow participant claims');assert(!nativeError,nativeError?.message);
  if(statusDispatched&&!statusSeen){assert(statusMetadata.some(row=>row.flags.includes('bwrap')),'Status action must return evidence or the known native sandbox barrier');console.log('SKIP parent status action: native bwrap sandbox unavailable; selected read-only policy preserved without bypass.');}
  console.log('PASS actual Codex remote TUI: active-origin and later-owner-turn waiting, zero quiet model requests, stable profile, full notice first-input digest and distinct native receipt; parent history unclaimed; safe status action '+(statusSeen?'passed':'unavailable under selected native policy')+'.');
  console.log(JSON.stringify({fixture:'codex-parent-source',threadId:thread,originTurnId:reg.target.originTurnId,boundary:received.lastReceipt.boundary,receivedTurnId:received.lastReceipt.turnId,itemId:received.lastReceipt.itemId,bodyDigest:received.lastReceipt.bodyDigest,quietExtraModelRequests:0,parentClaimed:false,statusAction:statusSeen?'received':'native-sandbox-unavailable'}));
 }finally{
  releaseOrigin?.();releaseOwner?.();controller.abort();if(running)await running.catch(()=>{});observer?.close();
  // Exact random fixture marker only, including PTY descendants and native helpers.
  const marked=pid=>{try{return fs.readFileSync('/proc/'+pid+'/environ').toString().split('\0').includes('CX_PARENT_NATIVE_TEST='+marker);}catch{return false;}};
  const owned=fs.readdirSync('/proc').filter(name=>/^\d+$/.test(name)&&marked(name));for(const pid of owned)try{process.kill(Number(pid),'SIGTERM');}catch{}await delay(500);for(const pid of owned)if(marked(pid))try{process.kill(Number(pid),'SIGKILL');}catch{}
  await Promise.all(children.map(p=>p.exitCode!==null||p.signalCode!==null?null:new Promise(resolve=>p.once('close',resolve))));await delay(100);assert(!owned.some(marked),'No owned runnable fixture process survives cleanup');if(server){server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
  for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,saved);fs.rmSync(dir,{recursive:true,force:true});
 }
}
module.exports={ptyCode,reply,replyTool,executable};
if(require.main===module)main().then(()=>require('./workflow-parent-current-native.cjs').main()).catch(error=>{console.error(error);process.exitCode=1;});
