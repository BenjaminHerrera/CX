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
