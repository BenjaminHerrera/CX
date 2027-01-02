#!/usr/bin/env python3
"""Host-owned workflow handoff. Reuses exact launcher mounts, never exports Docker access."""
import argparse
import fcntl
import hashlib
import json
import os
import stat
from contextlib import contextmanager, ExitStack, nullcontext, suppress
from datetime import datetime, timezone
from pathlib import Path
import re
import select
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import uuid

UUID = re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')


def read_regular(file, limit):
    """Read one owned host-local snapshot; never wait on a pipe or follow its final link."""
    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > limit:
            raise ValueError('Expected a bounded, owned regular file')
        data = b''
        while len(data) <= limit:
            chunk = os.read(fd, limit+1-len(data))
            if not chunk:
                break
            data += chunk
        if len(data) > limit:
            raise ValueError('File exceeds its limit')
        return data.decode('utf-8')
    finally:
        os.close(fd)


def revision_selection(registry):
    """Nonsecret managed selection only. Never inspect native settings or credentials."""
    context, agent, account = (os.environ.get(key, '') for key in ('CX_WORKFLOW_CONTEXT', 'CX_AGENT', 'CX_ACCOUNT'))
    profile = Path(os.environ.get('CX_SELECTED_PROFILE', '/nonexistent'))
    expected = Path(os.environ.get('CX_DATA_HOME', '/nonexistent'))/'profiles'/agent/account
    if not re.fullmatch('[a-f0-9]{64}', context) or agent not in ('codex', 'claude') or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', account):
        raise ValueError('Open the owning managed project/account to revise')
    # The launcher exports the mounted home; a menu account switch exports its
    # account directory before relaunch. Both identify the same managed home.
    if Path(registry).resolve() != Path(os.environ.get('CX_WORKFLOW_PROJECTION_DIR', '/nonexistent')).resolve() or Path(registry).name != context or profile.is_symlink() or expected.is_symlink() or (expected/'home').is_symlink() or profile.resolve() not in (expected.resolve(), (expected/'home').resolve()):
        raise ValueError('Selected workflow context/profile mapping changed')
    auth = read_regular(expected/'auth-mode', 64).strip()
    if auth not in ('subscription', 'api-key'):
        raise ValueError('Selected account metadata unavailable')
    return dict(context=context, platform=agent, account=account, authMode=auth)


def revision_ui(registry, workflow, request):
    if not UUID.fullmatch(workflow) or request.get('op') not in ('preview', 'apply', 'template'):
        raise ValueError('Invalid revision operation')
    selected = revision_selection(registry)
    file = Path(registry)/(workflow+'.service.json')
    if file.lstat().st_mode & 0o077:
        raise ValueError('Unsafe workflow service registry')
    row = json.loads(read_regular(file, 4096))
    if row.get('id') != workflow or row.get('selected') != selected or not re.fullmatch('[a-f0-9]{32}', row.get('instance', '')) or row.get('container') != 'cx-workflow-'+row['instance']:
        raise ValueError('Service selection unavailable or changed; use the owning CLI for legacy services')
    inspected = subprocess.run(['docker', 'inspect', '--format', '{{.Id}} {{index .Config.Labels "io.cx.workflow.instance"}} {{.State.Running}}', row['container']], capture_output=True, text=True, timeout=10)
    parts = inspected.stdout.strip().split()
    if inspected.returncode or len(parts) != 3 or not re.fullmatch('[a-f0-9]{64}', parts[0]) or parts[1:] != [row['instance'], 'true']:
        raise ValueError('Original workflow service is unavailable; inspect/reconcile without retry')
    binding = dict(container=parts[0], instance=row['instance'], selected=selected)
    operation = request['op']
    if operation == 'apply' and (request.get('binding') != binding or request.get('authorize') is not True):
        raise ValueError('Revision preview expired; obtain a fresh preview')
    payload = dict(selected=selected, instance=row['instance'])
    if operation != 'template':
        candidate = read_regular(request['path'], 32768) if operation == 'preview' else request.get('candidate')
        if not isinstance(candidate, str) or len(candidate.encode('utf-8')) > 32768:
            raise ValueError('Invalid candidate size')
        payload['candidate'] = candidate
    if operation == 'apply':
        payload.update({key: request.get(key) for key in ('boot', 'revision', 'currentDigest', 'candidateDigest', 'authorize')})
    command = ['docker', 'exec', '-i', parts[0], '/usr/local/bin/cx-entrypoint', '--cx-workflow-control', 'revision-ui', workflow, operation]
    # The runtime returns only a bounded DTO, never raw state/instructions or stderr.
    result = subprocess.run(command, input=json.dumps(payload, ensure_ascii=False), capture_output=True, text=True, timeout=30)
    if result.returncode or len(result.stdout.encode('utf-8')) > 98304:
        raise ValueError('Revision failed or outcome unknown; inspect/reconcile before a fresh preview. No automatic retry.')
    response = json.loads(result.stdout)
    if not isinstance(response, dict) or response.get('id') != workflow:
        raise ValueError('Invalid revision response; outcome unknown. Inspect before a fresh preview.')
    if operation == 'template':
        data = json.dumps(response['brief'], ensure_ascii=False, separators=(',', ':'))+'\n'
        fd = os.open(request['path'], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as output:
            output.write(data)
        return dict(ok=True, template=True)
    if operation == 'preview':
        return dict(ok=True, preview=response, candidate=candidate, binding=binding)
    return dict(ok=True, id=workflow, revision=response['revision'])


def store_identity(store):
    return hashlib.sha256(os.fsencode(store)).hexdigest()


STOPPED_REVISION = 'Revision requires the matching running workflow service'
MISSING = ('Workflow service container missing. It cannot continue. After verifying all remote writes and stopped workers, '
           'for waiting or needs-recovery use cx workflows recover ID --reconciled --container-gone to cancel. For other active states use cx-workflow cancel ID inside CX. '
           'cx workflows remove ID ends it in every state, and asks before it deletes work')


def missing_container(result, row):
    return result.returncode == 1 and re.fullmatch(
        r'(?:Error(?: response from daemon)?: )?No such (?:object|container): ' + re.escape(row['container']),
        result.stderr.strip(), re.I)


def verify_store(row, container_gone=False, *, allow_missing=False):
    if 'store' not in row:  # Existing path-only services predate explicit bindings.
        return
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if not store or row['store'] != store_identity(store):
        raise ValueError('Workflow environment store changed')
    if container_gone:
        return
    template = '{{range .Mounts}}{{if eq .Destination "/cx-env"}}{{json .Source}}{{end}}{{end}}'
    mounted = subprocess.run(['docker', 'inspect', '--format', template, row['container']],
                             capture_output=True, text=True, timeout=10)
    if mounted.returncode:
        if missing_container(mounted, row):
            if allow_missing:
                return False
            raise ValueError(MISSING)
        raise ValueError('Cannot inspect workflow mount. Check Docker before recovery')
    if json.loads(mounted.stdout or 'null') != store:
        raise ValueError('Workflow environment mount changed')


def service_ssh_root(registry, instance):
    # Keep Docker bind sources outside the container-writable projection.
    return Path(registry).parent / ('ssh-'+instance)


def detach_service_ssh(registry, instance):
    # Docker pins the live directories at launch. Future starts of the same
    # container must never follow a reused temporary session path.
    root = service_ssh_root(registry, instance)
    if not root.exists():
        return
    st = root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError('Unsafe workflow SSH directory')
    for child in ('bridge', 'files'):
        source = root / child
        if source.is_symlink():
            source.unlink()
        source.mkdir(mode=0o500, exist_ok=True)


def clone_command(arguments, name, instance, workflow, registry=None):
    # Walk only the launcher's Docker options. The restore entrypoint can
    # have arguments between the image and the native session command.
    result = arguments[:2]
    ssh = None
    index = 2
    while index < len(arguments) and arguments[index].startswith('-'):
        option = arguments[index]
        index += 1
        if option in ('--rm', '-i', '-t', '-it'):
            continue
        if option == '--read-only':
            result.append(option)
            continue
        if index == len(arguments) or option not in (
                '--name', '--entrypoint', '--mount', '--env', '--hostname', '--user', '--workdir',
                '--tmpfs', '--cap-drop', '--security-opt', '--pids-limit', '--memory', '--cpus', '--ulimit'):
            raise ValueError('Unsupported Docker service option')
        value = arguments[index]
        index += 1
        if option in ('--name', '--entrypoint'):
            continue
        if option == '--mount' and re.search(r',dst=/cx-(?:scratch|restore\.py|questions)(?:,|$)', value):
            continue
        if option == '--mount':
            remote = re.fullmatch(r'type=bind,src=([^,]+),dst=(/cx-ssh|/workspace/remote)(,readonly)?', value)
            if remote:
                if ssh is None:
                    ssh = service_ssh_root(registry, instance)
                    ssh.mkdir(mode=0o700)
                source = ssh / ('bridge' if remote[2] == '/cx-ssh' else 'files')
                source.symlink_to(remote[1])
                value = f'type=bind,src={source},dst={remote[2]}{remote[3] or ""}'
        if option == '--env' and value.partition('=')[0] in ('CX_CLAUDE_PARENT_RUNTIME_SECONDS', 'CODEX_THREAD_ID', 'CLAUDE_CODE_SESSION_ID'):
            continue
        result.extend([option, value])
    if index >= len(arguments) or not any(arg in ('--cx-session', '--cx-workflow-control') for arg in arguments[index+1:]):
        raise ValueError('Missing workflow launcher image or mode')
    return result + ['--name', name, '--label', 'io.cx.workflow.instance='+instance,
                     '--env', 'CX_WORKFLOW_SERVICE_INSTANCE='+instance, arguments[index],
                     '--cx-workflow-service', workflow]


def bind_in(directory, name, factory):
    """Bind an AF_UNIX socket by its short name; long host paths exceed sun_path."""
    previous = os.open('.', os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.chdir(directory)
        server = factory(name)
        try:
            os.chmod(name, 0o600)
        except OSError:
            server.server_close()
            raise
        return server
    finally:
        os.fchdir(previous)
        os.close(previous)


SERVICE_LOG_LIMIT = 65536


def service_log(registry, workflow, append=False):
    """A private, bounded log for one workflow service's host launcher."""
    file = Path(registry)/(workflow+'.service.log')
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_APPEND if append else os.O_TRUNC)
    fd = os.open(file, flags, 0o600)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        os.close(fd)
        raise ValueError('Unsafe workflow service log')
    if st.st_size > SERVICE_LOG_LIMIT - 1024:  # Leave room for the next bounded diagnostic.
        os.ftruncate(fd, 0)
    return fd


MOST_BRIEF, ROOMY = 32768, 28672  # Other checks or another tier need some room as well.
MOST_ANSWER = 8000  # Characters. The supervisor can pass on a rule together with the guidance of a queue.
DECIDED = re.compile(r'Question: (.*?) (Decision of an assistant, not of the owner|Answer of the owner): (.*)', re.DOTALL)
MARKERS = re.compile(r'(Decision of an assistant, not of the owner|Answer of the owner):')


def decision(question, answer, by_assistant):
    """One line of the brief. Whoever asks or decides must not look like the owner."""
    plain = lambda text: MARKERS.sub(r'\1 -', text)
    return 'Question: '+plain(question)[:1500]+(' Decision of an assistant, not of the owner: '+plain(answer) if by_assistant else ' Answer of the owner: '+answer)


def make_room(brief):
    """With many decisions, the brief gets full, and then nobody could answer any more. The oldest ones get shorter, first their
    questions, and then the oldest ones of assistants go. The full words of all are in the revisions of the workflow."""
    size = lambda: len(json.dumps(brief, ensure_ascii=False).encode('utf-8'))
    short = lambda text, most: text if len(text) <= most else text[:most-1].rstrip()+'…'
    found = brief.get('decisions') or []

    def parts(text):  # With more than one marker, nobody can tell who said what. Such a line stays as it is.
        return DECIDED.fullmatch(text) if isinstance(text, str) and len(MARKERS.findall(text)) == 1 else None

    def shorten(rows, most):
        for question, answer in ((200, 2000), (100, 400), (60, 150)):
            for index in rows:
                if size() <= most:
                    return
                if known := parts(found[index]):
                    found[index] = f'Question: {short(known[1], question)} {known[2]}: {short(known[3], answer)}'
    shorten(range(len(found)-8), ROOMY)
    # What the owner has said never goes. Of an assistant, the newest decisions count.
    old = [text for text in found[:-8] if (known := parts(text)) and known[2].startswith('Decision')]
    while old and size() > ROOMY:
        found.remove(old.pop(0))
    shorten(range(max(0, len(found)-8), len(found)-1), MOST_BRIEF)  # Only the newest always stays complete.


SUPERVISION = ('supervise', 'supervision-status', 'supervision-events')
QUEUE_VALUES = ('--board', '--board-status', '--max-active', '--exclusive', '--interval', '--add', '--retry', '--since', '--check', '--check-for', '--skip-check', '--draft', '--limits', '--limits-for', '--max-rounds', '--tokens-per-day', '--answer', '--after', '--question')
QUEUE_FLAGS = ('--withdraw', '--share-limit', '--across-repositories', '--continue-drafts', '--restart', '--authorize', '--stop', '--decide', '--json')
# What a session may say after `--`. Everything else, such as another folder, project or account, is fixed by the host.
BATCH_VALUES = ('--check', '--check-for', '--skip-check', '--draft', '--stop-at', '--max-rounds', '--limits', '--limits-for', '--owner', '--approve-sensitive-path', '--budget')
BATCH_FLAGS = ('--continue-drafts', '--no-merge', '--keep-sessions', '--ignore-overlap')


def batch_options(given):
    """The same options with each value in one word, so that no value can be read as an option of its own."""
    result, rest = [], list(given)
    while rest:
        name, equals, value = rest.pop(0).partition('=')
        if name in BATCH_FLAGS and not equals:
            result.append(name)
        elif name in BATCH_VALUES and (equals or rest):
            result.append(name + '=' + (value if equals else rest.pop(0)))
        else:
            raise ValueError('A session cannot use this option for a queue: ' + name[:60] + '. The project, the folders, the account and the background are fixed by the session')
    return result


def session_setting(arguments, name):
    """A setting of the container of this session. The environment of this process does not have it in every kind of session."""
    values = [value.partition('=')[2] for flag, value in zip(arguments, arguments[1:]) if flag == '--env' and value.startswith(name + '=')]
    value = values[-1] if values else os.environ.get(name)
    if not value:
        raise ValueError('The assistant and the account of this session are unknown. Start the queue on the computer with cx workflows supervise')
    return value


def shared_folders(arguments):
    """The project of a session, and the folders that were added to it, in the order of its start."""
    mounts = [re.fullmatch(r'type=bind,src=([^,]+),dst=(/workspace/main|/workspace/cx-external/[^/,]+)', value)
              for flag, value in zip(arguments, arguments[1:]) if flag == '--mount']
    mounts = [(match[1], match[2]) for match in mounts if match]
    projects = [source for source, target in mounts if target == '/workspace/main']
    if len(projects) != 1:
        raise ValueError('The project of this session is unknown')
    return projects[0], [(source, target) for source, target in mounts if target != '/workspace/main' and os.path.isdir(source)]


def shared_place(place, folders):
    """Where a folder of the session is on this computer. Nothing outside the shared folders can be named."""
    if not isinstance(place, str) or len(place) > 4096 or any(ord(char) < 32 for char in place) or os.path.normpath(place) != place:
        raise ValueError('Invalid folder of a repository')
    for source, target in folders:
        if place == target or place.startswith(target + '/'):
            found = os.path.join(source, place[len(target)+1:]).rstrip('/')
            if os.path.isdir(found) and (os.path.realpath(found) + '/').startswith(os.path.realpath(source) + '/'):
                return found
    if place.startswith('/workspace/remote'):
        raise ValueError('The repository is on another computer. A queue needs one in the opened folder or in a folder from --add-dir')
    raise ValueError('The repository is not in the opened folder or in a folder from --add-dir: ' + place[:300])


def supervision_request(arguments, request):
    """A session starts or reads a queue of its own project. The project and the account are those of the session."""
    given, policy, text = request.get('arguments'), request.get('policy'), request.get('text')
    # The workers of a batch read what strangers write in issues. They must not start or stop a queue on the computer.
    if os.environ.get('CX_HOST_BATCH_INSTANCE') or any(item in ('--cx-workflow-control', '--cx-workflow-service') for item in arguments):
        raise ValueError('Workflow workers cannot authorize owner controls')
    if (request['op'] not in SUPERVISION or not isinstance(given, list) or len(given) > 200 or not all(isinstance(item, str) and len(item) <= 1000 and '\0' not in item for item in given)
            or policy is not None and (not isinstance(policy, str) or len(policy.encode()) > 65536)
            or text is not None and (not isinstance(text, str) or len(text.encode()) > 65536 or '--answer' not in given)):
        raise ValueError('Invalid supervision request')
    end = given.index('--') if '--' in given else len(given)
    position = 0
    while position < end:
        item = given[position]
        if item in QUEUE_VALUES and position + 1 < end:
            position += 1
            if given[position].startswith('-'):
                raise ValueError('The value of ' + item + ' is missing')
        elif item not in QUEUE_FLAGS and not re.fullmatch(r'#?[1-9][0-9]*|[a-f0-9]{8}[a-f0-9-]*', item):
            raise ValueError('Unknown option for a queue: ' + item[:60])
        position += 1
    options = batch_options(given[end+1:])
    project, folders = shared_folders(arguments)
    command = [str(Path(__file__).with_name('cx')), 'workflows', request['op'], *given[:end]]
    environment = {key: value for key, value in os.environ.items() if key != 'CX_WORKFLOW_FOLDERS'}
    login = next((found[1] for item in arguments if (found := re.fullmatch(r'type=bind,src=([^,]+),dst=/cx-github-token,readonly', item))), None)
    if login:  # A queue gets the login of the session that starts it.
        environment['CX_GH_TOKEN_FILE'] = login
    with tempfile.NamedTemporaryFile('w', prefix='cx-policy-', suffix='.toml') as file:
        if request['op'] == 'supervise':
            command += ['--project', project, '--from-session']
            if '--stop' not in given:
                # The workers get the folders of the session, wherever the repository is.
                environment.update({'CX_WORKFLOW_FOLDERS': '\n'.join(source for source, _ in folders)} if folders else {})
                place = request.get('place')
                fresh = '--board' in given[:end] or any(re.fullmatch(r'#?[1-9][0-9]*', item) and (index == 0 or given[index-1] not in QUEUE_VALUES) for index, item in enumerate(given[:end]))
                if place is not None and place != '/workspace/main':
                    with nullcontext() if fresh else suppress(ValueError):
                        command += ['--repository', shared_place(place, [(project, '/workspace/main'), *folders])]
            # Discord reports in the channel of this conversation.
            ours = not any(name in given for name in ('--stop', '--add', '--retry', '--restart', '--answer'))  # What a new or taken over queue gets from the session
            if ours and isinstance(request.get('session'), str) and UUID.fullmatch(request['session']):
                command += ['--session', session_setting(arguments, 'CX_AGENT') + ':' + request['session']]
            if ours:
                command += ['--cli', session_setting(arguments, 'CX_AGENT'), '--account', session_setting(arguments, 'CX_ACCOUNT')]
            if policy is not None:
                file.write(policy)
                file.flush()
                command += ['--policy', file.name]
            if text is not None:  # `--answer` and a policy never come together.
                file.seek(0)
                file.truncate()
                file.write(text)
                file.flush()
                command += ['--text-file', file.name]
        else:
            command += ['--of-project', project]
        result = subprocess.run(command + (['--', *options] if options else []), stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=1200, env=environment)
    if result.returncode:
        raise ValueError((result.stderr.strip() or result.stdout.strip() or 'The queue did not start').split('\n')[-1].removeprefix('cx: '))
    return dict(output=result.stdout[-1000000:])


def call_request(server, request, connection=None):
    """A session talks to another one of the same owner. See cx_calls.py."""
    import cx_calls
    # Workers read what strangers write in issues, and an assistant that decides for a queue only looks.
    if not getattr(server, 'calls', None):
        return dict(error='This session cannot call. Only the sessions that the owner has opened can')
    def gone():
        """Whether the session stopped waiting for the answer. It sends nothing after its request."""
        try:
            return bool(connection and select.select([connection], [], [], 0)[0]) and connection.recv(1, socket.MSG_PEEK) == b''
        except (OSError, ValueError):
            return True
    try:
        project, _ = shared_folders(server.arguments)
        if not (server.calls.root / 'here' / f'{server.call_key}.json').exists():  # The store was in use when the session started.
            server.calls.register(server.call_key, **server.call_row)
        return cx_calls.handle(server.calls, cx_calls.sender(server.arguments, session_setting, project, request, server.call_key), request, gone)
    except cx_calls.Problem as error:
        return dict(error=str(error))
    except Exception as error:  # For example a full disk
        return dict(error=f'The calls on this computer do not work right now ({type(error).__name__}: {str(error)[:200]}). If you sent a message, look with cx-call read CALL --all before you send it again')


@contextmanager
def callable_session(server):
    """Others can see and call this session as long as it is open."""
    server.calls = server.call_key = None
    arguments = server.arguments
    if os.environ.get('CX_HOST_BATCH_INSTANCE') or os.environ.get('CX_LOOK_ONLY') == '1' or any(item in ('--cx-workflow-control', '--cx-workflow-service') for item in arguments):
        yield
        return
    try:
        import cx_calls
        calls, key = cx_calls.Calls(server.registry.parents[1]), uuid.uuid4().hex
        project, _ = shared_folders(arguments)
        server.call_row = dict(project=os.path.realpath(project), agent=session_setting(arguments, 'CX_AGENT'), account=session_setting(arguments, 'CX_ACCOUNT'),
                               pid=os.getpid(), started=cx_calls.started(os.getpid()), conversation=cx_calls.launched(arguments),
                               container=arguments[arguments.index('--name') + 1] if '--name' in arguments else None, bot=os.environ.get('CX_CONVERSATION_LOCKED') == '1')
        with suppress(cx_calls.Problem):
            calls.register(key, **server.call_row)
        server.calls, server.call_key = calls, key
    except Exception as error:  # A session never fails to start because of this.
        print('cx: This session cannot take part in calls: ' + str(error)[:200], file=sys.stderr)
        yield
        return
    try:
        yield
    finally:
        with suppress(OSError):
            calls.forget(key)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """The start of a long queue takes minutes. Other requests of the session, and its end, do not wait for it."""
    daemon_threads = True
    block_on_close = False


STARTING = threading.Lock()  # One workflow after the other


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        launcher = None
        registered = starting = False
        try:
            self.connection.settimeout(30)
            request = json.loads(self.rfile.readline(1000001))
            if isinstance(request, dict) and request.get('op') == 'call':
                self.answer(call_request(self.server, request, self.connection))
                return
            if isinstance(request, dict) and request.get('op') in SUPERVISION:
                try:
                    response = supervision_request(self.server.arguments, request)
                except subprocess.TimeoutExpired:
                    response = dict(error='No answer in time. The outcome is unknown. Look at cx-workflow supervision-status before you try again')
                self.answer(response)
                return
            if not isinstance(request, dict) or request.get('op') != 'start' or not UUID.fullmatch(request.get('id', '')):
                raise ValueError('Only exact workflow start is supported')
            STARTING.acquire()
            starting = True
            workflow = request['id']
            root = self.server.store / 'workflows' / workflow
            # Host mapping is fixed by launcher, never accepted from the projection/request.
            if root.is_symlink() or not root.is_dir():
                raise ValueError('Unsafe workflow store')
            state_file = root / 'state.json'
            st = state_file.lstat()
            if state_file.is_symlink() or not state_file.is_file() or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 1024*1024:
                raise ValueError('Unsafe workflow state')
            state = json.loads(state_file.read_text())
            if not isinstance(state, dict) or state['id'] != workflow or state['status'] != 'ready' or (root / 'consumer.lock').exists():
                raise ValueError('Workflow is unavailable or already owned')
            registry = self.server.registry / (workflow+'.service.json')
            instance = uuid.uuid4().hex
            name = 'cx-workflow-'+instance
            fd = os.open(registry, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                selected = revision_selection(self.server.registry)
            except (OSError, ValueError):
                selected = None  # Legacy/unmapped services retain all existing controls.
            with os.fdopen(fd, 'w') as output:
                json.dump(dict(schema=1, id=workflow, instance=instance, container=name,
                               store=store_identity(self.server.store), rule=os.environ.get('CX_WORKFLOW_STORE_RULE'),
                               owner=os.environ.get('CX_WORKFLOW_HOST_OWNER'), selected=selected), output)
            # Only the exclusive registration may create temporary SSH links.
            registered = True
            command = clone_command(self.server.arguments, name, instance, workflow, self.server.registry)
            # The watch wrapper remains alive independently, owning its own batch SSH watches.
            watch_directory = self.server.registry/('watch-'+instance)
            log = service_log(self.server.registry, workflow)
            try:
                launcher = subprocess.Popen([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py'))]+command,
                                            env=dict(os.environ, CX_WORKFLOW_EXIT_ID=workflow, CX_WATCH_HOST_DIR=str(watch_directory)),
                                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                                            start_new_session=True, close_fds=True)
            finally:
                os.close(log)
            deadline = time.monotonic()+10
            receipt = None
            while time.monotonic() < deadline:
                code = launcher.poll()
                if code is not None and not (root / 'host-service.json').exists():
                    detail = launcher.stdout.read(512).decode('utf-8', 'replace').strip()
                    raise ValueError('Service launcher exited with code %s before startup; see %s.service.log' % (code, workflow)
                                     + (': '+detail if detail else '; inspect before retry, no automatic replay'))
                try:
                    receipt = json.loads((root / 'host-service.json').read_text())
                    if not isinstance(receipt, dict) or receipt.get('instance') != instance:
                        raise ValueError('Service ownership mismatch; explicit reconciliation required')
                    if receipt.get('startupError'):
                        raise ValueError('Service consumer failed before ownership confirmation; inspect status before retry')
                    if receipt.get('listenerReady') is True and receipt.get('consumerStarted') is True and isinstance(receipt.get('consumerPid'), int) and receipt['consumerPid'] > 1:
                        break
                except FileNotFoundError:
                    pass
                time.sleep(0.05)
            else:
                raise ValueError('Service startup unconfirmed; inspect registry/container before retry; no automatic replay')
            response = dict(accepted=True, started=True, id=workflow, container=name)
        except FileExistsError:
            response = dict(error='Workflow already registered. Inspect the original service before recovery.')
        except OSError as error:
            response = dict(error='Service startup unconfirmed. Inspect the registry and Docker before retry (OS error %s).' % error.errno)
        except (ValueError, KeyError) as error:
            response = dict(error=str(error)[:240])
        finally:
            if registered:
                try:
                    detach_service_ssh(self.server.registry, instance)
                except (OSError, ValueError):
                    response = dict(error='Could not detach service SSH mounts. Inspect the registry and Docker before retry.')
            if getattr(launcher, 'stdout', None):
                launcher.stdout.close()
                if launcher.poll() is None:
                    threading.Thread(target=launcher.wait, daemon=True).start()
            if starting:
                STARTING.release()
        self.answer(response)

    def answer(self, response):
        with suppress(BrokenPipeError):
            self.wfile.write((json.dumps(response)+'\n').encode())


def run_control(command, candidate=None, timeout=60):
    from cx_workflows import NO_ANSWER
    try:
        result = subprocess.run(command, input=candidate, capture_output=True, text=True, errors='replace', timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError(f'{NO_ANSWER}, after {timeout} seconds. The outcome is unknown. Inspect cx workflows status before you try it again') from None
    if result.returncode:
        detail = result.stderr or result.stdout or ''
        for key, value in os.environ.items():
            if key.endswith(('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY')) and len(value) >= 8:
                detail = detail.replace(value, '[REDACTED]')
        detail = re.sub(r'sk-[\w-]{8,}|gh[pousr]_\w{8,}|github_pat_\w{8,}|bearer\s+\S+|(?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*\S+', '[REDACTED]', detail, flags=re.I)
        detail = ' '.join(''.join(c if c.isprintable() else ' ' for c in detail).split())[:480]
        message = 'Workflow control failed; inspect status before retry; no automatic replay'
        raise ValueError(message + (': ' + detail if detail else ''))
    return result


def revision_candidate(options):
    parser = argparse.ArgumentParser(prog='cx workflows revise ID', allow_abbrev=False)
    parser.add_argument('project', nargs='?')
    parser.add_argument('--brief', required=True)
    parser.add_argument('--authorize', action='store_true', required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--between-steps', action='store_true')
    args = parser.parse_args(options)
    if args.resume and args.between_steps:
        raise ValueError('Use either --resume or --between-steps')
    def invalid_constant(_):
        raise ValueError()
    try:
        candidate = read_regular(args.brief, 32768)
        value = json.loads(candidate, parse_constant=invalid_constant)
        if not isinstance(value, dict):
            raise ValueError()
    except (OSError, ValueError, RecursionError):
        raise ValueError('Expected an owned regular JSON brief (maximum 32768 bytes, no symlinks)') from None
    return candidate, args.resume, args.between_steps


OLDER_PLAN = 'Scope, acceptance and implementation authorization required'


def answer(registry, workflow, options):
    """Give the owner's answer to the open question of a workflow, and let it go on.

    The answer becomes a decision in the brief. Words cannot approve files, raise
    limits or settle a step with an unknown outcome. --approve-files approves
    exactly the files that the open question names, and nothing else.
    """
    from cx_workflows import display_text, open_question
    parser = argparse.ArgumentParser(prog='cx workflows answer ID', allow_abbrev=False)
    parser.add_argument('project', nargs='?')
    given = parser.add_mutually_exclusive_group(required=True)
    given.add_argument('--text')
    given.add_argument('--text-stdin', action='store_true')
    given.add_argument('--approve-files', action='store_true')
    parser.add_argument('--question')
    parser.add_argument('--by-assistant', action='store_true')
    parser.add_argument('--authorize', action='store_true', required=True)
    args = parser.parse_args(options)
    if not UUID.fullmatch(workflow):
        raise ValueError('answer requires the full workflow ID')
    words = 'yes' if args.approve_files else args.text if args.text is not None else sys.stdin.buffer.read(16385).decode('utf-8', 'replace')
    words = ' '.join(''.join(c if c.isprintable() else ' ' for c in words).split())
    if not words or len(words) > MOST_ANSWER:
        raise ValueError(f'Give an answer with 1 to {MOST_ANSWER} characters')
    if display_text(words, MOST_ANSWER + 1) != words:
        # CX would refuse to publish it with the plan, when nobody can change it any more.
        raise ValueError('A part of this answer looks like a token or password, such as "password: value" or "bearer ...". Word it differently')
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if not store:
        raise ValueError('Workflow host mapping unavailable; use the CX launcher')

    def saved(*parts):
        root = Path(store).joinpath('workflows', *parts)
        if root.resolve() != root.absolute():
            raise ValueError('Unsafe workflow store path')
        try:
            state = json.loads(read_regular(root/'state.json', 8*1024*1024))
        except FileNotFoundError:
            raise ValueError('No workflow '+parts[-1]+' in this project') from None
        if state.get('id') != parts[-1]:
            raise ValueError('Unexpected workflow ID')
        return state

    state = saved(workflow)
    question = open_question(state)
    if not question or args.question not in (None, question['id']):
        raise ValueError('This question is no longer open')
    if args.approve_files and not question.get('files'):
        raise ValueError('The open question does not ask for files. Inspect cx workflows status '+workflow[:8])
    if not args.approve_files and not question['answerable']:
        raise ValueError('Words are not enough here. Inspect cx workflows status '+workflow[:8]+' and ' +
                         ('approve the files with --approve-files' if question.get('files') else 'revise the brief'))

    def revise(**changes):
        brief = dict(state['brief'], **changes)
        if args.approve_files:
            brief['approvedSensitivePaths'] = list(dict.fromkeys([*(brief.get('approvedSensitivePaths') or []), *question['files']]))
        else:
            brief['decisions'] = [*(brief.get('decisions') or []), decision(question['text'], words, args.by_assistant)]
        make_room(brief)
        candidate = json.dumps(brief, ensure_ascii=False)
        if len(candidate.encode('utf-8')) > MOST_BRIEF:
            raise ValueError('The brief has no room for this answer. Revise it on your computer')
        return control(registry, 'revise', workflow, answered=(candidate, question))
    try:
        result = revise()
    except ValueError as error:
        if str(error) == STOPPED_REVISION:
            raise ValueError('The container of this workflow is stopped, for example after a restart of the computer. Run '
                             f'cx workflows recover {workflow} --reconciled on your computer. CX then asks again') from None
        # Before CX 2.7.0, a brief without a plan was refused. Nothing has changed, and the planner replaces these words.
        if OLDER_PLAN not in str(error) or state['brief'].get('scope') or state['brief'].get('acceptance'):
            raise
        result = revise(scope=['As described in the issue'], acceptance=['As described in the issue'])
    if result['revision'] != question['revision']+1:
        raise ValueError('Another answer or brief arrived at the same time. Inspect cx workflows status '+workflow[:8])
    done = dict(id=workflow, revision=result['revision'], **(dict(files=question['files']) if args.approve_files else {}))
    batch = state.get('batchId')
    if not batch:
        return dict(done, continues=True)

    def taken(seconds):
        """Whether the scheduler takes the issue back. It looks every second."""
        deadline = time.monotonic()+seconds
        while scheduler_alive(store, batch):
            if not saved(workflow).get('batchContinue'):
                return dict(done, continues=True)
            if time.monotonic() >= deadline:
                return dict(done, continues=True, queued=True)  # All places are taken.
            time.sleep(0.25)
    if not result.get('continues'):  # A container of an older version does not know this.
        return dict(done, continues=False, batch=batch, next=resume_command(batch))
    found = taken(15)
    if found:
        return found
    # The owner stopped any other batch. Its other issues must not start again.
    if saved('batches', batch).get('status') == 'finished':
        subprocess.run([str(Path(__file__).with_name('cx')), 'workflows', 'issues', '--resume', batch, '--project',
                        os.environ['CX_WORKFLOW_HOST_PROJECT'], '--authorize', '--background', '--answered'],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=120)
        # Another answer can have started it a moment earlier.
        if not saved(workflow).get('batchContinue'):
            return dict(done, continues=True)
        found = taken(15)
        if found:
            return found
    return dict(done, continues=False, batch=batch, next=resume_command(batch))


def left_behind(lock):
    """Remove the lock of a control that was killed. A living one of this version holds a kernel lock on it."""
    if lock.name != 'recovery.lock':
        return False
    with open(os.open(lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK), 'r+') as file:
        found = os.fstat(file.fileno())
        if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid() or time.time() - found.st_mtime < 300:
            return False
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        if os.path.samestat(os.lstat(lock), found):
            lock.unlink()
        return True


@contextmanager
def recovery_guard(lock):
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not left_behind(lock):
            raise ValueError('Unresolved workflow lock: '+lock.name) from None
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)  # As long as this process lives. See leftBehind() in cx-workflow.
            guard.write(str(os.getpid()))
            guard.flush()
            yield
        finally:
            lock.unlink()


@contextmanager
def removed_consumer(root):
    fd = os.open(root/'consumer.flock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('Unsafe consumer lifetime lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Workflow '+root.name+' is still running, so its container is not gone. Use cx-workflow cancel '
                             +root.name+' inside CX') from None
        state = json.loads(read_regular(root/'state.json', 8*1024*1024))
        owner = state.get('consumerIdentity') or {}
        lock = root/'consumer.lock'
        # Everybody who writes the marker holds the lifetime lock, which is ours now. If the state names nobody, a killed command has left it.
        if not owner and not state.get('consumer') and os.path.lexists(lock):
            read_regular(lock, 64)
            lock.unlink()
        if owner or state.get('consumer'):
            if owner.get('flock') is not True or owner.get('pid') != state.get('consumer'):
                raise ValueError('Unverified consumer lock')
            read_regular(lock, 64)
            # Keep the original PID marker until cancellation commits.
            yield
            lock.unlink()
        else:
            with recovery_guard(lock):
                yield
    finally:
        os.close(fd)


def cancel_removed(root, row):
    marker = json.loads(read_regular(root/'host-service.json', 4096))
    if marker.get('instance') != row['instance']:
        raise ValueError('Workflow service instance changed')
    # Serialize with runtime writers and issue --restart. Never steal a lock.
    with recovery_guard(root/'recovery.lock'), removed_consumer(root):
        state = json.loads(read_regular(root/'state.json', 8*1024*1024))
        if state.get('id') != row['id'] or state.get('status') not in ('waiting', 'needs-recovery'):
            raise ValueError('Missing-container cancellation requires a waiting or needs-recovery workflow')
        for name in ('control.json', 'host-restart.json'):
            if os.path.lexists(root/name):
                raise ValueError('Unresolved workflow marker: '+name)
        active = state.get('active') or {}
        if active.get('nativeSpawn'):
            action = active.get('id', '')
            if not UUID.fullmatch(action) or any((root/('native-'+action)).glob('*-intent.json*')):
                raise ValueError('Native dispatch requires separate reconciliation')
        github = state.get('github') or {}
        at = datetime.now(timezone.utc).isoformat()
        confirmation = dict(at=at, instance=row['instance'], remoteWritesReconciledByOwner=True,
                            intent=github.get('intent'), active=state.get('active'),
                            uncertainWrites=[w for w in github.get('writes', [])
                                             if w.get('outcome') not in ('confirmed', 'rejected')])
        github['intent'] = None
        github['writes'] = [w for w in github.get('writes', []) if w not in confirmation['uncertainWrites']]
        state.update(status='cancelled', consumer=None, watcher=None, active=None, error=None,
                     cancelRequested=True, requestedControl='cancel', updated=at, containerGone=confirmation,
                     saves=(state.get('saves') or 0)+1)  # See save() in cx-workflow.
        state.pop('consumerIdentity', None)
        if state.get('preset'):
            report = state.setdefault('issueReport', {})
            report.update(outcome='cancelled', decisionsNeeded=[], failures=[])
            state['report'] = json.dumps(report)
        with tempfile.NamedTemporaryFile(dir=root, delete=False, mode='w') as output:
            json.dump(state, output)
            output.flush()
            os.fsync(output.fileno())
        try:
            flags = os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(root/'events.jsonl', flags), 'w') as events:
                st = os.fstat(events.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
                    raise ValueError('Unsafe workflow journal')
                events.write(json.dumps(dict(kind='container-gone-reconciled', at=at,
                                             instance=row['instance'], remoteWritesReconciledByOwner=True))+'\n')
                events.flush()
                os.fsync(events.fileno())
            os.replace(output.name, root/'state.json')
        finally:
            Path(output.name).unlink(missing_ok=True)
    return 0


def heads(state):
    from cx_workflows import workflow_heads
    return workflow_heads(state)


def stored_control(workflow, operation, container_id=None, *, registered=True, missing=False):
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if not store:
        raise ValueError('Workflow host mapping unavailable')
    root = Path(store)/'workflows'/workflow
    if root.resolve() != root.absolute():
        raise ValueError('Unsafe workflow store path')
    state = json.loads(read_regular(root/'state.json', 8*1024*1024))
    if not isinstance(state, dict) or state.get('id') != workflow:
        raise ValueError('Invalid stored workflow identity')
    if operation in ('pause', 'cancel', 'resume'):
        if state.get('status') in ('completed', 'cancelled', 'failed'):
            raise ValueError(f"Workflow is already terminal ({state['status']})")
        raise ValueError(MISSING if missing else 'Workflow service stopped; inspect worktree/events then recover --reconciled')
    if operation == 'cleanup':
        if state.get('status') not in ('completed', 'cancelled', 'failed'):
            raise ValueError('Cleanup requires a completed, cancelled or failed workflow')
        github = state.get('github') or {}
        if github.get('intent') is not None or any(
                write.get('outcome') not in ('confirmed', 'rejected') for write in github.get('writes', [])):
            raise ValueError('Unresolved GitHub intent or uncertain write requires this container for reconciliation')
        if container_id:
            run_control(['docker', 'rm', container_id])
    elif operation == 'events':
        sys.stdout.write(read_regular(root/'events.jsonl', 16*1024*1024))
    elif operation == 'leftovers':  # Processes end with their container.
        print(json.dumps(dict(id=workflow, status=state.get('status'), service='stopped', processes=[], found=0)))
    else:
        service = 'stopped' if registered or state.get('batchId') else 'unregistered'
        from cx_workflows import interrupted_session, next_command, recovery_summary
        display = dict(child_display(store, state), **heads(state), service=service)
        status = display['status']
        if (registered and status in ('ready', 'running', 'waiting', 'initializing', 'paused')) or interrupted_session(display, {}):
            status = 'interrupted'
        command = next_command(display, status, registered, root, state.get('status'), missing)
        if command:
            display.update(nextCommand=command, summary=recovery_summary(command))
        print(json.dumps(display, indent=2))
    return 0


def cleanup_after_exit(registry, workflow):
    """Run only from the detached host launcher after docker run/start returns."""
    if not UUID.fullmatch(workflow):
        raise ValueError('Invalid workflow ID')
    root = Path(os.environ['CX_WORKFLOW_HOST_STORE'])/'workflows'/workflow
    if root.resolve() != root.absolute():
        raise ValueError('Unsafe workflow store path')
    state = json.loads(read_regular(root/'state.json', 8*1024*1024))
    brief, cleanup = state.get('brief', {}), state.get('cleanup') or {}
    accepted, github = state.get('accepted') or {}, state.get('github') or {}
    if (state.get('id') != workflow or state.get('status') != 'completed'
            or not cleanup.get('finished') or cleanup.get('mode') != brief.get('cleanup')
            or brief.get('cleanup') not in ('on-success', 'on-success-delete')
            or not accepted.get('head') or accepted.get('revision') != state.get('revision')
            or any(state.get(key) for key in ('active', 'consumer', 'watcher', 'error', 'cancelRequested'))
            or ('merge' in brief.get('actions', []) and (github.get('merge') or {}).get('head') != accepted['head'])):
        return
    try:
        (root/'cleanup-service.started').touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        return
    try:
        control(registry, 'cleanup', workflow)
        outcome = 'removed'
    except (ValueError, OSError, subprocess.SubprocessError):
        outcome = 'unverified'
    with os.fdopen(os.open(root/'events.jsonl', os.O_APPEND | os.O_NOFOLLOW | os.O_WRONLY), 'w') as events:
        print(json.dumps(dict(kind='cleanup-service', outcome=outcome, at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))), file=events)


def batch_command(workflow, operation, proofs, fresh_checks=False):
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if not store:
        return None
    root = Path(store)/'workflows'

    def record(directory):
        if directory.resolve() != directory.absolute():
            raise ValueError('Unsafe batch store path')
        return json.loads(read_regular(directory/'state.json', 8*1024*1024))

    try:
        child = record(root/workflow)
    except FileNotFoundError:
        return None
    identity = child.get('batchId')
    if not identity:
        # Foreground workflows have stored records but no service registration.
        return [] if operation in ('status', 'events') else None
    if not UUID.fullmatch(identity) or child['id'] != workflow:
        raise ValueError('Invalid batch child identity')
    batch = record(root/'batches'/identity)
    selected = batch['identity']
    agent, account = selected['platform'], selected['account']
    issue = child['brief']['github']['issue']
    current = [item['issue'] for item in batch['plan'] if item.get('workflowId') == workflow]
    # Restart replaces the plan's workflow ID. Retained terminal records are
    # inspectable locally, but only the current ID can reach batch controls.
    historical = (not current and operation in ('status', 'events')
                  and child['status'] in ('cancelled', 'failed')
                  and any(item['issue'] == issue and item.get('workflowId') for item in batch['plan']))
    if (batch['id'] != identity or agent not in ('codex', 'claude')
            or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', account or '')
            or selected['workflowContext'] != os.environ['CX_WORKFLOW_CONTEXT']
            or any(selected[key] != child['identity'][key] for key in
                   ('workflowContext', 'account', 'platform', 'selectedPlatform', 'authMode'))
            or batch['brief']['repository'] != child['brief']['repository']
            or batch['github']['repository'] != child['brief']['github']['repository']
            or (current != [issue] and not historical)):
        raise ValueError('Batch project, account or child mismatch')
    if historical:
        return []
    if operation == 'pause':
        raise ValueError('Cannot pause a single batch issue. Stop the batch service with docker stop CONTAINER '
                         'or Ctrl-C in the foreground. Continue with ' + resume_command(identity))
    if operation == 'resume' and not fresh_checks:
        raise ValueError('Resume through the batch scheduler with ' + resume_command(identity))
    if operation == 'cleanup':
        return []  # Shared --rm launcher has no per-child container.
    if operation == 'status' and child_display(store, child) is not child:
        return []
    # A later scheduler may have replaced batch.service before this child
    # was recovered. Inspect the container that ran the interrupted action.
    session = child.get('sessionContainer') if operation == 'recover' and child.get('active') else None
    service = session or batch.get('service')
    if service is not None:
        if not re.fullmatch(r'cx-[0-9]+-[0-9]+/[a-f0-9]{32}', service):
            raise ValueError('Invalid batch service')
        name, instance = service.split('/')
        row = dict(container=name, store=store_identity(store))
        template = '{{index .Config.Labels "io.cx.batch.instance"}} {{.State.Running}} {{.Id}}'
        result = subprocess.run(['docker','inspect','--format',template,name], capture_output=True, text=True, timeout=10)
        if not missing_container(result, row):
            match = re.fullmatch(instance+r' (true|false) ([a-f0-9]{64})', result.stdout.strip())
            if result.returncode or not match:
                raise ValueError('Batch service identity unknown')
            if match[1] == 'true':
                if service != batch.get('service'):
                    raise ValueError('Earlier batch container is still running')
                row['container'] = match[2]
                verify_store(row)
                return ['docker','exec',*(['-i'] if operation == 'revise' else []),match[2],
                        '/usr/local/bin/cx-entrypoint','--cx-workflow-control','batch-control',identity,'live']
    if operation in ('status', 'events', 'leftovers'):
        return []
    mode = 'stopped'
    if session:
        # A missing name alone could be a renamed, still running container.
        running = subprocess.check_output(['docker', 'ps', '--filter', 'label=io.cx.batch.instance='+instance,
                                           '--format', '{{.ID}}'], stderr=subprocess.DEVNULL, timeout=10)
        if running.strip():
            raise ValueError('Batch container is still running')
        # Bind the host observation to this action for this invocation only.
        # A crash releases the lock even if the temporary file survives.
        proof = proofs.enter_context(tempfile.NamedTemporaryFile(dir=root/workflow, prefix='batch-stop-', mode='w'))
        fcntl.flock(proof, fcntl.LOCK_EX)
        json.dump(dict(service=service, batch=identity, workflow=workflow, action=child['active']['id']), proof)
        proof.flush()
        mode = Path(proof.name).name
    return [str(Path(__file__).with_name('cx')), '--cx-batch-control', os.environ['CX_WORKFLOW_HOST_PROJECT'],
            agent, account, identity, mode]


def control_identity(registry, operation, value):
    if UUID.fullmatch(value):
        return value
    # Validate the separators too, before using any input in a path.
    template = '00000000-0000-0000-0000-000000000000'
    if not value or not UUID.fullmatch(value + template[len(value):]):
        raise ValueError('Invalid workflow or batch ID')
    if operation not in ('status', 'events'):
        raise ValueError(operation+' requires the full workflow ID')
    if len(value) < 8:
        raise ValueError('Invalid prefix. Use at least eight characters of the workflow or batch ID')
    workflows = {file.name.removesuffix('.service.json') for file in Path(registry).glob(value+'*.service.json')}
    batches = set()
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if store:
        root = Path(store)/'workflows'
        for directory, matches in ((root, workflows), (root/'batches', batches)):
            matches.update(entry.name for entry in directory.glob(value+'*') if entry.is_dir())
    matches = [key for group in (workflows, batches) for key in group if UUID.fullmatch(key)]
    if not matches:
        raise ValueError('No workflow or batch in this project starts with '+value)
    if len(matches) > 1:
        raise ValueError('Ambiguous workflow or batch prefix '+value+'. Use the full ID')
    return matches[0]


def recover_terminal(registry, workflow, cleanup_only, instance=None):
    from cx_delete import ENDED, exists, record, recover_ended
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    if not store:
        return False
    root = Path(store)/'workflows'/workflow
    if not exists(root/'state.json'):
        return False
    state = record(root/'state.json')
    if state.get('status') not in ENDED:
        return False
    if exists(root/'host-service.json') and record(root/'host-service.json')['instance'] != instance:
        raise ValueError('Workflow service instance changed')
    if (state.get('identity') or {}).get('workflowContext', Path(registry).name) != Path(registry).name:
        raise ValueError('Workflow context changed. Check the project and retry.')
    state = recover_ended(root, Path(registry), cleanup_only)
    print(json.dumps(dict(id=workflow, status=state['status'], message='Workflow already ended.')))
    return True


def control(registry, operation, workflow, reconciled=False, cleanup_only=False, abandon_native=False, stop_leftovers=False, revision_options=(), container_gone=False, fresh_checks=False, answered=None, proceed=False, between_steps=False):
    if operation not in ('status', 'events', 'cleanup', 'pause', 'cancel', 'resume', 'recover', 'revise', 'leftovers'):
        raise ValueError('Invalid workflow control')
    workflow = control_identity(registry, operation, workflow)
    if operation == 'revise':
        candidate, resume, between_steps = (answered[0], False, False) if answered else revision_candidate(revision_options)
    if container_gone and (operation != 'recover' or not reconciled or cleanup_only or abandon_native or stop_leftovers):
        raise ValueError('Use recover --reconciled --container-gone without other recovery options')
    if cleanup_only and (operation != 'recover' or not reconciled):
        raise ValueError('Cleanup-only recovery requires recover --reconciled')
    if abandon_native and (operation != 'recover' or not reconciled or cleanup_only):
        raise ValueError('Native abandonment requires recover --reconciled without --cleanup-only')
    if stop_leftovers and operation != 'leftovers' and (operation != 'recover' or not reconciled or cleanup_only):
        raise ValueError('Stopping leftovers requires recover --reconciled without --cleanup-only')
    terminal_check = operation == 'recover' and reconciled
    file = Path(registry) / (workflow+'.service.json')
    batch = None
    try:
        st = file.lstat()
    except FileNotFoundError:
        store = os.environ.get('CX_WORKFLOW_HOST_STORE')
        if operation in ('status', 'events') and store and (Path(store)/'workflows'/'batches'/workflow).is_dir():
            snapshot = batch_report(store, workflow)
            if operation == 'events':
                sys.stdout.write(read_regular(Path(store)/'workflows'/'batches'/workflow/'events.jsonl', 16*1024*1024))
            else:
                print(json.dumps(snapshot))
            return 0
        with ExitStack() as proofs:
            batch = batch_command(workflow, operation, proofs, fresh_checks)
            if terminal_check and not container_gone and recover_terminal(registry, workflow, cleanup_only):
                return 0
            if batch is None:
                raise ValueError('No workflow '+workflow+" in this project's registry; check the ID and run from, or pass, the project it was started in. If it was started inside a CX session, use cx-workflow in a session of that project") from None
            if container_gone or (operation == 'revise' and resume):
                raise ValueError('Use batch recovery or revision without --container-gone or --resume')
            if operation == 'resume':
                result = run_control(batch + ['resume', workflow, '--fresh-checks'])
                print(result.stdout.strip())
                return 0
            if not batch:
                return stored_control(workflow, operation, registered=False)
            return execute_control(batch, operation, workflow, reconciled, cleanup_only, abandon_native,
                                   stop_leftovers, candidate if operation == 'revise' else None, expected=answered and answered[1], proceed=proceed, between_steps=between_steps)
    if not file.is_file() or file.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 4096:
        raise ValueError('Unsafe workflow service registry')
    row = json.loads(file.read_text())
    if row.get('id') != workflow or not re.fullmatch('[a-f0-9]{32}', row.get('instance', '')) or row.get('container') != 'cx-workflow-'+row['instance']:
        raise ValueError('Invalid workflow service identity')
    missing = False
    if operation in ('recover', 'resume', 'revise'):
        missing = verify_store(row, container_gone, allow_missing=operation == 'recover' and reconciled) is False
    if container_gone and 'store' not in row:
        raise ValueError('Missing workflow environment store binding')
    template = '{{index .Config.Labels "io.cx.workflow.instance"}} {{.State.Running}}'
    if operation in ('cleanup', 'revise'):
        template += ' {{.Id}}'
    inspected = subprocess.run(['docker', 'inspect', '--format', template, row['container']], capture_output=True, text=True, timeout=10)
    if missing and not missing_container(inspected, row):
        raise ValueError('Workflow container changed. Check Docker and retry.')
    if terminal_check and (missing_container(inspected, row) or
                           not inspected.returncode and re.fullmatch(row['instance']+r' (true|false)', inspected.stdout.strip())):
        if recover_terminal(registry, workflow, cleanup_only, row['instance']):
            return 0
    if container_gone:
        if not missing_container(inspected, row):
            raise ValueError('Docker did not confirm the service container is missing')
        root = Path(os.environ['CX_WORKFLOW_HOST_STORE'])/'workflows'/workflow
        if root.resolve() != root.absolute():
            raise ValueError('Unsafe workflow store path')
        return cancel_removed(root, row)
    if missing_container(inspected, row) and operation not in ('status', 'events', 'leftovers'):
        raise ValueError(MISSING)
    if operation in ('status', 'events', 'pause', 'cancel', 'resume', 'leftovers'):
        absent = inspected.returncode and re.search(r'No such (object|container):', inspected.stderr, re.I)
        if absent or (not inspected.returncode and inspected.stdout.strip() == row['instance']+' false'):
            return stored_control(workflow, operation, missing=bool(absent))
    if inspected.returncode:
        raise ValueError('Workflow service unknown; preserve artifacts and inspect Docker before recovery')
    if operation == 'revise':
        running = re.fullmatch(row['instance']+r' true ([a-f0-9]{64})', inspected.stdout.strip())
        if not running:
            raise ValueError(STOPPED_REVISION)
        container = running.group(1)
        prefix = ['docker', 'exec', '-i', container, '/usr/local/bin/cx-entrypoint', '--cx-workflow-control']
        return execute_control(prefix, operation, workflow, reconciled, cleanup_only, abandon_native,
                               stop_leftovers, candidate, container, resume or bool(answered), expected=answered and answered[1], between_steps=between_steps)
    if operation == 'cleanup':
        stopped = re.fullmatch(row['instance']+r' false ([a-f0-9]{64})', inspected.stdout.strip())
        if not stopped:
            raise ValueError('Cleanup requires the matching stopped workflow container')
        from cx_delete import service_directories, remove_tree
        _, ssh = service_directories(Path(registry), row['instance'])
        result = stored_control(workflow, operation, stopped.group(1))
        remove_tree(ssh)
        return result
    if inspected.stdout.strip() == row['instance']+' false' and operation == 'recover' and reconciled:
        store = os.environ.get('CX_WORKFLOW_HOST_STORE')
        if not store:
            raise ValueError('Workflow host mapping unavailable; use the CX launcher to recover')
        boot_file = Path(store)/'workflows'/workflow/'host-service.json'
        previous_boot = json.loads(boot_file.read_text()).get('boot')
        # Also cover a host shutdown during the initial handoff.
        detach_service_ssh(registry, row['instance'])
        # Restore the persistent watch socket before starting its existing bind mount.
        log = service_log(registry, workflow, append=True)
        try:
            subprocess.Popen([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py')), 'docker', 'start', row['container']], env=dict(os.environ, CX_WORKFLOW_EXIT_ID=workflow, CX_WATCH_HOST_DIR=str(Path(registry)/('watch-'+row['instance']))), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
        finally:
            os.close(log)
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            running = subprocess.run(['docker', 'inspect', '--format', '{{.State.Running}}', row['container']], capture_output=True, text=True, timeout=2)
            if running.returncode == 0 and running.stdout.strip() == 'true':
                current_boot = json.loads(boot_file.read_text())
                if current_boot.get('restarted') and current_boot.get('boot') != previous_boot and current_boot.get('listenerReady') is True:
                    break
            time.sleep(0.05)
        else:
            raise ValueError('Same workflow container restart unconfirmed; inspect before retry')
    elif inspected.stdout.strip() != row['instance']+' true':
        raise ValueError('Workflow service stopped; inspect worktree/events then recover --reconciled')
    prefix = ['docker', 'exec', row['container'], '/usr/local/bin/cx-entrypoint', '--cx-workflow-control']
    return execute_control(prefix, operation, workflow, reconciled, cleanup_only, abandon_native,
                           stop_leftovers, container=row['container'], fresh_checks=fresh_checks, proceed=proceed, between_steps=between_steps)


def ended(workflow):
    store = os.environ.get('CX_WORKFLOW_HOST_STORE')
    try:
        state = json.loads(read_regular(Path(store)/'workflows'/workflow/'state.json', 8*1024*1024))
        return state['id'] == workflow and state['status'] in ('completed', 'cancelled')
    except (OSError, TypeError, ValueError, KeyError, RecursionError):
        return False


def execute_control(prefix, operation, workflow, reconciled, cleanup_only, abandon_native,
                    stop_leftovers, candidate=None, container=None, resume=False, fresh_checks=False, expected=None, proceed=False, between_steps=False):
    command = prefix + ['hold' if between_steps and operation == 'pause' else operation, workflow]
    if operation == 'revise':
        only = ['--expect-revision', str(expected['revision']), *(['--expect-question', expected['id']] if expected['id'].isdecimal() else []),
                '--continue'] if expected else []
        result = run_control(command + ['--brief-stdin', '--authorize', *(['--between-steps'] if between_steps else [])] + only, candidate)
        try:
            response = json.loads(result.stdout[:512])
            if (len(result.stdout) > 512 or not isinstance(response, dict) or response.get('id') != workflow
                    or type(response.get('revision')) is not int or response.get('pending') is not True and response.get('status') not in ('paused', 'needs-recovery')):
                raise ValueError()
        except (ValueError, RecursionError):
            raise ValueError('Revision outcome unknown; inspect status before retry') from None
        if response.get('pending'):
            print(json.dumps(dict(id=workflow, revision=response['revision'], status=response['status'], pending=True, message='The new brief counts from the next step on')), flush=True)
            return 0
        if expected:
            response = {key: response[key] for key in ('revision', 'status', 'continues') if key in response}
        else:
            print(json.dumps(dict(id=workflow, revision=response['revision'], status=response['status'])), flush=True)
        if resume:
            if response['status'] != 'paused':
                raise ValueError('Brief revised; recovery required before resume')
            run_control(['docker', 'exec', container, 'node', '/usr/local/bin/cx-workflow-service.cjs', '--resume', workflow])
        return response if expected else 0
    if operation == 'resume':
        mode = '--resume-fresh-checks' if fresh_checks else '--resume'
        command = ['docker', 'exec', container, 'node', '/usr/local/bin/cx-workflow-service.cjs', mode, workflow]
    if operation == 'recover':
        if not reconciled:
            raise ValueError('Recovery requires explicit --reconciled after inspecting actions and external outcomes')
        command += ['--reconciled']
        if cleanup_only:
            command += ['--cleanup-only']
        if stop_leftovers:
            command += ['--stop-leftovers']
        if abandon_native:
            command += ['--abandon-native']
        if proceed:  # A running batch takes the issue back by itself.
            command += ['--continue']
    if operation == 'leftovers':
        try:
            print(run_control(command + (['--stop', '--authorize'] if stop_leftovers else []), timeout=90).stdout.strip())
        except ValueError as error:
            if 'Invalid batch operation' in str(error) or 'Usage:' in str(error) or 'Unknown' in str(error):
                raise ValueError('This workflow runs with an older CX version. Pause it, then stop its container to end its processes') from None
            raise
        return 0
    if operation == 'status' or operation == 'events':
        return subprocess.call(command)
    # A recovery starts a container, ends processes and can read the history of Codex twice. That takes time on a busy computer.
    result = run_control(command, timeout=240 if operation in ('recover', 'cancel') else 60)
    if operation == 'cancel':
        try:
            receipt = json.loads(result.stdout[:512])
            if len(result.stdout) > 512 or not isinstance(receipt, dict) or receipt.get('id') != workflow:
                raise ValueError()
            if receipt.get('pending') is True:
                return dict(id=workflow, operation=operation, pending=True,
                            message='Cancellation queued for the live consumer. Shutdown is unconfirmed. '
                                    'Interrupted actions or GitHub writes may require recovery. '
                                    f'Check cx workflows status {workflow}')
            if receipt.get('status') != 'cancelled':
                raise ValueError()
        except (ValueError, RecursionError):
            raise ValueError('Cancellation unconfirmed. Inspect workflow status and events before retry') from None
    if operation == 'resume':
        response = json.loads(result.stdout or '{}')
        receipt = dict(id=workflow, operation=operation, ok=True)
        if response.get('alreadyRunning') is True:
            receipt.update(alreadyRunning=True, status=response['status'])
        print(json.dumps(receipt))
    if container and operation == 'recover' and not cleanup_only:
        try:
            run_control(['docker', 'exec', container, 'node', '/usr/local/bin/cx-workflow-service.cjs', '--after-recovery', workflow])
        except ValueError:
            # A recovery that finishes a cancellation also ends the service.
            if not ended(workflow):
                raise
    return 0


def snapshots(store, all_projects, identity):
    from cx_workflows import workflow_summary, output_lines, next_command, missing_service, stopped_service, recovery_summary

    def directories(parent, pattern):
        try:
            if parent.resolve() != parent.absolute() or parent.stat().st_uid != os.getuid():
                return
            with os.scandir(parent) as entries:
                for index, entry in enumerate(entries):
                    if index >= 8192:
                        raise ValueError('Too many workflow store entries to inspect')
                    if pattern.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False):
                        yield Path(entry.path)
        except OSError:
            return

    stores = directories(store, re.compile(r'named\+.+|repo\+[a-f0-9]{64}|.+-[a-f0-9]{16}')) if all_projects else [store]
    rows, tail, snapshot = [], [], {}
    for index, project in enumerate(stores):
        if index >= 256:
            raise ValueError('Too many workflow stores, select a project')
        for root in directories(project/'workflows', UUID):
            if identity and not root.name.startswith(identity):
                continue
            try:
                state = json.loads(read_regular(root/'state.json', 8*1024*1024))
                if state['id'] != root.name:
                    continue
                display = child_display(project, state)
                marker = root/'host-service.json'
                if state['status'] in ('ready', 'running', 'waiting', 'initializing', 'paused') and stopped_service(marker, snapshot):
                    display = dict(state, status='interrupted', savedStatus=state['status'])
                row = workflow_summary(display, project.name, snapshot)
                if display is not state and display.get('resume'):
                    row.update(resume=display['resume'])
                if not row['running']:
                    command = next_command(display, row['state'], marker.exists(), root)
                    if command and missing_service(marker, snapshot):
                        command = next_command(display, row['state'], True, root, state['status'], True)
                    if command:
                        row.update(nextCommand=command, summary=recovery_summary(command))
                rows.append(row)
                if len(rows) > 1024:
                    raise SystemExit('cx: too many workflows to display')
                if identity:
                    output = json.loads(read_regular(root/'output.json', 65536))
                    tail = output_lines(output, (state.get('active') or {}).get('id'), row['workerId'])
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                continue
    if identity and len(rows) != 1:
        raise ValueError('Workflow ID missing or ambiguous')
    rows.sort(key=lambda row: (row['project'], row['id']))
    rows.sort(key=lambda row: (row['running'], row['updated']), reverse=True)
    return rows, tail


def scheduler_alive(store, identity):
    # The scheduler holds this kernel lock across awaits and PID namespaces.
    # Never infer liveness from a persisted service name or a leftover file.
    directory = Path(store)/'workflows'/'batches'/identity
    if not UUID.fullmatch(identity) or directory.resolve() != directory.absolute():
        raise ValueError('Unsafe batch store path')
    try:
        fd = os.open(directory/'consumer.lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False
    finally:
        os.close(fd)


def resume_command(identity):
    return f'cx workflows issues --resume {identity} --authorize --background'


def child_display(store, state):
    identity = state.get('batchId')
    if (identity and state.get('status') in ('ready', 'running', 'waiting', 'initializing')
            and not scheduler_alive(store, identity)):
        if state.get('active') or state.get('consumer') or (state.get('github') or {}).get('intent'):
            return dict(state, status='needs-recovery')
        return dict(state, status='stopped', resume=resume_command(identity))
    if identity and state.get('status') == 'interrupted' and not state.get('idleStop'):
        return dict(state, status='needs-recovery')
    if identity and state.get('status') in ('ready', 'waiting', 'interrupted') and not state.get('consumer'):
        return dict(state, resume=resume_command(identity))
    return state


def background_batch(home, store, command, args):
    # Keep the host brokers, writer lease and foreground container alive together.
    instance = uuid.uuid4().hex
    with tempfile.NamedTemporaryFile(dir=home, prefix='batch-', suffix='.log', delete=False) as log:
        from cx_workflows import own_scope, save_folders, save_login
        # After an answer in Discord, this can be the file of the bot. It is better than none, but not the one to keep.
        login = None if '--answered' in args else os.environ.get('CX_GH_TOKEN_FILE')
        process = subprocess.Popen([*own_scope(), str(Path(__file__).with_name('cx')), 'workflows', command, *args],
                                   env=dict(os.environ, CX_HOST_BATCH_INSTANCE=instance),
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        deadline = time.monotonic() + 60  # Without a sign of life. Reading many issues takes longer.
        identity = None
        standalone = False
        with open(log.name, 'rb') as output:
            while time.monotonic() < deadline:
                line = output.readline(4096)
                if line:
                    deadline = time.monotonic() + 60
                if command == 'issue' and line.startswith(b'{"response":'):
                    response = json.loads(line)['response']
                    standalone = response.get('accepted') is True and response.get('started') is True
                if line.startswith(b'Batch '):
                    candidate = line[6:].strip().decode('ascii')
                    if UUID.fullmatch(candidate):
                        identity = candidate
                        if scheduler_alive(store, identity):
                            file = Path(store)/'workflows'/'batches'/identity/'state.json'
                            state = json.loads(read_regular(file, 8*1024*1024))
                            if (state.get('id') == identity and process.poll() is None and
                                    re.fullmatch(r'cx-[0-9]+-[0-9]+/'+instance, state.get('service') or '')):
                                save_folders(home, identity, os.environ.get('CX_WORKFLOW_FOLDERS'))
                                save_login(home, identity, login)
                                print(json.dumps(dict(id=identity, log=log.name)))
                                return 0
                        break
                if not line:
                    if process.poll() is not None:
                        # A standalone issue still uses its independent service handoff.
                        if standalone and process.returncode == 0:
                            output.seek(0)
                            print(output.read(8*1024*1024).decode('utf-8', 'replace'), end='')
                            return 0
                        break
                    time.sleep(.1)
        if identity:
            save_folders(home, identity, os.environ.get('CX_WORKFLOW_FOLDERS'))
            save_login(home, identity, login)
            # A finished batch that found nothing new on its board has ended again.
            with suppress(OSError, ValueError, AttributeError):
                ended = json.loads(read_regular(Path(store)/'workflows'/'batches'/identity/'state.json', 8*1024*1024)).get('status') == 'finished'
                for _ in range(50 if ended else 0):
                    if process.poll() is not None:
                        break
                    time.sleep(.1)
                if ended and process.poll() == 0:
                    print(json.dumps(dict(id=identity, log=log.name)))
                    return 0
        if not identity and not standalone and process.poll():
            # The launcher ended before it named a batch. Show its own reason.
            with open(log.name, encoding='utf-8', errors='replace') as output:
                reasons = [line.strip() for line in output.read(1024*1024).splitlines() if line.startswith(('cx-workflow: ', 'cx: '))]
            # The launcher may add notes of its own after the reason.
            reasons = [line for line in reasons if line.startswith('cx-workflow: ')] or reasons
            if reasons:
                raise ValueError('Start failed: ' + reasons[-1].split(': ', 1)[1][:3000] + ' (log: ' + log.name + ')')
        hint = '. After reconciliation use ' + resume_command(identity) if identity else ''
        raise ValueError('Scheduler startup unconfirmed. Inspect before retrying ' + log.name + hint)


def batch_selection(store, identity, cli, account):
    if not UUID.fullmatch(identity):
        raise ValueError('Expected a full batch ID for resume')
    directory = Path(store)/'workflows'/'batches'/identity
    if directory.resolve() != directory.absolute():
        raise ValueError('Unsafe batch store path')
    try:
        batch = json.loads(read_regular(directory/'state.json', 8*1024*1024))
    except FileNotFoundError:
        raise ValueError('No batch '+identity+' in this project. Check the ID and run from, or pass, the project it was started in') from None
    if not isinstance(batch, dict) or batch.get('id') != identity or not isinstance(batch.get('identity', {}), dict):
        raise ValueError('Invalid saved batch identity')
    selected = batch.get('identity', {})
    agent, name = selected.get('platform'), selected.get('account')
    if ((agent is not None and agent not in ('codex', 'claude')) or
            (name is not None and (not isinstance(name, str) or not re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', name)))):
        raise ValueError('Invalid saved batch CLI or account')
    conflicts = [f'{flag} supplied {supplied!r}, saved {saved!r}'
                 for flag, supplied, saved in [('--cli', cli, agent), ('--account', account, name)]
                 if supplied and saved and supplied != saved]
    if conflicts:
        raise ValueError('Batch identity mismatch: ' + ', '.join(conflicts))
    # Older records may lack one or both values. Keep ordinary selection then.
    print((agent or '') + '|' + (name or ''))


def batch_identity(store, value):
    """Resolve the short batch ID shown in Sessions and listings. Views only."""
    if UUID.fullmatch(value):
        return value
    if not re.fullmatch(r'[0-9a-f]{8}[0-9a-f-]*', value):
        raise ValueError('Expected a batch ID, or at least its first eight characters')
    root = Path(store)/'workflows'/'batches'
    matches = [entry.name for entry in root.iterdir()
               if UUID.fullmatch(entry.name) and entry.name.startswith(value)] if root.is_dir() else []
    if len(matches) != 1:
        raise ValueError('Several batches start with '+value+'. Use the full ID' if matches else
                         'No batch in this project starts with '+value)
    return matches[0]


def can_merge(batch, issue, seen=()):
    """Whether an issue of a batch can still be merged, for example after an answer."""
    row = next((row for row in batch['plan'] if row['issue'] == issue), None)
    if not row or issue in seen:
        return False
    if row['outcome'] == 'skipped':
        return bool(row.get('unmerged')) and all(can_merge(batch, n, (*seen, issue)) for n in row['unmerged'])
    return row['outcome'] in ('merged', 'pending', 'announcing', 'running', 'needs-recovery', 'interrupted', 'blocked', 'paused', 'stopped')


def outside_reason(outside):
    """Why an issue waits for others that are not part of its queue."""
    if not outside:
        return 'CX checks whether the issues that it depends on are closed'
    names = lambda hidden: [display_text(item['name'], 200) for item in outside if isinstance(item, dict) and isinstance(item.get('name'), str) and bool(item.get('hidden')) is hidden][:20]
    from cx_workflows import display_text
    needed = [item for item in outside if isinstance(item, dict) and item.get('check') and item.get('commit')]
    outside = [item for item in outside if item not in needed]
    waits, hidden = names(False), names(True)
    reasons = [f'waits for {", ".join(waits)}, which {"is" if len(waits) == 1 else "are"} still open and not part of this queue'] if waits else []
    if hidden:
        reasons.append(f'waits for {", ".join(hidden)}, which CX cannot see. Give the GitHub token access to that repository, or take it out of the issue')
    for item in needed[:5]:
        name, check, commit, pull = (display_text(str(item.get(key) or ''), 120) for key in ('name', 'check', 'commit', 'pull'))
        reasons.append(f'waits for {name}, which is not merged yet and not part of this queue. The check {check} needs its commit {commit}' if not item.get('closed') else
                       f'waits for commit {commit}, because the check {check} needs it. Pull request {pull} is closed, but the commit is not in the default branch. Correct the check with --check-for or --skip-check')
    return '. It also '.join(reasons)


def batch_snapshot(store, identity, isolated=None):
    from cx_workflows import display_text, workflow_summary, next_command, recovery_summary

    def record(directory, key):
        if not UUID.fullmatch(key) or directory.resolve() != directory.absolute():
            raise ValueError('Invalid batch or workflow path')
        state = json.loads(read_regular(directory/'state.json', 8*1024*1024))
        if state['id'] != key:
            raise ValueError('Unexpected batch or workflow ID')
        return state

    def totals(values):
        result = {}
        for name in ('input', 'output', 'cached', 'wallMs', 'rounds'):
            counts = [value.get(name) for value in values]
            result[name] = sum(counts) if all(type(n) is int for n in counts) else None
        return result

    root = Path(store)/'workflows'
    batch = record(root/'batches'/identity, identity)
    if not 1 <= len(batch['plan']) <= 2000:
        raise ValueError('Invalid batch plan')
    rows = []
    recovery = None
    stopped = batch['status'] in ('running', 'posting', 'planned', 'waiting-load', 'waiting-limit', 'waiting-github', 'waiting-place', 'waiting-day') and not batch.get('dryRun') and not scheduler_alive(store, identity)
    for item in batch['plan']:
        child = item.get('workflowId')
        number = item['issue']
        if type(number) is not int:
            raise ValueError('Invalid batch issue')
        outcome = display_text(item['outcome'], 32)
        counts = totals([])
        sha = question = summary = None
        wait_reason = None
        if child:
            try:
                state = record(root/child, child)
                if state.get('batchId') != identity or state['brief']['github']['issue'] != number:
                    raise ValueError('Unexpected batch child')
                report = state.get('issueReport') or {}
                if report.get('mergeSha'):
                    sha = display_text(report['mergeSha'], 64)
                if report.get('decisionsNeeded'):
                    question = display_text(report['decisionsNeeded'][0], 240)
                display = child_display(store, state)
                if display['status'] == 'needs-recovery':
                    outcome = 'needs-recovery'
                    recovery = recovery or next_command(display, outcome, root=root/child)
                summary = workflow_summary(state, root.parent.name)
                counts = totals(list(summary.get('measurements', {}).values()))
                counts['rounds'] = (state.get('preset') or {}).get('rounds', 0)
                if type(counts['rounds']) is not int:
                    counts['rounds'] = None
                if outcome == 'running':
                    outcome = summary['state']
                    wait_reason = summary.get('waitReason')
            except FileNotFoundError:
                counts = totals([{}])
                # Removed after its end, or while the batch was running. The scheduler learns that later.
                removed = (root/'batches'/identity/f'removed-{child}.json').is_file()
                outcome = outcome if outcome in ('merged', 'completed', 'cancelled', 'failed') else 'cancelled' if removed else 'unavailable'
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
                if isolated is None:
                    raise
                counts = totals([{}])  # One damaged record must not hide the others.
                outcome, isolated[child] = 'unavailable', type(error).__name__
        if stopped and (outcome in ('running', 'waiting', 'initializing', 'ready') or (child and outcome == 'pending')):
            outcome = 'stopped'
        reason = wait_reason or item.get('error') or item.get('reason', '')
        if item.get('unmerged'):
            reason = 'unmerged ' + ', '.join('#'+str(n) for n in item['unmerged'][:20])
            if outcome == 'skipped' and all(can_merge(batch, n) for n in item['unmerged']):
                # The batch takes it back by itself as soon as the others go on.
                outcome, words = 'pending', dict(blocked='which has a question', paused='which is paused')
                states = {row['issue']: row['outcome'] for row in batch['plan']}
                left = [n for n in item['unmerged'] if states.get(n) != 'merged']
                waits_on = 'waits for ' + ', '.join('#'+str(n) for n in left[:20])
                if len(left) == 1:
                    waits_on += ', ' + (words | {'needs-recovery': 'which was interrupted'})[states[left[0]]] if states.get(left[0]) in ('blocked', 'paused', 'needs-recovery') else ''
        counts['tokens'] = (counts['input'] + counts['output']
                            if None not in (counts['input'], counts['output']) else None)
        if outcome == 'pending' and item.get('parked') is True:
            reason = 'its card is in a column that CX leaves alone'
        elif outcome == 'pending' and (batch.get('supervised') is True or batch.get('stopped') is True or item.get('recheck')) and not child and (item.get('outside') or item.get('outside') is None and (item.get('missing') or item.get('elsewhere') or item.get('commits') or item.get('recheck'))):
            reason = outside_reason(item.get('outside')) + ('. This queue is not supervised any more. Hand it over again, so that the issue can start then' if batch.get('stopped') is True else '')
        elif outcome == 'pending' and item.get('retryAt'):
            reason = 'GitHub did not answer when it started. CX tries again'
        elif outcome == 'pending' and item.get('outcome') == 'skipped':
            reason = waits_on
        elif outcome == 'pending':
            open_rows = {row['issue'] for row in batch['plan'] if row['outcome'] in ('pending', 'running', 'needs-recovery', 'interrupted')}
            waits = [n for n in [*(item.get('dependencies') or []), *(item.get('overlaps') or [])] if n in open_rows]
            heavy = batch.get('exclusive') or []
            waits += [row['issue'] for row in batch['plan'] if number in heavy and row['issue'] in heavy and row['issue'] != number and row['outcome'] == 'running']
            if waits:
                reason = 'waits for ' + ', '.join('#'+str(n) for n in dict.fromkeys(waits))
                # Two issues that only mention the same file wait for each other as well. Say so, because it looks slow.
                same = [n for n in dict.fromkeys(item.get('overlaps') or []) if n in open_rows and n not in (item.get('dependencies') or [])]
                files = [name for name in item.get('overlapFiles') or [] if isinstance(name, str)]
                if same and files:
                    reason += ', because ' + ('it names' if len(waits) == 1 else 'they name') + ' the same file' + ('s' if len(files) > 1 else '') + ': ' + ', '.join(files[:3])
        # Also right after an answer, when the batch has not saved yet that it goes on
        working = bool(summary) and summary['state'] in ('ready', 'running', 'waiting', 'initializing') and not summary.get('queued')
        rows.append(dict(working=working, ready=outcome == 'pending' and (not reason or bool(item.get('retryAt'))), retried=item.get('retried') if type(item.get('retried')) is int else 0, parked=outcome == 'pending' and item.get('parked') is True, mergeSha=sha, question=question, issue=number, workflowId=child, outcome=outcome, summary=summary,
                         reason=display_text(reason, 240), **counts))
    snapshot = dict(id=identity, status=display_text(batch['status'], 32), saved=display_text(batch['status'], 32), alive=scheduler_alive(store, identity),
                    issues=rows, totals=totals(rows), cli=(batch.get('identity') or {}).get('platform'), account=(batch.get('identity') or {}).get('account'))
    snapshot['stopped'] = batch.get('stopped') is True
    chosen = [option[9:] for option in batch.get('shared') or [] if isinstance(option, str) and option.startswith('--limits=')]
    snapshot['tier'] = chosen[-1] if chosen and chosen[-1] in ('extended', 'marathon') else 'standard'
    # An issue that has not started yet gets these at its start.
    own = dict(re.fullmatch(r'#?(\d+)=(standard|extended|marathon)', option[13:]).groups() for option in batch.get('shared') or []
               if isinstance(option, str) and re.fullmatch(r'--limits-for=#?\d+=(?:standard|extended|marathon)', option))
    for row in rows:
        if not row['workflowId']:
            row['tier'] = own.get(str(row['issue']), snapshot['tier'])
    snapshot['rest'] = display_text(batch['rest'], 40) if isinstance(batch.get('rest'), str) else None
    snapshot['places'] = batch['places'] if type(batch.get('places')) is int else None
    snapshot.update(engine=display_text(batch.get('engine') or '', 16) or None, moving=batch.get('moving') is True, service=display_text(batch.get('service') or '', 80) or None)
    snapshot['max'] = batch['max'] if batch.get('parallel') is True and type(batch.get('max')) is int else 1
    snapshot['repository'] = display_text((batch.get('brief') or {}).get('repository') or '', 4096) or None  # The folder inside the containers
    if isinstance(batch.get('board'), dict):
        others = batch['board'].get('others')
        snapshot['board'] = dict(ref=display_text(batch['board'].get('ref') or '', 200), key=display_text(batch['board'].get('key') or '', 200) or None, title=display_text(batch['board'].get('title') or '', 200),
                                 error=display_text(batch['board'].get('error') or '', 240) or None, next=display_text(batch['board'].get('next') or '', 40) or None,
                                 taken=[display_text(name, 60) for name in batch['board'].get('taken') or []][:20],
                                 left={display_text(name, 60): numbers[:50] for name, numbers in list((batch['board'].get('left') or {}).items())[:20]})
        if batch['board'].get('linkError'):
            snapshot['board']['linkError'] = display_text(batch['board']['linkError'], 240)
        if batch['board'].get('missing'):
            snapshot['board'].update(missing=display_text(batch['board']['missing'], 1000), has=display_text(batch['board'].get('has') or '', 1500))
        if isinstance(others, dict) and others:
            snapshot['board']['others'] = {display_text(name, 200): numbers[:50] for name, numbers in list(others.items())[:20]}
    if isinstance(batch.get('outage'), dict):
        snapshot['outage'] = dict(since=display_text(batch['outage'].get('since') or '', 40), answers=batch['outage'].get('answers') is True, error=display_text(batch['outage'].get('error') or '', 240))
    # What a saved answer waits for. An older version of CX does not know this, so nothing is shown then.
    snapshot['watch'] = [display_text(name, 200) for name in batch['watch'] if isinstance(name, str)][:20] if isinstance(batch.get('watch'), list) else None
    snapshot['github'] = display_text((batch.get('github') or {}).get('repository') or '', 200) or None
    if isinstance(batch.get('watched'), dict) and isinstance(batch['watched'].get('rows'), list):
        snapshot['watched'] = dict(at=display_text(batch['watched'].get('at') or '', 40), rows=[
            dict(asked=display_text(row.get('asked') or '', 200), name=display_text(row.get('name') or '', 200), mark=row.get('mark') if row.get('mark') in ('open', 'done', 'dropped', 'hidden', 'unproven') else 'hidden',
                 line=display_text(row.get('line') or '', 900)) for row in batch['watched']['rows'][:20] if isinstance(row, dict)])
    if isinstance(batch.get('watchFailed'), dict):
        snapshot['watchFailed'] = dict(since=display_text(batch['watchFailed'].get('since') or '', 40), error=display_text(batch['watchFailed'].get('error') or '', 240))
    if isinstance(batch.get('refused'), dict):
        snapshot['refused'] = {str(number): display_text((value or {}).get('reason') or '', 240) for number, value in list(batch['refused'].items())[:100]}
    if batch['status'] == 'finished' and any(row['outcome'] in ('pending', 'blocked', 'paused') and not row['parked'] for row in rows):
        snapshot['status'] = 'waiting'  # Nothing runs now, but it is not over.
    if recovery:
        snapshot.update(status='needs-recovery', nextCommand=recovery, summary=recovery_summary(recovery))
    elif stopped:
        snapshot.update(status='stopped', resume=resume_command(identity))
    total = snapshot['totals']
    total['tokens'] = total['input'] + total['output'] if None not in (total['input'], total['output']) else None
    if type(batch.get('budget')) is int:
        snapshot.update(budget=batch['budget'], budgetReached=batch.get('budgetReached') is True)
    return snapshot


def batch_report(store, identity):
    """The snapshot for scripts. It names the issues that cannot be read and still shows the others."""
    isolated = {}
    return dict(batch_snapshot(store, identity, isolated), unreadable=isolated)


def batch_lines(snapshot):
    def metrics(row):
        return ' '.join(key+'='+('?' if row[key] is None else str(row[key]))
                        for key in ('rounds', 'tokens', 'input', 'output', 'cached', 'wallMs'))

    lines = ['Batch ' + snapshot['id'] + ' ' + snapshot['status'], 'Total ' + metrics(snapshot['totals'])]
    if 'nextCommand' in snapshot:
        lines[1:1] = [snapshot['summary'], snapshot['nextCommand']]
    elif 'resume' in snapshot:
        lines.insert(1, snapshot['resume'])
    if 'budget' in snapshot:
        lines.append(f"Token budget {snapshot['budget']}" + (' reached' if snapshot['budgetReached'] else ''))
    for row in snapshot['issues']:
        lines.append(f"#{row['issue']} {row['outcome']} {(row['workflowId'] or '-')[:8]} " +
                     (row['mergeSha'] + ' ' if row['mergeSha'] else '') +
                     (row['question'] + ' ' if row['question'] else '') +
                     (row['reason'] + ' ' if row['reason'] else '') + metrics(row))
    return lines


def view(operation, store, all_projects, as_json, identity, batch=''):
    from cx_workflows import duration
    import select
    import termios
    import tty

    live = operation == 'watch' and sys.stdin.isatty() and sys.stdout.isatty()

    def render():
        if batch:
            if as_json == 'true':
                print(json.dumps(batch_report(store, batch_identity(store, batch))))
                return
            snapshot = batch_snapshot(store, batch_identity(store, batch))
            lines = batch_lines(snapshot)
            if live:
                width, height = os.get_terminal_size()
                print('\033[H\033[2J', end='')
                lines = [line[:width] for line in lines[:max(1, height-1)]]
            print('\n'.join(lines), flush=True)
            return
        rows, tail = snapshots(Path(store), all_projects == 'true', identity)
        if as_json == 'true':
            print(json.dumps(rows))
            return
        width, height = os.get_terminal_size() if live else (512, 2048)
        table = [['ID', 'TASK', 'STATE', 'PHASE', 'WORKER', 'ELAPSED', 'CHECK', 'PR', 'PROJECT']]
        for row in rows:
            if operation == 'watch' and not identity and not row['running'] and not row.get('resume'):
                continue
            worker = row['worker']
            if row['workerId']:
                worker += '/' + row['workerId'][:8]
            task = row['task'][:max(6, width-70)]
            table.append([row['shortId'], task, row['state'], row['phase'], worker,
                          duration(row['elapsedSeconds']), row['lastCheck'] or '-',
                          '#'+str(row['pr']) if row['pr'] else '-', row['project']])
        sizes = [max(map(len, column)) for column in zip(*table)]
        lines = [' '.join(value.ljust(size) for value, size in zip(record, sizes)).rstrip()
                 for record in table]
        lines.extend(row['shortId'] + ' waiting for ' + row['waitReason']
                     for row in rows if row.get('waitReason'))
        lines.extend(dict.fromkeys(row['resume'] for row in rows if row.get('resume')))
        if operation == 'watch':
            for row in rows:
                if identity or row['running']:
                    for role, values in row.get('measurements', {}).items():
                        lines.append(row['shortId'] + ' ' + role + ' ' + ' '.join(
                            key + '=' + ('unknown' if value is None else str(value))
                            for key, value in values.items()))
        if identity:
            lines += ['Worker output'] + (tail[-max(1, height-5):] or ['No current output'])
        if live:
            lines = ['Workflows   q quit'] + lines[:max(0, height-2)]
            print('\033[H\033[2J', end='')
        print('\n'.join(line[:width] for line in lines), flush=True)

    if not live:
        return render()
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        print('\033[?1049h', end='')
        while True:
            render()
            if select.select([fd], [], [], 2)[0] and os.read(fd, 1) in (b'q', b'Q', b''):
                return
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)
        print('\033[?1049l', end='', flush=True)


def main():
    if sys.argv[1:2] == ['batch-selection']:
        return batch_selection(*sys.argv[2:])
    if sys.argv[1:2] == ['background-batch']:
        return background_batch(*sys.argv[2:5], sys.argv[5:])
    if sys.argv[1:2] == ['view']:
        return view(*sys.argv[2:])
    if sys.argv[1:2] == ['revision-ui']:
        data = sys.stdin.buffer.read(98305)
        if len(data) > 98304:
            raise ValueError('Revision request too large')
        request = json.loads(data)
        if not isinstance(request, dict):
            raise ValueError('Invalid revision request')
        print(json.dumps(revision_ui(sys.argv[2], sys.argv[3], request), ensure_ascii=False))
        return 0
    if sys.argv[1:2] == ['after-exit']:
        cleanup_after_exit(sys.argv[2], sys.argv[3])
        return 0
    if sys.argv[1:2] == ['control-ui']:
        result = control(sys.argv[2], sys.argv[3], sys.argv[4])
        if isinstance(result, dict):
            raise ValueError(result['message'])
        print(json.dumps(dict(ok=result == 0)))
        return result
    if sys.argv[1:2] == ['answer']:
        print(json.dumps(answer(sys.argv[2], sys.argv[3], sys.argv[4:])))
        return 0
    if sys.argv[1:2] == ['control']:
        if '--container-gone' in sys.argv[5:] and any(
                flag.startswith('-') and flag not in ('--container-gone', '--reconciled', '--cleanup-only',
                                                       '--abandon-native', '--stop-leftovers')
                for flag in sys.argv[5:]):
            raise ValueError('Unknown missing-container recovery option')
        if sys.argv[3] == 'resume' and any(flag.startswith('-') and flag != '--fresh-checks' for flag in sys.argv[5:]):
            raise ValueError('Unknown option for resume. Use --fresh-checks or no option')
        if '--fresh-checks' in sys.argv[5:]:
            if sys.argv[3] != 'resume':
                raise ValueError('Use --fresh-checks with resume')
            return control(sys.argv[2], 'resume', sys.argv[4], fresh_checks=True)
        if sys.argv[3] == 'leftovers':
            parser = argparse.ArgumentParser(prog='cx workflows leftovers ID', allow_abbrev=False)
            parser.add_argument('project', nargs='?')
            parser.add_argument('--stop', action='store_true')
            parser.add_argument('--authorize', action='store_true')
            args = parser.parse_args(sys.argv[5:])
            if args.stop != args.authorize:
                raise ValueError('To stop them, use leftovers ID --stop --authorize')
            return control(sys.argv[2], 'leftovers', sys.argv[4], stop_leftovers=args.stop)
        if '--between-steps' in sys.argv[5:]:
            if sys.argv[3] != 'pause':
                raise ValueError('Use --between-steps with pause')
            print(json.dumps(dict(id=sys.argv[4], operation='pause', ok=control(sys.argv[2], 'pause', sys.argv[4], between_steps=True) == 0)))
            return 0
        if sys.argv[3] == 'revise':
            return control(sys.argv[2], 'revise', sys.argv[4], revision_options=sys.argv[5:])
        result = control(sys.argv[2], sys.argv[3], sys.argv[4], '--reconciled' in sys.argv[5:], '--cleanup-only' in sys.argv[5:], '--abandon-native' in sys.argv[5:], '--stop-leftovers' in sys.argv[5:], proceed='--continue' in sys.argv[5:], container_gone='--container-gone' in sys.argv[5:])
        if isinstance(result, dict):
            print(json.dumps(result))
            return 0
        if result == 0 and sys.argv[3] in ('pause', 'cancel', 'recover', 'cleanup'):
            print(json.dumps(dict(id=sys.argv[4], operation=sys.argv[3], ok=True)))
        return result
    args = sys.argv[1:]
    if args[:2] != ['docker', 'run']:
        raise ValueError('Expected launcher Docker arguments')
    with tempfile.TemporaryDirectory(prefix='cx-workflow-host-') as directory:
        with bind_in(directory, 'control.sock', lambda name: Server(name, Handler)) as server:
            server.arguments = args
            server.store = Path(os.environ['CX_WORKFLOW_HOST_STORE'])
            server.registry = Path(os.environ['CX_WORKFLOW_PROJECTION_DIR'])
            with callable_session(server):
                threading.Thread(target=server.serve_forever, daemon=True).start()
                mount = ['--mount', 'type=bind,src='+directory+',dst=/cx-workflow-host,readonly', '--env', 'CX_WORKFLOW_HOST_SOCKET=/cx-workflow-host/control.sock']
                if '--name' in args:
                    instance = os.environ.get('CX_HOST_BATCH_INSTANCE') or uuid.uuid4().hex
                    if os.environ.get('CX_HOST_BATCH_INSTANCE'):
                        mount += ['--env', 'CX_BATCH_FOREGROUND=1']
                    name = args[args.index('--name')+1]
                    mount += ['--label', 'io.cx.batch.instance='+instance, '--env', 'CX_BATCH_SERVICE='+name+'/'+instance]
                try:
                    return subprocess.call([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py'))]+args[:2]+mount+args[2:])
                finally:
                    server.shutdown()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        if sys.argv[1:2] == ['revision-ui']:
            print(json.dumps(dict(error='Revision unavailable or outcome unknown; inspect/reconcile before a fresh preview. No automatic retry.')))
        elif sys.argv[1:2] == ['control-ui']:
            print(json.dumps(dict(error=str(error)[:240])))
        else:
            print('cx: '+str(error), file=sys.stderr)
        sys.exit(1)
