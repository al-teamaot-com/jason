"""One finite inverse Unix connection for the isolated partner credential only."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import stat
import struct
import time
from urllib.error import HTTPError

PROFILE = "root-unix-relay-v1"
ORIGIN = "http://127.0.0.1:8200"
SOCKET = Path("/var/lib/jason/partner-openbao.sock")
LOGIN = "/v1/auth/approle/login"
READ = "/v1/secret/data/connectors/microsoft-graph/preproduction/group-read"
REVOKE = "/v1/auth/token/revoke-self"
MAX_FRAME = 65536


def _need(value):
    if not value:
        raise OSError("Isolated partner credential relay denied.")


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _need(key not in result)
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def config_digest(config):
    return sha256(json.dumps(config, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def _timeout(peer, deadline):
    remaining = deadline - time.monotonic()
    _need(remaining > 0)
    peer.settimeout(min(remaining, 25.0))


def _receive(peer, deadline):
    def get(size):
        buf = bytearray()
        while len(buf) < size:
            _timeout(peer, deadline)
            part = peer.recv(size - len(buf))
            _need(part)
            buf.extend(part)
        return bytes(buf)
    length = struct.unpack("!I", get(4))[0]
    _need(0 < length <= MAX_FRAME)
    return _json(get(length))


def _send(peer, deadline, value):
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()
    _need(0 < len(raw) <= MAX_FRAME)
    _timeout(peer, deadline)
    peer.sendall(struct.pack("!I", len(raw)) + raw)


def _root_peer(peer):
    # A peer in the host PID namespace is not visible inside this container.
    return struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                             struct.calcsize("3i"))) == (0, 0, 0)


@contextmanager
def isolated_opener(config, seconds):
    """One startup listener, no arbitrary requests, never overwrite another socket."""
    _need(config.get("credential_profile") == "isolated-preproduction"
          and config.get("openbao_transport") == PROFILE and seconds > 0)
    deadline = time.monotonic() + min(seconds, 90)
    path = SOCKET
    parent = path.parent.lstat()
    _need(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.geteuid()
          and parent.st_gid == os.getegid() and stat.S_IMODE(parent.st_mode) == 0o700
          and not path.parent.is_symlink() and not os.path.lexists(path))
    owned = None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            # Linux creates pathname sockets using 0777 & ~umask. Make the
            # exact mode restrictive at bind time; never chmod a later path.
            mask = os.umask(0o177)
            try:
                listener.bind(str(path))
            finally:
                os.umask(mask)
            owned = path.lstat()
            _need(stat.S_ISSOCK(owned.st_mode) and owned.st_uid == os.geteuid()
                  and owned.st_gid == os.getegid() and stat.S_IMODE(owned.st_mode) == 0o600)
            listener.listen(1)
            listener.settimeout(max(0.01, deadline - time.monotonic()))
            peer, _ = listener.accept()
            with peer:
                _need(_root_peer(peer))
                _need(_receive(peer, deadline) == {
                    "profile": PROFILE, "config_sha256": config_digest(config)})
                step = 0
                def opener(request, *, timeout):
                    nonlocal step
                    _need(_root_peer(peer) and 0 <= step < 3 and timeout > 0)
                    path_expected = (LOGIN, READ, REVOKE)[step]
                    method = ("POST", "GET", "POST")[step]
                    _need(request.full_url == ORIGIN + path_expected
                          and request.get_method() == method)
                    headers = {key.lower(): value for key, value in request.header_items()}
                    expected = {"accept": "application/json"}
                    if step == 0:
                        expected["content-type"] = "application/json"
                        _need(type(request.data) is bytes and 0 < len(request.data) <= 8192)
                        data = _json(request.data)
                        _need(isinstance(data, dict) and set(data) == {"role_id", "secret_id"})
                    else:
                        expected["x-vault-token"] = headers.get("x-vault-token")
                        _need(isinstance(expected["x-vault-token"], str) and expected["x-vault-token"]
                              and request.data is None)
                        data = None
                    _need(headers == expected)
                    _send(peer, deadline, {"method": method, "path": path_expected,
                         "token": headers.get("x-vault-token"), "payload": data})
                    answer = _receive(peer, deadline)
                    _need(isinstance(answer, dict) and set(answer) == {"status", "data"}
                          and type(answer["status"]) is int and 100 <= answer["status"] <= 599)
                    step += 1
                    if not 200 <= answer["status"] < 300:
                        raise HTTPError(ORIGIN + path_expected, answer["status"],
                                        "Isolated OpenBao request denied", None, None)
                    content = answer["data"]
                    _need(content is None or type(content) is dict)
                    return BytesIO(b"" if content is None else json.dumps(content).encode())
                yield opener
                _need(step == 3)
    finally:
        # Never unlink an unknown replacement or pre-existing socket.
        if owned is not None:
            try:
                current = path.lstat()
                if ((current.st_dev, current.st_ino, current.st_uid, current.st_gid)
                    == (owned.st_dev, owned.st_ino, owned.st_uid, owned.st_gid)
                    and stat.S_ISSOCK(current.st_mode)):
                    path.unlink()
            except FileNotFoundError:
                pass
