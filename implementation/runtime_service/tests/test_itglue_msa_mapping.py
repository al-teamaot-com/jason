"""MSA-only IT Glue matching: exact source, identity, approval, and mapping tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from dataclasses import replace

import pytest

from kernel.client_boundaries import BoundaryStatus
from kernel.client_boundaries.repositories import InMemoryClientBoundaryRepository
from jason_runtime.itglue_msa_mapping import (
    GovernedMsaMapping, MsaPolicy, MsaMappingError, MsaEligibleBoundaryReader,
)

NOW = datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)
POLICY = MsaPolicy.from_mapping({
    "contract_categories": [11], "contract_types": [7], "company_types": [1],
    "active_statuses": [1], "require_msa_name": False,
    "eligible_company_udf_statuses": ["Active"],
    "max_contracts_per_company": 100,
    "preview_lifetime_seconds": 600,
})


class FakeCatalog:
    def __init__(self):
        self.company_row = {"id": 101, "companyName": "Example Managed Client",
                            "isActive": True, "companyType": 1, "creditHold": False,
                            "companyNumber": "C-9001", "accountStatus": "Active"}
        self.contract_rows = [
            {"id": 90001, "companyID": 101, "contractName": "Example 2025 IT Services",
             "contractCategory": None, "contractType": 7, "status": 1,
             "startDate": "2025-01-01T00:00:00.000Z", "endDate": "2026-01-31T00:00:00.000Z"},
            {"id": 90002, "companyID": 101,
             "contractName": "Example Managed Client Essentials MSA",
             "contractCategory": 11, "contractType": 7, "status": 1,
             "startDate": "2026-02-01T00:00:00.000Z",
             "endDate": "2027-01-31T00:00:00.000Z"},
            {"id": 90003, "companyID": 101,
             "contractName": "Example Managed Client Microsoft 365",
             "contractCategory": 10, "contractType": 7, "status": 1,
             "startDate": "2026-02-01T00:00:00.000Z",
             "endDate": "2027-01-31T00:00:00.000Z"},
        ]
        self.itglue = {"id": "202", "attributes": {
            "name": "Example Managed Client",
            "organization-status-name": "Active",
            "short-name": "C-9001", "psa-integration": "enabled",
            "sync-active": True,
        }}

    def company(self, company_id):
        return dict(self.company_row)

    def search_companies(self, name):
        return [101] if name.casefold() in self.company_row["companyName"].casefold() else []

    def contracts(self, company_id):
        return [dict(x) for x in self.contract_rows]

    def itglue_organization(self, org_id):
        return {"id": self.itglue["id"], "attributes": dict(self.itglue["attributes"])}


class Audit:
    def __init__(self):
        self.events = []

    def record(self, event, attrs):
        self.events.append((event, dict(attrs)))


class Approval:
    def __init__(self, allowed=True):
        self.allowed = allowed
        self.calls = []

    def approved(self, **kwargs):
        self.calls.append(kwargs)
        return self.allowed


@pytest.fixture
def env():
    clock = [NOW]
    catalog, repo, audit, approval = FakeCatalog(), InMemoryClientBoundaryRepository(), Audit(), Approval()
    controller = GovernedMsaMapping(
        inventory=catalog, boundaries=repo, audit=audit,
        approval=approval, policy=POLICY, now=lambda: clock[0],
    )
    return controller, catalog, repo, audit, approval, clock


def review(controller):
    return controller.preview(actor="admin", company_id=101, itglue_org_id=202)


def confirm(controller, preview, **kwargs):
    body = {
        "actor": "admin",
        "review_token": preview["review_token"],
        "scope_sha256": preview["scope_sha256"],
        "confirmation": "MATCH 101 TO 202",
        "approval_reference": "Owner signed review 2026-12-03",
    }
    body.update(kwargs)
    return controller.confirm(**body)


def test_targeted_name_search_returns_only_eligible_msa_clients(env):
    control, *_ = env
    assert [c["company_id"] for c in control.search_eligible("Example")] == [101]
    assert control.search_eligible("nonexistent") == []
    with pytest.raises(MsaMappingError, match="SEARCH_TERM_INVALID"):
        control.search_eligible("a")


def test_msa_category_is_authoritative_even_without_msa_word_in_title(env):
    control, catalog, *_ = env
    catalog.contract_rows[1]["contractName"] = "Example Managed Services Secure"
    result = control.eligibility(101)
    assert [c["contract_id"] for c in result["msa_contracts"]] == [90002]


def test_optional_name_gate_may_be_enabled_by_reviewed_policy(env):
    control, catalog, repo, audit, approval, clock = env
    from dataclasses import replace as dataclass_replace
    stricter = GovernedMsaMapping(
        inventory=catalog, boundaries=repo, audit=audit, approval=approval,
        policy=dataclass_replace(POLICY, require_msa_name=True),
        now=lambda: clock[0],
    )
    catalog.contract_rows[1]["contractName"] = "Example Managed Services Secure"
    with pytest.raises(MsaMappingError, match="NO_CURRENT_ELIGIBLE_CONTRACT"):
        stricter.eligibility(101)


def test_eligibility_uses_only_current_msa_contract_and_explicit_scope(env):
    control, *_ = env
    result = control.eligibility(101)
    assert result["eligible"] is True
    assert [x["contract_id"] for x in result["msa_contracts"]] == [90002]
    assert result["company_name"] == "Example Managed Client"
    assert control.list_eligible() == []
    assert control.list_eligible((101,))[0]["status"] == "unmapped"


@pytest.mark.parametrize("change", [
    {"company_row": {"isActive": False}},
    {"company_row": {"companyType": 0}},
    {"company_row": {"creditHold": True}},
    {"company_row": {"companyName": "(Credit Hold) Example Managed Client"}},
    {"company_row": {"companyName": "Example Credit-Hold Managed Client"}},
    {"company_row": {"accountStatus": "On Hold"}},
    {"company_row": {"accountStatus": "Credit Hold"}},
    {"company_row": {"accountStatus": None}},
    {"company_row": {"accountStatus": ""}},
    {"company_row": {"accountStatus": "Pending"}},
    {"company_row": {"companyNumber": None}},
    {"contract_rows": [{"contractCategory": 10}]},
    {"contract_rows": [{"status": 0}]},
    {"contract_rows": [{"endDate": "2026-02-01T00:00:00.000Z"}]},
    {"contract_rows": [{"companyID": 440}]},
])
def test_ineligible_company_never_proposes_mapping(env, change):
    control, catalog, repo, audit, approval, _ = env
    if "company_row" in change:
        catalog.company_row.update(change["company_row"])
    else:
        catalog.contract_rows = [
            {**catalog.contract_rows[1], **change["contract_rows"][0]},
        ]
    with pytest.raises(MsaMappingError):
        review(control)
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None
    assert audit.events == []
    assert approval.calls == []


@pytest.mark.parametrize("error", [
    {"id": "1111"},
    {"attributes": {"organization-status-name": "Inactive"}},
    {"attributes": {"name": ""}},
    {"attributes": {"short-name": "OTHER-ACCOUNT"}},
    {"attributes": {"short-name": ""}},
    {"attributes": {"psa-integration": "disabled"}},
    {"attributes": {"sync-active": False}},
])
def test_unverified_or_inactive_itglue_denied(env, error):
    control, catalog, *_ = env
    if "id" in error:
        catalog.itglue["id"] = error["id"]
    else:
        catalog.itglue["attributes"].update(error["attributes"])
    with pytest.raises(MsaMappingError):
        review(control)


def test_review_preview_does_not_mutate_and_confirm_is_one_to_one(env):
    control, catalog, repo, audit, approval, _ = env
    preview = review(control)
    assert preview["required_confirmation"] == "MATCH 101 TO 202"
    assert len(preview["scope_sha256"]) == 64
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None
    assert not audit.events
    result = confirm(control, preview)
    assert result["status"] == "verified"
    b = repo.find_active_for_client(client_id="101", provider="it_glue")
    assert b.status is BoundaryStatus.VALIDATED
    assert b.external_tenant_id == "202"
    assert b.consent_transaction_id.startswith("manual-not-oauth-")
    assert b.consented_at is None
    assert repo.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202").id == b.id
    assert len(audit.events) == 2
    assert len(approval.calls) == 1
    with pytest.raises(PermissionError, match="PREVIEW_NOT_AUTHORIZED"):
        confirm(control, preview)
    with pytest.raises(MsaMappingError, match="MAPPING_ALREADY_EXISTS"):
        review(control)


def test_unapproved_action_cannot_write_to_boundary_repository(env):
    control, catalog, repo, audit, approval, _ = env
    approval.allowed = False
    with pytest.raises(PermissionError, match="EXACT_GOVERNED_APPROVAL_REQUIRED"):
        confirm(control, review(control))
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None
    assert not audit.events


@pytest.mark.parametrize("field,value,error", [
    ("actor", "other", "PREVIEW_NOT_AUTHORIZED"),
    ("scope_sha256", "a"*64, "EXACT_SCOPE_CHANGED"),
    ("confirmation", "MATCH 101 TO 888", "EXPLICIT_MATCH_CONFIRMATION"),
    ("approval_reference", "no", "APPROVAL_REFERENCE_REQUIRED"),
])
def test_wrong_actor_scope_confirmation_or_reference_denied(env, field, value, error):
    control, catalog, repo, audit, approval, _ = env
    with pytest.raises((PermissionError, MsaMappingError), match=error):
        confirm(control, review(control), **{field: value})
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_preview_expiry_and_current_msa_expiry_are_enforced(env):
    control, catalog, repo, audit, approval, clock = env
    preview = review(control)
    clock[0] += timedelta(minutes=11)
    with pytest.raises(MsaMappingError, match="PREVIEW_EXPIRED"):
        confirm(control, preview)
    clock[0] = datetime(2027, 2, 2, tzinfo=timezone.utc)
    with pytest.raises(MsaMappingError, match="NO_CURRENT_ELIGIBLE_CONTRACT"):
        review(control)
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_provider_change_requires_new_review_even_if_ids_match(env):
    control, catalog, repo, audit, approval, clock = env
    preview = review(control)
    catalog.contract_rows[1]["contractName"] = "New MSA after renewal"
    with pytest.raises(MsaMappingError, match="SOURCE_CHANGED_REPREVIEW"):
        confirm(control, preview)
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_unknown_or_wrong_client_id_fails_closed(env):
    control, catalog, repo, audit, approval, _ = env
    for value in (0, -1, True, "foo", None):
        with pytest.raises(MsaMappingError):
            control.eligibility(value)
    catalog.company_row["id"] = 222
    with pytest.raises(MsaMappingError, match="COMPANY_ID_UNVERIFIED"):
        control.eligibility(101)


def test_policy_accepts_only_explicit_bounded_configuration():
    with pytest.raises(MsaMappingError):
        MsaPolicy.from_mapping({"contract_categories": [11]})
    with pytest.raises(MsaMappingError):
        MsaPolicy.from_mapping({
            "contract_categories": [11], "contract_types": [7],
            "active_statuses": [1], "require_msa_name": True,
            "max_contracts_per_company": 600, "preview_lifetime_seconds": 600,
        })


def test_real_sqlite_canonical_boundary_round_trip_and_conflicts(tmp_path):
    from kernel.client_boundaries.sqlite import (
        SQLiteClientBoundaryStore, SQLiteClientBoundaryRepository,
    )
    from kernel.client_boundaries.repositories import BoundaryConflictError
    from kernel.client_boundaries.contracts import ClientBoundary

    path = tmp_path / "canonical-boundary.sqlite3"
    mutable = SQLiteClientBoundaryStore(path)
    try:
        repo = SQLiteClientBoundaryRepository(mutable)
        catalog, audit, approval = FakeCatalog(), Audit(), Approval()
        service = GovernedMsaMapping(
            inventory=catalog, boundaries=repo, audit=audit,
            approval=approval, policy=POLICY, now=lambda: NOW,
        )
        review_state = review(service)
        result = confirm(service, review_state)
        assert result["status"] == "verified"
        with pytest.raises(BoundaryConflictError):
            repo.add(replace(
                repo.find_active_for_client(client_id="101", provider="it_glue"),
                id="bnd_conflicting_second_client", client_id="444",
                consent_transaction_id="manual-not-oauth-other",
            ))
        assert len(audit.events) == 2
    finally:
        mutable.close()

    readonly = SQLiteClientBoundaryStore(path, read_only=True)
    try:
        lookup = SQLiteClientBoundaryRepository(readonly)
        bound = lookup.find_active_for_client(client_id="101", provider="it_glue")
        reverse = lookup.find_active_for_external_tenant(
            provider="it_glue", external_tenant_id="202",
        )
        assert bound.status is BoundaryStatus.VALIDATED
        assert bound.external_tenant_id == "202"
        assert bound.consented_at is None
        assert bound.consent_transaction_id.startswith("manual-not-oauth-")
        assert reverse.id == bound.id
        assert lookup.find_active_for_client(client_id="444", provider="it_glue") is None
    finally:
        readonly.close()



def test_previously_mapped_customer_becomes_unusable_when_msa_expires(env):
    control, catalog, repo, audit, approval, clock = env
    confirm(control, review(control))
    gate = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    current = gate.find_active_for_client(client_id="101", provider="it_glue")
    assert current is not None
    assert gate.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202",
    ).id == current.id
    # MSA expiry must take effect on NEXT REQUEST even if ledger remains
    # validated; no manual daily cleanup dependency can widen permissions.
    clock[0] = datetime(2027, 2, 2, tzinfo=timezone.utc)
    assert gate.find_active_for_client(client_id="101", provider="it_glue") is None
    assert gate.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202",
    ) is None
    assert repo.find_active_for_client(
        client_id="101", provider="it_glue",
    ).status is BoundaryStatus.VALIDATED


def test_msa_boundary_runtime_gate_rejects_other_provider_and_internal_scope(env):
    control, catalog, repo, audit, approval, clock = env
    confirm(control, review(control))
    gate = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    assert gate.find_active_for_client(client_id="101", provider="other") is None
    assert gate.find_active_for_client(
        client_id="client-aot-internal", provider="it_glue",
    ) is None
    assert gate.find_active_for_external_tenant(
        provider="other", external_tenant_id="202",
    ) is None


def test_missing_credit_hold_provider_field_never_masquerades_as_verified_clear(env):
    control, catalog, repo, audit, approval, _ = env
    catalog.company_row["creditHold"] = None
    result = control.eligibility(101)
    assert result["eligible"] is True
    assert result["credit_hold_independently_verified"] is True
    assert result["credit_hold_verification_source"] == "autotask_company_status_udf"
    # Live AOT Company Status UDF is explicit, so the nonexistent top-level
    # creditHold flag is not required to establish a current active status.
    preview = review(control)
    assert preview["psa_company_number"] == "C-9001"



@pytest.mark.parametrize("source_change", [
    ("company", "companyNumber", "C-9999"),
    ("company", "accountStatus", "On Hold"),
    ("company", "creditHold", True),
    ("organization", "short-name", "C-9999"),
    ("organization", "psa-integration", "disabled"),
    ("organization", "sync-active", False),
    ("organization", "organization-status-name", "Inactive"),
])
def test_validated_mapping_invalidated_on_changed_provider_link(env, source_change):
    control, catalog, repo, audit, approval, _ = env
    confirm(control, review(control))
    gate = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    assert gate.find_active_for_client(client_id="101", provider="it_glue")
    origin, field, value = source_change
    if origin == "company":
        catalog.company_row[field] = value
    else:
        catalog.itglue["attributes"][field] = value
    assert gate.find_active_for_client(client_id="101", provider="it_glue") is None
    assert gate.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202") is None
    assert repo.find_active_for_client(
        client_id="101", provider="it_glue").status is BoundaryStatus.VALIDATED


def test_preview_binds_exact_native_provider_match_and_hold_uncertainty(env):
    control, catalog, *_ = env
    catalog.company_row["creditHold"] = None
    review_item = review(control)
    assert review_item["psa_company_number"] == "C-9001"
    assert review_item["credit_hold_independently_verified"] is True
    assert len(review_item["scope_sha256"]) == 64


def test_real_provider_status_udf_allows_missing_top_level_credit_hold_field(env):
    control, catalog, repo, audit, approval, _ = env
    catalog.company_row["creditHold"] = None
    preview_state = review(control)
    assert preview_state["credit_hold_independently_verified"] is True
    result = confirm(control, preview_state)
    assert result["status"] == "verified"
    assert repo.find_active_for_client(client_id="101", provider="it_glue")
    assert approval.calls


def test_active_company_without_status_udf_denies_even_owner_approval(env):
    control, catalog, repo, audit, approval, _ = env
    catalog.company_row["creditHold"] = None
    catalog.company_row["accountStatus"] = None
    with pytest.raises(MsaMappingError, match="ACCOUNT_STATUS_UDF_UNVERIFIED"):
        review(control)
    assert not approval.calls
    assert repo.find_active_for_client(client_id="101", provider="it_glue") is None


def test_existing_mapping_is_ineligible_if_live_billing_udf_becomes_unknown(env):
    control, catalog, repo, audit, approval, _ = env
    confirm(control, review(control))
    gate = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    assert gate.find_active_for_client(client_id="101", provider="it_glue")
    catalog.company_row["accountStatus"] = None
    assert gate.find_active_for_client(client_id="101", provider="it_glue") is None
    assert gate.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202") is None


def test_existing_j102_writer_gate_receives_exact_provider_verified_msa_proof(env):
    control, catalog, repo, audit, approval, _ = env
    confirm(control, review(control))
    verifier = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    assert verifier.verified_msa_client(client_id="101", itglue_org_id=202)
    assert not verifier.verified_msa_client(client_id="101", itglue_org_id=203)
    assert not verifier.verified_msa_client(client_id="102", itglue_org_id=202)
    assert not verifier.verified_msa_client(client_id="client-aot-internal", itglue_org_id=202)
    catalog.itglue["attributes"]["sync-active"] = False
    assert not verifier.verified_msa_client(client_id="101", itglue_org_id=202)


@pytest.mark.parametrize("status", ["Credit Hold", "Suspended", "Inactive", "Pending", "", None])
def test_provider_company_status_denies_restricted_customers_without_flags(env, status):
    control, catalog, repo, audit, approval, _ = env
    catalog.company_row["creditHold"] = None
    catalog.company_row["accountStatus"] = status
    with pytest.raises(MsaMappingError, match="ACCOUNT_STATUS_UDF_UNVERIFIED"):
        control.eligibility(101)
    assert not approval.calls


def test_approved_status_values_are_configuration_bounded():
    from dataclasses import replace as dataclass_replace
    for bad in ([], ["Credit Hold"], ["Active", " active "], ["Suspended"], [None]):
        current = json.dumps(dict(
            contract_categories=[11], contract_types=[7], company_types=[1],
            active_statuses=[1], eligible_company_udf_statuses=bad,
            require_msa_name=False, max_contracts_per_company=100,
            preview_lifetime_seconds=600
        ))
        with pytest.raises(MsaMappingError):
            MsaPolicy.from_mapping(json.loads(current))



def test_existing_j102_write_authority_msa_boundary_bridge_when_installed(env):
    # The existing IT Glue writer is introduced in companion draft PR #2734.
    # Mapping-only source skips; after both reviewed branches are integrated,
    # this same test becomes a durable cross-component acceptance gate.
    pytest.importorskip("jason_runtime.it_glue_record_management")
    from types import SimpleNamespace
    from connectors.core.contracts import ConnectorAuthorizationError, ConnectorContext
    from jason_runtime.it_glue_record_management import ValidatedClientItGlueWriteAuthority

    class BoundRequester:
        def find_active_by_jason_identity(self, *, jason_identity_id):
            if jason_identity_id == "synthetic-owner-technician":
                return SimpleNamespace(email_address="technician@teamaot.com")
            return None

    control, catalog, repo, audit, approval, _ = env
    catalog.company_row["creditHold"] = None  # Live Company API format.
    confirm(control, review(control))
    gate = MsaEligibleBoundaryReader(boundaries=repo, eligibility=control)
    authority = ValidatedClientItGlueWriteAuthority(
        bindings=BoundRequester(), boundaries=repo, msa_verifier=gate)
    context = ConnectorContext(
        correlation_id="msa-writer-integration-test",
        principal_id="synthetic-owner-technician",
        organization_id="aot", client_id="101",
        capability="it_glue.document.update", mode="execute",
    )
    authority.require_authorized(context)
    assert authority.organization_id_for_client(client_id="101") == 202
    catalog.company_row["accountStatus"] = "Credit Hold"
    with pytest.raises(ConnectorAuthorizationError, match="ACTIVE_MSA_AND_PSA"):
        authority.require_authorized(context)
    catalog.company_row["accountStatus"] = "Active"
    catalog.itglue["attributes"]["short-name"] = "WRONG-PSA"
    with pytest.raises(ConnectorAuthorizationError, match="ACTIVE_MSA_AND_PSA"):
        authority.require_authorized(context)

def test_server_side_exact_plan_source_sha_matches_ui_and_rejects_changes(env):
    control, catalog, *_ = env
    scope, digest = control.exact_source_scope(
        actor="admin", company_id=101, itglue_org_id=202)
    preview = review(control)
    assert preview["scope_sha256"] == digest
    assert scope["company_id"] == 101
    catalog.itglue["attributes"]["sync-active"] = False
    with pytest.raises(MsaMappingError, match="PSA_LINK_NOT_VERIFIED"):
        control.exact_source_scope(
            actor="admin", company_id=101, itglue_org_id=202)


def test_server_side_exact_plan_scope_never_mints_ui_preview_token(env):
    control, *_ = env
    assert control._previews == {}
    for _ in range(2):
        scope, digest = control.exact_source_scope(
            actor="admin", company_id=101, itglue_org_id=202)
        assert len(digest) == 64
    assert control._previews == {}
