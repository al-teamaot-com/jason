"""Exact native adapter file custody and rollback tests, without production."""
from hashlib import sha256
import os
from pathlib import Path
import pytest
from tools import pmv4_e_engineering_manager_install as m

ROOT=Path(__file__).resolve().parents[1]


def test_native_helpers_are_pinned_to_existing_reviewed_code():
    assert all(sha256((ROOT/name).read_bytes()).hexdigest()==pin for name,pin in m.NATIVE.items())
    assert len(m.UNITS)==4


def test_target_set_is_finite_and_never_includes_breaker_or_application():
    paths=m.target_set("a"*40)
    assert m.PAUSE in paths and m.POLICY in paths and m.ENV in paths
    assert all(m.USER_UNITS/name in paths and m.SYSTEM_UNITS/name in paths for name in m.UNITS)
    assert not any(p.name in ("production-control-state.json","production-drift.json",
                             "production-deployment-freeze","auto-promotion-incident-hold")
                   for p in paths)
    with pytest.raises(PermissionError):m.target_set("../../etc")


def test_recovery_images_exact_target_set():
    paths={Path("/one"),Path("/two")}
    original={Path("/one"):m.image(b"before",1000,0o600),Path("/two"):None}
    assert m.decode(m.encode(original),paths)==original
    data=m.encode(original);data["/foreign"]=None
    with pytest.raises(PermissionError,match="RECOVERY_TARGET_SET"):m.decode(data,paths)


@pytest.mark.skipif(os.getuid()!=1000 or os.getgid()!=1000,reason="fixture requires native non-root UID/GID")
def test_real_file_compare_and_swap_and_rollback(tmp_path):
    p=tmp_path/"target"
    old=m.image(b"before",1000,0o600);new=m.image(b"after",1000,0o600)
    p.write_bytes(old[0]);p.chmod(0o600)
    def no_replace(fd,source,target):
        assert m.snapshot_at(fd,target) is None
        os.rename(source,target,src_dir_fd=fd,dst_dir_fd=fd)
    m.replace_exact(p,old,new,no_replace)
    assert m.snapshot(p)==new
    with pytest.raises(PermissionError,match="BEFORE_IMAGE_CHANGED"):
        m.replace_exact(p,old,None,no_replace)
    m.replace_exact(p,new,old,no_replace)
    m.replace_exact(p,old,None,no_replace)
    m.replace_exact(p,None,old,no_replace)
    assert m.snapshot(p)==old


@pytest.mark.skipif(os.getuid()!=1000 or os.getgid()!=1000,reason="fixture requires native non-root UID/GID")
def test_recovery_never_deletes_foreign_staged_bytes(tmp_path):
    target=tmp_path/"target"; value=m.image(b"reviewed",1000,0o600)
    staged=tmp_path/(".engineering-manager-target-"+m.digest(value[0])[:24]+".tmp")
    staged.write_bytes(b"foreign");staged.chmod(0o600)
    with pytest.raises(PermissionError,match="FOREIGN_STAGED_TEMP"):
        m.cleanup_staged(target,(value,))
    assert staged.read_bytes()==b"foreign"
    staged.write_bytes(value[0])
    m.cleanup_staged(target,(value,))
    assert not staged.exists()


def test_root_adapter_retains_existing_authority_boundaries():
    source=(ROOT/"tools/pmv4_e_engineering_manager_install.py").read_text()
    assert 'adapter.actor = n["owner"](plan)' in source
    assert 'source_review(self.candidate, self.p) == self.code' in source
    assert 'self.n["locks"]()' in source
    assert 'request_root_control_transition' in source
    assert 'replace_exact(PAUSE,self.before[PAUSE],None' in source
    assert 'RESUME_SCOPE_NOT_AUTHORIZED' in source
    assert 'RECOVERY_ALREADY_TERMINAL' in source
    assert 'docker restart' not in source
    assert 'force_close_breaker' not in source


def test_engineering_retirement_policy_is_only_two_deletions_and_preserves_watchdog():
    policy={"schema_version":"1.0",
            "required_system_units":[m.TIMERS[0],m.TIMERS[1],"jason-pmv4-component-transition.timer"],
            "allowed_system_units":[m.SERVICES[0],m.SERVICES[1],"jason-pmv4-component-transition.service"],
            "required_user_units":["jason-pmv4-release-approval.timer"],
            "allowed_user_units":["jason-pmv4-release-approval.service"],
            "required_containers":["jason-runtime","jason-pmv4-ticket-core"]}
    previous=dict(policy)
    result=m.retirement_policy_delta(policy)
    assert result["required_system_units"]==[m.TIMERS[1],"jason-pmv4-component-transition.timer"]
    assert result["allowed_system_units"]==[m.SERVICES[1],"jason-pmv4-component-transition.service"]
    assert result["required_user_units"]==policy["required_user_units"]
    assert result["allowed_user_units"]==policy["allowed_user_units"]
    assert result["required_containers"]==policy["required_containers"]
    assert policy==previous
    with pytest.raises(PermissionError,match="RETIREMENT_UNIT_POLICY_DRIFT"):
        m.retirement_policy_delta(result)
    for field, element in (("required_system_units",m.TIMERS[1]),
                           ("allowed_system_units",m.SERVICES[1])):
        invalid=__import__('copy').deepcopy(policy)
        invalid[field].remove(element)
        with pytest.raises(PermissionError,match="RETIREMENT_UNIT_POLICY_DRIFT"):
            m.retirement_policy_delta(invalid)
    invalid=__import__('copy').deepcopy(policy)
    invalid["required_user_units"].append(m.TIMERS[0])
    with pytest.raises(PermissionError,match="RETIREMENT_USER_UNIT_REINSTALLED"):
        m.retirement_policy_delta(invalid)


def test_retirement_reuses_exact_existing_root_authority_and_finite_sources():
    assert m.RETIRE_ACTION=="RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG"
    assert m.RETIRED_UNITS==(m.TIMERS[0],m.SERVICES[0])
    assert m.WATCHDOG_UNITS==(m.TIMERS[1],m.SERVICES[1])
    assert m.RETIRE_RECEIPT.parent==m.RECEIPT.parent
    assert m.OWNER_PROFILE_SOURCE in m.RETIRE_SOURCE_FILES
    assert {"tools/pmv4_e_engineering_manager_guard.py",
            "tools/pmv4_e_engineering_manager_client.py",
            "tools/scoped_backport_coordinated_host.py",
            "tools/release_manager_host_runner.py",
            "tools/pmv4_e_engineering_manager_install.py"}<=m.RETIRE_SOURCE_FILES
    # Only the existing, installed native verifier can acquire root capability.
    with pytest.raises(PermissionError,match="ROOT_ISOLATED_REQUIRED"):
        m.native()
    src=(ROOT/"tools/pmv4_e_engineering_manager_install.py").read_text()
    assert 'self.n["owner"](plan)' in src
    assert 'self.n["locks"]()' in src
    assert 'source_review(self.candidate, self.p,' in src
    assert 'RETIREMENT_COORDINATED_POLICY_DRIFT' in src
    assert 'self.rollback_retirement()' in src
    assert 'self.systemctl(["start", TIMERS[1]])' in src
    assert 'replace_exact(RETIRE_RECEIPT,None,' in src
    assert 'docker restart' not in src


def test_interrupted_retirement_recovery_requires_exact_prior_owner_journal(
        tmp_path,monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timezone
    import json
    from types import MethodType
    from tools.pmv4_e_engineering_manager_install import EngineeringRetirement
    root=tmp_path/"retire-root"
    system=tmp_path/"system"
    lib=tmp_path/"lib"
    state=tmp_path/"state"
    candidate="e"*40
    prior="a"*40
    monkeypatch.setattr(m,"ROOT",root)
    monkeypatch.setattr(m,"SYSTEM_UNITS",system)
    monkeypatch.setattr(m,"LIB",lib)
    monkeypatch.setattr(m,"STATE",state)
    monkeypatch.setattr(m,"RETIRE_RECEIPT",tmp_path/"signed-retirement.json")
    monkeypatch.setattr(m,"RECEIPT",tmp_path/"original.json")
    monkeypatch.setattr(m,"POLICY",tmp_path/"desired.json")
    monkeypatch.setattr(m,"COORDINATED_POLICY",tmp_path/"coordinated-policy.json")
    monkeypatch.setattr(m,"COORDINATED_HOST",tmp_path/"coordinated-host.py")
    import hashlib
    h=lambda raw:hashlib.sha256(raw).hexdigest()
    fixed=({system/name for name in m.RETIRED_UNITS}
           | {root/"manager_guard.py",lib/m.CLIENT,
              lib/"release_manager_host_runner.py",
              m.POLICY,m.COORDINATED_POLICY,m.COORDINATED_HOST,
              root/"releases"/candidate/"tools"/"owner_approved_development_worker.py"})
    before={}
    after={}
    for p in fixed:
        prior_image=m.image(("prior:"+p.name).encode(),0,0o444)
        final_image=m.image(("after:"+p.name).encode(),0,0o444)
        if p in (system/name for name in m.RETIRED_UNITS):
            before[p],after[p]=prior_image,None
        elif "owner_approved_development_worker" in str(p):
            before[p],after[p]=None,final_image
        else:
            before[p],after[p]=prior_image,final_image
    mock_pause=m.image(b"original owner pause receipt",1000,0o600)
    monkeypatch.setattr(m,"PAUSE",tmp_path/"owner-pause.json")
    m.PAUSE.write_bytes(mock_pause[0])
    m.PAUSE.chmod(0o600)
    owner_id="00000000-0000-4000-8000-000000000001"
    owner_policy={
        "schema_version":"1.0","policy_id":"aot-jason-owner-exact-entra-v1",
        "enabled":True,"microsoft_admin_jason_owner_authority":False,
        "approval_per_exact_action":True,
        "jason_owner_object_id":owner_id,
        "microsoft_admin_object_id":"00000000-0000-4000-8000-000000000002",
    }
    owner_raw=m.canon(owner_policy)
    plan={
        "action":m.RETIRE_ACTION,
        "required_owner_oid":owner_id,
        "owner_policy_sha256":h(owner_raw),
        "pause_sha256":h(mock_pause[0]),
        "protected_health":{"controls":{str(m.PAUSE):h(mock_pause[0])}},
        "policy":{"candidate_sha":candidate,"rollback_sha":m.LKG},
        "predecessor_candidate_sha":prior,"predecessor_receipt_sha256":"",
        "preserve_watchdog":list(m.WATCHDOG_UNITS),
        "retire_only":list(m.RETIRED_UNITS),
        "owner_identity_required":True,
        "provider_writes":False,"production_authority":False,
        "freeze_or_hold_change":False,"rollback_authorized":True,
        "source_hashes":{"tools/mock.py":h(b"source"),
                         m.OWNER_PROFILE_SOURCE:h(owner_raw)},
        "installation_targets":sorted(str(p) for p in fixed | {m.RETIRE_RECEIPT}),
        "before":{str(p):m.describe(image) for p,image in before.items()},
        "after":{str(p):m.describe(image) for p,image in after.items()},
        "effective_policy_sha256":h(after[m.POLICY][0]),
        "coordinated_policy_sha256":h(after[m.COORDINATED_POLICY][0]),
        "guard_sha256":h(after[root/"manager_guard.py"][0]),
    }
    predecessor={"candidate_sha":prior,
                 "unit_sha256":{name:h(before[system/name][0])
                                if name in m.RETIRED_UNITS else h(("watchdog:"+name).encode())
                                for name in m.UNITS}}
    original=json.dumps(predecessor).encode()
    plan["predecessor_receipt_sha256"]=h(original)
    scope_hash=h(m.canon(plan))
    approved={"schema_version":"1.0","action":m.RETIRE_ACTION,
              "scope":plan,"scope_sha256":scope_hash,
              "owner_oid":owner_id,
              "approved_at":datetime.now(timezone.utc).isoformat(),
              "before_images":m.encode(before),"after_images":m.encode(after)}
    record=m.canon(approved)
    journal=state/("retire-"+candidate)
    journal.mkdir(parents=True)
    (journal/"approval.json").write_bytes(record)
    (journal/"retirement-receipt.json").write_bytes(b"reviewed root receipt")
    snapshots=dict(before)
    for p in fixed:
        if after[p] is not None:
            snapshots[p]=after[p]
    for name in m.WATCHDOG_UNITS:
        snapshots[system/name]=m.image(("watchdog:"+name).encode(),0,0o644)
    snapshots[m.PAUSE]=mock_pause
    monkeypatch.setattr(m,"snapshot",lambda p:snapshots.get(p))
    class Engine(EngineeringRetirement):
        def __init__(self):
            self.candidate=candidate
            self.release=root/"releases"/candidate/"tools"
            self.retirement_directory=journal
            self.code={"tools/mock.py":b"source",
                       m.OWNER_PROFILE_SOURCE:owner_raw}
            self.g={"ARTIFACTS":{"owner_approved_development_worker.py":None},
                    "validate_receipt":lambda value:value}
            self.n={"locks":lambda:nullcontext(),
                    "write":lambda p,raw,mode:p.write_bytes(raw)}
            def read(p,*args):
                if p==m.RECEIPT:return original
                return p.read_bytes()
            self.p={"read":read,
                    "CONTROLS":{m.PAUSE:(1000,0o600,None)}}
            self.before=self.after=self.previous=self.plan=None
            self.scope_sha=None
            self.retirement_receipt_bytes=None
            self.undo=[]
        def retirement_receipt(self,raw,approved_at):
            assert raw==record
            return b"reviewed root receipt"
        def rollback_retirement(self):
            snapshots.update(before)
            self.undo.append("verified-original-images-restored")
    e=Engine()
    assert e.recover_retirement()["status"]=="original_manager_restored_after_interruption"
    assert e.undo==["verified-original-images-restored"]
    assert (journal/"recovered.json").exists()
    with pytest.raises(PermissionError,match="RETIREMENT_RECOVERY_TERMINAL"):
        e.recover_retirement()
    (journal/"recovered.json").unlink()
    invalid=dict(approved)
    invalid["scope_sha256"]="0"*64
    (journal/"approval.json").write_bytes(m.canon(invalid))
    with pytest.raises(PermissionError,match="RETIREMENT_RECOVERY_SCOPE_INVALID"):
        Engine().recover_retirement()


def test_signed_retirement_denies_legacy_admin_as_owner_even_if_legacy_signer_allows_it():
    from copy import deepcopy
    owner="00000000-0000-4000-8000-000000000001"
    admin="00000000-0000-4000-8000-000000000002"
    policy={"schema_version":"1.0","enabled":True,
            "policy_id":"aot-jason-owner-exact-entra-v1",
            "jason_owner_object_id":owner,
            "microsoft_admin_object_id":admin,
            "approval_per_exact_action":True,
            "microsoft_admin_jason_owner_authority":False}
    e=m.EngineeringRetirement.__new__(m.EngineeringRetirement)
    e.code={m.OWNER_PROFILE_SOURCE:m.canon(policy)}
    assert e.required_owner_oid()==owner
    for k,v in (("enabled",False),("approval_per_exact_action",False),
                ("microsoft_admin_jason_owner_authority",True),
                ("jason_owner_object_id",admin),("policy_id","legacy")):
        tampered=deepcopy(policy)
        tampered[k]=v
        e.code={m.OWNER_PROFILE_SOURCE:m.canon(tampered)}
        with pytest.raises(PermissionError,match="CANONICAL_LICENSED_OWNER_REQUIRED"):
            e.required_owner_oid()


def test_retirement_health_uses_signed_coordinated_root_and_not_obsolete_uniform_revisions(
        tmp_path,monkeypatch):
    from types import MethodType
    import json
    e=m.EngineeringRetirement.__new__(m.EngineeringRetirement)
    pause=tmp_path/"owner-pause.json"
    native=Path("/opt/jason/current/tools/production_drift_guard.py")
    controls={pause:(1000,0o600,"stale-history-pin")}
    raw=b"exact Owner pause receipt"
    pause.write_bytes(raw)
    pause.chmod(0o600)
    monkeypatch.setattr(m,"PAUSE",pause)
    calls=[]
    identity={"revision":m.LKG,"coordinated_readback_sha256":"1"*64}
    rows={
        "jason-runtime":{"Name":"/jason-runtime","Id":"runtime",
                          "Image":"sha256:old-runtime",
                          "State":{"Running":True,"StartedAt":"2026-12-01T01:00:00Z",
                                   "Health":{"Status":"healthy"}}},
        "jason-mcp-pilot":{"Name":"/jason-mcp-pilot","Id":"mcp",
                           "Image":"sha256:different-mcp",
                           "State":{"Running":True,"StartedAt":"2026-12-01T01:01:00Z"}},
    }
    def snap(p):
        return m.image(raw,1000,0o600) if p==pause else None
    monkeypatch.setattr(m,"snapshot",snap)
    e.coordinated_release_proof=lambda:{"schema_version":"3.0","source_sha":"a"*40}
    def command(args,timeout=90):
        calls.append(args)
        if args[0]=="/usr/bin/python3" and "-c" in args:
            return json.dumps(identity).encode()
        if args[0]=="/usr/bin/python3" and "--config" in args:
            return json.dumps({"schema_version":"1.0","status":"pass","problems":[]}).encode()
        if args[0]=="/usr/bin/docker":
            return json.dumps([rows[args[-1]]]).encode()
        raise AssertionError(args)
    e.command=command
    e.p={"CONTROLS":controls,"PEERS":tuple(rows),
         "read":lambda p,uid,mode=None:raw if p==pause else b"reviewed-native-reader",
         "PINNED":{str(native):m.digest(b"reviewed-native-reader")}}
    # The native source path in a test is fixed in the caller's namespace.
    e.command=command
    result=e.retirement_protected_health()
    assert result["root_native_coordinated_health"]==identity
    assert result["protected_peers"]["jason-runtime"]["image"] != result["protected_peers"]["jason-mcp-pilot"]["image"]
    assert result["controls"][str(pause)]==m.digest(raw)
    assert any("-c" in x for x in calls)
    identity["coordinated_readback_sha256"]="invalid"
    with pytest.raises(PermissionError,match="NATIVE_COORDINATED_HEALTH_DENIED"):
        e.retirement_protected_health()
    identity["coordinated_readback_sha256"]="1"*64
    rows["jason-mcp-pilot"]["State"]["Running"]=False
    with pytest.raises(PermissionError,match="PROTECTED_PEER_UNHEALTHY"):
        e.retirement_protected_health()



def test_retirement_installation_targets_combine_existing_image_keys_and_receipt():
    import inspect
    import textwrap
    # Regression: dict | set raises TypeError in Python 3.12, and this path is
    # reached only after the native Root checkout/CICD/health preflight.
    source=inspect.getsource(m.EngineeringRetirement.inspect_retirement)
    assert "installation_targets" in textwrap.dedent(source)
    expression='sorted(str(t) for t in set(after) | {RETIRE_RECEIPT})'
    assert expression in source
    after={Path("/etc/systemd/system/jason-self-heal-watchdog.timer"):None}
    evaluated=eval(expression,{"RETIRE_RECEIPT":m.RETIRE_RECEIPT,"after":after})
    assert evaluated==sorted((str(next(iter(after))),str(m.RETIRE_RECEIPT)))



def test_retirement_preflight_allows_inflight_watchdog_but_never_active_engineering():
    def state(mode,pid="0",unit="static"):
        return {"ActiveState":mode,"MainPID":pid,"UnitFileState":unit}
    for service in m.SERVICES:
        assert m.retirement_preflight_service_allowed(service,state("inactive"))
        assert not m.retirement_preflight_service_allowed(service,state("inactive","1"))
        assert not m.retirement_preflight_service_allowed(service,state("failed"))
        assert not m.retirement_preflight_service_allowed(service,state("inactive",unit="disabled"))
    for mode in ("active","activating","deactivating"):
        assert m.retirement_preflight_service_allowed(m.SERVICES[1],state(mode,"123"))
        assert not m.retirement_preflight_service_allowed(m.SERVICES[0],state(mode,"123"))
    source=(ROOT/"tools/pmv4_e_engineering_manager_install.py").read_text()
    assert 'self.systemctl(["stop", TIMERS[1]])' in source
    assert 'deadline=time.monotonic()+90' in source
    assert 'RETIREMENT_WATCHDOG_DID_NOT_EXIT_NATURALLY' in source
    assert 'self.systemctl(["stop", SERVICES[1]])' not in source
