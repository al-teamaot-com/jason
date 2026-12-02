"""No production operations; prove exact receipt, topology, and routing rules."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import pytest

from tools import pmv4_e_engineering_manager_guard as g
from tools import release_manager_host_runner as runner
from tools import jason_self_heal_watchdog as wd


def receipt():
    return {"schema_version": "1.0", "action": g.ACTION, "status": "accepted",
            "candidate_sha": "a"*40, "rollback_sha": g.LKG,
            "scope_sha256": "b"*64, "approval_sha256": "c"*64,
            "stage_e_sha256": g.STAGE_E_SHA256, "parallel_result_sha256": g.PARALLEL_RESULT,
            "effective_policy_sha256": "d"*64, "guard_sha256": "e"*64,
            "unit_sha256": {x: "f"*64 for x in g.UNITS},
            "artifact_sha256": {x: pin or "f"*64 for x,pin in g.ARTIFACTS.items()},
            "accepted_at": datetime.now(timezone.utc).isoformat()}


def test_exact_receipt_only():
    r = receipt()
    assert g.validate_receipt(r) == r
    for field, bad in (("action", "other"), ("rollback_sha", "0"*40),
                       ("stage_e_sha256", "0"*64), ("parallel_result_sha256", "0"*64),
                       ("approval_sha256", ""), ("candidate_sha", g.LKG)):
        candidate = deepcopy(r); candidate[field] = bad
        with pytest.raises(g.Denied):
            g.validate_receipt(candidate)
    r["artifact_sha256"]["owner_approved_development_worker.py"] = "0"*64
    with pytest.raises(g.Denied):
        g.validate_receipt(r)


def topology():
    old = {x: {"LoadState": "not-found", "ActiveState": "inactive",
               "FragmentPath": "", "DropInPaths": "", "MainPID": "0"} for x in g.UNITS}
    new = {x: {"LoadState": "loaded", "FragmentPath": "/etc/systemd/system/"+x,
               "DropInPaths": "", "ActiveState": "active" if x in g.TIMERS else "inactive",
               "UnitFileState": "enabled" if x in g.TIMERS else "static",
               "User": "al", "Group": "al", "NoNewPrivileges": "yes", "PrivateTmp": "yes",
               "ProtectSystem": "strict", "ProtectHome": "read-only"} for x in g.UNITS}
    return old, new


def test_retired_old_and_exact_new_topology():
    old,new = topology()
    g.verify_topology(lambda n, user: (old if user else new)[n])
    for target, name, key, bad in (
        (old,g.TIMERS[0],"ActiveState","active"), (old,g.SERVICES[0],"LoadState","loaded"),
        (new,g.TIMERS[1],"UnitFileState","disabled"), (new,g.SERVICES[0],"User","root"),
        (new,g.SERVICES[1],"ProtectSystem","no"), (new,g.SERVICES[0],"DropInPaths","/unexpected"),
    ):
        before = target[name][key]; target[name][key] = bad
        with pytest.raises(g.Denied):
            g.verify_topology(lambda n, user: (old if user else new)[n])
        target[name][key] = before


def test_actual_service_context_required():
    for unit in g.SERVICES:
        g.verify_service_context("0::/system.slice/"+unit+"\n")
    for data in ("0::/user.slice/user-1000.slice/"+g.SERVICES[0],
                 "0::/system.slice/other.service", ""):
        with pytest.raises(g.Denied):
            g.verify_service_context(data)


def test_manifest_routes_only_accepted_timers_and_retains_names(monkeypatch):
    monkeypatch.setattr(runner, "pmv4_e_scheduling_mode", lambda: "replacement")
    monkeypatch.setattr(runner, "accepted_engineering_manager_routing",
                        lambda: {"system_timers": list(g.TIMERS)})
    calls = []
    required = set(runner.PMV4_E_USER_TIMERS + runner.SYSTEM_CONTROL_TIMERS + runner.PMV4_E_ROOT_TRIGGERS)
    def active(name, *, user):
        calls.append((name, user))
        if name in g.TIMERS: return not user
        return name in required
    monkeypatch.setattr(runner, "unit_active", active)
    out = runner.scheduled_control_alignment()
    assert all(out[x] == "active" for x in required)
    assert ("jason-pmv4-engineering.timer", False) not in calls
    assert ("jason-pmv4-engineering.timer", True) in calls
    assert ("jason-self-heal-watchdog.timer", False) in calls
    assert ("jason-self-heal-watchdog.timer", True) in calls
    monkeypatch.setattr(runner, "unit_active", lambda name,user: name in required)
    with pytest.raises(runner.ReleaseManagerError, match="retired user"):
        runner.scheduled_control_alignment()


def test_pipeline_successor_binds_complete_stage_inventory_and_predecessor():
    r = receipt()
    r.update(schema_version="1.1", action=g.PIPELINE_ACTION,
             predecessor_candidate_sha="1"*40, predecessor_receipt_sha256="2"*64,
             engineering_source_sha=g.PIPELINE_SOURCE_SHA,
             pipeline_artifact_sha256={name:"3"*64 for name in g.PIPELINE_ARTIFACTS})
    assert g.validate_receipt(r) == r
    for key,value in (
        ("action",g.ACTION), ("predecessor_candidate_sha",r["candidate_sha"]),
        ("predecessor_receipt_sha256","not-a-digest"),
        ("engineering_source_sha","0"*40), ("pipeline_artifact_sha256",{}),
    ):
        bad=deepcopy(r);bad[key]=value
        with pytest.raises(g.Denied):g.validate_receipt(bad)


def test_pipeline_unit_covers_exact_runtime_write_roots():
    from tools import pmv4_e_engineering_manager_relocation as m
    root=Path(__file__).resolve().parents[1]
    unit=(root/m.TARGET/m.SERVICE).read_text()
    line=next(x for x in unit.splitlines() if x.startswith("ReadWritePaths="))
    assert set(line.split("=",1)[1].split()) == set(g.PIPELINE_WRITES)
    assert "ProtectSystem=strict" in unit and "ProtectHome=read-only" in unit
    assert "/var/lib/jason/openclaw" not in g.PIPELINE_WRITES
    assert "/home/al/jason-worktrees" not in g.PIPELINE_WRITES


def test_closed_loop_receipt_requires_exact_resolver_pin_and_preserves_old_receipts():
    old = receipt()
    old.update(schema_version="1.1", action=g.PIPELINE_ACTION,
               predecessor_candidate_sha="1"*40, predecessor_receipt_sha256="2"*64,
               engineering_source_sha=g.PIPELINE_SOURCE_SHA,
               pipeline_artifact_sha256={name:"3"*64 for name in g.PIPELINE_ARTIFACTS})
    assert g.validate_receipt(old) == old
    new = deepcopy(old)
    new["predecessor_candidate_sha"] = g.CLOSED_LOOP_PREDECESSOR
    with pytest.raises(g.Denied):
        g.validate_receipt(new)
    new["pipeline_artifact_sha256"]["issue_resolution_engine.py"] = "4"*64
    assert g.validate_receipt(new) == new
    for name in ("foreign.py", "jason_self_heal_watchdog.py"):
        bad = deepcopy(new)
        bad["pipeline_artifact_sha256"][name] = "5"*64
        with pytest.raises(g.Denied):
            g.validate_receipt(bad)
    bad = deepcopy(old)
    bad["pipeline_artifact_sha256"]["issue_resolution_engine.py"] = "4"*64
    with pytest.raises(g.Denied):
        g.validate_receipt(bad)


def test_breaker_custody_successor_keeps_the_complete_closed_loop_inventory():
    row = receipt()
    row.update(schema_version="1.1", action=g.PIPELINE_ACTION,
               predecessor_candidate_sha=g.BREAKER_CUSTODY_PREDECESSOR,
               predecessor_receipt_sha256="2"*64,
               engineering_source_sha=g.PIPELINE_SOURCE_SHA,
               pipeline_artifact_sha256={name:"3"*64 for name in g.CLOSED_LOOP_PIPELINE_ARTIFACTS})
    assert g.validate_receipt(row) == row
    for name in ("issue_resolution_engine.py", "release_breaker_recovery_manager.py"):
        bad = deepcopy(row)
        del bad["pipeline_artifact_sha256"][name]
        with pytest.raises(g.Denied):
            g.validate_receipt(bad)

def test_watchdog_diagnostic_admission_never_asserts_failed_peer_healthy():
    old,new = topology()
    query=lambda n,user:(old if user else new)[n]
    peer=g.SERVICES[0]
    new[peer].update(ActiveState="failed",MainPID="0")
    # Ordinary status and engineering retain exact fail-closed semantics.
    with pytest.raises(g.Denied,match="NOT_OPERATIONAL"):
        g.verify_topology(query)
    assert g.verify_topology(query,diagnostic_watchdog=True)==peer
    for key,bad in (("MainPID","123"),("ProtectSystem","no"),
                    ("User","root"),("DropInPaths","/foreign")):
        before=new[peer].get(key);new[peer][key]=bad
        with pytest.raises(g.Denied):
            g.verify_topology(query,diagnostic_watchdog=True)
        new[peer][key]=before
    new[g.SERVICES[1]].update(ActiveState="failed",MainPID="0")
    with pytest.raises(g.Denied):
        g.verify_topology(query,diagnostic_watchdog=True)

def test_failed_manager_attestation_requires_both_quiescent_exact_units():
    old,new=topology()
    query=lambda n,user:(old if user else new)[n]
    for service in g.SERVICES:
        new[service].update(ActiveState="failed",MainPID="0")
    assert g.verify_topology(query,attest_failed_pair=True)==tuple(sorted(g.SERVICES))
    with pytest.raises(g.Denied):
        g.verify_topology(query)
    for key,value in (("MainPID","123"),("DropInPaths","/unknown"),("ProtectHome","no"),("ActiveState","inactive")):
        prior=new[g.SERVICES[0]][key]
        new[g.SERVICES[0]][key]=value
        with pytest.raises(g.Denied):
            g.verify_topology(query,attest_failed_pair=True)
        new[g.SERVICES[0]][key]=prior


def test_local_reasoning_worker_pin_only_changes_for_exact_new_successor():
    r=receipt()
    r.update(schema_version="1.1",action=g.PIPELINE_ACTION,
             predecessor_candidate_sha=g.WATCHDOG_RECOVERY_PREDECESSOR,
             predecessor_receipt_sha256="2"*64,engineering_source_sha=g.PIPELINE_SOURCE_SHA,
             pipeline_artifact_sha256={name:"3"*64 for name in g.CLOSED_LOOP_PIPELINE_ARTIFACTS})
    r["artifact_sha256"]["owner_approved_development_worker.py"]=g.LOCAL_REASONING_OWNER_WORKER_SHA256
    assert g.validate_receipt(r)==r
    wrong=deepcopy(r);wrong["artifact_sha256"]["owner_approved_development_worker.py"]=g.ARTIFACTS["owner_approved_development_worker.py"]
    with pytest.raises(g.Denied):g.validate_receipt(wrong)
    wrong=deepcopy(r);wrong["predecessor_candidate_sha"]=g.BREAKER_CUSTODY_PREDECESSOR
    with pytest.raises(g.Denied):g.validate_receipt(wrong)


def test_normal_manager_receipt_preserves_prior_worker_pins():
    old=receipt()
    old.update(schema_version="1.1",action=g.PIPELINE_ACTION,
               predecessor_candidate_sha=g.WATCHDOG_RECOVERY_PREDECESSOR,
               predecessor_receipt_sha256="2"*64,engineering_source_sha=g.PIPELINE_SOURCE_SHA,
               pipeline_artifact_sha256={name:"3"*64 for name in g.CLOSED_LOOP_PIPELINE_ARTIFACTS})
    old["artifact_sha256"]["owner_approved_development_worker.py"]=g.LOCAL_REASONING_OWNER_WORKER_SHA256
    assert g.validate_receipt(old)==old
    normal=deepcopy(old)
    normal["predecessor_candidate_sha"]=g.NORMAL_MANAGER_PREDECESSOR
    normal["artifact_sha256"]["owner_approved_development_worker.py"]=g.NORMAL_MANAGER_OWNER_WORKER_SHA256
    assert g.validate_receipt(normal)==normal
    from hashlib import sha256
    from tools import owner_approved_development_worker as worker
    post=deepcopy(normal)
    post["predecessor_candidate_sha"]=g.POST_RETIREMENT_MANAGER_PREDECESSOR
    post["artifact_sha256"]["owner_approved_development_worker.py"]=g.POST_RETIREMENT_OWNER_WORKER_SHA256
    assert g.validate_receipt(post)==post
    assert sha256(Path(worker.__file__).read_bytes()).hexdigest()==g.POST_RETIREMENT_OWNER_WORKER_SHA256
    for prior_pin in (g.NORMAL_MANAGER_OWNER_WORKER_SHA256,g.LOCAL_REASONING_OWNER_WORKER_SHA256,"0"*64):
        rejected=deepcopy(post)
        rejected["artifact_sha256"]["owner_approved_development_worker.py"]=prior_pin
        with pytest.raises(g.Denied):
            g.validate_receipt(rejected)
    rejected=deepcopy(normal)
    rejected["artifact_sha256"]["owner_approved_development_worker.py"]=g.POST_RETIREMENT_OWNER_WORKER_SHA256
    with pytest.raises(g.Denied):
        g.validate_receipt(rejected)
    native=Path(__file__).resolve().parents[1]/"tools/pmv4_host_release_guard.py"
    assert worker.NATIVE_HEALTH_GUARD_SHA256==sha256(native.read_bytes()).hexdigest()
    assert str(worker.NATIVE_HEALTH_GUARD)=="/usr/local/lib/jason/scoped-backport/tools/pmv4_host_release_guard.py"
    for pin in (g.LOCAL_REASONING_OWNER_WORKER_SHA256,"0"*64):
        bad=deepcopy(normal)
        bad["artifact_sha256"]["owner_approved_development_worker.py"]=pin
        with pytest.raises(g.Denied):
            g.validate_receipt(bad)


def retirement_receipt(original, original_bytes):
    from hashlib import sha256
    return {
        "schema_version": "1.0", "action": g.RETIREMENT_ACTION,
        "state": "accepted", "candidate_sha": "2"*40,
        "predecessor_candidate_sha": original["candidate_sha"],
        "predecessor_receipt_sha256": sha256(original_bytes).hexdigest(),
        "scope_sha256": "3"*64, "approval_sha256": "4"*64,
        "effective_policy_sha256": "5"*64, "guard_sha256": "6"*64,
        "unit_sha256": {name: "7"*64 for name in g.RETAINED},
        "artifact_sha256": dict(original["artifact_sha256"]),
        "accepted_at": datetime.now(timezone.utc).isoformat(),
    }


def test_watchdog_only_retirement_requires_exact_prior_receipt_and_owner_scope():
    import json
    original=receipt()
    raw=json.dumps(original, sort_keys=True).encode()
    proof=retirement_receipt(original,raw)
    assert g.validate_retirement_receipt(proof,original,raw) == proof
    for key,bad in (("schema_version","0"),("action",g.ACTION),
                    ("state","approved"),("candidate_sha",original["candidate_sha"]),
                    ("predecessor_receipt_sha256","0"*64),
                    ("scope_sha256","0"),("guard_sha256",None),
                    ("accepted_at","2999-01-01T00:00:00+00:00")):
        altered=deepcopy(proof);altered[key]=bad
        with pytest.raises(g.Denied):
            g.validate_retirement_receipt(altered,original,raw)
    altered=deepcopy(proof)
    altered["unit_sha256"][g.RETIRED[0]]="7"*64
    with pytest.raises(g.Denied,match="RETIREMENT_OWNER_SCOPE_AND_HISTORY"):
        g.validate_retirement_receipt(altered,original,raw)
    altered=deepcopy(proof)
    altered["artifact_sha256"]["owner_approved_development_worker.py"]="0"*64
    with pytest.raises(g.Denied,match="RETIREMENT_UNRELATED_ARTIFACT_CHANGED"):
        g.validate_retirement_receipt(altered,original,raw)
    with pytest.raises(g.Denied,match="RETIREMENT_OWNER_SCOPE_AND_HISTORY"):
        g.validate_retirement_receipt(proof,original,raw+b"tampered")


def test_watchdog_only_retirement_keeps_runtime_service_security_and_rejects_reactivation():
    old,new=topology()
    for name in g.RETIRED:
        new[name]={"LoadState":"not-found","ActiveState":"inactive",
                   "FragmentPath":"","DropInPaths":"","MainPID":"0"}
    assert g.verify_topology(lambda name,user:(old if user else new)[name],retired=True) is None
    for source,name,key,bad in (
        (new,g.RETIRED[0],"LoadState","loaded"),
        (new,g.RETIRED[1],"ActiveState","active"),
        (new,g.RETAINED[0],"UnitFileState","disabled"),
        (new,g.RETAINED[1],"NoNewPrivileges","no"),
        (old,g.RETIRED[0],"LoadState","loaded"),
    ):
        before=source[name][key];source[name][key]=bad
        with pytest.raises(g.Denied):
            g.verify_topology(lambda n,user:(old if user else new)[n],retired=True)
        source[name][key]=before
    with pytest.raises(g.Denied,match="RETIRED_ENGINEERING_RECOVERY_NOT_ADMITTED"):
        g.verify_topology(lambda n,user:(old if user else new)[n],retired=True,
                          attest_failed_pair=True)
    with pytest.raises(g.Denied,match="SYSTEM_UNIT_NOT_EXACT"):
        g.verify_topology(lambda n,user:(old if user else new)[n])


def test_retirement_marker_is_fail_closed_and_not_a_self_authorizing_source_file(
        tmp_path,monkeypatch):
    import json
    original=receipt()
    raw=json.dumps(original,sort_keys=True).encode()
    p=tmp_path/"retirement.json"
    p.write_text(json.dumps(retirement_receipt(original,raw)))
    monkeypatch.setattr(g,"RETIREMENT",p)
    # A readable source/user-created JSON cannot create a trusted UID0 receipt.
    with pytest.raises(g.Denied,match="FILE_CUSTODY"):
        g.accepted_retirement(original,raw)
    p.unlink()
    assert g.accepted_retirement(original,raw) is None


def manager_refresh_receipt(retirement, raw):
    from hashlib import sha256
    return {
        "schema_version": "1.0",
        "action": g.MANAGER_REFRESH_ACTION,
        "state": "accepted",
        "candidate_sha": "4"*40,
        "retirement_candidate_sha": retirement["candidate_sha"],
        "retirement_receipt_sha256": sha256(raw).hexdigest(),
        "scope_sha256": "5"*64,
        "approval_sha256": "6"*64,
        "guard_sha256": "7"*64,
        "runner_sha256": "8"*64,
        "previous_runner_sha256":retirement["artifact_sha256"]["release_manager_host_runner.py"],
        "client_sha256": "9"*64,
        "previous_client_sha256":retirement["artifact_sha256"]["pmv4_e_engineering_manager_client.py"],
        "owner_oid": "d71192cf-87e3-40ac-b8a5-9006c8126644",
        "accepted_at": datetime.now(timezone.utc).isoformat(),
        "rollback_authorized":True,
        "provider_writes":False,
        "production_authority":False,
    }


def test_retired_manager_refresh_is_separate_owner_scope_with_immutable_predecessor():
    import json
    from hashlib import sha256
    original=receipt()
    original_raw=json.dumps(original,sort_keys=True).encode()
    retired=retirement_receipt(original,original_raw)
    retired_raw=json.dumps(retired,sort_keys=True).encode()
    successor=manager_refresh_receipt(retired,retired_raw)
    assert g.validate_manager_refresh(successor,retired,retired_raw)==successor
    assert retired["artifact_sha256"]["release_manager_host_runner.py"] == original["artifact_sha256"]["release_manager_host_runner.py"]
    assert successor["retirement_receipt_sha256"]==sha256(retired_raw).hexdigest()
    for key,bad in (
        ("action","REUSE-OLD-APPROVAL"),
        ("state","pending"),
        ("candidate_sha",retired["candidate_sha"]),
        ("retirement_candidate_sha","a"*40),
        ("retirement_receipt_sha256","0"*64),
        ("previous_runner_sha256","0"*64),
        ("previous_client_sha256","0"*64),
        ("client_sha256",successor["previous_client_sha256"]),
        ("owner_oid",""),
        ("scope_sha256","0"),
        ("guard_sha256",""),
        ("runner_sha256",successor["previous_runner_sha256"]),
        ("rollback_authorized",False),
        ("provider_writes",True),
        ("production_authority",True),
        ("accepted_at","2999-01-01T00:00:00+00:00"),
    ):
        changed=deepcopy(successor)
        changed[key]=bad
        with pytest.raises(g.Denied):
            g.validate_manager_refresh(changed,retired,retired_raw)
    with pytest.raises(g.Denied,match="OWNER_SCOPE"):
        g.validate_manager_refresh(successor,retired,retired_raw+b"foreign")
    bad=deepcopy(successor)
    bad["arbitrary_unit_reactivation"]="enabled"
    with pytest.raises(g.Denied):
        g.validate_manager_refresh(bad,retired,retired_raw)


def test_retired_manager_refresh_marker_cannot_be_forged_by_operator(tmp_path,monkeypatch):
    import json
    original=receipt()
    original_raw=json.dumps(original,sort_keys=True).encode()
    retired=retirement_receipt(original,original_raw)
    raw=json.dumps(retired,sort_keys=True).encode()
    p=tmp_path/"refresh.json"
    p.write_text(json.dumps(manager_refresh_receipt(retired,raw)))
    monkeypatch.setattr(g,"MANAGER_REFRESH",p)
    # Keep this forged-receipt test hermetic. The real server may already
    # contain a Root-owned accepted-controller history directory.
    advances=tmp_path/"advances"
    monkeypatch.setattr(g,"MANAGER_ADVANCES",advances)
    with pytest.raises(g.Denied,match="FILE_CUSTODY"):
        g.accepted_manager_refresh(retired,raw)
    p.unlink()
    assert g.accepted_manager_refresh(retired,raw) is None
    advances.mkdir()
    with pytest.raises(g.Denied,match="ADVANCE_WITHOUT_PREDECESSOR"):
        g.accepted_manager_refresh(retired,raw)
