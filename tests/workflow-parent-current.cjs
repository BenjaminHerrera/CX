// Fixtures must never appear in the Sessions list of the CX session running this suite.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT;
// Fake native metadata and real local peer/RPC controls; no native CLI/provider or real profile.
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),net=require('node:net'),cp=require('node:child_process');
const {randomUUID,createHash}=require('node:crypto'),{fixture}=require('./workflow-parent.cjs');
const parent=require('../container/cx-workflow-parent.cjs'),runtime=require('../container/cx-workflow'),current=require('../container/cx-workflow-parent-current.cjs');
function executable(name){for(const dir of process.env.PATH.split(path.delimiter)){const file=path.join(dir,name);try{fs.accessSync(file,fs.constants.X_OK);return file;}catch{}}throw Error('Required fixture executable unavailable');}
const python=executable('python3'),delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));let passed=0;
async function test(name,fn){await fn();console.log('PASS '+name);passed++;}
async function quiet(fn){const log=console.log;console.log=()=>{};try{return await fn();}finally{console.log=log;}}
async function until(check,label){for(let n=0;n<120;n++){if(check())return;await delay(25);}throw Error('Bounded current fixture wait: '+label);}
async function nativeFixture(){
 const f=await fixture();try{const home=process.env.CODEX_HOME;process.env.PATH+=path.delimiter+path.dirname(python);process.env.CODEX_THREAD_ID=f.thread;f.world.status='active';
 const release=path.join(home,'packages','app-server-daemon','releases','fixture'),control=path.join(home,'app-server-control'),state=path.join(home,'app-server-daemon');for(const dir of [path.join(release,'bin'),control,state])fs.mkdirSync(dir,{recursive:true,mode:0o700});
 const binary=path.join(release,'bin','codex');fs.copyFileSync(path.join(f.dir,'bin','codex'),binary);fs.chmodSync(binary,0o700);fs.writeFileSync(path.join(release,'codex-package.json'),JSON.stringify({version:'0.180.0',layoutVersion:1,target:(process.arch==='x64'?'x86_64':'aarch64')+'-unknown-linux-musl',entrypoint:'bin/codex'}));fs.symlinkSync(release,path.join(home,'packages','app-server-daemon','current'));
 const identity=parent.processIdentity(),pidFile=path.join(state,'daemon.pid');parent.atomic(pidFile,{pid:identity.pid,processIdentity:{bootId:identity.boot,startTicks:Number(identity.start)},processStartTime:'fixture',executableIdentity:{digest:[]}});
 const alias=path.join(control,'app-server-control.sock'),shared=path.join(fs.realpathSync('/tmp'),'codex-daemon-'+process.getuid()),canonical=path.join(shared,createHash('sha256').update(alias).digest('hex'));fs.mkdirSync(shared,{recursive:true,mode:0o700});const st=fs.lstatSync(shared);assert(st.isDirectory()&&!st.isSymbolicLink()&&st.uid===process.getuid()&&(st.mode&0o777)===0o700);
 await new Promise(resolve=>f.server.close(resolve));assert(!fs.existsSync(canonical));await new Promise(resolve=>f.server.listen(canonical,resolve));fs.symlinkSync(canonical,alias);
 const original={readFileSync:fs.readFileSync,realpathSync:fs.realpathSync,statSync:fs.statSync,spawnSync:cp.spawnSync};const overrides={environment:'HOME='+process.env.HOME+'\0CODEX_HOME='+home+'\0',args:[binary,'app-server','--listen','unix://','--managed-daemon','--analytics-default-enabled'],executable:binary};
 fs.readFileSync=function(file,options){if(String(file)==='/proc/'+identity.pid+'/environ')return Buffer.from(overrides.environment);if(String(file)==='/proc/'+identity.pid+'/cmdline')return Buffer.from(overrides.args.join('\0')+'\0');return original.readFileSync.call(fs,file,options);};
 fs.realpathSync=function(file,...rest){if(String(file)==='/proc/'+identity.pid+'/exe')return overrides.executable;return original.realpathSync.call(fs,file,...rest);};
 fs.statSync=function(file,...rest){if(String(file)==='/proc/'+identity.pid+'/exe')return original.statSync.call(fs,overrides.executable,...rest);return original.statSync.call(fs,file,...rest);};
 f.cleanup.push(()=>{Object.assign(fs,{readFileSync:original.readFileSync,realpathSync:original.realpathSync,statSync:original.statSync});cp.spawnSync=original.spawnSync;});
 return Object.assign(f,{home,binary,pidFile,alias,canonical,overrides,original});}catch(error){await f.close();throw error;}
}
async function register(f){return quiet(()=>runtime.main(['parent','register',f.state.id,'--current','--authorize']));}
function reg(f){return parent.record(path.join(path.dirname(f.file),'parent.json'));}
function briefFixture(f,task){const repository=path.join(f.dir,'project');fs.mkdirSync(repository);const git=args=>{const result=cp.spawnSync('git',['-C',repository,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};git(['init','-q']);fs.writeFileSync(path.join(repository,'source'),'Fixture');git(['add','.']);git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initial']);const brief={task,objective:'Fixture',repository,base:git(['rev-parse','HEAD']),platform:'codex',scope:['Fixture'],exclusions:[],constraints:[],acceptance:['Fixture'],decisions:[],actions:['implement']},file=path.join(f.dir,'brief.json');parent.atomic(file,brief);return {file,git};}
async function main(){
 await test('shared parent queues once on the bound socket after completion',async()=>{
  const f=await fixture();
  try{
   process.env.CX_CODEX_PARENT_DIR=f.dir;
   process.env.CODEX_THREAD_ID=f.thread;
   f.world.status='active';
   const socket=path.join(f.dir,f.thread);
   fs.symlinkSync(f.target.endpoint.slice(7),socket);
   await register(f);
   f.state.status='completed';
   f.save();
   f.world.turns[0].status='completed';
   f.world.status='idle';
   await parent.run(f.state.id,f.api);
   assert.equal(reg(f).status,'received');
   assert.equal(f.queue().length,1);
   const [notice]=f.queue();
   assert.equal(notice.thread,f.thread);
   assert.equal(notice.argv[notice.argv.indexOf('--remote')+1],'unix://'+socket);
  }finally{await f.close();}
 });
 await test('shared current binds the exact displayed active thread without daemon metadata',async()=>{
  const f=await fixture();
  try{
   process.env.CX_CODEX_PARENT_DIR=f.dir;
   process.env.CODEX_THREAD_ID=randomUUID();
   f.world.status='active';
   const socket=path.join(f.dir,f.thread);
   fs.symlinkSync(f.target.endpoint.slice(7),socket);
   await assert.rejects(register(f),/ENOENT/);
   process.env.CODEX_THREAD_ID=f.thread;
   f.world.status='idle';
   await assert.rejects(register(f),/exact loaded active/);
   f.world.status='active';
   await register(f);
   assert.equal(reg(f).source,'current-shared');
   assert.equal(reg(f).target.url,'unix://'+socket);
   assert.equal(reg(f).target.originTurnId,f.origin);
   fs.unlinkSync(socket);
   await assert.rejects(parent.run(f.state.id,f.api),/server is not available\. Register again/);
   assert.equal(f.queue().length,0);
  }finally{await f.close();}
 });
 await test('missing exact native ID, worker, named profile and conflicting public flags refuse before native probes',async()=>{const f=await fixture();try{const before=f.world.calls.length;for(const value of [undefined,'not-a-uuid']){if(value)process.env.CODEX_THREAD_ID=value;else delete process.env.CODEX_THREAD_ID;await assert.rejects(register(f),/owner Codex thread/);}process.env.CODEX_THREAD_ID=f.thread;process.env.CX_WORKFLOW_ID=randomUUID();await assert.rejects(register(f),/workers/);delete process.env.CX_WORKFLOW_ID;f.state.brief.profile='named';f.state.identity=runtime.captureIdentity('codex','named');f.save();await assert.rejects(register(f),/default local profile/);await assert.rejects(runtime.main(['parent','register',f.state.id,'--current','--target','missing','--authorize']),/Choose/);assert.equal(f.world.calls.length,before);assert.equal(f.queue().length,0);assert(!fs.existsSync(path.join(path.dirname(f.file),'parent.json')));}finally{await f.close();}});
 await test('alias present but PID record absent or disappearing refuses before peer/RPC without native startup',async()=>{const f=await nativeFixture();try{fs.unlinkSync(f.pidFile);await assert.rejects(register(f),/metadata missing/);assert.equal(f.world.calls.length,0);assert.equal(f.queue().length,0);assert(fs.existsSync(f.alias));}finally{await f.close();}});
 await test('public current registration binds active exact thread and main history remains unclaimed',async()=>{const f=await nativeFixture();try{await register(f);const value=reg(f);assert.equal(value.source,'current-default');assert.equal(value.target.threadId,f.thread);assert.equal(value.target.originTurnId,f.origin);assert.equal(value.nativeDaemon.daemon.pid,process.pid);assert.equal(value.nativeDaemon.package.version,'0.180.0');assert.equal(value.nativeDaemon.socket.path,f.canonical);assert.equal(f.queue().length,0);assert(!fs.existsSync(path.join(f.home,'cx-workflow-owned')));assert.deepEqual(f.read().sessions,[]);}finally{await f.close();}});
 await test('missing loaded/current origin refuses without registration or queue',async()=>{for(const mode of ['missing','notLoaded','completed']){const f=await nativeFixture();try{if(mode==='missing')f.world.missing=true;else if(mode==='notLoaded')f.world.status='notLoaded';else f.world.turns[0].status='completed';await assert.rejects(register(f),/missing|loaded|active caller/);assert.equal(f.queue().length,0);assert(!fs.existsSync(path.join(path.dirname(f.file),'parent.json')));}finally{await f.close();}}});
 await test('peer mismatch and unavailable Python refuse before first RPC without raw diagnostics',async()=>{for(const status of [1,null]){const f=await nativeFixture();try{cp.spawnSync=function(binary,args,...rest){if(args?.some(x=>String(x).endsWith('cx-workflow-parent-peer.py')))return {status,stdout:'PRIVATE_NATIVE_TEXT',stderr:'SECRET_PROC_ENV'};return f.original.spawnSync.call(cp,binary,args,...rest);};await assert.rejects(register(f),error=>/peer verification/.test(error.message)&&!error.message.includes('SECRET'));assert.equal(f.world.calls.length,0);assert.equal(f.queue().length,0);}finally{await f.close();}}});
 await test('receiver/recovery peer refusal retains binding and workflow outcome without a queue or RPC',async()=>{const f=await nativeFixture();try{await register(f);const binding=reg(f).nativeDaemon,calls=f.world.calls.length,state=fs.readFileSync(f.file,'utf8');cp.spawnSync=function(binary,args,...rest){if(args?.some(x=>String(x).endsWith('cx-workflow-parent-peer.py')))return {status:1,stdout:'PRIVATE_TEXT'};return f.original.spawnSync.call(cp,binary,args,...rest);};await assert.rejects(parent.run(f.state.id,f.api),/peer verification/);assert.equal(reg(f).status,'needs-recovery');assert.deepEqual(reg(f).nativeDaemon,binding);await assert.rejects(parent.recover(f.state.id,f.api),/peer verification/);assert.equal(fs.readFileSync(f.file,'utf8'),state);assert.equal(f.world.calls.length,calls);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('PID birth/boot, selected home, executable and unknown/duplicate flags fail before any RPC',async()=>{for(const mode of ['birth','boot','home','exe','unknown-flag','duplicate-flag']){const f=await nativeFixture();try{if(mode==='birth'||mode==='boot'){const row=parent.record(f.pidFile);if(mode==='birth')row.processIdentity.startTicks++;else row.processIdentity.bootId=randomUUID();parent.atomic(f.pidFile,row);}else if(mode==='home')f.overrides.environment='CODEX_HOME=/unrelated\0';else if(mode==='exe')f.overrides.executable=process.execPath;else f.overrides.args.push(mode==='unknown-flag'?'--PRIVATE_UNSUPPORTED':'--managed-daemon');await assert.rejects(register(f),error=>/Current Codex parent unavailable/.test(error.message)&&!error.message.includes('PRIVATE_UNSUPPORTED'));assert.equal(f.world.calls.length,0);assert.equal(f.queue().length,0);}finally{await f.close();}}});
 await test('run and recovery retain exact registration across later owner IDs and ordinary active turns',async()=>{const f=await nativeFixture();let running;try{await register(f);const bound=reg(f).nativeDaemon;process.env.CODEX_THREAD_ID=randomUUID();f.state.status='completed';f.save();running=parent.run(f.state.id,f.api);await delay(150);assert.equal(f.queue().length,0);f.world.turns[0].status='completed';const later=randomUUID();f.world.turns.unshift({id:later,status:'inProgress'});await delay(1100);assert.equal(f.queue().length,0);f.world.turns[0].status='completed';f.world.status='idle';await running;running=null;assert.equal(reg(f).status,'received');assert.equal(reg(f).lastReceipt.boundary,later);assert.deepEqual(reg(f).nativeDaemon,bound);assert.equal(f.queue().length,1);assert(!fs.existsSync(path.join(f.home,'cx-workflow-owned')));}finally{if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('record disappearance and package/selection/alias drift preserve registration and refuse run/recovery before RPC',async()=>{for(const mode of ['missing-pid','package','selection','alias']){const f=await nativeFixture();try{await register(f);const original=fs.readFileSync(path.join(path.dirname(f.file),'parent.json'),'utf8'),calls=f.world.calls.length;if(mode==='missing-pid')fs.unlinkSync(f.pidFile);else if(mode==='package')fs.appendFileSync(f.binary,'\n// changed');else if(mode==='selection'){const selection=path.join(f.home,'packages','app-server-daemon','current');fs.symlinkSync(fs.realpathSync(selection),selection+'.new');fs.renameSync(selection+'.new',selection);}else{fs.symlinkSync(f.canonical,f.alias+'.new');fs.renameSync(f.alias+'.new',f.alias);}await assert.rejects(parent.run(f.state.id,f.api),/changed|metadata missing|unavailable/);await assert.rejects(parent.recover(f.state.id,f.api),/changed|metadata missing|unavailable/);assert.equal(fs.readFileSync(path.join(path.dirname(f.file),'parent.json'),'utf8'),original);assert.equal(f.world.calls.length,calls);assert.equal(f.queue().length,0);}finally{await f.close();}}});
 await test('stopped unknown current send survives binding failure and later reconciles one receipt without replay',async()=>{const f=await nativeFixture();let running;try{await register(f);f.state.status='completed';f.save();f.world.turns[0].status='completed';f.world.status='idle';fs.writeFileSync(path.join(f.dir,'queue-hold'),'hold');running=parent.run(f.state.id,f.api);await until(()=>fs.existsSync(path.join(f.dir,'queue-effect')),'queue effect');parent.stop(f.state.id);await running;running=null;const intent=reg(f).intent;assert(intent);const pid=fs.readFileSync(f.pidFile);fs.unlinkSync(f.pidFile);await assert.rejects(parent.recover(f.state.id,f.api),/metadata missing/);assert.equal(reg(f).intent.id,intent.id);process.env.CODEX_THREAD_ID=randomUUID();fs.writeFileSync(f.pidFile,pid,{mode:0o600});await parent.recover(f.state.id,f.api);assert.equal(reg(f).lastReceipt.attempt,intent.id);assert.equal(f.queue().length,1);}finally{if(running){parent.stop(f.state.id);await running.catch(()=>{});}await f.close();}});
 await test('start current flags and missing PID prevent worktree creation or workflow handoff',async()=>{const f=await nativeFixture();try{const repo=path.join(f.dir,'project');fs.mkdirSync(repo);const git=args=>{const r=cp.spawnSync('git',['-C',repo,...args],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);return r.stdout.trim();};git(['init','-q']);fs.writeFileSync(path.join(repo,'source'),'Fixture');git(['add','.']);git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initial']);const brief={task:'current-start',objective:'Fixture',repository:repo,base:git(['rev-parse','HEAD']),platform:'codex',scope:['Fixture'],exclusions:[],constraints:[],acceptance:['Fixture'],decisions:[],actions:['implement']},file=path.join(f.dir,'brief.json');parent.atomic(file,brief);const args=['start','--brief',file,'--authorize','--parent-current'];await assert.rejects(runtime.main(args),/background/);await assert.rejects(runtime.main([...args,'--background','--parent-target','missing']),/Choose/);fs.unlinkSync(f.pidFile);const before=fs.readdirSync(process.env.CX_WORKFLOW_HOME);await assert.rejects(runtime.main([...args,'--background']),/metadata missing/);assert.deepEqual(fs.readdirSync(process.env.CX_WORKFLOW_HOME),before);assert.equal(git(['worktree','list','--porcelain']).split('worktree ').length,2);assert.equal(f.queue().length,0);}finally{await f.close();}});
 await test('public start current registers before receiver/service handoff without authorizing a native worker',async()=>{
  const f=await nativeFixture(),launch=parent.launch;let host,launched,handed;
  try{const brief=briefFixture(f,'current-handoff'),socket=path.join(f.dir,'host.sock');process.env.CX_WORKFLOW_HOST_SOCKET=socket;
   parent.launch=id=>{launched=id;const dir=path.join(process.env.CX_WORKFLOW_HOME,id),state=parent.record(path.join(dir,'state.json')),registration=parent.record(path.join(dir,'parent.json'));assert.equal(state.status,'ready');assert.equal(registration.source,'current-default');assert.equal(registration.target.threadId,f.thread);assert(fs.existsSync(state.worktree));return {status:'fixture-submitted'};};
   host=net.createServer(connection=>{let data='';connection.on('data',chunk=>data+=chunk);connection.on('end',()=>{const request=JSON.parse(data);handed=request.id;assert.equal(handed,launched);assert.equal(parent.record(path.join(process.env.CX_WORKFLOW_HOME,handed,'parent.json')).source,'current-default');connection.end(JSON.stringify({accepted:true,started:true,id:handed})+'\n');});});await new Promise(resolve=>host.listen(socket,resolve));
   await quiet(()=>runtime.main(['start','--brief',brief.file,'--parent-current','--authorize','--background']));assert(handed);assert.equal(f.queue().length,0);assert.equal(parent.record(path.join(process.env.CX_WORKFLOW_HOME,handed,'state.json')).active,null);
  }finally{parent.launch=launch;if(host)await new Promise(resolve=>host.close(resolve));await f.close();}
 });
 await test('start pins the preflight native binding and refuses replacement before worktree/receiver dispatch',async()=>{
  const f=await nativeFixture(),rename=fs.renameSync,launch=parent.launch;let workflow,called=false;
  try{const brief=briefFixture(f,'current-preflight-drift');parent.launch=()=>{called=true;throw Error('Unexpected receiver');};fs.renameSync=function(from,to){const result=rename.call(fs,from,to);if(String(to).endsWith('/state.json')){const value=parent.record(to);if(value.id!==f.state.id&&value.status==='initializing'&&!workflow){workflow=value.id;const pid=parent.record(f.pidFile);pid.processIdentity.bootId=randomUUID();parent.atomic(f.pidFile,pid);}}return result;};await assert.rejects(quiet(()=>runtime.main(['start','--brief',brief.file,'--parent-current','--authorize','--background'])),/birth changed/);assert(workflow);const state=parent.record(path.join(process.env.CX_WORKFLOW_HOME,workflow,'state.json'));assert.equal(state.status,'needs-recovery');assert(!fs.existsSync(state.worktree));assert.equal(called,false);assert.equal(f.queue().length,0);
  }finally{fs.renameSync=rename;parent.launch=launch;await f.close();}
 });
 console.log(passed+' current parent checks passed; fake native metadata and local peer/RPC only');
}
if(require.main===module)main().catch(error=>{console.error(error);process.exitCode=1;});
module.exports={nativeFixture};
