"""Concrete fixed host methods with simulated Docker, no live host mutation."""
from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_owner_objective_ticket_core_release import plan_args, make_signed, private_retired_boundary, pins, case
from test_deploy_live_container_extensions import _live
from tools import owner_objective_ticket_core_release as t
from tools import pmv4_e_ticket_owner_readback as ownership
from tools import deploy_live_container as clone


@pytest.fixture
def host_case(tmp_path, monkeypatch, request, case):
    from test_owner_objective_journal_admission import PrivateJournal
    private = PrivateJournal(tmp_path / "private-journal")
    monkeypatch.setattr(t.journal, "_JournalHost", lambda: private)
    monkeypatch.setattr(clone, "_health", lambda *args: None)
    args = plan_args()
    retired = None
    if getattr(request, "param", False):
        from tools import owner_objective_json_registry_alignment as alignment
        retired = private_retired_boundary(monkeypatch, tmp_path)
        args["source_sha"] = args["reviewed_sha"]
        args["rollback_sha"] = alignment.LEGACY_REPAIRED_TICKET_SOURCE
        args["evidence"].pop("freeze_sha256")
        args["evidence"]["release_policy_sha256"] = "d"*64
    args["evidence"]["journal_admission"] = t.journal.inspect_before()
    original = _live(tmp_path / "private-state")
    original.update(Id=args["evidence"]["original_id"], Image=args["evidence"]["original_image"],
                    Name="/" + t.CONTAINER, Created="2026-11-29T09:00:00+00:00",
                    State=dict(Running=True, StartedAt="2026-11-29T10:00:00+00:00", Health={"Status": "healthy"}))
    original["Config"].update(Cmd=t.PROCESS, Entrypoint=None)
    original["HostConfig"].update(Memory=2147483648, NanoCpus=1000000000, PidsLimit=256)
    e = args["evidence"]
    e["original_config_sha256"] = t.config_fingerprint(original)
    candidate = deepcopy(original)
    candidate.update(Id="f"*64, Image=e["candidate_image"])
    candidate["Mounts"].append(dict(Type="bind", Source=str(t.PUBLIC), Destination=str(t.PUBLIC), RW=False))
    env = t.environment(candidate)
    env.update(e["environment_delta"], JASON_SOURCE_REVISION=args["source_sha"])
    candidate["Config"]["Env"] = [key + "=" + value for key, value in env.items()]
    e["candidate_config_sha256"] = t.config_fingerprint(candidate)
    decision = None
    if retired is not None:
        plan, decision, _, _ = make_signed(case, tmp_path, args)
    else:
        plan = t.build_plan(**args)
    candidate["Config"]["Labels"].update({"com.teamaot.jason.source_revision": plan.source_sha,
                                         "com.teamaot.jason.release-scope": plan.digest})
    original["State"]["Running"] = False
    host = object.__new__(t.TicketCoreReleaseHost)
    host.plan = plan
    host._journal_adapter = None
    host._held = True
    host.guard = SimpleNamespace(host_mutation_quiescent=lambda: True)
    ref = dict(approval_id="planapproval-"+"a"*32, plan_fingerprint="b"*64,
               step_index=0, claim_id="c"*64, owner_evidence_sha256="d"*64)
    if retired is None:
        host._retained = lambda current, claim: (current == plan and claim == ref) or pytest.fail("wrong original claim")
    else:
        ref, outcome = decision.retained(plan)
        assert outcome is None
        host._own_reference = ref
        host.boundary_pins = lambda **kwargs: pins()
        host._files = lambda registry: deepcopy(e["canonical_files"])
        host._peers = lambda: deepcopy(e["protected_peers"])
        from contextlib import contextmanager
        @contextmanager
        def lock():
            yield
        host.lock = lock
    receipts = tmp_path / "native-receipts"
    receipts.mkdir()
    host._path = lambda current,suffix: receipts / (suffix + ".json")
    host._record = lambda current,suffix,value: host._path(current,suffix).write_bytes(t.p.canonical(value))
    original_read = t.install.read
    private_files = {}
    if retired is not None:
        private_files = {t.POLICY: t.p.canonical(dict(schema_version="1.0", organization_id="aot", entries=[])),
            t.p.CONFIG: plan.native_config, t.p.OWNER_POLICY: plan.owner_policy}
        host.retain_intent(t.retained_intent(plan, ref))
    def read(path, *args, **kwargs):
        if path in private_files:
            return private_files[path]
        if path.parent == receipts:
            return path.read_bytes()
        if retired is not None:
            pytest.fail("unexpected nonprivate read")
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(t.install, "read", read)
    containers = {t.CONTAINER: candidate, host.rollback_name(plan): original}
    host._container = lambda name=t.CONTAINER: deepcopy(containers[name])
    host._optional_container = lambda name: deepcopy(containers.get(name))
    commands = []
    def docker(operation, *values, **kwargs):
        commands.append((operation, values))
        if operation in ("stop", "start"):
            ident = values[-1]
            row = next(value for name, value in containers.items() if name == ident or value["Id"] == ident)
            row["State"]["Running"] = operation == "start"
            if operation == "start":
                row["State"]["StartedAt"] = private.utcnow().isoformat()
        elif operation == "rm":
            key = next(name for name, value in containers.items() if value["Id"] == values[0])
            del containers[key]
        elif operation == "rename":
            containers[values[1]] = containers.pop(values[0])
            containers[values[1]]["Name"] = "/" + values[1]
        else:
            pytest.fail("unexpected Docker operation")
        return b""
    host._docker = docker
    proof = dict(status="ready", hosting="external", source_revision=plan.source_sha, worker_enabled=True,
        work_db=str(t.WORK_DB), promotion_db=str(t.PROMOTION_DB), registry_path=e["registry_path"],
        effective_selection_path=str(t.POLICY), selection_status="ready",
        selection_bindings_sha256=e["policy_state"]["selection_bindings_sha256"],
        selection_count=e["policy_state"]["selection_count"])
    if retired is not None:
        proof.update(ticket_holds=[], held_ticket_count=0, ticket_holds_sha256=t._hash([]))
    owner = dict(lock_inode=e["owner_lock_inode"], container_id=candidate["Id"])
    host._loaded = lambda: (deepcopy(proof), deepcopy(owner))
    # This fixture starts after an exact original stop and candidate start.
    # Retain the real common original fence so cold rollback cannot invent one.
    original_owner = private.ticket_owner()
    private.ticket_owner = lambda: dict(original_owner, container_id=original["Id"],
                                       container_started_at=original["State"]["StartedAt"])
    barrier = host._journal(plan, ref)
    barrier.arm_and_drain()
    barrier.fence_ticket_core(container_id=original["Id"], owner_lock_inode=e["owner_lock_inode"])
    barrier.resume()
    private.ticket_owner = lambda: dict(original_owner, container_id=containers[t.CONTAINER]["Id"],
        container_started_at=containers[t.CONTAINER]["State"]["StartedAt"])
    yield SimpleNamespace(journal=private, host=host, plan=plan, ref=ref, original=original, candidate=candidate,
                           containers=containers, proof=proof, owner=owner, commands=commands, retired=retired, decision=decision)
    private.close()


def test_concrete_host_accepts_exact_candidate_and_loaded_exclusive_child(host_case):
    c = host_case
    c.host.verify_candidate(c.plan, c.ref)
    assert c.host._verified_child["container_id"] == c.candidate["Id"]
    assert c.commands == []


@pytest.mark.parametrize("damage", ["runtime_http", "old_source", "wrong_work_db", "wrong_promotion",
    "wrong_registry", "wrong_policy", "unloaded", "wrong_bindings", "wrong_owner", "changed_lock",
    "missing_scope", "original_running"])
def test_candidate_health_alone_never_proves_consuming_worker(host_case, damage):
    c = host_case
    if damage == "runtime_http": c.proof["hosting"] = "embedded"
    elif damage == "old_source": c.proof["source_revision"] = c.plan.rollback_sha
    elif damage == "wrong_work_db": c.proof["work_db"] = "/new.sqlite3"
    elif damage == "wrong_promotion": c.proof["promotion_db"] = "/other.sqlite3"
    elif damage == "wrong_registry": c.proof["registry_path"] = "/other.sqlite3"
    elif damage == "wrong_policy": c.proof["effective_selection_path"] = "/caller.json"
    elif damage == "unloaded": c.proof["selection_status"] = "not_loaded"
    elif damage == "wrong_bindings": c.proof["selection_bindings_sha256"] = "9"*64
    elif damage == "wrong_owner": c.owner["container_id"] = c.original["Id"]
    elif damage == "changed_lock": c.owner["lock_inode"] += 1
    elif damage == "missing_scope": c.candidate["Config"]["Labels"].pop("com.teamaot.jason.release-scope")
    else: c.original["State"]["Running"] = True
    with pytest.raises(PermissionError):
        c.host.verify_candidate(c.plan, c.ref)
    assert c.commands == []


def test_concrete_rollback_restores_same_original_id_not_recreated_config(host_case, monkeypatch):
    c = host_case
    c.host.restore_original(c.plan, c.ref)
    assert c.containers[t.CONTAINER]["Id"] == c.plan.evidence["original_id"]
    assert c.containers[t.CONTAINER]["State"]["Running"] is True
    assert c.commands == [
        ("stop", ("--time", "30", c.candidate["Id"])), ("rm", (c.candidate["Id"],)),
        ("rename", (c.host.rollback_name(c.plan), t.CONTAINER)), ("start", (t.CONTAINER,))]
    monkeypatch.setattr(clone, "_health", lambda *a: None)
    monkeypatch.setattr(ownership, "inspect", lambda: dict(container_id=c.original["Id"],
        lock_inode=c.plan.evidence["owner_lock_inode"]))
    c.host.verify_original(c.plan, c.ref)


def test_unrelated_current_container_cannot_be_deleted_during_recovery(host_case):
    c = host_case
    c.candidate["Config"]["Labels"]["com.teamaot.jason.release-scope"] = "0"*64
    with pytest.raises(PermissionError, match="UNRELATED"):
        c.host.restore_original(c.plan, c.ref)
    assert c.commands == []


def test_exact_existing_deployer_receives_only_the_reviewed_delta(host_case, monkeypatch):
    c = host_case
    c.containers = {t.CONTAINER: c.original}
    c.original["State"]["Running"] = True
    c.host._container = lambda name=t.CONTAINER: deepcopy(c.containers[name])
    seen = []
    def main(args, *, lifecycle):
        assert type(lifecycle) is clone.DeploymentLifecycle
        assert callable(lifecycle.before_original_stop) and callable(lifecycle.before_rollback_stop)
        seen.append(args)
        print("DEPLOYMENT=PASS")
        return 0
    monkeypatch.setattr(clone, "main", main)
    c.host.deploy(c.plan, c.ref)
    args = seen[0]
    assert args[args.index("--image")+1] == c.plan.evidence["candidate_image"]
    assert args[args.index("--release-scope-sha256")+1] == c.plan.digest
    assert args[args.index("--rollback")+1] == c.host.rollback_name(c.plan)
    assert "--preserve-exact-process" in args
    assert args.count("--add-readonly-bind") == 1 and str(t.PUBLIC)+":"+str(t.PUBLIC) in args
    assert args.count("--set-env") == 2
    # Exercise the real consumer parser: a plausible but unused environment
    # key must not pass an otherwise exact container/configuration projection.
    from jason_runtime.composition import RuntimeSettings
    for index, value in enumerate(args):
        if value == "--set-env":
            key, setting = args[index + 1].split("=", 1)
            monkeypatch.setenv(key, setting)
    monkeypatch.setenv("JASON_OLLAMA_MODEL", "qwen3:1.7b")
    loaded = RuntimeSettings.from_env()
    assert str(loaded.registered_json_shadow_registry) == c.plan.evidence["registry_path"]
    assert str(loaded.registered_json_shadow_policy) == str(t.POLICY)


def test_loaded_proof_is_bound_to_the_kernel_lock_owner_process(monkeypatch):
    from jason_runtime.ticket_worker_readback import process_identity
    identity = process_identity()
    owner = dict(lock_owner_pid=os.getpid(), container_id="a"*64, lock_inode=7)
    proof = dict(process=identity, status="ready")
    host = object.__new__(t.TicketCoreReleaseHost)
    host._docker = lambda *args, **kwargs: __import__("json").dumps(proof).encode()
    monkeypatch.setattr(ownership, "inspect", lambda: deepcopy(owner))
    actual, received_owner = host._loaded()
    assert actual["process"] == identity and received_owner == owner
    proof["process"] = dict(identity, start_ticks=identity["start_ticks"]+1)
    with pytest.raises(PermissionError, match="EXCLUSIVE_DISPATCH_CHILD"):
        host._loaded()


def test_protected_peer_snapshot_preserves_deliberately_stopped_shadow_and_requires_live_services(monkeypatch):
    rows = {name: dict(Id=str(i+1)*64, Image="sha256:"+str(i+1)*64,
                      State={"Running": name != "jason-pmv4-shadow-gateway"})
            for i,name in enumerate(t.PEERS)}
    host = object.__new__(t.TicketCoreReleaseHost)
    host._container = lambda name: deepcopy(rows[name])
    monkeypatch.setattr(t, "config_fingerprint", lambda _: "a"*64)
    before = host._peers()
    assert before["jason-pmv4-shadow-gateway"]["running"] is False
    assert all(value["running"] for name,value in before.items() if name != "jason-pmv4-shadow-gateway")
    rows["jason-pmv4-shadow-gateway"]["State"]["Running"] = True
    assert host._peers() != before
    rows["jason-teams-gateway"]["State"]["Running"] = False
    with pytest.raises(PermissionError, match="PEER_RUNNING"):
        host._peers()


def blocked_new_candidate(c):
    from datetime import timedelta
    barrier = c.host._journal(c.plan,c.ref)
    original_owner = c.journal.ticket_owner()
    c.journal.ticket_owner = lambda: dict(original_owner, container_id=c.original["Id"],
        container_started_at=c.original["State"]["StartedAt"])
    barrier.arm_and_drain()
    fence = barrier.fence_ticket_core(container_id=c.original["Id"], owner_lock_inode=c.owner["lock_inode"])
    c.host._retain_start_intent(c.plan,c.ref,"clone-start",fence)
    c.candidate["Created"] = (c.journal.utcnow()+timedelta(seconds=1)).isoformat()
    c.candidate["State"].update(Running=False,
        StartedAt=(c.journal.utcnow()+timedelta(seconds=2)).isoformat())
    c.journal.clock += 3
    c.journal.ticket_owner = lambda: dict(original_owner, container_id=c.candidate["Id"],
        container_started_at=c.candidate["State"]["StartedAt"])
    return barrier


def test_failed_new_child_before_any_resume_can_restore_the_original(host_case):
    c = host_case
    barrier = blocked_new_candidate(c)
    c.host.restore_original(c.plan,c.ref)
    assert c.containers[t.CONTAINER]["Id"] == c.original["Id"]
    assert c.containers[t.CONTAINER]["State"]["Running"]
    assert barrier.assert_restored()["status"] == "original_admission_restored"


def test_failed_new_child_after_resume_cannot_invent_a_completed_local_fence(host_case):
    c = host_case
    barrier = blocked_new_candidate(c)
    barrier.resume()
    with pytest.raises(PermissionError, match="START_FENCE_REQUIRED"):
        c.host.restore_original(c.plan,c.ref)
    assert c.commands == []
    assert c.containers[t.CONTAINER]["Id"] == c.candidate["Id"]


def test_failed_original_restart_recovers_only_under_continuously_blocked_restoration_intent(host_case):
    c = host_case
    barrier = blocked_new_candidate(c)
    docker = c.host._docker
    def failed_start(operation,*args,**kwargs):
        if operation == "start":
            row = c.containers[t.CONTAINER]
            row["State"].update(Running=False, StartedAt=c.journal.utcnow().isoformat())
            raise RuntimeError("private original startup failed")
        return docker(operation,*args,**kwargs)
    c.host._docker = failed_start
    with pytest.raises(RuntimeError, match="startup failed"):
        c.host.restore_original(c.plan,c.ref)
    assert c.containers[t.CONTAINER]["Id"] == c.original["Id"]
    c.host._docker = docker
    c.host.restore_original(c.plan,c.ref)
    assert c.containers[t.CONTAINER]["State"]["Running"]
    assert barrier.assert_restored()["status"] == "original_admission_restored"


def test_running_candidate_with_lost_start_response_is_refenced_before_rollback(host_case):
    c = host_case
    barrier = blocked_new_candidate(c)
    c.candidate["State"]["Running"] = True
    c.host.restore_original(c.plan, c.ref)
    proofs = [event["observed"] for event in c.journal.saved["history"]
              if event["phase"] == "fenced"]
    assert any(proof["ticket_owner"]["container_id"] == c.candidate["Id"]
               and proof["ticket_owner"]["container_started_at"] == c.candidate["State"]["StartedAt"]
               for proof in proofs)
    assert c.containers[t.CONTAINER]["Id"] == c.original["Id"]
    assert barrier.assert_restored()["status"] == "original_admission_restored"


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_core_recovery_restores_original_under_configured_emergency_freeze(host_case, monkeypatch):
    c = host_case
    barrier = blocked_new_candidate(c)
    c.retired["frozen"] = True
    with pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
        c.host._candidate_admission(c.plan, c.ref)
    monkeypatch.setattr(ownership, "inspect", lambda: dict(container_id=c.original["Id"],
        lock_inode=c.plan.evidence["owner_lock_inode"]))
    outcome = t.recover(t.retained_intent(c.plan, c.ref), host=c.host, decision=c.decision)
    assert outcome["status"] == "ticket_core_rollback_verified"
    assert c.host.terminal_result(c.plan, c.ref) == "ticket_core_rollback_verified"
    assert c.containers[t.CONTAINER]["Id"] == c.original["Id"] and c.containers[t.CONTAINER]["State"]["Running"]
    assert barrier.assert_restored()["status"] == "original_admission_restored"
    assert c.retired["frozen"] is True


@pytest.mark.parametrize("host_case", [True], indirect=True)
def test_retired_core_candidate_readback_after_completed_resume_allowed_during_freeze(host_case):
    c = host_case
    c.retired["frozen"] = True
    c.host.verify_candidate(c.plan, c.ref)
    assert c.host._verified_child["container_id"] == c.candidate["Id"]
    assert c.commands == []
