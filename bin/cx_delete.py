"""Host-side planning and ordered removal of managed conversation trees."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from cx_conversation import ConversationFile, launches
from cx_workflows import UUID, projected_sessions

CX = Path(__file__).with_name('cx')
ENDED = ('completed', 'failed', 'cancelled')
HASH = re.compile('[a-f0-9]{64}')
SHA = re.compile('[a-f0-9]{40}(?:[a-f0-9]{24})?')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def identity(value):
    require(isinstance(value, str) and UUID.fullmatch(value), 'Use a full UUID.')
    return value


def exists(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    require(info.st_uid == os.getuid() and not path.is_symlink() and path.resolve() == path.absolute(),
            'Unsafe path or foreign owner: ' + path.name)
    return True


def children(path):
    return list(path.iterdir()) if exists(path) else []


def read(path, limit=8*1024*1024):
    require(exists(path) and path.is_file() and path.stat().st_size <= limit, 'Invalid record: ' + path.name)
    return path.read_text()


def record(path):
    data = json.loads(read(path))
    require(isinstance(data, dict), 'Invalid record: ' + path.name)
    return data


def validate_tree(path):
    if exists(path):
        if path.is_dir():
            for child in path.iterdir():
                validate_tree(child)
        else:
            require(path.is_file() or path.is_socket(), 'Unsafe workflow file')


def remove_tree(path):
    if not exists(path):
        return
    if path.is_dir():
        # Saved ignored artifacts may include read-only directories.
        path.chmod(path.stat().st_mode | 0o700)
        # A batch uses the same last-record convention as a workflow.
        for child in sorted(path.iterdir(), key=lambda entry: entry.name == 'state.json'):
            remove_tree(child)
        path.rmdir()
    else:
        path.unlink()


def lock(file, stack):
    require(exists(file) and file.is_file(), 'Invalid lock file')
    stream = stack.enter_context(file.open('rb'))
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError('Active lock on ' + file.name + '. Close the assistant or stop the workflow first.') from None


def command(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.run(args, env=dict(env, LC_ALL='C', GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1',
                                         GIT_NO_REPLACE_OBJECTS='1', GIT_TERMINAL_PROMPT='0'),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)


def git(repo, *args, absence=False):
    result = command('git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
                     '-c', 'gc.auto=0', '-c', 'protocol.allow=never', '-C', repo, *args)
    if absence and result.returncode == 1 and not result.stderr:
        return None
    require(not result.returncode and not result.stderr,
            'Could not verify Git state (' + args[0] + '). Inspect the repository before retrying.')
    return result.stdout.rstrip('\n')


def saved(repo, head, state):
    github = state.get('github') or {}
    confirmed = [w.get('payload', {}).get('head') for w in github.get('writes', [])
                 if w.get('outcome') == 'confirmed' and w.get('kind') in ('push', 'merge')]
    confirmed.append((github.get('merge') or {}).get('head'))
    if head in confirmed or git(repo, 'for-each-ref', '--contains', head, '--format=%(refname)', 'refs/remotes/'):
        return True
    branch = git(repo, 'symbolic-ref', '-q', 'HEAD', absence=True)
    return bool(branch) and git(repo, 'merge-base', '--is-ancestor', head, branch, absence=True) is not None


class Checkout:
    def __init__(self, store, project, state, plan):
        wid = state['id']
        self.ref = 'refs/heads/cx-workflow/' + wid
        self.tree = store/'workflows'/wid/'worktree'
        self.location = '/cx-env/workflows/' + wid + '/worktree'
        require(state['worktree'] == self.location, 'Workflow worktree identity changed')
        self.head = self.registration = None
        repository = Path(state['brief']['repository'])
        require('..' not in repository.parts, 'Invalid recorded repository')
        for mount, host in ((Path('/cx-env'), store), (Path('/workspace/main'), project)):
            if repository.is_relative_to(mount):
                repo = host/repository.relative_to(mount) if host else None
                break
        else:
            raise ValueError('Repository outside managed mounts')
        present = exists(self.tree)
        if not repo or not exists(repo) or not repo.is_dir() or not exists(repo/'.git'):
            plan['warnings'].append(wid + ' project unavailable. Git entries cannot be removed.')
            if present:
                plan['unsaved'].append('worktree:' + wid)
            return
        self.repo = repo
        require(git(repo, 'rev-parse', '--show-toplevel') == str(repo), 'Unexpected Git checkout')
        common = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        require(exists(common) and common.is_relative_to(host), 'Git metadata outside the recorded mount')
        for refpath in (common/'refs', common/'refs/heads', common/'refs/heads/cx-workflow', common/self.ref):
            exists(refpath)  # Refuse linked or foreign ref storage, including an absent leaf.

        for name in ('packed-refs.lock', 'config.lock', self.ref+'.lock'):
            require(not exists(common/name), 'Git is locked')
        entries = git(repo, 'worktree', 'list', '--porcelain', '-z').split('\0\0')
        for entry in entries:
            lines = entry.split('\0')
            target = lines[0] == 'worktree ' + self.location
            require(target == ('branch ' + self.ref in lines), 'Workflow checkout or branch belongs to another worktree')
            if target:
                require(not self.registration and not any(x.startswith('locked') for x in lines), 'Ambiguous or locked worktree')
                self.registration = True
        self.head = git(repo, 'rev-parse', '--verify', '--quiet', self.ref, absence=True)
        require(self.head or not exists(common/self.ref), 'Unreadable workflow branch')
        if self.head:
            require(SHA.fullmatch(self.head) and git(repo, 'symbolic-ref', '-q', self.ref, absence=True) is None,
                    'Invalid workflow branch')
            git(repo, 'cat-file', '-e', self.head+'^{commit}')
            if not saved(repo, self.head, state):
                plan['unsaved'].append('branch:' + wid + ':' + self.head)
        if self.registration:
            require(self.head and not os.path.lexists(self.location), 'Unexpected host path or missing workflow branch')
            matches = [p for p in children(common/'worktrees') if exists(p/'gitdir') and
                       read(p/'gitdir').strip() == self.location+'/.git']
            require(len(matches) == 1, 'Invalid workflow registration')
            admin = matches[0]
            validate_tree(admin)
            require(not any(p.name.endswith('.lock') for p in admin.iterdir()), 'Workflow Git metadata locked')
            if present:
                link = read(self.tree/'.git').strip()
                require(link == 'gitdir: ' + str(mount/admin.relative_to(host)),
                        'Workflow checkout points to another repository')
                args = ['--git-dir='+str(admin), '--work-tree='+str(self.tree)]
                require(git(repo, *args, 'symbolic-ref', 'HEAD') == self.ref, 'Workflow branch changed')
                if git(repo, *args, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'):
                    plan['unsaved'].append('worktree:' + wid)
        elif present:
            plan['unsaved'].append('worktree:' + wid)

    def remove(self):
        if self.registration:
            git(self.repo, 'worktree', 'remove', '--force', '--force', self.location)
        if self.head:
            git(self.repo, 'update-ref', '--no-deref', '-d', self.ref, self.head)


def service(root, registry, wid, store):
    file = registry/(wid+'.service.json')
    boot = root/'host-service.json'
    instance = record(boot)['instance'] if exists(boot) else None
    if exists(file):
        row = record(file)
        require(row['id'] == wid and row['container'] == 'cx-workflow-'+row['instance']
                and (not instance or instance == row['instance'])
                and row.get('store', hashlib.sha256(os.fsencode(store)).hexdigest()) == hashlib.sha256(os.fsencode(store)).hexdigest(),
                'Service identity changed')
        instance = row['instance']
    if not instance:
        require(not exists(boot) and not exists(file), 'Missing service instance')
        return None, None
    require(re.fullmatch('[a-f0-9]{32}', instance), 'Invalid service instance')
    name = 'cx-workflow-' + instance
    result = command('docker', 'inspect', '--format',
                     '{{.Id}} {{index .Config.Labels "io.cx.workflow.instance"}} {{.State.Running}} {{range .Mounts}}{{if eq .Destination "/cx-env"}}{{json .Source}}{{end}}{{end}}', name)
    if result.returncode == 1 and re.fullmatch(r'(?:Error(?: response from daemon)?: )?No such (?:object|container): '+name, result.stderr.strip(), re.I):
        return instance, None
    require(not result.returncode, 'Docker unavailable. Check the Docker service before retrying.')
    cid, label, running, mount = result.stdout.strip().split(' ', 3)
    require(HASH.fullmatch(cid) and label == instance and json.loads(mount) == str(store), 'Container identity changed')
    require(running == 'false', wid + ' service is running. Wait for exit before deleting.')
    return instance, cid


def idle(state, root):
    wid = state['id']
    github = state.get('github') or {}
    require(not (state.get('active') or github.get('intent') or state.get('issueIntent') or
                 (state.get('preset') or {}).get('intent') or state['status'] == 'needs-recovery' or
                 any(w.get('outcome') not in ('confirmed', 'rejected') for w in github.get('writes', []))),
            wid + ' has an unresolved step or GitHub write. Reconcile outcomes and use cx workflows recover before deletion.')
    require(not state.get('consumer') and not state.get('consumerIdentity') and not state.get('watcher') and
            not any(exists(root/name) for name in ('consumer.lock', 'recovery.lock', 'control.json', 'host-restart.json')),
            wid + ' is busy. Verify stopped processes and recover first.')
    markers = {os.fsencode('CX_WORKFLOW_ID='+wid), os.fsencode('TMPDIR='+state.get('tmpdir', str(Path(state['worktree']).parent/'tmp')))}
    for process in Path('/proc').iterdir():
        if process.name.isdigit():
            try:
                if process.stat().st_uid == os.getuid():
                    require(not markers.intersection((process/'environ').read_bytes().split(b'\0')), wid+' still has a running process')
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                pass


def discover(home, environment, target=None):
    """Bind private stores to this data home by the launcher's context hash."""
    registries = {p.name: p for p in children(home/'workflows') if HASH.fullmatch(p.name) and exists(p)}
    stores = {hashlib.sha256(os.fsencode(home)+b'\0'+os.fsencode(s)).hexdigest(): s for s in children(environment)}
    workflows = {}
    for context, registry in registries.items():
        store = stores.get(context)
        displays = {p.stem: p for p in children(registry) if p.suffix == '.json' and UUID.fullmatch(p.stem)}
        roots = {}
        if store and exists(store):
            roots = {p.name: p for p in children(store/'workflows') if UUID.fullmatch(p.name) and exists(p)}
        for wid in displays.keys() | roots.keys():
            require(wid not in workflows, 'Duplicate workflow identity')
            display = record(displays[wid]) if wid in displays else None
            if display is not None:
                require(display['context'] == context and display['id'] == wid, 'Invalid workflow display identity')
            root = roots.get(wid)
            state = record(root/'state.json') if root and exists(root/'state.json') else None
            if state is None and display is None:
                raise ValueError(wid+' has no readable workflow state')
            source = state if state is not None else display
            if (wid != target and not source.get('startingSession') and not source.get('sessions')
                    and not (display or {}).get('startingSession')):
                continue
            agent = state['brief']['platform'] if state else display['platform']
            starter = source.get('startingSession')
            require(source['id'] == wid and agent in ('codex', 'claude'), 'Invalid workflow identity')
            if starter is not None:
                identity(starter)
            binding = source.get('identity') or {}
            require(binding.get('workflowContext', context) == context and binding.get('platform', agent) == agent,
                    'Workflow does not belong to this CX context')
            if display and state:
                require(agent == display['platform'] and starter == display.get('startingSession'), 'Inconsistent workflow origin')
            sessions = source.get('sessions', [])
            rows = projected_sessions(sessions, agent)
            require(len(rows) == len(sessions), 'Invalid workflow participants')
            participants = {(agent, r['id']) for r in rows if r.get('id')}
            if not state:
                # A retry after state.json removal can only remove the empty
                # directory and display. Never authorize chats from a display.
                participants.clear()
            if state and state.get('coordinator'):
                participants.add((agent, identity(state['coordinator'])))
            if state and display and 'sessions' in display:
                shown = {(agent, r['id']) for r in projected_sessions(display['sessions'], agent) if r.get('id')}
                require(shown <= participants, 'Inconsistent workflow participants')
            workflows[wid] = dict(id=wid, context=context, registry=registry, store=store, state=state,
                                  agent=agent, starter=starter, participants=participants, display=display)
    return workflows


def native(agent, sid, check=False):
    result = command(CX, 'sessions', 'native-check' if check else 'native-remove', sid,
                     *(['--agent', agent] if agent else []))
    require(not result.returncode, result.stderr.strip().split('\n')[-1].removeprefix('cx: ')[:500] or 'History unavailable. Inspect before retrying.')
    return json.loads(result.stdout) if check else result.stdout.strip()


def project_for(home, item):
    mapping = home/'workflow-projects'/item['context']
    legacy = item['store']/'workspace-path'
    if exists(mapping) and not exists(mapping.with_suffix('.shared')):
        value = read(mapping).removesuffix('\n')
    elif exists(legacy):
        value = read(legacy).removesuffix('\n')
        require(item['store'].name.endswith('-'+hashlib.sha256(os.fsencode(value)).hexdigest()[:16]),
                'Project record does not match the environment store')
    else:
        # Older named/origin stores have no workspace-path. Require a recorded
        # conversation and a matching CX store resolution, never the brief.
        candidates = set()
        for cli, sid in item['participants'] | {(item['agent'], item['starter'])}:
            if not sid:
                continue
            conversation = ConversationFile(home, cli, sid)
            if not exists(conversation.path):
                continue
            path = conversation.read().get('project')
            if path and Path(path).is_absolute() and exists(Path(path)):
                result = command(CX, 'env', 'which', path)
                if not result.returncode and 'Path: '+str(item['store']) in result.stdout.splitlines():
                    candidates.add(path)
        if len(candidates) != 1:
            return None
        value = candidates.pop()
    project = Path(value)
    require(project.is_absolute() and project != Path('/') and '..' not in project.parts, 'Invalid CX project record')
    return project


def preflight_workflow(home, item, plan, stack, batches):
    wid, store, registry = item['id'], item['store'], item['registry']
    require(store, wid + ' environment store missing. Restore its CX_ENV_HOME before deleting.')
    root = store/'workflows'/wid
    state = item['state']
    item.update(root=root, files=[], claims=[])
    if not state:
        require(item['display'].get('deleting') is True and not children(root),
                wid+' has no readable state. Restore it before deleting.')
        return
    temporary = registry/(wid+'.deleting')
    require(not exists(temporary) or temporary.is_file(), 'Unsafe pending deletion record')
    status = state['status']
    require(status in ENDED, wid+' interrupted. Reconcile outcomes and use cx workflows recover before deletion.')
    idle(state, root)
    validate_tree(root)
    if exists(root/'consumer.flock'):
        lock(root/'consumer.flock', stack)
    if state.get('batchId'):
        batch = root.parent/'batches'/identity(state['batchId'])
        if batch not in batches and exists(batch):
            for name in ('consumer.lock', 'handoff.lock'):
                if exists(batch/name):
                    lock(batch/name, stack)
            if exists(batch/'state.json'):
                data = record(batch/'state.json')
                require(data.get('status', 'finished') in ('finished', 'cancelled', 'completed') and not data.get('intent'),
                        'Batch is active or interrupted. Reconcile the batch before deletion.')
                batches[batch] = data
            else:
                require(not children(batch) and item['display'].get('deleting'), 'Missing batch record')
                item['empty_batch'] = batch
        if batch in batches:
            data = batches[batch]
            require(data['id'] == batch.name and data.get('startingSession') == item['starter']
                    and (any(row.get('workflowId') == wid for row in data['plan']) or
                         status in ('failed', 'cancelled') and any(row.get('issue') == state['brief'].get('github', {}).get('issue')
                                                                   for row in data['plan'])), 'Batch membership mismatch')
    instance, item['container'] = service(root, registry, wid, store)
    item['project'] = project_for(home, item)
    item['checkout'] = Checkout(store, item['project'], state, plan)
    files = [registry/(wid+suffix) for suffix in ('.read', '.outbox.json', '.service.log', '.service.json')]
    if item.get('empty_batch'):
        files.append(item['empty_batch'])
    if instance:
        files.append(registry/('watch-'+instance))
    short = wid.replace('-', '')
    if state.get('tmpdir') == '/cx-env/t/'+short:
        files.append(store/'t'/short)
    for file in children(root.parent):
        if re.fullmatch('task-[a-f0-9]{64}', file.name) and read(file, 4096) == wid:
            files.append(file)
    for file in files:
        validate_tree(file)
    item['files'] = files


def claim_files(history, agent, selected, conversations):
    directory = history/'cx-workflow-owned'
    require(not exists(directory/'.mutation'), 'History ownership is busy. Reconcile it before deletion.')
    for file in children(directory):
        if file.suffix not in ('.starting', '.json'):
            continue
        claim = record(file)
        owner = identity(claim['workflowId'])
        if file.suffix == '.starting':
            require(owner in selected, 'A workflow is starting. Wait for it to finish or reconcile ownership.')
        else:
            key = agent, identity(file.stem)
            if key not in conversations and owner not in selected:
                continue
            require(owner in selected and key in selected[owner]['participants'] and
                    claim['agent'] == agent and claim['id'] == file.stem, 'Workflow ownership mismatch. Inspect claims before deleting.')
        require(selected[owner]['agent'] == agent, 'Wrong history owner')
        selected[owner]['claims'].append((file, claim))
    if agent == 'claude':
        require(not exists(history/'cx-delete-lock'), 'Claude history cleanup is busy')
        for wid, item in selected.items():
            file = history/'cx-live'/('workflow-'+wid+'.json')
            if exists(file):
                lease = record(file)
                require(item['agent'] == agent and lease['workflowId'] == wid and lease['kind'] == 'workflow', 'Claude lease mismatch')
                item['claims'].append((file, lease))


def release(history, item):
    if not item['claims']:
        return
    gate = history/'cx-workflow-owned'/'.mutation'
    if not exists(gate.parent):
        gate.parent.mkdir(mode=0o700)
    gate.mkdir(mode=0o700)
    try:
        for file, expected in item['claims']:
            require(record(file) == expected, 'Ownership changed. Recheck before deleting.')
        for file, expected in item['claims']:
            file.unlink()
    finally:
        gate.rmdir()


def cleanup_records(item):
    root, wid = item['root'], item['id']
    display = item['registry']/(wid+'.json')
    if item['state']:
        # The display is the retry handle after state.json has gone.
        data = item['display'] or dict(schema=1, context=item['context'], platform=item['agent'], id=wid,
                                      title='', updated=0, status=item['state']['status'], sessions=[],
                                      startingSession=item['starter'])
        temporary = display.with_suffix('.deleting')
        if exists(temporary):
            temporary.unlink()
        with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as output:
            json.dump(dict(data, deleting=True), output)
        temporary.replace(display)
        for file in item['files']:
            remove_tree(file)
        for file in children(root):
            if file.name != 'state.json':
                remove_tree(file)
        (root/'state.json').unlink()
    if exists(root):
        root.rmdir()
    display.unlink()


def metadata(home, conversations, stack):
    files = {}
    exists(home/'conversations')
    active = {(row['agent'], row['conversation']) for row in launches(home/'conversations') if row['running']}
    for key in conversations:
        require(key not in active, 'This conversation is open in a terminal. Close it first.')
        files[key] = []
        path = ConversationFile(home, *key).path
        if exists(path):
            lock(path, stack)
        for file in [path, home/'history'/key[0]/'cx-names'/(key[1]+'.json'),
                     *(path.with_suffix(ext) for ext in ('.handoff', '.park', '.parked')),
                     *path.parent.glob(path.stem+'.*.scratch')]:
            if exists(file):
                require(file.is_file(), 'Unsafe conversation metadata')
                files[key].append(file)
    return files


def plan_deletion(home, environment, request, stack):
    wid = request.get('workflow')
    sid = identity(request['id'])
    agent = request.get('agent')
    require(agent in (None, 'codex', 'claude'), 'Invalid assistant')
    workflows = discover(home, environment, sid if wid else None)
    plan = dict(workflows=[], conversations=[], warnings=[], unsaved=[], running=[])
    main = set()
    if wid:
        require(sid in workflows and request.get('context', workflows[sid]['context']) == workflows[sid]['context'],
                'Workflow unavailable. Check its full ID and environment store.')
        selected = {sid: workflows[sid]}
    else:
        result = native(agent, sid, True)
        require(result, 'Unknown starting conversation')
        require(result['agent'] in ('codex', 'claude') and (not agent or result['agent'] == agent)
                and sid in result['ids'], 'History identity mismatch')
        agent = result['agent']
        main = {(agent, identity(i)) for i in result['ids']}
        selected = {i: w for i, w in sorted(workflows.items()) if (w['agent'], w['starter']) in main}
    plan['workflows'] = list(selected)
    conversations = main.union(*(w['participants'] for w in selected.values()))
    for item in selected.values():
        state = item['state']
        if state and state['status'] not in (*ENDED, 'needs-recovery', 'interrupted'):
            plan['running'].append(dict(id=item['id'], context=item['context']))
    if plan['running']:
        plan['conversations'] = [list(key) for key in sorted(conversations)]
        return plan, None
    batches = {}
    for item in selected.values():
        preflight_workflow(home, item, plan, stack, batches)
    require(not selected or not command('docker', 'info', '--format', '{{.ServerVersion}}').returncode,
            'Docker unavailable. Check the Docker service before retrying.')
    for batch, data in batches.items():
        if all(not row.get('workflowId') or row['workflowId'] in selected or
               not exists(batch.parent.parent/identity(row['workflowId'])) for row in data['plan']):
            validate_tree(batch)
            members = [item for item in selected.values() if (item['state'] or {}).get('batchId') == batch.name]
            members[-1]['files'].append(batch)
    for item in selected.values():
        existing = item['existing'] = []
        item['owned'] = set(item['participants'])
        for cli, child in sorted(item['participants']):
            if not exists(home/'history'/cli):
                continue
            found = native(cli, child, True)
            if found:
                require(found['agent'] == cli and child in found['ids'], 'Workflow history identity mismatch')
                existing.append((cli, child))
                item['owned'].update((cli, identity(i)) for i in found['ids'])
        conversations.update(item['owned'])
    # Deleting a released participant by itself keeps its workflow and all
    # referenced users' chats. Validate liveness before releasing stale claims.
    owners = {i: w for i, w in selected.items() if w['state']}
    for i, other in workflows.items():
        if i in selected or not other['participants'].intersection(conversations):
            continue
        state = other['state']
        require(state and state['status'] in ENDED and other['participants'].intersection(conversations) <= main,
                'A conversation belongs to another workflow. Cancel or reconcile it first.')
        root = other['store']/'workflows'/i
        idle(state, root)
        if exists(root/'consumer.flock'):
            lock(root/'consumer.flock', stack)
        service(root, other['registry'], i, other['store'])
        owners[i] = other
        other['claims'] = []
    owned = set()
    for item in selected.values():
        require(not owned.intersection(item['owned']), 'Overlapping workflow participants')
        owned.update(item['owned'])
    require((agent, sid) not in owned and all((w['agent'], w['starter']) not in owned for w in workflows.values()),
            'Starting conversation overlaps workflow participants')
    plan['conversations'] = [list(key) for key in sorted(conversations)]
    files = metadata(home, conversations, stack)
    for cli in {k[0] for k in conversations} | {w['agent'] for w in selected.values()}:
        history = home/'history'/cli
        if exists(history):
            claim_files(history, cli, owners, conversations)

    discord = home/'discord'
    notify = exists(discord) and exists(discord/'state.json')
    if notify:
        require(discord.is_dir() and not discord.stat().st_mode & 0o077, 'Unsafe Discord store')
        for channel in record(discord/'state.json').get('channels', {}).values():
            if (channel.get('agent'), channel.get('id')) in conversations:
                require(not channel.get('pending'), 'A Discord message is pending. Resolve delivery before deletion.')

    def notice(key):
        if notify:
            file = discord/('deleted-'+key)
            if not exists(file):
                with file.open('x'):
                    pass

    def cleanup_claude():
        require(not command(CX, 'sessions', 'cleanup-claude', '--agent', 'claude').returncode,
                'Inspect queued Claude cleanup before retrying.')

    def execute():
        deferred = False
        for item in owners.values():
            if item['id'] not in selected or any(file.suffix == '.starting' for file, _ in item['claims']):
                release(home/'history'/item['agent'], item)
                item['claims'] = []
        for item in selected.values():
            release(home/'history'/item['agent'], item)
            for cli, child in item['existing']:
                # A previous native deletion can already have removed this descendant.
                if native(cli, child, True):
                    deferred |= 'queued' in native(cli, child)
            if item['state']:
                # Native cleanup may take time. Never unregister a checkout
                # whose owner, commit or unsaved-work requirements changed.
                current = dict(unsaved=[], warnings=[])
                checkout = Checkout(item['store'], item['project'], item['state'], current)
                previous = item['checkout']
                require((checkout.head, checkout.registration) == (previous.head, previous.registration)
                        and set(current['unsaved']).issubset(plan['unsaved'])
                        and set(current['warnings']).issubset(plan['warnings']),
                        'Git state changed. Inspect the remaining workflow before retrying.')
                checkout.remove()
                if item['container']:
                    require(not command('docker', 'rm', item['container']).returncode, 'Container removal failed. Inspect and retry.')
            if item['agent'] == 'claude' and exists(home/'history'/'claude'):
                cleanup_claude()
            notice('workflow-'+item['id'])
            for cli, child in item['owned']:
                notice(cli+'-'+child)
                for file in files[cli, child]:
                    file.unlink(missing_ok=True)
            cleanup_records(item)
        if not wid:
            if agent == 'claude' and owners and not selected:
                cleanup_claude()
            output = native(agent, sid)
            deferred |= 'queued' in output
            for cli, child in main:
                for file in files[cli, child]:
                    file.unlink(missing_ok=True)
                notice(cli+'-'+child)
        return dict(deferred=deferred, warnings=plan['warnings'])

    return plan, execute


def summary(plan):
    return [f"Delete {len(plan['conversations'])} conversation(s) and {len(plan['workflows'])} workflow(s)?",
            *plan['workflows'], *plan['warnings'],
            *('Unsaved work requires --discard '+item for item in plan['unsaved'])]


def handle(home, environment, request, ui):
    require(not os.environ.get('CX_CODEX_HOME'), 'Session removal supports managed history only. Unset CX_CODEX_HOME first.')
    with contextlib.ExitStack() as stack:
        plan, execute = plan_deletion(home, environment, request, stack)
        if ui and request['op'] == 'plan':
            return plan
        if plan['running']:
            raise ValueError('Running workflow. Cancel first with cx workflows cancel '+plan['running'][0]['id']+' and verify it ended.')
        if ui:
            require(request.get('plan') == plan, 'Selection changed. Review deletion again.')
        else:
            interactive = sys.stdin.isatty() and sys.stdout.isatty()
            if interactive or plan['workflows']:
                print(*summary(plan), sep='\n', flush=True)
                if not request['yes']:
                    require(interactive, 'Nothing deleted. Confirm with --yes.')
                    require(input('Delete for good? [y/N] ').lower() in ('y', 'yes'), 'Nothing deleted.')
                for item in plan['unsaved']:
                    if item not in request['discard']:
                        require(interactive, 'Nothing deleted. Unsaved work requires --discard '+item)
                        require(input('Discard unsaved '+item+'? [y/N] ').lower() in ('y', 'yes'), 'Nothing deleted.')
                if interactive:
                    stack.close()
                    return handle(home, environment, dict(request, op='remove', plan=plan), True)
        return execute()


def main():
    home, environment, mode, *args = sys.argv[1:]
    ui = mode == 'deletion-backend'
    try:
        if ui:
            request = json.loads(sys.stdin.readline(4*1024*1024))
            require(request['op'] in ('plan', 'remove'), 'Invalid removal request')
        else:
            parser = argparse.ArgumentParser(prog='cx '+('sessions' if mode == 'remove' else 'workflows')+' remove',
                                             allow_abbrev=False)
            parser.add_argument('id', type=str.lower)
            if mode == 'remove':
                parser.add_argument('--agent', choices=['codex', 'claude'])
            parser.add_argument('--yes', action='store_true', help='confirm deletion of the selection')
            parser.add_argument('--discard', action='append', default=[], metavar='ITEM',
                                help='discard this exact unsaved item, repeat for each one')
            request = dict(vars(parser.parse_args(args)), workflow=mode == 'workflow')
        answer = handle(Path(home), Path(environment).absolute(), request, ui)
        if ui:
            print(json.dumps(answer))
        else:
            print('Removed from CX.' + (' Claude disk cleanup is queued until all Claude assistants exit.' if answer['deferred'] else ''))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError, EOFError, RecursionError) as error:
        message = str(error)[:500] or 'Deletion interrupted. Inspect remaining records before retrying.'
        if ui:
            print(json.dumps(dict(error=message)))
        else:
            print('cx: '+message, file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
