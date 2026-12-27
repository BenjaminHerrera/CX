"""Session-only Claude plugin. No Discord access, settings changes or hook responses."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

LIMIT = 65536


def prepare(root):
    root.mkdir(mode=0o700)
    try:
        (root / '.claude-plugin').mkdir()
        (root / '.claude-plugin/plugin.json').write_text('{"name":"cx-terminal-questions","version":"1.0.0"}')
        (root / 'hooks').mkdir()
        hook = dict(type='command', command='/usr/bin/python3 -IS "${CLAUDE_PLUGIN_ROOT}/report.py" >/dev/null 2>&1 || true',
                    timeout=2, **{'async': True})
        hooks = {event: [dict(matcher='AskUserQuestion', hooks=[hook])]
                 for event in ('PreToolUse', 'PostToolUse', 'PostToolUseFailure')}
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
    if len(sys.argv) == 3 and sys.argv[1] == 'prepare':
        folder = Path(sys.argv[2])
        prepare(folder)
    else:
        with contextlib.suppress(Exception):
            report(Path(__file__).parent, json.loads(sys.stdin.buffer.read(1024 * 1024)))
