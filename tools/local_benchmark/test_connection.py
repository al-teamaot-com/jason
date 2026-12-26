import socket, threading, os, unittest
from connection import connect_verified
class Tests(unittest.TestCase):
    def test_peer(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0)); listener.listen()
            accepted=[]
            t=threading.Thread(target=lambda: accepted.append(listener.accept()[0])); t.start()
            try:
                with connect_verified(os.getpid(),listener.getsockname()[1],threading.Event()) as s:
                    self.assertEqual(s.getpeername()[1],listener.getsockname()[1])
            finally:
                t.join(3)
                for s in accepted: s.close()
    def test_wrong_owner(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0)); listener.listen()
            with self.assertRaisesRegex(RuntimeError,'ownership'): connect_verified(999999999,listener.getsockname()[1],threading.Event(),.2)
    def test_cancel(self):
        e=threading.Event(); e.set()
        with self.assertRaisesRegex(RuntimeError,'aborted'): connect_verified(os.getpid(),1,e)
