#!/usr/bin/env node
'use strict';
// A queue belongs to the repository around the place where its command runs, in a workspace of any structure.
delete process.env.CX_WORKFLOW_PROJECTION_DIR; delete process.env.CX_WORKFLOW_CONTEXT; delete process.env.CX_WORKFLOW_ID;
const assert = require('node:assert/strict'), fs = require('node:fs'), net = require('node:net'), os = require('node:os'), path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {repositoryRoot} = require('../container/cx-workflow-issue.cjs');
const top = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'cx-place-')));
const env = {...process.env, GIT_CONFIG_GLOBAL:'/dev/null', GIT_CONFIG_NOSYSTEM:'1', GIT_AUTHOR_NAME:'T', GIT_AUTHOR_EMAIL:'t@example.invalid', GIT_COMMITTER_NAME:'T', GIT_COMMITTER_EMAIL:'t@example.invalid'};
Object.assign(process.env, env);
const git = (where, ...args) => execFileSync('git', ['-C', where, ...args], {env, encoding:'utf8', stdio:['ignore','pipe','ignore']});
const create = (...names) => {
  const folder = path.join(top, ...names);
  fs.mkdirSync(folder, {recursive:true});
  git(folder, 'init', '-q', '-b', 'main');
  git(folder, 'remote', 'add', 'origin', 'https://github.com/example/' + path.basename(folder).replace(/[^\w-]/g, '-') + '.git');
  git(folder, 'commit', '-q', '--allow-empty', '-m', 'Start');
  return folder;
};
const folder = (...names) => { const made = path.join(top, ...names); fs.mkdirSync(made, {recursive:true}); return made; };
async function test(name, action) { await action(); console.log('PASS ' + name); }

(async () => {
  await test('every structure of a workspace', async () => {
    const single = create('single');
    assert.equal(repositoryRoot(single), single);
    assert.equal(repositoryRoot(folder('single', 'src', 'deep')), single);
    const deep = create('workspace', 'a', 'b', 'c', 'd', 'app');
    assert.equal(repositoryRoot(deep), deep);
    const web = create('workspace', 'v2', 'web'), api = create('workspace', 'v2', 'api');
    assert.deepEqual([web, api].map(repositoryRoot), [web, api]);
    // A second clone inside another repository, and a submodule
    const inner = create('single', 'vendor', 'inner');
    assert.equal(repositoryRoot(inner), inner);
    execFileSync('git', ['-C', single, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', api, 'libs/api'], {env, stdio:'ignore'});
    git(path.join(single, 'libs/api'), 'remote', 'set-url', 'origin', 'https://github.com/example/api.git');
    assert.equal(repositoryRoot(path.join(single, 'libs/api')), path.join(single, 'libs/api'));
    // Names with spaces, quotes and other scripts, and a link to a repository
    for (const name of ['my app', 'größe "x" \'y\'', '仓库', '-app', ' app ']) assert.equal(repositoryRoot(create('workspace', name)), path.join(top, 'workspace', name));
    fs.symlinkSync(web, path.join(top, 'link'));
    assert.equal(repositoryRoot(path.join(top, 'link')), web);
    // A linked worktree
    git(web, 'worktree', 'add', '-q', path.join(top, 'workspace', 'tree'), '-b', 'tree');
    assert.equal(repositoryRoot(path.join(top, 'workspace', 'tree')), path.join(top, 'workspace', 'tree'));
  });
  await test('reasons that help', async () => {
    const reason = place => { try { repositoryRoot(place); } catch (error) { return error.message; } assert.fail('No reason'); };
    // Never a guess, also if there is only one repository.
    assert.match(reason(path.join(top, 'workspace')), /^No Git repository at .*workspace\. Below it are: .*v2\/api, v2\/web/);
    assert.match(reason(path.join(top, 'workspace', 'v2')), /Below it are: api, web\. Run the command in the one that you mean, or name it with --project$/);
    const empty = folder('empty');
    folder('empty', 'node_modules', 'x', '.git');
    folder('empty', '.hidden', 'y', '.git');
    assert.match(reason(empty), /\. Run the command in a repository, or name its folder with --project$/);
    assert.match(reason(path.join(top, 'missing')), /^No such folder/);
    git(folder('plain'), 'init', '-q');
    assert.match(reason(path.join(top, 'plain')), /has no remote with the name origin/);
    // The Git data of a worktree can be outside the folders that a session shares.
    fs.writeFileSync(path.join(folder('lost', 'src'), '..', '.git'), 'gitdir: /srv/elsewhere/.git/worktrees/lost\n');
    assert.match(reason(path.join(top, 'lost', 'src')), /^The Git data of .*lost is outside the folders of this session/);
    // A large workspace is not searched without an end.
    for (let number = 0; number < 30; number++) folder('many', 'r' + number, '.git');
    assert.equal(reason(path.join(top, 'many')).split(', r').length, 10);
  });
  await test('a session names its repository to the computer', async () => {
    const requests = [], socket = path.join(top, 's');
    const server = net.createServer(connection => { let text = ''; connection.on('data', data => { text += data; if (text.endsWith('\n')) { requests.push(JSON.parse(text)); connection.end('{"output":"started\\n"}\n'); } }); });
    await new Promise(resolve => server.listen(socket, resolve));
    const run = (cwd, ...args) => new Promise(resolve => {
      const child = spawn(process.execPath, [path.join(__dirname, '../container/cx-workflow'), ...args], {cwd, env:{...env, CX_WORKFLOW_HOST_SOCKET:socket, CX_AGENT:'codex', CODEX_THREAD_ID:''}});
      let out = '';
      for (const stream of [child.stdout, child.stderr]) stream.on('data', data => { out += data; });
      child.on('close', code => resolve({code, out}));
    });
    const web = path.join(top, 'workspace/v2/web'), api = path.join(top, 'workspace/v2/api'), up = path.join(top, 'workspace');
    const asked = async (cwd, ...args) => { requests.length = 0; const result = await run(cwd, ...args); assert.equal(result.code, 0, result.out); return requests[0]; };
    assert.equal((await asked(web, 'supervise', '--board', 'o/1', '--authorize')).place, web);
    assert.equal((await asked(folder('workspace', 'v2', 'web', 'src'), 'supervise', '7', '--authorize')).place, web);
    // Named instead of entered. The option does not reach the computer, which decides on its own about the project.
    const named = await asked(up, 'supervise', '7', '--project', 'v2/api', '--max-active', '1', '--authorize', '--', '--max-rounds', '5');
    assert.deepEqual([named.place, named.arguments], [api, ['--decide', '7', '--max-active', '1', '--authorize', '--', '--max-rounds', '5']]);
    const joined = await asked(web, 'supervise', '--board=o/1', '--max-active=1', '--check=unit=a=b', '--authorize', '--', '--max-rounds=5');
    assert.deepEqual(joined.arguments, ['--decide', '--board', 'o/1', '--max-active', '1', '--check', 'unit=a=b', '--authorize', '--', '--max-rounds=5']);
    // No request without a repository, but what runs already can be handed over and read from everywhere.
    requests.length = 0;
    for (const args of [['--board', 'o/1'], ['7'], ['#7', '--max-active', '1'], ['--authorize', '8']]) {
      const refused = await run(up, 'supervise', ...args, '--authorize');
      assert.deepEqual([refused.code, requests.length], [1, 0]);
      assert.match(refused.out, /No Git repository at .*Below it are: .*v2\/web/);
    }
    const id = '11111111-1111-4111-8111-111111111111';
    assert.equal((await asked(up, 'supervise', id, '--max-active', '1', '--authorize')).place, undefined);
    assert.equal((await asked(up, 'supervision-status')).place, undefined);
    assert.equal((await asked(web, 'supervise', id, '--stop')).place, undefined);
    server.close();
  });
  await test('the start names every problem at once, and suggests the tests of the repository', async () => {
    const {testCommands} = require('../container/cx-workflow-issue.cjs');
    const seen = files => testCommands(Object.keys(files), name => files[name]).map(([name, command]) => name + '=' + command);
    const node = (lock, scripts) => seen({[lock]:'', 'package.json':JSON.stringify({scripts})});
    assert.deepEqual(node('package-lock.json', {test:'echo "Error: no test specified" && exit 1', check:'x', build:'y', lint:'z'}), ['check=npm ci && npm run check', 'lint=npm ci && npm run lint']);
    assert.deepEqual([node('pnpm-lock.yaml', {test:'v'}), node('yarn.lock', {test:'v'}), node('bun.lockb', {test:'v'})].flat(),
      ['test=pnpm install --frozen-lockfile && pnpm run test', 'test=yarn install --immutable && yarn run test', 'test=bun install --frozen-lockfile && bun run test']);
    assert.deepEqual([{'Cargo.toml':''}, {'go.mod':''}, {Makefile:'.PHONY: test\ntest: build\n\tx\ncheck := 1\n'}, {'pyproject.toml':'[tool.pytest.ini_options]\n'}, {'README.md':'make test'}, {'package.json':'{'}].map(seen),
      [['cargo=cargo test'], ['go=go test ./...'], ['test=make test'], ['pytest=python -m pytest'], [], []]);
    // The whole start, with a stand-in for GitHub
    const app = create('starts', 'services', 'app'), bin = folder('bin'), store = folder('store');
    fs.writeFileSync(path.join(app, 'package.json'), JSON.stringify({scripts:{check:'x'}}));
    fs.writeFileSync(path.join(app, 'package-lock.json'), '{}');
    git(app, 'add', '.'); git(app, 'commit', '-qm', 'Files');
    const head = git(app, 'rev-parse', 'HEAD').trim();
    fs.writeFileSync(path.join(bin, 'gh'), `#!${process.execPath}
const pulls = require('node:fs').existsSync(process.env.PULLS || '') ? JSON.parse(require('node:fs').readFileSync(process.env.PULLS)) : [];
const url = process.argv.find(arg => /^\\/?repos\\//.test(arg)) || '', path = '/' + url.replace(/^\\//, '').split('?')[0], root = '/repos/example/app';
const issue = +/\\/issues\\/(\\d+)$/.exec(path)?.[1];
let status = 200, body = [];
if (path === root) body = {default_branch:'main'};
else if (path === root + '/branches/main') body = {name:'main', commit:{sha:'${head}'}, protected:false, protection:{enabled:false}};
else if (path === root + '/pulls') body = pulls;
else if (/\\/pulls\\/\\d+$/.test(path)) { body = pulls.find(pull => path.endsWith('/' + pull.number)); if (!body) { status = 404; body = {message:'Not Found'}; } }
else if (/\\/commits\\/[a-f0-9]+\\/pulls$/.test(path)) body = pulls.filter(pull => pull.commits?.includes(path.split('/').at(-2)));
else if (issue === 4) { status = 404; body = {message:'Not Found'}; }
else if (issue) body = {number:issue, title:'Title ' + issue, body:JSON.parse(process.env.TEXTS || '{}')[issue] || 'Text', state:issue === 1 ? 'closed' : 'open', comments:issue === 2 ? 501 : 0, user:{id:1}};
else if (/\\/git\\/ref\\//.test(path)) { status = 404; body = {message:'Not Found'}; }
else if (/protection|rules/.test(path)) body = [];
if (process.argv.includes('--include')) process.stdout.write('HTTP/2.0 ' + status + ' X\\r\\nContent-Type: application/json\\r\\n\\r\\n');
process.stdout.write(JSON.stringify(body));
process.exitCode = status < 400 ? 0 : 1;
`, {mode:0o755});
    const start = (...args) => { try { execFileSync(process.execPath, [path.join(__dirname, '../container/cx-workflow'), 'issues', ...args, '--authorize'],
      {cwd:folder('starts', 'services', 'app', 'src'), encoding:'utf8', stdio:['ignore','pipe','pipe'], env:{...env, PATH:bin + ':' + env.PATH, HOME:top, CX_WORKFLOW_HOME:store, CX_AGENT:'codex'}}); } catch (error) { return error.stderr.trim().split('\n').at(-1); } assert.fail('It started'); };
    const question = "Which local test command should run? CX found none in the required CI jobs. This repository seems to have one: --check 'check=npm ci && npm run check'. Give the one that you want, or set checks in .cx/workflow.toml";
    assert.equal(start('3'), 'cx-workflow: ' + question);
    assert.equal(start('3', '5'), 'cx-workflow: ' + question);
    assert.equal(start('1', '2', '3', '5'), 'cx-workflow: #1: Expected an open issue. #2: Issue exceeds 500 comments. #3, #5: ' + question);
    assert.deepEqual(fs.readdirSync(store), []);  // Nothing was saved or written.
  });
  await test('which pull requests belong to an issue', () => {
    const {pullsOf} = require('../container/cx-workflow-issue.cjs');
    const pull = (ref, body = '', more) => ({number:1, state:'open', title:'T', body, head:{ref, repo:{full_name:'Me/App'}}, base:{ref:'main'}, ...more});
    const belongs = (...args) => pullsOf([pull(...args)], {repository:'me/app', issue:35, baseBranch:'main', branch:'cx-workflow/35-title'}).length === 1;
    for (const body of ['Refs #35', 'closes #35.', 'Part of #35', 'Implements https://github.com/me/app/issues/35', 'Fixes me/app#35 and refs #35', 'Refs #35, other/lib#7']) assert.ok(belongs('any-name', body), body);
    for (const body of ['Refs #36', 'Refs #35 and #36', 'Closes #36. Refs #35', 'Refs #350', 'See #35', 'Depends on #35', 'Refs other/lib#35']) assert.ok(!belongs('any-name', body), body);
    for (const ref of ['cx-workflow/35-title', '35-login', 'fix/35-login', 'issue-35', 'feature/cx-35-login', 'gh-35']) assert.ok(belongs(ref), ref);
    for (const ref of ['release-1.35', 'grid-35-columns', '350-login', 'v35', 'QA-35x', 'main35']) assert.ok(!belongs(ref), ref);
    assert.ok(!belongs('35-login', 'Refs #36'));  // The text is clearer than a name.
    assert.ok(!belongs('35-login', '', {state:'closed'}));
    assert.ok(!belongs('35-login', '', {base:{ref:'next'}}));
    assert.ok(!belongs('35-login', '', {head:{ref:'35-login', repo:{full_name:'stranger/app'}}}));
    assert.ok(!belongs('35-login', '', {head:{ref:'35-login', repo:null}}));
  });
  await test('an existing pull request is named, and continued only on request', async () => {
    const preset = require('../container/cx-workflow-issue.cjs'), {validateBrief} = require('../container/cx-workflow');
    const app = path.join(top, 'starts/services/app'), pullsFile = path.join(top, 'pulls.json');
    const from = git(app, 'rev-parse', 'HEAD').trim();
    git(app, 'checkout', '-qb', 'fix/login');
    fs.mkdirSync(path.join(app, 'src'), {recursive:true});
    fs.writeFileSync(path.join(app, 'src/Login.js'), 'x\n');
    git(app, 'add', '.'); git(app, 'commit', '-qm', 'Begin the login');
    const head = git(app, 'rev-parse', 'HEAD').trim();
    git(app, 'checkout', '-q', 'main');
    const pull = {number:80, state:'open', title:'Add the Login', body:'Refs #3', draft:true, head:{ref:'fix/login', sha:head, repo:{full_name:'example/app'}}, base:{ref:'main'}};
    const put = (...pulls) => fs.writeFileSync(pullsFile, JSON.stringify(pulls));
    const before = {...process.env};
    Object.assign(process.env, {PATH:path.join(top, 'bin') + ':' + env.PATH, PULLS:pullsFile, CX_AGENT:'codex', CX_WORKFLOW_HOME:path.join(top, 'store')});
    const discover = (issue, ...args) => preset.discoverIssue([String(issue), '--project', app, '--check', 'unit=true', '--authorize', ...args], true, undefined, undefined, new Map());
    const reason = async (...args) => { try { await discover(...args); } catch (error) { return error.message; } assert.fail('It was taken'); };
    try {
      put(pull);
      assert.equal(await reason(3), 'There is already an open pull request #80 (fix/login) for issue #3. To continue it, add --continue-drafts. To start again, close it and delete its branch');
      const plain = await discover(5);  // Another issue is not affected.
      assert.deepEqual([plain.base, plain.plan.continues, plain.plan.github.pr], [from, undefined, undefined]);
      for (const args of [['--continue-drafts'], ['--draft', '3=80'], ['--draft', '5=81,3=80']]) {
        const {base, main, plan, context, invocation} = await discover(3, ...args);
        assert.deepEqual([base, main, plan.continues], [head, from, {pr:80, head, from, changed:true}]);
        assert.deepEqual([plan.github.branch, plan.github.pr, plan.github.title, context.changes], ['fix/login', 80, 'Add the Login', ['src/Login.js']]);
        assert.deepEqual(plan.checks.at(-1).argv, ['git', 'diff', '--check', from, 'HEAD']);  // The whole pull request
        const brief = preset.initialBrief({plan, invocation, base});
        validateBrief({...brief, scope:['x'], acceptance:['y']});
        assert.deepEqual([brief.base, brief.github.pr, brief.actions.includes('merge')], [head, 80, true]);
        assert.match(preset.authorPrompt(context, plan), /continues the open pull request #80\. HEAD is its latest commit/);
        assert.ok(!preset.authorPrompt(context, plan).includes('githubStates'));
        assert.match(preset.authorPrompt({...context, githubStates:{at:'x', states:['me/other#5: issue, open']}}, plan), /never ask whether one of these is open, closed or merged[\s\S]*me\/other#5: issue, open/);
        // What CX does itself is no question, and what nobody here can deliver is one for the owner (#174).
        // It writes what it can decide into its own brief.
        assert.match(preset.authorPrompt(context, plan), /derive testable acceptance criteria .* name it in decisions\. Return only \{"question":.* if that is impossible/);
        assert.match(preset.authorPrompt(context, plan), /Never ask whether you may write something into the brief/);
        assert.match(preset.authorPrompt(context, plan), /never ask who reads the history .* or who reviews: the worker and CX do/);
        assert.match(preset.authorPrompt(context, plan), /Nobody here has a physical device, .* approval of a certain person .*"onlyOwner":true/);
      }
      // What was begun comes first, and its files count for the order.
      const text = JSON.stringify;
      const items = [await discover(5), await discover(6), await discover(3, '--continue-drafts')];
      items[0].context.body = 'Change src/login.js';
      const rows = preset.dispatchPlan(items);
      assert.deepEqual(rows.map(row => [row.issue, row.continues, row.overlaps]), [[3,80,[]],[5,undefined,[3]],[6,undefined,[]]], text(rows));
      put(pull, {...pull, number:81, head:{...pull.head, ref:'other'}});
      assert.equal(await reason(3, '--continue-drafts'), 'Several open pull requests belong to issue #3: pull request #80 (fix/login) and pull request #81 (other). Choose one with --draft 3=NUMBER, or close the others');
      assert.equal((await discover(3, '--draft', '3=81')).plan.github.branch, 'other');
      put({...pull, body:'Closes #3'});
      assert.match(await reason(3, '--continue-drafts'), /^Pull request #80 would close issues by itself\. Write "Refs #3" instead/);
      for (const [change, words] of [[{state:'closed'}, 'is not open'], [{base:{ref:'next'}}, 'does not go into main'], [{head:{...pull.head, repo:{full_name:'stranger/app'}}}, 'comes from another repository']]) {
        put({...pull, ...change});
        assert.equal(await reason(3, '--draft', '3=80'), 'CX cannot continue pull request #80 for issue #3, because it ' + words);
        assert.equal((await discover(3, '--continue-drafts')).plan.continues, undefined);  // It does not belong to the issue.
      }
      assert.equal(await reason(3, '--draft', '3=99'), 'No pull request #99 for issue #3');
      for (const value of ['3', '3=80,3=81', 'x=1', '3=0']) assert.throws(() => preset.parseIssue(['3', '--draft', value, '--authorize']), /Use --draft ISSUE=PULL_REQUEST/);
      assert.deepEqual(preset.parseIssue(['3', '4', '--draft', '3=80', '--draft=4=81', '--continue-drafts', '--authorize'], true).shared, ['--draft=3=80', '--draft=4=81', '--continue-drafts', '--authorize']);
      // An unfinished workflow of the issue, or one that works on the pull request, is named with the way to continue it.
      const store = path.join(top, 'store'), id = '22222222-2222-4222-8222-222222222222', common = fs.realpathSync(path.join(app, '.git'));
      const claim = path.join(store, 'task-' + require('node:crypto').createHash('sha256').update(common + '\0issue-5').digest('hex'));
      const save = value => { fs.mkdirSync(path.join(store, id), {recursive:true, mode:0o700}); fs.writeFileSync(path.join(store, id, 'state.json'), JSON.stringify({id, ...value}), {mode:0o600}); };
      const start = (...args) => { try { execFileSync(process.execPath, [path.join(__dirname, '../container/cx-workflow'), 'issues', ...args, '--check', 'unit=true', '--authorize'], {cwd:app, encoding:'utf8', stdio:['ignore','pipe','pipe']}); } catch (error) { return error.stderr.trim().split('\n').at(-1).replace('cx-workflow: ', ''); } assert.fail('It started'); };
      put(pull);
      fs.writeFileSync(claim, id);
      save({status:'blocked', brief:{github:{repository:'example/app', branch:'fix/login'}}});
      const hand = 'To continue it, hand it over with cx-workflow supervise ' + id + ' --authorize';
      assert.equal(start('3', '5', '--continue-drafts'), '#3: The workflow ' + id + ' (blocked) already works on pull request #80. ' + hand + '. #5: Issue #5 has an unfinished workflow (blocked). ' + hand);
      save({status:'cancelled', brief:{github:{repository:'example/app', branch:'fix/login'}}});
      assert.equal(start('5'), 'Issue #5 has an earlier workflow that is cancelled. Start it again with cx-workflow issue 5 --restart --authorize');
      fs.writeFileSync(claim.replace(/task-.*/, 'task-' + require('node:crypto').createHash('sha256').update(common + '\0issue-3').digest('hex')), id);
      assert.equal(start('3', '--continue-drafts'), 'Issue #3 has an earlier workflow that is cancelled. Start it again with cx-workflow issue 3 --restart --continue-drafts --authorize');
      // The new start continues the pull request of the cancelled one, whatever its branch is called.
      const cancelled = {preset:{plan:{github:{title:'Title 3'}}}, brief:{github:{repository:'example/app', issue:3, branch:'fix/login'}}};
      const again = await preset.discoverIssue(['3', '--project', app, '--check', 'unit=true', '--authorize', '--restart', '--continue-drafts'], false, undefined, cancelled);
      assert.deepEqual([again.base, again.plan.github.branch, again.plan.continues.pr], [head, 'fix/login', 80]);
      await assert.rejects(preset.discoverIssue(['3', '--project', app, '--check', 'unit=true', '--authorize', '--restart'], false, undefined, cancelled), /Restart requires the same branch/);
      // One that already continued a pull request goes on with it, also without the option. If it is closed, the work begins anew.
      const bare = ['3', '--project', app, '--check', 'unit=true', '--authorize', '--restart'], continued = {...cancelled, preset:{plan:{github:{title:'Title 3'}, continues:{pr:80}}}};
      const same = await preset.discoverIssue(bare, false, undefined, continued);
      assert.deepEqual([same.base, same.plan.github.branch, same.plan.continues.pr], [head, 'fix/login', 80]);
      put({...pull, state:'closed'});
      const fresh = await preset.discoverIssue(bare, false, undefined, continued);
      assert.deepEqual([fresh.base, fresh.plan.github.branch, fresh.plan.continues], [from, 'cx-workflow/3-title-3', undefined]);
      put(pull);
      save({status:'completed', brief:{}});
      assert.equal(start('5'), 'Issue #5 was finished by the workflow ' + id + '. Open a new issue for more work');
      fs.rmSync(claim); fs.rmSync(path.join(store, id), {recursive:true});
    } finally { for (const key of Object.keys(process.env)) if (!(key in before)) delete process.env[key]; Object.assign(process.env, before); }
  });
  await test('checks for one issue, and what the owner leaves out', async () => {
    const preset = require('../container/cx-workflow-issue.cjs'), {resolvePreset} = require('../container/cx-workflow-preset.cjs');
    const args = ['81', '82', '--check', 'a=one', '--check', 'b=two', '--check-for', '81:b=three=3', '--check-for=#81:c=four', '--skip-check', '82=a', '--parallel', '--authorize'];
    const {shared} = preset.parseIssue(args, true), of = issue => preset.parseIssue([String(issue), ...shared]);
    assert.deepEqual(of(81).flags.checks.map(check => check.name + '=' + check.argv[2]), ['a=one', 'b=three=3', 'c=four']);
    assert.deepEqual([of(82).flags.checks.length, of(82).skipChecks, of(81).skipChecks, of(83).skipChecks], [2, ['a'], undefined, undefined]);
    for (const wrong of [['--check-for', 'b=two'], ['--check-for', '81:b'], ['--check-for', '81:=x'], ['--check-for', '81:b= '], ['--check-for', '81:b=x', '--check-for', '81:b=y'], ['--skip-check', 'a'], ['--skip-check', '81='],
      ['--skip-check', '81=b', '--check-for', '81:b=x'], ['--skip-check', '81=b', '--skip-check', '81=b']]) assert.throws(() => preset.parseIssue(['81', ...wrong, '--authorize'], true), /^Error: Use --(?:check-for|skip-check) ISSUE/, wrong.join(' '));
    const input = {repository:'o/r', issue:82, title:'T', baseBranch:'main', base:'a'.repeat(40), platform:'codex', flags:of(82).flags};
    const plan = resolvePreset({...input, skipChecks:['a']});
    assert.deepEqual([plan.checks.map(check => check.name), plan.skippedChecks, plan.sources['check.a']], [['b','diff'], ['a'], undefined]);
    assert.throws(() => resolvePreset({...input, skipChecks:['x']}), /Issue #82 has no check with the name x\. It has: a, b$/);
    assert.throws(() => resolvePreset({...input, skipChecks:['a','b']}), /No local test is left for issue #82/);
    for (const name of ['diff','docs','offline']) assert.throws(() => resolvePreset({...input, skipChecks:[name]}), /CX always runs/);
    assert.equal(resolvePreset(input).skippedChecks, undefined);
    assert.deepEqual(preset.neededCommits([{name:'p', argv:['bash','-c','git merge-base --is-ancestor abcdef1234 HEAD && git  merge-base --is-ancestor ' + 'b'.repeat(40) + ' HEAD']}, {name:'q', argv:['git','merge-base','--is-ancestor','abcdef1','HEAD']},
      {name:'r', argv:['bash','-c','git merge-base --is-ancestor abcdef1 HEAD~1; git merge-base --is-ancestor main HEAD; git merge-base --is-ancestor HEAD abcdef1']}]).map(({check, sha}) => check + ':' + sha.slice(0,8)), ['p:abcdef12','p:bbbbbbbb','q:abcdef1']);
  });
  await test('a check that needs work of another pull request', async () => {
    const preset = require('../container/cx-workflow-issue.cjs');
    const app = path.join(top, 'starts/services/app'), before = {...process.env};
    const main = git(app, 'rev-parse', 'main').trim(), draft = git(app, 'rev-parse', 'fix/login').trim();
    const pull = {number:80, state:'open', title:'Add the Login', body:'Refs #3', head:{ref:'fix/login', sha:draft, repo:{full_name:'example/app'}}, base:{ref:'main'}, commits:[draft]};
    const put = (texts, ...pulls) => { fs.writeFileSync(path.join(top, 'pulls.json'), JSON.stringify(pulls)); process.env.TEXTS = JSON.stringify(texts); };
    Object.assign(process.env, {PATH:path.join(top, 'bin') + ':' + env.PATH, PULLS:path.join(top, 'pulls.json'), CX_AGENT:'codex', CX_WORKFLOW_HOME:path.join(top, 'store')});
    const discover = (issue, ...args) => preset.discoverIssue([String(issue), '--project', app, '--check', 'unit=true', '--check', 'before=git merge-base --is-ancestor ' + draft + ' HEAD', '--authorize', ...args], true, undefined, undefined, new Map());
    try {
      // The work is under way and does not wait for this issue. So this issue waits for it.
      put({}, pull);
      const item = await discover(5);
      assert.deepEqual(item.context.commits, [{sha:draft, check:'before', pull:80, base:'main', issue:3}]);
      assert.deepEqual(preset.dispatchPlan([item]).map(row => [row.dependencies, row.commits?.length]), [[[],1]]);
      const first = {...await discover(6, '--skip-check', '6=before'), invocation:{...item.invocation, issue:3}};
      assert.deepEqual(preset.dispatchPlan([item, first]).map(row => [row.issue, row.dependencies, row.commits]), [[3,[],undefined],[5,[3],undefined]]);  // In the same queue
      // Both wait for each other, also over a third issue. CX says so and how to solve it.
      const words = "#5 and #3 wait for each other. The check before of #5 needs commit " + draft.slice(0,7) + ' from pull request #80 for #3, and #3 depends on #5. If #5 can go without this check, use --skip-check 5=before, also for a queue that runs';
      for (const texts of [{3:'Depends on #5'}, {3:'Depends on #6', 6:'- [ ] #5'}]) { put(texts, pull); await assert.rejects(discover(5), {message:words}); }
      assert.equal((await discover(5, '--skip-check', '5=before')).context.commits, undefined);
      put({3:'Depends on #1', 1:'Depends on #5'}, pull);  // #1 is closed, so it holds nothing up.
      assert.equal((await discover(5)).context.commits.length, 1);
      put({3:'Depends on #3'}, pull);
      assert.equal((await discover(5)).context.commits.length, 1);
      // Nothing to wait for: the commit is merged, belongs to no open pull request, or is unknown.
      put({}, {...pull, state:'closed'});
      assert.equal((await discover(5)).context.commits, undefined);
      put({}, {...pull, commits:[]});
      assert.equal((await discover(5)).context.commits, undefined);
      put({}, {...pull, body:'Refs #3 and #7'});
      assert.equal((await discover(5)).context.commits[0].issue, undefined);
      const merged = await preset.discoverIssue(['5', '--project', app, '--check', 'before=git merge-base --is-ancestor ' + main + ' HEAD', '--authorize'], true, undefined, undefined, new Map());
      assert.equal(merged.context.commits, undefined);
      put({}, pull);  // Its own pull request has the commit already.
      assert.equal((await discover(3, '--continue-drafts')).context.commits, undefined);
    } finally { for (const key of Object.keys(process.env)) if (!(key in before)) delete process.env[key]; Object.assign(process.env, before); }
  });
  await test('commits of an existing pull request may only close its own issue', () => {
    const {closesOthers} = require('../container/cx-workflow-github.cjs');
    const state = {brief:{actions:['merge', 'close-issue'], github:{completeIssue:true}}, github:{repository:'me/app', issue:35}, preset:{plan:{continues:{}}}};
    for (const words of ['Fixes #35', 'closes me/App#35', 'Resolves https://github.com/me/app/issues/35', 'Nothing']) assert.ok(!closesOthers(state, words), words);
    for (const words of ['Fixes #36', 'Fixes #35\nCloses #36', 'closes me/other#35']) assert.ok(closesOthers(state, words), words);
    assert.ok(closesOthers({...state, brief:{actions:['merge'], github:{completeIssue:true}}}, 'Fixes #35'), 'Nobody has allowed CX to close it');
    // CX closes the issue itself after this merge, and merges only if it is complete.
    assert.ok(!closesOthers({...state, preset:{plan:{}}}, 'Fixes #35'));
  });
  fs.rmSync(top, {recursive:true, force:true});
})().catch(error => { console.error(error); fs.rmSync(top, {recursive:true, force:true}); process.exitCode = 1; });
