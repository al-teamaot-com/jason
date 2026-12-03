"""Recovery with only original Root proof; no fresh source/Teams vote."""
import json
from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy

import pytest

from tools import owner_objective_current_install as installer
from tools import owner_objective_current_install_plan as original
from tools import owner_objective_initial_anchor_teams as signed
from test_owner_objective_initial_anchor_signed_teams_review import case as original_case


def retained(original_case,monkeypatch):
    plan,profile,store,claim,seen,opts=original_case
    ref=signed.retained_original_claim(**opts)
    row=signed.teams_initial_anchor_intent(
        plan=plan,reference=ref,accepted_at="2026-12-03T10:05:00+00:00")
    raw=original.canonical(row)
    calls=[]
    def verifier(candidate,reviewed,*,initial_anchor,
                 recovery_scope,recovery_approval_id):
        calls.append(dict(candidate=candidate,reviewed=reviewed,
            initial_anchor=initial_anchor,recovery_scope=recovery_scope,
            recovery_approval_id=recovery_approval_id))
        return SimpleNamespace(ANCHOR=original.ANCHOR,
                               LEDGER=original.LEDGER)
    monkeypatch.setattr(installer,"verify_bundle",verifier)
    monkeypatch.setattr(installer,"read",lambda path,*args,**kwargs:raw)
    monkeypatch.setattr(signed,"require_installed_signed_teams_only_channel",
                        lambda:"d"*64)
    return plan,ref,row,calls


def test_original_signed_source_recovers_without_git_or_new_teams_vote(
    original_case,monkeypatch
):
    plan,ref,row,calls=retained(original_case,monkeypatch)
    evidence=signed.sealed_initial_source_recovery(
        candidate_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        scope_sha256=plan.digest,approval_id=ref["approval_id"])
    assert evidence=={
        "schema_version":"sealed-root-initial-teams-v1",
        "action_id":original.INITIAL_ANCHOR_ACTION,
        "scope_schema_id":original.INITIAL_ANCHOR_SCHEMA,
        "component_id":"approval-infrastructure",
        "capability_name":signed.CONTRACT[0],
        "capability_version":signed.CONTRACT[1],
        "candidate_sha":plan.source_sha,
        "reviewed_sha":plan.reviewed_sha,
        "root_policy_sha256":"d"*64,
    }
    assert calls==[dict(candidate=plan.source_sha,reviewed=plan.reviewed_sha,
        initial_anchor=True,recovery_scope=plan.digest,
        recovery_approval_id=ref["approval_id"])]


@pytest.mark.parametrize('fault',[
    'source','review','scope','approval','legacy_instead','before_hash',
])
def test_original_root_recovery_denies_foreign_claim_source_or_images(
    original_case,monkeypatch,fault
):
    plan,ref,row,calls=retained(original_case,monkeypatch)
    args=dict(candidate_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        scope_sha256=plan.digest,approval_id=ref["approval_id"])
    if fault=="source":args["candidate_sha"]="0"*40
    elif fault=="review":args["reviewed_sha"]="0"*40
    elif fault=="scope":args["scope_sha256"]="0"*64
    elif fault=="approval":args["approval_id"]="planapproval-"+'e'*32
    elif fault=="legacy_instead":args["approval_id"]="owner-mcp-"+'e'*32
    elif fault=="before_hash":
        changed=deepcopy(row)
        changed["images"][0]["after"]="WFhY"
        monkeypatch.setattr(installer,"read",lambda *a,**kw:
                            original.canonical(changed))
    with pytest.raises((PermissionError,ValueError,KeyError)):
        signed.sealed_initial_source_recovery(**args)
