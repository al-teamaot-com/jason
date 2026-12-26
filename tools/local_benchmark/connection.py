"""Offline Linux loopback connection guard; no inference entrypoint."""
import os, socket, time
from pathlib import Path

def owned_peer(sock, pid):
    local, peer = sock.getsockname(), sock.getpeername()
    if local[0] != '127.0.0.1' or peer[0] != '127.0.0.1': return False
    def addr(a): return '0100007F:%04X' % a[1]
    try:
        inodes=set()
        for f in Path(f'/proc/{pid}/fd').iterdir():
            try: target=os.readlink(f)
            except FileNotFoundError: continue
            if target.startswith('socket:['): inodes.add(target[8:-1])
        rows=[l.split() for l in Path('/proc/net/tcp').read_text().splitlines()[1:]]
        return any(r[1]==addr(peer) and r[2]==addr(local) and r[3]=='01' and r[9] in inodes for r in rows)
    except (OSError, IndexError, ValueError): return False

def connect_verified(pid, port, abort, timeout=3):
    deadline=time.monotonic()+timeout
    if abort.is_set(): raise RuntimeError('aborted')
    s=socket.create_connection(('127.0.0.1',port),timeout=min(timeout,1))
    try:
        while time.monotonic()<deadline:
            if abort.is_set(): raise RuntimeError('aborted')
            if owned_peer(s,pid): return s
            abort.wait(.02)
        raise RuntimeError('peer ownership not established')
    except BaseException:
        s.close(); raise
