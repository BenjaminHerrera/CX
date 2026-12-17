"""Read-only Linux Unix peer check; no RPC, discovery, credentials or history."""
import os
import socket
import struct
import sys


def main():
    if len(sys.argv) != 3 or not sys.argv[1].startswith('/'):
        return 1
    try:
        expected = int(sys.argv[2])
        if expected <= 1 or not hasattr(socket, 'SO_PEERCRED'):
            return 1
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(3)
            client.connect(sys.argv[1])
            value = client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i'))
            pid, uid, _ = struct.unpack('3i', value)
            if pid != expected or uid != os.getuid():
                return 1
        print('verified')
        return 0
    except (OSError, ValueError):
        return 1


if __name__ == '__main__':
    sys.exit(main())
