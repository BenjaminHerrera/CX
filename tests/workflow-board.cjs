// The board of a queue and new issues of a running batch. GitHub is simulated.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const boards = require('../container/cx-workflow-board.cjs');
const preset = require('../container/cx-workflow-issue.cjs');

const home = fs.mkdtempSync(path.join(os.tmpdir(), 'board-'));
process.env.CX_WORKFLOW_HOME = home;
const {batchSource} = require('../container/cx-workflow');
let passed = 0;
async function test(name, fn) { await fn(); console.log('PASS ' + name); passed++; }

// A board with 100 cards per page. `cards` maps issues to [column, open, repository].
function github(cards, {columns = ['Backlog','Todo','In Progress','Blocking','In review','Done'], fail} = {}) {
  const log = [], options = columns.map(name => ({id:'o-' + name, name}));
  return {log, cards, execute: async (argv, {input}) => {
    assert.deepEqual(argv.slice(-5), ['gh','api','graphql','--input','-']);
    const {query, variables} = JSON.parse(input);
    if (fail?.current) return {code:1, out:JSON.stringify({errors:[fail.current]})};
    if (query.startsWith('mutation')) {
      const number = Number(variables.item.slice(2)), name = options.find(row => row.id === variables.option).name;
      log.push([number, name]);
      cards[number][0] = name;
      return {code:0, out:'{"data":{}}'};
    }
    log.push('read');
    const all = Object.entries(cards).map(([number, [column, open = true, repository = 'o/r']]) => ({id:'i-' + number, isArchived:false,
      fieldValueByName:column ? {name:column, optionId:'o-' + column} : null, content:{number:+number, state:open ? 'OPEN' : 'CLOSED', repository:{nameWithOwner:repository}}}));
    const start = Number(variables.after || 0);
    return {code:0, out:JSON.stringify({data:{repositoryOwner:{projectV2:{id:'p', title:'Plan', closed:false, field:{id:'f', options},
      items:{nodes:[{id:'draft', content:{}}, null, ...all.slice(start,start + 100)], pageInfo:{hasNextPage:all.length > start + 100, endCursor:String(start + 100)}}}}}})};
  }};
}

async function main() {
  await test('addresses of boards', () => {
    assert.deepEqual(boards.parseBoard('https://github.com/users/me/projects/4', 'o/r'), {owner:'me', number:4});
    assert.deepEqual(boards.parseBoard('https://github.com/orgs/team-1/projects/12/views/3?x=1', 'o/r'), {owner:'team-1', number:12});
    assert.deepEqual([boards.parseBoard('5','o/r'), boards.parseBoard('me/5','o/r')], [{owner:'o', number:5}, {owner:'me', number:5}]);
    for (const value of ['', '0', 'a/b/1', 'http://github.com/users/me/projects/4', 'https://github.com.evil/users/me/projects/4', 'me/x'])
      assert.throws(() => boards.parseBoard(value, 'o/r'), /--board/);
  });
  await test('open issues of this repository in board order, without ideas and finished work', async () => {
    const cards = {9:['Todo'], 3:['In Progress'], 4:['Backlog'], 5:['Done'], 6:['Todo',false], 7:['Todo',true,'other/r'], 8:[null]};
    for (let n = 100; n < 250; n++) cards[n] = ['Done', false];
    cards[300] = ['Todo'];
    const board = await boards.readBoard(github(cards).execute, {owner:'o', number:1}, 'O/R');
    assert.equal(board.cards.size, 157);
    assert.deepEqual(boards.wanted(board), [3,8,9,300]);  // JSON orders these numbers. GitHub keeps the order of the board.
    assert.deepEqual(boards.wanted(board, ['backlog','todo']), [4,9,300]);
  });
  await test('cards move only when they have to, to the columns that the board has', async () => {
    const hub = github({1:['Todo'], 2:['In Progress'], 3:['Todo'], 4:['Todo'], 5:['Todo']});
    const board = await boards.readBoard(hub.execute, {owner:'o', number:1}, 'o/r');
    const stages = new Map([[1,'working'],[2,'working'],[3,'blocked'],[4,'review'],[5,'done'],[77,'done']]);
    assert.deepEqual(await boards.moveCards(hub.execute, board, stages), [{issue:1,column:'In Progress'},{issue:3,column:'Blocking'},{issue:4,column:'In review'},{issue:5,column:'Done'}]);
    assert.deepEqual(await boards.moveCards(hub.execute, board, stages), []);
    const small = github({1:['Todo'], 2:['Todo']}, {columns:['Todo','Doing','Complete']});
    const simple = await boards.readBoard(small.execute, {owner:'o', number:1}, 'o/r');
    assert.deepEqual(await boards.moveCards(small.execute, simple, new Map([[1,'review'],[2,'blocked']])), [{issue:1,column:'Doing'}]);
  });
  await test('a missing scope and a missing board have clear reasons', async () => {
    const fail = {current:{type:'INSUFFICIENT_SCOPES', message:'Your token has not been granted the required scopes'}};
    await assert.rejects(boards.readBoard(github({}, {fail}).execute, {owner:'o', number:1}, 'o/r'), /classic token needs the scope "project"/);
    await assert.rejects(boards.readBoard(async () => ({code:0, out:'{"data":{"repositoryOwner":{"projectV2":null}}}'}), {owner:'o', number:1}, 'o/r'), /cannot see it/);
    await assert.rejects(boards.readBoard(async () => ({code:1, out:'<html>'}), {owner:'o', number:1}, 'o/r'), /did not answer/);
  });

  // A batch that runs. Discovery, planning and comments are stand-ins.
  const real = {discoverIssue:preset.discoverIssue, dispatchPlan:preset.dispatchPlan};
  const setup = (cards, options) => {
    const dir = path.join(home, 'batches', randomUUID());
    fs.mkdirSync(dir, {recursive:true, mode:0o700});
    const hub = github(cards, options), posted = [], notes = [];
    const batch = {id:'b', parallel:true, max:2, shared:['--authorize'], brief:{repository:'/'}, github:{repository:'o/r'}, plan:[{issue:1, workflowId:null, outcome:'pending', dependencies:[], overlaps:[]}], board:{ref:'1'}};
    let woken = 0, saves = 0;
    preset.discoverIssue = async ([number]) => { if (number === '66') throw Error('Issue exceeds 100 comments'); return {invocation:{issue:+number}}; };
    preset.dispatchPlan = (items, _overlap, _exclusive, existing) => {
      assert.equal(existing, batch.plan);
      return items.map(item => ({issue:item.invocation.issue, workflowId:null, outcome:'pending', stopAt:'merge', dependencies:[], overlaps:[]}));
    };
    const source = batchSource(batch, dir, {saveBatch:() => saves++, wake:() => woken++, note:(kind, data) => notes.push([kind, data]),
      backend:{postDispatchPlan:async (_, issue) => posted.push(issue)}, execute:hub.execute});
    return {dir, hub, batch, posted, notes, source, count:() => ({woken, saves})};
  };
  await test('new cards join a running batch once, and an unsuitable one does not stop the others', async () => {
    const {batch, posted, notes, source, count} = setup({1:['Todo'], 2:['Todo'], 66:['Todo'], 3:['Backlog']});
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => [row.issue, row.outcome]), [[1,'pending'],[2,'pending']]);
    assert.deepEqual([posted, count().woken, batch.refused[66].reason], [[2], 1, 'Issue exceeds 100 comments']);
    assert.equal(await source(true), false);
    assert.deepEqual(posted, [2]);
    assert.equal(notes.filter(([kind]) => kind === 'issue-refused').length, 1);
  });
  await test('cards follow the states of their issues', async () => {
    const {batch, hub, source} = setup({1:['Todo'], 2:['In Progress'], 3:['In Progress']});
    batch.plan = [{issue:1, workflowId:randomUUID(), outcome:'running', dependencies:[], overlaps:[]}, {issue:2, outcome:'blocked', dependencies:[], overlaps:[]}, {issue:3, outcome:'merged', dependencies:[], overlaps:[]}];
    const child = path.join(home, batch.plan[0].workflowId), put = status => fs.writeFileSync(path.join(child,'state.json'), JSON.stringify({status}));
    fs.mkdirSync(child, {mode:0o700});
    put('ready');
    await source();
    assert.deepEqual(hub.log, ['read',[1,'In Progress'],[2,'Blocking'],[3,'Done']]);
    await source();
    assert.equal(hub.log.length, 4);  // Nothing changed, so GitHub is not even asked.
    put('waiting');
    await source();
    assert.deepEqual(hub.log.slice(4), ['read',[1,'In review']]);
  });
  await test('the work goes on without a board that fails', async () => {
    const fail = {current:null}, {batch, notes, source} = setup({1:['Todo'], 2:['Todo']}, {fail});
    fail.current = {message:'Something went wrong'};
    assert.equal(await source(true), false);
    assert.equal(await source(true), false);
    assert.match(batch.board.error, /refused the board: Something went wrong/);
    assert.equal(notes.filter(([kind]) => kind === 'board-error').length, 1);
    fail.current = null;
    assert.equal(await source(true), true);
    assert.equal(batch.board.error, undefined);
  });
  await test('the owner adds issues, also after a stop between planning and posting', async () => {
    const {dir, batch, posted, source} = setup({});
    delete batch.board;
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[7,1,8,'x',-3]}));
    assert.equal(await source(), true);
    assert.deepEqual([batch.plan.map(row => row.issue), posted, fs.readdirSync(dir)], [[1,7,8],[7,8],[]]);
    batch.plan.push({issue:9, workflowId:null, outcome:'announcing', dependencies:[], overlaps:[]});
    assert.equal(await source(), false);
    assert.deepEqual([posted.at(-1), batch.plan.at(-1).outcome], [9,'pending']);
  });
  Object.assign(preset, real);

  await test('a queue waits at the usage limit and looks for new work before it ends', async () => {
    const row = issue => ({issue, dependencies:[], overlaps:[], outcome:'pending'});
    let limit = false, looks = 0;
    const started = [], batch = {max:1, supervised:true, plan:[row(1),row(2)]};
    const runtime = {stopping:() => false, save() {}, overloaded:() => false, limited:() => limit,
      wait:async () => { if (++looks === 3) { limit = false; batch.plan[0].outcome = 'pending'; } },
      more:async () => { if (batch.plan.length > 2) return false; batch.plan.push(row(3)); return true; },
      async launch(child) { started.push(child.issue); if (started.length === 1) { limit = true; child.outcome = 'needs-recovery'; } else child.outcome = 'merged'; }};
    await preset.schedule(batch, runtime);
    assert.deepEqual([started.toSorted(), started.at(-1), batch.status], [[1,1,2,3], 3, 'finished']);
    // Without a supervisor, nobody lifts the limit, so the batch ends and names the recovery.
    const alone = {max:1, plan:[row(1),row(2)]};
    limit = false; started.length = 0;
    await preset.schedule(alone, {...runtime, wait:async () => assert.fail('waits for ever'), more:undefined});
    assert.deepEqual([alone.status, alone.plan.map(item => item.outcome)], ['needs-recovery', ['needs-recovery','pending']]);
  });
  fs.rmSync(home, {recursive:true, force:true});
  console.log(passed + ' board checks passed');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
