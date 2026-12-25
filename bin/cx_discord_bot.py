"""The CX Discord bot: a session menu and one channel per open conversation.

Only one Discord user in one server is served. Everything else is ignored.
A prompt is written to disk before the assistant sees it. After a crash the bot
reports an unknown outcome and never sends the prompt again.
"""
import asyncio
import base64
import collections
import contextlib
import json
import os
import re
import secrets
import signal
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import cx_discord_text as text
from cx_conversation import Busy, ConversationFile, DRIVERS, DriverError, end_container, launches, match_launch, redact, shorten
from cx_discord_net import DiscordError, Fatal, RateLimited, Uncertain
from cx_workflows import displayed_claims

EPHEMERAL, SILENT, NO_PREVIEW = 1 << 6, 1 << 12, 1 << 2
CATEGORY, MENU = 'CX', 'menu'
EXPIRY = 7 * 86400
SLOTS = 48                 # 50 channels per category, minus the menu and one spare
IDLE_CLOSE = 600
OFFLINE_LIMIT = 900        # Older messages need a confirmation after downtime
PAGE = 10
BLUE, GREEN, AMBER, RED, GREY = 0x5865F2, 0x3BA55D, 0xFAA61A, 0xED4245, 0x747F8D
MARK = dict(working='🟢', asking='🟡', open='🔵', closed='⚪', archived='📦')
DISCORD_EPOCH = 1420070400000
IMAGES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}
AGENTS = dict(codex='Codex', claude='Claude')


def sent_at(snowflake):
    return ((int(snowflake) >> 22) + DISCORD_EPOCH) / 1000


def button(label, identity, style=2, emoji=None, disabled=False):
    value = dict(type=2, style=style, label=text.plain(label, 80), custom_id=identity, disabled=disabled)
    if emoji:
        value['emoji'] = dict(name=emoji)
    return value


def row(*items):
    return dict(type=1, components=list(items))


def select(identity, placeholder, options, many=False):
    return row(dict(type=3, custom_id=identity, placeholder=placeholder[:150], min_values=1,
                    max_values=len(options) if many else 1, options=options))


def option(label, value, description='', emoji=None):
    item = dict(label=text.plain(label, 100) or '–', value=value[:100])
    if description:
        item['description'] = text.plain(description, 100)
    if emoji:
        item['emoji'] = dict(name=emoji)
    return item


def modal(identity, title, fields):
    return dict(type=9, data=dict(custom_id=identity, title=text.plain(title, 45), components=[
        row(dict(type=4, custom_id=name, label=text.plain(label, 45), style=2 if long else 1, required=required,
                 max_length=limit, **({'value': value[:limit]} if value else {}), **({'placeholder': hint[:100]} if hint else {})))
        for name, label, long, required, limit, value, hint in fields]))


def workflow_words(item):
    """What a workflow does now, in words that need no knowledge of its states."""
    state, worker = item['state'], item.get('worker')
    fixed = dict(completed='Finished', cancelled='Cancelled', failed='Failed', paused='Paused',
                 blocked='Stopped. It needs your decision', stale='No news from this workflow. Check it on your computer')
    fixed['waiting-for-user'] = 'It needs your decision'
    fixed['needs-recovery'] = 'Interrupted. Check it on your computer before you continue'
    if state in fixed:
        return fixed[state]
    if state == 'waiting':
        return 'Waiting for checks or reviews on GitHub'
    return dict(implementer='Writing the change', reviewer='Reviewing the change',
                coordinator='Checking the result' if item.get('phase') == 'review' else 'Planning').get(worker, 'Preparing the next step')


class Store:
    """Private files: config from the computer, state and audit log from the bot."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid() or self.root.stat().st_mode & 0o077:
            raise ValueError(f'Expected a private directory: {self.root}')
        self.state = self.load('state.json')
        self.state.setdefault('channels', {})
        self.state.setdefault('threads', {})
        self.state.setdefault('workflows', {})

    def load(self, name):
        try:
            value = json.loads((self.root / name).read_text())
        except FileNotFoundError:
            return {}
        if not isinstance(value, dict):
            raise ValueError(f'Invalid file: {self.root / name}')
        return value

    def write(self, name, value):
        temporary = self.root / f'.{name}.{os.getpid()}'
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as target:
            json.dump(value, target, ensure_ascii=False, indent=1)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, self.root / name)

    def save(self):
        self.write('state.json', self.state)

    def audit(self, action, user, **details):
        file = self.root / 'audit.jsonl'
        with contextlib.suppress(FileNotFoundError):
            if file.stat().st_size > 5 * 1024 * 1024:
                os.replace(file, self.root / 'audit.1.jsonl')
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a') as target:
            target.write(json.dumps(dict(at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), action=action,
                                         user=str(user), **details), ensure_ascii=False) + '\n')


class Interaction:
    def __init__(self, bot, data):
        self.bot, self.data = bot, data
        self.id, self.token = data['id'], data['token']
        self.channel = str(data.get('channel_id') or '')
        self.user = str((data.get('member') or {}).get('user', {}).get('id') or (data.get('user') or {}).get('id') or '')
        self.payload = data.get('data') or {}
        self.deferred = False

    async def respond(self, kind, data=None):
        body = dict(type=kind)
        if data is not None:
            body['data'] = data
        try:
            await self.bot.rest.request('POST', f'/interactions/{self.id}/{self.token}/callback', body, auth=False, max_wait=2)
        except (DiscordError, Uncertain, RateLimited) as error:
            self.bot.log(f'could not answer an interaction ({error})')

    async def defer(self):
        """Show a private loading message for work that can take longer than 3 seconds."""
        self.deferred = True
        await self.respond(5, dict(flags=EPHEMERAL))

    async def acknowledge(self):
        await self.respond(6)

    async def reply(self, content='', components=(), embeds=()):
        data = dict(content=content[:2000], components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[]))
        if self.deferred:
            with contextlib.suppress(DiscordError):
                await self.bot.rest.request('PATCH', f'/webhooks/{self.bot.application}/{self.token}/messages/@original', data, auth=False)
        else:
            await self.respond(4, dict(data, flags=EPHEMERAL))

    async def update(self, content='', components=(), embeds=()):
        await self.respond(7, dict(content=content[:2000], components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[])))

    def values(self):
        return self.payload.get('values') or []

    def field(self, name):
        for line in self.payload.get('components') or []:
            for item in line.get('components') or []:
                if item.get('custom_id') == name:
                    return (item.get('value') or '').strip()
        return ''

    def options(self):
        def walk(items):
            for item in items or []:
                if item.get('type') in (1, 2):
                    yield from walk(item.get('options'))
                else:
                    yield item['name'], item.get('value')
        return dict(walk(self.payload.get('options')))


class Talk:
    """One open conversation channel."""

    def __init__(self, bot, channel):
        self.bot, self.channel = bot, channel
        self.driver = self.lock = None
        self.inputs, self.events = asyncio.Queue(), asyncio.Queue()
        self.started = None
        self.steps, self.turn = [], secrets.token_hex(4)
        self.status_shown = ''
        self.status_at = 0.0
        self.held = None
        self.spoke = False
        self.opening = asyncio.Lock()
        self.threads = {}
        self.typing = 0.0
        self.failed = -60.0
        self.gone = False
        self.tasks = [asyncio.create_task(self._inputs()), asyncio.create_task(self._events())]

    @property
    def record(self):
        return self.bot.store.state['channels'][self.channel]

    @property
    def busy(self):
        return bool(self.driver and self.driver.busy) or self.opening.locked()

    def state(self):
        if self.driver and self.driver.asks:
            return 'asking'
        return 'working' if self.busy else 'open'

    # Opening and closing

    async def ensure(self):
        async with self.opening:
            if self.gone:
                raise DriverError('The channel is closed')
            if self.driver and self.driver.alive and not self.driver.closing:
                return
            if self.driver:  # It died, and its exit is not handled yet.
                self.driver = None
                self._unlock()
            record = self.record
            known = record.get('id')
            driver = DRIVERS[record['agent']](self.bot.cx, record['project'], record['account'], self._emit,
                                              identity=known, environment=self.bot.environment, log=self.bot.log)
            if driver.identity:  # Claude also knows the ID of a new conversation.
                self._lock(driver.identity)
            try:
                await driver.start()
                if not self.lock:
                    self._lock(driver.identity)
            except BaseException:
                await driver.close(force=True)
                self._unlock()
                raise
            self.driver = driver
            record.update(id=driver.identity, process=dict(pid=driver.process.pid, at=int(driver.started)))
            self.bot.store.save()

    def _lock(self, identity):
        record = self.record
        lock = ConversationFile(self.bot.data_home, record['agent'], identity)
        lock.acquire('discord', record['project'], record['account'])
        self.lock = lock

    def _unlock(self):
        if self.lock:
            self.lock.release()
            self.lock = None

    async def close(self, force=False):
        async with self.opening:
            driver, self.driver = self.driver, None
            if driver:
                await driver.close(force=force)
                if self.channel in self.bot.store.state['channels']:
                    self.record.pop('process', None)
                    self.bot.store.save()
            self._unlock()

    async def shutdown(self):
        """Stop taking work first. Otherwise a waiting message could start an assistant again."""
        self.gone = True
        inputs, events = self.tasks
        if inputs is not asyncio.current_task():
            inputs.cancel()
            self.inputs.put_nowait(None)  # Python 3.11 can lose a cancellation. This ends the loop too.
            await asyncio.wait([inputs], timeout=60)
        await self.close(force=True)
        if events is not asyncio.current_task():
            events.cancel()
            self.events.put_nowait((None, None))

    # Messages from the owner

    async def _inputs(self):
        while True:
            work = await self.inputs.get()
            if work is None or self.gone:
                return
            try:
                await work()
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.bot.fail(error)
            except Exception as error:  # One bad message must not end the channel.
                self.bot.log(f'conversation error: {type(error).__name__}: {error}')
                with contextlib.suppress(Exception):
                    await self.say(f'⚠️ {text.plain(redact(str(error), self.bot.secrets), 500) or type(error).__name__}')

    async def prompt(self, message, content, images):
        record = self.record
        ask = self.bot.open_question(self.channel)
        if ask and content and not images:
            await self.bot.answer_with_text(ask, content)
            return
        record.update(inflight=dict(message=message, at=time.time()), used=time.time())
        record.pop('waiting', None)
        self.bot.store.save()
        await self.type()
        try:
            await self.ensure()
        except Busy as busy:
            record.pop('inflight', None)
            record['waiting'] = dict(content=content, message=message)
            self.bot.store.save()
            if busy.record.get('holder') == 'discord':
                await self.say('⚠️ Another copy of the bot has this conversation open.')
                return
            await self.say('💻 **This conversation is open on your computer.**\nTake over to continue here. That ends the session on the '
                           'computer: work in progress stops, and text that was not sent is lost.',
                           [row(button('Take over', 'takeover:' + self.channel, 1), button('Leave it', 'leave:' + self.channel))])
            return
        except (DriverError, OSError) as error:
            record.pop('inflight', None)
            self.bot.store.save()
            await self.say('⚠️ **The assistant could not start.** Your message was not sent.\n' + text.escape(redact(str(error), self.bot.secrets))[:900])
            return
        try:
            await self.driver.prompt(content, images)
        except (DriverError, ConnectionError, asyncio.TimeoutError) as error:
            await self.say('⚠️ The assistant did not accept your message while it works.\n' + text.escape(redact(str(error), self.bot.secrets))[:900])

    async def stop(self):
        if self.driver and self.driver.busy:
            await self.driver.interrupt()
            return True
        return False

    # Output from the assistant

    async def _emit(self, kind, data):
        self.events.put_nowait((kind, data))

    async def _events(self):
        while True:
            try:
                timeout = None
                if self.held:
                    timeout = max(0.05, self.held[1] - time.monotonic())
                elif self.started:
                    timeout = 2
                kind, data = await asyncio.wait_for(self.events.get(), timeout)
            except asyncio.TimeoutError:
                kind, data = 'tick', {}
            if kind is None:
                return
            try:
                await self._event(kind, data)
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.bot.fail(error)
            except Exception as error:
                self.bot.log(f'could not post to Discord: {type(error).__name__}: {error}')

    async def _event(self, kind, data):
        if kind == 'tick':
            if self.held and time.monotonic() >= self.held[1]:
                await self._flush(silent=True)
            await self._status()
        elif kind == 'working':
            self.started, self.steps, self.turn = time.time(), [], secrets.token_hex(4)
            self.spoke, self.failed = False, -60.0
            await self.type()
            await self._status(fresh=True)
        elif kind == 'step':
            if data.get('agent'):
                await self.bot.agent_step(self, data['agent'], data['text'])
            else:
                await self._flush(silent=True)
                self.steps.append((time.time(), data['text']))
                await self._status()
        elif kind == 'text':
            if data.get('agent'):
                await self.bot.agent_text(self, data['agent'], data['text'])
            else:
                await self._flush(silent=True)
                # Wait briefly: the last block of a turn may notify, others not.
                self.held = (data['text'], time.monotonic() + 2)
        elif kind == 'agent':
            await self.bot.agent_state(self, data)
        elif kind == 'ask':
            await self._flush(silent=True)
            await self.bot.show_ask(self, data)
            await self._status(force=True)
        elif kind == 'ask-ended':
            await self.bot.end_ask(self.channel, data['key'])
        elif kind == 'done':
            await self._done(data)
        elif kind == 'exit':
            if data.get('error') and not (self.driver and self.driver.closing):
                self.bot.log('assistant ended: ' + redact(data['error'], self.bot.secrets))
                if time.monotonic() - self.failed > 5:
                    await self.say('⚠️ The assistant ended. If you just sent a message, it may not have been read. Your next message starts it again.')
            for thread in list(self.threads):
                await self.bot.agent_state(self, dict(agent=thread, name='', state='ended'))
            if self.driver and not self.driver.alive:
                self.driver = None
                self._unlock()
        self.bot.menu_changed()

    async def _done(self, data):
        elapsed = time.time() - (self.started or time.time())
        self.bot.workflows_due.set()  # The assistant may have started one.
        await self._flush(silent=False)
        record = self.record
        record.pop('inflight', None)
        record['used'] = time.time()
        self.bot.store.save()
        if data['status'] == 'failed':
            self.failed = time.monotonic()
            await self.say('❌ **The assistant stopped with an error.**\n' + text.escape(redact(data.get('error') or 'No details were given.', self.bot.secrets))[:1200])
        elif not self.spoke and elapsed > 5 and data['status'] == 'completed':
            await self.say('✅ Finished.')
        await self._status(final=data['status'], elapsed=elapsed)
        self.started = None
        if record.get('title') and record.get('untitled') and record.get('id'):
            await self.bot.sync_title(self.channel)
        if not any(self.bot.channel_of(item) == self.channel for item in self.bot.rows):
            self.bot.spawn(self.bot.refresh())  # Now the new conversation has a place in the menu.

    async def _flush(self, silent):
        if not self.held:
            return
        content, self.held = self.held[0], None
        parts, files = text.messages(redact(content, self.bot.secrets))
        for index, part in enumerate(parts or ['📎']):
            last = index == len(parts or ['📎']) - 1
            await self.bot.post(self.channel, part, files=files[:10] if last else None, silent=silent or not last)
        if not silent:
            self.spoke = True

    async def say(self, content, components=(), silent=False):
        return await self.bot.post(self.channel, content, components=components, silent=silent)

    async def type(self):
        if time.monotonic() - self.typing > 8:
            self.typing = time.monotonic()
            with contextlib.suppress(DiscordError, Uncertain, RateLimited, ConnectionError):
                await self.bot.rest.request('POST', f'/channels/{self.channel}/typing', max_wait=1)

    async def _status(self, fresh=False, final=None, elapsed=0, force=False):
        """One message per turn that shows what happens now."""
        record = self.record
        if final:
            if not record.get('status'):
                return
            quick = elapsed < 20 and not self.steps and final == 'completed'
            message = record.pop('status')
            self.bot.store.save()
            if quick:
                with contextlib.suppress(DiscordError):
                    await self.bot.rest.request('DELETE', f'/channels/{self.channel}/messages/{message}')
                return
            words = dict(completed='✅ Done', interrupted='⏹️ Stopped', failed='❌ Failed')[final]
            count = f' · {len(self.steps)} step' + ('s' if len(self.steps) != 1 else '') if self.steps else ''
            self.bot.remember_steps(self.turn, self.steps)
            await self.bot.edit(self.channel, message, f'{words} after {text.duration(elapsed)}{count}',
                                [row(button('Details', 'details:' + self.turn))] if self.steps else [])
            return
        if not self.started:
            return
        now = time.time()
        step = self.steps[-1][1] if self.steps else ''
        waiting = bool(self.driver and self.driver.asks)
        content = ('🟡 Waiting for your answer' if waiting else '⏳ Working') + ' · ' + text.duration(now - self.started)
        if step and not waiting:
            content += '\n> ' + text.escape(redact(step, self.bot.secrets))
        controls = [row(button('Stop', 'stop:' + self.channel, 4), *([button('Details', 'details:' + self.turn)] if self.steps else []))]
        self.bot.remember_steps(self.turn, self.steps)
        if fresh or not record.get('status'):
            if record.get('status') and not fresh:
                return
            if record.get('status'):
                await self.bot.edit(self.channel, record.pop('status'), '✅ Done', [])
            posted = await self.bot.post(self.channel, content, components=controls, silent=True)
            if posted:
                record['status'] = posted['id']
                self.bot.store.save()
            self.status_shown, self.status_at = step, time.monotonic()
            return
        # Quick for the first steps, slower for long work, to stay below the limits.
        pause = 3 if now - self.started < 60 else 10
        if not force and time.monotonic() - self.status_at < (pause if step != self.status_shown else 15):
            return
        self.status_shown, self.status_at = step, time.monotonic()
        await self.bot.edit(self.channel, record['status'], content, controls)
        await self.type()


class Bot:
    def __init__(self, cx, data_home, rest, config, store, *, known_secrets=(), environment=None, log=print, cdn=None):
        self.cx, self.data_home, self.rest = str(cx), Path(data_home), rest
        self.application, self.guild, self.owner = str(config['application']), str(config['guild']), str(config['owner'])
        self.config, self.store, self.log = config, store, log
        self.environment = dict(os.environ if environment is None else environment)
        self.secrets = tuple(known_secrets)
        self.cdn = cdn
        self.user = None
        self.talks, self.cards, self.rows = {}, {}, []
        self.details = collections.OrderedDict()
        self.view = dict(page=0, archived=False, query='')
        self.history_lock, self.setup_lock = asyncio.Lock(), asyncio.Lock()
        self.jobs = set()
        self.ready = asyncio.Event()
        self.failure = None
        self.failed = asyncio.Event()
        self.menu_due = asyncio.Event()
        self.workflows_due = asyncio.Event()
        self.origins = {}
        self.menu_shown = None
        self.listed = 0.0
        self.renames = {}
        self.hidden = 0
        self.accounts = []

    # Small helpers

    def fail(self, error):
        self.failure = self.failure or error
        self.failed.set()

    def spawn(self, work):
        async def guard():
            try:
                await work
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.fail(error)
            except Exception as error:
                self.log(f'background error: {type(error).__name__}: {redact(str(error), self.secrets)}')
        job = asyncio.create_task(guard())
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)
        return job

    async def post(self, channel, content, *, components=(), embeds=(), files=None, silent=False):
        body = dict(content=content, components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[]),
                    flags=NO_PREVIEW | (SILENT if silent else 0), nonce=secrets.token_hex(12), enforce_nonce=True)
        if embeds:
            body['flags'] &= ~NO_PREVIEW
        return await self.rest.request('POST', f'/channels/{channel}/messages', body, files=files)

    async def edit(self, channel, message, content='', components=(), embeds=()):
        try:
            return await self.rest.request('PATCH', f'/channels/{channel}/messages/{message}', dict(
                content=content, components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[])))
        except DiscordError as error:
            if error.status != 404:
                raise
        return None

    def remember_steps(self, turn, steps):
        self.details[turn] = steps
        self.details.move_to_end(turn)
        while len(self.details) > 100:
            self.details.popitem(last=False)

    def menu_changed(self):
        self.menu_due.set()

    def projects(self):
        return self.config.get('projects') or []

    def project_name(self, path):
        return next((item['name'] for item in self.projects() if item['path'] == path), Path(path).name if path else '')

    # Commands on this computer

    async def run(self, *arguments, stdin=None, timeout=120):
        environment = {key: value for key, value in self.environment.items() if not key.startswith('CX_SESSION_')}
        process = await asyncio.create_subprocess_exec(
            self.cx, *arguments, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=environment, start_new_session=True)
        try:
            output, errors = await asyncio.wait_for(process.communicate(stdin), timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            raise DriverError('CX did not answer in time. The outcome is unknown') from None
        return process.returncode, output.decode('utf-8', 'replace'), errors.decode('utf-8', 'replace')

    async def history(self, op, **values):
        async with self.history_lock:
            code, output, errors = await self.run('sessions', 'menu-backend', stdin=(json.dumps(dict(values, op=op)) + '\n').encode())
        try:
            answer = json.loads(output)
        except ValueError:
            answer = dict(error=shorten(errors.strip().split('\n')[-1].removeprefix('cx: ') or 'The history is not available', 300))
        if code or answer.get('error'):
            raise DriverError(answer.get('error') or 'The history is not available')
        return answer

    async def load_accounts(self):
        code, output, _ = await self.run('accounts', 'list', timeout=30)
        if not code:
            self.accounts = [tuple(line.split('\t')[:2]) for line in output.splitlines() if line.count('\t') >= 2]

    async def refresh(self):
        """Read the native history and match it with projects and channels."""
        try:
            found = (await self.history('list'))['rows']
        except DriverError as error:
            if 'No managed session history' not in str(error):
                raise
            found = []
        owned = displayed_claims(self.data_home, [(item['agent'], item['id']) for item in found])
        paths = {item['path'] for item in self.projects()}
        rows, hidden, ran = [], 0, launches(self.data_home / 'conversations')
        for item in found:
            if (item['agent'], item['id']) in owned:
                continue
            file = ConversationFile(self.data_home, item['agent'], item['id'])
            record = file.read()
            if not record and item.get('created'):
                launch = match_launch(ran, item['agent'], item['created'])
                if launch:
                    file.note(launch['project'], launch['account'], dict(pid=launch['pid'], started=launch['started']))
                    record = file.read()
            path = record.get('project')
            if path not in paths and not (path is None and self.config.get('unknown')):
                hidden += 1
                continue
            titled = not item['name'].startswith('Untitled Session [')
            if not titled:  # An ID means nothing on a phone. The start time does.
                item = dict(item, name=time.strftime('Untitled · %b %d, %H:%M', time.localtime(item.get('created') or item['updated'])))
            rows.append(dict(item, titled=titled, path=path, account=record.get('account')))
        self.rows, self.hidden, self.listed = rows, hidden, time.time()
        for channel, record in list(self.store.state['channels'].items()):
            current = next((item for item in rows if item['agent'] == record['agent'] and item['id'] == record.get('id')), None)
            if not current:
                continue
            title = current['name']
            if title != record.get('title') and current['titled'] and not record.get('untitled'):
                record['title'] = title
                self.store.save()
                self.spawn(self.label(channel))
            talk = self.talks.get(channel)
            if not (talk and talk.driver) and current['updated'] > record.get('used', 0) + 5:
                self.spawn(self.catch_up(channel, current['updated']))
        self.menu_changed()

    # Server setup

    async def prepare(self):
        """Find or create the category and the menu. Never touch other channels."""
        async with self.setup_lock:
            state = self.store.state
            channels = {item['id']: item for item in await self.rest.request('GET', f'/guilds/{self.guild}/channels')}
            private = [dict(id=self.guild, type=0, allow='0', deny=str(1 << 10)),
                       dict(id=self.owner, type=1, allow=str(1 << 10 | 1 << 11 | 1 << 16 | 1 << 38), deny='0'),
                       dict(id=self.user, type=1, allow=str(1 << 4 | 1 << 10 | 1 << 11 | 1 << 14 | 1 << 15 | 1 << 16 | 1 << 34 | 1 << 35 | 1 << 38), deny='0')]
            if state.get('category') not in channels:
                mine = next((item for item in channels.values() if item['type'] == 4 and item['name'] == CATEGORY), None)
                if not mine:
                    mine = await self.create_channel(dict(name=CATEGORY, type=4, permission_overwrites=private))
                state['category'] = mine['id']
                self.store.save()
            if state.get('menu') not in channels:
                mine = next((item for item in channels.values() if item.get('parent_id') == state['category'] and item['name'] == MENU), None)
                if not mine:
                    mine = await self.create_channel(dict(name=MENU, type=0, parent_id=state['category'], position=0,
                                                          topic='Your CX conversations. Pick one to open it, or start a new one.'))
                state.update(menu=mine['id'], menu_message=None)
                self.store.save()
            for channel in list(state['channels']):
                if channel not in channels:
                    await self.forget(channel)
                elif channel not in self.talks:
                    self.talks[channel] = Talk(self, channel)
            self.menu_changed()

    async def create_channel(self, body):
        """A lost reply must not leave two channels: look for the result first."""
        try:
            return await self.rest.request('POST', f'/guilds/{self.guild}/channels', body)
        except Uncertain:
            await asyncio.sleep(2)
            known = set(self.store.state['channels'])
            for item in await self.rest.request('GET', f'/guilds/{self.guild}/channels'):
                if (item['name'], item['type'], item.get('parent_id')) == (body['name'], body['type'], body.get('parent_id')) and item['id'] not in known:
                    return item
            raise

    async def register_commands(self):
        words = dict(type=3)
        commands = [
            dict(name='new', description='Start a conversation'),
            dict(name='open', description='Open a conversation in its own channel',
                 options=[dict(words, name='conversation', description='Search by title or project', required=True, autocomplete=True)]),
            dict(name='rename', description='Rename this conversation', options=[dict(words, name='title', description='The new title', required=True, max_length=200)]),
            dict(name='stop', description='Stop what the assistant is doing in this channel'),
            dict(name='close', description='Remove this channel. The conversation stays in the menu'),
            dict(name='archive', description='Archive this conversation and remove its channel'),
            dict(name='pin', description='Keep this channel, or let it expire after a week again'),
            dict(name='history', description='Show earlier messages of this conversation'),
            dict(name='workflow', description='Work on a GitHub issue with cx-workflow',
                 options=[dict(type=4, name='issue', description='The issue number', required=True, min_value=1)]),
            dict(name='status', description='Show what CX is doing'),
            dict(name='refresh', description='Refresh the menu'),
        ]
        await self.rest.request('PUT', f'/applications/{self.application}/guilds/{self.guild}/commands',
                                [dict(command, type=1, default_member_permissions='0') for command in commands])

    # Gateway events

    async def event(self, name, data):
        if name == 'READY':
            self.user = str(data['user']['id'])
            self.spawn(self.started())
        elif name == 'MESSAGE_CREATE':
            self.message(data)
        elif name == 'INTERACTION_CREATE':
            self.spawn(self.interaction(Interaction(self, data)))
        elif name == 'CHANNEL_UPDATE' and str(data.get('guild_id')) == self.guild:
            self.renamed(str(data['id']), data.get('name') or '')
        elif name == 'CHANNEL_DELETE' and str(data.get('guild_id')) == self.guild:
            identity = str(data['id'])
            if identity in self.store.state['channels']:
                self.store.audit('channel-deleted', self.owner, channel=identity)
                self.spawn(self.forget(identity))
            elif identity in (self.store.state.get('category'), self.store.state.get('menu')) and self.ready.is_set():
                self.spawn(self.prepare())
        elif name == 'MESSAGE_DELETE' and str(data.get('id')) == self.store.state.get('menu_message'):
            self.store.state['menu_message'] = None
            self.menu_shown = None
            self.menu_changed()

    async def started(self):
        await self.prepare()
        if not self.ready.is_set():
            await self.register_commands()
            await self.load_accounts()
            await self.recover()
        await self.missed()
        self.ready.set()
        await self.refresh()

    async def recover(self):
        """Close what a previous run left open. Never repeat a prompt."""
        for channel, record in list(self.store.state['channels'].items()):
            status, inflight, process = (record.pop(name, None) for name in ('status', 'inflight', 'process'))
            if status or inflight or process:
                self.store.save()
            if process and await asyncio.to_thread(end_container, process['pid'], process['at'], 3):
                self.log('ended an assistant that a previous run left behind')
            if status:
                await self.edit(channel, status, '⚠️ Interrupted by a restart of the bot', [])
            if inflight:
                await self.post(channel, '⚠️ **CX restarted while it worked on your last message.** The outcome is unknown, so I did not send it again.')
                if record.get('id'):
                    self.spawn(self.catch_up(channel, time.time(), since=inflight['at'], assistant_only=True))

    async def missed(self):
        """After a new gateway session, read what arrived in the meantime."""
        for channel, record in list(self.store.state['channels'].items()):
            last = record.get('last')
            if not last:
                continue
            try:
                found = await self.rest.request('GET', f'/channels/{channel}/messages', query=dict(after=last, limit=100))
            except DiscordError as error:
                if error.status == 404:
                    await self.forget(channel)
                continue
            for item in sorted(found or [], key=lambda message: int(message['id'])):
                self.message(dict(item, guild_id=self.guild))

    def message(self, data):
        author = data.get('author') or {}
        channel, identity = str(data.get('channel_id')), str(data['id'])
        if (str(data.get('guild_id')) != self.guild or str(author.get('id')) != self.owner or author.get('bot')
                or data.get('webhook_id') or data.get('type', 0) not in (0, 19)):
            return
        record = self.store.state['channels'].get(channel)
        if record is None or int(identity) <= int(record.get('last') or 0):
            return
        # From here on a replay of the same event is recognized.
        record['last'] = identity
        self.store.save()
        talk = self.talks.get(channel) or self.talks.setdefault(channel, Talk(self, channel))
        talk.inputs.put_nowait(lambda: self.receive(talk, data))

    async def receive(self, talk, data):
        identity = str(data['id'])
        content, images, problems = await self.attachments(data)
        if problems:
            await talk.say('⚠️ ' + '\n'.join(problems))
        if not content and not images:
            return
        self.store.audit('prompt', self.owner, channel=talk.channel, message=identity, characters=len(content), images=len(images))
        if time.time() - sent_at(identity) > OFFLINE_LIMIT:
            talk.record['waiting'] = dict(content=content, message=identity)
            self.store.save()
            await talk.say('🕒 You sent this while CX was offline:\n> ' + text.escape(text.plain(content, 300)) + '\nShould I run it now?',
                           [row(button('Run it', 'run:' + talk.channel, 1), button('Ignore', 'leave:' + talk.channel))])
            return
        await talk.prompt(identity, content, images)

    async def attachments(self, data):
        content, images, problems = (data.get('content') or '').strip(), [], []
        for item in (data.get('attachments') or [])[:10]:
            name, size, kind = str(item.get('filename') or 'file'), int(item.get('size') or 0), str(item.get('content_type') or '').split(';')[0]
            shown = text.escape(text.plain(name, 80))
            if kind in IMAGES and size <= 5 * 1024 * 1024 and len(images) < 4:
                images.append((kind, base64.b64encode(await self.download(item['url'], 5 * 1024 * 1024)).decode()))
                continue
            if size > 512 * 1024:
                problems.append(f'{shown} is too large. I can read images up to 5 MB and text files up to 512 KB.')
                continue
            raw = await self.download(item['url'], 512 * 1024)
            try:
                body = raw.decode('utf-8')
                if '\0' in body:
                    raise ValueError
            except ValueError:
                problems.append(f'I can only read images and text files, so I skipped {shown}.')
                continue
            if name == 'message.txt' and not content:  # Discord turns a long message into this file.
                content = body.strip()
            else:
                fence = '`' * max(3, *(len(run) + 1 for run in re.findall('`+', body)), 3)
                content += f'\n\nAttached file {json.dumps(name)}:\n{fence}\n{body}\n{fence}'
        return content.strip(), images, problems

    async def download(self, address, limit):
        parts = urlsplit(address)
        if not (parts.scheme == 'https' and parts.hostname in ('cdn.discordapp.com', 'media.discordapp.net')) and not (
                self.cdn and address.startswith(self.cdn)):
            raise DriverError('The attachment has an unexpected address')

        def read():
            with urllib.request.urlopen(urllib.request.Request(address, headers={'User-Agent': self.rest.agent}), timeout=30) as reply:
                data = reply.read(limit + 1)
            if len(data) > limit:
                raise DriverError('The attachment is too large')
            return data

        try:
            return await asyncio.to_thread(read)
        except OSError:
            raise DriverError('The attachment could not be downloaded') from None

    # Channels

    async def open_channel(self, agent, project, account, *, identity=None, title='', since=None):
        """Return the channel for a conversation, and create it when needed."""
        channels = self.store.state['channels']
        if identity:
            existing = next((channel for channel, record in channels.items() if record['agent'] == agent and record.get('id') == identity), None)
            if existing:
                return existing, False
        await self.make_room()
        name = text.slug(title) if title else f'{text.slug(self.project_name(project))[:60]}-{(identity or secrets.token_hex(4))[:4]}'
        created = await self.create_channel(dict(name=name, type=0, parent_id=self.store.state['category'], topic=self.topic(agent, project, account, title)))
        channel = created['id']
        channels[channel] = dict(agent=agent, id=identity, project=project, account=account, title=title, name=created['name'],
                                 used=time.time(), last=channel, untitled=not identity)
        self.store.save()
        self.talks[channel] = Talk(self, channel)
        self.menu_changed()
        return channel, True

    def topic(self, agent, project, account, title):
        return text.plain(' · '.join(part for part in (title or 'Untitled', self.project_name(project), f'{AGENTS[agent]} ({account})') if part), 1000)

    async def make_room(self):
        channels = self.store.state['channels']
        while len(channels) >= SLOTS:
            idle = sorted((record.get('used', 0), channel) for channel, record in channels.items()
                          if not record.get('pinned') and not (self.talks.get(channel) and self.talks[channel].busy))
            if not idle:
                raise DriverError('All channels are in use. Close or unpin one first')
            await self.remove_channel(idle[0][1])

    async def remove_channel(self, channel):
        """Take a conversation out of Discord. It stays in CX."""
        talk = self.talks.get(channel)
        if talk:
            await talk.close(force=True)
        with contextlib.suppress(DiscordError):
            await self.rest.request('DELETE', f'/channels/{channel}')
        await self.forget(channel)

    async def forget(self, channel):
        talk = self.talks.pop(channel, None)
        record = self.store.state['channels'].pop(channel, None)
        if record is not None:
            self.store.save()
        for token in [token for token, card in self.cards.items() if card['channel'] == channel]:
            self.cards.pop(token)
        if talk:
            await talk.shutdown()
        self.menu_changed()

    async def revive(self, item, project, account):
        channel, created = await self.open_channel(item['agent'], project, account, identity=item['id'],
                                                   title=item['name'] if item['titled'] else '')
        if created:
            await self.show_history(channel, 0)
        return channel

    async def show_history(self, channel, skip, limit=20):
        record = self.store.state['channels'][channel]
        found = await self.history('messages', agent=record['agent'], id=record['id'], limit=limit, skip=skip)
        rows = found['rows']
        if not skip:
            await self.post(channel, f'📂 **{text.escape(record.get("title") or "Untitled conversation")}**\n'
                            f'{text.escape(self.project_name(record["project"]))} · {AGENTS[record["agent"]]} ({record["account"]})\n'
                            + (f'The last {len(rows)} messages follow. Write below to continue.' if rows else 'No messages yet.'), silent=True,
                            components=[row(button('Load earlier', f'earlier:{len(rows)}'))] if found.get('more') else [])
        await self.show_messages(channel, rows)
        return found

    async def show_messages(self, channel, rows):
        """Several short messages share one post, so that a revival stays quick."""
        batch = ''
        for item in rows:
            when = f' · <t:{int(item["at"])}:f>' if item.get('at') else ''
            body = text.convert(redact(item['text'], self.secrets))[0]
            if len(body) > 1200 or item.get('cut'):
                body = text.split(body, 1200)[0] + ' …'
            entry = ('🧑 **You**' if item['role'] == 'user' else '🤖 **Assistant**') + when + '\n' + body
            if batch and len(batch) + len(entry) > 1900:
                await self.post(channel, batch, silent=True)
                batch = ''
            batch += ('\n\n' if batch else '') + entry
        if batch:
            await self.post(channel, batch, silent=True)

    async def catch_up(self, channel, updated, since=None, assistant_only=False):
        """Show what was added on the computer since the last use here."""
        record = self.store.state['channels'].get(channel)
        if not record or record.get('syncing'):
            return
        since = since or record.get('used', 0) + 1
        record['used'] = max(record.get('used', 0), updated)
        self.store.save()
        rows = [item for item in (await self.history('messages', agent=record['agent'], id=record['id'], limit=20))['rows']
                if item['at'] >= since and not (assistant_only and item['role'] == 'user')]
        if rows and assistant_only:  # Part of it may have been posted before the restart.
            shown = '\n'.join(message.get('content') or '' for message in await self.rest.request(
                'GET', f'/channels/{channel}/messages', query=dict(limit=50)))
            rows = [item for item in rows if text.convert(redact(item['text'], self.secrets))[0][:300] not in shown]
        if rows:
            await self.post(channel, '💾 **Saved before the restart:**' if assistant_only else '💻 **Continued on your computer:**', silent=True)
            await self.show_messages(channel, rows)

    # Titles

    def renamed(self, channel, name):
        record = self.store.state['channels'].get(channel)
        if not record or name == record.get('name'):
            return
        record['name'] = name
        if name != text.slug(record.get('title') or ''):
            record.update(title=text.title_from(name), untitled=True)
            self.store.audit('rename', self.owner, channel=channel)
            self.spawn(self.sync_title(channel))
        self.store.save()

    async def sync_title(self, channel):
        """Give the conversation in CX the title that was chosen in Discord."""
        record = self.store.state['channels'].get(channel)
        if not record or not record.get('title') or not record.get('id'):
            return
        title = record['title']
        try:
            await self.history('rename', agent=record['agent'], id=record['id'], value=title)
        except DriverError as error:
            # A conversation without a first message is not saved yet.
            if 'no longer exists' not in str(error):
                await self.post(channel, '⚠️ The title could not be changed in CX: ' + text.escape(str(error)))
            return
        if record.get('title') == title:
            record['untitled'] = False
            self.store.save()
        await self.label(channel)
        self.menu_changed()

    async def label(self, channel):
        """Update name and topic. Discord allows few renames, so only the last one counts."""
        if channel in self.renames:
            self.renames[channel] = True
            return
        self.renames[channel] = True
        try:
            while self.renames.get(channel):
                self.renames[channel] = False
                record = self.store.state['channels'].get(channel)
                if not record:
                    return
                name = text.slug(record['title']) if record.get('title') else record['name']
                topic = self.topic(record['agent'], record['project'], record['account'], record.get('title'))
                record['name'] = name
                self.store.save()
                try:
                    await self.rest.request('PATCH', f'/channels/{channel}', dict(name=name, topic=topic), max_wait=1)
                except RateLimited as limited:
                    await asyncio.sleep(limited.retry_after + 1)
                    self.renames[channel] = True
                except DiscordError as error:
                    if error.status != 404:
                        raise
        finally:
            self.renames.pop(channel, None)

    # Menu

    def visible(self):
        words = self.view['query'].lower().split()
        rows = []
        for item in self.rows:
            if bool(item.get('archived')) != self.view['archived']:
                continue
            haystack = (item['name'] + ' ' + self.project_name(item.get('path') or '') + ' ' + item['agent']).lower()
            if all(word in haystack for word in words):
                rows.append(item)
        return rows

    def channel_of(self, item):
        return next((channel for channel, record in self.store.state['channels'].items()
                     if record['agent'] == item['agent'] and record.get('id') == item['id']), None)

    def state_of(self, item):
        channel = self.channel_of(item)
        if channel:
            talk = self.talks.get(channel)
            return talk.state() if talk else 'open'
        return 'archived' if item.get('archived') else 'closed'

    def menu(self):
        rows = self.visible()
        pages = max(1, -(-len(rows) // PAGE))
        page = self.view['page'] = min(self.view['page'], pages - 1)
        shown = rows[page * PAGE:(page + 1) * PAGE]
        lines = []
        for item in shown:
            channel = self.channel_of(item)
            title = f'<#{channel}>' if channel else '**' + text.escape(text.plain(item['name'], 70)) + '**'
            place = text.escape(self.project_name(item.get('path') or '') or 'unknown project')
            lines.append(f'{MARK[self.state_of(item)]} {title}\n-# {place} · {AGENTS[item["agent"]]} · <t:{int(item["updated"])}:R>')
        fresh = [f'{MARK[self.talks[channel].state()] if channel in self.talks else MARK["open"]} <#{channel}>\n-# {text.escape(self.project_name(record["project"]))} · '
                 f'{AGENTS[record["agent"]]} · new' for channel, record in self.store.state['channels'].items()
                 if not any(self.channel_of(item) == channel for item in self.rows)]
        if not self.view['archived'] and not self.view['query'] and not page:
            lines = fresh[:5] + lines
        notes = []
        if self.view['query']:
            notes.append(f'Search: {text.plain(self.view["query"], 60)}')
        if pages > 1:
            notes.append(f'Page {page + 1} of {pages}')
        if self.hidden:
            notes.append(f'{self.hidden} from other projects are hidden')
        embed = dict(title='📦 Archived Conversations' if self.view['archived'] else '💬 Your Conversations', color=GREY if self.view['archived'] else BLUE,
                     description='\n'.join(lines)[:4000] or ('Nothing found.' if self.view['query'] else 'Nothing here yet. Tap **New** to start.'))
        if notes:
            embed['footer'] = dict(text=' · '.join(notes))
        components = []
        if shown:
            choices = [option(item['name'], f'{item["agent"]}:{item["id"]}', self.project_name(item.get('path') or '') or 'Choose the project next', MARK[self.state_of(item)])
                       for item in shown]
            if not self.view['archived']:
                components.append(select('menu:open', 'Open a conversation', choices))
            components.append(select('menu:manage', 'Rename, archive or delete' if not self.view['archived'] else 'Restore or delete', choices))
        components.append(row(button('New', 'menu:new', 3, '➕'), button('Search', 'menu:search', 2, '🔍'),
                              button('Active' if self.view['archived'] else 'Archived', 'menu:archived', 2, '💬' if self.view['archived'] else '📦'),
                              button('Refresh', 'menu:refresh', 2, '🔄')))
        if pages > 1:
            components.append(row(button('Previous', 'menu:previous', 2, '◀', page == 0), button('Next', 'menu:next', 2, '▶', page >= pages - 1)))
        return dict(content='', embeds=[embed], components=components)

    async def draw_menu(self):
        state, value = self.store.state, self.menu()
        if not state.get('menu') or value == self.menu_shown and state.get('menu_message'):
            return
        if state.get('menu_message') and await self.edit(state['menu'], state['menu_message'], **value) is None:
            state['menu_message'] = None
        if not state.get('menu_message'):
            posted = await self.post(state['menu'], '', embeds=value['embeds'], components=value['components'], silent=True)
            state['menu_message'] = posted['id']
            self.store.save()
        self.menu_shown = value

    async def menu_loop(self):
        await self.ready.wait()
        while True:
            await self.menu_due.wait()
            self.menu_due.clear()
            try:
                await self.draw_menu()
            except (DiscordError, RateLimited, ConnectionError, Uncertain) as error:
                self.log(f'menu not updated: {error}')
            await asyncio.sleep(2)

    # Interactions

    async def interaction(self, act):
        if str(act.data.get('guild_id')) != self.guild or act.user != self.owner:
            self.store.audit('refused', act.user or 'unknown', channel=act.channel)
            if act.data.get('type') != 4:
                await act.reply('This bot only works for its owner.')
            return
        try:
            kind = act.data.get('type')
            if kind == 4:
                await self.suggest(act)
            elif kind == 2:
                self.store.audit('command', act.user, name=act.payload.get('name'), channel=act.channel)
                await self.command(act, act.payload.get('name'))
            elif kind in (3, 5):
                name, _, value = act.payload.get('custom_id', '').partition(':')
                self.store.audit('button' if kind == 3 else 'form', act.user, name=name, channel=act.channel)
                await getattr(self, 'on_' + name, self.unknown)(act, value)
        except (DriverError, DiscordError, Busy, RateLimited, Uncertain, ConnectionError, ValueError, OSError) as error:
            await act.reply('⚠️ ' + text.escape(text.plain(redact(str(error), self.secrets), 600)))

    async def unknown(self, act, _value):
        await act.reply('This button is from an older version. Use the menu.')

    def find(self, value):
        agent, _, identity = value.partition(':')
        found = next((item for item in self.rows if item['agent'] == agent and item['id'] == identity), None)
        if not found:
            raise DriverError('This conversation is no longer in the list. Refresh the menu')
        return found

    async def suggest(self, act):
        query = str(act.options().get('conversation') or '').lower().split()
        found = [item for item in self.rows if all(word in (item['name'] + ' ' + self.project_name(item.get('path') or '')).lower() for word in query)]
        await act.respond(8, dict(choices=[dict(name=text.plain(('📦 ' if item.get('archived') else '') + item['name'] + ' · ' + (self.project_name(item.get('path') or '') or 'unknown'), 100),
                                                value=f'{item["agent"]}:{item["id"]}') for item in found[:25]]))

    async def command(self, act, name):
        record = self.store.state['channels'].get(act.channel)
        if name == 'new':
            await self.on_menu(act, 'new')
        elif name == 'open':
            await self.open_item(act, str(act.options().get('conversation')))
        elif name == 'refresh':
            await act.defer()
            await self.refresh()
            await act.reply('✅ The menu is up to date.')
        elif name == 'status':
            await act.reply(self.summary())
        elif record is None:
            await act.reply('Use this command in the channel of a conversation.')
        elif name == 'rename':
            await self.on_rename(act, act.channel, str(act.options()['title']))
        elif name == 'stop':
            await self.on_stop(act, act.channel)
        elif name == 'pin':
            record['pinned'] = not record.get('pinned')
            self.store.save()
            await act.reply('📌 This channel stays until you unpin it.' if record['pinned'] else 'This channel is removed again after a week without use.')
        elif name == 'close':
            await self.on_remove(act, act.channel)
        elif name == 'archive':
            await self.on_archive(act, act.channel)
        elif name == 'history':
            await act.defer()
            found = await self.show_history(act.channel, 0)
            await act.reply('✅ Done.' if found['rows'] else 'There are no messages yet.')
        elif name == 'workflow':
            await self.start_workflow(act, record, int(act.options()['issue']))

    def summary(self):
        lines = [f'{MARK[talk.state()]} <#{channel}>' + (f' · {text.duration(time.time() - talk.started)}' if talk.started else '')
                 for channel, talk in self.talks.items() if talk.busy]
        lines += [f'🤖 {text.escape(text.plain(item["task"], 80))} · {workflow_words(item)}' for item in self.workflows if item.get('running')]
        return '\n'.join(lines)[:1900] or 'Nothing is running.'

    workflows = ()

    async def on_menu(self, act, action):
        if action == 'open':
            await self.open_item(act, act.values()[0])
        elif action == 'manage':
            item = self.find(act.values()[0])
            value = f'{item["agent"]}:{item["id"]}'
            archived = item.get('archived')
            await act.reply(f'**{text.escape(item["name"])}**\n{text.escape(self.project_name(item.get("path") or "") or "unknown project")} · {AGENTS[item["agent"]]} · <t:{int(item["updated"])}:R>', [row(
                *([] if archived else [button('Rename', 'title:' + value, 2, '✏️')]),
                button('Restore' if archived else 'Archive', ('restore:' if archived else 'shelve:') + value, 2, '📦'),
                button('Delete', 'delete:' + value, 4, '🗑️'))])
        elif action == 'new':
            choices = [(project, agent, account) for project in self.projects() for agent, account in self.accounts
                       if project.get('agent') in (None, agent) and project.get('account') in (None, account)]
            if not choices:
                await act.reply('Add a project on your computer first:\n```bash\ncx discord add ~/my-project\n```' if self.accounts else
                                'Sign in on your computer first:\n```bash\ncx --login\n```')
            elif len(choices) == 1:
                await act.respond(9, self.new_form(0)['data'])
            else:
                await act.reply('Where should it run?', [select('create', 'Project and assistant', [
                    option(f'{project["name"]} · {AGENTS[agent]}' + (f' ({account})' if sum(a == agent for a, _ in self.accounts) > 1 else ''), str(index), project['path'])
                    for index, (project, agent, account) in enumerate(choices[:25])])])
        elif action == 'search':
            await act.respond(9, modal('search', 'Search conversations', [('query', 'Title, project or assistant. Empty shows all', False, False, 100, self.view['query'], '')])['data'])
        elif action == 'refresh':
            await act.acknowledge()
            await self.load_accounts()
            await self.refresh()
        else:
            step = dict(previous=-1, next=1).get(action)
            if step:
                self.view['page'] = max(0, self.view['page'] + step)
            elif action == 'archived':
                self.view.update(archived=not self.view['archived'], page=0)
            await act.acknowledge()
            self.menu_changed()

    def new_form(self, index):
        return modal(f'start:{index}', 'New conversation', [
            ('prompt', 'Your first message', True, True, 4000, '', 'What should the assistant do?'),
            ('title', 'Title (optional)', False, False, 100, '', '')])

    async def on_create(self, act, _value):
        await act.respond(9, self.new_form(int(act.values()[0]))['data'])

    async def on_start(self, act, value):
        choices = [(project, agent, account) for project in self.projects() for agent, account in self.accounts
                   if project.get('agent') in (None, agent) and project.get('account') in (None, account)]
        project, agent, account = choices[int(value)]
        prompt, title = act.field('prompt'), act.field('title')
        await act.defer()
        channel, _ = await self.open_channel(agent, project['path'], account, title=title)
        talk = self.talks[channel]

        async def first():
            await self.post(channel, '🧑 **You**\n' + text.split(prompt, 1900)[0], silent=True)
            await talk.prompt(act.id, prompt, [])

        talk.inputs.put_nowait(first)  # Before anything that is typed in the new channel.
        await act.reply(f'➡️ <#{channel}>')

    async def on_search(self, act, _value):
        self.view.update(query=act.field('query'), page=0)
        await act.acknowledge()
        self.menu_changed()

    async def open_item(self, act, value):
        item = self.find(value)
        existing = self.channel_of(item)
        if existing:
            await act.reply(f'➡️ <#{existing}>')
            return
        if not item.get('path'):
            await act.reply('CX does not know the project of this conversation yet. Which one is it?', [select('place:' + value, 'Project', [
                option(project['name'], str(index), project['path']) for index, project in enumerate(self.projects()[:25])])])
            return
        await act.defer()
        await self.bring_back(act, item, item['path'])

    async def on_place(self, act, value):
        await act.defer()
        await self.bring_back(act, self.find(value), self.projects()[int(act.values()[0])]['path'])

    async def bring_back(self, act, item, project):
        account = item.get('account')
        if (item['agent'], account) not in self.accounts:
            account = next((name for agent, name in self.accounts if agent == item['agent']), None)
        if not account:
            raise DriverError(f'No {AGENTS[item["agent"]]} account is set up on this computer')
        if item.get('archived'):
            await self.history('restore', agent=item['agent'], id=item['id'])
            item['archived'] = False
        await act.reply(f'➡️ <#{await self.revive(item, project, account)}>')

    async def on_title(self, act, value):
        item = self.find(value)
        await act.respond(9, modal('retitle:' + value, 'Rename', [('title', 'Title', False, True, 200, item['name'] if item['titled'] else '', '')])['data'])

    async def on_retitle(self, act, value):
        item, title = self.find(value), act.field('title')
        channel = self.channel_of(item)
        if channel:
            await self.on_rename(act, channel, title)
            return
        await act.defer()
        await self.history('rename', agent=item['agent'], id=item['id'], value=title)
        item.update(name=title, titled=True)
        self.menu_changed()
        await act.reply('✅ Renamed.')

    async def on_rename(self, act, channel, title=None):
        record = self.store.state['channels'][channel]
        if not title.strip() or not title.isprintable():
            raise DriverError('Use a title of 1 to 200 characters')
        record.update(title=title.strip(), untitled=True)
        self.store.save()
        await act.defer()
        await self.sync_title(channel)
        for item in self.rows:
            if item['agent'] == record['agent'] and item['id'] == record.get('id'):
                item.update(name=record['title'], titled=True)
        self.menu_changed()
        await act.reply('✅ Renamed.' if not record.get('untitled') else '✅ The title is saved after the first reply.')

    async def on_shelve(self, act, value):
        item = self.find(value)
        channel = self.channel_of(item)
        if channel:
            await self.on_archive(act, channel)
            return
        await act.defer()
        await self.history('archive', agent=item['agent'], id=item['id'])
        item['archived'] = True
        self.menu_changed()
        await act.reply('📦 Archived. You find it under **Archived** in the menu.')

    async def on_restore(self, act, value):
        item = self.find(value)
        await act.defer()
        await self.history('restore', agent=item['agent'], id=item['id'])
        item['archived'] = False
        self.menu_changed()
        await act.reply('✅ Restored.')

    async def on_archive(self, act, channel):
        record, talk = self.store.state['channels'][channel], self.talks.get(channel)
        if talk and talk.busy:
            raise DriverError('The assistant is still working. Stop it first')
        await act.defer()
        if talk:
            await talk.close()
        if record.get('id'):
            await self.history('archive', agent=record['agent'], id=record['id'])
        await act.reply('📦 Archived. You find it under **Archived** in the menu.')
        await self.remove_channel(channel)
        await self.refresh()

    async def on_delete(self, act, value):
        item = self.find(value)
        await act.reply(f'🗑️ **Delete “{text.escape(item["name"])}” for good?**\nThis removes it from CX and from {AGENTS[item["agent"]]}, not only from Discord.',
                        [row(button('Delete for good', 'erase:' + value, 4), button('Keep it', 'keep:'))])

    async def on_keep(self, act, _value):
        await act.update('Kept.')

    async def on_erase(self, act, value):
        item = self.find(value)
        channel = self.channel_of(item)
        talk = self.talks.get(channel) if channel else None
        if talk and talk.busy:
            raise DriverError('The assistant is still working. Stop it first')
        if ConversationFile(self.data_home, item['agent'], item['id']).locked() and not (talk and talk.lock):
            raise DriverError('This conversation is open on your computer. Close it there first')
        await act.defer()
        if channel:
            await self.remove_channel(channel)
        await self.history('remove', agent=item['agent'], id=item['id'])
        self.rows = [other for other in self.rows if other is not item]
        self.menu_changed()
        await act.reply('🗑️ Deleted.')

    async def on_remove(self, act, channel):
        talk = self.talks.get(channel)
        if talk and talk.busy:
            raise DriverError('The assistant is still working. Stop it first')
        await act.reply('Removing this channel. The conversation stays in the menu.')
        await self.remove_channel(channel)

    async def on_stop(self, act, channel):
        talk = self.talks.get(channel)
        await act.reply('⏹️ Stopping.' if talk and talk.busy else 'Nothing is running here.')
        if talk:
            await talk.stop()

    async def on_details(self, act, turn):
        steps = self.details.get(turn)
        if steps is None:
            await act.reply('These steps are no longer available. The conversation on your computer has them.')
            return
        lines, size = [], 0
        for at, step in reversed(steps):
            line = f'`{time.strftime("%H:%M:%S", time.localtime(at))}` ' + text.escape(redact(step, self.secrets))
            if size + len(line) > 1800:
                lines.append(f'… and {len(steps) - len(lines)} earlier')
                break
            lines.append(line)
            size += len(line) + 1
        await act.reply('\n'.join(reversed(lines)) or 'No steps yet.')

    async def on_earlier(self, act, value):
        record = self.store.state['channels'].get(act.channel)
        if not record:
            return
        await act.defer()
        skip = int(value)
        found = await self.history('messages', agent=record['agent'], id=record['id'], limit=20, skip=skip)
        await self.post(act.channel, f'📜 **Earlier messages** ({len(found["rows"])})', silent=True)
        await self.show_messages(act.channel, found['rows'])
        await act.reply('✅ Loaded.' if found['rows'] else 'There is nothing earlier.',
                        [row(button('Load more', f'earlier:{skip + len(found["rows"])}'))] if found.get('more') else [])

    # Take over from the computer

    async def on_leave(self, act, channel):
        record = self.store.state['channels'].get(channel)
        if record:
            record.pop('waiting', None)
            self.store.save()
        await act.update('Left as it is. Your message was not sent.')

    async def on_run(self, act, channel):
        await act.update('▶️ Running it now.')
        self.send_waiting(channel)

    def send_waiting(self, channel):
        record, talk = self.store.state['channels'].get(channel), self.talks.get(channel)
        waiting = record.pop('waiting', None) if record else None
        if waiting and talk:
            self.store.save()
            talk.inputs.put_nowait(lambda: talk.prompt(waiting['message'], waiting['content'], []))

    async def on_takeover(self, act, channel):
        record = self.store.state['channels'][channel]
        await act.update('💻 Ending the session on your computer…')
        lock = ConversationFile(self.data_home, record['agent'], record['id'])
        running, holder = lock.terminal(), lock.read()
        if running:
            holder = dict(holder='terminal', pid=running['pid'], opened=running['started'])
        if lock.locked() and holder.get('holder') == 'terminal' and isinstance(holder.get('pid'), int):
            await asyncio.to_thread(self.end_terminal, holder['pid'], holder.get('opened'))
        for _ in range(40):
            if not lock.locked():
                await self.post(channel, '✅ You have the conversation here now.', silent=True)
                self.send_waiting(channel)
                return
            await asyncio.sleep(.5)
        await self.post(channel, '⚠️ The conversation is still open on your computer. Your message was not sent.',
                        components=[row(button('Try again', 'takeover:' + channel, 1), button('Leave it', 'leave:' + channel))])

    end_terminal = staticmethod(end_container)

    # Questions and approvals

    def open_question(self, channel):
        """The one open question that a typed message answers."""
        cards = [token for token, card in self.cards.items() if card['channel'] == channel and card['kind'] == 'question' and len(card['questions']) == 1]
        return cards[0] if len(cards) == 1 else None

    async def show_ask(self, talk, data):
        token = secrets.token_hex(6)
        card = self.cards[token] = dict(data, channel=talk.channel, answers={}, message=None, closed=False)
        content, components = self.draw_ask(token, card)
        posted = await self.post(talk.channel, content, components=components)
        card['message'] = posted['id'] if posted else None

    def draw_ask(self, token, card):
        clean = lambda value, limit: text.escape(text.plain(redact(value, self.secrets), limit))
        if card['kind'] == 'approval':
            detail = redact(card.get('detail') or '', self.secrets).replace('```', "'''")[:1400]
            content = f'🔐 **{clean(card["title"], 200)}?**' + (f'\n{clean(card["reason"], 300)}' if card.get('reason') else '') + (f'\n```\n{detail}\n```' if detail else '')
            return content, [row(button('Allow once', f'allow:{token}', 3), button('Deny', f'deny:{token}', 4))]
        lines, components = [], []
        single = len(card['questions']) == 1
        for index, question in enumerate(card['questions'][:4]):
            lines.append(('❓ ' if single else f'**{index + 1}.** ') + '**' + clean(question['question'], 600) + '**')
            for choice in question['options'][:25]:
                if choice['description']:
                    lines.append(f'- {clean(choice["label"], 100)}: {clean(choice["description"], 160)}')
            chosen = card['answers'].get(question['id'])
            if chosen:
                lines.append('✅ ' + clean(', '.join(chosen), 200))
            if not question['options']:
                continue
            if single and not question['many'] and len(question['options']) <= 5:
                components.append(row(*(button(choice['label'], f'pick:{token}:{index}:{number}', 1) for number, choice in enumerate(question['options']))))
            elif not chosen:
                components.append(select(f'pick:{token}:{index}', text.plain(question['header'] or question['question'], 100), [
                    option(choice['label'], str(number), choice['description']) for number, choice in enumerate(question['options'][:25])], question['many']))
        components.append(row(button('Other answer', f'other:{token}', 2, '✏️')))
        if single:
            lines.append('-# You can also just type your answer.')
        return '\n'.join(lines)[:1950], components[:5]

    def card(self, token):
        card = self.cards.get(token)
        if not card or card['closed'] or not self.talks.get(card['channel']):
            raise DriverError('This request is no longer open')
        return card, self.talks[card['channel']]

    async def on_pick(self, act, value):
        token, index, *number = value.split(':')
        card, _ = self.card(token)
        question = card['questions'][int(index)]
        chosen = number or act.values()
        card['answers'][question['id']] = [question['options'][int(item)]['label'] for item in chosen]
        await self.submit(token, act)

    async def on_other(self, act, token):
        card, _ = self.card(token)
        await act.respond(9, modal(f'typed:{token}', 'Your answer', [
            (str(index), question['header'] or question['question'], True, len(card['questions']) == 1, 1000, ', '.join(card['answers'].get(question['id'], [])), '')
            for index, question in enumerate(card['questions'][:4])])['data'])

    async def on_typed(self, act, token):
        card, _ = self.card(token)
        for index, question in enumerate(card['questions'][:4]):
            if act.field(str(index)):
                card['answers'][question['id']] = [act.field(str(index))]
        await self.submit(token, act)

    async def submit(self, token, act=None):
        """Send the answer once, when every question has one."""
        card, talk = self.card(token)
        complete = all(card['answers'].get(question['id']) for question in card['questions'])
        if complete:
            card['closed'] = True
            self.cards.pop(token, None)
        content, components = self.draw_ask(token, card)
        if complete:
            content, components = content.replace('\n-# You can also just type your answer.', ''), []
        if act:
            await act.update(content, components)
        elif card['message']:
            await self.edit(card['channel'], card['message'], content, components)
        if complete:
            await talk.driver.answer(card['key'], card['answers'])

    async def answer_with_text(self, token, content):
        card, _ = self.card(token)
        card['answers'][card['questions'][0]['id']] = [content]
        await self.submit(token)

    async def on_allow(self, act, token):
        await self.decide(act, token, True)

    async def on_deny(self, act, token):
        await self.decide(act, token, False)

    async def decide(self, act, token, allow):
        card, talk = self.card(token)
        card['closed'] = True
        self.cards.pop(token, None)
        self.store.audit('approval', act.user, allow=allow, title=card['title'], channel=card['channel'])
        content, _ = self.draw_ask(token, card)
        await act.update(content[:1900] + ('\n✅ Allowed once' if allow else '\n⛔ Denied'))
        await talk.driver.decide(card['key'], allow)

    async def end_ask(self, channel, key):
        for token, card in list(self.cards.items()):
            if card['channel'] == channel and card['key'] == key:
                card['closed'] = True
                self.cards.pop(token)
                if card['message']:
                    await self.edit(channel, card['message'], self.draw_ask(token, card)[0][:1900] + '\n-# No longer open', [])

    # Agents in threads

    async def agent_state(self, talk, data):
        agent = data['agent']
        if data['state'] == 'started' and agent not in talk.threads:
            created = await self.rest.request('POST', f'/channels/{talk.channel}/threads',
                                              dict(name=text.plain('🤖 ' + data['name'], 100), type=11, auto_archive_duration=60), repeat=False)
            talk.threads[agent] = dict(id=created['id'], steps=[], message=None, shown=0.0)
        elif data['state'] == 'ended' and agent in talk.threads:
            thread = talk.threads.pop(agent)
            await self.draw_agent(thread, final=True)
            with contextlib.suppress(DiscordError):
                await self.rest.request('PATCH', f'/channels/{thread["id"]}', dict(archived=True))

    async def agent_step(self, talk, agent, step):
        thread = talk.threads.get(agent)
        if thread:
            thread['steps'].append(step)
            if time.monotonic() - thread['shown'] > 5:
                await self.draw_agent(thread)

    async def draw_agent(self, thread, final=False):
        thread['shown'] = time.monotonic()
        steps = [text.escape(redact(step, self.secrets)) for step in thread['steps'][-8:]]
        content = (f'✅ Finished after {len(thread["steps"])} steps' if final else '⏳ Working') + ''.join('\n> ' + step for step in steps)
        if thread['message']:
            await self.edit(thread['id'], thread['message'], content[:1950])
        else:
            thread['message'] = (await self.post(thread['id'], content[:1950], silent=True))['id']

    async def agent_text(self, talk, agent, content):
        thread = talk.threads.get(agent)
        if thread:
            parts, files = text.messages(redact(content, self.secrets))
            for index, part in enumerate(parts):
                await self.post(thread['id'], part, files=files[:10] if index == len(parts) - 1 else None, silent=True)

    # Workflows

    async def start_workflow(self, act, record, issue):
        await act.defer()
        code, output, errors = await self.run('workflows', 'issue', str(issue), '--project', record['project'], '--cli', record['agent'],
                                              '--account', record['account'], '--authorize', '--background', timeout=180)
        if code:
            raise DriverError(shorten((errors.strip() or output.strip()).split('\n')[-1].removeprefix('cx: '), 500) or 'The workflow did not start')
        found = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', output)
        if found:
            self.store.state['workflows'][found[0]] = dict(channel=act.channel, message=None)
            self.store.save()
        self.workflows_due.set()
        await act.reply(f'🤖 cx-workflow works on issue #{issue}. A card in this channel shows the progress.')

    async def poll_workflows(self):
        """One card per workflow. It is edited in place and notifies at the end."""
        items = []
        for project in self.projects():
            code, output, _ = await self.run('workflows', 'list', project['path'], '--json', timeout=60)
            if not code:
                with contextlib.suppress(ValueError):
                    value = json.loads(output)
                    found = value.get('workflows', []) if isinstance(value, dict) else value
                    items += [dict(item, path=project['path']) for item in found if isinstance(item, dict) and item.get('id')]
        self.workflows = items
        cards = self.store.state['workflows']
        for item in items:
            card = cards.get(item['id'])
            if card is None:
                if not item.get('running'):
                    continue
                card = cards[item['id']] = dict(channel=self.store.state['menu'], message=None)
            if card.get('ended') and not item.get('running'):
                continue
            await self.draw_workflow(item, card)
        for identity in [identity for identity, card in cards.items() if card.get('ended') and not any(item['id'] == identity for item in items)]:
            cards.pop(identity)
        self.store.save()

    async def draw_workflow(self, item, card):
        state = item['state']
        finished = state in ('completed', 'cancelled', 'failed')
        stuck = state in ('needs-recovery', 'blocked', 'waiting-for-user', 'paused', 'stale')
        color, mark = (GREEN, '✅') if state == 'completed' else (RED, '❌') if state == 'failed' else (GREY, '⏹️') if state == 'cancelled' else (AMBER, '⚠️') if stuck else (BLUE, '🤖')
        report = item.get('issueReport') or {}
        named = re.fullmatch(r'issue-([0-9]+)', item['task'])
        task = f'Issue #{named[1]}' if named else redact(item['task'], self.secrets)
        words = workflow_words(item)
        lines = [f'**{words}**']
        if item.get('waitReason'):
            lines.append(text.escape(redact(item['waitReason'], self.secrets)))
        lines += ['• ' + text.escape(redact(entry, self.secrets)) for entry in (report.get('decisionsNeeded') or [])[:3] + (report.get('failures') or [])[:3]]
        if report.get('mergeSha'):
            rounds = report.get('rounds') or 1
            lines.append(f'Merged as `{report["mergeSha"][:7]}` after {rounds} round' + ('s' if rounds != 1 else ''))
        body = '\n'.join(lines)
        key = json.dumps([state, body, item.get('pr'), item.get('lastCheck'), int(item.get('elapsedSeconds') or 0) // 60 if not finished else 0])
        if card.get('shown') == key:
            return
        fields = [dict(name='Project', value=text.escape(self.project_name(item['path'])), inline=True),
                  dict(name='Time', value=text.duration(item.get('elapsedSeconds') or 0), inline=True)]
        if item.get('pr'):
            origin = await self.origin(item['path'])
            fields.append(dict(name='Pull request', value=f'[#{item["pr"]}]({origin}/pull/{item["pr"]})' if origin else f'#{item["pr"]}', inline=True))
        embed = dict(title=text.plain(f'{mark} {task}', 250), description=body[:3000], color=color, fields=fields, footer=dict(text='Workflow ' + item['shortId']))
        controls = [] if finished else [row(*([button('Resume', 'flow:resume:' + item['id'], 1)] if state == 'paused' else [button('Pause', 'flow:pause:' + item['id'])]),
                                            button('Cancel', 'flow:cancel:' + item['id'], 4))]
        if card.get('message') and await self.edit(card['channel'], card['message'], '', controls, [embed]) is None:
            card['message'] = None
        if not card.get('message'):
            channel = card['channel'] if card['channel'] in self.store.state['channels'] else self.store.state['menu']
            card.update(channel=channel, message=(await self.post(channel, '', embeds=[embed], components=controls, silent=True))['id'])
        if (finished or stuck) and card.get('told') != state:
            await self.post(card['channel'], f'{mark} **{text.escape(text.plain(task, 150))}:** {words}')
            card['told'] = state
        card.update(shown=key, ended=finished)

    async def origin(self, path):
        """The GitHub address of a project, for links."""
        if path not in self.origins:
            def read():
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    return subprocess.run(['git', '-C', path, 'config', '--get', 'remote.origin.url'], capture_output=True, text=True, timeout=10).stdout
                return ''
            found = re.search(r'github\.com[:/]([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?\s*$', await asyncio.to_thread(read))
            self.origins[path] = 'https://github.com/' + found[1] if found else ''
        return self.origins[path]

    async def on_flow(self, act, value):
        operation, _, identity = value.partition(':')
        item = next((item for item in self.workflows if item['id'] == identity), None)
        if not item or operation not in ('pause', 'resume', 'cancel'):
            raise DriverError('This workflow is no longer in the list')
        await act.defer()
        code, output, errors = await self.run('workflows', operation, identity, item['path'], timeout=180)
        if code:
            raise DriverError(shorten((errors.strip() or output.strip()).split('\n')[-1].removeprefix('cx: '), 500) or 'The command failed')
        await act.reply(dict(pause='⏸️ Paused.', resume='▶️ Resumed.', cancel='⏹️ Cancelled.')[operation])

    # Regular work

    async def sweep(self):
        """Close idle assistants and remove channels that nobody used for a week."""
        now = time.time()
        for channel, record in list(self.store.state['channels'].items()):
            talk = self.talks.get(channel)
            if talk and talk.driver and not talk.busy and time.monotonic() - talk.driver.last_used > IDLE_CLOSE:
                await talk.close()
            if not record.get('pinned') and now - record.get('used', now) > EXPIRY and not (talk and talk.busy) and not record.get('waiting'):
                self.log('removed a channel after a week without use')
                await self.remove_channel(channel)

    async def sweep_loop(self):
        await self.ready.wait()
        ticks = 0
        while True:
            await asyncio.sleep(30)
            ticks += 1
            self.spawn(self.sweep())
            if time.time() - self.listed > 300:
                self.spawn(self.refresh())

    async def workflow_loop(self):
        await self.ready.wait()
        while True:
            try:
                await self.poll_workflows()
            except (DriverError, DiscordError, RateLimited, Uncertain, ConnectionError, OSError) as error:
                self.log(f'workflows not updated: {redact(str(error), self.secrets)}')
            self.workflows_due.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.workflows_due.wait(), 10 if any(item.get('running') for item in self.workflows) else 45)

    async def release(self, agent, identity):
        """Give an idle conversation back to a terminal. Refuse a working one."""
        for channel, record in list(self.store.state['channels'].items()):
            if record['agent'] == agent and record.get('id') == identity:
                talk = self.talks.get(channel)
                waiting = bool(talk and talk.driver and talk.driver.waiting)
                if talk and (talk.busy and not waiting or not talk.inputs.empty()):
                    return False
                if talk:
                    await talk.close(force=waiting)
                    await self.post(channel, '💻 Open on your computer now.', silent=True)
                return True
        return True

    def status(self):
        return dict(channels=len(self.store.state['channels']), working=sum(talk.busy for talk in self.talks.values()),
                    projects=[item['name'] for item in self.projects()], conversations=len(self.rows), hidden=self.hidden)

    async def shutdown(self):
        for job in list(self.jobs):
            job.cancel()
        for channel, talk in list(self.talks.items()):
            record = self.store.state['channels'].get(channel) or {}
            if record.get('status'):
                with contextlib.suppress(Exception):
                    await self.edit(channel, record.pop('status'), '⏹️ Stopped because the bot was stopped', [])
            if record.pop('inflight', None):
                with contextlib.suppress(Exception):
                    await self.post(channel, '⏹️ The bot was stopped while it worked on your last message.')
            await talk.shutdown()
        self.store.save()
