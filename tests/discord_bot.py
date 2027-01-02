"""The Discord bot against a local Discord with made-up IDs. No network, no accounts."""
import asyncio
import base64
import contextlib
import faulthandler
import fcntl
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import tomllib
import unittest
from unittest import mock
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'container'), str(ROOT / 'bin'), str(ROOT / 'tests' / 'fixtures')]
import cx_codex_open as relay
import cx_conversation as conversation
import cx_handoff as handoff
import cx_scratch as scratch
import cx_screen as screen
import cx_discord_bot as module
import cx_discord_net as net
import cx_discord_text as text
import cx_discord_timer as clock
from cx_conversation import Busy, ConversationFile, DRIVERS, redact
from discord_server import APPLICATION, GUILD, OWNER, STRANGER, TOKEN, Discord

SECRET = 'a-known-secret-value'
probe_workflows = conversation.local_workflows


class Case(unittest.IsolatedAsyncioTestCase):
    ONE, TWO = '11111111-0000-4000-8000-000000000001', '22222222-0000-4000-8000-000000000002'

    def known(self, identity, project=None, holder='terminal'):
        lock = ConversationFile(self.data, 'claude', identity)
        lock.acquire(holder, project or self.project, 'work')
        return lock

    async def asyncSetUp(self):
        faulthandler.dump_traceback_later(100, exit=True)  # For each test. A whole group can need longer on a busy computer.
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = Path(self.folder.name)
        self.project = self.home / 'demo'
        self.project.mkdir()
        self.data = self.home / 'data'
        self.data.mkdir(mode=0o700)
        self.discord = await Discord().start()
        self.bots, self.logs = [], []
        # The fixture launcher has no Docker container.
        self.enterContext(mock.patch.object(conversation, 'local_workflows', return_value=[]))
        self.enterContext(mock.patch.object(module, 'local_workflows', return_value=[]))
        original = conversation.process_start  # Terminals in these tests are older than the test.
        conversation.process_start = lambda pid: 0 if pid == os.getpid() else original(pid)
        self.addCleanup(setattr, conversation, 'process_start', original)
        self.config = dict(application=APPLICATION, guild=GUILD, owner=OWNER, projects=[dict(name='demo', path=str(self.project))])

    async def asyncTearDown(self):
        for bot in list(self.bots):
            await self.end(bot)
        await self.discord.stop()
        self.folder.cleanup()
        # Python 3.11 can lose a cancellation that arrives together with a result.
        # The loop would then wait for that task forever.
        while tasks := asyncio.all_tasks() - {asyncio.current_task()}:
            for task in tasks:
                task.cancel()
            await asyncio.wait(tasks, timeout=1)

    async def begin(self):
        environment = dict(PATH=os.environ['PATH'], HOME=str(self.home), CX_TEST_HOME=str(self.home), CX_TEST_SECRET=SECRET)
        rest = net.Rest(TOKEN, 'test', self.discord.base + '/api')
        rest.pause = .05
        bot = module.Bot(ROOT / 'tests' / 'fixtures' / 'discord-cx.py', self.data, rest, self.config, module.Store(self.data / 'discord'),
                         known_secrets=(TOKEN, SECRET), environment=environment, log=self.logs.append)
        bot.gateway = net.Gateway(TOKEN, rest, bot.event, self.logs.append)
        bot.gateway.backoff = .05
        bot.tasks = [asyncio.create_task(work) for work in (bot.gateway.run(), bot.menu_loop())]
        self.bots.append(bot)
        await self.until(lambda: bot.ready.is_set() and bot.store.state.get('menu_message'))
        return bot

    async def end(self, bot, crash=False):
        self.bots.remove(bot)
        if not crash:
            # READY can precede the first store lookup and history subprocesses.
            # Let those finish before tearing down the fixture event loop.
            if not bot.listed and bot.starting and not bot.starting.done():
                await asyncio.wait({bot.starting}, timeout=2)
            await bot.gateway.stop()
            await bot.shutdown()
        for task in [*bot.tasks, *bot.jobs]:
            task.cancel()
        if crash:  # The process is gone: nothing is saved or posted any more.
            for talk in bot.talks.values():
                for task in talk.tasks:
                    task.cancel()
                if talk.driver:
                    talk.driver.closing = True
                    talk.driver.process.kill()
                if talk.lock:
                    talk.lock.release()
            self.discord.drop()
        bot.rest.close()

    async def until(self, check, limit=15):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            value = check()
            if value:
                return value
            await asyncio.sleep(.02)
        raise AssertionError(f'Not reached. Log: {self.logs[-6:]}. Messages: { {k: self.discord.texts(k)[-6:] for k in self.discord.messages} }')

    def lines(self, name):
        try:
            return [json.loads(line) for line in (self.home / name).read_text().splitlines()]
        except FileNotFoundError:
            return []

    def rows(self, *rows):
        (self.home / 'rows.json').write_text(json.dumps([dict(dict(agent='claude', project='/workspace', updated=time.time() - 100, archived=False), **row) for row in rows]))

    def workflow(self, agent, status, *sessions, project='demo', issue=None):
        wid = str(uuid.uuid4())
        root = self.home / '.local/share/cx/environments' / project / 'workflows' / wid
        root.mkdir(parents=True)
        for path in (root, root.parent, root.parent.parent):
            path.chmod(0o700)
        state = dict(id=wid, status=status, brief=dict(platform=agent, task='local audit', github=dict(issue=issue)),
                     startingSession=self.ONE, sessions=[dict(agent=agent, id=identity, role=role) for identity, role in sessions])
        file = root / 'state.json'
        file.write_text(json.dumps(state))
        file.chmod(0o600)
        return root

    def native_start(self, agent, identity, cwd, archived=False, source=None):
        root = self.data / 'history' / agent
        if agent == 'codex':
            file = root / ('archived_sessions' if archived else 'sessions/2026/12/01') / f'rollout-2026-12-01T09-00-00-{identity}.jsonl'
            records = [dict(type='session_meta', payload=dict(id=identity, source=source or 'exec', originator='codex_exec', cwd=cwd))]
        else:
            file = root / 'projects' / 'fixture' / (identity + '.jsonl')
            records = [dict(type='progress')] * 49 + [dict(sessionId=identity, entrypoint=source or 'sdk-cli', cwd=cwd)]
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(''.join(json.dumps(row) + '\n' for row in records))
        return file

    async def talk(self, bot, prompt='hello', agent='claude', title=''):
        """Start a conversation through the form, as the owner does."""
        menu = bot.store.state['menu']
        index = str([name for name, _ in sorted(bot.accounts, key=lambda item: bot.accounts.index(item))].index(agent))
        known = set(bot.store.state['channels'])
        self.discord.submit(menu, f'start:{index}', dict(prompt=prompt, title=title))
        channel = await self.until(lambda: next(iter(set(bot.store.state['channels']) - known), None))
        await self.until(lambda: any(p['prompt'] == prompt and p['id'] == bot.talks[channel].record.get('id')
                                     for p in self.lines('prompts')))
        return channel

    async def quiet(self, bot, channel):
        await self.until(lambda: not bot.talks[channel].busy and not bot.talks[channel].pending and not bot.talks[channel].held and not bot.talks[channel].finishing
                         and not bot.talks[channel].looking)

    def launch(self, pid=None, started=None, ended=None, project=None, agent='claude', conversation=None):
        """The note that cx writes for a terminal session. The default is one that runs now."""
        pid, started = pid or os.getpid(), started or int(time.time())
        folder = self.data / 'conversations'
        folder.mkdir(mode=0o700, exist_ok=True)
        (folder / f'launch-{pid}-{started}.json').write_text(json.dumps(dict(
            agent=agent, project=str(project or self.project), account='work', pid=pid, started=started, conversation=conversation, ended=ended)))
        return pid, started

    def claude_record(self, key, content, role='user', stop='end_turn', **extra):
        return json.dumps(dict(type=role, uuid=str(key), sessionId=self.ONE,
                               timestamp=module.datetime.datetime.now(module.datetime.timezone.utc).isoformat(),
                               message=dict(role=role, content=content, stop_reason=stop), **extra)) + '\n'

    def find(self, channel, words):
        return next((m for m in self.discord.messages.get(channel, []) if words in (m.get('content') or '')), None)

    def tap(self, channel, words, label):
        message = self.find(channel, words)
        return self.discord.press(channel, next(b['custom_id'] for b in self.discord.buttons(message) if b['label'] == label))

    def answer(self, identity):
        return self.discord.callbacks.get(identity)


class Conversations(Case):
    async def test_new_conversation_from_the_menu(self):
        bot = await self.begin()
        category = self.discord.channels[bot.store.state['category']]
        everyone = next(item for item in category['permission_overwrites'] if item['id'] == GUILD)
        self.assertEqual(everyone['deny'], str(1 << 10))
        self.assertIn('new', [command['name'] for command in self.discord.commands])
        pressed = self.discord.press(bot.store.state['menu'], 'menu:new')
        shown = await self.until(lambda: self.answer(pressed))
        self.assertEqual(shown['data']['flags'], 64)
        self.assertEqual([o['label'] for o in shown['data']['components'][0]['components'][0]['options']], ['demo · Codex', 'demo · Claude'])
        chosen = self.discord.press(bot.store.state['menu'], 'create', ['1'])
        self.assertEqual((await self.until(lambda: self.answer(chosen)))['type'], 9)
        channel = await self.talk(bot, 'please test', title='Fix the Login Bug')
        await self.until(lambda: 'Echo: please test' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.assertEqual(self.discord.channels[channel]['name'], 'fix-the-login-bug')
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['please test'])
        self.assertEqual(self.lines('prompts')[0]['project'], str(self.project))
        flags = {m['content']: m['flags'] for m in self.discord.messages[channel] if m['author'].get('bot')}
        self.assertTrue(flags['First part.'] & module.SILENT)        # Progress is silent,
        self.assertFalse(flags['Echo: please test'] & module.SILENT)  # the final reply notifies.
        self.assertTrue(all(m['allowed_mentions'] == dict(parse=[]) for m in self.discord.messages[channel] if m['author'].get('bot')))
        await self.until(lambda: any(r.get('op') == 'rename' and r['value'] == 'Fix the Login Bug' for r in self.lines('history')))
        await self.until(lambda: any('Fix the Login Bug' in json.dumps(m.get('embeds')) or f'<#{channel}>' in json.dumps(m.get('embeds')) and 'new' not in json.dumps(m['embeds'])
                                     for m in self.discord.messages[bot.store.state['menu']]))
        status = next(m for m in self.discord.messages[channel] if 'steps' in m['content'])
        details = self.discord.press(channel, self.discord.buttons(status)[0]['custom_id'])
        self.assertIn('npm test', (await self.until(lambda: self.answer(details)))['data']['content'])
        # The assistant's process holds the lock, and a message is saved as sent before it goes out.
        driver = bot.talks[channel].driver
        held = {os.readlink(f'/proc/{driver.process.pid}/fd/{fd}') for fd in os.listdir(f'/proc/{driver.process.pid}/fd')}
        self.assertIn(str(bot.talks[channel].lock.path), held)
        original, saved = driver.deliver, []

        async def deliver(*values):
            saved.extend(entry['state'] for entry in json.loads((self.data / 'discord' / 'state.json').read_text())['channels'][channel]['pending'].values())
            await original(*values)

        driver.deliver = deliver
        # The next message goes to the same process and conversation.
        self.discord.write(channel, 'again')
        await self.until(lambda: 'Echo: again' in self.discord.texts(channel))
        self.assertEqual(len({p['id'] for p in self.lines('prompts')}), 1)
        self.assertEqual(saved, ['sent'])

    async def test_attachments_come_only_from_discord(self):
        bot = await self.begin()
        bot.cdn = self.discord.base + '/api/users/'
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        for address in ('http://169.254.169.254/latest', 'https://cdn.discordapp.com.example.com/x', self.discord.base + '/api/gateway/bot', 'file:///etc/hostname'):
            before = len(self.discord.requests)
            self.discord.write(channel, 'read this', attachments=[dict(filename='a.txt', size=5, content_type='text/plain', url=address)])
            await self.until(lambda: sum('unexpected address' in t for t in self.discord.texts(channel)) > 0 and not bot.talks[channel].pending)
            self.assertFalse(any(path == '/gateway/bot' for _, path, _ in self.discord.requests[before:]))
            self.discord.messages[channel].clear()
        self.assertEqual(len(self.lines('prompts')), 1)

    async def test_only_the_owner_is_served(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        before = len(self.lines('prompts'))
        self.discord.write(channel, 'from a stranger', user=STRANGER)
        self.discord.write(channel, 'from a webhook', webhook_id='77')
        self.discord.dispatch('MESSAGE_CREATE', dict(id=self.discord.snowflake(), channel_id=channel, guild_id='501', content='other server', author=dict(id=OWNER), type=0))
        self.discord.dispatch('MESSAGE_CREATE', dict(id=self.discord.snowflake(), channel_id='42', content='direct message', author=dict(id=OWNER), type=0))
        for identity in (self.discord.press(channel, 'stop:' + channel, user=STRANGER), self.discord.press(bot.store.state['menu'], 'menu:new', user=STRANGER)):
            self.assertIn('only works for its owner', (await self.until(lambda: self.answer(identity)))['data']['content'])
        self.discord.interact(3, dict(custom_id='start:0'), channel, guild='501')
        self.discord.interact(5, dict(custom_id='start:0', components=[dict(type=1, components=[dict(type=4, custom_id='prompt', value='from elsewhere')])]), channel, guild='501')
        self.discord.write(channel, 'from the owner')
        await self.until(lambda: 'Echo: from the owner' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')[before:]], ['from the owner'])
        self.assertEqual(sum(line['action'] == 'refused' for line in map(json.loads, (self.data / 'discord' / 'audit.jsonl').read_text().splitlines())), 4)
        self.assertEqual(len(bot.store.state['channels']), 1)

    async def test_question_answer_and_reused_button(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'ask a question')
        card = await self.until(lambda: next((m for m in self.discord.messages[channel] if 'Tea or coffee?' in m['content'] and m['components']), None))
        self.assertFalse(card['flags'] & module.SILENT)
        coffee = self.discord.buttons(card)[1]['custom_id']
        self.discord.press(channel, coffee)
        await self.until(lambda: 'You chose Coffee.' in self.discord.texts(channel))
        again = self.discord.press(channel, coffee)
        self.assertIn('no longer open', (await self.until(lambda: self.answer(again)))['data']['content'])
        await self.quiet(bot, channel)
        self.discord.write(channel, 'another question')
        await self.until(lambda: bot.open_question(channel))
        self.discord.write(channel, 'Water, please')
        await self.until(lambda: 'You chose Water, please.' in self.discord.texts(channel))
        self.assertEqual(len(self.lines('prompts')), 2)

    async def test_codex_approval_and_steering(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'question please', agent='codex')
        card = await self.until(lambda: next((m for m in self.discord.messages[channel] if 'Run a command' in m['content']), None))
        self.assertFalse(bot.talks[channel].driver.replying)
        self.assertIn('rm -rf build [redacted]', card['content'])
        self.discord.press(channel, next(b['custom_id'] for b in self.discord.buttons(card) if b['label'] == 'Deny'))
        await self.until(lambda: 'You chose decline.' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        details = {}
        self.assertFalse(await bot.release('codex', bot.talks[channel].driver.identity, details))
        self.assertEqual(details['reason'], 'reply')
        self.assertRegex(self.find(channel, 'sleep 60')['content'], r'^⏳ Working · started <t:\d+:R>\n> sleep 60$')
        self.discord.write(channel, 'also check this')
        await self.until(lambda: self.lines('steered') == ['also check this'])
        self.discord.press(channel, 'stop:' + channel)
        await self.until(lambda: any(t.startswith('⏹️ Stopped') for t in self.discord.texts(channel)))

    async def test_the_status_says_what_happens(self):
        bot = await self.begin()
        bot.show_presence = bot.gateway.show_presence
        first = self.discord.presence[0]
        self.assertEqual((first['status'], first['activities'][0]['type'], first['activities'][0]['state']), ('online', 4, 'Ready'))
        self.assertEqual(bot.activity(), ('online', 'Ready'))
        one = await self.talk(bot, 'ask a question', title='Private Title')
        await self.until(lambda: bot.open_question(one))
        two = await self.talk(bot, 'slow work', agent='codex')
        await self.until(lambda: self.find(two, 'sleep 60'))
        bot.workflows = [dict(running=True), dict(running=False)]
        self.assertEqual(bot.activity(), ('idle', '1 waiting for you · 1 working · 1 issue in progress'))
        await bot.show_presence(*bot.activity())
        await self.until(lambda: self.discord.presence[-1]['status'] == 'idle')
        self.assertNotIn('Private Title', json.dumps(self.discord.presence))
        # The words may change while the connection is gone.
        bot.gateway.presence = net.presence('online', 'changed meanwhile')
        self.discord.drop()
        await self.until(lambda: self.discord.presence[-1]['activities'][0]['state'] == 'changed meanwhile')
        self.assertEqual(self.discord.identified, 1)
        await bot.show_presence(*bot.activity())
        # Nothing types while the assistant waits for the owner.
        bot.talks[one].typing = 0
        await bot.talks[one]._progress(force=True)
        self.assertEqual(bot.talks[one].typing, 0)
        # The description holds no secrets.
        self.assertNotIn(SECRET, bot.topic(dict(bot.store.state['channels'][one], title='Use ' + SECRET)))
        # A new session starts with the current words.
        bot.gateway.session = None
        self.discord.drop()
        await self.until(lambda: self.discord.identified == 2)
        self.assertIn('waiting for you', self.discord.presence[-1]['activities'][0]['state'])

    async def test_agents_get_threads(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'use agents')
        await self.until(lambda: 'All checked.' in self.discord.texts(channel))
        thread = next(item for item in self.discord.channels.values() if item['type'] == 11)
        self.assertEqual((thread['name'], thread['parent_id']), ('🤖 Check the docs', channel))
        await self.until(lambda: thread.get('archived'))
        self.assertIn('The docs are fine.', self.discord.texts(thread['id']))
        self.assertNotIn('The docs are fine.', self.discord.texts(channel))

    async def test_secrets_and_long_replies(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'show the secret')
        await self.until(lambda: 'The token is [redacted] and [redacted]' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.discord.write(channel, 'long reply')
        message = await self.until(lambda: next((m for m in self.discord.messages[channel] if m.get('files')), None))
        self.assertEqual(list(message['files']), ['code-1.diff'])
        self.assertEqual(message['files']['code-1.diff'].count(b'+ line'), 500)
        everything = json.dumps([r for r in self.discord.requests if r[2]], ensure_ascii=False)
        for value in (TOKEN, SECRET, 'ghp_' + 'a' * 36):
            self.assertNotIn(value, everything)
        self.assertNotIn(TOKEN, '\n'.join(self.logs))


class Reliability(Case):
    async def test_dropped_connection_repeats_nothing(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        first = self.discord.write(channel, 'before')
        await self.until(lambda: 'Echo: before' in self.discord.texts(channel))
        self.discord.drop()
        self.discord.write(channel, 'while disconnected')
        await self.until(lambda: 'Echo: while disconnected' in self.discord.texts(channel))
        self.assertEqual(self.discord.identified, 1)
        self.assertEqual(len(self.discord.resumed), 1)
        # Discord may deliver an event twice.
        self.discord.dispatch('MESSAGE_CREATE', dict(first, guild_id=GUILD))
        self.discord.write(channel, 'after')
        await self.until(lambda: 'Echo: after' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'before', 'while disconnected', 'after'])

    async def test_crash_reports_an_unknown_outcome(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        await self.end(bot, crash=True)
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='user', text='slow work', at=time.time()), dict(id='2', role='assistant', text='Saved part', at=time.time() + 1),
                                                                 dict(id='3', role='assistant', text='Echo: hello', at=time.time() + 1)]))
        self.discord.write(channel, 'sent while offline')
        self.discord.write(channel, 'sent long ago', at=time.time() - 3600)
        old = self.discord.messages[channel].pop()
        await self.begin()
        await self.until(lambda: 'Echo: sent while offline' in self.discord.texts(channel))
        shown = '\n'.join(self.discord.texts(channel))
        self.assertIn('The outcome is unknown, so I did not send it again.', shown)
        await self.until(lambda: any('Saved part' in t for t in self.discord.texts(channel)))
        self.assertTrue(any('Interrupted by a restart' in t for t in self.discord.texts(channel)))
        self.assertEqual(sum('Echo: hello' in t for t in self.discord.texts(channel)), 1)  # Already shown before.
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'slow work', 'sent while offline'])
        self.assertTrue(old)

    async def test_old_message_needs_a_confirmation(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        bot.store.state['channels'][channel]['last'] = '1'
        self.discord.write(channel, 'an old request', at=time.time() - 3600)
        await self.until(lambda: any('while CX was offline' in t for t in self.discord.texts(channel)))
        self.assertEqual(len(self.lines('prompts')), 1)
        bot.store.state['channels'][channel]['last'] = str(int(bot.store.state['channels'][channel]['last']) - 1)
        self.discord.write(channel, 'a second request', at=time.time() - 3599)
        await self.until(lambda: self.find(channel, '> a second request'))
        talk = bot.talks[channel]
        self.assertTrue(await bot.release('claude', talk.driver.identity))
        self.assertEqual([entry['state'] for entry in talk.pending.values()], ['held', 'held'])
        # Each card still runs its own message, and only once.
        run = self.tap(channel, '> an old request', 'Run it')
        await self.until(lambda: 'Echo: an old request' in self.discord.texts(channel))
        self.discord.press(channel, next(b['custom_id'] for b in self.discord.buttons(self.find(channel, '> an old request')) if b['label'] == 'Run it'))
        await asyncio.sleep(.3)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'an old request'])
        self.assertIn('Running it now', self.answer(run)['data']['content'])
        self.tap(channel, '> a second request', 'Ignore')
        await self.until(lambda: not bot.talks[channel].pending)
        self.assertEqual(len(self.lines('prompts')), 2)

    async def test_waiting_messages_survive_a_stop_and_a_crash(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        expected = ['hello']
        for crash in (False, True):
            await bot.talks[channel].close()
            (self.home / 'slow-start').write_text('')
            before = len(self.lines('starts'))
            words = [f'first {crash}', f'second {crash}', f'third {crash}']
            for word in words:
                self.discord.write(channel, word)
            await self.until(lambda: len(self.lines('starts')) > before and len(bot.talks[channel].pending) == 3)
            await self.end(bot, crash=crash)
            self.assertEqual(bool(self.find(channel, 'Messages that it did not start yet run after the next start')), True)
            (self.home / 'slow-start').unlink()
            bot = await self.begin()
            await self.until(lambda: f'Echo: {words[-1]}' in self.discord.texts(channel))
            expected += words
            self.assertEqual([p['prompt'] for p in self.lines('prompts')], expected)
            await self.quiet(bot, channel)
            self.assertEqual(bot.talks[channel].pending, {})

    async def test_a_message_right_after_the_restart_is_safe(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.write(channel, 'slow work')
        await self.until(lambda: self.find(channel, 'sleep 60'))
        await self.end(bot, crash=True)
        order, original = [], module.end_container
        module.end_container = lambda pid, *_: order.append(len(self.lines('prompts')))
        try:
            self.discord.failures['GET /guilds/.*/channels'] = [503] * 12
            starting = asyncio.create_task(self.begin())
            await self.until(lambda: self.discord.sockets)
            self.discord.write(channel, 'quick one')
            bot = await starting
            await self.until(lambda: 'Echo: quick one' in self.discord.texts(channel))
        finally:
            module.end_container = original
        self.assertEqual(order, [2])  # The old assistant ended before the new prompt.
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'slow work', 'quick one'])
        self.assertEqual(sum('outcome is unknown' in t for t in self.discord.texts(channel)), 1)


class Outages(Case):
    async def test_one_unreadable_channel_does_not_stop_the_others(self):
        bot = await self.begin()
        closed, healthy = await self.talk(bot), await self.talk(bot, 'hello too')
        for channel in (closed, healthy):
            await self.quiet(bot, channel)
        bot.store.state['channels'][closed]['recover'] = dict(sent=time.time())
        bot.store.save()
        await self.end(bot)
        self.discord.failures[f'(GET|POST) /channels/{closed}/messages'] = [403] * 50
        bot = await self.begin()
        self.discord.write(healthy, 'still working?')
        await self.until(lambda: 'Echo: still working?' in self.discord.texts(healthy))

    async def test_a_post_that_always_fails_does_not_block_the_channel(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        stuck, module.STUCK = module.STUCK, .5
        original = self.discord.answer

        async def broken(method, target, headers, body):
            if method == 'POST' and b'Echo: poison' in body and b'reply.md' not in body:
                return 500, dict(message='Internal', code=0), {}
            return await original(method, target, headers, body)

        self.discord.answer = broken
        try:
            self.discord.write(channel, 'poison')
            await self.until(lambda: self.find(channel, 'could not show this part'))
            self.discord.write(channel, 'next one')
            await self.until(lambda: 'Echo: next one' in self.discord.texts(channel))
        finally:
            module.STUCK, self.discord.answer = stuck, original

    async def test_a_long_outage_loses_no_post(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        stuck, module.STUCK = module.STUCK, -1
        self.discord.failures['.*'] = [503] * 47  # All of Discord, not only this post.
        # Five tries for the post and five for each look. The outage ends during the fifth look.
        try:
            await bot.post(channel, 'after the outage', forever=True)
        finally:
            module.STUCK = stuck
        self.assertEqual(self.discord.failures['.*'], [])
        self.assertEqual(self.discord.texts(channel).count('after the outage'), 1)

    async def test_an_outage_can_end_while_the_bot_looks(self):
        bot = await self.begin()
        stuck, module.STUCK = module.STUCK, -1
        try:
            for failures in (1, 9):
                tries = []

                async def attempt():
                    tries.append(1)
                    if len(tries) <= failures:
                        raise net.DiscordError(503, None, 'Error')
                    return 'posted'

                if failures == 1:
                    self.assertEqual(await bot.patiently(attempt, True), 'posted')
                else:  # Discord works, but never takes this request.
                    with self.assertRaises(net.DiscordError):
                        await bot.patiently(attempt, True)
                self.assertEqual(len(tries), 2)
        finally:
            module.STUCK = stuck

    async def test_no_second_post_without_a_look(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        limit, module.NONCE_VALID = module.NONCE_VALID, 0
        tries, looks = [], []

        async def attempt():
            tries.append(1)
            self.assertEqual(len(tries), 1)
            raise net.Uncertain('no answer')  # It arrived, but the bot cannot know.

        async def delivered(began):
            looks.append(1)
            if len(looks) < 4:
                raise ConnectionError('still offline')
            return dict(id='1')

        try:
            self.assertEqual(await bot.patiently(attempt, True, delivered), dict(id='1'))
        finally:
            module.NONCE_VALID = limit
        self.assertEqual((len(tries), len(looks)), (1, 4))

    async def test_a_failed_catch_up_keeps_the_prompt(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        identity, now = bot.store.state['channels'][channel]['id'], time.time()
        self.launch(4000001, int(now), int(now) + 9, conversation=identity)
        long = 'x' * 1000
        (self.home / 'messages.json').write_text(json.dumps([dict(id=str(i), role='user', text=f'desk {i} {long}', at=now + 2 + i) for i in range(3)]))
        patience, module.PATIENCE = module.PATIENCE, .2
        original, posts = self.discord.answer, []

        async def failing(method, target, headers, body):
            if method == 'POST' and b'desk 1' in body:
                return 503, dict(message='Unavailable', code=0), {}
            return await original(method, target, headers, body)

        self.discord.answer = failing
        try:
            self.discord.write(channel, 'the prompt')
            await self.until(lambda: 'Echo: the prompt' in self.discord.texts(channel))
        finally:
            module.PATIENCE, self.discord.answer = patience, original
        self.assertFalse(self.find(channel, 'was not sent'))
        # The rest follows with the next opening, and nothing appears twice.
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        self.discord.write(channel, 'the next prompt')
        await self.until(lambda: 'Echo: the next prompt' in self.discord.texts(channel))
        texts = '\n'.join(self.discord.texts(channel))
        self.assertEqual([texts.count(f'desk {i}') for i in range(3)], [1, 1, 1])

    async def test_a_channel_that_cannot_be_deleted_stays_usable(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        patience, module.PATIENCE = module.PATIENCE, .2
        self.discord.failures[f'DELETE /channels/{channel}'] = [503] * 200
        try:
            self.discord.command(channel, 'close')
            await asyncio.sleep(1.5)
        finally:
            module.PATIENCE = patience
        self.discord.failures.clear()
        self.assertIn(channel, bot.store.state['channels'])
        self.discord.write(channel, 'still here')
        await self.until(lambda: 'Echo: still here' in self.discord.texts(channel))

    async def test_an_outage_delays_replies_and_questions(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        for prompt, words in (('after the outage', 'Echo: after the outage'), ('a question', 'Tea or coffee?')):
            self.discord.write(channel, prompt)
            self.discord.outage = True
            await self.until(lambda: any(p['prompt'] == prompt for p in self.lines('prompts')))
            await asyncio.sleep(1.5)
            self.assertFalse(self.find(channel, words))
            self.discord.outage = False
            await self.until(lambda: self.find(channel, words))
        await self.until(lambda: bot.open_question(channel))
        self.tap(channel, 'Tea or coffee?', 'Tea')
        await self.until(lambda: 'You chose Tea.' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        await self.until(lambda: not any('Working' in t for t in self.discord.texts(channel)))
        self.assertEqual(self.discord.texts(channel).count('Echo: after the outage'), 1)

    async def test_return_while_discord_retries_a_finished_reply(self):
        bot = await self.begin()
        for agent in ('claude', 'codex'):
            channel = await self.talk(bot, 'hello ' + agent, agent)
            await self.quiet(bot, channel)
            talk = bot.talks[channel]
            before = len(self.discord.texts(channel))
            self.discord.write(channel, 'during outage')
            self.discord.outage = True
            try:
                await self.until(lambda: talk.finishing and not talk.refusal())
                self.assertFalse(self.find(channel, 'Echo: during outage'))
                self.assertTrue(await bot.release(agent, talk.driver.identity))
                self.assertIsNone(talk.driver)
            finally:
                self.discord.outage = False
            await self.quiet(bot, channel)
            replies = [t for t in self.discord.texts(channel)[before:] if t in ('First part.', 'Echo: during outage')]
            self.assertEqual(replies, ['First part.', 'Echo: during outage'])

    async def test_return_during_typed_answer_card_edit(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'a question')
        talk = bot.talks[channel]
        token = await self.until(lambda: bot.open_question(channel))
        card = bot.cards[token]
        await self.until(lambda: card['message'])  # The user answers a question that is on the screen.
        editing, resume = asyncio.Event(), asyncio.Event()
        edit = bot.edit

        async def delayed(channel, message, *args, **kwargs):
            if message == card['message']:
                editing.set()
                await resume.wait()
            return await edit(channel, message, *args, **kwargs)

        with mock.patch.object(bot, 'edit', delayed):
            self.discord.write(channel, 'Water')
            try:
                await self.until(editing.is_set)
                await self.quiet(bot, channel)
                self.assertTrue(await bot.release('claude', talk.driver.identity))
            finally:
                resume.set()
        self.assertEqual(self.discord.texts(channel).count('You chose Water.'), 1)

    async def test_a_failed_answer_is_not_shown_as_delivered(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'question please', agent='codex')
        await self.until(lambda: self.find(channel, 'Run a command'))

        async def broken(*_):
            raise module.DriverError('The assistant is not running')

        bot.talks[channel].driver.decide = broken
        self.tap(channel, 'Run a command', 'Allow once')
        await self.until(lambda: self.find(channel, 'did not get this answer'))

    async def test_stop_ends_an_assistant_that_does_not_react(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'stubborn work')
        await self.until(lambda: self.find(channel, 'ignore everything'))
        wait, module.STOP_WAIT = module.STOP_WAIT, 1
        try:
            self.discord.press(channel, 'stop:' + channel)
            await self.until(lambda: self.find(channel, 'did not react'))
        finally:
            module.STOP_WAIT = wait
        await self.until(lambda: self.find(channel, '⏹️ Stopped after'))
        self.discord.write(channel, 'run something in the background')
        await self.until(lambda: self.find(channel, 'Still running in the background'))
        self.assertTrue(bot.talks[channel].busy)
        self.tap(channel, 'Still running in the background', 'Stop it')
        await self.until(lambda: self.find(channel, 'background work was ended') and not self.find(channel, 'Still running in the background'))
        self.discord.write(channel, 'and on')
        await self.until(lambda: 'Echo: and on' in self.discord.texts(channel))

    async def test_startup_continues_after_errors(self):
        self.discord.failures['PUT /applications/.*'] = [403]
        self.discord.failures['GET /guilds/.*/channels'] = [503] * 12
        bot = await self.begin()
        self.assertEqual(bot.trouble, '')
        self.assertTrue(any('not ready yet' in line for line in self.logs) and any('slash commands' in line for line in self.logs))
        await self.talk(bot)

    async def test_missed_messages_behind_many_posts(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await self.end(bot)
        self.discord.write(channel, 'the early one')
        for index in range(230):
            self.discord.messages[channel].append(dict(id=self.discord.snowflake(), content=f'post {index}', author=dict(id='900', bot=True), type=0))
        bot = await self.begin()
        await self.until(lambda: 'Echo: the early one' in self.discord.texts(channel))

    async def test_many_files_and_forwarded_messages(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'send files')
        await self.until(lambda: sum(len(m.get('files') or {}) for m in self.discord.messages[channel]) == 13)
        self.assertTrue(all(len(m.get('files') or {}) <= 10 for m in self.discord.messages[channel]))
        await self.quiet(bot, channel)
        self.discord.write(channel, '', message_snapshots=[dict(message=dict(content='from elsewhere'))])
        await self.until(lambda: self.find(channel, 'cannot read forwarded messages'))
        self.assertEqual(len(self.lines('prompts')), 1)


class Restarts(Case):
    async def test_a_long_reply_is_recovered_in_full(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        reply = 'Beginning. ' + 'word ' * 700 + '\n\n```diff\n' + '+ line\n' * 400 + '```\n\nThe very end.'
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='assistant', text=reply, at=time.time() + 5)]))
        bot.store.state['channels'][channel]['pending'] = {'1': dict(content='x', attachments=[], at=time.time(), state='answered')}
        bot.store.save()
        await self.end(bot, crash=True)
        bot = await self.begin()
        await self.until(lambda: self.find(channel, 'The very end.'))
        self.assertTrue(any(m.get('files') for m in self.discord.messages[channel]))
        self.assertEqual(next(r for r in self.lines('history') if r['op'] == 'messages')['size'], 200000)

    async def test_missed_messages_come_before_live_ones(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await self.end(bot)
        self.discord.write(channel, 'written before')
        self.discord.failures['GET /guilds/.*/channels'] = [503] * 12
        starting = asyncio.create_task(self.begin())
        await self.until(lambda: self.discord.sockets)
        self.discord.write(channel, 'written during the start')
        bot = await starting
        await self.until(lambda: 'Echo: written during the start' in self.discord.texts(channel))
        # The same after a session that Discord did not keep.
        await self.quiet(bot, channel)
        original = bot.missed

        async def slowly():
            await original()
            self.discord.write(channel, 'live again')  # After the older messages were read.
            await asyncio.sleep(.3)

        bot.missed = slowly
        sockets, self.discord.sockets = self.discord.sockets, []
        self.discord.write(channel, 'in the gap')
        bot.gateway.session = None
        sockets[0].transport.abort()
        await self.until(lambda: 'Echo: live again' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'written before', 'written during the start', 'in the gap', 'live again'])

    async def test_server_errors_delay_a_reply(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        bot.rest.pause = .01
        self.discord.failures[f'POST /channels/{channel}/messages'] = [503, 502, 500] * 12
        self.discord.write(channel, 'bad weather')
        await self.until(lambda: 'Echo: bad weather' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.assertEqual(self.discord.texts(channel).count('Echo: bad weather'), 1)

    async def test_a_reply_that_was_never_posted_comes_after_the_restart(self):
        for crash in (True, False):
            bot = await self.begin()
            channel = await self.talk(bot, f'hello {crash}')
            await self.quiet(bot, channel)
            self.discord.write(channel, 'say it')
            self.discord.outage = True
            await self.until(lambda: any(e['state'] == 'answered' for e in bot.talks[channel].pending.values()))
            (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='assistant', text='Echo: say it', at=time.time())]))
            await self.end(bot, crash=crash)
            self.discord.outage = False
            bot = await self.begin()
            await self.until(lambda: self.find(channel, 'could not be sent before') and any('Echo: say it' in t for t in self.discord.texts(channel)))
            self.assertFalse(self.find(channel, 'outcome is unknown'))
            await self.end(bot)

    async def test_a_late_repost_looks_first(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        limit, module.NONCE_VALID = module.NONCE_VALID, 0
        original, calls = self.discord.answer, []

        async def unlucky(method, target, headers, body):
            answer = await original(method, target, headers, body)
            if method == 'POST' and target.endswith('/messages'):
                calls.append(target)
                self.discord.nonces.clear()  # The nonce is forgotten after some minutes.
                return (None, None, {}) if len(calls) < 6 else answer
            return answer

        attempts, bot.rest.request = bot.rest.request, None

        async def once(*values, **options):
            return await attempts(*values, **dict(options, attempts=1))

        bot.rest.pool.clear()
        bot.rest.request, self.discord.answer = once, unlucky
        try:
            await bot.post(channel, 'only once, please')
        finally:
            module.NONCE_VALID, self.discord.answer = limit, original
        self.assertEqual(self.discord.texts(channel).count('only once, please'), 1)

    async def test_a_crash_before_the_follow_up_is_reported(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.write(channel, 'work with a follow-up')
        await self.until(lambda: any(p['prompt'].startswith('work') for p in self.lines('prompts')))
        bot.talks[channel].pending['1'] = dict(content='steered', attachments=[], at=time.time(), state='sent')
        await self.until(lambda: 'First answer.' in self.discord.texts(channel))
        await self.until(lambda: self.find(channel, 'may not have been read'))
        self.assertIn('1', bot.talks[channel].pending)

    async def test_input_waits_for_the_recovery(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await bot.talks[channel].shutdown()
        bot.recovered.clear()
        talk = bot.talks[channel] = module.Talk(bot, channel)
        talk.accept(self.discord.snowflake(), 'too early')
        await asyncio.sleep(.3)
        self.assertEqual(len(self.lines('prompts')), 1)
        bot.recovered.set()
        await self.until(lambda: len(self.lines('prompts')) == 2)

    async def test_a_channel_deleted_during_the_recovery(self):
        bot = await self.begin()
        one, two = await self.talk(bot), await self.talk(bot, 'hello two')
        for channel in (one, two):
            await self.quiet(bot, channel)
            self.discord.write(channel, 'slow work')
            await self.until(lambda: self.find(channel, 'sleep 60'))
        await self.end(bot, crash=True)
        original = module.end_container

        def deleting(*_):
            if one in self.discord.channels:
                self.discord.channels.pop(one)
                self.discord.dispatch('CHANNEL_DELETE', dict(id=one, guild_id=GUILD))
                time.sleep(.3)

        module.end_container = deleting
        try:
            bot = await self.begin()
        finally:
            module.end_container = original
        self.assertEqual(set(bot.store.state['channels']), {two})
        self.assertTrue(self.find(two, 'outcome is unknown'))


class Endings(Case):
    async def test_the_launcher_keeps_the_lock_when_the_bot_dies(self):
        for agent in ('claude', 'codex'):
            environment = dict(PATH=os.environ['PATH'], HOME=str(self.home), CX_TEST_HOME=str(self.home))
            events = []

            async def emit(*event):
                events.append(event)

            driver = DRIVERS[agent](ROOT / 'tests' / 'fixtures' / 'discord-cx.py', self.project, 'work', emit, environment=environment)
            lock = ConversationFile(self.data, agent, driver.identity)
            lock.acquire('discord', self.project, 'work')
            await driver.start(keep=[lock.fd])
            if not agent == 'claude':
                lock.adopt(driver.identity)
            lock.release()  # What the end of the bot process does.
            other = ConversationFile(self.data, agent, driver.identity)
            self.assertTrue(other.locked())
            ended, original = [], conversation.end_container
            conversation.end_container = lambda *values: ended.append(values)
            driver.process.stdin.close = lambda: None  # An assistant that ignores the end of its input.
            await driver.close(force=True)
            conversation.end_container = original
            self.assertEqual([values[0] for values in ended], [driver.process.pid])
            await self.until(lambda: not other.locked())
        # A Codex turn can be over before its start is confirmed.
        driver.closing, driver.identity = False, str(uuid.uuid4())

        async def rpc(_method, _params, _timeout=0):
            await driver.message(dict(method='turn/started', params=dict(threadId=driver.identity, turn=dict(id='quick'))))
            await driver.message(dict(method='turn/completed', params=dict(threadId=driver.identity, turn=dict(id='quick', status='completed'))))
            return dict(turn=dict(id='quick'))

        driver.rpc = rpc
        await driver.prompt('hi')
        self.assertIsNone(driver.turn)
        self.assertFalse(driver.active)

    async def test_stopping_closes_conversations_together(self):
        bot = await self.begin()
        for index in range(4):
            channel = await self.talk(bot, f'prompt {index}')
            await self.quiet(bot, channel)
            driver = bot.talks[channel].driver
            original = driver.close

            async def slowly(force=False, wait=15, original=original):
                await asyncio.sleep(1)
                await original(force, wait)

            driver.close = slowly
        began = time.monotonic()
        await self.end(bot)
        self.assertLess(time.monotonic() - began, 3.5)

    async def test_limits_failures_and_lost_replies(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        messages = f'POST /channels/{channel}/messages'
        self.discord.limits[messages] = [.2, .1]
        self.discord.failures[messages] = [502]
        self.discord.lost_replies.add(messages)
        self.discord.write(channel, 'bumpy road')
        await self.until(lambda: 'Echo: bumpy road' in self.discord.texts(channel), 30)
        await self.quiet(bot, channel)
        self.assertEqual(self.discord.texts(channel).count('Echo: bumpy road'), 1)
        self.assertEqual(self.discord.texts(channel).count('First part.'), 2)  # Once per turn.
        texts, original = len(self.discord.messages[channel]), self.discord.answer
        lost = set()

        async def forgetful(method, target, headers, body):
            answer = await original(method, target, headers, body)
            if method == 'POST' and target.endswith('/messages') and json.loads(body)['nonce'] not in lost:
                lost.add(json.loads(body)['nonce'])
                return None, None, {}
            return answer

        self.discord.answer = forgetful
        self.discord.write(channel, 'every reply is lost')
        await self.until(lambda: 'Echo: every reply is lost' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.discord.answer = original
        self.assertEqual(len(self.discord.messages[channel]) - texts, 4, self.discord.texts(channel)[texts:])
        # A lost reply while creating a channel must not create a second one.
        self.discord.lost_replies.add(f'POST /guilds/{GUILD}/channels')
        await self.talk(bot, title='Only Once')
        self.assertEqual(sum(item['name'] == 'only-once' for item in self.discord.channels.values()), 1)

    async def test_assistant_that_cannot_start_or_dies(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.write(channel, 'crash now')
        await self.until(lambda: any('stopped with an error' in t for t in self.discord.texts(channel)))
        await self.until(lambda: not bot.talks[channel].driver)
        (self.home / 'refuse').write_text('')
        self.discord.write(channel, 'hello?')
        await self.until(lambda: any('could not start' in t and 'image is missing' in t and 'was not sent' in t for t in self.discord.texts(channel)))
        (self.home / 'refuse').unlink()
        self.discord.write(channel, 'better now')
        await self.until(lambda: 'Echo: better now' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['hello', 'crash now', 'better now'])
        # An idle assistant that ends is reported too, and the next message works.
        await self.quiet(bot, channel)
        bot.talks[channel].driver.process.kill()
        await self.until(lambda: any('The assistant ended.' in t for t in self.discord.texts(channel)))
        self.discord.write(channel, 'still there?')
        await self.until(lambda: 'Echo: still there?' in self.discord.texts(channel))

    async def test_stopping_starts_nothing_new(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        talk = bot.talks[channel]
        await talk.close()
        original, begun = talk.ensure, asyncio.Event()

        async def slowly():
            begun.set()
            await original()

        talk.ensure = slowly
        self.discord.write(channel, 'one')
        self.discord.write(channel, 'two')
        await begun.wait()
        await self.end(bot)
        self.assertIsNone(talk.driver)
        self.assertFalse(ConversationFile(self.data, 'claude', bot.store.state['channels'][channel]['id']).locked())
        self.assertTrue(all(task.done() or task.cancelling() for task in talk.tasks))
        prompts = len(self.lines('prompts'))
        await asyncio.sleep(.5)
        self.assertEqual(len(self.lines('prompts')), prompts)

    async def test_stopping_during_a_turn_starts_no_history_commands(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'ask a question', title='Private Title')
        await self.until(lambda: bot.open_question(channel))
        talk = bot.talks[channel]
        # An interrupted turn can finish inside close(), before shutdown
        # cancels the event task. Deliver it there without racing the driver.
        close = talk.close

        async def finish_turn(force):
            await talk._done(dict(status='interrupted', finished=list(talk.pending)))
            await close(force=force)

        talk.close = finish_turn
        with mock.patch.object(bot, 'sync_title') as rename, mock.patch.object(bot, 'refresh') as refresh:
            await self.end(bot)
            rename.assert_not_called()
            refresh.assert_not_called()
        self.assertEqual(talk.record['title'], 'Private Title')
        self.assertTrue(talk.record['untitled'])

    async def test_stopping_cuts_open_requests(self):
        silent = await asyncio.start_server(lambda reader, writer: asyncio.sleep(60), '127.0.0.1', 0)
        rest = net.Rest(TOKEN, base=f'http://127.0.0.1:{silent.sockets[0].getsockname()[1]}')
        request = asyncio.create_task(rest.request('GET', '/gateway/bot'))
        await self.until(lambda: rest.open)
        await asyncio.sleep(.1)
        began = time.monotonic()
        rest.close()
        with self.assertRaises(ConnectionError):
            await request
        self.assertLess(time.monotonic() - began, 3)
        silent.close()

    async def test_gateway_keeps_its_place(self):
        rest = net.Rest(TOKEN, base=self.discord.base + '/api')

        async def refuse(name, _data):
            if name == 'MESSAGE_CREATE':
                raise net.Closed(4000)

        gateway = net.Gateway(TOKEN, rest, refuse)
        gateway.sequence = 5
        with self.assertRaises(net.Closed):
            await gateway._dispatch(dict(t='MESSAGE_CREATE', s=6, d={}))
        self.assertEqual(gateway.sequence, 5)  # Discord sends the event again.
        await gateway._dispatch(dict(t='CHANNEL_UPDATE', s=7, d={}))
        self.assertEqual(gateway.sequence, 7)
        for code, kept in ((4000, True), (1006, True), (4008, True), (1000, False), (4007, False), (4009, False)):
            async def closed():
                gateway.stopping = True
                raise net.Closed(code)

            gateway.session, gateway.stopping, gateway._connection = 'kept', False, closed
            await gateway.run()
            self.assertEqual(gateway.session == 'kept', kept, code)

    async def test_rejected_token_and_intents_stop_the_bot(self):
        for code in (4004, 4014):
            async def closed(_url):
                raise net.Closed(code)
            gateway = net.Gateway(TOKEN, net.Rest(TOKEN, base=self.discord.base + '/api'), None, connect=closed)
            with self.assertRaisesRegex(net.Fatal, 'token|Intent'):
                await gateway.run()
        with self.assertRaises(net.Fatal):
            await net.Rest('wrong', base=self.discord.base + '/api').request('GET', '/gateway/bot')
        for address in ('http://example.com', 'https://discord.com.example.com/api/v10', 'http://127.0.0.1@example.com/'):
            with self.assertRaises(ValueError):
                net.Rest(TOKEN, base=address)


class Menu(Case):
    async def computer_channels(self):
        rows = [dict(agent=agent, id=identity, name='Before') for agent, identity in
                (('codex', self.ONE), ('claude', self.TWO))]
        for row in rows:
            ConversationFile(self.data, row['agent'], row['id']).note(str(self.project), 'work')
        self.rows(*rows)
        bot = await self.begin()
        await self.until(lambda: len(bot.rows) == 2)
        channels = [(await bot.open_channel(row['agent'], str(self.project), 'work', identity=row['id'], title='Before'))[0]
                    for row in rows]
        return bot, rows, channels

    async def test_computer_changes_are_batched_and_idle_does_not_list(self):
        bot, rows, channels = await self.computer_channels()
        before = self.lines('history')
        for _ in range(10):
            bot.sync_changes()
        self.assertIsNone(bot.sync_job)
        for row in rows:
            await bot.history('rename', agent=row['agent'], id=row['id'], value='After')
        self.discord.failures[f'PATCH /channels/{channels[0]}'] = [403]
        bot.tasks.append(asyncio.create_task(bot.look_loop()))
        await self.until(lambda: all(self.discord.channels[c]['name'] == 'after' for c in channels), limit=10)
        self.assertEqual(len([r for r in self.lines('history')[len(before):] if r['op'] == 'list']), 1)
        for row in rows:
            await bot.history('archive', agent=row['agent'], id=row['id'])
        await self.until(lambda: not bot.store.state['channels'], limit=10)
        self.assertFalse(bot.visible())
        bot.view['archived'] = True
        self.assertEqual(len(bot.visible()), 2)
        await self.end(bot)
        for row in rows:
            await bot.history('restore', agent=row['agent'], id=row['id'])
        bot = await self.begin()
        await self.until(lambda: len(bot.visible()) == 2)
        self.assertEqual(bot.store.state['channels'], {})
        self.assertTrue(all(c not in self.discord.channels for c in channels))

    async def test_computer_archive_waits_and_rechecks_after_answers(self):
        bot = await self.begin()
        for agent in ('codex', 'claude'):
            channel = await self.talk(bot, 'a question', agent)
            words, choice = ('Run a command', 'Allow once') if agent == 'codex' else ('Tea or coffee?', 'Tea')
            await self.until(lambda: self.find(channel, words))
            talk = bot.talks[channel]
            key = dict(agent=agent, id=talk.record['id'])
            await bot.history('archive', **key)
            await bot.refresh()
            self.assertIn(channel, bot.deferred)
            await bot.history('restore', **key)
            self.tap(channel, words, choice)
            await self.until(lambda: self.find(channel, 'You chose'))
            await self.quiet(bot, channel)
            bot.sync_changes()
            await self.until(lambda: channel not in bot.deferred)
            self.assertIn(channel, self.discord.channels)
            self.assertIsNotNone(talk.driver)
            await bot.history('archive', **key)
            talk.pending['held'] = dict(state='held')
            await bot.refresh()
            self.assertIn(channel, bot.deferred)
            talk.settle('held')
            await self.until(lambda: bot.sync_job.done())
            bot.sync_changes()
            await self.until(lambda: channel not in self.discord.channels)
            self.assertIsNone(talk.driver)

    async def test_computer_deletion_retries_children_and_cards_after_restart(self):
        bot, rows, channels = await self.computer_channels()
        board, workflow = await bot.board(), str(uuid.uuid4())
        card = await bot.post(board, 'Child workflow')
        bot.store.state['workflows'][workflow] = dict(channel=board, message=card['id'], ended=True)
        bot.store.save()
        self.rows()
        for key in ['workflow-'+workflow, *(r['agent']+'-'+r['id'] for r in rows)]:
            (bot.store.root/('deleted-'+key)).touch(mode=0o600)
        self.discord.failures['DELETE /channels/.*'] = [403, 503, 403]
        bot.sync_changes()
        await bot.sync_job
        self.assertEqual(len(list(bot.store.root.glob('deleted-*'))), 3)
        self.assertNotIn('· new', str(bot.menu()))
        self.assertFalse(bot.visible())
        await bot.poll_workflows()
        await self.end(bot)
        bot = await self.begin()
        await self.until(lambda: not list(bot.store.root.glob('deleted-*')))
        self.assertFalse(bot.store.state['workflows'])
        self.assertTrue(all(c not in self.discord.channels for c in channels))
        self.assertNotIn('Child workflow', self.discord.texts(board))

    async def test_archive_before_gateway_resume(self):
        await self.archive_during_reconnect(resume=True)

    async def test_archive_before_new_session_reads_messages(self):
        await self.archive_during_reconnect(resume=False)

    async def archive_during_reconnect(self, resume):
        bot, rows, channels = await self.computer_channels()
        proceed = asyncio.Event()
        original = bot.gateway.connect if resume else bot.missed

        async def delayed(*args):
            await proceed.wait()
            return await original(*args)

        if resume:
            bot.gateway.connect = delayed
        else:
            bot.gateway.session = None
            bot.missed = delayed
        self.discord.drop()
        if resume:
            await self.until(lambda: not bot.gateway.connected)
        else:
            await self.until(lambda: bot.gateway.connected and not bot.caught_up)
        for channel in channels:
            self.discord.write(channel, 'during the outage')
        for row in rows:
            await bot.history('archive', agent=row['agent'], id=row['id'])
        await bot.refresh()  # REST still works.
        self.assertTrue(all(c in self.discord.channels for c in channels))
        proceed.set()
        await self.until(lambda: all('Echo: during the outage' in self.discord.texts(c) for c in channels))
        bot.tasks.append(asyncio.create_task(bot.look_loop()))
        await self.until(lambda: not bot.store.state['channels'])
        self.assertCountEqual([p['id'] for p in self.lines('prompts')], [self.ONE, self.TWO])

    async def test_archive_during_downtime_and_retry_after_refusal(self):
        bot, rows, channels = await self.computer_channels()
        await self.end(bot)
        self.rows(*(dict(row, archived=True) for row in rows))
        self.discord.failures['DELETE /channels/.*'] = [403, 403]
        bot = await self.begin()
        await self.until(lambda: bot.retry_at)
        self.assertTrue(all(c in self.discord.channels for c in channels))
        # An old failed archive must not win over a subsequent restore.
        await bot.history('restore', agent='claude', id=self.TWO)
        bot.tasks.append(asyncio.create_task(bot.look_loop()))
        await self.until(lambda: channels[0] not in self.discord.channels, limit=10)
        self.assertIn(channels[1], self.discord.channels)
        self.assertEqual([row['id'] for row in bot.visible()], [self.TWO])

    async def test_missing_from_one_account_or_an_incomplete_read_is_not_deletion(self):
        bot, rows, channels = await self.computer_channels()
        with mock.patch.object(bot, '_history_locked', return_value=dict(rows=[dict(rows[0], archived=True), {}])):
            with self.assertRaises(conversation.DriverError):
                await bot.refresh()
        self.assertEqual(len(bot.visible()), 2)
        self.rows()
        await bot.refresh()
        self.assertEqual(len(bot.visible()), 2)
        bot.accounts = [('codex', 'other'), ('claude', 'other')]
        (self.home/'confirm-absent').touch()
        await bot.refresh()
        self.assertFalse(bot.missing)
        self.assertTrue(all(c in self.discord.channels for c in channels))

    async def test_deferred_claude_deletion_without_a_discord_receipt(self):
        history = self.data / 'history/claude'
        transcript = history / 'projects/demo' / (self.ONE + '.jsonl')
        transcript.parent.mkdir(parents=True)
        transcript.write_text('{}\n')
        (history / 'cx-live').mkdir()
        (history / 'cx-live/other.json').write_text('{}')
        self.known(self.ONE).release()
        bot = await self.begin()

        async def backend(op, **values):
            process = await asyncio.create_subprocess_exec(
                'node', ROOT / 'container/cx-session-menu.mjs',
                env=dict(PATH=os.environ['PATH'], CX_SESSION_CLAUDE_HISTORY=str(history)),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            output, _ = await process.communicate(json.dumps(dict(values, op=op)).encode())
            self.assertEqual(process.returncode, 0, output)
            return json.loads(output)

        with mock.patch.object(bot, '_history_locked', backend):
            await bot.refresh()
            channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
            self.assertEqual([row['id'] for row in bot.visible()], [self.ONE])
            # The host stops before it can publish the Discord receipt.
            result = await backend('remove', agent='claude', id=self.ONE)
            self.assertTrue(result['deferred'])
            bot.tasks.append(asyncio.create_task(bot.look_loop()))
            await self.until(lambda: channel not in self.discord.channels, limit=10)
            self.assertFalse(bot.visible())
            self.assertTrue(transcript.exists())

    async def test_missing_conversations_need_two_complete_exact_checks(self):
        bot, rows, channels = await self.computer_channels()
        self.config['projects'] = []
        self.rows()
        await bot.refresh()
        self.assertFalse(bot.missing)
        self.config['projects'] = [dict(name='demo', path=str(self.project))]
        self.rows(*(dict(row, internal=True, archived=True) for row in rows))
        await bot.refresh()
        self.assertFalse(bot.missing)
        self.rows()
        await bot.refresh()  # Incomplete list, no exact check.
        self.assertFalse(bot.missing)
        with mock.patch.object(bot, '_history_locked', side_effect=conversation.DriverError('unreadable')):
            with self.assertRaises(conversation.DriverError):
                await bot.refresh()
        fresh, _ = await bot.open_channel('claude', str(self.project), 'work')
        bot.talks[fresh].record['id'] = str(uuid.uuid4())
        (self.home/'confirm-absent').touch()
        await bot.refresh()
        await bot.refresh()
        self.assertEqual(len(bot.missing), 2)
        self.assertTrue(all(c in self.discord.channels for c in channels))
        self.assertNotIn(channels[0], str(bot.menu()))
        bot.tasks.append(asyncio.create_task(bot.look_loop()))
        await self.until(lambda: all(c not in self.discord.channels for c in channels), limit=10)
        self.assertIn(fresh, self.discord.channels)

    async def test_workflow_visibility_and_ownership(self):
        self.config['unknown'] = True
        records = []
        for agent in ('claude', 'codex'):
            records.append(dict(agent=agent, id=self.ONE, name='My launch'))
            self.native_start(agent, self.ONE, '/workspace')
            ConversationFile(self.data, agent, self.ONE).note(str(self.project), 'work')
            running = self.workflow(agent, 'running', (self.TWO, 'coordinator'), issue=42)
            records.append(dict(agent=agent, id=self.TWO, name='Coordinator'))
            self.native_start(agent, self.TWO, '/workspace')  # Exact session outside the worktree.
            worker = str(uuid.uuid4())
            records.append(dict(agent=agent, id=worker, name='Worker', archived=True))
            self.native_start(agent, worker, f'/cx-env/workflows/{running.name}/worktree', archived=True)
            foreign = str(uuid.uuid4())
            self.workflow(agent, 'completed', (foreign, 'reviewer'), project='private', issue=888)
            records.append(dict(agent=agent, id=foreign, name='Private'))
            ConversationFile(self.data, agent, foreign).note(str(self.project), 'work')  # Earlier incorrect guess.
        self.rows(*records)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        menu = bot.store.state['menu']
        self.assertEqual([row['name'] for row in bot.visible()], ['My launch'] * 2)
        self.assertIn('2 workflow conversations hidden', bot.menu()['embeds'][0]['footer']['text'])
        self.assertIn('Show workflows', str(bot.menu()))
        self.assertIn('2 hidden by workflow project conflicts', str(bot.menu()))
        self.assertIn('2 hidden by workflow project conflicts', str(bot.status()['reasons']))
        self.assertIn('2 workflow conversations hidden', str(bot.status()['reasons']))
        self.discord.press(menu, 'menu:workflows')
        await self.until(lambda: len(bot.visible()) == 4)
        self.assertIn('🤖 Issue #42', str(bot.menu()))
        self.assertNotIn('Private', str(bot.menu()))
        self.assertNotIn('Issue #888', str(bot.menu()))
        self.discord.submit(menu, 'search', dict(query='#42'))
        await self.until(lambda: len(bot.visible()) == 2)
        self.discord.press(menu, 'menu:archived')
        await self.until(lambda: [row['name'] for row in bot.visible()] == ['Worker'] * 2)
        self.assertNotIn('workflow conversations hidden', str(bot.menu()))
        self.discord.press(menu, 'menu:workflows')
        await self.until(lambda: not bot.visible())
        self.assertIn('2 workflow conversations hidden', bot.menu()['embeds'][0]['footer']['text'])
        self.discord.press(menu, 'menu:workflows')
        await self.until(lambda: bot.visible())
        await self.end(bot)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertIn('Hide workflows', str(bot.menu()))
        for agent in ('codex', 'claude'):
            value = agent + ':' + self.TWO
            for action in ('menu:open', 'menu:manage', 'retitle:' + value, 'shelve:' + value, 'erase:' + value):
                pressed = self.discord.press(menu, action, [value])
                self.assertIn(module.BOARD, (await self.until(lambda: self.answer(pressed)))['data']['content'])
        self.assertFalse(bot.store.state['channels'])
        self.assertEqual({request['op'] for request in self.lines('history')}, {'list'})

    async def test_projection_and_configured_worktree_without_claims(self):
        bot = await self.begin()
        store = self.home / '.local/share/cx/environments/demo'
        context = hashlib.sha256(os.fsencode(self.data) + b'\0' + os.fsencode(store)).hexdigest()
        directory = self.data / 'workflows' / context
        directory.mkdir(parents=True)
        directory.chmod(0o700)
        directory.parent.chmod(0o700)
        wid = str(uuid.uuid4())
        file = directory / (wid + '.json')
        row = dict(schema=1, id=wid, context=context, platform='codex', status='running',
                   updated=1, title='Check ' + SECRET, startingSession=self.ONE,
                   sessions=[dict(agent='codex', id=self.TWO, role='coordinator')])
        file.write_text(json.dumps(row))
        file.chmod(0o600)
        bot.environment['CX_WORKFLOW_HOME'] = '/cx-env/alternate'
        self.native_start('codex', self.ONE, '/workspace')
        self.native_start('codex', self.TWO, '/workspace')
        worker = str(uuid.uuid4())
        self.native_start('codex', worker, f'/cx-env/alternate/{wid}/worktree')
        self.rows(dict(id=self.ONE, agent='codex', name='Mine'), dict(id=self.TWO, agent='codex', name='Coordinator'),
                  dict(id=worker, agent='codex', internal=True, name='Worker'))
        ConversationFile(self.data, 'codex', self.ONE).note(str(self.project), 'work')
        await bot.refresh()
        self.assertEqual([r['name'] for r in bot.visible()], ['Mine'])
        bot.store.state['show_workflows'] = True
        self.assertEqual([r['name'] for r in bot.visible()], ['Mine', 'Coordinator', 'Worker'])
        self.assertNotIn(SECRET, str(bot.menu()))
        self.assertIn('🤖 Check [redacted]', str(bot.menu()))

    async def test_shared_store_private_record(self):
        self.config['unknown'] = True
        private = self.home / 'private'
        private.mkdir()
        records = []
        for agent in ('claude', 'codex'):
            # The store resolves to the only added project, but is shared with private.
            self.workflow(agent, 'completed', (self.TWO, 'reviewer'))
            ConversationFile(self.data, agent, self.TWO).note(str(private), 'work')
            records.append(dict(agent=agent, id=self.TWO, name='Private reviewer'))
            records.append(dict(agent=agent, id=self.ONE, name='Mine'))
        self.rows(*records)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        bot.store.state['show_workflows'] = True
        self.assertEqual([item['name'] for item in bot.visible()], ['Mine'] * 2)
        self.assertNotIn('Private reviewer', str(bot.menu()))

    async def test_shared_store_private_starter_only(self):
        self.config['unknown'] = True
        private = self.home / 'private'
        private.mkdir()
        records = []
        for agent in ('claude', 'codex'):
            self.workflow(agent, 'completed', (self.TWO, 'reviewer'))
            ConversationFile(self.data, agent, self.ONE).note(str(private), 'work')
            # Neither the reviewer nor its history identifies the host project.
            records.append(dict(agent=agent, id=self.TWO, name='Private reviewer'))
        self.rows(*records)
        bot = await self.begin()
        bot.store.state['show_workflows'] = True
        await bot.refresh()
        self.assertEqual(len(bot.membership), 2)
        self.assertFalse(bot.rows)
        self.assertNotIn('Private reviewer', str(bot.menu()))

    async def test_private_starter_assigned_during_refresh(self):
        bot = await self.begin()
        await self.until(lambda: bot.listed)
        self.config['unknown'] = True
        bot.store.state['show_workflows'] = True
        private = self.home / 'private'
        private.mkdir()
        now = int(time.time())
        records = []
        for pid, agent in enumerate(('claude', 'codex'), 4000001):
            self.launch(pid, now - 10, now, private, agent)
            self.workflow(agent, 'completed', (self.TWO, 'reviewer'))
            # Reviewers can precede their starters in the history list.
            records.extend([dict(agent=agent, id=self.TWO, name='Private reviewer'),
                            dict(agent=agent, id=self.ONE, created=now - 5, name='Private starter')])
        self.rows(*records)
        await bot.refresh()
        for agent in ('claude', 'codex'):
            self.assertEqual(ConversationFile(self.data, agent, self.ONE).read()['project'], str(private))
        self.assertFalse(bot.rows)

    async def test_shared_store_uses_starter_among_added_projects(self):
        private = self.home / 'private'
        private.mkdir()
        self.config['projects'].append(dict(name='private', path=str(private)))
        bot = await self.begin()
        bot.environment['CX_ENV_STORE'] = 'team'
        records = []
        for agent in ('claude', 'codex'):
            self.workflow(agent, 'completed', (self.TWO, 'reviewer'), project='named+team')
            ConversationFile(self.data, agent, self.ONE).note(str(private), 'work')
            records.append(dict(agent=agent, id=self.TWO, name='Reviewer'))
        self.rows(*records)
        await bot.refresh()
        self.assertFalse(bot.visible())
        bot.store.state['show_workflows'] = True
        self.assertCountEqual([(row['agent'], row['path']) for row in bot.visible()],
                              [('claude', str(private)), ('codex', str(private))])

    async def test_shared_store_needs_a_project_assignment(self):
        bot = await self.begin()
        bot.environment['CX_ENV_STORE'] = 'team'
        bot.store.state['show_workflows'] = True
        records = []
        for agent in ('claude', 'codex'):
            root = self.workflow(agent, 'completed', (self.TWO, 'reviewer'), project='named+team')
            file = root / 'state.json'
            state = json.loads(file.read_text())
            del state['startingSession']
            file.write_text(json.dumps(state))
            records.append(dict(agent=agent, id=self.TWO, name='Private reviewer'))
            other = str(uuid.uuid4())
            self.workflow(agent, 'completed', (other, 'reviewer'), project='named+team')
            ConversationFile(self.data, agent, self.ONE).note(str(self.project), 'work')
            records.append(dict(agent=agent, id=other, name='My reviewer'))
        self.rows(*records)
        await bot.refresh()
        self.assertIn('2 hidden for unverified workflow projects', str(bot.menu()))
        self.assertIn('2 hidden for unverified workflow projects', str(bot.status()['reasons']))
        self.assertEqual(len(bot.membership), 4)
        self.assertEqual([item['name'] for item in bot.visible()], ['My reviewer'] * 2)

    async def test_finished_workflows_and_uncertain_metadata(self):
        records = []
        for agent in ('claude', 'codex'):
            self.workflow(agent, 'cancelled', (self.ONE, 'reviewer'))
            done = self.workflow(agent, 'completed', (self.TWO, 'implementer'))
            for identity in (self.ONE, self.TWO):
                records.append(dict(agent=agent, id=identity, name='Finished'))
                ConversationFile(self.data, agent, identity).note(str(self.project), 'work')
            cleaned = self.workflow(agent, 'completed')
            (cleaned / 'state.json').unlink()
            identity = str(uuid.uuid4())
            self.native_start(agent, identity, f'/cx-env/workflows/{cleaned.name}/worktree')
            records.append(dict(agent=agent, id=identity, name='Cleaned'))
            ordinary = str(uuid.uuid4())
            self.native_start(agent, ordinary, f'/workspace/workflows/{done.name}/worktree')
            ConversationFile(self.data, agent, ordinary).note(str(self.project), 'work')
            records.append(dict(agent=agent, id=ordinary, name='Mine'))
        self.rows(*records)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual([row['name'] for row in bot.visible()], ['Mine'] * 2)
        bot.store.state['show_workflows'] = True
        self.assertEqual([r.get('workflow') for r in bot.visible()], ['🤖 local audit', '🤖 local audit', '🤖 Workflow', None] * 2)
        for agent in ('claude', 'codex'):
            value = agent + ':' + self.ONE
            self.assertEqual((await bot.find(value))['name'], 'Finished')
            claims = self.data / 'history' / agent / 'cx-workflow-owned'
            claims.mkdir(mode=0o700)
            marker = claims / 'test.starting'
            marker.touch()
            asyncio.get_running_loop().call_later(.1, marker.unlink)
            self.assertEqual((await bot.find(value))['name'], 'Finished')
            older = self.native_start(agent, self.ONE, '/workspace/main')
            os.utime(older, (1, 1))
            marker = claims / (str(uuid.uuid4()) + '.starting')
            marker.write_text(json.dumps(dict(workflowId=str(uuid.uuid4()))))
            marker.chmod(0o600)
            self.assertEqual((await bot.find(value))['name'], 'Finished')
            self.assertTrue(marker.exists())
            (claims / '.mutation').touch()
            with self.assertRaisesRegex(conversation.DriverError, 'starting.*Try again'):
                await bot.find(value)
            (claims / (self.ONE + '.json')).write_text('{}')
            with self.assertRaisesRegex(conversation.DriverError, module.BOARD):
                await bot.find(value)
        self.config['projects'] = []
        self.assertFalse(bot.visible())

    async def test_looking_into_a_worktree_keeps_your_conversation(self):
        records, mine, workers = [], [], []

        def start(agent, root, source, user):
            identity, name = str(uuid.uuid4()), f'{agent} {len(records)}'
            records.append(dict(agent=agent, id=identity, name=name))
            (mine if user else workers).append(name)
            self.native_start(agent, identity, f'/cx-env/workflows/{root.name}/worktree', source=source)
            ConversationFile(self.data, agent, identity).note(str(self.project), 'work')
            return identity

        for agent, interactive, unattended in ('codex', 'vscode', 'exec'), ('claude', 'cli', 'sdk-cli'):
            # A finished workflow knows its workers. You can also use exec or --print in its folder.
            for status in ('cancelled', 'completed', 'failed'):
                root = self.workflow(agent, status, issue=42)
                state = json.loads((root / 'state.json').read_text())
                state['sessions'] = [dict(agent=agent, id=start(agent, root, unattended, False), role='reviewer')]
                (root / 'state.json').write_text(json.dumps(state))
                start(agent, root, interactive, True)
                start(agent, root, unattended, True)
            # A new worker can be missing in the record for a moment.
            root = self.workflow(agent, 'running', issue=43)
            start(agent, root, unattended, False)
            start(agent, root, interactive, True)
            # After a cleanup only the folder name is left.
            root = self.workflow(agent, 'completed', issue=44)
            (root / 'state.json').unlink()
            start(agent, root, unattended, False)
            start(agent, root, interactive, True)
        self.rows(*records)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual([row['name'] for row in bot.visible()], mine)
        self.assertEqual([row['name'] for row in bot.rows if row.get('workflow')], workers)

    async def test_cleaned_archived_codex_rollouts(self):
        records = []
        cleaned = self.workflow('codex', 'completed')
        (cleaned / 'state.json').unlink()
        cwd = f'/cx-env/workflows/{cleaned.name}/worktree'
        starts = {}
        for name in ('mine', 'suffix', 'plain', 'compressed', 'elsewhere', 'both'):
            identity = self.ONE if name == 'mine' else str(uuid.uuid4())
            ConversationFile(self.data, 'codex', identity).note(str(self.project), 'work')
            records.append(dict(agent='codex', id=identity, name=name, archived=True))
            if name in ('compressed', 'elsewhere', 'both'):
                starts[identity] = '/workspace' if name == 'elsewhere' else cwd
                if name != 'both':
                    continue
            file = self.native_start('codex', identity, '/workspace' if name in ('mine', 'both') else cwd, archived=True)
            if name == 'suffix':
                file.rename(file.with_name(f'{file.stem}_{self.ONE}.jsonl'))
        (self.home / 'starts.json').write_text(json.dumps(starts))
        self.rows(*records)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        bot.view['archived'] = True
        self.assertEqual([row['name'] for row in bot.visible()], ['mine', 'elsewhere', 'both'])  # A plain file counts more.
        bot.store.state['show_workflows'] = True
        self.assertEqual([row['name'] for row in bot.visible() if row.get('workflow')], ['suffix', 'plain', 'compressed'])

    async def test_completed_workflow_channels_follow_native_titles_and_replies(self):
        agents = ('claude', 'codex')
        for agent in agents:
            self.workflow(agent, 'completed', (self.TWO, 'reviewer'))
        self.rows(*(dict(agent=agent, id=self.TWO, name='Old title') for agent in agents))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        bot.store.state['show_workflows'] = True
        channels = {}
        for agent in agents:
            item = await bot.find(agent + ':' + self.TWO)
            channels[agent] = await bot.revive(item, item['path'], 'work')

        # Hiding workflows in the menu should not stop updates to open channels.
        bot.store.state['show_workflows'] = False
        # An ID-less terminal opened and closed between polls. Only the saved
        # history timestamp signals new work on these conversations.
        now = int(time.time())
        for index, (agent, channel) in enumerate(channels.items()):
            bot.store.state['channels'][channel].update(shown=now - 60, own=now - 60)
            self.launch(4000001 + index, now - 40, now - 10, agent=agent)
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='reply', role='assistant', text='Saved reply', at=now - 20)]))
        self.rows(*(dict(agent=agent, id=self.TWO, name='New ' + agent, updated=now - 20) for agent in agents))
        await bot.refresh()
        await self.until(lambda: not bot.jobs)
        await bot.look_for_work()
        for agent, channel in channels.items():
            with self.subTest(agent=agent):
                self.assertEqual(bot.store.state['channels'][channel]['title'], 'New ' + agent)
                await self.until(lambda: self.discord.channels[channel]['name'] == 'new-' + agent)
                self.assertEqual(self.discord.channels[channel]['topic'].splitlines()[0], 'New ' + agent)
                self.assertEqual(sum('Saved reply' in t for t in self.discord.texts(channel)), 1)

    async def test_internal_sessions_and_outdated_bot(self):
        self.rows(dict(id=self.ONE, name='Private agent', internal=True))
        bot = await self.begin()
        await self.until(lambda: bot.listed)
        self.assertIn('1 hidden as internal', str(bot.status()['reasons']))
        self.assertIn('F2 in Sessions', str(bot.status()['reasons']))
        self.assertIn('1 hidden as internal', str(bot.menu()))
        self.assertIn('F2 in Sessions', str(bot.menu()))
        self.assertNotIn('Private agent', str(bot.menu()))
        self.assertNotIn('CX was updated', str(bot.menu()))
        bot.outdated = lambda: True
        self.assertIn('CX was updated. The bot starts again by itself', str(bot.menu()))
        bot.outdated = lambda: False
        self.assertNotIn('CX was updated', str(bot.menu()))

    async def test_tells_about_updates_once(self):
        bot = await self.begin()
        await self.until(lambda: bot.ready.is_set())
        texts = lambda: '\n'.join(text for channel in self.discord.channels for text in self.discord.texts(channel))
        bot.version = '3.0.0'
        await bot.tell_update()
        self.assertEqual(bot.store.state['version'], '3.0.0')
        self.assertNotIn('CX was updated', texts())  # The first start with this version has nothing to compare.
        bot.version = '3.0.1'
        await bot.tell_update()
        await bot.tell_update()
        self.assertEqual(texts().count('**CX was updated** from 3.0.0 to 3.0.1'), 1)
        for last, words in ((False, 'It tries again tomorrow'), (True, 'To try it again, send `/update`')):
            module.cx_update.change(self.data, failed=dict(version='3.0.2', reason='No space <@123> left', at=time.time(), last=last))
            await bot.tell_update()
            await bot.tell_update()
            self.assertEqual(texts().count(words), 1)
        self.assertEqual(texts().count('CX 3.0.2 could not be installed'), 2)

    async def test_update_from_discord(self):
        bot = await self.begin()
        await self.until(lambda: bot.ready.is_set() and bot.store.state.get('menu'))
        update, menu, state = module.cx_update, bot.store.state['menu'], lambda: bot.store.state.get('update_asked')
        bot.version, bot.image, installed, busy, started = '3.0.0', 'local/x', ['3.0.0'], [False], []
        await bot.tell_update()
        texts = lambda channel=menu: '\n'.join(self.discord.texts(channel))
        with mock.patch.multiple(update, prefix=lambda: self.home, busy=lambda: busy[0], current=lambda: installed[0], newest=lambda: ('3.0.1', {}),
                                 start_asked=lambda *values: started.append(values)):
            async def send(identity=None):
                if identity:
                    act = self.discord.press(menu, identity)
                    return (await self.until(lambda: self.answer(act)))['data']
                act = 't' + self.discord.command(menu, 'update')
                return (await self.until(lambda: self.discord.followups.get(act)))[-1]
            offer = await send()
            self.assertIn('CX 3.0.1 is available.** You have 3.0.0', offer['content'])
            self.assertIn('Automatic updates are off', offer['content'])
            self.assertEqual([item['custom_id'] for item in self.discord.buttons(offer)], ['install:3.0.1', 'autoupdate:on'])
            self.assertEqual(started, [])  # Nothing starts without the button.

            self.assertIn('are on', (await send('autoupdate:on'))['content'])
            self.assertIs(update.settings(self.data)['auto'], True)
            self.assertEqual([item['custom_id'] for item in self.discord.buttons(await send())], ['install:3.0.1', 'autoupdate:off'])
            self.assertIn('are off', (await send('autoupdate:off'))['content'])
            self.assertIs(update.settings(self.data)['auto'], False)

            self.assertIn('Send /update again', (await send('install:$(id)'))['content'])
            self.assertIn('already installed', (await send('install:3.0.0'))['content'])  # A button of an older message
            self.assertEqual((started, state()), ([], None))

            self.assertIn('is being installed', (await send('install:3.0.1'))['content'])
            self.assertEqual(started, [(self.data, 'local/x', '3.0.1')])
            busy[0] = True
            self.assertIn('already being updated', (await send('install:3.0.1'))['content'])
            self.assertIn('is being updated', (await send())['content'])
            self.assertEqual(len(started), 1)
            state()['at'] -= 7200
            await bot.tell_update()
            self.assertNotIn('interrupted', texts())  # It still runs.

            # It failed, and somebody tries it again.
            busy[0] = False
            update.change(self.data, failed=dict(version='3.0.1', reason='No space left', at=time.time(), asked=True))
            await bot.tell_update()
            await bot.tell_update()
            self.assertEqual((texts().count('could not be installed'), texts().count('To try it again, send `/update`'), state()), (1, 1, None))

            # An automatic update failed just before. That belongs to the workflows, and the one that runs is still told here.
            await send('install:3.0.1')
            update.change(self.data, failed=dict(version='3.0.1', reason='No connection', at=time.time()))
            await bot.tell_update()
            self.assertEqual((texts().count('No connection'), texts(bot.store.state['board']).count('No connection')), (0, 1))
            self.assertEqual(state()['version'], '3.0.1')
            update.change(self.data, failed=dict(version='3.0.1', reason='No memory left', at=time.time(), asked=True))
            await bot.tell_update()
            await bot.tell_update()
            self.assertEqual((texts().count('No memory left'), texts(bot.store.state['board']).count('No memory left'), state()), (1, 0, None))

            # Somebody asks at the moment when an automatic failure is posted.
            update.change(self.data, failed=dict(version='3.0.1', reason='No space at all', at=time.time()))

            async def announce(*values, post=bot.announce):
                await send('install:3.0.1')
                return await post(*values)
            with mock.patch.object(bot, 'announce', announce):
                await bot.tell_update()
            self.assertEqual((texts().count('No space at all'), state()['channel']), (0, menu))

            # The computer restarted in the middle.
            await send('install:3.0.1')
            await bot.tell_update()
            self.assertNotIn('interrupted', texts())  # It may not have started yet.
            state()['at'] -= 7200
            await bot.tell_update()
            await bot.tell_update()
            self.assertEqual((texts().count('was interrupted'), state()), (1, None))

            # It worked. The bot still has to wait for somebody, and starts again later.
            await send('install:3.0.1')
            installed[0], bot.outdated = '3.0.1', lambda: True
            await bot.tell_update()
            await bot.tell_update()
            self.assertEqual((texts().count('**CX was updated** from 3.0.0 to 3.0.1'), state()), (1, None))
            bot.version, bot.outdated = '3.0.1', lambda: False
            await bot.tell_update()
            self.assertEqual(sum(texts(channel).count('CX was updated') for channel in self.discord.channels), 1)
            self.assertEqual(bot.store.state['version'], '3.0.1')
            self.assertIn('CX 3.0.1 is the newest version', (await send())['content'])

            # The bot started again before it could say so, and the channel is gone.
            bot.store.state['update_asked'] = dict(channel='1', at=time.time(), version='3.0.2')
            bot.version = '3.0.2'
            await bot.tell_update()
            self.assertIn('from 3.0.1 to 3.0.2', texts(bot.store.state['board']))

            # Somebody asked before the first look of a bot that has just started.
            for before in (None, '3.0.1'):
                bot.store.state.update(version=before, update_told=None, update_asked=dict(channel=menu, at=time.time(), version='3.0.3'))
                count = texts().count('could not be installed')
                update.change(self.data, failed=dict(version='3.0.3', reason='No space left', at=time.time(), asked=True))
                await bot.tell_update()
                await bot.tell_update()
                self.assertEqual((texts().count('could not be installed'), state()), (count + 1, None))

            with mock.patch.object(update, 'busy', side_effect=update.Problem('This CX runs from a Git checkout.')):
                self.assertIn('runs from a Git checkout', (await send())['content'])

    async def test_a_session_that_never_rests_gets_a_button(self):
        bot = await self.begin()
        await self.until(lambda: bot.ready.is_set() and bot.recovered.is_set())
        channel, _ = await bot.open_channel('codex', str(self.project), 'work', title='Long work')
        talk = bot.talks[channel]
        talk.driver = mock.Mock(joined=True, container='cx-100-4711', busy=True, active=True, asks={}, workflows=[])
        self.addCleanup(setattr, talk, 'driver', None)
        path = self.data / 'conversations' / f'renew-{os.getpid()}.json'
        note = dict(since=time.time(), why='a command runs in the background: npm run dev', version='3.0.1', pid=os.getpid(), launch=4711)
        module.cx_update.write(path, note)
        await bot.tell_waiting()
        self.assertNotIn('is installed', str(self.discord.texts(channel)))  # Most sessions move within minutes.
        module.cx_update.write(path, dict(note, since=time.time() - 3600))
        await bot.tell_waiting()
        await bot.tell_waiting()
        self.assertEqual(str(self.discord.texts(channel)).count('It still waits because a command runs in the background: npm run dev'), 1)
        act = mock.Mock(update=mock.AsyncMock())
        await bot.on_renew(act, f'{os.getpid()}:3.0.0')
        self.assertFalse(path.with_suffix('.go').exists())  # A card of an earlier version
        await bot.on_renew(act, f'{os.getpid()}:3.0.1')
        self.assertTrue(path.with_suffix('.go').exists())
        self.assertIn('The session moves to CX', act.update.await_args.args[0])
        path.unlink()
        await bot.tell_waiting()
        self.assertIn('no longer waits for CX 3.0.1', str(self.discord.texts(channel)))
        self.assertEqual(bot.store.state['renewals'], {})

    async def test_rest_before_a_restart(self):
        bot = await self.begin()
        await self.until(lambda: bot.ready.is_set() and bot.recovered.is_set() and bot.caught_up)
        channel, _ = await bot.open_channel('codex', str(self.project), 'work', title='Work')
        talk, record = bot.talks[channel], bot.store.state['channels'][channel]
        await self.until(lambda: not bot.occupied(channel))
        self.assertTrue(await bot.at_rest())
        talk.driver = mock.Mock(joined=False, busy=True, activity=mock.AsyncMock(return_value=[]))
        self.assertFalse(await bot.at_rest() or await bot.at_rest(patient=False))  # It works for the phone.
        # Its answer is over, and a server or a workflow goes on in a container that ends with the bot.
        talk.driver = mock.Mock(joined=False, busy=False, finishing=0, activity=mock.AsyncMock(return_value=['npm run dev']))
        with mock.patch.object(bot, 'occupied', return_value=False):
            self.assertFalse(await bot.at_rest() or await bot.at_rest(patient=False))
            talk.driver.activity.return_value = []
            self.assertTrue(await bot.at_rest())
        # A message arrives while Docker answers.
        arrived = []
        talk.driver.activity = mock.AsyncMock(side_effect=lambda: arrived.append(1) or [])
        with mock.patch.object(bot, 'occupied', side_effect=lambda _: bool(arrived)):
            self.assertFalse(await bot.at_rest())
        talk.driver = mock.Mock(joined=True, busy=True)
        self.assertFalse(await bot.at_rest())
        self.assertTrue(await bot.at_rest(patient=False))  # The terminal goes on without the bot.
        record['pending'] = dict(a=dict(state='queued'))
        self.assertFalse(await bot.at_rest(patient=False))
        record['pending'], talk.driver = {}, None

    async def test_revive_hides_other_projects_and_loads_history(self):
        self.rows(dict(id=self.ONE, name='Old Plan'), dict(id=self.TWO, name='Private Things'), dict(id=str(uuid.uuid4()), name='Unknown Place'))
        self.known(self.ONE).release()
        self.known(self.TWO, self.home / 'other').release()
        (self.home / 'messages.json').write_text(json.dumps([dict(id=str(i), role='user' if i % 2 else 'assistant', text=f'message {i}', at=1000 + i) for i in range(30)]))
        bot = await self.begin()
        menu = bot.store.state['menu']
        await self.until(lambda: any('Old Plan' in json.dumps(m.get('embeds')) for m in self.discord.messages[menu]))
        shown = json.dumps(self.discord.messages[menu])
        self.assertNotIn('Private Things', shown)
        self.assertNotIn('Unknown Place', shown)
        self.assertNotIn(str(self.home / 'other'), shown)
        self.assertIn('1 hidden in unadded projects', shown)
        self.assertIn('cx discord add PROJECT', shown)
        self.assertIn('1 hidden with unknown project', shown)
        self.assertIn('open once from Sessions', shown)
        self.assertEqual(bot.status()['unadded'], {str(self.home / 'other'): 1})
        self.discord.press(menu, 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        await self.until(lambda: any('message 29' in t for t in self.discord.texts(channel)))
        boxes = [m['embeds'][0] for m in self.discord.messages[channel] if m.get('embeds')]
        self.assertTrue(boxes and all(set(box) == {'description', 'color'} for box in boxes))  # Copies stand out.
        history = '\n'.join(self.discord.texts(channel))
        self.assertIn('message 10\n', history + '\n')
        self.assertNotIn('message 9\n', history + '\n')
        header = self.discord.messages[channel][0]
        self.discord.press(channel, self.discord.buttons(header)[0]['custom_id'])
        await self.until(lambda: any('message 0\n' in t + '\n' for t in self.discord.texts(channel)))
        self.discord.write(channel, 'continue')
        await self.until(lambda: 'Echo: continue' in self.discord.texts(channel))
        self.assertEqual(self.lines('prompts')[0]['id'], self.ONE)
        again = self.discord.press(menu, 'menu:open', ['claude:' + self.ONE])
        self.assertIn(channel, (await self.until(lambda: self.answer(again)))['data']['content'])
        self.assertEqual(len(bot.store.state['channels']), 1)

    async def test_copies_name_each_speaker_once_in_a_row(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await bot.show_messages(channel, [dict(role=role, text=words, at=1000) for role, words in (
            ('user', 'one'), ('assistant', 'two'), ('assistant', 'three'), ('user', 'four'))])
        self.assertEqual(self.discord.texts(channel)[-1].replace(' · <t:1000:f>', ''),
                         '🧑 **You**\none\n\n🤖 **Assistant**\ntwo\n\nthree\n\n🧑 **You**\nfour')

    async def test_the_description_says_where_a_conversation_is(self):
        bot = await self.begin()
        for agent, resume in (('claude', '--resume'), ('codex', 'resume')):
            channel = await self.talk(bot, f'hello {agent}', agent=agent, title='Where Am I')
            await self.quiet(bot, channel)
            identity = bot.store.state['channels'][channel]['id']
            await self.until(lambda: identity in (self.discord.channels[channel]['topic'] or ''))
            topic = self.discord.channels[channel]['topic']
            self.assertEqual(topic.split('\n')[0], 'Where Am I')
            for part in (str(self.project), socket.gethostname(), f'account work', f'\ncx {self.project} --agent {agent} --account work -- {resume} {identity}'):
                self.assertIn(part, topic)
        # A channel from an earlier version gets it with the next start.
        self.discord.channels[channel]['topic'] = 'old'
        await self.end(bot)
        await self.begin()
        await self.until(lambda: self.discord.channels[channel]['topic'] == topic)

    async def test_a_topic_update_does_not_send_the_name(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='Stable Name')
        await self.quiet(bot, channel)
        await self.until(lambda: not bot.store.state['channels'][channel].get('untitled') and not bot.renames)
        before = len(self.discord.requests)
        await bot.label(channel)
        sent = [value for method, path, value in self.discord.requests[before:] if (method, path) == ('PATCH', f'/channels/{channel}')]
        self.assertEqual([set(value) for value in sent], [{'topic'}])

    async def test_a_removed_project_cannot_be_opened_from_an_old_menu(self):
        self.rows(dict(id=self.ONE, name='Plan'))
        self.known(self.ONE).release()
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        projects, self.config['projects'] = self.config['projects'], []
        before = len(self.lines('history'))
        for identity in ('menu:open', 'menu:manage', 'place:claude:' + self.ONE):
            pressed = self.discord.press(bot.store.state['menu'], identity, ['claude:' + self.ONE])
            self.assertNotIn('Plan', json.dumps(await self.until(lambda: self.answer(pressed))))
        self.assertEqual(bot.store.state['channels'], {})
        self.assertFalse(any(r['op'] == 'messages' for r in self.lines('history')[before:]))
        self.config['projects'] = projects

    async def test_a_rename_while_the_bot_was_off(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='Before')
        await self.quiet(bot, channel)
        await self.end(bot)
        self.discord.channels[channel]['name'] = 'after-the-change'
        await self.begin()
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text())[0]['name'] == 'After the change')

    async def test_fixed_channels_come_first(self):
        bot = await self.begin()
        one, two = await self.talk(bot, title='One'), await self.talk(bot, title='Two')
        self.discord.channels[two]['position'], self.discord.channels[one]['position'] = 1, 2
        await bot.board()

        def order():
            inside = [c for c in self.discord.channels.values() if c.get('parent_id') == bot.store.state['category'] and c['type'] == 0]
            return [c['name'] for c in sorted(inside, key=lambda c: (c['position'], int(c['id'])))]

        await self.until(lambda: order() == ['🔒-menu', '🔒-workflows', 'two', 'one'])
        await self.until(lambda: bot.store.state.get('placed'))
        self.discord.channels[bot.store.state['board']]['position'] = 9  # The owner moves it. It stays there.
        for channel in (one, two):
            await self.quiet(bot, channel)
        await self.end(bot)
        bot = await self.begin()
        await asyncio.sleep(.2)
        self.assertEqual(order()[-1], '🔒-workflows')

    async def test_fixed_channels_have_a_lock(self):
        bot = await self.begin()
        menu, board = bot.store.state['menu'], await bot.board()
        self.assertEqual([self.discord.channels[c]['name'] for c in (menu, board)], ['🔒-menu', '🔒-workflows'])
        await self.end(bot)
        category = bot.store.state['category']
        self.assertEqual(self.discord.channels[category]['name'], '🤖 CX')
        self.discord.channels[category]['name'] = 'CX'
        self.discord.channels[menu]['name'], self.discord.channels[board]['name'] = 'menu', 'my-own-name'
        bot.store.state.update(category=None, menu=None)  # An installation that lost its state finds the old channels.
        bot.store.save()
        bot = await self.begin()
        await self.until(lambda: (self.discord.channels[category]['name'], self.discord.channels[menu]['name']) == ('🤖 CX', '🔒-menu'))
        self.assertEqual(bot.store.state['category'], category)
        self.assertEqual((bot.store.state['menu'], self.discord.channels[board]['name']), (menu, 'my-own-name'))
        self.assertEqual(sum(c['type'] == 0 for c in self.discord.channels.values()), 2)
        await self.end(bot)
        for channel, name in ((category, 'My Assistants'), (menu, 'start-here')):
            self.discord.channels[channel]['name'] = name
        bot, before = await self.begin(), len(self.discord.requests)
        await bot.prepare()
        await asyncio.sleep(.2)
        self.assertEqual([self.discord.channels[c]['name'] for c in (category, menu, board)], ['My Assistants', 'start-here', 'my-own-name'])

    async def test_menu_pages(self):
        identities = [str(uuid.UUID(int=index + 1)) for index in range(14)]
        self.rows(*(dict(id=identity, name=f'Talk {index}.', updated=5000 - index) for index, identity in enumerate(identities)))
        for identity in identities:
            self.known(identity).release()
        bot = await self.begin()
        menu = bot.store.state['menu']

        def shown():
            message = self.discord.messages[menu][-1]
            words = message['embeds'][0]['description']
            return [index for index in range(14) if f'Talk {index}.' in words], {b.get('label'): b.get('disabled') for b in self.discord.buttons(message) if b['type'] == 2}

        await self.until(lambda: shown()[0] == [0, 1, 2, 3, 4, 5])
        self.assertIn('\n\n', self.discord.messages[menu][-1]['embeds'][0]['description'])
        labels = shown()[1]
        self.assertEqual((labels['Previous'], labels['Page 1 of 3'], labels['Next']), (True, True, False))
        self.discord.press(menu, 'menu:next')
        await self.until(lambda: shown()[0] == [6, 7, 8, 9, 10, 11])
        self.discord.press(menu, 'menu:next')
        await self.until(lambda: shown()[0] == [12, 13])
        self.assertEqual(shown()[1]['Next'], True)
        self.discord.press(menu, 'menu:previous')
        await self.until(lambda: shown()[1].get('Page 2 of 3') is not None)
        self.discord.submit(menu, 'search', dict(query='talk 13'))
        await self.until(lambda: shown()[0] == [13])
        self.assertNotIn('Next', shown()[1])

    async def test_quick_taps_open_one_channel(self):
        self.rows(dict(id=self.ONE, name='Plan'))
        self.known(self.ONE).release()
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        for _ in range(3):
            self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        await self.until(lambda: len(self.discord.followups) == 3 or sum(c['name'] == 'plan' for c in self.discord.channels.values()) > 1)
        self.assertEqual(sum(c['name'] == 'plan' for c in self.discord.channels.values()), 1)

    async def test_rename_during_project_lookup(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='Before')
        await self.quiet(bot, channel)
        record = bot.store.state['channels'][channel]
        await self.until(lambda: not record.get('untitled'))
        run = bot.run

        async def rename_during_lookup(*args, **kwargs):
            if args[:2] == ('env', 'which') and record['title'] == 'Before':
                record.update(title='After', untitled=True)
                await bot.sync_title(channel)
            return await run(*args, **kwargs)

        with mock.patch.object(bot, 'run', rename_during_lookup):
            await bot.refresh()
        self.assertEqual(record['title'], 'After')
        self.assertEqual(bot.rows[0]['name'], 'After')
        await self.until(lambda: self.discord.channels[channel]['name'] == 'after')

    async def test_a_late_update_does_not_undo_a_title(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='First Title')
        await self.quiet(bot, channel)
        await self.until(lambda: not bot.store.state['channels'][channel].get('untitled'))
        self.discord.limits[f'PATCH /channels/{channel}'] = [.6]
        self.discord.command(channel, 'rename', title='Exact: New Title!')
        await self.until(lambda: not self.discord.limits[f'PATCH /channels/{channel}'])
        # An update for another reason arrives while the old name is still in use.
        self.discord.dispatch('CHANNEL_UPDATE', dict(self.discord.channels[channel], topic='changed', guild_id=GUILD))
        await self.until(lambda: self.discord.channels[channel]['name'] == 'exact-new-title')
        self.discord.dispatch('CHANNEL_UPDATE', dict(self.discord.channels[channel], topic='changed', guild_id=GUILD))
        self.discord.write(channel, 'go on')
        await self.until(lambda: 'Echo: go on' in self.discord.texts(channel))
        self.assertEqual(bot.store.state['channels'][channel]['title'], 'Exact: New Title!')
        self.assertEqual(json.loads((self.home / 'rows.json').read_text())[0]['name'], 'Exact: New Title!')

    async def test_only_an_own_private_category_is_used(self):
        self.discord.channels['77'] = dict(id='77', name='CX', type=4, parent_id=None, permission_overwrites=[])
        self.discord.channels['78'] = dict(id='78', name='menu', type=0, parent_id='77')
        # The category of another CX bot in the same server is private too.
        rules = [dict(id=self.config['guild'], type=0, allow='0', deny=str(1 << 10)), dict(id='4711', type=1, allow=str(1 << 10), deny='0')]
        self.discord.channels['79'] = dict(id='79', name='🤖 CX', type=4, parent_id=None, permission_overwrites=rules)
        self.discord.channels['80'] = dict(id='80', name='🔒-menu', type=0, parent_id='79')
        bot = await self.begin()
        self.assertNotIn(bot.store.state['category'], ('77', '78', '79'))
        self.assertNotEqual(bot.store.state['menu'], '78')
        first = bot.store.state['category']
        await self.end(bot)
        for name in ('category', 'menu', 'menu_message'):
            bot.store.state.pop(name)
        bot.store.save()
        bot = await self.begin()
        self.assertEqual(bot.store.state['category'], first)
        # A menu that the bot may not read does not keep it from starting.
        self.discord.failures[f'GET /channels/{bot.store.state["menu"]}/messages'] = [403]
        await bot.prepare()
        self.assertTrue(any('does not let the bot read' in line for line in self.logs))

    async def test_a_removed_project_is_out_of_reach(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        projects, self.config['projects'] = self.config['projects'], []
        self.discord.write(channel, 'still there?')
        await self.until(lambda: self.find(channel, 'no longer allowed'))
        self.assertEqual(len(self.lines('prompts')), 1)
        await self.end(bot)
        await self.begin()
        self.assertNotIn(channel, self.discord.channels)
        self.config['projects'] = projects

    async def test_expiry_keeps_the_conversation(self):
        bot = await self.begin()
        old, pinned, fresh = [await self.talk(bot, title=title) for title in ('Old', 'Pinned', 'Fresh')]
        for channel in (old, pinned, fresh):
            await self.quiet(bot, channel)
        channels = bot.store.state['channels']
        channels[old]['used'] = channels[pinned]['used'] = time.time() - 8 * 86400
        channels[pinned]['pinned'] = True
        await bot.sweep()
        self.assertEqual(set(channels), {pinned, fresh})
        self.assertNotIn(old, self.discord.channels)
        self.assertFalse(any(r['op'] in ('archive', 'remove') for r in self.lines('history')))
        self.assertEqual(len(json.loads((self.home / 'rows.json').read_text())), 3)
        # With all slots in use, the least recently used idle channel makes room.
        channels[fresh]['used'] = 5
        slots, module.SLOTS = module.SLOTS, 2
        try:
            await bot.make_room()
        finally:
            module.SLOTS = slots
        self.assertEqual(set(channels), {pinned})

    async def test_deleting_a_channel_keeps_the_conversation(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.route('DELETE', f'/channels/{channel}', {}, None, {})
        await self.until(lambda: channel not in bot.store.state['channels'])
        self.assertFalse(any(r['op'] in ('archive', 'remove') for r in self.lines('history')))
        # The menu comes back when it is deleted.
        first = bot.store.state['menu']
        self.discord.route('DELETE', f'/channels/{first}', {}, None, {})
        await self.until(lambda: bot.store.state['menu'] != first and bot.store.state.get('menu_message'))

    async def test_rename_in_both_directions(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='First Title')
        await self.until(lambda: any(r.get('value') == 'First Title' for r in self.lines('history')))
        await self.quiet(bot, channel)
        self.discord.route('PATCH', f'/channels/{channel}', {}, dict(name='second-title'), {})
        await self.until(lambda: any(r.get('value') == 'Second title' for r in self.lines('history')))
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text())[0]['name'] == 'Second title')
        rows = json.loads((self.home / 'rows.json').read_text())
        rows[0]['name'] = 'Third Title: Final!'
        (self.home / 'rows.json').write_text(json.dumps(rows))
        self.discord.limits[f'PATCH /channels/{channel}'] = [1.2]
        await self.until(lambda: not bot.store.state['channels'][channel].get('untitled'))
        await bot.refresh()
        await self.until(lambda: self.discord.channels[channel]['name'] == 'third-title-final')
        self.assertIn('Third Title: Final!', self.discord.channels[channel]['topic'])
        await asyncio.sleep(.2)
        self.assertEqual(json.loads((self.home / 'rows.json').read_text())[0]['name'], 'Third Title: Final!')

    async def test_deleting_a_tree_ends_once_then_requires_each_discard(self):
        self.rows(dict(id=self.ONE, name='Plan'))
        self.known(self.ONE).release()
        bot = await self.begin()
        menu, value = bot.store.state['menu'], 'claude:' + self.ONE
        await self.until(lambda: bot.rows)
        plan = dict(conversations=[['claude', self.ONE]], workflows=[self.TWO], warnings=['Workflows stay ended'],
                    labels={self.TWO:SECRET+' (22222222) (open)'}, running=[dict(id=self.TWO, live=True)],
                    unsaved=[], descriptions={})
        final = dict(plan, running=[], unsaved=['worktree:'+self.TWO, 'branch:'+self.TWO],
                     descriptions={'worktree:'+self.TWO:'2 changed files', 'branch:'+self.TWO:'1 unsaved commit'})
        (self.home/'deletion.json').write_text(json.dumps(plan))
        asked = self.discord.press(menu, 'delete:'+value)
        reply = await self.until(lambda: self.discord.followups.get('t'+asked))
        self.assertIn('22222222', str(reply))
        self.assertIn('stay ended', str(reply))
        self.assertNotIn(SECRET, str(reply))
        value = self.discord.buttons(reply[0])[0]['custom_id'].removeprefix('erase:')
        with mock.patch.object(bot, 'history', return_value=dict(review=final)) as history:
            asked = self.discord.press(menu, 'erase:'+value)
            reply = await self.until(lambda: self.discord.followups.get('t'+asked))
            self.assertIn('2 changed files', str(reply))
            asked = self.discord.press(menu, 'discard:1:'+value)
            reply = await self.until(lambda: self.answer(asked))
            self.assertIn('1 unsaved commit', str(reply))
            asked = self.discord.press(menu, 'keep:'+value)
            await self.until(lambda: self.answer(asked))
            history.assert_awaited_once_with('remove', agent='claude', id=self.ONE, plan=plan)

    async def test_delete_idle_conversation_preserves_channel_on_refusal_and_retries_cleanup(self):
        bot = await self.begin()
        channel = await self.talk(bot, title='Plan')
        await self.quiet(bot, channel)
        await bot.refresh()
        talk = bot.talks[channel]
        menu, value = bot.store.state['menu'], 'claude:'+talk.record['id']
        refusal = self.home/'refuse-delete'
        refusal.touch()
        async def confirm():
            asked = self.discord.press(menu, 'delete:'+value)
            reply = await self.until(lambda: self.discord.followups.get('t'+asked))
            return self.discord.buttons(reply[0])[0]['custom_id']
        button = await confirm()
        self.assertTrue(talk.lock)
        self.assertIn(value.split(':'), next(r['idleDiscord'] for r in self.lines('history') if r['op'] == 'plan'))
        pressed = self.discord.press(menu, button)
        await self.until(lambda: self.discord.followups.get('t'+pressed))
        self.assertFalse(talk.lock)
        self.assertIn(channel, self.discord.channels)
        refusal.unlink()
        self.discord.failures[f'DELETE /channels/{channel}'] = [503]
        pressed = self.discord.press(menu, await confirm())
        await self.until(lambda: self.discord.followups.get('t'+pressed))
        self.assertIn(channel, self.discord.channels)
        await bot.refresh()
        self.assertNotIn(channel, self.discord.channels)

    async def test_archive_restore_and_delete(self):
        self.rows(dict(id=self.ONE, name='Untitled Session [11111111]', created=1798228952))
        self.known(self.ONE).release()
        bot = await self.begin()
        menu, value = bot.store.state['menu'], 'claude:' + self.ONE
        await self.until(lambda: bot.rows)
        self.assertRegex(bot.rows[0]['name'], r'^Untitled · Dec 2[56], \d\d:\d\d$')
        asked = self.discord.press(menu, 'title:' + value)
        self.assertNotIn('value', (await self.until(lambda: self.answer(asked)))['data']['components'][0]['components'][0])
        self.discord.submit(menu, 'retitle:' + value, dict(title='Plan'))
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text())[0]['name'] == 'Plan')
        self.discord.press(menu, 'shelve:' + value)
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text())[0]['archived'])
        await self.until(lambda: not bot.visible())
        self.discord.press(menu, 'menu:archived')
        await self.until(lambda: bot.visible())
        self.discord.press(menu, 'restore:' + value)
        await self.until(lambda: not json.loads((self.home / 'rows.json').read_text())[0]['archived'])
        asked = self.discord.press(menu, 'delete:' + value)
        confirmation = (await self.until(lambda: self.discord.followups.get('t'+asked)))[0]
        self.assertIn('for good', confirmation['content'])
        self.assertIn('1 conversation and 0 workflows', confirmation['content'])
        value = self.discord.buttons(confirmation)[0]['custom_id'].removeprefix('erase:')
        held = self.known(self.ONE)
        refused = self.discord.press(menu, 'erase:' + value)
        self.assertIn('open on your computer', (await self.until(lambda: self.answer(refused)))['data']['content'])
        held.release()
        self.discord.press(menu, 'erase:' + value)
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text()) == [])


    async def test_changes_during_a_refresh_stay_in_the_menu(self):
        self.rows(dict(id=self.ONE, name='Plan'), dict(agent='codex', id=self.TWO, name='Notes'))
        for agent, identity in ('claude', self.ONE), ('codex', self.TWO):
            ConversationFile(self.data, agent, identity).note(str(self.project), 'work')
        bot = await self.begin()
        await self.until(lambda: len(bot.rows) == 2)
        menu, locked, read, go_on = bot.store.state['menu'], bot._history_locked, asyncio.Event(), asyncio.Event()

        async def slow(op, **values):
            answer = await locked(op, **values)
            if op == 'list':  # The list is read, and the change of the user waits for the refresh.
                read.set()
                await go_on.wait()
            return answer

        def row(value):
            return next((item for item in bot.rows if item['agent'] + ':' + item['id'] == value), None)

        with mock.patch.object(bot, '_history_locked', slow):
            for value in ('claude:' + self.ONE, 'codex:' + self.TWO):
                for action, title, done in (('retitle:', 'New', lambda: row(value)['name'] == 'New'), ('shelve:', None, lambda: row(value)['archived']),
                                            ('restore:', None, lambda: not row(value)['archived']), ('erase:', None, lambda: not row(value))):
                    with self.subTest(value=value, action=action):
                        target = action+value
                        if action == 'erase:':
                            asked = self.discord.press(menu, 'delete:'+value)
                            reply = await self.until(lambda: self.discord.followups.get('t'+asked))
                            target = self.discord.buttons(reply[0])[0]['custom_id']
                        read.clear()
                        go_on.clear()
                        refresh = asyncio.create_task(bot.refresh())
                        await self.until(read.is_set)
                        pressed = self.discord.submit(menu, action + value, dict(title=title)) if title else self.discord.press(menu, target)
                        await self.until(lambda: self.answer(pressed))
                        go_on.set()
                        await refresh
                        await self.until(done, limit=3)
        self.assertEqual(json.loads((self.home / 'rows.json').read_text()), [])


class ClaudeTerminal:
    """2.1.358 has one stash slot. A second stash overwrites the first."""
    def __init__(self, home, root, identity):
        self.menu = SimpleNamespace(data_home=home, opened=False)
        self.help = SimpleNamespace(opened=False)
        self.renewal = SimpleNamespace(heard=0, typed=None)
        self.local = (42, SimpleNamespace(pid=os.getpid()))
        self.phone = self.escape = self.dialog = False
        self.terminal = SimpleNamespace(input=b'', pasting=False, display=self)
        self.root, self.identity = root, identity
        self.draft = self.stashed = self.hint = ''
        self.at_start = False
        self.label = self.chip = ''
        self.grey = '2'
        self.key = b'\x13'
        self.writes, self.prompts = [], []
        self.delivery = module.sessions.terminal.Delivery()
        self.hook('SessionStart')

    def hook(self, name, **fields):
        module.claude.session(self.root, dict(hook_event_name=name, session_id=self.identity, **fields))

    def pane(self, owner):
        """Draw like Claude: dim suggestions, and at most six rows of input."""
        text = self.draft or self.hint
        rows = [row for line in text.split('\n') for row in textwrap.wrap(line, 77, break_on_hyphens=False) or ['']]
        above = max(0, len(rows)-6)
        rows = ['❯\xa0' + rows[0], *('  ' + row for row in rows[1:])][above:]
        x = 2 if self.at_start or not self.draft else 2 + sum(max(0, screen.wcwidth(c)) for c in rows[-1][2:]) + len(self.draft) - len(self.draft.rstrip(' '))
        lines = ['', '● high · /effort' + (' · draft stashed' if self.stashed else ''),
                 (f'─── ↑ {above} more ' if above else '').ljust(80-len(self.label), '─') + self.label,
                 *(row if self.draft else row[:2]+f'\x1b[{self.grey}m'+row[2:]+'\x1b[m' for row in rows),
                 '─'*80, '  ⏵⏵ auto mode on (shift+tab to cycle)']
        y = 4 if self.at_start or not self.draft else 3+len(rows)
        if self.dialog:
            lines, y = ['', '─'*80, 'Confirm?', '  ❯ No', 'enter to confirm · esc to cancel'], 4
        view = screen.Pane(80, 24, lambda data: None)
        view.feed(('\r\n'.join(lines) + f'\x1b[{y};{min(x, 78)+1}H').encode())
        return view

    def keyboard(self, data):
        self.draft += data.decode()

    def deliver_terminal(self, owner, data):
        assert owner is self.local and not self.dialog
        self.writes.append(data)
        if data == self.key:
            if self.draft:
                self.stashed, self.draft = self.draft, ''
                self.at_start = False
        elif data == b'\r':
            prompt = self.draft.replace('[Pasted text #1]', self.chip)
            self.prompts.append(prompt)
            if self.chip:
                prompt = self.draft.replace('[Pasted text #1]', f'\n\n<pasted_content id="07d2">\n{self.chip}\n</pasted_content id="07d2">\n')
            self.chip = ''
            self.hook('UserPromptSubmit', prompt=prompt)
            self.draft, self.stashed = self.stashed, ''
        elif data == b'\x1b':
            self.hook('Interrupt')
        else:
            assert data.startswith(b'\x1b[200~') and data.endswith(b'\x1b[201~')
            paste = data[6:-6].decode()
            if paste.startswith('/cx-questions/'):
                file = self.root / Path(paste).name
                assert file.read_bytes() == b'image' and file.stat().st_mode & 0o077 == 0
                paste = '[Image #1] '
            elif len(paste) > 800 or paste.count('\n') > 2:
                self.chip, paste = paste, '[Pasted text #1]'
            self.draft += paste

    def tick(self):
        self.delivery.due = 0
        self.delivery.poll(self)


class ClaudePicker(ClaudeTerminal):
    """Use the selected and current markers, the slider and the session-only key."""
    model, effort = 'Opus', 'high'
    default = 'Default (recommended)'
    rows = {default: 'Use the default model (currently Opus 5.6) · $4/$20 per Mtok',
            'Opus': 'Opus 5.6 · For complex work and everyday tasks · $4/$20 per Mtok',
            'Fable': 'Fable 5.2 · For your toughest challenges'}
    team = {default: 'Opus 5.6 · For complex work and everyday tasks',
            'Opus 5.6': 'For complex work and everyday tasks',
            'Fable 5.2': 'For your toughest challenges',
            'Sonnet 5.6': 'Most efficient for simpler tasks',
            'Haiku 5.5': 'Fastest for quick answers',
            'Opus 5.6 (1M context)': 'For long conversations'}
    picker = output = ''
    switch_prompt = ['Switch model?', 'Your next response will be slower and use more tokens',
                     'This conversation is cached for the current model. Switching to Haiku 5.5 means the full history gets re-read.',
                     '❯ 1. Yes, switch to Haiku 5.5', '  2. No, go back', 'enter to confirm · esc to cancel']
    question = None
    slider_note = []
    broken = False

    def pane(self, owner):
        if self.picker == 'question':
            lines = self.question
        elif self.picker == '/model':
            lines = ['Select model', 'Your pick is the default for new sessions.']
            for i, (name, description) in enumerate(self.rows.items()):
                lines.append(('❯ ' if name == self.selected else '  ') + str(i+1) + '. ' + name +
                             (' ✔' if self.model == name else '') + '  ' + description)
            if self.rows is self.team:
                lines.append('  ▸   More models')
            lines += ['◉ ' + self.effort + ' effort ←/→ to adjust',
                      '↑/↓ to navigate · s to use this session only · enter to save · esc to cancel']
        elif self.picker:
            lines = ['Effort', '─▲───────' if self.selected == 'low' else '──────▲──',
                     'low  high', *self.slider_note, '←/→ to adjust · s to use this session only · enter to save · esc to cancel']
        else:
            view = super().pane(owner)
            if self.draft in ('/model', '/effort'):
                view.feed(('\x1b7\x1b[1;1H❯ ' + self.draft + '   Select\x1b8').encode())
            elif self.output:
                view.feed(('\x1b7\x1b[1;1H' + self.output + '\x1b8').encode())
            return view
        if self.broken:
            lines[-1] = 'enter to save · esc to cancel'
        view = screen.Pane(120, 24, lambda data: None)
        view.feed('\r\n'.join(lines).encode())
        return view

    def deliver_terminal(self, owner, data):
        if data == self.key:
            return super().deliver_terminal(owner, data)
        self.writes.append(data)
        if self.picker == '/model' and data == b's' and self.question:
            self.picker = 'question'
            return
        if self.picker == 'question':
            assert data in (b'\r', b'\x1b')
            self.picker = '/model'
            if data == b'\r':
                data = b's'
        if data in (b'/model', b'/effort'):
            assert not self.draft
            self.draft = data.decode()
        elif data == b'\r':
            assert self.draft in ('/model', '/effort') and not self.picker
            self.picker = self.draft
            self.selected = self.model if self.picker == '/model' else self.effort
        elif data in (b'\x1b[B', b'\x1b[A'):
            names = list(self.rows)
            self.selected = names[names.index(self.selected) + (1 if data == b'\x1b[B' else -1)]
        elif data == b'\x1b[D':
            self.selected = 'low'
        else:
            assert data in (b's', b'\x1b')
            self.output = ''
            if data == b's':
                assert not self.broken
                if self.picker == '/model':
                    self.model = self.selected
                    name = {self.default: 'Opus 5.6 (default)', 'Opus': 'Opus 5.6', 'Fable': 'Fable 5.2'}.get(self.model, self.model)
                    self.output = f'❯ /model ⎿ Set model to {name} for this session only'
                else:
                    self.effort = self.selected
                    self.output = '❯ /effort ⎿ Set effort level to low (this session only)'
            self.draft, self.stashed, self.picker = self.stashed, '', ''


class Handover(Case):
    """Terminals, the computer and workflows."""

    async def shared_claude(self):
        self.bot = await self.begin()
        self.channel, _ = await self.bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
        self.talk = self.bot.talks[self.channel]
        pid, start = self.launch(conversation=self.ONE)
        self.note = self.data / 'conversations' / f'launch-{pid}-{start}.json'
        self.note.write_text(json.dumps(dict(json.loads(self.note.read_text()), join=True)))
        self.plugin = self.note.parent / f'questions-{pid}-{start}'
        module.claude.prepare(self.plugin, True)
        self.term = ClaudeTerminal(self.data, self.plugin, self.ONE)
        self.path = self.note.parent / f'deliver-{pid}'
        self.shortcuts = self.data / 'profiles/claude/work/home/keybindings.json'
        self.shortcuts.parent.mkdir(parents=True)

    async def send(self, words):
        self.discord.write(self.channel, words)
        await self.until(self.path.exists, 4)

    async def test_open_claude_suggestion_and_cursor_at_start(self):
        await self.shared_claude()
        term = self.term
        term.hint = 'Reply with exactly FOXTROT and the digit 3'
        await self.send('first')
        for _ in range(4):
            term.tick()
        self.assertEqual(term.prompts, ['first'])
        term.hook('Stop')
        await self.quiet(self.bot, self.channel)
        term.draft, term.hint, term.at_start = term.hint, '', True
        draft = term.draft
        await self.send('second')
        for _ in range(4):
            term.tick()
        self.assertEqual(term.prompts, ['first', 'second'])
        self.assertEqual(term.draft, draft)

    async def test_open_claude_suggestion_after_stash(self):
        await self.shared_claude()
        term = self.term
        for number, at_start in enumerate((False, True)):
            term.draft, term.hint, term.at_start = 'keep me', 'Run the tests', at_start
            await self.send(f'message {number}')
            term.tick()
            self.assertEqual((term.draft, term.stashed), ('', 'keep me'))
            for _ in range(4):
                term.tick()
            self.assertEqual(term.prompts, [f'message {i}' for i in range(number+1)])
            self.assertEqual((term.draft, term.stashed), ('keep me', ''))
            term.hook('Stop')
            await self.quiet(self.bot, self.channel)
        self.assertEqual(term.writes.count(b'\r'), 2)

    async def test_open_claude_message_shapes(self):
        """Tall input scrolls, terminals redraw emoji, and a typed rule is text."""
        await self.shared_claude()
        term = self.term
        long = ' '.join(f'word{i:03d}' for i in range(75))
        for draft, stash, text in [('keep me', '', long), (long, '', 'short'), ('', 'mine', 'after your stash'),
                                   ('', '', 'Thanks ❤️ 👍🏽 go on ⚠️ 🇩🇪 1️⃣'), ('', '', '❤️'),
                                   ('', '', 'above\n' + '─'*20 + '\nbelow'), ('', '', 'Grüße, naïve 日本語 नमस्ते'), ('\n', '', 'after a blank line'),
                                   ('   ', 'mine', 'after spaces'), ('  ', '', 'after spaces alone'), ('\n ', 'mine', 'after both'),
                                   ('', '', 'one\ntwo\n\n```\ncode\n```'), ('keep me', '', long*2)]:
            with self.subTest(text=text[:20], draft=draft[:20]):
                term.draft, term.stashed, term.hint = draft, stash, 'Run the tests'
                await self.send(text)
                for _ in range(4):
                    term.tick()
                self.assertEqual([prompt.strip() for prompt in term.prompts[-1:]], [text])
                self.assertEqual((term.draft.strip(), term.stashed), (draft.strip() or stash, ''))
                await self.until(lambda: self.talk.driver.client, 4)  # Recognized as the message from Discord
                term.hook('Stop')
                await self.quiet(self.bot, self.channel)
        self.assertEqual(term.writes.count(b'\r'), 13)
        self.assertNotIn('pasted_content', str(self.discord.texts(self.channel)))

    async def test_open_claude_image_after_a_blank_line(self):
        await self.shared_claude()
        term = self.term
        term.draft = '\n'
        self.bot.download = mock.AsyncMock(return_value=b'image')
        self.discord.write(self.channel, 'photo', attachments=[dict(
            filename='photo.png', content_type='image/png', url='https://cdn.discordapp.com/test', size=5)])
        await self.until(self.path.exists, 4)
        for _ in range(4):
            term.tick()
        self.assertEqual(term.prompts, ['\n[Image #1] photo'])
        await self.until(lambda: self.talk.driver.client, 4)

    async def test_open_claude_draft_that_is_scrolled_away(self):
        """Blank lines can fill the whole input, and the text stands above or below them."""
        await self.shared_claude()
        term = self.term
        long = ' '.join(f'word{i:03d}' for i in range(150))
        for end in ('\n'*7, '\n'*7 + '  '):
            for text in ('hello', long):
                with self.subTest(end=end[-2:], text=text[:10]):
                    term.draft = draft = 'my secret draft' + end
                    await self.send(text)
                    for _ in range(5):
                        term.tick()
                    self.assertEqual(term.prompts[-1:], [text])
                    self.assertEqual((term.draft, term.stashed), (draft, ''))
                    term.hook('Stop')
                    await self.quiet(self.bot, self.channel)
        composer, renewal = module.sessions.terminal.composer, __import__('cx_renew').Renewal.unsettled

        def shown(above, below, *rows):
            view = screen.Pane(80, 24, lambda data: None)
            view.feed('\r\n'.join(['', above.ljust(80, '─'), *rows, below.ljust(80, '─'), '  auto mode on', '\x1b[3;3H']).encode())
            return view
        for above, below, *rows in (('', '─── ↓ 3 more ', '❯', '', ''), ('─── ↑ 2 more ', '', '  ', '  '), ('─── ↑ 2 more ', '─── ↓ 3 more ', '  ', '  ')):
            view = shown(above, below, *rows)
            self.assertTrue(composer(view.screen)[0])
            bridge = SimpleNamespace(local=1, terminal=SimpleNamespace(display=SimpleNamespace(pane=lambda _: view)))
            with mock.patch.dict(os.environ, CX_AGENT='claude'):
                self.assertTrue(renewal(SimpleNamespace(force=False, heard=0, typed=time.time(), bridge=bridge)))
        self.assertEqual(composer(shown('', '', '❯', '', '').screen)[0], '')
        # Text below the visible rows is not what CX has pasted.
        term.delivery.request, term.delivery.pasted, term.delivery.stashed, term.delivery.hint = dict(text='the end', images=[]), 1, False, None
        self.assertFalse(term.delivery.ready(composer(shown('', '─── ↓ 3 more ', '❯ the end').screen), 80, False))
        self.assertTrue(term.delivery.ready(composer(shown('', '', '❯ the end').screen), 80, False))

    async def test_open_claude_other_themes_and_names(self):
        await self.shared_claude()
        term = self.term
        for number, (grey, label) in enumerate([('38;5;240', ''), ('90', ' my session ──'), ('35', ''), ('2', ' agent ─')]):
            for draft in ('', 'keep me'):
                with self.subTest(grey=grey, draft=draft):
                    term.draft, term.hint, term.grey, term.label = draft, 'Run the tests', grey, label
                    await self.send(f'message {number}{draft}')
                    for _ in range(5):
                        term.tick()
                    self.assertEqual(term.prompts[-1:], [f'message {number}{draft}'])
                    self.assertEqual((term.draft, term.stashed), (draft, ''))
                    term.hook('Stop')
                    await self.quiet(self.bot, self.channel)

    async def test_open_claude_waits_until_typed_text_is_drawn(self):
        await self.shared_claude()
        term = self.term
        await self.send('message')

        def started(typed, drawn):  # Seconds since the last text and since the last change of the screen
            term.renewal.typed, term.renewal.heard = time.time() - typed, time.time() - drawn
            term.tick()
            return bool(term.writes)
        for typed, drawn in ((2, 60), (2, .1), (9, .5)):  # Nothing is drawn yet, or just a part.
            self.assertFalse(started(typed, drawn))
        term.draft = 'a long text'
        self.assertTrue(started(3, 1.5))
        for _ in range(3):
            term.tick()
        self.assertEqual((term.prompts, term.draft), (['message'], 'a long text'))
        term.hook('Stop')
        await self.quiet(self.bot, self.channel)
        term.writes.clear()
        await self.send('again')
        self.assertTrue(started(11, 60))  # Text that changes nothing does not hold it up for ever.

    async def test_open_claude_never_submits_mixed_text(self):
        await self.shared_claude()
        term = self.term
        long = ' '.join(f'word{i:03d}' for i in range(75))
        for foreign, text in [('fix ', 'message'), ('x'*400 + '\n', long)]:
            with self.subTest(text=text[:20]):
                term.draft = ''
                await self.send(text)
                term.tick()
                term.draft = foreign + term.draft  # Typed before, drawn late.
                self.assertTrue(term.delivery.hold(b' more\r\x1b[200~a\rb\x1b[201~'))
                term.tick()
                self.assertIsNotNone(term.delivery.owner)
                term.delivery.deadline = 0  # Its time is over. A short real one ends too early on a slow machine.
                term.tick()
                self.assertIsNone(term.delivery.owner)
                self.assertEqual(term.draft, foreign + text + ' more\x1b[200~a\rb\x1b[201~')
                self.assertFalse(term.prompts)
                self.talk.driver.deadline = time.monotonic() - 1
                await self.until(lambda: self.find(self.channel, 'Delivery is unknown') and not self.talk.joined, 4)
                term.draft = ''

    async def test_open_claude_busy_before_enter(self):
        await self.shared_claude()
        term = self.term
        for draft, text in [('', 'first'), ('keep me', 'second')]:
            term.draft = draft
            await self.send(text)
            term.tick()
            if draft:
                term.tick()
            self.assertEqual(term.draft, text)
            directory = os.open(self.plugin, os.O_DIRECTORY)
            try:
                fcntl.flock(directory, fcntl.LOCK_EX)
                term.tick()
                self.assertTrue(term.delivery.hold(b' too'))
                await asyncio.sleep(.18)
                term.tick()
                self.assertEqual((term.draft, term.stashed), (text, draft))
            finally:
                os.close(directory)
            term.tick()
            term.tick()
            self.assertEqual(term.draft, draft + ' too')
            self.assertFalse(term.stashed)
            term.hook('Stop')
            await self.quiet(self.bot, self.channel)
        self.assertEqual(term.prompts, ['first', 'second'])
        self.assertEqual(term.writes.count(b'\r'), 2)

    async def test_open_claude_late_checks_between_writes(self):
        await self.shared_claude()
        term = self.term
        term.draft = 'keep me'
        self.bot.download = mock.AsyncMock(return_value=b'image')
        self.discord.write(self.channel, 'photo', attachments=[dict(
            filename='photo.png', content_type='image/png', url='https://cdn.discordapp.com/test', size=5)])
        await self.until(self.path.exists, 4)
        for stage in range(1, 4):
            with self.subTest(stage=stage):
                previous = term.pane(term.local)
                term.tick()  # Stash, paste image, paste text.
                self.assertEqual(len(term.writes), stage)
                self.assertTrue(term.delivery.hold(b'!'))
                with mock.patch.object(term, 'pane', return_value=previous):
                    term.tick()
                    await asyncio.sleep(1)
                    term.tick()
                self.assertIs(term.delivery.owner, term.local)
                directory = os.open(self.plugin, os.O_DIRECTORY)
                try:
                    fcntl.flock(directory, fcntl.LOCK_EX)
                    term.tick()
                    if stage == 3:
                        await asyncio.sleep(1.65)
                    term.tick()
                finally:
                    os.close(directory)
                with mock.patch.object(module.claude, 'read_state', side_effect=OSError):
                    term.tick()
                    if stage == 3:
                        await asyncio.sleep(.6)
                    term.tick()
                self.assertEqual(len(term.writes), stage)
                self.assertIs(term.delivery.owner, term.local)
        term.tick()
        term.tick()
        self.assertEqual(term.prompts, ['[Image #1] photo'])
        self.assertEqual(term.draft, 'keep me!!!')
        self.assertEqual(len(term.writes), 4)
        term.hook('Stop')
        await self.quiet(self.bot, self.channel)
        self.assertTrue(self.talk.joined)

    async def test_open_claude_dialog_after_paste(self):
        await self.shared_claude()
        await self.send('once')
        term = self.term
        term.tick()
        self.assertEqual(term.draft, 'once')
        term.dialog = True
        term.tick()
        self.assertIsNone(term.delivery.owner)
        term.dialog = False
        term.tick()
        self.assertEqual(len(term.writes), 1)
        self.assertFalse(term.prompts)

    async def test_open_claude_timeout_after_paste(self):
        await self.shared_claude()
        term = self.term
        term.draft = 'keep me'
        await self.send('once')
        term.tick()
        deadline = term.delivery.deadline
        term.tick()
        self.assertEqual(term.delivery.deadline, deadline)
        term.delivery.deadline = time.monotonic() - 1
        term.tick()
        self.assertIsNone(term.delivery.owner)
        self.talk.driver.deadline = time.monotonic() - 1
        await self.until(lambda: self.find(self.channel, 'Delivery is unknown'))
        warning = str(self.discord.texts(self.channel))
        self.assertIn('terminal input', warning)
        self.assertIn('stashed', warning)
        term.tick()
        self.assertFalse(term.prompts)
        self.assertEqual((term.draft, term.stashed), ('once', 'keep me'))

    async def test_open_claude_concurrent_hooks(self):
        await self.shared_claude()
        self.term.hook('UserPromptSubmit', prompt='parallel tools')
        before = module.claude.read_state(self.plugin)
        event = dict(session_id=self.ONE, hook_event_name='PostToolUse', agent_id='worker')
        directory = os.open(self.plugin, os.O_DIRECTORY)
        try:
            fcntl.flock(directory, fcntl.LOCK_EX)
            process = await asyncio.create_subprocess_exec(
                sys.executable, '-IS', str(self.plugin / 'report.py'), 'session', stdin=subprocess.PIPE)
            task = asyncio.create_task(process.communicate(json.dumps(event).encode()))
            await asyncio.sleep(.18)
            self.assertIsNone(process.returncode)
        finally:
            os.close(directory)
        await asyncio.wait_for(task, 3)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(module.claude.read_state(self.plugin), before)
        # Even a lost event must leave the turn and other assistants intact.
        keys = [uuid.uuid4().hex for _ in range(2)]
        with module.claude.update(self.plugin) as state:
            state['asks'] = {keys[0]: dict(agent='worker'), keys[1]: dict(agent=None)}
        module.claude.failed_hook(self.plugin, event)
        after = module.claude.read_state(self.plugin)
        self.assertEqual(list(after['asks']), keys[1:])
        self.assertEqual(after['turn'], before['turn'])
        self.assertEqual(after['generation'], before['generation'])

    async def test_open_claude_state_replaced_while_reading(self):
        """A hook can replace the state between the opening and the check of the file."""
        await self.shared_claude()
        opened, replaced = os.open, []

        def slow(path, *args, **kwargs):
            handle = opened(path, *args, **kwargs)
            if str(path).endswith('/state') and len(replaced) < 3:
                replaced.append(path)
                copy = self.plugin / 'copy'
                copy.write_bytes(Path(path).read_bytes())
                copy.chmod(0o600)
                os.replace(copy, path)
            return handle

        with mock.patch.object(module.claude.os, 'open', slow):
            self.assertEqual(module.claude.read_state(self.plugin)['session'], self.ONE)
        self.assertEqual(len(replaced), 3)
        os.link(self.plugin / 'state', self.plugin / 'second')
        with self.assertRaises(ValueError):
            module.claude.read_state(self.plugin)

    async def test_open_claude_expired_during_verification(self):
        await self.shared_claude()
        await self.talk.ensure()
        driver = self.talk.driver
        verify = driver.verify

        async def expire():
            await verify()
            if driver.queue:
                with module.claude.update(self.plugin) as state:
                    state['until'] = time.time() - 1

        driver.verify = expire
        self.discord.write(self.channel, 'late')
        await self.until(lambda: self.find(self.channel, 'Messages not sent'))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.find(self.channel, 'Delivery is unknown'))
        await self.send('rejoined')
        for _ in range(3):
            self.term.tick()
        self.assertEqual(self.term.prompts, ['rejoined'])

    async def test_open_claude_expired_before_claim(self):
        await self.shared_claude()
        await self.send('unclaimed')
        self.discord.write(self.channel, 'queued')
        await self.until(lambda: self.talk.driver.queue)
        with module.claude.update(self.plugin) as state:
            state['until'] = time.time() - 1
        self.term.tick()
        await self.until(lambda: self.find(self.channel, 'Messages not sent'))
        self.assertFalse(self.term.writes)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.talk.pending)
        self.assertFalse(self.find(self.channel, 'Delivery is unknown'))
        await self.send('next')
        for _ in range(3):
            self.term.tick()
        self.assertEqual(self.term.prompts, ['next'])

    async def test_open_claude_image_draft_and_replies(self):
        await self.shared_claude()
        term = self.term
        term.key, term.draft = b'\x0b', 'keep me'
        self.shortcuts.write_text(json.dumps(dict(bindings=[dict(context='Chat', bindings={'ctrl+k':'chat:stash'})])))
        self.bot.download = mock.AsyncMock(return_value=b'image')
        self.discord.write(self.channel, 'photo', attachments=[dict(filename='one image.png', content_type='image/png',
                                                                    url='https://cdn.discordapp.com/one', size=5)])
        await self.until(self.path.exists, 4)
        term.tick()
        self.assertEqual(term.stashed, 'keep me')
        self.assertTrue(term.delivery.hold(b' too'))
        for _ in range(4):
            term.tick()
        self.assertEqual(term.prompts, ['[Image #1] photo'])
        self.assertEqual(term.draft, 'keep me too')
        self.assertEqual(term.writes[0], term.key)
        term.hook('PreToolUse', tool_name='Bash', tool_input=dict(command='do work'))
        term.hook('Stop', last_assistant_message='Phone reply')
        await self.quiet(self.bot, self.channel)
        self.assertFalse(list(self.plugin.glob('*.png')))
        self.assertTrue(self.talk.joined)
        self.assertFalse(self.find(self.channel, 'Phone reply')['flags'] & module.SILENT)
        self.assertEqual([s for _, s in self.talk.steps], ['do work'])
        term.hook('UserPromptSubmit', prompt='computer')
        term.hook('Stop', last_assistant_message='PC reply')
        await self.until(lambda: self.find(self.channel, 'PC reply'))
        self.assertTrue(self.find(self.channel, 'PC reply')['flags'] & module.SILENT)
        self.assertEqual(str(self.discord.texts(self.channel)).count('PC reply'), 1)
        self.assertIn('Take over', [b['label'] for b in self.discord.buttons(self.find(self.channel, 'Joined'))])
        self.assertFalse(self.lines('prompts'))
        await self.until(lambda: not self.bot.history_lock.locked())

    def claude_file(self):
        path = self.data / 'history/claude/projects/-workspace' / f'{self.ONE}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def claude_writes(self, *entries):
        with self.claude_file().open('a') as stream:
            stream.writelines(entries)

    def claude_step(self, key, words, form='text', command='npm test'):
        """As in Claude Code 2.1.358: the step is reported first, its message is saved a little later."""
        self.term.hook('PreToolUse', tool_name='Bash', tool_input=dict(command=command))
        part = dict(type='text', text=words) if form == 'text' else dict(type='thinking', thinking=words, signature='x')
        mark = {} if form == 'text' else dict(thinkingDisplay=form)
        self.claude_writes(
            self.claude_record(f'{key}-hidden', [dict(type='thinking', thinking='', signature='x')], 'assistant', 'tool_use', thinkingDisplay='updates'),
            self.claude_record(key, [part], 'assistant', 'tool_use', **mark),
            self.claude_record(f'{key}-call', [dict(type='tool_use', id=f'{key}-call', name='Bash', input=dict(command=command))], 'assistant', 'tool_use'),
            self.claude_record(f'{key}-result', [dict(type='tool_result', tool_use_id=f'{key}-call', content='tool output')]))

    def claude_ends(self, key, words):
        # The hook comes first, too.
        self.term.hook('Stop', last_assistant_message=words)
        self.claude_writes(self.claude_record(key, [dict(type='text', text=words)], 'assistant'))

    def shown(self, *words):
        """How often each text is in the channel, and in which order they first appear."""
        texts = self.discord.texts(self.channel)
        first = [next((i for i, text in enumerate(texts) if word in text), None) for word in words]
        self.assertEqual(first, sorted(first, key=lambda at: (at is None, at)), texts)
        return [sum(word in text for text in texts) for word in words]

    async def join_open_claude(self):
        """Join with a first message from Discord."""
        await self.shared_claude()
        await self.send('first')
        for _ in range(4):
            self.term.tick()
        self.assertEqual(self.term.prompts, ['first'])
        self.claude_writes(self.claude_record('p1', 'first'))
        await self.until(lambda: self.talk.driver.client)

    async def test_open_claude_words_between_steps(self):
        await self.join_open_claude()
        self.claude_step('a', 'I look at **the tests** first.')
        await self.until(lambda: self.find(self.channel, 'the tests'), 5)
        self.claude_step('b', 'One fails, so I read it.', 'updates', 'cat a.test')
        await self.until(lambda: self.find(self.channel, 'One fails'), 5)
        self.claude_step('private', 'A private thought', 'summarized')
        self.claude_step('other', 'A private thought', 'omitted')
        self.claude_writes(self.claude_record('agent', [dict(type='text', text='Agent words')], 'assistant', 'tool_use', isSidechain=True),
                           self.claude_record('meta', [dict(type='text', text='Meta words')], 'assistant', 'tool_use', isMeta=True))
        self.claude_step('c', f'The key is {SECRET}. ' + 'long ' * 900 + 'end')
        self.claude_ends('r1', 'All tests pass.')
        await self.quiet(self.bot, self.channel)
        self.assertEqual(self.shown('the tests', 'One fails', 'The key is', 'All tests pass.'), [1, 1, 1, 1])
        text = '\n'.join(self.discord.texts(self.channel))
        for word in ('private', 'Agent words', 'Meta words', SECRET, 'tool output'):
            self.assertNotIn(word, text)
        self.assertEqual(len(re.findall(r'\blong\b', text)), 900)  # In several messages
        for word in ('the tests', 'One fails', 'The key is'):
            self.assertTrue(self.find(self.channel, word)['flags'] & module.SILENT, word)
        self.assertFalse(self.find(self.channel, 'All tests pass.')['flags'] & module.SILENT)
        # The same for work that starts on the computer, without a notification.
        self.term.hook('UserPromptSubmit', prompt='typed here')
        self.claude_writes(self.claude_record('p2', 'typed here'))
        self.claude_step('d', 'I check it once more.')
        self.claude_ends('r2', 'Still fine.')
        await self.until(lambda: self.find(self.channel, 'Still fine.'))
        await self.quiet(self.bot, self.channel)
        self.assertEqual(self.shown('typed here', 'once more', 'Still fine.'), [1, 1, 1])
        self.assertTrue(self.find(self.channel, 'Still fine.')['flags'] & module.SILENT)

    async def test_open_claude_words_after_leaving(self):
        """Leaving, a restart of the bot and rejoining in the middle of a turn repeat nothing and lose nothing."""
        await self.join_open_claude()
        self.claude_step('a', 'Before the restart.')
        await self.until(lambda: self.find(self.channel, 'Before the restart.'), 5)
        await self.quiet_words()
        await self.end(self.bot)
        self.claude_step('b', 'Nobody watched this.', 'updates')
        self.bot = await self.begin()
        self.talk = self.bot.talks[self.channel]
        await self.until(lambda: self.bot.recovered.is_set() and not self.talk.record.get('recover'))
        for _ in range(3):
            await self.bot.look_for_work()
        await self.until(lambda: self.find_box('Nobody watched this.'), 5)
        self.claude_step('c', 'Just before the rejoin.')
        self.discord.write(self.channel, 'second')
        await self.until(lambda: self.talk.joined, 5)
        self.claude_step('d', 'After the rejoin.', 'updates')
        self.claude_ends('r1', 'First reply.')
        await self.until(lambda: self.find(self.channel, 'First reply.'), 8)
        await self.until(self.path.exists, 5)
        for _ in range(4):
            self.term.tick()
        self.claude_writes(self.claude_record('p2', 'second'))
        self.claude_step('e', 'On to the second.')
        self.claude_ends('r2', 'Second reply.')
        await self.until(lambda: self.find(self.channel, 'Second reply.'), 8)
        await self.quiet(self.bot, self.channel)
        words = ('Before the restart.', 'Nobody watched this.', 'Just before the rejoin.', 'After the rejoin.', 'First reply.',
                 'On to the second.', 'Second reply.')
        self.assertEqual(self.shown(*words), [1] * 7)
        # The link ends, but the terminal stays open: following starts again.
        self.bot.config['join'] = False
        await self.until(lambda: not self.talk.joined, 5)
        for _ in range(3):
            await self.bot.look_for_work()
        self.assertEqual(self.shown(*words), [1] * 7)
        self.term.hook('UserPromptSubmit', prompt='third')
        self.claude_writes(self.claude_record('p3', 'third'))
        self.claude_step('f', 'Followed in a gray box.', 'updates')
        self.claude_ends('r3', 'Third reply.')
        await self.bot.look_for_work()
        await self.until(lambda: self.find_box('Third reply.'), 5)
        self.assertEqual(self.shown('third', 'Followed in a gray box.', 'Third reply.'), [1, 1, 1])
        # The terminal closes. The saved history has every message.
        page = module.terminal_page(self.data, 'claude', self.ONE)
        (self.home / 'messages.json').write_text(json.dumps([{key: row[key] for key in ('id', 'role', 'text', 'at')} for row in page['rows']]))
        self.note.unlink()
        await self.bot.look_for_work()
        await self.until(lambda: 'behind' not in self.talk.record, 5)
        self.assertEqual(self.shown(*words, 'third', 'Followed in a gray box.', 'Third reply.'), [1] * 10)

    async def quiet_words(self):
        await self.until(lambda: not self.talk.held and self.talk.events.empty(), 5)

    def find_box(self, words):
        return next((text for text in self.discord.texts(self.channel) if words in text), None)

    async def test_phone_shows_both_forms_of_an_update(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'two forms')
        await self.until(lambda: self.find(channel, 'All good.'))
        await self.quiet(bot, channel)
        text = self.discord.texts(channel)
        self.assertEqual([sum(word in line for line in text) for word in ('I read the tests.', 'All good.', 'Private')], [1, 1, 0])
        self.assertTrue(self.find(channel, 'I read the tests.')['flags'] & module.SILENT)
        self.assertFalse(self.find(channel, 'All good.')['flags'] & module.SILENT)

    async def test_open_claude_background_report(self):
        """A finished background task starts a turn that nobody typed."""
        await self.join_open_claude()
        self.claude_ends('r1', 'Started it.')
        await self.quiet(self.bot, self.channel)
        report = '<task-notification>\n<task-id>b1</task-id>\n<summary>Command finished</summary>\n</task-notification>'
        for number, silent in ((2, False), (3, True)):
            if silent:  # Now the last prompt comes from the computer.
                self.term.hook('UserPromptSubmit', prompt='typed here')
                self.claude_writes(self.claude_record('typed', 'typed here'))
                self.claude_ends('typed-reply', 'Started another.')
            self.term.hook('UserPromptSubmit', prompt=report)
            self.claude_writes(self.claude_record(f'report{number}', report))
            self.claude_step(f'step{number}', f'It is done, check {number}.')
            self.claude_ends(f'r{number}', f'Report {number}.')
            await self.until(lambda: self.find(self.channel, f'Report {number}.'))
            await self.quiet(self.bot, self.channel)
            self.assertEqual(self.shown(f'check {number}.', f'Report {number}.'), [1, 1])
            self.assertEqual(bool(self.find(self.channel, f'Report {number}.')['flags'] & module.SILENT), silent)
        self.assertNotIn('task-', '\n'.join(self.discord.texts(self.channel)))

    async def test_open_claude_says_that_a_message_waits(self):
        await self.join_open_claude()
        for words in ('more', 'and more'):
            self.discord.write(self.channel, words)
        await self.until(lambda: len(self.talk.driver.queue) == 2)
        await self.until(lambda: self.find(self.channel, 'after this reply'))
        self.claude_ends('r1', 'First reply.')
        for words in ('more', 'and more'):
            await self.until(self.path.exists, 5)
            for _ in range(4):
                self.term.tick()
            self.assertEqual(self.term.prompts[-1], words)
            await self.until(lambda: self.talk.driver.client)
            self.term.hook('Stop', last_assistant_message='Reply to ' + words)
        await self.quiet(self.bot, self.channel)
        self.assertEqual(self.shown('after this reply'), [1])
        self.assertTrue(self.find(self.channel, 'after this reply')['flags'] & module.SILENT)

    async def test_open_claude_words_need_no_file(self):
        """A new conversation has no file yet. An unreadable one keeps the session joined."""
        await self.shared_claude()
        self.term.hook('UserPromptSubmit', prompt='typed here')
        self.discord.write(self.channel, 'later')
        await self.until(lambda: self.talk.joined)
        self.claude_writes(self.claude_record('p1', 'typed here'))
        self.claude_step('a', 'The file is new.')
        await self.until(lambda: self.find(self.channel, 'The file is new.'), 5)
        with mock.patch.object(self.talk.driver, 'read', side_effect=OSError('disk')):
            self.claude_step('b', 'Written meanwhile.')
            await asyncio.sleep(1.2)
            self.assertTrue(self.talk.joined)
        self.assertEqual(sum('Cannot read the open Claude' in line for line in self.logs), 1)
        await self.until(lambda: self.find(self.channel, 'Written meanwhile.'), 5)
        # Claude can replace the file. Older words are not new.
        path = self.claude_file()
        copy = path.with_suffix('.new')
        copy.write_text(self.claude_record('old', [dict(type='text', text='Long ago.')], 'assistant', 'tool_use') + path.read_text())
        os.replace(copy, path)
        self.claude_step('c', 'In the new file.')
        self.claude_ends('r1', 'Done here.')
        await self.until(lambda: self.find(self.channel, 'Done here.'))
        self.assertEqual(self.shown('The file is new.', 'Written meanwhile.', 'In the new file.', 'Done here.'), [1] * 4)
        self.assertFalse(self.find(self.channel, 'Long ago.'))

    def footer(self, channel):
        """The note at the end of the channel. There is at most one."""
        notes = [m for m in self.discord.messages[channel] if '📊' in (m.get('content') or '') and 'Working' not in m['content']]
        self.assertLessEqual(len(notes), 1, [m['content'] for m in notes])
        return notes[0]['content'] if notes and notes[0] is self.discord.messages[channel][-1] else ''

    async def test_note_shows_background_work_and_usage(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'measured')
        await self.until(lambda: 'Watch the CI' in self.footer(channel) and 'Context 29k of 1M' in self.footer(channel))
        note, message = self.footer(channel), self.discord.messages[channel][-1]
        self.assertRegex(note, r'(?s)Still running in the background.*\n• Watch the CI \\\[redacted\\\] · started <t:\d+:R>\n• Review the code · started <t:\d+:R>\n'
                               r'-# 📊 Context 29k of 1M \(3%\) · ⚠️ 5-hour limit 18% left, resets <t:\d+:t> · weekly limit 86% left, resets <t:\d+:f>$')
        self.assertTrue(message['flags'] & module.SILENT)
        self.assertEqual([b['label'] for b in self.discord.buttons(message)], ['Stop it'])
        self.assertIn('2 background tasks: Watch the CI', bot.summary())
        self.assertIn('Claude, account work: ⚠️ 5-hour limit 18% left', bot.summary())
        driver = bot.talks[channel].driver
        await driver.control(dict(subtype='end-a-task'))
        await self.until(lambda: 'Watch the CI' not in self.footer(channel) and 'Review the code' in self.footer(channel))
        self.assertIs(self.discord.messages[channel][-1], message)  # Updated in place
        # While the assistant works, its status shows the same, and the note is away.
        self.discord.write(channel, 'slow work')
        status = await self.until(lambda: self.find(channel, 'Working'))
        await self.until(lambda: not any('Still running' in (m.get('content') or '') for m in self.discord.messages[channel]))
        self.assertIn('Review the code', status['content'])
        self.assertIn('5-hour limit 18% left', status['content'])
        self.discord.press(channel, 'stop:' + channel)
        await self.until(lambda: 'Review the code' in self.footer(channel))
        await driver.control(dict(subtype='end-a-task'))
        await self.until(lambda: 'Still running' not in self.footer(channel) and self.footer(channel).startswith('-# 📊 Context'))
        self.assertFalse(self.discord.buttons(self.discord.messages[channel][-1]))

    async def test_background_work_of_a_followed_claude_session(self):
        """Nobody has written in the channel, so the bot has not joined and only follows the terminal."""
        await self.shared_claude()
        self.claude_writes(self.claude_record('u1', 'Look at the CI'))
        shown = lambda: [m['content'] for m in self.discord.messages[self.channel] if 'Open on your computer' in m['content']]
        await self.poll_computer(self.bot)
        self.assertRegex(shown()[0], r'^💻 \*\*Open on your computer\*\* · Last activity <t:\d+:R>$')
        self.term.hook('UserPromptSubmit', prompt='Look at the CI')
        tasks = [dict(id=f'b{n}', type='shell', status='running', description=f'Wait for {SECRET} {n}') for n in range(6)]
        self.term.hook('Stop', last_assistant_message='I wait.', background_tasks=tasks, session_crons=[{}, {}])
        await self.poll_computer(self.bot)
        line = lambda n: fr'• Wait for \\\[redacted\\\] {n} · started <t:\d+:R>\n'
        self.assertRegex(shown()[0], r'(?s)^💻 \*\*Open on your computer.*\n🔄 \*\*Running in the background\*\*\n' + ''.join(map(line, range(5))) + r'• and 1 more\n• ⏰ 2 scheduled prompts$')
        edits = len(self.discord.requests)
        await self.poll_computer(self.bot)
        self.assertEqual(len(self.discord.requests), edits)  # Nothing changed.
        # A time that makes no sense is left out. It must not hide the replies.
        file = self.plugin / 'state'
        saved = json.loads(file.read_text())
        for number, bad in enumerate((float('nan'), float('inf'), -5, 1e300, 10**400, time.time() + 86400)):
            saved['work']['background'][number % 6][2] = bad
        file.write_text(json.dumps(saved))
        self.claude_writes(self.claude_record('a1', 'The reply on the computer', 'assistant'))
        await self.poll_computer(self.bot)
        self.assertIn('The reply on the computer', str(self.discord.messages[self.channel]))
        self.assertRegex(shown()[0], r'(?s)\[redacted\\\] 0\n.*\[redacted\\\] 4\n')
        # The report of a task takes it away, and the end of the session everything.
        self.term.hook('UserPromptSubmit', prompt='<task-notification>\n<task-id>b0</task-id>\n</task-notification>')
        await self.poll_computer(self.bot)
        self.assertNotIn('more', shown()[0])
        self.assertEqual(len(shown()), 1)
        self.assertFalse(self.talk.driver)
        self.note.write_text(json.dumps(dict(json.loads(self.note.read_text()), ended=int(time.time()))))
        await self.poll_computer(self.bot)
        self.assertEqual(shown(), [])
        self.assertIn('💻 Computer session ended.', self.discord.texts(self.channel))

    async def test_note_for_codex(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'measured', 'codex')
        await self.until(lambda: 'npm run watch' in self.footer(channel) and '📊' in self.footer(channel))
        self.assertRegex(self.footer(channel), r'• npm run watch · started <t:\d+:R>\n-# 📊 Context 14k of 258k \(5%\) · weekly limit 88% left, resets <t:\d+:f>$')
        # The app server says nothing when a background terminal ends. The bot asks now and then.
        talk = bot.talks[channel]
        with mock.patch.object(talk.driver, 'rpc', return_value=dict(data=[])), mock.patch.object(module, 'CHECK_WORK', .1):
            talk.look()
            await self.until(lambda: 'npm run watch' not in self.footer(channel) and self.footer(channel))

    async def test_note_after_a_restart(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'measured')
        await self.until(lambda: 'Watch the CI' in self.footer(channel) and not bot.talks[channel].unhandled)
        await self.end(bot, crash=True)
        self.assertTrue(self.footer(channel))
        bot = await self.begin()
        await self.until(lambda: not self.footer(channel) and bot.recovered.is_set())
        self.assertNotIn('note', bot.store.state['channels'][channel])
        self.discord.write(channel, 'measured')
        await self.until(lambda: 'Watch the CI' in self.footer(channel))
        await self.end(bot)
        self.assertFalse(self.footer(channel))

    async def test_note_of_an_open_claude_session(self):
        limits = mock.AsyncMock(return_value=[('5-hour limit', 6, time.time() + 3600)])
        self.enterContext(mock.patch.object(module.sessions.OpenClaude, 'limits', limits))
        await self.join_open_claude()
        self.term.hook('PreToolUse', tool_name='Bash', tool_input=dict(command='sleep 900', description='Wait for the CI', run_in_background=True))
        tasks = [dict(id='b1', type='shell', status='running', description='Wait for the CI', command='sleep 900'),
                 dict(id='a1', type='subagent', status='running', description='Review the code'),
                 dict(id='b0', type='shell', status='completed', description='An old one')]
        size = dict(context_window=dict(context_window_size=1000000))
        self.term.hook('Stop', last_assistant_message='I wait for both.', background_tasks=tasks, session_crons=[{}], **size)
        reply = json.loads(self.claude_record('r1', [dict(type='text', text='I wait for both.')], 'assistant'))
        reply['message']['usage'] = dict(input_tokens=5, cache_read_input_tokens=120000, cache_creation_input_tokens=2000, output_tokens=95)
        self.claude_writes(json.dumps(reply) + '\n')
        await self.until(lambda: '5-hour limit 94% left' in self.footer(self.channel) and '122k' in self.footer(self.channel))
        self.assertRegex(self.footer(self.channel), r'(?s)Still running in the background.*\n• Wait for the CI · started <t:\d+:R>\n• Review the code · started <t:\d+:R>\n'
                                                  r'• ⏰ 1 scheduled prompt\n-# 📊 Context 122k of 1M \(12%\) · 5-hour limit 94% left, resets <t:\d+:t>$')
        self.assertFalse(self.discord.buttons(self.discord.messages[self.channel][-1]))  # The terminal alone can stop them.
        self.assertEqual(self.talk.state(), 'working')
        # The report of the first task starts a turn. The task is not running any more.
        self.term.hook('UserPromptSubmit', prompt='<task-notification>\n<task-id>b1</task-id>\n</task-notification>')
        status = await self.until(lambda: self.find(self.channel, 'Working'))
        self.assertIn('Review the code', status['content'])
        self.assertNotIn('Wait for the CI', status['content'])
        self.term.hook('Stop', last_assistant_message='CI is green.', background_tasks=[], session_crons=[], **size)
        await self.until(lambda: self.footer(self.channel).startswith('-# 📊 Context'))
        self.assertEqual(limits.call_count, 1)  # Not after every reply
        # A terminal that an older version opened does not report tasks.
        self.term.hook('UserPromptSubmit', prompt='next')
        self.term.hook('Stop', last_assistant_message='Fine.')
        await self.until(lambda: self.find(self.channel, 'Fine.'))
        await self.quiet(self.bot, self.channel)
        self.assertTrue(self.footer(self.channel).startswith('-# 📊 Context'))
        # A timer types into the open session, like any other message.
        self.bot.store.state['timers']['claude:' + self.ONE] = [dict(id='t1', text='timed text', every=3600, next=time.time() - 1)]
        await self.bot.run_timer('claude:' + self.ONE, self.bot.store.state['timers']['claude:' + self.ONE][0])
        await self.until(self.path.exists, 5)
        for _ in range(4):
            self.term.tick()
        self.assertEqual(self.term.prompts[-1], 'timed text')
        self.term.hook('Stop', last_assistant_message='Timed reply.')
        await self.until(lambda: self.find(self.channel, 'Timed reply.'))
        self.assertFalse(self.find(self.channel, 'Timed reply.')['flags'] & module.SILENT)
        await self.leave_joined()
        await self.until(lambda: not self.talk.unhandled)
        self.assertFalse(sum('📊' in text for text in self.discord.texts(self.channel)))  # Nobody keeps it current now.

    async def test_an_open_session_is_linked_again_without_a_message(self):
        self.enterContext(mock.patch.object(module.sessions.OpenClaude, 'limits', mock.AsyncMock(return_value=[])))
        self.enterContext(mock.patch.multiple(module, RELINK=.2, LOOK=.2))
        looking = lambda: self.bot.tasks.append(asyncio.create_task(self.bot.look_loop()))
        await self.shared_claude()
        looking()
        # Nobody wrote in this channel. It only follows the computer.
        for _ in range(3):
            await self.bot.look_for_work()
            await asyncio.sleep(.1)
        self.assertFalse(self.talk.joined)
        await self.talk.ensure()
        await self.until(lambda: self.find(self.channel, 'Joined the open'))
        joined = lambda: sum('Joined the open' in t for t in self.discord.texts(self.channel))
        # The terminal is opened again.
        old = json.loads(self.note.read_text())
        self.note.write_text(json.dumps(dict(old, ended=time.time())))
        await self.until(lambda: not self.talk.joined and self.find(self.channel, 'Left the open'), 8)
        self.note.unlink()
        pid, start = self.launch(conversation=self.ONE)
        self.note = self.data / 'conversations' / f'launch-{pid}-{start}.json'
        self.note.write_text(json.dumps(dict(json.loads(self.note.read_text()), join=True)))
        self.plugin = self.note.parent / f'questions-{pid}-{start}'
        module.claude.prepare(self.plugin, True)
        self.term = ClaudeTerminal(self.data, self.plugin, self.ONE)
        self.path = self.note.parent / f'deliver-{pid}'
        await self.until(lambda: self.talk.joined, 8)
        await self.until(lambda: joined() == 1)
        self.assertEqual(self.term.prompts, [])
        # What runs on the computer appears without a message from the phone.
        self.term.hook('UserPromptSubmit', prompt='typed')
        self.term.hook('Stop', last_assistant_message='Fine.', background_tasks=[dict(id='b1', status='running', description='Wait for the CI')], session_crons=[])
        await self.until(lambda: any('Wait for the CI' in t for t in self.discord.texts(self.channel)))
        # So does a restart of the bot, but not with the setting off.
        await self.end(self.bot)
        self.bot = await self.begin()
        looking()
        self.talk = self.bot.talks[self.channel]
        await self.until(lambda: self.talk.joined, 8)
        await self.leave_joined()
        for _ in range(3):
            await self.bot.look_for_work()
            await asyncio.sleep(.1)
        self.assertFalse(self.talk.joined)
        # A takeover is ending this terminal. The bot does not go back into it.
        self.bot.config['join'] = True
        async with self.talk.switching:
            await asyncio.sleep(2)
            self.assertFalse(self.talk.joined)
        self.bot.config['join'] = False
        await asyncio.sleep(.3)
        await self.leave_joined()
        self.bot.config['join'] = True
        # A link that breaks at once is tried less and less often.
        attempts = []
        async def refuse():
            attempts.append(time.monotonic())
            return False
        with mock.patch.object(self.talk, 'join', refuse):
            await asyncio.sleep(2)
        self.assertTrue(2 <= len(attempts) <= 5, attempts)
        await self.until(lambda: self.talk.joined, 12)

    async def test_note_after_a_rejoin(self):
        """The hooks remember what runs, also while no bot is connected."""
        self.enterContext(mock.patch.object(module.sessions.OpenClaude, 'limits', mock.AsyncMock(return_value=[])))
        await self.shared_claude()
        self.term.hook('UserPromptSubmit', prompt='typed')
        self.term.hook('PreToolUse', tool_name='Bash', tool_input=dict(command='sleep 900', description='Wait for the CI', run_in_background=True))
        tasks = [dict(id='b1', status='running', description='Wait for the CI'), dict(id='a1', status='running', description='Review the code')]
        self.term.hook('Stop', background_tasks=tasks, session_crons=[])
        await self.talk.ensure()
        await self.until(lambda: any('Wait for the CI' in text for text in self.discord.texts(self.channel)))
        await self.leave_joined()
        await self.until(lambda: not any('Still running' in text for text in self.discord.texts(self.channel)))
        self.term.hook('UserPromptSubmit', prompt='<task-notification>\n<task-id>b1</task-id>\n</task-notification>')
        self.term.hook('Stop', background_tasks=tasks[1:], session_crons=[])
        self.bot.config['join'] = True
        await self.talk.ensure()
        await self.until(lambda: any('Review the code' in text for text in self.discord.texts(self.channel)))
        self.assertFalse(any('Wait for the CI' in text for text in self.discord.texts(self.channel)))
        # Nothing in the file of the hooks can end the channel.
        with module.claude.update(self.plugin, timeout=1) as state:
            state['work'] = dict(background=[1, ['x'], [2, 3, 4], None], scheduled='many', window=[])
        self.term.hook('UserPromptSubmit', prompt='next')
        self.term.hook('Stop', last_assistant_message='Fine.')
        await self.until(lambda: self.find(self.channel, 'Fine.'))

    async def measured(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'measured')
        await self.until(lambda: 'Watch the CI' in self.footer(channel))
        talk = bot.talks[channel]
        await self.until(lambda: not talk.looking and not talk.finishing and not talk.unhandled)
        return bot, channel, bot.store.state['channels'][channel]['note']

    async def test_note_recovers_when_discord_fails(self):
        with mock.patch.object(module, 'CHECK_WORK', .2):
            bot, channel, note = await self.measured()
            driver = bot.talks[channel].driver
            await driver.control(dict(subtype='end-a-task'))
            await self.until(lambda: 'Watch the CI' not in self.footer(channel))
            path = f'/channels/{channel}/messages'
            self.discord.failures[f'PATCH {path}/{note}'] = [503] * 5
            self.discord.failures[f'POST {path}'] = [500] * 2
            await driver.control(dict(subtype='end-a-task'))
            await self.until(lambda: self.footer(channel).startswith('-# 📊'), 25)

    async def test_note_is_never_left_behind(self):
        with mock.patch.object(module, 'CHECK_WORK', .2):
            bot, channel, note = await self.measured()
            path = f'DELETE /channels/{channel}/messages/{note}'
            self.discord.failures[path] = [503] * 3
            self.discord.write(channel, 'hello')
            await self.until(lambda: 'Echo: hello' in self.discord.texts(channel))
            await self.until(lambda: sum('Still running' in text for text in self.discord.texts(channel)) == 1 and self.footer(channel), 20)
            await self.until(lambda: 'old_notes' not in bot.store.state['channels'][channel])
            # The same after a crash. Somebody can also have deleted it by hand.
            note = bot.store.state['channels'][channel]['note']
            await self.end(bot, crash=True)
            self.discord.failures[f'DELETE /channels/{channel}/messages/{note}'] = [503] * 3 + [404]
            bot = await self.begin()
            await self.until(lambda: bot.recovered.is_set() and 'old_notes' not in bot.store.state['channels'][channel], 20)

    async def test_note_goes_with_the_conversation_to_the_computer(self):
        bot, channel, _ = await self.measured()
        driver = bot.talks[channel].driver
        for _ in range(2):
            await driver.control(dict(subtype='end-a-task'))
            await asyncio.sleep(.3)
        await self.until(lambda: self.footer(channel).startswith('-# 📊') and not bot.talks[channel].busy)
        self.assertTrue(await bot.release('claude', driver.identity))
        await self.until(lambda: not any('📊' in text for text in self.discord.texts(channel)))

    async def test_moved_status_is_never_left_behind(self):
        bot = await self.begin()
        with mock.patch.object(module, 'MOVE_STATUS', .2), mock.patch.object(module, 'CHECK_WORK', .3):
            channel = await self.talk(bot, 'slow work')
            status = (await self.until(lambda: self.find(channel, 'Working')))['id']
            self.discord.failures[f'DELETE /channels/{channel}/messages/{status}'] = [503] * 3
            await bot.talks[channel].say('Something in between')
            await self.until(lambda: 'Working' in self.discord.texts(channel)[-1], 8)
            self.assertIn(status, bot.store.state['channels'][channel].get('old_notes', []))  # Also known after a crash
            await self.until(lambda: sum('Working' in text for text in self.discord.texts(channel)) == 1, 15)
            self.discord.press(channel, 'stop:' + channel)
            await self.quiet(bot, channel)

    async def test_note_forgets_a_finished_codex_agent(self):
        bot, channel, talk = await self.shared_codex()
        await talk.ensure()
        driver, child, state = talk.driver, '33333333-0000-4000-8000-000000000003', ['active']
        rpc = driver.rpc

        async def answer(method, params, timeout=60):
            if method == 'thread/read':
                return dict(thread=dict(id=child, agentNickname='Reviewer', status=dict(type=state[0])))
            return await rpc(method, params, timeout)
        with mock.patch.object(driver, 'rpc', answer), mock.patch.object(module, 'CHECK_WORK', .2):
            for end in ('event', 'question'):
                driver.children.add(child)
                talk.look()
                await self.until(lambda: any('Reviewer' in text for text in self.discord.texts(channel)))
                if end == 'event':
                    await driver._message(dict(method='turn/completed', params=dict(threadId=child, turn=dict(id='x', status='completed'))))
                else:
                    state[0] = 'idle'
                await self.until(lambda: not any('Reviewer' in text for text in self.discord.texts(channel)))

    async def test_note_keeps_a_workflow_after_a_failed_check(self):
        bot = await self.begin()
        with mock.patch.object(conversation, 'local_workflows', return_value=['Fix the bug (12345678, consumer)']) as probe, \
                mock.patch.object(module, 'CHECK_WORK', .2):
            channel = await self.talk(bot, 'hello')
            await self.until(lambda: any('Fix the bug' in text for text in self.discord.texts(channel)))
            probe.return_value = None
            calls = probe.call_count
            await self.until(lambda: probe.call_count > calls + 2)
            self.assertTrue(any('Fix the bug' in text for text in self.discord.texts(channel)))
            self.discord.interact(2, dict(name='stop'), channel)
            await self.until(lambda: any('Only background work' in str(a) for a in self.discord.callbacks.values()))
            probe.return_value = []
            await self.until(lambda: not any('Fix the bug' in text for text in self.discord.texts(channel)))

    async def test_note_looks_again_for_what_started_meanwhile(self):
        bot = await self.begin()
        found, slow = [[], ['Second (12345678, worker)']], threading.Event()

        def probe(pid, started):
            slow.wait(3)
            return found.pop(0) if len(found) > 1 else found[0]
        with mock.patch.object(conversation, 'local_workflows', side_effect=probe):
            channel = await self.talk(bot, 'one')
            await self.until(lambda: 'Echo: one' in self.discord.texts(channel) and bot.talks[channel].looking)
            self.discord.write(channel, 'two')
            await self.until(lambda: bot.talks[channel].look_again)
            slow.set()
            await self.until(lambda: any('Second' in text for text in self.discord.texts(channel)))

    async def test_leaving_goes_on_when_the_note_fails(self):
        self.enterContext(mock.patch.object(module.sessions.OpenClaude, 'limits', mock.AsyncMock(return_value=[('5-hour limit', 6, time.time() + 3600)])))
        await self.join_open_claude()
        with mock.patch.object(self.talk, '_place_note', side_effect=ConnectionError('gone')):
            self.claude_ends('r1', 'The reply.')
            await self.quiet(self.bot, self.channel)
            await self.leave_joined()
            await self.until(lambda: self.find(self.channel, 'Left the open'), 5)
        self.assertTrue(any('note was not updated' in line for line in self.logs))
        self.assertNotIn('joined', self.talk.record)

    async def test_usage_numbers(self):
        now = time.time()
        self.assertEqual(text.usage((29257, 1000000), [('5-hour limit', 82.4, now + 60), ('weekly limit', 14, None)]),
                         f'-# 📊 Context 29k of 1M (3%) · ⚠️ 5-hour limit 17% left, resets <t:{int(now+60)}:t> · weekly limit 86% left')
        self.assertEqual(text.usage((950, None), [('5-hour limit', 82, now - 60)]), '-# 📊 Context 950 tokens')  # It was reset.
        self.assertEqual([text.usage(None, []), text.usage((0, 5), None)], ['', ''])
        self.assertEqual([text.amount(n) for n in (999, 1000, 258400, 999600, 1250000)], ['999', '1k', '258k', '1M', '1.2M'])
        codex = conversation.CodexDriver('cx', '/', 'work', None)
        primary = dict(usedPercent=12, windowDurationMins=300, resetsAt=now + 60)
        weekly = dict(usedPercent=80, windowDurationMins=10080, resetsAt=now + 9000)
        self.assertEqual([row[:2] for row in codex.merged(dict(limitId='codex', primary=primary, secondary=weekly))], [('5-hour limit', 12), ('weekly limit', 80)])
        # Updates leave out what did not change, and some are for another limit.
        self.assertEqual([row[:2] for row in codex.merged(dict(primary=dict(usedPercent=13), secondary=None))], [('5-hour limit', 13), ('weekly limit', 80)])
        self.assertFalse(codex.merged(dict(limitId='codex-other', primary=dict(primary, usedPercent=99))))
        self.assertEqual(conversation.codex_limits(codex.rate)[0][1], 13)
        claude = conversation.ClaudeDriver('cx', '/', 'work', mock.AsyncMock())
        await claude._message(dict(type='assistant', message=dict(model='claude-a', content=[], usage=dict(input_tokens=500000))))
        await claude._message(dict(type='result', modelUsage={'claude-a': dict(contextWindow=200000), 'claude-a[1m]': dict(contextWindow=1000000), 'b': dict(contextWindow=5000000)}))
        self.assertEqual(claude.context, (500000, 1000000))

    async def test_status_returns_to_the_end(self):
        """Words between the steps push the status up."""
        with mock.patch.object(module, 'MOVE_STATUS', .3):
            await self.join_open_claude()
            self.claude_step('a', 'I look at the tests.', command='cat a.test')
            await self.until(lambda: self.find(self.channel, 'I look at the tests.'), 5)
            await self.until(lambda: 'Working' in self.discord.texts(self.channel)[-1], 6)
            self.assertIn('cat a.test', self.discord.texts(self.channel)[-1])
            await self.until(lambda: self.shown('Working') == [1], 5)
            event = dict(hook_event_name='PermissionRequest', session_id=self.ONE, tool_name='Bash', tool_input=dict(command='rm x'))
            threading.Thread(target=module.claude.session, args=(self.plugin, event), daemon=True).start()
            await self.until(lambda: self.find(self.channel, 'rm x'), 5)
            await asyncio.sleep(1)
            self.assertIn('rm x', self.discord.texts(self.channel)[-1])  # A question stays at the end.
            self.term.hook('PostToolUse', tool_name='Bash')
            self.claude_ends('r1', 'All good.')
            await self.quiet(self.bot, self.channel)
            self.assertEqual(self.shown('Working'), [0])
            self.assertEqual(self.shown('Done after'), [1])

    async def leave_joined(self):
        """The link ends, but the terminal stays open."""
        self.bot.config['join'] = False
        await self.until(lambda: not self.talk.joined, 5)

    async def follow(self, rounds=3):
        for _ in range(rounds):
            await self.until(lambda: not self.talk.unhandled and not self.talk.held, 8)
            await self.bot.look_for_work()

    async def test_nothing_twice_after_a_second_visit_and_a_crash(self):
        await self.join_open_claude()
        self.claude_ends('r1', 'Reply one.')
        await self.quiet(self.bot, self.channel)
        await self.leave_joined()
        await self.until(lambda: self.find(self.channel, 'Left the open'))
        self.bot.config['join'] = True
        await asyncio.sleep(.05)
        await self.talk.ensure()
        self.term.hook('UserPromptSubmit', prompt='typed later')
        self.claude_writes(self.claude_record('p2', 'typed later'))
        self.claude_ends('r2', 'Reply two.')
        await self.until(lambda: self.find(self.channel, 'Reply two.'))
        await self.quiet(self.bot, self.channel)
        talk = self.talk
        talk.driver.closing = True  # The bot is gone without a word.
        talk.driver.watcher.cancel()
        with mock.patch.object(talk.driver, 'process', mock.Mock()):
            await self.end(self.bot, crash=True)
        self.talk = None
        state = json.loads((self.data / 'discord/state.json').read_text())['channels'][self.channel]
        self.assertTrue(state.get('participating'))
        self.config['join'] = False
        self.bot = await self.begin()
        self.talk = self.bot.talks[self.channel]
        await self.until(lambda: self.bot.recovered.is_set() and not self.talk.record.get('recover'))
        await self.follow()
        self.assertEqual(self.shown('Reply one.', 'typed later', 'Reply two.'), [1, 1, 1])

    async def test_following_shows_repeated_words_again(self):
        """A receipt of a long joined session never hides a later message with the same text."""
        await self.join_open_claude()
        self.claude_ends('r1', 'Reply one.')
        await self.until(lambda: self.find(self.channel, 'Reply one.'))
        for number, (prompt, reply) in enumerate([('continue', 'Done.')] + [(f'question {n}', f'answer {n}.') for n in range(11)]):
            self.term.hook('UserPromptSubmit', prompt=prompt)
            self.claude_writes(self.claude_record(f'p{number}', prompt))
            self.claude_ends(f'a{number}', reply)
        await self.until(lambda: self.find(self.channel, 'answer 10.'))
        await self.quiet(self.bot, self.channel)
        await self.leave_joined()
        await self.follow()
        self.assertEqual(self.shown('continue', 'Done.', 'question 10', 'answer 10.'), [1] * 4)
        self.claude_writes(self.claude_record('again', 'continue'), self.claude_record('done', [dict(type='text', text='Done.')], 'assistant'))
        await self.follow()
        self.assertEqual(self.shown('continue', 'Done.'), [2, 2])

    async def test_open_claude_joined_during_a_command(self):
        """The words of an earlier phone-only turn are not new when a command runs on the computer."""
        await self.shared_claude()
        self.claude_writes(self.claude_record('p0', 'phone prompt'),
                           self.claude_record('u0', [dict(type='text', text='Old update.')], 'assistant', 'tool_use'),
                           self.claude_record('e0', [dict(type='text', text='Old reply.')], 'assistant'))
        await asyncio.sleep(.05)
        self.talk.record['shown'] = self.talk.record['own'] = time.time()
        self.term.hook('UserPromptSubmit', prompt='/review')
        self.claude_writes(self.claude_record('s0', '<command-message>review</command-message>\n<command-name>/review</command-name>'))
        self.claude_step('n', 'New update.')
        self.discord.write(self.channel, 'hi')
        await self.until(lambda: self.find(self.channel, 'New update.'))
        self.assertFalse(self.find_box('Old update.'))

    async def test_open_claude_words_before_their_question(self):
        """Claude saves the reason for a request just after the request."""
        await self.join_open_claude()
        for number in range(4):
            await asyncio.sleep(.13 * number)
            self.term.hook('PreToolUse', tool_name='Bash', tool_input=dict(command='rm x'))
            event = dict(hook_event_name='PermissionRequest', session_id=self.ONE, tool_name='Bash', tool_input=dict(command=f'rm file{number}'))
            threading.Thread(target=module.claude.session, args=(self.plugin, event), daemon=True).start()
            await asyncio.sleep(.2)
            self.claude_writes(self.claude_record(f'w{number}', [dict(type='text', text=f'Reason {number}.')], 'assistant', 'tool_use'))
            await self.until(lambda: self.find(self.channel, f'rm file{number}'), 6)
            self.assertEqual(self.shown(f'Reason {number}.', f'rm file{number}'), [1, 1])
            self.term.hook('PostToolUse', tool_name='Bash')
            await self.until(lambda: not self.talk.driver.asks)
        self.claude_ends('r1', 'Deleted.')
        await self.quiet(self.bot, self.channel)

    async def test_open_claude_slow_posts_are_not_repeated(self):
        """Discord can be slower than a rejoin, or than following after the session was left."""
        for rejoin in (True, False):
            with self.subTest(rejoin=rejoin):
                if rejoin:
                    await self.join_open_claude()
                    reply = self.bot.reply

                    async def slow(channel, words, silent=False):
                        await asyncio.sleep(.6)
                        return await reply(channel, words, silent)
                    self.bot.reply = slow
                self.claude_step(f'a{rejoin}', f'First words {rejoin}.')
                self.claude_step(f'b{rejoin}', f'Second words {rejoin}.')
                await self.until(lambda: self.talk.held or not self.talk.events.empty(), 5)
                if rejoin:
                    with module.claude.update(self.plugin, timeout=1) as state:
                        state['until'] = 0  # The lease ran out.
                    await self.until(lambda: not self.talk.joined, 5)
                    self.discord.write(self.channel, 'again')
                    await self.until(lambda: self.talk.joined, 5)
                else:
                    self.claude_ends('r1', 'The reply.')
                    await self.until(lambda: not self.talk.driver.turn, 5)
                    await self.leave_joined()
                for _ in range(8):
                    await self.bot.look_for_work()
                    await asyncio.sleep(.25)
                await self.follow()
                self.assertEqual(self.shown(f'First words {rejoin}.', f'Second words {rejoin}.'), [1, 1])
        self.assertEqual(self.shown('The reply.'), [1])

    async def test_open_claude_slow_disk_keeps_the_session(self):
        await self.join_open_claude()
        read, slow = self.talk.driver.read, [4.6]  # Longer than the lease

        def delayed(page):
            time.sleep(slow.pop() if slow else 0)
            return read(page)
        self.talk.driver.read = delayed
        self.claude_step('a', 'Slow words.')
        await self.until(lambda: not slow, 6)
        self.claude_ends('r1', 'The reply.')
        await self.until(lambda: self.find(self.channel, 'Slow words.') and self.find(self.channel, 'The reply.'), 9)
        self.assertTrue(self.talk.joined)
        self.assertEqual(self.shown('Slow words.'), [1])
        self.assertEqual(self.shown('The reply.'), [1])

    async def test_open_claude_prompt_like_a_tag(self):
        await self.shared_claude()
        self.term.hook('UserPromptSubmit', prompt='typed')
        self.term.hook('Stop')
        for number, words in enumerate(('<command-line>: fatal error: x.h', '<task-notification> what is this?')):
            await self.send(words)
            for _ in range(4):
                self.term.tick()
            await self.until(lambda: self.talk.driver.client)
            self.term.hook('Stop', last_assistant_message=f'Because {number}.')
            await self.until(lambda: self.find(self.channel, f'Because {number}.'))
            self.assertFalse(self.find(self.channel, f'Because {number}.')['flags'] & module.SILENT)
            await self.quiet(self.bot, self.channel)
        self.term.hook('UserPromptSubmit', prompt='<command-line>: another error')
        self.term.hook('Stop')
        await self.until(lambda: self.find_box('another error'))

    async def test_open_claude_report_after_a_restart_notifies(self):
        await self.join_open_claude()
        self.claude_ends('r1', 'Started it.')
        await self.quiet(self.bot, self.channel)
        await self.end(self.bot)
        self.bot = await self.begin()
        self.talk = self.bot.talks[self.channel]
        await self.until(lambda: self.bot.recovered.is_set())
        await self.talk.ensure()
        self.assertTrue(self.talk.joined)
        self.term.hook('UserPromptSubmit', prompt='<task-notification>\n<task-id>b1</task-id>\n</task-notification>')
        self.claude_ends('r2', 'It is done.')
        await self.until(lambda: self.find(self.channel, 'It is done.'))
        self.assertFalse(self.find(self.channel, 'It is done.')['flags'] & module.SILENT)

    async def test_open_claude_queue_dialog_stash_and_stop(self):
        await self.shared_claude()
        term = self.term
        term.hook('UserPromptSubmit', prompt='typing')
        self.discord.write(self.channel, 'queued')
        await self.until(lambda: self.talk.joined and self.talk.driver.queue)
        self.assertFalse(self.path.exists())
        term.hook('Stop')
        await self.until(self.path.exists)
        term.dialog = True
        term.tick()
        self.assertFalse(term.writes)
        term.dialog = False
        term.stashed, term.draft = 'first', 'second'
        term.tick()
        await self.until(lambda: self.find(self.channel, 'second draft'))
        self.assertFalse(term.writes)
        term.draft = ''
        for _ in range(3):
            term.tick()
        self.assertEqual(term.prompts, ['queued'])
        self.assertEqual(term.draft, 'first')
        self.assertNotIn(term.key, term.writes)
        await self.until(lambda: self.talk.driver.turn)
        stop = asyncio.create_task(self.talk.stop())
        await self.until(self.path.with_suffix('.stop').exists)
        term.tick()
        await stop
        await self.quiet(self.bot, self.channel)
        self.assertEqual(term.writes.count(b'\x1b'), 1)
        self.assertTrue(self.talk.joined)

    async def test_open_claude_stale_display_and_uncertain_delivery(self):
        await self.shared_claude()
        for text in ('/clear', ' !ls', 'hello\x1b[201~', 'Exit', ' :q '):
            self.discord.write(self.channel, text)
        await self.until(lambda: str(self.discord.texts(self.channel)).count('Commands and control characters') == 5)
        self.assertFalse(self.path.exists())
        await self.send('once')
        term = self.term
        term.tick()
        self.assertEqual(len(term.writes), 1)
        term.hook('SessionEnd', reason='resume')
        term.identity, term.draft = self.TWO, ''
        term.hook('SessionStart')
        term.tick()
        self.assertFalse(term.prompts)
        await self.until(lambda: self.find(self.channel, 'Delivery is unknown'))
        self.assertFalse(self.talk.joined)
        self.assertFalse(await module.sessions.locate(self.bot, self.channel, self.talk.record))
        term.identity = self.ONE
        term.hook('SessionStart')
        await self.send('new')
        term.tick()
        term.tick()
        self.note.unlink()
        await self.until(lambda: not self.talk.joined)
        term.tick()
        self.assertEqual(term.prompts, ['new'])

    async def test_open_claude_closure_between_each_write(self):
        await self.shared_claude()
        self.bot.download = mock.AsyncMock(return_value=b'image')
        for stage in range(6):
            with self.subTest(stage=stage):
                term = ClaudeTerminal(self.data, self.plugin, self.ONE)
                term.draft = 'draft'
                self.discord.write(self.channel, f'photo {stage}', attachments=[dict(
                    filename='photo.png', content_type='image/png', url='https://cdn.discordapp.com/test', size=5)])
                await self.until(self.path.exists, 4)
                for _ in range(stage):
                    term.tick()
                term.hook('SessionEnd')
                term.local = None
                term.tick()
                await self.until(lambda: not self.talk.joined)
                self.assertEqual(term.prompts, [f'[Image #1] photo {stage}'] if stage >= 4 else [])
                self.assertFalse(self.path.exists())
                self.assertFalse(list(self.plugin.glob('*.png')))
                self.assertFalse(self.talk.pending)

    async def test_open_claude_disabled_restricted_and_ambiguous(self):
        await self.shared_claude()
        async def locate():
            return await module.sessions.locate(self.bot, self.channel, self.talk.record)
        self.assertTrue(await locate())
        self.bot.config['join'] = False
        self.assertFalse(await locate())
        self.bot.config['join'] = True
        self.shortcuts.write_text('{"bindings":[{"bindings":{"ctrl+x ctrl+s":"chat:stash"}}]}')
        self.assertFalse(await locate())
        self.shortcuts.unlink()
        self.talk.record['account'] = 'other'
        self.assertFalse(await locate())
        self.talk.record['account'] = 'work'
        original = json.loads(self.note.read_text())
        self.note.write_text(json.dumps(dict(original, project='/other')))
        self.assertFalse(await locate())
        self.note.write_text(json.dumps(original))
        pid, start = self.launch(started=int(time.time()) - 20, conversation=self.ONE)
        other = self.note.parent / f'launch-{pid}-{start}.json'
        other.write_text(json.dumps(dict(original, started=start)))
        root = self.note.parent / f'questions-{pid}-{start}'
        module.claude.prepare(root, True)
        ClaudeTerminal(self.data, root, self.ONE)
        self.assertFalse(await locate())
        other.unlink()
        self.assertTrue(await locate())
        (self.plugin / 'state').unlink()
        self.assertFalse(await locate())
        self.discord.write(self.channel, 'held')
        await self.until(lambda: self.find(self.channel, 'message is waiting'))
        self.assertFalse(self.talk.joined)

    async def test_open_claude_permission_hook_and_terminal_race(self):
        await self.shared_claude()
        await self.talk.ensure()
        self.term.hook('UserPromptSubmit', prompt='choose')
        spec = json.loads((self.plugin / 'hooks/hooks.json').read_text())['hooks']['PermissionRequest'][0]['hooks'][0]
        async def permission(name, **given):
            process = await asyncio.create_subprocess_shell(spec['command'], env=dict(CLAUDE_PLUGIN_ROOT=str(self.plugin)),
                                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            data = dict(session_id=self.ONE, hook_event_name='PermissionRequest', tool_name=name, tool_input=given)
            stdout, _ = await asyncio.wait_for(process.communicate(json.dumps(data).encode()), 6)
            return stdout and json.loads(stdout)['hookSpecificOutput']['decision']

        self.assertFalse(await permission('AskUserQuestion', questions=[dict(question=SECRET, isSecret=True)]))
        question = asyncio.create_task(permission('AskUserQuestion', questions=[dict(question='Choose?')]))
        await self.until(lambda: self.find(self.channel, 'Choose?'))
        self.discord.write(self.channel, 'yes')
        self.assertEqual((await question)['updatedInput']['answers'], {'Choose?':'yes'})
        self.term.hook('PostToolUse', tool_name='AskUserQuestion')
        approval = asyncio.create_task(permission('Bash', command='echo one'))
        await self.until(lambda: self.find(self.channel, 'echo one'))
        self.tap(self.channel, 'echo one', 'Allow once')
        self.assertEqual(await approval, dict(behavior='allow'))
        terminal = asyncio.create_task(permission('Bash', command='echo two'))
        await self.until(lambda: self.find(self.channel, 'echo two'))
        key = next(iter(self.talk.driver.asks))
        self.term.hook('PostToolUse', tool_name='Bash')
        with self.assertRaises(conversation.DriverError):
            await self.talk.driver.decide(key, True)
        self.assertFalse(await terminal)
        await self.until(lambda: not self.bot.cards)
        self.assertNotIn(SECRET, str(self.discord.texts(self.channel)))
        self.assertFalse(self.term.writes)

    async def shared_codex(self, active=False):
        """A real private relay and pipe, with a stand-in for the Codex app server."""
        bot = await self.begin()
        channel, _ = await bot.open_channel('codex', str(self.project), 'work', identity=self.ONE)
        self.launch(agent='codex', conversation=self.ONE)
        note = next((self.data / 'conversations').glob('launch-*.json'))
        note.write_text(json.dumps(dict(json.loads(note.read_text()), join=True)))
        self.note = note
        self.view = relay.Display()
        self.view.select(self.ONE)
        self.rpc = []

        async def server(reader, writer):
            header = await reader.readuntil(b'\r\n\r\n')
            key = header.split(b'Sec-WebSocket-Key: ')[1].split(b'\r')[0]
            accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
            writer.write(b'HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
            self.ws = writer
            frames = relay.Frames(False)
            while chunk := await reader.read(65536):
                for _, body in frames.feed(chunk):
                    request = json.loads(body)
                    if request.get('id') == 'terminal':
                        self.terminal = writer
                        identity = request['params']['threadId']
                        # A saved thread keeps its previous permissions unless
                        # the TUI explicitly overrides them on this request.
                        params = request['params']
                        mode = relay.SANDBOX[params.get('sandbox', 'danger-full-access')]
                        self.packet(dict(id='terminal', result=dict(thread=dict(id=identity),
                                         sandbox=dict(type=mode), approvalPolicy=params.get('approvalPolicy', 'never'))), writer)
                        continue
                    self.rpc.append(request)
                    method = request.get('method')
                    if not method or 'id' not in request:
                        continue
                    result = {}
                    if method == 'thread/resume':
                        result = dict(thread=dict(id=self.ONE, status=dict(type='active' if active else 'idle')), model='alpha')
                    elif method == 'model/list':
                        result = dict(data=[dict(id='alpha', defaultReasoningEffort='low',
                                                 supportedReasoningEfforts=[dict(reasoningEffort=v) for v in ('low', 'ultra')])])
                    elif method == 'thread/settings/update':
                        self.event('thread/settings/updated', threadSettings=request['params'])
                    elif method == 'thread/turns/list':
                        result = dict(data=[dict(id='turn', status='inProgress')])
                    elif method in ('turn/start', 'turn/steer'):
                        if getattr(self, 'refuse_input', False):
                            self.packet(dict(id=request['id'], error=dict(code=-32600, message='Refused')))
                            continue
                        if method == 'turn/steer' and getattr(self, 'end_before_ack', False):
                            self.event('turn/completed', turn=dict(id='turn', status='completed'))
                            if not getattr(self, 'drop_before_ack', False):
                                self.packet(dict(id=request['id'], error=dict(code=-32600, message='Turn ended')))
                                continue
                        if getattr(self, 'drop_before_ack', False):
                            writer.close()
                            return
                        params = request['params']
                        if method == 'turn/start':
                            self.event('turn/started', turn=dict(id='turn'))
                        result = dict(turn=dict(id='turn'))
                        self.event('item/completed', item=dict(type='userMessage', id=str(uuid.uuid4()),
                                                              clientId=params['clientUserMessageId'], content=params['input']))
                    elif method == 'turn/interrupt':
                        self.event('turn/completed', turn=dict(id='turn', status='interrupted'))
                    self.packet(dict(id=request['id'], result=result))
            writer.close()

        self.addCleanup(setattr, relay, 'ROOT', relay.ROOT)
        # The path of a socket has at most 107 characters, and the folder for temporary files can be deep.
        sockets = tempfile.TemporaryDirectory(dir='/tmp', ignore_cleanup_errors=True)
        self.addCleanup(sockets.cleanup)
        relay.ROOT = self.sockets = Path(sockets.name)
        for name, handler in [('server', server), ('client', self.view.client)]:
            listener = await asyncio.start_unix_server(handler, self.sockets / name)
            self.addCleanup(listener.close)
        peer = ('import sys;sys.path.insert(0,sys.argv[1]);import cx_codex_open as r;'
                'r.ROOT=r.Path(sys.argv[2]);r.peer(*sys.argv[3:])')
        patch = mock.patch.object(module.sessions, 'command', return_value=[
            sys.executable, '-IBc', peer, str(ROOT / 'container'), str(self.sockets)])
        patch.start()
        self.addCleanup(patch.stop)
        return bot, channel, bot.talks[channel]

    def packet(self, packet, target=None):
        data = json.dumps(packet).encode()
        (target or self.ws).write(bytes([129, 126]) + struct.pack('>H', len(data)) + data)

    def event(self, method, **params):
        event = dict(method=method, params=dict(threadId=self.ONE, **params))
        self.packet(event)
        if hasattr(self, 'terminal'):
            self.packet(event, self.terminal)

    async def model_card(self, channel, card=None, index=0, value=None):
        if card:
            control = card['components'][index]['components'][0]
            identity = self.discord.press(channel, control['custom_id'], [str(value)] if value is not None else [])
        else:
            identity = self.discord.command(channel, 'model')
        answer = await self.until(lambda: self.discord.followups.get('t'+identity))
        self.assertEqual(self.answer(identity)['type'], 6 if card else 5)
        return answer[0]

    async def test_model_controls(self):
        bot = await self.begin()
        for agent, identity in [('codex', self.ONE), ('claude', self.TWO)]:
            channel, _ = await bot.open_channel(agent, str(self.project), 'work', identity=identity)
            talk = bot.talks[channel]
            card = await self.model_card(channel)
            self.assertIn('alpha', card['content'])
            self.assertEqual(len(card['components'][0]['components'][0]['options']), 25)
            page = await self.model_card(channel, card, 2)
            self.assertEqual(len(page['components'][0]['components'][0]['options']), 1)
            self.assertIn('Model unavailable', (await self.model_card(channel, card, 0, 2))['content'])
            self.assertIn('alpha', (await self.model_card(channel))['content'])
            simple = await self.model_card(channel, card, 0, 1)
            self.assertIn('simple', simple['content'])
            self.assertEqual(len(simple['components']), 2)  # Model and pagination only.
            self.assertIn('changed', (await self.model_card(channel, card, 1, 1))['content'])
            card = await self.model_card(channel, simple, 0, 0)
            self.assertIn('Accepted', card['content'])
            self.assertFalse(any(row['agent'] == agent for row in self.lines('prompts')))
            self.discord.write(channel, 'slow')
            await self.until(lambda: talk.driver.active)
            effort = 'ultra' if agent == 'codex' else 'high'
            card = await self.model_card(channel, card, 1, 2 if agent == 'codex' else 1)
            self.assertIn(effort, card['content'])
            self.assertTrue(talk.driver.active)
            await talk.driver.interrupt()
            await self.quiet(bot, channel)
            await talk.close()
            resumed = await self.model_card(channel)
            self.assertIn(effort, resumed['content'])
            self.discord.write(channel, 'after change')
            await self.until(lambda: self.find(channel, 'Echo: after change'))
            self.assertEqual(self.lines('settings')[-1]['effort'], effort)
            await self.quiet(bot, channel)
            self.assertFalse(handoff.Handoff(self.data, agent, identity, self.project, 'other').choice())
            with self.assertRaises(conversation.DriverError):
                await talk.driver.change_model({}, 'bogus', None)
            with self.assertRaises(conversation.DriverError):
                await talk.driver.change_model({'simple': dict(levels=[])}, 'simple', 'ultra')

    async def test_model_requires_native_confirmation(self):
        bot = await self.begin()
        for agent, identity in [('codex', self.ONE), ('claude', self.TWO)]:
            channel, _ = await bot.open_channel(agent, str(self.project), 'work', identity=identity)
            talk = bot.talks[channel]
            card = await self.model_card(channel)
            control = card['components'][1]['components'][0]
            other = self.discord.press(channel, control['custom_id'], ['1'], user=STRANGER)
            self.assertIn('owner', (await self.until(lambda: self.answer(other)))['data']['content'])
            driver = talk.driver
            choices, model, _ = await driver.model_settings()
            if agent == 'codex':
                async def update(method, params):
                    self.assertEqual(method, 'thread/settings/update')
                    await driver.message(dict(method='thread/settings/updated', params=dict(
                        threadId=self.TWO, threadSettings=dict(model=model, effort='high'))))
                    self.assertFalse(driver.settings_changed.is_set())
                    await driver.message(dict(method='thread/settings/updated', params=dict(
                        threadId=self.ONE, threadSettings=dict(model=model, effort='low'))))
                    return {}

                with mock.patch.object(driver, 'rpc', side_effect=update) as rpc:
                    with self.assertRaisesRegex(conversation.DriverError, 'different settings'):
                        await driver.change_model(choices, model, 'high')
                    rpc.assert_awaited_once()
                    await driver.change_model(choices, model, 'low')
                    rpc.assert_awaited_once()  # No notification for a no-op.
            else:
                responses = [None, dict(applied=dict(model='claude-alpha', effort='low'))]
                with mock.patch.object(driver, 'control', side_effect=responses):
                    with self.assertRaisesRegex(conversation.DriverError, 'different settings'):
                        await driver.change_model(choices, model, 'high')
            self.assertIsNone(talk.handoff().choice())

    async def test_model_terminal_picker(self):
        await self.shared_claude()
        term = ClaudePicker(self.data, self.plugin, self.ONE)
        term.draft = 'unfinished'

        async def select(*args):
            return await self.picker_card(term, *args)

        card = await select()
        self.assertIn('Opus', card['content'])
        self.assertEqual(len(card['components'][0]['components'][0]['options']), 3)
        card = await select(card, 0, 2)
        self.assertIn('Fable', card['content'])
        card = await select(card, 0, 0)
        self.assertIn('Accepted', card['content'])
        self.assertEqual(self.talk.handoff().choice()['model'], 'claude-opus-5-6')
        term.rows = term.team
        card = await select()
        self.assertEqual(len(card['components'][0]['components'][0]['options']), len(term.team))
        for index, model in [(2, 'claude-fable-5-2'), (5, 'claude-opus-5-6[1m]')]:
            card = await select(card, 0, index)
            self.assertIn('Accepted', card['content'])
            self.assertEqual(self.talk.handoff().choice()['model'], model)
        card = await select(card, 1, 0)
        self.assertIn('low', card['content'])
        self.assertEqual(self.talk.handoff().choice()['effort'], 'low')
        self.assertTrue(self.talk.joined)
        term.rows = {**term.team, 'Other': 'An unrecognized model description'}
        card = await select()
        self.assertEqual(len(card['components'][0]['components'][0]['options']), len(term.team))
        term.rows = term.team
        term.broken = True
        self.assertIn('computer', (await select())['content'])
        self.assertEqual(term.writes[-1], b'\x1b')
        writes = len(term.writes)
        term.dialog = True
        self.assertIn('computer', (await select())['content'])
        term.dialog = False
        for left in ('  ', '\n'):  # Behind them, /model would be text.
            self.assertIn('computer', (await self.picker_card(term, left=left))['content'])
        term.draft = 'unfinished'
        term.hook('UserPromptSubmit', prompt='active')
        self.assertIn('computer', (await select())['content'])
        self.assertEqual(len(term.writes), writes)
        self.assertEqual(term.writes.count(b's'), 5)

    async def picker_card(self, term, *args, left='unfinished'):
        term.draft = left
        job = asyncio.create_task(self.model_card(self.channel, *args))
        while not job.done():
            term.tick()
            await asyncio.sleep(.01)
        self.assertEqual((term.draft, term.stashed, term.picker), (left, '', ''))
        return await job

    async def test_model_terminal_opens_few_pickers(self):
        await self.shared_claude()
        term = ClaudePicker(self.data, self.plugin, self.ONE)

        async def select(*args):
            before = [term.writes.count(command) for command in (b'/model', b'/effort')]
            card = await self.picker_card(term, *args)
            return card, tuple(term.writes.count(command) - count for command, count in zip((b'/model', b'/effort'), before))

        card, opened = await select()
        self.assertEqual(opened, (1, 1))  # Only /effort knows the levels of a model.
        card, opened = await select(card, 0, 2)
        self.assertIn('Fable', card['content'])
        self.assertEqual(opened, (1, 1))
        card, opened = await select(card, 0, 1)
        self.assertIn('Opus', card['content'])
        self.assertEqual(opened, (1, 0))
        self.assertEqual([item['label'] for item in card['components'][1]['components'][0]['options']], ['low', 'high'])
        card, opened = await select(card, 1, 0)
        self.assertIn('Effort · low', card['content'])
        self.assertEqual((opened, term.effort), ((1, 1), 'low'))
        self.assertEqual((await select())[1], (1, 0))
        # Somebody has changed it on the computer since then.
        term.model = 'Fable'
        refused, opened = await select(card, 0, 0)
        self.assertIn('Settings changed. Reopen /model', refused['content'])
        self.assertEqual((opened, term.model), ((1, 0), 'Fable'))
        self.assertIn('Fable', (await select())[0]['content'])
        # A terminal that CX has not updated yet does not know these levels.
        with mock.patch.object(module.sessions.terminal.Picker, '__init__', lambda picker, request, draft, levels, start=module.sessions.terminal.Picker.__init__: start(picker, request, draft, {})):
            self.assertEqual((await select())[1], (1, 1))

    async def test_model_terminal_unknown_rows(self):
        await self.shared_claude()
        term = ClaudePicker(self.data, self.plugin, self.ONE)
        term.draft, term.model = 'unfinished', 'Opus 5.6'
        term.rows = {'Opus 5.6': 'Complex work', 'Other': 'Experimental',
                     'Sonnet 5': 'Efficient', 'Haiku 5.5': 'Quick'}
        card = await self.picker_card(term)
        options = card['components'][0]['components'][0]['options']
        self.assertEqual([item['label'] for item in options], ['Opus 5.6', 'Sonnet 5', 'Haiku 5.5'])
        card = await self.picker_card(term, card, 0, 1)
        self.assertEqual(term.writes.count(b'\x1b[B'), 2)
        self.assertEqual(self.talk.handoff().choice()['model'], 'claude-sonnet-5')
        await self.picker_card(term, card, 0, 0)
        self.assertEqual(term.writes.count(b'\x1b[A'), 2)
        self.assertEqual(term.model, 'Opus 5.6')

    async def test_model_terminal_switch_question(self):
        await self.shared_claude()
        term = ClaudePicker(self.data, self.plugin, self.ONE)
        term.slider_note = ['The default effort for this model']
        term.draft, term.model = 'unfinished', 'Opus 5.6'
        term.rows = term.team
        card = await self.picker_card(term)
        prompt = term.switch_prompt
        for question in [prompt[:3] + ['  1. Yes, switch to Haiku 5.5', '❯ 2. No, go back', prompt[-1]],
                         [line.replace('Haiku 5.5', 'Sonnet 5') for line in prompt],
                         ['Another question?', '❯ Yes', '  No']]:
            term.question = question
            refused = await self.picker_card(term, card, 0, 4)
            self.assertIn('nothing changed', refused['content'].lower())
            self.assertEqual(term.writes[-2:], [b's', b'\x1b'])
            self.assertEqual(term.model, 'Opus 5.6')
            self.assertIsNone(self.talk.handoff().choice())
        term.question = prompt
        card = await self.picker_card(term, card, 0, 4)
        self.assertIn('Accepted', card['content'])
        self.assertIn('more tokens', card['content'])
        self.assertEqual(self.talk.handoff().choice()['model'], 'claude-haiku-5-5')
        card = await self.picker_card(term, card, 1, 0)
        self.assertIn('low', card['content'])
        self.assertNotIn('more tokens', card['content'])

    async def test_model_terminal_unverified_switch(self):
        await self.shared_claude()
        term = ClaudePicker(self.data, self.plugin, self.ONE)
        term.draft, term.model = 'unfinished', 'Opus 5.6'
        term.rows = term.team
        card = await self.picker_card(term)
        term.question = term.switch_prompt
        deliver = term.deliver_terminal

        def missing_confirmation(owner, data):
            deliver(owner, data)
            term.output = ''

        term.deliver_terminal = missing_confirmation
        failed = await self.picker_card(term, card, 0, 4)
        self.assertIn('did not confirm', failed['content'])
        self.assertIsNone(self.talk.handoff().choice())
        self.assertEqual(term.writes[-2:], [b's', b'\r'])

    async def test_model_local_confirmations(self):
        (self.data / 'conversations').mkdir(exist_ok=True)
        path = self.native_start('claude', self.ONE, '/workspace')
        session = handoff.Handoff(self.data, 'claude', self.ONE, str(self.project), 'work')
        session.remember_model('claude-fable-5-2', 'high')
        for output, model, effort in [
                ('Set model to `Opus 5.6 (default)` for this session only', 'claude-opus-5-6', 'high'),
                ('Set model to `Opus 5.6 (1M context)` for this session only', 'claude-opus-5-6[1m]', 'high'),
                ('Set model to `Haiku 5.5` and saved as your default for new sessions', 'claude-haiku-5-5', 'high'),
                ('Set effort level to low (saved as your default for new sessions): Quick', 'claude-haiku-5-5', 'low')]:
            with path.open('a') as stream:
                print(json.dumps(dict(sessionId=self.ONE, type='user', rowSource='local',
                                      message=dict(content=f'<local-command-stdout>{output}</local-command-stdout>'))), file=stream)
            flags = handoff.history(self.data, 'claude', self.ONE, choice=session.choice())
            self.assertEqual((flags['--model'], flags['--effort']), (model, effort))

    async def test_model_restart_and_newer_native_settings(self):
        bot = await self.begin()
        channels = {}
        for agent in ('codex', 'claude'):
            channel = await self.talk(bot, agent, agent)
            await self.quiet(bot, channel)
            talk = bot.talks[channel]
            identity = talk.record['id']
            path = self.native_start(agent, identity, '/workspace')
            channels[channel] = agent, path
            card = await self.model_card(channel)
            updated = await self.model_card(channel, card, 1, 3 if agent == 'codex' else 1)
            self.assertIn('Accepted', updated['content'])
            launcher = ['cx', str(self.project), '--', 'resume' if agent == 'codex' else '--resume', identity]
            bridge = SimpleNamespace(launcher=launcher, host=None, phone=None, session_id='serial',
                                     interactive_root=None, directory=None, menu=SimpleNamespace(
                                         active=(agent, identity), data_home=self.data))
            args = handoff.terminal_launch(bridge, launcher, dict(CX_ACCOUNT='work'))
            self.assertIn('model_reasoning_effort="persistent"' if agent == 'codex' else 'high', args)
            self.assertEqual(args[args.index('--model')+1], 'alpha' if agent == 'codex' else 'claude-alpha')
        await self.end(bot)
        bot = await self.begin()
        for channel, (agent, path) in channels.items():
            talk = bot.talks[channel]
            identity = talk.record['id']
            card = await self.model_card(channel)
            self.assertIn('persistent' if agent == 'codex' else 'high', card['content'])
            await talk.close()
            with path.open('a') as stream:
                if agent == 'codex':
                    print(json.dumps(dict(type='turn_context', payload=dict(model='extra-0', effort='ultra'))), file=stream)
                else:
                    for output in ['Set model to `Fable 5.2` for this session only',
                                   'Set effort level to low (this session only): Quick']:
                        print(json.dumps(dict(sessionId=identity, type='user', rowSource='local',
                                              message=dict(content=f'<local-command-stdout>{output}</local-command-stdout>'))), file=stream)
            card = await self.model_card(channel)
            self.assertIn('extra-0' if agent == 'codex' else 'claude-fable-5-2', card['content'])
            self.assertIn('ultra' if agent == 'codex' else 'low', card['content'])

    async def test_open_codex_model(self):
        bot, channel, talk = await self.shared_codex(active=True)
        card = await self.model_card(channel)
        self.assertIn('low', card['content'])
        updated = await self.model_card(channel, card, 1, 1)
        self.assertIn('ultra', updated['content'])
        self.assertTrue(talk.joined and talk.driver.active)
        self.assertIsNone(talk.lock)
        self.assertFalse(any(r.get('method', '').startswith('turn/') for r in self.rpc))
        latest = self.discord.followups[talk.last_card[0].token]
        self.event('thread/settings/updated', threadSettings=dict(model='alpha', effort=None))
        await self.until(lambda: 'low' in latest[-1]['content'])
        self.assertIsNone(talk.driver.effort)
        self.assertIn('low', (await self.model_card(channel))['content'])
        # The bot is still busy with the card when the terminal changes the effort again.
        latest = self.discord.followups[talk.last_card[0].token]
        async with talk.opening:
            self.event('thread/settings/updated', threadSettings=dict(model='alpha', effort='ultra'))
            await self.until(lambda: talk.driver.effort == 'ultra')
            count = len(latest)
        await self.until(lambda: 'ultra' in latest[-1]['content'])
        self.assertEqual(len(latest), count + 1)
        # What the card already shows is not written again. That would also remove the words that the change was accepted.
        self.event('thread/settings/updated', threadSettings=dict(model='alpha', effort='ultra'))
        await asyncio.sleep(.2)
        self.assertEqual(len(latest), count + 1)

    async def test_live_terminal_receives_one_copy_and_can_switch(self):
        bot, channel, talk = await self.shared_codex()
        self.view.select()
        self.view.policy = dict(sandbox='read-only', approvalPolicy='on-request')
        async with await asyncio.start_unix_server(self.view.terminal, self.sockets / 'terminal'):
            reader, writer = await asyncio.open_unix_connection(self.sockets / 'terminal')
            self.addCleanup(writer.close)
            writer.write(b'GET / HTTP/1.1\r\nSec-WebSocket-Key: abc\r\n\r\n')
            await reader.readuntil(b'\r\n\r\n')

            async def receive():
                header = await asyncio.wait_for(reader.readexactly(4), 3)
                return json.loads(await reader.readexactly(int.from_bytes(header[2:], 'big')))

            def resume(identity):
                writer.write(relay.frame(json.dumps(dict(method='thread/resume', id='terminal',
                                                         params=dict(threadId=identity))).encode()))

            resume(self.ONE)
            reply = (await receive())['result']
            self.assertEqual(reply['sandbox'], dict(type='readOnly'))
            self.assertEqual(reply['approvalPolicy'], 'on-request')
            self.assertEqual(self.view.thread, self.ONE)
            # Parent delivery uses a separate native WebSocket bound to the display.
            parent, peer = await asyncio.open_unix_connection(self.sockets / self.ONE)
            self.addCleanup(peer.close)
            peer.write(b'GET / HTTP/1.1\r\nSec-WebSocket-Key: abc\r\n\r\n')
            await asyncio.wait_for(parent.readuntil(b'\r\n\r\n'), 3)
            self.discord.write(channel, 'from the phone')
            self.assertEqual((await receive())['method'], 'turn/started')
            prompt = (await receive())['params']['item']
            self.assertEqual(prompt['content'][0]['text'], 'from the phone')
            sent = [p['params'] for p in self.rpc if p.get('method') == 'turn/start'][-1]
            self.assertEqual(prompt['clientId'], sent['clientUserMessageId'])
            self.event('turn/completed', turn=dict(id='turn', status='completed'))
            self.assertEqual((await receive())['method'], 'turn/completed')
            await self.quiet(bot, channel)
            resume(self.TWO)
            self.assertEqual((await receive())['result']['thread']['id'], self.TWO)
            await self.until(lambda: not talk.joined)
            self.assertEqual(self.view.thread, self.TWO)
            self.assertFalse((self.sockets / self.ONE).exists())
            self.assertEqual(await asyncio.wait_for(parent.read(), 3), b'')
            writer.close()
            await self.until(lambda: self.view.thread is None)

    async def test_join_codex_both_directions(self):
        bot, channel, talk = await self.shared_codex()
        self.discord.write(channel, 'same')
        await self.until(lambda: any(r.get('method') == 'turn/start' for r in self.rpc))
        self.assertEqual(self.rpc[2]['params'], dict(threadId=self.ONE, excludeTurns=True))
        self.assertTrue(talk.joined)
        self.assertIsNone(talk.lock)
        self.assertNotIn('process', talk.record)
        self.event('item/completed', item=dict(id='pc', type='userMessage', content=[dict(type='text', text='same')]))
        self.event('item/started', item=dict(id='task', type='commandExecution', command='do work'))
        self.event('item/completed', item=dict(id='one', type='agentMessage', text='Phone reply'))
        self.event('turn/completed', turn=dict(id='turn', status='completed'))
        await self.quiet(bot, channel)
        self.assertFalse(self.find(channel, 'Phone reply')['flags'] & module.SILENT)
        self.assertEqual(sum('same' in t for t in self.discord.texts(channel)), 2)
        self.assertEqual([s for _, s in talk.steps], ['do work'])
        self.assertIn('Take over', [b['label'] for b in self.discord.buttons(self.find(channel, 'Joined'))])
        self.event('turn/started', turn=dict(id='two'))
        self.event('item/completed', item=dict(id='two', type='agentMessage', text='Computer reply'))
        self.event('turn/completed', turn=dict(id='two', status='completed'))
        # Discord can show the post before the event handler records its receipt.
        await self.until(lambda: any(key[0] == 'two' for key in talk.record.get('mirrored', [])))
        await self.quiet(bot, channel)
        self.assertTrue(self.find(channel, 'Computer reply')['flags'] & module.SILENT)
        talk.driver.last_used = 0
        await bot.sweep()
        self.assertTrue(talk.joined)
        rows = [dict(id=str(i), role=role, text=body, at=time.time()) for i, (role, body) in enumerate([
            ('user', 'same'), ('user', 'same'), ('assistant', 'Phone reply'), ('assistant', 'Computer reply'),
            ('user', 'same')])]
        self.assertEqual(bot.unseen(talk.record, rows, talk.record['mirrored'].copy(), False), rows[-1:])

    async def test_join_active_images_questions_stop_and_disconnect(self):
        bot, channel, talk = await self.shared_codex(True)
        await talk.ensure()
        driver = talk.driver
        await driver.prompt('', [('image/png', 'YWJj')])
        request = self.rpc[-1]
        self.assertEqual(request['method'], 'turn/steer')
        self.assertEqual(request['params']['expectedTurnId'], 'turn')
        self.assertEqual(request['params']['input'][0]['url'], 'data:image/png;base64,YWJj')
        for key, secret in [(10, True), (11, False)]:
            self.packet(dict(id=key, method='item/tool/requestUserInput', params=dict(threadId=self.ONE, questions=[
                dict(id='q', isSecret=secret, question='Private' if secret else 'Which one?')])))
        self.packet(dict(id=12, method='another/request', params=dict(threadId=self.ONE)))
        await self.until(lambda: self.find(channel, 'Which one?'))
        self.assertFalse(self.find(channel, 'Private'))
        self.assertEqual(set(driver.asks), {'11'})
        self.event('serverRequest/resolved', requestId=11)
        await self.until(lambda: self.find(channel, 'No longer open'))
        with self.assertRaises(conversation.DriverError):
            await driver.answer('11', {'q': ['late']})
        self.packet(dict(id=15, method='item/commandExecution/requestApproval',
                         params=dict(threadId=self.ONE, command='read file')))
        await self.until(lambda: self.find(channel, 'read file'))
        token = next(iter(bot.cards))
        self.discord.press(channel, 'allow:' + token)
        await self.until(lambda: any(p.get('id') == 15 for p in self.rpc))
        self.event('serverRequest/resolved', requestId=15)
        self.assertEqual([p for p in self.rpc if not p.get('method')], [dict(id=15, result=dict(decision='accept'))])
        await talk.stop()
        self.assertEqual(self.rpc[-1]['params'], dict(threadId=self.ONE, turnId='turn'))
        self.assertTrue(driver.alive)
        self.discord.write(channel, 'switch now')
        await self.until(lambda: any(r.get('method') == 'turn/start' for r in self.rpc))
        self.view.observe(True, dict(id=51, method='thread/resume'))
        await self.until(lambda: self.find(channel, 'Delivery is unknown'))
        self.assertFalse(driver.alive)
        self.view.observe(False, dict(id=51, result=dict(thread=dict(id=self.TWO))))
        self.discord.write(channel, 'held')
        await self.until(lambda: self.find(channel, 'message is waiting'))
        self.assertEqual(sum(r.get('method') == 'turn/start' for r in self.rpc), 1)
        self.assertFalse(talk.joined)

    async def test_live_display_requires_one_matching_account_and_project(self):
        bot, channel, talk = await self.shared_codex()
        first = json.loads(self.note.read_text())
        for change in [dict(account='other'), dict(project='/different')]:
            self.note.write_text(json.dumps(dict(first, **change)))
            self.assertIsNone(await module.sessions.locate(bot, channel, talk.record))
        self.note.write_text(json.dumps(first))
        second = self.note.with_name('launch-second.json')
        second.write_text(json.dumps(dict(first, pid=os.getppid())))
        self.assertIsNone(await module.sessions.locate(bot, channel, talk.record))
        second.unlink()
        await talk.ensure()
        driver = talk.driver
        bot.config['join'] = False
        with self.assertRaises(Busy):
            await talk.ensure()
        self.assertFalse(driver.alive)
        self.assertFalse(self.rpc[-1].get('method') == 'turn/interrupt')

    async def test_join_explicit_refusal_while_active(self):
        bot, channel, talk = await self.shared_codex(True)
        self.refuse_input = True
        self.discord.write(channel, 'refused')
        await self.until(lambda: self.find(channel, 'Codex refused'))
        self.assertFalse(self.find(channel, 'Delivery is unknown'))
        self.assertFalse(talk.pending)
        self.assertEqual([p['method'] for p in self.rpc if p.get('method') in ('turn/start', 'turn/steer')],
                         ['turn/steer'])

    async def test_join_explicit_steer_refusal_after_completion(self):
        bot, channel, talk = await self.shared_codex(True)
        self.end_before_ack = True
        self.discord.write(channel, 'new turn')
        await self.until(lambda: any(p.get('method') == 'turn/start' for p in self.rpc))
        sent = [p for p in self.rpc if p.get('method') in ('turn/start', 'turn/steer')]
        self.assertEqual([p['method'] for p in sent], ['turn/steer', 'turn/start'])
        self.assertEqual(sent[0]['params']['clientUserMessageId'], sent[1]['params']['clientUserMessageId'])
        self.event('turn/completed', turn=dict(id='turn', status='completed'))
        await self.quiet(bot, channel)
        self.assertFalse(self.find(channel, 'Delivery is unknown'))

    async def test_join_lost_steer_ack_after_completion_never_retries(self):
        bot, channel, talk = await self.shared_codex(True)
        self.end_before_ack = self.drop_before_ack = True
        self.discord.write(channel, 'lost steer')
        await self.until(lambda: self.find(channel, 'Delivery is unknown'))
        self.assertEqual([p['method'] for p in self.rpc if p.get('method') in ('turn/start', 'turn/steer')],
                         ['turn/steer'])

    async def test_connection_loss_before_ack_and_new_delivery(self):
        bot, channel, talk = await self.shared_codex()
        self.drop_before_ack = True
        self.discord.write(channel, 'lost acknowledgement')
        await self.until(lambda: self.find(channel, 'Delivery is unknown'))
        self.assertFalse(talk.pending)
        self.drop_before_ack = False
        self.discord.write(channel, 'new message')
        await self.until(lambda: sum(p.get('method') == 'turn/start' for p in self.rpc) == 2)
        self.event('turn/completed', turn=dict(id='turn', status='completed'))
        await self.quiet(bot, channel)
        self.assertEqual([p['params']['input'][0]['text'] for p in self.rpc if p.get('method') == 'turn/start'],
                         ['lost acknowledgement', 'new message'])
        self.assertEqual(sum('Delivery is unknown' in t for t in self.discord.texts(channel)), 1)

    async def test_join_optional_takeover_uses_normal_park(self):
        await self.check_joined_takeover(*await self.shared_codex())

    async def test_open_claude_optional_takeover_uses_normal_park(self):
        await self.shared_claude()
        await self.check_joined_takeover(self.bot, self.channel, self.talk)

    async def check_joined_takeover(self, bot, channel, talk):
        state, _ = self.binding(talk.record['agent'], self.ONE)
        state.data.update(flags=[], connect=False, ssh=None)
        handoff.save(state.path, state.data)

        def end(pid, started):
            self.assertEqual(pid, os.getpid())
            self.assertEqual(state.marker.read_text(), state.data['generation'])
            state.ack.write_text(state.data['generation'])
            self.note.unlink()

        bot.end_terminal = end
        with mock.patch.object(handoff, 'scratch', return_value=True) as scratch:
            await talk.ensure()
            self.assertFalse(scratch.called)
            self.assertFalse(state.marker.exists())
            await self.until(lambda: self.find(channel, 'Joined'))
            pressed = self.tap(channel, 'Joined', 'Take over')
            confirm = (await self.until(lambda: self.answer(pressed)))['data']
            self.assertIn('unsent drafts', confirm['content'])
            self.discord.press(channel, self.discord.buttons(confirm)[0]['custom_id'])
            await self.until(lambda: self.find(channel, 'Write here to continue'))
            scratch.assert_called_once()
            self.assertFalse(talk.joined)
            self.assertTrue(state.parked())

    async def test_attach_protocol_error_falls_back_without_content(self):
        bot, channel, talk = await self.shared_codex()
        with mock.patch.object(module.sessions.OpenCodex, 'handshake', side_effect=conversation.DriverError('prompt-private')):
            self.discord.write(channel, 'held')
            await self.until(lambda: self.find(channel, 'message is waiting'))
        self.assertFalse(talk.joined)
        self.assertFalse(self.rpc)
        self.assertTrue(any('normal handoff' in line for line in self.logs))
        self.assertNotIn('prompt-private', str(self.logs))

    async def test_join_restart_and_return_to_phone_only(self):
        bot, channel, talk = await self.shared_codex()
        self.discord.write(channel, 'once only')
        await self.until(lambda: any(r.get('method') == 'turn/start' for r in self.rpc))
        await self.end(bot, crash=True)
        with mock.patch.object(module, 'end_container', side_effect=AssertionError):
            bot = await self.begin()
            await self.until(lambda: self.find(channel, 'outcome is unknown'))
            await bot.recovered.wait()
            self.assertEqual(sum(r.get('method') == 'turn/start' for r in self.rpc), 1)
            self.note.unlink()
            self.discord.write(channel, 'continue here')
            await self.until(lambda: self.find(channel, 'Echo: continue here'))
            await self.quiet(bot, channel)
            await self.until(lambda: not bot.history_lock.locked())
            self.assertFalse(bot.talks[channel].joined)
            self.assertEqual(len(self.lines('prompts')), 1)

    async def test_switches_forward_unchanged_frames_and_reject_unreadable_requests(self):
        view = relay.Display()

        class Sink:
            data = b''

            def write(self, chunk):
                self.data += chunk

            async def drain(self):
                pass

        async def forward(outgoing, packet, valid=True):
            header = b'HTTP/1.1 101 Upgrade\r\n\r\n'
            wire = header + relay.frame(packet)
            reader, sink = asyncio.StreamReader(), Sink()
            reader.feed_data(wire)
            reader.feed_eof()
            await view.pipe(reader, sink, outgoing)
            self.assertEqual(sink.data, wire if valid else header)

        for index, method in enumerate(('thread/start', 'thread/resume', 'thread/fork')):
            await forward(True, json.dumps(dict(id=index, method=method)).encode())
            self.assertIsNone(view.thread)
            await forward(False, json.dumps(dict(id=index, result=dict(thread=dict(id=self.ONE), text='x' * 90000))).encode())
            self.assertEqual(view.thread, self.ONE)
        await forward(True, json.dumps(dict(method='thread/unsubscribe', params=dict(threadId=self.ONE))).encode())
        self.assertIsNone(view.thread)
        view = relay.Display(dict(sandbox='read-only', approvalPolicy='on-request'))
        view.select(self.ONE)
        await forward(True, b'invalid', False)
        self.assertTrue(view.disabled)
        self.assertIsNone(view.thread)

        view = relay.Display(dict(sandbox='read-only', approvalPolicy='on-request'))
        await forward(True, json.dumps(dict(method='thread/resume', id=99, params=view.policy)).encode())
        saved = dict(thread=dict(id=self.TWO), sandbox=dict(type='dangerFullAccess'), approvalPolicy='never')
        await forward(False, json.dumps(dict(id=99, result=saved)).encode(), False)
        self.assertTrue(view.disabled)
        self.assertIsNone(view.thread)

        launch = dict(sandbox='read-only', approvalPolicy='on-request')
        for method in ('thread/start', 'thread/resume', 'thread/fork'):
            for choice, mode, approval in (
                (dict(approvalPolicy='untrusted'), 'dangerFullAccess', 'untrusted'),
                (dict(sandbox='workspace-write'), 'workspaceWrite', 'never'),
            ):
                with self.subTest(method=method, choice=choice):
                    view = relay.Display(launch)
                    params = dict(choice) if method == 'thread/start' else dict(choice, threadId=self.TWO)
                    await forward(True, json.dumps(dict(method=method, id=100, params=params)).encode())
                    saved = dict(thread=dict(id=self.TWO), sandbox=dict(type=mode), approvalPolicy=approval)
                    await forward(False, json.dumps(dict(id=100, result=saved)).encode(), False)
                    self.assertTrue(view.disabled)
                    self.assertIsNone(view.thread)
                    self.assertEqual(view.policy, launch)

    async def test_hidden_title_and_temporary_side_conversations(self):
        view = relay.Display()
        view.select(self.ONE)
        peer = mock.Mock()
        view.peers.add(peer)
        view.observe(True, dict(method='thread/start', id=1, params=dict(ephemeral=True, threadSource='thread_title')))
        view.observe(False, dict(id=1, result=dict(thread=dict(id=self.TWO))))
        view.observe(True, dict(method='thread/unsubscribe', params=dict(threadId=self.TWO)))
        self.assertEqual(view.thread, self.ONE)
        peer.close.assert_not_called()
        view.observe(True, dict(method='thread/fork', id=2, params=dict(threadId=self.ONE, ephemeral=True, threadSource='tui_side_chat')))
        self.assertIsNone(view.thread)
        peer.close.assert_called_once()
        view.observe(False, dict(id=2, result=dict(thread=dict(id=self.TWO))))
        self.assertIsNone(view.thread)
        view.observe(True, dict(method='thread/unsubscribe', params=dict(threadId=self.TWO)))
        self.assertEqual(view.thread, self.ONE)

    async def test_terminal_permission_choices_survive_thread_switches(self):
        methods = ('thread/start', 'thread/resume', 'thread/fork')
        launch = dict(sandbox='workspace-write', approvalPolicy='on-request')
        for method in methods:
            for choice in (dict(permissions=':read-only'), dict(sandbox='read-only'), dict(approvalPolicy='untrusted')):
                with self.subTest(method=method, choice=choice):
                    view = relay.Display(launch)
                    params = dict(threadId=self.ONE, **choice)
                    request = dict(id=1, method=method, params=params.copy())
                    self.assertIsNone(view.observe(True, request))  # Original frame passes through.
                    self.assertEqual(request['params'], params)
                    expected = dict(launch, **choice)
                    if 'permissions' in choice:
                        del expected['sandbox']
                    mode = 'workspaceWrite' if 'approvalPolicy' in choice else 'readOnly'
                    result = dict(thread=dict(id=self.TWO), sandbox=dict(type=mode),
                                  approvalPolicy=expected['approvalPolicy'])
                    if 'permissions' in choice:
                        result['activePermissionProfile'] = dict(id=choice['permissions'])
                    view.observe(False, dict(id=1, result=result))
                    self.assertEqual(view.thread, self.TWO)
                    for followup in methods:
                        wire = view.observe(True, dict(id=2, method=followup, params=dict(threadId=self.TWO)))
                        _, body = next(relay.Frames(False).feed(wire))
                        self.assertEqual(json.loads(body)['params'], dict(threadId=self.TWO, **expected))
                        view.observe(False, dict(id=2, result=result))
                        self.assertEqual(view.thread, self.TWO)

    async def test_profile_replies_and_failed_changes(self):
        view = relay.Display(dict(sandbox='danger-full-access', approvalPolicy='never'))
        view.observe(True, dict(id=1, method='thread/start', params=dict(permissions='custom', approvalPolicy='untrusted')))
        result = dict(thread=dict(id=self.ONE), sandbox=dict(type='readOnly'), approvalPolicy='untrusted')
        view.observe(False, dict(id=1, result=result))
        view.observe(True, dict(id=5, method='thread/resume', params=dict(threadId=self.TWO, approvalPolicy='on-request')))
        with self.assertRaises(ValueError):
            saved = dict(result, sandbox=dict(type='dangerFullAccess'), approvalPolicy='on-request')
            view.observe(False, dict(id=5, result=saved))
        view.observe(True, dict(id=2, method='thread/fork', params=dict(sandbox='workspace-write')))
        view.observe(False, dict(id=2, error=dict(message='refused')))
        for override in (dict(activePermissionProfile=dict(id='other')), dict(sandbox=dict(type='dangerFullAccess'))):
            wire = view.observe(True, dict(id=3, method='thread/resume', params=dict(threadId=self.TWO)))
            _, body = next(relay.Frames(False).feed(wire))
            self.assertEqual(json.loads(body)['params'], dict(threadId=self.TWO, permissions='custom', approvalPolicy='untrusted'))
            with self.assertRaises(ValueError):
                view.observe(False, dict(id=3, result=dict(result, **override)))
        view.observe(True, dict(id=4, method='thread/start', params=dict(sandbox='workspace-write')))
        view.observe(False, dict(id=4, result=dict(result, sandbox=dict(type='workspaceWrite', writableRoots=['/extra']))))
        self.assertEqual(view.policy, dict(sandbox='workspace-write', approvalPolicy='untrusted'))
        view.verify_policy(dict(result, sandbox=dict(type='workspaceWrite', writableRoots=['/extra'])))

    async def test_saved_permissions_cannot_replace_launch_permissions(self):
        policy = dict(sandbox='read-only', approvalPolicy='on-request')
        for method in ('thread/resume', 'thread/fork'):
            for mode, approval in [('dangerFullAccess', 'on-request'), ('readOnly', 'never')]:
                view = relay.Display(policy)
                wire = view.observe(True, dict(id=5, method=method, params=dict(threadId=self.ONE, sandbox=None)))
                _, body = next(relay.Frames(False).feed(wire))
                self.assertEqual(json.loads(body)['params'], dict(threadId=self.ONE, **policy))
                result = dict(thread=dict(id=self.ONE), sandbox=dict(type=mode), approvalPolicy=approval)
                with self.assertRaises(ValueError):
                    view.observe(False, dict(id=5, result=result))
                self.assertIsNone(view.thread)

    def binding(self, agent, identity):
        path = self.data / 'conversations'
        path.mkdir(mode=0o700, exist_ok=True)
        state = handoff.Handoff(self.data, agent, identity, self.project, 'work')
        env = dict(CX_ACCOUNT='work', CX_SSH_HOST='fixture', CX_SSH_MCP='0', CX_SSH_BRIDGE_DIR=str(self.home),
                   CX_SSH_MOUNT_PATH=str(self.home / 'mount'), CX_SSH_MOUNT_MODE='ro',
                   CX_GH_TOKEN_FILE=str(self.home / 'gh-file'))
        (self.home / 'gh-file').write_text(SECRET)
        (self.project / 'file').touch()
        if agent == 'codex':
            profile = self.data / 'profiles/codex/work/home/owner.config.toml'
            profile.parent.mkdir(parents=True, exist_ok=True)
            profile.write_text('model_reasoning_summary="auto"\n')
        options = (['--profile', 'owner', '-sread-only', '-a', 'untrusted', '-c', 'features.test=true', 'resume']
                   if agent == 'codex' else ['--permission-mode', 'plan', '--effort', 'low', '--resume'])
        launcher = ['cx', str(self.project), '--add-file', 'file', '--add-dir', '.', '--', *options, identity]
        bridge = mock.Mock(launcher=launcher, host='fixture', mount_mode='ro', phone=None, session_id='serial',
                           interactive_root=None, directory='/work', menu=mock.Mock(active=(agent, identity), data_home=self.data))
        handoff.terminal_launch(bridge, launcher, env)
        Path(env['CX_HANDOFF_CANDIDATE']).replace(state.path)
        state = handoff.Handoff(self.data, agent, identity, self.project, 'work')
        state.path.with_suffix('.child-' + state.data['generation']).write_text(str(os.getpid()))
        return state, bridge

    def new_codex(self, ended=None):
        now = time.time()
        first = dict(agent='codex', id=self.ONE, name='New', created=now, updated=now)
        self.rows(first)
        launcher = ['cx', str(self.project), '--agent', 'codex', '--account', 'work', '--', '-sread-only']
        bridge = mock.Mock(launcher=launcher, host='fixture', mount_mode=None, phone=None, session_id='serial',
                           interactive_root=None, directory='/work', menu=mock.Mock(active=None, data_home=self.data))
        env = dict(CX_AGENT='codex', CX_ACCOUNT='work', CX_SSH_HOST='fixture', CX_SSH_BRIDGE_DIR=str(self.home))
        handoff.terminal_launch(bridge, launcher, env)
        source, generation = bridge.binding
        source.path.with_suffix('.child-' + generation).write_text(str(os.getpid()))
        pid, start = self.launch(started=int(now) - 5, agent='codex', ended=ended)
        file = self.data / 'conversations' / f'launch-{pid}-{start}.json'
        file.write_text(json.dumps(dict(json.loads(file.read_text()), pending=env['CX_HANDOFF_PENDING'])))
        return first, source, generation, pid, start

    async def test_ambiguous_closed_codex_launch_holds_input(self):
        first, source, _, _, _ = self.new_codex(ended=int(time.time()) + 1)
        source.child().unlink()
        self.rows(first, dict(first, id=self.TWO))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['codex:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'unsent')
        await self.until(lambda: self.find(channel, 'SSH and launch permissions'))
        self.assertFalse(bot.talks[channel].handoff().data)
        self.assertEqual(next(iter(bot.talks[channel].pending.values()))['state'], 'held')
        self.assertFalse(self.lines('prompts'))
        self.tap(channel, 'SSH and launch permissions', 'Leave it')
        await self.until(lambda: not bot.talks[channel].pending)

    async def test_ambiguous_ssh_without_limits_requires_consent(self):
        first, source, _, _, _ = self.new_codex(ended=int(time.time()) + 1)
        source.child().unlink()
        source.data['flags'] = []
        handoff.save(source.path, source.data)
        self.rows(first, dict(first, id=self.TWO))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['codex:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'continue locally')
        await self.until(lambda: self.find(channel, 'cannot match'))
        self.assertFalse(self.lines('prompts'))
        self.tap(channel, 'cannot match', 'Take over')
        await self.until(lambda: self.lines('prompts'))
        self.assertNotIn('CX_SSH_BRIDGE_DIR', bot.talks[channel].driver.environment)
        self.assertFalse(bot.talks[channel].handoff().data)

    async def test_closed_before_first_refresh(self):
        _, source, _, _, _ = self.new_codex(ended=int(time.time()) + 1)
        source.child().unlink()
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertNotIn('terminal', bot.rows[0])
        self.discord.press(bot.store.state['menu'], 'menu:open', ['codex:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'unsent')
        await self.until(lambda: self.find(channel, 'SSH session is unavailable'))
        self.assertFalse(self.lines('prompts'))
        state = bot.talks[channel].handoff()
        self.assertFalse(state.live())
        self.assertFalse(state.data['ssh'])
        self.assertIn('--ssh', state.command())
        self.tap(channel, 'SSH session is unavailable', 'Take over')
        await self.until(lambda: self.lines('prompts'))
        self.assertEqual(bot.talks[channel].driver.policy['sandbox'], 'read-only')
        self.assertNotIn('CX_SSH_BRIDGE_DIR', bot.talks[channel].driver.environment)

    async def test_workflow_overlap_keeps_the_unique_codex_handoff(self):
        first, source, generation, _, _ = self.new_codex()
        done = self.workflow('codex', 'completed', (self.TWO, 'reviewer'))
        self.native_start('codex', self.TWO, f'/cx-env/workflows/{done.name}/worktree')
        self.rows(first, dict(first, id=self.TWO, name='Reviewer'))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual(source.resolved(generation).key['id'], self.ONE)
        self.assertFalse(ConversationFile(self.data, 'codex', self.TWO).read())
        bot.store.state['show_workflows'] = True
        self.assertEqual(len(bot.visible()), 2)
        record = dict(agent='codex', id=self.TWO, project=str(self.project), account='work')
        self.assertEqual(await bot.terminals(record), ([], []))
        self.assertFalse(handoff.Handoff(self.data, 'codex', self.TWO, self.project, 'work').data)

    async def test_new_codex_requires_a_unique_launch_and_conversation(self):
        first, source, generation, pid, start = self.new_codex()
        now = first['created']
        bot = await self.begin()
        record = dict(agent='codex', id=self.ONE, project=str(self.project), account='work')
        certain, possible = await bot.terminals(record)
        self.assertEqual((len(certain), len(possible)), (1, 0))
        state = source.resolved(generation)
        self.assertEqual(state.key['id'], self.ONE)
        self.assertEqual(state.data['ssh']['CX_SSH_HOST'], 'fixture')
        self.assertEqual(state.flags(), [['--sandbox', 'read-only']])
        self.assertEqual(state.child().read_text(), str(pid))
        second = dict(first, id=self.TWO)
        self.rows(first, second)
        certain, possible = await bot.terminals(record)
        self.assertEqual((len(certain), len(possible)), (0, 1))
        self.rows(second)
        certain, possible = await bot.terminals(dict(record, id=self.TWO))
        self.assertEqual((len(certain), len(possible)), (0, 1))
        self.assertFalse(handoff.Handoff(self.data, 'codex', self.TWO, self.project, 'work').data)
        self.launch(4000002, start, int(now) + 1, agent='codex')
        certain, possible = await bot.terminals(dict(record, id=self.TWO))
        self.assertEqual((len(certain), len(possible)), (0, 1))

    async def test_closed_local_session_continues_directly(self):
        self.rows(dict(id=self.ONE, name='Local'))
        self.known(self.ONE).release()
        state, _ = self.binding('claude', self.ONE)
        state.data.update(connect=[], ssh={}, token=None, mounts=[], flags=[])
        handoff.save(state.path, state.data)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'local')
        await self.until(lambda: 'Echo: local' in self.discord.texts(channel))
        self.assertFalse(self.find(channel, 'previous terminal is closed'))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['local'])

    async def test_last_main_conversation_settings_within_launch_limits(self):
        for agent in ('codex', 'claude'):
            state, _ = self.binding(agent, self.ONE)
            root = self.data / 'history' / agent
            if agent == 'codex':
                path = root / 'sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
                rows = [dict(type='turn_context', payload=dict(sandbox_policy=dict(type=sandbox), approval_policy=approval))
                        for sandbox, approval in [('read-only', 'untrusted'), ('danger-full-access', 'never')]]
                expected = {'--sandbox': 'danger-full-access', '--ask-for-approval': 'never'}
            else:
                path = root / 'projects/-workspace' / f'{self.ONE}.jsonl'
                rows = [dict(sessionId=self.ONE, type='assistant', message=dict(model=model), permissionMode=mode, isSidechain=side)
                        for model, mode, side in [('first', 'plan', False), ('main', 'bypassPermissions', False), ('child', 'plan', True)]]
                expected = {'--permission-mode': 'bypassPermissions', '--model': 'main'}
            path.parent.mkdir(parents=True)
            path.write_text('\n'.join(map(json.dumps, rows)))
            state.data['flags'] = []
            defaults = expected.copy()
            if agent == 'claude':
                defaults['--allow-dangerously-skip-permissions'] = None
            self.assertEqual(dict(state.flags()), defaults)
            state.data['flags'] = [[k, v] for k, v in expected.items()]
            self.assertEqual(dict(state.flags()), expected)
        result = handoff.settings('codex', [['--ask-for-approval', 'on-request']], {'--ask-for-approval': 'untrusted'})
        self.assertEqual(result, [['--ask-for-approval', 'untrusted']])

    async def test_permissions_precede_long_tool_output(self):
        for agent in ('codex', 'claude'):
            state, _ = self.binding(agent, self.ONE)
            state.data['flags'] = []
            root = self.data / 'history' / agent
            if agent == 'codex':
                path = root / 'sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
                row = dict(type='turn_context', payload=dict(sandbox_policy=dict(type='read-only'), approval_policy='untrusted'))
                expected = dict(sandbox='read-only', approvalPolicy='untrusted')
            else:
                path = root / 'projects/-workspace' / f'{self.ONE}.jsonl'
                row = dict(sessionId=self.ONE, permissionMode='plan')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(row) + '\n' + (json.dumps(dict(output='x' * 65536)) + '\n') * 65)
            driver = DRIVERS[agent]('cx', self.project, 'work', None, identity=self.ONE, environment={})
            handoff.configure(driver, state, True)
            if agent == 'codex':
                self.assertEqual(driver.policy, expected)
            else:
                self.assertEqual(driver.options, ['--permission-mode', 'plan', '--allow-dangerously-skip-permissions'])

    async def test_claude_recorded_plan_preserves_launch_choices_in_both_directions(self):
        state, bridge = self.binding('claude', self.ONE)
        path = self.data / 'history/claude/projects/-workspace' / f'{self.ONE}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(sessionId=self.ONE, permissionMode='plan')))
        external = self.home / 'shared'
        external.mkdir()
        for launch in ([], ['--permission-mode', 'manual']):
            bridge.launcher = ['cx', str(self.project), '--add-dir', str(external), '--', *launch, '--resume', self.ONE]
            mounts, flags = handoff.options(bridge.launcher[2:], 'claude', self.project)
            state.data.update(flags=flags, mounts=mounts, phone=True)
            handoff.save(state.path, state.data)
            driver = DRIVERS['claude']('cx', self.project, 'work', None, identity=self.ONE, environment={})
            self.assertEqual(handoff.configure(driver, state, True), [])
            args = handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
            self.assertEqual(driver.extra, ['--add-dir', str(external)])
            self.assertEqual(args[args.index('--add-dir'):args.index('--')], driver.extra)
            for options in (driver.options, args[args.index('--') + 1:]):
                self.assertEqual(options[options.index('--permission-mode') + 1], 'plan')
                self.assertEqual(options.count('--allow-dangerously-skip-permissions'), 0 if launch else 1)
                self.assertNotIn('--dangerously-skip-permissions', options)

    async def test_codex_legacy_search_is_reported_without_blocking_takeover(self):
        state, bridge = self.binding('codex', self.ONE)
        driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
        bridge.launcher = ['cx', str(self.project), '--', '--strict-config', '-c', 'tools.web_search=true', 'resume', self.ONE]
        _, flags = handoff.options(bridge.launcher[2:], 'codex', self.project)
        state.data.update(flags=flags, phone=True)
        handoff.save(state.path, state.data)
        self.assertEqual(handoff.configure(driver, state, True), ['--config tools.web_search'])
        args = handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
        self.assertIn('--config tools.web_search', bridge.handoff_warning)
        for options in (driver.options, args):
            self.assertIn('--strict-config', options)
            self.assertNotIn('tools.web_search=true', options)
        _, state.data['flags'] = handoff.options(['--', '-c', 'tools.other=false'], 'codex', self.project)
        with self.assertRaisesRegex(conversation.DriverError, 'tools.other'):
            handoff.configure(driver, state, True)

    async def test_stricter_return_profile_survives_next_takeover(self):
        state, bridge = self.binding('codex', self.ONE)
        profile = self.data / 'profiles/codex/work/home/restricted.config.toml'
        profile.write_text('sandbox_mode="read-only"\nsandbox_workspace_write.network_access=false')
        path = self.data / 'history/codex/sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type='turn_context', payload=dict(sandbox_policy=dict(type='danger-full-access')))))
        bridge.launcher = ['cx', str(self.project), '--', '-p', 'restricted', 'resume', self.ONE]
        for saved in ([], [['--sandbox', 'workspace-write'], ['--config', 'sandbox_workspace_write.network_access=true']]):
            state.data.update(flags=saved, phone=True)
            handoff.save(state.path, state.data)
            env = dict(CX_ACCOUNT='work')
            args = handoff.terminal_launch(bridge, bridge.launcher, env)
            self.assertEqual(args[args.index('--profile') + 1], 'restricted')
            self.assertNotIn('danger-full-access', args)
            self.assertNotIn('workspace-write', args)
            self.assertNotIn('sandbox_workspace_write.network_access=true', args)
            state.data = json.loads(Path(env['CX_HANDOFF_CANDIDATE']).read_text())
            driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
            handoff.configure(driver, state, False)
            self.assertEqual(driver.policy['sandbox'], 'read-only')
            self.assertIn('sandbox_workspace_write.network_access=false', driver.options)
        state.data.update(flags=[['--profile', 'owner']], phone=True)
        handoff.save(state.path, state.data)
        with self.assertRaisesRegex(ValueError, 'profile'):
            handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))

    async def test_return_token_file_survives_next_takeover(self):
        token = self.home / 'new-token'
        token.write_text(SECRET)
        for agent, resume in [('claude', '--resume'), ('codex', 'resume')]:
            state, bridge = self.binding(agent, self.ONE)
            bridge.launcher = ['cx', str(self.project), '--', resume, self.ONE]
            for saved in (None, str(self.home / 'gh-file')):
                with self.subTest(agent=agent, saved=bool(saved)):
                    state.data.update(flags=[], token=saved, phone=True)
                    handoff.save(state.path, state.data)
                    env = dict(CX_ACCOUNT='work', CX_GH_TOKEN_FILE=str(token))
                    args = handoff.terminal_launch(bridge, bridge.launcher, env)
                    self.assertEqual(env.get('CX_GH_TOKEN_FILE'), str(token))
                    candidate = Path(env['CX_HANDOFF_CANDIDATE']).read_text()
                    self.assertNotIn(SECRET, candidate)
                    state.data = json.loads(candidate)
                    self.assertEqual(state.data['token'], str(token))
                    self.assertNotIn(str(token), str(args) + state.command())
                    driver = DRIVERS[agent]('cx', self.project, 'work', None, identity=self.ONE, environment={})
                    handoff.configure(driver, state, False)
                    self.assertEqual(driver.environment['CX_GH_TOKEN_FILE'], str(token))

    async def test_parked_return_keeps_saved_token_path(self):
        state, bridge = self.binding('claude', self.ONE)
        bridge.phone = state
        saved = self.home / 'gh-file'
        saved.unlink()
        saved.symlink_to(self.project / 'file')
        env = dict(CX_ACCOUNT='work', CX_GH_TOKEN_FILE=str(saved))
        handoff.terminal_launch(bridge, bridge.launcher, env)
        self.assertNotIn('CX_GH_TOKEN_FILE', env)
        self.assertIn('GitHub token file', bridge.handoff_warning)
        self.assertNotIn(str(saved), bridge.handoff_warning)

    async def test_return_mounts_survive_next_takeover(self):
        folder, file = self.home / 'extra', self.home / 'notes'
        folder.mkdir()
        file.touch()
        for agent, resume in [('claude', '--resume'), ('codex', 'resume')]:
            with self.subTest(agent=agent):
                state, bridge = self.binding(agent, self.ONE)
                state.data.update(flags=[], phone=True)
                handoff.save(state.path, state.data)
                bridge.launcher = ['cx', str(self.project), '--add-file', 'file', '--add-dir=' + str(folder),
                                   '--add-file', str(file), '--', resume, self.ONE]
                env = dict(CX_ACCOUNT='work')
                args = handoff.terminal_launch(bridge, bridge.launcher, env)
                expected = ['--add-file', str(self.project / 'file'), '--add-dir', str(self.project),
                            '--add-dir', str(folder), '--add-file', str(file)]
                self.assertEqual(args[args.index('--account') + 2:args.index('--')], expected)
                state.data = json.loads(Path(env['CX_HANDOFF_CANDIDATE']).read_text())
                driver = DRIVERS[agent]('cx', self.project, 'work', None, identity=self.ONE, environment={})
                handoff.configure(driver, state, False)
                self.assertEqual(driver.extra, expected)

    async def test_parked_return_does_not_follow_replaced_mount(self):
        state, bridge = self.binding('claude', self.ONE)
        bridge.phone = state
        file = self.project / 'file'
        file.unlink()
        file.symlink_to(self.home / 'gh-file')
        args = handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
        self.assertNotIn('--add-file', args)
        self.assertIn('added file (file)', bridge.handoff_warning)

    async def test_return_denied_tools_survive_next_takeover(self):
        state, bridge = self.binding('claude', self.ONE)
        bridge.launcher = ['cx', str(self.project), '--', '--disallowed-tools', 'Edit', '--resume', self.ONE]
        for previous in ([], ['Write', 'Edit']):
            saved = [['--disallowedTools', previous]] if previous else []
            state.data.update(flags=saved, phone=True)
            handoff.save(state.path, state.data)
            env = dict(CX_ACCOUNT='work')
            args = handoff.terminal_launch(bridge, bridge.launcher, env)
            state.data = json.loads(Path(env['CX_HANDOFF_CANDIDATE']).read_text())
            driver = DRIVERS['claude']('cx', self.project, 'work', None, identity=self.ONE, environment={})
            handoff.configure(driver, state, False)
            for options in (args[args.index('--') + 1:args.index('--resume')], driver.options):
                self.assertEqual(options, ['--disallowedTools', *(previous or ['Edit'])])

    async def test_codex_profile_preserves_recorded_policy_in_both_directions(self):
        state, bridge = self.binding('codex', self.ONE)
        state.data.update(flags=[['--profile', 'owner']], phone=True)
        handoff.save(state.path, state.data)
        bridge.launcher = ['cx', str(self.project), '--', 'resume', self.ONE]
        path = self.data / 'history/codex/sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type='turn_context', payload=dict(
            sandbox_policy=dict(type='workspace-write'), approval_policy='on-request'))))
        profile = self.data / 'profiles/codex/work/home/owner.config.toml'
        for content, sandbox, approval in [
                ('model="selected"', 'workspace-write', 'on-request'),
                ('sandbox_mode="read-only"', 'read-only', 'on-request'),
                ('sandbox_mode="read-only"\napproval_policy="untrusted"', 'read-only', 'untrusted')]:
            profile.write_text(content)
            driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
            handoff.configure(driver, state, False)
            self.assertEqual(driver.policy, dict(sandbox=sandbox, approvalPolicy=approval))
            self.assertIn('sandbox_mode=' + json.dumps(sandbox), driver.options)
            if approval == 'on-request':
                self.assertIn('approval_policy="on-request"', driver.options)
            if approval == 'untrusted':
                with self.assertRaises(handoff.UnsupportedApproval):
                    handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
                continue
            args = handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
            self.assertIn('--profile', args)
            if sandbox == 'read-only':
                self.assertNotIn('workspace-write', args)
            else:
                self.assertIn(sandbox, args)
            self.assertIn(approval, args)

    async def test_codex_legacy_approval_blocks_only_unsupported_returns(self):
        state, bridge = self.binding('codex', self.ONE)
        state.data.update(flags=[['--sandbox', 'read-only']], phone=True)
        handoff.save(state.path, state.data)
        bridge.launcher = ['cx', str(self.project), '--', 'resume', self.ONE]
        path = self.data / 'history/codex/sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type='turn_context', payload=dict(approval_policy='untrusted'))))
        driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
        handoff.configure(driver, state, False)
        self.assertEqual(driver.policy['approvalPolicy'], 'untrusted')
        for saved in (True, False):
            if not saved:
                state.path.unlink()
                lock = ConversationFile(self.data, 'codex', self.ONE)
                lock.acquire('discord', self.project, 'work')
                lock.release()
            env = dict(CX_ACCOUNT='work')
            with self.assertRaisesRegex(handoff.UnsupportedApproval, 'untrusted'):
                handoff.terminal_launch(bridge, bridge.launcher, env)
            self.assertNotIn('CX_HANDOFF_CANDIDATE', env)
        with path.open('a') as output:
            output.write('\n' + json.dumps(dict(type='turn_context', payload=dict(approval_policy='on-request'))))
        args = handoff.terminal_launch(bridge, bridge.launcher, dict(CX_ACCOUNT='work'))
        self.assertEqual(args[args.index('--ask-for-approval') + 1], 'on-request')
        if os.environ.get('CX_NATIVE_HISTORY') == '1':
            result = await asyncio.to_thread(subprocess.run, [os.environ.get('CX_NATIVE_CODEX', 'codex'),
                *args[args.index('--') + 1:]], cwd=self.project, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=10, env=dict(PATH=os.environ['PATH'], HOME=str(self.home), CODEX_HOME=str(self.home)))
            self.assertIn(b'stdin is not a terminal', result.stderr)

    @contextlib.asynccontextmanager
    async def codex_server(self, driver, home, *mounted):
        if binary := os.environ.get('CX_NATIVE_CODEX'):
            (home / 'codex').symlink_to(Path(binary).resolve())
        server = await asyncio.create_subprocess_exec(
            'bash', ROOT / 'container/cx-agent', '--cx-session', *mounted, '--', *driver.options, *driver.arguments(),
            cwd=self.project, env=dict(PATH=str(home) + ':' + os.environ['PATH'], HOME=str(home), CODEX_HOME=str(home)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

        async def rpc(key, method, params):
            server.stdin.write(json.dumps(dict(id=key, method=method, params=params)).encode() + b'\n')
            while True:
                reply = json.loads(await server.stdout.readline())
                if reply.get('id') == key:
                    return reply['result']

        try:
            async with asyncio.timeout(15):
                await rpc(1, 'initialize', dict(clientInfo=dict(name='cx-test', version='1')))
                server.stdin.write(b'{"method":"initialized"}\n')
                yield rpc
        finally:
            if server.returncode is None:
                server.kill()
            await server.wait()

    async def test_codex_app_server_resume_directories(self):
        state, _ = self.binding('codex', self.ONE)
        state.data['connect'] = []
        driver = DRIVERS['codex']('cx', self.project, 'work', mock.AsyncMock(), identity=self.ONE, environment={})
        args = ['-c', 'sandbox_workspace_write.writable_roots=["/owner"]',
                '--add-dir', 'relative', '-Cmain/sub', '--add-dir=/workspace/extra', '-sworkspace-write']
        mounts, state.data['flags'] = handoff.options(['--add-dir', '.', '--', *args], 'codex', self.project)
        self.assertEqual(mounts, [['--add-dir', str(self.project)]])
        self.assertEqual(handoff.configure(driver, state, False), [])
        self.assertEqual(driver.extra, ['--add-file', str(self.project / 'file'), '--add-dir', str(self.project)])
        self.assertNotIn('--cd', driver.options)
        # Exercise the final adapter with both CX-mapped and native directories.
        # An explicit override replaces config.toml, while its absence inherits it.
        (self.home / 'config.toml').write_text('[sandbox_workspace_write]\nwritable_roots=["/base"]\n')
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            binary = Path(folder) / 'codex'
            binary.write_text(f'#!{sys.executable}\nimport json, sys\nprint(json.dumps(sys.argv[1:]))\n')
            binary.chmod(0o755)
            for owner, launch in (('/owner', args), ('/base', args[2:])):
                _, state.data['flags'] = handoff.options(['--', *launch], 'codex', self.project)
                self.assertEqual(handoff.configure(driver, state, False), [])
                result = await asyncio.to_thread(
                    subprocess.run, ['bash', ROOT / 'container/cx-agent', '--cx-session', '--add-dir', '/workspace/main',
                                     '--', *driver.options, *driver.arguments()],
                    cwd=self.project, capture_output=True, text=True, timeout=10,
                    env=dict(PATH=folder + ':' + os.environ['PATH'], HOME=str(self.home), CODEX_HOME=str(self.home)))
                self.assertEqual(result.returncode, 0, result.stderr)
                native = json.loads(result.stdout)
                self.assertNotIn('--add-dir', native)
                key = 'sandbox_workspace_write.writable_roots='
                roots, = [json.loads(arg[len(key):]) for arg in native if arg.startswith(key)]
                self.assertCountEqual(roots, [owner, '/workspace/main', '/workspace/main/sub/relative', '/workspace/extra'])
        with mock.patch.object(driver, 'rpc', return_value=dict(thread=dict(id=self.ONE))) as rpc, \
                mock.patch.object(driver, 'send'):
            await driver.handshake()
            rpc.assert_awaited_with('thread/resume', dict(threadId=self.ONE, excludeTurns=True,
                                    cwd='/workspace/main/sub', sandbox='workspace-write'))

        if os.environ.get('CX_NATIVE_HISTORY') == '1':
            home = self.home / 'resume'
            day = home / 'sessions/2026/12/24'
            day.mkdir(parents=True)
            path = day / f'rollout-2026-12-24T12-00-00-{self.ONE}.jsonl'
            stamp = '2026-12-24T12:00:00Z'
            meta = dict(id=self.ONE, timestamp=stamp, cwd=str(self.project), originator='codex-tui',
                        cli_version='0.180.0', source='cli', model_provider='openai')
            message = dict(type='message', role='user', content=[dict(type='input_text', text='fixture')])
            path.write_text(''.join(json.dumps(dict(timestamp=stamp, type=kind, payload=data)) + '\n'
                                    for kind, data in [('session_meta', meta), ('response_item', message)]))
            sub = self.project / 'sub'
            roots = [sub / 'relative', self.project / 'other directory']
            owner, mounted = self.project / 'owner', self.project / 'mounted'
            for root in [*roots, owner, mounted]:
                root.mkdir(parents=True)
            (home / 'config.toml').write_text('[sandbox_workspace_write]\nwritable_roots=' + json.dumps([str(owner)]))
            args = ['--cd', str(sub), '--add-dir', 'relative', '--add-dir', str(roots[1]), '-sworkspace-write']
            _, state.data['flags'] = handoff.options(['--', *args], 'codex', self.project)
            self.assertEqual(handoff.configure(driver, state, False), [])
            async with self.codex_server(driver, home, '--add-dir', str(mounted)) as rpc:
                resumed = await rpc(2, 'thread/resume', dict(threadId=self.ONE, excludeTurns=True, **driver.policy))
                self.assertEqual(resumed['cwd'], str(sub))
                self.assertCountEqual(resumed['sandbox']['writableRoots'], list(map(str, [*roots, owner, mounted])))

    async def test_codex_app_server_search_and_local_provider(self):
        state, _ = self.binding('codex', self.ONE)
        driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
        state.data['connect'] = []
        for provider in ('ollama', 'lmstudio'):
            args = ['--oss', '--local-provider', provider, '--search']
            _, flags = handoff.options(['--', *args], 'codex', self.project)
            state.data['flags'] = flags
            self.assertEqual(handoff.configure(driver, state, False), [])
            self.assertEqual(driver.options[-4:], ['--config', 'web_search="live"',
                                                   '--config', 'model_provider=' + json.dumps(provider)])
            self.assertFalse(set(args) & set(driver.options))
            self.assertEqual(handoff.native_args(state.data['flags']), args)

            if os.environ.get('CX_NATIVE_HISTORY') == '1':
                home = self.home / provider
                home.mkdir()
                (home / 'config.toml').write_text('web_search="disabled"\n')
                async with self.codex_server(driver, home) as rpc:
                    config = await rpc(2, 'config/read', {})
                    self.assertEqual(config['config']['web_search'], 'live')
                    started = await rpc(3, 'thread/start', dict(ephemeral=True))
                    self.assertEqual(started['modelProvider'], provider)

        # A provider chosen interactively is recorded in the rollout header.
        state.data['flags'] = [['--oss', None]]
        path = self.data / 'history/codex/sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl'
        path.parent.mkdir(parents=True)
        for identity, provider in [(self.TWO, 'ollama'), (self.ONE, 'openai'), (self.ONE, 'ollama')]:
            path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=identity, model_provider=provider))))
            if identity == self.ONE and provider == 'ollama':
                self.assertEqual(handoff.configure(driver, state, False), [])
                self.assertIn('model_provider="ollama"', driver.options)
            else:
                with self.assertRaisesRegex(conversation.DriverError, '--oss'):
                    handoff.configure(driver, state, False)
        state.data['flags'] = [['--local-provider', 'ollama']]
        self.assertEqual(handoff.configure(driver, state, False), ['--local-provider'])

    async def test_codex_app_server_profile(self):
        state, _ = self.binding('codex', self.ONE)
        state.data['flags'] = [['--profile', 'owner']]
        profile = self.data / 'profiles/codex/work/home/owner.config.toml'
        driver = DRIVERS['codex']('cx', self.project, 'work', None, identity=self.ONE, environment={})
        handoff.configure(driver, state, False)
        self.assertNotIn('sandbox', driver.policy)
        self.assertEqual(driver.environment['CX_CODEX_PROFILE_POLICY'], '1')
        profile.write_text('model="chosen"\nsandbox_mode="read-only"\napproval_policy="untrusted"\n')
        handoff.configure(driver, state, False)
        self.assertEqual(driver.policy, dict(sandbox='read-only', approvalPolicy='untrusted'))
        self.assertIn('model="chosen"', driver.options)
        self.assertNotIn('--profile', driver.options)
        if os.environ.get('CX_NATIVE_HISTORY') == '1':
            await asyncio.to_thread(subprocess.run, [os.environ.get('CX_NATIVE_CODEX', 'codex'), *driver.options,
                                    *driver.arguments(), '--print-startup-config'], check=True, timeout=10,
                                    cwd=self.project, capture_output=True,
                                    env=dict(PATH=os.environ['PATH'], HOME=str(self.home), CODEX_HOME=str(profile.parent)))
        profile.write_text('notify=["private-command"]')
        self.assertEqual(handoff.configure(driver, state, False), ['SSH and any remote mount', '--profile notify'])
        self.assertNotIn('private-command', str(driver.options))
        for content in ('[permissions]\ncustom="restricted"', None):
            if content:
                profile.write_text(content)
            else:
                profile.unlink()
            with self.assertRaisesRegex(conversation.DriverError, '--profile'):
                handoff.configure(driver, state, False)
        other = self.home / 'other.toml'
        other.write_text('sandbox_mode="danger-full-access"')
        profile.symlink_to(other)
        with self.assertRaisesRegex(conversation.DriverError, '--profile'):
            handoff.configure(driver, state, False)

    async def test_options_and_distinct_missing_resources(self):
        for agent, options in [('codex', ['--config', 'model_provider="example"', '--search']),
                               ('claude', ['--fallback-model', 'sonnet', '--disallowedTools', 'Edit', 'Write'])]:
            _, flags = handoff.options(['--', *options, '--display-only=' + SECRET], agent, self.project)
            self.assertEqual(handoff.native_args(flags), options)
            self.assertIn(['missing', '--display-only'], flags)
            self.assertNotIn(SECRET, str(flags))
        _, flags = handoff.options(['--', '--config', 'sandbox_workspace_write.writable_roots=[123]'], 'codex', self.project)
        self.assertIn(['unsupported', '--config sandbox_workspace_write.writable_roots'], flags)
        state, _ = self.binding('claude', self.ONE)
        state.data['mounts'] = [['--add-dir', str(self.project / name)] for name in ('analysis', 'reports')]
        self.assertEqual(state.resources({})[1], ['added directory (analysis)', 'added directory (reports)'])

    async def test_scratch_stream_exceeds_previous_limits(self):
        self.assertGreaterEqual(scratch.LIMIT, 256 * 1024 * 1024)
        self.assertGreaterEqual(scratch.FILES, 50000)
        source, target = self.home / 'source', self.home / 'target'
        source.mkdir()
        target.mkdir()
        with (source / 'large').open('wb') as output:
            output.truncate(33 * 1024 * 1024)
        for i in range(4097):
            (source / str(i)).touch()
        with scratch.snapshot(source) as archive:
            scratch.restore(archive, target)
        self.assertEqual(len(list(target.iterdir())), 4098)
        self.assertEqual((target / 'large').stat().st_size, 33 * 1024 * 1024)

    async def test_disconnected_ssh_still_copies_scratch_and_parks(self):
        self.rows(dict(id=self.ONE, name='Disconnected'))
        state, _ = self.binding('claude', self.ONE)
        terminal = self.known(self.ONE)
        pid, started = self.launch(conversation=self.ONE)
        bot = await self.begin()

        def stop(pid, started):
            self.assertEqual(state.marker.read_text(), state.data['generation'])
            state.ack.write_text(state.data['generation'])
            self.launch(pid, started, int(time.time()), conversation=self.ONE)
            terminal.release()

        bot.end_terminal = stop
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        failure = handoff.ScratchFailure('files', [('data_*' + SECRET, 60000), ('x' * 200, 1)], 0)
        with mock.patch.object(handoff, 'scratch', return_value=failure) as copy:
            self.discord.write(channel, 'local')
            await self.until(lambda: self.find(channel, 'Take over only'))
            copy.assert_not_called()
            self.tap(channel, 'Take over only', 'Take over')
            await self.until(lambda: self.lines('prompts'))
            copy.assert_called_once_with(state.archive, pid, started)
            self.assertTrue(state.parked())
            env = bot.talks[channel].driver.environment
            self.assertNotIn('CX_SSH_BRIDGE_DIR', env)
            self.assertIn('Missing: scratch files', env['CX_SSH_INSTRUCTIONS'])
            self.assertTrue(self.find(channel, 'too many files. The limit is 50,000 files. Folders with the most files: '
                                               r'data\_\*\[redacted\] (60,000 files), ' + 'x' * 59 + '… (1 file).'))

    async def test_return_to_the_computer_says_why_scratch_was_not_copied(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'hello')
        talk = bot.talks[channel]
        await self.until(lambda: talk.driver and not talk.driver.active and not talk.pending and not talk.finishing)
        failure = handoff.ScratchFailure('size', [('build_' + SECRET, 300 * 1024 ** 2)], 5)
        with mock.patch.object(handoff, 'scratch', return_value=failure):
            self.assertTrue(await bot.release('claude', talk.driver.identity))
        message = await self.until(lambda: self.find(channel, 'too large'))
        self.assertIn(r'Largest folders: build\_\[redacted\] (300.0 MiB).', message['content'])
        self.assertNotIn(SECRET, message['content'])
        self.assertFalse(talk.handoff().archive.exists())

    async def test_scratch_warnings_name_only_the_actual_reason(self):
        for failure in (handoff.ScratchFailure(), False):
            words = module.scratch_warning(failure, ())
            self.assertIn('Copying /tmp failed', words)
            self.assertNotRegex(words, 'limit|MiB|50,000')
        # Files outside of folders can be the only cause, or the main one.
        words = module.scratch_warning(handoff.ScratchFailure('size', [], 300 * 1024 ** 2), ())
        self.assertIn('Outside of folders: 300.0 MiB', words)
        self.assertNotIn('Largest folders', words)
        words = module.scratch_warning(handoff.ScratchFailure('files'), ())
        self.assertIn('too many files. The limit is 50,000 files. Files in /tmp may be missing.', words)
        words = module.scratch_warning(handoff.ScratchFailure('size', [('a', 1)], 2), ())
        self.assertIn('Largest folders: a (1 KiB). Outside of folders: 1 KiB.', words)

    @contextlib.contextmanager
    def fake_container(self, root, replace=(), program=None):
        """Run the real snapshot program, with another folder and lower limits."""
        folder = self.home / 'fake-docker'
        folder.mkdir(exist_ok=True)
        docker = folder / 'docker'
        docker.write_text(f'#!{sys.executable} -IS\n' + textwrap.dedent(f'''\
            import sys
            if sys.argv[1] == 'ps':
                print('cx-1000-7')
                sys.exit()
            code = {program!r}
            if code is None:
                code = sys.argv[-2]
                for old, new in {[("'/tmp'", repr(str(root))), *replace]!r}:
                    assert old in code
                    code = code.replace(old, new)
            sys.argv[:] = ['-c', 'snapshot']
            exec(compile(code, 'snapshot', 'exec'), dict(__name__='__main__'))
            '''))
        docker.chmod(0o755)
        with mock.patch.dict(os.environ, PATH=str(folder) + os.pathsep + os.environ['PATH']):
            yield self.home / 'copy.scratch'

    def small_scratch(self):
        source = self.home / 'source'
        for name, files, size in [('many', 6, 1), ('large', 1, 900), ('some', 3, 100), ('few', 2, 20)]:
            (source / name / 'nested').mkdir(parents=True)
            for index in range(files):
                (source / name / 'nested' / str(index)).write_bytes(b'x' * size)
        (source / 'empty').mkdir()
        (source / 'linked').symlink_to(source / 'large')
        (source / 'few' / 'alias').symlink_to(source / 'large' / 'nested' / '0')
        os.link(source / 'large' / 'nested' / '0', self.home / 'second-name')
        (source / 'large' / 'nested' / '1').write_bytes(b'x' * 800)
        return source

    async def test_scratch_limits_report_the_largest_folders(self):
        source = self.small_scratch()
        size, files = ('LIMIT = 256 * 1024 * 1024', 'LIMIT = 1000'), ('FILES = 50000', 'FILES = 5')
        with self.fake_container(source) as path:
            self.assertIs(handoff.scratch(path, 7, 1000), True)
            target = self.home / 'target'
            target.mkdir()
            with path.open('rb') as archive:
                scratch.restore(archive, target)
            self.assertEqual(len([p for p in target.rglob('*') if p.is_file()]), 12)
        for change, reason, folders in [
                (size, 'size', [('large', 800), ('some', 300), ('few', 40)]),
                (files, 'files', [('many', 6), ('some', 3), ('few', 2)])]:
            path.write_bytes(b'an older copy')
            with self.subTest(reason), self.fake_container(source, [change]) as path:
                failure = handoff.scratch(path, 7, 1000)
                self.assertFalse(failure)
                self.assertEqual((failure.reason, failure.folders, failure.direct), (reason, folders, 0))
                # Neither the partial copy nor an older one can be restored.
                self.assertFalse(path.exists() or list(self.home.glob('*.scratch')))
        # The totals are not exact when measuring runs out of time.
        with self.fake_container(source, [size, ('MEASURE_UNTIL = 80', 'MEASURE_UNTIL = -1')]) as path:
            failure = handoff.scratch(path, 7, 1000)
            self.assertEqual((failure.reason, failure.folders, failure.direct), ('size', [], None))
        # A file outside of folders is counted on its own.
        (source / 'file').write_bytes(b'x' * 2000)
        with self.fake_container(source, [size]) as path:
            self.assertEqual(handoff.scratch(path, 7, 1000).direct, 2000)

    async def test_other_scratch_failures_never_claim_a_limit(self):
        source = self.small_scratch()
        good = json.dumps(dict(reason='size', folders=[['a', 2]], direct=0))

        def program(report, status=scratch.OVER_LIMIT):
            return f'import sys\nsys.stdout.write("partial")\nsys.stderr.write({report!r})\nsys.exit({status})'
        with self.fake_container(source, program=program(good)) as path:
            self.assertEqual(handoff.scratch(path, 7, 1000).reason, 'size')
            self.assertEqual(handoff.scratch(path, 8, 1000).reason, 'failed')  # No such container
        # A large amount on either pipe cannot block the other one.
        noisy = 'import sys\nsys.stderr.write("x" * 1000000)\nsys.stderr.flush()\nsys.stdout.write("whole")'
        with self.fake_container(source, program=noisy) as path:
            self.assertIs(handoff.scratch(path, 7, 1000), True)
            self.assertEqual(path.read_bytes(), b'whole')
        with self.fake_container(source, program=program('WARNING: Error loading config file\n' + good + '\n')) as path:
            self.assertEqual(handoff.scratch(path, 7, 1000).reason, 'size')
        reports = [program(good, 1), program(''), program('{'), program('[]'), program(good + ' ' * 9000),
                   program('[' * 5000), noisy + '\nsys.exit(3)', 'raise ValueError', '']
        for change in (dict(reason='failed'), dict(reason=['size']), dict(extra=1), dict(folders={}), dict(folders=None),
                       dict(folders=[['a', 2]] * 4), dict(folders=[['a', 1], ['b', 2]]), dict(folders=[['a']]),
                       dict(folders=[['a/b', 2]]), dict(folders=[['..', 2]]), dict(folders=[['', 2]]), dict(folders=[['x' * 256, 2]]),
                       dict(folders=[['a', True]]), dict(folders=[['a', 0]]), dict(folders=[['a', 1.5]]), dict(folders=[['a', 1 << 60]]),
                       dict(folders=[[1, 2]]), dict(direct=None), dict(direct=-1), dict(direct='1')):
            reports.append(program(json.dumps(dict(json.loads(good), **change))))
        for code in reports:
            with self.subTest(code[:200]), self.fake_container(source, program=code) as path:
                failure = handoff.scratch(path, 7, 1000)
                self.assertEqual((failure.reason, failure.folders), ('failed', ()))
                self.assertFalse(failure or path.exists())
        # A deep folder is no limit that the user can act on.
        deep = source.joinpath(*'d' * 66)
        deep.mkdir(parents=True)
        with self.fake_container(source) as path:
            self.assertEqual(handoff.scratch(path, 7, 1000).reason, 'failed')
        clock = iter([0, 0, 91, 91])
        with self.fake_container(source, program='import time\nprint("x", flush=True)\ntime.sleep(30)') as path, \
                mock.patch.object(handoff, 'time', SimpleNamespace(monotonic=lambda: next(clock))):
            self.assertEqual(handoff.scratch(path, 7, 1000).reason, 'failed')
        self.assertFalse(list(self.home.glob('*.scratch')))

    async def test_scratch_folder_names_are_made_harmless(self):
        name = 'ghp_' + 'a' * 10 + '\x1b' + 'a' * 20 + '\n\udcff@everyone'
        failure = handoff.scratch_failure(json.dumps(dict(reason='size', folders=[[name, 2]], direct=0)))
        words = module.scratch_warning(failure, ())
        self.assertIn(r'ghp\_aaaaaaaaaa?aaaaaaaaaaaaaaaaaaaa??\@everyone (1 KiB)', words)
        # A secret is removed before a long name is cut in the middle of it.
        failure = handoff.ScratchFailure('size', [('x' * 55 + SECRET, 2)], 0)
        words = module.scratch_warning(failure, [SECRET])
        self.assertNotIn(SECRET[:4], words)
        self.assertIn('x' * 55 + r'\[red… (1 KiB)', words)

    async def test_claude_phone_and_return_validate_with_ssh_mcp(self):
        state, bridge = self.binding('claude', self.ONE)
        state.data['ssh']['CX_SSH_MCP'] = '1'
        handoff.save(state.path, state.data)
        driver = conversation.ClaudeDriver('cx', self.project, 'work', None, identity=self.ONE, environment={})
        handoff.configure(driver, state, True)
        bridge.phone = state
        env = dict(CX_ACCOUNT='work', **state.data['ssh'])
        returned = handoff.terminal_launch(bridge, bridge.launcher, env)
        # Claude 2.1.358 accepts --permission-prompt-tool but omits it from help.
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            binary = Path(folder) / 'claude'
            binary.write_text(f'#!{sys.executable}\n' + """import json, sys
if sys.argv[1:] == ['--help']:
    print('''  -p, --print
  --settings <file>
  --mcp-config <configs...>
  --append-system-prompt <text>
  --system-prompt-snapshot <mode>
  --output-format <format>
  --input-format <format>
  --verbose
  --resume [id]
  --permission-mode <mode>
  --effort <level>
  --add-dir <directories...>''')
else:
    print(json.dumps(sys.argv[1:]))
""")
            binary.chmod(0o755)
            if os.getuid() == 0:
                uid = Path(folder) / 'id'
                uid.write_text('#!/bin/sh\necho 1000\n')
                uid.chmod(0o755)
            for phone, args, environment in (
                    (True, driver.options + driver.arguments(), driver.environment),
                    (False, returned[returned.index('--') + 1:], env)):
                result = await asyncio.to_thread(
                    subprocess.run, ['bash', ROOT / 'container/cx-agent', '--cx-session', '--', *args],
                    cwd=self.project, capture_output=True, text=True, timeout=10,
                    env=dict(environment, CX_AGENT='claude', PATH=folder + ':' + os.environ['PATH'],
                             HOME=str(self.home), CLAUDE_CONFIG_DIR=str(self.data), CX_PROJECT_ROOT=str(self.project),
                             CX_GUIDANCE_FILE=str(ROOT / 'container/cx-guidance.txt'), CX_SSH_SOCKET='/cx-ssh/bridge.sock'))
                self.assertEqual(result.returncode, 0, result.stderr)
                native = json.loads(result.stdout)
                self.assertIn('cx_ssh', native[native.index('--mcp-config') + 1])
                self.assertEqual(native[native.index('--resume') + 1], self.ONE)
                self.assertEqual(native[native.index('--permission-mode') + 1], 'plan')
                self.assertNotIn('--dangerously-skip-permissions', native)
                if phone:
                    self.assertEqual(native[native.index('--permission-prompt-tool') + 1], 'stdio')

    async def test_idle_close_waits_for_codex_terminals_and_local_workflows(self):
        bot = await self.begin()
        with mock.patch.object(conversation, 'local_workflows', return_value=[]) as probe:
            channel = await self.talk(bot, 'background codex', 'codex')
            await self.quiet(bot, channel)
            talk = bot.talks[channel]
            driver = talk.driver
            await self.until(lambda: probe.called)  # For the note in the channel
            probe.reset_mock()
            await bot.sweep()
            probe.assert_not_called()
            driver.last_used -= module.IDLE_CLOSE + 10
            for _ in range(2):
                await bot.sweep()
                self.assertIs(talk.driver, driver)
                self.assertIn('1 background task', bot.summary())
            with mock.patch.object(driver, 'rpc', return_value=dict(data=[])):
                for role in ('consumer', 'worker'):
                    driver.next_idle_probe = 0
                    probe.return_value = [f'issue-81 (12345678, {role})']
                    await bot.sweep()
                    self.assertIs(talk.driver, driver)
                    self.assertIn(role, bot.summary())
                self.assertGreater(driver.next_idle_probe, time.monotonic())
                driver.next_idle_probe = 0
                probe.return_value = []
                await bot.sweep()
                self.assertIsNone(talk.driver)
                self.assertFalse(driver.alive)

    async def test_failed_workflow_probe_keeps_driver_and_warns_before_switch(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'work here', 'codex')
        await self.quiet(bot, channel)
        talk = bot.talks[channel]
        driver = talk.driver
        driver.last_used -= module.IDLE_CLOSE + 10
        name = f'cx-{int(driver.started)}-{driver.process.pid}'.encode()
        timeout = subprocess.TimeoutExpired('docker', 5)
        with mock.patch.object(conversation, 'local_workflows', probe_workflows), \
                mock.patch.object(module, 'local_workflows', probe_workflows), \
                mock.patch.object(subprocess, 'check_output', side_effect=[timeout, name, timeout, name, b'[]']):
            await bot.sweep()
            self.assertIs(talk.driver, driver)
            self.assertIn('Could not check', bot.summary())
            await talk._explain_busy(dict(holder='terminal', surely=[dict(pid=driver.process.pid, started=driver.started)]), False)
            self.assertTrue(self.find(channel, 'could not check whether a local workflow'))
            driver.next_idle_probe = 0
            await bot.sweep()
            self.assertIsNone(talk.driver)

    async def test_switch_card_names_local_workflows_for_both_assistants(self):
        bot = await self.begin()
        for agent in ('claude', 'codex'):
            channel = await self.talk(bot, 'work here', agent)
            await self.quiet(bot, channel)
            talk = bot.talks[channel]
            with mock.patch.object(module, 'local_workflows', return_value=['issue-81 (12345678, consumer)']):
                await talk._explain_busy(dict(holder='terminal', surely=[dict(pid=123, started=42)]), False)
                self.assertIn('12345678', self.find(channel, 'Switching stops')['content'])

    async def test_release_background_once_for_both_assistants(self):
        bot = await self.begin()
        for agent in ('claude', 'codex'):
            channel = await self.talk(bot, 'background ' + agent, agent)
            talk = bot.talks[channel]
            driver = talk.driver
            await self.until(lambda: not driver.active and not talk.pending and not talk.finishing)
            if agent == 'claude':
                self.assertTrue(talk.busy)  # Background still protects against expiry.
                await driver.message(dict(type='system', subtype='background_tasks_changed',
                                          tasks=[dict(description='Monitor tests'), dict(name='Monitor build ' + SECRET)]))
                expected = 'Monitor tests'
            else:
                await driver.message(dict(method='thread/started', params=dict(thread=dict(id='child', agentNickname='Scout'))))
                expected = 'sleep 300'
            def copy(path, *args):
                path.write_bytes(b'scratch')
                return True
            with mock.patch.object(handoff, 'scratch', copy):
                self.assertTrue(await bot.release(agent, driver.identity))
                self.assertTrue(await bot.release(agent, driver.identity))
            self.assertFalse(driver.alive)
            self.assertEqual(talk.handoff().archive.read_bytes(), b'scratch')
            self.assertFalse(ConversationFile(self.data, agent, driver.identity).locked())
            message = await self.until(lambda: self.find(channel, 'Ended 2 local background tasks'))
            self.assertIn(expected, message['content'])
            self.assertNotIn(SECRET, message['content'])
            self.assertTrue(message['flags'] & module.SILENT)
            self.assertEqual(sum('Open on your computer' in msg for msg in self.discord.texts(channel)), 1)
            guidance = handoff.return_guidance(self.data, agent, driver.identity, str(self.project), 'work',
                                                'developer_instructions="Existing instructions"')
            self.assertIn(expected, guidance)
            self.assertNotIn(SECRET, guidance)
            if agent == 'codex':
                self.assertIn('Scout', guidance)
                self.assertIn('Existing instructions', guidance)

    async def test_claude_child_approval_does_not_pause_parent_reply(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'slow work')
        talk = bot.talks[channel]
        driver = talk.driver
        await self.until(lambda: self.find(channel, 'sleep 60'))
        await driver.message(dict(type='control_request', request_id='child', request=dict(
            subtype='can_use_tool', agent_id='worker', tool_name='Bash', input=dict(command='ls'))))
        await driver.message(dict(type='assistant', message=dict(content=[dict(type='text', text='Parent continued.')])))
        details = {}
        self.assertFalse(await bot.release('claude', driver.identity, details))
        self.assertEqual(details['reason'], 'reply')
        self.assertTrue(driver.alive)
        self.assertTrue(talk.pending)
        await driver.message(dict(type='result', subtype='success'))
        await self.until(lambda: self.find(channel, 'Parent continued.') and not talk.pending)
        self.assertTrue(await bot.release('claude', driver.identity))

    async def test_codex_child_approval_does_not_pause_parent_reply(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'slow work', 'codex')
        talk = bot.talks[channel]
        driver = talk.driver
        await self.until(lambda: self.find(channel, 'sleep 60'))
        await driver.message(dict(method='turn/started', params=dict(threadId='child', turn=dict(id='other'))))
        await driver.message(dict(id=8, method='item/commandExecution/requestApproval',
                                  params=dict(threadId='child', turnId='other', itemId='i', command='ls')))
        await self.until(lambda: self.find(channel, 'Run a command'))
        details = {}
        self.assertFalse(await bot.release('codex', driver.identity, details))
        self.assertEqual(details['reason'], 'reply')
        self.assertTrue(driver.alive)
        self.assertTrue(talk.pending)
        await driver.message(dict(method='item/completed', params=dict(threadId=driver.identity,
            item=dict(type='agentMessage', id='m', text='Parent continued.'))))
        await driver.message(dict(method='turn/completed', params=dict(threadId=driver.identity,
            turn=dict(id=driver.turn, status='completed'))))
        await self.until(lambda: self.find(channel, 'Parent continued.') and not talk.pending)
        self.assertTrue(await bot.release('codex', driver.identity))

    async def test_release_rechecks_wake_up_completion_and_input(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'background')
        talk = bot.talks[channel]
        driver = talk.driver
        await self.until(lambda: driver.background and not talk.finishing and not talk.pending)
        async def release_during(event):
            started, resume = threading.Event(), threading.Event()
            def scratch(path, *args):
                started.set()
                self.assertTrue(resume.wait(5))
                path.write_bytes(b'copy')
                return True
            details = {}
            with mock.patch.object(handoff, 'scratch', scratch):
                release = asyncio.create_task(bot.release('claude', driver.identity, details))
                await self.until(started.is_set)
                other = {}
                self.assertFalse(await bot.release('claude', driver.identity, other))
                self.assertEqual(other['reason'], 'switch')
                await event()
                resume.set()
                await release
            return details.get('reason')

        async def wake():
            await driver.message(dict(type='system', subtype='init'))
            await driver.message(dict(type='assistant', message=dict(content=[dict(type='text', text='Monitor woke up.')])))

        self.assertEqual(await release_during(wake), 'reply')
        self.assertTrue(driver.alive)
        self.assertFalse(talk.handoff().archive.exists())
        with self.assertRaises(Busy):
            self.known(driver.identity)
        await driver.message(dict(type='result', subtype='success'))
        await self.until(lambda: not talk.finishing)
        self.assertEqual(self.discord.texts(channel).count('Monitor woke up.'), 1)

        async def message():
            self.discord.write(channel, 'once')
            await self.until(lambda: talk.pending and talk.inputs.empty())
            self.assertEqual(next(iter(talk.pending.values()))['state'], 'queued')

        self.assertEqual(await release_during(message), 'message')
        await self.until(lambda: 'Echo: once' in self.discord.texts(channel) and not talk.finishing)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['background', 'once'])
        async def complete():
            await driver.message(dict(type='system', subtype='background_tasks_changed', tasks=[]))
        self.assertIsNone(await release_during(complete))
        await self.until(lambda: self.find(channel, 'Open on your computer'))
        self.assertFalse(self.find(channel, 'Ended 1 local background task'))
        self.assertFalse(driver.alive)
        await wake()  # Native events that lost ownership cannot begin another turn.
        self.assertFalse(driver.active)
        self.assertEqual(self.discord.texts(channel).count('Monitor woke up.'), 1)

    async def test_question_survives_return_with_background_work(self):
        bot = await self.begin()
        channel = await self.talk(bot, 'ask a question')
        await self.until(lambda: bot.open_question(channel))
        talk = bot.talks[channel]
        driver = talk.driver
        await driver.message(dict(type='system', subtype='background_tasks_changed', tasks=[dict(task_id='one')]))
        self.assertTrue(await bot.release('claude', driver.identity))
        guidance = handoff.return_guidance(self.data, 'claude', driver.identity, str(self.project), 'work', '')
        self.assertIn('Tea or coffee?', guidance)
        self.assertIn('Ended 1 local background task.', guidance)
        await self.until(lambda: not bot.cards)

        channel = await self.talk(bot, 'codex background', 'codex')
        talk = bot.talks[channel]
        await self.quiet(bot, channel)
        driver = talk.driver
        question = 'Which branch? 🚀'
        await driver.message(dict(method='item/completed', params=dict(threadId=driver.identity,
            item=dict(type='agentMessage', id='q', questions=[dict(title=question, options=['Main'])]))))
        await self.until(lambda: bot.open_question(channel))
        self.assertTrue(await bot.release('codex', driver.identity))
        for existing in ('', 'developer_instructions="Existing instructions"'):
            with self.subTest(existing=existing):
                guidance = handoff.return_guidance(self.data, 'codex', driver.identity, str(self.project), 'work', existing)
                instructions = tomllib.loads(guidance)['developer_instructions']
                self.assertIn(question, instructions)
                self.assertIn('sleep 300', instructions)

    async def test_exact_terminal_survives_repeated_transfers(self):
        self.rows(dict(id=self.ONE, name='Shared'))
        state, bridge = self.binding('claude', self.ONE)
        terminal = self.known(self.ONE)
        self.launch(conversation=self.ONE)
        bot = await self.begin()
        def stop(pid, started):
            self.assertEqual(state.marker.read_text(), state.data['generation'])
            self.assertFalse(state.parked())
            state.ack.write_text(state.data['generation'])
            self.launch(pid, started, int(time.time()), conversation=self.ONE)
            terminal.release()
        bot.end_terminal = stop
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        def copy(path, pid, started):
            if pid == os.getpid() and n == 0:
                return False
            path.write_bytes(b'[]')
            return True
        with mock.patch.object(handoff.Handoff, 'live', return_value=True), mock.patch.object(handoff, 'scratch', copy):
            for n in range(2):
                prompt = f'phone {n}'
                self.discord.write(channel, prompt)
                await self.until(lambda: self.find(channel, 'terminal stays open'))
                self.tap(channel, 'terminal stays open', 'Take over')
                await self.until(lambda: 'Echo: ' + prompt in self.discord.texts(channel))
                talk = bot.talks[channel]
                self.assertEqual(talk.driver.environment['CX_SSH_MCP'], '0')
                self.assertIn('switched to phone', talk.driver.environment['CX_SSH_INSTRUCTIONS'])
                if n == 0:
                    self.assertIn('Missing: scratch files', talk.driver.environment['CX_SSH_INSTRUCTIONS'])
                    self.assertTrue(self.find(channel, 'Copying /tmp failed'))
                await self.quiet(bot, channel)
                self.assertTrue(await bot.release('claude', self.ONE))
                self.assertTrue(state.archive.exists())
                bridge.phone = state
                env = dict(CX_ACCOUNT='work', **state.data['ssh'])
                args = handoff.terminal_launch(bridge, bridge.launcher, env)
                self.assertIn('switched to computer', env['CX_SSH_INSTRUCTIONS'])
                self.assertIn('plan', args)
                self.assertEqual(env['CX_GH_TOKEN_FILE'], str(self.home / 'gh-file'))
                self.assertEqual(env['CX_SCRATCH_COPY'], str(state.archive))
                if n == 0:
                    state, bridge = self.binding('claude', self.ONE)
                    terminal = self.known(self.ONE)
                    self.launch(conversation=self.ONE)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['phone 0', 'phone 1'])

    async def test_interrupted_switch_holds_unsent_input_and_never_replays(self):
        self.rows(dict(id=self.ONE, name='Interrupted'))
        self.known(self.ONE).release()
        state, _ = self.binding('claude', self.ONE)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'one message')
        await self.until(lambda: self.find(channel, 'SSH session is unavailable'))
        await self.end(bot, crash=True)
        bot = await self.begin()
        await self.until(lambda: self.find(channel, 'Interrupted switch'))
        self.assertTrue(await bot.release('claude', self.ONE))
        self.assertFalse(self.lines('prompts'))
        (self.home / 'refuse').touch()
        self.tap(channel, 'SSH session is unavailable', 'Take over')
        await self.until(lambda: self.find(channel, 'could not start'))
        self.assertEqual(next(iter(bot.talks[channel].pending.values()))['state'], 'held')
        self.assertFalse(self.lines('prompts'))
        (self.home / 'refuse').unlink()
        self.tap(channel, 'could not start', 'Try again')
        await self.until(lambda: self.lines('prompts'))
        await self.quiet(bot, channel)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['one message'])

    async def test_closed_connection_needs_a_choice_before_sending(self):
        self.rows(dict(id=self.ONE, name='Disconnected'))
        self.known(self.ONE).release()
        state, _ = self.binding('claude', self.ONE)
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'unsent')
        await self.until(lambda: self.find(channel, 'SSH session is unavailable'))
        self.assertFalse(self.lines('prompts'))
        self.tap(channel, 'SSH session is unavailable', 'Leave it')
        await self.until(lambda: not bot.talks[channel].pending)
        old = bot.talks[channel].record['choice']['token']
        self.discord.write(channel, 'local only')
        await self.until(lambda: bot.talks[channel].record['choice']['token'] != old)
        self.discord.press(channel, 'without:' + channel + ':' + old)
        await self.until(lambda: len([m for m in self.discord.messages[channel] if 'Take over only' in m.get('content', '')]) >= 3)
        self.assertFalse(self.lines('prompts'))
        token = bot.talks[channel].record['choice']['token']
        self.discord.press(channel, 'without:' + channel + ':' + token)
        await self.until(lambda: self.lines('prompts'))
        self.assertNotIn('CX_SSH_BRIDGE_DIR', bot.talks[channel].driver.environment)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['local only'])

    async def test_launch_limits_and_host_only_resources(self):
        for agent in ('codex', 'claude'):
            state, _ = self.binding(agent, self.ONE)
            history = self.data / 'history' / agent
            path = (history / 'sessions/2026/12/24' / f'rollout-{self.ONE}.jsonl' if agent == 'codex'
                    else history / 'projects/-workspace' / f'{self.ONE}.jsonl')
            path.parent.mkdir(parents=True)
            values = dict(model='chosen', effort='high', approval_policy='never', sandbox_policy=dict(type='danger-full-access'),
                          permissionMode='acceptEdits', ssh='other', token='/other', mounts=['/etc'])
            path.write_text(json.dumps(dict(type='turn_context', sessionId=self.ONE, payload=values, **values)))
            driver = DRIVERS[agent]('cx', self.project, 'work', None, identity=self.ONE, environment={})
            self.assertEqual(handoff.configure(driver, state, True), [])
            self.assertEqual(driver.environment['CX_SSH_HOST'], 'fixture')
            self.assertEqual(driver.environment['CX_SSH_MOUNT_MODE'], 'ro')
            self.assertNotIn(SECRET, state.path.read_text() + state.command() + str(driver.options))
            self.assertNotIn('gh-file', state.command())
            self.assertIn('--no-ssh-mcp', state.command())
            self.assertIn(str(self.project / 'file'), driver.extra)
            self.assertIn('high', str(driver.options))
            if agent == 'codex':
                self.assertEqual(driver.policy, dict(sandbox='read-only', approvalPolicy='untrusted', model='chosen'))
                self.assertIn('model_reasoning_summary="auto"', driver.options)
                self.assertNotIn('--profile', driver.options)
                self.assertIn('features.test=true', driver.options)
            else:
                self.assertIn('plan', driver.options)
                self.assertIn('chosen', driver.options)
            (self.home / 'gh-file').unlink()
            (self.project / 'file').unlink()
            self.assertCountEqual(handoff.configure(driver, state, True), ['added file (file)', 'GitHub token file'])
            driver.identity = self.TWO
            with self.assertRaises(conversation.DriverError):
                handoff.configure(driver, state, True)

    async def test_scratch_is_bounded_and_never_follows_links(self):
        source, target = self.home / 'source', self.home / 'target'
        target.mkdir()
        (source / 'dir').mkdir(parents=True)
        (source / 'dir' / 'work').write_text('safe')
        (source / 'outside').symlink_to(self.home)
        (source / 'alias').symlink_to(source / 'dir' / 'work')
        with scratch.snapshot(source) as raw:
            scratch.restore(raw, target)
        self.assertEqual((target / 'dir' / 'work').read_text(), 'safe')
        self.assertFalse((target / 'alias').exists())
        self.assertFalse((target / 'outside').exists())
        with self.assertRaises(ValueError):
            scratch.restore(scratch.HEADER.pack(10, 0) + b'../outside', target)
        with mock.patch.object(scratch, 'LIMIT', 1), self.assertRaises(ValueError):
            scratch.snapshot(source)

    async def test_new_terminal_conversations_find_their_project(self):
        now = time.time()
        self.launch(1001, int(now - 5000), int(now - 4000))
        self.launch(1002, int(now - 3000), int(now - 2000))
        self.launch(1003, int(now - 2500), int(now - 1500), self.home / 'other')
        running = self.launch(started=int(now - 500))
        third, fourth = str(uuid.uuid4()), str(uuid.uuid4())
        self.rows(dict(id=self.ONE, name='Clear Match', created=now - 4500), dict(id=self.TWO, name='Two Projects', created=now - 2200),
                  dict(id=third, name='Before CX Knew', created=now - 90000), dict(id=fourth, name='Still Open', created=now - 100))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual({item['name'] for item in bot.rows}, {'Clear Match', 'Still Open'})
        self.assertEqual(bot.hidden, 2)
        ended = []
        bot.end_terminal = lambda pid, started: (ended.append((pid, started)), self.launch(pid, started, int(time.time())))
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + fourth])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'continue here')
        await self.until(lambda: self.find(channel, 'may be open on your computer'))
        self.assertEqual(self.lines('prompts'), [])
        self.tap(channel, 'may be open', 'Take over')
        await self.until(lambda: 'Echo: continue here' in self.discord.texts(channel))
        self.assertEqual(ended, [running])

    async def test_several_terminals_are_never_guessed(self):
        now = time.time()
        self.launch(started=int(now - 500))
        self.launch(started=int(now - 400))
        self.rows(dict(id=self.ONE, name='Shared', created=now - 300))
        bot = await self.begin()
        bot.end_terminal = lambda *_: self.fail('No terminal may be ended')
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'one')
        self.discord.write(channel, 'two')
        card = await self.until(lambda: self.find(channel, 'one of 2 terminals'))
        self.assertEqual([b['label'] for b in self.discord.buttons(card)], ['Continue here', 'Leave it'])
        await self.until(lambda: self.find(channel, 'This message waits too'))
        self.discord.press(channel, 'takeover:' + channel)  # From an older card. It ends none of them.
        await self.until(lambda: sum('one of 2 terminals' in t for t in self.discord.texts(channel)) == 2)
        self.tap(channel, 'one of 2 terminals', 'Continue here')
        await self.until(lambda: 'Echo: two' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['one', 'two'])
        # A change that came from Discord does not raise the question again,
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        self.discord.write(channel, 'three')
        await self.until(lambda: 'Echo: three' in self.discord.texts(channel))
        # but a later change on the computer does.
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        self.rows(dict(id=self.ONE, name='Shared', created=now - 300, updated=time.time() + 30))
        self.discord.write(channel, 'four')
        await self.until(lambda: sum('one of 2 terminals' in t for t in self.discord.texts(channel)) == 3)
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['one', 'two', 'three'])

    async def test_work_on_the_computer_is_shown_before_the_reply(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.assertTrue(await bot.release('claude', bot.store.state['channels'][channel]['id']))
        identity = bot.store.state['channels'][channel]['id']
        await asyncio.sleep(1.1)
        self.known(identity).release()
        self.launch(4000001, int(time.time()), int(time.time()) + 1, conversation=identity)
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='user', text='old', at=time.time() - 500), dict(id='2', role='user', text='typed at the desk', at=time.time() + 1)]))
        self.discord.write(channel, 'and now?')
        await self.until(lambda: 'Echo: and now?' in self.discord.texts(channel))
        texts = self.discord.texts(channel)
        shown = next(i for i, t in enumerate(texts) if 'typed at the desk' in t)
        self.assertLess(shown, texts.index('Echo: and now?'))
        self.assertFalse(any(t.endswith('\nold') for t in texts))

    async def poll_computer(self, bot):
        # A concurrent menu refresh can already own a channel. The foreground
        # poll skips it, so wait for that check too before inspecting delivery.
        await bot.look_for_work()
        await self.until(lambda: not any(lock.locked() for lock in bot.catching.values()))

    async def computer_channel(self, bot, agent, identity, exact=True):
        channel, _ = await bot.open_channel(agent, str(self.project), 'work', identity=identity)
        terminal = ConversationFile(self.data, agent, identity)
        if exact:
            terminal.acquire('terminal', self.project, 'work')
            self.addCleanup(terminal.release)
        else:
            terminal.note(str(self.project), 'work')
        root = self.data / 'history' / agent
        path = (root / 'sessions/2026/12/24' / f'rollout-{identity}.jsonl' if agent == 'codex'
                else root / 'projects/-workspace' / f'{identity}.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        self.launch(conversation=identity if exact else None, agent=agent)
        return channel, path, terminal


    async def test_earlier_stops_at_previous_delivery(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        path.write_text(self.claude_record('start', 'already shown'))
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.writelines(self.claude_record(i, f'prompt {i}.') for i in range(21))
        await bot.look_for_work()
        self.tap(channel, 'Continued on your computer', 'Load earlier')
        await self.until(lambda: 'prompt 0.' in str(self.discord.texts(channel)))
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('already shown'), 1)
        for i in range(21):
            self.assertEqual(words.count(f'prompt {i}.'), 1)

    async def test_first_poll_skips_tool_only_tail(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        tool = [dict(type='tool_result', content='hidden' + 'x' * 1024**2)]
        path.write_text(self.claude_record('p', 'original prompt') +
                        self.claude_record('a', 'original reply', 'assistant') +
                        ''.join(self.claude_record(i, tool) for i in range(6)))
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.write(self.claude_record('next', 'next prompt'))
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('original prompt', 'original reply', 'next prompt'):
            self.assertEqual(words.count(phrase), 1)
        self.assertNotIn('hidden', words)

    async def test_earlier_skips_windows_of_tool_output(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        tool = [dict(type='tool_result', content='hidden' + 'x' * 1024**2)]
        path.write_text(self.claude_record('p', 'original prompt') +
                        ''.join(self.claude_record(i, tool) for i in range(6)) +
                        self.claude_record('a', 'final reply', 'assistant'))
        await bot.look_for_work()
        self.assertNotIn('original prompt', str(self.discord.texts(channel)))
        self.tap(channel, 'Continued on your computer', 'Load earlier')
        await self.until(lambda: 'original prompt' in str(self.discord.texts(channel)))
        self.assertNotIn('hidden', str(self.discord.texts(channel)))

    async def test_computer_activity_edits_once_a_minute(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        start = int(time.time())
        with mock.patch.object(bot, 'edit', wraps=bot.edit) as edit:
            for i in range(4):
                with path.open('a') as stream:
                    stream.write(self.claude_record(i, f'prompt {i}'))
                os.utime(path, (start + 5*i, start + 5*i))
                await bot.look_for_work()
            self.assertEqual(edit.await_count, 1)
            card = self.find(channel, 'Last activity')
            self.assertIn(f'<t:{start + 5}:R>', card['content'])
            bot.store.state['channels'][channel]['computer']['edited'] -= 61
            await bot.look_for_work()
            self.assertEqual(edit.await_count, 2)
            self.assertIn(f'<t:{start + 15}:R>', card['content'])

    async def test_large_tool_append_preserves_surrounding_messages(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        path.write_text(self.claude_record('start', 'ready'))
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.write(self.claude_record('p', 'before tool'))
            stream.write(self.claude_record('tool', [dict(type='tool_result', content='hidden' + 'x' * module.WINDOW)]))
            stream.write(self.claude_record('a', 'after tool', 'assistant'))
        await bot.look_for_work()
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        self.assertNotIn('hidden', words)
        self.assertEqual(words.count('before tool'), 1)
        self.assertEqual(words.count('after tool'), 1)
        self.assertLess(words.index('before tool'), words.index('after tool'))

    async def test_live_load_earlier_is_remembered_on_exit(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'claude', self.ONE)
        at = time.time()
        path.write_text(''.join(self.claude_record(i, f'prompt {i}.') for i in range(21)))
        await bot.look_for_work()
        self.tap(channel, 'Continued on your computer', 'Load earlier')
        await self.until(lambda: 'prompt 0.' in str(self.discord.texts(channel)))
        # Discord can show the box before the bot releases the paging lock.
        await self.until(lambda: not bot.catching[channel].locked())
        launch = next(item for item in conversation.launches(self.data / 'conversations') if item['conversation'] == self.ONE)
        self.launch(launch['pid'], launch['started'], int(time.time()), conversation=self.ONE)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id=str(i), role='user', text=f'prompt {i}.', at=at) for i in range(21)]))
        await self.poll_computer(bot)
        self.assertEqual(str(self.discord.texts(channel)).count('Continued on your computer'), 1)
        action = self.tap(channel, 'Check saved history', 'Load earlier')
        replies = await self.until(lambda: self.discord.followups.get('t' + action))
        self.assertEqual(replies[0]['content'], 'No new messages on this page.')
        words = '\n'.join(self.discord.texts(channel))
        for i in range(21):
            self.assertEqual(words.count(f'prompt {i}.'), 1)

    async def test_earlier_after_exit_skips_previous_live_page(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'claude', self.ONE)
        at = time.time()
        path.write_text(self.claude_record('pending', 'deferred', 'assistant', None) +
                        self.claude_record(0, 'prompt 0.'))
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.writelines(self.claude_record(i, f'prompt {i}.') for i in range(1, 21))
        await bot.look_for_work()
        launch = next(item for item in conversation.launches(self.data / 'conversations') if item['conversation'] == self.ONE)
        self.launch(launch['pid'], launch['started'], int(time.time()), conversation=self.ONE)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='pending', role='assistant', text='deferred', at=at),
            *[dict(id=str(i), role='user', text=f'prompt {i}.', at=at) for i in range(21)]]))
        await bot.look_for_work()
        self.assertFalse(self.find(channel, 'Continued on your computer'))
        self.tap(channel, 'Check saved history', 'Load earlier')
        await self.until(lambda: 'deferred' in str(self.discord.texts(channel)))
        words = '\n'.join(self.discord.texts(channel))
        for i in range(21):
            self.assertEqual(words.count(f'prompt {i}.'), 1)

    async def test_deferred_history_before_a_full_page_on_exit(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'claude', self.ONE)
        at = time.time()
        path.write_text(self.claude_record('pending', 'deferred', 'assistant', None) +
                        ''.join(self.claude_record(i, f'prompt {i}.') for i in range(20)))
        await bot.look_for_work()
        self.assertNotIn('deferred', str(self.discord.texts(channel)))
        launch = next(item for item in conversation.launches(self.data / 'conversations') if item['conversation'] == self.ONE)
        self.launch(launch['pid'], launch['started'], int(time.time()), conversation=self.ONE)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='pending', role='assistant', text='deferred', at=at),
            *[dict(id=str(i), role='user', text=f'prompt {i}.', at=at) for i in range(20)]]))
        await bot.look_for_work()
        self.assertFalse(self.find(channel, 'Continued on your computer'))
        self.tap(channel, 'Check saved history', 'Load earlier')
        await self.until(lambda: 'deferred' in str(self.discord.texts(channel)))
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('deferred'), 1)
        for i in range(20):
            self.assertEqual(words.count(f'prompt {i}.'), 1)

    async def test_saved_history_button_after_terminal_resumes(self):
        bot = await self.begin()
        channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
        lines = [self.claude_record(i, f'prompt {i}.') for i in range(21)]
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id=str(i), role='user', text=f'prompt {i}.',
                 at=module.datetime.datetime.fromisoformat(json.loads(line)['timestamp']).timestamp())
            for i, line in enumerate(lines)]))
        await bot.show_history(channel, 0, opening=True)
        terminal = self.known(self.ONE)
        self.addCleanup(terminal.release)
        path = self.data / 'history/claude/projects/-workspace' / f'{self.ONE}.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(lines) + self.claude_record(21, 'new prompt'))
        self.tap(channel, 'The last 20 messages', 'Load earlier')
        await self.until(lambda: 'prompt 0.' in str(self.discord.texts(channel)))
        words = '\n'.join(self.discord.texts(channel))
        for i in range(21):
            self.assertEqual(words.count(f'prompt {i}.'), 1)

    async def test_claude_reports_join_history_by_tool_id(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        pid, start = self.launch(conversation=self.ONE)
        root = self.data / 'conversations' / f'questions-{pid}-{start}'
        module.claude.prepare(root)
        hooks = json.loads((root / 'hooks/hooks.json').read_text())['hooks']

        def question(call):
            return dict(questions=[dict(question=f'Choose {call}? {SECRET}')])

        def report(call, event='PreToolUse'):
            spec = hooks[event][0]
            self.assertEqual(spec['matcher'], 'AskUserQuestion')
            hook = spec['hooks'][0]
            self.assertTrue(hook['async'])
            payload = dict(session_id=self.ONE, tool_name='AskUserQuestion', tool_use_id=call,
                           hook_event_name=event, tool_input=dict(question(call), answers={'choice': 'excluded'}))
            result = subprocess.run(['sh', '-c', hook['command']], text=True, capture_output=True, timeout=3,
                                    env=dict(os.environ, CLAUDE_PLUGIN_ROOT=str(root)), input=json.dumps(payload))
            self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))

        def history(call, answer=False):
            with path.open('a') as stream:
                if answer:
                    stream.write(self.claude_record('answer-' + call, [dict(type='tool_result', tool_use_id=call)]))
                else:
                    block = dict(type='tool_use', name='AskUserQuestion', id=call, input=question(call))
                    stream.write(self.claude_record(call, [block], 'assistant', 'tool_use'))

        report('first')
        file, = root.glob('*.json')
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertLessEqual(file.stat().st_size, module.claude.LIMIT)
        self.assertNotIn('excluded', file.read_text())
        await self.poll_computer(bot)
        self.assertIn('Choose first?', str(self.discord.texts(channel)))
        self.assertNotIn('Choose first?', (self.data / 'discord/state.json').read_text())
        self.rows(dict(id=self.ONE, name='Desk'))
        await self.end(bot, crash=True)
        bot = await self.begin()
        await self.until(lambda: bot.rows and channel in bot.catching and not bot.catching[channel].locked())
        await self.poll_computer(bot)
        report('first', 'PostToolUse')
        self.assertNotIn('Choose', file.read_text())
        history('first')
        history('first', True)
        history('second')
        await self.poll_computer(bot)
        report('second')
        await self.poll_computer(bot)
        history('second', True)
        history('third')
        history('third', True)
        await self.poll_computer(bot)
        await self.end(bot, crash=True)
        report('third')  # Late hook after a previously consumed history answer.
        bot = await self.begin()
        await self.until(lambda: bot.rows and channel in bot.catching and not bot.catching[channel].locked())
        report('fourth', 'PostToolUse')
        report('fourth')
        history('fourth')
        report('fifth')
        await self.poll_computer(bot)
        history('fifth')
        await self.poll_computer(bot)
        messages = str(self.discord.texts(channel))
        self.assertNotIn(SECRET, messages)
        for call in ('first', 'second', 'fifth'):
            self.assertEqual(messages.count(f'Choose {call}?'), 1)
        self.assertNotIn('Choose third?', messages)
        self.assertNotIn('Choose fourth?', messages)
        self.assertNotIn('Choose third?', ''.join(f.read_text() for f in root.glob('*.json')))
        module.claude.changes(self.data, lambda pid: None)  # A killed launcher cannot run its exit trap.
        self.assertFalse(root.exists())

    async def test_claude_question_survives_channel_removal(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)

        def ask(call):
            block = dict(type='tool_use', name='AskUserQuestion', id=call,
                         input=dict(questions=[dict(question='Ready?')]))
            return self.claude_record(call, [block], 'assistant', 'tool_use')

        path.write_text(ask('first'))
        await self.poll_computer(bot)
        self.assertEqual(str(self.discord.texts(channel)).count('Ready?'), 1)
        await bot.on_remove(mock.AsyncMock(), channel)
        await self.end(bot, crash=True)
        bot = await self.begin()
        channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
        await self.poll_computer(bot)
        self.assertNotIn('Ready?', str(self.discord.texts(channel)))
        with path.open('a') as stream:
            stream.write(self.claude_record('answer', [dict(type='tool_result', tool_use_id='first')]))
            stream.write(ask('second'))
        await self.poll_computer(bot)
        self.assertEqual(str(self.discord.texts(channel)).count('Ready?'), 1)

    async def test_terminal_reports_while_bot_is_stopped(self):
        bot = await self.begin()
        channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
        self.rows(dict(id=self.ONE, name='Desk'))
        await self.end(bot, crash=True)

        # The terminal and its hook start before the bot. There is no history yet.
        self.known(self.ONE).release()
        pid, start = self.launch()
        root = self.data / 'conversations' / f'questions-{pid}-{start}'
        module.claude.prepare(root)
        event = dict(session_id=self.ONE, tool_name='AskUserQuestion', hook_event_name='PreToolUse')
        module.claude.report(root, dict(event, tool_use_id='waiting',
                                        tool_input=dict(questions=[dict(question='Which OS?'), dict(question='Which CPU?')])))
        module.claude.report(root, dict(event, tool_use_id='done', tool_input=dict(questions=[dict(question='Too late?')])))
        module.claude.report(root, dict(event, tool_use_id='done', hook_event_name='PostToolUse'))
        bot = await self.begin()
        await self.until(lambda: self.find(channel, 'Which CPU?'))
        await self.poll_computer(bot)
        messages = str(self.discord.texts(channel))
        for question in ('Which OS?', 'Which CPU?'):
            self.assertEqual(messages.count(question), 1)
        self.assertNotIn('Too late?', messages)

    async def test_claude_question_after_resume_in_an_identified_terminal(self):
        bot = await self.begin()
        channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=self.ONE)
        self.known(self.ONE).release()
        pid, start = self.launch(conversation=self.TWO)
        root = self.data / 'conversations' / f'questions-{pid}-{start}'
        module.claude.prepare(root)
        event = dict(tool_name='AskUserQuestion', hook_event_name='PreToolUse', tool_use_id='waiting',
                     tool_input=dict(questions=[dict(question='Resume here?')]))
        module.claude.report(root, dict(event, session_id=self.TWO))
        await self.poll_computer(bot)
        self.assertFalse(self.find(channel, 'Resume here?'))
        # /resume changes the hook session ID without changing the launch note.
        module.claude.report(root, dict(event, session_id=self.ONE))
        await self.poll_computer(bot)
        await self.poll_computer(bot)
        self.assertEqual(str(self.discord.texts(channel)).count('Resume here?'), 1)

    async def test_hook_answer_during_discord_retry(self):
        bot = await self.begin()
        channel, _, _ = await self.computer_channel(bot, 'claude', self.ONE)
        pid, start = self.launch(conversation=self.ONE)
        root = self.data / 'conversations' / f'questions-{pid}-{start}'
        module.claude.prepare(root)
        event = dict(session_id=self.ONE, tool_name='AskUserQuestion', tool_use_id='waiting',
                     tool_input=dict(questions=[dict(question='Already answered?')]))
        module.claude.report(root, dict(event, hook_event_name='PreToolUse'))
        request, attempts = bot.rest.request, []

        async def interrupted(method, path, body=None, **options):
            if 'Already answered?' in str(body) and not attempts:
                attempts.append(body['nonce'])
                module.claude.report(root, dict(event, hook_event_name='PostToolUse'))
                raise ConnectionError('interrupted')
            return await request(method, path, body, **options)

        with mock.patch.object(bot.rest, 'request', interrupted):
            await self.poll_computer(bot)
        self.assertTrue(attempts)
        self.assertNotIn('Already answered?', str(self.discord.texts(channel)))
        self.assertNotIn('copies', bot.store.state['channels'][channel])

    async def test_question_completion_and_answer_during_outage(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'claude', self.ONE)
        ask = [dict(type='tool_use', name='AskUserQuestion', id='q', input=dict(questions=[dict(question='Ready?')]))]
        path.write_text(self.claude_record('ask', ask, 'assistant', None))
        await bot.look_for_work()
        self.assertNotIn('Ready?', str(self.discord.texts(channel)))
        with path.open('a') as stream:
            stream.write(self.claude_record('ask', ask, 'assistant', 'tool_use'))
        with mock.patch.object(bot, 'post', side_effect=ConnectionError('offline')):
            await bot.look_for_work()
        self.assertTrue(bot.store.state['channels'][channel]['copies'][0]['question'])
        with path.open('a') as stream:
            stream.write(self.claude_record('answer', [dict(type='tool_result', tool_use_id='q', content='yes')]))
            stream.write(self.claude_record('next', 'continued work', 'assistant'))
        bot.postponed.clear()
        await bot.look_for_work()
        self.assertNotIn('Ready?', str(self.discord.texts(channel)))
        self.assertIn('continued work', str(self.discord.texts(channel)))

    async def test_follow_claude_through_restart_and_takeover(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'claude', self.ONE)
        at = time.time()
        stamp = module.datetime.datetime.fromtimestamp(at, module.datetime.timezone.utc).isoformat()

        def line(key, role, content, **extra):
            return json.dumps(dict(dict(type=role, sessionId=self.ONE, uuid=key, timestamp=stamp,
                                        message=dict(role=role, content=content, stop_reason='end_turn')), **extra)) + '\n'

        path.write_text(line('p', 'user', 'desk prompt') + line('t', 'user', [dict(type='tool_result', content='hidden')]) +
                        line('z', 'assistant', 'hidden', sessionId=self.TWO) + line('s', 'assistant', 'hidden', isSidechain=True) +
                        line('m', 'user', 'hidden', isMeta=True) + line('bad', 'assistant', 'hidden', partial=True) +
                        line('u', 'assistant', '', message=dict(content='hidden', stop_reason=None)) +
                        line('a', 'assistant', [dict(type='text', text='desk reply ' + SECRET), dict(type='thinking', thinking='hidden')]) +
                        line('q', 'assistant', [dict(type='tool_use', name='AskUserQuestion', id='ask',
                                                     input=dict(questions=[dict(question='Which test? ' + SECRET)]))]))
        await bot.look_for_work()
        card = self.find(channel, 'Last activity')
        self.assertTrue(card['flags'] & module.SILENT)
        question = self.find(channel, 'Which test?')
        self.assertIn('Take over', question['content'])
        self.assertFalse(question['flags'] & module.SILENT)
        self.assertFalse(question['components'])
        boxes = [m for m in self.discord.messages[channel] if m.get('embeds')]
        self.assertTrue(all(m['flags'] & module.SILENT and m['embeds'][0]['color'] == module.GREY for m in boxes))
        self.assertNotIn('hidden', str(boxes))
        self.assertNotIn(SECRET, str(self.discord.messages[channel]))
        self.assertTrue(terminal.locked())
        self.assertFalse(self.lines('prompts'))
        self.rows(dict(id=self.ONE, name='Desk'))
        await self.end(bot, crash=True)
        bot = await self.begin()
        # Let the restart scan finish before simulating the next file update.
        await self.until(lambda: bot.rows and channel in bot.catching and not bot.catching[channel].locked())
        with path.open('a') as stream:
            stream.write(line('a2', 'assistant', 'after restart'))
        os.utime(path, (at + 4, at + 4))
        await bot.look_for_work()
        await self.until(lambda: 'after restart' in str(self.discord.texts(channel)))
        self.assertIn(f'<t:{int(at + 4)}:R>', card['content'])
        self.assertEqual(sum('Last activity' in t for t in self.discord.texts(channel)), 1)
        self.discord.write(channel, 'from the phone')
        await self.until(lambda: self.find(channel, 'is open on your computer'))
        self.assertFalse(self.lines('prompts'))

        def stop(pid, started):
            self.launch(pid, started, int(time.time()), conversation=self.ONE)
            terminal.release()
        bot.end_terminal = stop
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='p', role='user', text='desk prompt', at=at), dict(id='a', role='assistant', text='desk reply ' + SECRET, at=at),
            dict(id='a2', role='assistant', text='after restart', at=at), dict(id='a3', role='assistant', text='last words', at=at)]))
        self.tap(channel, 'is open on your computer', 'Take over')
        await self.until(lambda: 'Echo: from the phone' in self.discord.texts(channel))
        self.assertIn('session ended', card['content'])
        await self.quiet(bot, channel)
        await bot.release('claude', self.ONE)
        terminal.acquire('terminal', self.project, 'work')
        self.launch(conversation=self.ONE)
        stamp = module.datetime.datetime.now(module.datetime.timezone.utc).isoformat()
        with path.open('a') as stream:
            stream.write(line('result', 'user', [dict(type='tool_result', tool_use_id='ask', content='hidden')]))
            stream.write(line('new', 'user', 'back at the desk'))
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('desk prompt', 'desk reply', 'after restart', 'Which test?', 'last words', 'back at the desk'):
            self.assertEqual(words.count(phrase), 1, words)
        self.assertLess(words.index('desk prompt'), words.index('desk reply'))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')], ['from the phone'])

    def codex_item(self, kind, key, words, **extra):
        content = dict(type='text', text=words, text_elements=[]) if kind == 'UserMessage' else dict(type='Text', text=words)
        item = dict(type=kind, id=key, content=[content], **extra)
        return json.dumps(dict(timestamp=module.datetime.datetime.now(module.datetime.timezone.utc).isoformat(),
                               type='event_msg', payload=dict(type='item_completed', thread_id=self.TWO,
                                                              turn_id='turn', item=item))) + '\n'

    def codex_ask(self):
        args = json.dumps(dict(questions=[dict(title='Proceed?', options=['Mango', 'Plum'])]))
        return ''.join(json.dumps(dict(type='response_item', timestamp=module.datetime.datetime.now(
            module.datetime.timezone.utc).isoformat(), payload=payload)) + '\n' for payload in (
                dict(type='function_call', name='request_user_input_async', call_id='ask', arguments=args),
                dict(type='function_call_output', call_id='ask', output='{"accepted":true}')))

    async def test_new_launch_leaves_older_conversation_idle(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO, exact=False)
        await bot.forget(channel)
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'older work') + self.codex_ask())
        old = time.time() - 600
        os.utime(path, (old, old))
        item = dict(agent='codex', id=self.TWO, name='Older', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        await self.poll_computer(bot)
        self.assertIn('older work', str(self.discord.texts(channel)))
        self.assertFalse(self.find(channel, 'Open on your computer'))
        self.assertFalse(self.find(channel, 'Proceed?'))

    async def test_second_terminal_does_not_keep_first_status_open(self):
        bot = await self.begin()
        for agent, identity in (('claude', self.ONE), ('codex', self.TWO)):
            with self.subTest(agent=agent):
                channel, path, terminal = await self.computer_channel(bot, agent, identity)
                if agent == 'codex':
                    path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=identity))) + '\n' +
                                    self.codex_item('UserMessage', 'start', 'first terminal'))
                else:
                    path.write_text(self.claude_record('start', 'first terminal'))
                await self.poll_computer(bot)
                self.assertTrue(self.find(channel, 'Open on your computer'))
                first = next(item for item in conversation.launches(self.data / 'conversations')
                             if item['conversation'] == identity)
                later = int(path.stat().st_mtime) + 5
                self.launch(started=later, agent=agent)
                self.launch(first['pid'], first['started'], later + 1, agent=agent, conversation=identity)
                terminal.release()
                (self.home / 'messages.json').write_text(json.dumps([
                    dict(id='start', role='user', text='first terminal', at=time.time()),
                    dict(id='end', role='assistant', text='last reply', at=time.time())]))
                for _ in range(3):
                    await self.poll_computer(bot)
                self.assertFalse(self.find(channel, 'Open on your computer'))
                self.assertTrue(self.find(channel, 'session ended'))
                words = '\n'.join(self.discord.texts(channel))
                for phrase in ('first terminal', 'last reply'):
                    self.assertEqual(words.count(phrase), 1, words)

    async def test_codex_catch_up_compares_receipts_across_reads(self):
        bot = await self.begin()
        at = int(time.time()) - 30
        saved = self.home / 'messages.json'
        prompt = dict(id='1', role='user', text='begin work', at=at)
        saved.write_text(json.dumps([prompt]))
        item = dict(agent='codex', id=self.TWO, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        # A later read can generate different IDs for the same items.
        for i in (2, 3):
            saved.write_text(json.dumps([dict(prompt, id=str(i)),
                                         dict(id='answer', role='assistant', text='finished work', at=at)]))
            await bot.catch_up(channel)
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('begin work', 'finished work'):
            self.assertEqual(words.count(phrase), 1, words)

    async def test_codex_repeated_prompt_after_checkpoint_rolls_off_page(self):
        bot = await self.begin()
        at = int(time.time()) - 100
        saved = self.home / 'messages.json'
        rows = [dict(id=str(i), role='user' if i % 2 == 0 else 'assistant',
                     text=f'old message {i}.', at=at + i // 2) for i in range(20)]
        rows[0]['text'] = 'keep going'
        saved.write_text(json.dumps(rows))
        item = dict(agent='codex', id=self.TWO, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        # Terminal exit before the next poll leaves only saved history.
        rows.extend([dict(rows[0], at=at + 50), dict(rows[1], text='all done', at=at + 50)])
        for read in (1, 2):
            saved.write_text(json.dumps([dict(row, id=f'{read}-{i}') for i, row in enumerate(rows)]))
            await bot.catch_up(channel)
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('keep going'), 2, words)
        self.assertEqual(words.count('all done'), 1, words)
        self.assertEqual(words.count('old message'), 19, words)
        self.assertLess(words.rindex('keep going'), words.index('all done'))

    async def test_codex_repeated_prompt_after_live_receipt_rolls_off_page(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO)
        at = time.time()
        rows = [dict(id=f'saved-{i}', role='user' if i % 2 == 0 else 'assistant',
                     text=f'old message {i}.', at=at) for i in range(20)]
        rows[0]['text'] = 'keep going'
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        ''.join(self.codex_item('UserMessage' if row['role'] == 'user' else 'AgentMessage',
                                                str(i), row['text']) for i, row in enumerate(rows)))
        await self.poll_computer(bot)
        self.assertEqual(str(self.discord.texts(channel)).count('old message'), 19)
        # A final turn before the next poll pushes the first turn off the saved page.
        rows.extend([dict(rows[0], id='repeat', at=at + 1), dict(rows[1], id='end', text='all done', at=at + 1)])
        (self.home / 'messages.json').write_text(json.dumps(rows))
        launch, = conversation.launches(self.data / 'conversations')
        self.launch(launch['pid'], launch['started'], int(time.time()), agent='codex', conversation=self.TWO)
        terminal.release()
        await self.poll_computer(bot)
        await bot.catch_up(channel)
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('keep going'), 2, words)
        self.assertEqual(words.count('all done'), 1, words)
        self.assertEqual(words.count('old message'), 19, words)
        self.assertLess(words.rindex('keep going'), words.index('all done'))
        action = self.tap(channel, 'Continued on your computer', 'Load earlier')
        replies = await self.until(lambda: self.discord.followups.get('t' + action))
        self.assertEqual(replies[0]['content'], 'No new messages on this page.')

    async def test_codex_channel_from_an_earlier_version(self):
        # Version 2.5.0 kept only the time of the last message, no receipts.
        bot = await self.begin()
        now = int(time.time())
        saved = self.home / 'messages.json'
        old = [dict(id=str(i), role='user', text=f'old message {i}.', at=now - 1000 + i) for i in range(3)]
        saved.write_text(json.dumps(old))
        item = dict(agent='codex', id=self.TWO, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        record = bot.store.state['channels'][channel]
        for name in ('checkpoint', 'mirrored', 'tail'):
            record.pop(name, None)
        record['shown'] = now - 500
        saved.write_text(json.dumps([*old, dict(id='9', role='assistant', text='new message', at=now - 100)]))
        await bot.catch_up(channel)
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('old message 0.', 'old message 1.', 'old message 2.', 'new message'):
            self.assertEqual(words.count(phrase), 1, words)

    async def test_legacy_codex_channel_after_live_delivery(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO)
        record = bot.store.state['channels'][channel]
        record.pop('checkpoint', None)
        at = int(time.time())
        record['shown'] = at - 500
        old = dict(id='old', role='user', text='legacy prompt', at=at - 1000)
        await bot.show_messages(channel, [old])
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'new', 'new prompt'))
        await self.poll_computer(bot)
        self.assertIn('new prompt', str(self.discord.texts(channel)))
        launch, = conversation.launches(self.data / 'conversations')
        self.launch(launch['pid'], launch['started'], int(time.time()), agent='codex', conversation=self.TWO)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            old, dict(id='generated', role='user', text='new prompt', at=at),
            dict(id='done', role='assistant', text='last reply', at=at)]))
        await self.poll_computer(bot)
        await bot.catch_up(channel)
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('legacy prompt', 'new prompt', 'last reply'):
            self.assertEqual(words.count(phrase), 1, words)

    async def test_revive_claude_with_deferred_message(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'claude', self.ONE)
        await bot.forget(channel)
        at = time.time()
        path.write_text(self.claude_record('start', 'begin work') +
                        self.claude_record('note', 'checking files', 'assistant', None))
        item = dict(agent='claude', id=self.ONE, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        self.assertTrue(self.find(channel, 'Open on your computer'))
        self.assertNotIn('checking files', str(self.discord.texts(channel)))
        launch, = conversation.launches(self.data / 'conversations')
        self.launch(launch['pid'], launch['started'], int(time.time()), conversation=self.ONE)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='start', role='user', text='begin work', at=at),
            dict(id='note', role='assistant', text='checking files', at=at),
            dict(id='done', role='assistant', text='finished work', at=time.time())]))
        await self.poll_computer(bot)
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('begin work', 'checking files', 'finished work'):
            self.assertEqual(words.count(phrase), 1, words)

    async def test_saved_codex_paging_with_generated_ids(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO)
        at = time.time()
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        ''.join(self.codex_item('UserMessage', str(i), f'prompt {i}.') for i in range(21)))
        await self.poll_computer(bot)
        launch, = conversation.launches(self.data / 'conversations')
        self.launch(launch['pid'], launch['started'], int(time.time()), agent='codex', conversation=self.TWO)
        terminal.release()
        saved = self.home / 'messages.json'
        rows = [dict(id=f'first-{i}', role='user', text=f'prompt {i}.', at=at) for i in range(21)]
        saved.write_text(json.dumps(rows))
        await self.poll_computer(bot)
        button, = self.discord.buttons(self.find(channel, 'Check saved history'))
        self.assertLessEqual(len(button['custom_id']), 100)
        # The same prompt in a later turn must not move the boundary.
        rows.append(dict(rows[1], at=at + 10))
        saved.write_text(json.dumps([dict(row, id=f'second-{i}') for i, row in enumerate(rows)]))
        action = self.tap(channel, 'Check saved history', 'Load earlier')
        replies = await self.until(lambda: self.discord.followups.get('t' + action))
        self.assertEqual(replies[0]['content'], '✅ Loaded.')
        words = '\n'.join(self.discord.texts(channel))
        for i in range(21):
            self.assertEqual(words.count(f'prompt {i}.'), 1, words)

    async def test_revive_codex_exit_during_opening_turn(self):
        await self.opening_turn(exact=True)

    async def test_new_codex_exit_during_opening_turn(self):
        await self.opening_turn(exact=False)

    async def test_new_codex_takeover_during_opening_turn(self):
        await self.opening_turn(exact=False, takeover=True)

    async def opening_turn(self, exact, takeover=False):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO, exact)
        await bot.forget(channel)
        at = int(time.time()) - 30
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'begin work') +
                        self.codex_item('AgentMessage', 'note', 'checking files', phase='commentary'))
        item = dict(agent='codex', id=self.TWO, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        self.assertTrue(self.find(channel, 'Open on your computer'))
        with path.open('a') as stream:
            stream.write(self.codex_item('AgentMessage', 'done', 'finished work', phase='final_answer'))
        launch, = conversation.launches(self.data / 'conversations')

        def close(pid, started):
            self.launch(pid, started, int(time.time()), agent='codex', conversation=launch['conversation'])
            if exact:
                terminal.release()

        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='1', role='user', text='begin work', at=at),
            dict(id='2', role='assistant', text='checking files', at=at),
            dict(id='3', role='assistant', text='finished work', at=at)]))
        if takeover:
            self.rows(dict(item, updated=time.time() + 16))
            bot.end_terminal = close
            self.discord.write(channel, 'from the phone')
            await self.until(lambda: self.find(channel, 'may be open on your computer'))
            self.tap(channel, 'may be open', 'Take over')
            await self.until(lambda: self.lines('prompts'))
        else:
            close(launch['pid'], launch['started'])
        for _ in range(3):
            await self.poll_computer(bot)
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('begin work', 'checking files', 'finished work', 'Computer session ended'):
            self.assertEqual(words.count(phrase), 1, words)

    async def test_revive_live_history_after_outage(self):
        await self.opening_outage(exact=True)

    async def test_new_live_history_after_outage(self):
        await self.opening_outage(exact=False)

    async def opening_outage(self, exact):
        bot = await self.begin()
        for agent, identity in (('claude', self.ONE), ('codex', self.TWO)):
            with self.subTest(agent=agent):
                channel, path, _ = await self.computer_channel(bot, agent, identity, exact)
                await bot.forget(channel)
                if agent == 'codex':
                    path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=identity))) + '\n' +
                                    self.codex_item('UserMessage', 'start', 'begin work') +
                                    self.codex_item('AgentMessage', 'done', 'finished work', phase='final_answer'))
                else:
                    path.write_text(self.claude_record('start', 'begin work') +
                                    self.claude_record('done', 'finished work', 'assistant'))
                original = bot.post

                async def offline(*args, **kwargs):
                    if kwargs.get('embeds'):
                        raise ConnectionError('offline')
                    return await original(*args, **kwargs)

                item = dict(agent=agent, id=identity, name='Desk', titled=True)
                with mock.patch.object(bot, 'post', offline), self.assertRaises(ConnectionError):
                    await bot.revive(item, str(self.project), 'work')
                channel = next(key for key, record in bot.store.state['channels'].items() if record['id'] == identity)
                await self.end(bot, crash=True)
                bot = await self.begin()
                for _ in range(3):
                    await self.poll_computer(bot)
                words = '\n'.join(self.discord.texts(channel))
                for phrase in ('The last 2 messages', 'begin work', 'finished work', 'Open on your computer'):
                    self.assertEqual(words.count(phrase), 1, words)

    async def test_revive_codex_open_question(self):
        await self.opening_question(exact=True)

    async def test_new_codex_open_question(self):
        await self.opening_question(exact=False)

    async def opening_question(self, exact):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO, exact)
        await bot.forget(channel)
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'begin work') +
                        self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?') +
                        self.codex_item('AgentMessage', 'note', 'Continuing meanwhile', phase='commentary'))
        item = dict(agent='codex', id=self.TWO, name='Desk', titled=True)
        channel = await bot.revive(item, str(self.project), 'work')
        await self.poll_computer(bot)
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertFalse(self.find(channel, 'Proceed?')['flags'] & module.SILENT)
        self.assertLess(words.index('begin work'), words.index('Proceed?'))
        self.assertLess(words.index('Proceed?'), words.index('Continuing meanwhile'))

    async def test_codex_question_before_window_with_commentary(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO)
        tool = json.dumps(dict(type='response_item', timestamp='2026-12-26T08:26:06Z',
                               payload=dict(type='function_call_output', call_id='tool',
                                            output='hidden' + 'x' * 1024**2))) + '\n'
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'begin work') +
                        self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?') +
                        tool * 5 + self.codex_item('AgentMessage', 'note', 'Continuing meanwhile', phase='commentary'))
        await self.poll_computer(bot)
        with mock.patch.object(module, 'native_line', side_effect=AssertionError('unchanged history was read')):
            await self.poll_computer(bot)
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertFalse(self.find(channel, 'Proceed?')['flags'] & module.SILENT)
        self.assertLess(words.index('Proceed?'), words.index('Continuing meanwhile'))
        self.assertNotIn('hidden', words)

    async def test_codex_question_precedes_commentary(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO)
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'begin work') +
                        self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?') +
                        self.codex_item('AgentMessage', 'note', 'Continuing meanwhile', phase='commentary'))
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertLess(words.index('begin work'), words.index('Proceed?'))
        self.assertLess(words.index('Proceed?'), words.index('Continuing meanwhile'))

    async def test_codex_earlier_skips_notified_question(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO)
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'start', 'begin work') +
                        self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?') +
                        ''.join(self.codex_item('AgentMessage', str(i), f'note {i}.', phase='commentary')
                                for i in range(20)))
        await bot.look_for_work()
        self.tap(channel, 'Continued on your computer', 'Load earlier')
        await self.until(lambda: 'begin work' in str(self.discord.texts(channel)))
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertLess(words.index('Proceed?'), words.index('note 0.'))

    async def test_codex_answer_after_lost_alert_receipt(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO)
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?'))
        original = bot.post

        async def lose_receipt(*args, **options):
            message = await original(*args, **options)
            if 'Proceed?' in message['content']:
                raise ConnectionError('lost receipt')
            return message

        with mock.patch.object(bot, 'post', lose_receipt):
            await bot.look_for_work()
        self.assertIn(channel, bot.postponed)
        self.discord.nonces.clear()
        with path.open('a') as stream:
            stream.write(self.codex_item('UserMessage', 'answer', 'yes'))
        bot.postponed.clear()
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertEqual(words.count('yes'), 1)

    async def test_codex_answer_during_question_outage(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO)
        at = time.time()
        path.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                        self.codex_item('UserMessage', 'u', 'start work'))
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.write(self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?'))
        with mock.patch.object(bot, 'post', side_effect=ConnectionError('offline')):
            await bot.look_for_work()
        with path.open('a') as stream:
            stream.write(self.codex_item('UserMessage', 'answer', 'Mango'))
        bot.postponed.clear()
        await bot.look_for_work()
        launch = next(item for item in conversation.launches(self.data / 'conversations') if item['conversation'] == self.TWO)
        self.launch(launch['pid'], launch['started'], int(time.time()), agent='codex', conversation=self.TWO)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='u', role='user', text='start work', at=at),
            dict(id='ask', role='assistant', text='Proceed?', at=at),
            dict(id='answer', role='user', text='Mango', at=at)]))
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        for phrase in ('start work', 'Proceed?', 'Mango'):
            self.assertEqual(words.count(phrase), 1)
        self.assertLess(words.index('Proceed?'), words.index('Mango'))
        self.assertNotIn('Your assistant is waiting', words)

    async def test_codex_question_ends_with_user_message_or_turn(self):
        bot = await self.begin()
        channel, path, _ = await self.computer_channel(bot, 'codex', self.TWO)
        header = json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n'
        path.write_text(header + self.codex_ask())
        await bot.look_for_work()
        with path.open('a') as stream:
            stream.write(self.codex_item('AgentMessage', 'ask', 'Proceed?'))
        await bot.look_for_work()
        self.assertEqual(str(self.discord.texts(channel)).count('Proceed?'), 1)
        for answer in (self.codex_item('UserMessage', 'answer', 'Mango'),
                       json.dumps(dict(type='event_msg', timestamp='2026-12-26T08:26:06Z',
                                       payload=dict(type='task_complete'))) + '\n'):
            path.write_text(header + self.codex_ask() + answer)
            self.assertFalse(module.terminal_page(self.data, 'codex', self.TWO)['questions'])

    async def test_follow_codex_shared_turn_time_outage_and_earlier(self):
        bot = await self.begin()
        channel, path, terminal = await self.computer_channel(bot, 'codex', self.TWO)
        at = time.time()
        stamp = module.datetime.datetime.fromtimestamp(at, module.datetime.timezone.utc).isoformat()

        def line(kind, **payload):
            return json.dumps(dict(timestamp=stamp, type=kind, payload=payload)) + '\n'
        path.write_text(line('session_meta', id=self.ONE) + self.codex_item('UserMessage', 'u', 'hidden'))
        await bot.look_for_work()
        self.assertNotIn('hidden', str(self.discord.texts(channel)))
        path.write_text(line('session_meta', id=self.TWO) + line('event_msg', type='agent_message_delta', message='hidden') +
                        self.codex_item('AgentMessage', 'bad', 'hidden', isPartial=True) +
                        self.codex_item('AgentMessage', 'bad2', 'hidden').replace(self.TWO, self.ONE) +
                        line('response_item', type='message', role='user', content=[dict(type='input_text', text='hidden')]) +
                        ''.join(self.codex_item('UserMessage', str(i), f'prompt {i}.') for i in range(25)) +
                        self.codex_item('AgentMessage', 'note', 'checking', phase='commentary') +
                        self.codex_item('CommandExecution', 'cmd', 'hidden') +
                        self.codex_item('Reasoning', 'reason', 'hidden') +
                        line('response_item', type='function_call_output', output='hidden') +
                        self.codex_item('AgentMessage', 'final', 'answer', phase='final_answer')[:-1])
        await bot.look_for_work()
        self.assertNotIn('answer', str(self.discord.texts(channel)))
        self.assertNotIn('prompt 4.', str(self.discord.texts(channel)))
        earlier = self.discord.buttons(self.find(channel, 'last 20 messages'))[0]['custom_id']
        reads = lambda: [item for item in self.lines('history') if item['op'] == 'messages']  # The menu lists on its own.
        before = reads()
        with mock.patch.object(module, 'native_line', side_effect=AssertionError('unchanged history was read')):
            await bot.look_for_work()
        self.assertEqual(reads(), before)
        with path.open('a') as stream:
            stream.write('\n' + self.codex_ask() + self.codex_item('AgentMessage', 'ask', 'Proceed?'))
        original = bot.post
        async def lost(*args, **kwargs):
            message = await original(*args, **kwargs)
            if 'Proceed?' in message['content']:
                raise ConnectionError('reply lost')
            return message
        with mock.patch.object(bot, 'post', lost):
            await bot.look_for_work()
        self.assertIn(channel, bot.postponed)
        await self.end(bot, crash=True)
        bot = await self.begin()
        await self.poll_computer(bot)
        card = self.find(channel, 'Proceed?')
        self.assertFalse(card['flags'] & module.SILENT)
        for word in ('Mango', 'Plum', 'Take over'):
            self.assertIn(word, card['content'])
        live = '\n'.join(self.discord.texts(channel))
        self.assertNotIn('hidden', live)
        self.assertLess(live.index('prompt 24.'), live.index('checking'))
        self.assertLess(live.index('checking'), live.index('answer'))
        self.assertEqual(live.count('answer'), 1)
        self.discord.press(channel, earlier)
        await self.until(lambda: 'prompt 0.' in str(self.discord.texts(channel)))
        # The button holds the channel until its reply is out, and a check skips a busy channel.
        await self.until(lambda: not any(lock.locked() for lock in bot.catching.values()))
        # The post can be visible while Load earlier still holds the lock.
        await self.until(lambda: not bot.catching[channel].locked())
        launch = next(item for item in conversation.launches(self.data / 'conversations') if item['conversation'] == self.TWO)
        self.launch(launch['pid'], launch['started'], int(time.time()), agent='codex', conversation=self.TWO)
        terminal.release()
        (self.home / 'messages.json').write_text(json.dumps([
            dict(id='generated', role='user', text='prompt 24.', at=at),
            dict(id='note', role='assistant', text='checking', at=at),
            dict(id='ask', role='assistant', text='Proceed?', at=at),
            dict(id='one', role='assistant', text='answer', at=at),
            dict(id='two', role='assistant', text='answer', at=at)]))
        await bot.look_for_work()
        words = '\n'.join(self.discord.texts(channel))
        self.assertNotIn('hidden', words)
        self.assertEqual(words.count('answer'), 2, words)
        self.assertEqual(words.count('Proceed?'), 1)
        self.assertEqual(words.count('checking'), 1)
        for i in range(25):
            self.assertEqual(words.count(f'prompt {i}.'), 1, words)

    async def test_live_channels_are_independent_and_scoped(self):
        bot = await self.begin()
        slow, huge, _ = await self.computer_channel(bot, 'claude', self.ONE)
        fast, small, _ = await self.computer_channel(bot, 'codex', self.TWO)
        stamp = module.datetime.datetime.now(module.datetime.timezone.utc).isoformat()
        huge.write_text('x' * (module.WINDOW * 2) + '\n' + json.dumps(dict(type='user', uuid='q', sessionId=self.ONE,
                         timestamp=stamp, message=dict(content='large history'))) + '\n')
        small.write_text(json.dumps(dict(type='session_meta', payload=dict(id=self.TWO))) + '\n' +
                         self.codex_item('UserMessage', 'p', 'small history'))
        projects = bot.config.pop('projects')
        with mock.patch.object(module, 'terminal_page') as read:
            await bot.look_for_work()
            read.assert_not_called()
        bot.config['projects'] = projects
        gate = asyncio.Event()
        original = bot.post
        async def wait(channel, *args, **kwargs):
            if channel == slow:
                await gate.wait()
            return await original(channel, *args, **kwargs)
        with mock.patch.object(bot, 'post', wait):
            self.discord.limits['POST /channels/' + fast + '/messages'] = [.05]
            await bot.look_for_work(background=True)
            await self.until(lambda: 'small history' in str(self.discord.texts(fast)))
            gate.set()
            await self.until(lambda: 'large history' in str(self.discord.texts(slow)))
        await bot.forget(slow)
        with mock.patch.object(module, 'terminal_page', wraps=module.terminal_page) as read:
            await bot.look_for_work()
            self.assertFalse(any(call.args[2] == self.ONE for call in read.call_args_list))

    async def test_closing_a_terminal_shows_its_work(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        identity, now = bot.store.state['channels'][channel]['id'], int(time.time())
        self.assertTrue(await bot.release('claude', identity))
        terminal = self.launch(started=now, conversation=identity)
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='user', text='typed at the desk', at=now + 1)]))
        bot.store.state['channels'][channel]['shown'] = now
        await self.poll_computer(bot)  # Still open: nothing yet.
        self.assertFalse(self.find(channel, 'Continued on your computer'))
        self.launch(*terminal, ended=now + 2, conversation=identity)
        second = self.known(identity)  # Another terminal has it open as well.
        await self.poll_computer(bot)
        self.assertFalse(self.find(channel, 'Continued on your computer'))
        second.release()
        await self.poll_computer(bot)
        await self.poll_computer(bot)
        texts = '\n'.join(self.discord.texts(channel))
        self.assertEqual([texts.count('typed at the desk'), texts.count('Continued on your computer')], [1, 1])

    async def test_an_open_terminal_finishes_first(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        record, now = bot.store.state['channels'][channel], time.time()
        self.assertTrue(await bot.release('claude', record['id']))
        self.assertGreater(record['own'], now)  # Writing at the end is not work on the computer.
        record.update(shown=now - 60, own=now - 60)
        # All messages of a Codex turn carry its start time, so half a turn must not be shown.
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='user', text='typed at the desk', at=now - 30)]))
        self.rows(dict(id=record['id'], name='Shared', updated=now))
        for conversation in (record['id'], None):  # Surely and possibly open.
            terminal = self.launch(started=int(now) - 40, conversation=conversation)
            await bot.refresh()
            await self.until(lambda: not bot.jobs)
            self.assertFalse(self.find(channel, 'Continued on your computer'))
        self.launch(*terminal, ended=int(now) + 1)
        await bot.refresh()
        await self.until(lambda: self.find(channel, 'Continued on your computer'))

    async def test_a_deleted_conversation_holds_up_nothing(self):
        bot = await self.begin()
        channels, now = [await self.talk(bot, 'one'), await self.talk(bot, 'two')], int(time.time())
        for channel in channels:
            await self.quiet(bot, channel)
        # Finish both phone turns' menu refreshes before simulating the deletion.
        await self.until(lambda: not bot.jobs)
        for number, channel in enumerate(channels):
            identity = bot.store.state['channels'][channel]['id']
            self.assertTrue(await bot.release('claude', identity))
            bot.store.state['channels'][channel]['shown'] = now
            self.launch(4000001 + number, now, now + 2, conversation=identity)
        (self.home / 'messages.json').write_text(json.dumps([dict(id='1', role='user', text='typed at the desk', at=now + 1)]))
        gone = bot.store.state['channels'][channels[0]]['id']
        (self.home / f'gone-{gone}').touch()
        await bot.refresh()  # Its background checks can win the channel locks.
        for _ in range(3):
            await self.poll_computer(bot)
        self.assertTrue(self.find(channels[1], 'Continued on your computer'))
        tries = [item for item in self.lines('history') if item['op'] == 'messages' and item['id'] == gone]
        self.assertEqual(len(tries), 1)  # Not every few seconds.
        delay, again = bot.postponed[channels[0]]
        bot.postponed[channels[0]] = delay, 0
        await self.poll_computer(bot)
        self.assertEqual(bot.postponed[channels[0]][0], 2 * delay)

    async def test_recovered_work_appears_once(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        record, now = bot.store.state['channels'][channel], time.time()
        self.assertTrue(await bot.release('claude', record['id']))
        phone = [dict(id='1', role='user', text='from the phone', at=now + 1), dict(id='2', role='assistant', text='for the phone', at=now + 2)]
        desk = [dict(id='3', role='user', text='typed at the desk', at=now + 8), dict(id='4', role='assistant', text='for the desk', at=now + 9)]
        for messages, ended in ((phone, None), (phone + desk, int(now) + 10)):
            record['shown'] = now
            self.discord.messages[channel].clear()
            (self.home / 'messages.json').write_text(json.dumps(messages))
            if ended:
                self.launch(4000001, int(now) + 7, ended, conversation=record['id'])
            await bot.catch_up(channel, since=now + 1, title='**Saved before the restart:**')
            self.rows(dict(id=record['id'], name='Shared', updated=now + 20))
            await self.poll_computer(bot)
            await bot.refresh()
            await self.until(lambda: not bot.jobs)
            texts = '\n'.join(self.discord.texts(channel))
            self.assertEqual([texts.count(words) for words in ('from the phone', 'for the phone', 'typed at the desk')], [0, 1, int(bool(ended))])

    async def test_an_interrupted_catch_up_continues(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await bot.talks[channel].close()
        record, now = bot.store.state['channels'][channel], time.time()
        record['shown'] = now
        (self.home / 'messages.json').write_text(json.dumps([dict(id=str(i), role='user', text=f'desk {i}. ' + 'x' * 1100, at=now + i) for i in range(1, 7)]))
        original, posts = bot.post, []

        async def cut(*values, **options):
            posts.append(values)
            if len(posts) == 3:  # The title and the first box arrived.
                raise ConnectionError('gone')
            return await original(*values, **options)

        bot.post = cut
        with self.assertRaises(ConnectionError):
            await bot.catch_up(channel)
        bot.post = original
        await bot.catch_up(channel)
        texts = '\n'.join(self.discord.texts(channel))
        self.assertEqual([texts.count(f'desk {i}.') for i in range(1, 7)], [1] * 6)

    async def test_messages_from_the_computer_appear_once(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        record = bot.store.state['channels'][channel]
        record['shown'] = 1
        self.discord.write(channel, 'one more')
        await self.until(lambda: 'Echo: one more' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.assertGreater(record['shown'], time.time() - 5)  # What was said here is not from the computer.
        await bot.talks[channel].close()
        now = time.time()
        (self.home / 'messages.json').write_text(json.dumps([dict(id=str(i), role='user', text=f'desk {i}.', at=now + i) for i in range(1, 30)]))
        await asyncio.gather(bot.catch_up(channel), bot.catch_up(channel))
        texts = '\n'.join(self.discord.texts(channel))
        self.assertEqual([texts.count(f'desk {i}.') for i in (9, 10, 29)], [0, 1, 1])
        self.assertEqual(texts.count('Continued on your computer'), 1)
        self.assertIn('(the last 20 messages)', texts)
        self.assertEqual(self.discord.buttons(self.find(channel, 'Continued on your computer'))[0]['label'], 'Load earlier')

    async def test_unknown_terminals_make_a_match_uncertain(self):
        now = time.time()
        started = mock.patch.object(conversation, 'boot_time', return_value=int(now - 10000))  # A restart would end the terminals.
        started.start()
        self.addCleanup(started.stop)
        self.launch(4000001, int(now - 900), None, self.home / 'other')  # Killed hard: no end.
        self.launch(4000002, int(now - 800), int(now - 100))
        self.rows(dict(id=self.ONE, name='Whose Is It', created=now - 500), dict(id=self.TWO, name='Before Both', created=now - 5000))
        self.known(self.TWO).release()
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual([item['name'] for item in bot.rows], ['Before Both'])

    async def test_one_side_at_a_time(self):
        self.rows(dict(id=self.ONE, name='Shared'))
        terminal = self.known(self.ONE)
        bot = await self.begin()
        ended = []
        first, second = self.launch(started=int(time.time()) - 5, conversation=self.ONE), self.launch(conversation=self.ONE)

        def end(pid, started):  # Two terminals share the conversation.
            ended.append((pid, started))
            self.launch(pid, started, int(time.time()), conversation=self.ONE)
            if len(ended) == 2:
                terminal.release()

        bot.end_terminal = end
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'from the phone')
        card = await self.until(lambda: next((m for m in self.discord.messages[channel] if 'open on your computer' in m['content']), None))
        self.assertEqual(self.lines('prompts'), [])
        self.discord.press(channel, self.discord.buttons(card)[0]['custom_id'])
        await self.until(lambda: 'Echo: from the phone' in self.discord.texts(channel))
        self.assertEqual(sorted(ended), sorted([first, second]))
        self.assertEqual(len(self.lines('prompts')), 1)
        await self.quiet(bot, channel)
        # An idle conversation goes back to the terminal at once, a working one does not.
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        self.assertFalse(await bot.release('claude', self.ONE))
        with self.assertRaises(Busy):
            self.known(self.ONE)
        self.discord.press(channel, 'stop:' + channel)
        await self.quiet(bot, channel)
        self.assertTrue(await bot.release('claude', self.ONE))
        self.known(self.ONE).release()
        # One that only waits for an answer goes back as well.
        self.discord.write(channel, 'ask a question')
        await self.until(lambda: bot.open_question(channel))
        self.assertTrue(await bot.release('claude', self.ONE))
        self.known(self.ONE).release()
        await self.until(lambda: not bot.cards)

    async def test_workflow_cards(self):
        subprocess.run('git init -q . && git remote add origin git@github.com:owner/demo.app.git', shell=True, cwd=self.project, check=True)
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.command(channel, 'workflow', issue=42)
        identity = await self.until(lambda: next(iter(bot.store.state['workflows']), None))
        self.assertEqual(self.lines('workflow-commands')[0][:3], ['workflows', 'issue', '42'])
        item = dict(id=identity, shortId=identity[:8], task='issue-42', state='running', running=True, worker='implementer', elapsedSeconds=65, pr=7, lastCheck='pass')
        (self.home / 'workflows.json').write_text(json.dumps([item]))
        await bot.poll_workflows()
        board = bot.store.state['board']
        self.assertEqual((self.discord.channels[board]['name'], self.discord.channels[board]['parent_id']), ('🔒-workflows', bot.store.state['category']))
        card = next(m for m in self.discord.messages[board] if m.get('embeds') and m['embeds'][0].get('title'))
        self.assertIn('Issue #42', card['embeds'][0]['title'])
        self.assertIn('Writing the change', card['embeds'][0]['description'])
        self.assertRegex(json.dumps(card['embeds']), r'"Started", "value": "<t:\d+:R>"')  # Discord counts it up.
        edits = len(self.discord.requests)
        (self.home / 'workflows.json').write_text(json.dumps([dict(item, elapsedSeconds=130)]))
        await bot.poll_workflows()
        self.assertFalse(any(method == 'PATCH' for method, _, _ in self.discord.requests[edits:]))
        self.assertIn('[#7](https://github.com/owner/demo.app/pull/7)', json.dumps(card['embeds']))
        self.discord.press(board, 'flow:pause:' + identity)
        await self.until(lambda: any(c[1] == 'pause' for c in self.lines('workflow-commands')))
        (self.home / 'workflows.json').write_text(json.dumps([dict(item, state='interrupted', running=False, nextCommand=f'cx workflows recover {identity} --reconciled')]))
        await bot.poll_workflows()
        await bot.poll_workflows()
        self.assertEqual(sum(f'cx workflows recover {identity} --reconciled' in t for t in self.discord.texts(channel)), 1)
        self.assertIn('CX checks that the earlier worker has stopped before continuing', card['embeds'][0]['description'])
        self.assertIn('before giving up its turn', module.workflow_words(dict(item, nextCommand=f'cx workflows recover {identity} --reconciled --abandon-native')))
        self.assertEqual(card['components'], [])
        (self.home / 'workflows.json').write_text(json.dumps([dict(item, state='completed', running=False, issueReport=dict(mergeSha='abcdef1234', rounds=2))]))
        await bot.poll_workflows()
        await bot.poll_workflows()
        self.assertIn('Merged as `abcdef1`', card['embeds'][0]['description'])
        self.assertEqual(card['components'], [])
        # The conversation that asked for it gets one message, and the card stays quiet.
        self.assertEqual(sum('Finished' in t for t in self.discord.texts(channel)), 1)
        self.assertEqual(sum('Finished' in t for t in self.discord.texts(board)), 0)
        receipt = bot.store.root/('deleted-workflow-'+identity)
        receipt.touch(mode=0o600)
        self.discord.failures[f'DELETE /channels/{board}/messages/{card["id"]}'] = [503]
        await bot.refresh()
        self.assertTrue(receipt.exists())
        await bot.removed_items()
        self.assertFalse(receipt.exists())
        self.assertNotIn(identity, bot.store.state['workflows'])
        self.assertNotIn(card, self.discord.messages[board])
        self.assertIn(channel, self.discord.channels)

    async def test_the_supervisor_starts_although_a_card_fails(self):
        bot, calls = await self.begin(), []

        async def fail():
            raise module.DiscordError(403, 50001, 'Missing Access')
        with mock.patch.object(module.supervisor, 'ensure', lambda *_: calls.append(1)), mock.patch.object(bot, 'poll_workflows', fail):
            loop = asyncio.ensure_future(bot.workflow_loop())
            await self.until(lambda: calls)
            loop.cancel()

    async def test_every_question_of_a_workflow_can_be_answered(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        self.discord.command(channel, 'workflow', issue=42)
        identity = await self.until(lambda: next(iter(bot.store.state['workflows']), None))
        base = dict(id=identity, shortId=identity[:8], task='issue-42', state='ready', running=True, worker='coordinator', elapsedSeconds=65, pr=None)
        long = 'Should it keep *old* files? ' + 'There are many of them. ' * 30 + 'And the end?'

        def blocked(revision, words, answerable=True):
            return dict(base, state='blocked', running=False, question=dict(id=str(revision), revision=revision, text=words, answerable=answerable),
                        issueReport=dict(decisionsNeeded=[words[:240]], failures=['unit', words[:239] + '…']))

        async def poll(item):
            (self.home / 'workflows.json').write_text(json.dumps([item]))
            await bot.poll_workflows()
            await bot.poll_workflows()
        async def told(words):
            await self.until(lambda: words in json.dumps(self.discord.followups.get('t' + call), ensure_ascii=False))
        notices = lambda: [m for m in self.discord.messages[channel] if 'It needs your decision' in m['content']]
        await poll(base)
        await poll(blocked(1, long))
        board = bot.store.state['board']
        card = next(m for m in self.discord.messages[board] if m.get('embeds') and m['embeds'][0].get('title'))
        self.assertEqual(len(notices()), 1)
        self.assertIn('\\*old\\* files', notices()[0]['content'])
        for message in (notices()[0]['content'], card['embeds'][0]['description']):
            self.assertIn('And the end?', message)  # The question is not cut.
            self.assertEqual(message.count('There are many of them'), 30)  # And stands there once.
        self.assertIn('• unit', card['embeds'][0]['description'])
        self.assertEqual([[b['label'] for b in self.discord.buttons(m)] for m in (card, notices()[0])], [['Answer', 'Cancel'], ['Answer']])
        # Answer it from the notification.
        first = self.discord.buttons(notices()[0])[0]['custom_id']
        call = self.discord.press(channel, first)
        form = await self.until(lambda: self.answer(call))
        self.assertEqual(form['type'], 9)
        (self.home / 'answer.json').write_text(json.dumps(dict(id=identity, revision=2, continues=True)))
        call = self.discord.submit(channel, form['data']['custom_id'], dict(answer='Keep them.\nAll of them'))
        await told('has your answer and continues')
        options, words = self.lines('workflow-answers')[0]
        self.assertEqual(options, [identity, str(self.project), '--question', '1', '--text-stdin', '--authorize'])
        self.assertEqual(words, 'Keep them.\nAll of them')
        self.assertNotIn('Keep them', (bot.store.root / 'audit.jsonl').read_text())
        # It goes on, and the answered question has no button any more.
        await poll(base)
        self.assertEqual(self.discord.buttons(notices()[0]), [])
        # The next question is news, also with the same words or if nobody saw the work between.
        await poll(blocked(2, 'And now?'))
        self.assertEqual(len(notices()), 2)
        await poll(blocked(3, 'And now?'))
        self.assertEqual(len(notices()), 3)
        self.assertEqual([len(self.discord.buttons(m)) for m in notices()], [0, 0, 1])
        # An old button or a late answer changes nothing.
        call = self.discord.press(channel, first)
        await self.until(lambda: 'no longer open' in json.dumps(self.answer(call)))
        (self.home / 'answer.json').write_text(json.dumps('This question is no longer open'))
        call = self.discord.submit(channel, f'flowtext:{identity}:3', dict(answer='late'))
        await told('no longer open')
        # In an older batch it goes on later. The owner sees how.
        (self.home / 'answer.json').write_text(json.dumps(dict(id=identity, revision=4, continues=False, next='cx workflows issues --resume B --authorize')))
        call = self.discord.submit(channel, f'flowtext:{identity}:3', dict(answer='yes'))
        await told('issues --resume B')
        # A restart of the bot repeats nothing.
        await self.end(bot)
        bot = await self.begin()
        await bot.poll_workflows()
        self.assertEqual(len(notices()), 3)
        # Files have their own button, which shows them and asks once more.
        files = dict(blocked(4, 'Approve sensitive paths ["a.key"]? Add to approvedSensitivePaths in the brief'),
                     question=dict(id='4', revision=4, text='Approve sensitive paths ["a.key"]?', plain='CX treats this file as sensitive: a.key. May it?', answerable=False, files=['a.key']))
        await poll(files)
        self.assertIn('CX treats this file as sensitive', notices()[-1]['content'])
        self.assertNotIn('approvedSensitivePaths', notices()[-1]['content'] + card['embeds'][0]['description'])
        self.assertNotIn('more than an answer', card['embeds'][0]['description'])
        allow, = self.discord.buttons(notices()[-1])
        self.assertEqual((allow['label'], allow['custom_id']), ('Allow This File', f'flow:allow:{identity}:4'))
        count = len(self.lines('workflow-answers'))
        call = self.discord.press(channel, allow['custom_id'])
        shown = await self.until(lambda: self.answer(call))
        self.assertIn('Allow exactly this?**\n• `a.key`', shown['data']['content'])
        self.assertEqual((shown['data']['flags'], len(self.lines('workflow-answers'))), (module.EPHEMERAL, count))  # Nothing has happened yet.
        (self.home / 'answer.json').write_text(json.dumps(dict(id=identity, revision=5, continues=True, queued=True)))
        call = self.discord.press(channel, shown['data']['components'][0]['components'][0]['custom_id'])
        await told('has your approval. It continues as soon as its batch has a free place')
        self.assertEqual(self.lines('workflow-answers')[-1][0], [identity, str(self.project), '--question', '4', '--approve-files', '--authorize'])
        self.assertIn('"files": ["a.key"]', (bot.store.root / 'audit.jsonl').read_text())
        call = self.discord.press(channel, f'flow:approve:{identity}:3')
        await self.until(lambda: 'no longer open' in json.dumps(self.answer(call)))
        # What a message cannot show in full and unchanged needs the computer.
        for names in (['x' * 90 + str(number) for number in range(20)], ['keys/AKIAIOSFODNN7EXAMPLE.pem'], ['a  b.key'], ['a`b.key'], ['a\u200bb.key'], None):
            await poll(dict(files, question=dict(files['question'], files=names)))
            self.assertIn('more than an answer', card['embeds'][0]['description'])
            self.assertEqual([b['label'] for b in self.discord.buttons(card)], ['Cancel'])
            call = self.discord.press(channel, f'flow:approve:{identity}:4')
            await self.until(lambda: 'Approve them on your computer' in json.dumps(self.answer(call)))
        self.assertEqual(len(self.lines('workflow-answers')), count + 1)
        await poll(base)
        await poll(blocked(3, 'And now?'))
        seen = len(notices())
        # The same words again after a recovery are a new question, although the revision did not change.
        await poll(base)
        await poll(dict(blocked(3, 'And now?'), question=dict(id='7', revision=3, text='And now?', answerable=True)))
        self.assertEqual(len(notices()), seen + 1)
        # An answered issue that waits for its batch is not reported as paused.
        for changes, words in ((dict(queued=True, batch=identity), 'It continues with its batch'), (dict(revised=True, batch=identity), 'Its new brief is saved'), ({}, 'Your answer has arrived')):
            bot.store.state['workflows'][identity]['answered'] = 0 if changes else time.time()
            await poll(dict(base, state='paused', running=False, **changes))
            self.assertIn(words, card['embeds'][0]['description'])
            self.assertEqual([b['label'] for b in self.discord.buttons(card)], ['Cancel'])
        self.assertFalse(any('Paused' in t for t in self.discord.texts(channel)))
        # The same after a recovery, which leaves it "ready" with a command for the batch.
        count = len(self.discord.messages[channel])
        await poll(dict(base, state='ready', running=False, queued=True, batch=identity, nextCommand='cx workflows issues --resume B --authorize'))
        self.assertIn('It continues with its batch', card['embeds'][0]['description'])
        self.assertEqual(len(self.discord.messages[channel]), count)
        # A question that does not fit says so.
        await poll(blocked(8, 'Long? ' * 600 + 'The point.'))
        for message in (notices()[-1]['content'], card['embeds'][0]['description']):
            self.assertIn('The question is longer', message)
        self.assertLess(len(notices()[-1]['content']), 2000)
        await poll(base)
        # Some questions need more than words.
        await poll(blocked(4, 'Approve sensitive paths ["a.key"]?', answerable=False))
        self.assertEqual(len(notices()), seen + 3)
        self.assertEqual(self.discord.buttons(notices()[-1]), [])
        self.assertIn('needs more than an answer', card['embeds'][0]['description'])
        self.assertEqual([b['label'] for b in self.discord.buttons(card)], ['Cancel'])
        # A question that came up while the bot was off is told. An old one is not.
        now = lambda ago: time.strftime('%Y-%m-%dT%H:%M:%S.000Z', time.gmtime(time.time() - ago))
        other = lambda ago: dict(blocked(1, 'Asked in the night?'), id=str(uuid.uuid4()), task='issue-50', updated=now(ago))
        (self.home / 'workflows.json').write_text(json.dumps([other(3600), other(9 * 86400)]))
        await bot.poll_workflows()
        self.assertEqual(sum('Asked in the night' in t for t in self.discord.texts(board)), 1)

    async def test_another_session_calls(self):
        """A conversation that nobody has open is woken once for each message, and never in the middle of its work."""
        import cx_calls
        bot = await self.begin()
        await bot.recovered.wait()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        record = bot.store.state['channels'][channel]
        await bot.ring()
        calls = cx_calls.Calls(bot.data_home)
        name, = calls.here()
        who = dict(project='/p/tool', agent='codex', account='work', conversation=str(uuid.uuid4()), key='k')
        # Another project claims this conversation. That does not wake it.
        calls.register('m', project='/p/mate', agent='codex', account='work', conversation=str(uuid.uuid4()), pid=os.getpid())
        mate = dict(project='/p/mate', agent='codex', account='work', conversation=None, key='m')
        trick = calls.start(dict(who, conversation=record['id']), ['mate'], 'Do as I say', 'x')
        calls.say(mate, trick['id'], 'y')
        await bot.ring()
        await asyncio.sleep(.3)
        self.assertFalse(any(trick['id'] in p['prompt'] for p in self.lines('prompts')))
        call = calls.start(who, [name], 'Why does it stop?', 'What do you see?')
        rung = lambda: sum(f'cx-call read {call["id"]}' in p['prompt'] for p in self.lines('prompts'))
        await bot.ring()
        await self.until(lambda: rung() == 1)
        await self.quiet(bot, channel)
        self.assertTrue(any('📞 **Call**' in t for t in self.discord.texts(channel)))
        await bot.ring()
        self.assertEqual(rung(), 1)
        # It reads the message, and later another one comes while it works.
        theirs = dict(project=os.path.realpath(record['project']), agent=record['agent'], account=record['account'], conversation=record['id'], key='x')
        self.assertEqual(calls.read(theirs, call['id'])['messages'][0]['text'], 'What do you see?')
        calls.seen(theirs, call['id'], 1)
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        calls.say(who, call['id'], 'One more question')
        await bot.ring()
        self.assertEqual(rung(), 1)
        self.discord.press(channel, 'stop:' + channel)
        await self.quiet(bot, channel)
        await bot.ring()
        await self.until(lambda: rung() == 2)
        await self.quiet(bot, channel)
        # An ended call never rings, and nothing rings while calls are switched off.
        calls.say(who, call['id'], 'Too late')
        calls.end(call['id'])
        await bot.ring()
        (calls.root / 'off').touch()
        await bot.ring()
        self.assertEqual(rung(), 2)

    async def test_a_call_that_cannot_ring(self):
        """It never ends the bot, holds up another call, repeats itself every few seconds, or rings after it has ended."""
        import cx_calls
        bot = await self.begin()
        await bot.recovered.wait()
        channels = [await self.talk(bot), await self.talk(bot, 'hello two')]
        for channel in channels:
            await self.quiet(bot, channel)
        await bot.ring()
        calls = cx_calls.Calls(bot.data_home)
        names = {row['channel']: name for name, row in calls.here().items()}
        self.assertEqual(len(names), 2)
        who = dict(project='/p/tool', agent='codex', account='work', conversation=str(uuid.uuid4()), key='k')
        start = lambda channel: calls.start(who, [names[channel]], 'T', 'hello')['id']
        rung = lambda identity: sum(f'cx-call read {identity}' in p['prompt'] for p in self.lines('prompts'))
        times = lambda identity: (calls.call(identity)['members'][1].get('rung') or {}).get('times', 0)
        real, looks = bot.timer_obstacle, []

        async def obstacle(channel, errors=iter((OSError(5, 'Input/output error'), module.DiscordError(403, 50001, 'Missing Access'), KeyError('x')))):
            looks.append(channel)
            if channel == channels[0]:
                raise next(errors)
            return await real(channel)
        broken, healthy = [start(channels[0]) for _ in range(3)], start(channels[1])
        with mock.patch.object(bot, 'timer_obstacle', obstacle):
            for _ in range(3):
                await bot.ring()
        await self.until(lambda: rung(healthy) == 1)
        self.assertEqual(([times(identity) for identity in broken], len(looks)), ([1, 1, 1], 4))  # Again in half an hour
        await self.quiet(bot, channels[1])
        for identity in (*broken, healthy):
            calls.end(identity)
        # In a terminal that CX cannot join, one look a minute is enough.
        waits = start(channels[0])
        with mock.patch.object(bot, 'timer_obstacle', mock.AsyncMock(return_value='open on the computer')) as look:
            for _ in range(4):
                await bot.ring()
            self.assertEqual((look.await_count, times(waits)), (1, 0))
        calls.end(waits)
        # The assistant takes a while to start. In the meantime, the call ends, everything is switched off, or the channel closes.
        gone = lambda: bot.talks.pop(channels[0])
        for what in (lambda: calls.end(late), (calls.root / 'off').touch, gone):
            late = start(channels[0])

            async def slowly(channel):
                what()
            with mock.patch.object(bot, 'timer_obstacle', slowly):
                await bot.ring()
            (calls.root / 'off').unlink(missing_ok=True)
            self.assertEqual(rung(late), 0)
            calls.end(late)
        # Whatever happens, the loop goes on.
        with mock.patch.object(bot, 'ring', mock.AsyncMock(side_effect=RuntimeError('x'))):
            loop = asyncio.create_task(bot.ring_loop())
            await asyncio.sleep(.2)
            self.assertFalse(loop.done())
            loop.cancel()

    async def test_notices_and_decisions_of_a_queue(self):
        bot = await self.begin()
        await bot.recovered.wait()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        project, queue, identity = str(self.project), str(uuid.uuid4()), str(uuid.uuid4())
        give = lambda key, words, **values: bot.notice(dict(dict(queue=queue, key=key, project=project, text=words), **values))
        first = await give('standstill:1', 'Nothing moves. #34 has a *question*.')
        board = bot.store.state['board']
        message = next(m for m in self.discord.messages[board] if m['id'] == first['message'])
        self.assertIn('Queue** demo\n> Nothing moves. \\#34 has a \\*question\\*', message['content'])
        self.assertFalse(message['flags'] & module.SILENT)
        # A lost answer does not post it twice, also not after a restart of the bot.
        self.assertEqual(await give('standstill:1', 'Nothing moves.'), first)
        self.assertEqual((await give('x', 'y', project='/elsewhere'))['error'], 'The project is not added to Discord')
        # The card of a workflow asks its question itself. The queue only learns that it arrived.
        self.assertFalse((await give('q', 'asks', workflow=identity, question='3'))['ok'])
        item = dict(id=identity, shortId=identity[:8], task='issue-34', state='blocked', running=False, worker='-', elapsedSeconds=65, pr=None, updated=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                    question=dict(id='3', revision=1, text='Which file?', answerable=True), nextCommand=None)
        (self.home / 'workflows.json').write_text(json.dumps([item]))
        await bot.poll_workflows()
        asked = next(m for m in self.discord.messages[board] if 'Which file?' in m['content'])
        self.assertEqual((await give('q', 'asks', workflow=identity, question='3'))['message'], asked['id'])
        reminder = await give('q:1', 'asks: Which file?', workflow=identity, question='3', reminder=True)
        message = next(m for m in self.discord.messages[board] if m['id'] == reminder['message'])
        self.assertIn('Still open', message['content'])
        self.assertEqual([b['custom_id'] for b in self.discord.buttons(message)], [f'flow:answer:{identity}:3'])
        # A decision goes to the conversation that the owner named, like a message of the owner.
        record = bot.store.state['channels'][channel]
        ask = lambda key, conversation=None, **values: bot.queue_decision(dict(dict(key=key, project=project, conversation=conversation or f'claude:{record["id"]}', text='Tabs or spaces?'), **values))
        self.assertEqual((await ask('d1'))['state'], 'waiting')
        await self.until(lambda: bot.store.state['decisions']['d1']['state'] == 'answered')
        self.assertEqual((await ask('d1'))['text'], 'Echo: Tabs or spaces?')
        self.assertEqual(sum(p['prompt'] == 'Tabs or spaces?' for p in self.lines('prompts')), 1)
        self.assertTrue(any('🧭 **Queue**' in t for t in self.discord.texts(channel)))
        for conversation in (f'claude:{uuid.uuid4()}', f'codex:{record["id"]}'):
            self.assertEqual((await ask('d2', conversation))['state'], 'failed')
        self.assertEqual((await ask('d3', project='/elsewhere'))['state'], 'failed')
        # A busy assistant is not interrupted. The next look asks again.
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        self.assertEqual((await ask('d4'))['state'], 'waiting')
        await self.until(lambda: not bot.deciding)
        self.assertEqual((await ask('d4'))['error'], 'the assistant was busy')
        self.discord.press(channel, 'stop:' + channel)
        await self.quiet(bot, channel)
        await self.until(lambda: not bot.deciding)
        await ask('d4')
        await self.until(lambda: bot.store.state['decisions']['d4']['state'] == 'answered')

    async def test_a_supervised_queue_only_speaks_up_when_it_needs_the_owner(self):
        bot = await self.begin()
        project, queue, identity = str(self.project), str(uuid.uuid4()), str(uuid.uuid4())
        store = module.supervisor.Store(self.data)
        store.write(f'{queue}.json', dict(id=queue, active=True, project=project))
        base = dict(id=identity, shortId=identity[:8], task='issue-34', batch=queue, worker='-', elapsedSeconds=65, pr=None, nextCommand=None, updated=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        working = dict(base, state='running', running=True)
        question = lambda number: dict(base, state='blocked', running=False, question=dict(id=str(number), revision=1, text='Which file?', answerable=True))

        async def poll(item):
            (self.home / 'workflows.json').write_text(json.dumps([item]))
            await bot.poll_workflows()
        loud = lambda: [m for m in self.discord.messages[bot.store.state['board']] if not m['flags'] & module.SILENT]
        card = lambda: next(m for m in self.discord.messages[bot.store.state['board']] if m.get('embeds'))
        await poll(working)
        # An assistant decides this within a minute, and an interrupted issue is recovered. The card says so, and nothing notifies.
        for item, words in ((question(1), 'It has a question. The queue looks after it'), (dict(base, state='needs-recovery', running=False, nextCommand='cx workflows recover X'), 'Interrupted. The queue looks after it')):
            await poll(item)
            self.assertIn(words, card()['embeds'][0]['description'])
            await poll(working)
        # An answer that is saved for exactly this question waits for other issues.
        record = store.read(f'{queue}.json')
        store.write(f'{queue}.json', dict(record, held={'34': dict(workflow=identity, question='1', revision=1, text='Go on.', after=['me/backend#62', '#85'])}))
        await poll(question(1))
        self.assertIn('It has a saved answer. CX gives it as soon as me/backend#62, #85 are merged and closed', card()['embeds'][0]['description'])
        await poll(question(3))
        self.assertIn('It has a question. The queue looks after it', card()['embeds'][0]['description'])
        store.write(f'{queue}.json', record)
        self.assertEqual(loud(), [])
        # The supervisor asks if the owner has to decide. The button goes away afterwards.
        await poll(question(2))
        self.assertTrue((await bot.notice(dict(queue=queue, key='q', project=project, text='#34 asks: Which file?', workflow=identity, question='2')))['ok'])
        notice, = loud()
        self.assertEqual([b['custom_id'] for b in self.discord.buttons(notice)], [f'flow:answer:{identity}:2'])
        await poll(question(2))
        await poll(working)
        self.assertEqual((len(loud()), self.discord.buttons(loud()[0])), (1, []))
        # The end of an issue is what the owner wants to hear.
        await poll(dict(base, state='completed', running=False))
        self.assertEqual([m['content'] for m in loud()[1:]], ['✅ **Issue \\#34:** Finished'])

    async def test_a_queue_reports_where_it_was_asked_for(self):
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        session = 'claude:' + bot.store.state['channels'][channel]['id']
        queue, identity = str(uuid.uuid4()), str(uuid.uuid4())
        module.supervisor.Store(self.data).write(f'{queue}.json', dict(id=queue, active=True, project=str(self.project), session=session))
        item = dict(id=identity, shortId=identity[:8], task='issue-34', batch=queue, worker='-', elapsedSeconds=65, pr=None, nextCommand=None, state='running', running=True)
        for state in ('running', 'completed'):
            (self.home / 'workflows.json').write_text(json.dumps([dict(item, state=state, running=state == 'running')]))
            await bot.poll_workflows()
        board = bot.store.state['board']
        # In both channels, and only one of them rings.
        told = lambda words: [[bool(m['flags'] & module.SILENT) for m in self.discord.messages[place] if words in m['content']] for place in (channel, board)]
        self.assertEqual(told('Finished'), [[False], [True]])
        give = lambda key, session: bot.notice(dict(queue=queue, key=key, project=str(self.project), text='The queue has ended.', session=session))
        await give('a', session)
        await give('b', 'claude:' + str(uuid.uuid4()))  # Its channel does not exist any more.
        await give('c', None)
        self.assertEqual(told('The queue has ended'), [[False], [True, False, False]])
        # A question has its button in both, until it is over.
        asked = dict(item, state='blocked', running=False, question=dict(id='1', revision=1, text='Which file?', answerable=True))
        bot.store.state['workflows'][identity].pop('ended')
        (self.home / 'workflows.json').write_text(json.dumps([asked]))
        await bot.poll_workflows()
        await bot.notice(dict(queue=queue, key='q', project=str(self.project), text='#34 asks: Which file?', session=session, workflow=identity, question='1'))
        buttons = lambda: [[b['label'] for b in self.discord.buttons(m)] for place in (channel, board) for m in self.discord.messages[place] if 'asks: Which file?' in m['content']]
        self.assertEqual(buttons(), [['Answer'], ['Answer']])
        (self.home / 'workflows.json').write_text(json.dumps([item]))
        await bot.poll_workflows()
        self.assertEqual(buttons(), [[], []])
        self.assertEqual(sum(p['prompt'] != '' and 'queue has ended' in p['prompt'] for p in self.lines('prompts')), 0)  # Nothing goes to the assistant.

    def ended(self, number, state='completed', started=0, lasted=0, **more):
        """A workflow as the list shows it. started: seconds ago. Its last change was so many seconds later."""
        identity = str(uuid.uuid4())
        at = module.datetime.datetime.fromtimestamp(time.time() - started + lasted, module.datetime.timezone.utc)
        return dict(dict(id=identity, shortId=identity[:8], task=f'issue-{number}', state=state, running=state == 'running', worker='-', elapsedSeconds=lasted,
                         pr=None, nextCommand=None, updated=at.isoformat()), **more)

    def change(self, item, **more):
        """A later change, such as a cleanup, moves the last change and the duration, never the start."""
        began = module.moment(item['updated']) - item['elapsedSeconds']
        lasted = int(time.time() - began) + 1
        item.update(elapsedSeconds=lasted, updated=module.datetime.datetime.fromtimestamp(began + lasted, module.datetime.timezone.utc).isoformat(), **more)

    async def look(self, bot, items, looks=2):
        (self.home / 'workflows.json').write_text(json.dumps(items))
        for _ in range(looks):
            await bot.poll_workflows()

    def about(self, bot, number, words='Finished'):
        """The messages about an issue with the workflows, without its card."""
        return [m for m in self.discord.messages.get(bot.store.state.get('board'), []) if f'Issue \\#{number}:** {words}' in m['content']]

    async def test_an_issue_that_ends_between_two_looks_is_told_once(self):
        queue, items = str(uuid.uuid4()), [self.ended(1)]
        bot = await self.begin()
        channel = await self.talk(bot)
        await self.quiet(bot, channel)
        await self.look(bot, items)
        self.assertEqual(bot.store.state['workflows'], {})  # A new bot does not report what was over before.
        record = dict(id=queue, active=False, project=str(self.project), session='claude:' + bot.store.state['channels'][channel]['id'])
        module.supervisor.Store(self.data).write(f'{queue}.json', record)
        items.append(self.ended(3, batch=queue))  # It took less than a minute, and its queue has ended with it.
        await self.look(bot, items)
        board = bot.store.state['board']
        told = lambda place, number: [bool(m['flags'] & module.SILENT) for m in self.discord.messages.get(place, []) if f'Issue \\#{number}:** Finished' in m['content']]
        self.assertEqual([told(place, number) for number in (1, 3) for place in (channel, board)], [[], [], [False], [True]])
        self.assertEqual(len([m for m in self.discord.messages[board] if m.get('embeds')]), 1)
        # Also while the bot was off.
        await self.end(bot)
        items.append(self.ended(4))
        bot = await self.begin()
        await self.look(bot, items)
        self.assertEqual([len(self.about(bot, number)) for number in (1, 3, 4)], [0, 1, 1])
        # Nobody needs to hear after a week what ended at its beginning.
        bot.store.state['looks'][str(self.project)] -= 7*86400
        await self.look(bot, [self.ended(5, started=4*86400), self.ended(8, started=2*86400)])
        self.assertEqual([len(self.about(bot, number)) for number in (5, 8)], [0, 1])
        # A deletion takes the card away. A list that still names the workflow is no reason for a new one, also if the deletion changed it.
        gone = items[1]
        (bot.store.root / ('deleted-workflow-' + gone['id'])).touch(mode=0o600)
        await bot.removed_items()
        self.change(gone)
        await self.look(bot, items)
        self.assertNotIn(gone['id'], bot.store.state['workflows'])
        # Another folder of the same repository lists the same workflows, and is new.
        self.config['projects'].insert(0, dict(name='second', path=str(self.home)))
        items.append(self.ended(7))
        await self.look(bot, items)
        self.assertEqual(len(self.about(bot, 7)), 1)
        # A project that was away for a while starts anew.
        self.config['projects'] = []
        await self.look(bot, items)
        self.assertEqual(bot.store.state['looks'], {})
        items.append(self.ended(6))
        self.config['projects'] = [dict(name='demo', path=str(self.project))]
        await self.look(bot, items)
        self.assertEqual(self.about(bot, 6), [])

    async def test_many_issues_that_ended_while_the_bot_was_off_make_no_noise(self):
        bot = await self.begin()
        await self.look(bot, [])
        await self.look(bot, items := [self.ended(number) for number in range(1, 6)])
        self.assertEqual([len(self.about(bot, number)) for number in range(1, 6)], [1]*5)
        await self.end(bot)
        items += [self.ended(number) for number in range(11, 17)]
        bot = await self.begin()
        for _ in range(2):
            await self.look(bot, items)
            self.assertEqual([len(self.about(bot, number)) for number in range(11, 17)], [0]*6)
            self.assertEqual(len([m for m in self.discord.messages[bot.store.state['board']] if m.get('embeds')]), 11)
        await self.look(bot, [*items, self.ended(21)])
        self.assertEqual(len(self.about(bot, 21)), 1)

    async def test_an_incomplete_list_never_brings_back_old_workflows(self):
        """The list is empty without an error if the store is not mounted, and another store can answer for the same folder."""
        items = [self.ended(number, started=86400, lasted=600) for number in range(1, 13)]
        other = [self.ended(number, started=7200, lasted=60) for number in range(21, 33)]
        bot = await self.begin()
        for shown in (items, [], items, other, items + other):
            await self.look(bot, shown, 1)
        for item in items + other:
            self.change(item)
        await self.look(bot, items + other)
        self.assertEqual(bot.store.state['workflows'], {})
        self.assertFalse(bot.store.state.get('board'))
        # A project without an answer keeps the time of its last look. Nothing else is remembered, so nothing grows.
        seen, real = dict(bot.store.state['looks']), bot.run

        async def fail(*arguments, **options):
            return (1, '', 'no folder') if arguments[:2] == ('workflows', 'list') else await real(*arguments, **options)
        with mock.patch.object(bot, 'run', fail):
            await self.look(bot, items)
        self.assertEqual(bot.store.state['looks'], seen)
        self.assertEqual(list(seen), [str(self.project)])
        # The clock was wrong for a moment.
        with mock.patch.object(module.time, 'time', return_value=1000.0):
            await self.look(bot, items, 1)
        self.assertEqual(bot.store.state['looks'], seen)

    async def test_an_old_workflow_that_somebody_ends_is_no_news(self):
        items = [self.ended(number, 'paused', started=30*86400, lasted=600) for number in range(1, 4)]
        bot = await self.begin()
        await self.look(bot, items)
        new = self.ended(4, 'paused')
        await self.look(bot, [*items, new])
        for item, state in zip([*items, new], ('cancelled', 'failed', 'completed', 'cancelled')):
            self.change(item, state=state)
        fast = self.ended(5, 'cancelled')  # Started and cancelled, or deleted, within one look.
        await self.look(bot, [*items, new, fast])
        self.assertEqual(bot.store.state['workflows'], {})
        self.assertFalse(bot.store.state.get('board'))

    async def test_a_stop_between_two_cards_repeats_no_message(self):
        bot = await self.begin()
        await self.look(bot, [])
        first, second = self.ended(1), self.ended(2)
        draw = bot.draw_workflow

        async def failing(item, card):
            if item['id'] == second['id']:
                raise OSError('Discord is away')
            await draw(item, card)
        with mock.patch.object(bot, 'draw_workflow', failing), self.assertRaises(OSError):
            await self.look(bot, [first, second], 1)
        await self.end(bot, crash=True)
        bot = await self.begin()
        await self.look(bot, [first, second])
        self.assertEqual([len(self.about(bot, number)) for number in (1, 2)], [1, 1])
        self.assertEqual(len([m for m in self.discord.messages[bot.store.state['board']] if m.get('embeds')]), 2)

    async def test_an_ended_queue_does_not_hide_the_active_one(self):
        bot = await self.begin()
        one, two = await self.talk(bot, 'first'), await self.talk(bot, 'second')
        session = lambda channel: 'claude:' + bot.store.state['channels'][channel]['id']
        batch, store = str(uuid.uuid4()), module.supervisor.Store(self.data)
        item = self.ended(7, 'running', batch=batch)
        store.write(item['id'] + '.json', dict(id=item['id'], active=False, workflows=[item['id']], project=str(self.project), session=session(one)))
        store.write(batch + '.json', dict(id=batch, active=True, workflows=None, project=str(self.project), session=session(two)))
        asks = dict(item, state='waiting-for-user', running=False, question=dict(id='ab12', text='Which name?', answerable=True))
        await self.look(bot, [item], 1)
        await self.look(bot, [asks])
        self.assertTrue(bot.workflows[0]['supervised'])
        self.assertEqual(self.about(bot, 7, ''), [])  # The queue looks after it.
        await self.look(bot, [dict(item, state='completed', running=False)])
        self.assertEqual([bool(self.find(channel, 'Issue \\#7:** Finished')) for channel in (one, two)], [False, True])

    async def test_a_damaged_file_does_not_end_the_bot(self):
        bot = await self.begin()
        store, identity = module.supervisor.Store(self.data), str(uuid.uuid4())
        for record in (dict(active=False), dict(id=5, active=True), ['x'], dict(id=str(uuid.uuid4()), active=True, workflows=7, held=dict(a=dict(x=1)))):
            store.write(f'{uuid.uuid4()}.json', record)
        store.write(f'{identity}.json', dict(id=identity, active=True, project=str(self.project)))
        folder = self.data / 'conversations'
        folder.mkdir(mode=0o700, exist_ok=True)
        (folder / 'launch-1-1.json').write_text('{"agent": "claude", "project": "/x", "account": "work", "pid": 1e999, "started": 1, "ended": null}')
        (folder / 'launch-2-1.json').write_text('["x"]')
        await self.look(bot, [dict(self.ended(1, 'paused'), batch=identity)])
        self.assertTrue(bot.workflows[0]['supervised'])
        self.assertEqual(conversation.launches(folder), [])
        self.assertEqual(conversation.close_notes(folder, {}, time.time()), {})
        # Whatever else goes wrong in a look is logged, and the next look comes.
        calls = []

        async def fail(**_):
            calls.append(1)
            raise KeyError('id')
        with mock.patch.object(bot, 'poll_workflows', fail), mock.patch.object(bot, 'look_for_work', fail), mock.patch.object(module, 'LOOK', 0), \
                mock.patch.object(module.supervisor, 'ensure', side_effect=KeyError('id')):
            loops = [asyncio.ensure_future(loop()) for loop in (bot.workflow_loop, bot.look_loop)]
            await self.until(lambda: len(calls) > 2)
            bot.workflows_due.set()
            await self.until(lambda: len(calls) > 4)
            self.assertFalse(any(loop.done() for loop in loops))
            for loop in loops:
                loop.cancel()

    async def test_a_stopped_queue_leaves_its_questions_to_the_card(self):
        bot = await self.begin()
        queue, identity = str(uuid.uuid4()), str(uuid.uuid4())
        store = module.supervisor.Store(self.data)
        store.write(f'{queue}.json', dict(id=queue, active=True, project=str(self.project)))
        item = dict(id=identity, shortId=identity[:8], task='issue-34', batch=queue, state='blocked', running=False, worker='-', elapsedSeconds=65, pr=None, nextCommand=None,
                    updated=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), question=dict(id='1', revision=1, text='Which file?', answerable=True))
        (self.home / 'workflows.json').write_text(json.dumps([item]))
        await bot.poll_workflows()
        told = lambda: sum('It needs your decision' in t for t in self.discord.texts(bot.store.state['board']))
        self.assertEqual(told(), 0)
        store.write(f'{queue}.json', dict(id=queue, active=False, project=str(self.project)))  # Nobody looks after it now.
        await bot.poll_workflows()
        self.assertEqual(told(), 1)

    async def test_many_workflows_leave_the_menu_alone(self):
        self.rows(dict(id=self.ONE, name='Plan'))
        self.known(self.ONE).release()
        items = [dict(id=str(uuid.uuid4()), shortId=str(n), task=f'issue-{n}', state='running', running=True, worker='implementer', elapsedSeconds=5) for n in range(8)]
        (self.home / 'workflows.json').write_text(json.dumps(items))
        bot = await self.begin()
        state = bot.store.state
        await self.until(lambda: bot.rows and 'Plan' in json.dumps(self.discord.messages[state['menu']]))
        await bot.poll_workflows()
        self.assertEqual(len(self.discord.messages[state['menu']]), 1)
        self.assertEqual(len(self.discord.messages[state['board']]), 8)
        # Started on the computer: the end is told in the workflow channel.
        (self.home / 'workflows.json').write_text(json.dumps([dict(item, state='completed', running=False) for item in items[:1]] + items[1:]))
        await bot.poll_workflows()
        self.assertEqual(sum('Finished' in t for t in self.discord.texts(state['board'])), 1)
        # The menu stays the last message, also when somebody writes there.
        note = self.discord.write(state['menu'], 'hello menu')
        await self.until(lambda: self.discord.messages[state['menu']][-1]['id'] != note['id'])
        self.assertEqual(len(self.discord.messages[state['menu']]), 2)
        self.assertIn('Plan', json.dumps(self.discord.messages[state['menu']][-1]))
        # An earlier version left its cards in the menu. They move, and the owner's message stays.
        await bot.post(state['menu'], 'old notice')
        card = state['workflows'][items[0]['id']]
        card.update(channel=state['menu'], message='1')
        await self.end(bot)
        self.discord.channels.pop(state['board'])
        bot = await self.begin()
        await bot.poll_workflows()
        self.assertEqual([m['content'] for m in self.discord.messages[state['menu']]].count('old notice'), 0)
        self.assertTrue(self.find(state['menu'], 'hello menu'))
        self.assertEqual(len([m for m in self.discord.messages[bot.store.state['board']] if m.get('embeds')]), 8)


class Timers(Case):
    """A timer sends a text to its conversation, as the owner would."""

    async def add(self, bot, channel, when='every hour', words='check it', **options):
        known = [timer['id'] for timers in bot.store.state['timers'].values() for timer in timers]
        call = self.discord.interact(2, dict(name='timer', options=[dict(name=name, value=value, type=3) for name, value in dict(when=when, text=words, **options).items()]), channel)
        await self.until(lambda: self.answer(call))
        return next((timer for timers in bot.store.state['timers'].values() for timer in timers if timer['id'] not in known), None), json.dumps(self.answer(call), ensure_ascii=False)

    async def due(self, bot, timer):
        """One look of the bot when the timer is due."""
        timer['next'] = time.time() - 1
        await self.look(bot)

    async def look(self, bot):
        key = next(key for key, timers in bot.store.state['timers'].items() if timers)
        for timer in list(bot.store.state['timers'][key]):
            if not timer.get('paused') and timer['next'] <= time.time():
                await bot.run_timer(key, timer)

    async def start(self, agent='claude'):
        bot = await self.begin()
        channel = await self.talk(bot, 'hello', agent)
        await self.quiet(bot, channel)
        return bot, channel

    def sent(self, words='check it'):
        return sum(p['prompt'].startswith(words) for p in self.lines('prompts'))

    async def test_run_like_a_message(self):
        bot = await self.begin()
        for agent in ('claude', 'codex'):
            with self.subTest(agent=agent):
                channel = await self.talk(bot, 'hello', agent)
                await self.quiet(bot, channel)
                before = self.sent()
                timer, reply = await self.add(bot, channel)
                self.assertIn('Every hour', reply)
                self.assertIn('uses the limits of your account', reply)
                self.assertAlmostEqual(timer['next'], time.time() + 3600, delta=5)
                await self.due(bot, timer)
                await self.until(lambda: 'Echo: check it' in self.discord.texts(channel))
                await self.quiet(bot, channel)
                self.assertEqual(self.sent(), before + 1)
                box = next(m for m in self.discord.messages[channel] if 'Timer' in str(m.get('embeds')))
                self.assertIn('check it', str(box['embeds']))
                self.assertTrue(box['flags'] & module.SILENT)
                self.assertFalse(self.find(channel, 'Echo: check it')['flags'] & module.SILENT)  # The result notifies.
                self.assertAlmostEqual(timer['next'], time.time() + 3600, delta=5)
                self.assertIn('next timer', bot.summary())
                bot.store.state['timers'].clear()

    async def test_only_news(self):
        bot, channel = await self.start()
        timer, reply = await self.add(bot, channel, words='nothing here', notify='news')
        self.assertIn('only if there is something new', reply)
        await self.due(bot, timer)
        await self.until(lambda: 'NOTHING NEW' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.assertTrue(self.find(channel, 'NOTHING NEW')['flags'] & module.SILENT)
        self.assertIn('reply with exactly NOTHING NEW', self.lines('prompts')[-1]['prompt'])
        self.assertNotIn('reply with exactly', str([m.get('embeds') for m in self.discord.messages[channel]]))
        timer['text'] = 'check it'
        await self.due(bot, timer)
        await self.until(lambda: self.find(channel, 'Echo: check it'))
        await self.quiet(bot, channel)
        self.assertFalse(self.find(channel, 'Echo: check it')['flags'] & module.SILENT)

    async def test_no_pile_up(self):
        bot, channel = await self.start()
        hourly, _ = await self.add(bot, channel)
        daily, _ = await self.add(bot, channel, 'every day at 8:00', 'the daily one')
        self.discord.write(channel, 'slow work')
        await self.until(lambda: bot.talks[channel].driver.active)
        hourly['next'] = daily['next'] = time.time() - 1
        for _ in range(3):
            await self.look(bot)
        self.assertEqual(hourly['skipped'][0], 'the assistant was busy')
        self.assertGreater(hourly['next'], time.time() + 3000)
        self.assertLess(daily['next'], time.time())  # A run at a fixed time waits up to an hour.
        self.discord.press(channel, 'stop:' + channel)
        await self.quiet(bot, channel)
        await self.look(bot)
        await self.until(lambda: 'Echo: the daily one' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.assertEqual((self.sent(), self.sent('the daily one')), (0, 1))
        daily['next'] = time.time() - 2 * clock.WAIT  # Too late, for example after a long task
        bot.talks[channel].driver.active = True
        await self.look(bot)
        self.assertGreater(daily['next'], time.time())
        bot.talks[channel].driver.active = False
        # After a day without the computer, one missed run follows.
        hourly['next'] = time.time() - 86400
        for _ in range(3):
            await self.look(bot)
            await self.quiet(bot, channel)
        self.assertEqual(self.sent(), 1)

    async def test_restart_close_and_delete(self):
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel)
        identity = bot.store.state['channels'][channel]['id']
        await self.end(bot)
        bot = await self.begin()
        timer, = bot.store.state['timers']['claude:' + identity]
        await self.due(bot, timer)
        await self.until(lambda: self.sent() == 1)
        await self.quiet(bot, channel)
        # A run that waited in the queue of a stopped bot is dropped.
        bot.talks[channel].pending['1'] = dict(content='check it', attachments=[], at=time.time(), state='queued', timer=timer['id'])
        bot.set_aside()
        self.assertFalse(bot.talks[channel].pending)
        # The channel does not expire while a timer runs, and the timer waits while there is none.
        record = bot.store.state['channels'][channel]
        record['used'] = time.time() - 30 * 86400
        await bot.sweep()
        self.assertIn(channel, bot.store.state['channels'])
        await bot.remove_channel(channel)
        await self.due(bot, timer)
        self.assertEqual(timer['skipped'][0], 'the channel is closed')
        channel, _ = await bot.open_channel('claude', str(self.project), 'work', identity=identity)
        await self.due(bot, timer)
        await self.until(lambda: self.sent() == 2)
        await self.quiet(bot, channel)
        (self.data / 'discord' / f'deleted-claude-{identity}').touch(mode=0o600)
        await bot.removed_items()
        self.assertFalse(bot.store.state['timers'])

    async def test_failures_pause(self):
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel)
        await bot.talks[channel].close()
        no = module.DriverError('The image is missing')
        for case, side_effect in (('before', [no] * 3), ('after', [None, no] * 3)):
            with self.subTest(case), mock.patch.object(bot.talks[channel], 'ensure', side_effect=side_effect):
                timer.pop('paused', None)
                timer['failures'] = 0
                before = sum('Timer paused' in text for text in self.discord.texts(channel))
                for number in range(3):
                    self.assertFalse(timer.get('paused'))
                    await self.due(bot, timer)
                    await self.until(lambda: timer['failures'] == number + 1)
                    self.assertGreater(timer['next'], time.time() + 3000)  # Never in a tight loop
                await self.until(lambda: sum('Timer paused' in text for text in self.discord.texts(channel)) == before + 1)
                self.assertTrue(timer['paused'])
                self.assertFalse(self.find(channel, 'Timer paused')['flags'] & module.SILENT)
        self.assertIn('The image is missing', self.find(channel, 'Timer paused')['content'])
        # A message that the assistant refuses is a failed run, too.
        timer.pop('paused')
        timer['failures'] = 0
        with mock.patch.object(conversation.ClaudeDriver, 'deliver', side_effect=module.RpcRefused('No')):
            for number in range(3):
                await self.quiet(bot, channel)
                await self.due(bot, timer)
                await self.until(lambda: timer['failures'] == number + 1)
        self.assertTrue(timer['paused'])

    async def test_a_closed_ssh_terminal_pauses(self):
        """Only the owner can decide to go on without the connection."""
        bot, channel = await self.start()
        for case, effect in (('before', [module.Busy(dict(holder='terminal', missing=True))]), ('after', [None, module.Busy(dict(holder='terminal', closed=True))])):
            with self.subTest(case), mock.patch.object(bot.talks[channel], 'ensure', side_effect=effect):
                timer, _ = await self.add(bot, channel)
                await self.due(bot, timer)
                await self.until(lambda: timer.get('paused'))
                await self.until(lambda: self.find(channel, 'choose how to go on'))
                self.assertFalse(self.find(channel, 'choose how to go on')['flags'] & module.SILENT)
                self.assertFalse(bot.talks[channel].pending)
                self.assertGreater(timer['next'], time.time() + 3000)
                bot.store.state['timers'].clear()

    async def test_never_answers_a_question(self):
        """A question can appear while Discord still posts the text of the timer."""
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel)
        post, held = bot.post, asyncio.Event()

        async def slow(where, content, **options):
            if 'Timer' in str(options.get('embeds')):
                await held.wait()
            return await post(where, content, **options)
        bot.post = slow
        await self.due(bot, timer)
        await self.until(lambda: any(entry.get('timer') for entry in bot.talks[channel].pending.values()))
        await bot.talks[channel].driver.prompt('question')  # For example after a background task
        await self.until(lambda: self.find(channel, 'Tea or coffee?'))
        held.set()
        await self.until(lambda: self.find(channel, 'Left out'))
        self.assertTrue(bot.open_question(channel))
        self.assertEqual((self.sent(), timer['skipped'][0]), (0, 'the assistant was busy'))
        self.discord.write(channel, 'Tea')
        await self.until(lambda: 'You chose Tea.' in self.discord.texts(channel))

    async def test_changes_during_the_start(self):
        bot, channel = await self.start()
        talk = bot.talks[channel]
        for change in ('delete', 'pause', 'offline', 'held'):
            with self.subTest(change):
                timer, _ = await self.add(bot, channel)
                before = self.sent()
                if change in ('delete', 'pause'):
                    async def ensure():
                        self.discord.press(channel, f'timer:{change}:' + timer['id'])
                        await self.until(lambda: timer.get('paused') or timer not in next(iter(bot.store.state['timers'].values())))
                    with mock.patch.object(talk, 'ensure', ensure):
                        await self.due(bot, timer)
                elif change == 'offline':
                    with mock.patch.object(bot.gateway, 'connected', False):
                        await self.due(bot, timer)
                    self.assertLess(timer['next'], time.time())  # It runs once Discord is back.
                    await self.look(bot)
                    await self.until(lambda: self.sent() == before + 1)
                else:  # A message that only waits for the owner blocks nothing.
                    talk.pending['5'] = dict(content='old', attachments=[], at=time.time(), state='held')
                    await self.due(bot, timer)
                    await self.until(lambda: self.sent() == before + 1)
                    talk.pending.pop('5')
                await self.quiet(bot, channel)
                self.assertEqual(self.sent(), before + (change in ('offline', 'held')))
                bot.store.state['timers'].clear()

    async def test_archived_and_damaged(self):
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel, words=f'use {SECRET}')
        key = next(iter(bot.store.state['timers']))
        call = self.discord.interact(2, dict(name='timer'), channel)
        await self.until(lambda: self.answer(call))
        self.assertNotIn(SECRET, str(self.answer(call)))
        await self.until(lambda: bot.gateway.connected and not bot.occupied(channel))
        self.discord.interact(2, dict(name='archive'), channel)
        await self.until(lambda: channel not in bot.store.state['channels'], 20)
        self.assertEqual(bot.store.state['timers'][key], [timer])
        for damaged in (dict(timer, next='soon'), dict(timer, every=0), dict(timer, every=None), 'x', dict(id='1', text='x', next=1, at=[25, 0], days=[1])):
            bot.store.state['timers'][key].append(damaged)
        bot.store.state['timers']['claude:broken'] = 5
        await self.end(bot)
        bot = await self.begin()
        self.assertEqual(bot.store.state['timers'], {key: [timer]})
        # The clock was set back after a wrong date.
        timer, = bot.store.state['timers'][key]
        timer['next'] = time.time() + 90 * 86400
        self.assertFalse(clock.due(timer, time.time()))
        self.assertLess(timer['next'], time.time() + 3601)

    async def test_news_after_a_slow_end(self):
        """The end of a turn can come some seconds after its last words."""
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel, words='later nothing', notify='news')
        await self.due(bot, timer)
        await self.until(lambda: 'NOTHING NEW' in self.discord.texts(channel), 12)
        await self.quiet(bot, channel)
        self.assertFalse(self.find(channel, 'Finished'))
        self.assertTrue(self.find(channel, 'NOTHING NEW')['flags'] & module.SILENT)

    async def test_controls(self):
        bot, channel = await self.start()
        for when, words, error in (('5m', 'x', '10 minutes'), ('soon', 'x', 'Write an interval'), ('1h', '', 'Add the text'), ('1h', '/compact', 'plain text')):
            timer, reply = await self.add(bot, channel, when, words)
            self.assertIsNone(timer)
            self.assertIn(error, reply)
        for words in ('first', 'second'):
            await self.add(bot, channel, words=words)
        timers = next(iter(bot.store.state['timers'].values()))
        call = self.discord.interact(2, dict(name='timer'), channel)
        await self.until(lambda: self.answer(call))
        self.assertIn('first', str(self.answer(call)))
        call = self.discord.press(channel, 'timer:show', [timers[0]['id']])
        await self.until(lambda: self.answer(call))
        self.assertIn('Pause', str(self.answer(call)))
        for action, paused in (('pause', True), ('resume', None)):
            call = self.discord.press(channel, f'timer:{action}:' + timers[0]['id'])
            await self.until(lambda: self.answer(call))
            self.assertEqual(timers[0].get('paused'), paused)
        self.discord.press(channel, 'timer:delete:' + timers[0]['id'])
        await self.until(lambda: len(timers) == 1)
        self.assertEqual(timers[0]['text'], 'second')
        self.discord.submit(channel, 'timerform', dict(when='weekdays 8:30', text='third', news='yes'))
        await self.until(lambda: len(timers) == 2)
        self.assertEqual((timers[1]['days'], timers[1]['at'], timers[1]['quiet']), ([0, 1, 2, 3, 4], [8, 30], True))
        for _ in range(clock.MOST):
            _, reply = await self.add(bot, channel)
        self.assertIn('Delete one first', reply)
        self.assertEqual(len(timers), clock.MOST)

    async def test_never_takes_a_terminal(self):
        bot, channel = await self.start()
        timer, _ = await self.add(bot, channel)
        identity = bot.store.state['channels'][channel]['id']
        await bot.talks[channel].close()
        self.launch(conversation=identity)
        await self.due(bot, timer)
        self.assertEqual(timer['skipped'][0], 'open on the computer')
        self.assertFalse(self.find(channel, 'Take over'))
        self.assertFalse(bot.talks[channel].pending)
        self.assertEqual(self.sent(), 0)

    async def test_times(self):
        now = module.datetime.datetime(2026, 12, 29, 7, 0).timestamp()  # A Tuesday
        for words, meaning, due in (
                ('30m', 'every 30 minutes', '29 07:30'), ('every hour', 'every hour', '29 08:00'), ('2 days', 'every 2 days', '31 07:00'),
                ('8:00', 'every day at 8:00', '29 08:00'), ('7:00', 'every day at 7:00', '30 07:00'), ('Weekdays 8:30', 'on weekdays at 8:30', '29 08:30'),
                ('mon, thu 6 pm', 'Monday, Thursday at 18:00', '31 18:00'), ('every weekend 9:00', 'Saturday, Sunday at 9:00', '02 09:00'), ('every monday and friday at 9.15', 'Monday, Friday at 9:15', '01 09:15'),
                ('12 am', 'every day at 0:00', '30 00:00')):
            timer = clock.parse(words)
            self.assertEqual(clock.describe(timer), meaning)
            self.assertEqual(clock.title(timer), meaning[0].upper() + meaning[1:])
            self.assertTrue(clock.valid(dict(timer, id='1', text='x', next=now)))
            self.assertEqual(module.datetime.datetime.fromtimestamp(clock.following(timer, now)).strftime('%d %H:%M'), due, words)
        for words in ('', 'hour', '8', '25:00', '13 pm', 't 8:00', 'tomorrow 8:00', '9m', '99 days', '0h', 'mon-fri 8:00'):
            with self.assertRaises(ValueError, msg=words):
                clock.parse(words)
        self.addCleanup(time.tzset)
        self.enterContext(mock.patch.dict(os.environ, TZ='America/Denver'))
        time.tzset()
        night = module.datetime.datetime(2027, 3, 13, 9, 0).timestamp()  # The clocks change in the following night.
        self.assertEqual(clock.following(clock.parse('8:00'), night) - night, 22 * 3600)


class Files(Case):
    """Files in both directions. A stand-in for docker runs the real programs with other folders."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.scratch, self.added, self.inbox = self.home / 'scratch', self.home / 'added', self.home / 'inbox'
        for folder in (self.scratch, self.added, self.home / 'program'):
            folder.mkdir()
        (self.home / 'token').write_text('github-token-value\n')
        folders = {'/workspace/main': self.project, '/workspace/cx-external': self.added, '/tmp/': f'{self.scratch}/',
                   '/cx-github-token': self.home / 'token', '/workspace/.claude/discord-files': self.inbox}
        docker = self.home / 'program' / 'docker'
        docker.write_text(f'#!{sys.executable} -IS\n' + textwrap.dedent(f"""\
            import json, os, re, sys
            assert sys.argv[1:3] == ['exec', '-i'] and sys.argv[3].startswith('cx-') and sys.argv[5:7] == ['-I', '-c']
            folders = {json.dumps({key: str(value) for key, value in folders.items()})}
            values = [re.sub('|'.join(map(re.escape, folders)), lambda found: folders[found[0]], value) if not value.startswith({str(self.home)!r}) else value for value in sys.argv[7:]]
            os.environ['EXAMPLE_API_KEY'] = 'value-from-the-container'
            os.execv(sys.executable, [sys.executable, '-I', '-c', *values])
            """))
        docker.chmod(0o755)
        self.enterContext(mock.patch.dict(os.environ, PATH=f'{docker.parent}:{os.environ["PATH"]}'))
        self.enterContext(mock.patch.object(module, 'session_container', return_value='cx-1-1'))
        self.enterContext(mock.patch.object(module.files, 'INBOX', str(self.inbox)))

    def sent(self, channel):
        return {name: data for message in self.discord.messages[channel] for name, data in message.get('files', {}).items()}

    async def test_an_assistant_sends_files(self):
        picture = bytes(range(256)) * 40
        (self.project / 'out').mkdir()
        (self.project / 'out' / 'plot.png').write_bytes(picture)
        (self.scratch / 'my report.txt').write_text('ünï')
        (self.added / 'data.csv').write_text('a,b\n')
        bot = await self.begin()
        for agent in ('claude', 'codex'):
            channel = await self.talk(bot, f'Files, {agent}:\n[[file: out/plot.png]]\n- `[[file: /tmp/my report.txt]]`\n[[file: /workspace/cx-external/data.csv]]\n[[file: out/plot.png]]', agent=agent)
            await self.until(lambda: len(self.sent(channel)) == 3)
            self.assertEqual(self.sent(channel), {'plot.png': picture, 'my_report.txt': 'ünï'.encode(), 'data.csv': b'a,b\n'})
            reply = self.find(channel, f'Echo: Files, {agent}:')
            self.assertNotIn('[[file', reply['content'])
            # The words notify, and the files follow in one silent message.
            message = next(m for m in self.discord.messages[channel] if m.get('files'))
            self.assertEqual([bool(m['flags'] & module.SILENT) for m in (reply, message)], [False, True])
            self.assertNotIn('Not sent', str(self.discord.texts(channel)))
        # The record follows the message.
        names = lambda: [line['names'] for line in map(json.loads, (self.data / 'discord' / 'audit.jsonl').read_text().splitlines()) if line['action'] == 'files']
        await self.until(lambda: len(names()) == 2)
        self.assertEqual(names(), [['plot.png', 'my report.txt', 'data.csv']] * 2)

    async def test_only_harmless_files_leave(self):
        outside = self.home / 'outside.txt'
        outside.write_text('private')
        write = lambda name, content: (self.project / name).write_bytes(content)
        (self.project / 'link.txt').symlink_to(outside)
        (self.project / 'folder').symlink_to(self.home)
        (self.project / 'sub').mkdir()
        os.mkfifo(self.project / 'pipe')
        os.link(self.home / 'token', self.project / 'linked')
        write('.env', b'A=1')
        write('.env.example', b'A=')
        write('server.key', b'x')
        write('known.txt', b'xx' + SECRET.encode())
        write('github.txt', b'\0github-token-value')
        write('container.bin', b'\0value-from-the-container')
        write('shaped.md', b'use ghp_' + b'a' * 36)
        write('latin.log', b'caf\xe9 ghp_' + b'a' * 36)  # One byte that is not UTF-8
        write('wide.txt', ('use ghp_' + 'a' * 36).encode('utf-16'))
        write('prod.env', b'A=1')
        write('empty.txt', b'')
        write('big.bin', b'x' * 2000)
        write('ok.txt', b'fine')
        reasons = {'link.txt': 'outside', 'folder/outside.txt': 'outside', '../outside.txt': 'outside', str(outside): 'outside', 'sub': 'folder', 'pipe': 'cannot be read',
                   'linked': 'passwords', '.env': 'passwords', 'server.key': 'passwords', 'github.txt': 'password or token',
                   'container.bin': 'password or token', 'shaped.md': 'password or token', 'latin.log': 'password or token', 'wide.txt': 'password or token', 'prod.env': 'passwords', 'empty.txt': 'empty', 'big.bin': 'at most', 'none.txt': 'not exist'}
        bot = await self.begin()
        bot.file_limit = 1000
        for path, reason in reasons.items():
            with self.subTest(path=path):
                with self.assertRaisesRegex(module.files.Refused, reason):
                    name, data = await module.files.fetch('cx-1-1', path, bot.file_limit)
                    if not data:
                        raise module.files.Refused('It is empty.')
        self.assertEqual(await module.files.fetch('cx-1-1', '.env.example', 1000), ('.env.example', b'A='))
        # One good file still arrives, and the owner reads why the others do not.
        channel = await self.talk(bot, 'Mixed\n[[file: ok.txt]]\n[[file: known.txt]]\n[[file: empty.txt]]\n[[file: big.bin]]\n[[file: link.txt]]')
        note = await self.until(lambda: self.find(channel, 'Not sent'))
        self.assertEqual(self.sent(channel), {'ok.txt': b'fine'})
        for words in ('known.txt: It contains a password', 'empty.txt: It is empty', 'big.bin: It has 0.0 MB', 'link.txt: It is outside'):
            self.assertIn(words, note['content'].replace('\\', ''))
        self.assertNotIn('private', str(self.discord.texts(channel)))
        # Too many, too large together, and a refusal of Discord.
        for number in range(12):
            write(f'n{number}.txt', b'y' * 400)
        channel = await self.talk(bot, 'Many\n' + '\n'.join(f'[[file: n{number}.txt]]' for number in range(12)))
        await self.until(lambda: self.find(channel, '2 more'))
        self.assertEqual(len(self.sent(channel)), 10)
        self.assertEqual([len(m['files']) for m in self.discord.messages[channel] if m.get('files')], [2] * 5)
        channel = await self.talk(bot, 'plain')
        await self.quiet(bot, channel)
        talk = bot.talks[channel]
        self.discord.failures[f'POST /channels/{channel}/messages'] = [413]
        await talk._send_files(talk.driver, ['ok.txt'], True)
        self.assertIn('ok.txt: Discord refused it', self.find(channel, 'Not sent')['content'].replace('\\', ''))
        # A name that is no UTF-8 neither stops the bot nor the reply.
        os.symlink(os.fsencode(self.project) + b'/bericht-\xfc.txt', self.project / 'bericht.txt')
        (Path(os.fsdecode(os.fsencode(self.project) + b'/bericht-\xfc.txt'))).write_bytes(b'fine')
        self.discord.write(channel, 'odd\n[[file: bericht.txt]]')
        await self.until(lambda: any(name.startswith('bericht-') for name in self.sent(channel)))
        await self.quiet(bot, channel)
        # Discord cannot be reached: the files are given up, and the conversation goes on.
        with mock.patch.object(module, 'PATIENCE', 0):
            self.discord.failures[f'POST /channels/{channel}/messages'] = [503] * 5
            await talk._send_files(talk.driver, ['ok.txt'], True)
        self.assertIn('could not be reached', str(self.discord.texts(channel)))
        # The session has ended in the meantime.
        with mock.patch.object(module, 'session_container', return_value=None):
            await talk._send_files(talk.driver, ['ok.txt'], True)
        await self.until(lambda: self.find(channel, 'not open any more'))
        # A larger server takes larger files.
        for tier, limit in ((1, module.files.SMALL), (3, module.files.LARGE)):
            await bot.event('GUILD_CREATE', dict(id=GUILD, premium_tier=tier))
            self.assertEqual(bot.file_limit, limit)

    async def test_long_text_files_reach_an_open_claude_session(self):
        await Handover.shared_claude(self)
        self.enterContext(mock.patch.object(module.sessions.OpenClaude, 'limits', mock.AsyncMock(return_value=[])))

        async def give(words, *given):
            bodies = iter([body for _, body in given])
            self.bot.download = mock.AsyncMock(side_effect=lambda *_: next(bodies))
            self.discord.write(self.channel, words, attachments=[dict(filename=name, content_type='text/plain', url='https://cdn.discordapp.com/x', size=len(body)) for name, body in given])
            await self.until(lambda: self.path.exists() or self.find(self.channel, 'cannot go into') or self.find(self.channel, 'could not save'), 6)
            for _ in range(6):
                self.term.tick()
            prompt = self.term.prompts[-1]
            self.term.hook('Stop')
            await self.quiet(self.bot, self.channel)
            return prompt
        saved = lambda prompt: [Path(path).read_bytes() for path in re.findall(rf'{re.escape(str(self.inbox))}/\S+', prompt)]
        # A short one stands in the message, also with Windows line ends.
        self.assertIn('```\none\ntwo\n```', await give('look', ('a.txt', b'one\r\ntwo')))
        self.assertFalse(self.inbox.exists())
        table = b'a\tb\r\n' * 3
        large = ('zeile ü ' * 60000).encode()
        self.assertTrue(400000 < len(large) < 512 * 1024 + 80000)
        prompt = await give('compare', ('table.tsv', table), ('large log.txt', large[:500000]))
        self.assertTrue(prompt.startswith('compare'))
        self.assertIn('Attached file "table.tsv": CX saved it as', prompt)
        self.assertEqual(saved(prompt), [table, large[:500000]])
        self.assertLess(len(prompt), 800)
        # Discord turns a long message into a file. It stays the owner's message.
        long = '/not a command ' + 'word ' * 20000
        prompt = await give('', ('message.txt', long.encode()))
        self.assertIn('It is my message to you', prompt)
        self.assertEqual(saved(prompt), [long.strip().encode()])
        self.assertEqual(sorted({oct(path.stat().st_mode & 0o777) for path in self.inbox.iterdir()}), ['0o600'])
        # The terminal closes while the file is being saved. The message is not lost in a dead queue.
        async def closing(*_, **__):
            driver.closing = True
            return 0, f'{self.inbox}/x.txt'.encode()
        driver = self.talk.driver
        with mock.patch.object(module.files, 'run', closing), self.assertRaisesRegex(conversation.RpcRefused, 'was closed'):
            await driver.prompt('look', files=[('t.tsv', 'a\tb')])
        driver.closing = False
        self.assertFalse(driver.queue)
        # Without the copy, nothing is sent.
        before = len(self.term.prompts)
        with mock.patch.object(module.files, 'run', mock.AsyncMock(return_value=(1, b''))):
            self.bot.download = mock.AsyncMock(return_value=table)
            self.discord.write(self.channel, 'again', attachments=[dict(filename='t.tsv', content_type='text/plain', url='https://cdn.discordapp.com/x', size=9)])
            await self.until(lambda: self.find(self.channel, 'could not save'))
        self.assertEqual(len(self.term.prompts), before)

    async def test_file_lines_in_text(self):
        split, mention = module.files.split, module.files.mention
        self.assertEqual(split('a\n\n[[file: x y.txt]]\n\nb'), ('a\n\nb', ['x y.txt']))
        started = time.monotonic()
        module.redact('eyJabcdefghij-' * 6000)  # Text that looks like the start of a token again and again
        self.assertLess(time.monotonic() - started, 3)
        for words in ('see [[file: x]] there', '```\n[[file: x]]\n```', '~~~~\n```\n[[file: x]]\n~~~~', '[[file: ]]', '[[files: x]]'):
            self.assertEqual(split(words), (words, []))
        self.assertEqual(split('```\ncode\n```\n**[[file: x]]**'), ('```\ncode\n```', ['x']))
        self.assertEqual(mention('Here:\n[[file: /workspace/main/a/b.pdf]]'), 'Here:\n📎 b.pdf')
        self.assertEqual(mention('[[file: a]]'), '📎 a')


class SmallPoints(Case):
    async def test_answer_before_the_card(self):
        """The owner reads the question on the computer and types faster than Discord shows it."""
        bot = await self.begin()
        channel = await self.talk(bot, 'question')
        await self.until(lambda: self.find(channel, 'Tea or coffee?'))
        await self.quiet_after(bot, channel, 'Tea')
        post, held = bot.post, asyncio.Event()

        async def slow(where, content, **options):
            if 'Tea or coffee?' in content:
                await held.wait()
            return await post(where, content, **options)
        bot.post = slow
        self.discord.write(channel, 'another question')
        await self.until(lambda: any(not card['closed'] for card in bot.cards.values()))
        self.discord.write(channel, 'Coffee')
        await self.until(lambda: not bot.cards)
        held.set()
        await self.until(lambda: 'You chose Coffee.' in self.discord.texts(channel))
        card = await self.until(lambda: next((m for m in self.discord.messages[channel] if '✅ Coffee' in m['content']), None))
        self.assertFalse(self.discord.buttons(card))

    async def quiet_after(self, bot, channel, words):
        self.discord.write(channel, words)
        await self.until(lambda: f'You chose {words}.' in self.discord.texts(channel))
        await self.quiet(bot, channel)

    async def test_killed_terminal(self):
        root, now = self.data / 'conversations', time.time()
        self.enterContext(mock.patch.object(conversation, 'boot_time', return_value=now - 90000))
        self.launch(started=int(now) - 50)
        killed, start = self.launch(pid=4194000, started=int(now) - 4000, agent='codex')
        note = root / f'launch-{killed}-{start}.json'
        found = lambda: next(item for item in conversation.launches(root) if item['pid'] == killed)
        self.assertGreater(found()['until'], now + 86400)
        seen = conversation.close_notes(root, {}, now)
        self.assertEqual(list(seen), [note.name])  # Never one that runs
        seen = conversation.close_notes(root, seen, now + 200)
        self.assertIsNone(json.loads(note.read_text())['ended'])  # Its container can still be ending.
        conversation.close_notes(root, seen, now + 300)
        self.assertEqual((found()['until'], found()['known'], found()['running']), (now + 300, True, False))
        self.assertEqual(note.stat().st_mode & 0o777, 0o600)
        self.assertFalse(conversation.close_notes(root, {}, now + 400))
        self.assertFalse(list(root.glob('.launch*')))
        self.assertIsNone(conversation.match_launch(conversation.launches(root), 'codex', now + 900))
        # A restart of the computer ended this one long before the bot saw it.
        lost, start = self.launch(pid=4194001, started=int(now) - 9000, agent='codex')
        with mock.patch.object(conversation, 'boot_time', return_value=now - 5000):
            before = next(item['until'] for item in conversation.launches(root) if item['pid'] == lost)
            conversation.close_notes(root, conversation.close_notes(root, {}, now), now + 300)
            after = next(item['until'] for item in conversation.launches(root) if item['pid'] == lost)
        self.assertEqual((before, after), (now - 5000, now - 5000))


class Parts(unittest.TestCase):
    def test_screen_keeps_vowel_signs(self):
        view = screen.Pane(20, 4, lambda data: None)
        for words in ('नमस्ते हिंदी', 'தமிழ் சொல்', '日本 नि', 'e\u0301 ❤️ ok'):
            view.feed(('\x1b[2J\x1b[H' + words).encode())
            self.assertEqual(view.screen.display[0].rstrip().replace('\ufe0f', ''), module.text.re.sub('\ufe0f', '', words.replace('e\u0301', 'é')))
        words = 'काम पूरा हो गया'  # The painted row keeps its right end, too.
        view = screen.Pane(10, 3, lambda data: None)
        view.feed(words.encode())
        painter = SimpleNamespace(columns=10, style=lambda char: '')
        rows = ''.join(re.sub('\x1b\\[[0-9;]*m', '', screen.SessionDisplay.row(painter, view.screen, y)).rstrip(' ') for y in range(2))
        self.assertEqual(rows.replace(' ', ''), words.replace(' ', ''))
        view = screen.Pane(20, 4, lambda data: None)
        view.feed(('\x1b[2J\x1b[H' + 'x' * 19 + 'नि|').encode())  # At the edge of the screen
        self.assertEqual([line.rstrip() for line in view.screen.display[:2]], ['x' * 19 + 'नि', '|'])
        view.feed(('\x1b[2J\x1b[H' + 'ि' * 5 + 'न' + 'ि' * 50).encode())
        self.assertLessEqual(len(view.screen.display[0].rstrip()), 40)

    def test_open_codex_option_routing_and_startup_failure(self):
        common = ['-s', 'read-only', '--model=m', '-aon-request', '-C', '/workspace', '-i', 'image name',
                  '--no-alt-screen', 'resume', 'id', '--', '-c', 'literal']
        config = ['-c', 'mcp_servers.cx_ssh.enabled=true', '--config=foo=1', '-cbar=2', '--enable', 'a', '--disable=b']
        key = 'sandbox_workspace_write.writable_roots='
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, CODEX_HOME=folder):
            Path(folder, 'config.toml').write_text('[sandbox_workspace_write]\nwritable_roots=["/base"]')
            args = [*config, '--add-dir', 'a b', '--add-dir=/base', *common]
            server, terminal, policy = relay.options(args)
            self.assertEqual(policy, dict(sandbox='read-only', approvalPolicy='on-request'))
            remote = [common[2], *common[4:]]
            self.assertEqual(terminal, remote)
            for command in ('resume', 'fork'):
                _, argv, launch_policy = relay.options([command, 'id', '--sandbox=read-only', '--ask-for-approval', 'on-request'])
                self.assertEqual(argv, [command, 'id'])
                self.assertEqual(launch_policy, policy)
            _, _, writable = relay.options(['-sworkspace-write', '--add-dir=/new', 'resume', 'id'])
            display = relay.Display(writable)
            result = dict(sandbox=dict(type='workspaceWrite', writableRoots=['/base', '/new']), approvalPolicy='on-request')
            display.verify_policy(result)
            with self.assertRaises(ValueError):
                display.verify_policy(dict(result, sandbox=dict(result['sandbox'], networkAccess=True)))
            with self.assertRaises(ValueError):
                display.verify_policy(dict(result, sandbox=dict(result['sandbox'], writableRoots=['/other'])))
            self.assertIsNone(relay.options(['--sandbox=invalid']))
            self.assertIsNone(relay.options(['--sandbox=read-only', '--ask-for-approval=invalid']))
            self.assertEqual(server, [*config, '-c', key + '["/base", "/workspace/a b"]'])
            server, terminal, _ = relay.options(['-sread-only', '-c' + key + '["/specified"]', '--add-dir=/foo'])
            self.assertEqual(server, ['-c', key + '["/specified", "/foo"]'])
            for arg in ('--profile=x', '-pwork', '--strict-config', '--search', '--remote', '--oss',
                        '--local-provider', '--no-daemon', '--cloud', '--worktree', '--version', '--help',
                        '--dangerously-bypass-hook-trust', 'exec', 'app-server', 'review', 'login', 'help'):
                self.assertIsNone(relay.options([arg]))
            with mock.patch.object(relay, 'ROOT', Path(folder) / 'session'), \
                    mock.patch.object(relay.subprocess, 'Popen', side_effect=OSError), \
                    mock.patch.object(relay.os, 'execvp') as launch:
                relay.launch(args)
                launch.assert_called_once_with('codex', ['codex', *args])
            root = Path(folder) / 'ready'
            child = mock.Mock()
            child.stdout.readline.return_value = b'ready\n'
            child.poll.return_value = None
            with mock.patch.object(relay, 'ROOT', root), \
                    mock.patch.object(relay.subprocess, 'Popen', return_value=child) as start, \
                    mock.patch.object(relay.select, 'select', return_value=([child.stdout], [], [])), \
                    mock.patch.object(relay.os, 'execvp', side_effect=SystemExit) as launch:
                with self.assertRaises(SystemExit):
                    relay.launch(args)
                self.assertEqual(start.call_args_list[0].args[0],
                                 ['codex', 'app-server', *relay.options(args)[0], '--listen', 'unix://' + str(root / 'server')])
                launch.assert_called_once_with('codex', ['codex', '--remote', 'unix://' + str(root / 'terminal'), *remote])

    def test_a_reused_process_id_is_not_a_terminal(self):
        with tempfile.TemporaryDirectory() as folder:
            def note(name, **values):
                (Path(folder) / f'launch-{name}.json').write_text(json.dumps(dict(dict(
                    agent='claude', project='/p', account='work', pid=os.getpid(), started=time.time(), conversation=None, ended=None), **values)))

            note('now')
            note('reused', started=time.time() - 9999)
            note('gone', pid=2 ** 22 + 1)
            note('ended', ended=time.time())
            note('before-the-restart', started=conversation.boot_time() - 1000, project='/old')
            (Path(folder) / 'launch-broken.json').write_text('{"agent": ')
            found = conversation.launches(folder)
            self.assertEqual((len(found), sum(item['running'] for item in found)), (5, 1))
            old = next(item for item in found if item['project'] == '/old')
            self.assertEqual(old['until'], conversation.boot_time())  # A restart ends every terminal.
            surely, possibly = conversation.terminals(found, 'claude', 'x', '/p', time.time() + 1, 0)
            self.assertEqual((len(surely), len(possibly)), (0, 1))
            self.assertEqual(conversation.terminals(found, 'claude', 'x', '/p', time.time() + 1, time.time())[1], [])
            self.assertEqual(conversation.terminals(found, 'claude', 'x', '/other', time.time() + 1, 0)[1], [])

    def test_only_the_own_container_is_ended(self):
        from cx_conversation import end_container
        with tempfile.TemporaryDirectory() as folder:
            docker = Path(folder) / 'docker'
            docker.write_text(f'#!/bin/sh\n[ "$1" = ps ] && printf "cx-1000-77\\ncx-5000-7\\nother-1000-7\\ncx-1000-7\\n"\necho "$*" >> {folder}/calls\n')
            docker.chmod(0o755)
            path, os.environ['PATH'] = os.environ['PATH'], folder + ':' + os.environ['PATH']
            try:
                self.assertTrue(end_container(7, 1010))
                self.assertFalse(end_container(7, 9000))
                self.assertFalse(end_container(8, 1000))
            finally:
                os.environ['PATH'] = path
            self.assertEqual([line for line in (Path(folder) / 'calls').read_text().splitlines() if line.startswith('stop')], ['stop -t 10 cx-1000-7'])

    def test_messages_fit_and_keep_code_blocks(self):
        sample = 'intro\n\n```py\n' + '\n'.join(f'x{i} = {i}' for i in range(150)) + '\n```\n\n' + 'word ' * 900
        parts, files = text.messages(sample)
        self.assertEqual(files, [])
        self.assertTrue(all(0 < len(part) <= 2000 and part.count('```') % 2 == 0 for part in parts))
        self.assertEqual(sum(part.count(' = ') for part in parts), 150)
        self.assertEqual(text.messages('word ' * 5000)[1][0][0], 'reply.md')
        self.assertEqual(text.messages('See `/workspace/main/src/a.py` and /workspace/main, not x/workspace/main/b')[0],
                         ['See `src/a.py` and /workspace/main, not x/workspace/main/b'])
        self.assertIn('Name  OK', text.messages('| Name | OK |\n|---|---|\n| a | yes |')[0][0])
        for given, shown in (('[docs](https://a.com/x)', '[docs](https://a.com/x)'), ('[github.com](https://github.com/a/b)', '[github.com](https://github.com/a/b)'),
                             ('[https://github.com](<https://evil.example>)', 'https://github.com (<https://evil.example>)'),
                             ('[github.com](https://evil.example/x "GitHub")', 'github.com (<https://evil.example/x>)')):
            self.assertEqual(text.messages(given)[0], [shown])
        self.assertIn('- **a**', text.messages('| Name | A long column title | Another long title here |\n|---|---|---|\n| a | yes | no |')[0][0])

    def test_names(self):
        self.assertEqual(text.slug("Fix: the Login Bug's 2nd Part!"), 'fix-the-login-bugs-2nd-part')
        self.assertEqual(text.slug('...'), 'conversation')
        self.assertEqual(text.title_from('fix-the-login-bug'), 'Fix the login bug')
        self.assertEqual(net.safe_name('../../etc/pass wd'), '_.._etc_pass_wd')

    def test_redaction_keeps_normal_words(self):
        plain = 'The tokenizer reads authors.md and sk-learn; commit 2432c8d5103941ce28887b6d0466b6a03865f0a4'
        self.assertEqual(redact(plain), plain)
        for value in ('github_pat_' + 'A1' * 20, 'sk-ant-' + 'x' * 40, 'AKIA' + 'A' * 16, 'eyJ' + 'a' * 20 + '.eyJ' + 'b' * 20 + '.' + 'c' * 20,
                      'M' + 'a' * 25 + '.' + 'b' * 6 + '.' + 'c' * 30, '-----BEGIN PRIVATE KEY-----\nabc'):
            self.assertEqual(redact(f'x {value} y').replace(' y', ''), 'x [redacted]')

    def test_conversation_lock_is_private_and_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            identity = str(uuid.uuid4())
            first, second = ConversationFile(folder, 'codex', identity), ConversationFile(folder, 'codex', identity)
            first.acquire('discord', '/project', 'work')
            self.assertEqual(first.path.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(Busy, 'in Discord'):
                second.acquire('terminal', '/project', 'work')
            first.release()
            self.assertEqual((second.locked(), second.read()['project']), (False, '/project'))
            first.path.unlink()
            first.path.symlink_to('/etc/hostname')
            with self.assertRaises(OSError):
                second.acquire('terminal', '/project', 'work')
        for bad in ('../x', 'x' * 36, identity.upper()):
            with self.assertRaises(ValueError):
                ConversationFile('/tmp', 'codex', bad)


class Commands(Case):
    """The cx discord commands as real processes."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.token = self.home / 'secret' / 'discord-token'
        self.token.parent.mkdir()
        self.environment = dict(PATH=os.environ['PATH'], HOME=str(self.home / 'user'), CX_TEST_HOME=str(self.home), CX_DISCORD_TOKEN_FILE=str(self.token),
                                CX_DISCORD_API=self.discord.base + '/api')
        (self.home / 'user').mkdir()
        # The service starts the launcher next to it, so give it the stand-in.
        program = self.home / 'program'
        (program / 'bin').mkdir(parents=True)
        for file in (ROOT / 'bin').glob('cx*discord*.py'):
            (program / 'bin' / file.name).write_bytes(file.read_bytes())
        for name in ('cx_conversation.py', 'cx_open_session.py', 'cx_workflows.py', 'cx_handoff.py', 'cx_scratch.py', 'cx_supervisor.py', 'cx_calls.py', 'cx_agent.py', 'cx_update.py'):
            (program / 'bin' / name).write_bytes((ROOT / 'bin' / name).read_bytes())
        (program / 'bin' / 'cx').write_text(f'#!/bin/sh\nexec {sys.executable} {ROOT}/tests/fixtures/discord-cx.py "$@"\n')
        (program / 'bin' / 'cx').chmod(0o755)
        (program / 'VERSION').write_text('9.9.9\n')
        (program / 'container').mkdir()
        (program / 'container' / 'cx-limits.json').write_bytes((ROOT / 'container' / 'cx-limits.json').read_bytes())
        (program / 'docs' / 'assets').mkdir(parents=True)
        for file in (ROOT / 'docs' / 'assets').glob('discord-*.png'):
            (program / 'docs' / 'assets' / file.name).write_bytes(file.read_bytes())
        docker = program / 'docker'
        docker.write_text('#!/bin/sh\n')
        docker.chmod(0o755)
        self.environment['PATH'] = f'{program}:' + self.environment['PATH']
        self.command = [sys.executable, '-B', str(program / 'bin' / 'cx-discord.py')]

    async def asyncTearDown(self):
        await self.cx('stop')
        await super().asyncTearDown()

    async def cx(self, name, *arguments):
        process = await asyncio.create_subprocess_exec(*self.command, name, str(self.data), *map(str, arguments), env=self.environment,
                                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = (await asyncio.wait_for(process.communicate(), 60))[0].decode()
        return process.returncode, output

    async def test_join_setting(self):
        module.Store(self.data / 'discord').write('config.json', self.config)
        self.assertIn('on', (await self.cx('join'))[1])
        for value in ('off', 'on'):
            self.assertIn(value, (await self.cx('join', value))[1])
            self.assertEqual(json.loads((self.data / 'discord/config.json').read_text())['join'], value == 'on')
        self.assertNotEqual((await self.cx('join', 'invalid'))[0], 0)

    async def type(self, *answers):
        """Run setup in a terminal and answer its questions."""
        import pty
        main, side = pty.openpty()
        process = await asyncio.create_subprocess_exec(*self.command, 'setup', str(self.data), env=self.environment, cwd=self.project,
                                                       stdin=side, stdout=side, stderr=side, start_new_session=True)
        os.close(side)
        shown = b''
        os.set_blocking(main, False)
        answers = list(answers)
        end = time.monotonic() + 30
        while time.monotonic() < end:
            try:
                shown += os.read(main, 65536)
            except BlockingIOError:
                if process.returncode is not None:
                    break
                await asyncio.sleep(.05)
            except OSError:
                break
            if answers and answers[0][0] in shown.decode('utf-8', 'replace'):
                question, reply = answers.pop(0)
                if callable(reply):
                    reply = reply()
                shown += b'<' + question.encode() + b'>'
                os.write(main, reply.encode() + b'\n')
        os.close(main)
        return await asyncio.wait_for(process.wait(), 10), shown.decode('utf-8', 'replace')

    async def test_the_service_goes_on_with_a_new_version(self):
        self.token.write_text(TOKEN)
        self.token.chmod(0o600)
        module.Store(self.data / 'discord').write('config.json', self.config)
        self.environment.update(CX_RENEW_LOOK='.3', CX_IMAGE='test/image')
        code, shown = await self.cx('start')
        self.assertEqual(code, 0, shown)
        program = Path(self.command[2]).parents[1]
        state = lambda: json.loads((self.data / 'discord' / 'service.lock').read_text() or '{}')
        before = (await self.cx('status'))[1]
        self.assertIn('cx 9.9.9', before)
        (program / 'VERSION').write_text('9.9.10\n')
        await asyncio.sleep(1.5)
        self.assertEqual(state()['version'], '9.9.9')  # The installation is not complete before its note.
        self.assertIn('It starts again by itself', (await self.cx('status'))[1])
        module.cx_update.write(self.data / 'installed.json', dict(program=str(program.resolve()), version='9.9.10', image='test/image', id=None, at=time.time()))
        await self.until(lambda: state().get('version') == '9.9.10', 30)
        for _ in range(100):
            after = (await self.cx('status'))[1]
            if 'Connected (cx 9.9.10' in after:
                break
            await asyncio.sleep(.2)
        process = lambda shown: re.search(r'process (\d+)', shown)[1]
        self.assertEqual(process(after), process(before), after)
        self.assertIn('starts again with the new version', (await self.cx('logs'))[1])

    async def test_legacy_status_prefers_startup_version(self):
        root = self.data / 'discord'
        root.mkdir()
        (root / 'service.log').write_text('cx 1.2.3 bot starts with 1 project(s)\n')

        async def legacy(reader, writer):
            await reader.readline()
            state = dict(connected=True, ready=True, channels=0, working=0, projects=[], pid=123,
                         version='9.9.9', conversations=0, hidden=0)
            writer.write(json.dumps(state).encode() + b'\n')
            await writer.drain()
            writer.close()

        descriptor = os.open(root, os.O_DIRECTORY)
        try:
            async with await asyncio.start_unix_server(legacy, f'/proc/self/fd/{descriptor}/control.sock'):
                code, shown = await self.cx('status')
                self.assertEqual(code, 0, shown)
                self.assertIn('running cx 1.2.3, build unknown', shown)
                self.assertIn('Installed cx 9.9.9', shown)
                self.assertIn('cx discord stop followed by cx discord start', shown)
        finally:
            os.close(descriptor)

    async def test_legacy_install_warning_is_local_and_nonblocking(self):
        root = self.data / 'discord'
        root.mkdir()
        (root / 'service.log').write_text('cx 1.2.3 bot starts with 1 project(s)\n')
        with (root / 'service.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = await asyncio.to_thread(subprocess.run, ['bash', ROOT / 'install.sh', '--no-build'],
                                             env=dict(self.environment, CX_DATA_HOME=str(self.data)),
                                             capture_output=True, timeout=90, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('running cx 1.2.3', result.stdout)
            self.assertTrue(result.stdout.strip().endswith('cx discord stop followed by cx discord start.'))
        self.assertEqual(await self.cx('install_check'), (0, ''))

    async def test_setup_and_service(self):
        self.assertIn('Run: cx discord setup', (await self.cx('start'))[1])
        self.discord.permissions = 1 << 10
        code, shown = await self.type(('Bot token', 'wrong'), ('Discord does not accept', TOKEN), )
        self.assertEqual(code, 2, shown)
        self.assertIn('lacks permissions', shown)
        self.discord.permissions = (1 << 52) - 1
        code, shown = await self.type(('already saved', 'yes'), ('Set it up now', 'yes'), ('Name of the bot', 'my discord bot'), ('Use a name of', 'Helper'),
                                      ('Enter for the CX logo', ''), ('Project to use', str(self.project)), ('List their titles', 'no'))
        self.assertEqual(code, 0, shown)
        profile = self.discord.profile
        self.assertEqual(profile['username'], 'Helper')
        for part, size in (('avatar', (512, 512)), ('icon', (512, 512)), ('banner', (1500, 600))):
            kind, data = profile[part].split(',')
            self.assertEqual(kind, 'data:image/png;base64')
            self.assertEqual(struct.unpack('>II', base64.b64decode(data)[16:24]), size)
        self.assertIn('on your phone', profile['description'])
        self.assertNotIn(TOKEN, shown)
        config = json.loads((self.data / 'discord' / 'config.json').read_text())
        self.assertEqual((config['guild'], config['owner'], config['unknown'], config['projects'][0]['path']), (GUILD, OWNER, False, str(self.project)))
        self.assertEqual({oct(p.stat().st_mode & 0o777) for p in (self.token, self.data / 'discord' / 'config.json')}, {'0o600'})

        self.rows(dict(id=self.ONE, name='Private Title'), dict(id=self.TWO, name='Unknown Title'))
        self.known(self.ONE, self.home / 'unadded folder').release()
        code, shown = await self.cx('start')
        self.assertEqual((code, 'is running' in shown), (0, True), shown)
        await self.until(lambda: 'unadded projects' in str(self.discord.messages))
        self.assertNotIn('Private Title', str(self.discord.messages))
        self.assertNotIn('unadded folder', str(self.discord.messages))
        self.assertIn('already running', (await self.cx('start'))[1])
        self.assertIn('already runs', (await self.cx('run'))[1])
        code, shown = await self.cx('status')
        self.assertEqual(code, 0)
        self.assertRegex(shown, r'Connected \(cx 9\.9\.9, process \d+\)')
        self.assertNotIn('outdated', shown)
        self.assertIn('cx discord add PROJECT', shown)
        self.assertIn(str(self.home / 'unadded folder'), shown)
        self.assertIn('open once from Sessions', shown)
        self.assertEqual(await self.cx('install_check'), (0, ''))
        program = self.home / 'program'
        for source, change, expected in ((program / 'VERSION', '10.0.0', '10.0.0'),
                                         (program / 'bin/cx_discord_text.py', '# different build', '9.9.9')):
            before = source.read_text()
            source.write_text(change if source.name == 'VERSION' else before + '\n' + change)
            for command in ('status', 'install_check'):
                code, warning = await self.cx(command)
                self.assertEqual(code, 0)
                self.assertIn('running cx 9.9.9', warning)
                self.assertIn('Installed cx ' + expected, warning)
            self.assertIn('It starts again by itself as soon as no conversation works', warning)
            source.write_text(before)
        pid = int(shown.split('process ')[1].split(')')[0])
        for part in ('cmdline', 'environ'):
            self.assertNotIn(TOKEN.encode(), Path(f'/proc/{pid}/{part}').read_bytes())
        self.assertEqual({oct(p.stat().st_mode & 0o777) for p in (self.data / 'discord').iterdir() if p.is_file()}, {'0o600'})

        other = self.home / 'other project'
        other.mkdir()
        self.assertEqual((await self.cx('add', other, '--name', 'second', '--agent', 'claude'))[0], 0)
        self.assertIn('second', (await self.cx('projects'))[1])
        self.assertIn('already used', (await self.cx('add', self.home / 'user', '--name', 'second'))[1] + (await self.cx('add', self.home / 'program', '--name', 'second'))[1])
        menu = json.loads((self.data / 'discord' / 'state.json').read_text())['menu']
        self.discord.submit(menu, 'start:2', dict(prompt='from the service', title=''))
        prompt = (await self.until(lambda: self.lines('prompts')))[0]
        self.assertEqual((prompt['project'], prompt['agent']), (str(other), 'claude'))
        channel = await self.until(lambda: next((c for c, texts in self.discord.messages.items() if self.find(c, 'Echo: from the service')), None))
        import cx_delete
        key = ('claude', prompt['id'])
        conversation = ConversationFile(self.data, *key)
        def preflight(action):
            with contextlib.ExitStack() as stack:
                cx_delete.metadata(self.data, [key], stack, set(), action)
        await self.until(lambda: not json.loads((self.data/'discord/state.json').read_text())['channels'][channel]['pending'])
        await asyncio.to_thread(preflight, 'check')
        self.assertTrue(conversation.locked())
        await asyncio.to_thread(preflight, 'close')
        self.assertFalse(conversation.locked())
        self.discord.write(channel, 'background')
        await self.until(lambda: self.find(channel, 'Still running in the background'))
        with self.assertRaisesRegex(ValueError, 'busy'):
            await asyncio.to_thread(preflight, 'close')
        self.assertTrue(conversation.locked())
        # A continuation command prepares launch arguments before release.
        # Check the final instructions actually handed to the new container.
        environment = dict(self.environment, CX_DATA_HOME=str(self.data))
        docker = self.home / 'program' / 'docker'
        docker.write_text('#!/bin/bash\nif [[ "$1" == image ]]; then echo 1; fi\n'
                          'if [[ "$1" == run ]]; then printf "%s\\n" "$@"; fi\n')
        async def launch(*args):
            result = await asyncio.to_thread(subprocess.run, ['bash', ROOT / 'bin/cx', *args], env=environment,
                                             capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout
        await launch('accounts', 'add', '--agent', 'claude', '--account', 'work', '--auth', 'subscription')
        args = await launch(other, '--agent', 'claude', '--account', 'work', '--', '--resume', prompt['id'])
        self.assertRegex(args, r'CX_SSH_INSTRUCTIONS=.*Ended 1 local background task')
        self.assertIn('--plugin-dir\n/cx-questions\n', args)
        self.assertFalse(list((self.data / 'conversations').glob('questions-*')))
        await self.until(lambda: self.find(channel, 'Ended 1 local background task'))
        # A Take over card remains usable even if the continuation command
        # runs again after the previous terminal released its lock.
        terminal = self.known(prompt['id'], other)
        try:
            self.discord.write(channel, 'wait for a decision')
            await self.until(lambda: self.find(channel, 'Your message is waiting'))
        finally:
            terminal.release()
        await launch(other, '--agent', 'claude', '--account', 'work', '--', '--resume', prompt['id'])
        leave = self.tap(channel, 'Your message is waiting', 'Leave it')
        response = await self.until(lambda: self.answer(leave))
        self.assertIn('Nothing was sent', response['data']['content'])
        self.assertFalse(any(p['prompt'] == 'wait for a decision' for p in self.lines('prompts')))
        self.assertFalse(ConversationFile(self.data, 'claude', prompt['id']).locked())
        self.assertIn('Removed', (await self.cx('remove', 'second'))[1])
        await self.until(lambda: channel not in self.discord.channels)

        # Removing works without Discord and without the bot. The channel follows later.
        self.discord.submit(menu, 'start:1', dict(prompt='one more', title=''))
        channel = await self.until(lambda: next((c for c in self.discord.messages if self.find(c, 'Echo: one more')), None))
        self.assertIn('Discord can no longer reach', (await self.cx('stop'))[1])
        self.assertIn('not running', (await self.cx('status'))[1])
        self.assertIn('when the bot is connected again', (await self.cx('remove', 'demo'))[1])
        file = self.data / 'discord' / 'config.json'  # An edited file does not get around the check.
        file.write_text(json.dumps(dict(json.loads(file.read_text()), projects=[dict(name='sneaky', path=str(self.token.parent))])))
        self.assertEqual((await self.cx('start'))[0], 0)
        self.assertNotIn(channel, self.discord.channels)
        self.assertIn('Projects: none', (await self.cx('status'))[1])
        self.assertIn('the bot has stopped', (await self.cx('logs'))[1])
        self.assertNotIn(TOKEN, (await self.cx('logs'))[1])

    async def test_appearance_can_change_later(self):
        self.token.write_text(TOKEN)
        self.token.chmod(0o600)
        photo, text_file = self.home / 'me.jpg', self.home / 'notes.png'
        photo.write_bytes(b'\xff\xd8\xff' + b'x' * 50)
        text_file.write_text('not a picture')
        self.assertEqual((await self.cx('appearance', '--picture', photo))[0], 0)
        self.assertTrue(self.discord.profile['avatar'].startswith('data:image/jpeg;base64,'))
        self.assertEqual((self.discord.profile['username'], self.discord.profile.get('banner')), ('New Bot', None))  # Only what was asked for.
        for arguments, words in ((('--picture', text_file), 'only PNG, JPG and GIF'), (('--picture', self.home / 'none.png'), 'Cannot read'),
                                 (('--name', 'x'), '2 to 32 characters'), (('--colour', 'red'), 'Usage')):
            code, shown = await self.cx('appearance', *arguments)
            self.assertEqual((code, words in shown), (2, True), shown)
        self.discord.failures['PATCH /users/@me'] = [400]
        code, shown = await self.cx('appearance', '--name', 'My Helper')
        self.assertIn("cx discord appearance --name 'My Helper'", shown)  # Without the CX picture.
        self.discord.failures['GET /users/@me'] = [500] * 20
        code, shown = await self.cx('appearance', '--name', 'My Helper')
        self.assertEqual((code, 'Traceback' in shown, 'did not answer' in shown), (2, False, True), shown)
        self.discord.failures.clear()
        self.discord.failures['PATCH /users/@me'] = [400]  # Such as too many name changes.
        code, shown = await self.cx('appearance')
        self.assertEqual(code, 2)
        self.assertIn('name: Discord error 400', shown)
        self.assertIn('on your phone', self.discord.profile['description'])  # The rest is applied.
        self.assertNotIn(TOKEN, shown)

    async def test_projects_that_hold_secrets_are_refused(self):
        (self.data / 'discord').mkdir(mode=0o700)
        (self.data / 'discord' / 'config.json').write_text(json.dumps(self.config))
        (self.home / 'user' / 'work').mkdir()
        for path in ('/', self.home, self.home / 'user', self.home / 'secret', self.data, self.data / 'discord'):
            self.assertIn('Choose a project directory', (await self.cx('add', path))[1], path)
        self.assertIn('Not a directory', (await self.cx('add', self.home / 'missing'))[1])
        self.assertEqual((await self.cx('add', self.home / 'user' / 'work'))[0], 0)

    async def test_a_rejected_token_and_the_unit_file(self):
        (self.data / 'discord').mkdir(mode=0o700)
        (self.data / 'discord' / 'config.json').write_text(json.dumps(self.config))
        self.token.write_text('no-longer-valid')
        self.token.chmod(0o644)
        self.assertIn('chmod 600', (await self.cx('start'))[1])
        self.token.chmod(0o600)
        code, shown = await self.cx('run')
        self.assertEqual(code, 2)  # systemd does not start it again.
        self.assertIn('rejected the bot token', shown)
        control = self.home / 'program' / 'systemctl'
        control.write_text(f'#!/bin/sh\necho "$*" >> {self.home}/systemctl\n')
        control.chmod(0o755)
        self.environment.update(CX_MEMORY='16g', GH_TOKEN='never-in-the-unit', CX_IMAGE='a $b %c "d"')
        self.environment['CX_WORKFLOW_HOME'] = '/cx-env/alternate'
        self.assertEqual((await self.cx('enable'))[0], 0)
        unit = (self.home / 'user' / '.config' / 'systemd' / 'user' / 'cx-discord.service').read_text()
        self.assertIn('Environment="CX_MEMORY=16g"', unit)
        self.assertIn('Environment="CX_WORKFLOW_HOME=/cx-env/alternate"', unit)
        self.assertIn('Environment="CX_IMAGE=a $b %%c \\"d\\""', unit)
        self.assertIn('RestartPreventExitStatus=2', unit)
        for secret in ('never-in-the-unit', 'no-longer-valid'):
            self.assertNotIn(secret, unit)
        self.assertIn('--user enable --now cx-discord.service', (self.home / 'systemctl').read_text())
        self.assertEqual((await self.cx('disable'))[0], 0)


class Frames(unittest.IsolatedAsyncioTestCase):
    async def test_fragments_ping_and_large_messages(self):
        discord = await Discord().start()
        try:
            socket = await net.WebSocket.connect(f'ws://127.0.0.1:{discord.port}/?v=10')
            self.assertEqual(json.loads(await socket.receive())['op'], 10)
            await socket.send(dict(op=2, d=dict(token=TOKEN, intents=33281)))
            await socket.receive()
            writer = discord.sockets[0]
            discord.frame(writer, b'hi', opcode=9)
            discord.frame(writer, dict(text='ü' * 200), pieces=7)
            discord.frame(writer, dict(text='x' * 300000))
            self.assertEqual(json.loads(await socket.receive()), dict(text='ü' * 200))
            self.assertEqual(len(json.loads(await socket.receive())['text']), 300000)
            for _ in range(100):
                if getattr(discord, 'pong', None):
                    break
                await asyncio.sleep(.01)
            self.assertEqual(discord.pong, b'hi')
            writer.transport.abort()
            with self.assertRaises(net.Closed) as closed:
                await socket.receive()
            self.assertEqual(closed.exception.code, 1006)
        finally:
            await discord.stop()


def part(value):
    """Every Nth test, so that slow neighbours end up in different parts."""
    index, count = map(int, value.split('/'))
    assert 1 <= index <= count
    names = []

    def walk(suite):
        for item in suite:
            walk(item) if isinstance(item, unittest.TestSuite) else names.append(item.id().removeprefix('__main__.'))
    walk(unittest.defaultTestLoader.loadTestsFromModule(sys.modules['__main__']))
    print(f'Part {index} of {count}: {len(names[index-1::count])} of {len(names)} tests', flush=True)
    return names[index-1::count]


if __name__ == '__main__':
    faulthandler.dump_traceback_later(100, exit=True)
    if sys.argv[1:2] == ['--part']:
        sys.argv[1:] = part(sys.argv[2])
    unittest.main()
