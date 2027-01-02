import json, time, subprocess, os, threading, signal, socket
from resource_watchdog import watch, baseline
from listener_guard import owns_listener, terminate_group, leader_alive
from request_guard import request
from pathlib import Path
from optimization_probe import gate, matrix
from jsonschema import Draft202012Validator
ROOT=Path(__file__).resolve().parent.parent
class AbortSignal:
    """Combine watchdog failure with a signal flag without locking in a handler."""
    def __init__(self, failed, state):
        self.failed, self.state = failed, state
    def is_set(self):
        return self.failed.is_set() or bool(self.state and self.state['pending'])
    def wait(self, timeout):
        deadline = time.monotonic() + timeout
        while not self.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0: return False
            self.failed.wait(min(remaining, .05))
        return True

def run(termination_state=None):
    failed=threading.Event()
    cancelled=AbortSignal(failed, termination_state)
    gate() # Original admission remains mandatory.
    try:
        base, policy=baseline(cancelled)
    except RuntimeError:
        if termination_state and termination_state['pending']:
            raise SystemExit(128 + termination_state['pending']) from None
        raise
    for body in matrix():
        if termination_state and termination_state['pending']:
            raise SystemExit(128 + termination_state['pending'])
        gate(policy)
        threads=body['options']['num_thread']
        env={key:os.environ[key] for key in ('HOME','PATH','LANG','LC_ALL','TMPDIR') if key in os.environ}
        env.update(OLLAMA_HOST='127.0.0.1:11435',OLLAMA_MODELS=str(ROOT/'models'),OLLAMA_NO_CLOUD='1',OLLAMA_NUM_PARALLEL='1',OLLAMA_MAX_LOADED_MODELS='1',OLLAMA_MAX_QUEUE='2')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',11435))
        with open(ROOT/'optimization-serve.log','a') as log:
            stop=threading.Event()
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
            if cancelled.is_set():
                if termination_state and termination_state['pending']:
                    raise SystemExit(128 + termination_state['pending'])
                raise RuntimeError('watchdog aborted before launch')
            proc=subprocess.Popen(['nice','-n','15','taskset','-c','0-'+str(threads-1),str(ROOT/'bin/ollama'),'serve'],env=env,stdout=log,stderr=log,start_new_session=True)
            try:
                monitor=threading.Thread(target=watch,args=(base,stop,abort,policy),daemon=True)
                monitor.start()
                started=True
                for i in range(30):
                    if cancelled.is_set(): raise RuntimeError("watchdog or signal aborted")
                    gate(policy)
                    if not leader_alive(proc): raise RuntimeError('server exited')
                    if not owns_listener(proc,11435):
                        time.sleep(1); continue
                    try:
                        request(proc.pid, 11435, '/api/version', None, cancelled, timeout=1); break
                    except (OSError, RuntimeError): time.sleep(1)
                else: raise RuntimeError('server unavailable')
                for mode in ('cold','warm'):
                    if cancelled.is_set(): raise RuntimeError("watchdog or signal aborted")
                    gate(policy)
                    t=time.monotonic()
                    if not owns_listener(proc,11435): raise RuntimeError("listener ownership lost")
                    result=request(proc.pid, 11435, '/api/chat', body, cancelled)
                    if cancelled.is_set(): raise RuntimeError("watchdog or signal aborted")
                    gate(policy)
                    answer=json.loads(result['message']['content'])
                    if 'format' in body: Draft202012Validator(body['format']).validate(answer)
                    ok=answer.get('verified') is False and 'missing' in answer.get('reason','').lower()
                    print(json.dumps({'model':body['model'],'options':body['options'],'structured':'format' in body,'mode':mode,'seconds':round(time.monotonic()-t,2),'pass':ok,'eval_count':result.get('eval_count')}),flush=True)
                    if not ok: raise RuntimeError('semantic check failed')
            finally:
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
                    raise SystemExit(128 + termination_state['pending'])
def run_with_termination_handler():
    """Record termination signals without interrupting creation or cleanup."""
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    state = {'pending': 0}
    def terminate(signum, frame):
        state['pending'] = signum
    installed = []
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, terminate)
            installed.append(sig)
        run(state)
    finally:
        for sig in reversed(installed):
            signal.signal(sig, previous[sig])
    if state['pending']:
        raise SystemExit(128 + state['pending'])

if __name__=='__main__':
    import sys
    if '--dry-run' in sys.argv:
        assert len(list(matrix()))==12
        print('RUNNER_DRY_RUN=PASS')
    else:
        raise SystemExit('Live benchmark disabled: independent safety review and admission required')

