"""Look after a queue of issues without an open conversation.

A batch already knows dependencies, places and merges. The supervisor adds what
a batch cannot do alone: notice that nothing moves, answer under rules that the
owner approved, recover once where CX can prove that this is safe, start a batch
again after a crash, and make sure that a notice arrives. It uses the same `cx`
commands as the owner and never touches a worker, a commit or GitHub itself.
"""
import calendar
import contextlib
import fcntl
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import tomllib
from pathlib import Path

from cx_workflows import UUID, display_text

SCHEMA = 1
INTERVAL = 60                # Seconds between two looks. A standstill has to be noticed within five minutes
RETRY = 30                   # After a look that failed
FOLLOW_UP = 600              # How soon something has to move after an action
QUIET = 5400                 # Work without a new step for this long is reported once. It is never ended
REMINDERS = (3600, 4 * 3600, 12 * 3600, 24 * 3600)
STALE = 180                  # Without a sign of life for this long, the supervisor counts as gone
MOST_EVENTS = 5 * 1024 * 1024
FINAL = ('completed', 'cancelled', 'failed')
MOVING = ('working', 'checking', 'waiting', 'queued')


class Problem(Exception):
    pass


def digest(*values):
    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()[:16]


def stamp(at):
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(at)) if at else None


def words(value, limit=600):
    return display_text(' '.join(str(value or '').split()), limit)


# What the owner allows

def read_policy(path=None):
    """A copy is saved with the queue. A later change of the file changes nothing."""
    value = {}
    if path:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            data = os.read(fd, 65537)
        finally:
            os.close(fd)
        if len(data) > 65536:
            raise Problem('The policy is larger than 64 KiB')
        try:
            value = tomllib.loads(data.decode())
        except ValueError as error:
            raise Problem(f'The policy is no valid TOML: {error}') from None
    unknown = set(value) - {'answers', 'questions', 'conversation', 'recover', 'resume', 'clean', 'remind'}
    if unknown:
        raise Problem('Unknown policy setting: ' + ', '.join(sorted(unknown)))
    policy = dict(questions='owner', conversation=None, recover=True, resume=True, clean=True, remind=True, answers=[])
    for key in ('recover', 'resume', 'clean', 'remind'):
        if not isinstance(value.get(key, True), bool):
            raise Problem(f'Policy setting {key} must be true or false')
        policy[key] = value.get(key, True)
    policy['questions'] = value.get('questions', 'owner')
    if policy['questions'] not in ('owner', 'assistant'):
        raise Problem('Policy setting questions must be "owner" or "assistant"')
    given = value.get('conversation')
    if given is not None and (not isinstance(given, str) or not re.fullmatch(r'(codex|claude):' + UUID.pattern.strip('^$'), given)):
        raise Problem('Policy setting conversation must be "codex:ID" or "claude:ID"')
    policy['conversation'] = given
    if policy['questions'] == 'assistant' and not given:
        raise Problem('To let an assistant decide, name its conversation, for example conversation = "codex:ID"')
    rules = value.get('answers', [])
    if not isinstance(rules, list) or len(rules) > 50:
        raise Problem('Policy setting answers must be a list of at most 50 rules')
    for number, rule in enumerate(rules, 1):
        if not isinstance(rule, dict) or set(rule) != {'match', 'answer'} or not all(isinstance(item, str) and item.strip() for item in rule.values()):
            raise Problem(f'Answer rule {number} needs match and answer')
        if len(rule['answer']) > 2000 or len(rule['match']) > 500:
            raise Problem(f'Answer rule {number} is too long')
        try:
            if re.compile(rule['match'], re.I).search(''):
                raise Problem(f'Answer rule {number} matches every question')
        except re.error as error:
            raise Problem(f'Answer rule {number} has no valid pattern: {error}') from None
        policy['answers'].append(dict(match=rule['match'], answer=rule['answer']))
    return policy


# Storage

class Store:
    """One private record per queue. Only the supervisor process writes to a running one, under a lock."""

    def __init__(self, data_home):
        self.root = Path(data_home) / 'supervisor'
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid() or self.root.stat().st_mode & 0o077:
            raise Problem(f'Expected a private directory: {self.root}')

    def write(self, name, value):
        temporary = self.root / f'.{name}.{os.getpid()}'
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as target:
            json.dump(value, target, ensure_ascii=False, indent=1)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, self.root / name)

    def read(self, name):
        fd = os.open(self.root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as source:
            return json.loads(source.read(32 * 1024 * 1024))

    @contextlib.contextmanager
    def editing(self, identity):
        """A command of the owner and the running supervisor must not overwrite each other."""
        with open(self.root / f'{identity}.lock', 'a') as lock:
            os.chmod(lock.name, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def queues(self):
        found = {}
        for file in self.root.glob('*.json'):
            if UUID.fullmatch(file.stem):
                try:
                    found[file.stem] = self.read(file.name)
                except (OSError, ValueError):
                    found[file.stem] = None  # One damaged record must not stop the others.
        return found

    def find(self, prefix):
        names = [file.stem for file in self.root.glob('*.json') if UUID.fullmatch(file.stem) and file.stem.startswith(prefix)]
        if len(prefix) < 8 or len(names) != 1:
            raise Problem('Expected one supervised queue. List them with cx workflows supervision-status')
        return names[0]

    def event(self, queue, kind, **details):
        queue['sequence'] = queue.get('sequence', 0) + 1
        file = self.root / f'{queue["id"]}.events.jsonl'
        with contextlib.suppress(FileNotFoundError):
            if file.stat().st_size > MOST_EVENTS:
                os.replace(file, file.with_suffix('.1.jsonl'))
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a') as target:
            target.write(json.dumps(dict(id=queue['sequence'], at=stamp(time.time()), kind=kind, **details), ensure_ascii=False) + '\n')

    def running(self):
        """Whether a supervisor process holds the lock."""
        with open(self.root / 'service.lock', 'a') as lock:
            os.chmod(lock.name, 0o600)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False


# One look

def classify(row, outcome=None):
    """What an issue does now, and whether it can go on by itself."""
    if not row:
        return dict(pending='pending', skipped='skipped', merged='done', failed='failed', cancelled='cancelled', stopped='stopped').get(outcome, 'unreadable')
    state = row['state']
    if state == 'completed' or outcome == 'merged' and state not in ('blocked', 'needs-recovery'):
        return 'done'
    if state in FINAL:
        return state
    command = row.get('nextCommand') or ''
    if ' recover ' in command:
        return 'recovery'
    if ' issues --resume ' in command or row.get('resume') and not row.get('running') and state != 'blocked' and not row.get('queued'):
        return 'stopped'
    if state in ('needs-recovery', 'interrupted') or outcome == 'needs-recovery':
        return 'recovery'
    if state == 'blocked':
        return 'question'
    if row.get('queued'):
        return 'queued'
    if state == 'stopped':
        return 'stopped'
    if state == 'waiting-for-user':
        return 'owner'
    if state == 'paused':
        return 'run-limit' if row.get('runLimit') else 'paused'
    if state == 'waiting':
        return 'waiting'
    if row.get('running') or state in ('ready', 'running', 'initializing'):
        return 'checking' if row.get('checking') else 'working'
    return 'unreadable'


class Queue:
    """Decisions for one queue. `cx` runs a command, `tell` hands something to the bot."""

    def __init__(self, store, record, cx, tell, now=time.time, log=print):
        self.store, self.record, self.cx, self.tell, self.now, self.log = store, record, cx, tell, now, log

    def name(self, item):
        return f'#{item["issue"]}' if item.get('issue') else words(item.get('task') or item['id'][:8], 60)

    def save(self):
        """Before a command that changes something, so that a crash cannot hide it."""
        self.store.write(f'{self.record["id"]}.json', self.record)

    def command(self, *arguments, given=None, timeout=300):
        code, output, errors = self.cx(*arguments, given=given, timeout=timeout)
        if code:
            raise Problem(words((errors.strip() or output.strip() or 'no output').split('\n')[-1].removeprefix('cx: ')))
        return output

    def rows(self):
        """Every issue of the queue with its saved state. A part that cannot be read is named, and the rest stays visible."""
        record = self.record
        listed = json.loads(self.command('workflows', 'list', record['project'], '--json'))
        found = {row['id']: row for row in listed if isinstance(row, dict) and UUID.fullmatch(str(row.get('id')))}
        items = []
        if record['kind'] == 'batch':
            batch = json.loads(self.command('workflows', 'list', record['project'], '--batch', record['id'], '--json'))
            record.update(batch=batch['saved'], alive=batch['alive'])
            for item in batch['issues']:
                identity = item.get('workflowId')
                row = found.get(identity)
                if identity and not row and item['outcome'] not in ('cancelled', 'merged'):
                    items.append(dict(key=str(item['issue']), id=identity, issue=item['issue'], state='unreadable', row=None, reason='Its saved state cannot be read'))
                    continue
                state, reason = classify(row, item['outcome']), words(item.get('reason'))
                if state == 'pending' and not reason:
                    reason = 'waits until the computer is less busy' if batch['saved'] == 'waiting-load' else 'waits for a free place'
                items.append(dict(key=str(item['issue']), id=identity, issue=item['issue'], row=row, state=state, reason=reason))
        else:
            for identity in record['workflows']:
                row = found.get(identity)
                task = re.fullmatch(r'issue-(\d+)', (row or {}).get('task') or '')
                items.append(dict(key=identity, id=identity, issue=int(task[1]) if task else None, task=(row or {}).get('task'), row=row, state=classify(row),
                                  reason='' if row else 'Its saved state cannot be read'))
        return items

    def look(self):
        """Observe, then act. Return the time of the next look."""
        record, now = self.record, self.now()
        clocks = record.setdefault('clocks', {})
        clocks['attempt'] = now
        try:
            items = self.rows()
        except (Problem, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
            clocks['failures'] = clocks.get('failures', 0) + 1
            clocks['error'] = words(error)
            self.store.event(record, 'look', ok=False, failures=clocks['failures'], error=clocks['error'])
            last = clocks.get('success') or record['created']
            if now - last >= 300:
                self.incident('monitor', f'monitor:{clocks.get("success")}', f'CX cannot read the state of this queue since {stamp(last)}: {clocks["error"]}', owner=True)
            clocks['next'] = now + RETRY
            self.deliver()
            return clocks['next']
        if clocks.get('failures'):
            self.store.event(record, 'look', ok=True, after=clocks['failures'])
        clocks.update(success=now, failures=0, error=None)
        self.close('monitor', 'The state can be read again')
        self.observe(items, now)
        if not self.finished(items):
            self.follow_up(items, now)
            for item in items:
                try:
                    self.handle(item, now)
                except (Problem, OSError, ValueError, subprocess.SubprocessError) as error:
                    self.store.event(record, 'error', issue=item['issue'], error=words(error))
            self.handle_batch(items, now)
            self.standstill(items, now)
        self.deliver()
        clocks['next'] = now + record.get('interval', INTERVAL)
        return clocks['next']

    def observe(self, items, now):
        record, saved = self.record, self.record.setdefault('items', {})
        for item in items:
            entry = saved.setdefault(item['key'], dict(progress=now, since=now, failures=0))
            mark = digest(item['id'], item['state'], (item['row'] or {}).get('progress'))
            if item['state'] == 'unreadable':
                entry['failures'] = entry.get('failures', 0) + 1
            else:
                entry.update(failures=0, seen=now)
                if entry.get('mark') != mark:
                    if 'mark' in entry:
                        self.store.event(record, 'progress', issue=item['issue'], workflow=item['id'], state=item['state'], before=entry.get('state'))
                    entry.update(mark=mark, progress=now, quiet=False)
                    record['clocks']['progress'] = now
            if entry.get('state') != item['state']:
                entry['since'] = now
            row = item['row'] or {}
            entry.update(state=item['state'], reason=item['reason'] or words(row.get('waitReason')), workflow=item['id'], issue=item['issue'],
                         phase=row.get('phase'), worker=row.get('worker'), workerId=row.get('workerId'), revision=row.get('revision'), baseHead=row.get('baseHead'),
                         candidateHead=row.get('candidateHead'), question=row.get('question'), nextCommand=row.get('nextCommand'), pr=row.get('pr'))
            item['entry'] = entry
            if item['state'] == 'unreadable' and entry['failures'] == 5:
                self.incident('unreadable', f'{item["key"]}:unreadable:{entry["seen"] if "seen" in entry else 0}', f'{self.name(item)}: its saved state cannot be read. The other issues go on.', item, owner=True)
            if item['state'] in ('working', 'checking', 'waiting') and now - entry['progress'] > QUIET and not entry.get('quiet'):
                entry['quiet'] = True
                doing = dict(working='works on the same step', checking='runs the same check', waiting='waits' + (f' for {entry["reason"]}' if entry['reason'] else ''))[item['state']]
                self.incident('quiet', f'{item["key"]}:quiet:{entry["mark"]}', f'{self.name(item)} {doing} for {int(now - entry["progress"]) // 60} minutes. CX does not end it.', item, owner=True)

    # Incidents

    def open(self, kind=None):
        return [item for item in self.record.setdefault('incidents', []) if not item.get('closed') and kind in (None, item['kind'])]

    def incident(self, kind, key, summary, item=None, owner=False, **details):
        """The same trigger opens one incident, however often it is seen."""
        for known in self.record.setdefault('incidents', []):
            if known['key'] == key:
                return known
        made = dict(key=key, kind=kind, opened=self.now(), summary=summary, issue=item and item['issue'], workflow=item and item['id'], actions=[], **details)
        self.record['incidents'].append(made)
        del self.record['incidents'][:-200]
        self.store.event(self.record, 'incident', key=key, incident=kind, issue=made['issue'], workflow=made['workflow'], summary=summary)
        if owner:
            self.notify(made, summary)
        return made

    def act(self, incident, what, authority, result, ok=True):
        now = self.now()
        incident['actions'].append(dict(at=now, what=what, authority=authority, result=words(result), ok=ok))
        incident['due'] = now + FOLLOW_UP if ok else None
        self.store.event(self.record, 'action', key=incident['key'], issue=incident['issue'], workflow=incident['workflow'], what=what, authority=authority, ok=ok, result=words(result))

    def close(self, kind, result, key=None):
        for item in self.open(kind):
            if key in (None, item['key']):
                item.update(closed=self.now(), result=result, due=None)
                item.pop('notice', None)
                self.store.event(self.record, 'closed', key=item['key'], issue=item['issue'], result=result)

    def notify(self, incident, text, question=None):
        """Queue a notice for the owner. It counts as delivered only with the ID of its message."""
        incident['notice'] = dict(text=words(text, 1500), question=question, created=self.now(), delivered=None, message=None, attempts=0, reminded=0)

    def deliver(self):
        for incident in self.open():
            notice = incident.get('notice')
            if not notice or notice['delivered']:
                continue
            notice['attempts'] += 1
            answer = self.tell('notice', key=incident['key'] + f':{notice["reminded"]}', project=self.record['project'], queue=self.record['id'], text=notice['text'],
                               workflow=incident['workflow'], question=notice['question'], reminder=bool(notice['reminded']))
            if answer and answer.get('ok') and answer.get('message'):
                notice.update(delivered=self.now(), message=str(answer['message']), error=None)
                self.store.event(self.record, 'delivered', key=incident['key'], message=notice['message'])
            else:
                notice['error'] = 'The Discord bot is not running' if answer is None else words((answer or {}).get('error') or 'The bot could not post it')
        if self.record['policy']['remind']:
            # A standstill names everything that is open. One reminder is enough for all of it.
            told = [incident for incident in self.open() if incident.get('notice') and incident['kind'] != 'quiet']
            for incident in [item for item in told if item['kind'] == 'standstill'] or told:
                notice = incident['notice']
                if not notice['delivered']:
                    continue
                if self.now() - notice['delivered'] >= REMINDERS[min(notice['reminded'], len(REMINDERS) - 1)]:
                    notice.update(reminded=notice['reminded'] + 1, delivered=None, message=None)

    # Decisions

    def follow_up(self, items, now):
        """An accepted command proves nothing. Something has to move afterwards."""
        states = {item['key']: item for item in items}
        for incident in self.open():
            key = incident['key'].split(':')[0]
            item = states.get(key)
            trigger = dict(question='question', recovery='recovery', limit='run-limit', unreadable='unreadable').get(incident['kind'])
            if incident['kind'] == 'quiet':
                if not item or item['entry']['mark'] != incident['key'].split(':')[-1]:
                    self.close('quiet', 'It moved on', incident['key'])
                continue
            if item and trigger:
                current = incident['kind'] == 'question' and (item['entry'].get('question') or {}).get('id') == incident['key'].split(':')[-1]
                moved = item['state'] != trigger or incident['kind'] == 'question' and not current
                # A state in between is not enough: the issue has to work, wait for something real, or be finished.
                if moved and (item['state'] in ('working', 'checking', 'waiting', 'done', 'question', 'cancelled', 'failed') or not incident['actions']):
                    self.close(incident['kind'], 'It goes on' if item['state'] in MOVING else f'Now: {item["state"]}', incident['key'])
                    continue
            if incident.get('due') and now >= incident['due']:
                last = incident['actions'][-1]
                incident.update(due=None, escalated=now)
                self.store.event(self.record, 'no-effect', key=incident['key'], issue=incident['issue'], what=last['what'])
                self.notify(incident, f'{incident["summary"]} CX did this: {last["what"]}. The command was accepted, but nothing has moved for {FOLLOW_UP // 60} minutes. Please look at it.')

    def handle(self, item, now):
        if item['state'] == 'question':
            self.handle_question(item, now)
        elif item['state'] == 'recovery':
            self.handle_recovery(item, now)
        elif item['state'] in ('owner', 'paused', 'run-limit'):
            why = {'owner': 'waits for you', 'paused': 'is paused', 'run-limit': 'reached its time limit for one run'}[item['state']]
            command = f'cx workflows issues --resume {self.record["id"]} --authorize --background' if self.record['kind'] == 'batch' else f'cx workflows resume {item["id"]}'
            self.incident('limit' if item['state'] == 'run-limit' else 'owner', f'{item["key"]}:{item["state"]}:{item["entry"]["mark"]}', f'{self.name(item)} {why}. To continue, run {command}.', item, owner=True)

    def handle_question(self, item, now):
        question, policy = item['row'].get('question'), self.record['policy']
        if not question:
            return
        key = f'{item["key"]}:question:{question["id"]}'
        if any(known['key'] == key for known in self.record.get('incidents', [])):
            incident = self.incident('question', key, '')
            if not incident.get('asking') or incident['asking']['over']:
                return
        else:
            incident = self.incident('question', key, f'{self.name(item)} asks: {words(question["text"], 1000)}', item)
        if question['answerable']:
            for number, rule in enumerate(policy['answers'], 1):
                if not re.search(rule['match'], question['text'], re.I):
                    continue
                used = item['entry'].setdefault('rules', {})
                if used.get(str(number), 0) >= 2:
                    break  # The same rule did not settle it twice. It is a decision for the owner.
                used[str(number)] = used.get(str(number), 0) + 1
                self.answer(item, incident, question, rule['answer'], f'policy, answer rule {number}')
                return
            if policy['questions'] == 'assistant' and self.ask_assistant(item, incident, question, now):
                return
        self.notify(incident, incident['summary'], question=question['id'])

    def answer(self, item, incident, question, text, authority):
        self.save()
        self.clean(item, incident)
        try:
            result = json.loads(self.command('workflows', 'answer', item['id'], self.record['project'], '--question', question['id'], '--text-stdin', '--authorize', given=text).strip().split('\n')[-1])
        except (Problem, ValueError, subprocess.SubprocessError) as error:
            self.act(incident, 'answer: ' + words(text, 300), authority, error, ok=False)
            self.notify(incident, f'{incident["summary"]} CX could not give the answer of your rule: {words(error, 300)}', question=question['id'])
            return
        self.act(incident, 'answer: ' + words(text, 300), authority, 'accepted' + (', waits for a place' if result.get('queued') else ''))
        if result.get('queued'):
            incident['due'] = None  # The scheduler starts it when another issue ends.
        elif result.get('next'):
            incident['due'] = None
            self.notify(incident, f'{incident["summary"]} CX gave the answer, but its batch does not run. To continue: {result["next"]}')

    def ask_assistant(self, item, incident, question, now):
        """Hand one decision to the named conversation. CX applies the answer, not the assistant."""
        asking = incident.get('asking')
        if asking and asking.get('over'):
            return False
        reply = self.tell('decide', key=incident['key'], conversation=self.record['policy']['conversation'], project=self.record['project'], text=(
            f'CX looks after a queue of issues, and {self.name(item)} has stopped with a question. The owner allowed you to decide questions like this. '
            'This is no approval for anything else: not for a larger scope, sensitive files, higher limits, missing dependencies or releases.\n\n'
            f'Question: {question["text"]}\n\nLook at the issue and the repository if you need to, and change nothing. Reply with one line that starts with '
            '"ANSWER: " and holds your decision for the workers, or with "OWNER: " and the reason if only the owner can decide.'))
        if not asking:
            incident['asking'] = asking = dict(at=now, over=False)
            self.store.event(self.record, 'asked', key=incident['key'], issue=item['issue'], conversation=self.record['policy']['conversation'])
        state = (reply or {}).get('state')
        if state == 'answered':
            asking['over'] = True
            line = next((line.strip() for line in str(reply.get('text') or '').split('\n') if re.match(r'\s*(ANSWER|OWNER):', line)), '')
            if line.startswith('ANSWER:') and line[7:].strip():
                self.answer(item, incident, question, words(line[7:], 2000), 'policy, decision of the assistant')
                return True
            self.store.event(self.record, 'declined', key=incident['key'], reason=words(line[6:] or 'no decision'))
            return False
        if state == 'failed' or now - asking['at'] > 1800:
            asking['over'] = True
            self.store.event(self.record, 'declined', key=incident['key'], reason=words((reply or {}).get('error') or 'no answer in time'))
            return False
        return True  # Still asking. The next look comes back to it.

    def clean(self, item, incident):
        """Stop what a finished step left running, before the work goes on."""
        if not self.record['policy']['clean'] or not item['id']:
            return True
        try:
            found = json.loads(self.command('workflows', 'leftovers', item['id'], self.record['project']))
            if not found.get('found'):
                return True
            result = json.loads(self.command('workflows', 'leftovers', item['id'], self.record['project'], '--stop', '--authorize'))
        except (Problem, ValueError, subprocess.SubprocessError) as error:
            self.store.event(self.record, 'leftovers', issue=item['issue'], error=words(error))
            return False
        names = ', '.join(sorted({words(row.get('name'), 40) for row in result.get('processes', [])}))
        self.store.event(self.record, 'leftovers', issue=item['issue'], workflow=item['id'], stopped=result.get('stopped'), remaining=result.get('remaining'), names=names)
        return not result.get('remaining')

    def handle_recovery(self, item, now):
        row, policy = item['row'], self.record['policy']
        key = f'{item["key"]}:recovery:{row["progress"]}'
        if any(known['key'] == key for known in self.record.get('incidents', [])):
            return
        incident = self.incident('recovery', key, f'{self.name(item)} was interrupted.', item)
        command = row.get('nextCommand') or f'cx workflows recover {item["id"]} --reconciled'
        if not policy['recover'] or '--abandon-native' in command or '--container-gone' in command:
            self.notify(incident, f'{incident["summary"]} To continue, inspect it and run: {command}')
            return
        self.save()
        # CX checks the processes, the worktree and GitHub itself, and refuses if anything is uncertain.
        for options in ([], ['--stop-leftovers']):
            try:
                self.command('workflows', 'recover', item['id'], self.record['project'], '--reconciled', *options)
            except (Problem, subprocess.SubprocessError) as error:
                if not options and policy['clean'] and '--stop-leftovers' in str(error):
                    continue
                self.act(incident, 'recover', 'policy, recover', error, ok=False)
                self.notify(incident, f'{incident["summary"]} CX could not recover it by itself: {words(error, 400)} Inspect it and run: {command}')
                return
            self.act(incident, ' '.join(['recover', *options]), 'policy, recover', 'accepted')
            return

    def handle_batch(self, items, now):
        """Start a batch again that ended without finishing, for example with the computer."""
        record = self.record
        if record['kind'] != 'batch':
            return
        if record['alive'] or record['batch'] in ('finished', 'cancelled'):
            self.close('batch', 'The batch runs' if record['alive'] else f'The batch is {record["batch"]}')
            return
        busy = {incident['key'].split(':')[0] for incident in self.open('recovery') if incident.get('due')}
        if any(item['state'] == 'recovery' and item['key'] in busy for item in items):
            return  # First the issue, then its batch.
        if not any(item['state'] in ('stopped', 'pending', 'queued') for item in items):
            return
        # One attempt for each state of the queue. The next one needs progress.
        mark = digest(sorted((item['key'], item['entry']['mark']) for item in items))
        if any(known['key'] == f'batch:{mark}' for known in record.get('incidents', [])):
            return
        self.close('batch', 'The state changed')
        command = f'cx workflows issues --resume {record["id"]} --authorize --background'
        incident = self.incident('batch', f'batch:{mark}', 'The batch does not run any more.')
        if not record['policy']['resume']:
            self.notify(incident, f'{incident["summary"]} To continue, run {command}')
            return
        self.save()
        try:
            self.command('workflows', 'issues', '--resume', record['id'], '--project', record['project'], '--authorize', '--background')
        except (Problem, subprocess.SubprocessError) as error:
            self.act(incident, 'resume the batch', 'policy, resume', error, ok=False)
            self.notify(incident, f'{incident["summary"]} CX could not start it again: {words(error, 400)} To continue, run {command}')
            return
        self.act(incident, 'resume the batch', 'policy, resume', 'accepted')

    def standstill(self, items, now):
        """Name everything that holds up the queue as soon as nothing moves any more."""
        unfinished = [item for item in items if item['state'] not in ('done', 'cancelled', 'failed', 'skipped')]
        acting = [incident for incident in self.open() if incident.get('due') or incident.get('asking') and not incident['asking']['over']]
        if not unfinished or acting or any(item['state'] in MOVING or item['state'] == 'pending' and self.record.get('alive') for item in unfinished):
            self.close('standstill', 'Work goes on')
            return
        reasons, known_already = [], 0
        for item in unfinished:
            incident = next((known for known in self.open() if known.get('issue') == item['issue'] and known.get('workflow') == item['id'] and known['kind'] in ('question', 'recovery', 'owner', 'limit')), None)
            reason = dict(question='has a question', recovery='was interrupted', pending='waits' if not item['reason'] else item['reason'], stopped='waits for its batch',
                          paused='is paused', owner='waits for you', unreadable='cannot be read', **{'run-limit': 'reached its time limit'})[item['state']]
            known_already += bool(incident and incident.get('notice'))
            if incident and incident['actions'] and not incident['actions'][-1]['ok']:
                reason += ' (' + words(incident['actions'][-1]['result'], 160) + ')'
            reasons.append(f'{self.name(item)} {reason}')
        later = [self.name(item) for item in items if item['state'] == 'skipped']
        if later:
            reasons.append(', '.join(later[:20]) + (' waits' if len(later) == 1 else ' wait') + ' for one of them')
        key = 'standstill:' + digest(sorted((item['key'], item['state'], item['entry']['mark']) for item in unfinished))
        for known in self.open('standstill'):
            if known['key'] != key:
                self.close('standstill', 'The reasons changed', known['key'])
        # With a single reason, its own notice says it all.
        self.incident('standstill', key, 'Nothing moves in this queue. ' + '. '.join(reasons[:20]) + '.', owner=not (len(reasons) == known_already == 1))

    def finished(self, items):
        if not items or any(item['state'] not in ('done', 'cancelled', 'failed', 'skipped') for item in items) or self.record.get('alive'):
            return False
        for incident in self.open():
            incident.update(closed=self.now(), result='The queue ended', due=None)
        count = lambda state: sum(item['state'] == state for item in items)
        parts = [f'{count(state)} {label}' for state, label in (('done', 'done'), ('failed', 'failed'), ('cancelled', 'cancelled'), ('skipped', 'left out')) if count(state)]
        left = [f'{self.name(item)}: {item["reason"] or item["state"]}' for item in items if item['state'] != 'done']
        made = self.incident('finished', 'finished', 'The queue has ended: ' + ', '.join(parts) + '.' + (' ' + '. '.join(left[:20]) + '.' if left else ''), owner=True)
        if made.get('notice') and made['notice']['delivered'] or self.now() - made['opened'] > 86400:
            made.update(closed=self.now(), result='Told')
            self.record['active'] = False
            self.store.event(self.record, 'ended', summary=made['summary'])
        return True


# The service

def socket_call(root, request, timeout=60):
    """Ask the Discord bot. None means that it does not run."""
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        fd = None
        try:
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            client.connect(f'/proc/self/fd/{fd}/control.sock')
        except (FileNotFoundError, ConnectionRefusedError, NotADirectoryError):
            return None
        finally:
            if fd is not None:
                os.close(fd)
        try:
            client.sendall(json.dumps(request).encode() + b'\n')
            data = b''
            while not data.endswith(b'\n') and len(data) < 1 << 20:
                chunk = client.recv(65536)
                if not chunk:
                    break
                data += chunk
            return json.loads(data) if data else dict(ok=False, error='No answer from the bot')
        except (OSError, ValueError) as error:
            return dict(ok=False, error=type(error).__name__)


def build():
    """Changes when an update replaces the program."""
    here = Path(__file__).resolve().parent
    return digest(*(hashlib.sha256((here / name).read_bytes()).hexdigest() for name in ('cx_supervisor.py', 'cx_workflows.py')))


def runner(cx):
    def run(*arguments, given=None, timeout=300):
        environment = {key: value for key, value in os.environ.items() if not key.startswith(('CX_SESSION_', 'CX_DISCORD_STARTER'))}
        result = subprocess.run([cx, *arguments], input=given, stdin=None if given is not None else subprocess.DEVNULL, capture_output=True,
                                text=True, errors='replace', timeout=timeout, env=environment, start_new_session=True)
        return result.returncode, result.stdout, result.stderr
    return run


def service(data_home, cx, log=print, wait=time.sleep):
    """Look after all queues of this computer. Only one process does that."""
    store = Store(data_home)
    lock = open(store.root / 'service.lock', 'a')
    os.chmod(lock.name, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0
    started, version, idle, run = time.time(), build(), None, runner(cx)
    tell = lambda op, **values: socket_call(Path(data_home) / 'discord', dict(values, op=op))
    log(f'{stamp(started)} supervisor starts')
    broken = set()
    while True:
        now = time.time()
        store.write('service.info', dict(pid=os.getpid(), started=started, alive=now))
        queues = store.queues()
        active = 0
        for identity, record in queues.items():
            if record is None:
                if identity not in broken:
                    broken.add(identity)
                    log(f'{stamp(now)} the record of queue {identity} cannot be read')
                continue
            if not record.get('active'):
                continue
            active += 1
            if (record.get('clocks') or {}).get('next', 0) > now:
                continue
            with store.editing(identity):
                try:
                    record = store.read(f'{identity}.json')  # The owner can have stopped it in the meantime.
                    if record.get('active'):
                        Queue(store, record, run, tell, log=log).look()
                        store.write(f'{identity}.json', record)
                except Exception as error:  # One queue must not end the others. The next look tries again.
                    log(f'{stamp(time.time())} queue {identity}: {type(error).__name__}: {error}')
                    with contextlib.suppress(OSError, ValueError):
                        saved = store.read(f'{identity}.json')
                        clocks = saved.setdefault('clocks', {})
                        clocks.update(next=time.time() + RETRY, attempt=now, failures=clocks.get('failures', 0) + 1, error=type(error).__name__)
                        store.write(f'{identity}.json', saved)
            store.write('service.info', dict(pid=os.getpid(), started=started, alive=time.time()))
        idle = None if active else idle or now
        if idle and now - idle > 60:
            log(f'{stamp(now)} no queue left, supervisor ends')
            return 0
        with contextlib.suppress(OSError):
            if build() != version:
                log(f'{stamp(now)} the program was updated, supervisor starts again')
                lock.close()
                os.execv(sys.executable, [sys.executable, '-B', *sys.argv])
        wait(5)


def ensure(data_home, cx):
    """Start the service if a queue needs it. The bot calls this too, so a restart of the computer is covered."""
    store = Store(data_home)
    if not any(record and record.get('active') for record in store.queues().values()) or store.running():
        return False
    with open(os.open(store.root / 'service.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a') as log:
        subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), 'run', str(data_home), str(cx)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    return True


# Commands of the owner

def report(store, record):
    """The documented state for scripts. Times are ISO 8601 in UTC, or null."""
    clocks = record.get('clocks') or {}
    try:
        info = store.read('service.info')
    except (OSError, ValueError):
        info = {}
    alive = info.get('alive') if store.running() else None
    items = []
    for key, entry in (record.get('items') or {}).items():
        question = entry.get('question')
        items.append(dict(issue=entry.get('issue'), workflow=entry.get('workflow'), state=entry.get('state'), reason=entry.get('reason') or None, since=stamp(entry.get('since')),
                          lastSeen=stamp(entry.get('seen')), lastProgress=stamp(entry.get('progress')), failedLooks=entry.get('failures', 0), phase=entry.get('phase'),
                          worker=entry.get('worker'), workerId=entry.get('workerId'), revision=entry.get('revision'), baseHead=entry.get('baseHead'), candidateHead=entry.get('candidateHead'),
                          pr=entry.get('pr'), nextCommand=entry.get('nextCommand'),
                          question=question and dict(id=question['id'], text=question['text'], answeredBy='owner' if not question['answerable'] or record['policy']['questions'] == 'owner' else 'assistant')))
    incidents = []
    for incident in record.get('incidents', []):
        notice = incident.get('notice')
        incidents.append(dict(key=incident['key'], kind=incident['kind'], issue=incident.get('issue'), workflow=incident.get('workflow'), opened=stamp(incident['opened']),
                              closed=stamp(incident.get('closed')), result=incident.get('result'), summary=incident['summary'], followUp=stamp(incident.get('due')),
                              escalated=stamp(incident.get('escalated')), actions=[dict(action, at=stamp(action['at'])) for action in incident['actions']],
                              notice=notice and dict(text=notice['text'], delivered=stamp(notice['delivered']), message=notice['message'], attempts=notice['attempts'], error=notice.get('error'))))
    return dict(schema=SCHEMA, id=record['id'], project=record['project'], kind=record['kind'], active=bool(record.get('active')),
                supervisor=dict(running=store.running(), pid=info.get('pid') if alive else None, lastAlive=stamp(info.get('alive'))),
                lastAttempt=stamp(clocks.get('attempt')), lastSuccess=stamp(clocks.get('success')), lastProgress=stamp(clocks.get('progress')), failedLooks=clocks.get('failures', 0),
                error=clocks.get('error'), nextLook=stamp(clocks.get('next')) if record.get('active') else None, batch=record.get('batch'), schedulerAlive=record.get('alive'),
                issues=items, incidents=incidents, policy=record['policy'])


def ago(value):
    if not value:
        return 'never'
    seconds = max(0, int(time.time() - calendar.timegm(time.strptime(value, '%Y-%m-%dT%H:%M:%SZ'))))
    return f'{seconds}s ago' if seconds < 120 else f'{seconds // 60}m ago' if seconds < 7200 else f'{seconds // 3600}h ago'


def show(value):
    lines = [f'Queue {value["id"][:8]} · {value["project"]} · ' + ('supervised' if value['active'] else 'not supervised any more'),
             f'Supervisor {"runs" if value["supervisor"]["running"] else "does not run"} · last look {ago(value["lastSuccess"])}'
             + (f' · {value["failedLooks"]} failed since: {value["error"]}' if value['failedLooks'] else '') + f' · last progress {ago(value["lastProgress"])}']
    for item in value['issues']:
        lines.append(f'  {"#" + str(item["issue"]) if item["issue"] else (item["workflow"] or "-")[:8]:<7} {item["state"]:<12} progress {ago(item["lastProgress"]):<9}'
                     + (f' {item["question"]["text"][:160]}' if item['question'] else f' {item["reason"]}' if item['reason'] else ''))
    for incident in value['incidents']:
        if not incident['closed']:
            last = incident['actions'][-1] if incident['actions'] else None
            notice = incident['notice']
            lines.append(f'  ! {incident["summary"][:200]}' + (f' · {last["what"][:80]}: {last["result"][:80]}' if last else '')
                         + (f' · told {ago(notice["delivered"])}' if notice and notice['delivered'] else f' · not told yet: {notice["error"] or "waiting"}' if notice else ''))
    return '\n'.join(lines)


def supervise(store, data_home, cx, arguments):
    import argparse
    extra = arguments[arguments.index('--') + 1:] if '--' in arguments else []
    parser = argparse.ArgumentParser(prog='cx workflows supervise', allow_abbrev=False)
    parser.add_argument('items', nargs='+')
    parser.add_argument('--project', default='.')
    parser.add_argument('--max-active', type=int, default=2)
    parser.add_argument('--exclusive')
    parser.add_argument('--policy')
    parser.add_argument('--interval', type=int, default=INTERVAL)
    parser.add_argument('--cli')
    parser.add_argument('--account')
    parser.add_argument('--authorize', action='store_true')
    parser.add_argument('--stop', action='store_true')
    args = parser.parse_args(arguments[:len(arguments) - len(extra) - (1 if '--' in arguments else 0)])
    if args.stop:
        identity = store.find(args.items[0])
        with store.editing(identity):
            record = store.read(f'{identity}.json')
            record['active'] = False
            store.event(record, 'stopped', by='owner')
            store.write(f'{identity}.json', record)
        print(f'The queue {identity[:8]} is not supervised any more. Its workflows go on.')
        return 0
    if not args.authorize:
        raise Problem('Supervision needs --authorize: CX then acts for you as the policy says')
    if not 1 <= args.max_active <= 20 or not 15 <= args.interval <= 300:
        raise Problem('Use --max-active 1 to 20 and --interval 15 to 300')
    project = os.path.realpath(args.project)
    if not os.path.isdir(project):
        raise Problem(f'No such project: {args.project}')
    policy, run = read_policy(args.policy), runner(cx)

    def command(*values, timeout=600):
        code, output, errors = run(*values, timeout=timeout)
        if code:
            raise Problem(words((errors.strip() or output.strip() or 'no output').split('\n')[-1].removeprefix('cx: ')))
        return output
    if all(re.fullmatch(r'#?[1-9]\d*', item) for item in args.items):
        options = [item.lstrip('#') for item in args.items]
        if args.max_active > 1 and len(options) > 1:
            options += ['--parallel', '--max', str(args.max_active)]
            options += ['--exclusive', args.exclusive] if args.exclusive else []
        for name in ('cli', 'account'):
            if getattr(args, name):
                options += [f'--{name}', getattr(args, name)]
        found = json.loads(command('workflows', 'issues', *options, '--project', project, *extra, '--authorize', '--background').strip().split('\n')[-1])
        kind, identity, members = 'batch', found['id'], None
    elif extra or args.exclusive:
        raise Problem('These options belong to a new batch. Give issue numbers')
    elif all(UUID.fullmatch(item) for item in args.items):
        listed = {row['id'] for row in json.loads(command('workflows', 'list', project, '--json'))}
        members = None if len(args.items) == 1 and args.items[0] not in listed else list(dict.fromkeys(args.items))
        if members and not set(members) <= listed:
            raise Problem('No such workflow in this project: ' + ', '.join(sorted(set(members) - listed)))
        kind, identity = ('workflows', members[0]) if members else ('batch', args.items[0])
        if not members:
            command('workflows', 'list', project, '--batch', identity, '--json')
    else:
        raise Problem('Give issue numbers, the full ID of a batch, or the full IDs of workflows')
    with store.editing(identity):
        now = time.time()
        with contextlib.suppress(FileNotFoundError):
            if store.read(f'{identity}.json').get('active'):
                raise Problem(f'The queue {identity[:8]} is supervised already')
        record = dict(id=identity, project=project, kind=kind, workflows=members, created=now, authorizedAt=stamp(now), policy=policy, interval=args.interval, active=True,
                      clocks=dict(next=0), items={}, incidents=[])
        store.event(record, 'supervised', authority='owner --authorize', policy=policy)
        store.write(f'{identity}.json', record)
    ensure(data_home, cx)
    print(json.dumps(dict(id=identity, kind=kind, supervised=True)))
    return 0


def main(arguments):
    command, data_home, cx, *rest = arguments
    if command == 'run':
        return service(data_home, cx, log=lambda text: print(text, flush=True))
    store = Store(data_home)
    if command == 'ensure':
        ensure(data_home, cx)
        return 0
    if command == 'supervise':
        return supervise(store, data_home, cx, rest)
    as_json, rest = '--json' in rest, [item for item in rest if item != '--json']
    if command == 'supervision-status':
        if len(rest) > 1:
            raise Problem('Use cx workflows supervision-status [QUEUE] [--json]')
        records = [store.read(f'{store.find(rest[0])}.json')] if rest else [record for record in store.queues().values() if record and record.get('active')]
        ensure(data_home, cx)
        values = [report(store, record) for record in records]
        print(json.dumps(values[0] if rest else values, ensure_ascii=False) if as_json else '\n\n'.join(map(show, values)) or 'No supervised queue.')
        return 0
    if command == 'supervision-events':
        since = 0
        if len(rest) == 3 and rest[1] == '--since' and rest[2].isdecimal():
            since = int(rest[2])
        elif len(rest) != 1:
            raise Problem('Use cx workflows supervision-events QUEUE [--since ID]')
        file = store.root / f'{store.find(rest[0])}.events.jsonl'
        for source in (file.with_suffix('.1.jsonl'), file):
            with contextlib.suppress(FileNotFoundError), open(source) as lines:
                for line in lines:
                    with contextlib.suppress(ValueError):
                        if json.loads(line)['id'] > since:
                            print(line, end='')
        return 0
    raise Problem('Unknown supervisor command')


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (Problem, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'cx: {words(error)}', file=sys.stderr)
        sys.exit(1)
