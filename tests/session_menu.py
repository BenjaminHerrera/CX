"""Cursor/action/state routing regressions using disposable histories and PTYs."""
import importlib.util
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
from cx_sessions import SessionMenu, clean, fit, relative_time
spec = importlib.util.spec_from_file_location('bridge', ROOT/'bin/cx-ssh-bridge.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
ID = '11111111-1111-4111-8111-111111111111'
OTHER = '22222222-2222-4222-8222-222222222222'


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, CX_DATA_HOME=self.temp.name, CX_SESSION_MENU='1', CX_AGENT='codex', CX_ACCOUNT='work')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.bridge = module.Bridge('host', '/remote', ['/cx', '/project', '--agent', 'codex', '--account', 'work', '--add-dir', '/extra', 'a task not to replay'])
        self.bridge.local = (77, Mock())
        self.bridge.ready, self.bridge.focus = True, 'local'
        self.bridge.notice = Mock()
        self.bridge.runtime = self.temp.name
        self.bridge.mount_files = Mock()
        self.bridge.spawn = Mock(return_value=(88, Mock(pid=321)))
        self.bridge.resize = Mock()
        self.menu = self.bridge.menu
        self.menu.request = Mock()
        self.menu.rows = [dict(agent='codex', id=ID, name='計画', project='/p', updated=1), dict(agent='claude', id=ID, name='Duplicate', project='/p', updated=1)]
        self.menu.open()

    def test_cursor_and_refresh_preserve_cli_uuid_not_active(self):
        self.menu.active = ('codex', ID)
        self.menu.handle(b'\x1b[B')
        self.assertEqual(self.menu.cursor, 1)
        self.assertEqual(self.menu.active, ('codex', ID))
        self.menu.replace(list(reversed(self.menu.rows)))
        self.assertEqual(self.menu.cursor, 0)
        self.assertEqual(self.menu.selected()['agent'], 'claude')

    def test_automatic_start_only_on_successful_empty_history(self):
        (Path(self.temp.name) / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        self.bridge.local = None
        self.bridge.start_local = Mock()
        for response, status, starts in [
            ({'error': 'History unavailable'}, 1, False),
            ({'rows': 'invalid'}, 0, False),
            ({'rows': self.menu.rows.copy()}, 0, False),
            ({'rows': []}, 0, True),
        ]:
            with self.subTest(response=response):
                self.menu.close()
                self.menu.open(start_if_empty=True)
                self.menu.worker = Mock(returncode=status)
                self.menu.worker.poll.return_value = status
                self.menu.buffer = json.dumps(response).encode()
                self.menu.started = time.monotonic()
                self.menu.operation = 'list'
                self.bridge.start_local.reset_mock()
                with patch('cx_sessions.os.read', return_value=b''):
                    self.menu.poll()
                self.assertEqual(self.bridge.start_local.called, starts)
                self.assertEqual(self.menu.opened, not starts)
                if status:
                    self.assertIn('History unavailable', self.menu.message)

    def poll_response(self, response, operation='list', status=0):
        self.menu.worker = Mock(returncode=status)
        self.menu.worker.poll.return_value = status
        self.menu.buffer = json.dumps(response).encode()
        self.menu.started = time.monotonic()
        self.menu.operation = operation
        with patch('cx_sessions.os.read', return_value=b''):
            self.menu.poll()

    def test_archived_only_startup_is_discoverable_and_empty_local_start_stays_running(self):
        (self.menu.data_home / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        self.bridge.host, self.bridge.local = '', None
        self.bridge.start_local = Mock()
        self.menu.start_if_empty = True
        self.poll_response({'rows': [dict(self.menu.rows[0], archived=True)]})
        self.assertEqual(self.menu.status_filter, 'Archived')
        self.assertEqual(len(self.menu.rows), 1)
        self.bridge.start_local.assert_not_called()
        self.menu.start_if_empty = True
        self.poll_response({'rows': []})
        self.bridge.start_local.assert_called_once()
        self.assertTrue(self.bridge.running)

    def test_archive_and_restore_actions_protect_live_rows(self):
        self.menu.active = ('codex', ID)
        self.menu.handle(b'a')
        self.assertIn('running assistant', self.menu.message)
        self.menu.request.reset_mock()
        self.menu.active = None
        self.menu.handle(b'a')
        self.menu.request.assert_called_once_with('archive', agent='codex', id=ID)
        self.menu.rows[0]['archived'] = True
        self.menu.handle(b'u')
        self.menu.request.assert_called_with('restore', agent='codex', id=ID)

    def test_enter_archived_restores_then_resumes_only_after_success(self):
        (self.menu.data_home / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        self.menu.rows[0]['archived'] = True
        self.menu.activate_selected()
        self.menu.request.assert_called_with('restore', agent='codex', id=ID)
        self.bridge.spawn.assert_not_called()
        self.poll_response({'error': 'Native archive failed'}, operation='restore', status=1)
        self.bridge.spawn.assert_not_called()
        self.assertIsNone(self.menu.restore_then_resume)
        self.menu.activate_selected()
        self.poll_response({'ok': True}, operation='restore')
        self.bridge.spawn.assert_called_once()
        self.assertEqual(self.menu.active, ('codex', ID))

    def test_closing_sessions_cancels_delayed_restore_resume(self):
        (self.menu.data_home / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        self.menu.rows[0]['archived'] = True
        old = self.bridge.local
        self.menu.activate_selected()
        self.menu.handle(b'\x1b')
        self.assertFalse(self.menu.opened)
        self.poll_response({'ok': True}, operation='restore')
        self.assertIs(self.bridge.local, old)
        self.bridge.spawn.assert_not_called()
        self.assertFalse(self.menu.saved)
        self.assertIsNone(self.menu.restore_then_resume)

    def test_reopening_sessions_does_not_revive_cancelled_restore_intent(self):
        (self.menu.data_home / 'profiles' / 'codex' / 'work').mkdir(parents=True)
        self.menu.rows[0]['archived'] = True
        self.menu.activate_selected()
        self.menu.close()
        self.menu.open()
        self.poll_response({'ok': True}, operation='restore')
        self.bridge.spawn.assert_not_called()
        self.assertIsNone(self.menu.restore_then_resume)

    def test_claude_native_agent_boundary_survives_new_and_resume(self):
        for native in (['--agent', 'reviewer'], ['--agent=reviewer']):
            for action in ('new', 'resume'):
                with self.subTest(native=native, action=action):
                    os.environ['CX_AGENT'] = 'claude'
                    self.bridge.launcher = ['/cx', '/project', '--agent', 'claude', '--account', 'work',
                                            '--'] + native + ['--model', 'chosen']
                    self.menu.saved.clear()
                    self.menu.active = None
                    self.menu.live_row = None
                    self.bridge.local = (77, Mock())
                    self.menu.opened = True
                    if action == 'new':
                        self.menu.new_conversation()
                    else:
                        self.menu.choose(dict(agent='claude', id=OTHER, name='Claude'), 'work')
                    args = self.bridge.launcher
                    self.assertIn('--', args)
                    boundary = args.index('--')
                    self.assertEqual(args[:boundary], ['/cx', '/project', '--agent', 'claude', '--account', 'work'])
                    for argument in native:
                        self.assertIn(argument, args[boundary+1:])
                    self.assertIn('chosen', args[boundary+1:])
                    if action == 'resume':
                        self.assertEqual(args[-2:], ['--resume', OTHER])
                    else:
                        self.assertIn('--session-id', args[boundary+1:])

    def test_codex_execution_policy_survives_new_and_same_cli_resume(self):
        policies = [
            ['-s', 'workspace-write', '-a', 'on-request'],
            ['--sandbox', 'workspace-write', '--ask-for-approval', 'on-request'],
            ['--sandbox=workspace-write', '--ask-for-approval=on-request'],
            ['-s=workspace-write', '-a=on-request'],
            ['-sworkspace-write', '-aon-request'],
        ]
        for policy in policies:
            for action in ('new', 'resume'):
                with self.subTest(policy=policy, action=action):
                    self.bridge.launcher = ['/cx', '/project', '--agent', 'codex', '--account', 'work'] + policy
                    self.menu.saved.clear()
                    self.menu.active = None
                    self.menu.live_row = None
                    self.bridge.local = (77, Mock())
                    self.menu.opened = True
                    if action == 'new':
                        self.menu.new_conversation()
                    else:
                        self.menu.choose(dict(agent='codex', id=OTHER, name='Codex'), 'work')
                    for argument in policy:
                        self.assertIn(argument, self.bridge.launcher)

    def test_new_conversation_preserves_options_and_saved_draft(self):
        old = self.bridge.local
        self.bridge.launcher = ['/cx', '/project', '--agent', 'codex', '--account', 'work', '--model', 'chosen']
        self.menu.active = ('codex', ID)
        self.menu.handle(b'n')
        self.assertIs(self.menu.saved[('codex', ID)]['item'], old)
        self.assertIn('--model', self.bridge.launcher)
        self.assertIn('chosen', self.bridge.launcher)
        self.assertNotIn('resume', self.bridge.launcher)
        self.assertIsNone(self.menu.active)
        self.bridge.spawn.assert_called_once()

    def test_a_new_conversation_does_not_wait_for_the_list(self):
        self.menu.start_if_empty = True
        for operation, started in (('archive', False), ('remove', False), ('list', True)):
            with self.subTest(operation=operation):
                self.menu.worker, self.menu.operation = Mock(), operation
                self.menu.handle(b'n')
                self.assertEqual((self.bridge.spawn.called, self.menu.opened), (started, not started))
        # The list arrives later and changes nothing in the new conversation.
        new = self.bridge.local
        self.poll_response({'rows': []})
        self.assertIsNone(self.menu.worker)
        self.assertIs(self.bridge.local, new)
        self.bridge.spawn.assert_called_once()

    def test_pagination_deletion_refresh_and_empty_state(self):
        self.menu.rows = [dict(self.menu.rows[0], id=f'{i:08x}-1111-4111-8111-111111111111') for i in range(50)]
        self.menu.handle(b'\x1b[6~')
        self.assertGreater(self.menu.cursor, 0)
        before = self.menu.cursor
        self.menu.handle(b'\x1b[<65;5;5M')
        self.assertEqual(self.menu.cursor, before+3)
        self.menu.handle(b'\x1b[3~')
        target = self.menu.target.copy()
        self.menu.handle(b'n')
        self.menu.request.assert_called_with('plan', agent=target['agent'], id=target['id'])
        self.menu.handle(b'd')
        plan = self.menu.deletion = dict(conversations=[], workflows=[], labels={}, warnings=[], running=[], unsaved=['worktree:'+ID],
                                         descriptions={'worktree:'+ID: '2 changed files in the worktree of Issue #12 (abcdef01)'})
        self.menu.discard_index = -1
        self.menu.handle(b'y')
        self.assertEqual(self.menu.request.call_args.args[0], 'plan')
        self.menu.handle(b'y')
        self.menu.request.assert_called_with('remove', plan=plan, agent=target['agent'], id=target['id'])
        self.poll_response(dict(review=plan), operation='remove')
        self.assertEqual(self.menu.mode, 'delete')
        self.assertEqual(self.menu.discard_index, 0)
        self.menu.request.reset_mock()
        self.menu.handle(b'n')
        self.menu.request.assert_not_called()
        self.menu.replace([]); self.menu.draw()
        self.assertIsNone(self.menu.selected())

    def test_a_short_claude_cleanup_only_delays_a_start(self):
        history = self.menu.data_home/'history/claude'
        lock = history/'cx-delete-lock'
        lock.mkdir(parents=True)
        timer = threading.Timer(.4, lock.rmdir)
        timer.start()
        with patch.dict(os.environ, CX_AGENT='claude', CX_ACCOUNT='work'):
            self.menu.launched()
        timer.join()
        self.assertEqual(json.loads(self.menu.lease.read_text())['account'], 'work')
        self.menu.lease.unlink()
        self.menu.lease = None

    def test_rename_target_and_pasted_shortcut_do_not_leak(self):
        self.menu.handle(b'r'); self.menu.handle(b'\x15')
        for byte in '日本語'.encode():
            self.menu.handle(bytes([byte]))
        self.menu.handle(b'\x1b[200~')
        self.menu.handle(b'\x1d'); self.menu.handle(b's'); self.menu.handle(b'\x1b[201~')
        self.assertEqual(self.menu.text, '日本語s')
        self.menu.handle(b'\r')
        self.menu.request.assert_called_with('rename', agent='codex', id=ID, value='日本語s')

    def test_cancel_restores_owner_styles_scroll_and_draft(self):
        self.menu.close()
        owner = self.bridge.local
        self.bridge.terminal.switch(owner, 'CODEX / work')
        self.bridge.terminal.display.feed(owner, b'\x1b[31mDRAFT')
        pane = self.bridge.terminal.display.pane(owner)
        before = pane.screen.display[:]
        pane.screen.scroll_offset = 7
        self.menu.open(); self.menu.handle(b'q')
        self.assertIs(self.bridge.terminal.display.active, owner)
        self.assertEqual(pane.screen.display, before)
        self.assertEqual(pane.screen.scroll_offset, 7)
        self.assertEqual(pane.screen.buffer[0][0].fg, 'red')

    def test_shortcut_from_both_screens_and_paste_does_not_open(self):
        self.menu.close()
        for focus in ('local', 'remote'):
            self.bridge.focus = focus
            self.bridge.keyboard(b'\x1ds')
            self.assertTrue(self.menu.opened)
            self.menu.close()
        self.bridge.focus = 'local'
        with patch.object(self.bridge, 'deliver_terminal') as deliver:
            self.bridge.keyboard(b'\x1b[200~\x1ds\x1b[201~')
            self.assertFalse(self.menu.opened)
            self.assertTrue(deliver.called)

    def test_switch_gates_live_work_and_rechecks_at_clean_handoff(self):
        self.bridge.pending = {'job_id': ID}
        self.menu.choose(self.menu.rows[0], 'work')
        self.assertIsNone(self.menu.queued)
        self.bridge.pending = None
        self.menu.queued = (dict(self.menu.rows[0]), 'work')
        self.bridge.pending = {'job_id': ID}
        self.assertTrue(self.menu.handoff(0))
        self.assertIsNone(self.menu.queued)

    def test_idle_allocation_and_remote_state_survive_switch(self):
        allocation = {'id': ID, 'ready': True, 'child': None}
        pending = {'job_id': ID}
        self.bridge.interactive, self.bridge.pending = allocation, pending
        self.bridge.start_local = Mock()
        self.bridge.launcher += ['-c', 'features.cli_resume_account_check=true']
        self.menu.choose(self.menu.rows[0], 'work')
        self.assertIsNone(self.menu.queued)
        self.assertIs(self.bridge.interactive, allocation)
        self.assertIs(self.bridge.pending, pending)
        self.assertEqual(self.bridge.launcher[-2:], ['resume', ID])
        self.assertNotIn('a task not to replay', self.bridge.launcher)
        self.assertIn('/extra', self.bridge.launcher)
        self.assertIn('features.cli_resume_account_check=true', self.bridge.launcher)

    def test_enter_parks_and_restores_existing_process_and_draft(self):
        old = self.bridge.local
        self.menu.active = ('codex', ID)
        self.bridge.terminal.display.feed(old, b'\x1b[31mUNSENT DRAFT')
        pane = self.bridge.terminal.display.pane(old)
        pane.screen.scroll_offset = 3
        self.menu.choose(dict(self.menu.rows[0], id=OTHER), 'work')
        self.assertIs(self.menu.saved[('codex', ID)]['item'], old)
        self.assertNotEqual(self.bridge.local, old)
        self.assertIsNone(self.menu.queued)
        self.bridge.spawn.assert_called_once()
        self.menu.open()
        self.menu.choose(self.menu.saved[('codex', ID)]['row'], 'work')
        self.assertIs(self.bridge.local, old)
        self.assertIs(self.bridge.terminal.display.active, old)
        self.assertEqual(pane.screen.scroll_offset, 3)
        self.assertEqual(pane.screen.buffer[0][0].fg, 'red')
        self.assertIn('UNSENT DRAFT', '\n'.join(pane.screen.display))
        self.bridge.spawn.assert_called_once()

    def test_new_claude_history_row_restores_running_process(self):
        os.environ['CX_AGENT'] = 'claude'
        (self.menu.data_home / 'profiles' / 'claude' / 'work').mkdir(parents=True)
        self.bridge.launcher = ['/cx', '/project', '--agent', 'claude', '--account', 'work']
        with patch('cx_sessions.uuid.uuid4', return_value=ID):
            self.menu = self.bridge.menu = SessionMenu(self.bridge)
        self.menu.request = Mock()
        native_id = ID
        old = self.bridge.local
        self.bridge.terminal.display.feed(old, b'CLAUDE UNSENT DRAFT')
        row = dict(agent='claude', id=native_id, name='Native Claude conversation', updated=1)
        self.menu.replace([row])
        self.menu.open()
        self.menu.choose(dict(row, id=OTHER), 'work')
        self.assertIn(('claude', native_id), self.menu.saved)
        self.menu.open()
        self.menu.replace([row, dict(row, id=OTHER)])
        self.menu.cursor = 0
        self.menu.activate_selected()
        self.assertIs(self.bridge.local, old)
        self.assertEqual(self.menu.active, ('claude', native_id))
        self.assertEqual(self.bridge.spawn.call_count, 1)
        self.assertIn('CLAUDE UNSENT DRAFT',
                      '\n'.join(self.bridge.terminal.display.pane(old).screen.display))

    def test_claude_native_selection_arguments_keep_their_identity(self):
        os.environ['CX_AGENT'] = 'claude'
        for native in (['--resume', ID], ['--session-id', ID], ['--continue'], ['--resume']):
            with self.subTest(native=native):
                self.bridge.launcher = ['/cx', '/project', '--agent', 'claude', '--account', 'work'] + native
                original = self.bridge.launcher[:]
                menu = SessionMenu(self.bridge)
                self.assertEqual(self.bridge.launcher, original)
                expected = ('claude', ID) if len(native) == 2 else None
                self.assertEqual(menu.active, expected)

    def test_unsafe_switch_keeps_original_process_and_clear_reason(self):
        old = self.bridge.local
        for ready, focus, pending in [(False, 'local', None), (True, 'remote', None),
                                       (True, 'local', {'job_id': ID})]:
            self.bridge.ready, self.bridge.focus, self.bridge.pending = ready, focus, pending
            self.menu.choose(self.menu.rows[0], 'work')
            self.assertIs(self.bridge.local, old)
            self.assertFalse(self.menu.saved)
            self.assertTrue(self.menu.opened)
            self.assertIn('Switch refused', self.menu.message)
        self.bridge.spawn.assert_not_called()

    def test_saved_writer_lease_and_unknown_identity_remain_live_until_exit(self):
        lease = Path(self.temp.name)/'writer.json'
        lease.write_text('{}')
        self.menu.lease = lease
        old = self.bridge.local
        self.menu.choose(self.menu.rows[0], 'work')
        saved = next(iter(self.menu.saved.values()))
        self.assertTrue(saved['row']['local_only'])
        self.assertTrue(saved['row']['id'].startswith('live-'))
        self.assertTrue(lease.exists())
        self.menu.background_exited(old, 1)
        self.assertFalse(lease.exists())
        self.assertFalse(self.menu.saved)
        self.assertIn('No command was replayed', self.menu.message)

    def test_last_claude_lease_release_runs_queued_cleanup(self):
        root = self.menu.data_home / 'history' / 'claude'
        live = root / 'cx-live'
        live.mkdir(parents=True)
        (root / 'cx-pending-delete').mkdir()
        (root / 'cx-pending-delete' / (ID + '.json')).write_text('{}')
        lease = live / 'instance.json'
        other = live / 'other.json'
        lease.write_text('{}')
        other.write_text('{}')
        self.menu.lease = lease
        with patch('cx_sessions.subprocess.run') as cleanup:
            self.menu.release()
            cleanup.assert_not_called()
            other.unlink()
            self.menu.cleanup_claude_removals()
            cleanup.assert_called_once()
            self.assertEqual(cleanup.call_args.args[0][1:],
                             ['sessions', 'cleanup-claude', '--agent', 'claude'])

    def test_resize_includes_background_ptys(self):
        self.menu.choose(self.menu.rows[0], 'work')
        with patch.object(module.fcntl, 'ioctl', return_value=struct.pack('HHHH', 30, 100, 0, 0)) as ioctl:
            module.Bridge.resize(self.bridge)
        resized = [call.args[0] for call in ioctl.call_args_list[1:]]
        self.assertIn(77, resized)
        self.assertIn(88, resized)

    def test_failed_handoff_never_launches_and_active_cannot_delete(self):
        self.menu.queued = (dict(self.menu.rows[0]), 'work')
        self.bridge.start_local = Mock()
        self.assertTrue(self.menu.handoff(1))
        self.bridge.start_local.assert_not_called()
        self.menu.active = ('codex', ID)
        self.menu.mode = 'list'; self.menu.handle(b'd')
        self.assertEqual(self.menu.mode, 'list')

    def test_ssh_switch_refreshes_guidance_and_keeps_transport(self):
        self.bridge.runtime = self.temp.name
        self.bridge.mount_files = Mock()
        self.bridge.resize = Mock()
        self.bridge.spawn = Mock(return_value=(88, Mock(pid=321)))
        remote = self.bridge.remote = (99, Mock())
        jobs = self.bridge.jobs
        self.menu.choose(self.menu.rows[1], 'claude-work')
        self.assertIsNone(self.menu.queued)
        args, env = self.bridge.spawn.call_args.args
        self.assertEqual(args[-2:], ['--resume', ID])
        self.assertIn('host', env['CX_SSH_INSTRUCTIONS'])
        self.assertIn('/remote', env['CX_SSH_INSTRUCTIONS'])
        self.assertIn('Never replay', env['CX_SSH_INSTRUCTIONS'])
        self.assertIs(self.bridge.remote, remote)
        self.assertIs(self.bridge.jobs, jobs)
        self.assertEqual(env['CX_AGENT'], 'claude')
        self.menu.release()

    def test_unicode_sanitization_and_resize(self):
        self.assertNotIn('\x1b', clean('bad\x1b[31m'))
        self.assertEqual(fit('日本語', 4), '日本')
        for rows, columns in ((5, 15), (24, 80), (40, 120)):
            self.bridge.terminal.display.resize(rows, columns)
            self.menu.draw()
            pane = self.bridge.terminal.display.pane(self.menu.owner)
            self.assertEqual(pane.screen.columns, columns)

    def test_search_handles_unicode_and_keeps_action_keys_as_search_text(self):
        self.menu.replace(self.menu.rows[:])
        self.menu.handle(b'/')
        for byte in '計画'.encode():
            self.menu.handle(bytes([byte]))
        self.assertEqual(len(self.menu.rows),1)
        self.assertEqual(self.menu.selected()['id'],ID)
        self.menu.handle(b'\x15')
        self.menu.handle(b'q'); self.menu.handle(b'r'); self.menu.handle(b'd')
        self.assertEqual(self.menu.query,'qrd')
        self.assertTrue(self.menu.opened)
        self.menu.request.assert_called_once_with('list')
        self.menu.handle(b'\x15'); self.menu.handle(b'\x1b')
        self.assertEqual(self.menu.mode,'list')
        self.assertEqual(len(self.menu.rows),2)

    def test_native_style_filter_controls_sort_and_density_preserve_identity(self):
        rows=self.menu.rows[:]+[dict(self.menu.rows[0],id=OTHER,name='Archived',archived=True)]
        self.menu.replace(rows)
        self.assertEqual(len(self.menu.rows),2)
        self.menu.handle(b'\t'); self.menu.handle(b'\x1b[C')
        self.assertEqual(self.menu.cli_filter,'Codex')
        self.assertEqual([r['agent'] for r in self.menu.rows],['codex'])
        self.menu.handle(b'\t'); self.menu.handle(b'\x1b[C')
        self.assertEqual(self.menu.status_filter,'Archived')
        self.assertEqual(self.menu.selected()['id'],OTHER)
        self.menu.handle(b'\t'); self.menu.handle(b'\x1b[C')
        self.assertEqual(self.menu.sort,'Updated')
        old=self.menu.page_size(); self.menu.handle(b'\x0f')
        self.assertFalse(self.menu.dense)
        self.assertLess(self.menu.page_size(),old)
        self.assertEqual(self.menu.selected()['id'],OTHER)

    def test_initial_name_sort_and_dense_rows(self):
        self.assertEqual(self.menu.sort, 'Name')
        self.assertTrue(self.menu.dense)
        self.menu.replace([dict(self.menu.rows[0], name='Zulu', updated=900),
                           dict(self.menu.rows[1], name='alpha', updated=1)])
        self.assertEqual([row['name'] for row in self.menu.rows], ['alpha', 'Zulu'])

    def test_metadata_is_separate_and_right_aligned_after_resize(self):
        self.menu.rows = [dict(self.menu.rows[0], name='日本語'*40), self.menu.rows[1]]
        self.menu.active = ('codex', ID)
        for dense in (True, False):
            self.menu.dense = dense
            for width in (120, 80, 38, 25, 15, 80):
                self.bridge.terminal.display.resize(30, width)
                self.menu.draw()
                screen = self.bridge.terminal.display.pane(self.menu.owner).screen
                lines = screen.display
                name = next(line for line in lines if '› 日' in line)
                self.assertIn('*', name)
                if width >= 32:
                    self.assertIn(' │ ', name)
                    self.assertIn('codex · ', name)
                    # The final metadata cell is the last terminal column,
                    # regardless of the Unicode title's width.
                    self.assertNotEqual(screen.buffer[lines.index(name)][width-1].data, ' ')
                else:
                    meta = lines[lines.index(name)+1]
                    self.assertIn('codex · ', meta)
                    self.assertTrue(meta.startswith(' '))
                    self.assertNotIn('codex', name)
                self.assertEqual(self.menu.selected()['id'], ID)

    def test_metadata_dividers_align_and_cli_colors_survive_selection_and_density(self):
        self.menu.rows = [dict(self.menu.rows[0], updated=time.time()),
                          dict(self.menu.rows[1], updated=1)]
        for dense in (True, False):
            self.menu.dense = dense
            for width in (120, 80, 38, 25, 80):
                self.bridge.terminal.display.resize(30, width)
                for selected in (0, 1):
                    self.menu.cursor = selected
                    self.menu.draw()
                    screen = self.bridge.terminal.display.pane(self.menu.owner).screen
                    row_numbers = [next(i for i, line in enumerate(screen.display) if name in line)
                                   for name in ('計画', 'Duplicate')]
                    if width >= 32:
                        dividers = [next(col for col, char in screen.buffer[i].items() if char.data == '│')
                                    for i in row_numbers]
                        self.assertEqual(dividers[0], dividers[1])
                        # A short relative time gets left padding inside the
                        # same metadata column as an older, longer timestamp.
                        self.assertIn(' │   ', screen.display[row_numbers[0]])
                    for index, color in enumerate(('87cefa', 'd97757')):
                        char = next(char for char in screen.buffer[row_numbers[index]].values() if char.data in ('計', 'D'))
                        self.assertEqual(char.fg, color)
                        self.assertEqual(char.bold, index == selected)

    def test_metadata_width_tracks_longest_filtered_row_and_stays_stable_across_pages(self):
        now = 1800000000
        base = self.menu.rows[0]
        recent = dict(base, name='Recent', updated=now-120)
        older = dict(base, id=OTHER, name='Older', updated=1, agent='claude')
        with patch('cx_sessions.time.time', return_value=now):
            self.menu.rows = [recent]
            for width in (120, 80, 38):
                self.bridge.terminal.display.resize(24, width)
                self.menu.draw()
                screen = self.bridge.terminal.display.pane(self.menu.owner).screen
                line = next(line for line in screen.display if '› Recent' in line)
                expected = min(width//2, len('codex · 2m ago'))
                self.assertEqual(line.index('│'), width-expected-2)
                self.assertIn('│ codex · 2m ago', line)
            self.bridge.terminal.display.resize(24, 80)
            self.menu.rows = [recent]+[dict(recent, id=str(i)) for i in range(25)]+[older]
            positions = []
            for cursor in (0, len(self.menu.rows)-1):
                self.menu.cursor = cursor
                self.menu.draw()
                screen = self.bridge.terminal.display.pane(self.menu.owner).screen
                line = next(line for line in screen.display if '› ' in line and '│' in line)
                positions.append(line.index('│'))
            self.assertEqual(positions[0], positions[1])
            self.assertEqual(positions[0], 80-len('claude · Jan 01, 1970')-2)
            self.menu.replace([recent, older])
            self.menu.cli_filter = 'Codex'
            self.menu.apply_filters()
            self.menu.draw()
            screen = self.bridge.terminal.display.pane(self.menu.owner).screen
            line = next(line for line in screen.display if '› Recent' in line)
            self.assertEqual(line.index('│'), 80-len('codex · 2m ago')-2)


    def test_internal_toggle_is_explicit_and_marked(self):
        internal=dict(self.menu.rows[0],id=OTHER,name='Guardian review',internal=True)
        self.menu.replace(self.menu.rows+[internal])
        self.assertFalse(any(r.get('internal') for r in self.menu.rows))
        self.menu.handle(b'\x1bOQ')
        self.assertTrue(self.menu.include_internal)
        self.assertTrue(any(r.get('internal') for r in self.menu.rows))
        self.menu.request.assert_called_with('list')
        self.menu.handle(b'\x1bOQ')
        self.assertFalse(any(r.get('internal') for r in self.menu.rows))

    def test_native_style_layout_relative_times_and_small_terminal(self):
        self.assertEqual(relative_time(100,now=110),'just now')
        self.assertEqual(relative_time(100,now=400),'5m ago')
        self.assertEqual(relative_time(100,now=7300),'2h ago')
        for rows,columns in [(30,118),(24,80),(12,38)]:
            self.bridge.terminal.display.resize(rows,columns)
            self.menu.draw()
            screen=self.bridge.terminal.display.pane(self.menu.owner).screen
            text='\n'.join(screen.display)
            self.assertIn('Resume a previous session',text)
            self.assertIn('› 計画',text)
            self.assertIn('Enter resume',text)
            self.assertIn('1 / 2',text)
            self.assertIn('Assistant: Codex',text)
            self.assertIn('Account: work',text)
        self.menu.handle(b'd')
        text='\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display)
        self.assertIn(ID,text)
        self.assertIn('ALL accounts',text)
        self.assertIn('cannot be undone',text)

    def test_menu_banner_is_simple_and_prior_header_is_restored(self):
        display=self.bridge.terminal.display
        display.notice('A transient transport notice')
        self.assertEqual(display.header().strip(),'Sessions  --  Ctrl-] ?: Help Menu')
        self.menu.close()
        self.bridge.terminal.switch(self.bridge.local,'CODEX / work')
        self.assertIn('CODEX/work',display.header())
        self.assertIn('Ctrl-] ?: Help Menu',display.header())
        self.menu.open()
        self.assertEqual(display.header().strip(),'Sessions  --  Ctrl-] ?: Help Menu')

    def test_local_banners_offer_sessions_without_an_ssh_shortcut(self):
        spec=importlib.util.spec_from_file_location('local_bridge',ROOT/'bin/cx-session-supervisor.py')
        local_module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(local_module)
        bridge=local_module.LocalBridge('','',['/cx','/project'])
        self.assertNotIn('SSH',bridge.terminal.display.header())
        bridge.spawn=Mock(return_value=(88,Mock(pid=321)))
        bridge.resize=Mock()
        bridge.start_local()
        self.assertIn('Ctrl-] ?: Help Menu',bridge.terminal.display.header())
        self.assertNotIn('SSH',bridge.terminal.display.header())

    def test_transport_notice_is_visible_below_the_compact_menu_banner(self):
        module.Bridge.notice(self.bridge,'SSH disconnected; command outcome unknown.')
        self.assertEqual(self.bridge.terminal.display.header().strip(),'Sessions  --  Ctrl-] ?: Help Menu')
        screen=self.bridge.terminal.display.pane(self.menu.owner).screen
        self.assertIn('SSH disconnected; command outcome unknown.','\n'.join(screen.display))

    def test_worker_startup_failure_keeps_terminal_and_remote_state(self):
        remote = self.bridge.remote = (99, Mock())
        with patch('cx_sessions.subprocess.Popen', side_effect=OSError('unavailable')):
            SessionMenu.request(self.menu, 'list')
        self.assertIs(self.bridge.remote, remote)
        self.assertTrue(self.menu.opened)
        self.assertIsNone(self.menu.worker)
        self.assertIn('No automatic retry', self.menu.message)

    def test_failed_native_start_does_not_tear_down_ssh_or_replay_task(self):
        remote = self.bridge.remote = (99, Mock())
        old = self.bridge.local
        self.bridge.start_local = Mock(side_effect=ValueError('reserved server'))
        self.menu.choose(self.menu.rows[0], 'work')
        self.assertIs(self.bridge.remote, remote)
        self.assertTrue(self.menu.opened)
        self.assertIsNone(self.menu.active)
        self.assertIn('reserved server', self.menu.message)
        self.assertIn('remote state is retained', self.menu.message)
        self.bridge.start_local.assert_called_once()
        self.menu.handle(b'q')
        self.assertIs(self.bridge.local, old)
        self.assertFalse(self.menu.opened)
        self.bridge.start_local.assert_called_once()

    def test_remote_bootstrap_cannot_steal_open_menu_or_route_keys_to_hidden_assistant(self):
        self.bridge.focus = 'remote'
        self.bridge.switch_focus('local')
        self.assertEqual(self.bridge.focus, 'remote')
        self.assertIs(self.bridge.terminal.display.active, self.menu.owner)
        self.bridge.local = None
        self.bridge.runtime = self.temp.name
        self.bridge.mount_files = Mock()
        self.bridge.spawn = Mock(return_value=(88, Mock(pid=321)))
        self.bridge.resize = Mock()
        self.bridge.start_local()
        self.assertIs(self.bridge.terminal.display.active, self.menu.owner)


class HelpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, CX_DATA_HOME=self.temp.name, CX_SESSION_MENU='1', CX_AGENT='claude', CX_ACCOUNT='work')
        env.start(); self.addCleanup(env.stop)
        self.bridge = module.Bridge('host', '/remote', ['/cx', '/project'])
        self.bridge.local, self.bridge.remote = (77, Mock()), (99, Mock())
        self.bridge.focus, self.bridge.ready = 'local', True
        self.bridge.terminal.switch(self.bridge.local, self.bridge.assistant_label)
        self.bridge.menu.request = Mock()
        self.bridge.menu.rows = [dict(agent='claude', id=ID, name='Session', project='/p', updated=1)]
        self.writer = patch.object(module.os, 'write', side_effect=lambda fd, data: len(data))
        self.write = self.writer.start(); self.addCleanup(self.writer.stop)

    def test_both_cli_account_labels_and_ssh_identity_survive_help(self):
        for agent in ('codex', 'claude'):
            for account in ('personal', '研究'):
                label = agent.upper()+' / '+account
                self.bridge.terminal.switch(self.bridge.local, label)
                self.bridge.help.open()
                self.assertEqual(self.bridge.terminal.display.header().strip(), agent.upper()+'/'+account+'  --  Ctrl-] ?: Help Menu')
                self.bridge.help.close()
                self.assertEqual(self.bridge.terminal.display.label, label)
        self.bridge.terminal.switch(self.bridge.remote, 'SSH')
        self.bridge.help.open()
        self.assertEqual(self.bridge.terminal.display.label, 'SSH')
        self.assertEqual(self.bridge.terminal.display.header().strip(), 'SSH  --  Ctrl-] ?: Help Menu')
        self.bridge.help.close()
        self.write.assert_not_called()

    def test_help_alias_palette_and_restored_banner(self):
        display = self.bridge.terminal.display
        self.bridge.help.open()
        self.assertEqual(display.header_styles[self.bridge.help.owner], '0;30;43')
        screen = display.pane(self.bridge.help.owner).screen
        title = next(i for i, line in enumerate(screen.display) if line.startswith('Help Menu'))
        self.assertEqual(screen.buffer[title][0].fg, 'brightbrown')
        key = next(i for i, line in enumerate(screen.display) if 'Ctrl-] ?' in line)
        self.assertEqual(screen.buffer[key][1].bg, 'brown')
        self.assertEqual(screen.buffer[key][1].fg, 'black')
        self.bridge.help.close()
        self.assertNotIn(display.active, display.header_styles)

    def test_badges_have_one_space_and_descriptions_align(self):
        display = self.bridge.terminal.display
        display.resize(120, 100)
        self.bridge.help.open()
        screen = display.pane(self.bridge.help.owner).screen
        columns = []
        entries = list(self.bridge.help.entries())
        self.assertFalse({'Safety', 'Native input', 'Scrollback', 'Sessions state', 'Help navigation'} & {key for key, _ in entries})
        for key, _ in entries:
            row = next(i for i, line in enumerate(screen.display) if line.startswith(' '+key+' '))
            cells = screen.buffer[row]
            badge = ''.join(cells[x].data for x in range(screen.columns) if cells[x].bg == 'brown')
            self.assertEqual(badge, ' '+key+' ')
            end = len(key)+2
            columns.append(next(x for x in range(end, screen.columns) if cells[x].data != ' '))
        self.assertEqual(len(set(columns)), 1)
        self.bridge.help.close()

    def test_connection_banner_advertises_only_help(self):
        self.bridge.terminal.render = Mock()
        self.bridge.connection_help()
        text = self.bridge.terminal.render.call_args.args[1].decode()
        self.assertIn('SSH  --  Ctrl-] ?: Help Menu', text)
        self.assertNotIn('Ctrl-] r', text)
        self.assertNotIn('Ctrl-] c', text)

    def test_open_close_keeps_focus_draft_history_and_busy_state(self):
        for focus, ready in (('remote', False), ('local', True)):
            self.bridge.focus, self.bridge.ready = focus, ready
            owner = self.bridge.remote if focus == 'remote' else self.bridge.local
            self.bridge.terminal.switch(owner, 'SSH' if focus == 'remote' else self.bridge.assistant_label)
            pane = self.bridge.terminal.display.pane(owner)
            pane.feed(b'\033[31mUNSENT DRAFT')
            pane.screen.scroll_offset = 4
            before = pane.screen.display[:]
            pending = self.bridge.pending = {'job_id': ID}
            interactive = self.bridge.interactive = {'ready': False}
            self.bridge.keyboard(b'\x1d?')
            self.assertTrue(self.bridge.help.opened)
            self.assertIs(self.bridge.terminal.display.active, self.bridge.help.owner)
            self.bridge.keyboard(b'\x1d?')
            self.bridge.help.handle(b'\x1b')
            self.assertFalse(self.bridge.help.opened)
            self.assertIs(self.bridge.terminal.display.active, owner)
            self.assertEqual(self.bridge.focus, focus)
            self.assertEqual(self.bridge.ready, ready)
            self.assertIs(self.bridge.pending, pending)
            self.assertIs(self.bridge.interactive, interactive)
            self.assertEqual(pane.screen.display, before)
            self.assertEqual(pane.screen.scroll_offset, 4)
            self.assertEqual(pane.screen.buffer[0][0].fg, 'red')
        self.write.assert_not_called()

    def test_help_restores_every_sessions_modal_and_filter(self):
        menu = self.bridge.menu
        menu.open()
        menu.query, menu.cli_filter, menu.control = 'Session', 'Claude', 'sort'
        menu.target, menu.account_rows, menu.account_index = menu.rows[0], ['work'], 0
        for mode in ('list', 'search', 'rename', 'delete', 'account'):
            menu.mode, menu.text = mode, 'Unsent 日本語?'
            menu.draw()
            before = (menu.mode, menu.text, menu.query, menu.cursor, menu.control, menu.target, menu.account_index)
            self.bridge.keyboard(b'\x1d?')
            self.assertTrue(self.bridge.help.opened, mode)
            self.assertEqual(menu.mode, mode)
            self.assertIn('Enter', [key for key, _ in self.bridge.help.entries()])
            self.bridge.help.handle(b'\x1b')
            self.assertEqual((menu.mode, menu.text, menu.query, menu.cursor, menu.control, menu.target, menu.account_index), before)
            self.assertIs(self.bridge.terminal.display.active, menu.owner)
        menu.request.assert_called_once_with('list')
        self.write.assert_not_called()

    def test_bare_question_and_paste_never_open_help(self):
        self.bridge.keyboard(b'?')
        self.write.assert_called_with(77, b'?')
        self.bridge.keyboard(b'\x1b[200~\x1d?\x1b[201~')
        self.assertFalse(self.bridge.help.opened)
        self.bridge.menu.open()
        self.bridge.menu.mode, self.bridge.menu.text = 'rename', ''
        self.bridge.menu.target = self.bridge.menu.rows[0]
        self.bridge.keyboard(b'\x1b[200~\x1d?\x1b[201~')
        self.assertEqual(self.bridge.menu.text, '?')
        self.assertFalse(self.bridge.help.opened)

    def test_help_scroll_resize_repeat_and_paste_are_isolated(self):
        self.bridge.help.open()
        owners = set(self.bridge.terminal.display.panes)
        self.bridge.help.open()
        self.assertEqual(set(self.bridge.terminal.display.panes), owners)
        self.bridge.keyboard(b'\x1b[6~')
        self.assertGreater(self.bridge.help.top, 0)
        for width in (120, 40, 15, 80):
            self.bridge.terminal.display.resize(12, width)
            self.bridge.help.draw()
            self.assertLessEqual(self.bridge.help.top, self.bridge.help.limit)
            self.assertIn('Ctrl-] ?', self.bridge.terminal.display.header())
        self.bridge.keyboard(b'\x1b[200~\x1b\x1dq\x1b[201~')
        self.assertTrue(self.bridge.help.opened)
        self.assertTrue(self.bridge.running)
        self.bridge.keyboard(b'\x1dq')
        self.assertFalse(self.bridge.running)
        self.write.assert_not_called()

    def test_disconnected_and_legacy_local_help_report_unavailable_controls(self):
        self.bridge.host, self.bridge.remote, self.bridge.ready, self.bridge.menu = '', None, False, None
        self.bridge.help.open()
        text = '\n'.join(description for _, description in self.bridge.help.entries())
        self.assertIn('Unavailable in local mode', text)
        self.assertIn('Unavailable in legacy mode', text)
        self.bridge.notice('SSH disconnected; outcome unknown. '*10)
        self.assertNotIn('outcome', self.bridge.terminal.display.header())
        self.assertIn('Ctrl-] ?: Help Menu', self.bridge.terminal.display.header())
        self.bridge.help.handle(b'\x1b')
        self.assertIn('outcome unknown', self.bridge.terminal.display.status())
        self.write.assert_not_called()

    def test_underlying_view_change_does_not_dismiss_help(self):
        self.bridge.help.open()
        self.bridge.menu.open()
        self.bridge.help.retain()
        self.assertIs(self.bridge.terminal.display.active, self.bridge.help.owner)
        self.bridge.help.handle(b'\x1b')
        self.assertIs(self.bridge.terminal.display.active, self.bridge.menu.owner)


class PtyTests(unittest.TestCase):
    def test_enter_switches_without_exit_and_return_keeps_original_draft(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.cx-test-switch-') as directory:
            root = Path(directory)
            (root/'profiles/codex/work').mkdir(parents=True)
            launcher, launches, draft = root/'launcher', root/'launches', root/'draft'
            progress, emitted = root/'progress', root/'emitted'
            rows = [dict(agent='codex', id=ID, name='Alpha', project='/p', updated=1),
                    dict(agent='codex', id=OTHER, name='Beta', project='/p', updated=2)]
            launcher.write_text('#!'+sys.executable+'\nimport sys,json,time,threading\nfrom pathlib import Path\n'
                'if sys.argv[1:3]==["sessions","menu-backend"]:\n'
                ' json.load(sys.stdin); print('+repr(json.dumps(dict(rows=rows)))+');sys.exit(0)\n'
                'identity=sys.argv[-1]\n'
                'with open('+repr(str(launches))+',"a") as f:f.write(identity+"\\n")\n'
                'print("READY "+identity,flush=True)\n'
                'def background():\n'
                ' while not Path('+repr(str(progress))+').exists():time.sleep(.01)\n'
                ' print("BACKGROUND PROGRESS",flush=True)\n'
                ' Path('+repr(str(emitted))+').touch()\n'
                'if identity=='+repr(ID)+':threading.Thread(target=background,daemon=True).start()\n'
                'line=sys.stdin.readline()\n'
                'with open('+repr(str(draft))+',"a") as f:f.write(identity+":"+line)\n')
            launcher.chmod(0o755)
            master, slave = os.openpty()
            env = dict(os.environ, CX_DATA_HOME=directory, CX_SESSION_MENU='1', CX_SESSION_CHILD='1', CX_AGENT='codex', CX_ACCOUNT='work')
            process = subprocess.Popen([sys.executable, str(ROOT/'bin/cx-session-supervisor.py'),
                str(launcher), directory, 'resume', ID], stdin=slave, stdout=slave, stderr=slave, env=env)
            os.close(slave)
            buffered = b''
            def until(needle):
                nonlocal buffered
                deadline = time.monotonic()+10
                while needle not in buffered and time.monotonic()<deadline:
                    if select.select([master], [], [], .1)[0]:
                        try: buffered += os.read(master, 65536)
                        except OSError: break
                self.assertIn(needle, buffered)
                buffered = buffered.split(needle, 1)[1]
            try:
                until(('READY '+ID).encode())
                os.write(master, b'unsent draft\x1ds')
                until(b'Alpha')
                os.write(master, b'\x1b[B\r')
                until(('READY '+OTHER).encode())
                self.assertFalse(draft.exists(), 'switching must not submit or exit the old draft')
                progress.touch()
                deadline = time.monotonic()+5
                while not emitted.exists() and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertTrue(emitted.exists())
                os.write(master, b'\x1ds')
                until(b'Loading...')
                until(b'Internal threads hidden')
                os.write(master, b'\x1b[A\r')
                until(b'unsent draft')
                until(b'BACKGROUND PROGRESS')
                os.write(master, b'\r')
                until(b'Assistant exited.')
                self.assertEqual(draft.read_text(), ID+':unsent draft\n')
                self.assertEqual(launches.read_text().splitlines(), [ID, OTHER])
                os.write(master, b'\x1dq')
                process.wait(timeout=10)
            finally:
                if process.poll() is None:
                    process.terminate(); process.wait(timeout=10)
                os.close(master)

    def test_local_saved_menu_keystrokes_do_not_enter_native_draft(self):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix='.cx-test-menu-') as directory:
            root = Path(directory)
            fake = root/'launcher'
            log = root/'input'
            fake.write_text('#!'+sys.executable+'\nimport sys,json,os\n'
                            'if sys.argv[1:3]==["sessions","menu-backend"]:\n'
                            ' req=json.load(sys.stdin); print(json.dumps({"rows":[{"agent":"codex","id":"'+ID+'","name":"PTY Session","project":"/p","updated":1}]}));sys.exit(0)\n'
                            'print("NATIVE READY",flush=True)\n'
                            'line=sys.stdin.readline()\n'
                            'open('+repr(str(log))+',"w").write(line)\n')
            fake.chmod(0o755)
            master, slave = os.openpty()
            env = dict(os.environ, CX_DATA_HOME=directory, CX_SESSION_MENU='1', CX_SESSION_CHILD='1', CX_AGENT='codex', CX_ACCOUNT='work')
            process = subprocess.Popen([sys.executable, str(ROOT/'bin/cx-session-supervisor.py'), str(fake), directory], stdin=slave, stdout=slave, stderr=slave, env=env)
            os.close(slave)
            def until(needle):
                output = b''; deadline = time.monotonic()+10
                while needle not in output and time.monotonic()<deadline:
                    if select.select([master], [], [], .1)[0]:
                        try: output += os.read(master, 65536)
                        except OSError: break
                self.assertIn(needle, output)
            try:
                until(b'NATIVE READY')
                os.write(master, b'NATIVE-DRAFT-XYZ\x1d?')
                until(b'Open Help Menu.')
                os.write(master, b'\x1b')
                until(b'NATIVE-DRAFT-XYZ')
                os.write(master, b'\x1ds')
                until(b'PTY Session')
                os.write(master, b'\x1b[Bq\r')
                process.wait(timeout=10)
                self.assertEqual(log.read_text(), 'NATIVE-DRAFT-XYZ\n')
                self.assertEqual(process.returncode, 0)
            finally:
                if process.poll() is None:
                    process.kill();process.wait()
                os.close(master)


class WorkflowMenuTests(unittest.TestCase):
    setUp = MenuTests.setUp

    def test_claude_agent_details_show_native_identity_and_parent_without_history_controls(self):
        self.bridge.terminal.display.resize(40, 160)
        self.menu.mode = 'workflow'
        child = dict(agent='claude', id=None, kind='claude-subagent', nativeId='ad89cc3343a1a13f5', parentSession=ID, parentToolUseId='toolu_agent', role='implementer', status='interrupted', actionId=OTHER)
        self.menu.target = dict(kind='workflow', agent='claude', id=OTHER, name='Task', status='needs-recovery', sessions=[child])
        self.menu.draw()
        text = '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display)
        self.assertIn('implementer · interrupted · Claude agent '+child['nativeId'], text)
        self.assertIn('Parent session: '+ID, text)
        self.assertIn('Parent tool use: toolu_agent', text)
        self.assertNotIn('native ID unavailable', text)
        self.menu.request.reset_mock()
        for packet in (b'a', b'd', b'u'):
            self.menu.handle(packet)
            self.assertEqual(self.menu.mode, 'workflow')
        self.menu.request.assert_not_called()

    def test_workflow_details_show_bounded_recovery_facts(self):
        self.bridge.terminal.display.resize(40, 160)
        self.menu.mode = 'workflow'
        self.menu.target = dict(kind='workflow', agent='codex', id=OTHER, name='Task', status='ready', recovery='Native worker outcome abandoned by owner (child-started, batch); Git lock: index.lock')
        self.menu.target['checkFailures'] = ['Failed lint @ 1234567890 (1)', '  bad indent']
        self.menu.draw()
        text = '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display)
        self.assertIn('Failed lint @ 1234567890 (1)', text)
        self.assertIn('bad indent', text)
        self.assertIn('Recovery: Native worker outcome abandoned by owner (child-started, batch); Git lock: index.lock', text)
        self.menu.target = dict(kind='workflow', agent='codex', id=OTHER, name='Task', status='ready')
        self.menu.draw()
        self.assertNotIn('Recovery:', '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display))

    def test_claude_observed_response_is_not_rendered_as_completed_turn(self):
        self.bridge.terminal.display.resize(40, 160)
        self.menu.mode = 'workflow'
        self.menu.target = dict(kind='workflow', agent='claude', id=OTHER, name='Task', status='completed', delivery='response-observed', parent_delivery=dict(platform='claude', sessionId=ID, pending=0, submittedPrompt=ID, responseObservedPrompt=OTHER))
        self.menu.draw()
        text = '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display)
        self.assertIn('Response observed (not final idle): '+OTHER, text)
        self.assertIn('Submitted native prompt: '+ID, text)
        self.assertIn('Parent target: '+ID, text)
        self.assertNotIn('Received native turn:', text)

    def revision_row(self):
        self.menu.request.reset_mock()
        self.env_context = patch.dict(os.environ, CX_WORKFLOW_CONTEXT='a'*64)
        self.env_context.start();self.addCleanup(self.env_context.stop)
        self.menu.target = dict(kind='workflow', agent='codex', id=OTHER, workflow_context='a'*64, status='paused', name='Task')
        self.menu.mode = 'workflow'
        return self.menu.target.copy()

    def revision_response(self):
        return dict(ok=True, candidate='{"objective":"Reviewed"}', binding=dict(container='e'*64), preview=dict(id=OTHER, revision=1, boot=ID, currentDigest='b'*64, candidateDigest='c'*64, selected=dict(platform='codex', account='work', authMode='subscription'), changes=[dict(field='objective', before='Original', after='Full reviewed text '+('x'*1600))]))

    def deliver_revision(self, response):
        self.menu.workflow_refreshed = time.monotonic()
        self.menu.worker = Mock(returncode=0)
        self.menu.worker.poll.return_value = 0
        self.menu.operation = 'revision-preview'
        self.menu.buffer = json.dumps(response).encode()
        self.menu.started = time.monotonic()
        with patch('cx_sessions.os.read', return_value=b''):
            self.menu.poll()

    def test_file_preview_is_not_authorization_and_every_page_precedes_explicit_confirm(self):
        pinned = self.revision_row()
        self.menu.handle(b'r')
        self.assertEqual(self.menu.mode, 'revision-file')
        self.menu.text = '/host/修正 file.json'
        self.menu.handle(b'\r')
        self.menu.request.assert_called_with('revision-preview', id=OTHER, context='a'*64, path=self.menu.text)
        self.deliver_revision(self.revision_response())
        self.assertEqual(self.menu.mode, 'revision-review')
        self.menu.handle(b'a')
        self.assertEqual(self.menu.mode, 'revision-review')  # Unseen pages cannot authorize.
        count = len(self.menu.revision_pages())
        for _ in range(count):
            self.menu.handle(b'n')
        self.assertEqual(len(self.menu.revision['viewed']), count)
        self.menu.target = dict(pinned, id=ID, workflow_context='d'*64)
        self.menu.handle(b'a')
        self.assertEqual(self.menu.mode, 'revision-confirm')
        self.menu.request.assert_called_once()  # Confirmation page still has no write.
        self.menu.handle(b'y')
        self.assertEqual(self.menu.request.call_args.args, ('revision-apply',))
        self.assertEqual(self.menu.request.call_args.kwargs['id'], OTHER)
        self.assertEqual(self.menu.request.call_args.kwargs['context'], 'a'*64)
        self.assertTrue(self.menu.request.call_args.kwargs['authorize'])
        self.assertEqual(self.menu.request.call_args.kwargs['candidate'], self.revision_response()['candidate'])
        self.assertIsNone(self.menu.revision)

    def test_cancel_late_preview_and_terminal_resize_never_reuse_authorization(self):
        self.revision_row();self.menu.handle(b'r');self.menu.text = '/host/file';self.menu.handle(b'\r')
        self.menu.handle(b'\x1b')
        self.deliver_revision(self.revision_response())
        self.assertEqual(self.menu.mode, 'workflow')
        self.assertIsNone(self.menu.revision)
        self.assertEqual(self.menu.request.call_count, 1)
        self.menu.handle(b'r');self.menu.text = '/host/file';self.menu.handle(b'\r')
        self.deliver_revision(self.revision_response())
        for _ in self.menu.revision_pages():
            self.menu.handle(b'n')
        self.menu.handle(b'a');self.assertEqual(self.menu.mode, 'revision-confirm')
        self.bridge.terminal.display.columns = 41
        self.menu.handle(b'y')
        self.assertEqual(self.menu.mode, 'revision-review')
        self.assertEqual(self.menu.request.call_count, 2)

    def test_revision_lost_reply_discards_snapshot_without_automatic_request(self):
        self.revision_row();self.menu.revision = dict(candidate='old authorized bytes');self.menu.mode = 'workflow'
        self.menu.revision_pending_target = OTHER
        self.menu.operation = 'revision-apply';self.menu.worker = Mock(returncode=1);self.menu.worker.poll.return_value = 0
        self.menu.buffer = b'';self.menu.started = time.monotonic();self.menu.workflow_refreshed = time.monotonic()
        with patch('cx_sessions.os.read', return_value=b''):
            self.menu.poll()
        self.assertIsNone(self.menu.revision)
        self.assertIn('outcome unknown', self.menu.message)
        self.assertIn(OTHER, self.menu.message)
        self.menu.request.assert_not_called()

    def test_pending_apply_navigation_keeps_original_success_and_unknown_attribution(self):
        self.revision_row()
        for response, code in [(dict(ok=True, id=OTHER, revision=2), 0), (dict(error='Lost response'), 1)]:
            self.menu.revision_pending_target = OTHER
            self.menu.operation = 'revision-apply';self.menu.worker = Mock(returncode=code);self.menu.worker.poll.return_value = None
            self.menu.handle(b'\r')  # Details back to list while apply is in flight.
            self.menu.rows = [dict(kind='workflow', agent='codex', id=ID, name='Other task', workflow_context='a'*64, status='paused')]
            self.menu.cursor = 0;self.menu.activate_selected()
            self.assertEqual(self.menu.target['id'], ID)
            self.menu.worker.poll.return_value = code;self.menu.buffer = json.dumps(response).encode();self.menu.started = time.monotonic();self.menu.workflow_refreshed = time.monotonic()
            with patch('cx_sessions.os.read', return_value=b''):
                self.menu.poll()
            self.assertEqual(self.menu.target['id'], ID)
            self.assertIn(OTHER, self.menu.message)
            self.assertIn('revised to 2' if code == 0 else 'outcome unknown', self.menu.message)
        self.menu.request.assert_not_called()

    def test_unpaused_or_other_context_revision_and_pasted_authorization_refuse(self):
        self.revision_row();self.menu.target['status'] = 'waiting';self.menu.handle(b'r')
        self.assertEqual(self.menu.mode, 'workflow')
        self.menu.target['status'] = 'paused';self.menu.target['workflow_context'] = 'b'*64;self.menu.handle(b'r')
        self.assertEqual(self.menu.mode, 'workflow')
        self.menu.target['workflow_context'] = 'a'*64;self.menu.handle(b'r')
        self.menu.handle(b'\x1b[200~')
        for char in '/host/計画 file.json'.encode():
            self.menu.handle(bytes([char]))
        self.menu.handle(b'\r');self.menu.handle(b'y');self.menu.handle(b'\x1b[201~')
        self.assertEqual(self.menu.mode, 'revision-file')
        self.assertTrue(self.menu.text.startswith('/host/計画 file.json'))
        self.menu.request.assert_not_called()

    def test_a_queue_is_one_row_and_ended_work_leaves(self):
        menu, batch, now = self.menu, 'a'*8+'-1111-4111-8111-111111111111', time.time()
        name = lambda number: f'{number:08}-2222-4222-8222-222222222222'
        issue = lambda number, status, **more: dict(dict(id=name(number), platform='codex', title=f'#{number} Task', status=status, batchId=batch, context='c', updated=now,
                                                         sessions=[dict(agent='codex', id=name(number+50), role='coordinator')]), **more)
        menu.workflows = [issue(35, 'ready', action='a'), issue(38, 'waiting'), issue(39, 'ready'), issue(37, 'completed', unread=True), issue(36, 'completed'),
                          issue(34, 'cancelled', unread=True, updated=now-90000), issue(9, 'completed', batchId=None, title='Single', unread=True)]
        menu.replace([])
        names = lambda: [menu.display_name(row) for row in menu.rows]
        # A read notice, or one that is a day old, does not keep an ended workflow here.
        self.assertEqual(names(), ['Queue aaaaaaaa · #35 Task in progress · 2 waiting · 1 ended', '[CX-WORKFLOW] Single'])
        self.assertTrue(menu.rows[0]['unread'])
        menu.cursor = 0
        menu.request.reset_mock()
        for key in (b'a', b'r', b'd'):
            menu.handle(key)
            self.assertIn('This is a whole queue', menu.message)
        menu.request.assert_not_called()
        menu.handle(b'\r')  # Enter opens it, like Space.
        self.assertEqual(names()[1:5], [f'[CX-WORKFLOW] [Batch aaaaaaaa] #{number} Task' for number in (35, 37, 38, 39)])
        self.assertEqual([row.get('depth') for row in menu.rows[1:5]], [1]*4)
        menu.cursor = 1
        menu.handle(b' ')
        self.assertEqual((menu.rows[2]['role'], menu.rows[2]['depth']), ('coordinator', 2))
        menu.handle(b'-')
        menu.cursor = 0
        menu.handle(b'-')
        self.assertEqual(len(menu.rows), 2)
        menu.workflows[1]['status'] = 'needs-recovery'
        menu.replace([])
        self.assertIn('#38 Task needs a look · #35 Task in progress', names()[0])
        # Only the step says that an issue works, and a paused one does not.
        menu.workflows[0].update(action=None, status='paused')
        menu.workflows[2]['action'] = 'b'
        menu.replace([])
        self.assertIn('#38 Task needs a look · #39 Task in progress · 1 paused · 1 ended', names()[0])
        menu.status_filter = 'All'
        menu.replace([])
        self.assertIn('3 ended', names()[0])
        menu.status_filter, menu.query = 'Active', '#36'  # Who searches finds it.
        menu.replace([])
        self.assertTrue(any('#36 Task' in name for name in names()))

    def test_the_menu_remembers_its_filters(self):
        menu = self.menu
        self.assertEqual((menu.status_filter, menu.sort, menu.dense), ('Active', 'Name', True))
        menu.control = 'sort'
        menu.handle(b'\x1b[C')
        menu.control = 'status'
        menu.handle(b'\x1b[C')
        menu.handle(b'\x0f')
        again = type(menu)(self.bridge)
        self.assertEqual((again.status_filter, again.sort, again.dense, again.workflows_filter), ('Archived', 'Updated', False, 'All'))
        file = menu.data_home / 'menu.json'
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        # CX showed the archived ones itself, because there are no others. That is no choice.
        again.status_filter, again.automatic, again.control = 'Archived', True, 'sort'
        again.change_option(1)
        self.assertEqual(type(menu)(self.bridge).status_filter, 'Active')
        again.control = 'status'
        again.change_option(1)
        self.assertEqual(type(menu)(self.bridge).status_filter, 'All')
        for text in ('{"sort": "odd", "status_filter": ["x"], "dense": "yes", "cli_filter": "Codex"}', 'no json', '[]'):
            file.write_text(text)
            again = type(menu)(self.bridge)
            self.assertEqual((again.status_filter, again.sort, again.dense), ('Active', 'Name', True))

    def test_workflows_filter_and_display_names(self):
        menu = self.menu
        root = Path(self.temp.name)/'history/claude/cx-workflow-owned'
        root.mkdir(parents=True, mode=0o700)
        (root/(OTHER+'.json')).write_text('{}')
        menu.workflows = [dict(id=OTHER, platform='codex', title='Issue', status='running',
                               sessions=[dict(agent='codex', id=ID, role='worker')])]
        menu.expanded_workflows.add(OTHER)
        owned = dict(menu.rows[1], id=OTHER, name='[CX-WORKFLOW] Orphan')
        menu.replace([*menu.rows, owned])
        display = self.bridge.terminal.display
        display.resize(30, 120)

        def screen():
            menu.draw()
            return '\n'.join(display.pane(menu.owner).screen.display)

        text = screen()
        self.assertIn('Workflows: All', text)
        self.assertIn('[CX-WORKFLOW] Issue', text)
        self.assertIn('[CX-WORKFLOW] 計画', text)
        self.assertIn('[CX-WORKFLOW] Orphan', text)
        self.assertEqual(text.count('[CX-WORKFLOW]'), 3)
        self.assertEqual(len(menu.rows), 4)
        for _ in range(4):
            menu.handle(b'\t')
        self.assertEqual(menu.control, 'workflows')
        menu.handle(b'\x1b[C')
        self.assertEqual([row['name'] for row in menu.rows], ['Duplicate'])
        menu.handle(b'\x1b[C')
        self.assertEqual(len(menu.rows), 3)
        for width in (15, 30, 60, 80):
            display.resize(30, width)
            self.assertIn('Only', screen().splitlines()[3])
        menu.query = '[cx-workflow] 計画'
        menu.cli_filter = 'Claude'
        menu.apply_filters()
        self.assertEqual(menu.rows, [])
        menu.cli_filter = 'Codex'
        menu.apply_filters()
        self.assertEqual([row['name'] for row in menu.rows], ['Issue', '計画'])
        menu.status_filter = 'Archived'
        menu.apply_filters()
        self.assertEqual(menu.rows, [])
        menu.status_filter = 'Active'
        menu.query = '[cx-workflow]'
        menu.change_option(1)
        self.assertEqual(menu.workflows_filter, 'All')
        self.assertEqual(len(menu.rows), 2)
        menu.change_option(1)
        self.assertEqual(menu.rows, [])

    def test_pending_start_keeps_unknown_conversation_in_list_for_retry(self):
        menu = self.menu
        menu.select_account = Mock()
        for index, row in enumerate(menu.rows):
            root = Path(self.temp.name)/'history'/row['agent']/'cx-workflow-owned'
            root.mkdir(parents=True, mode=0o700)
            marker = root/(OTHER+'.starting')
            marker.touch()
            menu.cursor = index
            menu.message = ''
            menu.activate_selected()
            self.assertEqual(menu.mode, 'list')
            self.assertIn('A workflow is starting. Try again', menu.message)
            menu.select_account.assert_not_called()
            marker.unlink()
            menu.activate_selected()
            menu.select_account.assert_called_once_with(row)
            menu.select_account.reset_mock()

    def test_uncertain_ownership_blocks_resume_without_labelling_ordinary_sessions(self):
        menu = self.menu
        root = Path(self.temp.name)/'history/claude/cx-workflow-owned'
        root.mkdir(parents=True, mode=0o700)
        (root/(OTHER+'.json')).write_text('{}')
        ordinary = menu.rows[1]
        owned = dict(ordinary, id=OTHER, name='Worker')
        menu.replace([ordinary, owned])

        for marker in ('claim.starting', '.mutation'):
            with self.subTest(marker=marker):
                (root/marker).touch()
                # The action must see a claim that appeared after the last filter pass.
                menu.message = ''
                menu.choose(ordinary, 'default')
                self.assertIn('Try again', menu.message)
                self.assertIsNone(menu.queued)
                menu.workflows_filter = 'Hide'
                menu.apply_filters()
                self.assertEqual(menu.rows, [ordinary])
                self.assertEqual(menu.display_name(ordinary), 'Duplicate')
                menu.workflows_filter = 'Only'
                menu.apply_filters()
                self.assertEqual(menu.rows, [owned])
                self.assertEqual(menu.display_name(owned), '[CX-WORKFLOW] Worker')
                (root/marker).unlink()

        with patch.object(Path, 'iterdir', side_effect=OSError):
            menu.apply_filters()
            self.assertEqual(menu.rows, [])
            menu.message = ''
            menu.choose(ordinary, 'default')
            self.assertIn('Try again', menu.message)

    def test_deletion_on_a_workflow_header_preserves_context_and_confirms_ending(self):
        menu = self.menu
        menu.workflows = [dict(id=OTHER, platform='codex', title='Issue', context='a'*64, status='running', sessions=[])]
        menu.replace([])
        menu.handle(b'd')
        menu.request.assert_called_with('plan', agent='codex', id=OTHER, context='a'*64, workflow=True)
        menu.request.reset_mock()
        menu.deletion = dict(workflows=[OTHER], labels={OTHER:'Issue #12 (abcdef01) (open)'}, conversations=[],
                             running=[dict(id=OTHER, live=True)], warnings=[], unsaved=[])
        menu.discard_index = -1
        display = self.bridge.terminal.display
        display.resize(30, 120)
        menu.draw()
        shown = '\n'.join(display.pane(menu.owner).screen.display)
        self.assertIn('stay ended', shown)
        menu.request.assert_not_called()
        menu.handle(b'y')
        menu.request.assert_called_with('remove', plan=menu.deletion, agent='codex', id=OTHER, context='a'*64, workflow=True)

    def test_workflow_dialog_labels_preserve_native_rename_and_ids(self):
        menu = self.menu
        menu.workflows = [dict(id=OTHER, platform='codex', title='Issue', status='completed',
                               sessions=[dict(agent='codex', id=ID)])]
        menu.expanded_workflows.add(OTHER)
        menu.status_filter = 'All'  # It has ended.
        menu.replace(menu.rows[:1])
        menu.cursor = 1
        menu.request.reset_mock()
        display = self.bridge.terminal.display
        display.resize(30, 120)
        for key in (b'd', b'r'):
            menu.handle(key)
            self.assertIn('[CX-WORKFLOW] 計画', '\n'.join(display.pane(menu.owner).screen.display))
            if key == b'd':
                menu.handle(b'\x1b')
                menu.request.assert_called_once_with('plan', agent='codex', id=ID)
                menu.request.reset_mock()
        self.assertEqual(menu.text, '計画')
        menu.handle(b'\r')
        menu.request.assert_called_once_with('rename', agent='codex', id=ID, value='計画')

    def test_batch_coordinators_share_dispatcher_without_parent_delivery(self):
        menu = self.menu
        batch = '33333333-3333-4333-8333-333333333333'
        menu.workflows = [dict(id=wid, platform='codex', startingSession=ID, batchId=batch,
                               title='Issue '+str(n), status='ready',
                               sessions=[dict(agent='codex', id=wid, role='coordinator')])
                          for n, wid in enumerate([OTHER, '44444444-4444-4444-8444-444444444444'])]
        menu.replace(menu.rows)
        main = next(index for index, row in enumerate(menu.rows) if row['agent'] == 'codex' and row['id'] == ID)
        below = lambda: [(row.get('depth', 0), row.get('kind') or row.get('role')) for index, row in enumerate(menu.rows) if index == main or row.get('depth')]
        self.assertEqual(below(), [(0, None)])
        # The conversation opens its queue, the queue its issues, and each issue its sessions.
        menu.cursor = main
        menu.handle(b'+')
        self.assertEqual(below(), [(0, None), (1, 'queue')])
        menu.cursor = main+1
        menu.handle(b'\r')
        self.assertEqual(below(), [(0, None), (1, 'queue'), (2, 'workflow'), (2, 'workflow')])
        menu.cursor = main+2
        menu.handle(b' ')
        self.assertEqual(below(), [(0, None), (1, 'queue'), (2, 'workflow'), (3, 'coordinator'), (2, 'workflow')])
        menu.cursor = main
        menu.handle(b'-')
        self.assertEqual((below(), menu.cursor), ([(0, None)], main))
        menu.query = batch
        menu.apply_filters()
        self.assertEqual([row['id'] for row in menu.rows], [ID, batch, *(w['id'] for w in menu.workflows for _ in range(2))])
        for row in menu.rows[2:]:
            self.assertIn('[Batch 33333333]', row['name'])
            self.assertIsNone(row.get('details', row)['parent_delivery'])

    def test_workflow_tree_owner_search_archive_and_read_only_tail(self):
        menu = self.menu
        worker = '33333333-3333-4333-8333-333333333333'
        context = 'a'*64
        root = Path(self.temp.name)/'workflows'
        root.mkdir(mode=0o700)
        root = root/context
        root.mkdir(mode=0o700)
        workflow = dict(id=OTHER, context=context, action=OTHER, platform='codex', startingSession=ID,
                        title='Task', status='ready', phase='implement', sessions=[
                            dict(agent='codex', id=OTHER, role='coordinator'),
                            dict(agent='codex', id=worker, role='implementer', status='running')])
        menu.workflows = [workflow]
        menu.workflows_filter = 'Only'
        menu.replace([*menu.rows, dict(menu.rows[0], id=worker, name='needle')])
        self.assertEqual([row['id'] for row in menu.rows], [ID])
        for key, count in [(b'+', 3), (b'-', 1), (b' ', 3), (b' ', 1)]:
            menu.handle(key)
            self.assertEqual(len(menu.rows), count)
        menu.query = 'needle'
        menu.apply_filters()
        self.assertEqual([row.get('depth', 0) for row in menu.rows], [0, 1, 2])
        display = self.bridge.terminal.display
        display.resize(30, 23)
        menu.cursor = 2
        menu.draw()
        self.assertIn(' ›     [CX-', '\n'.join(display.pane(menu.owner).screen.display))
        path = root/(OTHER+'.tail')
        path.write_text(json.dumps(dict(action=OTHER, participant=worker, text='progress')))
        path.chmod(0o600)
        menu.request.reset_mock()
        menu.handle(b'\r')
        self.assertEqual(menu.mode, 'tail')
        self.assertIn('progress', '\n'.join(display.pane(menu.owner).screen.display))
        menu.handle(b'd')
        menu.handle(b'q')
        menu.request.assert_not_called()
        workflow['archived'] = True
        menu.apply_filters()
        self.assertFalse(menu.rows)
        menu.status_filter = 'Archived'
        menu.apply_filters()
        self.assertEqual([r.get('depth', 0) for r in menu.rows], [0, 1, 2])
        self.assertTrue(all(r.get('archived') for r in menu.rows))

    def test_group_enter_and_owned_child_never_resume(self):
        self.menu.workflows = [dict(id=OTHER, platform='codex', title='Issue', status='waiting', sessions=[dict(agent='codex', id=ID, role='coordinator', status='waiting')])]
        self.menu.replace(self.menu.rows)
        self.menu.cursor = next(i for i, row in enumerate(self.menu.rows) if row.get('kind') == 'workflow')
        self.menu.choose = Mock()
        self.menu.select_account = Mock()
        self.menu.activate_selected()
        self.menu.draw()
        self.assertIn('[CX-WORKFLOW] Issue', '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display))
        self.assertEqual(self.menu.mode, 'workflow')
        self.menu.select_account.assert_not_called()
        self.menu.handle(b'\r')
        self.menu.handle(b' ')
        self.menu.cursor = next(i for i, row in enumerate(self.menu.rows) if row.get('workflow'))
        self.menu.activate_selected()
        self.assertEqual(self.menu.mode, 'workflow')
        self.menu.select_account.assert_not_called()
        self.menu.choose.assert_not_called()

    def test_cross_workspace_membership_and_controls_resolve_owning_registry(self):
        context_a, context_b = 'a'*64, 'b'*64
        parent = Path(self.temp.name)/'workflows'
        parent.mkdir(mode=0o700)
        registry_a, registry_b = parent/context_a, parent/context_b
        registry_a.mkdir(mode=0o700);registry_b.mkdir(mode=0o700)
        file = registry_a/(OTHER+'.json')
        file.write_text(json.dumps(dict(schema=1,id=OTHER,context=context_a,platform='codex',title='Project A task',status='waiting',updated=1,sessions=[dict(agent='codex',id=ID,role='implementer',status='completed')])))
        file.chmod(0o600)
        with patch.dict(os.environ,CX_WORKFLOW_PROJECTION_DIR=str(registry_b),CX_WORKFLOW_CONTEXT=context_b):
            self.menu.poll()
            self.assertEqual(len(self.menu.workflows),1)
            self.assertFalse(any(row['id']==ID and row['agent']=='codex' for row in self.menu.rows))
            group = next(row for row in self.menu.rows if row.get('kind')=='workflow')
            self.assertEqual(group['workflow_context'],context_a)
            with patch('cx_sessions.subprocess.Popen') as process, patch('cx_sessions.os.set_blocking'):
                SessionMenu.request(self.menu,'workflow-pause',id=OTHER,context=group['workflow_context'])
                command = process.call_args.args[0]
                self.assertIn(str(registry_a),command)
                self.assertNotIn(str(registry_b),command)

    def test_repeated_projection_refresh_before_native_list_does_not_duplicate_groups(self):
        self.menu.workflows = [dict(id=OTHER, platform='codex', title='Task', status='waiting', sessions=[])]
        self.menu.all_rows = None
        for _ in range(4):
            self.menu.apply_filters()
            self.assertEqual(sum(row.get('kind')=='workflow' for row in self.menu.rows),1)

    def test_workflow_only_startup_stays_in_sessions(self):
        self.bridge.local = None
        self.bridge.start_local = Mock()
        self.menu.workflows = [dict(id=OTHER, platform='codex', title='Recoverable task', status='needs-recovery', sessions=[])]
        self.menu.workflow_refreshed = time.monotonic()
        self.menu.start_if_empty = True
        self.menu.worker = Mock(returncode=0)
        self.menu.worker.poll.return_value = 0
        self.menu.buffer = json.dumps(dict(rows=[])).encode()
        self.menu.started = time.monotonic()
        self.menu.operation = 'list'
        with patch('cx_sessions.os.read', return_value=b''):
            self.menu.poll()
        self.assertTrue(self.menu.opened)
        self.assertEqual(self.menu.rows[0]['kind'], 'workflow')
        self.bridge.start_local.assert_not_called()

    def test_owned_native_without_projection_refuses_selection_and_history(self):
        root = Path(self.temp.name)/'history/codex/cx-workflow-owned'
        root.mkdir(parents=True, mode=0o700)
        (root/(ID+'.json')).write_text('{}')
        self.menu.select_account = Mock()
        self.menu.activate_selected()
        self.menu.draw()
        self.assertIn('[CX-WORKFLOW] 計画', '\n'.join(self.bridge.terminal.display.pane(self.menu.owner).screen.display))
        self.assertEqual(self.menu.mode, 'workflow')
        self.menu.select_account.assert_not_called()


if __name__ == '__main__':
    unittest.main()
