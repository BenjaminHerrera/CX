"""Files between Discord and the container of a conversation.

An assistant asks for a file with a line of its own in a reply: [[file: PATH]].
This works the same for both CLIs, in an open session and phone-only. A fixed
program inside the container reads the file, so links are followed there, and
nothing outside the project, the added folders and /tmp can leave.
"""
import asyncio
import contextlib
import json
import re
import subprocess

from cx_conversation import SECRET

MARK = re.compile(r'\s*(?:[-*]\s+)?[`*_]{0,3}\[\[file:\s*(\S(?:.*?\S)?)\s*\]\][`*_]{0,3}\s*')
FENCE = re.compile(r' {0,3}(`{3,}|~{3,})')
MOST = 10                       # Files in one reply
SMALL = 10 * 1024 * 1024        # What Discord takes from a bot in an ordinary server
LARGE = 50 * 1024 * 1024        # In a server with boost level 2 or higher
PYTHON = '/usr/bin/python3'
INBOX = '/workspace/.claude/discord-files'  # Claude reads it without a question. It ends with the container.


class Refused(Exception):
    """This file stays on the computer. The words say why."""


def split(text):
    """Return a reply without its file lines, and the paths. Code blocks stay as they are."""
    kept, paths, fence = [], [], None
    for line in text.split('\n'):
        opened = FENCE.match(line)
        if opened:
            if fence is None:
                fence = opened[1]
            elif opened[1][0] == fence[0] and len(opened[1]) >= len(fence):
                fence = None
        found = None if fence or opened else MARK.fullmatch(line)
        if found:
            paths.append(found[1])
        else:
            kept.append(line)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(kept)).strip() if paths else text, paths


def mention(text):
    """The same lines in a copy of an earlier message, where nothing is sent."""
    if '[[file:' not in text:
        return text
    words, paths = split(text)
    return '\n'.join([*([words] if words else []), *(f'📎 {short(path)}' for path in paths)])


def short(path):
    return str(path).rstrip('/').rsplit('/', 1)[-1][-100:] or 'file'


READ = r'''
import fnmatch, json, os, re, stat, sys
path, limit, shape = sys.argv[1], int(sys.argv[2]), sys.argv[3]
def leave(**answer):
    sys.stdout.buffer.write(json.dumps(answer).encode() + b'\n')
    sys.stdout.flush()
    sys.exit()
real = os.path.realpath(os.path.join('/workspace/main', path))
roots = ('/workspace/main/', '/workspace/cx-external/', '/workspace/remote/', '/tmp/')
if not real.startswith(roots):
    leave(refused='outside')
name = os.path.basename(real).lower()
private = ('*.env', '.env.*', '.envrc', '.pgpass', 'credentials', '*.pem', '*.key', '*.p12', '*.pfx', '*.kdbx', 'id_rsa*', 'id_ed25519*', 'id_ecdsa*', '.netrc', '.git-credentials',
           '.npmrc', '.pypirc', '.credentials.json', 'auth.json')
if any(fnmatch.fnmatch(name, item) for item in private) and not name.endswith(('.example', '.sample', '.template', '.pub')):
    leave(refused='private')
try:
    handle = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
except FileNotFoundError:
    leave(refused='missing')
except OSError:
    leave(refused='unreadable')
info = os.fstat(handle)
# A folder on the way can be swapped after the check. This is the file that is open.
if os.readlink('/proc/self/fd/%d' % handle) != real:
    leave(refused='outside')
if stat.S_ISDIR(info.st_mode):
    leave(refused='folder')
if not stat.S_ISREG(info.st_mode):
    leave(refused='unreadable')
secrets = [value for key, value in os.environ.items() if key.endswith(('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY')) and len(value) >= 8]
for source in ('/cx-github-token', '/claude-home/.credentials.json', '/codex-home/auth.json'):
    try:
        other = os.stat(source)
        if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
            leave(refused='private')
        if source == '/cx-github-token' and stat.S_ISREG(other.st_mode) and other.st_size < 4096:
            secrets.append(open(source).read().strip())
    except (OSError, ValueError):
        pass
if info.st_size > limit:
    leave(refused='size', size=info.st_size)
data = b''
while len(data) <= limit:
    part = os.read(handle, min(1 << 20, limit + 1 - len(data)))
    if not part:
        break
    data += part
if len(data) > limit:
    leave(refused='size', size=len(data))
# Whatever the encoding is: UTF-16 puts a zero byte next to each letter.
for view in (data, data.replace(b'\0', b'')):
    if any(len(value) >= 8 and value.encode() in view for value in secrets) or re.search(shape.encode(), view):
        leave(refused='secret')
    if b'\0' not in data:
        break
sys.stdout.buffer.write(json.dumps(dict(name=os.path.basename(real), size=len(data))).encode() + b'\n' + data)
'''

WRITE = r'''
import os, re, secrets, sys
folder, name = sys.argv[1:3]
os.umask(0o077)
os.makedirs(folder, exist_ok=True)
if os.path.realpath(folder) != folder:
    sys.exit(1)
data = sys.stdin.buffer.read()
files = sorted((os.path.join(folder, item) for item in os.listdir(folder)), key=os.path.getmtime)
while files and sum(map(os.path.getsize, files)) + len(data) > 8 << 20:
    os.unlink(files.pop(0))
name = re.sub(r'[^\w.-]', '_', name).strip('.')[-80:] or 'file.txt'
target = os.path.join(folder, secrets.token_hex(3) + '-' + name)
with open(target, 'xb') as output:
    output.write(data)
print(target)
'''

REASONS = dict(outside='It is outside the project, the added folders and `/tmp`.', private='Its name says that it holds passwords or keys.',
               secret='It contains a password or token.', missing='It does not exist.', folder='It is a folder. Ask for a ZIP file of it.',
               unreadable='It cannot be read.')


async def run(container, program, *arguments, given=b'', timeout=60, most=65536):
    """Run a fixed program in the container. It also ends when it writes more than expected."""
    process = await asyncio.create_subprocess_exec('docker', 'exec', '-i', container, PYTHON, '-I', '-c', program, *arguments,
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                   start_new_session=True)

    async def talk():
        process.stdin.write(given)
        with contextlib.suppress(ConnectionError):
            await process.stdin.drain()
        process.stdin.close()
        output = bytearray()
        while part := await process.stdout.read(1 << 18):
            output += part
            if len(output) > most:
                raise ValueError('Too much output')
        await process.wait()
        return bytes(output)
    try:
        output = await asyncio.wait_for(talk(), timeout)
    except BaseException:
        if process.returncode is None:
            process.kill()
        raise
    return process.returncode, output


async def fetch(container, path, limit):
    """Read one file. Return its name and content, or say why it stays there."""
    if '\0' in path or len(path) > 4096:
        raise Refused(REASONS['missing'])
    try:
        # The search for tokens runs there too. It can take long, and must not hold up the bot.
        code, output = await run(container, READ, path, str(limit), SECRET.pattern, most=limit + 65536)
        header, _, data = output.partition(b'\n')
        answer = json.loads(header)
        if 'refused' in answer:
            reason = answer['refused']
            raise Refused(REASONS[reason] if reason != 'size' else
                          f'It has {answer["size"] / 1048576:.1f} MB. Discord takes at most {limit // 1048576} MB.')
        if code or len(data) != answer['size']:
            raise ValueError
        return answer['name'].encode('utf-8', 'replace').decode(), data
    except asyncio.TimeoutError:
        raise Refused('Reading it took too long.') from None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused('The session is not open any more, or CX could not read the file.') from None


async def keep(container, name, content):
    """Save a text for an open Claude session and return its path there."""
    code, output = await run(container, WRITE, INBOX, name, given=content.encode())
    path = output.decode('utf-8', 'replace').strip()
    if code or not path.startswith(INBOX + '/'):
        raise OSError('The file could not be saved in the session')
    return path
