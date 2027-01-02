"""Run one CX conversation without a terminal, and guard it with a lock.

The driver starts the normal launcher, so a conversation keeps the project
mounts, account, environment and limits that it has in a terminal. It reports
the same events for Codex (app-server) and Claude (stream-json):

  ready       dict(id)                  the native conversation is open
  working     dict()                    a turn started, also without a prompt
  text        dict(text, agent)         one finished block of the reply
  step        dict(text, agent)         a tool started
  agent       dict(agent, name, state)  a subagent started or ended
  ask         dict(key, kind, ...)      a question or an approval
  ask-ended   dict(key)                 the request is no longer open
  background  dict(count)               work continues after the reply
  limits      dict(limits)              how much of the account's limits is used
  done        dict(status, error)       completed, interrupted or failed
  exit        dict(error)               the process ended
"""
import asyncio
import collections
import contextlib
import datetime
import errno
import fcntl
import json
import os
import re
import signal
import stat
import subprocess
import time
import uuid
from pathlib import Path

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
LINE_LIMIT = 64 * 1024 * 1024


class Busy(Exception):
    """Another process has the conversation open."""

    def __init__(self, record):
        super().__init__('This conversation is open ' + ('in Discord' if record.get('holder') == 'discord' else 'on the computer'))
        self.record = record


class ConversationFile:
    """One small file per conversation: a kernel lock plus where it belongs.

    The lock disappears with the last process that holds the open file. The
    record stays, because native history only knows the path inside the
    container, not the project.
    """

    def __init__(self, data_home, agent, identity=None):
        if agent not in ('codex', 'claude') or identity is not None and not UUID.fullmatch(identity):
            raise ValueError('Expected a CLI and a full conversation ID')
        self.root, self.agent = Path(data_home) / 'conversations', agent
        # A new Codex conversation has no ID yet. Its lock starts under another name.
        self.path = self.root / (f'{agent}-{identity}.json' if identity else f'.new-{uuid.uuid4()}')
        self.fd = None

    def _open(self, flags):
        fd = os.open(self.path, flags | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            os.close(fd)
            raise ValueError('Unsafe conversation record')
        return fd

    @staticmethod
    def _load(fd):
        with contextlib.suppress(ValueError, UnicodeDecodeError):
            value = json.loads(os.pread(fd, 65536, 0))
            if isinstance(value, dict):
                return value
        return {}

    def _directory(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink():
            raise ValueError('Unsafe conversation directory')

    def read(self):
        try:
            fd = self._open(os.O_RDONLY)
        except FileNotFoundError:
            return {}
        try:
            return self._load(fd)
        finally:
            os.close(fd)

    def note(self, project, account):
        """Remember the project of a conversation that has no record yet."""
        self._directory()
        with contextlib.suppress(FileExistsError):
            fd = self._open(os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            os.write(fd, json.dumps(dict(holder='terminal', project=project, account=account), ensure_ascii=False).encode() + b'\n')
            os.close(fd)

    def locked(self):
        """Whether any process holds the lock now."""
        if self.fd is not None:
            return True
        try:
            fd = self._open(os.O_RDWR)
        except FileNotFoundError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)

    def acquire(self, holder, project, account):
        self._directory()
        fd = self._open(os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            record = self._load(fd)
            os.close(fd)
            raise Busy(record) from None
        except BaseException:
            os.close(fd)
            raise
        data = json.dumps(dict(holder=holder, project=str(project), account=account, opened=int(time.time())), ensure_ascii=False).encode() + b'\n'
        os.pwrite(fd, data, 0)
        os.ftruncate(fd, len(data))
        self.fd = fd

    def remember_return(self, notice):
        """Leave one bounded notice for the launcher acquiring this lock."""
        record = self._load(self.fd)
        record['return_notice'] = notice
        data = json.dumps(record).encode() + b'\n'
        os.pwrite(self.fd, data, 0)
        os.ftruncate(self.fd, len(data))

    def adopt(self, identity):
        """Give the lock of a new conversation its final name. The lock is kept."""
        target = self.root / f'{self.agent}-{identity}.json'
        # An ID returned by a new native process cannot displace a live
        # terminal's lock (or appropriate a previous terminal's handoff).
        os.link(self.path, target)
        self.path.unlink()
        self.path = target

    def release(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
            if self.path.name.startswith('.new-'):
                self.path.unlink(missing_ok=True)


def boot_time():
    with contextlib.suppress(OSError, ValueError, StopIteration):
        return next(int(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime '))
    return 0


def process_start(pid):
    """When a process started, or None if it does not exist or is not ours."""
    try:
        if os.stat(f'/proc/{pid}').st_uid != os.getuid():
            return None
        fields = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()
        return boot_time() + int(fields[19]) / os.sysconf('SC_CLK_TCK')
    except (OSError, ValueError, IndexError):
        return None


def launches(root):
    """Terminal sessions that the launcher noted, with the time that they ran."""
    found, boot = [], boot_time()
    for file in Path(root).glob('launch-*.json'):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            item = json.loads(file.read_text()[:65536])
            began = None if item['ended'] else process_start(int(item['pid']))
            # The launcher starts before its note. A later process reuses the ID.
            running = began is not None and began <= item['started'] + 2
            # Without an end, the launcher was killed hard. It ended at an unknown time,
            # but not after the computer restarted.
            unknown = boot if item['started'] < boot else item['started'] + 7 * 86400
            found.append(dict(agent=item['agent'], project=item['project'], account=item['account'], pid=int(item['pid']), started=item['started'],
                              join=item.get('join') is True, conversation=item.get('conversation'), pending=item.get('pending'),
                              running=running, known=running or bool(item['ended']), until=item['ended'] or (time.time() if running else unknown)))
    return found


def close_notes(root, seen, now):
    """Note the end of terminals that were killed. seen keeps since when each one is gone."""
    gone, boot = {}, boot_time()
    for file in Path(root).glob('launch-*.json'):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            item = json.loads(file.read_text()[:65536])
            began = None if item['ended'] else process_start(int(item['pid']))
            if item['ended'] or began is not None and began <= item['started'] + 2:
                continue
            gone[file.name] = seen.get(file.name, now)
            # The container can outlive its launcher for a moment.
            if now - gone[file.name] >= 300:
                temporary = file.with_name(f'.{file.name}.{os.getpid()}')
                # A restart of the computer ended it, not the moment when the bot saw it.
                temporary.write_text(json.dumps(dict(item, ended=boot if item['started'] < boot else now)))
                temporary.chmod(0o600)
                os.replace(temporary, file)
    return gone


def match_launch(found, agent, created):
    """Where a conversation began, if every terminal that may have run then agrees."""
    ran = [item for item in found if item['agent'] == agent and item['started'] - 1 <= created <= item['until'] + 1]
    return ran[0] if len({(item['project'], item['account']) for item in ran}) == 1 else None


def terminals(found, agent, identity, project, updated, own):
    """Running terminals that have a conversation open: (surely, possibly).

    A terminal can open other conversations than the one it started with. It is
    possible when the conversation changed while that terminal ran, and the last
    change did not come from Discord.
    """
    running = [item for item in found if item['running'] and item['agent'] == agent]
    surely = [item for item in running if item['conversation'] == identity]
    possibly = [item for item in running if item['conversation'] is None and item['project'] == project
                and item['started'] <= updated + 1] if updated > own + 5 else []
    return surely, possibly


class DriverError(Exception):
    pass


class RpcRefused(DriverError):
    """A definite error response, distinct from a lost connection or timeout."""


def session_container(pid, started):
    """The running container of a launcher process, or None."""
    try:
        names = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}'], stderr=subprocess.DEVNULL, timeout=5)
        return next((name for name in names.decode().split() if re.fullmatch(rf'cx-\d+-{int(pid)}', name)
                     and abs(int(name.split('-')[1]) - started) < 120), None)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None


def local_workflows(pid, started):
    """Return local tasks, or None when the session could not be checked."""
    try:
        names = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}'], stderr=subprocess.DEVNULL, timeout=5)
        name = next(name for name in names.decode().split() if re.fullmatch(rf'cx-\d+-{int(pid)}', name)
                    and abs(int(name.split('-')[1]) - started) < 120)
        output = subprocess.check_output(['docker', 'exec', name, 'node', '/usr/local/bin/cx-workflow', 'session-activity'],
                                         stderr=subprocess.DEVNULL, timeout=5)
        tasks = json.loads(output[:65536])
        if not isinstance(tasks, list) or len(tasks) > 64 or any(
                not UUID.fullmatch(item['id']) or item['role'] not in ('consumer', 'worker') for item in tasks):
            return None
        return [f"{shorten(item['task'], 80)} ({item['id'][:8]}, {item['role']})" for item in tasks]
    except (StopIteration, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, RecursionError):
        return None


def end_container(pid, started=None, grace=10):
    """Stop the one container that a launcher process started.

    The launcher names it cx-<time>-<its own process ID>. The time guards
    against a process ID that the system has used again.
    """
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        names = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, timeout=15).stdout
        for name in names.split():
            found = re.fullmatch(rf'cx-([0-9]+)-{int(pid)}', name)
            if found and (started is None or abs(int(found[1]) - started) < 120):
                subprocess.run(['docker', 'stop', '-t', str(grace), name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=grace + 30)
                return True
    return False


def shorten(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def model_choices(rows, agent):
    """Use the connected assistant's catalog, including account-specific aliases."""
    choices = {}
    for item in rows:
        if not isinstance(item, dict) or item.get('hidden'):
            continue
        key = item.get('value' if agent == 'claude' else 'id')
        if not isinstance(key, str) or not key or key in choices:
            continue
        if agent == 'claude':
            levels = item.get('supportedEffortLevels') if item.get('supportsEffort') else []
        else:
            levels = [entry.get('reasoningEffort') for entry in item.get('supportedReasoningEfforts') or []
                      if isinstance(entry, dict)]
        levels = list(dict.fromkeys(v for v in levels or [] if isinstance(v, str) and v))
        choices[key] = dict(label=item.get('displayName') or key, levels=levels,
                            resolved=item.get('resolvedModel') or key, default=item.get('defaultReasoningEffort'))
    if not choices:
        raise DriverError('The assistant did not provide a model list.')
    return choices


def check_choice(choices, model, effort):
    if model not in choices:
        raise DriverError('This model is unavailable for this account.')
    if effort is not None and effort not in choices[model]['levels']:
        raise DriverError('This model does not support that effort level.')


class Driver:
    agent = None
    joined = False

    def __init__(self, cx, project, account, emit, *, identity=None, environment=None, log=lambda text: None):
        self.cx, self.project, self.account, self.emit = str(cx), str(project), account, emit
        self.identity, self.log = identity, log
        self.options, self.extra, self.policy = [], [], dict(sandbox='danger-full-access')
        self.environment = dict(os.environ if environment is None else environment)
        self.process = None
        self.active = False
        self.active_since = 0
        self.closing = False
        self.background = 0
        self.workflows = []
        self.workflows_unknown = False
        self.next_idle_probe = self.idle_delay = 0
        self.probing = asyncio.Lock()
        self.background_names = []
        self.began = {}       # When each background task started, or was first seen
        self.scheduled = 0    # Prompts that the assistant scheduled in this session
        self.context = None   # Tokens in the context, and how many fit
        self.queued = 0
        self.ownership = asyncio.Lock()
        self.released = False
        self.asks = {}
        self.known_settings = None  # Model settings that change_model compares with the assistant itself
        self.errors = collections.deque(maxlen=20)
        self.tasks = []
        self.last_used = time.monotonic()
        self.started = time.time()

    @property
    def busy(self):
        return self.active or self.background > 0 or bool(self.asks)

    @property
    def waiting(self):
        """Nothing happens until the owner answers."""
        return bool(self.asks) and not self.background

    async def activity(self):
        async with self.probing:
            if self.alive and not self.closing:
                await self.prepare_return()
                tasks = await asyncio.to_thread(local_workflows, self.process.pid, self.started)
                self.workflows_unknown = tasks is None
                if tasks is not None:  # A failed check does not end a workflow.
                    self.workflows = tasks
        return self.return_tasks() or self.workflows or self.workflows_unknown

    def return_tasks(self):
        return self.background_names if len(self.background_names) == self.background else [None] * self.background

    async def prepare_return(self):
        """Refresh background state without blocking the native event reader."""

    def work(self):
        """What still runs in the background, as pairs of a name and a start time."""
        return [(name, None) for name in self.return_tasks()]

    def timed(self, tasks):
        """Pairs for (key, name). Keep the first time of a task, and forget finished ones."""
        self.began = {key: self.began.get(key) or time.time() for key, _ in tasks}
        return [(name, self.began[key]) for key, name in tasks]

    async def limits(self):
        """The limits of the account, if the assistant can tell them without a turn."""

    @property
    def alive(self):
        return self.process is not None and self.process.returncode is None

    def arguments(self):
        raise NotImplementedError

    async def start(self, timeout=90, keep=()):
        """keep: descriptors that the launcher holds as long as the container runs."""
        environment = dict(self.environment, CX_CONVERSATION_LOCKED='1')
        for name in ('CX_SESSION_MENU', 'CX_SESSION_SUPERVISED', 'CX_SESSION_CHILD', 'CX_SESSION_OPEN', 'CX_SESSION_ROUTE'):
            environment.pop(name, None)
        self.process = await asyncio.create_subprocess_exec(
            self.cx, self.project, '--agent', self.agent, '--account', self.account, *self.extra, '--', *self.options, *self.arguments(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=environment, start_new_session=True, limit=LINE_LIMIT, pass_fds=tuple(keep))
        self.started = time.time()
        self.tasks = [asyncio.create_task(self._read()), asyncio.create_task(self._read_errors())]
        try:
            await asyncio.wait_for(self.handshake(), timeout)
        except (asyncio.TimeoutError, DriverError, ConnectionError) as error:
            await self.close(force=True)
            detail = self.failure()
            raise DriverError(detail or str(error) or 'The assistant did not start in time') from None

    def failure(self):
        """The launcher's own last message, without terminal codes."""
        lines = [line for line in self.errors if line]
        chosen = next((line for line in reversed(lines) if line.startswith('cx: ')), lines[-1] if lines else '')
        return shorten(chosen.removeprefix('cx: '), 400)

    async def _read_errors(self):
        while True:
            try:
                line = await self.process.stderr.readline()
            except ValueError:
                continue
            if not line:
                return
            if line.startswith(b'cx: Scratch restore failed.'):
                await self.emit('scratch-warning', {})
                continue
            self.errors.append(re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', line.decode('utf-8', 'replace')).strip())

    async def _read(self):
        while True:
            try:
                line = await self.process.stdout.readline()
            except ValueError:
                self.log('skipped an oversized message from the assistant')
                continue
            if not line:
                break
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                try:
                    await self.message(value)
                except (KeyError, TypeError, ValueError, AttributeError) as error:
                    self.log(f'skipped an unexpected message from the assistant ({type(error).__name__})')
        with contextlib.suppress(ProcessLookupError):
            await self.process.wait()
        self.ended()
        interrupted, self.active, self.background = self.active, False, 0
        for key in list(self.asks):
            self.asks.pop(key)
            await self.emit('ask-ended', dict(key=key))
        if interrupted and not self.closing and not self.joined:
            await self.emit('done', dict(status='failed', error='The assistant ended before it finished'))
        await self.emit('exit', dict(error=None if self.closing else self.failure() or 'The assistant ended'))

    async def message(self, value):
        async with self.ownership:
            if not self.released:
                await self._message(value)

    def ended(self):
        """Release anything that waits for a reply from the process."""

    async def send(self, value):
        if not self.alive:
            raise DriverError('The assistant is not running')
        self.process.stdin.write(json.dumps(value, ensure_ascii=False).encode() + b'\n')
        await self.process.stdin.drain()

    async def prompt(self, text, images=()):
        """Register the turn first: the process can end at any moment after it."""
        first = not self.active
        await self.begin()
        try:
            await self.deliver(text, images)
        except (DriverError, OSError, asyncio.TimeoutError) as error:
            if not first:
                raise
            if self.active:
                await self.finish('failed', 'CX does not know whether the assistant got your message. Check the conversation before '
                                  'you send it again. ' + (self.failure() or str(error)))

    async def deliver(self, text, images):
        raise NotImplementedError

    async def begin(self):
        self.last_used = time.monotonic()
        if self.released:
            raise DriverError('The conversation has been released')
        if not self.active:
            self.queued = 0
            self.active, self.active_since = True, time.time()
            await self.emit('working', {})

    async def finish(self, status, error=None, queued=0):
        """queued: messages of the owner that the assistant takes up next."""
        self.last_used = time.monotonic()
        self.active = False
        self.queued = queued
        await self.emit('done', dict(status=status, error=error, queued=queued))

    async def close(self, force=False, wait=15):
        """Ends an idle process normally. Force also ends one that still works."""
        self.closing = True
        process = self.process
        if process is None:
            return
        if process.returncode is None:
            with contextlib.suppress(OSError, RuntimeError):
                process.stdin.close()
            if not await self._gone(2 if force else wait):
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGTERM)
                await self._gone(5)
                # The launcher can be gone while a container that ignores the signal runs on.
                await asyncio.to_thread(end_container, process.pid, self.started, 2)
                if not await self._gone(5):
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(process.pid, signal.SIGKILL)
                    await self._gone(5)
        current = asyncio.current_task()
        for task in self.tasks:
            if task is not current:
                with contextlib.suppress(asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    await asyncio.wait_for(asyncio.shield(task), 5)

    async def _gone(self, seconds):
        try:
            await asyncio.wait_for(asyncio.shield(self.process.wait()), seconds)
            return True
        except asyncio.TimeoutError:
            return False


class ClaudeDriver(Driver):
    agent = 'claude'

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.resuming = self.identity is not None
        self.identity = self.identity or str(uuid.uuid4())
        self.replies = {}
        self.interrupted = False
        self.agents = {}
        self.running = []
        self.model_used = None

    @property
    def replying(self):
        # A child can ask for permission while the parent keeps writing.
        return self.active and all(ask['agent_id'] for ask in self.asks.values())

    def arguments(self):
        return ['-p', '--output-format', 'stream-json', '--input-format', 'stream-json', '--verbose',
                '--permission-prompt-tool', 'stdio',
                *(['--resume', self.identity] if self.resuming else ['--session-id', self.identity])]

    async def control(self, request, timeout=60):
        key = uuid.uuid4().hex
        reply = self.replies[key] = asyncio.get_running_loop().create_future()
        try:
            await self.send(dict(type='control_request', request_id=key, request=request))
            return await asyncio.wait_for(reply, timeout)
        finally:
            self.replies.pop(key, None)

    def ended(self):
        for reply in self.replies.values():
            if not reply.done():
                reply.set_exception(DriverError(self.failure() or 'The assistant ended'))

    async def handshake(self):
        result = await self.control(dict(subtype='initialize', hooks=None), 85)
        self.models = (result or {}).get('models') or []
        await self.emit('ready', dict(id=self.identity))

    async def model_settings(self):
        choices = model_choices(self.models, self.agent)
        result = await self.control(dict(subtype='get_settings'))
        applied = (result or {}).get('applied') or {}
        model = applied.get('model')
        if not model:
            raise DriverError('Claude did not report its current model.')
        key = next((name for name, item in choices.items() if item['resolved'] == model and name != 'default'), model)
        if key not in choices:
            key = next((name for name, item in choices.items() if item['resolved'] == model), model)
        return choices, key, applied.get('effort') if choices.get(key, {}).get('levels', True) else None

    async def change_model(self, choices, model, effort):
        check_choice(choices, model, effort)
        if effort is None:
            # One control per interaction. Let Claude choose a compatible effort.
            result = await self.control(dict(subtype='set_model', model=model))
            resolved = (result or {}).get('model')
            expected = choices[model]['resolved']
            if not resolved or expected != model and resolved != expected:
                raise DriverError('Claude did not confirm the model. Check /model.')
            # Some catalogs give only short aliases until set_model resolves one.
            choices[model]['resolved'] = resolved
            for item in self.models:
                if isinstance(item, dict) and item.get('value') == model:
                    item['resolvedModel'] = resolved
        else:
            await self.control(dict(subtype='apply_flag_settings', settings=dict(effortLevel=effort)))
        current = await self.model_settings()
        _, key, level = current
        if (choices.get(key, {}).get('resolved', key) != choices[model]['resolved']
                or effort is not None and level != effort
                or level and level not in choices[model]['levels']):
            raise DriverError('Claude reported different settings. Check /model.')
        return current

    async def deliver(self, text, images):
        content = [dict(type='text', text=text)] if text else []
        content += [dict(type='image', source=dict(type='base64', media_type=kind, data=data)) for kind, data in images]
        self.interrupted = False
        await self.send(dict(type='user', message=dict(role='user', content=content)))

    async def interrupt(self):
        self.interrupted = True
        await self.control(dict(subtype='interrupt'), 20)

    def work(self):
        return self.timed(self.running) if len(self.running) == self.background else super().work()

    async def limits(self):
        result = await self.control(dict(subtype='get_usage', skip_behaviors=True), 20)
        return claude_limits((result or {}).get('rate_limits'))

    async def _message(self, value):
        kind, subtype = value.get('type'), value.get('subtype')
        if kind == 'control_response':
            response = value.get('response') or {}
            reply = self.replies.get(response.get('request_id'))
            if reply and not reply.done():
                if response.get('subtype') == 'success':
                    reply.set_result(response.get('response'))
                else:
                    reply.set_exception(DriverError(shorten(response.get('error') or 'Claude refused the request', 300)))
        elif kind == 'control_request':
            await self._asked(value['request_id'], value.get('request') or {})
        elif kind == 'control_cancel_request':
            if self.asks.pop(value.get('request_id'), None):
                await self.emit('ask-ended', dict(key=value['request_id']))
        elif kind == 'system' and subtype == 'init':
            await self.begin()
        elif kind == 'system' and subtype == 'background_tasks_changed':
            tasks = value.get('tasks') or []
            self.background = len(tasks)
            self.background_names = [task.get('description') or task.get('name') or task.get('title')
                                     for task in tasks if isinstance(task, dict)]
            known = [task for task in tasks if isinstance(task, dict)]
            self.running = [(str(task.get('task_id')), name) for task, name in zip(known, self.background_names)]
            for task in known:
                if isinstance(task.get('start_time'), (int, float)):
                    self.began.setdefault(str(task.get('task_id')), task['start_time'] / 1000)
            self.last_used = time.monotonic()
            await self.emit('background', dict(count=self.background))
        elif kind == 'assistant':
            if not value.get('parent_tool_use_id'):
                if not self.active:
                    await self.begin()
                used = claude_tokens(value.get('message'))
                if used:
                    self.model_used, self.context = value['message'].get('model'), (used, (self.context or (0, None))[1])
            await self._assistant(value)
        elif kind == 'user':
            for block in self._blocks(value):
                name = self.agents.pop(block.get('tool_use_id'), None) if block.get('type') == 'tool_result' else None
                if name:
                    await self.emit('agent', dict(agent=block['tool_use_id'], name=name, state='ended'))
        elif kind == 'rate_limit_event':
            limits = claude_limits((value.get('rate_limit_info') or {}).get('unifiedWindows'), 100)
            if limits:
                await self.emit('limits', dict(limits=limits))
        elif kind == 'result':
            # The same model can appear twice, with and without a larger context.
            sizes = [item.get('contextWindow') or 0 for name, item in (value.get('modelUsage') or {}).items()
                     if isinstance(item, dict) and name.split('[')[0] == str(self.model_used).split('[')[0]]
            if self.context and any(sizes):
                self.context = self.context[0], max(sizes)
            queued = value.get('queued_turn_count') or 0
            if self.interrupted:
                await self.finish('interrupted', queued=queued)
            elif value.get('is_error'):
                await self.finish('failed', shorten(value.get('result') or '; '.join(map(str, value.get('errors') or [])) or subtype, 600), queued)
            else:
                await self.finish('completed', queued=queued)
            self.interrupted = False

    @staticmethod
    def _blocks(value):
        content = (value.get('message') or {}).get('content')
        return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []

    async def _assistant(self, value):
        parent = value.get('parent_tool_use_id')
        for block in self._blocks(value):
            words = claude_words(block, value.get('thinking_display'))
            if words.strip():
                await self.emit('text', dict(text=words, agent=parent))
            elif block.get('type') == 'tool_use':
                name, given = block.get('name', 'tool'), block.get('input') or {}
                if name in ('Task', 'Agent') and not parent:
                    title = shorten(given.get('description') or given.get('subagent_type') or 'Agent', 90)
                    self.agents[block['id']] = title
                    await self.emit('agent', dict(agent=block['id'], name=title, state='started'))
                elif name != 'AskUserQuestion':
                    await self.emit('step', dict(text=claude_step(name, given), agent=parent))

    async def _asked(self, key, request):
        if request.get('subtype') != 'can_use_tool':
            await self.send(dict(type='control_response', response=dict(subtype='error', request_id=key, error='Not supported by CX')))
            return
        given = request.get('input') or {}
        self.asks[key] = dict(agent_id=request.get('agent_id'), params=given)
        if request.get('tool_name') == 'AskUserQuestion':
            await self.emit('ask', dict(key=key, kind='question', questions=[
                dict(id=item['question'], header=item.get('header', ''), question=item['question'], many=bool(item.get('multiSelect')),
                     options=[dict(label=o['label'], description=o.get('description', '')) for o in item.get('options') or []])
                for item in given.get('questions') or []]))
        else:
            await self.emit('ask', dict(key=key, kind='approval', title=claude_step(request.get('tool_name', 'a tool'), given),
                                        detail=json.dumps(given, ensure_ascii=False, indent=1)[:3000], reason=request.get('decision_reason') or ''))

    async def answer(self, key, answers):
        """answers maps question IDs to lists of texts."""
        ask = self.asks.pop(key, None)
        if ask is None:
            raise DriverError('This request is no longer open')
        given = ask['params']
        await self._reply(key, dict(behavior='allow', updatedInput=dict(
            given, answers={question: ', '.join(chosen) for question, chosen in answers.items()})))

    async def decide(self, key, allow, note=''):
        ask = self.asks.pop(key, None)
        if ask is None:
            raise DriverError('This request is no longer open')
        given = ask['params']
        await self._reply(key, dict(behavior='allow', updatedInput=given) if allow else
                          dict(behavior='deny', message=note or 'The owner denied this request.'))

    async def _reply(self, key, response):
        self.last_used = time.monotonic()
        await self.send(dict(type='control_response', response=dict(subtype='success', request_id=key, response=response)))


def claude_tokens(message):
    """Everything that the next request will send again."""
    usage = (message or {}).get('usage')
    if not isinstance(usage, dict):
        return 0
    return sum(value for key in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens', 'output_tokens')
               if isinstance(value := usage.get(key), int))


def claude_limits(windows, scale=1):
    """Pairs of windows as in the terminal's /usage. Accounts with an API key have none."""
    found = []
    for key, name in (('five_hour', '5-hour limit'), ('seven_day', 'weekly limit')):
        item = (windows or {}).get(key)
        if isinstance(item, dict) and isinstance(item.get('utilization'), (int, float)):
            resets = item.get('resets_at', item.get('resetsAt'))
            if isinstance(resets, str):
                try:
                    resets = datetime.datetime.fromisoformat(resets).timestamp()
                except ValueError:
                    resets = None
            found.append((name, item['utilization'] * scale, resets))
    return found


def codex_limits(value):
    found = []
    for key in ('primary', 'secondary'):
        item = (value or {}).get(key)
        if isinstance(item, dict) and isinstance(item.get('usedPercent'), (int, float)):
            minutes = item.get('windowDurationMins') or 0
            name = {300: '5-hour limit', 10080: 'weekly limit'}.get(minutes) or (
                f'{minutes // 1440}-day limit' if minutes >= 1440 else f'{minutes // 60}-hour limit' if minutes >= 60 else 'limit')
            found.append((name, item['usedPercent'], item.get('resetsAt')))
    return found


def claude_words(block, display):
    """What the terminal shows of a block. An update between two steps can also be saved as a
    thinking block with this mark. Hidden thinking stays empty there, any other display is private."""
    kind = block.get('type')
    words = block.get('text') if kind == 'text' else block.get('thinking') if kind == 'thinking' and display == 'updates' else ''
    return words if isinstance(words, str) else ''


def claude_step(name, given):
    detail = next((given[key] for key in ('description', 'command', 'file_path', 'path', 'pattern', 'query', 'url', 'prompt')
                   if isinstance(given.get(key), str) and given[key].strip()), '')
    labels = dict(Bash='', Read='Read', Write='Write', Edit='Edit', Grep='Search', Glob='Find files', WebFetch='Open', WebSearch='Search the web')
    label = labels.get(name, name.split('__')[-1].replace('_', ' '))
    if name in ('Read', 'Write', 'Edit'):
        detail = detail.removeprefix('/workspace/main/')
    return shorten(' '.join(part for part in (label, detail) if part) or name, 160)


class CodexDriver(Driver):
    agent = 'codex'

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.resuming = self.identity is not None
        self.next = 0
        self.replies = {}
        self.turn = self.ended_turn = None
        self.names = {}
        self.children = set()
        self.terminals = {}
        self.rate = {}
        self.completed_during_list = None
        self.settings_changed = asyncio.Event()
        self.model = self.effort = None

    @property
    def replying(self):
        if not self.active:
            return bool(self.turn)
        # Only a server request on the parent thread pauses its reply.
        # Child approvals and earlier message questions can coexist with it.
        return not any(request.get('params', {}).get('threadId') == self.identity
                       for request in self.asks.values())

    async def prepare_return(self):
        # An agent can outlive its parent's turn. A joined session does not hear of its end.
        for key in sorted(self.children)[:10]:
            with contextlib.suppress(DriverError, OSError, asyncio.TimeoutError):
                thread = (await self.rpc('thread/read', dict(threadId=key), 5) or {}).get('thread') or {}
                self.names.setdefault(key, shorten(thread.get('agentNickname') or thread.get('name') or 'Agent', 90))
                if (thread.get('status') or {}).get('type') in ('idle', 'notLoaded'):
                    self.children.discard(key)
        # The app server can keep unified-exec sessions after turn/completed.
        cursor, found = None, {}
        self.completed_during_list = set()
        try:
            async with asyncio.timeout(5):
                while True:
                    page = await self.rpc('thread/backgroundTerminals/list', dict(threadId=self.identity, cursor=cursor, limit=100))
                    if not page or 'data' not in page:
                        return
                    for item in page['data']:
                        found[item['itemId']] = item.get('command')
                    cursor = page.get('nextCursor')
                    if not cursor:
                        for key in self.completed_during_list:
                            found.pop(key, None)
                        self.terminals = found
                        return
        except (DriverError, OSError, asyncio.TimeoutError):
            # Older app servers only have item and child lifecycle events.
            return
        finally:
            self.completed_during_list = None

    def return_tasks(self):
        return [*self.terminals.values(), *(self.names.get(key) for key in sorted(self.children))]

    def work(self):
        found = self.timed([*((key, codex_step(dict(type='commandExecution', command=command))) for key, command in self.terminals.items()),
                            *((key, self.names.get(key, 'Agent')) for key in sorted(self.children))])
        # During a turn, the commands of this turn are its steps.
        return [(name, since) for name, since in found if not self.active or since < self.active_since]

    async def limits(self):
        result = await self.rpc('account/rateLimits/read', {}, 10)
        self.rate = {}
        return self.merged((result or {}).get('rateLimits'))

    def merged(self, update):
        """Updates leave out what did not change, and some are for another limit of the account."""
        if not isinstance(update, dict) or update.get('limitId') not in (None, self.rate.get('limitId') or 'codex'):
            return []
        for key, value in update.items():
            if isinstance(value, dict):
                self.rate[key] = dict(self.rate.get(key) or {}, **{name: part for name, part in value.items() if part is not None})
            elif value is not None:
                self.rate[key] = value
        return codex_limits(self.rate)

    def arguments(self):
        return ['app-server']

    async def rpc(self, method, params, timeout=60):
        self.next += 1
        key = self.next
        reply = self.replies[key] = asyncio.get_running_loop().create_future()
        try:
            await self.send(dict(id=key, method=method, params=params))
            return await asyncio.wait_for(reply, timeout)
        finally:
            self.replies.pop(key, None)

    def ended(self):
        for reply in self.replies.values():
            if not reply.done():
                reply.set_exception(DriverError(self.failure() or 'The assistant ended'))

    async def handshake(self):
        await self.rpc('initialize', dict(clientInfo=dict(name='cx-discord', version='1'), capabilities=dict(experimentalApi=True)))
        await self.send(dict(method='initialized'))
        if self.resuming:
            result = await self.rpc('thread/resume', dict(threadId=self.identity, excludeTurns=True, **self.policy))
        else:
            result = await self.rpc('thread/start', dict(cwd='/workspace', **self.policy))
        found = str(((result or {}).get('thread') or {}).get('id', '')).lower()
        if not UUID.fullmatch(found) or self.resuming and found != self.identity:
            raise DriverError('Codex opened a different conversation')
        self.model, self.effort = result.get('model'), result.get('reasoningEffort')
        self.identity = found
        await self.emit('ready', dict(id=found))

    async def model_settings(self):
        rows, cursors, params = [], set(), {}
        while True:
            page = await self.rpc('model/list', params)
            rows.extend(page.get('data') or [])
            cursor = page.get('nextCursor')
            if not cursor:
                break
            if cursor in cursors or len(cursors) >= 100:
                raise DriverError('Codex returned an incomplete model list.')
            cursors.add(cursor)
            params = dict(cursor=cursor)
        choices = model_choices(rows, self.agent)
        return self.current_settings(choices)

    def current_settings(self, choices):
        item = choices.get(self.model, {})
        level = self.effort or item.get('default')
        return choices, self.model, level if item.get('levels', True) else None

    async def change_model(self, choices, model, effort):
        check_choice(choices, model, effort)
        # A null override keeps the previous explicit effort, even across
        # model changes. Always send a compatible value when one is offered.
        levels = choices[model]['levels']
        if effort is None and levels:
            effort = self.effort if self.effort in levels else choices[model]['default']
            if effort not in levels:
                raise DriverError('Codex did not provide a supported default effort.')
        current = self.current_settings(choices)
        if current[1:] == (model, effort):
            return current
        self.settings_changed.clear()
        await self.rpc('thread/settings/update', dict(threadId=self.identity, model=model, effort=effort))
        try:
            await asyncio.wait_for(self.settings_changed.wait(), 8)
        except TimeoutError:
            raise DriverError('Codex did not confirm the update. Check /model.') from None
        current = self.current_settings(choices)
        if current[1:] != (model, effort):
            raise DriverError('Codex reported different settings. Check /model.')
        return current

    @staticmethod
    def input_items(text, images):
        given = [dict(type='text', text=text, text_elements=[])] if text else []
        given += [dict(type='image', url=f'data:{kind};base64,{data}') for kind, data in images]
        return given

    async def deliver(self, text, images):
        await self._input(self.input_items(text, images))

    async def _input(self, given):
        """Add to the running turn, as in the terminal, or start the next one."""
        turn = self.turn
        if turn:
            try:
                await self.rpc('turn/steer', dict(threadId=self.identity, input=given, expectedTurnId=turn))
                return
            except DriverError:
                if self.turn == turn:  # Refused, although the turn still runs.
                    raise
        result = await self.rpc('turn/start', dict(threadId=self.identity, input=given))
        # The turn can already be over when this reply is handled.
        if result['turn']['id'] != self.ended_turn:
            self.turn = self.turn or result['turn']['id']

    async def interrupt(self):
        if self.turn:
            await self.rpc('turn/interrupt', dict(threadId=self.identity, turnId=self.turn), 20)

    async def _message(self, value):
        method, params = value.get('method'), value.get('params') or {}
        if method is None:
            reply = self.replies.get(value.get('id'))
            if reply and not reply.done():
                if value.get('error'):
                    reply.set_exception(RpcRefused(shorten(value['error'].get('message') or 'Codex refused the request', 400)))
                else:
                    reply.set_result(value.get('result'))
            return
        if 'id' in value:
            await self._asked(value['id'], method, params)
            return
        thread = params.get('threadId')
        child = thread if thread and thread != self.identity else None
        if method == 'thread/settings/updated' and thread == self.identity:
            settings = params.get('threadSettings') or {}
            self.model, self.effort = settings.get('model'), settings.get('effort')
            self.settings_changed.set()
            if self.model:
                await self.emit('settings', dict(model=self.model, effort=self.effort))
        elif method == 'thread/tokenUsage/updated' and thread == self.identity:
            usage = params.get('tokenUsage') or {}
            used = (usage.get('last') or {}).get('totalTokens')
            if isinstance(used, int):
                self.context = used, usage.get('modelContextWindow')
        elif method == 'account/rateLimits/updated':
            limits = self.merged(params.get('rateLimits'))
            if limits:
                await self.emit('limits', dict(limits=limits))
        elif method == 'turn/started' and child:
            self.children.add(child)
        elif method == 'turn/started' and not child:
            self.turn = params['turn']['id']
            await self.begin()
        elif method == 'turn/completed' and not child:
            turn, self.turn = params['turn'], None
            self.ended_turn = turn.get('id')
            for key in [key for key in self.asks if not key.startswith('message:')]:
                self.asks.pop(key)
                await self.emit('ask-ended', dict(key=key))
            await self.finish(dict(completed='completed', interrupted='interrupted').get(turn.get('status'), 'failed'),
                              shorten((turn.get('error') or {}).get('message') or '', 600) or None)
        elif method == 'item/started':
            item = params.get('item') or {}
            if not child and item.get('type') == 'commandExecution' and item.get('processId') is not None:
                self.terminals[item['id']] = item.get('command')
            step = codex_step(item)
            if step:
                await self.emit('step', dict(text=step, agent=child))
        elif method == 'item/completed':
            item = params.get('item') or {}
            if not child and item.get('type') == 'commandExecution':
                self.terminals.pop(item['id'], None)
                if self.completed_during_list is not None:
                    self.completed_during_list.add(item['id'])
            if not child and item.get('type') == 'collabAgentToolCall':
                # Some app servers report an agent only through its parent's
                # tool call. Do not expose the agent prompt as its name.
                for key, state in (item.get('agentsStates') or {}).items():
                    if state.get('status') in ('pendingInit', 'running'):
                        self.children.add(key)
                    else:
                        self.children.discard(key)
            questions = item.get('questions') if item.get('type') == 'agentMessage' else None
            if questions and not child:
                # Codex asks in a message and accepts the answer as new input.
                key = 'message:' + str(item['id'])
                self.asks[key] = dict(questions=questions)
                await self.emit('ask', dict(key=key, kind='question', questions=[
                    dict(id=str(index), header='', question=question['title'], many=False,
                         options=[dict(label=option, description='') for option in question.get('options') or []])
                    for index, question in enumerate(questions)]))
            elif item.get('type') == 'agentMessage' and item.get('text', '').strip():
                await self.emit('text', dict(text=item['text'], agent=child, id=item.get('id')))
        elif method == 'thread/started' and child is None:
            started = params.get('thread') or {}
            if started.get('id') and started['id'] != self.identity and self.identity:
                name = shorten(started.get('agentNickname') or started.get('name') or 'Agent', 90)
                self.names[started['id']] = name
                self.children.add(started['id'])
                await self.emit('agent', dict(agent=started['id'], name=name, state='started'))
        elif method == 'turn/completed' and child:
            self.children.discard(child)
            await self.emit('agent', dict(agent=child, name=self.names.get(child, 'Agent'), state='ended'))
        elif method == 'serverRequest/resolved':
            key = str(params.get('requestId'))
            if self.asks.pop(key, None):
                await self.emit('ask-ended', dict(key=key))

    async def _asked(self, identity, method, params):
        key = str(identity)
        if method == 'item/tool/requestUserInput':
            questions = params.get('questions') or []
            if any(item.get('isSecret') for item in questions):
                await self.send(dict(id=identity, error=dict(code=-32000, message='CX does not accept secrets through Discord. Answer on the computer.')))
                return
            self.asks[key] = dict(id=identity, method=method, params=params)
            await self.emit('ask', dict(key=key, kind='question', questions=[
                dict(id=item['id'], header=item.get('header', ''), question=item['question'], many=False,
                     options=[dict(label=o['label'], description=o.get('description', '')) for o in item.get('options') or []])
                for item in questions]))
        elif method in ('item/commandExecution/requestApproval', 'item/fileChange/requestApproval'):
            self.asks[key] = dict(id=identity, method=method, params=params)
            command = params.get('command')
            await self.emit('ask', dict(
                key=key, kind='approval', title='Run a command' if 'command' in method else 'Change files',
                detail=(' '.join(command) if isinstance(command, list) else str(command or ''))[:3000], reason=params.get('reason') or ''))
        elif method == 'mcpServer/elicitation/request':
            await self.send(dict(id=identity, result=dict(action='decline', content=None)))
        else:
            await self.send(dict(id=identity, error=dict(code=-32601, message='Not supported by CX in Discord')))

    async def answer(self, key, answers):
        request = self.asks.pop(key, None)
        if request is None:
            raise DriverError('This request is no longer open')
        self.last_used = time.monotonic()
        if 'id' not in request:
            lines = [(question['title'] + '\n' if len(request['questions']) > 1 else '') + ', '.join(answers.get(str(index), []))
                     for index, question in enumerate(request['questions'])]
            await self._input([dict(type='text', text='\n\n'.join(lines), text_elements=[])])
            return
        await self.send(dict(id=request['id'], result=dict(answers={name: dict(answers=chosen) for name, chosen in answers.items()})))

    async def decide(self, key, allow, note=''):
        request = self.asks.pop(key, None)
        if request is None:
            raise DriverError('This request is no longer open')
        self.last_used = time.monotonic()
        await self.send(dict(id=request['id'], result=dict(decision='accept' if allow else 'decline')))


def codex_step(item):
    kind = item.get('type')
    if kind == 'commandExecution':
        command = str(item.get('command') or '')
        inner = re.fullmatch(r"(?:/usr)?(?:/bin/)?(?:ba)?sh -l?c (['\"]?)(.*)\1", command, re.S)
        return shorten(inner.group(2) if inner else command, 160)
    if kind == 'fileChange':
        names = [str(change.get('path', '')).removeprefix('/workspace/main/') for change in item.get('changes') or []]
        return shorten('Edit ' + ', '.join(names[:3]) + (f' and {len(names) - 3} more' if len(names) > 3 else ''), 160)
    if kind == 'mcpToolCall':
        return shorten(f"{item.get('tool') or 'tool'} ({item.get('server') or 'MCP'})", 160)
    if kind == 'webSearch':
        return shorten('Search the web ' + str(item.get('query') or ''), 160)
    return None


DRIVERS = dict(codex=CodexDriver, claude=ClaudeDriver)

SECRET = re.compile('|'.join((
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)',
    r'\bgh[pousr]_[A-Za-z0-9]{20,}\b', r'\bgithub_pat_[A-Za-z0-9_]{20,}\b', r'\bglpat-[A-Za-z0-9_-]{16,}',
    r'\bsk-[A-Za-z0-9_-]{20,}', r'\bxox[abeoprs]-[A-Za-z0-9-]{10,}', r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b', r'\bAIza[A-Za-z0-9_-]{30,}',
    r'\bhf_[A-Za-z0-9]{20,}\b', r'\bnpm_[A-Za-z0-9]{30,}\b',
    r'\b[MNO][A-Za-z0-9_-]{22,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}',
    r'\beyJ[A-Za-z0-9_-]{10,2000}\.eyJ[A-Za-z0-9_-]{10,8000}\.[A-Za-z0-9_-]{10,}')))


def redact(text, known=()):
    """Remove known secret values and token-shaped strings before posting."""
    for value in sorted({value for value in known if len(value) >= 8}, key=len, reverse=True):
        text = text.replace(value, '[redacted]')
    return SECRET.sub('[redacted]', text)


def safe_errno(error):
    return errno.errorcode.get(getattr(error, 'errno', None) or 0, type(error).__name__)
