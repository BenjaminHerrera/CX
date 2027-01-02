#!/usr/bin/env node
// Real native adapters against loopback providers; no subscription/provider requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {spawnSync} = require('node:child_process');
const {randomUUID} = require('node:crypto');
const {pathToFileURL} = require('node:url');
const {native, capabilities, captureIdentity, run, main} = require('../container/cx-workflow');
const workflowSessions = require('../container/cx-workflow-sessions.cjs');

if (process.env.CX_NATIVE_WORKFLOW !== '1') {
  // The simulated GitHub needs no native CLI, so it is always checked.
  const g={head:'a'.repeat(40),attempt:1,reads:[],seen:{}},repo='/repos/fixture/cx-workflow',ask=(reader,route)=>githubAnswer(g,repo+route,reader);
  const moment=reader=>[ask(reader,'/commits/'+g.head+'/status').state,ask(reader,'/commits/'+g.head+'/check-runs').check_runs[0].status,ask(reader,'/actions/runs').workflow_runs[0].run_attempt];
  for(const reader of ['workflow','watcher'])ask(reader,'/pulls/26');
  const before=moment('workflow');
  g.attempt=2;
  assert.deepEqual([before,moment('workflow')],[['pending','in_progress',1],['pending','in_progress',1]]);
  ask('workflow','/pulls/26');
  assert.deepEqual([moment('workflow'),moment('watcher')],[['success','completed',2],['pending','in_progress',1]]);
  console.log('SKIP native workflow: set CX_NATIVE_WORKFLOW=1 to use disposable homes and loopback providers.');
  process.exit(0);
}

const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'cx-workflow-native-'));
const originalEnvironment = {...process.env};
const requests = [];
let fixtureError;
const head = 'a'.repeat(40);
let runtimeCase;
let writeCase;
let githubCase;
const executableFixtures=[];
const server = http.createServer((request, response) => handle(request, response).catch(error => {
  fixtureError ||= error;
  response.destroy();
}));

// One query of a reader needs several requests. All of them show the same moment: a new attempt counts from the next query on,
// which begins with the pull request. Otherwise, a check could have ended in one answer and still run in the next.
function githubAnswer(g,route,reader) {
  const repo='/repos/fixture/cx-workflow';
  g.reads.push(route);
  if(route===repo+'/pulls/26')g.seen[reader]=g.attempt;
  const attempt=g.seen[reader]??=g.attempt,active=attempt===1;
  const check={id:100,name:'Fixture CI',head_sha:g.head,app:{id:10},
    status:active?'in_progress':'completed',conclusion:active?null:'success',started_at:'2026-01-01T00:00:00Z'};
  let value;
  if(route===repo)value={full_name:'fixture/cx-workflow'};
  else if(route===repo+'/git/ref/heads/native/github')value={object:{sha:g.head}};
  else if(route===repo+'/branches/main')value={protected:false};
  else if(route===repo+'/rules/branches/main')value=[];
  else if(route===repo+'/pulls/26')value={number:26,node_id:'PR_fixture',head:{sha:g.head,ref:'native/github',repo:{full_name:'fixture/cx-workflow'}},
    base:{ref:'main',sha:g.head},body:'Refs #25',draft:true,state:'open',merged:false,mergeable_state:'clean',html_url:'https://github.com/fixture/cx-workflow/pull/26'};
  else if(route===repo+'/issues/25')value={state:'open'};
  else if(route===repo+'/commits/'+g.head+'/status')value={sha:g.head,state:active?'pending':'success'};
  else if(route===repo+'/commits/'+g.head+'/statuses')value=[];
  else if(route===repo+'/commits/'+g.head+'/check-runs')value={check_runs:[check]};
  else if(route===repo+'/actions/runs')value={workflow_runs:[{id:50,workflow_id:1,run_attempt:attempt,head_sha:g.head,status:check.status,conclusion:check.conclusion,name:'Fixture CI'}]};
  else if(route===repo+'/actions/runs/50/jobs')value={jobs:[{...check,check_run_url:'https://api.github.com/repos/fixture/cx-workflow/check-runs/100'}]};
  else if(route.endsWith('/comments')||route.endsWith('/reviews'))value=[];
  else throw Error('Unexpected GitHub fixture route: '+route);
  return value;
}

async function handle(request, response) {
  if(request.url.startsWith('/repos/')) {
    assert.ok(githubCase, 'GitHub requests require an explicit fixture');
    assert.equal(request.method, 'GET', 'Native event fixture permits no GitHub writes');
    assert.equal(request.headers.authorization, 'Bearer disposable-github-credential');
    const url=new URL(request.url,'http://fixture'),route=decodeURIComponent(url.pathname);
    const value=githubAnswer(githubCase,route,request.headers['x-fixture-reader']||'watcher');
    response.setHeader('Content-Type','application/json');response.end(JSON.stringify(value));return;
  }
  const chunks = [];
  if(request.url.includes('messages'))assert.equal(request.headers['x-api-key'],'disposable-fixture-key','Managed Claude native calls use the selected disposable profile key');
  if(request.url.includes('responses'))assert.equal(request.headers.authorization,'Bearer disposable-fixture-key','Managed Codex native calls use the selected disposable provider');
  for await (const chunk of request) chunks.push(chunk);
  const body = JSON.parse(Buffer.concat(chunks).toString() || '{}');
  // Phase responsiveness: answer the workflow's coordinator in sequence and hold
  // its implementer turn and second review until the test releases them.
  const phases=runtimeCase?.phases,serialized=JSON.stringify(body);let phaseAction;
  if(phases&&serialized.includes(phases.marker)&&!request.url.includes('count_tokens')){
    const role=serialized.includes('role implementer.')?'implementer':serialized.includes('role coordinator.')?'coordinator':null;
    if(role==='coordinator'){phases.reviews++;phaseAction=phases.reviews===1?'implement':'approve';}
    const gate=role==='implementer'?phases.gates.implement:role==='coordinator'&&phases.reviews===2?phases.gates.review:null;
    if(gate&&!gate.done){gate.arrived=true;await gate.released;gate.done=true;}
  }
  const reply = JSON.stringify({action:phaseAction||runtimeCase?.finalAction || (runtimeCase?.changed ? 'blocked' : 'wait'),
    head:runtimeCase?.headOf?.() || runtimeCase?.head || head, summary:'Native fixture review record', feedback:''});
  let commandTool;
  if (writeCase && !writeCase.dispatched && serialized.includes(writeCase.marker || 'CX_ACTUAL_WRITE_MARKER') &&
    (!writeCase.marker || serialized.includes('role implementer.'))) {
    const tools = (body.tools || []).flatMap(tool => tool.tools ?
      tool.tools.map(entry => ({...entry, namespace:tool.name})) : [tool]);
    commandTool = writeCase.file && request.url.includes('messages') ? tools.find(tool => tool.name === 'Write') :
      tools.find(tool => ['exec_command', 'shell_command', 'Bash'].includes(tool.name));
    assert.ok(commandTool, 'Native CLI must expose a command tool for the write fixture: ' + tools.map(tool => tool.name).join(', '));
    writeCase.dispatched = true;
  }
  if (request.url.includes('count_tokens')) {
    response.setHeader('Content-Type', 'application/json');
    response.end('{"input_tokens":10}');
    return;
  }
  if (request.url.includes('messages')) {
    requests.push({platform:'claude', body});
    const message = {id:'msg_fixture', type:'message', role:'assistant', model:body.model,
      content:[{type:'text', text:reply}], stop_reason:'end_turn', stop_sequence:null,
      usage:{input_tokens:10, output_tokens:10}};
    if (commandTool) {
      message.content = [{type:'tool_use', id:'toolu_write', name:commandTool.name,
        input:commandTool.name === 'Write' ? {file_path:writeCase.file, content:writeCase.content} : {command:writeCase.command}}];
      message.stop_reason = 'tool_use';
    }
    if (!body.stream) {
      response.setHeader('Content-Type', 'application/json');
      response.end(JSON.stringify(message));
      return;
    }
    response.setHeader('Content-Type', 'text/event-stream');
    const event = (type, data) => response.write(`event: ${type}\ndata: ${JSON.stringify({type, ...data})}\n\n`);
    event('message_start', {message:{...message, content:[], stop_reason:null}});
    event('content_block_start', {index:0, content_block:commandTool ? {...message.content[0], input:{}} : {type:'text', text:''}});
    if (commandTool) event('content_block_delta', {index:0, delta:{type:'input_json_delta', partial_json:JSON.stringify(message.content[0].input)}});
    else event('content_block_delta', {index:0, delta:{type:'text_delta', text:reply}});
    event('content_block_stop', {index:0});
    event('message_delta', {delta:{stop_reason:message.stop_reason, stop_sequence:null}, usage:{output_tokens:10}});
    event('message_stop', {});
    response.end();
    return;
  }
  if (request.url.includes('responses')) {
    requests.push({platform:'codex', body});
    response.setHeader('Content-Type', 'text/event-stream');
    if (commandTool) {
      const args = commandTool.name === 'exec_command' ? {cmd:writeCase.command} : {command:writeCase.command};
      const item = {id:'fc_write', type:'function_call', call_id:'call_write', name:commandTool.name,
        namespace:commandTool.namespace, arguments:JSON.stringify(args), status:'completed'};
      const result = {id:'resp_write', object:'response', status:'in_progress', output:[]};
      for (const event of [
        {type:'response.created', response:result},
        {type:'response.output_item.added', output_index:0, item:{...item, arguments:'', status:'in_progress'}},
        {type:'response.function_call_arguments.delta', item_id:item.id, output_index:0, delta:item.arguments},
        {type:'response.output_item.done', output_index:0, item},
        {type:'response.completed', response:{...result, status:'completed', output:[item]}},
      ]) response.write('data: ' + JSON.stringify(event) + '\n\n');
      response.end();
      return;
    }
    const output = [{id:'msg_fixture', type:'message', role:'assistant', status:'completed',
      content:[{type:'output_text', text:reply, annotations:[]}]}];
    const events = [
      {type:'response.created', response:{id:'resp_fixture', object:'response', status:'in_progress', output:[]}},
      {type:'response.output_item.added', output_index:0, item:{...output[0], status:'in_progress', content:[]}},
      {type:'response.content_part.added', item_id:'msg_fixture', output_index:0, content_index:0,
        part:{type:'output_text', text:'', annotations:[]}},
      {type:'response.output_text.delta', item_id:'msg_fixture', output_index:0, content_index:0, delta:reply},
      {type:'response.output_item.done', output_index:0, item:output[0]},
      {type:'response.completed', response:{id:'resp_fixture', object:'response', status:'completed', output,
        usage:{input_tokens:10, output_tokens:10, total_tokens:20}}},
    ];
    for (const event of events) response.write('data: ' + JSON.stringify(event) + '\n\n');
    response.end();
    return;
  }
  response.setHeader('Content-Type', 'application/json');
  response.end('{}');
}

function replaceEnvironment(values) {
  for (const key of Object.keys(process.env)) delete process.env[key];
  Object.assign(process.env, Object.fromEntries(Object.entries(originalEnvironment).filter(([key]) =>
    !/^(CX_|CODEX|CLAUDE|ANTHROPIC|OPENAI|AWS|GOOGLE|GH_TOKEN|GITHUB_TOKEN)/.test(key))), values);
}

function state(platform, workspace, objective) {
  const id = randomUUID();
  fs.mkdirSync(path.join(process.env.CX_WORKFLOW_HOME, id), {mode:0o700});
  return {id, revision:1, base:head, worktree:workspace, identity:captureIdentity(platform), active:{id:randomUUID(),phase:'review'}, coordinator:null,
    decisions:'CX_ACCEPTED_PROJECT_DECISION', brief:{platform,
      model:platform === 'codex' ? 'fixture' : 'claude-sonnet-4-6',
      task:objective, objective, repository:workspace, base:head,
      scope:['Exercise native adapter context'], exclusions:['No provider access'],
      constraints:[], acceptance:['Context remains isolated'], decisions:['CX_ACCEPTED_PROJECT_DECISION'],
      actions:['implement'], checks:[]}};
}

function requestContaining(platform, marker, after) {
  const found = requests.slice(after).filter(row => row.platform === platform &&
    JSON.stringify(row.body).includes(marker));
  assert.ok(found.length, `${platform} request must reach loopback for ${marker}`);
  return JSON.stringify(found.at(-1).body);
}

function participantEvidence(workflow, platform, roles) {
  const root=process.env['CX_WORKFLOW_'+platform.toUpperCase()+'_HISTORY'];
  assert.ok(Array.isArray(workflow.sessions)&&workflow.sessions.length,'Native participants must be persisted');
  for(const role of roles)assert.ok(workflow.sessions.some(row=>row.role===role&&row.id),'Expected native '+role+' identity');
  for(const session of workflow.sessions.filter(row=>row.id)) {
    assert.equal(session.agent,platform);
    const record=JSON.parse(fs.readFileSync(path.join(root,'cx-workflow-owned',session.id+'.json')));
    assert.equal(record.workflowId,workflow.id);
    assert.equal(record.id,session.id);
    assert.equal(record.agent,platform);
    assert.throws(()=>workflowSessions.mutation(root,platform,[session.id]),/owned/,'Native history changes must honor workflow ownership');
  }
  assert.ok(workflow.sessions.some(row=>row.role==='coordinator'&&row.id===workflow.coordinator));
  const projection=JSON.parse(fs.readFileSync(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,workflow.id+'.json')));
  assert.equal(projection.context,process.env.CX_WORKFLOW_CONTEXT);
  assert.equal(projection.platform,platform);
  assert.equal(projection.status,workflow.status||'');
  assert.ok(projection.sessions.some(row=>row.id===workflow.coordinator));
  assert.ok(!JSON.stringify(projection).includes('disposable-fixture-key'),'Projection contains no fixture credentials');
  for(const name of fs.readdirSync(path.join(root,'cx-workflow-owned')).filter(name=>name.endsWith('.starting'))) {
    assert.notEqual(JSON.parse(fs.readFileSync(path.join(root,'cx-workflow-owned',name))).workflowId,workflow.id,'Successful native identity capture clears its starting guard');
  }
}

async function check(platform, endpoint) {
  const home = path.join(directory, platform);
  const workspace = path.join(home, 'project');
  const storage = path.join(home, 'workflows');
  fs.mkdirSync(workspace, {recursive:true, mode:0o700});
  fs.mkdirSync(storage, {mode:0o700});
  fs.writeFileSync(path.join(workspace, 'AGENTS.md'), 'CX_REQUIRED_PROJECT_AGENTS_MARKER\n');
  fs.writeFileSync(path.join(workspace, 'CLAUDE.md'), '@AGENTS.md\nCX_REQUIRED_CLAUDE_MARKER\n');
  assert.equal(spawnSync('git', ['init', '-q', workspace]).status, 0);
  const common = {HOME:home, CX_WORKFLOW_HOME:storage, DISABLE_AUTOUPDATER:'1', DISABLE_UPDATES:'1',
    CX_AGENT:platform,CX_ACCOUNT:'native-loopback-fixture',CX_AUTH_MODE:'api-key',
    CX_WORKFLOW_NATIVE_ADAPTER:path.resolve(__dirname,'../container/cx-agent'),
    CX_SKILLS_DIR:path.resolve(__dirname,'../container/skills'),
    CX_GUIDANCE_FILE:path.resolve(__dirname,'../container/cx-guidance.txt'),CX_PROJECT_ROOT:workspace,
    ['CX_WORKFLOW_'+platform.toUpperCase()+'_HISTORY']:home,
    CX_WORKFLOW_PROJECTION_DIR:path.join(home,'workflow-projection'),
    CX_WORKFLOW_CONTEXT:(platform==='codex'?'c':'d').repeat(64)};
  if (platform === 'codex') {
    fs.writeFileSync(path.join(home, 'config.toml'),
      `model_provider = "fixture"\nmodel = "fixture"\napproval_policy = "never"\nsandbox_mode = "read-only"\ndeveloper_instructions = "CX_SELECTED_PROFILE_DEVELOPER_INSTRUCTIONS"\n` +
      `[model_providers.fixture]\nname = "CX Loopback Fixture"\nbase_url = "${endpoint}/v1"\n` +
      'env_key = "CX_FIXTURE_KEY"\nwire_api = "responses"\nsupports_websockets = false\n');
    replaceEnvironment({...common, CODEX_HOME:home, CX_FIXTURE_KEY:'disposable-fixture-key'});
  } else {
    fs.writeFileSync(path.join(home,'api-key'),'disposable-fixture-key',{mode:0o600});
    replaceEnvironment({...common, CLAUDE_CONFIG_DIR:home,
      ANTHROPIC_BASE_URL:endpoint, CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:'1'});
  }
  const detected = await capabilities(platform);
  console.log(`${platform}: ${detected.version}`);
  const unrelated = state(platform, workspace, 'CX_UNRELATED_ISSUE_A_MARKER');
  await native(unrelated, 'coordinator', {head, brief:'CX_UNRELATED_PARENT_HISTORY_MARKER'});
  const workflow = state(platform, workspace, 'CX_FRESH_ISSUE_B_MARKER');
  let start = requests.length;
  const result = await native(workflow, 'coordinator', {head, handoff:'CX_ISSUE_B_FIRST_REVIEW'});
  assert.equal(result.action, 'wait');
  assert.ok(workflow.coordinator);
  assert.notEqual(workflow.coordinator, unrelated.coordinator);
  const first = requestContaining(platform, 'CX_ISSUE_B_FIRST_REVIEW', start);
  assert.ok(first.includes('CX_REQUIRED_PROJECT_AGENTS_MARKER'), 'Required project instructions reach native input');
  assert.ok(first.includes('CX_ACCEPTED_PROJECT_DECISION'));
  if(platform==='codex')assert.ok(first.includes('CX_SELECTED_PROFILE_DEVELOPER_INSTRUCTIONS'),'Managed workflow retains selected profile instructions');
  assert.ok(!first.includes('CX_UNRELATED_ISSUE_A_MARKER'));
  assert.ok(!first.includes('CX_UNRELATED_PARENT_HISTORY_MARKER'));
  const coordinatorId = workflow.coordinator;
  start = requests.length;
  await native(workflow, 'coordinator', {head, handoff:'CX_ISSUE_B_SECOND_REVIEW'});
  const continued = requestContaining(platform, 'CX_ISSUE_B_SECOND_REVIEW', start);
  assert.equal(workflow.coordinator, coordinatorId);
  assert.ok(continued.includes('CX_ISSUE_B_FIRST_REVIEW'), 'Coordinator resumes only its own issue context');
  assert.ok(!continued.includes('CX_UNRELATED_ISSUE_A_MARKER'));
  start = requests.length;
  await native(workflow, 'implementer', {head, feedback:'CX_FRESH_IMPLEMENTER_HANDOFF'});
  const implementer = requestContaining(platform, 'CX_FRESH_IMPLEMENTER_HANDOFF', start);
  assert.ok(!implementer.includes('CX_ISSUE_B_SECOND_REVIEW'), 'Implementer receives no coordinator conversation history');
  assert.ok(!implementer.includes('CX_UNRELATED_ISSUE_A_MARKER'));
  assert.ok(implementer.includes('CX_REQUIRED_PROJECT_AGENTS_MARKER'));
  participantEvidence(workflow,platform,['coordinator','implementer']);
  assert.equal(new Set(workflow.sessions.filter(row=>row.role==='coordinator').map(row=>row.id)).size,1);
  assert.ok(workflow.sessions.filter(row=>row.role==='implementer').every(row=>row.id!==workflow.coordinator));
  if (fixtureError) throw fixtureError;
  console.log(`PASS ${platform}: actual native initial input isolates Issue A/parent, retains instructions/decisions, resumes Issue B, and starts fresh implementer.`);

  // Start the production consumer, then change a real watched file while the
  // caller does no model work. The next native request must include its event.
  assert.equal(spawnSync('git', ['-C', workspace, '-c', 'user.name=CX Fixture',
    '-c', 'user.email=fixture@example.invalid', 'add', '.']).status, 0);
  assert.equal(spawnSync('git', ['-C', workspace, '-c', 'user.name=CX Fixture',
    '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'Native Fixture']).status, 0);

  const linkedWorktree = path.join(home, 'linked-worktree');
  assert.equal(spawnSync('git', ['-C', workspace, 'worktree', 'add', '-qb',
    'native-write', linkedWorktree, 'HEAD']).status, 0);
  const writing = state(platform, linkedWorktree, 'CX_ACTUAL_WRITE_MARKER');
  if (platform === 'codex') writing.brief.sandbox = 'danger-full-access';
  else {
    writing.brief.permissionMode = 'acceptEdits';
    fs.writeFileSync(path.join(home, 'settings.json'), JSON.stringify({permissions:{allow:['Bash']}}));
  }
  writeCase = {dispatched:false, command:"printf 'Native fixture write\\n' > NATIVE_WRITE.txt && git add NATIVE_WRITE.txt && git -c user.name='CX Fixture' -c user.email=fixture@example.invalid commit -qm 'Native Adapter Write' && printf CX_NATIVE_WRITE_DONE"};
  const beforeWrite = spawnSync('git', ['-C', linkedWorktree, 'rev-parse', 'HEAD'], {encoding:'utf8'}).stdout.trim();
  await native(writing, 'implementer', {head:beforeWrite, feedback:'Write and commit the disposable fixture only.'});
  assert.equal(writeCase.dispatched, true);
  assert.ok(fs.existsSync(path.join(linkedWorktree, 'NATIVE_WRITE.txt')),
    'Native write must execute; fixture tool result: ' + JSON.stringify(requests.at(-1).body.messages?.flatMap(row =>
      Array.isArray(row.content) ? row.content.filter(item => item.type === 'tool_result') : []) || []).slice(-2000));
  assert.equal(fs.readFileSync(path.join(linkedWorktree, 'NATIVE_WRITE.txt'), 'utf8'), 'Native fixture write\n');
  assert.notEqual(spawnSync('git', ['-C', linkedWorktree, 'rev-parse', 'HEAD'], {encoding:'utf8'}).stdout.trim(), beforeWrite);
  assert.equal(spawnSync('git', ['-C', linkedWorktree, 'status', '--porcelain'], {encoding:'utf8'}).stdout.trim(), '');
  assert.equal(fs.existsSync(path.join(workspace, 'NATIVE_WRITE.txt')), false, 'Original checkout is preserved');
  writeCase = undefined;
  console.log(`PASS ${platform}: real native command tool writes and commits a disposable local change under explicit fixture permissions.`);

  const actualHead = spawnSync('git', ['-C', workspace, 'rev-parse', 'HEAD'], {encoding:'utf8'}).stdout.trim();
  const watched = path.join(home, 'watched-event');
  fs.writeFileSync(watched, 'baseline');
  const consumer = state(platform, workspace, 'CX_RUNTIME_NATIVE_EVENT_MARKER');
  Object.assign(consumer, {base:actualHead, active:null, status:'ready', next:'review',
    pending:[], seen:[], corrections:0});
  consumer.brief.watch = ['file', '--path', watched, '--interval', '10', '--debounce', '0'];
  consumer.brief.base = actualHead;
  const statePath = path.join(storage, consumer.id, 'state.json');
  const watchPath = path.join(storage, consumer.id, 'watch.json');
  fs.writeFileSync(statePath, JSON.stringify(consumer));
  runtimeCase = {platform, changed:false, head:actualHead};
  const timeout = setTimeout(() => {main(['cancel', consumer.id]).catch(() => {});}, 35000);
  const running = run(consumer.id);
  try {
    await until(() => fs.existsSync(watchPath) && JSON.parse(fs.readFileSync(watchPath)).snapshot.initialized &&
      JSON.parse(fs.readFileSync(statePath)).status === 'waiting', 20000);
    const beforeQuiet = requests.length;
    await new Promise(resolve => setTimeout(resolve, 300));
    assert.equal(requests.length, beforeQuiet, 'Quiet waiting creates zero native model requests');
    runtimeCase.changed = true;
    fs.appendFileSync(watched, '\nnew external event');
    const outcome = await running;
    assert.equal(outcome.status, 'blocked');
    assert.ok(outcome.coordinator, 'Consumer retains a native coordinator identity');
    const delivered = requests.slice(beforeQuiet).filter(row => row.platform === platform);
    assert.equal(delivered.length, 1, 'One external change causes one coordinator continuation');
    assert.ok(JSON.stringify(delivered[0].body).includes('"changed"') ||
      JSON.stringify(delivered[0].body).includes('\\"changed\\"'), 'Actual native request includes cx-watch change');
    assert.ok(outcome.seen.length, 'Delivered event is durably recorded');
    console.log(`PASS ${platform}: production cx-watch event reaches production runtime and native resumed coordinator; quiet wait makes zero model requests.`);
  } finally {
    clearTimeout(timeout);
    if (JSON.parse(fs.readFileSync(statePath)).consumer) await main(['cancel', consumer.id]);
    await running;
    runtimeCase = undefined;
  }
  await checkGithub(platform,endpoint,home,workspace,storage,actualHead);
  await checkTerminalRelease(platform,workspace,storage,actualHead);
  await checkPhaseResponsiveness(platform,workspace,storage,actualHead);
  checkSkillDiscovery(platform,home);
  await checkDefaultWriter(platform,home,workspace,storage);
}

// The default (exec/print) implementer under ordinary edit permissions leaves its
// change uncommitted: Claude acceptEdits with no Bash pre-allowance only writes a
// file. The runtime records the successful result, commits exactly that path in
// the linked worktree, and the coordinator approves the new HEAD.
async function checkDefaultWriter(platform,home,workspace,storage) {
  const marker='CX_DEFAULT_WRITER_MARKER',linked=path.join(home,'default-writer');
  const gitIn=(cwd,args)=>{const result=spawnSync('git',['-C',cwd,...args],{encoding:'utf8'});assert.equal(result.status,0,result.stderr);return result.stdout.trim();};
  gitIn(workspace,['worktree','add','-qb','default-writer',linked,'HEAD']);
  gitIn(workspace,['config','user.name','CX Fixture']);gitIn(workspace,['config','user.email','fixture@example.invalid']);
  const before=gitIn(linked,['rev-parse','HEAD']),workflow=state(platform,linked,marker),statePath=path.join(storage,workflow.id,'state.json');
  Object.assign(workflow,{base:before,active:null,status:'ready',next:'review',pending:[],seen:[],corrections:0});
  workflow.brief.base=before;workflow.brief.repository=linked;
  if(platform==='codex')workflow.brief.sandbox='danger-full-access';
  else {workflow.brief.permissionMode='acceptEdits';fs.writeFileSync(path.join(home,'settings.json'),'{}');}
  fs.writeFileSync(statePath,JSON.stringify(workflow));
  writeCase={marker,dispatched:false,file:path.join(linked,'DEFAULT_WRITE.txt'),content:'Default writer\n',command:"printf 'Default writer\\n' > DEFAULT_WRITE.txt && printf CX_DEFAULT_WRITE_DONE"};
  runtimeCase={platform,headOf:()=>gitIn(linked,['rev-parse','HEAD']),phases:{marker,reviews:0,gates:{}}};
  try {
    const outcome=await run(workflow.id);
    assert.equal(writeCase.dispatched,true);
    assert.equal(outcome.status,'completed',outcome.error);
    const after=gitIn(linked,['rev-parse','HEAD']);
    assert.notEqual(after,before);assert.equal(outcome.accepted.head,after);
    assert.equal(outcome.lastRuntimeCommit.sha,after);assert.equal(outcome.lastRuntimeCommit.paths,1);
    assert.equal(gitIn(linked,['show','-s','--format=%an <%ae>',after]),'CX Fixture <fixture@example.invalid>');
    assert.equal(gitIn(linked,['show','--name-status','--format=',after]),'A\tDEFAULT_WRITE.txt');
    assert.equal(fs.readFileSync(writeCase.file,'utf8'),'Default writer\n');
    assert.equal(gitIn(linked,['status','--porcelain']),'');
    const events=fs.readFileSync(path.join(storage,workflow.id,'events.jsonl'),'utf8').split('\n').filter(Boolean).map(JSON.parse).map(row=>row.kind);
    assert.ok(events.indexOf('implementer-result')>=0&&events.indexOf('implementer-result')<events.indexOf('runtime-commit'),'Result recorded before the runtime commit');
    if(fixtureError)throw fixtureError;
    console.log(`PASS ${platform}: the default native implementer's uncommitted write (${platform==='claude'?'acceptEdits, no Bash allowance':'exec command, no commit'}) is committed by the runtime and the coordinator approves the new HEAD.`);
  } finally {writeCase=undefined;runtimeCase=undefined;}
}

// The owner's independent conversation stays responsive and isolated while the
// workflow is mid-implementation, mid-check and mid-review: each foreground turn
// completes while the workflow's own request or check is still held open.
async function checkPhaseResponsiveness(platform,workspace,storage,actualHead) {
  const marker='CX_PHASE_RESPONSIVENESS_MARKER',workflow=state(platform,workspace,marker),statePath=path.join(storage,workflow.id,'state.json');
  const release=path.join(storage,workflow.id+'-check-release'),started=path.join(storage,workflow.id+'-check-started');
  Object.assign(workflow,{base:actualHead,active:null,status:'ready',next:'review',pending:[],seen:[],corrections:0});
  workflow.brief.base=actualHead;workflow.brief.actions=['implement','check'];
  workflow.brief.checks=[{name:'Held phase check',argv:[process.execPath,'-e',"const fs=require('fs'),[release,started]=process.argv.slice(1),end=Date.now()+45000;fs.writeFileSync(started,'1');(function wait(){if(fs.existsSync(release))process.exit(0);if(Date.now()>end)process.exit(1);setTimeout(wait,50);})();",release,started]}];
  fs.writeFileSync(statePath,JSON.stringify(workflow));
  const gate=()=>{const value={arrived:false,done:false};value.released=new Promise(resolve=>{value.release=resolve;});return value;};
  runtimeCase={platform,head:actualHead,phases:{marker,reviews:0,gates:{implement:gate(),review:gate()}}};
  const gates=runtimeCase.phases.gates,timings={};
  const foreground=async(topic,stillHeld)=>{
    const other=state(platform,workspace,'CX_FOREGROUND_TOPIC_'+topic),before=requests.length,begun=Date.now();
    await native(other,'coordinator',{head:actualHead,handoff:'CX_FOREGROUND_'+topic});timings[topic]=Date.now()-begun;
    const input=requestContaining(platform,'CX_FOREGROUND_'+topic,before);
    assert.ok(!input.includes(marker),'Independent conversation receives no workflow history during '+topic);
    assert.ok(stillHeld(),'Workflow '+topic+' was still in progress when the independent turn completed');
  };
  const timeout=setTimeout(()=>{main(['cancel',workflow.id]).catch(()=>{});for(const value of Object.values(gates))value.release();fs.writeFileSync(release,'timeout');},90000);
  const running=run(workflow.id);
  try{
    await until(()=>gates.implement.arrived,40000);assert.equal(JSON.parse(fs.readFileSync(statePath)).active.phase,'implement');
    await foreground('IMPLEMENTATION',()=>!gates.implement.done);gates.implement.release();
    await until(()=>fs.existsSync(started),40000);assert.equal(JSON.parse(fs.readFileSync(statePath)).active.phase,'review');
    await foreground('CHECKS',()=>!fs.existsSync(release));fs.writeFileSync(release,'go');
    await until(()=>gates.review.arrived,40000);
    await foreground('REVIEW',()=>!gates.review.done);gates.review.release();
    const outcome=await running;
    assert.equal(outcome.status,'completed',outcome.error);assert.equal(outcome.checks[0].code,0);
    for(const row of requests.filter(row=>row.platform===platform&&JSON.stringify(row.body).includes(marker)))
      assert.ok(!JSON.stringify(row.body).includes('CX_FOREGROUND_'),'Workflow requests receive no foreground conversation history');
    if(fixtureError)throw fixtureError;
    console.log(`PASS ${platform}: independent native conversation stays responsive and isolated during implementation (${timings.IMPLEMENTATION} ms), checks (${timings.CHECKS} ms) and review (${timings.REVIEW} ms).`);
  }finally{clearTimeout(timeout);for(const value of Object.values(gates))value.release();if(!fs.existsSync(release))fs.writeFileSync(release,'cleanup');await running.catch(()=>{});runtimeCase=undefined;}
}

// The managed adapter links the packaged skill into the selected native profile,
// and the native CLI itself presents it to the model: its own provider requests
// carry the skill's name and description. Works from source or an extracted edition.
function checkSkillDiscovery(platform,home) {
  const packaged=fs.realpathSync(path.resolve(__dirname,'../container/skills/cx-workflow'));
  const linked=path.join(platform==='codex'?home:process.env.CLAUDE_CONFIG_DIR||path.join(home,'.claude'),'skills','cx-workflow');
  assert.equal(fs.realpathSync(linked),packaged,'Managed adapter links the packaged cx-workflow skill into the selected profile');
  const bodies=requests.filter(row=>row.platform===platform).map(row=>JSON.stringify(row.body));
  // Codex 0.180.0 lists skills by name and SKILL.md path; Claude presents the description.
  const presented=platform==='codex'?body=>/cx-workflow: \(file: [^)]*cx-workflow\/SKILL\.md\)/.test(body):body=>body.includes('cx-workflow')&&body.includes('Run a scoped, explicitly authorized local issue');
  assert.ok(bodies.some(presented),platform+' native requests must present the cx-workflow skill');
  console.log(`PASS ${platform}: the native CLI discovers the packaged cx-workflow skill from ${path.relative(path.resolve(__dirname,'..'),packaged)} and presents it to the model.`);
}

async function checkTerminalRelease(platform,workspace,storage,actualHead) {
  const workflow=state(platform,workspace,'CX_NATIVE_TERMINAL_RELEASE_MARKER');
  Object.assign(workflow,{base:actualHead,active:null,status:'ready',next:'review',pending:[],seen:[],corrections:0,implemented:true});
  workflow.brief.base=actualHead;
  fs.writeFileSync(path.join(storage,workflow.id,'state.json'),JSON.stringify(workflow));
  runtimeCase={platform,head:actualHead,finalAction:'approve'};
  try {
    const outcome=await run(workflow.id);
    assert.equal(outcome.status,'completed',outcome.error);
    assert.ok(outcome.sessions.some(row=>row.id===outcome.coordinator));
    const root=process.env['CX_WORKFLOW_'+platform.toUpperCase()+'_HISTORY'];
    for(const session of outcome.sessions.filter(row=>row.id)) {
      assert.ok(!fs.existsSync(path.join(root,'cx-workflow-owned',session.id+'.json')),'Completed native contexts release history ownership after process shutdown');
      workflowSessions.mutation(root,platform,[session.id])();
    }
    const projection=JSON.parse(fs.readFileSync(path.join(process.env.CX_WORKFLOW_PROJECTION_DIR,workflow.id+'.json')));
    assert.equal(projection.status,'completed');
    assert.equal(projection.notice.status,'completed');
    assert.equal(projection.delivery,'awaiting-user-interaction');
    console.log(`PASS ${platform}: native completion releases exact history claims after shutdown and persists a bounded pending notice.`);
  } finally {runtimeCase=undefined;}
}

async function checkGithub(platform,endpoint,home,workspace,storage,actualHead) {
  // Both production transports stay in the fixture: gh is a verified executable,
  // and the real watcher's API fetches are redirected before network access.
  const executableRoot=process.env.CX_TEST_TMP||(fs.existsSync('/cx-env')?'/cx-env':os.tmpdir());
  const bin=fs.mkdtempSync(path.join(executableRoot,'cx-native-gh-'));executableFixtures.push(bin);
  const gh=path.join(bin,'gh'),redirect=path.join(bin,'redirect.mjs');
  fs.writeFileSync(redirect,`const original=globalThis.fetch;
globalThis.fetch=(input,options)=>{
 const u=new URL(typeof input==='string'||input instanceof URL?input:input.url);
 if(u.origin==='https://api.github.com'){
  if(!u.pathname.startsWith('/repos/fixture/cx-workflow'))throw Error('Unexpected GitHub fixture target');
  return original(new URL(u.pathname+u.search,process.env.CX_NATIVE_FIXTURE_ENDPOINT),options);
 }
 if(u.hostname!=='127.0.0.1')throw Error('External network forbidden by native fixture');
 return original(input,options);
};\n`);
  fs.writeFileSync(gh,`#!/usr/bin/env node
if(process.argv.includes('--version')){console.log('gh native-loopback-fixture');process.exit();}
const a=process.argv.slice(2),i=a.indexOf('--method'),method=i<0?'GET':a[i+1];
if(method!=='GET')throw Error('Fixture forbids GitHub writes');
const route=a.find(x=>x.startsWith('/repos/fixture/cx-workflow'));
if(!route)throw Error('Unexpected gh fixture arguments');
fetch(new URL(route,process.env.CX_NATIVE_FIXTURE_ENDPOINT),{headers:{Authorization:'Bearer disposable-github-credential','X-Fixture-Reader':'workflow'}})
 .then(async r=>{const body=await r.text();process.stdout.write('HTTP/1.1 '+r.status+' Fixture\\r\\nContent-Type: application/json\\r\\n\\r\\n'+body);if(!r.ok)process.exitCode=1;})
 .catch(()=>{process.stderr.write('Fixture transport failed\\n');process.exitCode=1;});
`,{mode:0o700});
  const verified=spawnSync(gh,['--version'],{encoding:'utf8'});
  assert.equal(verified.status,0,'Fake gh must be executable; never fall through to real credentials');
  assert.match(verified.stdout,/native-loopback-fixture/);
  const saved={PATH:process.env.PATH,NODE_OPTIONS:process.env.NODE_OPTIONS,GH_TOKEN:process.env.GH_TOKEN,CX_NATIVE_FIXTURE_ENDPOINT:process.env.CX_NATIVE_FIXTURE_ENDPOINT};
  process.env.PATH=bin+path.delimiter+process.env.PATH;
  process.env.NODE_OPTIONS=(saved.NODE_OPTIONS?saved.NODE_OPTIONS+' ':'')+'--import='+pathToFileURL(redirect).href;
  process.env.GH_TOKEN='disposable-github-credential';process.env.CX_NATIVE_FIXTURE_ENDPOINT=endpoint;
  const consumer=state(platform,workspace,'CX_NATIVE_GITHUB_CI_EVENT_MARKER');
  Object.assign(consumer,{base:actualHead,active:null,status:'ready',next:'review',pending:[],seen:[],corrections:0});
  consumer.brief.base=actualHead;
  consumer.brief.github={repository:'fixture/cx-workflow',branch:'native/github',baseBranch:'main',pr:26,issue:25,requiredChecks:[{context:'Fixture CI',appId:10}]};
  consumer.brief.watch=['github','--repo','fixture/cx-workflow','--pr','26','--issue','25','--interval','10','--debounce','0'];
  const statePath=path.join(storage,consumer.id,'state.json'),watchPath=path.join(storage,consumer.id,'watch.json');
  fs.writeFileSync(statePath,JSON.stringify(consumer));
  githubCase={head:actualHead,attempt:1,reads:[],seen:{}};runtimeCase={platform,head:actualHead,changed:false};
  const timeout=setTimeout(()=>{main(['cancel',consumer.id]).catch(()=>{});},50000);
  const running=run(consumer.id);
  try{
    await until(()=>fs.existsSync(watchPath)&&JSON.parse(fs.readFileSync(watchPath)).snapshot.initialized&&JSON.parse(fs.readFileSync(statePath)).status==='waiting',25000);
    let before=requests.length;
    await new Promise(resolve=>setTimeout(resolve,600));
    assert.equal(requests.length,before,'Quiet GitHub waiting must create zero native model calls');
    const foreground=state(platform,workspace,'CX_CONCURRENT_FOREGROUND_OTHER_TOPIC');
    await native(foreground,'coordinator',{head:actualHead,handoff:'CX_FOREGROUND_DISCUSSION_WHILE_GITHUB_WAITS'});
    const foregroundInput=requestContaining(platform,'CX_FOREGROUND_DISCUSSION_WHILE_GITHUB_WAITS',before);
    assert.ok(!foregroundInput.includes('CX_NATIVE_GITHUB_CI_EVENT_MARKER'),'Independent foreground conversation receives no workflow history');
    const waiting=JSON.parse(fs.readFileSync(statePath));
    assert.equal(waiting.status,'waiting');
    participantEvidence(waiting,platform,['coordinator']);
    assert.ok(waiting.consumer&&waiting.watcher,'Workflow consumer and watcher remain alive during unrelated native conversation');
    assert.notEqual(foreground.coordinator,waiting.coordinator);
    before=requests.length;
    githubCase.attempt=2;runtimeCase.changed=true;
    const outcome=await running;
    assert.equal(outcome.status,'blocked',outcome.error);
    participantEvidence(outcome,platform,['coordinator']);
    assert.equal(outcome.github.snapshot.head,actualHead);
    assert.equal(outcome.github.snapshot.checks.actions[0].attempt,2);
    assert.ok(outcome.github.snapshot.checks.successful);
    const delivered=requests.slice(before).filter(row=>row.platform===platform);
    assert.equal(delivered.length,1,'CI generation change must produce one coordinator continuation');
    const input=JSON.stringify(delivered[0].body);
    assert.ok(!input.includes('CX_CONCURRENT_FOREGROUND_OTHER_TOPIC'),'Workflow continuation receives no foreground conversation history');
    assert.ok(input.includes(actualHead),'Actual native request receives authoritative full head');
    assert.match(input,/attempt[^0-9]{0,8}2/,'Actual native request receives current Actions attempt');
    assert.ok(outcome.seen.length,'GitHub change is recorded durably');
    if(fixtureError)throw fixtureError;
    console.log(`PASS ${platform}: unrelated native conversation stays isolated during GitHub wait; real CI rerun resumes coordinator with full head/current attempt and zero quiet model calls.`);
  }finally{
    clearTimeout(timeout);
    if(JSON.parse(fs.readFileSync(statePath)).consumer)await main(['cancel',consumer.id]);
    await running;
    githubCase=undefined;runtimeCase=undefined;
    for(const [key,value]of Object.entries(saved)){if(value===undefined)delete process.env[key];else process.env[key]=value;}
  }
}

async function until(condition, milliseconds) {
  const deadline = Date.now() + milliseconds;
  while (Date.now() < deadline) {
    if (condition()) return;
    await new Promise(resolve => setTimeout(resolve, 25));
  }
  throw Error('Native runtime fixture did not reach its wait state');
}

(async () => {
  try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const endpoint = `http://127.0.0.1:${server.address().port}`;
    for (const platform of ['codex', 'claude']) await check(platform, endpoint);
    console.log('Native loopback fixture only; subscription entitlement, Docker, SSH and idle-parent UI delivery are not established.');
  } finally {
    for (const key of Object.keys(process.env)) delete process.env[key];
    Object.assign(process.env, originalEnvironment);
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    fs.rmSync(directory, {recursive:true, force:true});
    for(const fixture of executableFixtures)fs.rmSync(fixture,{recursive:true,force:true});
  }
})().catch(error => {console.error(error.message); process.exitCode = 1;});
