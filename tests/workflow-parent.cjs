// Synthetic local native transport only. No provider, credentials or real parent.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),os=require('node:os'),http=require('node:http');
const {randomUUID,createHash}=require('node:crypto');
const {spawn,spawnSync}=require('node:child_process');
const parent=require('../container/cx-workflow-parent.cjs'),runtime=require('../container/cx-workflow');
function executable(name){for(const dir of (process.env.PATH||'').split(path.delimiter)){const file=path.resolve(dir,name);try{fs.accessSync(file,fs.constants.X_OK);if(fs.statSync(file).isFile())return file;}catch{}}throw Error('Required test executable missing from trusted PATH: '+name);}
const python=executable('python3');
let passed=0;
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function until(test,label){for(let n=0;n<100;n++){if(await test())return;await delay(30);}throw Error('Bounded fixture wait: '+label);}
async function test(name,fn){await fn();console.log('PASS '+name);passed++;}
function wire(socket,row){const data=Buffer.from(JSON.stringify(row));let head;if(data.length<126)head=Buffer.from([129,data.length]);else{head=Buffer.alloc(4);head[0]=129;head[1]=126;head.writeUInt16BE(data.length,2);}socket.write(Buffer.concat([head,data]));}
async function fixture(batch=false){
 const saved={...process.env},dir=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-parent-')),home=path.join(dir,'home'),storage=path.join(dir,'workflows'),id=randomUUID(),thread=randomUUID(),origin=randomUUID();
 const stateDir=batch?path.join(storage,"batches",id):path.join(storage,id);
 for(const name of [home,storage,stateDir,path.join(dir,'bin')])fs.mkdirSync(name,{recursive:true,mode:0o700});
 const executable=path.join(dir,'bin','codex');fs.writeFileSync(executable,'#!'+process.execPath+'\n'+`const fs=require('node:fs'),path=require('node:path');const args=process.argv.slice(2),dir=process.env.PARENT_TEST_DIR;if(args[0]==='--version'){console.log('codex-cli fixture');process.exit(0);}if(args.includes('--help')){console.log('--json resume --thread --message --remote');process.exit(0);}if(!args.includes('queue'))process.exit(71);fs.appendFileSync(path.join(dir,'queue.jsonl'),JSON.stringify({id:require('node:crypto').randomUUID(),argv:args,body:args[args.indexOf('--message')+1],thread:args[args.indexOf('--thread')+1]})+'\\n');console.log('Queued fixture');\n`,{mode:0o700});
 fs.appendFileSync(executable,`if(fs.existsSync(path.join(dir,'queue-descendant'))){const child=require('node:child_process').spawn(process.execPath,['-e','process.on("SIGTERM",()=>{});require("node:fs").writeFileSync(require("node:path").join(process.env.PARENT_TEST_DIR,"descendant.json"),JSON.stringify({pid:process.pid}));setTimeout(()=>process.exit(),10000);setInterval(()=>{},1000)'],{stdio:'ignore'});child.unref();setInterval(()=>{if(fs.existsSync(path.join(dir,'descendant.json')))process.exit(0);},10);}else if(fs.existsSync(path.join(dir,'queue-hold'))){fs.writeFileSync(path.join(dir,'queue-effect'),'done');const end=Date.now()+10000,t=setInterval(()=>{if(!fs.existsSync(path.join(dir,'queue-hold'))||Date.now()>end)clearInterval(t);},25);}\n`);
 assert.equal(spawnSync(executable,['--version'],{encoding:'utf8'}).status,0,'Fake executable must work; never fall back to real native');
 for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,{PATH:path.dirname(executable)+':'+path.dirname(process.execPath)+':/usr/bin:/bin',HOME:home,CODEX_HOME:home,CX_WORKFLOW_HOME:storage,CX_AGENT:'codex',CX_ACCOUNT:'fixture',CX_AUTH_MODE:'fixture',PARENT_TEST_DIR:dir});
 const state={id,revision:1,brief:{platform:'codex',task:'Fixture'},identity:runtime.captureIdentity('codex'),status:'waiting',decisions:'',sessions:[]};const file=path.join(stateDir,'state.json');parent.atomic(file,state);
 const world={turns:[{id:origin,status:'inProgress'}],corrupt:false,missing:false,calls:[]};const sockets=new Set();const server=http.createServer();
 server.on('upgrade',(request,socket)=>{
  sockets.add(socket);socket.on('close',()=>sockets.delete(socket));socket.on('error',()=>{});const accept=createHash('sha1').update(request.headers['sec-websocket-key']+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');socket.write('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: '+accept+'\r\n\r\n');let buffer=Buffer.alloc(0);
  socket.on('data',chunk=>{buffer=Buffer.concat([buffer,chunk]);while(buffer.length>=2){let size=buffer[1]&127,offset=2;if(size===126){if(buffer.length<4)return;size=buffer.readUInt16BE(2);offset=4;}if(size===127)throw Error('Fixture frame too large');if(buffer.length<offset+4+size)return;const mask=buffer.subarray(offset,offset+4),data=Buffer.from(buffer.subarray(offset+4,offset+4+size));buffer=buffer.subarray(offset+4+size);for(let n=0;n<size;n++)data[n]^=mask[n%4];const row=JSON.parse(data);if(row.id==null)continue;world.calls.push(row);let result;const params=row.params||{},queued=fs.existsSync(path.join(dir,'queue.jsonl'))?fs.readFileSync(path.join(dir,'queue.jsonl'),'utf8').trim().split('\n').filter(Boolean).map(JSON.parse):[];
   if(row.method==='initialize')result={userAgent:'fixture'};
   else if(row.method==='thread/read')result={thread:{id:world.missing?'wrong':thread,status:{type:world.status||'idle'},modelProvider:'fixture'}};
   else if(row.method==='thread/turns/list'){assert.equal(params.itemsView,'notLoaded');result={data:[...(world.busy?[world.busy]:[]),...queued.map(q=>({id:q.id,status:'completed'})).reverse(),...world.turns],nextCursor:null};}
   else if(row.method==='thread/items/list'){assert.equal(params.limit,1);const q=queued.find(q=>q.id===params.turnId);result={data:q?[{turnId:q.id,item:{type:'userMessage',id:randomUUID(),content:[{type:'text',text:world.corrupt?q.body+' corrupted':q.body}]}}]:[],nextCursor:null};}
   else throw Error('Forbidden fixture RPC '+row.method);
   wire(socket,{id:row.id,result});
  }});
 });
 const sock=path.join(dir,'server.sock');await new Promise(resolve=>server.listen(sock,resolve));
 const target={schema:1,mode:'codex-unix-idle',endpoint:'unix://'+sock,threadId:thread,idleParentOnly:true};
 const read=()=>parent.record(file),save=()=>parent.atomic(file,state),api={read,captureIdentity:runtime.captureIdentity,execute:runtime.execute,groupAlive:runtime.groupAlive};
 const queue=()=>fs.existsSync(path.join(dir,'queue.jsonl'))?fs.readFileSync(path.join(dir,'queue.jsonl'),'utf8').split('\n').slice(0,-1).filter(Boolean).map(JSON.parse):[];
 const cleanup=[];
 return {dir,state,file,world,target,thread,origin,api,read,save,queue,cleanup,server,async close(){let failure;try{for(const fn of cleanup.reverse())try{await fn();}catch(error){failure||=error;}}finally{for(const socket of sockets)socket.destroy();await new Promise(resolve=>server.close(resolve));for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,saved);fs.rmSync(dir,{recursive:true,force:true});}if(failure)throw failure;}};
}
async function killAt(f,stage){
 const root=path.dirname(f.file),script=path.join(f.dir,'killed.cjs'),marker=path.join(f.dir,'consumer.json'),exit=path.join(f.dir,'exit.json'),stop=path.join(f.dir,'stop-supervisor');
 fs.writeFileSync(script,`const fs=require('node:fs'),p=require(${JSON.stringify(require.resolve('../container/cx-workflow-parent.cjs'))}),r=require(${JSON.stringify(require.resolve('../container/cx-workflow'))});const rename=fs.renameSync;fs.renameSync=function(a,b){const result=rename.call(fs,a,b);if(b===${JSON.stringify(path.join(root,'parent.json'))}){const s=JSON.parse(fs.readFileSync(b));if(${JSON.stringify(stage)}==='intent'&&s.intent&&!s.intent.process||${JSON.stringify(stage)}==='receipt'&&!s.intent&&s.lastReceipt)process.kill(process.pid,'SIGKILL');}if(b===process.env.PARENT_TEST_PROJECTION&&JSON.parse(fs.readFileSync(b)).delivery==='received')process.kill(process.pid,'SIGKILL');return result;};p.run(${JSON.stringify(f.state.id)},{read:()=>p.record(${JSON.stringify(f.file)}),captureIdentity:r.captureIdentity,execute:r.execute,publish:require(${JSON.stringify(require.resolve('../container/cx-workflow-sessions.cjs'))}).publish}).catch(()=>process.exitCode=44);`);
 const code=`import ctypes,json,os,pathlib,subprocess,sys,time
assert ctypes.CDLL(None).prctl(36,1,0,0,0)==0
child=subprocess.Popen(sys.argv[1:],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
pathlib.Path(${JSON.stringify(marker)}).write_text(json.dumps({'pid':child.pid}))
pathlib.Path(${JSON.stringify(exit)}).write_text(json.dumps({'code':child.wait()}))
end=time.monotonic()+15
while time.monotonic()<end:
 try: os.waitpid(-1,os.WNOHANG)
 except ChildProcessError:
  if pathlib.Path(${JSON.stringify(stop)}).exists(): break
 time.sleep(.01)
else: raise RuntimeError('Fixture cleanup missing')
`;
 const supervisor=spawn(python,['-c',code,process.execPath,script],{stdio:'ignore'}),finished=new Promise((resolve,reject)=>{supervisor.once('error',reject);supervisor.once('exit',code=>resolve(code));});finished.catch(()=>{});
 let cleaned=false;
 const marked=pid=>{try{return fs.readFileSync('/proc/'+pid+'/environ').toString().split('\0').includes('PARENT_TEST_DIR='+f.dir);}catch{return false;}};
 async function cleanup(){if(cleaned)return;cleaned=true;const pids=[];try{if(fs.existsSync(marker))pids.push(JSON.parse(fs.readFileSync(marker)).pid);}catch{}try{pids.push(parent.record(path.join(root,'parent.json')).intent?.process?.pid);}catch{}try{pids.push(JSON.parse(fs.readFileSync(path.join(f.dir,'descendant.json'))).pid);}catch{}for(const pid of pids)if(pid&&marked(pid)){try{process.kill(pid,'SIGKILL');}catch{}}fs.writeFileSync(stop,'done');let timer;try{assert.equal(await Promise.race([finished,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Owned subreaper cleanup timeout')),5000);})]),0);}finally{clearTimeout(timer);}}
 f.cleanup.push(cleanup);
 await until(()=>fs.existsSync(marker),'consumer marker');
 if(stage==='effect'){await until(()=>fs.existsSync(path.join(f.dir,'queue-effect'))||fs.existsSync(path.join(f.dir,'descendant.json')),'actual queue effect');const pid=JSON.parse(fs.readFileSync(marker)).pid;assert(marked(pid));process.kill(pid,'SIGKILL');}
 await until(()=>fs.existsSync(exit),'actual consumer kill');assert.equal(JSON.parse(fs.readFileSync(exit)).code,-9);return {cleanup,marked};
}
function localHistory(f){
 const ownership=require('../container/cx-workflow-sessions.cjs'),repo=path.join(f.dir,'project');fs.mkdirSync(repo);
 const git=args=>{const result=spawnSync('git',['-C',repo,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};
 git(['init','-q']);fs.writeFileSync(path.join(repo,'source'),'Fixture');git(['add','.']);git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initial']);
 process.env.CX_WORKFLOW_CODEX_HISTORY=process.env.CODEX_HOME;
 Object.assign(f.state,{worktree:repo,base:git(['rev-parse','HEAD']),active:null,next:'review',corrections:3,pending:[],seen:[],coordinator:randomUUID()});
 f.state.sessions=[{id:f.state.coordinator,agent:'codex',role:'coordinator',status:'waiting',actionId:randomUUID()}];
 const claim=()=>ownership.claim({root:process.env.CODEX_HOME,agent:'codex',id:f.state.coordinator,workflowId:f.state.id});claim();
 return {claim,file:path.join(process.env.CODEX_HOME,'cx-workflow-owned',f.state.coordinator+'.json')};
}
async function heldQueue(f){
 await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';f.state.status='waiting-for-user';f.state.active=null;f.save();
 const hold=path.join(f.dir,'queue-hold');fs.writeFileSync(hold,'hold');const running=parent.run(f.state.id,f.api);
 f.cleanup.push(async()=>{fs.rmSync(hold,{force:true});parent.stop(f.state.id);await running;});
 await until(()=>fs.existsSync(path.join(f.dir,'queue-effect')),'live queue effect');
 const intent=parent.record(path.join(path.dirname(f.file),'parent.json')).intent;
 assert(parent.live(intent.process));assert(runtime.groupAlive(intent.process.pid));
 return {intent,running};
}
async function main(){
 await test('stalled waits notify once across polls and resume until progress',async()=>{
   const f=await fixture();
   try {
     const s=f.state;
     s.waitReason='check build';
     const tick=now=>{runtime.trackWait(s,now);f.save();parent.observe(f.read());};
     const notices=()=>parent.ledger(s.id).pending;
     tick(0);tick(899999);
     assert.equal(notices().length,0);
     tick(900000);tick(910000);
     assert.equal(notices().length,1);
     assert.match(notices()[0].body,/Stalled waiting for check build/);
     s.status='paused';tick(920000);
     s.status='waiting';tick(930000);
     assert.equal(notices().filter(n=>n.status==='waiting').length,1);
     s.brief.limits={stallSeconds:60};
     s.waitReason='review approvals 1/2';tick(940000);
     assert.equal(s.wait.since,940000);
     tick(1000000);
     assert.match(notices().at(-1).body,/review approvals 1/);
     assert.equal(s.status,'waiting');
   } finally {await f.close();}
 });
 await test('batch reports show lease waits and retain the stall notice across restart',async()=>{
   const id=randomUUID(),workflowId=randomUUID();
   const child={id:workflowId,batchId:id,status:'waiting',brief:{github:{issue:35}},
     waitReason:'Batch scheduler merge lease'};
   let batch={id,revision:1,status:'running',plan:[{issue:35,workflowId,outcome:'running'}]};
   const tick=now=>{runtime.trackWait(child,now);parent.recordBatchReport(batch,()=>child);};
   tick(0);
   assert.match(batch.report.issues[0],/waiting.*merge lease/);
   assert.equal(batch.reportChanges.length,0);
   tick(900000);batch=JSON.parse(JSON.stringify(batch));tick(950000);
   assert.equal(batch.reportChanges.length,1);
   assert.match(batch.reportChanges[0].body,/stalled.*merge lease/);
 });
 await test('explicit owner registration accepts exact active origin without queue/model work',async()=>{const f=await fixture();try{await assert.rejects(parent.register(f.state,f.target,runtime.captureIdentity),/authorize/);const reg=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});assert.equal(reg.target.originTurnId,f.origin);assert.equal(reg.status,'registered');assert.equal(f.queue().length,0);assert(f.world.calls.every(c=>['initialize','thread/read','thread/turns/list'].includes(c.method)));}finally{await f.close();}});
 for(const mode of ['stopped','live']) await test('parallel batch reports drain once across receiver restarts and '+mode+' cancellation',async()=>{
   const f=await fixture(true);
   try {
     const batch=f.state;
     Object.assign(batch,{status:'running',plan:[40,41].map(issue=>({issue,workflowId:randomUUID(),outcome:'running'}))});
     const children=batch.plan.map(row=>({batchId:batch.id,brief:{github:{issue:row.issue}},
       preset:{rounds:2},measurements:{implementer:{input:5,output:2,wallMs:40}}}));
     const record=()=>{
       parent.recordBatchReport(batch,id=>children[batch.plan.findIndex(row=>row.workflowId===id)]);
       f.save();
     };
     record();
     await parent.register(batch,f.target,runtime.captureIdentity,{authorize:true});
     f.world.turns[0].status='completed';
     await Promise.all(batch.plan.map(async(row,index)=>{
       await delay(0);
       row.outcome=index?'blocked':'merged';
       if(index) children[index].issueReport={decisionsNeeded:['Which file?']};
       else children[index].github={merge:{commit:'a'.repeat(40)}};
       record();
     }));
     batch.status='finished';
     record();
     assert.equal(batch.reportChanges.length,2);
     for(let attempt=0;attempt<2;attempt++){
       const receiver=spawn(process.execPath,[require.resolve('../container/cx-workflow'),'parent','run',batch.id],
         {stdio:'ignore',timeout:10000});
       assert.equal(await new Promise(resolve=>receiver.once('exit',resolve)),0);
     }
     assert.equal(f.queue().length,2);
     assert.deepEqual(f.queue().map(row=>row.body),batch.reportChanges.map(row=>row.body));
     assert.match(f.queue()[1].body,/#40 merged \(aaaaaaaa\)/);
     assert.match(f.queue()[1].body,/#41 needs input .*Which file\?/);
     assert.match(f.queue()[1].body,/Total 14 tokens 80ms 4 rounds/);
     assert.equal(parent.ledger(batch.id).received.length,2);
     for (const [index,row] of batch.plan.entries()) {
       const dir=path.join(process.env.CX_WORKFLOW_HOME,row.workflowId);
       fs.mkdirSync(dir,{mode:0o700});
       parent.atomic(path.join(dir,'state.json'),{...children[index],id:row.workflowId,revision:1,
         status:row.outcome,identity:batch.identity,brief:{...children[index].brief,platform:'codex'}});
     }
     if(mode==='live'){
       // The scheduler has published its final report but still holds its lock.
       batch.service=process.env.CX_BATCH_SERVICE='fixture';
       f.save();
       const fd=fs.openSync(path.join(path.dirname(f.file),'consumer.lock'),'a',0o600);
       assert.equal(spawnSync('flock',['-n','3'],{stdio:['ignore','ignore','ignore',fd]}).status,0);
       const cancel=runtime.main(['batch-control',batch.id,mode,'cancel',batch.plan[1].workflowId]);
       fs.closeSync(fd);
       await cancel;
     }else await runtime.main(['batch-control',batch.id,mode,'cancel',batch.plan[1].workflowId]);
     const updated=f.read();
     assert.equal(updated.plan[1].outcome,'cancelled');
     assert.match(updated.report.issues.join(' '),/#41 cancelled/);
     assert.equal(updated.reportChanges.length,3);
     const host=(...args)=>{
       const result=spawnSync(python,[path.resolve(__dirname,'../bin/cx-workflow-host.py'),...args],
         {encoding:'utf8',env:{...process.env,CX_WORKFLOW_HOST_STORE:f.dir},timeout:5000});
       assert.equal(result.status,0,result.stderr);
       return JSON.parse(result.stdout);
     };
     const listed=host('view','list',f.dir,'false','true','',batch.id);
     assert.deepEqual(host('control',f.dir,'status',batch.id),listed);
     assert.equal(listed.issues[1].outcome,'cancelled');
     assert.equal(listed.issues[1].question,null);
     for(let attempt=0;attempt<2;attempt++){
       const receiver=spawn(process.execPath,[require.resolve('../container/cx-workflow'),'parent','run',batch.id],
         {stdio:'ignore',timeout:10000});
       assert.equal(await new Promise(resolve=>receiver.once('exit',resolve)),0);
     }
     assert.equal(f.queue().length,3);
     assert.match(f.queue()[2].body,/#41 cancelled/);
   } finally {await f.close();}
 });
 await test('issue report reaches the registered parent with verified receipt',async()=>{
   const f=await fixture();
   try {
     await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
     Object.assign(f.state,{status:'completed',preset:{plan:{},rounds:2},checks:[{code:0}],
       github:{pr:7,merge:{commit:'a'.repeat(40)},snapshot:{checks:{successful:true}}}});
     f.save();
     f.world.turns[0].status='completed';
     await parent.run(f.state.id,f.api);
     const report=JSON.parse(f.queue()[0].body.match(/Report: (.+)/)[1]);
     assert.deepEqual(report,{outcome:'completed',pr:7,mergeSha:'a'.repeat(40),rounds:2,measurements:{},smallChange:null,
       checks:{passed:1,failed:0,ci:true},failures:[],decisionsNeeded:[]});
     assert.equal(parent.projection(f.state.id).parent.pending,0);
   } finally {await f.close();}
 });
 for (const status of ['completed','blocked']) await test('bounded three-role report reaches parent when '+status,async()=>{
   const f=await fixture(),controller=new AbortController();
   let running;
   try {
     await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
     const completed=status==='completed',question='Which failing CI job should CX investigate before continuing?';
     const smallChange={trigger:true,used:completed};
     Object.assign(f.state,{status,preset:{plan:{},rounds:3,smallChange},checks:[{code:0}],
       error:completed ? null : question,accepted:{head:'b'.repeat(64)},
       measurements:{
         coordinator:{input:12345678,output:112456,cached:11231000,wallMs:123456},
         implementer:{input:11213456,output:156789,cached:null,wallMs:1765432},
         reviewer:{input:14156789,output:134567,cached:11345000,wallMs:1234567}
       },
       github:{pr:123456,merge:completed ? {commit:'a'.repeat(64)} : null,snapshot:{checks:{successful:completed}}}});
     f.save();
     f.world.turns[0].status='completed';
     running=parent.run(f.state.id,{...f.api,signal:controller.signal});
     await until(()=>parent.projection(f.state.id).parent.pending===0&&f.queue().length===1,'report receipt');
     const body=f.queue()[0].body,json=body.match(/Report: (.+)/)[1],report=JSON.parse(json);
     assert(Buffer.byteLength(body)<=1000 && Buffer.byteLength(json)<=500);
     assert.equal(report.mergeSha,completed ? 'a'.repeat(64) : null);
     assert.deepEqual(report.smallChange,smallChange);
     assert.deepEqual(report.decisionsNeeded,completed ? [] : [question]);
     assert.deepEqual(report.measurements,{columns:['input','output','cached','wallMs'],
       coordinator:[12345678,112456,11231000,123456],implementer:[11213456,156789,null,1765432],
       reviewer:[14156789,134567,11345000,1234567]});
   } finally {controller.abort();if(running)await running;await f.close();}
 });
 await test('receiver waits through origin and later owner turns, then verifies full first-input body once',async()=>{const f=await fixture();let running;const controller=new AbortController();try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.state.status='completed';f.state.decisions='Bounded full summary';f.save();running=parent.run(f.state.id,{...f.api,signal:controller.signal});await delay(120);assert.equal(f.queue().length,0);f.world.turns[0].status='completed';const user=randomUUID();f.world.turns.unshift({id:user,status:'inProgress'});await delay(1100);assert.equal(f.queue().length,0);f.world.turns[0].status='completed';await running;running=null;const reg=parent.record(path.join(path.dirname(f.file),'parent.json'));assert.equal(reg.status,'received');assert.equal(reg.lastReceipt.boundary,user);assert.equal(reg.lastReceipt.bodyDigest,parent.hash(f.queue()[0].body));assert.equal(f.queue().length,1);assert(!f.queue()[0].argv.includes('--resume'));assert.equal(parent.projection(f.state.id).parent.pending,0);assert(!fs.existsSync(path.join(process.env.CODEX_HOME,'cx-workflow-owned')));}finally{controller.abort();if(running)await running.catch(()=>{});await f.close();}});
 await test('more than32 unreceived notices survive UI-style acknowledgements and overflow retains256',async()=>{const f=await fixture();try{process.env.CX_WORKFLOW_PROJECTION_DIR=path.join(f.dir,'projection');process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);const sessions=require('../container/cx-workflow-sessions.cjs');for(let n=0;n<40;n++){f.state.status='blocked';f.state.decisions='Decision '+n;f.save();sessions.publish(f.state);}const ledger=()=>parent.record(path.join(path.dirname(f.file),'parent-notices.json'));assert.equal(ledger().pending.length,40);const ui=parent.record(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,f.state.id+'.outbox.json'));assert.equal(ui.entries.length,32);assert.equal(ui.entries.at(-1).id,ledger().pending.at(-1).id);fs.writeFileSync(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,f.state.id+'.read'),ui.entries.at(-1).id);assert.equal(ledger().pending.length,40);for(let n=40;n<260;n++){f.state.decisions='Decision '+n;f.save();parent.observe(f.state);}assert.equal(ledger().pending.length,256);assert.match(ledger().error,/capacity/);assert.equal(ledger().received.length,0);}finally{await f.close();}});
 await test('worker, wrong platform, unknown origin and unsafe endpoints refuse before queue',async()=>{const f=await fixture();try{process.env.CX_WORKFLOW_ID=randomUUID();await assert.rejects(parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true}),/owner/);delete process.env.CX_WORKFLOW_ID;for(const target of [{...f.target,originTurnId:randomUUID()},{...f.target,endpoint:'ws://localhost:1'},{...f.target,mode:'claude'}])await assert.rejects(parent.register(f.state,target,runtime.captureIdentity,{authorize:true}));f.world.turns[0].status='failed';await assert.rejects(parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true}),/failed/);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('profile drift and competing target registration refuse before queue',async()=>{const f=await fixture();try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});const other={...f.state,id:randomUUID()};fs.mkdirSync(path.join(process.env.CX_WORKFLOW_HOME,other.id),{mode:0o700});parent.atomic(path.join(process.env.CX_WORKFLOW_HOME,other.id,'state.json'),other);await assert.rejects(parent.register(other,f.target,runtime.captureIdentity,{authorize:true}),/registered/);f.state.revision++;f.state.brief.profile='changed';f.save();await assert.rejects(parent.run(f.state.id,f.api),/account identity changed.*account that started the workflow/);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('explicit owner deadline expires without queue and has no default counterpart',async()=>{const f=await fixture();try{const now=Date.now;const reg=await parent.register(f.state,{...f.target,deadline:now()+5000},runtime.captureIdentity,{authorize:true});try{Date.now=()=>reg.deadline+1;await parent.run(f.state.id,f.api);}finally{Date.now=now;}assert.equal(parent.projection(f.state.id).delivery,'expired');assert.equal(f.queue().length,0);assert(reg.deadline);}finally{await f.close();}});
 await test('marker alone or corrupted full body never receives; recovery never replays unknown send',async()=>{const f=await fixture();let running;try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.corrupt=true;f.world.turns[0].status='completed';f.state.status='completed';f.save();running=parent.run(f.state.id,f.api);await until(()=>f.queue().length===1,'queue effect');parent.stop(f.state.id);await running;running=null;assert.equal(parent.projection(f.state.id).delivery,'needs-recovery');await assert.rejects(parent.recover(f.state.id,f.api),/unknown/);assert.equal(f.queue().length,1);f.world.corrupt=false;await parent.recover(f.state.id,f.api);assert.equal(parent.projection(f.state.id).parent.pending,0);assert.equal(f.queue().length,1);}finally{if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('public register/run/status/stop/recover has no default expiry or consumer-state mutation',async()=>{const f=await fixture();let running;const log=console.log,now=Date.now;try{console.log=()=>{};const target=path.join(f.dir,'target.json');parent.atomic(target,f.target);const bytes=fs.readFileSync(f.file,'utf8');await runtime.main(['parent','register',f.state.id,'--target',target,'--authorize']);running=runtime.main(['parent','run',f.state.id]);await until(()=>parent.record(path.join(path.dirname(f.file),'parent.json')).receiver,'receiver lease');const shifted=now()+600001;Date.now=()=>shifted;await delay(150);assert.equal(parent.projection(f.state.id).delivery,'armed');Date.now=now;await runtime.main(['parent','status',f.state.id]);await runtime.main(['parent','stop',f.state.id]);await running;running=null;await runtime.main(['parent','recover',f.state.id,'--reconciled']);assert.equal(parent.projection(f.state.id).delivery,'stopped');assert.equal(fs.readFileSync(f.file,'utf8'),bytes);assert.equal(f.queue().length,0);}finally{Date.now=now;console.log=log;if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('explicit owned native alias is bound and replacement refuses before queue',async()=>{const f=await fixture();try{const alias=path.join(f.dir,'native-alias.sock');fs.symlinkSync(path.join(f.dir,'server.sock'),alias);const target={...f.target,endpoint:'unix://'+alias},reg=await parent.register(f.state,target,runtime.captureIdentity,{authorize:true});assert.equal(reg.target.endpoint.path,path.join(f.dir,'server.sock'));fs.symlinkSync(path.join(f.dir,'server.sock'),alias+'.new');fs.renameSync(alias+'.new',alias);f.world.turns[0].status='completed';f.state.status='completed';f.save();await assert.rejects(parent.run(f.state.id,f.api),/endpoint changed\. Register again from the conversation: cx-workflow parent register [0-9a-f-]{36} --current --authorize/);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('missing parent and selected-home drift stop without inhibiting history or dispatching',async()=>{const f=await fixture();try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});const home=process.env.HOME;process.env.HOME=path.join(f.dir,'other-home');await assert.rejects(parent.run(f.state.id,f.api),/identity/);process.env.HOME=home;f.world.missing=true;f.state.status='completed';f.save();await assert.rejects(parent.run(f.state.id,f.api),/missing.*parent register [0-9a-f-]{36} --current --authorize/);await assert.rejects(parent.probe({...f.state,id:undefined},f.target,runtime.captureIdentity),/missing, archived or not loaded$/);const file=path.join(path.dirname(f.file),'parent.json'),reg=parent.record(file),gone=path.join(f.dir,'gone.sock');parent.atomic(file,{...reg,status:'registered',target:{...reg.target,url:'unix://'+gone}});await assert.rejects(parent.run(f.state.id,f.api),/server is not available\. Register again/);parent.atomic(file,reg);assert.equal(f.queue().length,0);assert(!fs.existsSync(path.join(process.env.CODEX_HOME,'cx-workflow-owned')));}finally{await f.close();}});
 await test('live producer contention waits, stale contention reports optional failure without corrupting saved workflow',async()=>{const f=await fixture();try{f.state.status='blocked';f.save();const file=path.join(path.dirname(f.file),'parent-notices.lock');parent.atomic(file,parent.processIdentity());assert.doesNotThrow(()=>require('../container/cx-workflow-sessions.cjs').publish(f.state));assert.equal(f.read().status,'blocked');assert.equal(parent.observe(f.state).busy,true);assert.equal(parent.projection(f.state.id).delivery,'awaiting-user-interaction');parent.atomic(file,{...parent.processIdentity(),start:'stale'});fs.utimesSync(file,new Date(Date.now()-10000),new Date(Date.now()-10000));assert(parent.observe(f.state).error);assert.equal(parent.projection(f.state.id).delivery,'needs-recovery');fs.unlinkSync(file);parent.observe(f.state);assert.equal(parent.projection(f.state.id).delivery,'awaiting-user-interaction');}finally{await f.close();}});
 await test('a revised brief keeps a running delivery and its waiting notice',async()=>{const f=await fixture();let running;const file=path.join(path.dirname(f.file),'parent.json');try{
  await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';running=parent.run(f.state.id,f.api);running.catch(()=>{});
  f.state.status='blocked';f.state.decisions='first';f.save();await until(()=>f.queue().length===1&&!parent.ledger(f.state.id).pending.length,'notice before the revision');
  const receiver=parent.record(file).receiver;
  // A busy conversation holds back a notice of the old brief across the revision.
  f.world.busy={id:randomUUID(),status:'inProgress'};f.state.status='needs-recovery';f.state.error='second';f.save();await until(()=>parent.ledger(f.state.id).pending.length===1,'waiting notice');
  f.state.revision++;f.state.status='paused';delete f.state.error;f.save();await until(()=>parent.record(file).revision===2,'followed revision');
  const reg=parent.record(file);assert.deepEqual(reg.receiver,receiver);assert.equal(parent.projection(f.state.id).delivery,'armed');assert.deepEqual(reg.audit.filter(row=>row.kind==='brief-revised').map(row=>[row.from,row.to]),[[1,2]]);
  f.world.busy=null;f.state.status='completed';f.save();await running;running=null;
  const bodies=f.queue().map(row=>row.body);assert.deepEqual(bodies.map(body=>body.match(/^Revision: (\d)\nStatus: ([a-z-]+)$/m).slice(1).join(' ')),['1 blocked','1 needs-recovery','2 completed']);assert.equal(new Set(bodies).size,3);
  assert.deepEqual(bodies.map(body=>/^Outdated: revision 2 is current\. Take no action/m.test(body)),[false,true,false]);
assert.equal(parent.projection(f.state.id).delivery,'received');
 }finally{if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('an older state of the same revision does not report an outcome twice',async()=>{const f=await fixture();try{
  // The workflow saves, and a receiver looks a moment later with the state that it read before.
  const states=[['blocked','Which colour?'],['ready','Which colour?'],['blocked','Which size?']].map(([status,error])=>{Object.assign(f.state,{status,error});runtime.save(f.state);return structuredClone(f.state);});
  const told=()=>parent.ledger(f.state.id).pending.map(row=>row.summary);
  assert.deepEqual(told(),['Which colour?','Which size?']);
  for(const old of states)assert.equal(parent.observe(old).error,null);
  assert.deepEqual(told(),['Which colour?','Which size?']);
  // The same question once more, after something else, is news. So is one of a CX version that does not count its saves.
  for(const [status,error] of [['ready',null],['blocked','Which size?']]){Object.assign(f.state,{status,error});runtime.save(f.state);}
  assert.deepEqual(told(),['Which colour?','Which size?','Which size?']);
  parent.observe({...structuredClone(f.state),error:'Which shape?'});assert.equal(told().at(-1),'Which shape?');
 }finally{await f.close();}});
 await test('an older state reports nothing twice after the service has changed the workflow itself',async()=>{
  const {startService}=require('../container/cx-workflow-service.cjs'),{EventEmitter}=require('node:events'),f=await fixture();
  const dir=path.dirname(f.file),stop=service=>new Promise(resolve=>service.server.close(resolve)),told=()=>parent.ledger(f.state.id).pending.map(row=>row.status+' '+row.summary);
  const child=Object.assign(new EventEmitter(),{pid:4242,exitCode:null,signalCode:null}),open=()=>startService({root:f.state.id,id:f.state.id,instance:'a'.repeat(32),
   spawnChild(){const state=f.read();state.consumer=child.pid;runtime.save(state);fs.writeFileSync(path.join(dir,'consumer.lock'),String(child.pid),{mode:0o600});return child;}});
  const cwd=process.cwd();let service;
  try{
   process.chdir(path.dirname(dir));  // The whole path can be too long for a socket.
   // Its consumer dies, and a receiver still holds the state from before.
   Object.assign(f.state,{status:'ready',error:null});runtime.save(f.state);service=open();await service.ready;
   let old=f.read();child.exitCode=137;child.emit('exit',137,null);await until(()=>f.read().status==='needs-recovery','recorded exit');await until(()=>told().length,'notice');
   const exit=told();assert.equal(exit.length,1);
   for(const state of [old,f.read()])parent.observe(state);
   assert.deepEqual(told(),exit);await stop(service);service=null;
   // The same after a restart of its container.
   const state=f.read();Object.assign(state,{status:'waiting',error:null});runtime.save(state);old=f.read();
   service=open();await service.ready;const restart=told();assert.equal(restart.length,2);
   for(const state of [old,f.read()])parent.observe(state);
   assert.deepEqual(told(),restart);
  }finally{if(service)await stop(service);process.chdir(cwd);await f.close();}
 });
 await test('a notice from before a revision says so within its bound and only once',async()=>{const f=await fixture();try{
  const dir=path.dirname(f.file),file=path.join(dir,'parent-notices.json');
  f.state.status='blocked';f.state.decisions='x'.repeat(400);f.save();parent.observe(f.state);
  const value=parent.ledger(f.state.id),row=value.pending.at(-1),before=row.body;
  assert.equal(parent.nextNotice(f.state.id,1).body,before);
  // A long report gives way to the mark.
  row.body=before.replace(/^Summary: .*$/m,'Report: '+'x'.repeat(980-Buffer.byteLength(before)+Buffer.byteLength(before.match(/^Summary: .*$/m)[0])));
  fs.writeFileSync(file,JSON.stringify({...value,pending:[row]}));
  parent.atomic(path.join(dir,'parent-notices.lock'),parent.processIdentity());
  assert.equal(parent.nextNotice(f.state.id,2),null);
  fs.unlinkSync(path.join(dir,'parent-notices.lock'));
  const marked=parent.nextNotice(f.state.id,2);
  assert.match(marked.body,/^Status: blocked\nOutdated: revision 2 is current/m);assert.match(marked.body,/^Report: see the details$/m);
  assert(Buffer.byteLength(marked.body)<=1000);
  assert.deepEqual(parent.ledger(f.state.id).pending,[marked]);
  assert.deepEqual(parent.nextNotice(f.state.id,3),marked);
 }finally{await f.close();}});
 await test('a revised brief settles an uncertain notice once and never sends it again',async()=>{const f=await fixture();let running;const file=path.join(path.dirname(f.file),'parent.json');try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';f.world.corrupt=true;f.state.status='completed';f.save();running=parent.run(f.state.id,f.api);await until(()=>f.queue().length===1,'original send');parent.stop(f.state.id);await running;running=null;const original=parent.record(file);f.state.revision++;f.save();await assert.rejects(parent.recover(f.state.id,f.api),/unknown/);await assert.rejects(parent.run(f.state.id,f.api),/explicit recovery/);assert.equal(f.queue().length,1);f.world.corrupt=false;await parent.recover(f.state.id,f.api);const recovered=parent.record(file);assert.equal(recovered.revision,2);assert.equal(recovered.lastReceipt.attempt,original.intent.id);assert.equal(recovered.status,'stopped');assert.equal(f.queue().length,1);running=parent.run(f.state.id,f.api);await running;running=null;const ids=f.queue().map(row=>row.body.split('\n')[0]);assert.equal(new Set(ids).size,ids.length);assert.equal(parent.projection(f.state.id).delivery,'received');}finally{if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('a delivery that an older version ended after a revision goes on after recover and run',async()=>{const f=await fixture();const file=path.join(path.dirname(f.file),'parent.json');try{const reg=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});parent.atomic(file,{...reg,status:'needs-recovery',error:'Parent registration identity, revision or endpoint changed'});f.world.turns[0].status='completed';f.state.revision++;f.state.status='completed';f.save();await parent.recover(f.state.id,f.api);assert.equal(parent.projection(f.state.id).delivery,'registered');await parent.run(f.state.id,f.api);assert.equal(parent.projection(f.state.id).delivery,'received');assert.equal(f.queue().length,1);f.state.revision=1;f.save();await assert.rejects(parent.run(f.state.id,f.api),/newer than the workflow/);}finally{await f.close();}});
 await test('unavailable PID namespace cannot clear a receiver lease or dispatch a replacement',async()=>{const f=await fixture();try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});const dir=path.dirname(f.file),file=path.join(dir,'parent.json'),reg=parent.record(file),identity={...parent.processIdentity(),namespace:'unavailable-namespace'};reg.receiver=identity;parent.atomic(file,reg);const lease=path.join(dir,'parent-run.lock');parent.atomic(lease,identity);const bytes=fs.readFileSync(lease,'utf8');await assert.rejects(parent.recover(f.state.id,f.api),/namespace/);assert.equal(fs.readFileSync(lease,'utf8'),bytes);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('dead queue leader with live same-group descendant blocks recovery until exact owned cleanup',async()=>{const f=await fixture();try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';f.state.status='completed';f.save();fs.writeFileSync(path.join(f.dir,'queue-descendant'),'fixture');const killed=await killAt(f,'effect'),reg=parent.record(path.join(path.dirname(f.file),'parent.json'));await until(()=>!parent.live(reg.intent.process),'queue leader exited');const descendant=JSON.parse(fs.readFileSync(path.join(f.dir,'descendant.json'))).pid;assert(killed.marked(descendant));assert(runtime.groupAlive(reg.intent.process.pid));await assert.rejects(parent.recover(f.state.id,f.api),/still alive/);process.kill(descendant,'SIGKILL');await until(()=>!runtime.groupAlive(reg.intent.process.pid),'owned writer group stopped');await parent.recover(f.state.id,f.api);assert.equal(f.queue().length,1);await killed.cleanup();}finally{await f.close();}});
 await test('start with an active parent persists receiver intent before workflow handoff without pause/resume',async()=>{
  const f=await fixture(),net=require('node:net'),log=console.log;let host,workflow,receiver;
  async function receiverStartupComplete(){
   const dir=path.join(process.env.CX_WORKFLOW_HOME,workflow),ackFile=path.join(dir,'parent-started.json');
   // Armed is published before the startup control mutation releases its lock.
   // Wait for that exact receiver's acknowledgement AND mutation completion;
   // teardown must not race a second control write or retry an uncertain stop.
   await until(()=>fs.existsSync(ackFile)&&!fs.existsSync(path.join(dir,'parent-control.lock')),'original receiver startup mutation complete');
   const reg=parent.record(path.join(dir,'parent.json')),start=parent.record(path.join(dir,'parent-start.json')),ack=parent.record(ackFile);
   assert.equal(ack.workflow,workflow);assert.equal(ack.registration,reg.id);assert.equal(ack.startId,start.id);assert.deepEqual(ack.receiver,reg.receiver);
   return reg.receiver;
  }
  try{
   const repo=path.join(f.dir,'project');fs.mkdirSync(repo);const git=args=>{const result=spawnSync('git',['-C',repo,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};git(['init','-q']);fs.writeFileSync(path.join(repo,'README'),'Fixture');git(['add','.']);git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initial']);
   const brief={task:'parent-start',objective:'Accepted fixture',repository:repo,base:git(['rev-parse','HEAD']),platform:'codex',scope:['Fixture'],exclusions:[],constraints:[],acceptance:['Fixture reviewed'],decisions:[],actions:['implement']};const briefFile=path.join(f.dir,'brief.json'),target=path.join(f.dir,'target.json');parent.atomic(briefFile,brief);parent.atomic(target,f.target);
   const socket=path.join(f.dir,'host.sock');process.env.CX_WORKFLOW_HOST_SOCKET=socket;
   host=net.createServer(connection=>{let data='';connection.on('data',chunk=>data+=chunk);connection.on('end',()=>{const request=JSON.parse(data);workflow=request.id;const dir=path.join(process.env.CX_WORKFLOW_HOME,workflow);assert(fs.existsSync(path.join(dir,'parent.json')));assert(fs.existsSync(path.join(dir,'parent-start.json')));assert.equal(parent.record(path.join(dir,'state.json')).status,'ready');connection.end(JSON.stringify({accepted:true,started:true,id:workflow})+'\n');});});await new Promise(resolve=>host.listen(socket,resolve));
   f.cleanup.push(async()=>{if(!workflow)return;const file=path.join(process.env.CX_WORKFLOW_HOME,workflow,'parent.json');if(fs.existsSync(file)){receiver=await receiverStartupComplete();parent.stop(workflow);if(receiver)await until(()=>!parent.live(receiver),'owned receiver exited');}});
   console.log=()=>{};await runtime.main(['start','--brief',briefFile,'--parent-target',target,'--authorize','--background']);console.log=log;
   await until(()=>parent.projection(workflow).delivery==='armed','receiver armed');receiver=await receiverStartupComplete();assert(receiver);assert.equal(f.queue().length,0);assert.equal(parent.record(path.join(process.env.CX_WORKFLOW_HOME,workflow,'state.json')).status,'ready');
  }finally{console.log=log;try{await f.close();}finally{if(host)await new Promise(resolve=>host.close(resolve));}}
 });
 await test('deliberate crash-fixture assertion failure reaps recorded children and preserves an unrelated process',async()=>{
  let other;const f=await fixture();try{other=spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{stdio:'ignore',env:{PATH:process.env.PATH,PARENT_TEST_DIR:'different-fixture'}});await assert.rejects((async()=>{try{await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';f.state.status='completed';f.save();fs.writeFileSync(path.join(f.dir,'queue-hold'),'hold');await killAt(f,'effect');throw Error('Deliberate assertion failure');}finally{await f.close();}})(),/Deliberate/);assert.doesNotThrow(()=>process.kill(other.pid,0));}finally{if(other){const exit=new Promise(resolve=>other.once('exit',resolve));other.kill('SIGKILL');await exit;}}
 });
 await test('cancel and waiting-for-user share UI notice identity and received requires real native input',async()=>{
  for(const status of ['cancelled','waiting-for-user']){const f=await fixture();let running;const log=console.log;try{
   process.env.CX_WORKFLOW_PROJECTION_DIR=path.join(f.dir,'projection');process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);process.env.CX_WORKFLOW_CODEX_HISTORY=process.env.CODEX_HOME;f.state.identity=runtime.captureIdentity('codex');f.save();await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
   if(status==='cancelled')await runtime.main(['cancel',f.state.id]);else{f.state.status=status;f.save();require('../container/cx-workflow-sessions.cjs').publish(f.state);}
   console.log=()=>{};running=runtime.main(['parent','run',f.state.id]);await until(()=>parent.projection(f.state.id).parent?.pending===1,'attention notice retained');assert.notEqual(parent.projection(f.state.id).delivery,'received');assert.equal(parent.projection(f.state.id).parent.received,null);assert.equal(f.queue().length,0);
   const ledger=parent.record(path.join(path.dirname(f.file),'parent-notices.json')),ui=parent.record(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,f.state.id+'.outbox.json'));assert.equal(ledger.latest.status,status);assert.equal(ui.entries.at(-1).id,ledger.latest.id);f.world.turns[0].status='completed';await until(()=>parent.projection(f.state.id).parent?.received,'actual native input receipt');if(status!=='cancelled')await runtime.main(['parent','stop',f.state.id]);await running;running=null;assert.equal(f.queue().length,1);assert(f.queue()[0].body.includes('Status: '+status));
  }finally{console.log=log;if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}}
 });
 await test('public cancel ignores a live notification transport while its own recovery retains exact process guards',async()=>{
  const f=await fixture();try{
   const {intent,running}=await heldQueue(f);await runtime.main(['cancel',f.state.id]);
   const cancelled=f.read();assert.equal(cancelled.status,'cancelled');assert.equal(cancelled.active,null);assert.equal(cancelled.sessions.length,0);assert.equal(cancelled.cancelRequested,true);
   const regFile=path.join(path.dirname(f.file),'parent.json');assert.deepEqual(parent.record(regFile).intent,intent);assert(parent.live(intent.process));
   assert(!fs.readFileSync('/proc/'+intent.process.pid+'/environ').toString().split('\0').includes('CX_WORKFLOW_ID='+f.state.id));
   await assert.rejects(parent.recover(f.state.id,f.api),/still alive/);assert.equal(f.queue().length,1);
   parent.stop(f.state.id);await running;assert.equal(parent.projection(f.state.id).delivery,'needs-recovery');assert.equal(parent.record(regFile).intent.id,intent.id);
   await parent.recover(f.state.id,f.api);assert.equal(parent.record(regFile).lastReceipt.attempt,intent.id);assert.equal(f.queue().length,1);assert.equal(f.read().status,'cancelled');
  }finally{await f.close();}
 });
 await test('coordinator approval releases participant histories while a notification queue remains alive',async()=>{
  const f=await fixture();try{
   const history=localHistory(f),adapter=path.join(f.dir,'native.cjs'),marker=path.join(f.dir,'native-marker');
   fs.writeFileSync(adapter,'#!'+process.execPath+'\n'+`const fs=require('node:fs');if(process.argv[2]!=='--cx-workflow-native')process.exit(71);let input='';process.stdin.on('data',x=>input+=x);process.stdin.on('end',()=>{fs.writeFileSync(${JSON.stringify(marker)},process.env.CX_WORKFLOW_ID||'');console.log(JSON.stringify({type:'thread.started',thread_id:${JSON.stringify(f.state.coordinator)}}));console.log(JSON.stringify({type:'item.completed',item:{type:'agent_message',text:JSON.stringify({action:'approve',head:${JSON.stringify(f.state.base)},summary:'Accepted fixture',feedback:''})}}));});`,{mode:0o700});
   process.env.CX_WORKFLOW_NATIVE_ADAPTER=adapter;f.state.identity=runtime.captureIdentity('codex');f.state.implemented=true;
   const {intent}=await heldQueue(f);f.state.status='ready';f.save();const completed=await runtime.run(f.state.id);
   assert.equal(completed.status,'completed');assert.equal(completed.error,undefined);assert.equal(completed.corrections,3);assert.equal(completed.coordinator,f.state.coordinator);assert.equal(completed.accepted.head,f.state.base);assert.equal(completed.sessions.length,1);assert.equal(completed.sessions[0].status,'completed');assert(!fs.existsSync(history.file));
   assert.equal(fs.readFileSync(marker,'utf8'),f.state.id,'Native actions retain their participant marker');assert(parent.live(intent.process));
   const accepted=completed.accepted;await runtime.main(['recover',f.state.id,'--reconciled','--cleanup-only']);assert.equal(f.read().status,'completed');assert.deepEqual(f.read().accepted,accepted);assert.equal(f.queue().length,1);
  }finally{await f.close();}
 });
 await test('terminal cleanup ignores only notification transport and still refuses a live marked worker',async()=>{
  const f=await fixture();let worker;const control=new AbortController();try{
   const history=localHistory(f);f.state.identity=runtime.captureIdentity('codex');const {intent}=await heldQueue(f);
   const ready=path.join(f.dir,'worker-ready');worker=runtime.execute([process.execPath,'-e',"require('node:fs').writeFileSync(process.argv[1],'ready');setInterval(()=>{},1000)",ready],{workflowId:f.state.id,signal:control.signal}).catch(error=>error);
   f.cleanup.push(async()=>{control.abort();await worker;});await until(()=>fs.existsSync(ready),'marked native worker');
   f.state.status='completed';f.state.accepted={head:f.state.base,revision:f.state.revision,coordinator:f.state.coordinator};f.state.pending=[{key:'retained'}];f.state.seen=['retained'];f.save();const before=fs.readFileSync(f.file,'utf8');
   await assert.rejects(runtime.main(['recover',f.state.id,'--reconciled','--cleanup-only']),/Workflow child remains alive/);assert.equal(fs.readFileSync(f.file,'utf8'),before);assert(fs.existsSync(history.file));
   control.abort();assert.match((await worker).message,/interrupted/);
   await runtime.main(['recover',f.state.id,'--reconciled','--cleanup-only']);const after=f.read();assert.equal(after.status,'completed');assert.deepEqual(after.accepted,f.state.accepted);assert.deepEqual(after.pending,f.state.pending);assert.deepEqual(after.seen,f.state.seen);assert.equal(after.corrections,3);assert(!fs.existsSync(history.file));assert(parent.live(intent.process));assert.equal(f.queue().length,1);
  }finally{control.abort();if(worker)await worker;await f.close();}
 });
 await test('global target mutex prevents an interleaved run claim from being overwritten by registration',async()=>{
  const f=await fixture(),rename=fs.renameSync;let running,injected=false,interleaved,error;
  try{const first=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});parent.stop(f.state.id);const second={...f.state,id:randomUUID()},dir=path.join(process.env.CX_WORKFLOW_HOME,second.id);fs.mkdirSync(dir,{mode:0o700});parent.atomic(path.join(dir,'state.json'),second);const owner=path.join(first.binding.home,'cx-parent-delivery',parent.hash(JSON.stringify([first.target.endpoint.path,first.target.threadId]))+'.json');
   fs.renameSync=function(a,b){if(b===owner&&!injected){injected=true;running=parent.run(f.state.id,f.api).catch(e=>{error=e.message;});interleaved=fs.existsSync(owner)?parent.record(owner).workflow:null;}return rename.call(fs,a,b);};await parent.register(second,f.target,runtime.captureIdentity,{authorize:true});fs.renameSync=rename;await running;running=null;assert(injected);assert.equal(interleaved,null);assert.equal(parent.record(owner).workflow,second.id);assert.match(error,/registered|busy/);assert.equal(f.queue().length,0);
  }finally{fs.renameSync=rename;if(running)await running.catch(()=>{});await f.close();}
 });
 await test('live target lock during observer initialization waits without a false recovery state',async()=>{
  const f=await fixture();let running,timer,owned;try{const registered=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});owned=path.join(registered.binding.home,'cx-parent-delivery',parent.hash(JSON.stringify([registered.target.endpoint.path,registered.target.threadId]))+'.json.lock');const push=f.world.calls.push;let held=false;f.world.calls.push=function(...rows){if(!held&&rows.some(row=>row.method==='initialize')){held=true;parent.atomic(owned,parent.processIdentity());timer=setTimeout(()=>fs.unlinkSync(owned),80);}return push.apply(this,rows);};running=parent.run(f.state.id,f.api);running.catch(()=>{});await delay(200);assert(held);assert.equal(parent.record(path.join(path.dirname(f.file),'parent.json')).status,'armed');assert.equal(parent.record(path.join(path.dirname(f.file),'parent.json')).error,null);assert.equal(f.queue().length,0);parent.stop(f.state.id);await running;running=null;}finally{clearTimeout(timer);if(owned&&fs.existsSync(owned)&&JSON.stringify(parent.record(owned))===JSON.stringify(parent.processIdentity()))fs.unlinkSync(owned);if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}
 });
 await test('a target lock that is busy for more than half a second does not break the end of the receiver',async()=>{
  const f=await fixture();let running,timer;
  try{
   const registered=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
   const owner=path.join(registered.binding.home,'cx-parent-delivery',parent.hash(JSON.stringify([registered.target.endpoint.path,registered.target.threadId]))+'.json');
   running=parent.run(f.state.id,f.api);running.catch(()=>{});
   await until(()=>f.world.calls.some(row=>row.method==='initialize'),'receiver connected');await delay(100);
   parent.atomic(owner+'.lock',parent.processIdentity());timer=setTimeout(()=>fs.unlinkSync(owner+'.lock'),900);
   parent.stop(f.state.id);await running;running=null;
   assert.equal(parent.record(path.join(path.dirname(f.file),'parent.json')).status,'stopped');assert(!fs.existsSync(owner));
  }finally{clearTimeout(timer);if(running)await running.catch(()=>{});await f.close();}
 });
 await test('a registration waits for a target lock that is busy for more than half a second',async()=>{
  const f=await fixture();let timer;
  try{
   const first=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
   const lock=path.join(first.binding.home,'cx-parent-delivery',parent.hash(JSON.stringify([first.target.endpoint.path,first.target.threadId]))+'.json.lock');
   parent.atomic(lock,parent.processIdentity());timer=setTimeout(()=>fs.unlinkSync(lock),900);
   const second=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});
   assert.notEqual(second.id,first.id);assert(!fs.existsSync(lock));
  }finally{clearTimeout(timer);await f.close();}
 });
 await test('shared notice publication heals a missed UI entry even after its state signature was seen',async()=>{
  const f=await fixture();try{process.env.CX_WORKFLOW_PROJECTION_DIR=path.join(f.dir,'projection');process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);const sessions=require('../container/cx-workflow-sessions.cjs');f.state.status='blocked';f.state.decisions='First';f.save();sessions.publish(f.state);const file=path.join(path.dirname(f.file),'parent-notices.lock');parent.atomic(file,parent.processIdentity());f.state.decisions='Second';f.save();sessions.publish(f.state);fs.unlinkSync(file);sessions.publish(f.state);const ledger=parent.record(path.join(path.dirname(f.file),'parent-notices.json')),ui=parent.record(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,f.state.id+'.outbox.json'));assert.equal(ledger.pending.length,2);assert.equal(ui.entries.length,2);assert.equal(ui.entries.at(-1).id,ledger.latest.id);assert.equal(ui.entries.at(-1).summary,'Second');assert.equal(f.queue().length,0);}finally{await f.close();}
 });
 await test('delayed and killed startup children require exact generation and safe explicit recovery',async()=>{
  const f=await fixture();let launched;try{
   await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});const dir=path.dirname(f.file),gate=path.join(f.dir,'startup-gate'),marker=path.join(f.dir,'startup-child'),fault=path.join(f.dir,'startup-fault.cjs');
   fs.writeFileSync(fault,`if(process.argv.includes('parent')){const fs=require('node:fs');fs.writeFileSync(${JSON.stringify(marker)},String(process.pid));const until=Date.now()+5000;while(!fs.existsSync(${JSON.stringify(gate)})&&Date.now()<until)Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,10);if(fs.readFileSync(${JSON.stringify(gate)},'utf8')==='kill')process.kill(process.pid,'SIGKILL');}`);
   f.cleanup.push(async()=>{try{parent.stop(f.state.id);}catch{}fs.writeFileSync(gate,'continue');const file=path.join(dir,'parent-start.json');if(fs.existsSync(file)){const s=parent.record(file);if(s.process&&parent.live(s.process)){try{process.kill(s.process.pid,'SIGKILL');}catch{}await until(()=>!parent.live(s.process),'owned startup child cleanup');}}});
   process.env.NODE_OPTIONS='--require '+fault;launched=parent.launch(f.state.id,require.resolve('../container/cx-workflow'));delete process.env.NODE_OPTIONS;await until(()=>fs.existsSync(marker),'delayed startup child');const start=parent.record(path.join(dir,'parent-start.json'));assert(start.process);assert.equal(parent.projection(f.state.id).delivery,'starting');await assert.rejects(parent.run(f.state.id,f.api),/startup unconfirmed/);await assert.rejects(parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true}),/startup/);await assert.rejects(parent.recover(f.state.id,f.api),/still alive/);
   parent.stop(f.state.id);fs.writeFileSync(gate,'continue');await until(()=>!parent.live(start.process),'stopped delayed child');assert.equal(f.queue().length,0);await parent.recover(f.state.id,f.api);await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});process.env.CX_PARENT_START_ID=start.id;await assert.rejects(parent.run(f.state.id,f.api),/startup identity/);delete process.env.CX_PARENT_START_ID;
   fs.unlinkSync(gate);fs.unlinkSync(marker);process.env.NODE_OPTIONS='--require '+fault;launched=parent.launch(f.state.id,require.resolve('../container/cx-workflow'));delete process.env.NODE_OPTIONS;await until(()=>fs.existsSync(marker),'startup kill gate');const killed=parent.record(path.join(dir,'parent-start.json'));fs.writeFileSync(gate,'kill');await until(()=>!parent.live(killed.process),'child SIGKILL before receiver record');assert.equal(parent.projection(f.state.id).delivery,'needs-recovery');assert.equal(parent.record(path.join(dir,'parent.json')).receiver,null);await assert.rejects(parent.run(f.state.id,f.api),/startup/);await parent.recover(f.state.id,f.api);assert.equal(parent.projection(f.state.id).delivery,'registered');assert.equal(f.queue().length,0);
  }finally{delete process.env.NODE_OPTIONS;delete process.env.CX_PARENT_START_ID;await f.close();}
 });
 await test('copied foreign workflow registration cannot dispatch, stop or reconcile the other target',async()=>{
  const f=await fixture();try{const first=await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true}),other={...f.state,id:randomUUID(),status:'completed'},dir=path.join(process.env.CX_WORKFLOW_HOME,other.id);fs.mkdirSync(dir,{mode:0o700});parent.atomic(path.join(dir,'state.json'),other);parent.atomic(path.join(dir,'parent.json'),first);const api={...f.api,read:id=>parent.record(path.join(process.env.CX_WORKFLOW_HOME,id,'state.json'))};await assert.rejects(parent.run(other.id,api),/workflow identity/);await assert.rejects(parent.recover(other.id,api),/workflow identity/);assert.throws(()=>parent.stop(other.id),/workflow identity/);assert.equal(f.queue().length,0);assert(!fs.existsSync(path.join(dir,'parent-stop.json')));}finally{await f.close();}
 });
 for(const stage of ['intent','effect','receipt','projection'])await test('actual SIGKILL at '+stage+' retains exact notice/action authority without replay',async()=>{const f=await fixture();try{if(stage==='projection'){process.env.CX_WORKFLOW_PROJECTION_DIR=path.join(f.dir,'projection');process.env.CX_WORKFLOW_CONTEXT='a'.repeat(64);process.env.PARENT_TEST_PROJECTION=path.join(f.dir,'projection',f.state.id+'.json');f.state.identity=runtime.captureIdentity('codex');f.save();}await parent.register(f.state,f.target,runtime.captureIdentity,{authorize:true});f.world.turns[0].status='completed';f.state.status='completed';f.state.coordinator=randomUUID();f.state.corrections=3;f.state.pending=[{key:'retained'}];f.save();const bytes=fs.readFileSync(f.file,'utf8');if(stage==='effect')fs.writeFileSync(path.join(f.dir,'queue-hold'),'hold');const killed=await killAt(f,stage),reg=parent.record(path.join(path.dirname(f.file),'parent.json')),attempt=reg.intent?.id||reg.lastReceipt.attempt;assert(attempt);await assert.rejects(parent.run(f.state.id,f.api));
  if(stage==='intent'){assert.equal(f.queue().length,0);await assert.rejects(parent.recover(f.state.id,f.api),/unknown/);assert.equal(parent.record(path.join(path.dirname(f.file),'parent.json')).intent.id,attempt);}
  else{if(stage==='effect'){await assert.rejects(parent.recover(f.state.id,f.api),/still alive/);const pid=reg.intent.process.pid;assert(killed.marked(pid));process.kill(-pid,'SIGKILL');await until(()=>!parent.live(reg.intent.process),'queue child stopped');}await parent.recover(f.state.id,f.api);assert.equal(parent.projection(f.state.id).parent.received.attempt,attempt);assert.equal(f.queue().length,1);assert(!f.queue()[0].argv.includes('--resume'));assert.equal(parent.projection(f.state.id).parent.pending,0);}
  assert.equal(fs.readFileSync(f.file,'utf8'),bytes);await killed.cleanup();
 }finally{await f.close();}});
 console.log(passed+' parent delivery checks passed; fake local native transport only');
}
if(require.main===module)main().catch(error=>{console.error(error);process.exitCode=1;});
module.exports={fixture,wire};
