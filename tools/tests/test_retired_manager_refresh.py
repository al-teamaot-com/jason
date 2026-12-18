"""Provider-free post-retirement native maintenance contract tests."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime,timezone
from hashlib import sha256
import json
import pytest
from tools import pmv4_e_engineering_manager_install as n
from tools import pmv4_e_engineering_manager_guard as g

def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":")).encode()

def fixture(monkeypatch):
    obj=n.RetiredManagerRefresh.__new__(n.RetiredManagerRefresh)
    obj.candidate="8"*40
    obj.release=n.ROOT/"releases"/obj.candidate/"tools"
    obj.refresh_target=obj.release/"release_manager_host_runner.py"
    obj.refresh_client_target=obj.release/n.CLIENT
    obj.directory=n.STATE/("refresh-"+obj.candidate)
    obj.before=obj.after=obj.scope=obj.approval_bytes=obj.receipt_bytes=None
    old_runner=b"original signed runner\n"
    old_client=b"original signed manager client\n"
    old_guard=b"original signed guard\n"
    old_host=b"original signed host\n"
    old_pin=sha256(old_runner).hexdigest()
    old_client_pin=sha256(old_client).hexdigest()
    host_pin=sha256(old_host).hexdigest()
    policy=canonical({"schema_version":"3.0","per_release_review_required":True,
        "source_sha":"a"*40,"file_sha256":{"host":host_pin}})
    snapshots={
        n.ROOT/"manager_guard.py":n.image(old_guard,0,0o444),
        n.COORDINATED_HOST:n.image(old_host,0,0o444),
        n.COORDINATED_POLICY:n.image(policy,0,0o600),
        n.LIB/"release_manager_host_runner.py":n.image(old_runner,1000,0o755),
        n.LIB/n.CLIENT:n.image(old_client,1000,0o600),
        obj.refresh_target:None,
        obj.refresh_client_target:None,
    }
    predecessor={"candidate_sha":"b"*40,
       "artifact_sha256":{"release_manager_host_runner.py":old_pin,
                          n.CLIENT:old_client_pin},
       "guard_sha256":sha256(old_guard).hexdigest()}
    retired={"candidate_sha":"c"*40,
       "artifact_sha256":{"release_manager_host_runner.py":old_pin,
                          n.CLIENT:old_client_pin},
       "guard_sha256":sha256(old_guard).hexdigest()}
    records={
        n.RECEIPT:canonical(predecessor),
        n.RETIRE_RECEIPT:canonical(retired),
        n.ROOT/"manager_guard.py":old_guard,
        n.ROOT/"releases"/retired["candidate_sha"]/"tools"/
          "release_manager_host_runner.py":old_runner,
        n.ROOT/"releases"/retired["candidate_sha"]/"tools"/n.CLIENT:old_client,
    }
    owner="d71192cf-87e3-40ac-b8a5-9006c8126644"
    obj.code={
       "tools/release_manager_host_runner.py":b"new signed runner\n",
       "tools/"+n.CLIENT:b"new signed client\n",
       "tools/pmv4_e_engineering_manager_guard.py":b"new signed guard\n",
       "tools/scoped_backport_coordinated_host.py":b"new signed host\n",
       n.OWNER_PROFILE_SOURCE:canonical({"microsoft_admin_object_id":"f"*36}),
    }
    obj.p={"read":lambda path,uid,mode=None:records[path],
           "rename_noreplace":lambda *args:None}
    obj.n={"locks":lambda:nullcontext(),"owner":lambda scope:owner}
    obj.g={"validate_receipt":lambda r:r,
           "validate_retirement_receipt":lambda r,p,raw:r,
           "validate_manager_refresh":g.validate_manager_refresh}
    monkeypatch.setattr(n.os.path,"lexists",lambda path:False)
    monkeypatch.setattr(n,"snapshot",lambda path:
       n.image(b"owner pause",1000,0o600) if path==n.PAUSE else snapshots.get(path))
    monkeypatch.setattr(obj,"manager_proof",lambda:{
       "status":"verified_system_manager","engineering_retired":True,
       "operational_ready":True,"system_timers":[n.TIMERS[1]],
       "production_authority":False,"candidate_sha":retired["candidate_sha"],
       "artifact_sources":{
          "release_manager_host_runner.py":{"sha256":old_pin},
          n.CLIENT:{"sha256":old_client_pin},
          "jason_self_heal_watchdog.py":{"sha256":"e"*64},
       },
    })
    monkeypatch.setattr(obj,"control_timers",lambda:None)
    monkeypatch.setattr(obj,"coordinated_release_proof",lambda:{
       "schema_version":"3.0","source_sha":"a"*40})
    monkeypatch.setattr(obj,"retirement_protected_health",lambda **kwargs:{"status":"healthy"})
    monkeypatch.setattr(obj,"required_owner_oid",lambda:owner)
    return obj,snapshots,records,owner

def test_controller_refresh_does_not_require_retired_engineering_worker_modules():
    from pathlib import Path
    reviewed_guard=(Path(__file__).resolve().parents[2]/
                    "tools/pmv4_e_engineering_manager_guard.py").read_bytes()
    obj=n.RetiredManagerRefresh("8"*40,{}, {},
                               {"tools/pmv4_e_engineering_manager_guard.py":reviewed_guard})
    assert obj.candidate=="8"*40
    assert obj.refresh_target.parent==obj.refresh_client_target.parent
    assert "validate_manager_refresh" in obj.g
    assert not hasattr(obj,"m")
    assert not hasattr(obj,"t")


def test_only_exact_root_host_pin_and_signed_controller_change(monkeypatch):
    obj,fs,records,owner=fixture(monkeypatch)
    scope=obj.inspect_refresh()
    assert scope["required_owner_oid"]==owner
    assert scope["action"]==n.RETIRED_MANAGER_REFRESH_ACTION
    assert scope["retirement_candidate_sha"]=="c"*40
    assert scope["provider_writes"] is False
    assert scope["container_restarts_allowed"] is False
    assert scope["freeze_or_hold_change"] is False
    assert scope["preserve_retired_units"]==list(n.RETIRED_UNITS)
    assert scope["preserve_watchdog_units"]==list(n.WATCHDOG_UNITS)
    before=json.loads(obj.before[n.COORDINATED_POLICY][0])
    after=json.loads(obj.after[n.COORDINATED_POLICY][0])
    assert {k:v for k,v in before.items() if k!="file_sha256"}=={
       k:v for k,v in after.items() if k!="file_sha256"}
    assert {k:v for k,v in before["file_sha256"].items() if k!="host"}=={
       k:v for k,v in after["file_sha256"].items() if k!="host"}
    assert after["file_sha256"]["host"]==sha256(
       obj.code["tools/scoped_backport_coordinated_host.py"]).hexdigest()
    assert obj.before[obj.refresh_target] is None
    assert obj.before[obj.refresh_client_target] is None
    assert obj.after[obj.refresh_target][0]==obj.after[
       n.LIB/"release_manager_host_runner.py"][0]
    assert obj.after[obj.refresh_client_target][0]==obj.after[n.LIB/n.CLIENT][0]
    obj.approval_bytes=b"sealed owner record"
    row=json.loads(obj.receipt_from_approval(
       datetime.now(timezone.utc).isoformat(),owner,sha256(canonical(scope)).hexdigest()))
    assert row["owner_oid"]==owner
    assert row["guard_sha256"]==scope["new_guard_sha256"]
    assert row["client_sha256"]==scope["new_client_sha256"]

@pytest.mark.parametrize("fault",[
   "runner","root_host_pin","root_guard","occupied","retirement","historical",
])
def test_foreign_source_or_predecessor_denied(monkeypatch,fault):
    obj,fs,records,owner=fixture(monkeypatch)
    if fault=="runner":
        fs[n.LIB/"release_manager_host_runner.py"]=n.image(b"foreign",1000,0o755)
    elif fault=="client":
        fs[n.LIB/n.CLIENT]=n.image(b"foreign client",1000,0o600)
    elif fault=="root_host_pin":
        bad=json.loads(fs[n.COORDINATED_POLICY][0])
        bad["file_sha256"]["host"]="f"*64
        fs[n.COORDINATED_POLICY]=n.image(canonical(bad),0,0o600)
    elif fault=="root_guard":
        records[n.ROOT/"manager_guard.py"]=b"foreign guard"
    elif fault=="occupied":
        monkeypatch.setattr(n.os.path,"lexists",lambda path:path==obj.release.parent)
    elif fault=="retirement":
        del records[n.RETIRE_RECEIPT]
    else:
        for path in records:
            if path.name=="release_manager_host_runner.py":
                records[path]=b"foreign signed history"
    with pytest.raises((PermissionError,KeyError)):
        obj.inspect_refresh()

def test_wrong_owner_denied_before_effect(monkeypatch):
    obj,fs,records,owner=fixture(monkeypatch)
    plan=obj.inspect_refresh()
    obj.n["owner"]=lambda scope:"1"*36
    monkeypatch.setattr(n,"replace_exact",lambda *args:
        pytest.fail("UNAUTHORIZED_MUTATION"))
    with pytest.raises(PermissionError,match="LICENSED_OWNER"):
        obj.apply_refresh(plan,n.digest(n.canon(plan)))
    assert all(fs[k]==v for k,v in obj.before.items())

def test_changed_source_denied_after_authenticated_owner(monkeypatch):
    obj,fs,records,owner=fixture(monkeypatch)
    plan=obj.inspect_refresh()
    monkeypatch.setattr(n,"source_review",lambda *args,**kwargs:{})
    with pytest.raises(PermissionError,match="SOURCE_CHANGED_AFTER_OWNER"):
        obj.apply_refresh(plan,n.digest(n.canon(plan)))
    assert all(fs[k]==v for k,v in obj.before.items())

def test_exact_rollback_and_foreign_rollback_denied(monkeypatch):
    obj,fs,records,owner=fixture(monkeypatch)
    obj.inspect_refresh()
    obj.receipt_bytes=b"sealed successor receipt"
    fs.update(obj.after)
    fs[n.RETIRED_MANAGER_REFRESH]=n.image(obj.receipt_bytes,0,0o444)
    def replace(path,before,after,rename):
        assert fs.get(path)==before
        fs[path]=after
    monkeypatch.setattr(n,"replace_exact",replace)
    obj.restore_images()
    assert all(fs[k]==v for k,v in obj.before.items())
    assert fs[n.RETIRED_MANAGER_REFRESH] is None
    fs[n.COORDINATED_HOST]=n.image(b"foreign root",0,0o444)
    with pytest.raises(PermissionError,match="FOREIGN_ROLLBACK_FILE"):
        obj.restore_images()


def test_independent_coordinated_root_reader_binds_successor_and_preserves_watchdog(monkeypatch):
    from types import SimpleNamespace
    from tools import scoped_backport_coordinated_host as host
    old_sha="1"*40
    retired_sha="2"*40
    next_sha="3"*40
    original_watchdog=b"historical unmodified watchdog"
    owner_worker=b"original unmodified owner worker"
    old_guard=b"retired guard"
    new_guard=b"reviewed successor guard"
    old_runner=b"previous pinned runner"
    new_runner=b"reviewed controller"
    root_receipt={
        "candidate_sha":old_sha,
        "artifact_sha256":{"jason_self_heal_watchdog.py":sha256(original_watchdog).hexdigest()},
    }
    root_raw=canonical(root_receipt)
    retirement={
        "action":"RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG",
        "state":"accepted","candidate_sha":retired_sha,
        "predecessor_candidate_sha":old_sha,
        "predecessor_receipt_sha256":sha256(root_raw).hexdigest(),
        "guard_sha256":sha256(old_guard).hexdigest(),
        "artifact_sha256":{
           "jason_self_heal_watchdog.py":sha256(original_watchdog).hexdigest(),
           "owner_approved_development_worker.py":sha256(owner_worker).hexdigest(),
           "release_manager_host_runner.py":sha256(old_runner).hexdigest(),
        },
    }
    retired_raw=canonical(retirement)
    successor={
        "schema_version":"1.0",
        "action":"MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER",
        "state":"accepted","candidate_sha":next_sha,
        "retirement_candidate_sha":retired_sha,
        "retirement_receipt_sha256":sha256(retired_raw).hexdigest(),
        "previous_runner_sha256":sha256(old_runner).hexdigest(),
        "guard_sha256":sha256(new_guard).hexdigest(),
        "runner_sha256":sha256(new_runner).hexdigest(),
        "rollback_authorized":True,
        "provider_writes":False,"production_authority":False,
    }
    expected_root=host.MANAGER_ROOT/"releases"/retired_sha/"tools"
    legacy=host.MANAGER_ROOT/"releases"/old_sha/"tools"
    refresh_path=host.MANAGER_RECEIPT.with_name(
       "release-manager-controller-successor-accepted.json")
    files={
       host.MANAGER_RECEIPT:root_raw,
       host.MANAGER_RETIREMENT:retired_raw,
       refresh_path:canonical(successor),
       host.MANAGER_GUARD:new_guard,
       expected_root/"jason_self_heal_watchdog.py":original_watchdog,
       expected_root/"owner_approved_development_worker.py":owner_worker,
       legacy/"jason_self_heal_watchdog.py":original_watchdog,
    }
    status={
        "status":"verified_system_manager",
        "candidate_sha":retired_sha,
        "operational_ready":True,"production_authority":False,
        "engineering_retired":True,
        "system_timers":["jason-self-heal-watchdog.timer"],
        "controller_successor_sha":next_sha,
        "artifact_sources":{
            "jason_self_heal_watchdog.py":{
                "source":str(expected_root/"jason_self_heal_watchdog.py"),
                "sha256":sha256(original_watchdog).hexdigest()},
            "owner_approved_development_worker.py":{
                "source":str(expected_root/"owner_approved_development_worker.py"),
                "sha256":sha256(owner_worker).hexdigest()},
            "release_manager_host_runner.py":{"sha256":sha256(new_runner).hexdigest()},
        },
    }
    def trusted(path,*args,**kwargs):
        if path not in files:
            raise FileNotFoundError(str(path))
        return files[path]
    monkeypatch.setattr(host,"trusted_bytes",trusted)
    monkeypatch.setattr(host,"run",lambda *args,**kwargs:
       SimpleNamespace(stdout=canonical(status)))
    # This synthetic v1 refresh has NO manager-advance directory. Never let
    # a unit fixture discover the host's real accepted Root advance receipts:
    # those belong to the separately covered v2 advance/chain tests.
    original_lexists = host.os.path.lexists
    advance_root = host.MANAGER_RECEIPT.with_name(
        "release-manager-controller-advances")
    monkeypatch.setattr(host.os.path, "lexists", lambda path:
        False if type(advance_root)(path) == advance_root
        else original_lexists(path))
    verified=host.verified_manager_artifacts()
    assert verified["jason_self_heal_watchdog.py"]==(
       legacy/"jason_self_heal_watchdog.py",sha256(original_watchdog).hexdigest())
    assert verified["owner_approved_development_worker.py"]==(
       expected_root/"owner_approved_development_worker.py",
       sha256(owner_worker).hexdigest())
    status["artifact_sources"]["release_manager_host_runner.py"]["sha256"]="f"*64
    with pytest.raises(PermissionError,match="REFRESH_READBACK_CHANGED"):
        host.verified_manager_artifacts()
    status["artifact_sources"]["release_manager_host_runner.py"]["sha256"]=sha256(new_runner).hexdigest()
    status["controller_successor_sha"]=retired_sha
    with pytest.raises(PermissionError,match="REFRESH_READBACK_CHANGED"):
        host.verified_manager_artifacts()
    status["controller_successor_sha"]=next_sha
    successor["retirement_receipt_sha256"]="f"*64
    files[refresh_path]=canonical(successor)
    with pytest.raises(PermissionError,match="REFRESH_PROOF_DENIED"):
        host.verified_manager_artifacts()


def test_live_manager_client_accepts_only_two_pinned_successor_artifacts(
        monkeypatch,tmp_path):
    from pathlib import Path
    from types import SimpleNamespace
    import stat
    from tools import pmv4_e_engineering_manager_client as client
    root=tmp_path/"manager"
    root.mkdir()
    trusted=root/"manager_guard.py"
    trusted.write_text("# guard")
    receipt=tmp_path/"receipt.json"
    receipt.write_text("{}")
    monkeypatch.setattr(client,"GUARD",trusted)
    monkeypatch.setattr(client,"RECEIPT",receipt)
    original=Path.lstat
    def root_metadata(path):
        if path==trusted:
            return SimpleNamespace(st_mode=stat.S_IFREG|0o444,
                 st_uid=0,st_gid=0,st_nlink=1)
        if path==trusted.parent:
            return SimpleNamespace(st_mode=stat.S_IFDIR|0o755,
                 st_uid=0,st_gid=0,st_nlink=2)
        return original(path)
    monkeypatch.setattr(Path,"lstat",root_metadata)
    candidate="a"*40
    successor="b"*40
    original_root=root/"releases"/candidate/"tools"
    newer_root=root/"releases"/successor/"tools"
    refreshed={"release_manager_host_runner.py",client.__name__.split(".")[-1]+".py"}
    assert refreshed<=client.ARTIFACTS
    state={
        "status":"verified_system_manager",
        "system_timers":client.WATCHDOG_TIMERS,
        "engineering_retired":True,
        "production_authority":False,
        "candidate_sha":candidate,
        "rollback_sha":"c"*40,
        "controller_successor_sha":successor,
        "artifact_sources":{
          name:{"source":str((newer_root if name in refreshed else original_root)/name),
                "sha256":"d"*64} for name in client.ARTIFACTS},
    }
    monkeypatch.setattr(client.subprocess,"run",lambda *args,**kwargs:
       SimpleNamespace(returncode=0,stdout=json.dumps(state)))
    assert client.read_routing()==state
    for bad_name in refreshed:
        current=state["artifact_sources"][bad_name]["source"]
        state["artifact_sources"][bad_name]["source"]=str(original_root/bad_name)
        with pytest.raises(PermissionError,match="ARTIFACT_PROOF_INVALID"):
            client.read_routing()
        state["artifact_sources"][bad_name]["source"]=current
    state["controller_successor_sha"]=candidate
    with pytest.raises(PermissionError,match="UNTRUSTED_REFRESH_SOURCE"):
        client.read_routing()
    state["controller_successor_sha"]=successor
    state["artifact_sources"]["owner_approved_development_worker.py"]={
        "source":str(newer_root/"owner_approved_development_worker.py"),
        "sha256":"d"*64}
    with pytest.raises(PermissionError,match="ARTIFACT_PROOF_INVALID"):
        client.read_routing()


def test_root_host_fingerprint_only_projects_signed_retired_timer(monkeypatch):
    from types import SimpleNamespace
    obj,fs,records,owner=fixture(monkeypatch)

    class CapturedScript(Exception):
        pass

    def intercept(args,timeout=90):
        assert args[0:4] == ["/usr/bin/python3", "-I", "-B", "-c"]
        raise CapturedScript(args[-1])

    monkeypatch.setattr(obj, "command", intercept)
    monkeypatch.setattr(
        obj,"retirement_protected_health",
        n.EngineeringRetirement.retirement_protected_health.__get__(obj))
    # Existing ordinary retirement/host checks must keep strict immutability.
    with pytest.raises(CapturedScript) as legacy:
        obj.retirement_protected_health()
    assert "t.verify_immutable_lkg_fingerprint(l,v);" in str(legacy.value)
    assert "projected['scheduled_control_units']" not in str(legacy.value)

    # New exact controller maintenance may project only an independently
    # accepted removal, with Root's original signed LKG record unmodified.
    with pytest.raises(CapturedScript) as result:
        obj.retirement_protected_health(signed_retired_watchdog_only=True)
    command=str(result.value)
    snippet=command[command.index("old=l['scheduled_control_units'];"):
                    command.index("print(json.dumps(")]
    expected_timer="jason-pmv4-engineering.timer"
    old={expected_timer:"active","jason-self-heal-watchdog.timer":"active",
         "jason-release-approval-only.timer":"active"}
    projected={k:v for k,v in old.items() if k!=expected_timer}
    checked=[]
    t=SimpleNamespace(verify_immutable_lkg_fingerprint=lambda l,v:
        checked.append((l["scheduled_control_units"],v["scheduled_control_units"])))

    def evaluate(current, historical=None):
        l={"scheduled_control_units":dict(old if historical is None else historical)}
        v={"scheduled_control_units":dict(current)}
        exec(snippet,{"l":l,"v":v,"t":t})
        return l

    observed=evaluate(projected)
    assert observed["scheduled_control_units"]==old
    assert checked[-1]==(projected,projected)
    for wrong in (
        {**projected,expected_timer:"inactive"},
        {**projected,"jason-other.timer":"active"},
        {"jason-self-heal-watchdog.timer":"active"},
        {"jason-self-heal-watchdog.timer":"disabled",
         "jason-release-approval-only.timer":"active"},
    ):
        with pytest.raises(AssertionError):
            evaluate(wrong)
    with pytest.raises(AssertionError):
        evaluate(projected,{k:v for k,v in old.items() if k!=expected_timer})

    # Even a correct single-timer delta cannot be used unless the installed
    # Root guard proves retired topology before executing the host script.
    monkeypatch.setattr(obj,"manager_proof",lambda:{"engineering_retired":False})
    with pytest.raises(PermissionError,match="SIGNED_MANAGER_REQUIRED"):
        obj.retirement_protected_health(signed_retired_watchdog_only=True)


def _retired_pause_preflight_fixture(monkeypatch):
    """Reviewed profile binds an absent pause to unchanged Root/Owner evidence."""
    from pathlib import Path
    pause = canonical({
        "schema_version": "1.0", "status": "paused_by_owner",
        "scope": {"action": "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE",
                  "owner_identity": "verified_licensed_jason_owner"},
        "scope_sha256": "a" * 64,
        "recovery": "Only the exact matching Owner pause receipt may be removed after coordinated Teams completion",
    })
    root = canonical({"state": "accepted"})
    digest_pause = sha256(pause).hexdigest()
    escrow = n.PAUSE.parent / "owner-pause-retired" / (digest_pause + ".json")
    retirement_path = escrow.with_suffix(".retirement-receipt.json")
    release = "release-0b7a3a2b2b68c56a"
    receipt = {
        "action": "RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION",
        "original_sha256": digest_pause, "pause_scope_sha256": "a" * 64,
        "original_pause_path": str(n.PAUSE),
        "preserved_original_path": str(escrow),
        "accepted_root_engineering_retirement_sha256": sha256(root).hexdigest(),
        "root_release_status": "verified_component_release",
        "completion_release_id": release,
        "root_retirement_altered": False, "engineering_services_activated": False,
        "production_release_performed": False,
    }
    receipt_bytes = canonical(receipt)
    profile = {
        "schema_version": "1.0", "mode": "retired_owner_pause_review_only",
        "original_pause_sha256": digest_pause,
        "pause_retirement_record_sha256": sha256(receipt_bytes).hexdigest(),
        "accepted_retirement_sha256": sha256(root).hexdigest(),
        "verified_release_id": release,
        "active_pause_path": str(n.PAUSE),
        "escrow_original_path": str(escrow),
        "escrow_record_path": str(retirement_path),
        "require_active_pause_absent": True,
        "production_authority": False, "provider_writes": False,
    }
    unrelated = n.PAUSE.parent / "unrelated-immutable-control.json"
    rows = {escrow: pause, retirement_path: receipt_bytes,
            n.RETIRE_RECEIPT: root, unrelated: b"unchanged"}
    ownership = {escrow: (1000, 0o600), retirement_path: (1000, 0o600),
                 n.RETIRE_RECEIPT: (0, 0o444), unrelated: (0, 0o600)}
    def read(path, uid, mode):
        assert (uid,mode) == ownership[path]
        return rows[path]
    obj = n.EngineeringRetirement.__new__(n.EngineeringRetirement)
    obj.code = {"config/operations/engineering-postpause-review-v1.json": canonical(profile)}
    obj.p = {"read": read, "CONTROLS": {
        n.PAUSE: (1000, 0o600, "a"*64),
        unrelated: (0, 0o600, sha256(b"unchanged").hexdigest())}}
    monkeypatch.setattr(n.os.path, "lexists", lambda path: path != n.PAUSE)
    monkeypatch.setattr(Path, "is_symlink", lambda path: False)
    return obj, rows, profile, receipt, escrow, retirement_path, unrelated


def test_signed_retired_controller_only_recognizes_verified_archived_owner_pause(monkeypatch):
    obj,rows,profile,receipt,escrow,retirement_path,other = (
        _retired_pause_preflight_fixture(monkeypatch))
    assert obj.verified_retired_pause_escrow() is True
    controls = obj.retirement_control_bytes(signed_retired_watchdog_only=True)
    assert controls == {str(n.PAUSE): "absent",
                        str(other): sha256(b"unchanged").hexdigest()}
    with pytest.raises(PermissionError, match="RETIREMENT_REQUIRED_CONTROL_MISSING"):
        obj.retirement_control_bytes()


@pytest.mark.parametrize("mutation,expected", [
    ("archive", "HASH_OR_ROOT_RETIREMENT"),
    ("record", "HASH_OR_ROOT_RETIREMENT"),
    ("root", "HASH_OR_ROOT_RETIREMENT"),
    ("foreign_receipt", "RECEIPT_INVALID"),
    ("foreign_owner", "HASH_OR_ROOT_RETIREMENT"),
    ("foreign_path", "PROFILE_OR_LIVE_STATE"),
    ("foreign_live_pause", "PROFILE_OR_LIVE_STATE"),
    ("foreign_control", "RETIREMENT_REQUIRED_CONTROL_MISSING"),
])
def test_retired_pause_escrow_foreign_or_missing_evidence_fails_closed(
    monkeypatch,mutation,expected,
):
    obj,rows,profile,receipt,escrow,retirement_path,other = (
        _retired_pause_preflight_fixture(monkeypatch))
    if mutation == "archive":
        rows[escrow] += b"tampered"
    elif mutation == "record":
        rows[retirement_path] += b"tampered"
    elif mutation == "root":
        rows[n.RETIRE_RECEIPT] += b"tampered"
    elif mutation == "foreign_receipt":
        receipt["engineering_services_activated"] = True
        rows[retirement_path] = canonical(receipt)
        profile["pause_retirement_record_sha256"] = sha256(rows[retirement_path]).hexdigest()
        obj.code["config/operations/engineering-postpause-review-v1.json"] = canonical(profile)
    elif mutation == "foreign_owner":
        pause = json.loads(rows[escrow])
        pause["scope"]["owner_identity"] = "unverified"
        rows[escrow] = canonical(pause)
        # Source-reviewed profile intentionally not rewritten.
    elif mutation == "foreign_path":
        profile["escrow_original_path"] = "/tmp/retired-owner-pause.json"
        obj.code["config/operations/engineering-postpause-review-v1.json"] = canonical(profile)
    elif mutation == "foreign_live_pause":
        monkeypatch.setattr(n.os.path, "lexists", lambda path: True)
    elif mutation == "foreign_control":
        monkeypatch.setattr(n.os.path, "lexists", lambda path: False)
    with pytest.raises((PermissionError, KeyError), match=expected):
        if mutation == "foreign_live_pause":
            obj.verified_retired_pause_escrow()
        else:
            obj.retirement_control_bytes(signed_retired_watchdog_only=True)


def test_retired_pause_archive_missing_denied_even_with_valid_profile(monkeypatch):
    obj,rows,profile,receipt,escrow,retirement_path,other = (
        _retired_pause_preflight_fixture(monkeypatch))
    del rows[retirement_path]
    with pytest.raises(KeyError):
        obj.retirement_control_bytes(signed_retired_watchdog_only=True)
