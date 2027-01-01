"""Synthetic native launch transaction tests; no Docker, Root or providers."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import pytest

from tools import partner_preprod_native_launch as launch
from tools.partner_preprod_provisioning import prepare_scope, NETWORK
from test_partner_preprod_provisioning import scope


@pytest.fixture
def plan(scope, monkeypatch):
    monkeypatch.setattr(launch.owner, "owner_from", lambda _: object())
    config = dict(image="sha256:" + "a"*64, bind_ipv4="10.12.0.7", port=18080,
                  openbao_url="https://isolated-bao.example.test:8200",
                  oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64,
                  microsoft_ipv4={"graph.microsoft.com":["1.1.1.1","8.8.8.8"],
                                  "login.microsoftonline.com":["9.9.9.9"]},
                  engine_sha256="e"*64)
    result = launch.build_plan(source_sha="d"*40, reviewed_sha="d"*40,
        rollback_sha="e"*40, owner_policy=b"synthetic-owner",
        native_config=launch.canonical(dict(policy_digest="f"*64, maintenance_contract_version="2.0.0")),
        scope=prepare_scope(**scope), launch=config, reviewed_launch=deepcopy(config),
        now=scope["now"])
    return result, scope["now"]


def test_runtime_scope_requires_only_effective_projection_filenames(scope):
    root = scope["graph_credentials"]
    # Lifecycle artifacts are valid for provisioning, not the mounted runtime.
    with pytest.raises(ValueError, match="ISOLATED_CREDENTIAL_METADATA_NOT_READY"):
        prepare_scope(**scope, lifecycle_artifacts=False)
    for old, new in (("role-id", "role_id"), ("secret-id", "secret_id")):
        (root / old).rename(root / new)
    assert prepare_scope(**scope, lifecycle_artifacts=False)["requires_independent_root_admission"]
    with pytest.raises(ValueError, match="ISOLATED_CREDENTIAL_METADATA_NOT_READY"):
        prepare_scope(**scope)
    (root / "secret_id").chmod(0o644)
    with pytest.raises(ValueError, match="ISOLATED_CREDENTIAL_METADATA_NOT_READY"):
        prepare_scope(**scope, lifecycle_artifacts=False)


REFERENCE = dict(approval_id="planapproval-"+"a"*32, plan_fingerprint="b"*64,
                 step_index=0, claim_id="c"*64, owner_evidence_sha256="d"*64)


def test_fixed_argv_exact_private_finite_launch(plan):
    p, now = plan
    argv = launch.fixed_launch_argv(p, REFERENCE, now)
    assert argv[:4] == ("/usr/bin/docker", "--host", "unix:///run/jason-graph-engine/docker.sock", "run")
    assert [argv[i+1] for i, item in enumerate(argv) if item == "--add-host"] == [
        "graph.microsoft.com:1.1.1.1", "graph.microsoft.com:8.8.8.8", "login.microsoftonline.com:9.9.9.9"]
    assert "--rm" in argv and "--init" in argv and "--read-only" in argv
    assert "--detach" not in argv and "--privileged" not in argv
    assert "10.12.0.7:18080:8000" in argv
    assert argv[-1] == "jason-mcp" and "/usr/bin/timeout" in argv
    assert int(argv[-2].removesuffix("s")) <= 3600
    assert not any("/opt/jason/bootstrap" in arg for arg in argv)
    assert not any("autotask" in arg.lower() for arg in argv)
    assert not any(arg.startswith("type=bind,src=/run/docker.sock") for arg in argv)
    assert "com.teamaot.jason.isolated-claim=" + REFERENCE["claim_id"] in argv


@pytest.mark.parametrize("mutator", [
    lambda m: m["mounts"].append(dict(source="/", target="/host", read_only=False)),
    lambda m: m["mounts"].append(dict(source="/opt/jason/bootstrap/secrets/openbao/autotask-read-approle", target="/run/jason-preprod-secrets/openbao/autotask-read-only", read_only=True)),
    lambda m: m["environment"].update(DOCKER_HOST="tcp://production.invalid:2375"),
    lambda m: m.update(host_bind="0.0.0.0"),
    lambda m: m.update(image="latest"),
    lambda m: m.update(container="jason-runtime"),
    lambda m: m.update(network="host"),
    lambda m: m["microsoft_ipv4"].update({"other.example":["1.1.1.1"]}),
    lambda m: m["microsoft_ipv4"].update({"graph.microsoft.com":["169.254.169.254"]}),
    lambda m: m["microsoft_ipv4"].update({"graph.microsoft.com":["8.8.8.8","8.8.8.8"]}),
    lambda m: m["microsoft_ipv4"].update({"graph.microsoft.com":["host-gateway"]}),
])
def test_argv_rejects_nonisolated_manifest(plan, mutator):
    p, now = plan
    changed = p.manifest
    mutator(changed)
    with pytest.raises((ValueError, PermissionError)):
        launch.fixed_launch_argv(replace(p, manifest_bytes=launch.canonical(changed)),
                                 REFERENCE, now)


def test_expired_window_denied(plan):
    p, now = plan
    with pytest.raises(PermissionError, match="FINITE_WINDOW"):
        launch.fixed_launch_argv(p, REFERENCE, now + timedelta(hours=2))


class Host:
    def __init__(self, preflight=True, fail=False):
        self.events = []
        self.preflight, self.fail = preflight, fail
    @contextmanager
    def lock(self):
        self.events.append("lock")
        yield
    def verify_exact_before(self, plan, reference):
        self.events.append("preflight")
        return self.preflight
    def retain_intent(self, plan, reference):
        self.events.append("intent")
    def run_lease(self, plan, reference, process, now):
        return dict(process.run(now), route_verified=True, observed_id="1"*64)
    def retain_terminal(self, plan, reference, result):
        self.events.append("terminal")
    def native_launch_readback(self, plan, reference):
        self.events.append("readback")
        return {"status": "launch_verified"}


class Decision(launch.SignedPartnerLaunchDecision):
    """Synthetic test double; no real Root store or signature."""
    def __init__(self, outcome=None):
        self.outcome = outcome
    def retained(self, plan):
        return REFERENCE, self.outcome
    def authorize(self, plan, *, boundary_pins, native_preflight):
        if not native_preflight(REFERENCE):
            raise PermissionError("synthetic denied")
        return REFERENCE
    def complete(self, plan, *, native_readback):
        return native_readback(REFERENCE)


@pytest.mark.parametrize("mode", ["ok", "denied", "failure", "already_verified", "already_rolled_back", "not_admitted"])
def test_native_transaction_never_bypasses_claim_and_cleanup(plan, monkeypatch, mode):
    p, now = plan
    def admission(_):
        if mode == "not_admitted":
            raise PermissionError("not admitted")
    monkeypatch.setattr(launch, "admission", admission)
    host = Host(preflight=mode != "denied", fail=mode == "failure")
    class Process:
        def __init__(self, plan, reference):
            assert reference == REFERENCE
        def run(self, now):
            host.events.append("launch")
            if host.fail:
                raise RuntimeError("synthetic runtime failure")
            return {"host_expiry": False, "process_exit_code": 124}
        def cleanup(self):
            host.events.append("cleanup")
            return True
    monkeypatch.setattr(launch, "ExactDockerLease", Process)
    decision = Decision(outcome={"status": "prior_verified"} if mode == "already_verified" else
        {"status":"verified_rolled_back"} if mode == "already_rolled_back" else None)
    if mode in {"denied", "failure", "not_admitted"}:
        with pytest.raises((RuntimeError, PermissionError)):
            launch.execute_finite_launch(p, pins={}, decision=decision, host=host, clock=lambda: now)
        if mode == "failure":
            assert host.events == ["lock", "preflight", "intent", "launch", "cleanup", "terminal"]
        else:
            assert "launch" not in host.events
    else:
        result = launch.execute_finite_launch(p, pins={}, decision=decision, host=host,
                                              clock=lambda: now)
        if mode == "ok":
            assert result == {"status": "launch_verified"}
            assert host.events == ["lock", "preflight", "intent", "launch", "cleanup", "terminal", "readback"]
        else:
            assert result == {"status": "prior_verified" if mode == "already_verified" else "verified_rolled_back"}
            assert host.events == ["lock"]


@pytest.mark.parametrize("mapping",["exact","unpublished_8080","published_8080","hostconfig_8080","empty_8080","unknown_null","undeclared_null","wrong_exposure","missing_live_port","unknown_protocol","wrong_host","wrong_port","wrong_live_port","wrong_pin"])
def test_concrete_docker_lease_fixed_runner_and_id_cleanup(plan, mapping, monkeypatch):
    monkeypatch.setattr(launch, "engine_fingerprint", lambda: "e"*64)
    from types import SimpleNamespace
    p, now = plan
    identity = "1"*64
    events = []
    present = False
    def run(argv, **kwargs):
        nonlocal present
        assert argv[:3] == ("/usr/bin/docker", "--host", "unix:///run/jason-graph-engine/docker.sock")
        events.append(argv)
        assert kwargs["shell"] is False and kwargs["cwd"] == "/"
        assert set(kwargs["env"]) == {"PATH", "LANG", "HOME"}
        if argv[3:5] == ("container", "ls"):
            return SimpleNamespace(returncode=0, stdout=(identity+"\n").encode() if present else b"")
        if argv[3] == "run":
            present = True
            return SimpleNamespace(returncode=124, stdout=b"")
        if argv[3:5] == ("container", "inspect"):
            assert argv[-1] == identity
            m = p.manifest
            row = dict(Id=identity, Name="/"+m["container"], Image=m["image"],
                Config={"Labels": {"com.teamaot.jason.isolated-claim": REFERENCE["claim_id"],
                                   "com.teamaot.jason.isolated-scope": p.digest}},
                HostConfig=dict(NetworkMode=m["network"], Privileged=False, ReadonlyRootfs=True,
                    PortBindings={str(m["container_port"])+"/tcp":[
                        {"HostIp":m["host_bind"],"HostPort":str(m["host_port"])}]}),
                Mounts=[dict(Type="bind", Source=x["source"], Destination=x["target"],
                             RW=not x["read_only"]) for x in m["mounts"]])
            from copy import deepcopy
            row["HostConfig"]["ExtraHosts"] = launch.microsoft_hosts(m["microsoft_ipv4"])
            if mapping == "wrong_pin":
                row["HostConfig"]["ExtraHosts"].pop()
            published = row["HostConfig"]["PortBindings"]
            row["State"] = {"Running":True}
            row["NetworkSettings"] = {"Ports":deepcopy(published), "Networks":{launch.NETWORK:{}}}
            if mapping in ("unpublished_8080", "published_8080", "hostconfig_8080", "empty_8080", "unknown_null", "undeclared_null", "wrong_exposure", "missing_live_port", "unknown_protocol"):
                if mapping != "undeclared_null":
                    row["Config"]["ExposedPorts"] = {"8000/tcp": {}, "8080/tcp": {}}
                if mapping == "wrong_exposure":
                    row["Config"]["ExposedPorts"]["9000/tcp"] = {}
                row["NetworkSettings"]["Ports"]["8080/tcp"] = None
                if mapping == "published_8080":
                    row["NetworkSettings"]["Ports"]["8080/tcp"] = [{"HostIp": m["host_bind"], "HostPort": "18081"}]
                if mapping == "hostconfig_8080":
                    published["8080/tcp"] = [{"HostIp": m["host_bind"], "HostPort": "18081"}]
                if mapping == "empty_8080":
                    row["NetworkSettings"]["Ports"]["8080/tcp"] = []
                if mapping == "unknown_null":
                    row["NetworkSettings"]["Ports"]["9000/tcp"] = None
                if mapping == "missing_live_port":
                    row["NetworkSettings"]["Ports"].pop("8000/tcp")
                if mapping == "unknown_protocol":
                    row["NetworkSettings"]["Ports"]["8080/udp"] = None
            if mapping == "wrong_host":
                published[str(m["container_port"])+"/tcp"][0]["HostIp"]="0.0.0.0"
            elif mapping == "wrong_port":
                published[str(m["container_port"])+"/tcp"][0]["HostPort"]="1"
            elif mapping == "wrong_live_port":
                row["NetworkSettings"]["Ports"][str(m["container_port"])+"/tcp"][0]["HostPort"]="1"
            return SimpleNamespace(returncode=0, stdout=launch.canonical([row]))
        if argv[3:6] == ("container", "rm", "--force"):
            assert argv[-1] == identity
            present = False
            return SimpleNamespace(returncode=0, stdout=b"")
        pytest.fail("Unexpected command")
    port = launch.ExactDockerLease(p, REFERENCE, runner=run)
    assert port.run(now)["process_exit_code"] == 124
    if mapping in ("exact", "unpublished_8080"):
        assert port._owned_id(identity,verify_binding=True)==identity
    else:
        code = "EXACT_MICROSOFT_HOST_READBACK" if mapping == "wrong_pin" else "EXACT_CONTAINER_PUBLISHED_BINDING"
        with pytest.raises(PermissionError,match=code):
            port._owned_id(identity,verify_binding=True)
        assert not any(a[3:6] == ("container", "rm", "--force") for a in events)
    # Cleanup must still remove a separately verified claim-owned container,
    # including a bad port mapping that prevents launch acceptance.
    assert port.cleanup() is True
    assert any(a[3:6] == ("container", "rm", "--force") for a in events)


def test_concrete_lease_refuses_foreign_container(plan, monkeypatch):
    monkeypatch.setattr(launch, "engine_fingerprint", lambda: "e"*64)
    from types import SimpleNamespace
    p, now = plan
    identity = "2"*64
    def run(argv, **kwargs):
        if argv[3:5] == ("container", "ls"):
            return SimpleNamespace(returncode=0, stdout=(identity+"\n").encode())
        if argv[3:5] == ("container", "inspect"):
            return SimpleNamespace(returncode=0, stdout=b'[{}]')
        pytest.fail("Unexpected mutation")
    port = launch.ExactDockerLease(p, REFERENCE, runner=run)
    with pytest.raises(PermissionError, match="CONTAINER_ALREADY_PRESENT"):
        port.run(now)
    with pytest.raises(PermissionError, match="FOREIGN_CONTAINER_NOT_TOUCHED"):
        port.cleanup()


def test_single_source_pilot_fits_existing_independent_anchor_bounds():
    """Source closure fit is not dispatcher installation or live admission."""
    from pathlib import Path
    from tools import partner_preprod_provisioning as renderer
    from tools import autotask_preprod_credential_gate as gate
    from tools.owner_objective_current_scope import anchor_source_declarations, ANCHOR_FILES

    assert renderer.prepare_scope is launch.prepare_scope
    assert renderer.prepare_runtime_launch is launch.prepare_runtime_launch
    assert gate.check is launch.check
    source = (Path(__file__).resolve().parents[1] / "owner_objective_maintenance_anchor.py").read_text()
    row = dict(action_id=launch.ACTION, scope_schema_id=launch.SCHEMA,
               title="Launch exact isolated partner pilot")
    actions, files = anchor_source_declarations(source.encode(), ANCHOR_FILES)
    assert row in actions
    assert "tools/partner_preprod_native_launch.py" in files
    assert "tools/partner_preprod_provisioning.py" not in files
    assert "tools/autotask_preprod_credential_gate.py" not in files


@pytest.mark.parametrize("mode", ["missing", "changed", "changed_after", "other_endpoint"])
def test_replacement_denies_run_and_recovery(monkeypatch, plan, mode):
    """Crash cleanup can run without inspect(). Never switch or guess its engine."""
    p, now = plan
    calls = []
    if mode == "missing":
        m = p.manifest
        del m["engine_sha256"]
        p = replace(p, manifest_bytes=launch.canonical(m))
    values = iter(["e"*64, "d"*64] if mode == "changed_after" else ["d"*64]*5)
    monkeypatch.setattr(launch, "engine_fingerprint", lambda: next(values))
    port = launch.ExactDockerLease(p, REFERENCE, runner=lambda a, **kw: calls.append(a))
    with pytest.raises(PermissionError, match="REVIEWED_ENGINE"):
        if mode == "other_endpoint":
            port._call(("/usr/bin/docker", "--host", "unix:///run/docker.sock", "info"), 1)
        else:
            port.cleanup()
    if mode == "changed_after":
        assert len(calls) == 1 and calls[0][3:5] == ("container", "ls")
    else:
        assert not calls
        with pytest.raises(PermissionError, match="REVIEWED_ENGINE"):
            port.run(now)
        assert not calls


def test_private_engine_config_and_unit():
    from pathlib import Path
    import json
    root = Path(__file__).resolve().parents[2] / "deploy/graph-preprod"
    config = (root / "daemon.json").read_bytes()
    assert launch.digest(config) == launch.ENGINE_CONFIG_SHA256
    row = json.loads(config)
    assert row["hosts"] == [launch.ENGINE_PREFIX[2]] and row["group"] == "root"
    assert row["data-root"] == str(launch.ENGINE_HOME / "data")
    assert row["bridge"] == "none" and "containerd" not in row
    for key in ("exec-root", "pidfile"):
        assert Path(row[key]).parent == launch.ENGINE_SOCKET.parent
    unit = (root / "jason-graph-engine.service").read_text().splitlines()
    assert "NetworkNamespacePath=" + str(launch.ENGINE_NETWORK) in unit
    assert "ExecStart=/usr/bin/dockerd --config-file=" + str(launch.ENGINE_CONFIG) in unit
    assert "Restart=no" in unit and "[Install]" not in unit


@pytest.mark.parametrize("fault", ["ok", "production", "builder", "other_id", "swapped"])
def test_engine_id_root_and_stable_socket(monkeypatch, fault):
    from types import SimpleNamespace
    import subprocess
    peer = (23, 10, 123, 811, 72)
    observed = iter([peer, peer if fault != "swapped" else (24,) + peer[1:]])
    monkeypatch.setattr(launch, "_engine_peer", lambda: next(observed))
    def read(argv, **kwargs):
        assert argv[:4] == launch.ENGINE_PREFIX + ("info",)
        assert not any(k.startswith("DOCKER") for k in kwargs["env"])
        root = {"production": "/var/lib/docker", "builder": "/home/al/.local/share/docker"}.get(
            fault, str(launch.ENGINE_HOME / "data"))
        identifier = "bad" if fault == "other_id" else "11111111-2222-3333-4444-555555555555"
        return SimpleNamespace(returncode=0, stdout=(identifier + " " + root + "\n").encode())
    monkeypatch.setattr(subprocess, "run", read)
    if fault == "ok":
        assert len(launch.engine_fingerprint()) == 64
    else:
        with pytest.raises(PermissionError, match="PRIVATE_ENGINE_READBACK"):
            launch.engine_fingerprint()


@pytest.mark.parametrize("fault", ["absent", "symlink", "file", "writable", "wrong_group", "foreign_uid"])
def test_untrusted_socket_rejected_before_connect(monkeypatch, tmp_path, fault):
    import socket, stat
    from types import SimpleNamespace
    from tools import owner_objective_current_install as install
    path = tmp_path / "engine.sock"
    tmp_path.chmod(0o700)
    monkeypatch.setattr(launch, "ENGINE_SOCKET", path)
    monkeypatch.setattr(install, "root_dir", lambda *_: None)
    monkeypatch.setattr(install, "read", lambda *a, **kw: b"fixture")
    monkeypatch.setattr(launch, "ENGINE_CONFIG_SHA256", launch.digest(b"fixture"))
    monkeypatch.setattr(socket, "socket", lambda *a: pytest.fail("unexpected connection"))
    if fault == "symlink":
        path.symlink_to(tmp_path / "alias")
    elif fault == "file":
        path.touch()
    elif fault != "absent":
        row = SimpleNamespace(st_mode=stat.S_IFSOCK | (0o666 if fault == "writable" else 0o660),
            st_uid=1000 if fault == "foreign_uid" else 0,
            st_gid=999 if fault == "wrong_group" else 0, st_nlink=1)
        original = type(path).lstat
        monkeypatch.setattr(type(path), "lstat", lambda p: row if p == path else original(p))
    with pytest.raises((PermissionError, FileNotFoundError)):
        launch._engine_peer()


@pytest.mark.parametrize("fault", ["ok", "wrong_pid", "dropin", "late", "stopped", "different_limit"])
def test_active_service_must_outlive_pilot_and_cleanup(plan, fault, monkeypatch):
    import subprocess, time
    from pathlib import Path
    from tools import owner_objective_current_install as install
    p, _ = plan
    unit = Path(__file__).resolve().parents[2] / "deploy/graph-preprod/jason-graph-engine.service"
    props = dict(ActiveState="active", MainPID="345", ExecMainStartTimestampMonotonic="1000000",
                 RuntimeMaxUSec="1h", FragmentPath="/run/systemd/system/jason-graph-engine.service",
                 DropInPaths="", NeedDaemonReload="no")
    props.update({"wrong_pid": dict(MainPID="346"), "dropin": dict(DropInPaths="other.conf"),
                  "stopped": dict(ActiveState="failed"), "different_limit": dict(RuntimeMaxUSec="5min")
                  }.get(fault, {}))
    monkeypatch.setattr(launch, "_engine_peer", lambda: (345,))
    monkeypatch.setattr(install, "read", lambda *a, **kw: unit.read_bytes())
    monkeypatch.setattr(time, "monotonic", lambda: 2900 if fault == "late" else 20)
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw:
                        "\n".join(f"{k}={v}" for k, v in props.items()))
    if fault == "ok":
        launch._engine_window(p.manifest["expires_at"])
    else:
        with pytest.raises(PermissionError):
            launch._engine_window(p.manifest["expires_at"])


@pytest.mark.parametrize("stage", ["before", "after_failure", "after_expiry", "foreground", "early"])
def test_probe_timeout_never_counts_as_host_expiry(plan, monkeypatch, stage):
    import subprocess
    from types import SimpleNamespace
    p, now = plan
    import time
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    calls = []
    def probe():
        if stage == "before" or (calls and stage in ("after_failure", "after_expiry")):
            raise subprocess.TimeoutExpired(["docker", "info"], 5)
        return "e"*64
    def run(argv, **kw):
        if argv[3] == "container":
            return SimpleNamespace(returncode=0, stdout=b"")
        calls.append(argv)
        if stage in ("after_expiry", "foreground", "early"):
            if stage != "early":
                clock[0] += kw["timeout"]
            raise subprocess.TimeoutExpired(argv, kw["timeout"] - 0.0001)
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(launch, "engine_fingerprint", probe)
    port = launch.ExactDockerLease(p, REFERENCE, runner=run)
    if stage == "foreground":
        assert port.run(now)["host_expiry"] is True
    elif stage == "early":
        with pytest.raises(PermissionError, match="FOREGROUND_TIMEOUT_REQUIRED"):
            port.run(now)
    else:
        with pytest.raises(PermissionError, match="ENGINE_PROBE_TIMEOUT"):
            port.run(now)
        assert len(calls) == (0 if stage == "before" else 1)


def test_isolated_relay_profile_binds_config_manifest_and_no_extra_mounts(scope, monkeypatch):
    monkeypatch.setattr(launch.owner, "owner_from", lambda _: object())
    config = dict(image="sha256:"+"a"*64, bind_ipv4="10.12.0.7", port=18080,
        openbao_url=launch.BAO_RELAY_ORIGIN, openbao_transport=launch.BAO_RELAY_PROFILE,
        oauth_scope="https://existing.example.test/mcp/Jason.Read", network=NETWORK,
        runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64, engine_sha256="e"*64,
        microsoft_ipv4={"graph.microsoft.com":["1.1.1.1"],"login.microsoftonline.com":["9.9.9.9"]})
    scope["config"]["openbao_transport"] = launch.BAO_RELAY_PROFILE
    rendered = prepare_scope(**scope)
    p = launch.build_plan(source_sha="d"*40, reviewed_sha="d"*40, rollback_sha="e"*40,
        owner_policy=b"synthetic-owner",
        native_config=launch.canonical(dict(policy_digest="f"*64, maintenance_contract_version="2.0.0")),
        scope=rendered, launch=config, reviewed_launch=deepcopy(config), now=scope["now"])
    assert p.manifest["pilot_config_sha256"] == launch.digest(launch.canonical(rendered["pilot_config"]))
    assert p.manifest["openbao_transport"] == launch.BAO_RELAY_PROFILE
    assert p.manifest["environment"]["JASON_OPENBAO_URL"] == launch.BAO_RELAY_ORIGIN
    argv = launch.fixed_launch_argv(p, REFERENCE, scope["now"])
    assert argv.count("--mount") == 4 and not any("partner-openbao.sock" in arg for arg in argv)
    changed = deepcopy(config); changed["openbao_url"] = "http://172.22.0.2:8200"
    with pytest.raises(ValueError, match="EXACT_ISOLATED_BAO_RELAY"):
        launch.prepare_runtime_launch(scope=rendered, launch=changed, reviewed_launch=changed, now=scope["now"])
    changed = deepcopy(config); changed.pop("openbao_transport")
    with pytest.raises(ValueError, match="EXACT_ISOLATED_BAO_RELAY"):
        launch.prepare_runtime_launch(scope=rendered, launch=changed, reviewed_launch=changed, now=scope["now"])


@pytest.mark.parametrize("fault", ["mismatched_token", "foreign_path", "disconnect", "revoke_denied"])
def test_root_relay_rejects_unreviewed_request_and_cleans_its_token(fault):
    import socket, time
    from concurrent.futures import ThreadPoolExecutor
    creds = {"role_id":"synthetic-role", "secret_id":"synthetic-secret"}
    token = "synthetic-session-token"
    calls = []
    def transport(path, method, payload, supplied, *, deadline):
        calls.append(path)
        if path == launch.BAO_LOGIN:
            assert payload == creds and supplied is None
            return 200, {"auth":{"client_token":token}, "not_allowed":"hidden"}
        assert supplied == token and payload is None
        if path == launch.BAO_READ:
            return 200, {"data":{"data":{"private_key_pem":"fake", "certificate_pem":"fake",
                "certificate_thumbprint":"fake", "generation":"fake", "other":"excluded"}}}
        assert path == launch.BAO_REVOKE
        return (503, None) if fault == "revoke_denied" else (204, None)
    deadline = time.monotonic()+10
    left,right = socket.socketpair()
    with left, right, ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(launch._bao_relay_session, left, deadline, "a"*64, creds, lambda:None, transport)
        assert launch._bao_relay_recv(right, deadline)["config_sha256"] == "a"*64
        launch._bao_relay_send(right, deadline, dict(path=launch.BAO_LOGIN, method="POST", token=None, payload=creds))
        assert launch._bao_relay_recv(right, deadline) == {"status":200,"data":{"auth":{"client_token":token}}}
        if fault == "disconnect":
            right.close()
        elif fault in ("mismatched_token","foreign_path"):
            launch._bao_relay_send(right, deadline, dict(
                path=launch.BAO_READ if fault=="mismatched_token" else "/v1/secret/data/production",
                method="GET", token="foreign-token" if fault=="mismatched_token" else token, payload=None))
        else:
            launch._bao_relay_send(right,deadline,dict(path=launch.BAO_READ,method="GET",token=token,payload=None))
            answer=launch._bao_relay_recv(right,deadline)
            assert "other" not in answer["data"]["data"]["data"]
            launch._bao_relay_send(right,deadline,dict(path=launch.BAO_REVOKE,method="POST",token=token,payload=None))
            assert launch._bao_relay_recv(right,deadline)["status"] == 503
        with pytest.raises((PermissionError,OSError)):
            future.result(timeout=5)
    assert calls[0]==launch.BAO_LOGIN and calls[-1]==launch.BAO_REVOKE
    assert calls.count(launch.BAO_LOGIN)==1
    assert calls.count(launch.BAO_READ)==(1 if fault=="revoke_denied" else 0)


@pytest.mark.parametrize("runner_uid", [0, 1000])
@pytest.mark.parametrize("fault", [None,"foreign_namespace","socket_after_login","config_mismatch","wrong_role","generation_mismatch","expires_before_window"])
def test_actual_isolated_credential_via_finite_root_launch_relay(monkeypatch, tmp_path, fault, runner_uid):
    """Real Unix framing, resolver, key/cert verification; synthetic Docker/peer/network."""
    import os, threading, socket, stat, struct
    from pathlib import Path
    from datetime import datetime, timezone
    from types import SimpleNamespace as NS
    from jason_mcp import partner_activation as act
    from hashlib import sha256
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
    from tools import partner_preprod_native_launch as launch
    from jason_mcp import partner_bao_relay as relay
    from connectors.core import openbao_secrets

    now = datetime.now(timezone.utc)
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "example.invalid")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .serial_number(1).public_key(key.public_key()).not_valid_before(now-timedelta(minutes=1))
        .not_valid_after(now+timedelta(seconds=30) if fault=="expires_before_window" else now+timedelta(minutes=2)).sign(key, hashes.SHA256()))
    values = dict(private_key_pem=key.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.NoEncryption()).decode(),
        certificate_pem=cert.public_bytes(ser.Encoding.PEM).decode(),
        certificate_thumbprint=cert.fingerprint(hashes.SHA1()).hex().upper(),
        generation="fixture" if fault=="generation_mismatch" else "sha1:"+cert.fingerprint(hashes.SHA1()).hex().upper())
    config = dict(credential_profile="isolated-preproduction",openbao_transport=relay.PROFILE,
        start=(now-timedelta(seconds=2)).isoformat(),end=(now+timedelta(minutes=1)).isoformat(),
        thumbprint=values["certificate_thumbprint"])
    state = tmp_path/"state";state.mkdir(mode=0o700)
    path = state/"partner-openbao.sock"
    monkeypatch.setattr(relay,"SOCKET",path)
    monkeypatch.setattr(launch,"BAO_RELAY_SOCKET",path)
    # CI may invoke this synthetic (same-process) fixture as Root while the
    # real connector runs as UID/GID 1000. Model the isolated process UID and
    # its state/socket custody explicitly, regardless of the runner's UID.
    # Keep the actual socketpair and kernel peer PID/pidfd; only the modeled
    # container's numeric UID/GID and pathname bind/listen/connect are faked.
    monkeypatch.setattr(os,"geteuid",lambda:runner_uid)
    monkeypatch.setattr(os,"getegid",lambda:runner_uid)
    monkeypatch.setattr(relay,"os",NS(geteuid=lambda:1000,getegid=lambda:1000,
        umask=os.umask,path=os.path))
    client, root_peer = socket.socketpair()
    connected = threading.Event()
    real_lstat = Path.lstat
    def lstat(value):
        row = real_lstat(value)
        if value in (state,path):
            mode=stat.S_IFSOCK | stat.S_IMODE(row.st_mode) if value==path else row.st_mode
            return NS(st_mode=mode,st_uid=1000,st_gid=1000,
                st_dev=row.st_dev,st_ino=row.st_ino,st_nlink=row.st_nlink)
        return row
    monkeypatch.setattr(Path,"lstat",lstat)
    class Listener:
        def __enter__(self):return self
        def __exit__(self,*_):return False
        def bind(self, value):assert value==str(path);path.touch(mode=0o600)
        def listen(self, backlog):assert backlog==1
        def settimeout(self, seconds):assert seconds>0
        def accept(self):assert connected.wait(20);return client,None
    class Connected:
        def __enter__(self):return self
        def __exit__(self,*_):root_peer.close();return False
        def connect(self,value):assert value==str(path);connected.set()
        def getsockopt(self, level, option, *args):
            actual=root_peer.getsockopt(level,option,*args)
            if (level,option)==(socket.SOL_SOCKET,socket.SO_PEERCRED):
                pid,_,_=struct.unpack("3i",actual)
                return struct.pack("3i",pid,1000,1000)
            return actual
        def __getattr__(self,name):return getattr(root_peer,name)
    def socket_factory(family, kind):
        assert (family,kind)==(socket.AF_UNIX,socket.SOCK_STREAM)
        return Listener() if threading.current_thread() is not threading.main_thread() else Connected()
    monkeypatch.setattr(socket,"socket",socket_factory)
    # Same namespace is deliberately not accepted by real connector policy.
    assert not relay._root_peer(client)
    monkeypatch.setattr(relay,"_root_peer",lambda peer:True)
    role = tmp_path/"role_id";secret=tmp_path/"secret_id"
    role.write_text("synthetic-role");secret.write_text("synthetic-secret")
    original = openbao_secrets.partner_preprod_secret_resolver
    monkeypatch.setattr(openbao_secrets,"partner_preprod_secret_resolver",lambda **kw:
        original(**kw).with_credential_paths(role_id_path=role,secret_id_path=secret))
    identity="a"*64;init=os.getppid();peer=os.getpid()
    monkeypatch.setattr(launch,"_bao_pid_identity",lambda pid: (
        "start",((1,2),(3,4)) if fault!="foreign_namespace" or pid==init else ((9,9),(9,9)),
        b"synthetic-cgroup",(pid,1 if pid==init else 3)))
    socket_identity=launch._bao_socket_identity
    monkeypatch.setattr(launch,"_bao_socket_identity",lambda path:
        ("changed","inode") if fault=="socket_after_login" and events else socket_identity(path))
    events=[];ready=threading.Event();finished=threading.Event()
    def transport(path,method,payload,token,*,deadline):
        events.append(path)
        if path == launch.BAO_LOGIN:
            assert payload=={"role_id":"synthetic-role","secret_id":"synthetic-secret"} and token is None
            return 200,{"auth":{"client_token":"synthetic-session-token"}}
        assert token=="synthetic-session-token" and payload is None
        if path == launch.BAO_READ:
            return 200,{"data":{"data":values}}
        assert path==launch.BAO_REVOKE
        return 204,None
    monkeypatch.setattr(launch,"_bao_relay_http",transport)
    config_sha="f"*64 if fault=="config_mismatch" else sha256(launch.canonical(config)).hexdigest()
    plan=NS(manifest={"openbao_transport":relay.PROFILE,"pilot_config_sha256":config_sha,
        "expires_at":config["end"],"runtime_max_seconds":70})
    host=object.__new__(launch.RootPartnerHost)
    host.verify_intent=lambda *_:None
    host.install=NS(root_dir=lambda name:None,
        read=lambda name,*a,**kw: b"foreign-role" if fault=="wrong_role" and name.name=="role_id"
        else {"role_id":role,"secret_id":secret}[name.name.replace("-","_")].read_bytes())
    def route(_):
        if ready.is_set():
            finished.set()
            return True
        return False
    host.observe_route=route
    class Process:
        def _ids(self): return [identity]
        def _owned_id(self, value, *, verify_binding=False, return_row=False):
            assert value==identity and verify_binding
            return {"State":{"Pid":init,"Running":True}} if return_row else value
        def run(self, _):
            actual=act._credential(config,NS(openbao_url=relay.ORIGIN))
            assert actual.generation=="sha1:"+config["thumbprint"]
            ready.set()
            assert finished.wait(20)
            return {"process_exit_code":0,"host_expiry":False}
        def cleanup(self): finished.set();return True
    if fault is None:
        result=host.run_lease(plan,{},Process(),now)
        assert result["route_verified"] and result["observed_id"]==identity
        assert events==[launch.BAO_LOGIN,launch.BAO_READ,launch.BAO_REVOKE]
    else:
        with pytest.raises((PermissionError,OSError,RuntimeError,ValueError)):
            host.run_lease(plan,{},Process(),now)
        expected = ([launch.BAO_LOGIN,launch.BAO_REVOKE] if fault=="socket_after_login"
            else [launch.BAO_LOGIN,launch.BAO_READ,launch.BAO_REVOKE] if fault in ("generation_mismatch","expires_before_window")
            else [])
        assert events==expected
        assert not ready.is_set()
    assert not path.exists()


def test_relay_rejects_unreviewed_profile_or_production_credential(monkeypatch):
    from jason_mcp import partner_bao_relay as relay, partner_activation as act
    from types import SimpleNamespace as NS
    for config in ({"openbao_transport":relay.PROFILE,"thumbprint":"fixture"},
                   {"credential_profile":"isolated-preproduction","openbao_transport":"foreign","thumbprint":"fixture"}):
        with pytest.raises(ValueError):
            act._credential(config,NS(openbao_url=relay.ORIGIN))


def test_relay_source_preserves_exact_immutable_startup_inventory(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_anchor_successor as successor
    from tools.owner_objective_current_scope import ANCHOR_FILES
    root=Path(__file__).resolve().parents[2]
    base="b2d01815228535911069f39a08b63141afa9339e"
    old_entry=subprocess.check_output(["git","-C",str(root),"show",base+":"+successor.ENTRY])
    entry=(root/successor.ENTRY).read_bytes()
    assert old_entry==entry
    actions,names=successor.source_declarations(entry)
    assert len(names)==47 and len(set(names)-set(ANCHOR_FILES))==33
    assert (actions,names)==successor.source_declarations(old_entry)
    assert "tools/partner_preprod_native_launch.py" in names
    assert not any("partner_bao_relay" in name for name in names)
    old_dir=tmp_path/"bootstrap";new_dir=tmp_path/"candidate"
    old_pins={};new_pins={}
    for name in names:
        original=subprocess.check_output(["git","-C",str(root),"show",base+":"+name])
        changed=(root/name).read_bytes()
        for folder,raw,pins in ((old_dir,original,old_pins),(new_dir,changed,new_pins)):
            target=folder/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
            pins[name]=launch.digest(raw)
    assert {name for name in names if old_pins[name]!=new_pins[name]}=={"tools/partner_preprod_native_launch.py"}
    # Private byte-read fixture only; use the existing startup verifiers for
    # the exact closure, action list, digest checks and no extra files.
    monkeypatch.setattr(anchor,"pinned_bytes",lambda path,*a,**kw:path.read_bytes())
    anchor._stdlib_bundle(old_dir,{"files_sha256":old_pins})
    anchor._stdlib_bundle(new_dir,{"files_sha256":new_pins})
    successor.verified_bundle(new_dir,{"files_sha256":new_pins,"admitted_actions":list(actions)},lambda p:p.read_bytes())


def test_failed_relay_exchange_never_admits_public_route_and_rolls_back_exact_lease(plan, monkeypatch, tmp_path):
    import os, stat, threading
    from datetime import datetime, timezone
    from pathlib import Path
    from types import SimpleNamespace as NS
    p,_=plan
    material=p.manifest
    now=datetime.now(timezone.utc)
    material.update(openbao_transport=launch.BAO_RELAY_PROFILE,
        expires_at=(now+timedelta(minutes=1)).isoformat(),runtime_max_seconds=60)
    material["environment"]["JASON_OPENBAO_URL"]=launch.BAO_RELAY_ORIGIN
    p=replace(p,manifest_bytes=launch.canonical(material))
    path=tmp_path/"socket";path.write_bytes(b"private marker")
    monkeypatch.setattr(launch,"BAO_RELAY_SOCKET",path)
    before=Path.lstat
    monkeypatch.setattr(Path,"lstat",lambda x:NS(st_mode=stat.S_IFSOCK|0o600,st_uid=1000,st_gid=1000)
        if x==path else before(x))
    host=Host()
    host.verify_intent=lambda *_:None
    host.run_lease=lambda *args:launch.RootPartnerHost.run_lease(host,*args)
    host.observe_route=lambda *_:pytest.fail("public route observation before credential relay")
    terminal=[]
    host.retain_terminal=lambda plan,ref,result:terminal.append((plan.digest,ref,result))
    ready=threading.Event(); identity="a"*64
    class Process:
        def __init__(self, plan, reference):
            assert reference==REFERENCE and plan==p
            self.present=True
        def _ids(self):return [identity] if self.present else []
        def _owned_id(self, value,*,verify_binding=False):
            assert self.present and value==identity and verify_binding
            host.events.append("verified_exact_claim_container")
            return value
        def run(self, now):
            host.events.append("launch")
            assert ready.wait(10)
            return {"host_expiry":False,"process_exit_code":124}
        def cleanup(self):
            if self.present:
                host.events.append("remove_exact_claim_container")
                self.present=False
            ready.set();return True
    monkeypatch.setattr(launch,"ExactDockerLease",Process)
    monkeypatch.setattr(launch,"admission",lambda _:None)
    def fail(host,plan,reference,process,actual,deadline):
        assert actual==identity
        host.events.append("relay_denied")
        raise PermissionError("synthetic denied")
    monkeypatch.setattr(launch,"_run_claim_bao_relay",fail)
    with pytest.raises(PermissionError,match="synthetic denied"):
        launch.execute_finite_launch(p,pins={},decision=Decision(),host=host,clock=lambda:now)
    assert terminal==[(p.digest,REFERENCE,None)]
    assert host.events.count("remove_exact_claim_container")==1
    assert "readback" not in host.events and host.events.index("intent")<host.events.index("relay_denied")


def test_root_bao_http_port_is_fixed_bounded_no_redirect(monkeypatch):
    import socket, time, threading
    left,right=socket.socketpair()
    observed=[]
    class Connection:
        def __enter__(self):return self
        def __exit__(self,*args):left.close()
        def connect(self,address):assert address==("127.0.0.1",8200)
        def __getattr__(self,name):return getattr(left,name)
    monkeypatch.setattr(socket,"socket",lambda family,kind:Connection())
    def server():
        with right:
            request=right.recv(4096)
            observed.append(request)
            right.sendall(b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    thread=threading.Thread(target=server);thread.start()
    assert launch._bao_relay_http(launch.BAO_LOGIN,"POST",{"role_id":"fixture","secret_id":"fixture"},None,
        deadline=time.monotonic()+2)==(302,None)
    thread.join(timeout=2)
    assert observed[0].startswith(b"POST /v1/auth/approle/login HTTP/1.1\r\nHost: 127.0.0.1:8200")
    assert b"Content-Type: application/json" in observed[0] and b"X-Vault-Token" not in observed[0]
    for args in (("/v1/secret/data/production","GET",None,"fixture"),
                 (launch.BAO_READ,"GET",{"role_id":"unexpected"},"fixture"),
                 (launch.BAO_LOGIN,"POST",{"role_id":"fixture","secret_id":"fixture"},"fixture"),
                 (launch.BAO_REVOKE,"POST",None,"bad\nheader")):
        with pytest.raises(PermissionError):
            launch._bao_relay_http(*args,deadline=time.monotonic()+2)
    assert len(observed)==1


def test_root_bao_http_absolute_deadline_stops_slow_trickle(monkeypatch):
    import socket, time, threading
    left,right=socket.socketpair()
    class Connection:
        def __enter__(self):return self
        def __exit__(self,*args):left.close()
        def connect(self,address):assert address==("127.0.0.1",8200)
        def __getattr__(self,name):return getattr(left,name)
    monkeypatch.setattr(socket,"socket",lambda family,kind:Connection())
    def server():
        with right:
            right.recv(4096)
            try:
                right.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n")
                for _ in range(20):
                    right.sendall(b"x");time.sleep(.04)
            except OSError:pass
    thread=threading.Thread(target=server);thread.start()
    start=time.monotonic()
    with pytest.raises(PermissionError,match="BAO_RELAY_LOCAL_HTTP_FAILED"):
        launch._bao_relay_http(launch.BAO_READ,"GET",None,"fixture",deadline=start+.2)
    assert time.monotonic()-start<.6
    thread.join(timeout=2)


@pytest.mark.parametrize("phase", ["verify_before_login", "login_response_after_expiry"])
def test_root_bao_relay_deadline_prevents_further_effect_and_revokes_known_token(phase):
    import socket,time
    from concurrent.futures import ThreadPoolExecutor
    left,right=socket.socketpair()
    credentials={"role_id":"fixture","secret_id":"fixture"}
    calls=[];checks=[];deadline=time.monotonic()+.2
    def verify():
        checks.append(True)
        if phase=="verify_before_login" and len(checks)==2:
            time.sleep(.25)
    def transport(path,method,payload,token,*,deadline):
        calls.append(path)
        if path==launch.BAO_LOGIN:
            time.sleep(.25)
            return 200,{"auth":{"client_token":"fixture-token"}}
        assert path==launch.BAO_REVOKE and token=="fixture-token" and deadline>time.monotonic()
        return 204,None
    with left,right,ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(launch._bao_relay_session,left,deadline,"a"*64,credentials,verify,transport)
        launch._bao_relay_recv(right,deadline)
        launch._bao_relay_send(right,deadline,dict(path=launch.BAO_LOGIN,method="POST",token=None,payload=credentials))
        with pytest.raises(PermissionError,match="BAO_RELAY_EXPIRED"):
            future.result(timeout=2)
    assert calls==([] if phase=="verify_before_login" else [launch.BAO_LOGIN,launch.BAO_REVOKE])


@pytest.mark.parametrize("fault", [None,"missing_lifecycle","missing_projection","changed_projection"])
def test_bao_relay_requires_both_exact_existing_approle_files(fault):
    from types import SimpleNamespace as NS
    observed=[]
    def read(path,uid,mode,*,maximum):
        observed.append((path,uid,mode,maximum))
        assert mode==0o600 and maximum==4096
        lifecycle=path.parent==launch.BAO_LIFECYCLE_SOURCE
        assert (uid==0 if lifecycle else uid==1000)
        assert path.parent in (launch.BAO_LIFECYCLE_SOURCE,launch.GRAPH_PROJECTION)
        if fault=="missing_lifecycle" and lifecycle:
            raise FileNotFoundError("synthetic absent original")
        if fault=="missing_projection" and not lifecycle:
            raise FileNotFoundError("synthetic absent projection")
        if fault=="changed_projection" and not lifecycle:
            return b"synthetic-other"
        return b"synthetic-"+path.name.replace("-","_").encode()
    host=NS(install=NS(root_dir=lambda path:None,read=read))
    if fault:
        with pytest.raises((FileNotFoundError,PermissionError)):
            launch._bao_relay_credentials(host)
    else:
        assert launch._bao_relay_credentials(host)=={"role_id":"synthetic-role_id","secret_id":"synthetic-secret_id"}
        assert len(observed)==4


def test_unverified_cleanup_diagnostic_is_never_a_terminal_or_replay_authority(plan,monkeypatch):
    from contextlib import nullcontext
    p,now=plan
    host=object.__new__(launch.RootPartnerHost)
    host.lock=lambda:nullcontext()
    host.verify_exact_before=lambda *_:True
    host.retain_intent=lambda *_:None
    host.verify_intent=lambda *_:None
    records={};host._record=lambda p,k,v:records.setdefault(k,v)
    def run_lease(*_):
        host._launch_failure=launch._launch_diagnostic("container_binding","EXACT_CONTAINER_PUBLISHED_BINDING",
            elapsed_ms=1086)
        launch.need(False,"EXACT_CONTAINER_PUBLISHED_BINDING")
    host.run_lease=run_lease
    host.retain_terminal=lambda *_:pytest.fail("unverified cleanup cannot mint a terminal receipt")
    class Process:
        def __init__(self,*_):pass
        def cleanup(self):return False
    monkeypatch.setattr(launch,"ExactDockerLease",Process)
    monkeypatch.setattr(launch,"admission",lambda _:None)
    with pytest.raises(PermissionError,match="EXACT_CLEANUP"):
        launch.execute_finite_launch(p,pins={},decision=Decision(),host=host,clock=lambda:now)
    assert set(records)=={"diagnostic"}
    assert records["diagnostic"]==dict(scope_sha256=p.digest,reference=REFERENCE,status="launch_failure_diagnostic",
        terminal_verified=False,cleanup_error_code="EXACT_CLEANUP",phase="container_binding",
        code="EXACT_CONTAINER_PUBLISHED_BINDING",elapsed_ms=1086,process_exit_code=None,host_expiry=None)
    # Existing authority still handles unresolved claim; diagnostics alone
    # never complete it or allow another execution.
    class Unresolved(Decision):
        def authorize(self,*_,**__):raise PermissionError("original unresolved claim")
    monkeypatch.setattr(launch,"ExactDockerLease",lambda *_:pytest.fail("no re-launch"))
    with pytest.raises(PermissionError,match="original unresolved claim"):
        launch.execute_finite_launch(p,pins={},decision=Unresolved(),host=host,clock=lambda:now)


def test_actual_active_foreign_8080_binding_failure_is_recorded_not_replayed(plan,monkeypatch):
    from copy import deepcopy
    from datetime import datetime, timezone
    from threading import Event
    from types import SimpleNamespace as NS
    p,_=plan
    now=datetime.now(timezone.utc)
    m=p.manifest
    identity="d"*64
    published={str(m["container_port"])+"/tcp":[{"HostIp":m["host_bind"],"HostPort":str(m["host_port"])}]}
    row=dict(Id=identity,Name="/"+m["container"],Image=m["image"],
        Config={"Labels":{"com.teamaot.jason.isolated-claim":REFERENCE["claim_id"],
                 "com.teamaot.jason.isolated-scope":p.digest},
                 "ExposedPorts":{"8000/tcp":{},"8080/tcp":{}}},
        HostConfig=dict(NetworkMode=m["network"],Privileged=False,ReadonlyRootfs=True,
            PortBindings=deepcopy(published),ExtraHosts=launch.microsoft_hosts(m["microsoft_ipv4"])),
        Mounts=[dict(Type="bind",Source=x["source"],Destination=x["target"],RW=not x["read_only"]) for x in m["mounts"]],
        State={"Running":True},NetworkSettings={"Networks":{m["network"]:{}},
            "Ports":dict(deepcopy(published),**{"8080/tcp":[{"HostIp":"0.0.0.0","HostPort":"8080"}]})})
    stopped=Event();calls=[]
    port=launch.ExactDockerLease(p,REFERENCE)
    port._ids=lambda:[identity]
    port._call=lambda *_:NS(returncode=0,stdout=launch.canonical([row]))
    port.run=lambda _: (stopped.wait(5) and {"process_exit_code":137,"host_expiry":False})
    def cleanup():
        calls.append("cleanup");stopped.set();return True
    port.cleanup=cleanup
    host=object.__new__(launch.RootPartnerHost)
    host.verify_intent=lambda *_:None
    host.observe_route=lambda *_:pytest.fail("foreign published port must deny before probe")
    with pytest.raises(PermissionError,match="EXACT_CONTAINER_PUBLISHED_BINDING"):
        host.run_lease(p,REFERENCE,port,now)
    assert calls==["cleanup"] and host._launch_failure["phase"]=="container_binding"
    assert host._launch_failure["code"]=="EXACT_CONTAINER_PUBLISHED_BINDING"
    assert host._launch_failure["process_exit_code"] is None


def test_failed_actual_route_probe_is_diagnostic_only_not_success(plan):
    from datetime import datetime, timezone
    from threading import Event
    p,_=plan
    # Drive the existing actual poll loop with one owned running process;
    # false metadata/401 route proof must not authorize success.
    now=datetime.now(timezone.utc);seen=Event()
    host=object.__new__(launch.RootPartnerHost);host.verify_intent=lambda *_:None
    def route(_):seen.set();return False
    host.observe_route=route
    class Process:
        def run(self,_):
            assert seen.wait(5)
            return {"process_exit_code":0,"host_expiry":False}
        def _ids(self):return ["a"*64]
        def _owned_id(self,*_,**__):return "a"*64
        def cleanup(self):pytest.fail("a normal exit is handled by outer exact cleanup")
    result=host.run_lease(p,REFERENCE,Process(),now)
    assert seen.is_set() and result["route_verified"] is False
    assert host._launch_failure["code"]=="ROUTE_NOT_VERIFIED" and host._launch_failure["process_exit_code"]==0
