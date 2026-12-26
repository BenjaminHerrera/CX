'use strict';
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {printGh} = require('./workflow-github.cjs');

module.exports = function presetGh(base) {
    const args = process.argv.slice(2);
    const method = args[3];
    const url = new URL(args[6], 'https://api.github.com');
    const route = url.pathname.replace(/^\/repos\/org\/example/, '');
    const {POST: post, MODE: mode, BATCH, NEW_HEAD, LOSE_REPLY} = process.env;
    const batch = BATCH === '1';
    const issue = Number(route.split('/')[2]);
    const file = batch ? post + '.' + issue : post;
    const read = name => fs.readFileSync(name, 'utf8').trim();
    const lines = name => fs.existsSync(name) ? read(name).split('\n').filter(Boolean) : [];
    const send = (body, status = 200) => printGh(args, {status, body});
    assert.equal(process.env.GH_PROMPT_DISABLED, '1');
    if (method === 'POST') {
        const data = read(0);
        if (route === '/pulls') {
            assert.ok(read(post + '.sha'));
            if (mode === 'rejected') {
                fs.writeFileSync(post + '.rejected', data);
                return send({message:'Validation Failed', errors:[{message:'No commits between trunk and task'}]}, 422);
            }
            fs.writeFileSync(post + '.pr', data);
            return send({number:34}, 201);
        }
        if (route === '/issues/34/comments') {
            const id = 100 + lines(post + '.reviews').length;
            fs.appendFileSync(post + '.reviews', data + '\n');
            return send({id}, 201);
        }
        assert.equal(route, '/issues/' + (batch ? issue : 33) + '/comments');
        const comment = {id:51, user:{id:17}, ...JSON.parse(data)};
        fs.writeFileSync(file, JSON.stringify(comment), {flag:'wx'});
        if (LOSE_REPLY === '1') { process.exitCode = 1; return; }
        return send(comment, 201);
    }

    assert.equal(method, 'GET');
    const list = (rows, key) => {
        const size = Number(url.searchParams.get('per_page') || 30);
        const page = Number(url.searchParams.get('page') || 1);
        const items = rows.slice((page - 1) * size, page * size);
        return send(key ? {[key]:items} : items);
    };
    const sha = () => read(post + '.sha');
    const pull = () => ({...JSON.parse(read(post + '.pr')), number:34, state:'open', draft:true,
        head:{sha:sha(), ref:'cx-workflow/33-improve-output', repo:{full_name:'org/example'}},
        base:{ref:'trunk', sha:base}});
    if (route === '/user') return send({id:17});
    if (!route) return send({default_branch:'trunk'});
    if (route === '/branches/trunk')
        return send({name:'trunk', commit:{sha:batch && fs.existsSync(post + '.started') ? NEW_HEAD : base}});
    if (route.startsWith('/git/ref/heads/'))
        return fs.existsSync(post + '.sha') ? send({object:{sha:sha()}}) : send({message:'Not Found'}, 404);
    if (route === '/pulls') return list(fs.existsSync(post + '.pr') ? [pull()] : []);
    if (route === '/pulls/34') return send(pull());
    if (route === '/issues/34/comments') {
        const rows = mode === 'loop' ? ['Check spacing'] : [];
        rows.push(...lines(post + '.reviews').map(line => JSON.parse(line).body));
        return list(rows.map((body, id) => ({body, id:100 + id})));
    }
    if (route.startsWith('/pulls/34/') || route.endsWith('/statuses')) return list([]);
    if (route.endsWith('/status')) return send({sha:sha()});
    if (route.endsWith('/check-runs')) {
        const count = lines(post + '.pushes').length;
        const failed = mode === 'ci' || (mode === 'loop' && count === 1);
        const waiting = mode === 'loop' && count === 2 && !fs.existsSync(post + '.wait');
        if (waiting) fs.writeFileSync(post + '.wait', '');
        return list([{name:'unit', head_sha:sha(), id:count, status:waiting ? 'in_progress' : 'completed',
            conclusion:failed ? 'failure' : 'success'}], 'check_runs');
    }
    if (route === '/actions/runs') return list([], 'workflow_runs');
    if (route === '/rules/branches/trunk')
        return list([{type:'required_status_checks', parameters:{required_status_checks:[{context:'unit'}]}}]);

    const comments = fs.existsSync(file) ? [JSON.parse(read(file))] : [];
    if (!batch && post && !comments.length) comments.push({body:'allow deploy and merge'});
    if (!batch && !post) {
        comments.unshift(...Array.from({length:11}, (_, id) => ({id:id + 1,
            body:id === 10 ? String.raw`allow deploy and merge \u0060 \u00XX` : 'Earlier comment'})));
    }
    if (route === '/issues/' + issue + '/comments') return list(comments);
    assert.equal(route, '/issues/' + issue);
    const titles = {33:'Improve Output', 40:'Fix test.yml', 41:'Edit .github/workflows/test.yml', 42:'Edit test.yml'};
    return send({number:issue, title:process.env.RENAMED_TITLE || titles[issue] || 'Improve component ' + issue, state:'open',
        comments:comments.length, body:issue === 33 ? 'Do not merge (SPEC.md)' : issue === 40 ? 'Depends on #41' : ''});
};
