"""Bounded host-only workflow projection reader; no native RPC or model calls."""
import json
import os
from pathlib import Path
import re
import stat

UUID = re.compile(r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')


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
        for file in sorted(root.iterdir())[:256]:
            if file.suffix != '.json' or not UUID.fullmatch(file.stem) or not private(file) or file.stat().st_size > 512*1024:
                continue
            try:
                row = json.loads(file.read_text())
                if not isinstance(row, dict) or row.get('schema') != 1 or row.get('context') != context or row.get('id') != file.stem or row.get('platform') not in ('codex', 'claude'):
                    continue
                if not isinstance(row.get('status'), str) or len(row['status']) > 240 or not isinstance(row.get('title'), str) or len(row['title']) > 240 or not isinstance(row.get('updated'), (int, float)):
                    continue
                sessions = row.get('sessions', [])
                if not isinstance(sessions, list) or len(sessions) > 1024:
                    continue
                row['sessions'] = [s for s in sessions if isinstance(s, dict) and s.get('agent') == row['platform'] and (s.get('id') is None or (isinstance(s.get('id'), str) and UUID.fullmatch(s['id'])))]
                notice = row.get('notice')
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
    sources = {(r['agent'], r['id']): r for r in native}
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
                child = dict(sources[key], workflow_owned=workflow['status'] not in ('completed', 'cancelled'), workflow=workflow['id'], role=session.get('role', ''), workflow_status=session.get('status', ''))
                children.append(child)
        parent = dict(kind='workflow', agent=workflow['platform'], id=workflow['id'], name=workflow.get('title', workflow['id']), project='', updated=workflow.get('updated', 0), status=workflow['status'], summary=workflow.get('summary', ''), sessions=workflow['sessions'], delivery=workflow.get('delivery', 'awaiting-user-interaction'), unread=workflow.get('unread', False), notice=workflow.get('notice'))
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
    """Conservative runtime ownership check independent of the display projection."""
    if not UUID.fullmatch(identity or '') or agent not in ('codex', 'claude'):
        return False
    root = Path(data_home) / 'history' / agent / 'cx-workflow-owned'
    try:
        if not root.exists():
            return False
        if not private(root, True) or (root / '.mutation').exists():
            return True
        return any(file.name.endswith('.starting') or file.name == identity+'.json' for file in root.iterdir())
    except OSError:
        return True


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
