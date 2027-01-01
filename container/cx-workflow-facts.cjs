// What GitHub says about the issues and pull requests that somebody names. The engine has a login for this, and
// the assistants that plan and decide get the result instead of a token.
const REFERENCE = /(?<![\w/.#-])(?:https:\/\/github\.com\/([\w-]+\/[\w.-]+)\/(?:issues|pull)\/|([\w-]+\/[\w.-]+)?#)([1-9][0-9]{0,8})\b/g;
const LINKED = /(?:https:\/\/github\.com\/)?(?<![\w.-])([\w-]+\/[\w.-]+)(?:#|\/(?:pull|issues)\/)(\d+)\b/gi;
const MOST = 20;

function references(texts, repository, except = []) {
  const found = new Map(), left = new Set(except.map(number => (repository + '#' + number).toLowerCase()));
  for (const text of texts) for (const [, linked, named, number] of String(text ?? '').matchAll(REFERENCE)) {
    const name = linked || named || repository, key = (name + '#' + number).toLowerCase();
    const own = name.toLowerCase() === repository.toLowerCase();
    if (!left.has(key) && !found.has(key) && found.size < MOST) found.set(key, {repository:own ? repository : name, number:+number, ...(own && {own})});
  }
  return [...found.values()];
}

const PULL = 'number merged mergedAt baseRefName mergeCommit{oid} repository{nameWithOwner}';
function query(rows) {
  // Names and numbers only travel as variables.
  const given = rows.map((_, i) => `$o${i}:String!,$n${i}:String!,$k${i}:Int!`).join(',');
  return `query(${given}){` + rows.map((_, i) => `r${i}:repository(owner:$o${i},name:$n${i}){issueOrPullRequest(number:$k${i}){__typename ` +
    `... on Issue{state stateReason closedAt closed:timelineItems(last:1,itemTypes:[CLOSED_EVENT]){nodes{... on ClosedEvent{closer{__typename ... on PullRequest{${PULL}} ... on Commit{oid}}}}} ` +
    `named:timelineItems(last:30,itemTypes:[CROSS_REFERENCED_EVENT]){nodes{... on CrossReferencedEvent{source{__typename ... on PullRequest{${PULL}}}}}}} ` +
    `... on PullRequest{state closedAt ${PULL}}}}`).join(' ') + '}';
}

const pullName = pull => /^[\w-]+\/[\w.-]+$/.test(pull.repository?.nameWithOwner ?? '') && Number.isSafeInteger(pull.number) ? pull.repository.nameWithOwner + '#' + pull.number : null;
const day = value => /^\d{4}-\d{2}-\d{2}T/.test(value ?? '') ? ' on ' + value.slice(0, 10) : '';
const commit = value => /^[0-9a-f]{40}$/.test(value ?? '') ? 'commit ' + value : '';
const branch = value => /^[\w./-]{1,100}$/.test(value ?? '') ? ' into ' + value : '';
function merge(pull) {
  const made = [commit(pull.mergeCommit?.oid)].filter(Boolean).join('');
  return 'merged' + day(pull.mergedAt) + branch(pull.baseRefName) + (made ? ' (' + made + ')' : '');
}

// Only these fixed words, numbers, dates and commits. No title, text or name from another repository gets in.
// Without a repository in front, it is the one of the workflow.
function words({repository, number, own}, found) {
  const name = (own ? '' : repository) + '#' + number;
  if (!found) return name + ': CX cannot read it. It does not exist, or the login of this workflow has no access';
  if (found.__typename === 'PullRequest') return name + ': pull request, ' + (found.merged ? merge(found) : found.state === 'OPEN' ? 'open' : 'closed without a merge' + day(found.closedAt));
  if (found.state !== 'CLOSED') return name + ': issue, open';
  const reason = {NOT_PLANNED:'closed as not planned', DUPLICATE:'closed as a duplicate'}[found.stateReason] || 'closed as completed';
  const closer = found.closed?.nodes?.at(-1)?.closer;
  const head = name + ': issue, ' + reason + day(found.closedAt);
  if (closer?.__typename === 'PullRequest' && pullName(closer)) return head + ' by pull request ' + (own && pullName(closer).toLowerCase().startsWith(repository.toLowerCase() + '#') ? '#' + closer.number : pullName(closer)) + (closer.merged ? ', which was ' + merge(closer) : ', which is not merged');
  if (closer?.__typename === 'Commit' && commit(closer.oid)) return head + ' by ' + commit(closer.oid);
  // CX itself merges first and closes the issue afterwards. Then GitHub names no reason, but the pull request names the issue.
  const pulls = (found.named?.nodes || []).map(node => node?.source).filter(pull => pull?.__typename === 'PullRequest' && pull.merged && pullName(pull)?.toLowerCase().startsWith(repository.toLowerCase() + '#'));
  return head + '. GitHub names no pull request that closed it' + (pulls.length ? '. Merged pull requests that name it: ' + pulls.slice(-2).map(pull => (own ? '#' + pull.number : pullName(pull)) + ' ' + merge(pull)).join('; ') : '');
}

async function lookUp(execute, rows, {signal, now = () => new Date()} = {}) {
  if (!rows.length) return null;
  const variables = {};
  rows.forEach(({repository, number}, i) => { const [owner, name] = repository.split('/'); Object.assign(variables, {['o' + i]:owner, ['n' + i]:name, ['k' + i]:number}); });
  const result = await execute(['gh', 'api', 'graphql', '--include', '--input', '-'], {githubRead:true, keepErrors:true, timeout:30000, signal, input:JSON.stringify({query:query(rows), variables})});
  // gh also fails when only one of the names does not exist. The others have their answer all the same.
  const [, text = result.out] = /^HTTP\/[\s\S]*?\r?\n\r?\n([\s\S]*)$/.exec(result.out) || [];
  const answer = JSON.parse(text);
  if (!answer?.data || answer.errors?.some(error => error.type !== 'NOT_FOUND' && error.type !== 'FORBIDDEN')) throw Error('GitHub did not answer');
  const found = rows.map((row, i) => answer.data['r' + i]?.issueOrPullRequest);
  return {at:now().toISOString().slice(0, 16) + 'Z', states:rows.map((row, i) => words(row, found[i])), secret:[...new Set(rows.flatMap((row, i) => secrets(row, found[i])))]};
}

// Whether an issue that an answer waits for is really done: closed as completed, and a merged pull request belongs to it. GitHub has closed
// it with that one or links the two, or it is one of CX, or it was merged into the default branch right before the issue was closed.
// Each name gets a request of its own, because the texts of many pull requests can be long.
const TEXT = PULL + ' title body headRefName';
const EVIDENCE = 'query($o:String!,$n:String!,$k:Int!){repository(owner:$o,name:$n){defaultBranchRef{name} issueOrPullRequest(number:$k){__typename ' +
  `... on Issue{state stateReason closedAt closed:timelineItems(last:1,itemTypes:[CLOSED_EVENT]){nodes{... on ClosedEvent{closer{__typename ... on PullRequest{${TEXT}}}}}} ` +
  `linked:closedByPullRequestsReferences(last:5,includeClosedPrs:true){nodes{${TEXT}}} ` +
  `named:timelineItems(last:25,itemTypes:[CROSS_REFERENCED_EVENT]){nodes{... on CrossReferencedEvent{source{__typename ... on PullRequest{${TEXT}}}}}}} ` +
  `... on PullRequest{state closedAt ${PULL}}}}}`;
// A revert, or "this does not yet fix #20", names the issue as well. Other words in front of "fixes #20" say nothing about it.
const CLOSING = '(?:fix(?:e[sd]|ing)?|clos(?:e[sd]?|ing)|resolv(?:e[sd]?|ing))\\s*:?\\s+(?:[\\w.-]+\\/[\\w.-]+)?(?:#|https:\\/\\/github\\.com\\/[\\w.-]+\\/[\\w.-]+\\/issues\\/)';
const denies = (pull, number) => new RegExp(`(?:\\b(?:not|never|cannot|without)|n['’]t)(?:\\s+(?:yet|fully|completely|entirely|really|actually|itself|automatically|even|necessarily|by|on|its|own))*\\s+${CLOSING}${number}\\b`, 'i').test((pull.title || '') + '\n' + (pull.body || ''));
// Taking something back can be the solution. Then the text says so in a line of its own.
const reverts = (pull, number) => (/^\s*revert\b/i.test(pull.title || '') || /^\s*reverts\b/im.test(pull.body || '')) &&
  !new RegExp('\\b' + CLOSING + number + '\\b', 'i').test((pull.body || '').replace(/^\s*reverts\b.*$/gim, ''));
async function lookAt(execute, {repository, number, own = false}, {signal, issuesOf = () => new Set()} = {}) {
  const [o, n] = repository.split('/'), name = repository + '#' + number, home = repository.toLowerCase() + '#';
  const result = await execute(['gh', 'api', 'graphql', '--include', '--input', '-'], {githubRead:true, keepErrors:true, timeout:30000, signal, input:JSON.stringify({query:EVIDENCE, variables:{o, n, k:number}})});
  const [, text = result.out] = /^HTTP\/[\s\S]*?\r?\n\r?\n([\s\S]*)$/.exec(result.out) || [];
  let answer;
  try { answer = JSON.parse(text); } catch { throw Error('GitHub did not answer'); }
  if (!answer?.data || answer.errors?.some(error => error.type !== 'NOT_FOUND' && error.type !== 'FORBIDDEN')) throw Error('GitHub did not answer');
  const found = answer.data.repository?.issueOrPullRequest, main = answer.data.repository?.defaultBranchRef?.name;
  const told = (mark, line, pulls = []) => ({name, mark, line:name + ': ' + line, pulls});
  // The name of a branch in another repository can say something that is not public.
  const made = pull => merge(own && pullName(pull)?.toLowerCase().startsWith(home) ? pull : {...pull, baseRefName:null}), proof = pulls => pulls.map(pull => ({name:pullName(pull), commit:pull.mergeCommit?.oid || null}));
  if (!found) return told('hidden', 'CX cannot read it. It does not exist, or the login of this queue has no access');
  if (found.__typename === 'PullRequest')
    return found.merged ? told('done', 'pull request, ' + made(found), proof([found])) : found.state === 'OPEN' ? told('open', 'pull request, open') : told('dropped', 'pull request, closed without a merge' + day(found.closedAt));
  if (found.state !== 'CLOSED') return told('open', 'issue, open');
  if (['NOT_PLANNED', 'DUPLICATE'].includes(found.stateReason)) return told('dropped', 'issue, closed as ' + (found.stateReason === 'DUPLICATE' ? 'a duplicate' : 'not planned') + day(found.closedAt));
  const closer = found.closed?.nodes?.at(-1)?.closer, before = pull => Date.parse(found.closedAt) - Date.parse(pull.mergedAt);  // It can be a moment after the closing.
  const good = pull => pull?.merged && pullName(pull) && !reverts(pull, number) && before(pull) >= -60000;
  const names = pull => pullName(pull).toLowerCase().startsWith(home) && issuesOf({...pull, headRefName:/^cx-workflow\//.test(pull.headRefName || '') ? pull.headRefName : ''}, repository).has(number);
  const belongs = pull => names(pull) && (/^cx-workflow\//.test(pull.headRefName || '') || !denies(pull, number) && !!main && pull.baseRefName === main && before(pull) <= 3600000);
  const pulls = new Map([...(closer?.__typename === 'PullRequest' ? [closer] : []), ...(found.linked?.nodes || [])].filter(pull => good(pull) && !denies(pull, number))
    .concat((found.named?.nodes || []).map(node => node?.source).filter(pull => pull?.__typename === 'PullRequest' && good(pull) && belongs(pull))).map(pull => [pullName(pull), pull]));
  const head = 'issue, closed as completed' + day(found.closedAt), last = [...pulls.values()].sort((a, b) => Date.parse(a.mergedAt) - Date.parse(b.mergedAt)).slice(-3);
  return last.length ? told('done', head + '. Merged pull request: ' + last.map(pull => pullName(pull) + ' ' + made(pull)).join('; '), proof(last)) : told('unproven', head + ', but CX finds no merged pull request that belongs to it');
}

// What GitHub only says about another repository, which can be private: its commits, and the pull requests in it. This helps to
// plan and to decide, but it does not belong into a public comment. What the issue itself names stays.
function secrets({repository, own}, found) {
  const pulls = [...(found?.closed?.nodes || []).map(node => node?.closer), ...(found?.named?.nodes || []).map(node => node?.source), found?.__typename === 'PullRequest' ? found : null];
  return pulls.flatMap(pull => {
    const name = pull?.__typename === 'PullRequest' && pullName(pull), commit = pull?.mergeCommit?.oid || (pull?.__typename === 'Commit' && !own ? pull.oid : '');
    if (name ? own && name.toLowerCase().startsWith(repository.toLowerCase() + '#') : own) return [];
    return [name, commit].filter(Boolean).map(value => value.toLowerCase());
  });
}
function hide(text, secret = [], open = '') {
  const known = String(open).toLowerCase(), names = new Set(secret.filter(value => value.includes('#'))), commits = secret.filter(value => /^[0-9a-f]{40}$/.test(value));
  for (const [, name, number] of known.matchAll(LINKED)) names.delete(name + '#' + number);
  const told = new Set((known.match(/(?<![0-9a-z])[0-9a-f]{7,40}(?![0-9a-z])/g) || []));
  return String(text).replace(/(?<![0-9a-z])[0-9a-f]{7,40}(?![0-9a-z])/gi, found => {
    const commit = commits.find(value => value.startsWith(found.toLowerCase()));
    return commit && ![...told].some(value => commit.startsWith(value)) ? '(a commit)' : found;
  }).replace(LINKED, (found, name, number) => names.has((name + '#' + number).toLowerCase()) ? '(another repository)' : found);
}
// The same for each text in a brief
function hideIn(value, secret, open) {
  if (!secret?.length) return value;
  if (typeof value === 'string') return hide(value, secret, open);
  if (Array.isArray(value)) return value.map(item => hideIn(item, secret, open));
  return value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, hideIn(item, secret, open)])) : value;
}

module.exports = {references, lookUp, lookAt, hide, hideIn, MOST};
