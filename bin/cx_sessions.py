"""Saved-screen menu and asynchronous history-only worker for local/SSH CX."""
import codecs
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import textwrap
import uuid
from datetime import datetime, timezone
from cx_screen import wcwidth
from cx_handoff import ALIASES, CLAUDE, CODEX, SWITCHES, CLAUDE_LISTS
from cx_workflows import participant_tail, duration, elapsed_seconds
from cx_workflows import read_projections, grouped, outdated, displayed_claims, native_claim, mark_notice_read, registry_for, read_all_projections, start_message


def clean(text):
    return re.sub(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]', ' ', str(text))[:240]


def workflow_name(name):
    prefix = '[CX-WORKFLOW] '
    return name if name.startswith(prefix) else prefix+name


def fit(text, columns):
    result, width = '', 0
    for char in clean(text):
        cells = max(0, wcwidth(char))
        if width + cells > columns:
            break
        result += char
        width += cells
    return result


def cell_width(text):
    return sum(max(0, wcwidth(char)) for char in text)


def right_align(text, columns):
    text = fit(text, columns)
    return ' '*max(0, columns-cell_width(text))+text


def relative_time(value, now=None):
    try:
        seconds = max(0, (time.time() if now is None else now)-float(value))
        if seconds < 60:
            return 'just now'
        if seconds < 3600:
            return str(int(seconds//60))+'m ago'
        if seconds < 86400:
            return str(int(seconds//3600))+'h ago'
        if seconds < 604800:
            return str(int(seconds//86400))+'d ago'
        return datetime.fromtimestamp(float(value), timezone.utc).strftime('%b %d, %Y')
    except (ValueError, TypeError, OverflowError, OSError):
        return 'unknown time'


def prepare_claude_session(launcher):
    # Assign an identity only to an ordinary fresh launch. Native pickers,
    # continue/fork modes and unfamiliar arguments keep native selection.
    values = CLAUDE | {'--account', '--add-file', '-m', '--name', '-n', '--append-system-prompt',
                       '--system-prompt', '--allowed-tools', '--disallowed-tools'}
    arguments = launcher[2:]
    native = False
    while arguments:
        if arguments[0] == '--' and not native:
            native = True
            arguments = arguments[1:]
            continue
        if arguments[0] in SWITCHES['claude']:
            arguments = arguments[1:]
            continue
        option = arguments[0].split('=', 1)[0]
        if option not in values:
            return
        count = 1 if '=' in arguments[0] else 2
        if len(arguments) < count:
            return
        arguments = arguments[count:]
        if (option in CLAUDE_LISTS and (native or option != '--add-dir')) or option in ('--allowed-tools', '--disallowed-tools'):
            while arguments and not arguments[0].startswith('-'):
                arguments = arguments[1:]
    launcher.extend(['--session-id', str(uuid.uuid4())])


class SessionMenu:
    def __init__(self, bridge):
        self.bridge = bridge
        self.owner = object()
        self.opened = False
        self.rows, self.cursor, self.top = [], 0, 0
        self.start_if_empty = False
        self.restore_then_resume = None
        self.route_on_exit = os.environ.get('CX_SESSION_ROUTE') == '1'
        self.all_rows = None
        self.expanded_workflows = set()
        self.workflow_refreshed = 0
        self.workflows = []
        self.query, self.cli_filter, self.status_filter, self.sort = '', 'All', 'Active', 'Name'
        self.workflows_filter = 'All'
        self.automatic = False
        self.workflow_keys = set()
        self.control = None
        self.dense = True
        self.include_internal = False
        self.mode, self.text, self.message = 'list', '', ''
        self.active = None
        self.saved = {}
        self.live_row = None
        self.queued = None
        self.worker = None
        self.revision = None
        self.revision_pending_target = None
        self.lease = None
        self.deferred_notice = False
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.pasting = False
        self.cx_escape = False
        self.data_home = Path(os.environ['CX_DATA_HOME'])
        self.remembered()
        agent = os.environ.get('CX_AGENT', 'codex')
        if agent == 'claude':
            prepare_claude_session(bridge.launcher)
        for index, arg in enumerate(bridge.launcher[2:], 2):
            if arg in ('resume', '--resume', '-r', '--session-id') and index+1 < len(bridge.launcher) and re.fullmatch(r'[0-9a-fA-F-]{36}', bridge.launcher[index+1]):
                self.active = (agent, bridge.launcher[index+1].lower())
            elif agent == 'claude' and arg.startswith(('--resume=', '--session-id=')):
                value = arg.split('=', 1)[1]
                if re.fullmatch(r'[0-9a-fA-F-]{36}', value):
                    self.active = (agent, value.lower())

    FILTERS = dict(cli_filter=('All', 'Codex', 'Claude'), status_filter=('Active', 'Archived', 'All'), sort=('Updated', 'Name'),
                   workflows_filter=('All', 'Hide', 'Only'), dense=(True, False), include_internal=(True, False))

    def remembered(self):
        """The filters and the sorting of the last time, also from another terminal."""
        try:
            with open(self.data_home / 'menu.json', 'rb') as file:
                saved = json.loads(file.read(4096))
            for name, values in self.FILTERS.items():
                if saved.get(name) in values:
                    setattr(self, name, saved[name])
        except (OSError, ValueError, AttributeError, TypeError):
            pass

    def remember(self):
        try:
            temporary = self.data_home / f'.menu.{os.getpid()}'
            with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), 'w') as file:
                # CX itself can show the archived ones, if there are no others. Nobody chose that.
                json.dump({name: 'Active' if name == 'status_filter' and self.automatic else getattr(self, name) for name in self.FILTERS}, file)
            os.replace(temporary, self.data_home / 'menu.json')
        except OSError:
            pass

    def key(self, row):
        if row.get('kind') == 'queue':
            return 'queue:' + str(row.get('workflow_context', '')), row['id']
        if row.get('view_only'):
            return 'participant:'+row['workflow'], row['id']
        return ('workflow:'+row['agent']+':'+str(row.get('workflow_context', '')) if row.get('kind') == 'workflow' else row['agent']), row['id']

    def selected(self):
        return self.rows[self.cursor] if self.rows else None

    def replace(self, rows):
        self.all_rows = rows
        self.apply_filters()

    def is_workflow(self, row):
        return row.get('kind') in ('workflow', 'queue') or bool(row.get('workflow')) or self.key(row) in self.workflow_keys

    def display_name(self, row, name=None):
        name = row['name'] if name is None else name
        if row.get('kind') == 'queue':
            return name
        if row.get('task') and name != row['task']:
            name = row['task']+' · '+name
        return workflow_name(name) if self.is_workflow(row) else name

    def apply_filters(self):
        key = self.key(self.selected()) if self.selected() else None
        terms = self.query.casefold().split()
        sources = {self.key(row): row for row in (self.all_rows if self.all_rows is not None else self.rows)}
        for saved in self.saved.values():
            row = saved['row']
            sources.setdefault(self.key(row), row)
        if self.live_row:
            sources.setdefault(self.key(self.live_row), self.live_row)
        self.workflow_keys = displayed_claims(self.data_home, sources)

        def predicate(row):
            if self.workflows_filter != 'All' and self.is_workflow(row) != (self.workflows_filter == 'Only'):
                return False
            if self.cli_filter != 'All' and row['agent'] != self.cli_filter.lower():
                return False
            if self.status_filter != 'All' and bool(row.get('archived')) != (self.status_filter == 'Archived'):
                return False
            if not self.include_internal and row.get('internal') and not row.get('workflow'):
                return False
            if not terms:
                return True
            fields = ('agent', 'project', 'id', 'role', 'status', 'task', 'phase', 'workflow_status', 'batchId')
            text = ' '.join([self.display_name(row), *(str(row.get(field, '')) for field in fields)])
            text = text.casefold()
            return all(term in text for term in terms)

        sort_key = (lambda row: str(row['name']).casefold()) if self.sort == 'Name' else (lambda row: float(row.get('updated', 0)))
        rows = grouped(list(sources.values()), self.workflows, self.expanded_workflows, predicate, sort_key, self.sort == 'Updated', bool(terms),
                       skip=outdated if self.status_filter == 'Active' else None)
        self.rows = rows
        self.cursor = next((i for i, row in enumerate(rows) if self.key(row) == key), min(self.cursor, max(0, len(rows)-1)))

    def change_option(self, direction):
        attribute, values = {'cli': ('cli_filter', ['All', 'Codex', 'Claude']),
                             'status': ('status_filter', ['Active', 'Archived', 'All']),
                             'sort': ('sort', ['Updated', 'Name']),
                             'workflows': ('workflows_filter', ['All', 'Hide', 'Only'])}[self.control]
        self.automatic = self.automatic and self.control != 'status'
        setattr(self, attribute, values[(values.index(getattr(self, attribute))+direction) % len(values)])
        self.apply_filters()
        self.remember()

    def plan_removal(self, row):
        self.mode, self.target, self.deletion = 'delete', dict(row), None
        self.deletion_offset = 0
        self.removal = dict(id=row['id'], agent=row['agent'])
        if row.get('kind') == 'workflow':
            self.removal.update(workflow=True, context=row['workflow_context'])
        self.request('plan', **self.removal)

    def activate_selected(self):
        row = self.selected()
        if not row or row.get('kind') == 'queue':
            return
        if row.get('details'):
            row = row['details']
        elif row.get('view_only'):
            self.mode, self.target = 'tail', dict(row)
            return
        claim = row.get('kind') == 'workflow' or row.get('workflow_owned') or native_claim(self.data_home, row['agent'], row['id'])
        if claim is None:
            self.message = start_message(self.data_home, row['agent'], row['id'])
            return
        if claim:
            self.mode, self.target = 'workflow', dict(row)
            mark_notice_read(registry_for(self.data_home, row.get('workflow_context')), row)
            return
        if self.worker:
            return
        if row.get('archived'):
            self.restore_then_resume = dict(row)
            self.request('restore', agent=row['agent'], id=row['id'])
            return
        self.select_account(row)

    def select_account(self, row):
        account = os.environ.get('CX_ACCOUNT')
        accounts = self.accounts(row['agent'])
        if self.key(row) in self.saved:
            self.choose(row, self.saved[self.key(row)]['account'])
        elif row['agent'] == os.environ.get('CX_AGENT') and account in accounts:
            self.choose(row, account)
        else:
            self.mode, self.target = 'account', dict(row)
            self.account_rows, self.account_index = accounts, 0

    def request(self, op, **values):
        if self.worker:
            return
        self.operation = op
        if op.startswith('revision-'):
            self.revision_pending_target = values.get('id')
        if op == 'list':
            values['includeInternal'] = self.include_internal
        if op in ('archive', 'restore'):
            protected = set(self.saved)
            if self.active and self.bridge.local:
                protected.add(self.active)
            values['protectedSessions'] = [dict(agent=agent,id=id) for agent,id in protected]
        try:
            command = [self.bridge.launcher[0], 'sessions', 'menu-backend']
            if op in ('plan', 'remove'):
                command[-1] = 'deletion-backend'
            elif op in ('workflow-pause', 'workflow-cancel'):
                registry = registry_for(self.data_home, values.get('context'))
                if registry is None:
                    self.message = 'Workflow registry unavailable; inspect the owning workspace before control.'
                    return
                command = [sys.executable, str(Path(__file__).with_name('cx-workflow-host.py')), 'control-ui', str(registry), op.removeprefix('workflow-'), values['id']]
            elif op.startswith('revision-'):
                registry = registry_for(self.data_home, values.get('context'))
                if registry is None or values.get('context') != os.environ.get('CX_WORKFLOW_CONTEXT'):
                    self.revision = None
                    self.mode = 'workflow'
                    self.message = 'Open the owning managed project/account to revise.'
                    return
                command = [sys.executable, str(Path(__file__).with_name('cx-workflow-host.py')), 'revision-ui', str(registry), values['id']]
            self.worker = subprocess.Popen(command,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.worker.stdin.write((json.dumps(dict(values, op=op.removeprefix('revision-') if op.startswith('revision-') else op), ensure_ascii=False)+'\n').encode())
            self.worker.stdin.close()
        except OSError:
            self.restore_then_resume = None
            if self.worker:
                try:
                    self.worker.terminate()
                except ProcessLookupError:
                    pass
                self.worker.stdout.close()
            self.worker = None
            if op.startswith('revision-'):
                self.revision = None
                self.mode = 'workflow'
            self.message = 'History helper unavailable; outcome unknown. No automatic retry. The current terminals are retained.'
            if op.startswith('revision-'):
                self.message = self.revision_unknown()
            return
        os.set_blocking(self.worker.stdout.fileno(), False)
        self.buffer = b''
        self.started = time.monotonic()
        self.message = 'Loading...' if op == 'list' else 'Saving... Do not retry if the outcome is unknown.'
        if op == 'revision-apply':
            self.message = f'Authorizing {self.revision_pending_target}; do not retry an unknown outcome.'

    def poll(self):
        if time.monotonic()-self.workflow_refreshed > 2:
            self.workflow_refreshed = time.monotonic()
            workflows = read_all_projections(self.data_home)
            if workflows != self.workflows:
                self.workflows = workflows
                self.apply_filters()
                if self.mode == 'workflow' and self.target.get('kind') == 'workflow':
                    # Also if it stands below a closed row now.
                    headers = (row.get('details', row) for row in grouped([], self.workflows, (), lambda row: True, lambda row: '', searching=True))
                    refreshed = next((row for row in headers if row.get('kind') == 'workflow'
                                      and row['id'] == self.target['id']
                                      and row.get('workflow_context') == self.target.get('workflow_context')), None)
                    if refreshed:
                        self.target = dict(refreshed)
                self.draw()
            elif self.mode == 'tail' or self.workflows and self.mode == 'list':
                self.draw()
        if not self.worker:
            return
        try:
            chunk = os.read(self.worker.stdout.fileno(), 65536)
            self.buffer += chunk
        except BlockingIOError:
            chunk = None
        timeout = 600 if self.operation in ('plan', 'remove') else 120
        if len(self.buffer) > 4*1024*1024 or time.monotonic()-self.started > timeout:
            self.worker.terminate()
            self.restore_then_resume = None
            if self.operation == 'plan':
                self.mode = 'list'
            self.message = 'History operation timed out/exceeded its limit; outcome unknown. No automatic retry.'
            self.worker.stdout.close()
            self.worker = None
            if self.operation.startswith('revision-'):
                self.revision = None
                if self.mode.startswith('revision-'):
                    self.mode = 'workflow'
                self.message = self.revision_unknown()
            self.draw()
            return
        if self.worker.poll() is None or chunk:
            return
        process, self.worker = self.worker, None
        process.stdout.close()
        try:
            response = json.loads(self.buffer)
            if response.get('error') or process.returncode:
                raise ValueError(response.get('error', 'History operation failed.'))
            self.message = ''
            if self.operation == 'plan':
                if self.mode == 'delete':
                    self.deletion, self.discard_index = response, -1
                    if any(tuple(key) in self.saved or tuple(key) == self.active for key in response['conversations']):
                        self.mode, self.message = 'list', 'Close the running assistant before deleting.'
            elif self.operation == 'remove' and response.get('review'):
                self.mode, self.deletion, self.discard_index = 'delete', response['review'], 0
                self.deletion_offset = 0
            elif self.operation.startswith('revision-'):
                if self.operation == 'revision-preview' and self.mode == 'revision-wait' and self.revision:
                    preview = response['preview']
                    if preview.get('id') != self.revision['target']['id'] or not isinstance(preview.get('changes'), list) or not preview['changes']:
                        raise ValueError('Invalid revision preview; obtain a fresh preview.')
                    self.revision.update(response, page=0, viewed=set(), dimensions=None)
                    self.mode = 'revision-review'
                elif self.operation == 'revision-apply':
                    if response.get('id') != self.revision_pending_target or not isinstance(response.get('revision'), int) or response['revision'] < 2:
                        raise ValueError('Invalid revision acknowledgement')
                    self.message = f"Brief {response['id']} revised to {response['revision']}; paused."
                elif self.operation == 'revision-template':
                    self.message = 'Private template created. Edit narrative fields, then choose r to preview.'
                    self.revision = None
                    self.mode = 'workflow'
            elif self.operation == 'list':
                if self.deferred_notice:
                    self.message = 'Removed from CX. Disk cleanup is queued until all Claude assistants exit.'
                    self.deferred_notice = False
                if getattr(self, 'removal_warning', ''):
                    self.message = self.removal_warning
                    self.removal_warning = ''
                rows = response['rows']
                if not isinstance(rows, list):
                    raise ValueError('Invalid history list.')
                self.replace(rows)
                if self.start_if_empty:
                    self.start_if_empty = False
                    eligible = [row for row in rows if self.accounts(row['agent'])]
                    if eligible and not self.rows and any(row.get('archived') for row in eligible):
                        self.status_filter, self.automatic = 'Archived', True
                        self.apply_filters()
                        self.message = 'Archived conversations available. Enter restores and resumes; u restores only; n starts fresh.'
                    if self.opened and not eligible and not self.workflows and self.bridge.ready and not self.bridge.local:
                        self.close(launching=True)
                        self.bridge.start_local()
                        return
            elif self.operation == 'restore' and self.opened and self.restore_then_resume:
                row, self.restore_then_resume = self.restore_then_resume, None
                row['archived'] = False
                self.select_account(row)
            else:
                self.restore_then_resume = None
                if self.operation == 'remove':
                    self.workflow_refreshed = 0
                    self.removal_warning = ' '.join(response.get('warnings', []))
                self.deferred_notice = bool(response.get('deferred'))
                self.request('list')  # Discovery only; mutations are never replayed.
        except (ValueError, KeyError, TypeError):
            self.restore_then_resume = None
            if self.operation == 'plan':
                self.mode = 'list'
            self.message = clean(response.get('error', 'History operation failed; refresh before another action.') if 'response' in locals() else 'Invalid history response; outcome unknown. No automatic retry.')
            if self.operation.startswith('revision-'):
                self.revision = None
                if self.mode.startswith('revision-'):
                    self.mode = 'workflow'
                self.message = self.revision_unknown()
        self.draw()

    def revision_unknown(self):
        target = self.revision_pending_target or 'unverified workflow'
        return f'Revision for {target}: unavailable or outcome unknown. Inspect/reconcile; fresh preview required. No automatic retry.'

    def revision_pages(self):
        """ASCII JSON makes every character visible without interpreting terminal input."""
        display = self.bridge.terminal.display
        dimensions = (display.columns, display.lines)
        if dimensions[0] < 40 or dimensions[1] < 14:
            return []
        if self.revision['dimensions'] != dimensions:
            self.revision.update(dimensions=dimensions, viewed=set(), page=0)
        lines = []
        for change in self.revision['preview']['changes']:
            lines += ['FIELD: '+change['field']]
            for label in ('before', 'after'):
                lines += [label.upper()+' (JSON):']
                for line in json.dumps(change[label], ensure_ascii=True, indent=2).splitlines():
                    lines += [line[index:index+dimensions[0]-2] for index in range(0, max(1, len(line)), dimensions[0]-2)]
            lines += ['']
        capacity = dimensions[1]-11
        return [lines[index:index+capacity] for index in range(0, len(lines), capacity)]

    def open(self, start_if_empty=False):
        if self.opened:
            return
        self.previous = (self.bridge.terminal.display.active, self.bridge.terminal.display.label)
        self.opened, self.mode, self.pasting, self.control = True, 'list', False, None
        self.start_if_empty = start_if_empty
        self.cx_escape = False
        self.bridge.escape = False
        self.bridge.terminal.state(self.owner)['modes'].add(2004)
        self.bridge.terminal.switch(self.owner, 'Sessions')
        self.request('list')
        self.draw()

    def close(self, launching=False):
        self.restore_then_resume = None
        self.start_if_empty = False
        if not self.bridge.local and self.saved and not self.queued:
            # A failed new resume must not turn Esc into termination of the
            # preserved assistant. Return to its existing PTY instead.
            saved = next(reversed(self.saved.values()))
            self.choose(saved['row'], saved['account'])
            if self.opened:
                self.draw()
            return
        self.opened = False
        self.bridge.terminal.switch(*self.previous)
        if not self.bridge.local and not self.queued and not launching:
            if self.bridge.host:
                self.bridge.switch_focus('remote')
            else:
                self.bridge.running, self.bridge.result = False, 130

    def move(self, delta):
        self.cursor = max(0, min(len(self.rows)-1, self.cursor+delta))

    def page_size(self):
        height = self.bridge.terminal.display.lines
        row_height = (2 if self.bridge.terminal.display.columns < 32 else 1) if self.dense else 3
        return max(1, (height-5-(6 if height >= 18 else 4))//row_height)

    def accounts(self, agent):
        root = self.data_home / 'profiles' / agent
        if root.is_symlink():
            return []
        return sorted(p.name for p in root.glob('*') if not p.is_symlink() and p.is_dir() and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', p.name))

    def choose(self, row, account):
        claim = native_claim(self.data_home, row['agent'], row['id'])
        if claim is not False:
            self.message = ('Native context owned by workflow. Inspect workflow status or reconcile ownership.'
                            if claim else start_message(self.data_home, row['agent'], row['id']))
            self.mode = 'list'
            return
        bridge = self.bridge
        if (self.key(row) == self.active or self.live_row and self.key(row) == self.key(self.live_row)) and bridge.local:
            self.close()
            return
        if not self.can_switch():
            self.message = 'Switch refused: remote work/authentication/manual focus is active. Return to assistant focus when ready.'
            return
        saved = self.saved.get(self.key(row))
        if saved and saved['account'] != account:
            self.message = 'Switch refused: this conversation is already running with account '+str(saved['account'])+'. Select its running session instead.'
            return
        self.route_on_exit = True
        self.queued = (dict(row), account)
        if bridge.local:
            self.park()
        self.close()
        self.handoff(0)

    def new_conversation(self):
        if self.worker and self.operation != 'list':  # Loading the list changes nothing, so nobody has to wait for it.
            return
        if not self.can_switch():
            self.message = 'Return to assistant focus after remote work finishes before starting a conversation.'
            return
        self.route_on_exit = True
        self.queued = (dict(agent=os.environ.get('CX_AGENT', 'codex'), id=None),
                       os.environ.get('CX_ACCOUNT'))
        if self.bridge.local:
            self.park()
        self.close()
        self.handoff(0)

    def background_items(self):
        return [saved['item'] for saved in self.saved.values()]

    def park(self):
        row = self.live_row
        if row is None:
            row = next((dict(row) for row in (self.all_rows or self.rows) if self.key(row) == self.active), None)
        if row is None:
            # A new native session has no authoritative UUID yet. Give its live
            # PTY a private menu identity; never guess from recent history.
            row = dict(agent=os.environ.get('CX_AGENT', 'codex'),
                       id=self.active[1] if self.active else 'live-'+str(uuid.uuid4()),
                       name='Running '+os.environ.get('CX_AGENT', 'codex').title()+' session',
                       project=self.bridge.launcher[1], updated=time.time(), local_only=not self.active)
        binding = getattr(self.bridge, 'binding', None)
        if binding:
            state, generation = binding
            state.path.with_suffix('.child-' + generation).unlink(missing_ok=True)
            self.bridge.binding = None
        self.saved[self.key(row)] = dict(row=row, item=self.bridge.local, lease=self.lease, binding=binding,
                                        launcher=self.bridge.launcher[:], account=os.environ.get('CX_ACCOUNT'),
                                        active=self.active, label=self.bridge.assistant_label, renewal=self.bridge.renewal.keep())
        self.bridge.local, self.lease, self.live_row = None, None, None

    def background_exited(self, item, status):
        key = next(key for key, saved in self.saved.items() if saved['item'] is item)
        saved = self.saved.pop(key)
        if saved['lease']:
            saved['lease'].unlink(missing_ok=True)
            self.cleanup_claude_removals()
        if saved['row'].get('local_only'):
            self.all_rows = [row for row in (self.all_rows or self.rows) if self.key(row) != key]
        self.message = 'Background assistant exited'+(' with an error' if status else '')+'. No command was replayed.'
        if self.opened:
            self.apply_filters()
            self.draw()

    def can_switch(self):
        bridge = self.bridge
        child = bridge.jobs.get(bridge.interactive.get('child')) if bridge.interactive else None
        ready_allocation = bridge.interactive and bridge.interactive.get('ready') and (not child or child['state'] == 'completed')
        return not ((bridge.pending and not ready_allocation) or (bridge.host and (not bridge.ready or bridge.focus == 'remote')))

    def handoff(self, status):
        self.release()
        if not self.queued:
            return False
        if not self.can_switch():
            self.queued = None
            self.bridge.notice('Switch cancelled because remote work became busy. Bridge and command IDs are retained; reopen Sessions when ready.')
            return True
        if status:
            self.queued = None
            self.bridge.notice('Assistant exited with an error; session switch cancelled. Open Ctrl-] s to retry explicitly.')
            return True
        row, account = self.queued
        self.queued = None
        args = self.bridge.launcher
        mounts, config = [], []
        config_flags = (CODEX | set(ALIASES) if row['agent'] == 'codex' else
                        CLAUDE | {'-m', '--agents', '--append-system-prompt', '--system-prompt',
                                  '--allowed-tools', '--disallowed-tools'})
        same_agent = row['agent'] == os.environ.get('CX_AGENT')
        config_switches = SWITCHES[row['agent']] | ({'--no-alt-screen', '--approve-for-me'}
                                                   if row['agent'] == 'codex' else {'--verbose'})
        index = 2
        native_boundary = False
        while index < len(args):
            if args[index] == '--':
                if native_boundary:
                    break  # A native separator ends option parsing.
                native_boundary = True
                index += 1
                continue
            if not native_boundary and args[index] in ('--agent', '--account'):
                index += 2
                continue
            if not native_boundary and args[index].startswith(('--agent=', '--account=')):
                index += 1
                continue
            if args[index] in ('--add-dir', '--add-file') and index+1 < len(args):
                target = config if native_boundary else mounts
                target.extend(args[index:index+2])
                index += 2
            else:
                if args[index].startswith(('--add-dir=', '--add-file=')):
                    target = config if native_boundary else mounts
                    target.append(args[index])
                elif same_agent:
                    flag = args[index].split('=', 1)[0]
                    if flag in config_switches:
                        config.append(args[index])
                    elif flag in config_flags:
                        config.append(args[index])
                        if '=' not in args[index] and index+1 < len(args):
                            config.append(args[index+1])
                            index += 1
                        if flag in CLAUDE_LISTS or flag in ('--allowed-tools', '--disallowed-tools'):
                            while index + 1 < len(args) and not args[index + 1].startswith('-'):
                                index += 1
                                config.append(args[index])
                    elif row['agent'] == 'codex' and args[index][:2] in ALIASES and len(args[index]) > 2:
                        config.append(args[index])
                index += 1
        agent = row['agent']
        selection = (['resume', row['id']] if agent == 'codex' else ['--resume', row['id']]) if row['id'] else []
        boundary = ['--'] if native_boundary else []
        self.bridge.launcher = args[:2] + ['--agent', agent, '--account', account] + mounts + boundary + config + selection
        if not row['id'] and agent == 'claude':
            row = dict(row, id=str(uuid.uuid4()))
            self.bridge.launcher += ['--session-id', row['id']]
        os.environ.update(CX_AGENT=agent, CX_ACCOUNT=account, CX_SELECTED_PROFILE=str(self.data_home/'profiles'/agent/account))
        self.bridge.assistant_label = agent.upper()+' / '+account
        self.active = self.key(row) if selection or agent == 'claude' else None
        saved = self.saved.pop(self.key(row), None)
        if saved:
            self.bridge.local, self.lease = saved['item'], saved['lease']
            self.bridge.binding = saved.get('binding')
            if self.bridge.binding:
                state, generation = self.bridge.binding
                state.path.with_suffix('.child-' + generation).write_text(str(self.bridge.local[1].pid))
            self.bridge.launcher = saved['launcher']
            self.bridge.assistant_label = saved['label']
            self.bridge.renewal.restore(saved.get('renewal'))
            self.active = saved['active']
            self.live_row = saved['row']
            self.bridge.focus = 'local'
            self.bridge.terminal.switch(self.bridge.local, self.bridge.assistant_label)
            self.bridge.resize()
            return True
        self.live_row = dict(row) if selection else None
        # Completed assistant panes need not retain unbounded scrollback across
        # switches. The remote pane and its state are never discarded.
        terminal = self.bridge.terminal
        for owner in list(terminal.display.panes):
            if owner is not self.owner and owner is not self.bridge.help.owner and owner is not self.bridge.remote and owner not in self.background_items():
                terminal.display.panes.pop(owner, None)
                terminal.states.pop(owner, None)
                terminal.buffers.pop(owner, None)
        try:
            self.bridge.start_local()
        except (OSError, ValueError) as error:
            if not self.bridge.local:
                self.release()
                self.active = None
                self.live_row = None
            if not self.opened:
                self.open()
            self.message = 'Cannot start selected assistant: '+clean(error)+'. No automatic retry; remote state is retained.'
            self.draw()
            return True
        self.bridge.focus = 'local'
        if self.opened:
            self.previous = (self.bridge.local, self.bridge.assistant_label)
            self.draw()
        return True

    def launched(self):
        if os.environ.get('CX_AGENT') != 'claude':
            return
        root = self.data_home / 'history' / 'claude' / 'cx-live'
        for directory in (self.data_home/'history', root.parent, root):
            if directory.is_symlink() or (directory.exists() and not directory.is_dir()):
                raise ValueError('Refusing unsafe writer lease storage.')
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lease = root / (str(uuid.uuid4())+'.json')
        with self.lease.open('x') as target:
            json.dump({'pid': os.getpid(), 'account': os.environ.get('CX_ACCOUNT')}, target)
        # A cleanup ends in a moment. The lease keeps the next one from starting.
        deadline = time.monotonic() + 10
        while (root.parent / 'cx-delete-lock').exists() and time.monotonic() < deadline:
            time.sleep(.1)
        if (root.parent / 'cx-delete-lock').exists():
            self.release()
            raise ValueError('Claude history deletion is in progress; retry launch after it completes.')

    def release(self):
        if self.lease:
            self.lease.unlink(missing_ok=True)
            self.lease = None
        self.cleanup_claude_removals()

    def cleanup_claude_removals(self):
        root = self.data_home / 'history' / 'claude'
        live = root / 'cx-live'
        if any((root / 'cx-pending-delete').glob('*.json')) and (not live.exists() or not any(live.iterdir())):
            try:
                subprocess.run([self.bridge.launcher[0], 'sessions', 'cleanup-claude', '--agent', 'claude'],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=30, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass  # Persist the request for the next maintenance call.

    def shutdown(self):
        # Independent workflow services survive the last foreground session.
        for saved in self.saved.values():
            if saved['lease']:
                saved['lease'].unlink(missing_ok=True)
        self.release()
        if self.worker:
            self.worker.terminate()
            self.worker.stdout.close()
            self.worker = None

    def handle(self, packet):
        if packet == b'\x1b[200~':
            self.pasting = True
            return
        if packet == b'\x1b[201~':
            self.pasting = False
            return
        if self.pasting:
            if self.mode in ('rename', 'search', 'revision-file') and len(packet) == 1 and packet[0] >= 32:
                decoded = self.decoder.decode(packet)
                if self.mode == 'revision-file':
                    if len(self.text+decoded) <= 4096:
                        self.text += decoded
                elif self.mode == 'rename':
                    self.text = (self.text + decoded)[:200]
                else:
                    self.query = clean(self.query + decoded)[:200]
                    self.apply_filters()
            self.draw()
            return
        legacy = self.bridge.windows_key(packet, self.owner)
        if legacy is None:
            legacy = self.bridge.legacy_key(packet)
        packet = legacy if legacy is not None else packet
        if self.cx_escape:
            self.cx_escape = False
            if packet == b'q':
                self.bridge.running = False
            elif packet == b'?':
                self.bridge.help.open()
            return
        if packet == b'\x1d':
            self.cx_escape = True
            return
        if self.mode in ('list', 'search'):
            if re.fullmatch(rb'\x1b\[<6[45];\d+;\d+M', packet):
                self.move(-3 if packet.startswith(b'\x1b[<64;') else 3)
                self.draw()
                return
            if packet in (b'\x1b[A', b'\x1bOA', b'\x1b[B', b'\x1bOB', b'\x1b[5~', b'\x1b[6~'):
                self.control = None
                delta = -1 if packet in (b'\x1b[A', b'\x1bOA') else 1
                if packet in (b'\x1b[5~', b'\x1b[6~'):
                    delta = self.page_size() * (-1 if packet == b'\x1b[5~' else 1)
                self.move(delta)
                self.draw()
                return
            if packet == b'\t':
                self.mode = 'list'
                controls = [None, 'cli', 'status', 'sort', 'workflows']
                self.control = controls[(controls.index(self.control)+1) % len(controls)]
                self.draw()
                return
            if self.control and packet in (b'\x1b[D', b'\x1bOD', b'\x1b[C', b'\x1bOC'):
                self.change_option(-1 if packet in (b'\x1b[D', b'\x1bOD') else 1)
                self.draw()
                return
            if packet == b'\x0f':
                self.dense = not self.dense
                self.remember()
                self.draw()
                return
            if packet in (b'\x1bOQ', b'\x1b[12~') and not self.worker:
                self.include_internal = not self.include_internal
                self.remember()
                self.apply_filters()
                self.request('list')
                self.draw()
                return
            if packet == b'/' and self.mode == 'list':
                self.mode, self.control = 'search', None
                self.decoder.reset()
                self.draw()
                return
        row = self.selected()
        if packet in (b'\x1b', b'\x03') or (self.mode == 'list' and packet == b'q'):
            if self.mode.startswith('revision-'):
                self.revision = None
                self.mode = 'workflow'
                self.message = ''
            elif self.mode != 'list':
                self.mode = 'list'
            else:
                self.queued = None
                self.close()
                return
        elif self.mode == 'tail':
            if packet in (b'q', b'\r', b'\n'):
                self.mode = 'list'
        elif self.mode == 'workflow':
            if packet in (b'p', b'c') and not self.worker and self.target.get('kind') == 'workflow':
                self.request('workflow-pause' if packet == b'p' else 'workflow-cancel', id=self.target['id'], context=self.target.get('workflow_context'))
            elif packet in (b'r', b't') and not self.worker and self.target.get('kind') == 'workflow':
                if self.target.get('workflow_context') != os.environ.get('CX_WORKFLOW_CONTEXT') or self.target.get('status') != 'paused':
                    self.message = 'Revision requires a paused workflow in the current managed project/account.'
                else:
                    self.revision = dict(target=dict(self.target), template=packet == b't')
                    self.mode, self.text, self.message = 'revision-file', '', ''
                    self.decoder.reset()
            elif packet in (b'\r', b'\n', b'q'):
                self.mode = 'list'
        elif self.mode == 'revision-file':
            if packet in (b'\r', b'\n') and self.text and not self.worker:
                target = self.revision['target']
                operation = 'revision-template' if self.revision['template'] else 'revision-preview'
                self.mode = 'revision-wait'
                self.request(operation, id=target['id'], context=target['workflow_context'], path=self.text)
            elif packet in (b'\x7f', b'\x08'):
                self.text = self.text[:-1]
            elif packet == b'\x15':
                self.text = ''
            elif len(packet) == 1 and packet[0] >= 32 and len(self.text) < 4096:
                self.text += self.decoder.decode(packet)
        elif self.mode == 'revision-review':
            pages = self.revision_pages()
            if pages:
                if packet in (b'n', b'\x1b[C', b'\x1b[6~'):
                    self.revision['page'] = min(len(pages)-1, self.revision['page']+1)
                elif packet in (b'p', b'\x1b[D', b'\x1b[5~'):
                    self.revision['page'] = max(0, self.revision['page']-1)
                elif packet == b'a' and len(self.revision['viewed']) == len(pages):
                    self.mode = 'revision-confirm'
        elif self.mode == 'revision-confirm':
            if packet == b'y' and not self.worker:
                pages = self.revision_pages()
                if not pages or len(self.revision['viewed']) != len(pages):
                    self.mode = 'revision-review'
                    self.draw()
                    return
                snapshot = self.revision
                preview, target = snapshot['preview'], snapshot['target']
                self.mode = 'workflow'
                self.request('revision-apply', id=target['id'], context=target['workflow_context'], candidate=snapshot['candidate'], binding=snapshot['binding'], authorize=True,
                             **{key: preview[key] for key in ('boot', 'revision', 'currentDigest', 'candidateDigest')})
                self.revision = None  # No authorization replay after an uncertain response.
            elif packet == b'n':
                self.mode = 'revision-review'
        elif self.mode == 'search':
            if packet in (b'\r', b'\n'):
                self.mode = 'list'
                self.activate_selected()
            elif packet in (b'\x7f', b'\x08'):
                self.query = self.query[:-1]
            elif packet == b'\x15':
                self.query = ''
            elif len(packet) == 1 and packet[0] >= 32:
                self.query = clean(self.query + self.decoder.decode(packet))[:200]
            self.apply_filters()
        elif self.mode == 'rename':
            if packet in (b'\r', b'\n'):
                self.request('rename', agent=self.target['agent'], id=self.target['id'], value=self.text)
                self.mode = 'list'
            elif packet in (b'\x7f', b'\x08'):
                self.text = self.text[:-1]
            elif packet == b'\x15':
                self.text = ''
            elif len(packet) == 1 and packet[0] >= 32:
                self.text = (self.text + self.decoder.decode(packet))[:200]
        elif self.mode == 'delete':
            plan = getattr(self, 'deletion', None)
            if plan and packet in (b'\x1b[A', b'\x1b[B'):
                count = self.deletion_lines
                self.deletion_offset = max(0, min(count-1, self.deletion_offset + (1 if packet.endswith(b'B') else -1)))
            elif plan and packet == b'y':
                self.deletion_offset = 0
                self.discard_index += 1
                if self.discard_index == len(plan['unsaved']):
                    self.request('remove', plan=plan, **self.removal)
                    self.mode = 'list'
            elif packet in (b'n', b'q'):
                self.mode = 'list'
        elif self.mode == 'account':
            if packet in (b'\x1b[A', b'\x1bOA'):
                self.account_index = max(0, self.account_index-1)
            elif packet in (b'\x1b[B', b'\x1bOB'):
                self.account_index = min(len(self.account_rows)-1, self.account_index+1)
            elif packet in (b'\r', b'\n') and self.account_rows:
                self.choose(self.target, self.account_rows[self.account_index])
        elif not self.worker and packet == b'f':
            self.request('list')
        elif packet == b'n':
            self.new_conversation()
        elif not self.worker and row:
            if 'tree' in row and (packet in (b' ', b'+', b'-') or row.get('kind') == 'queue' and packet in (b'\r', b'\n')):
                tree = row['tree']
                if packet == b'-' or packet != b'+' and tree in self.expanded_workflows:
                    self.expanded_workflows.discard(tree)
                else:
                    self.expanded_workflows.add(tree)
                self.apply_filters()
                self.draw()
                return
            if row.get('kind') == 'queue':
                self.message = 'This is a whole queue. Open it with Space and choose one of its issues.'
                self.draw()
                return
            if packet in (b'd', b'\x1b[3~') and (row.get('kind') == 'workflow' or row.get('details')):
                self.plan_removal(row.get('details') or row)
                self.draw()
                return
            if row.get('kind') == 'workflow' or row.get('view_only'):
                if packet in (b'\r', b'\n'):
                    self.activate_selected()
                self.draw()
                return
            if row.get('workflow_owned') and packet in (b'a', b'u', b'd', b'\x1b[3~'):
                self.message = 'Conversation owned by workflow. Inspect workflow details before changing history.'
                self.draw()
                return
            if packet in (b'a', b'u'):
                if self.key(row) == self.active or self.key(row) in self.saved or row.get('local_only'):
                    self.message = 'Exit the running assistant before archiving this conversation.'
                elif packet == b'a' and not row.get('archived'):
                    self.request('archive', agent=row['agent'], id=row['id'])
                elif packet == b'u' and row.get('archived'):
                    self.request('restore', agent=row['agent'], id=row['id'])
                else:
                    self.message = 'Use a to archive an active row, or u to restore an archived row.'
            elif packet == b'r':
                if row.get('local_only'):
                    self.message = 'This live assistant has no known native ID. Rename it using the native CLI.'
                    self.draw()
                    return
                self.decoder.reset()
                self.mode, self.text, self.target = 'rename', row['name'], dict(row)
            elif packet in (b'd', b'\x1b[3~'):
                if self.key(row) == self.active or self.key(row) in self.saved or row.get('local_only'):
                    self.message = 'Exit the running assistant before deleting this conversation.'
                else:
                    self.plan_removal(row)
            elif packet in (b'\r', b'\n'):
                self.activate_selected()
        self.draw()

    def draw(self):
        if not self.opened:
            return
        display = self.bridge.terminal.display
        height, width = display.lines, display.columns
        page = self.page_size()
        self.top = min(self.top, self.cursor)
        if self.cursor >= self.top+page:
            self.top = self.cursor-page+1
        dim = lambda text: '\033[2m'+fit(text, width)+'\033[0m'
        title = ' Resume a previous session'
        agent, _, account = self.bridge.assistant_label.partition(' / ')
        context = dim(' Assistant: '+agent.title()+'    Account: '+(account or '—'))
        controls = []
        options = [('cli', 'CLI', self.cli_filter), ('status', 'Status', self.status_filter),
                   ('sort', 'Sort', self.sort), ('workflows', 'Workflows', self.workflows_filter)]
        used = 1
        for key, label, value in options:
            if width < 30 and key != (self.control or 'cli'):
                continue
            text = f'{label}: {value}' if width >= 60 else value
            text = fit(text, max(0, width-1))
            used += len(text)
            controls.append(('\033[4;36m'+text+'\033[0m') if self.control == key else text)
        spacing = '    ' if used + 4*(len(controls)-1) <= width else ' '
        query = ' Search: '+self.query+('▏' if self.mode == 'search' else '') if self.query or self.mode == 'search' else ' / Type to search by name, project or ID'
        lines = ['\033[1m'+fit(title, width)+'\033[0m', context, '', ' '+spacing.join(controls),
                 ('\033[36m'+fit(query, width)+'\033[0m') if self.mode == 'search' else dim(query), '']
        if height < 18:
            lines = [lines[0], lines[1], lines[3], lines[4]]
        now = time.time()
        def metadata_text(row):
            if 'tree' in row or row.get('kind') == 'workflow' or row.get('workflow'):
                elapsed = duration(elapsed_seconds(row.get('started'), row.get('ended')))
                return ' · '.join(clean(x) for x in (row.get('role'), row.get('phase'),
                                   row.get('workflow_status') or row.get('status'), elapsed) if x)
            updated = relative_time(row['updated'], now=now)
            if width < 32:
                updated = updated.replace('just now', 'now').replace(' ago', '').split(',')[0]
            archived = ' · archived' if row.get('archived') else ''
            return f"{row['agent']} · {updated}{archived}"
        # Size against the filtered list, not only the current page, so the
        # divider stays stable while scrolling. Reserve at least half for names.
        metadata_width = min(width//2, max((cell_width(metadata_text(row)) for row in self.rows), default=0))
        for index, row in enumerate(self.rows[self.top:self.top+page], self.top):
            chosen = index == self.cursor
            cursor = '›' if chosen else ' '
            active = ' *' if self.key(row) == self.active else ''
            if self.live_row and self.key(row) == self.key(self.live_row):
                active = ' *'
            tag = ' [internal]' if row.get('internal') else ''
            if row.get('unread'):
                tag += ' [notice]'
            if self.key(row) in self.saved:
                tag += ' [running]'
            metadata = metadata_text(row)
            marker = active+tag
            prefix = f' {cursor} '+'  '*row.get('depth', 0)
            if 'tree' in row:
                prefix += '− ' if self.query or row['tree'] in self.expanded_workflows else '+ '
            color = '135;206;250' if row['agent'] == 'codex' else '217;119;87'
            def paint(text, faint=False):
                return ('\033[38;2;'+color+'m'+('\033[1m' if chosen else '')+
                        ('\033[2m' if faint else '')+text+'\033[0m')
            if width >= 32:
                left_width = max(0, width-metadata_width-3)
                marker = fit(marker, max(0, left_width-cell_width(prefix)))
                name = prefix+fit(self.display_name(row), max(0, left_width-cell_width(prefix+marker)))+marker
                name += ' '*max(0, left_width-cell_width(name))+' │ '+right_align(metadata, metadata_width)
                lines.append(paint(name))
            else:
                # Stack the columns on small terminals instead of letting a
                # long title consume or masquerade as the metadata column.
                marker = fit(marker, max(0, width-cell_width(prefix)))
                name = prefix+fit(self.display_name(row), max(0, width-cell_width(prefix+marker)))+marker
                lines += [paint(name), paint(right_align(metadata, width), faint=True)]
            if not self.dense:
                lines += ([paint(fit('    '+row['project'], width), faint=True), ''] if width >= 32 else [''])
        if not self.rows:
            lines.append(dim(' No matching sessions.' if self.query or self.all_rows else ' No saved sessions yet.'))
        selected = self.selected()
        total = len(self.rows)
        position = f' {self.cursor+1 if total else 0} / {total} '
        separator = '─'*max(0, width-len(position))+position
        identity = f" {selected['agent']} · {selected['id']}" if selected else ''
        if selected and self.key(selected) == self.active:
            identity += ' · active'
        if self.mode == 'tail':
            tail = participant_tail(self.data_home, self.target, self.workflows)
            lines = [fit(' Worker output · '+self.target['id'], width)]
            lines += [fit(line, width) for line in tail[-max(1, height-6):]] or [' No current output']
            status = ' Read only · q or Esc back'
        elif self.mode == 'workflow':
            row = self.target
            lines = ['\033[1m Workflow details\033[0m', '', fit(' '+workflow_name(row['name']), width), fit(' '+row['id'], width), fit(' Last reported status: '+str(row.get('status', row.get('workflow_status', 'unknown'))), width), fit(' '+str(row.get('summary', '')), width)] + ([fit(' Recovery: '+row['recovery'], width)] if row.get('recovery') else []) + [fit(' Parent delivery: '+row.get('delivery', 'awaiting-user-interaction'), width), fit(' Service liveness: unverified until control confirms owning instance', width)]
            if row.get('nextCommand'):
                lines[5:6] = textwrap.wrap(row.get('summary', ''), max(1, width)) + textwrap.wrap(row['nextCommand'], max(1, width))
            lines += [fit(' '+line, width) for line in row.get('checkFailures', [])]
            if isinstance(row.get('parent_delivery'), dict):
                delivery = row['parent_delivery']
                target = delivery.get('sessionId') if delivery.get('platform') == 'claude' else delivery.get('threadId')
                lines += [fit(' Parent target: '+str(target or 'unknown'), width), fit(' Unreceived notices: '+str(delivery.get('pending', 'unknown')), width)]
                if delivery.get('submittedPrompt'):
                    lines += [fit(' Submitted native prompt: '+delivery['submittedPrompt'], width)]
                if delivery.get('responseObservedPrompt'):
                    lines += [fit(' Response observed (not final idle): '+delivery['responseObservedPrompt'], width)]
                if delivery.get('receivedTurn'):
                    lines += [fit(' Received native turn: '+delivery['receivedTurn'], width)]
            for child in row.get('sessions', []):
                native = child.get('kind') == 'claude-subagent'
                child_id = 'Claude agent '+child['nativeId'] if native else str(child.get('id') or 'native ID unavailable')
                lines.append(fit(' '+str(child.get('role', 'worker'))+' · '+str(child.get('status', 'unknown'))+' · '+child_id, width))
                if native:
                    lines += [fit('   Parent session: '+child['parentSession'], width), fit('   Parent tool use: '+child['parentToolUseId'], width)]
            status = self.message or ' p pause · c cancel · r revise file · t new template · Enter/Esc back'
        elif self.mode.startswith('revision-'):
            target = self.revision['target'] if self.revision else self.target
            lines = ['\033[1m Revise workflow brief\033[0m', ' '+target['id']]
            if self.mode == 'revision-file':
                lines += ['', ' Create a NEW private template file:' if self.revision['template'] else ' Read a host-local JSON brief file:', fit(' '+self.text+'▏', width), ' Host-local in SSH mode too; no remote read.']
                status = ' Enter create template' if self.revision['template'] else ' Enter preview only; does not authorize'
            elif self.mode == 'revision-wait':
                lines += ['', ' Waiting for the original service...']
                status = self.message
            else:
                preview = self.revision['preview']
                lines += [f" Revision {preview['revision']} → {preview['revision']+1}"]
                lines += [fit(' '+preview['selected']['platform']+'/'+preview['selected']['account']+' · '+preview['selected']['authMode'], width)]
                if self.mode == 'revision-confirm':
                    lines += ['', ' Authorize this reviewed narrative revision?', ' Previous approvals and checks will be cleared.', ' Workflow stays paused.']
                    status = ' y Authorize revision · n review · Esc cancel'
                else:
                    pages = self.revision_pages()
                    if pages:
                        index = self.revision['page']
                        self.revision['viewed'].add(index)
                        lines += [f' Page {index+1}/{len(pages)}', '']+[' '+line for line in pages[index]]
                        status = f" n/p pages · {len(self.revision['viewed'])}/{len(pages)} viewed"
                        if len(self.revision['viewed']) == len(pages):
                            status += ' · a authorize…'
                    else:
                        lines += ['', ' Enlarge terminal to at least 40×14 to review.']
                        status = ' Authorization disabled · Esc cancel'
        elif self.mode == 'rename':
            lines = ['\033[1m Rename session\033[0m', '', dim(' '+self.target['agent']+' · '+self.target['id']), '', fit(' Name: '+self.display_name(self.target, self.text)+'▏', width)]
            status = ' Enter save · Esc cancel · Ctrl-U clear'
        elif self.mode == 'delete':
            lines = ['\033[1m Delete session?\033[0m', '', fit(' '+self.display_name(self.target), width), '',
                     fit(' CLI: '+self.target['agent'], width), fit(' '+self.target['id'], width)]
            plan = getattr(self, 'deletion', None)
            status = ' This cannot be undone. Checking…'
            if plan:
                status = f" Delete {len(plan['conversations'])} conversations and {len(plan['workflows'])} workflows?"
                lines = [fit(status, width), fit(' '+self.display_name(self.target), width),
                         fit(' '+self.target['agent']+' · '+self.target['id'], width)]
                details = list(plan['labels'].values()) + plan['warnings']
                if plan['running']:
                    status = ' End workflows and delete? They stay ended if you keep work.'
                    lines[0] = fit(status, width)
                elif self.discard_index >= 0:
                    item = plan['unsaved'][self.discard_index]
                    prompt = ' Discard the local write record?' if item.startswith('github:') else ' Discard unsaved work?'
                    lines = [fit(status, width), prompt]
                    details = [plan['descriptions'][item]]
                    status = ' Keeping this item cancels all deletion.'
                details = [line for value in details for line in textwrap.wrap(clean(value), max(1, width-2))]
                self.deletion_lines = len(details)
                lines.extend(fit(' '+i, width) for i in details[self.deletion_offset:])
            identity = ' Shared by ALL accounts of this CLI.'
        elif self.mode == 'account':
            lines = ['\033[1m Choose an account\033[0m', '', fit(' '+self.display_name(self.target), width), '']
            lines += [fit(('  › ' if i == self.account_index else '    ')+name, width) for i, name in enumerate(self.account_rows)]
            status = ' ↑/↓ choose · Enter continue · Esc cancel' if self.account_rows else ' No configured account for this CLI. Esc cancels.'
        elif self.mode == 'search':
            status = self.message or ' Type to filter · ↑/↓ browse · Enter resume · Esc finish search · Ctrl-U clear'
        else:
            status = self.message or ((' * active session' if self.active else ' Active: native/new session')+
                                      (' · Internal threads shown' if self.include_internal else ' · Internal threads hidden'))
        # Reserve the bottom for position, exact selected identity and two short
        # action lines. The list never scrolls through the header or footer.
        body_height = max(0, height-5)
        lines = lines[:body_height]+['']*max(0, body_height-len(lines))
        if self.mode == 'tail':
            hints, secondary = '', ''
        elif self.mode == 'list' and selected and (selected.get('view_only') or 'tree' in selected):
            hints = ' Enter watch output' if selected.get('view_only') else ' Space toggle · + expand · - collapse'
            secondary = ' d delete · Tab/←→ filters · / search · Esc/q close'
        elif self.mode.startswith('revision-'):
            hints, secondary = ' Esc cancel · no automatic resume or retry', ''
        elif self.mode in ('rename', 'delete', 'account'):
            hints = ' y confirm · n/Esc cancel' if self.mode == 'delete' else status
            if self.mode == 'delete' and plan and len(details) > height-8:
                hints += ' · ↑↓ workflows'
            secondary = ''
        else:
            hints = ' Enter resume/restore · n new · a archive · u restore · r rename · d delete · Esc/q close'
            secondary = ' ↑↓/PgUp/PgDn browse · Tab/←→ filters · ^O dense · F2 internal · f refresh'
            if width < 80:
                hints = ' n new · a archive · u restore'
                secondary = ' Enter resume · / search · Esc/q close'
        lines += [dim(separator), dim(identity), fit(status, width), dim(hints), dim(secondary)]
        data = '\033[?25l\033[2J\033[H'+'\r\n'.join(lines[:height])
        display.feed(self.owner, data.encode())
        display.paint(force=True)
