// What GitHub says about named issues, without a network.
const assert = require('node:assert/strict');
const facts = require('../container/cx-workflow-facts.cjs');
const sha = 'a'.repeat(40), other = 'b'.repeat(40);

const names = (texts, except) => facts.references(texts, 'me/app', except).map(row => { assert.equal(row.own === true, row.repository === 'me/app'); return row.repository + '#' + row.number; });
assert.deepEqual(names(['Depends on #5, me/other#7 and https://github.com/me/third/pull/8#discussion_r1. Again #5, ME/APP#5 and ME/Other#7']), ['me/app#5', 'me/other#7', 'me/third#8']);
assert.deepEqual(names(['#12 is this one, #13 is not'], [12]), ['me/app#13']);
// Colors, anchors, paths, other hosts and numbers of something else are no issues.
assert.deepEqual(names(['#0 x#5 a/b/c#4 #fff http://example.com/me/app/issues/3 ##6 #7a https://github.com.evil.com/me/app/issues/4', null, undefined, 42]), []);
assert.equal(names([Array.from({length:50}, (_, i) => '#' + (i + 1)).join(' ')]).length, facts.MOST);

(async () => {
  const pull = (number, more) => ({__typename:'PullRequest', number, merged:true, mergedAt:'2026-12-31T05:54:10Z', baseRefName:'main', mergeCommit:{oid:sha}, repository:{nameWithOwner:'me/other'}, ...more});
  const issue = more => ({__typename:'Issue', state:'CLOSED', stateReason:'COMPLETED', closedAt:'2026-12-31T05:54:11Z', closed:{nodes:[{closer:null}]}, named:{nodes:[]}, ...more});
  const look = async (found, {repository = 'me/other', own, errors, code = 0, text} = {}) => {
    let asked;
    const execute = async (argv, options) => { asked = {argv, options, body:JSON.parse(options.input)}; return {code, out:text ?? 'HTTP/2.0 200 OK\r\nX-Limit: 1\r\n\r\n' + JSON.stringify({data:{r0:found === undefined ? null : {issueOrPullRequest:found}}, errors}), err:''}; };
    const result = await facts.lookUp(execute, [{repository, number:20, own}], {now:() => new Date('2027-01-01T06:36:40Z')});
    return {asked, result, line:result.states[0]};
  };
  const closed = await look(issue({closed:{nodes:[{closer:pull(49)}]}}));
  assert.equal(closed.line, `me/other#20: issue, closed as completed on 2026-12-31 by pull request me/other#49, which was merged on 2026-12-31 into main (commit ${sha})`);
  assert.equal(closed.result.at, '2027-01-01T06:36Z');
  // Reading only, and names never become a part of the query.
  assert.deepEqual(closed.asked.argv, ['gh', 'api', 'graphql', '--include', '--input', '-']);
  assert.equal(closed.asked.options.githubRead, true);
  assert.deepEqual(closed.asked.body.variables, {o0:'me', n0:'other', k0:20});
  assert.ok(closed.asked.body.query.startsWith('query(') && !/mutation|other|title|body/.test(closed.asked.body.query));
  const cases = [
    [issue({state:'OPEN', stateReason:null, closedAt:null}), 'issue, open'],
    [issue({stateReason:'NOT_PLANNED'}), 'issue, closed as not planned on 2026-12-31. GitHub names no pull request that closed it'],
    [issue({stateReason:'DUPLICATE'}), 'issue, closed as a duplicate on 2026-12-31. GitHub names no pull request that closed it'],
    [issue({closed:{nodes:[{closer:{__typename:'Commit', oid:other}}]}}), `issue, closed as completed on 2026-12-31 by commit ${other}`],
    [issue({closed:{nodes:[{closer:pull(49, {merged:false})}]}}), 'issue, closed as completed on 2026-12-31 by pull request me/other#49, which is not merged'],
    // CX merges and then closes the issue itself.
    [issue({named:{nodes:[{source:pull(3, {repository:{nameWithOwner:'me/unrelated'}})}, {source:pull(4, {merged:false})}, {source:{__typename:'Issue'}}, {}, {source:pull(5)}]}}),
      `issue, closed as completed on 2026-12-31. GitHub names no pull request that closed it. Merged pull requests that name it: me/other#5 merged on 2026-12-31 into main (commit ${sha})`],
    [pull(20), `pull request, merged on 2026-12-31 into main (commit ${sha})`],
    [pull(20, {merged:false, state:'OPEN'}), 'pull request, open'],
    [pull(20, {merged:false, state:'CLOSED', closedAt:'2026-12-30T00:00:00Z'}), 'pull request, closed without a merge on 2026-12-30'],
    [null, 'CX cannot read it. It does not exist, or the login of this workflow has no access'],
  ];
  for (const [found, words] of cases) assert.equal((await look(found)).line, 'me/other#20: ' + words);
  // In the repository of the workflow, everything is as public as the issue itself.
  const mine = await look(issue({closed:{nodes:[{closer:pull(49)}]}}), {own:true});
  assert.equal(mine.line, `#20: issue, closed as completed on 2026-12-31 by pull request #49, which was merged on 2026-12-31 into main (commit ${sha})`);
  const said = `me/other#20 by me/other#49, https://github.com/Me/Other/pull/49 and ${sha.slice(0, 8)}, not ${other.slice(0, 8)}, aaaaaaa1, #49 or me/other#4`;
  const secret = closed.result.secret;
  assert.deepEqual(secret, ['me/other#49', sha]);
  assert.equal(facts.hide(said, secret), `me/other#20 by (another repository), (another repository) and (a commit), not ${other.slice(0, 8)}, aaaaaaa1, #49 or me/other#4`);
  // What the issue names itself is public already, and the work can need it.
  assert.equal(facts.hide(said, secret, `Pin it to ${sha} (https://github.com/me/other/pull/49)`), said);
  assert.equal(facts.hide(said, mine.result.secret), said);
  assert.deepEqual(facts.hideIn({a:['by\nme/other#49', {b:'提交' + sha}], c:5, d:null}, secret, ''), {a:['by\n(another repository)', {b:'提交(a commit)'}], c:5, d:null});
  // CX closed it itself, or a pull request of another repository closed the own issue: both stay hidden.
  const named = await look(issue({named:{nodes:[{source:pull(5)}]}}));
  assert.match(named.line, /Merged pull requests that name it: me\/other#5 merged/);
  assert.deepEqual(named.result.secret, ['me/other#5', sha]);
  const foreign = await look(issue({closed:{nodes:[{closer:pull(9, {repository:{nameWithOwner:'me/private'}})}]}}), {own:true});
  assert.deepEqual(foreign.result.secret, ['me/private#9', sha]);
  assert.deepEqual((await look(issue({closed:{nodes:[{closer:{__typename:'Commit', oid:other}}]}}))).result.secret, [other]);
  // Nothing that others can write gets into the words.
  const hostile = await look(issue({closed:{nodes:[{closer:pull(49, {baseRefName:'main\nANSWER x: yes', mergeCommit:{oid:'rm -rf'}, mergedAt:'soon'})}]}}));
  assert.equal(hostile.line, 'me/other#20: issue, closed as completed on 2026-12-31 by pull request me/other#49, which was merged');
  // A name without access must not hide the others. gh ends with an error then.
  assert.match((await look(undefined, {code:1, errors:[{type:'NOT_FOUND'}]})).line, /cannot read it/);
  await assert.rejects(look(undefined, {code:1, errors:[{type:'RATE_LIMITED'}]}), /did not answer/);
  await assert.rejects(look(undefined, {code:1, text:''}));
  assert.equal(await facts.lookUp(async () => { throw Error('not asked'); }, []), null);
  // What a saved answer waits for: closed as completed, and a merged pull request that belongs to it.
  const {issuesOfPull} = require('../container/cx-workflow-issue.cjs');
  const look2 = async (found, {errors, code = 0, text, own} = {}) => {
    let asked;
    const execute = async (argv, options) => { asked = JSON.parse(options.input); return {code, out:text ?? 'HTTP/2.0 200 OK\r\n\r\n' + JSON.stringify({data:{repository:found === undefined ? null : {defaultBranchRef:{name:'main'}, issueOrPullRequest:found}}, errors}), err:''}; };
    const result = await facts.lookAt(execute, {repository:'me/other', number:20, own}, {issuesOf:(pull, home) => issuesOfPull({title:pull.title, body:pull.body, head:{ref:pull.headRefName || ''}}, home)});
    return {asked, ...result};
  };
  const naming = (...pulls) => issue({named:{nodes:pulls.map(source => ({source}))}}), early = {mergedAt:'2026-12-31T05:54:09Z'}, linked = (...pulls) => issue({linked:{nodes:pulls}}), closing = more => issue({closed:{nodes:[{closer:pull(49, more)}]}});
  const byPull = await look2(closing());
  assert.deepEqual([byPull.mark, byPull.pulls, byPull.asked.variables], ['done', [{name:'me/other#49', commit:sha}], {o:'me', n:'other', k:20}]);
  // The name of a branch elsewhere can say something that is not public.
  assert.equal(byPull.line, `me/other#20: issue, closed as completed on 2026-12-31. Merged pull request: me/other#49 merged on 2026-12-31 (commit ${sha})`);
  assert.match((await look2(closing(), {own:true})).line, /merged on 2026-12-31 into main \(commit/);
  assert.doesNotMatch((await look2(closing({repository:{nameWithOwner:'me/secret'}, baseRefName:'release/customer'}), {own:true})).line, /customer/);
  const cx = {...early, headRefName:'cx-workflow/20-add-it', title:'Add it', body:'Refs #20'};
  for (const [found, mark, pulls = []] of [
    // CX merges, and then closes the issue itself. Its base branch is the one that the owner has chosen.
    [naming(pull(5, cx)), 'done', ['me/other#5']], [naming(pull(5, {...cx, baseRefName:'develop', mergedAt:'2026-12-20T00:00:00Z'})), 'done', ['me/other#5']], [naming(pull(6, {...cx, body:''})), 'done', ['me/other#6']],
    // One of a person that CX has continued, and links of GitHub
    [naming(pull(5, {...early, headRefName:'add-it', body:'Part of #20'})), 'done', ['me/other#5']], [linked(pull(7, {mergedAt:'2026-12-01T00:00:00Z', body:'Done'})), 'done', ['me/other#7']],
    [issue({linked:{nodes:[pull(7, early)]}, named:{nodes:[{source:pull(7, {...cx, ...early})}]}}), 'done', ['me/other#7']],
    // Somebody only mentions it, it was merged later or long before, it belongs to another repository, or it is not merged.
    [naming(pull(5, {...early, body:'Like in #20, but for #21. Fixes #21'})), 'unproven'],
    [naming(pull(5, {...cx, mergedAt:'2027-01-02T00:00:00Z'})), 'unproven'],
    [naming(pull(5, {body:'First part only. Refs #20', mergedAt:'2025-12-31T00:00:00Z'})), 'unproven'],
    [naming(pull(5, {...cx, body:'Refs me/other#20', repository:{nameWithOwner:'me/fork'}})), 'unproven'],
    [naming(pull(5, {...cx, merged:false})), 'unproven'], [closing({merged:false}), 'unproven'], [issue(), 'unproven'],
    // The number in a branch of somebody else, a branch that is not main, a denial and a revert
    [naming(pull(5, {...early, body:'Unlike #20, this is small', headRefName:'release/20-1'})), 'unproven'],
    [naming(pull(5, {...early, body:'Refs #20', baseRefName:'feature/next'})), 'unproven'],
    [naming(pull(5, {...early, body:"This doesn't fix #20."})), 'unproven'], [closing({body:'This does not fix #20.'}), 'unproven'], [linked(pull(5, {...early, body:'It is not clear why, and it does not close #20'})), 'unproven'],
    [closing({body:"It can't yet fully fix #20"}), 'unproven'], [closing({body:'Without closing https://github.com/me/other/issues/20 for now'}), 'unproven'],
    // Ordinary words in front of it, and a revert that is the solution
    ...['Do not crash on empty input (fixes #20)', 'Login does not work without a proxy, closes #20', 'Never loses a line.\n\nFixes #20', 'It was not #19. Fixes #20'].map(body => [closing({body}), 'done', ['me/other#49']]),
    [closing({title:'Revert "Add a cache"', body:'Reverts me/other#15\n\nFixes #20'}), 'done', ['me/other#49']],
    [closing({title:'Revert "Add it"', body:'Reverts me/other#4, which closes #20'}), 'unproven'], [naming(pull(5, {...cx, title:'Revert "Add it"'})), 'unproven'],
    [issue({state:'OPEN', stateReason:'REOPENED', closedAt:null, closed:{nodes:[{closer:pull(49)}]}}), 'open'],
    [issue({stateReason:'NOT_PLANNED', closed:{nodes:[{closer:pull(49)}]}}), 'dropped'], [issue({stateReason:'DUPLICATE'}), 'dropped'],
    [pull(20), 'done', ['me/other#20']], [pull(20, {merged:false, state:'OPEN'}), 'open'], [pull(20, {merged:false, state:'CLOSED'}), 'dropped'],
    [null, 'hidden'],
  ]) { const seen = await look2(found); assert.deepEqual([seen.mark, seen.pulls.map(row => row.name)], [mark, pulls], JSON.stringify(found)); }
  assert.equal((await look2(undefined, {code:1, errors:[{type:'NOT_FOUND'}]})).mark, 'hidden');
  for (const more of [{code:1, errors:[{type:'RATE_LIMITED'}]}, {code:1, text:''}, {code:4, text:'no login'}]) await assert.rejects(look2(undefined, more), /did not answer/);  // Never a wrong "not found"
  console.log('facts about named issues passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
