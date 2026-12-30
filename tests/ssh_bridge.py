#!/usr/bin/env python3
"""Offline bridge tests: real PTYs, fake host SSH, no Docker/model requests."""
import importlib.util
import json
import os
# Hermetic: the developer's selected CX/Claude/Codex session must not change results.
for _name in [name for name in os.environ if name.startswith(('CX_', 'CLAUDE', 'CODEX_')) and name != 'CX_TEST_TMP'] + ['AI_AGENT']:
    os.environ.pop(_name, None)
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import termios
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('bridge', ROOT / 'bin/cx-ssh-bridge.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.cx-test-ssh-', dir=ROOT)
        self.home = Path(self.temp.name)
        fake = self.home / 'ssh'
        fake.write_text('#!/bin/bash\nprintf "AUTH challenge: "\nread -rs answer\nprintf "\\n"\n[[ "$answer" == test-code ]] || exit 1\nexec bash --noprofile --norc -i\n')
        fake.chmod(0o755)
        self.oldpath = os.environ['PATH']
        os.environ['PATH'] = str(self.home) + ':' + self.oldpath
        self.bridge = module.Bridge('delta-alias', str(self.home), ['/bin/true'])
        self.bridge.remote = self.bridge.spawn(['ssh', '-tt', 'delta-alias'])
        # These tests drive the bridge without a real user terminal.
        self.bridge.resize = lambda *args: None
        self.bridge.notice = lambda *args: None
        self.bridge.start_local = lambda: None
        self.receive, self.send = socket.socketpair()
        self.receive.settimeout(.1)
        self.events = b''
        os.write(self.bridge.remote[0], b'test-code\n')
        self.bridge.activate()
        self.pump(lambda: self.bridge.ready)

    def tearDown(self):
        item = self.bridge.remote
        if item:
            os.killpg(item[1].pid, signal.SIGKILL)
            item[1].wait(timeout=3)
            os.close(item[0])
        self.receive.close()
        self.send.close()
        os.environ['PATH'] = self.oldpath
        self.temp.cleanup()

    def pump(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), deadline, 'PTY response timed out')
            ready, _, _ = select.select([self.bridge.remote[0]], [], [], .1)
            if ready:
                self.bridge.output(os.read(self.bridge.remote[0], 65536))

    def test_cancel_blocking_read(self):
        bridge = self.bridge
        bridge.send = Mock()
        key = str(module.uuid.uuid4())
        bridge.request(object(), dict(op='submit', command_id=key, command='read -rp "Username: " answer'))
        self.pump(lambda: b'Username: ' in bridge.jobs[key]['output'])
        bridge.request(object(), dict(op='cancel', command_id=key))
        self.pump(lambda: not bridge.pending)
        self.assertEqual(bridge.jobs[key]['exit_code'], 130)
        self.assertTrue(bridge.ready)
        next_key = str(module.uuid.uuid4())
        bridge.request(object(), dict(op='submit', command_id=next_key, command='pwd'))
        self.pump(lambda: not bridge.pending)
        self.assertIn(os.fsencode(self.home), bridge.jobs[next_key]['output'])

    def test_launch_failure_preserves_the_authenticated_supervisor(self):
        bridge = self.bridge
        del bridge.start_local
        bridge.launcher = ['cx', str(self.home)]
        bridge.runtime = str(self.home)
        bridge.menu = Mock(opened=False)
        original = bridge.remote
        with patch.object(module, 'terminal_launch', side_effect=OSError('unavailable')), patch.object(bridge, 'spawn') as spawn:
            bridge.complete_shell_setup(0)
            bridge.activate()
            spawn.assert_not_called()
        self.assertIs(bridge.remote, original)
        self.assertIsNone(bridge.local)
        self.assertIn('not started', bridge.handoff_warning)
        self.assertTrue(bridge.ready)

    def test_initial_handoff_opens_menu_after_successful_shell_setup(self):
        bridge = self.bridge
        bridge.menu = Mock(opened=False)
        bridge.start_local = Mock()
        bridge.offer_sessions = True
        bridge.ready, bridge.focus = False, 'remote'
        bridge.keyboard(b'\x1dc')
        self.assertIsNotNone(bridge.pending)
        bridge.menu.open.assert_not_called()
        self.pump(lambda: bridge.ready)
        bridge.menu.open.assert_called_once_with(start_if_empty=True)
        bridge.start_local.assert_not_called()
        self.assertFalse(bridge.offer_sessions)

    def test_failed_initial_setup_stays_on_remote_screen(self):
        bridge = self.bridge
        bridge.menu = Mock(opened=False)
        bridge.start_local = Mock()
        bridge.offer_sessions = True
        bridge.directory = str(self.home / 'missing')
        bridge.ready, bridge.focus = False, 'remote'
        bridge.activate()
        self.pump(lambda: bridge.pending is None)
        self.assertFalse(bridge.ready)
        self.assertEqual(bridge.focus, 'remote')
        bridge.menu.open.assert_not_called()
        bridge.start_local.assert_not_called()

    def test_custom_ssh_command_or_session_type_keeps_manual_startup(self):
        for config in ('remotecommand tmux attach\n', 'sessiontype none\n'):
            with self.subTest(config=config), patch.object(module.subprocess, 'run', return_value=Mock(stdout=config)):
                self.assertEqual(self.bridge.startup_command(['ssh', '-tt']), [])
                self.assertIsNone(self.bridge.startup_token)

    def test_startup_signal_is_consumed_across_fragments(self):
        bridge = self.bridge
        bridge.startup_token = b'startup-token'
        bridge.terminal.render = Mock()
        bridge.output(b'output\x1estart')
        bridge.terminal.render.assert_called_once_with(bridge.remote, b'output')
        self.assertIsNone(bridge.startup_status)
        bridge.output(b'up-token:1\x1fBash> ')
        bridge.terminal.render.assert_called_with(bridge.remote, b'Bash> ')
        self.assertIsNone(bridge.startup_token)
        self.assertEqual(bridge.startup_status, 1)

    def test_nested_bash_keeps_current_directory_after_startup(self):
        # Exercise the generated remote command without reading local profiles.
        bash = self.home / 'bash'
        bash.write_text('#!/bin/sh\nexec /bin/bash --noprofile --norc -i\n')
        bash.chmod(0o755)
        other = self.home / 'other directory'
        other.mkdir()
        with patch.object(module.subprocess, 'run', return_value=Mock(stdout='sessiontype default\n')):
            command, = self.bridge.startup_command(['ssh', '-tt'])

        change_directory = 'cd -- ' + module.shlex.quote(str(other))
        commands = (f"pwd\n{change_directory}\n"
                    "printf 'pwd\\nexit\\n' | /bin/bash --noprofile --norc -i\n"
                    "exit\n")
        result = subprocess.run(['/bin/sh', '-c', command], input=commands.encode(), cwd=ROOT,
                                capture_output=True, timeout=5, check=True)
        prefix = b'\x1e' + self.bridge.startup_token + b':'
        self.assertIn(prefix + b'0\x1f', result.stdout)
        self.assertEqual(result.stdout.count(prefix), 1)
        self.assertEqual(result.stdout.replace(prefix + b'0\x1f', b'').splitlines(),
                         [os.fsencode(self.home), os.fsencode(other)])

    def test_watch_uses_separate_batch_ssh_while_interactive_command_is_pending(self):
        (self.home / 'ssh').write_text("""#!/bin/bash
[[ " $* " == *' -T '* && " $* " == *' BatchMode=yes '* ]] || exit 4
exec /bin/sh -c "${@: -1}"
""")
        self.bridge.control_path = str(self.home / 'control')
        self.bridge.begin('sleep 2; printf interactive', self.send)
        read, write = socket.socketpair()
        with read:
            read.settimeout(3)
            self.bridge.request(write, {'op': 'watch', 'host': 'delta-alias',
                                        'command': 'printf independent; exit 255', 'timeout': 1000})
            with read.makefile() as response:
                result = json.loads(response.readline())
        self.assertEqual(result['status'], 255)
        self.assertEqual(module.base64.b64decode(result['out']), b'independent')
        self.assertIsNotNone(self.bridge.pending)
        self.pump(lambda: self.bridge.pending is None)
        self.assertEqual(self.bridge.watchers[0].wait(timeout=3), 0)

    def command(self, command):
        self.events = b''
        self.bridge.request(self.send, {'op': 'exec', 'command': command})
        self.pump(lambda: self.bridge.pending is None)
        while True:
            try:
                self.events += self.receive.recv(65536)
            except socket.timeout:
                break
        return [json.loads(line) for line in self.events.splitlines()]

    def test_state_output_and_status(self):
        import base64
        self.assertEqual(self.command("export CX_TEST='hello world'; cd /")[-1]['status'], 0)
        events = self.command('printf "%s:%s" "$CX_TEST" "$PWD"; false')
        output = b''.join(base64.b64decode(e['data']) for e in events if e['type'] == 'output')
        self.assertIn(b'hello world:/', output)
        self.assertEqual(events[-1]['status'], 1)

    def park_phone(self):
        import cx_handoff
        key = str(module.uuid.uuid4())
        state = cx_handoff.Handoff(self.home, 'codex', key, self.home, 'work')
        state.path.parent.mkdir(mode=0o700, exist_ok=True)
        state.marker.write_text('generation')
        self.bridge.binding = state, 'generation'
        self.assertTrue(self.bridge.park())
        self.assertIn('PHONE', self.bridge.terminal.display.header())

    def test_unclaimed_new_codex_preserves_closed_launch(self):
        bridge = self.bridge
        bridge.launcher = ['cx', str(self.home), '--agent', 'codex', '--account', 'work']
        bridge.menu = Mock(active=None, data_home=self.home)
        env = dict(CX_AGENT='codex', CX_ACCOUNT='work', CX_SSH_HOST=bridge.host, CX_SSH_BRIDGE_DIR=str(self.home))
        module.terminal_launch(bridge, bridge.launcher, env)
        source, generation = bridge.binding
        source.child().write_text(str(os.getpid()))
        self.assertFalse(bridge.park())
        self.assertFalse(source.child().exists())
        self.assertTrue(source.path.is_file())

    def test_new_codex_binds_once_and_returns_to_the_same_conversation(self):
        import cx_handoff
        bridge = self.bridge
        bridge.launcher = ['cx', str(self.home), '--agent', 'codex', '--account', 'work']
        bridge.menu = Mock(active=None, data_home=self.home)
        env = dict(CX_AGENT='codex', CX_ACCOUNT='work', CX_SSH_HOST=bridge.host, CX_SSH_BRIDGE_DIR=str(self.home))
        module.terminal_launch(bridge, bridge.launcher, env)
        source, generation = bridge.binding
        source.child().write_text(str(os.getpid()))
        identity = str(module.uuid.uuid4())
        launch = dict(running=True, conversation=None, pid=os.getpid(), account='work', project=str(self.home),
                      pending=env['CX_HANDOFF_PENDING'])
        cx_handoff.bind_new(self.home, launch, identity)
        state = source.resolved(generation)
        self.assertIsNot(state, source)
        state.marker.write_text(generation)
        state.data.update(phone=True)
        module.save(state.path, state.data)
        self.assertTrue(bridge.park())
        self.assertEqual(bridge.menu.active, ('codex', identity))
        self.assertTrue(bridge.phone.parked())
        for _ in range(2):
            args = module.terminal_launch(bridge, bridge.launcher, env)
            self.assertEqual(args[-2:], ['resume', identity])
            Path(env['CX_HANDOFF_CANDIDATE']).replace(state.path)
            state.marker.write_text(bridge.binding[1])
            self.assertTrue(bridge.park())
            self.assertTrue(state.path.is_file())

    def test_legacy_approval_keeps_phone_and_connection_before_release(self):
        self.park_phone()
        bridge = self.bridge
        original = bridge.remote
        state = bridge.phone
        path = self.home / 'history/codex/sessions/2026/12/24' / f"rollout-{state.key['id']}.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(type='turn_context', payload=dict(approval_policy='untrusted'))))
        bridge.notice = Mock()
        bridge.start_local = Mock()
        bridge.request_return()
        bridge.returning.wait(timeout=5)
        bridge.poll_return()
        bridge.notice.assert_called_once_with(module.APPROVAL_WARNING)
        bridge.start_local.assert_not_called()
        self.assertIs(bridge.phone, state)
        self.assertIs(bridge.remote, original)
        self.assertTrue(state.ack.exists())
        self.assertTrue(state.marker.exists())

    def test_phone_refusals_recheck_each_enter(self):
        bridge = self.bridge
        self.park_phone()
        original = bridge.remote
        bridge.start_local = Mock()
        bridge.notice = Mock()
        with patch.object(module.subprocess, 'Popen') as launch:
            for status, words in ((5, 'replying'), (6, 'message'), (7, 'switch'), (1, 'Check Discord')):
                launch.return_value = Mock(returncode=status)
                bridge.keyboard(b'\r')
                bridge.poll_return()
                shown = bridge.notice.call_args.args[0]
                self.assertIn(words, shown)
                self.assertIn('Enter', shown)
                self.assertIs(bridge.remote, original)
                bridge.start_local.assert_not_called()
            launch.return_value = Mock(returncode=0)
            bridge.keyboard(b'\r')
            bridge.poll_return()
            self.assertEqual(launch.call_count, 5)
            bridge.start_local.assert_called_once()

    def test_phone_switch_during_tracked_command(self):
        bridge = self.bridge
        key = str(module.uuid.uuid4())
        command = 'export CX_TRACKED=yes; cd /; sleep .1; printf once >> ' + module.shlex.quote(str(self.home / 'runs')) + '; printf finished'
        request = dict(op='submit', command_id=key, command=command)
        bridge.request(self.send, request)
        self.receive.recv(65536)
        original = bridge.remote
        self.park_phone()
        self.pump(lambda: not bridge.pending)
        bridge.request(self.send, dict(op='poll', command_id=key))
        self.assertIn(b'finished', module.base64.b64decode(json.loads(self.receive.recv(65536))['data']))
        with patch.object(bridge, 'request_return') as returning:
            bridge.keyboard(b'\r')
            returning.assert_called_once()
        bridge.returning = Mock(returncode=1)
        bridge.start_local = Mock()
        bridge.poll_return()
        bridge.start_local.assert_not_called()
        bridge.returning = Mock(returncode=3)
        bridge.poll_return()
        bridge.start_local.assert_called_once()
        self.park_phone()
        bridge.request(self.send, request)
        self.receive.recv(65536)
        self.assertIs(bridge.remote, original)
        self.assertEqual((self.home / 'runs').read_text(), 'once')
        events = self.command('printf "%s:%s" "$PWD" "$CX_TRACKED"')
        self.assertIn(b'/:yes', b''.join(module.base64.b64decode(e['data']) for e in events if e['type'] == 'output'))
        bridge.request(self.send, dict(op='handoff', host='other', token='/other', mounts=['/etc']))
        self.assertEqual(json.loads(self.receive.recv(65536))['status'], 2)
        self.assertEqual(bridge.host, 'delta-alias')

    def test_tracked_command_uses_real_shell_and_survives_submit_client_close(self):
        self.bridge.focus = 'local'
        key = str(module.uuid.uuid4())
        self.bridge.request(self.send, dict(op='submit', command_id=key,
                            command='export CX_TRACKED=yes; printf tracked-output; false'))
        self.assertEqual(json.loads(self.receive.recv(65536))['state'], 'running')
        self.pump(lambda: self.bridge.pending is None)
        self.bridge.request(self.send, dict(op='poll', command_id=key))
        result = json.loads(self.receive.recv(65536))
        self.assertEqual(result['exit_code'], 1)
        self.assertIn(b'tracked-output', module.base64.b64decode(result['data']))
        events = self.command('printf "$CX_TRACKED"')
        self.assertIn(b'yes', b''.join(module.base64.b64decode(e['data']) for e in events if e['type'] == 'output'))

    def test_interactive_cpu_shell_with_real_pty(self):
        self.bridge.focus = 'local'
        self.bridge.interactive_root = str(self.home)
        self.assertEqual(self.command('umask 002')[-1]['status'], 0)
        hook = str(ROOT / 'scripts/cx-interactive-hook.sh')
        setup = ('export CX_INTERACTIVE_DIR=' + module.shlex.quote(str(self.home)) + '; '
                 'cpu() { echo "Interactive job with ID 123 submitted"; '
                 'SLURM_JOB_ID=123 bash --noprofile --rcfile ' + module.shlex.quote(hook) + ' -i; }')
        self.assertEqual(self.command(setup)[-1]['status'], 0)
        parent = str(module.uuid.uuid4())
        self.bridge.request(self.send, dict(op='interactive_start', command_id=parent, command='cpu 4'))
        self.assertEqual(json.loads(self.receive.recv(65536))['state'], 'running')
        self.pump(lambda: bool(self.bridge.interactive and self.bridge.interactive['ready']))
        child = str(module.uuid.uuid4())
        self.bridge.request(self.send, dict(op='interactive_exec', command_id=child,
                            session_command_id=parent, command='export CX_NESTED=ok; printf nested-output; false'))
        self.assertEqual(json.loads(self.receive.recv(65536))['state'], 'running')
        self.park_phone()
        self.pump(lambda: self.bridge.jobs[child]['state'] == 'completed')
        self.assertEqual(self.bridge.interactive['slurm_id'], '123')
        self.assertEqual(self.bridge.jobs[child]['exit_code'], 1)
        self.assertIn(b'nested-output', self.bridge.jobs[child]['output'])
        self.pump(lambda: self.bridge.interactive['ready'])
        next_id = str(module.uuid.uuid4())
        self.bridge.request(self.send, dict(op='interactive_exec', command_id=next_id,
                            session_command_id=parent, command='printf "$CX_NESTED"'))
        self.receive.recv(65536)
        self.pump(lambda: self.bridge.jobs[next_id]['state'] == 'completed')
        self.assertIn(b'ok', self.bridge.jobs[next_id]['output'])
        self.pump(lambda: self.bridge.interactive['ready'])
        self.bridge.request(self.send, dict(op='interactive_close', command_id=parent))
        self.receive.recv(65536)
        self.pump(lambda: self.bridge.pending is None)
        self.assertEqual(self.bridge.jobs[parent]['state'], 'completed')
        self.assertEqual(list(self.home.glob('[0-9a-f]' * 32)), [])
        events = self.command('umask')
        output = b''.join(module.base64.b64decode(e['data']) for e in events if e['type'] == 'output')
        self.assertIn(b'0002', output)

    def test_failed_allocation_returns_exit_status_and_removes_tracker(self):
        self.bridge.focus = 'local'
        self.bridge.interactive_root = str(self.home)
        self.assertEqual(self.command('cpu() { return 37; }')[-1]['status'], 0)
        parent = str(module.uuid.uuid4())
        self.bridge.request(self.send, dict(op='interactive_start', command_id=parent, command='cpu 4'))
        self.receive.recv(65536)
        self.pump(lambda: self.bridge.pending is None)
        self.assertEqual(self.bridge.jobs[parent]['exit_code'], 37)
        self.assertEqual(list(self.home.glob('[0-9a-f]' * 32)), [])

    def test_quoting_and_marker_like_output(self):
        events = self.command("printf '%s\\n' \"single ' double \\\"\"; printf '\\036not-a-marker:0\\037';\ntrue")
        self.assertEqual(events[-1]['status'], 0)

    def test_active_workflow_with_parked_draft_and_shared_mcp_ownership(self):
        # One fixture: a workflow worker's MCP command owns the shared remote shell
        # while the owner refuses to touch workflow-owned history, parks a drafted
        # conversation, opens another and returns. No allocation is requested.
        workflow_receive, workflow_send = socket.socketpair()
        workflow_receive.settimeout(.1)
        self.addCleanup(workflow_receive.close)
        self.addCleanup(workflow_send.close)
        self.bridge.begin('sleep 1; echo workflow-command-done', workflow_send)
        self.bridge.request(self.send, {'op': 'exec', 'command': 'echo owner-must-not-run'})
        self.assertEqual(json.loads(self.receive.recv(4096))['status'], 125)
        current, owned, other, workflow = (str(module.uuid.uuid4()) for _ in range(4))
        env = patch.dict(os.environ, CX_DATA_HOME=self.temp.name, CX_SESSION_MENU='1', CX_AGENT='codex', CX_ACCOUNT='work')
        env.start()
        self.addCleanup(env.stop)
        self.bridge.local = (77, Mock())
        self.bridge.launcher = ['/cx', '/project', '--agent', 'codex', '--account', 'work']
        self.bridge.runtime = self.temp.name
        self.bridge.mount_files = Mock()
        self.bridge.spawn = Mock(return_value=(88, Mock()))
        self.bridge.start_local = Mock()
        starts = lambda: self.bridge.spawn.call_count + self.bridge.start_local.call_count
        menu = self.bridge.menu = module.SessionMenu(self.bridge)
        menu.request = Mock()
        menu.rows = [dict(kind='workflow', agent='codex', id=workflow, name='Active workflow', project='/p', updated=3, status='implementing', sessions=[]),
                     dict(agent='codex', id=owned, name='Workflow coordinator', project='/p', updated=2, workflow_owned=True, workflow=workflow, role='coordinator', workflow_status='running'),
                     dict(agent='codex', id=other, name='Other conversation', project='/p', updated=1)]
        menu.active = ('codex', current)
        old = self.bridge.local
        self.bridge.terminal.display.feed(old, b'UNSENT OWNER DRAFT')
        menu.open()
        menu.request.reset_mock()
        menu.cursor = 1
        for packet in (b'a', b'u', b'd'):
            menu.handle(packet)
            self.assertIn('owned by workflow', menu.message)
        menu.request.assert_not_called()
        self.assertIsNotNone(self.bridge.pending, 'Workflow MCP command still owns the shared shell')
        # While the workflow's command owns the shared shell, switching is refused and
        # the owner's running conversation and draft stay untouched.
        menu.choose(menu.rows[2], 'work')
        self.assertIn('Switch refused: remote work', menu.message)
        self.assertIs(self.bridge.local, old)
        self.assertEqual(starts(), 0)
        self.pump(lambda: self.bridge.pending is None)
        received = b''
        while b'"done"' not in received:
            received += workflow_receive.recv(65536)
        events = [json.loads(line) for line in received.decode().splitlines() if line.strip()]
        done = [event for event in events if event.get('type') == 'done'][-1]
        self.assertEqual(done['status'], 0)
        import base64
        text = ''.join(base64.b64decode(event['data']).decode() for event in events if event.get('type') == 'output')
        self.assertIn('workflow-command-done', text)
        self.assertNotIn('owner-must-not-run', text)
        # Once it finishes, the owner parks the drafted conversation, opens another and returns.
        menu.open()
        menu.choose(menu.rows[2], 'work')
        self.assertIs(menu.saved[('codex', current)]['item'], old)
        self.assertEqual(starts(), 1)
        menu.open()
        menu.choose(menu.saved[('codex', current)]['row'], 'work')
        self.assertIs(self.bridge.local, old)
        self.assertIn('UNSENT OWNER DRAFT', '\n'.join(self.bridge.terminal.display.pane(old).screen.display))

    def test_busy_and_disconnect(self):
        self.bridge.begin('sleep 10', self.send)
        self.bridge.request(self.send, {'op': 'exec', 'command': 'echo must-not-run'})
        event = json.loads(self.receive.recv(4096))
        self.assertEqual(event['status'], 125)
        self.bridge.finish(255, 'SSH disconnected; command outcome unknown')
        event = json.loads(self.receive.recv(4096))
        self.assertEqual(event['status'], 255)

    def test_manual_auth_input_not_in_result(self):
        self.bridge.focus = 'remote'
        self.bridge.begin("read -rs -p 'MFA: ' code; unset code", self.send)
        os.write(self.bridge.remote[0], b'another-secret\n')
        self.pump(lambda: self.bridge.pending is None)
        event = json.loads(self.receive.recv(4096))
        self.assertEqual(event['type'], 'done')
        self.assertNotIn('another-secret', json.dumps(event))

    def test_late_terminal_reply_does_not_corrupt_real_pty_password_read(self):
        local_read, local_write = os.pipe()
        self.bridge.local = (local_write, object())
        actual_write = os.write
        def display_or_deliver(fd, data):
            return len(data) if fd == 1 else actual_write(fd, data)
        try:
            with patch.object(module.os, 'write', side_effect=display_or_deliver):
                self.bridge.terminal.render(self.bridge.local, b'\x1b[6n')
                self.bridge.begin("read -rs answer; [[ $answer == valid-code ]]; result=$?; unset answer; (exit $result)", self.send)
                self.bridge.keyboard(b'\x1dr\x1dr\x1b[8;11Rvalid-code\n')
                self.pump(lambda: self.bridge.pending is None)
            self.assertEqual(os.read(local_read, 100), b'\x1b[1;1R')
            event = json.loads(self.receive.recv(4096))
            self.assertEqual(event['status'], 0)
        finally:
            os.close(local_read)
            os.close(local_write)
            self.bridge.local = None

    def test_command_framing_hides_internal_input_and_restores_tty(self):
        import base64
        def output(events):
            return b''.join(base64.b64decode(e['data']) for e in events if e['type'] == 'output')
        before = output(self.command('stty -g')).strip()
        events = self.command('printf visible-output; false')
        text = output(events)
        self.assertEqual(text, b'visible-output')
        self.assertEqual(events[-1]['status'], 1)
        self.assertEqual(output(self.command('stty -g')).strip(), before)
        self.assertEqual(output(self.command('printf "%s" "${__cx_status:-unset}"')), b'unset')

    def test_fragmented_marker(self):
        import base64
        self.bridge.pending = {'client': self.send, 'token': b'fixed'}
        for data in (b'no newline', b'\x1e', b'fix', b'ed:', b'7', b'\x1f'):
            self.bridge.output(data)
        data = self.receive.recv(4096)
        events = [json.loads(line) for line in data.splitlines()]
        self.assertEqual(base64.b64decode(events[0]['data']), b'no newline')
        self.assertEqual(events[-1]['status'], 7)


    def test_real_terminal_phone_return_reuses_bridge_after_bot_exit(self):
        import cx_handoff
        identity = str(module.uuid.uuid4())
        launcher = self.home / 'assistant'
        launcher.write_text(f'#!{sys.executable}\n' + """import os, json, sys
from pathlib import Path
candidate = Path(os.environ['CX_HANDOFF_CANDIDATE'])
candidate.replace(candidate.with_suffix('.handoff'))
if 'switched to computer' in str(sys.argv):
    if not candidate.parent.joinpath('attempted').exists():
        candidate.parent.joinpath('attempted').touch()
        sys.exit(2)
    print('RESUMED', flush=True)
else:
    print('ORIGINAL', flush=True)
input()
""")
        launcher.chmod(0o755)
        with patch.dict(os.environ, CX_DATA_HOME=str(self.home), CX_AGENT='codex', CX_ACCOUNT='work',
                        CX_SESSION_MENU='1', CX_SSH_MCP='0'):
            master, process = self.bridge.spawn([sys.executable, str(ROOT / 'bin/cx-ssh-bridge.py'),
                                                 'delta-alias', '', str(launcher), str(self.home), 'resume', identity])
        def until(needle):
            output = b''
            deadline = time.monotonic() + 8
            while needle not in output:
                self.assertLess(time.monotonic(), deadline, output[-500:])
                if select.select([master], [], [], .1)[0]:
                    output += os.read(master, 65536)
        try:
            until(b'AUTH challenge:')
            os.write(master, b'test-code\r')
            until(b'bash-')
            os.write(master, b'\x1dc')
            until(b'ORIGINAL')
            for i in range(2):
                state = cx_handoff.Handoff(self.home, 'codex', identity, self.home, 'work')
                self.assertTrue(state.live())
                if not i:
                    session = state.data['session']
                self.assertEqual(state.data['session'], session)
                state.marker.write_text(state.data['generation'])
                state.data.update(phone=True)
                cx_handoff.save(state.path, state.data)
                os.write(master, b'\r')
                until(b'PHONE')
                self.assertTrue(state.live())
                os.write(master, b'\r')
                if not i:
                    until(b'exit 2')
                    self.assertIsNone(process.poll())
                    os.write(master, b'\r')
                until(b'RESUMED')
            os.write(master, b'\x1dq')
            process.wait(timeout=5)
            self.assertFalse(state.live())
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            os.close(master)

    def test_supervisor_terminal_handoff(self):
        launcher = self.home / 'local.py'
        launcher.write_text("""import os, socket, json
print('LOCAL-READY', flush=True)
input()
s = socket.socket(socket.AF_UNIX)
s.connect(os.environ['CX_SSH_BRIDGE_DIR'] + '/bridge.sock')
s.sendall(b'{"op":"exec","command":"printf supervisor-ok"}\\n')
data = b''
while b'"done"' not in data:
    data += s.recv(65536)
print(data.decode(), flush=True)
print('REMOTE-EXEC-SUCCESS', flush=True)
input()
""")
        driver = module.Bridge('unused', '', [])
        master, process = driver.spawn([sys.executable, str(ROOT / 'bin/cx-ssh-bridge.py'),
                                        'delta-alias', '', sys.executable, str(launcher)])
        original_terminal = termios.tcgetattr(master)
        output = b''
        def until(text):
            nonlocal output
            deadline = time.monotonic() + 5
            while text not in output:
                self.assertLess(time.monotonic(), deadline, output.decode(errors='replace'))
                ready, _, _ = select.select([master], [], [], .1)
                if ready:
                    output += os.read(master, 65536)
        try:
            until(b'AUTH challenge:')
            os.write(master, b'\x1d?')
            until(b'Open Help Menu.')
            os.kill(process.pid, signal.SIGWINCH)
            output = b''
            os.write(master, b'\x1b')
            until(b'AUTH challenge:')
            os.write(master, b'\x1dr\x1drtest-code\r')
            until(b'bash-')
            os.write(master, b'\x1dc')
            until(b'LOCAL-READY')
            os.write(master, b'\x1dr')
            until(b'Remote terminal.')
            os.write(master, b'export MANUAL_STATE=retained\r')
            os.kill(process.pid, signal.SIGWINCH)
            os.write(master, b'\x1dc\r')
            until(b'REMOTE-EXEC-SUCCESS')
            os.write(master, b'\r')
            self.assertEqual(process.wait(timeout=5), 0)
            self.assertEqual(termios.tcgetattr(master), original_terminal)
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            os.close(master)

    def test_startup_prompt_then_automatic_sessions_and_manual_fresh_assistant(self):
        self.startup_handoff('sessions')

    def test_startup_prompt_then_automatic_fresh_assistant_for_empty_history(self):
        self.startup_handoff('empty')

    def test_startup_hook_replaced_by_profile_allows_manual_handoff(self):
        self.startup_handoff('manual')

    def test_explicit_ssh_focus_defers_startup_handoff(self):
        self.startup_handoff('focus')

    def startup_handoff(self, history):
        fake = self.home / 'ssh'
        fake.write_text("""#!/bin/bash
if [[ " $* " == *' -G '* ]]; then echo 'sessiontype default'; exit; fi
printf 'LOGIN-CODE: '
read -rs answer
[[ "$answer" == login ]] || exit 1
[[ "${@: -2:1}" == delta-alias ]] || exit 3
exec /bin/sh -c "${@: -1}"
""")
        bash = self.home / 'bash'
        bash.write_text("""#!/bin/sh
[ "$*" = '--login -i' ] || exit 4
exec /bin/bash --noprofile --rcfile "$CX_TEST_STARTUP" -i
""")
        bash.chmod(0o755)
        rc = self.home / 'startup.bash'
        rc.write_text("""printf '\\nSTARTUP-CODE: '
read -rs answer
[[ $answer == startup ]] || exit 2
unset answer
if [[ $CX_TEST_HISTORY == manual ]]; then PROMPT_COMMAND=':'; fi
PS1='FIXTURE-BASH> '
""")
        launcher = self.home / 'assistant'
        launcher.write_text(f'#!{sys.executable}\n' + """import json, os, sys
if sys.argv[1:] == ['sessions', 'menu-backend']:
    sys.stdin.read()
    rows = [{'agent': 'codex', 'id': '11111111-1111-4111-8111-111111111111',
             'name': 'Fixture conversation', 'updated': 1}]
    print(json.dumps({'rows': [] if os.environ['CX_TEST_HISTORY'] == 'empty' else rows}))
else:
    print('FRESH-ASSISTANT', flush=True)
    input()
""")
        launcher.chmod(0o755)
        (self.home / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        with patch.dict(os.environ, CX_TEST_STARTUP=str(rc), CX_TEST_HISTORY=history, CX_DATA_HOME=str(self.home),
                        CX_AGENT='codex', CX_ACCOUNT='work',
                        CX_SESSION_MENU='1', CX_SSH_START_SESSIONS='1'):
            master, process = self.bridge.spawn([sys.executable, str(ROOT / 'bin/cx-ssh-bridge.py'),
                                                 'delta-alias', str(self.home), str(launcher), str(self.home)])
        def until(text):
            output = b''
            deadline = time.monotonic() + 5
            while text not in output:
                self.assertLess(time.monotonic(), deadline, output[-2000:].decode(errors='replace'))
                readable, _, _ = select.select([master], [], [], .1)
                if readable:
                    output += os.read(master, 65536)
        try:
            until(b'LOGIN-CODE:')
            os.write(master, b'login\r')
            until(b'STARTUP-CODE:')
            if history == 'focus':
                os.write(master, b'\x1dr')
                until(b'Remote terminal.')
            # Give the supervisor several polling cycles. Only the user's
            # answer should reach the post-authentication startup prompt.
            time.sleep(.2)
            os.write(master, b'startup\r')
            if history in ('manual', 'focus'):
                until(b'FIXTURE-BASH>')
                os.write(master, b'printf "%s%s\\n" STILL- SSH\r')
                until(b'STILL-SSH')
                os.write(master, b'\x1dc')
            if history != 'empty':
                until(b'Fixture conversation')
                os.write(master, b'q\x1dc')
            until(b'FRESH-ASSISTANT')
            os.write(master, b'\r')
            self.assertEqual(process.wait(timeout=5), 0)
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            os.close(master)


class MountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='.cx-test-mount-', dir=ROOT)
        self.bridge = module.Bridge('delta-alias', '/remote/project with spaces',
                                    [str(ROOT / 'bin/cx'), '/local/project'])
        self.bridge.root = self.temp.name
        self.bridge.runtime = self.temp.name + '/bridge'
        self.bridge.control_path = self.temp.name + '/control'
        self.bridge.mount_mode = 'ro'
        self.bridge.notice = Mock()
        self.bridge.resize = Mock()

    def tearDown(self):
        if self.bridge.mount_log:
            self.bridge.mount_log.close()
        self.temp.cleanup()

    def test_mount_options_and_connection_reuse(self):
        for mode in ('ro', 'rw'):
            with self.subTest(mode=mode):
                self.bridge.mount_mode = mode
                self.bridge.mount_path = None
                with patch.object(self.bridge, 'is_mounted', return_value=True), patch.object(module.subprocess, 'Popen') as launch:
                    launch.return_value.poll.return_value = None
                    self.bridge.mount_files()
                    args = launch.call_args.args[0]
                    self.assertIn('delta-alias:/remote/project with spaces', args)
                    self.assertIn('ControlPath=' + self.bridge.control_path, args)
                    self.assertIn('BatchMode=yes', args)
                    self.assertIn('RemoteCommand=none', args)
                    self.assertIn(mode, args)
                    self.assertIn('allow_other,default_permissions,idmap=user', args)
                    self.assertEqual(self.bridge.mount_path, self.temp.name + '/files')
                    self.bridge.mount_log.close()
                    self.bridge.mount_log = None

    def test_shell_creates_shared_connection(self):
        self.bridge.connection_help = Mock()
        self.bridge.spawn = Mock()
        self.bridge.connect()
        args = self.bridge.spawn.call_args.args[0]
        self.assertIn('ControlMaster=auto', args)
        self.assertIn('ControlPath=' + self.bridge.control_path, args)
        self.assertEqual(args[-1], 'delta-alias')

    def test_mount_failure_does_not_launch_codex(self):
        self.bridge.spawn = Mock()
        with patch.object(module.subprocess, 'Popen') as launch:
            launch.return_value.poll.return_value = 1
            with self.assertRaisesRegex(OSError, 'SSHFS mount failed'):
                self.bridge.start_local()
        self.bridge.spawn.assert_not_called()

    def test_cleanup_and_unmount_failure(self):
        with patch.object(self.bridge, 'is_mounted', return_value=True), patch.object(module.shutil, 'which', return_value='/usr/bin/fusermount3'), patch.object(module.subprocess, 'run') as unmount:
            unmount.return_value.returncode = 0
            self.assertTrue(self.bridge.cleanup_mount())
            self.assertEqual(unmount.call_args.args[0], ['/usr/bin/fusermount3', '-u', self.temp.name + '/files'])
            unmount.return_value.returncode = 1
            self.assertFalse(self.bridge.cleanup_mount())
            self.assertEqual(unmount.call_args.args[0][1], '-uz')
            self.assertIn('retaining', self.bridge.notice.call_args.args[0])

    def test_mounted_session_instructions_and_environment(self):
        self.bridge.mount_path = self.temp.name + '/files'
        self.bridge.spawn = Mock(return_value=(1, Mock()))
        with patch.object(self.bridge, 'mount_files'):
            self.bridge.start_local()
        args, env = self.bridge.spawn.call_args.args
        instructions = json.loads(args[3].split('=', 1)[1])
        self.assertIn('/workspace/remote', instructions)
        self.assertIn('read-only', instructions)
        self.assertIn('/remote/project with spaces', instructions)
        self.assertEqual(env['CX_SSH_MOUNT_PATH'], self.bridge.mount_path)
        self.assertEqual(env['CX_SSH_BRIDGE_DIR'], self.bridge.runtime)
        self.assertNotIn('CX_SSH_CONTROL_PATH', env)


class MCPRegistrationTests(unittest.TestCase):
    def test_registration_is_session_only_and_opt_out_preserves_cli(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.cx-test-mcp-') as directory:
            root = Path(directory)
            config = root / 'config.toml'
            config.write_text('developer_instructions="instructions"\n[mcp_servers.other]\ncommand="other"\n')
            original = config.read_bytes()
            with patch.dict(os.environ, CX_CONFIG_DIR=directory, CX_CODEX_HOME=directory, CX_SSH_MCP='1'):
                bridge = module.Bridge('host', '', ['/cx', directory])
                bridge.runtime = directory
                bridge.mount_files = Mock()
                bridge.spawn = Mock(return_value=(100, object()))
                bridge.resize = Mock()
                bridge.terminal.switch = Mock()
                bridge.start_local()
                args = bridge.spawn.call_args.args[0]
                self.assertIn('mcp_servers.cx_ssh.command="node"', args)
                workflow_guidance = bridge.spawn.call_args.args[1]['CX_SSH_INSTRUCTIONS']
                self.assertIn('Never replay', workflow_guidance)
                self.assertIn('ssh_exec', workflow_guidance)
                self.assertIn('host', workflow_guidance)
                self.assertLessEqual(len(workflow_guidance), 16000)
                instructions = json.loads(args[3].split('=', 1)[1])
                self.assertIn('Use cx-watch ', instructions)
                # An old installed file knows nothing of these. Codex has no other source.
                for part in (ROOT / 'container/cx-guidance.txt').read_text().strip().split('\n\n')[1:]:
                    self.assertEqual(1, instructions.count(part), part[:60])
                self.assertIn('local container shell', instructions)
                self.assertIn('--state PATH', instructions)
                self.assertIn('--once', instructions)
                self.assertEqual(config.read_bytes(), original)
                bridge.local = None
                config.write_text('[mcp_servers.cx_ssh]\ncommand="existing"\n')
                with self.assertRaisesRegex(ValueError, 'reserved'):
                    bridge.start_local()
                os.environ['CX_SSH_MCP'] = '0'
                bridge.start_local()
                self.assertFalse(any('mcp_servers.cx_ssh' in arg for arg in bridge.spawn.call_args.args[0]))
                self.assertNotIn('cx_ssh MCP', bridge.spawn.call_args.args[1]['CX_SSH_INSTRUCTIONS'])


    def test_claude_context_and_account_bar(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.cx-test-claude-') as directory:
            root = Path(directory)
            (root / 'config.toml').write_text('developer_instructions="base"\n')
            with patch.dict(os.environ, CX_AGENT='claude', CX_ACCOUNT='work', CX_CONFIG_DIR=directory,
                            CX_SELECTED_PROFILE=directory, CX_SSH_MCP='1'):
                bridge = module.Bridge('new-host', '/current/path', ['/cx', directory, '--resume'])
                bridge.runtime = directory
                bridge.mount_files = Mock()
                bridge.spawn = Mock(return_value=(100, object()))
                bridge.resize = Mock()
                bridge.terminal.switch = Mock()
                bridge.start_local()
                args, env = bridge.spawn.call_args.args
                self.assertEqual(args, ['/cx', directory, '--resume'])
                self.assertIn('new-host', env['CX_SSH_INSTRUCTIONS'])
                self.assertIn('/current/path', env['CX_SSH_INSTRUCTIONS'])
                self.assertIn('Never replay', env['CX_SSH_INSTRUCTIONS'])
                self.assertIn('ssh_interactive_start', env['CX_SSH_INSTRUCTIONS'])
                self.assertIn('Use cx-watch ', env['CX_SSH_INSTRUCTIONS'])
                self.assertEqual(1, env['CX_SSH_INSTRUCTIONS'].count('Scheduled tasks, automations and cloud agents'))
                self.assertIn('--max-runtime 1700', env['CX_SSH_INSTRUCTIONS'])
                bridge.terminal.switch.assert_called_with(bridge.local, 'CLAUDE / work')
                bridge.local = None
                os.environ['CX_SSH_MCP'] = '0'
                bridge.start_local()
                self.assertNotIn('ssh_interactive_start', bridge.spawn.call_args.args[1]['CX_SSH_INSTRUCTIONS'])


class TrackedCommandTests(unittest.TestCase):
    def setUp(self):
        self.bridge = module.Bridge('host', '/project', [])
        self.bridge.interactive_root = '/shared/cx/interactive'
        self.bridge.remote = (101, object())
        self.bridge.focus = 'local'
        self.bridge.ready = True
        self.bridge.send = Mock()
        self.writer = patch.object(module.os, 'write', return_value=1)
        self.write_mock = self.writer.start()
        self.addCleanup(self.writer.stop)

    def call(self, op, **args):
        self.bridge.request(object(), dict(op=op, **args))
        return self.bridge.send.call_args.kwargs

    def start(self):
        key = str(module.uuid.uuid4())
        result = self.call('submit', command_id=key, command='echo hello')
        self.assertEqual(result['state'], 'running')
        return key

    def output(self, data, end=None):
        token = self.bridge.pending['token']
        self.bridge.output(b'\x1e' + token + b':start\x1f' + data +
                           (b'\x1e' + token + b':' + str(end).encode() + b'\x1f' if end is not None else b''))

    def test_completion_polling_and_duplicate_submission(self):
        key = self.start()
        token = self.bridge.pending['token']
        self.call('submit', command_id=key, command='echo hello')
        self.assertEqual(self.bridge.pending['token'], token)
        self.bridge.start_local = Mock()
        self.output(b'hello', 17)
        result = self.call('poll', command_id=key)
        self.assertEqual(result['exit_code'], 17)
        self.assertEqual(result['state'], 'completed')
        self.assertEqual(module.base64.b64decode(result['data']), b'hello')
        self.assertEqual(self.call('poll', command_id=key, cursor=5)['data'], '')
        self.bridge.start_local.assert_not_called()
        self.assertEqual(self.call('submit', command_id=key, command='other')['code'], 'conflict')

    def test_interactive_handshake_commands_and_close(self):
        parent = str(module.uuid.uuid4())
        child = str(module.uuid.uuid4())
        self.assertFalse(self.call('interactive_start', command_id=parent, command='cpu 4')['interactive_ready'])
        self.assertEqual(self.call('interactive_exec', command_id=child, session_command_id=parent, command='pwd')['code'], 'not_ready')
        token = self.bridge.pending['token']
        nonce = self.bridge.interactive['nonce']
        prefix = b'\x1e' + token + b':start\x1fInteractive job with ID 123 submitted\r\n'
        self.bridge.output(prefix + f'__CX_READY_{nonce}_124__\r\n'.encode())
        self.assertFalse(self.call('poll', command_id=parent)['interactive_ready'])
        marker = f'__CX_READY_{nonce}_123__\r\n'.encode()
        for byte in marker:
            self.bridge.output(bytes([byte]))
        self.assertTrue(self.call('poll', command_id=parent)['interactive_ready'])
        self.assertEqual(self.call('interactive_exec', command_id=child, session_command_id=parent, command='pwd')['state'], 'running')
        nested = self.bridge.interactive['child_token']
        self.assertEqual(self.call('interactive_exec', command_id=str(module.uuid.uuid4()), session_command_id=parent, command='hostname')['code'], 'busy')
        for byte in b'__CX_FRAME_' + nested + b'_start__/project\r\n__CX_FRAME_' + nested + b'_7__':
            self.bridge.output(bytes([byte]))
        result = self.call('poll', command_id=child)
        self.assertEqual(result['exit_code'], 7)
        self.assertEqual(module.base64.b64decode(result['data']), b'/project\r\n')
        self.bridge.output(marker)
        self.assertEqual(self.call('interactive_close', command_id=parent)['state'], 'running')
        self.assertEqual(self.write_mock.call_args.args, (101, b'exit\n'))
        self.bridge.output(b'\x1e' + token + b':0\x1f')
        self.assertEqual(self.call('poll', command_id=parent)['state'], 'completed')

    def test_interactive_uses_selected_remote_directory_with_spaces(self):
        root = '/shared/project data/cx/interactive'
        self.bridge.interactive_root = root
        self.assertEqual(self.call('status')['interactive_directory'], root)
        parent = str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='cpu 4')
        written = self.write_mock.call_args.args[1].decode()
        self.assertIn(root + '/', written)
        self.assertNotIn('/projects/$USER/.resources/cx-interactive', written)

    def test_unconfigured_interactive_allocation_fails_before_writing(self):
        self.bridge.interactive_root = None
        parent = str(module.uuid.uuid4())
        result = self.call('interactive_start', command_id=parent, command='cpu 4')
        self.assertEqual(result['code'], 'not_configured')
        self.assertIn('--setup-slurm', result['error'])
        self.assertFalse(self.write_mock.called)
        self.assertIsNone(self.bridge.pending)

    def test_standard_slurm_messages_and_job_id_remains_locked(self):
        for message in (b'Submitted batch job 456', b'salloc: job 456 queued and waiting for resources',
                        b'srun: job 456 queued and waiting for resources'):
            self.bridge.pending = None
            self.bridge.interactive = None
            parent = str(module.uuid.uuid4())
            self.call('interactive_start', command_id=parent, command='cpu')
            token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
            self.bridge.output(b'\x1e' + token + b':start\x1f' + message + b'\r\n' + f'__CX_READY_{nonce}_456__\r\n'.encode())
            self.assertTrue(self.call('poll', command_id=parent)['interactive_ready'])
            self.bridge.output(b'Submitted batch job 999\r\n' + f'__CX_READY_{nonce}_999__\r\n'.encode())
            self.assertEqual(self.call('poll', command_id=parent)['slurm_job_id'], '456')

    def test_server_specific_job_id_pattern_requires_matching_token(self):
        with patch.dict(os.environ, CX_SLURM_JOB_ID_PATTERN=r'Allocation #([0-9]+)'):
            self.bridge.job_id_patterns = module.Bridge('host', '', []).job_id_patterns
        parent = str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='gpu A100')
        token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
        self.bridge.output(b'\x1e' + token + b':start\x1fAllocation #456\r\n' + f'__CX_READY_{nonce}_457__\r\n'.encode())
        self.assertFalse(self.call('poll', command_id=parent)['interactive_ready'])
        self.bridge.output(f'__CX_READY_{nonce}_456__\r\n'.encode())
        result = self.call('poll', command_id=parent)
        self.assertTrue(result['interactive_ready'])
        self.assertEqual(result['slurm_job_id'], '456')

    def test_interactive_does_not_send_during_manual_focus_or_bad_allocation(self):
        parent = str(module.uuid.uuid4())
        self.assertEqual(self.call('interactive_start', command_id=parent, command='echo bad')['code'], 'invalid_argument')
        self.call('interactive_start', command_id=parent, command='gpu A100')
        token = self.bridge.pending['token']
        nonce = self.bridge.interactive['nonce']
        self.bridge.output(b'\x1e' + token + b':start\x1fInteractive job with ID 7 submitted\r\n' + f'__CX_READY_{nonce}_7__'.encode())
        self.bridge.focus = 'remote'
        self.assertEqual(self.call('interactive_exec', command_id=str(module.uuid.uuid4()), session_command_id=parent, command='pwd')['code'], 'not_ready')
        self.assertEqual(self.call('interactive_close', command_id=parent)['code'], 'not_ready')

    def test_interactive_disconnect_marks_nested_work_unknown(self):
        parent, child = str(module.uuid.uuid4()), str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='gpu A100')
        token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
        self.bridge.output(b'\x1e' + token + b':start\x1fInteractive job with ID 7 submitted\r\n' + f'__CX_READY_{nonce}_7__'.encode())
        self.call('interactive_exec', command_id=child, session_command_id=parent, command='echo test')
        self.bridge.finish(255, 'SSH disconnected')
        self.assertEqual(self.call('poll', command_id=child)['state'], 'unknown')
        self.assertEqual(self.call('poll', command_id=parent)['state'], 'unknown')

    def test_stale_ready_marker_cannot_reenable_manual_input(self):
        parent = str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='cpu')
        token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
        self.bridge.output(b'\x1e' + token + b':start\x1fInteractive job with ID 7 submitted\r\n' + f'__CX_READY_{nonce}_7__'.encode())
        self.bridge.switch_focus('remote')
        self.bridge.output(b'new unrelated output')
        self.assertFalse(self.call('poll', command_id=parent)['interactive_ready'])

    def test_nested_job_id_mismatch_does_not_run_command(self):
        parent, child = str(module.uuid.uuid4()), str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='cpu')
        token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
        self.bridge.output(b'\x1e' + token + b':start\x1fInteractive job with ID 7 submitted\r\n' + f'__CX_READY_{nonce}_7__'.encode())
        self.call('interactive_exec', command_id=child, session_command_id=parent, command='dangerous-command')
        payload = self.write_mock.call_args.args[1]
        self.assertIn(b'${SLURM_JOB_ID:-}', payload)
        nested = self.bridge.interactive['child_token']
        self.bridge.output(b'__CX_FRAME_' + nested + b'_wrong__')
        result = self.call('poll', command_id=child)
        self.assertEqual(result['exit_code'], 125)
        self.assertIn('not run', result['error'])
        self.assertFalse(self.call('poll', command_id=parent)['interactive_ready'])

    def test_nested_cancel_keeps_output_and_waits_for_new_prompt(self):
        parent, child = str(module.uuid.uuid4()), str(module.uuid.uuid4())
        self.call('interactive_start', command_id=parent, command='cpu')
        token, nonce = self.bridge.pending['token'], self.bridge.interactive['nonce']
        marker = f'__CX_READY_{nonce}_7__'.encode()
        self.bridge.output(b'\x1e' + token + b':start\x1fInteractive job with ID 7 submitted\r\n' + marker)
        self.call('interactive_exec', command_id=child, session_command_id=parent, command='long-running')
        nested = self.bridge.interactive['child_token']
        self.bridge.output(b'__CX_FRAME_' + nested + b'_start__partial')
        self.assertEqual(self.call('cancel', command_id=child)['state'], 'interrupt_requested')
        self.bridge.output(b'final-output\r\n' + marker + b'\r\n')
        result = self.call('poll', command_id=child)
        self.assertEqual(result['state'], 'unknown')
        self.assertIn(b'final-output', module.base64.b64decode(result['data']))
        self.assertTrue(self.call('poll', command_id=parent)['interactive_ready'])
        self.assertEqual(self.call('cancel', command_id=parent)['code'], 'use_interactive_close')

    def test_hook_only_emits_matching_token_files_inside_slurm(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.cx-test-hook-') as directory:
            path = Path(directory)
            (path / ('a' * 32)).touch()
            (path / 'invalid').touch()
            (path / ('b' * 32)).symlink_to(path / ('a' * 32))
            hook = str(ROOT / 'scripts/cx-interactive-hook.sh')
            env = dict(os.environ, CX_INTERACTIVE_DIR=directory, SLURM_JOB_ID='123')
            result = subprocess.run(['bash', '--noprofile', '--norc', '-ic', 'source "$1"; __cx_interactive_ready', '_', hook],
                                    env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, '\n__CX_READY_' + 'a' * 32 + '_123__\n')
            env.pop('SLURM_JOB_ID')
            result = subprocess.run(['bash', '--noprofile', '--norc', '-ic', 'source "$1"; type -t __cx_interactive_ready || true', '_', hook],
                                    env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, '')

    def test_busy_manual_focus_and_disconnection(self):
        self.bridge.focus = 'remote'
        self.assertEqual(self.call('submit', command_id=str(module.uuid.uuid4()), command='x')['code'], 'busy')
        self.bridge.focus = 'local'
        key = self.start()
        self.assertEqual(self.call('submit', command_id=str(module.uuid.uuid4()), command='x')['code'], 'busy')
        self.bridge.finish(255, 'SSH disconnected')
        result = self.call('poll', command_id=key)
        self.assertEqual(result['state'], 'unknown')
        self.assertIsNone(result['exit_code'])

    def test_missing_cancel_frame_disables_shell(self):
        key = self.start()
        self.call('cancel', command_id=key)
        self.bridge.pending['cancel_deadline'] = 0
        self.bridge.expire_cancel()
        self.assertFalse(self.bridge.pending)
        self.assertFalse(self.bridge.ready)
        self.assertEqual(self.call('poll', command_id=key)['state'], 'unknown')

    def test_cancellation_is_once_and_does_not_fabricate_completion(self):
        key = self.start()
        self.assertEqual(self.call('cancel', command_id=key)['state'], 'interrupt_requested')
        self.call('cancel', command_id=key)
        interrupts = [call for call in self.write_mock.mock_calls if call.args == (101, b'\x03')]
        self.assertEqual(len(interrupts), 1)
        self.assertIsNotNone(self.bridge.pending)
        self.output(b'', 130)
        self.assertEqual(self.call('cancel', command_id=key)['exit_code'], 130)

    def test_output_limits_authentication_exclusion_and_eviction(self):
        key = self.start()
        self.output(b'x' * (1024 * 1024 + 10))
        result = self.call('poll', command_id=key)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['output_start'], 10)
        self.assertEqual(len(module.base64.b64decode(result['data'])), 65536)
        self.bridge.focus = 'remote'
        self.bridge.output(b'authentication-secret')
        self.assertNotIn(b'authentication-secret', self.bridge.jobs[key]['output'])
        self.bridge.focus = 'local'
        self.bridge.finish(0)
        for _ in range(32):
            self.start()
            self.bridge.finish(0)
        self.assertEqual(self.call('poll', command_id=key)['code'], 'not_found')
        self.assertEqual(self.call('submit', command_id=key, command='echo hello')['code'], 'not_found')


class TerminalRoutingTests(unittest.TestCase):
    def setUp(self):
        self.bridge = module.Bridge('host', '/project', [])
        self.bridge.remote = (101, object())
        self.bridge.local = (102, object())
        self.bridge.ready = False
        self.bridge.notice = Mock()
        self.bridge.resize = Mock()
        self.writes = {}
        def write(fd, data):
            self.writes.setdefault(fd, bytearray()).extend(data)
            return len(data)
        self.output_patch = patch.object(module.os, 'write', side_effect=write)
        self.output_patch.start()
        self.addCleanup(self.output_patch.stop)

    def received(self, owner):
        return bytes(self.writes.get(owner[0], b''))

    def test_repeated_remote_shortcut_does_not_type_into_password_prompt(self):
        self.bridge.keyboard(b'\x1dr\x1drcorrect-password\r')
        self.assertEqual(self.received(self.bridge.remote), b'correct-password\r')

    def test_return_to_codex_does_not_type_into_remote_interactive_prompt(self):
        self.bridge.ready = True
        self.bridge.keyboard(b'\x1dc')
        self.assertEqual(self.bridge.focus, 'local')
        self.assertEqual(self.received(self.bridge.remote), b'')

    def test_fragmented_cursor_query_uses_its_own_virtual_screen(self):
        self.bridge.focus = 'local'
        self.bridge.terminal.render(self.bridge.local, b'\x1b[')
        self.bridge.terminal.render(self.bridge.local, b'6n')
        self.bridge.keyboard(b'\x1drpass')
        for byte in b'\x1b[12;40R':
            self.bridge.keyboard(bytes([byte]))
        self.bridge.keyboard(b'word\r')
        self.assertEqual(self.received(self.bridge.remote), b'password\r')
        self.assertEqual(self.received(self.bridge.local), b'\x1b[1;1R')

    def test_unrequested_reports_focus_and_mouse_do_not_become_input(self):
        reports = (b'\x1b[?1;2c\x1b[>0;276;0c\x1b[?31u\x1b[?1004;2$y'
                   b'\x1b]11;rgb:0000/0000/0000\x1b\\\x1b[I\x1b[O'
                   b'\x1b[<0;12;9M\x1b[M !!\x1b[32;12;9M')
        for byte in b'pass' + reports + b'word\r':
            self.bridge.keyboard(bytes([byte]))
        self.assertEqual(self.received(self.bridge.remote), b'password\r')

    def test_device_and_color_responses_keep_their_owners(self):
        self.bridge.terminal.render(self.bridge.local, b'\x1b[>c')
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[c\x1b]11;?\x07')
        self.bridge.keyboard(b'\x1b[?1;2c\x1b[>0;276;0c\x1b]11;rgb:0/0/0\x07')
        self.assertEqual(self.received(self.bridge.local), b'\x1b[>0;0;0c')
        self.assertEqual(self.received(self.bridge.remote), b'\x1b[?6c\x1b]11;rgb:0000/0000/0000\x1b\\')

    def test_reply_to_old_session_is_not_delivered_to_reused_descriptor(self):
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[6n')
        self.bridge.remote = (101, object())
        self.writes.clear()
        self.bridge.keyboard(b'\x1b[2;3Rhello')
        self.assertEqual(self.received(self.bridge.remote), b'hello')

    def test_keyboard_modes_are_restored_per_terminal_without_stack_growth(self):
        self.bridge.terminal.enabled = True
        self.bridge.terminal.render(self.bridge.local, b'\x1b[?1004h\x1b[?2004h\x1b[>31u\x1b[>4;2m')
        self.bridge.switch_focus('remote')
        self.assertIn(b'\x1b[?1004l', self.writes[1])
        self.assertIn(b'\x1b[=0u', self.writes[1])
        self.writes.clear()
        self.bridge.switch_focus('local')
        self.assertIn(b'\x1b[?1004h', self.writes[1])
        self.assertIn(b'\x1b[=31u', self.writes[1])
        self.assertNotIn(b'\x1b[>31u', self.writes[1])
        self.assertEqual(self.bridge.terminal.state(self.bridge.local)['keys'], [0, 31])

    def test_enhanced_keyboard_handoff_and_late_key_releases(self):
        self.bridge.focus = 'local'
        self.bridge.keyboard(b'\x1b[93;5u\x1b[93;5:3u\x1b[114u')
        self.assertEqual(self.bridge.focus, 'remote')
        self.bridge.keyboard(b'\x1b[114;1:3u\x1b[112u\x1b[97u\x1b[115u\x1b[115u\x1b[13u')
        self.assertEqual(self.received(self.bridge.remote), b'pass\r')

    def test_late_key_releases_do_not_interrupt_a_submitted_prompt(self):
        self.bridge.focus = 'local'
        self.bridge.keyboard(b'Run the tests\r\x1b[99;5:3u\x1b[27;1:3u\x1b[67;46;3;0;8;1_')
        self.assertEqual(self.received(self.bridge.local), b'Run the tests\r')

    def test_bridge_wheel_capture_policy_survives_child_requests_and_switches(self):
        self.bridge.terminal.start()
        modes = self.bridge.terminal.MOUSE_MODES
        request = b'\x1b[?' + b';'.join(str(mode).encode() for mode in modes) + b'h'
        for owner in (self.bridge.remote, self.bridge.local):
            for byte in request:
                self.bridge.terminal.render(owner, bytes([byte]))
        for _ in range(3):
            self.bridge.switch_focus('remote')
            self.bridge.switch_focus('local')
        physical = bytes(self.writes[1])
        for mode in modes:
            self.assertIn(f'\033[?{mode}l'.encode(), physical)
            if mode not in (1000, 1006):
                self.assertNotIn(f'\033[?{mode}h'.encode(), physical)
        for parameters in re.findall(rb'\x1b\[\?([0-9;]+)h', physical):
            self.assertTrue(set(map(int, parameters.split(b';'))).intersection(modes).issubset({1000, 1006}))
        self.bridge.keyboard(b'\x1dm')
        self.assertFalse(self.bridge.terminal.mouse_scroll)
        self.writes.clear()
        self.bridge.switch_focus('remote')
        self.bridge.switch_focus('local')
        for mode in modes:
            self.assertNotIn(f'\033[?{mode}h'.encode(), bytes(self.writes[1]))

    def test_requested_mouse_modes_are_virtualized_per_application(self):
        for owner in (self.bridge.remote, self.bridge.local):
            for mode in self.bridge.terminal.MOUSE_MODES:
                self.bridge.terminal.render(owner, f'\033[?{mode}h\033[?{mode}$p\033[?{mode}l\033[?{mode}$p'.encode())
            expected = b''.join(f'\033[?{mode};1$y\033[?{mode};2$y'.encode()
                                for mode in self.bridge.terminal.MOUSE_MODES)
            self.assertEqual(self.received(owner), expected)

    def test_late_mouse_reports_are_dropped_even_after_capture_requests(self):
        self.bridge.terminal.start()
        for focus, owner in (('remote', self.bridge.remote), ('local', self.bridge.local)):
            self.bridge.focus = focus
            self.bridge.terminal.render(owner, b'\x1b[?1000;1006h')
            reports = b'\x1b[<0;5;1M\x1b[<0;5;2m\x1b[M !!\x1b[32;12;9M'
            for byte in b'pass' + reports + b'word\r':
                self.bridge.keyboard(bytes([byte]))
            self.assertEqual(self.received(owner), b'password\r')

    def test_wheel_scrolls_saved_history_without_typing_into_shell(self):
        self.bridge.terminal.start()
        display = self.bridge.terminal.display
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[2m' + b'line\r\n' * 40)
        for byte in b'\x1b[<64;5;4M':
            self.bridge.keyboard(bytes([byte]))
        self.assertEqual(display.pane(self.bridge.remote).screen.scroll_offset, 3)
        self.assertEqual(self.received(self.bridge.remote), b'')
        self.bridge.terminal.render(self.bridge.local, b'CODEX\r\n' * 40)
        self.bridge.switch_focus('local')
        self.bridge.keyboard(b'\x1b[<64;5;4M')
        self.assertEqual(display.pane(self.bridge.local).screen.scroll_offset, 3)
        self.bridge.keyboard(b'\x1b[<65;5;4M')
        self.assertEqual(display.pane(self.bridge.local).screen.scroll_offset, 0)
        self.assertEqual(display.pane(self.bridge.remote).screen.scroll_offset, 3)
        self.assertEqual(self.received(self.bridge.local), b'')

    def test_only_wheel_reaches_mouse_aware_application_with_adjusted_row(self):
        self.bridge.terminal.start()
        self.bridge.focus = 'local'
        self.bridge.terminal.render(self.bridge.local, b'\x1b[?1000;1006h')
        self.bridge.keyboard(b'\x1b[<64;5;4M\x1b[<65;5;4M\x1b[<80;5;4M'
                             b'\x1b[<0;5;4M\x1b[<0;5;4m\x1b[<32;5;4M')
        self.assertEqual(self.received(self.bridge.local), b'\x1b[<64;5;3M\x1b[<65;5;3M\x1b[<80;5;3M')
        self.assertEqual(self.received(self.bridge.remote), b'')

    def test_wheel_encoding_matches_application_and_late_events_are_ignored(self):
        self.bridge.terminal.start()
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[?1000h')
        self.bridge.keyboard(b'\x1b[<64;5;4M')
        self.assertEqual(self.received(self.bridge.remote), b'\x1b[M' + bytes((96, 37, 35)))
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[?1015h')
        self.bridge.keyboard(b'\x1b[M' + bytes((97, 37, 36)))
        self.assertEqual(self.received(self.bridge.remote), b'\x1b[M' + bytes((96, 37, 35)) + b'\x1b[97;5;3M')
        self.writes.clear()
        self.bridge.keyboard(b'\x1b[<64;5;1M\x1b[<65;81;4M\x1b[<64;5;25M\x1b[<66;5;4M\x1b[<64;5;4m')
        self.bridge.keyboard(b'\x1dm\x1b[<64;5;4M')
        self.assertEqual(self.received(self.bridge.remote), b'')

    def test_live_shortcut_typing_and_paste_leave_history_without_injecting_shortcuts(self):
        self.bridge.terminal.start()
        display = self.bridge.terminal.display
        self.bridge.terminal.render(self.bridge.remote, b'line\r\n' * 40)
        for input_data in (b'\x1db', b'x', b'\x1b[A', b'\x1b[200~paste\x1b[201~'):
            display.scroll(self.bridge.remote, 6)
            self.bridge.keyboard(input_data)
            self.assertEqual(display.pane(self.bridge.remote).screen.scroll_offset, 0)
        self.assertEqual(self.received(self.bridge.remote), b'x\x1b[Apaste')

    def test_theme_probe_responses_are_cached_and_never_become_authentication_input(self):
        self.bridge.terminal.start()
        self.assertIn(b'\x1b]11;?\x1b\\', self.writes[1])
        for byte in b'pass\x1b]11;rgb:abcd/1234/0000\x1b\\word\r':
            self.bridge.keyboard(bytes([byte]))
        self.assertEqual(self.received(self.bridge.remote), b'password\r')
        self.bridge.terminal.render(self.bridge.local, b'\x1b]11;?\x07')
        self.assertEqual(self.received(self.bridge.local), b'\x1b]11;rgb:abcd/1234/0000\x1b\\')
        self.bridge.keyboard(b'\x1b]11;rgb:ffff/ffff/ffff\x07')
        self.assertEqual(self.bridge.terminal.colors['11'], 'abcd/1234/0000')

    def test_cursor_queries_while_scrolled_use_live_application_coordinates(self):
        self.bridge.terminal.start()
        self.bridge.terminal.render(self.bridge.remote, b'line\r\n' * 40 + b'cursor')
        pane = self.bridge.terminal.display.pane(self.bridge.remote)
        expected = f'\033[{pane.screen.cursor.y + 1};{pane.screen.cursor.x + 1}R'.encode()
        self.bridge.terminal.display.scroll(self.bridge.remote, 6)
        self.bridge.terminal.render(self.bridge.remote, b'\x1b[6n')
        self.assertEqual(self.received(self.bridge.remote), expected)
        self.assertEqual(pane.screen.scroll_offset, 6)

    def test_focus_events_and_key_releases_do_not_leave_history(self):
        self.bridge.terminal.start()
        self.bridge.terminal.render(self.bridge.remote, b'line\r\n' * 40 + b'\x1b[?1004h')
        display = self.bridge.terminal.display
        display.scroll(self.bridge.remote, 6)
        self.bridge.keyboard(b'\x1b[I\x1b[O\x1b[99;5:3u')
        self.assertEqual(display.pane(self.bridge.remote).screen.scroll_offset, 6)
        self.assertEqual(self.received(self.bridge.remote), b'\x1b[I\x1b[O')

    def test_quit_shortcut_does_not_type_into_the_remote_session(self):
        self.bridge.keyboard(b'\x1dq')
        self.assertFalse(self.bridge.running)
        self.assertEqual(self.bridge.result, 130)
        self.assertEqual(self.received(self.bridge.remote), b'')

    def test_navigation_and_unicode_input_are_preserved(self):
        data = b'\x1b[A\x1b[B\x1b[1;5C' + 'é🐈'.encode() + b'\r'
        self.bridge.keyboard(data)
        self.assertEqual(self.received(self.bridge.remote), data)

    def test_bracketed_paste_does_not_interpret_shortcuts_or_interrupts(self):
        self.bridge.focus = 'local'
        self.bridge.terminal.state(self.bridge.local)['modes'].add(2004)
        data = b'\x1b[200~literal\x1dr\x1b[9;9R\x03\x1b]unterminated OSC\x1b[201~'
        for byte in data:
            self.bridge.keyboard(bytes([byte]))
        self.assertEqual(self.bridge.focus, 'local')
        self.assertEqual(self.received(self.bridge.local), data)
        self.assertEqual(self.received(self.bridge.remote), b'')
        self.assertFalse(self.bridge.terminal.pasting)

    def test_background_shell_modes_are_used_for_password_handoff(self):
        self.bridge.focus = 'local'
        self.bridge.output(b'\x1b[?2004h')
        self.bridge.output(b'\x1b[?2004l')
        self.assertEqual(self.writes.get(1, b''), b'')
        self.assertNotIn(2004, self.bridge.terminal.state(self.bridge.remote)['modes'])
        self.bridge.keyboard(b'\x1dr\x1b[200~password\x1b[201~\r')
        self.assertEqual(self.received(self.bridge.remote), b'password\r')

    def test_windows_terminal_modes_and_late_key_events(self):
        self.bridge.terminal.enabled = True
        self.bridge.terminal.render(self.bridge.local, b'\x1b[?9001h')
        self.bridge.switch_focus('remote')
        self.assertIn(b'\x1b[?9001l', self.writes[1])
        self.bridge.keyboard(b'\x1b[80;25;112;1;0;1_\x1b[80;25;112;0;0;1_')
        self.bridge.keyboard(b'\x1b[65;30;97;1_\x1b[13;28;13;1_')
        self.assertEqual(self.received(self.bridge.remote), b'pa\r')
        self.writes.clear()
        self.bridge.switch_focus('local')
        self.assertIn(b'\x1b[?9001h', self.writes[1])

    def test_windows_shortcut_and_utf16_pair(self):
        self.bridge.focus = 'local'
        self.bridge.keyboard(b'\x1b[221;27;29;1;8;1_\x1b[82;19;114;1_')
        self.assertEqual(self.bridge.focus, 'remote')
        self.bridge.keyboard(b'\x1b[0;0;55357;1_\x1b[0;0;56328;1_')
        self.assertEqual(self.received(self.bridge.remote), '🐈'.encode())

    def test_standalone_escape_still_reaches_the_application(self):
        self.bridge.keyboard(b'\x1b')
        self.assertEqual(self.received(self.bridge.remote), b'')
        with patch.object(module.time, 'monotonic', return_value=self.bridge.terminal.input_since + .1):
            self.assertEqual(self.bridge.terminal.flush_input(), b'\x1b')

    def test_terminal_reply_handles_short_writes(self):
        sent = bytearray()
        def short_write(fd, data):
            sent.extend(data[:1])
            return 1
        with patch.object(module.os, 'write', side_effect=short_write):
            self.bridge.deliver_terminal(self.bridge.remote, b'\x1b[2;3R')
        self.assertEqual(sent, b'\x1b[2;3R')


if __name__ == '__main__':
    os.environ.setdefault('PYTHONDONTWRITEBYTECODE', '1')
    unittest.main()
