"""Concrete fixed host methods with simulated Docker, no live host mutation."""
from copy import deepcopy
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_owner_objective_ticket_core_release import plan_args
from test_deploy_live_container_extensions import _live
from tools import owner_objective_ticket_core_release as t
from tools import pmv4_e_ticket_owner_readback as ownership
from tools import deploy_live_container as clone


@pytest.fixture
def host_case(tmp_path):
    args = plan_args()
    original = _live(tmp_path / "private-state")
    original.update(Id=args["evidence"]["original_id"], Image=args["evidence"]["original_image"],
                    Name="/" + t.CONTAINER, State=dict(Running=True, Health={"Status": "healthy"}))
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
    plan = t.build_plan(**args)
    candidate["Config"]["Labels"].update({"com.teamaot.jason.source_revision": plan.source_sha,
                                         "com.teamaot.jason.release-scope": plan.digest})
    original["State"]["Running"] = False
    host = object.__new__(t.TicketCoreReleaseHost)
    host.plan = plan
    host._held = True
    host.guard = SimpleNamespace(host_mutation_quiescent=lambda: True)
    ref = dict(approval_id="planapproval-"+"a"*32, plan_fingerprint="b"*64,
               step_index=0, claim_id="c"*64, owner_evidence_sha256="d"*64)
    host._retained = lambda current, claim: (current == plan and claim == ref) or pytest.fail("wrong original claim")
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
    owner = dict(lock_inode=e["owner_lock_inode"], container_id=candidate["Id"])
    host._loaded = lambda: (deepcopy(proof), deepcopy(owner))
    return SimpleNamespace(host=host, plan=plan, ref=ref, original=original, candidate=candidate,
                           containers=containers, proof=proof, owner=owner, commands=commands)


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
    def main(args):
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
