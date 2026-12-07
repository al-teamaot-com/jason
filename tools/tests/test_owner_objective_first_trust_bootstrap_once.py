"""Fail-closed boundary tests for one-use original-Teams Root bootstrap."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
import os
import sys

import pytest

from tools import owner_objective_first_trust_bootstrap_once as once


CANDIDATE = "1" * 40
SCOPE = "2" * 64
APPROVAL = "planapproval-" + "3" * 32
BODY = {"scope_sha256": SCOPE,
        "reference": {"approval_id": APPROVAL,
                      "plan_fingerprint": "4"*64,
                      "step_index": 0,
                      "claim_id": "5"*64,
                      "owner_evidence_sha256": "6"*64}}


def test_no_unprivileged_source_import_or_write(monkeypatch):
    monkeypatch.setattr(once.os, "geteuid", lambda: 1000)
    with pytest.raises(PermissionError, match="ISOLATED_ROOT_ONLY"):
        once.root_source(CANDIDATE)


@pytest.mark.parametrize("revision,name", [
    ("x"*40, once.SOURCE_NAME),
    (CANDIDATE, "../../etc/shadow"),
    (CANDIDATE, "/tmp/injected.py"),
    (CANDIDATE, "config/secret.py"),
])
def test_git_blob_does_not_run_unbounded_selectors(monkeypatch, revision, name):
    monkeypatch.setattr(once.subprocess, "run",
                        lambda *args, **kwargs: pytest.fail("ran git on bad input"))
    with pytest.raises(PermissionError, match="SOURCE_SELECTOR"):
        once.git_blob(revision, name)


def test_root_owned_identity_required_for_bootstrap_source(tmp_path):
    path = tmp_path/"file.py"
    path.write_text("print(inert)\n")
    with pytest.raises(PermissionError, match="ROOT_FILE_CUSTODY"):
        once.guarded_file(path)


def test_main_rejects_unsigned_apply_without_loading_root(monkeypatch):
    monkeypatch.setattr(once, "root_source",
                        lambda candidate: pytest.fail("unverified Root source imported"))
    with pytest.raises(PermissionError, match="ORIGINAL_TEAMS_APPROVAL_REQUIRED"):
        once.main(["--candidate", CANDIDATE, "--scope", SCOPE, "--apply"])


def test_main_does_not_use_owner_approval_in_read_only_mode(monkeypatch):
    monkeypatch.setattr(once, "root_source",
                        lambda candidate: pytest.fail("unverified Root source imported"))
    with pytest.raises(PermissionError, match="INSPECT_NEVER_USES_APPROVAL"):
        once.main(["--candidate", CANDIDATE, "--scope", SCOPE,
                   "--approval-id", APPROVAL, "--inspect"])


def test_apply_refuses_when_canonical_original_teams_claim_missing(monkeypatch):
    monkeypatch.setattr(once, "original_claim",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            PermissionError("ORIGINAL_SIGNED_GATEWAY_MISSING")))
    called = []
    with pytest.raises(PermissionError, match="ORIGINAL_SIGNED_GATEWAY_MISSING"):
        once.execute((), CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: called.append("owner"))
    assert called == []


def test_apply_requires_interactive_owner_even_after_signed_claim(monkeypatch):
    monkeypatch.setattr(once, "original_claim", lambda *args,**kwargs:
                        (None, None, None, BODY))
    monkeypatch.setattr(once.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(once.sys.stdout, "isatty", lambda: False)
    called = []
    with pytest.raises(PermissionError, match="OWNER_INTERACTIVE_AUTH_REQUIRED"):
        once.execute((), CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: called.append("owner"))
    assert called == []


def ready(monkeypatch):
    events = []
    original = SimpleNamespace(ANCHOR=Path("/unused/root/anchor"),
                               ANCHOR_HANDOFF=Path("/unused/root/handoff"),
                               canonical=lambda row: b"same-original-teams-claim")
    install = SimpleNamespace(
        write_root=lambda *args: events.append(("write", args)),
        read=lambda *args: b"same-original-teams-claim")
    pins = {"schema_version": "1.0",
            "files_sha256": {"tools/owner_objective_root_worker.py": "b"*64}}
    anchor = SimpleNamespace(exclusive=lambda p: nullcontext(),
                             verify_anchor=lambda: (pins, original))
    host = SimpleNamespace(dispatch_initial_teams_handoff=lambda p,pins,body:
        events.append(("dispatch",body,pins)) or
        {"status":"initial_anchor_admission_verified","original_teams":True})
    runtime = (install, original, anchor, object(), host, object())
    monkeypatch.setattr(once, "original_claim",
                        lambda *args, **kwargs: (original, anchor, host, BODY))
    monkeypatch.setattr(once.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(once.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(once.os.path, "lexists", lambda path: False)
    return runtime, events


def test_one_approved_owner_and_signed_teams_handoff_uses_existing_root_transaction(monkeypatch):
    runtime, events = ready(monkeypatch)
    result = once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                          owner_auth=lambda: events.append("owner"))
    assert result["original_teams"] is True
    assert [event[0] if isinstance(event,tuple) else event for event in events] == [
        "owner", "write", "dispatch"]
    assert events[1][1] == (runtime[1].ANCHOR_HANDOFF,
                            None, b"same-original-teams-claim", 0o400)
    assert events[2][1] == BODY
    assert events[2][2]["files_sha256"] == {
        "tools/owner_objective_root_worker.py": "b"*64}


def test_changed_root_pins_after_original_claim_fail_closed(monkeypatch):
    runtime, events = ready(monkeypatch)
    hits = [0]
    def changed():
        hits[0] += 1
        return ({"schema_version":"1.0",
                 "files_sha256":{"tools/owner_objective_root_worker.py":
                                 ("b"*64 if hits[0] == 1 else "a"*64)}},
                runtime[1])
    runtime[2].verify_anchor = changed
    with pytest.raises(PermissionError, match="ORIGINAL_ROOT_PINS_CHANGED"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda:events.append("owner"))
    assert events == ["owner"]


def test_existing_owner_authentication_failure_blocks_root_write(monkeypatch):
    runtime, events = ready(monkeypatch)
    def denied():
        events.append("owner")
        raise PermissionError("OWNER_VERIFIER_REJECTED")
    with pytest.raises(PermissionError, match="OWNER_VERIFIER_REJECTED"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL, owner_auth=denied)
    assert events == ["owner"]


def test_live_scope_drift_after_owner_auth_blocks_root_write(monkeypatch):
    runtime, events = ready(monkeypatch)
    count = [0]
    def original_claim(*args,**kwargs):
        count[0] += 1
        if count[0] == 1:
            return runtime[1],runtime[2],runtime[4],BODY
        return runtime[1],runtime[2],runtime[4],dict(BODY,scope_sha256="f"*64)
    monkeypatch.setattr(once, "original_claim", original_claim)
    with pytest.raises(PermissionError, match="ORIGINAL_TEAMS_CLAIM_CHANGED"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda:events.append("owner"))
    assert events == ["owner"]


def test_foreign_handoff_blocks_double_submission(monkeypatch):
    runtime, events = ready(monkeypatch)
    monkeypatch.setattr(once.os.path, "lexists", lambda path: True)
    runtime[0].read=lambda *args: b"foreign-handoff"
    with pytest.raises(PermissionError, match="FOREIGN_OR_CHANGED_ROOT_HANDOFF"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda:events.append("owner"))
    assert events == ["owner"]


def test_exact_existing_handoff_resumes_without_new_write(monkeypatch):
    runtime, events = ready(monkeypatch)
    monkeypatch.setattr(once.os.path, "lexists", lambda path: True)
    result=once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                        owner_auth=lambda:events.append("owner"))
    assert result["original_teams"] is True
    assert [e[0] if isinstance(e,tuple) else e for e in events] == [
        "owner", "dispatch"]


def test_terminal_failure_never_claims_completion_or_issues_new_vote(monkeypatch):
    runtime, events = ready(monkeypatch)
    runtime[4].dispatch_initial_teams_handoff=lambda *args:(
        (_ for _ in ()).throw(PermissionError("ROOT_ORIGINAL_CLAIM_INVALID")))
    with pytest.raises(PermissionError, match="ROOT_ORIGINAL_CLAIM_INVALID"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda:events.append("owner"))
    assert events[0] == "owner"
    assert events[1][0] == "write"
    assert not any(event == "success" for event in events)


@pytest.mark.parametrize("output,retcode", [
    (b"f"*40 + b"\trefs/heads/main\n", 0),
    (b"", 1),
    (CANDIDATE.encode()+b"\trefs/heads/feature\n", 0),
])
def test_protected_main_exactness_before_loading_root_source(monkeypatch,output,retcode):
    monkeypatch.setattr(once.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=retcode,stdout=output))
    with pytest.raises(PermissionError, match="PROTECTED_MAIN_CHANGED_OR_UNAVAILABLE"):
        once.require_protected_main(CANDIDATE)


def test_current_protected_main_acceptance_is_read_only(monkeypatch):
    observed = []
    monkeypatch.setattr(once.subprocess, "run", lambda argv, **kwargs:
                        observed.append(argv) or
                        SimpleNamespace(returncode=0,
                                        stdout=(CANDIDATE+"\trefs/heads/main\n").encode()))
    once.require_protected_main(CANDIDATE)
    assert observed == [["/usr/bin/git", "ls-remote",
                         "https://github.com/al-teamaot-com/jason.git",
                         "refs/heads/main"]]


def recovery_fixture(tmp_path):
    events = []
    p = SimpleNamespace(
        LEDGER=tmp_path, ANCHOR=Path("/root/original"),
        ANCHOR_HANDOFF=tmp_path/"handoff.json")
    original_plan = SimpleNamespace(source_sha=CANDIDATE,
                                    reviewed_sha=CANDIDATE,digest=SCOPE)
    install = SimpleNamespace(read=lambda path,*args,**kwargs:
        b"{}" if path.name.endswith(".initial-teams-consumed.json")
        else __import__("json").dumps(BODY).encode())
    signed = SimpleNamespace(
        restore_teams_initial_anchor_intent=lambda raw: (original_plan,BODY["reference"]),
        sealed_initial_source_recovery=lambda **kw:
            events.append(("verify_original_signed_recovery",kw)))
    anchor = SimpleNamespace(exclusive=lambda p: nullcontext(),
                             verify_anchor=lambda:({"schema_version":"1.0"},
                                                   SimpleNamespace(ANCHOR=p.ANCHOR)))
    host = SimpleNamespace(dispatch_initial_teams_handoff=lambda p,pins,body:
        events.append(("recover",body)) or {"status":"initial_anchor_admission_rollback_verified",
                                           "original_teams":True})
    ref_fields=lambda ref: ref
    return (install,p,anchor,signed,host,ref_fields),events,original_plan


def test_original_signed_root_intent_can_recover_without_new_owner_vote(tmp_path):
    runtime,events,_=recovery_fixture(tmp_path)
    result=once.recover(runtime,CANDIDATE,SCOPE,APPROVAL)
    assert result["status"]=="initial_anchor_admission_rollback_verified"
    assert [e[0] for e in events]==["verify_original_signed_recovery","recover"]
    assert events[0][1]=={
        "candidate_sha":CANDIDATE,"reviewed_sha":CANDIDATE,
        "scope_sha256":SCOPE,"approval_id":APPROVAL}


@pytest.mark.parametrize("alter",["source","scope","approval","handoff","root_pins"])
def test_recovery_never_uses_foreign_or_unconsumed_original_claim(tmp_path,alter):
    runtime,events,original_plan=recovery_fixture(tmp_path)
    install,p,anchor,signed,host,ref_fields=runtime
    candidate,scope,approval=CANDIDATE,SCOPE,APPROVAL
    if alter=="source":candidate="f"*40
    elif alter=="scope":scope="f"*64
    elif alter=="approval":approval="owner-mcp-"+"f"*32
    elif alter=="handoff":
        install.read=lambda path,*args,**kwargs:(
            b"{}" if path.name.endswith(".initial-teams-consumed.json")
            else b"{\"scope_sha256\":\"f\"}")
    else:
        anchor.verify_anchor=lambda:({"schema_version":"2.0"},
                                      SimpleNamespace(ANCHOR=p.ANCHOR))
    with pytest.raises((PermissionError,ValueError)):
        once.recover(runtime,candidate,scope,approval)
    assert not any(e[0]=="recover" for e in events)


def test_current_native_v1_issuer_accepts_only_exact_original_first_trust():
    from jason_runtime.native_approval_boundary import (
        CONTRACTS, validate_reviewed_contract_arguments)
    import copy
    args=dict(component_id="approval-infrastructure",
              candidate_sha="a"*40,rollback_sha="b"*40,
              scope_sha256="c"*64,manifest_sha256="d"*64,
              action_id="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
              scope_schema_id="initial-independent-anchor-admission-v1")
    contract=CONTRACTS["approval-infrastructure"]
    assert validate_reviewed_contract_arguments(contract,args) is None
    for field,foreign in (
        ("component_id","foreign-component"),
        ("candidate_sha","z"*40),
        ("rollback_sha","a"*40),
        ("scope_sha256","x"*64),
        ("manifest_sha256","x"*64),
        ("action_id","ENABLE-ROOT-SHELL"),
        ("scope_schema_id","unknown-v1"),
    ):
        changed=copy.deepcopy(args)
        changed[field]=foreign
        with pytest.raises(PermissionError):
            validate_reviewed_contract_arguments(contract,changed)
    for field in ("action_id","scope_schema_id"):
        changed=copy.deepcopy(args)
        changed.pop(field)
        with pytest.raises(PermissionError):
            validate_reviewed_contract_arguments(contract,changed)
    changed=dict(args,provider_mutation=True)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(contract,changed)


def test_original_v1_worker_uses_fixed_sealed_read_only_firsttrust_dispatch(monkeypatch):
    from tools import owner_objective_root_worker as worker
    from types import SimpleNamespace
    import subprocess
    calls=[]
    verified=[]
    monkeypatch.setattr(worker,"verified_first_trust_review_stage",lambda sha:
                        verified.append(sha) or
                        Path("/usr/local/lib/jason/owner-objective/first-trust-stage-"+
                             sha[:12]+"/tools/owner_objective_current_install.py"))
    monkeypatch.setattr(subprocess,"run",lambda argv,**kw:
                        calls.append((argv,kw)) or
                        SimpleNamespace(returncode=0,stdout=b'{"ready":true}'))
    candidate="1"*40
    reviewed="1"*40
    rollback="2"*40
    assert worker.anchor_call("review-initial-teams",candidate,reviewed,rollback)=={"ready":True}
    command=calls[-1][0]
    assert command[:3]==["/usr/bin/python3","-I","-B"]
    assert command[3]==("/usr/local/lib/jason/owner-objective/first-trust-stage-"
                        +candidate[:12]+"/tools/owner_objective_current_install.py")
    assert command[4:]==["--candidate",candidate,"--reviewed",reviewed,
                         "--review-initial-teams","--rollback",rollback]
    assert "apply" not in " ".join(command)
    assert verified==[candidate]
    with pytest.raises(PermissionError,match="EXACT_REVIEW_SOURCE"):
        worker.anchor_call("review-initial-teams","not-sha",reviewed,rollback)
    assert len(calls)==1


def test_initial_root_worker_preflight_uses_stored_exact_review_not_caller_path(
    monkeypatch
):
    from tools import owner_objective_root_worker as worker
    from tools import pmv4_teams_objective_store as original_store
    from tools.scoped_backport_release import digest
    from types import SimpleNamespace
    import subprocess
    scope=dict(action="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
               scope_schema_id="initial-independent-anchor-admission-v1",
               source_sha="a"*40,reviewed_sha="a"*40)
    current=digest(scope)
    monkeypatch.setattr(original_store,"RootObjectiveStore",lambda:
                        SimpleNamespace(reviewed_offer=lambda component:
                                        dict(scope=scope)))
    observed=[]
    verified=[]
    monkeypatch.setattr(worker,"verified_first_trust_review_stage",lambda sha:
                        verified.append(sha) or
                        Path("/usr/local/lib/jason/owner-objective/first-trust-stage-"+
                             sha[:12]+"/tools/owner_objective_current_install.py"))
    monkeypatch.setattr(subprocess,"run",lambda argv,**kw:
                        observed.append(argv) or
                        SimpleNamespace(returncode=0,stdout=b'{"ready":true}'))
    assert worker.anchor_call("preflight-initial-teams",current)=={"ready":True}
    assert verified==["a"*40]
    assert observed[0][3].endswith("/first-trust-stage-"+"a"*12+
                                  "/tools/owner_objective_current_install.py")
    assert observed[0][-3:]==["--preflight-initial-teams","--scope",current]
    with pytest.raises(PermissionError,match="EXACT_ROOT_REVIEW"):
        worker.anchor_call("preflight-initial-teams","f"*64)
    assert len(observed)==1


def test_canonical_native_issuer_prepares_only_original_v1_registered_teams_scope():
    from jason_runtime.native_approval_boundary import NativeApprovalBoundary, CONTRACTS
    from jason_runtime import native_objective_issuance as issuer
    from hashlib import sha256
    import json
    from copy import deepcopy
    from datetime import datetime,timezone
    from types import SimpleNamespace
    component="approval-infrastructure"
    action, schema=issuer.FIRST_TRUST_V1
    candidate, rollback="a"*40, "b"*40
    args=dict(component_id=component,candidate_sha=candidate,
              rollback_sha=rollback,scope_sha256="c"*64,manifest_sha256="d"*64,
              action_id=action,scope_schema_id=schema)
    profile=dict(component_id=component,policy_digest="e"*64,
                 title="One original signed Teams first trust",
                 impact="Bounded exact Root trust transition",
                 exclusions="No new provider grants",maximum_lifetime_seconds=900,
                 steps=[dict(capability_name=CONTRACTS[component][0],
                             capability_version="1.0.0",arguments=args)])
    fingerprint=sha256(json.dumps(profile,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    row=dict(profile=profile,profile_sha256=fingerprint,expected_steps=[
        {**profile["steps"][0],"arguments":{**args,"native_profile_sha256":fingerprint}}])
    calls=[]
    def call(operation,**kwargs):
        calls.append((operation,kwargs))
        return deepcopy(row)
    boundary=NativeApprovalBoundary(
        SimpleNamespace(call=call),
        lambda:datetime.now(timezone.utc),
        (CONTRACTS[component],),"jason-autonomy-worker","e"*64)
    app=SimpleNamespace(universal_approval_handler=SimpleNamespace(
        issuer=SimpleNamespace(native_boundary=boundary)))
    fixed=dict(component=component,candidate=candidate,reviewed=candidate,
               rollback=rollback,action_id=action,scope_schema_id=schema)
    result=issuer.prepare_review(app,**fixed)
    assert result["status"]=="reviewed_not_approved"
    assert result["profile_sha256"]==fingerprint
    assert [name for name,_ in calls]==["prepare","review"]
    assert calls[0][1]==dict(component_id=component,
        candidate_sha=candidate,reviewed_sha=candidate,rollback_sha=rollback,
        action_id=action,scope_schema_id=schema)
    for alt in (
        dict(fixed,action_id="UNRELATED-ROOT-CHANGE"),
        dict(fixed,scope_schema_id="other-v1"),
        dict(fixed,component="coordinated-release"),
    ):
        calls.clear()
        with pytest.raises(PermissionError):
            issuer.prepare_review(app,**alt)
        assert calls==[]


def test_first_trust_v1_cli_selects_only_registered_literal_and_not_generic_shell(
    monkeypatch,capsys
):
    from jason_runtime import native_objective_issuance as issuance
    from types import ModuleType
    import sys,json
    emitted=[]
    fake_app=object()
    composition=ModuleType("jason_runtime.composition")
    maintenance_process=ModuleType("jason_runtime.maintenance_process")
    class RuntimeSettings:
        @classmethod
        def from_env(cls):
            return object()
    composition.RuntimeSettings=RuntimeSettings
    composition.build_runtime_application=lambda settings:fake_app
    maintenance_process.http_runtime_settings=lambda settings:settings
    monkeypatch.setitem(sys.modules,"jason_runtime.composition",composition)
    monkeypatch.setitem(sys.modules,"jason_runtime.maintenance_process",
                        maintenance_process)
    monkeypatch.setattr(issuance,"prepare_review",
                        lambda app,**fields:
                        emitted.append((app,fields)) or {"status":"reviewed_not_approved"})
    argv=["native_objective_issuance","--component","approval-infrastructure",
          "--prepare-review","--candidate-sha","a"*40,
          "--reviewed-sha","a"*40,"--rollback-sha","b"*40,
          "--action-id",issuance.FIRST_TRUST_V1[0],
          "--scope-schema-id",issuance.FIRST_TRUST_V1[1]]
    monkeypatch.setattr(sys,"argv",argv)
    issuance.main()
    assert json.loads(capsys.readouterr().out)["status"]=="reviewed_not_approved"
    assert emitted==[(fake_app,dict(component="approval-infrastructure",
          candidate="a"*40, reviewed="a"*40, rollback="b"*40,
          action_id=issuance.FIRST_TRUST_V1[0],
          scope_schema_id=issuance.FIRST_TRUST_V1[1], selection_policy=None))]
    emitted.clear()
    monkeypatch.setattr(sys,"argv",[*argv[:-1],"other-v1"])
    with pytest.raises(SystemExit):
        issuance.main()
    assert emitted==[]


@pytest.fixture
def simulated_root_native_directory(tmp_path, monkeypatch):
    """Exercise the review path in CI without assuming installed host services.

    The unit test supplies Root-custody metadata only to the selected
    caller. Actual UID0/production closure checks remain in the native tests.
    """
    from tools import owner_objective_current_install as installed
    target=tmp_path/"installed-native"
    target.mkdir()
    class NativePath:
        uid=0
        gid=0
        mode=0o040755

        def lstat(self):
            return SimpleNamespace(st_uid=self.uid, st_gid=self.gid,
                                   st_mode=self.mode)

        def __str__(self):
            return str(target)
    native=NativePath()
    monkeypatch.setattr(installed,"NATIVE",native)
    monkeypatch.setattr(sys,"path",list(sys.path))
    return native


def test_sealed_initial_teams_review_cli_returns_only_exact_original_profile(
    monkeypatch,capsys,simulated_root_native_directory
):
    from tools import owner_objective_current_install as installed
    from tools import owner_objective_current_install_plan as p
    from tools import owner_objective_initial_anchor_teams as bridge
    from types import SimpleNamespace
    from contextlib import nullcontext
    import json,sys
    candidate="a"*40
    previous="b"*40
    material={"component_id":"approval-infrastructure","steps":[]}
    profile=SimpleNamespace(material=lambda:material,sha256="c"*64)
    dummy=SimpleNamespace(path=p.CONFIG,before=json.dumps(
        {"source_sha":previous}).encode())
    scope=dict(action=p.INITIAL_ANCHOR_ACTION,scope_schema_id=p.INITIAL_ANCHOR_SCHEMA)
    plan=SimpleNamespace(files=[dummy],digest="d"*64,scope=lambda:scope,
                         source_sha=candidate)
    host=SimpleNamespace(lock=lambda:nullcontext(),inspect=lambda:plan)
    monkeypatch.setattr(installed,"verify_bundle",lambda *args,**kwargs:p)
    monkeypatch.setattr(installed,"InitialAnchorHost",lambda *args:host)
    monkeypatch.setattr(bridge,"reviewed_profile",lambda plan:profile)
    monkeypatch.setattr(p,"initial_anchor_offer",lambda plan:{"scope":scope})
    original=p.canonical(p.initial_anchor_offer(plan))
    reads=[]
    monkeypatch.setattr(installed,"read",lambda path,*args,**kwargs:
                        reads.append(path) or original)
    monkeypatch.setattr(sys,"argv",["current_install","--candidate",candidate,
                        "--reviewed",candidate,"--review-initial-teams",
                        "--rollback",previous])
    installed.main()
    result=json.loads(capsys.readouterr().out)
    assert result==dict(scope=scope,profile=material,profile_sha256=profile.sha256)
    assert reads==[p.INITIAL_ANCHOR_OFFER]
    monkeypatch.setattr(sys,"argv",["current_install","--candidate",candidate,
                        "--reviewed",candidate,"--review-initial-teams",
                        "--rollback","f"*40])
    with pytest.raises(PermissionError,match="ROLLBACK"):
        installed.main()
    assert reads[-1]==p.INITIAL_ANCHOR_OFFER


def test_signed_root_preflight_requires_original_store_profile_and_intent_absent(
    monkeypatch,capsys,simulated_root_native_directory
):
    from tools import owner_objective_current_install as installed
    from tools import owner_objective_current_install_plan as p
    from tools import owner_objective_initial_anchor_teams as bridge
    from contextlib import nullcontext
    from types import SimpleNamespace
    import json,sys
    candidate="a"*40
    scope=dict(action=p.INITIAL_ANCHOR_ACTION,scope_schema_id=p.INITIAL_ANCHOR_SCHEMA)
    plan=SimpleNamespace(digest="b"*64,scope=lambda:scope)
    profile=SimpleNamespace(material=lambda:{"component_id":"approval-infrastructure"},
                            sha256="c"*64)
    host=SimpleNamespace(lock=lambda:nullcontext(),inspect=lambda:plan,
                         _path=lambda plan,suffix:p.LEDGER/("b"*64+"."+suffix+".json"))
    offer={"exact":scope}
    review=dict(component_id="approval-infrastructure",
                profile_sha256=profile.sha256,
                scope=scope,profile=profile.material())
    pointer={k:review[k] for k in ("component_id","profile_sha256")}
    orig=p.canonical(offer)
    def exact_read(path,*args,**kwargs):
        if path==p.INITIAL_ANCHOR_OFFER:
            return orig
        if path.name=="review-approval-infrastructure.json":
            return p.canonical(pointer)
        if path.name=="review-approval-infrastructure-"+profile.sha256+".json":
            return p.canonical(review)
        raise AssertionError("unexpected original Root file "+str(path))
    monkeypatch.setattr(installed,"verify_bundle",lambda *args,**kwargs:p)
    monkeypatch.setattr(installed,"InitialAnchorHost",lambda *args:host)
    monkeypatch.setattr(installed,"read",exact_read)
    monkeypatch.setattr(p,"initial_anchor_offer",lambda plan:offer)
    monkeypatch.setattr(bridge,"reviewed_profile",lambda plan:profile)
    monkeypatch.setattr(installed.os.path,"lexists",lambda path:False)
    cli=["current_install","--candidate",candidate,"--reviewed",candidate,
         "--preflight-initial-teams","--scope",plan.digest]
    monkeypatch.setattr(sys,"argv",cli)
    installed.main()
    assert json.loads(capsys.readouterr().out)=={"ready":True}
    monkeypatch.setattr(sys,"argv",cli[:-1]+["f"*64])
    with pytest.raises(PermissionError,match="EXACT_PREFLIGHT"):
        installed.main()
    monkeypatch.setattr(sys,"argv",cli)
    monkeypatch.setattr(installed,"read",lambda path,*args,**kwargs:
                        b'{"changed":true}' if path.name=="review-approval-infrastructure.json"
                        else exact_read(path,*args,**kwargs))
    with pytest.raises(PermissionError,match="REGISTERED_REVIEW"):
        installed.main()


@pytest.mark.parametrize("uid,gid,mode",[
    (1000,0,0o040755),
    (0,1000,0o040755),
    (0,0,0o040775),
    (0,0,0o100444),
])
def test_review_refuses_foreign_or_writable_native_source_before_inspection(
    monkeypatch,simulated_root_native_directory,uid,gid,mode
):
    from tools import owner_objective_current_install as installer
    simulated_root_native_directory.uid=uid
    simulated_root_native_directory.gid=gid
    simulated_root_native_directory.mode=mode
    monkeypatch.setattr(installer,"verify_bundle",lambda *args,**kwargs:object())
    monkeypatch.setattr(installer,"InitialAnchorHost",lambda *args,**kwargs:
                        pytest.fail("unsafe native directory reached live inspection"))
    monkeypatch.setattr(sys,"argv",[
        "current_install","--candidate","a"*40,"--reviewed","a"*40,
        "--review-initial-teams","--rollback","b"*40])
    with pytest.raises(PermissionError,match="INITIAL_TEAMS_SHARED_SOURCE_CUSTODY"):
        installer.main()


def test_root_git_blob_disables_untrusted_replace_refs_and_interactive_prompts(monkeypatch):
    from types import SimpleNamespace
    calls=[]
    monkeypatch.setattr(once.subprocess,"run",lambda argv,**kwargs:
                        calls.append((argv,kwargs)) or
                        SimpleNamespace(returncode=0,stdout=b"trusted"))
    assert once.git_blob("a"*40,"tools/owner_objective_root_worker.py")==b"trusted"
    argv,kwargs=calls[0]
    assert argv[:3]==["/usr/bin/git","-c",
                      "safe.directory="+str(once.SOURCE_REPO)]
    assert argv[-3:]==["cat-file","blob",
                       "a"*40+":tools/owner_objective_root_worker.py"]
    assert kwargs["env"]["GIT_NO_REPLACE_OBJECTS"]=="1"
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"]=="0"
    assert kwargs["env"]["GIT_CONFIG_NOSYSTEM"]=="1"


def test_v1_stage_preimport_verification_rejects_unbounded_revision_before_git(
    monkeypatch
):
    from tools import owner_objective_root_worker as worker
    import subprocess
    monkeypatch.setattr(subprocess,"run",lambda *args,**kwargs:
                        pytest.fail("unbounded revision reached privileged Git"))
    for revision in ("not-a-sha","f"*39,"../"*15,"a"*41):
        with pytest.raises(PermissionError,match="INITIAL_CANDIDATE_SHA"):
            worker.verified_first_trust_review_stage(revision)


def test_v1_stage_preimport_verification_requires_protected_original_git_origin(
    monkeypatch
):
    from tools import owner_objective_root_worker as worker
    from types import SimpleNamespace
    import subprocess
    seen=[]
    def fake(argv,**kwargs):
        seen.append((argv,kwargs))
        return SimpleNamespace(returncode=0,stdout=b"https://foreign.invalid/repo.git\n")
    monkeypatch.setattr(subprocess,"run",fake)
    with pytest.raises(PermissionError,match="INITIAL_ORIGIN_CHANGED"):
        worker.verified_first_trust_review_stage("a"*40)
    assert len(seen)==1
    env=seen[0][1]["env"]
    assert env["GIT_NO_REPLACE_OBJECTS"]=="1"
    assert env["GIT_CONFIG_NOSYSTEM"]=="1"
    assert env["GIT_TERMINAL_PROMPT"]=="0"


def test_v1_stage_preimport_verification_rejects_changed_protected_main(
    monkeypatch
):
    from tools import owner_objective_root_worker as worker
    from types import SimpleNamespace
    import subprocess
    called=[]
    def fake(argv,**kwargs):
        called.append(argv)
        if "get-url" in argv:
            return SimpleNamespace(returncode=0,stdout=
                b"https://github.com/al-teamaot-com/jason.git\n")
        return SimpleNamespace(returncode=0,stdout=
            ("f"*40+"\trefs/heads/main\n").encode())
    monkeypatch.setattr(subprocess,"run",fake)
    with pytest.raises(PermissionError,match="INITIAL_PROTECTED_MAIN_CHANGED"):
        worker.verified_first_trust_review_stage("a"*40)
    assert len(called)==2


def test_v1_stage_preimport_verification_never_executes_unreviewed_missing_files(
    tmp_path,monkeypatch
):
    from tools import owner_objective_root_worker as worker
    from types import SimpleNamespace
    import subprocess
    monkeypatch.setattr(worker,"TRUSTED",tmp_path/"trusted")
    candidate="a"*40
    original=(tmp_path/("first-trust-stage-"+candidate[:12]))
    original.mkdir()
    called=[]
    def fake(argv,**kwargs):
        called.append(argv)
        if "get-url" in argv:
            return SimpleNamespace(returncode=0,
                stdout=b"https://github.com/al-teamaot-com/jason.git\n")
        return SimpleNamespace(returncode=0,
            stdout=(candidate+"\trefs/heads/main\n").encode())
    monkeypatch.setattr(subprocess,"run",fake)
    with pytest.raises(PermissionError,match="INITIAL_(ROOT_STAGE_DIRECTORY|FIXED_STAGE_INVENTORY)"):
        worker.verified_first_trust_review_stage(candidate)
    assert len(called)==2


def test_original_first_trust_teams_claim_never_enters_legacy_maintenance_handoff(
    tmp_path, monkeypatch
):
    """The signed claim is retained by Root; the independent installer owns its effect."""
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    from tools.scoped_backport_release import digest
    from tools import scoped_backport_coordinated
    component="approval-infrastructure"
    action="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR"
    schema="initial-independent-anchor-admission-v1"
    scope=dict(action=action,scope_schema_id=schema,
               source_sha="a"*40,reviewed_sha="a"*40)
    profile=ReviewedNativeProfile(
        component_id=component,policy_digest="b"*64,
        title="One first-trust install",impact="Exact sealed Root handoff",
        exclusions="No generic maintenance transition",
        maximum_lifetime_seconds=900,
        steps=(dict(capability_name="release.approval.maintenance.refresh",
                    capability_version="1.0.0",
                    arguments=dict(component_id=component,candidate_sha="a"*40,
                        rollback_sha="d"*40,scope_sha256=digest(scope),
                        manifest_sha256="e"*64,action_id=action,
                        scope_schema_id=schema)),))
    reviewed=dict(scope=scope,profile=profile.material(),profile_sha256=profile.sha256)
    obj=worker.ApprovalInfrastructureObjective(reviewed,{"policy_digest":"b"*64,
                                                  "maintenance_contract_version":"1.0.0"})
    assert obj._initial_teams_first_root is True
    monkeypatch.setattr(worker,"PRIVATE",tmp_path)
    monkeypatch.setattr(worker,"open_directory_no_links",
                        lambda *_:pytest.fail("first trust invoked V1 maintenance"))
    monkeypatch.setattr(worker,"put_at",
                        lambda *_,**__:pytest.fail("first trust wrote maintenance handoff"))
    monkeypatch.setattr(scoped_backport_coordinated,"teams_reference",
                        lambda approval,**_:dict(claim_id=approval["claim_id"]))
    accepted=[]
    claim={"claim_id":"f"*64}
    with pytest.raises(PermissionError,match="INITIAL_SIGNED_TEAMS_ROOT_PENDING"):
        obj.execute(claim,reauthorize=lambda:accepted.append(claim) or claim)
    assert accepted==[claim]
    assert not list(tmp_path.iterdir())
    bad=dict(claim,claim_id="0"*64)
    with pytest.raises(PermissionError,match="MAINTENANCE_CLAIM_CHANGED"):
        obj.execute(claim,reauthorize=lambda:bad)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("invalid", [
    None, "missing_claim", "terminal_claim", "wrong_scope", "wrong_manifest",
    "wrong_signed_envelope", "wrong_registered_offer",
])
def test_original_claim_checks_existing_signed_root_claim_before_scope_inspection(
    tmp_path, monkeypatch, invalid
):
    """The one-use bootstrap must isolate its own authentic claim before inspection."""
    import json
    from tools import scoped_backport_coordinated as co

    approval = APPROVAL
    reference = dict(BODY["reference"], approval_id=approval)
    scope = {"source_sha": CANDIDATE, "reviewed_sha": CANDIDATE,
             "operation": "exact"}
    canonical = lambda row: json.dumps(
        row, sort_keys=True, separators=(",", ":")).encode()
    from hashlib import sha256
    digest = sha256(canonical(scope)).hexdigest()
    manifest_digest = "e" * 64
    args = dict(component_id="approval-infrastructure",
                candidate_sha=CANDIDATE, rollback_sha="b" * 40,
                scope_sha256=digest, manifest_sha256=manifest_digest,
                action_id="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                scope_schema_id="initial-independent-anchor-admission-v1")
    action = dict(capability_name="release.approval.maintenance.refresh",
                  capability_version="1.0.0", arguments=args)
    proposal = {"scope": dict(scope), "profile": {"steps": [action]},
                "profile_sha256": "f" * 64}
    if invalid == "wrong_registered_offer":
        proposal["scope"]["reviewed_sha"] = "0" * 40
    envelope = {"message_id": "signed-owner"}
    retained_envelope = {"message_id": "forged"} if invalid == "wrong_signed_envelope" else envelope
    published = dict(scope=scope, scope_sha256=digest,
                     manifest_sha256=manifest_digest,
                     candidate_sha=CANDIDATE, reviewed_sha=CANDIDATE,
                     rollback_sha="b" * 40,
                     action_id="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                     scope_schema_id="initial-independent-anchor-admission-v1")
    fake_plan = SimpleNamespace(digest=digest, scope=lambda: scope)
    profile = SimpleNamespace(sha256="f" * 64, material=lambda: proposal["profile"])
    events = []
    class OriginalStore:
        def reviewed_offer(self, component):
            assert component == "approval-infrastructure"
            return proposal
        def _plan(self, identifier):
            assert identifier == approval
            return tmp_path / identifier
        def _read(self, path):
            return {"signed_envelope": retained_envelope}
        def historical_native_claim(self, **kw):
            events.append("root_claim")
            assert kw["approval_id"] == approval
            assert kw["signed_envelope"] == retained_envelope
            if invalid == "missing_claim":
                raise FileNotFoundError("no original Root claim")
            claim = dict(approval_id=approval, step_index=0,
                         step_material=dict(action, arguments=dict(args)))
            if invalid == "wrong_scope":
                claim["step_material"]["arguments"]["scope_sha256"] = "0" * 64
            elif invalid == "wrong_manifest":
                claim["step_material"]["arguments"]["manifest_sha256"] = "0" * 64
            elif invalid == "wrong_signed_envelope":
                raise PermissionError("ORIGINAL_DECISION_CHANGED")
            return claim, ({"status": "verified"} if invalid == "terminal_claim" else None)

    store = OriginalStore()
    def verify_prewrites(self):
        events.append("inspect")
        assert getattr(self, "_initial_root_claim", None) is not None
        own = self._initial_root_claim
        assert own["reference"] == reference
        assert own["scope_sha256"] == digest
        assert own["manifest_sha256"] == manifest_digest
        return fake_plan

    class Operator:
        def __init__(self, *args):
            pass
        def lock(self):
            return nullcontext()
        inspect = verify_prewrites

    installed = SimpleNamespace(
        verify_bundle=lambda *args, **kwargs: object(),
        InitialAnchorHost=Operator,
        read=lambda *args, **kwargs: canonical(published))
    root_plan = SimpleNamespace(
        ANCHOR=tmp_path / "anchor",
        INITIAL_ANCHOR_OFFER=tmp_path / "offer",
        INITIAL_ANCHOR_OFFER_MAX_BYTES=262144,
        OWNER_POLICY=tmp_path / "owner-policy",
        INITIAL_ANCHOR_ACTION="ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
        INITIAL_ANCHOR_SCHEMA="initial-independent-anchor-admission-v1",
        canonical=canonical, hash_bytes=lambda data: sha256(data).hexdigest(),
        initial_anchor_offer=lambda plan: published)
    authenticator = object()
    anchor = SimpleNamespace(
        verify_anchor=lambda: ({"schema_version": "1.0"},
                               SimpleNamespace(ANCHOR=root_plan.ANCHOR)),
        context=lambda *args: (
            {"operations": ["approval-infrastructure"]}, store,
            {"authenticator": authenticator,
             "allowed_machine_identities": frozenset({"root-signer"}),
             "current_owner_identity": lambda *args: "owner"}))
    signed = SimpleNamespace(
        COMPONENT="approval-infrastructure",
        CONTRACT=("release.approval.maintenance.refresh", "1.0.0"),
        require_installed_signed_teams_only_channel=lambda: None,
        reviewed_profile=lambda _: profile,
        retained_original_claim=lambda **kwargs: reference)
    monkeypatch.setattr(co, "teams_reference",
                        lambda *args, **kwargs: reference)
    runtime = (installed, root_plan, anchor, signed,
               SimpleNamespace(), lambda row: row)
    if invalid:
        with pytest.raises((PermissionError, FileNotFoundError)):
            once.original_claim(runtime, candidate=CANDIDATE,
                                scope_sha256=digest, approval_id=approval)
        assert "inspect" not in events
        return
    result = once.original_claim(runtime, candidate=CANDIDATE,
                                 scope_sha256=digest, approval_id=approval)
    assert result[-1]["scope_sha256"] == digest
    assert result[-1]["reference"] == reference
    assert events == ["root_claim", "inspect"]
