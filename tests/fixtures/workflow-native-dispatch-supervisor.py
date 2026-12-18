"""Bounded source-workflow fixture supervisor. No process starts in --check."""
import ctypes
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time


def identity(pid):
    try:
        text = Path('/proc', str(pid), 'stat').read_text()
    except (FileNotFoundError, ProcessLookupError):
        return None
    fields = text[text.rfind(')')+2:].split()
    if len(fields) < 20 or not fields[19].isdigit():
        raise ValueError('Malformed known process identity')
    return dict(pid=pid, birth=fields[19], ppid=int(fields[1]), zombie=fields[0] == 'Z',
                boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip())


def same(left, right):
    return bool(left and right and all(left[key] == right[key] for key in ('pid', 'birth', 'boot')))


def main(config):
    assert ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
    root = Path(config['root']).resolve()
    marker = config['marker'].encode()
    known, jobs, streams, reaped = {}, {}, {}, []
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin, selectors.EVENT_READ, 'control')
    pending = b''
    wire_output = 0
    deadline = time.monotonic()+95
    stopping = False
    failure = None

    def emit(value):
        print(json.dumps(value), flush=True)

    def capture():
        descendants = {os.getpid()}
        candidates = {}
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit():
                continue
            try:
                current = identity(int(entry.name))
                if current:
                    candidates[current['pid']] = current
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue  # Unrelated enumeration candidate, never a known-PID absence check.
        for _ in range(64):
            added = {pid for pid, row in candidates.items() if row['ppid'] in descendants}
            if added <= descendants:
                break
            descendants |= added
        for pid in descendants-{os.getpid()}:
            current = candidates[pid]
            if pid in known:
                if not same(current, known[pid]):
                    raise ValueError('Known descendant birth changed')
                continue
            if current['zombie']:
                continue  # Kernel waitpid below owns its reaping; do not read vanished rich metadata.
            try:
                proc = Path('/proc', str(pid))
                environment = (proc/'environ').read_bytes().split(b'\0')
                assert proc.stat().st_uid == os.getuid()
                assert b'CX_FRESH_SPAWN_FIXTURE='+marker in environment
                assert ('HOME='+str(root)).encode() in environment
                executable = str((proc/'exe').resolve(strict=True))
            except (FileNotFoundError, ProcessLookupError):
                continue
            known[pid] = dict(current, executable=executable)
            if len(known) > 128:
                raise ValueError('Fixture process identity cap exceeded')
            emit(dict(kind='owned', identity=known[pid]))

    def verify_native_jobs():
        for role, job in jobs.items():
            if job.get('native'):
                continue
            pid = job['child'].pid
            current = identity(pid)
            if not same(current, known[pid]) or current['ppid'] != os.getpid():
                raise ValueError('Direct native birth/parent changed before verification')
            if current['zombie']:
                raise ValueError('Native exited before post-exec identity verification')
            try:
                proc = Path('/proc', str(pid))
                environment = (proc/'environ').read_bytes().split(b'\0')
                executable = str((proc/'exe').resolve(strict=True))
                namespace = os.readlink(proc/'ns/pid')
                uid = proc.stat().st_uid
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                if time.monotonic() >= job['visibilityDeadline']:
                    raise ValueError('Native executable/context visibility unverified')
                continue
            visible = (executable == config['native'] and uid == os.getuid()
                       and b'CX_FRESH_SPAWN_FIXTURE='+marker in environment
                       and ('HOME='+str(root)).encode() in environment
                       and namespace == os.readlink('/proc/self/ns/pid'))
            if not visible:
                if time.monotonic() >= job['visibilityDeadline']:
                    raise ValueError('Native executable/context binding mismatch')
                continue
            after = identity(pid)
            if not same(after, current) or after['ppid'] != os.getpid():
                raise ValueError('Native identity changed during verification')
            verified = dict(current, executable=executable, namespace=namespace, uid=uid,
                            markerMatches=True, homeMatches=True)
            known[pid] = verified
            job['native'] = verified
            emit(dict(kind='native', job=role, identity=verified))

    def signal_known(row, kind):
        current = identity(row['pid'])
        if current is None:
            return
        if not same(current, row):
            raise ValueError('Known signalling identity changed')
        if not current['zombie']:
            os.kill(row['pid'], kind)

    def reap():
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if not pid:
                return
            reaped.append(pid)
            for key, job in jobs.items():
                if job['child'].pid == pid:
                    job['exit'] = os.waitstatus_to_exitcode(status)
            emit(dict(kind='reaped', pid=pid, status=os.waitstatus_to_exitcode(status)))

    def stop(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    emit(dict(kind='ready', identity=identity(os.getpid())))
    try:
        while not stopping:
            if time.monotonic() > deadline or os.getppid() != config['harnessPid']:
                raise ValueError('Supervisor lifetime or harness ownership ended')
            verify_native_jobs();capture();reap()
            for key, job in jobs.items():
                if job['exit'] is not None and not job['streams'] and not job.get('reported'):
                    job['reported'] = True
                    emit(dict(kind='exit', job=key, code=job['exit']))
            for key, _ in selector.select(.025):
                if key.data == 'control':
                    chunk = os.read(sys.stdin.fileno(), 65536)
                    if not chunk:
                        stopping = True
                        break
                    pending += chunk
                    if len(pending) > 16384:
                        raise ValueError('Control bound exceeded')
                    while b'\n' in pending:
                        line, pending = pending.split(b'\n', 1)
                        command = json.loads(line)
                        if command.get('op') == 'stop':
                            stopping = True
                            break
                        role = command.get('op')
                        if role not in ('seed', 'resume') or role in jobs or (role == 'resume' and 'seed' not in jobs):
                            raise ValueError('Unexpected native job')
                        argv = config['seedArgv'] if role == 'seed' else [value.replace('{SESSION}', command['session']) for value in config['resumeArgv']]
                        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                 cwd=config['project'], env=config['environment'], start_new_session=True)
                        birth = identity(child.pid)
                        if birth is None:
                            raise ValueError('Native child birth unavailable')
                        known[child.pid] = birth  # Direct owned Popen + birth is authority across exec visibility.
                        emit(dict(kind='owned', identity=birth))
                        jobs[role] = dict(child=child, exit=None, streams=2, bytes=0,
                                          visibilityDeadline=time.monotonic()+5)
                        for stream, name in ((child.stdout, 'stdout'), (child.stderr, 'stderr')):
                            selector.register(stream, selectors.EVENT_READ, (role, name))
                        child.stdin.write(command['input'].encode());child.stdin.close()
                else:
                    role, name = key.data
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj);key.fileobj.close();jobs[role]['streams'] -= 1
                        continue
                    jobs[role]['bytes'] += len(chunk)
                    wire_output += len(chunk)
                    if wire_output > 2097152:
                        raise ValueError('Native wire output bound exceeded')
                    if name == 'stdout':
                        # Base64 is an in-memory transport only. The harness projects metadata.
                        import base64
                        emit(dict(kind='stdout', job=role, data=base64.b64encode(chunk).decode()))
    except BaseException as error:
        failure = type(error).__name__
    finally:
        # Continue cleanup of recognized children if an unrelated enumeration/read fails.
        try:
            capture()
        except BaseException as error:
            failure = failure or type(error).__name__
        for kind, duration in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 5.0)):
            for job in jobs.values():
                pid = job['child'].pid
                try:
                    if same(identity(pid), known.get(pid)) and os.getpgid(pid) == pid:
                        os.killpg(pid, kind)  # Exact Popen birth + private session/group, not a name scan.
                except (FileNotFoundError, ProcessLookupError):
                    pass
                except BaseException as error:
                    failure = failure or type(error).__name__
            for row in list(known.values()):
                try:
                    signal_known(row, kind)
                except (FileNotFoundError, ProcessLookupError):
                    pass
                except BaseException as error:
                    failure = failure or type(error).__name__
            end = time.monotonic()+duration
            while time.monotonic() < end:
                try:
                    capture();reap()
                    for row in list(known.values()):
                        signal_known(row, kind)
                except BaseException as error:
                    failure = failure or type(error).__name__
                if all(not same(identity(pid), row) for pid, row in known.items()):
                    break
                time.sleep(.025)
        remaining = [row for pid, row in known.items() if same(identity(pid), row)]
        try:
            os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            children_empty = True
        else:
            children_empty = False
        emit(dict(kind='cleanup', allRecordedAbsent=not remaining, childrenReaped=children_empty,
                  remaining=[dict(pid=row['pid'], birth=row['birth']) for row in remaining], failure=failure))
        if remaining or not children_empty or failure:
            raise SystemExit(1)


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        row = identity(os.getpid())
        assert same(row, identity(os.getpid()))
        assert not same(dict(row, birth='0'), row)
        read_text = Path.read_text
        def denied(file, *args, **kwargs):
            if str(file) == '/proc/'+str(os.getpid())+'/stat':
                raise PermissionError('pure known-identity denial')
            return read_text(file, *args, **kwargs)
        Path.read_text = denied
        try:
            try:
                identity(os.getpid())
            except PermissionError:
                pass
            else:
                raise AssertionError('Known process denial must not mean absent')
        finally:
            Path.read_text = read_text
        print('PASS pure strict known-process birth parsing and identity refusal')
    else:
        main(json.loads(Path(sys.argv[1]).read_text()))
