"""Isolated diagnostic only; does not change canonical routing or resource admission."""
import json, os, urllib.request, time, argparse
from pathlib import Path

def gate():
    m={l.split(':')[0]:int(l.split()[1])//1024 for l in Path('/proc/meminfo').read_text().splitlines() if l.startswith(('MemAvailable:','SwapFree:'))}
    if m['MemAvailable']<3500 or m['SwapFree']<4090:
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
