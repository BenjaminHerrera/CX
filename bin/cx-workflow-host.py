#!/usr/bin/env python3
"""Host-owned workflow handoff. Reuses exact launcher mounts, never exports Docker access."""
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import uuid

UUID = re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')


def clone_command(arguments, name, instance, workflow):
    boundary = arguments.index('--cx-session')
    # Docker options precede the image, native arguments follow --cx-session.
    head = arguments[:boundary-1]
    result = []
    skip = False
    for arg in head:
        if skip:
            skip = False
            continue
        if arg == '--name':
            skip = True
        elif arg not in ('--rm', '-i', '-t', '-it'):
            result.append(arg)
    return result + ['--name', name, '--label', 'io.cx.workflow.instance='+instance,
                     '--env', 'CX_WORKFLOW_SERVICE_INSTANCE='+instance, arguments[boundary-1],
                     '--cx-workflow-service', workflow]


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(30)
            request = json.loads(self.rfile.readline(16385))
            if not isinstance(request, dict) or request.get('op') != 'start' or not UUID.fullmatch(request.get('id', '')):
                raise ValueError('Only exact workflow start is supported')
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
            with os.fdopen(fd, 'w') as output:
                json.dump(dict(schema=1, id=workflow, instance=instance, container=name, owner=os.environ.get('CX_WORKFLOW_HOST_OWNER')), output)
            command = clone_command(self.server.arguments, name, instance, workflow)
            # The watch wrapper remains alive independently, owning its own batch SSH watches.
            watch_directory = self.server.registry/('watch-'+instance)
            subprocess.Popen([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py'))]+command,
                             env=dict(os.environ, CX_WATCH_HOST_DIR=str(watch_directory)),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True)
            deadline = time.monotonic()+10
            receipt = None
            while time.monotonic() < deadline:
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
        except (OSError, ValueError, KeyError) as error:
            response = dict(error=str(error)[:240])
        self.wfile.write((json.dumps(response)+'\n').encode())


def control(registry, operation, workflow, reconciled=False, cleanup_only=False):
    if not UUID.fullmatch(workflow) or operation not in ('status', 'events', 'pause', 'cancel', 'resume', 'recover'):
        raise ValueError('Invalid workflow control')
    if cleanup_only and (operation != 'recover' or not reconciled):
        raise ValueError('Cleanup-only recovery requires recover --reconciled')
    file = Path(registry) / (workflow+'.service.json')
    st = file.lstat()
    if not file.is_file() or file.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 4096:
        raise ValueError('Unsafe workflow service registry')
    row = json.loads(file.read_text())
    if row.get('id') != workflow or not re.fullmatch('[a-f0-9]{32}', row.get('instance', '')) or row.get('container') != 'cx-workflow-'+row['instance']:
        raise ValueError('Invalid workflow service identity')
    inspected = subprocess.run(['docker', 'inspect', '--format', '{{index .Config.Labels "io.cx.workflow.instance"}} {{.State.Running}}', row['container']], capture_output=True, text=True, timeout=10)
    if inspected.returncode:
        raise ValueError('Workflow service unknown; preserve artifacts and inspect Docker before recovery')
    if inspected.stdout.strip() == row['instance']+' false' and operation == 'recover' and reconciled:
        store = os.environ.get('CX_WORKFLOW_HOST_STORE')
        if not store:
            raise ValueError('Workflow host mapping unavailable; use the CX launcher to recover')
        boot_file = Path(store)/'workflows'/workflow/'host-service.json'
        previous_boot = json.loads(boot_file.read_text()).get('boot')
        # Restore the persistent watch socket before starting its existing bind mount.
        subprocess.Popen([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py')), 'docker', 'start', '--attach', row['container']], env=dict(os.environ, CX_WATCH_HOST_DIR=str(Path(registry)/('watch-'+row['instance']))), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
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
    command = ['docker', 'exec', row['container'], 'node', '/usr/local/bin/cx-workflow', operation, workflow]
    if operation == 'resume':
        command = ['docker', 'exec', row['container'], 'node', '/usr/local/bin/cx-workflow-service.cjs', '--resume', workflow]
    if operation == 'recover':
        if not reconciled:
            raise ValueError('Recovery requires explicit --reconciled after inspecting actions and external outcomes')
        command += ['--reconciled']
        if cleanup_only:
            command += ['--cleanup-only']
    if operation == 'status' or operation == 'events':
        return subprocess.call(command)
    result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    if result.returncode:
        raise ValueError('Workflow control failed; inspect status before retry; no automatic replay')
    return 0


def main():
    if sys.argv[1:2] == ['shutdown-owner']:
        directory, owner = Path(sys.argv[2]), sys.argv[3]
        deadline = time.monotonic()+4
        for file in sorted(directory.glob('*.service.json'))[:256]:
            if time.monotonic() >= deadline:
                break
            try:
                st = file.lstat()
                if file.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 4096:
                    continue
                row = json.loads(file.read_text())
                if row.get('owner') != owner or not UUID.fullmatch(row.get('id', '')):
                    continue
                subprocess.Popen([sys.executable, __file__, 'control', str(directory), 'pause', row['id']], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except (OSError, ValueError):
                continue
        return 0
    if sys.argv[1:2] == ['control-ui']:
        result = control(sys.argv[2], sys.argv[3], sys.argv[4])
        print(json.dumps(dict(ok=result == 0)))
        return result
    if sys.argv[1:2] == ['control']:
        return control(sys.argv[2], sys.argv[3], sys.argv[4], '--reconciled' in sys.argv[5:], '--cleanup-only' in sys.argv[5:])
    args = sys.argv[1:]
    if args[:2] != ['docker', 'run']:
        raise ValueError('Expected launcher Docker arguments')
    with tempfile.TemporaryDirectory(prefix='cx-workflow-host-') as directory:
        with socketserver.UnixStreamServer(directory+'/control.sock', Handler) as server:
            os.chmod(directory+'/control.sock', 0o600)
            server.arguments = args
            server.store = Path(os.environ['CX_WORKFLOW_HOST_STORE'])
            server.registry = Path(os.environ['CX_WORKFLOW_PROJECTION_DIR'])
            threading.Thread(target=server.serve_forever, daemon=True).start()
            mount = ['--mount', 'type=bind,src='+directory+',dst=/cx-workflow-host,readonly', '--env', 'CX_WORKFLOW_HOST_SOCKET=/cx-workflow-host/control.sock']
            try:
                return subprocess.call([sys.executable, str(Path(__file__).with_name('cx-watch-launch.py'))]+args[:2]+mount+args[2:])
            finally:
                server.shutdown()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        if sys.argv[1:2] == ['control-ui']:
            print(json.dumps(dict(error=str(error)[:240])))
        else:
            print('cx: '+str(error), file=sys.stderr)
        sys.exit(1)
