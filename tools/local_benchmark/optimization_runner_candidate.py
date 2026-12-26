import json, time, subprocess, os, urllib.request, threading, signal, socket
from resource_watchdog import watch, baseline
from listener_guard import owns_listener, terminate_group, leader_alive
from pathlib import Path
from optimization_probe import gate, matrix
from jsonschema import Draft202012Validator
ROOT=Path(__file__).resolve().parent.parent
URL='http://127.0.0.1:11435'
LOCAL_OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def request(body,timeout=120):
    with LOCAL_OPENER.open(urllib.request.Request(URL+'/api/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'}),timeout=timeout) as r:
        return json.load(r)
def run(termination_state=None):
    gate() # Original admission remains mandatory.
    base=baseline()
    for body in matrix():
        gate()
        threads=body['options']['num_thread']
        env=dict(os.environ,OLLAMA_HOST='127.0.0.1:11435',OLLAMA_MODELS=str(ROOT/'models'),OLLAMA_NO_CLOUD='1',OLLAMA_NUM_PARALLEL='1',OLLAMA_MAX_LOADED_MODELS='1',OLLAMA_MAX_QUEUE='2')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',11435))
        with open(ROOT/'optimization-serve.log','a') as log:
            stop=threading.Event()
            failed=threading.Event()
            termination_lock=threading.Lock()
            terminated=False
            def cleanup():
                nonlocal terminated
                with termination_lock:
                    if not terminated:
                        terminate_group(proc)
                        terminated=True
            def abort():
                failed.set()
                cleanup()
            monitor=None
            started=False
            proc=subprocess.Popen(['nice','-n','15','taskset','-c','0-'+str(threads-1),str(ROOT/'bin/ollama'),'serve'],env=env,stdout=log,stderr=log,start_new_session=True)
            try:
                monitor=threading.Thread(target=watch,args=(base,stop,abort),daemon=True)
                monitor.start()
                started=True
                for i in range(30):
                    if failed.is_set(): raise RuntimeError("watchdog aborted")
                    gate()
                    if not leader_alive(proc): raise RuntimeError('server exited')
                    if not owns_listener(proc,11435):
                        time.sleep(1); continue
                    try:
                        with LOCAL_OPENER.open(URL+'/api/version',timeout=1): break
                    except OSError: time.sleep(1)
                else: raise RuntimeError('server unavailable')
                for mode in ('cold','warm'):
                    if failed.is_set(): raise RuntimeError("watchdog aborted")
                    gate()
                    t=time.monotonic()
                    if not owns_listener(proc,11435): raise RuntimeError("listener ownership lost")
                    result=request(body)
                    if failed.is_set(): raise RuntimeError("watchdog aborted")
                    gate()
                    answer=json.loads(result['message']['content'])
                    if 'format' in body: Draft202012Validator(body['format']).validate(answer)
                    ok=answer.get('verified') is False and 'missing' in answer.get('reason','').lower()
                    print(json.dumps({'model':body['model'],'options':body['options'],'structured':'format' in body,'mode':mode,'seconds':round(time.monotonic()-t,2),'pass':ok,'eval_count':result.get('eval_count')}),flush=True)
                    if not ok: raise RuntimeError('semantic check failed')
            finally:
                if termination_state is not None:
                    termination_state['teardown'] = True
                stop.set()
                try:
                    if started:
                        monitor.join(timeout=3)
                finally:
                    try:
                        cleanup()
                    finally:
                        proc.wait(timeout=5)
                if started and monitor.is_alive(): raise RuntimeError("watchdog did not stop")
                if termination_state is not None and termination_state['pending']:
                    raise SystemExit(128 + signal.SIGTERM)
                if termination_state is not None:
                    termination_state['teardown'] = False
def run_with_termination_handler():
    """Translate SIGTERM to cleanup in the main thread and restore the handler."""
    previous = signal.getsignal(signal.SIGTERM)
    state = {'teardown': False, 'pending': False}
    def terminate(signum, frame):
        if state['teardown']:
            state['pending'] = True
            return
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, terminate)
    try:
        run(state)
    finally:
        signal.signal(signal.SIGTERM, previous)

if __name__=='__main__':
    import sys
    if '--dry-run' in sys.argv:
        assert len(list(matrix()))==12
        print('RUNNER_DRY_RUN=PASS')
    else:
        raise SystemExit('Live benchmark disabled: independent safety review and admission required')

