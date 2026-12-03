"""Manual recovery is separate authenticated authority, never a retry reset."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
import json

import pytest
from tools import owner_objective_manual_revalidation as r
from tools import owner_objective_current_install_plan as p
from tools import release_breaker_recovery_manager as recovery


NOW=datetime(2026,11,29,11,30,tzinfo=timezone.utc)
ANCHOR="a"*40


def observed():
    at=lambda n:(NOW-timedelta(seconds=n)).isoformat()
    ctl={"circuit_breaker":{"state":"open","source":recovery.OPEN_SOURCE,
                          "reason":recovery.OPEN_REASON,"opened_at":at(1000)},
         "last_known_good":{"manifest":{"revision":ANCHOR,"complete":True}}}
    drift={"schema_version":"1.0","status":"pass","problems":[],"observed_at":at(15)}
    policy=json.loads((Path(__file__).resolve().parents[2]/recovery.POLICY_PATH).read_text())
    tracker=recovery.decision(ctl,drift,{},policy,NOW)
    tracker["clean_observations"]=[at(120),at(90),at(60)]
    tracker["attempts"]=[{"requested_at":at(700-i*300),"revision":ANCHOR,
                         "result":"root_revalidation_rejected",
                         "failure_class":"production_manifest_precheck_failed"}
                        for i in range(policy["maximum_authorized_attempts_per_breaker"])]
    return ctl,drift,tracker,policy


def test_exact_exhausted_history_is_read_only():
    args=observed(); prior=deepcopy(args)
    result=r.checked_history(*args,NOW)
    assert result["next_action"]=="operator_review_recovery_attempt_budget_exhausted"
    assert args==prior


@pytest.mark.parametrize("fault",["open_state","source","drift","stale","budget","failure","baseline","identity"])
def test_ineligible_recovery_never_requests_transition(fault):
    ctl,drift,tracker,policy=observed()
    if fault=="open_state":ctl["circuit_breaker"]["state"]="closed"
    elif fault=="source":ctl["circuit_breaker"]["source"]="other"
    elif fault=="drift":drift["problems"]=[{"kind":"real_drift"}]
    elif fault=="stale":drift["observed_at"]=(NOW-timedelta(hours=2)).isoformat()
    elif fault=="budget":tracker["attempts"].pop()
    elif fault=="failure":tracker["attempts"][-1]["failure_class"]="root_lkg_fingerprint_mismatch"
    elif fault=="baseline":ctl["last_known_good"]["manifest"]["revision"]="b"*40
    else:tracker["breaker_id"]="0"*64
    with pytest.raises(PermissionError):
        r.checked_history(ctl,drift,tracker,policy,NOW)


class Ports:
    def __init__(self,host,scope,*,request_error=False,readback_error=False):
        self.host,self.scope=host,scope
        self.request_error,self.readback_error=request_error,readback_error
        self.requests=0
    def paths(self,host,breaker_id):
        return r.paths(host,breaker_id)
    def observe(self,host):
        return self.scope,{"root_drift":{"status":"pass"}}
    def request(self,host,scope):
        intent,_=self.paths(host,scope["breaker_id"])
        assert intent.exists(),"durable authenticated intent must precede effect"
        self.requests+=1
        if self.request_error:raise TimeoutError("response lost")
    def require_closed(self,host,scope):
        if self.readback_error:raise PermissionError("not verified")
        return {"state":"closed","reason":"root_verified_revalidate",
                "revalidated_revision":ANCHOR}


@pytest.fixture
def setup(tmp_path,monkeypatch):
    ledger=tmp_path/"ledger"
    host=SimpleNamespace(p=SimpleNamespace(OWNER_OID=p.OWNER_OID,LEDGER=ledger,canonical=p.canonical))
    scope={"breaker_id":"b"*64,"owner":{"owner_oid":p.OWNER_OID},"legacy_lkg_revision":ANCHOR}
    monkeypatch.setattr(r.installer,"root_dir",lambda path:None)
    monkeypatch.setattr(r.installer,"sync",lambda path:None)
    def write(path,before,after,mode):
        assert before is None and mode==0o400
        with path.open("xb") as f:f.write(after)
    monkeypatch.setattr(r.installer,"write_root",write)
    return host,scope


@pytest.mark.parametrize("lost_response",[False,True])
def test_one_authenticated_intent_and_independent_closeout(setup,lost_response):
    host,scope=setup
    ports=Ports(host,scope,request_error=lost_response)
    digest=r.execute(host,scope,p.OWNER_OID,ports=ports)
    intent,result=r.paths(host,scope["breaker_id"])
    assert json.loads(intent.read_bytes())["scope_sha256"]==digest
    assert json.loads(result.read_bytes())["status"]=="native_revalidation_verified"
    assert ports.requests==1
    # Even with a changed source or lost response, one breaker identity may
    # never silently acquire another manual recovery attempt.
    with pytest.raises(FileExistsError):
        r.execute(host,scope,p.OWNER_OID,ports=ports)
    assert ports.requests==1


def test_no_effect_for_wrong_owner_or_scope(setup):
    host,scope=setup
    ports=Ports(host,scope)
    with pytest.raises(PermissionError,match="OWNER"):
        r.execute(host,scope,"not-owner",ports=ports)
    with pytest.raises(PermissionError,match="SCOPE_CHANGED"):
        r.execute(host,{**scope,"changed":True},p.OWNER_OID,ports=ports)
    assert ports.requests==0 and not host.p.LEDGER.exists()


def test_failed_readback_retains_intent_and_does_not_repeat(setup):
    host,scope=setup
    ports=Ports(host,scope,readback_error=True)
    with pytest.raises(PermissionError):
        r.execute(host,scope,p.OWNER_OID,ports=ports)
    intent,result=r.paths(host,scope["breaker_id"])
    assert intent.exists()
    assert json.loads(result.read_bytes())["status"]=="native_revalidation_not_verified"
    assert ports.requests==1
    with pytest.raises(FileExistsError):
        r.execute(host,scope,p.OWNER_OID,ports=ports)
    assert ports.requests==1


def test_fixed_root_cli_denies_untrusted_unprivileged_execution():
    # The source checkout must never serve as an executable Root entrypoint.
    with pytest.raises(PermissionError,match="PINNED_ROOT_ENTRY_REQUIRED"):
        r.require_sealed_root_entry()


def fixed_cli_ports(monkeypatch):
    import tools
    calls=[]
    pins={"files_sha256":{"tools/owner_objective_manual_revalidation.py":r.digest(b"pinned")}}
    source_policy=object()
    class Anchor:
        ANCHOR=Path("/usr/local/lib/jason/owner-objective/anchor")
        @staticmethod
        def verify_anchor():
            calls.append("verify_anchor")
            return pins,source_policy
        @staticmethod
        def pinned_bytes(path):
            calls.append("pinned_bytes")
            assert path == r.TRUSTED_ROOT_ENTRY
            return b"pinned"
        @staticmethod
        def verify_review_source(plan,candidate,reviewed):
            calls.append(("review",plan,candidate,reviewed))
    monkeypatch.setattr(tools,"owner_objective_maintenance_anchor",Anchor,raising=False)
    monkeypatch.setattr(r,"require_sealed_root_entry",lambda:calls.append("entry"))
    def host(plan,candidate,reviewed):
        calls.append(("host",plan,candidate,reviewed))
        return SimpleNamespace(candidate=candidate,reviewed=reviewed)
    monkeypatch.setattr(r.installer,"Host",host)
    return calls,pins,source_policy


def test_native_fixed_root_cli_uses_sealed_anchor_before_and_after_owner(monkeypatch):
    calls,pins,policy=fixed_cli_ports(monkeypatch)
    def fake_cli(*,host,inspect_only,expected_scope,verify_bundle):
        calls.append(("cli",expected_scope))
        assert not inspect_only
        assert host.candidate=="a"*40 and host.reviewed=="a"*40
        verify_bundle(host.candidate,host.reviewed)
    monkeypatch.setattr(r,"run_cli",fake_cli)
    r.sealed_root_main(["--candidate","a"*40,"--reviewed","a"*40,"--scope","b"*64])
    assert calls.count("verify_anchor")==2
    assert calls.count("pinned_bytes")==2
    assert calls.count(("review",policy,"a"*40,"a"*40))==2
    assert calls.index(("review",policy,"a"*40,"a"*40)) < calls.index(("cli","b"*64))


def test_native_fixed_root_cli_denies_changed_pin_before_owner(monkeypatch):
    calls,pins,policy=fixed_cli_ports(monkeypatch)
    pins["files_sha256"]["tools/owner_objective_manual_revalidation.py"]="0"*64
    monkeypatch.setattr(r,"run_cli",lambda **kw:pytest.fail("unauthorized CLI"))
    with pytest.raises(PermissionError,match="FIXED_CLI_ROOT_PIN_CHANGED"):
        r.sealed_root_main(["--candidate","a"*40,"--reviewed","a"*40,"--scope","b"*64])
    assert not any(isinstance(x,tuple) and x[0]=="host" for x in calls)


def test_native_fixed_root_cli_denies_mutated_pins_after_owner(monkeypatch):
    calls,pins,policy=fixed_cli_ports(monkeypatch)
    def fake_cli(*,host,verify_bundle,**kw):
        pins["files_sha256"]["tools/owner_objective_manual_revalidation.py"]="0"*64
        verify_bundle(host.candidate,host.reviewed)
    monkeypatch.setattr(r,"run_cli",fake_cli)
    with pytest.raises(PermissionError,match="FIXED_CLI_ROOT_PIN_CHANGED"):
        r.sealed_root_main(["--candidate","a"*40,"--reviewed","a"*40,"--scope","b"*64])
    assert calls.count(("review",policy,"a"*40,"a"*40))==1


@pytest.mark.parametrize("value",["not-a-sha","a"*39,"a"*41,"x"*40])
def test_fixed_root_cli_rejects_invalid_candidate_before_review(monkeypatch,value):
    calls,_,_=fixed_cli_ports(monkeypatch)
    with pytest.raises(PermissionError,match="FIXED_CLI_SCOPE_FORMAT"):
        r.sealed_root_main(["--candidate",value,"--reviewed","a"*40,"--scope","b"*64])
    assert calls==["entry"]


def test_fixed_root_cli_inspection_has_no_new_authority(monkeypatch):
    calls,_,_=fixed_cli_ports(monkeypatch)
    def fake_cli(*,host,inspect_only,verify_bundle,expected_scope):
        assert inspect_only is True
        assert expected_scope=="b"*64
        calls.append("readonly")
    monkeypatch.setattr(r,"run_cli",fake_cli)
    r.sealed_root_main(["--candidate","a"*40,"--reviewed","a"*40,"--scope","b"*64,"--inspect"])
    assert "readonly" in calls
    assert calls.count("verify_anchor")==1
