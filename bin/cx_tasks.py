"""Runs inside the container of an open session and lists what would end with it. It only reads /proc.

What the assistant started together with itself, such as its MCP servers, comes back in a new container. Everything
that began later, and every shell command, is work.
"""
import json
import os
import re
import sys
import time

STARTUP = 45  # Seconds after the start of the assistant in which its own helpers appear
# The home folder ends with the container. Everything new in it counts, except what programs note for themselves.
NOISE = ('.cache', '.npm', '.local/share', '.local/state', '.codex', '.claude', '.claude.json', '.bash_history', '.python_history', '.node_repl_history', '.lesshst', '.viminfo', '.wget-hsts', '.sudo_as_admin_successful')
SHELLS = {'sh', 'bash', 'dash', 'zsh', 'fish'}
OWN = re.compile(r'/(?:usr/local/bin|opt/cx[\w.-]*)/(?:cx_codex_open\.py|cx-workflow session-activity)')
OWN_PART = re.compile(r'/usr/local/bin/cx_codex_open\.py\b')
WATCH = re.compile(r'^(?:\S*(?:node|python3?)(?: -\S+)* )?\S*/(?:cx-call wait|cx-watch)\b')
ROLLOUT = re.compile(r'/rollout-[^/]*-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$')


def processes(root='/proc'):
    found, ticks = {}, os.sysconf('SC_CLK_TCK')
    for name in os.listdir(root):
        if not name.isdigit():
            continue
        try:
            with open(f'{root}/{name}/stat') as file:
                before, _, after = file.read().rpartition(')')
            with open(f'{root}/{name}/cmdline', 'rb') as file:
                words = [word.decode('utf-8', 'replace') for word in file.read(65536).split(b'\0')]
        except OSError:
            continue  # It has just ended.
        fields = after.split()
        while words and not words[-1]:
            words.pop()
        if fields[0] not in 'ZX' and words:
            found[int(name)] = dict(parent=int(fields[1]), start=int(fields[19]) / ticks, words=words, tick=fields[19])
    return found


def program(words):
    """codex or claude, also when Node or a full path starts it."""
    for word in words[:2]:
        name = os.path.basename(word)
        if name in ('codex', 'claude', 'codex.js', 'cli.js'):
            return True
    return False


def assistant(found):
    """The first process of the assistant below the one that holds the container."""
    def depth(pid):
        steps = 0
        while pid in found and pid != 1 and steps < 100:
            pid, steps = found[pid]['parent'], steps + 1
        return steps if pid == 1 else None
    rows = [(depth(pid), found[pid]['start'], pid) for pid in found if program(found[pid]['words'])]
    rows = [row for row in rows if row[0]]
    return min(rows)[2] if rows else None


def servers(folders=None):
    """Words from which the MCP servers in the settings of Codex can be recognized."""
    import tomllib
    found = set()
    for folder in folders or (os.environ.get('CODEX_HOME', ''), '/workspace/main/.codex', '/workspace/.codex'):
        try:
            with open(os.path.join(folder, 'config.toml'), 'rb') as file:
                rows = tomllib.load(file).get('mcp_servers', {}).values()
            for row in rows:
                words = [str(word) for word in [row.get('command', ''), *row.get('args', [])]]
                found |= {word for word in words[1:] if len(word) > 3 and not word.startswith('-')} or {word for word in words[:1] if len(word) > 3}
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return found


def line(words):
    return ' '.join(' '.join(words).split())


def typed(words):
    """What the assistant wrote, without the shell and the preparations around it."""
    for index, word in enumerate(words[:-1]):
        if index and re.fullmatch('-[a-z]*c[a-z]*', word):
            text = words[index + 1]
            if 'shell-snapshots/' in text and (match := re.search(r"&& eval '((?:[^']|'\"'\"'|'\\'')*)'", text)):  # Claude
                text = re.sub(r"'\"'\"'|'\\''", "'", match[1])
            return line([text])
    return line(words)


def tasks(found, me, known=()):
    children = {}
    for pid, item in found.items():
        children.setdefault(item['parent'], []).append(pid)

    def below(pid):
        for child in children.get(pid, []):
            yield child
            yield from below(child)

    def leaves(pid):
        rows = [child for child in below(pid) if not children.get(child)]
        return rows or [pid]
    def title(pid, shell):
        """The programs right below the shell, as the assistant started them. Steps deep inside would tell it nothing."""
        rows, level = [], [pid] if shell else []
        while level:
            inner = [child for parent in level for child in children.get(parent, [])]
            rows += [child for child in inner if found[child]['words'] != found[pid]['words']]
            level = [child for child in inner if found[child]['words'] == found[pid]['words']]  # A part in brackets or a loop
        names = [line(found[row]['words']) for row in rows if os.path.basename(found[row]['words'][0]) != 'sleep']
        return '; '.join(dict.fromkeys(names)) or (typed(found[pid]['words']) if shell else line(found[pid]['words']))
    # Each `docker exec` is a tree of its own. This one and the ones of the Discord bot are not part of the session.
    mine = me
    while mine in found and found[mine]['parent'] in found:
        mine = found[mine]['parent']
    outside = {mine, *below(mine)}
    for pid, item in found.items():
        if pid != 1 and item['parent'] == 0 and OWN.search(line(item['words'])):
            outside |= {pid, *below(pid)}
    first = assistant(found)
    if first is None:
        return None
    began, codex = found[first]['start'], 'codex' in line(found[first]['words'][:2])
    above, pid = {1}, first
    while pid in found:
        above.add(pid)
        pid = found[pid]['parent']
    rows, seen = [], set()

    def visit(pid):
        item = found[pid]
        name = os.path.basename(item['words'][0]).lstrip('-')
        shell = name in SHELLS and any(re.fullmatch('-[a-z]*c[a-z]*', word) for word in item['words'][1:3])
        part = not shell and (name.startswith('codex') or bool(OWN_PART.search(line(item['words']))))  # Codex starts parts of itself with the first turn. What they run counts.
        # Claude runs its commands below a shell. Codex starts them like its MCP servers, so there only what its settings name is a helper.
        text = line(item['words'])
        helper = item['start'] <= began + STARTUP and (not codex or 'mcp' in text.lower() or any(word in text for word in known))
        if pid not in above and pid not in outside and not part and item['start'] >= began and (shell or not helper):
            if program(item['words']) and not shell:
                rows.append(dict(kind='program', command=line(item['words'])[:200]))
                return
            ends = [line(found[leaf]['words']) for leaf in leaves(pid)]
            kind = 'watch' if ends and all(WATCH.search(end) for end in ends) else 'command'
            rows.append(dict(kind=kind, command=('; '.join(dict.fromkeys(ends)) if kind == 'watch' else title(pid, shell))[:200]))
            return
        for child in children.get(pid, []):
            if child not in seen:
                seen.add(child)
                visit(child)
    visit(1)
    for pid, item in found.items():
        if pid != 1 and item['parent'] == 0 and pid not in outside:
            rows.append(dict(kind='program', command=line(item['words'])[:200]))
    return rows


def conversations(found, root='/proc'):
    """The Codex conversations whose files are open here."""
    names = set()
    for pid in found:
        try:
            for handle in os.listdir(f'{root}/{pid}/fd'):
                try:
                    match = ROLLOUT.search(os.readlink(f'{root}/{pid}/fd/{handle}'))
                except OSError:
                    continue
                if match:
                    names.add(match[1])
        except OSError:
            continue
    return sorted(names)


def claude(found, root='/proc', home=None):
    """What Claude Code notes about itself: the conversation on the screen and whether it works. Containers share the folder and
    often the process number, so the note has to name this process."""
    pid, home = assistant(found), home or os.environ.get('CLAUDE_CONFIG_DIR')
    try:
        with open(f'{home}/sessions/{pid}.json') as file:
            note = json.load(file)
        if note['pid'] == pid and str(note['procStart']) == found[pid]['tick'] and note['pidDomain'].endswith(os.readlink(f'{root}/{pid}/ns/pid')):
            return dict(session=str(note['sessionId']), status=str(note.get('status')))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def lost(found, home=None):
    """Settings and programs in the home folder that are newer than the assistant, for example a login."""
    pid, home, names = assistant(found), home or os.path.expanduser('~'), []
    try:
        with open('/proc/uptime') as file:
            began = time.time() - float(file.read().split()[0]) + found[pid]['start'] + STARTUP
    except (OSError, KeyError, ValueError):
        return []
    def new(path):
        try:
            return os.lstat(path).st_mtime > began
        except OSError:
            return False
    count = 0
    for folder, folders, files in os.walk(home):
        place = os.path.relpath(folder, home)
        inside = lambda name: name if place == '.' else f'{place}/{name}'
        folders[:] = sorted(name for name in folders if inside(name) not in NOISE)
        count += len(files)
        if any(inside(name) not in NOISE and new(os.path.join(folder, name)) for name in files):
            if place == '.':
                names += ['~/' + name for name in sorted(files) if name not in NOISE and new(os.path.join(folder, name))]
            else:  # The name of its first two folders says enough.
                names.append('~/' + '/'.join(place.split('/')[:2]))
                if place.count('/'):
                    folders[:] = []
        if count > 50000:
            break
    return list(dict.fromkeys(names))[:10]


if __name__ == '__main__':
    everything = processes()
    json.dump(dict(tasks=tasks(everything, os.getpid(), servers()), open=conversations(everything), claude=claude(everything), lost=lost(everything)), sys.stdout)
