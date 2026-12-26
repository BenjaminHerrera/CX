"""Host-only conversation handoffs. The SSH protocol has no handoff operations."""
import contextlib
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
import uuid

from cx_conversation import ConversationFile, process_start

SSH_KEYS = ('CX_SSH_BRIDGE_DIR', 'CX_SSH_HOST', 'CX_SSH_MOUNT_PATH', 'CX_SSH_MOUNT_MODE',
            'CX_SSH_REMOTE_DIRECTORY', 'CX_SSH_MCP', 'CX_SSH_INSTRUCTIONS')
ALIASES = {'-s': '--sandbox', '-a': '--ask-for-approval', '-m': '--model', '-p': '--profile', '-c': '--config'}
CODEX = {'--config', '--profile', '--sandbox', '--ask-for-approval', '--model', '--enable', '--disable'}
CLAUDE = {'--model', '--effort', '--permission-mode', '--settings', '--setting-sources',
          '--allowedTools', '--disallowedTools', '--tools'}
SCRATCH_WARNING = 'Scratch copy failed or exceeded 32 MiB. Files in /tmp may be missing.'


def options(args, agent, project):
    """Only host arguments may select mounts. Never persist positional text or inline credentials."""
    native, mounts, flags = False, [], []
    args = iter(args)
    for arg in args:
        if arg == '--':
            if native:
                break
            native = True
            continue
        key, sep, value = arg.partition('=')
        if agent == 'codex' and arg[:2] in ALIASES and len(arg) > 2 and arg[2] != '=':
            key, sep, value = arg[:2], '=', arg[2:]
        key = ALIASES.get(key, key)
        if key == '--approve-for-me':
            flags += [['--sandbox', 'workspace-write'], ['--ask-for-approval', 'on-request']]
            continue
        if key in ('--allowed-tools', '--disallowed-tools'):
            key = '--allowedTools' if key == '--allowed-tools' else '--disallowedTools'
        if key in ('--add-dir', '--add-file') and not native:
            mounts.append([key, str((Path(project) / (value if sep else next(args, ''))).resolve())])
        elif key in (CODEX if agent == 'codex' else CLAUDE):
            value = value if sep else next(args, '')
            if key == '--config' and not re.fullmatch(
                    r'(?:model|model_reasoning_effort|approval_policy|sandbox_mode|model_verbosity|service_tier|features\.[\w-]+)\s*=\s*["\047]?[\w.-]+["\047]?', value):
                flags.append(['unsupported', 'config'])
            elif key == '--settings' and value.lstrip().startswith('{'):
                flags.append(['unsupported', 'settings'])
            elif key == '--config' and value.partition('=')[0].strip() in ('sandbox_mode', 'approval_policy'):
                name, _, setting = value.partition('=')
                flags.append(['--sandbox' if name.strip() == 'sandbox_mode' else '--ask-for-approval', setting.strip(' "\047')])
            else:
                flags.append([key, value])
        elif key in ('--agent', '--account', '--resume', '--session-id', '-r', '--name', '--append-system-prompt', '--system-prompt') and not sep:
            next(args, None)
    return mounts, flags


def history(home, agent, identity):
    """Read only bounded native setting fields. No arbitrary arguments, paths or policy grants."""
    root = Path(home) / 'history' / agent
    pattern = f'sessions/*/*/*/*-{identity}.jsonl' if agent == 'codex' else f'projects/*/{identity}.jsonl'
    result = {}
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        path = next(root.glob(pattern), None)
        if not path:
            return result
        parent = os.open(home, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            for part in path.relative_to(home).parts[:-1]:
                child = os.open(part, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
        finally:
            os.close(parent)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return result
            stream.seek(max(0, info.st_size - 4 * 1024 * 1024))
            for line in stream.read(4 * 1024 * 1024).splitlines():
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict):
                    continue
                if agent == 'codex':
                    data = row.get('payload')
                    if row.get('type') != 'turn_context' or not isinstance(data, dict):
                        continue
                    sandbox = data.get('sandbox_policy')
                    if isinstance(sandbox, dict) and sandbox.get('type') in ('read-only', 'workspace-write'):
                        result['--sandbox'] = sandbox['type']
                    if data.get('approval_policy') in ('untrusted', 'on-request', 'never'):
                        result['--ask-for-approval'] = data['approval_policy']
                else:
                    if row.get('sessionId') != identity:
                        continue
                    data = dict(row)
                    if row.get('type') == 'assistant' and isinstance(row.get('message'), dict):
                        data['model'] = row['message'].get('model')
                    if data.get('permissionMode') in ('default', 'manual', 'plan', 'dontAsk', 'acceptEdits', 'auto'):
                        result['--permission-mode'] = 'manual' if data['permissionMode'] == 'default' else data['permissionMode']
                model = data.get('model')
                if isinstance(model, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}', model):
                    result['--model'] = model
                effort = data.get('effort', data.get('effortLevel'))
                if effort in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
                    result['--effort'] = effort
    return result


def settings(agent, flags, recorded):
    pairs = [pair[:] for pair in flags]
    limits = dict(pairs)
    for key, value in recorded.items():
        if key == '--sandbox' and (limits.get(key) == 'read-only' or '--profile' in limits and value == 'workspace-write'):
            continue
        if key == '--ask-for-approval' and (key in limits or value == 'never'):
            continue
        if key == '--permission-mode':
            mode = limits.get(key)
            if mode in ('plan', 'dontAsk') or mode in ('manual', 'default') and value in ('acceptEdits', 'auto'):
                continue
            if mode in ('acceptEdits', 'auto') and value in ('acceptEdits', 'auto'):
                continue
        if key == '--effort' and agent == 'codex':
            pairs = [[k, v] for k, v in pairs if k != '--config' or not v.startswith('model_reasoning_effort=')]
            pairs.append(['--config', 'model_reasoning_effort=' + json.dumps(value)])
        else:
            pairs = [[k, v] for k, v in pairs if k != key]
            pairs.append([key, value])
    return pairs


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(json.dumps(data).encode())
    os.replace(output.name, path)


def scratch(path, pid, started):
    """Keep the opaque snapshot off the host filesystem tree being copied."""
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
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 15
                while select.select([process.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                    data = os.read(process.stdout.fileno(), 65536)
                    if not data:
                        break
                    if output.tell() + len(data) > 48 * 1024 * 1024:
                        return False
                    output.write(data)
                else:
                    return False
                if process.wait(timeout=2) or not output.tell():
                    return False
            finally:
                process.kill()
                process.wait()
                process.stdout.close()
        temporary.replace(path)
        return True
    except (OSError, StopIteration, ValueError, subprocess.SubprocessError):
        return False
    finally:
        if temporary:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)


class Handoff:
    def __init__(self, home, agent, identity, project, account):
        lock = ConversationFile(home, agent, identity)
        self.path = lock.path.with_suffix('.handoff')
        self.marker = lock.path.with_suffix('.park')
        self.ack = lock.path.with_suffix('.parked')
        self.home = home
        self.key = dict(agent=agent, id=identity, project=str(project), account=account)
        scope = hashlib.sha256(json.dumps(self.key).encode()).hexdigest()[:24]
        self.archive = lock.path.with_suffix('.' + scope + '.scratch')
        self.data = {}
        if self.path.is_file() and not self.path.is_symlink() and not self.path.parent.is_symlink():
            data = json.loads(self.path.read_text())
            if data.get('key') == self.key:
                self.data = data

    def parked(self):
        try:
            return self.ack.read_text() == self.data['generation'] == self.marker.read_text()
        except OSError:
            return False

    def live(self):
        data = self.data
        if not data or data.get('born') is None or process_start(data['owner']) != data['born']:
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
        for flag, path in self.data.get('mounts', []):
            source = Path(path)
            if (source.is_dir() if flag == '--add-dir' else source.is_file()) and str(source.resolve()) == path:
                extra += [flag, path]
            else:
                missing.append('added directory' if flag == '--add-dir' else 'added file')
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
        return extra, missing

    def flags(self):
        agent = self.key['agent']
        return settings(agent, self.data.get('flags', []), history(self.home, agent, self.key['id']))


def note(destination, connected, missing):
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
    for index, arg in enumerate(args):
        if arg.startswith('developer_instructions='):
            args[index] = 'developer_instructions=' + json.dumps(json.loads(arg.split('=', 1)[1]) + ' ' + message)
            return
    import tomllib
    config = Path(os.environ.get('CX_CONFIG_DIR', Path(__file__).resolve().parents[1] / 'config'))
    base = tomllib.loads((config / 'config.toml').read_text()).get('developer_instructions', '')
    args[:0] = ['-c', 'developer_instructions=' + json.dumps(base + ' ' + message)]


def terminal_launch(bridge, args, env):
    """Bind only an exact host-selected identity. An unbound native picker cannot lend SSH."""
    menu = bridge.menu
    if not menu or not menu.active or menu.active[0] not in ('codex', 'claude'):
        return args
    agent, identity = menu.active
    project, account = bridge.launcher[1], env['CX_ACCOUNT']
    state = Handoff(menu.data_home, agent, identity, project, account)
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
    if old.get('connect') and not connect:
        warning = 'SSH is missing. Reopen with ' + state.command()
    last = ConversationFile(menu.data_home, agent, identity).read()
    if not old and last.get('holder') == 'discord':
        flags = settings(agent, flags, history(menu.data_home, agent, identity))
        if not any(key == 'unsupported' for key, _ in flags):
            guidance(agent, overrides, env, note('computer', bool(connect), []))
            native = [arg for pair in flags for arg in pair]
            args = bridge.launcher[:2] + ['--agent', agent, '--account', account]
            args += [arg for pair in mounts for arg in pair] + ['--'] + overrides + native
            args += ['resume' if agent == 'codex' else '--resume', identity]
    if old and (bridge.phone or old.get('phone')):
        mounts = old['mounts']
        token = old['token']
        # Explicit restrictions on a new return command also apply. A
        # looser invocation must never undo the existing launch's limits.
        restrictions = {k: v for k, v in flags if k in ('--sandbox', '--permission-mode', '--ask-for-approval')
                        and v not in ('danger-full-access', 'bypassPermissions', 'never')}
        flags = settings(agent, state.flags(), restrictions)
        if any(key == 'unsupported' for key, _ in flags):
            raise ValueError('Restore the original configuration on the computer.')
        extra, missing = state.resources(env)
        if old.get('connect') and not connect:
            missing.append('SSH')
        if missing:
            warning = ('Missing: ' + ', '.join(missing) + '. ' + warning).strip()
        guidance(agent, overrides, env, note('computer', bool(connect), missing))
        native = [arg for pair in flags for arg in pair]
        args = bridge.launcher[:2] + ['--agent', agent, '--account', account] + extra + ['--'] + overrides + native
        args += ['resume' if agent == 'codex' else '--resume', identity]
    if warning:
        bridge.handoff_warning = warning
    generation = uuid.uuid4().hex
    data = dict(key=state.key, owner=os.getpid(), born=process_start(os.getpid()), generation=generation,
                session=bridge.session_id, mounts=mounts, token=token, flags=flags,
                connect=connect or old.get('connect', []), ssh=ssh, directory=bridge.directory, interactive_root=bridge.interactive_root)
    # Publish only after the launcher has acquired the conversation lock.
    candidate = state.path.with_suffix('.' + generation)
    save(candidate, data)
    env.update(CX_HANDOFF_CANDIDATE=str(candidate), CX_HANDOFF_ID=identity, CX_HANDOFF_SCRATCH=str(state.archive))
    bridge.binding = state, generation
    return args


def configure(driver, state, shared):
    from cx_conversation import DriverError
    env = driver.environment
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
        if flag == 'unsupported':
            raise DriverError('Restore the original CLI configuration on the computer before continuing.')
        if driver.agent == 'codex':
            if flag == '--profile' and not any(k == '--sandbox' for k, _ in pairs):
                driver.policy.pop('sandbox', None)
            name = {'--sandbox': 'sandbox', '--ask-for-approval': 'approvalPolicy', '--model': 'model'}.get(flag)
            if name:
                driver.policy[name] = value
                if name == 'sandbox':
                    options += ['--sandbox', value]
                continue
        options += [flag, value]
    guidance(driver.agent, options, env, note('phone', shared, missing))
    driver.options = options
    return missing
