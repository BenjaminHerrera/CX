"""Bounded source-workflow fixture supervisor. No native CLI starts in --check."""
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


def context(pid, root, marker):
    proc = Path('/proc', str(pid))
    environment = (proc/'environ').read_bytes()
    if not environment:
        # exec/exit transitions briefly expose an empty environment; retry until
        # the visibility deadline instead of treating it as another context.
        raise ProcessLookupError('Descendant environment not yet visible')
    environment = environment.split(b'\0')
    if (proc.stat().st_uid != os.getuid()
        or b'CX_FRESH_SPAWN_FIXTURE='+marker not in environment
        or ('HOME='+str(root)).encode() not in environment):
        raise ValueError('Fresh descendant context binding mismatch')
    return str((proc/'exe').resolve(strict=True))


class CandidateVisibility:
    """A birth-proven descendant stays pending until bound or genuinely absent.

    Pending rows never authorize individual signals or count as absent merely
    because rich /proc metadata is temporarily unreadable during fork/exec.
    """
    def __init__(self, root, marker, known, emit, clock=time.monotonic,
                 read_identity=identity, read_context=context):
        self.root, self.marker, self.known, self.emit = root, marker, known, emit
        self.clock, self.read_identity, self.read_context = clock, read_identity, read_context
        self.pending, self.seen = {}, set()
        self.deferred, self.reconciled = 0, 0

    def observe(self, current):
        pid = current['pid']
        self.seen.update((row['pid'], row['birth'], row['boot']) for row in self.known.values())
        self.seen.add((pid, current['birth'], current['boot']))
        if len(self.seen) > 128:
            raise ValueError('Fixture process identity cap exceeded')
        if pid in self.known:
            if not same(current, self.known[pid]):
                raise ValueError('Known descendant birth changed')
            return
        if current['zombie'] and pid not in self.pending:
            return  # waitpid below owns reaping, not vanished rich metadata.
        item = self.pending.setdefault(pid, dict(identity=current, deadline=self.clock()+5))
        if not same(current, item['identity']):
            raise ValueError('Pending descendant birth changed')
        if current['zombie']:
            return  # Keep pending until kernel reaping establishes actual absence.
        if self.clock() >= item['deadline']:
            raise ValueError('Fresh descendant metadata visibility unresolved')
        try:
            executable = self.read_context(pid, self.root, self.marker)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            self.deferred += 1
            after = self.read_identity(pid)  # Known-birth EACCES remains an error.
            if after is None:
                self._absent(pid)
            elif not same(after, item['identity']):
                raise ValueError('Pending descendant birth changed')
            elif not after['zombie'] and self.clock() >= item['deadline']:
                raise ValueError('Fresh descendant metadata visibility unresolved')
            return
        after = self.read_identity(pid)
        if after is None:
            self._absent(pid)
            return
        if not same(after, item['identity']):
            raise ValueError('Descendant identity changed during context verification')
        self.known[pid] = dict(after, executable=executable)
        del self.pending[pid]
        self.emit(dict(kind='owned', identity=self.known[pid]))

    def _absent(self, pid):
        del self.pending[pid]
        self.reconciled += 1

    def reconcile(self):
        # Reparenting or an unreadable enumeration must not lose an existing row.
        for pid in list(self.pending):
            current = self.read_identity(pid)
            if current is None:
                self._absent(pid)
            else:
                self.observe(current)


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

    visibility = CandidateVisibility(root, marker, known, emit)

    def capture():
        visibility.reconcile()
        descendants = {os.getpid()}
        candidates = {}
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit():
                continue
            try:
                current = identity(int(entry.name))
                if current:
                    candidates[current['pid']] = current
            except (FileNotFoundError, ProcessLookupError):
                continue
            except PermissionError:
                if int(entry.name) in known or int(entry.name) in visibility.pending:
                    raise
                continue  # Unrelated candidate only; known identity denial is strict.
        for _ in range(64):
            added = {pid for pid, row in candidates.items() if row['ppid'] in descendants}
            if added <= descendants:
                break
            descendants |= added
        for pid in descendants-{os.getpid()}:
            visibility.observe(candidates[pid])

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
                        # Each job runs once: seed, then explicit recovery, then optionally owner
                        # abandonment, cancellation or a continued run of the same workflow.
                        if role not in ('seed', 'resume', 'abandon', 'run', 'cancel') or role in jobs or (role == 'resume' and 'seed' not in jobs) or (role in ('abandon', 'run', 'cancel') and 'resume' not in jobs):
                            raise ValueError('Unexpected native job')
                        argv = config['seedArgv'] if role == 'seed' else [value.replace('{SESSION}', command['session']) for value in config[role+'Argv']]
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
        failure = type(error).__name__ + (": " + str(error)[:80] if str(error) else "")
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
                    capture()
                    for row in list(known.values()):
                        signal_known(row, kind)
                except BaseException as error:
                    failure = failure or type(error).__name__
                reap()  # An observation failure must not starve kernel reaping.
                try:
                    absent = all(identity(pid) is None for pid in known)
                except BaseException as error:
                    failure = failure or type(error).__name__
                    absent = False
                if not visibility.pending and absent:
                    break
                time.sleep(.025)
        remaining = []
        for pid, row in known.items():
            try:
                current = identity(pid)
                if current is not None:
                    if not same(current, row):
                        failure = failure or 'KnownBirthChanged'
                    remaining.append(row)
            except BaseException as error:
                failure = failure or type(error).__name__
                remaining.append(row)  # Unknown is not absent.
        try:
            os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            children_empty = True
        else:
            children_empty = False
        unresolved = [dict(pid=row['identity']['pid'], birth=row['identity']['birth'])
                      for row in visibility.pending.values()]
        emit(dict(kind='cleanup', allRecordedAbsent=not remaining and not unresolved,
                  childrenReaped=children_empty, unresolvedVisibility=unresolved,
                  visibilityDeferred=visibility.deferred, visibilityReconciled=visibility.reconciled,
                  remaining=[dict(pid=row['pid'], birth=row['birth']) for row in remaining], failure=failure))
        if remaining or unresolved or not children_empty or failure:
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
        import tempfile
        with tempfile.TemporaryDirectory(prefix='cx-visibility-', dir=os.environ.get('CX_TEST_TMP')) as temporary:
            root, marker = Path(temporary), b'fixture-visibility'
            env = dict(os.environ, HOME=temporary, CX_FRESH_SPAWN_FIXTURE=marker.decode())
            child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)'], env=env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            read_bytes = Path.read_bytes
            original = identity(child.pid)
            try:
                assert original and original['ppid'] == os.getpid() and not original['zombie']
                deny = [1]
                def environ_denied(file, *args, **kwargs):
                    if str(file) == f'/proc/{child.pid}/environ' and deny[0]:
                        deny[0] -= 1
                        raise PermissionError('injected fresh environment visibility')
                    return read_bytes(file, *args, **kwargs)
                Path.read_bytes = environ_denied
                emitted, known = [], {}
                tracker = CandidateVisibility(root, marker, known, emitted.append)
                tracker.observe(original)
                assert child.pid in tracker.pending and child.pid not in known and not emitted
                assert same(original, identity(child.pid)) and not identity(child.pid)['zombie']
                tracker.reconcile()
                assert not tracker.pending and len(emitted) == 1 and child.pid in known
                assert known[child.pid]['executable'] == str(Path(sys.executable).resolve())
                print('PASS fresh live descendant retries one environment-read denial and binds exactly once')

                empty = [1]
                def environ_empty(file, *args, **kwargs):
                    if str(file) == f'/proc/{child.pid}/environ' and empty[0]:
                        empty[0] -= 1
                        return b''
                    return read_bytes(file, *args, **kwargs)
                Path.read_bytes = environ_empty
                emitted, known = [], {}
                transient = CandidateVisibility(root, marker, known, emitted.append)
                transient.observe(original)
                assert child.pid in transient.pending and not emitted
                transient.reconcile()
                assert not transient.pending and len(emitted) == 1 and child.pid in known
                Path.read_bytes = environ_denied
                print('PASS an empty exec-transition environment defers instead of failing the binding')

                def always_denied(*_):
                    raise PermissionError('injected persistent rich-metadata denial')
                clock = [0]
                pending = CandidateVisibility(root, marker, {}, lambda _: None,
                                              clock=lambda: clock[0], read_context=always_denied)
                pending.observe(original)
                clock[0] = 5.001
                try:
                    pending.reconcile()
                except ValueError as error:
                    assert 'visibility unresolved' in str(error)
                else:
                    raise AssertionError('Permanent live denial must remain unresolved')
                assert child.pid in pending.pending and not pending.known
                pending.read_context = context
                try:
                    pending.reconcile()
                except ValueError:
                    pass
                else:
                    raise AssertionError('Expired visibility deadline was renewed')
                pending.read_context = always_denied
                print('PASS persistent live denial expires without claiming absence or ownership')

                def birth_denied(_):
                    raise PermissionError('injected known-birth denial')
                pending.read_identity = birth_denied
                try:
                    pending.reconcile()
                except PermissionError:
                    pass
                else:
                    raise AssertionError('Pending known-birth denial must remain strict')
                assert child.pid in pending.pending
                print('PASS pending known-birth denial is not process absence')

                pending.read_identity = lambda _: dict(original, birth='0')
                try:
                    pending.reconcile()
                except ValueError:
                    pass
                else:
                    raise AssertionError('Pending birth substitution accepted')
                assert child.pid in pending.pending
                print('PASS pending birth substitution retains unresolved identity')

                try:
                    tracker.observe(dict(original, birth='0'))
                except ValueError:
                    pass
                else:
                    raise AssertionError('Known bound birth substitution accepted')
                print('PASS bound birth substitution remains strict')

                changed = CandidateVisibility(root, marker, {}, lambda _: None,
                                              read_identity=lambda _: dict(original, birth='0'))
                try:
                    changed.observe(original)
                except ValueError:
                    pass
                else:
                    raise AssertionError('Birth changed during metadata read was bound')
                assert child.pid in changed.pending and not changed.known
                print('PASS post-metadata birth recheck refuses substitution')

                Path.read_bytes = read_bytes
                assert same(original, identity(child.pid))
                child.terminate();child.wait(timeout=5)
                pending.read_identity = identity
                pending.reconcile()
                assert not pending.pending and pending.reconciled == 1
                print('PASS pending candidate reconciles only after genuine reaped absence')
            finally:
                Path.read_bytes = read_bytes
                if child.poll() is None:
                    assert same(original, identity(child.pid))
                    child.kill();child.wait(timeout=5)
    else:
        main(json.loads(Path(sys.argv[1]).read_text()))
