// GitHub workflow backend. gh owns authentication; no credential files or provider APIs.
'use strict';
const {createHash,randomUUID}=require('node:crypto');
const digest=value=>createHash('sha256').update(JSON.stringify(value)).digest('hex');
const fullSha=value=>typeof value==='string'&&/^[a-f0-9]{40}$/.test(value);
const workNotice='**Work in progress.** Drafts are unavailable. Please wait for CX review and checks.';
const normalizeBody=body=>(body||'').replaceAll('\r\n','\n');
const mergeBlocked='Merge confirmed; new evidence needs review before any issue closure';
function maintainerComment(row, writes = [], kind = 'issue') {
  if (!['OWNER','MEMBER','COLLABORATOR'].includes(row.author_association)) return false;
  if (/<!--\s*cx-(?:brief|review|batch|workflow):[^>]*-->/i.test(row.body || '')) return false;
  // Issue and PR discussion IDs share a namespace. Reviews and inline
  // comments have their own IDs, which may overlap recorded CX posts.
  return !['issue','comment'].includes(kind) || !writes.some(w =>
    w.commentId && w.commentId === row.id && w.outcome === 'confirmed');
}

function feedbackText(text, link, limit = 4096) {
  if (Buffer.byteLength(text) <= limit) return text;
  return Buffer.from(text).subarray(0,limit).toString().replace(/\ufffd$/,'') +
    '\n[Truncated. Read the full comment at ' + link + ']';
}

function feedbackLocation(repository, number, kind, id) {
  const anchor = kind === 'review' ? 'pullrequestreview-' : kind === 'review-comment' ? 'discussion_r' : 'issuecomment-';
  return 'https://github.com/' + repository + (kind === 'issue' ? '/issues/' : '/pull/') + number + '#' + anchor + id;
}

function appendFeedback(g, content) {
  const inbox = g.maintainerFeedback ||= [];
  const delivered = Math.min(g.workerCursor || 0,g.reviewerCursor ?? Infinity);
  const size = row => Buffer.byteLength(JSON.stringify(row)) + 1;
  let bytes = Buffer.byteLength(JSON.stringify(inbox)) + size(content);
  // Keep the newest context intact. Even when attribution alone no longer
  // fits, feedbackSeen still prevents replay of the omitted versions.
  for (let i = 0; bytes > 65536 && i < delivered; i++) {
    const {author,at,link} = inbox[i];
    const reference = {author,at,link};
    bytes += size(reference) - size(inbox[i]);
    inbox[i] = reference;
  }
  let remove = 0;
  while (bytes > 65536 && remove < delivered) bytes -= size(inbox[remove++]);
  if (bytes > 65536) throw Error('Feedback exceeds focused inbox limit; owner decision required');
  if (remove) {
    inbox.splice(0,remove);
    g.workerCursor -= remove;
    if (g.reviewerCursor !== undefined) g.reviewerCursor -= remove;
  }
  inbox.push(content);
}

function publicReview(body, failures) {
  if (!failures?.length) return body;
  const lines = body.split('\n');
  const header = lines.splice(0,2);
  const note = '[see the private check output]';
  const diagnostics = new Map();
  for (const row of failures) {
    if (row.outputFile) diagnostics.set(row.outputFile,note);
    for (const line of (row.tail || '').split('\n')) {
      const text = line.trim();
      if (!text) continue;
      // Keep relative source references and named tests in quoted failures.
      const references = text.match(/(?<![\w./-])(?:[\w.-]+\/)*[\w-]+(?:\.[\w-]+)+(?:[:][\w:]+)?|\btest[_A-Z][\w.]+/g) || [];
      if (references.includes(text)) continue;
      const replacement = [...references,note].join(' ');
      diagnostics.set(text,replacement);
      diagnostics.set(text.replace(/\s+/g,' '),replacement);
    }
  }
  for (const [text,replacement] of [...diagnostics].sort(([a],[b])=>b.length-a.length)) {
    for (let i = 0; i < lines.length; i++) {
      if (!lines[i].includes(text)) continue;
      if (lines[i].trim() === text || text.length >= 8) lines[i] = lines[i].replaceAll(text,()=>replacement);
      else if (text.length >= 3) lines[i] = lines[i].replace(new RegExp('(?<![\\w./-])'+RegExp.escape(text)+'(?![\\w./-])','g'),()=>replacement);
    }
  }
  return [...header,...lines].join('\n');
}

// Read raw URLs so user rewrite rules cannot make a different origin look authorized.
function githubTransport(git, expected, checkPush=false) {
  const rows=git(['config','--null','--get-regexp','^(remote[.]origin[.](url|pushurl)|url[.].*[.](push)?insteadof)$'])
    .split('\0').filter(Boolean).map(row=>row.split('\n'));
  const origins=rows.filter(([key])=>key==='remote.origin.url');
  const origin=origins[0]?.[1];
  const repository=/^(?:https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)([\w-]+\/[\w-][\w.-]*?)(?:\.git)?$/.exec(origin)?.[1];
  const pushes=rows.filter(([key])=>key==='remote.origin.pushurl');
  if (!repository || origins.length!==1 || origins[0].length!==2 || (expected && expected!==repository) ||
      (checkPush && (pushes.length>1 || pushes.some(row=>row.length!==2 || row[1]!==origin))))
    throw Error('GitHub origin or push URL differs from authorized repository');
  const url='https://github.com/'+repository+'.git';
  // Git picks the longest matching prefix. Refuse ties before recording a write.
  if (rows.some(([key,value])=>key.startsWith('url.') && value===url))
    throw Error('Conflicting Git URL rewrite for authorized repository');
  const options=['-c','url.'+url+'.insteadOf='+url,'-c','url.'+url+'.pushInsteadOf='+url,
    '-c','credential.helper=','-c','credential.helper=!gh auth git-credential'];
  return {repository,url,options};
}
function fingerprintOf({head,title,body,state,base,checks,feedbackGeneration}) {
  return digest({head,title,body,state,base,checks:checks?.generation,feedbackGeneration});
}
function matchesReview(state,review,data) {
  if (!data || data.head!==review.head || typeof data.title!=='string' || typeof data.body!=='string' ||
      !review.checkGeneration || data.checks?.generation!==review.checkGeneration ||
      !review.feedbackGeneration || data.feedbackGeneration!==review.feedbackGeneration) return false;
  if (review.contentHash) return digest([data.title,data.body])===review.contentHash;
  // Legacy reviews committed to both fields in the open PR fingerprint.
  // Reconstruct it using the reviewed base, never the post-merge branch tip.
  return fingerprintOf({...data,state:'open',base:state.reviewBase||state.base})===review.fingerprint;
}
// The same as in the review, apart from the checks. Jobs can still start or end while GitHub merges.
const sameButChecks=(state,review,data)=>matchesReview(state,review,data && {...data,checks:{...data.checks,generation:review.checkGeneration}});
function closureReview(state) {
  const g=state.github;
  if (state.status!=='blocked' || !String(state.error).startsWith(mergeBlocked) || state.active || state.cancelRequested ||
      !fullSha(g?.merge?.commit) || g.merge.pr!==g.pr || g.intent || !state.coordinator || !state.pending.length) return;
  const write=g.writes.at(-1), review=write?.payload?.review;
  if (write?.kind==='merge' && write.outcome==='confirmed' && review && (review.completeIssue || !closesIssue(state)) &&
      write.payload.head===review.head && review.head===g.merge.head && review.coordinator===state.coordinator && review.revision===state.revision &&
      state.pending.every(({event})=>event.event==='metadata' && sameButChecks(state,review,event.data))) return review;
}
// Required checks without enough successful results
function unmet(required,observations,statuses) {
  return required.filter(check=>{
    const rows=observations.filter(row=>matchesCheck(check,row)), commit=!check.appId && statuses.find(row=>row.name===check.context);
    return new Set(rows.map(row=>row.id)).size<(check.minimum??1) && !commit ||
      rows.some(row=>row.status!=='completed'||row.conclusion!=='success') || commit && commit.state!=='success';
  });
}
// What has not passed on the merged commit, by the list that the review had. Later rules can never be met any more.
// A run that GitHub skipped has started nothing. Many start only because the pull request was closed.
function openAfterMerge({checks},review) {
  if(!checks) return ['the checks'];
  return [...new Set([...unmet(review.required||checks.required,checks.observations,checks.statuses).map(check=>'check '+check.context),
    ...checks.actions.filter(run=>run.status!=='completed'||!['success','skipped'].includes(run.conclusion)).map(run=>'Actions run '+run.id+' '+(run.conclusion||run.status))])];
}
// Required checks that have definitely failed. One that still runs, was skipped or cancelled, or never got a machine has not.
function failedChecks(checks) {
  const never=new Set((checks?.unstarted||[]).flatMap(row=>row.jobs));
  const failed=row=>['failure','timed_out'].includes(row.conclusion) && !never.has(row.id) || ['failure','error'].includes(row.state);
  return [...new Set((checks?.missing||[]).filter(check=>checks.observations.some(row=>matchesCheck(check,row)&&failed(row)) ||
    !check.appId && checks.statuses.some(row=>row.name===check.context&&failed(row))).map(check=>check.context))];
}
// CX closes the issue after the merge, so it needs a clear yes for the whole issue. The permission in the brief is no
// such yes. Without it, nothing is merged. An older CX could merge first and then had no way to go on.
const closesIssue=state=>!!state.brief.actions?.includes('close-issue');
const lastMerge=state=>state.github?.writes?.findLast(row=>row.kind==='merge'&&row.outcome==='confirmed');
function unconfirmedMerge(state) {
  const g=state.github,write=lastMerge(state);
  return closesIssue(state) && !state.cancelRequested && !g?.intent && fullSha(g?.merge?.commit) && !g.completion?.confirmed &&
    !g.writes.some(row=>row.kind==='close-issue'&&row.outcome==='confirmed') && (g.merge.outside || !!write) && (write?.payload.review?.completeIssue!==true || !!g.completion);
}
function incomplete(state,summary) {
  const g=state.github,text=String(summary||'No reason was given').replace(/\s+/g,' ').trim().slice(0,1500).replace(/[.?!]?$/,'.');
  return g.merge ? 'Pull request #'+g.pr+' is merged, but it is not confirmed that issue #'+g.issue+' is complete. '+text+' Is the issue complete as it is, or what has to be checked before CX closes it?'
    : 'The change passed the review, but it is not confirmed that issue #'+g.issue+' is complete, so CX has not merged it. '+text+' What is still needed, or is the issue complete as it is?';
}
// Up to about a month, because that is how long a quota can take. GitHub allows 50 restarts of a run, within 30 days.
const AGAIN=[15,30,60,120,...Array(12).fill(240),...Array(12).fill(480),1440].map(minutes=>minutes*60000),AGAIN_MOST=45;
const NO_MACHINE='GitHub gave no machine to ';  // The supervisor knows these words.
function waitFor(state,reason) {
  state.status='waiting';
  state.waitReason=reason.slice(0,1000);
}
function pendingRequirements(state) {
  const {checks,mergeable}=state.github.snapshot;
  if(checks?.unstarted)return NO_MACHINE+checks.unstarted.map(row=>JSON.stringify(row.name)).join(', ')+', so no test has run. '+
    (state.github.again?.refused==='token'?'Start it again on GitHub later, because the token of CX may not (Actions: write). ':state.github.again?.refused?'CX has started it again '+AGAIN_MOST+' times, and stops now. Start it again on GitHub. ':
      state.preset&&state.brief.actions.includes('merge')?'CX starts it again later. ':'Start it again on GitHub later. ')+(checks.unstarted.find(row=>row.reason)?'GitHub says: '+checks.unstarted.find(row=>row.reason).reason:'GitHub names no reason. Often the included minutes are used up, or a spending limit or a payment is the cause');
  const missing=[...new Set((checks?.missing||[]).map(check=>'check '+check.context+(check.file?' ('+check.file+')':'')+
    (checks.observations?.some(row=>row.notStarted&&matchesCheck(check,row))?' (GitHub skipped it)':'')))];
  for(const run of checks?.actions||[]) {
    if(run.status!=='completed'||run.conclusion!=='success')
      missing.push('Actions run '+run.id+' '+(run.conclusion||run.status));
  }
  const {changes,approvals,required}=state.github.reviewStatus||{};
  if(changes)missing.push('changes requested by '+changes+' reviewer(s)');
  if(approvals<required)missing.push('review approvals '+approvals+'/'+required);
  if(['blocked','unstable'].includes(mergeable))
    missing.unshift('GitHub reports '+mergeable+(missing.length?'':' despite passing checks and no visible review deficit. Inspect PR merge restrictions'));
  return missing.join(', ');
}
function matchesCheck(check, row) {
  return row.name === check.context && (!check.appId || row.appId === check.appId) &&
    (check.file ? row.event === 'pull_request' && row.file === check.file : !row.actionsOnly) &&
    !(check.conditional && row.status === 'completed' && row.conclusion === 'skipped');
}
// Workflows for pull requests that GitHub can skip as a whole, or that start when a draft is marked ready.
const draftWorkflows=state=>state.preset?.plan?.draftWorkflows||[];
// After a draft was marked ready, the jobs for that can take a moment to appear. So long, CX does not merge without them.
// If a required check has not started for so long, CX asks the owner.
const READY_WAIT=120000,ASK_AFTER=600000;
class NoCommitsError extends Error {}
class GitHubError extends Error {
  constructor(message,status,response){
    super(message);this.status=status;
    // Retain only the exact signal, never arbitrary server text.
    this.branchNotProtected=status===404&&response?.message==='Branch not protected';
    this.notAllowed=[401,404].includes(status)||status===403&&/not accessible|must have|permission|scope/i.test(String(response?.message||''));
    // Distinguish plan limitations from permission, validation and quota errors.
    const reason = response?.message || '';
    this.planLimited = status === 403 && (
      /\bupgrade (?:your |the )?(?:plan|account|organization|repository|subscription|to GitHub)\b/i.test(reason) ||
      /\bmake (?:this |the |your )?(?:repository|repo) public\b/i.test(reason) ||
      /\b(?:only available (?:for|on|in) public|not available (?:for|on|in) private) repositor/i.test(reason));
    const errors = Array.isArray(response?.errors) ? response.errors : [];
    this.draftsUnavailable = status === 422 && [reason, ...errors].some(row => {
      const text = row?.message ?? row;
      return typeof text === 'string' && (/\bdrafts?\b/i.test(text) || row.field === 'draft') &&
        /\b(?:unavailable|unsupported|not (?:yet )?(?:supported|available|enabled)|doesn't support|does not support|only available (?:for|in|on) public|upgrade)\b/i.test(text);
    });
    const noCommits = text => typeof text === 'string' && /^No commits between\b/i.test(text);
    this.noCommits = status === 422 && (noCommits(response?.message) ||
      (Array.isArray(response?.errors) && response.errors.some(row => noCommits(row?.message ?? row))));
  }
}
// GitHub or the connection fails now, and the same request can succeed later. A refusal is no such error.
function temporary(error) {
  return !!error && !!(error.temporary || error.timedOut || error.rateLimited || error.status === 429 || error.status >= 500);
}
const unanswered = message => Object.assign(new GitHubError(message), {temporary:true});
function closingReferences(text){return /\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+(?:[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)?#\d+|\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+https:\/\/github\.com\/[^\s]+\/issues\/\d+/i.test(text||'');}
const plainReferences=text=>text.replace(/\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(\s*:?\s+)(?=(?:[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)?#\d|https:\/\/github\.com\/[^\s]+\/issues\/\d)/gi,'$1$2issue ');
// Commits can close the issue of this workflow. CX closes it after the merge anyway, and only merges if it is complete.
function closesOthers(state,text){
  if(!closingReferences(text)||!closesIssue(state)||!state.github.issue)return closingReferences(text);
  const own=new RegExp('^(?:'+state.github.repository.replace(/[.]/g,'\\.')+')?#'+state.github.issue+'$','i');
  return [...text.matchAll(/\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+(\S*?(?:#|\/issues\/)\d+)/gi)].some(([,name])=>!own.test(name.replace(/^https:\/\/github\.com\//i,'').replace('/issues/','#')));
}
function validateGitHub(brief){
  const g=brief.github;if(!g)return;
  if(!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(g.repository||''))throw Error('GitHub repository must be OWNER/REPO');
  for(const key of ['pr','issue'])if(g[key]!==undefined&&(!Number.isSafeInteger(g[key])||g[key]<1))throw Error('Invalid GitHub '+key);
  for(const key of ['branch','baseBranch'])if(g[key]!==undefined&&(!/^[A-Za-z0-9][A-Za-z0-9_./-]*$/.test(g[key])||g[key].includes('..')||g[key].endsWith('/')||g[key].includes('@{')))throw Error('Invalid GitHub branch');
  if(!Array.isArray(g.requiredChecks))throw Error('Explicit github.requiredChecks array required');
  for(const check of g.requiredChecks)if(typeof check==='string'?!check.trim():!check||typeof check.context!=='string'||!check.context.trim()||check.appId!==undefined&&(!Number.isSafeInteger(check.appId)||check.appId<1))throw Error('Invalid required check identity');
  if(g.mergeMethod!==undefined&&!['merge','squash','rebase'].includes(g.mergeMethod))throw Error('Invalid merge method');
  if(g.completeIssue!==undefined&&typeof g.completeIssue!=='boolean')throw Error('completeIssue must be boolean');
  if(brief.actions.includes('close-issue')&&(!g.completeIssue||!g.issue||!brief.actions.includes('merge')))throw Error('Issue closure requires merge, completeIssue and issue in the accepted brief');
  if(closingReferences(g.body)||closingReferences(g.title))throw Error('Use Refs instead of automatic issue-closing references; issue closure is separately gated');
  if(!g.pr&&brief.actions.includes('draft-pr')&&(!g.title||typeof g.body!=='string'))throw Error('Draft creation requires title/body');
  if(brief.actions.includes('merge')&&!g.pr&&!brief.actions.includes('draft-pr'))throw Error('Merge requires an existing PR or draft-pr action');
  if(brief.actions.includes('merge')&&!brief.actions.includes('push'))throw Error('Merge authorization requires push authorization');
}
const RESPONSE_LIMIT = 256 * 1024;
function oversized(name) {
  const error = new GitHubError('GitHub '+name+' response is oversized (limit '+RESPONSE_LIMIT+' bytes)');
  error.code = 'ENOBUFS';
  return error;
}
// Reasons come from GitHub or from gh. They name no address of a network, and no token.
const publicReason = text => String(text || '').replace(/\s+/g,' ').trim()
  .replace(/(\b[a-z][a-z0-9+.-]*:\/\/)[^\s/]+@/gi,'$1[REDACTED]@')
  .replace(/(?<![\w:])(?=[0-9a-f.:]*::|(?:[0-9a-f.]*:){3})[0-9a-f.:]+(?:%\w+)?|\b\d{1,3}(?:\.\d{1,3}){3}\b/gi,'[address]')
  .replace(/\b(?:gh[pousr]_|github_pat_)\w+/g,'[REDACTED]').slice(0,200);
const ghReason = text => publicReason(String(text || '').split('\n').find(line => line.trim()));
// A container only gets a login with CX_GH_TOKEN_FILE. Without one, gh gives up with code 4. If GH_HOST is set or its
// settings name the host, it asks without a login, and GitHub answers with a limit for the address, which is 0 for boards.
const NO_LOGIN = 'GitHub CLI has no login in this container. It gets one from the file that CX_GH_TOKEN_FILE names';
const hasLogin = (env = process.env, file = '/cx-github-token') => !!(env.GH_TOKEN || env.GITHUB_TOKEN) || require('node:fs').existsSync(file);
const anonymous = message => /authenticated requests get a higher rate limit/i.test(message || '');
function anonymousError(known = hasLogin()) {
  return known ? unanswered('GitHub did not recognize the login of this container, although CX sent it') : new GitHubError(NO_LOGIN,401);
}
// When GitHub accepts requests again. It says so in seconds, or as the time at which the hour of the limit ends.
function retryTime(headers, now = Date.now()) {
  const after = /^retry-after:\s*(\d+)\s*$/im.exec(headers), reset = /^x-ratelimit-reset:\s*(\d+)\s*$/im.exec(headers);
  const at = after ? now + after[1] * 1000 : reset && /^x-ratelimit-remaining:\s*0\s*$/im.test(headers) ? reset[1] * 1000 : 0;
  return at > now ? Math.min(at,now + 3600000) + 1000 : undefined;
}
function parseResponse(out, name='API') {
  if (!Buffer.isBuffer(out)) out = Buffer.from(out);
  if (out.length > RESPONSE_LIMIT) throw oversized(name);
  const boundary = /\r?\n\r?\n/.exec(out.toString('latin1'));
  const headers = out.toString('latin1', 0, boundary?.index);
  const match = headers.match(/^HTTP\/\S+\s+(\d{3})\b/);
  if (!match) throw unanswered('GitHub response omitted HTTP status');
  if (!boundary) throw new GitHubError('Invalid GitHub response headers');
  const status = Number(match[1]);
  const start = boundary.index + boundary[0].length;
  let data = out.subarray(start);
  // gh 2.23 can consume an entire error body while retaining its gzip header.
  if (data.length && /^content-encoding:\s*gzip\s*$/im.test(headers)) {
    try { data = require('node:zlib').gunzipSync(data, {maxOutputLength: RESPONSE_LIMIT - start}); }
    catch (error) {
      if (error.code === 'ERR_BUFFER_TOO_LARGE') throw oversized(name);
      throw new GitHubError('Invalid compressed GitHub response');
    }
  }
  const raw = data.toString('utf8').trim();
  let body = null;
  try { if (raw) body = JSON.parse(raw); }
  catch { throw new GitHubError('Invalid GitHub JSON response'); }
  const result = {status, body};
  if (status === 429 || status === 403 && (/^(?:retry-after:|x-ratelimit-remaining:\s*0\s*$)/im.test(headers)
      || /rate limit/i.test(body?.message))) {
    result.rateLimited = true;
    const at = retryTime(headers);
    if (at) result.retryAt = at;
  }
  return result;
}
function ghTransport(execute){
  return async(method,endpoint,body,options={})=>{
    const args=['gh','api','--include','--method',method,'-H','Accept: application/vnd.github+json',...(endpoint.includes('/merge-async')?['-H','X-GitHub-Api-Version: 2026-03-10']:[]),endpoint];
    // gh 2.23 rewrites literal Unicode escape text in JSON. Explicit gzip
    // protects reads and echoed write bodies until bounded decompression.
    const {name} = requestClass(method,endpoint);
    // gh 2.23 can consume compressed error bodies. We need the actual
    // rejection text for plan limits and the legacy protection 404.
    if (!['branch-protection read','branch-rules read'].includes(name) && !(method==='POST' && body?.draft))
      args.push('-H','Accept-Encoding: gzip');
    if(body!==undefined)args.push('--input','-');
    let response;
    try {
      response=await execute(args,{timeoutMessage:'GitHub did not answer within 30 seconds',...options,githubRead:method==='GET',binary:true,keepErrors:true,timeout:30000,input:body===undefined?'':JSON.stringify(body)});
    } catch (error) {
      if (error.code === 'ENOBUFS') throw oversized(name);
      throw error;
    }
    // Waiting does not repair the token file. cx-gh ends with this code before it asks GitHub.
    if(response.code===78)throw new GitHubError('The GitHub token file is empty or cannot be read');
    if(response.code===4 && !response.out.length)throw new GitHubError(NO_LOGIN,401);
    let result;
    try { result=parseResponse(response.out,name); }
    catch (error) {
      if (!error.temporary) throw error;
      throw unanswered('GitHub did not answer the '+name+' request (gh exit code '+response.code+(ghReason(response.err) ? ', ' + ghReason(response.err) : '')+')');
    }
    if(response.code!==0&&result.status<400)throw unanswered('GitHub command failed before a definitive response');
    return result;
  };
}
// Names a rejected request by class and the fine-grained token permission GitHub
// documents for it, never by URL, so status alone shows the cause.
const REQUEST_CLASSES=[
  [/\/issues\/\d+\/dependencies\/blocked_by$/,'issue-dependencies','Issues: read'],
  [/\/pulls\/\d+\/merge-async\//,'merge-status','Pull requests: read'],
  [/^\/user$/,'user',null],
  [/^\/repos\/[^/]+\/[^/]+$/,'repository','Metadata: read'],
  [/\/branches\/[^/]+\/protection$/,'branch-protection','Administration: read'],
  [/\/rules\/branches\/[^/]+$/,'branch-rules','Metadata: read'],
  [/\/branches\/[^/]+$/,'branch','Contents: read'],
  [/\/commits\/[^/]+\/status(?:es)?$/,'commit-status','Commit statuses: read'],
  [/\/commits\/[^/]+\/check-runs$/,'check-runs','a classic token with repo scope or gh OAuth login; fine-grained tokens cannot call the Checks API'],
  [/\/actions\/runs\/\d+\/jobs$/,'actions-jobs','Actions: read'],
  [/\/actions\/workflows$/,'actions-workflows','Actions: read'],
  [/\/actions\/(?:workflows\/[^/]+\/)?runs$/,'actions-runs','Actions: read'],
  [/\/contents\//,'workflow-file','Contents: read'],
  [/\/git\/refs?\//,'git-ref','Contents: read'],
  [/\/pulls\/\d+\/(?:reviews|comments)$/,'pull-request-feedback','Pull requests: read'],
  [/\/issues\/\d+\/comments$/,'issue-comments','Issues: read'],
  [/\/pulls(?:\/\d+)?$/,'pull-request','Pull requests: read'],
  [/\/issues\/\d+$/,'issue','Issues: read'],
];
function requestClass(method,url){
  if(method!=='GET')return {name:'write',permission:null};
  const pathname=String(url).split('?')[0];for(const [pattern,name,permission] of REQUEST_CLASSES)if(pattern.test(pathname))return {name:name+' read',permission};
  return {name:'read',permission:null};
}
function rejection(method,url,{status,body}){
  const {name,permission}=requestClass(method,url);
  const message='GitHub '+name+' rejected ('+status+')';
  if(status===403 && /\b(?:SAML|SSO|single sign[- ]on)\b/i.test(body?.message))
    return new GitHubError(message+'; verify organization SSO authorization (SAML)',status);
  const needs=[403,404].includes(status)&&permission?'; needs '+permission:'';
  return new GitHubError(message+needs+'; reconcile permissions, authentication or server state',status,body);
}
function createBackend({requestMerge,execute,git,save,journal,enqueue,redact=value=>value,sanitizeFeedback=redact,safeOutput=redact,request=ghTransport(execute),signal,shouldStop=()=>false,patience=0,onOutage=()=>{},now=Date.now,wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))}){
  let writingState;
  const grant = Symbol('batch merge grant');
  // A running issue repeats a read that fails for a moment. Otherwise it would stop and need a recovery.
  // A write is never repeated here, because nobody knows whether it has arrived.
  let impatient=false;
  async function api(method,url,body,options={}){
    for (let tries=0,since=now();;tries++) {
      try {
        const found=await once(method,url,body,options);
        if (patience) onOutage(null);  // Also the note of a request that another one has answered
        return found;
      } catch (error) {
        if (method!=='GET' || impatient || !temporary(error) || error.unreconciledGroup || now()-since>=patience) throw error;
        onOutage(error,since);
        // Look for a pause or a cancellation every second.
        for (const next=Math.max(now()+Math.min(2000*2**tries,60000),error.retryAt||0); now()<next; await wait(1000))
          if (signal?.aborted||shouldStop()) throw Error('Workflow stopped before GitHub request');
      }
    }
  }
  async function once(method,url,body,options={}){
    if(signal?.aborted||shouldStop())throw Error('Workflow stopped before GitHub request');
    if(method!=='GET'&&!writingState)throw Error('GitHub writes require a durable coordinator intent');
    const tracked=method!=='GET'?{workflowId:writingState.id,onSpawn:pid=>{writingState.github.intent.pid=pid;save(writingState);}}:{};
    const response=await request(method,url,body,{signal,...tracked,...options});
    if(!response||!Number.isInteger(response.status))throw unanswered('GitHub response unavailable');
    // GitHub has refused it. For a write, that is a result. A read is repeated.
    if (anonymous(response.body?.message)) throw method === 'GET' ? anonymousError() : Object.assign(anonymousError(),{status:response.status});
    if (response.rateLimited) {
      const error = new GitHubError('GitHub '+requestClass(method,url).name+' rate limited ('+response.status+')',response.status);
      error.rateLimited = true;
      error.retryAt = response.retryAt;
      throw error;
    }
    if(response.status<200||response.status>=300)throw rejection(method,url,response);
    return response.body;
  }
  async function list(url,field) {
    const rows = [];
    // Keep the 2,000-row ceiling while reducing the size of metadata-heavy pages.
    const pageSize = 10;
    for (let page = 1; page <= 2000 / pageSize; page++) {
      const result = await api('GET',url+(url.includes('?')?'&':'?')+'per_page='+pageSize+'&page='+page);
      const items = field ? result?.[field] : result;
      if (!Array.isArray(items)) throw new GitHubError('Invalid GitHub list');
      rows.push(...items);
      if (items.length < pageSize) return rows;
    }
    throw new GitHubError('GitHub pagination limit exceeded');
  }
  const base=state=>'/repos/'+state.github.repository;
  const requireAction=(state,action)=>{if(!state.brief.actions.includes(action))throw Error('Accepted brief does not authorize '+action);};
  function coordinator(state,role){if(role!=='coordinator'||!state.coordinator||(state.active?state.active.phase!=='review':(state.github?.review?.coordinator||state.github?.intent?.coordinator)!==state.coordinator))throw Error('Only the active coordinator review can authorize GitHub actions');}
  function initialize(state){if(!state.github){const g=state.brief.github;state.github={repository:g.repository,branch:g.branch||git(state.worktree,['branch','--show-current']),baseBranch:g.baseBranch||'main',pr:g.pr||null,issue:g.issue||null,feedbackSeen:[],writes:[],intent:null};save(state);}return state.github;}
  async function remote(state){try{const ref=await api('GET',base(state)+'/git/ref/heads/'+encodeURIComponent(state.github.branch));if(!fullSha(ref.object?.sha))throw Error('Invalid remote head');return ref.object.sha;}catch(error){if(error.status===404)return null;throw error;}}
  function marker(state){return '<!-- cx-workflow:'+state.id+' -->';}
  async function findPR(state){const g=state.github;if(g.pr)return api('GET',base(state)+'/pulls/'+g.pr);
    const rows=await list(base(state)+'/pulls?state=all&head='+encodeURIComponent(g.repository.split('/')[0]+':'+g.branch)+'&base='+encodeURIComponent(g.baseBranch));
    const owned=rows.filter(row=>(row.body||'').includes(marker(state)));if(owned.length>1)throw Error('Multiple workflow PRs require owner reconciliation');
    if(owned.length){g.pr=owned[0].number;save(state);return api('GET',base(state)+'/pulls/'+g.pr);}return null;
  }
  async function requirements(state,branch,branchInfo){
    const root=base(state),name=encodeURIComponent(branch),info=branchInfo??await api('GET',root+'/branches/'+name);
    const unavailable = state.github.unavailableRules = [];
    function planLimit(error, feature, empty) {
      if (!error.planLimited) throw error;
      unavailable.push(feature + ' unavailable on this GitHub plan');
      return empty;
    }
    const rules=await list(root+'/rules/branches/'+name).catch(error=>planLimit(error,'Rulesets',[]));
    let legacy=[];
    const reviews=rules.filter(rule=>rule.type==='pull_request').map(rule=>rule.parameters);
    if(info.protection?.required_pull_request_reviews)reviews.push(info.protection.required_pull_request_reviews);
    if(info.protected){
      // Rulesets alone can mark a branch protected without legacy protection.
      const protection=await api('GET',root+'/branches/'+name+'/protection').catch(error=>{
        if(error instanceof GitHubError&&error.branchNotProtected)return {};
        return planLimit(error,'Classic branch protection',{});
      });
      reviews.push(protection.required_pull_request_reviews);
      const checks=protection.required_status_checks;
      if(checks)legacy=checks.checks?.length?checks.checks.map(c=>({context:c.context,appId:c.app_id>0?c.app_id:null})):(checks.contexts||[]).map(context=>({context,appId:null}));
    }
    state.github.reviewStatus={required:Math.max(0,...reviews.map(rule=>rule?.required_approving_review_count||0))};
    const configured=state.brief.github.requiredChecks.map(c=>typeof c==='string'?{context:c,appId:null}:{context:c.context,appId:c.appId||null});
    state.github.queueRequired=rules.some(rule=>rule.type==='merge_queue');
    const active=rules.filter(r=>r.type==='required_status_checks').flatMap(r=>(r.parameters?.required_status_checks||[]).map(c=>({context:c.context,appId:c.integration_id>0?c.integration_id:null})));
    // The preset stores display names once, but each source workflow owes
    // its own PR job. Keep live rules separate, including their app bindings.
    const jobs = state.preset?.plan?.discovery?.jobs || [];
    const resolved = configured.flatMap(check => {
      const matching = jobs.filter(job => job.names.includes(check.context));
      if (!matching.length || check.appId) return [check];
      return [...new Set(matching.map(job => job.file))].map(file => {
        const mandatory = matching.filter(job => job.file === file && !job.conditional);
        // Each static job needs its own success. Tied dynamic prefixes share
        // the same historical rows, so count those occurrences only once.
        const minimum = mandatory.filter(job => !job.runtime).length +
          Math.max(0,...mandatory.filter(job => job.runtime).map(job =>
            job.names.filter(name => name === check.context).length));
        return {context:check.context, appId:15368, file, conditional:!minimum, minimum};
      });
    });
    return [...new Map([...resolved,...legacy,...active].map(c=>[JSON.stringify(c),c])).values()].sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b)));
  }
  // The files of the workflows that somebody has switched off in the Actions tab. Without a clear answer, none counts as switched off.
  async function switchedOff(root){
    const rows=await list(root+'/actions/workflows','workflows').catch(error=>{if([403,404].includes(error.status)&&!error.rateLimited)return [];throw error;});
    return new Set(rows.filter(row=>['disabled_manually','disabled_inactivity'].includes(row.state)).map(row=>row.path));
  }
  function latestActions(head,runs,fallback,required,drafts=[]){
    const latest=new Map();
    for(const run of runs){
      if(run.head_sha!==head)throw Error('Actions run returned another head');
      // Keep a newer push from hiding the PR run for a discovered job.
      const byEvent=fallback || [...required,...drafts].some(row=>row.file && row.file===run.path);
      const key=byEvent?run.workflow_id+':'+run.event:run.workflow_id;
      const previous=latest.get(key),attempt=run.run_attempt||1;
      if(!previous||run.id>previous.id||run.id===previous.id&&attempt>previous.attempt)
        latest.set(key,{id:run.id,workflow:run.workflow_id,attempt,status:run.status,conclusion:run.conclusion,
          ...(byEvent?{event:run.event,file:run.path}:{})});
    }
    return [...latest.values()].sort((a,b)=>a.id-b.id);
  }
  async function actionsJobs(root,head,actions,required,fallback,drafts){
    const jobs=[],notStarted=new Set(),skippedJobs=new Set();
    for(const run of actions){
      const discovered=required.filter(check=>check.file && run.event==='pull_request' && check.file===run.file);
      const conditional=new Set(discovered.filter(check=>check.conditional).map(check=>check.context));
      const known=run.event==='pull_request' && drafts.find(row=>row.skips && row.file===run.file);
      for(const name of known?.names||[])conditional.add(name);
      const skipped=conditional.size && run.status==='completed' && run.conclusion==='skipped';
      const observe=fallback && ['pull_request','push'].includes(run.event);
      if(!discovered.length && !observe && !skipped)continue;
      if(!Number.isSafeInteger(run.id)||!Number.isSafeInteger(run.workflow))throw Error('Invalid Actions run identity');
      const rows=await list(root+'/actions/runs/'+run.id+'/jobs?filter=latest','jobs');
      for(const job of rows){
        if(job.head_sha!==head||job.run_id!==run.id||!Number.isSafeInteger(job.id))
          throw Error('Actions job does not match the exact head and run');
        if(!(observe ? required : discovered).some(check=>check.context===job.name))continue;
        // Feed the same completed/pending observations to merge and failure counting.
        const pending=['pending','queued','requested','waiting','in_progress'].includes(job.status);
        jobs.push({id:job.id,name:job.name,appId:15368,workflow:run.workflow,event:run.event,file:run.file,actionsOnly:!fallback,
          status:pending?job.status:'completed',updated:job.completed_at||job.started_at,
          conclusion:pending?null:job.status==='completed'?job.conclusion||'failure':'failure'});
      }
      // A workflow with only skipped conditional jobs never started. Verify
      // the complete run, including jobs outside the configured list.
      if(skipped && rows.length && rows.every(job=>job.status==='completed' &&
          job.conclusion==='skipped' && conditional.has(job.name))){
        notStarted.add(run.id);
        for(const job of rows)skippedJobs.add(job.id);
      }
    }
    return {jobs,skippedJobs,notStarted:actions.filter(run=>notStarted.has(run.id)),started:actions.filter(run=>!notStarted.has(run.id))};
  }
  // GitHub also reports a failure if it never gave a job a machine, for example because the included minutes are used up. Then
  // no test has run, and no worker can correct anything. Its own words are an annotation of the job.
  const idle=new Map();
  async function withoutMachine(state,head,root,actions){
    const found=[];
    // If the change touches the workflows, a job that never starts can be its fault. A worker looks at that.
    const own=()=>{try{return !!git(state.worktree,['diff','--name-only',state.reviewBase||state.base,head,'--','.github']);}catch{return false;}};
    for(const run of actions){
      if(run.status!=='completed'||run.conclusion!=='failure'||!Number.isSafeInteger(run.id))continue;
      const key=run.id+':'+run.attempt;
      if(!idle.has(key)){
        const rows=await list(root+'/actions/runs/'+run.id+'/jobs?filter=latest','jobs');
        const failed=rows.filter(job=>!['success','skipped','neutral'].includes(job.conclusion));
        const never=job=>(job.runner_id===0||job.runner_id===null)&&Array.isArray(job.steps)&&!job.steps.length&&job.conclusion==='failure';
        let value=null;
        if(failed.length&&failed.every(never)&&!own()){
          let reason='';
          try{reason=(await list(root+'/check-runs/'+failed[0].id+'/annotations')).map(row=>row.message).filter(text=>typeof text==='string').join(' ');}
          catch(error){if(error.githubRead&&error.status!==403&&error.status!==404)throw error;}
          // GitHub refuses these for a reason of the project. That is a failure like others.
          if(!/not allowed to deploy|protection rule|invalid|unexpected|not found|syntax/i.test(reason)) value={run:run.id,attempt:run.attempt,name:String(failed[0].name).slice(0,100),jobs:rows.filter(job=>job.conclusion!=='success').map(job=>job.id),
            reason:redact(reason.replace(/\s+/g,' ').trim()).slice(0,300)};
        }
        idle.set(key,value);
      }
      if(idle.get(key))found.push(idle.get(key));
    }
    return found;
  }
  async function checks(state,head,required,draft){
    const root=base(state),drafts=draftWorkflows(state);const status=await api('GET',root+'/commits/'+head+'/status');if(status.sha!==head)throw Error('Commit status returned another head');
    const statuses=await list(root+'/commits/'+head+'/statuses');
    let source='checks',checkRuns=[],actions,observations,skippedJobs=new Set(),draftRuns;
    try{checkRuns=await list(root+'/commits/'+head+'/check-runs?filter=latest','check_runs');}
    catch(error){
      if(error.status!==403||error.rateLimited)throw error;
      if(required.some(check=>check.appId && check.appId!==15368))
        throw Error(error.message+'. Actions fallback cannot verify bindings to apps other than GitHub Actions (app 15368)');
      source='actions';
    }
    try{
      const runs=await list(root+'/actions/runs?head_sha='+head,'workflow_runs');
      actions=latestActions(head,runs,source==='actions',required,drafts);
      // Without a run, a job of this list may never come. Checks that GitHub itself requires name no file, so they always stay.
      const silent=required.filter(check=>check.file&&!check.conditional&&!actions.some(run=>run.file===check.file&&run.event==='pull_request'));
      const off=silent.length?await switchedOff(root):new Set();
      required=required.filter(check=>!silent.includes(check)||!off.has(check.file));
      const files=[...new Set(silent.map(check=>check.file))].filter(file=>off.has(file)&&!state.github.switchedOff?.includes(file));
      if(files.length){
        state.github.switchedOff=[...state.github.switchedOff||[],...files];
        journal(state,'workflow-switched-off',{files,message:'Switched off on GitHub, so CX does not wait for its jobs'});
      }
      if(required.length||drafts.length){
        const fallback=source==='actions',result=await actionsJobs(root,head,actions,required,fallback,drafts),{started,notStarted}=result;
        ({jobs:observations,skippedJobs}=result);
        // The newest run for the pull request itself says what GitHub does with a draft.
        draftRuns=[...started,...notStarted].filter(run=>run.event==='pull_request'&&drafts.some(row=>row.file===run.file)).map(run=>({file:run.file,id:run.id,skipped:notStarted.includes(run)}));
        // For the result, only the newest run of a workflow counts that has started a job. It can have cancelled the others. A
        // discovered job needs the run for the pull request in any case.
        const each=run=>fallback||required.some(check=>check.file&&check.file===run.file);
        actions=started.filter(run=>each(run)||!started.some(other=>other.workflow===run.workflow&&other.id>run.id));
      }
    }catch(error){
      if(error.githubRead)throw error;
      if(source==='actions')throw Error('GitHub Checks API rejected (403), Actions fallback failed: '+error.message);
      throw error;
    }
    const latest=new Map();for(const row of checkRuns){if(row.head_sha!==head)throw Error('Check run returned another head');const key=row.name+'\0'+row.app?.id;const previous=latest.get(key);if(!previous||row.id>previous.id)latest.set(key,{id:row.id,name:row.name,appId:row.app?.id||null,status:row.status,conclusion:row.conclusion,updated:row.completed_at||row.started_at});}
    const latestStatuses=new Map();for(const row of statuses){if(!latestStatuses.has(row.context))latestStatuses.set(row.context,{id:row.id,name:row.context,state:row.state,updated:row.updated_at});}
    // Checks alone lack the workflow and trigger. Use the jobs endpoint
    // for discovered checks and keep Checks evidence for ordinary rules.
    // A check run of GitHub Actions has the ID of its job.
    observations=[...(observations||[]),...latest.values()].map(row=>row.conclusion==='skipped'&&skippedJobs.has(row.id)?{...row,notStarted:true}:row).sort((a,b)=>a.id-b.id);
    const commits=[...latestStatuses.values()].sort((a,b)=>a.id-b.id);
    const missing=unmet(required,observations,commits);
    const passed=actions.every(run=>run.status==='completed'&&run.conclusion==='success'),successful=missing.length===0&&passed;
    // Checks that nothing starts for now: GitHub skipped their workflow, or starts it only when a draft is marked ready. While it
    // is a draft, this lets CX mark it ready. Later, CX asks the owner. They have to pass before a merge in any case.
    const origin=check=>{
      if(check.file||check.appId&&check.appId!==15368||!check.appId&&latestStatuses.has(check.context))return;
      const open=observations.filter(row=>matchesCheck(check,row)&&(row.status!=='completed'||row.conclusion!=='success'));
      if(!open.every(row=>row.notStarted)||!open.length&&observations.some(row=>matchesCheck(check,row)))return;
      // A name that begins with an expression can be any name. That is enough to mark a draft ready, but not for a question.
      const row=drafts.find(({file,late,names,starts})=>(draftRuns.find(run=>run.file===file)?.skipped??late)&&
        (names.includes(check.context)||starts.some(start=>(start||draft)&&check.context.startsWith(start))));
      return row&&{context:check.context,file:row.file,reopens:row.reopens!==false,run:draftRuns.find(run=>run.file===row.file)?.id||0};
    };
    const origins=missing.length&&passed?missing.map(origin):[],asleep=origins.length&&origins.every(Boolean)?origins:null;
    const afterDraft=draft&&asleep?asleep.map(row=>row.context):null;
    const unstarted=successful?[]:await withoutMachine(state,head,root,actions);
    return {head,source,required,observations,statuses:commits,actions,successful,missing,...(draftRuns&&{draftRuns,lastRun:Math.max(0,...draftRuns.map(run=>run.id),...actions.map(run=>run.id))}),...(asleep&&{asleep}),...(afterDraft&&{afterDraft:[...new Set(afterDraft)]}),...(unstarted.length&&{unstarted}),generation:digest({source,required,observations,commits,actions})};
  }
  async function feedback(state,head){const reviews=new Map();const g=state.github,root=base(state);const sources=[];
    let bytes = 0;
    if(g.issue)sources.push(['issue',root+'/issues/'+g.issue+'/comments']);
    if(g.pr)sources.push(['comment',root+'/issues/'+g.pr+'/comments'],['review',root+'/pulls/'+g.pr+'/reviews'],['review-comment',root+'/pulls/'+g.pr+'/comments']);
    for(const [kind,url]of sources)for(const row of await list(url)){
      if(kind==='review'&&row.user?.login&&['APPROVED','CHANGES_REQUESTED','DISMISSED'].includes(row.state))
        reviews.set(row.user.login,row);
      if (!maintainerComment(row,g.writes,kind)) continue;
      const number = kind === 'issue' ? g.issue : g.pr;
      const link = feedbackLocation(g.repository, number, kind, row.id);
      const at = row.updated_at || row.submitted_at || row.created_at;
      const raw = String(row.body || '');
      // Hash the whole original version, even if an edit only changes the omitted suffix.
      const prefix = kind + ':' + row.id + ':';
      const key = prefix + digest([at,raw,row.state,row.commit_id]);
      // Reviews can revert to earlier text without a new submission time.
      // Only the latest observation of this item suppresses delivery.
      if (g.feedbackSeen.findLast(version => version.startsWith(prefix)) === key) continue;
      const content = {id:row.id,kind,at,author:row.user?.login,association:row.author_association,
        link,body:feedbackText(sanitizeFeedback(raw),link),state:row.state||null,commit:row.commit_id||null,
        path:row.path ? sanitizeFeedback(row.path) : null,line:row.line ?? row.original_line ?? null};
      bytes += Buffer.byteLength(JSON.stringify(content));
      if (bytes > 48 * 1024 || g.feedbackSeen.length >= 4096)
        throw Error('Feedback exceeds focused inbox limit; owner decision required');
      // enqueue may persist immediately. Make the delivery and revocation
      // visible in the very same snapshot, even across a consumer crash.
      if (state.preset) g.reviewerCursor ??= 0;
      appendFeedback(g,content);
      g.feedbackSeen.push(key);
      state.accepted=null;
      g.review=null;
      const deliveryId = key + ':' + g.feedbackSeen.length;
      enqueue(state,{source:'github',target:g.repository+'#'+number,event:kind,deliveryId,data:content});
      save(state);
    }
    const latest=[...reviews.values()];
    g.reviewStatus.approvals=latest.filter(row=>row.state==='APPROVED'&&row.commit_id===head).length;
    g.reviewStatus.changes=latest.filter(row=>row.state==='CHANGES_REQUESTED').length;
    return digest(g.feedbackSeen);
  }
  async function baseBranch(state) {
    const name = state.github.baseBranch;
    const branch = await api('GET',base(state)+'/branches/'+encodeURIComponent(name));
    if (branch?.name !== name || !fullSha(branch.commit?.sha))
      throw Error('Invalid GitHub base branch identity');
    return branch;
  }
  // Since when it is no draft, for which commit, and the last run before that
  function noteReady(state,head) {
    const g=state.github;
    if(draftWorkflows(state).length) g.ready={head,at:new Date(now()).toISOString(),seen:g.snapshot?.draft&&g.snapshot.checks?.lastRun||0};
  }
  async function reconcile(state){
    const g=initialize(state),push=g.writes.at(-1);
    let pr,head;
    // The pulls API can lag the ref immediately after our confirmed push.
    // Repeat only reads, rechecking both identities and the ref each time.
    for(let delay=500;;delay=Math.min(8000,delay*2)){
      pr=await findPR(state);head=await remote(state);
      if(!pr)break;
      if(closesOthers(state,(pr.title||'')+'\n'+(pr.body||'')))throw Error('PR contains automatic issue-closing references; remove them before CX merge');
      const matches=pr.head?.repo?.full_name===g.repository&&pr.head?.ref===g.branch&&pr.base?.ref===g.baseBranch;
      if(matches&&pr.head.sha===head)break;
      // Many repositories delete the branch together with the merge. The pull request still names its last commit.
      if(matches&&head===null&&pr.state==='closed'&&fullSha(pr.head.sha)){head=pr.head.sha;break;}
      const remaining=Date.parse(push?.confirmedAt)+60000-now();
      if(!matches||push?.kind!=='push'||push.outcome!=='confirmed'||!push.payload.before||
         push.payload.before!==pr.head.sha||push.payload.head!==head||g.expectedRemote!==head||
         !(remaining>0&&remaining<=60000))throw Error('PR and authorized branch identity/head disagree');
      await require('node:timers/promises').setTimeout(Math.min(delay,remaining),undefined,{signal});
    }
    const branch = pr?.state === 'open' && state.brief.actions.includes('merge')
      ? await baseBranch(state) : undefined;
    const required=await requirements(state,g.baseBranch,branch);const evidence=head?await checks(state,head,required,!!pr?.draft):null;
    const feedbackGeneration=await feedback(state,head);
    if(pr&&Buffer.byteLength(pr.body||'')>32768)throw Error('PR body exceeds focused metadata limit');
    const snapshot={head,title:pr?.title||null,body:pr?redact(pr.body||''):null,pr:g.pr,url:pr?.html_url||null,base:branch?.commit.sha||null,draft:pr?.draft??null,merged:!!pr?.merged,mergeCommit:pr?.merge_commit_sha||null,state:pr?.state||null,mergeable:pr?.mergeable_state||null,nodeId:pr?.node_id||null,checks:evidence,feedbackGeneration};
    if (snapshot.mergeable !== 'behind' || snapshot.base !== g.snapshot?.base || snapshot.head !== g.snapshot?.head)
      delete g.behindReads;
    if(pr?.draft) delete g.ready;
    else if(pr?.state==='open' && !g.ready) noteReady(state,head);  // The owner can mark it ready as well.
    // Older consumers persisted a wait for pull.base.sha to change.
    delete g.staleBase;
    const fingerprint=fingerprintOf(snapshot);
    if(g.snapshot&&g.fingerprint!==fingerprint){state.accepted=null;g.review=null;delete g.mergeRequest;g.snapshotSequence=(g.snapshotSequence||0)+1;enqueue(state,{source:'github',target:g.repository,event:'metadata',deliveryId:'metadata:'+g.snapshotSequence+':'+fingerprint,data:snapshot});}
    if(g.expectedRemote===undefined)g.expectedRemote=head;
    if(evidence&&evidence.generation!==g.snapshot?.checks?.generation)
      journal(state,'github-checks',{head,source:evidence.source,successful:evidence.successful});
    if(evidence&&!evidence.unstarted&&evidence.actions.some(run=>run.status==='completed')){delete g.noMachine;delete g.again;}  // The next shortage starts with short pauses again.
    g.snapshot=snapshot;g.fingerprint=fingerprint;save(state);return snapshot;
  }
  async function write(state,kind,payload,operation){if(signal?.aborted||shouldStop())throw Error('Workflow stopped before remote write');const g=state.github;if(g.intent)throw Error('Unresolved GitHub write intent; explicit recovery required');
    g.intent={id:randomUUID(),kind,payload,revision:state.revision,at:new Date().toISOString(),role:'coordinator',coordinator:state.coordinator};save(state);journal(state,'github-write-intent',g.intent);
    let result;
    writingState=state;try{result=await operation();}catch(error){
      if([400,401,403,404,409,422,429].includes(error.status)){
        const fallback = kind==='draft-pr' && !payload.ordinary && error.draftsUnavailable && !error.noCommits;
        if (fallback) g.draftsUnavailable = true;
        g.writes.push({...g.intent,outcome:'rejected',status:error.status});
        g.intent=null;
        save(state);
        journal(state,'github-write-rejected',{kind,status:error.status});
        if(fallback) return;
        if(kind==='draft-pr' && error.noCommits)
          throw new NoCommitsError('GitHub found no commits between the target and draft branches (422). Add an implementation commit before publishing again.');
        throw Object.assign(Error('GitHub '+kind+' rejected ('+error.status+'); owner decision required'),{retryAt:error.retryAt,notAllowed:!!error.notAllowed&&!error.rateLimited});}
      // A push can take minutes. Only from now on can its result still arrive.
      if(g.intent){g.intent.endedAt=new Date(now()).toISOString();save(state);}
      const detail = error instanceof GitHubError && error.code === 'ENOBUFS' ? error.message+'. ' : '';
      throw Error(detail+'GitHub '+kind+' outcome unknown; explicit reconciliation required, never replay');
    }finally{writingState=null;}
    if (payload.marker && validId(result?.id)) {
      g.intent.commentId = result.id;
      save(state);
    }
    if(await reconcileIntent(state)) return;
    // Async status can say merged before the PR supplies proof of the commit.
    const request=g.intent?.request;
    if(kind==='merge' && request && (['pending','enqueued'].includes(request.status) ||
        (request.uuid && request.status==='merged'))) return;
    throw Error('GitHub '+kind+' result unconfirmed; explicit recovery required');
  }
  const validId = id => Number.isSafeInteger(id) && id > 0;
  function commentMarker(state, kind, payload) {
    if (kind === 'issue-brief') return '<!-- cx-brief:' + state.id + ' -->';
    if (kind === 'dispatch-plan') return '<!-- cx-batch:' + state.id + ' -->';
    return '<!-- cx-review:' + state.id + ':' + payload.round + ':' + payload.head + ' -->';
  }
  async function currentAuthor() {
    const user = await api('GET', '/user');
    if (!validId(user?.id)) throw Error('Cannot identify GitHub comment author');
    return user.id;
  }
  async function postComment(state, kind, payload, url, body) {
    payload.marker = commentMarker(state, kind, payload);
    if (kind === 'review-comment') body += '\n\n' + payload.marker;
    if (!body.endsWith('\n' + payload.marker) || (kind === 'review-comment' && Buffer.byteLength(body) > 16384))
      throw Error('Invalid CX comment marker or size');
    payload.author = await currentAuthor();
    await write(state, kind, payload, () => api('POST', url + '/comments', {body}));
  }
  async function postDispatchPlan(state, issue, body) {
    const g = state.github, hash = digest(body);
    if (!state.authorizedAt || !state.plan.some(row => row.issue === issue) ||
        Buffer.byteLength(body) > 4096 || redact(body) !== body)
      throw Error('Invalid public dispatch plan');
    if (g.intent && !await reconcileIntent(state))
      throw Object.assign(Error('Unconfirmed dispatch plan comment, reconcile before continuing'), {unconfirmed:true});
    const previous = g.writes.find(w => w.payload.issue === issue);
    if (previous) {
      if (previous.outcome === 'confirmed' && previous.payload.hash === hash) return;
      throw Error('Dispatch plan changed or was rejected, owner decision required');
    }
    g.issue = issue;
    const url = base(state) + '/issues/' + issue;
    if ((await api('GET', url)).state !== 'open') throw Error('Issue no longer open');
    await postComment(state, 'dispatch-plan', {issue, hash}, url, body);
  }
  async function postBrief(state, body) {
    coordinator(state, 'coordinator');
    const g = state.github;
    if (!state.preset?.authored || !g.issue || !state.authorizedAt || state.preset.posted)
      throw Error('Issue brief posting requires an authorized preset');
    if (Buffer.byteLength(body) > 49152 || redact(body) !== body)
      throw Error('Public brief exceeds bounds or contains sensitive content');
    const hash = digest(body);
    if (g.writes.some(w => w.kind === 'issue-brief' && w.outcome === 'confirmed')) return;
    const url = base(state) + '/issues/' + g.issue;
    if ((await api('GET', url)).state !== 'open') throw Error('Issue no longer open');
    await postComment(state, 'issue-brief', {hash}, url, body);
  }
  async function publishRound(state, head) {
    coordinator(state, 'coordinator');
    if (!state.preset?.posted || !state.implemented || git(state.worktree,['rev-parse','HEAD']) !== head ||
        git(state.worktree,['status','--porcelain'])) throw Error('Round requires clean implementation HEAD');
    await publish(state, head);
    const snapshot = await reconcile(state);
    if (!snapshot.pr || snapshot.head !== head || snapshot.state !== 'open')
      throw Error('Round requires open PR at implementation HEAD');
    return snapshot;
  }
  async function postReview(state, {round, head, body}) {
    coordinator(state, 'coordinator');
    const g = state.github;
    // Bind retries to the original review as well as its public rendering.
    // The latest check tail can change between confirmation and recovery.
    const reviewHash = digest(body);
    if (!state.preset?.posted || !g.pr || round !== state.preset.rounds ||
        !body.startsWith('[CX reviewer] round ' + round + '\n')) throw Error('Invalid public review');
    // The words of a reviewer must never stop the workflow. Remove what could be a password, and what GitHub reads as an order.
    body = plainReferences(safeOutput(publicReview(safeOutput(body),state.lastFailures)));
    if (Buffer.byteLength(body) > 15000) body = Buffer.from(body).subarray(0,14900).toString().replace(/\ufffd$/,'') + '\n[Shortened. The whole review is in the workflow]';
    if (closingReferences(body)) throw Error('Unsafe public review');
    const hash = digest(body);
    const prior = g.writes.find(w => w.kind === 'review-comment' && w.payload.round === round && w.outcome === 'confirmed');
    if (prior) {
      if (prior.payload.reviewHash ? prior.payload.reviewHash !== reviewHash : prior.payload.hash !== hash)
        throw Error('Review round already posted with different content');
      return;
    }
    const pr = await findPR(state);
    if (pr?.head?.sha !== head || pr.state !== 'open') throw Error('PR changed before review');
    await postComment(state, 'review-comment', {round, head, hash, reviewHash}, base(state) + '/issues/' + g.pr, body);
  }
  async function reconcileIntent(state){const g=initialize(state),intent=g.intent;if(!intent)return true;let confirmed=false;
    if(['issue-brief','review-comment','dispatch-plan'].includes(intent.kind)){
      if (!validId(intent.commentId)) {
        const {kind, payload} = intent;
        const target = kind === 'review-comment' ? g.pr : payload.issue || g.issue;
        const author = payload.author ?? await currentAuthor();
        const expected = commentMarker(state, kind, payload);
        const legacyReview = kind === 'review-comment' && !payload.marker;
        // Older reviews identify the workflow via the containing PR.
        if (legacyReview && !(await findPR(state))?.body?.includes(marker(state))) return false;
        const comments = await list(base(state) + '/issues/' + target + '/comments');
        const matches = comments.filter(c => {
          const text = String(c.body || '').replaceAll('\r\n', '\n').trimEnd();
          if (legacyReview) return text.startsWith('[CX reviewer] round ' + payload.round + '\n' + payload.head + '\n');
          return text.endsWith('\n' + expected);
        });
        if (matches.length !== 1 || matches[0].user?.id !== author || !validId(matches[0].id)) return false;
        intent.commentId = matches[0].id;
      }
      confirmed = true;
    }
    else if(intent.kind==='push')confirmed=(await remote(state))===intent.payload.head;
    else if(intent.kind==='draft-pr'){const pr=await findPR(state);confirmed=!!pr&&(pr.body||'').includes(marker(state))&&pr.head?.sha===intent.payload.head;}
    else if(intent.kind==='remove-notice'){
      const pr=await findPR(state);
      confirmed=pr?.head?.sha===intent.payload.head && digest(normalizeBody(pr.body))===intent.payload.hash;
      // Advance only the expected body change. Reconciliation still detects
      // any changes to the head, title, checks, base or feedback.
      if(confirmed && g.fingerprint===intent.payload.before){
        g.snapshot.body=redact(pr.body);
        g.fingerprint=fingerprintOf(g.snapshot);
      }
    }
    else if(intent.kind==='ready'){const pr=await findPR(state);confirmed=!!pr&&!pr.draft&&pr.head?.sha===intent.payload.head;}
    else if(intent.kind==='merge'){const pr=await findPR(state);confirmed=!!pr&&pr.merged&&pr.head?.sha===intent.payload.head&&fullSha(pr.merge_commit_sha);
      if(confirmed){
        g.merge={head:intent.payload.head,commit:pr.merge_commit_sha,pr:g.pr};
        if(requestMerge?.parallel) requestMerge.generation++;
      }
      else if(intent.request?.uuid){const result=await api('GET',base(state)+'/pulls/'+g.pr+'/merge-async/'+encodeURIComponent(intent.request.uuid));
        if(result.details?.expected_head_sha&&result.details.expected_head_sha!==intent.payload.head)throw Error('Async merge belongs to another reviewed head');
        if(result.details?.bypass_rules===true)throw Error('Async merge unexpectedly bypasses rules');
        intent.request.status=result.status;save(state);
        if(result.status==='failed'){g.writes.push({...intent,outcome:'rejected'});g.intent=null;save(state);throw Error('GitHub rejected async merge; owner decision required');}
        if(!['pending','enqueued','merged'].includes(result.status))throw Error('Unknown async merge state');
      }
    }
    else if(intent.kind==='rerun')confirmed=!!intent.accepted||(await api('GET',base(state)+'/actions/runs/'+intent.payload.run)).run_attempt>intent.payload.attempt;
    else if(intent.kind==='close-issue'){const issue=await api('GET',base(state)+'/issues/'+g.issue);confirmed=issue.state==='closed';}
    if(!confirmed)return false;
    if(intent.kind==='push')g.expectedRemote=intent.payload.head;
    g.writes.push({...intent,outcome:'confirmed',confirmedAt:new Date(now()).toISOString()});
    // A batch writes one comment for each of its up to 500 issues.
    // Every round writes twice, and a batch writes one comment for each of its up to 500 issues.
    if(g.writes.length>2000)throw Error('Write audit capacity exhausted');g.intent=null;save(state);journal(state,'github-write-confirmed',{id:intent.id,kind:intent.kind});return true;
  }
  // Nobody saw the answer to a write. If GitHub still shows the state from before it, minutes later, it never arrived.
  // Then its result is known, and the workflow can go on. Anything else stays unresolved, and nothing is repeated.
  async function neverArrived(state,{after=120000}={}) {
    const g=state.github,intent=g?.intent;
    if(!intent || intent.request || intent.commentId) return false;
    // Without an end, CX itself was stopped during the write. A push takes 5 minutes at most.
    const ended=intent.endedAt?Date.parse(intent.endedAt):Date.parse(intent.at)+(intent.kind==='push'?300000:0);
    if(!(now()-ended>=after)) return false;
    const {kind,payload}=intent;let absent=false;
    if(kind==='push') absent=(await remote(state))===(payload.before??null);
    else if(kind==='draft-pr') absent=!g.pr && await findPR(state)===null && (await remote(state))===payload.head;
    else if(['ready','merge','remove-notice'].includes(kind)) {
      const pr=await findPR(state);
      absent=!!pr && pr.state==='open' && !pr.merged && pr.head?.sha===payload.head && (kind!=='ready' || pr.draft===true);
    }
    else if(kind==='rerun') { const run=await api('GET',base(state)+'/actions/runs/'+payload.run);absent=run.run_attempt===payload.attempt && run.status==='completed'; }
    else if(kind==='close-issue') absent=(await api('GET',base(state)+'/issues/'+g.issue)).state==='open';
    else if(['issue-brief','review-comment','dispatch-plan'].includes(kind) && payload.marker) {
      const expected=commentMarker(state,kind,payload);
      const comments=await list(base(state)+'/issues/'+(kind==='review-comment'?g.pr:payload.issue||g.issue)+'/comments');
      absent=!comments.some(c=>String(c.body||'').includes(expected));
    }
    if(!absent || g.intent!==intent) return false;
    g.writes.push({...intent,outcome:'rejected',status:'never arrived'});
    g.intent=null;save(state);
    journal(state,'github-write-absent',{id:intent.id,write:kind});
    return true;
  }
  // As soon as GitHub has machines again, somebody has to start these jobs once more. Nothing has run, so nothing runs twice.
  async function runAgain(state) {
    const g=state.github,snapshot=g?.snapshot,rows=snapshot?.checks?.unstarted;
    if(!rows || g.intent || !state.preset || !state.brief.actions.includes('merge')) return;
    // A new commit has a run of its own, but the pause goes on. Otherwise it would start from the beginning each time.
    if(g.again?.head!==snapshot.head) { g.again={...(g.again?.refused!=='over'&&g.again),head:snapshot.head,count:g.again?.refused==='over'?0:g.again?.count||0,at:Math.max(g.again?.at||0,now()+AGAIN[0])};save(state); }
    const again=g.again;
    if(!again.refused && again.count>=AGAIN_MOST) { again.refused='over';save(state); }
    if(again.refused || now()<again.at) return;
    again.count++;
    again.at=now()+AGAIN[Math.min(again.count,AGAIN.length-1)];
    for(const row of rows) try {
      await write(state,'rerun',{run:row.run,attempt:row.attempt,head:snapshot.head},async()=>{
        await api('POST',base(state)+'/actions/runs/'+row.run+'/rerun-failed-jobs',{});
        g.intent.accepted=true;
      });
    } catch(error) {
      const last=g.writes.at(-1);
      if(g.intent || last?.kind!=='rerun' || last.outcome!=='rejected') throw error;
      if(error.notAllowed) again.refused='token';
      else if(error.retryAt) again.at=Math.max(again.at,error.retryAt);
      save(state);
      break;
    }
  }
  // Only for the owner, who may not hear of it otherwise. It decides nothing, so a failed look does not matter.
  async function lookForMachines(state,head) {
    const g=state.github;
    impatient=true;  // Nothing waits for this.
    try {
      const root=base(state),runs=latestActions(head,await list(root+'/actions/runs?head_sha='+head,'workflow_runs'),false,g.snapshot?.checks?.required||[]);
      const found=await withoutMachine(state,head,root,runs);
      if(found.length) g.noMachine={head,names:found.map(row=>row.name),reason:found.find(row=>row.reason)?.reason||''};
      else if(runs.some(run=>run.status==='completed')) delete g.noMachine;
      save(state);
    } catch(error) { if(signal?.aborted||shouldStop()) throw error; }
    finally { impatient=false; }
  }
  async function requireUnpublishedCommit(state,head) {
    if (state.preset) throw new NoCommitsError('Publication requires a commit beyond the accepted base. What should CX implement?');
    const tip = (await baseBranch(state)).commit.sha;
    if (tip !== head) {
      // A shallow boundary can hide the path from the live tip to HEAD.
      let count;
      try {
        if (git(state.worktree,['rev-parse','--is-shallow-repository']) === 'false')
          count = git(state.worktree,['--no-replace-objects','rev-list','--count',tip+'..'+head]);
      } catch { /* Missing commits and incomplete history both block publication. */ }
      if (!/^\d+$/.test(count))
        throw new NoCommitsError('Cannot verify publication against the live base branch. Ensure its tip and complete history are available locally.');
      if (count !== '0') return;
    }
    throw new NoCommitsError('The live base branch already contains the reviewed HEAD.');
  }
  async function publish(state,head){const g=state.github;const actual=await remote(state);
    // A push of CX that seemed to be lost has arrived after all.
    if(actual&&actual!==g.expectedRemote&&g.writes.some(row=>row.kind==='push'&&row.status==='never arrived'&&row.payload.head===actual)){g.expectedRemote=actual;save(state);}
    if(actual!==g.expectedRemote)throw Error('Remote branch advanced outside this workflow; owner reconciliation required');
    const createDraft = !g.pr && state.brief.actions.includes('draft-pr');
    if (actual !== head || createDraft) {
      if (head === state.base) await requireUnpublishedCommit(state,head);
      git(state.worktree,['merge-base','--is-ancestor',state.base,head]);
    }
    if(actual!==head){requireAction(state,'push');if(actual)git(state.worktree,['merge-base','--is-ancestor',actual,head]);
      const {url,options}=githubTransport(args=>git(state.worktree,args),g.repository);
      await write(state,'push',{head,before:actual},()=>execute(['git','-C',state.worktree,...options,'push','--porcelain',url,head+':refs/heads/'+g.branch],{signal,workflowId:state.id,onSpawn:pid=>{g.intent.pid=pid;save(state);}}).then(r=>{if(r.code)throw Error('Push failed');}));g.expectedRemote=head;save(state);
    }
    if(createDraft){requireAction(state,'draft-pr');const body=state.brief.github.body+'\n\n'+marker(state)+'\nCoordinator: '+state.coordinator+'; brief revision '+state.revision+'.';
      const create = options => api('POST',base(state)+'/pulls',{
        title:state.brief.github.title,head:g.branch,base:g.baseBranch,...options});
      if (!g.draftsUnavailable)
        await write(state,'draft-pr',{head},()=>create({body,draft:true}));
      // Only a definitive plan rejection can open a second, independent
      // write intent. Unknown outcomes stay with the original intent.
      if (g.draftsUnavailable)
        await write(state,'draft-pr',{head,ordinary:true},()=>create({
          body:workNotice+'\n\n'+body}));
    }
  }
  async function advance(state,decision,{role='implementer',localAccept}={}){
    coordinator(state,role);if(!fullSha(decision.head)||decision.head!==git(state.worktree,['rev-parse','HEAD']))throw Error('Coordinator reviewed another head');
    const before=state.github?.fingerprint;await reconcile(state);const g=state.github;
    if(g.snapshot.state==='closed'&&!g.snapshot.merged)throw Error('PR closed without merge; owner decision required');
    if(state.pending.length||before&&before!==g.fingerprint){state.status='ready';state.next='review';return false;}
    // Local acceptance is recorded before publishing, and is invalidated by new remote evidence.
    localAccept(state,decision,decision.head);waitFor(state,'Publishing reviewed head');save(state);
    await publish(state,decision.head);await reconcile(state);
    if (state.preset?.plan.stopAt === 'draft-pr') {
      if (!g.pr || (!g.snapshot.draft && !g.draftsUnavailable) || g.snapshot.head !== decision.head)
        throw Error('Expected a confirmed draft PR at the approved head');
      state.status = 'completed';
      save(state);
      return true;
    }
    // GitHub starts the missing checks only after this. They have to pass before the next review can lead to a merge.
    const readyFirst=state.brief.actions.includes('merge')&&!!g.snapshot.checks?.afterDraft;
    if(g.snapshot.head!==decision.head||state.pending.length||!g.snapshot.checks?.successful&&!readyFirst){if(g.snapshot.head===decision.head&&askForCheck(state))return false;waitFor(state,pendingRequirements(state)||'Fresh review of published head');state.accepted=null;state.next='review';save(state);return false;}
    if(before!==g.fingerprint){state.accepted=null;state.next='review';save(state);return false;}
    if(g.draftsUnavailable && normalizeBody(g.snapshot.body).startsWith(workNotice+'\n\n') &&
        g.writes.some(w=>w.kind==='draft-pr' && w.payload.ordinary && w.outcome==='confirmed')){
      requireAction(state,'draft-pr');
      // Read the unredacted body for the edit, never store it in the intent.
      const pr=await findPR(state);
      if(pr.head?.sha!==decision.head || pr.state!=='open' || redact(pr.body)!==g.snapshot.body ||
          !pr.body.includes(marker(state)))throw Error('Fallback PR changed before notice removal. Reconcile the PR.');
      const body=normalizeBody(pr.body).slice(workNotice.length+2);
      await write(state,'remove-notice',{head:decision.head,hash:digest(body),before:g.fingerprint},
        ()=>api('PATCH',base(state)+'/pulls/'+g.pr,{body}));
      await reconcile(state);
      if(state.pending.length || !g.snapshot.checks?.successful){
        state.accepted=null;state.status='ready';state.next='review';save(state);return false;
      }
    }
    if(state.brief.actions.includes('merge') && closesIssue(state) && decision.completeIssue!==true){
      state.accepted=null;state.status='blocked';state.error=incomplete(state,decision.summary);save(state);return false;
    }
    g.review={head:decision.head,revision:state.revision,coordinator:state.coordinator,fingerprint:g.fingerprint,contentHash:digest([g.snapshot.title,g.snapshot.body]),checkGeneration:g.snapshot.checks.generation,required:g.snapshot.checks.required,feedbackGeneration:g.snapshot.feedbackGeneration,completeIssue:decision.completeIssue===true,at:new Date().toISOString()};state.accepted={...state.accepted,github:g.review};save(state);
    if(!state.brief.actions.includes('merge')){state.status='completed';save(state);return true;}
    if(g.snapshot.draft){
      await write(state,'ready',{head:decision.head},()=>api('POST','graphql',{query:'mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id}){pullRequest{id isDraft}}}',variables:{id:g.snapshot.nodeId}}));
      noteReady(state,decision.head);
      // Readiness can enqueue work after the mutation returns. Give those
      // events a refresh cycle before considering a conditional run absent.
      if(readyFirst){
        state.accepted=g.review=null;state.next='review';
        waitFor(state,'Checks that start now that the PR is ready: '+g.snapshot.checks.afterDraft.join(', '));
        save(state);
        return false;
      }
      if(g.snapshot.checks.required.some(check=>check.conditional)||draftWorkflows(state).some(row=>row.ready)){
        waitFor(state,'Recheck conditional jobs after marking the PR ready');
        save(state);
        return false;
      }
    }
    return finish(state,{role});
  }
  // Some checks never start by themselves. CX would wait for them for ever, so the owner hears what to do on GitHub.
  function askForCheck(state) {
    const g=state.github,{draft,head,checks}=g.snapshot||{};
    // The owner has answered. GitHub can need a while to start the check, so the time counts from now on.
    if(g.ready?.asked) g.ready={head,at:new Date(now()).toISOString(),seen:g.ready.seen};
    const {ready}=g;
    if(!checks?.asleep || state.pending.length || g.intent || g.merge || (draft?state.brief.actions.includes('merge'):!ready)) return false;
    const over=!draft && now()-Date.parse(ready.at)>=ASK_AFTER;
    const kinds=checks.asleep.map(({run})=>draft?'draft':run>ready.seen?'again':run?over&&'skipped':(over||ready.head!==head)&&'late');
    if(!kinds.every(Boolean)) return false;  // It can still come.
    const rows=checks.asleep.filter((row,i)=>kinds[i]===kinds[0]),list=key=>[...new Set(rows.map(row=>row[key]))].join(', '),files=list('file'),pr='pull request #'+g.pr;
    state.accepted=g.review=null;
    delete g.mergeRequest;
    if(['skipped','late'].includes(kinds[0])) g.ready={...ready,seen:checks.lastRun||0,asked:true};
    state.status='blocked';state.next='review';
    state.error='GitHub does not run the required check '+list('context')+'. '+{  // The queue knows these words.
      draft:'It does not start while '+pr+' is a draft, and CX does not mark it ready, because this issue stops before the merge. Mark it ready on GitHub and then answer here, or cancel this issue if the draft is enough.',
      again:'It was skipped again, although '+pr+' is no draft any more. A condition (if:) in '+files+' keeps it from running. Change the condition, or do not require this check on GitHub, or merge the pull request yourself. Then answer here.',
      skipped:'It was skipped while '+pr+' was a draft, and nothing has started it since. '+(rows.every(row=>row.reopens)?'Close the pull request on GitHub and open it again. Then answer here. With ready_for_review in the types of '+files+', GitHub starts it by itself.':
        'It does not start either when a pull request is opened again. Add ready_for_review and reopened to the types of '+files+' in the default branch. Then close the pull request on GitHub, open it again, and answer here.'),
      late:'In '+files+', it starts only when a draft is marked ready, and not for a new commit. Convert '+pr+' to a draft on GitHub and mark it ready again. Then answer here. With synchronize in the types of this file, GitHub starts it by itself.'
    }[kinds[0]];
    save(state);return true;
  }
  // Files of workflows that start when a draft is marked ready, and whose run has not appeared yet.
  async function lateWorkflows(state) {
    const g=state.github,{head,checks:{draftRuns=[]}}=g.snapshot,{ready}=g;
    if(ready?.head!==head || now()-Date.parse(ready.at)>=READY_WAIT) return [];
    const files=draftWorkflows(state).filter(row=>row.ready&&!draftRuns.some(run=>run.file===row.file&&run.id>ready.seen)).map(row=>row.file);
    if(!files.length) return files;
    const off=await switchedOff(base(state));
    return files.filter(file=>!off.has(file));
  }
  async function completeMerge(state,review,resumed=false) {
    const g=state.github,open=openAfterMerge(g.snapshot,review);
    // Only an explicit `resume` takes other checks than the review had, and only if all of them have passed in the end.
    const same=resumed && !open.length ? sameButChecks : matchesReview;
    // Confirmation is durable even if a subsequent PR read still says open.
    const exact=review.revision===state.revision && review.head===git(state.worktree,['rev-parse','HEAD']), unchanged=exact && same(state,review,g.snapshot);
    if(unchanged) state.pending=state.pending.filter(({event})=>
      event.event!=='metadata' || !same(state,review,event.data));
    const reviewable=!!state.preset && closesIssue(state) && !state.cancelRequested;
    if(!unchanged || state.pending.length) {
      // New comments or checks: somebody looks at them before the issue is closed.
      if(reviewable && !g.completion) {
        g.completion={reason:'New comments, checks or a new brief arrived with the merge'};
        state.accepted=null;state.status='ready';state.next='review';save(state);return false;
      }
      const onlyChecks=exact && [g.snapshot,...state.pending.map(({event})=>event.event==='metadata'?event.data:null)].every(data=>sameButChecks(state,review,data));
      state.status='blocked';
      state.error=mergeBlocked+'. '+(!onlyChecks?'Not only checks have changed, but a comment, the title, the text, the commit or the brief.':
        open.length?'These have not passed: '+open.slice(0,8).join(', ')+'. Resume this workflow when they have.':'All checks have passed in the end. Resume this workflow to finish it.')+
        ' Otherwise look at pull request #'+g.pr+' yourself, '+(closesIssue(state)?'close issue #'+g.issue+' on GitHub if it is complete, ':'')+'and cancel this workflow.';
      save(state);return false;
    }
    if(reviewable && !review.completeIssue) {
      g.completion ||= {reason:'The review before the merge did not confirm the whole issue'};
      state.accepted=null;state.status='ready';state.next='review';save(state);return false;
    }
    g.review=review;
    state.accepted={head:review.head,revision:review.revision,coordinator:review.coordinator,github:review};
    await closeIssue(state,review);
    delete state.error;
    state.status=state.cancelRequested?'cancelled':'completed';save(state);return true;
  }
  async function resumeClosure(state) {
    const review=closureReview(state);
    if(!review) throw Error('Missing confirmed merge review');
    requireAction(state,'merge');
    await reconcile(state);
    await completeMerge(state,review,true);
  }
  // A new review has looked at the merged pull request. The merge and its own review stay as they were.
  async function confirmCompletion(state,decision) {
    coordinator(state,'coordinator');
    const g=state.github,head=git(state.worktree,['rev-parse','HEAD']);
    if(!unconfirmedMerge(state) || decision.head!==head || decision.completeIssue!==true) throw Error('Missing confirmed merge review');
    g.completion={...g.completion,confirmed:true,head,revision:state.revision,coordinator:state.coordinator,at:new Date().toISOString()};
    delete g.completion.asked;
    state.accepted={head,revision:state.revision,coordinator:state.coordinator,at:g.completion.at};
    save(state);
    await closeIssue(state,{head:g.merge.head,completeIssue:true});
    delete state.error;
    state.status='completed';save(state);
  }
  // Somebody has merged or closed the pull request on GitHub. Both are decisions of a person, so CX goes on from there.
  function settledOutside(state) {
    const g=state.github,seen=g?.snapshot;
    if(!g?.pr || g.intent || g.merge || seen?.state!=='closed' || state.cancelRequested) return false;
    if(seen.merged && (!fullSha(seen.mergeCommit) || !fullSha(seen.head))) return false;
    state.pending=state.pending.filter(({event})=>event.event!=='metadata');
    state.accepted=g.review=null;state.dispatch=null;state.next='review';
    delete g.mergeRequest;
    if(!seen.merged) {
      state.status='blocked';
      state.error='Pull request #'+g.pr+' was closed on GitHub without a merge. To go on with it, open it again there and then answer this question. To give it up, cancel this issue.';
    } else {
      g.merge={head:seen.head,commit:seen.mergeCommit,pr:g.pr,outside:true};
      journal(state,'merged-outside',{pr:g.pr,commit:seen.mergeCommit});
      state.status=closesIssue(state)?'ready':'completed';
      if(closesIssue(state)) g.completion={reason:'Somebody merged the pull request on GitHub, before or without the last review of CX'};
    }
    save(state);
    return true;
  }
  // The issue can be closed already, by the owner or by a keyword in the pull request.
  async function closedAlready(state) {
    if((await api('GET',base(state)+'/issues/'+state.github.issue)).state!=='closed') return false;
    delete state.error;state.status='completed';save(state);return true;
  }
  // The merge is confirmed, but the workflow ended before it could close the issue. There is no open
  // pull request any more, so a new round is impossible and not needed.
  async function finishMerged(state) {
    const g=state.github,write=lastMerge(state),review=write?.payload?.review;
    if(g?.completion?.confirmed && !g.intent) {  // Only closing the issue is left.
      await closeIssue(state,{head:g.merge.head,completeIssue:true});
      delete state.error;state.status='completed';save(state);return true;
    }
    if(!fullSha(g?.merge?.commit)||g.merge.pr!==g.pr||g.intent||!review||review.head!==g.merge.head||write.payload.head!==review.head) return false;
    if(unconfirmedMerge(state)) return false;
    requireAction(state,'merge');
    await reconcile(state);
    return completeMerge(state,review);
  }
  async function finish(state,{role='implementer',authority}={}){
    coordinator(state,role);requireAction(state,'merge');const g=state.github,review=g.review||g.intent?.payload?.review;if(g.intent){if(g.intent.kind!=='merge')throw Error('Unreconciled GitHub write blocks merge');if(!await reconcileIntent(state)){await reconcile(state);waitFor(state,'GitHub asynchronous merge confirmation');save(state);return false;}}if(!review)return false;
    await reconcile(state);
    if(g.merge?.head===review.head) return completeMerge(state,review);
    if(!g.review||state.pending.length||review.revision!==state.revision||review.coordinator!==state.coordinator||review.head!==g.snapshot.head||review.head!==git(state.worktree,['rev-parse','HEAD'])||review.fingerprint!==g.fingerprint||!g.snapshot.checks?.successful){state.accepted=null;state.status='ready';state.next='review';save(state);return false;}
    // A review that an older CX has saved without a clear yes. Ask again before anything is merged.
    if(closesIssue(state) && !review.completeIssue && !g.snapshot.merged){
      state.accepted=g.review=null;delete g.mergeRequest;state.status='ready';state.next='review';save(state);return false;
    }
    if(git(state.worktree,['status','--porcelain']))throw Error('Merge requires a clean reviewed worktree');
    if(g.snapshot.merged){await closeIssue(state,review);state.status='completed';save(state);return true;}
    if(g.queueRequired) {  // The queue decides when it merges, so CX cannot wait here with a review of one exact state.
      state.accepted=null;state.status='blocked';
      state.error='This repository has a merge queue, which CX does not use. Pull request #'+g.pr+' is reviewed and its checks have passed. Add it to the queue on GitHub, and answer here after it was merged. CX goes on from there.';
      save(state);return false;
    }
    const {mergeable,draft}=g.snapshot;
    if(g.snapshot.state!=='open')throw Error('Expected an open PR for merge');
    if(draft || mergeable!=='clean'){
      delete g.mergeRequest;
      if(!draft && !['unknown',null,'behind','dirty','blocked','unstable'].includes(mergeable))
        throw Error('Unsupported GitHub mergeable_state: '+String(mergeable).slice(0,80));
      if (mergeable==='behind' && !draft) g.behindReads=(g.behindReads||0)+1;
      const reason=draft?'PR is still a draft':pendingRequirements(state)||({
        dirty:'Resolve PR merge conflicts',
        behind:'GitHub reports behind. Verify base ancestry and refresh mergeability'
      }[mergeable]||'GitHub is calculating PR mergeability');
      waitFor(state,reason);
      save(state);
      return false;
    }
    const late=await lateWorkflows(state);
    if(late.length){
      delete g.mergeRequest;
      waitFor(state,'Jobs that start now that the PR is ready: '+late.join(', '));
      save(state);
      return false;
    }
    if(closesOthers(state,git(state.worktree,['log','--format=%B',(state.reviewBase||state.base)+'..'+review.head]))) {
      state.accepted=null;state.status='blocked';
      state.error='A commit message of this pull request closes another issue on GitHub, for example with "Fixes #12". CX does not merge that. Merge pull request #'+g.pr+' on GitHub if this is right, and then answer here. CX goes on from there.';
      save(state);return false;
    }
    const method=state.brief.github.mergeMethod||'merge';
    if (state.batchId) {
      if (method !== 'merge') throw Error('Batch workflows require regular merges');
      if (authority !== grant) {
        if (!requestMerge) throw Error('Resume the batch scheduler to merge this workflow');
        const request = g.mergeRequest = {head:review.head, revision:state.revision,
          fingerprint:review.fingerprint, pr:g.pr, at:g.mergeRequest?.at || new Date().toISOString()};
        waitFor(state,'Batch scheduler merge lease');
        save(state);
        // Re-enter all exact-head gates under the scheduler's repository lease.
        return requestMerge(state, async () => {
          if (request !== g.mergeRequest || review !== g.review)
            throw Error('Batch review changed while waiting for merge');
          return finish(state, {role, authority:grant});
        }, signal);
      }
      const repository = await api('GET', base(state));
      if (repository.default_branch !== g.baseBranch) throw Error('Default branch changed');
    }
    // The open PR's base SHA can remain fixed indefinitely. Check the live
    // ref again after acquiring the scheduler lease and validating evidence.
    const tip = (await baseBranch(state)).commit.sha;
    if (tip !== g.snapshot.base) {
      g.snapshot.base = tip;
      state.accepted = g.review = null;
      delete g.mergeRequest;
      state.status = 'ready';
      state.next = 'review';
      save(state);
      return false;
    }
    git(state.worktree,['merge-base','--is-ancestor',tip,review.head]);
    if (state.pending.length || g.review !== review) {
      state.status='ready';state.next='review';save(state);return false;
    }
    const payload={sha:review.head,merge_method:method,merge_action:'direct_merge',bypass_rules:false};
    if(method!=='rebase'){
      const title=g.snapshot.title;
      if(typeof title!=='string'||!title.trim())throw Error('Merge requires a PR title');
      payload.commit_title=method==='squash'?`${title} (#${g.pr})`:`Merge pull request #${g.pr}: ${title}`;
      payload.commit_message=`Reviewed head ${review.head}; CX workflow ${state.id}.`;
    }
    await write(state,'merge',{head:review.head,review},async()=>{
      const result=await api('PUT',base(state)+'/pulls/'+g.pr+'/merge-async',payload);
      const uuid=result.details?.uuid;if(uuid&&!/^[a-f0-9-]{36}$/i.test(uuid))throw Error('Invalid async merge identity');
      g.intent.request={uuid:uuid||null,status:result.status};save(state);
    });
    if(g.intent){waitFor(state,'GitHub asynchronous merge confirmation');save(state);return false;}
    return finish(state,{role}); // Confirmed direct merges also re-fetch feedback/checks before closure.
  }
  async function closeIssue(state,review){if(state.cancelRequested)return;const g=state.github;if(!state.brief.actions.includes('close-issue'))return;
    if(!state.brief.github.completeIssue||!g.issue||!review.completeIssue||g.merge?.head!==review.head)throw Error('Full issue completion is not established; issue remains open');
    const issue=await api('GET',base(state)+'/issues/'+g.issue);if(issue.state==='closed')return;
    await write(state,'close-issue',{issue:g.issue,head:review.head},()=>api('PATCH',base(state)+'/issues/'+g.issue,{state:'closed'}));
  }
  return {initialize,switchedOff,feedback,resumeClosure,finishMerged,askForCheck,confirmCompletion,settledOutside,closedAlready,neverArrived,runAgain,lookForMachines,postDispatchPlan,postBrief,publishRound,postReview,reconcile,reconcileIntent,advance,finish,api,list,requirements};
}
module.exports={failedChecks,publicReason,ghReason,retryTime,NO_LOGIN,hasLogin,anonymous,anonymousError,closesIssue,unconfirmedMerge,incomplete,closesOthers,maintainerComment,feedbackText,feedbackLocation,matchesCheck,githubTransport,closureReview,waitFor,pendingRequirements,closingReferences,validateGitHub,createBackend,ghTransport,parseResponse,GitHubError,NoCommitsError,temporary};
