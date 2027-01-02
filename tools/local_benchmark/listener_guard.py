import os, signal, time
from pathlib import Path

def leader_alive(proc):
    # Observe exit without reaping the child or releasing its PID.
    try:
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None
    except (ChildProcessError, OSError):
        return False

def owns_listener(proc, port):
    if not leader_alive(proc): return False
    try:
        inodes=set()
        for f in Path(f'/proc/{proc.pid}/fd').iterdir():
            try: target=os.readlink(f)
            except FileNotFoundError: continue
            if target.startswith('socket:['): inodes.add(target[8:-1])
        rows=[l.split() for l in Path('/proc/net/tcp').read_text().splitlines()[1:]]
        listeners=[r for r in rows if r[3]=='0A' and int(r[1].split(':')[1],16)==port]
        ipv6=[r.split() for r in Path('/proc/net/tcp6').read_text().splitlines()[1:]]
        if any(r[3]=='0A' and int(r[1].split(':')[1],16)==port for r in ipv6): return False
        return len(listeners)==1 and listeners[0][1].split(':')[0]=='0100007F' and listeners[0][9] in inodes and leader_alive(proc)
    except (OSError,ValueError,IndexError): return False

def terminate_group(proc, grace=2):
    # Do not reap the leader until escalation is finished, preventing PID reuse.
    try: os.killpg(proc.pid,signal.SIGTERM)
    except ProcessLookupError: return
    time.sleep(grace)
    try: os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError: pass
