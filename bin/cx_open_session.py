"""Attach to a terminal-owned assistant. No launcher, lock, scratch copy or container stop."""
import asyncio
import base64
import collections
import contextlib
import json
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import cx_discord_files as attachments
import cx_discord_questions as plugin
import cx_discord_terminal as terminal
import cx_discord_text as markup
from cx_handoff import save, claude_model
from cx_conversation import (check_choice, ClaudeDriver, claude_limits, claude_step, CodexDriver, DriverError, RpcRefused, LINE_LIMIT,
                             UUID, launches, local_workflows)

LONGEST = 60000  # What the terminal takes as one paste, as JSON
SHORT = 24000    # A file up to this size stands in the message itself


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


def claude_display(home, item):
    try:
        root = home / 'conversations' / f"questions-{item['pid']}-{item['started']}"
        if root.parent.is_symlink() or root.is_symlink():
            return
        state = plugin.read_state(root)
        if state.get('generation') and UUID.fullmatch(state.get('session', '')):
            return state['session']
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return


def reported_work(value):
    """Background tasks as (ID, name, start), and the number of scheduled prompts, as the hooks last reported them."""
    value = value if isinstance(value, dict) else {}
    # The assistant can write this file, too. A start that cannot be true is left out.
    tasks = [(key, name, since if isinstance(since, (int, float)) and 0 < since <= time.time() + 60 else None)
             for key, name, since in (task for task in value.get('background') or [] if isinstance(task, list) and len(task) == 3)
             if isinstance(key, str) and isinstance(name, str)]
    return tasks, value['scheduled'] if isinstance(value.get('scheduled'), int) else 0


def claude_work(home, found, record):
    """What an open Claude Code session left running after its last reply. Its hooks keep that, also if nobody has joined."""
    for item in found:
        if item['running'] and item['agent'] == 'claude' and item['project'] == record['project'] and claude_display(home, item) == record['id']:
            with contextlib.suppress(OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
                return reported_work(plugin.read_state(home / 'conversations' / f"questions-{item['pid']}-{item['started']}").get('work'))
    return [], 0


async def displays(running, home):
    marked = [item for item in running if item.get('join')]
    current = await asyncio.gather(*(asyncio.to_thread(displayed, container_name(item)) if item['agent'] == 'codex'
                                     else asyncio.to_thread(claude_display, home, item) for item in marked))
    return list(zip(marked, current))


async def locate(bot, channel, record, quiet=False):
    """Use live displays, including terminals that switched away from their launch ID."""
    if (not record.get('id') or record['agent'] not in ('codex', 'claude') or bot.config.get('join', True) is not True
            or not bot.computer_access(channel, record)):
        return
    running = [item for item in launches(bot.data_home / 'conversations')
               if item['running'] and item['agent'] == record['agent']]
    matches = []
    for item, identity in await displays(running, bot.data_home):
        if not identity and (item['project'] == record['project'] or item['conversation'] == record['id']):
            if not quiet:
                bot.log('Cannot verify the open display. The terminal or its private server is unavailable.')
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
    if chosen['agent'] == 'claude':
        try:
            terminal.shortcut(bot.data_home, chosen['account'])
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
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

    async def activity(self):
        """For the note in the channel. The terminal alone decides how long it runs."""
        async with self.probing:
            with contextlib.suppress(DriverError, OSError, asyncio.TimeoutError):
                await self.prepare_return()
            _, started, pid = self.container.split('-')
            tasks = await asyncio.to_thread(local_workflows, int(pid), int(started))
            self.workflows_unknown = tasks is None
            if tasks is not None:
                self.workflows = tasks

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
        self.model, self.effort = result.get('model'), result.get('reasoningEffort')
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
            if method == 'turn/completed' and params['threadId'] in self.children:
                self.children.discard(params['threadId'])  # The terminal shows its work. Here it only counts as running.
                await self.emit('notes', {})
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


class OpenClaude(Joined, ClaudeDriver):
    """A single lease on a terminal plugin. The supervisor alone owns the PTY."""
    def __init__(self, *args, home, read, known=(), since=0, mine=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.home = home
        # Hooks report prompts, steps and the final reply. What Claude writes
        # in between is only in the conversation file.
        self.read, self.known, self.since = read, set(known), since
        self.page, self.look_at, self.unread, self.reading = None, 0, False, None
        self.patience = 0
        self.asked_at = {}
        self.words = []
        self.window, self.trailing = None, False
        self.mine, self.told = mine, False
        self.levels = {}  # By model, as /effort has shown them in this terminal
        self.owner = uuid.uuid4().hex
        self.turn = self.client = self.pending = None
        self.queue = collections.deque()
        self.images = []
        self.watcher = None

    @property
    def alive(self):
        return self.watcher is not None and not self.watcher.done()

    async def attach(self, container, current):
        self.container, self.current = container, current
        _, started, pid = container.split('-')
        self.launch = int(started)
        self.root = self.home / 'conversations' / f'questions-{pid}-{started}'
        self.path = self.root.parent / f'deliver-{pid}'
        self.stop_path = self.path.with_suffix('.stop')
        page = await self._read(10)  # Before the lease starts
        with plugin.update(self.root) as state:
            if state.get('session') != self.identity or state.get('until', 0) > time.time():
                raise DriverError('Claude terminal unavailable')
            self.generation = state['generation']
            state.update(owner=self.owner, until=time.time() + 4, events=[])
        self.lease_until = state['until']
        self.turn = state['turn']
        self._work(state.get('work'))
        if self.turn:
            await self.begin()
        await self._updates(page)
        await self._requests(state['asks'])
        self.watcher = asyncio.create_task(self._watch())

    def _check(self, state):
        if (state.get('session') != self.identity or state.get('generation') != self.generation
                or state.get('owner') != self.owner or state.get('until', 0) <= time.time()):
            raise DriverError('Claude changed conversations')

    async def _watch(self):
        verify_at = 0
        try:
            while not self.closing:
                try:
                    with plugin.update(self.root) as state:
                        self._check(state)
                        rows, state['events'] = state['events'], []
                        work = state.get('work')
                        if state['until'] < time.time() + 2:
                            state['until'] = time.time() + 4
                except (OSError, ValueError):
                    # During a delivery the supervisor may be waiting for
                    # this same lock or state file. Never outlive our lease.
                    if time.time() >= self.lease_until:
                        raise
                    await asyncio.sleep(.12)
                    continue
                self.lease_until = state['until']
                self.patience = time.monotonic() + 1  # For all looks at the file in this round
                if time.monotonic() >= verify_at:
                    await self.verify()
                    verify_at = time.monotonic() + 1
                if rows:
                    self._work(work)
                for row in rows:
                    await self._event(row)
                if (self.turn or self.reading or self.trailing) and time.monotonic() >= self.look_at:
                    await self._updates(await self._read())
                    if self.trailing and not self.reading:
                        self.trailing = False
                        await self.emit('notes', {})
                await self._requests(await self._ripe(state['asks']))
                if self.pending:
                    if not self.path.exists():
                        if not self.deadline:
                            self.deadline = time.monotonic() + terminal.DELIVERY_TIMEOUT + 5
                        elif time.monotonic() > self.deadline:
                            raise DriverError('Unconfirmed submission')
                    elif not self.warned and self.path.with_suffix('.waiting').exists():
                        self.warned = True
                        await self.emit('waiting', {})
                elif self.queue and not self.turn and not state['asks']:
                    await self._deliver()
                await asyncio.sleep(.12)
        except Exception as error:
            self.log(f'Claude terminal disconnected ({type(error).__name__})')
        finally:
            unsent = {client for client, _, _ in self.queue}
            withdrawn = self._cleanup()
            if withdrawn:
                unsent.add(withdrawn)
            self._withdraw(self.stop_path)
            with contextlib.suppress(Exception), plugin.update(self.root) as state:
                self._check(state)
                state.update(until=0, events=[])
                state.pop('submission', None)
            await self._requests({})
            await self.emit('exit', dict(unsent=unsent))

    async def close(self, force=False, wait=3):
        self.closing = True
        if self.watcher:
            await self.watcher

    def _withdraw(self, path):
        # A different channel may already have joined the same launcher
        # after /resume. Never cancel that generation's pending delivery.
        with contextlib.suppress(OSError, ValueError):
            with path.open('rb') as stream:
                request = json.loads(stream.read(plugin.LIMIT))
                if request.get('owner') == self.owner:
                    # The supervisor must win this same unlink before typing.
                    path.unlink()
                    return request.get('client')

    def _cleanup(self):
        withdrawn = self._withdraw(self.path)
        for path in [self.path.with_suffix('.waiting'), *self.images]:
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        self.images.clear()
        self.pending = None
        return withdrawn

    def _work(self, value):
        """What the hooks last reported. A terminal of an older version reports nothing."""
        if not isinstance(value, dict):
            return
        tasks, self.scheduled = reported_work(value)
        self.running, self.began = [(key, name) for key, name, _ in tasks], {key: since for key, _, since in tasks}
        self.window = value['window'] if isinstance(value.get('window'), int) else self.window
        if self.context:
            self.context = self.context[0], self.window

    def return_tasks(self):
        return [name for _, name in self.running]

    def work(self):
        return self.timed(self.running)

    async def limits(self):
        """Ask a second Claude process in the same container. It has no conversation and calls no model."""
        process = await asyncio.create_subprocess_exec(
            'docker', 'exec', '-i', self.container, 'claude', '-p', '--input-format', 'stream-json', '--output-format', 'stream-json',
            '--verbose', '--no-session-persistence', '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}', '--setting-sources', '',
            '--settings', '{"disableAllHooks":true}', stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, limit=LINE_LIMIT)
        try:
            async with asyncio.timeout(20):
                for key, request in (('start', dict(subtype='initialize', hooks=None)), ('usage', dict(subtype='get_usage', skip_behaviors=True))):
                    process.stdin.write((json.dumps(dict(type='control_request', request_id=key, request=request)) + '\n').encode())
                await process.stdin.drain()
                async for line in process.stdout:
                    value = json.loads(line)
                    response = value.get('response') if isinstance(value, dict) and value.get('type') == 'control_response' else None
                    if response and response.get('request_id') == 'usage':
                        return claude_limits((response.get('response') or {}).get('rate_limits'))
        except (ValueError, OSError, TimeoutError) as error:
            self.log(f'Cannot read the usage of the account ({type(error).__name__})')
        finally:
            # The end of the input ends the process inside the container, too.
            with contextlib.suppress(OSError, RuntimeError):
                process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()

    async def _ripe(self, asks):
        """The words that explain a request reach the file just after it. Give them a moment."""
        now = time.monotonic()
        self.asked_at = {key: self.asked_at.get(key, now) for key in asks}
        ripe = {key: ask for key, ask in asks.items() if key in self.asks or now - self.asked_at[key] >= .4}
        if ripe.keys() - self.asks.keys():
            await self._updates(await self._read())
        return ripe

    async def _read(self, wait=None):
        """What is new in the file. A slow disk delays these words. It never uses up the lease."""
        self.look_at = time.monotonic() + .5
        while True:
            earlier = self.reading
            self.reading = earlier or asyncio.ensure_future(asyncio.to_thread(self.read, self.page))
            done, _ = await asyncio.wait({self.reading}, timeout=max(0, self.patience - time.monotonic()) if wait is None else wait)
            if not done:
                return
            task, self.reading = self.reading, None
            page = self._result(task)
            if not earlier:
                return page
            await self._updates(page, 0)  # Only collect. A later look can have more.

    def _result(self, task):
        try:
            return task.result()
        except Exception as error:
            # Without these updates, the joined session still works.
            if not self.unread:
                self.log(f'Cannot read the open Claude conversation ({type(error).__name__})')
            self.unread = True

    async def _updates(self, page, until=float('inf')):
        """Post what Claude wrote between two steps. It is saved shortly after the next step began."""
        if page:
            self.page = dict(stamp=page['stamp'], offset=page['offset'])
            self.context = (page['tokens'] or (self.context or (0,))[0], self.window)
            rows = page['rows']
            if not page['appended']:
                # The first look, or a new file. Only the running turn can still miss something here.
                start = max((index for index, row in enumerate(rows) if row['role'] == 'user'), default=-1)
                rows = [row for row in rows[start+1:] if row['at'] >= self.since] if self.turn else []
            self.words.extend(row for row in rows if row.get('between') and row['id'] not in self.known)
            self.known.update(row['id'] for row in rows)
        # After a delay, the file can already have words of the next turn.
        while self.words and self.words[0]['at'] <= until:
            row = self.words.pop(0)
            await self.emit('text', dict(id=row['id'], text=row['text'], agent=None))

    async def _event(self, row):
        event = row['event']
        if event != 'PreToolUse':
            # They belong before the end of this turn. An older open terminal reports no time.
            await self._updates(await self._read(), row.get('at', float('inf')))
        if event == 'UserPromptSubmit':
            self.turn = row['turn']
            words = markup.unpaste(row['prompt'])
            mine = bool(self.pending and row.get('client') == self.pending)
            if mine:
                # A lost Enter must not let a later computer prompt
                # acknowledge an uncertain Discord submission.
                prompt = words.strip()
                for _ in self.images:
                    prompt = re.sub(r'^\[Image #\d+\]\s*', '', prompt, count=1)
                mine = prompt.split() == markup.unpaste(self.expected).split()
            if mine:
                self.client = self.pending
                self._cleanup()
            automatic = not mine and markup.automatic(words)
            if not automatic:
                # The report of a background task belongs to the prompt that started it.
                self.mine = mine
            await self.begin()
            await self.emit('prompt', dict(id=None, text='' if automatic else words, mine=mine, automatic=automatic))
        elif event == 'PreToolUse':
            await self.emit('step', dict(text=claude_step(row['tool'], row['input']), agent=None))
        elif event in ('Stop', 'StopFailure', 'Interrupt') and self.active:
            if row.get('text'):
                await self.emit('text', dict(id=None, text=row['text'], agent=None))
            status = dict(Stop='completed', StopFailure='failed', Interrupt='interrupted')[event]
            self.active, self.turn, self.told = False, None, False
            self.trailing = True  # The reply itself and its size are saved after this event.
            await self.emit('done', dict(status=status, joined=True, silent=not self.mine,
                                         clients={self.client} if self.client else set()))
            self.client = None

    async def _requests(self, asks):
        for key in set(self.asks) - asks.keys():
            self.asks.pop(key)
            await self.emit('ask-ended', dict(key=key))
        for key, ask in asks.items():
            if key not in self.asks and 'decision' not in ask and not plugin.secret(ask['input']):
                await self._asked(key, dict(subtype='can_use_tool', agent_id=ask['agent'],
                                            tool_name=ask['tool'], input=ask['input']))

    async def _reply(self, key, response):
        try:
            with plugin.update(self.root) as state:
                self._check(state)
                ask = state['asks'].get(key)
                if not ask or 'decision' in ask or ask['expires'] <= time.time():
                    raise DriverError('This request is no longer open')
                if ask['tool'] != 'AskUserQuestion':
                    response.pop('updatedInput', None)
                ask['decision'] = response
            # A terminal answer may revoke the request before the hook
            # picks up our decision. Do not claim success in that case.
            for _ in range(30):
                await asyncio.sleep(.1)
                state = plugin.read_state(self.root)
                if key in state.get('accepted', []):
                    return
                if key not in state.get('asks', {}):
                    raise DriverError('This request is no longer open')
            raise DriverError('The hook did not confirm the answer')
        finally:
            await self.emit('ask-ended', dict(key=key))

    keeps_files = True

    async def prompt(self, text, images=(), *, client=None, files=()):
        text = re.sub('\r\n?', '\n', text)
        kept = []
        if '\t' in text or len(json.dumps(text)) > LONGEST:  # Discord turns a long message into a file, so do the same.
            kept, text = [('message.txt', text)], ''
        elif terminal.command(text):
            raise RpcRefused('Commands and control characters cannot go into an open Claude terminal.')
        small = markup.with_files(text, [(name, re.sub('\r\n?', '\n', body)) for name, body in files])
        if files and not kept and len(json.dumps(small)) <= SHORT and not terminal.command(small):
            text = small
        else:
            # A terminal takes no long text and would change tabs. Claude reads the file instead.
            for name, body in [*kept, *files]:
                try:
                    path = await attachments.keep(self.container, name, body)
                except (OSError, asyncio.TimeoutError):
                    raise RpcRefused('CX could not save your file in the open session. Nothing was sent.') from None
                if not self.alive or self.closing:
                    raise RpcRefused('The session on the computer was closed. Your message was not sent.')
                size = f'{len(body)} characters, {body.count(chr(10)) + 1} lines'
                text += ('' if not text else '\n\n') + (
                    f'My message is long, so CX saved it as {path} ({size}). Read the whole file. It is my message to you.' if (name, body) in kept else
                    f'Attached file {json.dumps(name)}: CX saved it as {path} ({size}). Read it.')
        self.queue.append((client or str(uuid.uuid4()), text, images))
        if self.turn and not self.told:
            self.told = True
            await self.emit('later', {})

    async def picker(self, **target):
        await self.verify()
        refusal = 'CX cannot safely use the Claude picker here, so use /model on the computer.'
        if self.turn or self.pending or self.queue or self.asks:
            raise DriverError(refusal)
        state = plugin.read_state(self.root)
        self._check(state)
        if state['turn'] or state['asks'] or self.path.exists():
            raise DriverError(refusal)
        client, self.known_settings = str(uuid.uuid4()), None
        self._write(self.path, client=client, picker=target, levels=self.levels, text='', images=[])
        try:
            deadline = time.monotonic() + terminal.SETTLE + terminal.DELIVERY_TIMEOUT + 3  # It can first wait for typed text.
            while self.alive and time.monotonic() < deadline:
                await asyncio.sleep(.1)
                state = plugin.read_state(self.root)
                self._check(state)
                response = state.get('picker') or {}
                if response.get('client') == client:
                    if response.get('uncertain'):
                        break
                    if response.get('dismissed'):
                        raise DriverError('CX cancelled an unexpected Claude question, so nothing changed.')
                    if response.get('changed'):
                        raise DriverError('Settings changed. Reopen /model for the latest choices.')
                    if 'result' not in response:
                        raise DriverError(refusal)
                    result = response['result']
                    model, effort = result['model'], result['effort']
                    choices = {key: dict(label=key, resolved=claude_model(name),
                                         levels=result['levels'] if key == model else [])
                               for key, name in result['models'].items()}
                    check_choice(choices, model, effort)
                    if model != target.get('model', model) or effort != target.get('effort', effort):
                        break
                    self.switch_warning = result.get('switch_warning', False)
                    self.displayed_models, self.selected, self.level = result['models'], model, effort
                    self.levels[model] = result['levels']
                    self.known_settings = choices, model, effort
                    return self.known_settings
            if self._withdraw(self.path) == client or not target:
                raise DriverError(refusal)
            raise DriverError('Claude did not confirm the change, so check /model on the computer.')
        finally:
            self._withdraw(self.path)

    async def model_settings(self):
        return await self.picker()

    async def change_model(self, choices, model, effort):
        check_choice(choices, model, effort)
        target = dict(model=model) if effort is None else dict(effort=effort)
        return await self.picker(current=self.selected, level=self.level, models=self.displayed_models, **target)

    def _write(self, path, **request):
        save(path, dict(request, session=self.identity, generation=self.generation,
                        owner=self.owner, started=self.launch, account=self.account))

    async def _deliver(self):
        await self.verify()
        self._check(plugin.read_state(self.root))
        self.pending, text, images = self.queue.popleft()
        self.expected = text.strip()
        for kind, data in images:
            with tempfile.NamedTemporaryFile(dir=self.root, suffix='.' + kind.split('/')[1], delete=False) as image:
                self.images.append(Path(image.name))
                image.write(base64.b64decode(data, validate=True))
        self.warned, self.deadline = False, None
        self.path.with_suffix('.waiting').unlink(missing_ok=True)
        self._write(self.path, client=self.pending, text=text, images=[path.name for path in self.images])

    async def interrupt(self):
        if self.turn:
            self._write(self.stop_path, stop=self.turn)
            try:
                for _ in range(20):
                    await asyncio.sleep(.1)
                    if not self.stop_path.exists():
                        return
                raise DriverError('Stop was not confirmed')
            finally:
                self._withdraw(self.stop_path)
