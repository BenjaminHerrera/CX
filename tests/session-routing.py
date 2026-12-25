"""End-to-end startup/exit routing using fake Docker/SSH and real CX PTYs."""
import errno
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ID = '11111111-1111-4111-8111-111111111111'


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='.cx-test-routing-')
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(self.close)
        self.root = Path(self.temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith('CX_')}
        self.env.update(PATH=str(self.bin)+':'+os.environ['PATH'], HOME=str(self.root),
                        CX_DATA_HOME=str(self.root/'data'), TERM='xterm-256color',
                        CX_TEST_ROWS=str(self.root/'rows.json'))
        self.write('docker', '#!'+sys.executable+'\n'+"""import json, os, sys
args = sys.argv[1:]
if args[:2] == ['image', 'inspect']:
    print('2' if any('io.cx.ssh-agents' in arg for arg in args) else '1')
elif '/opt/cx-session-tools/cx-session-menu.mjs' in args:
    request = json.load(sys.stdin)
    rows = json.load(open(os.environ['CX_TEST_ROWS']))
    if request['op'] == 'list':
        print(json.dumps(rows))
    else:
        print('{"ok":true}')
elif '--cx-session' in args:
    model = args[args.index('--model')+1] if '--model' in args else ''
    if os.environ.get('CX_TEST_OWNER_LOG'):
        with open(os.environ['CX_TEST_OWNER_LOG'], 'a') as output:
            output.write(json.dumps(dict(owner=os.environ.get('CX_WORKFLOW_HOST_OWNER'), registry=os.environ.get('CX_WORKFLOW_PROJECTION_DIR')))+'\\n')
    print('ASSISTANT START '+model, flush=True)
    sys.stdin.readline()
    sys.exit(int(os.environ.get('CX_TEST_NATIVE_STATUS', '0')))
""")
        self.write('ssh', """#!/bin/bash
if [[ " $* " == *' -G '* ]]; then echo 'sessiontype default'; exit; fi
printf 'SSH LOGIN: '
read -r answer
[[ $answer == login ]] || exit 4
exec /bin/sh -c "${@: -1}"
""")
        self.write('bash', """#!/bin/sh
if [ "$*" = '--login -i' ]; then exec /bin/bash --noprofile --norc -i; fi
exec /bin/bash "$@"
""")
        for agent in ('codex', 'claude'):
            subprocess.run([str(ROOT/'bin/cx'), 'accounts', 'add', '--agent', agent,
                            '--account', 'work', '--auth', 'subscription'],
                           env=self.env, capture_output=True, check=True)
        self.output = b''

    def write(self, name, data):
        file = self.bin / name
        file.write_text(data)
        file.chmod(0o755)

    def launch(self, agent, arguments=(), ssh=False, rows=None, error=None):
        self.close()
        rows = [dict(updated=1, project='/project', **row) for row in (rows or [])]
        (self.root/'rows.json').write_text(json.dumps({'error': error} if error else {'rows': rows}))
        self.master, slave = pty.openpty()
        args = [str(ROOT/'bin/cx'), str(self.project), '--agent', agent, '--account', 'work']
        if ssh:
            args += ['--ssh', 'fixture', '--remote-dir', str(self.project)]
        args += list(arguments)

        self.process = subprocess.Popen(args, stdin=slave, stdout=slave, stderr=slave,
                                        env=self.env, start_new_session=True)
        os.close(slave)
        self.closed = False
        if ssh:
            self.until(b'SSH LOGIN:')
            os.write(self.master, b'login\r')

    def close(self):
        if not hasattr(self, 'process') or self.closed:
            return
        self.closed = True
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        os.close(self.master)

    def until(self, token):
        deadline = time.monotonic()+10
        while token not in self.output:
            self.assertLess(time.monotonic(), deadline, self.output[-1800:].decode(errors='replace'))
            if select.select([self.master], [], [], .1)[0]:
                try:
                    self.output += os.read(self.master, 65536)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    self.fail(self.output[-1800:].decode(errors='replace'))
        # Keep trailing bytes so fast helper/PTY writes do not get lost.
        end = self.output.index(token)+len(token)
        self.output = self.output[end:]

    def test_startup_new_and_normal_exit_return_to_menu_for_local_and_ssh_both_clis(self):
        for agent in ('codex', 'claude'):
            for ssh in (False, True):
                with self.subTest(agent=agent, ssh=ssh):
                    row = dict(agent=agent, id=ID, name='Routing fixture', archived=False)
                    self.launch(agent, ['--model', 'chosen'], ssh=ssh, rows=[row])
                    self.until(b'Routing fixture')
                    os.write(self.master, b'n')
                    if agent == 'claude':  # Asked once per project, also inside the menu.
                        self.until(b'[y/N]')
                        os.write(self.master, b'y\r')
                    self.until(b'ASSISTANT START')
                    self.until(b'chosen')
                    trusted = self.root/'data'/'trusted-projects'
                    self.assertEqual(trusted.exists(), agent == 'claude')
                    trusted.unlink(missing_ok=True)
                    os.write(self.master, b'\r')
                    self.until(b'Assistant exited.')
                    os.write(self.master, b'\x1dq')
                    self.process.wait(timeout=8)
                    self.close()
                    self.output = b''

    def test_supervisor_owner_is_created_and_retained_across_foreground_sessions(self):
        log = self.root/'owners.jsonl'
        self.env['CX_TEST_OWNER_LOG'] = str(log)
        self.launch('codex')
        self.until(b'ASSISTANT START')
        os.write(self.master, b'\r')
        self.until(b'Assistant exited.')
        self.until(b'Active: native/new session')
        os.write(self.master, b'n')
        self.until(b'ASSISTANT START')
        deadline = time.monotonic()+3
        while len(log.read_text().splitlines()) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        owners = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual(len(owners), 2)
        self.assertRegex(owners[0]['owner'], r'^[a-f0-9-]{36}$')
        self.assertEqual(owners[0], owners[1])
        self.assertTrue(Path(owners[0]['registry']).is_dir())
        os.write(self.master, b'\x1dq')
        self.process.wait(timeout=8)

    def test_codex_policy_options_route_to_sessions_locally_and_over_ssh(self):
        policies = [
            ['--sandbox', 'workspace-write'], ['--ask-for-approval', 'on-request'],
            ['-s', 'workspace-write'], ['-a', 'on-request'],
            ['--sandbox=workspace-write'], ['--ask-for-approval=on-request'],
            ['-sworkspace-write'], ['-aon-request'],
        ]
        for policy in policies:
            for ssh in (False, True):
                with self.subTest(policy=policy, ssh=ssh):
                    row = dict(agent='codex', id=ID, name='Policy fixture', archived=False)
                    self.launch('codex', policy, ssh=ssh, rows=[row])
                    self.until(b'Policy fixture')
                    self.assertNotIn(b'ASSISTANT START', self.output)
                    os.write(self.master, b'\x1dq')
                    self.process.wait(timeout=8)
                    self.close()
                    self.output = b''

    def test_empty_history_starts_fresh_and_archived_only_history_is_visible(self):
        self.launch('codex')
        self.until(b'ASSISTANT START')
        os.write(self.master, b'\x1dq')
        self.process.wait(timeout=8)
        self.close()
        self.output = b''
        self.launch('claude', rows=[dict(agent='claude', id=ID, name='Archived fixture', archived=True)])
        self.until(b'Archived fixture')
        self.until(b'Archived conversations available')
        os.write(self.master, b'\x1dq')
        self.process.wait(timeout=8)

    def test_discovery_failure_stays_visible_until_deliberate_new_action(self):
        self.launch('codex', error='Fixture history failure')
        self.until(b'Fixture history failure')
        self.assertNotIn(b'ASSISTANT START', self.output)
        os.write(self.master, b'n')
        self.until(b'ASSISTANT START')
        os.write(self.master, b'\x1dq')
        self.process.wait(timeout=8)

    def test_failed_explicit_task_returns_native_status(self):
        self.env['CX_TEST_NATIVE_STATUS'] = '17'
        self.launch('codex', ['an initial task'])
        self.until(b'ASSISTANT START')
        os.write(self.master, b'\r')
        self.assertEqual(self.process.wait(timeout=8), 17)

    def test_explicit_task_and_resume_uuid_bypass_startup_menu(self):
        for arguments in (['an initial task'], ['resume', ID], ['resume', '--last'],
                          ['-s', 'workspace-write', '-a', 'on-request', 'an initial task'],
                          ['--sandbox=workspace-write', 'an initial task'],
                          ['-s', 'workspace-write', '-a', 'on-request', 'exec', 'task'],
                          ['--sandbox', 'workspace-write', 'exec', 'task']):
            with self.subTest(arguments=arguments):
                self.launch('codex', arguments, rows=[dict(agent='codex', id=ID, name='Must stay hidden')])
                self.until(b'ASSISTANT START')
                self.assertNotIn(b'Must stay hidden', self.output)
                os.write(self.master, b'\r')
                self.assertEqual(self.process.wait(timeout=8), 0)
                self.close()
                self.output = b''


if __name__ == '__main__':
    unittest.main()
