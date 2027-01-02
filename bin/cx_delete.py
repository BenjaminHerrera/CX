"""Host-side planning and ordered removal of managed conversation trees."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

from cx_conversation import ConversationFile, launches, redact
from cx_workflows import UUID, projected_sessions, queue_session, unrelated_start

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
    require(path.is_absolute() and '..' not in path.parts, 'Unsafe managed path')
    try:
        for entry in (*reversed(path.parents), path):
            info = entry.lstat()
            require(not stat.S_ISLNK(info.st_mode), 'Unsafe path: '+entry.name)
    except (FileNotFoundError, NotADirectoryError):
        return False
    require(info.st_uid == os.getuid(), 'Unsafe path or foreign owner: ' + path.name)
    return True


def children(path):
    return list(path.iterdir()) if exists(path) else []


def read(path, limit=8*1024*1024):
    require(exists(path) and path.is_file() and path.stat().st_size <= limit, 'Invalid record: ' + path.name)
    return path.read_text()


def record(path):
    try:
        data = json.loads(read(path))
    except json.JSONDecodeError:
        raise ValueError('Damaged '+path.name+'. Restore the record before retrying.') from None
    require(isinstance(data, dict), 'Invalid record: ' + path.name)
    return data


def refusal(root, entry, reason):
    # File names are untrusted. Keep them on one bounded line.
    entry = ''.join(c if c.isprintable() else '?' for c in redact(entry))
    if len(entry) > 200:
        entry = entry[:80]+'…'+entry[-119:]
    return f'Unsafe entry "{entry}" in the folder of workflow {root.name[:8]}. {reason} Then retry.'


def walk_owned(parent, name, *, remove, links, root=None, entry=None):
    # Keep directory handles while descending. Never resolve, chmod or open a
    # symlink found inside the workflow folder. With root, refusals name the
    # entry relative to that folder.
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except PermissionError:
        if root is None:
            raise
        raise ValueError(refusal(root, entry, 'CX cannot look into its folder. Restore your access to it.')) from None
    require(info.st_uid == os.getuid(), 'Foreign workflow file owner' if root is None else refusal(
        root, entry, 'It belongs to another user. Ask that user or an administrator to remove it.'))
    if not stat.S_ISDIR(info.st_mode):
        require(stat.S_ISREG(info.st_mode) or stat.S_ISSOCK(info.st_mode)
                or (links and stat.S_ISLNK(info.st_mode)), 'Unsafe workflow file' if root is None else refusal(
                    root, entry, 'It is a pipe, a device or another special file. Check that nothing uses it and remove it.'))
        if remove:
            os.unlink(name, dir_fd=parent)
        return
    try:
        fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    except PermissionError:
        if root is None:
            raise
        raise ValueError(refusal(root, entry, 'CX cannot read this folder. Restore your access to it.')) from None
    try:
        if remove:
            os.fchmod(fd, info.st_mode | 0o700)
        for child in sorted(os.listdir(fd), key=lambda entry: entry == 'state.json'):
            walk_owned(fd, child, remove=remove, links=links, root=root, entry=entry and entry+'/'+child)
    finally:
        os.close(fd)
    if remove:
        os.rmdir(name, dir_fd=parent)


def validate_tree(path):
    if exists(path):
        walk_owned(None, path, remove=False, links=False)


def remove_tree(path):
    if exists(path):
        walk_owned(None, path, remove=True, links=False)


def walk_workflow(root, *, remove):
    """Check or empty a workflow folder. Links are accepted as entries at any depth."""
    if not exists(root):
        return
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in os.listdir(fd):
            if remove and name == 'state.json':
                continue  # The caller removes it last, so that a retry stays possible.
            if not remove and name in ('worktree', 'artifacts'):
                require(stat.S_ISDIR(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode), refusal(
                    root, name, 'CX expects a folder here. Check this entry and remove it, but not the target of a link.'))
            walk_owned(fd, name, remove=remove, links=True, root=root, entry=name)
    finally:
        os.close(fd)


def refuse_linked(root, *names):
    # CX must read or replace these records. A link cannot stand in for one.
    for name in names:
        require(not (root/name).is_symlink(), refusal(
            root, name, 'CX cannot use a link as a workflow record. Remove the link itself, not its target, '
                        'and restore the record if you have a copy.'))


def lock(file, stack):
    require(exists(file) and file.is_file(), 'Invalid lock file')
    stream = stack.enter_context(file.open('rb'))
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError('Active lock on ' + file.name + '. Close it in the terminal or Discord, then retry.') from None


def command(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.run(args, env=dict(env, LC_ALL='C', GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1',
                                         GIT_NO_REPLACE_OBJECTS='1', GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL=''),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15 if args[0] == 'docker' else 120)


def git(repo, *args, absence=False):
    result = command('git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
                     '-c', 'gc.auto=0', '-c', 'protocol.allow=never', '-C', repo, *args)
    if absence and result.returncode == 1 and not result.stderr:
        return None
    require(not result.returncode and not result.stderr,
            'Could not verify Git state (' + args[0] + '). Inspect the repository before retrying.')
    return result.stdout.rstrip('\n')


def label(item):
    state = item['state'] or {}
    brief = state.get('brief', {})
    issue = (brief.get('github') or {}).get('issue') or (state.get('github') or {}).get('issue')
    task = (item['display'] or {}).get('title') or redact(brief.get('task') or 'Workflow')
    name = f'Issue #{issue}' if type(issue) is int else ''.join(c if c.isprintable() else ' ' for c in task)[:80]
    return f"{name} ({item['id'][:8]})"


def started_from(repo, state, head):
    """Whether the branch provably began at a commit that stays without it. Any doubt means that CX asks."""
    start = state.get('base')
    if not isinstance(start, str) or not SHA.fullmatch(start):
        return False
    try:
        if (git(repo, 'rev-parse', '--verify', '--quiet', start+'^{commit}', absence=True) != start
                or git(repo, 'merge-base', '--is-ancestor', start, head, absence=True) is None):
            return False
        # An issue workflow took its start from GitHub. Any other start can be a
        # commit that exists only here. Then another branch or tag has to keep it.
        plan = (state.get('preset') or {}).get('plan')
        if isinstance(plan, dict) and (plan.get('github') or {}).get('issue'):
            return True
        kept = git(repo, 'for-each-ref', '--contains', start, '--format=%(refname)', 'refs/heads', 'refs/tags').split()
        return any(not ref.startswith('refs/heads/cx-workflow/') for ref in kept)
    except (ValueError, OSError, AttributeError, subprocess.SubprocessError):
        return False


def unsaved_commits(repo, head, state):
    github = state.get('github') or {}
    confirmed = [w.get('payload', {}).get('head') for w in github.get('writes', [])
                 if w.get('outcome') == 'confirmed' and w.get('kind') in ('push', 'merge')]
    confirmed.append((github.get('merge') or {}).get('head'))
    if head in confirmed:
        return 0
    # An earlier confirmed push can cover some of the commits. Only locally
    # available objects can establish ancestry without contacting a remote.
    saved = []
    for commit in confirmed:
        if commit and SHA.fullmatch(commit) and git(repo, 'rev-parse', '--verify', '--quiet', commit+'^{commit}', absence=True):
            saved.append(commit)
    branch = git(repo, 'symbolic-ref', '-q', 'HEAD', absence=True)
    if branch:
        saved.append(branch)
    if started_from(repo, state, head):
        saved.append(state['base'])
    return int(git(repo, 'rev-list', '--count', head, '--not', '--remotes', *saved))


def unsaved(plan, wid, item, description):
    plan['unsaved'].append(item)
    plan['descriptions'][item] = description+' of '+plan['labels'][wid]


class Checkout:
    def __init__(self, store, project, state, plan):
        wid = state['id']
        self.ref = 'refs/heads/cx-workflow/' + wid
        self.tree = store/'workflows'/wid/'worktree'
        self.location = '/cx-env/workflows/' + wid + '/worktree'
        require(state['worktree'] == self.location, 'Workflow worktree identity changed')
        self.head = self.registration = self.branch_lock = None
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
                unsaved(plan, wid, 'worktree:'+wid, 'Worktree with unknown save status')
            return
        self.repo = repo
        require(git(repo, 'rev-parse', '--show-toplevel') == str(repo), 'Unexpected Git checkout')
        common = Path(git(repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        require(exists(common) and common.is_relative_to(host), 'Git metadata outside the recorded mount')
        for refpath in (common/'refs', common/'refs/heads', common/'refs/heads/cx-workflow', common/self.ref):
            exists(refpath)  # Refuse linked or foreign ref storage, including an absent leaf.

        for name in ('packed-refs.lock', 'config.lock'):
            require(not exists(common/name),
                    f'Found Git lock {name}. Wait for Git to finish. If the lock remains, inspect it before retrying.')
        # Only this ended workflow's branch and worktree can lose stale locks.
        # Keep them through preview and all loss confirmations.
        branch_lock = common/(self.ref+'.lock')
        if exists(branch_lock):
            require(branch_lock.is_file(), 'Invalid workflow branch lock. Inspect Git before retrying.')
            self.branch_lock = branch_lock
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
            count = unsaved_commits(repo, self.head, state)
            if count:
                unsaved(plan, wid, 'branch:'+wid+':'+self.head,
                        f"{count} unsaved commit{'s' if count != 1 else ''} on the local branch")
        if self.registration:
            require(self.head and not os.path.lexists(self.location), 'Unexpected host path or missing workflow branch')
            matches = [p for p in children(common/'worktrees') if exists(p/'gitdir') and
                       read(p/'gitdir').strip() == self.location+'/.git']
            require(len(matches) == 1, 'Invalid workflow registration')
            admin = matches[0]
            validate_tree(admin)
            if present:
                link = read(self.tree/'.git').strip()
                require(link == 'gitdir: ' + str(mount/admin.relative_to(host)),
                        'Workflow checkout points to another repository')
                args = ['--git-dir='+str(admin), '--work-tree='+str(self.tree)]
                require(git(repo, *args, 'symbolic-ref', 'HEAD') == self.ref, 'Workflow branch changed')
                # As with git worktree remove, ignored files such as node_modules are no unsaved work.
                changes = git(repo, *args, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none')
                if changes:
                    count = len(changes.split('\n'))
                    unsaved(plan, wid, 'worktree:'+wid, f"{count} changed file{'s' if count != 1 else ''} in the worktree")
        elif present:
            unsaved(plan, wid, 'worktree:'+wid, 'Worktree with unknown save status')

    def remove(self):
        if self.registration:
            git(self.repo, 'worktree', 'remove', '--force', '--force', self.location)
        if self.branch_lock:
            self.branch_lock.unlink(missing_ok=True)
        if self.head:
            git(self.repo, 'update-ref', '--no-deref', '-d', self.ref, self.head)


def service(root, registry, wid, store, *, allow_running=False):
    file = registry/(wid+'.service.json')
    boot = root/'host-service.json' if root else None
    instance = record(boot)['instance'] if boot and exists(boot) else None
    if exists(file):
        row = record(file)
        store_hash = hashlib.sha256(os.fsencode(store)).hexdigest() if store else None
        require(row['id'] == wid and row['container'] == 'cx-workflow-'+row['instance']
                and (not instance or instance == row['instance'])
                and (not store or row.get('store', store_hash) == store_hash),
                'Service identity changed')
        instance = row['instance']
    if not instance:
        require((not boot or not exists(boot)) and not exists(file), 'Missing service instance')
        return None, None, False
    require(re.fullmatch('[a-f0-9]{32}', instance), 'Invalid service instance')
    name = 'cx-workflow-' + instance
    result = command('docker', 'inspect', '--format',
                     '{{.Id}} {{index .Config.Labels "io.cx.workflow.instance"}} {{.State.Running}} {{range .Mounts}}{{if eq .Destination "/cx-env"}}{{json .Source}}{{end}}{{end}}', name)
    if result.returncode == 1 and re.fullmatch(r'(?:Error(?: response from daemon)?: )?No such (?:object|container): '+name, result.stderr.strip(), re.I):
        return instance, None, False
    require(not result.returncode, 'Docker unavailable. Check the Docker service before retrying.')
    cid, label, running, mount = result.stdout.strip().split(' ', 3)
    mounted = json.loads(mount)
    if not store:
        # For a display-only row the mount must still belong to its context.
        context = hashlib.sha256(os.fsencode(registry.parent.parent)+b'\0'+os.fsencode(mounted)).hexdigest()
        require(context == registry.name, 'Container context changed')
    require(HASH.fullmatch(cid) and label == instance and (not store or mounted == str(store)), 'Container identity changed')
    require(running in ('true', 'false'), 'Invalid service status')
    require(allow_running or running == 'false', wid + ' service is running. Wait for exit before deleting.')
    result = command('docker', 'inspect', '--format', '{{json .Config.Cmd}}', cid)
    require(not result.returncode and json.loads(result.stdout) == ['--cx-workflow-service', wid],
            'Cannot verify the workflow container. Inspect Docker before retrying.')
    return instance, cid, running == 'true'


def unresolved_writes(state):
    github = state.get('github') or {}
    intents = [state.get('intent'), github.get('intent'), state.get('issueIntent'), (state.get('preset') or {}).get('intent')]
    return [i for i in intents if i] + [w for w in github.get('writes', [])
                                       if w.get('outcome') not in ('confirmed', 'rejected')]


MARKERS = ('consumer.lock', 'recovery.lock', 'control.json', 'host-restart.json')
PARENT_LOCKS = ('parent-run.lock', 'parent-control.lock', 'parent-notices.lock')
RECORDS = (*MARKERS, *PARENT_LOCKS, 'consumer.flock', 'host-service.json', 'parent.json', 'parent-start.json')


def save(path, data):
    exists(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as output:
        json.dump(data, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(output.name, path)


def held(file):
    if not exists(file):
        return False
    require(file.is_file(), 'Damaged lock. Restore '+file.name+' before retrying.')
    with file.open('rb') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def marked(state, sig=None):
    """Use the runtime's exact worker markers, never a command line or process group."""
    wid = state['id']
    legacy = '/cx-env/workflows/'+wid+'/tmp'
    tmp = state.get('tmpdir', legacy)
    require(tmp in (legacy, '/cx-env/t/'+wid.replace('-', '')), 'Invalid workflow temporary directory')
    markers = {os.fsencode('CX_WORKFLOW_ID='+wid), os.fsencode('TMPDIR='+tmp)}

    def matches(process):
        env = (process/'environ').read_bytes().split(b'\0')
        if not markers.intersection(env):
            return False
        require(not any(v.startswith(b'CX_WORKFLOW_ID=') and v not in markers for v in env),
                'Conflicting worker identity. Check the running processes first.')
        require(int(process.name) not in (1, os.getpid(), os.getppid()),
                'Cannot safely stop the running process. Check the workflow environment.')
        return True

    found = False
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        for attempt in range(5):
            matched = False
            try:
                if process.stat().st_uid != os.getuid():
                    break
                if matches(process):
                    found = matched = True
                    if sig:
                        # A PID can be reused between enumeration and signalling.
                        fd = os.pidfd_open(int(process.name))
                        try:
                            if matches(process):
                                signal.pidfd_send_signal(fd, sig)
                        finally:
                            os.close(fd)
                break
            except (FileNotFoundError, ProcessLookupError):
                break
            except PermissionError:
                if sig and matched:
                    raise
                if attempt < 4:
                    time.sleep(.025)
    return found


def owner_alive(owner):
    """Resolve a recorded container PID through its boot, namespace and start time."""
    if not owner:
        return False
    require(type(owner.get('pid')) is int and owner['pid'] > 0 and owner.get('boot')
            and owner.get('namespace') and owner.get('start'),
            'Incomplete process identity. Check the workflow records before retrying.')
    if owner['boot'] != Path('/proc/sys/kernel/random/boot_id').read_text().strip():
        return False
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            if process.stat().st_uid != os.getuid():
                continue
            fields = (process/'stat').read_text().rsplit(')', 1)[1].split()
            if fields[0] == 'Z' or fields[19] != str(owner['start']):
                continue
            for line in (process/'status').read_text().splitlines():
                if line.startswith('NSpid:') and int(line.split()[-1]) == owner['pid']:
                    if os.readlink(process/'ns/pid') == owner['namespace']:
                        return True
        except (FileNotFoundError, ProcessLookupError):
            continue
    return False


def receiver(root):
    live = any(owner_alive(record(root/name)) for name in PARENT_LOCKS if exists(root/name))
    if exists(root/'parent-start.json'):
        start = record(root/'parent-start.json')
        require(start['workflow'] == root.name, 'Notice receiver startup identity changed.')
        live |= owner_alive(start.get('process'))
    if exists(root/'parent.json'):
        reg = record(root/'parent.json')
        require(reg['workflow'] == root.name, 'Notice receiver identity changed. Check the workflow records.')
        live |= owner_alive(reg.get('receiver')) or owner_alive((reg.get('intent') or {}).get('process'))
    return live


def stop_receiver(root):
    if receiver(root):
        save(root/'parent-stop.json', dict(at=time.time()))
        deadline = time.monotonic()+3
        while receiver(root):
            require(time.monotonic() < deadline, 'Notice receiver still running. Wait for it to exit and retry.')
            time.sleep(.1)
    for name in PARENT_LOCKS:
        if exists(root/name):
            (root/name).unlink()
    if exists(root/'parent.json'):
        reg = record(root/'parent.json')
        # Preserve uncertain sends as evidence. Never restart delivery.
        save(root/'parent.json', dict(reg, receiver=None, status='stopped'))


def needs_end(item):
    state = item['state']
    root = item['store']/'workflows'/item['id']
    return (state['status'] not in ENDED or state.get('consumer') or state.get('watcher')
            or state.get('consumerIdentity') or any(exists(root/n) for n in MARKERS)
            or pending_receiver(root) or marked(state))


def pending_receiver(root):
    if any(exists(root/n) for n in PARENT_LOCKS):
        return True
    if exists(root/'parent.json'):
        reg = record(root/'parent.json')
        if reg.get('receiver') or reg.get('status') not in (
                'finished', 'received', 'response-observed', 'expired', 'stopped'):
            return True
    return receiver(root)


def inspect_end(item):
    wid, store, state = item['id'], item['store'], item['state']
    root = store/'workflows'/wid
    require(state['status'] in ENDED+('ready','running','paused','waiting','waiting-for-user','blocked',
                                      'interrupted','needs-recovery','starting','initializing'),
            'Unknown workflow status. Check state.json before retrying.')
    require(state['worktree'] == '/cx-env/workflows/'+wid+'/worktree', 'Workflow worktree identity changed')
    instance, cid, running = service(root, item['registry'], wid, store, allow_running=True)
    item.update(root=root, instance=instance, container=cid, live=running)
    return (running or held(root/'consumer.flock') or owner_alive(state.get('consumerIdentity'))
            or marked(state) or receiver(root))


def lock_owner_possible(root, pid):
    # Old control locks contain only a PID in the writer's namespace. The
    # host PID alone cannot rule out an in-container control with that PID.
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            if process.stat().st_uid != os.getuid():
                continue
            status = (process/'status').read_text().splitlines()
            ids = next((line.split()[1:] for line in status if line.startswith('NSpid:')), [])
            if not ids or ids[-1] != pid:
                continue
            if (process/'stat').read_text().rsplit(')', 1)[1].split()[0] == 'Z':
                continue
            if process.name == pid:
                return True
            # A namespace-local PID can belong to several different sessions.
            # Commands for another project are never signalled or stopped.
            args = (process/'cmdline').read_bytes().split(b'\0')
            if not args[0] or os.fsencode(root.name) in args:
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue
    return False


def settle(root, stack, *, terminal_only=False):
    if not exists(root/'consumer.flock'):
        (root/'consumer.flock').touch(mode=0o600, exist_ok=False)
    lock(root/'consumer.flock', stack)
    state = record(root/'state.json')
    require(not terminal_only or state['status'] in ENDED, 'Workflow changed. Inspect its status before retrying.')
    require(state['id'] == root.name and not owner_alive(state.get('consumerIdentity')) and not marked(state)
            and not owner_alive((state.get('active') or {}).get('group')),
            'A workflow process is still running. Wait for it to exit and retry.')
    stale_guard = None
    for name in ('consumer.lock', 'recovery.lock'):
        if exists(root/name):
            if name == 'recovery.lock':
                stale_guard = (root/name).stat()
            pid = read(root/name, 64).strip()
            require(pid.isdigit() and int(pid) > 0, 'Damaged '+name+'. Inspect the workflow records before retrying.')
            # A bare PID has no birth time. Refuse an ambiguous live owner.
            verified = name == 'consumer.lock' and (state.get('consumerIdentity') or {}).get('pid') == int(pid)
            require(verified or not lock_owner_possible(root, pid),
                    'Cannot verify the owner of '+name+'. Check the process and retry.')
    # Exclude concurrent controls using the same guard as the runtime.
    guard = root/'recovery.lock'
    with tempfile.NamedTemporaryFile(dir=root, mode='w') as output:
        output.write(str(os.getpid()))
        output.flush()
        os.fsync(output.fileno())
        if stale_guard:
            require(os.path.samestat(guard.stat(), stale_guard), 'Control lock changed. Review deletion again.')
            guard.unlink()
        try:
            guard.hardlink_to(output.name)
        except FileExistsError:
            raise ValueError('Workflow control is busy. Wait for it to finish and retry.') from None
        try:
            require(record(root/'state.json') == state, 'Workflow changed. Review deletion again.')
            return save_end(root, state)
        finally:
            guard.unlink()


def save_end(root, state):
    if state['status'] not in ENDED:
        at = datetime.now(timezone.utc).isoformat()
        events = root/'events.jsonl'
        exists(events)
        with os.fdopen(os.open(events, os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600), 'w') as log:
            info = os.fstat(log.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'Unsafe workflow journal')
            log.write(json.dumps(dict(kind='cancelled-for-deletion', at=at, previousStatus=state['status']))+'\n')
            log.flush()
            os.fsync(log.fileno())
        state.update(status='cancelled', updated=at, cancelRequested=True, requestedControl='cancel',
                     interruptedAction=state.get('active'), active=None)
        for row in state.get('sessions', []):
            if row.get('status') in ('running','starting'):
                row['status'] = 'cancelled'
        if state.get('issueReport'):
            state['issueReport']['outcome'] = 'cancelled'
            state['report'] = json.dumps(state['issueReport'])
    # Keep the recorded PID generation until its matching marker is gone.
    (root/'consumer.lock').unlink(missing_ok=True)
    state.update(consumer=None, watcher=None)
    state.pop('consumerIdentity', None)
    save(root/'state.json', state)
    for name in ('control.json', 'host-restart.json'):
        if exists(root/name):
            (root/name).unlink()
    return state


def recover_ended(root, registry, cleanup_only):
    with contextlib.ExitStack() as locks:
        state = settle(root, locks, terminal_only=True)
        if cleanup_only:
            require(not state.get('active') and not unresolved_writes(state),
                    'Unresolved action or GitHub write. Check the outcome before releasing history.')
            home = registry.parent.parent
            context = hashlib.sha256(os.fsencode(home)+b'\0'+os.fsencode(root.parent.parent)).hexdigest()
            require(registry.name == context and registry.parent.name == 'workflows',
                    'Cannot verify the history store. Check the workflow project.')
            agent = state['brief']['platform']
            require(agent in ('codex', 'claude'), 'Invalid workflow assistant')
            participants = {(agent, identity(row['id'])) for row in state.get('sessions', []) if row.get('id')}
            item = dict(agent=agent, participants=participants, claims=[])
            history = home/'history'/agent
            claim_files(history, agent, {root.name: item}, participants, root.parents[2])
            release(history, item)
        return state


def end_workflows(items, batches, stack):
    for item in items:
        current = record(item['root']/'state.json')
        require(current['id'] == item['id'] and current.get('startingSession') == item['starter']
                and current.get('batchId') == item['state'].get('batchId')
                and current['brief']['platform'] == item['agent'],
                'Workflow changed. Review deletion again.')
    for batch in batches:
        save(batch/'cancel.json', dict(at=datetime.now(timezone.utc).isoformat()))
    for item in items:
        root = item['root']
        if item['state']['status'] not in ENDED:
            save(root/'control.json', dict(action='cancel'))
    deadline = time.monotonic()+3
    for item in items:
        root, wid = item['root'], item['id']
        while time.monotonic() < deadline and (held(root/'consumer.flock') or
                (item['live'] and record(root/'state.json')['status'] not in ENDED)):
            time.sleep(.1)
        if item['live']:
            _, cid, running = service(root, item['registry'], wid, item['store'], allow_running=True)
            require(not cid or cid == item['container'], 'Workflow container changed. Review deletion again.')
            if running:
                command('docker', 'stop', '--time', '3', cid)
        service(root, item['registry'], wid, item['store'])
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if not marked(item['state'], sig):
                break
            until = time.monotonic()+1
            while time.monotonic() < until and marked(item['state']):
                time.sleep(.05)
        stop_receiver(root)
        state = settle(root, stack)
        display = item['registry']/(wid+'.json')
        if exists(display):
            data = record(display)
            require(data['id'] == wid, 'Workflow display changed. Check the remaining records.')
            save(display, dict(data, status=state['status'], summary='Workflow ended', recovery='',
                               reportedAt=state.get('updated'), phase='', action=None))
    for batch in batches:
        deadline = time.monotonic()+4
        while held(batch/'consumer.lock'):
            require(time.monotonic() < deadline, 'Batch is still ending. Wait and retry the same deletion.')
            time.sleep(.1)
        stop_receiver(batch)
        data = record(batch/'state.json')
        require(data['id'] == batch.name, 'Batch changed. Check its members and retry.')
        save(batch/'state.json', dict(data, status='cancelled'))


def parent_idle(root):
    for name in PARENT_LOCKS:
        require(not exists(root/name), 'Parent delivery is busy. Inspect cx-workflow parent status '+root.name)
    if exists(root/'parent.json'):
        registration = record(root/'parent.json')
        require(registration['workflow'] == root.name and not registration.get('receiver')
                and registration.get('status') in ('finished', 'received', 'response-observed', 'expired', 'stopped'),
                'Check parent delivery before deleting. Inspect cx-workflow parent status '+root.name+
                ' and reconcile uncertain sends before stopping or recovering the receiver.')


def review_writes(state, wid, plan):
    # An ended local step cannot continue once the service, locks and
    # processes are gone. Remote writes can still have lasting effects.
    for write in unresolved_writes(state):
        require(plan is not None, wid+' has an uncertain GitHub write. Review the workflow before deleting its participants.')
        kind = write.get('kind', '')
        name = kind if re.fullmatch('[a-z-]{1,40}', kind) else 'write'
        digest = hashlib.sha256(json.dumps(write, sort_keys=True).encode()).hexdigest()[:16]
        hint = 'check GitHub first, CX will never repeat it'
        if name == 'merge':
            hint = 'GitHub may still merge it, check GitHub first'
        unsaved(plan, wid, 'github:'+wid+':'+digest,
                'the local record of an uncertain GitHub '+name+' ('+hint+')')


def idle(state, root, plan=None):
    wid = state['id']
    parent_idle(root)
    review_writes(state, wid, plan)
    require(not state.get('consumer') and not state.get('consumerIdentity') and not state.get('watcher') and
            not any(exists(root/name) for name in MARKERS),
            wid + ' is busy. Wait for the workflow to stop and retry.')
    if plan is None:
        require(not marked(state), wid+' still has a running process')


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
            if root:
                refuse_linked(root, 'state.json')
            state = record(root/'state.json') if root and exists(root/'state.json') else None
            if state is None and display is None:
                raise ValueError(wid+' has no readable workflow state')
            source = state if state is not None else display
            # Sessions shows an older queue below the conversation that handed it over. The selection has to be the same.
            queue = None if source.get('startingSession') else queue_session(home, str(source.get('batchId')))
            if (wid != target and not source.get('startingSession') and not source.get('sessions')
                    and not (display or {}).get('startingSession') and not queue):
                continue
            agent = state['brief']['platform'] if state else display['platform']
            starter = source.get('startingSession')
            below = starter or (queue[1] if queue and queue[0] == agent else None)
            require(source['id'] == wid and agent in ('codex', 'claude'), 'Invalid workflow identity')
            if starter is not None:
                identity(starter)
            binding = source.get('identity') or {}
            require(binding.get('workflowContext', context) == context and binding.get('platform', agent) == agent,
                    'Workflow does not belong to this CX context')
            if display and state:
                require(agent == display['platform'] and starter == display.get('startingSession'), 'Inconsistent workflow origin')
            sessions = state.get('sessions', []) if state else []
            rows = projected_sessions(sessions, agent)
            require(len(rows) == len(sessions), 'Invalid workflow participants')
            require(all(r.get('role') in ('coordinator', 'implementer', 'reviewer', 'acceptance', 'worker', 'subagent')
                        for r in rows if r.get('id')), 'Unrecognized workflow participant role')
            participants = {(agent, r['id']) for r in rows if r.get('id')}
            if state and state.get('coordinator'):
                coordinator = identity(state['coordinator'])
                require(not sessions or any(r.get('id') == coordinator and r.get('role') == 'coordinator' for r in rows),
                        'Workflow coordinator does not match its participants')
                participants.add((agent, coordinator))
            if state and display and 'sessions' in display:
                shown = {(agent, r['id']) for r in projected_sessions(display['sessions'], agent) if r.get('id')}
                require(shown <= participants, 'Inconsistent workflow participants')
            workflows[wid] = dict(id=wid, context=context, registry=registry, store=store, state=state,
                                  agent=agent, starter=starter, below=below, participants=participants, display=display)
    return workflows


class History:
    """One helper per selection. The history store determines the assistant."""

    def __init__(self, agent):
        self.agent = agent
        self.process = None
        self.expected = {}

    def close(self):
        if self.process:
            process, self.process = self.process, None
            process.stdin.close()
            process.stdout.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def exchange(self, op, **params):
        if self.process is None:
            args = [CX, 'sessions', 'history-batch']
            if self.agent:
                args += ['--agent', self.agent]
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        process = self.process
        failure = 'History helper unavailable. Check Docker and inspect history. Outcome unknown, no automatic retry.'
        try:
            process.stdin.write((json.dumps(dict(op=op, **params))+'\n').encode())
            process.stdin.flush()
        except BrokenPipeError:
            raise ValueError(failure) from None
        deadline = time.monotonic()+120
        line = bytearray()
        while not line.endswith(b'\n'):
            require(select.select([process.stdout], [], [], max(0, deadline-time.monotonic()))[0], failure)
            chunk = os.read(process.stdout.fileno(), 65536)
            require(chunk and len(line)+len(chunk) <= 4*1024*1024, failure)
            line.extend(chunk)
        reply = json.loads(line)
        if 'error' in reply:
            raise ValueError(reply['error']+' No automatic retry.')
        require(reply.get('id') == params.get('id') and reply.get('op') == op, failure)
        return reply

    def native(self, agent, sid, check=False):
        if check:
            result = self.exchange('check', agent=agent, id=sid)['result']
            if result:
                self.expected[result['agent'], sid] = result['ids']
            return result
        reply = self.exchange('remove', agent=agent, id=sid, expected=self.expected[agent, sid])
        require(reply['result'] == agent, 'Unknown history outcome. Inspect before retrying.')
        return reply['queued']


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


def service_directories(registry, instance):
    ssh = registry.parent/('ssh-'+instance)
    if exists(ssh):
        require(ssh.is_dir(), 'Unsafe workflow SSH directory')
        for child in children(ssh):
            require(child.name in ('bridge', 'files') and exists(child) and child.is_dir() and not children(child),
                    'Unsafe workflow SSH mount')
    return [registry/('watch-'+instance), ssh]


def preflight_workflow(home, item, plan, stack, batches, whole):
    wid, store, registry = item['id'], item['store'], item['registry']
    root = store/'workflows'/wid if store else None
    state = item['state']
    # Retain the visible JSON until every sidecar, including partial writes
    # and the output tail, has been removed. Never recurse into a sidecar.
    sidecars = [p for p in children(registry) if p.name.startswith(wid+'.') and p.name != wid+'.json']
    for file in sidecars:
        require(exists(file) and file.is_file(), 'Unsafe workflow display file')
    item.update(root=root, files=[], claims=[], sidecars=sidecars)
    if state is None:
        require(not root or not exists(root) or (root.is_dir() and not children(root)),
                wid+' has no readable state. Restore it before deleting.')
        instance, item['container'], _ = service(root, registry, wid, store)
        item['instance'] = instance
        if instance:
            for directory in service_directories(registry, instance):
                validate_tree(directory)
                item['files'].append(directory)
        action = ('Remove the verified stopped container and leftover display files.'
                  if item['container'] else 'Remove only the leftover display files.')
        plan['warnings'].append(wid[:8]+': workflow records are gone. '+action)
        return
    status = state['status']
    require(status in ENDED, wid+' changed. Review deletion again.')
    idle(state, root, plan)
    walk_workflow(root, remove=False)
    if exists(root/'consumer.flock'):
        lock(root/'consumer.flock', stack)
    if state.get('batchId'):
        batch = root.parent/'batches'/identity(state['batchId'])
        retry = (item['display'] or {}).get('deleting') is True
        require(exists(batch) or retry, 'Missing batch record. Restore it before deleting.')
        if batch not in batches and exists(batch):
            if batch in whole:
                for name in ('consumer.lock', 'handoff.lock'):
                    if exists(batch/name):
                        lock(batch/name, stack)
                parent_idle(batch)
            if exists(batch/'state.json'):
                data = record(batch/'state.json')
                binding = data.get('identity') or {}
                require(binding.get('workflowContext', item['context']) == item['context']
                        and binding.get('platform', item['agent']) == item['agent'], 'Batch context mismatch')
                batches[batch] = data
            else:
                require(not children(batch) and retry, 'Missing batch record')
                item['empty_batch'] = batch
        if batch in batches:
            data = batches[batch]
            if batch not in whole:
                item['retained_batch'] = batch
            require(data['id'] == batch.name and data.get('startingSession') == item['starter']
                    and (any(row.get('workflowId') == wid for row in data['plan']) or
                         status in ('failed', 'cancelled') and any(row.get('issue') == state['brief'].get('github', {}).get('issue')
                                                                   for row in data['plan'])), 'Batch membership mismatch')
    instance, item['container'], _ = service(root, registry, wid, store)
    item['instance'] = instance
    item['project'] = project_for(home, item)
    item['checkout'] = Checkout(store, item['project'], state, plan)
    files = []
    if item.get('empty_batch'):
        files.append(item['empty_batch'])
    if instance:
        files.extend(service_directories(registry, instance))
    short = wid.replace('-', '')
    if state.get('tmpdir') == '/cx-env/t/'+short:
        temporary = store/'t'/short
        if exists(temporary):
            require(temporary.is_dir(), 'Unsafe workflow temporary directory')
            walk_owned(None, temporary, remove=False, links=True, root=temporary, entry=str(temporary))
            item['temporary'] = temporary
    for file in children(root.parent):
        if re.fullmatch('task-[a-f0-9]{64}', file.name) and read(file, 4096) == wid:
            files.append(file)
    # The merge scheduler consults the previous owner's state on its next
    # acquisition. Retire only our own pointer under its persistent flock.
    repository = (state['brief'].get('github') or {}).get('repository')
    if repository:
        owner = root.parent/('merge-'+hashlib.sha256(repository.lower().encode()).hexdigest())
        if exists(owner) and record(owner)['id'] == wid:
            lock(owner.with_suffix('.lock'), stack)
            require(record(owner)['id'] == wid, 'Merge ownership changed. Recheck the workflow.')
            files.append(owner)
    for file in files:
        validate_tree(file)
    item['files'] = files


def check_gate(directory, *, recover=False):
    # Only links to the locked release file identify recoverable gates.
    # Native ownership changes and launcher reconciliation still use directories.
    gates = [(directory/'.mutation', 'History ownership is busy. Reconcile it before deletion.')]
    if directory.parent.name == 'claude':
        gates.append((directory.parent/'cx-delete-lock', 'Claude history cleanup is busy'))
    pending = [(gate, busy) for gate, busy in gates if exists(gate)]
    if not pending:
        return
    marker = directory/'.release.lock'
    with contextlib.ExitStack() as stack:
        require(exists(marker), pending[0][1])
        lock(marker, stack)
        for gate, busy in pending:
            require(exists(gate) and gate.is_file() and gate.samefile(marker), busy)
        if recover:
            for gate, _ in reversed(pending):
                gate.unlink()


def wait_for_starts(history, agent, selected, conversations, environment):
    # A startup may publish new claims. Rescan the directory after each wait
    # before collecting any claims for release. Starts that cannot create one
    # of these conversations need no wait.
    directory, unrelated = history/'cx-workflow-owned', set()
    ids = [sid for cli, sid in conversations if cli == agent]
    deadline = time.monotonic()+15
    while True:
        files = children(directory)
        starts = {}
        for file in files:
            if file.suffix != '.starting' or file in unrelated:
                continue
            identity(file.stem)
            try:
                claim = record(file)
                owner = identity(claim['workflowId'])
                if owner not in selected and unrelated_start(history, agent, ids, file, environment):
                    unrelated.add(file)
                    continue
            except (FileNotFoundError, ValueError):
                if exists(file):
                    raise
                # The marker disappeared during the read. Refresh the claims.
                require(time.monotonic() < deadline, 'Workflow ownership changed. Try again.')
                break
            if owner not in selected:
                require(time.monotonic() < deadline,
                        f'Workflow {owner} is starting a conversation. Try again in a moment. '
                        f'If this stays, run: cx workflows status {owner}')
                time.sleep(.1)
                break
            starts[file] = claim
        else:
            check_gate(directory)
            return files, starts


def claim_files(history, agent, selected, conversations, environment):
    directory = history/'cx-workflow-owned'
    if exists(directory):
        require(directory.is_dir() and not directory.stat().st_mode & 0o077, 'Unsafe workflow ownership directory')
    files, starts = wait_for_starts(history, agent, selected, conversations, environment)
    for file in files:
        if file.suffix != '.json' and file not in starts:
            continue
        claim = starts[file] if file in starts else record(file)
        owner = identity(claim['workflowId'])
        if file.suffix == '.json':
            key = agent, identity(file.stem)
            if key not in conversations and owner not in selected:
                continue
            require(owner in selected and key in selected[owner]['participants'] and
                    claim['agent'] == agent and claim['id'] == file.stem, 'Workflow ownership mismatch. Inspect claims before deleting.')
        require(selected[owner]['agent'] == agent, 'Wrong history owner')
        selected[owner]['claims'].append((file, claim))
    if agent == 'claude':
        exists(history/'cx-live')
        for pending in children(history/'cx-pending-delete'):
            if pending.suffix == '.json' and UUID.fullmatch(pending.stem):
                require(record(pending).get('id') == pending.stem, 'Invalid queued Claude deletion')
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
    marker = gate.parent/'.release.lock'
    if not exists(marker):
        marker.touch(mode=0o600, exist_ok=False)
    with contextlib.ExitStack() as stack:
        lock(marker, stack)
        # Publish an already locked gate atomically, excluding native mkdir.
        gate.hardlink_to(marker)
        try:
            for file, expected in item['claims']:
                require(record(file) == expected, 'Ownership changed. Recheck before deleting.')
            for file, expected in item['claims']:
                file.unlink()
        finally:
            gate.unlink()


def orphaned_queues(home, selected, workflows, whole):
    """The queues that have nothing left after this deletion."""
    batch_of = lambda item: (item['state'] or item['display'] or {}).get('batchId')
    found = {batch.name for batch in whole}
    for item in selected.values():  # Without its environment, a batch has no files that could say so.
        batch = batch_of(item)
        if (isinstance(batch, str) and UUID.fullmatch(batch) and not any(batch_of(other) == batch for i, other in workflows.items() if i not in selected)
                and not (item['store'] and exists(item['store']/'workflows'/'batches'/batch))):
            found.add(batch)
    for file in children(home/'supervisor') if exists(home/'supervisor') else ():
        if file.suffix != '.json' or not UUID.fullmatch(file.stem):
            continue
        with contextlib.suppress(OSError, ValueError, TypeError):  # A damaged one belongs to nobody for sure.
            queue = record(file)
            members = queue.get('workflows')
            if queue.get('kind') == 'workflows' and queue.get('active') and isinstance(members, list) and set(members) & set(selected):
                left = {i for i in members if i not in selected}
                if not any(exists(item['registry']/(i+'.json')) or item['store'] and exists(item['store']/'workflows'/i) for i in left for item in selected.values()):
                    found.add(file.stem)
    return sorted(found)


def release_queue(home, identity, patience=30):
    """Tell the supervisor that a queue was deleted. Otherwise, it would report again and again that it cannot find it."""
    file = home/'supervisor'/(identity+'.json')
    if not exists(file):
        return True
    from cx_supervisor import Problem, Store
    try:
        store, deadline = Store(home), time.monotonic()+patience
        with open(os.open(store.root/(identity+'.lock'), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+') as gate:
            while True:  # The supervisor holds it during a look.
                try:
                    fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(.2)
            queue = store.read(file.name)
            if queue.get('active'):
                queue.update(active=False, places=None)
                store.event(queue, 'stopped', by='deletion')
                store.write(file.name, queue)
    except (OSError, ValueError, AttributeError, TypeError, KeyError, Problem):
        return False  # The work is ended already. A damaged record of the supervisor must not stop the deletion halfway.
    return True


def mark_deleting(item):
    # Preserve a retry row even for a workflow whose projection was missing.
    wid = item['id']
    display = item['registry']/(wid+'.json')
    data = item['display'] or dict(schema=1, context=item['context'], platform=item['agent'], id=wid,
                                   title=label(item), updated=0, status=item['state']['status'], sessions=[],
                                   startingSession=item['starter'])
    temporary = display.with_suffix('.deleting')
    if exists(temporary):
        temporary.unlink()
    with os.fdopen(os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as output:
        json.dump(dict(data, deleting=True), output)
    temporary.replace(display)


def cleanup_records(item):
    root, wid = item['root'], item['id']
    display = item['registry']/(wid+'.json')
    if item.get('retained_batch'):
        # The live scheduler exclusively owns the plan. A durable receipt
        # distinguishes deliberate removal from a missing or interrupted child.
        batch = item['retained_batch']
        state = item['state']
        count = state.get('measuredTokens')
        if count is None:
            count = sum((role.get('input') or 0)+(role.get('output') or 0)
                        for role in state.get('measurements', {}).values())
        save(batch/('removed-'+wid+'.json'), dict(id=wid, batchId=batch.name, tokens=count))
    if item.get('temporary') and exists(item['temporary']):
        walk_owned(None, item['temporary'], remove=True, links=True)
    for file in item['files']:
        if file.name.startswith('task-') and exists(file):
            require(read(file, 4096) == wid, 'Task ownership changed. Review the workflow again.')
        remove_tree(file)
    if item['state']:
        walk_workflow(root, remove=True)
        (root/'state.json').unlink()
    if root and exists(root):
        root.rmdir()
    for file in item['sidecars']:
        file.unlink(missing_ok=True)
    display.unlink()


def companions(home, key):
    path = ConversationFile(home, *key).path
    exists(path.parent)
    # A start that was killed can leave more files, such as a scratch copy
    # with the suffix .restore. The two that make a retry possible go last.
    files = sorted(path.parent.glob(path.stem+'.*'), key=lambda file: (file.suffix == '.deleting', file == path))
    for file in [home/'history'/key[0]/'cx-names'/(key[1]+'.json'), *files]:
        if exists(file):
            require(file.is_file(), 'Unsafe conversation metadata')
            yield file


def metadata(home, conversations, stack, idle_discord, discord_action=None):
    files = {}
    exists(home/'conversations')
    active = {(row['agent'], row['conversation']) for row in launches(home/'conversations') if row['running']}
    for key in conversations:
        require(key not in active, 'This conversation is open in a terminal. Close it first.')
        conversation = ConversationFile(home, *key)
        path = conversation.path
        if exists(path) and key not in idle_discord:
            # An idle phone assistant can retain the lock between turns. Ask
            # the bot to close it, then always take the lock before removal.
            if (discord_action and exists(home/'discord/control.sock') and conversation.locked()
                    and conversation.read().get('holder') == 'discord'):
                reply = command(sys.executable, '-B', CX.with_name('cx-discord.py'), 'idle', home, *key, discord_action)
                require(not reply.returncode, 'A Discord conversation is busy. Finish its messages and questions first.')
                if discord_action == 'check':
                    idle_discord.add(key)
            if key not in idle_discord:
                lock(path, stack)
        files[key] = list(companions(home, key))
    return files


def finish_interrupted(home, helper, notice):
    # Only revisit previously confirmed deletions. A marker alone never proves
    # that native deletion succeeded, and a failed check must leave it intact.
    with contextlib.ExitStack() as stack:
        helpers = {helper.agent: helper}
        for marker in (home/'conversations').glob('*.deleting'):
            cli, _, child = marker.stem.partition('-')
            if cli not in ('codex', 'claude') or not UUID.fullmatch(child):
                continue
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError), contextlib.ExitStack() as locks:
                key = cli, child
                files = metadata(home, [key], locks, set())[key]
                if marker not in files:
                    continue
                if helper.agent and cli not in helpers:
                    helpers[cli] = stack.enter_context(contextlib.closing(History(cli)))
                if helpers.get(cli, helper).native(cli, child, True) is None:
                    notice(marker.stem)
                    for file in files:
                        file.unlink(missing_ok=True)


def plan_deletion(home, environment, request, stack, helper):
    native = helper.native
    wid = request.get('workflow')
    sid = identity(request['id'])
    agent = request.get('agent')
    require(agent in (None, 'codex', 'claude'), 'Invalid assistant')
    workflows = discover(home, environment, sid if wid else None)
    plan = dict(workflows=[], conversations=[], warnings=[], unsaved=[], descriptions={}, running=[])
    main = set()
    retry = False
    if wid:
        require(sid in workflows and request.get('context', workflows[sid]['context']) == workflows[sid]['context'],
                'Workflow unavailable. Check its full ID and environment store.')
        selected = {sid: workflows[sid]}
        require(not agent or agent == workflows[sid]['agent'], 'Workflow assistant changed')
        agent = helper.agent = workflows[sid]['agent']
    else:
        result = native(agent, sid, True)
        if result is None:
            matches = [cli for cli in ('codex', 'claude') if (not agent or cli == agent)
                       and any(companions(home, (cli, sid)))]
            require(matches, 'Unknown starting conversation')
            require(len(matches) == 1, 'Specify --agent codex or --agent claude.')
            agent = matches[0]
            main = {(agent, sid)}
            require(all((w['agent'], w['below']) not in main for w in workflows.values()),
                    'Remove the remaining workflow separately first.')
            selected = {}
            retry = True
            plan['warnings'].append('History already removed. Finish removing leftover conversation files.')
        else:
            require(result['agent'] in ('codex', 'claude') and (not agent or result['agent'] == agent)
                    and sid in result['ids'], 'History identity mismatch')
            agent = result['agent']
            main = {(agent, identity(i)) for i in result['ids']}
            selected = {i: w for i, w in sorted(workflows.items()) if (w['agent'], w['below']) in main}
    plan['workflows'] = list(selected)
    plan['main'] = [list(key) for key in sorted(main)]
    plan['labels'] = {i: label(w) for i, w in selected.items()}
    conversations = main.union(*(w['participants'] for w in selected.values()))
    require(not selected or not command('docker', 'info', '--format', '{{.ServerVersion}}').returncode,
            'Docker unavailable. Check the Docker service before retrying.')
    plan['contexts'] = {i: w['context'] for i, w in selected.items()}
    ending = []
    whole, stopping = set(), set()
    for item in selected.values():
        state, wid_selected = item['state'], item['id']
        if not state:
            continue
        root = item['store']/'workflows'/wid_selected
        refuse_linked(root, *RECORDS)
        batch_end = False
        if state.get('batchId'):
            batch = root.parent/'batches'/identity(state['batchId'])
            if exists(batch/'state.json'):
                data = record(batch/'state.json')
                require(data['id'] == batch.name and data.get('startingSession') == item['starter']
                        and (data.get('identity') or {}).get('workflowContext', item['context']) == item['context'],
                        'Batch identity changed. Inspect the workflow records.')
                members = {identity(row['workflowId']) for row in data['plan'] if row.get('workflowId')}
                require(wid_selected in members or state['status'] in ('cancelled','failed'), 'Batch membership mismatch')
                queued = any(not row.get('workflowId') and row.get('outcome') in ('pending','running')
                             for row in data['plan'])
                retained = any(i not in selected and (other['state'] or {}).get('batchId') == batch.name
                               for i, other in workflows.items())
                if (not retained and not (wid and queued)
                        and all(i in selected or not exists(root.parent/i) for i in members)):
                    whole.add(batch)
                    batch_end = data['status'] not in ('cancelled','finished','completed') or pending_receiver(batch)
            else:
                require((item['display'] or {}).get('deleting'), 'Missing batch record. Restore it before deleting.')
        required = needs_end(item) or batch_end
        if not required and (exists(root/'host-service.json') or exists(item['registry']/(wid_selected+'.service.json'))):
            required = service(root, item['registry'], wid_selected, item['store'], allow_running=True)[2]
        if required:
            refuse_linked(root, 'events.jsonl', 'parent-stop.json')
            live = inspect_end(item)
            if batch_end:
                stopping.add(batch)
                live |= held(batch/'consumer.lock') or receiver(batch)
            ending.append(item)
            plan['running'].append(dict(id=wid_selected, live=live))
            if state['status'] not in ENDED:
                plan['labels'][wid_selected] += ' (open)'
    for item in selected.values():
        existing = item['existing'] = {}
        item['owned'] = set(item['participants'])
        for cli, child in sorted(item['participants']):
            if not exists(home/'history'/cli):
                continue
            found = native(cli, child, True)
            if found:
                require(found['agent'] == cli and child in found['ids'], 'Workflow history identity mismatch')
                existing[cli, child] = found['ids']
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
    require(not owned.intersection(main) and all((w['agent'], w['below']) not in owned for w in workflows.values()),
            'Starting conversation overlaps workflow participants')
    plan['conversations'] = [list(key) for key in sorted(conversations)]
    # An idle Discord driver can keep its own lock during the preview only.
    # The removal request must acquire every lock after the bot closes it.
    idle_discord = {tuple(key) for key in request.get('idleDiscord', [])} if request.get('op') == 'plan' else set()
    files = metadata(home, conversations, stack, idle_discord, 'check')
    discord = home/'discord'
    notify = exists(discord) and exists(discord/'state.json')
    if notify:
        require(discord.is_dir() and not discord.stat().st_mode & 0o077, 'Unsafe Discord store')
        require(os.access(discord, os.W_OK), 'Cannot save Discord cleanup requests')
        notices = ['workflow-'+wid for wid in selected] + [cli+'-'+child for cli, child in conversations]
        for key in notices:
            receipt = discord/('deleted-'+key)
            require(not exists(receipt) or receipt.is_file(), 'Unsafe Discord cleanup request')
        for channel in record(discord/'state.json').get('channels', {}).values():
            if (channel.get('agent'), channel.get('id')) in conversations:
                require(not channel.get('pending'), 'A Discord message is pending. Resolve delivery before deletion.')

    if ending:
        plan['warnings'].append('End open workflows and delete this selection? Workflows stay ended even if you keep work later.')
        return plan, lambda: end_workflows(ending, stopping, stack)
    batches = {}
    for item in selected.values():
        preflight_workflow(home, item, plan, stack, batches, whole)
    for batch, data in batches.items():
        if batch in whole:
            require(all(not row.get('workflowId') or row['workflowId'] in selected or
                        not exists(batch.parent.parent/identity(row['workflowId'])) for row in data['plan']),
                    'The batch changed. Review deletion again.')
            validate_tree(batch)
            members = [item for item in selected.values() if (item['state'] or {}).get('batchId') == batch.name]
            review_writes(data, members[-1]['id'], plan)
            members[-1]['files'].append(batch)
    histories = []
    for cli in {k[0] for k in conversations} | {w['agent'] for w in selected.values()}:
        history = home/'history'/cli
        if exists(history):
            claim_files(history, cli, owners, conversations, environment)
            histories.append(history)

    def notice(key):
        if notify:
            file = discord/('deleted-'+key)
            if not exists(file):
                with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w'):
                    pass

    def cleanup_claude():
        helper.exchange('cleanup')

    def mark_companions(keys):
        # Native descendants may be absent from workflow records and become
        # undiscoverable as soon as their parent is deleted.
        for key in keys:
            marker = ConversationFile(home, *key).path.with_suffix('.deleting')
            if marker not in files[key]:
                marker.parent.mkdir(mode=0o700, exist_ok=True)
                marker.touch(mode=0o600, exist_ok=False)
                files[key].append(marker)

    def execute():
        # Only after consent. The second pass always acquires every deferred
        # lock and collects scratch files created while closing the driver.
        if idle_discord:
            files.update(metadata(home, idle_discord, stack, set(), 'close'))
        deferred = False
        for item in owners.values():
            root = item['store']/'workflows'/item['id']
            require(record(root/'state.json') == item['state'] and not marked(item['state']),
                    'Workflow changed. Review deletion again.')
        for item in selected.values():
            root = item['root']
            if item['state'] is None:
                require(record(item['registry']/(item['id']+'.json')) == item['display']
                        and (not root or not children(root)), 'Workflow changed. Review deletion again.')
            instance, current, _ = service(root, item['registry'], item['id'], item['store'])
            require(instance == item['instance'], 'Workflow receipt changed. Review deletion again.')
            require(not current or current == item['container'], 'Workflow service changed. Review deletion again.')
            item['container'] = current
        for history in histories:
            check_gate(history/'cx-workflow-owned', recover=True)
        for item in selected.values():
            if item['state']:
                mark_deleting(item)
        left = [f'CX still looks after the deleted queue {name[:8]}. Run: cx workflows supervise {name[:8]} --stop'
                for name in orphaned_queues(home, selected, workflows, whole) if not release_queue(home, name)]
        for item in owners.values():
            if item['id'] not in selected or any(file.suffix == '.starting' for file, _ in item['claims']):
                release(home/'history'/item['agent'], item)
                item['claims'] = []
        for item in selected.values():
            release(home/'history'/item['agent'], item)
            mark_companions(item['owned'])
            # Native Codex deletion includes descendants. Delete larger families
            # first and never send a second RPC for one of their members.
            removed = set()
            for (cli, child), descendants in sorted(item['existing'].items(), key=lambda pair: -len(pair[1])):
                if child not in removed:
                    deferred |= native(cli, child)
                    removed.update(descendants)
            if item['state']:
                # Native cleanup may take time. Never unregister a checkout
                # whose owner, commit or unsaved-work requirements changed.
                current = dict(unsaved=[], warnings=[], descriptions={}, labels=plan['labels'])
                checkout = Checkout(item['store'], item['project'], item['state'], current)
                previous = item['checkout']
                require((checkout.head, checkout.registration) == (previous.head, previous.registration)
                        and current['descriptions'].items() <= plan['descriptions'].items()
                        and set(current['warnings']).issubset(plan['warnings']),
                        'Git state changed. Inspect the remaining workflow before retrying.')
                checkout.remove()
            if item['container']:
                require(not command('docker', 'rm', item['container']).returncode, 'Container removal failed. Inspect and retry.')
            notice('workflow-'+item['id'])
            for cli, child in item['owned']:
                notice(cli+'-'+child)
                for file in files[cli, child]:
                    file.unlink(missing_ok=True)
            cleanup_records(item)
        if owners and any(w['agent'] == 'claude' for w in owners.values()) and exists(home/'history'/'claude'):
            cleanup_claude()
        if not wid:
            if not retry:
                mark_companions(main)
                deferred |= native(agent, sid)
            for cli, child in main:
                notice(cli+'-'+child)
                for file in files[cli, child]:
                    file.unlink(missing_ok=True)
        finish_interrupted(home, helper, notice)
        if agent == 'claude':
            # Launcher lease recovery checks all writable Docker mounts. Let
            # the helper exit first so its own mount cannot count as a writer.
            live = home/'history/claude/cx-live'
            if (owners or conversations) and children(live):
                helper.close()
                require(not command(CX, 'sessions', 'cleanup-claude', '--agent', 'claude').returncode,
                        'Inspect queued Claude cleanup before retrying.')
            if deferred:
                pending = home/'history/claude/cx-pending-delete'
                deferred = any(exists(pending/(child+'.json')) for _, child in conversations)
        return dict(deferred=deferred, warnings=plan['warnings'] + left, left=left)

    return plan, execute


def summary(plan, interactive):
    chats, runs = len(plan['conversations']), len(plan['workflows'])
    return [f"Delete {chats} conversation{'s' if chats != 1 else ''} and {runs} workflow{'s' if runs != 1 else ''}?",
            *plan['labels'].values(), *plan['warnings'],
            *(plan['descriptions'][item]+('' if interactive else ' requires --discard '+item) for item in plan['unsaved'])]


def handle(home, environment, request, ui):
    require(not os.environ.get('CX_CODEX_HOME'), 'Session removal supports managed history only. Unset CX_CODEX_HOME first.')
    with contextlib.closing(History(request.get('agent'))) as helper:
        return confirm(home, environment, request, ui, helper)


def confirm(home, environment, request, ui, helper, ended=None):
    with contextlib.ExitStack() as stack:
        plan, execute = plan_deletion(home, environment, request, stack, helper)
        if ui and request['op'] == 'plan':
            return plan
        if ended:
            require(not plan['running'] and plan['contexts'] == ended['contexts']
                    and plan['workflows'] == ended['workflows'] and plan['main'] == ended['main'],
                    'Workflows changed while ending. Review the remaining selection and retry.')
            if ui and plan['unsaved']:
                return dict(review=plan)
        if ui and not ended:
            require(request.get('plan') == plan, 'Selection changed. Review deletion again.')
        if not ui:
            interactive = sys.stdin.isatty() and sys.stdout.isatty()
            if interactive or plan['workflows']:
                if not ended:
                    print(*summary(plan, interactive), sep='\n', flush=True)
                    if not request['yes']:
                        require(interactive, 'Nothing deleted. Confirm with --yes.')
                        require(input('Confirm this selection? [y/N] ').lower() in ('y', 'yes'), 'Nothing deleted.')
                    elif any(r['live'] for r in plan['running']):
                        require(request.get('end_running'), 'A workflow is running. Use --yes --end-running to end it.')
                elif plan['unsaved']:
                    print(*summary(plan, interactive), sep='\n', flush=True)
                for item in plan['unsaved']:
                    if item not in request['discard']:
                        require(interactive, 'Nothing deleted. Unsaved work requires --discard '+item)
                        require(input('Discard '+plan['descriptions'][item]+'? [y/N] ').lower() in ('y', 'yes'), 'Nothing deleted.')
                if interactive and not plan['running']:
                    stack.close()
                    if helper.process:
                        helper.exchange('reset')
                    return confirm(home, environment, dict(request, op='remove', plan=plan), True, helper)
        if not plan['running']:
            return execute()
        if not ui and interactive:
            # The workflow may have started or changed while waiting for input.
            stack.close()
            if helper.process:
                helper.exchange('reset')
            current, execute = plan_deletion(home, environment, request, stack, helper)
            require(current == plan, 'Selection changed. Review deletion again.')
        execute()
    if helper.process:
        helper.exchange('reset')
    return confirm(home, environment, request, ui, helper, plan)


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
            parser.add_argument('--end-running', action='store_true', help='also end live workflows with --yes')
            parser.add_argument('--discard', action='append', default=[], metavar='ITEM',
                                help='discard this exact unsaved item or uncertain write record, repeat for each one')
            request = dict(vars(parser.parse_args(args)), workflow=mode == 'workflow')
        answer = handle(Path(home), Path(environment).absolute(), request, ui)
        if ui:
            print(json.dumps(answer))
        else:
            print('Removed from CX.' + (' Claude disk cleanup is queued until all Claude assistants exit.' if answer['deferred'] else ''), *answer['left'], sep='\n')
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError, EOFError, RecursionError) as error:
        if isinstance(error, subprocess.TimeoutExpired):
            error = 'Docker or Git did not respond. Check the service and repository before retrying. Outcome unknown.'
        elif isinstance(error, (KeyError, TypeError, AttributeError)):
            error = 'Damaged workflow records. Restore them before retrying.'
        message = str(error)[:500] or 'Deletion interrupted. Inspect remaining records before retrying.'
        if ui:
            print(json.dumps(dict(error=message)))
        else:
            print('cx: '+message, file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
