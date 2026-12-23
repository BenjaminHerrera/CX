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

from workflow_claude_startup import StartupScreen

assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
screen = StartupScreen()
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
            selection = screen.routine_selection(os.getcwd(), os.environ.get('ANTHROPIC_API_KEY'))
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
