"""Session-only Claude plugin. Private terminal events and one-shot permission answers."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
import uuid

LIMIT = 65536


def prepare(root, join=False):
    root.mkdir(mode=0o700)
    try:
        (root / '.claude-plugin').mkdir()
        (root / '.claude-plugin/plugin.json').write_text('{"name":"cx-terminal-questions","version":"1.0.0"}')
        (root / 'hooks').mkdir()
        hook = dict(type='command', command='/usr/bin/python3 -IS "${CLAUDE_PLUGIN_ROOT}/report.py" >/dev/null 2>&1 || true',
                    timeout=2, **{'async': True})
        hooks = {event: [dict(matcher='AskUserQuestion', hooks=[hook])]
                 for event in ('PreToolUse', 'PostToolUse', 'PostToolUseFailure')}
        if join:
            # State transitions must finish before Claude changes the display.
            command = '/usr/bin/python3 -IS "${CLAUDE_PLUGIN_ROOT}/report.py" session 2>/dev/null || true'
            for name in ('SessionStart', 'SessionEnd', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse',
                         'PostToolUseFailure', 'PermissionRequest', 'Interrupt', 'Stop', 'StopFailure'):
                entry = dict(type='command', command=command, timeout=3600 if name == 'PermissionRequest' else 2)
                hooks.setdefault(name, []).append(dict(matcher='*', hooks=[entry]))
        (root / 'hooks/hooks.json').write_text(json.dumps(dict(hooks=hooks)))
        shutil.copyfile(__file__, root / 'report.py')
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def report(root, event):
    session, call = event['session_id'], event['tool_use_id']
    if (event.get('tool_name') != 'AskUserQuestion' or event.get('agent_id')
            or not re.fullmatch('[a-f0-9-]{36}', session) or not isinstance(call, str) or not 0 < len(call) <= 512):
        return
    name = session + '-' + hashlib.sha256(call.encode()).hexdigest() + '.json'
    pending = event['hook_event_name'] == 'PreToolUse'
    value = dict(call=call)
    if pending:
        if secret(event['tool_input']):
            return
        # No answers, transcript, cwd, or other hook fields cross the boundary.
        value['questions'] = [dict(question=item.get('question') or item.get('title'))
                              for item in event['tool_input']['questions'][:4]]
    data = json.dumps(value, ensure_ascii=False).encode()
    if len(data) > LIMIT:
        return
    out = tempfile.NamedTemporaryFile(dir=root, delete=False)
    try:
        with out:
            out.write(data)
        # Async hooks may finish out of order. An answer replaces the pending
        # text and prevents a delayed PreToolUse from reopening this call.
        if pending:
            os.link(out.name, root / name)
        else:
            os.replace(out.name, root / name)
    finally:
        Path(out.name).unlink(missing_ok=True)


def secret(given):
    return any(item.get('isSecret') or item.get('is_secret') or item.get('secret')
               for item in [given, *(given.get('questions') or [])] if isinstance(item, dict))


def read_state(root, again=100):
    # The plugin can write this directory. Never follow a link or block on a pipe.
    with os.fdopen(os.open(root / 'state', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not info.st_nlink and again:
            return read_state(root, again - 1)  # A hook replaced the file just now.
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_size > 8 * LIMIT):
            raise ValueError('Invalid Claude state')
        state = json.loads(stream.read(8 * LIMIT))
        if not isinstance(state, dict):
            raise ValueError('Invalid Claude state')
        for key in list(state.get('asks', {})):
            if re.fullmatch('[a-f0-9]{32}', key) and (root / f'revoked-{key}').exists():
                del state['asks'][key]
        return state


class Busy(TimeoutError):
    """The state lock was unavailable before any update began."""


@contextlib.contextmanager
def update(root, timeout=.04, *, create=False):
    """Serialize brief state changes only. Never hold the lock while waiting for a user."""
    directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy('Busy Claude state')
                time.sleep(.005)
        try:
            state = read_state(root)
        except FileNotFoundError:
            if not create:
                raise
            state = {}
        old = json.dumps(state, ensure_ascii=False)
        yield state
        data = json.dumps(state, ensure_ascii=False)
        if old == data:
            return
        raw = data.encode()
        if len(raw) > 8 * LIMIT:
            (root / 'state').unlink(missing_ok=True)
            raise ValueError('Claude event buffer full')
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
            out.write(raw)
        os.replace(out.name, root / 'state')
    finally:
        os.close(directory)


def session(root, event):
    identity, name = event['session_id'], event['hook_event_name']
    if not re.fullmatch('[a-f0-9-]{36}', identity):
        return
    agent, tool = event.get('agent_id'), event.get('tool_name')
    given = event.get('tool_input') or {}
    key = uuid.uuid4().hex
    # Allow parallel tools time to drain, inside the two-second hook limit.
    with update(root, timeout=1, create=name == 'SessionStart') as state:
        if name == 'SessionStart':
            state.clear()
            state.update(session=identity, generation=key, turn=None, asks={}, events=[])
            return
        if state.get('session') != identity:
            return
        if name == 'SessionEnd':
            state.clear()
            return
        for ref, ask in list(state['asks'].items()):
            if ask['agent'] == agent and (name.startswith('PostToolUse') or name in (
                    'PreToolUse', 'PermissionRequest', 'Stop', 'StopFailure', 'Interrupt', 'UserPromptSubmit')):
                del state['asks'][ref]
        joined = state.get('until', 0) > time.time()
        if not joined:
            state['events'].clear()
        if name == 'PermissionRequest':
            if secret(given) or len(json.dumps(given).encode()) > LIMIT:
                return
            state['asks'][key] = dict(agent=agent, tool=tool, input=given, expires=time.time() + 3590)
        elif not agent:
            row = dict(event=name, turn=state['turn'], at=time.time())
            work = state.get('work') or {}
            if name == 'UserPromptSubmit':
                row.update(prompt=event['prompt'], turn=key, client=state.pop('submission', None))
                state['turn'] = key
                finished = re.match(r'\s*<task-notification>.*?<task-id>([^<]*)</task-id>', event['prompt'], re.S)
                if finished and work.get('background'):
                    work['background'] = [task for task in work['background'] if task[0] != finished[1]]
            elif name in ('Stop', 'StopFailure', 'Interrupt'):
                row.update(text=event.get('last_assistant_message'))
                if isinstance(event.get('background_tasks'), list):
                    # Also for a bot that joins later. A task has the description of the step that started it.
                    known = {task[0]: task[2] for task in work.get('background', [])}
                    began = state.pop('began', {})
                    state['work'] = dict(window=(event.get('context_window') or {}).get('context_window_size'),
                                         scheduled=len(event.get('session_crons') or []), background=[])
                    for task in event['background_tasks'][:20]:
                        if isinstance(task, dict) and task.get('status', 'running') == 'running':
                            ref, title = str(task.get('id'))[:80], str(task.get('description') or task.get('command') or '')[:200]
                            state['work']['background'].append([ref, title, known.get(ref) or began.get(title) or row['at']])
                state['turn'] = None
            elif name == 'PreToolUse' and tool != 'AskUserQuestion' and not secret(given):
                title = str(given.get('description') or given.get('command') or '')[:200]
                if title and (given.get('run_in_background') or tool in ('Agent', 'Task', 'Monitor')) and len(state.setdefault('began', {})) < 40:
                    state['began'][title] = row['at']
                row.update(tool=tool, input={k: v[:200] for k, v in given.items() if isinstance(v, str)})
            else:
                return
            if joined:
                state['events'].append(row)
    if name == 'PermissionRequest':
        wait_answer(root, key)


def failed_hook(root, event):
    # Only display and turn transitions invalidate the whole session.
    # A late tool event can lose progress or leave a permission open.
    # Revoke only this assistant's requests outside the contended lock.
    if isinstance(event, dict) and event.get('hook_event_name') in (
            'PreToolUse', 'PostToolUse', 'PostToolUseFailure', 'PermissionRequest'):
        state = read_state(root)
        if state.get('session') == event.get('session_id'):
            for key, ask in state.get('asks', {}).items():
                if ask['agent'] == event.get('agent_id') and re.fullmatch('[a-f0-9]{32}', key):
                    (root / f'revoked-{key}').touch(mode=0o600, exist_ok=False)
        return
    (root / 'state').unlink(missing_ok=True)


def wait_answer(root, key):
    # Claude can leave the hook alive after a terminal answer. The next
    # event from that assistant revokes the request, including a racing reply.
    parent = os.getppid()
    while os.getppid() == parent:
        ask = read_state(root).get('asks', {}).get(key)
        if not ask:
            return
        if 'decision' in ask or ask['expires'] <= time.time():
            with update(root, timeout=1) as state:
                ask = state.get('asks', {}).pop(key, {})
                if ask.get('expires', 0) <= time.time():
                    return
                if 'decision' in ask:
                    # Keep a bounded receipt, never the answer itself.
                    state['accepted'] = (state.get('accepted', []) + [key])[-16:]
            if 'decision' in ask:
                print(json.dumps(dict(hookSpecificOutput=dict(hookEventName='PermissionRequest',
                                                               decision=ask['decision']))), flush=True)
            return
        time.sleep(.1)


def changes(home, process_start):
    """Directory mtimes wake the reader. Clean up after a killed launcher."""
    stamps = {}
    if (home / 'conversations').is_symlink():
        return stamps
    for root in (home / 'conversations').glob('questions-*-*'):
        match = re.fullmatch(r'questions-(\d{1,10})-(\d{1,12})', root.name)
        if not match or root.is_symlink():
            continue
        with contextlib.suppress(OSError, OverflowError):
            pid, started = map(int, match.groups())
            began = process_start(pid)
            if began is None or began > started + 2:
                if (root.parent / f'launch-{pid}-{started}.json').is_file():
                    shutil.rmtree(root)
            else:
                stamps[root.name] = root.stat().st_mtime_ns
    return stamps


def reported_session(home, item, identity):
    """A /resume can change Claude's session without changing the launch note."""
    root = home / 'conversations' / f'questions-{item["pid"]}-{item["started"]}'
    with contextlib.suppress(OSError):
        if not root.parent.is_symlink():
            directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                with os.scandir(directory) as entries:
                    return any(entry.name.startswith(identity + '-') and entry.name.endswith('.json')
                               for entry in entries)
            finally:
                os.close(directory)
    return False


def reports(home, launches, record, resolved):
    """Read only private reports for this session from its live terminal(s)."""
    pending, answered = {}, set()
    for item in launches:
        if item['agent'] != 'claude' or not item['running'] or item['project'] != record['project']:
            continue
        root = home / 'conversations' / f'questions-{item["pid"]}-{item["started"]}'
        with contextlib.suppress(OSError):
            if root.parent.is_symlink():
                continue
            directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                for name in os.listdir(directory):
                    if not name.startswith(record['id'] + '-') or not name.endswith('.json'):
                        continue
                    with contextlib.suppress(OSError, ValueError, TypeError, KeyError, RecursionError):
                        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory), 'rb') as stream:
                            info = os.fstat(stream.fileno())
                            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                                    or info.st_mode & 0o077 or info.st_size > LIMIT):
                                continue
                            value = json.loads(stream.read(LIMIT))
                        call = value['call']
                        if not isinstance(call, str) or not call or len(call) > 512:
                            continue
                        if 'questions' in value:
                            if resolved(call):
                                # History saw the answer even if the post hook failed.
                                os.unlink(name, dir_fd=directory)
                            else:
                                pending[call] = value['questions'], info.st_mtime_ns
                        else:
                            answered.add(call)
            finally:
                os.close(directory)
    return pending, answered


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1:2] == ['prepare']:
        folder = Path(sys.argv[2])
        prepare(folder, sys.argv[3:] == ['true'])
    else:
        handler = session if sys.argv[1:] == ['session'] else report
        root = Path(__file__).parent
        event = None
        try:
            event = json.loads(sys.stdin.buffer.read(1024 * 1024))
            handler(root, event)
        except Exception:
            if handler is session:
                with contextlib.suppress(Exception):
                    failed_hook(root, event)
