// What GitHub says about the issues and pull requests that somebody names. The engine has a login for this, and
// the assistants that plan and decide get the result instead of a token.
const REFERENCE = /(?<![\w/.#-])(?:https:\/\/github\.com\/([\w-]+\/[\w.-]+)\/(?:issues|pull)\/|([\w-]+\/[\w.-]+)?#)([1-9][0-9]{0,8})\b/g;
const MOST = 20;

function references(texts, repository, except = []) {
  const found = new Map(), left = new Set(except.map(number => (repository + '#' + number).toLowerCase()));
  for (const text of texts) for (const [, linked, named, number] of String(text ?? '').matchAll(REFERENCE)) {
    const name = linked || named || repository, key = (name + '#' + number).toLowerCase();
    if (!left.has(key) && !found.has(key) && found.size < MOST) found.set(key, {repository:name.toLowerCase() === repository.toLowerCase() ? repository : name, number:+number});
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
function words({repository, number}, found) {
  const name = repository + '#' + number;
  if (!found) return name + ': CX cannot read it. It does not exist, or the login of this workflow has no access';
  if (found.__typename === 'PullRequest') return name + ': pull request, ' + (found.merged ? merge(found) : found.state === 'OPEN' ? 'open' : 'closed without a merge' + day(found.closedAt));
  if (found.state !== 'CLOSED') return name + ': issue, open';
  const reason = {NOT_PLANNED:'closed as not planned', DUPLICATE:'closed as a duplicate'}[found.stateReason] || 'closed as completed';
  const closer = found.closed?.nodes?.at(-1)?.closer;
  const head = name + ': issue, ' + reason + day(found.closedAt);
  if (closer?.__typename === 'PullRequest' && pullName(closer)) return head + ' by pull request ' + pullName(closer) + (closer.merged ? ', which was ' + merge(closer) : ', which is not merged');
  if (closer?.__typename === 'Commit' && commit(closer.oid)) return head + ' by ' + commit(closer.oid);
  // CX itself merges first and closes the issue afterwards. Then GitHub names no reason, but the pull request names the issue.
  const pulls = (found.named?.nodes || []).map(node => node?.source).filter(pull => pull?.__typename === 'PullRequest' && pull.merged && pullName(pull)?.toLowerCase().startsWith(repository.toLowerCase() + '#'));
  return head + ', not by a pull request itself' + (pulls.length ? '. Merged pull requests that name it: ' + pulls.slice(-2).map(pull => '#' + pull.number + ' ' + merge(pull)).join('; ') : '');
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
  return {at:now().toISOString().slice(0, 16) + 'Z', states:rows.map((row, i) => words(row, answer.data['r' + i]?.issueOrPullRequest))};
}

module.exports = {references, lookUp, MOST};
