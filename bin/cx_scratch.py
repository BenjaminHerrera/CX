"""Run only inside a container. Copy regular files between two fresh noexec tmpfs mounts."""
import base64
import json
import os
import stat
import sys

LIMIT = 32 * 1024 * 1024
DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def snapshot(root='/tmp'):
    files, remaining = [], LIMIT

    def visit(parent, path):
        nonlocal remaining
        if len(path) > 64:
            raise ValueError
        with os.scandir(parent) as entries:
            for item in entries:
                if item.is_symlink():
                    continue
                if item.is_dir(follow_symlinks=False):
                    child = os.open(item.name, DIRECTORY, dir_fd=parent)
                    try:
                        visit(child, path + [item.name])
                    finally:
                        os.close(child)
                elif item.is_file(follow_symlinks=False):
                    fd = os.open(item.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
                    with os.fdopen(fd, 'rb') as stream:
                        info = os.fstat(fd)
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            continue
                        data = stream.read(remaining + 1)
                        remaining -= len(data)
                        if remaining < 0 or len(files) >= 4096:
                            raise ValueError
                        files.append([path + [item.name], base64.b64encode(data).decode()])
    fd = os.open(root, DIRECTORY)
    try:
        visit(fd, [])
    finally:
        os.close(fd)
    return json.dumps(files).encode()


def restore(raw, root='/tmp'):
    remaining = LIMIT
    for path, encoded in json.loads(raw):
        if not isinstance(path, list) or not 1 <= len(path) <= 65 or any(
                not isinstance(part, str) or part in ('', '.', '..') or '/' in part for part in path):
            raise ValueError
        data = base64.b64decode(encoded, validate=True)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError
        parent = os.open(root, DIRECTORY)
        try:
            for name in path[:-1]:
                try:
                    os.mkdir(name, 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                child = os.open(name, DIRECTORY, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(path[-1], os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
        finally:
            os.close(parent)


if __name__ == '__main__':
    if sys.argv[1:] == ['snapshot']:
        sys.stdout.buffer.write(snapshot())
    else:
        try:
            with open('/cx-scratch', 'rb') as source:
                restore(source.read())
        except Exception:
            print('cx: Scratch restore failed. Some /tmp files may be missing.', file=sys.stderr, flush=True)
        os.execv('/usr/local/bin/cx-entrypoint', ['cx-entrypoint', *sys.argv[1:]])
