// Fixtures must never appear in the Sessions list of the CX session running this suite.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT;
// Offline authority, ownership and recovery checks. No native CLI/model calls.
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawnSync,spawn}=require('node:child_process'),{randomUUID,createHash}=require('node:crypto');
const batch=require('../container/cx-workflow-native-batch.cjs'),native=require('../container/cx-workflow-native-spawn.cjs'),common=require('../container/cx-workflow-parent.cjs'),runtime=require('../container/cx-workflow');
const root=fs.mkdtempSync(path.join(process.env.CX_TEST_TMP||os.tmpdir(),'cx-batch-')),saved={...process.env};let count=0;
async function check(name,fn){await fn();count++;console.log('PASS '+name);}
const run=(cwd,args)=>{const r=spawnSync('git',['-C',cwd,...args],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);return r.stdout.trim();};
function fixture({analysis=false,platform='codex'}={}){
  const workflow=randomUUID(),action=randomUUID(),coordinator=randomUUID(),worktree=path.join(root,workflow,'repo'),directory=path.join(root,workflow,'native-'+action);fs.mkdirSync(worktree,{recursive:true});fs.mkdirSync(directory,{mode:0o700});run(worktree,['init','-q']);fs.writeFileSync(worktree+'/first.txt','first');fs.writeFileSync(worktree+'/second.txt','second');fs.writeFileSync(worktree+'/analysis.txt','analysis');run(worktree,['add','.']);run(worktree,['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','Initialize']);
  const rows=[{name:'first',mode:analysis?'analysis':'implementation',files:['first.txt'],instructions:'OWN_FIRST_FOCUSED'},{name:'second',mode:'analysis',files:['second.txt'],instructions:'OWN_SECOND_FOCUSED'}],head=run(worktree,['rev-parse','HEAD']);
  const state={id:workflow,revision:1,coordinator,corrections:2,status:'ready',worktree,identity:{selected:'fixture'},brief:{platform,workers:{dispatch:'native',hookAuthorization:'authorize',maxConcurrent:2}},active:{id:action,phase:'implement',head,assignments:rows}};
  const args=runtime.batchArguments(state,{head,decisions:'Accepted decision'}),config={schema:1,platform,workflow,workflowDirectory:path.dirname(directory),action,revision:1,head,coordinator,corrections:2,worktree,briefDigest:native.digest(state.brief),identityDigest:native.digest(state.identity),launcher:common.processIdentity(),phase:'implement',batch:{assignments:rows,slots:args.map(row=>({name:row.name,argumentsDigest:native.digest(row.args),...(platform==='claude'?{}:{envelopeDigest:native.envelope(row.args)})}))}},file=path.join(directory,'config.json');
  const save=()=>{common.atomic(file,config);common.atomic(path.join(config.workflowDirectory,'state.json'),state);};save();
  const event=i=>({hook_event_name:'PreToolUse',tool_name:platform==='claude'?'Agent':native.TOOL,session_id:coordinator,tool_use_id:'tool_'+i,tool_input:args[i].args});
  return {state,config,file,rows,args,save,event,git:args=>run(worktree,args),commit:()=>run(worktree,['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qam','Worker Change'])};
}
async function children(f){const ids=[];for(let i=0;i<2;i++){await batch.pretool(f.config,f.file,f.event(i));const id=randomUUID();await batch.start(f.config,f.file,id);ids.push(id);}return ids;}
function mergedHistory({analystResolution=false}={}){
  const f=fixture(),main=f.git(['branch','--show-current']);
  f.git(['config','user.name','Fixture']);f.git(['config','user.email','fixture@example.invalid']);
  f.rows[0].files.push('writer-a.txt','writer-b.txt','writer-c.txt');
  const commitFile=(name,text)=>{fs.writeFileSync(path.join(f.state.worktree,name),text);f.git(['add','--',name]);f.git(['commit','-qm','Owned Branch Change']);};
  f.git(['branch','side-a']);commitFile('writer-a.txt','a');
  f.git(['checkout','-q','side-a']);commitFile('writer-b.txt','b');
  f.git(['checkout','-q',main]);f.git(['merge','--no-ff','--no-commit','side-a']);
  if(analystResolution){fs.writeFileSync(f.state.worktree+'/second.txt','merge resolution changed analyst file');f.git(['add','--','second.txt']);}
  f.git(['commit','-qm','First Merge']);
  f.git(['checkout','-qb','side-b',f.config.head]);commitFile('writer-c.txt','c');
  f.git(['checkout','-q',main]);f.git(['merge','--no-ff','--no-commit','side-b']);
  if(analystResolution){fs.writeFileSync(f.state.worktree+'/second.txt','second');f.git(['add','--','second.txt']);}
  f.git(['commit','-qm','Second Merge']);return f;
}
// B edits the analyst file, R restores it and O makes the owned change.
function restoredHistory(){
  const f=fixture(),at=()=>f.git(['rev-parse','HEAD']);
  fs.writeFileSync(f.state.worktree+'/second.txt','analyst file changed');f.commit();const B=at();
  fs.writeFileSync(f.state.worktree+'/second.txt','second');f.commit();const R=at();
  fs.writeFileSync(f.state.worktree+'/first.txt','writer changed');f.commit();
  assert.equal(f.git(['diff','--name-only',f.config.head,'HEAD']),'first.txt');return {f,B,R,O:at()};
}
const gitPath=(f,name)=>path.resolve(f.state.worktree,f.git(['rev-parse','--git-path',name]));
// Point one commit-graph entry's first parent at another commit and reseal it.
function forgeGraphParent(f,commit,parent){
  f.git(['commit-graph','write','--reachable']);const file=gitPath(f,'objects/info/commit-graph'),buf=Buffer.from(fs.readFileSync(file)),chunk={};
  for(let i=0;i<=buf[6];i++)chunk[buf.toString('latin1',8+12*i,12+12*i)]=Number(buf.readBigUInt64BE(12+12*i));
  const count=buf.readUInt32BE(chunk.OIDF+1020),position=oid=>{for(let i=0;i<count;i++)if(buf.toString('hex',chunk.OIDL+20*i,chunk.OIDL+20*i+20)===oid)return i;throw Error('missing graph commit');};
  buf.writeUInt32BE(position(parent),chunk.CDAT+36*position(commit)+20);createHash('sha1').update(buf.subarray(0,buf.length-20)).digest().copy(buf,buf.length-20);
  fs.chmodSync(file,0o644);fs.writeFileSync(file,buf);
}
// Owner abandonment drives the real recover CLI against a full workflow state.
// The launcher is a real process that has exited and been reaped.
async function sleeper(env={}){const child=spawn('sleep',['30'],{detached:true,stdio:'ignore',env:{...process.env,...env}});await new Promise(r=>child.once('spawn',r));const identity=common.processIdentity(child.pid),exited=new Promise(r=>child.once('exit',r));return {identity,stop:async()=>{try{process.kill(-child.pid,'SIGKILL');}catch{}await exited;}};}
// A same-user process whose environment cannot be read, like ssh-agent.
async function nondumpable(){const child=spawn('python3',['-c','import ctypes,time;ctypes.CDLL(None).prctl(4,0,0,0,0);print("ready",flush=True);time.sleep(30)'],{detached:true,stdio:['ignore','pipe','ignore']});await new Promise((resolve,reject)=>{child.stdout.on('data',resolve);child.once('exit',()=>reject(Error('non-dumpable fixture exited')));});const exited=new Promise(r=>child.once('exit',r));assert.throws(()=>fs.readFileSync('/proc/'+child.pid+'/environ'),/EACCES|EPERM/);return {stop:async()=>{try{process.kill(-child.pid,'SIGKILL');}catch{}await exited;}};}
// A launcher that leaves a non-dumpable descendant in its session after it dies.
async function generationWithDescendant(){
  const child=spawn('python3',['-c','import ctypes,os,time\nif os.fork()==0:\n os.setpgid(0,0);ctypes.CDLL(None).prctl(4,0,0,0,0);print("ready",os.getpid(),flush=True);time.sleep(60)\nelse:\n time.sleep(60)'],{detached:true,stdio:['ignore','pipe','ignore']});
  const line=await new Promise((resolve,reject)=>{let out='';child.stdout.on('data',chunk=>{out+=chunk;if(out.includes('\n'))resolve(out.trim());});child.once('exit',()=>reject(Error('generation fixture exited')));});
  const descendant=Number(line.split(' ')[1]),identity=common.processIdentity(child.pid),exited=new Promise(r=>child.once('exit',r));process.kill(child.pid,'SIGKILL');await exited;
  const gone=()=>{try{return fs.readFileSync('/proc/'+descendant+'/stat','utf8').split(') ')[1][0]==='Z';}catch{return true;}};
  return {identity,descendant,stop:async()=>{try{process.kill(descendant,'SIGKILL');}catch{}for(let i=0;i<6000&&!gone();i++)await new Promise(r=>setTimeout(r,10));assert(gone());}};
}
// Deterministic exec-transition race: one process's environment reads back empty.
function emptyEnviron(pid,times){const original=fs.readFileSync;let left=times;fs.readFileSync=function(file,...rest){if(file==='/proc/'+pid+'/environ'&&left!==0){if(left>0)left--;return Buffer.alloc(0);}return original.call(this,file,...rest);};return ()=>{fs.readFileSync=original;};}
// A fake Codex app-server answering only the read-only completion RPCs from a JSON file.
const FAKE_APP_SERVER="const fs=require('fs');let buffer='';process.stdin.on('data',chunk=>{buffer+=chunk;while(buffer.includes('\\n')){const n=buffer.indexOf('\\n'),line=buffer.slice(0,n);buffer=buffer.slice(n+1);const m=JSON.parse(line);if(m.id===undefined)continue;const d=JSON.parse(fs.readFileSync(process.env.CX_FAKE_APP_SERVER,'utf8'));let result={};if(m.method==='thread/read')result={thread:d.threads[m.params.threadId]};if(m.method==='thread/turns/list')result=d.turns[m.params.threadId];process.stdout.write(JSON.stringify({id:m.id,result})+'\\n');}});";
const processIdentityLive=identity=>{const now=common.processIdentity(identity.pid);return !!now&&!now.zombie&&now.start===identity.start;};
async function recoverable(options={}){
  process.env.CX_AGENT=options.platform||'codex';process.env.CX_WORKFLOW_HOME=root;
  const f=fixture(options),gone=await sleeper();await gone.stop();
  f.state.identity=runtime.captureIdentity(f.state.brief.platform,null);f.config.identityDigest=native.digest(f.state.identity);f.config.launcher=gone.identity;
  Object.assign(f.state,{next:'review',pending:[],seen:[],sessions:[],decisions:''});f.save();
  const dir=f.config.workflowDirectory,events=()=>{try{return fs.readFileSync(path.join(dir,'events.jsonl'),'utf8').split('\n').slice(0,-1).filter(Boolean).map(JSON.parse);}catch(error){if(error.code==='ENOENT')return [];throw error;}};
  return {...f,events,saved:()=>common.record(path.join(dir,'state.json')),marker:path.join(path.dirname(f.file),'abandoned.json'),
    interrupt(extra={}){f.state.status='needs-recovery';f.state.active.nativeSpawn={file:f.file,phase:'implement',batch:true,children:[],...extra};f.save();},
    recover:(...flags)=>runtime.main(['recover',f.state.id,'--reconciled',...flags])};
}
function abandoned(f,window){
  const s=f.saved(),rows=f.events().filter(row=>row.kind==='native-abandoned');
  assert.equal(s.active,null);assert.equal(s.status,'ready');assert.equal(s.next,'review');assert.equal(s.dispatch??null,null);assert.equal(s.corrections,2);assert.equal(s.nativeAbandonment.window,window);
  assert.equal(rows.length,1);assert.equal(rows[0].window,window);assert.equal(rows[0].corrections,2);assert.equal(rows[0].liveness.launcherLive,false);assert.equal(rows[0].liveness.markedProcesses,0);assert(fs.existsSync(f.marker));return rows[0];
}
(async()=>{try{
 await check('default remains one and only explicit integer ceilings one or two validate',()=>{for(const maxConcurrent of [undefined,1,2])native.validate({platform:'codex',workers:{dispatch:'native',hookAuthorization:'authorize',...(maxConcurrent===undefined?{}:{maxConcurrent})}});for(const maxConcurrent of [0,3,'2',null,1.5])assert.throws(()=>native.validate({platform:'codex',workers:{dispatch:'native',hookAuthorization:'authorize',maxConcurrent}}));});
 await check('two assignments are optional and require owner-configured concurrency',()=>{const f=fixture();assert.equal(batch.assignments(undefined,f.state.brief),null);assert.equal(batch.assignments(f.rows,f.state.brief).length,2);assert.throws(()=>batch.assignments(f.rows,{...f.state.brief,workers:{dispatch:'native'}}));for(const rows of [[],[f.rows[0]],[...f.rows,f.rows[0]],f.rows.map(row=>({...row,mode:'implementation'}))])assert.throws(()=>batch.assignments(rows,f.state.brief));});
 await check('names, exact relative paths, instructions and disjoint ownership are validated',()=>{const f=fixture();for(const mutate of [r=>r[1].name='first',r=>r[1].files=['first.txt'],r=>r[1].files=['first.txt/sub'],r=>r[1].files=['../outside'],r=>r[1].files=['/absolute'],r=>r[1].files=['.git/config'],r=>r[1].files=['a\\b'],r=>r[1].files=['a\nfile'],r=>r[1].instructions='',r=>r[1].extra=true]){const rows=structuredClone(f.rows);mutate(rows);assert.throws(()=>batch.assignments(rows,f.state.brief));}});
 await check('initial paths reject symlinks, hardlinks, directories and missing analysis files',()=>{for(const type of ['symlink','hardlink','directory','missing']){const f=fixture();fs.unlinkSync(f.state.worktree+'/second.txt');if(type==='symlink')fs.symlinkSync('first.txt',f.state.worktree+'/second.txt');if(type==='hardlink')fs.linkSync(f.state.worktree+'/first.txt',f.state.worktree+'/second.txt');if(type==='directory')fs.mkdirSync(f.state.worktree+'/second.txt');assert.throws(()=>batch.paths(f.state.worktree,f.rows));}});
 await check('concurrent batches require a clean Git boundary; new writer files are supported',()=>{const f=fixture();assert.deepEqual(batch.prepare(f.state),f.rows);f.rows[0].files=['new/file.txt'];batch.paths(f.state.worktree,f.rows);fs.writeFileSync(f.state.worktree+'/dirty','dirty');assert.throws(()=>batch.prepare(f.state));});
 await check('focused worker arguments omit peer instructions and raw coordinator context',()=>{const f=fixture();for(const [i,row]of f.args.entries()){assert(row.args.message.includes(i?'OWN_SECOND_FOCUSED':'OWN_FIRST_FOCUSED'));assert(!row.args.message.includes(i?'OWN_FIRST_FOCUSED':'OWN_SECOND_FOCUSED'));assert.equal(row.args.fork_turns,'none');}assert.notEqual(f.args[0].args.task_name,f.args[1].args.task_name);});
 await check('two native IDs bind to distinct immutable intents and duplicate slots refuse',async()=>{const f=fixture(),ids=await children(f);assert.equal(batch.starts(f.config,f.file).length,2);assert.deepEqual(batch.starts(f.config,f.file).map(row=>row.nativeId),ids);const before=fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent'));await assert.rejects(batch.pretool(f.config,f.file,f.event(0)),/already consumed/);assert.deepEqual(fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent')),before);});
 await check('a pending creation serializes the second guard until the first real native ID',async()=>{const f=fixture();await batch.pretool(f.config,f.file,f.event(0));let accepted=false;const pending=batch.pretool(f.config,f.file,f.event(1)).then(()=>{accepted=true;});await new Promise(r=>setTimeout(r,30));assert(!accepted);await batch.start(f.config,f.file,randomUUID());await pending;assert(accepted);assert.equal(batch.starts(f.config,f.file).length,1);});
 await check('foreign, recursive and changed-argument spawns cannot consume assignments',async()=>{for(const mutate of [e=>e.session_id=randomUUID(),e=>e.agent_id='nested',e=>e.parent_tool_use_id='parent',e=>e.tool_input.fork_turns='all',e=>e.tool_input.message+=' history',e=>e.tool_input.model='override',e=>e.tool_use_id='']){const f=fixture(),e=structuredClone(f.event(0));mutate(e);await assert.rejects(batch.pretool(f.config,f.file,e));assert(!batch.consumed(f.config,f.file));}});
 await check('Codex encrypted spawn messages select one slot by its exact envelope and record the ciphertext digest',async()=>{
  const token=()=>'gAAAAAB'+require('node:crypto').randomBytes(900).toString('base64url'),f=fixture(),first=token(),second=token();
  await batch.pretool(f.config,f.file,{...f.event(0),tool_input:{...f.args[0].args,message:first}});await batch.start(f.config,f.file,randomUUID());
  await batch.pretool(f.config,f.file,{...f.event(1),tool_input:{...f.args[1].args,message:second}});await batch.start(f.config,f.file,randomUUID());
  const intents=f.config.batch.slots.map(slot=>batch.intent(f.config,f.file,slot));assert.deepEqual(intents.map(row=>[row.name,row.messageForm,row.messageDigest]),[['first','encrypted',native.digest(first)],['second','encrypted',native.digest(second)]]);
  // A consumed slot cannot be taken again by another ciphertext, and changed envelopes or Claude plans refuse.
  await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),tool_use_id:'tool_again',tool_input:{...f.args[0].args,message:token()}}),/already consumed|outside the concurrent plan/);
  for(const mutate of [e=>e.tool_input.fork_turns='all',e=>e.tool_input.task_name='cx_other',e=>e.tool_input.model='override',e=>e.tool_input.message='gAAAAAB not ciphertext']){const g=fixture(),e=structuredClone(g.event(0));e.tool_input.message=token();mutate(e);await assert.rejects(batch.pretool(g.config,g.file,e),/outside the concurrent plan/);assert(!batch.consumed(g.config,g.file));}
  const c=fixture({platform:'claude'});if(c.config.platform==='claude'){await assert.rejects(batch.pretool(c.config,c.file,{...c.event(0),tool_input:{...c.args[0].args,prompt:token()}}));assert(!batch.consumed(c.config,c.file));}
 });
 await check('changed authority, stop markers or HEAD refuse before reservation',async()=>{for(const change of ['revision','corrections','identity','plan','control','head']){const f=fixture();if(change==='revision')f.state.revision++;if(change==='corrections')f.state.corrections++;if(change==='identity')f.state.identity.selected='other';if(change==='plan')f.state.active.assignments=structuredClone(f.rows).reverse();if(change==='control')common.atomic(path.join(f.config.workflowDirectory,'control.json'),{});if(change==='head'){fs.writeFileSync(f.state.worktree+'/first.txt','changed');f.commit();}f.save();await assert.rejects(batch.pretool(f.config,f.file,f.event(0)));assert(!batch.consumed(f.config,f.file));}});
 await check('root dispatch cannot edit or run shell commands and cannot send follow-ups',async()=>{const f=fixture();for(const tool_name of ['exec_command','Write','Read','send_input','Skill'])await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),tool_name}));await batch.pretool(f.config,f.file,{...f.event(0),tool_name:'collaborationwait_agent'});});
 await check('native creation cannot reuse IDs or change its parent tool identity',async()=>{const f=fixture();await batch.pretool(f.config,f.file,f.event(0));await assert.rejects(batch.start(f.config,f.file,randomUUID(),'foreign'));const id=randomUUID();await batch.start(f.config,f.file,id);await batch.pretool(f.config,f.file,f.event(1));await assert.rejects(batch.start(f.config,f.file,id));assert.equal(batch.starts(f.config,f.file).length,1);});
 await check('a started child acts without waiting for its sibling, and analysis direct writes refuse',async()=>{
  const f=fixture();await batch.pretool(f.config,f.file,f.event(0));const first=randomUUID();await batch.start(f.config,f.file,first);
  await batch.pretool(f.config,f.file,{...f.event(0),session_id:first,tool_name:'exec_command'});
  const late=randomUUID();let passed=false;const own=batch.pretool(f.config,f.file,{...f.event(0),session_id:late,tool_name:'exec_command'}).then(()=>{passed=true;});
  await batch.pretool(f.config,f.file,f.event(1));await new Promise(r=>setTimeout(r,30));assert(!passed);await batch.start(f.config,f.file,late);await own;
  await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),session_id:randomUUID(),tool_name:'exec_command'}),/Unrecognized concurrent tool actor/);
  await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),session_id:late,tool_name:'Write',tool_input:{file_path:'second.txt'}}));await batch.pretool(f.config,f.file,{...f.event(0),session_id:first,tool_name:'Write',tool_input:{file_path:'first.txt'}});await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),session_id:first,tool_name:'Write',tool_input:{file_path:'second.txt'}}));
 });
 await check('a slow second spawn never denies the started writer; its guard audits the writer history',async()=>{
  // Deterministic slow-second ordering: the writer starts, works and commits
  // long before the coordinator creates its sibling.
  for(const scope of ['owned','foreign']){
   const f=fixture();await batch.pretool(f.config,f.file,f.event(0));const writer=randomUUID();await batch.start(f.config,f.file,writer);
   await batch.pretool(f.config,f.file,{...f.event(0),session_id:writer,tool_name:'exec_command',tool_input:{cmd:'git commit'}});
   fs.writeFileSync(f.state.worktree+(scope==='owned'?'/first.txt':'/second.txt'),'writer commit before sibling creation');f.commit();
   if(scope==='owned'){await batch.pretool(f.config,f.file,f.event(1));await batch.start(f.config,f.file,randomUUID());assert.equal(batch.starts(f.config,f.file).length,2);assert.deepEqual(batch.fence(f.config).changed,['first.txt']);}
   else{await assert.rejects(batch.pretool(f.config,f.file,f.event(1)),/outside writer ownership/);assert(!fs.existsSync(batch.target(f.file,f.config.batch.slots[1],'intent')));}
  }
  const a=fixture({analysis:true});await batch.pretool(a.config,a.file,a.event(0));await batch.start(a.config,a.file,randomUUID());
  a.git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','--allow-empty','-qm','Analyst commit']);
  await assert.rejects(batch.pretool(a.config,a.file,a.event(1)),/before its writer started/);
 });
 await check('a child whose own start is never recorded gets a retryable refusal, not an ownership denial',async()=>{
  const f=fixture();await batch.pretool(f.config,f.file,f.event(0));const started=Date.now();
  await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),session_id:randomUUID(),tool_name:'exec_command'}),/start is not recorded yet; retry this tool call/);assert(Date.now()-started>=3400);
 });
 await check('committed writer-owned changes pass the final fence',()=>{const f=fixture();fs.writeFileSync(f.state.worktree+'/first.txt','writer changed');f.commit();assert.deepEqual(batch.fence(f.config).changed,['first.txt']);});
 await check('dirty results and committed out-of-scope edits cannot integrate',()=>{for(const commit of [false,true]){const f=fixture();fs.writeFileSync(f.state.worktree+'/second.txt','wrong owner');if(commit)f.commit();assert.throws(()=>batch.fence(f.config),commit?/outside writer ownership/:/left 1 uncommitted path\(s\); the selected native permissions may not allow git commit/);}const p=fixture();fs.writeFileSync(p.state.worktree+'/first.txt','dirty before dispatch');assert.throws(()=>batch.prepare(p.state),/^Error: Concurrent dispatch requires a clean issue worktree$/);});
 await check('reverted out-of-scope edits and analysis-only empty commits still refuse',()=>{const f=fixture();fs.writeFileSync(f.state.worktree+'/second.txt','wrong owner');f.commit();f.git(['revert','--no-commit','HEAD']);f.commit();assert.throws(()=>batch.fence(f.config));const a=fixture({analysis:true});a.git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','--allow-empty','-qm','Forbidden']);assert.throws(()=>batch.fence(a.config));});
 await check('owned branch changes and normal merge commits pass the history fence',()=>{
  const f=mergedHistory();assert.deepEqual(batch.fence(f.config).changed,['writer-a.txt','writer-b.txt','writer-c.txt']);
 });
 await check('merge resolutions remain audited after another merge restores the analyst file',()=>{
  for(const mode of ['off','combined','dense-combined','first-parent','separate']){
   const f=mergedHistory({analystResolution:true});f.git(['config','log.diffMerges',mode]);
   assert.equal(f.git(['status','--porcelain']),'');assert.equal(fs.readFileSync(f.state.worktree+'/second.txt','utf8'),'second');
   assert.deepEqual(f.git(['diff','--name-only',f.config.head,'HEAD']).split('\n'),['writer-a.txt','writer-b.txt','writer-c.txt']);
   assert.throws(()=>batch.fence(f.config),/outside writer ownership/);
  }
 });
 await check('a reverted filename containing a newline remains one out-of-scope record',()=>{
  const f=fixture(),name='first.txt\nsecond.txt';f.rows[0].files.push('second.txt');f.rows[1].files=['analysis.txt'];batch.assignments(f.rows,f.state.brief);
  fs.writeFileSync(path.join(f.state.worktree,name),'one distinct unusual filename');f.git(['add','--',name]);f.commit();
  f.git(['rm','-q','--',name]);f.commit();assert.equal(f.git(['status','--porcelain']),'');assert.equal(f.git(['diff','--name-only',f.config.head,'HEAD']),'');
  assert.throws(()=>batch.fence(f.config),/outside writer ownership/);
 });
 await check('non-UTF-8 history filenames cannot alias an authorized replacement character',()=>{
  const f=fixture(),name=Buffer.concat([Buffer.from(f.state.worktree+'/'),Buffer.from([0xff])]);f.rows[0].files.push('\ufffd');
  fs.writeFileSync(name,'raw Git filename');f.git(['add','--all']);f.commit();fs.unlinkSync(name);f.git(['add','--all']);f.commit();
  assert.equal(f.git(['diff','--name-only',f.config.head,'HEAD']),'');assert.throws(()=>batch.fence(f.config),/outside writer ownership/);
 });
 await check('local replace refs cannot hide an intermediate out-of-scope commit',()=>{
  const {f,B}=restoredHistory();f.git(['replace',B,f.git(['-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit-tree',f.config.head+'^{tree}','-p',f.config.head,'-m','Replacement'])]);
  assert.equal(f.git(['diff-tree','-r','--name-only','--no-commit-id',B]),'');assert.throws(()=>batch.fence(f.config),/outside writer ownership/);
 });
 await check('grafted parentage refuses even when it hides the out-of-scope commit',()=>{
  const {f,O}=restoredHistory();fs.writeFileSync(gitPath(f,'info/grafts'),O+' '+f.config.head+'\n');
  assert.equal(f.git(['rev-list',f.config.head+'..HEAD']),O);assert.throws(()=>batch.fence(f.config),/grafted/);
 });
 await check('a forged commit-graph parent cannot hide an intermediate commit',()=>{
  const {f,R}=restoredHistory();forgeGraphParent(f,R,f.config.head);
  assert.equal(f.git(['rev-list',f.config.head+'..HEAD']).split('\n').length,2);assert.throws(()=>batch.fence(f.config),/outside writer ownership/);
 });
 await check('history crossing a shallow boundary refuses; a shallow accepted head passes',()=>{
  const f=mergedHistory(),side=f.git(['rev-parse','side-b']);fs.writeFileSync(gitPath(f,'shallow'),side+'\n');assert.throws(()=>batch.fence(f.config),/shallow boundary/);
  const g=mergedHistory();g.git(['commit-graph','write','--reachable']);fs.writeFileSync(gitPath(g,'shallow'),g.config.head+'\n');
  assert.deepEqual(batch.fence(g.config).changed,['writer-a.txt','writer-b.txt','writer-c.txt']);
 });
 await check('partial intent publication is retained and refuses replay',async()=>{const f=fixture();const file=batch.target(f.file,f.config.batch.slots[0],'intent');fs.writeFileSync(file+'.lock','');await assert.rejects(batch.pretool(f.config,f.file,f.event(0)));assert(batch.consumed(f.config,f.file));assert(fs.existsSync(file+'.lock'));});
 await check('unknown whole-batch outcomes refuse recovery without counter or intent changes',async()=>{const f=fixture();await children(f);f.state.active.nativeSpawn={file:f.file,phase:'implement',batch:true};process.env.CX_WORKFLOW_HOME=root;const before=JSON.stringify(f.state),intent=fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent'));assert.throws(()=>native.completion(f.state),/unresolved/);assert.equal(JSON.stringify(f.state),before);assert.deepEqual(fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent')),intent);});
 await check('exact whole-batch completion recovers only with both proofs and unchanged Git fence',async()=>{const f=fixture();const ids=await children(f),proofs=ids.map((child,i)=>({coordinator:f.config.coordinator,child,toolUseId:'tool_'+i}));f.state.active.nativeSpawn={file:f.file,phase:'implement',batch:true,parentCompleted:true,childCompleted:true,completionProof:proofs};const value={binding:batch.binding(f.config),proofs,fence:batch.fence(f.config),report:'bounded handoff'};common.atomic(path.join(path.dirname(f.file),'completion.json'),value);process.env.CX_WORKFLOW_HOME=root;assert.deepEqual(native.completion(f.state),value);f.state.active.nativeSpawn.childCompleted=false;assert.throws(()=>native.completion(f.state));f.state.active.nativeSpawn.childCompleted=true;fs.writeFileSync(f.state.worktree+'/first.txt','dirty');assert.throws(()=>native.completion(f.state));});
 await check('the same native tool ID cannot bind two assignments and a third task cannot consume',async()=>{const f=fixture();await batch.pretool(f.config,f.file,f.event(0));await batch.start(f.config,f.file,randomUUID());await assert.rejects(batch.pretool(f.config,f.file,{...f.event(1),tool_use_id:f.event(0).tool_use_id}));const third=structuredClone(f.event(1));third.tool_input.task_name='unapproved_third';await assert.rejects(batch.pretool(f.config,f.file,third));assert.equal(batch.starts(f.config,f.file).length,1);});
 await check('known child IDs do not authorize foreign callback sessions',async()=>{const f=fixture(),ids=await children(f);await assert.rejects(batch.pretool(f.config,f.file,{...f.event(0),session_id:randomUUID(),agent_id:ids[0],tool_name:'exec_command'}));await batch.pretool(f.config,f.file,{...f.event(0),session_id:f.config.coordinator,agent_id:ids[0],tool_name:'exec_command'});});
 await check('Claude whole-batch recovery requires both typed stop records',async()=>{const f=fixture({platform:'claude'}),ids=await children(f),proofs=ids.map((nativeId,i)=>({kind:'claude-foreground-agent',parentSession:f.config.coordinator,nativeId,toolUseId:'tool_'+i}));f.state.active.nativeSpawn={file:f.file,phase:'implement',batch:true,parentCompleted:true,childCompleted:true,completionProof:proofs};const value={binding:batch.binding(f.config),proofs,fence:batch.fence(f.config),report:'bounded handoff'};common.atomic(path.join(path.dirname(f.file),'completion.json'),value);process.env.CX_WORKFLOW_HOME=root;assert.throws(()=>native.completion(f.state));for(const row of batch.starts(f.config,f.file)){const {slot,...record}=row;batch.once(batch.target(f.file,slot,'stop'),record);}assert.deepEqual(native.completion(f.state),value);const row=batch.starts(f.config,f.file)[0];common.atomic(batch.target(f.file,row.slot,'stop'),{...row,nativeId:'foreign'});assert.throws(()=>native.completion(f.state));});
 for(const platform of ['codex','claude'])await check(platform+' unstarted batch refuses, then abandons only after a verified reap',async()=>{
  const f=await recoverable({platform});await batch.pretool(f.config,f.file,f.event(0));f.interrupt();
  const intent=fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent'));
  assert(require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));
  await assert.rejects(f.recover(),/unresolved/);
  const launcher=f.config.launcher;f.config.launcher=null;f.save();await assert.rejects(f.recover('--abandon-native'),/not recorded/);
  const live=await sleeper();f.config.launcher=live.identity;f.save();await assert.rejects(f.recover('--abandon-native'),/still live/);await live.stop();
  f.config.launcher=launcher;f.save();const marked=await sleeper({CX_WORKFLOW_ID:f.state.id});await assert.rejects(f.recover('--abandon-native'),/alive|live/);await marked.stop();
  assert(!fs.existsSync(f.marker));assert.equal(f.events().length,0);
  await f.recover('--abandon-native');const event=abandoned(f,'before-native-start');
  assert.deepEqual(event.slots.map(slot=>[slot.consumed,slot.toolUseId,slot.started]),[[true,'tool_0',false],[false,null,false]]);
  assert.deepEqual(fs.readFileSync(batch.target(f.file,f.config.batch.slots[0],'intent')),intent);
  await assert.rejects(f.recover('--abandon-native'),/No native worker action/);assert.equal(f.events().filter(row=>row.kind==='native-abandoned').length,1);
 });
 await check('a launcher from a former PID namespace abandons only after a verified service restart',async()=>{
  const f=await recoverable();await children(f);f.config.launcher={...f.config.launcher,namespace:'pid:[1]'};f.interrupt();
  await assert.rejects(f.recover('--abandon-native'),/verified service restart/);assert.equal(f.events().length,0);
  const dir=f.config.workflowDirectory;common.atomic(path.join(dir,'host-service.json'),{boot:'service-boot'});common.atomic(path.join(dir,'host-restart.json'),{instance:'a'.repeat(32),boot:'service-boot',restarted:true});
  process.env.CX_WORKFLOW_SERVICE_INSTANCE='a'.repeat(32);try{await f.recover('--abandon-native');}finally{delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;}
  const event=abandoned(f,'child-started');assert.equal(event.liveness.formerNamespace,true);assert.equal(event.liveness.restartVerified,true);assert(!fs.existsSync(path.join(dir,'host-restart.json')));
 });
 await check('uninspectable same-user processes block only when related to the native generation',async()=>{
  const f=await recoverable();await children(f);f.interrupt();const unrelated=await nondumpable();
  try{await f.recover('--abandon-native');}finally{await unrelated.stop();}
  assert(abandoned(f,'child-started').liveness.uninspectableUnrelated.length>=1);
  const g=await recoverable(),generation=await generationWithDescendant();g.config.launcher=generation.identity;g.save();await children(g);g.interrupt();
  try{await assert.rejects(g.recover('--abandon-native'),new RegExp('Process '+generation.descendant+' cannot be inspected and belongs to the native generation'));assert(!fs.existsSync(g.marker));assert.equal(g.events().length,0);}finally{await generation.stop();}
  await g.recover('--abandon-native');abandoned(g,'child-started');
 });
 await check('an empty mid-exec environment is re-read and never counted as unmarked',async()=>{
  const marker='CX_WORKFLOW_ID='+randomUUID(),marked=await sleeper({CX_WORKFLOW_ID:marker.split('=')[1]}),pid=marked.identity.pid;
  try{let restore=emptyEnviron(pid,3);try{assert.equal(runtime.environState(pid,marker),'marked');}finally{restore();}
   restore=emptyEnviron(pid,-1);try{assert.equal(runtime.environState(pid,marker),'unknown');}finally{restore();}
   assert.equal(runtime.environState(pid,'CX_WORKFLOW_ID=other'),'unmarked');}finally{await marked.stop();}
  assert.equal(runtime.environState(pid,marker),'gone');
  const f=await recoverable();await children(f);f.interrupt();const live=await sleeper({CX_WORKFLOW_ID:f.state.id});
  let restore=emptyEnviron(live.identity.pid,2);
  try{await assert.rejects(f.recover('--abandon-native'),/remains alive|still live/);}finally{restore();}
  // One whose environment never becomes readable counts if it is related to this workflow, and only then.
  restore=emptyEnviron(live.identity.pid,-1);
  const file=path.join(process.env.CX_WORKFLOW_HOME,f.state.id,'state.json'),saved=fs.readFileSync(file,'utf8');
  fs.writeFileSync(file,JSON.stringify({...JSON.parse(saved),watcher:live.identity.pid}));
  try{await assert.rejects(f.recover(),/environment stays unreadable/);
   fs.writeFileSync(file,saved);await assert.rejects(f.recover(),error=>!/environment stays unreadable/.test(error.message));
  }finally{restore();await live.stop();}
  assert(!fs.existsSync(f.marker));assert.equal(f.events().length,0);await f.recover('--abandon-native');abandoned(f,'child-started');
 });
 await check('ordinary recovery re-reads Codex completion evidence and reaches review without abandonment',async()=>{
  const f=await recoverable(),context={head:f.state.active.head,feedback:undefined,decisions:'Accepted decision'};f.state.decisions='Accepted decision';
  f.config.boundary=randomUUID();f.config.dispatchDigest=native.digest(runtime.prompt(f.state,'dispatcher',context));f.save();
  const ids=await children(f);f.interrupt({parentCompleted:true,waitObserved:true});
  assert(!require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));
  const bin=path.join(root,'fake-app-server-'+randomUUID()),data=path.join(bin,'data.json'),turnIds=Object.fromEntries([f.config.coordinator,...ids].map(id=>[id,randomUUID()]));fs.mkdirSync(bin);
  fs.writeFileSync(path.join(bin,'codex'),'#!'+process.execPath+'\n'+FAKE_APP_SERVER,{mode:0o755});
  const thread=(id,parent)=>({id,parentThreadId:parent,forkedFromId:null,cwd:f.state.worktree,cliVersion:'0.180.0'});
  const serve=status=>fs.writeFileSync(data,JSON.stringify({threads:Object.fromEntries([[f.config.coordinator,thread(f.config.coordinator,null)],...ids.map(id=>[id,thread(id,f.config.coordinator)])]),turns:Object.fromEntries(Object.entries(turnIds).map(([id,turn])=>[id,{data:[{id:turn,status:id===f.config.coordinator?'completed':status}],itemsRevision:'r1',nextCursor:null}]))}));
  const previous=process.env.PATH;process.env.PATH=bin+path.delimiter+previous;process.env.CX_FAKE_APP_SERVER=data;
  try{
   const stateFile=path.join(f.config.workflowDirectory,'state.json'),before=fs.readFileSync(stateFile);serve('inProgress');
   await assert.rejects(f.recover(),/unresolved[^]*re-verification: Native completed turn evidence unavailable/);
   assert.deepEqual(fs.readFileSync(stateFile),before);assert(!fs.existsSync(path.join(path.dirname(f.file),'completion.json')));
   serve('completed');await f.recover();
  }finally{process.env.PATH=previous;delete process.env.CX_FAKE_APP_SERVER;}
  const s=f.saved(),kinds=f.events().map(row=>row.kind);
  assert.equal(s.active,null);assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.equal(s.corrections,2);assert.match(s.report,/verified from native metadata during explicit recovery/);
  assert.equal(kinds.filter(kind=>kind==='native-completion-reverified').length,1);assert(!kinds.includes('native-abandoned'));
 });
 await check('cancel stops exactly this workflow\'s leftovers and keeps work, intents and locks',async()=>{
  const g=await recoverable(),generation=await generationWithDescendant();g.config.launcher=generation.identity;g.save();await children(g);
  fs.writeFileSync(g.state.worktree+'/dirty.txt','keep');const lock=path.resolve(g.state.worktree,g.git(['rev-parse','--git-path','index.lock']));fs.writeFileSync(lock,'');g.interrupt();
  const intent=fs.readFileSync(batch.target(g.file,g.config.batch.slots[0],'intent'));
  const stubborn=spawn(process.execPath,['-e',"process.on('SIGTERM',()=>{});setInterval(()=>{},1000)"],{detached:true,stdio:'ignore',env:{...process.env,CX_WORKFLOW_ID:g.state.id}});await new Promise(r=>stubborn.once('spawn',r));await new Promise(r=>setTimeout(r,100));
  const stubbornExit=new Promise(r=>stubborn.once('exit',r)),other=await sleeper({CX_WORKFLOW_ID:randomUUID()}),unrelated=await nondumpable();
  try{
   await runtime.main(['cancel',g.state.id]);
   const [event]=g.events().filter(row=>row.kind==='leftovers-stopped'),byPid=Object.fromEntries(event.processes.map(row=>[row.pid,row]));
   assert.deepEqual(Object.keys(byPid).map(Number).sort(),[stubborn.pid,generation.descendant].sort());
   assert.deepEqual(byPid[stubborn.pid].signals,['TERM','KILL']);assert.equal(byPid[stubborn.pid].reason,'marked');assert.equal(byPid[generation.descendant].reason,'generation');
   assert(event.processes.every(row=>row.outcome==='stopped'));assert.equal(event.remaining,0);await stubbornExit;
   assert(processIdentityLive(other.identity));assert.equal(g.saved().status,'cancelled');
   assert.equal(fs.readFileSync(g.state.worktree+'/dirty.txt','utf8'),'keep');assert(fs.existsSync(lock));assert.deepEqual(fs.readFileSync(batch.target(g.file,g.config.batch.slots[0],'intent')),intent);
  }finally{await other.stop();await unrelated.stop();await generation.stop();try{process.kill(stubborn.pid,'SIGKILL');}catch{}}
  const f=await recoverable();await children(f);f.interrupt();const marked=await sleeper({CX_WORKFLOW_ID:f.state.id});
  try{await assert.rejects(f.recover('--abandon-native'),/remains alive/);await f.recover('--stop-leftovers','--abandon-native');}finally{await marked.stop();}
  const kinds=f.events().map(row=>row.kind);assert(kinds.indexOf('leftovers-stopped')>=0&&kinds.indexOf('leftovers-stopped')<kinds.indexOf('native-abandoned'));abandoned(f,'child-started');
  await assert.rejects(runtime.main(['recover',f.state.id,'--reconciled','--cleanup-only','--stop-leftovers']),/cannot be combined/);
 });
 await check('the runtime commits exactly the writer leftovers, without hooks or an invented identity',async()=>{
  const identity=f=>{f.git(['config','user.name','Fixture Owner']);f.git(['config','user.email','owner@example.invalid']);};
  const single=fixture();identity(single);fs.writeFileSync(single.state.worktree+'/first.txt','changed');fs.writeFileSync(single.state.worktree+'/new file.txt','new');fs.unlinkSync(single.state.worktree+'/analysis.txt');
  const made=batch.runtimeCommit(single.state.worktree,{message:'CX workflow test: single'});assert.equal(made.paths,3);assert.equal(single.git(['rev-parse','HEAD']),made.sha);assert.equal(single.git(['status','--porcelain']),'');
  assert.deepEqual(single.git(['show','--name-status','--format=%an|%s','HEAD']).split('\n').filter(Boolean),['Fixture Owner|CX workflow test: single','D\tanalysis.txt','M\tfirst.txt','A\tnew file.txt']);
  assert.equal(batch.runtimeCommit(single.state.worktree,{message:'nothing'}),null);
  const owned=fixture();identity(owned);fs.writeFileSync(owned.state.worktree+'/first.txt','owned change');assert.equal(batch.runtimeCommit(owned.state.worktree,{owned:['first.txt'],message:'owned'}).paths,1);
  const head=owned.git(['rev-parse','HEAD']);fs.writeFileSync(owned.state.worktree+'/first.txt','owned again');fs.writeFileSync(owned.state.worktree+'/second.txt','not owned');
  assert.throws(()=>batch.runtimeCommit(owned.state.worktree,{owned:['first.txt'],message:'mixed'}),/outside writer ownership/);assert.equal(owned.git(['rev-parse','HEAD']),head);assert.equal(owned.git(['diff','--cached','--name-only']),'');
  const hooked=fixture();identity(hooked);const marker=path.join(root,'hook-ran-'+randomUUID());fs.mkdirSync(hooked.state.worktree+'/.githooks');
  for(const hook of ['pre-commit','commit-msg','post-commit'])fs.writeFileSync(hooked.state.worktree+'/.githooks/'+hook,'#!/bin/sh\necho '+hook+' >> "'+marker+'"\n',{mode:0o755});
  hooked.git(['config','core.hooksPath','.githooks']);hooked.git(['add','.githooks']);hooked.git(['-c','core.hooksPath=/dev/null','commit','-qm','Track hooks']);
  fs.writeFileSync(hooked.state.worktree+'/first.txt','runtime commit');batch.runtimeCommit(hooked.state.worktree,{message:'no hooks'});assert(!fs.existsSync(marker));
  fs.writeFileSync(hooked.state.worktree+'/first.txt','plain commit');hooked.git(['commit','-qam','Plain']);assert.match(fs.readFileSync(marker,'utf8'),/pre-commit/);
  const anonymous=fixture(),saved={HOME:process.env.HOME,GIT_CONFIG_GLOBAL:process.env.GIT_CONFIG_GLOBAL,GIT_CONFIG_NOSYSTEM:process.env.GIT_CONFIG_NOSYSTEM};
  Object.assign(process.env,{HOME:root,GIT_CONFIG_GLOBAL:'/dev/null',GIT_CONFIG_NOSYSTEM:'1'});
  try{fs.writeFileSync(anonymous.state.worktree+'/first.txt','no identity');assert.throws(()=>batch.runtimeCommit(anonymous.state.worktree,{message:'x'}),/No Git author identity is configured/);assert.equal(anonymous.git(['diff','--cached','--name-only']),'');}
  finally{for(const [key,value] of Object.entries(saved))value===undefined?delete process.env[key]:process.env[key]=value;}
  const linked=fixture();identity(linked);linked.git(['update-index','--add','--cacheinfo','160000,'+linked.git(['rev-parse','HEAD'])+',vendor']);assert.throws(()=>batch.runtimeCommit(linked.state.worktree,{message:'x'}),/submodule or symlink/);
  const symlinked=fixture();identity(symlinked);fs.symlinkSync('first.txt',symlinked.state.worktree+'/alias');assert.throws(()=>batch.runtimeCommit(symlinked.state.worktree,{message:'x'}),/symlink/);
 });
 await check('leftover stopping rescans for a child forked during the stop',async()=>{
  const f=await recoverable();await children(f);f.interrupt();
  const forker=spawn(process.execPath,['-e',"process.on('SIGTERM',()=>{require('child_process').spawn(process.execPath,['-e','setInterval(()=>{},1000)'],{detached:true,stdio:'ignore'}).unref();setTimeout(()=>process.exit(0),50);});setInterval(()=>{},1000)"],{detached:true,stdio:'ignore',env:{...process.env,CX_WORKFLOW_ID:f.state.id}});
  await new Promise(r=>forker.once('spawn',r));await new Promise(r=>setTimeout(r,150));
  await runtime.main(['cancel',f.state.id]);const [event]=f.events().filter(row=>row.kind==='leftovers-stopped');
  assert.equal(event.processes.length,2);assert(event.processes.some(row=>row.pid===forker.pid));assert(event.processes.every(row=>row.outcome==='stopped'));assert.equal(event.remaining,0);
  for(const row of event.processes)try{process.kill(row.pid,'SIGKILL');}catch{}
 });
 await check('a proven batch whose runtime commit was refused finishes on ordinary recovery',async()=>{
  const anonymous=()=>{const saved={GIT_CONFIG_GLOBAL:process.env.GIT_CONFIG_GLOBAL,GIT_CONFIG_NOSYSTEM:process.env.GIT_CONFIG_NOSYSTEM};Object.assign(process.env,{GIT_CONFIG_GLOBAL:'/dev/null',GIT_CONFIG_NOSYSTEM:'1'});return ()=>{for(const [key,value] of Object.entries(saved))value===undefined?delete process.env[key]:process.env[key]=value;};};
  for(const scope of ['owned','foreign']){
   const f=await recoverable(),ids=await children(f),proofs=ids.map((child,i)=>({coordinator:f.config.coordinator,child,toolUseId:'tool_'+i})),directory=path.dirname(f.file);
   common.atomic(path.join(directory,'proven.json'),{binding:batch.binding(f.config),proofs,report:'proven handoff'});f.interrupt({parentCompleted:true,childCompleted:true,completionProof:proofs});
   fs.writeFileSync(f.state.worktree+'/first.txt','writer left this uncommitted');if(scope==='foreign')fs.writeFileSync(f.state.worktree+'/second.txt','not owned');
   const stateFile=path.join(f.config.workflowDirectory,'state.json'),before=fs.readFileSync(stateFile),head=f.git(['rev-parse','HEAD']);
   if(scope==='foreign'){f.git(['config','user.name','Fixture Owner']);f.git(['config','user.email','owner@example.invalid']);await assert.rejects(f.recover(),/outside writer ownership/);}
   else{const restore=anonymous();try{await assert.rejects(f.recover(),/No Git author identity is configured/);}finally{restore();}}
   assert.deepEqual(fs.readFileSync(stateFile),before);assert.equal(f.git(['rev-parse','HEAD']),head);assert(!fs.existsSync(path.join(directory,'completion.json')));assert.equal(f.git(['diff','--cached','--name-only']),'');
   if(scope==='foreign')continue;
   f.git(['config','user.name','Fixture Owner']);f.git(['config','user.email','owner@example.invalid']);await f.recover();
   const s=f.saved(),[commit]=f.events().filter(row=>row.kind==='runtime-commit');
   assert.equal(s.active,null);assert.equal(s.implemented,true);assert.equal(s.next,'review');assert.equal(s.report,'proven handoff');assert.equal(s.corrections,2);
   assert.equal(commit.paths,1);assert.equal(commit.slot,'first');assert.equal(s.lastRuntimeCommit.sha,f.git(['rev-parse','HEAD']));assert.equal(f.git(['status','--porcelain']),'');assert(fs.existsSync(path.join(directory,'completion.json')));
  }
 });
 for(const platform of ['codex','claude'])for(const child of [false,true])
 await check(platform+' '+(child?'batch child':'single issue')+' recovers planning, dispatch, implementation and review in place',async()=>{
  for(const stage of ['planning','dispatch','implementation','review']){
   const f=await recoverable({platform}),s=f.state,implement=['dispatch','implementation'].includes(stage);
   const dir=f.config.workflowDirectory,instance='c'.repeat(32);
   if(child){
    s.batchId=randomUUID();
    f.config.launcher.boot=randomUUID();
   }else{
    f.config.launcher.namespace='pid:[1]';
    common.atomic(path.join(dir,'host-service.json'),{boot:'service-boot'});
   }
   s.consumer=f.config.launcher.pid;s.consumerIdentity={...f.config.launcher,flock:true};
   s.watcher=process.pid; // This number is in use again in the new container.
   s.preset={authored:stage!=='planning',rounds:2,ledger:[{id:'F1',status:'open'}]};
   s.implemented=stage!=='planning';s.decisions='Keep existing decisions';
   s.github={pr:17,writes:[]};s.brief.github={issue:88};f.config.briefDigest=native.digest(s.brief);
   s.active.group=f.config.launcher;
   if(!implement){s.active.phase='review';delete s.active.assignments;f.config.phase='review';}
   f.save();
   if(stage==='implementation')await children(f);
   f.interrupt({phase:s.active.phase,batch:implement});
   fs.writeFileSync(s.worktree+'/first.txt','completed work');f.commit();
   const head=f.git(['rev-parse','HEAD']);
   fs.writeFileSync(s.worktree+'/first.txt','unfinished work');
   if(!child){
    common.atomic(path.join(dir,'host-restart.json'),{instance,boot:'service-boot',restarted:true});
    process.env.CX_WORKFLOW_SERVICE_INSTANCE=instance;
   }
   try{
    if(stage==='implementation'){
     await assert.rejects(f.recover(),/unresolved/);
     await f.recover('--abandon-native');
    }else await f.recover();
   }finally{delete process.env.CX_WORKFLOW_SERVICE_INSTANCE;}
   const result=f.saved();
   assert(!fs.existsSync(path.join(dir,'host-restart.json')));
   assert.equal(result.watcher,null);assert.equal(result.consumer,null);
   assert.equal(result.id,s.id);assert.equal(result.batchId,s.batchId);assert.equal(result.coordinator,s.coordinator);
   assert.equal(result.status,'ready');assert.equal(result.next,'review');assert.equal(result.active,null);
   assert.equal(result.implemented,stage==='review');assert.equal(result.github.pr,17);
   assert.deepEqual(result.preset,s.preset);assert.equal(result.corrections,2);assert.equal(result.decisions,s.decisions);
   assert.equal(f.git(['rev-parse','HEAD']),head);assert.equal(fs.readFileSync(s.worktree+'/first.txt','utf8'),'unfinished work');
  }
 });
 for(const platform of ['codex','claude'])for(const consumed of [false,true])
 await check(platform+' same-boot stopped batch requires live host evidence for '+(consumed?'a consumed worker':'review'),async()=>{
  const f=await recoverable({platform}),s=f.state,service='cx-123-45/'+'b'.repeat(32);
  s.batchId=randomUUID();s.sessionContainer=service;s.brief.github={issue:88};
  f.config.briefDigest=native.digest(s.brief);
  f.config.launcher.namespace='pid:[1]';s.active.group=f.config.launcher;
  if(consumed){f.save();await batch.pretool(f.config,f.file,f.event(0));}
  else{s.active.phase=f.config.phase='review';delete s.active.assignments;}
  s.consumer=f.config.launcher.pid;s.consumerIdentity={...f.config.launcher,flock:true};
  f.interrupt({phase:s.active.phase,batch:consumed});
  const dir=path.join(root,'batches',s.batchId);fs.mkdirSync(dir,{recursive:true,mode:0o700});
  common.atomic(path.join(dir,'state.json'),{id:s.batchId,identity:s.identity,service,brief:{platform},plan:[{workflowId:s.id,issue:88,outcome:'running'}]});
  const run=mode=>runtime.main(['batch-control',s.batchId,mode,'recover',s.id,'--reconciled',...(consumed?['--abandon-native']:[])]);
  await assert.rejects(run('stopped'),/verified service restart/);
  const name='batch-stop-fixture',file=path.join(f.config.workflowDirectory,name);
  const proof={workflow:s.id,batch:s.batchId,service,action:s.active.id};
  common.atomic(file,{...proof,service:'cx-999-45/'+'b'.repeat(32)});
  await assert.rejects(run(name),/does not match/);
  common.atomic(file,proof);await assert.rejects(run(name),/expired/);
  const fd=fs.openSync(file,'r');
  try{
   assert.equal(spawnSync('flock',['-n','3'],{stdio:['ignore','ignore','ignore',fd]}).status,0);
   await run(name);
  }finally{fs.closeSync(fd);}
  assert.equal(f.saved().status,'ready');assert.equal(f.saved().next,'review');
  if(consumed)assert(abandoned(f,'before-native-start').liveness.formerNamespace);
 });
 await check('ordinary recovery also refuses a native action whose generation is still live',async()=>{
  const f=await recoverable();f.state.active.group=common.processIdentity();f.interrupt();
  await assert.rejects(f.recover(),/still live/);assert.equal(f.saved().active.id,f.state.active.id);
 });
 await check('started, stopped and parent-completed batches record their observed window',async()=>{
  for(const [platform,window] of [['codex','child-started'],['codex','parent-completed'],['claude','child-stopped']]){
   const f=await recoverable({platform});await children(f);
   if(window==='child-stopped')for(const row of batch.starts(f.config,f.file)){const {slot,...record}=row;batch.once(batch.target(f.file,slot,'stop'),record);}
   f.interrupt({parentCompleted:window!=='child-started'});
   assert(require('../container/cx-workflow-sessions.cjs').unresolvedChild(f.state));
   await assert.rejects(f.recover(),/unresolved/);
   await f.recover('--abandon-native');assert(abandoned(f,window).slots.every(slot=>slot.consumed&&slot.started));
  }
 });
 await check('an interrupted writer commit and index.lock are retained and block dispatch',async()=>{
  const f=await recoverable(),ids=await children(f);fs.writeFileSync(f.state.worktree+'/first.txt','writer commit');f.commit();
  const lock=path.resolve(f.state.worktree,f.git(['rev-parse','--git-path','index.lock']));fs.writeFileSync(lock,'');f.interrupt();
  // This checkout is no worktree that CX made, so a person could be at work there. In its own ones, CX removes the lock.
  await assert.rejects(f.recover(),/unresolved/);await f.recover('--abandon-native');const event=abandoned(f,'child-started');
  assert.deepEqual(event.git.locks,['index.lock']);assert.equal(event.git.commits,1);assert(fs.existsSync(lock));assert.notEqual(f.git(['rev-parse','HEAD']),f.config.head);
  assert.deepEqual(f.saved().gitLocks,['index.lock']);assert(ids.length===2);
  const s=f.saved();Object.assign(s,{status:'paused',next:'implement',dispatch:{reviewAction:randomUUID(),head:f.git(['rev-parse','HEAD']),revision:1,coordinator:s.coordinator,corrections:s.corrections+1}});common.atomic(path.join(f.config.workflowDirectory,'state.json'),s);
  await assert.rejects(runtime.main(['resume',s.id]),/Git lock present \(index\.lock\)/);
  fs.unlinkSync(lock);await assert.rejects(runtime.main(['resume',s.id]),/missing or stale/);
 });
 await check('a GitHub write intent beside a native intent refuses abandonment and names both',async()=>{
  const f=await recoverable();await children(f);f.state.github={intent:{kind:'push'}};f.interrupt();
  await assert.rejects(f.recover('--abandon-native'),/native worker outcome \(child-started\) and GitHub push intent/);
  assert(!fs.existsSync(f.marker));assert.equal(f.events().length,0);assert.deepEqual(f.saved().github,{intent:{kind:'push'}});
 });
 await check('a valid saved completion refuses abandonment and recovers to review',async()=>{
  const f=await recoverable();const ids=await children(f),proofs=ids.map((child,i)=>({coordinator:f.config.coordinator,child,toolUseId:'tool_'+i}));
  common.atomic(path.join(path.dirname(f.file),'completion.json'),{binding:batch.binding(f.config),proofs,fence:batch.fence(f.config),report:'bounded handoff'});
  f.interrupt({parentCompleted:true,childCompleted:true,completionProof:proofs});
  await assert.rejects(f.recover('--abandon-native'),/resolved/);assert(!fs.existsSync(f.marker));
  await f.recover();const s=f.saved();assert.equal(s.active,null);assert.equal(s.next,'review');assert.equal(s.implemented,true);assert.equal(s.corrections,2);assert.equal(s.nativeAbandonment,undefined);
 });
 console.log(count+' native batch checks passed; offline only');
}finally{process.env=saved;fs.rmSync(root,{recursive:true,force:true});}})().catch(error=>{console.error(error.stack);process.exitCode=1;});
