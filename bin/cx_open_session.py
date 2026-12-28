"""Attach to a terminal-owned assistant. No launcher, lock, scratch copy or container stop."""
import asyncio
import contextlib
import json
import subprocess
import uuid

from cx_conversation import CodexDriver, DriverError, RpcRefused, LINE_LIMIT, UUID, launches


def command(container):
    return ['docker', 'exec', '-i', container, '/usr/bin/python3', '-I', '/usr/local/bin/cx_codex_open.py', 'peer']


def displayed(container):
    try:
        probe = subprocess.run(command(container), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=5, check=True)
        identity = json.loads(probe.stdout)
        if isinstance(identity, str) and UUID.fullmatch(identity):
            return identity
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def container_name(item):
    return f"cx-{int(item['started'])}-{item['pid']}"


async def displays(running):
    marked = [item for item in running if item.get('join')]
    current = await asyncio.gather(*(asyncio.to_thread(displayed, container_name(item)) for item in marked))
    return list(zip(marked, current))


async def locate(bot, channel, record):
    """Use live displays, including terminals that switched away from their launch ID."""
    if (not record.get('id') or record['agent'] != 'codex' or bot.config.get('join', True) is not True
            or not bot.computer_access(channel, record)):
        return
    running = [item for item in launches(bot.data_home / 'conversations')
               if item['running'] and item['agent'] == record['agent']]
    matches = []
    for item, identity in await displays(running):
        if not identity and (item['project'] == record['project'] or item['conversation'] == record['id']):
            bot.log('Cannot verify the open Codex display. The terminal or its private server is unavailable.')
            return
        if identity == record['id']:
            matches.append(item)
    if len(matches) != 1:
        return
    chosen = matches[0]
    if chosen['project'] != record['project'] or chosen['account'] != record['account']:
        return
    if any(not item['join'] and (item['conversation'] == record['id'] or
           not item['conversation'] and item['project'] == record['project']) for item in running):
        return
    return container_name(chosen)


class Joined:
    joined = True

    async def attach(self, container, current):
        self.container, self.current = container, current
        self.process = await asyncio.create_subprocess_exec(
            *command(container), self.identity, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, start_new_session=True, limit=LINE_LIMIT)
        self.tasks = [asyncio.create_task(self._read())]
        try:
            await asyncio.wait_for(self.handshake(), 15)
            if not self.alive:
                raise DriverError('Terminal closed')
        except BaseException:
            await self.close()
            raise

    async def verify(self):
        if not self.alive or self.closing or await self.current() != self.container:
            raise DriverError('The terminal changed. Check the conversation on the computer.')

    async def answer(self, key, answers):
        await self.verify()
        await super().answer(key, answers)

    async def decide(self, key, allow, note=''):
        await self.verify()
        await super().decide(key, allow, note)

    def failure(self):
        return 'The connection to the terminal closed.'

    async def close(self, force=False, wait=3):
        self.closing = True
        self.process.stdin.close()
        if not await self._gone(wait):
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
        await asyncio.gather(*self.tasks, return_exceptions=True)


class OpenCodex(Joined, CodexDriver):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.clients = set()
        self.confirmed = set()
        self.seen = set()

    async def handshake(self):
        await self.rpc('initialize', dict(clientInfo=dict(name='cx-discord', version='1'), capabilities=dict(experimentalApi=True)))
        await self.send(dict(method='initialized'))
        # Supplying any policy here would mutate the terminal's settings.
        result = await self.rpc('thread/resume', dict(threadId=self.identity, excludeTurns=True))
        thread = result['thread']
        status = thread['status']['type']
        if thread['id'] != self.identity or status not in ('idle', 'active'):
            raise DriverError('Unexpected thread state')
        if status == 'active' and not self.turn:
            page = await self.rpc('thread/turns/list', dict(threadId=self.identity, limit=1,
                                                          sortDirection='desc', itemsView='notLoaded'))
            latest = page['data'][0]
            if not self.turn and latest['status'] == 'inProgress' and latest['id'] != self.ended_turn:
                self.turn = latest['id']
                await self.begin()
            elif not self.turn and latest['status'] not in ('completed', 'interrupted', 'failed'):
                raise DriverError('Unexpected active turn')

    async def prompt(self, text, images=(), *, client=None):
        # Let native turn events own activity. A lost response never triggers a second RPC.
        await self._input(self.input_items(text, images), client)

    async def _input(self, given, client=None):
        client = client or str(uuid.uuid4())
        params = dict(threadId=self.identity, input=given, clientUserMessageId=client)
        turn = self.turn
        self.clients.add(client)
        try:
            if turn:
                try:
                    await self.rpc('turn/steer', dict(params, expectedTurnId=turn))
                except RpcRefused:
                    if self.turn == turn or client in self.confirmed or client not in self.clients:
                        raise
                    # Completion raced the steer. Only a definite refusal
                    # permits sending this same message as a new turn.
                    turn = None
            if not turn:
                result = await self.rpc('turn/start', params)
                started = result['turn']['id']
                if started != self.ended_turn:
                    self.turn = self.turn or started
        except RpcRefused:
            self.clients.discard(client)
            raise
        if client in self.clients:
            self.confirmed.add(client)

    async def finish(self, status, error=None, queued=0):
        # A terminal turn may end between the write and the response. It
        # cannot acknowledge an unconfirmed Discord delivery.
        confirmed, self.confirmed = self.confirmed, set()
        self.clients.difference_update(confirmed)
        self.active = False
        await self.emit('done', dict(status=status, error=error, silent=not confirmed, clients=confirmed, joined=True))

    async def _message(self, value):
        method, params = value.get('method'), value.get('params') or {}
        if method and params.get('threadId') not in (None, self.identity):
            return
        if method == 'thread/started':
            return
        if method == 'item/completed':
            item = params['item']
            if item.get('type') in ('agentMessage', 'userMessage'):
                if item['id'] in self.seen:
                    return
                if len(self.seen) >= 1000:
                    self.seen.clear()
                self.seen.add(item['id'])
                if item['type'] == 'userMessage':
                    client = item.get('clientId')
                    mine = client in self.clients
                    if mine:
                        self.confirmed.add(client)
                    words = '\n\n'.join(part['text'] for part in item.get('content', []) if part.get('type') == 'text')
                    for key in list(self.asks):
                        if key.startswith('message:'):
                            self.asks.pop(key)
                            await self.emit('ask-ended', dict(key=key))
                    await self.emit('prompt', dict(id=item['id'], text=words, mine=mine))
                    return
                if any(q.get('isSecret') or q.get('is_secret') for q in item.get('questions') or []):
                    return
        await super()._message(value)

    async def _asked(self, identity, method, params):
        # An error, decline or empty answer would resolve the request for the TUI too.
        if params.get('threadId') != self.identity or str(identity) in self.asks:
            return
        if method in ('item/commandExecution/requestApproval', 'item/fileChange/requestApproval') or (
                method == 'item/tool/requestUserInput' and params.get('questions')
                and not any(q.get('isSecret') or q.get('is_secret') for q in params['questions'])):
            await super()._asked(identity, method, params)
