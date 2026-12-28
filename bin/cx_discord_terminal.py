"""Host side of Claude terminal delivery. Only the host can request keystrokes."""
import json
import os
import re
import stat
import time

import cx_discord_questions as plugin


DELIVERY_TIMEOUT = 10


class Changed(Exception):
    """A known change of session or turn makes further typing unsafe."""


def shortcut(home, account):
    path = home / 'profiles' / 'claude' / account / 'home/keybindings.json'
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > plugin.LIMIT:
                raise ValueError('Invalid Claude keybindings')
            bindings = json.loads(stream.read(plugin.LIMIT))['bindings']
    except FileNotFoundError:
        return b'\x13'
    key = 'ctrl+s'
    for entry in bindings:
        for name, action in entry['bindings'].items():
            if action == 'chat:submit' or name.lower() in ('enter', 'return'):
                raise ValueError('Unsupported submit shortcut')
            if action == 'chat:stash':
                key = name.lower()
            elif name.lower() == key:
                key = None
    # Avoid terminal signals, chords and ambiguous escape sequences.
    if key and re.fullmatch(r'ctrl\+[abefghklnoprstuwxy]', key):
        return bytes([ord(key[-1]) - 96])
    raise ValueError('Unsupported draft shortcut')


def command(text):
    return bool(re.search(r'[\x00-\x09\x0b-\x1f\x7f-\x9f]', text)
                or re.match(r'^[\s\ufeff\u200b-\u200f\u2060]*[/!#&?]', text))


def composer(screen):
    """Claude 2.1.358 draws the editor between two rules around its cursor."""
    lines = screen.display
    bars = [i for i, line in enumerate(lines) if re.fullmatch('─{12,}', line.strip())]
    if len(bars) < 2:
        return
    top, bottom = bars[-2:]
    if not top < screen.cursor.y < bottom or not lines[top+1].startswith('❯'):
        return
    footer = ' '.join(lines[bottom+1:]).lower()
    if any(word in footer for word in ('cancel', 'confirm', 'select', 'accept suggestion', 'navigate', 'interrupt')):
        return
    draft = '\n'.join([lines[top+1][1:].strip(), *(line.rstrip() for line in lines[top+2:bottom])])
    if not draft and screen.cursor.x != 2:
        return
    return draft, 'draft stashed' in ' '.join(lines[max(0, top-2):top]).lower()


class Delivery:
    """Advance on the supervisor thread. Never share pending input between PTYs."""
    def __init__(self):
        self.owner = None
        self.held = bytearray()
        self.due = 0

    def hold(self, data):
        if self.owner:
            self.held.extend(data)
            return True
        self.due = time.monotonic() + .35
        return False

    def poll(self, bridge):
        now = time.monotonic()
        if not self.owner and (now < self.due or not bridge.menu or not bridge.local or bridge.phone
                               or bridge.terminal.pasting or bridge.terminal.input or bridge.escape):
            return
        try:
            if not self.owner:
                self.due = now + .15
                self.start(bridge, now)
            elif self.owner is bridge.local and now >= self.due:
                self.advance(bridge, now)
            elif self.owner is not bridge.local:
                self.release(bridge)
        except Exception:
            # A closed child, unavailable plugin or unexpected frame must
            # never bring down the supervisor or repeat an uncertain write.
            self.release(bridge)

    def release(self, bridge):
        owner, self.owner = self.owner, None
        data, self.held = bytes(self.held), bytearray()
        if data and owner is bridge.local:
            bridge.keyboard(data)

    def checked(self, state):
        if (state.get('session') != self.request['session'] or state.get('generation') != self.request['generation']
                or state.get('owner') != self.request['owner'] or state.get('until', 0) <= time.time()):
            raise Changed('Claude session changed')
        if state['turn'] != self.request.get('stop') or (state['asks'] and not self.request.get('stop')):
            raise Changed('Claude turn changed')

    def start(self, bridge, now):
        home, pid = bridge.menu.data_home, bridge.local[1].pid
        path = home / 'conversations' / f'deliver-{pid}'
        if path.with_suffix('.stop').is_file():
            path = path.with_suffix('.stop')
        if not path.is_file() or path.is_symlink():
            return
        with path.open('rb') as stream:
            self.request = request = json.loads(stream.read(plugin.LIMIT))
        self.root = path.parent / f'questions-{pid}-{int(request["started"])}'
        state = plugin.read_state(self.root)
        self.checked(state)
        if request.get('stop'):
            path.unlink()
            bridge.deliver_terminal(bridge.local, b'\x1b')
            return
        if bridge.menu.opened or bridge.help.opened:
            return
        screen = bridge.terminal.display.pane(bridge.local).screen
        frame = composer(screen)
        if not frame or (frame[0] and frame[1]):
            path.with_suffix('.waiting').touch(mode=0o600)
            return
        draft, stashed = frame
        text = request['text']
        if command(text):
            raise ValueError('Command')
        key = shortcut(home, request['account'])
        self.parts = [f'/cx-questions/{name}' for name in request['images']]
        if text:
            self.parts.append(text)
        # At the start of the line a suggestion and a real draft look
        # alike. Probe with stash only when the single slot is free.
        self.hint = draft if screen.cursor.x == 2 and not stashed else None
        self.stashed = bool(draft or stashed)
        self.deadline = now + DELIVERY_TIMEOUT
        self.submitted = False
        self.pasted = 0
        path.unlink()  # Claim once, before the first byte.
        self.owner = bridge.local
        self.due = now + .4
        if draft:
            bridge.deliver_terminal(self.owner, key)
        else:
            self.advance(bridge, now)

    def matches(self, draft):
        # A failed image conversion leaves a slash-prefixed path. Never
        # submit it, a partial paste, or another editor's text.
        images = min(self.pasted, len(self.request['images']))
        for _ in range(images):
            match = re.match(r'\[Image #\d+\]\s*', draft)
            if not match:
                return False
            draft = draft[match.end():]
        if self.pasted == images:
            return not draft
        text = self.request['text']
        return (''.join(draft.split()) == ''.join(text.split()) or
                bool(re.fullmatch(r'\[Pasted text #\d+[^\]]*\]', draft)))

    def ready(self, frame, screen):
        if not frame:
            return False
        if self.hint:
            # Stash left a suggestion unchanged. A delayed stash can
            # still appear while Claude processes the paste.
            if not self.pasted and frame == (self.hint, False) and screen.cursor.x == 2:
                self.stashed = False
                return True
            if frame[1]:
                self.stashed = True
        if frame[1] and self.stashed and not self.pasted and screen.cursor.x == 2:
            # The stash took the draft and CX holds the keyboard. Any text
            # at the start is a new suggestion, which the paste replaces.
            return True
        return frame[1] == self.stashed and self.matches(frame[0])

    def advance(self, bridge, now):
        if now >= self.deadline:
            self.release(bridge)
            return
        # Keep draining the PTY and holding keyboard input. Only observations
        # may be retried. No terminal write belongs inside this try block.
        self.due = now + .05
        screen = bridge.terminal.display.pane(self.owner).screen
        frame = composer(screen)
        if not self.submitted and not frame:
            footer = ' '.join(screen.display[-3:]).lower()
            if any(word in footer for word in ('esc to cancel', 'enter to confirm', 'esc to interrupt')):
                self.release(bridge)
                return
        try:
            with plugin.update(self.root, timeout=0) as state:
                if self.submitted:
                    if state.get('submission') == self.request['client']:
                        self.checked(state)
                        return
                else:
                    self.checked(state)
                    if not self.ready(frame, screen):
                        return
                    if not self.parts:
                        state['submission'] = self.request['client']
        except (OSError, ValueError):
            # Includes a busy lock and a temporarily unreadable state file.
            return
        if self.submitted or time.monotonic() >= self.deadline:
            self.release(bridge)
            return
        self.due = now + .4
        if self.parts:
            part = self.parts.pop(0)
            self.pasted += 1
            bridge.deliver_terminal(self.owner, b'\x1b[200~' + part.encode() + b'\x1b[201~')
        else:
            self.submitted = True
            bridge.deliver_terminal(self.owner, b'\r')
