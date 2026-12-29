"""Discord transport for the CX bot: REST with rate limits and a resumable gateway.

Standard library only. The token stays in this host process: it is sent to
Discord in the Authorization header and the gateway identify payload, and never
reaches an argument list, a log line, an error message or a container.
"""
import asyncio
import base64
import contextlib
import hashlib
import http.client
import json
import os
import random
import socket
import ssl
import struct
import time
import uuid
from urllib.parse import urlencode, urlsplit

API = 'https://discord.com/api/v10'
# GUILDS, GUILD_MESSAGES, MESSAGE_CONTENT
INTENTS = 1 << 0 | 1 << 9 | 1 << 15
MAX_MESSAGE = 16 * 1024 * 1024
FATAL = {
    4004: 'Discord rejected the bot token. Reset it in the developer portal and run cx discord setup',
    4010: 'Invalid shard',
    4011: 'This bot is in too many servers for one connection',
    4012: 'Discord no longer supports this gateway version. Update CX',
    4013: 'Invalid intents',
    4014: 'Turn on Message Content Intent on the Bot page of the developer portal, then start again',
}
NEW_SESSION = {1000, 1001, 4003, 4007, 4009}


class DiscordError(Exception):
    """Discord answered with an error. The message is safe to show."""

    def __init__(self, status, code, message):
        super().__init__(f'Discord error {status}' + (f' ({code})' if code else '') + f': {message}')
        self.status, self.code = status, code


class RateLimited(Exception):
    def __init__(self, retry_after):
        super().__init__(f'Discord asks to wait {retry_after:.0f} seconds')
        self.retry_after = retry_after


class Uncertain(Exception):
    """The request may have taken effect. Reconcile before another attempt."""


class Fatal(Exception):
    """The service cannot continue without the owner."""


def allowed_base(base):
    parts = urlsplit(base)
    if base == API or (parts.scheme == 'http' and parts.hostname == '127.0.0.1'):
        return base.rstrip('/')
    raise ValueError('The Discord address can only be changed to a loopback test server')


class Rest:
    """Serialized per route. Honors Discord's rate-limit headers and 429 replies."""

    def __init__(self, token, version='0', base=API, clock=time.monotonic):
        self._token = token
        self.base = allowed_base(base)
        self.agent = f'DiscordBot (cx, {version})'
        self.clock = clock
        self.locks, self.buckets, self.blocked = {}, {}, {}
        self.pool, self.open, self.closed = [], set(), False
        self.global_until = 0.0
        self.invalid = []
        self.pause = 1.0
        self.tls = ssl.create_default_context() if self.base.startswith('https') else None

    def _connection(self):
        parts = urlsplit(self.base)
        if self.tls:
            return http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=30, context=self.tls)
        return http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)

    def _exchange(self, method, path, body, headers, repeat):
        """Runs in a worker thread. Returns (status, headers, bytes) or raises OSError."""
        reused = bool(self.pool)
        connection = self.pool.pop() if reused else self._connection()
        try:
            for attempt in (0, 1):
                self.open.add(connection)
                if self.closed:
                    raise ConnectionAbortedError('The bot stops')
                # The limit covers a whole upload. A slow line needs more time for a file.
                connection.timeout = 30 + len(body or b'') // 50000
                if connection.sock:
                    connection.sock.settimeout(connection.timeout)
                try:
                    connection.request(method, urlsplit(self.base).path + path, body=body, headers=headers)
                    response = connection.getresponse()
                    data = response.read(MAX_MESSAGE)
                    break
                except (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError):
                    # A pooled connection that Discord closed while idle. Only a
                    # request that is safe to repeat may use a new connection.
                    self.open.discard(connection)
                    connection.close()
                    if attempt or not reused or not repeat:
                        raise
                    connection = self._connection()
            if response.will_close:
                connection.close()
            elif len(self.pool) < 4:
                self.pool.append(connection)
            else:
                connection.close()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, data
        except BaseException:
            connection.close()
            raise
        finally:
            self.open.discard(connection)

    def _count_invalid(self):
        now = self.clock()
        self.invalid = [at for at in self.invalid if now - at < 600] + [now]
        if len(self.invalid) > 1000:
            raise Fatal('Discord rejected too many requests in ten minutes. The bot stopped to protect your account')

    async def request(self, method, path, body=None, *, query=None, files=None, repeat=None,
                      auth=True, max_wait=120.0, attempts=5):
        """Send one API request.

        repeat: whether the request can be sent again after an unknown outcome.
        Defaults to every method except POST. A POST with an enforced nonce can
        be repeated because Discord returns the first message.
        """
        if repeat is None:
            repeat = method != 'POST' or bool(isinstance(body, dict) and body.get('enforce_nonce') and body.get('nonce'))
        segments = path.strip('/').split('/')
        # Discord scopes limits by the top-level resource. Keep that ID and
        # drop the others, so that all messages of one channel share a route.
        route = method + ' ' + '/'.join(
            part if index == 1 or not part.isdigit() else ':id' for index, part in enumerate(segments))
        if segments[0] in ('interactions', 'webhooks'):
            route = method + ' ' + '/'.join(segments[:2])
        if query:
            path += '?' + urlencode(query)
        headers = {'User-Agent': self.agent, 'Accept': 'application/json'}
        if auth:
            headers['Authorization'] = 'Bot ' + self._token
        if files:
            boundary = 'cx' + uuid.uuid4().hex
            payload = multipart(boundary, body, files)
            headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
        elif body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode()
            headers['Content-Type'] = 'application/json'
        else:
            payload = None
            if method in ('POST', 'PUT', 'PATCH'):
                headers['Content-Length'] = '0'
        deadline = self.clock() + max_wait
        async with self.locks.setdefault(route, asyncio.Lock()):
            for attempt in range(attempts):
                wait = max(self.blocked.get(self.buckets.get(route, route), 0), self.global_until) - self.clock()
                if wait > 0:
                    if self.clock() + wait > deadline:
                        raise RateLimited(wait)
                    await asyncio.sleep(wait)
                try:
                    status, reply, data = await asyncio.to_thread(self._exchange, method, path, payload, headers, repeat)
                except (OSError, http.client.HTTPException) as error:
                    if not repeat:
                        raise Uncertain('No reply from Discord. The request may have taken effect') from error
                    if attempt == attempts - 1 or self.closed:
                        raise ConnectionError('Discord cannot be reached') from None
                    await asyncio.sleep(self.pause * min(2 ** attempt, 15) * random.uniform(.5, 1))
                    continue
                bucket = reply.get('x-ratelimit-bucket')
                if bucket:
                    self.buckets[route] = bucket + ' ' + (segments[1] if len(segments) > 1 else '')
                if reply.get('x-ratelimit-remaining') == '0':
                    self.blocked[self.buckets.get(route, route)] = self.clock() + number(reply.get('x-ratelimit-reset-after'))
                try:
                    value = json.loads(data) if data else None
                except ValueError:
                    value = None
                if status == 429:
                    if reply.get('x-ratelimit-scope') != 'shared':
                        self._count_invalid()
                    delay = number((value or {}).get('retry_after') if isinstance(value, dict) else None,
                                   number(reply.get('retry-after'), 5.0)) + .05
                    if reply.get('x-ratelimit-global') or isinstance(value, dict) and value.get('global'):
                        self.global_until = self.clock() + delay
                    else:
                        self.blocked[self.buckets.get(route, route)] = self.clock() + delay
                    if self.clock() + delay > deadline or attempt == attempts - 1:
                        raise RateLimited(delay)
                    continue
                if status in (401, 403):
                    self._count_invalid()
                if status == 401 and auth:
                    raise Fatal(FATAL[4004])
                if status >= 500:
                    if not repeat:
                        raise Uncertain(f'Discord answered {status}. The request may have taken effect')
                    if attempt < attempts - 1:
                        await asyncio.sleep(self.pause * min(2 ** attempt, 15) * random.uniform(.5, 1))
                        continue
                if status >= 400:
                    detail = value if isinstance(value, dict) else {}
                    raise DiscordError(status, detail.get('code'), describe(detail))
                return value
        raise ConnectionError('Discord cannot be reached')

    def close(self):
        """Also cut requests that still wait for a reply, so that stopping is quick."""
        self.closed = True
        while self.pool:
            self.pool.pop().close()
        for connection in list(self.open):
            if connection.sock:
                with contextlib.suppress(OSError):
                    connection.sock.shutdown(socket.SHUT_RDWR)


def number(value, default=0.0):
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return default


def describe(detail):
    """Name the rejected fields. Discord never echoes the token."""
    parts = []

    def walk(value, trail):
        if isinstance(value, dict):
            for item in value.get('_errors', []) if isinstance(value.get('_errors'), list) else []:
                parts.append('.'.join(trail) + ': ' + str(item.get('message', ''))[:200])
            for key, child in value.items():
                if key != '_errors':
                    walk(child, trail + [str(key)])

    walk(detail.get('errors'), [])
    return (str(detail.get('message') or 'request rejected')[:200] + (' [' + '; '.join(parts[:4]) + ']' if parts else ''))


def multipart(boundary, body, files):
    """files: (name, bytes) pairs. Names are reduced to a safe ASCII subset."""
    chunks = []
    body = dict(body or {})
    body['attachments'] = [dict(id=index, filename=safe_name(name)) for index, (name, _) in enumerate(files)]
    chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
                  'Content-Type: application/json\r\n\r\n'.encode() + json.dumps(body, ensure_ascii=False).encode() + b'\r\n')
    for index, (name, data) in enumerate(files):
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="files[{index}]"; '
                      f'filename="{safe_name(name)}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + data + b'\r\n')
    return b''.join(chunks) + f'--{boundary}--\r\n'.encode()


def safe_name(name):
    kept = ''.join(c if c.isascii() and (c.isalnum() or c in '._-') else '_' for c in str(name))
    return kept.strip('.')[-100:] or 'file'


class Closed(Exception):
    def __init__(self, code):
        super().__init__(f'connection closed ({code})')
        self.code = code


class WebSocket:
    """Minimal RFC 6455 client: text messages, fragments, ping and close."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()

    @classmethod
    async def connect(cls, url, timeout=20):
        parts = urlsplit(url)
        if parts.scheme != 'wss' and not (parts.scheme == 'ws' and parts.hostname == '127.0.0.1'):
            raise ValueError('Expected a secure gateway address')
        secure = parts.scheme == 'wss'

        async def handshake():
            reader, writer = await asyncio.open_connection(
                parts.hostname, parts.port or (443 if secure else 80), limit=MAX_MESSAGE,
                **(dict(ssl=ssl.create_default_context(), server_hostname=parts.hostname) if secure else {}))
            try:
                key = base64.b64encode(os.urandom(16)).decode()
                target = (parts.path or '/') + ('?' + parts.query if parts.query else '')
                writer.write((f'GET {target} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n'
                              f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
                await writer.drain()
                head = (await reader.readuntil(b'\r\n\r\n')).decode('latin-1').split('\r\n')
                fields = {k.strip().lower(): v.strip() for k, _, v in (line.partition(':') for line in head[1:])}
                expected = base64.b64encode(hashlib.sha1(
                    (key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
                if head[0].split(' ')[1:2] != ['101'] or fields.get('sec-websocket-accept') != expected:
                    raise ConnectionError('Discord refused the gateway connection')
                return cls(reader, writer)
            except BaseException:
                writer.close()
                raise

        return await asyncio.wait_for(handshake(), timeout)

    async def _frame(self, opcode, payload):
        size = len(payload)
        head = bytes([0x80 | opcode])
        if size < 126:
            head += bytes([0x80 | size])
        elif size < 65536:
            head += bytes([0x80 | 126]) + struct.pack('>H', size)
        else:
            head += bytes([0x80 | 127]) + struct.pack('>Q', size)
        mask = os.urandom(4)
        masked = bytes(value ^ mask[index & 3] for index, value in enumerate(payload))
        async with self.lock:
            self.writer.write(head + mask + masked)
            await self.writer.drain()

    async def send(self, value):
        await self._frame(1, json.dumps(value, ensure_ascii=False).encode())

    async def receive(self):
        """Return the next text message. Raises Closed when the connection ends."""
        message = bytearray()
        while True:
            try:
                first, second = await self.reader.readexactly(2)
                size = second & 0x7f
                if size == 126:
                    size = struct.unpack('>H', await self.reader.readexactly(2))[0]
                elif size == 127:
                    size = struct.unpack('>Q', await self.reader.readexactly(8))[0]
                if second & 0x80 or first & 0x70 or size + len(message) > MAX_MESSAGE:
                    raise Closed(1002)
                payload = await self.reader.readexactly(size) if size else b''
            except (asyncio.IncompleteReadError, OSError):
                raise Closed(1006) from None
            opcode = first & 0x0f
            if opcode == 8:
                raise Closed(struct.unpack('>H', payload[:2])[0] if len(payload) >= 2 else 1005)
            if opcode == 9:
                await self._frame(10, payload)
            elif opcode in (0, 1, 2):
                message += payload
                if first & 0x80:
                    return message.decode('utf-8', 'replace')

    async def close(self, code=1000):
        try:
            await asyncio.wait_for(self._frame(8, struct.pack('>H', code)), 2)
        except (OSError, asyncio.TimeoutError):
            pass
        self.writer.close()
        try:
            await asyncio.wait_for(self.writer.wait_closed(), 2)
        except (OSError, asyncio.TimeoutError, ssl.SSLError):
            pass


def presence(status, words):
    return dict(since=None, afk=False, status=status, activities=[dict(name='Custom Status', type=4, state=words[:128])])


class Gateway:
    """Keeps one session. Discord replays missed events in order after a resume."""

    def __init__(self, token, rest, on_event, log=lambda text: None, connect=WebSocket.connect):
        self._token, self.rest, self.on_event, self.log, self.connect = token, rest, on_event, log, connect
        self.session = self.resume_url = None
        self.sequence = None
        self.socket = None
        self.stopping = False
        self.connected = False
        self.backoff = 1.0
        self.presence = presence('online', 'Ready')

    async def run(self):
        while not self.stopping:
            try:
                await self._connection()
            except Closed as closed:
                self.connected = False
                if closed.code in FATAL:
                    raise Fatal(FATAL[closed.code]) from None
                if closed.code in NEW_SESSION:
                    self.session = None
                self.log(f'gateway connection ended ({closed.code}); reconnecting')
            except (OSError, asyncio.TimeoutError, ssl.SSLError, asyncio.IncompleteReadError, RateLimited, DiscordError) as error:
                self.connected = False
                self.log(f'gateway unavailable ({type(error).__name__}); retrying')
            if not self.stopping:
                await asyncio.sleep(self.backoff * random.uniform(.5, 1))
                self.backoff = min(self.backoff * 2, 60)

    async def _address(self):
        """A new session needs an identify, and Discord allows only 1,000 a day."""
        if self.session and self.resume_url:
            return self.resume_url
        value = await self.rest.request('GET', '/gateway/bot')
        limit = value.get('session_start_limit') or {}
        if limit.get('remaining', 1000) < 20:
            wait = number(limit.get('reset_after')) / 1000 + 1
            self.log(f'almost no new sessions left today; waiting {wait:.0f} seconds')
            await asyncio.sleep(wait)
        return value['url']

    async def _connection(self):
        address = await self._address()
        socket = self.socket = await self.connect(address.rstrip('/') + '/?v=10&encoding=json')
        beat = None
        acknowledged = asyncio.Event()
        try:
            hello = json.loads(await asyncio.wait_for(socket.receive(), 30))
            if hello.get('op') != 10:
                raise Closed(1002)
            acknowledged.set()
            beat = asyncio.create_task(self._heartbeat(socket, hello['d']['heartbeat_interval'] / 1000, acknowledged))
            if self.session:
                await socket.send(dict(op=6, d=dict(token=self._token, session_id=self.session, seq=self.sequence)))
            else:
                self.sequence = None
                await socket.send(dict(op=2, d=dict(
                    token=self._token, intents=INTENTS,
                    properties=dict(os='linux', browser='cx', device='cx'), presence=self.presence)))
            while True:
                packet = json.loads(await socket.receive())
                op = packet.get('op')
                if op == 0:
                    await self._dispatch(packet)
                elif op == 1:
                    await socket.send(dict(op=1, d=self.sequence))
                elif op == 7:
                    raise Closed(4000)
                elif op == 9:
                    self.connected = False
                    if not packet.get('d'):
                        self.session = None
                    await asyncio.sleep(random.uniform(1, 5))
                    raise Closed(4000)
                elif op == 11:
                    acknowledged.set()
        finally:
            self.connected = False
            if beat:
                beat.cancel()
            # Codes 1000 and 1001 would end the session and lose the replay.
            await socket.close(1000 if self.stopping else 4000)
            self.socket = None

    async def _dispatch(self, packet):
        name, data = packet.get('t'), packet.get('d')
        if name == 'READY':
            self.session, self.resume_url = data['session_id'], data['resume_gateway_url']
        if name in ('READY', 'RESUMED'):
            self.log('connected' if name == 'READY' else 'connection resumed')
            with contextlib.suppress(OSError):  # It may have changed in the meantime.
                await self.socket.send(dict(op=3, d=self.presence))
        await self.on_event(name, data)
        if name in ('READY', 'RESUMED'):
            self.connected, self.backoff = True, 1.0
        # Advance only after the handler accepted the event, so that a resume
        # replays an event that was interrupted.
        if packet.get('s') is not None:
            self.sequence = packet['s']

    async def _heartbeat(self, socket, interval, acknowledged):
        await asyncio.sleep(interval * random.random())
        while True:
            if not acknowledged.is_set():
                self.log('no heartbeat reply; reconnecting')
                socket.writer.close()  # The reader reports the end of the connection.
                return
            acknowledged.clear()
            try:
                await socket.send(dict(op=1, d=self.sequence))
            except OSError:
                return
            await asyncio.sleep(interval)

    async def show_presence(self, status, words):
        """The line under the bot's name. A new session starts with the last one."""
        self.presence = presence(status, words)
        if self.connected and self.socket:
            with contextlib.suppress(OSError):
                await self.socket.send(dict(op=3, d=self.presence))

    async def stop(self):
        self.stopping = True
        if self.socket:
            await self.socket.close(1000)
