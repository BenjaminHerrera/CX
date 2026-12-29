"""Run only inside a container. Copy regular files between two fresh noexec tmpfs mounts."""
import io
import json
import struct
import os
import stat
import sys
import time

LIMIT = 256 * 1024 * 1024
FILES = 50000
# Byte lengths of a relative pathname and its payload. An empty pair ends
# the stream, so a short read never silently restores a truncated snapshot.
HEADER = struct.Struct('!II')
ARCHIVE_LIMIT = LIMIT + FILES * (4096 + HEADER.size) + HEADER.size
# Exit status of a snapshot that stopped at a limit. Only then does stderr hold
# a report. The archive on stdout is incomplete and must be discarded.
OVER_LIMIT = 3
MEASURE_UNTIL = 80  # Seconds since the start. The host stops everything after 90.
DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


class OverLimit(ValueError):
    """The snapshot is too large ('size') or has too many files ('files')."""


def transfer(source, output, size):
    while size:
        block = source.read(min(size, 65536))
        if not block:
            raise ValueError
        output.write(block)
        size -= len(block)


def snapshot(root='/tmp', output=None):
    if output is None:
        import tempfile
        stream = tempfile.TemporaryFile()
        try:
            snapshot(root, stream)
            stream.seek(0)
            return stream
        except BaseException:
            stream.close()
            raise
    count, remaining = 0, LIMIT

    def visit(parent, path):
        nonlocal remaining, count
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
                        name = os.fsencode('/'.join(path + [item.name]))
                        count += 1
                        remaining -= info.st_size
                        if remaining < 0:
                            raise OverLimit('size')
                        if count > FILES:
                            raise OverLimit('files')
                        if len(name) > 4096:
                            raise ValueError
                        output.write(HEADER.pack(len(name), info.st_size))
                        output.write(name)
                        transfer(stream, output, info.st_size)
    fd = os.open(root, DIRECTORY)
    try:
        visit(fd, [])
    finally:
        os.close(fd)
    output.write(HEADER.pack(0, 0))


def measure(reason, deadline, root='/tmp'):
    """Rank the folders directly under root, counting the same files as a snapshot.

    Totals cover the whole tree. If that takes too long or fails, report none.
    """
    ranking = []

    def visit(parent, depth):
        total = 0
        if depth > 64:
            raise ValueError
        with os.scandir(parent) as entries:
            for item in entries:
                if time.monotonic() > deadline:
                    raise TimeoutError
                try:
                    if item.is_dir(follow_symlinks=False):
                        child = os.open(item.name, DIRECTORY, dir_fd=parent)
                        try:
                            value = visit(child, depth + 1)
                        finally:
                            os.close(child)
                        if depth:
                            total += value
                        elif value:
                            ranking.append([item.name, value])
                            ranking.sort(key=lambda row: (-row[1], row[0]))
                            del ranking[3:]
                    else:
                        info = item.stat(follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                            total += info.st_size if reason == 'size' else 1
                except FileNotFoundError:
                    continue  # Removed in the meantime, so it no longer counts.
        return total
    try:
        fd = os.open(root, DIRECTORY)
        try:
            direct = visit(fd, 0)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return dict(reason=reason, folders=[], direct=None)
    return dict(reason=reason, folders=ranking, direct=direct)


def restore(source, root='/tmp'):
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    remaining = LIMIT
    for count in range(FILES + 1):
        header = source.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError
        length, size = HEADER.unpack(header)
        if not length and not size and not source.read(1):
            return
        remaining -= size
        if remaining < 0 or count == FILES or not 1 <= length <= 4096:
            raise ValueError
        name = source.read(length)
        path = os.fsdecode(name).split('/')
        if len(name) != length or len(path) > 65 or any(part in ('', '.', '..') for part in path):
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
                transfer(source, stream, size)
        finally:
            os.close(parent)


if __name__ == '__main__':
    if sys.argv[1:] == ['snapshot']:
        deadline = time.monotonic() + MEASURE_UNTIL
        try:
            snapshot(output=sys.stdout.buffer)
        except OverLimit as error:
            print(json.dumps(measure(str(error), deadline)), file=sys.stderr, flush=True)
            sys.exit(OVER_LIMIT)
    else:
        try:
            with open('/cx-scratch', 'rb') as source:
                restore(source)
        except Exception:
            print('cx: Scratch restore failed. Some /tmp files may be missing.', file=sys.stderr, flush=True)
        os.execv('/usr/local/bin/cx-entrypoint', ['cx-entrypoint', *sys.argv[1:]])
