"""Isolated diagnostic only; does not change canonical routing or resource admission."""
import json, os, urllib.request, time, argparse, sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path: sys.path.insert(0, str(REPO_ROOT))
from tools.isolated_service_common import load_json

POLICY_PATH = REPO_ROOT / 'config/local-benchmark-safety-policy.json'
POLICY_KEYS = {'schema_version', 'gate_available_mib', 'gate_swap_free_mib',
               'baseline_available_mib', 'baseline_swap_free_mib',
               'runtime_available_mib', 'runtime_swap_floor_mib',
               'max_swap_drop_mib', 'baseline_samples', 'sample_interval_ms'}

def load_policy():
    """Load a normal-mode policy; a config record cannot grant exceptions."""
    try:
        policy = load_json(POLICY_PATH)
        if set(policy) != POLICY_KEYS or policy['schema_version'] != '1.0':
            raise ValueError('unexpected policy fields or version')
        if any(type(policy[key]) is not int for key in POLICY_KEYS - {'schema_version'}):
            raise ValueError('policy values must be integers')
        gate_mem, gate_swap = policy['gate_available_mib'], policy['gate_swap_free_mib']
        if (gate_mem < 3500 or gate_swap < 4090
                or policy['baseline_available_mib'] < gate_mem
                or policy['baseline_swap_free_mib'] < gate_swap
                or policy['runtime_available_mib'] < gate_mem
                or policy['runtime_swap_floor_mib'] < gate_swap
                or not 0 <= policy['max_swap_drop_mib'] <= 16
                or not 100 <= policy['sample_interval_ms'] <= 1000
                or not 60 <= policy['baseline_samples'] <= 3600
                or policy['baseline_samples'] * policy['sample_interval_ms'] < 60000):
            raise ValueError('policy outside normal safety envelope')
        return policy
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise RuntimeError('invalid or missing benchmark safety policy') from exc

def gate(expected_policy=None):
    policy = load_policy()
    if expected_policy is not None and policy != expected_policy:
        raise RuntimeError('benchmark safety policy changed during run')
    m={l.split(':')[0]:int(l.split()[1])//1024 for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith(('MemAvailable:','SwapFree:'))}
    if m['MemAvailable']<policy['gate_available_mib'] or m['SwapFree']<policy['gate_swap_free_mib']:
        raise RuntimeError('resource gate: '+json.dumps(m))
    return m

def payload(model,ctx,threads,structured):
    assert threads in (2,4) and ctx in (4096,8192,16384,32768)
    b={'model':model,'messages':[{'role':'user','content':'Return a JSON object with verified false and reason missing live evidence.'}],'stream':False,'think':False,'keep_alive':'2m','options':{'temperature':0,'num_ctx':ctx,'num_predict':128,'num_thread':threads}}
    if structured:
        b['format']={'type':'object','properties':{'verified':{'type':'boolean'},'reason':{'type':'string'}},'required':['verified','reason'],'additionalProperties':False}
    return b

def matrix():
    for model in ('qwen3.5:4b','qwen3.5:9b'):
        for ctx,threads,structured in [(32768,2,True),(4096,2,True),(8192,2,True),(16384,2,True),(4096,4,True),(4096,2,False)]:
            yield payload(model,ctx,threads,structured)

def main():
    p=argparse.ArgumentParser();p.add_argument('--dry-run',action='store_true');a=p.parse_args()
    rows=list(matrix())
    if a.dry_run:
        assert len(rows)==12
        assert all(r['options']['num_thread'] in (2,4) and not r['think'] for r in rows)
        print('MATRIX_VALID=PASS cases=12; no network or inference')
        return
    gate()
    raise SystemExit('Live execution intentionally not admitted; review resource gate and runner first.')
if __name__=='__main__':main()

