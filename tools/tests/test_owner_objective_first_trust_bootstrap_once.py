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


def test_original_claim_revision_can_only_be_selected_for_signed_recovery(monkeypatch):
    monkeypatch.setattr(once, "root_source",
                        lambda *a, **k: pytest.fail("unverified root source imported"))
    with pytest.raises(PermissionError, match="ORIGINAL_SOURCE_RECOVERY_ONLY"):
        once.main(["--candidate", CANDIDATE, "--scope", SCOPE,
                   "--original-candidate", "0" * 40, "--inspect"])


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
    assert [event[0] if isinstance(event, tuple) else event for event in events] == [
        "owner", "dispatch"]
    assert events[1][1] == BODY
    assert events[1][2]["files_sha256"] == {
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
    def changed(*args):
        raise PermissionError("ROOT_CURRENT_BEFORE_IMAGE_CHANGED")
    runtime[4].dispatch_initial_teams_handoff = changed
    with pytest.raises(PermissionError, match="ROOT_CURRENT_BEFORE_IMAGE_CHANGED"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: events.append("owner"))
    assert events == ["owner"]

def test_foreign_handoff_blocks_double_submission(monkeypatch):
    runtime, events = ready(monkeypatch)
    monkeypatch.setattr(once.os.path, "lexists", lambda path: True)
    runtime[0].read = lambda *args: b"foreign-handoff"
    with pytest.raises(PermissionError, match="PREEXISTING_ROOT_HANDOFF_REQUIRES_RECOVERY"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: events.append("owner"))
    assert events == ["owner"]

def test_exact_existing_unconsumed_handoff_requires_original_recovery(monkeypatch):
    runtime, events = ready(monkeypatch)
    monkeypatch.setattr(once.os.path, "lexists", lambda path: True)
    with pytest.raises(PermissionError, match="PREEXISTING_ROOT_HANDOFF_REQUIRES_RECOVERY"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: events.append("owner"))
    assert events == ["owner"]

def test_terminal_failure_never_claims_completion_or_issues_new_vote(monkeypatch):
    runtime, events = ready(monkeypatch)
    runtime[4].dispatch_initial_teams_handoff = lambda *args: (
        (_ for _ in ()).throw(PermissionError("ROOT_ORIGINAL_CLAIM_INVALID")))
    with pytest.raises(PermissionError, match="ROOT_ORIGINAL_CLAIM_INVALID"):
        once.execute(runtime, CANDIDATE, SCOPE, APPROVAL,
                     owner_auth=lambda: events.append("owner"))
    assert events == ["owner"]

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
    p.ANCHOR_HANDOFF.write_text(__import__("json").dumps(BODY))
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


def test_new_reviewed_recovery_source_cannot_replace_original_signed_claim(tmp_path, monkeypatch):
    runtime, events, original = recovery_fixture(tmp_path)
    original_revision = "a" * 40
    original.source_sha = original.reviewed_sha = original_revision
    monkeypatch.setattr(once, "require_protected_main",
                        lambda source: events.append(("checked_current_main", source)))
    monkeypatch.setattr(once.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(once.sys.stdout, "isatty", lambda: True)
    result = once.recover(runtime, CANDIDATE, SCOPE, APPROVAL,
                          original_candidate=original_revision,
                          owner_auth=lambda: events.append(("owner_entra_authenticated", True)))
    assert result["status"] == "initial_anchor_admission_rollback_verified"
    assert events[0] == ("checked_current_main", CANDIDATE)
    assert events[1][1] == dict(candidate_sha=original_revision,
        reviewed_sha=original_revision, scope_sha256=SCOPE, approval_id=APPROVAL)
    assert events[2] == ("owner_entra_authenticated", True)
    assert events[3][0] == "recover"
    with pytest.raises(PermissionError, match="ORIGINAL_CONSUMED_SIGNED_INTENT_CHANGED"):
        once.recover(runtime, CANDIDATE, SCOPE, APPROVAL,
                     original_candidate="b" * 40,
                     owner_auth=lambda: pytest.fail("foreign claim triggered Owner login"))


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
    # Inspection selects the independently installed Root namespace. Fail
    # this real CLI regression if staged Teams imports occur beforehand.
    import builtins
    observed=[]
    def inspect():
        observed.append("root_inspected")
        return plan
    original_import=builtins.__import__
    def import_checked(name, globals=None, locals=None, fromlist=(), level=0):
        if name=="tools.owner_objective_initial_anchor_teams" and fromlist and "reviewed_profile" in fromlist:
            assert observed==["root_inspected"],"signed Teams imported before installed Root proof"
            observed.append("signed_module_imported")
        return original_import(name,globals,locals,fromlist,level)
    monkeypatch.setattr(builtins,"__import__",import_checked)
    host=SimpleNamespace(lock=lambda:nullcontext(),inspect=inspect)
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
    assert observed==["root_inspected","signed_module_imported"]
    result=json.loads(capsys.readouterr().out)
    assert result==dict(scope=scope,profile=material,profile_sha256=profile.sha256)
    assert reads==[p.INITIAL_ANCHOR_OFFER]
    observed.clear()
    monkeypatch.setattr(sys,"argv",["current_install","--candidate",candidate,
                        "--reviewed",candidate,"--review-initial-teams",
                        "--rollback","f"*40])
    with pytest.raises(PermissionError,match="ROLLBACK"):
        installed.main()
    assert reads[-1]==p.INITIAL_ANCHOR_OFFER
    assert observed==["root_inspected","signed_module_imported"]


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
    # The fixture is the idle original Root queue, not a native execute.
    # Separate security tests validate the real queued packet custody/shape.
    monkeypatch.setattr(installed,"original_inflight_initial_signed_id",
                        lambda plan:None)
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
    monkeypatch.setattr(installed,"read",exact_read)
    monkeypatch.setattr(installed.os.path,"lexists",
                        lambda path: path == host._path(plan,"intent"))
    with pytest.raises(PermissionError,match="INITIAL_SIGNED_TEAMS_ALREADY_CONSUMED"):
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


# The physical Root/systemd ports below use private UID1000 files and a service
# state machine. Plan construction, original Ed25519 decision, Root store,
# bootstrap, dispatcher, host, and idle predicate are the production functions.
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import stat
import types

from test_pmv4_teams_objective_admission import case as lifecycle_gateway_case, NOW
from test_owner_objective_initial_anchor import initial_args
from tools import owner_objective_current_install as lifecycle_install
from tools import owner_objective_current_install_plan as lifecycle_plan
from tools import owner_objective_initial_anchor_teams as lifecycle_signed
from tools import owner_objective_initial_anchor_teams_host as lifecycle_host
from tools import owner_objective_maintenance_anchor as lifecycle_anchor
from tools.owner_objective_authority_enrollment import reference_fields
from tools.pmv4_teams_objective_store import RootObjectiveStore


@pytest.fixture
def signed_lifecycle(lifecycle_gateway_case, tmp_path, monkeypatch):
    p = lifecycle_plan
    private = tmp_path / "private-system"
    private.mkdir()
    repo = Path(__file__).resolve().parents[2]

    def mapped(value):
        if isinstance(value, Path) and value.is_absolute():
            return private / str(value).lstrip("/")
        if isinstance(value, dict):
            return {mapped(key): mapped(item) for key, item in value.items()}
        if isinstance(value, tuple):
            return tuple(mapped(item) for item in value)
        return value

    for name, value in list(vars(p).items()):
        replacement = mapped(value)
        if replacement != value:
            monkeypatch.setattr(p, name, replacement)

    def safe(path):
        path = Path(path)
        assert path == private or private in path.parents
        assert not path.is_symlink()
        return path

    def put(path, raw, mode):
        path = safe(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        path.chmod(mode)

    def read(path, uid, mode, maximum=1_000_000, empty=False, **kwargs):
        path = safe(path)
        info = path.lstat()
        assert uid in (0, 1000)
        assert stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
        assert info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == mode
        raw = path.read_bytes()
        assert (0 if empty else 1) <= len(raw) <= maximum
        return raw

    def root_dir(path):
        safe(path)
        assert path.is_dir()

    monkeypatch.setattr(lifecycle_install, "read", read)
    monkeypatch.setattr(lifecycle_install, "root_dir", root_dir)
    monkeypatch.setattr(lifecycle_anchor, "pinned_bytes",
        lambda path, mode=0o444, maximum=2_000_000: read(path, 0, mode, maximum))

    args = initial_args()
    args["reviewed_sha"] = args["source_sha"]
    owner_raw = (repo / "config/jason-owner-authorization-profile.json").read_bytes()
    args["evidence"]["unchanged_files"][str(p.OWNER_POLICY)] = p.hash_bytes(owner_raw)
    from tools import owner_objective_journal_admission as lifecycle_journal
    from test_owner_objective_journal_admission import PrivateJournal
    from test_owner_objective_initial_anchor import v1_enrollment_fixture
    disk = PrivateJournal(tmp_path / "journal")
    monkeypatch.setattr(lifecycle_journal, "_JournalHost", lambda: disk)
    args["evidence"]["journal_admission"] = lifecycle_journal.inspect_before()
    ticket = args["evidence"]["journal_admission"]["producer_before"]["jason-pmv4-ticket-core"]["container_id"]
    original_ticket = disk.ticket_owner
    disk.ticket_owner = lambda: dict(original_ticket(), container_id=ticket)
    args["evidence"]["native"].update(staged_release="release-" + "f"*16,
        staged_scope="6"*64,
        peers={name: {"image": state["image"], "started_at": state["started_at"], "running": True}
               for name, state in args["evidence"]["consumer_states"].items()})
    plan = p.build_initial_anchor_plan(**args)
    original_enrollment = p.build_enrollment_plan(**v1_enrollment_fixture())
    policy = next(change.after for change in original_enrollment.activation_files
                  if change.path == p.APPROVAL_POLICY)
    put(p.APPROVAL_POLICY, policy, 0o600)
    for change in plan.files:
        if change.before is not None:
            put(change.path, change.before, change.mode)
    put(p.OWNER_POLICY, owner_raw, 0o444)
    put(lifecycle_signed.RELEASE_POLICY if private in lifecycle_signed.RELEASE_POLICY.parents
        else private / "release-policy.json",
        b'{"schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}',
        0o644)
    monkeypatch.setattr(lifecycle_signed, "RELEASE_POLICY", private / "release-policy.json")
    p.LEDGER.mkdir(parents=True, exist_ok=True)
    for name in args["evidence"]["enrollment_records"]:
        suffix = name[len(args["evidence"]["enrollment_scope"]):]
        put(p.LEDGER / name, suffix.encode(), 0o400)
    for name in ("requests", "staging", "results", "processed"):
        (p.SPOOL / name).mkdir(parents=True, exist_ok=True)
    p.PRIVATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    p.PRIVATE.chmod(0o700)
    store = RootObjectiveStore(root=p.PRIVATE, production=False)
    profile = lifecycle_signed.reviewed_profile(plan)
    registry = dict(policy_digest=profile.policy_digest,
        allowed_components=frozenset({lifecycle_signed.COMPONENT}),
        registered_profiles=(profile,))
    enrolled, envelope, sign, gateway_verify = lifecycle_gateway_case
    material = deepcopy(enrolled["material"])
    material["requests"] = [{**material["requests"][0],
        **profile.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=profile.policy_digest,
        allowed_capabilities=[lifecycle_signed.CONTRACT[0]],
        expires_at=(NOW + timedelta(minutes=10)).isoformat())
    aid = enrolled["approval_id"]
    staged = store.stage(approval_id=aid, material=material,
        at=NOW-timedelta(seconds=10), allowed_requesters=frozenset({p.SERVICE}),
        native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid,
        provider_message_id=enrolled["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    ports = dict(gateway_verify.ports, **registry)
    claim = store.claim(approval_id=aid, step_index=0, signed_envelope=envelope,
        at=NOW, verify_ports=ports, native_preflight=lambda *_: True)
    store.retain_reviewed_offer(scope=plan.scope(), profile=profile, at=NOW)
    offer = p.canonical(p.initial_anchor_offer(plan))
    put(p.INITIAL_ANCHOR_OFFER, offer, 0o444)
    put(p.LEDGER / (plan.digest + ".initial-offer.json"), offer, 0o400)
    cfg = json.loads(next(change.before for change in plan.files if change.path == p.CONFIG))
    pins = json.loads(next(change.before for change in plan.files if change.path == p.ANCHOR_CONFIG))
    units = {p.UNITS[0]: "inactive", p.UNITS[1]: "active"}
    events, locks, queued = [], [], []
    timing = SimpleNamespace(now=NOW, race=True, injected=False, near=False, near_injected=False)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return timing.now

    monkeypatch.setattr(lifecycle_host, "datetime", Clock)
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "clock",
                        staticmethod(lambda: timing.now))
    monkeypatch.setattr(lifecycle_install, "state", lambda unit: units[unit])

    @contextmanager
    def host_lock(self):
        events.append("host-lock")
        try:
            yield SimpleNamespace(poll=lambda: None)
        finally:
            events.append("host-unlock")

    @contextmanager
    def anchor_lock(module):
        assert module is p and not locks
        locks.append("anchor")
        events.append("anchor-lock")
        try:
            yield
        finally:
            locks.pop()
            events.append("anchor-unlock")

    def enqueue_receipt(observation_id, *, foreign=False, operation="receipt"):
        message = dict(schema_version="1.0", operation=operation, approval_id=aid,
            step_index=0, signed_envelope=deepcopy(envelope), observation_id=observation_id)
        if foreign:
            message["approval_id"] = "planapproval-" + "f"*32
        raw = p.canonical(message)
        packet = p.SPOOL / "requests" / (p.hash_bytes(raw) + ".json")
        put(packet, raw, 0o600)
        queued.append(packet)
        return packet

    def inspect(self):
        lifecycle_install.need(self._review_executor_ready(),
                               "INITIAL_EXISTING_EXECUTOR_IDLE")
        observed = {change.path: (read(change.path, change.uid, change.mode,
                                      maximum=16_000_000)
                                 if change.path.exists() else None)
                    for change in plan.files}
        current = p.build_initial_anchor_plan(**{**args, "observed": observed})
        events.append("inspect-before")
        if locks and timing.race and not timing.injected:
            timing.injected = True
            units[p.UNITS[0]] = "activating"
            enqueue_receipt("a"*32)
            events.append("periodic-receipt-start")
        return current

    monkeypatch.setattr(lifecycle_install.Host, "lock", host_lock)
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "inspect", inspect)
    monkeypatch.setattr(lifecycle_install, "verify_bundle", lambda *a, **kw: p)
    monkeypatch.setattr(lifecycle_anchor, "verify_anchor", lambda: (pins, p))
    monkeypatch.setattr(lifecycle_anchor, "context", lambda *a, **kw: (cfg, store, ports))
    monkeypatch.setattr(lifecycle_anchor, "exclusive", anchor_lock)
    source = lifecycle_signed.sealed_initial_source_admission(
        candidate_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha)
    monkeypatch.setattr(once.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(once.sys.stdout, "isatty", lambda: True)

    def authenticate():
        events.append("owner-auth")
        # Actual decision and current Owner remain checked by original_claim
        # and SignedInitialAnchorDecision; this port replaces browser I/O only.
        assert ports["current_owner_identity"](p.TENANT, p.OWNER_OID) == p.OWNER

    def runtime(module=lifecycle_host):
        return lifecycle_install, p, lifecycle_anchor, lifecycle_signed, module, reference_fields

    return SimpleNamespace(p=p, plan=plan, store=store, profile=profile, aid=aid,
        claim=claim, envelope=envelope, pins=pins, ports=ports, cfg=cfg, units=units,
        events=events, queued=queued, timing=timing, read=read, put=put,
        owner_auth=authenticate, runtime=runtime, source=source, repo=repo,
        args=args, disk=disk, private=private, enqueue_receipt=enqueue_receipt)


@pytest.fixture
def native_lifecycle(signed_lifecycle, tmp_path, monkeypatch):
    """Actual native transaction/store/settlement; disposable hardware ports."""
    import sqlite3
    from tools import owner_objective_root_worker as worker
    c = signed_lifecycle
    p, plan = c.p, c.plan
    original = c.store._read(c.store._plan(c.aid) / "verified-decision.json")
    enrollment = c.store._read(c.store._plan(c.aid) / "enrollment.json")
    material = enrollment["material"]
    p.APPROVAL_DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(p.APPROVAL_DB) as db:
        db.execute("CREATE TABLE universal_plan_requests(approval_id TEXT,material_json TEXT)")
        db.execute("INSERT INTO universal_plan_requests VALUES(?,?)", (c.aid, json.dumps(material)))
        db.execute("CREATE TABLE universal_plan_progress(approval_id TEXT,state TEXT,progress_json TEXT)")
        db.execute("INSERT INTO universal_plan_progress VALUES(?,?,?)", (c.aid, "indeterminate",
            json.dumps(dict(reason_code="native_readback_ObjectiveRootRequestDenied",
                            completed_steps=0, current_execution_id=c.aid+"-0"))))
        db.execute("CREATE TABLE plan_proposals(approval_id TEXT,proposal_json TEXT)")
        db.execute("INSERT INTO plan_proposals VALUES(?,?)", (c.aid,
            json.dumps(dict(approval_id=c.aid, scope=material["scope"]))))
        db.execute("CREATE TABLE approval_decision_receipts(approval_id TEXT,response_json TEXT)")
        response = dict(approval_id=c.aid, decision="approve", channel="microsoft_teams",
            authentication_evidence_hash=original["evidence_sha256"],
            channel_response_id=c.envelope["message_id"], approver_identity_id=p.OWNER,
            decided_at=NOW.isoformat())
        db.execute("INSERT INTO approval_decision_receipts VALUES(?,?)", (c.aid, json.dumps(response)))
        db.execute("CREATE TABLE plan_grants(approval_id TEXT,plan_id TEXT,approver TEXT,"
                   "fingerprint TEXT,scope_json TEXT,decided_at TEXT)")
        db.execute("INSERT INTO plan_grants VALUES(?,?,?,?,?,?)",
            (c.aid, "plan-"+c.aid, p.OWNER, original["plan_fingerprint"],
             json.dumps(material["scope"]), NOW.isoformat()))
        db.execute("CREATE TABLE universal_plan_step_results(approval_id TEXT)")
        db.execute("CREATE TABLE approval_continuation_claims(approval_id TEXT)")
    reference = {name: c.claim[name] for name in (
        "approval_id", "plan_fingerprint", "step_index", "claim_id", "owner_evidence_sha256")}
    before_inspect = lifecycle_install.InitialAnchorHost.inspect

    def inspect(host):
        lifecycle_install.need(host._review_executor_ready(), "INITIAL_EXISTING_EXECUTOR_IDLE")
        host._initial_root_claim = dict(reference=reference, scope_sha256=plan.digest,
            manifest_sha256=p.initial_anchor_offer(plan)["manifest_sha256"])
        host._initial_root_claim_record = dict(status="indeterminate")
        # The actual canonical own-claim guard runs before every reconstructed
        # hardware snapshot. Neither receipt/grant validation nor queue gates
        # are replaced with an always-successful fixture.
        host._settled({})
        return before_inspect(host)

    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "inspect", inspect)
    monkeypatch.setattr(lifecycle_install, "datetime", lifecycle_host.datetime)
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "_freeze",
                        lambda self, **kwargs: plan.evidence["freeze_sha256"])

    def identity(host, grants, **kwargs):
        assert tuple(grants) == tuple(plan.grants)
        lifecycle_install.need(c.ports["current_owner_identity"](p.TENANT, p.OWNER_OID) == p.OWNER,
                               "INITIAL_OWNER_POLICY_CHANGED")

    monkeypatch.setattr(lifecycle_install.Host, "identity", identity)
    states = deepcopy(plan.evidence["consumer_states"])
    loaded = {name: json.loads(next(file.before for file in plan.files
                                    if file.path == p.REGISTRATION))
              for name in p.INITIAL_ANCHOR_CONSUMERS}
    c.states = states
    def container(host, name):
        value = states[name]
        current = {key: value[key] for key in value if key != "application_pid"}
        return dict(Id=value["id"], Name="/"+name,
                    State=dict(Running=value["running"], Health={"Status":"healthy"})), current
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "_container", container)

    def systemctl(*args):
        if args == ("stop", p.UNITS[1], p.UNITS[0]) and c.timing.near and not c.timing.near_injected:
            c.timing.near_injected = True
            assert (p.LEDGER / (c.aid + ".initial-teams-consumed.json")).exists()
            assert (p.LEDGER / (plan.digest + ".intent.json")).exists()
            assert not p.ANCHOR_HANDOFF.exists()
            c.enqueue_receipt("b"*32, foreign=c.timing.near == "foreign")
            c.units[p.UNITS[0]] = "activating"
            c.events.append("near-quiescence-receipt")
        c.events.append(("systemctl", *args))
        if args[0] in ("stop", "start"):
            for unit in args[1:]:
                c.units[unit] = "inactive" if args[0] == "stop" else "active"
        if args[0] == "is-enabled":
            return b"enabled\n"
        return b""
    monkeypatch.setattr(lifecycle_install, "systemctl", systemctl)

    actual_write = lifecycle_install.write_root
    def write_root(path, before, after, mode):
        if path == p.ANCHOR_HANDOFF:
            assert (p.LEDGER / (c.aid + ".initial-teams-consumed.json")).exists()
            assert (p.LEDGER / (plan.digest + ".intent.json")).exists()
            assert all(c.units[unit] == "inactive" for unit in p.UNITS)
            c.events.append("transport-after-durable-intent-and-quiescence")
        return actual_write(path, before, after, mode)
    monkeypatch.setattr(lifecycle_install, "write_root", write_root)

    def run(*args, **kwargs):
        if lifecycle_install.INITIAL_SETTLED_NATIVE_PROBE in args:
            return b"{}"
        if lifecycle_install.INITIAL_PROTECTED_NATIVE_PROBE in args:
            observed = native_observation(None)
            observed.pop("retained_plans")
            return p.canonical(observed)
        if args[-1] == "--verify-only":
            c.events.append("verify-installed-anchor")
            return b"{}"
        assert args[0] == "/usr/bin/docker", args
        action = args[1]
        identity = args[2] if action == "start" else args[-1] if action == "stop" else args[4]
        name = next(name for name, value in states.items() if value["id"] == identity)
        if action in ("start", "stop"):
            c.events.append((action, name))
            states[name]["running"] = action == "start"
            if action == "start":
                states[name]["host_pid"] += 1
                states[name]["application_pid"] += 1
                states[name]["started_at"] = c.timing.now.isoformat()
                loaded[name] = json.loads(p.REGISTRATION.read_bytes())
            return b""
        assert action == "exec" and args[-2] == lifecycle_install.INITIAL_NATIVE_HEALTH
        reg = loaded[name]
        proof = dict(schema_version="1.0", status="ready",
            process_id=states[name]["application_pid"], workflow_ready=True,
            registered_contracts=reg["contracts"])
        for prefix, value in (("loaded", reg), ("current", json.loads(p.REGISTRATION.read_bytes()))):
            proof.update({prefix+"_"+key: value[key]
                for key in ("source_sha", "policy_digest", "requester_identity_id", "contracts")})
            proof[prefix+"_approval_policy_digest"] = p.hash_bytes(p.APPROVAL_POLICY.read_bytes())
        body = dict(status="ok", native_approval=proof)
        if name == "jason-mcp-pilot":
            body.update(service="jason-mcp", mode="read-only", write_tools_enabled=False,
                        write_capabilities=[], mcp_path="/mcp")
        return p.canonical(dict(http_status=200, body=body))

    def native_observation(host):
        observed = deepcopy(plan.evidence["native"])
        for name, value in states.items():
            observed["peers"][name].update(started_at=value["started_at"],
                                          running=value["running"])
        return observed

    monkeypatch.setattr(lifecycle_install, "run", run)
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "native_observation", native_observation)
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "gates",
                        lambda self: deepcopy(plan.evidence["gates"]))

    def create_directory(host, path, uid, mode):
        assert uid == 0 and path in plan.directories
        assert not path.exists()
        path.mkdir(mode=mode)
    monkeypatch.setattr(lifecycle_install.Host, "create_directory", create_directory)
    for path, mode in ((p.SPOOL/"requests", 0o700), (p.SPOOL/"staging", 0o700),
                       (p.RESULTS, 0o755), (p.PRIVATE/"processed", 0o700)):
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(mode)
    monkeypatch.setattr(worker, "PRIVATE", p.PRIVATE)
    monkeypatch.setattr(worker, "_INITIAL_FIRST_TRUST_OFFER", p.INITIAL_ANCHOR_OFFER)
    monkeypatch.setattr(worker, "_INITIAL_FIRST_TRUST_LEDGER", p.LEDGER)
    monkeypatch.setattr(worker, "datetime", lifecycle_host.datetime)
    monkeypatch.setattr(worker, "root_read", lambda path, mode=0o600, maximum=196608:
                        c.read(path, 0, mode, maximum))
    staged_host = c.private / "sealed-stage/tools/owner_objective_initial_anchor_teams_host.py"
    staged_worker = staged_host.with_name("owner_objective_root_worker.py")
    c.put(staged_worker, next(file.after for file in plan.files if file.path ==
                             p.TRUSTED / "tools/owner_objective_root_worker.py"), 0o444)
    monkeypatch.setattr(lifecycle_host, "__file__", str(staged_host))
    actual_module = importlib.util.module_from_spec
    class QueueCustodyPort(types.ModuleType):
        def __getattribute__(self, name):
            value = super().__getattribute__(name)
            if name == "drain_one":
                return lambda config, context, **kwargs: value(config, context,
                    **dict(kwargs, request_uid=os.getuid(), result_uid=os.getuid()))
            return value
    def queue_module(spec):
        module = actual_module(spec)
        if spec.name == "_jason_initial_signed_receipt_queue":
            module.__class__ = QueueCustodyPort
        return module
    monkeypatch.setattr(importlib.util, "module_from_spec", queue_module)
    actual_drain = worker.drain_one
    def drain(config, context, **kwargs):
        # Substitute only physical custody UID in the disposable queue.
        return actual_drain(config, context, **dict(kwargs,
            request_uid=os.getuid(), result_uid=os.getuid()))
    monkeypatch.setattr(worker, "drain_one", drain)
    handler = worker.ApprovalInfrastructureObjective(
        c.store.reviewed_offer(lifecycle_signed.COMPONENT), c.cfg)
    operations = worker.RegisteredNativeOperations((
        worker.NativeOperationBinding(c.profile, handler),))
    context = (c.store, operations, c.ports, {}, p.canonical)

    def ordinary_receipt():
        assert not c.p.ANCHOR_HANDOFF.exists()
        assert not any(event == "anchor-lock" for event in c.events[-1:])
        while worker.drain_one(c.cfg, context, spool=p.SPOOL, private=p.PRIVATE,
                results_directory=p.RESULTS, processed_directory=p.PRIVATE/"processed"):
            pass
        c.units[p.UNITS[0]] = "inactive"
        c.events.append("ordinary-receipt-drained")

    elapsed = [0]
    def sleep(seconds):
        elapsed[0] += seconds
        c.timing.now += timedelta(seconds=seconds)
        ordinary_receipt()
    monkeypatch.setattr(once, "time", SimpleNamespace(
        monotonic=lambda: elapsed[0], sleep=sleep))
    health_clock = [0]
    def health_monotonic():
        health_clock[0] += 1000
        return health_clock[0]
    monkeypatch.setattr(lifecycle_install, "time", SimpleNamespace(
        monotonic=health_monotonic, sleep=lambda _: None))
    c.ordinary_receipt = ordinary_receipt
    c.reference = reference
    return c


def test_signed_lifecycle_admits_after_periodic_receipt_with_one_authentication(native_lifecycle):
    c = native_lifecycle
    c.timing.near = True
    result = once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                          owner_auth=c.owner_auth)
    assert result == dict(status="initial_anchor_admission_verified",
                         scope_sha256=c.plan.digest, original_teams=True)
    assert c.events.count("owner-auth") == 1
    assert c.events.count("ordinary-receipt-drained") == 1
    assert c.store.status(approval_id=c.aid)["state"] == "verified_complete"
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert all(file.path.read_bytes() == file.after for file in c.plan.files)
    assert not tuple((c.p.SPOOL/"requests").iterdir())
    assert c.units == {c.p.UNITS[0]: "inactive", c.p.UNITS[1]: "active"}
    assert c.disk.saved["phase"] == "resumed"
    assert c.events.count("near-quiescence-receipt") == 1
    assert c.events.count("transport-after-durable-intent-and-quiescence") == 1
    assert len(c.queued) == 2
    for packet in c.queued:
        response = json.loads((c.p.RESULTS/packet.name).read_bytes())
        assert response["request_id"] == packet.stem
        assert response["status"] == "denied"
        assert response["execution_state"] == "indeterminate"
        assert (c.p.PRIVATE/"processed"/packet.name).exists()
    # A lost caller response after transport cleanup reuses the completed
    # original claim and native journal, without a second authentication.
    before = {path: path.read_bytes() for path in c.p.LEDGER.iterdir()}
    recovered = once.recover(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid)
    assert recovered == result
    assert c.events.count("owner-auth") == 1
    assert {path: path.read_bytes() for path in c.p.LEDGER.iterdir()} == before
    assert not c.p.ANCHOR_HANDOFF.exists()


@pytest.mark.parametrize("changed", ["expiry", "owner", "source", "foreign_queue", "foreign_handoff"])
def test_signed_lifecycle_preintent_change_cannot_publish_transport_or_authority(
    native_lifecycle, monkeypatch, changed
):
    c = native_lifecycle
    c.timing.race = False
    expected_files = {}
    foreign = None
    def authenticate():
        nonlocal foreign
        c.owner_auth()
        if changed == "expiry":
            c.timing.now += timedelta(minutes=11)
        elif changed == "owner":
            c.ports["current_owner_identity"] = lambda *_: "foreign-owner"
        elif changed == "source":
            current = json.loads(c.p.CONFIG.read_bytes())
            current["source_sha"] = "0"*40 if current["source_sha"] != "0"*40 else "1"*40
            c.put(c.p.CONFIG, c.p.canonical(current), 0o600)
        elif changed == "foreign_queue":
            foreign = c.enqueue_receipt("f"*32, foreign=True)
            # This case keeps the foreign work queued for the whole bound.
            # Separately, the ordinary-drain tests prove a completed packet
            # does not end the already authenticated invocation.
            def wait_without_drain(seconds):
                c.timing.now += timedelta(seconds=seconds)
            monkeypatch.setattr(once, "time", SimpleNamespace(
                monotonic=lambda: c.timing.now.timestamp(), sleep=wait_without_drain))
        else:
            foreign = c.p.ANCHOR_HANDOFF
            c.put(foreign, b'{"scope_sha256":"foreign"}', 0o400)
        expected_files.update({file.path: file.path.read_bytes() if file.path.exists() else None
                               for file in c.plan.files})
    with pytest.raises(PermissionError):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert c.events.count("owner-auth") == 1
    assert not (c.p.LEDGER / (c.aid + ".initial-teams-consumed.json")).exists()
    assert not (c.p.LEDGER / (c.plan.digest + ".intent.json")).exists()
    assert not (c.p.LEDGER / (c.plan.digest + ".result.json")).exists()
    assert {file.path: file.path.read_bytes() if file.path.exists() else None
            for file in c.plan.files} == expected_files
    assert not any(isinstance(event, tuple) and event[0] in ("systemctl", "stop", "start")
                   for event in c.events)
    if foreign is None:
        assert not c.p.ANCHOR_HANDOFF.exists()
    else:
        assert foreign.exists()
        if changed == "foreign_queue":
            assert not (c.p.PRIVATE / "processed" / foreign.name).exists()
            assert not (c.p.RESULTS / foreign.name).exists()
    assert c.store.status(approval_id=c.aid)["state"] == "indeterminate"


def test_signed_lifecycle_foreign_receipt_at_quiescence_is_preserved(native_lifecycle):
    c = native_lifecycle
    c.timing.race = False
    c.timing.near = "foreign"
    with pytest.raises(PermissionError, match="ROOT_FIRST_TRUST_BOOTSTRAP_CONSUMED_ROOT_ATTEMPT_REQUIRES_RECOVERY"):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=c.owner_auth)
    assert c.events.count("owner-auth") == 1
    assert len(c.queued) == 1
    packet = c.queued[0]
    assert packet.exists()
    assert not (c.p.RESULTS / packet.name).exists()
    assert not (c.p.PRIVATE / "processed" / packet.name).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)
    assert (c.p.LEDGER / (c.aid + ".initial-teams-consumed.json")).exists()
    assert c.store.status(approval_id=c.aid)["state"] == "indeterminate"


@pytest.mark.parametrize("boundary", ["consumed_before_intent", "intent_before_transport"])
def test_signed_lifecycle_interrupted_consumption_retains_original_recovery(
    native_lifecycle, monkeypatch, boundary
):
    c = native_lifecycle
    c.timing.race = False
    consumed = c.p.LEDGER / (c.aid + ".initial-teams-consumed.json")
    intent = c.p.LEDGER / (c.plan.digest + ".intent.json")
    original_write = lifecycle_install.write_root
    class PowerLoss(RuntimeError):
        pass
    def interrupted(path, before, after, mode):
        if boundary == "intent_before_transport" and path == c.p.ANCHOR_HANDOFF:
            raise PowerLoss("before original transport publication")
        result = original_write(path, before, after, mode)
        if boundary == "consumed_before_intent" and path == consumed:
            raise PowerLoss("after original consumption fsync")
        return result
    monkeypatch.setattr(lifecycle_install, "write_root", interrupted)
    with pytest.raises(PowerLoss):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=c.owner_auth)
    retained = consumed.read_bytes()
    assert intent.exists() == (boundary == "intent_before_transport")
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)
    restored, reference = lifecycle_signed.restore_teams_initial_anchor_intent(json.loads(retained))
    assert restored == c.plan and reference == c.reference
    monkeypatch.setattr(lifecycle_install, "write_root", original_write)
    result = once.recover(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid)
    assert result == dict(status="initial_anchor_admission_rollback_verified",
                         scope_sha256=c.plan.digest, original_teams=True)
    assert c.events.count("owner-auth") == 1
    assert consumed.read_bytes() == intent.read_bytes() == retained
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)
    assert c.store.status(approval_id=c.aid)["state"] == "verified_rolled_back"


def test_signed_receipt_loader_preserves_canonical_legacy_worker(native_lifecycle, monkeypatch):
    from tools import owner_objective_root_worker as worker
    c = native_lifecycle
    c.timing.race = False
    row = lifecycle_signed.teams_initial_anchor_intent(
        plan=c.plan, reference=c.reference, accepted_at=NOW.isoformat())
    c.put(c.p.LEDGER / (c.aid + ".initial-teams-consumed.json"), c.p.canonical(row), 0o400)
    c.put(c.p.LEDGER / (c.plan.digest + ".intent.json"), c.p.canonical(row), 0o400)
    for unit in c.units:
        c.units[unit] = "inactive"
    for state in c.states.values():
        state["running"] = False
    packet = c.enqueue_receipt("c"*32)
    canonical = sys.modules["tools.owner_objective_root_worker"]
    process = worker.process
    classes = worker.RegisteredNativeOperations, worker.NativeOperationBinding
    def legacy_drain(config, context, *, spool, private, results_directory, processed_directory):
        pytest.fail("the canonical legacy queue must not receive the new selector")
    monkeypatch.setattr(worker, "drain_one", legacy_drain)
    decision = lifecycle_signed.SignedInitialAnchorDecision(
        store=c.store, approval_id=c.aid, signed_envelope=c.envelope,
        verify_ports=c.ports, clock=lambda: c.timing.now)
    host = lifecycle_host.TeamsInitialAnchorHost(c.p, c.plan.source_sha,
        c.plan.reviewed_sha, decision=decision, pinned_generation=c.source)
    host._initial_row = row
    with host.lock():
        host._settle_initial_receipts(c.plan)
    assert sys.modules["tools.owner_objective_root_worker"] is canonical
    assert worker.process is process and worker.drain_one is legacy_drain
    assert (worker.RegisteredNativeOperations, worker.NativeOperationBinding) == classes
    assert "_jason_initial_signed_receipt_queue" not in sys.modules
    assert not packet.exists()
    assert (c.p.PRIVATE / "processed" / packet.name).exists()
    response = json.loads((c.p.RESULTS / packet.name).read_bytes())
    assert response["request_id"] == packet.stem
    assert response["status"] == "denied" and response["execution_state"] == "indeterminate"
    assert c.store.status(approval_id=c.aid)["state"] == "indeterminate"


@pytest.mark.parametrize("change", ["removed", "extant", "broken_symlink", "custody"])
def test_original_receipt_classifier_only_tolerates_completed_unlink(
    signed_lifecycle, monkeypatch, change
):
    c = signed_lifecycle
    packet = c.enqueue_receipt("d"*32)
    reference = {name: c.claim[name] for name in (
        "approval_id", "plan_fingerprint", "step_index", "claim_id", "owner_evidence_sha256")}
    original_read = lifecycle_install.read
    def raced_read(path, *args, **kwargs):
        if path != packet:
            return original_read(path, *args, **kwargs)
        if change == "custody":
            raise PermissionError("IMMUTABLE_CUSTODY_CHANGED")
        if change == "removed":
            path.unlink()
        elif change == "broken_symlink":
            path.unlink()
            path.symlink_to(path.with_name("absent-target"))
        raise FileNotFoundError(path)
    monkeypatch.setattr(lifecycle_install, "read", raced_read)
    body = dict(scope_sha256=c.plan.digest, reference=reference)
    if change == "removed":
        assert once.original_receipts_only(c.runtime(), body) is True
        assert not os.path.lexists(packet)
    else:
        error = PermissionError if change == "custody" else FileNotFoundError
        with pytest.raises(error):
            once.original_receipts_only(c.runtime(), body)
        assert os.path.lexists(packet)
    assert not c.p.RESULTS.exists() or not tuple(c.p.RESULTS.iterdir())
    assert not (c.p.PRIVATE / "processed").exists() or not tuple(
        (c.p.PRIVATE / "processed").iterdir())


def test_signed_queue_busy_retry_releases_lock_before_fresh_preflight(
    native_lifecycle, monkeypatch
):
    c = native_lifecycle
    c.timing.race = False
    original_inspect = lifecycle_install.InitialAnchorHost.inspect
    reasons = []
    class BeforeConsumption(RuntimeError):
        pass
    def inspect(host):
        try:
            current = original_inspect(host)
        except PermissionError as exc:
            reasons.append(str(exc))
            raise
        if "ordinary-receipt-drained" in c.events:
            raise BeforeConsumption("fresh actual settlement passed after ordinary drain")
        return current
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "inspect", inspect)
    def authenticate():
        c.owner_auth()
        c.enqueue_receipt("e"*32)
        assert c.units[c.p.UNITS[0]] == "inactive"
    with pytest.raises(BeforeConsumption):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert reasons == ["NATIVE_OBJECTIVE_INSTALL_INITIAL_BOOTSTRAP_QUEUE_BUSY"]
    assert c.events.count("owner-auth") == 1
    assert c.events.count("ordinary-receipt-drained") == 1
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER / (c.aid + ".initial-teams-consumed.json")).exists()
    assert not (c.p.LEDGER / (c.plan.digest + ".intent.json")).exists()
    assert not tuple((c.p.SPOOL / "requests").iterdir())
    packet = c.queued[0]
    assert (c.p.PRIVATE / "processed" / packet.name).exists()
    response = json.loads((c.p.RESULTS / packet.name).read_bytes())
    assert response["status"] == "denied" and response["execution_state"] == "indeterminate"
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)


@pytest.mark.parametrize("observation", ["foreign_receipt", "readback"])
def test_signed_lifecycle_waits_for_busy_observation_with_one_authentication(
    native_lifecycle, monkeypatch, observation
):
    c = native_lifecycle
    c.timing.race = False
    original = {name: (c.store.root/c.aid/name).read_bytes()
                for name in ("enrollment.json", "verified-decision.json", "claim-0.json")}
    pending = {}
    def authenticate():
        c.owner_auth()
        packet = c.enqueue_receipt("d"*32, foreign=observation == "foreign_receipt",
            operation="readback" if observation == "readback" else "receipt")
        pending.update(path=packet, raw=packet.read_bytes())
        c.units[c.p.UNITS[0]] = "activating"
    class BeforeConsumption(RuntimeError):
        pass
    original_authorize = lifecycle_signed.SignedInitialAnchorDecision.authorize
    authorized = []
    def authorize(decision, plan, **kwargs):
        reference = original_authorize(decision, plan, **kwargs)
        assert "ordinary-receipt-drained" in c.events
        authorized.append(reference)
        raise BeforeConsumption("fresh original authorization passed after ordinary drain")
    monkeypatch.setattr(lifecycle_signed.SignedInitialAnchorDecision, "authorize", authorize)
    with pytest.raises(BeforeConsumption):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert authorized == [c.reference]
    assert c.events.count("owner-auth") == 1
    assert c.events.count("ordinary-receipt-drained") == 1
    packet = pending["path"]
    assert not packet.exists()
    assert (c.p.PRIVATE/"processed"/packet.name).read_bytes() == pending["raw"]
    assert json.loads((c.p.RESULTS/packet.name).read_bytes())["status"] == "denied"
    assert {name: (c.store.root/c.aid/name).read_bytes() for name in original} == original
    assert c.store.status(approval_id=c.aid)["state"] == "indeterminate"
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER/(c.aid+".initial-teams-consumed.json")).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)


def test_busy_observation_wait_preserves_deadline_and_has_no_native_effect(
    native_lifecycle, monkeypatch
):
    c = native_lifecycle
    c.timing.race = False
    elapsed = [0]
    def sleep(seconds):
        elapsed[0] += seconds
        c.timing.now += timedelta(seconds=seconds)
    monkeypatch.setattr(once, "time", SimpleNamespace(
        monotonic=lambda: elapsed[0], sleep=sleep))
    def authenticate():
        c.owner_auth()
        c.enqueue_receipt("e"*32, foreign=True)
        c.units[c.p.UNITS[0]] = "activating"
    with pytest.raises(PermissionError, match="INITIAL_EXISTING_EXECUTOR_IDLE"):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert elapsed[0] == 120
    assert c.events.count("owner-auth") == 1
    assert c.events.count("anchor-lock") == 1
    assert "ordinary-receipt-drained" not in c.events
    packet = c.queued[0]
    assert packet.exists()
    assert not (c.p.PRIVATE/"processed"/packet.name).exists()
    assert not (c.p.RESULTS/packet.name).exists()
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER/(c.aid+".initial-teams-consumed.json")).exists()
    assert not (c.p.LEDGER/(c.plan.digest+".intent.json")).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)
    assert not any(isinstance(event, tuple) and event[0] in ("systemctl", "stop", "start")
                   for event in c.events)


def test_busy_observation_wait_does_not_suppress_packet_custody_failure(
    native_lifecycle, monkeypatch
):
    c = native_lifecycle
    c.timing.race = False
    original_read = lifecycle_install.read
    def read(path, *args, **kwargs):
        if path.parent == c.p.SPOOL/"requests":
            raise PermissionError("BUSY_PACKET_CUSTODY_CHANGED")
        return original_read(path, *args, **kwargs)
    monkeypatch.setattr(lifecycle_install, "read", read)
    monkeypatch.setattr(once.time, "sleep",
                        lambda _: pytest.fail("custody failure was treated as transient"))
    def authenticate():
        c.owner_auth()
        c.enqueue_receipt("f"*32, foreign=True)
        c.units[c.p.UNITS[0]] = "activating"
    with pytest.raises(PermissionError, match="BUSY_PACKET_CUSTODY_CHANGED"):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert c.events.count("owner-auth") == 1
    assert c.queued[0].exists()
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER/(c.aid+".initial-teams-consumed.json")).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)


@pytest.mark.parametrize("changed", ["owner", "expiry", "source"])
def test_busy_observation_wait_revalidates_authority_after_ordinary_drain(
    native_lifecycle, monkeypatch, changed
):
    c = native_lifecycle
    c.timing.race = False
    ordinary_sleep = once.time.sleep
    expected_files = {}
    def sleep(seconds):
        ordinary_sleep(seconds)
        if changed == "owner":
            c.ports["current_owner_identity"] = lambda *_: "foreign-owner"
        elif changed == "expiry":
            c.timing.now += timedelta(minutes=11)
        else:
            current = json.loads(c.p.CONFIG.read_bytes())
            current["source_sha"] = "0"*40 if current["source_sha"] != "0"*40 else "1"*40
            c.put(c.p.CONFIG, c.p.canonical(current), 0o600)
        expected_files.update({file.path: file.path.read_bytes() if file.path.exists() else None
                               for file in c.plan.files})
    monkeypatch.setattr(once.time, "sleep", sleep)
    def authenticate():
        c.owner_auth()
        c.enqueue_receipt("1"*32, foreign=True)
        c.units[c.p.UNITS[0]] = "activating"
    with pytest.raises(PermissionError):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert c.events.count("owner-auth") == 1
    assert c.events.count("ordinary-receipt-drained") == 1
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER/(c.aid+".initial-teams-consumed.json")).exists()
    assert not (c.p.LEDGER/(c.plan.digest+".intent.json")).exists()
    assert {file.path: file.path.read_bytes() if file.path.exists() else None
            for file in c.plan.files} == expected_files
    assert not any(isinstance(event, tuple) and event[0] in ("systemctl", "stop", "start")
                   for event in c.events)


def test_busy_observation_never_waits_after_original_durable_consumption(
    native_lifecycle, monkeypatch
):
    c = native_lifecycle
    c.timing.race = False
    consumed = c.p.LEDGER/(c.aid+".initial-teams-consumed.json")
    retained = c.p.canonical(lifecycle_signed.teams_initial_anchor_intent(
        plan=c.plan, reference=c.reference, accepted_at=NOW.isoformat()))
    original_inspect = lifecycle_install.InitialAnchorHost.inspect
    def inspect(host):
        try:
            return original_inspect(host)
        except PermissionError as exc:
            if str(exc) == "NATIVE_OBJECTIVE_INSTALL_INITIAL_EXISTING_EXECUTOR_IDLE":
                c.put(consumed, retained, 0o400)
            raise
    monkeypatch.setattr(lifecycle_install.InitialAnchorHost, "inspect", inspect)
    monkeypatch.setattr(once.time, "sleep",
                        lambda _: pytest.fail("durable consumption entered the pre-intent wait"))
    def authenticate():
        c.owner_auth()
        c.enqueue_receipt("2"*32, foreign=True)
        c.units[c.p.UNITS[0]] = "activating"
    with pytest.raises(PermissionError, match="CONSUMED_ROOT_ATTEMPT_REQUIRES_RECOVERY"):
        once.execute(c.runtime(), c.plan.source_sha, c.plan.digest, c.aid,
                     owner_auth=authenticate)
    assert c.events.count("owner-auth") == 1
    assert c.queued[0].exists()
    assert consumed.read_bytes() == retained
    assert not c.p.ANCHOR_HANDOFF.exists()
    assert not (c.p.LEDGER/(c.plan.digest+".intent.json")).exists()
    assert all((file.path.read_bytes() if file.path.exists() else None) == file.before
               for file in c.plan.files)


def test_original_teams_predecessor_finds_root_native_without_pythonpath(tmp_path):
    """Reproduce the sealed `python -I -B` historical-predecessor import.

    The stage is a namespace package and intentionally lacks the independently
    installed native module. Use the real method's AST, not an adjusted copy;
    the synthetic native root only supplies the pre-existing read-only import.
    """
    import subprocess
    import sys
    from pathlib import Path

    stage = tmp_path / "sealed-stage"
    native = tmp_path / "installed-native"
    (stage / "tools").mkdir(parents=True)
    (native / "tools").mkdir(parents=True)
    (stage / "tools/owner_objective_initial_anchor_teams.py").write_text(
        "from tools.scoped_backport_coordinated import teams_reference\n"
        "def restore_teams_initial_anchor_intent(row):\n"
        "    raise RuntimeError('ORIGINAL_TEAMS_IMPORT_REACHED')\n"
    )
    (stage / "tools/owner_objective_maintenance_anchor.py").write_text(
        "# Existing independently pinned fixed Root anchor.\n"
    )
    (native / "tools/scoped_backport_coordinated.py").write_text(
        "teams_reference = object()\n"
    )
    source = Path(__file__).resolve().parents[1] / "owner_objective_current_install.py"
    script = '''
import ast
import importlib.util
import sys
from pathlib import Path

stage, native, source = map(Path, sys.argv[1:])
sys.path.insert(0, str(stage))
assert importlib.util.find_spec("tools.scoped_backport_coordinated") is None
node = ast.parse(source.read_text())
cls = next(n for n in node.body if isinstance(n, ast.ClassDef) and n.name == "RefreshHost")
method = next(n for n in cls.body if isinstance(n, ast.FunctionDef)
              and n.name == "_initial_teams_predecessor")
proxy = ast.ClassDef(name="OriginalHistoryProbe", bases=[], keywords=[],
                     body=[method], decorator_list=[])
module = ast.fix_missing_locations(ast.Module(body=[proxy], type_ignores=[]))
trusted = []
def root_dir(path):
    assert path in (native, native / "tools") and path.is_dir()
    trusted.append(path)
context = {"sys": sys, "NATIVE": native, "root_dir": root_dir}
exec(compile(module, str(source), "exec"), context)
probe = context["OriginalHistoryProbe"]()
probe.p = object()
probe._installed_original_anchor = lambda: type("Installed",(),{"verify_anchor": lambda self: ({},None)})()
try:
    probe._initial_teams_predecessor({})
except RuntimeError as exc:
    assert str(exc) == "ORIGINAL_TEAMS_IMPORT_REACHED", repr(exc)
else:
    raise AssertionError("historical Teams import did not run")
assert trusted == [native, native / "tools"], trusted
spec = importlib.util.find_spec("tools.scoped_backport_coordinated")
assert spec is not None and Path(spec.origin) == native / "tools/scoped_backport_coordinated.py"
print("ORIGINAL_SIGNED_TEAMS_ISOLATED_IMPORT=PASS")
'''
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, str(stage), str(native), str(source)],
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "ORIGINAL_SIGNED_TEAMS_ISOLATED_IMPORT=PASS" in result.stdout


def test_historical_root_anchor_resolves_independent_installed_file(tmp_path, monkeypatch):
    """Historical proof loads the fixed installed anchor, never its staged twin."""
    from types import SimpleNamespace
    from tools import owner_objective_current_install as install

    entry = tmp_path / "independent-anchor" / "tools" / "owner_objective_maintenance_anchor.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("ORIGINAL_ANCHOR_SENTINEL = True\n")
    calls = []
    def pinned_read(path, uid, mode, maximum=1_000_000):
        calls.append((path, uid, mode, maximum))
        assert path == entry and (uid, mode) == (0, 0o444)
        return entry.read_bytes()
    monkeypatch.setattr(install, "read", pinned_read)
    host = object.__new__(install.RefreshHost)
    host.p = SimpleNamespace(active_anchor=lambda:entry.parent.parent)
    loaded = host._installed_original_anchor()
    assert loaded.__file__ == str(entry)
    assert loaded.ORIGINAL_ANCHOR_SENTINEL is True
    assert calls == [(entry, 0, 0o444, 1_000_000)]


def test_historical_teams_store_selected_after_installed_anchor_verification(tmp_path):
    """The real historical inspection method must not cache the staged Root store."""
    import subprocess
    import sys
    from pathlib import Path

    stage = tmp_path / "reviewed-stage"
    installed = tmp_path / "installed-anchor"
    native = tmp_path / "installed-native"
    for p in (stage / "tools", installed / "tools", native / "tools"):
        p.mkdir(parents=True)
    (stage / "tools/owner_objective_initial_anchor_teams.py").write_text(
        "from tools.pmv4_teams_objective_store import SOURCE\n"
        "def restore_teams_initial_anchor_intent(row):\n"
        "    raise RuntimeError('selected:' + SOURCE)\n"
    )
    (stage / "tools/pmv4_teams_objective_store.py").write_text("SOURCE='STAGED_REJECTED'\n")
    (installed / "tools/pmv4_teams_objective_store.py").write_text("SOURCE='INSTALLED_TRUSTED'\n")
    source = Path(__file__).resolve().parents[1] / "owner_objective_current_install.py"
    script = '''
import ast
import sys
from pathlib import Path
stage, installed, native, source = map(Path, sys.argv[1:])
sys.path.insert(0,str(stage))
import tools
node = ast.parse(source.read_text())
cls = next(x for x in node.body if isinstance(x,ast.ClassDef) and x.name=="RefreshHost")
method = next(x for x in cls.body if isinstance(x,ast.FunctionDef)
              and x.name=="_initial_teams_predecessor")
proxy = ast.ClassDef(name="HistoricalProbe",bases=[],keywords=[],body=[method],decorator_list=[])
module = ast.fix_missing_locations(ast.Module(body=[proxy],type_ignores=[]))
class Installed:
    def verify_anchor(self):
        sys.path[:0]=[str(installed),str(native)]
        return {"trusted":True},None
class Host:
    def _installed_original_anchor(self):
        return Installed()
context={"sys":sys,"NATIVE":native,"root_dir":lambda p:None}
exec(compile(module,str(source),"exec"),context)
probe=context["HistoricalProbe"]()
probe._installed_original_anchor=Host()._installed_original_anchor
probe.p=object()
try:
    probe._initial_teams_predecessor({})
except RuntimeError as exc:
    assert str(exc)=="selected:INSTALLED_TRUSTED",str(exc)
else:
    raise AssertionError("historical source import missing")
assert Path(sys.modules["tools.pmv4_teams_objective_store"].__file__)==installed/"tools/pmv4_teams_objective_store.py"
assert Path(sys.modules["tools.owner_objective_initial_anchor_teams"].__file__)==stage/"tools/owner_objective_initial_anchor_teams.py"
print('SIGNED_HISTORY_STORE_MODULE=INSTALLED_PINNED')
'''
    result = subprocess.run(
        [sys.executable,"-I","-B","-c",script,str(stage),str(installed),str(native),str(source)],
        capture_output=True,text=True,timeout=20,
    )
    assert result.returncode==0,result.stderr
    assert 'SIGNED_HISTORY_STORE_MODULE=INSTALLED_PINNED' in result.stdout

# Owner-selected Entra path uses the same signed proof and Root handoff,
# but cannot turn Teams-only, missing or expired evidence into authority.
MCP_ID = "owner-mcp-" + "7"*32


def mcp_ready_fixture(tmp_path, *, channel="legacy_oauth_owner", bad_proof=False):
    events=[]
    approval=Path("/var/lib/jason/authority/scoped-backport-release/owner-approvals/mcp-fixture.json")
    policy_path=Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
    root_offer=Path("/root/immutable-offer.json")
    plan=SimpleNamespace(digest=SCOPE)
    source=SimpleNamespace(ANCHOR=Path("/root/original-anchor"),
                           INITIAL_ANCHOR_OFFER=root_offer,
                           INITIAL_ANCHOR_OFFER_MAX_BYTES=4096,
                           LEDGER=tmp_path,
                           canonical=lambda obj:b"fixed-offer",
                           initial_anchor_offer=lambda p:{"scope_sha256":p.digest},
                           initial_anchor_receipt_path=lambda digest,oid:approval,
                           validate_initial_anchor_receipt=lambda p,e:
                               {"payload":{"approval_id":MCP_ID}})
    class Host:
        def lock(self):return nullcontext()
        def inspect(self):return plan
        def _verify_proof(self,*args,**kw):
            events.append("proof-verified")
            if bad_proof:raise PermissionError("OWNER_SIGNATURE_DENIED")
            return {"owner_oid":"verified"}
        def apply_initial(self,*args):
            events.append("signed-root-apply")
            return "initial_anchor_admission_verified"
    host=Host()
    def read(path,uid,mode,maximum=None):
        if path==policy_path:
            return __import__("json").dumps({
                "schema_version":"1.0","production_freeze":False,
                "release_approval_channel":channel}).encode()
        if path==root_offer:return b"fixed-offer"
        if path==approval:return b'{"source":"signed-owner-proof"}'
        raise AssertionError("unexpected file access")
    install=SimpleNamespace(verify_bundle=lambda *args,**kw:object(),
                            InitialAnchorHost=lambda *args:host,
                            read=read)
    anchor=SimpleNamespace(verify_anchor=lambda:(
        {"schema_version":"1.0"},SimpleNamespace(ANCHOR=source.ANCHOR)))
    return (install,source,anchor,None,None,None),events


def test_mcp_owner_proof_checked_before_existing_owner_login(tmp_path,monkeypatch):
    runtime,events=mcp_ready_fixture(tmp_path)
    monkeypatch.setattr(once.sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(once.sys.stdout,"isatty",lambda:True)
    result=once.execute_mcp(runtime,CANDIDATE,SCOPE,MCP_ID,
                            owner_auth=lambda:events.append("owner-entra-login"))
    assert result["owner_mcp"] is True
    assert result["status"]=="initial_anchor_admission_verified"
    assert events==["proof-verified","owner-entra-login","signed-root-apply"]


@pytest.mark.parametrize("channel,bad_proof",[
    ("signed_teams_owner_only",False),
    ("legacy_oauth_owner",True),
    ("other",False),
])
def test_mcp_initial_denies_bad_channel_or_proof_before_owner_login(
    tmp_path,monkeypatch,channel,bad_proof
):
    runtime,events=mcp_ready_fixture(tmp_path,channel=channel,bad_proof=bad_proof)
    monkeypatch.setattr(once.sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(once.sys.stdout,"isatty",lambda:True)
    with pytest.raises(PermissionError):
        once.execute_mcp(runtime,CANDIDATE,SCOPE,MCP_ID,
                         owner_auth=lambda:pytest.fail("unverified owner login"))
    assert "signed-root-apply" not in events


def test_mcp_owner_login_failure_never_enters_root_transaction(tmp_path,monkeypatch):
    runtime,events=mcp_ready_fixture(tmp_path)
    monkeypatch.setattr(once.sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(once.sys.stdout,"isatty",lambda:True)
    with pytest.raises(PermissionError,match="OWNER_LOGIN_DENIED"):
        once.execute_mcp(runtime,CANDIDATE,SCOPE,MCP_ID,
                         owner_auth=lambda:(_ for _ in ()).throw(
                             PermissionError("OWNER_LOGIN_DENIED")))
    assert events==["proof-verified"]


def test_mcp_noninteractive_root_promotion_denied(tmp_path,monkeypatch):
    runtime,events=mcp_ready_fixture(tmp_path)
    monkeypatch.setattr(once.sys.stdin,"isatty",lambda:False)
    monkeypatch.setattr(once.sys.stdout,"isatty",lambda:False)
    with pytest.raises(PermissionError,match="OWNER_INTERACTIVE_AUTH_REQUIRED"):
        once.execute_mcp(runtime,CANDIDATE,SCOPE,MCP_ID,
                         owner_auth=lambda:pytest.fail("interactive bypass"))
    assert events==["proof-verified"]
