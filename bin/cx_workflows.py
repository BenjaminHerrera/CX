"""Bounded host-only workflow projection reader; no native RPC or model calls."""
import json
import math
import os
from pathlib import Path
import re
import stat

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


def read_projections(directory, context):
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


def grouped(native, projections, expanded, predicate, sort_key, reverse=False):
    sources = {(r['agent'], r['id']): r for r in native if r.get('kind') != 'workflow'}
    membership = set()
    groups = []
    for workflow in projections:
        children = []
        for session in workflow['sessions']:
            if session.get('id') is None:
                continue
            key = session['agent'], session['id']
            membership.add(key)
            if key in sources:
                child = dict(sources[key], workflow_owned=workflow['status'] not in ('completed', 'cancelled'), workflow=workflow['id'], role=session.get('role', ''), workflow_status=session.get('status', ''), workflow_context=workflow.get('context'))
                children.append(child)
        parent = dict(kind='workflow', archived=workflow.get('archived') is True, agent=workflow['platform'], id=workflow['id'], name=workflow.get('title', workflow['id']), project='', updated=workflow.get('updated', 0), status=workflow['status'], summary=workflow.get('summary', ''), recovery=workflow.get('recovery', ''), sessions=workflow['sessions'], delivery=workflow.get('delivery', 'awaiting-user-interaction'), parent_delivery=workflow.get('parent'), unread=workflow.get('unread', False), notice=workflow.get('notice'), workflow_context=workflow.get('context'))
        if predicate(parent) or any(predicate(child) for child in children):
            groups.append((parent, children))
    groups += [(row, []) for key, row in sources.items() if key not in membership and predicate(row)]
    groups.sort(key=lambda group: sort_key(group[0]), reverse=reverse)
    result = []
    for parent, children in groups:
        result.append(parent)
        if parent.get('kind') == 'workflow' and parent['id'] in expanded:
            result += sorted(children, key=sort_key, reverse=reverse)
    return result


def native_owned(data_home, agent, identity):
    """Read ownership afresh for actions, refusing even when ownership is uncertain."""
    if not UUID.fullmatch(identity or '') or agent not in ('codex', 'claude'):
        return False
    files, uncertain = _ownership_files(data_home, agent)
    return uncertain or identity+'.json' in files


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
        return files, mutating or any(name.endswith('.starting') for name in files)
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


def read_all_projections(data_home):
    parent = Path(data_home)/'workflows'
    try:
        if not private(parent, True):
            return []
        contexts = sorted(path.name for path in parent.iterdir() if re.fullmatch('[a-f0-9]{64}', path.name))[:64]
        rows = []
        for context in contexts:
            root = registry_for(data_home, context)
            if root:
                rows.extend(read_projections(root, context)[:256-len(rows)])
            if len(rows) >= 256:
                break
        return rows
    except OSError:
        return []


def elapsed_seconds(start, end=None):
    from datetime import datetime, timezone
    try:
        finish = datetime.fromisoformat(end) if end else datetime.now(timezone.utc)
        return max(0, int((finish - datetime.fromisoformat(start)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def duration(seconds):
    if seconds is None:
        return '-'
    return f'{seconds//3600:d}:{seconds//60%60:02d}:{seconds%60:02d}'


def display_text(value, limit=100):
    # Runtime output is already redacted. Repeat its patterns for older stores
    # and remove terminal escapes before rendering any host-local text.
    value = ''.join(c for c in str(value) if c.isprintable())
    value = re.sub(r'sk-[\w-]{8,}|gh[pousr]_[a-z0-9]{8,}|github_pat_\w{8,}|bearer\s+\S+',
                   '[REDACTED]', value, flags=re.I)
    value = re.sub(r'((?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*)\S+',
                   r'\1[REDACTED]', value, flags=re.I)
    return value[:limit]


def workflow_summary(state, project):
    active = state.get('active') or {}
    status = state['status']
    running = status in ('running', 'waiting', 'initializing') or (
        status == 'ready' and bool(active or state.get('consumer')))
    workers = [s for s in state.get('sessions', []) if active and
               s.get('actionId') == active.get('id') and s.get('status') in ('starting', 'running')]
    worker = workers[-1] if running and workers else {}
    identity = worker.get('id') or worker.get('nativeId') or active.get('session')
    checks = state.get('checks') or []
    code = checks[-1].get('code') if checks else state.get('lastCheckCode', 'none')
    pr = (state.get('github') or state['brief'].get('github') or {}).get('pr')
    return dict(project=display_text(project), id=state['id'], shortId=state['id'][:8],
                task=display_text(state['brief']['task']), state=display_text(status, 32),
                phase=display_text(active.get('phase') or state.get('next') or '-', 32),
                running=running, worker=display_text(worker.get('role') or '-') if running else '-',
                workerId=display_text(identity, 128) if running and identity else None,
                elapsedSeconds=elapsed_seconds(state.get('authorizedAt'), None if running else state.get('updated')),
                lastCheck=None if code == 'none' else 'pass' if code == 0 else 'fail',
                pr=pr if type(pr) is int else None)
