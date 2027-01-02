import workflowSessions from './cx-workflow-sessions.cjs';
// History-only operations for the host menu; no account credentials are mounted.
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';
import {createInterface} from 'node:readline';
import {DatabaseSync} from 'node:sqlite';
import {createZstdDecompress} from 'node:zlib';
import {historyClient, listParams} from './cx-codex-resume.mjs';
import {removeSession,signalChange,pendingClaudeRemovals,cleanupClaudeRemovals} from './cx-sessions.mjs';

export const validId = id => /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id);
export const clean = value => String(value ?? '').replace(/[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, ' ').slice(0, 240);
function safe(file) {
  try { const s=fs.lstatSync(file); if(s.isSymbolicLink())throw Error('Refusing symlinked menu storage.');return s; }
  catch(e){if(e.code==='ENOENT')return null;throw e;}
}
function names(root,id,directory='cx-names') {
  const dir=path.join(root,directory);safe(dir);
  const file=path.join(dir,id.toLowerCase()+'.json');safe(file);return {dir,file};
}
function name(root,row) {
  const {file}=names(root,row.id);
  const explicit=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')).name:null;
  return clean(explicit || row.name || `Untitled Session [${row.id.slice(0,8)}]`);
}
// Only repair paths written by the old menu. Native paths and other stale
// rows may refer to a different history store and must remain untouched.
const oldMenuPath = /^\/tmp\/cx-menu-[a-zA-Z0-9]+\/codex\/((?:sessions|archived_sessions)\/.+)$/;
const rolloutName = /^rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-([0-9a-f-]{36})(?:_[0-9a-f-]{36})?\.jsonl(?:\.zst)?$/i;

const rolloutMatches = async (root, relative, id) => !!await rolloutStart(root, relative, id);
// The first record of exactly this conversation, or false. It also reads compressed files.
async function rolloutStart(root, relative, id, limit = 65536) {
  const parts = relative.split('/');
  if (parts.some(part => !part || part === '.' || part === '..')) return false;
  if (parts.at(-1).match(rolloutName)?.[1].toLowerCase() !== id.toLowerCase()) return false;
  let file = root;
  for (const [index, part] of parts.entries()) {
    file = path.join(file, part);
    const stat = fs.lstatSync(file,{throwIfNoEntry:false});
    if (index === parts.length-1 ? !stat?.isFile() : !stat?.isDirectory()) return false;
  }
  const source = fs.createReadStream(file, {flags:fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW, highWaterMark:8192});
  const decoded = file.endsWith('.zst') ? createZstdDecompress() : source;
  if (decoded !== source) {
    source.on('error', error => decoded.destroy(error));
    source.pipe(decoded);
  }
  try {
    let header = '';
    for await (const chunk of decoded.setEncoding('utf8')) {
      const end = chunk.indexOf('\n');
      header += end < 0 ? chunk : chunk.slice(0,end);
      if (header.length > limit) return false;
      if (end >= 0) break;
    }
    const record = JSON.parse(header);
    return record?.type === 'session_meta' && typeof record.payload?.id === 'string'
      && record.payload.id.toLowerCase() === id.toLowerCase() && record.payload;
  } catch (error) {
    // Node reports invalid frames as ZSTD_error_* and incomplete input as
    // Z_BUF_ERROR. Skip unverifiable headers while surfacing unrelated errors.
    const invalidFrame = decoded !== source &&
      (error.code === 'Z_BUF_ERROR' || error.code?.startsWith('ZSTD_error_'));
    if (error instanceof SyntaxError || ['ENOENT','ELOOP'].includes(error.code) || invalidFrame) return false;
    throw error;
  } finally {
    source.destroy();
    decoded.destroy();
  }
}

// Where conversations without a terminal began, by their IDs. The Discord bot recognizes the workers of a workflow by that.
// It reads plain files itself, and has nothing for compressed ones. Two files for one ID prove nothing.
// Opening thousands of files takes seconds, so what was read stays valid as long as the size and time of a file are the same.
export async function compressedStarts(root) {
  const starts = {}, seen = new Set(), known = {}, cache = path.join(root, 'cx-compressed-starts.json');
  let before = {};
  try { if (fs.lstatSync(cache).isFile()) before = JSON.parse(fs.readFileSync(cache, 'utf8')) ?? {}; } catch {}
  let changed = false;
  for (const directory of ['sessions', 'archived_sessions']) {
    if (!safe(path.join(root, directory))?.isDirectory()) continue;
    for (const name of fs.readdirSync(path.join(root, directory), {recursive:true})) {
      const id = name.endsWith('.zst') && path.basename(name).match(rolloutName)?.[1].toLowerCase();
      if (!id || fs.existsSync(path.join(root, directory, name.slice(0,-4)))) continue;
      if (seen.has(id)) { delete starts[id]; continue; }
      seen.add(id);
      const relative = path.join(directory, name), stat = fs.lstatSync(path.join(root, relative), {throwIfNoEntry:false});
      if (!stat?.isFile()) continue;
      const mark = stat.size + ' ' + stat.mtimeMs;
      let entry = before[relative];
      if (entry?.[0] !== mark || entry[1] !== null && typeof entry[1] !== 'string') {
        let start;
        try { start = await rolloutStart(root, relative, id, 4*1024*1024); } catch { continue; }  // Perhaps readable next time
        entry = [mark, start && typeof start.cwd === 'string' && start.cwd.length <= 4096 && (start.source === 'exec' || start.source?.subagent) ? start.cwd : null];
        changed = true;
      }
      known[relative] = entry;
      if (entry[1] !== null) starts[id] = entry[1];
    }
  }
  if (changed || Object.keys(before).length !== Object.keys(known).length) {
    const temporary = path.join(root, '.cx-compressed-starts.' + randomUUID());
    try { fs.writeFileSync(temporary, JSON.stringify(known), {flag:'wx', mode:0o600}); fs.renameSync(temporary, cache); }
    catch {}  // Only the next listing takes longer.
    finally { fs.rmSync(temporary, {force:true}); }
  }
  return starts;
}

export async function repairMenuPaths(root, home) {
  const state = path.join(root,'sqlite');
  if (!safe(state)?.isDirectory()) return;
  const files = fs.readdirSync(state).filter(name => /^state_\d+\.sqlite$/.test(name));
  if (files.length !== 1) return; // Let native Codex choose or migrate its database.
  const file = path.join(state,files[0]);
  if (!safe(file)?.isFile()) return;
  for (const suffix of ['-wal','-shm','-journal']) safe(file+suffix);
  const db = new DatabaseSync(file, {timeout:2000});
  try {
    const columns = db.prepare('PRAGMA table_info(threads)').all();
    if (!['id','rollout_path'].every(name=>columns.some(col=>col.name===name))) return;
    const stale = db.prepare("SELECT id, rollout_path FROM threads WHERE rollout_path GLOB '/tmp/cx-menu-*/codex/*'").all();
    const update = db.prepare('UPDATE threads SET rollout_path=? WHERE id=? AND rollout_path=?');
    for (const row of stale) {
      const relative = row.rollout_path.match(oldMenuPath)?.[1];
      if (!relative || !validId(row.id) || fs.existsSync(row.rollout_path)) continue;
      if (await rolloutMatches(root,relative,row.id)) {
        // Compare the old value to avoid overwriting a concurrent native update.
        update.run(path.join(home,relative),row.id,row.rollout_path);
      }
    }
  } finally { db.close(); }
}

export async function codexClient(root, home, createClient=historyClient) {
  root=path.resolve(root);home=path.resolve(home);
  if (!safe(root)?.isDirectory()) throw Error('Expected managed Codex history directory.');
  safe(home);fs.mkdirSync(home,{recursive:true,mode:0o700});
  for(const item of ['sessions','archived_sessions','thread-writer-locks','session_index.jsonl','history.jsonl']) {
    const target=path.join(root,item), link=path.join(home,item);
    safe(target);
    try {fs.symlinkSync(target,link);}
    catch(error) {
      if(error.code!=='EEXIST'||!fs.lstatSync(link).isSymbolicLink()||fs.readlinkSync(link)!==target)throw error;
    }
  }
  await repairMenuPaths(root,home);
  const client=createClient({config:[]},{env:{...process.env,HOME:home,CODEX_HOME:home,CODEX_SQLITE_HOME:path.join(root,'sqlite')}});
  try {await client.rpc('initialize',{clientInfo:{name:'cx-session-menu',version:'1'},capabilities:{experimentalApi:true}});client.notify('initialized');client.cxHome=home;return client;}
  catch(e){await client.close();throw e;}
}
export function internalSource(source) {
  return typeof source==='string' ? /^subagent/i.test(source) :
    !!source && typeof source==='object' && Object.keys(source).some(key=>/^subagent$/i.test(key));
}
// Until 2.9.1, an assistant that decided a question of a queue stayed in the history. Nobody continues it.
// Only the first words that CX itself wrote count. A conversation without a title can belong to the user.
const DECIDES='CX looks after a queue of issues, and ';
const decides=text=>typeof text==='string'&&text.startsWith(DECIDES);
// Whoever gave it a name wants to see it.
const named=(root,id)=>fs.existsSync(names(root,id).file);
function firstPrompt(line) {
  try {
    const row=JSON.parse(line),content=row.type==='user'&&!row.isMeta?row.message?.content:null;
    return typeof content==='string'?content:Array.isArray(content)?String(content.find(part=>part?.type==='text')?.text??''):null;
  } catch {return null;}
}
export async function listSessions({codexRoot,claudeRoot,client,includeInternal=false}) {
  const rows=[],keys=new Set();
  const add=row=>{const key=row.agent+':'+row.id;if(!keys.has(key)){keys.add(key);rows.push(row);}};
  if(codexRoot && client) {
    for(const archived of [false,true]) {
    const seen=new Set();let cursor=null;
    do {
      const page=await client.rpc('thread/list',{...listParams({noninteractive:true},cursor),limit:100,archived,
        ...(!includeInternal?{sourceKinds:['cli','vscode','exec','appServer','unknown']}:{})});
      if(!Array.isArray(page?.data)||page.data.some(row=>!validId(row?.id))||
          (page.nextCursor!=null&&typeof page.nextCursor!=='string'))throw Error('Invalid native history page.');
      for(const row of page.data){const internal=internalSource(row.source)||row.source==='exec'&&decides(row.preview)&&!row.name&&!named(codexRoot,row.id);if(includeInternal||!internal)
        add({agent:'codex',id:row.id.toLowerCase(),name:name(codexRoot,row),project:clean(row.cwd),updated:row.updatedAt??0,created:row.createdAt??null,archived,internal});}
      cursor=page.nextCursor;
      if(cursor && seen.has(cursor))throw Error('Native history pagination repeated a cursor.');
      seen.add(cursor);
      if(seen.size>1000)throw Error('History exceeds the menu limit; narrow history before opening the menu.');
    } while(cursor);
    }
  }
  if(claudeRoot) {
    const pending=new Set(pendingClaudeRemovals(claudeRoot));
    const projects=path.join(claudeRoot,'projects');safe(projects);
    for(const dir of fs.existsSync(projects)?fs.readdirSync(projects):[]) {
      const project=path.join(projects,dir);if(!safe(project)?.isDirectory())continue;
      const indexFile=path.join(project,'sessions-index.json');safe(indexFile);
      const index=fs.existsSync(indexFile)?JSON.parse(fs.readFileSync(indexFile,'utf8')):{};
      for(const file of fs.readdirSync(project)) {
        const id=file.replace(/\.jsonl$/,'');if(file===id||!validId(id))continue;
        const source=path.join(project,file),stat=safe(source);if(!stat?.isFile())continue;
        const entry=index.entries?.find(x=>x.sessionId?.toLowerCase()===id.toLowerCase());
        // Only explicit native titles count. Summaries and first/last messages
        // are intentionally never used as names. Avoid reading conversation text.
        let title=entry?.customTitle,created=null,prompt=null;
        for await (const line of createInterface({input:fs.createReadStream(source),crlfDelay:Infinity})) {
          // Native /rename persists a title metadata record, not a chat preview.
          if(created===null){const at=Date.parse(line.match(/"timestamp":"([^"]{1,40})"/)?.[1]);if(at)created=at/1000;}
          if(prompt===null&&line.includes('"type":"user"'))prompt=firstPrompt(line);
          if(!line.includes('"custom-title"'))continue;
          try {const meta=JSON.parse(line);if(meta.type==='custom-title'&&meta.sessionId?.toLowerCase()===id.toLowerCase())title=meta.customTitle;}catch {}
        }
        if(pending.has(id.toLowerCase())||decides(prompt)&&!title&&!named(claudeRoot,id)&&!includeInternal)continue;
        const archive=names(claudeRoot,id,'cx-archive');
        const archiveState=fs.existsSync(archive.file)?JSON.parse(fs.readFileSync(archive.file,'utf8')):{archived:false};
        if(typeof archiveState.archived!=='boolean')throw Error('Invalid Claude archive metadata.');
        const row={agent:'claude',id:id.toLowerCase(),name:title,project:clean(entry?.projectPath??index.originalPath??dir),updated:stat.mtimeMs/1000,created,archived:archiveState.archived,...decides(prompt)&&!title&&!named(claudeRoot,id)&&{internal:true}};
        row.name=name(claudeRoot,row);
        add(row);
      }
    }
  }
  return rows.sort((a,b)=>Number(b.updated)-Number(a.updated)||a.agent.localeCompare(b.agent)||a.id.localeCompare(b.id));
}
export async function renameSession({agent,id,value,root,client,rows}) {
  if(!validId(id)||!['codex','claude'].includes(agent))throw Error('Invalid session identity.');
  if(!rows.some(x=>x.agent===agent&&x.id===id))throw Error('Session no longer exists; refresh the menu.');
  if(typeof value!=='string'||!value.trim()||value.length>200||clean(value)!==value)throw Error('Use a name of 1–200 characters without terminal control characters.');
  const releaseWorkflowGate=workflowSessions.mutation(root,agent,[id]);
  try {
    const {dir,file}=names(root,id);
    if(agent==='codex')await client.rpc('thread/name/set',{threadId:id,name:value.trim()});
    fs.mkdirSync(dir,{recursive:true,mode:0o700});
    const temp=path.join(dir,`.${randomUUID()}.tmp`);
    try {fs.writeFileSync(temp,JSON.stringify({name:value.trim()})+'\n',{flag:'wx',mode:0o600});fs.renameSync(temp,file);}
    finally {fs.rmSync(temp,{force:true});}
  } finally {releaseWorkflowGate();}
}
export async function archiveSession({agent,id,archived,root,client,rows,protectedSessions=[]}) {
  if(!validId(id)||!['codex','claude'].includes(agent)||typeof archived!=='boolean')throw Error('Invalid archive request.');
  id=id.toLowerCase();
  const releaseWorkflowGate=workflowSessions.mutation(root,agent,[id]);
  try {
  if(protectedSessions.some(row=>row.agent===agent&&row.id?.toLowerCase()===id))throw Error('Exit the running assistant before archiving this conversation.');
  if(agent==='claude'&&pendingClaudeRemovals(root).includes(id))throw Error('This conversation is pending deletion. Restore is unavailable.');
  const row=rows.find(row=>row.agent===agent&&row.id===id);
  if(!row)throw Error('Session no longer exists; refresh the menu.');
  if(Boolean(row.archived)===archived)return;
  if(agent==='codex') {
    // The full native listing is the exact-ID guard, including the archived
    // namespace. Never let native path fallback resolve an absent UUID.
    const result=await client.rpc('thread/read',{threadId:id,includeTurns:false});
    if(result?.thread?.id?.toLowerCase()!==id)throw Error('Native Codex returned a different conversation.');
    const actual=result.thread.path;
    if(typeof actual!=='string'||!rolloutName.test(path.basename(actual))||
        path.basename(actual).match(rolloutName)?.[1].toLowerCase()!==id)throw Error('Invalid native conversation path.');
    const base=[root,client.cxHome].filter(Boolean).find(base=>{
      const relative=path.relative(base,actual);
      return relative.startsWith('sessions'+path.sep)||relative.startsWith('archived_sessions'+path.sep);
    });
    if(!base||!await rolloutMatches(root,path.relative(base,actual),id))throw Error('Cannot verify this exact native conversation.');
    await client.rpc(archived?'thread/archive':'thread/unarchive',{threadId:id});
    return;
  }
  safe(root);
  const {dir,file}=names(root,id,'cx-archive');
  fs.mkdirSync(dir,{recursive:true,mode:0o700});
  const temporary=path.join(dir,'.'+randomUUID()+'.tmp');
  try {
    fs.writeFileSync(temporary,JSON.stringify({archived})+'\n',{flag:'wx',mode:0o600});
    fs.renameSync(temporary,file);
  } finally {fs.rmSync(temporary,{force:true});}
  } finally {releaseWorkflowGate();}
}

const MESSAGE_LIMIT = 6000;
function spoken(content,updates=false) {
  if(typeof content==='string')return content;
  // Claude Code can save an update between two steps as a thinking block with
  // this mark. The terminal shows it. Hidden thinking stays empty there.
  const words=part=>part?.type==='text'?part.text:updates&&part?.type==='thinking'?part.thinking:null;
  return Array.isArray(content)?content.map(words).filter(text=>typeof text==='string'&&text).join('\n\n'):'';
}
// Text that a person or the assistant wrote. Commands, reminders and tool
// output stay out of the rebuilt history.
export function claudeMessage(entry,id) {
  if(!['user','assistant'].includes(entry?.type)||entry.isMeta||entry.isSidechain||entry.isCompactSummary)return null;
  if(entry.sessionId&&entry.sessionId.toLowerCase()!==id)return null;
  const text=spoken(entry.message?.content,entry.type==='assistant'&&entry.thinkingDisplay==='updates').replace(/<system-reminder>[\s\S]*?<\/system-reminder>/g,'')
    // Claude Code marks a collapsed paste with a tag.
    .replace(/\n*<pasted_content id="([^"<>]{1,64})">\n([\s\S]*?)\n<\/pasted_content id="\1">\n*/g,'\n$2\n').trim();
  if(!text||/^<(?:command-(?:name|message|args)|local-command-[a-z]+|task-notification|bash-(?:input|stdout|stderr))>/.test(text)||text==='[Request interrupted by user]')return null;
  return {id:String(entry.uuid??''),role:entry.type,text,at:Date.parse(entry.timestamp)/1000||0};
}
export async function readMessages({agent,id,limit=20,skip=0,size=MESSAGE_LIMIT,claudeRoot,client}) {
  if(!validId(id)||!['codex','claude'].includes(agent))throw Error('Invalid session identity.');
  if(!Number.isInteger(limit)||limit<1||limit>50||!Number.isInteger(skip)||skip<0||skip>5000||!Number.isInteger(size)||size<1||size>200000)throw Error('Invalid message range.');
  id=id.toLowerCase();
  const need=limit+skip,found=[];let more=false;
  if(agent==='claude') {
    const projects=path.join(claudeRoot,'projects');safe(projects);
    const sources=(fs.existsSync(projects)?fs.readdirSync(projects):[]).map(dir=>path.join(projects,dir))
      .filter(dir=>safe(dir)?.isDirectory()).map(dir=>path.join(dir,id+'.jsonl')).filter(file=>safe(file)?.isFile());
    if(!sources.length)throw Error('Session no longer exists; refresh the menu.');
    const source=sources.sort((a,b)=>fs.statSync(b).mtimeMs-fs.statSync(a).mtimeMs)[0];
    for await(const line of createInterface({input:fs.createReadStream(source),crlfDelay:Infinity})) {
      if(!line.includes('"user"')&&!line.includes('"assistant"'))continue;
      let row;try{row=claudeMessage(JSON.parse(line),id);}catch{continue;}
      if(!row)continue;
      found.push(row);if(found.length>need){found.shift();more=true;}
    }
  } else {
    let cursor=null;const seen=new Set();
    do {
      const page=await client.rpc('thread/turns/list',{threadId:id,limit:10,cursor,sortDirection:'desc',itemsView:'full',deferImages:true});
      for(const turn of page?.data??[])for(const item of [...(turn.items??[])].reverse()) {
        const role={userMessage:'user',agentMessage:'assistant'}[item.type],text=(role==='user'?spoken(item.content):item.text??'').trim();
        if(role&&text)found.unshift({id:String(item.id??''),role,text,at:Number(turn.startedAt)||0});
      }
      cursor=page?.nextCursor??null;
      if(cursor&&seen.has(cursor))throw Error('Native history pagination repeated a cursor.');
      seen.add(cursor);
    } while(cursor&&found.length<need+1);
    more=found.length>need||!!cursor;
    if(found.length>need)found.splice(0,found.length-need);
  }
  const end=Math.max(0,found.length-skip);
  return {more,rows:found.slice(0,end).map(row=>row.text.length>size?{...row,text:row.text.slice(0,size),cut:true}:row)};
}

// A filtered native listing alone cannot prove absence. Reuse deletion's
// exact, read-only transcript/index/SQLite lookup for missing channels only.
async function confirmedAbsent(check,rows,codexRoot,claudeRoot,client) {
  const absent=[],batch={client};
  let pending;
  for(const [agent,id] of check) {
    if(!validId(id)||!['codex','claude'].includes(agent)||rows.some(row=>row.agent===agent&&row.id===id))continue;
    const root=agent==='codex'?codexRoot:claudeRoot;
    if(!root||!safe(path.join(root,agent==='codex'?'sessions':'projects'))?.isDirectory())continue;
    if(agent==='codex'&&(!client||!safe(path.join(root,'sqlite'))?.isDirectory()||
        !safe(path.join(root,'archived_sessions'))?.isDirectory()))continue;
    try {
      // A queued deletion already took effect in CX. Only disk cleanup
      // waits for the other Claude writers to exit.
      const found=await removeSession({agent,id,codexRoot,claudeRoot,codexHome:client?.cxHome,batch,checkOnly:true,deferClaude:true});
      if(agent==='claude')pending??=new Set(pendingClaudeRemovals(claudeRoot));
      if(!found||(agent==='claude'&&pending.has(id)))absent.push([agent,id]);
    } catch {
      // A damaged or inaccessible record is never confirmation.
    }
  }
  return absent;
}

async function main() {
  let input='';for await(const line of createInterface({input:process.stdin})) {input+=line;if(input.length>16384)throw Error('Menu request too large.');}
  const req=JSON.parse(input),codexRoot=process.env.CX_SESSION_CODEX_HISTORY,claudeRoot=process.env.CX_SESSION_CLAUDE_HISTORY;
  if(req.op!=='list') {
    if(!['codex','claude'].includes(req.agent)||!validId(req.id))throw Error('Mutations require an explicit CLI and full session UUID.');
    req.id=req.id.toLowerCase();
  }
  await cleanupClaudeRemovals(claudeRoot);
  const work=fs.mkdtempSync(path.join(os.tmpdir(),'cx-menu-'));let client;
  try {
    if(req.op==='remove') {
      // Each helper has a fresh tmpfs. Recreate history links at the stable
      // home used by listing and native SQLite paths before resolving a thread.
      await removeSession({id:req.id,agent:req.agent,codexRoot,claudeRoot,codexHome:process.env.CX_SESSION_CODEX_HOME || path.join(work,'remove'),deferClaude:true});
      const root=req.agent==='codex'?codexRoot:claudeRoot;
      if(root&&validId(req.id)) {
        fs.rmSync(names(root,req.id).file,{force:true});
        if(req.agent==='claude')fs.rmSync(names(root,req.id,'cx-archive').file,{force:true});
      }
    } else {
      if(req.op==='messages') {
        if(req.agent==='codex')client=await codexClient(codexRoot,process.env.CX_SESSION_CODEX_HOME || path.join(codexRoot,'cx-menu-home'));
        console.log(JSON.stringify(await readMessages({...req,claudeRoot,client})));return;
      }
      if(codexRoot)client=await codexClient(codexRoot,process.env.CX_SESSION_CODEX_HOME || path.join(codexRoot,'cx-menu-home'));
      const rows=await listSessions({codexRoot,claudeRoot,client,includeInternal:req.op!=='list'||req.includeInternal===true});
      if(req.op==='list') {
        const absent=req.includeInternal===true&&req.checkAbsent
          ?await confirmedAbsent(req.checkAbsent,rows,codexRoot,claudeRoot,client):undefined;
        const starts=req.compressedStarts===true&&codexRoot?await compressedStarts(codexRoot):undefined;
        console.log(JSON.stringify({rows,absent,starts}));return;
      }
      const root=req.agent==='codex'?codexRoot:claudeRoot;
      if(req.op==='rename')await renameSession({...req,root,client,rows});
      else if(req.op==='archive'||req.op==='restore')await archiveSession({...req,archived:req.op==='archive',root,client,rows});
      else throw Error('Unknown menu operation.');
    }
    signalChange(req.agent==='codex'?codexRoot:claudeRoot);
    const deferred=req.agent==='claude'&&pendingClaudeRemovals(claudeRoot).includes(req.id);
    console.log(JSON.stringify({ok:true,...(deferred?{deferred:true}:{})}));
  } finally {if(client)await client.close();fs.rmSync(work,{recursive:true,force:true});}
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href) {
  try {await main();}catch(e){console.log(JSON.stringify({error:clean(e.message)}));process.exitCode=1;}
}
