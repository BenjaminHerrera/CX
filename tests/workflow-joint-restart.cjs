#!/usr/bin/env node
'use strict';
// Selected joint producer/consumer SIGKILL windows; fake native commands only.
const fs=require('node:fs'),path=require('node:path'),cp=require('node:child_process'),assert=require('node:assert/strict');
const {randomUUID,createHash}=require('node:crypto');
const {performance}=require('node:perf_hooks'),os=require('node:os');
const SOURCE=path.resolve(__dirname,'..'),FIXTURES=path.join(__dirname,'fixtures');
let PYTHON,GIT,tempBase,sourceHashes;
function executable(name){for(const directory of (process.env.PATH||'').split(path.delimiter).filter(Boolean)){const file=path.resolve(directory,name);try{fs.accessSync(file,fs.constants.X_OK);if(fs.statSync(file).isFile())return fs.realpathSync(file);}catch{}}throw Error('Joint restart checks require existing '+name+' on PATH');}
const digest=value=>createHash('sha256').update(value).digest('hex');
const read=file=>JSON.parse(fs.readFileSync(file,'utf8'));
function atomic(file,value){const tmp=file+'.'+randomUUID(),fd=fs.openSync(tmp,'wx',0o600);try{fs.writeSync(fd,JSON.stringify(value)+'\n');fs.fsyncSync(fd);}finally{fs.closeSync(fd);}fs.renameSync(tmp,file);}
function birth(pid){try{const entry='/proc/'+pid,text=fs.readFileSync(entry+'/stat','utf8'),fields=text.slice(text.lastIndexOf(')')+2).split(' ');return {pid,ppid:Number(fields[1]),state:fields[0],start:fields[19],boot:fs.readFileSync('/proc/sys/kernel/random/boot_id','utf8').trim(),uid:fs.statSync(entry).uid};}catch(error){if(['ENOENT','ESRCH'].includes(error.code))return null;throw error;}}
function stat(pid){try{const value=birth(pid);if(!value)return null;if(value.state==='Z')return {...value,exe:null,args:[],env:[]};const entry='/proc/'+pid;return {...value,exe:fs.realpathSync(entry+'/exe'),args:fs.readFileSync(entry+'/cmdline').toString().split('\0').filter(Boolean),env:fs.readFileSync(entry+'/environ').toString().split('\0').filter(Boolean)};}catch(error){if(['ENOENT','ESRCH'].includes(error.code))return null;throw error;}}
const same=(actual,expected)=>actual&&actual.pid===expected.pid&&actual.start===expected.start&&actual.boot===expected.boot;
const sourceFiles=['container/cx-workflow','container/cx-watch','container/cx-workflow-sessions.cjs','container/cx-workflow-github.cjs','container/cx-workflow-parent.cjs'];
function sourceGuard(){for(const [name,hash]of Object.entries(sourceHashes))assert.equal(digest(fs.readFileSync(path.join(SOURCE,name))),hash,'Runtime source changed during joint fixture: '+name);}
const shortIdentity=value=>({pid:value.pid,ppid:value.ppid,start:value.start,boot:value.boot});
let globalDeadline;
async function until(predicate,label,timeout=18000){const end=Math.min(performance.now()+timeout,globalDeadline);while(!predicate()){assert(performance.now()<end,'Timed out: '+label);await new Promise(resolve=>setTimeout(resolve,10));}}
async function waitReaped(identity,label){await until(()=>{const current=birth(identity.pid);if(!current)return true;assert(same(current,identity),'PID birth changed during reap wait');return false;},label);}
// A line without its newline is still being written by another process.
function rows(file){if(!fs.existsSync(file))return [];const text=fs.readFileSync(file,'utf8');assert(Buffer.byteLength(text)<=256*1024,'Fixture evidence must remain bounded');return text.split('\n').slice(0,-1).filter(Boolean).map(JSON.parse);}
function fixtureEnvironment(config){return {
 PATH:path.dirname(config.fakeCodex),HOME:config.home,USER:'joint-fixture',LANG:'C.UTF-8',
 GIT_CONFIG_GLOBAL:'/dev/null',GIT_CONFIG_NOSYSTEM:'1',XDG_CONFIG_HOME:path.join(config.home,'config'),XDG_DATA_HOME:path.join(config.home,'data'),XDG_CACHE_HOME:path.join(config.home,'cache'),
 CODEX_HOME:path.join(config.home,'codex'),CODEX_SQLITE_HOME:path.join(config.history,'sqlite'),
 CX_AGENT:'codex',CX_ACCOUNT:'joint-fixture',CX_AUTH_MODE:'subscription',CX_WORKFLOW_HOME:config.store,CX_WORKFLOW_CODEX_HISTORY:config.history,CX_WORKFLOW_PROJECTION_DIR:config.projection,CX_WORKFLOW_CONTEXT:digest(config.directory),
 CX_JOINT_FIXTURE:config.configFile,CX_TEST_TMP:config.directory,TMPDIR:config.directory,
};}
async function createFixture(boundary){
 sourceGuard();
 const directory=fs.mkdtempSync(path.join(tempBase,'cx-joint-')),control=path.join(directory,'control'),repo=path.join(directory,'repo'),store=path.join(directory,'state'),workflow=randomUUID();
 for(const item of [control,path.join(control,'commands'),repo,store,path.join(store,workflow),'bin','home','history','projection'].map(item=>path.isAbsolute(item)?item:path.join(directory,item)))fs.mkdirSync(item,{recursive:true,mode:0o700});
 const config={directory,control,repo,store,workflow,boundary,home:path.join(directory,'home'),history:path.join(directory,'history'),projection:path.join(directory,'projection'),harnessPid:process.pid,node:process.execPath,git:GIT,runtime:SOURCE+'/container/cx-workflow',watch:SOURCE+'/container/cx-watch',hook:path.join(FIXTURES,'workflow-joint-hook.cjs'),fakeCodex:path.join(directory,'bin/codex'),configFile:path.join(directory,'config.json'),state:path.join(store,workflow,'state.json'),watchState:path.join(store,workflow,'watch.json'),spool:path.join(store,workflow,'watch-events.jsonl'),watched:path.join(directory,'watched'),nativeCalls:path.join(directory,'native.jsonl'),policy:path.join(directory,'policy.json'),releaseNative:path.join(directory,'release-native'),coordinator:randomUUID()};
 config.environment=fixtureEnvironment(config);
 const git=args=>{const result=cp.spawnSync(GIT,['-C',repo,...args],{encoding:'utf8',timeout:5000,env:config.environment});assert.equal(result.status,0,result.stderr||result.error?.message);return result.stdout.trim();};
 git(['init','-q']);git(['config','user.name','Fixture']);git(['config','user.email','fixture@example.invalid']);fs.writeFileSync(path.join(repo,'source'),'baseline\n');git(['add','.']);git(['commit','-qm','Fixture']);config.head=git(['rev-parse','HEAD']);
 fs.symlinkSync(GIT,path.join(directory,'bin/git'));fs.symlinkSync(process.execPath,path.join(directory,'bin/node'));
 fs.symlinkSync(executable('flock'),path.join(directory,'bin/flock'));
 fs.writeFileSync(config.fakeCodex,'#!/usr/bin/env node\nrequire('+JSON.stringify(path.join(FIXTURES,'workflow-joint-native.cjs'))+');\n',{mode:0o700});
 for(const name of ['gh','claude'])fs.writeFileSync(path.join(directory,'bin',name),'#!/usr/bin/env node\nrequire("node:fs").appendFileSync('+JSON.stringify(path.join(directory,'unexpected-transport'))+', '+JSON.stringify(name+'\n')+');process.exit(42);\n',{mode:0o700});
 atomic(config.policy,{action:'wait',hold:false});fs.writeFileSync(config.watched,'baseline\n');atomic(config.configFile,config);
 const original={...process.env};let identity;
 try{for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,config.environment);identity=require(config.runtime).captureIdentity('codex');}finally{for(const key of Object.keys(process.env))delete process.env[key];Object.assign(process.env,original);}
 const state={id:workflow,identity,revision:2,base:config.head,worktree:repo,brief:{task:'joint-'+workflow,objective:'Joint local producer/consumer recovery fixture',repository:repo,base:config.head,platform:'codex',scope:['Fixture only'],exclusions:['No external transports'],constraints:[],acceptance:['Exact stable event delivered once'],decisions:[],actions:['implement'],checks:[],watch:['file','--path',config.watched,'--interval','10','--debounce','0']},status:'ready',next:'review',coordinator:null,decisions:'',corrections:3,implemented:true,pending:[],seen:[],active:null};atomic(config.state,state);
 let supervisor,supervisorExit,cleaned=false;const jobs=new Map(),known=new Map();
 const current=()=>read(config.state),events=()=>rows(config.spool).filter(event=>event.event==='changed'),calls=()=>rows(config.nativeCalls);
 function owned(pid,expected){const value=stat(pid);if(!value)return null;if(expected)assert(same(value,expected),'PID birth changed before fixture signal');assert.equal(value.uid,process.getuid());if(value.state==='Z'){assert(expected&&same(value,expected),'Unrecorded zombie cannot authorize cleanup');return value;}assert(value.env.includes('CX_JOINT_FIXTURE='+config.configFile),'Foreign fixture context');
  const nodeRole=value.exe===fs.realpathSync(process.execPath)&&[config.runtime,config.watch,config.fakeCodex].some(name=>value.args.includes(name));
  const gitRole=value.exe===fs.realpathSync(GIT)&&fs.realpathSync('/proc/'+pid+'/cwd')===repo;
  assert(nodeRole||gitRole,'Foreign fixture executable/role');
  if(value.args.includes(config.runtime))assert(value.args.includes(workflow),'Foreign runtime workflow argument');
  if(value.args.includes(config.watch)||value.args.includes(config.fakeCodex))assert(value.env.includes('CX_WORKFLOW_ID='+workflow),'Missing workflow child marker');
  known.set(pid,shortIdentity(value));return value;
 }
 function discover(){const values=[];values.unknown=[];for(const entry of fs.readdirSync('/proc').filter(value=>/^\d+$/.test(value))){const pid=Number(entry);if(pid===supervisor?.pid||pid===process.pid)continue;let environment;try{environment=fs.readFileSync('/proc/'+pid+'/environ').toString().split('\0');}catch(error){if(['ENOENT','ESRCH','EACCES','EPERM'].includes(error.code))continue;throw error;}if(environment.includes('CX_JOINT_FIXTURE='+config.configFile)){try{const value=owned(pid);if(value)values.push(value);}catch(error){values.unknown.push({pid,error:error.message});}}}return values;}
 function signal(pid,value,kind='SIGKILL'){const actual=owned(pid,value);if(actual&&actual.state!=='Z')try{process.kill(pid,kind);}catch(error){if(error.code!=='ESRCH')throw error;}}
 async function stopWatcher(identity,metadataRegression=false){
  if(!metadataRegression){signal(identity.pid,identity);await waitReaped(identity,'original producer reaped');return null;}
  function verifySupervisor(expected){const current=stat(supervisor.pid);assert(current);if(expected)assert(same(current,expected),'Subreaper birth changed');assert.equal(current.uid,process.getuid());assert.equal(current.ppid,process.pid);assert.equal(current.exe,fs.realpathSync(PYTHON));assert(current.args.includes(path.join(FIXTURES,'workflow-joint-subreaper.py'))&&current.args.includes(config.configFile));assert(current.env.includes('CX_JOINT_FIXTURE='+config.configFile));return current;}
  const keeper=verifySupervisor(),watcher=owned(identity.pid,identity);assert.equal(watcher.ppid,keeper.pid);const statPath='/proc/'+identity.pid+'/stat',snapshot=fs.readFileSync(statPath,'utf8'),receipt=path.join(control,'reaped-'+identity.pid+'.json');assert(!fs.existsSync(receipt));
  const originalRead=fs.readFileSync,originalRealpath=fs.realpathSync;let held=false,waiting,stale=true,denied=0;
  const details=new Set(['/proc/'+identity.pid+'/exe','/proc/'+identity.pid+'/cmdline','/proc/'+identity.pid+'/environ']);
  const unavailable=file=>{denied++;throw Object.assign(Error('Fixture teardown detail unavailable'),{code:'EACCES',path:String(file)});};
  try{
   verifySupervisor(keeper);supervisor.kill('SIGSTOP');held=true;await until(()=>{const current=birth(keeper.pid);assert(same(current,keeper));return current.state==='T';},'subreaper held before watcher kill');
   signal(identity.pid,identity);await until(()=>{const current=birth(identity.pid);assert(same(current,identity));return current.state==='Z';},'verified watcher becomes unreaped zombie');
   // Reproduce a successful pre-kill stat followed by denied teardown details.
   // This fault is confined to this fixture process and exact already-killed PID.
   fs.readFileSync=function(file,...args){if(String(file)===statPath&&stale){stale=false;return args[0]==='utf8'?snapshot:Buffer.from(snapshot);}if(details.has(String(file)))return unavailable(file);return originalRead.call(fs,file,...args);};
   fs.realpathSync=function(file,...args){if(details.has(String(file)))return unavailable(file);return originalRealpath.call(fs,file,...args);};
   assert.throws(()=>stat(identity.pid),error=>error.code==='EACCES','Former rich-reader reap path must fail deterministically');assert(denied>0);const before=denied;let finished=false;
   waiting=waitReaped(identity,'original producer actually reaped with unavailable details').then(()=>{finished=true;});waiting.catch(()=>{});
   await new Promise(resolve=>setTimeout(resolve,50));assert(!finished,'A live PID entry or zombie must not count as reaped');assert.equal(birth(identity.pid).state,'Z');
   verifySupervisor(keeper);supervisor.kill('SIGCONT');held=false;await waiting;
   await until(()=>fs.existsSync(receipt),'exact original watcher reap receipt');const reaped=read(receipt);assert.equal(reaped.pid,identity.pid);assert.equal(reaped.returncode,-9);assert.equal(denied,before,'Birth-only wait must not read teardown details');
   return {oldRichReaderRejected:true,waitedForZombieReap:true,reapedPid:reaped.pid,metadataDenied:denied};
  }finally{
   fs.readFileSync=originalRead;fs.realpathSync=originalRealpath;
   if(held){verifySupervisor(keeper);supervisor.kill('SIGCONT');}
   if(waiting)await waiting.catch(()=>{});
  }
 }
 async function command(action,{fault=false,cleanupOnly=false,wait=true}={}){
  sourceGuard();assert(supervisor&&!supervisorExit.done,'Fixture supervisor is not alive');
  const id=randomUUID();atomic(path.join(control,'commands',id+'.json'),{id,action,fault,cleanupOnly});
  await until(()=>fs.existsSync(path.join(control,id+'.started.json')),'start '+action);const identity=read(path.join(control,id+'.started.json'));known.set(identity.pid,identity);const job={id,identity,action};jobs.set(id,job);
  if(wait)return finish(job);return job;
 }
 async function finish(job,expected=0){await until(()=>fs.existsSync(path.join(control,job.id+'.exit.json')),'exit '+job.action,22000);const result=read(path.join(control,job.id+'.exit.json'));if(expected!==null)assert.equal(result.returncode,expected,fs.readFileSync(path.join(control,job.id+'.log'),'utf8'));return result;}
 async function cleanup(){if(cleaned)return;cleaned=true;let failure;
  try{
   const found=discover();if(found.unknown.length)atomic(path.join(control,'unknown-processes.json'),found.unknown);for(const value of found)signal(value.pid,value);
   atomic(path.join(control,'stop.json'),{});
   if(supervisor){let timer;try{const code=await Promise.race([supervisorExit,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Subreaper cleanup timed out')),7000);})]);assert.equal(code,0,'Subreaper failed');}finally{clearTimeout(timer);}}
   for(const [pid,identity]of known)assert(!same(birth(pid),identity),'Fixture process remains after subreaper cleanup');const remaining=discover();assert.equal(remaining.length,0);assert.equal(remaining.unknown.length,0,'Unknown fixture context was preserved; manual reconciliation required');
   assert(fs.existsSync(path.join(control,'supervisor-clean.json')),'Missing subreaper cleanup receipt');
   for(const name of ['consumer.lock','recovery.lock']){const lock=path.join(store,workflow,name);if(fs.existsSync(lock)){const owner=Number(fs.readFileSync(lock,'utf8'));assert(known.has(owner)&&!same(birth(owner),known.get(owner)),'Cannot reconcile foreign/active fixture lock');fs.unlinkSync(lock);}}
  }catch(error){failure=error;}finally{
   if(supervisor&&supervisor.exitCode===null&&supervisor.signalCode===null){for(const value of discover())signal(value.pid,value);atomic(path.join(control,'stop.json'),{});let timer;try{await Promise.race([supervisorExit,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('Subreaper remains alive; fixture retained')),7000);})]);}finally{clearTimeout(timer);}}
  }
  if(failure)throw failure;
 }
 try{
  supervisor=cp.spawn(PYTHON,['-B',path.join(FIXTURES,'workflow-joint-subreaper.py'),config.configFile],{env:config.environment,stdio:['ignore','ignore','pipe']});let stderr='';supervisor.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-8192);});
  supervisorExit=new Promise((resolve,reject)=>{supervisor.once('error',reject);supervisor.once('exit',code=>{supervisorExit.done=true;if(code!==0)console.error(stderr);resolve(code);});});supervisorExit.catch(()=>{});
  await until(()=>fs.existsSync(path.join(control,'supervisor-ready.json')),'subreaper ready');
  return {config,current,events,calls,owned,signal,stopWatcher,command,finish,cleanup,known,git,remove(){assert(cleaned);const remaining=discover();assert.equal(remaining.length,0);assert.equal(remaining.unknown.length,0);assert.equal(path.dirname(fs.realpathSync(directory)),fs.realpathSync(tempBase));assert(path.basename(directory).startsWith('cx-joint-'));fs.rmSync(directory,{recursive:true,force:true});}};
 }catch(error){try{await cleanup();}catch(cleanupError){throw new AggregateError([error,cleanupError],'Fixture setup and cleanup failed; evidence retained at '+directory);}throw error;}
}
function stable(state,before){for(const key of ['coordinator','revision','corrections','identity','decisions'])assert.deepEqual(state[key],before[key],key+' changed during recovery');}
function assertClaims(f,present){const root=path.join(f.config.history,'cx-workflow-owned');const claims=fs.existsSync(root)?fs.readdirSync(root).filter(name=>name.endsWith('.json')).map(name=>read(path.join(root,name))).filter(row=>row.workflowId===f.config.workflow):[];assert.equal(claims.length,present?1:0);}
async function initialCrash(f){
 const job=await f.command('run',{fault:true,wait:false});
 await until(()=>f.current().status==='waiting'&&!f.current().active&&f.current().watcher&&fs.existsSync(f.config.watchState)&&read(f.config.watchState).snapshot.initialized,'quiet runtime-owned producer');
 const before=f.current(),watcher=f.owned(before.watcher);assert.equal(watcher.ppid,job.identity.pid);assert.equal(before.consumer,job.identity.pid);assert.equal(before.coordinator,f.config.coordinator);assert.equal(f.calls().length,1);
 await new Promise(resolve=>setTimeout(resolve,1200));assert.equal(f.calls().length,1,'Quiet wait must not invoke models');
 if(f.config.boundary==='producer'){f.signal(job.identity.pid,job.identity,'SIGSTOP');await until(()=>{const current=birth(job.identity.pid);assert(same(current,job.identity));return current.state==='T';},'consumer stopped before producer event');}
 fs.appendFileSync(f.config.watched,'CHANGED_DURABLE_JOINT\n');
 const marker=f.config.boundary==='producer'?'producer-spool':'producer-queue';
 await until(()=>fs.existsSync(path.join(f.config.control,marker+'.json')),'original producer '+marker,18000);
 const producer=read(path.join(f.config.control,marker+'.json'));assert(same(f.owned(before.watcher,watcher),producer.identity));await until(()=>{const current=birth(before.watcher);assert(same(current,watcher));return current.state==='T';},'original producer barrier stop');
 const delivery=producer.delivery,key=digest(delivery.deliveryId);assert.equal(delivery.event,'changed');assert.equal(delivery.target,f.config.watched);assert(delivery.deliveryId);assert.equal(f.events().filter(row=>row.deliveryId===delivery.deliveryId).length,1);
 if(f.config.boundary==='producer'){
  assert(!fs.existsSync(path.join(f.config.control,'producer-stdout.json')));assert(read(f.config.watchState).queue.some(row=>row.deliveryId===delivery.deliveryId));assert(!f.current().seen.includes(key));assert.equal(f.current().pending.length,0);f.signal(job.identity.pid,job.identity);
 }else{
  await until(()=>fs.existsSync(path.join(f.config.control,'consumer-'+f.config.boundary+'.json')),'consumer full-fsync boundary');assert.equal(read(f.config.watchState).queue.length,0);
  // Only a live consumer queues controls. Kill it before it can consume the request.
  await until(()=>f.owned(job.identity.pid,job.identity).state==='T','consumer barrier stop');
  const control=f.config.boundary==='pending'?'pause':'cancel';
  await f.command(control);assert.equal(read(path.join(path.dirname(f.config.state),'control.json')).action,control);
  f.signal(job.identity.pid,job.identity);
 }
 assert.equal((await f.finish(job,null)).returncode,-9,'Original consumer must die by SIGKILL');assert.equal(f.calls().length,1,'No native dispatch at chosen crash boundary');
 if(f.config.boundary==='producer'){
  const recovery=await f.command('recover',{wait:false}),result=await f.finish(recovery,null);assert.notEqual(result.returncode,0,'Live marked watcher must refuse recovery');const log=fs.readFileSync(path.join(f.config.control,recovery.id+'.log'),'utf8');assert.match(log,/child remains alive|watcher is still alive/);
 }
 return {consumer:job.identity,producer:shortIdentity(watcher)};
}
async function exercise(boundary){
 const f=await createFixture(boundary);let evidence,success=false;
 try{
  const original=await initialCrash(f);
  const interrupted=f.current(),watcher=f.owned(interrupted.watcher),producerMarker=read(path.join(f.config.control,(boundary==='producer'?'producer-spool':'producer-queue')+'.json'));
  const delivery=producerMarker.delivery,key=digest(delivery.deliveryId),originalRow=boundary==='active'?interrupted.active.events.find(row=>row.key===key):boundary==='pending'?interrupted.pending.find(row=>row.key===key):null;
  if(boundary==='active'){assert.equal(interrupted.pending.length,0);assert.equal(interrupted.active.events.length,1);assert(!interrupted.active.pid);}
  if(boundary!=='producer'){assert.equal(interrupted.seen.filter(value=>value===key).length,1);assert(originalRow);assert.deepEqual(originalRow.event,delivery);}
  const reapProof=await f.stopWatcher(watcher,boundary==='active');
  const dirty=path.join(f.config.repo,'dirty-fixture');fs.writeFileSync(dirty,'Preserve this interrupted work exactly\n');const dirtyBytes=fs.readFileSync(dirty);
  await f.command('recover');const recovered=f.current();stable(recovered,interrupted);assert.equal(recovered.active,null);assert.equal(fs.readFileSync(dirty).compare(dirtyBytes),0);assert.equal(f.calls().length,1);assert.equal(recovered.pending.length,boundary==='producer'?0:1);
  if(originalRow)assert.deepEqual(recovered.pending[0],originalRow);assert.equal(recovered.seen.filter(value=>value===key).length,boundary==='producer'?0:1);
  fs.unlinkSync(dirty);atomic(f.config.policy,{action:'approve',hold:boundary==='producer'});
  const resumed=await f.command('run',{wait:false});
  if(boundary==='producer'){
   await until(()=>f.events().filter(row=>row.deliveryId===delivery.deliveryId).length===2&&f.calls().length===2&&read(f.config.watchState).queue.length===0,'stable producer replay plus one held native dispatch');
   const replacement=f.current().watcher;assert(replacement&&replacement!==watcher.pid);f.owned(replacement);assert.equal(read(f.config.watchState).queue.length,0);fs.writeFileSync(f.config.releaseNative,'release');await f.finish(resumed);
  }else{
   await f.finish(resumed);assert.equal(f.current().status,boundary==='pending'?'paused':'cancelled');assert.equal(f.calls().length,1,'Stopped control must veto native dispatch');assert.equal(f.current().consumer,null);assert.equal(f.current().watcher,null);
   if(boundary==='pending'){assertClaims(f,true);await f.command('resume');}else{
    assertClaims(f,false);for(const action of ['run','resume']){const job=await f.command(action,{wait:false});assert.notEqual((await f.finish(job,null)).returncode,0);}await f.command('recover',{cleanupOnly:true});assert.equal(f.current().status,'cancelled');
   }
  }
  const result=f.current();assert.equal(result.coordinator,interrupted.coordinator);assert.equal(result.revision,2);assert.equal(result.corrections,3);assert.equal(result.consumer,null);assert.equal(result.watcher,null);
  const turns=f.calls().slice(1);
  if(boundary==='active'){assert.equal(result.status,'cancelled');assert.equal(turns.length,0);assert(!result.accepted);assert.equal(result.pending.length,1);assert.deepEqual(result.pending[0],originalRow);}else{
   assert.equal(result.status,'completed');assert.equal(result.accepted.head,f.config.head);assert.equal(turns.length,1);assert.equal(turns[0].id,interrupted.coordinator);assert.equal(turns[0].events.length,1);assert.deepEqual(turns[0].events[0].event,delivery);assert.equal(turns[0].events[0].key,key);assert.equal(result.pending.length,0);
  }
  assert.equal(result.seen.filter(value=>value===key).length,1);assertClaims(f,false);assert(!fs.existsSync(path.join(f.config.directory,'unexpected-transport')));
  for(const name of ['consumer.lock','recovery.lock'])assert(!fs.existsSync(path.join(path.dirname(f.config.state),name)));
  const eventActions=rows(path.join(path.dirname(f.config.state),'events.jsonl')).filter(row=>row.kind==='action-start'&&row.eventKeys?.includes(key));assert.equal(eventActions.length,boundary==='active'?0:1);assert.equal(new Set(eventActions.map(row=>row.id)).size,eventActions.length);
  const snapshot=value=>({status:value.status,pending:value.pending.map(row=>row.key),seen:[...value.seen],active:value.active?{id:value.active.id,eventKeys:value.active.eventKeys}:null});
  evidence={case:boundary,workflow:f.config.workflow,originalConsumer:original.consumer,originalProducer:original.producer,deliveryId:delivery.deliveryId,key,producerQueuedBeforeAck:boundary==='producer',spoolCopies:f.events().filter(row=>row.deliveryId===delivery.deliveryId).length,crashed:snapshot(interrupted),recovered:snapshot(recovered),final:snapshot(result),eventActionIds:eventActions.map(row=>row.id),coordinator:result.coordinator,revision:result.revision,corrections:result.corrections,nativeEventTurns:turns.length,status:result.status,dirtyBytesPreserved:true,quietModelCalls:0,gitHubCalls:0,reapProof,cleanup:false};success=true;
  if(boundary==='active')throw Object.assign(Error('Deliberate fixture assertion-failure cleanup exercise'),{fixtureCleanupExercise:true});
 }catch(error){if(!error.fixtureCleanupExercise||!success)throw error;}finally{await f.cleanup();if(success){evidence.cleanup=true;f.remove();}}
 return evidence;
}
async function runJoint(){
 assert.equal(process.platform,'linux','Joint restart checks require Linux /proc and a stdlib subreaper');
 PYTHON=executable('python3');GIT=executable('git');fs.accessSync('/usr/bin/env',fs.constants.X_OK);
 tempBase=path.resolve(process.env.CX_TEST_TMP||os.tmpdir());fs.mkdirSync(tempBase,{recursive:true,mode:0o700});
 sourceHashes=Object.fromEntries(sourceFiles.map(name=>[name,digest(fs.readFileSync(path.join(SOURCE,name)))]));
 process.umask(0o077);globalDeadline=performance.now()+150000;
 const unrelated=[];const results=[];
 function spawnUnrelated(argv,nondumpable=false){
  const child=cp.spawn(argv[0],argv.slice(1),{env:{PATH:'/usr/bin:/bin',HOME:'/nonexistent',CX_WORKFLOW_ID:randomUUID(),CX_JOINT_UNRELATED:nondumpable?'nondumpable':'normal'},stdio:nondumpable?['ignore','pipe','pipe']:'ignore'}),record={child,identity:null,ready:!nondumpable,error:null};
  record.started=new Promise((resolve,reject)=>{child.once('error',reject);child.once('spawn',()=>{try{record.identity=birth(child.pid);assert(record.identity);resolve();}catch(error){reject(error);}});});record.started.catch(()=>{});
  record.exited=new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',code=>{if(!record.ready)record.error=Error('Nondumpable fixture exited before ready: '+code);resolve(code);});});record.exited.catch(()=>{});
  if(nondumpable){let output='',stderr='';child.stdout.on('data',chunk=>{output+=chunk;if(output==='ready\n')record.ready=true;else if(output.length>=6)record.error=Error('Invalid nondumpable fixture ready handshake');});child.stderr.on('data',chunk=>{stderr=(stderr+chunk).slice(-2048);record.error=Error('Nondumpable fixture failed: '+stderr);});}
  unrelated.push(record);return record;
 }
 try{
  const normal=spawnUnrelated([process.execPath,'-e','setInterval(()=>{},1000)']);await normal.started;
  const script="import ctypes,time\nlib=ctypes.CDLL(None,use_errno=True)\nassert lib.prctl(4,0,0,0,0)==0\nassert lib.prctl(3,0,0,0,0)==0\nprint('ready',flush=True)\nwhile True: time.sleep(1)\n";
  const protectedChild=spawnUnrelated([PYTHON,'-B','-u','-c',script],true);await protectedChild.started;
  await until(()=>{if(protectedChild.error)throw protectedChild.error;return protectedChild.ready;},'nondumpable unrelated ready handshake',5000);
  let nondumpableEnvironmentDenied=false;try{fs.readFileSync('/proc/'+protectedChild.identity.pid+'/environ');}catch(error){if(!['EACCES','EPERM'].includes(error.code))throw error;nondumpableEnvironmentDenied=true;}
  if(!nondumpableEnvironmentDenied)console.log('SKIP kernel /proc denial assertion: this host can inspect the nondumpable child; all three recovery cases remain required');
  for(const boundary of ['producer','pending','active']){results.push(await exercise(boundary));for(const record of unrelated){const current=birth(record.child.pid);assert(same(current,record.identity)&&!['Z','X'].includes(current.state),'Fixture cleanup touched unrelated process');}console.log('PASS joint restart '+boundary);}
  sourceGuard();console.log('3 joint watcher/consumer restart checks passed; fake native only, no GitHub/provider transport');return {sourceHashes,results,unrelatedPreserved:true,nondumpablePreserved:true,nondumpableEnvironmentDenied,elapsedMs:150000-(globalDeadline-performance.now())};
 }finally{
  await Promise.all(unrelated.map(async record=>{await record.started.catch(()=>{});if(record.identity&&same(birth(record.child.pid),record.identity))record.child.kill('SIGKILL');await record.exited;assert(!same(birth(record.child.pid),record.identity),'Unrelated fixture child must be reaped');}));
 }
}
if(require.main===module){if(process.argv.length!==2){console.error('Usage: node tests/workflow-joint-restart.cjs');process.exitCode=1;}else runJoint().catch(error=>{console.error(error.stack||error.message);process.exitCode=1;});}
module.exports={runJoint};
