import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from contextlib import nullcontext
from unittest.mock import MagicMock, patch
import listener_guard as guard
import optimization_runner_candidate as runner

class SafetyTests(unittest.TestCase):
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
        with patch.multiple(runner,gate=lambda:None,baseline=lambda:None,matrix=lambda:[{"options":{"num_thread":2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,"Thread",Monitor),patch.object(runner.socket,"socket",return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,"Popen",return_value=p),patch("builtins.open",return_value=nullcontext(MagicMock())):
            with self.assertRaisesRegex(RuntimeError,"thread startup failed"): runner.run()
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)

    def test_request_uses_proxy_free_opener(self):
        response=MagicMock(); response.read.return_value=b"{}"
        opener=MagicMock(); opener.open.return_value=nullcontext(response)
        with patch.object(runner,"LOCAL_OPENER",opener), patch.object(runner.urllib.request,"urlopen",side_effect=AssertionError("default opener used")):
            self.assertEqual(runner.request({}),{})
        opener.open.assert_called_once()

    def test_sigterm_runs_cleanup_and_restores_handler(self):
        p=MagicMock(); calls=[]; previous=signal.getsignal(signal.SIGTERM)
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): os.kill(os.getpid(),signal.SIGTERM)
        with patch.multiple(runner,gate=lambda:None,baseline=lambda:None,matrix=lambda:[{"options":{"num_thread":2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,"Thread",Monitor),patch.object(runner.socket,"socket",return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,"Popen",return_value=p),patch("builtins.open",return_value=nullcontext(MagicMock())):
            with self.assertRaises(SystemExit): runner.run_with_termination_handler()
        self.assertEqual(calls,[p]); p.wait.assert_called_once_with(timeout=5)
        self.assertIs(signal.getsignal(signal.SIGTERM),previous)

    def test_stuck_monitor_cleanup(self):
        p=MagicMock(); calls=[]
        class Monitor:
            def __init__(self,target,args,daemon): self.abort=args[2]
            def start(self): self.abort()
            def join(self,timeout): pass
            def is_alive(self): return True
        with patch.multiple(runner,gate=lambda:None,baseline=lambda:None,matrix=lambda:[{'options':{'num_thread':2}}],terminate_group=lambda proc:calls.append(proc)),patch.object(runner.threading,'Thread',Monitor),patch.object(runner.socket,'socket',return_value=nullcontext(MagicMock())),patch.object(runner.subprocess,'Popen',return_value=p),patch('builtins.open',return_value=nullcontext(MagicMock())):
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
                with patch.multiple(runner, gate=lambda:None, baseline=lambda:None,
                        matrix=lambda:[{'options':{'num_thread':2}}],
                        leader_alive=lambda proc:False, terminate_group=terminate), \
                     patch.object(runner.threading, 'Thread', Monitor), \
                     patch.object(runner.socket, 'socket', return_value=nullcontext(MagicMock())), \
                     patch.object(runner.subprocess, 'Popen', return_value=p), \
                     patch('builtins.open', return_value=nullcontext(MagicMock())):
                    with self.assertRaises(SystemExit): runner.run_with_termination_handler()
                self.assertEqual(calls, [p]); p.wait.assert_called_once_with(timeout=5)
                self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_join_error_still_terminates_and_reaps(self):
        p = MagicMock(); calls = []
        class Monitor:
            def __init__(self, **kwargs): pass
            def start(self): pass
            def join(self, timeout): raise RuntimeError('join failed')
        with patch.multiple(runner, gate=lambda:None, baseline=lambda:None,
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

