#!/usr/bin/env python3
"""Run an assistant container with a private host OpenSSH watch service."""
import importlib.util
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading

spec = importlib.util.spec_from_file_location('cx_ssh_watch', Path(__file__).with_name('cx-ssh-watch.py'))
ssh_watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ssh_watch)


class WatchServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, address):
        super().__init__(address, WatchHandler)
        self.capacity = threading.BoundedSemaphore(8)
        self.connections = set()
        self.lock = threading.Lock()


class WatchHandler(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        server = self.server
        acquired = server.capacity.acquire(blocking=False)
        with server.lock:
            server.connections.add(client)
        try:
            if not acquired:
                response = ssh_watch.fail('SSH watch capacity reached. Retrying.', retry=True)
            else:
                client.settimeout(2)
                data = b''
                while b'\n' not in data and len(data) <= 32768:
                    chunk = client.recv(32768)
                    if not chunk:
                        return
                    data += chunk
                request = json.loads(data)
                if not isinstance(request, dict):
                    raise ValueError('Expected an object.')
                host, command, timeout = (request.get(key) for key in ('host', 'command', 'timeout'))
                if (request.get('op') != 'watch' or not isinstance(host, str) or
                        not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,254}', host) or
                        not isinstance(command, str) or '\0' in command or
                        not 0 < len(command.encode()) <= 16384 or
                        type(timeout) not in (int, float) or not 1000 <= timeout <= 3600000):
                    response = ssh_watch.fail('Invalid SSH watch request.')
                else:
                    control = None
                    if host == os.environ.get('CX_SSH_HOST') and os.environ.get('CX_SSH_BRIDGE_DIR'):
                        control = str(Path(os.environ['CX_SSH_BRIDGE_DIR']).parent / 'control')
                    client.settimeout(None)
                    response = ssh_watch.run(client, host, control, timeout / 1000, command)
            if response is not None:
                client.settimeout(1)
                client.sendall((json.dumps(response) + '\n').encode())
        except (ValueError, TypeError, OSError):
            try:
                client.sendall((json.dumps(ssh_watch.fail('Cannot process the SSH watch request.')) + '\n').encode())
            except OSError:
                pass
        finally:
            with server.lock:
                server.connections.discard(client)
            if acquired:
                server.capacity.release()


def bind_in(directory, name, factory):
    """Bind an AF_UNIX socket in directory by its short relative name.

    Socket addresses are limited to about 104-108 bytes, while data homes and
    workflow registries are not, so the path is never passed to bind().
    """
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


def docker_error(data, args):
    """Keep Docker's reason without leaking mount sources or credentials."""
    detail = data.decode('utf-8', 'replace')
    for arg in args:
        if arg.startswith('type=bind,src='):
            detail = detail.replace(arg.split('src=', 1)[1].split(',dst=', 1)[0], '[path]')
    for key, value in os.environ.items():
        if key.endswith(('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY')) and len(value) >= 8:
            detail = detail.replace(value, '[redacted]')
    detail = re.sub(r'(?i)\b(?:bearer\s+|[\w-]*(?:token|password|secret|api[_-]?key|authorization)\s*[:=]).*', '[redacted]', detail)
    detail = re.sub(r'(?i)sk-[\w-]{8,}|gh[pousr]_\w+|github_pat_\w+|\S*://\S+|/[^\n]*', '[redacted]', detail)
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in detail).split())[:128]


def main():
    args = sys.argv[1:]
    restarting = len(args) == 3 and args[:2] == ['docker', 'start'] and os.environ.get('CX_WATCH_HOST_DIR')
    if args[:2] != ['docker', 'run'] and not restarting:
        raise SystemExit('cx-watch-launch requires docker run or exact service start arguments.')
    persistent = os.environ.get('CX_WATCH_HOST_DIR')
    if persistent:
        directory_path = Path(persistent)
        directory_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = directory_path.lstat()
        if directory_path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise SystemExit('Unsafe persistent watch host directory.')
        address = directory_path/'watch.sock'
        if address.exists():
            address.unlink()
    with (nullcontext(persistent) if persistent else tempfile.TemporaryDirectory(prefix='cx-watch-')) as directory:
        with bind_in(directory, 'watch.sock', WatchServer) as server:
            threading.Thread(target=lambda: server.serve_forever(poll_interval=0.05), daemon=True).start()
            mount = ['--mount', f'type=bind,src={directory},dst=/cx-watch-host,readonly',
                     '--env', 'CX_WATCH_SOCKET=/cx-watch-host/watch.sock']
            process = None

            def stop(*_):
                if process is not None:
                    process.terminate()

            signal.signal(signal.SIGTERM, stop)
            signal.signal(signal.SIGINT, stop)
            try:
                if not persistent:
                    process = subprocess.Popen(args[:2] + mount + args[2:])
                    return process.wait()
                # Detached startup separates Docker diagnostics from both
                # assistant streams. Keep the watch socket alive until exit.
                name = args[-1] if restarting else args[args.index('--name') + 1]
                command = args if restarting else args[:2] + ['--detach'] + mount + args[2:]
                process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                with process.stderr as stream:
                    diagnostic = stream.read(4096)
                    while stream.read(65536):
                        pass
                code = process.wait()
                if code:
                    detail = docker_error(diagnostic, command)
                    if detail:
                        print(detail, file=sys.stderr, flush=True)
                        try:
                            os.write(1, detail.encode())
                        except BrokenPipeError:
                            pass  # The original handoff already timed out.
                else:
                    process = subprocess.Popen(['docker', 'wait', name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    with process.stdout as stream:
                        result = stream.read(32).strip()
                    code = int(result) if not process.wait() and re.fullmatch(rb'[0-9]{1,3}', result) else 1
                print(f'cx-watch-launch: docker exited with code {code}', file=sys.stderr, flush=True)
                workflow = os.environ.get('CX_WORKFLOW_EXIT_ID')
                if workflow and code == 0:
                    subprocess.run([sys.executable, str(Path(__file__).with_name('cx-workflow-host.py')),
                                    'after-exit', str(Path(directory).parent), workflow], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return code
            finally:
                server.shutdown()
                with server.lock:
                    for client in server.connections:
                        # EOF tells each worker to kill its independent SSH.
                        try:
                            client.shutdown(2)
                        except OSError:
                            pass


if __name__ == '__main__':
    sys.exit(main())
