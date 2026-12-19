"""Disposable bounded fixture supervisor; no production daemon/control files."""
import ctypes
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import time

config = json.loads(pathlib.Path(sys.argv[1]).read_text())
control = pathlib.Path(config['control'])
if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
    raise RuntimeError('Linux subreaper required')


def record(name, value):
    target = control / name
    temporary = target.with_name(target.name + '.tmp')
    with temporary.open('w') as stream:
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, target)


def identity(pid):
    stat = pathlib.Path('/proc', str(pid), 'stat').read_text()
    fields = stat[stat.rfind(')') + 2:].split()
    return {'pid': pid, 'ppid': int(fields[1]), 'start': fields[19],
            'boot': pathlib.Path('/proc/sys/kernel/random/boot_id').read_text().strip()}


def fixture_descendants():
    found = []
    unknown = []
    for entry in pathlib.Path('/proc').iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            environment = (entry / 'environ').read_bytes().split(b'\0')
            if ('CX_JOINT_FIXTURE=' + sys.argv[1]).encode() not in environment:
                continue
            args = (entry / 'cmdline').read_bytes().split(b'\0')
            executable = (entry / 'exe').resolve()
            allowed = [config['runtime'], config['watch'], config['fakeCodex']]
            node_role = (executable == pathlib.Path(config['node']).resolve()
                         and any(value.encode() in args for value in allowed))
            if config['runtime'].encode() in args:
                node_role = node_role and config['workflow'].encode() in args
            if any(value.encode() in args for value in [config['watch'], config['fakeCodex']]):
                node_role = node_role and ('CX_WORKFLOW_ID=' + config['workflow']).encode() in environment
            git_role = (executable == pathlib.Path(config['git']).resolve()
                        and (entry / 'cwd').resolve() == pathlib.Path(config['repo']))
            if not (node_role or git_role):
                unknown.append({'identity': identity(int(entry.name)),
                                'executable': str(executable)})
                continue
            found.append(identity(int(entry.name)))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            pass
    return found, unknown


jobs = {}
seen = set()
deadline = time.monotonic() + 155
stopping = False
record('supervisor-ready.json', identity(os.getpid()))
try:
    while True:
        if time.monotonic() > deadline or os.getppid() != config['harnessPid']:
            raise RuntimeError('Fixture supervisor lifetime expired or parent disappeared')
        for file in sorted((control / 'commands').glob('*.json')):
            if file.name in seen:
                continue
            command = json.loads(file.read_text())
            key = command['id']
            if not re.fullmatch('[a-f0-9-]{36}', key) or file.name != key + '.json':
                raise RuntimeError('Invalid fixture job identity')
            action = command['action']
            if action not in ['run', 'recover', 'pause', 'resume', 'cancel']:
                raise RuntimeError('Unknown fixture operation')
            environment = dict(config['environment'])
            if command.get('fault'):
                if action != 'run':
                    raise RuntimeError('Only initial run may load fixture fault hook')
                environment['CX_JOINT_FAULT'] = '1'
                environment['NODE_OPTIONS'] = '--require ' + json.dumps(config['hook'], ensure_ascii=False)
            argv = [config['node'], config['runtime'], action, config['workflow']]
            if action == 'recover':
                argv.append('--reconciled')
                if command.get('cleanupOnly'):
                    argv.append('--cleanup-only')
            log = (control / (key + '.log')).open('wb')
            child = subprocess.Popen(argv, env=environment, cwd=config['repo'],
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            jobs[child.pid] = (key, child, log)
            seen.add(file.name)
            record(key + '.started.json', identity(child.pid))
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if pid == 0:
                break
            value = {'pid': pid, 'returncode': os.waitstatus_to_exitcode(status)}
            if pid in jobs:
                key, child, log = jobs.pop(pid)
                child.returncode = value['returncode']
                log.close()
                record(key + '.exit.json', value)
            else:
                record('reaped-' + str(pid) + '.json', value)
        if (control / 'stop.json').exists():
            stopping = True
            owned, unknown = fixture_descendants()
            if unknown:
                record('supervisor-unknown.json', unknown)
                raise RuntimeError('Unknown fixture context preserved for reconciliation')
            if not jobs and not owned:
                break
        time.sleep(.01)
finally:
    # Fail-safe: the unique context AND exact executable/role are required.
    owned, unknown = fixture_descendants()
    if unknown:
        record('supervisor-unknown.json', unknown)
    for value in owned:
        try:
            current = identity(value['pid'])
            if current['start'] == value['start'] and current['boot'] == value['boot']:
                os.kill(value['pid'], signal.SIGKILL)
        except ProcessLookupError:
            pass
    reap_deadline = time.monotonic() + 5
    while time.monotonic() < reap_deadline:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if pid == 0:
            time.sleep(.01)
    owned, remaining_unknown = fixture_descendants()
    if owned:
        raise RuntimeError('Fixture descendants remain after cleanup')
    if unknown or remaining_unknown:
        raise RuntimeError('Unknown fixture context preserved; known children cleaned')
record('supervisor-clean.json', {'stopped': stopping})
