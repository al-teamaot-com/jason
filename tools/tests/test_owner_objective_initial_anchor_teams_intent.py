"""Signed Teams-only Root initial anchor fixed before/after journal, no effects."""
from copy import deepcopy
from datetime import datetime,timezone
from types import SimpleNamespace
import pytest

from tools import owner_objective_initial_anchor_teams as bridge
from tools import owner_objective_current_install_plan as source
from test_owner_objective_initial_anchor_signed_teams_review import case as test_case
from test_owner_objective_initial_anchor import initial_args


def accepted(case):
    plan,profile,store,claim,_,options=case
    reference=bridge.retained_original_claim(**options)
    row=bridge.teams_initial_anchor_intent(
        plan=plan,reference=reference,accepted_at="2026-12-03T07:32:00+00:00")
    return plan,reference,row


def test_original_signed_teams_intent_roundtrip_preserves_every_root_byte(test_case):
    plan,reference,row=accepted(test_case)
    rebuilt,ref=bridge.restore_teams_initial_anchor_intent(row)
    assert rebuilt==plan
    assert ref==reference
    assert row["scope_sha256"]==plan.digest
    assert row["original_claim"]["approval_id"].startswith("planapproval-")
    assert row["authority_kind"]=="verified_original_teams_initial_anchor"
    assert len(row["images"])==len(plan.files)
    assert sum(image["after"] is not None for image in row["images"])==len(plan.files)
    for name in ("prior_enrollment_changes_allowed","provider_writes",
                 "production_container_replacement_allowed",
                 "original_legacy_mcp_proof_reused","standing_authority"):
        assert row[name] is False


def test_original_c69_signed_scope_reconstructs_without_altering_new_journal_policy():
    args = initial_args()
    args["source_sha"] = args["reviewed_sha"] = "c69c4498547fd2e6922f5fef1211b58142a425bf"
    original = source.build_initial_anchor_plan(**args)
    assert original.scope()["governed_admission"]["admitted_work"] == \
        "finish-and-reconcile-original-durable-outcomes"
    assert source.validate_initial_anchor_plan(original) == original
    reference = dict(approval_id="planapproval-" + "a" * 32,
        plan_fingerprint="b" * 64, step_index=0,
        claim_id="c" * 64, owner_evidence_sha256="d" * 64)
    row = bridge.teams_initial_anchor_intent(
        plan=original, reference=reference,
        accepted_at="2026-12-12T10:00:00+00:00")
    assert bridge.restore_teams_initial_anchor_intent(row) == (original, reference)
    # The current release keeps the retained-unknown journal behavior.
    args["source_sha"] = args["reviewed_sha"] = "6faa78df257f24dcf6186adf252ec4764bdf1818"
    current = source.build_initial_anchor_plan(**args)
    assert current.scope()["governed_admission"]["admitted_work"] == \
        "reconcile-durable-outcomes-and-retain-unchanged-original-30m-quiet-unknowns"
    assert current.digest != original.digest
    changed = deepcopy(row)
    changed["scope"]["governed_admission"]["admitted_work"] = \
        "reconcile-durable-outcomes-and-retain-unchanged-original-30m-quiet-unknowns"
    with pytest.raises(PermissionError):
        bridge.restore_teams_initial_anchor_intent(changed)


@pytest.mark.parametrize("fault",[
    "source","scope","manifest","profile","owner",
    "reviewed","approval_id","images",
    "file_before","file_after","extra_path","bad_base64",
    "duplicate_image","wrong_type","additional_authority",
    "new_grant","legacy_reused","provider_writes","standing",
    "timestamp","old_mcp_reference","opaque_after_image",
])
def test_tampering_retained_root_claim_or_images_denied(test_case,fault):
    plan,reference,row=accepted(test_case)
    altered=deepcopy(row)
    if fault=="source":altered["source_sha"]="0"*40
    elif fault=="scope":altered["scope_sha256"]="0"*64
    elif fault=="manifest":altered["manifest_sha256"]="0"*64
    elif fault=="profile":altered["profile_sha256"]="0"*64
    elif fault=="owner":altered["owner_oid"]="not-the-owner"
    elif fault=="reviewed":altered["scope"]["reviewed_sha"]="0"*40
    elif fault=="approval_id":altered["original_claim"]["approval_id"]="owner-mcp-"+'c'*32
    elif fault=="images":altered["images"]=[]
    elif fault=="file_before":altered["images"][0]["before"]="WFhY"
    elif fault=="file_after":altered["images"][0]["after"]="WFhY"
    elif fault=="extra_path":altered["images"].append({
        "path":"/etc/unsafe-extra","before":None,"after":"WFhY"})
    elif fault=="bad_base64":altered["images"][0]["after"]="***"
    elif fault=="duplicate_image":altered["images"].append(
        deepcopy(altered["images"][0]))
    elif fault=="wrong_type":altered["standing_authority"]=0
    elif fault=="additional_authority":altered["allow_shell"]=True
    elif fault=="new_grant":altered["scope"]["grants_preserved"].append({
        "grant_id":"created"})
    elif fault=="legacy_reused":altered["original_legacy_mcp_proof_reused"]=True
    elif fault=="provider_writes":altered["provider_writes"]=True
    elif fault=="standing":altered["standing_authority"]=True
    elif fault=="timestamp":altered["accepted_at"]="today"
    elif fault=="old_mcp_reference":altered["original_claim"]["approval_id"]="owner-mcp-"+'c'*32
    elif fault=="opaque_after_image":altered["images"][0]["after"]="0a=="  # not canonical
    with pytest.raises((PermissionError,ValueError,TypeError,KeyError)):
        bridge.restore_teams_initial_anchor_intent(altered)


def test_naive_root_accepted_time_denied(test_case):
    plan,reference,_=accepted(test_case)
    with pytest.raises(PermissionError):
        bridge.teams_initial_anchor_intent(
            plan=plan,reference=reference,accepted_at="2026-12-03T07:32:00")


def test_separate_native_action_not_admitted_by_old_schema1_or_foreign_source(test_case):
    _,_,_,_,_,_=test_case
    with pytest.raises(PermissionError,match="INDEPENDENT_ROOT_NATIVE_BOUNDARY_REQUIRED"):
        bridge.admission({"schema_version":"1.0"})
    with pytest.raises(PermissionError):
        bridge.admission({"schema_version":"3.0"})
    assert bridge.SignedInitialAnchorDecision._contract==bridge.CONTRACT


def test_sealed_v1_first_root_admission_requires_independent_verified_bundle(
    test_case,monkeypatch,
):
    plan,reference,row=accepted(test_case)
    expected={
        "schema_version":"sealed-root-initial-teams-v1",
        "action_id":source.INITIAL_ANCHOR_ACTION,
        "scope_schema_id":source.INITIAL_ANCHOR_SCHEMA,
        "component_id":bridge.COMPONENT,
        "capability_name":bridge.CONTRACT[0],
        "capability_version":bridge.CONTRACT[1],
        "candidate_sha":plan.source_sha,
        "reviewed_sha":plan.reviewed_sha,
        "root_policy_sha256":"a"*64,
    }
    from tools import owner_objective_current_install as installer
    calls=[]
    monkeypatch.setattr(installer,"verify_bundle",
        lambda candidate,reviewed,initial_anchor=False:(
            calls.append((candidate,reviewed,initial_anchor))
            or SimpleNamespace(ANCHOR=source.ANCHOR)))
    monkeypatch.setattr(bridge,"require_installed_signed_teams_only_channel",
                        lambda:"a"*64)
    assert bridge.sealed_initial_source_admission(
        candidate_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha)==expected
    assert calls==[(plan.source_sha,plan.reviewed_sha,True)]
    row=bridge.admission(expected)
    assert row["action_id"]==source.INITIAL_ANCHOR_ACTION
    assert row["capability_version"]==bridge.CONTRACT[1]
    assert row["scope_schema_id"]==source.INITIAL_ANCHOR_SCHEMA
    for key,value in [
        ("root_policy_sha256","0"*64),
        ("action_id","UNAPPROVED"),
        ("capability_version","9.9.9"),
        ("schema_version","1.0"),
    ]:
        changed=dict(expected,**{key:value})
        with pytest.raises(PermissionError):
            bridge.admission(changed)


def test_original_teams_intent_preserves_bootstrap_targets_under_successor(test_case, monkeypatch):
    plan, reference, row = accepted(test_case)
    original = source.ANCHOR
    generation = source.INITIAL_ANCHOR_GENERATIONS / ("a" * 40 + "-" + "b" * 24)
    monkeypatch.setattr(source, "_ACTIVE_ANCHOR", generation)
    assert bridge.restore_teams_initial_anchor_intent(row) == (plan, reference)
    assert source.ANCHOR == original and source.active_anchor() == generation


def test_recovery_rebuilds_one_complete_offer_per_read(test_case, monkeypatch):
    plan, reference, row = accepted(test_case)
    original = source.initial_anchor_offer
    calls = []
    def counted(current):
        calls.append(current)
        return original(current)
    monkeypatch.setattr(source, "initial_anchor_offer", counted)
    assert bridge.restore_teams_initial_anchor_intent(row) == (plan, reference)
    assert calls == [plan]
    row["profile_sha256"] = "0" * 64
    with pytest.raises(PermissionError, match="ORIGINAL_ROOT_INTENT_RECONSTRUCTION"):
        bridge.restore_teams_initial_anchor_intent(row)
    assert calls == [plan, plan]
