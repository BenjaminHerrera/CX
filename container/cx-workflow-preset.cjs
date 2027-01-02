'use strict';

const {validateGitHub} = require('./cx-workflow-github.cjs');
// How far CX goes by itself. The computer reads the same file for the limits that the supervisor keeps. null means no end.
const TIERS = require('./cx-limits.json');
const most = TIERS.marathon;

const standing = ['release', 'version change', 'wiki publication', 'deploy',
  'CI settings', 'repository settings', 'security-sensitive paths'];
const choices = {
  cli: ['codex', 'claude'],
  sandbox: ['read-only', 'workspace-write', 'danger-full-access'],
  permissionMode: ['manual', 'acceptEdits', 'plan', 'dontAsk'],
  dispatch: ['native', 'independent'],
  cleanup: ['none', 'on-success'],
  stopAt: ['draft-pr', 'review', 'merge', 'complete'],
  report: ['summary', 'full'],
  tier: Object.keys(TIERS),
};
const switches = ['dryRun', 'closeIssue', 'docs'];
const lists = ['allow', 'exclude', 'sensitivePaths'];
// How long a step may take, and how often CX repeats one that failed. The text of an issue cannot set them.
const limits = {stallSeconds: [60,604800], actionSeconds: [60,most.actionSeconds], reviewSeconds: [60,most.reviewSeconds],
  checkSeconds: [60,most.checkSeconds], retries: [0,5]};
const validText = value => typeof value === 'string' && value.trim() && !/[\x00-\x1f]/.test(value);

function validateSetting(source, key, value) {
  if (source === 'issue' && ['sandbox', 'permissionMode', 'dispatch'].includes(key))
    throw Error('Issue text cannot set execution permissions');
  if (key === 'tier' && source === 'issue') throw Error('Only the owner chooses the limits, not the text of an issue');
  if (key === 'tier' && source === 'owner') throw Error('Choose the limits with --limits ' + Object.keys(TIERS).join('|'));
  let ok = false;
  if (Object.hasOwn(choices, key)) ok = choices[key].includes(value);
  if (switches.includes(key)) ok = typeof value === 'boolean';
  if (key === 'maxRounds') {
    if (!Number.isInteger(value) || value < 1 || value > most.correctionRounds)
      throw Error('maxRounds must be an integer from 1 through ' + most.correctionRounds);
    return;
  }
  if (key === 'maxParallel' && ['host', 'project'].includes(source)) ok = Number.isSafeInteger(value) && value > 0 && value <= 20;
  if (Object.hasOwn(limits, key) && source !== 'issue') ok = Number.isSafeInteger(value) && value >= limits[key][0] && value <= limits[key][1];
  if (key === 'branch') ok = validText(value);
  if (key === 'requiredChecks') ok = ['owner','project','host'].includes(source) &&
    Array.isArray(value) && value.every(validText);
  if (lists.includes(key)) ok = Array.isArray(value) && value.every(validText);
  if (key === 'checks') {
    ok = Array.isArray(value) && value.every(c => validText(c?.name) && c.name.length <= 120 &&
      Array.isArray(c.argv) && c.argv.length && c.argv.every(x => typeof x === 'string' && !x.includes('\0')) &&
      validText(c.argv[0])) && new Set(value.map(c => c.name)).size === value.length;
    // An issue's prose cannot supply executable commands.
    if (source === 'issue') throw Error('Ask the owner to supply issue checks explicitly');
  }
  if (!ok) throw Error('Unknown or invalid ' + source + ' preset setting ' + key);
  if (key === 'allow' && value.length && !['owner', 'issue'].includes(source))
    throw Error('Only explicit owner or issue instructions can lift standing exclusions');
  if (key === 'allow' && value.some(item => !standing.includes(item)))
    throw Error('Unknown standing exclusion');
}

// Tests that CX adds by itself
const BUILT_IN = ['offline', 'docs', 'diff'];

// Inputs are normalized by the dispatcher. Only explicit issue process notes
// belong in processNotes, never linked material or comment suggestions.
function resolvePreset({repository, issue, title, base, baseBranch, platform,
  offline = false, docs = false, ciChecks = [], requiredChecks = [], discovery, draftWorkflows = [], unavailableRules, inferChecks,
  host = {}, project = {}, processNotes = {}, flags = {}, owner = {}, skipChecks = [], maybeSkip = []}) {
  if (!validText(title) || !validText(repository) || !validText(baseBranch) ||
      !Number.isSafeInteger(issue) || issue < 1 || typeof base !== 'string' || !/^[a-f0-9]{40}$/.test(base))
    throw Error('Which issue, repository and resolved base should be used?');
  const slug = title.toLowerCase().replace(/^cx-\d+\s*[:–—-]?\s*/, '')
    .replace(/[^a-z0-9]+/g, '-').slice(0, 64).replace(/^-|-$/g, '') || 'issue';
  const prefix = repository.toLowerCase() === 'benjaminherrera/cx' ? 'feature/cx-' : 'cx-workflow/';
  const override = owner?.requiredChecks ?? project?.requiredChecks ?? host?.requiredChecks;
  if (override !== undefined) discovery = undefined;
  const selected = override ?? discovery?.jobs.flatMap(job=>job.names) ?? [];
  if (Array.isArray(selected)) requiredChecks = [...requiredChecks,...new Set(selected.filter(name=>
    validText(name) && !requiredChecks.some(rule=>(rule.context || rule) === name)))];
  if (!offline && inferChecks && requiredChecks.length)
    ciChecks = inferChecks(requiredChecks.map(check=>typeof check==='string'?{context:check}:check));
  const defaults = {cli: platform, dispatch: 'native', cleanup: 'on-success', tier: 'standard', stopAt: 'complete',
    dryRun: false, closeIssue: true, docs, report: 'full', branch: prefix + issue + '-' + slug,
    checks: offline ? [{name: 'offline', argv: ['cx-env', 'run', '--', 'bash', 'scripts/offline-checks.sh', 'all']}] : ciChecks};
  let asked;
  const settings = {}, sources = {}, checks = new Map(), restrictions = new Map(), paths = new Map();
  for (const item of standing) restrictions.set(item, {excluded: true, source: 'preset'});
  // Fold low to high. Checks merge by name and sensitive paths accumulate.
  for (const [source, layer] of Object.entries({preset: defaults, host, project, issue: processNotes, flags, owner})) {
    if (!layer || typeof layer !== 'object' || Array.isArray(layer)) throw Error('Invalid preset layer ' + source);
    for (const [key, value] of Object.entries(layer)) {
      validateSetting(source, key, value);
      if (key === 'checks') {
        for (const check of value) {
          if (source !== 'preset' && BUILT_IN.includes(check.name))
            throw Error('Cannot replace a built-in check');
          checks.set(check.name, {name: check.name, argv: check.argv});
          sources['check.' + check.name] = source === 'preset' && !offline ? 'ci' : source;
        }
      } else if (key === 'sensitivePaths') {
        for (const path of value) paths.set(path, source);
      } else if (key === 'allow' || key === 'exclude') {
        for (const item of value) {
          if (layer.allow?.includes(item) && layer.exclude?.includes(item))
            throw Error('Conflicting exclusions in ' + source);
          restrictions.set(item, {excluded: key === 'exclude', source});
        }
      } else if (key === 'maxRounds' && source === 'issue') asked = value;
      else {
        settings[key] = value;
        sources[key] = source;
      }
    }
  }
  if (settings.maxRounds === undefined) {
    settings.maxRounds = TIERS[settings.tier].correctionRounds;
    sources.maxRounds = 'preset';
  }
  // Whoever writes an issue can ask for fewer rounds, never for more than the owner allows.
  if (asked < settings.maxRounds && !['flags','owner'].includes(sources.maxRounds)) {
    settings.maxRounds = asked;
    sources.maxRounds = 'issue';
  }
  const {cli, cleanup, maxRounds, stopAt, dryRun, report, branch} = settings;
  const policy = cli === 'codex' ? 'sandbox' : 'permissionMode';
  if (settings[cli === 'codex' ? 'permissionMode' : 'sandbox'])
    throw Error('Execution policy does not match the selected CLI');
  sources[policy] ??= 'preset';
  const execution = {[policy]: settings[policy] ?? (cli === 'codex' ? 'danger-full-access' : 'acceptEdits')};
  if (settings.dispatch === 'native') {
    execution.workers = {dispatch: 'native', hookAuthorization: 'authorize'};
    sources.hookAuthorization = sources.dispatch;
  }
  const actions = ['implement', 'check', 'push', 'draft-pr'];
  if (['merge', 'complete'].includes(stopAt)) actions.push('merge');
  const completeIssue = stopAt === 'complete' && settings.closeIssue;
  if (completeIssue) actions.push('close-issue');
  const github = {repository, issue, baseBranch, branch: branch.replaceAll('{issue}', issue).replaceAll('{slug}', slug),
    title, body: 'Refs #' + issue, mergeMethod: 'merge', completeIssue, requiredChecks};
  validateGitHub({actions, github});
  if (github.branch === baseBranch) throw Error('Issue branch must differ from the base branch');
  // What the owner leaves out for this issue only. The tests that CX adds by itself always run.
  skipChecks = [...skipChecks, ...maybeSkip.filter(name => checks.has(name) && !skipChecks.includes(name))];
  for (const name of skipChecks) {
    if (BUILT_IN.includes(name)) throw Error('CX always runs the check ' + name + '. It cannot be left out');
    if (!checks.has(name)) throw Error('Issue #' + issue + ' has no check with the name ' + name + '. It has: ' + ([...checks.keys()].join(', ') || 'none'));
    checks.delete(name);
    delete sources['check.' + name];
  }
  if (!checks.size && skipChecks.length) throw Error('No local test is left for issue #' + issue + '. Give one with --check-for ' + issue + ":'NAME=COMMAND'");
  if (!checks.size) throw Error('Which local test command should run? Supply a check with --check name=command.');
  if (settings.docs) {
    checks.set('docs', {name: 'docs', argv: ['node', 'scripts/docs.mjs', '--check']});
    sources['check.docs'] = sources.docs;
  }
  checks.set('diff', {name: 'diff', argv: ['git', 'diff', '--check', base, 'HEAD']});
  sources['check.diff'] = 'preset';
  const exclusions = [], allowed = [];
  for (const [item, {excluded, source}] of restrictions) {
    (excluded ? exclusions : allowed).push(item);
    sources['restriction.' + item] = source;
  }
  for (const [path, source] of paths) {
    exclusions.push('Sensitive path ' + path);
    sources['path.' + path] = source;
  }
  return {discovery, ...(draftWorkflows.length && {draftWorkflows}), unavailableRules, platform: cli, ...(settings.tier !== 'standard' && {tier:settings.tier}), ...Object.fromEntries(Object.keys(limits).filter(key => settings[key] !== undefined).map(key => [key, settings[key]])), ...(settings.maxParallel && {maxParallel:settings.maxParallel}), ...execution, dispatch: settings.dispatch, cleanup, dryRun, maxRounds, stopAt, report, github, actions,
    checks: [...checks.values()], ...(skipChecks.length && {skippedChecks:[...skipChecks]}), exclusions, allowed, sources};
}

// The coordinator assesses testability. Missing or uncertain evidence blocks
// publication and dispatch even if a partial scope was extracted.
function requireIssueScope({scope, acceptance, question}) {
  if (question !== undefined && question !== null && question !== '')
    throw Error(validText(question) ? question : 'Can you clarify the issue?');
  for (const [items, prompt] of [[scope, 'What changes are in scope?'],
    [acceptance, 'What testable acceptance criteria should the implementation meet?']]) {
    if (!Array.isArray(items) || !items.length || !items.every(validText)) throw Error(prompt);
  }
}

// A single limit of the owner wins over the tier. Before 2.9, a brief had no tier, and one time for workers and reviews.
// `tier` is a later choice of the owner for an issue that works already.
function limitOf(brief, key, tier) {
  const own = brief?.limits || {};
  return own[key] ?? (key === 'reviewSeconds' ? own.actionSeconds : undefined) ?? TIERS[tier || own.tier || 'standard'][key];
}

module.exports = {BUILT_IN, TIERS, limitOf, limits, resolvePreset, requireIssueScope};
