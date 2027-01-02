#!/usr/bin/env python3
"""cx update: install the newest published release, and let everything that is open know about it.

Only releases count, never the development branch. The old version stays in use until the new one is complete:
install.sh builds the image first and replaces the program last. If it fails, the image gets its old version back.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'BenjaminHerrera/CX'
HOUR, DAY = 3600, 86400
TRIES = 3  # An automatic update that fails is tried again on the next days, and then left to the owner.
LARGEST = 64 * 1024 * 1024
USAGE = '''Usage: cx update                 Install the newest release
       cx update --check         Only say whether there is one
       cx update --auto on|off   Look once an hour and install a new release by itself (default: off)
       cx update --sessions on|off
                                 Whether open sessions move to an installed version by themselves (default: on)

Open sessions and the Discord bot move to the new version as soon as they are idle.'''


class Problem(Exception):
    pass


def number(version):
    return tuple(map(int, version.split('.')))


def current():
    return (ROOT / 'VERSION').read_text().strip()


def prefix():
    """Where install.sh has put this program. Other copies of CX belong to whoever made them."""
    places = [ROOT.parents[2]] if len(ROOT.parents) > 2 else []
    with contextlib.suppress(OSError):  # The folder of CX can be a link to another drive.
        places.insert(0, Path((ROOT / '.cx-prefix').read_text().strip()))
    for place in places:
        if (ROOT / '.cx-managed').is_file() and (place / 'share' / 'cx' / 'program').resolve() == ROOT and (place / 'bin' / 'cx').resolve() == ROOT / 'bin' / 'cx':
            return place
    if (ROOT / '.git').exists():
        raise Problem('This CX runs from a Git checkout. Update it with git, then run ./install.sh or cx --build.')
    raise Problem(f'Only an installed CX can update itself, and this one is a portable copy.\nDownload the new one from https://github.com/{REPOSITORY}/releases/latest')


def write(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}')
    with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), 'w') as file:
        json.dump(value, file)
    os.replace(temporary, path)


def read(path):
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as file:
            value = json.loads(file.read(65536))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def settings(home):
    return read(Path(home) / 'update.json')


def change(home, **values):
    write(Path(home) / 'update.json', {**settings(home), **values})


# What is installed. Sessions, the bot and the supervisor look at this note, and only then at their own version.

def docker(*arguments):
    try:
        return subprocess.run(['docker', *arguments], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as error:
        return subprocess.CompletedProcess(arguments, 1, '', str(error))


def image_id(image):
    found = docker('image', 'inspect', '--format', '{{.Id}}', image)
    value = found.stdout.strip()
    return value if not found.returncode and re.fullmatch('sha256:[a-f0-9]{64}', value) else None


def note_path(home):
    return Path(home) / 'installed.json'


def installed(home, image):
    """Written at the end of an installation or a build, when the program and its image belong together again."""
    before, identity = read(note_path(home)), image_id(image)
    old = [value for value in before.get('old', []) if isinstance(value, str) and re.fullmatch('sha256:[a-f0-9]{64}', value)]
    if before.get('image') == image and before.get('id') not in (None, identity, *old):
        old.append(before['id'])
    kept = [value for value in old if value != identity and not forget(value)]
    write(note_path(home), dict(program=str(ROOT), version=current(), image=image, id=identity, at=time.time(), old=kept[-20:]))


def forget(identity):
    """Remove an image of an earlier version that nothing uses and that nobody has named. True when it is gone."""
    found = docker('image', 'inspect', '--format', '{{json .RepoTags}}', identity)
    if found.returncode:
        return 'no such image' in found.stderr.lower()
    return found.stdout.strip() in ('[]', 'null') and not docker('image', 'rm', identity).returncode  # Without force: a container that uses it keeps it.


# Downloading

def fetch(url, limit, target=None):
    request = urllib.request.Request(url, headers={'User-Agent': 'cx-update', 'Accept': 'application/vnd.github+json' if target is None else 'application/octet-stream'})
    data, total = [], 0
    with urllib.request.urlopen(request, timeout=30) as answer:
        while chunk := answer.read(1 << 16):
            total += len(chunk)
            if total > limit:
                raise Problem('The download is larger than a release of CX can be.')
            target.write(chunk) if target else data.append(chunk)
    return b''.join(data)


def newest():
    """The newest published release. GitHub leaves out drafts and pre-releases here."""
    base = os.environ.get('CX_UPDATE_API') or 'https://api.github.com'
    try:
        release = json.loads(fetch(f'{base}/repos/{REPOSITORY}/releases/latest', 4 * 1024 * 1024))
        found = re.fullmatch(r'v([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})', release['tag_name'])
        if not found or release.get('draft') or release.get('prerelease'):
            raise ValueError
        digests = {asset['name']: asset.get('digest') for asset in release.get('assets', [])}
    except urllib.error.HTTPError as error:
        raise Problem(f'GitHub did not answer as expected ({error.code}). Try again later.') from None
    except OSError:
        raise Problem('GitHub cannot be reached. Check the connection and try again.') from None
    except (ValueError, KeyError, TypeError):
        raise Problem('GitHub named no release that this version understands.') from None
    return found[1], digests


def download(version, digests, folder):
    base = os.environ.get('CX_UPDATE_DOWNLOADS') or f'https://github.com/{REPOSITORY}/releases/download'
    name = f'cx-{version}-install.tar.gz'
    try:
        sums = fetch(f'{base}/v{version}/SHA256SUMS', 65536).decode('ascii', 'replace')
        with open(folder / name, 'xb') as file:
            fetch(f'{base}/v{version}/{name}', LARGEST, file)
    except OSError as error:  # Also an answer such as 404, and a full disk.
        raise Problem(f'The release {version} could not be downloaded: {error}') from None
    wanted = re.findall(rf'(?m)^([a-f0-9]{{64}}) [ *]{re.escape(name)}$', sums)
    with open(folder / name, 'rb') as file:
        found = hashlib.file_digest(file, 'sha256').hexdigest()
    if wanted != [found] or digests.get(name) not in (None, 'sha256:' + found):
        raise Problem('The download does not match its checksum. Nothing was installed. Try again later.')
    return folder / name


def unpack(archive, folder, version):
    """Only plain files and folders below the one folder of the package."""
    top, size = f'cx-{version}-install', 0
    try:
        with tarfile.open(archive, 'r:gz') as package:
            for member in package:
                parts = member.name.split('/')
                size += member.size
                if parts[0] != top or any(part in ('', '.', '..') for part in parts) or not (member.isfile() or member.isdir()) or size > 4 * LARGEST:
                    raise Problem('The package has an unexpected content. Nothing was installed.')
                target = folder / member.name
                if member.isdir():
                    target.mkdir(mode=0o755, parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                with package.extractfile(member) as source, open(target, 'xb') as file:
                    shutil.copyfileobj(source, file)
                target.chmod(0o755 if member.mode & 0o100 else 0o644)
        if (folder / top / 'VERSION').read_text().strip() != version:
            raise Problem('The package contains another version. Nothing was installed.')
    except (OSError, tarfile.TarError, EOFError) as error:
        raise Problem(f'The package could not be unpacked: {error}') from None
    return folder / top


# Installing

@contextlib.contextmanager
def alone(place):
    """One update of this installation at a time, whoever starts it."""
    with open(os.open(place / 'share' / 'cx' / '.update.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem('Another update is running.') from None
        yield


def busy():
    """Whether an update of this installation runs, whoever started it."""
    place = prefix()
    try:
        with alone(place):
            return False
    except Problem:
        return True


def install(home, image, place, package, log):
    """Run the installer of the new version. If it fails or somebody stops it, the program and its image stay a pair."""
    before, program = image_id(image), place / 'share' / 'cx' / 'program'
    old = (program / 'VERSION').read_text()
    environment = {**os.environ, 'CX_DATA_HOME': str(home), 'CX_IMAGE': image}
    for name in ('CX_AGENT', 'CX_ACCOUNT', 'CX_SELECTED_PROFILE'):
        environment.pop(name, None)
    last, process = b'', subprocess.Popen([str(package / 'install.sh'), '--prefix', str(place)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, env=environment, cwd=package)
    try:
        for line in process.stdout:
            last = line.strip() or last
            with contextlib.suppress(OSError, ValueError):  # A full disk must not end the installer in the middle.
                log.write(line)
        if not process.wait():
            return
    except BaseException:
        process.stdout.close()
        process.terminate()
        process.wait()
        together(home, image, place, old, before)
        raise
    if together(home, image, place, old, before):  # Only something after the installation went wrong.
        return
    raise Problem(f'The installation failed: {last.decode(errors="replace")[:300]}\nThe old version stays in use.')


def together(home, image, place, old, before):
    """After an installer that did not finish: give the old program its old image, or keep the new pair. True for the new one."""
    program = place / 'share' / 'cx' / 'program'
    if not program.exists():  # It stopped between the two renames.
        backups = sorted((place / 'share' / 'cx').glob('backup-*/program'), key=lambda path: path.parent.stat().st_mtime)
        if backups:
            backups[-1].rename(program)
    with contextlib.suppress(OSError):
        if (program / 'VERSION').read_text() != old and (place / 'bin' / 'cx').resolve() == program.resolve() / 'bin' / 'cx':
            subprocess.run([sys.executable, '-B', str(program / 'bin' / 'cx_update.py'), str(home), image, '--installed'], stdin=subprocess.DEVNULL, check=False)
            return True
    if before and image_id(image) != before:
        docker('tag', before, image)
    return False


def update(home, image, place, show=print):
    """Install the newest release if it is newer. Returns its version, or None."""
    version, digests = newest()
    if number(version) <= number(current()):
        return None
    show(f'Installing CX {version}. The image is built first, which can take several minutes ...')
    root = Path(home) / 'update'
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        package = unpack(download(version, digests, Path(folder)), Path(folder), version)
        with open(os.open(root / 'log', os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), 'wb', buffering=0) as log:
            install(home, image, place, package, log)
        if b'Your own text for Codex stays' in (root / 'log').read_bytes():
            show('Your own text for Codex in config.toml stays. Codex may not know what is new. To see what is missing, run: cx --doctor')
    change(home, tried={}, failed=None)
    return version


def due(home, now=None):
    """Whether the hourly look is wanted now. Cheap, because every open session asks."""
    now, saved = time.time() if now is None else now, settings(home)
    return saved.get('auto') is True and not within(saved.get('checked'), HOUR, now)


def within(then, seconds, now):
    """Whether it was less than this long ago. A time in the future comes from a wrong clock and does not count."""
    return isinstance(then, (int, float)) and 0 <= now - then < seconds


def look(home, image):
    """Without anybody at the computer. What goes wrong is noted for the Discord bot and for cx update --check."""
    if not due(home):
        return
    place = prefix()
    with alone(place):
        if not due(home):
            return
        change(home, checked=time.time())
        try:
            version, _ = newest()
        except Problem:
            return  # No connection is no failure of an update.
        saved = settings(home)
        tried = saved.get('tried') or {}
        if number(version) <= number(current()) or tried.get(version, 0) >= TRIES:
            return
        if tried.get(version) and within(saved.get('tried_at'), DAY, time.time()):
            return  # Each try builds an image and, if it fails, sends a message.
        change(home, tried={version: tried.get(version, 0) + 1}, tried_at=time.time())
        try:
            update(home, image, place, show=lambda *_: None)
        except (Problem, OSError, ValueError, subprocess.SubprocessError) as problem:
            change(home, failed=dict(version=version, reason=str(problem)[:600], at=time.time(), last=tried.get(version, 0) + 1 >= TRIES))


def start_look(home, image):
    """Look for a new release beside the work, if it is time."""
    if due(home):
        with contextlib.suppress(OSError, Problem):
            prefix()  # A portable copy can share the settings, and never updates itself.
            subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(home), image, '--look'], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd='/')


def start_asked(home, image, version):
    """Update for somebody who cannot see this program, and outlive the bot, which starts again afterwards."""
    prefix()
    subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(home), image, '--asked', version], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd='/')


def asked(home, image, version):
    try:
        place = prefix()
        with alone(place):
            update(home, image, place, show=lambda *_: None)
    except (Problem, OSError, ValueError, subprocess.SubprocessError) as problem:
        change(home, failed=dict(version=version, reason=str(problem)[:600], at=time.time(), asked=True))


def automatic(home, on):
    """Switch automatic updates on or off. A release that failed gets new tries."""
    if on:
        prefix()
    change(home, auto=on, checked=None, tried={})


def stopped(*_):
    raise KeyboardInterrupt


def main(arguments):
    if sys.version_info < (3, 11):
        raise Problem('cx update needs Python 3.11 or newer.')
    home, image, *rest = arguments
    os.umask(0o077)
    for name in (signal.SIGTERM, signal.SIGHUP):  # A closed terminal, or the end of the service that started it
        signal.signal(name, stopped)
    if rest == ['--installed']:
        installed(home, image)
    elif rest == ['--due']:
        start_look(home, image)
    elif rest in (['--look'], ['--daily']):  # A bot or session of 2.10 or 2.11 that still runs uses the second name.
        look(home, image)
    elif len(rest) == 2 and rest[0] == '--asked':
        asked(home, image, rest[1])
    elif rest == ['--check']:
        version, _ = newest()
        newer = number(version) > number(current())
        print(f'CX {version} is available. You have {current()}. Install it with: cx update' if newer else f'CX {current()} is the newest release.')
        failed = settings(home).get('failed')
        if newer and failed and failed.get('version') == version:
            print(f'The last {"" if failed.get("asked") else "automatic "}try failed: {failed.get("reason")}')
    elif len(rest) in (1, 2) and rest[0] == '--auto':
        if len(rest) == 2:
            if rest[1] not in ('on', 'off'):
                raise Problem('Use cx update --auto on or cx update --auto off.')
            automatic(home, rest[1] == 'on')
        print('CX looks for a new release once an hour and installs it by itself.' if settings(home).get('auto') is True else 'CX installs new releases only when you run cx update.')
    elif len(rest) in (1, 2) and rest[0] == '--sessions':
        if len(rest) == 2:
            if rest[1] not in ('on', 'off'):
                raise Problem('Use cx update --sessions on or cx update --sessions off.')
            change(home, sessions=rest[1] == 'on')
        print('Open sessions stay on their version until you press Ctrl-] u or open them again.' if settings(home).get('sessions') is False else 'Open sessions move to an installed version as soon as they are idle.')
    elif not rest:
        place = prefix()
        with alone(place):
            version = update(home, image, place)
        print(f'CX {version} is installed. Open sessions and the Discord bot move to it as soon as they are idle.' if version else f'CX {current()} is the newest release.')
    elif rest[0] in ('-h', '--help', 'help'):
        print(USAGE)
    else:
        raise Problem(USAGE)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except Problem as problem:
        print(f'cx: {problem}', file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print(f'\ncx: Stopped. CX {current()} is in use.', file=sys.stderr)
        sys.exit(130)
