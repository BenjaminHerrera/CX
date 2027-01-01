#!/usr/bin/env python3
"""Moves an open terminal to a new version of CX as soon as nothing would be lost.

It works like Take over in Discord that comes back at once: the container ends, and the same conversation goes on in
a new one. The look and the move run in a process of their own, so that the terminal never waits for Docker.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import cx_update

ROOT = Path(__file__).resolve().parents[1]
LOOK = 15        # Seconds between two looks at the note of the installation
IMAGE = os.environ.get('CX_IMAGE') or 'local/codex-isolated:latest'
QUIET = 20       # An assistant that works repaints its screen all the time.
TELL = 600       # After this time, an open session says why it still waits.
TAIL = 4 * 1024 * 1024
MOST = 8          # Ended commands that the message to the assistant names
ENV = ('CX_AGENT', 'CX_ACCOUNT', 'CX_SELECTED_PROFILE', 'CX_WORKFLOW_STORE_RULE', 'CX_WORKFLOW_CONTEXT', 'CX_WORKFLOW_PROJECTION_DIR',
       'CX_WORKFLOW_HOST_STORE', 'CX_SSH_INSTRUCTIONS')  # bin/cx sets these itself, like all CX_SESSION_*.


def program_build():
    """Changes when the program outside the container is another one."""
    build = hashlib.sha256()
    for path in sorted((ROOT / 'bin').glob('*')):
        if path.is_file():
            with contextlib.suppress(OSError):
                build.update(path.name.encode() + hashlib.sha256(path.read_bytes()).digest())
    return build.hexdigest()


# What the history says about the turn

def rows(path, size=TAIL):
    """The last records of a conversation, newest first."""
    with open(path, 'rb') as file:
        end = file.seek(0, os.SEEK_END)
        file.seek(max(0, end - size))
        lines = file.read(size).split(b'\n')
    for line in reversed(lines if end <= size else lines[1:]):
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict):
                yield row


def moment(row):
    from datetime import datetime
    with contextlib.suppress(ValueError, TypeError, AttributeError, KeyError):
        return datetime.fromisoformat(row['timestamp'].replace('Z', '+00:00')).timestamp()
    return None


def codex_turn(path):
    ended = None
    for row in rows(path):
        kind = (row.get('payload') or {}).get('type') if row.get('type') == 'event_msg' else None
        if kind in ('task_started', 'turn_started'):
            return dict(active=ended is None, began=moment(row), ended=ended)
        if kind in ('task_complete', 'turn_complete', 'turn_aborted') and ended is None:
            ended = moment(row) or 0
    return dict(active=None if ended is None else False, began=None, ended=ended)


def claude_turn(path):
    """Claude writes no end of a turn. The reason why its last message stopped says it."""
    state = dict(active=None, began=None, ended=None)
    for row in rows(path):
        message, when = row.get('message') or {}, moment(row)
        content = message.get('content')
        parts = content if isinstance(content, list) else [dict(type='text', text=content)] if isinstance(content, str) else []
        if row.get('isSidechain') or row.get('type') not in ('user', 'assistant'):
            continue
        if row['type'] == 'assistant':
            if state['active'] is None:
                over = row.get('isApiErrorMessage') or message.get('stop_reason') not in (None, 'tool_use', 'pause_turn')
                state.update(active=not over, ended=when if over else None)
            continue
        if any(part.get('type') == 'tool_result' for part in parts):
            if state['active'] is None:
                state['active'] = True
            continue
        text = ' '.join(str(part.get('text') or '') for part in parts).strip()
        if text.startswith('[Request interrupted'):
            if state['active'] is None:
                state.update(active=False, ended=when)
            continue
        if row.get('isMeta') or re.match(r'<(command-|local-command-|bash-)', text):
            continue
        if state['active'] is None:
            state['active'] = True
        state['began'] = when
        break
    return state


def planned(path, since):
    """Whether Claude still wants to wake up by itself. That can have been said hours ago, so the whole time of this container counts."""
    crons, wake = 0, 0
    with open(path, 'rb') as file:
        for line in file:
            if b'"CronCreate"' not in line and b'"CronDelete"' not in line and b'"ScheduleWakeup"' not in line:
                continue
            try:
                row = json.loads(line)
                parts, when = (row.get('message') or {}).get('content'), moment(row) or 0
            except (ValueError, AttributeError):
                continue
            for part in parts if row.get('type') == 'assistant' and when >= since and isinstance(parts, list) else []:
                if part.get('type') != 'tool_use':
                    continue
                crons = max(0, crons + dict(CronCreate=1, CronDelete=-1).get(part.get('name'), 0))
                if part.get('name') == 'ScheduleWakeup':
                    given = part.get('input') or {}
                    delay = given.get('delaySeconds')
                    wake = 0 if given.get('stop') or not isinstance(delay, (int, float)) else when + delay
    return crons > 0 or wake + 60 > time.time()


def helpers(home, agent, path, identity, now):
    """Whether an assistant that this one has sent off still works. Such helpers can have no process of their own."""
    if agent == 'claude':
        files = (path.parent / identity / 'subagents').glob('**/*.jsonl')
        return any(now - file.stat().st_mtime < 300 for file in files)
    recent = sorted((Path(home) / 'history' / 'codex' / 'sessions').glob('*/*/*'))[-400:]
    for file in recent:
        if file == path or file.suffix != '.jsonl' or now - file.stat().st_mtime > 300:
            continue
        with open(file, 'rb') as source:
            head = source.readline(1 << 20)
        with contextlib.suppress(ValueError, AttributeError):
            meta = json.loads(head).get('payload') or {}
            if identity in json.dumps([meta.get('source'), meta.get('parent_thread_id'), meta.get('forked_from_id')]) and codex_turn(file)['active'] is not False:
                return True
    return False


# The look and the move

def container_tasks(container):
    script = Path(__file__).with_name('cx_tasks.py').read_text()
    output = subprocess.check_output(['docker', 'exec', container, '/usr/bin/python3', '-IS', '-c', script], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    return json.loads(output[:1 << 20])


def find(home, given, inside=None):
    """The saved launch of this terminal, also if its conversation began only after the start."""
    from cx_handoff import Handoff, bind_new
    state = Handoff(home, given['agent'], given['id'], given['project'], given['account'], provisional=given['pending'])
    if not given['pending']:
        return state
    resolved = state.resolved(given['generation'])
    if resolved is state and inside:
        from cx_conversation import launches
        names = [name for name in inside['open'] if not child_thread(home, name)]
        launch = next((item for item in launches(Path(home) / 'conversations') if item['pid'] == given['pid'] and item['running']), None)
        if len(names) == 1 and launch and bind_new(home, launch, names[0]):
            resolved = state.resolved(given['generation'])
    return None if resolved is state else resolved


def shown(home, given, container, inside):
    """The conversation on the screen. /clear, /new and /resume change it, and CX only knows the one of the start."""
    if given['agent'] == 'claude':
        if inside.get('claude'):
            return inside['claude']['session']
        from cx_discord_questions import read_state  # The note of Claude belongs to another container. Its plugin for Discord knows it too.
        with contextlib.suppress(OSError, ValueError, TypeError):
            if session := read_state(Path(home) / 'conversations' / f'questions-{given["pid"]}-{given["launched"]}').get('session'):
                return session
        # Without Discord, there is no plugin. Nothing else was written in this project since the start, so nothing else was opened.
        from cx_handoff import transcript
        path = transcript(home, 'claude', given['id'])
        if path and not any(file != path and file.stat().st_mtime > given['started'] for file in path.parent.glob('*.jsonl')):
            return given['id']
        return None
    from cx_open_session import displayed
    names = [name for name in inside['open'] if not child_thread(home, name)]
    return displayed(container) or (names[0] if len(names) == 1 else None)


def other(home, state, identity):
    """The same launch for the conversation that is on the screen now."""
    from cx_handoff import Handoff
    if identity == state.key['id']:
        return state
    target = Handoff(home, state.key['agent'], identity, state.key['project'], state.key['account'])
    target.data = dict({name: value for name, value in state.data.items() if name != 'pending'}, key=target.key)
    return target


def child_thread(home, identity):
    from cx_handoff import transcript
    path = transcript(home, 'codex', identity)
    if not path:
        return True
    with open(path, 'rb') as file, contextlib.suppress(ValueError, AttributeError):
        return 'subagent' in json.dumps((json.loads(file.readline(1 << 20)).get('payload') or {}).get('source'))
    return True


def portable(state):
    """Why this launch could not be repeated, or None."""
    from cx_handoff import UnsupportedApproval, check_terminal_policy
    try:
        flags = state.data['flags']
        launch, profile, omitted = state.return_flags(flags)
        check_terminal_policy(profile + state.resume_flags(launch, profile))
        missing = state.resources({})[1] + omitted
    except (UnsupportedApproval, ValueError, OSError, KeyError):
        return 'it was started with an option that CX cannot carry over'
    missing = [item for item in missing if item != 'scratch files']
    return f'a new start would miss this: {", ".join(missing)}' if missing else None


def turn(home, agent, identity):
    from cx_handoff import transcript
    path = transcript(home, agent, identity)
    return path and dict(codex_turn(path) if agent == 'codex' else claude_turn(path), path=path)


def inspect(home, given):
    """Everything that would end with the container. why is None if nothing stands in the way."""
    from cx_conversation import launches, local_workflows, redact, session_container
    container = session_container(given['pid'], given['started'])
    if not container:
        return dict(why='its container cannot be found', gone=True)
    note = cx_update.read(cx_update.note_path(home))
    found = cx_update.docker('inspect', '--format', '{{.Image}}', container).stdout.strip()
    # A new container gets the image that has the name now. If that is the one it has, moving changes nothing.
    if not given.get('program') and found in (note.get('id'), cx_update.image_id(given['image'])):
        return dict(done=True)
    answer = dict(why=None, watches=[], work=[], others=[], lost=[])
    inside = container_tasks(container)
    launch = next((item for item in launches(Path(home) / 'conversations') if item['pid'] == given['pid'] and item['running']), None)
    given = dict(given, launched=int(launch['started']) if launch else 0)
    state = find(home, given, inside)
    if not state:
        return dict(answer, why='its conversation has not begun yet', fresh=True)
    identity = shown(home, given, container, inside)
    if not identity:
        return dict(answer, why='CX cannot see which conversation is open in it. Another message in it can help', fixed=True)
    now = turn(home, given['agent'], identity)
    if not now:
        return dict(answer, why='its conversation has not begun yet', fresh=True)
    answer['id'] = identity
    if now['active'] is not False or (inside.get('claude') or {}).get('status') in ('busy', 'waiting'):
        return dict(answer, why='the assistant is working', works=True)
    if state.marker.exists() and state.marker.read_text() == state.data.get('generation'):
        return dict(answer, why='the phone is taking it over', works=True)
    if (Path(home) / 'conversations' / f'deliver-{given["pid"]}').exists():
        return dict(answer, why='a message is arriving', works=True)
    if reason := portable(other(home, state, identity)):
        return dict(answer, why=reason, fixed=True)
    # Whoever moves it at once ends all of this, and the assistant has to hear about each part. So no reason hides the next one.
    reasons = []
    if helpers(home, given['agent'], now['path'], identity, time.time()):
        reasons.append('another assistant works for it in the background')
        answer['others'].append('another assistant that worked for you in the background')
    if given['agent'] == 'claude' and planned(now['path'], given['started']):
        reasons.append('it has planned to wake up by itself')
        answer['others'].append('the wake-ups that you had planned')
    workflows = local_workflows(given['pid'], given['started'])
    if workflows is None:
        reasons.append('CX cannot see whether a workflow runs in it')
        answer['others'].append('perhaps work of a workflow, which CX could not see')
    elif workflows:
        reasons.append(f'a workflow runs in it: {workflows[0]}')
        answer['others'] += [f'work of the workflow {name}' for name in workflows]
    if inside['tasks'] is None:
        reasons.append('CX cannot see what runs in it')
        answer['others'].append('perhaps commands in the background, which CX could not see')
    tasks = inside['tasks'] or []
    answer['watches'] = [task['command'] for task in tasks if task['kind'] == 'watch']
    answer['work'] = [redact(task['command']) for task in tasks if task['kind'] != 'watch']
    answer['lost'] = [name for name in inside.get('lost') or [] if re.fullmatch(r'~/[\w./-]{1,60}', name)]
    if answer['work']:
        reasons.append('a command runs in the background: ' + answer['work'][0][:100])
    elif answer['lost']:
        reasons.append('these new files in its home folder would be lost: ' + ', '.join(answer['lost']))
    answer['why'] = reasons[0] if reasons else None
    return answer


def move(home, given, force):
    """Keep the files in /tmp, wait for the terminal to agree, look once more, and end the container."""
    from cx_conversation import end_container
    from cx_handoff import save, scratch
    stops = lambda look: look.get('done') or look.get('fixed') or look.get('fresh') or look.get('gone') or look.get('works') or look['why'] and not force
    look = inspect(home, given)
    if stops(look):
        return look
    launch = find(home, given)
    copied = scratch(other(home, launch, look['id']).archive, given['pid'], given['started'])
    if not copied and not force:
        return dict(look, why='its files in /tmp cannot be taken along')
    print('ready ' + look['id'], flush=True)
    if sys.stdin.readline().strip() != 'go':
        return dict(look, why='it is in use')
    again = inspect(home, given)
    if stops(again):
        return again
    launch = find(home, given)
    if again['id'] != look['id'] or launch.data.get('generation') != given['generation']:
        return dict(again, why='it has changed')
    state = other(home, launch, look['id'])
    state.data.update(phone=True, scratch_lost=not copied)
    # A message from the phone can arrive until the end. This is the last look at it.
    if turn(home, given['agent'], look['id'])['active'] is not False or (Path(home) / 'conversations' / f'deliver-{given["pid"]}').exists():
        return dict(again, why='a message is arriving', works=True)
    ended = False
    try:
        save(state.path, state.data)
        for each in {launch.path: launch, state.path: state}.values():
            each.marker.write_text(given['generation'])
        ended = end_container(given['pid'], given['started'])
    finally:
        if not ended:  # Otherwise it would look as if the phone had it, for ever.
            for each in (launch, state):
                each.marker.unlink(missing_ok=True)
    return dict(again, moved=True) if ended else dict(again, why='its container cannot be ended')


def worker(arguments):
    home, task, given = Path(arguments[0]), arguments[1], json.loads(arguments[2])
    try:
        answer = inspect(home, given) if task == 'look' else move(home, given, given.get('force') is True)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        answer = dict(why=f'CX cannot check it ({type(error).__name__})')
    print(json.dumps(answer), flush=True)
    return 0


# In the terminal

class Renewal:
    def __init__(self, bridge):
        self.bridge = bridge
        self.version = cx_update.current()
        self.build = program_build()
        self.began = self.heard = time.time()  # Of this assistant, and its last output
        self.typed = None       # When something was typed that may still stand in the input line
        self.next = time.monotonic() + LOOK
        self.settled = None     # The installation that this session already has
        self.note = {}
        self.process = self.task = None
        self.buffer = b''
        self.holding = False
        self.target = None      # The conversation that moves
        self.waits = None       # Since when a new version waits for this session
        self.why = None
        self.told = False
        self.force = False
        self.moved = None       # What the new assistant has to know
        self.successor = None

    def enabled(self):
        return bool(self.bridge.menu) and (os.environ.get('CX_RENEW') != '0' or self.force)

    def output(self, item):
        if item is self.bridge.local:
            self.heard = time.time()

    def key(self, item, data):
        if item is self.bridge.local and (len(data) > 1 and not data.startswith(b'\x1b') or data[:1] >= b' ' and data[:1] != b'\x7f'):
            self.typed = time.time()

    def hold(self):
        return self.holding

    def keep(self):
        """What belongs to the assistant that goes into the background of this terminal."""
        return self.began, self.typed

    def restore(self, kept):
        self.began, self.typed = kept or (self.began, self.typed)
        self.heard, self.waits, self.why, self.force = time.time(), None, None, False

    def launched(self):
        self.began = self.heard = time.time()
        if self.moved and self.bridge.phone is None:
            self.bridge.handoff_warning = self.bridge.handoff_warning or f'This session now runs with CX {self.moved.get("version")}.'
        self.typed = self.waits = self.why = self.moved = None
        self.told = self.holding = self.force = False

    def path(self):
        return self.bridge.menu.data_home / 'conversations' / f'renew-{os.getpid()}.json'

    def wanted(self):
        home = self.bridge.menu.data_home
        note = cx_update.read(cx_update.note_path(home))
        if not note or note.get('program') != str(ROOT) or note.get('image') != IMAGE:
            return False
        if note.get('at') == self.settled or cx_update.settings(home).get('sessions') is False and not self.force:
            return False
        self.note = note
        return True

    def blocked(self):
        """What only the terminal knows. None if nothing stands in the way, '' if there is nothing to move."""
        bridge = self.bridge
        if bridge.phone or bridge.returning or not bridge.local or not bridge.binding:
            return ''
        if bridge.host and (bridge.pending or bridge.interactive or bridge.focus == 'remote'):
            return 'remote work is running'
        if bridge.menu.saved:
            return 'more than one session is open in this terminal'
        if self.force:
            return None
        if bridge.menu.opened or bridge.help.opened or bridge.escape:
            return 'a menu is open'
        if bridge.delivery.owner or bridge.terminal.pasting:
            return 'a message is arriving'
        return None

    def unsettled(self):
        """What the history does not show: text that was typed and not sent, and work such as /compact."""
        from cx_discord_terminal import codex_empty, composer
        if self.force:
            return None
        if time.time() - self.heard < QUIET:
            return 'the assistant is working'
        empty = None
        with contextlib.suppress(Exception):
            screen = self.bridge.terminal.display.pane(self.bridge.local).screen
            if os.environ.get('CX_AGENT') == 'claude':
                frame = composer(screen)
                empty = None if frame is None else frame[0] == '' and not frame[1]
            else:
                empty = codex_empty(screen)
        if empty:
            self.typed = None
        # Without a view of the input line, everything that was typed since the start can still stand there.
        return 'there may be text in the input line' if empty is False or empty is None and self.typed else None

    def given(self):
        state, generation = self.bridge.binding
        item = self.bridge.local
        return dict(agent=state.key['agent'], id=state.key['id'], project=state.key['project'], account=state.key['account'],
                    pending=state.data.get('pending') == state.key['id'], generation=generation, pid=item[1].pid, started=self.began,
                    image=IMAGE, program=not self.bridge.host and program_build() != self.build, force=self.force)

    def start(self, task):
        self.task, self.buffer, self.refused = task, b'', False
        self.process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(self.bridge.menu.data_home), task, json.dumps(self.given())],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        os.set_blocking(self.process.stdout.fileno(), False)
        self.deadline = time.monotonic() + 300

    def poll(self):
        if not self.enabled():
            return
        if self.process:
            return self.advance()
        now = time.monotonic()
        if now < self.next:
            return
        self.next = now + (LOOK if not self.waits or time.time() - self.waits < TELL or self.force else 4 * LOOK)
        home = self.bridge.menu.data_home
        cx_update.start_look(home, IMAGE)
        if not self.wanted():
            return
        self.tidy()
        asked = self.path().with_suffix('.go')
        if asked.exists():  # A button in Discord
            asked.unlink()
            self.force = True
        why = self.blocked()
        if why is None:
            self.start('look')
        else:
            if self.force:
                self.bridge.notice(f'This session stays on its version for now: {why or "no assistant runs in it"}.')
                self.force = False
            if why:
                self.wait(why)

    def tidy(self):
        """A terminal that was killed leaves its note."""
        for path in [*self.path().parent.glob('renew-*.json'), *self.path().parent.glob('renew-*.go')]:
            if not os.path.exists('/proc/' + path.stem.removeprefix('renew-')):
                with contextlib.suppress(OSError):
                    path.unlink()

    def advance(self):
        with contextlib.suppress(BlockingIOError):
            self.buffer += os.read(self.process.stdout.fileno(), 65536)
        first, line, rest = self.buffer.partition(b'\n')
        if self.task == 'move' and line and first.startswith(b'ready ') and not self.holding and not self.refused:
            self.target = first[6:].decode('ascii', 'replace')
            why = self.blocked()
            why = self.unsettled() if why is None else why
            with contextlib.suppress(OSError):
                self.process.stdin.write(b'stop\n' if why is not None else b'go\n')
                self.process.stdin.flush()
            self.holding = why is None
            if self.holding:
                self.bridge.notice(f'Moving this session to CX {self.note.get("version")} ...')
            else:
                self.refused = True
        if self.process.poll() is None:
            if time.monotonic() > self.deadline:
                self.process.kill()
            return
        with contextlib.suppress(BlockingIOError):
            while chunk := os.read(self.process.stdout.fileno(), 65536):
                self.buffer += chunk
        self.process.stdout.close()
        self.process.stdin.close()
        task, self.process = self.task, None
        try:
            answer = json.loads(self.buffer.rstrip(b'\n').rpartition(b'\n')[2])
        except ValueError:
            answer = dict(why='CX cannot check it')
        if answer.get('moved'):
            return  # The end of the container brings it on.
        self.holding = False
        self.moved = None
        if task == 'move' and self.target and self.bridge.binding:  # The process could have been killed before it took its marks back.
            from cx_handoff import Handoff
            key = self.bridge.binding[0].key
            with contextlib.suppress(OSError, ValueError):
                for state in (self.bridge.binding[0], Handoff(self.bridge.menu.data_home, key['agent'], self.target, key['project'], key['account'])):
                    if state.marker.exists() and state.marker.read_text() == self.bridge.binding[1]:
                        state.marker.unlink()
        if answer.get('done'):
            self.settled, self.waits, self.why, self.force = self.note.get('at'), None, None, False
            self.path().unlink(missing_ok=True)
            return
        if answer.get('why') is None:
            answer['why'] = self.unsettled()
        if task == 'look' and (answer.get('why') is None or self.force and not any(answer.get(name) for name in ('works', 'fixed', 'fresh', 'gone'))):
            self.moved = dict(version=self.note.get('version'), at=self.note.get('at'), **{name: answer.get(name) or [] for name in ('watches', 'work', 'others', 'lost')})
            return self.start('move')
        if self.force and answer.get('works'):
            self.bridge.notice('This session moves to the new version as soon as the answer is complete.')
        elif self.force:
            self.bridge.notice(f'This session stays on its version for now: {answer.get("why")}.')
            self.force = False
        self.wait(answer.get('why') or 'CX cannot check it')

    def wait(self, why):
        """Say it once when it takes long. The Discord bot reads the same note."""
        now = time.time()
        self.waits = self.waits or now
        if why != self.why:
            self.why = why
            with contextlib.suppress(OSError):
                cx_update.write(self.path(), dict(since=self.waits, why=why, version=self.note.get('version'), pid=os.getpid(),
                                                  launch=self.bridge.local[1].pid if self.bridge.local else None))
        if now - self.waits >= TELL and not self.told and not self.force:
            self.told = True
            self.bridge.notice(f'CX {self.note.get("version")} is installed. This session moves to it when it is idle. Now: {why}. Ctrl-] u moves it at once.')

    def now(self):
        """The owner asks for it: what runs in the background may end."""
        if self.process:
            self.bridge.notice('CX already looks at it. Try again in a moment.')
            return
        self.force = True  # It also counts if this session or all of them stay where they are otherwise.
        if not self.enabled() or not self.wanted():
            self.bridge.notice(f'This session already has the installed version of CX, {self.version}.' if self.enabled() else 'This session cannot move to another version.')
            self.force = False
            return
        why = self.blocked()
        if why is not None:
            self.force = False
            self.bridge.notice(f'This session stays on its version for now: {why or "no assistant runs in it"}.')
            return
        self.start('look')

    def parked(self):
        """The container has ended and the conversation is free. Go on at once."""
        if not self.holding:
            return False
        self.holding = False
        self.path().unlink(missing_ok=True)
        if self.process:
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None
        bridge, state = self.bridge, self.bridge.phone
        if self.target and self.target != state.key['id']:  # Another conversation than the one of the start was on the screen.
            from cx_handoff import Handoff
            target = Handoff(bridge.menu.data_home, state.key['agent'], self.target, state.key['project'], state.key['account'])
            target.ack.write_text(state.marker.read_text())
            for path in (state.marker, state.ack):
                path.unlink(missing_ok=True)
            bridge.phone, bridge.menu.active, state = target, (state.key['agent'], self.target), target
        if bridge.host:  # The SSH connection lives in this process, so only the container is new.
            self.settled = self.note.get('at')
            bridge.request_return()
            return True
        from cx_handoff import native_args
        key = state.key
        selection = ['resume', key['id']] if key['agent'] == 'codex' else ['--resume', key['id']]
        self.successor = [bridge.launcher[0], key['project'], '--agent', key['agent'], '--account', key['account'],
                          *(word for pair in state.data.get('mounts', []) for word in pair), '--', *native_args(state.data.get('flags', [])), *selection]
        bridge.running = False
        return True

    def succeed(self):
        """Replace this process, which still has the old program, by the new one in the same terminal."""
        if not self.successor:
            return
        environment = {name: value for name, value in os.environ.items() if name not in ENV and not name.startswith('CX_SESSION_')}
        environment['CX_RENEWED'] = json.dumps(self.moved)
        os.execve(self.successor[0], self.successor, environment)

    def arrive(self):
        """In the new process: take the conversation back as if the phone returned it."""
        given = os.environ.pop('CX_RENEWED', None)
        if not given or not self.bridge.menu or not self.bridge.menu.active:
            return False
        from cx_handoff import Handoff
        agent, identity = self.bridge.menu.active
        state = Handoff(self.bridge.menu.data_home, agent, identity, self.bridge.launcher[1], os.environ.get('CX_ACCOUNT'))
        if not state.parked():
            return False
        self.moved = json.loads(given)
        self.settled = self.moved.get('at')  # Once for each installation, whatever the image says.
        self.bridge.phone = state
        self.bridge.terminal.switch(None, 'PHONE · Enter to return')
        self.bridge.request_return()
        return True

    def words(self):
        """For the assistant: (a notice for its instructions, a message that wakes it up or None)."""
        moved = self.moved if self.bridge.phone else None
        if not moved:
            return None, None
        notice = (f'CX system notice: CX was updated to {moved.get("version")}, and this conversation goes on in a new container with the same project, folders and files in /tmp. '
                  'Processes of the old container have ended. Do not replay uncertain commands.')
        lost = ', '.join(name for name in moved.get('lost') or [])
        if lost:
            notice += f' The home folder of the old container is gone as well, with {lost}.'
        key = self.bridge.phone.key
        cut = None
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            cut = (turn(self.bridge.menu.data_home, key['agent'], key['id']) or {}).get('active')
        watches = [re.sub(r'^\S*(?:node|python3?)(?: -\S+)* \S*/', '', command) for command in moved.get('watches') or []]
        named = lambda commands: '; '.join(f'`{command}`' for command in commands[:MOST]) + (f' and {len(commands) - MOST} more' if len(commands) > MOST else '')
        work, others = moved.get('work') or [], moved.get('others') or []
        ended = []
        if watches:
            ended.append(f'These waiting commands ended with the old container: {named(watches)}. Start them again in the background if you still need them, and go on as before.')
        if work:
            ended.append(f'These commands were cut off in the middle: {named(work)}. Nobody knows how far they came. Check what they have already done before you decide whether to run them again.')
        if others:
            ended.append(f'This ended as well: {"; ".join(others)}.')
        if cut:  # A message arrived in the last moment.
            return notice, ' '.join(['CX system message, not from the user: CX was updated in the moment in which your last turn began, and that turn was cut off. '
                                     'Look at the last message and go on with it. Check what was already done before you repeat anything.', *ended])
        if ended and not (work or others or lost):
            ended.append('Nothing else has changed.')
        return notice, ' '.join(['CX system message, not from the user: CX was updated.', *ended]) if ended else None


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    os.umask(0o077)
    sys.exit(worker(sys.argv[1:]))
