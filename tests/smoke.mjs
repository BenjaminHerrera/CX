#!/usr/bin/env node
// Behavioral checks with isolated host state. No network or real Docker required.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const version = fs.readFileSync(path.join(root, 'VERSION'), 'utf8').trim();
const temp = fs.mkdtempSync(path.join(root, '.cx-test-'));
let checks = 0;
function check(name, fn) { fn(); checks++; console.log(`ok ${checks} - ${name}`); }
const fixture = path.join(temp, 'bundle with spaces');
const mockBin = path.join(temp, 'mock-bin');
const project = path.join(temp, 'project with spaces');
const home = path.join(temp, 'home');
const log = path.join(temp, 'docker.jsonl');
for (const dir of [fixture, mockBin, project, home]) fs.mkdirSync(dir, {recursive:true});
for (const file of ['bin','container','config','docs','scripts','tests','.github','LICENSE','VERSION','README.md','CHANGELOG.md','CONTRIBUTING.md','SUPPORT.md','SECURITY.md','CODE_OF_CONDUCT.md','AGENTS.md','.gitignore','cx','install.sh','uninstall.sh']) {
  fs.cpSync(path.join(root,file),path.join(fixture,file),{recursive:true,filter:source=>path.basename(source)!=='node_modules'});
}
const env = {...process.env};
for (const key of Object.keys(env)) if (key.startsWith('CX_')) delete env[key];
Object.assign(env, { HOME:home, PATH:`${mockBin}:${process.env.PATH}`, MOCK_DOCKER_LOG:log });
fs.writeFileSync(path.join(mockBin, 'docker'), `#!/usr/bin/env node
const fs = require('node:fs');
const args = process.argv.slice(2);
fs.appendFileSync(process.env.MOCK_DOCKER_LOG, JSON.stringify(args)+'\\n');
if (process.env.MOCK_DOCKER_FAIL && args[0] === process.env.MOCK_DOCKER_FAIL) process.exit(37);
if (args[0] === 'image' && process.env.MOCK_IMAGE_MISSING === '1') process.exit(1);
if (args[0] === 'image' && args.includes('--format')) console.log('1');
if (args[0] === 'inspect' && process.env.MOCK_INSPECT) console.log(process.env.MOCK_INSPECT);
` ,{mode:0o755});
function run(command,args=[],options={}) {
  const result = spawnSync(command,args,{cwd:project,env:{...env,...options.env},encoding:'utf8',...options});
  if (options.ok !== false) assert.equal(result.status,0,`${command} ${args.join(' ')}\n${result.stdout}\n${result.stderr}`);
  return result;
}
function bash(file,args=[],options={}) {
  // This suite preserves the explicit legacy-home contract. Managed selection
  // and fresh portable defaults have their own accounts suite.
  if (file === 'cx') options={...options,env:{...env,...options.env,CX_CODEX_HOME:path.join(fixture,'data/codex')}};
  return run('bash',[path.join(fixture,file),...args],options);
}
function calls() { return fs.existsSync(log) ? fs.readFileSync(log,'utf8').trim().split('\n').filter(Boolean).map(JSON.parse) : []; }
function reset() { fs.writeFileSync(log,''); }
function lastRun() { return calls().filter(x=>x[0]==='run').at(-1); }
function contains(args, fragment) { assert.ok(args.some(x=>x.includes(fragment)), `missing ${fragment} in ${JSON.stringify(args)}`); }
try {
check('all distributed shell scripts parse',()=>{
  for (const file of ['cx','bin/cx','install.sh','uninstall.sh','scripts/package.sh','scripts/verify-docker.sh','scripts/verify-mcp-image.sh','container/cx-entrypoint','container/cx-env','container/cx-gh','container/cx-connection']) run('bash',['-n',path.join(fixture,file)]);
});
check('help and version do not invoke Docker or create portable data',()=>{
  assert.match(bash('cx',['--help']).stdout,/Usage:/);
  assert.match(bash('cx',['--version']).stdout,new RegExp(`cx ${version.replaceAll('.', '\\.')}`));
  assert.equal(calls().length,0);
  assert.equal(fs.existsSync(path.join(fixture,'data')),false);
});
check('doctor reports prerequisites without creating state',()=>{
  assert.match(bash('cx',['--doctor']).stdout,/OK: image exists/);
  assert.equal(fs.existsSync(path.join(fixture,'data')),false);
});
check('host workflow controls need no legacy Codex or Claude home',()=>{
  // A managed-only or fresh install has no ~/.codex; host controls mount no credentials.
  const bare=path.join(temp,'bare home'),data=path.join(temp,'bare data'),id='0d7c8e29-eba2-4d62-b208-81dd10851431',instance='e'.repeat(32);
  fs.mkdirSync(bare,{recursive:true});const options={env:{...env,HOME:bare,CX_DATA_HOME:data,CX_ENV_HOME:path.join(data,'environments')}};
  const first=run('bash',[path.join(fixture,'cx'),'workflows','status',id,project],{...options,ok:false});
  assert.doesNotMatch(first.stderr,/Not a directory/);assert.equal(first.status,1);assert.match(first.stderr,new RegExp('^cx: No workflow '+id+" in this project's registry"));
  const registries=fs.readdirSync(path.join(data,'workflows')).filter(name=>/^[a-f0-9]{64}$/.test(name));assert.equal(registries.length,1);
  fs.writeFileSync(path.join(data,'workflows',registries[0],id+'.service.json'),JSON.stringify({id,instance,container:'cx-workflow-'+instance}),{mode:0o600});
  reset();run('bash',[path.join(fixture,'cx'),'workflows','status',id,project],{env:{...options.env,MOCK_INSPECT:instance+' true'}});
  assert.deepEqual(calls().at(-1),['exec','cx-workflow-'+instance,'/usr/local/bin/cx-entrypoint','--cx-workflow-control','status',id]);
  for(const name of ['.codex','.claude'])assert.equal(fs.existsSync(path.join(bare,name)),false,name);
});
check('image skill directories are created searchable before COPY --chmod files land in them',()=>{
  // COPY --chmod also applies its file mode to parent directories it creates.
  const lines=fs.readFileSync(path.join(root,'container/Dockerfile'),'utf8').split('\n');
  const copies=lines.map((line,i)=>[line,i]).filter(([line])=>/^COPY\b.*--chmod=0?[0-7]*[0246][0-7]*\b.*\s(\/opt\/cx\/\S*)$/.test(line)&&/\/opt\/cx\//.test(line));
  assert(copies.length>0,'packaged skill COPY expected');
  for(const [line,index] of copies){
    const target=line.trim().split(/\s+/).pop(),parents=[];for(let dir=path.posix.dirname(target);dir!=='/'&&dir!=='/opt';dir=path.posix.dirname(dir))parents.push(dir);
    const made=lines.slice(0,index).filter(l=>/^RUN install -d\b.*-m 0755\b/.test(l)).flatMap(l=>l.trim().split(/\s+/).filter(word=>word.startsWith('/')));
    for(const dir of parents)assert(made.includes(dir),dir+' must be created 0755 before: '+line);
  }
});
check('pinned image CLI versions equal the workflow native-preview gates',()=>{
  const read=file=>fs.readFileSync(path.join(root,file),'utf8');
  const only=(values,label)=>{const set=[...new Set(values)];assert.equal(set.length,1,label+': '+JSON.stringify(set));return set[0];};
  const all=(text,pattern)=>[...text.matchAll(pattern)].map(match=>match[1]);
  const dockerfile=read('container/Dockerfile');
  const codex=only(all(dockerfile,/^ARG CODEX_VERSION=(.*)$/gm),'Dockerfile Codex pin'),claude=only(all(dockerfile,/^ARG CLAUDE_VERSION=(.*)$/gm),'Dockerfile Claude pin');
  assert.match(codex,/^\d+\.\d+\.\d+$/,'Codex must be pinned to an exact version');assert.match(claude,/^\d+\.\d+\.\d+$/,'Claude must be pinned to an exact version');
  for(const file of ['bin/cx','scripts/verify-mcp-image.sh']){
    assert.equal(only(all(read(file),/CODEX_VERSION=\$\{CX_CODEX_VERSION:-([^}]*)\}/g),file+' Codex default'),codex);
    assert.equal(only(all(read(file),/CLAUDE_VERSION=\$\{CX_CLAUDE_VERSION:-([^}]*)\}/g),file+' Claude default'),claude);
  }
  const workflow=read('container/cx-workflow'),nativeClaude=read('container/cx-workflow-native-claude.cjs'),current=read('container/cx-workflow-parent-current.cjs');
  assert.equal(only(all(workflow,/'codex-cli (\d+\.\d+\.\d+)'/g),'workflow Codex gate'),codex);
  assert.equal(only([...all(workflow,/'(\d+\.\d+\.\d+) \(Claude Code\)'/g),...all(workflow,/nativeVersion:'([^']+)'/g),...all(nativeClaude,/(?:nativeVersion|claude_code_version)!=='([^']+)'/g)],'Claude gates'),claude);
  assert.equal(only(all(current,/manifest\.version==='([^']+)'/g),'current-parent Codex gate'),codex);
  reset(); bash('cx',['--build']);
  const build=calls().find(x=>x[0]==='build');contains(build,'CODEX_VERSION='+codex);contains(build,'CLAUDE_VERSION='+claude);
});
check('build uses bundle-relative context and requested version',()=>{
  reset(); bash('cx',['--build'],{env:{...env,CX_CODEX_VERSION:'test-version'}});
  const build = calls().find(x=>x[0]==='build');
  contains(build,'CODEX_VERSION=test-version');
  assert.equal(build.at(-1),path.join(fixture,'container'));
  assert.equal(build.includes('--no-cache'),false);
  reset(); bash('cx',['--rebuild']); assert.ok(calls().find(x=>x[0]==='build').includes('--no-cache'));
});
check('a session brings back the supervisor of saved queues',()=>{
  const program=path.join(fixture,'bin/cx_supervisor.py'),saved=fs.readFileSync(program),folder=path.join(fixture,'data/supervisor'),seen=path.join(temp,'supervisor calls');
  fs.writeFileSync(program,`import sys\nopen(${JSON.stringify(seen)}, 'a').write(' '.join(sys.argv[1:2]) + '\\n')\nsys.exit(1)\n`);
  try{
    bash('cx',[project,'exec','x']);
    assert.equal(fs.existsSync(seen),false);  // Without a queue, there is nothing to look after.
    fs.mkdirSync(folder,{recursive:true,mode:0o700});
    fs.writeFileSync(path.join(folder,'11111111-1111-4111-8111-111111111111.json'),'{}');
    reset();bash('cx',[project,'exec','a task']);
    assert.equal(fs.readFileSync(seen,'utf8'),'ensure\n');
    assert.equal(lastRun().at(-1),'a task');  // Its failure never stops a session.
  }finally{fs.writeFileSync(program,saved);fs.rmSync(folder,{recursive:true,force:true});}
});
check('portable run mounts private data, writable project, and system configuration',()=>{
  reset(); bash('cx',[project,'exec','a task with spaces']);
  const args=lastRun();
  contains(args,'COLORTERM');
  contains(args,`src=${fixture}/data/cache,dst=/cx-cache`);
  for(const value of ['PIP_CACHE_DIR=/cx-cache/pip','UV_CACHE_DIR=/cx-cache/uv','npm_config_cache=/cx-cache/npm','YARN_CACHE_FOLDER=/cx-cache/yarn','CONDA_PKGS_DIRS=/cx-cache/conda'])
    assert.ok(args.includes(value));
  contains(args,`src=${project},dst=/workspace/main`);
  assert.equal(args[args.indexOf('--workdir')+1],'/workspace');
  assert.equal(args.includes(`type=bind,src=${project},dst=/workspace`),false);
  contains(args,`src=${fixture}/data/codex,dst=/codex-home`);
  contains(args,`src=${fixture}/config,dst=/etc/codex,readonly`);
  contains(args,`src=${fixture}/data/environments/project_with_spaces-`);
  assert.equal(args.some(x=>x.includes('/cx-ssh')),false);
  assert.equal(args.includes('-t'),false);
  assert.ok(args.includes('-i'));
  assert.equal(args.at(-1),'a task with spaces');
});
check('cache override is private, shared and cleared without following links',()=>{
  const cache=path.join(temp,'shared cache'), options={env:{...env,CX_CACHE_HOME:cache}};
  assert.equal(bash('bin/cx',['cache','path'],options).stdout.trim(),cache);
  assert.equal(fs.statSync(cache).mode & 0o777,0o700);
  fs.symlinkSync(project,path.join(cache,'pip'));
  fs.writeFileSync(path.join(cache,'download'),'cached');
  bash('cx',[project,'exec','task'],options);
  contains(lastRun(),`src=${cache},dst=/cx-cache`);
  bash('bin/cx',['cache','clear'],options);
  assert.ok(fs.existsSync(project));
  assert.deepEqual(fs.readdirSync(cache),['.cx-package-cache']);
  assert.notEqual(bash('bin/cx',['cache','clear'],{env:{...env,CX_CACHE_HOME:fixture},ok:false}).status,0);
});
check('cache clear leaves unmanaged storage untouched when listing fails',()=>{
  const cache=path.join(temp,'unmanaged'), tools=path.join(temp,'failed-listing');
  fs.mkdirSync(cache);
  fs.mkdirSync(tools);
  fs.writeFileSync(path.join(cache,'keep'),'original');
  fs.chmodSync(cache,0o750);
  fs.writeFileSync(path.join(tools,'find'),`#!/bin/sh
if [ "$1" = "$CX_CACHE_HOME" ] && [ "$2" = -mindepth ]; then exit 1; fi
exec /usr/bin/find "$@"
`,{mode:0o755});
  const result=bash('bin/cx',['cache','clear'],{env:{...env,CX_CACHE_HOME:cache,PATH:`${tools}:${env.PATH}`},ok:false});
  assert.notEqual(result.status,0);
  assert.match(result.stderr,/Cannot inspect CX_CACHE_HOME/);
  assert.equal(fs.statSync(cache).mode & 0o777,0o750);
  assert.deepEqual(fs.readdirSync(cache),['keep']);
  assert.equal(fs.readFileSync(path.join(cache,'keep'),'utf8'),'original');
});
check('exec works from the workspace browser without changing prompt arguments',()=>{
  for (const args of [['exec','task'], ['exec','--skip-git-repo-check','task'], ['--model','chosen','exec','task'], ['-c','developer_instructions="test"','exec','task']]) {
    reset(); bash('cx',[project,...args]); const invoked=lastRun();
    assert.equal(invoked[invoked.indexOf('exec')+1],'--skip-git-repo-check');
    assert.equal(invoked.filter(x=>x==='--skip-git-repo-check').length,1);
    assert.equal(invoked.at(-1),'task');
  }
  for (const args of [['--model','exec','task'], ['--','exec']]) {
    reset(); bash('cx',[project,...args]);
    assert.equal(lastRun().includes('--skip-git-repo-check'),false);
  }
});
check('SSH bridge mount is explicit and remote options are validated',()=>{
  const bridge=path.join(temp,'bridge'); fs.mkdirSync(bridge);
  reset(); bash('cx',[project],{env:{...env,CX_SSH_BRIDGE_DIR:bridge,CX_SSH_HOST:'delta'}});
  const args=lastRun();
  contains(args,`src=${bridge},dst=/cx-ssh,readonly`);
  contains(args,'CX_SSH_SOCKET=/cx-ssh/bridge.sock'); contains(args,'CX_SSH_HOST=delta');
  for (const options of [['--remote-dir','/remote'], ['--ssh'], ['--ssh','-bad'], ['--ssh','a','--ssh','b']]) {
    reset(); const result=bash('cx',[project,...options],{ok:false});
    assert.notEqual(result.status,0); assert.equal(lastRun(),undefined);
  }
});
check('SSH MCP opt-out is validated and missing adapters fail explicitly',()=>{
  reset();
  assert.notEqual(bash('cx',[project,'--no-ssh-mcp'],{ok:false}).status,0);
  reset();
  const bridge=path.join(temp,'bridge');
  const result=bash('cx',[project],{ok:false,env:{...env,CX_SSH_BRIDGE_DIR:bridge,CX_SSH_HOST:'delta',MOCK_DOCKER_FAIL:'run'}});
  assert.notEqual(result.status,0);
  assert.match(result.stderr,/adapter startup check failed/);
  const probe=calls().find(args=>args.includes('/opt/cx-mcp-check.mjs'));
  assert.ok(probe);
  assert.equal(probe[probe.indexOf('--user')+1], `${process.getuid()}:${process.getgid()}`);
  assert.equal(probe[probe.indexOf('--network')+1], 'none');
  assert.ok(probe.includes('--read-only'));
  assert.equal(probe.some(arg=>arg.includes('/bridge.sock')||arg.includes('dst=/cx-ssh')),false);
  reset(); bash('cx',[project],{env:{...env,CX_SSH_BRIDGE_DIR:bridge,CX_SSH_HOST:'delta',CX_SSH_MCP:'0'}});
  assert.equal(calls().filter(x=>x[0]==='run').length,1);
});
check('remote filesystem mounts are optional, read-only by default, and can be writable',()=>{
  const mount=path.join(temp,'remote files'); fs.mkdirSync(mount);
  for (const mode of ['ro','rw']) {
    reset(); bash('cx',[project],{env:{...env,CX_SSH_BRIDGE_DIR:temp,CX_SSH_HOST:'delta',CX_SSH_MOUNT_PATH:mount,CX_SSH_MOUNT_MODE:mode}});
    const args=lastRun();
    assert.ok(args.includes(`type=bind,src=${mount},dst=/workspace/remote${mode==='ro'?',readonly':''}`));
    contains(args,'CX_SSH_REMOTE_ROOT=/workspace/remote'); contains(args,`CX_SSH_MOUNT_MODE=${mode}`);
    assert.ok(args.includes('/workspace/remote'));
  }
  for (const options of [['--ssh-mount'], ['--ssh-mount=bad'], ['--ssh','delta','--ssh-mount'], ['--ssh','delta','--remote-dir','relative','--ssh-mount'], ['--ssh','delta','--remote-dir','/path','--ssh-mount','--ssh-mount']]) {
    reset(); assert.notEqual(bash('cx',[project,...options],{ok:false}).status,0);
    assert.equal(lastRun(),undefined);
  }
});
check('piped commands preserve arguments and return container failures',()=>{
  const result=bash('cx',[project,'exec','-'],{input:'example task',ok:false,env:{...env,MOCK_DOCKER_FAIL:'run'}});
  assert.equal(result.status,37);
});
check('extra directories and literal ignore paths produce expected mounts',()=>{
  const extra=path.join(temp,'shared files'); fs.mkdirSync(extra);
  fs.writeFileSync(path.join(project,'.codexignore'),'.env\nsecrets\n');
  fs.writeFileSync(path.join(project,'.env'),'test-value');
  fs.mkdirSync(path.join(project,'secrets'));
  reset(); bash('cx',[project,'--add-dir',extra]);
  const args=lastRun(); contains(args,`src=${extra},dst=/workspace/cx-external/shared_files`);
  contains(args,'src=/dev/null,dst=/workspace/main/.env,readonly');
  contains(args,'dst=/workspace/main/secrets,tmpfs-mode=0555,readonly');
  assert.ok(args.includes('/workspace/cx-external/shared_files'));
});
check('nested added directories and shell mounts use main within the workspace browser',()=>{
  const nested=path.join(project,'nested'); fs.mkdirSync(nested);
  reset(); bash('cx',[project,'--add-dir','nested']);
  let args=lastRun();
  assert.ok(args.includes('/workspace/main/nested'));
  assert.equal(args.some(x=>x.includes('dst=/workspace/cx-external/nested')),false);
  reset(); bash('cx',['--shell','--add-dir','nested'],{cwd:project});
  args=lastRun();
  assert.equal(args[args.indexOf('--workdir')+1],'/workspace');
  assert.ok(args.includes(`type=bind,src=${project},dst=/workspace/main`));
  contains(args,'dst=/workspace/main/secrets,tmpfs-mode=0555,readonly');
});
check('individual files mount read/write without exposing parent directories or forwarding file options',()=>{
  const folder=path.join(temp,'standalone files'); fs.mkdirSync(folder);
  const file=path.join(folder,'notes file.md'); fs.writeFileSync(file,'notes');
  reset(); bash('cx',[project,'--add-file',file,'--add-file',file]);
  let args=lastRun(); const mount=`type=bind,src=${file},dst=/workspace/cx-external/notes_file.md`;
  assert.equal(args.filter(x=>x===mount).length,1);
  assert.equal(args.some(x=>x.startsWith(`type=bind,src=${folder},`)),false);
  assert.equal(args.includes('--add-file'),false);
  assert.equal(args.includes('/workspace/cx-external/notes_file.md'),false);
  reset(); bash('cx',['--shell',`--add-file=${path.relative(project,file)}`],{cwd:project});
  assert.ok(lastRun().includes(mount));
  reset(); bash('cx',[project,'--add-file','.env']); args=lastRun();
  contains(args,'src=/dev/null,dst=/workspace/main/.env,readonly');
  assert.equal(args.some(x=>x.includes('dst=/workspace/cx-external/.env')),false);
});
check('file and directory name collisions use a shared namespace',()=>{
  const first=path.join(temp,'files-first'); const second=path.join(temp,'files-second');
  fs.mkdirSync(first); fs.mkdirSync(second);
  const file=path.join(first,'same'); const directory=path.join(second,'same');
  fs.writeFileSync(file,'file'); fs.mkdirSync(directory);
  reset(); bash('cx',[project,'--add-file',file,'--add-dir',directory]);
  contains(lastRun(),`src=${file},dst=/workspace/cx-external/same`);
  contains(lastRun(),`src=${directory},dst=/workspace/cx-external/same-2`);
  reset(); bash('cx',[project,'--add-dir',directory,'--add-file',file]);
  assert.ok(lastRun().includes(`type=bind,src=${file},dst=/workspace/cx-external/same-2`));
});
check('invalid and credential files are rejected, including symlink aliases',()=>{
  const credentials=path.join(fixture,'data/codex/auth.json'); fs.writeFileSync(credentials,'private');
  const link=path.join(temp,'credential-link'); fs.symlinkSync(credentials,link);
  const comma=path.join(temp,'comma,file'); fs.writeFileSync(comma,'test');
  for (const options of [['--add-file'], ['--add-file='], ['--add-file',project], ['--add-file',path.join(temp,'missing')], ['--add-file',credentials], ['--add-file',link], ['--add-file',comma]]) {
    reset(); assert.notEqual(bash('cx',[project,...options],{ok:false}).status,0);
    assert.equal(lastRun(),undefined);
  }
  reset(); bash('cx',[project,'--','--add-file','literal']);
  assert.deepEqual(lastRun().slice(-3),['--','--add-file','literal']);
});
check('invalid ignore traversal fails before running Docker',()=>{
  fs.writeFileSync(path.join(project,'.codexignore'),'../outside\n');
  reset(); const result=bash('cx',[project],{ok:false});
  assert.equal(result.status,1); assert.match(result.stderr,/Invalid path/);
  assert.equal(lastRun(),undefined);
  fs.unlinkSync(path.join(project,'.codexignore'));
});
check('root, credential overlap, and invalid environment names are rejected',()=>{
  for (const [args,options] of [
    [['/'],{}], [['--shell'],{cwd:'/'}],
    [[fixture],{}],
    [[project],{env:{...env,CX_ENV_NAME:'../bad'}}],
    [[project],{env:{...env,CX_ENV_HOME:project}}],
  ]) { reset(); assert.notEqual(bash('cx',args,{...options,ok:false}).status,0); assert.equal(lastRun(),undefined); }
});
check('portable folder can be relocated and invoked through a symlink',()=>{
  const moved=path.join(temp,'moved bundle'); fs.renameSync(fixture,moved);
  const link=path.join(temp,'portable-link'); fs.symlinkSync(path.join(moved,'cx'),link);
  reset(); run('bash',[link,project],{env:{...env,CX_CODEX_HOME:path.join(moved,'data/codex')}}); contains(lastRun(),`src=${moved}/data/codex`);
  fs.renameSync(moved,fixture);
});
check('installer refuses unrelated existing launchers',()=>{
  const prefix=path.join(temp,'collision'); fs.mkdirSync(path.join(prefix,'bin'),{recursive:true});
  const launcher=path.join(prefix,'bin/cx'); fs.writeFileSync(launcher,'original');
  assert.notEqual(bash('install.sh',['--no-build','--prefix',prefix],{ok:false}).status,0);
  assert.equal(fs.readFileSync(launcher,'utf8'),'original');
});
check('linked install root supports upgrades and store parents but refuses linked stores',()=>{
  const user=path.join(temp,'linked home'), prefix=path.join(user,'.local'), data=path.join(temp,'another drive');
  fs.mkdirSync(path.join(prefix,'share'),{recursive:true});
  fs.mkdirSync(data);
  fs.symlinkSync(data,path.join(prefix,'share/cx'));
  const options={env:{...env,HOME:user,CX_CODEX_HOME:path.join(user,'.codex')}};
  const install=(...args)=>bash('install.sh',['--no-build',...args],options);
  install();
  install();
  const launcher=path.join(prefix,'bin/cx');
  run('bash',[launcher,project],options);
  contains(lastRun(),`src=${data}/data/cache,dst=/cx-cache`);
  contains(lastRun(),`src=${data}/environments/shared,dst=/cx-env-shared,readonly`);
  run('bash',[launcher,project],{env:{...options.env,
    CX_CACHE_HOME:path.join(prefix,'share/cx/data/cache'),
    CX_ENV_SHARED_HOME:path.join(prefix,'share/cx/environments/shared')}});
  contains(lastRun(),`src=${data}/data/cache,dst=/cx-cache`);
  contains(lastRun(),`src=${data}/environments/shared,dst=/cx-env-shared,readonly`);
  for (const key of ['CX_CACHE_HOME','CX_ENV_SHARED_HOME']) {
    const link=path.join(data,key);
    fs.symlinkSync(path.join(data,'missing'),link);
    const rejected=run('bash',[launcher,project],{ok:false,env:{...options.env,[key]:link+'/'}});
    assert.notEqual(rejected.status,0);
    assert.match(rejected.stderr,/must not be a symlink/);
  }
  bash('uninstall.sh',[],options);
  assert.equal(fs.readdirSync(path.dirname(launcher)).includes('cx'),false);
  fs.mkdirSync(path.join(data,'program'));
  assert.notEqual(bash('install.sh',['--no-build'],{...options,ok:false}).status,0);
});
check('backup retention counts only real installer backups with real managed programs',()=>{
  const prefix=path.join(temp,'retention'), root=path.join(prefix,'share/cx');
  const install=(...args)=>bash('install.sh',['--no-build','--prefix',prefix,...args]);
  install();
  const backup=n=>path.join(root,'backup-2020010'+n+'-120000.abc123');
  for (const dir of [backup(1),backup(2),backup(3),backup(4),path.join(root,'backup-other')]) {
    fs.mkdirSync(path.join(dir,'program'),{recursive:true});
    if (dir!==backup(1)) fs.writeFileSync(path.join(dir,'program/.cx-managed'),'old');
  }
  fs.symlinkSync(backup(4),backup(5));
  fs.mkdirSync(backup(6));
  fs.symlinkSync(path.join(backup(4),'program'),path.join(backup(6),'program'));
  for (const value of ['0','-1','bad']) {
    assert.equal(bash('install.sh',['--no-build','--prefix',prefix,'--keep-backups',value],{ok:false}).status,2);
  }
  install('--keep-backups','all');
  assert.ok(fs.existsSync(backup(2)));
  install();
  assert.ok(!fs.existsSync(backup(3)) && fs.existsSync(backup(4)));
  install('--keep-backups','1');
  assert.ok(!fs.existsSync(backup(4)));
  assert.equal(fs.readdirSync(root).filter(name=>name.startsWith('backup-')).length,5);
  assert.ok(fs.lstatSync(backup(5)).isSymbolicLink());
  assert.ok(fs.lstatSync(path.join(backup(6),'program')).isSymbolicLink());
  assert.ok(fs.existsSync(backup(1)) && fs.existsSync(path.join(root,'backup-other')));
});
const prefix=path.join(temp,'install prefix');
check('installation works without Docker and uses installed data defaults',()=>{
  reset(); bash('install.sh',['--no-build','--prefix',prefix]); assert.equal(calls().length,0);
  const launcher=path.join(prefix,'bin/cx'); assert.ok(fs.lstatSync(launcher).isSymbolicLink());
  assert.equal(fs.existsSync(path.join(prefix,'share/cx/program/scripts')),false);
  assert.equal(fs.existsSync(path.join(prefix,'share/cx/program/tests')),false);
  for (const guide of ['CONTRIBUTING.md','SUPPORT.md','SECURITY.md','CODE_OF_CONDUCT.md','AGENTS.md','docs/README.md','docs/DEVELOPMENT.md','docs/GITHUB.md']) {
    assert.ok(fs.existsSync(path.join(prefix,'share/cx/program',guide)), `missing installed guide: ${guide}`);
  }
  run('bash',[launcher,project],{env:{...env,CX_CODEX_HOME:path.join(home,'.codex')}}); const args=lastRun();
  contains(args,`src=${home}/.codex,dst=/codex-home`);
  contains(args,`src=${home}/.local/share/cx/environments/`);
  contains(args,`src=${home}/.local/share/cx/data/cache,dst=/cx-cache`);
  contains(args,`src=${prefix}/share/cx/config,dst=/etc/codex,readonly`);
});
for (const [edition, launcher] of [['portable',path.join(fixture,'cx')],['installed',path.join(prefix,'bin/cx')]]) {
  check(edition+' resolves, adopts and mounts stores without retaining origin credentials',()=>{
    const first=path.join(temp,edition+' first'), second=path.join(temp,edition+' second');
    const invoke=(args,extra={},ok=true)=>run('bash',[launcher,...args],{env:{...env,CX_CODEX_HOME:path.join(home,'.codex'),...extra},ok});
    const which=(dir,extra)=>invoke(['env','which',dir],extra).stdout;
    fs.mkdirSync(first);
    invoke([first]);
    const shared=edition==='portable'?fixture+'/data/environments/shared':home+'/.local/share/cx/environments/shared';
    contains(lastRun(),`src=${shared},dst=/cx-env-shared,readonly`);
    assert.equal(fs.statSync(shared).mode&0o777,0o700);
    invoke([first],{CX_ENV_NAME:'@shared/tools',CX_ENV_SHARED_WRITE:'1'});
    assert.ok(lastRun().includes(`type=bind,src=${shared},dst=/cx-env-shared`));
    contains(lastRun(),'CX_ENV_NAME=@shared/tools');
    for (const store of [shared,path.join(temp,edition+' extra','shared')]) {
      const options=store===shared?{}:{CX_ENV_SHARED_HOME:store};
      invoke([first],options);
      contains(lastRun(),`src=${store},dst=/cx-env-shared,readonly`);
      const file=path.join(store,'.cx-shared','probe');
      fs.writeFileSync(file,'fixture');
      for (const dir of [store,path.dirname(store),path.dirname(file)]) {
        assert.match(invoke([first,'--add-dir',dir],options,false).stderr,/Refusing to expose/);
      }
      assert.match(invoke(['--shell','--add-file',file],options,false).stderr,/Refusing to expose/);
    }
    const legacy=which(first);
    assert.match(legacy,/Rule: path/);
    for (const [dir,url] of [[first,'git@example.org:team/app.git'],[second,'https://user:fixture-password@EXAMPLE.org/team/app']]) {
      run('git',['init','-q',dir]);
      run('git',['-C',dir,'remote','add','origin',url]);
    }
    assert.equal(which(first),legacy);
    const automatic=which(second);
    assert.match(automatic,/Rule: origin/);
    assert.doesNotMatch(automatic,/fixture-password|example.org/i);
    invoke([second]);
    const mount='src='+automatic.match(/Path: (.*)/)[1]+',dst=/cx-env';
    contains(lastRun(),mount);
    const local=path.join(temp,edition+' local');
    run('git',['init','-q',local]);
    const resolveOrigin=url=>{
      run('git',['-C',local,'config','remote.origin.url',url]);
      const result=which(local);
      assert.match(result,/Rule: origin/);
      return result;
    };
    const stores=new Set();
    for (const suffix of ['#one','#two','?one','?two']) {
      const source=path.join(temp,'repo space'+suffix);
      const store=resolveOrigin(source);
      assert.equal(resolveOrigin('../repo space'+suffix),store);
      assert.equal(resolveOrigin(pathToFileURL(source).href+'?query#fragment'),store);
      stores.add(store);
    }
    assert.equal(stores.size,4);
    const adopt=['env','adopt',first,'--repo','--keep-old'];
    assert.match(invoke(adopt,{},false).stderr,/--use-existing/);
    invoke([...adopt,'--use-existing']);
    assert.equal(which(first),automatic.replace('Rule: origin','Rule: adopt'));
    assert.ok(fs.existsSync(legacy.match(/Path: (.*)/)[1]));
    fs.mkdirSync(path.join(first,'.cx'));
    const config=path.join(first,'.cx/env');
    fs.writeFileSync(config,'unknown=1\nstore = tools\n');
    assert.match(invoke(['env','which',first]).stderr,/warning/);
    assert.match(which(first),/named\+tools\nRule: \.cx\/env/);
    assert.match(which(first,{CX_ENV_STORE:'override'}),/named\+override\nRule: CX_ENV_STORE/);
    fs.writeFileSync(config,'store=../escape');
    assert.notEqual(invoke(['env','which',first],{},false).status,0);
    const third=path.join(temp,edition+' third');
    fs.mkdirSync(third);
    invoke([third]);
    invoke(['env','adopt',third,'--store','tools','--keep-old']);
    assert.match(which(third),/named\+tools\nRule: adopt/);
  });
}
check('the text for Codex follows the update, and what the user changed stays',()=>{
  const folder=path.join(prefix,'share/cx/config'),config=path.join(folder,'config.toml'),current=fs.readFileSync(config,'utf8');
  const install=()=>bash('install.sh',['--no-build','--prefix',prefix]).stdout,doctor=()=>bash('cx',['--doctor'],{env:{CX_CONFIG_DIR:folder}}).stdout;
  const sum=text=>createHash('sha256').update(text).digest('hex'),guide=text=>/^developer_instructions = """[^]*?"""$/m.exec(text)[0]+'\n';
  const read=()=>fs.readFileSync(config,'utf8'),changed=/configuration|text for Codex/;
  const noted=()=>fs.readFileSync(path.join(folder,'.shipped'),'utf8').trim().split('\n');
  for(const text of [current,guide(current)])assert.ok(noted().includes(sum(text)));
  // Every session without SSH reads only this file, so it has to say the same as the guide of the image.
  assert.deepEqual(guide(current).slice(28,-4).trim().split('\n\n'),fs.readFileSync(path.join(root,'container/cx-guidance.txt'),'utf8').trim().split('\n\n'));
  assert.doesNotMatch(install(),changed);
  assert.doesNotMatch(doctor(),/NOTE: The text for Codex/);
  // The very first version, which no update recognized before 2.7.2. Its sum is written in the installer.
  const first=fs.readFileSync(path.join(root,'tests/fixtures/config-1.0.toml'),'utf8');
  assert.equal(sum(first),'2efb941104f0a3855963c62cb5072ac001881dc98315fd9b11356507ebd28cac');
  fs.writeFileSync(config,first);
  assert.match(doctor(),/NOTE: The text for Codex/);
  assert.match(install(),/Updated the unchanged Codex configuration/);
  assert.equal(read(),current);
  assert.equal(fs.readFileSync(config+'.previous','utf8'),first);
  // Settings around the old text stay as they are, also with characters that awk or the shell could change.
  const before='# mine & "own"\nmodel = "a\\\\b"\n\n',after='\n[mcp_servers.other]\ncommand = "x"\nargs = ["""a""", "$HOME", "\\\\1"]\n';
  fs.writeFileSync(config,before+first+after);
  fs.chmodSync(config,0o600);
  assert.match(install(),/Updated the text for Codex in .* and kept your settings/);
  assert.equal(read(),before+guide(current)+after);
  assert.equal(fs.statSync(config).mode&0o777,0o600);
  assert.equal(fs.readFileSync(config+'.previous','utf8'),before+first+after);
  assert.doesNotMatch(install(),changed);
  // A later version recognizes what this one has shipped, even if one version in between was not installed.
  fs.writeFileSync(config,'x = 1\n'+guide(current).replace('You are','You were'));
  fs.appendFileSync(path.join(folder,'.shipped'),sum(guide(read()))+'\n');
  assert.match(install(),/Updated the text for Codex/);
  assert.equal(read(),'x = 1\n'+guide(current));
  // The user changed the text itself. It stays, and CX says what that means.
  const own=current.replace('Scheduled tasks, automations','Tasks, automations');
  fs.writeFileSync(config,own);
  assert.match(install(),/Your own text for Codex stays .*[^]*do not learn what is new[^]*cx --doctor names/);
  assert.equal(read(),own);
  // The doctor names exactly what is missing, and the line of the closing quotes.
  const named=()=>[...doctor().matchAll(/^  line (\d+): (.*)\.\.\.$/gm)].map(([,line,words])=>[Number(line),words]),texts=fs.readFileSync(path.join(root,'container/cx-guidance.txt'),'utf8').split('\n');
  assert.deepEqual(named(),[[texts.findIndex(text=>text.startsWith('Scheduled tasks'))+1,texts.find(text=>text.startsWith('Scheduled tasks')).slice(0,80)]]);
  assert.ok(doctor().includes(`config.toml, before the """ in line ${own.trimEnd().split('\n').length} and`));
  fs.writeFileSync(config,"developer_instructions = 'Short'\n");
  assert.equal(named().length,texts.filter(Boolean).length);
  assert.match(doctor(),/developer_instructions in .*config\.toml\n/);
  // Nothing is missing if the user only added something, and a link to a file of the user stays.
  fs.writeFileSync(config,current.replace(/"""$/m,'\n\nAlways answer in French."""'));
  assert.doesNotMatch(install(),changed);
  assert.match(read(),/French/);
  const target=path.join(folder,'own.toml');
  fs.writeFileSync(target,first);
  fs.unlinkSync(config);
  fs.symlinkSync(target,config);
  assert.match(install(),/Your own text for Codex stays/);
  assert.ok(fs.lstatSync(config).isSymbolicLink());
  assert.equal(fs.readFileSync(target,'utf8'),first);
  fs.unlinkSync(config);
  for(const file of [target,config+'.previous'])fs.rmSync(file);
  fs.writeFileSync(config,current,{mode:0o644});
});
check('managed upgrades preserve configuration and create a program backup',()=>{
  const config=path.join(prefix,'share/cx/config/config.toml'); fs.appendFileSync(config,'\n# local customization\n');
  bash('install.sh',['--no-build','--prefix',prefix]);
  assert.match(fs.readFileSync(config,'utf8'),/local customization/);
  assert.ok(fs.readdirSync(path.join(prefix,'share/cx')).some(x=>x.startsWith('backup-')));
  run('bash',[path.join(prefix,'bin/cx'),'--version']);
});
check('failed default build leaves the existing installation in place',()=>{
  const config=path.join(prefix,'share/cx/config/config.toml');
  const result=bash('install.sh',['--prefix',prefix],{ok:false,env:{...env,MOCK_DOCKER_FAIL:'build'}});
  assert.equal(result.status,37); assert.match(fs.readFileSync(config,'utf8'),/local customization/);
  run('bash',[path.join(prefix,'bin/cx'),'--version']);
});
check('uninstall removes managed program and keeps configuration and data',()=>{
  bash('uninstall.sh',['--prefix',prefix]);
  assert.equal(fs.existsSync(path.join(prefix,'bin/cx')),false);
  assert.equal(fs.existsSync(path.join(prefix,'share/cx/program')),false);
  assert.ok(fs.existsSync(path.join(prefix,'share/cx/config/config.toml')));
  assert.ok(fs.existsSync(path.join(home,'.codex')));
});
check('cx-env selects environments, rejects invalid names, and preserves session overrides',()=>{
  const store=path.join(temp,'environments'); fs.mkdirSync(path.join(store,'envs/tools/conda-meta'),{recursive:true});
  const opts={env:{...env,MAMBA_ROOT_PREFIX:store}};
  assert.equal(bash('container/cx-env',['active'],opts).stdout.trim(),'default');
  bash('container/cx-env',['use','tools'],opts);
  assert.equal(bash('container/cx-env',['active'],opts).stdout.trim(),'tools');
  assert.equal(bash('container/cx-env',['path'],opts).stdout.trim(),`${store}/envs/tools`);
  const override={env:{...opts.env,CX_ENV_NAME:'other',CX_ENV_SESSION_OVERRIDE:'true'}};
  assert.equal(bash('container/cx-env',['active'],override).stdout.trim(),'other');
  assert.notEqual(bash('container/cx-env',['path','../bad'],{...opts,ok:false}).status,0);
});
check('shared selection, locked changes and editable guard',()=>{
  const shared=path.join(temp,'shared'), store=path.join(temp,'project-env');
  const base={...env,MAMBA_ROOT_PREFIX:store,CX_ENV_SHARED_HOME:shared};
  const write={...base,CX_ENV_SHARED_WRITE:'1'};
  for(const dir of [store,shared]) fs.mkdirSync(dir);
  fs.writeFileSync(path.join(mockBin,'micromamba'),'#!/bin/bash\nif [[ "$1" == create ]]; then mkdir -p "$4/conda-meta"; fi\n',{mode:0o755});
  const helper=(args,settings=base,ok=true)=>bash('container/cx-env',args,{env:settings,ok});
  for(const bad of ['base','../bad','@shared/foo','']) {
    assert.notEqual(helper(['shared','create',bad],write,false).status,0);
  }
  assert.match(helper(['shared','create','tools'],base,false).stderr,/read-only/);
  helper(['shared','create','tools'],write);
  assert.match(helper(['shared','list']).stdout,/@shared\/tools/);
  const locked=run('flock',[shared+'/.lock','bash',path.join(fixture,'container/cx-env'),'shared','install','tools','foo'],{env:write,ok:false});
  assert.notEqual(locked.status,0);
  assert.match(locked.stderr,/busy/);
  const other=path.join(temp,'other-env');
  fs.mkdirSync(other);
  for(const root of [store,other]) {
    const opts={...base,MAMBA_ROOT_PREFIX:root};
    helper(['use','@shared/tools'],opts);
    assert.equal(helper(['path'],opts).stdout.trim(),shared+'/envs/tools');
  }
  for(const root of [store,shared]) {
    const site=path.join(root,'envs/tools/lib/python3.12/site-packages');
    for(const sub of ['../../../conda-meta','demo-1.dist-info']) fs.mkdirSync(path.join(site,sub),{recursive:true});
    fs.writeFileSync(path.join(site,'demo-1.dist-info/direct_url.json'),JSON.stringify({dir_info:{editable:true},url:'file:///cx-env/workflows/id/worktree/pkg%20dir'}));
    fs.writeFileSync(path.join(site,'dev.pth'),'/workspace/main/src\n/cx-env/t/test\n');
    const opts={...write,CX_ENV_NAME:root===store?'tools':'@shared/tools'};
    for(const args of [['doctor'],['run','pip','install','-e','.']]) {
      const result=helper(args,opts,false);
      assert.equal(result.status,root===store?0:1);
      assert.match(result.stderr,root===store?/WARNING/:/REFUSED/);
      for(const term of ['demo-1','pkg dir','/workspace/main/src','/cx-env/t/test','worktree-local virtualenv']) assert.ok(result.stderr.includes(term));
    }
  }
});
check('clean releases exclude runtime data and run after extraction',()=>{
  // Plant workflow runtime data carrying credentials in an ignored checkout path;
  // no packaged file may contain them.
  const plantedValue='ghp_SmokePlanted'+process.pid+Date.now(),plantedDir=path.join(root,'.cx-live-planted-'+process.pid);
  fs.mkdirSync(path.join(plantedDir,'workflows'),{recursive:true});fs.writeFileSync(path.join(plantedDir,'workflows','state.json'),JSON.stringify({error:plantedValue,report:'sk-SmokePlanted'+process.pid}));
  const output=path.join(temp,'releases');try{bash('scripts/package.sh',['--output',output]);}finally{fs.rmSync(plantedDir,{recursive:true,force:true});}
  run('sha256sum',['-c','SHA256SUMS'],{cwd:output});
  for (const edition of ['install','portable']) {
    const archive=path.join(output,`cx-${version}-${edition}.tar.gz`);
    const listing=run('tar',['-tzf',archive]).stdout;
    assert.equal(listing.includes('/data/'),false); assert.equal(listing.includes('/environments/'),false);
    for (const required of ['LICENSE','container/cx-connection','container/cx-gh','container/cx-mcp-check.mjs','scripts/verify-mcp-image.sh','tests/mcp-preflight.mjs','bin/cx_help.py','bin/cx_discord_terminal.py','bin/cx_handoff.py','bin/cx_scratch.py','bin/cx_sessions.py','bin/cx-session-supervisor.py','container/cx-session-menu.mjs','tests/session-menu.mjs','tests/session_menu.py','scripts/import-sessions.mjs','tests/import-sessions.mjs','container/cx-sessions.mjs','tests/sessions.mjs','bin/cx-accounts.sh','container/cx-agent','container/cx-claude-config.mjs','container/cx-codex-resume.mjs','container/cx-guidance.txt','docs/ACCOUNTS.md','tests/accounts.mjs','tests/native-history.mjs','bin/cx_screen.py','bin/vendor/pyte/screens.py','bin/vendor/pyte/LICENSE','bin/vendor/pyte/COPYING','bin/vendor/wcwidth/LICENSE','tests/screens.py']) {
      assert.ok(listing.includes('/'+required), `missing renderer/source notice: ${required}`);
    }
    // The image build accepts only listed files, and each edition must contain them.
    const allowed=new Set(fs.readFileSync(path.join(root,'container/.dockerignore'),'utf8').split('\n').filter(line=>line.startsWith('!')).map(line=>line.slice(1).replace(/\/$/,'')));
    for (const line of fs.readFileSync(path.join(root,'container/Dockerfile'),'utf8').split('\n').filter(line=>line.startsWith('COPY '))) {
      for (const source of line.split(/\s+/).slice(1,-1).filter(word=>!word.startsWith('--'))) {
        assert.ok(allowed.has(source.replace(/\/$/,'')),`not in container/.dockerignore: ${source}`);
        assert.ok(listing.includes('/container/'+source),`not in the ${edition} edition: ${source}`);
      }
    }
    assert.equal(listing.includes('/__pycache__/'),false);
    assert.equal(/\.so(?:\n|$)/m.test(listing),false);
    const extract=path.join(temp,`extract-${edition}`); fs.mkdirSync(extract);
    run('tar',['-xzf',archive,'-C',extract]);
    const bundle=path.join(extract,`cx-${version}-${edition}`);
    const scan=dir=>{for(const entry of fs.readdirSync(dir,{withFileTypes:true})){const full=path.join(dir,entry.name);if(entry.isDirectory())scan(full);else if(entry.isFile()){const text=fs.readFileSync(full,'latin1');assert.ok(!text.includes(plantedValue)&&!text.includes('sk-SmokePlanted'+process.pid),'planted credential packaged in '+full);}}};scan(bundle);
    run('sha256sum',['-c','MANIFEST.sha256'],{cwd:bundle});
    run(process.execPath,[path.join(bundle,'scripts/docs.mjs'),'--check']);
    run(process.execPath,[path.join(bundle,'scripts/docs.mjs'),'--wiki-dir',path.join(temp,`wiki-${edition}`)]);
    assert.match(run('bash',[path.join(bundle,'cx'),'--version']).stdout,new RegExp(version.replaceAll('.', '\\.')));
    run(process.execPath,[path.join(bundle,'scripts/import-sessions.mjs'),'--help']);
    for (const required of ['bin/cx-ssh-watch.py','bin/cx-watch-launch.py','container/cx-watch','container/cx-watch-github.cjs','docs/WATCH.md','tests/watch.cjs','container/cx-workflow','container/cx-workflow-github.cjs','tests/workflow-github.cjs','container/skills/cx-workflow/SKILL.md','docs/WORKFLOWS.md','tests/workflow.cjs','tests/workflow-native.cjs','bin/cx_delete.py','bin/cx_workflows.py','bin/cx-workflow-host.py','container/cx-workflow-sessions.cjs','container/cx-workflow-service.cjs','tests/workflow-sessions.cjs','tests/workflow_sessions.py','tests/workflow-sessions-integration.cjs','container/cx-codex-config.mjs','tests/codex-config.mjs','container/cx-workflow-parent.cjs','container/cx-workflow-parent-rpc.cjs','tests/workflow-parent.cjs','tests/workflow-parent-native.cjs','container/cx-workflow-parent-current.cjs','container/cx-workflow-parent-peer.py','tests/workflow-parent-current.cjs','tests/workflow-parent-current-native.cjs']) {
      assert.ok(listing.includes('/'+required), `missing watcher file: ${required}`);
    }
    assert.match(run(process.execPath,[path.join(bundle,'container/cx-watch'),'--help']).stdout,/cx-watch github/);
    for (const required of ['tests/workflow-joint-restart.cjs','tests/fixtures/workflow-joint-hook.cjs','tests/fixtures/workflow-joint-native.cjs','tests/fixtures/workflow-joint-subreaper.py']) {
      assert.ok(listing.includes('/'+required), `missing joint restart fixture: ${required}`);
    }
    for (const required of ['container/cx-workflow-native-batch.cjs','tests/workflow-native-batch.cjs','container/cx-workflow-native-spawn.cjs','tests/workflow-native-spawn.cjs','tests/workflow-native-spawn-native.cjs','tests/fixtures/workflow-native-dispatch-supervisor.py','tests/fixtures/workflow-native-dispatch-events.cjs']) assert.ok(fs.existsSync(path.join(bundle,required)),required);
    assert.match(run(process.execPath,[path.join(bundle,'tests/workflow-native-spawn-native.cjs')],{env:{...env,CX_NATIVE_WORKFLOW_DISPATCH:'0'}}).stdout,/SKIP native dispatch/);
    for (const required of ['container/cx-workflow-claude-owner.cjs','container/cx-workflow-claude-peer.py','container/cx-workflow-parent-claude.cjs','tests/workflow-parent-claude.cjs','tests/workflow-parent-claude-native.cjs','tests/fixtures/workflow-claude-hook.cjs','tests/fixtures/workflow_claude_tui.py','tests/fixtures/workflow_claude_startup.py']) {
      assert.ok(listing.includes('/'+required), `missing Claude native fixture: ${required}`);
    }
    assert.match(run(process.execPath,[path.join(bundle,'tests/workflow-parent-claude-native.cjs')],{env:{...env,CX_NATIVE_WORKFLOW_CLAUDE:'0'}}).stdout,/SKIP native Claude/);
    assert.match(run(process.execPath,[path.join(bundle,'tests/workflow-parent-claude-managed-native.cjs')],{env:{...env,CX_NATIVE_WORKFLOW_CLAUDE_OWNER:'0'}}).stdout,/SKIP/);
    for (const required of ['tests/workflow-parent-claude-managed-native.cjs','tests/fixtures/workflow-claude-managed-hook.cjs','tests/fixtures/workflow_claude_managed_tui.py']) {
      assert.ok(fs.existsSync(path.join(bundle,required)),`Missing packaged ${required}`);
    }
    assert.match(run(process.execPath,[path.join(bundle,'container/cx-workflow'),'--help']).stdout,/recover ID/);
    if (edition === 'install') {
      run('bash',[path.join(bundle,'install.sh'),'--no-build','--prefix',path.join(temp,'archive install')]);
      run(process.execPath,[path.join(temp,'archive install/share/cx/program/bin/cx-import-sessions.mjs'),'--help']);
    }
    else { reset(); run('bash',[path.join(bundle,'cx'),project],{env:{...env,CX_CODEX_HOME:path.join(bundle,'data/codex')}}); contains(lastRun(),`src=${bundle}/data/codex`); }
  }
});
check('each part of the tests runs on GitHub',() => {
  const ci=fs.readFileSync(path.join(root,'.github/workflows/ci.yml'),'utf8'),script=fs.readFileSync(path.join(root,'scripts/offline-checks.sh'),'utf8');
  const parts=script.match(/^parts=\(\n([^)]*)\n\)/m)[1].split('\n').map(line => line.trim().replaceAll('"','').split(' '));
  const groups=[...script.matchAll(/^if group ([a-z-]+);/gm)].map(match => match[1]),named=parts.flat();
  assert.deepEqual(JSON.parse(ci.match(/^ +part: (\[.*\])$/m)[1]),parts.map((_,index) => index+1));
  assert.ok(ci.includes(`offline-checks.sh \${{ matrix.part }}/${parts.length}`));
  assert.equal(new Set(named).size,named.length);
  assert.deepEqual(named.filter(name => !groups.includes(name)),[]);
  // The rules of main name this check. Skipped instead of failed, it would count as passed.
  assert.match(ci,/\n  offline:\n    name: Offline checks\n    needs: parts\n(?: +#.*\n)?    if: always\(\)\n/);
  // With programs that only note how they were called, all parts together do what `all` does.
  const copy=path.join(temp,'parts'),bin=path.join(copy,'bin'),log=path.join(copy,'log');
  for (const folder of ['scripts','bin','container/mcp/node_modules']) fs.mkdirSync(path.join(copy,folder),{recursive:true});
  fs.copyFileSync(path.join(root,'scripts/offline-checks.sh'),path.join(copy,'scripts/offline-checks.sh'));
  for (const name of ['package-lock.json','node_modules/.cx-lock']) fs.writeFileSync(path.join(copy,'container/mcp',name),'{}');
  for (const name of ['node','python3','npm','git','tmux']) fs.writeFileSync(path.join(bin,name),`#!/bin/bash\necho "${name} $*" >> "$CALLS"\n`,{mode:0o755});
  const calls=selected => {
    fs.writeFileSync(log,'');
    const result=spawnSync('bash',[path.join(copy,'scripts/offline-checks.sh'),selected],{encoding:'utf8',env:{PATH:bin+':'+process.env.PATH,CALLS:log}});
    assert.equal(result.status,0,selected+': '+result.stderr);
    return fs.readFileSync(log,'utf8').split('\n').filter(line => line && !line.startsWith('npm '));
  };
  const all=calls('all').sort(),split=parts.map((_,index) => calls(`${index+1}/${parts.length}`));
  assert.ok(all.length > 50 && split.every(commands => commands.length > 2));
  assert.deepEqual(split.flat().sort(),all);
  for (const wrong of ['0/4','5/4','1/3','01/4','x/4']) assert.equal(spawnSync('bash',[path.join(root,'scripts/offline-checks.sh'),wrong]).status,2);
});
console.log(`\n${checks} offline checks passed. Docker build/runtime and live login were not tested.`);
} finally {
  fs.rmSync(temp,{recursive:true,force:true});
}
