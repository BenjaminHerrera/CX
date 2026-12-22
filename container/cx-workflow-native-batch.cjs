// Bounded shared-worktree dispatch. Ownership is an orchestration contract,
// verified against Git; same-UID native tools are not a filesystem sandbox.
const fs=require('node:fs'),path=require('node:path'),{spawnSync}=require('node:child_process');
const native=require('./cx-workflow-native-spawn.cjs'),common=require('./cx-workflow-parent.cjs');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const id=value=>typeof value==='string'&&/^[A-Za-z0-9_-]{1,128}$/.test(value);
// Read real commit objects only. Replace refs and commit-graph files are local
// repository state that is never pushed, so they cannot redirect the evidence.
// -C names the repository; inherited variables cannot select another one.
const gitEnv=()=>{const env={...process.env,GIT_NO_REPLACE_OBJECTS:'1'};for(const name of ['GIT_DIR','GIT_WORK_TREE','GIT_COMMON_DIR','GIT_INDEX_FILE','GIT_OBJECT_DIRECTORY','GIT_ALTERNATE_OBJECT_DIRECTORIES','GIT_GRAFT_FILE','GIT_REPLACE_REF_BASE','GIT_NAMESPACE'])delete env[name];return env;};
function git(cwd,args,{raw=false,input}={}){const r=spawnSync('git',['-C',cwd,'-c','core.commitGraph=false',...args],{encoding:raw?undefined:'utf8',input,env:gitEnv(),timeout:5000,maxBuffer:1048576});if(r.status!==0||r.error)throw Error('Batch Git evidence unavailable');return r.stdout;}
// Grafts and shallow markers rewrite parentage without changing pushed objects.
// Git still honors grafts with replace objects disabled, so refuse them.
function parentage(worktree,commits){
  const local=name=>path.resolve(worktree,git(worktree,['rev-parse','--git-path',name]).replace(/\n$/,''));
  if(fs.existsSync(local('info/grafts')))throw Error('Batch Git parentage is grafted');
  let shallow='';try{shallow=fs.readFileSync(local('shallow'),'utf8');}catch(error){if(error.code!=='ENOENT')throw error;}
  const boundary=new Set(shallow.split('\n').filter(Boolean));
  if(commits.some(commit=>boundary.has(commit)))throw Error('Batch Git history crosses a shallow boundary');
}
function ownedPaths(worktree,args,allowed,input){
  const output=git(worktree,args,{raw:true,input}),names=[];
  for(let offset=0;offset<output.length;){
    const end=output.indexOf(0,offset);
    if(end<=offset)throw Error('Batch Git path records are incomplete');
    // Compare raw filename bytes. Newlines and non-UTF-8 names are not record
    // boundaries and cannot alias a different authorized filename on decoding.
    const key=output.subarray(offset,end).toString('hex');
    if(!allowed.has(key))throw Error('Concurrent worker changed a file outside writer ownership');
    names.push(allowed.get(key));offset=end+1;
  }
  return names;
}
function assignments(value,brief){
  if(value===undefined)return null;
  if(!native.enabled(brief)||brief.workers.maxConcurrent!==2||!Array.isArray(value)||value.length!==2)throw Error('Two assignments require workers.maxConcurrent:2');
  const names=new Set(),files=new Set();let writers=0;
  return value.map(row=>{
    if(!row||Object.keys(row).sort().join(',')!=='files,instructions,mode,name'||!id(row.name)||row.name.length>32||names.has(row.name)||!['implementation','analysis'].includes(row.mode)||typeof row.instructions!=='string'||!row.instructions.trim()||Buffer.byteLength(row.instructions)>8000||!Array.isArray(row.files)||!row.files.length||row.files.length>64)throw Error('Invalid focused worker assignment');
    names.add(row.name);if(row.mode==='implementation'&&++writers>1)throw Error('A shared-worktree batch permits at most one writer');
    const owned=row.files.map(file=>{
      if(typeof file!=='string'||file.length>512||file.includes('\\')||/[\x00-\x1f\x7f]/.test(file)||path.posix.isAbsolute(file)||file.split('/').some(p=>!p||p==='.'||p==='..'||p.toLowerCase()==='.git'))throw Error('Worker ownership requires exact relative file paths');
      for(const other of files)if(other===file||other.startsWith(file+'/')||file.startsWith(other+'/'))throw Error('Worker file ownership overlaps');
      files.add(file);return file;
    });
    return {name:row.name,mode:row.mode,instructions:row.instructions,files:owned};
  });
}
function paths(worktree,rows){
  const inodes=new Set();
  for(const row of rows)for(const file of row.files){
    let current=worktree;
    for(const [index,part]of file.split('/').entries()){
      current=path.join(current,part);let stat;try{stat=fs.lstatSync(current);}catch(error){if(error.code!=='ENOENT')throw error;if(row.mode==='analysis')throw Error('Analysis ownership file is missing');break;}
      if(stat.isSymbolicLink()||(index===file.split('/').length-1?!stat.isFile():!stat.isDirectory()))throw Error('Worker ownership cannot contain aliases or directories');
      if(stat.isFile()){if(stat.nlink!==1||inodes.has(stat.dev+':'+stat.ino))throw Error('Worker ownership aliases another file');inodes.add(stat.dev+':'+stat.ino);}
    }
  }
}
function clean(worktree,after=false){const dirty=git(worktree,['status','--porcelain=v1','-z','--untracked-files=all']);if(dirty)throw Error(after?'Concurrent dispatch left '+dirty.split('\0').filter(Boolean).length+' uncommitted path(s); the selected native permissions may not allow git commit in the linked issue worktree. Commit or clean them as the owner, or select a profile that allows commits, then recover':'Concurrent dispatch requires a clean issue worktree');}
// After a proven native completion, the runtime (outside the native sandbox)
// commits what the writer left uncommitted. It stages exactly the listed paths,
// as raw bytes, and never runs hooks or fsmonitor: workers can edit tracked hook
// scripts, which must not execute outside their sandbox. The repository's
// configured identity is required; none is invented. Returns null when clean.
function runtimeCommit(worktree,{owned=null,message}){
  const run=(args,input)=>{const r=spawnSync('git',['-C',worktree,'-c','core.commitGraph=false','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',...args],{input,env:gitEnv(),timeout:30000,maxBuffer:16777216});if(r.error||r.status!==0)throw Error('Runtime commit failed at git '+args.find(arg=>!arg.startsWith('-'))+': '+String(r.stderr||'').trim().split('\n')[0].slice(0,200));return r.stdout;};
  const status=run(['status','--porcelain=v1','-z','--untracked-files=all','--no-renames']),records=[];
  for(let offset=0;offset<status.length;){const end=status.indexOf(0,offset);if(end<offset+4)throw Error('Runtime commit status records are incomplete');records.push({code:status.subarray(offset,offset+2).toString('latin1'),path:status.subarray(offset+3,end)});offset=end+1;}
  if(!records.length)return null;
  const allowed=owned&&new Set(owned.map(file=>Buffer.from(file).toString('hex'))),label=raw=>JSON.stringify(raw.toString()).slice(0,120);
  for(const {code,path:raw} of records){
    if(/[TU]/.test(code))throw Error('Runtime commit refuses a type change or unmerged path: '+label(raw));
    if(raw.toString('latin1').split('/').some(part=>!part||part==='.'||part==='..'))throw Error('Runtime commit refuses an unsafe path: '+label(raw));
    if(allowed&&!allowed.has(raw.toString('hex')))throw Error('Concurrent worker changed a file outside writer ownership');
    let stat=null;try{stat=fs.lstatSync(Buffer.concat([Buffer.from(worktree+'/'),raw]));}catch(error){if(error.code!=='ENOENT')throw error;}
    if(stat&&(stat.isSymbolicLink()||stat.isDirectory()))throw Error('Runtime commit refuses a symlink, directory or submodule path: '+label(raw));
  }
  // Index-side modes catch gitlinks and symlinks even when the worktree path is gone.
  for(const raw of [run(['diff','--cached','--raw','-z','--no-renames']),run(['diff','--raw','-z','--no-renames'])])for(let offset=0;offset<raw.length;){const end=raw.indexOf(0,offset),meta=raw.subarray(offset,end).toString('latin1'),pathEnd=raw.indexOf(0,end+1);if(end<0||pathEnd<0)throw Error('Runtime commit mode records are incomplete');
    if(/^:(?:160000|120000) |^:\d{6} (?:160000|120000) /.test(meta))throw Error('Runtime commit refuses a submodule or symlink path: '+label(raw.subarray(end+1,pathEnd)));offset=pathEnd+1;}
  try{run(['config','--get','user.name']);run(['config','--get','user.email']);}catch{throw Error('No Git author identity is configured for this repository; configure user.name and user.email, then recover');}
  run(['--literal-pathspecs','add','--pathspec-from-file=-','--pathspec-file-nul'],Buffer.concat(records.flatMap(row=>[row.path,Buffer.from([0])])));
  run(['commit','--no-verify','-q','-m',message]);
  if(run(['status','--porcelain=v1','-z','--untracked-files=all']).length)throw Error('Runtime commit left the worktree dirty');
  return {sha:run(['rev-parse','HEAD']).toString().trim(),paths:records.length};
}
function prepare(state){const rows=assignments(state.active.assignments,state.brief);paths(state.worktree,rows);clean(state.worktree);return rows;}
// Every new commit since the accepted head may touch only writer-owned paths.
// The final fence and a later sibling's creation guard both apply this audit.
function history(config){
  const rows=config.batch.assignments;git(config.worktree,['merge-base','--is-ancestor',config.head,'HEAD']);
  const writer=rows.find(row=>row.mode==='implementation'),allowed=new Map((writer?.files||[]).map(file=>[Buffer.from(file).toString('hex'),file]));
  if(!writer&&git(config.worktree,['rev-parse','HEAD']).trim()!==config.head)throw Error('Analysis-only batch changed Git HEAD');
  // Feed explicit commit IDs to diff-tree, with a separate diff against every
  // merge parent. --no-commit-id leaves only NUL-terminated filename records.
  // A later revert, including a merge resolution, cannot hide an earlier edit.
  const commits=git(config.worktree,['rev-list',config.head+'..HEAD']);
  if(commits&&!/^(?:(?:[a-f0-9]{40}|[a-f0-9]{64})\n)+$/.test(commits))throw Error('Batch Git commit evidence unavailable');
  parentage(config.worktree,commits.split('\n').filter(Boolean));
  ownedPaths(config.worktree,['diff-tree','--stdin','--root','-r','--diff-merges=separate','--no-commit-id','--name-only','--no-renames','-z'],allowed,commits);
  return allowed;
}
function fence(config){
  const rows=config.batch.assignments;paths(config.worktree,rows);clean(config.worktree,true);
  const changed=ownedPaths(config.worktree,['diff','--name-only','--no-renames','-z',config.head,'HEAD'],history(config));
  return {head:git(config.worktree,['rev-parse','HEAD']).trim(),changed,ownershipDigest:native.digest(rows)};
}
function binding(config){return {schema:1,workflow:config.workflow,action:config.action,revision:config.revision,coordinator:config.coordinator,head:config.head,planDigest:native.digest(config.batch),generationDigest:native.digest(config.launcher)};}
function authority(config,state,recovery=false){
  if(state.id!==config.workflow||state.revision!==config.revision||state.coordinator!==config.coordinator||state.active?.id!==config.action||state.active.phase!=='implement'||state.active.head!==config.head||state.worktree!==config.worktree||state.corrections!==config.corrections||native.digest(state.identity)!==config.identityDigest||native.digest(state.brief)!==config.briefDigest||native.digest(state.active.assignments)!==native.digest(config.batch.assignments)||!recovery&&state.status!=='ready')throw Error('Concurrent dispatch authority changed');
  const rows=assignments(config.batch.assignments,state.brief);if(config.batch.slots?.length!==rows.length||config.batch.slots.some((slot,i)=>slot.name!==rows[i].name||!slot.argumentsDigest))throw Error('Concurrent dispatch plan changed');
}
const target=(file,slot,kind)=>path.join(path.dirname(file),'worker-'+slot.name+'-'+kind+'.json');
function once(file,value){const fd=fs.openSync(file+'.lock','wx',0o600);try{fs.fsyncSync(fd);}finally{fs.closeSync(fd);}common.atomic(file,value);}
function read(file,slot,kind){return common.record(target(file,slot,kind));}
function intent(config,file,slot){const value=read(file,slot,'intent'),form=value.messageForm===undefined?{}:{messageForm:value.messageForm,messageDigest:value.messageDigest,messageBytes:value.messageBytes};if(!id(value.toolUseId)||value.messageForm!==undefined&&(!['plaintext','encrypted'].includes(value.messageForm)||!/^[a-f0-9]{64}$/.test(value.messageDigest||'')||!Number.isInteger(value.messageBytes))||native.digest(value)!==native.digest({...binding(config),name:slot.name,argumentsDigest:slot.argumentsDigest,toolUseId:value.toolUseId,...form}))throw Error('Concurrent worker intent changed');return value;}
function starts(config,file){return config.batch.slots.filter(slot=>fs.existsSync(target(file,slot,'start'))).map(slot=>{const start=read(file,slot,'start'),accepted=intent(config,file,slot);if(!id(start.nativeId)||native.digest(start)!==native.digest({...accepted,nativeId:start.nativeId}))throw Error('Concurrent native child identity changed');return {...start,slot};});}
async function mutex(file,fn){
  const lock=path.join(path.dirname(file),'creation.lock'),deadline=Date.now()+3500;
  for(;;){try{fs.mkdirSync(lock,{mode:0o700});break;}catch(error){if(error.code!=='EEXIST')throw error;if(Date.now()>=deadline)throw Error('Native creation ownership unresolved');await pause(10);}}
  try{return fn();}finally{fs.rmdirSync(lock);}
}
async function reserve(config,file,event,slot,form='plaintext'){
  const deadline=Date.now()+3500;
  for(;;){const accepted=await mutex(file,()=>{
    authority(config,common.record(path.join(config.workflowDirectory,'state.json')));
    if(fs.existsSync(target(file,slot,'intent'))||fs.existsSync(target(file,slot,'intent')+'.lock'))throw native.denial('consumed','Concurrent assignment was already consumed');
    const pending=config.batch.slots.filter(s=>fs.existsSync(target(file,s,'intent'))&&!fs.existsSync(target(file,s,'start')));
    if(config.batch.slots.some(s=>fs.existsSync(target(file,s,'intent'))&&intent(config,file,s).toolUseId===event.tool_use_id))throw Error('Native tool invocation was already consumed');
    if(pending.length)return false;
    // A started writer may already have committed before its sibling is created.
    // Accept only history the final fence would accept; otherwise HEAD is fixed.
    if(git(config.worktree,['rev-parse','HEAD']).trim()!==config.head){
      const writer=config.batch.assignments.find(row=>row.mode==='implementation'),writerSlot=writer&&config.batch.slots.find(row=>row.name===writer.name);
      if(!writerSlot||!fs.existsSync(target(file,writerSlot,'start')))throw Error('Concurrent dispatch head changed before its writer started');
      history(config);
    }
    if(fs.existsSync(path.join(config.workflowDirectory,'control.json'))||fs.existsSync(path.join(config.workflowDirectory,'host-restart.json')))throw Error('Concurrent dispatch stopped');
    once(target(file,slot,'intent'),{...binding(config),name:slot.name,argumentsDigest:slot.argumentsDigest,toolUseId:event.tool_use_id,...native.delivered(event.tool_input,form)});return true;
  });if(accepted)return;if(Date.now()>=deadline)throw Error('Previous native creation outcome unresolved');await pause(10);}
}
async function start(config,file,nativeId,toolUseId){
  if(!id(nativeId)||nativeId===config.coordinator)throw Error('Invalid concurrent native identity');
  return mutex(file,()=>{
    if(starts(config,file).some(row=>row.nativeId===nativeId))throw Error('Concurrent native child was reused');
    const pending=config.batch.slots.filter(slot=>fs.existsSync(target(file,slot,'intent'))&&!fs.existsSync(target(file,slot,'start')));
    if(pending.length!==1)throw Error('Native creation cannot be attributed to one assignment');const slot=pending[0],accepted=intent(config,file,slot);
    if(toolUseId&&toolUseId!==accepted.toolUseId)throw Error('Concurrent native tool identity changed');
    once(target(file,slot,'start'),{...accepted,nativeId});return {slot,...accepted,nativeId};
  });
}
async function ordinary(config,file,event){
  const root=event.session_id===config.coordinator&&!event.agent_id&&!event.parent_tool_use_id;
  if(root){if(!/(?:wait_agent|list_agents)$/.test(event.tool_name))throw Error('Concurrent dispatcher may only orchestrate its children');return;}
  // A child needs only its own durable start record, never its sibling's: the
  // coordinator may create the sibling much later. That sibling's creation guard
  // audits any commits the writer made first. The bounded wait covers only the
  // runtime recording this child's own start, and its refusal asks for a retry.
  const actor=event.agent_id||event.session_id,deadline=Date.now()+3500;let child;
  for(;;){
    const children=starts(config,file);child=children.find(row=>row.nativeId===actor);if(child)break;
    if(children.length===config.batch.slots.length)throw Error('Unrecognized concurrent tool actor');
    if(Date.now()>=deadline)throw Error('Concurrent worker start is not recorded yet; retry this tool call');await pause(10);
  }
  if(![config.coordinator,child.nativeId].includes(event.session_id))throw Error('Concurrent tool session changed');
  const row=config.batch.assignments.find(row=>row.name===child.name);
  if(/^(?:Write|Edit|MultiEdit|NotebookEdit)$/.test(event.tool_name)){
    if(row.mode!=='implementation')throw Error('Analysis worker cannot use direct editing tools');
    const filePath=event.tool_input?.file_path||event.tool_input?.notebook_path;
    if(typeof filePath!=='string'||!row.files.includes(path.relative(config.worktree,path.resolve(config.worktree,filePath))))throw Error('Direct edit exceeds worker ownership');
  }
}
async function pretool(config,file,event){
  authority(config,common.record(path.join(config.workflowDirectory,'state.json')));
  if(event.hook_event_name!=='PreToolUse'||typeof event.tool_name!=='string'||/(?:send_input|send_message|followup_task|interrupt_agent|Skill|SendMessage|TaskOutput|TaskStop)/i.test(event.tool_name))throw native.denial('follow-up','Unapproved concurrent native tool');
  if(!native.isSpawn(event.tool_name))return ordinary(config,file,event);
  const outside=check=>native.denial(check,'Native spawn is outside the concurrent plan');
  if(event.tool_name!==(config.platform==='claude'?'Agent':native.TOOL))throw outside('tool');
  if(event.session_id!==config.coordinator)throw outside('session');
  if(event.agent_id||event.parent_tool_use_id)throw outside('nested');
  if(!id(event.tool_use_id))throw outside('tool-use-id');
  // Each slot's task_name names its worker, so an encrypted call still selects one slot.
  const matches=config.batch.slots.map(slot=>({slot,form:native.inputForm(event.tool_input,slot)})).filter(row=>row.form);
  if(matches.length!==1)throw outside('arguments');
  return reserve(config,file,event,matches[0].slot,matches[0].form);
}
function consumed(config,file){return config.batch.slots.some(slot=>fs.existsSync(target(file,slot,'intent'))||fs.existsSync(target(file,slot,'intent')+'.lock'));}
function completion(state){
  const info=state.active?.nativeSpawn;if(!info?.batch)return null;
  const directory=path.join(path.resolve(process.env.CX_WORKFLOW_HOME||'/cx-env/workflows'),state.id,'native-'+state.active.id);
  if(info.file!==path.join(directory,'config.json'))throw Error('Concurrent recovery path changed');const config=common.record(info.file);authority(config,state,true);
  if(!consumed(config,info.file))return null;
  if(!fs.existsSync(path.join(directory,'completion.json')))throw Error('Concurrent native outcomes unresolved; consumed assignments cannot be replayed');
  const value=common.record(path.join(directory,'completion.json')),children=starts(config,info.file);
  if(children.length!==config.batch.slots.length||!info.parentCompleted||!info.childCompleted||native.digest(value.binding)!==native.digest(binding(config))||native.digest(value.proofs)!==native.digest(info.completionProof)||!Array.isArray(value.proofs)||value.proofs.length!==children.length||children.some(row=>!value.proofs.some(proof=>(proof.child||proof.nativeId)===row.nativeId&&proof.toolUseId===row.toolUseId))||typeof value.report!=='string'||value.report.length>8000||native.digest(value.fence)!==native.digest(fence(config)))throw Error('Concurrent native completion requires reconciliation');
  if(config.platform==='claude')for(const row of children){const {slot,...start}=row;if(native.digest(common.record(target(info.file,slot,'stop')))!==native.digest(start))throw Error('Concurrent Claude stop requires reconciliation');}
  return value;
}
module.exports={runtimeCommit,assignments,prepare,paths,clean,history,fence,binding,authority,target,intent,starts,reserve,start,pretool,consumed,completion,once};
