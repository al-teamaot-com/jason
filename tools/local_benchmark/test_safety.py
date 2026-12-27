import os
import signal
import socket
import subprocess
import sys
import time
import tempfile
import threading
from pathlib import Path
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch
import listener_guard as guard
import optimization_runner_candidate as runner
import resource_watchdog as watchdog

class SafetyTests(unittest.TestCase):
    def test_signal_during_baseline_stops_before_launch(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig):
                previous=signal.getsignal(sig)
                def interrupt(_timeout):
                    os.kill(os.getpid(), sig)
                    return True
                with patch.object(runner,'gate',lambda *args:None), \
                     patch.object(watchdog,'sample',return_value=(15000,4200,1,2,0)), \
                     patch.object(runner.AbortSignal,'wait',side_effect=interrupt), \
                     patch.object(runner.subprocess,'Popen') as spawn:
                    with self.assertRaises(SystemExit) as result:
                        runner.run_with_termination_handler()
                self.assertEqual(result.exception.code,128+sig)
                spawn.assert_not_called()
                self.assertIs(signal.getsignal(sig),previous)

    def test_signal_after_admission_check_stops_before_launch(self):
        def gate(*args):
            if args: os.kill(os.getpid(), signal.SIGTERM)
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): pass
            def is_alive(self): return False
        with patch.multiple(runner, gate=gate, baseline=lambda *args:(None,{}),
                            matrix=lambda:[{'options':{'num_thread':2}}],
                            terminate_group=lambda proc:None), \
             patch.object(runner.threading,'Thread',Monitor), \
             patch.object(runner.socket,'socket',return_value=nullcontext(MagicMock())), \
             patch.object(runner.subprocess,'Popen') as spawn, \
             patch('builtins.open',return_value=nullcontext(MagicMock())):
            with self.assertRaises(SystemExit): runner.run_with_termination_handler()
        spawn.assert_not_called()

    def test_child_does_not_inherit_provider_credentials(self):
        p=MagicMock()
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): pass
            def is_alive(self): return False
        with patch.dict(os.environ, {'OPENAI_API_KEY':'synthetic-test-value'}), \
             patch.multiple(runner, gate=lambda *args:None, baseline=lambda *args:(None,{}),
                            matrix=lambda:[{'options':{'num_thread':2}}],
                            leader_alive=lambda proc:False, terminate_group=lambda proc:None), \
             patch.object(runner.threading,'Thread',Monitor), \
             patch.object(runner.socket,'socket',return_value=nullcontext(MagicMock())), \
             patch.object(runner.subprocess,'Popen',return_value=p) as spawn, \
             patch('builtins.open',return_value=nullcontext(MagicMock())):
            with self.assertRaisesRegex(RuntimeError,'server exited'): runner.run()
        env=spawn.call_args.kwargs['env']
        self.assertNotIn('OPENAI_API_KEY',env)
        self.assertEqual(env['OLLAMA_NO_CLOUD'],'1')
        self.assertEqual(set(env)-{'HOME','PATH','LANG','LC_ALL','TMPDIR'},
                         {'OLLAMA_HOST','OLLAMA_MODELS','OLLAMA_NO_CLOUD',
                          'OLLAMA_NUM_PARALLEL','OLLAMA_MAX_LOADED_MODELS','OLLAMA_MAX_QUEUE'})

    def test_signal_flag_cancels_wait_and_preserves_watchdog_cancellation(self):
        failed = threading.Event(); state = {'pending': 0}
        abort = runner.AbortSignal(failed, state)
        self.assertFalse(abort.wait(.01))
        state['pending'] = signal.SIGTERM
        self.assertTrue(abort.is_set()); self.assertTrue(abort.wait(.1))
        state['pending'] = 0; failed.set()
        self.assertTrue(abort.is_set()); self.assertTrue(abort.wait(.1))

    def test_exit_not_reaped(self):
        p = subprocess.Popen([sys.executable, '-c', 'pass'], start_new_session=True)
        try:
            for _ in range(200):
                if not guard.leader_alive(p): break
                time.sleep(.01)
            self.assertFalse(guard.leader_alive(p))
            self.assertEqual(os.waitid(os.P_PID,p.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT).si_pid,p.pid)
        finally:
            guard.terminate_group(p,.01)
            p.wait(timeout=5)

    def test_ipv6_conflict(self):
        p = subprocess.Popen([sys.executable,'-c','import socket,time; s=socket.socket(); s.bind(("127.0.0.1",0)); s.listen(); print(s.getsockname()[1],flush=True); time.sleep(30)'],stdout=subprocess.PIPE,text=True,start_new_session=True)
        try:
            port=int(p.stdout.readline())
            self.assertTrue(guard.owns_listener(p,port))
            with socket.socket(socket.AF_INET6) as s:
                s.setsockopt(socket.IPPROTO_IPV6,socket.IPV6_V6ONLY,1)
                s.bind(('::1',port)); s.listen()
                self.assertFalse(guard.owns_listener(p,port))
            self.assertTrue(guard.owns_listener(p,port))
        finally:
            guard.terminate_group(p,.01); p.wait(timeout=5); p.stdout.close()

    def test_watchdog_start_failure_cleans_up(self):
        p=MagicMock(); calls=[]
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): raise RuntimeError("thread startup failed")
        with patch.multiple(runner,gate=lambda *args:None,baseline=lambda *args:(None,{}),matrix=lambda:[{"options":{"num_thread":2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,"Thread",Monitor),patch.object(runner.socket,"socket",return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,"Popen",return_value=p),patch("builtins.open",return_value=nullcontext(MagicMock())):
            with self.assertRaisesRegex(RuntimeError,"thread startup failed"): runner.run()
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)

    def test_request_requires_actual_connection_owner_before_sending(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'received'
            program = '''
import http.server, pathlib, sys
marker = pathlib.Path(sys.argv[1])
class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        marker.write_bytes(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200); self.end_headers(); self.wfile.write(b'{}')
    def log_message(self, *args): pass
server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
'''
            p = subprocess.Popen([sys.executable, '-c', program, str(marker)],
                                 stdout=subprocess.PIPE, text=True, start_new_session=True)
            other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     start_new_session=True)
            try:
                port = int(p.stdout.readline())
                with self.assertRaisesRegex(RuntimeError, 'ownership not established'):
                    runner.request(other.pid, port, '/api/chat', {'private':'payload'}, threading.Event(), timeout=1)
                self.assertFalse(marker.exists())
                with patch.dict(os.environ, {'http_proxy':'http://127.0.0.1:1', 'no_proxy':''}):
                    self.assertEqual(runner.request(p.pid, port, '/api/chat', {'ok':True}, threading.Event(), timeout=3), {})
                self.assertEqual(marker.read_text(), '{"ok": true}')
            finally:
                guard.terminate_group(p, .01); p.wait(timeout=5); p.stdout.close()
                guard.terminate_group(other, .01); other.wait(timeout=5)

    def test_sigterm_runs_cleanup_and_restores_handler(self):
        p=MagicMock(); calls=[]; previous=signal.getsignal(signal.SIGTERM)
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): os.kill(os.getpid(),signal.SIGTERM)
            def join(self, timeout): pass
            def is_alive(self): return False
        with patch.multiple(runner,gate=lambda *args:None,baseline=lambda *args:(None,{}),matrix=lambda:[{"options":{"num_thread":2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,"Thread",Monitor),patch.object(runner.socket,"socket",return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,"Popen",return_value=p),patch("builtins.open",return_value=nullcontext(MagicMock())):
            with self.assertRaises(SystemExit): runner.run_with_termination_handler()
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)
        self.assertIs(signal.getsignal(signal.SIGTERM),previous)

    def test_sigterm_inside_spawn_does_not_lose_process_handle(self):
        p=MagicMock(); calls=[]; previous=signal.getsignal(signal.SIGTERM)
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): pass
            def is_alive(self): return False
        def spawn(*args, **kwargs):
            os.kill(os.getpid(), signal.SIGTERM)
            return p
        with patch.multiple(runner, gate=lambda *args:None, baseline=lambda *args:(None,{}),
                matrix=lambda:[{'options':{'num_thread':2}}],
                terminate_group=lambda proc:calls.append(proc)), \
             patch.object(runner.threading, 'Thread', Monitor), \
             patch.object(runner.socket, 'socket', return_value=nullcontext(MagicMock())), \
             patch.object(runner.subprocess, 'Popen', side_effect=spawn), \
             patch('builtins.open', return_value=nullcontext(MagicMock())):
            with self.assertRaises(SystemExit): runner.run_with_termination_handler()
        self.assertEqual(calls, [p]); p.wait.assert_called_once_with(timeout=5)
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_real_child_is_reaped_when_sigterm_arrives_during_spawn(self):
        real_popen = subprocess.Popen
        spawned = []
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): pass
            def is_alive(self): return False
        def spawn(*args, **kwargs):
            proc=real_popen([sys.executable, '-c',
                'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print("ready",flush=True); time.sleep(30)'],
                stdout=subprocess.PIPE, text=True, start_new_session=True)
            spawned.append(proc)
            if proc.stdout.readline().strip() != 'ready': raise RuntimeError('child not ready')
            os.kill(os.getpid(), signal.SIGTERM)
            return proc
        def terminate(proc): guard.terminate_group(proc, .05)
        try:
            with patch.multiple(runner, gate=lambda *args:None, baseline=lambda *args:(None,{}),
                    matrix=lambda:[{'options':{'num_thread':2}}], terminate_group=terminate), \
                 patch.object(runner.threading, 'Thread', Monitor), \
                 patch.object(runner.socket, 'socket', return_value=nullcontext(MagicMock())), \
                 patch.object(runner.subprocess, 'Popen', side_effect=spawn), \
                 patch('builtins.open', return_value=nullcontext(MagicMock())):
                with self.assertRaises(SystemExit): runner.run_with_termination_handler()
            self.assertEqual(len(spawned), 1)
            self.assertEqual(spawned[0].returncode, -signal.SIGKILL)
        finally:
            for proc in spawned:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL); proc.wait(timeout=5)
                proc.stdout.close()

    def test_stuck_monitor_cleanup(self):
        p=MagicMock(); calls=[]
        class Monitor:
            def __init__(self,target,args,daemon): self.abort=args[2]
            def start(self): self.abort()
            def join(self,timeout): pass
            def is_alive(self): return True
        with patch.multiple(runner,gate=lambda *args:None,baseline=lambda *args:(None,{}),matrix=lambda:[{'options':{'num_thread':2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,'Thread',Monitor),patch.object(runner.socket,'socket',return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,'Popen',return_value=p),patch('builtins.open',return_value=nullcontext(MagicMock())):
            with self.assertRaisesRegex(RuntimeError,'watchdog did not stop'): runner.run()
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)

    def test_sigterm_during_teardown_still_terminates_and_reaps(self):
        for where in ('join', 'terminate'):
            with self.subTest(where=where):
                p = MagicMock(); calls = []
                previous = signal.getsignal(signal.SIGTERM)
                class Monitor:
                    def __init__(self, **kwargs): pass
                    def start(self): pass
                    def join(self, timeout):
                        if where == 'join': os.kill(os.getpid(), signal.SIGTERM)
                    def is_alive(self): return False
                def terminate(proc):
                    calls.append(proc)
                    if where == 'terminate': os.kill(os.getpid(), signal.SIGTERM)
                with patch.multiple(runner, gate=lambda *args:None, baseline=lambda *args:(None,{}),
                        matrix=lambda:[{'options':{'num_thread':2}}],
                        leader_alive=lambda proc:False, terminate_group=terminate), \
                     patch.object(runner.threading, 'Thread', Monitor), \
                     patch.object(runner.socket, 'socket', return_value=nullcontext(MagicMock())), \
                     patch.object(runner.subprocess, 'Popen', return_value=p), \
                     patch('builtins.open', return_value=nullcontext(MagicMock())):
                    with self.assertRaises(SystemExit): runner.run_with_termination_handler()
                self.assertEqual(calls, [p]); p.wait.assert_called_once_with(timeout=5)
                self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_sigint_during_teardown_still_terminates_and_restores_handlers(self):
        p=MagicMock(); calls=[]
        previous={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM)}
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): os.kill(os.getpid(),signal.SIGINT)
            def is_alive(self): return False
        with patch.multiple(runner,gate=lambda *args:None,baseline=lambda *args:(None,{}),
                matrix=lambda:[{'options':{'num_thread':2}}], leader_alive=lambda proc:False,
                terminate_group=lambda proc:calls.append(proc)), \
             patch.object(runner.threading,'Thread',Monitor), \
             patch.object(runner.socket,'socket',return_value=nullcontext(MagicMock())), \
             patch.object(runner.subprocess,'Popen',return_value=p), \
             patch('builtins.open',return_value=nullcontext(MagicMock())):
            with self.assertRaises(SystemExit) as result: runner.run_with_termination_handler()
        self.assertEqual(result.exception.code,128+signal.SIGINT)
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)
        for sig in previous: self.assertIs(signal.getsignal(sig),previous[sig])

    def test_handler_setup_failure_restores_previously_installed_handler(self):
        previous=signal.getsignal(signal.SIGTERM)
        real_signal=signal.signal
        def install(sig, handler):
            if sig == signal.SIGINT: raise ValueError('handler setup failed')
            return real_signal(sig, handler)
        with patch.object(runner.signal,'signal',side_effect=install):
            with self.assertRaisesRegex(ValueError,'handler setup failed'):
                runner.run_with_termination_handler()
        self.assertIs(signal.getsignal(signal.SIGTERM),previous)

    def test_join_error_still_terminates_and_reaps(self):
        p = MagicMock(); calls = []
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): raise RuntimeError('join failed')
        with patch.multiple(runner, gate=lambda *args:None, baseline=lambda *args:(None,{}),
                matrix=lambda:[{'options':{'num_thread':2}}],
                leader_alive=lambda proc:False, terminate_group=lambda proc:calls.append(proc)), \
             patch.object(runner.threading, 'Thread', Monitor), \
             patch.object(runner.socket, 'socket', return_value=nullcontext(MagicMock())), \
             patch.object(runner.subprocess, 'Popen', return_value=p), \
             patch('builtins.open', return_value=nullcontext(MagicMock())):
            with self.assertRaisesRegex(RuntimeError, 'join failed'): runner.run_with_termination_handler()
        self.assertEqual(calls, [p]); p.wait.assert_called_once_with(timeout=5)

    def test_termination_escalates_against_real_sigterm_ignoring_child(self):
        program = ('import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); '
                   'print("ready",flush=True); time.sleep(30)')
        p = subprocess.Popen([sys.executable, '-c', program], stdout=subprocess.PIPE,
                             text=True, start_new_session=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), 'ready')
            guard.terminate_group(p, .05)
            self.assertEqual(p.wait(timeout=5), -signal.SIGKILL)
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait(timeout=5)
            p.stdout.close()

    def test_cli_denies_live_benchmark(self):
        result = subprocess.run([sys.executable, runner.__file__],
                                capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Live benchmark disabled', result.stderr)

if __name__=='__main__': unittest.main()

