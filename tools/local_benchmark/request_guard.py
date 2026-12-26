"""Bounded direct HTTP over a verified loopback socket; offline candidate."""
import http.client, json, socket, threading, time
from connection import connect_verified

def request(pid, port, path, body, abort, timeout=120, max_bytes=1048576):
    if path not in ('/api/chat','/api/version'): raise ValueError('invalid path')
    deadline=time.monotonic()+timeout
    sock=connect_verified(pid,port,abort,min(timeout,3))
    try:
        return _request_connected(sock,port,path,body,abort,deadline,timeout,max_bytes)
    finally:
        sock.close()

def _request_connected(sock,port,path,body,abort,deadline,timeout,max_bytes):
    # Connection timeout is not the response deadline.
    sock.settimeout(max(0.001,deadline-time.monotonic()))
    done=threading.Event()
    def cancel():
        while not done.wait(.02):
            if abort.is_set() or time.monotonic()>=deadline:
                try: sock.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                return
    watcher=threading.Thread(target=cancel,daemon=True)
    conn=http.client.HTTPConnection('127.0.0.1',port,timeout=timeout)
    conn.sock=sock
    conn.auto_open=0
    watcher.start()
    try:
        if abort.is_set() or time.monotonic()>=deadline: raise RuntimeError('aborted or deadline')
        data=None if body is None else json.dumps(body).encode()
        conn.request('GET' if data is None else 'POST',path,body=data,headers={'Content-Type':'application/json','Connection':'close'})
        with conn.getresponse() as response:
            if response.status!=200: raise RuntimeError('unexpected HTTP status')
            raw=response.read(max_bytes+1)
        if abort.is_set() or time.monotonic()>=deadline: raise RuntimeError('aborted or deadline')
        if len(raw)>max_bytes: raise RuntimeError('response too large')
        return json.loads(raw)
    finally:
        done.set(); conn.close(); watcher.join(1)
