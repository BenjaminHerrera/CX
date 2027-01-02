"""Host side of Claude terminal delivery. Only the host can request keystrokes."""
import json
import os
import re
import stat
import time
import unicodedata

import cx_discord_questions as plugin
from cx_handoff import CLAUDE_VERSION, Handoff, claude_model


DELIVERY_TIMEOUT = 10
QUIET = 1  # Typing may reach the screen late. Start only after a pause.
SETTLE = 10  # A slow terminal draws later, and long text in parts. Wait this long at most until it has drawn what was typed.
# The upper rule can count hidden rows and show the name of the session.
RULE = re.compile('(?=.{12})(?:─── ([↑↓]) (\\d+) more )?─{3,}(?: .+ ─+)?')
GREY = 'brightblack', 'idx:240', '5f5f5f'  # Suggestions in the light themes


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
    # Claude also takes these words as commands.
    if text.strip().lower() in ('exit', 'quit', ':q', ':q!', ':wq', ':wq!'):
        return True
    return bool(re.search(r'[\x00-\x09\x0b-\x1f\x7f-\x9f]', text)
                or re.match(r'^[\s\ufeff\u200b-\u200f\u2060]*[/!#&?]', text))


def composer(screen):
    """Claude 2.1.358 draws the editor between two rules around its cursor.

    A tall input scrolls. The rules then count the hidden rows. Return the
    visible text, whether a draft is stashed, the total rows, and the hidden
    rows above and below.
    """
    lines = screen.display
    # The text is indented, so a line that someone typed is no rule.
    bars = [(i, match) for i, line in enumerate(lines) if (match := RULE.fullmatch(line.rstrip()))]
    if len(bars) < 2:
        return
    (top, above), (bottom, under) = bars[-2:]
    hidden, below = (int(rule[2]) if rule[1] == arrow else 0 for rule, arrow in ((above, '↑'), (under, '↓')))
    first = lines[top+1]
    if not top < screen.cursor.y < bottom or not first.startswith('  ' if hidden else '❯'):
        return
    footer = ' '.join(lines[bottom+1:]).lower()
    if any(word in footer for word in ('cancel', 'confirm', 'select', 'accept suggestion', 'navigate', 'interrupt')):
        return
    draft = '\n'.join([first[1:].strip(), *(line.rstrip() for line in lines[top+2:bottom])])
    if (screen.cursor.y, screen.cursor.x) == (top+1, 2) and not hidden and not below:
        # Claude dims a suggestion or greys it. The cursor can cover its first cell.
        rest = [screen.buffer[y][x] for y in range(top+1, bottom) for x in range(3 if y == top+1 else 0, screen.columns)]
        rest = [cell for cell in rest if cell.data.strip()]
        if rest and all(cell.dim or cell.fg in GREY for cell in rest):
            draft = ''
    if not draft.strip():
        # Left-over spaces and blank lines are no draft. A message goes behind them. But text can stand in the hidden rows.
        draft = ' ' if hidden or below else ''
    return draft, 'draft stashed' in ' '.join(lines[max(0, top-2):top]).lower(), bottom-top-1+hidden+below, hidden, below


def codex_empty(screen):
    """Codex 0.180 shows a dim hint behind its prompt as long as nothing is typed. None if the cursor is not in its input."""
    row = screen.buffer[screen.cursor.y]
    if row[0].data != '›' or row[1].data.strip():
        return None
    return screen.cursor.x == 2 and all(row[x].dim for x in range(2, screen.columns) if row[x].data.strip())


def plain(text):
    """Terminals drop or redraw parts of emoji and accents. Compare the rest."""
    return re.sub(r'[^\w!-~]', '', unicodedata.normalize('NFC', text))


def cells(line):
    # The bot loads this file too, without the screen library.
    return sum(0 if unicodedata.category(char) in ('Mn', 'Me', 'Cf') else 2 if unicodedata.east_asian_width(char) in 'WF' else 1
               for char in line)


def model_picker(lines, order=None):
    """Read only a complete, numbered session-only picker, below its heading."""
    rows, selected, current = {}, None, None
    if order is None:
        order = []
    for line in lines[lines.index('Select model')+1:]:
        match = re.match(r'^(❯\s*)?(\d+)\.\s+(.+?)\s{2,}(.+)$', line)
        if not match:
            continue
        label, description = match[3].removesuffix(' ✔'), match[4]
        if int(match[2]) != len(order)+1 or label in order:
            raise Changed()
        order.append(label)  # Unknown rows still take one arrow key.
        if match[1]:
            if selected:
                raise Changed()
            selected = label
        if match[3].endswith(' ✔'):
            if current:
                raise Changed()
            current = label
        # Subscription rows include the version in the label. API-key
        # rows put it in the description, sometimes inside the default hint.
        name = description.partition(' · ')[0]
        default = re.fullmatch(r'Use the default model \(currently (.+)\)', name)
        if default:
            name = default[1]
        elif CLAUDE_VERSION.fullmatch(label):
            name = label
        model = claude_model(name)
        if not model.startswith('claude-'):
            continue
        try:
            Handoff.validate_choice(dict(model=model))
        except ValueError:
            continue
        rows[label] = name
    if current not in rows or not selected or '↑/↓ to navigate' not in lines[-1]:
        raise Changed()
    effort = re.search(r'([A-Za-z]+) effort .*←/→ to adjust', lines[-2])
    return rows, current, selected, effort[1].lower() if effort else None


def effort_picker(lines):
    if 'Effort' not in lines or '←/→ to adjust' not in lines[-1]:
        raise Changed()
    # A hint such as "The default effort for this model" can follow the slider.
    slider = lines[len(lines) - lines[::-1].index('Effort'):-1]
    bars = [index for index, line in enumerate(slider[:-1]) if line.count('▲') == 1 and '─' in line]
    if len(bars) != 1:
        raise Changed()
    bar, labels = slider[bars[0]:bars[0]+2]
    options = list(re.finditer('[a-z]+', labels.partition('tab to toggle')[0]))
    levels = [match[0] for match in options]
    current = [match[0] for match in options if match.start() <= bar.index('▲') < match.end()]
    if len(current) != 1 or len(set(levels)) != len(levels):
        raise Changed()
    return levels, current[0]


class Picker:
    """Claude Code 2.1.358. Never send Enter in a settings picker.

    Each picker leaves a line in the terminal. levels: what /effort has shown
    for a model before, so that it is not opened just to read this again.
    """
    def __init__(self, request, draft, levels):
        self.request, self.draft, self.levels = request, draft, levels
        self.changed = False
        self.command, self.step = '/model', 'empty'
        self.expected = None
        self.committed = False
        self.result = dict(models={}, levels=[])

    def key(self, screen, frame, stash):
        lines = [line.strip().replace('\xa0', ' ') for line in screen.display if line.strip()]
        if self.step == 'empty':
            if not frame or frame[0] or frame[1] != bool(self.draft):
                raise Changed()
            self.step = 'typed'
            return self.command.encode()
        if self.step == 'cancelled':
            return
        if self.step == 'typed':
            if not frame or frame[0] != self.command or not any(
                    line.startswith('❯ ' + self.command + ' ') for line in lines):
                raise Changed()
            self.step = 'picker'
            return b'\r'
        if self.step == 'picker':
            if frame or not lines or 's to use this session only' not in lines[-1] or 'esc to cancel' not in lines[-1]:
                raise Changed()
            if self.command == '/model':
                items = []
                models, current, selected, level = model_picker(lines, items)
                if self.expected is None:
                    if selected != current:
                        raise Changed()
                    self.order = items
                    self.result.update(models=models, model=current, effort=level)
                    if self.request and (self.request['current'] != current or self.request['models'] != models
                                         or self.request['level'] != level):
                        self.changed = True
                        raise Changed()
                elif (models != self.result['models'] or items != self.order
                      or current != self.result['model'] or selected != self.expected):
                    raise Changed()
                target = self.request.get('model')
                before, after = b'\x1b[A', b'\x1b[B'
                self.result['effort'] = level
            else:
                items, selected = effort_picker(lines)
                if selected != (self.expected or self.result['effort']):
                    raise Changed()
                self.result['levels'] = items
                target = self.request.get('effort')
                before, after = b'\x1b[D', b'\x1b[C'
            if target and target != selected:
                direction = 1 if items.index(target) > items.index(selected) else -1
                self.expected = items[items.index(selected)+direction]
                return after if direction > 0 else before
            self.step = 'returned'
            if target:
                self.result[self.command[1:]] = target
                self.committed = True
                return b's'
            return b'\x1b'
        target = self.request.get(self.command[1:])
        if self.step == 'returned' and target and not frame:
            # After s, a cached conversation can require a second decision.
            # Match the whole dialog, including the selected row and model.
            if self.command == '/model' and 'Switch model?' in lines:
                name = self.result['models'][target]
                heading = len(lines) - 1 - lines[::-1].index('Switch model?')
                dialog = ' '.join(lines[heading:])
                if dialog == ('Switch model? Your next response will be slower and use more tokens '
                              'This conversation is cached for the current model. '
                              f'Switching to {name} means the full history gets re-read. '
                              f'❯ 1. Yes, switch to {name} 2. No, go back enter to confirm · esc to cancel'):
                    self.result['switch_warning'] = True
                    self.step = 'confirmed'
                    return b'\r'
            # A missing composer alone can also mean an incomplete redraw.
            # Never claim a cancellation unless a dialog was visible.
            if not lines or ('esc to cancel' not in lines[-1].lower()
                             and not any(line.endswith('?') for line in lines[-8:])):
                raise Changed()
            self.step = 'dismissed'
            return b'\x1b'
        if not frame or frame[0] != self.draft or frame[1]:
            raise Changed()
        if self.step == 'dismissed':
            return
        if target:
            # Only the fresh output immediately above the composer can confirm.
            top = [i for i, line in enumerate(lines) if RULE.fullmatch(line)][-2]
            last = ' '.join(lines[:top]).rsplit('❯ ' + self.command, 1)
            if self.command == '/model':
                name = self.result['models'][target]
                if target == 'Default (recommended)':
                    name += ' (default)'
                expected = 'Set model to ' + name + ' for this session only'
            else:
                expected = 'Set effort level to ' + target + ' (this session only)'
            if len(last) != 2 or not last[1].lstrip(' ⎿').startswith(expected):
                raise Changed()
        if self.command == '/model' and self.result['effort']:
            known = self.levels.get(self.result['model'], [])
            if self.result['effort'] in known and not self.request.get('effort'):
                self.result['levels'] = known
                return
            self.command, self.step, self.expected = '/effort', 'empty', None
            if self.draft:
                return stash
            return self.key(screen, frame, stash)


class Delivery:
    """Advance on the supervisor thread. Never share pending input between PTYs."""
    def __init__(self):
        self.owner = None
        self.held = bytearray()
        self.due = self.pasted = 0
        self.submitted = False

    def hold(self, data):
        if self.owner:
            self.held.extend(data)
            return True
        self.due = time.monotonic() + QUIET
        return False

    @staticmethod
    def settled(renewal):
        """Whether the screen has changed since the last typed text and is quiet again. Some text changes nothing."""
        now = time.time()
        return renewal.typed is None or not 0 <= now - renewal.typed < SETTLE or renewal.typed < renewal.heard <= now - QUIET

    def poll(self, bridge):
        now = time.monotonic()
        if not self.owner and (now < self.due or not self.settled(bridge.renewal) or not bridge.menu or not bridge.local or bridge.phone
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
        if self.pasted and not self.submitted:
            # Text from Discord may still stand in the input. An Enter that
            # the user typed meanwhile must not submit it with their own.
            # Keep line breaks, which are pastes and Alt+Enter.
            data = re.sub(rb'(\x1b\[200~.*?(?:\x1b\[201~|\Z)|\x1b\r)|\r', lambda match: match[1] or b'', data, flags=re.S)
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
        screen = bridge.terminal.display.pane(bridge.local).screen
        frame = None if bridge.menu.opened or bridge.help.opened else composer(screen)
        self.picker = None
        if 'picker' in request:
            first = screen.cursor.x == 2 and screen.display[screen.cursor.y].startswith('❯')
            if not frame or frame[1] or (screen.cursor.x == 2 if frame[0] else not first):
                # A settings change must not wait behind a dialog and then
                # silently take effect when the user closes it. Its command
                # has to start the line, also if only spaces are left there.
                with plugin.update(self.root, timeout=0) as state:
                    self.checked(state)
                    path.unlink()
                    state['picker'] = dict(client=request['client'])
                return
            self.picker = Picker(request['picker'], frame[0], request.get('levels') or {})
        elif not frame or (frame[0] and frame[1]):
            if not bridge.menu.opened and not bridge.help.opened:
                path.with_suffix('.waiting').touch(mode=0o600)
            return
        draft, stashed = frame[:2]
        text = request['text']
        if command(text):
            raise ValueError('Command')
        self.stash_key = key = shortcut(home, request['account'])
        self.parts = [f'/cx-questions/{name}' for name in request['images']]
        if text:
            # A backslash before Enter would start a new line.
            self.parts.append(text + ' ' if text.endswith('\\') else text)
        # In a theme with other colours a suggestion looks like a draft with
        # the cursor at its start. Then the stash leaves it unchanged.
        self.hint = draft if draft and screen.cursor.x == 2 and not stashed and not any(frame[3:]) else None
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

    def ready(self, frame, columns, start):
        """Never submit a partial paste, a failed image or another editor's text."""
        if not frame:
            return False
        draft, stashed, rows, hidden, below = frame
        if below:
            return False  # The cursor stands at the end of what CX has pasted.
        if not self.pasted and draft and start and (stashed and self.stashed or not stashed and draft == self.hint):
            # CX holds the keyboard, so this is a suggestion. The paste replaces it.
            self.stashed = stashed
            return True
        if stashed and self.hint:
            self.stashed = True  # The stash was drawn late.
        if stashed != self.stashed:
            return False
        text, images = self.request['text'], len(self.request['images'])
        if self.pasted <= images:
            # A failed image conversion leaves a slash-prefixed path.
            return bool(re.fullmatch(r'(?:\[Image #\d+\]\s*){%d}' % self.pasted, draft.strip()))
        if hidden:
            # The images were checked before the text. Its visible end has to
            # match, and the hidden rows have to fit the rest.
            width = columns-2
            fewest = sum(max(1, -(-cells(line)//width)) for line in text.split('\n'))
            return bool(plain(draft)) and plain(text).endswith(plain(draft)) and fewest-1 <= rows <= fewest*3//2+2
        draft = draft.strip()
        match = re.match(r'(?:\[Image #\d+\]\s*){%d}' % images, draft)
        rest = match and draft[match.end():].strip()
        return bool(rest) and (plain(rest) == plain(text) or bool(re.fullmatch(r'\[Pasted text #\d+[^\]]*\]', rest)))

    def pick(self, bridge, screen, frame, now):
        # Keep the lease and turn checks on every frame, even after a key.
        with plugin.update(self.root, timeout=0) as state:
            self.checked(state)
            try:
                key = self.picker.key(screen, frame, self.stash_key)
            except (Changed, ValueError, IndexError, KeyError):
                key = b'\x1b' if self.picker.step in ('typed', 'picker') else None
                self.picker.step = 'cancelled'
            if not key:
                reply = dict(client=self.request['client'])
                if self.picker.step == 'dismissed':
                    reply['dismissed'] = True
                elif self.picker.step == 'cancelled':
                    reply.update(uncertain=self.picker.committed, changed=self.picker.changed)
                else:
                    reply['result'] = self.picker.result
                state['picker'] = reply
        if key:
            self.due = now + .4
            bridge.deliver_terminal(self.owner, key)
        if not key:
            self.release(bridge)

    def advance(self, bridge, now):
        if now >= self.deadline:
            self.release(bridge)
            return
        # Keep draining the PTY and holding keyboard input. Only observations
        # may be retried. No terminal write belongs inside this try block.
        self.due = now + .05
        screen = bridge.terminal.display.pane(self.owner).screen
        frame = composer(screen)
        if self.picker:
            try:
                self.pick(bridge, screen, frame, now)
            except plugin.Busy:
                pass  # Lock unavailable before the next key.
            return
        if not self.submitted and not frame:
            footer = ' '.join([line for line in screen.display if line.strip()][-3:]).lower()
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
                    if not self.ready(frame, screen.columns, screen.cursor.x == 2):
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
