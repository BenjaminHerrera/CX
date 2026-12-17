#!/usr/bin/env node
// Real native adapters against loopback providers; no subscription/provider requests.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const {spawnSync} = require('node:child_process');
const {randomUUID} = require('node:crypto');
const {native, capabilities, captureIdentity, run, main} = require('../container/cx-workflow');

if (process.env.CX_NATIVE_WORKFLOW !== '1') {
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
const server = http.createServer((request, response) => handle(request, response).catch(error => {
  fixtureError ||= error;
  response.destroy();
}));

async function handle(request, response) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const body = JSON.parse(Buffer.concat(chunks).toString() || '{}');
  const reply = JSON.stringify({action:runtimeCase?.changed ? 'blocked' : 'wait',
    head:runtimeCase?.head || head, summary:'Native fixture review record', feedback:''});
  let commandTool;
  if (writeCase && !writeCase.dispatched && JSON.stringify(body).includes('CX_ACTUAL_WRITE_MARKER')) {
    const tools = (body.tools || []).flatMap(tool => tool.tools ?
      tool.tools.map(entry => ({...entry, namespace:tool.name})) : [tool]);
    commandTool = tools.find(tool => ['exec_command', 'shell_command', 'Bash'].includes(tool.name));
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
      message.content = [{type:'tool_use', id:'toolu_write', name:commandTool.name, input:{command:writeCase.command}}];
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
  return {id, revision:1, base:head, worktree:workspace, identity:captureIdentity(platform), active:{}, coordinator:null,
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

async function check(platform, endpoint) {
  const home = path.join(directory, platform);
  const workspace = path.join(home, 'project');
  const storage = path.join(home, 'workflows');
  fs.mkdirSync(workspace, {recursive:true, mode:0o700});
  fs.mkdirSync(storage, {mode:0o700});
  fs.writeFileSync(path.join(workspace, 'AGENTS.md'), 'CX_REQUIRED_PROJECT_AGENTS_MARKER\n');
  fs.writeFileSync(path.join(workspace, 'CLAUDE.md'), '@AGENTS.md\nCX_REQUIRED_CLAUDE_MARKER\n');
  assert.equal(spawnSync('git', ['init', '-q', workspace]).status, 0);
  const common = {HOME:home, CX_WORKFLOW_HOME:storage, DISABLE_AUTOUPDATER:'1', DISABLE_UPDATES:'1'};
  if (platform === 'codex') {
    fs.writeFileSync(path.join(home, 'config.toml'),
      `model_provider = "fixture"\nmodel = "fixture"\napproval_policy = "never"\nsandbox_mode = "read-only"\n` +
      `[model_providers.fixture]\nname = "CX Loopback Fixture"\nbase_url = "${endpoint}/v1"\n` +
      'env_key = "CX_FIXTURE_KEY"\nwire_api = "responses"\nsupports_websockets = false\n');
    replaceEnvironment({...common, CODEX_HOME:home, CX_FIXTURE_KEY:'disposable-fixture-key'});
  } else {
    replaceEnvironment({...common, CLAUDE_CONFIG_DIR:home, ANTHROPIC_API_KEY:'disposable-fixture-key',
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
  }
})().catch(error => {console.error(error.message); process.exitCode = 1;});
