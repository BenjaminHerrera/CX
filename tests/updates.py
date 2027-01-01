"""cx update and the move of open sessions, without a network, Docker or an assistant."""
import contextlib
import hashlib
import http.server
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
import cx_renew
import cx_tasks
import cx_update

DOCKER = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
state = Path(os.environ['FAKE_DOCKER']); data = json.loads(state.read_text()); args = sys.argv[1:]
data['calls'].append(args)
code = 0
if args[0] == 'build':
    if data.get('fail') == 'build': code = 1
    else:
        data['count'] += 1; data['tags'][args[args.index('-t') + 1]] = 'sha256:' + format(data['count'], '064x')
elif args[:2] == ['image', 'inspect']:
    name = args[-1]; found = data['tags'].get(name) or (name if name in data['images'] + list(data['tags'].values()) else None)
    if not found: print('Error: No such image', file=sys.stderr); code = 1
    elif 'RepoTags' in args[3]: print(json.dumps([tag for tag, value in data['tags'].items() if value == found]))
    else: print(found)
elif args[:2] == ['image', 'rm']:
    code = 1 if args[2] in data['used'] else 0
    if not code: data['images'] = [image for image in data['images'] if image != args[2]]
elif args[0] == 'tag': data['tags'][args[2]] = args[1]
elif args[0] == 'run' and data.get('fail') == 'run': code = 1
for image in data['tags'].values():
    if image not in data['images']: data['images'].append(image)
state.write_text(json.dumps(data)); sys.exit(code)
'''


class Update(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp())
        cls.source = cls.shared / 'source'
        shutil.copytree(ROOT, cls.source, ignore=shutil.ignore_patterns('.git', 'node_modules', '__pycache__', 'dist'))
        cls.packages = {version: cls.build(version) for version in ('3.0.0', '3.0.1', '3.0.2')}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared)

    @classmethod
    def build(cls, version):
        (cls.source / 'VERSION').write_text(version + '\n')
        output = cls.shared / version
        subprocess.run(['bash', str(cls.source / 'scripts' / 'package.sh'), '--output', str(output)], check=True, capture_output=True)
        return output

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.home, self.data = self.base / 'home', self.base / 'home' / 'data'
        self.data.mkdir(parents=True, mode=0o700)
        (self.base / 'bin').mkdir()
        (self.base / 'bin' / 'docker').write_text(DOCKER)
        (self.base / 'bin' / 'docker').chmod(0o755)
        self.fake = self.base / 'docker.json'
        self.fake.write_text(json.dumps(dict(calls=[], tags={}, images=[], used=[], count=0)))
        self.served = {}
        test = self

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = test.served.get(self.path)
                test.assertNotIn('Authorization', self.headers)
                self.send_response(200 if body is not None else 404)
                self.end_headers()
                self.wfile.write(body or b'')

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Answer)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.environment = dict(PATH=f'{self.base / "bin"}:{os.environ["PATH"]}', HOME=str(self.home), CX_DATA_HOME=str(self.data), TMPDIR=str(self.base),
                                CX_UPDATE_API=self.url, CX_UPDATE_DOWNLOADS=self.url + '/files', FAKE_DOCKER=str(self.fake))
        self.program = self.home / '.local' / 'share' / 'cx' / 'program'

    def docker(self):
        return json.loads(self.fake.read_text())

    def set(self, **values):
        self.fake.write_text(json.dumps({**self.docker(), **values}))

    def publish(self, version, **changes):
        name = f'cx-{version}-install.tar.gz'
        package = (self.packages[version] / name).read_bytes()
        sums = (self.packages[version] / 'SHA256SUMS').read_bytes()
        release = dict(tag_name='v' + version, draft=False, prerelease=False, assets=[dict(name=name, digest='sha256:' + hashlib.sha256(package).hexdigest())])
        release.update(changes.pop('release', {}))
        self.served = {'/repos/BenjaminHerrera/CX/releases/latest': json.dumps(release).encode(), f'/files/v{version}/SHA256SUMS': changes.get('sums', sums),
                       f'/files/v{version}/{name}': changes.get('package', package)}

    def install(self, version='3.0.0'):
        folder = self.base / 'first'
        folder.mkdir()
        subprocess.run(['tar', '-xzf', str(self.packages[version] / f'cx-{version}-install.tar.gz'), '-C', str(folder)], check=True)
        subprocess.run(['bash', str(folder / f'cx-{version}-install' / 'install.sh')], check=True, capture_output=True, env=self.environment)

    def cx(self, *arguments, code=0):
        result = subprocess.run([str(self.home / '.local' / 'bin' / 'cx'), 'update', *arguments], capture_output=True, text=True, env=self.environment, timeout=100)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def version(self):
        return (self.program / 'VERSION').read_text().strip()

    def note(self):
        return json.loads((self.data / 'installed.json').read_text())

    def test_installs_the_newest_release_and_notes_it(self):
        self.install()
        first = self.note()
        self.assertEqual((first['program'], first['version'], first['id']), (str(self.program), '3.0.0', self.docker()['tags']['local/codex-isolated:latest']))
        self.publish('3.0.0')
        self.assertIn('is the newest release', self.cx())
        self.publish('3.0.1')
        self.assertIn('CX 3.0.1 is available. You have 3.0.0', self.cx('--check'))
        self.assertEqual(self.version(), '3.0.0')
        self.assertIn('CX 3.0.1 is installed', self.cx())
        self.assertEqual(self.version(), '3.0.1')
        second = self.note()
        self.assertEqual(second['version'], '3.0.1')
        self.assertNotEqual(second['id'], first['id'])
        self.assertGreater(second['at'], first['at'])
        self.assertEqual(list((self.data / 'update').iterdir()), [self.data / 'update' / 'log'])
        self.assertEqual(len([call for call in self.docker()['calls'] if call[0] == 'build']), 2)
        self.publish('3.0.0')  # An older release never replaces a newer version.
        self.assertIn('3.0.1 is the newest release', self.cx())

    def test_old_images_go_only_when_nobody_needs_them(self):
        self.install()
        first = self.note()['id']
        self.set(used=[first])
        self.publish('3.0.1')
        self.cx()
        self.assertEqual(self.note()['old'], [first])
        self.assertIn(first, self.docker()['images'])
        second = self.note()['id']
        data = self.docker()
        self.set(used=[], tags={**data['tags'], 'mine:keep': second})
        self.publish('3.0.2')
        self.cx()
        self.assertNotIn(first, self.docker()['images'])
        self.assertIn(second, self.docker()['images'])  # The owner gave it a name.
        self.assertEqual(self.note()['old'], [second])

    def test_a_bad_download_changes_nothing(self):
        self.install()
        before = self.docker()
        good = (self.packages['3.0.1'] / 'cx-3.0.1-install.tar.gz').read_bytes()

        def archive(name, **values):
            output = io.BytesIO()
            with tarfile.open(fileobj=output, mode='w:gz') as package:
                member = tarfile.TarInfo(name)
                data = values.pop('data', b'3.0.1\n')
                member.size = len(data)
                for key, value in values.items():
                    setattr(member, key, value)
                package.addfile(member, io.BytesIO(data))
            return output.getvalue()

        def signed(package):
            digest = hashlib.sha256(package).hexdigest()
            return dict(package=package, sums=f'{digest}  cx-3.0.1-install.tar.gz\n'.encode(), release=dict(assets=[]))
        cases = {
            'broken': (dict(package=good[:-100]), 'does not match its checksum'),
            'other digest': (dict(release=dict(assets=[dict(name='cx-3.0.1-install.tar.gz', digest='sha256:' + '0' * 64)])), 'does not match its checksum'),
            'no sums': (dict(sums=b''), 'does not match its checksum'),
            'outside': (signed(archive('cx-3.0.1-install/../../evil')), 'unexpected content'),
            'absolute': (signed(archive('/evil')), 'unexpected content'),
            'link': (signed(archive('cx-3.0.1-install/VERSION', type=tarfile.SYMTYPE, linkname='/etc/passwd', size=0)), 'unexpected content'),
            'other version': (signed(archive('cx-3.0.1-install/VERSION', data=b'9.9.9\n')), 'another version'),
            'no archive': (signed(b'nothing'), 'could not be unpacked'),
            'draft': (dict(release=dict(draft=True)), 'no release that this version understands'),
            'odd tag': (dict(release=dict(tag_name='v3.0.1; rm')), 'no release that this version understands'),
        }
        for name, (changes, words) in cases.items():
            with self.subTest(name):
                self.publish('3.0.1', **changes)
                self.assertIn(words, self.cx(code=2))
                self.assertEqual(self.version(), '3.0.0')
        self.publish('3.0.1')
        del self.served['/files/v3.0.1/cx-3.0.1-install.tar.gz']
        self.assertIn('could not be downloaded', self.cx(code=2))
        self.served = {}
        self.assertIn('GitHub did not answer as expected (404)', self.cx(code=2))
        self.assertEqual(self.docker()['tags'], before['tags'])
        self.assertFalse(list(self.base.glob('**/evil')))

    def test_a_failed_build_leaves_the_old_version_and_its_image(self):
        self.install()
        before = self.docker()['tags']
        self.publish('3.0.1')
        for step in ('build', 'run'):  # The second one fails after the new image has its name.
            with self.subTest(step):
                self.set(fail=step)
                self.assertIn('The old version stays in use', self.cx(code=2))
                self.assertEqual((self.version(), self.docker()['tags'], self.note()['version']), ('3.0.0', before, '3.0.0'))
        self.set(fail=None)
        self.cx()
        self.assertEqual(self.version(), '3.0.1')

    def test_automatic_updates(self):
        self.install()
        self.publish('3.0.1')
        update = str(self.program / 'bin' / 'cx_update.py')
        daily = lambda: subprocess.run([sys.executable, '-B', update, str(self.data), 'local/codex-isolated:latest', '--daily'], env=self.environment, check=True, timeout=100)
        daily()
        self.assertEqual(self.version(), '3.0.0')  # Off until somebody switches it on
        self.assertIn('only when you run', self.cx('--auto'))
        self.assertIn('installs it by itself', self.cx('--auto', 'on'))
        self.set(fail='build')
        for attempt in range(1, 5):
            daily()
            daily()  # Once a day
            saved = json.loads((self.data / 'update.json').read_text())
            self.assertEqual(saved['tried'], {'3.0.1': min(attempt, 3)})
            self.assertEqual(saved['failed']['last'], attempt >= 3)
            cx_update.change(self.data, checked=time.time() - 90000)
        self.assertIn('The last automatic try failed', self.cx('--check'))
        self.set(fail=None)
        self.publish('3.0.2')  # A new release gets new tries.
        daily()
        self.assertEqual(self.version(), '3.0.2')
        saved = json.loads((self.data / 'update.json').read_text())
        self.assertEqual((saved['auto'], saved['tried'], saved['failed']), (True, {}, None))
        self.assertIn('only when you run', self.cx('--auto', 'off'))

    def test_other_copies_of_cx_say_what_to_do(self):
        for name, words in (('portable', 'portable copy'), ('.git', 'Git checkout')):
            copy = self.base / ('copy' + name)
            (copy / 'bin').mkdir(parents=True)
            (copy / name).mkdir()
            with mock.patch.object(cx_update, 'ROOT', copy), self.assertRaisesRegex(cx_update.Problem, words):
                cx_update.prefix()

    def test_one_update_at_a_time(self):
        with cx_update.alone(self.data), self.assertRaisesRegex(cx_update.Problem, 'Another update'):
            with cx_update.alone(self.data):
                pass


def process(parent, start, *words):
    return dict(parent=parent, start=start, words=list(words), name=words[0])


class Tasks(unittest.TestCase):
    """What runs in the container, as /proc shows it in real sessions."""
    SNAPSHOT = 'source /claude-home/shell-snapshots/snapshot-bash-a.sh 2>/dev/null || true && eval "x"'

    def base(self, **more):
        found = {1: process(0, 100, '/usr/bin/tini', '--', '/usr/local/bin/cx-agent', '--cx-session'), 7: process(1, 101, 'claude', '--resume', 'x'),
                 61: process(7, 102, 'node', '/opt/cx-mcp/server.mjs'), 900: process(0, 5000, '/usr/bin/python3', '-IS', '-c', 'script')}
        return {**found, **{int(key[1:]): value for key, value in more.items()}}

    def look(self, **more):
        return cx_tasks.tasks(self.base(**more), 900)

    def test_an_idle_session_has_no_tasks(self):
        self.assertEqual(self.look(), [])
        # The Discord bot looks at the same container.
        self.assertEqual(self.look(p70=process(0, 4000, '/usr/bin/python3', '-I', '/usr/local/bin/cx_codex_open.py', 'peer'), p71=process(70, 4001, 'cat')), [])

    def test_codex_starts_parts_of_itself_later(self):
        found = {1: process(0, 100, '/usr/bin/tini', '--', '/usr/local/bin/cx-agent'), 8: process(1, 101, '/x/bin/codex', '--remote', 'unix:///tmp/a'),
                 30: process(8, 101, '/x/bin/codex', 'app-server'), 31: process(8, 101, '/usr/bin/python3', '-I', '/usr/local/bin/cx_codex_open.py', 'serve'),
                 152: process(30, 400, '/x/bin/codex-code-mode-host', '--listen'), 900: process(0, 5000, '/usr/bin/python3', '-IS', '-c', 'script')}
        self.assertEqual(cx_tasks.tasks(found, 900), [])
        found[160] = process(152, 500, '/bin/bash', '-lc', 'npm run dev')
        self.assertEqual(cx_tasks.tasks(found, 900), [dict(kind='command', command='/bin/bash -lc npm run dev')])

    def test_shell_commands_are_work(self):
        rows = self.look(p80=process(7, 103, '/bin/bash', '-c', self.SNAPSHOT), p81=process(80, 103, 'npm', 'run', 'dev'))
        self.assertEqual(rows, [dict(kind='command', command='npm run dev')])

    def test_what_left_its_shell_is_work(self):
        self.assertEqual(self.look(p90=process(1, 900, 'python3', 'server.py')), [dict(kind='command', command='python3 server.py')])

    def test_own_waiting_commands(self):
        wait = process(80, 900, 'node', '/usr/local/bin/cx-call', 'wait', '3s6yvm', '--for', '3600')
        shell = process(7, 900, '/bin/bash', '-c', self.SNAPSHOT)
        self.assertEqual(self.look(p80=shell, p81=wait), [dict(kind='watch', command='node /usr/local/bin/cx-call wait 3s6yvm --for 3600')])
        self.assertEqual(self.look(p80=shell, p81=wait, p82=process(80, 901, 'sleep', '5'))[0]['kind'], 'command')
        say = process(80, 900, 'node', '/usr/local/bin/cx-call', 'say', '3s6yvm', 'cx-call wait')
        self.assertEqual(self.look(p80=shell, p81=say)[0]['kind'], 'command')
        fake = process(80, 900, 'python3', 'work.py', '/usr/local/bin/cx-call', 'wait')
        self.assertEqual(self.look(p80=shell, p81=fake)[0]['kind'], 'command')

    def test_a_program_from_outside_counts(self):
        self.assertEqual(self.look(p95=process(0, 3000, 'bash')), [dict(kind='program', command='bash')])

    def test_without_an_assistant_nothing_is_certain(self):
        found = self.base()
        del found[7]
        self.assertIsNone(cx_tasks.tasks(found, 900))


class Turns(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / 'x.jsonl'
        self.addCleanup(shutil.rmtree, self.path.parent)

    def write(self, *rows):
        self.path.write_text(''.join(json.dumps(row) + '\n' for row in rows))

    @staticmethod
    def at(second):
        return f'2027-01-01T00:00:{second:02}.000Z'

    def claude(self, *rows, since=0):
        self.write(*(dict(timestamp=self.at(number), type=kind, message=dict(content=content, stop_reason=more.get('stop')), **{key: value for key, value in more.items() if key != 'stop'})
                     for number, (kind, content, more) in enumerate(rows)))
        return cx_renew.claude_turn(self.path, since)

    def test_claude(self):
        text = lambda value: [dict(type='text', text=value)]
        ask, done = ('user', 'Do it', {}), ('assistant', text('Done'), dict(stop='end_turn'))
        state = self.claude(ask, done)
        self.assertEqual((state['active'], state['planned']), (False, False))
        self.assertEqual(state['began'], cx_renew.moment(dict(timestamp=self.at(0))))
        call = ('assistant', [dict(type='tool_use', name='Bash', input={})], dict(stop='tool_use'))
        result = ('user', [dict(type='tool_result', content='x')], {})
        for rows in ((ask,), (ask, call), (ask, call, result), (ask, done, ask), (ask, ('assistant', text('Par'), {}))):
            with self.subTest(rows):
                self.assertTrue(self.claude(*rows)['active'])
        stopped = ('user', text('[Request interrupted by user for tool use]'), {})
        self.assertFalse(self.claude(ask, call, result, stopped)['active'])
        self.assertFalse(self.claude(ask, ('assistant', text('API Error'), dict(isApiErrorMessage=True)))['active'])
        # Other records of Claude Code do not count, nor does the work of a subagent.
        noise = [('system', 'x', {}), ('user', '<local-command-stdout>x</local-command-stdout>', {}), ('user', 'Caveat', dict(isMeta=True)),
                 ('assistant', text('x'), dict(isSidechain=True, stop='tool_use'))]
        self.assertFalse(self.claude(ask, done, *noise)['active'])
        self.assertIsNone(self.claude(*noise)['active'])
        with self.path.open('a') as file:  # Some records have no time.
            file.write(json.dumps(dict(type='last-prompt', lastPrompt='x')) + '\n')
        self.assertIsNone(cx_renew.claude_turn(self.path)['active'])

    def test_claude_plans(self):
        plan = lambda name, **given: ('assistant', [dict(type='tool_use', name=name, input=given)], dict(stop='tool_use'))
        done = ('assistant', [dict(type='text', text='x')], dict(stop='end_turn'))
        now = cx_renew.moment(dict(timestamp=self.at(0)))
        with mock.patch.object(cx_renew.time, 'time', return_value=now + 100):
            self.assertTrue(self.claude(plan('ScheduleWakeup', delaySeconds=1200), done)['planned'])
            self.assertFalse(self.claude(plan('ScheduleWakeup', delaySeconds=1200), plan('ScheduleWakeup', stop=True), done)['planned'])
            self.assertTrue(self.claude(plan('CronCreate'), done)['planned'])
            self.assertFalse(self.claude(plan('CronCreate'), plan('CronDelete'), done)['planned'])
            self.assertFalse(self.claude(plan('CronCreate'), done, since=now + 50)['planned'])  # It ended with an earlier container.
        with mock.patch.object(cx_renew.time, 'time', return_value=now + 5000):
            self.assertFalse(self.claude(plan('ScheduleWakeup', delaySeconds=1200), done)['planned'])

    def test_codex(self):
        event = lambda number, kind: dict(timestamp=self.at(number), type='event_msg', payload=dict(type=kind))
        self.write(event(1, 'task_started'), event(2, 'task_complete'))
        self.assertEqual(cx_renew.codex_turn(self.path), dict(active=False, began=cx_renew.moment(dict(timestamp=self.at(1))), ended=cx_renew.moment(dict(timestamp=self.at(2)))))
        self.write(event(1, 'task_started'), event(2, 'task_complete'), event(3, 'task_started'), event(4, 'token_count'))
        self.assertTrue(cx_renew.codex_turn(self.path)['active'])
        self.write(event(1, 'task_started'), event(2, 'turn_aborted'))
        self.assertFalse(cx_renew.codex_turn(self.path)['active'])
        self.write(dict(type='session_meta', payload={}))
        self.assertIsNone(cx_renew.codex_turn(self.path)['active'])


if __name__ == '__main__':
    unittest.main()
