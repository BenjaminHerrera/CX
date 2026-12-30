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
const url = process.argv.find(arg => /^\\/?repos\\//.test(arg)) || '', path = '/' + url.replace(/^\\//, '').split('?')[0], root = '/repos/example/app';
const issue = +/\\/issues\\/(\\d+)$/.exec(path)?.[1];
let status = 200, body = [];
if (path === root) body = {default_branch:'main'};
else if (path === root + '/branches/main') body = {name:'main', commit:{sha:'${head}'}, protected:false, protection:{enabled:false}};
else if (issue === 4) { status = 404; body = {message:'Not Found'}; }
else if (issue) body = {number:issue, title:'Title ' + issue, body:'Text', state:issue === 1 ? 'closed' : 'open', comments:issue === 2 ? 101 : 0, user:{id:1}};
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
    assert.equal(start('1', '2', '3', '5'), 'cx-workflow: #1: Expected an open issue. #2: Issue exceeds 100 comments. #3, #5: ' + question);
    assert.deepEqual(fs.readdirSync(store), []);  // Nothing was saved or written.
  });
  fs.rmSync(top, {recursive:true, force:true});
})().catch(error => { console.error(error); fs.rmSync(top, {recursive:true, force:true}); process.exitCode = 1; });
