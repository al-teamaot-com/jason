"""Original signed Teams Root host: journal ordered BEFORE any mutation."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import json
import pytest

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_initial_anchor_teams as signed
from tools import owner_objective_initial_anchor_teams_host as native
from test_owner_objective_initial_anchor_signed_teams_review import case as test_case


@pytest.fixture
def fake_native(test_case,tmp_path,monkeypatch):
    plan,profile,store,claim,seen,options=test_case
    ref=signed.retained_original_claim(**options)
    events=[]
    host=object.__new__(native.TeamsInitialAnchorHost)
    host.p=p
    host.candidate=plan.source_sha
    host.reviewed=plan.reviewed_sha
    host._pinned_generation={"schema_version":"uninstalled-and-fake"}
    host._initial_row=None
    host._initial_recovery=False
    host._initial_lock=None
    host._decision=SimpleNamespace(
        approval_id=ref["approval_id"],
        authorize=lambda *args,**kwargs:events.append("verify-claim") or ref,
        complete=lambda *args,**kwargs:events.append("complete-original-teams-claim"),
        retained=lambda *args,**kwargs:(ref,None))
    @contextmanager
    def lock():
        events.append("acquire-existing-root-lock")
        host._initial_lock=object()
        try:
            yield
        finally:
            host._initial_lock=None
            events.append("release-original-lock")
    monkeypatch.setattr(host,"lock",lock)
    monkeypatch.setattr(host,"inspect",lambda:events.append("read-exact-current-root") or plan)
    monkeypatch.setattr(native.signed,"admission",
                        lambda pins:dict(action_id=p.INITIAL_ANCHOR_ACTION,
                                         scope_schema_id=p.INITIAL_ANCHOR_SCHEMA))
    monkeypatch.setattr(native.signed,"require_installed_signed_teams_only_channel",
                        lambda:events.append("check-installed-root-signed-channel"))
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
                        lambda **kwargs:host._pinned_generation)
    old= native.old
    offer=p.canonical(p.initial_anchor_offer(plan))
    monkeypatch.setattr(old,"read",lambda path,*args,**kwargs:offer)
    monkeypatch.setattr(native.os.path,"lexists",lambda path:False)
    monkeypatch.setattr(old,"write_root",lambda path,before,after,mode:
                        events.append(("write-original-consumed",path,after,mode)))
    monkeypatch.setattr(host,"_record",lambda path,row:
                        events.append(("persist-original-intent",path,row)))
    monkeypatch.setattr(host,"_path",lambda plan,suffix:
                        tmp_path/(plan.digest+"."+suffix+".json"))
    monkeypatch.setattr(host,"_apply_retained_initial",lambda plan:
                        events.append("exact-existing-root-transaction")
                        or "initial_anchor_admission_verified")
    monkeypatch.setattr(host,"_native_root_readback",lambda plan,claim:None)
    return host,plan,ref,events


def test_original_teams_reuses_existing_root_transaction_only_after_immutable_journal(
    fake_native,
):
    host,plan,reference,events=fake_native
    assert host.apply_teams(plan)=="initial_anchor_admission_verified"
    assert events[0]=="acquire-existing-root-lock"
    assert events.index("verify-claim")<next(i for i,v in enumerate(events)
                                           if isinstance(v,tuple) and v[0]=="write-original-consumed")
    assert events.index("exact-existing-root-transaction")>next(
        i for i,v in enumerate(events) if isinstance(v,tuple)
        and v[0]=="persist-original-intent")
    assert events.index("complete-original-teams-claim")>events.index(
        "exact-existing-root-transaction")
    assert events[-1]=="release-original-lock"
    intent=next(v[2] for v in events if isinstance(v,tuple) and v[0]=="write-original-consumed")
    row=json.loads(intent)
    assert row["authority_kind"]=="verified_original_teams_initial_anchor"
    assert row["original_claim"]==reference
    assert row["images"]
    assert row["original_legacy_mcp_proof_reused"] is False
    assert host._initial_row==row


def test_missing_original_signed_owner_evidence_denies_before_root_effect(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    host._decision.authorize=lambda *args,**kwargs:(
        (_ for _ in ()).throw(PermissionError("SIGNATURE_NOT_VERIFIED")))
    with pytest.raises(PermissionError,match="SIGNATURE_NOT_VERIFIED"):
        host.apply_teams(plan)
    assert not any(isinstance(x,tuple) and x[0].startswith(
        ("write","persist")) for x in events)
    assert "exact-existing-root-transaction" not in events


def test_existing_root_intent_denies_duplicate_teams_vote_before_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    original=native.os.path.lexists
    monkeypatch.setattr(native.os.path,"lexists",lambda path:
        str(path).endswith(".intent.json"))
    with pytest.raises(PermissionError,match="ALREADY_USED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_stale_root_source_denied_without_consuming_owner_claim(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(host,"inspect",lambda:None)
    with pytest.raises(PermissionError,match="CURRENT_BEFORE_IMAGE_CHANGED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_not_yet_installed_root_generation_denies_without_consume(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"admission",lambda pins:
                        (_ for _ in ()).throw(PermissionError("NOT_INSTALLED")))
    with pytest.raises(PermissionError,match="NOT_INSTALLED"):
        host.apply_teams(plan)
    assert events==["acquire-existing-root-lock","release-original-lock"]


def test_missing_source_offer_denies_before_consuming_teams_claim(fake_native,monkeypatch):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.old,"read",lambda *args,**kwargs:b'foreign-review')
    with pytest.raises(PermissionError,match="ORIGINAL_IMMUTABLE_SOURCE_REVIEW_REQUIRED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_not_installed_first_root_source_denies_before_owner_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
        lambda **kwargs:(_ for _ in ()).throw(
            PermissionError("INSTALLED_ROOT_SOURCE_NOT_VERIFIED")))
    with pytest.raises(PermissionError,match="INSTALLED_ROOT_SOURCE_NOT_VERIFIED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events


def test_foreign_first_root_source_evidence_denied_before_owner_claim(
    fake_native,monkeypatch,
):
    host,plan,reference,events=fake_native
    monkeypatch.setattr(native.signed,"sealed_initial_source_admission",
        lambda **kwargs:{"unreviewed_source":True})
    with pytest.raises(PermissionError,match="INDEPENDENT_INSTALLED_ROOT_SOURCE_CHANGED"):
        host.apply_teams(plan)
    assert "verify-claim" not in events
    assert "exact-existing-root-transaction" not in events
