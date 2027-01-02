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
const {batchSource, waitsOutside, batchContext, dispatchSequential} = require('../container/cx-workflow');
let passed = 0;
async function test(name, fn) { await fn(); console.log('PASS ' + name); passed++; }

// A board with 100 cards per page. `cards` maps issues to [column, open, repository].
function github(cards, {columns = ['Backlog','Todo','In Progress','Blocking','In review','Done'], fail, pulls = {}, linkFail} = {}) {
  const log = [], options = columns.map(name => ({id:'o-' + name, name})), linked = [], changes = {};
  return {log, cards, linked, changes, options, execute: async (argv, {input}) => {
    assert.deepEqual(argv.slice(-6), ['gh','api','graphql','--include','--input','-']);
    const {query, variables} = JSON.parse(input), data = value => ({code:0, out:JSON.stringify({data:value})});
    if (/closedByPullRequestsReferences|addCloseIssueReferences/.test(query) && linkFail?.current) return {code:1, out:JSON.stringify({errors:[linkFail.current]})};
    if (query.includes('closedByPullRequestsReferences')) {
      assert.deepEqual([variables.owner, variables.name], ['o','r']);
      return data({repository:{issue:{id:'n-' + variables.issue, state:cards[variables.issue][1] === false ? 'CLOSED' : 'OPEN',
        closedByPullRequestsReferences:{nodes:linked.filter(([issue]) => issue === variables.issue).map(([, pull]) => ({id:'p-' + pull}))}}, pullRequest:{id:'p-' + variables.pull, merged:!pulls[variables.pull]}}});
    }
    if (query.includes('addCloseIssueReferences')) {
      linked.push([Number(variables.issue.slice(2)), Number(variables.pulls[0].slice(2))]);
      return data({});
    }
    if (query.includes('STATUS_CHANGED') && linkFail?.changes) return {code:1, out:JSON.stringify({errors:[linkFail.changes]})};
    if (query.includes('STATUS_CHANGED')) return data({node:{content:{timelineItems:{nodes:changes[variables.item.slice(2)] || []}}}});
    if (fail?.current && (!fail.moves || query.startsWith('mutation'))) return {code:1, out:(fail.headers || '') + JSON.stringify({errors:[fail.current]})};
    if (query.startsWith('mutation')) {
      const number = Number(variables.item.slice(2)), name = options.find(row => row.id === variables.option).name;
      log.push([number, name]);
      cards[number][0] = name;
      return {code:0, out:'{"data":{}}'};
    }
    log.push('read');
    const all = Object.entries(cards).map(([number, [column, open = true, repository = 'o/r']]) => ({id:'i-' + number, isArchived:false,
      fieldValueByName:column ? {name:column, optionId:options.find(row => row.name === column)?.id || 'o-' + column} : null, content:{number:+number, state:open ? 'OPEN' : 'CLOSED', repository:{nameWithOwner:repository}}}));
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
    assert.deepEqual(boards.wanted(board), [8,9,300]);  // JSON orders these numbers. GitHub keeps the order of the board.
    assert.deepEqual(boards.wanted(board, ['backlog','todo']), [4,9,300]);
    assert.deepEqual(boards.overview(board), {taken:['Todo'], left:{'In Progress':[3], Backlog:[4], Done:[5]}, others:{'other/r':[7]}});
  });
  await test('names with symbols, and columns that somebody else works in', async () => {
    const names = ['📋 Backlog','Product backlog','Icebox ❄','Blocked','Waiting for review','Needs decision','🏗 In progress','👀 In review','✅ Done','Triage','Not now','Won’t do','🔖 Ready','Todo','Next up'];
    const hub = github(Object.fromEntries(names.map((name, index) => [index + 1, [name]])), {columns:names});
    const board = await boards.readBoard(hub.execute, {owner:'o', number:1}, 'o/r');
    assert.deepEqual(boards.wanted(board).map(number => names[number - 1]), ['🔖 Ready','Todo','Next up']);
    for (const [column, free] of Object.entries({'Not started':1, 'Ready for development':1, 'Ready for review':0, 'Code Review':0, 'In QA':0, WIP:0, 'In Progress (max 3)':0, Doing:0, Active:0}))
      assert.equal(boards.eligible({open:true, column}), !!free, column);
    assert.deepEqual(boards.wanted(board, ['ready','In Progress']).map(number => names[number - 1]), ['🏗 In progress','🔖 Ready']);
    assert.deepEqual(['working','review','blocked','done'].map(stage => boards.columnFor(board, stage)?.name), ['🏗 In progress','👀 In review','Blocked','✅ Done']);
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
  Object.defineProperty(real, 'parse', {value:preset.parseIssue});  // Not restored, only used
  const setup = (cards, options, outage) => {
    const dir = path.join(home, 'batches', randomUUID());
    fs.mkdirSync(dir, {recursive:true, mode:0o700});
    const hub = github(cards, options), posted = [], notes = [];
    const batch = {id:'b', parallel:true, max:2, shared:['--authorize'], brief:{repository:'/'}, github:{repository:'o/r'}, plan:[{issue:1, workflowId:null, outcome:'pending', dependencies:[], overlaps:[]}], board:{ref:'1'}};
    let woken = 0, saves = 0;
    const clock = {now:1e12}, post = {fail:null};
    preset.discoverIssue = async ([number]) => { if (number === '66') throw Error('Issue exceeds 100 comments'); return {invocation:{issue:+number}}; };
    preset.dispatchPlan = (items, _overlap, _exclusive, existing, refuse) => {
      assert.equal(existing, batch.plan);
      for (const item of items.filter(item => item.invocation.issue === 77)) refuse(77, 'It waits for an issue that waits for it: #78');
      items = items.filter(item => item.invocation.issue !== 77);
      return items.map(item => ({issue:item.invocation.issue, workflowId:null, outcome:'pending', stopAt:'merge', dependencies:[], overlaps:[]}));
    };
    const source = batchSource(batch, dir, {outage, saveBatch:() => saves++, wake:() => woken++, note:(kind, data) => notes.push([kind, data]),
      backend:{list:async () => [], api:async url => { throw Object.assign(Error('No answer'), {temporary:true}); }, postDispatchPlan:async (_, issue) => { if (post.fail) post.fail(issue); posted.push(issue); }}, execute:hub.execute, now:() => clock.now});
    return {dir, hub, batch, posted, notes, source, clock, post, later:minutes => { clock.now += minutes * 60000; }, count:() => ({woken, saves})};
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
    const {batch, hub, source, later} = setup({1:['Todo'], 2:['In Progress'], 3:['In Progress']});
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
    // The owner has the last word about a card. CX moves it again only when the state changes.
    hub.cards[2][0] = 'Todo';
    later(6);
    await source();
    assert.equal(hub.cards[2][0], 'Todo');
    put('ready');
    await source();
    assert.deepEqual([hub.cards[1][0], hub.cards[2][0]], ['In Progress','Todo']);
    // A finished issue that is put back is not done twice, and says why.
    hub.cards[3][0] = 'Todo';
    later(6);
    await source();
    assert.deepEqual([hub.cards[3][0], batch.refused[3].reason], ['Todo','It was finished already. Open a new issue for more work']);
    hub.cards[3][1] = false;
    later(6);
    await source();
    assert.equal(batch.refused[3], undefined);
  });
  await test('a pull request that waits for the owner is not done', async () => {
    const {batch, hub, source, later} = setup({1:['Todo'], 2:['Todo']});
    batch.plan = [{issue:1, outcome:'completed', stopAt:'review', dependencies:[], overlaps:[]}, {issue:2, outcome:'completed', stopAt:'merge', dependencies:[], overlaps:[]}];
    await source();
    assert.deepEqual([hub.cards[1][0], hub.cards[2][0]], ['In review','Done']);
    // Without a column for it, the card stays, and nobody hears that it was put back.
    const plain = setup({1:['Todo']}, {columns:['Todo','Ready']});
    plain.batch.plan = [{issue:1, outcome:'merged', dependencies:[], overlaps:[]}];
    await plain.source();
    plain.later(6);
    await plain.source();
    assert.deepEqual([plain.hub.cards[1][0], plain.batch.refused], ['Todo', undefined]);
  });
  // Finished issues with the pull requests 11, 12, ... as CX leaves them.
  const finish = (batch, ...numbers) => { batch.plan = numbers.map(issue => {
    const workflowId = randomUUID(), child = path.join(home, workflowId);
    fs.mkdirSync(child, {mode:0o700});
    fs.writeFileSync(path.join(child,'state.json'), JSON.stringify({status:'completed', github:{pr:issue + 10, merge:{commit:'c'}}}));
    return {issue, workflowId, outcome:'merged', dependencies:[], overlaps:[]};
  }); };
  await test('finished issues are linked to their pull requests, once and only when they are closed', async () => {
    const world = setup({1:['In review',false], 2:['In review',true], 3:['In review',false], 4:['In review',false]}, {pulls:{13:'not merged'}}), {batch, hub, source, notes, later} = world;
    finish(batch, 1, 2, 3, 4);
    fs.rmSync(path.join(home, batch.plan[3].workflowId), {recursive:true});  // Its history was removed.
    await source(true);
    assert.deepEqual([hub.linked, hub.cards[1][0], hub.cards[2][0]], [[[1,11]], 'Done', 'Done']);
    assert.deepEqual(notes.filter(([kind]) => kind === 'pull-linked'), [['pull-linked', {issue:1, pull:11}]]);
    for (let look = 0; look < 5; look++) { later(6); await source(true); }
    assert.deepEqual(hub.linked, [[1,11]]);
    assert.equal(await boards.linkPull(hub.execute, 'o/r', 2, 12), 'open');  // Open again since the board was read
    hub.cards[2][1] = false;  // Closed much later
    for (let look = 0; look < 6; look++) { later(6); await source(true); }
    assert.deepEqual(hub.linked, [[1,11],[2,12]]);
    assert.deepEqual(batch.board.links, {1:{pull:11,done:true}, 2:{pull:12,done:true}, 3:{pull:13,done:true}});
    assert.equal(source.waits(), false);
    // Somebody has linked it already.
    const known = setup({1:['Done',false]});
    finish(known.batch, 1);
    known.hub.linked.push([1,11]);
    await known.source(true);
    assert.deepEqual([known.hub.linked.length, known.batch.board.links, known.source.waits()], [1, {1:{pull:11,done:true}}, false]);
  });
  await test('a card that an automation moves because of the link goes back, and one that the owner moves stays', async () => {
    for (const [wasAutomated, project, expected] of [[true,'p','Done'], [false,'p','In Progress'], [true,'other','In Progress']]) {
      const {batch, hub, source, clock} = setup({1:['In review',false]});
      finish(batch, 1);
      await source(true);
      assert.equal(hub.cards[1][0], 'Done');
      assert.equal(source.waits(), true);  // The queue does not end before the card is right.
      hub.cards[1][0] = 'In Progress';
      hub.changes[1] = [{createdAt:new Date(clock.now - 60000).toISOString(), status:'Done', wasAutomated:false, project:{id:'p'}},
        {createdAt:new Date(clock.now + 2000).toISOString(), status:'In Progress', wasAutomated, project:{id:project}}];
      clock.now += 5000;
      await source();
      assert.equal(hub.cards[1][0], 'In Progress');  // Too early to tell
      clock.now += 16000;
      await source();
      assert.deepEqual([hub.cards[1][0], batch.board.links[1], source.waits()], [expected, {pull:11,done:true}, false]);
      // From now on the card belongs to the owner.
      hub.cards[1][0] = 'In Progress';
      clock.now += 400000;
      await source();
      assert.equal(hub.cards[1][0], 'In Progress');
    }
  });
  await test('a link that GitHub refuses holds nothing up and is said once', async () => {
    const linkFail = {current:{type:'FORBIDDEN', message:'Resource not accessible by personal access token'}};
    const {batch, hub, source, notes, later} = setup({1:['In review',false], 2:['In review',false], 3:['Todo']}, {linkFail});
    finish(batch, 1, 2);
    assert.equal(await source(true), true);  // The new card joins as always.
    for (let look = 0; look < 8; look++) { later(6); await source(true); }
    assert.deepEqual(notes.filter(([kind]) => /error/.test(kind)), [['link-error', {reason:'The GitHub token may not link pull requests to issues'}]]);
    assert.deepEqual([batch.board.error, batch.board.failed, hub.cards[1][0], hub.cards[2][0], hub.linked], [undefined, undefined, 'Done', 'Done', []]);
    assert.equal(source.waits(), false);
    // One failure can pass.
    const other = setup({1:['In review',false]}, {linkFail:linkFail});
    linkFail.current = {message:'Something went wrong'};
    finish(other.batch, 1);
    await other.source(true);
    assert.equal(other.batch.board.linkError, undefined);
    linkFail.current = null;
    other.later(6);
    await other.source(true);
    assert.deepEqual([other.hub.linked, other.notes.some(([kind]) => kind === 'link-error')], [[[1,11]], false]);
  });
  await test('a look at the card that fails does not say that the link is missing', async () => {
    const {batch, hub, source, notes, clock} = setup({1:['In review',false]}, {linkFail:{changes:{type:'FORBIDDEN', message:'Resource not accessible by personal access token'}}});
    finish(batch, 1);
    await source(true);
    hub.cards[1][0] = 'In Progress';
    for (let look = 0; look < 8; look++) { clock.now += 25000; await source(true); }
    assert.deepEqual([hub.linked, batch.board.linkError, batch.board.error, batch.board.links[1].done, source.waits()], [[[1,11]], undefined, undefined, true, false]);
    assert.equal(notes.some(([kind]) => /error/.test(kind)), false);
  });
  await test('many finished issues are linked over several looks', async () => {
    const numbers = Array.from({length:23}, (_, index) => index + 1), {batch, hub, source, later} = setup(Object.fromEntries(numbers.map(number => [number, ['Done',false]])));
    finish(batch, ...numbers);
    for (const count of [10, 20, 23]) { await source(true); assert.equal(hub.linked.length, count); later(1); }
  });
  await test('issues of another queue are left to it', async () => {
    const {dir, batch, source} = setup({1:['Todo'], 2:['Todo'], 3:['Todo']});
    batch.board.without = [2];
    await source(true);
    assert.deepEqual([batch.plan.map(row => row.issue), batch.board.key], [[1,3], 'o/1']);
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({without:[]}));
    assert.equal(await source(), true);  // The other queue has given it up.
    assert.deepEqual(batch.plan.map(row => row.issue), [1,3,2]);
    assert.deepEqual(preset.parseIssue(['7','--board','1','--without','40,41','--authorize'], true).board, {ref:'1', without:[40,41]});
  });
  await test('an issue waits for one whose comment is not confirmed yet', async () => {
    const row = (issue, dependencies, outcome = 'pending') => ({issue, dependencies, overlaps:[], outcome}), started = [];
    const batch = {max:2, plan:[row(1,[2]), row(2,[],'announcing')]};
    await preset.schedule(batch, {stopping:() => false, save() {}, overloaded:() => false, wait:async () => assert.fail('waits'),
      more:async () => { if (batch.plan[1].outcome !== 'announcing') return false; batch.plan[1].outcome = 'pending'; return true; },
      async launch(child) { started.push(child.issue); child.outcome = 'merged'; }});
    assert.deepEqual(started, [2,1]);
  });
  await test('the owner parks a waiting issue on the board', async () => {
    const {dir, batch, hub, source, later} = setup({1:['Backlog']});
    assert.equal(await source(true), false);
    assert.equal(batch.plan[0].parked, true);
    const started = [];
    await preset.schedule(batch, {stopping:() => false, save() {}, overloaded:() => false, wait:async () => assert.fail('waits'), more:() => source(true), launch:async row => started.push(row.issue)});
    assert.deepEqual([started, batch.status], [[], 'finished']);
    hub.cards[1][0] = 'Todo';
    later(6);
    assert.equal(await source(true), true);
    assert.equal(batch.plan[0].parked, undefined);
    // An issue that the owner named is taken from any column, until they park it.
    hub.cards[2] = ['In Progress'];
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[2]}));
    later(6);
    assert.equal(await source(true), true);
    later(6);
    await source(true);
    assert.deepEqual([batch.plan[1].issue, batch.plan[1].asked, batch.plan[1].parked], [2, true, undefined]);
    hub.cards[2][0] = 'Backlog';
    later(6);
    await source(true);
    assert.equal(batch.plan[1].parked, true);
  });
  const rename = (hub, from, to) => {
    hub.options.find(row => row.name === from).name = to;
    for (const card of Object.values(hub.cards)) if (card[0] === from) card[0] = to;
  };
  await test('a chosen column stays chosen when it is renamed', async () => {
    const {dir, batch, hub, source, later, notes} = setup({1:['Blocking'], 2:['Todo']});
    batch.board.columns = ['todo','Blocking'];
    await source(true);
    assert.deepEqual([batch.board.columns, batch.board.ids, batch.board.taken], [['Todo','Blocking'], {todo:'o-Todo', blocking:'o-Blocking'}, ['Todo','Blocking']]);
    rename(hub, 'Blocking', 'Blocked');
    hub.cards[3] = ['Blocked'];
    later(6);
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => [row.issue, !!row.parked]), [[1,false],[2,false],[3,false]]);
    assert.deepEqual([batch.board.columns, batch.board.taken, batch.board.missing], [['Todo','Blocked'], ['Todo','Blocked'], undefined]);
    assert.deepEqual(notes.filter(([kind]) => kind.startsWith('columns')).at(-1), ['columns-renamed', {before:['Todo','Blocking'], columns:['Todo','Blocked']}]);
    // Another column that gets the old name afterwards is not the chosen one.
    rename(hub, 'Backlog', 'Blocking');
    hub.cards[4] = ['Blocking'];
    later(6);
    await source(true);
    assert.deepEqual([batch.board.columns, batch.plan.some(row => row.issue === 4)], [['Todo','Blocked'], false]);
    // A look that changes nothing does not save anything.
    const before = JSON.stringify(batch);
    later(6);
    await source(true);
    assert.equal(JSON.stringify(batch), before);
    assert.ok(fs.readdirSync(dir).length === 0);
  });
  await test('an issue that the owner named stays in a column that is renamed', async () => {
    const {dir, batch, hub, source, later} = setup({1:['Todo'], 2:['In Progress']});
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[2]}));
    await source(true);
    later(6);
    await source(true);
    rename(hub, 'In Progress', 'Doing');
    later(6);
    await source(true);
    assert.equal(batch.plan[1].parked, undefined);
    hub.cards[2][0] = 'Backlog';
    later(6);
    await source(true);
    assert.equal(batch.plan[1].parked, true);
  });
  await test('the owner hears once about a chosen column that is gone, and can choose others', async () => {
    const {dir, batch, hub, source, later, notes, clock} = setup({1:['Blocking'], 2:['Todo']}), reply = randomUUID();
    const ask = async (columns, more = {}) => {
      fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({columns, reply, until:clock.now / 1000 + 30, ...more}));
      const added = await source(), file = path.join(dir, 'reply-' + reply + '.json'), answer = fs.existsSync(file) ? JSON.parse(fs.readFileSync(file,'utf8')) : null;
      if (answer) fs.unlinkSync(file);
      return [added, answer];
    };
    batch.board.columns = ['Todo','Blocking'];
    rename(hub, 'Blocking', 'Blocked');  // Before CX knew its ID
    for (let look = 0; look < 3; look++) { await source(true); later(6); }
    assert.deepEqual([batch.board.missing, batch.board.has.startsWith('"Backlog", "Todo", "In Progress", "Blocked", ')], ['The board has no column "Blocking"', true]);
    rename(hub, 'In review', 'Review');  // Another column does not make it a new problem.
    await source(true);
    later(6);
    assert.ok(batch.board.has.includes('"Review"'));
    assert.equal(notes.filter(([kind]) => kind === 'columns-missing').length, 1);
    assert.deepEqual([batch.plan[0].parked, batch.board.taken], [true, ['Todo']]);
    // A mistake changes nothing and says what the board has.
    const [, wrong] = await ask(['Todo','Blokced']);
    assert.match(wrong.error, /no column "Blokced"\. It has: "Backlog", "Todo"/);
    assert.deepEqual(batch.board.columns, ['Todo','Blocking']);
    assert.deepEqual(await ask(['blocked','Todo']), [true, {ok:true, columns:['Blocked','Todo']}]);
    assert.deepEqual([batch.plan[0].parked, batch.board.missing, batch.board.wanted], [undefined, undefined, undefined]);
    // Without the board, nobody waits. CX takes them later and says then what is missing.
    const fail = {current:{message:'Something went wrong'}}, other = setup({1:['Todo']}, {fail});
    fs.writeFileSync(path.join(other.dir, `add-${randomUUID()}.json`), JSON.stringify({columns:['Done','Gone'], reply, until:other.clock.now / 1000 + 30}));
    await other.source();
    const said = () => { const file = path.join(other.dir, 'reply-' + reply + '.json'), exists = fs.existsSync(file), value = exists && JSON.parse(fs.readFileSync(file,'utf8')); if (exists) fs.unlinkSync(file); return value; };
    assert.deepEqual([said(), other.batch.board.wanted], [{ok:true, later:true}, {columns:['Done','Gone']}]);
    fail.current = null;
    other.later(6);
    await other.source();
    assert.deepEqual([other.batch.board.columns, other.batch.board.wanted, said()], [['Done','Gone'], undefined, false]);
    assert.match(other.batch.board.missing, /no column "Gone"/);
    // The same if the batch was busy until nobody waited any more.
    assert.deepEqual(await ask(['Todo','Redy'], {until:clock.now / 1000 + 1}), [false, null]);
    assert.deepEqual([batch.board.columns, batch.board.missing], [['Todo','Redy'], 'The board has no column "Redy"']);
    // A second choice replaces the first one, and both get an answer.
    const first = randomUUID(), replies = () => fs.readdirSync(dir).filter(name => name.startsWith('reply-')).sort();
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({columns:['Backlog'], reply:first, until:clock.now / 1000 + 30}));
    await new Promise(resolve => setTimeout(resolve, 15));
    assert.deepEqual((await ask(['Todo']))[1], {ok:true, columns:['Todo']});
    assert.deepEqual(replies(), ['reply-' + first + '.json']);
    fs.unlinkSync(path.join(dir, replies()[0]));
    // GitHub hangs. The answer does not wait for it.
    const slow = setup({1:['Todo']}), {execute} = slow.hub;
    let release;
    const held = new Promise(resolve => { release = resolve; });
    slow.hub.execute = null;
    const hanging = batchSource(slow.batch, slow.dir, {saveBatch() {}, wake() {}, note() {}, backend:{list:async () => []}, execute:async (...given) => { await held; return execute(...given); }, now:() => slow.clock.now});
    fs.writeFileSync(path.join(slow.dir, `add-${randomUUID()}.json`), JSON.stringify({columns:['Todo'], reply, until:slow.clock.now / 1000 + 4.02}));
    const step = hanging(), file = path.join(slow.dir, 'reply-' + reply + '.json');
    for (let tries = 0; tries < 200 && !fs.existsSync(file); tries++) await new Promise(resolve => setTimeout(resolve, 20));
    assert.deepEqual(JSON.parse(fs.readFileSync(file,'utf8')), {ok:true, later:true});
    release();
    await step;
    assert.deepEqual([slow.batch.board.columns, slow.batch.board.wanted], [['Todo'], undefined]);
    delete batch.board;
    assert.deepEqual((await ask(['Todo']))[1], {error:'This queue has no board'});
  });
  await test('the work goes on without a board that fails', async () => {
    const fail = {current:null}, {batch, notes, source, later, hub} = setup({1:['Todo'], 2:['Todo']}, {fail});
    fail.current = {message:'Something went wrong'};
    assert.equal(await source(true), false);
    assert.equal(batch.board.error, undefined);  // It can pass.
    assert.equal(source.waits(), true);  // The batch does not end meanwhile. Otherwise its cards would show an old state.
    // A board that fails is not asked at every tick of five seconds.
    fail.current = null;
    const before = hub.log.length;
    for (let tick = 0; tick < 10; tick++) await source();
    assert.equal(hub.log.length, before);
    fail.current = {message:'Something went wrong'};
    later(2);
    assert.equal(await source(true), false);
    assert.match(batch.board.error, /refused the board: Something went wrong/);
    assert.equal(notes.filter(([kind]) => kind === 'board-error').length, 1);
    fail.current = null;
    later(6);
    assert.equal(await source(true), true);
    assert.deepEqual([batch.board.error, batch.board.failed, source.waits()], [undefined, undefined, false]);
    // It does not wait for ever, and not for a token that cannot use boards.
    for (const [current, waits] of [[{message:'Something went wrong'}, [true, true, true, false]], [{type:'INSUFFICIENT_SCOPES', message:'scope'}, [false]]]) {
      const again = setup({1:['Todo'], 2:['Todo']}, {fail:{current}});
      for (const expected of waits) { await again.source(true); assert.equal(again.source.waits(), expected); again.later(6); }
    }
  });
  await test('a limit of GitHub is waited for, and its reason names what is wrong', async () => {
    const read = answer => boards.readBoard(async () => answer, {owner:'o', number:1}, 'o/r');
    const http = (status, headers, body) => `HTTP/2.0 ${status} X\r\n${headers}\r\n${JSON.stringify(body)}`;
    const reset = Math.floor(Date.now() / 1000) + 1200;
    const none = `X-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: ${reset}\r\n`;
    for (const [status, headers, body, seconds] of [
      [200, none, {errors:[{type:'RATE_LIMITED', message:'API rate limit exceeded for user ID 12.'}]}, 1200],
      [403, 'Retry-After: 60\r\n', {message:'You have exceeded a secondary rate limit.'}, 60],
      [403, '', {message:'You have exceeded a secondary rate limit.'}, undefined],
    ]) await assert.rejects(read({code:1, out:http(status, headers, body)}), error => {
      assert.match(error.message, /^GitHub limits the requests for the board/);
      assert.ok(seconds ? Math.abs(error.retryAt - Date.now() - seconds * 1000) < 3000 : error.retryAt === undefined, error.retryAt);
      assert.doesNotMatch(error.message, /\d:\d\d/);  // A new text each time would be a new message for the owner.
      return error.rateLimited;
    });
    // The answers of GitHub and of gh 2.23 in a container without a login. The board asks with GH_HOST, so gh does not stop it.
    const {hasLogin} = require('../container/cx-workflow-github.cjs'), known = {GH_TOKEN:process.env.GH_TOKEN, GITHUB_TOKEN:process.env.GITHUB_TOKEN};
    const nobody = {code:1, out:http(403, none, {message:"API rate limit exceeded for 203.0.113.7. (But here's the good news: Authenticated requests get a higher rate limit.)"})};
    try {
      delete process.env.GH_TOKEN; delete process.env.GITHUB_TOKEN;
      if (!hasLogin()) await assert.rejects(read(nobody), error => /^GitHub CLI has no login in this container\. It gets one from the file that CX_GH_TOKEN_FILE names$/.test(error.message) && error.scope && !error.retryAt);
      // With one, GitHub has a problem. The limit of an address says nothing about it, so CX does not wait for its end.
      process.env.GH_TOKEN = 'fixture';
      await assert.rejects(read(nobody), error => /^GitHub did not recognize the login of this container/.test(error.message) && error.temporary && !error.retryAt && !error.rateLimited);
    } finally { for (const [key, value] of Object.entries(known)) if (value === undefined) delete process.env[key]; else process.env[key] = value; }
    assert.deepEqual([hasLogin({}, '/missing'), hasLogin({GH_TOKEN:'x'}, '/missing'), hasLogin({}, __filename)], [false, true, true]);
    await assert.rejects(read({code:4, out:'', err:'To get started with GitHub CLI, please run:  gh auth login'}), /has no login in this container/);
    await assert.rejects(read({code:1, out:'', err:'dial tcp 203.0.113.7:443: connect: connection refused\nmore'}), /did not answer the request for the board \(dial tcp \[address\]:443: connect: connection refused\)/);
    // A batch does not ask before that time.
    const clock = Date.now;
    Date.now = () => 1e12;  // The time of setup()
    try {
      const fail = {current:{type:'RATE_LIMITED', message:'API rate limit exceeded for user ID 12.'}, headers:'HTTP/2.0 200 OK\r\nX-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: ' + (1e9 + 1200) + '\r\n\r\n'};
      const {source, later, hub, batch} = setup({1:['Todo'], 2:['Todo']}, {fail});
      await source(true);
      assert.equal(batch.board.next, new Date(1e12 + 1201000).toISOString());
      fail.current = null;
      const before = hub.log.length;
      for (let minute = 0; minute < 15; minute++) { later(1); await source(true); }
      assert.equal(hub.log.length, before);
      later(10);
      assert.equal(await source(true), true);
    } finally { Date.now = clock; }
  });
  await test('a token that can read but not move cards still brings new issues', async () => {
    const fail = {current:{type:'INSUFFICIENT_SCOPES', message:'scope'}, moves:true}, {batch, source, hub} = setup({1:['Todo'], 2:['Todo']}, {fail});
    batch.plan[0].outcome = 'blocked';
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => row.issue), [1,2]);
    assert.match(batch.board.error, /^CX cannot move cards. The GitHub token cannot use project boards/);
    const before = hub.log.length;
    for (let tick = 0; tick < 10; tick++) await source();
    assert.equal(hub.log.length, before);
  });
  await test('the owner adds issues, also after a stop between planning and posting', async () => {
    const {dir, batch, posted, source} = setup({});
    delete batch.board;
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[7,1,8,'x',-3]}));
    assert.equal(await source(), true);
    assert.deepEqual([batch.plan.map(row => row.issue), posted, fs.readdirSync(dir)], [[1,7,8],[7,8],[]]);
    batch.plan.push({issue:9, workflowId:null, outcome:'announcing', dependencies:[], overlaps:[]});
    assert.equal(await source(), true);  // It can start now, so the batch must go on.
    assert.deepEqual([posted.at(-1), batch.plan.at(-1).outcome], [9,'pending']);
  });
  await test('one bad issue or comment holds back only itself', async () => {
    const {dir, batch, posted, notes, source, post, later} = setup({1:['Todo'], 3:['Todo'], 77:['Todo'], 78:['Todo']});
    const ask = value => fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify(value));
    // Closed between reading and posting: its own start will say so.
    post.fail = issue => { if (issue === 3) throw Error('Issue no longer open'); };
    ask({issues:[9]});
    ask('nonsense');
    assert.equal(await source(true), true);
    assert.deepEqual([batch.plan.map(row => [row.issue,row.outcome]), posted, batch.refused[77].reason], [[[1,'pending'],[9,'pending'],[3,'pending'],[78,'pending']], [9,78], 'It waits for an issue that waits for it: #78']);
    assert.deepEqual(fs.readdirSync(dir), []);
    // GitHub does not confirm: nothing else is written, and it is not asked at every tick.
    let tries = 0;
    post.fail = () => { tries++; batch.github.intent = {kind:'dispatch-plan'}; throw Error('outcome unknown'); };
    ask({issues:[10,11]});
    await source();
    for (let tick = 0; tick < 10; tick++) await source();
    assert.deepEqual([tries, batch.plan.slice(-2).map(row => [row.outcome, !!row.error])], [1, [['announcing',true],['announcing',false]]]);
    batch.github.intent = post.fail = null;
    later(1);
    assert.equal(await source(), true);
    assert.deepEqual(batch.plan.slice(-2).map(row => [row.outcome, row.error]), [['pending',undefined],['pending',undefined]]);
    // GitHub answers, and the comment never arrived. It is not written twice, and the issue starts without it.
    batch.github.writes = [];
    tries = 0;
    post.fail = issue => { if (issue === 12) { tries++; batch.github.intent = {kind:'dispatch-plan', payload:{issue}}; throw Object.assign(Error('Unconfirmed'), {unconfirmed:true}); } };
    ask({issues:[12,13]});
    for (let look = 0; look < 12; look++) { await source(true); later(5); }
    assert.deepEqual([tries, batch.github.intent, batch.github.writes.map(write => write.outcome), batch.plan.slice(-2).map(row => row.outcome)], [6, null, ['unknown'], ['pending','pending']]);
    assert(notes.some(([kind]) => kind === 'announcement-failed'));
  });
  await test('an added issue is tried again, and nothing gets lost', async () => {
    const {dir, batch, source, later} = setup({});
    delete batch.board;
    batch.supervised = true;
    let works = false;
    preset.discoverIssue = async ([number]) => { if (!works) throw Error('GitHub did not answer'); return {invocation:{issue:+number}}; };
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[5], supervised:false}));
    assert.equal(await source(), false);
    assert.deepEqual([batch.refused[5].reason, batch.asked, batch.supervised], ['GitHub did not answer', [5], undefined]);
    works = true;
    assert.equal(await source(), false);
    later(61);
    assert.equal(await source(), true);
    assert.deepEqual([batch.plan.at(-1).issue, batch.refused[5]], [5, undefined]);
    // Only what is not finished counts, so that a queue can work through a board for months.
    const many = (from, length, outcome) => Array.from({length}, (_, index) => ({issue:from + index, outcome, dependencies:[], overlaps:[]}));
    batch.plan.push(...many(1000, 498, 'merged'));
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[6]}));
    await source();
    assert.equal(batch.plan.at(-1).issue, 6);
    batch.plan.push(...many(2000, 498, 'blocked'));
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[7]}));
    await source();
    assert.match(batch.refused[7].reason, /500 issues that are not finished/);
    batch.plan = batch.plan.filter(row => row.outcome !== 'blocked');
    batch.plan.push(...many(3000, 2000 - batch.plan.length, 'merged'));
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[8]}));
    await source();
    assert.match(batch.refused[8].reason, /has had 2000 issues. Hand the rest to a new one/);
  });
  await test('a short outage does not refuse a new card, and nothing is asked during it', async () => {
    const {batch, hub, source, later} = setup({1:['Todo'], 2:['Todo']});
    let works = false;
    preset.discoverIssue = async ([number]) => { if (!works) throw Object.assign(Error('GitHub repository read rejected (502)'), {status:502}); return {invocation:{issue:+number}}; };
    assert.equal(await source(true), false);
    assert.deepEqual([batch.plan.length, batch.refused], [1, undefined]);
    works = true;
    later(2);
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => row.issue), [1,2]);
    // What the owner asked for by number is not forgotten, and the batch does not end without it.
    const asked = setup({});
    delete asked.batch.board;
    works = false;
    fs.writeFileSync(path.join(asked.dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[7]}));
    preset.discoverIssue = async ([number]) => { if (!works) throw Object.assign(Error('GitHub response omitted HTTP status'), {temporary:true}); return {invocation:{issue:+number}}; };
    assert.deepEqual([await asked.source(true), asked.source.waits(), asked.batch.refused], [false, true, undefined]);
    works = true;
    asked.later(1);
    assert.deepEqual([await asked.source(true), asked.source.waits(), asked.batch.plan.map(row => row.issue)], [true, false, [1,7]]);
    const {source:quiet, hub:other, batch:held} = setup({1:['Todo'], 2:['Todo']}, {}, {active: () => true});
    const before = other.log.length;
    assert.deepEqual([await quiet(true), other.log.length - before, held.plan.length], [false, 0, 1]);
  });
  await test('a start that failed can be tried again by number and by moving its card back', async () => {
    const {dir, batch, hub, notes, source, later} = setup({1:['Todo'], 2:['Todo'], 3:['Todo']});
    await source(true);
    const fail = number => Object.assign(batch.plan.find(row => row.issue === number), {outcome:'failed', error:'x', finished:'y', attempts:8});
    fail(1); fail(2);
    Object.assign(batch.plan.find(row => row.issue === 3), {outcome:'failed', workflowId:randomUUID()});  // This one has work to look at.
    await source(true);
    assert.deepEqual([1,2,3].map(number => hub.cards[number][0]), ['Blocking','Blocking','Blocking']);
    for (let look = 0; look < 3; look++) { later(6); await source(true); }  // Nothing by itself
    assert.deepEqual(batch.plan.map(row => row.outcome), ['failed','failed','failed']);
    fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({issues:[1,3]}));
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => [row.outcome, row.error, !!row.parked]), [['pending',undefined,false],['failed','x',false],['failed',undefined,false]]);
    hub.cards[2][0] = hub.cards[3][0] = 'Todo';
    later(6);
    assert.equal(await source(true), true);
    assert.deepEqual(batch.plan.map(row => [row.outcome, row.attempts, !!row.parked]), [['pending',undefined,false],['pending',undefined,false],['failed',undefined,false]]);
    assert.equal(notes.filter(([kind]) => kind === 'issue-retried').length, 2);
    // It waits for issues with the same file that joined in between, but never in a circle.
    const [one, two, three] = batch.plan;
    Object.assign(one, {outcome:'failed', workflowId:null, paths:['a.js','b.js'], overlaps:[]});
    Object.assign(two, {outcome:'running', paths:['a.js'], overlaps:[]});
    Object.assign(three, {outcome:'pending', workflowId:null, paths:['b.js'], overlaps:[1]});
    hub.cards[1][0] = 'Todo';
    batch.board.moved = {1:'blocked', 2:'working'};
    later(6);
    await source(true);
    assert.deepEqual([one.outcome, one.overlaps, one.overlapFiles], ['pending', [2], ['a.js']]);
    // A column for blocked cards that the owner has named, and a card of another queue, are no request.
    for (const change of [{columns:['Todo','Blocking']}, {without:[1]}]) {
      const again = setup({1:['Blocking']});
      Object.assign(again.batch.plan[0], {outcome:'failed'});
      Object.assign(again.batch.board, {moved:{1:'blocked'}}, change);
      if (change.without) again.hub.cards[1][0] = 'Todo';
      for (let look = 0; look < 3; look++) { again.later(6); await again.source(true); }
      assert.equal(again.batch.plan[0].outcome, 'failed', JSON.stringify(change));
    }
  });
  await test('no step goes on after the batch has ended', async () => {
    const {batch, posted, source, post} = setup({1:['Todo'], 2:['Todo'], 3:['Todo']});
    let release;
    const slow = new Promise(resolve => { release = resolve; });
    preset.discoverIssue = async ([number]) => { await slow; return {invocation:{issue:+number}}; };
    const step = source(true), closing = source.close();
    release();
    await Promise.all([step, closing]);
    assert.deepEqual([posted, batch.plan.length, await source(true)], [[], 1, false]);
  });
  Object.assign(preset, real);
  await test('dependencies on issues that join later, and circles', () => {
    const project = fs.mkdtempSync(path.join(os.tmpdir(), 'plan-')), git = (...args) => require('node:child_process').execFileSync('git', ['-C', project, ...args], {encoding:'utf8'}).trim();
    git('init','-q'); fs.writeFileSync(path.join(project,'a.js'), ''); git('add','.'); git('-c','user.name=t','-c','user.email=t@t','commit','-qm','x');
    const item = (issue, body = '') => ({base:git('rev-parse','HEAD'), context:{title:'T', body, blockers:[]}, invocation:{project, issue}, plan:{stopAt:'merge', github:{repository:'o/r'}}});
    const plan = preset.dispatchPlan([item(41,'Depends on #40'), item(42)]);
    assert.deepEqual(plan.map(row => [row.issue, row.dependencies, row.missing]), [[41,[],[40]],[42,[],undefined]]);
    plan.push(...preset.dispatchPlan([item(40)], false, [], plan));
    assert.deepEqual(plan[0].dependencies, [40]);
    // The other direction must not make both wait for ever.
    const loop = preset.dispatchPlan([item(51,'Depends on #50')]);
    const joined = preset.dispatchPlan([item(50,'Depends on #51')], false, [], loop);
    assert.deepEqual([loop[0].dependencies, joined[0].dependencies], [[], [51]]);
    const refused = [];
    assert.deepEqual(preset.dispatchPlan([item(7,'Depends on #8'), item(8,'Depends on #7'), item(9)], false, [], [], number => refused.push(number)).map(row => row.issue), [9]);
    assert.deepEqual(refused, [7,8]);
    assert.throws(() => preset.dispatchPlan([item(7,'Depends on #8'), item(8,'Depends on #7')]), /Circular/);
    fs.rmSync(project, {recursive:true});
  });
  await test('what an issue says about its order', () => {
    const read = body => preset.dependenciesOf({title:'T', body, blockers:[9], elsewhere:['Me/Api#4']}, 'o/r');
    assert.deepEqual(read(''), {own:[9], others:['me/api#4']});
    assert.deepEqual(read('Depends on #1, O/R#2 and https://github.com/o/r/pull/3.\n- [ ] #5\n- [x] #6\nSee #7'), {own:[9,1,2,3,5], others:['me/api#4']});
    assert.deepEqual(read('Blocked by: other/lib#8 and https://github.com/other/lib/issues/9'), {own:[9], others:['me/api#4','other/lib#8','other/lib#9']});
    const link = (repository, number) => ({repository_url:'https://api.github.com/repos/' + repository, number});
    assert.deepEqual(preset.blockersOf([link('O/r', 1), link('me/api', 2), {number:3}], 'o/R'), {blockers:[1], elsewhere:['me/api#2']});
  });
  await test('an issue waits for open ones outside its queue', async () => {
    const states = {7:'open', 'me/api#2':'open'}, texts = {41:'Depends on #7 and me/api#2', 42:'Depends on #8', 43:'Depends on me/secret#1'}, asked = [], notes = [];
    let failing = null, clock = 0, woken = 0, suspected = 0;
    const backend = {list:async () => [], api:async (method, url) => {
      asked.push(url);
      if (failing) throw failing;
      const [, repository, number] = /^\/repos\/(.+)\/issues\/(\d+)$/.exec(url), name = repository === 'o/r' ? number : repository + '#' + number;
      if (texts[name] !== undefined) return {title:'T', body:texts[name], state:'open'};
      if (!states[name]) throw Object.assign(Error('Not Found'), {status:404});
      return {state:states[name]};
    }};
    const row = (issue, more) => ({issue, dependencies:[], overlaps:[], outcome:'pending', ...more});
    const batch = {supervised:true, github:{repository:'o/r'}, brief:{repository:'/'}, plan:[row(40), row(41, {missing:[7], elsewhere:['me/api#2']}), row(42, {missing:[8]}), row(43, {elsewhere:['me/secret#1']})]};
    const dir = fs.mkdtempSync(path.join(home, 'outside-'));
    const source = batchSource(batch, dir, {backend, saveBatch() {}, note:(...args) => notes.push(args), wake:() => { woken++; }, outage:{active:() => false, suspect:() => { suspected++; }}, now:() => clock});
    const held = waitsOutside(batch), waiting = () => batch.plan.filter(held).map(item => item.issue);
    assert.deepEqual(waiting(), [41,42,43]);  // Not before CX has looked.
    failing = Object.assign(Error('GitHub did not answer'), {temporary:true});
    await source();
    assert.deepEqual([waiting(), suspected, source.waits()], [[41,42,43], 3, true]);
    failing = null;
    await source();
    assert.equal(asked.length, 3);  // Not every five seconds.
    clock += 31000;
    assert.equal(await source(), true);
    // A deleted issue of this repository holds nothing up. One that CX cannot see could be open.
    assert.deepEqual([waiting(), woken, batch.plan[1].outside, batch.plan[3].outside], [[41,43], 1, [{name:'#7'},{name:'me/api#2'}], [{name:'me/secret#1', hidden:true}]]);
    asked.length = 0;
    clock += 100000;
    await source();
    assert.deepEqual(asked, []);
    states[7] = 'closed';
    clock += 35000;
    assert.equal(await source(), false);
    assert.deepEqual(batch.plan[1].outside, [{name:'me/api#2'}]);
    states['me/api#2'] = 'closed';
    texts[43] = 'It needs nothing any more';  // The owner has changed the text.
    clock += 131000;
    assert.equal(await source(), true);
    assert.deepEqual([waiting(), source.waits(), batch.plan[1].outside, notes.map(([kind, data]) => [kind, data.issue])], [[], false, [], [['issue-waits-outside',41],['issue-freed',42],['issue-waits-outside',43],['issue-waits-outside',41],['issue-freed',41],['issue-freed',43]]]);
    assert.deepEqual(batchContext({...batch, id:'b'}, batch.plan[1], 'c').closedOutside, ['#7','me/api#2']);
    // An answer that says no is a question for the coordinator, and no reason to wait for ever.
    batch.plan.push(row(44, {missing:[7]}));
    failing = Object.assign(Error('Forbidden'), {status:403});
    assert.equal(await source(), true);
    assert.deepEqual([waiting(), notes.at(-1)[0]], [[], 'outside-unknown']);
    // The coordinator only hears of those that were really seen as closed.
    assert.equal(batchContext({...batch, id:'b'}, batch.plan.at(-1), 'c').closedOutside, undefined);
    assert.deepEqual(batch.plan[3].closedOutside, []);
    // One that joins the queue is an ordinary dependency from then on.
    failing = null; states[7] = 'open';
    batch.plan.push(row(45, {missing:[7]}), row(7));
    texts[45] = 'Depends on #7';
    await source();
    assert.deepEqual(waiting(), []);
    // Without a supervisor nobody would lift it, so everything stays as it was.
    delete batch.supervised;
    batch.plan.push(row(46, {missing:[7]}));
    assert.deepEqual(waiting(), []);
  });
  await test('a stop does not let waiting issues start', async () => {
    const dir = fs.mkdtempSync(path.join(home, 'stop-')), row = (issue, more) => ({issue, dependencies:[], overlaps:[], outcome:'pending', ...more});
    const batch = {supervised:true, max:2, github:{repository:'o/r'}, brief:{repository:'/'}, plan:[row(1, {missing:[9], outside:[{name:'#9'}]}), row(2)]}, held = waitsOutside(batch), started = [];
    const source = batchSource(batch, dir, {backend:{list:async () => [], api:async (method, url) => ({title:'T', body:/1$/.test(url) ? 'Depends on #9' : '', state:'open'})}, saveBatch() {}, note() {}, wake() {}, outage:{active:() => false, suspect() {}}, now:() => 0});
    const tell = value => { fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify(value)); source.apply(); };
    tell({supervised:false, places:null});
    assert.deepEqual([batch.supervised, held(batch.plan[0]), source.waits()], [undefined, true, false]);
    await preset.schedule(batch, {stopping:() => false, save() {}, overloaded:() => false, wait:async () => assert.fail('waits'), held, more:async () => source.waits(), async launch(child) { started.push(child.issue); child.outcome = 'merged'; }});
    assert.deepEqual([started, batch.status, batch.plan[0].outcome], [[2], 'finished', 'pending']);  // The batch ends, and #1 is still there.
    tell({supervised:true});
    assert.deepEqual([held(batch.plan[0]), source.waits(), batch.stopped], [true, true, undefined]);
    // The owner can also resume it by hand. What it waited for can be done by then, so CX looks before it ends.
    tell({supervised:false});
    batch.plan[0].outside = undefined;
    await source(true);
    assert.deepEqual([batch.plan[0].outside.map(item => item.name), held(batch.plan[0]), source.waits()], [['#9'], true, false]);
  });
  await test('the others go on while one waits for an issue outside', async () => {
    const row = (issue, more) => ({issue, dependencies:[], overlaps:[], outcome:'pending', ...more});
    const batch = {max:2, supervised:true, plan:[row(1, {missing:[9], outside:[{name:'#9'}]}), row(2), row(3, {dependencies:[1]})]}, started = [];
    let looks = 0;
    await preset.schedule(batch, {stopping:() => false, save() {}, overloaded:() => false, wait:async () => assert.fail('waits'), held:waitsOutside(batch),
      more:async () => { if (batch.plan[0].outcome !== 'pending') return false; if (++looks === 3) batch.plan[0].outside = []; return true; },
      async launch(child) { started.push(child.issue); child.outcome = 'merged'; }});
    assert.deepEqual([started, looks, batch.status], [[2,1,3], 3, 'finished']);
  });
  await test('a new limit and a share of places count at once', async () => {
    const row = issue => ({issue, dependencies:[], overlaps:[], outcome:'pending'});
    for (const parallel of [true, false]) {
      const {batch, dir, source, count} = setup({1:['Todo']});
      Object.assign(batch, {parallel, places:0});
      const ask = async value => { fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify(value)); await source(); };
      await ask({max:5}); await ask({max:21}); await ask({max:'3'}); await ask({places:-1});
      assert.deepEqual([batch.max, batch.places], [parallel ? 5 : 2, 0]);  // One without --parallel stays that way.
      const before = count().woken;
      await ask({places:3});
      assert.deepEqual([batch.places, count().woken], [3, before + 1]);
      await ask({places:null});
      assert.equal('places' in batch, false);
      // Several unread ones count in the order in which they were written, whatever their names are.
      for (let round = 0; round < 12; round++) {
        for (const places of [7, 5, 2]) { fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({places})); await new Promise(resolve => setTimeout(resolve, 2)); }
        await source();
        assert.equal(batch.places, 2);
      }
      await ask({places:null});
      await ask({supervised:true});
      assert.equal(batch.supervised, true);
      // Pull requests that exist already, as the owner wants it. Nothing else can get into the options of a batch.
      batch.refused = {9:{reason:'x', at:Date.now()}};
      await ask({drafts:['--continue-drafts', '--draft=35=80', '--check=x=rm -rf /', '--draft=1;2=3', 5]});
      assert.deepEqual([batch.shared, batch.refused], [['--authorize', '--continue-drafts', '--draft=35=80'], undefined]);
      await ask({drafts:['--draft=35=81', '--continue-drafts']});
      assert.deepEqual(batch.shared, ['--authorize', '--continue-drafts', '--draft=35=81']);
    }
    const batch = {max:3, places:0, plan:[row(1),row(2),row(3)]}, seen = [];
    let peak = 0, active = 0, waits = 0;
    await preset.schedule(batch, {stopping:() => false, save:() => { if (seen.at(-1) !== batch.status) seen.push(batch.status); }, overloaded:() => false,
      wait:async () => { if (++waits === 3) batch.places = 1; },
      async launch(child) { peak = Math.max(peak, ++active); await new Promise(resolve => setImmediate(resolve)); active--; child.outcome = 'merged'; if (child.issue === 1) batch.places = 5; }});
    assert.deepEqual([peak, waits, seen], [2, 3, ['running','waiting-place','running','finished']]);
    const single = {places:0, plan:[row(1)]}, order = [];
    setTimeout(() => { order.push('place'); single.places = 1; }, 50);
    await dispatchSequential(single, () => {}, () => false, undefined, undefined, async child => { order.push('start'); child.outcome = 'merged'; });
    assert.deepEqual([order, single.status], [['place','start'], 'finished']);
    assert.deepEqual([preset.parseIssue(['7','--parallel','--supervised','--places','0','--authorize'], true).places, preset.parseIssue(['7','--authorize'], true).places], [0, undefined]);
    assert.throws(() => preset.parseIssue(['7','--parallel','--places','1','--authorize'], true), /Unsupported/);
  });
  await test('the owner corrects the checks of one issue in a queue that runs', async () => {
    const {batch, dir, source, later} = setup({1:['Todo'], 2:['Todo'], 3:['Todo']});
    batch.shared = ['--check=needs=x', '--check=unit=y', '--check-for=3:unit=z', '--authorize'];
    const ask = async (...checks) => { const reply = randomUUID(); fs.writeFileSync(path.join(dir, `add-${randomUUID()}.json`), JSON.stringify({checks, reply})); await source(true); return JSON.parse(fs.readFileSync(path.join(dir, `reply-${reply}.json`))); };
    assert.deepEqual(await ask('--skip-check=1=needs', '--check-for=1:unit=a=b'), {1:{ok:true, when:'at its start, if it has a check with this name then'}});
    const of = issue => real.parse([String(issue), ...batch.shared]);
    assert.deepEqual([of(1).maybeSkip, of(1).flags.checks.map(check => check.name + ':' + check.argv[2])], [['needs'], ['needs:x','unit:a=b']]);
    assert.deepEqual([of(2).maybeSkip, of(2).flags.checks.length, of(3).flags.checks.at(-1).argv[2]], [undefined, 2, 'z']);  // The others keep theirs.
    await ask('--check-for=1:needs=c');  // The last word counts.
    assert.deepEqual([of(1).maybeSkip, of(1).flags.checks.map(check => check.name + ':' + check.argv[2])], [undefined, ['unit:a=b','needs:c']]);
    // A start that failed because of the check is tried again, and an issue that was refused joins.
    Object.assign(batch.plan.find(row => row.issue === 2), {outcome:'failed', error:'#2 and #3 wait for each other'});
    batch.refused = {9:{reason:'x', at:Date.now()}, 8:{reason:'y', at:Date.now()}};
    await ask('--skip-check=2=needs', '--skip-check=9=needs');
    assert.deepEqual([batch.plan.find(row => row.issue === 2).outcome, Object.keys(batch.refused)], ['pending', ['8']]);
    // One that waits for a commit no longer waits for it.
    Object.assign(batch.plan.find(row => row.issue === 3), {outside:[{name:'#35'}], commits:[{sha:'a'.repeat(40), check:'needs', pull:80, base:'main'}, {sha:'b'.repeat(40), check:'other', pull:81, base:'main'}]});
    await ask('--skip-check=3=needs');
    const third = batch.plan.find(row => row.issue === 3);
    assert.deepEqual([third.commits.map(item => item.check), third.outside], [['other'], undefined]);  // CX looks again.
    await ask('--check-for=3:other=true');
    batch.supervised = true;
    assert.deepEqual([third.commits, waitsOutside(batch)(third)], [[], false]);  // Nothing holds it up any more.
    delete batch.supervised;
    // Work in the same queue that only this check needs is no dependency any more. One that the issue names stays.
    Object.assign(third, {dependencies:[1,2], checkDependencies:{1:['needs','unit'], 2:['needs']}, outcome:'skipped', unmerged:[1,2]});
    batch.shared.push('--check-for=3:needs=x');
    await ask('--skip-check=3=needs');
    assert.deepEqual([third.dependencies, third.checkDependencies, third.unmerged, third.outcome], [[1], {1:['unit']}, [1], 'skipped']);
    await ask('--check-for=3:unit=z');
    assert.deepEqual([third.dependencies, third.unmerged, third.outcome], [[], undefined, 'pending']);
    // A check that only an earlier correction had set can be left out as well, and a wrong name is noticed.
    const {resolvePreset} = require('../container/cx-workflow-preset.cjs');
    await ask('--check-for=1:own=x');
    await ask('--skip-check=1=own');
    const input = {repository:'o/r', issue:1, title:'T', baseBranch:'main', base:'a'.repeat(40), platform:'codex'};
    assert.deepEqual(resolvePreset({...input, flags:of(1).flags, maybeSkip:of(1).maybeSkip}).checks.map(check => check.name), ['unit','needs','diff']);
    batch.plan.find(row => row.issue === 2).checkNames = ['toml','unit','diff'];  // As CX has read them, wherever they come from
    assert.match((await ask('--skip-check=2=nedes'))[2].error, /^It has no check with the name nedes\. It has: toml, unit, diff$/);
    assert.deepEqual((await ask('--skip-check=2=toml', '--check-for=2:more=x'))[2], {ok:true, when:'at its start'});
    assert.deepEqual(batch.plan.find(row => row.issue === 2).checkNames, ['unit','diff','more']);
    assert.match((await ask('--skip-check=2=diff'))[2].error, /CX always runs the check diff/);
    // While an issue starts, it has read its checks already. The correction follows afterwards.
    const second = batch.plan.find(row => row.issue === 2);
    second.starting = true;
    await ask('--skip-check=2=unit');
    assert.deepEqual(second.lateChecks, [{set:[], skip:['unit']}]);
    delete second.starting;
    // The new command of a check can need other work. CX reads the issue again and waits for that.
    const sha = 'd'.repeat(40), before2 = preset.discoverIssue;
    Object.assign(second, {dependencies:[], commits:undefined, checkDependencies:undefined, outcome:'pending'});
    batch.supervised = true;
    const read = commits => { preset.discoverIssue = async ([number]) => ({invocation:{issue:+number}, context:{commits}, plan:{checks:[{name:'needs'},{name:'diff'}]}}); };
    read([{sha, check:'needs', pull:80, base:'main', issue:3}]);
    await ask('--check-for=2:needs=git merge-base --is-ancestor ' + sha + ' HEAD');
    assert.deepEqual([second.recheck, waitsOutside(batch)(second), second.dependencies, second.checkDependencies, second.commits], [undefined, false, [3], {3:['needs']}, []]);
    Object.assign(second, {dependencies:[]});
    read([{sha, check:'needs', pull:90, base:'main', issue:35}]);
    await ask('--check-for=2:needs=git merge-base --is-ancestor ' + sha + ' HEAD || false');
    assert.deepEqual([second.commits.map(item => item.pull), waitsOutside(batch)(second)], [[90], true]);
    preset.discoverIssue = async () => { throw Error('#2 and #35 wait for each other'); };
    await ask('--check-for=2:needs=git merge-base --is-ancestor ' + sha + ' HEAD');
    assert.deepEqual([second.outcome, second.error, second.recheck], ['failed', '#2 and #35 wait for each other', undefined]);
    preset.discoverIssue = before2;
    await ask('--skip-check=2=needs');
    assert.deepEqual([second.outcome, waitsOutside(batch)(second)], ['pending', false]);
    delete batch.supervised;
    // Nothing else can get in this way.
    const before = JSON.stringify(batch.shared);
    for (const option of ['--check=x=y', '--check-for=x', '--owner={}', '--skip-check=1=']) assert.ok((await ask(option)).error, option);
    batch.plan.push({issue:7, workflowId:randomUUID(), outcome:'merged', dependencies:[], overlaps:[]});
    fs.mkdirSync(path.join(home, batch.plan.at(-1).workflowId), {mode:0o700});
    fs.writeFileSync(path.join(home, batch.plan.at(-1).workflowId, 'state.json'), JSON.stringify({id:batch.plan.at(-1).workflowId, status:'completed', brief:{}}));
    assert.deepEqual(await ask('--skip-check=7=needs'), {7:{ok:false, error:'It has ended already'}});
    assert.equal(JSON.stringify(batch.shared), before);
  });
  await test('an issue waits for the commit that its check needs', async () => {
    let merged = false, state = 'open', clock = 0;
    const asked = [], sha = 'c'.repeat(40), backend = {list:async () => [], api:async (method, url) => {
      asked.push(url);
      if (/\/compare\//.test(url)) return {status:merged ? 'ahead' : 'diverged'};
      return /\/pulls\//.test(url) ? {state} : {title:'T', body:/41$/.test(url) ? 'Depends on #35' : '', state:/35$/.test(url) ? state : 'open'};
    }};
    const row = (issue, commits) => ({issue, dependencies:[], overlaps:[], outcome:'pending', commits});
    const batch = {supervised:true, github:{repository:'o/r'}, brief:{repository:'/'}, plan:[row(41, [{sha, check:'needs', pull:80, base:'main', issue:35}]), row(42, [{sha, check:'needs', pull:80, base:'main'}])]};
    batch.plan[0].missing = [35];
    const dir = fs.mkdtempSync(path.join(home, 'commit-')), held = waitsOutside(batch), waiting = () => batch.plan.filter(held).map(item => item.issue);
    const source = batchSource(batch, dir, {backend, saveBatch() {}, note() {}, wake() {}, outage:{active:() => false, suspect() {}}, now:() => clock});
    assert.deepEqual(waiting(), [41,42]);
    await source();
    assert.deepEqual([waiting(), batch.plan[0].outside, batch.plan[1].outside], [[41,42], [{name:'#35', check:'needs', commit:'ccccccc', pull:80}], [{name:'pull request #80', check:'needs', commit:'ccccccc', pull:80}]]);
    assert.ok(asked.includes('/repos/o/r/compare/' + sha + '...main?per_page=1&page=2'));
    state = 'closed'; clock += 200000;  // Closed is not merged.
    await source();
    assert.deepEqual([waiting(), batch.plan[0].outside[0].closed], [[41,42], true]);
    merged = true; clock += 200000;
    await source();
    assert.deepEqual([waiting(), batchContext({...batch, id:'b'}, batch.plan[0], 'x').closedOutside], [[], ['#35']]);
  });
  await test('a queue announces more than 64 issues', async () => {
    const {createBackend} = require('../container/cx-workflow-github.cjs');
    const comments = [];
    const request = async (method, url, body) => {
      if (url === '/user') return {status:200, body:{id:7}};
      if (method === 'POST') { comments.push({id:comments.length + 1, body:body.body, user:{id:7}, url}); return {status:201, body:comments.at(-1)}; }
      return {status:200, body:/\/comments\?/.test(url) ? comments.filter(comment => url.startsWith(comment.url)) : {state:'open'}};
    };
    const plan = Array.from({length:70}, (_, index) => ({issue:index + 1, dependencies:[], overlaps:[], overlapFiles:[], stopAt:'merge', workflowId:null, outcome:'pending'}));
    const state = {id:randomUUID(), revision:1, authorizedAt:'x', plan, parallel:true, max:2, status:'posting', github:{repository:'o/r', intent:null, writes:[]}};
    const backend = createBackend({request, save() {}, journal() {}, redact:value => value});
    for (const row of plan) await backend.postDispatchPlan(state, row.issue, preset.batchComment(state, row));
    assert.equal(comments.length, 70);
    assert.equal(state.github.writes.length, 70);
  });

  await test('a queue waits at the usage limit and looks for new work before it ends', async () => {
    const row = issue => ({issue, dependencies:[], overlaps:[], outcome:'pending'});
    let limit = false, looks = 0;
    const started = [], batch = {max:1, supervised:true, plan:[row(1),row(2)]};
    const runtime = {stopping:() => false, save() {}, overloaded:() => false, limited:() => limit,
      wait:async () => { if (++looks === 3) { limit = false; batch.plan[0].outcome = 'pending'; } },
      more:async () => { if (batch.plan.length > 2) return false; batch.plan.push(row(3)); return true; },
      async launch(child) { started.push(child.issue); if (started.length === 1) { limit = true; child.outcome = 'needs-recovery'; } else child.outcome = 'merged'; }};
    await preset.schedule(batch, runtime);
    // An issue that waits for a machine of GitHub keeps its process, but not its place. That can last for weeks.
    {
      const plan = [1,2,3].map(issue => ({issue, outcome:'pending', dependencies:[], overlaps:[]})), order = [];
      let release, waits = 0;
      await preset.schedule({plan, max:1}, {stopping:() => false, save() {}, overloaded:() => false, wait:async () => { waits++; await new Promise(resolve => setTimeout(resolve, 5)); },
        idle:row => row.issue === 1 && waits > 2,
        launch:async row => {
          order.push(row.issue);
          if (row.issue === 1) await new Promise(resolve => { release = resolve; });
          if (row.issue === 3) release();
          row.outcome = 'merged';
        }});
      assert.deepEqual([order, plan.map(row => row.outcome)], [[1,2,3], ['merged','merged','merged']]);
      assert.ok(waits > 2 && waits < 20);
      // When it has a machine again, it needs a free place before its next step.
      const seen = []; let free, away = true;
      const two = [1,2].map(issue => ({issue, outcome:'pending', dependencies:[], overlaps:[]}));
      await preset.schedule({plan:two, max:1}, {stopping:() => false, save() {}, overloaded:() => false, wait:() => new Promise(resolve => setTimeout(resolve, 5)),
        idle:row => row.issue === 1 && away, free:look => { free = look; },
        launch:async row => {
          if (row.issue === 1) {
            while (!seen.includes('2 starts')) await new Promise(resolve => setTimeout(resolve, 2));
            seen.push('1 may ' + free());
            while (!free()) await new Promise(resolve => setTimeout(resolve, 2));
            away = false;
            seen.push('1 goes on');
          } else { seen.push('2 starts'); await new Promise(resolve => setTimeout(resolve, 40)); seen.push('2 ends'); }
          row.outcome = 'merged';
        }});
      assert.deepEqual(seen, ['2 starts', '1 may false', '2 ends', '1 goes on']);
      // It comes before new ones. Otherwise a board with new cards would keep it waiting for ever.
      const started = []; let wants = 0, gone = true;
      const three = [1,2,3,4].map(issue => ({issue, outcome:'pending', dependencies:[], overlaps:[]}));
      await preset.schedule({plan:three, max:1}, {stopping:() => false, save() {}, overloaded:() => false, wait:() => new Promise(resolve => setTimeout(resolve, 5)),
        idle:row => row.issue === 1 && gone, free:look => { free = look; }, returning:() => wants,
        launch:async row => {
          started.push(row.issue);
          if (row.issue === 1) {
            while (started.length < 2) await new Promise(resolve => setTimeout(resolve, 2));
            wants = 1;
            while (!free()) await new Promise(resolve => setTimeout(resolve, 2));
            wants = 0; gone = false; started.push('back');
          }
          await new Promise(resolve => setTimeout(resolve, 30));
          row.outcome = 'merged';
        }});
      assert.deepEqual(started, [1, 2, 'back', 3, 4]);
    }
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
