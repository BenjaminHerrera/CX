// A GitHub project board as the source of a batch. CX reads the cards of one
// repository, takes new open issues along and moves the cards of its own issues.
// Setting a card to the same column again changes nothing, so a lost reply is safe.
const {createHash} = require('node:crypto');
const {publicReason, ghReason, retryTime, NO_LOGIN, anonymous, anonymousError} = require('./cx-workflow-github.cjs');

// Names are compared as plain words: "📋 Backlog" is "backlog", and "Won't do" is "wont do".
const plain = name => String(name || '').normalize('NFKC').replace(/['’]/g,'').replace(/[^\p{L}\p{N}]+/gu,' ').trim().toLowerCase();
const SKIP = /\b(?:backlog|ice ?box|later|someday|on hold|parked|ideas?|wont|not planned|not now|duplicates?|triage|blocked|blocking|waiting|needs (?:input|info|information|decision|discussion))\b/;
// Somebody already works on these. "Not started" and "Ready for development" are free.
const TAKEN = /\b(?:in progress|doing|in development|wip|reviews?|reviewing|testing|in test|qa)\b/;
const DONE = /^(?:done|completed?|closed|released|shipped|cancell?ed|archived?)\b/;
const COLUMNS = {
  working: ['in progress', 'doing', 'in development', 'working', 'active', 'started'],
  review: ['in review', 'review', 'reviewing', 'testing', 'in testing'],
  blocked: ['blocked', 'blocking', 'on hold', 'waiting', 'needs input', 'needs decision'],
  done: ['done', 'completed', 'complete', 'closed', 'shipped'],
};

// OWNER/NUMBER, a number for the owner of the repository, or the address of the board.
function parseBoard(value, repository) {
  const url = /^https:\/\/github\.com\/(?:users|orgs)\/([\w-]+)\/projects\/([1-9]\d*)(?:[/?#].*)?$/.exec(value);
  const short = /^(?:([\w-]+)\/)?([1-9]\d*)$/.exec(value);
  const match = url || short;
  if (!match || !Number.isSafeInteger(+match[2])) throw Error('Use --board with the address of a GitHub project, OWNER/NUMBER or NUMBER');
  return {owner:match[1] || repository.split('/')[0], number:+match[2]};
}

const ITEMS = `query($owner:String!,$number:Int!,$after:String){repositoryOwner(login:$owner){... on ProjectV2Owner{projectV2(number:$number){
 id title closed field(name:"Status"){... on ProjectV2SingleSelectField{id options{id name}}}
 items(first:100,after:$after){pageInfo{hasNextPage endCursor} nodes{id isArchived
  fieldValueByName(name:"Status"){... on ProjectV2ItemFieldSingleSelectValue{name optionId}}
  content{... on Issue{number state repository{nameWithOwner}}}}}}}}}`;
const MOVE = `mutation($project:ID!,$item:ID!,$field:ID!,$option:String!){updateProjectV2ItemFieldValue(
 input:{projectId:$project,itemId:$item,fieldId:$field,value:{singleSelectOptionId:$option}}){projectV2Item{id}}}`;
// GitHub fills its column "Linked pull requests" from closing references only.
const PAIR = `query($owner:String!,$name:String!,$issue:Int!,$pull:Int!){repository(owner:$owner,name:$name){
 issue(number:$issue){id state closedByPullRequestsReferences(first:100,includeClosedPrs:true){nodes{id}}} pullRequest(number:$pull){id merged}}}`;
const LINK = `mutation($issue:ID!,$pulls:[ID!]!){addCloseIssueReferences(input:{issueId:$issue,pullRequestIds:$pulls}){issue{number}}}`;
const CHANGES = `query($item:ID!){node(id:$item){... on ProjectV2Item{content{... on Issue{
 timelineItems(last:20,itemTypes:[PROJECT_V2_ITEM_STATUS_CHANGED_EVENT]){nodes{... on ProjectV2ItemStatusChangedEvent{createdAt status wasAutomated project{id}}}}}}}}}`;

const BOARD = {denied:'The GitHub token cannot use project boards. A classic token needs the scope "project"', refused:'GitHub refused the board: ', subject:'the board'};
const PULL = {denied:'The GitHub token may not link pull requests to issues', refused:'GitHub refused the link: ', subject:'the link'};
async function graphql(execute, query, variables, words = BOARD) {
  const result = await execute(['gh','api','graphql','--include','--input','-'], {githubRead:!query.startsWith('mutation'), keepErrors:true, timeout:30000, input:JSON.stringify({query, variables})});
  if (result.code === 4 && !result.out.trim()) throw Object.assign(Error(NO_LOGIN), {scope:true});
  // The headers say how long a limit lasts.
  const [, headers = '', text] = /^(HTTP\/[\s\S]*?\r?\n)\r?\n([\s\S]*)$/.exec(result.out) || [, '', result.out];
  let answer;
  try { answer = JSON.parse(text); }
  catch { throw Error('GitHub did not answer the request for ' + words.subject + (ghReason(result.err) ? ' (' + ghReason(result.err) + ')' : '')); }
  if (answer.errors?.length || result.code !== 0) {
    const reason = publicReason(answer.errors?.[0]?.message || answer.message || 'unknown error');
    if (anonymous(reason)) {
      const error = anonymousError();
      throw Object.assign(error, {scope:error.message === NO_LOGIN});
    }
    // The time is no part of the text. It is different each time, and the owner would hear about the same problem again.
    if (/rate limit/i.test(reason)) throw Object.assign(Error('GitHub limits the requests for ' + words.subject), {rateLimited:true, retryAt:retryTime(headers)});
    const scope = answer.errors?.some(row => row.type === 'INSUFFICIENT_SCOPES') || /scope|resource not accessible/i.test(reason);
    throw Object.assign(Error(scope ? words.denied : words.refused + reason), {scope});
  }
  return answer.data;
}

async function readBoard(execute, {owner, number}, repository) {
  const cards = new Map(), others = new Map();
  let project, after = null;
  for (let page = 0; page < 20; page++) {
    project = (await graphql(execute, ITEMS, {owner, number, after})).repositoryOwner?.projectV2;
    if (!project) throw Error('No project board ' + owner + '/' + number + ', or the GitHub token cannot see it');
    for (const item of project.items.nodes) {
      const issue = item?.content;
      if (!issue?.number) continue;
      const home = issue.repository.nameWithOwner;
      if (home.toLowerCase() !== repository.toLowerCase()) {
        if (issue.state === 'OPEN' && item.isArchived !== true) others.set(home, [...(others.get(home) || []), issue.number]);
        continue;
      }
      cards.set(issue.number, {item:item.id, open:issue.state === 'OPEN', archived:item.isArchived === true,
        column:item.fieldValueByName?.name || null, option:item.fieldValueByName?.optionId || null});
    }
    if (!project.items.pageInfo.hasNextPage) break;
    after = project.items.pageInfo.endCursor;
  }
  if (project.closed) throw Error('The project board ' + owner + '/' + number + ' is closed');
  return {key:(owner + '/' + number).toLowerCase(), id:project.id, title:String(project.title || '').slice(0,200), field:project.field?.id || null, options:project.field?.options || [], cards, others};
}

// Whether CX may take a card from this column. Ideas, parked, blocked and finished work are left
// alone, and also what somebody seems to be working on. With `columns`, only these count.
function allowed(column, columns) {
  const name = plain(column);
  if (columns) return columns.some(other => plain(other) === name);
  return !name || ![SKIP, TAKEN, DONE].some(pattern => pattern.test(name)) && !COLUMNS.working.includes(name);
}
const eligible = (card, columns) => card.open && !card.archived && allowed(card.column, columns);

// The owner names the columns that count. CX remembers the ID of each one, so that it finds a renamed one again.
function chosen(board, columns, ids = {}) {
  const names = [], known = {}, missing = [];
  for (const column of columns) {
    const option = board.options.find(row => row.id === ids[plain(column)]) || board.options.find(row => plain(row.name) === plain(column)), name = option?.name || column;
    if (names.some(other => plain(other) === plain(name))) continue;
    names.push(name);
    if (option) known[plain(name)] = option.id;
    else {
      missing.push(name);
      if (ids[plain(name)]) known[plain(name)] = ids[plain(name)];
    }
  }
  const quoted = list => list.slice(0,20).map(name => '"' + String(name).slice(0,60) + '"').join(', ');
  return {columns:names, ids:known, ...(missing.length && {missing:'The board has no column ' + quoted(missing) + '. It has: ' + quoted(board.options.map(row => row.name))})};
}

// Open issues in the order of the board.
function wanted(board, columns) {
  return [...board.cards].filter(([, card]) => eligible(card, columns)).map(([number]) => number);
}

// What CX takes and what it leaves, so that the owner can correct it at the start.
function overview(board, columns) {
  const left = {};
  for (const [number, card] of board.cards)
    if (card.open && !card.archived && !eligible(card, columns)) (left[String(card.column).slice(0,60)] ||= []).push(number);
  return {taken:board.options.map(option => String(option.name).slice(0,60)).filter(name => allowed(name, columns)).slice(0,20),
    left:Object.fromEntries(Object.entries(left).slice(0,20).map(([name, numbers]) => [name, numbers.slice(0,50)])),
    // A board can have cards of several repositories. A queue takes those of one.
    ...(board.others?.size && {others:Object.fromEntries([...board.others].slice(0,20).map(([name, numbers]) => [name.slice(0,200), numbers.slice(0,50)]))})};
}

function columnFor(board, stage) {
  const find = names => names.map(name => board.options.find(option => plain(option.name) === name)).find(Boolean);
  return find(COLUMNS[stage]) || (stage === 'review' ? find(COLUMNS.working) : undefined);
}

// Move only cards of this batch, and only if they are somewhere else.
async function moveCards(execute, board, stages) {
  const moved = [];
  if (!board.field) return moved;
  for (const [number, stage] of stages) {
    const card = board.cards.get(number), option = card && columnFor(board, stage);
    if (!option || card.archived || card.option === option.id) continue;
    await graphql(execute, MOVE, {project:board.id, item:card.item, field:board.field, option:option.id});
    card.option = option.id;
    card.column = option.name;
    moved.push({issue:number, column:option.name});
  }
  return moved;
}

// Only after the merge, when the issue is closed: a link from before would close it at the merge, ahead of the checks of CX.
async function linkPull(execute, repository, number, pull) {
  const [owner, name] = repository.split('/');
  const {issue, pullRequest} = (await graphql(execute, PAIR, {owner, name, issue:number, pull}, PULL)).repository || {};
  if (issue?.state !== 'CLOSED' || !pullRequest?.merged) return 'open';
  if (issue.closedByPullRequestsReferences.nodes.some(row => row?.id === pullRequest.id)) return 'known';
  await graphql(execute, LINK, {issue:issue.id, pulls:[pullRequest.id]}, PULL);
  return 'linked';
}

// An automation of the board can answer a link by moving the card, for example to "In Progress". What a person did is left alone.
async function movedByAutomation(execute, board, card, since) {
  const rows = (await graphql(execute, CHANGES, {item:card.item})).node?.content?.timelineItems?.nodes || [];
  const last = rows.filter(row => row?.project?.id === board.id).at(-1);
  return !!last?.wasAutomated && last.status === card.column && Date.parse(last.createdAt) >= since;
}

const stageDigest = stages => createHash('sha256').update(JSON.stringify([...stages])).digest('hex').slice(0,16);
module.exports = {parseBoard, readBoard, eligible, chosen, wanted, overview, columnFor, moveCards, linkPull, movedByAutomation, stageDigest};
