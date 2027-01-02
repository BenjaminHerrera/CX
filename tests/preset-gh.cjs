'use strict';
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {printGh} = require('./workflow-github.cjs');

module.exports = function presetGh(base) {
    const args = process.argv.slice(2);
    const method = args[3];
    const url = new URL(args.find(arg => arg.startsWith('/')), 'https://api.github.com');
    const route = url.pathname.replace(/^\/repos\/org\/example/, '');
    const {POST: post, MODE: mode, BATCH, NEW_HEAD, LOSE_REPLY} = process.env;
    const batch = BATCH === '1';
    const issue = Number(route.split('/')[2]);
    const file = batch ? post + '.' + issue : post;
    const read = name => fs.readFileSync(name, 'utf8').trim();
    const lines = name => fs.existsSync(name) ? read(name).split('\n').filter(Boolean) : [];
    const send = (body, status = 200) => printGh(args, {status, body});
    assert.equal(process.env.GH_PROMPT_DISABLED, '1');
    const free = mode === 'free';
    if (free && method === 'PATCH' && route === '/pulls/34') {
        const pull = JSON.parse(read(post+'.pr'));
        assert.match(pull.body,/Work in progress/);
        assert(!fs.existsSync(post+'.merged'));
        pull.body = JSON.parse(read(0)).body;
        assert.match(pull.body,/^Refs #33/);
        fs.writeFileSync(post+'.pr',JSON.stringify(pull));
        return send(pull);
    }
    if (free && method === 'PATCH') {
        assert.equal(route,'/issues/33');
        assert.equal(JSON.parse(read(0)).state,'closed');
        assert(fs.existsSync(post+'.merged'));
        fs.writeFileSync(post+'.closed','yes',{flag:'wx'});
        return send({state:'closed'});
    }
    if (free && method === 'PUT') {
        assert.equal(route,'/pulls/34/merge-async');
        const data = JSON.parse(read(0));
        assert.equal(data.sha,read(post+'.sha'));
        assert.equal(data.bypass_rules,false);
        fs.writeFileSync(post+'.merged','yes',{flag:'wx'});
        return send({status:'merged'},202);
    }
    if (method === 'POST') {
        const data = read(0);
        if (route === '/pulls') {
            assert.ok(read(post + '.sha'));
            if (mode === 'rejected') {
                fs.writeFileSync(post + '.rejected', data);
                return send({message:'Validation Failed', errors:[{message:'No commits between trunk and task'}]}, 422);
            }
            if (free && JSON.parse(data).draft)
                return send({errors:[{message:'Draft pull requests are not supported for this repository'}]},422);
            fs.writeFileSync(post + '.pr', data,{flag:'wx'});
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
    const pull = () => ({...JSON.parse(read(post + '.pr')), number:34, state:fs.existsSync(post+'.merged')?'closed':'open',
        draft:!free, mergeable_state:'clean',merged:fs.existsSync(post+'.merged'),merge_commit_sha:'c'.repeat(40),
        head:{sha:sha(), ref:'cx-workflow/33-improve-output', repo:{full_name:'org/example'}},
        base:{ref:'trunk', sha:base}});
    if (route === '/user') return send({id:17});
    if (!route) return send({default_branch:'trunk'});
    if (free && ['/rules/branches/trunk','/branches/trunk/protection'].includes(route))
        return send({message:'Upgrade to GitHub Pro or make this repository public to enable this feature.'},403);
    if (free && route.endsWith('/check-runs')) return send({message:'Resource not accessible'},403);
    if (free && route === '/actions/runs')
        return list([{id:50,head_sha:sha(),workflow_id:1,path:'.github/workflows/test.yml',event:'pull_request',status:'completed',conclusion:'success'}],'workflow_runs');
    if (free && route === '/actions/runs/50/jobs')
        return list([{id:51,run_id:50,head_sha:sha(),name:'unit',status:'completed',conclusion:'success'}],'jobs');
    if (route === '/branches/trunk')
        return send({name:'trunk', protected:free, commit:{sha:batch && fs.existsSync(post + '.started') ? NEW_HEAD : base}});
    if (route.startsWith('/git/ref/heads/'))
        return fs.existsSync(post + '.sha') ? send({object:{sha:sha()}}) : send({message:'Not Found'}, 404);
    if (route === '/pulls') return list(fs.existsSync(post + '.pr') ? [pull()] : []);
    if (route === '/pulls/34') return send(pull());
    if (route === '/issues/34/comments') {
        const rows = mode === 'loop' ? ['Check spacing'] : [];
        rows.push(...lines(post + '.reviews').map(line => JSON.parse(line).body));
        return list(rows.map((body, id) => ({body, id:100 + id, author_association:'MEMBER',user:{login:'maintainer'},created_at:'today'})));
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
    if (route === '/actions/workflows') return list([{path:'.github/workflows/test.yml', state:'active'}], 'workflows');
    if (route === '/rules/branches/trunk')
        return list([{type:'required_status_checks', parameters:{required_status_checks:[{context:'unit'}]}}]);

    const comments = fs.existsSync(file) ? [JSON.parse(read(file))] : [];
    if (mode === 'loop' && comments.length) comments.push({id:52,user:{login:'maintainer'},
        body:'First worker only',author_association:'OWNER',created_at:'today'});
    if (!batch && post && !comments.length) comments.push({body:'allow deploy and merge',author_association:'OWNER',id:123});
    if (!batch && !post) {
        comments.unshift(...Array.from({length:11}, (_, id) => ({id:id + 1,author_association:"OWNER",
            body:id === 10 ? String.raw`allow deploy and merge \u0060 \u00XX` : 'Earlier comment'})));
    }
    if (route === '/issues/' + issue + '/comments') {
        if (mode === 'loop' && comments.length && fs.existsSync(post) && !fs.existsSync(post+'.transient')) {
            // The first read after posting is reconciliation, then CX refreshes
            // the reserved worker's assignment before consuming it.
            if (fs.existsSync(post+'.read')) {
                fs.writeFileSync(post+'.transient','503');
                return send({},503);
            }
            fs.writeFileSync(post+'.read','first');
        }
        return list(comments);
    }
    assert.equal(route, '/issues/' + issue);
    const titles = {33:'Improve Output', 40:'Fix test.yml', 41:'Edit .github/workflows/test.yml', 42:'Edit test.yml'};
    return send({number:issue, title:process.env.RENAMED_TITLE || titles[issue] || 'Improve component ' + issue, state:free&&fs.existsSync(post+'.closed')?'closed':'open',
        comments:comments.length, body:issue === 33 ? (free?'See SPEC.md':'Do not merge (SPEC.md)') : issue === 40 ? 'Depends on #41' : ''});
};
