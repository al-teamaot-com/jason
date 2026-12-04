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
    original = SimpleNamespace(ANCHOR_HANDOFF=Path("/unused/root/handoff"),
                               canonical=lambda row: b"same-original-teams-claim")
    install = SimpleNamespace(
        write_root=lambda *args: events.append(("write", args)),
        read=lambda *args: b"same-original-teams-claim")
    anchor = SimpleNamespace(exclusive=lambda p: nullcontext())
    host = SimpleNamespace(dispatch_initial_teams_handoff=lambda p,pins,body:
        events.append(("dispatch",body)) or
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
