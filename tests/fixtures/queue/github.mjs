// A simulated GitHub for the queue test: issues, pull requests, checks and merges on a real bare repository.
// usage: node github.mjs DIRECTORY   (with repo.git and world.json, listens on gh.sock)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import {execFileSync} from 'node:child_process';
import {randomUUID} from 'node:crypto';

const directory = path.resolve(process.argv[2]), REPO = 'sim/board';
const world = JSON.parse(fs.readFileSync(directory + '/world.json'));
const git = (...args) => execFileSync(process.env.QUEUE_TEST_GIT, ['--git-dir', directory + '/repo.git', '-c', 'user.name=GitHub', '-c', 'user.email=github@example.invalid', ...args],
  {encoding:'utf8', stdio:['ignore', 'pipe', 'pipe']}).trim();
const issues = new Map(world.issues.map(row => [row.number, {state:'open', comments:[], turns:{}, ...row}]));
const pulls = new Map(), runs = new Map(), requests = new Map(), log = [];
let identity = 5000;
const note = (kind, details) => log.push({kind, ...details});
const branch = name => { try { return git('rev-parse', '--verify', 'refs/heads/' + name); } catch { return null; } };
const branches = sha => git('for-each-ref', '--points-at', sha, '--format=%(refname:short)', 'refs/heads').split('\n');
// How many more runs of an issue get no machine, whatever their commit is
const noMachine = sha => !!world.withoutMachine && branches(sha).some(name => world.withoutMachine[issueOf(name)] > 0 && !!world.withoutMachine[issueOf(name)]--);
const issueOf = name => Number(/^cx-workflow\/(\d+)-/.exec(name)?.[1]);

// One run of the checks for each commit. It takes a moment, and longer if it was started again and gets no machine. During that time
// it looks as if it ran.
function run(sha) {
  if (!runs.has(sha)) { const job = ++identity; runs.set(sha, {id:++identity, job, check:job, attempt:1, at:Date.now(), idle:noMachine(sha)}); }  // The check of a job has its number.
  const row = runs.get(sha), {idle} = row, done = Date.now() - row.at > (idle && row.attempt > 1 ? 4000 : 300), time = ms => new Date(ms).toISOString();
  return {...row, status:done ? 'completed' : 'in_progress', conclusion:done ? idle ? 'failure' : 'success' : null, runner_id:idle ? 0 : 7, steps:idle ? [] : [{name:'test'}], started_at:time(row.at), completed_at:done ? time(row.at + 300) : null};
}
function pull(row) {
  if (row.state === 'open') row.head = branch(row.ref);
  let mergeable = row.draft ? 'draft' : run(row.head).status === 'completed' ? 'clean' : 'unstable';
  if (row.state === 'open') try { git('merge-tree', '--write-tree', branch('main'), row.head); } catch { mergeable = 'dirty'; }
  return {number:row.number, node_id:'PR_' + row.number, title:row.title, body:row.body, draft:row.draft, state:row.state, merged:!!row.merged, merge_commit_sha:row.merged || null,
    mergeable_state:mergeable, html_url:`https://github.com/${REPO}/pull/${row.number}`, head:{sha:row.head, ref:row.ref, repo:{full_name:REPO}}, base:{ref:'main', sha:row.base}};
}
function merge(row, sha, by) {
  if (row.merged) return note('merged-twice', {pull:row.number});
  const base = branch('main'), tree = git('merge-tree', '--write-tree', base, sha).split('\n')[0];
  const commit = git('commit-tree', tree, '-p', base, '-p', sha, '-m', 'Merge #' + row.number);
  git('update-ref', 'refs/heads/main', commit, base);
  Object.assign(row, {merged:commit, state:'closed', head:sha});
  note('merged', {issue:issueOf(row.ref), by});
  if (world.deletesBranches) git('update-ref', '-d', 'refs/heads/' + row.ref);
}

function rest(method, url, body) {
  const route = url.pathname.replace('/repos/' + REPO, ''), parts = route.split('/'), number = Number(parts[2]);
  const ok = (value, status = 200) => ({status, body:value}), missing = ok({message:'Not Found'}, 404);
  const list = (rows, key) => {
    const size = Number(url.searchParams.get('per_page') || 30), page = Number(url.searchParams.get('page') || 1);
    const items = rows.slice((page - 1) * size, page * size);
    return ok(key ? {total_count:rows.length, [key]:items} : items);
  };
  if (route === '/user') return ok({id:1, login:'sim'});
  if (!route) return ok({full_name:REPO, default_branch:'main'});
  if (route === '/branches/main') return ok({name:'main', protected:false, commit:{sha:branch('main')}});
  if (route.startsWith('/rules/branches/')) return list([]);
  if (route.startsWith('/git/ref/heads/')) { const sha = branch(decodeURIComponent(route.slice(15))); return sha ? ok({object:{sha}}) : missing; }
  if (route === '/pulls' && method === 'GET') {
    const head = url.searchParams.get('head')?.split(':')[1];
    return list([...pulls.values()].filter(row => (url.searchParams.get('state') === 'all' || row.state === 'open') && (!head || row.ref === head)).map(pull));
  }
  if (route === '/pulls') {
    if ([...pulls.values()].some(row => row.ref === body.head && row.state === 'open')) note('opened-twice', {ref:body.head});
    const row = {number:++identity, ref:body.head, title:body.title, body:body.body, draft:!!body.draft, state:'open', base:branch('main'), comments:[]};
    pulls.set(row.number, row);
    return ok(pull(row), 201);
  }
  if (/^\/pulls\/\d+$/.test(route)) return pulls.has(number) ? ok(pull(pulls.get(number))) : missing;
  if (/^\/pulls\/\d+\/merge-async$/.test(route)) {
    const uuid = randomUUID();
    requests.set(uuid, {pull:number, sha:body.sha, at:Date.now() + 100});
    return ok({status:'pending', details:{uuid, expected_head_sha:body.sha}}, 202);
  }
  if (/^\/pulls\/\d+\/merge-async\//.test(route)) {
    const request = requests.get(parts[4]), row = pulls.get(request.pull);
    if (!row.merged && Date.now() > request.at) merge(row, request.sha, 'cx');
    return ok({status:row.merged ? 'merged' : 'pending', details:{uuid:parts[4], expected_head_sha:request.sha}});
  }
  if (/^\/pulls\/\d+\/(reviews|comments)$/.test(route)) return list([]);
  if (/^\/issues\/\d+\/comments$/.test(route)) {
    const row = issues.get(number) || pulls.get(number);
    if (method === 'GET') return list(row.comments);
    const at = new Date().toISOString(), comment = {id:++identity, body:body.body, user:{id:1, login:'sim'}, author_association:'OWNER', created_at:at, updated_at:at};
    row.comments.push(comment);
    return ok(comment, 201);
  }
  if (/^\/issues\/\d+\/dependencies\/blocked_by$/.test(route)) return list([]);
  if (/^\/issues\/\d+$/.test(route)) {
    const row = issues.get(number);
    if (method === 'PATCH') { if (row.state === body.state) note('closed-twice', {issue:number}); else note('closed', {issue:number}); row.state = body.state; }
    return ok({number, title:row.title, body:row.body, state:row.state, comments:row.comments.length, user:{id:1, login:'sim'}});
  }
  const sha = parts[2], check = row => ({name:'test', head_sha:sha, status:row.status, conclusion:row.conclusion, started_at:row.started_at, completed_at:row.completed_at});
  if (route.endsWith('/status')) return ok({sha, state:'success', statuses:[]});
  if (route.endsWith('/statuses')) return list([]);
  if (route.endsWith('/check-runs')) { const row = run(sha); return list([{id:row.check, app:{id:15368}, ...check(row)}], 'check_runs'); }
  if (route === '/actions/workflows') return list([{id:1, path:'.github/workflows/test.yml', state:'active'}], 'workflows');
  if (route === '/actions/runs') {
    const head = url.searchParams.get('head_sha');
    if (!head || !runs.has(head)) return list([], 'workflow_runs');
    const {id, status, conclusion} = run(head);
    return list([{id, workflow_id:1, run_attempt:runs.get(head).attempt, head_sha:head, status, conclusion, event:'pull_request', path:'.github/workflows/test.yml', name:'test'}], 'workflow_runs');
  }
  if (/^\/actions\/runs\/\d+\/jobs$/.test(route)) {
    const [head] = [...runs].find(([, row]) => row.id === Number(parts[3])), row = run(head);
    return list([{id:row.job, run_id:row.id, name:'test', head_sha:head, status:row.status, conclusion:row.conclusion, runner_id:row.runner_id, steps:row.steps, started_at:row.started_at, completed_at:row.completed_at}], 'jobs');
  }
  if (/^\/actions\/runs\/\d+(\/rerun-failed-jobs)?$/.test(route)) {
    const [head, row] = [...runs].find(([, row]) => row.id === Number(parts[3]));
    if (method === 'GET') return ok({id:row.id, head_sha:head, run_attempt:row.attempt, status:run(head).status, conclusion:run(head).conclusion});
    if (world.noReruns) return ok({message:'Resource not accessible by personal access token'}, 403);
    if (run(head).conclusion !== 'failure') note('started-twice', {run:row.id});
    note('rerun', {run:row.id});
    Object.assign(row, {attempt:row.attempt + 1, job:++identity, at:Date.now(), idle:noMachine(head)});
    row.check = row.job;
    return ok({}, 201);
  }
  if (/^\/check-runs\/\d+\/annotations$/.test(route)) return list([{annotation_level:'failure', path:'.github', message:'The job was not started because recent account payments have failed or your spending limit needs to be increased. Please check the \'Billing & plans\' section in your settings'}]);
  if (route.startsWith('/compare/')) return ok({commits:[]});
  note('unknown-request', {method, route});
  return missing;
}

function control(request) {
  if (request.turn) {
    const issue = issues.get(request.issue), n = issue.turns[request.turn] = (issue.turns[request.turn] || 0) + 1, plan = issue.does?.[request.turn];
    return {does:typeof plan === 'string' ? plan : plan?.[n - 1]};
  }
  if (request.elsewhere) { Object.assign(world.elsewhere ||= {}, request.elsewhere); return {}; }
  if (request.close) { issues.get(request.close).state = 'closed'; return {}; }
  if (request.owner) {
    const row = [...pulls.values()].find(row => issueOf(row.ref) === request.issue && row.state === 'open');
    if (request.owner === 'merges') merge(row, branch(row.ref), 'owner'); else row.state = 'closed';
    return {};
  }
  return {log, issues:[...issues.values()].map(({number, state, turns}) => ({number, state, turns})), pulls:[...pulls.values()].map(({comments, ...row}) => ({...row, comments:comments.map(comment => comment.body)}))};
}

http.createServer((request, response) => {
  const parts = [];
  request.on('data', part => parts.push(part));
  request.on('end', () => {
    let answer;
    try {
      const url = new URL(request.url, 'https://api.github.com'), body = parts.length ? JSON.parse(Buffer.concat(parts)) : undefined;
      // What GitHub refuses. Without `done`, the request has no effect.
      const refusal = world.refusals?.find(rule => rule.method === request.method && new RegExp(rule.path).test(url.pathname) && !rule.used && (rule.seen = (rule.seen || 0) + 1) > (rule.after || 0));
      if (refusal) { refusal.used = true; note('refused', {path:url.pathname, status:refusal.status}); }
      if (url.pathname === '/__world') answer = {status:200, body:control(body)};
      else if (refusal && !refusal.done) answer = {status:refusal.status, body:{message:'Refused by the test'}};
      // What a saved answer waits for: one issue, with the text of the pull requests that name it
      else if (url.pathname === '/graphql' && 'k' in body.variables) {
        const {o, n, k} = body.variables, own = o + '/' + n === REPO, row = own ? issues.get(k) : world.elsewhere?.[o + '/' + n + '#' + k], at = '2027-01-01T00:00:00Z';
        const merged = own ? [...pulls.values()].filter(pull => pull.merged && issueOf(pull.ref) === k).map(pull => ({number:pull.number, title:pull.title, body:pull.body, headRefName:pull.ref, commit:pull.merged})) : row?.pulls || [];
        const named = merged.map(({commit, ...pull}) => ({source:{__typename:'PullRequest', merged:true, mergedAt:at, baseRefName:pull.baseRefName || 'main', mergeCommit:{oid:commit}, repository:{nameWithOwner:o + '/' + n}, ...pull}}));
        note('watched', {name:o + '/' + n + '#' + k, at:Date.now()});
        answer = {status:200, body:{data:{repository:row ? {defaultBranchRef:{name:'main'}, issueOrPullRequest:{__typename:'Issue', state:row.state.toUpperCase(), stateReason:row.state === 'closed' ? 'COMPLETED' : null, closedAt:row.state === 'closed' ? at : null,
          closed:{nodes:[{closer:null}]}, named:{nodes:named}}} : null}, ...(!row && {errors:[{type:'NOT_FOUND'}]})}};
      }
      else if (url.pathname === '/graphql' && body.query.includes('issueOrPullRequest')) {
        const {variables} = body, data = {};
        for (let i = 0; 'k' + i in variables; i++) {
          const row = variables['o' + i] + '/' + variables['n' + i] === 'sim/board' ? issues.get(variables['k' + i]) : null;
          data['r' + i] = {issueOrPullRequest:row ? {__typename:'Issue', state:(row.state || 'open').toUpperCase(), stateReason:'COMPLETED', closedAt:'2027-01-01T00:00:00Z'} : null};
        }
        answer = {status:200, body:{data}};
      }
      else if (url.pathname === '/graphql') {
        pulls.get(Number(body.variables.id.slice(3))).draft = false;
        answer = {status:200, body:{data:{markPullRequestReadyForReview:{pullRequest:{id:body.variables.id, isDraft:false}}}}};
      } else answer = rest(request.method, url, body);
      if (refusal) answer = {status:refusal.status, body:{message:'Refused by the test'}};
    } catch (error) {
      note('mistake-of-the-test', {url:request.url, error:String(error.stack).slice(0,300)});
      answer = {status:500, body:{message:'Mistake of the test'}};
    }
    response.writeHead(answer.status, {'content-type':'application/json'});
    response.end(JSON.stringify(answer.body));
  });
}).listen(directory + '/gh.sock', () => console.log('ready'));
