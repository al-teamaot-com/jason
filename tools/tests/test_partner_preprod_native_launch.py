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
                  runtime_config_sha256="b"*64, identity_boundary_sha256="c"*64)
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
    assert argv[:4] == ("/usr/bin/docker", "--host", "unix:///run/docker.sock", "run")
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


@pytest.mark.parametrize("mode", ["ok", "denied", "failure", "already_verified", "not_admitted"])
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
    decision = Decision(outcome={"status": "prior_verified"} if mode == "already_verified" else None)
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
            assert result == {"status": "prior_verified"}
            assert host.events == ["lock"]


@pytest.mark.parametrize("mapping",["exact","wrong_host","wrong_port","wrong_live_port"])
def test_concrete_docker_lease_fixed_runner_and_id_cleanup(plan,mapping):
    from types import SimpleNamespace
    p, now = plan
    identity = "1"*64
    events = []
    present = False
    def run(argv, **kwargs):
        nonlocal present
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
            published = row["HostConfig"]["PortBindings"]
            row["State"] = {"Running":True}
            row["NetworkSettings"] = {"Ports":deepcopy(published)}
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
    if mapping == "exact":
        assert port._owned_id(identity,verify_binding=True)==identity
    else:
        with pytest.raises(PermissionError,match="EXACT_CONTAINER_PUBLISHED_BINDING"):
            port._owned_id(identity,verify_binding=True)
        assert not any(a[3:6] == ("container", "rm", "--force") for a in events)
    # Cleanup must still remove a separately verified claim-owned container,
    # including a bad port mapping that prevents launch acceptance.
    assert port.cleanup() is True
    assert any(a[3:6] == ("container", "rm", "--force") for a in events)


def test_concrete_lease_refuses_foreign_container(plan):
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
