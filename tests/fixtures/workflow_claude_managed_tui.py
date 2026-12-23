#!/usr/bin/env python3
"""Disposable native TUI/subreaper. Only setup metadata leaves this process."""
import ctypes
import fcntl
import json
import os
import pty
import select
import signal
import struct
import sys
import termios
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from workflow_claude_startup import StartupScreen as BaseStartupScreen
import re
from pathlib import Path


def trusted_fixture_import():
    root = Path(os.environ['HOME']).parent.resolve(strict=True)
    marker = os.environ['CX_CLAUDE_HOOK_PROOF']
    assert re.fullmatch(r'[0-9a-f-]{36}', marker)
    assert root.name.startswith('claude-parent-')
    assert Path.cwd().resolve() == root / 'browser'
    assert Path(os.environ['CX_PROJECT_ROOT']).resolve(strict=True) == root / 'project'
    assert Path(os.environ['CLAUDE_CONFIG_DIR']).resolve(strict=True) == root / 'profile'
    config = json.loads((root / 'config.json').read_text())
    assert config['marker'] == marker and config['home'] == os.environ['HOME']
    target = root / 'project' / 'AGENTS.md'
    assert not target.is_symlink() and target.stat().st_uid == os.getuid()
    assert target.read_bytes() == ('CX_MANAGED_PROJECT_AGENTS_' + marker + '\n').encode()
    return str(target)


class StartupScreen(BaseStartupScreen):
    def __init__(self, fixture_import=None):
        super().__init__()
        self.fixture_import = fixture_import

    def routine_selection(self, work, fixture_key):
        text = self.current_text()
        lower = text.casefold()
        if 'allow external claude.md file imports?' in lower:
            if not self.fixture_import or any(value in lower for value in ['terms of service', 'select login method', 'allow this tool', 'run this command?']):
                return {'action': None, 'blockers': ['unverifiedFixtureImport']}
            rows = [row.strip() for row in text.splitlines()]
            try:
                start = rows.index('External imports:') + 1
                stop = next(i for i in range(start, len(rows)) if rows[i].startswith('Important:'))
            except (ValueError, StopIteration):
                return {'action': None, 'blockers': ['unrecognizedImportList']}
            if [row for row in rows[start:stop] if row] != [self.fixture_import]:
                return {'action': None, 'blockers': ['unexpectedImportPath']}
            selected = [(i, re.sub(r'^[❯›>]\s*', '', row).casefold()) for i, row in enumerate(rows) if re.match(r'^[❯›>]', row)]
            yes = [i for i, row in enumerate(rows) if re.fullmatch(r'(?:[❯›>]\s*)?yes, allow external imports', row.casefold())]
            if len(yes) == 1 and len(selected) == 1 and selected[0][1] == 'yes, allow external imports':
                return {'action': 'managed-fixture-import-enter', 'blockers': []}
            if len(yes) == 1 and len(selected) == 1 and selected[0][1] == 'no, disable external imports':
                return {'action': 'managed-fixture-import-up' if yes[0] < selected[0][0] else 'managed-fixture-import-down', 'blockers': []}
            return {'action': None, 'blockers': ['unrecognizedFixtureImportChoice']}
        banner = 'warning: claude code running in bypass permissions mode'
        if banner not in lower:
            return super().routine_selection(work, fixture_key)
        if any(value in lower for value in ['terms of service', 'terms of use', 'agree to the terms', 'select login method', 'sign in with your', 'allow this tool', 'run this command?']):
            return {'action': None, 'blockers': ['unexpectedConsentOrPolicy']}
        rows = [row.strip() for row in text.splitlines()]
        selected = [(i, re.sub(r'^[❯›>]\s*(?:✔\s*)?(?:\d+[.)]\s*)?', '', row).casefold()) for i, row in enumerate(rows) if re.match(r'^[❯›>]', row)]
        yes = [i for i, row in enumerate(rows) if re.fullmatch(r'(?:[❯›>]\s*)?(?:\d+[.)]\s*)?yes, i accept', row.casefold())]
        no = [(i, label) for i, label in selected if label == 'no, exit']
        if len(yes) == 1 and any(label == 'yes, i accept' for _, label in selected):
            return {'action': 'managed-baseline-warning-enter', 'blockers': []}
        if len(yes) == 1 and len(no) == 1:
            return {'action': 'managed-baseline-warning-up' if yes[0] < no[0][0] else 'managed-baseline-warning-down', 'blockers': []}
        return {'action': None, 'blockers': ['unrecognizedBaselineWarningChoice']}


if sys.argv[1:] == ['--check']:
    def choose(text, target=None):
        screen = StartupScreen(target)
        screen.feed(text.encode())
        return screen.routine_selection('/fixture/work', 'fixture-only')
    prefix = 'WARNING: Claude Code running in Bypass Permissions mode\r\n'
    assert choose(prefix + '❯ Yes, I accept\r\n No, exit')['action'] == 'managed-baseline-warning-enter'
    assert choose(prefix + ' Yes, I accept\r\n❯ No, exit')['action'] == 'managed-baseline-warning-up'
    assert choose(prefix + '❯ No, exit\r\n Yes, I accept')['action'] == 'managed-baseline-warning-down'
    assert choose('Bypass Permissions mode\r\n❯ Yes, I accept')['action'] is None
    assert choose(prefix + 'Terms of service\r\n❯ Yes, I accept')['action'] is None
    assert choose(prefix + 'Select login method\r\n❯ Yes, I accept')['action'] is None
    assert choose(prefix + 'Allow this tool\r\n❯ Yes, I accept')['action'] is None
    target = '/fixture/project/AGENTS.md'
    imports = 'Allow external CLAUDE.md file imports?\r\nExternal imports:\r\n' + target + '\r\nImportant: Only use files you trust\r\n'
    no = '❯ No, disable external imports\r\nYes, allow external imports'
    assert choose(imports + no, target)['action'] == 'managed-fixture-import-down'
    assert choose(imports + 'No, disable external imports\r\n❯ Yes, allow external imports', target)['action'] == 'managed-fixture-import-enter'
    assert choose(imports + no)['action'] is None
    assert choose(imports.replace(target, '/another/AGENTS.md') + no, target)['action'] is None
    assert choose(imports.replace('Important:', '/extra/file\r\nImportant:') + no, target)['action'] is None
    assert choose(imports + 'Terms of service\r\n' + no, target)['action'] is None
    print('PASS13 exact warning/own-file import matcher cases; no native/PTY')
    raise SystemExit(0)

assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
screen = StartupScreen(trusted_fixture_import())
child, master = pty.fork()
if child == 0:
    os.execvpe(sys.argv[1], sys.argv[1:], os.environ)


def birth(pid):
    try:
        with open('/proc/' + str(pid) + '/stat') as stream:
            stat = stream.read()
        return stat[stat.rfind(')') + 2:].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


child_birth = birth(child)
with open('/proc/sys/kernel/random/boot_id') as stream:
    boot = stream.read().strip()
print(json.dumps({'kind': 'native-pid', 'pid': child, 'birth': child_birth,
                  'boot': boot}), flush=True)
fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', 50, 160, 0, 0))
stopped = False
boundary = False
boundary_file = os.environ['CX_CLAUDE_PROOF_BOUNDARY']
count = 0
view = ''
changed = time.monotonic()
emitted = set()
native_status = None


def stop(*_):
    global stopped
    stopped = True


def native_signal(kind):
    current = birth(child)
    if current is None:
        return
    if child_birth is None or current != child_birth or os.getpgid(child) != child:
        raise RuntimeError('Native child identity/group changed')
    try:
        os.killpg(child, kind)
    except ProcessLookupError:
        pass


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
try:
    while not stopped:
        ready, _, _ = select.select([master, sys.stdin], [], [], .1)
        if master in ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            count += len(data)
            if count > 2097152:
                raise RuntimeError('PTY output cap')
            # The accepted fixture already supplied this DSR response. The
            # renderer's own reply callback is discarded; no new replies added.
            if b'\x1b[6n' in data:
                os.write(master, b'\x1b[1;1R')
            boundary = boundary or os.path.exists(boundary_file)
            if not boundary:
                projection = screen.feed(data)
                current = screen.current_text()
                if current != view:
                    view, changed = current, time.monotonic()
                print(json.dumps({'kind': 'startup-observation',
                                  'terminalTotalBytes': count, **projection}), flush=True)
            print(json.dumps({'kind': 'terminal-bytes', 'count': len(data)}), flush=True)
        if sys.stdin in ready:
            data = os.read(sys.stdin.fileno(), 65536)
            if not data:
                break
            os.write(master, data)
        boundary = boundary or os.path.exists(boundary_file)
        if boundary:
            screen, view = None, ''
        elif view.strip() and time.monotonic() - changed >= .5:
            # Adapter deliberately receives a different inherited dummy key and
            # must select its fresh profile key. Parent-helper env is not that
            # native selection; recognize only the exact known synthetic key.
            selection = screen.routine_selection(os.getcwd(), 'fixture-only')
            action = selection['action']
            if action:
                if action not in emitted:
                    emitted.add(action)
                    print(json.dumps({'kind': 'startup-routine-action', 'action': action}), flush=True)
            else:
                print(json.dumps({'kind': 'startup-refused',
                                  'blockers': selection['blockers'] or ['unrecognizedSetup']}), flush=True)
                break
finally:
    native_signal(signal.SIGTERM)
    for _ in range(20):
        try:
            result, status = os.waitpid(child, os.WNOHANG)
        except ChildProcessError:
            break
        if result:
            native_status = status
            break
        time.sleep(.05)
    else:
        native_signal(signal.SIGKILL)
        _, native_status = os.waitpid(child, 0)
    os.close(master)
    deadline = time.monotonic() + 3
    reaped = False
    while time.monotonic() < deadline:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
            if pid == 0:
                time.sleep(.05)
        except ChildProcessError:
            reaped = True
            break
    print(json.dumps({'kind': 'native-exit',
                      'exitCode': os.waitstatus_to_exitcode(native_status) if native_status is not None else None,
                      'descendantsReaped': reaped}), flush=True)
    if not reaped:
        raise RuntimeError('Fixture descendants remain after bounded reap window')
