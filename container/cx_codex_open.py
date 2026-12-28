"""Run a Codex TUI and an optional second client on private container sockets."""
import asyncio
import contextlib
import base64
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import time
import tomllib

ROOT = Path('/tmp/cx-open')
LIMIT = 64 * 1024 * 1024
CONFIG = {'-c', '--config', '--enable', '--disable'}
VALUES = CONFIG | {'-m', '--model', '-s', '--sandbox', '-a', '--ask-for-approval',
                   '-i', '--image', '-C', '--cd', '--add-dir'}
SWITCHES = {'--no-alt-screen', '--last', '--all', '--include-non-interactive'}
COMMANDS = set('agents exec e review login logout mcp plugin app-server remote-control completion update doctor '
               'sandbox debug queue archive delete migrate-rollouts migrate-nfs-db unarchive exec-server features help'.split())


SANDBOX = {'read-only': 'readOnly', 'workspace-write': 'workspaceWrite', 'danger-full-access': 'dangerFullAccess'}
APPROVAL = ('untrusted', 'on-request', 'never')


def options(args):
    """Keep native argument boundaries. Decline unrecognized or incompatible options."""
    server, terminal, added, root_arguments = [], [], [], set()
    cwd, first, i = Path.cwd(), True, 0
    key = 'sandbox_workspace_write.writable_roots'
    policy, overrides, switches = {}, {}, set()
    saved = False
    config = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'config.toml'
    settings = {}
    if config.is_file():
        with config.open('rb') as stream:
            settings = tomllib.load(stream)
    if settings.get('profile') or settings.get('default_permissions'):
        return
    workspace = settings.get('sandbox_workspace_write', {})
    if not isinstance(workspace, dict):
        return
    while i < len(args):
        start, arg = i, args[i]
        i += 1
        if arg == '--':
            terminal.extend(args[start:])
            break
        if not arg.startswith('-'):
            if first and arg in COMMANDS:
                return
            if first and arg in ('resume', 'fork'):
                saved = True
            first = False
            terminal.append(arg)
            continue
        if arg in SWITCHES:
            terminal.append(arg)
            continue
        flag, sep, value = arg.partition('=')
        if len(arg) > 2 and arg[:2] in VALUES and arg[2] != '=':
            flag, sep, value = arg[:2], '=', arg[2:]
        if flag not in VALUES:
            return
        if not sep:
            if i == len(args) or args[i].startswith('-'):
                return
            value = args[i]
            i += 1
        if flag in CONFIG:
            if flag in ('-c', '--config'):
                name, _, setting = value.partition('=')
                name = name.strip()
                if name in ('profile', 'default_permissions', 'sandbox_workspace_write'):
                    return
                if name in ('sandbox_mode', 'approval_policy'):
                    overrides[name] = setting.strip().strip('"\'')
                if name.startswith('sandbox_workspace_write.'):
                    workspace[name.split('.', 1)[1]] = tomllib.loads('value=' + setting)['value']
                if name == key:
                    root_arguments.update(range(len(server), len(server) + i - start))
            server.extend(args[start:i])
        elif flag == '--add-dir':
            if not value:
                return
            added.append(value)
        else:
            if flag in ('-s', '--sandbox', '-a', '--ask-for-approval'):
                field = 'sandbox' if flag in ('-s', '--sandbox') else 'approvalPolicy'
                if field in policy:
                    return
                policy[field] = value
                switches.update(range(len(terminal), len(terminal) + i - start))
            if flag in ('-C', '--cd'):
                cwd = Path.cwd() / value
            terminal.extend(args[start:i])
    if saved:
        # Codex rejects CLI permission switches with remote resume/fork.
        terminal = [arg for index, arg in enumerate(terminal) if index not in switches]
    policy.setdefault('sandbox', overrides.get('sandbox_mode', settings.get('sandbox_mode')))
    policy.setdefault('approvalPolicy', overrides.get('approval_policy', settings.get('approval_policy', 'on-request')))
    if policy['sandbox'] not in SANDBOX or policy['approvalPolicy'] not in APPROVAL:
        return
    roots = workspace.get('writable_roots', [])
    if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
        return
    if added:
        roots = list(dict.fromkeys(roots + [str(cwd / item) for item in added]))
        server = [arg for index, arg in enumerate(server) if index not in root_arguments]
        server.extend(['-c', key + '=' + json.dumps(roots, ensure_ascii=False)])
    if policy['sandbox'] == 'workspace-write':
        if any(not Path(root).is_absolute() for root in roots):
            return
        policy['workspace'] = dict(networkAccess=workspace.get('network_access', False),
                                   excludeTmpdirEnvVar=workspace.get('exclude_tmpdir_env_var', False),
                                   excludeSlashTmp=workspace.get('exclude_slash_tmp', False))
        if not all(isinstance(value, bool) for value in policy['workspace'].values()):
            return
        policy['workspace']['writableRoots'] = roots
    return server, terminal, policy


def mask(payload, key):
    data = bytearray(payload)
    for i, byte in enumerate(key):
        data[i::4] = data[i::4].translate(bytes(n ^ byte for n in range(256)))
    return data


def frame(payload, opcode=1):
    size, key = len(payload), os.urandom(4)
    width = 0 if size < 126 else 2 if size < 65536 else 8
    return (bytes([128 | opcode, 128 | {0: size, 2: 126, 8: 127}[width]]) +
            (size.to_bytes(width, 'big') if width else b'') + key + mask(payload, key))


class Frames:
    """Incremental WebSocket decoder. Never consume bytes from the TUI stream."""
    def __init__(self, http=True):
        self.http, self.buf, self.message = http, bytearray(), bytearray()
        self.raw = bytearray()

    def feed(self, data, *, wire=False):
        self.buf.extend(data)
        if self.http:
            end = self.buf.find(b'\r\n\r\n')
            if end < 0:
                if len(self.buf) > 65536:
                    raise ValueError
                return
            if wire:
                yield None, self.buf[:end + 4]
            del self.buf[:end + 4]
            self.http = False
        while len(self.buf) >= 2:
            flags, size = self.buf[:2]
            length = size & 127
            width = {126: 2, 127: 8}.get(length, 0)
            start = 2 + width + (4 if size & 128 else 0)
            if len(self.buf) < start:
                return
            if width:
                length = int.from_bytes(self.buf[2:2 + width], 'big')
            if flags & 112 or length + len(self.message) > LIMIT:
                raise ValueError
            if len(self.buf) < start + length:
                return
            payload = self.buf[start:start + length]
            if size & 128:
                payload = mask(payload, self.buf[start - 4:start])
            if wire:
                if flags & 8:
                    yield None, self.buf[:start + length]
                    del self.buf[:start + length]
                    continue
                self.raw.extend(self.buf[:start + length])
            del self.buf[:start + length]
            opcode = flags & 15
            if opcode in (0, 1, 2):
                if (opcode == 0) != bool(self.message) or wire and opcode == 2:
                    raise ValueError
                self.message.extend(payload)
                if flags & 128:
                    yield 1, self.message
                    self.message = bytearray()
                    self.raw = bytearray()
            elif wire:
                raise ValueError
            elif opcode == 8:
                raise EOFError
            elif opcode == 9:
                yield opcode, payload


async def websocket():
    reader, writer = await asyncio.open_unix_connection(ROOT / 'server')
    key = base64.b64encode(os.urandom(16))
    writer.write(b'GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                 b'Sec-WebSocket-Key: ' + key + b'\r\nSec-WebSocket-Version: 13\r\n\r\n')
    header = await reader.readuntil(b'\r\n\r\n')
    accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
    if not header.startswith(b'HTTP/1.1 101 ') or accept not in header:
        writer.close()
        raise ValueError
    return reader, writer


async def duplex(left, right):
    tasks = [asyncio.create_task(direction) for direction in (left, right)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class Display:
    def __init__(self, policy=None):
        self.policy = dict(policy or {})
        self.workspace = self.policy.pop('workspace', None)
        self.profile_sandbox = None
        self.thread = self.pending = self.main = self.parent = None
        self.sides = set()
        self.peers = set()
        self.disabled = False

    def select(self, thread=None):
        self.thread = thread
        if self.parent:
            with contextlib.suppress(OSError):
                Path(self.parent.sockets[0].getsockname()).unlink()
            self.parent.close()
            self.parent = None
        for peer in self.peers:
            peer.close()

    async def workflow(self, thread, reader, writer):
        """Codex queue and the workflow receiver speak native WebSocket."""
        async def copy(source, target):
            while chunk := await source.read(65536):
                if self.thread != thread or writer.is_closing():
                    return
                target.write(chunk)
                await target.drain()

        target = None
        self.peers.add(writer)
        try:
            source, target = await asyncio.open_unix_connection(ROOT / 'server')
            await duplex(copy(reader, target), copy(source, writer))
        finally:
            self.peers.discard(writer)
            if target:
                target.close()
            writer.close()

    def verify_policy(self, result, expected=None):
        expected = self.policy if expected is None else expected
        if 'approvalPolicy' in expected and result['approvalPolicy'] != expected['approvalPolicy']:
            raise ValueError
        if 'permissions' in expected:
            # Named profiles can express more than the legacy sandbox modes.
            profile = result.get('activePermissionProfile')
            if profile is not None:
                if profile['id'] != expected['permissions']:
                    raise ValueError
            elif (expected.get('permissions') == self.policy.get('permissions')
                  and result['sandbox'] != self.profile_sandbox):
                raise ValueError
            return
        if 'sandbox' not in expected:
            return
        sandbox = result['sandbox']
        if sandbox['type'] != SANDBOX[expected['sandbox']]:
            raise ValueError
        if sandbox['type'] == 'readOnly' and sandbox.get('networkAccess', False) is not False:
            raise ValueError
        if sandbox['type'] == 'workspaceWrite' and self.workspace is not None:
            for key in ('networkAccess', 'excludeTmpdirEnvVar', 'excludeSlashTmp'):
                if sandbox.get(key, False) is not self.workspace.get(key, False):
                    raise ValueError
            if set(sandbox.get('writableRoots', [])) != set(self.workspace.get('writableRoots', [])):
                raise ValueError

    def observe(self, outgoing, packet):
        method = packet.get('method')
        if outgoing and method in ('thread/start', 'thread/resume', 'thread/fork'):
            params = packet.get('params') or {}
            if params.get('ephemeral') and params.get('threadSource') == 'thread_title':
                return
            # A temporary side conversation can hide the main display until
            # the terminal unsubscribes. Never bind Discord to that child.
            side = params.get('ephemeral') and params.get('threadSource') == 'tui_side_chat'
            if side:
                self.main = self.main or self.thread
            else:
                self.main = None
                self.sides.clear()
            self.select()
            if self.pending is not None:
                raise ValueError
            # /permissions can select a named profile instead of a sandbox.
            # Never mix launch defaults into an explicit terminal request.
            choice = {key: params[key] for key in ('permissions', 'sandbox', 'approvalPolicy')
                      if params.get(key) is not None}
            self.pending = packet['id'], side, choice
            if self.policy and not choice:
                packet['params'] = dict(params, **self.policy)
                return frame(json.dumps(packet, ensure_ascii=False).encode())
        elif outgoing and method == 'thread/unsubscribe':
            thread = packet['params']['threadId']
            if thread in self.sides:
                self.sides.remove(thread)
                if not self.sides and not self.pending:
                    self.select(self.main)
                    self.main = None
            elif thread == self.main:
                self.main = None
            elif thread == self.thread:
                self.select()
        elif not outgoing and method is None and self.pending and packet.get('id') == self.pending[0]:
            _, side, choice = self.pending
            self.pending = None
            if 'result' in packet:
                result = packet['result']
                thread = result['thread']['id']
                if self.policy:
                    # A partial choice must not let a saved thread replace
                    # the other setting. Profiles and sandboxes are alternatives.
                    expected = self.policy | choice
                    if 'permissions' in choice:
                        expected.pop('sandbox', None)
                    elif 'sandbox' in choice:
                        expected.pop('permissions', None)
                    self.verify_policy(result, expected)
                    # Commit only successful choices on the main display.
                    if choice and not side:
                        if 'permissions' in choice:
                            self.profile_sandbox = result['sandbox']
                        elif choice.get('sandbox') == 'workspace-write' and self.workspace is None:
                            self.workspace = result['sandbox']
                        self.policy = expected
                if side:
                    self.sides.add(thread)
                else:
                    self.select(thread)
            elif side and not self.sides:
                self.select(self.main)
                self.main = None

    async def pipe(self, reader, writer, outgoing):
        frames = Frames()
        while chunk := await reader.read(65536):
            try:
                for opcode, body in frames.feed(chunk, wire=True):
                    if opcode is None:
                        writer.write(body)
                    else:
                        previous = self.thread
                        replacement = self.observe(outgoing, json.loads(body))
                        thread = self.thread
                        if self.policy and thread and thread != previous and re.fullmatch('[0-9a-f-]{36}', thread):
                            # Workflow delivery is optional. A socket error must
                            # never prevent the terminal from receiving its reply.
                            with contextlib.suppress(OSError):
                                listener = await asyncio.start_unix_server(partial(self.workflow, thread), ROOT / thread)
                                if self.thread == thread:
                                    self.parent = listener
                                else:
                                    listener.close()
                        writer.write(replacement or frames.raw)
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                self.disabled = True
                self.select()
                # Never forward an unreadable request or an unchecked reply.
                return
            await writer.drain()

    async def terminal(self, reader, writer):
        source, target = await asyncio.open_unix_connection(ROOT / 'server')
        try:
            await duplex(self.pipe(reader, target, True), self.pipe(source, writer, False))
        finally:
            self.select()
            writer.close()
            target.close()

    async def client(self, reader, writer):
        """Bind each subscriber to one display. Check and write in one event-loop step."""
        target = None
        try:
            thread = self.thread
            writer.write(json.dumps(thread).encode() + b'\n')
            await writer.drain()
            if not thread or await reader.readline() != thread.encode() + b'\n':
                return
            self.peers.add(writer)
            source, target = await websocket()

            async def requests():
                while line := await reader.readline():
                    packet = json.loads(line)
                    if (self.thread != thread or writer.is_closing() or
                            (packet.get('params') or {}).get('threadId', thread) != thread):
                        return
                    target.write(frame(line.strip()))
                    await target.drain()

            async def responses():
                frames = Frames(False)
                while chunk := await source.read(65536):
                    for opcode, body in frames.feed(chunk):
                        if opcode == 9:
                            target.write(frame(body, 10))
                        else:
                            writer.write(body + b'\n')
                            await writer.drain()

            await duplex(requests(), responses())
        finally:
            self.peers.discard(writer)
            if target:
                target.close()
            writer.close()


async def serve(policy):
    display = Display(policy)
    async with await asyncio.start_unix_server(display.terminal, ROOT / 'terminal'), \
            await asyncio.start_unix_server(display.client, ROOT / 'client', limit=LIMIT):
        for _ in range(100):
            if (ROOT / 'server').is_socket():
                _, writer = await websocket()
                writer.close()
                print('ready', flush=True)
                await asyncio.Event().wait()
            await asyncio.sleep(.1)


def peer(identity=None):
    """docker exec owns this pipe. EOF from either side ends it."""
    with socket.socket(socket.AF_UNIX) as client:
        client.connect(str(ROOT / 'client'))
        with client.makefile('rb') as stream:
            current = json.loads(stream.readline(256))
        if identity is None:
            print(json.dumps(current))
            return
        if identity != current:
            return
        client.sendall(identity.encode() + b'\n')
        while True:
            for source in select.select([0, client], [], [])[0]:
                if source == 0:
                    data = os.read(0, 65536)
                    if not data:
                        return
                    client.sendall(data)
                else:
                    data = client.recv(65536)
                    if not data:
                        return
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()


def launch(args):
    children = []
    try:
        split = options(args)
        if split:
            server, terminal, policy = split
            ROOT.mkdir(mode=0o700)
            for command in (['codex', 'app-server', *server, '--listen', 'unix://' + str(ROOT / 'server')],
                            [sys.executable, '-I', __file__, 'serve', json.dumps(policy)]):
                child = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True,
                                         env=dict(os.environ, CX_CODEX_PARENT_DIR=str(ROOT)),
                                         stdout=subprocess.PIPE if children else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                children.append(child)
            deadline = time.monotonic() + 12
            while children[0].poll() is None and time.monotonic() < deadline:
                if select.select([child.stdout], [], [], .1)[0]:
                    if child.stdout.readline() == b'ready\n' and children[0].poll() is None:
                        os.execvp('codex', ['codex', '--remote', 'unix://' + str(ROOT / 'terminal'), *terminal])
                    break
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass
    for child in children:
        if child.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, 9)
        child.wait()
    os.execvp('codex', ['codex', *args])


if __name__ == '__main__':
    os.umask(0o077)
    if sys.argv[1] == 'launch':
        launch(sys.argv[2:])
    elif sys.argv[1] == 'serve':
        asyncio.run(serve(json.loads(sys.argv[2])))
    elif sys.argv[1] == 'peer':
        peer(*sys.argv[2:])
