#!/usr/bin/env python3
"""The supervisor of issue queues, with simulated workflows, a simulated clock and no Docker, GitHub or Discord."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / 'bin')]
import cx_supervisor as supervisor  # noqa: E402

BATCH = '11111111-1111-4111-8111-111111111111'
MINUTE = 60


class World:
    """What `cx` would report and do. `log` holds the commands that change something."""

    def __init__(self, *issues, depends=None):
        self.issues = {number: str(uuid.UUID(int=number + (4 << 76) + (8 << 60) + (1 << 100))) for number in issues}
        self.states = {number: dict(state='running', running=True, progress=0) for number in issues}
        self.depends = depends or {}
        self.saved, self.alive = 'running', True
        self.log, self.failing, self.refuse, self.processes = [], None, {}, {}
        self.unreadable, self.on = set(), {}
        self.now = 1_800_000_000.0
        self.told, self.bot = [], True
        self.decision = None

    def set(self, number, state, **values):
        old = self.states[number]
        self.states[number] = dict(dict(running=state in ('running', 'waiting')), state=state, progress=old['progress'] + 1, **values)

    def step(self, number):
        self.states[number]['progress'] += 1

    def ask(self, number, words, question='1', answerable=True, **values):
        self.set(number, 'blocked', question=dict(id=question, revision=1, text=words, answerable=answerable), **values)

    def row(self, number):
        values = self.states[number]
        return dict(id=self.issues[number], task=f'issue-{number}', baseHead='a' * 40, candidateHead=None, revision=1, phase='review', worker='-', workerId=None, pr=None,
                    **dict(values, progress=str(values['progress'])))

    def cx(self, *arguments, given=None, timeout=None):
        if self.failing:
            return 1, '', f'cx: {self.failing}\n'
        if arguments[:2] == ('workflows', 'list'):
            if '--batch' in arguments:
                rows = []
                for number, values in self.states.items():
                    started = values['state'] not in ('pending', 'skipped')
                    outcome = 'running' if values['running'] else 'merged' if values['state'] == 'completed' else values['state']
                    if not self.alive and values['state'] in ('running', 'waiting', 'pending'):
                        outcome = 'stopped'
                    waits = [n for n in self.depends.get(number, ()) if self.states[n]['state'] != 'completed']
                    rows.append(dict(issue=number, workflowId=self.issues[number] if started else None, outcome=outcome,
                                     reason=f'waits for {", ".join(f"#{n}" for n in waits)}' if waits and not started else ''))
                return 0, json.dumps(dict(id=BATCH, status=self.saved, saved=self.saved, alive=self.alive, issues=rows)), ''
            return 0, json.dumps([self.row(number) for number, values in self.states.items() if values['state'] not in ('pending', 'skipped') and number not in self.unreadable]), ''
        operation, identity = arguments[1], arguments[2]
        number = next((n for n, value in self.issues.items() if value == identity), None)
        if operation == 'leftovers':
            names = self.processes.get(number, [])
            if '--stop' in arguments:
                self.log.append(('stop', number, *names))
                self.processes[number] = []
                return 0, json.dumps(dict(id=identity, found=len(names), stopped=len(names), remaining=0, processes=[dict(name=name) for name in names])), ''
            return 0, json.dumps(dict(id=identity, found=len(names), processes=[dict(name=name) for name in names])), ''
        self.log.append((operation, number, *([given] if given else []), *(option for option in arguments if option in ('--stop-leftovers', '--resume'))))
        if operation in self.refuse:
            return 1, '', f'cx: {self.refuse[operation]}\n'
        if operation in self.on:
            self.on[operation](number, arguments)
        return 0, json.dumps(dict(id=identity, revision=2, continues=True)) + '\n', ''

    def tell(self, op, **values):
        if not self.bot:
            return None
        if op == 'decide':
            return self.decision(values) if callable(self.decision) else self.decision
        self.told.append(values)
        return dict(ok=True, message=str(1000 + len(self.told)))


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='cx supervisor ')
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.store = supervisor.Store(self.data)

    def begin(self, world, **policy):
        self.world = world
        self.record = dict(id=BATCH, project='/project', kind='batch', workflows=None, created=world.now, policy=dict(supervisor.read_policy(), **policy), interval=60, active=True, incidents=[])
        self.queue = supervisor.Queue(self.store, self.record, world.cx, world.tell, now=lambda: world.now)
        self.look(0)

    def look(self, minutes=1, times=1):
        for _ in range(times):
            self.world.now += minutes * MINUTE
            self.queue.look()
        self.store.write(f'{BATCH}.json', self.record)

    def events(self, kind=None):
        rows = [json.loads(line) for line in (self.data / 'supervisor' / f'{BATCH}.events.jsonl').read_text().splitlines()]
        self.assertEqual([row['id'] for row in rows], list(range(1, len(rows) + 1)))
        return [row for row in rows if kind in (None, row['kind'])]

    def texts(self):
        return [item['text'] for item in self.world.told]

    def report(self):
        return supervisor.report(self.store, json.loads(json.dumps(self.record)))


class Acceptance(Case):
    """The scenarios of issue #124, in its order."""

    def test_01_a_question_before_the_first_commit(self):
        self.begin(World(34, 35))
        self.world.ask(34, 'Is "Refs #34" enough?')
        self.look()
        value = self.report()
        first, second = value['issues']
        self.assertEqual((first['state'], first['candidateHead'], first['baseHead'], first['question']['text']), ('question', None, 'a' * 40, 'Is "Refs #34" enough?'))
        self.assertEqual(second['state'], 'working')
        self.assertEqual([(item['question'], item['workflow']) for item in self.world.told], [('1', self.world.issues[34])])
        self.assertIn('Is "Refs #34" enough?', self.texts()[0])

    def test_02_a_look_that_fails_for_half_an_hour(self):
        self.begin(World(34))
        last = self.report()['lastSuccess']
        self.world.failing = "KeyError: 'currentHead'"
        self.look(.5, 60)
        value = self.report()
        self.assertEqual((value['failedLooks'], value['lastSuccess'], value['error']), (60, last, "KeyError: 'currentHead'"))
        self.assertGreater(value['lastAttempt'], value['lastSuccess'])
        self.assertEqual(len(self.events('look')), 60)  # Each attempt has a result.
        self.assertEqual(len(self.texts()), 1)
        self.assertIn("cannot read the state of this queue since", self.texts()[0])
        self.world.failing = None
        self.look()
        self.assertEqual((self.report()['failedLooks'], self.queue.open('monitor')), (0, []))
        # One damaged workflow does not hide the others.
        self.begin(World(1, 2))
        self.world.unreadable.add(1)
        self.look(1, 6)
        states = {item['issue']: item['state'] for item in self.report()['issues']}
        self.assertEqual(states, {1: 'unreadable', 2: 'working'})
        self.assertEqual(sum('#1: its saved state cannot be read' in text for text in self.texts()), 1)

    def test_03_everything_is_blocked_while_the_supervisor_lives(self):
        self.begin(World(34, 38, 35, depends={35: [34]}))
        self.world.set(35, 'skipped')
        self.world.ask(34, 'Which file?')
        self.world.ask(38, 'Approve sensitive paths ["a.key"]?', answerable=False)
        self.world.saved, self.world.alive = 'finished', False
        started = self.world.now
        self.look()
        self.assertLess(self.world.now - started, 300)
        text = next(text for text in self.texts() if 'Nothing moves' in text)
        for words in ('#34 has a question', '#38 has a question', '#35 waits'):
            self.assertIn(words, text)
        # It stays one incident as long as nothing changes, and it ends when work goes on.
        self.look(1, 5)
        self.assertEqual(sum('Nothing moves' in text for text in self.texts()), 1)
        self.world.set(34, 'running')
        self.world.alive, self.world.saved = True, 'running'
        self.look()
        self.assertEqual(self.queue.open('standstill'), [])
        # Reading the same state again is no progress.
        before = self.report()['lastProgress']
        self.look(1, 5)
        self.assertEqual(self.report()['lastProgress'], before)

    def test_04_a_known_question_gets_one_answer(self):
        rule = dict(match='closing keyword', answer='Use Refs and close the issue after the merge.')
        self.begin(World(34, 35), answers=[rule])
        self.world.ask(34, 'The issue wants a closing keyword. Is Refs #34 enough?')
        self.world.on['answer'] = lambda number, _: self.world.set(number, 'paused', queued=True)
        self.look()
        self.look()
        self.assertEqual(self.world.log, [('answer', 34, rule['answer'])])
        self.assertEqual(self.texts(), [])
        incident = self.queue.open('question')[0]
        self.assertEqual(incident['actions'][0]['authority'], 'policy, answer rule 1')
        # Only a new step ends the incident.
        self.world.set(34, 'running')
        self.look()
        self.assertEqual(self.queue.open('question'), [])
        self.look(1, 20)
        self.assertEqual(len(self.world.log), 1)
        # A rule that does not settle it is not repeated for ever.
        for number in ('2', '3', '4'):
            self.world.ask(34, 'Again: is the closing keyword needed?', question=number)
            self.look(1, 2)
            if number != '3':
                self.world.set(34, 'running')
                self.look()
        self.assertEqual(sum(row[0] == 'answer' for row in self.world.log), 2)
        self.assertTrue(any('Again' in text for text in self.texts()))

    def test_05_no_approval_is_invented(self):
        self.begin(World(38, 40), answers=[dict(match='sensitive', answer='Yes')])
        self.world.ask(38, 'Approve sensitive paths ["a.key"]?', answerable=False)
        self.look(1, 3)
        self.assertEqual(self.world.log, [])
        self.assertEqual(len(self.world.told), 1)
        notice = self.report()['incidents'][0]['notice']
        self.assertEqual((notice['message'], notice['attempts']), ('1001', 1))
        self.world.step(40)
        self.look()
        self.assertEqual({item['issue']: item['state'] for item in self.report()['issues']}, {38: 'question', 40: 'working'})

    def test_06_a_worker_left_changes_and_a_database(self):
        self.begin(World(38))
        self.world.processes[38] = ['postgres', 'postgres']
        self.world.set(38, 'needs-recovery', nextCommand=f'cx workflows recover {self.world.issues[38]} --reconciled')

        def recover(number, arguments):
            if '--stop-leftovers' not in arguments:
                self.world.refuse['recover'] = 'Recorded worker group 7 is still alive; reconcile and use --stop-leftovers'
        attempts = []

        def cx(*arguments, given=None, timeout=None, original=self.world.cx):
            if arguments[1] == 'recover' and '--stop-leftovers' not in arguments:
                attempts.append(arguments)
                return 1, '', 'cx: Recorded worker group 7 is still alive; reconcile and use --stop-leftovers\n'
            return original(*arguments, given=given, timeout=timeout)
        self.queue.cx = cx
        self.world.on['recover'] = lambda number, _: self.world.set(number, 'running')
        self.look()
        self.assertEqual((len(attempts), self.world.log), (1, [('recover', 38, '--stop-leftovers')]))
        self.look()
        self.assertEqual((self.queue.open('recovery'), self.texts()), ([], []))
        # Before an answer, what a finished step left running is stopped, too.
        self.record['policy']['answers'] = [dict(match='port', answer='Use another one')]
        self.world.processes[38] = ['postgres']
        self.world.ask(38, 'The port is taken. Which one?')
        self.look()
        self.assertEqual(self.world.log[1:], [('stop', 38, 'postgres'), ('answer', 38, 'Use another one')])
        self.assertEqual(self.events('leftovers')[0]['names'], 'postgres')

    def test_07_an_uncertain_write_is_not_repeated(self):
        self.begin(World(38))
        command = f'cx workflows recover {self.world.issues[38]} --reconciled'
        self.world.set(38, 'needs-recovery', nextCommand=command)
        self.world.refuse['recover'] = 'GitHub does not show whether the push arrived. Inspect it'
        self.look(1, 30)
        self.assertEqual([row[0] for row in self.world.log], ['recover'])  # Once. It checks GitHub and repeats nothing.
        text = next(text for text in self.texts() if 'could not recover' in text)
        self.assertIn('whether the push arrived', text)
        self.assertIn(command, text)
        # A worker without a proven result is only given up by the owner.
        self.world.refuse.clear()
        self.world.set(38, 'needs-recovery', nextCommand=command + ' --abandon-native')
        self.look(1, 3)
        self.assertEqual(len(self.world.log), 1)
        self.assertIn('--abandon-native', self.texts()[-1])

    def test_08_waiting_for_another_issue_is_no_standstill(self):
        self.begin(World(1, 2, 3, depends={3: [1]}))
        self.world.set(3, 'pending')
        self.world.set(1, 'running', checking=True)
        self.world.set(2, 'waiting', waitReason='CI for the published head')
        self.look(1, 30)
        states = {item['issue']: (item['state'], item['reason']) for item in self.report()['issues']}
        self.assertEqual(states, {1: ('checking', None), 2: ('waiting', 'CI for the published head'), 3: ('pending', 'waits for #1')})
        self.assertEqual((self.texts(), self.world.log), ([], []))
        # A very long step is mentioned once and never ended.
        self.look(10, 12)
        self.assertEqual(sorted(text.split(' ')[0] for text in self.texts()), ['#1', '#2'])
        self.assertEqual(self.world.log, [])

    def test_09_a_late_notice_changes_nothing(self):
        self.begin(World(34), answers=[dict(match='keyword', answer='Refs')])
        self.world.ask(34, 'Which keyword?')
        self.world.refuse['answer'] = 'This question is no longer open'  # The owner was faster.
        self.look()
        self.world.refuse.clear()
        self.world.set(34, 'running')
        self.look(1, 3)
        self.assertEqual([row[0] for row in self.world.log], ['answer'])
        self.assertEqual(self.queue.open(), [])

    def test_10_the_queue_survives_a_restart(self):
        self.begin(World(1, 2))
        self.world.set(2, 'pending')
        self.world.ask(1, 'Which file?')
        self.world.bot = False
        self.look(1, 3)
        notice = self.report()['incidents'][0]['notice']
        self.assertEqual((notice['delivered'], notice['attempts'], notice['error']), (None, 3, 'The Discord bot is not running'))
        # A new process continues with the saved record. The notice arrives once.
        self.record = self.store.read(f'{BATCH}.json')
        self.queue = supervisor.Queue(self.store, self.record, self.world.cx, self.world.tell, now=lambda: self.world.now)
        self.world.bot = True
        self.look(1, 3)
        self.assertEqual(sum('Which file?' in text for text in self.texts()), 1)
        # The computer was restarted: first the interrupted issue, then the batch, each once.
        self.world.set(1, 'needs-recovery', nextCommand=f'cx workflows recover {self.world.issues[1]} --reconciled')
        self.world.saved, self.world.alive = 'running', False
        self.world.on['recover'] = lambda number, _: self.world.set(number, 'stopped', resume='cx workflows issues --resume')

        def resume(*_):
            self.world.alive = True
            self.world.set(1, 'running')
        self.world.on['issues'] = resume
        self.look(1, 4)
        self.assertEqual([row[0] for row in self.world.log], ['recover', 'issues'])
        self.assertEqual(self.queue.open(), [])

    def test_11_an_accepted_recovery_without_effect(self):
        self.begin(World(38))
        self.world.set(38, 'needs-recovery', nextCommand=f'cx workflows recover {self.world.issues[38]} --reconciled')
        self.look(1, 5)
        self.assertEqual((len(self.queue.open('recovery')), self.texts()), (1, []))
        self.look(1, 8)
        self.assertEqual(sum('nothing has moved for 10 minutes' in text for text in self.texts()), 1)
        self.assertEqual(len(self.texts()), 1)
        self.assertEqual(len(self.queue.open('recovery')), 1)
        self.assertEqual(len(self.world.log), 1)
        self.assertTrue(self.events('no-effect'))


class Decisions(Case):
    def test_an_assistant_decides_and_cx_answers(self):
        talk = 'codex:' + BATCH
        self.begin(World(34), questions='assistant', conversation=talk)
        self.world.ask(34, 'Tabs or spaces?')
        asked = []

        def decide(values):
            asked.append(values)
            return dict(ok=True, state=self.state, text=self.reply)
        self.world.decision, self.state, self.reply = decide, 'asking', None
        self.look(1, 3)
        self.assertEqual((self.world.log, self.texts()), ([], []))  # Nothing stands still while it thinks.
        self.assertEqual({values['key'] for values in asked}, {'34:question:1'})
        self.assertIn('no approval for anything else', asked[0]['text'])
        self.state, self.reply = 'answered', 'I looked at the files.\nANSWER: Spaces, as in the other files.'
        self.world.on['answer'] = lambda number, _: self.world.set(number, 'running')
        self.look(1, 3)
        self.assertEqual(self.world.log, [('answer', 34, 'Spaces, as in the other files.')])
        # It can hand a question on, fail or take too long. Then the owner is asked once.
        for number, (state, reply, minutes) in enumerate([('answered', 'OWNER: this changes the scope', 3), ('answered', 'I am not sure', 3), ('failed', None, 3), ('asking', None, 40)], 2):
            self.world.told.clear()
            self.state, self.reply = state, reply
            self.world.ask(34, f'Question {number}?', question=str(number))
            self.look(1, minutes)
            self.assertEqual(sum(f'Question {number}?' in text and item['question'] == str(number) for text, item in zip(self.texts(), self.world.told)), 1, (state, reply))
        # A question that needs more than words never goes to the assistant.
        asked.clear()
        self.world.ask(34, 'Approve sensitive paths ["x"]?', question='9', answerable=False)
        self.look(1, 2)
        self.assertEqual((asked, len(self.world.log)), ([], 1))

    def test_reminders_become_rarer(self):
        self.begin(World(34))
        self.world.ask(34, 'Which file?')
        self.look(10, 6 * 72)
        reminders = [item for item in self.world.told if item['reminder']]
        self.assertEqual(len(reminders), 5)  # After 1, 4, 12, 24 and 24 hours
        self.assertEqual({item['question'] for item in reminders}, {'1'})
        # With several reasons, one message names them all and is repeated.
        self.begin(World(34, 38))
        self.world.ask(34, 'Which file?')
        self.world.ask(38, 'Which name?')
        self.look(10, 6 * 6)
        self.assertEqual(['Nothing moves' in item['text'] for item in self.world.told if item['reminder']], [True, True])
        self.record['policy']['remind'] = False
        self.world.told.clear()
        self.look(60, 60)
        self.assertEqual(self.world.told, [])

    def test_the_owner_can_forbid_actions(self):
        self.begin(World(1, 2), recover=False, resume=False)
        self.world.set(1, 'needs-recovery', nextCommand=f'cx workflows recover {self.world.issues[1]} --reconciled')
        self.world.set(2, 'pending')
        self.world.saved, self.world.alive = 'running', False
        self.look(1, 3)
        self.assertEqual(self.world.log, [])
        self.assertTrue(any('--reconciled' in text for text in self.texts()))
        self.assertTrue(any('issues --resume' in text for text in self.texts()))

    def test_paused_work_stays_paused(self):
        self.begin(World(1, 2))
        self.world.set(1, 'paused')
        self.world.set(2, 'paused', runLimit=True)
        self.look(1, 5)
        self.assertEqual(self.world.log, [])
        self.assertTrue(any('#1 is paused' in text for text in self.texts()))
        self.assertTrue(any('#2 reached its time limit' in text for text in self.texts()))

    def test_the_end_of_a_queue(self):
        self.begin(World(1, 2, 3, depends={3: [2]}))
        self.world.set(1, 'completed')
        self.world.set(2, 'failed')
        self.world.set(3, 'skipped')
        self.world.saved, self.world.alive = 'finished', False
        self.look()
        self.assertIn('1 done, 1 failed, 1 left out', self.texts()[-1])
        self.look()
        self.assertEqual((self.record['active'], len(self.texts())), (False, 1))

    def test_a_batch_that_dies_again_without_progress(self):
        self.begin(World(1))
        self.world.set(1, 'stopped')
        self.world.saved, self.world.alive = 'running', False
        self.look(1, 25)
        self.assertEqual(len(self.world.log), 1)
        self.assertTrue(any('nothing has moved' in text for text in self.texts()))

    def test_single_workflows(self):
        world = World(34, 38)
        self.begin(world)
        self.record.update(kind='workflows', workflows=list(world.issues.values()), items={})
        world.ask(34, 'Which file?')
        world.set(38, 'completed')
        self.look()
        self.assertEqual({item['issue']: item['state'] for item in self.report()['issues']}, {34: 'question', 38: 'done'})
        world.set(34, 'interrupted', nextCommand=f'cx workflows recover {world.issues[34]} --reconciled')
        world.on['recover'] = lambda number, _: world.set(number, 'running')
        self.look(1, 2)
        self.assertEqual([row[0] for row in world.log], ['recover'])


class Records(Case):
    def test_policy(self):
        def policy(text):
            file = self.data / 'policy.toml'
            file.write_text(text)
            return supervisor.read_policy(file)
        self.assertEqual(policy('recover = false\n[[answers]]\nmatch = "closing keyword"\nanswer = "Use Refs."')['answers'], [dict(match='closing keyword', answer='Use Refs.')])
        for text, reason in [('x = 1', 'Unknown policy setting: x'), ('recover = "no"', 'true or false'), ('questions = "anyone"', '"owner" or "assistant"'), ('questions = "assistant"', 'name its conversation'),
                             ('conversation = "codex:1"', 'must be'), ('answers = [{match = "("}]', 'needs match and answer'), ('answers = [{match = "(", answer = "x"}]', 'no valid pattern'),
                             ('answers = [{match = ".*", answer = "x"}]', 'matches every question'), ('a = ', 'no valid TOML')]:
            with self.subTest(text=text), self.assertRaisesRegex(supervisor.Problem, reason):
                policy(text)
        (self.data / 'link').symlink_to(self.data / 'policy.toml')
        with self.assertRaises(OSError):
            supervisor.read_policy(self.data / 'link')

    def test_commands_of_the_owner(self):
        calls = []

        def run(*arguments, given=None, timeout=None):
            calls.append(arguments)
            if arguments[1] == 'issues':
                return 0, 'Batch x\n' + json.dumps(dict(id=BATCH, log='/x')) + '\n', ''
            if '--batch' in arguments:
                return (0, '{}', '') if arguments[4] == BATCH else (1, '', 'cx: No such batch')
            return 0, json.dumps([dict(id=supervisor_id) for supervisor_id in known]), ''
        known, other = [str(uuid.uuid4()), str(uuid.uuid4())], str(uuid.uuid4())

        def cx(*arguments):
            with mock.patch.object(supervisor, 'runner', return_value=run), mock.patch.object(supervisor, 'ensure') as ensure, contextlib.redirect_stdout(io.StringIO()) as output:
                supervisor.main([arguments[0], str(self.data), 'cx', *arguments[1:]])
            return output.getvalue(), ensure
        project = os.path.realpath(self.data)
        output, ensure = cx('supervise', '40', '#41', '--project', str(self.data), '--max-active', '2', '--exclusive', '40,41', '--cli', 'codex', '--authorize', '--', '--no-merge')
        self.assertEqual(json.loads(output), dict(id=BATCH, kind='batch', supervised=True))
        self.assertEqual(calls[0], ('workflows', 'issues', '40', '41', '--parallel', '--max', '2', '--exclusive', '40,41', '--cli', 'codex', '--project', project, '--no-merge', '--authorize', '--background'))
        ensure.assert_called_once()
        with self.assertRaisesRegex(supervisor.Problem, 'supervised already'):
            cx('supervise', BATCH, '--project', str(self.data), '--authorize')
        value = json.loads(cx('supervision-status', BATCH[:8], '--json')[0])
        self.assertEqual((value['schema'], value['active'], value['lastSuccess'], value['supervisor']['running']), (1, True, None, False))
        self.assertIn('Queue 11111111', cx('supervision-status')[0])
        self.assertIn('not supervised any more', cx('supervise', BATCH[:8], '--stop')[0])
        self.assertEqual(cx('supervision-status')[0].strip(), 'No supervised queue.')
        kinds = lambda *options: [json.loads(line)['kind'] for line in cx('supervision-events', BATCH, *options)[0].splitlines()]
        self.assertEqual((kinds(), kinds('--since', '1')), (['supervised', 'stopped'], ['stopped']))
        self.assertEqual(json.loads(cx('supervise', *known, '--project', str(self.data), '--authorize')[0])['kind'], 'workflows')
        for arguments, reason in [((BATCH,), 'needs --authorize'), (('x', '--authorize'), 'Give issue numbers'), ((known[0], other, '--authorize'), 'No such workflow'), ((other, '--authorize'), 'No such batch'),
                                  (('40', '--max-active', '0', '--authorize'), 'Use --max-active'), ((known[1], '--authorize', '--', '--no-merge'), 'belong to a new batch')]:
            with self.subTest(arguments=arguments), self.assertRaisesRegex(supervisor.Problem, reason):
                cx('supervise', *arguments)
        self.assertEqual((self.store.root.stat().st_mode & 0o777, {file.stat().st_mode & 0o777 for file in self.store.root.iterdir()}), (0o700, {0o600}))

    def test_the_real_service(self):
        """One process per computer looks after the queues, survives a damaged record, and ends without work."""
        fake = self.data / 'cx'
        fake.write_text(f'#!{sys.executable} -IS\nimport json, sys\nopen({str(self.data / "calls")!r}, "a").write(json.dumps(sys.argv[1:]) + "\\n")\n'
                        f'print(json.dumps(dict(id={BATCH!r}, status="running", saved="running", alive=True, issues=[dict(issue=1, workflowId=None, outcome="pending")]) if "--batch" in sys.argv else []))\n')
        fake.chmod(0o755)
        self.store.write(f'{BATCH}.json', dict(id=BATCH, project='/p', kind='batch', workflows=None, created=time.time(), policy=supervisor.read_policy(), interval=60, active=True, clocks=dict(next=0), items={}, incidents=[]))
        (self.store.root / f'{uuid.uuid4()}.json').write_text('{')
        self.assertFalse(self.store.running())
        self.assertTrue(supervisor.ensure(self.data, fake))
        pid = None
        try:
            end = time.time() + 20
            while time.time() < end:
                with contextlib.suppress(OSError, ValueError):
                    pid = self.store.read('service.info')['pid']
                    if self.store.read(f'{BATCH}.json')['clocks'].get('success'):
                        break
                time.sleep(.1)
            value = supervisor.report(self.store, self.store.read(f'{BATCH}.json'))
            self.assertEqual((value['supervisor']['running'], value['supervisor']['pid'], value['issues'][0]['state']), (True, pid, 'pending'))
            self.assertFalse(supervisor.ensure(self.data, fake))  # A second one is not started, and would end at once.
            self.assertEqual(subprocess.run([sys.executable, '-B', str(ROOT / 'bin/cx_supervisor.py'), 'run', str(self.data), str(fake)], timeout=20).returncode, 0)
            self.assertIn('cannot be read', (self.store.root / 'service.log').read_text())
        finally:
            if pid:
                os.kill(pid, 15)
        self.assertEqual(len((self.data / 'calls').read_text().splitlines()), 2)


if __name__ == '__main__':
    unittest.main()
