"""The CX Discord bot: a session menu and one channel per open conversation.

Only one Discord user in one server is served. Everything else is ignored.
A prompt is written to disk before the assistant sees it. After a crash the bot
reports an unknown outcome and never sends the prompt again.
"""
import asyncio
import base64
import collections
import contextlib
import datetime
import functools
import hashlib
import json
import os
import re
import secrets
import shlex
import signal
import socket
import stat
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import cx_calls
import cx_discord_files as files
import cx_discord_questions as claude
import cx_discord_text as text
import cx_discord_timer as clock
import cx_handoff as handoff
import cx_open_session as sessions
import cx_supervisor as supervisor
import cx_update
from cx_conversation import Busy, ConversationFile, DRIVERS, DriverError, RpcRefused, claude_tokens, claude_words, close_notes, end_container, launches, local_workflows, match_launch, process_start, redact, session_container, shorten, terminals
from cx_discord_net import DiscordError, Fatal, RateLimited, Uncertain
from cx_workflows import UUID, recovery_summary, displayed_claims, native_claim, private, projected_sessions, read_all_projections, start_message

EPHEMERAL, SILENT, NO_PREVIEW = 1 << 6, 1 << 12, 1 << 2
CATEGORY = '🤖 CX'
MENU, BOARD = '🔒-menu', '🔒-workflows'  # The lock marks channels that never expire.
PLAIN = {'CX': CATEGORY, 'menu': MENU, 'workflows': BOARD}  # Names from an earlier version
EXPIRY = 7 * 86400
SLOTS = 48                 # 50 channels per category, minus the menu and the workflows
IDLE_CLOSE = 600
CHECK_WORK = 20            # How often the bot asks what still runs in the background
CHECK_LIMITS = 300         # How long the limits of an account count as current
TIMER_LOOK = 10            # How often the bot looks for due timers
MOVE_STATUS = 6            # How soon the status returns to the end of the channel
STOP_WAIT = 10             # Then the assistant is ended
LOOK = 5                   # How soon work on the computer appears
UPDATE_STARTS = 60         # By then an update that was asked for here holds its lock, or it has ended
RENEW_TELL = 1800           # An open session that waits this long for a new version of CX gets a button
RELINK = 10                # How soon a session that was opened again is joined
RELINK_STABLE = 60         # A link that breaks sooner is tried less often
PATIENCE = 45              # For posts that somebody waits for
STUCK = 300                # Then a post that only gets server errors is given up
NONCE_VALID = 60           # Discord recognizes a repeated post for a few minutes
OFFLINE_LIMIT = 900        # Older messages need a confirmation after downtime
PAGE = 6                   # Fits on a phone with a blank line between entries
BLUE, GREEN, AMBER, RED, GREY = 0x7DD3FC, 0x34D399, 0xFBBF24, 0xF87171, 0x64748B
MARK = dict(working='🟢', asking='🟡', open='🔵', closed='⚪', archived='📦')
DISCORD_EPOCH = 1420070400000
IMAGES = {'image/png', 'image/jpeg', 'image/gif', 'image/webp'}
AGENTS = dict(codex='Codex', claude='Claude')
ENDED = 'completed', 'cancelled', 'failed'  # States of a workflow
MANY = 5  # More issues than this that nobody has seen at work are not announced one by one.


def sent_at(snowflake):
    return ((int(snowflake) >> 22) + DISCORD_EPOCH) / 1000


def button(label, identity, style=2, emoji=None, disabled=False):
    value = dict(type=2, style=style, label=text.plain(label, 80), custom_id=identity, disabled=disabled)
    if emoji:
        value['emoji'] = dict(name=emoji)
    return value


def row(*items):
    return dict(type=1, components=list(items))


def release(version):
    return f'https://github.com/{cx_update.REPOSITORY}/releases/tag/v{version}'


def updated(before, now):
    return f'🎉 **CX was updated** from {before} to {now}. Open sessions move to it as soon as they are idle.\nWhat is new: <{release(now)}>'


def select(identity, placeholder, options, many=False):
    return row(dict(type=3, custom_id=identity, placeholder=placeholder[:150], min_values=1,
                    max_values=len(options) if many else 1, options=options))


def option(label, value, description='', emoji=None):
    item = dict(label=text.plain(label, 100) or '–', value=value[:100])
    if description:
        item['description'] = text.plain(description, 100)
    if emoji:
        item['emoji'] = dict(name=emoji)
    return item


def modal(identity, title, fields):
    return dict(type=9, data=dict(custom_id=identity, title=text.plain(title, 45), components=[
        row(dict(type=4, custom_id=name, label=text.plain(label, 45), style=2 if long else 1, required=required,
                 max_length=limit, **({'value': value[:limit]} if value else {}), **({'placeholder': hint[:100]} if hint else {})))
        for name, label, long, required, limit, value, hint in fields]))


def copy_box(content):
    """A gray box marks what was said elsewhere: in a form, on the computer, or earlier."""
    return dict(description=content[:4000], color=GREY)


def scratch_warning(failure, known):
    """Why the files in /tmp did not follow. Folder names come from the container."""
    reason = getattr(failure, 'reason', 'failed')
    if reason not in ('size', 'files'):
        return ('⚠️ Copying /tmp failed. Files in /tmp may be missing. '
                'Check the files you need, and keep important files in your project.')

    def amount(value):
        if reason == 'files':
            return f'{value:,} file' + ('' if value == 1 else 's')
        return f'{value / 1024 ** 2:,.1f} MiB' if value >= 1024 ** 2 else f'{-(-value // 1024):,} KiB'

    content = '⚠️ /tmp was not copied because it ' + (
        'is too large. The limit is 256 MiB.' if reason == 'size' else 'has too many files. The limit is 50,000 files.')
    if failure.folders:
        names = [f'{text.escape(text.plain(redact(name, known), 60)) or "unnamed"} ({amount(value)})'
                 for name, value in failure.folders]
        content += (' Largest folders: ' if reason == 'size' else ' Folders with the most files: ') + ', '.join(names) + '.'
    if failure.direct and failure.direct > max((value for _, value in failure.folders), default=0):
        content += f' Outside of folders: {amount(failure.direct)}.'
    return content + (' Files in /tmp may be missing. Before the next switch, move important files '
                      'to your project and delete what you no longer need from /tmp.')


# A poll never starts a CLI. Search backwards in windows on first contact,
# then read appends from the last complete JSON line. Keep the byte position
# of each message so a Load earlier button survives new messages.
WINDOW = 4 * 1024 * 1024
MIRROR_LIMIT = 1000  # 50 pages of delivery receipts per active conversation


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:24]


def native_line(line):
    try:
        value = json.loads(line)
        return value if isinstance(value, dict) else {}
    except (ValueError, RecursionError):
        return {}


# Match the session UUID, never the optional trailing rollout UUID.
ROLLOUT = re.compile(r'rollout-(?:\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-)?([0-9a-f-]{36})(?:_[0-9a-f-]{36})?\.jsonl', re.I)


def unattended(agent, start):
    """Workers run without a terminal. A user can open a worktree in one, to look at the work."""
    if agent == 'claude':
        return str(start.get('entrypoint')).startswith('sdk')
    source = start.get('source')
    return source == 'exec' or isinstance(source, dict) and 'subagent' in source


def native_worktrees(home, keys, roots, compressed):
    """Read just the starting directory. A later cd says nothing about membership.

    compressed: where Codex conversations without a terminal began. The history
    helper reads those files, because Python here may not know their format.
    """
    result, seen = {}, set()

    def member(key, cwd):
        path = Path(cwd)
        if path.name == 'worktree' and UUID.fullmatch(path.parent.name) and path.parent.parent in roots:
            result[key] = path.parent.name

    for agent, patterns in [('codex', ('sessions/*/*/*/*.jsonl', 'archived_sessions/*.jsonl')),
                            ('claude', ('projects/*/*.jsonl',))]:
        directory = home / 'history' / agent
        for pattern in patterns:
            for source in directory.glob(pattern):
                identity = source.stem
                if agent == 'codex':
                    match = ROLLOUT.fullmatch(source.name)
                    if not match:
                        continue
                    identity = match[1].lower()
                key = agent, identity
                if key not in keys:
                    continue
                if key in seen:
                    result.pop(key, None)
                    continue
                seen.add(key)
                with contextlib.suppress(OSError, ValueError), os.fdopen(handoff.open_native(home, source), 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        continue
                    for _ in range(1 if agent == 'codex' else 50):
                        line = stream.readline(WINDOW - stream.tell())
                        if not line or not line.endswith(b'\n'):
                            break
                        record = native_line(line)
                        if agent == 'codex':
                            meta = record.get('payload')
                            if record.get('type') != 'session_meta' or not isinstance(meta, dict) or meta.get('id') != identity:
                                break
                            start, cwd = meta, meta.get('cwd')
                        else:
                            if 'cwd' not in record:
                                continue
                            if record.get('sessionId') != identity:
                                break
                            start, cwd = record, record['cwd']
                        if isinstance(cwd, str) and unattended(agent, start):
                            member(key, cwd)
                        break
    for identity, cwd in compressed.items():
        key = 'codex', identity
        if key in keys and key not in seen and isinstance(cwd, str):
            member(key, cwd)
    return result


def stored_workflows(env_home, roots):
    """Read local workflow records, including those without a Sessions projection."""
    for store in env_home.glob('*'):
        for location in roots:
            if not location.is_relative_to('/cx-env') or '..' in location.parts:
                continue
            directory = store / location.relative_to('/cx-env')
            try:
                if not private(store, True) or not private(directory, True) or directory.resolve() != directory:
                    continue
            except (OSError, RuntimeError):
                continue
            for root in directory.glob('*'):
                if not UUID.fullmatch(root.name):
                    continue
                try:
                    if not private(root, True):
                        continue
                    file = root / 'state.json'
                    if not file.exists():
                        yield store, root.name, None
                        continue
                    if not private(file):
                        continue
                    with os.fdopen(handoff.open_native(store, file), 'rb') as stream:
                        if os.fstat(stream.fileno()).st_size > 8 * 1024 * 1024:
                            continue
                        state = json.loads(stream.read(8 * 1024 * 1024))
                    if state.get('id') == root.name:
                        yield store, root.name, state
                except (OSError, ValueError, AttributeError, RecursionError):
                    continue


def workflow_membership(home, environment, stores, keys, compressed):
    """Join exact participants and original worktrees to host-authorized project stores."""
    workflows, participants, recorded = {}, {}, set()
    contexts = {hashlib.sha256(os.fsencode(home) + b'\0' + os.fsencode(store)).hexdigest(): store
                for store in stores}
    roots = {Path('/cx-env/workflows')}
    configured = environment.get('CX_WORKFLOW_HOME')
    if configured and Path(configured).is_absolute():
        roots.add(Path(configured))

    def register(wid, store, status, task, sessions, agent=None, starter=None):
        starters = workflows.get(wid, {}).get('starters', set())
        if isinstance(starter, str) and UUID.fullmatch(starter):
            starters.add((agent, starter))
        if wid in workflows and workflows[wid]['store'] != store:
            store = None  # Conflicting stores cannot grant access.
        workflows[wid] = dict(id=wid, store=store, path=None, starters=starters, active=status not in ('completed', 'cancelled', 'failed'),
                              task=task if isinstance(task, str) and task else 'Workflow')
        for session in sessions:
            if session.get('id'):
                participants[session['agent'], session['id']] = wid

    for row in read_all_projections(home):
        register(row['id'], contexts.get(row['context']), row['status'], row['title'], row['sessions'],
                 row['platform'], row.get('startingSession'))
        recorded.add(row['id'])

    # Never resolve a host project from a workflow brief or native cwd.
    env_home = Path(environment.get('CX_ENV_HOME') or Path(environment.get('HOME') or Path.home()) / '.local/share/cx/environments')
    for store, wid, state in stored_workflows(env_home.resolve(), roots):
        if state is None:
            if wid not in workflows:
                register(wid, store, 'unknown', '', [])
            continue
        with contextlib.suppress(ValueError, TypeError, AttributeError):
            brief = state.get('brief', {})
            agent = brief.get('platform')
            if agent not in ('codex', 'claude'):
                continue
            sessions = projected_sessions(state.get('sessions', []), agent)
            if UUID.fullmatch(str(state.get('coordinator'))):
                sessions.append(dict(agent=agent, id=state['coordinator']))
            issue = (brief.get('github') or {}).get('issue')
            task = f'Issue #{issue}' if isinstance(issue, int) else brief.get('task')
            register(wid, store, state.get('status'), task, sessions, agent, state.get('startingSession'))
            recorded.add(wid)

    # A finished workflow has recorded its participants. Anyone else in its folder
    # is a user. The folder counts while the workflow runs, because a new worker can
    # be missing for a moment, and after a cleanup, when the records are gone.
    for key, wid in native_worktrees(home, keys - participants.keys(), roots, compressed).items():
        if wid not in recorded or workflows[wid]['active']:
            participants[key] = wid
    for agent, identity in displayed_claims(home, keys):
        key = agent, identity
        if key not in participants:
            participants[key] = None
            file = home / 'history' / agent / 'cx-workflow-owned' / (identity + '.json')
            with contextlib.suppress(OSError, ValueError, AttributeError, RecursionError):
                if private(file) and file.stat().st_size <= 65536:
                    claim = json.loads(file.read_bytes())
                    if claim.get('agent') == agent and claim.get('id') == identity and UUID.fullmatch(str(claim.get('workflowId'))):
                        participants[key] = claim['workflowId']
    return {key: workflows.get(wid, dict(id=wid, path=None, active=True, task='Workflow'))
            for key, wid in participants.items() if key in keys}


def terminal_page(home, agent, identity, previous=None, before=None, floor=0):
    """Read a snapshot using the same spoken text as session-menu's readMessages."""
    root = home / 'history' / agent
    pattern = f'sessions/*/*/*/*-{identity}.jsonl' if agent == 'codex' else f'projects/*/{identity}.jsonl'
    sources = root.glob(pattern)
    source = next(sources, None)
    if source is None or next(sources, None) is not None:
        return None
    with os.fdopen(handoff.open_native(home, source), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        stamp = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
        if previous and previous['stamp'] == stamp:
            return None
        if agent == 'codex':
            header = native_line(stream.readline(WINDOW))
            meta = header.get('payload')
            if header.get('type') != 'session_meta' or not isinstance(meta, dict) or meta.get('id') != identity:
                return None
        end = info.st_size if before is None else min(before, info.st_size)
        if not 0 <= floor <= end:
            return None
        if floor:
            stream.seek(floor - 1)
            if stream.read(1) != b'\n':
                return None
        append = previous and previous['stamp'][:2] == stamp[:2] and previous['stamp'][2] < end
        if append:
            start = previous['offset']
            stream.seek(start)
            return read_terminal_rows(stream, agent, identity, start, end, stamp, True, start)
        # Step backwards over windows containing only tool output. Preserve
        # the newest complete offset and apply later answers to earlier calls.
        tail = None
        while True:
            start = max(floor, end - WINDOW)
            boundary = end
            while start > floor:
                stream.seek(start - 1)
                prefix = stream.readline(boundary - start + 1)
                if prefix.endswith(b'\n') and stream.tell() < end:
                    start = stream.tell()
                    break
                boundary, start = start, max(floor, start - WINDOW)
            stream.seek(start)
            page = read_terminal_rows(stream, agent, identity, start, end, stamp, False, floor)
            if not page:
                return None
            if tail:
                page['offset'] = tail['offset']
                page['tokens'] = tail['tokens'] or page['tokens']
                rows = page['rows'] + tail['rows']
                page['more'] |= tail['more'] or len(rows) > 20
                page['rows'] = rows[-20:]
                if tail['reset']:
                    page['questions'].clear()
                else:
                    for key in list(page['questions']):
                        if digest(key) in tail['resolved']:
                            del page['questions'][key]
                page['questions'].update(tail['questions'])
                tail['resolved'].update(page['resolved'])
                page['resolved'] = tail['resolved']
                page['reset'] |= tail['reset']
            # Codex can keep working while a question is open. On first
            # contact, look past commentary to the last user or turn boundary.
            scan_turn = agent == 'codex' and before is None and not page['reset']
            if start == floor or (page['rows'] and not scan_turn):
                # A call and its spoken copy may straddle two windows.
                if agent == 'codex':
                    for item in page['rows']:
                        if item['role'] == 'assistant' and item['id'] in page['questions']:
                            page['questions'][item['id']]['message'] = item
                page['more'] |= start > floor
                page['reset'] = True
                return page
            tail, end = page, start


def read_terminal_rows(stream, agent, identity, start, end, stamp, append, floor):
    rows, questions, resolved, tokens = collections.deque(maxlen=21), {}, set(), 0
    offset, reset = start, False
    while offset < end:
        # Follow every append in order, without buffering unbounded records.
        position = offset
        line = stream.readline(min(WINDOW, end - offset))
        oversized = False
        while line and not line.endswith(b'\n') and stream.tell() < end:
            oversized = True
            line = stream.readline(min(WINDOW, end - stream.tell()))
        if not line.endswith(b'\n'):
            break
        offset = stream.tell()
        if oversized:
            continue
        entry = native_line(line)
        try:
            at = datetime.datetime.fromisoformat(entry['timestamp']).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if any(entry.get(flag) for flag in ('partial', 'isPartial', 'isSidechain', 'isMeta', 'isCompactSummary')):
            continue
        kind, words, key = entry.get('type'), '', None
        if agent == 'claude':
            message = entry.get('message')
            if (entry.get('sessionId') != identity or kind not in ('user', 'assistant') or not isinstance(message, dict)
                    or message.get('role', kind) != kind or message.get('partial') or message.get('isPartial')
                    or not isinstance(entry.get('uuid'), str) or not entry['uuid']):
                continue
            role, key = kind, entry['uuid']
            if role == 'assistant' and message.get('stop_reason') not in ('end_turn', 'tool_use', 'stop_sequence'):
                continue
            if role == 'assistant':
                tokens = claude_tokens(message) or tokens
            content = message.get('content')
            blocks = [part for part in content if isinstance(part, dict)] if isinstance(content, list) else []
            for block in blocks:
                if role == 'user' and block.get('type') == 'tool_result':
                    questions.pop(str(block.get('tool_use_id')), None)
                    resolved.add(digest(block.get('tool_use_id')))
                if (role == 'assistant' and block.get('type') == 'tool_use' and block.get('name') == 'AskUserQuestion'
                        and block.get('id') and isinstance(block.get('input'), dict)):
                    questions[str(block['id'])] = dict(position=position, items=block['input'].get('questions'))
            words = content if isinstance(content, str) else '\n\n'.join(
                filter(str.strip, (claude_words(part, entry.get('thinkingDisplay')) for part in blocks)))
            words = text.unpaste(re.sub(r'<system-reminder>[\s\S]*?</system-reminder>', '', words)).strip()
            if text.automatic(words) or words == '[Request interrupted by user]':
                continue
        else:
            payload = entry.get('payload')
            if (not isinstance(payload, dict) or payload.get('partial') or payload.get('isPartial')
                    or payload.get('status', 'completed') != 'completed'
                    or payload.get('session_id', identity) != identity or payload.get('thread_id', identity) != identity):
                continue
            if kind == 'session_meta' and payload.get('id') != identity:
                return None
            if entry.get('sessionId', identity) != identity:
                continue
            event = payload.get('type')
            if (kind == 'response_item' and event == 'function_call' and payload.get('call_id')
                    and payload.get('name') in ('request_user_input', 'request_user_input_async')):
                args = payload.get('arguments')
                if isinstance(args, str):
                    questions[str(payload['call_id'])] = dict(position=position, items=native_line(args).get('questions'))
            if kind == 'response_item' and event == 'function_call_output':
                output = payload.get('output')
                result = native_line(output) if isinstance(output, str) else output
                # An asynchronous call returns a receipt before the user answers.
                if not isinstance(result, dict) or result.get('accepted') is not True:
                    questions.pop(str(payload.get('call_id')), None)
                    resolved.add(digest(payload.get('call_id')))
            if kind != 'event_msg':
                continue
            if event in ('task_complete', 'turn_complete', 'turn_aborted', 'task_started', 'turn_started'):
                questions.clear()
                reset = True
            # Only completed spoken items. Raw response_item messages can
            # repeat these and include model-only environment information.
            if event == 'item_completed':
                item = payload.get('item')
                if (payload.get('thread_id') != identity or not isinstance(item, dict)
                        or item.get('type') not in ('UserMessage', 'AgentMessage')
                        or not isinstance(item.get('id'), str) or not item['id']
                        or item.get('partial') or item.get('isPartial') or item.get('status', 'completed') != 'completed'
                        or not isinstance(item.get('content'), list)):
                    continue
                role = 'user' if item['type'] == 'UserMessage' else 'assistant'
                key = item['id']
                words = '\n\n'.join(part['text'] for part in item['content'] if isinstance(part, dict)
                                    and part.get('type') in ('text', 'Text') and isinstance(part.get('text'), str))
            elif event in ('user_message', 'agent_message'):
                role = 'user' if event == 'user_message' else 'assistant'
                words = payload.get('message')
                key = payload.get('id') or digest(position, role, at, words)
            else:
                continue
            if role == 'user':
                questions.clear()
                reset = True
        if isinstance(words, str) and words.strip():
            rows.append(dict(id=str(key), role=role, text=words.strip(), at=at, position=position))
            if agent == 'claude' and role == 'assistant' and message['stop_reason'] == 'tool_use':
                rows[-1]['between'] = True  # Written between two steps of a turn, not the reply that ends it.
            if agent == 'codex' and role == 'assistant' and str(key) in questions:
                # An open question can fall outside the last 20 spoken rows.
                questions[str(key)]['message'] = rows[-1]
    return dict(rows=list(rows)[-20:], more=len(rows) > 20, floor=floor, appended=append,
                stamp=stamp, offset=offset, questions=questions, resolved=resolved, reset=reset, tokens=tokens)


def moment(value):
    """Seconds since 1970, or 0 for a time that cannot be read."""
    with contextlib.suppress(TypeError, ValueError, AttributeError, OverflowError):
        return datetime.datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    return 0


def recent(value, days=3):
    return time.time() - moment(value) < days * 86400


def shown_files(question, secrets):
    """The files of a question as lines, or None if a message cannot show every name in full and unchanged."""
    files = (question or {}).get('files') or []
    lines = '\n'.join(f'• `{name}`' for name in files)
    exact = all(name.isprintable() and name == ' '.join(name.split()) and '`' not in name and redact(name, secrets) == name for name in files)
    return lines if files and exact and len(lines) <= 1500 else None


def question_buttons(identity, question, secrets):
    """What the owner can do with a question here. Files need their own button, because words cannot approve them."""
    if shown_files(question, secrets):
        return [button('Allow This File' if len(question['files']) == 1 else f'Allow These {len(question["files"])} Files', f"flow:allow:{identity}:{question['id']}", 3, '🔓')]
    return [button('Answer', f"flow:answer:{identity}:{question['id']}", 1, '✏️')] if question and question['answerable'] else []


def cut_question(words, limit, identity):
    """Markdown for a question. A part that does not fit is announced, because it can hold the point."""
    shown = text.escape(words)
    if len(shown) <= limit:
        return shown
    return shown[:limit].rstrip('\\') + f'…\n-# The question is longer. Read all of it with `cx workflows status {identity}` on your computer.'


def work_lines(secrets, work, workflows=(), scheduled=0):
    """The list of what still runs in the background. work: pairs of a name and a start time."""
    lines = []
    for name, since in work[:5]:
        name = text.escape(text.plain(redact(name or 'Background task', secrets), 90))
        lines.append(f'• {name}' + (f' · started <t:{int(since)}:R>' if since else ''))
    if len(work) > 5:
        lines.append(f'• and {len(work) - 5} more')
    lines += ['• 🤖 ' + text.escape(text.plain(redact(task, secrets), 90)) for task in workflows[:5]]
    if scheduled:
        lines.append(f'• ⏰ {scheduled} scheduled prompt' + ('s' if scheduled != 1 else ''))
    return lines


def workflow_words(item):
    """What a workflow does now, in words that need no knowledge of its states."""
    state, worker = item['state'], item.get('worker')
    fixed = dict(completed='Finished', cancelled='Cancelled', failed='Failed', paused='Paused',
                 blocked='Stopped. It needs your decision', stale='No news from this workflow. Check it on your computer')
    fixed['waiting-for-user'] = 'It needs your decision'
    fixed['needs-recovery'] = 'Interrupted. Check it on your computer before you continue'
    if item.get('nextCommand'):
        return f"{recovery_summary(item['nextCommand'])} `{item['nextCommand']}`"
    if state == 'interrupted':
        return f"Interrupted. Inspect `cx workflows status {item['shortId']}` on your computer before recovery."
    if state in fixed:
        return fixed[state]
    if state == 'waiting':
        return 'Waiting for checks or reviews on GitHub'
    return dict(implementer='Writing the change', reviewer='Reviewing the change',
                coordinator='Checking the result' if item.get('phase') == 'review' else 'Planning').get(worker, 'Preparing the next step')


class Store:
    """Private files: config from the computer, state and audit log from the bot."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid() or self.root.stat().st_mode & 0o077:
            raise ValueError(f'Expected a private directory: {self.root}')
        self.state = self.load('state.json')
        self.state.setdefault('channels', {})
        self.state.setdefault('threads', {})
        self.state.setdefault('workflows', {})
        self.state.setdefault('looks', {})  # Project: when the bot last got its workflows
        self.state.setdefault('timers', {})  # 'CLI:conversation': timers. They outlive the channel.

    def load(self, name):
        try:
            value = json.loads((self.root / name).read_text())
        except FileNotFoundError:
            return {}
        if not isinstance(value, dict):
            raise ValueError(f'Invalid file: {self.root / name}')
        return value

    def write(self, name, value):
        temporary = self.root / f'.{name}.{os.getpid()}'
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as target:
            json.dump(value, target, ensure_ascii=False, indent=1)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, self.root / name)

    def save(self):
        self.write('state.json', self.state)

    def audit(self, action, user, **details):
        file = self.root / 'audit.jsonl'
        with contextlib.suppress(FileNotFoundError):
            if file.stat().st_size > 5 * 1024 * 1024:
                os.replace(file, self.root / 'audit.1.jsonl')
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a') as target:
            target.write(json.dumps(dict(at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), action=action,
                                         user=str(user), **details), ensure_ascii=False) + '\n')


class Interaction:
    def __init__(self, bot, data):
        self.bot, self.data = bot, data
        self.id, self.token = data['id'], data['token']
        self.channel = str(data.get('channel_id') or '')
        self.user = str((data.get('member') or {}).get('user', {}).get('id') or (data.get('user') or {}).get('id') or '')
        self.payload = data.get('data') or {}
        self.deferred = False

    async def respond(self, kind, data=None):
        body = dict(type=kind)
        if data is not None:
            body['data'] = data
        try:
            await self.bot.rest.request('POST', f'/interactions/{self.id}/{self.token}/callback', body, auth=False, max_wait=2)
        except (DiscordError, Uncertain, RateLimited) as error:
            self.bot.log(f'could not answer an interaction ({error})')

    async def defer(self):
        """Show a private loading message for work that can take longer than 3 seconds."""
        self.deferred = True
        await self.respond(5, dict(flags=EPHEMERAL))

    async def acknowledge(self):
        await self.respond(6)

    async def reply(self, content='', components=(), embeds=()):
        data = dict(content=content[:2000], components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[]))
        if self.deferred:
            with contextlib.suppress(DiscordError):
                await self.bot.rest.request('PATCH', f'/webhooks/{self.bot.application}/{self.token}/messages/@original', data, auth=False)
        else:
            await self.respond(4, dict(data, flags=EPHEMERAL))

    async def update(self, content='', components=(), embeds=()):
        await self.respond(7, dict(content=content[:2000], components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[])))

    def values(self):
        return self.payload.get('values') or []

    def field(self, name):
        for line in self.payload.get('components') or []:
            for item in line.get('components') or []:
                if item.get('custom_id') == name:
                    return (item.get('value') or '').strip()
        return ''

    def options(self):
        def walk(items):
            for item in items or []:
                if item.get('type') in (1, 2):
                    yield from walk(item.get('options'))
                else:
                    yield item['name'], item.get('value')
        return dict(walk(self.payload.get('options')))


class Talk:
    """One open conversation channel."""

    def __init__(self, bot, channel):
        self.bot, self.channel = bot, channel
        self.driver = self.lock = None
        self.inputs, self.events = asyncio.Queue(), asyncio.Queue()
        self.started = None
        self.steps, self.turn = [], secrets.token_hex(4)
        self.status_shown = None
        self.status_at = 0.0
        self.held = None
        self.queued = set()
        self.sending = asyncio.Lock()  # Files of one reply after those of another
        self.unhandled = 0     # Events that wait or are being shown now
        self.spoke = False
        self.opening = asyncio.Lock()
        self.threads = {}
        self.typing = 0.0
        self.failed = -60.0
        self.gone = False
        self.switching = asyncio.Lock()
        self.delivering = self.finishing = 0
        self.returning = False
        self.shared = False
        self.linked, self.relink = None, (0, 0, None)  # When the bot linked an open session by itself
        self.last_card = self.card_shows = self.after_reply = None
        self.newest = None     # The last message in the channel, as far as the bot knows
        self.moved_at = 0.0
        self.note_shown = None
        self.context = None
        self.checked_at, self.looking, self.look_again = 0.0, False, False
        self.note_failed = self.left = False
        self.timed = False     # A timer starts the assistant, not the owner.
        self.words = ''        # What the assistant wrote last
        self.tasks = [asyncio.create_task(self._inputs()), asyncio.create_task(self._events())]

    @property
    def record(self):
        return self.bot.store.state['channels'][self.channel]

    @property
    def pending(self):
        """Messages that are accepted and not finished: queued, held, sent or answered."""
        return self.record.setdefault('pending', {})

    def settle(self, identity):
        if self.pending.pop(identity, None) is not None:
            self.bot.store.save()

    @property
    def busy(self):
        return bool(self.driver and self.driver.busy) or self.opening.locked()

    def state(self):
        if self.driver and self.driver.asks:
            return 'asking'
        return 'working' if self.busy or self.driver and (self.driver.workflows or self.driver.return_tasks()) else 'open'

    # Opening and closing

    def handoff(self):
        record = self.record
        return handoff.Handoff(self.bot.data_home, record['agent'], record['id'], record['project'], record['account'])

    @property
    def joined(self):
        return bool(getattr(self.driver, 'joined', False))

    def model_stamp(self, settings):
        return digest(self.channel, self.record['id'], self.record['account'], settings)

    def save_model(self, settings):
        choices, model, effort = settings
        resolved = choices.get(model, {}).get('resolved', model)
        self.handoff().remember_model(resolved, effort)
        if self.record['agent'] == 'claude' and self.driver.active and not self.joined:
            # A reply already in flight can still record the old model.
            self.after_reply = resolved, effort

    async def model_card(self, act, settings, page=0, confirmed=False):
        choices, model, effort = settings
        selected = choices.get(model, {})
        stamp = self.model_stamp(settings)
        name = selected.get('label') or model or 'Unknown'
        if selected.get('resolved', name) != name:
            name += ' (' + selected['resolved'] + ')'
        title = '✅ Accepted for the next turn' if confirmed else 'Current settings'
        levels = selected.get('levels', [])
        level = effort or ('Default' if levels else '—')
        content = f'**{title}**\nModel · {text.escape(name)}\nEffort · {text.escape(level)}'
        if confirmed and getattr(self.driver, 'switch_warning', False):
            content += '\nThe next reply will take longer and use more tokens.'
        pages = (max(len(choices), len(levels)) + 24) // 25
        if page >= pages:
            raise DriverError('This page is no longer available. Reopen /model.')
        rows = []
        for key, title, items, current in [('choose', 'Model', list(choices), model), ('effort', 'Effort', levels, effort)]:
            start = page * 25 if len(items) > 25 else 0
            options = []
            for index, item in enumerate(items[start:start+25], start):
                label = choices[item]['label'] if key == 'choose' else item
                options.append(dict(option(label, str(index), item if label != item else ''), default=item == current))
            if options:
                rows.append(select(f'model:{key}:{stamp}', title, options))
        if pages > 1:
            rows.append(row(*(button(title, f'model:{target}:{stamp}') for target, title in
                              [(page-1, 'Previous'), (page+1, 'Next')] if 0 <= target < pages)))
        self.last_card, self.card_shows = (act, choices, time.monotonic()), (model, effort)
        await act.reply(content, rows)

    async def refresh_model_card(self, driver):
        async with self.opening:
            if self.driver is driver and self.last_card and self.bot.computer_access(self.channel, self.record):
                act, choices, opened = self.last_card
                settings = driver.current_settings(choices)
                if time.monotonic() - opened < 840 and settings[1:] != self.card_shows:
                    await self.model_card(act, settings)
                    self.last_card = act, choices, opened

    async def join(self):
        record = self.record
        container = await sessions.locate(self.bot, self.channel, record)
        if self.joined:
            if container == self.driver.container and self.driver.alive and not self.driver.closing:
                return True
            await self.driver.close()
            self.driver = None
        if not container:
            return False
        async with self.bot.catching.setdefault(self.channel, asyncio.Lock()):
            await self.bot.drain_computer(self.channel, record)
            return await self._attach(container)

    async def _attach(self, container):
        record = self.record
        # Do not publish events from an unverified handshake.
        buffered = []

        async def emit(kind, data):
            if buffered is not None:
                buffered.append((kind, data))
            elif kind == 'exit':
                await self._detached(driver, data.get('unsent', ()))
            else:
                if kind in ('text', 'ask'):
                    data = dict(data, source=driver)
                if kind == 'text' and data.get('id'):
                    self.queued.add(data['id'])  # A slow post must not let the next look repeat it.
                await self._emit(kind, data)

        factory, options = sessions.OpenCodex, {}
        if record['agent'] == 'claude':
            factory = sessions.OpenClaude
            options = dict(home=self.bot.data_home, read=functools.partial(terminal_page, self.bot.data_home, 'claude', record['id']),
                           known={key[0] for key in record.get('mirrored', []) + record.get('checkpoint', [])} | self.queued,
                           since=record.get('shown', 0), mine=record.get('mine', False))
        driver = factory(self.bot.cx, record['project'], record['account'], emit, identity=record['id'],
                         environment=self.bot.environment, log=self.bot.log, **options)
        try:
            await driver.attach(container, lambda: sessions.locate(self.bot, self.channel, record))
        except (DriverError, OSError, TimeoutError, ValueError, TypeError, AttributeError, LookupError) as error:
            self.bot.log(f'Could not join the terminal ({type(error).__name__}). Using the normal handoff.')
            return False
        self.driver, self.shared = driver, False
        record['participating'] = record['rejoin'] = True
        record.pop('left', None)
        record.setdefault('behind', record.get('shown', record['used']))
        record.setdefault('checkpoint', [])
        driver.token = secrets.token_hex(8)
        await self._emit('joined', dict(driver=driver))
        events, buffered = buffered, None
        for kind, data in events:
            await emit(kind, data)
        return True

    async def _detached(self, driver, unsent):
        if self.driver is not driver:
            return
        self.driver = None
        if self.channel not in self.bot.store.state['channels']:
            return
        self.record.pop('participating', None)
        self.record['left'] = time.time()
        sent, withdrawn = [], 0
        for key, entry in list(self.pending.items()):
            if entry['state'] == 'sent':
                self.pending.pop(key)
                if entry.get('timer'):
                    self.bot.spawn(self.bot.timer_result([entry], 'failed'))
                if entry.get('client') in unsent:
                    withdrawn += 1
                else:
                    sent.append(entry['at'])
        if sent:
            self.record['unknown'] = min(sent)
        self.bot.store.save()
        await self._emit('detached', dict(unknown=bool(sent), closed=driver.closing, withdrawn=withdrawn))

    async def ensure(self):
        async with self.opening:
            if self.gone:
                raise DriverError('The channel is closed')
            record = self.record
            if not self.bot.allowed(record['project']):
                raise DriverError('This project is no longer allowed in Discord. Add it again on your computer')
            if (not self.driver or self.joined) and await self.join():
                return
            if self.driver and self.driver.alive and not self.driver.closing:
                if self.shared and not await asyncio.to_thread(self.handoff().live):
                    raise Busy(dict(holder='terminal', missing=True))
                return
            if self.driver:  # It died, and its exit is not handled yet.
                self.driver = None
                self._unlock()
            await self._check_terminals()
            state = self.handoff() if record.get('id') else None
            shared = False
            if state and state.data:
                shared = bool(state.data.get('ssh') and state.data.get('phone') and record.get('without') != state.data['generation'] and
                              state.parked() and await asyncio.to_thread(state.live))
                if record.get('without') != state.data['generation']:
                    if state.data.get('connect') and not shared:
                        raise Busy(dict(holder='terminal', missing=True))
                    if not state.data.get('phone') and state.resources({})[1]:
                        raise Busy(dict(holder='terminal', closed=True))
            from_terminal = state and ConversationFile(self.bot.data_home, record['agent'], record['id']).read().get('holder') == 'terminal'
            if record.get('id') and self.bot.used_elsewhere(record):
                try:  # Show it before the reply to a new message, but never lose that message for it.
                    await self.bot.catch_up(self.channel)
                except (DriverError, DiscordError, ConnectionError, RateLimited, Uncertain, OSError) as error:
                    self.bot.log(f'the work on the computer could not be shown: {type(error).__name__}')
            driver = DRIVERS[record['agent']](self.bot.cx, record['project'], record['account'], self._emit,
                                              identity=record.get('id'), environment=self.bot.environment, log=self.bot.log)
            await self._lock(driver.identity)
            try:
                if state and (state.data or from_terminal or record.get('fallback')):
                    current = self.handoff()
                    if current.data != state.data:
                        raise DriverError('The computer session changed. Check it before trying again.')
                    if shared and not await asyncio.to_thread(state.live):
                        raise Busy(dict(holder='terminal', missing=True))
                    try:
                        missing = await asyncio.to_thread(handoff.configure, driver, state, shared)
                    except (OSError, ValueError):
                        raise DriverError('The saved configuration could not be verified on this computer.') from None
                    if missing:
                        await self.say('⚠️ Missing on the phone: ' + text.escape(redact(', '.join(missing), self.bot.secrets)), silent=self.timed)
                    if shared:
                        await self.say('SSH stays on your computer. For login or manual interaction use Ctrl-] r there, then Ctrl-] c.', silent=True)
                elif state and state.choice():
                    # A Discord-only restart has no terminal resources or policy to import.
                    pairs = await asyncio.to_thread(state.resume_flags, [], model_only=True)
                    if driver.agent == 'codex':
                        driver.policy['model'] = dict(pairs)['--model']
                        pairs = [pair for pair in pairs if pair[0] != '--model']
                    driver.options = handoff.native_args(pairs)
                # The launcher keeps the lock too, in case the bot is killed.
                await driver.start(keep=[self.lock.fd])
                if state and state.data:
                    with contextlib.suppress(OSError):
                        state.archive.unlink(missing_ok=True)
                    state.data.update(phone=True, scratch_lost=False)
                    handoff.save(state.path, state.data)
                if self.lock.path.name.startswith('.new-'):
                    self.lock.adopt(driver.identity)
            except BaseException:
                await driver.close(force=True)
                self._unlock()
                raise
            self.driver = driver
            self.shared = shared
            record.pop('fallback', None)
            if record.get('id') != driver.identity:
                self.bot.spawn(self.bot.describe(self.channel))  # Now the ID is known.
            record.update(id=driver.identity, process=dict(pid=driver.process.pid, at=int(driver.started)))
            self.bot.store.save()

    def unresolved_launch(self, state):
        """Never apply an unclaimed launch's privileges or resources to a guessed ID."""
        if state.key['agent'] != 'codex' or state.data:
            return None
        created = next((row.get('created') for row in self.bot.rows
                        if row['agent'] == 'codex' and row['id'] == state.key['id']), None)
        if not created:
            return None
        generations = []
        for item in launches(self.bot.data_home / 'conversations'):
            if (item['agent'] != 'codex' or not item['pending'] or item['conversation']
                    or not item['started'] - 1 <= created <= item['until'] + 1):
                continue
            source = handoff.Handoff(self.bot.data_home, 'codex', item['pending'],
                                     item['project'], item['account'], provisional=True)
            if any(key in ('unsupported', '--sandbox', '--ask-for-approval', '--profile', '--strict-config')
                   or key == '--config' and value.startswith('sandbox_') for key, value in source.data.get('flags', [])):
                raise Busy(dict(holder='terminal', ambiguous=True))
            if any(source.data.get(key) for key in ('connect', 'flags', 'mounts', 'token')):
                generations.append(source.data['generation'])
        return sorted(generations) or None

    async def _check_terminals(self):
        """Refuse when a terminal has the conversation open, or may have it open."""
        record = self.record
        surely, possibly = await self.bot.terminals(record)
        if record.get('id'):
            unresolved = self.unresolved_launch(self.handoff())
            if unresolved and record.get('without') != unresolved:
                raise Busy(dict(holder='terminal', unresolved=unresolved, surely=surely, possibly=possibly))
        if surely or possibly:
            raise Busy(dict(holder='terminal', surely=surely, possibly=possibly))

    async def _lock(self, identity):
        record = self.record
        lock = ConversationFile(self.bot.data_home, record['agent'], identity)
        for attempt in range(21):
            try:
                lock.acquire('discord', record['project'], record['account'])
                break
            except Busy as busy:
                # A container that this bot has just ended lets go a moment later.
                if busy.record.get('holder') != 'discord' or attempt == 20:
                    raise
                await asyncio.sleep(.25)
        self.lock = lock

    def _unlock(self):
        if self.lock:
            self.lock.release()
            self.lock = None

    def refusal(self):
        """Return is independent of the idle/expiry definition of busy."""
        driver = self.driver
        if self.gone or driver and driver.closing:
            return 'switch'
        if driver and driver.replying:
            return 'reply'
        if self.delivering or not self.inputs.empty() or driver and driver.queued:
            return 'message'
        # A blocking question keeps the prompt that led to it marked sent.
        waiting = bool(driver and driver.asks)
        for entry in self.pending.values():
            # Held input needs an owner decision. Answered input only awaits
            # Discord output, which the event loop retries after release.
            if entry['state'] in ('held', 'answered'):
                continue
            if waiting and entry['state'] == 'sent':
                waiting = False
            else:
                return 'message'
        return None

    def return_notice(self, driver):
        tasks = [*driver.return_tasks(), *driver.workflows]
        ended = ''
        if tasks:
            count = len(tasks)
            ended = f'Ended {count} local background task' + ('s' if count != 1 else '')
            names = [text.plain(redact(name, self.bot.secrets), 90) for name in tasks
                     if isinstance(name, str) and name.strip()]
            if names:
                ended += ' — ' + ', '.join(names[:6])
                if count > min(len(names), 6):
                    ended += f' and {count - min(len(names), 6)} more'
            ended += '.'
        # The card may still be in the Discord delivery queue. Use the
        # native request so the question survives even in that window.
        questions = []
        for ask in driver.asks.values():
            for question in (ask.get('params') or ask).get('questions') or []:
                label = question.get('question') or question.get('title')
                if label:
                    questions.append(label)
        notice = ended
        if questions:
            notice += ' Open question: ' + text.plain(redact(' / '.join(questions), self.bot.secrets), 600)
        return ended, notice.strip()

    async def close(self, force=False, returning=None, only_idle=False):
        async with self.opening:
            driver = self.driver
            if self.joined:
                if only_idle and (driver.busy or self.pending):
                    raise DriverError('The assistant is still working. Stop it first')
                await driver.close()
                return True
            if driver:
                state, copied = None, False
                if driver.alive and self.channel in self.bot.store.state['channels'] and self.record.get('id'):
                    state = self.handoff()
                    if state.data or returning is not None:
                        copied = await asyncio.to_thread(handoff.scratch, state.archive, driver.process.pid, driver.started)
                if returning is not None:
                    await driver.activity()
                    # Scratch and native queries can take time. Keep reading wake-ups
                    # until the final check, then seal the stream before yielding.
                    async with driver.ownership:
                        reason = self.refusal() if self.driver is driver else 'switch'
                        if reason:
                            if copied:
                                with contextlib.suppress(OSError):
                                    state.archive.unlink(missing_ok=True)
                            returning['reason'] = reason
                            return False
                        ended, notice = self.return_notice(driver)
                        if notice:
                            self.lock.remember_return(notice)
                        returning['ended'] = ended
                        force = bool(driver.asks or ended)
                        driver.released = self.returning = True
                if only_idle and (driver.busy or self.pending):
                    raise DriverError('The assistant is still working. Stop it first')
                self.driver = None
                active = driver.active
                if state and (state.data or returning is not None):
                    if state.data:
                        state.data.update(scratch_lost=not copied)
                        with contextlib.suppress(OSError):
                            handoff.save(state.path, state.data)
                    if not copied:
                        self.bot.spawn(self.say(scratch_warning(copied, self.bot.secrets)))
                await driver.close(force=force)
                if active and self.channel in self.bot.store.state['channels']:
                    await self._emit('done', dict(status='interrupted'))
                if self.channel in self.bot.store.state['channels']:
                    self.record.pop('process', None)
                    self.record.pop('tail', None)
                    self.record['own'] = time.time()  # The CLI may write to its history when it ends.
                    self.bot.store.save()
            self._unlock()
            self.returning = False
            if returning is not None:
                self.left = True  # From now on the terminal knows what runs, not the bot.
                self._put('notes')
            return True

    async def shutdown(self):
        """Stop taking work first. Otherwise a waiting message could start an assistant again."""
        self.gone = True
        inputs, events = self.tasks
        if inputs is not asyncio.current_task():
            inputs.cancel()
            self.inputs.put_nowait(None)  # Python 3.11 can lose a cancellation. This ends the loop too.
            await asyncio.wait([inputs], timeout=40)
        await self.close(force=True)
        if events is not asyncio.current_task():
            events.cancel()
            self.events.put_nowait((None, None))

    # Messages from the owner

    def accept(self, identity, content, attachments=(), **details):
        """Save a message before anything else happens with it."""
        self.pending[identity] = dict(details, content=content, attachments=list(attachments), at=time.time(), state='queued')
        if self.returning:
            self.pending[identity].update(state='held', reason='busy')
        self.bot.store.save()
        if self.returning:
            self.bot.spawn(self.say('💻 Returning to your computer. Your message is waiting.',
                                    [row(button('Try again', 'takeover:' + self.channel),
                                         button('Leave it', f'leave:{self.channel}:busy'))]))
            return
        self.inputs.put_nowait(identity)

    async def _inputs(self):
        await self.bot.recovered.wait()
        while True:
            identity = await self.inputs.get()
            if identity is None or self.gone:
                return
            try:
                await self.handle(identity)
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.bot.fail(error)
            except Exception as error:  # One bad message must not end the channel.
                self.bot.log(f'conversation error: {type(error).__name__}')
                with contextlib.suppress(Exception):
                    entry = self.pending.get(identity)
                    if not entry:
                        continue
                    if entry['state'] in ('sent', 'answered'):
                        self.settle(identity)
                        await self.say('⚠️ Delivery is unknown. Check the conversation. CX will not repeat this message.')
                    elif entry['state'] == 'queued' and not entry.get('confirmed'):
                        self.settle(identity)
                        await self.say('⚠️ Your message was not sent. ' + text.plain(redact(str(error), self.bot.secrets), 500))
                    else:
                        entry.update(state='held', reason='busy')
                        self.bot.store.save()
                        await self.say('⚠️ Your message was not sent. It is waiting.',
                                       [row(button('Try again', 'takeover:' + self.channel), button('Leave it', f'leave:{self.channel}:busy'))])

    async def handle(self, identity):
        entry = self.pending.get(identity)
        if not entry or entry['state'] != 'queued':
            return
        content, images, problems, texts = await self.bot.attachments(entry)
        if problems:
            await self.say('⚠️ ' + '\n'.join(problems))
        if not content and not images and not texts:
            self.settle(identity)
            return
        if not entry.get('confirmed') and time.time() - sent_at(identity) > OFFLINE_LIMIT:
            entry['state'] = 'held'
            self.bot.store.save()
            await self.say('🕒 You sent this while CX was offline:\n> ' + text.escape(text.plain(content or ('an image' if images else 'a file'), 300)) + '\nShould I run it now?',
                           [row(button('Run it', f'run:{self.channel}:{identity}', 1), button('Ignore', f'leave:{self.channel}:{identity}'))])
            return
        self.bot.store.audit('prompt', self.bot.owner, channel=self.channel, message=identity, characters=len(content), images=len(images), files=len(texts))
        if str(entry.get('timer')).startswith('call:') and not await self.bot.call_wanted(entry):  # The call ended while Discord held it up.
            self.settle(identity)
            return
        echo = entry.pop('echo', False)  # Discord does not show what was typed in a form.
        if echo:
            self.bot.store.save()
            title = '📞 **Call**' if str(entry.get('timer')).startswith('call:') else '🧭 **Queue**' if str(entry.get('timer')).startswith('decision:') else '⏰ **Timer**' if entry.get('timer') else '🧑 **You**'
            await self.bot.post(self.channel, '', embeds=[copy_box(title + '\n' + text.split(content, 3500)[0])], silent=True, forever=True)
            if str(entry.get('timer')).startswith('call:') and not await self.bot.call_wanted(entry):  # Discord can hold up this message for long.
                self.settle(identity)
                return
        if entry.get('quiet'):
            content += clock.ONLY_NEWS
        await self.prompt(identity, content, images, texts)

    async def prompt(self, identity, content, images, texts=()):
        record, entry = self.record, self.pending[identity]
        if entry.get('timer') and self._occupied(identity):
            await self._leave_out(identity, entry)
            return
        ask = self.bot.open_question(self.channel)
        if ask and (content or texts) and not images and (not self.joined or self.bot.config.get('join', True)):
            entry['state'] = 'sent'
            self.bot.store.save()
            await self.bot.answer_with_text(ask, text.with_files(content, texts))
            self.settle(identity)
            return
        record['used'] = time.time()
        await self.type()
        try:
            await self.ensure()
        except Busy as busy:
            if entry.get('timer'):  # Never ask to end a terminal for it.
                self.settle(identity)
                if self.bot.decision(busy):
                    await self.bot.timer_result([entry], 'stopped')
                else:
                    self.bot.timer_skipped(entry, 'open on the computer')
                return
            waiting = any(item['state'] == 'held' and item.get('reason') == 'busy' for item in self.pending.values())
            entry.update(state='held', reason='busy')
            self.bot.store.save()
            await self._explain_busy(busy.record, waiting)
            return
        except (DriverError, OSError) as error:
            controls = []
            if entry.get('confirmed') or record.get('id') and self.handoff().data:
                entry.update(state='held', reason='busy')
                self.bot.store.save()
                controls = [row(button('Try again', 'takeover:' + self.channel), button('Leave it', f'leave:{self.channel}:busy'))]
            else:
                self.settle(identity)
            await self.bot.timer_result([entry], 'failed')
            await self.say('⚠️ **The assistant could not start.** Your message was not sent.\n' + text.escape(redact(str(error), self.bot.secrets))[:900], controls)
            return
        if entry.get('timer') and self._occupied(identity):  # Something started during the opening.
            await self._leave_out(identity, entry)
            return
        # From here on the assistant may have it. It is never sent again.
        options = {}
        if self.joined:
            options['client'] = entry['client'] = str(uuid.uuid4())
        if texts and getattr(self.driver, 'keeps_files', False):
            options['files'] = texts  # Its terminal takes no long text and no tabs.
        else:
            content = text.with_files(content, texts)
        entry['state'] = 'sent'
        self.bot.store.save()
        try:
            self.delivering += 1
            try:
                await self.driver.prompt(content, images, **options)
            finally:
                self.delivering -= 1
        except (DriverError, OSError, asyncio.TimeoutError) as error:
            if identity not in self.pending:
                return
            self.settle(identity)
            await self.bot.timer_result([entry], 'failed')
            if isinstance(error, RpcRefused):
                await self.say('⚠️ ' + str(error) if record['agent'] == 'claude' else '⚠️ Codex refused the message. It was not sent.')
            else:
                await self.say('⚠️ Delivery is unknown. CX will not send this message again.\n' + text.escape(redact(str(error), self.bot.secrets))[:900])

    def _occupied(self, own=None):
        """Whether a timer has to stay away: a message, a turn or a question is open. A held message only waits for the owner."""
        driver = self.driver
        return bool(any(entry['state'] != 'held' for key, entry in self.pending.items() if key != own)
                    or self.finishing or self.held or self.returning or self.switching.locked()
                    or driver and (driver.active or driver.asks) or self.bot.open_question(self.channel))

    async def _leave_out(self, identity, entry):
        self.settle(identity)
        self.bot.timer_skipped(entry, 'the assistant was busy')
        await self.say('⏰ Left out, because the assistant is busy.', silent=True)

    async def switch_workflows(self, chosen):
        tasks = []
        if self.shared and self.driver:
            driver = self.driver
            await driver.activity()
            tasks.extend([None] if driver.workflows_unknown else driver.workflows)
        for item in chosen:
            found = await asyncio.to_thread(local_workflows, item['pid'], item['started'])
            tasks.extend([None] if found is None else found)
        return tasks

    async def _explain_busy(self, holder, waiting):
        leave = button('Leave it', f'leave:{self.channel}:busy')
        surely, possibly = holder.get('surely') or [], holder.get('possibly') or []
        if waiting:
            await self.say('💻 The conversation is still open on your computer. This message waits too.', silent=True)
        elif holder.get('ambiguous'):
            await self.say('⚠️ CX cannot match this conversation to one Codex launch. SSH and launch permissions '
                           'cannot be verified. Resume the exact conversation on the computer with its original '
                           'options before retrying. Your message was not sent.',
                           [row(button('Try again', 'takeover:' + self.channel), leave)])
        elif holder.get('holder') == 'discord':
            await self.say('⚠️ Another copy of the bot has this conversation open. Your message waits.',
                           [row(button('Try again', 'takeover:' + self.channel, 1), leave)])
        elif not surely and len(possibly) > 1:
            await self.say(f'💻 **This conversation may be open in one of {len(possibly)} terminals on your computer.**\nI cannot tell which one, so I end none of them. '
                           'Close it there. If it is not open, continue here.',
                           [row(button('Continue here', 'anyway:' + self.channel, 1), leave)])
        else:
            state = self.handoff()
            linked = await self.compatible(state, surely, possibly)
            where = 'is' if not possibly else 'may be'
            title = f'💻 **This conversation {where} open on your computer.**'
            if holder.get('unresolved'):
                title = '💻 **CX cannot match this conversation to one Codex launch. Launch options and extra files cannot follow.**'
            if holder.get('closed'):
                title = '💻 **The previous terminal is closed.**'
            if holder.get('missing'):
                title = '💻 **The previous SSH session is unavailable.**'
            if linked:
                what = ('The terminal stays open. SSH, the remote mount and command IDs stay with it.' if state.data['ssh']
                        else 'The local terminal stays open for your return.')
            else:
                what = ('This terminal is closed, disconnected or incompatible. Take over only to continue without live SSH, '
                        'the remote mount or any unavailable scratch files. Leave it to keep work on the computer.')
            missing = state.resources({})[1]
            if missing:
                what += ' Missing: ' + text.escape(redact(', '.join(missing), self.bot.secrets))[:800] + '.'
            if not linked:
                self.record['choice'] = dict(token=secrets.token_hex(6), generation=holder.get('unresolved') or state.data.get('generation'),
                                             terminals=[[i['pid'], i['started']] for i in surely or possibly])
                self.bot.store.save()
            self.switch_tasks = await self.switch_workflows(surely or possibly)
            if None in self.switch_tasks:
                what += '\n⚠️ CX could not check whether a local workflow is running. Switching may stop it.'
            known = [task for task in self.switch_tasks if task]
            if known:
                names = text.escape(redact(', '.join(known), self.bot.secrets))
                what += '\n⚠️ Switching stops these local workflows: ' + shorten(names, 700) + '.'
            control = 'takeover:' + self.channel if linked else f"without:{self.channel}:{self.record['choice']['token']}"
            waiting_notice = '' if self.joined else ' Your message is waiting.'
            await self.say(title + '\n' + what + ' History stays. Container work, watches and unsent drafts stop.' + waiting_notice,
                           [row(button('Take over', control, 1),
                                *([button('It is not open', 'anyway:' + self.channel)] if possibly else []), leave)])

    @staticmethod
    def matching_terminal(state, surely, possibly):
        if len(surely) != 1 or possibly or not state.data:
            return False
        child = state.child()
        return (state.data.get('pending') == surely[0].get('pending')
                and child.is_file() and child.read_text() == str(surely[0]['pid'])
                and state.supervisor_alive())

    async def compatible(self, state, surely, possibly):
        return (self.matching_terminal(state, surely, possibly)
                and (not state.data['connect'] or state.data['ssh']) and await asyncio.to_thread(state.live))

    def release_held(self, identity=None):
        """Queue held messages again after the owner confirmed them."""
        count = 0
        for key, entry in list(self.pending.items()):
            if entry['state'] == 'held' and (key == identity or identity is None and entry.get('reason') == 'busy'):
                entry.update(state='queued', confirmed=True)
                entry.pop('reason', None)
                self.inputs.put_nowait(key)
                count += 1
        if count:
            self.bot.store.save()
        return count

    async def stop(self):
        """Ask the assistant to stop, and end it when it does not react."""
        driver = self.driver
        if not driver or not driver.busy:
            return
        if self.joined:
            try:
                turn = driver.turn
                await driver.verify()
                if turn and driver.turn == turn:
                    await asyncio.wait_for(driver.interrupt(), STOP_WAIT)
            except (DriverError, OSError, TimeoutError):
                await self.say('⚠️ Could not confirm Stop. Check the running turn on the computer.')
            return
        if driver.active or driver.asks:
            with contextlib.suppress(DriverError, OSError, asyncio.TimeoutError):
                await asyncio.wait_for(driver.interrupt(), STOP_WAIT)
            for _ in range(int(STOP_WAIT * 4)):
                if not driver.active:
                    return
                await asyncio.sleep(.25)
            await self.close(force=True)
            await self.say('⏹️ The assistant did not react, so I ended it. Your next message starts it again.')
        else:
            await self.close(force=True)
            await self.say('⏹️ The background work was ended.')

    # Output from the assistant

    async def _emit(self, kind, data):
        if kind == 'settings':
            if self.driver and self.joined:
                with contextlib.suppress(OSError, ValueError):
                    level = data['effort']
                    if level is None and self.last_card:
                        level = self.last_card[1].get(data['model'], {}).get('default')
                    self.handoff().remember_model(data['model'], level)
                if self.last_card:  # Also during a change by the card itself. Another one can arrive from the terminal meanwhile.
                    self.bot.spawn(self.refresh_model_card(self.driver))
            return
        if kind == 'done' and self.after_reply:
            with contextlib.suppress(OSError, ValueError):
                self.handoff().remember_model(*self.after_reply)
            self.after_reply = None
        if kind == 'done':
            # Saved at once: posts can wait for Discord, but this turn is over.
            sent = [identity for identity, entry in self.pending.items() if entry['state'] == 'sent']
            if data.get('joined'):
                sent = [key for key in sent if self.pending[key].get('client') in data['clients']]
            finished = sent[:len(sent) - min(len(sent), data.get('queued') or 0)]
            for identity in finished:
                self.pending[identity]['state'] = 'answered'  # Until the reply is posted.
            record = self.record
            record['used'] = time.time()
            if not data.get('joined'):
                record['own'] = record['shown'] = record['used']
            self.bot.store.save()
            data = dict(data, finished=finished)
            self.finishing += 1
        self._put(kind, data)

    def _put(self, kind, data=None):
        self.unhandled += 1
        self.events.put_nowait((kind, data or {}))

    async def _events(self):
        while True:
            timeout = None
            if self.held:
                timeout = max(0.05, self.held[1] - time.monotonic())
            elif self.started:
                timeout = 2
            elif self._watching():
                timeout = CHECK_WORK
            try:
                kind, data = await asyncio.wait_for(self.events.get(), timeout)
            except asyncio.TimeoutError:
                kind, data = 'tick', {}
            if kind is None:
                return
            if kind == 'tick':
                self.unhandled += 1
            try:
                await self._event(kind, data)
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.bot.fail(error)
            except Exception as error:
                self.bot.log(f'could not post to Discord: {type(error).__name__}: {error}')
            finally:
                self.unhandled -= 1
            self.bot.menu_changed()

    async def _event(self, kind, data):
        if kind == 'scratch-warning':
            await self.say('⚠️ Scratch restore failed. Some /tmp files may be missing.')
            return
        if kind == 'limits':
            self.bot.limits[self.record['agent'], self.record['account']] = data['limits'], time.time()
        if kind in ('limits', 'notes'):
            await self._note()
            return
        if kind == 'later':
            await self._flush(silent=True)
            await self.say('💻 Claude Code is still working. It gets your message after this reply. **Stop** ends the reply early.', silent=True)
            return
        if kind == 'waiting':
            await self.say('💻 Your message is waiting. Close any dialog or finish the second draft on the computer. CX will keep your stashed draft.', silent=True)
            return
        assistant = 'Claude Code' if self.record['agent'] == 'claude' else 'Codex'
        if kind == 'joined':
            driver = data['driver']
            self.left = False
            if self.driver is driver:
                words = f'💻 **Joined the open {assistant} session.** You can keep using both devices.'
                buttons = [row(button('Take over', 'phone:' + driver.token))]
                old = self.record.get('computer')
                card = old and await self.bot.edit(self.channel, old['message'], words, buttons, forever=True)
                if not card:
                    card = await self.say(words, buttons, silent=True)
                self.record.pop('computer', None)
                self.record['joined'] = card['id']
                self.bot.store.save()
                if not driver.active:
                    await self._note()
                    self.look()
        elif kind == 'detached':
            await self._flush(silent=True)
            self.started = None
            for key in ('status', 'joined'):
                message = self.record.pop(key, None)
                if message:
                    await self.bot.edit(self.channel, message, f'💻 Left the open {assistant} session.', [], forever=True)
            self.bot.store.save()
            if data.get('withdrawn'):
                await self.say(f"⚠️ Messages not sent before disconnecting: {data['withdrawn']}. "
                               "Your next message will try to rejoin.")
            if data['unknown']:
                warning = '⚠️ Delivery is unknown. Check the conversation. CX will not repeat your message.'
                if self.record['agent'] == 'claude':
                    warning += ' The Discord text may still be in the terminal input and your draft may still be stashed. Check both before pressing Enter.'
                await self.say(warning)
                self.record.pop('unknown', None)
                self.bot.store.save()
            elif not data['closed']:
                self.bot.log(f'Left the {assistant} session. The display changed or the connection ended.')
            self.left, self.note_failed = True, False  # Nobody reports what still runs there now.
            await self._drop_note()
        elif kind == 'prompt':
            if not data.get('automatic'):
                self.record['mine'] = data['mine']
            await self._flush(silent=True)
            if not data['mine'] and not data.get('automatic'):
                words = redact(data['text'] or '📎 Image', self.bot.secrets)
                for part in text.split(words, 3500):
                    await self.bot.post(self.channel, '', embeds=[copy_box('💻 **You, on the computer**\n' + part)],
                                        silent=True, forever=True)
            self.receipt('user', data)
        elif kind == 'tick':
            if self.held and time.monotonic() >= self.held[1]:
                await self._flush(silent=True)
            await self._progress()
            if self.started and self.record.get('old_notes'):
                await self._discard()
            if not self.started and time.monotonic() - self.checked_at >= CHECK_WORK:
                await self._note()  # Also repeats what Discord did not accept
                self.look()
        elif kind == 'working':
            self.started, self.steps, self.turn = time.time(), [], secrets.token_hex(4)
            self.words = ''
            self.spoke, self.failed, self.left = False, -60.0, False
            await self.type()
            await self._new_status()
            await self._drop_note()
        elif kind == 'step':
            if data.get('agent'):
                await self.bot.agent_step(self, data['agent'], data['text'])
            else:
                await self._flush(silent=True)
                self.steps.append((time.time(), data['text']))
                await self._progress()
        elif kind == 'text':
            if data.get('agent'):
                await self.bot.agent_text(self, data['agent'], data['text'])
            else:
                await self._flush(silent=True)
                # Wait briefly: the last block of a turn may notify, others not.
                self.held = (data['text'], time.monotonic() + 2, data if data.get('source') else None)
        elif kind == 'agent':
            await self.bot.agent_state(self, data)
        elif kind == 'background':
            await self._note()
        elif kind == 'ask':
            await self._flush(silent=True)
            if 'source' in data and (self.driver is not data['source'] or data['key'] not in self.driver.asks):
                return
            await self.bot.show_ask(self, data)
            await self._progress(force=True)
        elif kind == 'ask-ended':
            await self.bot.end_ask(self.channel, data['key'])
        elif kind == 'done':
            try:
                await self._done(data)
            finally:
                self.finishing -= 1
        elif kind == 'exit':
            await self._exited(data)

    async def _exited(self, data):
        if self.driver and not self.driver.alive:
            self.driver = None
            self._unlock()
        if data.get('error'):
            self.bot.log('assistant ended: ' + redact(data['error'], self.bot.secrets))
            if time.monotonic() - self.failed > 5 and not self.gone:
                await self.say('⚠️ The assistant ended. If you just sent a message, it may not have been read. Your next message starts it again.')
        for thread in list(self.threads):
            await self.bot.agent_state(self, dict(agent=thread, name='', state='ended'))
        await self._note()

    async def _done(self, data):
        elapsed = time.time() - (self.started or time.time())
        self.bot.workflows_due.set()  # The assistant may have started one.
        record = self.record
        self.started = None
        timers = [entry for entry in map(self.pending.get, data['finished']) if entry and entry.get('timer')]
        words = self.held[0] if self.held else self.words
        nothing = any(entry.get('quiet') for entry in timers) and words.strip().strip('.*`"').upper() == clock.NOTHING
        silent = data.get('silent', False) or bool(nothing)
        await self._flush(silent=silent)
        if data['status'] == 'failed':
            self.failed = time.monotonic()
            await self.say('❌ **The assistant stopped with an error.**\n' + text.escape(redact(data.get('error') or 'No details were given.', self.bot.secrets))[:1200], silent=silent)
        elif not self.spoke and not silent and elapsed > 5 and data['status'] == 'completed':
            await self.say('✅ Finished.')
        for identity in data['finished']:
            self.pending.pop(identity, None)
        await self.bot.timer_result(timers, data['status'])
        await self._final_status(data['status'], elapsed)  # Also saves.
        await self._note()
        self.look()
        # Closing the driver can itself finish a turn. Don't launch history
        # subprocesses just as shutdown cancels this event task.
        if self.gone:
            return
        if record.get('title') and record.get('untitled') and record.get('id'):
            await self.bot.sync_title(self.channel)
        if not any(self.bot.channel_of(item) == self.channel for item in self.bot.rows):
            self.bot.spawn(self.bot.refresh())  # Now the new conversation has a place in the menu.

    def receipt(self, role, item):
        if item and item['text'].strip():
            seen = self.record.setdefault('mirrored', [])
            seen.append(self.bot.message_key(dict(role=role, id=item['id'], text=item['text'].strip())))
            del seen[:-MIRROR_LIMIT]
            self.bot.store.save()

    async def _flush(self, silent):
        if not self.held:
            return
        held, self.held = self.held, None
        self.words = held[0]
        words, paths = files.split(held[0])
        if words or not paths:
            await self.bot.reply(self.channel, words, silent)
        if paths:
            self.bot.spawn(self._send_files(self.driver, paths, silent or bool(words)))
        if len(held) > 2:
            self.receipt('assistant', held[2])
        if not silent:
            self.spoke = True

    async def _send_files(self, driver, paths, silent):
        """Attach the files that a reply names. Each one that stays behind is listed with the reason.

        This runs beside the conversation, because a large file can take minutes.
        """
        paths, notes = list(dict.fromkeys(paths)), []
        async with self.sending:
            container = getattr(driver, 'container', None)
            if driver and not container and driver.process:
                container = await asyncio.to_thread(session_container, driver.process.pid, driver.started)
            group, size = [], 0
            for path in paths[:files.MOST]:
                try:
                    if not container:
                        raise files.Refused('The session is not open any more.')
                    name, data = await files.fetch(container, path, self.bot.file_limit)
                    if not data:
                        raise files.Refused('It is empty.')
                    if any(len(value) >= 8 and part in data for value in self.bot.secrets for part in (value.encode(), value.encode('utf-16-le'))):
                        raise files.Refused(files.REASONS['secret'])
                except files.Refused as refusal:
                    notes.append((path, str(refusal)))
                    continue
                if group and size + len(data) > self.bot.file_limit:
                    notes += await self._send_group(group, silent)  # Only one group is in memory.
                    group, size = [], 0
                group.append((name, data))
                size += len(data)
                del data
            if group:
                notes += await self._send_group(group, silent)
            if len(paths) > files.MOST:
                notes.append((f'{len(paths) - files.MOST} more', f'One reply can send {files.MOST} files.'))
            if notes:
                await self.say('⚠️ **Not sent:**\n' + '\n'.join(f'• {text.escape(redact(files.short(path), self.bot.secrets))}: {why}' for path, why in notes)[:1800], silent=silent)

    async def _send_group(self, group, silent):
        try:
            await self.bot.post(self.channel, '', files=group, silent=silent)
        except (DiscordError, Uncertain, RateLimited, ConnectionError) as error:
            self.bot.log(f'files not sent: {type(error).__name__}')
            why = 'Discord refused it.' if isinstance(error, DiscordError) and error.status < 500 else 'Discord could not be reached, or the connection is too slow.'
            return [(name, why) for name, _ in group]
        self.bot.store.audit('files', self.bot.owner, channel=self.channel, names=[name for name, _ in group], bytes=sum(len(data) for _, data in group))
        return []

    async def say(self, content, components=(), silent=False):
        return await self.bot.post(self.channel, content, components=components, silent=silent, forever=True)

    async def type(self):
        if time.monotonic() - self.typing > 8:
            self.typing = time.monotonic()
            with contextlib.suppress(DiscordError, Uncertain, RateLimited, ConnectionError):
                await self.bot.rest.request('POST', f'/channels/{self.channel}/typing', max_wait=1, attempts=1)

    # One message per turn shows what happens now.

    def _status(self):
        waiting = bool(self.driver and self.driver.asks)
        step = self.steps[-1][1] if self.steps else ''
        # Discord counts this time up on the phone, without another update from here.
        content = ('🟡 Waiting for your answer' if waiting else '⏳ Working') + f' · started <t:{int(self.started)}:R>'
        if step and not waiting:
            content += '\n> ' + text.escape(redact(step, self.bot.secrets))
        notes = self._notes()
        self.bot.remember_steps(self.turn, self.steps)
        self.status_shown, self.status_at = (step, waiting, notes), time.monotonic()
        content = '\n'.join(filter(None, (content, notes)))
        return content, [row(button('Stop', 'stop:' + self.channel, 4), *([button('Details', 'details:' + self.turn)] if self.steps else []))]

    async def _new_status(self, move=False):
        old = self.record.pop('status', None)
        if old and not move:
            await self.bot.edit(self.channel, old, '✅ Done', [], forever=True)
        if old and move:
            self.record.setdefault('old_notes', []).append(old)
        content, controls = self._status()
        posted = await self.bot.post(self.channel, content, components=controls, silent=True, forever=True)
        self.record['status'], self.moved_at = posted['id'], time.monotonic()
        self.bot.store.save()
        await self._discard()

    async def _progress(self, force=False):
        """Update the status now and then. A missed update does not matter."""
        message = self.record.get('status')
        if not self.started or not message:
            return
        if not (self.driver and self.driver.asks):
            await self.type()
        # Quick for the first steps, slower for long work, to stay below the limits.
        pause = 3 if time.time() - self.started < 60 else 10
        shown = (self.steps[-1][1] if self.steps else '', bool(self.driver and self.driver.asks), self._notes())
        if message != self.newest and not self.held and not shown[1] and time.monotonic() - self.moved_at >= MOVE_STATUS:
            # Words of the assistant pushed it up. Show it at the end of the channel again.
            await self._new_status(move=True)
            return
        if shown == self.status_shown or not force and time.monotonic() - self.status_at < pause:
            return
        content, controls = self._status()
        with contextlib.suppress(DiscordError, Uncertain, RateLimited, ConnectionError):
            await self.bot.edit(self.channel, message, content, controls)

    async def _final_status(self, final, elapsed):
        message = self.record.pop('status', None)
        self.bot.store.save()
        if not message:
            return
        if elapsed < 20 and not self.steps and final == 'completed' and await self._delete(message):
            return
        words = dict(completed='✅ Done', interrupted='⏹️ Stopped', failed='❌ Failed')[final] + f' after {text.duration(elapsed)}'
        if self.steps:
            words += f' · {len(self.steps)} step' + ('s' if len(self.steps) != 1 else '')
        self.bot.remember_steps(self.turn, self.steps)
        details = [button('Details', 'details:' + self.turn)] if self.steps else []
        await self.bot.edit(self.channel, message, words, [row(*details)] if details else [], forever=True)

    async def _delete(self, message, **options):
        try:
            await self.bot.rest.request('DELETE', f'/channels/{self.channel}/messages/{message}', **options)
        except (DiscordError, Uncertain, RateLimited, ConnectionError) as error:
            return getattr(error, 'status', None) == 404  # Somebody else deleted it.
        return True

    # One note at the end of the channel shows what still runs, and the usage.

    def _notes(self):
        driver, lines = self.driver, []
        if driver:
            self.context = driver.context or self.context
            lines += work_lines(self.bot.secrets, driver.work(), *(() if self.started else (driver.workflows, driver.scheduled)))
            if lines:
                lines.insert(0, '🔄 **Running in the background**' if self.started else '🔄 **Still running in the background**')
        record = self.record
        lines.append(text.usage(self.context, self.bot.limits.get((record['agent'], record['account']), ((), 0))[0]))
        return '\n'.join(filter(None, lines))

    def _watching(self):
        """Whether something can change here without an event."""
        driver, record = self.driver, self.bot.store.state['channels'].get(self.channel, {})
        return bool(self.note_failed or record.get('old_notes')
                    or driver and (driver.work() or driver.workflows or driver.workflows_unknown))

    async def _note(self):
        """Show what still runs. The conversation goes on, whatever Discord answers."""
        if self.gone or self.started or self.channel not in self.bot.store.state['channels']:
            return
        try:
            if self.left:
                await self._drop_note()
            else:
                await self._place_note()
            self.note_failed = False
        except (DiscordError, Uncertain, RateLimited, ConnectionError) as error:
            self.note_failed = True
            self.bot.log(f'the note was not updated: {type(error).__name__}')
        await self._discard()

    async def _place_note(self):
        """Move or update the note. It stays away while the status shows the same."""
        words = self._notes()
        if not words:
            await self._drop_note()
            return
        old = self.record.get('note')
        controls = [row(button('Stop it', 'stop:' + self.channel, 4))] if self.driver and self.driver.background and not self.joined else []
        if old and old == self.newest:
            if (words, bool(controls)) == self.note_shown:
                return
            if await self.bot.edit(self.channel, old, words, controls):
                self.note_shown = words, bool(controls)
                return
        posted = await self.bot.post(self.channel, words, components=controls, silent=True)
        self.record['note'], self.note_shown = posted['id'], (words, bool(controls))
        if old:
            self.record.setdefault('old_notes', []).append(old)
        self.bot.store.save()

    async def _drop_note(self):
        old = self.record.pop('note', None)
        if old:
            self.record.setdefault('old_notes', []).append(old)
            self.bot.store.save()
        await self._discard()

    async def _discard(self):
        """Delete notes that moved. What fails is repeated later, also after a restart."""
        old = self.record.get('old_notes', [])
        while old and await self._delete(old[0], attempts=2, max_wait=3):
            old.pop(0)
            if not old:
                self.record.pop('old_notes', None)
            self.bot.store.save()

    def look(self):
        """Ask what runs now, and for the limits of the account. This can take some seconds."""
        self.checked_at = time.monotonic()
        if not self.driver or self.gone:
            return
        self.look_again = self.looking  # Something can have started since the running look.
        if self.looking:
            return
        self.looking = True

        async def check():
            try:
                while (driver := self.driver) and not self.gone:
                    with contextlib.suppress(DriverError, OSError, asyncio.TimeoutError):
                        await driver.activity()
                    if self.driver is driver:
                        self._put('notes')
                        self.bot.spawn(self._ask_limits(driver))
                    if not self.look_again:
                        return
                    self.look_again = False
            finally:
                self.looking = False

        self.bot.spawn(check())

    async def _ask_limits(self, driver):
        """At most every five minutes for an account, whichever conversation asks."""
        key, now = (self.record['agent'], self.record['account']), time.time()
        if now - max(self.bot.limits.get(key, ((), 0))[1], self.bot.asked.get(key, 0)) < CHECK_LIMITS:
            return
        self.bot.asked[key] = now
        limits = None
        with contextlib.suppress(DriverError, OSError, asyncio.TimeoutError):
            limits = await driver.limits()
        if limits:
            self._put('limits', dict(limits=limits))
        elif limits is None:
            self.bot.asked[key] = now - CHECK_LIMITS + 60  # Try again sooner.


class Bot:
    def __init__(self, cx, data_home, rest, config, store, *, known_secrets=(), environment=None, log=print, cdn=None):
        self.cx, self.data_home, self.rest = str(cx), Path(data_home), rest
        self.application, self.guild, self.owner = str(config['application']), str(config['guild']), str(config['owner'])
        self.config, self.store, self.log = config, store, log
        self.environment = dict(os.environ if environment is None else environment)
        for key in (*handoff.SSH_KEYS, 'CX_SCRATCH_COPY', 'CX_HANDOFF_CANDIDATE', 'CX_HANDOFF_ID', 'CX_HANDOFF_SCRATCH', 'CX_HANDOFF_PENDING'):
            self.environment.pop(key, None)
        self.secrets = tuple(known_secrets)
        self.cdn = cdn
        self.user = None
        self.talks, self.cards, self.rows = {}, {}, []
        self.deletions = {}
        self.details = collections.OrderedDict()
        self.view = dict(page=0, archived=False, query='')
        self.membership = {}
        self.history_lock, self.setup_lock = asyncio.Lock(), asyncio.Lock()
        self.jobs = set()
        self.ready, self.recovered = asyncio.Event(), asyncio.Event()
        self.file_limit = files.SMALL
        self.called = {}  # When a channel was last named as one that can be called
        self.ring_rest = {}  # Calls that cannot ring for a while
        self.deciding = set()  # Questions of a queue that are just being put to a conversation
        self.gateway = None
        self.trouble = ''
        self.closing, self.starting = False, None
        self.open_lock, self.board_lock = asyncio.Lock(), asyncio.Lock()
        self.menu_buried = False
        self.caught_up, self.buffer, self.catching = False, [], {}
        saved = self.store.state['timers']
        if not isinstance(saved, dict) or any(not isinstance(timers, list) or not all(isinstance(timer, dict) and clock.valid(timer) for timer in timers)
                                              for timers in saved.values()):
            self.log('Left out damaged timers.')
            saved = saved if isinstance(saved, dict) else {}
            self.store.state['timers'] = {key: good for key, timers in saved.items() if isinstance(timers, list)
                                          and (good := [timer for timer in timers if isinstance(timer, dict) and clock.valid(timer)])}
        self.limits = {}     # (CLI, account): (pairs, when) of the usage that was last reported
        self.asked = {}      # (CLI, account): when the bot last asked for it
        self.killed = {}     # Notes of terminals that ended without a word: since when
        self.postponed = {}  # channel: (seconds, when) of the next attempt to show work from the computer
        self.set_aside()
        self.failure = None
        self.failed = asyncio.Event()
        self.menu_due = asyncio.Event()
        self.workflows_due = asyncio.Event()
        self.origins = {}
        self.menu_shown = None
        self.listed = 0.0
        self.history_stamp = None
        self.missing, self.deferred = {}, {}
        self.unreadable = set()
        self.sync_job = None
        self.retry_at, self.retry_delay = 0, 0
        self.cleanup_lock = asyncio.Lock()
        self.renames, self.sent_names = {}, {}
        self.hidden = 0
        self.reasons, self.unadded = {}, {}
        self.outdated = lambda: False
        self.version = None  # Of the running program. None says nothing about updates.
        self.image = None
        self.accounts = []

    def set_aside(self):
        """Separate what a previous run left behind from anything that arrives now."""
        for record in self.store.state['channels'].values():
            # Older bots did not distinguish an unsaved first turn from a
            # conversation opened out of history. Allow a full refresh interval.
            if 'new' not in record and record.get('untitled') and time.time() - record.get('used', 0) < 300:
                record['new'] = True
            left = record.setdefault('recover', {})
            if record.get('unknown'):
                left.update(sent=record.pop('unknown'), participating=True)
            for name in ('status', 'process', 'background', 'note', 'joined', 'participating'):
                if name in record:
                    left[name] = record.pop(name)
            if left.get('participating'):
                record.setdefault('left', time.time())
            pending = record.setdefault('pending', {})
            for identity in [key for key, entry in pending.items() if entry.get('timer') and entry['state'] == 'queued']:
                pending.pop(identity)  # The next run comes by itself.
            for state in ('sent', 'answered'):
                found = [entry['at'] for identity, entry in list(pending.items()) if entry['state'] == state and pending.pop(identity)]
                if found:
                    left[state] = min(found + ([left[state]] if left.get(state) else []))
            if not left:
                record.pop('recover')

    # Small helpers

    def allowed(self, project):
        return any(item['path'] == project for item in self.projects())

    def fail(self, error):
        self.failure = self.failure or error
        self.failed.set()

    def spawn(self, work):
        async def guard():
            try:
                await work
            except asyncio.CancelledError:
                raise
            except Fatal as error:
                self.fail(error)
            except Exception as error:
                self.log(f'background error: {type(error).__name__}: {redact(str(error), self.secrets)}')
        job = asyncio.create_task(guard())
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)
        return job

    async def patiently(self, attempt, forever, delivered=None):
        """Repeat a request that is safe to repeat until Discord answers.

        A nonce protects a repeated post for a few minutes. After a longer
        outage the channel itself shows whether the first attempt arrived.
        """
        began, delay, errors, failed, back = time.time(), self.rest.pause, None, False, False
        while True:
            try:
                if delivered and failed and time.time() - began > NONCE_VALID:
                    found = await delivered(began)
                    if found:
                        return found
                return await attempt()
            except (ConnectionError, Uncertain, RateLimited, DiscordError) as error:
                if isinstance(error, DiscordError) and error.status < 500:
                    raise  # Discord understood the request and refuses it.
                failed = True
                errors = (errors or time.time()) if isinstance(error, DiscordError) else None
                if errors and time.time() - errors > STUCK:
                    # The outage can end during this look. Only a request that fails
                    # again afterwards is refused, and others wait behind it.
                    works = await self.reachable()
                    if works and back:
                        raise
                    back = works
                if self.closing or not forever and time.time() - began > PATIENCE:
                    raise
                await asyncio.sleep(error.retry_after if isinstance(error, RateLimited) else delay)
                delay = min(delay * 2, 20 * self.rest.pause)

    async def reachable(self):
        with contextlib.suppress(ConnectionError, Uncertain, RateLimited, DiscordError):
            await self.rest.request('GET', '/gateway/bot')
            return True
        return False

    async def delivered(self, channel, began, content, embeds=(), files=None, receipt=None):
        for message in await self.rest.request('GET', f'/channels/{channel}/messages', query=dict(limit=20)):
            if receipt and message.get('nonce') and message['nonce'] != receipt['nonce']:
                continue
            if (str((message.get('author') or {}).get('id')) == self.user and sent_at(message['id']) > began - 5
                    and (message.get('content') or '').strip() == content.strip()
                    and len(message.get('attachments') or []) == len(files or ())
                    and [(item.get('title'), (item.get('description') or '').strip()) for item in message.get('embeds') or []]
                    == [(item.get('title'), (item.get('description') or '').strip()) for item in embeds]):
                return message
        return None

    async def post(self, channel, content, *, components=(), embeds=(), files=None, silent=False, forever=False, receipt=None):
        body = dict(content=content, components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[]),
                    flags=NO_PREVIEW | (SILENT if silent else 0), nonce=receipt['nonce'] if receipt else secrets.token_hex(12), enforce_nonce=True)
        if embeds:
            body['flags'] &= ~NO_PREVIEW

        async def delivered(began):
            return await self.delivered(channel, began, content, embeds, files, receipt)

        if receipt and time.time() - receipt['started'] > NONCE_VALID:
            previous = await delivered(receipt['started'])
            if previous:
                return previous
        if receipt and receipt.get('claude_alert'):
            # A rate limit or outage can outlast the question. Recheck before
            # every retry, including one after a lost response.
            async def send_alert():
                record = self.store.state['channels'].get(channel)
                if record and await self.pending_claude_alert(channel, record, receipt):
                    return await self.rest.request('POST', f'/channels/{channel}/messages', body, attempts=1, max_wait=0)
            return await self.patiently(send_alert, forever, delivered)
        posted = await self.patiently(lambda: self.rest.request('POST', f'/channels/{channel}/messages', body, files=files), forever, delivered)
        talk = self.talks.get(channel)
        if talk and posted:
            talk.newest = posted['id']
        return posted

    async def reply(self, channel, content, silent=False):
        """Post an assistant's text in as many parts and files as it needs."""
        parts, files = text.messages(redact(content, self.secrets))
        posts = [(part, []) for part in parts] or [('📎', [])]
        posts[-1] = (posts[-1][0], files[:10])
        posts += [('📎', files[index:index + 10]) for index in range(10, len(files), 10)]
        for index, (part, attached) in enumerate(posts):
            quiet = silent or index < len(posts) - 1
            try:
                await self.post(channel, part, files=attached or None, silent=quiet, forever=True)
            except DiscordError as error:
                if error.status in (403, 404):
                    raise
                # Discord refuses this text. Show it as a file instead of losing it.
                self.log(f'Discord refused a reply: {error}')
                await self.post(channel, '📎 Discord could not show this part of the reply.', files=[('reply.md', part.encode())], silent=quiet)

    async def edit(self, channel, message, content='', components=(), embeds=(), forever=False):
        body = dict(content=content, components=list(components), embeds=list(embeds), allowed_mentions=dict(parse=[]))
        try:
            request = lambda: self.rest.request('PATCH', f'/channels/{channel}/messages/{message}', body)
            return await (self.patiently(request, True) if forever else request())
        except DiscordError as error:
            if error.status != 404:
                raise
        return None

    def remember_steps(self, turn, steps):
        self.details[turn] = steps
        self.details.move_to_end(turn)
        while len(self.details) > 100:
            self.details.popitem(last=False)

    def menu_changed(self):
        self.menu_due.set()

    def projects(self):
        return self.config.get('projects') or []

    def project_name(self, path):
        return next((item['name'] for item in self.projects() if item['path'] == path), Path(path).name if path else '')

    # Commands on this computer

    async def run(self, *arguments, stdin=None, timeout=120, starter=None):
        environment = {key: value for key, value in self.environment.items() if not key.startswith('CX_SESSION_')}
        environment.pop('CX_DISCORD_STARTER', None)
        if starter and UUID.fullmatch(starter):
            environment['CX_DISCORD_STARTER'] = starter
        process = await asyncio.create_subprocess_exec(
            self.cx, *arguments, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=environment, start_new_session=True)
        try:
            output, errors = await asyncio.wait_for(process.communicate(stdin), timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            raise DriverError('CX did not answer in time. The outcome is unknown') from None
        return process.returncode, output.decode('utf-8', 'replace'), errors.decode('utf-8', 'replace')

    async def history(self, op, **values):
        async with self.history_lock:
            return await self._history_locked(op, **values)

    async def _history_locked(self, op, **values):
        backend = 'deletion-backend' if op in ('plan', 'remove') else 'menu-backend'
        code, output, errors = await self.run('sessions', backend, timeout=600 if backend == 'deletion-backend' else 120, stdin=(json.dumps(dict(values, op=op)) + '\n').encode())
        try:
            answer = json.loads(output)
        except ValueError:
            answer = dict(error=shorten(errors.strip().split('\n')[-1].removeprefix('cx: ') or 'The history is not available', 300))
        if code or answer.get('error'):
            raise DriverError(answer.get('error') or 'The history is not available')
        return answer

    async def load_accounts(self):
        code, output, _ = await self.run('accounts', 'list', timeout=30)
        if not code:
            self.accounts = [tuple(line.split('\t')[:2]) for line in output.splitlines() if line.count('\t') >= 2]

    async def refresh(self):
        """Read the native history and match it with projects and channels."""
        paths = {item['path'] for item in self.projects()}
        stores, exclusive_projects = {}, set()
        for path in paths:
            # The launcher resolves named, adopted, origin and legacy path stores.
            try:
                code, output, _ = await self.run('env', 'which', path, timeout=15)
            except DriverError:
                continue
            if not code and (match := re.search(r'^Path: (/.+)$', output, re.M)):
                store = Path(match[1])
                stores.setdefault(store, []).append(path)
                if 'Rule: path' in output.splitlines():
                    exclusive_projects.add(path)
        # Keep the list and its classification in the same critical section.
        # Otherwise a rename, archive or deletion can finish while membership
        # is being read, then be overwritten by the older snapshot.
        async with self.history_lock:
            stamp = self.change_stamp()
            check = [(r['agent'], r['id']) for r in self.store.state['channels'].values()
                     if r.get('id') and self.allowed(r['project'])
                     and (not r.get('new') or time.time() - r.get('used', 0) >= 300)]
            try:
                snapshot = await self._history_locked('list', includeInternal=True, checkAbsent=check, compressedStarts=True)
                found = snapshot.get('rows')
                if not isinstance(found, list) or any(not isinstance(row, dict) or row.get('agent') not in AGENTS
                                                     or not UUID.fullmatch(str(row.get('id')))
                                                     or not isinstance(row.get('archived'), bool) for row in found):
                    raise DriverError('Incomplete session history')
            except DriverError as error:
                self.missing.clear()
                if 'No managed session history' not in str(error):
                    raise
                # No mounted history is not an empty, successful list.
                self.listed = time.time()
                self.history_stamp = stamp
                self.deferred.clear()
                self.retry_at = 0
                return
            keys = {(item['agent'], item['id']) for item in found}
            membership = await asyncio.to_thread(workflow_membership, self.data_home, self.environment, stores, keys, snapshot.get('starts') or {})
        rows, reasons, unadded = [], collections.Counter(), collections.Counter()
        ran = launches(self.data_home / 'conversations')
        # Count ordinary conversations even in hidden projects. Visibility
        # must never turn an ambiguous launch into a unique one.
        ordinary = [item for item in found if not item.get('internal') and (item['agent'], item['id']) not in membership]
        unique = {}
        codex = [launch for launch in ran if launch['agent'] == 'codex']
        for launch in codex:
            if launch['conversation'] or not launch['known'] or not (launch['running'] or launch.get('pending')):
                continue
            new = [item for item in ordinary if item['agent'] == 'codex' and item.get('created')
                   and launch['started'] <= item['created'] <= launch['until'] + 1]
            if len(new) == 1 and not any(other is not launch and other['started'] <= new[0]['created'] <= other['until'] + 1
                                         for other in codex):
                unique[new[0]['id']] = launch
        # Resolve ordinary conversations first, even when a reviewer comes
        # before its starter in the listing. Never infer a participant's project.
        records = {}
        for item in ordinary:
            key = item['agent'], item['id']
            file = ConversationFile(self.data_home, *key)
            record = file.read()
            if not record and item.get('created'):
                launch = match_launch(ran, item['agent'], item['created'])
                if launch:
                    file.note(launch['project'], launch['account'])
                    record = file.read()
            records[key] = record

        # Only the path rule identifies a single workspace. Named, adopted
        # and origin stores can also contain workflows from unadded projects.
        workflows = {w['id']: w for w in membership.values() if w.get('store') in stores}
        for workflow in workflows.values():
            candidates = stores[workflow['store']]
            path = candidates[0] if len(candidates) == 1 else None
            confirmed = path in exclusive_projects
            for key in workflow['starters']:
                try:
                    if key not in records:
                        records[key] = ConversationFile(self.data_home, *key).read()
                except (OSError, ValueError):
                    break
                if 'project' in records[key]:
                    project = records[key]['project']
                    if project not in candidates or (path is not None and project != path):
                        break
                    path = project
                    if key not in membership:
                        confirmed = True
            else:
                if confirmed:
                    workflow['path'] = path

        for item in found:
            key = item['agent'], item['id']
            workflow = membership.get(key)
            if item.get('internal') and not workflow:
                reasons['internal'] += 1
                continue
            record = ConversationFile(self.data_home, *key).read() if workflow else records[key]
            path = workflow['path'] if workflow else record.get('project')
            if workflow and record.get('project', path) != path:
                reasons['conflict'] += 1
                continue
            unknown = not workflow and path is None and self.config.get('unknown')
            if path not in paths and not unknown:
                if workflow:
                    reasons['unmatched'] += 1
                elif path is None:
                    reasons['unknown'] += 1
                else:
                    reasons['unadded'] += 1
                    unadded[path] += 1
                continue
            item.pop('terminal', None)
            if item['agent'] == 'codex' and item['id'] in unique:
                launch = unique[item['id']]
                if (record.get('holder') == 'terminal' and path == launch['project']
                        and record.get('account') == launch['account']):
                    with contextlib.suppress(OSError, ValueError):
                        bound = not launch.get('pending') or handoff.bind_new(self.data_home, launch, item['id'])
                        if bound and launch['running']:
                            item = dict(item, terminal=(launch['pid'], launch['started']))
            titled = not item['name'].startswith('Untitled Session [')
            if not titled:  # An ID means nothing on a phone. The start time does.
                item = dict(item, name=time.strftime('Untitled · %b %d, %H:%M', time.localtime(item.get('created') or item['updated'])))
            if workflow:
                item['workflow'] = '🤖 ' + text.plain(redact(workflow['task'], self.secrets), 48)
            account = record.get('account') if record.get('project') == path else None
            rows.append(dict(item, titled=titled, path=path, account=account))
        if stamp != self.change_stamp():
            return  # A computer mutation crossed the read. Leave the newer signal pending.
        self.history_stamp = stamp
        self.membership = membership
        self.reasons, self.unadded = reasons, unadded
        previous = self.rows
        self.rows, self.hidden, self.listed = rows, sum(reasons.values()), time.time()
        targets = {}
        absent = set(check).intersection(map(tuple, snapshot.get('absent', []))) - keys
        self.missing = {key: since for key, since in self.missing.items() if key in absent}
        for channel, record in list(self.store.state['channels'].items()):
            key = record['agent'], record.get('id')
            if record.get('new') and (key in keys or key in absent):
                record['new'] = False
                self.store.save()
            if key in absent:
                targets[channel] = 'missing'
            current = next((item for item in rows if item['agent'] == record['agent'] and item['id'] == record.get('id')), None)
            if not current:
                continue
            if current.get('archived') and current.get('path') in (None, record['project']) and not current.get('internal'):
                targets[channel] = 'archived'
                continue
            title = current['name']
            if title != record.get('title') and current['titled'] and not (record.get('untitled') and record.get('title')):
                if current.get('workflow') and not self.computer_access(channel, record):
                    continue
                record.update(title=title, untitled=False, relabel=True)
                self.store.save()
                self.spawn(self.label(channel))
            talk = self.talks.get(channel)
            if talk and not talk.driver and not talk.opening.locked():
                self.spawn(self.check_computer(channel, record, ran, current['updated']))
        # A native account filter or an incomplete mount may hide a saved
        # conversation. Keep its last known menu entry while it is unverified.
        uncertain = set(check) - keys - absent
        for item in previous:
            key = item['agent'], item['id']
            if (key in uncertain and not item.get('workflow') and self.shown(item)
                    and self.store.root / ('deleted-'+'-'.join(key)) not in stamp[1]):
                rows.append(item)
        self.menu_changed()
        await self.removed_items(targets, keys, stamp)

    def used_elsewhere(self, record, closed=False, found=None):
        """Whether a terminal may have continued a conversation since Discord last showed it.

        closed: only count terminals that surely had it open and have ended.
        """
        found = launches(self.data_home / 'conversations') if found is None else found
        if (record['agent'], record.get('id')) in self.membership:
            found = [item for item in found if item['conversation']]
        if closed:
            return 'behind' in record or any(
                item['agent'] == record['agent'] and item['conversation'] == record['id'] and item['known'] and not item['running']
                and item['until'] >= record.get('shown', 0) for item in found)
        if 'behind' in record or 'computer' in record or 'copies' in record:
            return True
        last = ConversationFile(self.data_home, record['agent'], record['id']).read()
        return last.get('holder') == 'terminal' and last.get('opened', 0) >= record.get('shown', 0) or any(
            item['agent'] == record['agent'] and item['project'] == record['project'] and item['conversation'] in (None, record['id'])
            and (item['until'] if item['known'] else item['started']) >= record.get('shown', 0) for item in found)

    async def terminals(self, record):
        """Terminals on this computer that surely or possibly have a conversation open."""
        if not record.get('id'):
            return [], []
        found = launches(self.data_home / 'conversations')
        open_ended = any(item['running'] and item['agent'] == record['agent'] and item['project'] == record['project']
                         and item['conversation'] is None for item in found)
        if open_ended:
            await self.refresh()  # Only a fresh list tells what that terminal may have changed.
        current = next((item for item in self.rows if item['agent'] == record['agent'] and item['id'] == record['id']), {})
        updated = 0 if (record['agent'], record['id']) in self.membership else current.get('updated', 0)
        surely, possibly = terminals(found, record['agent'], record['id'], record['project'], updated, record.get('own', 0))
        if open_ended and record['agent'] == 'codex' and not surely and current.get('terminal'):
            surely = [item for item in found if item['running'] and item['agent'] == 'codex'
                      and item['project'] == record['project'] and item['account'] == record['account']
                      and (item['pid'], item['started']) == current['terminal']]
            possibly = [item for item in possibly if item not in surely]
        # A terminal can resume a different conversation after launch. Keep
        # conservative launch matches for fallback, but never end a terminal
        # that is known to have switched away from this conversation.
        if record['agent'] in ('codex', 'claude'):
            running = [item for item in found if item['running'] and item['agent'] == record['agent']]
            for item, identity in await sessions.displays(running, self.data_home):
                item['display'] = identity
                if identity == record['id'] and item not in surely:
                    surely.append(item)
                    if item in possibly:
                        possibly.remove(item)
        # What the owner said about a terminal holds until the conversation changes again.
        cleared = {(pid, started) for pid, started, then in record.get('cleared') or [] if updated <= then + 5}
        return surely, [item for item in possibly if (item['pid'], item['started']) not in cleared]

    # Server setup

    async def prepare(self):
        """Find or create the category and the menu. Never touch other channels."""
        async with self.setup_lock:
            state = self.store.state
            channels = {item['id']: item for item in await self.rest.request('GET', f'/guilds/{self.guild}/channels')}
            private = [dict(id=self.guild, type=0, allow='0', deny=str(1 << 10)),
                       dict(id=self.owner, type=1, allow=str(1 << 10 | 1 << 11 | 1 << 16 | 1 << 38), deny='0'),
                       dict(id=self.user, type=1, allow=str(1 << 4 | 1 << 10 | 1 << 11 | 1 << 14 | 1 << 15 | 1 << 16 | 1 << 34 | 1 << 35 | 1 << 38), deny='0')]
            if state.get('category') not in channels:
                mine = next((item for item in channels.values() if item['type'] == 4 and PLAIN.get(item['name'], item['name']) == CATEGORY and self.private(item)), None)
                if not mine:
                    mine = await self.create_channel(dict(name=CATEGORY, type=4, permission_overwrites=private))
                state['category'] = mine['id']
                self.store.save()
            if state.get('menu') not in channels:
                mine = next((item for item in channels.values() if item.get('parent_id') == state['category'] and PLAIN.get(item['name'], item['name']) == MENU), None)
                if not mine:
                    mine = await self.create_channel(dict(name=MENU, type=0, parent_id=state['category'], position=0,
                                                          topic='Your CX conversations. Pick one to open it, or start a new one.'))
                state.update(menu=mine['id'], menu_message=None)
                self.store.save()
            if state.get('board') not in channels:
                self.drop_board()
                mine = next((item for item in channels.values() if item.get('parent_id') == state['category'] and PLAIN.get(item['name'], item['name']) == BOARD), None)
                state['board'] = mine['id'] if mine else None  # Created with the first workflow.
            for identity in (state['category'], state['menu'], state.get('board')):
                name = PLAIN.get((channels.get(identity) or {}).get('name'))
                if name:  # A name that the owner chose stays.
                    self.spawn(self.patiently(lambda identity=identity, name=name: self.rest.request('PATCH', f'/channels/{identity}', dict(name=name)), True))
            try:
                await self.tidy_menu()
            except DiscordError as error:
                if error.status != 403:
                    raise
                self.log('Discord does not let the bot read its menu channel')
            self.spawn(self.place_fixed())
            for channel, record in list(state['channels'].items()):
                if channel not in channels:
                    await self.forget(channel)
                elif not self.allowed(record['project']):  # Removed while the bot was not running.
                    await self.remove_channel(channel)
                elif channel not in self.talks:
                    self.talks[channel] = Talk(self, channel)
                    if 'seen' in record:
                        self.renamed(channel, channels[channel]['name'])  # Perhaps while the bot was not running.
                    record['seen'] = channels[channel]['name']
                    if record.get('relabel') or (channels[channel].get('topic') or '') != self.topic(record):
                        self.spawn(self.label(channel))
            self.menu_changed()

    async def place_fixed(self):
        """Put the fixed channels first, once. After that, the owner decides about the order."""
        state = self.store.state
        fixed = [identity for identity in (state['menu'], state.get('board')) if identity]
        if state.get('placed') == fixed:
            return
        children = [item for item in await self.rest.request('GET', f'/guilds/{self.guild}/channels') if item.get('parent_id') == state['category']]
        rest = sorted((item for item in children if item['id'] not in fixed), key=lambda item: (item.get('position', 0), int(item['id'])))
        order = fixed + [item['id'] for item in rest]
        await self.rest.request('PATCH', f'/guilds/{self.guild}/channels', [dict(id=identity, position=index) for index, identity in enumerate(order)])
        state['placed'] = fixed
        self.store.save()

    async def tidy_menu(self):
        """The menu channel holds the menu and nothing else. Only the bot's own posts are removed."""
        state = self.store.state
        for card in state['workflows'].values():
            if card.get('channel') == state['menu']:  # From an earlier version. It moves to its own channel.
                card.update(channel=None, message=None, shown=None, ended=False)
        for message in await self.rest.request('GET', f'/channels/{state["menu"]}/messages', query=dict(limit=100)):
            if str((message.get('author') or {}).get('id')) == self.user and message['id'] != state.get('menu_message'):
                with contextlib.suppress(DiscordError):
                    await self.rest.request('DELETE', f'/channels/{state["menu"]}/messages/{message["id"]}')
        self.store.save()

    def drop_board(self):
        """The workflow channel is gone. Cards of running workflows come back in a new one."""
        state = self.store.state
        for card in state['workflows'].values():
            if card.get('channel') == state.get('board'):
                card.update(channel=None, message=None, shown=None)
        state['board'] = None
        self.store.save()

    async def board(self):
        """The channel with one card per workflow."""
        state = self.store.state
        async with self.board_lock:
            if not state.get('board'):
                state['board'] = (await self.create_channel(dict(name=BOARD, type=0, parent_id=state['category'], position=1, topic=(
                    'One card per issue workflow. Each card is updated in place.'))))['id']
                self.store.save()
                self.spawn(self.place_fixed())
        return state['board']

    def private(self, channel):
        """Whether everyone else is kept out. A category that is merely named CX is not ours."""
        rules = {str(item.get('id')): item for item in channel.get('permission_overwrites') or []}
        # Another CX bot in the same server has its own category.
        return self.user in rules and bool(int((rules.get(self.guild) or {}).get('deny') or 0) & 1 << 10)

    async def create_channel(self, body):
        """A lost reply must not leave two channels: look for the result first."""
        try:
            return await self.rest.request('POST', f'/guilds/{self.guild}/channels', body)
        except Uncertain:
            await asyncio.sleep(2)
            known = set(self.store.state['channels'])
            for item in await self.rest.request('GET', f'/guilds/{self.guild}/channels'):
                if (item['name'], item['type'], item.get('parent_id')) == (body['name'], body['type'], body.get('parent_id')) and item['id'] not in known:
                    return item
            raise

    async def register_commands(self):
        words = dict(type=3)
        commands = [
            dict(name='new', description='Start a conversation'),
            dict(name='open', description='Open a conversation in its own channel',
                 options=[dict(words, name='conversation', description='Search by title or project', required=True, autocomplete=True)]),
            dict(name='rename', description='Rename this conversation', options=[dict(words, name='title', description='The new title', required=True, max_length=200)]),
            dict(name='model', description='View or change this conversation’s model and reasoning effort'),
            dict(name='stop', description='Stop what the assistant is doing in this channel'),
            dict(name='close', description='Remove this channel. The conversation stays in the menu'),
            dict(name='archive', description='Archive this conversation and remove its channel'),
            dict(name='pin', description='Keep this channel, or let it expire after a week again'),
            dict(name='history', description='Show earlier messages of this conversation'),
            dict(name='workflow', description='Work on a GitHub issue with cx-workflow',
                 options=[dict(type=4, name='issue', description='The issue number', required=True, min_value=1)]),
            dict(name='timer', description='Send a message to this conversation at regular times, or see its timers', options=[
                dict(words, name='when', description='For example 30m, every 2 hours, 8:00, weekdays 8:30', max_length=60),
                dict(words, name='text', description='What the assistant should do each time', max_length=1500),
                dict(words, name='notify', description='When Discord notifies you',
                     choices=[dict(name='After every run', value='always'), dict(name='Only if there is something new', value='news')])]),
            dict(name='status', description='Show what CX is doing'),
            dict(name='update', description='Look for a new version of CX and install it'),
            dict(name='refresh', description='Refresh the menu'),
        ]
        await self.rest.request('PUT', f'/applications/{self.application}/guilds/{self.guild}/commands',
                                [dict(command, type=1, default_member_permissions='0') for command in commands])

    # Gateway events

    async def event(self, name, data):
        if name == 'READY':
            self.user = str(data['user']['id'])
            self.caught_up = False  # Older messages come first.
            if self.starting:
                self.starting.cancel()
            self.starting = self.spawn(self.started())
        elif name == 'GUILD_CREATE' and str(data.get('id')) == self.guild:
            self.file_limit = files.LARGE if (data.get('premium_tier') or 0) >= 2 else files.SMALL
        elif name == 'MESSAGE_CREATE':
            if str(data.get('channel_id')) == self.store.state.get('menu') and str((data.get('author') or {}).get('id')) != self.user:
                self.menu_buried = True  # Someone wrote there. The menu moves below it.
                self.menu_changed()
            self.message(data)
        elif name == 'INTERACTION_CREATE':
            self.spawn(self.interaction(Interaction(self, data)))
        elif name == 'CHANNEL_UPDATE' and str(data.get('guild_id')) == self.guild:
            self.renamed(str(data['id']), data.get('name') or '')
        elif name == 'CHANNEL_DELETE' and str(data.get('guild_id')) == self.guild:
            identity = str(data['id'])
            if identity in self.store.state['channels']:
                self.store.audit('channel-deleted', self.owner, channel=identity)
                self.spawn(self.forget(identity))
            elif identity == self.store.state.get('board'):
                self.drop_board()
            elif identity in (self.store.state.get('category'), self.store.state.get('menu')) and self.ready.is_set():
                self.spawn(self.prepare())
        elif name == 'MESSAGE_DELETE' and str(data.get('id')) == self.store.state.get('menu_message'):
            self.store.state['menu_message'] = None
            self.menu_shown = None
            self.menu_changed()

    async def started(self):
        """Runs after each new gateway session, and repeats until it succeeds."""
        first, delay = not self.ready.is_set(), 2 * self.rest.pause
        while not self.closing:
            try:
                await self.prepare()
                if first:
                    try:
                        await self.register_commands()
                    except DiscordError as error:
                        self.log(f'the slash commands are not available: {error}')  # The menu does the same.
                    await self.load_accounts()
                    await self.recover()
                await self.missed()
                self.caught_up, buffer, self.buffer = True, self.buffer, []
                for data in buffer:
                    self.message(data)
                break
            except (DiscordError, ConnectionError, RateLimited, Uncertain, DriverError, OSError) as error:
                self.trouble = text.plain(redact(str(error), self.secrets), 300)
                self.log(f'not ready yet: {self.trouble}')
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)
        self.trouble = ''
        self.recovered.set()
        self.ready.set()
        await self.refresh()

    async def recover(self):
        """Close what a previous run left open. Never repeat a prompt that an assistant may have."""
        async def one(channel, record):
            if channel not in self.talks:  # Deleted in the meantime.
                return
            left = record.get('recover')
            if left:
                # Each step is dropped when it is done, so that a repeat does not post twice.
                process = left.get('process')
                if process and await asyncio.to_thread(end_container, process['pid'], process['at'], 3):
                    self.log('ended an assistant that a previous run left behind')
                left.pop('process', None)
                if left.get('joined'):
                    assistant = 'Claude Code' if record['agent'] == 'claude' else 'Codex'
                    await self.edit(channel, left.pop('joined'), f'💻 Left the open {assistant} session.', [])
                if left.get('status'):
                    notice = '💻 Check progress on the computer.' if left.get('participating') else '⚠️ Interrupted by a restart of the bot'
                    await self.edit(channel, left['status'], notice, [])
                    left.pop('status')
                if left.get('background'):
                    await self.edit(channel, left['background']['message'], left['background']['words'], [])
                    left.pop('background')
                if left.get('note'):  # Nobody knows any more whether it is still true.
                    record.setdefault('old_notes', []).append(left.pop('note'))
                    self.store.save()
                if record.get('old_notes'):
                    self.talks[channel]._put('notes')
                if left.get('sent'):
                    await self.post(channel, '⚠️ **CX restarted while it worked on your last message.** The outcome is unknown, so I did not send it again.')
                    since = min(left.pop('sent'), left.pop('answered', time.time()))
                    self.store.save()
                    if record.get('id') and not left.get('participating'):
                        self.spawn(self.catch_up(channel, since=since, title='💾 **Saved before the restart:**'))
                elif left.get('answered') and record.get('id') and not left.get('participating'):  # Finished, but Discord did not get the reply.
                    self.spawn(self.catch_up(channel, since=left.pop('answered'), title='💾 **This reply could not be sent before:**'))
                record.pop('recover', None)
                self.store.save()
            if any(item.get('reason') == 'busy' for item in record.get('pending', {}).values()):
                await self.post(channel, '⚠️ Interrupted switch. Waiting messages were not sent.',
                                components=[row(button('Try again', 'takeover:' + channel), button('Leave it', f'leave:{channel}:busy'))])
            # These never reached an assistant.
            for identity, entry in list(record.get('pending', {}).items()):
                if entry['state'] == 'queued' and channel in self.talks:
                    self.talks[channel].inputs.put_nowait(identity)

        async def guarded(channel, record):
            try:
                await one(channel, record)
            except DiscordError as error:
                if error.status >= 500:
                    raise
                self.log(f'a channel could not be recovered: {error}')

        await asyncio.gather(*(guarded(channel, record) for channel, record in list(self.store.state['channels'].items())))

    async def missed(self, only=None):
        """After a new gateway session, read what the owner wrote in the meantime."""
        for channel, record in list(self.store.state['channels'].items()):
            if only and channel != only:
                continue
            last, before, found = int(record.get('last') or 0), None, []
            try:
                for _ in range(20):  # The bot's own posts count as well.
                    page = await self.rest.request('GET', f'/channels/{channel}/messages', query=dict(limit=100, **(dict(before=before) if before else {})))
                    found += [item for item in page if int(item['id']) > last]
                    if len(page) < 100 or int(page[-1]['id']) <= last:
                        break
                    before = page[-1]['id']
            except DiscordError as error:
                if error.status == 404:
                    await self.forget(channel)
                elif error.status >= 500:
                    raise
                else:  # One channel must not stop the others.
                    self.unreadable.add(channel)
                    self.log(f'a channel cannot be read: {error}')
                continue
            self.unreadable.discard(channel)
            for item in sorted(found, key=lambda message: int(message['id'])):
                self.message(dict(item, guild_id=self.guild), old=True)

    def message(self, data, old=False):
        author = data.get('author') or {}
        channel, identity = str(data.get('channel_id')), str(data['id'])
        if (str(data.get('guild_id')) != self.guild or str(author.get('id')) != self.owner or author.get('bot')
                or data.get('webhook_id') or data.get('type', 0) not in (0, 19)):
            return
        if not self.caught_up and not old:
            self.buffer.append(data)
            return
        record, talk = self.store.state['channels'].get(channel), self.talks.get(channel)
        if record is None or talk is None or int(identity) <= int(record.get('last') or 0):
            return
        # From here on a replay of the same event is recognized.
        record['last'] = identity
        if not self.allowed(record['project']):
            self.store.save()
            self.spawn(talk.say('This project is no longer allowed in Discord. Add it again on your computer'))
            return
        if data.get('message_snapshots') and not data.get('content'):
            self.store.save()
            self.spawn(talk.say('⚠️ I cannot read forwarded messages. Copy the text into a message.'))
            return
        talk.accept(identity, (data.get('content') or '').strip(), [
            {key: item.get(key) for key in ('filename', 'size', 'content_type', 'url')} for item in (data.get('attachments') or [])[:10]])

    async def attachments(self, data):
        content, images, problems, texts = (data.get('content') or '').strip(), [], [], []
        for item in (data.get('attachments') or [])[:10]:
            name, size, kind = str(item.get('filename') or 'file'), int(item.get('size') or 0), str(item.get('content_type') or '').split(';')[0]
            shown = text.escape(text.plain(name, 80))
            if kind in IMAGES and size <= 5 * 1024 * 1024 and len(images) < 4:
                images.append((kind, base64.b64encode(await self.download(item['url'], 5 * 1024 * 1024)).decode()))
                continue
            if size > 512 * 1024:
                problems.append(f'{shown} is too large. I can read images up to 5 MB and text files up to 512 KB.')
                continue
            raw = await self.download(item['url'], 512 * 1024)
            try:
                body = raw.decode('utf-8')
                if '\0' in body:
                    raise ValueError
            except ValueError:
                problems.append(f'I can only read images and text files, so I skipped {shown}.')
                continue
            if name == 'message.txt' and not content:  # Discord turns a long message into this file.
                content = body.strip()
            else:
                texts.append((name, body))
        return content.strip(), images, problems, texts

    async def download(self, address, limit):
        parts = urlsplit(address)
        if not (parts.scheme == 'https' and parts.hostname in ('cdn.discordapp.com', 'media.discordapp.net')) and not (
                self.cdn and address.startswith(self.cdn)):
            raise DriverError('The attachment has an unexpected address')

        def read():
            with urllib.request.urlopen(urllib.request.Request(address, headers={'User-Agent': self.rest.agent}), timeout=30) as reply:
                data = reply.read(limit + 1)
            if len(data) > limit:
                raise DriverError('The attachment is too large')
            return data

        try:
            return await asyncio.to_thread(read)
        except OSError:
            raise DriverError('The attachment could not be downloaded') from None

    # Channels

    async def open_channel(self, agent, project, account, *, identity=None, title=''):
        """Return the channel for a conversation, and create it when needed."""
        async with self.open_lock:  # Two quick taps must not create two channels.
            return await self._open_channel(agent, project, account, identity, title)

    async def _open_channel(self, agent, project, account, identity, title):
        if not self.allowed(project):
            raise DriverError('This project is no longer allowed in Discord')
        channels = self.store.state['channels']
        if identity:
            existing = next((channel for channel, record in channels.items() if record['agent'] == agent and record.get('id') == identity), None)
            if existing:
                return existing, False
        await self.make_room()
        name = text.slug(title) if title else f'{text.slug(self.project_name(project))[:60]}-{(identity or secrets.token_hex(4))[:4]}'
        created = await self.create_channel(dict(name=name, type=0, parent_id=self.store.state['category'], topic=self.topic(dict(agent=agent, project=project, account=account, title=title, id=identity))))
        channel = created['id']
        channels[channel] = dict(agent=agent, id=identity, project=project, account=account, title=title, name=created['name'],
                                 seen=created['name'], used=time.time(), shown=time.time(), last=channel, untitled=not identity, new=not identity, pending={})
        if agent == 'claude' and identity:
            channels[channel].update(self.store.state.get('claude_receipts', {}).pop(digest(identity), {}))
        self.store.save()
        self.talks[channel] = Talk(self, channel)
        self.menu_changed()
        return channel, True

    def topic(self, record):
        """The channel description: where the conversation is and how to continue it there."""
        agent, project, identity = record['agent'], record['project'], record.get('id')
        lines = [record.get('title') or 'Untitled conversation',
                 f'📁 {self.project_name(project)}: {project}',
                 f'💻 Computer: {socket.gethostname()}',
                 f'🤖 {AGENTS[agent]}, account {record["account"]}']
        if identity:
            command = f'cx {shlex.quote(project)} --agent {agent} --account {record["account"]} -- {"resume" if agent == "codex" else "--resume"} {identity}'
            state = handoff.Handoff(self.data_home, agent, identity, project, record['account'])
            if state.data:
                command = state.command()
            lines += [f'🆔 {identity}', 'Continue it on the computer:', command]
        return redact('\n'.join(text.plain(line, 400) for line in lines), self.secrets)[:1024]

    async def describe(self, channel):
        await asyncio.sleep(0)  # The caller stores the ID first.
        await self.label(channel)

    async def make_room(self):
        channels = self.store.state['channels']
        while len(channels) >= SLOTS:
            idle = sorted((record.get('used', 0), channel) for channel, record in channels.items()
                          if self.allowed(record['project']) and not record.get('pinned') and not self.next_run(record) and not self.occupied(channel))
            for _, channel in idle:
                talk = self.talks.get(channel)
                if talk and talk.driver and not talk.joined and await talk.driver.activity() or self.occupied(channel):
                    continue
                await self.remove_channel(channel)
                break
            else:
                raise DriverError('All channels are in use. Close or unpin one first')

    async def remove_channel(self, channel):
        """Take a conversation out of Discord. It stays in CX."""
        talk = self.talks.get(channel)
        if talk:
            await talk.close(force=True)
        try:
            await self.patiently(lambda: self.rest.request('DELETE', f'/channels/{channel}'), False)
        except DiscordError as error:
            if error.status not in (403, 404):
                raise  # It still exists. Keep it, so that it can be removed later.
        await self.forget(channel)

    async def forget(self, channel):
        self.unreadable.discard(channel)
        self.deferred.pop(channel, None)
        talk = self.talks.pop(channel, None)
        record = self.store.state['channels'].pop(channel, None)
        if record is not None:
            if record['agent'] == 'claude' and record.get('id'):
                # A terminal question can outlive the Discord channel. Preserve
                # only hashes, excluding queued alerts we never tried to send.
                unsent = {part['key'] for part in record.get('copies', [])
                          if part.get('claude_alert') and 'started' not in part}
                notified = [key for key in record.get('notified', []) if key not in unsent]
                answered = record.get('answered', [])
                if notified or answered:
                    self.store.state.setdefault('claude_receipts', {})[digest(record['id'])] = dict(
                        notified=notified, answered=answered)
            self.store.save()
        for token in [token for token, card in self.cards.items() if card['channel'] == channel]:
            self.cards.pop(token)
        if talk:
            await talk.shutdown()
        self.menu_changed()

    async def revive(self, item, project, account):
        channel, created = await self.open_channel(item['agent'], project, account, identity=item['id'],
                                                   title=item['name'] if item['titled'] else '')
        if created:
            async with self.catching.setdefault(channel, asyncio.Lock()):
                await self.show_history(channel, 0, opening=True)
        return channel

    def computer_access(self, channel, record):
        """A saved channel alone is never authority to follow a different project."""
        if self.store.state['channels'].get(channel) is not record or not self.allowed(record['project']):
            return False
        agent, identity = record['agent'], record['id']
        owner = ConversationFile(self.data_home, agent, identity).read()
        workflow = self.membership.get((agent, identity))
        return (not (workflow and (workflow['active'] or workflow['path'] != record['project']))
                and owner.get('project', record['project']) == record['project']
                and not displayed_claims(self.data_home, [(agent, identity)]))

    def computer_owner(self, record, found, changed=None):
        """Exact launch/lock, or a project terminal which may have resumed this ID."""
        agent, identity = record['agent'], record['id']
        file = ConversationFile(self.data_home, agent, identity)
        owner = file.read()
        running = [item for item in found if item['agent'] == agent and item['running']]
        exact = [item for item in running if item['conversation'] == identity]
        if any(item['project'] != record['project'] for item in exact):
            return 'uncertain'
        if file.locked():
            if owner.get('holder') == 'discord':
                return None
            return 'active' if owner.get('holder') == 'terminal' and owner.get('project') == record['project'] else 'uncertain'
        if exact:
            return 'active'
        if (agent, identity) in self.membership:
            return None
        possible = [item for item in running if item['project'] == record['project']
                    and (not item['conversation']
                         or (agent == 'claude' and claude.reported_session(self.data_home, item, identity)))]
        if changed is not None:
            # A possible launch may own a file changed during its lifetime,
            # including a turn already in progress when the channel opened.
            possible = [item for item in possible if item['started'] <= changed + 1 and changed > record.get('own', 0)]
        if possible and owner.get('project') == record['project']:
            return 'possible'
        return None

    async def claude_questions(self, record, found, page):
        """Join hook reports to the native page, even before a history append."""
        resolved = set(record.get('answered', ()))
        if page:
            resolved.update(page['resolved'])
        pending, answered = await asyncio.to_thread(claude.reports, self.data_home, found, record,
                                                    lambda call: digest(call) in resolved)
        resolved.update(digest(call) for call in answered)
        if len(resolved) > len(record.get('answered', ())):
            record['answered'] = sorted(resolved)
            self.store.save()
        for call, (items, at) in pending.items():
            if digest(call) in resolved:
                continue
            if not page:
                # Keep the real history cursor. A first hook can even arrive
                # before Claude creates its transcript.
                cursor = record.get('tail') or dict(stamp=[0, 0, 0, at], offset=0)
                page = dict(cursor, rows=[], questions={}, resolved=set(), reset=False, appended=False, more=False)
            page['questions'].setdefault(call, dict(position=page['offset'], items=items))
            page['reported'] = max(page.get('reported', 0), at / 1e9)
        if page:
            for call in list(page['questions']):
                if digest(call) in resolved:
                    del page['questions'][call]
        return page

    async def pending_claude_alert(self, channel, record, part):
        # Recheck both sources after slow posts, outages or a bot restart.
        # Only hashes and the delivery nonce need to survive in state.json.
        found = await asyncio.to_thread(launches, self.data_home / 'conversations')
        page = await asyncio.to_thread(terminal_page, self.data_home, 'claude', record['id'])
        page = await self.claude_questions(record, found, page)
        if not page or not self.computer_access(channel, record):
            return
        changed = max(page.get('reported', 0), page['stamp'][3] / 1e9)
        if self.computer_owner(record, found, changed) not in ('active', 'possible'):
            return
        for call, entry in page['questions'].items():
            if digest(call) == part['question'] and isinstance(entry['items'], list):
                for index, question in enumerate(entry['items']):
                    if digest(call, index) == part['key'] and isinstance(question, dict):
                        return self.question_words(question)

    def question_words(self, question):
        if question.get('isSecret') or question.get('is_secret'):
            return
        words = question.get('question') or question.get('title')
        if not isinstance(words, str) or not words.strip():
            return
        options = question.get('options')
        if isinstance(options, list):
            words += ''.join('\n• ' + option for option in options if isinstance(option, str))
        return ('❓ **Your assistant is waiting**\n' + text.escape(redact(words, self.secrets))[:1600] +
                '\nAnswer on your computer, or send a message here and choose **Take over**.')

    async def drain_computer(self, channel, record, page=None, live=False):
        """Acknowledge one durable post at a time, including after a lost reply."""
        queue = record.get('copies', [])
        while queue:
            if not self.computer_access(channel, record):
                raise DriverError('The conversation is no longer available here')
            part = queue[0]
            # Reconcile failed alerts against newer results before retrying.
            # A closed terminal has no questions to answer on the computer.
            call = part.get('question')
            stale = call and not live
            content = part.get('content', '')
            if call and live and record['agent'] == 'claude':
                content = await self.pending_claude_alert(channel, record, part)
                stale = not content
            elif call and page and (page['reset'] or call in page['resolved']):
                stale = not any(digest(key) == call for key in page['questions'])
            if stale and record['agent'] == 'codex':
                # Reconcile a lost alert response before substituting the
                # completed AgentMessage. Its call ID can also arrive later.
                sent = 'started' in part and await self.delivered(channel, part['started'], part['content'], receipt=part)
                if not sent:
                    if part.get('fallback'):
                        queue[0] = dict(embeds=part['fallback'])
                        if 'started' in part:
                            queue[0].update(started=part['started'], nonce=part['nonce'])
                        self.store.save()
                        continue
                    if part.get('key') in record.get('notified', []):
                        record['notified'].remove(part['key'])
            if stale:
                queue.pop(0)
                if not queue:
                    record.pop('copies', None)
                self.store.save()
                continue
            if 'started' not in part:
                part.update(started=time.time(), nonce=secrets.token_hex(12))
                self.store.save()
            posted = await self.post(channel, content, embeds=part.get('embeds', []),
                                     components=part.get('components', []), silent=not part.get('question'),
                                     receipt=part)
            if 'activity' in part:
                record['computer'] = dict(message=posted['id'], at=part['activity'], work=part.get('work', ''))
            queue.pop(0)
            if not queue:
                record.pop('copies', None)
            self.store.save()

    @staticmethod
    def computer_words(at):
        return f'💻 **Open on your computer** · Last activity <t:{at}:R>' if at is not None else '💻 Computer session ended.'

    async def computer_status(self, channel, record, at=None, work=''):
        """work: what runs in the background there, as far as it is known."""
        card = record.get('computer')
        changed = card and card.get('work', '') != work
        if (not card and at is None) or (card and card['at'] == at and not changed):
            return
        if card and at is not None and not changed and time.time() - card.get('edited', 0) < 60:
            return
        words = self.computer_words(at) + work
        if card:
            updated = await self.edit(channel, card['message'], words)
            if not updated or at is None:
                record.pop('computer')
            else:
                card.update(at=at, edited=time.time(), work=work)
            self.store.save()
        if at is not None and 'computer' not in record:
            record['copies'] = [dict(content=words, activity=at, work=work)]
            await self.drain_computer(channel, record)

    async def follow(self, channel, record, owner, found):
        page = await asyncio.to_thread(terminal_page, self.data_home, record['agent'], record['id'], record.get('tail'))
        if not self.computer_access(channel, record):
            return
        talk = self.talks.get(channel)
        if not talk or talk.driver or talk.opening.locked():
            return
        # An unrelated ID-less terminal can outlive the terminal we followed.
        # Recheck even when the file is unchanged, before retrying any alerts.
        if record['agent'] == 'claude':
            page = await self.claude_questions(record, found, page)
        latest = page or record.get('tail')
        if owner == 'possible' and (latest or 'computer' in record):
            changed = max(latest.get('reported', 0), latest['stamp'][3] / 1e9) if latest else record['computer']['at']
            current = self.computer_owner(record, found, changed)
            if current == 'uncertain':
                return
            if not current:
                if any(name in record for name in ('computer', 'copies', 'behind')):
                    await self._catch_up(channel, None, '💻 **Continued on your computer:**')
                elif page:
                    record['tail'] = dict(stamp=page['stamp'], offset=page['offset'])
                return
        await self.drain_computer(channel, record, page, live=True)
        work = ''
        if record['agent'] == 'claude':  # Codex reports this only to a session that is joined.
            tasks, scheduled = await asyncio.to_thread(sessions.claude_work, self.data_home, found, record)
            if lines := work_lines(self.secrets, [task[1:] for task in tasks], scheduled=scheduled):
                work = '\n'.join(['', '🔄 **Running in the background**', *lines])
        if not page:
            if 'computer' in record and 'tail' in record:
                # Flush a throttled update even if the file has gone quiet.
                await self.computer_status(channel, record, int(record['tail']['stamp'][3] / 1e9), work)
            elif owner == 'active' and 'computer' not in record:
                opened = ConversationFile(self.data_home, record['agent'], record['id']).read().get('opened')
                await self.computer_status(channel, record, int(opened or record['used']), work)
            return
        since = record.get('shown', record.get('used', 0))
        await self.deliver_page(channel, record, page, since, work=work)

    async def deliver_page(self, channel, record, page, since=None, header=None, work=''):
        opening = header is not None
        if opening and record['agent'] == 'claude':
            await self.claude_questions(record, launches(self.data_home / 'conversations'), page)
        changed = max(page.get('reported', 0), page['stamp'][3] / 1e9)
        copies = []
        if opening:
            # A deferred record can predate the channel. Compare the whole
            # saved page with the opening receipts on exit or takeover.
            record['behind'] = 0
            record['checkpoint'] = []
            # Save the entire opening before the first POST, including the
            # status. A failed header or status must not strand older rows.
            copies.extend([header, dict(content=self.computer_words(int(changed)), activity=int(changed))])
        else:
            await self.computer_status(channel, record, int(changed), work)
        seen = record.setdefault('mirrored', [])
        known = {key[0] for key in seen + record.get('checkpoint', [])}
        notified = record.setdefault('notified', [])
        alerts = []
        delivered = []
        for call, entry in page['questions'].items():
            questions = entry['items']
            if not isinstance(questions, list):
                continue
            for index, question in enumerate(questions):
                key = digest(call, index)
                if key in notified or not isinstance(question, dict):
                    continue
                content = self.question_words(question)
                if not content:
                    continue
                alert = dict(question=digest(call), key=key)
                if record['agent'] == 'claude':
                    alert['claude_alert'] = True
                else:
                    alert['content'] = content
                if index == 0 and 'message' in entry:
                    item = entry['message']
                    alert['fallback'] = list(self.boxes([item]))
                    delivered.append(item)
                    known.add(item['id'])
                alerts.append((entry['position'], alert))
                notified.append(key)
        rows = []
        for item in page['rows']:
            if (opening or page['appended'] or item['at'] >= since) and item['id'] not in known:
                known.add(item['id'])
                if self.claim(record, item):
                    continue
                # Codex also records the question as an AgentMessage with
                # the call ID, sometimes in a later poll. Keep its saved
                # history fingerprint but display only the alert.
                if record['agent'] == 'codex' and item['role'] == 'assistant' and digest(item['id'], 0) in notified:
                    delivered.append(item)
                else:
                    rows.append(item)
        if rows and page['more'] and not opening:
            copies.append(dict(content=f'💻 **Continued on your computer:** (the last {len(rows)} messages)',
                               components=self.earlier(page)))
        # Questions are queued separately, but their receipts must follow
        # the same file order as the surrounding spoken messages.
        delivered.extend(rows)
        seen.extend(self.message_key(item) for item in sorted(delivered, key=lambda item: item['position']))
        if any(item['role'] == 'user' for item in rows):
            record['mine'] = False
        del seen[:-MIRROR_LIMIT]
        # Flush each run of gray boxes before the next recorded question.
        start = 0
        for position, alert in alerts:
            end = start
            while end < len(rows) and rows[end]['position'] <= position:
                end += 1
            copies.extend(dict(embeds=[box]) for box in self.boxes(rows[start:end]))
            copies.append(alert)
            start = end
        copies.extend(dict(embeds=[box]) for box in self.boxes(rows[start:]))
        if record['agent'] == 'codex':
            del notified[:-100]
        record.update(tail=dict(stamp=page['stamp'], offset=page['offset']), used=max(record.get('used', 0), changed))
        if copies:
            record['copies'] = copies
        self.store.save()
        await self.drain_computer(channel, record, live=True)

    @staticmethod
    def message_key(item):
        # Native Codex list items can have generated IDs and share a turn
        # timestamp. Keep ordered fingerprints too, one per delivered instance.
        return [item.get('id'), digest(item['role'], item['text'][:3000])]

    @classmethod
    def claim(cls, record, item):
        """Whether an open session already showed this row. Claude's hooks carry text but no transcript UUID."""
        if record['agent'] != 'claude' or item['at'] > record.get('left', 0):
            return False  # Written after the session was left
        identity, words = cls.message_key(item)
        receipt = next((key for key in record.get('mirrored', []) if key[0] is None and key[1] == words), None)
        if receipt:
            receipt[0] = identity  # A later repetition of the same text is new.
            return True
        return False

    @classmethod
    def saved_key(cls, record, item):
        key = cls.message_key(item)
        # Saved Codex pages share a stable turn time even when IDs change.
        # Live rollout receipts only have event times, so keep them untimed.
        if record['agent'] == 'codex' and 'position' not in item:
            key.append(item['at'])
        return key

    @staticmethod
    def item_anchor(item):
        return digest(item.get('id'), item['at'], item['role'], item['text'][:3000])

    @classmethod
    def earlier_anchor(cls, page):
        first = page['rows'][0]
        if 'position' in first:
            anchor = f"file-{first['position']}-{page.get('floor', 0)}"
        else:
            # The Codex app server can generate IDs and uses turn timestamps.
            # Keep a second key that a resumed terminal can also reproduce.
            # The saved turn time distinguishes repeated prompts when IDs
            # change. Leave room for the earlier: prefix in Discord's 100 chars.
            message = cls.message_key(first)
            anchor = '-'.join(('item', cls.item_anchor(first), digest(*message), message[1], digest(first['at'])[:12]))
        return anchor

    @classmethod
    def earlier(cls, page):
        if not page.get('more') or not page['rows']:
            return []
        return [row(button('Load earlier', 'earlier:' + cls.earlier_anchor(page)))]

    @classmethod
    def unseen(cls, record, rows, seen, more):
        missing = []
        remaining = dict(enumerate(seen))
        live_start = 0
        for item in rows:
            key = cls.saved_key(record, item)
            match = next((i for i, old in remaining.items() if old[0] and old[0] == key[0]), None)
            if match is None:
                for i, old in remaining.items():
                    # Claude hooks carry text but no transcript UUID.
                    if record['agent'] == 'claude' and old[0] is not None:
                        continue
                    if old[1] != key[1]:
                        continue
                    if len(old) == 2 and i < live_start:
                        continue
                    if len(old) == len(key) == 3 and old[2] != key[2]:
                        continue
                    match = i
                    break
            if match is not None:
                # On a truncated page, live receipts before the overlap
                # belong to earlier history. Keep them for Load earlier,
                # never for a later repetition of the same text.
                old = remaining.pop(match)
                # Async question cards can move within a saved turn.
                if more and len(old) == 2 and digest(old[0], 0) not in record.get('notified', []):
                    live_start = max(live_start, match + 1)
            elif key not in record.get('checkpoint', []):
                missing.append(item)
        seen[:] = remaining.values()
        return missing

    @classmethod
    def remember_earlier(cls, record, page, seen):
        # Carry only unmatched delivery receipts across the page boundary.
        if seen and page.get('more') and page['rows']:
            pages = record.setdefault('earlier_seen', {})
            pages[cls.earlier_anchor(page)] = seen
            while len(pages) > 50:
                del pages[next(iter(pages))]

    async def page(self, record, skip=0, limit=20):
        owner = self.computer_owner(record, launches(self.data_home / 'conversations'))
        item_button = str(skip).startswith('item-')
        if item_button:
            key, _, alternate = skip[5:].partition('-')
            stable, _, alternate = alternate.partition('-')
            fingerprint, _, turn = alternate.partition('-')

            def matches(item):
                message = self.message_key(item)
                if self.item_anchor(item) == key or digest(*message) == stable:
                    return True
                # Rollouts use event times. Only saved pages share a turn
                # time, and older buttons carry no time fingerprint.
                return (record['agent'] == 'codex' and message[1] == fingerprint
                        and ('position' in item or not turn or digest(item['at'])[:12] == turn))

        if owner or str(skip).startswith('file-'):
            if owner == 'uncertain':
                return dict(rows=[])
            async def native(before, floor=0):
                return await asyncio.to_thread(terminal_page, self.data_home, record['agent'], record['id'], before=before, floor=floor) or dict(rows=[])
            if not item_button:
                if str(skip).startswith('file-'):
                    before, _, floor = skip[5:].partition('-')
                    return await native(int(before), int(floor or 0))
                return await native(None)
            # An item button may predate the current terminal. Find its
            # boundary in the file instead of showing the latest page again.
            before = None
            for _ in range(0, 5000, 20):
                found = await native(before)
                for item in found['rows']:
                    if matches(item):
                        return await native(item['position'])
                if not found.get('more') or not found['rows']:
                    break
                before = found['rows'][0]['position']
            raise DriverError('The history changed. Use /history to reload it')
        if item_button:
            # An offset alone moves every time another message arrives.
            for offset in range(0, 5000, 50):
                found = await self.history('messages', agent=record['agent'], id=record['id'], limit=50, skip=offset)
                for index, item in enumerate(reversed(found['rows'])):
                    if matches(item):
                        skip = offset + index + 1
                        break
                else:
                    if found.get('more'):
                        continue
                    raise DriverError('The history changed. Use /history to reload it')
                break
            else:
                raise DriverError('The history changed. Use /history to reload it')
        return await self.history('messages', agent=record['agent'], id=record['id'], limit=limit, skip=int(skip))

    async def show_history(self, channel, skip, limit=20, opening=False):
        record = self.store.state['channels'][channel]
        if not self.computer_access(channel, record):
            raise DriverError('The conversation is no longer available here')
        found = await self.page(record, skip, limit)
        rows = found['rows']
        if not skip:
            title = (f'📂 **{text.escape(record.get("title") or "Untitled conversation")}**\n'
                     f'{text.escape(self.project_name(record["project"]))} · {AGENTS[record["agent"]]} ({record["account"]})\n'
                     + (f'The last {len(rows)} messages follow. Write below to continue.' if rows else 'No messages yet.'))
            header = dict(content=redact(title, self.secrets), components=self.earlier(found))
            if (opening and 'stamp' in found and self.computer_access(channel, record)
                    and self.computer_owner(record, launches(self.data_home / 'conversations'),
                                            found['stamp'][3] / 1e9) in ('active', 'possible')):
                await self.deliver_page(channel, record, found, header=header)
                return found
            await self.post(channel, **header, silent=True)
        await self.show_messages(channel, rows)
        if opening:
            record['checkpoint'] = [self.saved_key(record, item) for item in rows]
            self.store.save()
        return found

    async def show_messages(self, channel, rows):
        for box in self.boxes(rows):
            await self.post(channel, '', embeds=[box], silent=True)

    def boxes(self, rows):
        """Several short messages share one post, so that a revival stays quick."""
        batch, speaker = '', None
        for item in rows:
            when = f' · <t:{int(item["at"])}:f>' if item.get('at') else ''
            body = text.convert(redact(files.mention(item['text']), self.secrets))[0]
            if len(body) > 1200 or item.get('cut'):
                body = text.split(body, 1200)[0] + ' …'
            entry = ('🧑 **You**' if item['role'] == 'user' else '🤖 **Assistant**') + when + '\n' + body
            follows = item['role'] == speaker  # One name for everything that someone says in a row.
            if batch and len(batch) + len(entry) > 3500:
                yield copy_box(batch)
                batch = ''
            batch += ('\n\n' if batch else '') + (body if batch and follows else entry)
            speaker = item['role']
        if batch:
            yield copy_box(batch)

    async def catch_up(self, channel, since=None, title='💻 **Continued on your computer:**'):
        """Show what was added since Discord last showed this conversation."""
        async with self.catching.setdefault(channel, asyncio.Lock()):
            await self._catch_up(channel, since, title)

    async def _catch_up(self, channel, since, title):
        record = self.store.state['channels'].get(channel)
        if not record or not self.computer_access(channel, record):
            return
        saved, now = since is not None, time.time()
        if not saved:
            if self.computer_owner(record, launches(self.data_home / 'conversations')) in ('active', 'uncertain'):
                return
            # Persist the pending comparison when closing the status, even
            # if the subsequent history request fails and the bot restarts.
            since = record.setdefault('behind', record.get('shown', record.get('used', 0)))
            await self.drain_computer(channel, record)
            await self.computer_status(channel, record)

        found = await self.history('messages', agent=record['agent'], id=record['id'], limit=20, **(dict(size=200000) if saved else {}))
        if not saved and record['agent'] == 'codex' and 'checkpoint' in record:
            # Codex dates an entire turn by its start. Compare the full page
            # with receipts even when the turn predates the channel. Only
            # prior phone work has a separate boundary, recorded by the driver.
            # Live receipts alone cannot cover pre-upgrade history. Keep
            # the old time boundary until we checkpoint the full saved page.
            since = record.get('own', 0)
        rows = [item for item in found['rows'] if item['at'] >= since]
        ends = max([now, *[item['at'] for item in rows]])
        if saved:
            if self.used_elsewhere(record):  # Only the turn that began here is shown now. The rest follows.
                prompts = [index for index, item in enumerate(rows) if item['role'] == 'user']
                if len(prompts) > 1:
                    rows = rows[:prompts[1]]
                ends = max((item['at'] for item in rows), default=0)
            record['checkpoint'] = [self.saved_key(record, item) for item in rows if item['at'] == ends]
            # The reply to a prompt from here. Part of it may have been posted before the restart.
            before = '\n'.join(message.get('content') or '' for message in await self.rest.request(
                'GET', f'/channels/{channel}/messages', query=dict(limit=50)))
            rows = [item for item in rows if item['role'] != 'user' and text.convert(redact(files.split(item['text'])[0], self.secrets))[0][:300] not in before]
            if rows:
                await self.post(channel, title)
            for item in rows:
                await self.reply(channel, files.mention(item['text']), silent=True)
        else:
            seen = record.get('mirrored', []).copy()
            if record['agent'] == 'codex':
                # Match saved turns before consuming untimed live receipts.
                seen[:0] = record.get('checkpoint', [])
            missing = self.unseen(record, rows, seen, found.get('more'))
            # Deferred records can precede a page consisting entirely of
            # mirrored messages. Keep saved history reachable in that case.
            more = found.get('more') and rows and len(rows) == len(found['rows'])
            if missing or more and record.get('mirrored'):
                if more:
                    self.remember_earlier(record, found, seen)
                summary = f' (the last {len(rows)} messages)' if more else ''
                heading = title + summary if missing else '📜 **Check saved history for earlier messages**'
                record['copies'] = [dict(content=heading, components=self.earlier(found) if more else [])]
                record['copies'].extend(dict(embeds=[box]) for box in self.boxes(missing))
                record.setdefault('mirrored', []).extend(self.saved_key(record, item) for item in missing)
                await self.drain_computer(channel, record)
            for name in ('behind', 'mirrored', 'tail', 'left'):
                record.pop(name, None)
            baseline = found['rows'] if record['agent'] == 'codex' and 'checkpoint' not in record else rows
            record['checkpoint'] = [self.saved_key(record, item) for item in baseline]
            record['used'] = max([record.get('used', 0), *[item['at'] for item in rows]])
        if not saved or 'behind' not in record:
            record['shown'] = max(record.get('shown', 0), ends)
        self.store.save()

    # Titles

    def renamed(self, channel, name):
        """Tell a rename by the owner from the echo of the bot's own updates."""
        record = self.store.state['channels'].get(channel)
        if not record or not self.allowed(record['project']):
            return
        own = self.sent_names.get(channel) or []
        if name in own:
            del own[:own.index(name) + 1]
            record['seen'] = name
            self.store.save()
            return
        if name == record.get('seen'):  # Something else changed, such as the topic.
            return
        record['seen'] = record['name'] = name
        if name != text.slug(record.get('title') or ''):
            record.update(title=text.title_from(name), untitled=True)
            self.store.audit('rename', self.owner, channel=channel)
            self.spawn(self.sync_title(channel))
        self.store.save()

    async def sync_title(self, channel):
        """Give the conversation in CX the title that was chosen in Discord."""
        record = self.store.state['channels'].get(channel)
        if not record or not record.get('title') or not record.get('id'):
            return
        title = record['title']
        try:
            await self.history('rename', agent=record['agent'], id=record['id'], value=title)
        except DriverError as error:
            # A conversation without a first message is not saved yet.
            if 'no longer exists' not in str(error):
                await self.post(channel, '⚠️ The title could not be changed in CX: ' + text.escape(str(error)))
            return
        if record.get('title') == title:
            record['untitled'] = False
            self.store.save()
        await self.label(channel)
        self.menu_changed()

    async def label(self, channel):
        """Update name and topic. Discord allows few renames, so only the last one counts."""
        if channel in self.renames:
            self.renames[channel] = True
            return
        self.renames[channel] = True
        try:
            while self.renames.get(channel):
                self.renames[channel] = False
                record = self.store.state['channels'].get(channel)
                if not record:
                    return
                name = text.slug(record['title']) if record.get('title') else record['name']
                topic = self.topic(record)
                record['name'] = name
                self.store.save()
                # Without a new name, leave it out. The owner may be changing it right now.
                changed = name != record.get('seen')
                if changed:
                    sent = self.sent_names.setdefault(channel, [])
                    if not sent or sent[-1] != name:
                        sent.append(name)
                try:
                    await self.rest.request('PATCH', f'/channels/{channel}', dict(topic=topic, **(dict(name=name) if changed else {})), max_wait=1)
                    if not self.renames[channel] and record.pop('relabel', None):
                        self.store.save()
                except (RateLimited, ConnectionError, Uncertain) as error:
                    await asyncio.sleep(error.retry_after + 1 if isinstance(error, RateLimited) else 15)
                    self.renames[channel] = True
                except DiscordError as error:
                    if error.status == 403 or error.status >= 500:
                        self.renames[channel] = True
                        await asyncio.sleep(5)
                    elif error.status != 404:
                        raise
        finally:
            self.renames.pop(channel, None)

    # Menu

    def menu_title(self, item):
        return (item['workflow'] + ' · ' if item.get('workflow') else '') + item['name']

    def shown(self, item, workflows=False):
        """A project can be removed at any time, also between two refreshes."""
        if item.get('workflow') and not (workflows or self.store.state.get('show_workflows')):
            return False
        return self.allowed(item['path']) if item.get('path') else bool(self.config.get('unknown'))

    def visible(self, workflows=False):
        words = self.view['query'].lower().split()
        rows = []
        for item in self.rows:
            if bool(item.get('archived')) != self.view['archived'] or not self.shown(item, workflows):
                continue
            haystack = (self.menu_title(item) + ' ' + self.project_name(item.get('path') or '') + ' ' + item['agent']).lower()
            if all(word in haystack for word in words):
                rows.append(item)
        return rows

    def channel_of(self, item):
        return next((channel for channel, record in self.store.state['channels'].items()
                     if record['agent'] == item['agent'] and record.get('id') == item['id']), None)

    def state_of(self, item):
        channel = self.channel_of(item)
        if channel:
            talk = self.talks.get(channel)
            return talk.state() if talk else 'open'
        return 'archived' if item.get('archived') else 'closed'

    def hidden_notes(self):
        # Never include paths or conversation names in the shared summary.
        notes = []
        hidden = len(self.visible(True)) - len(self.visible())
        if hidden:
            notes.append(f'{hidden} workflow conversation{"s" if hidden != 1 else ""} hidden — tap Show workflows')
        for key, message in (
            ('unadded', 'hidden in unadded projects — run cx discord add PROJECT'),
            ('unknown', 'hidden with unknown project — open once from Sessions'),
            ('unmatched', 'hidden for unverified workflow projects — check Sessions'),
            ('conflict', 'hidden by workflow project conflicts — check Sessions'),
            ('internal', 'hidden as internal — use F2 in Sessions'),
        ):
            if count := self.reasons.get(key):
                notes.append(f'{count} {message}')
        return notes

    def menu(self):
        rows = self.visible()
        pages = max(1, -(-len(rows) // PAGE))
        page = self.view['page'] = min(self.view['page'], pages - 1)
        shown = rows[page * PAGE:(page + 1) * PAGE]
        lines = []
        for item in shown:
            channel = self.channel_of(item)
            title = f'<#{channel}>' if channel else '**' + text.escape(text.plain(item['name'], 70)) + '**'
            if item.get('workflow'):
                title = text.escape(item['workflow']) + ' · ' + title
            place = text.escape(self.project_name(item.get('path') or '') or 'unknown project')
            lines.append(f'{MARK[self.state_of(item)]} {title}\n-# {place} · {AGENTS[item["agent"]]} · <t:{int(item["updated"])}:R>')
        fresh = [f'{MARK[self.talks[channel].state()] if channel in self.talks else MARK["open"]} <#{channel}>\n-# {text.escape(self.project_name(record["project"]))} · '
                 f'{AGENTS[record["agent"]]} · new' for channel, record in self.store.state['channels'].items()
                 if (not record.get('id') or record.get('new')) and self.allowed(record['project'])
                 and (record['agent'], record.get('id')) not in self.membership
                 and not any(self.channel_of(item) == channel for item in self.rows)]
        if not self.view['archived'] and not self.view['query'] and not page:
            lines = fresh[:5] + lines
        notes = []
        if self.view['query']:
            notes.append(f'Search: {text.plain(self.view["query"], 60)}')
        if pages > 1:
            notes.append(f'{len(rows)} conversations')
        show = self.store.state.get('show_workflows', False)
        notes.extend(self.hidden_notes())
        with contextlib.suppress(OSError, UnicodeError):
            if self.outdated():
                notes.append('🔄 CX was updated. The bot starts again by itself as soon as no conversation works')
        embed = dict(title='📦 Archived Conversations' if self.view['archived'] else '💬 Your Conversations', color=GREY if self.view['archived'] else BLUE,
                     description='\n\n'.join(lines)[:4000] or ('Nothing found.' if self.view['query'] else 'Nothing here yet. Tap **New** to start.'))
        if notes:
            embed['footer'] = dict(text=' · '.join(notes))
        components = []
        if shown:
            choices = [option(self.menu_title(item), f'{item["agent"]}:{item["id"]}', self.project_name(item.get('path') or '') or 'Choose the project next', MARK[self.state_of(item)])
                       for item in shown]
            if not self.view['archived']:
                components.append(select('menu:open', 'Open a conversation', choices))
            components.append(select('menu:manage', 'Rename, archive or delete' if not self.view['archived'] else 'Restore or delete', choices))
        components.append(row(button('New', 'menu:new', 3, '➕'), button('Search', 'menu:search', 2, '🔍'),
                              button('Active' if self.view['archived'] else 'Archived', 'menu:archived', 2, '💬' if self.view['archived'] else '📦'),
                              button('Hide workflows' if show else 'Show workflows', 'menu:workflows', 2, '🤖'),
                              button('Refresh', 'menu:refresh', 2, '🔄')))
        if pages > 1:
            components.append(row(button('Previous', 'menu:previous', 2, '◀', page == 0), button(f'Page {page + 1} of {pages}', 'menu:page', 2, None, True),
                                  button('Next', 'menu:next', 2, '▶', page >= pages - 1)))
        return dict(content='', embeds=[embed], components=components)

    async def draw_menu(self):
        state, value = self.store.state, self.menu()
        if self.menu_buried and state.get('menu') and state.get('menu_message'):
            with contextlib.suppress(DiscordError):
                await self.rest.request('DELETE', f'/channels/{state["menu"]}/messages/{state["menu_message"]}')
            state['menu_message'] = None
        self.menu_buried = False
        if not state.get('menu') or value == self.menu_shown and state.get('menu_message'):
            return
        if state.get('menu_message') and await self.edit(state['menu'], state['menu_message'], **value) is None:
            state['menu_message'] = None
        if not state.get('menu_message'):
            posted = await self.post(state['menu'], '', embeds=value['embeds'], components=value['components'], silent=True)
            state['menu_message'] = posted['id']
            self.store.save()
        self.menu_shown = value

    async def menu_loop(self):
        await self.ready.wait()
        while True:
            with contextlib.suppress(asyncio.TimeoutError):
                async with asyncio.timeout(30):  # Also detect upgrades while idle.
                    await self.menu_due.wait()
            self.menu_due.clear()
            try:
                await self.draw_menu()
            except (DiscordError, RateLimited, ConnectionError, Uncertain) as error:
                self.log(f'menu not updated: {error}')
                self.menu_changed()
            await asyncio.sleep(2)

    # Interactions

    async def interaction(self, act):
        if str(act.data.get('guild_id')) != self.guild or act.user != self.owner:
            self.store.audit('refused', act.user or 'unknown', channel=act.channel)
            if act.data.get('type') != 4:
                await act.reply('This bot only works for its owner.')
            return
        try:
            record = self.store.state['channels'].get(act.channel)
            if record and not self.allowed(record['project']):
                raise DriverError('This project is no longer allowed in Discord')
            kind = act.data.get('type')
            if kind == 4:
                await self.suggest(act)
            elif kind == 2:
                self.store.audit('command', act.user, name=act.payload.get('name'), channel=act.channel)
                await self.command(act, act.payload.get('name'))
            elif kind in (3, 5):
                name, _, value = act.payload.get('custom_id', '').partition(':')
                self.store.audit('button' if kind == 3 else 'form', act.user, name=name, channel=act.channel)
                await getattr(self, 'on_' + name, self.unknown)(act, value)
        except (DriverError, DiscordError, Busy, RateLimited, Uncertain, ConnectionError, ValueError, OSError, cx_update.Problem) as error:
            await act.reply('⚠️ ' + text.escape(text.plain(redact(str(error), self.secrets), 600)))

    async def unknown(self, act, _value):
        await act.reply('This button is from an older version. Use the menu.')

    async def find(self, value, *, deletion=False):
        agent, _, identity = value.partition(':')
        found = next((item for item in self.rows if item['agent'] == agent and item['id'] == identity and self.shown(item)), None)
        if not found:
            raise DriverError('This conversation is no longer in the list. Refresh the menu')
        workflow = self.membership.get((agent, identity))
        # Deletion alone has a host preflight for stale claims on ended workflows.
        for attempt in range(9):
            if workflow and workflow['active']:
                break
            environment = self.environment.get('CX_ENV_HOME') or Path(self.environment.get('HOME') or Path.home())/'.local/share/cx/environments'
            claim = False if deletion and workflow else await asyncio.to_thread(native_claim, self.data_home, agent, identity, environment)
            if claim is False:
                return found
            if claim:
                break
            if attempt == 8:
                raise DriverError(await asyncio.to_thread(start_message, self.data_home, agent, identity, environment))
            await asyncio.sleep(0.25)
            workflow = self.membership.get((agent, identity))
        raise DriverError(f'This conversation belongs to a workflow. See {BOARD} for progress')

    async def suggest(self, act):
        query = str(act.options().get('conversation') or '').lower().split()
        found = [item for item in self.rows if self.shown(item) and all(word in (self.menu_title(item) + ' ' + self.project_name(item.get('path') or '')).lower() for word in query)]
        await act.respond(8, dict(choices=[dict(name=text.plain(('📦 ' if item.get('archived') else '') + self.menu_title(item) + ' · ' + (self.project_name(item.get('path') or '') or 'unknown'), 100),
                                                value=f'{item["agent"]}:{item["id"]}') for item in found[:25]]))

    async def command(self, act, name):
        record = self.store.state['channels'].get(act.channel)
        if name == 'new':
            await self.on_menu(act, 'new')
        elif name == 'open':
            await self.open_item(act, str(act.options().get('conversation')))
        elif name == 'refresh':
            await act.defer()
            await self.refresh()
            await act.reply('✅ The menu is up to date.')
        elif name == 'status':
            await act.defer()
            await asyncio.gather(*(talk.driver.activity() for talk in self.talks.values() if talk.driver))
            await act.reply(self.summary())
        elif name == 'update':
            await act.defer()
            await act.reply(*await self.offer_update())
        elif record is None:
            await act.reply('Use this command in the channel of a conversation.')
        elif name == 'model':
            await self.on_model(act, '')
        elif name == 'rename':
            await self.on_rename(act, act.channel, str(act.options()['title']))
        elif name == 'stop':
            await self.on_stop(act, act.channel)
        elif name == 'pin':
            record['pinned'] = not record.get('pinned')
            self.store.save()
            await act.reply('📌 This channel stays until you unpin it.' if record['pinned'] else 'This channel is removed again after a week without use.')
        elif name == 'close':
            await self.on_remove(act, act.channel)
        elif name == 'archive':
            await self.on_archive(act, act.channel)
        elif name == 'history':
            await act.defer()
            found = await self.show_history(act.channel, 0)
            await act.reply('✅ Done.' if found['rows'] else 'There are no messages yet.')
        elif name == 'workflow':
            await self.start_workflow(act, record, int(act.options()['issue']))
        elif name == 'timer':
            given = act.options()
            if given.get('when') or given.get('text'):
                await self.add_timer(act, record, given.get('when') or '', given.get('text') or '', given.get('notify') == 'news')
            else:
                await act.reply(*self.timer_list(record))

    # Timers

    def timers(self, record):
        return self.store.state['timers'].get(f'{record.get("agent")}:{record.get("id")}', [])

    def next_run(self, record):
        return min((timer['next'] for timer in self.timers(record) if not timer.get('paused')), default=None)

    async def add_timer(self, act, record, when, words, quiet):
        words = words.strip()
        if not record.get('id'):
            raise DriverError('Send a first message in this conversation. Then you can add a timer.')
        if not words:
            raise DriverError('Add the text that the assistant should get each time.')
        if sessions.terminal.command(words):
            raise DriverError('A timer sends plain text. It cannot run commands of the assistant.')
        timer = dict(clock.parse(when), id=secrets.token_hex(4), text=words, quiet=quiet, failures=0)
        timer['next'] = clock.following(timer, time.time())
        timers = self.store.state['timers'].setdefault(f'{record["agent"]}:{record["id"]}', [])
        if len(timers) >= clock.MOST:
            raise DriverError(f'A conversation can have {clock.MOST} timers. Delete one first.')
        timers.append(timer)
        self.store.save()
        self.store.audit('timer', act.user, channel=act.channel, when=clock.describe(timer), characters=len(words))
        await act.reply(f'⏰ **{clock.title(timer)}**, next <t:{int(timer["next"])}:f>\n> {text.escape(text.plain(redact(words, self.secrets), 300))}\n'
                        + ('Discord notifies you only if there is something new.' if quiet else 'Discord notifies you after every run.')
                        + ' Each run is a message to this conversation and uses the limits of your account.',
                        [row(button('All timers', 'timer:list'))])

    def timer_line(self, timer):
        state = '⏸️ paused' if timer.get('paused') else f'next <t:{int(timer["next"])}:R>'
        return (f'**{clock.title(timer)}** · {state}' + (' · only news' if timer.get('quiet') else '')
                + f'\n> {text.escape(text.plain(redact(timer["text"], self.secrets), 120))}')

    def timer_list(self, record):
        timers = self.timers(record)
        controls = [row(button('New timer', 'timer:new', 1))]
        if not timers:
            return '⏰ This conversation has no timers. A timer sends your text at regular times, as if you wrote it here.', controls
        controls.insert(0, select('timer:show', 'Change a timer', [
            option(clock.title(timer), timer['id'], redact(timer['text'], self.secrets), '⏸️' if timer.get('paused') else '⏰') for timer in timers]))
        return '\n'.join(map(self.timer_line, timers))[:1900], controls

    async def on_timer(self, act, value):
        record = self.store.state['channels'].get(act.channel)
        if not record:
            raise DriverError('Open the conversation again.')
        action, _, identity = value.partition(':')
        if action == 'new':
            await act.respond(9, modal('timerform', 'New timer', [
                ('when', 'When, for example 30m or weekdays 8:30', False, True, 60, '', 'every hour'),
                ('text', 'What should the assistant do each time?', True, True, 1500, '', 'Check whether the job is done and tell me the result.'),
                ('news', 'Notify only if there is something new?', False, False, 5, '', 'yes or no')])['data'])
            return
        if action == 'show':
            identity = act.values()[0]
        timers = self.timers(record)
        timer = next((item for item in timers if item['id'] == identity), None)
        if action != 'list' and not timer:
            raise DriverError('This timer no longer exists.')
        if action == 'delete':
            timers.remove(timer)
        elif action == 'pause':
            timer['paused'] = True
        elif action == 'resume':
            timer.pop('paused', None)
            timer['failures'] = 0
            timer['next'] = clock.following(dict(timer, next=time.time()), time.time())
        if action in ('delete', 'pause', 'resume'):
            self.store.save()
            self.store.audit('timer-' + action, act.user, channel=act.channel)
        if action in ('list', 'delete'):
            await act.update(*self.timer_list(record))
            return
        words = self.timer_line(timer)
        if timer.get('last'):
            words += f'\nLast run <t:{int(timer["last"])}:R>'
        if timer.get('skipped'):
            words += f'\nLeft out <t:{int(timer["skipped"][1])}:R>: {timer["skipped"][0]}'
        await act.update(words, [row(button('Resume', 'timer:resume:' + identity, 3) if timer.get('paused') else button('Pause', 'timer:pause:' + identity),
                                     button('Delete', 'timer:delete:' + identity, 4), button('All timers', 'timer:list'))])

    async def on_timerform(self, act, _value):
        record = self.store.state['channels'].get(act.channel)
        if not record:
            raise DriverError('Open the conversation again.')
        await self.add_timer(act, record, act.field('when'), act.field('text'), act.field('news').strip().lower() in ('y', 'yes', 'true'))

    async def timer_loop(self):
        await self.ready.wait()
        await self.recovered.wait()
        while True:
            await asyncio.sleep(TIMER_LOOK)
            for key, timers in list(self.store.state['timers'].items()):
                for timer in list(timers):
                    try:
                        if not timer.get('paused') and clock.due(timer, time.time()):
                            await self.run_timer(key, timer)
                    except Fatal as error:
                        self.fail(error)
                    except Exception as error:  # One bad timer must not end the bot.
                        self.log(f'a timer did not run: {type(error).__name__}')
                        timer['next'] = clock.following(timer, time.time())

    async def run_timer(self, key, timer):
        """Send the text of a due timer like a message of the owner. It never queues up and never ends a terminal."""
        if not self.gateway or not self.gateway.connected:
            return  # It runs once Discord is back.
        agent, _, identity = key.partition(':')
        channel, now = self.channel_of(dict(agent=agent, id=identity)), time.time()
        try:
            reason = await self.timer_obstacle(channel)
        except Busy as busy:
            if not self.decision(busy):
                raise
            timer['next'] = clock.following(timer, now)
            await self.timer_result([dict(timer=timer['id'])], 'stopped')
            return
        except (DriverError, OSError) as error:
            timer.update(next=clock.following(timer, now), skipped=[text.plain(redact(str(error), self.secrets), 200) or 'the assistant could not start', now])
            await self.timer_result([dict(timer=timer['id'])], 'failed')
            return
        if reason:
            if reason != 'the channel is closed' and 'at' in timer and now - timer['next'] < clock.WAIT:
                return  # A run at a fixed time waits a while. The next one is far away.
            timer.update(next=clock.following(timer, now), skipped=[reason, now])
            self.store.save()
            return
        if timer not in self.store.state['timers'].get(key, []) or timer.get('paused'):
            return  # Changed while the assistant started
        timer.update(next=clock.following(timer, now), last=now)
        timer.pop('skipped', None)
        self.store.save()
        self.store.audit('timer-run', self.owner, channel=channel)
        # The number of a Discord message contains its time.
        number = (int(now * 1000) - DISCORD_EPOCH << 22) + secrets.randbelow(1 << 22)
        self.talks[channel].accept(str(number), timer['text'], echo=True, timer=timer['id'], quiet=bool(timer.get('quiet')))

    async def timer_obstacle(self, channel):
        """Why a timer cannot run now. This can join an open session or start the assistant."""
        record, talk = self.store.state['channels'].get(channel), self.talks.get(channel)
        if not record or not talk or not self.allowed(record['project']):
            return 'the channel is closed'

        if talk._occupied() or talk.opening.locked():
            return 'the assistant was busy'
        if not talk.driver or talk.joined:
            if not await sessions.locate(self, channel, record) and any(await self.terminals(record)):
                return 'open on the computer'
        talk.timed = True
        try:
            await talk.ensure()
        except Busy as busy:
            if self.decision(busy):
                raise
            return 'open on the computer'
        finally:
            talk.timed = False
        if talk._occupied():
            return 'the assistant was busy'

    @staticmethod
    def decision(busy):
        """Whether only the owner can say how the conversation goes on, although no terminal is open."""
        return any(busy.record.get(name) for name in ('missing', 'closed', 'ambiguous'))

    def timer_skipped(self, entry, reason):
        if str(entry.get('timer')).startswith('call:'):  # It rings again as soon as the assistant is free.
            _, identity, name, number = entry['timer'].split(':')
            with contextlib.suppress(OSError, ValueError, KeyError, cx_calls.Problem):
                cx_calls.Calls(self.data_home).rung(identity, name, skipped=int(number))
            return
        if str(entry.get('timer')).startswith('decision:'):  # The supervisor asks again.
            found = self.store.state.get('decisions', {}).get(entry['timer'].removeprefix('decision:'))
            if found:
                found.update(state='waiting', error=reason)
                self.store.save()
            return
        for timers in self.store.state['timers'].values():
            for timer in timers:
                if timer['id'] == entry['timer']:
                    timer['skipped'] = [reason, time.time()]
        self.store.save()

    async def timer_result(self, entries, status):
        for entry in entries:
            if entry.get('counted'):  # A failed delivery can also end a turn.
                continue
            entry['counted'] = True
            if str(entry.get('timer')).startswith('call:'):
                continue
            if str(entry.get('timer')).startswith('decision:'):
                self.decided(entry['timer'].removeprefix('decision:'), status)
                continue
            for key, timers in list(self.store.state['timers'].items()):
                for timer in list(timers):
                    if timer['id'] != entry.get('timer'):
                        continue
                    timer['failures'] = timer.get('failures', 0) + 1 if status == 'failed' else 0
                    if (status == 'stopped' or timer['failures'] >= clock.FAILURES) and not timer.get('paused'):
                        timer['paused'] = True
                        agent, _, identity = key.partition(':')
                        channel = self.channel_of(dict(agent=agent, id=identity))
                        if status == 'stopped':
                            words = (f'⏸️ **Timer paused:** {clock.describe(timer)}. The terminal of this conversation was closed, and with it its connection or '
                                     'options. Write a message here and choose how to go on. Then use `/timer` to resume it.')
                        else:
                            reason = f'\n> {text.escape(timer["skipped"][0])}' if timer.get('skipped') else ''
                            words = (f'⏸️ **Timer paused** after {clock.FAILURES} failed runs in a row: {clock.describe(timer)}. '
                                     'Use `/timer` to resume it.' + reason)
                        if channel:
                            await self.post(channel, words, forever=True)
                    self.store.save()

    async def on_model(self, act, value):
        talk = self.talks.get(act.channel)
        if not talk or not talk.record.get('id'):
            raise DriverError('Use /model in an existing conversation.')
        if value:
            await act.acknowledge()
            act.deferred = True  # PATCH the original private card after the assistant answers.
        else:
            await act.defer()
        async with talk.switching:
            record = talk.record
            if talk.returning or not self.computer_access(act.channel, record):
                raise DriverError('Model settings are unavailable for this conversation.')
            try:
                await talk.ensure()
            except Busy:
                raise DriverError('CX cannot safely change settings in this terminal, so use /model on the computer.') from None
            async with talk.opening:
                driver = talk.driver
                if not driver or driver.closing:
                    raise DriverError('The conversation closed. Reopen /model.')
                if talk.joined:
                    await driver.verify()
                try:
                    # Each look into an open Claude Code session leaves lines in the terminal.
                    settings = value and driver.known_settings or await driver.model_settings()
                    page = 0
                    confirmed = False
                    if value:
                        action, _, stamp = value.partition(':')
                        if stamp != talk.model_stamp(settings):
                            raise DriverError('Settings changed. Reopen /model for the latest choices.')
                        choices, model, effort = settings
                        if action.isdecimal():
                            page = int(action)
                        else:
                            selected = act.values()
                            if len(selected) != 1 or not selected[0].isdecimal():
                                raise DriverError('Select one of the available options.')
                            index = int(selected[0])
                            if action == 'choose':
                                model = list(choices)[index]
                                effort = None
                            elif action == 'effort':
                                effort = choices[model]['levels'][index]
                            else:
                                raise DriverError('Unknown setting. Reopen /model.')
                            settings = await driver.change_model(choices, model, effort)
                            talk.save_model(settings)
                            confirmed = True
                    driver.last_used = time.monotonic()
                    await talk.model_card(act, settings, page, confirmed)
                except (IndexError, KeyError, TypeError, AttributeError):
                    raise DriverError('The assistant did not provide a matching choice. Reopen /model.') from None
                except TimeoutError:
                    raise DriverError('No confirmation from the assistant. Check /model before trying again.') from None

    def summary(self):
        lines = [f'{MARK[talk.state()]} <#{channel}>' + (f' · started <t:{int(talk.started)}:R>' if talk.started else '')
                 for channel, talk in self.talks.items() if talk.busy]
        for channel, talk in self.talks.items():
            driver = talk.driver
            if driver:
                work = driver.work()
                if work:
                    names = ', '.join(text.escape(text.plain(redact(name or 'unnamed', self.secrets), 60)) for name, _ in work[:3])
                    lines.append(f'🔄 <#{channel}> · {len(work)} background task' + ('s' if len(work) != 1 else '') + ': ' + names + (' …' if len(work) > 3 else ''))
                if driver.workflows_unknown:
                    lines.append(f'⚠️ <#{channel}> · Could not check local workflows. CX will retry.')
                for task in driver.workflows:
                    lines.append(f'🤖 <#{channel}> · local workflow ' + text.escape(redact(task, self.secrets)))
        lines += [f'⏰ <#{channel}> · next timer <t:{int(due)}:R>' for channel, record in self.store.state['channels'].items() if (due := self.next_run(record))]
        lines += [f'🤖 {text.escape(text.plain(item["task"], 80))} · {workflow_words(item)}' for item in self.workflows if item.get('running')]
        lines, usage = lines or ['Nothing is running.'], []
        for (agent, account), (limits, when) in sorted(self.limits.items()):
            if limits and time.time() - when < 86400:
                usage.append(text.usage(None, limits).replace('📊 ', f'📊 {AGENTS[agent]}, account {text.escape(account)}: ') + f' · <t:{int(when)}:R>')
        usage = '\n'.join(usage)[:900]
        return '\n'.join(lines)[:1900 - len(usage)] + ('\n' + usage if usage else '')

    workflows = ()
    show_presence = None

    async def on_menu(self, act, action):
        if action == 'open':
            await self.open_item(act, act.values()[0])
        elif action == 'manage':
            item = await self.find(act.values()[0], deletion=True)
            value = f'{item["agent"]}:{item["id"]}'
            archived = item.get('archived')
            await act.reply(f'**{text.escape(self.menu_title(item))}**\n{text.escape(self.project_name(item.get("path") or "") or "unknown project")} · {AGENTS[item["agent"]]} · <t:{int(item["updated"])}:R>', [row(
                *([] if archived else [button('Rename', 'title:' + value, 2, '✏️')]),
                button('Restore' if archived else 'Archive', ('restore:' if archived else 'shelve:') + value, 2, '📦'),
                button('Delete', 'delete:' + value, 4, '🗑️'))])
        elif action == 'new':
            choices = [(project, agent, account) for project in self.projects() for agent, account in self.accounts
                       if project.get('agent') in (None, agent) and project.get('account') in (None, account)]
            if not choices:
                await act.reply('Add a project on your computer first:\n```bash\ncx discord add ~/my-project\n```' if self.accounts else
                                'Sign in on your computer first:\n```bash\ncx --login\n```')
            elif len(choices) == 1:
                await act.respond(9, self.new_form(0)['data'])
            else:
                await act.reply('Where should it run?', [select('create', 'Project and assistant', [
                    option(f'{project["name"]} · {AGENTS[agent]}' + (f' ({account})' if sum(a == agent for a, _ in self.accounts) > 1 else ''), str(index), project['path'])
                    for index, (project, agent, account) in enumerate(choices[:25])])])
        elif action == 'search':
            await act.respond(9, modal('search', 'Search conversations', [('query', 'Title, project or assistant. Empty shows all', False, False, 100, self.view['query'], '')])['data'])
        elif action == 'refresh':
            await act.acknowledge()
            await self.load_accounts()
            await self.refresh()
        else:
            step = dict(previous=-1, next=1).get(action)
            if step:
                self.view['page'] = max(0, self.view['page'] + step)
            elif action == 'workflows':
                self.store.state['show_workflows'] = not self.store.state.get('show_workflows')
                self.store.save()
                self.view.update(page=0)
            elif action == 'archived':
                self.view.update(archived=not self.view['archived'], page=0)
            await act.acknowledge()
            self.menu_changed()

    def new_form(self, index):
        return modal(f'start:{index}', 'New conversation', [
            ('prompt', 'Your first message', True, True, 4000, '', 'What should the assistant do?'),
            ('title', 'Title (optional)', False, False, 100, '', '')])

    async def on_create(self, act, _value):
        await act.respond(9, self.new_form(int(act.values()[0]))['data'])

    async def on_start(self, act, value):
        choices = [(project, agent, account) for project in self.projects() for agent, account in self.accounts
                   if project.get('agent') in (None, agent) and project.get('account') in (None, account)]
        project, agent, account = choices[int(value)]
        prompt, title = act.field('prompt'), act.field('title')
        await act.defer()
        channel, _ = await self.open_channel(agent, project['path'], account, title=title)
        self.talks[channel].accept(act.id, prompt, echo=True)  # Before anything that is typed in the new channel.
        await act.reply(f'➡️ <#{channel}>')

    async def on_search(self, act, _value):
        self.view.update(query=act.field('query'), page=0)
        await act.acknowledge()
        self.menu_changed()

    async def open_item(self, act, value):
        item = await self.find(value)
        existing = self.channel_of(item)
        if existing:
            await act.reply(f'➡️ <#{existing}>')
            return
        if not item.get('path'):
            await act.reply('CX does not know the project of this conversation yet. Which one is it?', [select('place:' + value, 'Project', [
                option(project['name'], str(index), project['path']) for index, project in enumerate(self.projects()[:25])])])
            return
        await act.defer()
        await self.bring_back(act, item, item['path'])

    async def on_place(self, act, value):
        await act.defer()
        item = await self.find(value)
        if item.get('path'):
            raise DriverError('The project is already known. Refresh the menu')
        await self.bring_back(act, item, self.projects()[int(act.values()[0])]['path'])

    async def bring_back(self, act, item, project):
        account = item.get('account')
        if (item['agent'], account) not in self.accounts:
            account = next((name for agent, name in self.accounts if agent == item['agent']), None)
        if not account:
            raise DriverError(f'No {AGENTS[item["agent"]]} account is set up on this computer')
        if item.get('archived'):
            await self.history('restore', agent=item['agent'], id=item['id'])
            item['archived'] = self.current(item)['archived'] = False
        await act.reply(f'➡️ <#{await self.revive(item, project, account)}>')

    def current(self, item):
        """The same conversation in the newest list. A refresh can replace the list while a change waits for it."""
        return next((row for row in self.rows if row['agent'] == item['agent'] and row['id'] == item['id']), item)

    async def on_title(self, act, value):
        item = await self.find(value)
        await act.respond(9, modal('retitle:' + value, 'Rename', [('title', 'Title', False, True, 200, item['name'] if item['titled'] else '', '')])['data'])

    async def on_retitle(self, act, value):
        item, title = await self.find(value), act.field('title')
        channel = self.channel_of(item)
        if channel:
            await self.on_rename(act, channel, title)
            return
        await act.defer()
        await self.history('rename', agent=item['agent'], id=item['id'], value=title)
        self.current(item).update(name=title, titled=True)
        self.menu_changed()
        await act.reply('✅ Renamed.')

    async def on_rename(self, act, channel, title=None):
        record = self.store.state['channels'][channel]
        if not title.strip() or not title.isprintable():
            raise DriverError('Use a title of 1 to 200 characters')
        record.update(title=title.strip(), untitled=True)
        self.store.save()
        await act.defer()
        await self.sync_title(channel)
        for item in self.rows:
            if item['agent'] == record['agent'] and item['id'] == record.get('id'):
                item.update(name=record['title'], titled=True)
        self.menu_changed()
        await act.reply('✅ Renamed.' if not record.get('untitled') else '✅ The title is saved after the first reply.')

    async def on_shelve(self, act, value):
        item = await self.find(value)
        channel = self.channel_of(item)
        if channel:
            await self.on_archive(act, channel)
            return
        await act.defer()
        await self.history('archive', agent=item['agent'], id=item['id'])
        self.current(item)['archived'] = True
        self.menu_changed()
        await act.reply('📦 Archived. You find it under **Archived** in the menu.')

    async def on_restore(self, act, value):
        item = await self.find(value)
        await act.defer()
        await self.history('restore', agent=item['agent'], id=item['id'])
        self.current(item)['archived'] = False
        self.menu_changed()
        await act.reply('✅ Restored.')

    async def on_archive(self, act, channel):
        record, talk = self.store.state['channels'][channel], self.talks.get(channel)
        if self.occupied(channel):
            raise DriverError('The assistant is still working. Stop it first')
        await act.defer()
        if talk:
            await talk.close(only_idle=True)
        if record.get('id'):
            await self.history('archive', agent=record['agent'], id=record['id'])
        await act.reply('📦 Archived. You find it under **Archived** in the menu.')
        if not record.get('id'):
            await self.remove_channel(channel)
        await self.refresh()

    def change_stamp(self):
        """Only stat change markers and inspect the small private receipt directory."""
        markers = []
        for agent in AGENTS:
            try:
                info = (self.data_home / 'history' / agent / '.cx-session-change').lstat()
                markers.append((info.st_ino, info.st_ctime_ns))
            except FileNotFoundError:
                markers.append(None)
        return tuple(markers), frozenset(self.store.root.glob('deleted-*'))

    def occupied(self, channel):
        # REST may still work while owner messages await gateway replay or a
        # new session's history read. Keep the channel until both are safe.
        if not self.gateway or not self.gateway.connected or not self.caught_up:
            return True
        record = self.store.state['channels'].get(channel)
        if not record or record.get('pending') or record.get('copies') or record.get('recover'):
            return True
        talk = self.talks.get(channel)
        return (talk and (talk.busy or talk.finishing or talk.held or talk.switching.locked() or talk.refusal())
                or channel in self.catching and self.catching[channel].locked()
                or any(card['channel'] == channel and not card.get('closed') for card in self.cards.values()))

    async def removed_items(self, targets=None, keys=(), stamp=None):
        """Use only unfiltered, fresh history or explicit deletion receipts."""
        async with self.cleanup_lock:
            if stamp and stamp != self.history_stamp:
                return
            if targets is not None:
                self.deferred.clear()
            targets = dict(targets or {})
            receipts = {}
            failed = False
            files = stamp[1] if stamp else self.store.root.glob('deleted-*')
            for file in files:
                kind, _, identity = file.name.removeprefix('deleted-').partition('-')
                try:
                    if not UUID.fullmatch(identity) or not private(file):
                        continue
                    if kind == 'workflow':
                        cards = self.store.state['workflows']
                        card = cards.get(identity)
                        if card and card.get('message'):
                            await self.delete_receipt_target(f"/channels/{card['channel']}/messages/{card['message']}")
                        cards.pop(identity, None)
                        self.store.save()
                    elif kind in AGENTS:
                        if (kind, identity) in keys:
                            continue
                        if self.store.state['timers'].pop(f'{kind}:{identity}', None):
                            self.store.save()
                        channel = self.channel_of(dict(agent=kind, id=identity))
                        if channel:
                            targets[channel] = 'deleted'
                            receipts[channel] = file
                            continue
                    file.unlink(missing_ok=True)
                except (DiscordError, RateLimited, Uncertain, OSError):
                    failed = True
            for channel, reason in targets.items():
                record = self.store.state['channels'].get(channel)
                if not record or not self.allowed(record['project']):
                    continue
                key = record['agent'], record['id']
                try:
                    if (key[0], record.get('account')) not in self.accounts or not self.computer_access(channel, record):
                        continue
                    if channel in self.unreadable:
                        await self.missed(only=channel)
                        if channel in self.unreadable:
                            failed = True
                            continue
                    if reason == 'missing':
                        since = self.missing.setdefault(key, time.monotonic())
                        if time.monotonic() < since + 2:
                            self.deferred[channel] = since + 2
                            continue
                    if self.occupied(channel):
                        self.deferred[channel] = 0
                        continue
                    talk = self.talks.get(channel)
                    if talk and talk.driver:
                        await talk.close(only_idle=True)
                    if self.occupied(channel) or not self.computer_access(channel, record):
                        self.deferred[channel] = 0
                        continue
                    if stamp and self.change_stamp()[0] != stamp[0]:
                        break
                    await self.delete_receipt_target('/channels/'+channel)
                    if reason in ('deleted', 'missing'):  # An archived conversation keeps them.
                        self.store.state['timers'].pop(':'.join(key), None)
                    await self.forget(channel)
                    if channel in receipts:
                        receipts[channel].unlink(missing_ok=True)
                except (DriverError, DiscordError, RateLimited, Uncertain, OSError):
                    failed = True
            if failed:
                self.log('Could not remove an item from Discord. Will retry.')
                self.retry_delay = min(300, max(4, 2*self.retry_delay))
                self.retry_at = time.monotonic() + self.retry_delay
            elif stamp:
                self.retry_at = self.retry_delay = 0
            if stamp:
                # Acknowledge our own unlinks, never a concurrent new receipt.
                self.history_stamp = stamp[0], stamp[1] & self.change_stamp()[1]

    def sync_changes(self):
        if (not self.caught_up or self.history_lock.locked() or self.cleanup_lock.locked()
                or self.sync_job and not self.sync_job.done()):
            return
        now = time.monotonic()
        if (self.change_stamp() != self.history_stamp or self.retry_at and now >= self.retry_at
                or any(now >= due and not self.occupied(c) for c, due in self.deferred.items())):
            self.sync_job = self.spawn(self.sync_history())

    async def sync_history(self):
        try:
            await self.refresh()
        except (DriverError, ValueError, OSError):
            # Leave notifications unacknowledged, but back off while history is down.
            self.missing.clear()
            self.retry_delay = min(300, max(4, 2*self.retry_delay))
            await asyncio.sleep(self.retry_delay)
            raise

    async def delete_receipt_target(self, path):
        try:
            await self.rest.request('DELETE', path, max_wait=2, attempts=1)
        except DiscordError as error:
            if error.status != 404:
                raise

    async def on_delete(self, act, value):
        item = await self.find(value, deletion=True)
        await act.defer()
        idle = [[t.record['agent'], t.record['id']] for t in self.talks.values()
                if t.lock and not t.busy and not t.pending and t.record.get('id')]
        plan = await self.history('plan', agent=item['agent'], id=item['id'], idleDiscord=idle)
        chats, runs = len(plan['conversations']), len(plan['workflows'])
        counts = f"{chats} conversation{'s' if chats != 1 else ''} and {runs} workflow{'s' if runs != 1 else ''}"
        name = text.escape(redact(item['name'], self.secrets))
        heading = f'🗑️ **Delete “{name}” for good?**\nThis removes {counts} from CX.'
        details = list(plan['labels'].values()) + plan['warnings']
        pages = [heading]
        for line in details:
            line = text.escape(redact(line, self.secrets))
            if len(pages[-1])+len(line) > 1900:
                pages.append(heading)
            pages[-1] += '\n'+line
        # A stale button must never approve a newer selection of the same chat.
        key = value+':'+secrets.token_hex(6)
        if len(self.deletions) >= 64:
            self.deletions.pop(next(iter(self.deletions)))
        self.deletions[key] = plan, 0, pages
        await self.on_reviewdelete(act, key)

    async def on_reviewdelete(self, act, key):
        if key not in self.deletions or not self.deletions[key][2]:
            raise DriverError('Review the deletion again')
        plan, _, pages = self.deletions[key]
        page = pages.pop(0)
        controls = [button('Keep it', 'keep:'+key)]
        if pages:
            controls.insert(0, button('Next', 'reviewdelete:'+key))
        else:
            controls.insert(0, button('Delete for good', 'erase:'+key, 4))
        await (act.reply if act.deferred else act.update)(page, [row(*controls)])

    async def on_keep(self, act, value):
        self.deletions.pop(value, None)
        await act.update('Kept.')

    async def on_discard(self, act, value):
        index, _, key = value.partition(':')
        if key not in self.deletions or str(self.deletions[key][1]) != index:
            raise DriverError('Review the deletion again')
        await self.on_erase(act, key, True)

    async def on_erase(self, act, value, discard=False):
        item = await self.find(value.rsplit(':', 1)[0] if value.count(':') == 2 else value, deletion=True)
        if value not in self.deletions:
            raise DriverError('Review the deletion again')
        plan, index, pages = self.deletions[value]
        if pages or (index and not discard):
            raise DriverError('Review the deletion again')
        drivers = []
        for agent, identity in plan['conversations']:
            talk = self.talks.get(self.channel_of(dict(agent=agent, id=identity)))
            if talk and self.occupied(talk.channel):
                raise DriverError('The assistant is still working. Stop it first')
            if talk and talk.lock:
                drivers.append(talk)
            elif ConversationFile(self.data_home, agent, identity).locked():
                raise DriverError('This conversation is open on your computer. Close it first')
        if index < len(plan['unsaved']):
            self.deletions[value] = plan, index+1, pages
            description = text.escape(redact(plan['descriptions'][plan['unsaved'][index]], self.secrets))
            await act.update('Discard '+description+'? Keeping it cancels the whole deletion.',
                             [row(button('Discard', f'discard:{index+1}:' + value, 4), button('Keep it', 'keep:' + value))])
            return
        self.deletions.pop(value)
        await act.defer()
        for talk in drivers:
            if self.occupied(talk.channel):
                raise DriverError('The assistant is still working. Stop it first')
            await talk.close(only_idle=True)
        result = await self.history('remove', agent=item['agent'], id=item['id'], plan=plan)
        if result.get('review'):
            plan = result['review']
            self.deletions[value] = plan, 1, []
            description = text.escape(redact(plan['descriptions'][plan['unsaved'][0]], self.secrets))
            await act.reply('Workflows ended. Discard '+description+'? Keeping it cancels the whole deletion.',
                            [row(button('Discard', 'discard:1:'+value, 4), button('Keep it', 'keep:'+value))])
            return
        removed = set(map(tuple, plan['conversations']))
        self.rows = [row for row in self.rows if (row['agent'], row['id']) not in removed]
        await self.removed_items(keys={(row['agent'], row['id']) for row in self.rows})
        self.menu_changed()
        await act.reply('🗑️ Deleted. ' + ' '.join(plan['warnings'] + result.get('left', [])))

    async def on_remove(self, act, channel):
        talk = self.talks.get(channel)
        if talk and talk.busy:
            raise DriverError('The assistant is still working. Stop it first')
        waits = ' Its timers wait until you open it again.' if self.next_run(self.store.state['channels'].get(channel) or {}) else ''
        await act.reply('Removing this channel. The conversation stays in the menu.' + waits)
        await self.remove_channel(channel)

    async def on_stop(self, act, channel):
        talk = self.talks.get(channel)
        words = 'Nothing is running here.'
        if talk and talk.busy:
            words = '⏹️ Stopping.'
        elif talk and talk.driver and (talk.driver.work() or talk.driver.workflows):
            words = '🔄 Only background work is running. ' + ('Stop it on the computer, or ask' if talk.joined else 'Ask') + ' the assistant to stop it.'
        await act.reply(words)
        if talk:
            await talk.stop()

    async def on_details(self, act, turn):
        steps = self.details.get(turn)
        if steps is None:
            await act.reply('These steps are no longer available. The conversation on your computer has them.')
            return
        lines, size = [], 0
        for at, step in reversed(steps):
            line = f'`{time.strftime("%H:%M:%S", time.localtime(at))}` ' + text.escape(redact(step, self.secrets))
            if size + len(line) > 1800:
                lines.append(f'… and {len(steps) - len(lines)} earlier')
                break
            lines.append(line)
            size += len(line) + 1
        await act.reply('\n'.join(reversed(lines)) or 'No steps yet.')

    async def on_earlier(self, act, value):
        record = self.store.state['channels'].get(act.channel)
        if not record:
            return
        await act.defer()
        async with self.catching.setdefault(act.channel, asyncio.Lock()):
            await self.load_earlier(act, record, value)

    async def load_earlier(self, act, record, value):
        if not self.computer_access(act.channel, record):
            raise DriverError('The conversation is no longer available here')
        found = await self.page(record, value)
        rows = found['rows']
        seen = record.get('earlier_seen', {}).get(value, []).copy()
        if seen:
            rows = self.unseen(record, rows, seen, found.get('more'))
            self.remember_earlier(record, found, seen)
            self.store.save()
        if record['agent'] == 'codex':
            rows = [item for item in rows if item['role'] != 'assistant'
                    or digest(item['id'], 0) not in record.get('notified', [])]
        # Include pages loaded from the live file in the same reconciliation
        # as automatic copies. Exit or takeover waits for this channel lock.
        live = rows and 'position' in rows[0] and 'tail' in record
        if live:
            known = {key[0] for key in record.get('mirrored', [])}
            rows = [item for item in rows if item['id'] not in known]
        heading = f'📜 **Earlier messages** ({len(rows)})'
        if rows and live:
            if record.get('copies'):
                raise DriverError('Wait for the pending messages to arrive and try again')
            receipts = record.setdefault('mirrored', [])
            receipts[:0] = [self.message_key(item) for item in rows]
            del receipts[:-MIRROR_LIMIT]
            record['copies'] = [dict(content=heading), *(dict(embeds=[box]) for box in self.boxes(rows))]
            self.store.save()
            await self.drain_computer(act.channel, record, live=True)
        elif rows:
            await self.post(act.channel, heading, silent=True)
            await self.show_messages(act.channel, rows)
        await act.reply('✅ Loaded.' if rows else 'No new messages on this page.',
                        self.earlier(found))

    # Take over from the computer

    async def on_leave(self, act, value):
        channel, _, identity = value.partition(':')
        talk = self.talks.get(channel)
        if talk and talk.switching.locked():
            await act.reply('The switch is in progress. Check the channel for the result.')
            return
        if talk:
            for key, entry in list(talk.pending.items()):
                if entry['state'] == 'held' and (key == identity or identity == 'busy' and entry.get('reason') == 'busy'):
                    talk.settle(key)
        await act.update('Left as it is. Nothing was sent.')

    async def on_run(self, act, value):
        channel, _, identity = value.partition(':')
        talk = self.talks.get(channel)
        entry = talk.pending.get(identity) if talk else None
        if not entry or entry['state'] != 'held':
            await act.update('This message was already handled.')
            return
        await act.update('▶️ Running it now:\n> ' + text.escape(text.plain(redact(entry['content'], self.secrets) or 'an image', 300)))
        talk.release_held(identity)

    async def on_anyway(self, act, channel):
        """The owner knows that no terminal has the conversation open."""
        record, talk = self.store.state['channels'][channel], self.talks[channel]
        surely, possibly = await self.terminals(record)
        if surely:
            raise DriverError('A terminal has this conversation open. Close it there, or take over')
        record['cleared'] = (record.get('cleared') or [])[-20:] + [[item['pid'], item['started'], time.time()] for item in possibly]
        self.store.save()
        await act.update('✅ Continuing here.')
        talk.release_held()

    async def on_without(self, act, value):
        channel, _, token = value.partition(':')
        await self.on_takeover(act, channel, without=token)

    async def on_phone(self, act, token):
        talk = self.talks.get(act.channel)
        if not talk or not talk.joined or talk.driver.token != token:
            raise DriverError('This session is no longer open')
        await act.reply('Take over for phone-only use? Container work, watches and unsent drafts stop.',
                        [row(button('Take over', 'confirmphone:' + token, 4))])

    async def on_confirmphone(self, act, token):
        talk = self.talks[act.channel]
        async with talk.switching:
            if not talk.joined or talk.driver.token != token:
                raise DriverError('This session is no longer open')
            await self.takeover(act, act.channel, talk, False)

    async def on_takeover(self, act, channel, without=False):
        talk = self.talks[channel]
        async with talk.switching:
            if not (without and talk.joined) and not any(item.get('reason') == 'busy' for item in talk.pending.values()):
                await act.update('Nothing is waiting.')
                return
            await self.takeover(act, channel, talk, without)

    async def takeover(self, act, channel, talk, without):
        record = talk.record
        surely, possibly = await self.terminals(record)
        chosen = surely or possibly
        if any(item.get('display') and item['display'] != record['id'] for item in chosen):
            raise DriverError('The terminal changed conversations. Check the computer before switching.')
        joined = talk.joined
        if joined:
            driver = talk.driver
            if (talk.delivering or await sessions.locate(self, channel, record) != driver.container
                    or len(chosen) != 1 or driver.container != sessions.container_name(chosen[0])):
                raise DriverError('Cannot verify this terminal. Check the computer before switching.')
        if not surely and len(possibly) > 1:
            await talk._explain_busy(dict(holder='terminal', possibly=possibly), False)
            return
        state = talk.handoff()
        try:
            unresolved = talk.unresolved_launch(state)
        except Busy as busy:
            await talk._explain_busy(busy.record, False)
            return
        if unresolved and not without:
            await talk._explain_busy(dict(holder='terminal', unresolved=unresolved, surely=surely, possibly=possibly), False)
            return
        linked = await talk.compatible(state, surely, possibly)
        park = talk.matching_terminal(state, surely, possibly)
        if without and record.get('choice') != dict(token=without, generation=unresolved or state.data.get('generation'),
                                                     terminals=[[i['pid'], i['started']] for i in chosen]):
            await act.update('This choice has expired. Your message was not sent.')
            await talk._explain_busy(dict(holder='terminal', surely=surely, possibly=possibly), False)
            return
        consented = state.data.get('generation') and record.get('without') == state.data['generation']
        if not without and not linked and (chosen or not consented and state.data.get('connect') and not await asyncio.to_thread(state.live)):
            await act.update('Your message was not sent.')
            await talk._explain_busy(dict(holder='terminal', surely=surely, possibly=possibly), False)
            return
        if set(await talk.switch_workflows(chosen)) - set(getattr(talk, 'switch_tasks', [])):
            await act.update('The work changed. Check the new switch card.')
            await talk._explain_busy(dict(holder='terminal', surely=surely, possibly=possibly), False)
            return
        await act.update('💻 Switching to the phone.' + ('' if joined else ' Your message has not been sent yet.'))
        if without:
            if talk.shared and talk.driver:
                if talk.busy and not talk.driver.waiting:
                    await self.post(channel, 'The assistant is still working. Stop it before switching. Your message was not sent.')
                    return
                await talk.close(force=talk.driver.waiting)
                state = talk.handoff()
            if unresolved:
                record['without'] = unresolved
            record['fallback'] = True
            self.store.save()
        if state.data:
            blocked = [value for key, value in await asyncio.to_thread(state.phone_flags) if key == 'unsupported']
            if blocked:
                await self.post(channel, '⚠️ Cannot safely transfer ' + text.escape(redact(', '.join(blocked), self.secrets)) +
                                '. Your message was not sent. Continue on the computer.')
                return
            if without:
                record['without'] = state.data['generation']
                self.store.save()
            if park:
                item = surely[0]
                copied = await asyncio.to_thread(handoff.scratch, state.archive, item['pid'], item['started'])
                if not copied:
                    await self.post(channel, scratch_warning(copied, self.secrets))
                if joined:
                    await driver.verify()
                if item.get('pending'):
                    surely, possibly = await self.terminals(record)
                if (not talk.matching_terminal(state, surely, possibly) or talk.handoff().data != state.data
                        or not without and not await talk.compatible(state, surely, possibly)):
                    await talk._explain_busy(dict(holder='terminal', surely=surely, possibly=possibly), False)
                    return
                state.marker.write_text(state.data['generation'])
                state.data.update(phone=True, scratch_lost=not copied)
                handoff.save(state.path, state.data)
        if joined:
            await talk.close()
        for item in chosen:
            await asyncio.to_thread(self.end_terminal, item['pid'], item['started'])
        lock = ConversationFile(self.data_home, record['agent'], record['id'])
        for _ in range(40):
            running = {(item['pid'], item['started']) for item in launches(self.data_home / 'conversations') if item['running']}
            if not lock.locked() and not any((item['pid'], item['started']) in running for item in chosen):
                if park and not state.parked():
                    if not without and not await asyncio.to_thread(state.live):
                        await talk._explain_busy(dict(holder='terminal', missing=True), False)
                        return
                    await asyncio.sleep(.1)
                    continue
                notice = 'Write here to continue.' if joined else 'Your message is queued.'
                await self.post(channel, '✅ The computer side has released the conversation. ' + notice, silent=True)
                talk.release_held()
                return
            await asyncio.sleep(.5)
        await self.post(channel, '⚠️ The conversation is still open on your computer. Your message was not sent.',
                        components=[row(button('Try again', 'takeover:' + channel, 1), button('Leave it', f'leave:{channel}:busy'))])

    end_terminal = staticmethod(end_container)

    # Questions and approvals

    def open_question(self, channel):
        """The one open question that a typed message answers."""
        cards = [token for token, card in self.cards.items() if card['channel'] == channel and card['kind'] == 'question' and len(card['questions']) == 1]
        return cards[0] if len(cards) == 1 else None

    async def show_ask(self, talk, data):
        token = secrets.token_hex(6)
        card = self.cards[token] = dict(data, channel=talk.channel, answers={}, message=None, closed=False)
        content, components = self.draw_ask(token, card)
        posted = await self.post(talk.channel, content, components=components, forever=True)
        card['message'] = posted['id'] if posted else None
        if posted and 'result' in card:  # Answered by typing before the card arrived
            await self.edit(talk.channel, posted['id'], card['result'], [], forever=True)

    def draw_ask(self, token, card):
        clean = lambda value, limit: text.escape(text.plain(redact(value, self.secrets), limit))
        if card['kind'] == 'approval':
            detail = redact(card.get('detail') or '', self.secrets).replace('```', "'''")[:1400]
            content = f'🔐 **{clean(card["title"], 200)}?**' + (f'\n{clean(card["reason"], 300)}' if card.get('reason') else '') + (f'\n```\n{detail}\n```' if detail else '')
            return content, [row(button('Allow once', f'allow:{token}', 3), button('Deny', f'deny:{token}', 4))]
        lines, components = [], []
        single = len(card['questions']) == 1
        for index, question in enumerate(card['questions'][:4]):
            lines.append(('❓ ' if single else f'**{index + 1}.** ') + '**' + clean(question['question'], 600) + '**')
            for choice in question['options'][:25]:
                if choice['description']:
                    lines.append(f'- {clean(choice["label"], 100)}: {clean(choice["description"], 160)}')
            chosen = card['answers'].get(question['id'])
            if chosen:
                lines.append('✅ ' + clean(', '.join(chosen), 200))
            if not question['options']:
                continue
            if single and not question['many'] and len(question['options']) <= 5:
                components.append(row(*(button(redact(choice['label'], self.secrets), f'pick:{token}:{index}:{number}', 1) for number, choice in enumerate(question['options']))))
            elif not chosen:
                components.append(select(f'pick:{token}:{index}', text.plain(redact(question['header'] or question['question'], self.secrets), 100), [
                    option(redact(choice['label'], self.secrets), str(number), redact(choice['description'], self.secrets)) for number, choice in enumerate(question['options'][:25])], question['many']))
        components.append(row(button('Other answer', f'other:{token}', 2, '✏️')))
        if single:
            lines.append('-# You can also just type your answer.')
        return '\n'.join(lines)[:1950], components[:5]

    def card(self, token):
        card = self.cards.get(token)
        if not card or card['closed'] or not self.talks.get(card['channel']) or self.talks[card['channel']].returning:
            raise DriverError('This request is no longer open')
        talk = self.talks[card['channel']]
        if card.get('source', talk.driver) is not talk.driver:
            raise DriverError('This request is no longer open')
        return card, talk

    async def on_pick(self, act, value):
        token, index, *number = value.split(':')
        card, _ = self.card(token)
        question = card['questions'][int(index)]
        chosen = number or act.values()
        card['answers'][question['id']] = [question['options'][int(item)]['label'] for item in chosen]
        await self.submit(token, act)

    async def on_other(self, act, token):
        card, _ = self.card(token)
        await act.respond(9, modal(f'typed:{token}', 'Your answer', [
            (str(index), question['header'] or question['question'], True, len(card['questions']) == 1, 1000, ', '.join(card['answers'].get(question['id'], [])), '')
            for index, question in enumerate(card['questions'][:4])])['data'])

    async def on_typed(self, act, token):
        card, _ = self.card(token)
        for index, question in enumerate(card['questions'][:4]):
            if act.field(str(index)):
                card['answers'][question['id']] = [act.field(str(index))]
        await self.submit(token, act)

    async def submit(self, token, act=None):
        """Send the answer once, when every question has one."""
        card, talk = self.card(token)
        complete = all(card['answers'].get(question['id']) for question in card['questions'])
        content, components = self.draw_ask(token, card)
        if not complete:
            await act.update(content, components)
            return
        card['closed'] = True
        self.cards.pop(token, None)
        content = content.replace('\n-# You can also just type your answer.', '')
        await self.conclude(act, card, content, talk.driver.answer(card['key'], card['answers']) if talk.driver else None)

    async def conclude(self, act, card, content, delivery):
        """Show a result only after the assistant has it. Discord wants a reaction within 3 seconds."""
        talk = self.talks[card['channel']]
        talk.delivering += 1
        try:
            if act:
                await act.acknowledge()
            if delivery is None:
                raise DriverError('The assistant is not running')
            await asyncio.wait_for(delivery, 30)
        except asyncio.TimeoutError:
            content = content[:1500] + '\n⚠️ CX does not know whether the assistant got this answer.'
        except (DriverError, OSError) as error:
            if 'source' in card:
                content = '⚠️ Could not confirm this answer. Check the request on the computer.'
            else:
                content = content[:1500] + '\n⚠️ The assistant did not get this answer. ' + text.escape(text.plain(redact(str(error), self.secrets), 200))
        finally:
            talk.delivering -= 1
        card['result'] = content
        if card['message']:
            await self.edit(card['channel'], card['message'], content, [], forever=True)

    async def answer_with_text(self, token, content):
        card, _ = self.card(token)
        card['answers'][card['questions'][0]['id']] = [content]
        await self.submit(token)

    async def on_allow(self, act, token):
        await self.decide(act, token, True)

    async def on_deny(self, act, token):
        await self.decide(act, token, False)

    async def decide(self, act, token, allow):
        card, talk = self.card(token)
        card['closed'] = True
        self.cards.pop(token, None)
        self.store.audit('approval', act.user, allow=allow, title=redact(card['title'], self.secrets), channel=card['channel'])
        content = self.draw_ask(token, card)[0][:1700] + ('\n✅ Allowed once' if allow else '\n⛔ Denied')
        await self.conclude(act, card, content, talk.driver.decide(card['key'], allow) if talk.driver else None)

    async def end_ask(self, channel, key):
        for token, card in list(self.cards.items()):
            if card['channel'] == channel and card['key'] == key:
                card['closed'] = True
                self.cards.pop(token)
                card['result'] = self.draw_ask(token, card)[0][:1900] + '\n-# No longer open'
                if card['message']:
                    await self.edit(channel, card['message'], card['result'], [], forever=True)

    # Agents in threads

    async def agent_state(self, talk, data):
        agent = data['agent']
        if data['state'] == 'started' and agent not in talk.threads:
            name = text.plain('🤖 ' + redact(data['name'], self.secrets), 100)
            try:
                created = await self.rest.request('POST', f'/channels/{talk.channel}/threads', dict(name=name, type=11, auto_archive_duration=60))
            except Uncertain:  # Look for the result before another attempt.
                used = {thread['id'] for thread in talk.threads.values()}
                active = (await self.rest.request('GET', f'/guilds/{self.guild}/threads/active'))['threads']
                created = next((item for item in active if item.get('parent_id') == talk.channel and item['name'] == name and item['id'] not in used), None)
                if not created:
                    raise
            talk.threads[agent] = dict(id=created['id'], steps=[], message=None, shown=0.0)
        elif data['state'] == 'ended' and agent in talk.threads:
            thread = talk.threads.pop(agent)
            await self.draw_agent(thread, final=True)
            with contextlib.suppress(DiscordError):
                await self.rest.request('PATCH', f'/channels/{thread["id"]}', dict(archived=True))

    async def agent_step(self, talk, agent, step):
        thread = talk.threads.get(agent)
        if thread:
            thread['steps'].append(step)
            if time.monotonic() - thread['shown'] > 5:
                await self.draw_agent(thread)

    async def draw_agent(self, thread, final=False):
        thread['shown'] = time.monotonic()
        steps = [text.escape(redact(step, self.secrets)) for step in thread['steps'][-8:]]
        content = (f'✅ Finished after {len(thread["steps"])} steps' if final else '⏳ Working') + ''.join('\n> ' + step for step in steps)
        if thread['message']:
            await self.edit(thread['id'], thread['message'], content[:1950])
        else:
            thread['message'] = (await self.post(thread['id'], content[:1950], silent=True))['id']

    async def agent_text(self, talk, agent, content):
        thread = talk.threads.get(agent)
        if thread:
            parts, files = text.messages(redact(content, self.secrets))
            for index, part in enumerate(parts):
                await self.post(thread['id'], part, files=files[:10] if index == len(parts) - 1 else None, silent=True, forever=True)

    # Workflows

    async def start_workflow(self, act, record, issue):
        await act.defer()
        code, output, errors = await self.run('workflows', 'issue', str(issue), '--project', record['project'], '--cli', record['agent'],
                                              '--account', record['account'], '--authorize', '--background', timeout=180, starter=record.get('id'))
        if code:
            raise DriverError(shorten((errors.strip() or output.strip()).split('\n')[-1].removeprefix('cx: '), 500) or 'The workflow did not start')
        found = re.search(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', output)
        if found:
            self.store.state['workflows'][found[0]] = dict(origin=act.channel, channel=None, message=None)
            self.store.save()
        self.workflows_due.set()
        await act.reply(f'🤖 cx-workflow works on issue #{issue}. <#{await self.board()}> shows the progress, and I tell you here when it ends.')

    async def poll_workflows(self):
        """One card per workflow. It is edited in place and notifies at the end."""
        items, paths, looks = [], [project['path'] for project in self.projects()], self.store.state['looks']
        now = {path: looks[path] for path in paths if path in looks}
        for path in paths:
            began = time.time()
            code, output, _ = await self.run('workflows', 'list', path, '--json', timeout=60)
            if not code:
                with contextlib.suppress(ValueError):
                    value = json.loads(output)
                    found = value.get('workflows', []) if isinstance(value, dict) else value
                    items += [dict(item, path=path) for item in found if isinstance(item, dict) and item.get('id')]
                    now[path] = max(began, looks.get(path, 0))  # A clock that was set back must not make old ones new.
        self.workflows = items
        looked_after, saved = await asyncio.to_thread(self.supervised), await asyncio.to_thread(self.saved_answers)
        cards, unseen = self.store.state['workflows'], []
        for item in items:
            # A short issue can start and end between two looks, so no look has seen it at work. Every other one without a card is
            # old: from before the first look or from another store. Its last change can be new, for example after a cleanup or a
            # deletion, but never its start.
            if (item['id'] not in cards and item.get('state') in ('completed', 'failed') and recent(item.get('updated')) and item['path'] in looks
                    and isinstance(item.get('elapsedSeconds'), int) and moment(item['updated']) - item['elapsedSeconds'] >= looks[item['path']]):
                cards[item['id']] = dict(channel=None, message=None)
                unseen.append(cards[item['id']])
        if len(unseen) > MANY:  # The bot was off for long. The cards say enough.
            for card in unseen:
                card['quiet'] = True
        self.store.state['looks'] = now
        self.store.save()  # Decided once, before the first message.
        for item in items:
            # A workflow and its batch can both have a queue. One that is over must not hide the one that looks after it now.
            queue = max((looked_after[key] for key in (item['id'], item.get('batch')) if key in looked_after), key=lambda record: bool(record.get('active')), default={})
            item['supervised'] = bool(queue.get('active'))
            item['asker'] = queue.get('session') if item['supervised'] or item.get('state') in ENDED else None  # The last issue can end together with its queue.
            item['waitsFor'] = saved.get((item['id'], (item.get('question') or {}).get('id')))
            card = cards.get(item['id'])
            if card is None:
                # An old question that nobody answered is no news after an update.
                if (not item.get('running') and item.get('state') != 'interrupted' and not item.get('nextCommand')
                        and not (item.get('question') and recent(item.get('updated')))):
                    continue
                card = cards[item['id']] = dict(channel=None, message=None)
            if card.get('ended') and not item.get('running'):
                continue
            await self.draw_workflow(item, card)
        # Keep message IDs until a deletion receipt has been delivered.
        # A failed poll or a removed project can omit even a finished workflow.
        self.store.save()

    def supervised(self):
        """The queues, by their batches and workflows. The supervisor of an active one answers, recovers, and asks the owner only if it has to."""
        with contextlib.suppress(supervisor.Problem, OSError):
            records = [record for record in supervisor.Store(self.data_home).queues().values() if isinstance(record, dict) and isinstance(record.get('id'), str)]
            return {identity: record for record in sorted(records, key=lambda record: bool(record.get('active')))
                    for identity in (record['id'], *(record['workflows'] if isinstance(record.get('workflows'), list) else ())) if isinstance(identity, str)}
        return {}

    def saved_answers(self):
        """What the saved answers of active queues still wait for, by workflow and question."""
        with contextlib.suppress(supervisor.Problem, OSError, AttributeError, KeyError, TypeError):  # Without them, a card only says less.
            return {(held.get('workflow'), held['question']): held['after'] for record in supervisor.Store(self.data_home).queues().values() if record and record.get('active')
                    for held in (record.get('held') or {}).values() if not held.get('given')}
        return {}

    async def tell(self, places, reply=()):
        """Notify in the first of these (channel, words). The others get a silent copy, so that nothing rings twice."""
        found = []
        for channel, words in places:
            try:
                posted = await self.post(channel, words, components=reply, silent=bool(found))
            except (DiscordError, RateLimited, Uncertain, ConnectionError, OSError) as error:
                if not found:
                    raise
                self.log(f'copy not posted: {redact(str(error), self.secrets)}')
                continue
            if posted:
                found.append(dict(channel=channel, message=posted['id'], words=words))
            elif not found:
                break
        return found

    async def close_question(self, card):
        """Take the buttons away from the messages of a question that is over."""
        for old in card.pop('asked', []):
            await self.edit(old['channel'], old['message'], old['words'], [])

    def asked_in(self, session):
        """The channel of the conversation that started a queue, as long as it exists."""
        agent, _, identity = str(session or '').partition(':')
        return self.channel_of(dict(agent=agent, id=identity)) if identity else None

    async def draw_workflow(self, item, card):
        state = item['state']
        finished = state in ENDED
        # Between an answer and the next step, the saved state is "paused" for a moment, or until the batch has a place.
        answered = item.get('queued') or item.get('revised') or state == 'paused' and time.time() - card.get('answered', 0) < 120
        stuck = not item.get('queued') and bool(item.get('nextCommand')) or not answered and state in ('interrupted', 'needs-recovery', 'blocked', 'waiting-for-user', 'paused', 'stale')
        color, mark = (GREEN, '✅') if state == 'completed' else (RED, '❌') if state == 'failed' else (GREY, '⏹️') if state == 'cancelled' else (AMBER, '⚠️') if stuck else (BLUE, '🤖')
        report = item.get('issueReport') or {}
        named = re.fullmatch(r'issue-([0-9]+)', item['task'])
        task = f'Issue #{named[1]}' if named else redact(item['task'], self.secrets)
        words = ('Its new brief is saved. It continues when its batch is started again' if item.get('revised') else 'It continues with its batch' if item.get('queued') else
                 'Your answer has arrived' if answered else
                 f'It has a saved answer. CX gives it as soon as {", ".join(item["waitsFor"])} {"is" if len(item["waitsFor"]) == 1 else "are"} merged and closed' if stuck and item.get('waitsFor') else
                 ('It has a question' if item.get('question') else 'Interrupted') + '. The queue looks after it and tells you if it needs you' if stuck and item.get('supervised') else workflow_words(item))
        lines = [f'**{words}**']
        if item.get('waitReason'):
            lines.append(text.escape(redact(item['waitReason'], self.secrets)))
        question = item.get('question')
        asked = redact(question.get('plain') or question['text'], self.secrets) if question else ''
        # The report repeats a part of the question.
        notes = [entry for entry in (report.get('decisionsNeeded') or [])[:3] + (report.get('failures') or [])[:3]
                 if not question or entry.rstrip('…')[:200] not in question['text'] and question['text'][:200] not in entry]
        if question:
            lines.append('> ' + cut_question(asked, 2500, item['shortId']))
            if not question['answerable'] and not shown_files(question, self.secrets):
                lines.append(f"This needs more than an answer. See `cx workflows status {item['shortId']}` on your computer.")
        lines += ['• ' + text.escape(redact(entry, self.secrets)) for entry in notes]
        if report.get('mergeSha'):
            rounds = report.get('rounds') or 1
            lines.append(f'Merged as `{report["mergeSha"][:7]}` after {rounds} round' + ('s' if rounds != 1 else ''))
        body = '\n'.join(lines)
        seconds = item.get('elapsedSeconds') or 0
        if item.get('running'):  # Keep one start time, so that it does not jump by a second.
            if card.get('told') in ('interrupted', 'needs-recovery', 'stopped', 'blocked', 'waiting-for-user') or str(card.get('told')).startswith('question '):
                card.pop('told')
            card.setdefault('since', int(time.time() - seconds))
        else:
            card.pop('since', None)
        key = json.dumps([state, body, question and question['id'], item.get('pr'), item.get('lastCheck'), card.get('since')])
        if card.get('shown') == key:
            return
        fields = [dict(name='Project', value=text.escape(self.project_name(item['path'])), inline=True),
                  dict(name='Started', value=f'<t:{card["since"]}:R>', inline=True) if card.get('since') else dict(name='Time', value=text.duration(seconds), inline=True)]
        if item.get('pr'):
            origin = await self.origin(item['path'])
            fields.append(dict(name='Pull request', value=f'[#{item["pr"]}]({origin}/pull/{item["pr"]})' if origin else f'#{item["pr"]}', inline=True))
        embed = dict(title=text.plain(f'{mark} {task}', 250), description=body[:3000], color=color, fields=fields, footer=dict(text='Workflow ' + item['shortId']))
        reply = question_buttons(item['id'], question, self.secrets)
        # An issue of a batch cannot be paused or resumed alone.
        first = reply if question or answered or item.get('batch') else [button('Resume', 'flow:resume:' + item['id'], 1)] if state == 'paused' else [button('Pause', 'flow:pause:' + item['id'])]
        controls = [] if finished or item.get('nextCommand') or state == 'interrupted' else [row(*first, button('Cancel', 'flow:cancel:' + item['id'], 4))]
        if card.get('message') and await self.edit(card['channel'], card['message'], '', controls, [embed]) is None:
            card['message'] = None
        if not card.get('message'):
            channel = await self.board()
            card.update(channel=channel, message=(await self.post(channel, '', embeds=[embed], components=controls, silent=True))['id'])
            self.store.save()
        # Each question has its own number, so the next one is news again.
        news = f"question {question['id']}" if question else state
        if card.get('asked') and card.get('told') != news:
            await self.close_question(card)
        # In a queue, most of this is over within minutes. Only its supervisor knows when the owner is needed.
        if (finished and not card.get('quiet') or stuck and not item.get('supervised')) and card.get('told') != news:
            # Tell it where the work was asked for. The card itself never notifies.
            asker = self.asked_in(item.get('asker'))  # A queue reports there and here.
            origin = card.get('origin') if card.get('origin') in self.store.state['channels'] else asker or card['channel']
            said = f'{mark} **{text.escape(text.plain(task, 150))}:** {words}' + ('\n> ' + cut_question(asked, 1500, item['shortId']) if question else '')
            places = [(origin, said + (f'\n<#{card["channel"]}>' if origin != card['channel'] else ''))]
            if origin == asker:
                places.append((card['channel'], said))
            posted = await self.tell(places, [row(*reply)] if reply else ())
            if reply and posted:
                card['asked'] = posted
            card['told'] = news
            card['notice'] = posted[0]['message'] if posted else None
        card.update(shown=key, ended=finished)
        self.store.save()  # A stop before the next card must not repeat this message.

    async def origin(self, path):
        """The GitHub address of a project, for links."""
        if path not in self.origins:
            def read():
                with contextlib.suppress(OSError, subprocess.SubprocessError):
                    return subprocess.run(['git', '-C', path, 'config', '--get', 'remote.origin.url'], capture_output=True, text=True, timeout=10).stdout
                return ''
            found = re.search(r'github\.com[:/]([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?\s*$', await asyncio.to_thread(read))
            self.origins[path] = 'https://github.com/' + found[1] if found else ''
        return self.origins[path]

    async def on_flow(self, act, value):
        operation, _, identity = value.partition(':')
        identity, _, number = identity.partition(':')
        item = next((item for item in self.workflows if item['id'] == identity), None)
        if not item or operation not in ('pause', 'resume', 'cancel', 'answer', 'allow', 'approve'):
            raise DriverError('This workflow is no longer in the list')
        question = item.get('question') or {}
        if operation in ('answer', 'allow', 'approve') and question.get('id') != number:
            raise DriverError('This question is no longer open')
        files = shown_files(question, self.secrets)
        if operation in ('allow', 'approve') and not files:
            raise DriverError('CX cannot show these files here in full. Approve them on your computer')
        if operation == 'allow':  # One tap can be a mistake.
            await act.reply('**Allow exactly this?**\n' + files + '\nThe pull request may then contain ' + ('this file' if len(question['files']) == 1 else 'these files') + '. CX still asks about any other sensitive file.',
                            [row(button('Allow', f'flow:approve:{identity}:{number}', 3, '🔓'))])
            return
        if operation == 'approve':
            await self.settle(act, identity, item, number, ['--approve-files'], None, 'approval')
            return
        if operation == 'answer':
            await act.respond(9, modal(f'flowtext:{identity}:{number}', text.plain(item['task'].replace('issue-', 'Issue #'), 45), [
                ('answer', 'Your answer', True, True, 4000, '', 'The workflow continues with it. CX can post it on GitHub with the plan')])['data'])
            return
        await act.defer()
        code, output, errors = await self.run('workflows', operation, identity, item['path'], timeout=180)
        if code:
            raise DriverError(shorten((errors.strip() or output.strip()).split('\n')[-1].removeprefix('cx: '), 500) or 'The command failed')
        await act.reply(dict(pause='⏸️ Paused.', resume='▶️ Resumed.', cancel='⏹️ Cancelled.')[operation])

    async def on_flowtext(self, act, value):
        """The answer becomes a decision in the brief. It approves no files and raises no limits."""
        identity, _, number = value.partition(':')
        item = next((item for item in self.workflows if item['id'] == identity), None)
        if not item or not re.fullmatch('[0-9a-fx]{1,16}', number):
            raise DriverError('This workflow is no longer in the list')
        await self.settle(act, identity, item, number, ['--text-stdin'], act.field('answer').encode(), 'answer')

    async def settle(self, act, identity, item, number, given, stdin, what):
        await act.defer()
        self.store.audit('workflow-' + what, act.user, workflow=identity, question=number, **(dict(files=item['question']['files']) if what == 'approval' else {}))
        code, output, errors = await self.run('workflows', 'answer', identity, item['path'], '--question', number, *given, '--authorize', **(dict(stdin=stdin) if stdin is not None else {}), timeout=240)
        self.workflows_due.set()
        if code:
            raise DriverError(shorten((errors.strip() or output.strip()).split('\n')[-1].removeprefix('cx: '), 500) or f'The {what} did not arrive')
        result = {}
        with contextlib.suppress(ValueError):
            result = json.loads(output.strip().split('\n')[-1])
        card = self.store.state['workflows'].get(identity)
        if card is not None:
            card['answered'] = time.time()
        if result.get('next'):
            await act.reply(f"✅ The workflow has your {what}. Its batch is not running now or is from an older version. To continue, run this on your computer when it has ended:\n```\n{result['next']}\n```")
        elif result.get('queued'):
            await act.reply(f'✅ The workflow has your {what}. It continues as soon as its batch has a free place.')
        else:
            await act.reply(f'✅ The workflow has your {what} and continues.')

    # Queues that the supervisor looks after

    async def notice(self, request):
        """Post one notice and return the ID of its message. The same key is posted once, also if the answer got lost."""
        key, project, words = str(request.get('key'))[:300], str(request.get('project')), str(request.get('text') or '')
        if not self.ready.is_set() or not self.gateway or not self.gateway.connected:
            return dict(ok=False, error='Discord is not connected')
        if not self.allowed(project):
            return dict(ok=False, error='The project is not added to Discord')
        told = self.store.state.setdefault('notices', {})
        key = f"{request.get('queue')}:{key}"
        if key in told:
            return dict(ok=True, message=told[key])
        question, identity = request.get('question'), str(request.get('workflow'))
        item = next((item for item in self.workflows if item['id'] == identity), None)
        asked = (item or {}).get('question') or {}
        card = self.store.state['workflows'].get(identity) or {}
        if question and not request.get('reminder'):
            # The card of the workflow asks this itself, with the button for the answer.
            if not request.get('more') and card.get('told') == f'question {question}' and card.get('notice'):
                return dict(ok=True, message=card['notice'])
            if asked.get('id') != question:
                self.workflows_due.set()
                return dict(ok=False, error='The bot has not seen this question yet')
        reply = question_buttons(identity, asked, self.secrets) if question and asked.get('id') == question else []
        reply = [row(*reply)] if reply else ()
        content = ('🔔 **Still open:** ' if request.get('reminder') else '🧭 **Queue** ') + f'{text.escape(self.project_name(project))}\n> ' + cut_question(redact(words, self.secrets), 1600, str(request.get('queue'))[:8])
        places = [(channel, content) for channel in (self.asked_in(request.get('session')), await self.board()) if channel]
        posted = await asyncio.wait_for(self.tell(places, reply), 45)
        if not posted:
            return dict(ok=False, error='Discord did not confirm the message')
        told[key] = posted[0]['message']
        if reply and card:  # Its buttons go away when the question is over.
            await self.close_question(card)
            card.update(asked=posted, told=f'question {question}')
        while len(told) > 500:
            told.pop(next(iter(told)))
        self.store.save()
        return dict(ok=True, message=posted[0]['message'])

    # Updates of CX

    async def at_rest(self, patient=True):
        """Whether nobody notices when the bot starts again. What runs in a terminal goes on without it, so that cannot hold it up for ever."""
        for talk in list(self.talks.values()):
            # The bot owns these containers, and they end with it. Work in the background can go on long after the answer.
            if talk.driver and not talk.joined and await talk.driver.activity():
                return False
        # Last, and without a pause behind it: a message can have arrived while Docker answered.
        for channel, record in self.store.state['channels'].items():
            talk = self.talks.get(channel)
            if self.occupied(channel) and (patient or not (talk and talk.joined and not record.get('pending') and not talk.held and not talk.switching.locked())):
                return False
        return self.ready.is_set() and self.recovered.is_set()

    async def tell_update(self):
        """Once after each update, and once after one that failed without anybody at the computer."""
        before, state, asked = self.store.state.get('version'), cx_update.settings(self.data_home), self.store.state.get('update_asked')
        failed, request = state.get('failed') or {}, asked
        words, saved = None, dict(update_asked=None)
        if self.version and before != self.version:
            if before and self.store.state.get('update_told') != self.version:
                words = updated(before, self.version)
            saved['version'] = self.version
            if asked and cx_update.number(asked['version']) > cx_update.number(self.version):  # Sent before this first look. It still runs.
                saved['update_asked'] = asked
        elif asked and self.outdated():  # The bot can take an hour to start again. Whoever asked hears about it now.
            now = cx_update.current()
            words = updated(self.version, now)
            saved['update_told'] = now
        elif failed.get('at') and failed['at'] != self.store.state.get('update_failed'):
            words = (f'⚠️ **CX {failed.get("version")} could not be installed.** The old version stays in use, and nothing is broken.\n> '
                     + text.escape(text.plain(redact(str(failed.get('reason')), self.secrets), 400))
                     + ('\nTo try it again, send `/update`.' if failed.get('last') or failed.get('asked') else '\nIt tries again tomorrow.'))
            saved['update_failed'] = failed['at']
            if asked and not (failed.get('asked') and failed['at'] >= asked['at']):  # Another update than the one that somebody waits for now
                saved['update_asked'], asked = asked, None
        elif asked and time.time() - asked['at'] > UPDATE_STARTS and not await asyncio.to_thread(cx_update.busy):
            # It notes each failure, so somebody stopped it, or the computer restarted.
            words = f'⚠️ **The installation of CX {asked["version"]} was interrupted.** The old version stays in use. To try it again, send `/update`.'
        else:
            return
        if words and not await self.announce((asked or {}).get('channel'), words):
            return  # The next look tries it again.
        if self.store.state.get('update_asked') is not request:  # Somebody asked while this was posted.
            saved.pop('update_asked')
        self.store.state.update(saved)
        self.store.save()

    async def announce(self, channel, words):
        """Where the owner asked, or with the workflows if nobody asked or that channel is gone."""
        if channel:
            with contextlib.suppress(DiscordError):
                return await self.post(channel, words, forever=True)
        board = await self.board()
        return board and await self.post(board, words, forever=True)

    async def offer_update(self):
        """The words and buttons of /update."""
        if await asyncio.to_thread(cx_update.busy):
            return ('⏳ **CX is being updated.** This can take several minutes.',)
        newest, _ = await asyncio.to_thread(cx_update.newest)
        have, auto = cx_update.current(), cx_update.settings(self.data_home).get('auto') is True
        switch = button('Turn automatic updates ' + ('off' if auto else 'on'), 'autoupdate:' + ('off' if auto else 'on'))
        about = '\nAutomatic updates are ' + ('on. CX looks once an hour.' if auto else 'off.')
        if cx_update.number(newest) <= cx_update.number(have):
            return f'✅ **CX {have} is the newest version.**' + about, [row(switch)]
        return (f'⬆️ **CX {newest} is available.** You have {have}.\nWhat is new: <{release(newest)}>\n'
                'You can go on working while it installs.' + about, [row(button(f'Install {newest}', f'install:{newest}', 1), switch)])

    async def on_install(self, act, version):
        if not re.fullmatch(r'[0-9]{1,4}(\.[0-9]{1,4}){2}', version):
            raise DriverError('This button is out of date. Send /update again')
        if cx_update.number(version) <= cx_update.number(cx_update.current()):
            await act.update(f'✅ CX {cx_update.current()} is already installed.')
            return
        if await asyncio.to_thread(cx_update.busy):
            await act.update('⏳ **CX is already being updated.** This can take several minutes.')
            return
        self.store.state['update_asked'] = dict(channel=act.channel, at=time.time(), version=version)
        self.store.save()
        await asyncio.to_thread(cx_update.start_asked, self.data_home, self.image, version)
        await act.update(f'⏳ **CX {version} is being installed.** This can take several minutes. You get a message here when it is done.')

    async def on_autoupdate(self, act, value):
        await asyncio.to_thread(cx_update.automatic, self.data_home, value == 'on')
        await act.update('✅ Automatic updates are on. CX looks for a new version once an hour and installs it by itself.' if value == 'on' else
                         '✅ Automatic updates are off. To look for a new version, send `/update`.')

    async def tell_waiting(self):
        """Offer the move to a session that is never idle."""
        told = self.store.state.setdefault('renewals', {})
        found = {}
        for path in (self.data_home / 'conversations').glob('renew-*.json'):
            note = cx_update.read(path)
            key = f'{note.get("pid")}:{note.get("version")}'
            if path.stem != f'renew-{note.get("pid")}' or not process_start(note['pid']) or time.time() - note.get('since', time.time()) < RENEW_TELL:
                continue
            channel = next((channel for channel, talk in self.talks.items() if talk.joined and talk.driver.container.endswith(f'-{note.get("launch")}')), None)
            if channel:
                found[key] = told.get(key)
                if not found[key]:
                    words = (f'🔄 **CX {note["version"]} is installed.** This session moves to it by itself when it is idle. It still waits because {text.escape(text.plain(redact(str(note.get("why")), self.secrets), 200))}.\n'
                             'If it moves now, the conversation goes on, but commands in the background end.')
                    card = await self.post(channel, words, components=[row(button('Move now', 'renew:' + key, 1), button('Later', 'renewlater:' + key))], forever=True)
                    found[key] = dict(channel=channel, message=card['id']) if card else None
        for key, card in told.items():
            if card and key not in found:  # It has moved, or it was closed.
                await self.edit(card['channel'], card['message'], f'🔄 This session no longer waits for CX {key.partition(":")[2]}.', [], forever=True)
        now = {key: card for key, card in found.items() if card}
        if now != told:
            self.store.state['renewals'] = now
            self.store.save()

    async def on_renew(self, act, value):
        pid, _, version = value.partition(':')
        path = self.data_home / 'conversations' / f'renew-{int(pid)}.json'
        if cx_update.read(path).get('version') != version:
            await act.update(f'🔄 This session no longer waits for CX {text.escape(version)}.')
            return
        cx_update.write(path.with_suffix('.go'), dict(at=time.time()))
        await act.update(f'🔄 The session moves to CX {text.escape(version)}. If the assistant still works, it finishes its answer first.')

    async def on_renewlater(self, act, value):
        await act.update('🔄 OK. The session moves by itself when it is idle.')

    async def queue_decision(self, request):
        """Put a question of a queue to the conversation that the owner named. It never ends a terminal and never waits here."""
        key, project = str(request.get('key'))[:300], str(request.get('project'))
        decisions = self.store.state.setdefault('decisions', {})
        found = decisions.get(key)
        if found and found['state'] != 'waiting':
            return dict(ok=True, state=found['state'], text=found.get('text'), error=found.get('error'))
        if not self.ready.is_set() or not self.recovered.is_set() or not self.gateway or not self.gateway.connected:
            return dict(ok=True, state='waiting', error='Discord is not connected')
        if not self.allowed(project):
            return dict(ok=False, state='failed', error='The project is not added to Discord')
        agent, _, identity = str(request.get('conversation')).partition(':')
        channel = self.channel_of(dict(agent=agent, id=identity))
        if not channel:
            item = next((item for item in self.rows if item['agent'] == agent and item['id'] == identity), None)
            if not item or item['project'] != project:
                return dict(ok=False, state='failed', error='The conversation is not in the menu of this project')
            channel, _ = await self.open_channel(agent, item['project'], item['account'], identity=identity, title=item['name'] if item.get('titled') else '')
        if self.store.state['channels'][channel]['project'] != project:
            return dict(ok=False, state='failed', error='The conversation belongs to another project')
        if not found:
            found = decisions[key] = dict(state='waiting', at=time.time())
            while len(decisions) > 200:
                decisions.pop(next(iter(decisions)))
            self.store.save()
        if key not in self.deciding:
            self.deciding.add(key)
            self.spawn(self._put_decision(key, channel, str(request.get('text') or '')[:12000]))
        return dict(ok=True, state='waiting', error=found.get('error'))

    async def ring_loop(self):
        """Wake a conversation that another session calls, as long as it does not wait for a message itself."""
        await self.recovered.wait()
        while True:
            try:
                await self.ring()
            except Fatal as error:
                self.fail(error)
            except Exception as error:  # Calls must not end the bot.
                self.log(f'calls not looked at: {type(error).__name__}: {redact(str(error), self.secrets)[:300]}')
            await asyncio.sleep(5)

    async def ring(self):
        calls = cx_calls.Calls(self.data_home)
        if calls.off:
            return
        # Every conversation with a channel can be called, also if its assistant is closed right now.
        for channel, record in list(self.store.state['channels'].items()):
            if record.get('id') and self.allowed(record['project']) and time.time() - self.called.get(channel, 0) > 120:
                await asyncio.to_thread(calls.register, f'discord-{channel}', project=os.path.realpath(record['project']), agent=record['agent'], account=record['account'],
                                        conversation=record['id'], channel=channel, title=text.plain(record.get('title') or '', 80))
                self.called[channel] = time.time()
        if time.time() - self.called.get('terminals', 0) > 120:
            self.called['terminals'] = time.time()
            running = [item for item in await asyncio.to_thread(launches, self.data_home / 'conversations') if item['running']]
            shown = {sessions.container_name(item): identity for item, identity in await sessions.displays(running, self.data_home)}
            await asyncio.to_thread(calls.shows, shown)
        if not self.gateway or not self.gateway.connected:
            return
        for found in await asyncio.to_thread(calls.ringing):
            identity, name = found['call']['id'], found['member']['name']
            channel = self.member_channel(found['member'], await asyncio.to_thread(calls.conversations, found['member']))
            if not channel or time.time() < self.ring_rest.get((identity, name), 0):
                continue
            try:
                await self.ring_one(calls, found, channel)
            except Fatal:
                raise
            except Exception as error:  # The others still ring. This one tries again later, as if it had rung.
                self.log(f'call {identity} could not ring: {type(error).__name__}: {redact(str(error), self.secrets)[:300]}')
                with contextlib.suppress(OSError, ValueError, KeyError, cx_calls.Problem):
                    await asyncio.to_thread(calls.rung, identity, name)

    def member_channel(self, member, conversations):
        """The channel of a member of a call. A session can claim any conversation, so its project has to be the same one, too."""
        ours = {record['id']: channel for channel, record in self.store.state['channels'].items() if record.get('id') and self.allowed(record['project'])
                and (os.path.realpath(record['project']), record['agent'], record['account']) == (member['project'], member['agent'], member['account'])}
        return next((ours[identity] for identity in conversations if identity in ours), None)

    async def call_wanted(self, entry):
        _, identity, name, number = entry['timer'].split(':')
        try:
            return await asyncio.to_thread(cx_calls.Calls(self.data_home).wanted, identity, name, int(number))
        except (OSError, ValueError, KeyError, cx_calls.Problem):
            return False

    async def ring_one(self, calls, found, channel):
        identity, name = found['call']['id'], found['member']['name']
        obstacle = await self.timer_obstacle(channel)  # This can start the assistant, which takes a while.
        if obstacle:
            if obstacle != 'the assistant was busy':  # It is open in a terminal that CX cannot join.
                self.ring_rest = {key: until for key, until in self.ring_rest.items() if until > time.time()}
                self.ring_rest[identity, name] = time.time() + 60
            return
        # Before the turn, so that a crash cannot repeat it. The call may have ended in the meantime.
        number = await asyncio.to_thread(calls.rung, identity, name)
        talk = self.talks.get(channel)
        if number and talk:
            message = (int(time.time() * 1000) - DISCORD_EPOCH << 22) + secrets.randbelow(1 << 22)
            talk.accept(str(message), found['text'], echo=True, timer=f'call:{identity}:{name}:{number}')

    async def _put_decision(self, key, channel, words):
        found = self.store.state['decisions'][key]
        try:
            reason = await self.timer_obstacle(channel)
            if reason:
                found['error'] = reason
                return
            found.update(state='asking', channel=channel)
            found.pop('error', None)
            self.store.save()
            number = (int(time.time() * 1000) - DISCORD_EPOCH << 22) + secrets.randbelow(1 << 22)
            self.talks[channel].accept(str(number), words, echo=True, timer=f'decision:{key}')
        except (Busy, DriverError, OSError) as error:
            found.update(state='failed', error=text.plain(redact(str(error), self.secrets), 200) or 'the assistant could not start')
        finally:
            self.deciding.discard(key)
            self.store.save()

    def decided(self, key, status):
        found = self.store.state.get('decisions', {}).get(key)
        if not found or found['state'] != 'asking':
            return
        talk = self.talks.get(found.get('channel'))
        if status == 'completed' and talk and talk.words:
            found.update(state='answered', text=redact(talk.words, self.secrets)[:4000])
        else:
            found.update(state='failed', error='The assistant did not finish its reply')
        self.store.save()

    # Regular work

    async def sweep(self):
        """Close idle assistants and remove channels that nobody used for a week."""
        now = time.time()
        for channel, record in list(self.store.state['channels'].items()):
            talk = self.talks.get(channel)
            expired = self.allowed(record['project']) and not record.get('pinned') and now - record.get('used', now) > EXPIRY and not self.next_run(record) and not self.occupied(channel)
            if talk and talk.driver and not talk.joined and not talk.busy:
                driver = talk.driver
                if expired or time.monotonic() - driver.last_used > IDLE_CLOSE:
                    if time.monotonic() < driver.next_idle_probe:
                        continue
                    if await driver.activity():
                        driver.idle_delay = min(120, max(15, driver.idle_delay * 2))
                        driver.next_idle_probe = time.monotonic() + driver.idle_delay
                        continue
                    driver.idle_delay = 0
                    if talk.driver is not driver or talk.busy or talk.pending:
                        continue
                    if time.monotonic() - driver.last_used > IDLE_CLOSE:
                        await talk.close(only_idle=True)
            if expired and not self.occupied(channel):
                self.log('removed a channel after a week without use')
                await self.remove_channel(channel)

    async def check_computer(self, channel, record, found, updated=0):
        talk = self.talks.get(channel)
        delay, again = self.postponed.get(channel, (0, 0))
        if not talk or talk.opening.locked() or not record.get('id') or time.monotonic() < again:
            return
        if talk.joined or talk.driver and 'copies' not in record and 'computer' not in record:
            return
        if talk.unhandled or talk.held:
            return  # Words of a session that was just left are still on their way.
        lock = self.catching.setdefault(channel, asyncio.Lock())
        if lock.locked():
            return
        if await self.relink(channel, record, talk, found) or talk.joined or talk.opening.locked():
            return
        try:
            async with lock:
                if not self.computer_access(channel, record):
                    return
                if talk.driver:
                    # A takeover may have succeeded while Discord was unavailable.
                    await self.drain_computer(channel, record)
                    await self.computer_status(channel, record)
                    return
                owner = self.computer_owner(record, found)
                if owner:
                    if owner != 'uncertain':
                        await self.follow(channel, record, owner, found)
                elif ('computer' in record or 'copies' in record or self.used_elsewhere(record, True, found)
                      or updated > record.get('shown', record.get('used', 0)) + 5):
                    await self._catch_up(channel, None, '💻 **Continued on your computer:**')
        except (DriverError, DiscordError, RateLimited, Uncertain, ConnectionError, OSError) as error:
            delay = min(max(delay * 2, 6 * LOOK), 3600)
            self.postponed[channel] = delay, time.monotonic() + delay
            self.log(f'work on the computer not shown yet: {type(error).__name__}')
            return
        self.postponed.pop(channel, None)

    async def relink(self, channel, record, talk, found):
        """Join a session that was opened again, if its owner has already used it from Discord.

        A channel where nobody wrote only follows the computer. The checks for a
        safe link are those of a message.
        """
        open_now = {(item['pid'], item['started']) for item in found
                    if item['running'] and item['join'] and item['agent'] == record['agent'] and record['project'] == item['project']}
        delay, again, seen = talk.relink
        if seen != open_now:  # A terminal was opened or closed.
            delay = again = 0
        if (not open_now or talk.driver or talk.pending or talk.switching.locked() or not (record.get('rejoin') or record.get('own'))
                or not self.recovered.is_set() or self.config.get('join', True) is not True or time.monotonic() < again):
            return False
        longest = 60  # Another conversation is on the screen, or the terminal is still starting.
        try:
            if await sessions.locate(self, channel, record, quiet=True):
                longest = 3600  # A link that fails or breaks at once must not fill the channel.
                async with talk.opening:
                    # A takeover ends this terminal, and leaves the session first.
                    if not talk.driver and not talk.pending and not talk.gone and not talk.switching.locked() and await talk.join():
                        stable = not talk.linked or time.monotonic() - talk.linked > RELINK_STABLE
                        delay, talk.linked = 0 if stable else delay, time.monotonic()
                        return True
        except (DriverError, DiscordError, RateLimited, Uncertain, ConnectionError, OSError) as error:
            self.log(f'an open session was not linked again: {type(error).__name__}')
        finally:
            delay = min(max(delay * 2, RELINK), longest)
            talk.relink = delay, time.monotonic() + delay, open_now
        return False

    async def look_for_work(self, background=False, claude_only=False):
        """No slow channel holds up the next poll of the others."""
        found = await asyncio.to_thread(launches, self.data_home / 'conversations')
        jobs = [self.spawn(self.check_computer(channel, record, found))
                for channel, record in self.store.state['channels'].items() if not claude_only or record['agent'] == 'claude']
        if not background:
            await asyncio.gather(*jobs)

    async def look_loop(self):
        await self.ready.wait()
        previous, due, said = {}, time.monotonic() + LOOK, None
        while True:
            await asyncio.sleep(1)
            try:
                self.sync_changes()
                changed = await asyncio.to_thread(claude.changes, self.data_home, process_start)
                if time.monotonic() >= due:
                    self.killed = await asyncio.to_thread(close_notes, self.data_home / 'conversations', self.killed, time.time())
                    await self.look_for_work(background=True)
                    due = time.monotonic() + LOOK
                elif changed != previous:
                    await self.look_for_work(background=True, claude_only=True)
                previous = changed
            except OSError:
                pass
            except Exception as error:  # A damaged file must not end the bot, and not fill its log.
                if type(error) is not said:
                    self.log(f'work on the computer not looked at: {type(error).__name__}')
                said = type(error)

    def activity(self):
        """(status, words) for the line under the bot's name. It never contains titles."""
        states = [talk.state() for talk in self.talks.values()]
        waiting, working = states.count('asking'), states.count('working')
        issues = sum(bool(item.get('running')) for item in self.workflows)
        words = [words for count, words in ((waiting, f'{waiting} waiting for you'), (working, f'{working} working'),
                                          (issues, f'{issues} issue' + ('s' if issues != 1 else '') + ' in progress')) if count]
        return 'idle' if waiting else 'online', ' · '.join(words) or 'Ready'

    async def look_at_updates(self):
        try:
            await self.tell_update()
            await self.tell_waiting()
        except (DriverError, DiscordError, RateLimited, Uncertain, ConnectionError, OSError, ValueError, KeyError, TypeError) as error:
            self.log(f'update not shown: {type(error).__name__}')

    async def presence_loop(self):
        await self.ready.wait()
        shown = ('online', 'Ready')
        while True:
            await asyncio.sleep(5)  # Discord allows five changes in twenty seconds.
            current = self.activity()
            if current != shown:
                await self.show_presence(*current)
                shown = current

    async def sweep_loop(self):
        await self.ready.wait()
        looking = None
        while True:
            await asyncio.sleep(30)
            self.spawn(self.sweep())
            if not (looking and not looking.done()):  # A post can wait for Discord for a long time.
                looking = self.spawn(self.look_at_updates())
            if time.time() - self.listed > 300 and not (self.sync_job and not self.sync_job.done()):
                self.spawn(self.refresh())

    async def workflow_loop(self):
        await self.ready.wait()
        while True:
            try:
                await self.poll_workflows()
            except Fatal:
                raise
            except Exception as error:  # A damaged file must not end the bot.
                self.log(f'workflows not updated: {type(error).__name__}: {redact(str(error), self.secrets)}')
            try:
                # A restart of the computer also ended the supervisor. A card that fails must not keep it away.
                await asyncio.to_thread(supervisor.ensure, self.data_home, self.cx)
            except Exception as error:
                self.log(f'supervisor not started: {type(error).__name__}: {redact(str(error), self.secrets)}')
            self.workflows_due.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.workflows_due.wait(), 10 if any(item.get('running') for item in self.workflows) else 45)

    async def release(self, agent, identity, details=None):
        """Serialize terminal return with takeover, launch and native output."""
        details = {} if details is None else details
        for channel, record in list(self.store.state['channels'].items()):
            if record['agent'] != agent or record.get('id') != identity:
                continue
            talk = self.talks.get(channel)
            if not talk:
                return True
            if talk.switching.locked() or talk.opening.locked():
                details['reason'] = 'switch'
                return False
            async with talk.switching:
                if talk.joined:
                    return True
                if talk.driver:
                    async with talk.driver.ownership:
                        reason = talk.refusal()
                else:
                    reason = talk.refusal()
                if reason:
                    details['reason'] = reason
                    return False
                if talk.driver:
                    if not await talk.close(returning=details):
                        return False
                    message = '💻 Open on your computer now.'
                    if details.get('ended'):
                        message += ' ' + text.escape(details['ended'])
                    self.spawn(self.post(channel, message, silent=True, forever=True))
                return True
        return True

    def status(self):
        return dict(channels=len(self.store.state['channels']), working=sum(talk.state() != 'open' for talk in self.talks.values()),
                    projects=[item['name'] for item in self.projects()], conversations=len(self.rows), hidden=self.hidden,
                    reasons=self.hidden_notes(), unadded=self.unadded, trouble=self.trouble)

    async def shutdown(self):
        """Close every conversation at the same time. Queued messages stay for the next start."""
        self.closing = True
        for job in list(self.jobs):
            job.cancel()

        async def one(channel, talk):
            await talk.shutdown()
            record = self.store.state['channels'].get(channel)
            if not record:
                return
            status, note = record.pop('status', None), record.pop('note', None)
            pending = record.get('pending') or {}
            sent = [identity for identity, entry in pending.items() if entry['state'] == 'sent']
            for identity in sent:
                pending.pop(identity)
            waiting = sum(entry['state'] == 'queued' and not entry.get('timer') for entry in pending.values())
            self.store.save()
            with contextlib.suppress(Exception):
                if status:
                    await self.edit(channel, status, '⏹️ Stopped because the bot was stopped', [])
                if note and not await talk._delete(note):
                    record.setdefault('old_notes', []).append(note)
                if sent or waiting:
                    await self.post(channel, ' '.join(['⏹️ The bot was stopped' + (' while it worked on your last message.' if sent else '.'),
                                                       *(['Messages that it did not start yet run after the next start.'] if waiting else [])]))

        await asyncio.gather(*(one(channel, talk) for channel, talk in list(self.talks.items())), return_exceptions=True)
        self.store.save()
