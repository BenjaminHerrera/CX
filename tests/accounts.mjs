#!/usr/bin/env node
// Account selection, mount boundaries and adapters; no providers or credentials.
import {tmpdir} from 'node:os';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {execFileSync,spawn,spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const temp=fs.mkdtempSync(path.join(tmpdir(),'.cx-test-accounts-'));
const home=path.join(temp,'host home'), data=path.join(temp,'private data'), project=path.join(temp,'project'), bin=path.join(temp,'bin'), log=path.join(temp,'calls');
for(const dir of [home,project,bin]) fs.mkdirSync(dir,{recursive:true});
const env=Object.fromEntries(Object.entries(process.env).filter(([k])=>!k.startsWith('CX_')&&!/^(CODEX|CLAUDE|ANTHROPIC|OPENAI)/.test(k)));
Object.assign(env,{HOME:home,CX_DATA_HOME:data,PATH:`${bin}:${process.env.PATH}`,CX_TEST_LOG:log,CX_TEST_LAUNCHER:path.join(root,'bin/cx'),CX_TEST_PROJECT:project});
const batchId='11111111-1111-4111-8111-111111111111';
const schedulerFixture=`
import fcntl, json, pathlib, sys, time
directory, identity, service, stop, fail = sys.argv[1:]
directory = pathlib.Path(directory)
directory.mkdir(parents=True, exist_ok=True)
with (directory/'consumer.lock').open('a') as lock:
    if not fail:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = dict(id=identity, service=service, status='running', identity=dict(platform='codex',account='alpha'), plan=[dict(issue=i, outcome='queued') for i in (40,41)])
    (directory/'state.json').write_text(json.dumps(state))
    print('Batch', identity, file=sys.stderr, flush=True)
    deadline = time.monotonic() + 20
    while not fail and time.monotonic() < deadline and not pathlib.Path(stop).exists():
        time.sleep(.02)
`;
fs.writeFileSync(path.join(bin,'docker'),`#!/usr/bin/env node
const fs=require('node:fs');const args=process.argv.slice(2);
fs.appendFileSync(process.env.CX_TEST_LOG,JSON.stringify(args)+'\\n');
if(args.includes('--cx-workflow-control') && process.env.CX_TEST_BATCH_RUNNER){
  const store=args.find(a=>a.endsWith(',dst=/cx-env')).split('src=')[1].split(',')[0];
  process.env.CX_WORKFLOW_HOME=store+'/workflows';
  require(${JSON.stringify(path.join(root,'tests/workflow-github.cjs'))}).hostBatch(
    args.slice(args.indexOf('--cx-workflow-control')+1),process.env.CX_TEST_BATCH_RUNNER
  ).catch(error=>{console.error(error);process.exitCode=1;});
  return;
}
if(args.includes('--cx-workflow-control')&&args.includes('CX_BATCH_FOREGROUND=1')){
  const store=args.find(a=>a.endsWith(',dst=/cx-env')).split('src=')[1].split(',')[0];
  const service=args.find(a=>a.startsWith('CX_BATCH_SERVICE=')).split('=')[1];
  const result=require('node:child_process').spawnSync('python3',['-c',${JSON.stringify(schedulerFixture)},
    store+'/workflows/batches/${batchId}','${batchId}',service,process.env.CX_TEST_STOP,
    process.env.CX_TEST_FAIL_START||''],{stdio:'inherit'});
  process.exit(result.status??1);
}
if(args[0]==='ps'){
  if(process.env.CX_TEST_DOCKER_PS_FAIL)process.exit(1);
  if(process.env.CX_TEST_CONTAINER_STATE)console.log('a'.repeat(64));
}
if(args[0]==='inspect'){
  if(process.env.CX_TEST_DOCKER_INSPECT_FAIL)process.exit(1);
  console.log(process.env.CX_TEST_CONTAINER_STATE+'\\n'+process.env.CX_TEST_CONTAINER_MOUNT);
}
if(args[0]==='image'&&args.includes('--format'))console.log(args.some(a=>a.includes('io.cx.ssh-agents'))?(process.env.CX_TEST_OLD_SSH_IMAGE?'1':'2'):(process.env.CX_TEST_OLD_IMAGE?'0':'1'));
if(args.includes('/opt/cx-mcp-check.mjs')&&process.env.CX_TEST_PREFLIGHT_FAIL){console.error('adapter_permission: EACCES fixture');process.exit(31);}
if(args.includes('/cx-connection')&&args.includes('CX_AGENT='+process.env.CX_TEST_CONNECTION_FAIL))process.exit(31);
if(args.includes('/opt/cx-session-tools/cx-sessions.mjs')&&args.includes('batch')){
  const agent=args.includes('CX_SESSION_CODEX_HISTORY=/cx-history')?'codex':'claude';
  require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
    const {op,id}=JSON.parse(line);
    console.log(JSON.stringify({op,id,result:op==='check'?{agent,ids:[id]}:agent,queued:false}));
  });
}
if(args.includes('/opt/cx-session-tools/cx-session-menu.mjs'))console.log('{"rows":[]}');
if(args[0]==='run'&&process.env.CX_TEST_CONVERSATION)
  // Can Discord (exclusive) and a second terminal (shared) open it now?
  fs.writeFileSync(process.env.CX_TEST_CONVERSATION+'.seen',['-x','-s'].map(mode=>require('node:child_process').spawnSync('flock',['-n',mode,process.env.CX_TEST_CONVERSATION,'true']).status).join());
if(args[0]==='run'&&process.env.CX_TEST_SLOW)require('node:child_process').spawnSync('sleep',['1']);
if(args[0]==='run'&&process.env.CX_TEST_EXIT)process.exit(Number(process.env.CX_TEST_EXIT));
if(args[0]==='run'&&process.env.CX_TEST_LIVE_DIR&&!fs.readdirSync(process.env.CX_TEST_LIVE_DIR).length)process.exit(77);
`,{mode:0o755});
const launcher=path.join(root,'bin/cx');
function run(args=[],extra={}){const r=spawnSync('bash',[launcher,...args],{cwd:project,env:{...env,...extra},encoding:'utf8'});return r;}
function ok(args=[],extra={}){const r=run(args,extra);assert.equal(r.status,0,r.stderr);return r;}
function calls(){return fs.existsSync(log)?fs.readFileSync(log,'utf8').trim().split('\n').filter(Boolean).map(JSON.parse):[];}
function last(){return calls().filter(a=>a[0]==='run').at(-1);}
function clear(){fs.writeFileSync(log,'');}
function add(agent,account,auth='subscription'){ok(['accounts','add','--agent',agent,'--account',account,'--auth',auth]);}
function pair(agent,account,...args){return ['--agent',agent,project,'--account',account,...args];}
let checks=0;
function check(name,fn){fn();console.log(`ok ${++checks} - ${name}`);}
try {
check('metadata creation, listing and defaults require no Docker or login',()=>{
  add('codex','alpha');add('codex','beta','api-key');add('claude','work');add('claude','api','api-key');
  assert.match(ok(['accounts','list']).stdout,/codex\talpha\tsubscription/);
  assert.equal(calls().length,0);assert.equal(fs.existsSync(path.join(home,'.codex')),false);
  assert.notEqual(run(['accounts','add','--agent','codex','--account','alpha','--auth','subscription']).status,0);
  assert.notEqual(run(['accounts','add','--agent','codex','--account','../bad','--auth','api-key']).status,0);
  assert.equal(fs.statSync(data).mode&0o777,0o700);
  assert.equal(fs.readFileSync(path.join(data,'profiles/codex/beta/auth-mode'),'utf8'),'api-key\n');
});
check('issue launcher selects managed CLI and preserves preset arguments',()=>{
  const args=['workflows','issue','33','--project',project,'--cli','codex','--account','alpha','--check','unit=echo test'];
  assert.notEqual(run(args).status,0);
  ok([...args,'--authorize']);
  const docker=last();
  assert.ok(docker.includes('CX_AGENT=codex'));
  assert.deepEqual(docker.slice(docker.indexOf('--cx-workflow-control')),
    ['--cx-workflow-control','issue','--project','/workspace/main','33','--cli','codex','--check','unit=echo test','--authorize','--background']);
  clear();
});
check('workflow launcher finds a repository anywhere below the shared folders',()=>{
  const space=path.join(temp,'space'),web=path.join(space,'v2/my web'),libs=path.join(temp,'my libs'),tool=path.join(libs,'tool');
  for(const folder of [web,tool])fs.mkdirSync(folder,{recursive:true});
  fs.symlinkSync(libs,path.join(space,'outside'));
  const start=(...args)=>['workflows','issue','33','--project',space,'--cli','codex','--account','alpha','--authorize',...args];
  const inside=docker=>docker[docker.indexOf('--project')+1],mounts=docker=>docker.filter(value=>/^type=bind,.*dst=\/workspace\//.test(value));
  for(const repository of ['v2/my web',web,path.join(space,'v2/../v2/my web/')]){
    ok(start('--repository',repository));
    assert.equal(inside(last()),'/workspace/main/v2/my web');
    assert.deepEqual(mounts(last()),['type=bind,src='+space+',dst=/workspace/main']);
  }
  ok(start('--repository',space));
  assert.equal(inside(last()),'/workspace/main');
  // An added folder is there for the workers, also if the repository is somewhere else.
  for(const [repository,expected] of [[tool,'/workspace/cx-external/my_libs/tool'],[libs,'/workspace/cx-external/my_libs'],[web,'/workspace/main/v2/my web']]){
    ok(start('--add-dir',libs,'--repository',repository));
    assert.equal(inside(last()),expected);
    assert.ok(mounts(last()).includes('type=bind,src='+libs+',dst=/workspace/cx-external/my_libs'));
    assert.ok(!last().includes('--add-dir'));
  }
  // The same through the setting that a queue keeps for all its later commands.
  ok(start('--repository',tool),{CX_WORKFLOW_FOLDERS:libs+'\n'});
  assert.equal(inside(last()),'/workspace/cx-external/my_libs/tool');
  assert.match(run(start('--repository',tool)).stderr,/has to be inside the project or a folder from --add-dir/);
  assert.match(run(start('--repository','outside')).stderr,/has to be inside the project or a folder from --add-dir/);
  assert.match(run(start('--repository','missing')).stderr,/No such folder/);
  assert.match(run(start('--add-dir',path.join(temp,'missing'))).stderr,/requires a directory/);
  assert.match(run(['workflows','issues','--resume',batchId,'--repository',web,'--authorize']).stderr,/A batch keeps its repository/);
  // Every later start of a batch gets the folders of the first one, also the start after an answer in Discord, which knows nothing of them.
  const saved=path.join(data,'workflow-folders',batchId);
  fs.mkdirSync(path.dirname(saved),{recursive:true,mode:0o700});fs.writeFileSync(saved,libs+'\n',{mode:0o600});
  const store=/^Path: (.*)$/m.exec(ok(['env','which',space]).stdout)[1],state=path.join(store,'workflows/batches',batchId);
  fs.mkdirSync(state,{recursive:true,mode:0o700});fs.writeFileSync(path.join(state,'state.json'),JSON.stringify({id:batchId,identity:{platform:'codex',account:'alpha'}}));
  ok(['workflows','issues','--resume',batchId,'--project',space,'--authorize'],{CX_DISCORD_STARTER:batchId});
  assert.ok(mounts(last()).includes('type=bind,src='+libs+',dst=/workspace/cx-external/my_libs'));
  assert.ok(!last().some(item=>item.startsWith('CODEX_THREAD_ID=')));  // A batch keeps the conversation that it was started from.
  for(const [extra,wanted] of [[{},[]],[{CX_DISCORD_STARTER:'x'},[]],[{CX_DISCORD_STARTER:batchId},['CLAUDE_CODE_SESSION_ID='+batchId]]]){
    ok(['workflows','issues','7','--project',space,'--cli','claude','--account','work','--authorize'],extra);
    assert.deepEqual(last().filter(item=>/^(?:CODEX_THREAD_ID|CLAUDE_CODE_SESSION_ID)=/.test(item)),wanted);
  }
  ok(['--cx-batch-control',space,'codex','alpha',batchId,'stopped','recover','x']);
  assert.ok(mounts(last()).includes('type=bind,src='+libs+',dst=/workspace/cx-external/my_libs'));
  // The same for the login of a supervised queue: a shell or a bot without CX_GH_TOKEN_FILE must not start it without one.
  const login=path.join(temp,'saved token'),record=path.join(data,'supervisor',batchId+'.json'),token='type=bind,src='+login+',dst=/cx-github-token,readonly';
  fs.mkdirSync(path.dirname(record),{recursive:true,mode:0o700});fs.writeFileSync(login,'fixture_token\n',{mode:0o600});
  fs.writeFileSync(record,JSON.stringify({id:batchId,settings:{CX_GH_TOKEN_FILE:login}}),{mode:0o600});
  for(const command of [['workflows','issues','--resume',batchId,'--project',space,'--authorize'],['--cx-batch-control',space,'codex','alpha',batchId,'stopped','recover','x']]){
    ok(command);assert.ok(last().includes(token),command[0]);
  }
  // Every batch keeps the last login that somebody gave it, also without a supervisor. After an answer in Discord, the one of the bot does not count.
  const newer=path.join(temp,'newer token'),kept=path.join(data,'workflow-logins',batchId),mounted=file=>'type=bind,src='+file+',dst=/cx-github-token,readonly';
  fs.writeFileSync(newer,'fixture_token\n',{mode:0o600});fs.mkdirSync(path.dirname(kept),{recursive:true,mode:0o700});fs.writeFileSync(kept,newer+'\n',{mode:0o600});
  ok(['workflows','issues','--resume',batchId,'--project',space,'--authorize']);assert.ok(last().includes(mounted(newer)));
  ok(['workflows','issues','--resume',batchId,'--project',space,'--authorize'],{CX_GH_TOKEN_FILE:login});assert.ok(last().includes(mounted(login)));
  ok(['workflows','issues','--resume',batchId,'--project',space,'--authorize','--answered'],{CX_GH_TOKEN_FILE:login});assert.ok(last().includes(mounted(newer)));
  fs.rmSync(path.dirname(kept),{recursive:true});
  fs.rmSync(login);ok(['workflows','issues','--resume',batchId,'--project',space,'--authorize']);
  assert.ok(!last().some(item=>item.includes('/cx-github-token')));  // Its message then says what is missing.
  fs.rmSync(path.dirname(record),{recursive:true});
  fs.rmSync(path.join(data,'workflow-folders'),{recursive:true});fs.rmSync(state,{recursive:true});
  // An assistant that only looks gets the folders without a way to change them. An ordinary session does not get them.
  const session=['--agent','codex','--account','alpha',space,'exec','x'];
  ok(session,{CX_WORKFLOW_FOLDERS:libs,CX_LOOK_ONLY:'1'});
  assert.deepEqual(mounts(last()),['type=bind,src='+space+',dst=/workspace/main,readonly','type=bind,src='+libs+',dst=/workspace/cx-external/my_libs,readonly']);
  ok(session,{CX_WORKFLOW_FOLDERS:libs});
  assert.deepEqual(mounts(last()),['type=bind,src='+space+',dst=/workspace/main']);
  clear();
});
check('batch launcher detaches the host, resumes in the same project and renders totals',()=>{
  const id=batchId,child='22222222-2222-4222-8222-222222222222';
  const args=['workflows','issues','--project',project,'--cli','codex','--account','alpha'];
  const restart=['workflows','issue','40','--project',project,'--cli','codex','--account','alpha','--restart'];
  for(const command of [[...args,'40','41'],restart]){
    const stop=path.join(temp,'stop-'+command[1]);
    let lock;
    try {
      const conversation='55555555-5555-4555-8555-555555555555';
      const started=ok([...command,'--background','--authorize'],{CX_TEST_STOP:stop,CX_DISCORD_STARTER:conversation});
      const docker=last();
      // Sessions shows the work below the conversation that asked for it.
      assert.ok(docker.includes('CODEX_THREAD_ID='+conversation),command[1]);
      const mount=docker.find(a=>a.endsWith(',dst=/cx-env')).split('src=')[1].split(',')[0];
      lock=path.join(mount,'workflows','batches',id,'consumer.lock');
      assert.equal(JSON.parse(started.stdout).id,id);
      assert.ok(docker.includes('CX_AGENT=codex'));
      assert.ok(docker.includes('CX_BATCH_FOREGROUND=1'));
      const expected=command===restart
        ? ['issue','--project','/workspace/main','40','--cli','codex','--restart','--authorize','--background']
        : ['issues','--project','/workspace/main','40','41','--authorize','--cli','codex'];
      assert.deepEqual(docker.slice(docker.indexOf('--cx-workflow-control')),['--cx-workflow-control',...expected]);
      assert.equal(spawnSync('flock',['-n','-E','42',lock,'true']).status,42);
      assert.equal(JSON.parse(ok(['workflows','status',id]).stdout).status,'running');
    } finally {
      fs.writeFileSync(stop,'');
      if(lock)assert.equal(spawnSync('flock',['-w','5',lock,'true']).status,0);
    }
  }
  // The fake Docker service has exited and released the scheduler lock.
  assert.equal(JSON.parse(ok(['workflows','status',id]).stdout).status,'stopped');
  const bare=['workflows','issues','--resume',id,'--authorize'];
  for(const flags of [[],['--cli','codex'],['--account','alpha']]){
    ok([...bare,...flags]);
    assert(last().includes('CX_ACCOUNT=alpha')&&last().includes('CX_AGENT=codex'));
  }
  for(const [flag,value,saved] of [['--cli','claude','codex'],['--account','beta','alpha']]){
    const result=run([...bare,flag,value,'--background']);
    assert.notEqual(result.status,0);
    assert(result.stderr.includes(flag)&&result.stderr.includes(value)&&result.stderr.includes(saved),result.stderr);
  }
  const resume=mode=>run([...args,'--resume',id,'--authorize'],{CX_TEST_BATCH_RUNNER:mode});
  const stopped=resume('stop');
  assert.equal(stopped.status,0,stopped.stderr);
  assert.match(stopped.stdout,/interrupted/);
  assert.notEqual(resume('kill').status,0);
  const store=last().find(a=>a.endsWith(',dst=/cx-env')).split('src=')[1].split(',')[0]+'/workflows';
  const killed=JSON.parse(fs.readFileSync(path.join(store,'batches',id,'state.json'))).plan[1].workflowId;
  const killedState=JSON.parse(fs.readFileSync(path.join(store,killed,'state.json')));
  assert.ok(killedState.consumer && !killedState.idleStop);
  assert.ok(fs.existsSync(path.join(store,killed,'consumer.lock')));
  const idle=JSON.parse(fs.readFileSync(path.join(store,'batches',id,'state.json'))).plan[0].workflowId;
  const dir=path.join(store,idle),tree=path.join(dir,'worktree'),context=path.join(dir,'issue.json');
  const before=fs.readFileSync(path.join(dir,'state.json'),'utf8');
  const refused=()=>{
    const result=resume('continue');
    assert.equal(result.status,0,result.stderr);
    assert.ok(result.stderr.includes('cx workflows recover '+idle+' --reconciled'),result.stderr);
    assert.doesNotMatch(result.stderr,/Continued idle issue/);
    assert.equal(fs.readFileSync(path.join(dir,'state.json'),'utf8'),before);
    assert.doesNotMatch(fs.readFileSync(path.join(dir,'events.jsonl'),'utf8'),/batch-idle-resume/);
  };
  fs.renameSync(context,context+'.saved');
  refused();
  fs.renameSync(context+'.saved',context);
  fs.renameSync(tree,tree+'.moved');
  fs.symlinkSync(tree+'.moved',tree);
  refused();
  fs.unlinkSync(tree);
  fs.renameSync(tree+'.moved',tree);
  const continued=resume('continue');
  assert.equal(continued.status,0,continued.stderr);
  assert.match(continued.stderr,/Continued idle issue #40/);
  assert.ok(continued.stderr.includes('cx workflows recover '+killed+' --reconciled'));
  assert.deepEqual(last().slice(-4),['issues','--resume',id,'--authorize']);
  const failed=run([...restart,'--background','--authorize'],{CX_TEST_FAIL_START:'1'});
  assert.notEqual(failed.status,0);
  assert.match(failed.stderr,/Scheduler startup unconfirmed/);
  assert.ok(failed.stderr.includes('cx workflows issues --resume '+id+' --authorize --background'));
  assert.equal(JSON.parse(ok(['workflows','status',id]).stdout).status,'stopped');
  ok([...args,'--resume',id,'--authorize']);
  assert.deepEqual(last().slice(-4),['issues','--resume',id,'--authorize']);
  const save=(name,value)=>{
    fs.mkdirSync(path.join(store,name),{recursive:true});
    fs.writeFileSync(path.join(store,name,'state.json'),JSON.stringify(value));
  };
  save('batches/'+id,{id,status:'finished',budget:13,budgetReached:true,plan:[{issue:40,workflowId:child,outcome:'failed'},
    {issue:41,outcome:'skipped',unmerged:[40]},{issue:42,outcome:'skipped',reason:'token budget reached'}]});
  save(child,{id:child,status:'blocked',batchId:id,issueReport:{decisionsNeeded:['Which path?']},brief:{task:'fixture',github:{issue:40}},preset:{rounds:2},
    measurements:{coordinator:{input:5,output:2,cached:1,wallMs:300},implementer:{input:3,output:4,cached:0,wallMs:90}}});
  const view=JSON.parse(ok(['workflows','list','--batch',id,'--json']).stdout);
  assert.deepEqual(view.totals,{input:8,output:6,cached:1,wallMs:390,rounds:2,tokens:14});
  assert.equal(view.issues[0].question,'Which path?');
  assert.deepEqual(JSON.parse(ok(['workflows','status',id]).stdout),view);
  assert.equal(view.budgetReached,true);
  assert.deepEqual(JSON.parse(ok(['workflows','list','--batch',id.slice(0,8),'--json']).stdout),view);
  assert.match(run(['workflows','list','--batch','ffffffff']).stderr,/No batch in this project starts with ffffffff/);
  assert.match(run(['workflows','list','--batch','nope']).stderr,/first eight characters/);
  const twin=id.slice(0,8)+'-0000-4000-8000-000000000000';fs.mkdirSync(path.join(store,'batches',twin));
  assert.match(run(['workflows','list','--batch',id.slice(0,8)]).stderr,/Several batches start with/);
  fs.rmdirSync(path.join(store,'batches',twin));
  const watch=ok(['workflows','watch','--batch',id]).stdout;
  assert.match(watch,/#41 skipped - unmerged #40/);
  assert.match(watch,/Token budget 13 reached/);
  assert.match(watch,/#42 skipped - token budget reached/);
  clear();
});
check('removal infers either CLI and preserves shared history and other profiles',()=>{
  clear();
  for(const agent of ['codex','claude']){
    const name=`remove-${agent}`;add(agent,name);
    const profile=path.join(data,'profiles',agent,name),history=path.join(data,'history',agent,'remove-fixture');
    fs.mkdirSync(history,{recursive:true});fs.writeFileSync(path.join(history,'conversation'),'keep');
    fs.mkdirSync(path.join(profile,'home'));fs.writeFileSync(path.join(profile,'home','auth.json'),'disposable');
    fs.symlinkSync(history,path.join(profile,'home','history'));
    fs.symlinkSync(path.join(history,'conversation'),path.join(profile,'home','history.jsonl'));
    ok(['accounts','default','--agent','codex','--account','alpha']);
    const result=ok(['accounts','remove',name]);assert.match(result.stdout,new RegExp(`Removed ${agent}/${name}`));
    assert.equal(fs.existsSync(profile),false);assert.equal(fs.readFileSync(path.join(history,'conversation'),'utf8'),'keep');
    assert.equal(fs.readFileSync(path.join(data,'automation-default'),'utf8'),'codex\nalpha\n');
  }
  assert.equal(fs.readFileSync(path.join(data,'profiles/codex/alpha/auth-mode'),'utf8'),'subscription\n');
  assert.equal(calls().length,0);
});
check('ambiguous removal requires a CLI and only clears a matching default',()=>{
  for(const agent of ['codex','claude'])add(agent,'duplicate');
  ok(['accounts','default','--agent','claude','--account','duplicate']);
  const ambiguous=run(['accounts','remove','duplicate']);assert.notEqual(ambiguous.status,0);assert.match(ambiguous.stderr,/both CLIs/);
  for(const agent of ['codex','claude'])assert.equal(fs.existsSync(path.join(data,'profiles',agent,'duplicate')),true);
  ok(['accounts','remove','duplicate','--agent','codex']);
  assert.equal(fs.readFileSync(path.join(data,'automation-default'),'utf8'),'claude\nduplicate\n');
  assert.equal(fs.existsSync(path.join(data,'profiles/codex/duplicate')),false);
  const result=ok(['accounts','remove','--agent=claude','--account=duplicate']);assert.match(result.stdout,/Cleared automation default/);
  assert.equal(fs.existsSync(path.join(data,'automation-default')),false);
  assert.equal(fs.existsSync(path.join(data,'profiles/claude/duplicate')),false);
});
check('invalid, missing and extra removal arguments do not delete profiles',()=>{
  for(const args of [[],['missing'],['../alpha'],['alpha','extra'],['alpha','--account','alpha'],['alpha','--agent','other'],['alpha','--auth','api-key'],['--account','../alpha'],['--account='],['--agent','codex']]){
    const result=run(['accounts','remove',...args]);assert.notEqual(result.status,0,JSON.stringify(args));
    assert.equal(fs.existsSync(path.join(data,'profiles/codex/alpha/auth-mode')),true);
  }
});
check('session removal mounts only shared histories and read-only tools without login or networking',()=>{
  const id='01234567-89ab-cdef-0123-456789abcdef';
  for(const agent of ['codex','claude'])fs.mkdirSync(path.join(data,'history',agent),{recursive:true});
  clear();ok(['sessions','remove',id]);
  let a=last();assert.equal(a.at(-1),'batch');assert.ok(a.includes('-i'));
  assert.equal(calls().filter(args=>args.includes('batch')).length,1);
  assert.ok(a.includes('none'));assert.equal(a[a.indexOf('--network')+1],'none');
  assert.equal(a[a.indexOf('--entrypoint')+1],'node');
  for(const agent of ['codex','claude'])assert.ok(a.some(x=>x.startsWith(`type=bind,src=${data}/history/${agent},`)));
  assert.equal(a.some(x=>x.includes('/profiles/')||x.includes('dst=/workspace/main')||x.includes('API_KEY')),false);
  assert.equal(a.filter(x=>x.includes('cx-session-tools/')&&x.endsWith(',readonly')).length,4);
  clear();ok(['sessions','menu-backend']);const menu=last();
  assert.ok(menu.includes('-i'));assert.equal(menu[menu.indexOf('--network')+1],'none');
  assert.equal(menu.at(-1),'/opt/cx-session-tools/cx-session-menu.mjs');
  assert.ok(menu.includes('CX_SESSION_CODEX_HOME=/codex-home'));
  assert.equal(menu.some(x=>x.includes('/profiles/')||x.includes('dst=/workspace/main')),false);
  clear();assert.notEqual(run(['sessions','select']).status,0);assert.equal(calls().length,0);
  clear();ok(['sessions','remove',id,'--agent','claude']);a=last();
  assert.equal(a.at(-1),'batch');
  assert.equal(a.some(x=>x.startsWith(`type=bind,src=${data}/history/codex,`)),false);
  for(const args of [[],['remove'],['remove','short'],['remove',id,'extra'],['remove',id,'--account','alpha'],['list']]){
    clear();assert.notEqual(run(['sessions',...args]).status,0);assert.equal(calls().length,0);
  }
  clear();assert.notEqual(run(['sessions','remove',id],{CX_CODEX_HOME:path.join(temp,'legacy')}).status,0);assert.equal(calls().length,0);
  fs.renameSync(path.join(data,'history'),path.join(data,'history-backup'));fs.symlinkSync(path.join(data,'history-backup'),path.join(data,'history'));
  try{clear();assert.notEqual(run(['sessions','remove',id]).status,0);assert.equal(calls().length,0);}
  finally{fs.unlinkSync(path.join(data,'history'));fs.renameSync(path.join(data,'history-backup'),path.join(data,'history'));}
});
check('removal refuses symlinked storage and invalid metadata without touching targets',()=>{
  const isolated=path.join(temp,'remove storage'),outside=path.join(temp,'outside removal');
  fs.mkdirSync(outside);fs.writeFileSync(path.join(outside,'auth-mode'),'subscription\n');fs.writeFileSync(path.join(outside,'sentinel'),'keep');
  const remove=()=>run(['accounts','remove','target','--agent','codex'],{CX_DATA_HOME:isolated});
  for(const level of ['profiles','profiles/codex','profiles/codex/target','profiles/codex/target/auth-mode']){
    fs.mkdirSync(path.dirname(path.join(isolated,level)),{recursive:true});
    fs.symlinkSync(level.endsWith('auth-mode')?path.join(outside,'auth-mode'):outside,path.join(isolated,level));
    const result=remove();assert.notEqual(result.status,0,level);assert.equal(fs.readFileSync(path.join(outside,'sentinel'),'utf8'),'keep');
    fs.rmSync(isolated,{recursive:true,force:true});
  }
  fs.mkdirSync(path.join(isolated,'profiles/codex/target'),{recursive:true});
  fs.writeFileSync(path.join(isolated,'profiles/codex/target/auth-mode'),'invalid');
  assert.notEqual(remove().status,0);assert.equal(fs.existsSync(path.join(isolated,'profiles/codex/target')),true);
});
check('scripts fail without selection and use an explicit automation default',()=>{
  clear();assert.notEqual(run([project,'exec','task']).status,0);assert.equal(last(),undefined);
  ok(['accounts','default','--agent','codex','--account','alpha']);
  ok([project,'exec','task']);assert.ok(last().includes('CX_ACCOUNT=alpha'));
  assert.notEqual(run(['--agent','claude',project]).status,0);
});
check('wrapper selection before/after workspace preserves native profile and -- boundary',()=>{
  clear();ok(pair('codex','beta','--profile','native','exec','task','--','--agent','custom','--account','literal'));
  const a=last();assert.deepEqual(a.slice(-10),['--profile','native','exec','--skip-git-repo-check','task','--','--agent','custom','--account','literal'].slice(-10));
  assert.ok(a.includes('CX_AUTH_MODE=api-key'));
  ok([project,'-p','--agent','claude','--account','work','native print task']);
  assert.ok(last().includes('CX_AGENT=claude'));
  ok(pair('claude','work','-c'));assert.equal(last().at(-1),'-c');
  assert.equal(run(pair('codex','beta','exec','-'),{CX_TEST_EXIT:'23'}).status,23);
});
check('finite Claude runtime is explicit per invocation and inherited only by eligible owner reentry',()=>{
  clear();ok(pair('claude','work','--claude-parent-runtime','120'));assert.ok(last().includes('CX_CLAUDE_PARENT_RUNTIME_SECONDS=120'));assert.equal(last().includes('--claude-parent-runtime'),false);
  clear();ok(pair('claude','work'),{CX_CLAUDE_PARENT_RUNTIME_SECONDS:'300'});assert.ok(last().includes('CX_CLAUDE_PARENT_RUNTIME_SECONDS=300'));
  clear();ok(pair('claude','work','--claude-parent-runtime','240'),{CX_CLAUDE_PARENT_RUNTIME_SECONDS:'300'});assert.ok(last().includes('CX_CLAUDE_PARENT_RUNTIME_SECONDS=240'));
  for(const args of [pair('codex','alpha'),pair('claude','work','exec','synthetic task'),pair('claude','work','-p','synthetic task')]){clear();ok(args,{CX_CLAUDE_PARENT_RUNTIME_SECONDS:'300'});assert.equal(last().some(arg=>arg.startsWith('CX_CLAUDE_PARENT_RUNTIME_SECONDS=')),false);}
  clear();ok([project,'exec','synthetic task'],{CX_CODEX_HOME:path.join(temp,'runtime-legacy'),CX_CLAUDE_PARENT_RUNTIME_SECONDS:'300'});assert.equal(last().some(arg=>arg.startsWith('CX_CLAUDE_PARENT_RUNTIME_SECONDS=')),false);
  for(const args of [pair('codex','alpha','--claude-parent-runtime','120'),pair('claude','work','--claude-parent-runtime','120','--claude-parent-runtime','120'),pair('claude','work','--claude-parent-runtime','120','exec','synthetic task'),pair('claude','work','--claude-parent-runtime','59')]){clear();assert.notEqual(run(args).status,0);assert.equal(last(),undefined);}
});
check('only selected account and its own CLI history are mounted; refresh paths are directories',()=>{
  for(const [agent,name] of [['codex','alpha'],['codex','beta'],['claude','work']]){
    clear();ok(pair(agent,name));const a=last();const mounts=a.filter(x=>x.startsWith('type=bind,'));
    assert.ok(mounts.includes(`type=bind,src=${data}/profiles/${agent}/${name}/home,dst=/${agent==='codex'?'codex':'claude'}-home`));
    assert.ok(mounts.includes(`type=bind,src=${data}/history/${agent},dst=/cx-history`));
    assert.equal(mounts.some(x=>x===`type=bind,src=${data},dst=/cx-history`),false);
    assert.equal(mounts.filter(x=>x.includes('/profiles/')).length,1);
    assert.equal(a.some(x=>x.includes('ANTHROPIC_API_KEY')||x.includes('OPENAI_API_KEY')),false);
  }
  assert.equal(fs.readlinkSync(`${data}/profiles/codex/alpha/home/sessions`),'/cx-history/sessions');
  assert.equal(fs.readlinkSync(`${data}/profiles/codex/beta/home/session_index.jsonl`),'/cx-history/session_index.jsonl');
  assert.equal(fs.readlinkSync(`${data}/profiles/claude/work/home/projects`),'/cx-history/projects');
});
check('all account homes and native credentials are protected from workspace/add mounts',()=>{
  const other=`${data}/profiles/codex/alpha/home`;fs.writeFileSync(`${other}/auth.json`,'fixture');
  const alias=path.join(temp,'alias');fs.symlinkSync(`${other}/auth.json`,alias);
  for(const args of [pair('codex','beta','--add-file',alias),pair('codex','beta','--add-dir',other),['--agent','codex','--account','beta',data]]){
    clear();assert.notEqual(run(args).status,0);assert.equal(last(),undefined);
  }
  assert.notEqual(run(['accounts','add','--agent','codex','--account','bad','--auth','api-key'],{CX_DATA_HOME:path.join(home,'.codex')}).status,0);
});
check('auth routes only to the chosen profile; shell and old images have clear behavior',()=>{
  for(const action of ['--login','--auth-status','--logout']){
    clear();ok(['--agent','claude','--account','api',action]);
    assert.deepEqual(last().slice(-2),['--cx-auth',action==='--auth-status'?'status':action.slice(2)]);
  }
  clear();ok(['--shell']);assert.equal(last().some(x=>x.includes('/profiles/')||x.includes('/history/')),false);
  assert.match(run(pair('claude','work'),{CX_TEST_OLD_IMAGE:'1'}).stderr,/rebuild/);
  const legacy=path.join(temp,'legacy');clear();ok([project,'exec','task'],{CX_CODEX_HOME:legacy});
  assert.ok(last().includes(`type=bind,src=${legacy},dst=/codex-home`));
  assert.notEqual(run(pair('claude','work'),{CX_CODEX_HOME:legacy}).status,0);
});
check('GitHub token files mount read-only for local and SSH assistant launches only',()=>{
  const file=path.join(temp,'github token file'), value='github_pat_fixture_value';
  fs.writeFileSync(file,value+'\n',{mode:0o600});
  const extra={CX_GH_TOKEN_FILE:file,GH_TOKEN:'ambient_host_token'};
  const mount=`type=bind,src=${file},dst=/cx-github-token,readonly`;
  for (const [agent,account] of [['codex','alpha'],['claude','work']]) {
    for (const ssh of [false,true]) {
      clear();
      const result=ok(pair(agent,account,'--version'),{
        ...extra,...(ssh?{CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'fixture'}:{})
      });
      assert.ok(last().includes(mount));
      assert.equal(calls().filter(args=>args.includes(mount)).length,1);
      assert.doesNotMatch(JSON.stringify(calls())+result.stdout+result.stderr,/github_pat_fixture_value|ambient_host_token/);
    }
  }
  clear();ok(['--agent','codex','--account','alpha','--auth-status'],extra);
  assert.ok(!last().includes(mount));
  clear();ok(pair('codex','alpha','--version'),{GH_TOKEN:'ambient_host_token'});
  assert.doesNotMatch(JSON.stringify(calls()),/cx-github-token|ambient_host_token/);
  clear();
  const missing=run(pair('codex','alpha','--version'),{CX_GH_TOKEN_FILE:file+'.missing'});
  assert.notEqual(missing.status,0);
  assert.match(missing.stderr,/CX_GH_TOKEN_FILE.*readable file/);
  assert.equal(last(),undefined);
});

check('connection diagnostic resolves profiles independently and never mounts shared history',()=>{
  const diagnosticData=path.join(temp,'connection profiles');
  const profiles=path.join(diagnosticData,'profiles');
  const extra={CX_DATA_HOME:diagnosticData};
  clear();
  const missing=run(['test_connection'],extra);
  assert.equal(missing.status,1);
  assert.match(missing.stdout,/codex: no managed profile/);
  assert.match(missing.stdout,/claude: no managed profile/);
  assert.equal(last(),undefined);
  for(const profile of ['codex/one','codex/two','claude/only']){
    const entry=path.join(profiles,profile);
    fs.mkdirSync(path.join(entry,'home'),{recursive:true});
    fs.writeFileSync(path.join(entry,'auth-mode'),'subscription\n');
  }
  const shared=path.join(diagnosticData,'history');
  fs.mkdirSync(shared);
  fs.writeFileSync(path.join(shared,'existing'),'keep');
  clear();
  const ambiguous=run(['test_connection'],extra);
  assert.equal(ambiguous.status,1);
  assert.match(ambiguous.stdout,/codex: multiple profiles/);
  assert.match(ambiguous.stdout,/Checking claude\/only/);
  fs.writeFileSync(path.join(diagnosticData,'automation-default'),'codex\ntwo\n');
  for(const fail of ['codex','claude','']){
    clear();
    const result=run(['test_connection'],{...extra,CX_TEST_CONNECTION_FAIL:fail});
    assert.equal(result.status,fail?1:0,result.stdout+result.stderr);
    assert.match(result.stdout,/Checking codex\/two/);
    assert.match(result.stdout,/Checking claude\/only/);
    const probes=calls().filter(args=>args[0]==='run');
    assert.equal(probes.length,2);
    for(const args of probes){
      assert.ok(args.includes('/cx-connection'));
      assert.ok(args.some(arg=>arg.endsWith('dst=/cx-probe-profile,readonly')));
      assert.ok(!args.some(arg=>arg.includes('/cx-history')||arg.includes('CODEX_SQLITE_HOME')));
    }
    assert.deepEqual(fs.readdirSync(shared),['existing']);
    assert.equal(fs.readFileSync(path.join(shared,'existing'),'utf8'),'keep');
  }
});

check('gh reads only the mounted token and preserves native permission failures without printing secrets',()=>{
  const file=path.join(temp,'gh-token'), wrapper=path.join(bin,'cx-gh-fixture'), native=path.join(bin,'gh-fixture');
  fs.writeFileSync(native,`#!/usr/bin/env bash
if [[ $1 == --version ]]; then echo gh fixture; exit; fi
case "$GH_TOKEN" in
  github_pat_valid)
    [[ "$GH_PROMPT_DISABLED" == 1 && -z "$GH_DEBUG" && -z "$GITHUB_TOKEN" ]] || exit 70
    if [[ "$2" == repos/private ]]; then echo 'HTTP 403: insufficient scope' >&2; exit 1; fi
    echo fixture-user ;;
  github_pat_invalid) echo 'HTTP 401: Bad credentials' >&2; exit 1 ;;
  *) echo 'GitHub authentication required' >&2; exit 1 ;;
esac
`,{mode:0o755});
  const shim=fs.readFileSync(path.join(root,'container/cx-gh'),'utf8')
    .replace('token_file=/cx-github-token',`token_file="${file}"`)
    .replace('exec /usr/bin/gh',`exec "${native}"`);
  fs.writeFileSync(wrapper,shim);
  const gh=(args,extra={})=>spawnSync('bash',[wrapper,...args],{env:{...env,...extra},encoding:'utf8'});
  assert.equal(gh(['--version']).status,0);
  assert.match(gh(['api','user']).stderr,/authentication required/);
  for (const [token,args,status,pattern] of [
    ['github_pat_valid',['api','user'],0,/fixture-user/],
    ['github_pat_invalid',['api','user'],1,/401/],
    ['github_pat_valid',['api','repos/private'],1,/403/],
    ['github_pat_valid',['auth','token'],1,/CX_GH_TOKEN_FILE/],
    ['github_pat_valid',['auth','git-credential','get'],0,/fixture-user/],
    ['github_pat_invalid',['auth','git-credential','get'],1,/401/],
    ['bad token',['api','user'],78,/one nonempty token/],
  ]) {
    fs.writeFileSync(file,token+'\n',{mode:0o600});
    const result=gh(args,{GH_TOKEN:'ambient_host_token',GITHUB_TOKEN:'alternate_host_token',GH_DEBUG:'api'});
    assert.equal(result.status,status);
    assert.match(result.stdout+result.stderr,pattern);
    assert.ok(!(result.stdout+result.stderr).includes(token));
  }
});
check('managed data cannot be exposed through an environment store or unexpected history paths',()=>{
  clear();assert.notEqual(run(pair('codex','alpha'),{CX_ENV_HOME:data}).status,0);assert.equal(last(),undefined);
  const sessions=`${data}/profiles/codex/beta/home/sessions`;
  fs.unlinkSync(sessions);fs.mkdirSync(sessions);
  clear();assert.match(run(pair('codex','beta')).stderr,/refusing to replace/);assert.equal(last(),undefined);
  fs.rmdirSync(sessions);fs.symlinkSync('/cx-history/sessions',sessions);
});
check('fresh portable and installed editions select their managed data defaults',()=>{
  const bundle=path.join(temp,'portable');fs.mkdirSync(path.join(bundle,'bin'),{recursive:true});fs.mkdirSync(path.join(bundle,'container'));
  for(const name of ['cx','VERSION','bin/cx','bin/cx-watch-launch.py','bin/cx-workflow-host.py','bin/cx_delete.py','bin/cx_workflows.py','bin/cx_conversation.py','bin/cx-ssh-watch.py','bin/cx-accounts.sh','container/cx-sessions.mjs','container/cx-codex-resume.mjs','config'])fs.cpSync(path.join(root,name),path.join(bundle,name),{recursive:true});
  const portable=(args)=>spawnSync('bash',[path.join(bundle,'cx'),...args],{cwd:project,env:{...env,CX_DATA_HOME:''},encoding:'utf8'});
  let r=portable(['accounts','add','--agent','codex','--account','fresh','--auth','subscription']);assert.equal(r.status,0,r.stderr);
  clear();r=portable(['--agent','codex','--account','fresh',project]);assert.equal(r.status,0,r.stderr);
  assert.ok(last().includes(`type=bind,src=${bundle}/data/profiles/codex/fresh/home,dst=/codex-home`));
  clear();r=portable(['sessions','remove','01234567-89ab-cdef-0123-456789abcdef']);assert.equal(r.status,0,r.stderr);
  assert.ok(last().includes(`type=bind,src=${bundle}/data/history/codex,dst=/cx-history`));
  assert.equal(fs.existsSync(path.join(bundle,'data/codex')),false);
  r=portable(['accounts','remove','fresh']);assert.equal(r.status,0,r.stderr);
  assert.equal(fs.existsSync(path.join(bundle,'data/profiles/codex/fresh')),false);
  assert.equal(fs.existsSync(path.join(bundle,'data/history/codex/sessions')),true);
  const prefix=path.join(temp,'installed');r=spawnSync('bash',[path.join(root,'install.sh'),'--no-build','--prefix',prefix],{env,encoding:'utf8'});assert.equal(r.status,0,r.stderr);
  const installed=(args)=>spawnSync('bash',[path.join(prefix,'bin/cx'),...args],{cwd:project,env:{...env,CX_DATA_HOME:''},encoding:'utf8'});
  r=installed(['accounts','add','--agent','claude','--account','fresh','--auth','subscription']);assert.equal(r.status,0,r.stderr);
  clear();r=installed(['--agent','claude','--account','fresh',project]);assert.equal(r.status,0,r.stderr);
  assert.ok(last().includes(`type=bind,src=${home}/.local/share/cx/data/profiles/claude/fresh/home,dst=/claude-home`));
  clear();r=installed(['sessions','remove','01234567-89ab-cdef-0123-456789abcdef']);assert.equal(r.status,0,r.stderr);
  assert.ok(last().some(x=>x.startsWith(`type=bind,src=${prefix}/share/cx/program/container/cx-sessions.mjs,`)));
  assert.equal(fs.existsSync(path.join(home,'.claude')),false);
  r=installed(['accounts','remove','fresh']);assert.equal(r.status,0,r.stderr);
  assert.equal(fs.existsSync(path.join(home,'.local/share/cx/data/profiles/claude/fresh')),false);
  assert.equal(fs.existsSync(path.join(home,'.local/share/cx/data/history/claude/projects')),true);
});
check('interactive picker always appears, filters by CLI and handles cancellation',()=>{
  const runner=path.join(temp,'picker');fs.writeFileSync(runner,'#!/bin/bash\nexec "$CX_TEST_LAUNCHER" "$CX_TEST_PROJECT" ${CX_TEST_FILTER:+--agent} ${CX_TEST_FILTER:+"$CX_TEST_FILTER"} --version\n',{mode:0o755});
  const pty=(input,filter='')=>spawnSync('script',['-q','-e','-c','exec "$CX_TEST_PICKER"','/dev/null'],{env:{...env,CX_TEST_PICKER:runner,CX_TEST_FILTER:filter},input,encoding:'utf8',timeout:10000});
  let r=pty('1\n');assert.equal(r.status,0,r.stdout);assert.match(r.stdout,/Choose CLI\/account/);assert.match(r.stdout,/claude\/work/);
  r=pty('q\n','claude');assert.notEqual(r.status,0);assert.match(r.stdout,/cancelled/);assert.doesNotMatch(r.stdout,/codex\/alpha/);
});

check('startup menu routing preserves native prompts, selectors and automation',()=>{
  const text=fs.readFileSync(launcher,'utf8'),start=text.indexOf('menu_startup() {'),end=text.indexOf('\nmain() {',start);
  const body=text.slice(start,end)+'\nAGENT="$1"; shift; menu_startup "$@"';
  for(const [agent,args,status] of [
    ['codex',[],0],['claude',[],0],['codex',['--model','chosen'],0],['claude',['--model=chosen'],0],
    ['codex',['resume'],0],['claude',['--resume'],0],
    ['codex',['--sandbox','workspace-write'],0],['codex',['-s','workspace-write'],0],
    ['codex',['--ask-for-approval','on-request'],0],['codex',['-a','on-request'],0],
    ['codex',['--sandbox=workspace-write'],0],['codex',['-aon-request'],0],
    ['codex',['-s','workspace-write','exec','task'],1],
    ['codex',['resume','11111111-1111-4111-8111-111111111111'],1],['codex',['resume','--last'],1],
    ['claude',['--resume','11111111-1111-4111-8111-111111111111'],1],['claude',['--continue'],1],
    ['codex',['initial prompt'],1],['claude',['initial prompt'],1],['codex',['exec','task'],1],
    ['claude',['--print','task'],1],['claude',['-p','task'],1],['codex',['--version'],1],
    ['codex',['--model','exec'],0],['claude',['--settings','--resume'],0],
    ['claude',['--session-id','11111111-1111-4111-8111-111111111111'],1],
  ]) {
    assert.equal(spawnSync('bash',['-c',body,'cx-menu',agent,...args],{encoding:'utf8'}).status,status,agent+' '+args.join(' '));
  }
});

// Fake native CLIs exercise the adapter itself, including stdout/status and
// atomic replacement/logout in two concurrently usable private directories.
const fake=`#!/usr/bin/env node
const fs=require('node:fs');const path=require('node:path');const a=process.argv.slice(2);
const parsed=require('node:util').parseArgs({args:a,options:{agent:{type:'string'}},strict:false,allowPositionals:true});
const agent=path.basename(process.argv[1]);const home=process.env[agent==='codex'?'CODEX_HOME':'CLAUDE_CONFIG_DIR'];
if(a.includes('app-server')){
  require('node:readline').createInterface({input:process.stdin}).on('line',line=>{
    const req=JSON.parse(line);if(req.id===undefined)return;
    const collision=process.env.CX_TEST_CODEX_RESERVED==='1'||a.some(arg=>arg.includes('mcp_servers.cx_ssh'));
    const result=req.method==='config/read'?{config:collision?{mcp_servers:{cx_ssh:{command:'fixture'}}}:{developer_instructions:'owner fixture'},layers:[]}:{};
    console.log(JSON.stringify({id:req.id,result}));
  });
  return;
}
if(a.includes('--help')){console.log([
  'Options:',
  '  --system-prompt-snapshot <on|off>  Snapshot behavior',
  '  --append-system-prompt <prompt>  Append guidance',
  '  --system-prompt <prompt>  Set guidance',
  '  --settings <file-or-json>  Session settings',
  '  --mcp-config <configs...>  MCP configs',
  '  --add-dir <directories...>  Additional directories',
  '  -r, --resume [value]  Resume a conversation',
  '  -p, --print  Print output',
  '  -n, --name <name>  Session name',
  '  --agents <json-or-file>  Agent definitions',
  '  --output-format <format>  Output format',
  '  --permission-mode <mode>  Permission mode',
  '  --session-id <uuid>  Exact session identity',
  '  -d, --debug [filter]  Optional debug filter',
  '  --tools <tools...>  Tool list',
  '  --future-native-option <value>  Simulate another installed native option'
].join('\\n'));process.exit(0);}
const action=agent==='codex'?a[0]:a[1];
if(action==='login'&&a[1]!=='status'){fs.writeFileSync(home+'/refresh.tmp','fresh-'+path.basename(home));fs.renameSync(home+'/refresh.tmp',home+'/auth.json');}
if(action==='logout')fs.rmSync(home+'/auth.json',{force:true});
console.log(JSON.stringify({args:a,nativeAgent:parsed.values.agent??null,positionals:parsed.positionals,key:process.env.ANTHROPIC_API_KEY??null,openai:process.env.OPENAI_API_KEY??null,cwd:process.cwd()}));
if(a.includes('--print')){process.stdin.pipe(process.stdout);process.exitCode=Number(process.env.CX_TEST_EXIT??0);}
`;
for(const cli of ['codex','claude'])fs.writeFileSync(path.join(bin,cli),fake,{mode:0o755});
const ca=path.join(temp,'claude-a'),cb=path.join(temp,'claude-b');
const adapterWorkspace=path.join(temp,'adapter workspace'),adapterProject=path.join(adapterWorkspace,'main project');
for(const d of [ca,cb,path.join(adapterWorkspace,'.claude'),path.join(adapterProject,'.claude')])fs.mkdirSync(d,{recursive:true});
const adapterEnv={...env,CLAUDE_CONFIG_DIR:ca,CODEX_HOME:ca,CX_AGENT:'claude',CX_PROJECT_ROOT:adapterProject,CX_GUIDANCE_FILE:path.join(root,'container/cx-guidance.txt'),ANTHROPIC_API_KEY:'unrelated-fixture',OPENAI_API_KEY:'unrelated-fixture'};
const adapter=(args,extra={},input)=>spawnSync('bash',[path.join(root,'container/cx-agent'),...args],{cwd:adapterWorkspace,env:{...adapterEnv,...extra},input,encoding:'utf8'});
check('interactive supervision respects task verbs, native flag values and wrapper boundaries',()=>{
  const text=fs.readFileSync(launcher,'utf8'),start=text.indexOf('interactive_session() {'),end=text.indexOf('\nmain() {',start);
  const body=text.slice(start,end)+'\nAGENT="$1"; shift; interactive_session "$@"';
  for(const [agent,args,status] of [
    ['codex',['exec','task'],1],['claude',['--print','task'],1],
    ['codex',['--sandbox','workspace-write','exec','task'],1],
    ['codex',['-s','workspace-write','-a','on-request','exec','task'],1],['claude',['-p','task'],1],
    ['codex',['-p','native-profile'],0],['claude',['--name','exec'],0],['claude',['--agents','{}','exec','task'],1],
    ['codex',['--model','exec','a prompt'],0],['claude',['--','exec'],0],['claude',['--resume','exec'],0],
    ['claude',['--resume','fixture','--print'],1],['codex',['--','--','exec'],0]
  ])assert.equal(spawnSync('bash',['-c',body,'cx-test',agent,...args],{env,encoding:'utf8'}).status,status,JSON.stringify([agent,args]));
});
check('conversation permission choices replace only the corresponding CX defaults',()=>{
  for(const [cli,flags,baseline] of [
    ['codex',['--sandbox','read-only','--ask-for-approval','on-request'],'danger-full-access'],
    ['claude',['--permission-mode','plan'],'--dangerously-skip-permissions']
  ]){
    const native=options=>{
      const result=adapter(['--cx-session',...options],{CX_AGENT:cli});
      assert.equal(result.status,0,result.stderr);
      return JSON.parse(result.stdout).args;
    };
    assert(native([]).includes(baseline));
    if(cli==='codex'){
      const profile=adapter(['--cx-session'],{CX_AGENT:cli,CX_CODEX_PROFILE_POLICY:'1'});
      assert.equal(profile.status,0,profile.stderr);
      assert.deepEqual(JSON.parse(profile.stdout).args,[]);
    }
    const limited=native(flags);
    assert(!limited.includes(baseline));
    for(const option of flags)assert(limited.includes(option));
  }
});
check('workflow native actions retain selected auth, guidance and accepted permission policy',()=>{
  const key='workflow-fixture-key';fs.writeFileSync(path.join(ca,'api-key'),key);
  const nativeId='11111111-1111-4111-8111-111111111111';
  for(const auth of ['api-key','subscription']){
    const result=adapter(['--cx-workflow-native','--print','--output-format','json','--permission-mode','acceptEdits','--session-id',nativeId],{CX_AUTH_MODE:auth,CX_SSH_SOCKET:'/cx-ssh/bridge.sock',CX_SSH_MCP:'1'});
    assert.equal(result.status,0,result.stderr);
    const row=JSON.parse(result.stdout);
    assert.equal(row.key,auth==='api-key'?key:null);assert.equal(row.openai,null);
    assert(!row.args.includes('--dangerously-skip-permissions'));
    assert.equal(row.args[row.args.indexOf('--permission-mode')+1],'acceptEdits');
    assert.equal(row.args[row.args.indexOf('--session-id')+1],nativeId);
    assert(row.args.includes('--append-system-prompt'));
    assert(row.args.some(arg=>arg.includes('cx_ssh')));
  }
  const codex=adapter(['--cx-workflow-native','exec','-c','sandbox_mode="read-only"','--json','-'],{CX_AGENT:'codex'},'task');
  assert.equal(codex.status,0,codex.stderr);
  const args=JSON.parse(codex.stdout).args;
  assert(args.includes('sandbox_mode="read-only"'));assert(!args.includes('danger-full-access'));
  assert(!args.some(argument=>argument.startsWith('developer_instructions=')));
  fs.rmSync(path.join(ca,'api-key'));
  assert.match(adapter(['--cx-workflow-native','--print'],{CX_AUTH_MODE:'api-key'}).stderr,/manual authentication/);
});
check('Codex workflow SSH registers managed MCP without changing owner instructions or accepted policy',()=>{
  const arguments_=['--cx-workflow-native','exec','--model','chosen','-c','sandbox_mode="read-only"','--json','-'];
  const ssh={CX_AGENT:'codex',CX_SSH_SOCKET:'/cx-ssh/bridge.sock',CX_SSH_MCP:'1'};
  const enabled=adapter(arguments_,ssh,'task');assert.equal(enabled.status,0,enabled.stderr);
  const row=JSON.parse(enabled.stdout);
  for(const expected of ['mcp_servers.cx_ssh.command="node"','mcp_servers.cx_ssh.args=["/opt/cx-mcp/server.mjs"]','mcp_servers.cx_ssh.env_vars=["CX_SSH_SOCKET"]','mcp_servers.cx_ssh.enabled=true','mcp_servers.cx_ssh.required=true'])assert(row.args.includes(expected));
  assert(row.args.includes('sandbox_mode="read-only"'));assert(row.args.includes('chosen'));
  assert(!row.args.some(argument=>argument.startsWith('developer_instructions=')));
  assert(!row.args.includes('danger-full-access'));
  for(const extra of [{...ssh,CX_SSH_MCP:'0'},{CX_AGENT:'codex'}]){
    const result=adapter(arguments_,extra,'task');assert.equal(result.status,0,result.stderr);
    assert(!JSON.parse(result.stdout).args.some(argument=>argument.includes('mcp_servers.cx_ssh')));
  }
  const conflict=adapter(arguments_,{...ssh,CX_TEST_CODEX_RESERVED:'1'},'task');
  assert.notEqual(conflict.status,0);assert.match(conflict.stderr,/reserved/);assert.equal(conflict.stdout,'');
  const override=adapter(['--cx-workflow-native','exec','-c','mcp_servers.cx_ssh.command="other"','-'],ssh,'task');
  assert.notEqual(override.status,0);assert.match(override.stderr,/reserved/);
});
check('workflow service selects native adapter without retaining API keys in orchestrator',()=>{
  const copy=path.join(temp,'workflow adapter');fs.mkdirSync(copy);
  for(const file of ['cx-agent','cx-claude-config.mjs','cx-claude-trust.mjs'])fs.copyFileSync(path.join(root,'container',file),path.join(copy,file));
  fs.writeFileSync(path.join(ca,'api-key'),'workflow-service-fixture-key');
  fs.writeFileSync(path.join(copy,'cx-workflow-service.cjs'),`
const {spawnSync}=require('node:child_process');
const child=spawnSync('bash',[process.env.CX_WORKFLOW_NATIVE_ADAPTER,'--cx-workflow-native','--print','--permission-mode','default'],{encoding:'utf8',env:process.env});
const native=JSON.parse(child.stdout);
console.log(JSON.stringify({serviceHasKey:!!process.env.ANTHROPIC_API_KEY,nativeSelectedKey:native.key==='workflow-service-fixture-key',args:process.argv.slice(2),adapter:process.env.CX_WORKFLOW_NATIVE_ADAPTER}));
`);
  const id='11111111-1111-4111-8111-111111111111';
  const result=spawnSync('bash',[path.join(copy,'cx-agent'),'--cx-workflow-service',id],{cwd:adapterWorkspace,env:{...adapterEnv,CX_AUTH_MODE:'api-key'},encoding:'utf8'});
  assert.equal(result.status,0,result.stderr);
  const data=JSON.parse(result.stdout);
  assert.equal(data.serviceHasKey,false);assert.equal(data.nativeSelectedKey,true);
  assert.deepEqual(data.args,[id]);assert.equal(data.adapter,path.join(copy,'cx-agent'));
  assert(!result.stdout.includes('workflow-service-fixture-key'));
  fs.rmSync(path.join(ca,'api-key'));
});
check('selected-account refresh/logout never overwrites another account',()=>{
  fs.writeFileSync(cb+'/auth.json','untouched');
  assert.equal(adapter(['--cx-auth','login']).status,0);
  assert.equal(fs.readFileSync(cb+'/auth.json','utf8'),'untouched');
  assert.equal(adapter(['--cx-auth','logout']).status,0);
  assert.equal(fs.existsSync(ca+'/auth.json'),false);assert.equal(fs.readFileSync(cb+'/auth.json','utf8'),'untouched');
});
check('Claude exec translates print mode, forwards resume, streams stdin and returns native status',()=>{
  let r=adapter(['--cx-session','exec','-','--resume','fixture-id','--output-format','text'],{CX_TEST_EXIT:'19'},'piped task');
  assert.equal(r.status,19,r.stderr);assert.match(r.stdout,/piped task/);
  const d=JSON.parse(r.stdout.split('\n')[0]);assert.ok(d.args.includes('--print'));assert.ok(d.args.includes('fixture-id'));
  assert.equal(d.args[d.args.indexOf('--system-prompt-snapshot')+1],'off');assert.equal(d.key,null);assert.equal(d.openai,null);
  const guidance=d.args[d.args.indexOf('--append-system-prompt')+1];
  assert.match(guidance,/cx-watch github --repo/);assert.match(guidance,/cx-watch remote --host/);
  assert.match(guidance,/local container shell/);assert.match(guidance,/--state PATH/);
  assert.match(guidance,/--once/);assert.match(guidance,/--max-runtime 1700/);
  assert.match(guidance,/Scheduled tasks, automations and cloud agents[^\n]*run outside this container/);
  r=adapter(['--cx-session','--model','exec','literal']);assert.equal(r.status,0,r.stderr);assert.equal(JSON.parse(r.stdout).args.includes('--print'),false);
  r=adapter(['--cx-session','--','exec']);assert.equal(JSON.parse(r.stdout).args.includes('--print'),false);
  r=adapter(['--cx-session','--add-dir','/other','exec','a task']);assert.equal(r.status,0,r.stderr);assert.ok(JSON.parse(r.stdout).args.includes('--print'));
  r=adapter(['--cx-session','interactive prompt']);const a=JSON.parse(r.stdout).args;
  assert.ok(a.indexOf('--add-dir')<a.indexOf('--append-system-prompt'),'variadic added directories must end at another flag before the task');
});
check('the wrapper escape is consumed once so native options are parsed by both CLIs',()=>{
  // Run the exact payload emitted by the host launcher through the adapter.
  for(const agent of ['codex','claude']){
    for(const task of [[],['exec','a task']]){
      clear();ok(pair(agent,agent==='codex'?'alpha':'work',...task,'--','--agent','reviewer'));
      const host=last(),payload=host.slice(host.indexOf('--cx-session'));
      const r=adapter(payload,{CX_AGENT:agent});assert.equal(r.status,0,r.stderr);
      const parsed=JSON.parse(r.stdout);assert.equal(parsed.nativeAgent,'reviewer');assert.equal(parsed.args.includes('--'),false);
    }
  }
  const r=adapter(['--cx-session','--','--','--agent','literal']);assert.equal(r.status,0,r.stderr);
  const parsed=JSON.parse(r.stdout);assert.equal(parsed.nativeAgent,null);assert.ok(parsed.positionals.includes('--agent'));
});
check('AGENTS startup imports use an ephemeral memory file and never edit the project',()=>{
  const agents=path.join(adapterProject,'AGENTS.md'),claude=path.join(adapterProject,'CLAUDE.md');
  fs.writeFileSync(agents,'CX_AGENTS_FIXTURE\n');
  fs.writeFileSync(claude,'CX_CLAUDE_FIXTURE\n@AGENTS.md\n');
  const before=fs.readdirSync(adapterProject,{recursive:true});
  const r=adapter(['--cx-session','prompt']);assert.equal(r.status,0,r.stderr);
  const bridge=fs.readFileSync(path.join(adapterWorkspace,'.claude/CLAUDE.md'),'utf8');
  assert.equal(bridge,`@${agents.replaceAll(' ','\\ ')}\n`);
  assert.equal(bridge.includes('CX_AGENTS_FIXTURE'),false);
  assert.deepEqual(fs.readdirSync(adapterProject,{recursive:true}),before);
  assert.equal(fs.readFileSync(claude,'utf8'),'CX_CLAUDE_FIXTURE\n@AGENTS.md\n');
  fs.unlinkSync(agents);fs.unlinkSync(claude);
  assert.equal(adapter(['--cx-session','prompt']).status,0);
  assert.equal(fs.existsSync(path.join(adapterWorkspace,'.claude/CLAUDE.md')),false);
});
check('Claude SSH keeps its native project overlay and rejects old images',()=>{
  clear();ok(pair('claude','work'),{CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'fixture',CX_SSH_INSTRUCTIONS:'current context',CX_SSH_MCP:'1'});
  assert.ok(last().some(a=>a.startsWith('/workspace/.claude:')));
  assert.ok(last().includes('CX_SSH_INSTRUCTIONS=current context'));
  const failed=run(pair('claude','work'),{CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'fixture',CX_TEST_OLD_SSH_IMAGE:'1'});
  assert.notEqual(failed.status,0);assert.match(failed.stderr,/lacks Claude SSH support/);
});
check('both SSH clients preflight as the session user and retain actionable failures',()=>{
  for(const [agent,account] of [['codex','alpha'],['claude','work']]){
    const extra={CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'fixture'};
    clear();ok(pair(agent,account,'--version'),extra);
    const probe=calls().find(args=>args.includes('/opt/cx-mcp-check.mjs'));
    assert.ok(probe);const launch=last();
    assert.equal(probe[probe.indexOf('--user')+1],launch[launch.indexOf('--user')+1]);
    assert.equal(probe[probe.indexOf('--network')+1],'none');
    assert.equal(probe.some(arg=>arg.includes('dst=/cx-ssh')||arg.includes('dst=/codex-home')||arg.includes('dst=/claude-home')),false);
    clear();const failed=run(pair(agent,account,'--version'),{...extra,CX_TEST_PREFLIGHT_FAIL:'1'});
    assert.notEqual(failed.status,0);assert.match(failed.stderr,/adapter_permission: EACCES fixture/);
    assert.match(failed.stderr,/cx --rebuild/);assert.equal(calls().filter(args=>args[0]==='run').length,1);
    clear();ok(pair(agent,account,'--version'),{...extra,CX_SSH_MCP:'0',CX_TEST_PREFLIGHT_FAIL:'1'});
    assert.equal(calls().some(args=>args.includes('/opt/cx-mcp-check.mjs')),false);
  }
});
check('managed Claude exec holds a writer lease and deletion gates refuse new writers',()=>{
  const live=path.join(data,'history/claude/cx-live'),lock=path.join(data,'history/claude/cx-delete-lock');
  ok(pair('claude','work','exec','fixture'),{CX_TEST_LIVE_DIR:live});
  assert.deepEqual(fs.readdirSync(live),[]);
  const failed=run(pair('claude','work','exec','fixture'),{CX_TEST_EXIT:'29'});assert.equal(failed.status,29);assert.deepEqual(fs.readdirSync(live),[]);
  fs.mkdirSync(lock);clear();
  spawn('sh',['-c','sleep 1; rmdir "$1"','sh',lock],{stdio:'ignore'});
  ok(pair('claude','work','exec','fixture'));assert.equal(fs.existsSync(lock),false);
  assert.ok(calls().some(x=>x[0]==='run'),'a short cleanup only delays the start');
  fs.mkdirSync(lock);clear();
  try {
    const refused=run(pair('claude','work','exec','fixture'));assert.notEqual(refused.status,0);assert.match(refused.stderr,/deletion is in progress/);
    assert.equal(calls().some(x=>x[0]==='run'),false);assert.deepEqual(fs.readdirSync(live),[]);
  } finally {fs.rmdirSync(lock);}
});
check('dead Claude leases recover only after host and Docker checks, including menu launches',()=>{
  const history=path.join(data,'history/claude'),live=path.join(history,'cx-live'),lease=path.join(live,'stale.json');
  const dead=JSON.stringify({pid:999999999,account:'work'});
  assert.equal(fs.existsSync('/proc/999999999'),false);
  const remove=['sessions','remove','01234567-89ab-cdef-0123-456789abcdef','--agent','claude'];
  for(const args of [remove,['sessions','menu-backend']]){
    fs.writeFileSync(lease,dead);clear();ok(args);
    assert.equal(fs.existsSync(lease),false);
    assert.ok(calls().some(args=>args[0]==='ps'));
    assert.equal(fs.existsSync(path.join(history,'cx-delete-lock')),false);
  }
  try {
    for(const state of ['running','paused','restarting','created','removing','unknown']){
      fs.writeFileSync(lease,dead);ok(remove,{CX_TEST_CONTAINER_STATE:state,CX_TEST_CONTAINER_MOUNT:history});
      assert.equal(fs.readFileSync(lease,'utf8'),dead,state);
    }
    for(const mount of [data,path.join(history,'projects'),'/']){
      ok(remove,{CX_TEST_CONTAINER_STATE:'running',CX_TEST_CONTAINER_MOUNT:mount});assert.ok(fs.existsSync(lease));
    }
    const alias=path.join(temp,'history mount alias');fs.symlinkSync(history,alias);
    ok(remove,{CX_TEST_CONTAINER_STATE:'running',CX_TEST_CONTAINER_MOUNT:alias});assert.ok(fs.existsSync(lease));
    for(const extra of [{CX_TEST_DOCKER_PS_FAIL:'1'},{CX_TEST_CONTAINER_STATE:'running',CX_TEST_DOCKER_INSPECT_FAIL:'1'}]){
      ok(remove,extra);assert.ok(fs.existsSync(lease));
    }
    fs.writeFileSync(lease,JSON.stringify({pid:process.pid,account:'work'}));clear();ok(remove);
    assert.ok(fs.existsSync(lease));assert.equal(calls().some(args=>args[0]==='ps'),false);
    fs.writeFileSync(lease,'{}');ok(remove);assert.ok(fs.existsSync(lease));
    fs.unlinkSync(lease);const target=path.join(temp,'lease-target');fs.writeFileSync(target,dead);fs.symlinkSync(target,lease);
    ok(remove);assert.equal(fs.readFileSync(target,'utf8'),dead);assert.ok(fs.lstatSync(lease).isSymbolicLink());fs.unlinkSync(lease);
    fs.writeFileSync(lease,dead);fs.mkdirSync(path.join(history,'cx-delete-lock'));assert.notEqual(run(remove).status,0);assert.ok(fs.existsSync(lease));fs.rmdirSync(path.join(history,'cx-delete-lock'));
    for(const state of ['exited','dead']){
      fs.writeFileSync(lease,dead);ok(remove,{CX_TEST_CONTAINER_STATE:state,CX_TEST_CONTAINER_MOUNT:history});assert.equal(fs.existsSync(lease),false);
    }
    fs.writeFileSync(lease,dead);ok(remove,{CX_TEST_CONTAINER_STATE:'running',CX_TEST_CONTAINER_MOUNT:path.join(data,'history/codex')});assert.equal(fs.existsSync(lease),false);
  } finally {fs.rmSync(lease,{force:true});}
});
check('API-key auth is selected privately and never supplied as native arguments',()=>{
  fs.writeFileSync(ca+'/api-key','selected-fixture');
  const r=adapter(['--cx-auth','status'],{CX_AUTH_MODE:'api-key'});assert.equal(r.status,0,r.stderr);
  const d=JSON.parse(r.stdout);assert.equal(d.key,'selected-fixture');assert.equal(d.args.includes('selected-fixture'),false);
  assert.equal(adapter(['--cx-auth','logout'],{CX_AUTH_MODE:'api-key'}).status,0);assert.equal(fs.existsSync(ca+'/api-key'),false);
  assert.notEqual(adapter(['--cx-auth','login'],{CX_AUTH_MODE:'api-key'},'must-not-store').status,0);
  let routed=adapter(['--cx-auth','login'],{CX_AGENT:'codex',CX_AUTH_MODE:'api-key'},'fixture-key');
  assert.equal(routed.status,0,routed.stderr);assert.deepEqual(JSON.parse(routed.stdout).args,['login','--with-api-key']);
  routed=adapter(['--cx-auth','login'],{CX_AGENT:'codex',CX_AUTH_MODE:'subscription'});
  assert.equal(routed.status,0,routed.stderr);assert.deepEqual(JSON.parse(routed.stdout).args,['login','--device-auth']);
});
check('Claude SSH registration and current resume context are session-only',()=>{
  const context='Current SSH host: fixture-new-host. Never replay uncertain commands.';
  const r=adapter(['--cx-session','--resume','fixture'],{CX_SSH_SOCKET:'/cx-ssh/bridge.sock',CX_SSH_INSTRUCTIONS:context,CX_SSH_MCP:'1'});
  assert.equal(r.status,0,r.stderr);const args=JSON.parse(r.stdout).args;
  assert.ok(args.includes('--mcp-config'));assert.ok(args.some(a=>a.includes('cx_ssh')&&a.includes('/opt/cx-mcp/server.mjs')));
  assert.ok(args[args.indexOf('--append-system-prompt')+1].includes(context));
  const fallback=adapter(['--cx-session','prompt'],{CX_SSH_SOCKET:'/cx-ssh/bridge.sock',CX_SSH_INSTRUCTIONS:context,CX_SSH_MCP:'0'});
  assert.equal(JSON.parse(fallback.stdout).args.some(a=>a.includes('cx_ssh')),false);
});
const sshEnv={CX_SSH_SOCKET:'/cx-ssh/bridge.sock',CX_SSH_MCP:'1'};
const conflict=JSON.stringify({mcpServers:{cx_ssh:{command:'fixture'}}});
check('Claude SSH checks absolute container-visible configs and preserves other servers',()=>{
  const config=path.join(adapterProject,'custom-mcp.json');
  fs.writeFileSync(config,conflict);
  try {
    for(const args of [['--mcp-config',config],['--mcp-config='+config],['--settings',config],['--settings='+config],['--mcp-config',conflict]]){
      const r=adapter(['--cx-session',...args],sshEnv);
      assert.notEqual(r.status,0);assert.match(r.stderr,/cx_ssh is reserved/);assert.equal(r.stdout,'');
    }
    assert.equal(adapter(['--cx-session','--mcp-config',config],{...sshEnv,CX_SSH_MCP:'0'}).status,0);
    // Variadic MCP configs must inspect every file, unlike --settings.
    const r=adapter(['--cx-session','--mcp-config','{"mcpServers":{}}',config],sshEnv);
    assert.notEqual(r.status,0);assert.match(r.stderr,/reserved/);
    const other=JSON.stringify({mcpServers:{other:{command:'fixture'}}});
    fs.writeFileSync(config,other);
    const allowed=adapter(['--cx-session','--mcp-config',config,'--resume','fixture'],sshEnv);
    assert.equal(allowed.status,0,allowed.stderr);assert.ok(JSON.parse(allowed.stdout).args.includes(config));
    assert.equal(fs.readFileSync(config,'utf8'),other);
  } finally {fs.unlinkSync(config);}
});
check('Claude SSH settings takes one value and leaves exec Markdown tasks intact',()=>{
  const settings=path.join(adapterWorkspace,'settings.json'),readme=path.join(adapterWorkspace,'README.md');
  fs.writeFileSync(settings,'{}');fs.writeFileSync(readme,'# A normal Markdown task\n');
  try {
    const r=adapter(['--cx-session','--settings','settings.json','exec','README.md'],sshEnv);
    assert.equal(r.status,0,r.stderr);
    const args=JSON.parse(r.stdout).args;
    assert.deepEqual(args.slice(args.indexOf('--settings')),['--settings','settings.json','--print','README.md']);
    // Required prompt values and a second -- are literal, even if they look like options.
    for(const args of [['--system-prompt','--settings','README.md'],['--','--','--settings','README.md']]){
      const r=adapter(['--cx-session',...args],sshEnv);assert.equal(r.status,0,r.stderr);
    }
  } finally {fs.unlinkSync(settings);fs.unlinkSync(readme);}
});
check('Claude SSH excludes inactive projects while retaining active user and project conflicts',()=>{
  const user=path.join(ca,'.claude.json');
  try {
    fs.writeFileSync(user,JSON.stringify({projects:{'/another-project':JSON.parse(conflict)}}));
    let r=adapter(['--cx-session','prompt'],sshEnv);assert.equal(r.status,0,r.stderr);
    fs.writeFileSync(user,JSON.stringify({projects:{[adapterWorkspace]:JSON.parse(conflict)}}));
    r=adapter(['--cx-session','prompt'],sshEnv);assert.notEqual(r.status,0);assert.match(r.stderr,/reserved/);
    fs.writeFileSync(user,conflict);
    r=adapter(['--cx-session','prompt'],sshEnv);assert.notEqual(r.status,0);assert.match(r.stderr,/reserved/);
  } finally {fs.rmSync(user,{force:true});}
  const projectMcp=path.join(adapterProject,'.mcp.json');
  try {
    fs.writeFileSync(projectMcp,conflict);
    const r=adapter(['--cx-session','prompt'],sshEnv);assert.notEqual(r.status,0);assert.match(r.stderr,/reserved/);
  } finally {fs.unlinkSync(projectMcp);}
  for(const file of [path.join(ca,'settings.json'),path.join(adapterProject,'.claude/settings.json'),path.join(adapterProject,'.claude/settings.local.json')]){
    try {
      fs.writeFileSync(file,conflict);
      const r=adapter(['--cx-session','prompt'],sshEnv);assert.notEqual(r.status,0);assert.match(r.stderr,/reserved/);
    } finally {
      fs.unlinkSync(file);
      for(const name of ['settings.json','settings.local.json'])fs.rmSync(path.join(adapterWorkspace,'.claude',name),{force:true});
    }
  }
});
check('Claude SSH checks configs after native option values and preserves argument boundaries',()=>{
  const config=path.join(adapterWorkspace,'conflicting.json');fs.writeFileSync(config,conflict);
  try {
    for(const prefix of [[],['--name','Review Session'],['-n','Review Session'],['--name=Review Session'],
      ['--agents','{}'],['--agents={}'],['--future-native-option','arbitrary value'],
      ['--debug','filter'],['--debug'],['--tools','Read','Edit'],['a prompt']]){
      const r=adapter(['--cx-session','--print',...prefix,'--mcp-config',config],sshEnv);
      assert.notEqual(r.status,0,JSON.stringify(prefix));assert.match(r.stderr,/cx_ssh is reserved/);assert.equal(r.stdout,'');
    }
    const task=adapter(['--cx-session','--name','Review Session','--agents','{}','exec','a task'],sshEnv);
    assert.equal(task.status,0,task.stderr);assert.ok(JSON.parse(task.stdout).args.includes('--print'));
    for(const args of [['--system-prompt','--mcp-config'],['--','--','--mcp-config',config]]){
      const r=adapter(['--cx-session',...args],sshEnv);assert.equal(r.status,0,r.stderr);
    }
    const unknown=adapter(['--cx-session','--not-in-native-help','value','--mcp-config',config],sshEnv);
    assert.notEqual(unknown.status,0);assert.match(unknown.stderr,/Cannot validate Claude option/);
  } finally {fs.unlinkSync(config);}
});
check('a terminal holds its conversation and records the project',()=>{
  const id='ABCDEF12-1111-4111-8111-111111111111',file=path.join(data,'conversations','claude-'+id.toLowerCase()+'.json');
  const seen=()=>fs.readFileSync(file+'.seen','utf8');
  ok(pair('claude','work','--resume',id),{CX_TEST_CONVERSATION:file});
check('Claude asks once per folder whether the owner trusts it',()=>{
  const list=path.join(data,'trusted-projects'),question=/Do you trust this folder\?/;
  const terminal=(args,input,extra={})=>spawnSync('script',['-q','-e','-c','exec bash "$CX_TEST_LAUNCHER" "$@"'.replace('"$@"',args.map(a=>`'${a}'`).join(' ')),'/dev/null'],
    {cwd:project,env:{...env,CX_TEST_LAUNCHER:launcher,CX_SESSION_SUPERVISED:'1',...extra},input,encoding:'utf8'});
  const trusted=()=>['CX_TRUST_PROJECT=1','CX_TRUST_REMOTE=1'].map(item=>Number(last().includes(item)));
  const id='abcdef12-1111-4111-8111-111111111111',claude=pair('claude','work','--resume',id);
  // No terminal, a task or Codex: no question, and no trust that nobody gave.
  ok(claude);assert.deepEqual(trusted(),[0,0]);
  for(const args of [pair('claude','work','exec','hello'),pair('codex','alpha','resume',id)]){
    const r=terminal(args,'');assert.equal(r.status,0,r.stdout);assert.doesNotMatch(r.stdout,question);assert.deepEqual(trusted(),[0,0]);
  }
  for(const option of ['--plugin-dir','--fallback-model']){
    const r=terminal(pair('claude','work',option,'exec'),'n\n');
    assert.notEqual(r.status,0);assert.match(r.stdout,question);
  }
  for(const args of [['-c','-p','hello'],['--output-format','json','exec','hello']]){
    const r=terminal(pair('claude','work',...args),'');assert.equal(r.status,0,r.stdout);assert.doesNotMatch(r.stdout,question);
  }
  for(const answer of ['\n','n\n','maybe\n']){
    clear();const r=terminal(claude,answer);
    assert.notEqual(r.status,0);assert.match(r.stdout,question);assert.match(r.stdout,/was not started/);
    assert.equal(calls().filter(a=>a[0]==='run').length,0);assert.equal(fs.existsSync(list),false);
  }
  let r=terminal(claude,'y\n');
  assert.equal(r.status,0,r.stdout);assert.match(r.stdout,question);assert.ok(r.stdout.includes(project));
  assert.deepEqual(trusted(),[1,0]);
  assert.equal(fs.readFileSync(list,'utf8'),project+'\n');assert.equal(fs.statSync(list).mode&0o777,0o600);
  r=terminal(claude,'');assert.equal(r.status,0,r.stdout);assert.doesNotMatch(r.stdout,question);assert.deepEqual(trusted(),[1,0]);
  // Another project has its own answer, also if its path starts the same way.
  const other=project+' 2';fs.mkdirSync(other);
  assert.match(terminal(claude.map(a=>a===project?other:a),'n\n').stdout,question);
  // So has a mounted folder on a server.
  const mount=path.join(temp,'remote mount');fs.mkdirSync(mount);
  const remote={CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'lab',CX_SSH_MOUNT_PATH:mount,CX_SSH_MOUNT_MODE:'ro',CX_SSH_REMOTE_DIRECTORY:'/srv/app'};
  r=terminal(claude,'yes\n',remote);assert.equal(r.status,0,r.stdout);assert.match(r.stdout,/\/srv\/app on lab/);assert.deepEqual(trusted(),[1,1]);
  assert.equal(fs.readFileSync(list,'utf8'),project+'\nssh://lab/srv/app\n');
  assert.doesNotMatch(terminal(claude,'',remote).stdout,question);
  const outside=path.join(temp,'extra project'),inside=path.join(project,'inside');
  fs.mkdirSync(inside);fs.mkdirSync(outside);execFileSync('git',['init','-q',outside]);
  const added=[...claude,'--add-dir',inside,'--add-dir',outside,'--add-dir',outside];
  clear();r=terminal(added,'n\n');assert.notEqual(r.status,0);assert.ok(r.stdout.includes(outside));
  assert.equal(calls().filter(a=>a[0]==='run').length,0);
  fs.writeFileSync(list,project);
  r=terminal(added,'y\n');assert.equal(r.status,0,r.stdout);
  assert.deepEqual(last().filter(arg=>arg.startsWith('CX_TRUST_DIR_')),['CX_TRUST_DIR_0=/workspace/cx-external/extra_project']);
  assert.equal(fs.readFileSync(list,'utf8'),project+'\n'+outside+'\n');
  assert.doesNotMatch(terminal(added,'').stdout,question);
  const control=project+'\ncopy';fs.mkdirSync(control);
  for(let i=0;i<2;i++){
    r=terminal([...claude,'--add-dir',control],'yes\n');assert.equal(r.status,0,r.stdout);assert.match(r.stdout,question);
    assert.equal(fs.readFileSync(list,'utf8'),project+'\n'+outside+'\n');
  }
  const trailing=project+'\n';fs.mkdirSync(trailing);
  for(let i=0;i<2;i++){
    r=terminal(claude.map(arg=>arg===project?trailing:arg),'y\n');assert.equal(r.status,0,r.stdout);
    assert.match(r.stdout,question);assert.equal(fs.readFileSync(list,'utf8'),project+'\n'+outside+'\n');
  }
  // The answers are not mounted into the container.
  assert.ok(!last().some(a=>a.includes('trusted-projects')||a.includes(`src=${data},`)));
  fs.renameSync(list,list+'.real');fs.symlinkSync(list+'.real',list);
  r=terminal(claude,'y\n');assert.notEqual(r.status,0);assert.match(r.stdout,/Unsafe list of trusted projects/);
  fs.rmSync(list);fs.rmSync(list+'.real');
});
check('an answer reaches the settings of Claude and changes nothing else',()=>{
  const file=path.join(ca,'.claude.json'),before=fs.existsSync(file)?fs.readFileSync(file):null;
  const settings=()=>JSON.parse(fs.readFileSync(file,'utf8'));
  try {
    fs.writeFileSync(file,JSON.stringify({theme:'dark',projects:{'/workspace':{hasTrustDialogAccepted:true},[adapterProject]:{lastCost:1}}}));
    const plain=fs.readFileSync(file,'utf8');
    for(const [args,extra] of [[['--cx-session'],{}],[['--cx-workflow-native','--print'],{CX_TRUST_PROJECT:'1'}]]){
      adapter(args,extra);assert.equal(fs.readFileSync(file,'utf8'),plain);
    }
    let r=adapter(['--cx-session'],{CX_TRUST_PROJECT:'1',CX_TRUST_REMOTE:'1'});assert.equal(r.status,0,r.stderr);
    assert.deepEqual(settings(),{theme:'dark',projects:{'/workspace':{hasTrustDialogAccepted:true},
      [adapterProject]:{lastCost:1,hasTrustDialogAccepted:true},'/workspace/remote':{hasTrustDialogAccepted:true}}});
    const inode=fs.statSync(file).ino;adapter(['--cx-session'],{CX_TRUST_PROJECT:'1'});
    assert.equal(fs.statSync(file).ino,inode);  // Nothing to change, nothing written.
    fs.rmSync(file);adapter(['--cx-session'],{CX_TRUST_PROJECT:'1'});
    assert.deepEqual(settings(),{projects:{[adapterProject]:{hasTrustDialogAccepted:true}}});assert.equal(fs.statSync(file).mode&0o777,0o600);
    const added='/workspace/cx-external/extra_project';
    adapter(['--cx-session'],{CX_TRUST_DIR_0:added});assert.equal(settings().projects[added].hasTrustDialogAccepted,true);
    const hook=path.join(temp,'fail-rename.cjs');
    fs.writeFileSync(hook,`const fs=require('node:fs');fs.renameSync=(from)=>{console.log(from,fs.statSync(from).mode&511);throw Error('fixture');};`);
    const names=new Set();
    for(let i=0;i<2;i++){
      const result=spawnSync(process.execPath,['--require',hook,path.join(root,'container/cx-claude-trust.mjs'),'/new'],
        {env:adapterEnv,encoding:'utf8'});
      assert.notEqual(result.status,0);assert.match(result.stdout,/\.cx-[a-f0-9-]{36} 384/);
      names.add(result.stdout);assert.deepEqual(fs.readdirSync(ca).filter(name=>name.includes('.cx-')),[]);
    }
    assert.equal(names.size,2);
    fs.writeFileSync(file,'{broken');r=adapter(['--cx-session'],{CX_TRUST_PROJECT:'1'});
    assert.equal(r.status,0);assert.match(r.stderr,/may ask again/);assert.equal(fs.readFileSync(file,'utf8'),'{broken');
    assert.deepEqual(fs.readdirSync(ca).filter(name=>name.includes('.cx-')),[]);
  } finally {fs.rmSync(file,{force:true});if(before)fs.writeFileSync(file,before);}
});
check('launch notes survive a signal and never stop a session',()=>{
  const folder=path.join(data,'conversations'),notes=()=>fs.readdirSync(folder).filter(name=>name.startsWith('launch-'));
  for(const name of notes())fs.unlinkSync(path.join(folder,name));
  const id='abcdef12-1111-4111-8111-111111111111';
  // Leaving CX with Ctrl-] q sends this signal to the launcher.
  const script='"$@" & child=$!; for i in $(seq 100); do ls "$FOLDER"/launch-* >/dev/null 2>&1 && break; sleep .05; done; sleep .2; cat "$FOLDER"/launch-*; kill -TERM $child; wait $child; echo "status $?"; sleep .1; cat "$FOLDER"/launch-*';
  const ended=spawnSync('bash',['-c',script,'x','bash',launcher,...pair('claude','work','--resume',id)],{cwd:project,env:{...env,FOLDER:folder,CX_TEST_SLOW:'1'},encoding:'utf8'});
  const [before,status,after]=ended.stdout.trim().split('\n');
  assert.equal(JSON.parse(before).ended,null);assert.equal(JSON.parse(before).conversation,id);
  assert.equal(status,'status 143');assert.ok(JSON.parse(after).ended>=JSON.parse(after).started);
  // A killed launcher leaves its writer lease on purpose. Start clean for the rest.
  for(const name of fs.readdirSync(path.join(data,'history/claude/cx-live')))fs.unlinkSync(path.join(data,'history/claude/cx-live',name));
  // The status of the session stays, also when nothing can be noted.
  assert.equal(run(pair('claude','work','--resume',id),{CX_TEST_EXIT:'7'}).status,7);
  fs.renameSync(folder,folder+'.kept');
  for(const block of [()=>fs.writeFileSync(folder,''),()=>fs.symlinkSync(folder+'.kept',folder),()=>fs.mkdirSync(folder,{mode:0o500})]){
    block();
    try {
      assert.equal(run(pair('claude','work','--resume',id),{CX_TEST_EXIT:'7'}).status,7);
      assert.equal(ok(pair('codex','alpha','exec','hello')).status,0);
      assert.deepEqual(fs.readdirSync(path.join(data,'history/claude/cx-live')),[]);
    } finally {fs.rmSync(folder,{recursive:true,force:true});}
  }
  fs.renameSync(folder+'.kept',folder);
});
  assert.equal(seen(),'1,0');  // Not for Discord, but for another terminal.
  const record=JSON.parse(fs.readFileSync(file,'utf8'));
  assert.deepEqual([record.holder,record.project,record.account],['terminal',project,'work']);
  assert.equal(fs.statSync(file).mode&0o777,0o600);
  assert.equal(spawnSync('flock',['-n','-x',file,'true']).status,0);  // Released with the process.
  const codex=path.join(data,'conversations','codex-'+id.toLowerCase()+'.json');
  ok(pair('codex','alpha','resume',id),{CX_TEST_CONVERSATION:codex});
  assert.equal(JSON.parse(fs.readFileSync(codex,'utf8')).account,'alpha');
  // The bot has it: no bot answers here, so the terminal refuses to open it.
  clear();
  const held=spawnSync('flock',['-x',file,'bash',launcher,...pair('claude','work','--resume',id)],{cwd:project,env,encoding:'utf8'});
  assert.notEqual(held.status,0);assert.match(held.stderr,/working in Discord/);
  assert.equal(last(),undefined);
  const launches=()=>fs.readdirSync(path.join(data,'conversations')).filter(name=>name.startsWith('launch-')).sort();
  for(const name of launches())fs.unlinkSync(path.join(data,'conversations',name));
  const quoted=path.join(temp,'a "quoted" \\ name');fs.mkdirSync(quoted);
  ok(['--agent','claude',quoted,'--account','work','--print','hello']);  // Without an ID there is nothing to lock,
  assert.equal(fs.readdirSync(path.join(data,'conversations')).filter(name=>/^(claude|codex)-.*json$/.test(name)).length,2);
  const [note]=launches().map(name=>JSON.parse(fs.readFileSync(path.join(data,'conversations',name),'utf8')));  // but the time is noted.
  assert.deepEqual([note.agent,note.project,note.account],['claude',quoted,'work']);
  assert.ok(note.started<=note.ended&&note.ended-note.started<60);
});
check('configured Discord enables open Codex only on terminal launches',()=>{
  const folder=path.join(data,'discord'),config=path.join(folder,'config.json');
  fs.mkdirSync(folder,{recursive:true,mode:0o700});
  const args=pair('codex','alpha','--','-c','features.test=true','resume','11111111-1234-4123-8123-111111111111');
  const enabled=()=>last().includes('CX_OPEN_SESSION=1');
  ok(args);assert.equal(enabled(),false);
  try {
    fs.writeFileSync(config,JSON.stringify({owner:'123',application:'456',guild:'789'}),{mode:0o600});
    ok(args);assert.equal(enabled(),true);
    const name=last()[last().indexOf('--name')+1], [,started,pid]=name.split('-');
    const note=JSON.parse(fs.readFileSync(path.join(data,'conversations',`launch-${pid}-${started}.json`)));
    assert.equal(note.join,true);
    ok(pair('codex','alpha','exec','test'));assert.equal(enabled(),false);
    ok(args,{CX_CONVERSATION_LOCKED:'1'});assert.equal(enabled(),false);
    fs.writeFileSync(config,JSON.stringify({join:false}));
    ok(args);assert.equal(enabled(),false);
  } finally {fs.unlinkSync(config);}
});
check('Claude adds a session-only Discord plugin alongside native settings and plugins',()=>{
  const folder=path.join(data,'discord'),config=path.join(folder,'config.json');
  fs.mkdirSync(folder,{recursive:true,mode:0o700});
  const settings=path.join(project,'hooks.json'),before='{"hooks":{"PreToolUse":[]}}';
  fs.writeFileSync(settings,before);
  const args=['--settings',settings,'--setting-sources','project','--plugin-dir','user-plugin'];
  const command=pair('claude','work',...args);
  ok(command);assert.ok(!last().includes('/cx-questions'));
  fs.writeFileSync(config,'{"guild":"123","owner":"456","application":"789"}',{mode:0o600});
  try {
    ok(command);assert.ok(last().includes('/cx-questions')); // Configured, bot stopped.
    const result=spawnSync('flock',[path.join(folder,'service.lock'),'bash',launcher,...command],{cwd:project,env,encoding:'utf8'});
    assert.equal(result.status,0,result.stderr);
    const docker=last(),mount=docker.find(arg=>arg.endsWith(',dst=/cx-questions'));
    assert.deepEqual(docker.slice(docker.indexOf('--cx-session')+1),['--plugin-dir','/cx-questions',...args]);
    assert.ok(!fs.existsSync(mount.split('src=')[1].split(',')[0]));
    assert.equal(fs.readFileSync(settings,'utf8'),before);
    ok([...command,'--print','task']);assert.ok(!last().includes('/cx-questions'));
  } finally {fs.unlinkSync(settings);fs.unlinkSync(config);}
});
check('the handoff archive restores privately into noexec tmpfs and is removed on exit',()=>{
  const id='11111111-1234-4123-8123-111111111111';
  const base=path.join(data,'conversations','codex-'+id);
  const candidate=base+'.candidate',archive=base+'.fixture.scratch';
  fs.writeFileSync(candidate,'{}',{mode:0o600});
  fs.writeFileSync(archive,'[]',{mode:0o600});
  clear();
  ok(pair('codex','alpha','--','resume',id),{CX_HANDOFF_CANDIDATE:candidate,CX_HANDOFF_ID:id,CX_HANDOFF_SCRATCH:archive});
  assert(fs.existsSync(base+'.handoff'));
  const args=last();
  assert(args.includes('type=bind,src='+candidate+'.restore,dst=/cx-scratch,readonly'));
  assert(args.includes('/tmp:rw,nosuid,nodev,noexec,size=1g,mode=1777'));
  assert(!args.some(arg=>arg.includes('.handoff')||arg.includes('CX_HANDOFF')));
  assert(!fs.existsSync(archive)&&!fs.existsSync(candidate+'.restore'));
});
check('a finished Claude session cleans up queued deletions',()=>{
  const pending=path.join(data,'history/claude/cx-pending-delete');
  fs.mkdirSync(pending,{recursive:true});fs.writeFileSync(path.join(pending,'request.json'),'{}');
  clear();
  const done=ok(pair('claude','work','--print','hello'));
  assert.ok(last().includes('/opt/cx-session-tools/cx-sessions.mjs')&&last().includes('cleanup'));
  assert.doesNotMatch(done.stderr,/cleanup remains queued/);
  assert.notEqual(run(['sessions','cleanup-claude','unexpected']).status,0);
  fs.rmSync(pending,{recursive:true});
});
console.log(`\n${checks} account/adapter checks passed; no live provider authentication.`);
} finally {fs.rmSync(temp,{recursive:true,force:true});}
