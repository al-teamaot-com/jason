import os, threading, unittest, time
from unittest.mock import MagicMock, patch
from http.server import HTTPServer, BaseHTTPRequestHandler
from request_guard import request, LocalReviewTransport
from jason_runtime.ticket_worker_readback import process_identity
import request_guard
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.received.set()
        self.send_response(302 if self.server.mode=='redirect' else 200)
        self.send_header('Location','http://127.0.0.1:1/')
        self.end_headers()
        self.wfile.write(b'{"message":{"content":"{}"}}')
    def do_GET(self):
        self.server.received.set()
        if self.server.mode=='delay': time.sleep(1.25)
        if self.server.mode=='stall': self.server.release.wait(3)
        self.send_response(302 if self.server.mode=='redirect' else 200)
        self.send_header('Location','http://127.0.0.1:1/')
        self.end_headers()
        try: self.wfile.write(b'{"ok":true}')
        except OSError: pass
    def log_message(self,*args): pass
class Tests(unittest.TestCase):
    def setUp(self):
        self.s=HTTPServer(('127.0.0.1',0),Handler); self.s.mode='ok'; self.s.received=threading.Event(); self.s.release=threading.Event(); self.t=threading.Thread(target=self.s.serve_forever); self.t.start(); self.abort=threading.Event()
    def tearDown(self):
        self.s.release.set(); self.s.shutdown(); self.t.join(); self.s.server_close()
    def call(self,timeout=2,max_bytes=100): return request(os.getpid(),self.s.server_port,'/api/version',None,self.abort,timeout,max_bytes)
    def test_success(self): self.assertEqual(self.call(),{'ok':True})
    def test_redirect(self):
        self.s.mode='redirect'
        with self.assertRaisesRegex(RuntimeError,'status'): self.call()
    def test_limit(self):
        with self.assertRaisesRegex(RuntimeError,'large'): self.call(max_bytes=2)
    def test_cancel(self):
        self.s.mode='stall'
        def trigger():
            if self.s.received.wait(2): self.abort.set()
        t=threading.Thread(target=trigger); t.start()
        try:
            with self.assertRaises((OSError,RuntimeError)): self.call()
        finally: t.join()

    def test_deadline(self):
        self.s.mode='stall'; start=time.monotonic()
        with self.assertRaises((OSError,RuntimeError)): self.call(timeout=.4)
        self.assertLess(time.monotonic()-start,1.5)
    def test_delayed_success(self):
        self.s.mode='delay'
        self.assertEqual(self.call(timeout=3),{'ok':True})

    def test_review_transport_uses_verified_loopback_and_rejects_redirect(self):
        t=LocalReviewTransport(pid=os.getpid(),port=self.s.server_port,abort=self.abort,expected_identity=process_identity())
        args=dict(method='POST',url=f'http://127.0.0.1:{self.s.server_port}/api/chat',
                  headers={'Content-Type':'application/json'},json={'model':'fixture'},timeout_seconds=2)
        self.assertEqual(t.request(**args),{'message':{'content':'{}'}})
        self.s.mode='redirect'
        with self.assertRaisesRegex(RuntimeError,'status'): t.request(**args)

    def test_review_transport_rejects_other_destinations_and_headers_before_connect(self):
        t=LocalReviewTransport(pid=os.getpid(),port=self.s.server_port,abort=self.abort,expected_identity=process_identity())
        args=dict(method='POST',url=f'http://127.0.0.1:{self.s.server_port}/api/chat',
                  headers={'Content-Type':'application/json'},json={'model':'fixture'},timeout_seconds=2)
        for changes in ({'url':'http://example.test/api/chat'}, {'url':args['url']+'?x=1'},
                        {'headers':{'Authorization':'fixture'}}, {'method':'GET'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError): t.request(**(args|changes))
        self.assertFalse(self.s.received.is_set())

    def test_review_transport_never_sends_to_unverified_listener(self):
        t=LocalReviewTransport(pid=999999999,port=self.s.server_port,abort=self.abort,
                               expected_identity={'pid':999999999,'start_ticks':1,'boot_id':'fixture'})
        with self.assertRaisesRegex(RuntimeError,'ownership not established'):
            t.request(method='POST',url=f'http://127.0.0.1:{self.s.server_port}/api/chat',
                      headers={'Content-Type':'application/json'},json={'model':'fixture'},timeout_seconds=.1)
        self.assertFalse(self.s.received.is_set())

    def test_review_transport_rejects_reused_process_generation_before_send(self):
        identity=process_identity(); identity['start_ticks']+=1
        t=LocalReviewTransport(pid=os.getpid(),port=self.s.server_port,abort=self.abort,expected_identity=identity)
        with self.assertRaisesRegex(RuntimeError,'identity changed'):
            t.request(method='POST',url=f'http://127.0.0.1:{self.s.server_port}/api/chat',
                      headers={'Content-Type':'application/json'},json={'model':'fixture'},timeout_seconds=2)
        self.assertFalse(self.s.received.is_set())
    def test_cancel_after_connect_timeout(self):
        self.s.mode='stall'
        def trigger():
            if self.s.received.wait(2):
                time.sleep(1.25); self.abort.set()
        t=threading.Thread(target=trigger); t.start(); start=time.monotonic()
        try:
            with self.assertRaises((OSError,RuntimeError)): self.call(timeout=5)
            self.assertTrue(self.abort.is_set())
            self.assertLess(time.monotonic()-start,2.5)
        finally: t.join()

class SocketCleanupTests(unittest.TestCase):
    def test_socket_closed_when_timeout_setup_fails(self):
        sock=MagicMock()
        sock.settimeout.side_effect=OSError('setup failed')
        with patch.object(request_guard, 'connect_verified', return_value=sock):
            with self.assertRaisesRegex(OSError, 'setup failed'):
                request(1, 1, '/api/version', None, threading.Event())
        sock.close.assert_called_once()

    def test_socket_closed_when_cancel_thread_start_fails(self):
        sock=MagicMock()
        with patch.object(request_guard, 'connect_verified', return_value=sock), \
             patch.object(request_guard.threading.Thread, 'start', side_effect=RuntimeError('start failed')):
            with self.assertRaisesRegex(RuntimeError, 'start failed'):
                request(1, 1, '/api/version', None, threading.Event())
        sock.close.assert_called()
