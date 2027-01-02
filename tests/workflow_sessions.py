"""Offline workflow grouping, identity, privacy and detached-launch contract."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import shutil
import socket
import socketserver
import subprocess
import threading
import itertools
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop('INVOCATION_ID', None)  # Set under systemd, also on GitHub. Long work then gets a group of its own.
sys.path.insert(0, str(ROOT/'bin'))
from cx_workflows import grouped, open_question, read_projections, native_owned, read_all_projections, elapsed_seconds, workflow_summary
spec = importlib.util.spec_from_file_location('host', ROOT/'bin/cx-workflow-host.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
A = '11111111-1111-4111-8111-111111111111'
B = '22222222-2222-4222-8222-222222222222'
C = '33333333-3333-4333-8333-333333333333'


def ssh_mounts(registry):
    ssh = Path(registry).parent/('ssh-'+'a'*32)
    ssh.mkdir(mode=0o700)
    for name in ('bridge', 'files'):
        (ssh/name).mkdir(mode=0o500)
    return ssh


class WorkflowTests(unittest.TestCase):
    def test_workflow_views(self):
        import pty
        import select
        import termios
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)/'env'
            project = Path(tmp)/'project'
            project.mkdir()
            env = dict(os.environ, CX_ENV_HOME=str(home), CX_ENV_STORE='first', HOME=tmp)
            cmd = [str(ROOT/'bin/cx'), 'workflows']

            def run(*args):
                return subprocess.check_output(cmd + list(args), cwd=project, env=env,
                                               text=True, timeout=5, stdin=subprocess.DEVNULL)

            self.assertEqual(json.loads(run('list', '--json')), [])
            self.assertFalse(home.exists())
            for store, identity in [('first', A), ('first', B), ('second', C)]:
                path = home/('named+'+store)/'workflows'/identity
                path.mkdir(parents=True)
                state = dict(id=identity, brief=dict(task='job-'+identity[:8]),
                             authorizedAt='2026-01-01T00:00:00Z', updated='2026-01-01T01:02:03Z',
                             status='completed', currentHead='abc', github=dict(pr=23),
                             checks=[dict(name='tests', head='abc', code=0), dict(name='diff', head='abc', code=0)])
                state['brief']['checks'] = [dict(name='tests'), dict(name='diff')]
                if identity == A:
                    state.update(issueReport=dict(outcome='completed', rounds=2, pr=23, mergeSha='a'*40,
                                                  checks=dict(passed=1), failures=[], decisionsNeeded=[]))
                if identity == C:
                    state.update(updated='2026-02-01T00:00:00Z')
                if identity == B:
                    state['checks'][0]['code'] = 1
                    state.update(status='ready', active=dict(id=C, phase='implement', head='abc'),
                                 measurements=dict(reviewer=dict(input=15, output=8, cached=None, wallMs=303)),
                                 sessions=[dict(actionId=C, id=A, role='implementer', status='running')])
                    output = dict(action=C, participant=A, text='stale\n'+'line\n'*25+'\x1b[2Jprogress password=hunter2 ghp_0123456789')
                    (path/'output.json').write_text(json.dumps(output))
                (path/'state.json').write_text(json.dumps(state))
            before = {p: p.stat().st_mtime_ns for p in home.rglob('*')}
            rows = json.loads(run('list', str(project), '--json'))
            self.assertEqual([r['id'] for r in rows], [B, A])
            self.assertEqual(rows[0]['workerId'], A)
            self.assertEqual(rows[0]['measurements']['reviewer'], dict(input=15, output=8, cached=None, wallMs=303))
            self.assertEqual(rows[1]['elapsedSeconds'], 3723)
            self.assertEqual(rows[1]['issueReport']['mergeSha'], 'a'*40)
            self.assertEqual([r['id'] for r in json.loads(run('list', '--all', '--json'))], [B, C, A])
            self.assertEqual(rows[0]['lastCheck'], 'fail:tests')
            self.assertIn('fail:tests', run('list'))
            self.assertIn('fail:tests', run('watch'))
            self.assertRegex(run('list'), r'pass\s+#23')
            self.assertNotIn('job-'+A[:8], run('watch'))
            self.assertIn('completed', run('watch', A))
            text = run('watch', B[:8], str(project))
            self.assertIn('reviewer input=15 output=8 cached=unknown wallMs=303', text)
            self.assertEqual(text.count('implementer'), 1)
            self.assertIn('progress password=[REDACTED] [REDACTED]', text)
            self.assertNotRegex(text, 'stale|hunter2|ghp_|\x1b')
            self.assertEqual(before, {p: p.stat().st_mtime_ns for p in home.rglob('*')})
            (home/'named+first'/'workflows'/B/'output.json').write_text(
                json.dumps(dict(action=C, participant=C, text='dispatcher')))
            self.assertIn('No current output', run('watch', B))
            review = home/'named+first'/'workflows'/B/'state.json'
            state = json.loads(review.read_text())
            state.update(active=dict(id=C, phase='review'), coordinator=C, sessions=[])
            review.write_text(json.dumps(state))
            self.assertIn('coordinator/', run('list'))
            self.assertIn('dispatcher', run('watch', B))
            master, slave = pty.openpty()
            try:
                attrs = termios.tcgetattr(slave)
                termios.tcsetwinsize(slave, (12, 90))
                with subprocess.Popen(cmd+['watch'], cwd=project, env=env, stdin=slave, stdout=slave) as proc:
                    try:
                        self.assertTrue(select.select([master], [], [], 5)[0])
                        data = os.read(master, 4096)
                        if b'q quit' not in data:
                            self.assertTrue(select.select([master], [], [], 5)[0])
                            data += os.read(master, 4096)
                        self.assertIn(b'q quit', data)
                        termios.tcsetwinsize(slave, (8, 40))
                        os.write(master, b'q')
                        self.assertEqual(proc.wait(timeout=5), 0)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                self.assertEqual(termios.tcgetattr(slave), attrs)
            finally:
                os.close(master)
                os.close(slave)

    def test_shared_service_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp)/'shared'
            prefix = shared/'envs/tools'
            (prefix/'conda-meta').mkdir(parents=True)
            script = (ROOT/'container/cx-entrypoint').read_text().replace(
                'exec /usr/bin/tini -- /usr/local/bin/cx-agent', 'exec env #')
            for mode in ['--cx-session', '--cx-workflow-service']:
                output = subprocess.check_output(['bash', '-c', script, 'entry', mode], text=True,
                    env=dict(PATH='/usr/bin', CX_ENV_NAME='@shared/tools',
                             MAMBA_ROOT_PREFIX=tmp, CX_ENV_SHARED_HOME=str(shared)))
                self.assertIn(f'PATH={prefix}/bin:/usr/bin', output.splitlines())
                self.assertIn(f'CONDA_ENVS_PATH={shared}/envs:{tmp}/envs', output.splitlines())

    def test_assistant_shell_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = ROOT/'container/cx-env-profile.sh'
            entry = (ROOT/'container/cx-entrypoint').read_text().replace('/etc/profile.d/cx-env.sh', str(profile))
            entry = entry.replace('exec /usr/bin/tini -- /usr/local/bin/cx-agent', 'exec /bin/bash "$FLAGS" "command -v probe31" #')
            for name in ['tools', '@shared/tools']:
                prefix = Path(tmp)/('shared' if name.startswith('@') else 'project')/'envs/tools'
                (prefix/'conda-meta').mkdir(parents=True)
                (prefix/'bin').mkdir()
                (prefix/'bin/probe31').symlink_to('/bin/true')
                for mode in ['--cx-session', '--cx-workflow-service']:
                    for flags in ['-lc', '-c']:
                        output = subprocess.check_output(['bash', '-c', entry, 'entry', mode], text=True,
                            env=dict(PATH='/usr/bin', CX_ENV_NAME=name, FLAGS=flags, HOME=tmp,
                                     MAMBA_ROOT_PREFIX=tmp+'/project', CX_ENV_SHARED_HOME=tmp+'/shared'))
                        self.assertEqual(output.strip(), str(prefix/'bin/probe31'))

    def test_run_after_environment_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            project, shared = Path(tmp)/'project', Path(tmp)/'shared'
            old, new = project/'envs/tools', shared/'envs/tools'
            for prefix in [old, new]:
                (prefix/'conda-meta').mkdir(parents=True)
                (prefix/'bin').mkdir()
                (prefix/'bin/probe31').symlink_to('/bin/true')
            # Simulate micromamba run -p PREFIX activating the requested environment.
            runner = Path(tmp)/'micromamba'
            runner.write_text("""#!/bin/sh
[ "$1" = run ] && [ "$2" = -p ] || exit 1
export CONDA_PREFIX="$3" PATH="$3/bin:$PATH"
shift 3
exec "$@"
""")
            runner.chmod(0o700)
            env = dict(PATH=f'{old}/bin:{tmp}:/usr/bin', HOME=tmp,
                       MAMBA_ROOT_PREFIX=str(project), CX_ENV_SHARED_HOME=str(shared),
                       CX_ENV_NAME='tools', CX_ENV_PREFIX=str(old), CX_ENV_AVAILABLE='true',
                       CX_ENV_SESSION_OVERRIDE='false', CONDA_PREFIX=str(old),
                       BASH_ENV=str(ROOT/'container/cx-env-profile.sh'))
            helper = ['bash', str(ROOT/'container/cx-env')]
            subprocess.check_output([*helper, 'use', '@shared/tools'], env=env)
            for flags in ['-c', '-lc']:
                output = subprocess.check_output(
                    [*helper, 'run', '--', 'bash', flags, 'command -v probe31'], text=True, env=env)
                self.assertEqual(output.strip(), str(new/'bin/probe31'))

    def test_shared_writer_lifetime(self):
        with tempfile.TemporaryDirectory() as tmp:
            shared = Path(tmp)/'shared'
            (shared/'envs/tools/conda-meta').mkdir(parents=True)
            (Path(tmp)/'micromamba').symlink_to('/usr/bin/true')
            base = dict(PATH=tmp+':/usr/bin', MAMBA_ROOT_PREFIX=tmp,
                        CX_ENV_SHARED_HOME=str(shared), CX_ENV_NAME='@shared/tools')
            write = dict(base, CX_ENV_SHARED_WRITE='1')
            entry = (ROOT/'container/cx-entrypoint').read_text()
            # Substitute a bounded command for the agent, retaining the
            # entrypoint's exec and testing a child that closes inherited fds.
            command = 'exec /usr/bin/tini -- /usr/local/bin/cx-agent'
            probe = entry.replace(command, 'exec true #')
            holder = entry.replace(command, 'exec python3 -c "$PROBE" #')
            child = """
import os, subprocess
subprocess.run(['bash', os.environ['HELPER'], 'shared', 'install', 'tools', 'demo'],
               check=True, close_fds=True)
print('ready', flush=True)
os.read(0, 1)
"""
            for mode in ['--cx-session', '--cx-workflow-service']:
                with subprocess.Popen(['bash', '-c', holder, 'entry', mode],
                                      env=dict(write, PROBE=child, HELPER=str(ROOT/'container/cx-env')),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as owner:
                    try:
                        self.assertEqual(owner.stdout.readline(), 'ready\n')
                        for contender in ['--cx-session', '--cx-workflow-service']:
                            args = ['bash', '-c', probe, 'entry', contender]
                            result = subprocess.run(args, env=write, capture_output=True, text=True, timeout=5)
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn('busy', result.stderr)
                            subprocess.run(args, env=base, check=True, timeout=5)
                    finally:
                        owner.communicate('x', timeout=5)
                self.assertEqual(owner.returncode, 0)
                subprocess.run(args, env=write, check=True, timeout=5)

    def claude_projection(self):
        parent = dict(agent='claude', id=A, role='coordinator', status='waiting', actionId=C)
        child = dict(agent='claude', id=None, kind='claude-subagent', nativeId='ad89cc3343a1a13f5', parentSession=A, parentToolUseId='toolu_agent', role='implementer', status='interrupted', actionId=C)
        return dict(schema=1, id=B, context='a'*64, platform='claude', sessions=[parent, child], status='needs-recovery', title='Task', updated=1)

    def test_claude_native_agent_identity_is_display_only_under_its_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            value = self.claude_projection()
            # A native ID that happens to look like a UUID is still not a history ID.
            value['sessions'][1]['nativeId'] = C
            value['sessions'][1]['transcript'] = 'PRIVATE_PAYLOAD'
            value['sessions'][0]['prompt'] = 'PRIVATE_PAYLOAD'
            value['checkFailures'] = ['Failed lint', 'detail\x00 password=PRIVATE_PAYLOAD']
            file.write_text(json.dumps(value)); file.chmod(0o600)
            projections = read_projections(directory, 'a'*64)
            self.assertEqual(len(projections), 1)
            child = projections[0]['sessions'][1]
            self.assertIsNone(child['id'])
            self.assertEqual(child['nativeId'], C)
            self.assertEqual(child['parentSession'], A)
            self.assertEqual(child['parentToolUseId'], 'toolu_agent')
            self.assertEqual(child['status'], 'interrupted')
            self.assertNotIn('PRIVATE_PAYLOAD', json.dumps(projections))
            native = [dict(agent='claude', id=A, name='coordinator', updated=1), dict(agent='claude', id=C, name='manual', updated=1)]
            rows = grouped(native, projections, {B}, lambda row: True, lambda row: row['name'])
            self.assertEqual([row['id'] for row in rows], [B, A, C, C])
            self.assertEqual(rows[0]['sessions'][1], child)
            self.assertEqual(rows[0]['checkFailures'], ['Failed lint', 'detail password=[REDACTED]'])
            self.assertTrue(rows[1]['workflow_owned'])
            self.assertTrue(rows[2]['view_only'])
            self.assertNotIn('workflow_owned', rows[3])
            self.assertNotIn('kind', rows[2])

    def test_malformed_claude_native_agent_membership_is_not_downgraded_to_history(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            for changed in [dict(id=C), dict(id='a_native'), dict(kind='conversation'), dict(kind=None), dict(agent='codex'), dict(role='coordinator'), dict(nativeId=[]), dict(nativeId='a\n'), dict(nativeId='a'*129), dict(parentSession=C), dict(parentSession=A+'\n'), dict(parentToolUseId=[]), dict(actionId='invalid')]:
                with self.subTest(changed=changed):
                    value = self.claude_projection()
                    value['sessions'][1].update(changed)
                    file.write_text(json.dumps(value)); file.chmod(0o600)
                    self.assertEqual(read_projections(directory, 'a'*64), [])
            for change in ('no-parent', 'wrong-platform', 'duplicate-id', 'duplicate-call', 'no-tag'):
                value = self.claude_projection()
                if change == 'no-parent':
                    value['sessions'].pop(0)
                elif change == 'wrong-platform':
                    value['platform'] = 'codex'
                elif change == 'no-tag':
                    del value['sessions'][1]['kind']
                else:
                    duplicate = dict(value['sessions'][1])
                    duplicate.update(dict(parentToolUseId='other') if change == 'duplicate-id' else dict(nativeId='other'))
                    value['sessions'].append(duplicate)
                file.write_text(json.dumps(value))
                self.assertEqual(read_projections(directory, 'a'*64), [])

    def test_wait_reason(self):
        state = dict(id=B, status='waiting', brief=dict(task='test'), waitReason='check build')
        self.assertEqual(workflow_summary(state, 'project')['waitReason'], 'check build')
        state['status'] = 'completed'
        self.assertNotIn('waitReason', workflow_summary(state, 'project'))

    def test_check_progress(self):
        state = dict(id=B, status='running', active=dict(head='new'), lastCheckCode=0,
                     brief=dict(task='test', checks=[dict(name='unit'), dict(name='diff')]),
                     checks=[dict(head='old', name='unit', code=1)])
        def result():
            return workflow_summary(state, 'project')['lastCheck']
        self.assertEqual(result(), '-')
        state['active']['checkRunning'] = True
        self.assertEqual(result(), 'running')
        state['checks'].append(dict(head='new', name='unit', code=1))
        self.assertEqual(result(), 'fail:unit')
        state['checks'].append(dict(head='new', name='unit', code=0))
        del state['active']['checkRunning']
        self.assertEqual(result(), '-')
        state['checks'].append(dict(head='new', name='diff', code=0))
        self.assertEqual(result(), 'pass')

    def test_legacy_tree_timing_and_task_names(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CX_ENV_HOME=tmp):
            store = Path(tmp)/'named+one'
            data = Path(tmp)/'data'
            context = hashlib.sha256(os.fsencode(data)+bytes(1)+os.fsencode(store)).hexdigest()
            registry = data/'workflows'/context
            root = store/'workflows'/B
            for directory in (registry, root):
                directory.mkdir(parents=True, mode=0o700)
                directory.parent.chmod(0o700)
            sessions = [dict(agent='codex', id=A, role='coordinator'),
                        dict(agent='codex', id=C, role='implementer')]
            projection = dict(schema=1, id=B, platform='codex', context=context, title='Task',
                              updated=100, status='completed', sessions=sessions)
            for path, value in [(registry/(B+'.json'), projection),
                                (root/'state.json', dict(id=B, updated='2026-02-01T01:02:03Z')),
                                (root/'events.jsonl', dict(at='2026-02-01T00:00:00Z', kind='authorized'))]:
                path.write_text(json.dumps(value))
                path.chmod(0o600)
            native = [dict(agent='codex', id=A, name='Untitled Session [11111111]')]
            rows = grouped(native, read_all_projections(data), {B}, lambda row: True, lambda row: row['name'])
            self.assertEqual([elapsed_seconds(r['started'], r['ended']) for r in rows], [3723]*3)
            self.assertEqual(rows[1]['name'], 'Task')
            for status in ('ready', 'paused', 'needs-recovery'):
                projection.update(title='', status=status)
                rows = grouped(native, [projection], {B}, lambda row: True, lambda row: row['name'])
                self.assertEqual(rows[0]['status'], 'stale')
                self.assertIn(B[:8], rows[0]['name'])
                self.assertFalse(workflow_summary(dict(id=B, status=status, consumer=True), 'project')['running'])

    def test_groups_keep_cli_identity_and_worker_churn_out_of_ordinary_list(self):
        native = [dict(agent='codex', id=A, name='worker', updated=1), dict(agent='claude', id=A, name='manual', updated=1)]
        workflow = dict(id=B, platform='codex', title='Task', status='waiting', sessions=[dict(agent='codex', id=A, role='implementer', status='completed')])
        rows = grouped(native, [workflow], set(), lambda row: True, lambda row: row['name'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['kind'], 'workflow')
        self.assertEqual(rows[1]['agent'], 'claude')
        expanded = grouped(native, [workflow], {B}, lambda row: row.get('name') == 'worker', lambda row: row['name'])
        self.assertEqual([row['id'] for row in expanded], [B, A])
        self.assertTrue(expanded[1]['workflow_owned'])

    def test_a_queue_stands_below_the_conversation_that_handed_it_over(self):
        other, batch = '55555555-5555-4555-8555-555555555555', '66666666-6666-4666-8666-666666666666'
        native = [dict(agent='codex', id=A, name='Main', updated=1), dict(agent='codex', id=other, name='Other', updated=1)]
        def issue(number, status='ready', **more):
            wid = f'{number:08}-2222-4222-8222-222222222222'
            return dict(dict(id=wid, platform='codex', context='c', title=f'issue-{number}', status=status, batchId=batch, startingSession=A, updated=number, authorizedAt=number,
                             sessions=[dict(agent='codex', id=f'{number:08}-3333-4333-8333-333333333333', role='coordinator')]), **more)
        def rows(projections, *expanded, **options):
            return grouped(native, projections, set(expanded), lambda row: True, lambda row: row['name'], **options)
        shown = lambda found: [(row.get('depth', 0), row.get('kind'), row['name']) for row in found]
        main, queue = ('codex', A), ('queue', 'c', batch)
        # One issue alone stands below the conversation without a row for its queue.
        one = rows([issue(38)])
        self.assertEqual(shown(one), [(0, None, 'Main'), (0, None, 'Other')])
        self.assertEqual((one[0]['tree'], one[0]['workflow_status'], one[0]['started']), (main, 'ready', 38))
        self.assertEqual(shown(rows([issue(38)], main)), [(0, None, 'Main'), (1, None, '[Batch 66666666] issue-38'), (0, None, 'Other')])
        # Before its coordinator starts, the issue is there as well.
        self.assertEqual(shown(rows([issue(38, sessions=[])], main))[1], (1, 'workflow', '[Batch 66666666] issue-38'))
        # Several issues keep their one row. Each level opens on its own.
        several = [issue(38, unread=True), issue(37, 'completed'), issue(39, sessions=[])]
        closed = rows(several)
        self.assertEqual(shown(closed), [(0, None, 'Main'), (0, None, 'Other')])
        self.assertEqual((closed[0]['workflow_status'], closed[0]['phase'], closed[0]['started'], closed[0]['unread']), ('open', '', 37, True))
        self.assertNotIn('unread', closed[1])
        name = 'Queue 66666666 · 2 waiting · 1 ended'
        self.assertEqual(shown(rows(several, main)), [(0, None, 'Main'), (1, 'queue', name), (0, None, 'Other')])
        opened = rows(several, main, queue, several[0]['id'])
        self.assertEqual([(depth, kind) for depth, kind, _ in shown(opened)], [(0, None), (1, 'queue'), (2, 'workflow'), (2, 'workflow'), (3, None), (2, 'workflow'), (0, None)])
        # Once all have ended, the time stands still. The times of older workflows can have another form.
        ended = [issue(37, 'completed', authorizedAt='2026-02-01T00:00:00Z', reportedAt='2026-02-01T01:00:00Z'), issue(38, 'cancelled', authorizedAt=1769904000+1800, reportedAt=1769904000+7200)]
        for row in rows(ended, main)[:2]:
            self.assertEqual((row.get('workflow_status') or row['status'], elapsed_seconds(row['started'], row['ended'])), ('ended', 7200))
        self.assertIsNone(rows([*ended, issue(39)])[0]['ended'])
        self.assertIsNone(rows([issue(37, authorizedAt='odd'), issue(38)])[0]['started'])
        # A single workflow of the same conversation stands beside the queue.
        self.assertEqual([row[:2] for row in shown(rows([*several, issue(7, batchId=None)], main))], [(0, None), (1, 'queue'), (1, None), (0, None)])
        # The conversation does not hold any of it if it is unknown, in another view, or itself part of a workflow.
        for projections in ([issue(38, startingSession=None), issue(39, startingSession=None)], [issue(38, archived=True), issue(39, archived=True)],
                            [issue(38), issue(39), issue(40, batchId=None, startingSession=None, sessions=[dict(agent='codex', id=A, role='coordinator')])]):
            self.assertIn((0, 'queue', 'Queue 66666666 · 2 waiting'), shown(rows(projections, main)))
        # A queue is never split, also if only some of its issues are cleaned up.
        self.assertEqual([row[:2] for row in shown(rows([issue(38), issue(39, archived=True)], main))], [(0, None), (1, 'queue'), (0, None)])

    def test_an_older_queue_finds_its_conversation_in_the_record_of_the_supervisor(self):
        batch = '66666666-6666-4666-8666-666666666666'
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CX_ENV_HOME=tmp):
            home = Path(tmp)/'data'
            registry, queues = home/'workflows'/('a'*64), home/'supervisor'
            for directory in (registry, queues):
                directory.mkdir(parents=True, mode=0o700)
                directory.parent.chmod(0o700)
            file, queue = registry/(B+'.json'), queues/(batch+'.json')
            value = dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[], status='ready', title='Task', updated=1, batchId=batch, authorizedAt=1)
            def starting(record, **more):
                for path, content in ((file, dict(value, **more)), (queue, record)):
                    path.write_text(content if isinstance(content, str) else json.dumps(content))
                    path.chmod(0o600)
                before = file.read_bytes()
                row, = read_all_projections(home)
                self.assertEqual(file.read_bytes(), before)  # Only the display knows it.
                return row.get('startingSession')
            self.assertEqual(starting(dict(session='codex:'+A)), A)
            self.assertEqual(starting(dict(session='codex:'+A), startingSession=C), C)
            for record in (dict(session='claude:'+A), dict(session='codex:x'), dict(session=None), dict(), [], 'no json'):
                self.assertIsNone(starting(record), record)
            self.assertIsNone(starting(dict(session='codex:'+A), batchId='../'+batch))
            self.assertIsNone(starting(dict(session='codex:'+A), batchId=None))
            starting(dict(session='codex:'+A))
            queue.chmod(0o644)
            self.assertIsNone(read_all_projections(home)[0].get('startingSession'))
            queue.unlink()
            self.assertIsNone(read_all_projections(home)[0].get('startingSession'))

    def test_private_projection_context_and_authoritative_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root/(B+'.json')
            value = dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[], status='waiting', title='Task', updated=1)
            file.write_text(json.dumps(value)); file.chmod(0o600)
            self.assertEqual(len(read_projections(directory, 'a'*64)), 1)
            self.assertEqual(read_projections(directory, 'b'*64), [])
            file.chmod(0o644)
            self.assertEqual(read_projections(directory, 'a'*64), [])
            ownership = root/'history/codex/cx-workflow-owned'
            ownership.mkdir(parents=True, mode=0o700)
            (ownership/(A+'.json')).write_text('{}')
            self.assertTrue(native_owned(root, 'codex', A))
            self.assertFalse(native_owned(root, 'claude', A))

    def test_malformed_projection_shapes_are_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            for value in ([], None, dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[]), dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[], status={}, title='Task', updated=1)):
                file.write_text(json.dumps(value));file.chmod(0o600)
                self.assertEqual(read_projections(directory, 'a'*64), [])

    def test_invalid_optional_detail_fields_are_skipped(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            base = dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[], status='waiting', title='Task', updated=1)
            for fields in (dict(delivery=[]), dict(summary={}), dict(recovery=[]), dict(recovery='x'*241), dict(notice=dict(id=[])), dict(sessions=[dict(agent='codex', id=A, role=[])])):
                file.write_text(json.dumps(dict(base, **fields)));file.chmod(0o600)
                self.assertEqual(read_projections(directory, 'a'*64), [])

    def test_claude_response_observation_is_typed_and_keeps_parent_outside_membership(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            proof = dict(kind='response-observed', registration=B, sessionId=A, promptId=B, stopHookActive=True, bodyDigest='a'*64, body='DO_NOT_DISPLAY')
            value = dict(schema=1, id=B, context='a'*64, platform='claude', sessions=[], status='completed', title='Task', updated=1, delivery='response-observed', parent=dict(platform='claude', registration=B, sessionId=A, status='response-observed', pending=0, received=None, responseObserved=proof))
            file.write_text(json.dumps(value)); file.chmod(0o600)
            projections = read_projections(directory, 'a'*64)
            self.assertEqual(len(projections), 1)
            self.assertEqual(projections[0]['parent']['responseObservedPrompt'], B)
            self.assertNotIn('receivedTurn', projections[0]['parent'])
            self.assertNotIn('DO_NOT_DISPLAY', json.dumps(projections))
            rows = grouped([dict(agent='claude', id=A, name='ordinary owner', updated=1)], projections, set(), lambda row: True, lambda row: row['name'])
            self.assertEqual(len(rows), 2)
            self.assertFalse(rows[1].get('workflow_owned', False))
            for mutation in [dict(stopHookActive=False), dict(sessionId=B), dict(promptId='invalid'), dict(kind='received')]:
                value['parent']['responseObserved'] = dict(proof, **mutation)
                file.write_text(json.dumps(value))
                self.assertEqual(read_projections(directory, 'a'*64), [])
            value['parent']['responseObserved'] = proof
            value['parent']['received'] = dict(turnId=B)
            file.write_text(json.dumps(value))
            self.assertEqual(read_projections(directory, 'a'*64), [])

    def test_parent_receipt_is_display_only_and_never_claims_parent_membership(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/(B+'.json')
            receipt = dict(turnId=A, threadId=A, boundary=B, bodyDigest='b'*64, matched=True)
            value = dict(schema=1, id=B, context='a'*64, platform='codex', sessions=[], status='completed', title='Task', updated=1, delivery='received', parent=dict(registration=B, threadId=A, status='received', pending=0, received=receipt, body='PRIVATE_BODY'))
            file.write_text(json.dumps(value)); file.chmod(0o600)
            projections = read_projections(directory, 'a'*64)
            rows = grouped([dict(agent='codex', id=A, name='parent', updated=1)], projections, set(), lambda row: True, lambda row: row['name'])
            self.assertEqual(len(rows), 2)
            group = next(row for row in rows if row.get('kind') == 'workflow')
            self.assertEqual(group['parent_delivery']['receivedTurn'], A)
            self.assertNotIn('PRIVATE_BODY', json.dumps(group))
            self.assertFalse(next(row for row in rows if row['id'] == A).get('workflow_owned', False))
            value['parent']['received']['matched'] = False
            file.write_text(json.dumps(value))
            self.assertEqual(read_projections(directory, 'a'*64), [])

    def test_service_launch_after_repeated_session_restores(self):
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)/'session copy'
            for agent in ('codex', 'claude'):
                durable = ['--user', '123:456', '--memory', '8g', '--cpus', '4', '--pids-limit', '512',
                           '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges=true',
                           '--env', 'CX_ACCOUNT=owner', '--env', 'CX_AGENT='+agent, '--env', 'CX_ENV_NAME=tools']
                for dst in ('/cx-env', '/cx-history', '/workspace/main', '/workspace/cx-external/files',
                            '/cx-github-token,readonly'):
                    durable += ['--mount', 'type=bind,src=/fixture source,dst='+dst]
                expected = None
                for copy in ('absent', 'present', 'deleted', 'present', 'deleted'):
                    args = ['docker', 'run', '--rm', '-it', '--name', 'foreground']
                    entry = []
                    if copy != 'absent':
                        scratch.touch()
                        args += ['--mount', f'type=bind,src={scratch},dst=/cx-scratch,readonly',
                                 '--mount', 'type=bind,src=/restore,dst=/cx-restore.py,readonly',
                                 '--entrypoint', '/usr/bin/python3']
                        entry = ['-IS', '/cx-restore.py']
                        if copy == 'deleted':
                            scratch.unlink()
                    if agent == 'claude':
                        args += ['--mount', 'type=bind,src=/plugin,dst=/cx-questions']
                    args += durable + ['cx:image', *entry, '--cx-session', '--plugin-dir', '/cx-questions']
                    service = host.clone_command(args, 'service', 'a'*32, B)
                    self.assertEqual(service[:2+len(durable)], ['docker', 'run', *durable])
                    self.assertEqual(service[-3:], ['cx:image', '--cx-workflow-service', B])
                    self.assertEqual(service[service.index('--name')+1], 'service')
                    self.assertNotRegex(' '.join(service), 'entrypoint|restore|scratch|questions|session copy')
                    self.assertEqual(service, expected or service)
                    expected = service

    def test_service_ssh_binds_survive_session_cleanup(self):
        for agent in ('codex', 'claude'):
            for mode in ('ro', 'rw'):
                with tempfile.TemporaryDirectory() as directory:
                    registry = Path(directory)/'registry'
                    instance = 'a'*32
                    with tempfile.TemporaryDirectory() as session:
                        args = ['docker', 'run', '--env', 'CX_AGENT='+agent, '--env', 'CX_SSH_SOCKET=/cx-ssh/bridge.sock']
                        targets = ('/cx-ssh,readonly', '/workspace/remote'+(',readonly' if mode == 'ro' else ''))
                        for folder, target in zip(('bridge', 'files'), targets):
                            source = Path(session)/folder
                            source.mkdir()
                            args += ['--mount', f'type=bind,src={source},dst={target}']
                        command = host.clone_command(args+['image', '--cx-session'], 'service', instance, B, registry)
                        self.assertNotIn(session, ' '.join(command))
                        binds = [arg.split('src=')[1].split(',dst=') for arg in command if arg.startswith('type=bind')]
                        self.assertEqual([target for _, target in binds], list(targets))
                        for (source, _), folder in zip(binds, ('bridge', 'files')):
                            self.assertTrue(Path(source).samefile(Path(session)/folder))
                        if mode == 'ro':
                            host.detach_service_ssh(registry, instance)
                    # Recovery also handles a host crash before the launch receipt.
                    host.detach_service_ssh(registry, instance)
                    for source, _ in binds:
                        self.assertTrue(Path(source).is_dir())
                        self.assertFalse(Path(source).is_symlink())
                        self.assertFalse(Path(source).stat().st_mode & 0o222)

    def test_session_interruption_is_visible_without_changing_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            session = 'cx-123-456/'+'a'*32
            file = Path(directory)/(B+'.json')
            for agent in ('codex', 'claude'):
                row = dict(schema=1, id=B, platform=agent, title='task', status='waiting', updated=1,
                           brief=dict(task='task'), context='a'*64, sessionContainer=session)
                file.write_text(json.dumps(row)); file.chmod(0o600)
                with patch('subprocess.check_output', return_value=session.encode()):
                    self.assertTrue(workflow_summary(row, 'demo')['running'])
                with patch('subprocess.check_output', return_value=b''):
                    projection, = read_projections(directory, 'a'*64)
                    self.assertTrue(projection['unread'])
                    self.assertEqual(projection['nextCommand'], 'cx-workflow recover '+B+' --reconciled')
                    self.assertEqual(workflow_summary(row, 'demo')['state'], 'interrupted')
                    self.assertTrue(workflow_summary(dict(row, sessionContainer=None), 'demo')['running'])
                    self.assertEqual(json.loads(file.read_text()), row)

    def test_recovery_command_matches_projection_status_and_discord_input(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            root = Path(directory)
            store = root/'workflows'/B
            store.mkdir(parents=True)
            instance = 'a'*32
            for batch in (False, True):
                row = dict(schema=1, id=B, platform='codex', title='task', status='running', updated=1,
                           brief=dict(task='task'), context='a'*64, action=C, active=dict(id=C))
                if batch:
                    row.update(batchId=A, sessionContainer='cx-1-2/'+instance)
                for file in (root/(B+'.service.json'), store/'host-service.json'):
                    if batch:
                        file.unlink()
                    else:
                        file.write_text(json.dumps(dict(instance=instance)))
                        file.chmod(0o600)
                row['brief']['platform'] = 'codex'
                for completed, waited, failed in ((False, False, False), (True, False, False), (True, True, False), (True, True, True)):
                    pending = not waited or failed
                    row['active']['nativeSpawn'] = dict(phase='implement', child=A, parentCompleted=completed,
                                                       waitObserved=waited, **(dict(childFailed=dict(kind='serverOverloaded')) if failed else {}))
                    projection = dict(row, unresolvedChild=pending)
                    del projection['active']
                    for file, data in ((root/(B+'.json'), projection), (store/'state.json', row)):
                        file.write_text(json.dumps(data))
                        file.chmod(0o600)
                    with patch('subprocess.check_output', return_value=instance.encode()):
                        projection, = read_projections(directory, 'a'*64)
                        (item,), _ = host.snapshots(root, False, '')
                        with patch('sys.stdout', new_callable=io.StringIO) as output:
                            host.stored_control(B, 'status', registered=not batch)
                        expected = 'cx workflows recover '+B+' --reconciled'+(' --abandon-native' if pending else '')
                        for display in (projection, item, json.loads(output.getvalue())):
                            self.assertEqual(display['nextCommand'], expected)
                            self.assertIn('CX checks that the earlier worker has stopped', display['summary'])
                            self.assertEqual('giving up its turn' in display['summary'], pending)
                            self.assertNotIn('resume', display)

    def test_a_deleted_container_names_only_what_works(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            root, instance, name = Path(directory), 'a'*32, 'cx-workflow-'+'a'*32
            store = root/'workflows'/B
            store.mkdir(parents=True)
            registry, marker = root/(B+'.service.json'), store/'host-service.json'
            registry.write_text(json.dumps(dict(id=B, instance=instance, container=name, store=host.store_identity(directory))))
            marker.write_text(json.dumps(dict(instance=instance)))
            (store/'events.jsonl').touch()
            gone = SimpleNamespace(returncode=1, stdout='', stderr='Error: No such object: '+name)
            cancels, removes = 'cx workflows recover '+B+' --reconciled --container-gone', 'cx workflows remove '+B
            review, work = dict(id=C, nativeSpawn=dict(phase='review')), dict(id=C, nativeSpawn=dict(phase='implement', child=A))
            for status, active, listed, expected, left in (
                    ('needs-recovery', review, True, cancels, None), ('needs-recovery', work, True, removes, None), ('needs-recovery', None, False, removes, 'host-restart.json'),
                    ('waiting', None, False, cancels, None), ('waiting', None, False, removes, 'control.json'), ('ready', review, False, removes, None),
                    ('paused', None, False, removes, None), ('blocked', None, False, removes, None), ('waiting-for-user', None, False, removes, None)):
                row = dict(schema=1, id=B, platform='codex', title='task', status=status, updated=1, brief=dict(task='task', platform='codex'), context='a'*64,
                           active=active, action=active and C, unresolvedChild=active is work)
                for file in (root/(B+'.json'), store/'state.json'):
                    file.write_text(json.dumps(row))
                for file in (root/(B+'.json'), store/'state.json', registry, marker):
                    file.chmod(0o600)
                    os.utime(file, (10, 10))
                if left:  # CX cancels nothing as long as this is there.
                    (store/left).write_text('{}')
                with self.subTest(status=status, active=active, left=left):
                    with patch.object(host.subprocess, 'run', return_value=gone), patch('sys.stdout', new_callable=io.StringIO) as output:
                        host.control(directory, 'status', B)
                        shown = [json.loads(output.getvalue())]
                        for operation in ('pause', 'cancel', 'resume'):
                            with self.assertRaisesRegex(ValueError, 'container missing.*remove ID'):
                                host.control(directory, operation, B)
                    if listed:
                        with patch('subprocess.check_output', return_value=b'') as docker:
                            shown += [*read_projections(directory, 'a'*64), *host.snapshots(root, False, '')[0]]
                            self.assertEqual(docker.call_count, 2)  # Once for each list
                            os.utime(registry)  # A new one can still be on its way, and a silent Docker says nothing.
                            self.assertNotIn('deleted', read_projections(directory, 'a'*64)[0]['summary'])
                            os.utime(registry, (10, 10))
                            docker.side_effect = OSError
                            self.assertNotIn('deleted', read_projections(directory, 'a'*64)[0]['summary'])
                    for display in shown:
                        self.assertEqual(display['nextCommand'], expected)
                        self.assertIn('container of this workflow was deleted', display['summary'])
                    if expected == cancels:  # It does what it promises.
                        with patch.object(host.subprocess, 'run', return_value=gone):
                            self.assertEqual(host.control(directory, 'recover', B, reconciled=True, container_gone=True), 0)
                        self.assertEqual(json.loads((store/'state.json').read_text())['status'], 'cancelled')
                    if left:
                        with patch.object(host.subprocess, 'run', return_value=gone), self.assertRaisesRegex(ValueError, 'Unresolved workflow marker: '+left):
                            host.control(directory, 'recover', B, reconciled=True, container_gone=True)
                        (store/left).unlink()

    def test_menu_and_list_see_what_a_deleted_container_left(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CX_ENV_HOME=tmp), patch('subprocess.check_output', return_value=b''):
            store, data = Path(tmp)/'named+one', Path(tmp)/'data'
            context = hashlib.sha256(os.fsencode(data)+bytes(1)+os.fsencode(store)).hexdigest()
            registry, root = data/'workflows'/context, store/'workflows'/B
            for directory in (registry, root):
                directory.mkdir(parents=True, mode=0o700)
                directory.parent.chmod(0o700)
            projection = dict(id=B, schema=1, context=context, authorizedAt='2026-01-01T00:00:00Z', platform='codex', status='needs-recovery', updated=123, title='Task')
            state = dict(id=B, status='needs-recovery', brief=dict(platform='codex', task='Task'), active=None)
            for file, value in ((root/'state.json', state), (registry/(B+'.json'), projection), (registry/(B+'.service.json'), dict(instance='a'*32)), (root/'host-service.json', dict(instance='a'*32))):
                file.write_text(json.dumps(value))
                file.chmod(0o600)
                os.utime(file, (10, 10))
            for left, expected in ((None, 'cx workflows recover '+B+' --reconciled --container-gone'), ('host-restart.json', 'cx workflows remove '+B)):
                if left:
                    (root/left).write_text('{}')
                (item,), _ = host.snapshots(store, False, '')
                for display in (read_all_projections(data)[0], item):
                    self.assertEqual(display['nextCommand'], expected)

    def test_intent_consumed_before_child_registration(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, CX_ENV_HOME=tmp):
            store, data = Path(tmp)/'named+one', Path(tmp)/'data'
            context = hashlib.sha256(os.fsencode(data)+bytes(1)+os.fsencode(store)).hexdigest()
            registry = data/'workflows'/context
            root = store/'workflows'/B
            for directory in (registry, root):
                directory.mkdir(parents=True, mode=0o700)
                directory.parent.chmod(0o700)
            native = root/('native-'+C)
            native.mkdir(mode=0o700)
            for platform in ('codex', 'claude'):
                for batch, name in ((False, 'spawn-intent.json'), (True, 'worker-first-intent.json.lock')):
                    projection = dict(id=B, schema=1, context=context, authorizedAt='2026-01-01T00:00:00Z',
                                      action=C, platform=platform, status='needs-recovery', updated=123, title='Task')
                    state = dict(id=B, status='needs-recovery', brief=dict(platform=platform, task='Task'),
                                 active=dict(id=C, nativeSpawn=dict(phase='implement', batch=batch)))
                    for file, value in ((root/'state.json', state), (registry/(B+'.json'), projection)):
                        file.write_text(json.dumps(value))
                        file.chmod(0o600)
                    self.assertNotIn('--abandon-native', read_all_projections(data)[0]['nextCommand'])
                    (native/name).touch(mode=0o600)
                    (item,), _ = host.snapshots(store, False, '')
                    for display in (read_all_projections(data)[0], item):
                        self.assertEqual(display['nextCommand'], 'cx-workflow recover '+B+' --reconciled --abandon-native')
                        self.assertIn('giving up its turn', display['summary'])
                    if platform == 'claude':
                        state['active']['nativeSpawn'].update(parentCompleted=True, childCompleted=True)
                        (root/'state.json').write_text(json.dumps(state))
                        projection['unresolvedChild'] = True
                        (registry/(B+'.json')).write_text(json.dumps(projection))
                        proof = native/('proven.json' if batch else 'completion.json')
                        for durable in (False, True):
                            if durable:
                                proof.touch(mode=0o600)
                            (item,), _ = host.snapshots(store, False, '')
                            for display in (read_all_projections(data)[0], item):
                                self.assertEqual('--abandon-native' in display['nextCommand'], not durable)
                        proof.unlink()
                    (native/name).unlink()

    def test_service_restart_uses_existing_container_without_attaching(self):
        with tempfile.TemporaryDirectory() as directory:
            name = 'cx-workflow-'+'a'*32
            docker = Path(directory)/'docker'
            docker.write_text('#!/bin/sh\ncase "$*" in\n'
                              f'  "start {name}") echo "container name";;\n'
                              f'  "wait {name}") echo 0;;\n'
                              '  *) exit 91;;\nesac\n')
            docker.chmod(0o700)
            result = subprocess.run([sys.executable, ROOT/'bin/cx-watch-launch.py', 'docker', 'start', name],
                                    env=dict(PATH=directory, CX_WATCH_HOST_DIR=directory),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, '')
            self.assertEqual(result.stderr.strip(), 'cx-watch-launch: docker exited with code 0')

    def test_session_shutdown_does_not_pause_background_service(self):
        from cx_sessions import SessionMenu
        menu = SimpleNamespace(saved={}, worker=None, release=lambda: None)
        with patch.dict(os.environ, CX_WORKFLOW_HOST_OWNER=A, CX_WORKFLOW_PROJECTION_DIR='/fixture'), \
                patch('subprocess.run') as run:
            SessionMenu.shutdown(menu)
            run.assert_not_called()

    def test_service_reuses_mounts_and_drops_foreground_terminal(self):
        args = ['docker', 'run', '--rm', '-i', '-t', '--name', 'foreground', '--mount', 'type=bind,src=/shared,dst=/cx-env-shared,readonly', '--mount', 'type=bind,src=/cache,dst=/cx-cache', '--env', 'PIP_CACHE_DIR=/cx-cache/pip', '--mount', 'type=bind,src=/path with spaces,dst=/cx-env', '--env', 'CX_AGENT=claude', 'image', '--cx-session', '--model', 'selected']
        command = host.clone_command(args, 'service', 'a'*32, B)
        self.assertNotIn('--rm', command)
        self.assertNotIn('-t', command)
        self.assertNotIn('--cx-session', command)
        self.assertIn('type=bind,src=/path with spaces,dst=/cx-env', command)
        self.assertIn('type=bind,src=/cache,dst=/cx-cache', command)
        self.assertIn('type=bind,src=/shared,dst=/cx-env-shared,readonly', command)
        self.assertIn('PIP_CACHE_DIR=/cx-cache/pip', command)
        self.assertIn('CX_AGENT=claude', command)
        self.assertNotIn('docker.sock', ' '.join(command))
        self.assertEqual(command[-2:], ['--cx-workflow-service', B])
        self.assertNotIn('--cx-shell', command)

    def registry(self, root):
        file = Path(root)/(B+'.service.json')
        file.write_text(json.dumps(dict(schema=1, id=B, instance='a'*32, container='cx-workflow-'+'a'*32)))
        file.chmod(0o600)

    def test_control_prefixes(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            self.registry(directory)
            for operation in ('pause', 'cancel', 'resume', 'recover', 'revise', 'cleanup'):
                with self.assertRaisesRegex(ValueError, 'full workflow ID'):
                    host.control(directory, operation, B[:8])
            for value, reason in [(A[:8], 'No workflow'), (B[:7], 'eight'), (B[:8]+'--', 'Invalid')]:
                with self.assertRaisesRegex(ValueError, reason):
                    host.control(directory, 'events', value)
            (Path(directory)/'workflows'/'batches'/(B[:8]+C[8:])).mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'Ambiguous'):
                host.control(directory, 'status', B[:8])
            self.assertEqual(host.control_identity(directory, 'events', B[:10]), B)

    def test_stored_workflow_without_service(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            root = Path(directory)/'workflows'/A
            root.mkdir(parents=True)
            (root/'state.json').write_text(json.dumps(dict(id=A, status='completed')))
            (root/'events.jsonl').write_text('{"kind":"done"}\n')
            for value in (A[:8], A):
                with patch('sys.stdout', new_callable=io.StringIO) as output:
                    host.control(directory, 'status', value)
                    self.assertEqual(json.loads(output.getvalue()), dict(id=A, status='completed', service='unregistered', baseHead=None, workHead=None, candidateHead=None))
                with patch('sys.stdout', new_callable=io.StringIO) as output:
                    host.control(directory, 'events', value)
                    self.assertEqual(output.getvalue(), '{"kind":"done"}\n')
            with self.assertRaisesRegex(ValueError, 'No workflow'):
                host.control(directory, 'cleanup', A)

    def test_stopped_service_reads_and_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            directory = str(Path(directory)/'registry')
            Path(directory).mkdir()
            self.registry(directory)
            root = Path(directory).parent/'workflows'/B
            root.mkdir(parents=True)
            state, events = root/'state.json', root/'events.jsonl'
            state.write_text(json.dumps(dict(id=B, status='cancelled')))
            events.write_text('{"kind":"service-exited"}\n')
            stopped = SimpleNamespace(returncode=0, stdout='a'*32+' false')
            missing = SimpleNamespace(returncode=1, stderr='Error: No such object: cx-workflow-example')
            for response in (stopped, missing):
                with patch.object(host.subprocess, 'run', return_value=response), patch('sys.stdout', new_callable=io.StringIO) as output:
                    host.control(directory, 'status', B[:8])
                    self.assertEqual(json.loads(output.getvalue())['service'], 'stopped')
                    host.control(directory, 'events', B[:8])
                    self.assertTrue(output.getvalue().endswith(events.read_text()))
                    for operation in ('pause', 'cancel', 'resume'):
                        with self.assertRaisesRegex(ValueError, 'already terminal'):
                            host.control(directory, operation, B)
            cid = 'b'*64
            inspect = SimpleNamespace(returncode=0, stdout=stopped.stdout+' '+cid)
            ssh = ssh_mounts(directory)
            (ssh/'files').rmdir()
            (ssh/'files').symlink_to(root)
            with patch.object(host.subprocess, 'run', return_value=inspect) as run, self.assertRaisesRegex(ValueError, 'Unsafe'):
                host.control(directory, 'cleanup', B)
            self.assertEqual(run.call_count, 1)
            (ssh/'files').unlink()
            (ssh/'files').mkdir(mode=0o500)
            with patch.object(host.subprocess, 'run', side_effect=[inspect, SimpleNamespace(returncode=0)]) as run:
                host.control(directory, 'cleanup', B)
                self.assertEqual(run.call_args.args[0], ['docker', 'rm', cid])
            self.assertFalse(ssh.exists())
            ssh_mounts(directory)
            self.assertTrue(state.exists() and events.exists())
            with patch.object(host.subprocess, 'run', side_effect=[inspect, SimpleNamespace(returncode=0)]) as run:
                host.cleanup_after_exit(directory, B)
                run.assert_not_called()
                state.write_text(json.dumps(dict(id=B, status='completed', revision=1,
                    brief=dict(cleanup='on-success'), accepted=dict(head='c'*40, revision=1),
                    cleanup=dict(mode='on-success', finished=True))))
                host.cleanup_after_exit(directory, B)
                host.cleanup_after_exit(directory, B)
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.args[0], ['docker', 'rm', cid])
                self.assertEqual(json.loads(events.read_text().splitlines()[-1])['outcome'], 'removed')
                self.assertFalse(ssh.exists())
            for github in [{'intent': {'kind': 'push'}}, {'writes': [{'outcome': 'unknown'}]}]:
                state.write_text(json.dumps(dict(id=B, status='cancelled', github=github)))
                with patch.object(host.subprocess, 'run', return_value=inspect) as run:
                    with self.assertRaisesRegex(ValueError, 'container for reconciliation'):
                        host.control(directory, 'cleanup', B)
                    self.assertEqual(run.call_count, 1)
            for result, status in [('a'*32+' true', 'completed'), ('b'*32+' false', 'completed'), (stopped.stdout, 'paused')]:
                state.write_text(json.dumps(dict(id=B, status=status)))
                with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=result+' '+cid)) as run:
                    with self.assertRaises(ValueError):
                        host.control(directory, 'cleanup', B)
                    self.assertEqual(run.call_count, 1)
            state.write_text(json.dumps(dict(id=A)))
            with patch.object(host.subprocess, 'run', return_value=stopped):
                with self.assertRaisesRegex(ValueError, 'identity'):
                    host.control(directory, 'events', B)

    def test_host_control_success_line(self):
        for operation in ('pause', 'cancel', 'recover', 'cleanup'):
            with self.subTest(operation=operation), patch.object(host, 'control', return_value=0), \
                    patch.object(sys, 'argv', ['host', 'control', 'registry', operation, B]), \
                    patch('sys.stdout', new_callable=io.StringIO) as output:
                self.assertEqual(host.main(), 0)
                self.assertEqual(output.getvalue().splitlines(), [json.dumps(dict(id=B, operation=operation, ok=True))])

    def test_failed_control_reports_bounded_redacted_error_without_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            failure = SimpleNamespace(returncode=1, stderr='cx-workflow: Consumer is still alive\nBearer fixture-key password=hidden '+ 'x'*600)
            for op in ('recover', 'resume', 'pause', 'cancel'):
                with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' true'), failure]) as run:
                    with self.assertRaisesRegex(ValueError, 'Consumer is still alive') as caught:
                        host.control(directory, op, B, reconciled=op == 'recover')
                    self.assertEqual(run.call_count, 2)
                    self.assertNotRegex(str(caught.exception), 'fixture-key|hidden|\n')
                    self.assertLess(len(str(caught.exception)), 560)

    def test_resume_uses_short_service_dispatch_not_long_running_runtime_exec(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            inspect = SimpleNamespace(returncode=0, stdout='a'*32+' true\n')
            started = dict(accepted=True, consumerStarted=True, pid=123, instance='a'*32, boot=C)
            running = dict(alreadyRunning=True, status='waiting')
            for response, extra, flags in ((started, {}, []), (running, running, []), (started, {}, ['--fresh-checks'])):
                service = SimpleNamespace(returncode=0, stdout=json.dumps(response)+'\n')
                with self.subTest(response=response), patch.object(host.subprocess, 'run', side_effect=[inspect, service]) as run, \
                        patch.object(sys, 'argv', ['host', 'control', directory, 'resume', B, *flags]), \
                        patch('sys.stdout', new_callable=io.StringIO) as output:
                    self.assertEqual(host.main(), 0)
                    receipt = dict(id=B, operation='resume', ok=True, **extra)
                    self.assertEqual(output.getvalue().splitlines(), [json.dumps(receipt)])
                    self.assertEqual(run.call_count, 2)
                    command = run.call_args_list[1].args[0]
                    self.assertIn('/usr/local/bin/cx-workflow-service.cjs', command)
                    self.assertEqual(command[-2:], ['--resume-fresh-checks' if flags else '--resume', B])
                    self.assertNotIn('/usr/local/bin/cx-workflow', command)

    def test_terminal_recovery_clears_markers_without_starting(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
            self.registry(directory)
            root = Path(directory)/'workflows'/B
            root.mkdir(parents=True)
            (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
            for status, options in [('completed', {}), ('cancelled', {}), ('failed', {}),
                                    ('completed', dict(abandon_native=True)),
                                    ('completed', dict(stop_leftovers=True)),
                                    ('completed', dict(stop_leftovers=True, abandon_native=True))]:
                (root/'state.json').write_text(json.dumps(dict(id=B, status=status, consumer=98765432)))
                for name in ('host-restart.json','control.json','consumer.lock','recovery.lock'):
                    (root/name).write_text('98765432' if name.endswith('.lock') else '{}')
                inspect = dict(completed=SimpleNamespace(returncode=0, stdout='a'*32+' false'),
                               cancelled=SimpleNamespace(returncode=0, stdout='a'*32+' true'),
                               failed=SimpleNamespace(returncode=1, stderr='No such container: cx-workflow-'+'a'*32))[status]
                with patch.object(host.subprocess, 'run', return_value=inspect) as run, \
                        patch.object(host.subprocess, 'Popen') as launch, patch('sys.stdout', io.StringIO()) as out:
                    self.assertEqual(host.control(directory, 'recover', B, reconciled=True, **options), 0)
                    self.assertIn('already ended', out.getvalue())
                    launch.assert_not_called()
                    self.assertEqual(run.call_count, 1)
                self.assertEqual(json.loads((root/'state.json').read_text())['status'], status)
                self.assertFalse(any((root/n).exists() for n in ('host-restart.json','control.json','consumer.lock','recovery.lock')))

    def test_recovery_restarts_only_same_registered_instance_and_requires_reconciled(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='a'*32+' false')) as run:
                with self.assertRaisesRegex(ValueError, 'stopped'):
                    host.control(directory, 'recover', B)
                self.assertEqual(run.call_count, 1)
            boot_file = Path(directory)/'workflows'/B/'host-service.json'
            boot_file.parent.mkdir(parents=True)
            boot_file.write_text(json.dumps(dict(boot='old')))
            def start(*args, **kwargs):
                boot_file.write_text(json.dumps(dict(boot='new', restarted=True, listenerReady=True)))
            with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' false'), SimpleNamespace(returncode=0, stdout='true'), SimpleNamespace(returncode=0), SimpleNamespace(returncode=0)]) as run, patch.object(host.subprocess, 'Popen', side_effect=start) as launched, patch.object(host.time, 'sleep'), patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
                host.control(directory, 'recover', B, reconciled=True)
                self.assertEqual(launched.call_args.args[0][-3:], ['docker', 'start', 'cx-workflow-'+'a'*32])
                self.assertEqual(run.call_args_list[3].args[0][-2:], ['--after-recovery', B])
                self.assertEqual(run.call_args_list[2].args[0][-3:], ['recover', B, '--reconciled'])

    def test_resume_refuses_an_unknown_option(self):
        for flag in ('--fresh-check', '--fresh', '--reconciled'):
            with self.subTest(flag=flag), patch.object(host, 'control') as control, \
                    patch.object(sys, 'argv', ['host', 'control', '/registry', 'resume', B, flag]):
                with self.assertRaisesRegex(ValueError, 'Unknown option for resume'):
                    host.main()
                control.assert_not_called()

    def test_recovery_that_finishes_a_cancellation_accepts_the_ended_service(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            state = Path(directory)/'workflows'/B/'state.json'
            state.parent.mkdir(parents=True, exist_ok=True)
            inspect = SimpleNamespace(returncode=0, stdout='a'*32+' true')
            gone = SimpleNamespace(returncode=1, stdout='', stderr='container is not running')
            for status, accepted in (('cancelled', True), ('completed', True), ('ready', False), ('needs-recovery', False), (None, False)):
                state.unlink(missing_ok=True)
                if status:
                    state.write_text(json.dumps(dict(id=B, status=status)))
                    state.chmod(0o600)
                with self.subTest(status=status), patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory), \
                        patch.object(host.subprocess, 'run', side_effect=[inspect, SimpleNamespace(returncode=0, stdout=''), gone]):
                    if accepted:
                        self.assertEqual(host.control(directory, 'recover', B, reconciled=True), 0)
                    else:
                        with self.assertRaisesRegex(ValueError, 'Workflow control failed'):
                            host.control(directory, 'recover', B, reconciled=True)

    def test_container_gone_names_a_run_that_is_still_alive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)/B
            root.mkdir()
            with open(root/'consumer.flock', 'w') as held:
                os.chmod(root/'consumer.flock', 0o600)
                host.fcntl.flock(held, host.fcntl.LOCK_EX)
                with self.assertRaisesRegex(ValueError, 'Workflow '+B+' is still running.*cx-workflow cancel '+B):
                    with host.removed_consumer(root):
                        pass

    def test_background_start_shows_why_it_failed(self):
        def launch(lines, code):
            def popen(argv, **options):
                os.write(options['stdout'].fileno(), lines.encode())
                return SimpleNamespace(poll=lambda: code, returncode=code)
            return popen
        with tempfile.TemporaryDirectory() as directory:
            for lines, code, expected in (
                    ('note\ncx-workflow: Expected an open issue\n', 1, r'^Start failed: Expected an open issue \(log: .*batch-.*\.log\)$'),
                    ('cx-workflow: Expected an open issue\ncx: Claude cleanup remains queued\n', 1, '^Start failed: Expected an open issue'),
                    ('cx: Docker is not running\n', 1, '^Start failed: Docker is not running'),
                    ('unknown failure\n', 1, 'Scheduler startup unconfirmed'),
                    ('Batch '+C+'\ncx-workflow: Broken\n', 1, 'startup unconfirmed.*--resume '+C)):
                with self.subTest(lines=lines), patch.object(host.subprocess, 'Popen', side_effect=launch(lines, code)):
                    with self.assertRaisesRegex(ValueError, expected):
                        host.background_batch(directory, directory, 'issues', ['17', '18', '--authorize'])

    def test_unknown_workflow_id_reports_the_project_registry(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(host.subprocess, 'run') as run:
                with self.assertRaisesRegex(ValueError, "^No workflow "+B+" in this project's registry; check the ID"):
                    host.control(directory, 'status', B)
                run.assert_not_called()

    def test_container_label_mismatch_cannot_control_or_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='b'*32+' true')) as run:
                with self.assertRaises(ValueError):
                    host.control(directory, 'recover', B, reconciled=True)
                self.assertEqual(run.call_count, 1)

    def test_cleanup_only_recovery_forwards_both_explicit_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' true'), SimpleNamespace(returncode=0)]) as run:
                self.assertEqual(host.control(directory, 'recover', B, reconciled=True, cleanup_only=True), 0)
                self.assertEqual(run.call_args_list[1].args[0][-4:], ['recover', B, '--reconciled', '--cleanup-only'])
            boot_file = Path(directory)/'workflows'/B/'host-service.json'
            boot_file.parent.mkdir(parents=True)
            boot_file.write_text(json.dumps(dict(boot='old')))
            def start(*args, **kwargs):
                boot_file.write_text(json.dumps(dict(boot='new', restarted=True, listenerReady=True)))
            with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' false'), SimpleNamespace(returncode=0, stdout='true'), SimpleNamespace(returncode=0)]) as run, patch.object(host.subprocess, 'Popen', side_effect=start), patch.object(host.time, 'sleep'), patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=directory):
                self.assertEqual(host.control(directory, 'recover', B, reconciled=True, cleanup_only=True), 0)
                self.assertEqual(run.call_args_list[2].args[0][-4:], ['recover', B, '--reconciled', '--cleanup-only'])

    def test_native_abandonment_forwards_only_with_reconciled_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' true'), SimpleNamespace(returncode=0), SimpleNamespace(returncode=0)]) as run:
                self.assertEqual(host.control(directory, 'recover', B, reconciled=True, abandon_native=True), 0)
                self.assertEqual(run.call_args_list[1].args[0][-4:], ['recover', B, '--reconciled', '--abandon-native'])
        with tempfile.TemporaryDirectory() as directory:
            self.registry(directory)
            with patch.object(host.subprocess, 'run', side_effect=[SimpleNamespace(returncode=0, stdout='a'*32+' true'), SimpleNamespace(returncode=0), SimpleNamespace(returncode=0)]) as run:
                self.assertEqual(host.control(directory, 'recover', B, reconciled=True, abandon_native=True, stop_leftovers=True), 0)
                self.assertEqual(run.call_args_list[1].args[0][-5:], ['recover', B, '--reconciled', '--stop-leftovers', '--abandon-native'])
        with patch.object(host.subprocess, 'run') as run:
            for operation, reconciled, cleanup in [('cancel', True, False), ('recover', False, False), ('recover', True, True)]:
                with self.subTest(stop=operation), self.assertRaisesRegex(ValueError, 'Stopping leftovers'):
                    host.control('/unused', operation, B, reconciled=reconciled, cleanup_only=cleanup, stop_leftovers=True)
            run.assert_not_called()
        with patch.object(host.subprocess, 'run') as run:
            for operation, reconciled, cleanup in [('resume', True, False), ('cancel', True, False), ('recover', False, False), ('recover', True, True)]:
                with self.subTest(operation=operation, reconciled=reconciled, cleanup=cleanup), self.assertRaisesRegex(ValueError, 'abandonment'):
                    host.control('/unused', operation, B, reconciled=reconciled, cleanup_only=cleanup, abandon_native=True)
            run.assert_not_called()

    def test_cleanup_flag_cannot_authorize_other_controls_or_unreconciled_recovery(self):
        with patch.object(host.subprocess, 'run') as run:
            for operation, reconciled in [('status', True), ('resume', True), ('cancel', True), ('recover', False)]:
                with self.subTest(operation=operation), self.assertRaisesRegex(ValueError, 'Cleanup-only'):
                    host.control('/unused', operation, B, reconciled=reconciled, cleanup_only=True)
            run.assert_not_called()

    def test_launcher_cleanup_flag_is_not_mistaken_for_the_project(self):
        launcher = (ROOT/'bin/cx').read_text()
        main = launcher[launcher.index('main() {'):launcher.index('\n    if [[ "${1:-}" == sessions ]]; then shift; sessions_command', launcher.index('main() {'))]+'\n}'
        stubs = '\ncheck_data_home() { :; }\ncanonical_directory() { printf "%s\\n" "$1"; }\nprepare_environment_mount() { printf "PROJECT=%s\\n" "$1"; CX_WORKFLOW_PROJECTION_DIR=/private; }\npython3() { printf "ARG=%s\\n" "$@"; }\n'
        with tempfile.TemporaryDirectory(prefix='cx project ') as directory:
            for flags in ('--cleanup-only --reconciled', '--reconciled --cleanup-only'):
                result = host.subprocess.run(['/bin/bash', '-c', main+stubs+'\nmain workflows recover '+B+' '+flags], cwd=directory, env=dict(os.environ, CX_ROOT=str(ROOT)), text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('PROJECT='+directory, result.stdout)
                self.assertIn('ARG=--cleanup-only', result.stdout)
                self.assertIn('ARG=--reconciled', result.stdout)

    def test_host_handoff_requires_listener_and_consumer_receipts(self):
        for receipt_fields, accepted in ((dict(listenerReady=False,consumerStarted=True,consumerPid=123),False),(dict(listenerReady=True,consumerStarted=False,startupError='exited'),False),(dict(listenerReady=True,consumerStarted=True,consumerPid=123),True)):
            with self.subTest(receipt=receipt_fields), tempfile.TemporaryDirectory() as directory:
                store=Path(directory)
                workflow=store/'workflows'/B
                workflow.mkdir(parents=True,mode=0o700)
                state=workflow/'state.json'
                state.write_text(json.dumps(dict(id=B,status='ready')));state.chmod(0o600)
                registry=store/'registry';registry.mkdir(mode=0o700)
                def launched(arguments, **kwargs):
                    instance=next(value.split('=',1)[1] for value in arguments if value.startswith('CX_WORKFLOW_SERVICE_INSTANCE='))
                    (workflow/'host-service.json').write_text(json.dumps(dict(instance=instance,**receipt_fields)))
                    return SimpleNamespace(poll=lambda: None)
                with socketserver.UnixStreamServer(str(store/'test.sock'),host.Handler) as server:
                    server.store,server.registry=store,registry
                    server.arguments=['docker','run','image','--cx-session']
                    count=itertools.count()
                    with patch.object(host.subprocess,'Popen',side_effect=launched),patch.object(host.time,'sleep'),patch.object(host.time,'monotonic',side_effect=lambda:next(count)):
                        worker=threading.Thread(target=server.handle_request);worker.start()
                        client=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);client.settimeout(3);client.connect(server.server_address)
                        client.sendall((json.dumps(dict(op='start',id=B))+'\n').encode());client.shutdown(socket.SHUT_WR)
                        response=json.loads(client.makefile('rb').readline());client.close();worker.join(timeout=3)
                        self.assertEqual(response.get('started',False),accepted,response)

    def long_store(self, base):
        # A realistic installed data home: the watch socket path far exceeds sun_path.
        store = Path(base)/('cx25-data-install-'+'d'*48)/'workflows'/('e'*64)
        workflow = store/'workflows'/B
        workflow.mkdir(parents=True, mode=0o700)
        state = workflow/'state.json'
        state.write_text(json.dumps(dict(id=B, status='ready')))
        state.chmod(0o600)
        registry = store/('registry-'+'f'*20)
        registry.mkdir(mode=0o700)
        return store, workflow, registry

    def handoff(self, store, registry, mounts, timeout=20):
        # The host's own control socket lives in a short private directory.
        with tempfile.TemporaryDirectory(prefix='cxh-') as short:
            server = host.bind_in(short, 'control.sock', lambda name: socketserver.UnixStreamServer(name, host.Handler))
            with server:
                server.store, server.registry = store, registry
                server.arguments = ['docker', 'run', '--rm', *(mounts or []), 'image', '--cx-session']
                worker = threading.Thread(target=server.handle_request)
                worker.start()
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                client.settimeout(timeout)
                client.connect(short+'/control.sock')
                client.sendall((json.dumps(dict(op='start', id=B))+'\n').encode())
                client.shutdown(socket.SHUT_WR)
                response = json.loads(client.makefile('rb').readline())
                client.close()
                worker.join(timeout=timeout)
                return response

    def fake_docker(self, directory, receipt, code=0):
        # Stands in for the service container: it reaches the launcher's watch
        # socket through its bind mount and writes the service receipt.
        scripts = Path(directory)/'bin'
        scripts.mkdir()
        docker = scripts/'docker'
        docker.write_text('#!'+sys.executable+'''
import json, os, socket, sys
args = sys.argv[1:]
if args[0] == 'wait':
    print(0)
    sys.exit(0)
assert '--detach' in args
print('assistant output must stay private')
print('docker: Error response from daemon: bind source path does not exist: /private/key token=SECRET'+'x'*90000, file=sys.stderr)
mount = next(value for value in args if value.startswith('type=bind,src=') and 'dst=/cx-watch-host,' in value)
source = mount.split('src=', 1)[1].split(',dst=', 1)[0]
instance = next(value.split('=', 1)[1] for value in args if value.startswith('CX_WORKFLOW_SERVICE_INSTANCE='))
os.chdir(source)
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.settimeout(5)
client.connect('watch.sock')
client.sendall(b'{"op":"probe"}\\n')
reply = json.loads(client.makefile('rb').readline())
client.close()
receipt = json.loads(os.environ['FIXTURE_RECEIPT_FIELDS'])
if receipt is not None:
    receipt.update(instance=instance, watchReply=reply.get('error', {}).get('message') if isinstance(reply.get('error'), dict) else str(reply)[:200])
    with open(os.environ['FIXTURE_RECEIPT'], 'w') as output:
        json.dump(receipt, output)
sys.exit(int(os.environ.get('FIXTURE_DOCKER_CODE', '0')))
''')
        docker.chmod(0o700)
        return dict(PATH=str(scripts)+os.pathsep+os.environ.get('PATH', ''), FIXTURE_RECEIPT_FIELDS=json.dumps(receipt), FIXTURE_DOCKER_CODE=str(code))

    def test_host_handoff_starts_a_service_under_a_long_data_home(self):
        with tempfile.TemporaryDirectory() as directory:
            store, workflow, registry = self.long_store(directory)
            self.assertGreater(len(str(store)), 60)
            # The persistent watch socket path exceeds sun_path; a direct bind fails.
            long_socket = str(registry/('watch-'+'0'*32)/'watch.sock')
            self.assertGreater(len(long_socket.encode()), 108)
            (registry/('watch-'+'0'*32)).mkdir(mode=0o700)
            with socket.socket(socket.AF_UNIX) as probe, self.assertRaises(OSError):
                probe.bind(long_socket)
            fields = dict(listenerReady=True, consumerStarted=True, consumerPid=4242)
            environment = self.fake_docker(directory, fields)
            environment['FIXTURE_RECEIPT'] = str(workflow/'host-service.json')
            with patch.dict(os.environ, environment):
                response = self.handoff(store, registry, None)
            self.assertEqual(response.get('started'), True, response)
            receipt = json.loads((workflow/'host-service.json').read_text())
            row = json.loads((registry/(B+'.service.json')).read_text())
            self.assertEqual(receipt['instance'], row['instance'])
            self.assertEqual(row['store'], host.store_identity(store))
            with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(store)):
                with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=json.dumps(str(store)))):
                    host.verify_store(row)
                with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='"/other"')):
                    with self.assertRaisesRegex(ValueError, 'mount changed'):
                        host.control(registry, 'recover', B, reconciled=True)
            self.assertTrue(receipt['watchReply'], 'The container reached the live watch socket')
            watch = registry/('watch-'+row['instance'])/'watch.sock'
            self.assertGreater(len(str(watch).encode()), 108)
            log = registry/(B+'.service.log')
            self.assertEqual(log.stat().st_mode & 0o077, 0)
            for _ in range(100):
                if 'docker exited with code 0' in log.read_text():
                    break
                threading.Event().wait(0.05)
            self.assertIn('docker exited with code 0', log.read_text())
            self.assertNotRegex(log.read_text(), 'assistant output|SECRET|/private')

    def test_refused_ssh_handoff_leaves_only_registered_safe_mounts(self):
        from cx_delete import service_directories
        with tempfile.TemporaryDirectory() as directory:
            store, workflow, registry = self.long_store(directory)
            mounts = ['--mount', f'type=bind,src={directory},dst=/cx-ssh,readonly',
                      '--mount', f'type=bind,src={directory},dst=/workspace/remote']
            with patch.dict(os.environ, self.fake_docker(directory, None, code=125)):
                self.assertIn('code 125', self.handoff(store, registry, mounts)['error'])
                self.assertIn('already registered', self.handoff(store, registry, mounts)['error'])
            row = json.loads((registry/(B+'.service.json')).read_text())
            _, ssh = service_directories(registry, row['instance'])
            self.assertEqual(list(registry.parent.glob('ssh-*')), [ssh])
            self.assertEqual(set(ssh.iterdir()), {ssh/'bridge', ssh/'files'})

    def test_host_handoff_reports_an_early_launcher_exit_with_its_log(self):
        with tempfile.TemporaryDirectory() as directory:
            store, workflow, registry = self.long_store(directory)
            environment = self.fake_docker(directory, None, code=3)
            environment['FIXTURE_RECEIPT'] = str(workflow/'host-service.json')
            with patch.dict(os.environ, environment):
                response = self.handoff(store, registry, None)
            self.assertNotIn('started', response)
            self.assertRegex(response['error'], r'^Service launcher exited with code 3 before startup; see '+B+r'\.service\.log')
            self.assertLessEqual(len(response['error']), 240)
            self.assertIn('docker exited with code 3', (registry/(B+'.service.log')).read_text())
            for message in (response['error'], (registry/(B+'.service.log')).read_text()):
                self.assertIn('bind source path does not exist', message)
                self.assertNotRegex(message, 'SECRET|/private|assistant output')
                self.assertLessEqual(len(message), 240)
            self.assertFalse((workflow/'host-service.json').exists())
            with patch.dict(os.environ, environment):
                self.assertIn('error', self.handoff(store, registry, None))  # Exclusive registration survives refusal.

    def test_service_log_is_private_bounded_and_refuses_links(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory)/(B+'.service.log')
            log.write_bytes(b'x'*(host.SERVICE_LOG_LIMIT+1))
            os.close(host.service_log(directory, B, append=True))
            self.assertEqual(log.stat().st_size, 0)
            log.unlink()
            log.symlink_to(Path(directory)/'elsewhere')
            with self.assertRaises(OSError):
                host.service_log(directory, B)
            self.assertFalse((Path(directory)/'elsewhere').exists())

    def test_local_service_launcher_does_not_require_ssh(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            executable = Path(directory)/'python3'
            executable.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            executable.chmod(0o700)
            launcher = (ROOT/'bin/cx').read_text()
            function = launcher[launcher.index('run_with_watch() {'):launcher.index('\nrequire_docker()')]
            result = host.subprocess.run(['/bin/bash', '-c', function+'\nrun_with_watch run --rm image'], env=dict(PATH=directory, CX_ROOT=str(ROOT), CX_WORKFLOW_HOST_STORE='/mapped', LEGACY_ACCOUNT='false'), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('cx-workflow-host.py', result.stdout)
            self.assertNotIn('cx-watch-launch.py', result.stdout)


class RevisionHostTests(unittest.TestCase):
    def test_host_batch_restart_and_stopped_views(self):
        root = self.root/'workflows'
        directory = root/'batches'/C
        directory.mkdir(parents=True)
        (root/A).mkdir()
        child = dict(id=A, batchId=C, status='running', brief=dict(task='issue', github=dict(issue=17)))
        (root/A/'state.json').write_text(json.dumps(child))
        batch = dict(id=C, status='running', plan=[dict(issue=17, workflowId=A, outcome='running'),
                                                  dict(issue=18, outcome='pending')])
        def launch(argv, **options):
            self.assertEqual(argv[1:], ['workflows', 'issue', '17', '--restart', '--authorize'])
            self.assertTrue(options['start_new_session'])
            batch['service'] = 'cx-123-45/' + options['env']['CX_HOST_BATCH_INSTANCE']
            (directory/'state.json').write_text(json.dumps(batch))
            os.write(options['stdout'].fileno(), ('Batch '+C+'\n').encode())
            return SimpleNamespace(poll=lambda: None)

        def start():
            return host.background_batch(self.root, self.root, 'issue', ['17', '--restart', '--authorize'])

        with patch.object(host.subprocess, 'Popen', side_effect=launch) as launched, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            with (directory/'consumer.lock').open('w') as lock:
                host.fcntl.flock(lock, host.fcntl.LOCK_EX)
                with patch.dict(os.environ, CX_WORKFLOW_FOLDERS='/projects/my libs\n/data'):
                    self.assertEqual(start(), 0)
                self.assertEqual(json.loads(output.getvalue())['id'], C)
                saved = self.root/'workflow-folders'/C  # For every later start. No container can write here.
                self.assertEqual((saved.read_text(), saved.stat().st_mode & 0o777, saved.parent.stat().st_mode & 0o777), ('/projects/my libs\n/data\n', 0o600, 0o700))
                from cx_workflows import save_folders
                save_folders(self.root, C, '/other')  # Whoever takes the batch over later
                self.assertEqual(saved.read_text(), '/projects/my libs\n/data\n')
                self.assertEqual(host.batch_snapshot(self.root, C)['status'], 'running')
            with self.assertRaisesRegex(ValueError, 'startup unconfirmed.*--resume '+C):
                start()
            self.assertEqual(launched.call_count, 2)
        for operation in ('list', 'watch'):
            for selection in ('', C):
                with patch('sys.stdout', new_callable=io.StringIO) as output:
                    host.view(operation, self.root, 'false', 'false', '', selection)
                    self.assertIn('stopped', output.getvalue())
                    self.assertIn('--resume '+C, output.getvalue())
                    self.assertNotIn('running', output.getvalue())
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root)), \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            host.control(self.registry, 'status', C[:8])
            self.assertEqual(json.loads(output.getvalue())['issues'][0]['outcome'], 'stopped')
            output.seek(0)
            output.truncate()
            (root/'batches'/C/'events.jsonl').write_text('{}\n')
            host.control(self.registry, 'events', C[:8])
            self.assertEqual(output.getvalue(), '{}\n')
        self.assertEqual(json.loads((root/A/'state.json').read_text()), child)
        # Right after an answer, only the issue itself says that it goes on. A restart of the queue must not interrupt it.
        saved = (root/'batches'/C/'state.json').read_text()
        batch = json.loads(saved)
        batch['plan'][0]['outcome'] = 'pending'
        (root/'batches'/C/'state.json').write_text(json.dumps(batch))
        for status, working in (('ready', True), ('waiting', True), ('blocked', False), ('completed', False)):
            (root/A/'state.json').write_text(json.dumps(dict(child, status=status)))
            self.assertEqual((status, host.batch_snapshot(self.root, C)['issues'][0]['working']), (status, working))
        (root/A/'state.json').write_text(json.dumps(dict(child, status='ready', batchId=C, batchContinue=True)))  # It only waits for its place.
        self.assertIs(host.batch_snapshot(self.root, C)['issues'][0]['working'], False)
        (root/'batches'/C/'state.json').write_text(saved)
        (root/A/'state.json').write_text(json.dumps(dict(child, active=dict(id=B))))
        interrupted = host.batch_snapshot(self.root, C)
        self.assertEqual(interrupted['nextCommand'], 'cx workflows recover '+A+' --reconciled')
        self.assertNotIn('resume', interrupted)

    def test_why_an_issue_waits(self):
        directory = self.root/'workflows/batches'/C
        directory.mkdir(parents=True)

        def rows(*plan, status='finished', **values):
            batch = dict(id=C, status=status, brief=dict(repository='/workspace/main/v2/app'), plan=[dict(dict(dependencies=[], overlaps=[], workflowId=None), issue=number, outcome=outcome, **more) for number, outcome, more in plan], **values)
            (directory/'state.json').write_text(json.dumps(batch))
            snapshot = host.batch_snapshot(self.root, C)
            return snapshot['status'], [(row['issue'], row['outcome'], row['reason']) for row in snapshot['issues']]
        wait = lambda number, *others: (number, 'skipped', dict(unmerged=list(others), dependencies=list(others)))
        # The batch takes them back by itself, so nothing is lost. The owner sees that.
        self.assertEqual(rows((1, 'blocked', {}), wait(2, 1), wait(3, 2), wait(4, 1, 2), (5, 'merged', {})),
                         ('waiting', [(1, 'blocked', ''), (2, 'pending', 'waits for #1, which has a question'), (3, 'pending', 'waits for #2'), (4, 'pending', 'waits for #1, #2'), (5, 'merged', '')]))
        self.assertEqual(rows((1, 'paused', {}), wait(2, 1))[1][1], (2, 'pending', 'waits for #1, which is paused'))
        self.assertEqual(rows((1, 'needs-recovery', {}), wait(2, 1))[1][1], (2, 'pending', 'waits for #1, which was interrupted'))
        # These cannot start any more.
        self.assertEqual(rows((1, 'failed', {}), wait(2, 1), wait(3, 2), (4, 'completed', {}), wait(5, 4), (6, 'skipped', dict(reason='token budget reached'))),
                         ('finished', [(1, 'failed', ''), (2, 'skipped', 'unmerged #1'), (3, 'skipped', 'unmerged #2'), (4, 'completed', ''), (5, 'skipped', 'unmerged #4'), (6, 'skipped', 'token budget reached')]))
        self.assertEqual(rows(wait(1, 2), wait(2, 1))[1], [(1, 'skipped', 'unmerged #2'), (2, 'skipped', 'unmerged #1')])
        # Open issues outside of the queue
        outside = lambda *names, **more: (7, 'pending', dict(missing=[8], outside=[dict(name=name) for name in names] + ([dict(name=more['hidden'], hidden=True)] if more else [])))
        why = lambda row, **values: rows(row, status='running', **dict(dict(supervised=True), **values))[1][0][2]
        self.assertEqual(why(outside('#8')), 'waits for #8, which is still open and not part of this queue')
        self.assertEqual(why(outside('#8', 'me/api#2')), 'waits for #8, me/api#2, which are still open and not part of this queue')
        self.assertEqual(why(outside(hidden='me/x#1')), 'waits for me/x#1, which CX cannot see. Give the GitHub token access to that repository, or take it out of the issue')
        needs = lambda name, **more: (7, 'pending', dict(commits=[1], outside=[dict(name=name, check='before', commit='abcdef1', pull=80, **more)]))
        self.assertEqual(why(needs('#35')), 'waits for #35, which is not merged yet and not part of this queue. The check before needs its commit abcdef1')
        self.assertIn('Pull request 80 is closed, but the commit is not in the default branch', why(needs('#35', closed=True)))
        self.assertEqual(why((7, 'pending', dict(commits=[1]))), 'CX checks whether the issues that it depends on are closed')
        self.assertEqual(why((7, 'pending', dict(missing=[8]))), 'CX checks whether the issues that it depends on are closed')
        self.assertEqual((why(outside()), why(outside('#8'), supervised=False)), ('', ''))
        self.assertEqual(why(outside('#8'), supervised=False, stopped=True), 'waits for #8, which is still open and not part of this queue. This queue is not supervised any more. Hand it over again, so that the issue can start then')
        # An issue whose start failed because of GitHub wants a place as well. Otherwise it would never get one.
        ready = lambda *plan, **values: [row['ready'] for row in (rows(*plan, status='running', **values), host.batch_snapshot(self.root, C))[1]['issues']]
        self.assertEqual(ready((1, 'pending', {}), (2, 'pending', dict(retryAt=5)), (3, 'pending', dict(dependencies=[1])), (4, 'pending', dict(parked=True)), (5, 'running', {}), wait(6, 1), outside('#8'), supervised=True), [True, True, False, False, False, False, False])
        snapshot = lambda **values: [(rows((1, 'pending', {}), **values), host.batch_snapshot(self.root, C))[1][name] for name in ('places', 'max')]
        self.assertEqual((snapshot(parallel=True, max=5), snapshot(parallel=True, max=5, places=0), snapshot(max=5)), ([None, 5], [0, 5], [None, 1]))
        # An issue that waits shows the limits that it will get.
        rows((1, 'pending', {}), (2, 'pending', {}), shared=['--limits=standard', '--limits=marathon', '--limits-for=2=extended', '--limits-for=x', '--project=/p'])
        self.assertEqual([row['tier'] for row in host.batch_snapshot(self.root, C)['issues']], ['marathon', 'extended'])
        rows((1, 'pending', {}))
        self.assertEqual(host.batch_snapshot(self.root, C)['issues'][0]['tier'], 'standard')

    def test_restarted_batch_preserves_child_inspection(self):
        root = self.root/'workflows'
        (root/'batches'/C).mkdir(parents=True)
        identity = dict(workflowContext=self.registry.name, account='work', platform='codex',
                        selectedPlatform='codex', authMode='subscription')
        brief = dict(repository='/workspace/main', github=dict(issue=17, repository='org/example'))
        batch = dict(id=C, identity=identity, brief=brief, github=brief['github'],
                     plan=[dict(issue=17, workflowId=B), dict(issue=18)])
        (root/'batches'/C/'state.json').write_text(json.dumps(batch))
        child = dict(id=A, batchId=C, identity=identity, brief=brief, status='cancelled')
        for state in (child, dict(child, id=B, restartOf=A, status='completed')):
            directory = root/state['id']
            directory.mkdir()
            (directory/'state.json').write_text(json.dumps(state))
            (directory/'events.jsonl').write_text(state['id'])
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root)):
            for value in (A, A[:8]):
                with patch('sys.stdout', new_callable=io.StringIO) as output:
                    self.assertEqual(host.control(self.registry, 'status', value), 0)
                    self.assertEqual(json.loads(output.getvalue())['status'], 'cancelled')
                with patch('sys.stdout', new_callable=io.StringIO) as output:
                    self.assertEqual(host.control(self.registry, 'events', value), 0)
                    self.assertEqual(output.getvalue(), A)
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                host.control(self.registry, 'cancel', A)
            batch['plan'][0]['issue'] = 19
            (root/'batches'/C/'state.json').write_text(json.dumps(batch))
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                host.control(self.registry, 'status', A)

    def test_batch_child_controls_preserve_shared_launcher(self):
        root = self.root/'workflows'
        (root/A).mkdir()
        (root/'batches'/C).mkdir(parents=True)
        identity = dict(workflowContext=self.registry.name, account='work', platform='codex',
                        selectedPlatform='codex', authMode='subscription')
        brief = dict(repository='/workspace/main', github=dict(issue=17, repository='org/example'))
        child = dict(id=A, batchId=C, identity=identity, brief=brief, status='completed')
        batch = dict(id=C, identity=identity, brief=brief, github=brief['github'],
                     service='cx-123-45/'+'a'*32, plan=[dict(issue=17, workflowId=A), dict(issue=18, workflowId=B)])
        (root/A/'state.json').write_text(json.dumps(child))
        (root/A/'events.jsonl').write_text('event')
        record = root/'batches'/C/'state.json'
        record.write_text(json.dumps(batch))
        commands = []
        def fake(command, **kwargs):
            if command[1] == 'inspect':
                if '.Mounts' in command[3]:
                    return SimpleNamespace(returncode=0, stdout=json.dumps(str(self.root)))
                return SimpleNamespace(returncode=0, stdout=instance+' '+running+' '+'e'*64)
            commands.append(command)
            return SimpleNamespace(returncode=0, stdout=json.dumps(dict(id=A, status='paused' if 'revise' in command else 'cancelled', revision=2)))
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root), CX_WORKFLOW_HOST_PROJECT='/project'), \
                patch.object(host.subprocess, 'run', side_effect=fake), patch.object(host.subprocess, 'call', side_effect=commands.append), \
                patch('sys.stdout', new_callable=io.StringIO):
            instance = 'a'*32
            for running in ('true','false'):
                commands.clear()
                for op in ('status','events','cancel','revise','recover','cleanup'):
                    host.control(self.registry, op, A, reconciled=True, revision_options=['--brief',str(self.file),'--authorize'])
                self.assertEqual(len(commands), 4 if running == 'true' else 2)
                for command in commands:
                    self.assertIn(A, command)
                    self.assertIn(C, command)
                    self.assertNotIn(B, command)
                    if running == 'true':
                        self.assertEqual(command[:2], ['docker','exec'])
                        self.assertIn('e'*64, command)
                    else:
                        self.assertEqual(command[1:7], ['--cx-batch-control','/project','codex','work',C,'stopped'])
            child.update(status='paused', runLimitPause='ready')
            (root/A/'state.json').write_text(json.dumps(child))
            with self.assertRaisesRegex(ValueError, 'issues --resume '+C):
                host.control(self.registry, 'resume', A)
            host.control(self.registry, 'resume', A, fresh_checks=True)
            self.assertEqual(commands[-1][1:], ['--cx-batch-control','/project','codex','work',C,'stopped',
                                              'resume',A,'--fresh-checks'])
            child.update(status='needs-recovery', active=dict(id=B), sessionContainer=batch['service'])
            (root/A/'state.json').write_text(json.dumps(child))
            def control(command, timeout=None):
                proof = root/A/command[6]
                self.assertEqual(json.loads(proof.read_text()), dict(service=batch['service'], workflow=A, batch=C, action=B))
                commands.append(command)
                return SimpleNamespace(stdout='')
            with patch.object(host, 'run_control', side_effect=control), patch.object(host.subprocess, 'check_output', return_value=b'') as live:
                for gone in (False, True):
                    with patch.object(host, 'missing_container', return_value=gone):
                        host.control(self.registry, 'recover', A, reconciled=True)
                        self.assertFalse((root/A/commands[-1][6]).exists())
                live.return_value = b'container'
                with self.assertRaisesRegex(ValueError, 'still running'):
                    host.control(self.registry, 'recover', A, reconciled=True)
            instance = 'b'*32
            with self.assertRaisesRegex(ValueError, 'service identity'):
                host.control(self.registry, 'cancel', A)
            for changes in (dict(identity=dict(identity, account='other')), dict(plan=[]),
                            dict(identity=dict(identity, workflowContext='other'))):
                record.write_text(json.dumps(dict(batch, **changes)))
                with self.assertRaisesRegex(ValueError, 'mismatch'):
                    host.control(self.registry, 'cancel', A)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='cx revision 計画 ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.registry = self.root/'workflows'/('a'*64)
        self.registry.mkdir(parents=True, mode=0o700)
        profile = self.root/'profiles/codex/work'
        profile.mkdir(parents=True, mode=0o700)
        (profile/'home').mkdir(mode=0o700)
        self.auth = profile/'auth-mode'
        self.auth.write_text('subscription\n');self.auth.chmod(0o600)
        environment = patch.dict(os.environ, CX_DATA_HOME=str(self.root), CX_WORKFLOW_CONTEXT='a'*64, CX_AGENT='codex', CX_ACCOUNT='work', CX_SELECTED_PROFILE=str(profile), CX_WORKFLOW_PROJECTION_DIR=str(self.registry))
        environment.start();self.addCleanup(environment.stop)
        self.selected = host.revision_selection(self.registry)
        (self.registry/(B+'.service.json')).write_text(json.dumps(dict(id=B, instance='b'*32, container='cx-workflow-'+'b'*32, selected=self.selected)))
        (self.registry/(B+'.service.json')).chmod(0o600)
        self.file = self.root/'修正 brief.json'
        self.file.write_text('{"objective":"Reviewed bytes"}')
        self.preview = dict(id=B, selected=self.selected, instance='b'*32, boot=A, revision=1, currentDigest='c'*64, candidateDigest='d'*64, changes=[dict(field='objective', before='Old', after='Reviewed bytes')])

    def fake(self, command, **kwargs):
        if command[1] == 'inspect':
            return SimpleNamespace(returncode=0, stdout='e'*64+' '+'b'*32+' true')
        self.assertEqual(command[:4], ['docker', 'exec', '-i', 'e'*64])
        self.assertEqual(command[-3:-1], ['revision-ui', B])
        self.payload = json.loads(kwargs['input'])
        return SimpleNamespace(returncode=0, stdout=json.dumps(self.preview if command[-1] == 'preview' else dict(id=B, revision=2)))

    def snapshot(self):
        with patch.object(host.subprocess, 'run', side_effect=self.fake):
            return host.revision_ui(self.registry, B, dict(op='preview', path=str(self.file)))

    def apply(self, snapshot):
        return dict(op='apply', candidate=snapshot['candidate'], binding=snapshot['binding'], authorize=True, **{key: snapshot['preview'][key] for key in ('boot', 'revision', 'currentDigest', 'candidateDigest')})

    def test_host_local_unicode_snapshot_apply_never_reopens_file_or_uses_ssh(self):
        snapshot = self.snapshot()
        self.file.write_text('{"objective":"Replaced after review"}')
        with patch.object(host.subprocess, 'run', side_effect=self.fake) as run:
            result = host.revision_ui(self.registry, B, self.apply(snapshot))
        self.assertEqual(result['revision'], 2)
        self.assertEqual(result['id'], B)
        self.assertEqual(self.payload['candidate'], snapshot['candidate'])
        self.assertNotIn('Replaced', self.payload['candidate'])
        self.assertEqual([call.args[0][0] for call in run.call_args_list], ['docker', 'docker'])
        self.assertNotIn(str(self.file), str(run.call_args_list))

    def test_launcher_home_and_menu_account_selection_use_same_nonsecret_metadata(self):
        profile = self.root/'profiles/codex/work'
        with patch.dict(os.environ, CX_SELECTED_PROFILE=str(profile/'home')):
            self.assertEqual(host.revision_selection(self.registry), self.selected)
            snapshot = self.snapshot()
        with patch.object(host.subprocess, 'run', side_effect=self.fake):
            self.assertEqual(host.revision_ui(self.registry, B, self.apply(snapshot))['revision'], 2)

    def test_answer_continues_the_same_workflow_or_its_batch(self):
        root, batch = self.root/'workflows'/A, self.root/'workflows'/'batches'/C
        root.mkdir()
        batch.mkdir(parents=True)
        words = 'Is "Refs #34" enough, ' + 'or do you need more? '*30
        state = dict(id=A, status='blocked', revision=3, error=words, question=dict(number=5, text=words), brief=dict(task='issue-34', decisions=['Keep it small'], actions=['implement']))
        save = lambda **changes: (root/'state.json').write_text(json.dumps(dict(state, **changes)))
        given = []

        def control(registry, operation, workflow, answered=None):
            given.append((operation, workflow, json.loads(answered[0]), answered[1]))
            if isinstance(outcome, Exception):
                raise outcome
            return dict(outcome)
        def give(*options, words='Yes,\nit is.\x1b[0m'):
            with patch.object(host.sys, 'stdin', SimpleNamespace(buffer=io.BytesIO(words.encode()))):
                return host.answer(self.registry, A, ['--text-stdin', '--authorize', *options])
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root), CX_WORKFLOW_HOST_PROJECT='/project'), \
                patch.object(host, 'control', side_effect=control), patch.object(host.time, 'sleep'):
            save()
            outcome = dict(revision=4, status='paused')
            self.assertEqual(give('/project', '--question', '5'), dict(id=A, revision=4, continues=True))
            operation, workflow, brief, question = given.pop()
            self.assertEqual((operation, workflow, question['id'], question['revision']), ('revise', A, '5', 3))
            self.assertEqual(brief['actions'], ['implement'])
            self.assertEqual(brief['decisions'][0], 'Keep it small')
            self.assertEqual(brief['decisions'][1], 'Question: '+words.strip()+' Answer of the owner: Yes, it is. [0m')
            # A review may accept a gap only on the word of the owner.
            give('/project', '--question', '5', '--by-assistant', words='It is complete.')
            self.assertTrue(given.pop()[2]['decisions'][1].endswith(' Decision of an assistant, not of the owner: It is complete.'))
            # Too late, no question, or one that needs more than words. Nothing is sent.
            other = lambda text, **values: dict(question=dict(number=5, text=text, **values))
            for options, changes, reason in [
                    (['--question', '4'], {}, 'no longer open'), ([], dict(status='paused'), 'no longer open'),
                    ([], other('Approve sensitive paths ["a.key"]? Add to'), 'Words are not enough'),
                    ([], other('Correction round limit reached (3 used, limit 3)'), 'Words are not enough'),
                    ([], dict(github=dict(intent=dict(kind='push'))), 'Words are not enough'),
                    ([], dict(brief=dict(state['brief'], scope=['x'*32700])), 'no room')]:
                save(**changes)
                with self.subTest(reason=reason, changes=str(changes)[:60]), self.assertRaisesRegex(ValueError, reason):
                    give(*options)
            # The files that a question names can be approved, exactly these and only with this option.
            asked = 'Approve sensitive paths ["deploy/a.key","b secret.js"]? Add to approvedSensitivePaths in the brief and run cx workflows revise'
            approve = lambda *options: host.answer(self.registry, A, ['--approve-files', '--authorize', *options])
            save(**other(asked, files=['deploy/a.key', 'b  secret.js']), brief=dict(state['brief'], approvedSensitivePaths=['old.key']))
            with self.assertRaisesRegex(ValueError, 'approve the files with --approve-files'):
                give()
            outcome = dict(revision=4, status='paused')
            self.assertEqual(approve('/project', '--question', '5'), dict(id=A, revision=4, files=['deploy/a.key', 'b  secret.js'], continues=True))  # Exactly the names that CX has saved, and not those in the words
            brief = given.pop()[2]
            self.assertEqual((brief['approvedSensitivePaths'], brief['decisions']), (['old.key', 'deploy/a.key', 'b  secret.js'], ['Keep it small']))
            shown = open_question(json.loads((root/'state.json').read_text()))
            self.assertEqual((shown['answerable'], shown['text'][:23], shown['plain'][:32]), (False, 'Approve sensitive paths', 'CX treats these files as sensitiv'[:32]))
            for changes in (other(words), other(asked), dict(other(asked, files=['a.key']), github=dict(intent=dict(kind='push'))), other(asked, files=[1]), other(asked, files=[])):
                save(**changes)
                with self.subTest(changes=str(changes)[:80]), self.assertRaisesRegex(ValueError, 'does not ask for files'):
                    approve()
            save()
            for text, reason in (('', '1 to 8000'), (' \n ', '1 to 8000'), ('x'*8001, '1 to 8000'),
                                 ('Keep the password: field', 'looks like a token'), ('Send a bearer token.', 'looks like a token')):
                with self.assertRaisesRegex(ValueError, reason):
                    give(words=text)
            with self.assertRaises(SystemExit), patch('sys.stderr', new_callable=io.StringIO):
                host.answer(self.registry, A, ['--text', 'yes'])  # Without --authorize
            self.assertEqual(given, [])
            # Somebody else was faster. An older container does not check that itself.
            outcome = dict(revision=5, status='paused')
            with self.assertRaisesRegex(ValueError, 'at the same time'):
                give()
            for outcome, reason in ((ValueError(host.STOPPED_REVISION), 'recover '+A+' --reconciled'),
                                    (ValueError(host.MISSING), 'container missing. It cannot continue.*cx workflows remove ID')):
                with self.assertRaisesRegex(ValueError, reason):
                    give()
            # A running batch takes the issue back. An older one has to end first.
            save(batchId=C, batchContinue=True)
            batch_state = lambda status: (batch/'state.json').write_text(json.dumps(dict(id=C, status=status)))
            batch_state('running')
            outcome = dict(revision=4, status='paused', continues=True)
            looks = []
            def alive(*_):
                looks.append(1)
                if len(looks) == 3:
                    save(batchId=C)
                return True
            with patch.object(host, 'scheduler_alive', side_effect=alive), patch.object(host.subprocess, 'run') as run:
                self.assertEqual(give(), dict(id=A, revision=4, continues=True))
                self.assertEqual(len(looks), 3)
                save(batchId=C, batchContinue=True)
                with patch.object(host.time, 'monotonic', side_effect=range(0, 1000, 10)):
                    self.assertEqual(give(), dict(id=A, revision=4, continues=True, queued=True))
                outcome = dict(revision=4, status='paused')
                result = give()
                self.assertEqual((result['continues'], result['next']), (False, host.resume_command(C)))
                run.assert_not_called()
            # Nobody runs the batch any more, also when it ended in this moment.
            outcome = dict(revision=4, status='paused', continues=True)
            def start(command, **_):
                started.append(command)
                save(batchId=C)
            for lives in ([False], [True, False]):
                started = []
                batch_state('finished')
                save(batchId=C, batchContinue=True)
                with patch.object(host, 'scheduler_alive', side_effect=lives), patch.object(host.subprocess, 'run', side_effect=start):
                    self.assertEqual(give(), dict(id=A, revision=4, continues=True))
                self.assertEqual(started[0][1:], ['workflows', 'issues', '--resume', C, '--project', '/project', '--authorize', '--background', '--answered'])
            # The start failed, or the owner stopped the batch. Then only the owner starts it again.
            for status, calls in (('finished', 1), ('stopped', 0), ('running', 0)):
                batch_state(status)
                save(batchId=C, batchContinue=True)
                with patch.object(host, 'scheduler_alive', return_value=False), patch.object(host.subprocess, 'run') as run:
                    self.assertEqual(give()['next'], host.resume_command(C))
                self.assertEqual(run.call_count, calls)

    def test_answer_before_the_plan_in_an_older_container(self):
        root = self.root/'workflows'/A
        root.mkdir()
        (root/'state.json').write_text(json.dumps(dict(id=A, status='blocked', revision=1, error='Which output?', brief=dict(scope=[], acceptance=[], decisions=[]))))
        given = []

        def control(*_, answered=None):
            given.append(json.loads(answered[0]))
            if not given[-1]['scope']:
                raise ValueError('Workflow control failed: cx-workflow: '+host.OLDER_PLAN)
            return dict(revision=2, status='paused')
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root)), patch.object(host, 'control', side_effect=control):
            self.assertTrue(host.answer(self.registry, A, ['--text', 'stdout', '--authorize'])['continues'])
        self.assertEqual([brief['scope'] for brief in given], [[], ['As described in the issue']])

    def test_the_open_question_is_the_current_one(self):
        from cx_workflows import open_question, workflow_summary
        state = dict(id=A, status='blocked', revision=2, brief=dict(task='issue-1', decisions=[]))
        self.assertIsNone(open_question(dict(state, status='paused')))
        new = open_question(dict(state, question=dict(number=4, text='New?'), error='Old?'))
        looked = lambda value: open_question(dict(state, question=dict(number=4, text='New?', states=value))).get('states')
        self.assertEqual(looked(dict(at='2027-01-01T06:36Z', states=['a/b#1: issue, open', 5, 'x\n' + 'y' * 900])), dict(at='2027-01-01T06:36Z', states=['a/b#1: issue, open', ('x' + 'y' * 900)[:400]]))
        for odd in (None, [], dict(at='now', states=['x']), dict(at='2027-01-01T06:36Z', states='x')):
            self.assertIsNone(looked(odd))
        self.assertEqual(new, dict(id='4', revision=2, text='New?', answerable=True))
        # Without the number, an answered reason is recognized. Otherwise both are shown.
        old = dict(state, error='Old question?', decisions='Scope change needed?')
        self.assertEqual(open_question(dict(old, brief=dict(decisions=['Question: Old question? Answer of the owner: x'])))['text'], 'Scope change needed?')
        self.assertEqual(open_question(old)['text'], 'Old question? Last decision: Scope change needed?')
        self.assertEqual(open_question(dict(old, revision=1))['text'], 'Old question?')
        self.assertFalse(open_question(dict(old, decisions='Approve sensitive paths ["a"]?'))['answerable'])
        self.assertNotEqual(open_question(old)['id'], open_question(dict(old, decisions='Other?'))['id'])
        self.assertTrue(open_question(dict(state, error='x '*3000))['text'].endswith('…'))
        queued = workflow_summary(dict(state, status='paused', batchId=C, batchContinue=True), 'demo')
        self.assertEqual((queued['state'], queued['queued'], queued['batch']), ('paused', True, C))
        self.assertNotIn('queued', workflow_summary(dict(state, status='paused'), 'demo'))

    def test_a_session_starts_a_queue_of_its_own_project(self):
        arguments = ['docker', 'run', '--mount', 'type=bind,src=/somewhere,dst=/workspace/main/x', '--mount', 'type=bind,src=/projects/my app,dst=/workspace/main', '--env', 'CX_AGENT=claude', '--env', 'CX_ACCOUNT=smoke']
        for name in ('CX_AGENT', 'CX_ACCOUNT', 'CX_DATA_HOME', 'CX_GH_TOKEN_FILE'):  # A conversation that the bot starts has none of them here.
            os.environ.pop(name, None)
        calls, logins = [], []

        def run(command, **options):
            policy = command[command.index('--policy') + 1] if '--policy' in command else None
            calls.append((command[1:], policy and (Path(policy).read_text(), Path(policy).stat().st_mode & 0o777)))
            logins.append(options['env'].get('CX_GH_TOKEN_FILE'))
            return SimpleNamespace(returncode=code, stdout='{"id":"x"}\n', stderr='cx: The board has no open issue\n')
        ask = lambda op, *given, **values: host.supervision_request(arguments, dict(op=op, arguments=list(given), **values))
        code = 0
        with patch.object(host.subprocess, 'run', side_effect=run):
            self.assertEqual(ask('supervise', '--decide', '--board', 'https://github.com/users/me/projects/4', '#7', '--max-active', '2', '--authorize', '--', '--max-rounds', '20', policy='guidance = "x"'), dict(output='{"id":"x"}\n'))
            command, policy = calls.pop()
            self.assertEqual(command[:12], ['workflows', 'supervise', '--decide', '--board', 'https://github.com/users/me/projects/4', '#7', '--max-active', '2', '--authorize', '--project', '/projects/my app', '--from-session'])
            self.assertEqual((command[13:16], command[-2:], policy), (['claude', '--account', 'smoke'], ['--', '--max-rounds=20'], ('guidance = "x"', 0o600)))
            # The container of the queue needs the login of the session, and only its mount says for sure which one that is.
            mounted = [*arguments, '--mount', 'type=bind,src=/home/me/my token,dst=/cx-github-token,readonly']
            host.supervision_request(mounted, dict(op='supervise', arguments=['7', '--authorize']))
            calls.pop()
            self.assertEqual(logins, [None, '/home/me/my token'])
            with self.assertRaisesRegex(ValueError, 'account of this session are unknown'):
                host.supervision_request(arguments[:6], dict(op='supervise', arguments=['7', '--authorize']))
            ask('supervision-status', A, '--json')
            self.assertEqual(calls.pop()[0], ['workflows', 'supervision-status', A, '--json', '--of-project', '/projects/my app'])
            ask('supervise', '7', '--authorize', session=A)
            self.assertEqual(calls.pop()[0][-6:], ['--session', 'claude:' + A, '--cli', 'claude', '--account', 'smoke'])
            ask('supervise', A, '--stop', session=B)
            self.assertEqual(calls.pop()[0], ['workflows', 'supervise', A, '--stop', '--project', '/projects/my app', '--from-session'])
            # An answer that waits for other issues. Its words travel in a private file, because they can be long.
            def saved(command, **options):
                calls.append((command[1:], (Path(command[command.index('--text-file') + 1]).read_text(), Path(command[command.index('--text-file') + 1]).stat().st_mode & 0o777)))
                return SimpleNamespace(returncode=0, stdout='{}', stderr='')
            with patch.object(host.subprocess, 'run', side_effect=saved):
                ask('supervise', A, '--answer', '38', '--after', 'me/backend#62,#85', text='Repeat it. --stop\nNow.', session=B)
            command, text = calls.pop()
            self.assertEqual((command[:9], text), (['workflows', 'supervise', A, '--answer', '38', '--after', 'me/backend#62,#85', '--project', '/projects/my app'], ('Repeat it. --stop\nNow.', 0o600)))
            self.assertEqual((command[9:11], '--session' in command), (['--from-session', '--text-file'], False))
            for given, values in (([A, '--stop'], dict(text='x')), ([A, '--answer', '1', '--text-file', '/etc/passwd'], {}), ([A, '--answer', '1'], dict(text=5)), ([A, '--answer', '1'], dict(text='x' * 70000))):
                with self.subTest(given), self.assertRaises(ValueError):
                    ask('supervise', *given, **values)
            # Workers read what strangers write in issues. They cannot start or stop a queue on the computer.
            for changed, environment in ((arguments + ['image', '--cx-workflow-control'], {}), (arguments, dict(CX_HOST_BATCH_INSTANCE='a'*32))):
                with patch.dict(os.environ, environment), self.assertRaisesRegex(ValueError, 'cannot authorize owner controls'):
                    host.supervision_request(changed, dict(op='supervise', arguments=[A, '--stop']))
            # The session fixes the project and the account. Nothing else than a queue can be asked for.
            for given in (['7', '--project', '/other'], ['7', '--authorize', '--', '--project=/other'], ['7', '--', '--cli', 'claude'], ['7', '--', '--account=x'], ['7', '--policy', '/etc/passwd'], ['../x'], ['7', '--of-project', '/other'], ['--board']):
                with self.subTest(given=given), self.assertRaises(ValueError):
                    ask('supervise', *given)
            for request in (dict(arguments='7'), dict(arguments=[7]), dict(arguments=['7'], policy='x' * 70000)):
                with self.assertRaisesRegex(ValueError, 'Invalid supervision'):
                    host.supervision_request(arguments, dict(dict(op='supervise'), **request))
            with self.assertRaisesRegex(ValueError, 'project of this session'):
                host.supervision_request(arguments[:4], dict(op='supervise', arguments=['7']))
            self.assertEqual(calls, [])
            code = 1
            with self.assertRaisesRegex(ValueError, 'The board has no open issue'):
                ask('supervise', '--board', '4', '--authorize')

    def test_the_repository_of_a_session(self):
        """The session names a folder of its own. The computer finds it only inside what the session shares."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            for name in ('space/v2/my app', 'other libs/tool', 'file'):
                (root / name).mkdir(parents=True)
            (root / 'space/out').symlink_to(root / 'file')
            (root / 'notes.md').write_text('x')
            mount = lambda source, target: ['--mount', f'type=bind,src={root / source},dst={target}']
            arguments = ['docker', 'run', *mount('space', '/workspace/main'), *mount('notes.md', '/workspace/cx-external/notes.md'), *mount('other libs', '/workspace/cx-external/other_libs'),
                         '--mount', 'type=tmpfs,dst=/workspace/cx-external/other_libs/secret,tmpfs-mode=0555,readonly', '--mount', 'type=bind,src=/dev/null,dst=/workspace/main/.env,readonly',
                         '--env', 'CX_AGENT=codex', '--env', 'CX_ACCOUNT=work']
            calls = []

            def run(command, **options):
                calls.append((command[1:], options['env'].get('CX_WORKFLOW_FOLDERS')))
                return SimpleNamespace(returncode=0, stdout='', stderr='')
            ask = lambda place, *given: host.supervision_request(arguments, dict(op='supervise', arguments=list(given or ('7', '--authorize')), place=place))
            with patch.object(host.subprocess, 'run', side_effect=run), patch.dict(os.environ, CX_WORKFLOW_FOLDERS='/from/elsewhere'):
                for place, expected in (('/workspace/main/v2/my app', root / 'space/v2/my app'), ('/workspace/cx-external/other_libs/tool', root / 'other libs/tool'), ('/workspace/cx-external/other_libs', root / 'other libs')):
                    ask(place)
                    command, folders = calls.pop()
                    self.assertEqual(command[command.index('--repository') + 1], str(expected))
                    self.assertEqual((command[command.index('--project') + 1], folders), (str(root / 'space'), str(root / 'other libs')))
                for place in (None, '/workspace/main'):
                    ask(place)
                    self.assertNotIn('--repository', calls.pop()[0])
                ask('/workspace/main/v2/my app', A, '--stop')
                self.assertNotIn('--repository', calls.pop()[0])
                for place, reason in (('/etc', 'not in the opened folder'), ('/workspace/mainly', 'not in the opened folder'), ('/workspace/main/../..', 'Invalid folder'), ('/workspace/main/', 'Invalid folder'), ('/workspace/main/a\nb', 'Invalid folder'), (7, 'Invalid folder'),
                                      ('/workspace/main/missing', 'not in the opened folder'), ('/workspace/main/out', 'not in the opened folder'), ('/workspace/cx-external/notes.md', 'not in the opened folder'), ('/workspace/remote/app', 'on another computer')):
                    with self.subTest(place=place), self.assertRaisesRegex(ValueError, reason):
                        ask(place)
                self.assertEqual(calls, [])
                # For a queue that runs already, the current folder of the session does not count.
                for given in ((A, '--add', '45'), (A, '--retry', '58'), (A, '--restart'), (A, '--max-active', '2'), (A, '--authorize')):
                    ask('/workspace/remote/app', *given)
                    self.assertNotIn('--repository', calls.pop()[0])

    def test_a_session_cannot_reach_other_folders(self):
        """The launcher knows options for folders and accounts. A session can neither use them nor hide them in a value."""
        arguments = ['docker', 'run', '--mount', 'type=bind,src=/projects/app,dst=/workspace/main', '--env', 'CX_AGENT=codex', '--env', 'CX_ACCOUNT=work']
        calls = []

        def run(command, **options):
            calls.append(command[1:])
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        ask = lambda *given: host.supervision_request(arguments, dict(op='supervise', arguments=['7', '--authorize', *given]))
        with patch.object(host.subprocess, 'run', side_effect=run):
            for given in (['--add-dir', '/home/me'], ['--add-dir=/home/me'], ['--repository', '/x'], ['--project', '/x'], ['--account', 'x'], ['--cli', 'claude'], ['--background'], ['--resume', A], ['--supervised'], ['--places', '9'],
                          ['--check', 'x=y', '--add-dir', '/home/me'], ['/home/me'], ['8'], ['--parallel'], ['--no-merge=x'], ['--check'], ['--board', 'x'], ['--parent-target', '/x'], ['--', '--add-dir', '/x']):
                with self.subTest(given=given), self.assertRaisesRegex(ValueError, 'A session cannot use this option'):
                    ask('--', *given)
            for given in (['--add-dir', '/home/me'], ['--repository', '/x'], ['--places', '3'], ['--board', '--add-dir'], ['--check', '--add-dir', '--check', '/home/me'], ['--draft', '-x']):
                with self.subTest(given=given), self.assertRaises(ValueError):
                    ask(*given)
            self.assertEqual(calls, [])
            # A value that looks like an option stays a value.
            ask('--', '--check', '--add-dir', '--check', '/home/me', '--draft', '35=80', '--continue-drafts', '--skip-check', '7=x', '--owner', '{"closeIssue":false}')
            command = calls.pop()
            self.assertEqual(command[command.index('--')+1:], ['--check=--add-dir', '--check=/home/me', '--draft=35=80', '--continue-drafts', '--skip-check=7=x', '--owner={"closeIssue":false}'])
            ask('--share-limit', '--across-repositories', '--check-for', '7:unit=--add-dir /x')
            self.assertEqual(calls.pop()[4:8], ['--share-limit', '--across-repositories', '--check-for', '7:unit=--add-dir /x'])

    def test_the_socket_answers_a_session(self):
        with tempfile.TemporaryDirectory() as folder:
            server = host.Server(folder + '/s', host.Handler)
            server.arguments = []
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                script = "const s=require(process.argv[1]);s.supervision('supervise',['7','--authorize'],'a = 1',undefined,'/workspace/main/x').then(x=>console.log('OK '+x),e=>console.log('NO '+e.message));"
                def session():
                    return subprocess.run(['node', '-e', script, str(ROOT/'container/cx-workflow-sessions.cjs')], capture_output=True, text=True, timeout=20, env=dict(os.environ, CX_WORKFLOW_HOST_SOCKET=folder + '/s')).stdout.strip()
                with patch.object(host, 'supervision_request', side_effect=lambda _, request: dict(output=json.dumps([request['arguments'], request['policy'], request.get('place')]))):
                    self.assertEqual(session(), 'OK [["7", "--authorize"], "a = 1", "/workspace/main/x"]')
                with patch.object(host, 'supervision_request', side_effect=ValueError('Give issue numbers')):
                    self.assertEqual(session(), 'NO Give issue numbers')
                # While a long queue starts, others are answered, and the session can end.
                slow, started = threading.Event(), threading.Event()
                def answer(_, request):
                    if request['policy'] is None:
                        started.set()
                        slow.wait(20)
                    return dict(output='x')
                with patch.object(host, 'supervision_request', side_effect=answer):
                    first = socket.socket(socket.AF_UNIX)
                    first.connect(folder + '/s')
                    first.sendall(json.dumps(dict(op='supervise', arguments=['7'], policy=None)).encode() + b'\n')
                    self.assertTrue(started.wait(10))
                    self.assertEqual(session(), 'OK x')
                    slow.set()
                    self.assertEqual(json.loads(first.recv(100)), dict(output='x'))
                    first.close()
            finally:
                server.shutdown()
                server.server_close()

    def test_leftovers_are_looked_up_in_the_container_of_the_workflow(self):
        root = self.root/'workflows'/B
        root.mkdir()
        (root/'state.json').write_text(json.dumps(dict(id=B, status='blocked')))
        commands, running, failure = [], 'true', None

        def fake(command, **kwargs):
            commands.append(command)
            if command[1] == 'inspect':
                return SimpleNamespace(returncode=0, stdout='b'*32+' '+running, stderr='')
            if failure:
                return SimpleNamespace(returncode=1, stdout='', stderr='cx-workflow: '+failure)
            return SimpleNamespace(returncode=0, stdout='{"id":"x","found":1}\n', stderr='')

        def ask(*options):
            commands.clear()
            with patch.object(host.sys, 'argv', ['host', 'control', str(self.registry), 'leftovers', B, *options]), \
                    patch.object(host.subprocess, 'run', side_effect=fake), patch('sys.stdout', new_callable=io.StringIO) as output:
                host.main()
            return json.loads(output.getvalue())
        with patch.dict(os.environ, CX_WORKFLOW_HOST_STORE=str(self.root)):
            self.assertEqual(ask('/project')['found'], 1)
            self.assertEqual(commands[-1][-2:], ['leftovers', B])
            self.assertEqual(ask('--stop', '--authorize')['found'], 1)
            self.assertEqual(commands[-1][-4:], ['leftovers', B, '--stop', '--authorize'])
            for options in (['--stop'], ['--authorize']):
                with self.assertRaisesRegex(ValueError, '--stop --authorize'):
                    ask(*options)
                self.assertEqual(commands, [])
            failure = 'Unknown workflow command'  # The container still runs an older version.
            with self.assertRaisesRegex(ValueError, 'older CX version'):
                ask()
            failure = 'A step was interrupted. Inspect it'
            with self.assertRaisesRegex(ValueError, 'step was interrupted'):
                ask('--stop', '--authorize')
            running = 'false'  # Its processes ended with it.
            self.assertEqual(ask(), dict(id=B, status='blocked', service='stopped', processes=[], found=0))
            self.assertEqual(len(commands), 1)

    def test_the_list_names_base_and_newest_commit(self):
        from cx_workflows import workflow_summary
        state = dict(id=A, status='blocked', revision=2, base='a'*40, brief=dict(task='issue-1'))
        row = workflow_summary(state, 'demo')
        self.assertEqual((row['revision'], row['baseHead'], row['candidateHead']), (2, 'a'*40, None))
        self.assertIsNone(workflow_summary(dict(state, currentHead='a'*40), 'demo')['candidateHead'])
        self.assertEqual(workflow_summary(dict(state, currentHead='b'*40), 'demo')['candidateHead'], 'b'*40)
        self.assertEqual(workflow_summary(dict(id=A, status='paused', brief=dict(task='x')), 'demo')['baseHead'], None)

    def test_a_new_brief_between_steps(self):
        commands, answer = [], dict(id=B, revision=1, status='running', pending=True)
        def fake(command, **kwargs):
            commands.append(command)
            return SimpleNamespace(returncode=0, stdout='b'*32+' true '+'e'*64 if command[1] == 'inspect' else json.dumps(answer), stderr='')
        options = ['--brief', str(self.file), '--authorize']
        with patch.object(host.subprocess, 'run', side_effect=fake), patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(host.control(self.registry, 'revise', B, revision_options=[*options, '--between-steps']), 0)
            self.assertEqual(commands[-1][6:], ['revise', B, '--brief-stdin', '--authorize', '--between-steps'])
            self.assertIn('counts from the next step on', json.loads(output.getvalue())['message'])
            with self.assertRaisesRegex(ValueError, 'either --resume or --between-steps'):
                host.control(self.registry, 'revise', B, revision_options=[*options, '--between-steps', '--resume'])
            # It never sounds as if a brief had been taken that was not.
            answer = dict(id=B, revision=2, status='running')
            with self.assertRaisesRegex(ValueError, 'outcome unknown'):
                host.control(self.registry, 'revise', B, revision_options=options)

    def test_answer_goes_through_the_checked_revision(self):
        row = json.loads((self.registry/(B+'.service.json')).read_text())
        self.assertEqual(row['id'], B)
        commands = []
        def fake(command, **kwargs):
            commands.append((command, kwargs.get('input')))
            if command[1] == 'inspect':
                return SimpleNamespace(returncode=0, stdout='b'*32+' true '+'e'*64, stderr='')
            return SimpleNamespace(returncode=0, stdout=json.dumps(dict(id=B, revision=2, status='paused')), stderr='')
        with patch.object(host.subprocess, 'run', side_effect=fake), patch('sys.stdout', new_callable=io.StringIO) as output:
            result = host.control(self.registry, 'revise', B, answered=('{"brief":1}', dict(id='3', revision=1)))
        self.assertEqual(result, dict(revision=2, status='paused'))
        self.assertEqual(output.getvalue(), '')
        revise, resume = commands[-2:]
        self.assertEqual(revise[0][6:], ['revise', B, '--brief-stdin', '--authorize', '--expect-revision', '1', '--expect-question', '3', '--continue'])
        self.assertEqual(revise[1], '{"brief":1}')
        self.assertEqual(resume[0][-2:], ['--resume', B])

    def test_symlink_fifo_oversize_and_unselected_context_refuse(self):
        link = self.root/'link';link.symlink_to(self.file)
        fifo = self.root/'pipe';os.mkfifo(fifo)
        large = self.root/'large';large.write_bytes(b'x'*32769)
        for file in (link, fifo, large):
            with self.subTest(file=file.name), patch.object(host.subprocess, 'run', side_effect=self.fake) as run:
                with self.assertRaises((ValueError, OSError)):
                    host.revision_ui(self.registry, B, dict(op='preview', path=str(file)))
                self.assertEqual(run.call_count, 1)  # Inspect only, no runtime command.
        with patch.dict(os.environ, CX_WORKFLOW_CONTEXT='f'*64), patch.object(host.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                host.revision_ui(self.registry, B, dict(op='preview', path=str(self.file)))
            run.assert_not_called()

    def test_replaced_service_profile_and_missing_authorization_refuse_before_exec(self):
        snapshot = self.snapshot()
        for changed in (dict(binding={}), dict(authorize=False)):
            with patch.object(host.subprocess, 'run', side_effect=self.fake) as run:
                with self.assertRaises(ValueError):
                    host.revision_ui(self.registry, B, dict(self.apply(snapshot), **changed))
                self.assertEqual(run.call_count, 1)
        with patch.object(host.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='f'*64+' '+'b'*32+' true')) as run:
            with self.assertRaises(ValueError):
                host.revision_ui(self.registry, B, self.apply(snapshot))
            self.assertEqual(run.call_count, 1)
        self.auth.write_text('api-key\n')
        with patch.object(host.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                host.revision_ui(self.registry, B, self.apply(snapshot))
            run.assert_not_called()

    def test_successful_write_with_lost_reply_is_never_replayed(self):
        snapshot = self.snapshot()
        writes = []
        def lost(command, **kwargs):
            if command[1] == 'inspect':
                return self.fake(command, **kwargs)
            writes.append(json.loads(kwargs['input']))
            raise subprocess.TimeoutExpired(command, 30)
        with patch.object(host.subprocess, 'run', side_effect=lost) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                host.revision_ui(self.registry, B, self.apply(snapshot))
            self.assertEqual(run.call_count, 2)
        self.assertEqual(len(writes), 1)

    def test_template_export_is_explicit_create_only_and_private(self):
        target = self.root/'new template.json'
        def template(command, **kwargs):
            if command[1] == 'inspect':
                return self.fake(command, **kwargs)
            return SimpleNamespace(returncode=0, stdout=json.dumps(dict(id=B, brief=dict(objective='Private template'))))
        with patch.object(host.subprocess, 'run', side_effect=template):
            host.revision_ui(self.registry, B, dict(op='template', path=str(target)))
            with self.assertRaises(FileExistsError):
                host.revision_ui(self.registry, B, dict(op='template', path=str(target)))
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(target.read_text())['objective'], 'Private template')



class RemovalTests(unittest.TestCase):
    def setUp(self):
        import cx_delete as deletion
        self.delete = deletion
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base/'data'
        self.env = self.base/'environments'
        self.project = self.base/'project'
        self.store = self.env/('project-'+hashlib.sha256(os.fsencode(self.project)).hexdigest()[:16])
        self.store.mkdir(parents=True)
        (self.store/'workspace-path').write_text(str(self.project)+'\n')
        self.context = hashlib.sha256(os.fsencode(self.home)+b'\0'+os.fsencode(self.store)).hexdigest()
        self.registry = self.home/'workflows'/self.context
        self.registry.mkdir(parents=True)
        self.history = set()
        self.deleted = []
        self.calls = []
        self.db = {}
        self.docker = True
        self.container = False
        self.running = False
        self.repo = self.project/'nested'
        self.repo.mkdir(parents=True)
        self.git('init', '-q')
        self.git('commit', '--allow-empty', '-qm', 'initial')
        original = deletion.command

        def fake(*args):
            if args[0] == 'git':
                return original(*args)
            self.calls.append(args)
            if args[0] == deletion.CX:
                self.assertEqual(args[2], 'cleanup-claude')
                return SimpleNamespace(returncode=0)
            self.assertEqual(args[0], 'docker')
            if args[1] == 'stop':
                self.running = False
            if args[1] == 'inspect':
                if args[3] == '{{json .Config.Cmd}}':
                    return SimpleNamespace(returncode=0, stdout=json.dumps(['--cx-workflow-service', getattr(self,'service_owner',B)]))
                if not self.container:
                    return SimpleNamespace(returncode=1, stderr='Error: No such object: '+args[-1])
                return SimpleNamespace(returncode=0, stdout='b'*64+' '+'a'*32+' '+str(self.running).lower()+' '+json.dumps(str(self.store)))
            if args[1] == 'rm':
                self.container = False
            return SimpleNamespace(returncode=0 if self.docker else 1)

        def native(helper, agent, sid, check=False):
            if (agent, sid) not in self.history:
                self.assertTrue(check)
                return None
            ids = [sid, *self.db.get(sid, [])]
            if check:
                return dict(agent=agent, ids=ids)
            self.deleted.append(sid)
            self.history.difference_update((agent, i) for i in ids)
            return False

        def exchange(helper, op):
            self.assertEqual(op, 'cleanup')
            self.calls.append(('cleanup-claude',))

        for target, name, value in [(deletion, 'command', fake), (deletion.History, 'native', native),
                                    (deletion.History, 'exchange', exchange)]:
            hook = patch.object(target, name, value)
            hook.start()
            self.addCleanup(hook.stop)

    def git(self, *args, cwd=None, input=None):
        return subprocess.check_output(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'user.name=Fixture',
                                        '-c', 'user.email=test@example.com', *args], cwd=cwd or self.repo, text=True,
                                       input=input).strip()

    def workflow(self, wid=B, starter=A, child=C, agent='codex', **extra):
        root = self.store/'workflows'/wid
        root.mkdir(parents=True)
        (root/'consumer.flock').touch()
        state = dict(id=wid, status='completed', worktree='/cx-env/workflows/'+wid+'/worktree',
                     brief=dict(repository='/workspace/main/nested', platform=agent, github=dict(issue=12)),
                     sessions=[dict(id=child, agent=agent, status='completed', role='coordinator')] if child else [], **extra)
        if starter:
            state['startingSession'] = starter
            self.history.add((agent, starter))
        if child:
            self.history.add((agent, child))
        (root/'state.json').write_text(json.dumps(state))
        (self.registry/(wid+'.json')).write_text(json.dumps(dict(state, platform=agent, context=self.context, archived=True)))
        history = self.home/'history'/agent
        claims = history/'cx-workflow-owned'
        claims.mkdir(mode=0o700, exist_ok=True, parents=True)
        if child:
            (claims/(child+'.json')).write_text(json.dumps(dict(agent=agent, workflowId=wid, id=child)))
        if agent == 'claude':
            (history/'cx-live').mkdir(exist_ok=True)
            (history/'cx-live'/('workflow-'+wid+'.json')).write_text(json.dumps(dict(workflowId=wid, kind='workflow')))
        return root

    def checkout(self, root, dirty=False, commit=False):
        tree = root/'worktree'
        self.git('worktree', 'add', '-qb', 'cx-workflow/'+root.name, str(tree))
        if commit:
            self.git('commit', '--allow-empty', '-qm', 'unsaved', cwd=tree)
        if dirty:
            (tree/'new-file').write_text('unfinished')
        gitdir = Path((tree/'.git').read_text().strip()[8:])
        container = json.loads((root/'state.json').read_text())
        (gitdir/'gitdir').write_text(container['worktree']+'/.git\n')
        (tree/'.git').write_text('gitdir: '+container['brief']['repository']+'/.git/worktrees/'+gitdir.name+'\n')
        return gitdir

    def request(self, sid=A, agent='codex', workflow=False, **values):
        return self.delete.handle(self.home, self.env, dict(id=sid, agent=agent, workflow=workflow, op='plan', **values), True)

    def remove(self, sid=A, agent='codex', workflow=False):
        plan = self.request(sid, agent, workflow)
        return self.delete.handle(self.home, self.env, dict(id=sid, agent=agent, workflow=workflow, op='remove',
                                                            plan=json.loads(json.dumps(plan))), True)

    def test_branch_and_worktree_need_separate_consent(self):
        root = self.workflow()
        other = self.base/'another'
        self.git('worktree', 'add', '-q', '--detach', str(other))
        admin = self.checkout(root, True, True)
        other.rename(self.base/'moved-other')
        hook = self.repo/'.git/hooks/reference-transaction'
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\ntouch "$0.ran"\n')
        hook.chmod(0o700)
        plan = self.request()
        self.assertEqual(len(plan['unsaved']), 2)
        self.assertIn('Issue #12 ('+B[:8]+')', plan['labels'][B])
        self.assertIn('1 unsaved commit', plan['descriptions'][plan['unsaved'][0]])
        self.assertIn('1 changed file', plan['descriptions'][plan['unsaved'][1]])
        for options in [[], plan['unsaved'][:1], plan['unsaved'][1:]]:
            with patch('sys.stdin.isatty', return_value=False), patch('sys.stdout', io.StringIO()), self.assertRaisesRegex(ValueError, 'Nothing deleted'):
                self.delete.handle(self.home, self.env, dict(id=A, agent='codex', yes=bool(options), discard=options), False)
            self.assertTrue(admin.exists())
            self.assertFalse(self.deleted)
        self.remove()
        self.assertFalse(admin.exists())
        self.assertNotIn('cx-workflow/'+B, self.git('branch'))
        self.assertIn(str(other), self.git('worktree', 'list'))
        self.assertFalse(hook.with_suffix('.ran').exists())
        self.assertEqual(self.deleted, [C, A])

    def test_interrupted_git_locks_go_only_with_the_selected_checkout(self):
        root = self.workflow()
        admin = self.checkout(root, dirty=True)
        state = root/'state.json'
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='interrupted')))
        refs = self.repo/'.git/refs/heads/cx-workflow'
        other = refs/(C+'.lock')
        other.touch()
        locks = [admin/'index.lock', admin/'HEAD.lock', refs/(B+'.lock')]
        for file in locks:
            file.touch()
        review = self.remove()['review']
        self.assertEqual(review['unsaved'], ['worktree:'+B])
        self.assertTrue(all(file.exists() for file in locks))
        self.assertEqual(json.loads(state.read_text())['status'], 'cancelled')
        self.remove()
        self.assertFalse(any(file.exists() for file in locks))
        self.assertTrue(other.exists())
        self.assertNotIn('cx-workflow/'+B, self.git('branch'))
        self.assertEqual(self.deleted, [C, A])

    def test_shared_git_locks_block_before_removal(self):
        root = self.workflow()
        admin = self.checkout(root)
        for name in ('config.lock', 'packed-refs.lock'):
            lock = self.repo/'.git'/name
            lock.touch()
            with self.assertRaisesRegex(ValueError, name+r'.*Wait for Git'):
                self.remove()
            self.assertTrue(lock.exists() and admin.exists())
            self.assertFalse(self.deleted)
            lock.unlink()
        self.remove()
        self.assertFalse(root.exists())

    def test_ignored_worktree_files_are_no_unsaved_work(self):
        root = self.workflow()
        self.checkout(root)
        with (self.repo/'.git/info/exclude').open('a') as exclude:
            exclude.write('node_modules/\n')
        tree = root/'worktree'
        (tree/'node_modules').mkdir()
        for name in ('one.js', 'two.js'):
            (tree/'node_modules'/name).touch()
        self.assertFalse(self.request()['unsaved'])
        (tree/'notes.local').write_text('only copy')
        plan = self.request()
        self.assertEqual(plan['unsaved'], ['worktree:'+B])
        self.assertIn('1 changed file ', plan['descriptions']['worktree:'+B])
        self.remove()
        self.assertFalse(root.exists())

    def test_links_inside_owned_trees_are_unlinked_without_following(self):
        root = self.workflow()
        self.checkout(root)
        outside = self.base/'keep'
        outside.write_text('untouched')
        outside.chmod(0o400)
        for name in ('worktree', 'artifacts'):
            directory = root/name/'node_modules'/'.bin'
            directory.mkdir(parents=True)
            (directory.parent/'which').touch()
            (directory/'node-which').symlink_to('../which')
            (directory/'external').symlink_to(outside)
            (directory/'missing').symlink_to('../../missing')
            directory.chmod(0o500)
        self.remove()
        self.assertEqual(outside.read_text(), 'untouched')
        self.assertEqual(outside.stat().st_mode & 0o777, 0o400)
        self.assertFalse(root.exists())

    def test_links_anywhere_in_the_workflow_folder_are_removed_as_links(self):
        root = self.workflow()
        file, folder = self.base/'keep', self.base/'keep-folder'
        file.write_text('untouched')
        file.chmod(0o400)
        folder.mkdir()
        (folder/'inside').write_text('untouched')
        folder.chmod(0o500)
        self.addCleanup(folder.chmod, 0o700)
        nested = root/'tmp/a/b'
        nested.mkdir(parents=True)
        for place in (root, nested):
            (place/'to-file').symlink_to(file)
            (place/'to-folder').symlink_to(folder)
            (place/'dangling').symlink_to('missing')
        (nested/'state.json').symlink_to(file)
        (root/'events.jsonl').symlink_to(file)
        self.assertFalse(self.request()['unsaved'])
        self.assertTrue((root/'to-file').is_symlink())
        self.remove()
        self.assertFalse(os.path.lexists(root))
        self.assertEqual(file.read_text(), 'untouched')
        self.assertEqual(file.stat().st_mode & 0o777, 0o400)
        self.assertEqual((folder/'inside').read_text(), 'untouched')
        self.assertEqual(folder.stat().st_mode & 0o777, 0o500)
        self.assertEqual(self.deleted, [C, A])

    def test_refused_entries_are_named_before_anything_is_deleted(self):
        root = self.workflow()
        nested = root/'logs/deep'
        nested.mkdir(parents=True)
        original = os.stat

        def refused(pattern, sid=A, workflow=False):
            before = sorted(self.base.rglob('*'))
            with self.assertRaisesRegex(ValueError, pattern) as caught:
                self.remove(sid, workflow=workflow)
            self.assertLess(len(str(caught.exception)), 500)
            self.assertTrue(str(caught.exception).isprintable())
            self.assertNotIn(str(self.base), str(caught.exception))
            self.assertEqual(sorted(self.base.rglob('*')), before)
            self.assertFalse(self.deleted)

        pipe = nested/'pipe'
        os.mkfifo(pipe)
        refused(r'"logs/deep/pipe" in the folder of workflow '+B[:8]+r'\. .*pipe.* remove it\. Then retry')
        pipe.unlink()
        for name, shown in (('odd\n\x1b[31m', r'"logs/deep/odd\?\?\[31m"'), ('x'*250, r'"logs/deep/x+…x+"')):
            os.mkfifo(nested/name)
            refused(shown)
            (nested/name).unlink()
        # Creating real devices or files of another user needs root.
        (nested/'entry').write_text('kept')
        for change, words in ((dict(st_uid=os.getuid()+1), 'another user'), (dict(st_mode=0o20600), 'device')):
            def fake(path, *args, **options):
                info = original(path, *args, **options)
                if path != 'entry':
                    return info
                return SimpleNamespace(**dict(dict(st_uid=info.st_uid, st_mode=info.st_mode), **change))
            with patch.object(self.delete.os, 'stat', fake):
                refused('"logs/deep/entry".*'+words+'.*Then retry')
        if os.getuid():
            nested.chmod(0)
            with self.assertRaisesRegex(ValueError, '"logs/deep".*cannot read this folder'):
                self.remove()
            nested.chmod(0o600)  # Names can be listed, but nothing in it can be checked.
            with self.assertRaisesRegex(ValueError, '"logs/deep/entry".*cannot look into its folder'):
                self.remove()
            nested.chmod(0o700)
        # Checks leave most of their files in the temporary folder of the workflow.
        saved, short = json.loads((root/'state.json').read_text()), B.replace('-', '')
        temporary = self.store/'t'/short
        temporary.mkdir(parents=True)
        (root/'state.json').write_text(json.dumps(dict(saved, tmpdir='/cx-env/t/'+short)))
        os.mkfifo(temporary/'pipe')
        with self.assertRaisesRegex(ValueError, 'Unsafe entry ".*'+short+'/pipe".*Then retry'):
            self.remove()
        self.assertTrue(root.exists() and (temporary/'pipe').exists())
        (temporary/'pipe').unlink()
        temporary.rmdir()
        (root/'state.json').write_text(json.dumps(saved))
        # Records that CX must read stay strict, and so do records elsewhere.
        for name in ('worktree', 'artifacts', 'control.json', 'parent.json'):
            (root/name).symlink_to(self.project)
            refused('Unsafe entry "'+name+'".*not .*target.*Then retry')
            (root/name).unlink()
        state = root/'state.json'
        state.rename(root/'moved.json')
        state.symlink_to('moved.json')
        refused('Unsafe entry "state.json".*Then retry')
        state.unlink()
        (root/'moved.json').rename(state)
        sidecar = self.registry/(B+'.output')
        sidecar.symlink_to(self.project)
        refused('Unsafe path')
        sidecar.unlink()
        admin = self.checkout(root)
        (admin/'link').symlink_to(self.project)
        refused('Unsafe workflow file')
        (admin/'link').unlink()
        moved = self.base/'moved'
        root.rename(moved)
        root.symlink_to(moved)
        refused('Unsafe path')
        refused('Unsafe path', B, True)
        root.unlink()
        moved.rename(root)
        self.remove()
        self.assertFalse(root.exists())

    def test_the_recorded_start_commit_is_no_unsaved_work(self):
        root = self.workflow()
        state = root/'state.json'
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        branch = self.git('symbolic-ref', '--short', 'HEAD')
        # The start commit is newer than the local origin/main and is on no other branch.
        self.git('checkout', '-q', '--detach')
        self.git('commit', '--allow-empty', '-qm', 'start')
        start = self.git('rev-parse', 'HEAD')
        self.git('commit', '--allow-empty', '-qm', 'elsewhere')
        elsewhere = self.git('rev-parse', 'HEAD')
        tag = self.git('hash-object', '-t', 'tag', '-w', '--stdin', input=f'object {start}\ntype commit\ntag t\ntagger F <f@e> 0 +0000\n\nt\n')
        self.git('checkout', '-q', '--detach', start)
        self.checkout(root)
        self.git('checkout', '-q', branch)
        tree = root/'worktree'
        original = json.loads(state.read_text())
        self.assertEqual(original['status'], 'completed')

        # An issue workflow gets its start from GitHub.
        issue = dict(preset=dict(plan=dict(github=dict(repository='owner/repo', issue=7))))

        def unsaved(base=None, preset=issue):
            state.write_text(json.dumps(dict(original, status='cancelled', **preset, **({} if base is None else dict(base=base)))))
            return self.request()['unsaved']

        ask = ['branch:'+B+':'+start]
        blob = self.git('hash-object', '-w', '--stdin', input='text')
        for base in (None, '', 7, [start], 'HEAD', start[:12], start.upper(), start+'\n', '0'*40, 'f'*40, blob, tag, elsewhere):
            with self.subTest(base):
                self.assertEqual(unsaved(base), ask)
        command = self.delete.command

        def broken(*args):
            if 'merge-base' in args:
                raise subprocess.TimeoutExpired('git', 120)
            return command(*args)
        with patch.object(self.delete, 'command', broken):
            self.assertEqual(unsaved(start), ask)
        # Any other workflow can start from commits that exist only here.
        for preset in ({}, dict(preset=None), dict(preset=dict(plan=None)), dict(preset=dict(plan=dict(github=None)))):
            self.assertEqual(unsaved(start, preset), ask)
        self.git('update-ref', 'refs/heads/cx-workflow/'+C, start)  # This one can be deleted, too.
        self.assertEqual(unsaved(start, {}), ask)
        for ref in ('refs/heads/feature', 'refs/tags/kept'):
            self.git('update-ref', ref, start)
            self.assertEqual(unsaved(start, {}), [])
            self.git('update-ref', '-d', ref)
        self.assertEqual(unsaved(start, {}), ask)
        self.assertEqual(unsaved(start), [])
        (tree/'new-file').write_text('unfinished')
        self.assertEqual(self.request()['unsaved'], ['worktree:'+B])
        (tree/'new-file').unlink()
        self.assertEqual(self.request()['unsaved'], [])
        ref = 'refs/heads/cx-workflow/'+B
        own = self.git('commit-tree', '-p', start, '-m', 'own', start+'^{tree}')
        self.git('update-ref', ref, own)
        plan = self.request()
        self.assertEqual(plan['unsaved'], ['branch:'+B+':'+own])
        self.assertIn('1 unsaved commit ', plan['descriptions'][plan['unsaved'][0]])
        with patch('sys.stdin.isatty', return_value=False), patch('sys.stdout', io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'requires --discard branch:'):
                self.delete.handle(self.home, self.env, dict(id=B, agent='codex', workflow=True, yes=True, discard=[]), False)
            self.assertTrue(root.exists())
            self.git('update-ref', ref, start)
            self.delete.handle(self.home, self.env, dict(id=B, agent='codex', workflow=True, yes=True, discard=[]), False)
        self.assertFalse(root.exists())
        self.assertNotIn('cx-workflow/'+B, self.git('branch'))

    def test_interactive_keep_cancels_the_whole_selection(self):
        root = self.workflow()
        self.checkout(root, dirty=True, commit=True)
        request = dict(id=A, agent='codex', yes=False, discard=[])
        with patch('sys.stdin.isatty', return_value=True), patch('sys.stdout.isatty', return_value=True), \
                patch('builtins.print'), patch('builtins.input', side_effect=['yes', 'yes', 'n']) as prompts, \
                self.assertRaisesRegex(ValueError, 'Nothing deleted'):
            self.delete.handle(self.home, self.env, request, False)
        self.assertIn('1 unsaved commit', prompts.call_args_list[1].args[0])
        self.assertIn('1 changed file', prompts.call_args_list[2].args[0])
        self.assertIn('Issue #12 ('+B[:8]+')', prompts.call_args_list[2].args[0])
        self.assertFalse(self.deleted)
        self.assertTrue((root/'worktree/new-file').exists())

    def test_discord_receipts_cover_the_full_selection_from_menu_and_command(self):
        discord = self.home/'discord'
        discord.mkdir(mode=0o700)
        (discord/'state.json').write_text('{}')
        for agent in ('claude', 'codex'):
            self.workflow(agent=agent)
            if agent == 'claude':
                self.remove(A, agent)
            else:
                self.db[A] = [B]
                self.history.add((agent, B))
                self.delete.handle(self.home, self.env, dict(id=A, agent=agent, yes=True, discard=[]), False)
            expected = {'deleted-workflow-'+B, 'deleted-'+agent+'-'+A, 'deleted-'+agent+'-'+C}
            if agent == 'codex':
                expected.add('deleted-codex-'+B)
            receipts = list(discord.glob('deleted-*'))
            self.assertEqual({file.name for file in receipts}, expected)
            for file in receipts:
                self.assertFalse(file.stat().st_mode & 0o077)
                file.unlink()

    def test_discord_preview_never_bypasses_locks_during_removal(self):
        self.workflow()
        active = self.delete.ConversationFile(self.home, 'codex', A)
        active.acquire('discord', self.project, 'work')
        try:
            with self.assertRaisesRegex(ValueError, 'Active lock'):
                self.request()
            plan = self.request(idleDiscord=[['codex', A]])
            request = dict(id=A, agent='codex', op='remove', plan=plan, idleDiscord=[['codex', A]])
            with self.assertRaisesRegex(ValueError, 'Active lock'):
                self.delete.handle(self.home, self.env, request, True)
            self.assertFalse(self.deleted)
        finally:
            active.release()
        self.delete.handle(self.home, self.env, request, True)
        self.assertEqual(self.deleted, [C, A])

    def test_unsafe_boundary_or_foreign_origin_stops_before_any_deletion(self):
        root = self.workflow()
        for name in ('worktree', 'artifacts'):
            (root/name).symlink_to(self.project)
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                self.remove()
            (root/name).unlink()
        display = self.registry/(B+'.json')
        display.write_text(json.dumps(dict(json.loads(display.read_text()), startingSession=C)))
        with self.assertRaisesRegex(ValueError, 'origin'):
            self.remove()
        self.assertFalse(self.deleted)

    def test_subagent_batch_and_unrelated_conversation(self):
        import uuid
        parent, second, other, terminal, batch = (str(uuid.uuid4()) for _ in range(5))
        self.workflow(starter=parent, batchId=batch)
        self.workflow(second, parent, None, batchId=batch)
        self.workflow(terminal, None, None)
        self.history.update([('codex', A), ('codex', other)])
        self.db[A] = [parent]
        directory = self.store/'workflows'/'batches'/batch
        directory.mkdir(parents=True)
        (directory/'state.json').write_text(json.dumps(dict(id=batch, status='finished', startingSession=parent, plan=[dict(workflowId=i) for i in [B, second]])))
        self.assertCountEqual(self.request()['workflows'], [B, second])
        self.remove()
        self.assertTrue((self.store/'workflows'/terminal).exists())
        self.assertFalse(directory.exists())
        self.assertEqual(self.history, {('codex', other)})

    def test_a_conversation_takes_its_older_queue_along(self):
        import fcntl, uuid
        second, batch, foreign = (str(uuid.uuid4()) for _ in range(3))
        def prepare():
            self.workflow(starter=None, batchId=batch)
            self.workflow(second, None, None, batchId=batch)
            self.history.add(('codex', A))
            directory = self.store/'workflows'/'batches'/batch
            directory.mkdir(parents=True)
            (directory/'state.json').write_text(json.dumps(dict(id=batch, status='finished', plan=[dict(workflowId=i) for i in (B, second)])))
            queues = self.home/'supervisor'
            queues.mkdir(mode=0o700, exist_ok=True)
            for name, session in ((batch, 'codex:'+A), (foreign, 'codex:'+C)):
                (queues/(name+'.json')).write_text(json.dumps(dict(id=name, session=session, active=True, places=2)))
                (queues/(name+'.json')).chmod(0o600)
            return directory, lambda name: json.loads((queues/(name+'.json')).read_text())
        directory, queue = prepare()
        self.assertCountEqual(self.request()['workflows'], [B, second])
        self.assertTrue(queue(batch)['active'])  # A look at the plan changes nothing.
        self.assertFalse(self.remove()['warnings'])
        self.assertFalse(directory.exists())
        self.assertEqual(self.deleted, [C, A])
        # The supervisor does not look for it any more, and keeps the other one.
        self.assertEqual((queue(batch)['active'], queue(batch)['places'], queue(foreign)['active']), (False, None, True))
        self.assertEqual(json.loads((self.home/'supervisor'/(batch+'.events.jsonl')).read_text())['by'], 'deletion')
        # While the supervisor is busy with it, the deletion is done and says what is left to do.
        directory, queue = prepare()
        original = self.delete.release_queue
        with open(self.home/'supervisor'/(batch+'.lock'), 'a') as gate, patch.object(self.delete, 'release_queue', lambda home, name: original(home, name, .1)):
            fcntl.flock(gate, fcntl.LOCK_EX)
            answer = self.remove()
            self.assertIn(f'cx workflows supervise {batch[:8]} --stop', answer['left'][0])
            self.assertEqual(answer['warnings'], answer['left'])
        self.assertFalse(directory.exists())
        self.assertTrue(queue(batch)['active'])
        # One workflow alone does not end the queue of the others.
        directory, queue = prepare()
        self.remove(B, workflow=True)
        self.assertTrue(directory.exists() and queue(batch)['active'])
        # A damaged record does not stop the deletion halfway.
        file = self.home/'supervisor'/(batch+'.json')
        file.write_text(json.dumps(dict(queue(batch), sequence='7')))
        self.assertIn('--stop', self.remove()['left'][0])
        # Without its environment, a queue has nothing left either.
        directory, queue = prepare()
        kept = self.store.rename(self.store.with_name('kept'))
        self.assertFalse(self.remove()['left'])
        self.assertFalse(queue(batch)['active'])
        shutil.rmtree(kept)
        directory, queue = prepare()
        # A queue that another conversation handed over stays.
        (self.home/'supervisor'/(batch+'.json')).write_text(json.dumps(dict(id=batch, session='codex:'+foreign, active=True)))
        self.assertFalse(self.request()['workflows'])

    def test_single_workflows_of_a_queue_are_released_with_the_last_one(self):
        import uuid
        other, missing = str(uuid.uuid4()), str(uuid.uuid4())
        self.workflow()
        self.workflow(other, A, None)
        queues = self.home/'supervisor'
        queues.mkdir(mode=0o700)
        file = queues/(B+'.json')
        file.write_text(json.dumps(dict(id=B, kind='workflows', workflows=[B, other, missing], active=True)))
        file.chmod(0o600)
        self.remove(other, workflow=True)
        self.assertTrue(json.loads(file.read_text())['active'])  # One is left.
        self.remove()
        self.assertFalse(json.loads(file.read_text())['active'])

    def test_independent_archived_claude_release(self):
        root = self.workflow(agent='claude')
        self.history.discard(('claude', A))
        lease = self.home/'history/claude/cx-live'/('workflow-'+B+'.json')
        other = lease.parent/'launcher.other'
        other.touch()
        self.remove(B, 'claude', True)
        self.assertFalse(lease.exists())
        self.assertTrue(other.exists())
        self.assertFalse(root.exists())
        self.assertEqual(self.deleted, [C])
        self.assertTrue(any('cleanup-claude' in args for args in self.calls))

    def test_ssh_cleanup_through_starter_and_workflow(self):
        for workflow in (False, True):
            root = self.workflow()
            (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
            ssh = ssh_mounts(self.registry)
            self.remove(B if workflow else A, workflow=workflow)
            self.assertFalse(ssh.exists())

    def test_start_markers_only_cover_possible_new_conversations(self):
        import fcntl
        from cx_workflows import native_claim
        for agent in ('codex', 'claude'):
            history = self.home/'history'/agent
            directory = history/('sessions/2026/01/01' if agent == 'codex' else 'projects/example')
            directory.mkdir(parents=True)
            old = directory/(('rollout-2026-01-01T00-00-00-' if agent == 'codex' else '')+A+'.jsonl')
            old.touch()
            os.utime(old, (1, 1))
            claims = history/'cx-workflow-owned'
            claims.mkdir(mode=0o700)
            marker = claims/(C+'.starting')
            marker.write_text(json.dumps(dict(workflowId=B)))
            marker.chmod(0o600)
            self.history.add((agent, A))
            self.assertFalse(native_owned(self.home, agent, A))
            # A later append doesn't change the transcript's birth time.
            old.touch()
            with patch('cx_workflows.subprocess.check_output', return_value=b'1'):
                self.assertFalse(native_owned(self.home, agent, A))
            os.utime(old, (1, 1))
            self.assertIsNone(native_claim(self.home, agent, C, self.env))
            self.remove(A, agent=agent)
            self.assertTrue(marker.exists())
            (claims/(A+'.json')).touch()
            self.assertTrue(native_owned(self.home, agent, A))
        root = self.workflow(starter=None, child=None)
        for folder in (self.registry.parent, self.registry):
            folder.chmod(0o700)
        state = root/'state.json'
        state.chmod(0o600)
        (root/'consumer.flock').chmod(0o600)
        self.assertFalse(native_claim(self.home, 'codex', C, self.env))
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='running',
            sessionContainer='cx-1-2/'+'a'*32, consumerIdentity=dict(flock=True))))
        with patch('cx_workflows.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='a'*32+' false')) as docker:
            with (root/'consumer.flock').open() as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                self.assertIsNone(native_claim(self.home, 'codex', C, self.env))
                docker.assert_not_called()
            self.assertIsNone(native_claim(self.home, 'codex', C, self.env))
            docker.return_value.stdout = 'a'*32+' true'
            self.assertIsNone(native_claim(self.home, 'codex', C, self.env))
            docker.side_effect = OSError()
            self.assertIsNone(native_claim(self.home, 'codex', C, self.env))
            docker.side_effect = None
            docker.return_value = SimpleNamespace(returncode=1, stderr='Error: No such object: cx-1-2')
            marker = self.home/'history/codex/cx-workflow-owned'/(C+'.starting')
            marker.write_text(json.dumps(dict(workflowId=B, sessionContainer='cx-1-2/'+'a'*32)))
            state.write_text(json.dumps(dict(id=B, brief=dict(platform='codex'), status='interrupted')))
            self.assertIsNone(native_claim(self.home, 'codex', C, self.env))

    def test_a_start_marker_without_its_workflow_ends_with_its_container(self):
        from cx_workflows import start_end
        claims = self.home/'history/codex/cx-workflow-owned'
        claims.mkdir(mode=0o700, parents=True)
        owner, name, longest = 'f'*8+'-1111-4111-8111-111111111111', 'cx-1-2', 14400+300
        def marker(session, began=1000):
            file = claims/(C+'.starting')
            file.unlink(missing_ok=True)
            file.write_text(json.dumps(dict(workflowId=owner, sessionContainer=session)))
            file.chmod(0o600)
            os.utime(file, (began, began))
            return file
        def end(file, result, now=10**6):
            with patch('cx_workflows.subprocess.run', **(dict(side_effect=result) if isinstance(result, Exception) else dict(return_value=result))), \
                    patch('cx_workflows.time.time', return_value=now):
                return start_end(file, self.env)
        result = lambda code, out='', err='': SimpleNamespace(returncode=code, stdout=out, stderr=err)
        batch = name+'/'+'a'*32
        # Without a container in the marker: its service names the workflow. A batch or a session does not, so what was there before counts.
        row = lambda second, service, batch, command: f'1970-01-01 00:{second//60:02}:{second%60:02} +0000 UTC\t{service}\t{batch}\t"tini -- {command}"\n'
        others = (row(900, 'a'*32, '', 'cx-entrypoint --cx-workflow-service '+A) + row(1100, '', 'b'*32, 'cx-entrypoint --cx-session codex')
                  + row(900, '', '', 'postgres'))
        kept_lines = [row(1100, 'a'*32, '', 'cx-entrypoint --cx-workflow-service '+owner), row(900, '', 'b'*32, 'cx-entrypoint --cx-workflow-control issues'),
                      row(900, '', '', 'cx-entrypoint --cx-session codex'), 'odd\t\tb\tx\n', 'odd\n']
        for session, gone, kept in [(batch, result(1, err='Error: No such object: '+name), [result(0, 'true'), result(0, 'false'), result(1, err='Cannot connect to the Docker daemon'), OSError()]),
                                    (None, result(0, others), [result(0, others+line) for line in kept_lines] + [result(1), OSError()])]:
            with self.subTest(session=session):
                file = marker(session)
                # Without proof, CX keeps refusing.
                self.assertEqual([end(file, answer) for answer in kept], [None]*len(kept))
                # Later conversations never belong to it. A later look does not move the end.
                self.assertEqual(end(file, gone), 1000+longest)
                self.assertEqual([end(marker(session), gone, 1500), end(file, gone, 10**7)], [1500, 1500])
        self.assertIsNone(end(marker('odd'), result(1, err='Error: No such object: odd')))
        # A folder of the workflow without a readable state is no proof that it is gone.
        (self.store/'workflows'/owner).mkdir(parents=True)
        self.assertIsNone(end(marker(batch), result(1, err='Error: No such object: '+name)))

    def test_a_conversation_from_another_folder_is_free_during_a_start(self):
        from cx_workflows import native_claim, start_message
        # Docker does not answer here. A real one could confirm that this start is over.
        silent = patch('cx_workflows.subprocess.run', side_effect=OSError())
        silent.start()
        self.addCleanup(silent.stop)
        worktree = f'/cx-env/workflows/{B}/worktree'
        for agent in ('codex', 'claude'):
            history = self.home/'history'/agent
            claims = history/'cx-workflow-owned'
            claims.mkdir(mode=0o700, parents=True)
            marker = claims/(C+'.starting')
            marker.write_text(json.dumps(dict(workflowId=B)))
            marker.chmod(0o600)
            os.utime(marker, (10, 10))
            directory = history/('sessions/2026/01/01' if agent == 'codex' else 'projects/example')
            directory.mkdir(parents=True)
            file = directory/(('rollout-2026-01-01T00-00-00-' if agent == 'codex' else '')+A+'.jsonl')

            def first(cwd, identity=A):
                if agent == 'codex':
                    return json.dumps(dict(type='session_meta', payload=dict(id=identity, cwd=cwd)))+'\n'
                return json.dumps(dict(type='mode', sessionId=identity))+'\n'+json.dumps(dict(type='user', sessionId=identity, cwd=cwd))+'\n'
            later = json.dumps(dict(type='user', sessionId=A, cwd='/workspace', payload=dict(cwd='/workspace')))+'\n'
            claim = lambda: native_claim(self.home, agent, A, self.env)
            for text, free in ((first('/workspace'), True), (first('/workspace')+first(worktree), True), ('', False), (first('/workspace')[:-1], False),
                               (first(worktree)+later, False), (first(worktree+'/src'), False), (first('/workspace', C), False), (first(None), False),
                               ('no JSON\n'+first('/workspace'), False), ('[]\n'+first('/workspace'), False)):
                with self.subTest(agent=agent, text=text[:120]):
                    file.write_text(text)
                    self.assertIs(claim(), False if free else None)
                    self.assertEqual(B[:8] in start_message(self.home, agent, A, self.env), not free)
            file.write_text(first('/workspace'))
            self.assertIs(claim(), False)
            # A second file, a link, a marker that cannot be read and an explicit owner keep the rule.
            second = file.with_name(file.name.replace(A, A+'_'+C)) if agent == 'codex' else history/'projects/other'/file.name
            second.parent.mkdir(exist_ok=True)
            second.write_text(first(worktree))
            self.assertIsNone(claim())
            second.unlink()
            second.symlink_to(file)
            self.assertIsNone(claim())
            second.unlink()
            marker.write_text('{}')
            os.utime(marker, (10, 10))
            self.assertIsNone(claim())
            (claims/(A+'.json')).touch()
            self.assertIs(claim(), True)

    def test_killed_start_protects_only_possible_transcripts(self):
        from cx_workflows import native_claim
        root = self.workflow(starter=None, child=None)
        for folder in (self.registry.parent, self.registry):
            folder.chmod(0o700)
        service = root/'host-service.json'
        instance = 'a'*32
        service.write_text(json.dumps(dict(instance=instance)))
        for file in (root/'state.json', root/'consumer.flock', service):
            file.chmod(0o600)
        for agent in ('codex', 'claude'):
            (root/'state.json').write_text(json.dumps(dict(id=B, brief=dict(platform=agent), status='running')))
            history = self.home/'history'/agent
            claims = history/'cx-workflow-owned'
            claims.mkdir(mode=0o700, parents=True, exist_ok=True)
            marker = claims/(C+'.starting')
            directory = history/('sessions/example' if agent == 'codex' else 'projects/example')
            directory.mkdir(parents=True)
            prefix = 'rollout-' if agent == 'codex' else ''
            for identity in (A, C):
                (directory/(prefix+identity+'.jsonl')).touch()
            for batch in (False, True):
                name = 'cx-1-2' if batch else 'cx-workflow-'+instance
                marker.write_text(json.dumps(dict(workflowId=B, sessionContainer=name+'/'+instance if batch else None)))
                marker.chmod(0o600)
                os.utime(marker, (10, 10))
                stopped = SimpleNamespace(returncode=0, stdout=instance+' false 1970-01-01T00:00:20.123456789Z')
                gone = SimpleNamespace(returncode=1, stderr='Error: No such object: '+name)
                for result in (stopped, gone):
                    with self.subTest(agent=agent, batch=batch, gone=result is gone), \
                            patch('cx_workflows.subprocess.run', return_value=result) as docker, \
                            patch('cx_workflows.subprocess.check_output', return_value=b'20') as born, \
                            patch('cx_workflows.time.time', return_value=20) as now:
                        self.assertIsNone(native_claim(self.home, agent, C, self.env))
                        self.assertEqual(docker.call_args.args[0][-1], name)
                        with patch.object(self.delete.time, 'monotonic', side_effect=[0, 16]):
                            with self.assertRaisesRegex(ValueError, 'is starting'):
                                self.delete.wait_for_starts(history, agent, set(), [(agent, C)], self.env)
                        now.return_value = 99
                        born.return_value = b'21'
                        self.assertIs(native_claim(self.home, agent, C, self.env), False)
                        self.delete.wait_for_starts(history, agent, set(), [(agent, C)], self.env)
                        born.return_value = b'0'
                        self.assertIsNone(native_claim(self.home, agent, C, self.env))
                marker.unlink()

    def test_old_start_without_a_container_frees_later_conversations(self):
        from cx_workflows import native_claim, start_message
        root = self.workflow(starter=None, child=None)
        for folder in (self.registry.parent, self.registry):
            folder.chmod(0o700)
        service, instance = root/'host-service.json', 'a'*32
        service.write_text(json.dumps(dict(instance=instance)))
        for file in (root/'state.json', root/'consumer.flock', service):
            file.chmod(0o600)
        gone = SimpleNamespace(returncode=1, stderr='Error: No such object: cx-workflow-'+instance)
        alive = SimpleNamespace(returncode=0, stdout=instance+' true 0001-01-01T00:00:00Z')
        stopped = SimpleNamespace(returncode=0, stdout=instance+' false 1970-01-02T00:00:00.5Z')
        for agent in ('codex', 'claude'):
            history = self.home/'history'/agent
            claims = history/'cx-workflow-owned'
            claims.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory = history/('sessions/example' if agent == 'codex' else 'projects/example')
            directory.mkdir(parents=True)
            (directory/(('rollout-' if agent == 'codex' else '')+C+'.jsonl')).touch()
            for seconds, last in ((None, 3910), (60, 1210), (3600, 3910), ('x', 3910)):
                (root/'state.json').write_text(json.dumps(dict(id=B, status='running',
                    brief=dict(platform=agent, **(dict(limits=dict(actionSeconds=seconds)) if seconds else {})))))
                marker = claims/(C+'.starting')
                marker.write_text(json.dumps(dict(workflowId=B)))
                marker.chmod(0o600)
                os.utime(marker, (10, 10))
                # The first look comes three days after the start.
                with self.subTest(agent=agent, seconds=seconds), \
                        patch('cx_workflows.subprocess.run', return_value=gone) as docker, \
                        patch('cx_workflows.subprocess.check_output') as born, \
                        patch('cx_workflows.time.time', return_value=3*86400):
                    for second in (10, last):
                        born.return_value = str(second).encode()
                        self.assertIsNone(native_claim(self.home, agent, C, self.env))
                    self.assertIn(f'Workflow {B[:8]} is starting', start_message(self.home, agent, C, self.env))
                    self.assertIn(f'cx workflows status {B[:8]}', start_message(self.home, agent, C, self.env))
                    for second in (last+1, 86400):
                        born.return_value = str(second).encode()
                        self.assertIs(native_claim(self.home, agent, C, self.env), False)
                        self.delete.wait_for_starts(history, agent, set(), [(agent, C)], self.env)
                    # A running container still protects them. A stopped one can
                    # have a late end, because a refused recovery starts it again.
                    docker.return_value = alive
                    self.assertIsNone(native_claim(self.home, agent, C, self.env))
                    docker.return_value = stopped
                    self.assertIs(native_claim(self.home, agent, C, self.env), False)
                    born.return_value = str(last).encode()
                    self.assertIsNone(native_claim(self.home, agent, C, self.env))
                marker.unlink()

    def test_project_unavailable_and_service_absence(self):
        root = self.workflow()
        self.checkout(root)
        self.project.rename(self.base/'moved')
        (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
        self.assertTrue(self.request()['warnings'])
        self.container = self.running = True
        self.assertTrue(self.request()['running'][0]['live'])
        self.container = False
        self.remove()
        self.assertFalse(root.exists())
        self.assertTrue((self.base/'moved/nested/.git').exists())

    def test_end_open_workflows_and_keep_all_final_work(self):
        root = self.workflow()
        self.checkout(root, dirty=True, commit=True)
        state = root/'state.json'
        data = json.loads(state.read_text())
        (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
        for status in ('running','waiting','paused','blocked','interrupted','needs-recovery','waiting-for-user'):
            self.container = not self.container
            state.write_text(json.dumps(dict(data, status=status, consumer=98765432, watcher=98765432,
                active=dict(id=A, nativeSpawn=dict(consumed=True)),
                github=dict(intent=dict(kind='merge', request=dict(status='enqueued'))))))
            for name in self.delete.MARKERS:
                (root/name).write_text('98765432' if name.endswith('.lock') else '{}')
            original = state.read_bytes()
            plan = self.request()
            self.assertIn('(open)', plan['labels'][B])
            self.assertIn('stay ended', plan['warnings'][-1])
            with patch('sys.stdin.isatty', return_value=True), patch('sys.stdout.isatty', return_value=True), \
                    patch('builtins.print'), patch('builtins.input', return_value='no'), self.assertRaises(ValueError):
                self.delete.handle(self.home, self.env, dict(id=A, agent='codex', yes=False), False)
            self.assertEqual(state.read_bytes(), original)
            review = self.remove()['review']
            self.assertCountEqual([i.split(':')[0] for i in review['unsaved']], ['github','worktree','branch'])
            self.assertEqual(json.loads(state.read_text())['status'], 'cancelled')
            self.assertIn('cancelled-for-deletion', (root/'events.jsonl').read_text())
            self.assertFalse(any((root/n).exists() for n in self.delete.MARKERS))
            self.assertFalse(self.deleted)
        self.assertFalse(any('start' in args or 'exec' in args for args in self.calls))
        self.remove()
        self.assertEqual(self.deleted, [C,A])

    def test_live_service_requires_explicit_permission_and_exact_owner(self):
        root = self.workflow()
        state = root/'state.json'
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='running')))
        (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
        self.container = self.running = True
        request = dict(id=B, workflow=True, yes=True, discard=[])
        with patch('builtins.print'), self.assertRaisesRegex(ValueError, '--end-running'):
            self.delete.handle(self.home, self.env, request, False)
        self.assertFalse((root/'control.json').exists())
        self.service_owner = C
        with self.assertRaisesRegex(ValueError, 'verify'):
            self.remove()
        self.service_owner = B
        with patch('builtins.print'):
            self.delete.handle(self.home, self.env, dict(request, end_running=True), False)
        self.assertIn(('docker', 'stop', '--time', '3', 'b'*64), self.calls)
        self.assertEqual(self.deleted, [C])

    def test_shared_session_only_signals_exact_worker(self):
        root = self.workflow()
        state = root/'state.json'
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='waiting')))
        with subprocess.Popen(['sleep','30'], env=dict(os.environ, CX_WORKFLOW_ID=B+'x')) as other, \
                subprocess.Popen(['sleep','30'], env=dict(os.environ, CX_WORKFLOW_ID=B)) as worker:
            try:
                self.assertTrue(self.request()['running'][0]['live'])
                self.remove()
                self.assertIsNone(other.poll())
                self.assertLess(worker.wait(timeout=1), 0)
                self.assertFalse(any('stop' in args for args in self.calls))
            finally:
                other.kill()
                worker.kill()

    def test_stale_receiver_and_reused_consumer_pid(self):
        pid = os.getpid()
        owner = dict(pid=pid, boot=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                     namespace=os.readlink('/proc/self/ns/pid'), start='0', flock=True)
        root = self.workflow(consumer=pid, consumerIdentity=owner)
        (root/'consumer.lock').write_text(str(pid))
        (root/'parent.json').write_text(json.dumps(dict(workflow=B, status='armed', receiver=owner)))
        for name in self.delete.PARENT_LOCKS:
            (root/name).write_text(json.dumps(owner))
        with patch.object(self.delete.signal, 'pidfd_send_signal') as sent:
            self.remove()
            sent.assert_not_called()
        self.assertFalse(root.exists())

    def test_retry_after_death_while_ending(self):
        import signal
        root = self.workflow()
        self.checkout(root, dirty=True)
        state = root/'state.json'
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='interrupted')))
        original = self.delete.save
        for phase in ('control.json', 'state.json', B+'.json'):
            def interrupt(file, data):
                original(file, data)
                if file.name == phase:
                    os.kill(os.getpid(), signal.SIGKILL)
            pid = os.fork()
            if not pid:
                try:
                    with patch.object(self.delete, 'save', interrupt):
                        self.remove()
                finally:
                    os._exit(1)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), -signal.SIGKILL)
            self.assertTrue((self.registry/(B+'.json')).exists())
            self.assertTrue((root/'worktree/new-file').exists())
        self.assertEqual(self.request()['unsaved'], ['worktree:'+B])
        self.remove()
        self.assertEqual(self.deleted, [C,A])

    def test_script_yes_can_end_stopped_workflow_but_cannot_discard(self):
        root = self.workflow()
        self.checkout(root, dirty=True)
        state = root/'state.json'
        state.write_text(json.dumps(dict(json.loads(state.read_text()), status='waiting')))
        request = dict(id=A, agent='codex', yes=True, discard=[])
        with patch('sys.stdin.isatty', return_value=False), patch('builtins.print'):
            with self.assertRaisesRegex(ValueError, '--discard worktree:'):
                self.delete.handle(self.home, self.env, request, False)
            self.assertEqual(json.loads(state.read_text())['status'], 'cancelled')
            self.assertFalse(self.deleted)
            self.delete.handle(self.home, self.env, dict(request, discard=['worktree:'+B]), False)
        self.assertEqual(self.deleted, [C,A])

    def test_partial_open_batch_and_retry_interrupted_end(self):
        import uuid
        other, batch = str(uuid.uuid4()), str(uuid.uuid4())
        first = self.workflow(batchId=batch)
        second = self.workflow(other, A, None, batchId=batch)
        for root in (first,second):
            state = root/'state.json'
            state.write_text(json.dumps(dict(json.loads(state.read_text()), status='paused')))
        directory = first.parent/'batches'/batch
        directory.mkdir(parents=True)
        (directory/'state.json').write_text(json.dumps(dict(id=batch, status='running', startingSession=A,
                                                           plan=[dict(workflowId=i) for i in (B,other)])))
        self.assertEqual(len(self.request()['running']), 2)
        with patch.object(self.delete, 'settle', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.remove(B, workflow=True)
        self.assertFalse(self.deleted)
        self.remove(B, workflow=True)
        self.assertTrue(directory.exists())
        self.assertFalse((directory/'cancel.json').exists())
        self.assertEqual(json.loads((directory/('removed-'+B+'.json')).read_text())['id'], B)
        self.assertEqual(json.loads((second/'state.json').read_text())['status'], 'paused')
        self.remove()
        self.assertFalse(directory.exists())
        self.assertEqual(self.deleted, [C,A])

    def test_permanently_unreadable_process_does_not_hide_a_running_worker(self):
        self.workflow()
        environ = Path('/proc')/str(os.getpid())/'environ'
        original = Path.read_bytes
        reads = []
        def protected(path):
            if path == environ:
                reads.append(path)
                raise PermissionError()
            return original(path)
        with patch.object(Path, 'read_bytes', protected):
            self.assertFalse(self.request()['running'])
        self.assertEqual(len(reads), 5)
        with patch.object(Path, 'read_bytes', return_value=('CX_WORKFLOW_ID='+B).encode()), \
                self.assertRaisesRegex(ValueError, 'running process'):
            self.remove()
        self.assertFalse(self.deleted)

    def test_ended_workflow_interrupted_step_and_uncertain_write(self):
        root = self.workflow(active=dict(id=A))
        (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
        state = root/'state.json'
        data = json.loads(state.read_text())
        for status in ('cancelled', 'failed', 'completed'):
            state.write_text(json.dumps(dict(data, status=status)))
            plan = self.request()
            self.assertFalse(plan['running'])
            self.assertFalse(plan['unsaved'])
        self.running = self.container = True
        self.assertTrue(self.request()['running'][0]['live'])
        self.container = False
        for github in [dict(intent=dict(kind='push')), dict(writes=[dict(kind='push', outcome='unknown')])]:
            state.write_text(json.dumps(dict(data, github=github)))
            plan = self.request()
            item, = plan['unsaved']
            self.assertIn('uncertain GitHub push', plan['descriptions'][item])
            request = dict(id=A, agent='codex', yes=True, discard=[])
            with patch('sys.stdin.isatty', return_value=False), patch('sys.stdout', io.StringIO()), \
                    self.assertRaisesRegex(ValueError, 'requires --discard'):
                self.delete.handle(self.home, self.env, request, False)
            self.assertFalse(self.deleted)
            self.assertTrue((self.home/'history/codex/cx-workflow-owned'/(C+'.json')).exists())
        with patch('sys.stdin.isatty', return_value=False), patch('sys.stdout', io.StringIO()):
            self.delete.handle(self.home, self.env, dict(request, discard=[item]), False)
        self.assertEqual(self.deleted, [C, A])

    def test_display_only_cleanup_never_uses_projected_participants(self):
        root = self.workflow()
        (root/'state.json').unlink()
        with self.assertRaisesRegex(ValueError, 'no readable state'):
            self.remove(B, workflow=True)
        (root/'consumer.flock').unlink()
        root.rmdir()
        for path in (self.store, self.base/'missing'):
            if path != self.store:
                self.store.rename(path)
            plan = self.request(B, workflow=True)
            self.assertFalse(plan['conversations'])
            self.assertIn('only the leftover display files', plan['warnings'][0])
            with patch('sys.stdin.isatty', return_value=False), patch('sys.stdout', io.StringIO()), \
                    self.assertRaisesRegex(ValueError, '--yes'):
                self.delete.handle(self.home, self.env, dict(id=B, workflow=True, yes=False), False)
        (self.registry/(B+'.tail')).touch()
        other = self.registry/(A+'.tail')
        other.touch()
        self.remove(B, workflow=True)
        self.assertEqual(list(self.registry.iterdir()), [other])
        self.assertFalse(self.deleted)
        self.assertTrue((self.home/'history/codex/cx-workflow-owned'/(C+'.json')).exists())

    def test_display_only_removes_verified_service_before_receipt(self):
        import shutil
        shutil.rmtree(self.workflow())
        instance = 'a'*32
        receipt = self.registry/(B+'.service.json')
        receipt.write_text(json.dumps(dict(id=B, instance=instance, container='cx-workflow-'+instance)))
        watch = self.registry/('watch-'+instance)
        watch.mkdir()
        (watch/'log').touch()
        ssh = ssh_mounts(self.registry)
        self.container = self.running = True
        with self.assertRaisesRegex(ValueError, 'service is running'):
            self.remove(B, workflow=True)
        self.running = False
        self.assertIn('stopped container', self.request(B, workflow=True)['warnings'][0])
        original = self.delete.command
        def refuse(*args):
            return SimpleNamespace(returncode=1) if args[:2] == ('docker', 'rm') else original(*args)
        with patch.object(self.delete, 'command', refuse), self.assertRaisesRegex(ValueError, 'Container removal failed'):
            self.remove(B, workflow=True)
        self.assertTrue(receipt.exists() and (self.registry/(B+'.json')).exists())
        self.assertTrue(ssh.exists())
        self.remove(B, workflow=True)
        self.assertFalse(ssh.exists())
        self.assertIn(('docker', 'rm', 'b'*64), self.calls)
        self.assertFalse(self.container)
        self.assertFalse(list(self.registry.iterdir()))
        self.assertFalse(self.deleted)

    def test_blockers_before_any_deletion(self):
        root = self.workflow()
        state = root/'state.json'
        data = json.loads(state.read_text())
        for github in [dict(intent=dict(kind='merge', request=dict(status='pending'))),
                       dict(writes=[dict(outcome='pending')])]:
            state.write_text(json.dumps(dict(data, github=github)))
            self.assertTrue(self.request()['unsaved'][0].startswith('github:'))
        state.write_text('{')
        with self.assertRaises(ValueError):
            self.remove()
        state.write_text(json.dumps(data))
        self.docker = False
        with self.assertRaisesRegex(ValueError, 'Docker'):
            self.remove()
        self.docker = True
        os.mkfifo(root/'pipe')
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            self.remove()
        self.assertEqual(self.deleted, [])
        self.assertTrue((self.home/'history/codex/cx-workflow-owned'/(C+'.json')).exists())

    def claude_launcher(self):
        import uuid
        other = str(uuid.uuid4())
        root = self.workflow(agent='claude')
        history = self.home/'history/claude'
        projects = history/'projects/example'
        projects.mkdir(parents=True)
        for sid in [A, C, other]:
            (projects/(sid+'.jsonl')).write_text(json.dumps(dict(sessionId=sid))+'\n')
        live = history/'cx-live'
        launcher = live/'launcher.other'
        launcher.write_text('{}')
        docker = self.base/'docker'
        docker.write_text("""#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
tool = '/opt/cx-session-tools/cx-sessions.mjs'
if tool in args:
    with open(os.environ['HOME']+'/helpers','a') as log:
        print(args[args.index(tool)+1], file=log)
    os.environ['CX_SESSION_CLAUDE_HISTORY'] = os.path.realpath(os.environ['CX_DATA_HOME'])+'/history/claude'
    for arg in args:
        if arg.startswith('CX_SESSION_CLAUDE_STALE_STARTS='):
            os.environ['CX_SESSION_CLAUDE_STALE_STARTS'] = arg.split('=', 1)[1]
    os.execvp('node', ['node', os.environ['FIXTURE_TOOL'], *args[args.index(tool)+1:]])
""")
        docker.chmod(0o700)
        env = dict(PATH=str(self.base)+':'+os.environ['PATH'], HOME=str(self.base), CX_ENV_HOME=str(self.env),
                   CX_DATA_HOME=str(self.home), FIXTURE_TOOL=str(ROOT/'container/cx-sessions.mjs'))
        def run(*extra):
            return subprocess.run([ROOT/'bin/cx', 'sessions', 'remove', A, *extra], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, env=env, timeout=30)
        return root, history, projects, other, launcher, env, run

    def interrupt_claude(self, history, env):
        preload = self.base/'interrupt.cjs'
        preload.write_text("""
const fs = require('node:fs'), remove = fs.rmSync;
fs.rmSync = (file, ...args) => {
    if (file !== process.env.TARGET) return remove(file, ...args);
    const lock = process.env.CX_DATA_HOME+'/history/claude/cx-delete-lock';
    if (require('node:child_process').spawnSync('flock', ['-n', lock, 'true']).status !== 1)
        throw Error('missing live lock');
    if (process.env.AFTER) remove(file, ...args);
    process.kill(process.pid, 'SIGKILL');
};
""")
        env.update(NODE_OPTIONS='--require='+str(preload))
        return [history/'cx-workflow-owned/.mutation', history/'cx-delete-lock']

    def test_retry_after_queued_claude_cleanup_kill(self):
        import fcntl
        root, history, projects, other, launcher, env, run = self.claude_launcher()
        result = run('--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        launcher.unlink()
        gates = self.interrupt_claude(history, env)
        pending = history/'cx-pending-delete'

        def cleanup(**extra):
            return subprocess.run([ROOT/'bin/cx', 'sessions', 'cleanup-claude', '--agent', 'claude'],
                                  capture_output=True, text=True, env=dict(env, **extra), timeout=30)

        first, last = sorted(file.stem for file in pending.glob('*.json'))
        for sid, after in [(first, ''), (last, '1')]:
            target = projects/(sid+'.jsonl')
            result = cleanup(TARGET=str(target), AFTER=after)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(target.exists(), not after, result.stderr)
            self.assertTrue(all(gate.is_file() for gate in gates), result.stderr)
            self.assertTrue((pending/(sid+'.json')).is_file())
            with gates[0].open() as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertNotEqual(cleanup().returncode, 0)
                self.assertTrue(all(gate.is_file() for gate in gates))
                self.assertTrue((pending/(sid+'.json')).is_file())
        # A different gate must stop recovery before either entry is removed.
        for gate in gates:
            gate.unlink()
            gate.write_text('unrelated')
            self.assertNotEqual(cleanup().returncode, 0)
            self.assertEqual(gate.read_text(), 'unrelated')
            self.assertTrue(all(entry.is_file() for entry in gates))
            gate.unlink()
            gate.hardlink_to(history/'cx-workflow-owned/.release.lock')
        result = cleanup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(gate.exists() for gate in gates))
        self.assertFalse(list(pending.glob('*.json')))
        self.assertEqual([file.stem for file in projects.glob('*.jsonl')], [other])

    def test_retry_after_claude_helper_kill(self):
        root, history, projects, other, launcher, env, run = self.claude_launcher()
        launcher.unlink()
        gates = self.interrupt_claude(history, env)
        for sid, after in [(C, ''), (A, '1')]:
            target = projects/(sid+'.jsonl')
            env.update(TARGET=str(target), AFTER=after)
            result = run('--yes')
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(target.exists(), not after, result.stderr)
            self.assertTrue(all(gate.is_file() for gate in gates), result.stderr)
            self.assertEqual(root.exists(), not after)
        del env['NODE_OPTIONS']
        result = run('--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(gate.exists() for gate in gates))
        self.assertEqual([file.stem for file in projects.glob('*.jsonl')], [other])

    def test_stale_start_reaches_history_only_deletion(self):
        root, history, projects, other, _, env, _ = self.claude_launcher()
        for folder in (self.registry.parent, self.registry):
            folder.chmod(0o700)
        (root/'state.json').chmod(0o600)
        marker = history/'cx-workflow-owned'/(A+'.starting')
        marker.write_text(json.dumps(dict(workflowId=B)))
        marker.chmod(0o600)
        os.utime(marker, (1, 1))
        result = subprocess.run([ROOT/'bin/cx', 'sessions', 'remove', other, '--yes'], env=env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((history/'cx-pending-delete'/(other+'.json')).exists())
        self.assertTrue(marker.exists())

    def test_claude_launcher_requires_confirmation_then_removes_only_selected_chats(self):
        import uuid
        root, history, projects, other, launcher, env, run = self.claude_launcher()
        live = history/'cx-live'
        link = self.base/'linked-data'
        link.symlink_to(self.home)
        env['CX_DATA_HOME'] = str(link)
        denied = run()
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn('--yes', denied.stderr)
        self.assertIn(B[:8], denied.stdout)
        self.assertTrue(root.exists())
        self.assertTrue((live/('workflow-'+B+'.json')).is_file())
        self.assertFalse((history/'cx-pending-delete').exists())
        confirmed = run('--yes')
        self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
        self.assertIn('queued', confirmed.stdout)
        self.assertEqual((self.base/'helpers').read_text().splitlines(), ['batch', 'batch'])
        self.assertFalse(root.exists())
        self.assertCountEqual([file.stem for file in (history/'cx-pending-delete').glob('*.json')], [A, C])
        launcher.unlink()
        subprocess.run([ROOT/'bin/cx', 'sessions', 'cleanup-claude'], env=env, check=True, timeout=30)
        self.assertEqual([file.stem for file in projects.glob('*.jsonl')], [other])

        # Removing an ended workflow independently must drain eligible Claude
        # deletions after releasing its stale lease. Its starter is absent.
        second, queued = str(uuid.uuid4()), str(uuid.uuid4())
        root = self.workflow(wid=second, agent='claude')
        (projects/(C+'.jsonl')).touch()
        (projects/(queued+'.jsonl')).touch()
        (history/'cx-pending-delete'/(queued+'.json')).write_text(json.dumps(dict(id=queued)))
        result = subprocess.run([ROOT/'bin/cx', 'workflows', 'remove', second, '--yes'],
                                capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(root.exists())
        self.assertEqual([file.stem for file in projects.glob('*.jsonl')], [other])
        self.assertFalse(list((history/'cx-pending-delete').glob('*.json')))

        # The first participant queues while the second workflow still
        # holds its lease. The final cleanup drains that request.
        another = str(uuid.uuid4())
        self.workflow(agent='claude')
        self.workflow(wid=second, agent='claude', child=another)
        for sid in (A, C, another):
            (projects/(sid+'.jsonl')).touch()
        result = run('--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('queued', result.stdout)
        self.assertEqual([file.stem for file in projects.glob('*.jsonl')], [other])
        self.assertFalse(list((history/'cx-pending-delete').glob('*.json')))

    def test_independent_environment_repository_keeps_the_starter_and_foreign_claims(self):
        import uuid
        root = self.workflow()
        self.repo.rename(self.store/'other')
        self.repo = self.store/'other'
        state = root/'state.json'
        data = json.loads(state.read_text())
        data['brief']['repository'] = '/cx-env/other'
        state.write_text(json.dumps(data))
        admin = self.checkout(root, commit=True)
        ref = 'refs/heads/cx-workflow/'+B
        self.git('update-ref', 'refs/remotes/origin/saved', self.git('rev-parse', ref))
        other = str(uuid.uuid4())
        claim = self.home/'history/codex/cx-workflow-owned'/(other+'.json')
        claim.write_text(json.dumps(dict(id=other, workflowId=str(uuid.uuid4()), agent='codex')))
        self.assertFalse(self.request(B, workflow=True)['unsaved'])
        self.remove(B, workflow=True)
        self.assertTrue(claim.is_file())
        self.assertFalse(admin.exists())
        self.assertEqual(self.history, {('codex', A)})

    def test_ended_claims_do_not_block_standalone_participant_deletion(self):
        root = self.workflow()
        self.remove(C)
        self.assertTrue((root/'state.json').exists())
        self.assertEqual(self.history, {('codex', A)})
        self.assertFalse((self.home/'history/codex/cx-workflow-owned'/(C+'.json')).exists())

    def test_merge_owner_and_parent_receiver_are_checked_before_release(self):
        root = self.workflow()
        state = json.loads((root/'state.json').read_text())
        state['brief']['github']['repository'] = 'Owner/Project'
        (root/'state.json').write_text(json.dumps(state))
        owner = root.parent/('merge-'+hashlib.sha256(b'owner/project').hexdigest())
        owner.write_text(json.dumps(dict(id=B)))
        guard = owner.with_suffix('.lock')
        guard.touch()
        parent = root/'parent.json'
        parent.write_text(json.dumps(dict(workflow=B, status='needs-recovery', intent=dict(id=A))))
        self.assertTrue(self.request()['running'])
        self.assertFalse(self.deleted)
        self.assertTrue(owner.exists())
        parent.write_text(json.dumps(dict(workflow=B, status='finished', intent=None)))
        self.remove()
        self.assertFalse(owner.exists())
        self.assertTrue(guard.exists())

    def test_unreadable_git_or_busy_workflow_stops_the_whole_selection(self):
        import fcntl
        root = self.workflow()
        with (root/'consumer.flock').open('rb') as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, 'Active lock'):
                self.remove()
        (self.repo/'.git'/'HEAD').write_text('unreadable')
        with self.assertRaisesRegex(ValueError, 'Git'):
            self.remove()
        self.assertFalse(self.deleted)

    def test_unrelated_startup_waits_in_preview_and_confirmed_removal(self):
        self.workflow()
        directory = self.home/'history/codex/cx-workflow-owned'
        marker = directory/(A+'.starting')
        other = '44444444-4444-4444-8444-444444444444'
        def finish(delay):
            self.assertFalse(self.deleted)
            marker.unlink()
        with patch.object(self.delete, 'marked', return_value=False), patch.object(self.delete, 'time') as clock:
            clock.monotonic.return_value = 0
            clock.sleep.side_effect = finish
            marker.write_text(json.dumps(dict(workflowId=other)))
            plan = self.request()
            self.assertEqual(clock.sleep.call_count, 1)
            marker.write_text(json.dumps(dict(workflowId=other)))
            self.delete.handle(self.home, self.env, dict(id=A, agent='codex', op='remove', plan=plan), True)
            self.assertEqual(clock.sleep.call_count, 2)
        self.assertEqual(self.deleted, [C, A])

    def test_unrelated_startup_rechecks_new_claims_before_removal(self):
        self.workflow()
        plan = self.request()
        directory = self.home/'history/codex/cx-workflow-owned'
        marker = directory/(A+'.starting')
        other = '44444444-4444-4444-8444-444444444444'
        marker.write_text(json.dumps(dict(workflowId=other)))
        def finish(delay):
            (directory/(A+'.json')).write_text(json.dumps(dict(agent='codex', id=A, workflowId=other)))
            marker.unlink()
        with patch.object(self.delete, 'marked', return_value=False), patch.object(self.delete, 'time') as clock:
            clock.monotonic.return_value = 0
            clock.sleep.side_effect = finish
            with self.assertRaisesRegex(ValueError, 'ownership mismatch'):
                self.delete.handle(self.home, self.env, dict(id=A, agent='codex', op='remove', plan=plan), True)
        self.assertFalse(self.deleted)

    def test_unrelated_startup_timeout_names_workflow_and_preserves_selection(self):
        root = self.workflow()
        marker = self.home/'history/codex/cx-workflow-owned'/(A+'.starting')
        other = '44444444-4444-4444-8444-444444444444'
        marker.write_text(json.dumps(dict(workflowId=other)))
        with patch.object(self.delete, 'marked', return_value=False), patch.object(self.delete, 'time') as clock:
            clock.monotonic.side_effect = [0, 14, 15]
            with self.assertRaisesRegex(ValueError, other+' is starting.*Try again'):
                self.request()
            clock.sleep.assert_called_once()
        self.assertTrue(root.exists() and marker.exists())
        self.assertFalse(self.deleted)

    def test_retry_after_process_death_during_claim_release(self):
        import signal
        self.workflow()
        directory = self.home/'history/codex/cx-workflow-owned'
        gate = directory/'.mutation'
        gate.mkdir()
        with self.assertRaisesRegex(ValueError, 'ownership is busy'):
            self.remove()
        gate.rmdir()
        claim = directory/(C+'.json')
        original = Path.unlink
        def interrupt(file, **kwargs):
            original(file, **kwargs)
            if file == claim:
                os.kill(os.getpid(), signal.SIGKILL)
        pid = os.fork()
        if not pid:
            try:
                with patch.object(Path, 'unlink', interrupt):
                    self.remove()
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), -signal.SIGKILL)
        self.assertFalse(claim.exists())
        with gate.open('rb') as active:
            self.delete.fcntl.flock(active, self.delete.fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, 'Active lock'):
                self.remove()
        self.request()
        self.assertTrue(gate.exists())
        self.remove()
        self.assertFalse(gate.exists())
        self.assertEqual(self.deleted, [C, A])

    def interrupt_after_native(self):
        native = self.delete.History.native

        def interrupt(helper, cli, sid, check=False):
            result = native(helper, cli, sid, check)
            if not check:
                raise InterruptedError()
            return result

        return patch.object(self.delete.History, 'native', interrupt)

    def test_interrupted_workflow_descendant_companions(self):
        import uuid
        root = self.workflow()
        child = str(uuid.uuid4())
        self.db[C] = [child]
        self.history.add(('codex', child))
        name = self.home/'history/codex/cx-names'/(child+'.json')
        name.parent.mkdir()
        name.touch()
        with self.interrupt_after_native(), self.assertRaises(InterruptedError):
            self.remove()
        self.assertEqual(self.history, {('codex', A)})
        self.assertTrue(name.exists())
        self.remove()
        self.assertFalse(name.exists())
        self.assertFalse(root.exists())
        self.assertEqual(self.deleted, [C, A])

    def test_interrupted_standalone_participant_companions(self):
        root = self.workflow()
        path = self.home/'conversations'/('codex-'+C+'.json')
        path.parent.mkdir()
        path.touch()
        with self.interrupt_after_native(), self.assertRaises(InterruptedError):
            self.remove(C)
        self.assertTrue(path.exists())
        self.remove(C)
        self.assertFalse(path.exists())
        self.assertTrue((root/'state.json').exists())
        self.assertEqual(self.history, {('codex', A)})
        self.assertEqual(self.deleted, [C])

    def test_interrupted_main_companions(self):
        directory = self.home/'conversations'
        directory.mkdir()
        for cli, other in [('codex', 'claude'), ('claude', 'codex')]:
            for retry in (True, False):
                with self.subTest(cli=cli, retry=retry):
                    self.history.update([(cli, A), (other, B), (cli, C)])
                    files = [directory/(cli+'-'+A+ext) for ext in
                             ('.json', '.handoff', '.park', '.parked', '.copy.scratch', '.0123abcd.restore', '.child-0123abcd')]
                    for file in files:
                        file.touch()
                    retained = directory/(cli+'-'+C+'.json')
                    retained.touch()
                    with self.interrupt_after_native(), self.assertRaises(InterruptedError):
                        self.remove(A, cli)
                    self.assertNotIn((cli, A), self.history)
                    with files[0].open('rb') as held:
                        self.delete.fcntl.flock(held, self.delete.fcntl.LOCK_EX)
                        with self.assertRaisesRegex(ValueError, 'Active lock'):
                            self.remove(A, cli)
                        self.assertTrue(all(file.exists() for file in files))
                    if retry:
                        self.remove(A, None)
                    else:
                        self.remove(B, other)
                    self.assertFalse(any(file.exists() for file in files))
                    self.assertFalse(list(directory.glob('*.deleting')))
                    self.assertTrue(retained.exists())
                    self.assertIn((cli, C), self.history)

    def test_marker_never_authorizes_native_deletion(self):
        directory = self.home/'conversations'
        directory.mkdir()
        marker = directory/('codex-'+A+'.deleting')
        scratch = marker.with_suffix('.copy.scratch')
        marker.touch()
        scratch.touch()
        self.history.update([('codex', A), ('codex', B)])
        self.remove(B)
        self.assertEqual(self.deleted, [B])
        self.assertTrue(marker.exists() and scratch.exists())
        marker.unlink()
        self.history.clear()
        self.remove(A)
        self.assertFalse(scratch.exists())
        with self.assertRaisesRegex(ValueError, 'Unknown starting conversation'):
            self.remove(A)

    def test_retry_after_each_cleanup_boundary(self):
        root = self.workflow()
        self.checkout(root)
        self.container = True
        (root/'host-service.json').write_text(json.dumps(dict(instance='a'*32)))
        artifacts = root/'artifacts'
        artifacts.mkdir()
        (artifacts/'saved').touch()
        artifacts.chmod(0o500)
        display = self.registry/(B+'.json')
        tail = self.registry/(B+'.tail')
        tail.write_text('last output')
        def interrupt(module, name, match):
            original = getattr(module, name)
            def fail(*args, **kwargs):
                result = original(*args, **kwargs)
                if match(*args, **kwargs):
                    raise InterruptedError()
                return result
            with patch.object(module, name, fail), self.assertRaises(InterruptedError):
                self.remove()
            self.assertIn(('codex', A), self.history)
        interrupt(self.delete, 'release', lambda *_: True)
        interrupt(self.delete.History, 'native', lambda helper, cli, sid, check=False: not check)
        interrupt(self.delete, 'git', lambda *args, **kw: 'remove' in args)
        interrupt(self.delete, 'git', lambda *args, **kw: 'update-ref' in args)
        interrupt(self.delete, 'command', lambda *args: 'rm' in args)
        interrupt(self.delete, 'walk_owned', lambda parent, name, **kw: kw['remove'] and kw.get('entry') == 'artifacts')
        interrupt(Path, 'unlink', lambda path, **kw: path == root/'state.json')
        self.assertTrue(display.exists())
        self.assertTrue(tail.exists())
        interrupt(Path, 'unlink', lambda path, **kw: path == tail)
        self.assertTrue(display.exists())
        self.assertFalse(tail.exists())
        interrupt(Path, 'unlink', lambda path, **kw: path == display)
        self.remove()
        self.assertEqual(self.deleted, [C, A])


if __name__ == '__main__':
    unittest.main()
