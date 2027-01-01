#!/usr/bin/env node
// One unattended queue in which nearly every issue meets a problem that stopped CX before 2.7.4, or that needs a person.
// Real: the scheduler, the workflows, Git and the worktrees. Simulated: GitHub, Codex and the clock. No network, no Docker.
// With the argument "marathon", one issue needs more than 60 rounds, with an update, a killed queue and the limit of a day in between.
// With the argument "saved", a queue has ended with a question, and its answer waits for an issue in another repository.
// With the argument "machines", GitHub gives the checks of some issues no machine for a while, as if the included minutes were used up.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import http from 'node:http';
import {execFileSync, spawn, spawnSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import parent from '../container/cx-workflow-parent.cjs';

const here = import.meta.dirname, fixtures = path.join(here, 'fixtures/queue'), runtime = path.join(here, '../container/cx-workflow');
const MACHINES = process.argv[2] === 'machines', SAVED = process.argv[2] === 'saved', MARATHON = process.argv[2] === 'marathon', ROUNDS = 62, SPEED = 120;
const ISSUES = MARATHON ? {
  1: ['its reviewers find something new again and again', {reviewer:Array(ROUNDS).fill('new-findings')}], 2: ['it has nothing to do with that', {}], 3: ['it waits for the first one', {}, {after:1}],
} : SAVED ? {1:['it asks for something that only the owner knows, and its reviewer quotes the answer', {author:['needs-device'], reviewer:['quotes']}]} : MACHINES ? {
  1: ['its checks get a machine only the third time', {}],
  2: ['it has nothing to do with that', {}], 3: ['the same', {}], 4: ['the same', {}], 5: ['the same', {}],
  6: ['it waits for the first one', {}, {after:1}],
} : {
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
  15: ['its reviewer wants something verified, and the worker finds nothing to change', {reviewer:['asks'], worker:[null, 'verifies']}],
  16: ['the same, but reviewer and worker do not agree', {reviewer:['asks', 'asks'], worker:[null, 'verifies']}],
  17: ['the worker answers without a commit, and the next reviewer finds something else that no worker has seen', {reviewer:['asks', 'finds-more'], worker:[null, 'verifies']}],
  19: ['the same, and the owner sends a new brief right before the question', {reviewer:['asks', 'asks'], worker:[null, 'verifies']}],
  18: ['it demands something that no worker can deliver', {author:['needs-device', 'needs-device']}],
  20: ['its planner asks with the words that CX has for a limit', {author:'forges'}],
  14: ['its worker dies after the commit of a correction, and the coordinator finds that complete', {reviewer:['long-finding'], worker:[null, 'commits-and-dies'], coordinator:[null, 'approves']}],
  21: ['the same, but its worker runs out of time', {reviewer:['long-finding'], worker:[null, 'commits-and-hangs'], coordinator:[null, 'approves']}],
};
const world = {
  deletesBranches:true,
  ...(MACHINES && {withoutMachine:{1:2}}),
  issues:Object.entries(ISSUES).map(([number, [, does, {after} = {}]]) => ({number:Number(number), title:'Add Item ' + number, does,
    body:(after ? 'Depends on #' + after + '\n\n' : '') + (number === '18' ? 'Use the result of #2 and of other/app#5.\n\n' : '') + 'Add `items/' + number + '.txt`.'})),
  refusals:MACHINES || MARATHON || SAVED ? [] : [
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
  QUEUE_TEST_DIR:github, QUEUE_TEST_GIT:realGit, QUEUE_TEST_EPOCH:String(Date.now()), ...((MACHINES || MARATHON || SAVED) && {QUEUE_TEST_SPEED:String(SPEED)}), CX_ENGINE:'a'.repeat(16), GH_TOKEN:'fixture-token',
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
let server, batch, scheduler, passed = 0;
const read = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const plan = () => new Map(read(path.join(store, 'batches', batch, 'state.json')).plan.map(row => [row.issue, row]));
const child = number => read(path.join(store, plan().get(number).workflowId, 'state.json'));
const events = number => fs.readFileSync(path.join(store, plan().get(number).workflowId, 'events.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
// What a Git command leaves behind that was killed a while ago, or has still been alive right now
const gitLock = (number, age = 'old') => {
  const {worktree} = child(number), file = path.resolve(worktree, execFileSync(realGit, ['-C', worktree, 'rev-parse', '--git-path', 'index.lock'], {encoding:'utf8'}).trim());
  fs.writeFileSync(file, 'half an index');
  const at = age === 'old' ? 1 : Date.now() / 1000 + 86400;
  fs.utimesSync(file, at, at);
  return file;
};
const check = (name, run) => { run(); console.log('PASS ' + name); passed++; };
// The scheduler ends as soon as nothing can go on without a person or a recovery.
async function work(...args) {
  const log = fs.openSync(top + '/queue.log', 'a');
  scheduler = spawn(process.execPath, [runtime, 'issues', ...args, '--supervised', '--authorize'], {env, cwd:project, stdio:['ignore', log, log]});
  const timer = setTimeout(() => scheduler.kill("SIGTERM"), Number(process.env.CX_QUEUE_TEST_LIMIT) || 280000);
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

  if (MARATHON) {
    const tell = value => fs.writeFileSync(path.join(store, 'batches', batch, 'add-' + randomUUID() + '.json'), JSON.stringify(value));
    const clock = () => Math.round(Number(env.QUEUE_TEST_EPOCH) + (Date.now() - Number(env.QUEUE_TEST_EPOCH)) * SPEED);
    const when = (corrections, phase, run) => {  // Once, as soon as the first issue has got that far
      const timer = setInterval(() => {
        try { batch ||= fs.readdirSync(store + '/batches')[0]; const state = child(1); if (state.corrections < corrections || state.active?.phase !== phase) return; } catch { return; }
        clearInterval(timer);
        run();
      }, 20);
    };
    let told, rest;
    // While the first issue works, the queue has used up what the owner allows for one day. Later, during a review that has already
    // decided the next correction, the owner lowers the limits below what the issue has used.
    when(3, 'implement', () => { told = clock(); rest = told + 40 * 60000; tell({rest:new Date(rest).toISOString()}); });
    when(12, 'review', () => tell({limits:{tier:'standard'}}));
    await work(...Object.keys(ISSUES), '--parallel', '--max', '1', '--owner', '{"dispatch":"independent"}', '--limits', 'extended');
    check('no step begins before the next day, also not of an issue that works', () => {
      const between = events(1).filter(row => row.kind === 'action-start' && Date.parse(row.at) > told + 90000 && Date.parse(row.at) < rest);
      assert.deepEqual(between.map(row => row.phase + ' ' + row.at), []);
      assert.ok(events(1).some(row => row.kind === 'action-start' && Date.parse(row.at) >= rest));
    });
    check('lower limits end an issue with a question, never in the middle, and the queue goes on with the others', () => {
      const one = child(1);
      assert.deepEqual(states(), {1:'blocked', 2:'merged', 3:'skipped'}, why());
      assert.match(one.question.text, /^Correction round limit reached \(1[23] used, limit 10\)/);
      assert.deepEqual([one.brief.limits.tier, one.tier, one.question.raise], ['extended', 'standard', ['extended', 'marathon']]);
      assert.ok(!events(1).some(row => ['step-again', 'error'].includes(row.kind)), JSON.stringify(events(1).filter(row => ['step-again', 'error'].includes(row.kind))));
    });
    // The owner gives this one more room again, although the queue has ended. The highest limits arrive in the very step that would
    // stop at the old ones.
    const first = randomUUID(), second = randomUUID(), replied = reply => read(path.join(store, 'batches', batch, 'reply-' + reply + '.json'))[1];
    tell({limits:{issues:{1:'extended'}}, reply:first});
    when(25, 'review', () => tell({limits:{issues:{1:'marathon'}}, reply:second}));
    // In the middle of a step, another version of CX is installed. Later, the queue is killed during a review.
    when(40, 'implement', () => { tell({move:'a'.repeat(16)}); env.CX_ENGINE = 'b'.repeat(16); });
    await work('--resume', batch);
    check('with higher limits it goes on by itself, also if they arrive during its last step', () => {
      assert.deepEqual([replied(first), replied(second)], [{ok:true, tier:'extended', when:'now'}, {ok:true, tier:'marathon', when:'from its next step on'}]);
      assert.ok(child(1).corrections >= 40);
    });
    check('it moves to another version between two rounds', () => {
      const state = child(1);
      assert.ok(state.idleStop && state.corrections < ROUNDS, state.status + ' ' + state.corrections);
      assert.equal(state.tier, 'marathon');
    });
    // Everything in the container ends at once, as after a crash of the computer.
    when(50, 'review', () => {
      for (const pid of fs.readdirSync('/proc').filter(name => /^\d+$/.test(name) && +name !== server.pid)) try {
        if (fs.readFileSync('/proc/' + pid + '/environ', 'latin1').includes(top)) process.kill(+pid, 'SIGKILL');
      } catch { /* It belongs to somebody else, or has ended. */ }
    });
    await work('--resume', batch);
    assert.equal(child(1).active.phase, 'review');
    const lock = gitLock(1);  // It hit a Git command (#175).
    const recovered = cx(['batch-control', batch, 'stopped', 'recover', child(1).id, '--reconciled', '--continue']);
    assert.equal(recovered.status, 0, recovered.stderr);
    assert.ok(!fs.existsSync(lock) && events(1).some(row => row.kind === 'git-lock-removed'));
    await work('--resume', batch);
    const {log, issues} = await ask({}), one = child(1);
    check('it finishes after more than 60 rounds, and then what waited for it', () => {
      assert.deepEqual(states(), {1:'merged', 2:'merged', 3:'merged'}, why());
      // The same commit gets a second review after a limit was raised, and the killed one may have counted for the simulation.
      assert.ok(one.corrections >= ROUNDS - 3 && one.corrections <= ROUNDS && one.preset.ledger.length >= (ROUNDS - 1) * 4, one.corrections + ' corrections, ' + one.preset.ledger.length + ' findings');
      assert.ok(one.preset.ledger.every(row => row.status === 'fixed-with-evidence'));
    });
    check('nothing happens twice', () => {
      assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
      assert.equal(issues.find(row => row.number === 1).turns.worker, one.corrections + 1);
    });
    check('it stays cheap: neither its record nor what an assistant has to read grows without an end', () => {
      const prompts = fs.readFileSync(github + '/prompts.log', 'utf8').trim().split('\n').map(line => line.split(' ')).filter(([, issue]) => issue === '1').map(([role, , size]) => [role, +size]);
      const largest = Math.max(...prompts.map(([, size]) => size)), size = fs.statSync(path.join(store, one.id, 'state.json')).size;
      console.log('  largest prompt ' + largest + ' characters, record ' + size + ' bytes, ' + events(1).length + ' events, ' + one.github.watchSeen.length + ' hints');
      assert.ok(largest < 120000, 'prompt ' + largest);
      assert.ok(size < 2 * 1024 * 1024, 'record ' + size);
    });
    console.log(passed + ' queue checks passed; one issue with ' + ROUNDS + ' rounds');
  } else if (SAVED) {
    const state = () => read(path.join(store, 'batches', batch, 'state.json')), sha = 'c'.repeat(40);
    const tell = value => fs.writeFileSync(path.join(store, 'batches', batch, 'add-' + randomUUID() + '.json'), JSON.stringify(value));
    await work('1', '--parallel', '--max', '1', '--owner', '{"dispatch":"independent","maxRounds":1}');
    batch = fs.readdirSync(store + '/batches')[0];
    assert.deepEqual([state().status, child(1).status], ['finished', 'blocked']);
    await ask({elsewhere:{'other/app#9':{state:'open'}}});
    tell({watch:['other/app#9']});
    // The other issue needs much longer than one look.
    let looks = 0, line;
    const world = setInterval(async () => {
      try {
        const row = state().watched?.rows[0];
        looks = (await ask({})).log.filter(entry => entry.kind === 'watched').length;
        if (row?.mark === 'open' && looks >= 3) await ask({elsewhere:{'other/app#9':{state:'closed', pulls:[{number:12, title:'Add it', body:'Refs #9', headRefName:'cx-workflow/9-add-it', baseRefName:'release/secret-customer', commit:sha}]}}});
        if (row?.mark === 'done') { clearInterval(world); line = row.line; tell({watch:[]}); }
      } catch { /* It is being written. */ }
    }, 20);
    await work('--resume', batch);
    clearInterval(world);
    check('a queue that had ended runs as long as a saved answer waits, and looks again', () => {
      assert.ok(looks >= 3, looks + ' looks');
      assert.equal(line, 'other/app#9: issue, closed as completed on 2027-01-01. Merged pull request: other/app#12 merged on 2027-01-01 (commit ' + sha + ')');
      assert.deepEqual([state().status, state().watch], ['finished', []]);
    });
    const {id, brief, question} = child(1);
    const answered = cx(['batch-control', batch, 'stopped', 'revise', id, '--brief-stdin', '--authorize', '--continue'],
      JSON.stringify({...brief, decisions:[...brief.decisions, 'Question: ' + question.text + ' Answer of the owner: Go on. (Added by CX: ' + line + '.)']}));
    assert.equal(answered.status, 0, answered.stderr);
    await work('--resume', batch);
    const {pulls, issues} = await ask({}), comments = await new Promise((resolve, reject) => http.get({socketPath:github + '/gh.sock', path:'/repos/sim/board/issues/1/comments?per_page=100'}, response => {
      const parts = [];
      response.on('data', part => parts.push(part));
      response.on('end', () => resolve(JSON.parse(Buffer.concat(parts)).map(row => row.body)));
    }).on('error', reject));
    check('the workers know the answer, and nothing about another repository gets into a comment', () => {
      assert.deepEqual([states(), issues[0].state], [{1:'merged'}, 'closed'], why());
      assert.ok(child(1).brief.decisions.some(text => text.includes(sha)));
      assert.equal(pulls[0].title, 'Add Item 1 After (another repository)');
      const review = pulls[0].comments.join('\n'), all = [pulls[0].title, pulls[0].body, review, ...comments].join('\n');
      assert.match(review, /The brief says: .*Answer of the owner: Go on\. \(Added by CX: \(another repository\): issue, closed as completed on 2027-01-01\. Merged pull request: \(another repository\) merged on 2027-01-01 \(commit \(a commit\)\)\.\)/);
      assert.doesNotMatch(all, /other\/app|cccc|secret-customer/);
      assert.match(comments.join('\n'), /Go on\./);
    });
    console.log(passed + ' queue checks passed; an answer that waits');
  } else if (MACHINES) {
    // While the first issue waits and another one is in the middle of a step, a new version of CX is installed.
    const move = setInterval(() => {
      try {
        batch ||= fs.readdirSync(store + '/batches')[0];
        const running = Object.keys(ISSUES).map(Number).filter(number => plan().get(number).workflowId && child(number).active?.phase === 'implement');
        if (child(1).status !== 'waiting' || !child(1).github.again || !running.length) return;
        fs.writeFileSync(path.join(store, 'batches', batch, 'add-' + randomUUID() + '.json'), JSON.stringify({move:'a'.repeat(16)}));
        env.CX_ENGINE = 'b'.repeat(16);
        clearInterval(move);
      } catch { /* It has not started yet. */ }
    }, 30);
    await work(...Object.keys(ISSUES), '--parallel', '--max', '1', '--owner', '{"dispatch":"independent","maxRounds":1}');
    clearInterval(move);
    const between = read(path.join(store, 'batches', batch, 'state.json'));
    check('a queue ends between two steps when it moves to another version', () => {
      assert.equal(between.moving, true);
      assert.equal(between.engine, 'a'.repeat(16));
      assert.ok(!Object.keys(ISSUES).some(number => plan().get(Number(number)).outcome === 'needs-recovery'), why());
      assert.ok(child(1).idleStop);
    });
    // It ended between two steps, but in the middle of a Git command. No step was open, so nobody recovers this issue.
    const lock = gitLock(1);
    // A request that nobody has read is no reason to stop the new version.
    fs.writeFileSync(path.join(store, 'batches', batch, 'add-' + randomUUID() + '.json'), JSON.stringify({move:'a'.repeat(16)}));
    // An answer of the owner waits for an issue of this queue and for one in another repository. The queue looks, and does not end before that.
    const tell = value => fs.writeFileSync(path.join(store, 'batches', batch, 'add-' + randomUUID() + '.json'), JSON.stringify(value)), sha = 'c'.repeat(40), seen = [];
    await ask({elsewhere:{'other/app#9':{state:'open'}}});
    tell({watch:['#1', 'other/app#9', 'not a name', '#1']});
    const watch = setInterval(async () => {
      try {
        const {watched, plan:rows} = read(path.join(store, 'batches', batch, 'state.json')), marks = watched?.rows.map(row => row.mark).join();
        if (!marks || seen.at(-1)?.marks === marks) return;
        seen.push({marks, rows:watched.rows, left:rows.filter(row => row.outcome !== 'merged').length});
        if (marks === 'done,open') setTimeout(() => ask({elsewhere:{'other/app#9':{state:'closed', pulls:[{number:12, title:'Add it', body:'Refs #9', headRefName:'cx-workflow/9-add-it', commit:sha}]}}}), 1500);
        if (marks === 'done,done') { clearInterval(watch); tell({watch:[]}); }
      } catch { /* It is being written. */ }
    }, 20);
    await work('--resume', batch);
    clearInterval(watch);
    const {log, issues} = await ask({}), one = child(1), order = log.filter(row => row.kind === 'merged').map(row => row.issue);
    check('a queue goes on while one issue has no machine, and finishes that one as well', () => assert.deepEqual(states(), Object.fromEntries(Object.keys(ISSUES).map(number => [number, 'merged'])), why()));
    check('a Git lock from between two steps stops nothing', () => assert.ok(!fs.existsSync(lock) && events(1).some(row => row.kind === 'git-lock-removed')));
    check('the issue gives its place away, although only one may work', () => assert.ok(order.indexOf(1) >= 2 && order.indexOf(6) > order.indexOf(1), order.join()));
    check('it costs no correction, and no review for each merge of the others', () => {
      assert.deepEqual([one.corrections, one.question], [0, undefined]);
      assert.ok(issues.find(row => row.number === 1).turns.reviewer <= 2, JSON.stringify(issues[0]));
    });
    check('the queue finds out when everything is merged that a saved answer waits for, and only then ends', () => {
      const {watch:left, watched, watchSecrets, status} = read(path.join(store, 'batches', batch, 'state.json'));
      assert.deepEqual(seen.map(row => row.marks), ['open,open', 'done,open', 'done,done'], JSON.stringify(seen));
      assert.match(seen[2].rows[0].line, /^sim\/board#1: issue, closed as completed on 2027-01-01\. Merged pull request: sim\/board#\d+ merged on 2027-01-01 into main \(commit [0-9a-f]{40}\)$/);
      assert.equal(seen[2].rows[1].line, 'other/app#9: issue, closed as completed on 2027-01-01. Merged pull request: other/app#12 merged on 2027-01-01 (commit ' + sha + ')');
      assert.deepEqual([left, watched, watchSecrets, status], [[], undefined, ['other/app#9', 'other/app#12', sha], 'finished']);  // What another repository says is never published.
      // At most one look at each in two minutes of the queue, which are one second here
      const at = log.filter(row => row.kind === 'watched' && row.name === 'other/app#9').map(row => row.at);
      assert.ok(at.length > 2 && at.slice(1).every((time, i) => time - at[i] > 600), at.map(time => time - at[0]).join());
    });
    check('CX starts the checks again, each time once', () => {
      assert.equal(log.filter(row => row.kind === 'rerun').length, 2);
      assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
      assert.equal(one.github.noMachine, undefined);
    });
    console.log(passed + ' queue checks passed; GitHub without machines');
  } else {

  // The owner gives issues a new brief while they work: two in the middle of a step, one of which gives the next worker little time, and
  // one whose step then ends in a question.
  const briefs = {4:child => child.active?.phase === 'implement', 19:child => child.corrections === 1 && child.active?.phase === 'review', 21:child => child.active?.phase === 'implement'}, answers = {};
  const revise = setInterval(() => {
    for (const [number, now] of Object.entries(briefs)) if (!answers[number]) try {
      batch ||= fs.readdirSync(store + '/batches')[0];
      const {id, brief, preset, ...rest} = child(Number(number));
      if (preset?.posted && now({...rest, preset})) answers[number] = cx(['revise', id, '--brief-stdin', '--authorize', '--between-steps'],
        JSON.stringify({...brief, decisions:[...brief.decisions, 'New brief for ' + number], ...(number === '21' && {limits:{...brief.limits, actionSeconds:61, reviewSeconds:1800}})}));
    } catch { /* It has not started yet. */ }
  }, 60);

  // The owner changes the instructions while the issues are in progress.
  const change = setInterval(() => {
    if (!fs.existsSync(store) || !fs.readdirSync(store).some(name => { try { return read(path.join(store, name, 'state.json')).implemented; } catch { return false; } })) return;
    clearInterval(change);
    fs.appendFileSync(project + '/AGENTS.md', 'Another rule.\n');
  }, 50);
  await work(...Object.keys(ISSUES), '--parallel', '--max', '4', '--owner', '{"dispatch":"independent","maxRounds":1}');
  clearInterval(change);
  clearInterval(revise);
  batch = fs.readdirSync(store + '/batches')[0];

  check('a queue finishes every issue that needs no person, whatever happens to it', () => assert.deepEqual(states(),
    {1:'merged', 2:'merged', 3:'merged', 4:'merged', 5:'merged', 6:'merged', 7:'blocked', 8:'skipped', 9:'merged', 10:'blocked', 11:'needs-recovery', 12:'blocked', 13:'merged', 14:'needs-recovery', 15:'merged', 16:'blocked', 17:'blocked', 18:'blocked', 19:'merged', 20:'blocked', 21:'needs-recovery'}, why()));
  let {log, issues, pulls} = await ask({});
  check('nothing is written twice, also after lost answers', () => {
    assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
    assert.equal(log.filter(row => row.kind === 'refused').length, world.refusals.length, 'Each refusal has to happen: ' + JSON.stringify(log.filter(row => row.kind === 'refused')));
    assert.deepEqual(issues.filter(row => row.state === 'closed').map(row => row.number), [1,2,3,4,5,6,9,13,15,19]);
  });
  check('without a clear verdict, nothing is merged and nothing that depends on it starts', () => {
    assert.ok(!log.some(row => row.kind === 'merged' && row.issue === 7));
    assert.match(child(7).question.text, /^The change passed the review, but it is not confirmed that issue #7 is complete, so CX has not merged it\. One requirement still lacks evidence\./);
    assert.ok(events(6).some(row => row.kind === 'verdict-unclear'));
    assert.equal(plan().get(8).workflowId, null);
    assert.deepEqual([6, 13].map(number => child(number).preset.smallChange), [{trigger:true, used:false}, {trigger:true, used:true}]);
  });
  check('a worker can answer a review without a commit, and only a disagreement becomes a question', () => {
    assert.deepEqual([child(15).corrections, child(15).question], [1, undefined]);
    assert.match(child(16).question.text, /^Reviewer and worker do not agree, and the worker changed nothing\. Reviewer: wrong-output The result was not verified on this commit Worker: I checked the finding/);
    assert.match(child(17).question.text, /^Correction round limit reached/, 'No answer in words settles a finding that no worker has seen');
  });
  check('a new brief counts from the next step on and interrupts nothing', () => {
    for (const number of [4, 19]) {
      assert.equal(JSON.parse(answers[number].stdout).pending, true, answers[number].stderr);
      assert.ok(child(number).brief.decisions.includes('New brief for ' + number));
      assert.ok(!events(number).some(row => ['runner-stop', 'brief-refused'].includes(row.kind)));
    }
  });
  check('a goal that nobody can reach goes to the owner before a worker starts', () => {
    assert.match(child(18).question.text, /^The issue wants a result from a physical phone/);
    assert.equal(child(18).question.onlyOwner, true);
    assert.equal(child(18).implemented, undefined);
    // Whoever answers it cannot look on GitHub, so CX has done it. Nothing of that is public.
    const {states} = child(18).question.states;
    assert.match(states[0], /^#2: issue, (open|closed as completed on 2027-01-01\. GitHub names no pull request that closed it)$/);
    assert.match(states[1], /^other\/app#5: CX cannot read it\./);
    assert.ok(!JSON.stringify(github.comments ?? '').includes('CX cannot read it'));
    // The words of a limit in a question of an assistant do not continue anything.
    assert.deepEqual([child(20).questions, child(20).atLimit, child(20).question.raise], [1, null, undefined]);
    assert.equal(issues.find(row => row.number === 20).turns.author, 1);
    // With no round left, only the owner can accept what a reviewer still finds.
    assert.deepEqual([16, 17].map(number => child(number).question.onlyOwner), [true, undefined]);
  });
  check('a brief never replaces a newer one, comes too late, or comes from a worker', () => {
    const {id, brief} = child(17), file = path.join(store, id, 'next-brief.json'), text = JSON.stringify(brief), done = child(4);
    const inside = spawnSync('sh', ['-c', 'env -u CX_WORKFLOW_ID "$0" "$@"; exit $?', process.execPath, runtime, 'revise', id, '--brief-stdin', '--authorize', '--between-steps'], {env:{...env, CX_WORKFLOW_ID:id}, cwd:project, input:text, encoding:'utf8'});
    assert.match(inside.stderr, /workers cannot authorize/);
    fs.writeFileSync(file, JSON.stringify({brief:{...brief, objective:'Older'}, from:1, before:{checks:null, decisions:[]}}), {mode:0o600});
    const newer = cx(['batch-control', batch, 'stopped', 'revise', id, '--brief-stdin', '--authorize'], JSON.stringify({...brief, objective:'Newer'}));
    assert.equal(newer.status, 0, newer.stderr);
    assert.deepEqual([child(17).brief.objective, fs.existsSync(file)], ['Newer', false]);
    assert.match(cx(['revise', done.id, '--brief-stdin', '--authorize', '--between-steps'], JSON.stringify(done.brief)).stderr, /Terminal workflow/);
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

  check('a worker that runs out of time leaves its commits to the recovery', () => {
    assert.match(child(21).error, /^Action runtime limit reached \(61 s\)/);
    assert.notEqual(git('-C', child(21).worktree, 'rev-parse', 'HEAD'), child(21).github.snapshot.head);
  });

  // What the supervisor and the owner do afterwards
  const control = (number, input, ...args) => cx(['batch-control', batch, 'stopped', args[0], plan().get(number).workflowId, ...args.slice(1)], input);
  const lock = gitLock(14), young = gitLock(21, 'new');
  for (const number of [11, 14, 21]) {
    const recovered = control(number, undefined, 'recover', '--reconciled', '--continue');
    assert.equal(recovered.status, 0, recovered.stderr);
  }
  // Nothing proves here that the container has ended. A merge of CX could still be at work, so its lock has to wait.
  assert.deepEqual([fs.existsSync(lock), fs.existsSync(young), child(21).gitLocks], [false, true, ['index.lock']]);
  fs.utimesSync(young, 1, 1);
  // The owner finishes one issue by hand, without a commit, and closes the other one on GitHub.
  fs.appendFileSync(child(7).worktree + '/items/7.txt', 'Written by the owner\n');
  await ask({close:12});
  // The state still names a consumer that died with its container, and a recovery that wanted to clean up was killed as well.
  const {id:dead} = child(12), file = path.join(store, dead, 'state.json');
  fs.writeFileSync(file, JSON.stringify({...child(12), consumer:999999, consumerIdentity:{...parent.processIdentity(), pid:999999, flock:true}}));
  fs.writeFileSync(path.join(store, dead, 'consumer.lock'), '888888', {mode:0o600});
  const seen = control(12, JSON.stringify({...child(12).brief, decisions:[...child(12).brief.decisions, 'Question: ' + child(12).question.text + ' Answer of the owner: I closed it.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(seen.status, 0, seen.stderr);
  const {brief} = child(7), answered = control(7, JSON.stringify({...brief, decisions:[...brief.decisions, 'Question: ' + child(7).question.text + ' Answer of the owner: It is complete as it is.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(answered.status, 0, answered.stderr);
  const last = child(16), settled = control(16, JSON.stringify({...last.brief, decisions:[...last.brief.decisions, 'Question: ' + last.question.text + ' Answer of the owner: It is fine as it is.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(settled.status, 0, settled.stderr);
  const goal = child(18), known = control(18, JSON.stringify({...goal.brief, decisions:[...goal.brief.decisions, 'Question: ' + goal.question.text + ' Answer of the owner: Yes, record it as missing.']}), 'revise', '--brief-stdin', '--authorize', '--continue');
  assert.equal(known.status, 0, known.stderr);
  // The container of the queue ended while this answer arrived. It was saved, but the command could not clean up any more (#176).
  const marker = path.join(store, goal.id, 'consumer.lock');
  fs.writeFileSync(marker, '999999', {mode:0o600});
  const guard = path.join(store, goal.id, 'recovery.lock');  // The same of a killed recovery, an hour ago
  fs.writeFileSync(guard, '999999', {mode:0o600});
  fs.utimesSync(guard, 1, 1);
  await work('--resume', batch);
  ({log, issues, pulls} = await ask({}));
  check('an answer and a recovery finish the rest, each once', () => {
    assert.deepEqual(states(), {...Object.fromEntries(Object.keys(ISSUES).map(number => [number, 'merged'])), 10:'blocked', 17:'blocked', 20:'blocked'}, why());
    assert.deepEqual(log.filter(row => /twice|unknown|mistake/.test(row.kind)), []);
    assert.equal(log.filter(row => row.kind === 'merged').length, 18);
    assert.ok(events(7).some(row => row.kind === 'commits-taken-over'));
    assert.ok(!fs.existsSync(guard) && !fs.existsSync(marker) && events(18).some(row => row.kind === 'lock-left-behind') && !fs.existsSync(lock));
    for (const number of [14, 21]) assert.ok(events(number).some(row => row.kind === 'commits-taken-over') && child(number).corrections === 1 && !child(number).questions, 'Issue ' + number);
    assert.match(execFileSync(realGit, ['--git-dir', github + '/repo.git', 'show', 'main:items/7.txt'], {encoding:'utf8'}), /Written by the owner/);
    assert.deepEqual(issues.filter(row => row.state === 'open').map(row => row.number), [10, 17, 20]);
  });
  console.log(passed + ' queue checks passed; simulated GitHub, Codex and clock');
  }
} catch (error) {
  console.error(error);
  if (batch) console.error(why());
  try { console.error(fs.readFileSync(top + '/queue.log', 'utf8').split('\n').slice(-15).join('\n')); } catch { /* It has not started. */ }
  process.exitCode = 1;
} finally {
  server?.kill();
  if (process.env.CX_QUEUE_TEST_KEEP) console.error('Kept ' + top); else fs.rmSync(top, {recursive:true, force:true});
}
