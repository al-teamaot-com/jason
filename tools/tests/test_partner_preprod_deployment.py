"""Offline plan checks and the disconnected GitHub-hosted engine rehearsal."""
import json
import os
from pathlib import Path
import select
import shutil
import socket
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone

import pytest

from tools import owner_objective_current_install as root
from tools import partner_preprod_provisioning as deploy
from tools.partner_preprod_provisioning import pilot, install


def inputs():
    source = Path(__file__).resolve().parents[2] / "deploy/graph-preprod"
    desired = b'{"allowed_system_units":["z.service"],"required_system_units":["existing.service"],"untouched":true}'
    binding = install.canonical(dict(schema_version="3.0", per_release_review_required=True,
        file_sha256=dict(desired_state=install.hash_bytes(desired), other="a"*64)))
    return dict(candidate="1"*40, reviewed="2"*40, rollback="3"*40, desired=desired, binding=binding,
                artifacts={k: (source / k).read_bytes() for k in deploy.ARTIFACTS},
                routes=[{"dst": "default"}, {"dst": "172.30.80.0/24"}], occupied=[])


def test_one_change_one_pin():
    args = inputs()
    plan = deploy.prepare_engine_deployment(**args)
    policy, binding, daemon, unit = plan.files
    before = json.loads(policy.before)
    before["allowed_system_units"].insert(0, deploy.UNIT)
    assert policy.after == (json.dumps(before, sort_keys=True, indent=2) + "\n").encode()
    assert binding.after == binding.before.replace(install.hash_bytes(policy.before).encode(),
                                                   install.hash_bytes(policy.after).encode())
    assert [f.path for f in plan.files] == [install.HOST_POLICY, install.NATIVE_POLICY,
                                           pilot.ENGINE_CONFIG, deploy.UNIT_PATH]
    assert [f.mode for f in plan.files] == [0o600, 0o600, 0o400, 0o644]
    assert daemon.before is None and unit.before is None
    payload = plan.scope()
    assert plan.digest == install.hash_bytes(install.canonical(payload))
    assert "file_sha256" not in repr(plan) and "untouched" not in str(payload)
    assert payload["bridge"][:3] == list(pilot.ENGINE_PREFIX)
    assert not any(payload[k] for k in ("launch", "credentials", "relay", "provider_access",
                                       "default_route", "host_firewall", "production_docker"))
    for key in ("candidate", "reviewed", "rollback"):
        assert deploy.prepare_engine_deployment(**{**args, key:"a"*40}).digest != plan.digest


@pytest.mark.parametrize("bad", ["native", "double", "unreviewed", "duplicate", "already", "required",
    "daemon.json", deploy.UNIT, "extra", "absent", "link", "service", "route", "probe", "pool",
    "unbound", "candidate", "rollback", "unknown"])
def test_reject(bad):
    a = inputs()
    if bad in ("native", "double", "unreviewed"):
        pin = install.hash_bytes(a["desired"]).encode()
        a["binding"] = {"native": a["binding"].replace(pin, b"b"*64),
                        "double": a["binding"].replace(b"a"*64, pin),
                        "unreviewed": a["binding"].replace(b"true", b"false")}[bad]
    elif bad in ("duplicate", "already", "required"):
        a["desired"] = a["desired"].replace(
            b"existing.service" if bad == "required" else b"z.service",
            b'z.service","z.service' if bad == "duplicate" else deploy.UNIT.encode())
    elif bad in deploy.ARTIFACTS or bad == "extra":
        a["artifacts"][bad] = b"altered"
    elif bad == "absent":
        del a["artifacts"][deploy.UNIT]
    elif bad in ("link", "service"):
        a["occupied"].append(bad)
    elif bad in ("candidate", "rollback"):
        a[bad] = a["reviewed"]
    else:
        a["routes"] = {"route": [{}], "probe": [{"dst":"172.30.81.2"}],
                       "pool":[{"dst":"172.30.82.128/25"}], "unbound":[],
                       "unknown":[{"dst":"172.30.0.0/16"}]}[bad]
    with pytest.raises((ValueError, PermissionError)):
        deploy.prepare_engine_deployment(**a)


@pytest.mark.parametrize("count", range(5))
def test_partial_restore(count):
    plan = deploy.prepare_engine_deployment(**inputs())
    actual = {f.path: f.after if n < count else f.before for n, f in enumerate(plan.files)}
    assert plan.restore(actual) == tuple((f.path, f.after, f.before, f.mode)
                                         for f in reversed(plan.files[:count]))
    actual[deploy.UNIT_PATH] = b"another unit"
    with pytest.raises(ValueError, match="CHANGED_TARGET"):
        plan.restore(actual)
    del actual[deploy.UNIT_PATH]
    with pytest.raises(ValueError, match="INCOMPLETE_READBACK"):
        plan.restore(actual)


def _run(argv, raw=None):
    return subprocess.check_output(argv, input=raw, timeout=30, cwd="/", env=pilot.ENGINE_ENV)


def _links():
    def link(args, name):
        row, = json.loads(_run([deploy.IP, *args, "-j", "-d", "link", "show", "dev", name]))
        return row

    return deploy.link_identity(link([], deploy.HOST_LINK), link(["-n", deploy.NS], deploy.PEER_LINK),
                                pilot.ENGINE_NETWORK.stat().st_ino)


def _probe():
    ns, local, peer = deploy.NS, deploy.HOST, deploy.PEER
    for family in ("-4", "-6"):
        assert json.loads(_run([deploy.IP, "-n", ns, family, "-j", "route", "show", "default"])) == []
    program = """
import socket, sys
peer, local, port = sys.argv[1:]
allowed = socket.create_server((peer, 18000))
blocked = socket.create_server((peer, 18001))
allowed.settimeout(6)
print("ready", flush=True)
with allowed.accept()[0] as client:
    assert client.getpeername()[0] == local
    client.sendall(b"G")
try:
    socket.create_connection((local, int(port)), timeout=0.7, source_address=(peer, 0))
except TimeoutError:
    pass
else:
    raise AssertionError("unexpected outbound connection")
"""
    with closing(socket.create_server((local, 0))) as sink:
        cmd = [deploy.IP, "netns", "exec", ns, sys.executable, "-I", "-B", "-c",
               program, peer, local, str(sink.getsockname()[1])]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as child:
            try:
                assert select.select([child.stdout], [], [], 4)[0]
                assert child.stdout.readline().strip() == "ready"

                def connect(port):
                    return socket.create_connection((peer, port), timeout=0.7,
                                                    source_address=(local, 0))

                with pytest.raises(TimeoutError), closing(connect(18001)):
                    pytest.fail("unexpected wrong-port ingress")
                with closing(connect(18000)) as conn:
                    assert conn.recv(1) == b"G"
                assert child.wait(timeout=4) == 0
                assert not select.select([sink], [], [], 0)[0]
            finally:
                if child.poll() is None:
                    child.kill()


@pytest.mark.skipif(os.getenv("JASON_DISPOSABLE_GRAPH_TEST") != "github-hosted",
                    reason="only the existing disposable engine workflow")
def test_graph_deployment_on_disposable_runner():
    from datetime import datetime, timedelta, timezone
    assert os.geteuid() == 0 and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    assert not any(os.path.lexists(p) for p in (install.HOST_POLICY, install.NATIVE_POLICY,
        install.CONFIG, Path("/opt/jason"), Path("/var/lib/jason"), pilot.ENGINE_HOME,
        pilot.ENGINE_NETWORK, pilot.ENGINE_SOCKET.parent, deploy.UNIT_PATH))
    assert not any((Path("/sys/class/net") / n).exists() for n in (deploy.HOST_LINK, deploy.PEER_LINK))
    _exercise_connected_rules()
    from tools.tests.graph_forwarding_amendment_fixture import exercise_forwarding
    exercise_forwarding(_run, _review, _observations)
    a = inputs()
    a["routes"] = json.loads(_run([deploy.IP, "-4", "-j", "route", "show", "table", "all"]))
    plan = deploy.prepare_engine_deployment(**a)
    scope = plan.scope()
    # Synthetic policy files only. Exercise existing write_root and its
    # before-image checks. The real Jason policy paths must remain absent.
    lab = Path("/run/jason-graph-fixture")
    lab.mkdir(mode=0o700)
    paths = {f.path: lab / f.path.name if f.before is not None else f.path for f in plan.files}
    for f in plan.files[:2]:
        root.write_root(paths[f.path], None, f.before, f.mode)
    for dirname in scope["directories"]:
        Path(dirname).mkdir(mode=0o700)
    original = {p: (p.stat().st_dev, p.stat().st_ino) for p in map(Path, scope["directories"])}
    for f in plan.files:
        root.write_root(paths[f.path], f.before, f.after, f.mode)
    for op in scope["private_link"]:
        _run(op, deploy.PROBE_RULES if "/usr/sbin/nft" in op else None)
    for op in scope["start"]:
        _run(op)
    pilot._engine_window((datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    pin = pilot.engine_fingerprint()
    assert len(pin) == 64 and pilot.engine_fingerprint() == pin
    nid = _run(scope["bridge"]).decode().strip()
    host = pilot.RootPartnerHost({})
    host._engine_pin = pin
    row = host._docker_rows("network", "inspect", pilot.NETWORK)
    assert row["Id"] == nid and deploy.verify_bridge(row)
    original_ids = (pin, deploy.verify_bridge(row), _links())
    # Verify Docker preserves both addresses for a single name. Import only
    # an empty tar and inspect a stopped, networkless fixture. No code runs.
    image = _run([*pilot.ENGINE_PREFIX, "image", "import", "-"], bytes(10240)).decode().strip()
    names = pilot.microsoft_hosts(_review(microsoft={"graph.microsoft.com":["1.1.1.1","8.8.8.8"],
        "login.microsoftonline.com":["8.8.4.4"]})["microsoft_ipv4"])
    flags = [v for name in names for v in ("--add-host", name)]
    try:
        cid = _run([*pilot.ENGINE_PREFIX, "create", "--network", "none", "--pull", "never",
                    *flags, image, "/never-run"]).decode().strip()
        try:
            actual, = json.loads(_run([*pilot.ENGINE_PREFIX, "container", "inspect", cid]))
            assert actual["Id"] == cid and not actual["State"]["Running"]
            assert sorted(actual["HostConfig"]["ExtraHosts"]) == sorted(names)
        finally:
            _run([*pilot.ENGINE_PREFIX, "container", "rm", cid])
    finally:
        _run([*pilot.ENGINE_PREFIX, "image", "rm", image])
    from tools.tests.graph_relay_peer_fixture import exercise_peer_relay
    exercise_peer_relay(_run, pin)
    _probe()  # Verify denial with Docker's final namespace rules installed.
    host._engine_pin = "0" * 64
    with pytest.raises(PermissionError, match="REVIEWED_ENGINE_REQUIRED"):
        host._docker_rows("network", "inspect", pilot.NETWORK)
    host._engine_pin = pin
    live = dict(engine_pin=pilot.engine_fingerprint(), link_pin=_links(),
                bridge=host._docker_rows("network", "inspect", pilot.NETWORK),
                containers=_run([*pilot.ENGINE_PREFIX, "ps", "-aq"]).splitlines())
    with pytest.raises(ValueError, match="ENGINE_REPLACED"):
        deploy.teardown(original=original_ids, **{**live, "link_pin": "f"*64})
    with pytest.raises(ValueError, match="ENGINE_IN_USE"):
        deploy.teardown(original=original_ids, **{**live, "containers": ["busy"]})
    for op in deploy.teardown(original=original_ids, **live):
        _run(op)
    assert not pilot.ENGINE_SOCKET.exists()
    assert not pilot.ENGINE_NETWORK.exists()
    assert not (Path("/sys/class/net") / deploy.HOST_LINK).exists()
    actual = {f.path: root.read(paths[f.path], 0, f.mode) for f in plan.files}
    for path, expected, prior, mode in plan.restore(actual):
        root.write_root(paths[path], expected, prior, mode)
        if path == deploy.UNIT_PATH:
            _run([deploy.SYSTEM, "daemon-reload"])
            assert _run([deploy.SYSTEM, "show", deploy.UNIT, "-p", "LoadState", "--value"]).strip() == b"not-found"
        if path == pilot.ENGINE_CONFIG:
            # Only this empty-at-start disposable fixture may discard its
            # generated storage. Never recurse through an active mount.
            root.root_dir(pilot.ENGINE_HOME / "data")
            for p, key in original.items():
                assert (p.stat().st_dev, p.stat().st_ino) == key
            assert not any(Path(s.split()[4]).is_relative_to(pilot.ENGINE_HOME)
                           for s in Path("/proc/self/mountinfo").read_text().splitlines())
            assert shutil.rmtree.avoids_symlink_attacks
            shutil.rmtree(pilot.ENGINE_HOME / "data")
            pilot.ENGINE_HOME.rmdir()
            assert not os.path.lexists(pilot.ENGINE_HOME)
    for f in plan.files[:2]:
        assert root.read(paths[f.path], 0, f.mode) == f.before
    assert not deploy.UNIT_PATH.exists() and not pilot.ENGINE_CONFIG.exists()


def _observations():
    # Only assigned to a disconnected simulated provider inside the runner.
    return dict(generation="sha1:"+"B"*40, valid_from=datetime(2026,1,1,tzinfo=timezone.utc),
                window_start=datetime(2026,1,2,tzinfo=timezone.utc),
                valid_until=datetime(2026,1,3,tzinfo=timezone.utc),
                relay="10.11.12.13", gateway="10.11.12.14", overlay="zt00000001",
                relay_dev="zt00000002", prior_acl="absent",
                uplink="enp1s1", bao="172.22.0.2", bao_bridge="br-000000000000",
                resolvers=["9.9.9.9"], microsoft={"login.microsoftonline.com": ["1.1.1.1"],
                "graph.microsoft.com": ["8.8.8.8"]}, certificate="B"*40, image="sha256:"+"a"*64)


def _review(**updates):
    return deploy.connected_review(deploy.prepare_engine_deployment(**inputs()),
                                   **{**_observations(), **updates})


def test_connected_scope():
    result = _review()
    assert all(not result[k] for k in ("grant", "admin_login", "production_docker", "launch"))
    assert result["relay_route"][-4:] == ["dev", "zt00000002", "src", "10.11.12.13"]
    existing = _review(prior_acl=install.hash_bytes(result["acl"].encode()))
    assert existing["on_failed_create"][-1] == "verify-unchanged-acl"
    assert result["on_failed_create"][-1] == "compare-acl-and-remove-only-if-new"
    assert len(result["routes"]) == 5 and all(row[5].endswith("/32") for row in result["routes"])
    assert "default" not in str(result["routes"]) and "flush" not in str(result)
    assert result["upstream"] == "http://172.30.81.2:18000"
    assert result["openbao_url"] == "http://172.22.0.2:8200"
    assert result["readonly_files"] == {"role-id":"role_id", "secret-id":"secret_id"}
    assert result["token_uses"] == 2 and result["token_seconds"] == 300
    assert result["acl"].count("path ") == 2 and "/preproduction/group-read" in result["acl"]
    assert str(result).find("/production/") == -1
    assert install.canonical(result) != install.canonical(_review(relay="10.11.12.12"))


@pytest.mark.parametrize("bad", [
    dict(window_start=datetime(2026,1,2)), dict(generation="wrong"),
    dict(valid_until=datetime(2026,1,2,0,0,45,tzinfo=timezone.utc)),
    dict(valid_from=datetime(2026,1,2,0,1,tzinfo=timezone.utc)),
    dict(relay_dev="eth0"), dict(relay="10.11.12.255"), dict(gateway="10.11.12.0"),
    dict(prior_acl="f"*64), dict(overlay='zt12345678" drop'), dict(uplink="docker0"), dict(bao_bridge="lo"),
    dict(bao="127.0.0.1"), dict(bao=deploy.HOST), dict(bao="172.30.82.2"),
    dict(relay="10.11.12.14"), dict(gateway="10.2.0.1"), dict(relay="10.11.12.0/24"),
    dict(resolvers=[]), dict(resolvers=["169.254.169.254"]), dict(resolvers=["1.1.1.1"]),
    dict(microsoft={"graph.microsoft.com": ["8.8.8.8"]}),
    dict(microsoft={**_observations()["microsoft"], "graph.microsoft.com": ["127.0.0.1"]}),
    dict(microsoft={**_observations()["microsoft"], "other.example": ["2.2.2.2"]}),
    dict(certificate="0"*40), dict(image="latest")])
def test_reject_unbounded_connectivity(bad):
    with pytest.raises(ValueError):
        _review(**bad)


def _exercise_connected_rules():
    assert os.geteuid() == 0 and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.environ.get("JASON_DISPOSABLE_GRAPH_TEST") == "github-hosted"
    # Everything including the simulated host and the synthetic address space
    # lives inside fresh namespaces. None has a default route or real uplink.
    obs, plan = _observations(), _review()
    h, p, r, b, w = "jgtest-h", "jgtest-p", "jgtest-r", "jgtest-b", "jgtest-w"
    ip = deploy.IP
    def ns(name, *args, raw=None):
        return _run([ip, "netns", "exec", name, *args], raw)
    def net(name, *args):
        return _run([ip, "-n", name, *args])
    def wire(other, dev, far, local, remote, size):
        net(h, "link", "add", dev, "type", "veth", "peer", "name", far, "netns", other)
        for name, link, address in ((h, dev, local), (other, far, remote)):
            net(name, "address", "add", address + size, "dev", link)
            net(name, "link", "set", link, "up")
    created = []
    try:
        for name in (h, p, r, b, w):
            _run([ip, "netns", "add", name])
            created.append(name)
            net(name, "link", "set", "lo", "up")
        wire(p, deploy.HOST_LINK, deploy.PEER_LINK, deploy.HOST, deploy.PEER, "/30")
        wire(r, obs["overlay"], obs["relay_dev"], obs["gateway"], obs["relay"], "/24")
        wire(b, obs["bao_bridge"], "bao0", "172.22.0.1", obs["bao"], "/24")
        wire(w, obs["uplink"], "wan0", "192.0.2.1", "192.0.2.2", "/30")
        net(r, "address", "add", "10.11.12.12/32", "dev", obs["relay_dev"])
        for dest in ("1.1.1.1", "8.8.8.8", "9.9.9.9"):
            net(w, "address", "add", dest+"/32", "dev", "lo")
            net(h, "route", "add", dest+"/32", "via", "192.0.2.2")
        net(b, "route", "add", deploy.PEER+"/32", "via", "172.22.0.1")
        ns(h, "/usr/sbin/sysctl", "-w", "net.ipv4.ip_forward=1")
        def nft(name, data):
            ns(name, "/usr/sbin/nft", "-f", "-", raw=data)
        nft(p, deploy.PROBE_RULES)
        nft(h, plan["host_nft"].encode())
        nft(p, plan["namespace_nft"].encode())
        for op in plan["routes"]:
            net(p, *op[3:])
        net(r, *plan["relay_route"][1:])
        assert f'src {obs["relay"]}' in net(r, "route", "get", deploy.PEER).decode()
        for name in created:
            assert not net(name, "route", "show", "default").strip()
        def probe(server, client, dest, port, allowed, source="0.0.0.0", udp=False):
            # Denials use a listening target, never an unused port.
            kind = "SOCK_DGRAM" if udp else "SOCK_STREAM"
            setup = f"import socket; s=socket.socket(socket.AF_INET,socket.{kind}); s.settimeout(3);s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
            listen = setup + f"s.bind(('{dest}',{port}));" + ("" if udp else "s.listen();") + (
                "print('ready',flush=True); " + ("data,addr=s.recvfrom(4);s.sendto(data,addr)" if udp
                else "q,a=s.accept();q.sendall(b'yes');q.close()"))
            with subprocess.Popen([ip, "netns", "exec", server, sys.executable, "-I", "-c", listen],
                                  cwd="/", env=pilot.ENGINE_ENV, stdout=subprocess.PIPE) as child:
                try:
                    assert select.select([child.stdout], [], [], 5)[0]
                    assert child.stdout.readline().strip() == b"ready"
                    test = setup + f"s.bind(('{source}',0));s.settimeout(.7)\ntry:\n s.connect(('{dest}',{port}))\n"
                    test += (" s.send(b'yes')\n" if udp else "")
                    test += " assert s.recv(4)==b'yes'\n print('ok')\nexcept TimeoutError: print('denied')"
                    assert ns(client, sys.executable, "-I", "-c", test).strip() == (
                        b"ok" if allowed else b"denied")
                finally:
                    if child.poll() is None:
                        child.kill()
        probe(p, r, deploy.PEER, 18000, False, "10.11.12.12")
        probe(p, r, deploy.PEER, 18001, False)
        probe(p, r, deploy.PEER, 18000, True)
        probe(b, p, obs["bao"], 8200, True)
        probe(b, p, obs["bao"], 8201, False)
        probe(w, p, "1.1.1.1", 443, True)
        probe(w, p, "8.8.8.8", 443, True)
        probe(w, p, "9.9.9.9", 53, True)
        probe(w, p, "9.9.9.9", 53, True, udp=True)
        probe(w, p, "8.8.8.8", 80, False)
        probe(h, p, deploy.HOST, 8200, False)
        remove = b"delete table inet jason_graph_connected\n"
        nft(p, remove + deploy.PROBE_RULES)
        nft(h, remove)
        assert b"jason_graph_connected" not in ns(h, "/usr/sbin/nft", "list", "tables")
        assert b"jason_graph_probe" in ns(p, "/usr/sbin/nft", "list", "tables")
    finally:
        for name in reversed(created):
            _run([ip, "netns", "delete", name])


def test_connected_relay_profile_does_not_open_bao_forward_or_route():
    result = _review(openbao_transport=pilot.BAO_RELAY_PROFILE)
    assert result["openbao_url"] == pilot.BAO_RELAY_ORIGIN
    assert result["openbao_transport"] == pilot.BAO_RELAY_PROFILE
    assert "8200" not in result["host_nft"] and "8200" not in result["namespace_nft"]
    assert not any("172.22.0.2/32" in route for route in result["routes"])
    assert len(result["routes"]) == 4
    assert "tcp dport 443" in result["host_nft"] and "tcp dport 18000" in result["host_nft"]
    assert "tcp dport 8200" in _review()["host_nft"]


def _synthetic_forwarding_review():
    before = {"docker_user": b"-N DOCKER-USER\n",
        "filter": b"*filter\n:INPUT ACCEPT [0:0]\n:FORWARD DROP [0:0]\n:OUTPUT ACCEPT [0:0]\n"
                  b":DOCKER-USER - [0:0]\n:DOCKER-FORWARD - [0:0]\n-A FORWARD -j DOCKER-USER\n"
                  b"-A FORWARD -j DOCKER-FORWARD\nCOMMIT\n",
        "raw": b"*raw\n:PREROUTING ACCEPT [0:0]\n-A PREROUTING -d 172.22.0.2/32 ! -i br-000000000000 -j DROP\nCOMMIT\n",
        "host_nft": b'{"nftables":[{"counter":{"packets":12,"bytes":20}},{"rule":{"expr":[{"accept":null}]}}]}',
        "pilot_nft": b'{"nftables":[]}'}
    return {"before": before, "reviewed_sha256": {k:install.hash_bytes(v) for k,v in deploy.forwarding_baseline(before).items()},
            "transaction_nonce": "a"*16}


def test_pure_forwarding_amendment_binds_full_empty_baseline_and_exact_pairs():
    review=_synthetic_forwarding_review()
    pins={"login.microsoftonline.com":["1.0.0.1","1.1.1.1"],"graph.microsoft.com":["8.8.4.4","8.8.8.8"]}
    result=_review(openbao_transport=pilot.BAO_RELAY_PROFILE,forwarding_review=review,
        microsoft=pins,resolvers=["4.2.2.2","9.9.9.9","149.112.112.112"])
    amendment=result["forwarding_amendment"];rules=amendment["rules"]
    assert len(rules)==22 and amendment["reverse"]==list(reversed(rules))
    assert amendment["protected_before_sha256"]==review["reviewed_sha256"]
    assert amendment["chain"]=="DOCKER-USER" and amendment["execute"] is False
    assert amendment["requires_authenticated_owner"] and amendment["requires_separate_administrator_prep"]
    assert "8200" not in str(rules) and "172.22.0.2" not in str(rules)
    for original,reply in zip(rules[::2],rules[1::2]):
        assert original[1]==reply[3] and original[3]==reply[1] and original[5]==reply[7] and original[7]==reply[5]
        assert original[original.index("--dport")+1]==reply[reply.index("--sport")+1]
        assert original[original.index("--ctdir")+1]=="ORIGINAL" and reply[reply.index("--ctdir")+1]=="REPLY"
        assert original[original.index("--ctstate")+1]=="NEW,ESTABLISHED" and reply[reply.index("--ctstate")+1]=="ESTABLISHED"
    assert "forwarding_amendment" not in _review()
    with pytest.raises(ValueError,match="FORWARD_AMENDMENT_RELAY_ONLY"):
        _review(forwarding_review=review)


@pytest.mark.parametrize("damage", ["missing_raw","tampered_nft","existing_user","return_user","earlier_drop","wrong_order","nonce"])
def test_forwarding_amendment_rejects_unverified_or_nonempty_baseline(damage):
    review=_synthetic_forwarding_review();before=review["before"]
    if damage=="missing_raw":before.pop("raw")
    elif damage=="tampered_nft":before["host_nft"]=before["host_nft"].replace(b"accept",b"drop")
    elif damage in ("existing_user","return_user"):
        before["docker_user"]+=b"-A DOCKER-USER -j RETURN\n"
        if damage=="existing_user":
            before["filter"]=before["filter"].replace(b"COMMIT\n",b"-A DOCKER-USER -j RETURN\nCOMMIT\n")
    elif damage=="earlier_drop":
        before["filter"]=before["filter"].replace(b"-A FORWARD -j DOCKER-USER\n",
            b"-A FORWARD -j DROP\n-A FORWARD -j DOCKER-USER\n")
    elif damage=="wrong_order":
        before["filter"]=before["filter"].replace(b"-A FORWARD -j DOCKER-USER\n-A FORWARD -j DOCKER-FORWARD\n",
            b"-A FORWARD -j DOCKER-FORWARD\n-A FORWARD -j DOCKER-USER\n")
    else:review["transaction_nonce"]="foreign"
    if damage not in ("missing_raw","tampered_nft"):
        review["reviewed_sha256"]={k:install.hash_bytes(v) for k,v in deploy.forwarding_baseline(before).items()}
    with pytest.raises(ValueError):
        _review(openbao_transport=pilot.BAO_RELAY_PROFILE,forwarding_review=review)


def test_forwarding_baseline_normalizes_only_volatile_counts_and_timestamps():
    review=_synthetic_forwarding_review()
    before=review["before"]; original=deploy.forwarding_baseline(before)
    before["filter"]=b"# Generated by iptables-save v1.8 on Thu Dec 31 12:00:00 2026\n"+before["filter"].replace(
        b":FORWARD DROP [0:0]",b":FORWARD DROP [19:700]")+b"# Completed on Thu Dec 31 12:00:00 2026\n"
    before["host_nft"]=before["host_nft"].replace(b'"packets":12,"bytes":20',b'"packets":900,"bytes":1200')
    assert deploy.forwarding_baseline(before)==original
    assert _review(openbao_transport=pilot.BAO_RELAY_PROFILE,forwarding_review=review)["forwarding_amendment"]["baseline_format"] == "canonical-xtables-nft-json-v1"
    before["host_nft"]=before["host_nft"].replace(b"accept",b"drop")
    assert deploy.forwarding_baseline(before)!=original
    with pytest.raises(ValueError,match="EXACT_FULL_PROTECTED_BASELINE"):
        _review(openbao_transport=pilot.BAO_RELAY_PROFILE,forwarding_review=review)
