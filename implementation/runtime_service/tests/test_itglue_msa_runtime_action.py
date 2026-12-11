"""Exact J-102 prepared-plan binding of MSA mapping to existing Teams authority."""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest

from kernel.capabilities import (
    CapabilityLifecycle, CapabilityRegistryService, InMemoryCapabilityRegistry,
)
from kernel.client_boundaries.repositories import InMemoryClientBoundaryRepository
from kernel.execution_providers import (
    ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry,
)
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from jason_runtime.itglue_msa_mapping import GovernedMsaMapping
from jason_runtime.itglue_msa_runtime_action import (
    CAPABILITY, PROVIDER, PROFILE_ENV, PROFILE,
    GovernedMsaBoundaryInvoker, GovernedMsaPlanRequester,
    mapping_runtime_enabled,
    register_msa_mapping_foundation,
)
from test_itglue_msa_plan_approval import (
    fixture as approved_plan, FakeCatalog, POLICY, Audit, NOW,
    APPROVAL_ID,
)


def source(tmp_path, monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, PROFILE)
    catalog, boundaries, audit = FakeCatalog(), InMemoryClientBoundaryRepository(), Audit()
    catalog.company_row["creditHold"] = None
    # This separately reviewed provider fact is the only source that may
    # establish account eligibility in the mapping policy.
    preliminary = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries, audit=audit,
        approval=SimpleNamespace(approved=lambda **_: False),
        policy=POLICY, now=lambda: NOW,
    )
    _, digest = preliminary.exact_source_scope(
        actor="admin", company_id=101, itglue_org_id=202)
    signed, receipts, requests, grants, scope = approved_plan(
        tmp_path, scope_hash=digest)
    control = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries, audit=audit,
        approval=signed, policy=POLICY, now=lambda: NOW,
    )
    original = requests.steps(APPROVAL_ID)[0]
    fingerprint = grants.decision_receipt(APPROVAL_ID)["plan_fingerprint"]
    child_id = "planstep-" + sha256(
        (APPROVAL_ID + "|" + original.execution_id + "|" + fingerprint).encode()
    ).hexdigest()
    ledger = SQLiteGovernedExecutionLedger(
        str(tmp_path/"execution.sqlite3"), clock=lambda: NOW + timedelta(minutes=1))
    ledger.initialize()
    reservation = ledger.reserve_approved_plan_step(
        approval_id=child_id, parent_approval_id=APPROVAL_ID,
        plan_fingerprint=fingerprint, request=original,
        expires_at=scope.expires_at,
    )
    request = replace(original, approval_id=child_id,
        idempotency_key=reservation.idempotency_key,
        authority_allowed=True, approval_present=True,
        authority_context_id="synthetic-authenticated-JKD-context")
    resolution = SimpleNamespace(
        capability_name=CAPABILITY, selected_provider_id=PROVIDER,
    )
    runner = GovernedMsaBoundaryInvoker(control, signed, ledger)
    return runner, request, resolution, catalog, boundaries, audit


def test_default_off_registers_only_dormant_capability(monkeypatch):
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    capabilities=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers=ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    assert not register_msa_mapping_foundation(
        capabilities=capabilities, providers=providers, now=NOW)
    definition = capabilities.get(capability_name=CAPABILITY, version="1.0")
    assert definition.lifecycle_status is CapabilityLifecycle.BUILDING


def test_enabled_registration_never_mints_approval_or_mapping(monkeypatch):
    monkeypatch.setenv(PROFILE_ENV, PROFILE)
    caps=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers=ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    assert register_msa_mapping_foundation(
        capabilities=caps, providers=providers, now=NOW)
    definition = caps.get(capability_name=CAPABILITY, version="1.0")
    assert definition.lifecycle_status is CapabilityLifecycle.ACTIVE
    assert definition.approval.required
    assert definition.maximum_attempts == 1


@pytest.mark.parametrize("value", ["on","yes","admin","full"])
def test_other_activation_profiles_are_denied(monkeypatch,value):
    monkeypatch.setenv(PROFILE_ENV,value)
    with pytest.raises(PermissionError,match="EXACT_RUNTIME_PROFILE_REQUIRED"):
        mapping_runtime_enabled()


def test_real_signed_teams_exact_j102_plan_prepared_and_provider_readback(tmp_path,monkeypatch):
    runner, request, resolution, catalog, ledger, audit = source(tmp_path,monkeypatch)
    first=runner.prepare_execution_plan(request=request,resolution=resolution)
    next_prepared=runner.prepare_execution_plan(request=request,resolution=resolution)
    assert first.plan.fingerprint==next_prepared.plan.fingerprint
    assert first.plan.normalized_payload["company_id"]==101
    runner.execution_ledger.authorize_execution_plan(request, first.plan)
    runner.execution_ledger.verify_execution_plan(request,next_prepared.plan)
    result=runner.invoke_execution_plan(request=request,resolution=resolution,prepared=next_prepared)
    assert result.output["status"]=="verified"
    assert result.output["approval_id"]==APPROVAL_ID
    assert ledger.find_active_for_client(client_id="101",provider="it_glue")
    assert ledger.find_active_for_external_tenant(provider="it_glue",external_tenant_id="202")
    assert len(audit.events)==2


@pytest.mark.parametrize("change", [
    ("accountStatus", "Credit Hold"),
    ("companyNumber","another-tenant"),
])
def test_changed_autotask_source_after_approved_plan_denied(tmp_path,monkeypatch,change):
    runner, request, resolution, catalog, ledger, audit = source(tmp_path,monkeypatch)
    first=runner.prepare_execution_plan(request=request,resolution=resolution)
    runner.execution_ledger.authorize_execution_plan(request,first.plan)
    catalog.company_row[change[0]]=change[1]
    with pytest.raises((ValueError,PermissionError)):
        runner.prepare_execution_plan(request=request,resolution=resolution)
    assert ledger.find_active_for_client(client_id="101",provider="it_glue") is None


def test_provider_sync_change_immediately_before_write_denied(tmp_path,monkeypatch):
    runner, request, resolution, catalog, ledger, audit = source(tmp_path,monkeypatch)
    first=runner.prepare_execution_plan(request=request,resolution=resolution)
    runner.execution_ledger.authorize_execution_plan(request,first.plan)
    catalog.itglue["attributes"]["sync-active"]=False
    with pytest.raises((ValueError,PermissionError)):
        runner.invoke_execution_plan(request=request,resolution=resolution,prepared=first)
    assert ledger.find_active_for_client(client_id="101",provider="it_glue") is None


def test_direct_invocation_never_bypasses_j102(tmp_path,monkeypatch):
    runner,request,resolution,_,ledger,_=source(tmp_path,monkeypatch)
    with pytest.raises(PermissionError, match="EXECUTION_PLAN_REQUIRED"):
        runner.invoke(request=request,resolution=resolution)
    assert ledger.find_active_for_client(client_id="101",provider="it_glue") is None


def test_unbound_or_changed_client_and_parent_authority_denied(tmp_path,monkeypatch):
    runner,request,resolution,_,ledger,_=source(tmp_path,monkeypatch)
    for modified in (
        replace(request,client_id="102"),
        replace(request,principal_id="different-owner"),
        replace(request,approval_id="planstep-"+"d"*64),
        replace(request,authority_context_id=None),
        replace(request,arguments={**request.arguments,"itglue_org_id":204}),
    ):
        with pytest.raises((ValueError,PermissionError)):
            runner.prepare_execution_plan(request=modified,resolution=resolution)
    assert ledger.find_active_for_client(client_id="101",provider="it_glue") is None



def test_actual_central_orchestrator_consumes_exact_mapping_j102_once(tmp_path, monkeypatch):
    from kernel.resolution import (
        CapabilityResolutionResult, CapabilityResolutionStatus, ResolutionOutcome,
    )
    from orchestrator.service import CentralOrchestrator
    from orchestrator.invokers import CapabilityInvokerRegistry

    runner, request, _, catalog, boundaries, audit = source(tmp_path, monkeypatch)

    class Resolved:
        def resolve(self, incoming):
            assert incoming.capability_name == CAPABILITY
            return CapabilityResolutionResult(
                execution_id=incoming.execution_id,
                correlation_id=incoming.correlation_id,
                capability_name=CAPABILITY, capability_version="1.0",
                outcome=ResolutionOutcome.RESOLVED,
                capability_status=CapabilityResolutionStatus.RESOLVED_CURRENT,
                reason_codes=("resolved",),
                eligible_provider_ids=(PROVIDER,), selected_provider_id=PROVIDER,
            )

    class Journal:
        def __init__(self):
            self.events = []
        def append(self, event_type, material):
            self.events.append((event_type, material))

    registry = CapabilityInvokerRegistry()
    registry.register(CAPABILITY, runner)
    journal = Journal()
    central = CentralOrchestrator(
        resolution=Resolved(), invoker=registry, audit=journal,
        governed_execution_ledger=runner.execution_ledger,
    )
    first = central.execute(request)
    assert first.status.value == "succeeded"
    assert boundaries.find_active_for_client(
        client_id="101", provider="it_glue")
    assert boundaries.find_active_for_external_tenant(
        provider="it_glue", external_tenant_id="202")
    assert len(audit.events) == 2
    # One signed Teams decision can cover this one action and its canonical
    # result replay without a second mapping provider write or new consent.
    replay = central.execute(request)
    assert replay.status.value == "succeeded"
    assert replay.output == first.output
    assert len(audit.events) == 2


def test_optional_runtime_builder_reuses_real_canonical_teams_stores_and_current_owner(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from jason_runtime import itglue_msa_runtime_action as module
    from jason_runtime.universal_teams_approval import UniversalTeamsApprovalInteractionFlow

    monkeypatch.setenv(PROFILE_ENV, PROFILE)
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_IDENTITY_ID", "synthetic-owner")
    monkeypatch.setenv("JASON_ITGLUE_MSA_REQUESTER_SERVICE_IDENTITY_ID", "synthetic-msa-service")
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_GRAFANA_LOGIN", "admin")
    monkeypatch.setenv("JASON_ITGLUE_MSA_READER_PRINCIPAL_ID", "synthetic-msa-reader")
    monkeypatch.setenv("JASON_ITGLUE_MSA_POLICY_FILE",
        str(__import__("pathlib").Path("infrastructure/itglue-msa-mapping/policy.json").resolve()))
    approvals = SimpleNamespace(accepted_decision=lambda _id: None)
    requests = SimpleNamespace(steps=lambda _id: ())
    grants = SimpleNamespace(decision_receipt=lambda _id: None)
    handler = UniversalTeamsApprovalInteractionFlow(
        service=SimpleNamespace(
            teams_flow=SimpleNamespace(approval_service=SimpleNamespace(repository=approvals)),
            ledger=grants),
        evidence_verifier=None, proposals=None, requests=requests,
    )
    identities = SimpleNamespace(get=lambda identity: SimpleNamespace(
        identity_id=identity,status="active",
        identity_type="human" if identity=="synthetic-owner" else "service",
        organization_id="aot"))
    from test_itglue_msa_mapping import FakeCatalog
    called = []
    def fake_provider(**kwargs):
        called.append(kwargs)
        return FakeCatalog()
    monkeypatch.setattr(module, "build_existing_itglue_msa_catalog", fake_provider)
    boundary_ledger=InMemoryClientBoundaryRepository()
    execution=SQLiteGovernedExecutionLedger(
        str(tmp_path/"execution.sqlite3"),clock=lambda:NOW)
    execution.initialize()
    action=module.build_msa_mapping_runtime_invoker(
        handler=handler, identities=identities, boundaries=boundary_ledger,
        execution_ledger=execution, openbao_url="http://openbao:8200",
        transport=object(), connector_audit=object(),
        orchestration_events_db=tmp_path/"events.sqlite3",now=lambda:NOW)
    assert isinstance(action,GovernedMsaBoundaryInvoker)
    assert action.signed_plan.owner_identity_id=="synthetic-owner"
    assert action.signed_plan.requester_service_identity_id=="synthetic-msa-service"
    assert action.signed_plan.approvals is approvals
    assert action.signed_plan.requests is requests
    assert action.signed_plan.grants is grants
    assert action.mapping.boundaries is boundary_ledger
    assert called[0]["reader_identity"]=="synthetic-msa-reader"
    assert set(called[0])=={"openbao_url","transport","audit","policy","reader_identity"}
    action.mapping.audit.close()


def test_optional_runtime_builder_disabled_does_not_load_secret_or_policy(monkeypatch):
    from jason_runtime import itglue_msa_runtime_action as module
    monkeypatch.delenv(PROFILE_ENV,raising=False)
    assert module.build_msa_mapping_runtime_invoker(
        handler=None,identities=None,boundaries=None,
        execution_ledger=None,openbao_url="",transport=None,
        connector_audit=None,orchestration_events_db=None) is None


def test_optional_runtime_builder_requires_current_owner_and_existing_verified_teams(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from jason_runtime import itglue_msa_runtime_action as module
    from jason_runtime.universal_teams_approval import UniversalTeamsApprovalInteractionFlow

    monkeypatch.setenv(PROFILE_ENV,PROFILE)
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_IDENTITY_ID","synthetic-owner")
    monkeypatch.setenv("JASON_ITGLUE_MSA_REQUESTER_SERVICE_IDENTITY_ID","synthetic-msa-service")
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_GRAFANA_LOGIN","admin")
    monkeypatch.setenv("JASON_ITGLUE_MSA_READER_PRINCIPAL_ID","synthetic-provider")
    monkeypatch.setenv("JASON_ITGLUE_MSA_POLICY_FILE",
        str(__import__("pathlib").Path("infrastructure/itglue-msa-mapping/policy.json").resolve()))
    handler=UniversalTeamsApprovalInteractionFlow(
        service=SimpleNamespace(
            teams_flow=SimpleNamespace(approval_service=SimpleNamespace(repository=object())),
            ledger=object()),
        evidence_verifier=None,proposals=None,requests=object())
    wrong=SimpleNamespace(get=lambda _:SimpleNamespace(
        identity_type="service",status="active",organization_id="aot"))
    with pytest.raises(PermissionError,match="CURRENT_OWNER_IDENTITY_UNVERIFIED"):
        module.build_msa_mapping_runtime_invoker(
            handler=handler,identities=wrong,boundaries=object(),
            execution_ledger=object(),openbao_url="",transport=object(),
            connector_audit=object(),orchestration_events_db=tmp_path/"e.sqlite3")
    with pytest.raises(PermissionError,match="EXISTING_VERIFIED_TEAMS_HANDLER_REQUIRED"):
        module.build_msa_mapping_runtime_invoker(
            handler=SimpleNamespace(service=handler.service,requests=object()),
            identities=wrong,boundaries=object(),execution_ledger=object(),
            openbao_url="",transport=object(),connector_audit=object(),
            orchestration_events_db=tmp_path/"e.sqlite3")


def test_owner_identity_cannot_impersonate_a_service_writer(monkeypatch,tmp_path):
    from types import SimpleNamespace
    from jason_runtime import itglue_msa_runtime_action as module
    from jason_runtime.universal_teams_approval import UniversalTeamsApprovalInteractionFlow
    monkeypatch.setenv(PROFILE_ENV,PROFILE)
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_IDENTITY_ID","synthetic-owner")
    monkeypatch.setenv("JASON_ITGLUE_MSA_REQUESTER_SERVICE_IDENTITY_ID","synthetic-owner")
    monkeypatch.setenv("JASON_ITGLUE_MSA_OWNER_GRAFANA_LOGIN","admin")
    monkeypatch.setenv("JASON_ITGLUE_MSA_READER_PRINCIPAL_ID","synthetic-reader")
    monkeypatch.setenv("JASON_ITGLUE_MSA_POLICY_FILE",
        str(__import__("pathlib").Path("infrastructure/itglue-msa-mapping/policy.json").resolve()))
    handler=UniversalTeamsApprovalInteractionFlow(
        service=SimpleNamespace(
            teams_flow=SimpleNamespace(approval_service=SimpleNamespace(repository=object())),
            ledger=object()),
        evidence_verifier=None,proposals=None,requests=object())
    identities=SimpleNamespace(get=lambda _:SimpleNamespace(
        identity_type="human",status="active",organization_id="aot"))
    with pytest.raises(PermissionError,match="SEPARATE_SERVICE_IDENTITY_UNVERIFIED"):
        module.build_msa_mapping_runtime_invoker(
            handler=handler,identities=identities,boundaries=object(),
            execution_ledger=object(),openbao_url="",transport=object(),
            connector_audit=object(),orchestration_events_db=tmp_path/"e.sqlite3")


def test_exact_msa_review_request_uses_existing_service_plan_issuer(monkeypatch):
    from types import SimpleNamespace
    from jason_runtime.itglue_msa_runtime_action import GovernedMsaPlanRequester

    monkeypatch.setenv(PROFILE_ENV,PROFILE)
    catalog, boundaries, audit = FakeCatalog(), InMemoryClientBoundaryRepository(), Audit()
    catalog.company_row["creditHold"] = None
    mapping = GovernedMsaMapping(
        inventory=catalog, boundaries=boundaries,
        audit=audit, approval=SimpleNamespace(approved=lambda **_:False),
        policy=POLICY, now=lambda:NOW,
    )
    signed = SimpleNamespace(
        owner_grafana_login="admin",
        requester_service_identity_id="svc-jason-msa",
        organization_id="aot",
    )
    class Issuer:
        def __init__(self):
            self.calls = []
        def submit_service_plan(self,**kwargs):
            self.calls.append(kwargs)
            return {"status":"awaiting_approval",
                    "approval_id":"planapproval-exact-mapping-test",
                    "delivered":True}

    issuer=Issuer()
    result=GovernedMsaPlanRequester(mapping,signed,issuer).request_exact_match(
        company_id=101,itglue_org_id=202)
    scope,digest=mapping.exact_source_scope(
        actor="admin",company_id=101,itglue_org_id=202)
    assert result["status"]=="awaiting_approval"
    assert result["scope_sha256"]==digest
    assert result["teams_delivery"] is True
    assert len(issuer.calls)==1
    call=issuer.calls[0]
    assert call["production"] is True
    assert call["ttl_seconds"] == 1800
    assert call["principal"].principal_id=="svc-jason-msa"
    assert call["principal"].authentication_assurance=="workload_identity"
    request=call["requests"][0]
    assert request.principal_id=="svc-jason-msa"
    assert request.organization_id=="aot"
    assert request.client_id=="101"
    assert request.requester_kind=="service"
    assert request.requested_mode=="deterministic"
    assert request.permission_mode=="execute"
    assert request.arguments=={
        "company_id":101,"itglue_org_id":202,"scope_sha256":digest}
    assert boundaries.find_active_for_client(
        client_id="101",provider="it_glue") is None
    assert audit.events == []


def test_msa_plan_requester_does_not_issue_without_active_profile_or_source(monkeypatch):
    from types import SimpleNamespace
    from jason_runtime.itglue_msa_runtime_action import GovernedMsaPlanRequester
    catalog, boundaries, audit = FakeCatalog(), InMemoryClientBoundaryRepository(), Audit()
    mapping=GovernedMsaMapping(
        inventory=catalog,boundaries=boundaries,audit=audit,
        approval=SimpleNamespace(approved=lambda **_:False),
        policy=POLICY, now=lambda:NOW,
    )
    class NoIssuer:
        def submit_service_plan(self, **kwargs):
            raise AssertionError("must not issue Teams approval")
    requester=GovernedMsaPlanRequester(
        mapping=mapping,
        signed_plan=SimpleNamespace(
            owner_grafana_login="admin",
            requester_service_identity_id="svc-jason-msa",
            organization_id="aot",
        ),
        issuer=NoIssuer(),
    )
    monkeypatch.delenv(PROFILE_ENV,raising=False)
    with pytest.raises(PermissionError,match="NOT_ACTIVE"):
        requester.request_exact_match(company_id=101,itglue_org_id=202)
    monkeypatch.setenv(PROFILE_ENV,PROFILE)
    catalog.company_row["accountStatus"]="Credit Hold"
    with pytest.raises(ValueError,match="ACCOUNT_STATUS_UDF_UNVERIFIED"):
        requester.request_exact_match(company_id=101,itglue_org_id=202)
