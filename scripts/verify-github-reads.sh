#!/usr/bin/env bash
# Explicit live probe only. Use the installed transport and a read-only token.
set -euo pipefail
if [[ $# != 1 || ! $1 =~ ^[A-Za-z0-9_-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*$ ]]; then
    echo "Usage: bash scripts/verify-github-reads.sh OWNER/REPO" >&2
    exit 2
fi
if [[ -z ${GH_TOKEN:-} ]]; then
    echo "Export a read-only GH_TOKEN first." >&2
    exit 2
fi
docker run --pull=never --rm --read-only -i -e GH_TOKEN -e GH_PROMPT_DISABLED=1 \
    -e GH_HOST=github.com --entrypoint node "${CX_IMAGE:-local/codex-isolated:latest}" - "$1" <<'NODE'
const {execute} = require('/usr/local/bin/cx-workflow');
const {ghTransport} = require('/usr/local/bin/cx-workflow-github.cjs');
const {GitHubAPI} = require('/usr/local/bin/cx-watch-github.cjs');
const root = '/repos/' + process.argv[2];
const request = ghTransport(execute);
const watch = new GitHubAPI(process.env.GH_TOKEN, 'https://api.github.com', () => {}, new AbortController().signal);
async function probe(name, path, valid, allowed = []) {
    // Print only fixed labels and HTTP codes. Never echo remote text or exceptions.
    let status;
    try {
        const result = await request('GET', root + path);
        status = result.status;
        if (allowed.includes(status)) {
            console.log(name, status, 'handled');
            return;
        }
        if (status !== 200 || !valid(result.body)) throw Error();
        console.log(name, status, 'OK');
        return result.body;
    } catch {
        console.error(name, status ?? 'transport/parser failure', 'unexpected response');
        process.exitCode = 1;
    }
}
(async () => {
    const repo = await probe('repository', '', x => typeof x.default_branch === 'string');
    if (!repo) return;
    const branch = '/branches/' + encodeURIComponent(repo.default_branch);
    const tip = await probe('branch', branch, x => /^[a-f0-9]{40}$/.test(x.commit.sha));
    await probe('branch protection', branch+'/protection', x => !!x, [403,404]);
    await probe('missing ref', '/git/ref/heads/cx-contract-'+crypto.randomUUID(), () => false, [404]);
    await probe('open pulls', '/pulls?state=open&per_page=10&page=1', Array.isArray);
    if (tip) {
        const sha = tip.commit.sha;
        await probe('checks', '/commits/'+sha+'/check-runs?filter=latest&per_page=10&page=1',
            x => Array.isArray(x.check_runs), [403]);
        await probe('actions', '/actions/runs?head_sha='+sha+'&per_page=10&page=1',
            x => Array.isArray(x.workflow_runs));
    }
    const {data} = await watch.get(root, {repository:true});
    if (data.default_branch !== repo.default_branch) throw Error();
    console.log('watch repository OK');
})().catch(() => { console.error('Unexpected live read failure'); process.exitCode = 1; });
NODE
