#!/usr/bin/env python3
"""cx discord: set up, start and control the Discord bot on this computer."""
import asyncio
import base64
import contextlib
import fcntl
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cx_update

ROOT = Path(__file__).resolve().parent.parent
CX = ROOT / 'bin' / 'cx'
IMAGE = os.environ.get('CX_IMAGE') or 'local/codex-isolated:latest'
RENEW = 75  # The exit of a bot that goes on with a new version
RENEW_LOOK = float(os.environ.get('CX_RENEW_LOOK') or 20)
RENEW_PATIENCE = 300  # So long the bot waits for a moment in which no conversation works. Those in a terminal go on without it
USAGE = '''Usage: cx discord COMMAND

  setup                     Connect your own bot. Asks for its token
  join [on|off]             Share open Codex and Claude Code sessions (default on)
  start | stop | status     Control the bot on this computer
  enable | disable          Start the bot when the computer starts (systemd)
  add PROJECT [--name NAME] [--agent codex|claude] [--account NAME]
                            Allow a project in Discord
  remove PROJECT|NAME       Take a project out of Discord
  projects                  List the allowed projects
  appearance [--name NAME] [--picture FILE] [--banner FILE] [--about TEXT]
                            Change how the bot looks. Without options: the CX look
  logs                      Show the last messages of the service'''
# Manage Channels, View, Send, Embed, Attach, History, Manage Threads, Create
# Public Threads, Send in Threads
PERMISSIONS = sum(1 << bit for bit in (4, 10, 11, 14, 15, 16, 34, 35, 38))


class Problem(Exception):
    pass


def paths(data_home):
    root = Path(data_home) / 'discord'
    return dict(root=root, config=root / 'config.json', log=root / 'service.log', lock=root / 'service.lock', socket=root / 'control.sock')


def token_file():
    return Path(os.environ.get('CX_DISCORD_TOKEN_FILE') or Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'cx' / 'discord-token')


def read_private(path, limit=65536):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Problem(f'{path} must be a regular file that only you can read. Run: chmod 600 {path}')
        return os.read(fd, limit).decode().strip()
    finally:
        os.close(fd)


def read_token():
    try:
        value = read_private(token_file(), 512)
    except FileNotFoundError:
        raise Problem('No bot token yet. Run: cx discord setup') from None
    if not value or any(c.isspace() for c in value):
        raise Problem(f'{token_file()} does not contain a bot token. Run: cx discord setup')
    return value


def write_private(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}')
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as target:
        target.write(value)
    os.replace(temporary, path)


def load(where):
    try:
        value = json.loads(where['config'].read_text())
    except FileNotFoundError:
        raise Problem('The bot is not set up yet. Run: cx discord setup') from None
    if not isinstance(value, dict) or not all(str(value.get(key, '')).isdigit() for key in ('application', 'guild', 'owner')):
        raise Problem('The bot settings are incomplete. Run: cx discord setup')
    return value


def save(where, config):
    where['root'].mkdir(mode=0o700, parents=True, exist_ok=True)
    write_private(where['config'], json.dumps(config, ensure_ascii=False, indent=1) + '\n')


def version():
    return (ROOT / 'VERSION').read_text().strip()


def installed():
    build = hashlib.sha256()
    for name in ('cx', 'cx-discord.py', 'cx_discord_bot.py', 'cx_discord_text.py', 'cx_discord_net.py',
                 'cx_discord_questions.py', 'cx_discord_terminal.py', 'cx_conversation.py', 'cx_open_session.py', 'cx_handoff.py', 'cx_scratch.py', 'cx_workflows.py', 'cx_agent.py', 'cx_update.py'):
        # A downgrade can remove a module that this process still has loaded.
        with contextlib.suppress(FileNotFoundError):
            build.update(hashlib.sha256((ROOT / 'bin' / name).read_bytes()).digest())
    return dict(version=version(), build=build.hexdigest()[:16])


def running_version(where, state):
    if not state.get('build'):
        # Legacy status rereads VERSION on disk. Prefer the startup log.
        with contextlib.suppress(OSError), os.fdopen(os.open(
                where['log'], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as log:
            log.seek(max(0, os.fstat(log.fileno()).st_size - 65536))
            starts = re.findall(rb'cx ([0-9.]+) bot starts with', log.read(65536))
            if starts:
                return starts[-1].decode()
    return state.get('version') or 'unknown'


def warn_outdated(running):
    current = installed()
    if all(running.get(key) == value for key, value in current.items()):
        return
    print(f'Warning: Discord bot is outdated (running cx {running["version"]}, '
          f'build {running.get("build") or "unknown"}). Installed cx {current["version"]}, build {current["build"]}.')
    print('It starts again by itself as soon as no conversation works.' if running.get('renews') else 'Run cx discord stop followed by cx discord start.')


def install_check(where, arguments, data_home):
    # A live service holds this lock. Never contact or wait for it.
    with open(os.open(where['lock'], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as lock:
        info = os.fstat(lock.fileno())
        if info.st_uid != os.getuid() or not stat.S_ISREG(info.st_mode):
            return
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            state = json.loads(lock.read(512) or b'{}')
            state['version'] = running_version(where, state)
            warn_outdated(state)


def rest(token):
    from cx_discord_net import API, Rest
    return Rest(token, version(), os.environ.get('CX_DISCORD_API') or API)


def call(where, op, timeout=30, **values):
    """Ask the running service. Returns None when it does not run."""
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(timeout)
        # A socket path is limited to about 100 bytes, so connect by directory.
        fd = None
        try:
            fd = os.open(where['root'], os.O_RDONLY | os.O_DIRECTORY)
            client.connect(f'/proc/self/fd/{fd}/control.sock')
        except (FileNotFoundError, ConnectionRefusedError, NotADirectoryError):
            return None
        finally:
            if fd is not None:
                os.close(fd)
        client.sendall(json.dumps(dict(values, op=op)).encode() + b'\n')
        data = b''
        while not data.endswith(b'\n'):
            chunk = client.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data) if data else None


# Setup

def ask(prompt, default=''):
    answer = input(f'{prompt}{f" [{default}]" if default else ""}: ').strip()
    return answer or default


async def inspect(token):
    """Everything setup needs to know. Discord tells the IDs, so nobody copies them."""
    client = rest(token)
    try:
        application = await client.request('GET', '/applications/@me')
        servers = await client.request('GET', '/users/@me/guilds')
    finally:
        client.close()
    return application, servers


async def permissions(token, guild):
    client = rest(token)
    try:
        me = await client.request('GET', '/users/@me')
        member = await client.request('GET', f'/guilds/{guild}/members/{me["id"]}')
        roles = await client.request('GET', f'/guilds/{guild}/roles')
    finally:
        client.close()
    value = 0
    for role in roles:
        if role['id'] == str(guild) or role['id'] in member.get('roles', []):
            value |= int(role['permissions'])
    return value


def invite(application):
    return f'https://discord.com/oauth2/authorize?client_id={application}&scope=bot+applications.commands&permissions={PERMISSIONS}'


def check_application(application):
    """Problems with the settings in the developer portal, with their fix."""
    problems = []
    if not int(application.get('flags') or 0) & (1 << 18 | 1 << 19):
        problems.append('Turn on "Message Content Intent" on the Bot page.')
    if application.get('bot_public'):
        problems.append('Turn off "Public Bot" on the Bot page, so that nobody else can add your bot. If Discord refuses, set "Install Link" to None on the Installation page first.')
    return problems


def setup(where, arguments):
    from cx_discord_net import DiscordError, Fatal
    if arguments:
        raise Problem('Usage: cx discord setup')
    if not sys.stdin.isatty():
        raise Problem('Setup needs a terminal')
    print('This connects your own Discord bot to CX on this computer.\n\n'
          '  1. In Discord, create a private server that only you use.\n'
          '  2. Open https://discord.com/developers/applications and choose New Application.\n'
          '  3. On the Installation page, set "Install Link" to None and save.\n'
          '  4. On the Bot page, turn on "Message Content Intent", turn off "Public Bot" and save.\n'
          '  5. Choose "Reset Token" and copy the token.\n\n'
          'The guide with more details is docs/DISCORD.md.\n')
    token = ''
    if token_file().exists():
        with contextlib.suppress(Problem):
            token = read_token() if ask('Use the token that is already saved? (yes/no)', 'yes').lower().startswith('y') else ''
    while True:
        token = token or getpass.getpass('Bot token (hidden): ').strip()
        try:
            application, servers = asyncio.run(inspect(token))
        except Fatal:
            print('Discord does not accept this token. Copy it again.')
        except (DiscordError, ConnectionError) as error:
            raise Problem(str(error)) from None
        else:
            problems = check_application(application)
            if not problems:
                break
            print('\nChange this in the developer portal first:\n' + ''.join(f'  - {item}\n' for item in problems))
            input('Press Enter to check again. ')
            continue
        token = ''
    write_private(token_file(), token)
    print(f'Connected to the bot "{application["name"]}". The token is saved in {token_file()}.\n')
    while not servers:
        print(f'Add the bot to your private server with this link:\n  {invite(application["id"])}\n')
        input('Press Enter when it is there. ')
        _, servers = asyncio.run(inspect(token))
    guild = servers[0]
    if len(servers) > 1:
        for index, server in enumerate(servers, 1):
            print(f'  {index}. {server["name"]}')
        choice = ask('Which server should it use?', '1')
        if not choice.isdigit() or not 1 <= int(choice) <= len(servers):
            raise Problem('Choose one of the numbers')
        guild = servers[int(choice) - 1]
    missing = PERMISSIONS & ~asyncio.run(permissions(token, guild['id']))
    if missing:
        raise Problem(f'The bot lacks permissions in "{guild["name"]}". Open this link, choose the same server and run setup again:\n  {invite(application["id"])}')
    owner = application.get('owner') or {}
    if application.get('team'):
        identity = ask('This application belongs to a team. Your Discord user ID')
        if not identity.isdigit():
            raise Problem('Expected a user ID, which is a long number')
        owner = dict(id=identity, username=identity)
    try:
        config = load(where)
    except Problem:
        config = {}
    config.update(application=application['id'], guild=guild['id'], owner=owner['id'])
    config.setdefault('projects', [])
    print(f'Server: {guild["name"]}. Only the Discord user {owner.get("username")} can use the bot.\n')
    ask_look(token, dressed=bool((application.get('bot') or {}).get('avatar') or application.get('icon')))
    if not config['projects']:
        chosen = ask('Project to use in Discord', os.getcwd())
        add_project(config, where['root'].parent, chosen)
    if 'unknown' not in config:
        print('\nCX does not know the project of conversations that you had before this version.')
        config['unknown'] = ask('List their titles in Discord too? (yes/no)', 'no').lower().startswith('y')
    save(where, config)
    print('\nYour prompts, the replies and any code in them pass through Discord. Leave out projects that must not leave this computer.\n'
          'Ready. Start the bot with: cx discord start')


# Appearance

ART = ROOT / 'docs' / 'assets'
LOOK = dict(name='CX', picture=ART / 'discord-avatar.png', banner=ART / 'discord-banner.png',
            about='Your CX conversations, on your phone.\nThis private bot runs on its owner\'s computer.')


def image(path):
    """Read a picture for Discord, which accepts PNG, JPG and GIF."""
    path = Path(path).expanduser()
    try:
        data = path.read_bytes() if path.stat().st_size <= 8 * 1024 * 1024 else None
    except OSError:
        raise Problem(f'Cannot read the picture: {path}') from None
    if data is None:
        raise Problem(f'The picture is larger than 8 MB: {path}')
    for start, kind in ((b'\x89PNG\r\n\x1a\n', 'png'), (b'\xff\xd8\xff', 'jpeg'), (b'GIF8', 'gif')):
        if data.startswith(start):
            return f'data:image/{kind};base64,' + base64.b64encode(data).decode()
    raise Problem(f'Discord accepts only PNG, JPG and GIF: {path}')


def check_name(name):
    name = ' '.join(name.split())
    if not 2 <= len(name) <= 32 or any(part in name.lower() for part in ('@', '#', ':', '```', 'discord')) or name.lower() in ('everyone', 'here'):
        raise Problem('Use a name of 2 to 32 characters without @, #, : or the word "discord"')
    return name


async def dress(token, look):
    """Change the profile step by step. Returns what Discord refused, with its reason."""
    from cx_discord_net import DiscordError, RateLimited, Uncertain
    changes = []
    if look.get('name'):
        changes.append(('name', '/users/@me', dict(username=look['name'])))
    if look.get('picture'):
        picture = image(look['picture'])
        changes += [('picture', '/users/@me', dict(avatar=picture)), ('app icon', '/applications/@me', dict(icon=picture))]
    if look.get('banner'):
        changes.append(('banner', '/users/@me', dict(banner=image(look['banner']))))
    if look.get('about') is not None:
        changes.append(('description', '/applications/@me', dict(description=look['about'][:400])))
    client, refused = rest(token), []
    try:
        me = await client.request('GET', '/users/@me')
        for what, path, body in changes:
            if body.get('username') == me.get('username') and 'username' in body:
                continue  # Discord allows few name changes.
            try:
                await client.request('PATCH', path, body, max_wait=10)
            except (DiscordError, RateLimited, Uncertain, ConnectionError) as error:
                refused.append((dict({'app icon': 'picture', 'description': 'about'}).get(what, what), f'{what}: {error}'))
    finally:
        client.close()
    return refused


def change_look(token, look):
    from cx_discord_net import DiscordError, Fatal, RateLimited, Uncertain
    try:
        refused = asyncio.run(dress(token, look))
    except Fatal:
        raise Problem('Discord does not accept the token. Run: cx discord setup') from None
    except (DiscordError, RateLimited, Uncertain, ConnectionError) as error:
        raise Problem(f'Discord did not answer. Try again later: {error}') from None
    if refused:
        parts = {part for part, _ in refused}
        again = '' if look == LOOK else ''.join(f' --{part} {shlex.quote(str(look[part]))}' for part in LOOK if part in parts)
        print('Discord did not accept everything:\n' + ''.join(f'  - {words}\n' for _, words in refused) +
              'Try again later with: cx discord appearance' + again)
    else:
        print('The bot has its new look. Discord can take a minute to show it.')
    return not refused


def appearance(where, arguments):
    look, index = {}, 0
    while index < len(arguments):
        if arguments[index] not in ('--name', '--picture', '--banner', '--about') or index + 1 >= len(arguments):
            raise Problem('Usage: cx discord appearance [--name NAME] [--picture FILE] [--banner FILE] [--about TEXT]')
        look[arguments[index][2:]] = arguments[index + 1]
        index += 2
    look = look or dict(LOOK)
    if look.get('name'):
        look['name'] = check_name(look['name'])
    if not change_look(read_token(), look):
        raise Problem('Some changes are missing')


def ask_look(token, dressed):
    """Part of the setup. A bot that already has a picture is left alone by default."""
    print('Your bot can have the CX look: a name, a picture, a banner and a description.')
    if not ask('Set it up now? (yes/no)', 'no' if dressed else 'yes').lower().startswith('y'):
        print('You can do it later with: cx discord appearance\n')
        return
    look = dict(LOOK)
    while True:
        try:
            look['name'] = check_name(ask('Name of the bot', LOOK['name']))
            chosen = ask('Picture: a PNG, JPG or GIF file, or Enter for the CX logo')
            if chosen:
                look['picture'] = chosen
                image(chosen)
            break
        except Problem as problem:
            print(problem)
            look = dict(LOOK)
    try:
        change_look(token, look)
    except Problem as problem:  # The look can wait. The setup goes on.
        print(problem)
    print()


# Projects

def holds_secrets(path, data_home):
    """The assistant can read everything in a project. Keep tokens and accounts out of it."""
    path = Path(path).resolve()
    return Path.home().resolve().is_relative_to(path) or any(
        private.is_relative_to(path) or path.is_relative_to(private) for private in (token_file().resolve(), Path(data_home).resolve()))


def join(where, arguments):
    config = load(where)
    if arguments:
        if arguments not in (['on'], ['off']):
            raise Problem('Usage: cx discord join [on|off]')
        config['join'] = arguments == ['on']
        save(where, config)
        call(where, 'reload')
    print('Join open Codex and Claude Code sessions: ' + ('on' if config.get('join', True) else 'off'))


def add_project(config, data_home, given, name=None, agent=None, account=None):
    path = Path(given).expanduser()
    if not path.is_dir():
        raise Problem(f'Not a directory: {given}')
    path = str(path.resolve())
    if holds_secrets(path, data_home):
        raise Problem('Choose a project directory. This one contains your home directory, or tokens and accounts of CX')
    projects = [item for item in config.get('projects', []) if item['path'] != path]
    name = name or Path(path).name
    if any(item['name'] == name for item in projects):
        raise Problem(f'The name "{name}" is already used. Choose another one with --name')
    entry = dict(name=name[:60], path=path)
    if agent:
        entry['agent'] = agent
    if account:
        entry['account'] = account
    config['projects'] = sorted([*projects, entry], key=lambda item: item['name'].lower())
    return entry


def add(where, arguments):
    values, options = [], {}
    index = 0
    while index < len(arguments):
        if arguments[index] in ('--name', '--agent', '--account') and index + 1 < len(arguments):
            options[arguments[index][2:]] = arguments[index + 1]
            index += 2
        else:
            values.append(arguments[index])
            index += 1
    if len(values) != 1 or values[0].startswith('-') or options.get('agent') not in (None, 'codex', 'claude'):
        raise Problem('Usage: cx discord add PROJECT [--name NAME] [--agent codex|claude] [--account NAME]')
    config = load(where)
    entry = add_project(config, where['root'].parent, values[0], **options)
    save(where, config)
    call(where, 'reload')
    print(f'Added {entry["name"]} ({entry["path"]}).')


def remove(where, arguments):
    if len(arguments) != 1:
        raise Problem('Usage: cx discord remove PROJECT|NAME')
    config = load(where)
    path = str(Path(arguments[0]).expanduser().resolve())
    kept = [item for item in config['projects'] if arguments[0] != item['name'] and path != item['path']]
    if len(kept) == len(config['projects']):
        raise Problem(f'Not in the list: {arguments[0]}')
    config['projects'] = kept
    save(where, config)
    try:
        answer = call(where, 'reload', timeout=60)
    except OSError:
        answer = dict(ok=False)
    print('Removed. Discord can no longer use it. Its conversations stay in CX.')
    if not answer or not answer.get('ok'):
        print('Its channels disappear when the bot is connected again.')


def projects(where, arguments):
    entries = load(where)['projects']
    for item in entries:
        print(f'{item["name"]}\t{item["path"]}' + (f'\t{item.get("agent") or "any"} {item.get("account") or ""}'.rstrip() if item.get('agent') or item.get('account') else ''))
    if not entries:
        print('No projects yet. Add one with: cx discord add PROJECT')


# Service

def known_secrets(data_home, token):
    """Values that must never appear in a message, wherever they come from."""
    found = {token}
    for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'):
        if os.environ.get(name):
            found.add(os.environ[name])
    files = [Path(os.environ['CX_GH_TOKEN_FILE'])] if os.environ.get('CX_GH_TOKEN_FILE') else []
    files += sorted((Path(data_home) / 'profiles').glob('claude/*/api-key'))
    for file in files:
        with contextlib.suppress(OSError, UnicodeDecodeError):
            found.add(file.read_text()[:4096].strip())
    return tuple(value for value in found if value)


async def serve(where, data_home, running):
    from cx_discord_bot import Bot, Store
    from cx_conversation import DriverError
    from cx_discord_net import DiscordError, Fatal, Gateway, RateLimited, Uncertain

    def log(message):
        print(time.strftime('%Y-%m-%d %H:%M:%S ') + ' '.join(str(message).split())[:600], flush=True)

    def settings():
        value = load(where)
        kept = [item for item in value.get('projects') or [] if not holds_secrets(item['path'], data_home)]
        if len(kept) != len(value.get('projects') or []):
            log('a project that contains tokens or accounts of CX is ignored')
        return dict(value, projects=kept)

    config, token = settings(), read_token()
    store, client = Store(where['root']), rest(token)
    bot = Bot(CX, data_home, client, config, store, known_secrets=known_secrets(data_home, token), log=log, cdn=os.environ.get('CX_DISCORD_CDN'))
    bot.outdated = lambda: installed() != running
    bot.version, bot.image = running['version'], IMAGE
    gateway = bot.gateway = Gateway(token, client, bot.event, log)
    bot.show_presence = gateway.show_presence
    ending = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, ending.set)

    async def renewing():
        """Ends when an update is complete and the bot can start again without interrupting anybody."""
        since, began = None, time.time()
        while True:
            await asyncio.sleep(RENEW_LOOK)
            await asyncio.to_thread(cx_update.start_look, data_home, IMAGE)
            note = cx_update.read(cx_update.note_path(data_home))
            if note.get('program') != str(ROOT) or note.get('at', 0) < began or not bot.outdated():
                since = None
                continue
            since = since or time.monotonic()
            if await bot.at_rest(patient=time.monotonic() - since < RENEW_PATIENCE):
                return

    async def control(reader, writer):
        answer = dict(ok=False)
        try:
            request = json.loads(await asyncio.wait_for(reader.readline(), 5))
            op = request.get('op')
            if op == 'status':
                answer = dict(ok=True, connected=gateway.connected, ready=bot.ready.is_set(), pid=os.getpid(), renews=True, **running, **bot.status())
            elif op == 'stop':
                ending.set()
                answer = dict(ok=True)
            elif op == 'reload':
                config.update(settings())
                paths_now = {item['path'] for item in config['projects']}
                for channel, record in list(store.state['channels'].items()):
                    if record['project'] not in paths_now:
                        await bot.remove_channel(channel)
                bot.spawn(bot.refresh())
                answer = dict(ok=True)
            elif op == 'idle':
                channel = bot.channel_of(request)
                if bot.caught_up and channel and not bot.occupied(channel):
                    talk = bot.talks.get(channel)
                    if talk and request.get('close'):
                        await talk.close(only_idle=True)
                    answer = dict(ok=not bot.occupied(channel))
            elif op in ('notice', 'decide'):  # From the supervisor of a queue
                answer = await (bot.notice if op == 'notice' else bot.queue_decision)(request)
            elif op == 'release':
                details = {}
                ok = await bot.release(str(request.get('agent')), str(request.get('id')), details)
                answer = dict(ok=ok, reason=details.get('reason'))
        except (ValueError, OSError, asyncio.TimeoutError, Problem, DiscordError, RateLimited, Uncertain, DriverError) as error:
            log(f'control request failed: {type(error).__name__}')
        with contextlib.suppress(OSError):
            writer.write(json.dumps(answer).encode() + b'\n')
            await writer.drain()
        writer.close()

    where['socket'].unlink(missing_ok=True)
    here = os.open(where['root'], os.O_RDONLY | os.O_DIRECTORY)
    server = await asyncio.start_unix_server(control, f'/proc/self/fd/{here}/control.sock')
    log(f'cx {running["version"]} bot starts with {len(config["projects"])} project(s)')
    tasks = [asyncio.create_task(work, name=name) for name, work in dict(
        gateway=gateway.run(), menu=bot.menu_loop(), sweep=bot.sweep_loop(), look=bot.look_loop(), ring=bot.ring_loop(), presence=bot.presence_loop(), workflows=bot.workflow_loop(), timers=bot.timer_loop(), renewing=renewing(),
        failed=bot.failed.wait(), ending=ending.wait()).items()]
    code = 0
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            error = bot.failure if task.get_name() == 'failed' else task.exception()
            if task.get_name() == 'renewing' and not error:
                log('starts again with the new version')
                code = RENEW
            if error:
                code = 2 if isinstance(error, Fatal) else 1  # systemd does not repeat a start that needs the owner.
                log(f'stopped: {error}' if isinstance(error, Fatal) else f'stopped after an internal error in {task.get_name()}: {type(error).__name__}: {error}')
    finally:
        server.close()
        where['socket'].unlink(missing_ok=True)
        await gateway.stop()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(bot.shutdown(), 60)
        for task in tasks:
            task.cancel()
        client.close()
        os.close(here)
        log('the bot has stopped')
        # Everything is saved and closed. Nothing may keep the process alive.
        guard = threading.Timer(20, os._exit, (code,))
        guard.daemon = True
        guard.start()
    return code


def run(where, arguments, data_home):
    """The service itself. start and systemd call this."""
    os.umask(0o077)
    where['root'].mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = open(os.open(where['lock'], os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise Problem('The bot already runs on this computer') from None
    running = installed()
    lock.truncate(0)
    lock.write(json.dumps(dict(running, renews=True)))
    lock.flush()
    code = asyncio.run(serve(where, data_home, running))
    if code == RENEW:  # The same process goes on with the new program, so systemd and the log keep it.
        os.execv(sys.executable, [sys.executable, '-B', str(Path(__file__).resolve()), 'run', str(data_home)])
    return code


def tail(where, count):
    try:
        return where['log'].read_text(errors='replace').splitlines()[-count:]
    except FileNotFoundError:
        return []


def start(where, arguments, data_home):
    load(where)
    read_token()
    if call(where, 'status'):
        print('The bot is already running.')
        return 0
    if not shutil.which('docker'):
        raise Problem('Docker is required to run conversations')
    with contextlib.suppress(FileNotFoundError):
        if where['log'].stat().st_size > 5 * 1024 * 1024:
            os.replace(where['log'], where['log'].with_suffix('.1.log'))
    with open(os.open(where['log'], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'a') as log:
        process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), 'run', str(data_home)],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, cwd='/')
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise Problem('The bot could not start:\n  ' + '\n  '.join(tail(where, 4)))
        state = call(where, 'status')
        if state and state.get('ready'):
            print('The bot is running. Open the 🔒-menu channel in Discord.')
            return 0
        time.sleep(.2)
    print('The bot is starting, but is not connected yet. Check: cx discord status')
    return 1


def stop(where, arguments, data_home):
    if not call(where, 'stop'):
        print('The bot is not running.')
        return 0
    deadline = time.monotonic() + 70
    while time.monotonic() < deadline:
        with open(os.open(where['lock'], os.O_RDWR | os.O_CREAT, 0o600), 'w') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                print('The bot has stopped. Discord can no longer reach this computer.')
                return 0
            except BlockingIOError:
                time.sleep(.2)
    raise Problem('The bot is still stopping. Check: cx discord status')


def status(where, arguments, data_home):
    state = call(where, 'status')
    if not state:
        print('The bot is not running.')
        last = tail(where, 2)
        if last:
            print('Last messages:\n  ' + '\n  '.join(last))
        return 1
    words = 'Not connected, retrying' if not state['connected'] else 'Connected' if state['ready'] and not state.get('trouble') else 'Connected, but not ready yet'
    state['version'] = running_version(where, state)
    print(f'{words} (cx {state["version"]}, process {state["pid"]})')
    warn_outdated(state)
    if state.get('trouble'):
        print(f'Problem: {state["trouble"]}')
    print(f'Channels: {state["channels"]} open, {state["working"]} working')
    print(f'Projects: {", ".join(state["projects"]) or "none"}')
    print(f'Conversations: {state["conversations"]} listed, {state["hidden"]} hidden by project or source')
    for line in state.get('reasons', []):
        print(line)
    for folder, count in sorted(state.get('unadded', {}).items()):
        print(f'  {count} in {folder!r} — cx discord add {shlex.quote(folder)}')
    return 0


UNIT = '''[Unit]
Description=CX Discord bot
After=network-online.target docker.service
Wants=network-online.target

[Service]
ExecStart={python} -B {script} run {data}
{environment}Restart=on-failure
RestartSec=30
RestartPreventExitStatus=2

[Install]
WantedBy=default.target
'''


def quoted(value):
    value = str(value)
    if any(ord(c) < 32 for c in value):
        raise Problem('A path contains a control character')
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%') + '"'


def command_word(value):
    return quoted(value).replace('$', '$$')  # Only ExecStart expands variables.


def unit_file():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'systemd' / 'user' / 'cx-discord.service'


def enable(where, arguments, data_home):
    load(where)
    read_token()
    if not shutil.which('systemctl'):
        raise Problem('This computer has no systemd. Start the bot with: cx discord start')
    # Settings only. The unit file is readable by others, so secrets never go into it.
    names = ('CX_DATA_HOME', 'CX_ENV_HOME', 'CX_CACHE_HOME', 'CX_IMAGE', 'CX_MEMORY', 'CX_CPUS', 'CX_PIDS',
             'CX_WORKFLOW_HOME', 'CX_WORKFLOW_DEFAULTS', 'CX_GH_TOKEN_FILE',
             'CX_DISCORD_TOKEN_FILE', 'DOCKER_HOST', 'DOCKER_CONTEXT', 'DOCKER_CONFIG', 'XDG_CONFIG_HOME', 'PATH')
    environment = ''.join(f'Environment={quoted(f"{name}={os.environ[name]}")}\n' for name in names if os.environ.get(name))
    unit = unit_file()
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(UNIT.format(python=command_word(sys.executable), script=command_word(Path(__file__).resolve()), data=command_word(data_home), environment=environment))
    if call(where, 'status'):
        stop(where, [], data_home)
    for command in (['daemon-reload'], ['enable', '--now', unit.name]):
        result = subprocess.run(['systemctl', '--user', *command], capture_output=True, text=True)
        if result.returncode:
            raise Problem('systemd refused: ' + (result.stderr.strip().split('\n')[-1] or 'unknown error'))
    print('The bot starts with your user session from now on.\nTo start it without signing in, also run: loginctl enable-linger')
    return 0


def disable(where, arguments, data_home):
    unit = unit_file()
    if not unit.exists():
        print('The automatic start is not enabled.')
        return 0
    subprocess.run(['systemctl', '--user', 'disable', '--now', unit.name], capture_output=True)
    unit.unlink()
    subprocess.run(['systemctl', '--user', 'daemon-reload'], capture_output=True)
    print('The bot is stopped and no longer starts by itself.')
    return 0


def logs(where, arguments, data_home):
    print('\n'.join(tail(where, 60)) or 'No messages yet.')
    return 0


def idle(where, arguments, data_home):
    # Deletion may close an idle driver. Terminal release can also stop background jobs.
    agent, identity, action = arguments
    state = call(where, 'idle', agent=agent, id=identity, close=action == 'close')
    return 0 if state and state.get('ok') else 1


def release(where, arguments, data_home):
    """Used by the launcher before a terminal opens a conversation."""
    # Check in this helper so scanning history cannot block the SSH event loop.
    # A parked terminal supplies the project and account of its exact launch.
    if len(arguments) == 4 and arguments[0] == 'codex':
        from cx_handoff import Handoff, UnsupportedApproval, check_terminal_policy
        try:
            check_terminal_policy(Handoff(Path(data_home), *arguments).flags())
        except UnsupportedApproval:
            return 4
        except (OSError, ValueError):
            return 1
    state = call(where, 'release', timeout=130, agent=arguments[0], id=arguments[1])
    # A parked terminal can recover after a bot crash only when the
    # service is absent and no process still holds the conversation lock.
    if state is None:
        return 3
    if state.get('ok'):
        return 0
    return {'reply': 5, 'message': 6, 'switch': 7}.get(state.get('reason'), 1)


def main(arguments):
    if not arguments or arguments[0] in ('-h', '--help', 'help'):
        print(USAGE)
        return 0
    if sys.version_info < (3, 11):
        raise Problem('The Discord bot needs Python 3.11 or newer')
    command, data_home, rest_arguments = arguments[0], arguments[1] if len(arguments) > 1 else '', arguments[2:]
    if not data_home.startswith('/'):
        raise Problem('Run this through: cx discord')
    where = paths(data_home)
    simple = dict(join=join, setup=setup, add=add, remove=remove, projects=projects, appearance=appearance)
    service = dict(install_check=install_check, run=run, start=start, stop=stop, status=status, enable=enable, disable=disable, logs=logs, release=release, idle=idle)
    if command in simple:
        simple[command](where, rest_arguments)
        return 0
    if command in service:
        return service[command](where, rest_arguments, data_home)
    raise Problem(f'Unknown command: {command}\n\n{USAGE}')


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Problem as problem:
        print(f'cx: {problem}', file=sys.stderr)
        sys.exit(2)
    except (KeyboardInterrupt, EOFError):
        print(file=sys.stderr)
        sys.exit(130)
