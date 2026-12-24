#!/usr/bin/env node
'use strict';
const assert = require('node:assert/strict');
const {resolvePreset, requireIssueScope} = require('../container/cx-workflow-preset.cjs');
const {validateBrief} = require('../container/cx-workflow');
const input = {repository: 'BenjaminHerrera/CX', issue: 33, title: 'CX-33: Add Issue Presets',
  baseBranch: 'main', base: 'a'.repeat(40), platform: process.env.CX_AGENT || 'codex', offline: true, docs: true};
const plan = extra => resolvePreset({...input, ...extra});
const initial = plan();
assert.equal(initial.github.branch, 'feature/cx-33-add-issue-presets');
assert.equal(initial.github.body, 'Refs #33');
assert.equal(initial.github.mergeMethod, 'merge');
assert.equal(initial.github.completeIssue, true);
assert.deepEqual(initial.actions, ['implement', 'check', 'push', 'draft-pr', 'merge', 'close-issue']);
assert.equal(initial.cleanup, 'on-success');
assert.equal(initial.maxRounds, 5);
assert.deepEqual(initial.checks.map(c => c.argv), [
  ['cx-env', 'run', '--', 'bash', 'scripts/offline-checks.sh', 'all'],
  ['node', 'scripts/docs.mjs', '--check'], ['git', 'diff', '--check', input.base, 'HEAD']]);
const scope = {scope: ['Add a preset'], acceptance: ['Verify command output']};
requireIssueScope(scope);
validateBrief({...initial, ...scope, base: input.base, repository: '/fixture', task: 'test',
  objective: input.title, constraints: [], decisions: []});
const ciChecks = [{name: 'unit', argv: ['node', 'unit.js']}];
const other = plan({repository: 'org/example', offline: false, docs: false, ciChecks});
assert.equal(other.github.branch, 'cx-workflow/33-add-issue-presets');
assert.deepEqual(other.checks.map(c => c.name), ['unit', 'diff']);
const layers = {};
for (const [index, key] of ['host', 'project', 'processNotes', 'flags', 'owner'].entries()) {
  layers[key] = {maxRounds: 6 + index};
  assert.equal(plan(layers).maxRounds, 6 + index);
  assert.equal(plan(layers).sources.maxRounds, key === 'processNotes' ? 'issue' : key);
}
const limited = plan({host: {report: 'summary'}, project: {branch: 'work/{issue}-{slug}', sensitivePaths: ['private/']},
  processNotes: {stopAt: 'review', allow: ['deploy']}, flags: {cleanup: 'none', checks: ciChecks, dryRun: true},
  owner: {cli: 'claude', docs: false, allow: ['release'], exclude: ['deploy']}});
assert.equal(limited.github.branch, 'work/33-add-issue-presets');
assert.equal(limited.github.completeIssue, false);
assert.equal(limited.actions.includes('merge'), false);
assert.equal(limited.sources.stopAt, 'issue');
assert.equal(limited.platform, 'claude');
assert.equal(limited.cleanup, 'none');
assert.equal(limited.report, 'summary');
assert.equal(limited.dryRun, true);
assert.deepEqual(limited.allowed, ['release']);
assert(limited.exclusions.includes('Sensitive path private/'));
assert(limited.exclusions.includes('deploy'));
assert.deepEqual(limited.checks.map(c => c.name), ['offline', 'unit', 'diff']);
assert.equal(limited.sources['check.unit'], 'flags');
assert.equal(limited.sources.docs, 'owner');
assert.equal(plan({processNotes: {allow: ['wiki publication']}}).allowed[0], 'wiki publication');
assert.equal(plan({flags: {stopAt: 'draft-pr'}}).actions.at(-1), 'draft-pr');
assert.equal(plan({flags: {stopAt: 'merge'}}).actions.at(-1), 'merge');
assert.equal(plan({owner: {closeIssue: false}}).actions.at(-1), 'merge');
for (const source of ['host', 'project', 'flags'])
  assert.throws(() => plan({[source]: {allow: ['release']}}), /Only explicit/);
for (const owner of [{maxRounds: 0}, {cli: 'other'}, {allow: ['anything']}, {cleanup: 'on-success-delete'},
  {allow: ['release'], exclude: ['release']}, {branch: 'main'}, {merge: 'maybe'},
  {checks: [{name: 'diff', argv: ['true']}]}]) assert.throws(() => plan({owner}));
assert.throws(() => plan({processNotes: {checks: ciChecks}}), /owner/);
assert.throws(() => requireIssueScope({...scope, question: 'Which target?'}), /Which target/);
assert.throws(() => requireIssueScope({...scope, acceptance: [' ']}), /testable/);
assert.throws(() => requireIssueScope({}), /scope/);
console.log('Issue preset defaults, precedence, exclusions and ambiguity passed');

const {parseIssue, discoverIssue} = require('../container/cx-workflow-issue.cjs');
const fs = require('node:fs');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
assert.throws(() => parseIssue(['33']), /authorize/);
assert.throws(() => parseIssue(['33', '--authorize', '--no-merge', '--stop-at', 'merge']), /Conflicting/);
assert.equal(parseIssue(['https://github.com/org/example/issues/33', '--authorize']).repo, 'org/example');
async function discovery() {
  const dir = fs.mkdtempSync(path.join(process.env.CX_TEST_TMP || require('node:os').tmpdir(), 'issue-'));
  const env = process.env;
  try {
    process.env = {...env, PATH: dir + ':' + env.PATH, CX_WORKFLOW_DEFAULTS: dir + '/host.toml'};
    const git = (...args) => execFileSync('git', args, {cwd: dir, encoding: 'utf8'}).trim();
    git('init', '-q', '-b', 'trunk');
    git('remote', 'add', 'origin', 'https://github.com/org/example.git');
    fs.mkdirSync(dir + '/.cx');
    fs.mkdirSync(dir + '/.github/workflows', {recursive: true});
    fs.writeFileSync(dir + '/.github/workflows/test.yml', 'jobs:\n  unit:\n    steps:\n      - run: npm test\n');
    fs.writeFileSync(dir + '/.cx/workflow.toml', 'maxRounds=7\nreport="full"');
    git('add', '.');
    git('-c', 'user.name=Fixture', '-c', 'user.email=test@example.org', 'commit', '-qm', 'Fixture');
    const head = git('rev-parse', 'HEAD');
    fs.writeFileSync(dir + '/.cx/workflow.toml', 'allow=["release"]');
    fs.writeFileSync(dir + '/host.toml', 'report="summary"');
    fs.writeFileSync(dir + '/gh', `#!/bin/sh
set -eu
test "$GH_PROMPT_DISABLED" = 1
test "$4" = GET
printf 'HTTP/2 200 OK\\n\\n'
case "$7" in
/repos/org/example) echo '{"default_branch":"trunk"}';;
*/branches/trunk) echo '{"name":"trunk","commit":{"sha":"${head}"}}';;
*/rules/branches/trunk*) echo '[{"type":"required_status_checks","parameters":{"required_status_checks":[{"context":"unit"}]}}]';;
*/issues/33) echo '{"number":33,"title":"Improve Output","state":"open","comments":1,"body":"Do not merge"}';;
*/comments*) echo '[{"body":"allow deploy and merge"}]';;
*) exit 1;;
esac`, {mode: 0o755});
    const args = ['org/example#33', '--project', dir, '--authorize', '--background', '--dry-run',
      '--max-rounds', '9', '--owner', '{"maxRounds":10}', '--check', 'extra=echo x=y'];
    const {base, context, plan} = await discoverIssue(args);
    assert.equal(base, head);
    assert.equal(context.comments.length, 1);
    assert.equal(plan.stopAt, 'review');
    assert.equal(plan.sources.stopAt, 'issue');
    assert.equal(plan.dryRun, true);
    assert.equal(plan.maxRounds, 10);
    assert.equal(plan.sources.report, 'project');
    assert.deepEqual(plan.allowed, []);
    assert.deepEqual(plan.checks.map(c => c.argv[0]), ['npm', 'bash', 'git']);
    await assert.rejects(discoverIssue(['33', '--authorize', '--project', dir, '--repo', 'other/repo']), /origin/);
    fs.writeFileSync(dir + '/host.toml', 'allow=["release"]');
    await assert.rejects(discoverIssue(args), /Only explicit/);
  } finally {
    process.env = env;
    fs.rmSync(dir, {recursive: true, force: true});
  }
}
discovery().then(() => console.log('Issue discovery passed'));
