"""Candidate exception watchdog. No live admission authority."""
import time
from pathlib import Path
from optimization_probe import load_policy

def sample():
    m={l.split(':')[0]:int(l.split()[1]) for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith(('MemAvailable:','SwapFree:'))}
    v=dict(l.split() for l in Path('/proc/vmstat').read_text().splitlines())
    psi=next(l for l in Path('/proc/pressure/memory').read_text().splitlines() if l.startswith('full '))
    return (m['MemAvailable']//1024,m['SwapFree']//1024,int(v['pswpin']),int(v['pswpout']),float(psi.split()[1].split('=')[1]))

def precheck(base,cur,policy=None):
    p = load_policy() if policy is None else policy
    return cur[0]>=p['baseline_available_mib'] and cur[1]>=p['baseline_swap_free_mib'] and cur[2:4]==base[2:4] and cur[4]==0

def safe(base,cur,policy=None):
    p = load_policy() if policy is None else policy
    return cur[0]>=p['runtime_available_mib'] and cur[1]>=max(p['runtime_swap_floor_mib'],base[1]-p['max_swap_drop_mib']) and cur[3]==base[3] and cur[4]==0

def baseline():
    policy=load_policy()
    b=sample()
    for _ in range(policy['baseline_samples']):
        if load_policy() != policy: raise RuntimeError('benchmark safety policy changed during baseline')
        if not precheck(b,sample(),policy): raise RuntimeError('pre-admission pressure')
        time.sleep(policy['sample_interval_ms']/1000)
    if load_policy() != policy: raise RuntimeError('benchmark safety policy changed during baseline')
    if not precheck(b,sample(),policy): raise RuntimeError('pre-admission pressure')
    return b, policy

def watch(base,stop,abort,expected_policy):
    try:
        while not stop.is_set():
            policy=load_policy()
            if policy != expected_policy: raise RuntimeError('benchmark safety policy changed during run')
            if not safe(base,sample(),policy):
                abort();return
            stop.wait(policy['sample_interval_ms']/1000)
    except BaseException:
        abort();raise


