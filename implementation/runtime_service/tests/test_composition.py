from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from jason_runtime.composition import RuntimeSettings, build_runtime_application
from jason_runtime.procurement_web_read import (
    CAPABILITY as PROCUREMENT_WEB_PRODUCT_READ,
    PROFILE as PROCUREMENT_WEB_READ_PROFILE,
    PROFILE_ENV as PROCUREMENT_WEB_READ_PROFILE_ENV,
)
from jason_runtime.dnsfilter_mcp_mutation import (
    DNSFILTER_MCP_MUTATION_ENABLED_ENV,
    DNSFILTER_MCP_MUTATION_POLICY_CREATE_ACCEPTANCE_CAPABILITY,
    DNSFILTER_MCP_MUTATION_POLICY_CREATE_ACCEPTANCE_PROFILE,
    DNSFILTER_MCP_MUTATION_POLICY_DELETE_ACCEPTANCE_CAPABILITY,
    DNSFILTER_MCP_MUTATION_POLICY_DELETE_ACCEPTANCE_PROFILE,
    DNSFILTER_MCP_MUTATION_PROFILE_ENV,
    DNSFILTER_MCP_MUTATION_PROVIDER,
)
from orchestrator.backup_capability_catalog import (
    BACKUP_BACKUPIQ_ALERT_SEARCH,
    BACKUP_ENDPOINT_ASSET_READ,
    BACKUP_ENDPOINT_ASSET_SEARCH,
    BACKUP_ENDPOINT_BACKUP_SEARCH,
)
from orchestrator.dnsfilter_mcp_mutation_capability_catalog import (
    DNSFILTER_MCP_MUTATION_TOOLS,
)
from orchestrator.dns_protection_capability_catalog import (
    DNS_INVESTIGATION_ANOMALY_SEARCH,
    DNS_INVESTIGATION_BLOCKED_TRAFFIC_SEARCH,
    DNS_INVESTIGATION_QUERY_EXPLAIN,
    DNS_INVESTIGATION_QUERY_SEARCH,
    DNS_PROTECTION_AGENT_COUNTS_READ,
    DNS_PROTECTION_AGENT_DUPLICATE_SEARCH,
    DNS_PROTECTION_AGENT_SEARCH,
    DNS_PROTECTION_AGENT_STALE_SEARCH,
    DNS_PROTECTION_AGENT_VERSION_REPORT,
    DNS_PROTECTION_ORGANIZATION_READ,
    DNS_PROTECTION_POLICY_CATEGORY_SEARCH,
    DNS_PROTECTION_POLICY_SEARCH,
    DNS_PROTECTION_SITE_DRIFT_SEARCH,
    DNS_PROTECTION_SITE_SEARCH,
    DNS_PROTECTION_UNBLOCK_REQUEST_COUNT_READ,
    DNS_PROTECTION_UNBLOCK_REQUEST_SEARCH,
)
from orchestrator.conversation_action_intent import GovernedActionConversationIntentResolver
from orchestrator.conversation_resource_intent import (
    GovernedResourceConversationIntentResolver,
    MetadataFirstResourceInquiryInterpreter,
)
from orchestrator.governed_semantic_coverage import GovernedSemanticCoverageIntentResolver
from orchestrator.resource_reasoner import MetadataResourceCapabilityReasoner
from orchestrator.system_registry_resource import (
    SYSTEM_REGISTRY_READ,
    SYSTEM_REGISTRY_SEARCH,
    SYSTEM_REGISTRY_TRACE,
)


def _trusted_registry(root: Path) -> Path:
    private = Ed25519PrivateKey.generate()
    public = private.public_key()
    pem = public.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    der = public.public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    public_path = root / "openclaw.pub.pem"
    public_path.write_bytes(pem)
    registry = root / "registry.json"
    registry.write_text(
        json.dumps(
            {
                "keys": [
                    {
                        "key_id": "openclaw-gateway-2",
                        "machine_identity": "svc-openclaw-gateway",
                        "public_key_path": str(public_path),
                        "sha256_fingerprint": hashlib.sha256(der).hexdigest(),
                        "status": "active",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return registry


def _settings(tmp_path: Path, *, ollama_model: str = "local-test") -> RuntimeSettings:
    return RuntimeSettings(
        authority_db=tmp_path / "authority.sqlite3",
        playbook_owner_approval_policy=tmp_path / "playbook-owner-pilot.json",
        bindings_db=tmp_path / "bindings.sqlite3",
        continuation_db=tmp_path / "continuation.sqlite3",
        replay_db=tmp_path / "replay.sqlite3",
        governed_execution_db=tmp_path / "governed-execution.sqlite3",
        security_audit_db=tmp_path / "security.sqlite3",
        orchestration_events_db=tmp_path / "events.sqlite3",
        model_usage_db=tmp_path / "model-usage.sqlite3",
        resolution_memory_db=tmp_path / "resolution-memory.sqlite3",
        dynamic_conversation_context_db=tmp_path / "dynamic-conversation-context.sqlite3",
        dnsfilter_mcp_oauth_db=tmp_path / "dnsfilter-mcp-oauth.sqlite3",
        trusted_keys_registry=_trusted_registry(tmp_path),
        openbao_url="http://openbao:8200",
        openbao_role_id_path=tmp_path / "role_id",
        openbao_secret_id_path=tmp_path / "secret_id",
        ollama_url="http://jason-ollama:11434",
        ollama_model=ollama_model,
        allowed_machine_identities=frozenset({"svc-openclaw-gateway"}),
    )


def test_production_composition_builds_and_serves_internal_health(tmp_path):
    settings = _settings(tmp_path)

    application = build_runtime_application(settings)
    response = application.dispatch(method="GET", path="/healthz", headers={}, body=b"")

    # Constant Contact import is a separately activated capability and must
    # remain absent from the default runtime, especially the ticket worker.
    assert application.constant_contact_import_workflow is None
    assert application.capabilities.get(
        capability_name="marketing.contact.import", version="1.0",
    ).lifecycle_status.value == "building"
    assert "marketing.contact.import" not in set(
        application.governed_orchestrator._invoker.registered_capabilities()
    )

    assert response.status_code == 200
    assert response.body["authority"] == "central-orchestrator"
    assert (tmp_path / "authority.sqlite3").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "bindings.sqlite3").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "continuation.sqlite3").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "replay.sqlite3").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "security.sqlite3").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "events.sqlite3").stat().st_mode & 0o777 == 0o600



def test_playbook_approve_callback_remains_live_when_maintenance_is_split(tmp_path, monkeypatch):
    """The HTTP process must consume genuine owner clicks, not spawn card producers."""
    from datetime import datetime, timedelta, timezone

    from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore
    from autonomous_remediation.playbook_autonomy_review import PlaybookAutonomyReviewService
    from connectors.src.jason_connectors.approval_requests import (
        ApprovalRequestService,
        SQLiteApprovalRequestRepository,
    )
    from jason_runtime.maintenance_process import http_runtime_settings
    from jason_runtime.playbook_autonomy_review import (
        OwnerOnlyPlaybookAutonomyAuthority,
        PlaybookAutonomyApprovalInteractionFlow,
        PlaybookAutonomyReviewMaintenance,
    )
    from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
    from orchestrator.teams_identity_binding_sqlite import SQLiteMicrosoftIdentityBindingStore

    monkeypatch.setattr(
        "jason_runtime.composition.approval_owner_identities",
        lambda: frozenset(),  # Reproduce production's empty shared owner list.
    )
    pilot = tmp_path / "playbook-owner-pilot.json"
    pilot.write_text(json.dumps({
        "schema_version": "1.0",
        "organization_id": "aot",
        "capability": "playbook.autonomy.promote",
        "policy_mode": "owner_only_test",
        "owner_identity_ids": ["person-owner"],
        "allowed_requested_modes": ["promote:demo@1.0.0"],
    }), encoding="utf-8")
    pilot.chmod(0o600)
    registry = tmp_path / "demo-registry.json"
    registry.write_text(json.dumps({
        "schema_version": 2,
        "playbooks": [{
            "id": "demo", "name": "Demonstration", "version": "1.0.0",
            "lifecycle": "production", "enabled": True,
            "source": "tests/no-provider.md", "review_status": "test_only",
            "autonomy": {
                "activation": "autonomous",
                "required_gates": ["identity"],
                "allowed_capabilities": ["service.ticket.note.create"],
                "policy_id": "playbook-autonomy:demo",
            },
        }],
    }), encoding="utf-8")
    settings = replace(
        _settings(tmp_path),
        autonomy_review_enabled=True,
        autonomy_playbook_registry=registry,
        autonomy_review_db=tmp_path / "review.sqlite3",
        autonomy_promotion_db=tmp_path / "promotions.sqlite3",
        autonomy_review_audit_path=tmp_path / "review-audit.jsonl",
    )
    SQLiteMicrosoftIdentityBindingStore(settings.bindings_db).put(
        MicrosoftIdentityBinding(
            microsoft_tenant_id="tenant-a",
            microsoft_object_id="object-owner",
            jason_identity_id="person-owner",
        )
    )
    serving = http_runtime_settings(settings)
    assert serving.autonomy_review_enabled is False
    assert serving.playbook_approval_ingress_enabled is True

    application = build_runtime_application(serving)
    dispatcher = application.ingress.ingress.approval_flow
    assert isinstance(dispatcher.fallback, PlaybookAutonomyApprovalInteractionFlow)
    assert dispatcher.fallback.approval_service.authority.owner_identity_ids == frozenset({"person-owner"})
    assert dispatcher.fallback.approval_service.authority.allowed_requested_modes == frozenset({"promote:demo@1.0.0"})
    assert not dispatcher.fallback.approval_service.authority.can_approve(
        approver_identity_id="person-owner",
        organization_id="aot", client_id=None,
        capability="playbook.autonomy.promote",
        requested_mode="promote:unrelated@1.0.0",
    )
    assert not any(
        isinstance(item, PlaybookAutonomyReviewMaintenance)
        for item in application.maintenance.services
    ), "HTTP must never duplicate the scheduled approval request generator"

    requests = SQLiteApprovalRequestRepository(settings.autonomy_review_db)
    promotions = SQLitePlaybookAutonomyApprovalStore(settings.autonomy_promotion_db)
    # Seed an independently preapproved scope; the pilot is explicitly
    # forbidden to create new operational promotion authority.
    from autonomous_remediation.playbook_autonomy_scope import registered_autonomy_scope
    exact = registered_autonomy_scope(registry_path=registry, playbook_id="demo")
    existing = promotions.new(
        playbook_id=exact.playbook_id,
        playbook_version=exact.playbook_version,
        policy_id=exact.policy_id,
        allowed_capabilities=exact.allowed_capabilities,
        approved_by="person-owner",
    )
    promotions.put(existing)
    review = PlaybookAutonomyReviewService(
        registry_path=registry,
        promotion_store=promotions,
        owner_identity_ids=frozenset({"person-owner"}),
        audit_path=settings.autonomy_review_audit_path,
    )
    service = ApprovalRequestService(
        repository=requests,
        authority=OwnerOnlyPlaybookAutonomyAuthority({"person-owner"}),
    )
    now = datetime.now(timezone.utc)
    request = review.build_request(
        playbook_id="demo", requested_by="svc-test-runner",
        now=now, ttl=timedelta(minutes=5),
    )
    service.create(request, now=now)

    # The exact HTTP composition, using its independent SQLite connection,
    # rejects an unbound Microsoft actor while leaving the request pending.
    import pytest
    with pytest.raises(PermissionError, match="not bound"):
        dispatcher.handle(
            approval_id=request.approval_id,
            decision="approve",
            microsoft_tenant_id="tenant-a",
            microsoft_object_id="object-unbound",
            conversation_id="test-conversation",
            channel_response_id="unbound-message",
            decided_at=now + timedelta(seconds=20),
        )
    assert requests.get(request.approval_id).status.value == "pending"

    accepted = dispatcher.handle(
        approval_id=request.approval_id,
        decision="approve",
        microsoft_tenant_id="tenant-a",
        microsoft_object_id="object-owner",
        conversation_id="test-conversation",
        channel_response_id="owner-message",
        decided_at=now + timedelta(seconds=30),
    )
    assert accepted["status"] == "completed"
    receipt = requests.accepted_decision(request.approval_id)
    assert receipt is not None
    assert receipt.status == "approved"
    assert receipt.decided_by == "person-owner"
    assert receipt.channel_response_id == "owner-message"
    # The only resulting promotion is in the isolated test database. No
    # provider action, production authority or real Teams message was touched.
    assert len(promotions.list_all()) == 1
    assert promotions.list_all()[0].approval_id == existing.approval_id

    # A second button delivery cannot reuse the already-consumed approval.
    with pytest.raises(ValueError, match="no longer pending"):
        dispatcher.handle(
            approval_id=request.approval_id,
            decision="approve",
            microsoft_tenant_id="tenant-a",
            microsoft_object_id="object-owner",
            conversation_id="test-conversation",
            channel_response_id="replayed-owner-message",
            decided_at=now + timedelta(seconds=40),
        )
    assert len(promotions.list_all()) == 1
    assert requests.accepted_decision(request.approval_id).channel_response_id == "owner-message"


def test_procurement_web_profile_seeds_exact_aot_observe_authority(tmp_path, monkeypatch):
    monkeypatch.setenv(PROCUREMENT_WEB_READ_PROFILE_ENV, PROCUREMENT_WEB_READ_PROFILE)
    application = build_runtime_application(_settings(tmp_path))

    grants = application.identity_authority.grants.list_for_subject("organization:aot")
    matching = [grant for grant in grants if grant.capability == PROCUREMENT_WEB_PRODUCT_READ]

    assert len(matching) == 1
    assert matching[0].organization_id == "aot"
    assert matching[0].client_id is None
    assert matching[0].permission.value == "observe"
    assert matching[0].approval_required is False
    assert matching[0].status == "active"


def test_backup_capabilities_are_composed_but_provider_stays_gated_by_default(tmp_path):
    application = build_runtime_application(_settings(tmp_path))
    for capability_name in (
        BACKUP_ENDPOINT_ASSET_SEARCH,
        BACKUP_ENDPOINT_ASSET_READ,
        BACKUP_ENDPOINT_BACKUP_SEARCH,
        BACKUP_BACKUPIQ_ALERT_SEARCH,
    ):
        capability = application.capabilities.get_current(
            capability_name=capability_name,
        )
        assert capability is not None
        assert capability.metadata["read_only"] == "true"
        assert capability.metadata["client_partition_enforced_by"] == (
            "validated_backup_net_customer_boundary"
        )


def test_dnsfilter_capabilities_are_composed_active_but_providers_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr("jason_runtime.datto_component_execution.configured_pilot", lambda: None)
    application = build_runtime_application(_settings(tmp_path))
    expected = {
        DNS_PROTECTION_ORGANIZATION_READ,
        DNS_PROTECTION_SITE_SEARCH,
        DNS_PROTECTION_POLICY_SEARCH,
        DNS_PROTECTION_AGENT_SEARCH,
        DNS_PROTECTION_AGENT_COUNTS_READ,
        DNS_INVESTIGATION_QUERY_SEARCH,
        DNS_INVESTIGATION_QUERY_EXPLAIN,
        DNS_INVESTIGATION_BLOCKED_TRAFFIC_SEARCH,
        DNS_INVESTIGATION_ANOMALY_SEARCH,
        DNS_PROTECTION_AGENT_STALE_SEARCH,
        DNS_PROTECTION_AGENT_VERSION_REPORT,
        DNS_PROTECTION_AGENT_DUPLICATE_SEARCH,
        DNS_PROTECTION_SITE_DRIFT_SEARCH,
        DNS_PROTECTION_POLICY_CATEGORY_SEARCH,
        DNS_PROTECTION_UNBLOCK_REQUEST_SEARCH,
        DNS_PROTECTION_UNBLOCK_REQUEST_COUNT_READ,
    }
    for capability_name in expected:
        capability = application.capabilities.get_current(
            capability_name=capability_name,
            allow_pilot=True,
        )
        assert capability is not None
        assert capability.lifecycle_status.value == "active"
        assert capability.metadata["read_only"] == "true"
        assert capability.metadata["client_partition_enforced_by"] == (
            "validated_dnsfilter_organization_boundary"
        )


def test_dnsfilter_runtime_enablement_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr("jason_runtime.datto_component_execution.configured_pilot", lambda: None)
    settings = replace(
        _settings(tmp_path),
        dnsfilter_enabled=True,
        dnsfilter_openbao_role_id_path=tmp_path / "dnsfilter-role",
        dnsfilter_openbao_secret_id_path=tmp_path / "dnsfilter-secret",
        dnsfilter_mcp_enabled=True,
        dnsfilter_mcp_oauth_db=tmp_path / "dnsfilter-mcp-oauth.sqlite3",
    )
    settings.validate()
    application = build_runtime_application(settings)
    assert application.capabilities.get_current(
        capability_name=DNS_PROTECTION_AGENT_SEARCH,
        allow_pilot=True,
    ) is not None
    assert application.capabilities.get_current(
        capability_name=DNS_INVESTIGATION_QUERY_SEARCH,
        allow_pilot=True,
    ) is not None


def test_production_conversation_planning_is_resource_first_and_metadata_driven(tmp_path):
    application = build_runtime_application(_settings(tmp_path))

    governed_ingress = application.ingress.ingress
    resolvers = governed_ingress.flow.intent_resolver.resolvers

    assert len(resolvers) == 2
    assert isinstance(resolvers[0], GovernedSemanticCoverageIntentResolver)
    resource_resolver = resolvers[0].delegate
    assert isinstance(resource_resolver, GovernedResourceConversationIntentResolver)
    assert isinstance(resource_resolver.planner.reasoner, MetadataResourceCapabilityReasoner)
    deterministic_interpreter = resource_resolver.interpreter
    assert isinstance(deterministic_interpreter, MetadataFirstResourceInquiryInterpreter)
    language_reasoner = deterministic_interpreter.fallback.reasoner
    assert set(language_reasoner.resource_types) >= {
        "endpoint",
        "endpoint_alert",
        "endpoint_audit",
        "endpoint_software",
        "alert",
        "management_site",
        "system_registry",
    }
    assert set(language_reasoner.selector_keys) >= {
        "entity_type",
        "environment",
        "from",
        "hostname",
        "lifecycle",
        "name",
        "priority",
        "query",
        "registry_id",
        "resource_id",
        "serial_number",
        "severity",
        "site",
        "site_id",
        "software",
        "status",
        "to",
    }
    assert language_reasoner.fact_hints
    assert "last logged in user" in language_reasoner.fact_hints
    assert "operating system" in language_reasoner.fact_hints
    assert "bitlocker status" in language_reasoner.fact_hints
    invokers = governed_ingress.flow.orchestrator._invoker.registered_capabilities()
    assert SYSTEM_REGISTRY_SEARCH in invokers
    assert SYSTEM_REGISTRY_READ in invokers
    assert SYSTEM_REGISTRY_TRACE in invokers
    assert isinstance(resolvers[1], GovernedActionConversationIntentResolver)


def test_runtime_settings_fail_closed_without_local_reasoning_model(tmp_path):
    settings = RuntimeSettings(
        authority_db=tmp_path / "authority.sqlite3",
        bindings_db=tmp_path / "bindings.sqlite3",
        continuation_db=tmp_path / "continuation.sqlite3",
        replay_db=tmp_path / "replay.sqlite3",
        governed_execution_db=tmp_path / "governed-execution.sqlite3",
        security_audit_db=tmp_path / "security.sqlite3",
        orchestration_events_db=tmp_path / "events.sqlite3",
        trusted_keys_registry=tmp_path / "registry.json",
        openbao_url="http://openbao:8200",
        openbao_role_id_path=tmp_path / "role_id",
        openbao_secret_id_path=tmp_path / "secret_id",
        ollama_url="http://jason-ollama:11434",
        ollama_model="",
        allowed_machine_identities=frozenset({"svc-openclaw-gateway"}),
    )

    try:
        settings.validate()
    except ValueError as error:
        assert "JASON_OLLAMA_MODEL" in str(error)
    else:
        raise AssertionError("runtime must fail closed without an explicit local model")


def test_production_authority_uses_governed_provider_read_matcher(tmp_path):
    from orchestrator.provider_read_authority import GovernedProviderReadAuthorityMatcher

    application = build_runtime_application(_settings(tmp_path))

    authority = application.ingress.ingress.flow.request_factory.authority

    assert isinstance(authority.capability_matcher, GovernedProviderReadAuthorityMatcher)


def test_production_composition_selects_conversation_experience_when_enabled(tmp_path):
    settings = _settings(tmp_path)
    settings = RuntimeSettings(
        **{
            field.name: getattr(settings, field.name)
            for field in __import__("dataclasses").fields(settings)
            if field.name not in {
                "dynamic_conversation_enabled",
                "conversation_experience_enabled",
            }
        },
        dynamic_conversation_enabled=True,
        conversation_experience_enabled=True,
    )

    application = build_runtime_application(settings)

    flow = application.ingress.ingress.flow

    assert type(flow).__name__ == "TeamsConversationExperienceFlow"


def test_runtime_composition_declares_integration_broker_foundation():
    from pathlib import Path

    source = Path(
        "implementation/runtime_service/src/jason_runtime/composition.py"
    ).read_text()

    assert "IntegrationBroker(" in source
    assert "build_datto_rmm_manifest()" in source
    assert "integration_broker.register(" in source


def test_runtime_composition_registers_endpoint_security_reads_only(tmp_path):
    from orchestrator.resource_capability_catalog import (
        ENDPOINT_SECURITY_DETECTION_READ,
        ENDPOINT_SECURITY_DETECTION_SEARCH,
        ENDPOINT_SECURITY_POLICY_READ,
        ENDPOINT_SECURITY_QUARANTINE_SEARCH,
        ENDPOINT_SECURITY_SCAN_HISTORY_SEARCH,
        ENDPOINT_SECURITY_STATUS_READ,
    )

    application = build_runtime_application(_settings(tmp_path))
    invokers = (
        application.ingress.ingress.flow.orchestrator._invoker.registered_capabilities()
    )
    expected = {
        ENDPOINT_SECURITY_STATUS_READ,
        ENDPOINT_SECURITY_DETECTION_SEARCH,
        ENDPOINT_SECURITY_DETECTION_READ,
        ENDPOINT_SECURITY_POLICY_READ,
        ENDPOINT_SECURITY_SCAN_HISTORY_SEARCH,
        ENDPOINT_SECURITY_QUARANTINE_SEARCH,
    }

    assert expected <= set(invokers)
    assert "endpoint.security.scan.execute" not in invokers
    assert "endpoint.security.isolate" not in invokers
    assert "endpoint.security.quarantine.execute" not in invokers

def test_backup_net_full_access_profile_is_an_explicit_runtime_setting(tmp_path):
    settings = replace(
        _settings(tmp_path),
        backup_net_enabled=True,
        backup_net_access_profile="full_access",
        backup_net_full_access_openbao_role_id_path=tmp_path / "backup-full-role",
        backup_net_full_access_openbao_secret_id_path=tmp_path / "backup-full-secret",
    )
    settings.validate()
    application = build_runtime_application(settings)
    assert application.capabilities.get_current(
        capability_name=BACKUP_ENDPOINT_ASSET_SEARCH
    ) is not None


def test_backup_net_unknown_access_profile_fails_closed(tmp_path):
    settings = replace(_settings(tmp_path), backup_net_access_profile="unmanaged")
    try:
        settings.validate()
    except ValueError as error:
        assert "JASON_BACKUP_NET_ACCESS_PROFILE" in str(error)
    else:
        raise AssertionError("unknown Backup.net access profile must fail closed")

def test_dnsfilter_mutation_surface_is_dormant_in_default_composition(
    tmp_path, monkeypatch
):
    monkeypatch.delenv(DNSFILTER_MCP_MUTATION_PROFILE_ENV, raising=False)
    monkeypatch.delenv(DNSFILTER_MCP_MUTATION_ENABLED_ENV, raising=False)
    monkeypatch.setattr(
        "jason_runtime.datto_component_execution.configured_pilot",
        lambda: None,
    )
    application = build_runtime_application(_settings(tmp_path))

    for capability_name in DNSFILTER_MCP_MUTATION_TOOLS:
        definition = application.capabilities.get(
            capability_name=capability_name,
            version="1.0",
        )
        assert definition.lifecycle_status.value == "building"

    provider = (
        application.governed_orchestrator
        ._resolution
        ._providers
        .get(DNSFILTER_MCP_MUTATION_PROVIDER)
    )
    assert provider.lifecycle_status.value == "planned"
    assert provider.health_status.value == "unknown"
    assert provider.approval_status.value == "blocked"

    registered = set(
        application.governed_orchestrator
        ._invoker
        .registered_capabilities()
    )
    assert set(DNSFILTER_MCP_MUTATION_TOOLS).isdisjoint(registered)


def test_dnsfilter_policy_create_acceptance_profile_registers_only_create(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        DNSFILTER_MCP_MUTATION_PROFILE_ENV,
        DNSFILTER_MCP_MUTATION_POLICY_CREATE_ACCEPTANCE_PROFILE,
    )
    monkeypatch.setenv(DNSFILTER_MCP_MUTATION_ENABLED_ENV, "true")
    monkeypatch.setattr(
        "jason_runtime.datto_component_execution.configured_pilot",
        lambda: None,
    )
    application = build_runtime_application(_settings(tmp_path))

    for capability_name in DNSFILTER_MCP_MUTATION_TOOLS:
        definition = application.capabilities.get(
            capability_name=capability_name,
            version="1.0",
        )
        expected = (
            "active"
            if capability_name
            == DNSFILTER_MCP_MUTATION_POLICY_CREATE_ACCEPTANCE_CAPABILITY
            else "building"
        )
        assert definition.lifecycle_status.value == expected

    provider = (
        application.governed_orchestrator
        ._resolution
        ._providers
        .get(DNSFILTER_MCP_MUTATION_PROVIDER)
    )
    assert provider.lifecycle_status.value == "available"
    assert provider.health_status.value == "healthy"
    assert provider.approval_status.value == "approved"

    registered = set(
        application.governed_orchestrator
        ._invoker
        .registered_capabilities()
    )
    active_mutations = set(DNSFILTER_MCP_MUTATION_TOOLS).intersection(
        registered
    )
    assert active_mutations == {
        DNSFILTER_MCP_MUTATION_POLICY_CREATE_ACCEPTANCE_CAPABILITY
    }


def test_dnsfilter_policy_delete_acceptance_profile_registers_only_delete(
    tmp_path, monkeypatch
):
    monkeypatch.setenv(
        DNSFILTER_MCP_MUTATION_PROFILE_ENV,
        DNSFILTER_MCP_MUTATION_POLICY_DELETE_ACCEPTANCE_PROFILE,
    )
    monkeypatch.setenv(DNSFILTER_MCP_MUTATION_ENABLED_ENV, "true")
    monkeypatch.setattr(
        "jason_runtime.datto_component_execution.configured_pilot",
        lambda: None,
    )
    application = build_runtime_application(_settings(tmp_path))

    for capability_name in DNSFILTER_MCP_MUTATION_TOOLS:
        definition = application.capabilities.get(
            capability_name=capability_name,
            version="1.0",
        )
        expected = (
            "active"
            if capability_name
            == DNSFILTER_MCP_MUTATION_POLICY_DELETE_ACCEPTANCE_CAPABILITY
            else "building"
        )
        assert definition.lifecycle_status.value == expected

    provider = (
        application.governed_orchestrator
        ._resolution
        ._providers
        .get(DNSFILTER_MCP_MUTATION_PROVIDER)
    )
    assert provider.lifecycle_status.value == "available"
    assert provider.health_status.value == "healthy"
    assert provider.approval_status.value == "approved"

    registered = set(
        application.governed_orchestrator
        ._invoker
        .registered_capabilities()
    )
    active_mutations = set(DNSFILTER_MCP_MUTATION_TOOLS).intersection(
        registered
    )
    assert active_mutations == {
        DNSFILTER_MCP_MUTATION_POLICY_DELETE_ACCEPTANCE_CAPABILITY
    }


def test_canonical_teams_workflow_approval_dependency_is_registered_on_real_ingress(tmp_path):
    """One existing Teams ingress, not another HTTP callback or approval bot."""
    from types import SimpleNamespace
    from jason_runtime.procurement_teams_flow import ApprovalInteractionDispatcher

    observed=[]
    def safe_handler(**arguments):
        observed.append(arguments)
        return {"status":"completed","executed":False}

    handler=SimpleNamespace(handle=safe_handler)
    app=build_runtime_application(
        _settings(tmp_path),
        teams_workflow_approval_handlers={"expenseapproval-":handler},
    )
    dispatcher=app.ingress.ingress.approval_flow
    assert isinstance(dispatcher,ApprovalInteractionDispatcher)
    assert dispatcher.workflow_routes=={"expenseapproval-":handler}
    result=dispatcher.handle(approval_id="expenseapproval-exact-controlled")
    assert result=={"status":"completed","executed":False}
    assert len(observed)==1
    assert observed[0]["approval_id"]=="expenseapproval-exact-controlled"
    # Protected existing routes are never redirected into this hook.
    import pytest
    with pytest.raises(PermissionError,match="universal plan"):
        dispatcher.handle(approval_id="planapproval-fake")
    assert len(observed)==1


def test_canonical_teams_workflow_extensions_cannot_override_legacy_approval_routes(tmp_path):
    from types import SimpleNamespace
    import pytest
    handler=SimpleNamespace(handle=lambda **kwargs:{"status":"ignored"})
    with pytest.raises(ValueError,match="overlapping"):
        build_runtime_application(
            _settings(tmp_path),
            teams_workflow_approval_handlers={"procapproval-":handler},
        )


def test_owner_uat_is_not_registered_when_disabled(tmp_path):
    """Default-off UAT adds no callback or issuer to real runtime composition."""
    from jason_runtime.universal_interaction.owner_uat import APPROVAL_PREFIX
    app = build_runtime_application(_settings(tmp_path))
    dispatcher = app.ingress.ingress.approval_flow
    assert APPROVAL_PREFIX not in dispatcher.workflow_routes
    assert not any(
        svc.__class__.__name__ == "OwnerUatMaintenance"
        for svc in app.maintenance.services
    )


def test_owner_uat_registered_only_with_separately_enabled_nonexecuting_mode(tmp_path):
    """One existing signed callback dispatcher and one existing worker cycle."""
    from jason_runtime.universal_interaction.owner_uat import (
        APPROVAL_PREFIX, OwnerUatDecisionFlow, OwnerUatMaintenance,
    )
    cfg = replace(
        _settings(tmp_path),
        owner_uat_mode="nonexecuting_test_only",
        owner_uat_worker_enabled=True,
        owner_uat_session_id="OneShot-October17",
        release_mobile_approval_db=tmp_path / "existing-owner-approvals.db",
    )
    app = build_runtime_application(cfg)
    dispatcher = app.ingress.ingress.approval_flow
    assert isinstance(dispatcher.workflow_routes[APPROVAL_PREFIX], OwnerUatDecisionFlow)
    maintenance = [m for m in app.maintenance.services
                   if isinstance(m, OwnerUatMaintenance)]
    assert len(maintenance) == 1
    assert maintenance[0].session_id == "OneShot-October17"
    assert maintenance[0].issuer.universal_interactions.channels["teams"].channel_id == "teams"
    # Do NOT call tick: that would attempt a real gateway send.


def test_owner_uat_invalid_environment_modes_fail_closed(tmp_path):
    import pytest
    settings = _settings(tmp_path)
    for bad in (
        {"owner_uat_mode": "production"},
        {"owner_uat_worker_enabled": True},
        {"owner_uat_mode": "nonexecuting_test_only", "owner_uat_session_id": ""},
        {"owner_uat_mode": "nonexecuting_test_only",
         "owner_uat_session_id": "../../../escape"},
    ):
        with pytest.raises(ValueError, match="UAT"):
            replace(settings, **bad).validate()


def test_owner_reviewed_teams_release_mode_requires_exact_v2_policy(tmp_path):
    import pytest
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        policy_file, reviewed_policy_file,
    )

    v1 = policy_file(tmp_path)
    mobile_db = tmp_path / "owner-approvals.sqlite3"
    release_root = tmp_path / "release-state"
    cfg = replace(
        _settings(tmp_path),
        release_mobile_approval_mode="owner_reviewed",
        release_mobile_approval_policy=v1,
        release_mobile_approval_db=mobile_db,
        release_mobile_state_root=release_root,
    )
    cfg.validate()
    with pytest.raises(PermissionError, match="mode and reviewed policy version"):
        build_runtime_application(cfg)

    v2 = reviewed_policy_file(tmp_path)
    cfg = replace(cfg, release_mobile_approval_policy=v2)
    app = build_runtime_application(cfg)
    # A new Teams policy neither enables broad UTA nor issues a card by itself.
    assert app is not None
    assert cfg.universal_approval_mode == "off"
    assert release_root.joinpath("mobile-release-offers").is_dir() is False
    from jason_runtime.mobile_release_approval import MobileReleaseApprovalMaintenance
    release_workers = [
        service for service in app.maintenance.services
        if isinstance(service, MobileReleaseApprovalMaintenance)
    ]
    assert len(release_workers) == 1
    assert release_workers[0].sender.owner_identity_email_fallbacks == {
        "person-al": "al@teamaot.com",
    }


def test_v3_production_repair_is_a_separately_opted_in_reviewed_runtime(tmp_path):
    import pytest
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        reviewed_policy_file,
    )
    from jason_runtime.mobile_release_approval import MobileReleaseApprovalMaintenance

    v3 = reviewed_policy_file(
        tmp_path, schema_version="3.0",
        allowed_risk_profiles=[
            "normal", "production_control_core", "production_repair",
        ],
    )
    cfg = replace(
        _settings(tmp_path),
        release_mobile_approval_mode="owner_reviewed",
        release_mobile_approval_policy=v3,
        release_mobile_approval_db=tmp_path / "v3-approval.sqlite3",
        release_mobile_state_root=tmp_path / "v3-release-root",
    )
    cfg.validate()
    app = build_runtime_application(cfg)
    services = [
        m for m in app.maintenance.services
        if isinstance(m, MobileReleaseApprovalMaintenance)
    ]
    assert len(services) == 1
    assert services[0].required_policy_version == "3.0"
    assert services[0].sender.owner_identity_ids == ("person-al",)
    assert cfg.universal_approval_mode == "off"
    assert not (cfg.release_mobile_state_root / "mobile-release-offers").exists()

    # Even the newly implemented V3 cannot be silently used by a V1 worker.
    with pytest.raises(PermissionError, match="mode and reviewed policy version"):
        build_runtime_application(replace(cfg, release_mobile_approval_mode="owner_only_pilot"))


def test_v31_signed_owner_release_runtime_starts_without_teams_card_worker(tmp_path):
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        reviewed_policy_file,
    )
    from jason_runtime.mobile_release_approval import MobileReleaseApprovalMaintenance

    v31 = reviewed_policy_file(
        tmp_path,
        schema_version="3.1",
        high_impact_review={
            "owner_exact_sha_required": True,
            "authenticated_entra_owner_decision_required": True,
            "independent_native_release_health_required": True,
            "protected_release_gates_unchanged": True,
        },
    )
    cfg = replace(
        _settings(tmp_path),
        release_mobile_approval_mode="owner_reviewed",
        release_mobile_approval_worker_enabled=True,
        release_mobile_approval_policy=v31,
        release_mobile_approval_db=tmp_path / "v31-approvals.sqlite3",
        release_mobile_state_root=tmp_path / "v31-release-root",
    )
    cfg.validate()
    app = build_runtime_application(cfg)
    assert app is not None
    assert cfg.universal_approval_mode == "off"
    assert not any(
        isinstance(service, MobileReleaseApprovalMaintenance)
        for service in app.maintenance.services
    )
    assert not (cfg.release_mobile_state_root / "mobile-release-offers").exists()
    import pytest
    with pytest.raises(PermissionError, match="mode and reviewed policy version"):
        build_runtime_application(replace(cfg, release_mobile_approval_mode="owner_only_pilot"))
    with pytest.raises(PermissionError, match="privileged admin separation requires V4 approval policy"):
        build_runtime_application(replace(cfg, release_mobile_approval_mode="admin_approver_separated"))


def test_legacy_owner_pilot_refuses_silent_v2_risk_policy_upgrade(tmp_path):
    import pytest
    from implementation.runtime_service.tests.test_mobile_release_approval import (
        reviewed_policy_file,
    )
    cfg = replace(
        _settings(tmp_path),
        release_mobile_approval_mode="owner_only_pilot",
        release_mobile_approval_policy=reviewed_policy_file(tmp_path),
        release_mobile_approval_db=tmp_path / "owner-pilot.sqlite3",
        release_mobile_state_root=tmp_path / "release-state",
    )
    cfg.validate()
    with pytest.raises(PermissionError, match="mode and reviewed policy version"):
        build_runtime_application(cfg)



def test_auxiliary_process_sends_queued_ticket_owner_notifications_even_when_admission_disabled(
    tmp_path, monkeypatch,
):
    """Regression for production: auxiliary settings disable ticket admission."""
    from datetime import datetime, timezone

    from jason_runtime.autonomy_teams_notification_maintenance import (
        TicketOwnerNotificationMaintenance,
    )
    from jason_runtime.maintenance_process import (
        auxiliary_maintenance_runtime_settings,
        http_runtime_settings,
        ticket_worker_runtime_settings,
    )

    monkeypatch.setenv("JASON_AUTONOMY_COMPLETION_TEAMS_PROFILE", "person-al-v1")
    settings = replace(
        _settings(tmp_path),
        autonomy_worker_enabled=True,
        autonomy_worker_db=tmp_path / "operational.sqlite3",
        autonomy_promotion_db=tmp_path / "promotion.sqlite3",
        autonomy_targeted_wake_db=tmp_path / "targeted-wake.sqlite3",
    )
    auxiliary_settings = auxiliary_maintenance_runtime_settings(settings)
    assert auxiliary_settings.autonomy_worker_enabled is False

    app = build_runtime_application(
        auxiliary_settings, maintenance_profile="auxiliary",
    )
    senders = [
        m for m in app.maintenance.services
        if isinstance(m, TicketOwnerNotificationMaintenance)
    ]
    assert len(senders) == 1

    # The real auxiliary composition must drain the shared SQLite outbox.
    class ReceiptOnlyNotifier:
        def __init__(self):
            self.calls = []
        def send(self, event, **payload):
            self.calls.append((event, payload))
            return {"message_id": "provider-receipt-aux-test", "message_id_synthetic": False}

    notifier = ReceiptOnlyNotifier()
    sender = senders[0]
    sender.notifier = notifier
    sender.store.queue_teams_notification(
        ticket_id=143299,
        playbook_id="vulscan_missing_patch",
        note_title="Teams - Ticket Activity - completion",
        fingerprint="f" * 64,
        event_type="work_completed",
        arguments={
            "work_id": "T20261028.0042",
            "work_title": "VulScan verified completion",
            "summary": "Verified Autotask completion",
        },
        now=datetime.now(timezone.utc),
    )
    sender.tick()
    assert len(notifier.calls) == 1
    assert notifier.calls[0][0] == "work_completed"
    delivered = sender.store._connection.execute(
        "SELECT state,message_id,attempts FROM autonomy_teams_notification_outbox",
    ).fetchone()
    assert tuple(delivered) == ("delivered", "provider-receipt-aux-test", 1)
    sender._next_due = 0
    sender.tick()
    assert len(notifier.calls) == 1
    sender.store.close()

    # Neither the ticket-admission worker nor HTTP-only profile may have
    # a second Teams outbox sender.
    ticket = build_runtime_application(
        ticket_worker_runtime_settings(settings), maintenance_profile="ticket_worker",
    )
    assert not any(
        isinstance(m, TicketOwnerNotificationMaintenance)
        for m in ticket.maintenance.services
    )
    http = build_runtime_application(http_runtime_settings(settings))
    assert not any(
        isinstance(m, TicketOwnerNotificationMaintenance)
        for m in http.maintenance.services
    )


def _group_admin_pilot_clock(monkeypatch, *, expired=False):
    """Exercise fixed pilot policy before/after its real expiry, independent of wall clock."""
    from datetime import datetime, timezone, timedelta
    from jason_runtime import microsoft_group_admin_activation as pilot
    at = pilot.GRANT_EXPIRES + timedelta(seconds=1) if expired else pilot.GRANT_EXPIRES - timedelta(days=1)
    class PilotDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz or timezone.utc)
    monkeypatch.setattr(pilot, "datetime", PilotDateTime)
    return at


def test_group_admin_composition_disabled_without_exact_source_profile(tmp_path, monkeypatch):
    monkeypatch.delenv("JASON_M365_GROUP_ADMIN_PROFILE", raising=False)
    app = build_runtime_application(_settings(tmp_path))
    for name in ("identity.group.create", "identity.group.member.add"):
        assert app.capabilities.get(capability_name=name, version="1.0").lifecycle_status.value == "building"
        assert name not in app.governed_orchestrator._invoker.registered_capabilities()


def test_group_admin_composition_exact_activation_only_two_scoped_invokers(tmp_path, monkeypatch):
    from jason_runtime.microsoft_group_admin_activation import PROFILE
    _group_admin_pilot_clock(monkeypatch)
    monkeypatch.setenv("JASON_M365_GROUP_ADMIN_PROFILE", PROFILE)
    app = build_runtime_application(_settings(tmp_path))
    for name in ("identity.group.create", "identity.group.member.add"):
        capability=app.capabilities.get_current(capability_name=name)
        assert capability.lifecycle_status.value == "active"
        assert capability.metadata["conversation_authenticated_imperative_is_approval"] == "false"
        assert capability.metadata["mcp_action_enabled"] == "true"
        assert name in app.governed_orchestrator._invoker.registered_capabilities()
    assert app.capabilities.get(
        capability_name="service.ticket.create", version="1.0"
    ).capability_name == "service.ticket.create"
    # Building the dormant executor cannot contact OpenBao/Graph, create
    # tenant groups or modify ticket processing.


def test_group_admin_only_owner_exact_aot_approval_grants(tmp_path, monkeypatch):
    """Real JKD-001 store: active pilot needs a new distinct exact action approval."""
    from kernel.identity_authority import (
        AuthorityOutcome, AuthorityRequest, IdentityRecord, PermissionMode,
        ApprovalRecord,
    )
    from jason_runtime.microsoft_group_admin_activation import (
        PROFILE, GRANT_PREFIX, GRANT_EXPIRES,
    )
    from orchestrator.microsoft_group_admin_catalog import (
        AOT_PILOT_CLIENT_ID, AOT_PILOT_OWNER_PRINCIPAL_ID,
    )
    from datetime import datetime, timezone, timedelta

    now = _group_admin_pilot_clock(monkeypatch)
    monkeypatch.setenv("JASON_M365_GROUP_ADMIN_PROFILE", PROFILE)
    app=build_runtime_application(_settings(tmp_path))
    app.identity_authority.clock = lambda: now
    own=AOT_PILOT_OWNER_PRINCIPAL_ID
    other="person-entra-11111111111141118111111111111111"
    for principal in (own,other):
        app.identity_authority.identities.put(
            IdentityRecord(identity_id=principal,identity_type="human",
                           organization_id="aot",status="active"))
    assert GRANT_EXPIRES > now
    for index,capability in enumerate(("identity.group.create","identity.group.member.add")):
        grant_id=GRANT_PREFIX+capability.replace(".","-")
        grant=app.identity_authority.grants.get(grant_id)
        assert grant is not None
        assert grant.subject_id == own
        assert grant.capability == capability
        assert grant.client_id == AOT_PILOT_CLIENT_ID
        assert grant.approval_required is True
        assert grant.effective_until==GRANT_EXPIRES
        common=dict(
            request_id="req-grp-"+str(index),correlation_id="corr-grp-"+str(index),
            principal_id=own,organization_id="aot",client_id=AOT_PILOT_CLIENT_ID,
            capability=capability,requested_mode=PermissionMode.EXECUTE,
            authentication_assurance="entra-oauth-bearer")
        initial=app.identity_authority.evaluate(AuthorityRequest(**common))
        assert initial.outcome is AuthorityOutcome.APPROVAL_REQUIRED
        assert grant_id in initial.matched_grants
        assert app.identity_authority.evaluate(AuthorityRequest(
            **{**common,"principal_id":other}
        )).outcome is AuthorityOutcome.DENIED
        assert app.identity_authority.evaluate(AuthorityRequest(
            **{**common,"client_id":"client-another"}
        )).outcome is AuthorityOutcome.DENIED
        assert app.identity_authority.evaluate(AuthorityRequest(
            **{**common,"client_id":None}
        )).outcome is AuthorityOutcome.DENIED
        # A record for a different action or client cannot satisfy this grant.
        approval_id="approval-test-grp-"+str(index)
        app.identity_authority.approvals.put(ApprovalRecord(
            approval_id=approval_id,request_id=common["request_id"],
            capability=capability,organization_id="aot",
            client_id=AOT_PILOT_CLIENT_ID,requested_by=own,
            status="approved",decided_by=own,
            decided_at=now,expires_at=now+timedelta(minutes=3),
        ))
        approved=app.identity_authority.evaluate(AuthorityRequest(
            **common,approval_id=approval_id))
        assert approved.outcome is AuthorityOutcome.ALLOWED
        assert approved.execution_context.approval_required is True
        assert app.identity_authority.evaluate(AuthorityRequest(
            **{**common,"request_id":"other-request"},approval_id=approval_id
        )).outcome is AuthorityOutcome.DENIED


def test_group_admin_expired_pilot_still_denied(tmp_path, monkeypatch):
    import pytest
    from jason_runtime.microsoft_group_admin_activation import PROFILE
    _group_admin_pilot_clock(monkeypatch, expired=True)
    monkeypatch.setenv("JASON_M365_GROUP_ADMIN_PROFILE", PROFILE)
    with pytest.raises(PermissionError, match="M365_GROUP_PILOT_EXPIRED"):
        build_runtime_application(_settings(tmp_path))


def test_group_admin_default_composition_has_no_owner_group_grants(tmp_path, monkeypatch):
    from jason_runtime.microsoft_group_admin_activation import GRANT_PREFIX
    monkeypatch.delenv("JASON_M365_GROUP_ADMIN_PROFILE", raising=False)
    app=build_runtime_application(_settings(tmp_path))
    assert all(
        app.identity_authority.grants.get(
            GRANT_PREFIX+name.replace(".","-")
        ) is None for name in ("identity.group.create","identity.group.member.add")
    )



def test_paid_ai_routes_are_denied_before_runtime_bootstrap(tmp_path):
    import pytest
    for flags in (
        {"hosted_semantics_enabled": True},
        {"hosted_conversation_enabled": True},
        {"hosted_semantics_enabled": True, "hosted_conversation_enabled": True},
    ):
        settings = replace(_settings(tmp_path), **flags)
        with pytest.raises(ValueError, match="PAID_AI_API_PROHIBITED"):
            build_runtime_application(settings)
        assert not settings.authority_db.exists()


def test_native_registration_absent_by_default_and_available_to_split_callback(tmp_path):
    from datetime import datetime, timezone
    import pytest
    from jason_runtime.native_approval_boundary import NativeApprovalBoundary
    from jason_runtime.maintenance_process import http_runtime_settings
    from kernel.capabilities import CapabilityLifecycle

    settings = _settings(tmp_path)
    name = "synthetic.native.maintain"
    app = build_runtime_application(settings)
    assert name not in app.governed_orchestrator._invoker.registered_capabilities()
    policy = tmp_path / "shared-approval-policy.json"
    policy.write_text(json.dumps({"schema_version":"1.0","organizations":{"aot":{
        "role_members":{"owner":["owner"]},"capability_roles":{name:["owner"]},
        "disabled_principals":[],"max_risk":3,"production_allowed":True,
        "request_retention_allowed":True,"max_ttl_seconds":1800}}}))
    configured = replace(settings,universal_approval_mode="enforced",
        universal_approval_db=tmp_path/"shared-approval.db",universal_approval_policy=policy)
    boundary = NativeApprovalBoundary(object(),lambda:datetime.now(timezone.utc),
                                      contracts=((name,"2.0.0"),))
    with pytest.raises(PermissionError,match="Ticket Core"):
        build_runtime_application(configured,maintenance_profile="ticket_worker",
                                  native_approval_boundary=boundary)
    with pytest.raises(PermissionError,match="canonical enforced"):
        build_runtime_application(settings,native_approval_boundary=boundary)
    http = build_runtime_application(http_runtime_settings(configured),
                                     native_approval_boundary=boundary)
    assert http.capabilities.get_current(capability_name=name).lifecycle_status is CapabilityLifecycle.ACTIVE
    assert name in http.governed_orchestrator._invoker.registered_capabilities()
    assert http.universal_approval_handler.native_boundary is boundary
    assert http.universal_approval_handler.plan_runner.indeterminate_readback is not None
