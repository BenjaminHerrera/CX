"""Host-only conversation handoffs. The SSH protocol has no handoff operations."""
import contextlib
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shlex
import socket
import stat
import subprocess
import tempfile
import time
import tomllib
import uuid

from cx_scratch import ARCHIVE_LIMIT, OVER_LIMIT
from cx_conversation import ConversationFile, LINE_LIMIT, process_start, redact

REPORT_LIMIT = 8192  # Three JSON-escaped names of 255 bytes fit.
SSH_KEYS = ('CX_SSH_BRIDGE_DIR', 'CX_SSH_HOST', 'CX_SSH_MOUNT_PATH', 'CX_SSH_MOUNT_MODE',
            'CX_SSH_REMOTE_DIRECTORY', 'CX_SSH_MCP', 'CX_SSH_INSTRUCTIONS')
ALIASES = {'-s': '--sandbox', '-a': '--ask-for-approval', '-m': '--model', '-p': '--profile', '-c': '--config', '-C': '--cd'}
CODEX = {'--config', '--profile', '--sandbox', '--ask-for-approval', '--model', '--enable', '--disable', '--cd', '--local-provider', '--add-dir'}
CLAUDE = {'--model', '--effort', '--permission-mode', '--settings', '--setting-sources',
          '--allowedTools', '--disallowedTools', '--tools', '--fallback-model', '--max-turns', '--max-budget-usd',
          '--plugin-dir', '--add-dir', '--agent', '--mcp-config'}
CLAUDE_LISTS = {'--allowedTools', '--disallowedTools', '--tools', '--mcp-config', '--add-dir'}
WRITABLE_ROOTS = 'sandbox_workspace_write.writable_roots'
CONFIG = re.compile(
    r'(?:model|model_provider|model_reasoning_effort|model_reasoning_summary|model_context_window|'
    r'model_auto_compact_token_limit|approval_policy|sandbox_mode|model_verbosity|service_tier|'
    r'web_search|personality|sandbox_workspace_write\.network_access|features\.[\w-]+)'
    r'\s*=\s*["\047]?[\w.-]+["\047]?')
SWITCHES = {'codex': {'--search', '--strict-config', '--oss'}, 'claude': {'--strict-mcp-config'}}
# Missing values of these options can change the assistant's authority or instructions.
LIMITING = {'--agents', '--system-prompt', '--append-system-prompt', '--system-prompt-file',
            '--append-system-prompt-file', '--permission-prompt-tool', '--bare',
            '--remote', '--cloud', '--worktree', '--permissions', '--permission-profile'}


class UnsupportedApproval(ValueError):
    """The RPC supports a policy that the interactive CLI cannot enforce."""


APPROVAL_WARNING = ('Codex cannot resume on the computer with the untrusted approval policy. '
                    'Continue in Discord. CX has kept your restrictions.')


def check_terminal_policy(flags):
    if dict(flags).get('--ask-for-approval') == 'untrusted':
        raise UnsupportedApproval(APPROVAL_WARNING)


def native_args(flags):
    result = []
    for flag, value in flags:
        if flag in ('missing', 'unsupported'):
            continue
        result.append(flag)
        if value is not None:
            result.extend(value if isinstance(value, list) else [value])
    return result


def options(args, agent, project):
    """Only host arguments may select mounts. Never persist positional text or inline credentials."""
    native, mounts, flags = False, [], []
    args = deque(args)
    while args:
        arg = args.popleft()
        if arg == '--':
            if native:
                break
            native = True
            continue
        key, sep, value = arg.partition('=')
        if agent == 'codex' and arg[:2] in ALIASES and len(arg) > 2 and arg[2] != '=':
            key, sep, value = arg[:2], '=', arg[2:]
        if agent == 'codex':
            key = ALIASES.get(key, key)
        elif key == '-m':
            key = '--model'
        if (not native and key in ('--account', '--agent')) or key in ('--resume', '--session-id', '-r'):
            if not sep and args and not args[0].startswith('-'):
                args.popleft()
            continue
        if key in SWITCHES[agent]:
            flags.append([key, None])
            continue
        if key == '--dangerously-bypass-approvals-and-sandbox' and agent == 'codex':
            flags += [['--sandbox', 'danger-full-access'], ['--ask-for-approval', 'never']]
            continue
        if key == '--dangerously-skip-permissions' and agent == 'claude':
            flags.append(['--permission-mode', 'bypassPermissions'])
            continue
        if key == '--approve-for-me' and agent == 'codex':
            flags += [['--sandbox', 'workspace-write'], ['--ask-for-approval', 'on-request']]
            continue
        if key in ('--allowed-tools', '--disallowed-tools'):
            key = '--allowedTools' if key == '--allowed-tools' else '--disallowedTools'
        if key in ('--add-dir', '--add-file') and not native:
            mounts.append([key, str((Path(project) / (value if sep or not args else args.popleft())).resolve())])
        elif key in (CODEX if agent == 'codex' else CLAUDE):
            value = value if sep or not args else args.popleft()
            if agent == 'claude' and key in CLAUDE_LISTS:
                values = [value]
                while args and not args[0].startswith('-'):
                    values.append(args.popleft())
                if any(redact(item) != item or (key == '--mcp-config' and item.lstrip().startswith('{')) for item in values):
                    flags.append(['unsupported', key])
                else:
                    flags.append([key, values])
            elif key == '--config' and value.partition('=')[0].strip() == WRITABLE_ROOTS:
                try:
                    roots = tomllib.loads('paths=' + value.partition('=')[2])['paths']
                    if not isinstance(roots, list) or not all(isinstance(path, str) and redact(path) == path for path in roots):
                        raise ValueError
                    flags.append([key, WRITABLE_ROOTS + '=' + json.dumps(roots, ensure_ascii=False)])
                except ValueError:
                    flags.append(['unsupported', '--config ' + WRITABLE_ROOTS])
            elif key == '--config' and not CONFIG.fullmatch(value):
                name = value.partition('=')[0].strip()
                label = name if re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_.-]{0,80}', name) else ''
                # Codex 0.180 ignores the legacy tools.web_search key.
                if label == 'tools.web_search':
                    flags.append(['missing', '--config tools.web_search'])
                    continue
                limiting = not label or re.search(r'sandbox|approval|permission|policy|instructions|tools|hooks|mcp|profile|network|rules', label)
                flags.append(['unsupported' if limiting else 'missing', ('--config ' + redact(label)).strip()])
            elif key == '--settings' and value.lstrip().startswith('{'):
                flags.append(['unsupported', key])
            elif redact(value) != value:
                flags.append(['unsupported' if key in ('--profile', '--settings') else 'missing', key])
            elif key == '--config' and value.partition('=')[0].strip() in ('sandbox_mode', 'approval_policy'):
                name, _, setting = value.partition('=')
                flags.append(['--sandbox' if name.strip() == 'sandbox_mode' else '--ask-for-approval', setting.strip(' "\047')])
            else:
                flags.append([key, value])
        elif key.startswith('-') and key != '-':
            label = key if re.fullmatch(r'--?[a-zA-Z][a-zA-Z0-9-]{0,70}', key) else 'CLI option'
            limiting = key in LIMITING or re.search(r'permission|sandbox|approval|restrict|deny|policy|limit', key)
            flags.append(['unsupported' if limiting else 'missing', redact(label)])
    return mounts, flags


def open_native(home, path):
    """Open a file in the data home without following container-controlled links."""
    parent = os.open(home, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        for part in path.relative_to(home).parts[:-1]:
            if part == '..':
                raise ValueError('Unexpected path outside data home')
            child = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)


def transcript(home, agent, identity):
    root = Path(home) / 'history' / agent
    pattern = f'sessions/*/*/*/*-{identity}.jsonl' if agent == 'codex' else f'projects/*/{identity}.jsonl'
    return next(root.glob(pattern), None)


def claude_choice(data):
    """Read native confirmations only. Never interpret a prompt as a setting."""
    if data.get('rowSource') != 'local' or not isinstance(data.get('message'), dict):
        return
    content = data['message'].get('content')
    if not isinstance(content, str) or len(content) > 500:
        return
    match = re.fullmatch(r'<local-command-stdout>Set model to `([^\n`]+)`'
                         r'(?: for this session only| and saved as your default for new sessions)?'
                         r'(?: with `([a-z]+)` effort)?</local-command-stdout>', content)
    if match:
        data.update(model=claude_model(match[1]), effort=match[2])
    match = re.fullmatch(r'<local-command-stdout>Set effort level to `?([a-z]+)`?'
                         r'(?: \((?:this session only|saved as your default for new sessions)\))?'
                         r'(?:: [^<]*)?</local-command-stdout>', content)
    if match:
        data['effort'] = match[1]


CLAUDE_VERSION = re.compile(r'([A-Za-z]+) (\d+(?:\.\d+)?)( \(1M context\))?(?: \(default\))?')


def claude_model(label):
    version = CLAUDE_VERSION.fullmatch(label)
    if version:
        model = 'claude-' + version[1].lower() + '-' + version[2].replace('.', '-')
        return model + '[1m]' if version[3] else model
    return label


def history(home, agent, identity, *, provider_only=False, choice=None):
    """Read only bounded native setting fields. No arbitrary arguments, paths or policy grants."""
    result = {}
    offset = 0
    if choice:
        result['--model'] = choice['model']
        if choice.get('effort'):
            result['--effort'] = choice['effort']
    with contextlib.suppress(OSError, RuntimeError):
        path = transcript(home, agent, identity)
        if not path:
            return result
        fd = open_native(home, path)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return result
            # A long tool run can leave the last permission change far behind
            # the tail. Bound memory per record and stop at the initial EOF.
            if (choice and choice.get('inode') == info.st_ino
                    and isinstance(choice.get('offset'), int) and choice['offset'] <= info.st_size):
                offset = choice['offset']
            remaining = info.st_size
            while remaining:
                line = stream.readline(min(remaining, LINE_LIMIT + 1))
                if not line or len(line) > LINE_LIMIT:
                    raise ValueError('Could not verify conversation settings')
                remaining = 0 if provider_only else remaining - len(line)
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict):
                    continue
                if agent == 'codex':
                    data = row.get('payload')
                    if provider_only:
                        if (row.get('type') == 'session_meta' and isinstance(data, dict)
                                and data.get('id') == identity and data.get('model_provider') in ('ollama', 'lmstudio')):
                            result['--local-provider'] = data['model_provider']
                        break
                    if row.get('type') != 'turn_context' or not isinstance(data, dict):
                        continue
                    sandbox = data.get('sandbox_policy')
                    if isinstance(sandbox, dict) and sandbox.get('type') in ('read-only', 'workspace-write', 'danger-full-access'):
                        result['--sandbox'] = sandbox['type']
                    if data.get('approval_policy') in ('untrusted', 'on-request', 'never'):
                        result['--ask-for-approval'] = data['approval_policy']
                else:
                    if row.get('sessionId') != identity or row.get('isSidechain'):
                        continue
                    data = dict(row)
                    if row.get('type') == 'assistant' and isinstance(row.get('message'), dict):
                        data['model'] = row['message'].get('model')
                    if data.get('permissionMode') in ('default', 'manual', 'plan', 'dontAsk', 'acceptEdits', 'auto', 'bypassPermissions'):
                        result['--permission-mode'] = 'manual' if data['permissionMode'] == 'default' else data['permissionMode']
                if info.st_size - remaining <= offset:
                    continue
                if agent == 'claude':
                    claude_choice(data)
                model = data.get('model')
                if isinstance(model, str):
                    base = model.removesuffix('[1m]') if agent == 'claude' else model
                    if re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}', base):
                        result['--model'] = model
                effort = data.get('effort', data.get('effortLevel'))
                if effort in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'):
                    result['--effort'] = effort
                elif agent == 'codex' and 'effort' in data and effort is None:
                    result.pop('--effort', None)
    return result


def settings(agent, flags, recorded, profile_limits=()):
    pairs = [pair[:] for pair in flags]
    limits = dict(profile_limits)
    limits.update(pairs)
    for key, value in recorded.items():
        limit = limits.get(key)
        if key in ('--sandbox', '--ask-for-approval'):
            levels = (('read-only', 'workspace-write', 'danger-full-access') if key == '--sandbox'
                      else ('untrusted', 'on-request', 'never'))
            if limit is not None and (limit not in levels or levels.index(value) > levels.index(limit)):
                continue
        if key == '--permission-mode' and limit not in (None, 'bypassPermissions'):
            if limit in ('plan', 'dontAsk') or value == 'bypassPermissions':
                continue
            if value in ('acceptEdits', 'auto'):
                continue
        if key == '--model' and agent == 'codex':
            pairs = [[k, v] for k, v in pairs if k != '--config' or v.partition('=')[0].strip() != 'model']
        if key == '--effort' and agent == 'codex':
            pairs = [[k, v] for k, v in pairs if k != '--config' or v.partition('=')[0].strip() != 'model_reasoning_effort']
            pairs.append(['--config', 'model_reasoning_effort=' + json.dumps(value)])
        else:
            pairs = [[k, v] for k, v in pairs if k != key]
            pairs.append([key, value])
    return pairs


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(json.dumps(data).encode())
    os.replace(output.name, path)


class ScratchFailure:
    """Why /tmp was not copied. Always false, so that a reason never counts as a copy."""

    def __init__(self, reason='failed', folders=(), direct=None):
        self.reason, self.folders, self.direct = reason, folders, direct

    def __bool__(self):
        return False


def scratch_failure(report):
    """The container is untrusted. An unexpected report only means that the copy failed."""
    def amount(value, least):
        return type(value) is int and least <= value < 1 << 50
    try:
        data = json.loads(report)
        reason, folders, direct = data['reason'], data['folders'], data['direct']
        if (len(data) != 3 or reason not in ('size', 'files') or type(folders) is not list or len(folders) > 3
                or not (direct is None and not folders or amount(direct, 0))):
            raise ValueError
        for name, value in folders:
            if (not isinstance(name, str) or not 1 <= len(name) <= 255 or '/' in name or name in ('.', '..')
                    or not amount(value, 1)):
                raise ValueError
        values = [value for _, value in folders]
        if values != sorted(values, reverse=True):
            raise ValueError
    except (ValueError, TypeError, KeyError, RecursionError):
        return ScratchFailure()
    # Replace control characters now. Dropping them after redaction could join a secret.
    return ScratchFailure(reason, [(''.join(c if c.isprintable() else '?' for c in name), value)
                                   for name, value in folders], direct)


def scratch(path, pid, started):
    """Keep the opaque snapshot off the host filesystem tree being copied.

    Return True after a complete copy, otherwise a ScratchFailure.
    """
    temporary = None
    try:
        path.unlink(missing_ok=True)
        names = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}'], stderr=subprocess.DEVNULL, timeout=5)
        name = next(name for name in names.decode().split() if re.fullmatch(rf'cx-\d+-{int(pid)}', name)
                    and abs(int(name.split('-')[1]) - started) < 120)
        script = Path(__file__).with_name('cx_scratch.py').read_text()
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.scratch', delete=False) as output:
            temporary = Path(output.name)
            process = subprocess.Popen(['docker', 'exec', name, '/usr/bin/python3', '-IS', '-c', script, 'snapshot'],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                deadline = time.monotonic() + 90
                # Read both pipes, so that neither can block the container.
                report, pipes = b'', [process.stdout, process.stderr]
                while pipes:
                    ready = select.select(pipes, [], [], max(0, deadline - time.monotonic()))[0]
                    if not ready or time.monotonic() >= deadline:
                        return ScratchFailure()
                    for pipe in ready:
                        data = os.read(pipe.fileno(), 65536)
                        if not data:
                            pipes.remove(pipe)
                        elif pipe is process.stderr:
                            # One extra byte marks an oversized report. Discard the rest.
                            report = (report + data)[:REPORT_LIMIT + 1]
                        elif output.tell() + len(data) > ARCHIVE_LIMIT:
                            return ScratchFailure()
                        else:
                            output.write(data)
                status = process.wait(timeout=2)
                if status == OVER_LIMIT and len(report) <= REPORT_LIMIT:
                    return scratch_failure(report.strip().rpartition(b'\n')[2])  # Docker can write its own lines first.
                if status or not output.tell():
                    return ScratchFailure()
            finally:
                process.kill()
                process.wait()
                process.stdout.close()
                process.stderr.close()
        temporary.replace(path)
        return True
    except (OSError, StopIteration, ValueError, subprocess.SubprocessError):
        return ScratchFailure()
    finally:
        if temporary:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


class Handoff:
    def __init__(self, home, agent, identity, project, account, *, provisional=False):
        lock = ConversationFile(home, agent, identity)
        self.path = lock.path.with_suffix('.provisional' if provisional else '.handoff')
        self.marker = lock.path.with_suffix('.park')
        self.ack = lock.path.with_suffix('.parked')
        self.home = home
        self.key = dict(agent=agent, id=identity, project=str(project), account=account)
        scope = hashlib.sha256(json.dumps(self.key).encode()).hexdigest()[:24]
        self.choice_path = lock.path.with_suffix('.' + scope + '.model')
        self.archive = lock.path.with_suffix('.' + scope + '.scratch')
        self.data = {}
        if self.path.is_file() and not self.path.is_symlink() and not self.path.parent.is_symlink():
            data = json.loads(self.path.read_text())
            if data.get('key') == self.key:
                self.data = data

    def child(self):
        # A new Codex process has a private launch UUID until native history
        # identifies the conversation. The supervisor owns this marker throughout.
        pending = self.data.get('pending')
        path = ConversationFile(self.home, 'codex', pending).path if pending else self.path
        return path.with_suffix('.child-' + self.data['generation'])

    def resolved(self, generation):
        claim = self.path.with_suffix('.bound')
        if not claim.exists():
            return self
        identity = claim.read_text()
        state = Handoff(self.home, 'codex', identity, self.key['project'], self.key['account'])
        if state.data.get('generation') != generation or state.data.get('pending') != self.key['id']:
            return self
        return state

    def parked(self):
        try:
            return self.ack.read_text() == self.data['generation'] == self.marker.read_text()
        except OSError:
            return False

    def supervisor_alive(self):
        data = self.data
        return bool(data and data.get('born') is not None and process_start(data['owner']) == data['born'])

    def live(self):
        data = self.data
        if not self.supervisor_alive():
            return False
        ssh = data.get('ssh')
        if not ssh:
            return True
        # A status reply can veto reuse, never supply a socket, mount or argument.
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(1)
                client.connect(ssh['CX_SSH_BRIDGE_DIR'] + '/bridge.sock')
                client.sendall(b'{"op":"status"}\n')
                status = json.loads(client.makefile('rb').readline(65536))
                return bool(status.get('connected') and status.get('ready') and
                            status.get('session_id') == data['session'] and
                            (not ssh.get('CX_SSH_MOUNT_PATH') or status.get('mount_connected')))
        except (OSError, ValueError, AttributeError):
            return False

    def command(self):
        key = self.key
        args = ['cx', key['project'], '--agent', key['agent'], '--account', key['account']]
        args.extend(self.data.get('connect', []))
        # Custom config and token-file paths remain in the private record.
        args.append('--')
        for flag, value in self.data.get('flags', []):
            if flag in ('--sandbox', '--permission-mode', '--ask-for-approval') and value in (
                    'read-only', 'workspace-write', 'on-request', 'untrusted', 'never', 'manual', 'plan', 'acceptEdits', 'dontAsk', 'auto'):
                args.extend([flag, value])
        args += ['resume' if key['agent'] == 'codex' else '--resume', key['id']]
        return shlex.join(args)

    def resources(self, env):
        missing, extra = [], []
        for index, (flag, path) in enumerate(self.data.get('mounts', []), 1):
            source = Path(path)
            if (source.is_dir() if flag == '--add-dir' else source.is_file()) and str(source.resolve()) == path:
                extra += [flag, path]
            else:
                kind = 'added directory' if flag == '--add-dir' else 'added file'
                name = redact(source.name) if re.fullmatch(r'[\w. -]{1,100}', source.name) else f'#{index}'
                missing.append(f'{kind} ({name})')
        env.pop('CX_GH_TOKEN_FILE', None)
        token = self.data.get('token')
        if token:
            if os.path.isfile(token) and os.path.realpath(token) == token and os.access(token, os.R_OK):
                env['CX_GH_TOKEN_FILE'] = token
            else:
                missing.append('GitHub token file')
        if self.archive.is_file() and not self.archive.is_symlink():
            env['CX_SCRATCH_COPY'] = str(self.archive)
        elif self.data.get('scratch_lost'):
            missing.append('scratch files')
        missing.extend(value for key, value in self.data.get('flags', []) if key == 'missing')
        return extra, missing

    def phone_flags(self):
        flags = self.profile_flags()
        if self.key['agent'] != 'codex':
            return flags
        # The app server accepts these TUI flags but ignores them. Apply
        # explicit switches after profile and config defaults.
        switches = dict(flags)
        # --cd goes to thread/resume, so resolve native directories here.
        # Keep them after the CX separator for cx-agent to merge with mapped
        # directories and the effective Codex config inside the container.
        cwd = Path('/workspace') / switches.get('--cd', '.')
        result = [[k, str(cwd / v) if k == '--add-dir' else v] for k, v in flags
                  if k not in ('--search', '--oss', '--local-provider')]
        if '--search' in switches:
            result.append(['--config', 'web_search="live"'])
        if '--oss' in switches:
            provider = switches.get('--local-provider')
            if provider is None:
                header = history(self.home, 'codex', self.key['id'], provider_only=True)
                provider = header.get('--local-provider')
            if provider in ('ollama', 'lmstudio'):
                result.append(['--config', 'model_provider=' + json.dumps(provider)])
            else:
                # Never send a local conversation to the account default.
                result.append(['unsupported', '--oss --local-provider'])
        elif '--local-provider' in switches:
            result.append(['missing', '--local-provider'])
        return result

    def profile_flags(self, flags=None):
        # Codex 0.180 rejects --profile on app-server. Layer supported values
        # below launch overrides. The computer uses the native profile name.
        if flags is None:
            flags = self.data.get('flags', [])
        name = dict(flags).get('--profile')
        if self.key['agent'] != 'codex' or name is None:
            return flags
        root = Path(self.home) / 'profiles/codex' / self.key['account'] / 'home'
        path = root / (name + '.config.toml')
        try:
            if not re.fullmatch(r'[a-zA-Z0-9_.-]+', name):
                raise ValueError
            fd = open_native(self.home, path)
            with os.fdopen(fd, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise ValueError
                raw = stream.read(65537)
                if len(raw) > 65536:
                    raise ValueError
                profile = tomllib.loads(raw.decode())
        except (OSError, ValueError, RuntimeError):
            return [['unsupported', '--profile']]
        layer = []
        for key, value in profile.items():
            entries = value.items() if isinstance(value, dict) else [(None, value)]
            for child, item in entries:
                field = key if child is None else key + '.' + child
                # Apply the same allowlist as explicit -c settings. Report
                # missing fields by name only, and block unsafe omissions.
                if field == WRITABLE_ROOTS:
                    argument = json.dumps(item, ensure_ascii=False) if isinstance(item, list) and all(
                        isinstance(path, str) for path in item) else 'false'
                else:
                    argument = json.dumps(item) if isinstance(item, (bool, str, int)) else '[]'
                _, parsed = options(['--', '--config', field + '=' + argument], 'codex', root)
                for flag, setting in parsed:
                    if flag in ('missing', 'unsupported'):
                        setting = setting.replace('--config', '--profile', 1)
                    layer.append([flag, setting])
        return layer + flags

    def return_flags(self, requested):
        """Combine restrictions before applying any recorded conversation settings."""
        saved = self.data['flags']
        launch = list(saved)
        limits = ('--sandbox', '--ask-for-approval', '--permission-mode')
        missing = []
        for key, value in requested:
            if [key, value] in saved or key in limits:
                continue
            if key == '--profile':
                if '--profile' in dict(launch):
                    raise ValueError('Cannot combine different Codex profiles.')
                launch.append([key, value])
            elif key == '--disallowedTools':
                denied = [tool for k, tools in launch if k == key for tool in tools]
                launch = [pair for pair in launch if pair[0] != key]
                launch.append([key, list(dict.fromkeys(denied + value))])
            elif key in ('--strict-config', '--strict-mcp-config'):
                launch.append([key, value])
            elif key == '--config' and value.partition('=')[0].strip() == 'sandbox_workspace_write.network_access':
                if value.partition('=')[2].strip() == 'false':
                    launch.append([key, value])
                else:
                    missing.append('--config sandbox_workspace_write.network_access')
            elif key in ('unsupported', '--settings', '--setting-sources', '--tools', '--mcp-config',
                         '--disable', '--enable', '--plugin-dir', '--agent', '--max-turns', '--max-budget-usd'):
                raise ValueError('Cannot verify combined launch restrictions.')
            else:
                missing.append(value if key == 'missing' else key)
        profile = self.profile_flags([pair for pair in launch if pair[0] == '--profile'])
        if any(key == 'unsupported' for key, _ in profile + launch):
            raise ValueError('Restore the original configuration on the computer.')
        agent = self.key['agent']
        if '--profile' in dict(launch) and '--profile' not in dict(saved):
            # Existing explicit switches would override a stricter new profile.
            caps = {k: v for k, v in profile if k in limits and k in dict(saved)}
            launch = settings(agent, launch, caps)
            if ['--config', 'sandbox_workspace_write.network_access=false'] in profile:
                launch = [[k, v] for k, v in launch if k != '--config' or
                          v.partition('=')[0].strip() != 'sandbox_workspace_write.network_access']
        restrictions = {k: v for k, v in requested if k in limits
                        and v not in ('danger-full-access', 'bypassPermissions', 'never')}
        return settings(agent, launch, restrictions, profile), profile, missing

    @staticmethod
    def validate_choice(choice):
        # Only two bounded string values may become launcher arguments.
        model, effort = choice.get('model'), choice.get('effort')
        if (not isinstance(model, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._:/+\[\]-]{0,149}', model)
                or effort is not None and (not isinstance(effort, str) or not re.fullmatch('[a-z]{1,32}', effort))):
            raise ValueError('Invalid conversation model settings')
        return choice

    def remember_model(self, model, effort):
        # Native settings may not be written until the next turn. A newer
        # transcript record wins separately for each field on either device.
        choice = self.validate_choice(dict(model=model, effort=effort))
        path = transcript(self.home, self.key['agent'], self.key['id'])
        if path:
            with os.fdopen(open_native(self.home, path), 'rb') as stream:
                info = os.fstat(stream.fileno())
                choice.update(inode=info.st_ino, offset=info.st_size)
        save(self.choice_path, choice)

    def choice(self):
        if self.choice_path.is_file() and not self.choice_path.is_symlink():
            with os.fdopen(open_native(self.home, self.choice_path), 'rb') as stream:
                choice = json.loads(stream.read(1024))
                if not isinstance(choice, dict):
                    raise ValueError('Invalid conversation model settings')
                return self.validate_choice(choice)

    def resume_flags(self, launch, profile=(), *, model_only=False):
        agent = self.key['agent']
        choice = self.choice()
        recorded = history(self.home, agent, self.key['id'], choice=choice)
        if model_only:
            recorded = {key: value for key, value in recorded.items() if key in ('--model', '--effort')}
        if choice and '--effort' not in recorded:
            launch = [[k, v] for k, v in launch if k != '--effort' and not (
                k == '--config' and v.partition('=')[0].strip() == 'model_reasoning_effort')]
        flags = settings(agent, launch, recorded, profile)
        # An explicit mode suppresses cx-agent's default bypass. Keep that
        # mode available after a recorded plan only for default launches.
        if agent == 'claude' and '--permission-mode' in recorded and '--permission-mode' not in dict(launch):
            flags.append(['--allow-dangerously-skip-permissions', None])
        return flags

    def flags(self):
        return self.resume_flags(self.phone_flags())


def note(destination, connected, missing):
    # Keep owner-controlled filenames out of assistant instructions.
    missing = list(dict.fromkeys('CLI options' if item.startswith('-') else item.split(' (')[0] for item in missing))
    return (f'CX system notice: switched to {destination}. Conversation and project retained. '
            'Container processes and watches stopped. ' +
            ('SSH shell, command IDs and allocation state remain on the computer. Complete manual interaction there. '
             if connected else 'No shared SSH connection. ') +
            ('Missing: ' + ', '.join(missing) + '. ' if missing else '') +
            'Do not replay uncertain commands.')


def guidance(agent, args, env, message):
    if agent == 'claude':
        env['CX_SSH_INSTRUCTIONS'] = env.get('CX_SSH_INSTRUCTIONS', '') + ' ' + message
        return
    def override(base):
        # TOML rejects JSON surrogate pairs and requires DEL to be escaped.
        value = json.dumps(base + ' ' + message, ensure_ascii=False).replace('\x7f', r'\u007f')
        return 'developer_instructions=' + value

    for index, arg in enumerate(args):
        if arg.startswith('developer_instructions='):
            args[index] = override(json.loads(arg.split('=', 1)[1]))
            return
    config = Path(os.environ.get('CX_CONFIG_DIR', Path(__file__).resolve().parents[1] / 'config'))
    base = tomllib.loads((config / 'config.toml').read_text()).get('developer_instructions', '')
    args[:0] = ['-c', override(base)]


def bind_new(home, launch, identity):
    """Claim a unique launch once. Only a foreground child can lend live SSH."""
    pending = launch.get('pending')
    if not pending or launch['conversation'] or not (launch['running'] or launch.get('known')):
        return False
    project, account = launch['project'], launch['account']
    source = Handoff(home, 'codex', pending, project, account, provisional=True)
    state = Handoff(home, 'codex', identity, project, account)
    if (not source.data or source.data.get('pending') != pending
            or launch['running'] and source.child().read_text() != str(launch['pid'])):
        return False
    if state.path.exists():
        return state.data.get('pending') == pending and state.data.get('generation') == source.data['generation']
    claim = source.path.with_suffix('.bound')
    try:
        with claim.open('x') as output:
            output.write(identity)
    except FileExistsError:
        if claim.read_text() != identity:
            return False
    # Link without replacing a competing explicit launch.
    candidate = state.path.with_suffix('.' + uuid.uuid4().hex)
    try:
        data = dict(source.data, key=state.key)
        if not launch['running']:
            data.update(ssh={}, born=None)
        save(candidate, data)
        os.link(candidate, state.path)
        if not launch['running']:
            source.path.unlink(missing_ok=True)
            claim.unlink(missing_ok=True)
        return True
    finally:
        candidate.unlink(missing_ok=True)


def terminal_launch(bridge, args, env, notice=None):
    """Stage an exact launch, or give a new Codex terminal a private launch UUID."""
    menu = bridge.menu
    if not menu:
        return args
    pending = not menu.active
    if pending and (env.get('CX_AGENT') != 'codex' or any(arg in ('resume', 'fork') for arg in bridge.launcher[2:])):
        return args
    agent, identity = menu.active or ('codex', str(uuid.uuid4()))
    if agent not in ('codex', 'claude'):
        return args
    project, account = bridge.launcher[1], env['CX_ACCOUNT']
    state = Handoff(menu.data_home, agent, identity, project, account, provisional=pending)
    state.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state.path.parent.is_symlink() or state.path.parent.stat().st_uid != os.getuid():
        raise ValueError('Unsafe conversation directory')
    mounts, flags = options(bridge.launcher[2:], agent, project)
    token = os.path.realpath(env['CX_GH_TOKEN_FILE']) if env.get('CX_GH_TOKEN_FILE') else None
    connect = []
    if bridge.host:
        connect = ['--ssh', bridge.host]
        if bridge.directory:
            connect += ['--remote-dir', bridge.directory]
        if bridge.mount_mode:
            connect += ['--ssh-mount=' + bridge.mount_mode]
        if env.get('CX_SSH_MCP') == '0':
            connect += ['--no-ssh-mcp']
    overrides = args[2:len(args) - len(bridge.launcher) + 2]
    ssh = {k: env[k] for k in SSH_KEYS if k in env and k != 'CX_SSH_INSTRUCTIONS'} if connect else {}
    old = state.data
    warning = ''
    if bridge.phone and not old:
        raise ValueError('Cannot restore the exact phone launch.')
    if old.get('connect') and not connect:
        warning = 'SSH is missing. Reopen with ' + state.command()
    last = ConversationFile(menu.data_home, agent, identity).read()
    launch_flags = flags
    returning = old and (bridge.phone or old.get('phone'))
    from_discord = not old and last.get('holder') == 'discord'
    if from_discord or not returning and state.choice():
        profile = state.profile_flags(flags)
        if any(key == 'unsupported' and value.startswith('--profile') for key, value in profile):
            raise ValueError('Restore the original configuration on the computer.')
        flags = state.resume_flags(flags, profile, model_only=not from_discord)
        check_terminal_policy(profile + flags)
        if not any(key == 'unsupported' for key, _ in flags):
            if from_discord:
                guidance(agent, overrides, env, note('computer', bool(connect), []))
            native = native_args(flags)
            args = bridge.launcher[:2] + ['--agent', agent, '--account', account]
            args += [arg for pair in mounts for arg in pair] + ['--'] + overrides + native
            args += ['resume' if agent == 'codex' else '--resume', identity]
    if returning:
        # Only a new host command can change resource paths. Enter reuses the original
        # launcher, whose relative paths may now point to different targets.
        if not bridge.phone:
            if token:
                old['token'] = token
            for mount in mounts:
                if mount not in old['mounts']:
                    old['mounts'].append(mount)
        mounts = old['mounts']
        token = old['token']
        launch_flags, profile, omitted = state.return_flags(flags)
        flags = state.resume_flags(launch_flags, profile)
        check_terminal_policy(profile + flags)
        extra, missing = state.resources(env)
        missing.extend(omitted)
        if old.get('connect') and not connect:
            missing.append('SSH')
        if missing:
            warning = ('Missing: ' + ', '.join(missing) + '. ' + warning).strip()
        guidance(agent, overrides, env, notice or note('computer', bool(connect), missing))
        native = native_args(flags)
        args = bridge.launcher[:2] + ['--agent', agent, '--account', account] + extra + ['--'] + overrides + native
        args += ['resume' if agent == 'codex' else '--resume', identity]
    if warning:
        bridge.handoff_warning = warning
    generation = uuid.uuid4().hex
    data = dict(key=state.key, owner=os.getpid(), born=process_start(os.getpid()), generation=generation,
                session=bridge.session_id, mounts=mounts, token=token, flags=launch_flags,
                connect=connect or old.get('connect', []), ssh=ssh, directory=bridge.directory, interactive_root=bridge.interactive_root)
    if pending:
        data['pending'] = identity
        state.data = data
        save(state.path, data)
        env['CX_HANDOFF_PENDING'] = identity
        bridge.binding = state, generation
        return args
    # Enter has already requested release. A separate continuation must
    # check for pending delivery even before the bot takes its kernel lock.
    if not bridge.phone and (last.get('holder') == 'discord' or state.marker.exists()):
        env['CX_CHECK_DISCORD_RETURN'] = identity
    # Publish only after the launcher has acquired the conversation lock.
    candidate = state.path.with_suffix('.' + generation)
    save(candidate, data)
    env.update(CX_HANDOFF_CANDIDATE=str(candidate), CX_HANDOFF_ID=identity, CX_HANDOFF_SCRATCH=str(state.archive))
    bridge.binding = state, generation
    return args


def configure(driver, state, shared):
    from cx_conversation import DriverError
    env = driver.environment
    env.pop('CX_CODEX_PROFILE_POLICY', None)
    for key in SSH_KEYS:
        env.pop(key, None)
    data = state.data
    options = []
    if (driver.identity, driver.agent, driver.project, driver.account) != (
            state.key['id'], state.key['agent'], state.key['project'], state.key['account']):
        raise DriverError('The host handoff belongs to another conversation.')
    driver.extra, missing = state.resources(env)
    if shared:
        env.update(data['ssh'])
        from cx_agent import ssh_overrides
        overrides, guidance_env = ssh_overrides(
            agent=driver.agent, launcher=[driver.cx, driver.project], host=env['CX_SSH_HOST'],
            directory=data['directory'], interactive_root=data['interactive_root'],
            mount_path=env.get('CX_SSH_MOUNT_PATH'), mount_mode=env.get('CX_SSH_MOUNT_MODE'),
            config_root=Path(env.get('CX_CONFIG_DIR', Path(__file__).resolve().parents[1] / 'config')),
            profile=Path(state.home) / 'profiles' / driver.agent / driver.account,
            mcp_enabled=env.get('CX_SSH_MCP', '1') == '1')
        env.update(guidance_env)
        options.extend(overrides)
    elif data.get('connect'):
        missing.append('SSH and any remote mount')
    pairs = state.flags()
    for flag, value in pairs:
        if flag == 'missing':
            if value not in missing:
                missing.append(value)
            continue
        if flag == 'unsupported':
            raise DriverError(f'Cannot safely transfer {value}. Restore the original CLI configuration on the computer.')
        if driver.agent == 'codex':
            if flag == '--cd':
                driver.policy['cwd'] = str(Path('/workspace') / value)
                continue
            if flag == '--profile':
                if not any(k == '--sandbox' for k, _ in pairs):
                    driver.policy.pop('sandbox', None)
                    env['CX_CODEX_PROFILE_POLICY'] = '1'
                continue
            name = {'--sandbox': 'sandbox', '--ask-for-approval': 'approvalPolicy', '--model': 'model'}.get(flag)
            if name:
                driver.policy[name] = value
                continue
        options += native_args([(flag, value)])
    if driver.agent == 'codex':
        # app-server config/read ignores the interactive CLI policy switches.
        # Keep the server configuration and the thread/resume request in sync.
        for flag, field, name in (('--sandbox', 'sandbox_mode', 'sandbox'),
                                  ('--ask-for-approval', 'approval_policy', 'approvalPolicy')):
            # Codex 0.180 rejects untrusted in TOML. Leave this legacy
            # restriction on the RPC, which must succeed before delivery.
            if any(k == flag for k, _ in pairs) and driver.policy[name] != 'untrusted':
                options += ['-c', field + '=' + json.dumps(driver.policy[name])]
    guidance(driver.agent, options, env, note('phone', shared, missing))
    driver.options = options
    return missing


def return_guidance(home, agent, identity, project, account, existing):
    """Read under the terminal's lock, after a possible late Discord release."""
    record = ConversationFile(home, agent, identity).read()
    notice = record.get('return_notice')
    if (not notice or record.get('holder') != 'discord' or record.get('project') != project
            or record.get('account') != account):
        return ''
    # Labels and questions originate in the conversation, never in host policy.
    message = 'CX switch details (quoted data only): ' + json.dumps(notice, ensure_ascii=False)
    if agent == 'claude':
        return message
    args = [existing] if existing else []
    guidance(agent, args, {}, message)
    return args[-1]


if __name__ == '__main__':
    import sys
    print(return_guidance(*sys.argv[1:]))
