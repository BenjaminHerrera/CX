"""A small Discord: REST and gateway on loopback, with made-up IDs only."""
import asyncio
import base64
import hashlib
import json
import re
import struct
import time
from email.parser import BytesParser

OWNER, STRANGER, BOT, GUILD, APPLICATION = '100', '666', '900', '500', '900'
TOKEN = 'offline-token-for-tests'
EPOCH = 1420070400000


class Discord:
    def __init__(self):
        self.channels, self.messages, self.commands = {}, {}, []
        self.callbacks, self.followups, self.requests = {}, {}, []
        self.sockets, self.events, self.identified, self.resumed = [], [], 0, []
        self.limits, self.failures = {}, {}
        self.nonces, self.count = {}, 0
        self.session = 'session-1'
        self.permissions = (1 << 52) - 1
        self.lost_replies = set()
        self.outage = False
        self.archived = set()
        self.profile, self.presence = dict(username='New Bot'), []

    def snowflake(self, at=None):
        self.count += 1
        return str((int((at or time.time()) * 1000) - EPOCH) << 22 | self.count & 0x3fffff)

    async def start(self):
        self.server = await asyncio.start_server(self.client, '127.0.0.1', 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.base = f'http://127.0.0.1:{self.port}'
        return self

    async def stop(self):
        self.server.close()
        for writer in self.sockets:
            writer.close()

    async def client(self, reader, writer):
        try:
            while True:
                head = await reader.readuntil(b'\r\n\r\n')
                first, *lines = head.decode('latin-1').split('\r\n')
                headers = {k.lower(): v.strip() for k, _, v in (line.partition(':') for line in lines if line)}
                if headers.get('upgrade') == 'websocket':
                    await self.gateway(reader, writer, headers)
                    return
                method, target, _ = first.split(' ')
                body = await reader.readexactly(int(headers.get('content-length', 0)))
                if self.outage:
                    writer.transport.abort()
                    return
                status, value, extra = await self.answer(method, target, headers, body)
                if status is None:  # Lose the reply after the request took effect.
                    writer.close()
                    return
                data = b'' if value is None else json.dumps(value).encode()
                extra = {'Content-Length': len(data), 'X-RateLimit-Bucket': 'b-' + method, 'X-RateLimit-Remaining': '5', **extra}
                writer.write(f'HTTP/1.1 {status} X\r\n'.encode() + ''.join(f'{k}: {v}\r\n' for k, v in extra.items()).encode() + b'\r\n' + data)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def answer(self, method, target, headers, body):
        path, _, query = target.partition('?')
        path = path.removeprefix('/api')
        files = {}
        if headers.get('content-type', '').startswith('multipart/form-data'):
            parsed = BytesParser().parsebytes(b'Content-Type: ' + headers['content-type'].encode() + b'\r\n\r\n' + body)
            value = {}
            for part in parsed.get_payload():
                if part.get_param('name', header='content-disposition') == 'payload_json':
                    value = json.loads(part.get_payload(decode=True))
                else:
                    files[part.get_filename()] = part.get_payload(decode=True)
        else:
            value = json.loads(body) if body else None
        self.requests.append((method, path, value))
        if not path.startswith(('/interactions/', '/webhooks/')) and headers.get('authorization') != 'Bot ' + TOKEN:
            return 401, dict(message='401: Unauthorized', code=0), {}
        for pattern, waits in self.limits.items():
            if waits and re.fullmatch(pattern, method + ' ' + path):
                wait = waits.pop(0)
                return 429, dict(message='You are being rate limited.', retry_after=wait, **{'global': False}), {'X-RateLimit-Scope': 'user'}
        for pattern, codes in self.failures.items():
            if codes and re.fullmatch(pattern, method + ' ' + path):
                return codes.pop(0), dict(message='Error', code=0), {}
        status, answer = self.route(method, path, dict(part.split('=') for part in query.split('&') if part), value, files)
        for pattern in list(self.lost_replies):
            if re.fullmatch(pattern, method + ' ' + path):
                self.lost_replies.discard(pattern)
                return None, None, {}
        return status, answer, {}

    def route(self, method, path, query, value, files):
        parts = path.strip('/').split('/')
        missing = (404, dict(message='Unknown', code=10003))
        if parts == ['gateway', 'bot']:
            return 200, dict(url=f'ws://127.0.0.1:{self.port}', session_start_limit=dict(remaining=900, reset_after=0, max_concurrency=1))
        if parts[0] == 'interactions':
            if parts[1] in self.callbacks:
                return 400, dict(message='Already acknowledged', code=40060)
            self.callbacks[parts[1]] = value
            return 204, None
        if parts[0] == 'webhooks':
            self.followups.setdefault(parts[2], []).append(value)
            return 200, dict(id='1')
        if parts[0] == 'applications' and method == 'PUT':
            self.commands = value
            return 200, value
        if method == 'PATCH' and path in ('/applications/@me', '/users/@me'):
            self.profile.update(value)
            return 200, dict(id=BOT, username=self.profile['username'])
        if path == '/applications/@me':
            return 200, dict(icon=self.profile.get('icon'), id=APPLICATION, name='Test Bot', flags=1 << 19, bot_public=False, owner=dict(id=OWNER, username='owner'))
        if path == '/users/@me':
            return 200, dict(id=BOT, username=self.profile['username'])
        if path == '/users/@me/guilds':
            return 200, [dict(id=GUILD, name='Private')]
        if parts[0] == 'guilds' and parts[2] == 'members':
            return 200, dict(roles=['501'])
        if parts[0] == 'guilds' and parts[2] == 'roles':
            return 200, [dict(id=GUILD, permissions='0'), dict(id='501', permissions=str(self.permissions)), dict(id='502', permissions='8')]
        if parts[0] == 'guilds' and parts[2:] == ['threads', 'active']:
            return 200, dict(threads=[c for c in self.channels.values() if c['type'] == 11])
        if parts[0] == 'guilds' and parts[2] == 'channels':
            if method == 'GET':
                return 200, list(self.channels.values())
            if method == 'PATCH':
                for item in value:
                    self.channels[item['id']]['position'] = item['position']
                return 204, None
            channel = dict(id=self.snowflake(), name=value['name'], type=value['type'], parent_id=value.get('parent_id'), topic=value.get('topic'),
                           permission_overwrites=value.get('permission_overwrites'), position=value.get('position', len(self.channels)))
            self.channels[channel['id']] = channel
            self.messages[channel['id']] = []
            self.dispatch('CHANNEL_CREATE', dict(channel, guild_id=GUILD))
            return 201, channel
        if parts[0] == 'channels':
            channel = self.channels.get(parts[1])
            if not channel:
                return missing
            if len(parts) == 2:
                if method == 'DELETE':
                    self.channels.pop(parts[1])
                    self.dispatch('CHANNEL_DELETE', dict(channel, guild_id=GUILD))
                else:
                    channel.update(value)
                    self.dispatch('CHANNEL_UPDATE', dict(channel, guild_id=GUILD))
                return 200, channel
            if parts[2] == 'typing':
                return 204, None
            if parts[2] == 'threads':
                thread = dict(id=self.snowflake(), name=value['name'], type=11, parent_id=parts[1])
                self.channels[thread['id']], self.messages[thread['id']] = thread, []
                return 201, thread
            found = self.messages[parts[1]]
            if method == 'POST':
                if not (value.get('content') or value.get('embeds') or files):
                    return 400, dict(message='Cannot send an empty message', code=50006)
                if len(value.get('content') or '') > 2000:
                    return 400, dict(message='Invalid Form Body', code=50035)
                if value.get('enforce_nonce') and value['nonce'] in self.nonces:
                    return 200, self.nonces[value['nonce']]
                message = dict(value, id=self.snowflake(), author=dict(id=BOT, bot=True), channel_id=parts[1], files=files,
                               attachments=[dict(filename=name) for name in files])
                self.nonces[value.get('nonce')] = {k: v for k, v in message.items() if k != 'files'}
                found.append(message)
                self.dispatch('MESSAGE_CREATE', dict({k: v for k, v in message.items() if k != 'files'}, guild_id=GUILD, type=0))
                return 200, self.nonces[value.get('nonce')]
            if method == 'GET':
                before = int(query.get('before', 1 << 70))
                return 200, [{k: v for k, v in m.items() if k != 'files'} for m in reversed(found) if int(m['id']) < before][:int(query.get('limit', 50))]
            message = next((m for m in found if m['id'] == parts[3]), None)
            if not message:
                return missing
            if method == 'DELETE':
                found.remove(message)
                return 204, None
            message.update(value)
            return 200, {k: v for k, v in message.items() if k != 'files'}
        return missing

    # Gateway

    async def gateway(self, reader, writer, headers):
        accept = base64.b64encode(hashlib.sha1((headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        writer.write(f'HTTP/1.1 101 X\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n'.encode())
        self.frame(writer, dict(op=10, d=dict(heartbeat_interval=200)))
        try:
            while True:
                first, second = await reader.readexactly(2)
                size = second & 0x7f
                if size == 126:
                    size = struct.unpack('>H', await reader.readexactly(2))[0]
                mask = await reader.readexactly(4)
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(await reader.readexactly(size)))
                if first & 15 == 8:
                    break
                if first & 15 == 10:
                    self.pong = payload
                    continue
                packet = json.loads(payload)
                if packet['op'] == 1:
                    self.frame(writer, dict(op=11))
                elif packet['op'] == 3:
                    self.presence.append(packet['d'])
                elif packet['op'] == 2:
                    self.presence.append(packet['d'].get('presence'))
                    self.identified += 1
                    assert packet['d']['token'] == TOKEN and packet['d']['intents'] == 33281
                    self.sockets = [writer]
                    self.dispatch('READY', dict(user=dict(id=BOT), session_id=self.session, resume_gateway_url=f'ws://127.0.0.1:{self.port}'))
                elif packet['op'] == 6:
                    self.resumed.append(packet['d']['seq'])
                    self.sockets = [writer]
                    for event in self.events:
                        if event['s'] > packet['d']['seq']:
                            self.frame(writer, event)
                    self.dispatch('RESUMED', {})
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        writer.close()

    @staticmethod
    def frame(writer, value, pieces=1, opcode=1):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        step = max(1, -(-len(data) // pieces))
        chunks = [data[i:i + step] for i in range(0, len(data), step)] or [b'']
        for index, chunk in enumerate(chunks):
            head = bytes([(0x80 if index == len(chunks) - 1 else 0) | (opcode if index == 0 else 0)])
            head += bytes([len(chunk)]) if len(chunk) < 126 else bytes([126]) + struct.pack('>H', len(chunk)) if len(chunk) < 65536 else bytes([127]) + struct.pack('>Q', len(chunk))
            writer.write(head + chunk)

    def dispatch(self, name, data):
        event = dict(op=0, t=name, s=len(self.events) + 1, d=data)
        self.events.append(event)
        for writer in self.sockets:
            if not writer.is_closing():
                self.frame(writer, event)

    def drop(self):
        """Cut the connection. Events that follow are replayed after a resume."""
        for writer in self.sockets:
            writer.transport.abort()
        self.sockets = []

    # What the owner does

    def write(self, channel, content, user=OWNER, at=None, **extra):
        message = dict(dict(id=self.snowflake(at), channel_id=channel, content=content, author=dict(id=user), attachments=[], type=0), **extra)
        self.messages[channel].append(message)
        self.dispatch('MESSAGE_CREATE', dict(message, guild_id=GUILD))
        return message

    def interact(self, kind, data, channel, user=OWNER, guild=GUILD):
        identity = self.snowflake()
        self.dispatch('INTERACTION_CREATE', dict(id=identity, token='t' + identity, type=kind, data=data, channel_id=channel, guild_id=guild,
                                                 member=dict(user=dict(id=user))))
        return identity

    def press(self, channel, identity, values=None, user=OWNER):
        return self.interact(3, dict(custom_id=identity, **(dict(values=values) if values else {})), channel, user)

    def submit(self, channel, identity, fields):
        return self.interact(5, dict(custom_id=identity, components=[dict(type=1, components=[dict(type=4, custom_id=k, value=v)]) for k, v in fields.items()]), channel)

    def command(self, channel, name, **options):
        return self.interact(2, dict(name=name, options=[dict(name=k, type=3, value=v) for k, v in options.items()]), channel)

    def texts(self, channel):
        """What each message shows. Copies of earlier messages are in an embed without a title."""
        return [m.get('content') or '\n'.join(e.get('description') or '' for e in m.get('embeds') or [] if not e.get('title')) for m in self.messages.get(channel, [])]

    def buttons(self, message):
        return [item for line in message.get('components') or [] for item in line['components']]
