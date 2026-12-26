"""Candidate exception watchdog. No live admission authority."""
import time
from pathlib import Path

def sample():
    m={l.split(':')[0]:int(l.split()[1]) for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith(('MemAvailable:','SwapFree:'))}
    v=dict(l.split() for l in Path('/proc/vmstat').read_text().splitlines())
    psi=next(l for l in Path('/proc/pressure/memory').read_text().splitlines() if l.startswith('full '))
    return (m['MemAvailable']//1024,m['SwapFree']//1024,int(v['pswpin']),int(v['pswpout']),float(psi.split()[1].split('=')[1]))

def precheck(base,cur):
    return cur[0]>=12000 and cur[1]>=3800 and cur[2:4]==base[2:4] and cur[4]==0

def safe(base,cur):
    return cur[0]>=3500 and cur[1]>=max(3800,base[1]-16) and cur[3]==base[3] and cur[4]==0

def baseline():
    b=sample()
    for _ in range(60):
        if not precheck(b,sample()): raise RuntimeError('pre-admission pressure')
        time.sleep(1)
    if not precheck(b,sample()): raise RuntimeError('pre-admission pressure')
    return b

def watch(base,stop,abort):
    try:
        while not stop.is_set():
            if not safe(base,sample()):
                abort();return
            stop.wait(1)
    except BaseException:
        abort();raise

if __name__=='__main__':
    b=(13000,3909,10,20,0)
    assert precheck(b,b) and safe(b,b)
    for c in [(3499,3909,10,20,0),(13000,3892,10,20,0),(13000,3909,10,21,0),(13000,3909,10,20,.01)]:
        assert not safe(b,c)
    assert not precheck(b,(13000,3909,11,20,0))
    print('WATCHDOG_PREDICATES=PASS')
