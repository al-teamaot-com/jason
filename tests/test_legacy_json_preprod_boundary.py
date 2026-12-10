"""Owner/target test boundary must fail closed before ANY real action."""
from copy import deepcopy
import pytest
from tools.legacy_json_acceptance_ledger import build
from tools.legacy_json_preprod_boundary import (
    draft_registry_baseline, evaluate_preprod_boundary, redacted_boundary_summary,
)

SHA = "510243494efcd592a1585c681a3fa28a29296e17"
ROW = next(r for r in build()["entries"] if r["id"] == "gpt_insights_tech_assist")
OWNER = {"status": "rejected", "error_code": "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"}
REG = {"status": "succeeded", "generation": 0, "playbooks": []}


def manifest():
    return {
        "boundary_version": "json-preprod-v1",
        "mode": "isolated_preproduction",
        "reviewed_main_sha": SHA,
        "production_activation_allowed": False,
        "legacy_retirement_allowed": False,
        "cases": [],
    }


def exact_case(action_kind="readonly"):
    return {
        "playbook_id": ROW["id"], "version": ROW["json_version"],
        "json_fingerprint": ROW["json_fingerprint"],
        "client_test_scope": "explicit_isolated_test_tenant",
        "client_id": "SYNTHETIC-TEST-CLIENT",
        "provider_test_tenant_id": "SYNTHETIC-PROVIDER-TENANT",
        "target_id": "SYNTHETIC-TARGET",
        "target_nonproduction_verified": True,
        "provider_same_client_binding_verified": True,
        "source_legacy_dispatch_disabled_for_target": True,
        "action_kind": action_kind,
        "exact_action_arguments_sha256": "a" * 64,
        "owner_approval_receipt_id": "SYNTHETIC-RECEIPT-NOT-A-REAL-GRANT",
        "approval_exact_action_verified": True,
    }


def evaluate(m=None, *, kind="readonly", owner=OWNER, reg=REG, main=SHA):
    return evaluate_preprod_boundary(
        m or manifest(), playbook_id=ROW["id"], action_kind=kind,
        known_main_sha=main, live_owner_status=owner, live_registry=reg,
    )


def test_no_targets_and_owner_denial_are_not_approvals():
    result = evaluate()
    assert not result.allowed
    assert "ADMIN_OWNER_SESSION_NOT_VERIFIED" in result.reasons
    assert "EXACT_PLAYBOOK_CASE_NOT_PRESENT" in result.reasons
    assert not result.production_activation_allowed
    assert not result.legacy_retirement_allowed


def test_even_a_made_up_test_target_cannot_bypass_owner_boundary():
    m = manifest(); m["cases"] = [exact_case()]
    result = evaluate(m)
    assert not result.allowed
    assert result.reasons == ("ADMIN_OWNER_SESSION_NOT_VERIFIED",)


@pytest.mark.parametrize("change,expected", [
    ({"production_activation_allowed": True}, "PRODUCTION_ACTIVATION_MUST_BE_DENIED"),
    ({"legacy_retirement_allowed": True}, "LEGACY_RETIREMENT_MUST_BE_DENIED"),
    ({"reviewed_main_sha": "0" * 40}, "EXACT_REVIEWED_MAIN_SHA_MISMATCH"),
    ({"mode": "production"}, "ISOLATED_PREPRODUCTION_MODE_UNVERIFIED"),
])
def test_global_boundary_fails_closed(change, expected):
    m = manifest(); m["cases"] = [exact_case()]; m.update(change)
    assert expected in evaluate(m).reasons


@pytest.mark.parametrize("field,value,expected", [
    ("client_id", "", "EXACT_TEST_TARGET_MISSING:client_id"),
    ("target_id", "", "EXACT_TEST_TARGET_MISSING:target_id"),
    ("target_nonproduction_verified", False, "NONPRODUCTION_TARGET_UNVERIFIED"),
    ("provider_same_client_binding_verified", False, "PROVIDER_TEST_TENANT_BINDING_UNVERIFIED"),
    ("source_legacy_dispatch_disabled_for_target", False, "DUPLICATE_LEGACY_DISPATCH_NOT_EXCLUDED"),
    ("json_fingerprint", "changed", "JSON_FINGERPRINT_CHANGED"),
    ("action_kind", "modifying", "EXACT_ACTION_KIND_CHANGED"),
])
def test_exact_target_failures(field,value,expected):
    m=manifest(); c=exact_case(); c[field]=value; m["cases"]=[c]
    assert expected in evaluate(m).reasons


def test_unreviewed_nonempty_registry_remains_denied():
    m=manifest();m["cases"]=[exact_case()]
    result=evaluate(m, reg={"status":"succeeded", "generation":1,"playbooks":[{}]})
    assert "PRODUCTION_REGISTRY_BASELINE_CHANGED" in result.reasons


def test_modifying_action_fails_without_independent_receipt():
    m=manifest(); m["cases"]=[exact_case("modifying")]
    missing={"status":"succeeded","owner_identity_verified":True,
             "exact_action_approval_verified":False}
    result=evaluate(m,kind="modifying",owner=missing)
    assert not result.allowed
    assert "EXACT_ACTION_APPROVAL_NOT_CONFIRMED_BY_JASON" in result.reasons


def test_redacted_summary_never_contains_target_or_receipt():
    m=manifest(); m["cases"]=[exact_case("modifying")]
    summary=redacted_boundary_summary(m,main_sha=SHA,owner_status=OWNER,registry_status=REG)
    assert summary["live_provider_authorized_playbooks"]==0
    assert summary["live_provider_blocked_playbooks"]==19
    assert summary["production_activation_allowed"] is False
    assert summary["legacy_retirement_allowed"] is False
    assert "SYNTHETIC-RECEIPT" not in str(summary)
    assert "SYNTHETIC-TARGET" not in str(summary)


@pytest.fixture(scope="module")
def staged_registry():
    return {
        "status": "succeeded", "generation": len(build()["entries"]),
        "playbooks": [
            {"playbook_id": row["id"], "version": row["json_version"],
             "fingerprint": row["json_fingerprint"], "state": "draft",
             "autonomy_activation": "shadow", "activated_by": None,
             "activated_at": None}
            for row in build()["entries"]
        ],
    }


def reviewed_staged_manifest(registry, kind="readonly"):
    m = manifest()
    m["cases"] = [exact_case(kind)]
    m["production_registry_baseline"] = draft_registry_baseline(registry)
    return m


def test_exact_staged_baseline_preserves_owner_gate(staged_registry):
    m = reviewed_staged_manifest(staged_registry)
    decision = evaluate(m, reg=staged_registry)
    assert decision.reasons == ("ADMIN_OWNER_SESSION_NOT_VERIFIED",)
    assert not decision.allowed
    assert not decision.production_activation_allowed
    assert not decision.legacy_retirement_allowed


def test_staged_baseline_allows_only_synthetic_verified_read_boundary(staged_registry):
    m = reviewed_staged_manifest(staged_registry)
    owner = {"status": "succeeded", "owner_identity_verified": True}
    decision = evaluate(m, owner=owner, reg=staged_registry)
    assert decision.allowed and decision.mode == "isolated_preproduction"
    assert not decision.production_activation_allowed
    assert not decision.legacy_retirement_allowed
    m["cases"][0]["source_legacy_dispatch_disabled_for_target"] = False
    assert not evaluate(m, owner=owner, reg=staged_registry).allowed


@pytest.mark.parametrize("conflicting_target", [False, True])
def test_duplicate_cases_for_one_playbook_are_not_authorized(staged_registry, conflicting_target):
    m = reviewed_staged_manifest(staged_registry)
    duplicate = deepcopy(m["cases"][0])
    if conflicting_target:
        duplicate["target_id"] = "OTHER-SYNTHETIC-TARGET"
    m["cases"].append(duplicate)
    owner = {"status": "succeeded", "owner_identity_verified": True}
    decision = evaluate(m, owner=owner, reg=staged_registry)
    assert not decision.allowed
    assert "DUPLICATE_PLAYBOOK_CASE" in decision.reasons


def test_staged_baseline_requires_receipt_for_modifying_action(staged_registry):
    m = reviewed_staged_manifest(staged_registry, "modifying")
    owner = {"status": "succeeded", "owner_identity_verified": True}
    decision = evaluate(m, kind="modifying", owner=owner, reg=staged_registry)
    assert not decision.allowed
    assert "EXACT_ACTION_APPROVAL_NOT_CONFIRMED_BY_JASON" in decision.reasons


def test_baseline_digest_is_order_independent_and_covers_extra_drafts(staged_registry):
    registry = deepcopy(staged_registry)
    baseline = draft_registry_baseline(registry)
    registry["playbooks"].reverse()
    assert draft_registry_baseline(registry) == baseline
    extra = dict(registry["playbooks"][0], version="synthetic-extra")
    registry["playbooks"].append(extra)
    registry["generation"] += 1
    assert draft_registry_baseline(registry) != baseline
    m = reviewed_staged_manifest(staged_registry)
    assert "PRODUCTION_REGISTRY_BASELINE_CHANGED" in evaluate(m, reg=registry).reasons
    m = reviewed_staged_manifest(registry)
    assert evaluate(m, reg=registry).reasons == ("ADMIN_OWNER_SESSION_NOT_VERIFIED",)


@pytest.mark.parametrize("field,value", [
    ("state", "active"), ("state", "retired"),
    ("autonomy_activation", "live"),
    ("activated_by", "SYNTHETIC-ACTOR"),
    ("activated_at", "2026-11-29T00:00:00Z"),
    ("version", "unexpected"),
    ("fingerprint", "0" * 64),
])
def test_staged_baseline_rejects_row_changes(staged_registry, field, value):
    registry = deepcopy(staged_registry)
    m = reviewed_staged_manifest(staged_registry)
    registry["playbooks"][0][field] = value
    assert "PRODUCTION_REGISTRY_BASELINE_CHANGED" in evaluate(m, reg=registry).reasons


@pytest.mark.parametrize("mutation", ["generation", "duplicate", "missing", "unknown-status", "missing-activation-field"])
def test_staged_baseline_rejects_invalid_inventory(staged_registry, mutation):
    registry = deepcopy(staged_registry)
    m = reviewed_staged_manifest(staged_registry)
    if mutation == "generation":
        registry["generation"] += 1
    elif mutation == "duplicate":
        registry["playbooks"].append(deepcopy(registry["playbooks"][0]))
        registry["generation"] += 1
    elif mutation == "missing":
        registry["playbooks"].pop()
        registry["generation"] -= 1
    elif mutation == "unknown-status":
        registry["status"] = "failed"
    else:
        del registry["playbooks"][0]["activated_by"]
    assert "PRODUCTION_REGISTRY_BASELINE_CHANGED" in evaluate(m, reg=registry).reasons


def test_redacted_summary_staged_registry_does_not_imply_authority(staged_registry):
    m = reviewed_staged_manifest(staged_registry)
    summary = redacted_boundary_summary(m, main_sha=SHA, owner_status=OWNER,
                                        registry_status=staged_registry)
    assert summary["all_19_candidates_unactivated"] is True
    assert summary["live_provider_authorized_playbooks"] == 0
    assert summary["live_provider_blocked_playbooks"] == 19
    assert not summary["production_activation_allowed"]
    assert not summary["legacy_retirement_allowed"]


def test_report_requires_actual_live_rows_for_nonempty_registry(staged_registry):
    from tools.legacy_json_preprod_report import registry_from_live_evidence

    assert registry_from_live_evidence(
        {"status": "succeeded", "generation": 0, "registered_count": 0}
    )["playbooks"] == []
    expected = dict(staged_registry, registered_count=len(staged_registry["playbooks"]))
    assert registry_from_live_evidence(expected) == expected
    for bad in (
        {"generation": 19, "registered_count": 19},
        dict(expected, registered_count=0),
        dict(expected, registered_count=True),
        dict(expected, playbooks=None),
    ):
        with pytest.raises(ValueError, match="PREPROD_REGISTRY_ROW_EVIDENCE"):
            registry_from_live_evidence(bad)


def test_staged_baseline_denies_unavailable_source_ledger(staged_registry, monkeypatch):
    import tools.legacy_json_preprod_boundary as boundary

    m = reviewed_staged_manifest(staged_registry)

    def unavailable():
        raise RuntimeError("SYNTHETIC_LEDGER_UNAVAILABLE")

    monkeypatch.setattr(boundary, "build", unavailable)
    result = evaluate(m, reg=staged_registry)
    assert not result.allowed
    assert "CANONICAL_SOURCE_LEDGER_UNAVAILABLE" in result.reasons
    assert "PRODUCTION_REGISTRY_BASELINE_CHANGED" in result.reasons
