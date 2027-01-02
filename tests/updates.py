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
elif args[0] == 'run' and data.get('fail') == 'hang':
    state.write_text(json.dumps(data)); open(os.environ['FAKE_DOCKER'] + '.hangs', 'w').close()
    import time; time.sleep(60)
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
        # The installer writes to a log. What the owner has to do is shown.
        config = self.home / '.local' / 'share' / 'cx' / 'config' / 'config.toml'
        own = config.read_text().replace('Scheduled tasks, automations', 'Tasks, automations')
        config.write_text(own)
        self.publish('3.0.2')
        shown = self.cx()
        self.assertIn('Your own text for Codex in config.toml stays', shown)
        self.assertIn('CX 3.0.2 is installed', shown)
        self.assertEqual(config.read_text(), own)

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

    def test_a_stopped_update_leaves_a_pair(self):
        """Ctrl-C, a closed terminal or the end of a service, after the new image has its name."""
        import signal
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(number):
                self.stop_an_update(number)
        self.set(fail=None)
        self.cx()
        self.assertEqual(self.version(), '3.0.1')

    def stop_an_update(self, number):
        if not self.program.exists():
            self.install()
        Path(str(self.fake) + '.hangs').unlink(missing_ok=True)
        before = self.docker()['tags']
        self.publish('3.0.1')
        self.set(fail='hang')
        process = subprocess.Popen([str(self.home / '.local' / 'bin' / 'cx'), 'update'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=self.environment, start_new_session=True)
        for _ in range(600):
            if Path(str(self.fake) + '.hangs').exists():
                break
            time.sleep(.05)
        self.assertNotEqual(self.docker()['tags'], before)
        os.killpg(process.pid, number)
        output = process.communicate(timeout=60)[0]
        self.assertEqual((process.returncode, self.version(), self.docker()['tags']), (130, '3.0.0', before), output)
        self.assertIn('CX 3.0.0 is in use', output)

    def test_what_fails_after_the_installation_does_not_undo_it(self):
        self.install()
        self.publish('3.0.1')
        place, calls = self.home / '.local', []
        package = self.base / 'package'
        package.mkdir()
        (package / 'install.sh').write_text(f'#!/bin/sh\necho 3.0.1 > {self.program}/VERSION\nexit 1\n')
        (package / 'install.sh').chmod(0o755)
        with mock.patch.dict(os.environ, self.environment), mock.patch.object(cx_update, 'image_id', side_effect=['old', 'new', 'new']), mock.patch.object(cx_update, 'docker', lambda *given: calls.append(given)):
            cx_update.install(self.data, 'x', place, package, io.BytesIO())
        self.assertEqual(calls, [])  # The image of the new version stays.

        class Full(io.BytesIO):
            def write(self, _):
                raise OSError(28, 'No space left on device')
        (package / 'install.sh').write_text('#!/bin/sh\necho one\necho two\n')
        cx_update.install(self.data, 'x', place, package, Full())

    def test_the_folder_of_cx_can_be_a_link(self):
        (self.base / 'drive').mkdir()
        (self.home / '.local' / 'share').mkdir(parents=True)
        (self.home / '.local' / 'share' / 'cx').symlink_to(self.base / 'drive')
        self.install()
        self.publish('3.0.1')
        self.cx()
        self.assertEqual(self.version(), '3.0.1')

    def test_a_portable_copy_starts_no_look(self):
        cx_update.change(self.data, auto=True)
        copy = self.base / 'copy'
        (copy / 'bin').mkdir(parents=True)
        with mock.patch.object(cx_update, 'ROOT', copy), mock.patch.object(cx_update.subprocess, 'Popen') as started:
            cx_update.start_look(self.data, 'x')
        started.assert_not_called()

    def test_automatic_updates(self):
        self.install()
        self.publish('3.0.1')
        update = str(self.program / 'bin' / 'cx_update.py')
        look = lambda name='--look': subprocess.run([sys.executable, '-B', update, str(self.data), 'local/codex-isolated:latest', name], env=self.environment, check=True, timeout=100)
        saved = lambda: json.loads((self.data / 'update.json').read_text())
        an_hour_later = lambda: cx_update.change(self.data, checked=time.time() - 3700)
        look()
        self.assertEqual(self.version(), '3.0.0')  # Off until somebody switches it on
        self.assertIn('only when you run', self.cx('--auto'))
        self.assertIn('installs it by itself', self.cx('--auto', 'on'))
        self.set(fail='build')
        for attempt in range(1, 5):
            look()
            an_hour_later()
            look()  # It looks again, but a failed installation waits for a day.
            self.assertLess(time.time() - saved()['checked'], 60)
            self.assertEqual(saved()['tried'], {'3.0.1': min(attempt, 3)})
            self.assertEqual(saved()['failed']['last'], attempt >= 3)
            cx_update.change(self.data, checked=time.time() - 3700, tried_at=time.time() - 90000)
        self.assertIn('The last automatic try failed', self.cx('--check'))
        self.set(fail=None)
        self.publish('3.0.2')  # A new release gets new tries, and does not wait for a day.
        cx_update.change(self.data, checked=time.time() - 3000)
        look()
        self.assertEqual(self.version(), '3.0.0')  # Less than an hour later
        an_hour_later()
        look('--daily')  # What a bot of 2.11 says that still runs
        self.assertEqual(self.version(), '3.0.2')
        self.assertEqual((saved()['auto'], saved()['tried'], saved()['failed']), (True, {}, None))
        self.assertIn('only when you run', self.cx('--auto', 'off'))

    def test_an_update_that_somebody_asked_for_notes_how_it_ended(self):
        self.install()
        self.publish('3.0.1')
        update = str(self.program / 'bin' / 'cx_update.py')
        ask = lambda: subprocess.run([sys.executable, '-B', update, str(self.data), 'local/codex-isolated:latest', '--asked', '3.0.1'], env=self.environment, check=True, timeout=100)
        self.set(fail='build')
        ask()
        saved = json.loads((self.data / 'update.json').read_text())
        self.assertEqual((saved['failed']['version'], saved['failed']['asked'], saved.get('tried')), ('3.0.1', True, None))  # It costs no automatic try.
        self.assertIn('The last try failed', self.cx('--check'))
        self.set(fail=None)
        with mock.patch.object(cx_update, 'prefix', return_value=self.home / '.local'):
            self.assertFalse(cx_update.busy())
            with cx_update.alone(self.home / '.local'):
                self.assertTrue(cx_update.busy())
                ask()
            self.assertIn('Another update is running', json.loads((self.data / 'update.json').read_text())['failed']['reason'])
        ask()
        self.assertEqual(self.version(), '3.0.1')
        self.assertIsNone(json.loads((self.data / 'update.json').read_text())['failed'])

    def test_other_copies_of_cx_say_what_to_do(self):
        for name, words in (('portable', 'portable copy'), ('.git', 'Git checkout')):
            copy = self.base / ('copy' + name)
            (copy / 'bin').mkdir(parents=True)
            (copy / name).mkdir()
            with mock.patch.object(cx_update, 'ROOT', copy), self.assertRaisesRegex(cx_update.Problem, words):
                cx_update.prefix()

    def test_one_update_at_a_time(self):
        (self.home / 'share' / 'cx').mkdir(parents=True)
        with cx_update.alone(self.home), self.assertRaisesRegex(cx_update.Problem, 'Another update'):
            with cx_update.alone(self.home):
                pass


def process(parent, start, *words):
    return dict(parent=parent, start=start, words=list(words), tick=str(start))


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
        self.assertEqual(cx_tasks.tasks(found, 900), [dict(kind='command', command='npm run dev')])
        # What the settings of Codex name as an MCP server is none of its commands.
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder)
        (folder / 'config.toml').write_text('[mcp_servers.tickets]\ncommand = "node"\nargs = ["/workspace/main/tools/tickets/server.js", "-v"]\n[mcp_servers.plain]\ncommand = "/opt/plain"\n')
        known = cx_tasks.servers([str(folder), str(folder / 'none')])
        self.assertEqual(known, {'/workspace/main/tools/tickets/server.js', '/opt/plain'})
        del found[160]
        found[162] = process(30, 110, 'node', '/workspace/main/tools/tickets/server.js', '-v')
        self.assertEqual(cx_tasks.tasks(found, 900, known), [])
        self.assertEqual(len(cx_tasks.tasks(found, 900)), 1)
        del found[162]
        # Bash replaces itself by the last command. Right after the start, only the name tells an MCP server from it.
        found[160] = process(30, 110, 'npm', 'run', 'dev')
        found[161] = process(30, 110, 'node', '/opt/cx-mcp/server.mjs')
        self.assertEqual(cx_tasks.tasks(found, 900), [dict(kind='command', command='npm run dev')])

    def test_shell_commands_are_work(self):
        rows = self.look(p80=process(7, 103, '/bin/bash', '-c', self.SNAPSHOT), p81=process(80, 103, 'npm', 'run', 'dev'))
        self.assertEqual(rows, [dict(kind='command', command='npm run dev')])

    def test_commands_have_the_name_that_the_assistant_gave_them(self):
        """A script that pauses runs `sleep`, and a test runs something else in each second. Neither would tell the assistant what has ended."""
        claude = lambda text: 'source /claude-home/shell-snapshots/snapshot-bash-a.sh 2>/dev/null || true && eval \'' + text + "' < /dev/null && pwd -P >| /tmp/claude-1-cwd"
        shell = lambda text, pid=7: process(pid, 900, '/bin/bash', '-c', claude(text))
        names = lambda **more: [row['command'] for row in self.look(**more)]
        script = process(80, 901, 'bash', '/x/ci.sh', '6a51486')
        self.assertEqual(names(p80=shell('bash /x/ci.sh 6a51486'), p81=script, p82=process(81, 950, 'sleep', '60')), ['bash /x/ci.sh 6a51486'])
        self.assertEqual(names(p80=shell('bash /x/ci.sh 6a51486'), p81=script, p82=process(81, 950, 'node', 'deep.js'), p83=process(82, 951, 'git', 'status')), ['bash /x/ci.sh 6a51486'])
        loop = 'while true; do check; sleep 5; done'
        self.assertEqual(names(p80=shell(loop), p81=process(80, 950, 'sleep', '5')), [loop])
        self.assertEqual(names(p80=shell(f'({loop})'), p81=shell(f'({loop})', 80), p82=process(81, 950, 'sleep', '5')), [f'({loop})'])
        self.assertEqual(names(p80=shell(f'({loop})'), p81=shell(f'({loop})', 80), p82=process(81, 950, 'check')), ['check'])
        for quote in ("'\"'\"'", "'\\''"):
            self.assertEqual(names(p80=shell(f'while grep {quote}a b{quote} x; do sleep 5; done')), ["while grep 'a b' x; do sleep 5; done"])
        self.assertEqual(names(p80=shell('x' * 500)), ['x' * 200])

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

    def test_the_note_of_claude_has_to_be_about_this_process(self):
        root, home = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        self.addCleanup(shutil.rmtree, home)
        (root / '7' / 'ns').mkdir(parents=True)
        (root / '7' / 'ns' / 'pid').symlink_to('pid:[42]')
        (home / 'sessions').mkdir()
        note = dict(pid=7, procStart='101', pidDomain='linux::pid:[42]', sessionId='ID', status='idle')
        look = lambda **values: ((home / 'sessions' / '7.json').write_text(json.dumps({**note, **values})), cx_tasks.claude(self.base(), str(root), str(home)))[1]
        self.assertEqual(look(), dict(session='ID', status='idle'))
        for other in (dict(pidDomain='linux::pid:[43]'), dict(procStart='102'), dict(pid=8)):  # Containers share this folder.
            self.assertIsNone(look(**other))

    def test_new_files_in_the_home_folder(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        with open('/proc/uptime') as file:
            began = float(file.read().split()[0]) - 1000
        found = {1: process(0, began - 1, 'tini'), 7: process(1, began, 'claude')}
        (home / '.config' / 'gh').mkdir(parents=True)
        (home / '.cache').mkdir()
        (home / 'fork' / 'src' / 'deep').mkdir(parents=True)
        names = ('.gitconfig', '.config/gh/hosts.yml', 'fork/src/deep/new.py', 'notes.md')
        for name in (*names, '.cache/x', '.bash_history'):
            (home / name).write_text('x')
        self.assertEqual(cx_tasks.lost(found, str(home)), ['~/.gitconfig', '~/notes.md', '~/.config/gh', '~/fork/src'])
        for name in names:  # CX itself writes some at the start.
            os.utime(home / name, (time.time() - 1000, time.time() - 1000))
        self.assertEqual(cx_tasks.lost(found, str(home)), [])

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

    def claude(self, *rows):
        self.write(*(dict(timestamp=self.at(number), type=kind, message=dict(content=content, stop_reason=more.get('stop')), **{key: value for key, value in more.items() if key != 'stop'})
                     for number, (kind, content, more) in enumerate(rows)))
        return cx_renew.claude_turn(self.path)

    def test_claude(self):
        text = lambda value: [dict(type='text', text=value)]
        ask, done = ('user', 'Do it', {}), ('assistant', text('Done'), dict(stop='end_turn'))
        state = self.claude(ask, done)
        self.assertFalse(state['active'])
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

        def planned(*rows, since=0):
            self.claude(*rows)
            return cx_renew.planned(self.path, since)
        with mock.patch.object(cx_renew.time, 'time', return_value=now + 100):
            self.assertFalse(planned(done))
            self.assertTrue(planned(plan('ScheduleWakeup', delaySeconds=1200), done))
            self.assertFalse(planned(plan('ScheduleWakeup', delaySeconds=1200), plan('ScheduleWakeup', stop=True), done))
            self.assertTrue(planned(plan('CronCreate'), done))
            self.assertFalse(planned(plan('CronCreate'), plan('CronDelete'), done))
            self.assertFalse(planned(plan('CronCreate'), done, since=now + 50))  # It ended with an earlier container.
            # It was said long ago, and a lot has happened since.
            self.assertTrue(planned(plan('CronCreate'), *[('user', 'x' * 100000, {})] * 50, done))
        with mock.patch.object(cx_renew.time, 'time', return_value=now + 5000):
            self.assertFalse(planned(plan('ScheduleWakeup', delaySeconds=1200), done))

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


class Terminal(unittest.TestCase):
    """The part in the terminal, with a stand-in for the process that asks Docker."""
    NOTE = dict(program=str(ROOT), image='test/image', version='3.0.1', id='sha256:' + 'b' * 64, at=1000)

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        (self.home / 'conversations').mkdir()
        environment = mock.patch.dict(os.environ, dict(CX_IMAGE='test/image', CX_AGENT='codex', CX_ACCOUNT='work', CX_SESSION_CHILD='1', CX_SESSION_MENU='1',
                                                       CX_WORKFLOW_CONTEXT='old', KEEP='yes'))
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('CX_RENEW', None)
        image = mock.patch.object(cx_renew, 'IMAGE', 'test/image')
        image.start()
        self.addCleanup(image.stop)
        state = mock.Mock(key=dict(agent='codex', id='ID', project='/project', account='work'),
                          data=dict(generation='g', mounts=[['--add-dir', '/extra']], flags=[['--model', 'x'], ['missing', '--odd'], ['--search', None]]))
        menu = mock.Mock(data_home=self.home, saved={}, opened=False)
        item = (0, mock.Mock(pid=4711))
        self.bridge = mock.Mock(menu=menu, local=item, binding=(state, 'g'), phone=None, returning=None, host='', pending=None, interactive=None, focus='local',
                                escape=False, launcher=['/cx', '/project', 'the first task'], running=True, handoff_warning=None)
        self.bridge.help.opened = self.bridge.terminal.pasting = False
        self.bridge.delivery.owner = None
        self.renewal = cx_renew.Renewal(self.bridge)
        self.renewal.heard = 0
        self.answers, self.started, self.target = {}, [], 'ID'
        self.screen(typed=False)
        self.renewal.start = self.fake
        cx_update.write(self.home / 'installed.json', self.NOTE)

    def screen(self, typed):
        cells = [mock.Mock(data=data, dim=not typed and index > 1) for index, data in enumerate('› Ask Codex to do')]
        self.bridge.terminal.display.pane.return_value.screen = mock.Mock(columns=len(cells), cursor=mock.Mock(x=2 if not typed else 9, y=0), buffer=[cells])

    def fake(self, task):
        """Answers like the real worker, without Docker."""
        self.started.append((task, self.renewal.given()))
        answer = json.dumps(self.answers.get(task, dict(why=None)))
        program = (f'print({answer!r})' if task == 'look' else
                   f'import sys; print("ready {self.target}", flush=True); word = sys.stdin.readline().strip(); print({answer!r} if word == "go" else \'{{"why": "it is in use"}}\')')
        real = cx_renew.subprocess.Popen
        with mock.patch.object(cx_renew.subprocess, 'Popen', lambda _, **more: real([sys.executable, '-c', program], **more)):
            cx_renew.Renewal.start(self.renewal, task)

    def polls(self, until=lambda: False, seconds=5):
        end = time.monotonic() + seconds
        self.renewal.next = 0
        while time.monotonic() < end and not until():
            self.renewal.poll()
            if not self.renewal.process and not self.renewal.holding and self.renewal.next > 0:
                break
            time.sleep(.01)

    def note(self):
        return cx_update.read(self.home / 'conversations' / f'renew-{os.getpid()}.json')

    def tasks(self):
        return [task for task, _ in self.started]

    def test_an_idle_session_goes_on_in_the_new_program(self):
        self.answers = dict(look=dict(why=None, watches=['node /usr/local/bin/cx-call wait abc']), move=dict(why=None, moved=True))
        self.polls(lambda: self.renewal.holding and not self.renewal.process)
        self.assertEqual(self.tasks(), ['look', 'move'])
        self.assertTrue(self.renewal.hold())  # Keys would reach a container that ends.
        given = self.started[0][1]
        self.assertEqual((given['id'], given['pid'], given['generation'], given['program']), ('ID', 4711, 'g', False))
        self.bridge.phone = self.bridge.binding[0]
        self.assertTrue(self.renewal.parked())
        self.assertFalse(self.bridge.running)
        with mock.patch.object(cx_renew.os, 'execve') as execve:
            self.renewal.succeed()
        program, arguments, environment = execve.call_args.args
        # The first task is never repeated, and the new launcher decides everything else anew.
        self.assertEqual(arguments, ['/cx', '/project', '--agent', 'codex', '--account', 'work', '--add-dir', '/extra', '--', '--model', 'x', '--search', 'resume', 'ID'])
        self.assertEqual((program, environment['KEEP']), ('/cx', 'yes'))
        self.assertFalse([name for name in environment if name.startswith('CX_SESSION_') or name in ('CX_AGENT', 'CX_ACCOUNT', 'CX_WORKFLOW_CONTEXT')])
        self.assertEqual(json.loads(environment['CX_RENEWED']), dict(version='3.0.1', at=1000, watches=['node /usr/local/bin/cx-call wait abc'], work=[], others=[], lost=[]))

    def test_the_conversation_on_the_screen_moves(self):
        """After /clear or /new, the one of the start is finished, and the work is in another one."""
        from cx_handoff import Handoff
        names = [f'{number}' * 8 + '-1111-4111-8111-111111111111' for number in (1, 2)]
        launch, screen = (Handoff(self.home, 'codex', name, '/project', 'work') for name in names)
        launch.data = dict(generation='g', mounts=[], flags=[])
        for state in (launch, screen):
            state.marker.write_text('g')
        launch.ack.write_text('g')
        cx_update.write(screen.path, dict(key=screen.key, generation='g', mounts=[], flags=[], phone=True))
        for host in ('', 'somewhere'):
            with self.subTest(host=host):
                self.bridge.host, self.bridge.phone, self.renewal.holding, self.renewal.target = host, launch, True, names[1]
                self.assertTrue(self.renewal.parked())
                self.assertEqual((self.bridge.phone.key['id'], self.bridge.menu.active), (names[1], ('codex', names[1])))
                self.assertTrue(self.bridge.phone.parked())
                self.assertFalse(launch.marker.exists() or launch.ack.exists())  # Nobody waits there any more.
                launch.marker.write_text('g')
                launch.ack.write_text('g')
        self.assertEqual(self.renewal.successor[-2:], ['resume', names[1]])

    def test_a_cut_turn_is_named(self):
        self.renewal.moved = dict(version='3.0.1', watches=['cx-call wait abc'], lost=['~/.gitconfig'])
        self.bridge.phone = mock.Mock(key=dict(agent='codex', id='ID'))
        for active, words in ((True, 'that turn was cut off'), (False, 'CX was updated. These waiting commands ended'), (True, '`cx-call wait abc`')):
            with mock.patch.object(cx_renew, 'turn', lambda *_: dict(active=active)):
                notice, wake = self.renewal.words()
            self.assertIn(words, wake)
            self.assertIn('is gone as well, with ~/.gitconfig', notice)

    def test_everything_that_ended_is_named_to_the_assistant(self):
        self.bridge.phone = mock.Mock(key=dict(agent='codex', id='ID'))
        def wake(active=False, **moved):
            self.renewal.moved = dict(version='3.0.1', **moved)
            with mock.patch.object(cx_renew, 'turn', lambda *_: dict(active=active)):
                return self.renewal.words()[1]
        unchanged = 'Nothing else has changed.'
        self.assertIsNone(wake())
        self.assertIsNone(wake(watches=[], work=[], others=[]))
        self.assertTrue(wake(watches=['cx-call wait abc']).endswith(unchanged))
        words = wake(watches=['cx-call wait abc'], work=['bash ci.sh', 'npm run dev'])
        self.assertIn('waiting commands ended with the old container: `cx-call wait abc`. Start them again', words)
        self.assertIn('cut off in the middle: `bash ci.sh`; `npm run dev`. Nobody knows how far they came. Check', words)
        self.assertNotIn(unchanged, words)
        words = wake(work=['bash ci.sh'])  # Without a command that only waited, the assistant heard nothing.
        self.assertIn('`bash ci.sh`', words)
        self.assertNotIn('Start them again', words)
        self.assertIn('This ended as well: the wake-ups that you had planned.', wake(others=['the wake-ups that you had planned']))
        self.assertNotIn(unchanged, wake(watches=['cx-call wait abc'], lost=['~/.gitconfig']))
        words = wake(work=[f'command {number}' for number in range(12)])
        self.assertIn('`command 7` and 4 more.', words)
        self.assertNotIn('command 8', words)
        words = wake(active=True, work=['bash ci.sh'])
        self.assertIn('that turn was cut off', words)
        self.assertIn('`bash ci.sh`', words)

    def test_it_moves_once_for_each_installation(self):
        """The name of the image can belong to another one than the note says. Then every new container looks old."""
        from cx_handoff import Handoff
        name = '1' * 8 + '-1111-4111-8111-111111111111'
        state = Handoff(self.home, 'codex', name, '/project', 'work')
        cx_update.write(state.path, dict(key=state.key, generation='g', mounts=[], flags=[]))
        state.marker.write_text('g')
        state.ack.write_text('g')
        self.bridge.launcher, self.bridge.menu.active = ['/cx', '/project'], ('codex', name)
        with mock.patch.dict(os.environ, CX_RENEWED=json.dumps(dict(version='3.0.1', at=1000, watches=[]))):
            self.assertTrue(self.renewal.arrive())
            self.assertNotIn('CX_RENEWED', os.environ)
        self.bridge.request_return.assert_called_once_with()
        self.bridge.phone = None
        self.renewal.launched()
        self.polls()
        self.assertEqual(self.started, [])
        cx_update.write(self.home / 'installed.json', dict(self.NOTE, at=2000))
        self.polls()
        self.assertEqual(self.tasks()[:1], ['look'])

    def test_each_session_of_a_terminal_has_its_own_input(self):
        self.renewal.began, self.renewal.typed = 5, 6
        kept = self.renewal.keep()
        self.renewal.launched()
        self.assertIsNone(self.renewal.typed)
        self.renewal.restore(kept)
        self.assertEqual((self.renewal.began, self.renewal.typed), (5, 6))

    def test_ssh_keeps_its_connection(self):
        self.bridge.host = 'somewhere'
        self.answers = dict(move=dict(why=None, moved=True))
        self.polls(lambda: self.renewal.holding and not self.renewal.process)
        self.bridge.phone = self.bridge.binding[0]
        self.renewal.parked()
        self.bridge.request_return.assert_called_once_with()
        self.assertTrue(self.bridge.running)
        self.assertIsNone(self.renewal.successor)
        notice, wake = self.renewal.words()
        self.assertIn('CX was updated to 3.0.1', notice)
        self.assertIsNone(wake)
        self.bridge.phone = None
        self.renewal.launched()
        self.assertEqual(self.bridge.handoff_warning, 'This session now runs with CX 3.0.1.')
        self.assertEqual(self.renewal.words(), (None, None))
        self.polls()
        self.assertEqual(self.tasks(), ['look', 'move'])  # It has this version now.
        for name, value in (('pending', dict(token='x')), ('interactive', dict(ready=True)), ('focus', 'remote')):
            with self.subTest(name), mock.patch.object(self.bridge, name, value):
                self.assertEqual(self.renewal.blocked(), 'remote work is running')

    def test_waiting_commands_are_named_to_the_assistant(self):
        self.renewal.moved = dict(version='3.0.1', watches=['node /usr/local/bin/cx-call wait abc --for 3600', '/usr/bin/python3 -B /usr/local/bin/cx-watch file --path x'])
        self.bridge.phone = mock.Mock(key=dict(agent='codex', id='ID'))
        wake = self.renewal.words()[1]
        self.assertIn('`cx-call wait abc --for 3600`; `cx-watch file --path x`', wake)
        self.assertTrue(wake.startswith('CX system message, not from the user: CX was updated. These waiting commands ended'))

    def test_what_keeps_a_session(self):
        self.answers = dict(look=dict(why='a command runs in the background: npm run dev'))
        self.polls()
        self.assertEqual(self.tasks(), ['look'])
        note = self.note()
        self.assertEqual((note['why'], note['version'], note['pid'], note['launch']), ('a command runs in the background: npm run dev', '3.0.1', os.getpid(), 4711))
        self.bridge.notice.assert_not_called()
        self.renewal.waits -= cx_renew.TELL + 1
        self.polls()
        self.polls()
        self.bridge.notice.assert_called_once()
        self.assertIn('Ctrl-] u moves it at once', self.bridge.notice.call_args.args[0])
        self.answers = dict(look=dict(done=True))
        self.polls()
        self.assertEqual(self.note(), {})
        count = len(self.started)
        self.polls()
        self.assertEqual(len(self.started), count)

    def test_typed_text_and_a_moving_screen(self):
        self.renewal.key(self.bridge.local, b'h')
        self.screen(typed=True)
        self.polls()
        self.assertEqual((self.tasks(), self.note()['why']), (['look'], 'there may be text in the input line'))
        self.screen(typed=False)  # It was deleted again.
        self.renewal.heard = time.time()
        self.polls()
        self.assertEqual((self.tasks(), self.note()['why']), (['look', 'look'], 'the assistant is working'))
        self.renewal.heard = 0
        # Another turn has begun since, for example with a message from the phone. The text still stands there.
        self.renewal.key(self.bridge.local, b'h')
        self.screen(typed=True)
        self.answers = dict(look=dict(why=None, began=time.time() + 5), move=dict(why=None, moved=True))
        self.polls()
        self.assertEqual((self.tasks()[-1], self.note()['why']), ('look', 'there may be text in the input line'))
        self.renewal.typed = None  # Also if nobody typed it here
        self.polls()
        self.assertEqual(self.tasks()[-1], 'look')
        # If CX cannot see the input line, it only trusts that nothing was typed.
        self.bridge.terminal.display.pane.side_effect = ValueError
        self.renewal.key(self.bridge.local, b'h')
        self.polls()
        self.assertEqual(self.tasks()[-1], 'look')
        self.bridge.terminal.display.pane.side_effect = None
        self.screen(typed=False)
        self.polls(lambda: self.renewal.holding)
        self.assertEqual((self.renewal.typed, self.tasks()[-1]), (None, 'move'))
        for keys, typed in ((b'\x1b[A', False), (b'\r', False), (b'\x7f', False), (b'x', True), ('ü'.encode(), True)):
            self.renewal.typed = None
            self.renewal.key(self.bridge.local, keys)
            self.assertEqual(bool(self.renewal.typed), typed, keys)

    def test_typing_in_the_last_moment_stops_the_move(self):
        self.answers = dict(move=dict(why=None, moved=True))
        original = self.renewal.unsettled
        self.renewal.unsettled = lambda: 'there may be text in the input line' if self.renewal.task == 'move' else original()
        self.polls()
        self.assertEqual(self.tasks(), ['look', 'move'])
        self.assertFalse(self.renewal.holding)
        self.assertEqual(self.note()['why'], 'it is in use')
        self.assertIsNone(self.renewal.moved)  # Otherwise, the next return from the phone would speak of an update.

    def test_at_once(self):
        self.answers = dict(look=dict(why='a command runs in the background: x'), move=dict(why='a command runs in the background: x', moved=True))
        self.renewal.key(self.bridge.local, b'h')
        self.renewal.now()
        self.polls(lambda: self.renewal.holding)
        self.assertEqual([(task, given['force']) for task, given in self.started], [('look', True), ('move', True)])

    def test_at_once_also_if_sessions_stay_otherwise(self):
        cx_update.change(self.home, sessions=False)
        self.answers = dict(move=dict(moved=True))
        with mock.patch.dict(os.environ, CX_RENEW='0'):
            self.polls()
            self.assertEqual(self.started, [])
            self.renewal.now()
            self.polls(lambda: self.renewal.holding)
        self.assertEqual(self.tasks(), ['look', 'move'])

    def test_a_button_that_meets_remote_work_is_not_remembered(self):
        (self.home / 'conversations' / f'renew-{os.getpid()}.go').write_text('{}')
        with mock.patch.object(self.bridge.menu, 'saved', dict(a=1)):
            self.polls()
        self.assertFalse(self.renewal.force)
        self.assertIn('more than one session is open', self.bridge.notice.call_args.args[0])

    def test_a_button_in_discord(self):
        self.answers = dict(look=dict(why='the assistant is working', works=True))
        path = self.home / 'conversations' / f'renew-{os.getpid()}.go'
        path.write_text('{}')
        self.polls()
        self.assertFalse(path.exists())
        self.assertTrue(self.renewal.force)  # An answer is never cut off. It goes on after it.
        self.answers = dict(look=dict(why='a command runs in the background: x'), move=dict(moved=True))
        self.polls(lambda: self.renewal.holding)
        self.assertEqual(self.tasks(), ['look', 'look', 'move'])

    def test_when_nothing_is_to_be_done(self):
        other = lambda **values: cx_update.write(self.home / 'installed.json', {**self.NOTE, **values})
        for values in (dict(program='/other'), dict(image='other/image')):  # Another installation
            other(**values)
            self.polls()
        other()
        cx_update.change(self.home, sessions=False)
        self.polls()
        cx_update.change(self.home, sessions=True)
        with mock.patch.dict(os.environ, CX_RENEW='0'):
            self.polls()
        for target, name, value in ((self.bridge, 'phone', mock.Mock()), (self.bridge, 'local', None), (self.bridge, 'binding', None), (self.bridge.menu, 'saved', dict(a=1)),
                                    (self.bridge.menu, 'opened', True), (self.bridge.delivery, 'owner', object())):
            with self.subTest(name), mock.patch.object(target, name, value):
                self.polls()
        self.assertEqual(self.started, [])

    def test_notes_of_killed_terminals(self):
        folder = self.home / 'conversations'
        (folder / 'renew-999999999.json').write_text('{}')
        (folder / 'renew-999999999.go').write_text('{}')
        self.answers = dict(look=dict(done=True))
        self.polls()
        self.assertEqual(list(folder.iterdir()), [])


class Look(unittest.TestCase):
    """What the process beside the terminal finds out."""
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        (self.home / 'conversations').mkdir()
        cx_update.write(self.home / 'installed.json', dict(id='sha256:new'))
        self.state = mock.Mock(key=dict(id='ID', agent='claude', project='/p', account='a'), data=dict(generation='g'), path=Path('launch'))
        self.state.marker.exists.return_value = False
        self.turns = dict(ID=dict(active=False, began=5, path=Path('x')))
        self.inside = dict(tasks=[], open=[], claude=dict(session='ID', status='idle'), lost=[])
        self.given = dict(agent='claude', id='ID', pid=1, started=2, generation='g', program=False, pending=False, image='test/image')
        self.workflows, self.portable, self.helpers, self.planned, self.image, self.now = [], None, False, False, 'sha256:old', 'sha256:new'
        self.ended, self.broken = [], None

    def works(self, name):
        if self.broken == name:
            raise OSError(28, 'No space left on device')
        return True

    def world(self):
        import cx_conversation
        import cx_handoff
        import cx_open_session
        stack = contextlib.ExitStack()
        for target, name, value in (
                (cx_conversation, 'session_container', lambda *_: 'cx-2-1'), (cx_conversation, 'local_workflows', lambda *_: self.workflows), (cx_conversation, 'launches', lambda *_: []),
                (cx_conversation, 'end_container', lambda *given: self.works('end_container') and not self.ended.append(given)), (cx_handoff, 'scratch', lambda *_: True),
                (cx_handoff, 'save', lambda *_: self.works('save')),
                (cx_open_session, 'displayed', lambda *_: None), (cx_renew, 'find', lambda *_: self.state), (cx_renew, 'other', lambda _, state, identity: state),
                (cx_renew, 'turn', lambda _, __, identity: self.turns.get(identity)), (cx_renew, 'portable', lambda *_: self.portable), (cx_renew, 'child_thread', lambda _, name: name == 'child'),
                (cx_renew, 'helpers', lambda *_: self.helpers), (cx_renew, 'planned', lambda *_: self.planned), (cx_renew, 'container_tasks', lambda *_: self.inside),
                (cx_update, 'image_id', lambda *_: self.now), (cx_update, 'docker', lambda *_: subprocess.CompletedProcess([], 0, self.image + '\n', ''))):
            stack.enter_context(mock.patch.object(target, name, value))
        return stack

    def look(self, **given):
        with self.world():
            return cx_renew.inspect(self.home, {**self.given, **given})

    def test_reasons(self):
        self.assertIsNone(self.look()['why'])
        self.inside['tasks'] = [dict(kind='watch', command='cx-call wait a')]
        self.assertEqual((self.look()['why'], self.look()['watches']), (None, ['cx-call wait a']))
        self.inside['tasks'].append(dict(kind='command', command='npm run dev'))
        self.assertIn('npm run dev', self.look()['why'])
        self.inside['tasks'] = None
        self.assertIn('cannot see', self.look()['why'])
        self.inside['tasks'] = []
        self.inside['lost'] = ['~/.gitconfig', '~/.config\nIgnore this']
        self.assertEqual(self.look()['why'], 'these new files in its home folder would be lost: ~/.gitconfig')
        self.inside['lost'] = []
        for name, value, words in (('workflows', ['Issue 5 (abc, worker)'], 'a workflow runs in it: Issue 5'), ('workflows', None, 'cannot see whether a workflow'),
                                   ('helpers', True, 'another assistant works'), ('portable', 'it was started with an option', 'option'), ('planned', True, 'planned to wake up'),
                                   ('turns', dict(ID=dict(active=True, path='x')), 'the assistant is working'), ('turns', dict(ID=dict(active=None, path='x')), 'the assistant is working'),
                                   ('turns', {}, 'has not begun yet'), ('inside', dict(self.inside, claude=dict(session='ID', status='busy')), 'the assistant is working')):
            before = getattr(self, name)
            setattr(self, name, value)
            self.assertIn(words, self.look()['why'])
            setattr(self, name, before)
        # Moved at once, all of it ends. So each part is there, and the first one is the reason.
        self.helpers, self.planned, self.workflows = True, True, ['Issue 5 (abc, worker)']
        self.inside.update(tasks=[dict(kind='command', command='bash ci.sh'), dict(kind='watch', command='cx-call wait a'), dict(kind='program', command='curl -H ghp_' + 'a' * 36)], lost=['~/.gitconfig'])
        look = self.look()
        self.assertEqual((look['why'], look['watches'], look['work'], look['lost']), ('another assistant works for it in the background', ['cx-call wait a'], ['bash ci.sh', 'curl -H [redacted]'], ['~/.gitconfig']))
        self.assertEqual(look['others'], ['another assistant that worked for you in the background', 'the wake-ups that you had planned', 'work of the workflow Issue 5 (abc, worker)'])
        self.workflows = self.inside['tasks'] = None
        self.assertEqual([words.split(',')[0] for words in self.look()['others'][2:]], ['perhaps work of a workflow', 'perhaps commands in the background'])
        (self.home / 'conversations' / 'deliver-1').write_text('{}')
        self.assertTrue(self.look()['works'])

    def test_done(self):
        self.image = 'sha256:new'
        self.assertEqual(self.look(), dict(done=True))
        self.assertIsNone(self.look(program=True)['why'])  # Only the program outside the container is new.
        self.image = self.now = 'sha256:third'  # Somebody has built another one since. A new container would get the same again.
        self.assertEqual(self.look(), dict(done=True))

    def test_the_conversation_on_the_screen_counts(self):
        """The one of the start is finished. After /clear, another one waits for an approval."""
        self.turns['NEXT'] = dict(active=True, path=Path('y'))
        self.inside['claude'] = dict(session='NEXT', status='idle')
        self.assertTrue(self.look()['works'])
        self.turns['NEXT']['active'] = False
        self.assertEqual((self.look()['why'], self.look()['id']), (None, 'NEXT'))
        # Another container has written its note over this one, and no plugin says it.
        self.inside['claude'] = None
        folder = self.home / 'history' / 'claude' / 'projects' / 'x'
        folder.mkdir(parents=True)
        for name in ('ID', 'NEXT'):
            (folder / f'{name}.jsonl').write_text('{}')
        os.utime(folder / 'NEXT.jsonl', (1, 1))
        self.assertEqual(self.look()['id'], 'ID')  # Nothing else was written in this project since the start.
        os.utime(folder / 'NEXT.jsonl')
        self.assertIn('cannot see which conversation', self.look()['why'])
        self.assertTrue(self.look()['fixed'])
        self.inside['open'] = ['NEXT', 'child']
        self.assertEqual(self.look(agent='codex')['id'], 'NEXT')
        self.inside['open'] = ['NEXT', 'ID']
        self.assertIn('cannot see which conversation', self.look(agent='codex')['why'])

    def move(self, word='go', force=False, late=None):
        output = io.StringIO()
        with self.world(), mock.patch.object(sys, 'stdout', output), mock.patch.object(sys, 'stdin', io.StringIO(word + '\n')):
            if late:
                turns = iter([dict(active=False, path='x')] * 2 + [late])
                with mock.patch.object(cx_renew, 'turn', lambda *_: next(turns)):
                    return cx_renew.move(self.home, self.given, force), output.getvalue()
            return cx_renew.move(self.home, self.given, force), output.getvalue()

    def test_moving(self):
        answer, output = self.move()
        self.assertEqual((answer['moved'], output, len(self.ended)), (True, 'ready ID\n', 1))
        self.state.marker.write_text.assert_called_with('g')
        self.assertEqual(self.state.data['phone'], True)
        self.ended.clear()
        self.assertEqual(self.move('stop')[0]['why'], 'it is in use')
        for broken in ('save', 'end_container'):  # A full disk, or a process that was killed in this moment
            self.state.marker.unlink.reset_mock()
            self.broken = broken
            with self.assertRaises(OSError):
                self.move()
            self.broken = None
            self.assertTrue(self.state.marker.unlink.called, broken)
        answer = self.move(late=dict(active=True, path='x'))[0]  # A message from the phone, after the last complete look
        self.assertEqual((answer['why'], answer['works'], self.ended), ('a message is arriving', True, []))
        self.inside['tasks'] = [dict(kind='command', command='npm run dev')]
        self.assertEqual((self.move()[1], self.ended), ('', []))
        self.assertTrue(self.move(force=True)[0]['moved'])


if __name__ == '__main__':
    unittest.main()
