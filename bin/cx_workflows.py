"""Bounded host-only workflow projection reader; no native RPC or model calls."""
import datetime
import fcntl
import hashlib
import json
import math
import os
from contextlib import suppress
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time

NO_ANSWER = 'No answer in time'  # Begins the message of a command that can still take effect
UUID = re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')
NATIVE_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')


def projected_sessions(sessions, platform):
    """Display metadata only; Claude agent IDs never become history UUIDs."""
    if not isinstance(sessions, list) or len(sessions) > 1024:
        raise ValueError('Invalid workflow sessions')
    result, identities, calls = [], set(), set()
    for child in sessions:
        if not isinstance(child, dict):
            continue
        tagged = any(key in child for key in ('kind', 'nativeId', 'parentSession', 'parentToolUseId'))
        if tagged:
            if platform != 'claude' or child.get('agent') != 'claude' or child.get('kind') != 'claude-subagent' or child.get('id', 'missing') is not None or child.get('role') != 'implementer':
                raise ValueError('Invalid Claude subagent')
            for field, pattern in [('nativeId', NATIVE_ID), ('parentSession', UUID), ('parentToolUseId', NATIVE_ID), ('actionId', UUID)]:
                if not isinstance(child.get(field), str) or not pattern.fullmatch(child[field]):
                    raise ValueError('Invalid Claude subagent identity')
            parent = child['parentSession']
            if not any(isinstance(row, dict) and row.get('agent') == 'claude' and row.get('id') == parent and row.get('role') == 'coordinator' and 'kind' not in row for row in sessions):
                raise ValueError('Missing Claude subagent coordinator')
            identity, call = (parent, child['nativeId']), (child['actionId'], child['parentToolUseId'])
            if identity in identities or call in calls:
                raise ValueError('Duplicate Claude subagent')
            identities.add(identity)
            calls.add(call)
        elif child.get('agent') != platform or child.get('id') is not None and (not isinstance(child.get('id'), str) or not UUID.fullmatch(child['id'])):
            continue
        if any(not isinstance(child.get(field, ''), str) or len(child.get(field, '')) > 240 for field in ('role', 'status', 'actionId')):
            raise ValueError('Invalid workflow session details')
        fields = ['agent', 'id', 'role', 'status', 'actionId']
        if tagged:
            fields += ['kind', 'nativeId', 'parentSession', 'parentToolUseId']
        result.append({field: child[field] for field in fields if field in child})
    return result


def private(path, directory=False):
    st = path.lstat()
    return st.st_uid == os.getuid() and not st.st_mode & 0o077 and (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))


def service_instance(marker):
    if not private(marker) or marker.stat().st_size > 4096:
        return None
    instance = json.loads(marker.read_text()).get('instance')
    return instance if isinstance(instance, str) and re.fullmatch('[a-f0-9]{32}', instance) else None


def missing_service(marker, snapshot):
    """Display only. Whether Docker knows no container with the label of this service any more."""
    try:
        instance = service_instance(marker)
        if not instance or time.time() - marker.stat().st_mtime < 60:  # Its container can still be on the way.
            return False
        if 'services' not in snapshot:
            snapshot['services'] = None
            snapshot['services'] = set(subprocess.check_output(
                ['docker', 'ps', '-a', '--filter', 'label=io.cx.workflow.instance',
                 '--format', '{{.Label "io.cx.workflow.instance"}}'], stderr=subprocess.DEVNULL, timeout=3).split())
        return snapshot['services'] is not None and instance.encode() not in snapshot['services']
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def stopped_service(marker, snapshot):
    """Display only. Match a stopped service by its exact Docker label."""
    try:
        instance = service_instance(marker)
        if not instance:
            return False
        if 'stopped' not in snapshot:
            snapshot['stopped'] = set()
            snapshot['stopped'] = set(subprocess.check_output(
                ['docker', 'ps', '-a', '--filter', 'label=io.cx.workflow.instance',
                 '--filter', 'status=exited', '--format', '{{.Label "io.cx.workflow.instance"}}'],
                stderr=subprocess.DEVNULL, timeout=3).split())
        return instance.encode() in snapshot['stopped']
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


def ends_deleted(command):
    """Whether this command only ends a workflow, because its container was deleted."""
    return command.endswith('--container-gone') or command.startswith('cx workflows remove ')


def recovery_summary(command):
    if ' issues --resume ' in command:
        return 'The batch stopped between actions.'
    if command.endswith('--container-gone'):
        return 'The container of this workflow was deleted, so it cannot continue. Check on GitHub what its last step did. Then this cancels it and keeps its files.'
    if command.startswith('cx workflows remove '):
        return 'The container of this workflow was deleted, so it cannot continue. This ends it, and asks before it deletes work that is only here.'
    end = 'giving up its turn' if command.endswith('--abandon-native') else 'continuing'
    return f'The workflow was interrupted, and CX checks that the earlier worker has stopped before {end}.'


def pending_intent(root, active):
    # Display only. Never follow the container path from nativeSpawn.file.
    action = active.get('id')
    if not root or not isinstance(action, str) or not UUID.fullmatch(action):
        return False
    directory = root/('native-'+action)
    try:
        if directory.resolve() != directory.absolute() or not private(directory, True):
            return False
        spawn = active['nativeSpawn']
        if spawn.get('parentCompleted') and spawn.get('childCompleted'):
            if (directory/'completion.json').exists() or spawn.get('batch') and (directory/'proven.json').exists():
                return False
        if not spawn.get('batch'):
            return private(directory/'spawn-intent.json')
        return any(re.fullmatch(r'worker-[A-Za-z0-9_-]{1,32}-intent\.json(?:\.lock)?', file.name)
                   and private(file) for file in directory.iterdir())
    except (OSError, RuntimeError):
        return False


def next_command(row, status, managed=True, root=None, saved=None, missing=False):
    """Derive guidance from observed state, never from an error or a suggested command.

    `missing` says that the container of a single workflow was deleted, and `saved` is the status in its records.
    """
    batch = row.get('batchId')
    if isinstance(batch, str) and UUID.fullmatch(batch):
        if status in ('stopped', 'interrupted', 'ready', 'waiting') and not (
                row.get('active') or row.get('action') or row.get('consumer') or
                row.get('busy') or (row.get('github') or {}).get('intent')):
            return f'cx workflows issues --resume {batch} --authorize --background'
    if status in ('interrupted', 'needs-recovery', 'stopped') or missing and status in ('blocked', 'waiting-for-user'):
        prefix = 'cx workflows' if managed or batch else 'cx-workflow'
        spawn = (row.get('active') or {}).get('nativeSpawn') or {}
        unresolved = row.get('unresolvedChild') is True
        if spawn.get('phase') == 'implement':
            # Match reverifyCompletion. Parent success alone cannot recover a missing proof.
            codex = (row.get('brief') or {}).get('platform') == 'codex'
            if spawn.get('childFailed'):
                unresolved = True
            elif codex and spawn.get('parentCompleted') and spawn.get('waitObserved'):
                unresolved = False
            elif spawn.get('parentCompleted') and spawn.get('childCompleted'):
                unresolved = pending_intent(root, row['active'])
            else:
                unresolved = spawn.get('child') or spawn.get('children') or pending_intent(root, row['active'])
        if missing and not batch:  # See cancel_removed in cx-workflow-host.py for what it can cancel.
            refuses = (spawn.get('phase') == 'implement' or row.get('unresolvedChild') is True
                       or root and any(os.path.lexists(root/name) for name in ('control.json', 'host-restart.json')))
            return (f"cx workflows recover {row['id']} --reconciled --container-gone" if saved in ('waiting', 'needs-recovery') and not refuses
                    else f"cx workflows remove {row['id']}")
        abandon = ' --abandon-native' if unresolved and not (row.get('github') or {}).get('intent') else ''
        return f"{prefix} recover {row['id']} --reconciled{abandon}"
    return None


def interrupted_session(row, snapshot):
    """Display only. Never use absence from Docker to authorize recovery."""
    session = row.get('sessionContainer')
    if not isinstance(session, str) or not re.fullmatch(r'cx-\d+-\d+/[a-f0-9]{32}', session):
        return False
    if row['status'] == 'interrupted':
        return True
    if row['status'] not in ('ready', 'running', 'waiting', 'initializing', 'stopped', 'needs-recovery'):
        return False
    # One lazy snapshot per list, even with many workflows in a session.
    if 'running' not in snapshot:
        try:
            names = subprocess.check_output(['docker', 'ps', '--filter', 'label=io.cx.batch.instance',
                                             '--format', '{{.Names}}/{{.Label "io.cx.batch.instance"}}'],
                                            stderr=subprocess.DEVNULL, timeout=3)
            snapshot['running'] = set(names.split())
        except (OSError, subprocess.SubprocessError):
            snapshot['running'] = None
    return snapshot['running'] is not None and session.encode() not in snapshot['running']


def read_projections(directory, context, snapshot=None):
    if snapshot is None:
        snapshot = {}
    if not directory or not re.fullmatch('[a-f0-9]{64}', context or ''):
        return []
    root = Path(directory)
    try:
        if not private(root, True):
            return []
        result = []
        for file in sorted(file for file in root.iterdir() if file.suffix == '.json' and UUID.fullmatch(file.stem))[:256]:
            if file.suffix != '.json' or not UUID.fullmatch(file.stem) or not private(file) or file.stat().st_size > 512*1024:
                continue
            try:
                row = json.loads(file.read_text())
                if not isinstance(row, dict) or row.get('schema') != 1 or row.get('context') != context or row.get('id') != file.stem or row.get('platform') not in ('codex', 'claude'):
                    continue
                if row.get('title') is None:
                    row['title'] = ''
                if not isinstance(row.get('status'), str) or len(row['status']) > 240 or not isinstance(row.get('title'), str) or len(row['title']) > 240 or not isinstance(row.get('updated'), (int, float)) or not math.isfinite(row['updated']):
                    continue
                if any(not isinstance(row.get(field, ''), str) or len(row.get(field, '')) > 240 for field in ('summary', 'delivery', 'recovery')):
                    continue
                parent = row.get('parent')
                if parent is not None:
                    if not isinstance(parent, dict) or not UUID.fullmatch(str(parent.get('registration', ''))) or not isinstance(parent.get('status'), str) or len(parent['status']) > 240 or type(parent.get('pending')) is not int or not 0 <= parent['pending'] <= 256:
                        continue
                    if parent.get('platform') == 'claude':
                        if row['platform'] != 'claude' or not UUID.fullmatch(str(parent.get('sessionId', ''))) or parent.get('received') is not None:
                            continue
                        proofs = []
                        valid = True
                        for field, kind in [('submitted', 'submitted'), ('responseObserved', 'response-observed')]:
                            proof = parent.get(field)
                            if proof is not None and (not isinstance(proof, dict) or proof.get('kind') != kind or proof.get('registration') != parent['registration'] or proof.get('sessionId') != parent['sessionId'] or not UUID.fullmatch(str(proof.get('promptId', ''))) or not re.fullmatch('[a-f0-9]{64}', str(proof.get('bodyDigest', ''))) or kind == 'response-observed' and proof.get('stopHookActive') is not True):
                                valid = False
                                break
                            proofs.append(proof['promptId'] if proof else None)
                        if not valid:
                            continue
                        row['parent'] = dict(platform='claude', sessionId=parent['sessionId'], pending=parent['pending'], submittedPrompt=proofs[0], responseObservedPrompt=proofs[1])
                    else:
                        if parent.get('platform') not in (None, 'codex') or not UUID.fullmatch(str(parent.get('threadId', ''))):
                            continue
                        receipt = parent.get('received')
                        if receipt is not None and (not isinstance(receipt, dict) or any(not UUID.fullmatch(str(receipt.get(key, ''))) for key in ('turnId', 'threadId', 'boundary')) or not re.fullmatch('[a-f0-9]{64}', str(receipt.get('bodyDigest', ''))) or receipt.get('matched') is not True):
                            continue
                        # UI needs only IDs/counts, never native payload or caller receipt data.
                        row['parent'] = dict(threadId=parent['threadId'], pending=parent['pending'], receivedTurn=receipt['turnId'] if receipt else None)
                row['sessions'] = projected_sessions(row.get('sessions', []), row['platform'])
                failures = row.get('checkFailures')
                row['checkFailures'] = [display_text(line, 242) for line in failures[:12]
                                        if isinstance(line, str)] if isinstance(failures, list) else []
                service, saved = root/(row['id']+'.service.json'), row['status']
                stopped = row['status'] in ('ready', 'running', 'waiting', 'initializing', 'paused') and stopped_service(service, snapshot)
                # Projections expose only bounded flags, never raw actions or GitHub records.
                row.pop('active', None)
                row.pop('github', None)
                if stopped or interrupted_session(row, snapshot):
                    source = row.get('sessionContainer') or 'service'
                    signature = hashlib.sha256(f"{row['id']}:{source}:{row['updated']}".encode()).hexdigest()
                    summary = 'The workflow was interrupted.'
                    row.update(status='interrupted', summary=summary,
                               notice=dict(id=signature, status='interrupted', summary=summary, delivery='ui-only'))
                command = next_command(row, row['status'], service.exists())
                if command and missing_service(service, snapshot):
                    command = next_command(row, row['status'], saved=saved, missing=True)
                if command:
                    row.update(nextCommand=command, summary=recovery_summary(command))
                    if isinstance(row.get('notice'), dict) and row['notice'].get('status') == 'interrupted':
                        row['notice']['summary'] = row['summary']
                else:
                    row.pop('nextCommand', None)
                notice = row.get('notice')
                if notice is not None and (not isinstance(notice, dict) or any(not isinstance(notice.get(field, ''), str) or len(notice.get(field, '')) > 240 for field in ('id', 'status', 'summary', 'delivery'))):
                    continue
                row['unread'] = False
                if isinstance(notice, dict) and re.fullmatch('[a-f0-9]{64}', notice.get('id', '')):
                    read_file = root/(file.stem+'.read')
                    row['unread'] = not (read_file.exists() and private(read_file) and read_file.stat().st_size < 128 and read_file.read_text().strip() == notice['id'])
                result.append(row)
            except (ValueError, OSError, TypeError):
                continue
        return result
    except OSError:
        return []


OVER = ('completed', 'cancelled', 'failed')


def outdated(row, now=None):
    """An ended workflow leaves the active ones as soon as its notice was read, and otherwise after a day."""
    return row.get('status') in OVER and (not row.get('unread') or (time.time() if now is None else now) - float(row.get('updated') or 0) > 86400)


def queue_row(batch, context, members):
    """One row for all issues of a queue. What needs the owner comes first."""
    def name(row):
        return re.sub(r'^\[Batch [0-9a-f]{8}\] ', '', row['name'])
    status = [row['status'] for row in members]
    asks = [row for row in members if row['status'] in ('blocked', 'needs-recovery', 'interrupted', 'stale')]
    rest = [row for row in members if row['status'] not in OVER and row not in asks]
    busy = [row for row in rest if row.get('action')]  # An issue at work is `ready`. Only its step says that something happens.
    paused = [row for row in rest if row['status'] == 'paused' and row not in busy]
    waits = [row for row in rest if row not in busy and row not in paused]
    parts = [f'{name(asks[0])} needs a look' + (f' (and {len(asks) - 1} more)' if len(asks) > 1 else '')] if asks else []
    parts += [f'{name(busy[0])} in progress' + (f' (and {len(busy) - 1} more)' if len(busy) > 1 else '')] if busy else []
    parts += [f'{len(waits)} waiting'] if waits else []
    parts += [f'{len(paused)} paused'] if paused else []
    parts += [f'{sum(value in OVER for value in status)} ended'] if any(value in OVER for value in status) else []
    return dict(kind='queue', agent=members[0]['agent'], id=batch, batchId=batch, workflow_context=context, name=f'Queue {batch[:8]} · ' + ' · '.join(parts), project='',
                updated=max(float(row.get('updated') or 0) for row in members), archived=all(row.get('archived') for row in members),
                unread=any(row.get('unread') for row in members), status='ended' if not asks and not rest else 'open', tree=('queue', context, batch), **span(members))


def queue_session(home, batch):
    """The conversation that handed over a queue, as (assistant, ID), or None. Older batches do not know it themselves."""
    with suppress(OSError, ValueError, AttributeError, TypeError, KeyError, RecursionError):
        file = Path(home)/'supervisor'/f'{batch}.json'
        if UUID.fullmatch(batch) and private(file) and file.stat().st_size <= 32*1024*1024:
            agent, _, identity = json.loads(file.read_text())['session'].partition(':')
            if agent in ('codex', 'claude') and UUID.fullmatch(identity):
                return agent, identity
    return None


def link_queues(home, rows):
    """Show the workflows of a queue below its conversation, also if they were saved without it. This changes nothing that is saved."""
    known = {}
    for row in rows:
        batch = row.get('batchId')
        if not row.get('startingSession') and isinstance(batch, str):
            if batch not in known:
                known[batch] = queue_session(home, batch)
            if known[batch] and known[batch][0] == row['platform']:
                row['startingSession'] = known[batch][1]


def beneath(headers):
    """What the row of a conversation says about the workflows below it."""
    if len(headers) == 1:
        return dict(workflow_status=headers[0]['status'], **{name: headers[0][name] for name in ('phase', 'started', 'ended')})
    return dict(workflow_status='ended' if all(row['status'] in OVER for row in headers) else 'open', phase='', **span(headers))


def grouped(native, projections, expanded, predicate, sort_key, reverse=False, searching=False, skip=None):
    sources = {(r['agent'], r['id']): r for r in native if r.get('kind') != 'workflow'}
    membership = {(s['agent'], s['id']) for w in projections for s in w['sessions'] if s.get('id')}
    groups, units, queues = {}, [], {}
    for workflow in projections:
        agent, wid = workflow['platform'], workflow['id']
        context = workflow.get('context')
        archived = workflow.get('archived') is True
        title = (workflow.get('title') or '').strip()
        batch = workflow.get('batchId')
        if isinstance(batch, str) and UUID.fullmatch(batch):
            title = '[Batch '+batch[:8]+'] '+title if title else ''
        else:
            batch = None
        status = workflow['status']
        stale = not title and status not in ('completed', 'cancelled', 'failed')
        if stale:
            status = 'stale'
        common = dict(phase=display_text(workflow.get('phase', ''), 32),
                      started=workflow.get('authorizedAt'),
                      ended=(workflow.get('reportedAt') or workflow.get('updated')) if status in (
                          'completed', 'cancelled', 'failed', 'paused', 'needs-recovery', 'stale') else None)
        header = dict(nextCommand=workflow.get('nextCommand'), kind='workflow', action=workflow.get('action'), batchId=batch, archived=archived, agent=agent, id=wid,
                      name=title or 'Unknown workflow '+wid[:8], project='', updated=workflow.get('updated', 0),
                      status=status, summary=workflow.get('summary', ''), recovery=workflow.get('recovery', ''),
                      checkFailures=workflow.get('checkFailures', []),
                      sessions=workflow['sessions'], delivery=workflow.get('delivery', 'awaiting-user-interaction'),
                      parent_delivery=workflow.get('parent'), unread=workflow.get('unread', False),
                      notice=workflow.get('notice'), workflow_context=context, **common)
        children = []
        for session in workflow['sessions']:
            identity = session.get('id') or session.get('nativeId')
            role = session.get('role', '')
            source = sources.get((agent, session.get('id')))
            if not identity and not session.get('actionId'):
                continue
            placeholder = dict(agent=agent, id=identity or session['actionId'], name=role+' '+str(identity or '')[:8],
                               updated=header['updated'], project='')
            child = dict(source or placeholder, workflow_owned=status not in ('completed', 'cancelled', 'failed'),
                         workflow=wid, batchId=batch, role=role, workflow_status=status if stale else session.get('status', status),
                         workflow_context=context, archived=archived, depth=1 if role == 'coordinator' else 2,
                         view_only=not source or role in ('implementer', 'reviewer', 'subagent', 'worker'),
                         participant=identity, **common)
            if role == 'coordinator':
                child['details'] = header
                child['unread'] = header['unread']
                child['name'] = child['task'] = header['name']
            children.append(child)
        if not predicate(header) and not any(map(predicate, children)) or skip and not searching and skip(header):
            continue
        starter = agent, workflow.get('startingSession')
        if stale or not isinstance(starter[1], str) or starter in membership or starter not in sources:
            starter = None
        header['tree'] = wid
        member = header, sorted(children, key=lambda c: c['depth']), starter
        if batch and (context, batch) in queues:
            queues[context, batch].append(member)
        else:
            units.append([member])
            if batch:
                queues[context, batch] = units[-1]
    # Each single workflow and each queue stands below the conversation that started it, if that is in the same view.
    below = {}
    for members in units:
        headers = [header for header, _, _ in members]
        header, children, _ = members[0]
        starter = next((starter for _, _, starter in members if starter), None)
        nested = starter and bool(sources[starter].get('archived')) == all(row['archived'] for row in headers)
        if len(members) > 1:  # The issues of a queue stand below one row. Each one opens on its own.
            context, batch = header['workflow_context'], header['batchId']
            key, unit = ('queue', context, batch), (queue_row(batch, context, headers), [member[:2] for member in members])
        else:
            key, unit = (header['workflow_context'], header['id'], 'workflow'), (header, children)
        if not nested:
            groups[key] = unit
            continue
        if starter not in groups:
            groups[starter] = dict(sources[starter], tree=starter), []
            below[starter] = []
        below[starter].extend(headers)
        # The coordinator stands for its workflow.
        groups[starter][1].extend(children if len(members) == 1 and any(c['depth'] == 1 for c in children) else [unit])
    for starter, headers in below.items():
        root = groups[starter][0]
        root.update(beneath(headers), unread=bool(root.get('unread')) or any(row['unread'] for row in headers))
    for key, row in sources.items():
        if key not in membership and key not in groups and predicate(row):
            groups[key] = row, []
    result = []

    def order(pairs):
        return sorted(pairs, key=lambda pair: sort_key(pair[0]), reverse=reverse)

    def show(parent, children, deeper):
        result.append(dict(parent, depth=deeper) if deeper else parent)
        if not searching and parent.get('tree') not in expanded:
            return
        for child in order(children) if parent.get('kind') == 'queue' else children:
            if isinstance(child, tuple):
                show(*child, deeper + 1)
            else:
                result.append(dict(child, depth=child.get('depth', 0) + deeper) if deeper else child)
    for parent, children in order(groups.values()):
        show(parent, children, 0)
    return result


def output_lines(output, action, participant):
    if not action or not participant or not isinstance(output, dict) or output.get('action') != action:
        return []
    children = output.get('children', [output])
    if not isinstance(children, list) or len(children) > 2:
        return []
    matches = [row for row in children if isinstance(row, dict) and row.get('participant') == participant]
    if len(matches) != 1 or not isinstance(matches[0].get('text'), str):
        return []
    output = matches[0]
    return [display_text(line, 512) for line in output['text'].splitlines()[-20:]]


def participant_tail(data_home, row, workflows):
    context = row.get('workflow_context')
    root = registry_for(data_home, context)
    workflow = next((w for w in workflows if w.get('context') == context and w['id'] == row['workflow']), None)
    if not root or not workflow or not UUID.fullmatch(row['workflow']):
        return []
    try:
        path = root/(row['workflow']+'.tail')
        if private(path):
            with path.open('rb') as stream:
                return output_lines(json.loads(stream.read(65536)), workflow.get('action'), row['participant'])
    except (OSError, ValueError, RecursionError):
        pass
    return []


def native_owned(data_home, agent, identity):
    """Read ownership afresh for actions, refusing even when ownership is uncertain."""
    return native_claim(data_home, agent, identity) is not False


def unrelated_start(history, agent, ids, marker, environment):
    """Require each transcript to predate startup or be born after a proven stop."""
    pending = set(ids)
    if not pending:
        return True
    start = marker.lstat()
    if not stat.S_ISREG(start.st_mode) or start.st_uid != os.getuid():
        return False
    cutoff = start.st_mtime_ns
    stopped = None
    patterns = ('sessions/**/*.jsonl*', 'archived_sessions/**/*.jsonl*') if agent == 'codex' else ('projects/*/*.jsonl',)
    for pattern in patterns:
        for file in history.glob(pattern):
            identity = file.stem
            if agent == 'codex':
                match = re.fullmatch(r'rollout-(?:\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-)?([0-9a-f-]{36})(?:_[0-9a-f-]{36})?\.jsonl(?:\.zst)?', file.name, re.I)
                if not match:
                    continue
                identity = match[1]
            if identity.lower() not in pending:
                continue
            st = file.lstat()
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1
                    or file.resolve() != file.absolute()):
                continue
            if st.st_mtime_ns >= cutoff:
                # A later append need not make an old transcript uncertain. Linux
                # Python lacks birth time, GNU stat returns whole seconds or zero.
                try:
                    born = int(subprocess.check_output(['stat', '-c', '%W', '--', file],
                                                       stderr=subprocess.DEVNULL, timeout=1))
                except (OSError, ValueError, subprocess.SubprocessError):
                    born = 0
                if not 0 < born < cutoff // 1_000_000_000:
                    if stopped is None:
                        stopped = start_end(marker, environment)
                    if not stopped:
                        return stopped == 0
                    if born <= stopped:
                        continue
            pending.remove(identity.lower())
            if not pending:
                return True
    # Only a terminal workflow can release a missing transcript.
    return stopped is None and start_end(marker, environment) == 0


def began_elsewhere(history, agent, identity, marker):
    """Whether the first folder of a conversation proves that the start behind this marker did not create it.

    Every worker starts in the worktree of its workflow, and the ID of the workflow is a part of that path.
    The CLI writes the folder to the top of its file. A missing, unfinished or compressed file proves nothing.
    """
    found = False
    try:
        if not private(marker) or marker.stat().st_size > 65536:
            return False
        owner = json.loads(marker.read_text())['workflowId']
        if not UUID.fullmatch(owner):
            return False
        for pattern in (f'sessions/**/*{identity}*', f'archived_sessions/**/*{identity}*') if agent == 'codex' else (f'projects/*/{identity}.jsonl',):
            for file in history.glob(pattern):
                if file.resolve() != file.absolute():
                    return False
                with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                        return False
                    folder = None
                    for _ in range(1 if agent == 'codex' else 50):
                        line = stream.readline(4*1024*1024)
                        row = json.loads(line)
                        if not line.endswith(b'\n') or not isinstance(row, dict):
                            return False
                        start = row['payload'] if agent == 'codex' and row['type'] == 'session_meta' else row
                        if 'cwd' in start:
                            if start['id' if agent == 'codex' else 'sessionId'] == identity:
                                folder = start['cwd']
                            break
                if not isinstance(folder, str) or not folder.startswith('/') or owner in folder:
                    return False
                found = True
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False
    return found


def tiers():
    """How far CX goes by itself: the limits of Standard, Extended and Marathon. The container has the same file. None means no end."""
    return json.loads((Path(__file__).resolve().parent.parent/'container'/'cx-limits.json').read_text())


def tier_of(state):
    """The limits of a workflow. The owner can have chosen others since it started."""
    found = state.get('tier') or ((state.get('brief') or {}).get('limits') or {}).get('tier')
    return found if found in ('extended', 'marathon') else 'standard'


def start_seconds(state):
    """Longest time in which an interrupted start could create a conversation."""
    known, own = tiers(), state['brief'].get('limits') or {}
    most, usual = known['marathon']['actionSeconds'], known[tier_of(state)]['actionSeconds']
    review, longest, own = own.get('reviewSeconds'), state.get('longestStep'), own.get('actionSeconds')
    # A worker has 3600 seconds by default. The rest covers launch and termination, and changes of the limit in between.
    return max(own if type(own) is int and 0 < own <= most else usual, *(value for value in (review, longest) if type(value) is int and value <= most), 900)+300


def first_gone(marker, instance):
    """Docker has no time for a container that is gone. Remember the first confirmed absence on
    this one-use marker, so that later checks cannot move the cutoff."""
    key = 'user.cx.gone.'+instance
    try:
        os.setxattr(marker, key, str(int(time.time())).encode(), os.XATTR_CREATE, follow_symlinks=False)
    except OSError:
        pass
    return int(os.getxattr(marker, key, follow_symlinks=False))


def absent(result, name):
    return result.returncode == 1 and bool(re.fullmatch(
        r'(?:Error(?: response from daemon)?: )?No such (?:object|container): '+name, result.stderr.strip(), re.I))


def may_start(line, wid, began):
    """Whether this container can belong to a start of the workflow. Batches and sessions do not name their workflows, so each one
    that was there before the start counts."""
    created, service, batch, command = line.split('\t', 3)
    if service:
        return wid in command
    return (bool(batch) or '--cx-' in command) and datetime.datetime.strptime(' '.join(created.split()[:3]), '%Y-%m-%d %H:%M:%S %z').timestamp() <= began+1


def orphan_end(marker, start):
    """When a start ended whose workflow has no files any more, or None without proof that its container is gone."""
    wid, session, began = start['workflowId'], start.get('sessionContainer') or '', marker.lstat().st_mtime_ns // 1_000_000_000
    if session:
        if not re.fullmatch(r'cx-\d+-\d+/[a-f0-9]{32}', session):
            return None
        name, instance = session.split('/')
        gone = absent(subprocess.run(['docker', 'inspect', '--format', '{{.State.Running}}', name], capture_output=True, text=True, timeout=3), name)
    else:  # Only the files said which container it had.
        instance = wid
        result = subprocess.run(['docker', 'ps', '--all', '--no-trunc', '--format', '{{.CreatedAt}}\t{{.Label "io.cx.workflow.instance"}}\t{{.Label "io.cx.batch.instance"}}\t{{.Command}}'],
                                capture_output=True, text=True, timeout=3)
        gone = result.returncode == 0 and not any(may_start(line, wid, began) for line in result.stdout.splitlines())
    stop = first_gone(marker, instance) if gone else 0
    longest = max(limits[name] for limits in tiers().values() for name in ('actionSeconds', 'reviewSeconds'))+300
    return min(stop, began+longest) if stop > 0 and stop >= began else None


def start_end(marker, environment):
    """Return zero for terminal workflows, a stop second, or None without proof."""
    try:
        if not private(marker) or marker.stat().st_size > 65536 or not UUID.fullmatch(marker.stem):
            return None
        start = json.loads(marker.read_text())
        wid = start['workflowId']
        if not UUID.fullmatch(wid):
            return None
        agent = marker.parent.parent.name
        data = marker.parents[3]
        for store in Path(environment).resolve().iterdir():
            root = store/'workflows'/wid
            state_file = root/'state.json'
            if not state_file.exists():
                if root.exists():
                    return None
                continue
            context = hashlib.sha256(os.fsencode(data)+b'\0'+os.fsencode(store)).hexdigest()
            if (not registry_for(data, context) or state_file.resolve() != state_file.absolute()
                    or not private(state_file) or state_file.stat().st_size > 8*1024*1024):
                return None
            state = json.loads(state_file.read_text())
            if (state['id'] != wid or state['brief']['platform'] != agent or
                    (state.get('identity') or {}).get('workflowContext', context) != context):
                return None
            if state['status'] in ('completed', 'cancelled', 'failed'):
                return 0
            # A free lifetime lock proves the consumer exited across PID namespaces.
            # Also verify its container stopped, including any surviving workers.
            if state.get('consumer') and not (state.get('consumerIdentity') or {}).get('flock'):
                return None
            if not private(root/'consumer.flock'):
                return None
            with (root/'consumer.flock').open('rb') as lifetime:
                fcntl.flock(lifetime, fcntl.LOCK_EX | fcntl.LOCK_NB)
            session = start.get('sessionContainer') or state.get('sessionContainer') or ''
            if session:
                if not re.fullmatch(r'cx-\d+-\d+/[a-f0-9]{32}', session):
                    return None
                name, instance = session.split('/')
                kind = 'batch'
            else:
                boot = root/'host-service.json'
                if not private(boot) or boot.stat().st_size > 65536:
                    return None
                instance = json.loads(boot.read_text())['instance']
                if not re.fullmatch('[a-f0-9]{32}', instance):
                    return None
                name, kind = 'cx-workflow-'+instance, 'workflow'
            template = '{{index .Config.Labels "io.cx.'+kind+'.instance"}} {{.State.Running}} {{.State.FinishedAt}}'
            result = subprocess.run(['docker', 'inspect', '--format', template, name],
                                    capture_output=True, text=True, timeout=3)
            stop = 0
            if result.returncode == 0:
                label, running, finished = result.stdout.split()
                if label == instance and running == 'false' and finished.endswith('Z'):
                    stop = int(datetime.datetime.fromisoformat(finished).timestamp())
            elif absent(result, name):
                stop = first_gone(marker, instance)
            began = marker.lstat().st_mtime_ns // 1_000_000_000
            if stop > 0 and stop >= began:
                # The first look can be days late, and a refused recovery starts
                # an old container again. A start cannot outlive its action, so
                # later conversations never belong to it.
                return min(stop, began+start_seconds(state))
            return None
        return orphan_end(marker, start)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError, subprocess.SubprocessError):
        pass
    return None


def native_claim(data_home, agent, identity, environment=None):
    """Distinguish an explicit claim from an unsettled history listing."""
    if not UUID.fullmatch(identity or '') or agent not in ('codex', 'claude'):
        return False
    files, uncertain = _ownership_files(data_home, agent)
    if identity+'.json' in files:
        return True
    if uncertain:
        return None
    history = Path(data_home)/'history'/agent
    environment = environment or os.environ.get('CX_ENV_HOME') or Path.home()/'.local/share/cx/environments'
    try:
        for name in files:
            if name.endswith('.starting'):
                marker = history/'cx-workflow-owned'/name
                if not began_elsewhere(history, agent, identity, marker) and not unrelated_start(history, agent, [identity], marker, environment):
                    return None
        # A claim can replace a marker while transcript or Docker checks run.
        if (history/'cx-workflow-owned'/'.mutation').exists():
            return None
        if (history/'cx-workflow-owned'/(identity+'.json')).exists():
            return True
    except OSError:
        return None
    return False


def start_message(data_home, agent, identity, environment=None):
    """Name the workflow whose start keeps a conversation closed, if known."""
    history = Path(data_home)/'history'/agent
    environment = environment or os.environ.get('CX_ENV_HOME') or Path.home()/'.local/share/cx/environments'
    try:
        for marker in sorted((history/'cx-workflow-owned').glob('*.starting')):
            if not private(marker) or marker.stat().st_size > 65536:
                continue
            owner = json.loads(marker.read_text())['workflowId']
            if (UUID.fullmatch(owner) and not began_elsewhere(history, agent, identity, marker)
                    and not unrelated_start(history, agent, [identity], marker, environment)):
                return (f'Workflow {owner[:8]} is starting. Try again in a few seconds. '
                        f'If this stays, run: cx workflows status {owner[:8]}')
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 'A workflow is starting. Try again in a few seconds.'


def displayed_claims(data_home, keys):
    """Only explicit ownership records establish membership for display."""
    claims = set()
    listings = {}
    for agent, identity in keys:
        if agent not in ('codex', 'claude') or not UUID.fullmatch(identity or ''):
            continue
        if agent not in listings:
            listings[agent], _ = _ownership_files(data_home, agent)
        if identity+'.json' in listings[agent]:
            claims.add((agent, identity))
    return claims


def _ownership_files(data_home, agent):
    root = Path(data_home) / 'history' / agent / 'cx-workflow-owned'
    try:
        if not root.exists():
            return set(), False
        if not private(root, True):
            return set(), True
        mutating = (root / '.mutation').exists()
        files = {file.name for file in root.iterdir()}
        return files, mutating or '.mutation' in files
    except OSError:
        return set(), True


def mark_notice_read(directory, workflow):
    notice = workflow.get('notice')
    if not directory or not UUID.fullmatch(workflow.get('id', '')) or not isinstance(notice, dict) or not re.fullmatch('[a-f0-9]{64}', notice.get('id', '')):
        return
    root = Path(directory)
    if not private(root, True):
        return
    temporary = root/(workflow['id']+'.read-'+str(os.getpid()))
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as output:
            output.write(notice['id']+'\n')
        os.replace(temporary, root/(workflow['id']+'.read'))
    except OSError:
        return
    finally:
        temporary.unlink(missing_ok=True)


def registry_for(data_home, context):
    """Resolve controls only from an opaque context and selected host data root."""
    if not isinstance(context, str) or not re.fullmatch('[a-f0-9]{64}', context):
        return None
    parent = Path(data_home)/'workflows'
    root = parent/context
    try:
        if not private(parent, True) or not private(root, True) or root.resolve() != root.absolute():
            return None
        return root
    except OSError:
        return None


def supplement_projection(row, store):
    """Read timing and pending dispatch evidence only from the matching private store."""
    root = store/'workflows'/row['id']
    try:
        if not private(root.parent, True) or not private(root, True):
            return
        path = root/'state.json'
        if path.exists() and private(path) and path.stat().st_size <= 8*1024*1024:
            state = json.loads(path.read_text())
            if state.get('id') != row['id']:
                return
            # A kill can leave the projection behind either hook consumption
            # or publication of the durable foreground proof.
            if row.get('nextCommand') and row.get('action') == (state.get('active') or {}).get('id'):
                command = next_command(state, row['status'], row['nextCommand'].startswith('cx workflows'), root, state.get('status'), ends_deleted(row['nextCommand']))
                if command and command != row['nextCommand']:
                    row.update(nextCommand=command, summary=recovery_summary(command))
                    if row.get('notice'):
                        row['notice']['summary'] = row['summary']
            if not row.get('authorizedAt'):
                row['authorizedAt'] = state.get('authorizedAt')
                row['reportedAt'] = state.get('updated')
        if not row.get('authorizedAt') and private(root/'events.jsonl'):
            with (root/'events.jsonl').open('rb') as journal:
                row['authorizedAt'] = json.loads(journal.readline(65536)).get('at')
    except (OSError, ValueError, AttributeError, RecursionError):
        pass


def supplement_projections(data_home, rows):
    pending = {}
    for row in rows:
        command = row.get('nextCommand')
        if not row.get('authorizedAt') or command and (row.get('action') or ends_deleted(command)):
            pending.setdefault(row['context'], []).append(row)
    if not pending:
        return
    try:
        home = Path(os.environ.get('CX_ENV_HOME') or Path.home()/'.local/share/cx/environments').resolve()
        with os.scandir(home) as entries:
            for index, entry in enumerate(entries):
                if index >= 8192 or not pending:
                    break
                # Match the launcher's opaque context without trusting paths in projections.
                context = hashlib.sha256(os.fsencode(data_home)+b'\0'+os.fsencode(entry.path)).hexdigest()
                if context in pending and entry.is_dir(follow_symlinks=False):
                    for row in pending.pop(context):
                        supplement_projection(row, Path(entry.path))
    except (OSError, RuntimeError):
        pass


def read_all_projections(data_home):
    parent = Path(data_home)/'workflows'
    try:
        if not private(parent, True):
            return []
        contexts = sorted(path.name for path in parent.iterdir() if re.fullmatch('[a-f0-9]{64}', path.name))[:64]
        rows, snapshot = [], {}
        for context in contexts:
            root = registry_for(data_home, context)
            if root:
                rows.extend(read_projections(root, context, snapshot)[:256-len(rows)])
            if len(rows) >= 256:
                break
        supplement_projections(data_home, rows)
        link_queues(data_home, rows)
        return rows
    except OSError:
        return []


def timestamp(value):
    if type(value) in (float, int):
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc)
    if isinstance(value, str) and value.endswith('Z'):
        value = value[:-1]+'+00:00'
    return datetime.datetime.fromisoformat(value)


def span(rows):
    """When the first of these workflows started, and when the last one ended. None while one goes on, or if a time is unknown."""
    def of(choose, values):
        try:
            return choose(values, key=timestamp)
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    over = all(row['status'] in OVER and row.get('ended') for row in rows)
    return dict(started=of(min, [row['started'] for row in rows if row.get('started')]), ended=of(max, [row['ended'] for row in rows]) if over else None)


def elapsed_seconds(start, end=None):
    try:
        finish = timestamp(end) if end is not None else datetime.datetime.now(datetime.timezone.utc)
        return max(0, int((finish - timestamp(start)).total_seconds()))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def duration(seconds):
    if seconds is None:
        return '-'
    return f'{seconds//3600:d}:{seconds//60%60:02d}:{seconds%60:02d}'


def display_text(value, limit=100):
    # Runtime output is already redacted. Repeat its patterns for older stores
    # and remove terminal escapes before rendering any host-local text.
    value = ''.join(c for c in str(value) if c.isprintable())
    # Not inside a word such as task-scheduler, as in cx-workflow. What looks like a real key counts everywhere, because a line break
    # or an escape in front of it can be gone.
    value = re.sub(r'(?:(?<![a-z0-9])|(?<=\\[nrt]))sk-[\w-]{8,}|sk-(?=[\w-]*\d)[\w-]{24,}|gh[pousr]_[a-z0-9]{8,}|github_pat_\w{8,}|bearer\s+\S+',
                   '[REDACTED]', value, flags=re.I)
    value = re.sub(r'((?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*)\S+',
                   r'\1[REDACTED]', value, flags=re.I)
    return value[:limit]


# These need more than words: an approval, a limit or a look at GitHub.
NEEDS_BRIEF = re.compile('Approve sensitive paths |Correction round limit reached|PR merge conflict[.] Correction round|'
                         r'(?:Three|\d+) consecutive failures of |PR catch-up limit reached|GitHub still reports behind|'
                         'Authorize push in the brief|The base branch moved[.] Authorize push|Merge confirmed|'
                         'The local check "[^"]*" (?:cannot start|did not finish)')


# The owner has to do something on GitHub first. An answer then lets the workflow go on, but no assistant can give it.
OWNER_ACTS = re.compile('was closed on GitHub without a merge|was merged on GitHub without the last work of CX|closes another issue on GitHub|has a merge queue, which CX does not use|'
                        'GitHub does not run the required check')


def open_question(state):
    """The question that stops a workflow, in full, with an identity of its own."""
    if state.get('status') != 'blocked' or type(state.get('revision')) is not int:
        return
    known = state.get('question')
    if isinstance(known, dict) and type(known.get('number')) is int:
        words, number = known.get('text'), known['number']
    else:
        # Before CX 2.7.0, an old reason could stay in front of the next question.
        number = None
        words, decided = str(state.get('error') or ''), str(state.get('decisions') or '')
        given = (state.get('brief') or {}).get('decisions') or []
        if not words or any(plain_words(words)[:200] in str(item) for item in given):
            words = decided
        elif state['revision'] > 1 and '?' in decided and decided not in words:
            words += ' Last decision: ' + decided
    words = plain_words(words) or 'How should CX proceed?'
    github = state.get('github') or {}
    # Without an unfinished step, an answer is a decision in the brief.
    # The same applies to the question whether an issue is complete, which can still be open after the merge.
    settled = not (state.get('active') or github.get('intent') or github.get('merge') and not (github.get('completion') or {}).get('asked'))
    question = dict(id=str(number) if number else 'x' + hashlib.sha256(json.dumps([state['revision'], words]).encode()).hexdigest()[:12],
                    revision=state['revision'], text=words, answerable=settled and not NEEDS_BRIEF.search(words))
    if question['answerable'] and OWNER_ACTS.search(words):
        question['ownerActs'] = True
    if isinstance(known, dict) and known.get('onlyOwner') is True:
        question['onlyOwner'] = True
    if isinstance(known, dict) and isinstance(known.get('raise'), list):  # It stands still at a limit, and goes on by itself with one of these tiers.
        question['raise'] = [tier for tier in ('standard', 'extended', 'marathon') if tier in known['raise']]
    looked = known.get('states') if isinstance(known, dict) else None
    if isinstance(looked, dict) and isinstance(looked.get('states'), list) and re.fullmatch(r'[0-9T:Z-]{10,20}', str(looked.get('at'))):
        question['states'] = dict(at=looked['at'], states=[display_text(item, 400) for item in looked['states'][:20] if isinstance(item, str)])
    if state.get('atLimit'):  # Also if no tier would help, for example at a limit that the owner has set.
        question['limit'] = True
    if re.search(r'it is not confirmed that issue #\d+ is complete', words):
        question['proof'] = True
    # Only the check of CX saves files with a question. The words alone can come from an assistant.
    files = known.get('files') if settled and isinstance(known, dict) else None
    if isinstance(files, list) and 0 < len(files) <= 200 and all(isinstance(name, str) and name for name in files):
        one = len(files) == 1
        question.update(files=files, plain='CX treats ' + ('this file as sensitive, because of its name or place' if one else 'these files as sensitive, because of their names or places')
                        + ': ' + plain_words(', '.join(files)) + '. May the pull request contain ' + ('it?' if one else 'them?'))
    return question


def plain_words(value):
    words = display_text(' '.join(str(value or '').split()), 4001)
    return words if len(words) <= 4000 else words[:3999] + '…'


def workflow_heads(state):
    """The base and the newest commit of the work. The second is missing before the first commit."""
    head = state.get('currentHead') or (state.get('accepted') or {}).get('head')
    return dict(baseHead=state.get('base'), workHead=state.get('workHead'), candidateHead=head if head and head != state.get('base') else None)


def save_folders(home, identity, folders):
    """The added folders of a batch, for every later start. The containers cannot write here, so none of them can add one."""
    directory = Path(home)/'workflow-folders'
    if not folders or (directory/identity).is_file():  # Those of the first start count.
        return
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory/identity, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as file:
        file.write(folders + '\n')


def save_login(home, identity, file):
    """The token file of a batch, for every later start. Only its path is saved, and the last one that somebody gave counts."""
    if not file:
        return
    directory = Path(home)/'workflow-logins'
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory/identity, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as target:
        target.write(os.path.realpath(file) + '\n')


def saved_login(home, identity):
    """The token file that a batch was started with, or None. One that was handed over before CX 2.7.4 has it in its record."""
    if not re.fullmatch(r'[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}', identity or ''):
        return None
    with suppress(OSError, ValueError, AttributeError):
        file = (Path(home)/'workflow-logins'/identity).read_text().strip()
        if os.path.isfile(file):
            return file
    with suppress(OSError, ValueError, AttributeError):
        file = (json.loads((Path(home)/'supervisor'/f'{identity}.json').read_text()).get('settings') or {}).get('CX_GH_TOKEN_FILE')
        if file and os.path.isfile(file):
            return file
    return None


def own_scope():
    """systemd ends everything that belongs to the bot when the bot restarts. Long work gets a group of its own."""
    command = ['systemd-run', '--user', '--scope', '--quiet', '--collect']
    if not os.environ.get('INVOCATION_ID') or not shutil.which('systemd-run'):
        return []
    try:
        tried = subprocess.run([*command, 'true'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return [] if tried.returncode else command


def progress_mark(state):
    """Changes with each new step, commit, result, write or question. Reading the same state again changes nothing."""
    active, github = state.get('active') or {}, state.get('github') or {}
    seen, preset = github.get('snapshot') or {}, state.get('preset') or {}
    ci = seen.get('checks') or {}
    parts = [state.get('status'), state.get('next'), state.get('revision'), state.get('corrections'), active.get('id'), active.get('phase'),
             active.get('checkRunning'), state.get('currentHead'), (state.get('accepted') or {}).get('head'),
             [[row.get('name'), row.get('head'), row.get('code')] for row in state.get('checks') or []],
             github.get('pr'), seen.get('head'), seen.get('state'), [ci.get(key) for key in ('successful', 'missing', 'generation')],
             [[row.get('kind'), row.get('outcome')] for row in github.get('writes') or []], (github.get('intent') or {}).get('kind'),
             bool(github.get('merge')), preset.get('rounds'), preset.get('authored'), preset.get('posted'), state.get('questions'),
             len(state.get('sessions') or []), bool((state.get('cleanup') or {}).get('finished'))]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def work_mark(state):
    """Changes only with finished work. A step that starts and fails again changes nothing here, also not the round that it began."""
    github, preset = state.get('github') or {}, state.get('preset') or {}
    parts = [state.get('revision'), state.get('currentHead'), (state.get('accepted') or {}).get('head'),
             [[row.get('name'), row.get('head'), row.get('code')] for row in state.get('checks') or []],
             [[row.get('kind'), row.get('outcome')] for row in github.get('writes') or [] if row.get('outcome') == 'confirmed'], github.get('pr'), bool(github.get('merge')),
             preset.get('rounds'), preset.get('authored'), preset.get('posted'), state.get('questions')]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def workflow_summary(state, project, snapshot=None):
    active = state.get('active') or {}
    status = 'interrupted' if interrupted_session(state, {} if snapshot is None else snapshot) else state['status']
    brief = state.get('brief') or {}
    task = display_text(brief.get('task') or '').strip()
    if not task and status not in ('completed', 'cancelled', 'failed'):
        status = 'stale'
    running = status in ('running', 'waiting', 'initializing') or (
        status == 'ready' and bool(active or state.get('consumer')))
    workers = [s for s in state.get('sessions', []) if active and
               s.get('actionId') == active.get('id') and s.get('status') in ('starting', 'running')]
    worker = workers[-1] if running and workers else {}
    identity = worker.get('id') or worker.get('nativeId') or active.get('session')
    role = worker.get('role') or active.get('role')
    if active.get('phase') == 'review':
        role = role or 'coordinator'
        identity = identity or state.get('coordinator')
    elif active.get('phase') == 'implement':
        role = role or ('coordinator' if active.get('nativeSpawn') else 'implementer')
    checks = state.get('checks') or []
    head = active.get('head') or state.get('currentHead') or (state.get('accepted') or {}).get('head')
    if not head and checks:
        head = checks[-1].get('head')
    required = [check['name'] for check in brief.get('checks') or []]
    results = {check.get('name'): check.get('code') for check in checks if check.get('head') == head}
    failed = next((name for name in required if name in results and results[name] != 0), None)
    last_check = '-'
    if failed:
        last_check = 'fail:' + display_text(failed, 120)
    elif running and active.get('checkRunning'):
        last_check = 'running'
    elif head and required and all(results.get(name) == 0 for name in required):
        last_check = 'pass'
    pr = (state.get('github') or brief.get('github') or {}).get('pr')
    report = state.get('issueReport')
    extra = {}
    if status == 'waiting' and state.get('waitReason'):
        extra['waitReason'] = display_text(state['waitReason'], 240)
    if state.get('awaitsPlace') and status in ('ready', 'running', 'waiting'):
        extra.update(awaitsPlace=True, waitReason='a free place in this queue')
    if tier_of(state) != 'standard':
        extra['tier'] = tier_of(state)
    if state.get('rests') and status in ('ready', 'running', 'waiting'):
        extra.update(rests=display_text(state['rests'], 40), waitReason='the next day, because this queue has used what you allow for one day')
    idle = (state.get('github') or {}).get('noMachine')
    if isinstance(idle, dict):  # GitHub gave the checks of the last commit no machine, although the work goes on.
        extra['noMachine'] = display_text(idle.get('reason') or 'GitHub names no reason', 300)
    stumbles = state.get('stumbles')
    if isinstance(stumbles, dict) and stumbles.get('until') and status in ('ready', 'running'):
        extra['waitReason'] = 'the next try of this step, because it failed: ' + display_text(stumbles.get('reason') or '', 200)
        extra['stumbles'] = dict(count=stumbles['count'] if type(stumbles.get('count')) is int else 0, reason=display_text(stumbles.get('reason') or '', 400), until=display_text(stumbles['until'], 40))
    outage = state.get('outage')
    if isinstance(outage, dict) and status in ('ready', 'running', 'waiting') and state.get('consumer'):  # It repeats a request until GitHub answers.
        extra['outage'] = dict(since=display_text(outage.get('since') or '', 40), error=display_text(outage.get('error') or '', 240))
        extra['waitReason'] = 'GitHub, which does not answer since ' + extra['outage']['since']
    if type(state.get('measuredTokens')) is int:
        extra['tokens'] = state['measuredTokens']
    totals = state.get('measurements')
    if isinstance(totals, dict):
        extra['measurements'] = {
            role: {key: values.get(key) if type(values.get(key)) is int else None
                   for key in ('input', 'output', 'cached', 'wallMs')}
            for role, values in totals.items()
            if role in ('coordinator', 'implementer', 'reviewer') and isinstance(values, dict)}
    if isinstance(report, dict):
        counts = report.get('checks') or {}
        summary = dict(outcome=display_text(status, 32), pr=pr if type(pr) is int else None,
                       mergeSha=display_text(report['mergeSha'], 64) if report.get('mergeSha') else None,
                       rounds=report.get('rounds') if type(report.get('rounds')) is int else 0,
                       checks={key: counts.get(key) if type(counts.get(key)) in (bool, int) else None
                               for key in ('passed', 'failed', 'ci')})
        for key in ('failures', 'decisionsNeeded'):
            summary[key] = [display_text(item, 240) for item in report.get(key, [])[:32]]
        extra['issueReport'] = summary
    question = open_question(state)
    if question:
        extra['question'] = question
    if state.get('runLimitPause') and (status == 'paused' or state.get('savedStatus') == 'paused'):
        extra['runLimit'] = True
        if (brief.get('limits') or {}).get('runSeconds'):
            extra['ownLimit'] = True
    if state.get('savedStatus'):
        extra['savedStatus'] = display_text(state['savedStatus'], 32)
    if state.get('error') and status in ('needs-recovery', 'interrupted', 'failed', 'paused'):
        extra['stopReason'] = display_text(' '.join(str(state['error']).split()), 400)
    if any(type(count) is int and count >= 2 for count in (state.get('refusals') or {}).values()):
        extra['refused'] = True
    if isinstance(state.get('escalation'), dict):
        extra['escalation'] = display_text(state['escalation'].get('kind') or 'limit', 32)
    if active.get('checkRunning') and running:
        extra['checking'] = True
    if UUID.fullmatch(str(state.get('batchId') or '')):
        extra['batch'] = state['batchId']
        if status in ('paused', 'ready', 'waiting', 'interrupted') and state.get('batchContinue'):
            extra['queued'] = True  # The running batch takes it back as soon as it has a place.
        elif status == 'paused' and state.get('batchRevisionPending'):
            extra['revised'] = True  # The owner revised it, and resumes the batch.
    return dict(**extra, project=display_text(project), id=state['id'], shortId=state['id'][:8],
                task=task or 'Unknown workflow '+state['id'][:8], state=display_text(status, 32),
                phase=display_text(active.get('phase') or state.get('next') or '-', 32),
                updated=display_text(state.get('updated') or state.get('authorizedAt') or '', 40),
                running=running, worker=display_text(role or '-') if running else '-',
                workerId=display_text(identity, 128) if running and identity else None,
                elapsedSeconds=elapsed_seconds(state.get('authorizedAt'), None if running else state.get('updated')),
                lastCheck=last_check, progress=progress_mark(state), work=work_mark(state), revision=state.get('revision') if type(state.get('revision')) is int else None,
                **{key: display_text(value, 64) if value else None for key, value in workflow_heads(state).items()},
                **{name: value if isinstance(value, str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', value) else None
                   for name, value in (('cli', (state.get('identity') or {}).get('platform')), ('account', (state.get('identity') or {}).get('account')))},
                pr=pr if type(pr) is int else None)


if __name__ == '__main__':
    import sys
    # Only pass exact, one-use marker names to the history-only utility.
    directory, environment = sys.argv[1:]
    ends = [(file.name, start_end(file, environment)) for file in Path(directory).glob('*.starting')]
    print(','.join(name if end == 0 else f'{name}={end}' for name, end in ends if end is not None))
