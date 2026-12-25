"""The Discord bot against a local Discord with made-up IDs. No network, no accounts."""
import asyncio
import faulthandler
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'bin'), str(ROOT / 'tests' / 'fixtures')]
import cx_discord_bot as module
import cx_discord_net as net
import cx_discord_text as text
from cx_conversation import Busy, ConversationFile, redact
from discord_server import APPLICATION, GUILD, OWNER, STRANGER, TOKEN, Discord

SECRET = 'a-known-secret-value'


class Case(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.home = Path(self.folder.name)
        self.project = self.home / 'demo'
        self.project.mkdir()
        self.data = self.home / 'data'
        self.data.mkdir(mode=0o700)
        self.discord = await Discord().start()
        self.bots, self.logs = [], []
        self.config = dict(application=APPLICATION, guild=GUILD, owner=OWNER, projects=[dict(name='demo', path=str(self.project))])

    async def asyncTearDown(self):
        for bot in list(self.bots):
            await self.end(bot)
        await self.discord.stop()
        self.folder.cleanup()

    async def begin(self):
        environment = dict(PATH=os.environ['PATH'], HOME=str(self.home), CX_TEST_HOME=str(self.home), CX_TEST_SECRET=SECRET)
        rest = net.Rest(TOKEN, 'test', self.discord.base + '/api')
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
        (self.home / 'rows.json').write_text(json.dumps([dict(agent='claude', project='/workspace', updated=time.time() - 100, archived=False, **row) for row in rows]))

    async def talk(self, bot, prompt='hello', agent='claude', title=''):
        """Start a conversation through the form, as the owner does."""
        menu = bot.store.state['menu']
        index = str([name for name, _ in sorted(bot.accounts, key=lambda item: bot.accounts.index(item))].index(agent))
        known = set(bot.store.state['channels'])
        self.discord.submit(menu, f'start:{index}', dict(prompt=prompt, title=title))
        channel = await self.until(lambda: next(iter(set(bot.store.state['channels']) - known), None))
        await self.until(lambda: any(p['prompt'] == prompt for p in self.lines('prompts')))
        return channel

    async def quiet(self, bot, channel):
        await self.until(lambda: not bot.talks[channel].busy and not bot.store.state['channels'][channel].get('inflight') and not bot.talks[channel].held)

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
        # The next message goes to the same process and conversation.
        self.discord.write(channel, 'again')
        await self.until(lambda: 'Echo: again' in self.discord.texts(channel))
        self.assertEqual(len({p['id'] for p in self.lines('prompts')}), 1)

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
        self.discord.write(channel, 'from the owner')
        await self.until(lambda: 'Echo: from the owner' in self.discord.texts(channel))
        self.assertEqual([p['prompt'] for p in self.lines('prompts')[before:]], ['from the owner'])
        self.assertEqual(sum(line['action'] == 'refused' for line in map(json.loads, (self.data / 'discord' / 'audit.jsonl').read_text().splitlines())), 2)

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
        self.assertIn('rm -rf build', card['content'])
        self.discord.press(channel, next(b['custom_id'] for b in self.discord.buttons(card) if b['label'] == 'Deny'))
        await self.until(lambda: 'You chose decline.' in self.discord.texts(channel))
        await self.quiet(bot, channel)
        self.discord.write(channel, 'slow work')
        await self.until(lambda: any('sleep 60' in t for t in self.discord.texts(channel)))
        self.discord.write(channel, 'also check this')
        await self.until(lambda: self.lines('steered') == ['also check this'])
        self.discord.press(channel, 'stop:' + channel)
        await self.until(lambda: any(t.startswith('⏹️ Stopped') for t in self.discord.texts(channel)))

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
        self.discord.press(channel, 'run:' + channel)
        await self.until(lambda: 'Echo: an old request' in self.discord.texts(channel))
        self.discord.press(channel, 'run:' + channel)
        await asyncio.sleep(.3)
        self.assertEqual(len(self.lines('prompts')), 2)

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
    ONE, TWO = '11111111-0000-4000-8000-000000000001', '22222222-0000-4000-8000-000000000002'

    def known(self, identity, project=None, holder='terminal'):
        lock = ConversationFile(self.data, 'claude', identity)
        lock.acquire(holder, project or self.project, 'work')
        return lock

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
        self.assertIn('2 from other projects are hidden', shown)
        self.discord.press(menu, 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        await self.until(lambda: any('message 29' in t for t in self.discord.texts(channel)))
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

    async def test_new_terminal_conversations_find_their_project(self):
        now, folder = time.time(), self.data / 'conversations'
        folder.mkdir(mode=0o700)

        def launch(pid, started, ended, project=self.project, agent='claude'):
            (folder / f'launch-{pid}-{started}.json').write_text(json.dumps(dict(agent=agent, project=str(project), account='work', pid=pid, started=started, ended=ended)))

        launch(1001, int(now - 5000), int(now - 4000))
        launch(1002, int(now - 3000), int(now - 2000))
        launch(1003, int(now - 2500), int(now - 1500), self.home / 'other')
        launch(os.getpid(), int(now - 500), None)
        third, fourth = str(uuid.uuid4()), str(uuid.uuid4())
        self.rows(dict(id=self.ONE, name='Clear Match', created=now - 4500), dict(id=self.TWO, name='Two Terminals', created=now - 2200),
                  dict(id=third, name='Before CX Knew', created=now - 90000), dict(id=fourth, name='Still Open', created=now - 100))
        bot = await self.begin()
        await self.until(lambda: bot.rows)
        self.assertEqual({item['name'] for item in bot.rows}, {'Clear Match', 'Still Open'})
        self.assertEqual(bot.hidden, 2)
        ended = []
        bot.end_terminal = lambda pid, started: (ended.append((pid, started)), launch(os.getpid(), int(now - 500), int(time.time())))
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + fourth])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'continue here')
        await self.until(lambda: any('open on your computer' in t for t in self.discord.texts(channel)))
        self.assertEqual(self.lines('prompts'), [])
        self.discord.press(channel, 'takeover:' + channel)
        await self.until(lambda: 'Echo: continue here' in self.discord.texts(channel))
        self.assertEqual(ended, [(os.getpid(), int(now - 500))])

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
        self.assertIn('for good', (await self.until(lambda: self.answer(asked)))['data']['content'])
        held = self.known(self.ONE)
        refused = self.discord.press(menu, 'erase:' + value)
        self.assertIn('open on your computer', (await self.until(lambda: self.answer(refused)))['data']['content'])
        held.release()
        self.discord.press(menu, 'erase:' + value)
        await self.until(lambda: json.loads((self.home / 'rows.json').read_text()) == [])

    async def test_one_side_at_a_time(self):
        self.rows(dict(id=self.ONE, name='Shared'))
        terminal = self.known(self.ONE)
        bot = await self.begin()
        ended = []
        bot.end_terminal = lambda pid, _opened: (ended.append(pid), terminal.release())
        await self.until(lambda: bot.rows)
        self.discord.press(bot.store.state['menu'], 'menu:open', ['claude:' + self.ONE])
        channel = await self.until(lambda: next(iter(bot.store.state['channels']), None))
        self.discord.write(channel, 'from the phone')
        card = await self.until(lambda: next((m for m in self.discord.messages[channel] if 'open on your computer' in m['content']), None))
        self.assertEqual(self.lines('prompts'), [])
        self.discord.press(channel, self.discord.buttons(card)[0]['custom_id'])
        await self.until(lambda: 'Echo: from the phone' in self.discord.texts(channel))
        self.assertEqual(ended, [os.getpid()])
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
        card = next(m for m in self.discord.messages[channel] if m.get('embeds'))
        self.assertIn('Issue #42', card['embeds'][0]['title'])
        self.assertIn('Writing the change', card['embeds'][0]['description'])
        self.assertIn('[#7](https://github.com/owner/demo.app/pull/7)', json.dumps(card['embeds']))
        self.discord.press(channel, 'flow:pause:' + identity)
        await self.until(lambda: any(c[1] == 'pause' for c in self.lines('workflow-commands')))
        (self.home / 'workflows.json').write_text(json.dumps([dict(item, state='completed', running=False, issueReport=dict(mergeSha='abcdef1234', rounds=2))]))
        await bot.poll_workflows()
        await bot.poll_workflows()
        self.assertIn('Merged as `abcdef1`', card['embeds'][0]['description'])
        self.assertEqual(card['components'], [])
        self.assertEqual(sum('Finished' in t for t in self.discord.texts(channel)), 1)


class Parts(unittest.TestCase):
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


if __name__ == '__main__':
    faulthandler.dump_traceback_later(100, exit=True)
    unittest.main()
