#!/usr/bin/env node
// One unattended queue in which nearly every issue meets a problem that stopped CX before 2.7.4, or that needs a person.
// Real: the scheduler, the workflows, Git and the worktrees. Simulated: GitHub, Codex and the clock. No network, no Docker.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {execFileSync, spawn, spawnSync} from 'node:child_process';

const here = import.meta.dirname, fixtures = path.join(here, 'fixtures/queue'), runtime = path.join(here, '../container/cx-workflow');
const ISSUES = {
  1: ['its worker and its reviewer lose the connection for a moment', {worker:['reconnects'], reviewer:['reconnects-slowly', 'reconnects']}],
  2: ['the provider has no capacity, a failed turn leaves a process, and answers contain other words', {preflight:['chatty'], author:['prose'], worker:['capacity'], reviewer:['detaches', 'prose']}, {after:1}],
  3: ['a reviewer commits its own test, and then leaves files on a branch of the owner', {reviewer:['commits', 'switches']}],
  4: ['a commit message closes other issues, and a review says what no comment may contain', {worker:['closes'], reviewer:['bad-words']}],
  5: ['a reviewer names another commit, and then has a very long finding', {reviewer:['wrong-head', 'long-finding']}],
  6: ['the change is tiny, a test server of the reviewer goes on, and the reviews forget to say whether the issue is complete', {worker:['tiny'], reviewer:['serves'], acceptance:['no-verdict']}],
  7: ['the last review does not find the whole issue complete, and no worker may start any more', {reviewer:['long-finding'], acceptance:'incomplete'}],
  8: ['it waits for that one', {}, {after:7}],
  9: ['the owner merges the pull request on GitHub', {reviewer:['owner-merges']}],
  10: ['the owner closes the pull request on GitHub', {reviewer:['owner-closes']}],
  11: ['its worker dies in the middle, and the coordinator calls the open files complete', {worker:['dies'], coordinator:[null, 'approves']}],
  12: ['the owner merges while a worker corrects a finding', {reviewer:['long-finding'], worker:[null, 'owner-merges']}],
  13: ['the change is tiny, and its reviewer finds the whole issue complete', {worker:['tiny'], reviewer:'complete'}],
  14: ['its worker dies after the commit of a correction, and the coordinator finds that complete', {reviewer:['long-finding'], worker:[null, 'commits-and-dies'], coordinator:[null, 'approves']}],
};
const world = {
  deletesBranches:true,
  issues:Object.entries(ISSUES).map(([number, [, does, {after} = {}]]) => ({number:Number(number), title:'Add Item ' + number, does,
    body:(after ? 'Depends on #' + after + '\n\n' : '') + 'Add `items/' + number + '.txt`.'})),
  refusals:[
    {method:'GET', path:'/pulls/\\d+$', status:401, after:9}, {method:'GET', path:'/pulls/\\d+$', status:403, after:30}, {method:'GET', path:'/issues/3$', status:404, after:2},
    {method:'POST', path:'/issues/\\d+/comments$', status:403, after:14},
    {method:'PUT', path:'/merge-async$', status:409}, {method:'PUT', path:'/merge-async$', status:502, after:1},  // Refused, and never arrived
    {method:'PATCH', path:'/issues/\\d+$', status:502}, {method:'PATCH', path:'/issues/\\d+$', status:502, after:2, done:true},  // Never arrived, and only the answer was lost
  ],
};
// The suite of the project writes a long log, a report and a file of the project.
const SUITE = `const fs = require('fs');
for (let line = 0; line < 6000; line++) console.log('x'.repeat(60));
fs.mkdirSync('test-results', {recursive:true});
fs.writeFileSync('test-results/report.txt', String(Date.now()));
fs.appendFileSync('lock.json', ' ');
`;

const top = fs.mkdtempSync(path.join(process.env.CX_TEST_TMP || os.tmpdir(), 'cx-queue-')), project = top + '/project', github = top + '/github', store = top + '/workflows';
const realGit = execFileSync('sh', ['-c', 'command -v git'], {encoding:'utf8'}).trim();
const env = {PATH:fixtures + ':' + process.env.PATH, HOME:top, TMPDIR:top, LANG:'C.UTF-8', GIT_CONFIG_GLOBAL:top + '/gitconfig', NODE_OPTIONS:'--require=' + JSON.stringify(fixtures + '/preload.cjs'),
  QUEUE_TEST_DIR:github, QUEUE_TEST_GIT:realGit, QUEUE_TEST_EPOCH:String(Date.now()), GH_TOKEN:'fixture-token',
  CX_WORKFLOW_HOME:store, CX_AGENT:'codex', CX_ACCOUNT:'fixture', CX_AUTH_MODE:'subscription', CX_BATCH_SERVICE:'cx-1-1/' + 'a'.repeat(32)};
const git = (...args) => execFileSync(realGit, ['-C', project, ...args], {env, encoding:'utf8'}).trim();
const cx = (args, input) => spawnSync(process.execPath, [runtime, ...args], {env, cwd:project, input, encoding:'utf8', timeout:60000});
const ask = body => new Promise((resolve, reject) => {
  const request = http.request({socketPath:github + '/gh.sock', method:'POST', path:'/__world'}, response => {
    const parts = [];
    response.on('data', part => parts.push(part));
    response.on('end', () => resolve(JSON.parse(Buffer.concat(parts))));
  });
  request.on('error', reject);
  request.end(JSON.stringify(body));
});
let server, batch, passed = 0;
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const plan = () => new Map(read(path.join(store, 'batches', batch, 'state.json')).plan.map(row => [row.issue, row]));
const child = number => read(path.join(store, plan().get(number).workflowId, 'state.json'));
const events = number => fs.readFileSync(path.join(store, plan().get(number).workflowId, 'events.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
const check = (name, run) => { run(); console.log('PASS ' + name); passed++; };
// The scheduler ends as soon as nothing can go on without a person or a recovery.
async function work(...args) {
  const log = fs.openSync(top + '/queue.log', 'a');
  const scheduler = spawn(process.execPath, [runtime, 'issues', ...args, '--supervised', '--authorize'], {env, cwd:project, stdio:['ignore', log, log]});
  const timer = setTimeout(() => scheduler.kill('SIGTERM'), 280000);
  await new Promise(resolve => scheduler.on('exit', resolve));
  clearTimeout(timer);
  fs.closeSync(log);
}
const states = () => Object.fromEntries([...plan()].map(([number, row]) => [number, row.outcome]));
const why = () => [...plan()].filter(([, row]) => row.outcome !== 'merged').map(([number, row]) => '#' + number + ' ' + row.outcome + ': ' + (row.workflowId ? child(number).error || child(number).question?.text : row.error)).join('\n');

try {
  fs.writeFileSync(env.GIT_CONFIG_GLOBAL, '[user]\n name = Fixture\n email = fixture@example.invalid\n[init]\n defaultBranch = main\n');
  for (const folder of ['items', '.github/workflows']) fs.mkdirSync(path.join(project, folder), {recursive:true});
  fs.mkdirSync(github, {mode:0o700});
  for (const [file, text] of Object.entries({'items/.keep':'', 'AGENTS.md':'# Rules\n\nBe careful.\n', 'lock.json':'{}', 'test.js':SUITE,
    '.github/workflows/test.yml':'on:\n  pull_request:\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n      - run: node test.js\n'}))
    fs.writeFileSync(path.join(project, file), text);
  git('init', '-q'); git('add', '-A'); git('commit', '-qm', 'Start');
  git('checkout', '-q', '-b', 'develop'); fs.writeFileSync(project + '/mine.txt', 'Work of the owner\n'); git('add', '-A'); git('commit', '-qm', 'Only here'); git('checkout', '-q', 'main');
  const mine = git('rev-parse', 'develop');
  git('remote', 'add', 'origin', 'https://github.com/sim/board.git');
  execFileSync(realGit, ['clone', '-q', '--bare', project, github + '/repo.git'], {env});
  fs.writeFileSync(github + '/world.json', JSON.stringify(world));
  server = spawn(process.execPath, [fixtures + '/github.mjs', github], {env:{...env, NODE_OPTIONS:''}, stdio:['ignore', 'pipe', 'inherit']});
  await new Promise(resolve => server.stdout.once('data', resolve));

  // The owner changes the instructions while the issues are in progress.
  const change = setInterval(() => {
    if (!fs.existsSync(store) || !fs.readdirSync(store).some(name => { try { return read(path.join(store, name, 'state.json')).implemented; } catch { return false; } })) return;
    clearInterval(change);
    fs.appendFileSync(project + '/AGENTS.md', 'Another rule.\n');
  }, 50);
  await work(...Object.keys(ISSUES), '--parallel', '--max', '4', '--owner', '{"dispatch":"independent","maxRounds":1}');
  clearInterval(change);
  batch = fs.readdirSync(store + '/batches')[0];

  check('a queue finishes every issue that needs no person, whatever happens to it', () => assert.deepEqual(states(),
    {1:'merged', 2:'merged', 3:'merged', 4:'merged', 5:'merged', 6:'merged', 7:'blocked', 8:'skipped', 9:'merged', 10:'blocked', 11:'needs-recovery', 12:'blocked', 13:'merged', 14:'needs-recovery'}, why()));
  let {log, issues, pulls} = await ask({});
  check('nothing is written twice, also after lost answers', () => {
    assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
    assert.equal(log.filter(row => row.kind === 'refused').length, world.refusals.length, 'Each refusal has to happen: ' + JSON.stringify(log.filter(row => row.kind === 'refused')));
    assert.deepEqual(issues.filter(row => row.state === 'closed').map(row => row.number), [1,2,3,4,5,6,9,13]);
  });
  check('without a clear verdict, nothing is merged and nothing that depends on it starts', () => {
    assert.ok(!log.some(row => row.kind === 'merged' && row.issue === 7));
    assert.match(child(7).question.text, /^The change passed the review, but it is not confirmed that issue #7 is complete, so CX has not merged it\. One requirement still lacks evidence\./);
    assert.ok(events(6).some(row => row.kind === 'verdict-unclear'));
    assert.equal(plan().get(8).workflowId, null);
    assert.deepEqual([6, 13].map(number => child(number).preset.smallChange), [{trigger:true, used:false}, {trigger:true, used:true}]);
  });
  check('a person who merges or closes a pull request on GitHub has the last word', () => {
    assert.deepEqual([child(9).status, child(9).github.merge.outside], ['completed', true]);
    assert.match(child(10).question.text, /^Pull request #\d+ was closed on GitHub without a merge\./);
    assert.match(child(12).question.text, /^Pull request #\d+ was merged on GitHub without the last work of CX: [a-f0-9]+ CX workflow/);
  });
  check('files of reviews and checks are kept aside and never reach a commit', () => {
    const main = execFileSync(realGit, ['--git-dir', github + '/repo.git', 'ls-tree', '-r', '--name-only', 'main'], {encoding:'utf8'});
    assert.doesNotMatch(main, /scratch-test|test-results|server\.log/);
    assert.equal(execFileSync(realGit, ['--git-dir', github + '/repo.git', 'show', 'main:lock.json'], {encoding:'utf8'}), '{}');
    assert.deepEqual([git('rev-parse', 'develop'), git('log', '--format=%s', '-1', 'develop')], [mine, 'Only here'], 'A branch of the owner never moves');
    assert.ok(events(3).some(row => row.kind === 'files-taken-back' && row.branch === 'refs/heads/develop' && /scratch-test/.test(row.files)));
  });
  check('a process of a review ends with it', () => {
    for (const name of ['detaches', 'serves']) assert.throws(() => process.kill(Number(fs.readFileSync(github + '/' + name, 'utf8')), 0), {code:'ESRCH'});
    assert.ok(events(2).some(row => row.kind === 'leftovers-stopped'));
  });
  check('words that close issues or look like a password stay out of GitHub', () => {
    const history = execFileSync(realGit, ['--git-dir', github + '/repo.git', 'log', '--format=%B', 'main'], {encoding:'utf8'});
    assert.doesNotMatch(history, /fix(es)? #/i);
    const review = pulls.find(row => /4-add-item/.test(row.ref)).comments.join('\n');
    assert.doesNotMatch(review, /secret1|fixes #1/);
    assert.match(review, /fixes issue #1/);
  });
  check('the next step uses the changed instructions', () => assert.ok(Object.keys(ISSUES).some(number => plan().get(Number(number)).workflowId && events(Number(number)).some(row => row.kind === 'instructions-changed'))));
  check('problems that pass are written down with their reason', () => {
    assert.ok(events(2).some(row => row.kind === 'turn-again' && /at capacity/.test(row.reason)));
    assert.ok([...plan().keys()].some(number => plan().get(number).workflowId && events(number).some(row => row.kind === 'step-again' && /401|403|404/.test(row.reason))));
    assert.ok([...plan().keys()].some(number => plan().get(number).workflowId && events(number).some(row => row.kind === 'github-write-absent')));
  });

  // What the supervisor and the owner do afterwards
  const control = (number, input, ...args) => cx(['batch-control', batch, 'stopped', args[0], plan().get(number).workflowId, ...args.slice(1)], input);
  for (const number of [11, 14]) {
    const recovered = control(number, undefined, 'recover', '--reconciled', '--continue');
    assert.equal(recovered.status, 0, recovered.stderr);
  }
  // The owner finishes one issue by hand, without a commit, and closes the other one on GitHub.
  fs.appendFileSync(child(7).worktree + '/items/7.txt', 'Written by the owner\n');
  await ask({close:12});
  const seen = control(12, JSON.stringify({...child(12).brief, decisions:[...child(12).brief.decisions, 'Question: ' + child(12).question.text + ' Answer of the owner: I closed it.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(seen.status, 0, seen.stderr);
  const {brief} = child(7), answered = control(7, JSON.stringify({...brief, decisions:[...brief.decisions, 'Question: ' + child(7).question.text + ' Answer of the owner: It is complete as it is.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(answered.status, 0, answered.stderr);
  await work('--resume', batch);
  ({log, issues, pulls} = await ask({}));
  check('an answer and a recovery finish the rest, each once', () => {
    assert.deepEqual(states(), {...Object.fromEntries(Object.keys(ISSUES).map(number => [number, 'merged'])), 10:'blocked'}, why());
    assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
    assert.equal(log.filter(row => row.kind === 'merged').length, 13);
    assert.ok(events(7).some(row => row.kind === 'commits-taken-over'));
    assert.ok(events(14).some(row => row.kind === 'commits-taken-over') && child(14).corrections === 1);
    assert.match(execFileSync(realGit, ['--git-dir', github + '/repo.git', 'show', 'main:items/7.txt'], {encoding:'utf8'}), /Written by the owner/);
    assert.deepEqual(issues.filter(row => row.state === 'open').map(row => row.number), [10]);
  });
  console.log(passed + ' queue checks passed; simulated GitHub, Codex and clock');
} catch (error) {
  console.error(error);
  if (batch) console.error(why());
  try { console.error(fs.readFileSync(top + '/queue.log', 'utf8').split('\n').slice(-15).join('\n')); } catch { /* It has not started. */ }
  process.exitCode = 1;
} finally {
  server?.kill();
  if (process.env.CX_QUEUE_TEST_KEEP) console.error('Kept ' + top); else fs.rmSync(top, {recursive:true, force:true});
}
