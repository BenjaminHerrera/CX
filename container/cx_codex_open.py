"""Run a Codex TUI and an optional second client on private container sockets."""
import asyncio
import contextlib
import base64
import hashlib
import json
import os
from pathlib import Path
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


def options(args):
    """Keep native argument boundaries. Decline unrecognized or incompatible options."""
    server, terminal, added, root_arguments = [], [], [], set()
    cwd, first, i = Path.cwd(), True, 0
    key = 'sandbox_workspace_write.writable_roots'
    roots = None
    while i < len(args):
        start, arg = i, args[i]
        i += 1
        if arg == '--':
            terminal.extend(args[start:])
            break
        if not arg.startswith('-'):
            if first and arg in COMMANDS:
                return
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
            if flag in ('-c', '--config') and value.partition('=')[0].strip() == key:
                roots = value.partition('=')[2]
                root_arguments.update(range(len(server), len(server) + i - start))
            server.extend(args[start:i])
        elif flag == '--add-dir':
            if not value:
                return
            added.append(value)
        else:
            if flag in ('-C', '--cd'):
                cwd = Path.cwd() / value
            terminal.extend(args[start:i])
    if added:
        if roots is not None:
            roots = tomllib.loads('roots=' + roots)['roots']
        else:
            config = Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')) / 'config.toml'
            roots = []
            if config.is_file():
                with config.open('rb') as stream:
                    roots = tomllib.load(stream).get('sandbox_workspace_write', {}).get('writable_roots', [])
        if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
            return
        merged = dict.fromkeys(roots + [str(cwd / item) for item in added])
        server = [arg for index, arg in enumerate(server) if index not in root_arguments]
        server.extend(['-c', key + '=' + json.dumps(list(merged), ensure_ascii=False)])
    return server, terminal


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

    def feed(self, data):
        self.buf.extend(data)
        if self.http:
            end = self.buf.find(b'\r\n\r\n')
            if end < 0:
                if len(self.buf) > 65536:
                    raise ValueError
                return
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
            del self.buf[:start + length]
            opcode = flags & 15
            if opcode in (0, 1, 2):
                self.message.extend(payload)
                if flags & 128:
                    yield 1, self.message
                    self.message = bytearray()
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
    def __init__(self):
        self.thread = self.pending = None
        self.peers = set()
        self.disabled = False

    def select(self, thread=None):
        self.thread = thread
        for peer in self.peers:
            peer.close()

    def observe(self, outgoing, packet):
        method = packet.get('method')
        if outgoing and method in ('thread/start', 'thread/resume', 'thread/fork'):
            self.select()
            self.pending = packet['id']
        elif outgoing and method == 'thread/unsubscribe' and packet['params']['threadId'] == self.thread:
            self.select()
        elif not outgoing and method is None and self.pending is not None and packet.get('id') == self.pending:
            self.pending = None
            if 'result' in packet:
                self.select(packet['result']['thread']['id'])

    async def pipe(self, reader, writer, outgoing):
        frames = Frames()
        while chunk := await reader.read(65536):
            if not self.disabled:
                try:
                    for opcode, body in frames.feed(chunk):
                        if opcode == 1:
                            self.observe(outgoing, json.loads(body))
                except Exception:
                    self.disabled = True
                    self.select()
            writer.write(chunk)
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


async def serve():
    display = Display()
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
            server, terminal = split
            ROOT.mkdir(mode=0o700)
            for command in (['codex', 'app-server', *server, '--listen', 'unix://' + str(ROOT / 'server')],
                            [sys.executable, '-I', __file__, 'serve']):
                child = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True,
                                         stdout=subprocess.PIPE if children else subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                children.append(child)
            deadline = time.monotonic() + 12
            while children[0].poll() is None and time.monotonic() < deadline:
                if select.select([child.stdout], [], [], .1)[0]:
                    if child.stdout.readline() == b'ready\n' and children[0].poll() is None:
                        os.execvp('codex', ['codex', '--remote', 'unix://' + str(ROOT / 'terminal'), *terminal])
                    break
    except (OSError, ValueError, AttributeError, KeyError):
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
        asyncio.run(serve())
    elif sys.argv[1] == 'peer':
        peer(*sys.argv[2:])
