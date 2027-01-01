"""Runs inside the container of an open session and lists what would end with it. It only reads /proc.

What the assistant started together with itself, such as its MCP servers, comes back in a new container. Everything
that began later, and every shell command, is work.
"""
import json
import os
import re
import sys

STARTUP = 45  # Seconds after the start of the assistant in which its own helpers appear
SHELLS = {'sh', 'bash', 'dash', 'zsh', 'fish'}
OWN = re.compile(r'/(?:usr/local/bin|opt/cx[\w.-]*)/(?:cx_codex_open\.py|cx-workflow session-activity)')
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
            found[int(name)] = dict(parent=int(fields[1]), start=int(fields[19]) / ticks, words=words, name=before.partition('(')[2])
    return found


def program(words):
    """codex or claude, also when Node or a full path starts it."""
    for word in words[:2]:
        name = os.path.basename(word)
        if name in ('codex', 'claude', 'codex.js', 'cli.js'):
            return True
    return False


def line(words):
    return ' '.join(' '.join(words).split())


def tasks(found, me):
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
    # Each `docker exec` is a tree of its own. This one and the ones of the Discord bot are not part of the session.
    mine = me
    while mine in found and found[mine]['parent'] in found:
        mine = found[mine]['parent']
    outside = {mine, *below(mine)}
    for pid, item in found.items():
        if pid != 1 and item['parent'] == 0 and OWN.search(line(item['words'])):
            outside |= {pid, *below(pid)}
    assistants = [pid for pid in below(1) if program(found[pid]['words']) and pid not in outside]
    if not assistants:
        return None
    # The assistant can consist of several processes that start one another.
    first = min(assistants, key=lambda pid: found[pid]['start'])
    began = found[first]['start']
    above, pid = {1}, first
    while pid in found:
        above.add(pid)
        pid = found[pid]['parent']
    rows, seen = [], set()

    def visit(pid):
        item = found[pid]
        name = os.path.basename(item['words'][0]).lstrip('-')
        shell = name in SHELLS and any(re.fullmatch('-[a-z]*c[a-z]*', word) for word in item['words'][1:3])
        part = not shell and name.startswith('codex')  # Codex starts parts of itself with the first turn. What they run counts.
        if pid not in above and pid not in outside and not part and item['start'] >= began and (shell or item['start'] > began + STARTUP):
            if program(item['words']) and not shell:
                rows.append(dict(kind='program', command=line(item['words'])[:200]))
                return
            ends = [line(found[leaf]['words']) for leaf in leaves(pid)]
            kind = 'watch' if ends and all(WATCH.search(end) for end in ends) else 'command'
            # The words after `-c` begin with the preparations of the assistant. What runs below says more.
            rows.append(dict(kind=kind, command='; '.join(dict.fromkeys(ends))[:200]))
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


if __name__ == '__main__':
    everything = processes()
    json.dump(dict(tasks=tasks(everything, os.getpid()), open=conversations(everything)), sys.stdout)
