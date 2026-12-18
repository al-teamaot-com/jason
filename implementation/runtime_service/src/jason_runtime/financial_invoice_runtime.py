"""Optional invoice consumer for the existing auxiliary financial mail worker."""
from __future__ import annotations

from contextlib import ExitStack
from hashlib import sha256
from importlib.util import find_spec
from pathlib import Path

from autonomous_remediation.autonomous_principal import AutonomousRequestFactory
from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore
from connectors.core.contracts import ConnectorContext
from kernel.capabilities import (
    CapabilityApproval, CapabilityDefinition, CapabilityEvidence, CapabilityLifecycle,
    CapabilityRisk, CapabilityStewardship, IdempotencyBehavior,
)
from kernel.execution_providers import (
    ExecutionProvider, ProviderApproval, ProviderFeatures, ProviderHealth,
    ProviderLifecycle, ProviderLimits, ProviderStewardship, ProviderType,
)
from .autonomy_worker_runtime import GovernedAutonomyActionPort, PlaybookScope
from .financial_document_discovery import finance_service_scope
from .financial_invoice_filing import InvoiceFiling
from .financial_statement_process import CONFIG, load_config
from .microsoft_sharepoint_write import build_microsoft_sharepoint_runtime


def _register(filing, capabilities, providers, invokers, now):
    purpose = "Retain one verified business invoice from the approved financial mailbox."
    retirement = ("The approved Accounting invoice archive is retired.",)
    classifications = frozenset({"internal"})
    modes = frozenset({"deterministic"})
    capability = CapabilityDefinition(
        capability_name=filing.capability, version="1.0", display_name="File a verified invoice",
        lifecycle_status=CapabilityLifecycle.ACTIVE, business_purpose=purpose,
        owner_service="Jason Governed Actions", architectural_capability_ids=frozenset({"JAC-005", "JAC-006"}),
        risk_level=CapabilityRisk.HIGH, data_classifications=classifications,
        permitted_execution_modes=modes, invoking_roles=frozenset({"orchestrator"}),
        input_schema_reference="schema://jason/documentation-invoice-file/1.0",
        output_schema_reference="schema://jason/documentation-invoice-file-result/1.0",
        approval=CapabilityApproval(required=True, approver_classes=("owner",)),
        evidence=CapabilityEvidence(
            required=True, requirements=("Complete window", "Verified invoice and vendor", "Exact target"),
            verification_requirements=("SharePoint parent and content hash match the source",)),
        dependencies=frozenset({"identity.authorization.resolve", "governance.action.evaluate"}),
        idempotency_behavior=IdempotencyBehavior.CONDITIONALLY_IDEMPOTENT,
        idempotency_key_required=True, timeout_seconds=120, maximum_attempts=1,
        failure_behavior="Stop on uncertainty and never overwrite an existing file.",
        tenant_isolation_required=True, client_isolation_required=True,
        stewardship=CapabilityStewardship(
            steward="technology-steward", business_justification=purpose,
            review_interval_days=30, retirement_criteria=retirement, last_reviewed_at=now,
            operational_owner="AOT Accounting", approval_owner="AOT Owner"),
        created_at=now, metadata={"read_only": "false", "write_capability": "true",
                                  "mcp_action_enabled": "false", "autonomous_only": "true"})
    provider = ExecutionProvider(
        provider_id=filing.provider_name, display_name="AOT Accounting SharePoint writer",
        provider_type=ProviderType.EXTERNAL_CONNECTOR, lifecycle_status=ProviderLifecycle.AVAILABLE,
        approval_status=ProviderApproval.APPROVED, health_status=ProviderHealth.HEALTHY,
        execution_modes=modes, capabilities=filing.capabilities, supported_classifications=classifications,
        regions=frozenset(), limits=ProviderLimits(maximum_concurrent_executions=1,
            maximum_requests_per_minute=10, maximum_execution_seconds=120),
        features=ProviderFeatures(structured_output=True), pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward", business_justification=purpose,
            review_interval_days=30, retirement_criteria=retirement, last_reviewed_at=now,
            vendor_change_sources=("Microsoft Graph driveItem",),
            operational_owner="AOT Accounting", approval_owner="AOT Owner"), created_at=now)
    invoker = filing.invoker()
    capabilities.register(capability)
    providers.register(provider)
    invokers.register(filing.capability, invoker)


def bind_invoice_filing(*, policy, policy_path, state, reads, mail, promotion_db,
                        providers, invokers, audit, transport, openbao_url, now,
                        vendor_review=None, document_duplicate_checker=None,
                        attachment_verifier=None):
    """No grant creation, provider writes, credential retrieval or independent scheduler."""
    cfg = policy.get("invoice_filing", {})
    if policy["enabled"] is not True or cfg.get("enabled") is not True:
        return None
    service = policy["service_identity"]
    factory = reads.request_factory
    if (mail is None or not mail.service_scopes or cfg.get("schema_version") != 1
            or factory.principal.principal_id != service["subject_id"]
            or factory.principal.organization_id != "aot" or reads.client_id != service["client_id"]
            or mail.service_scopes().get(service["subject_id"]) != finance_service_scope(policy)):
        raise PermissionError("exact financial mail service required")
    digest = sha256(state._canonical_event_bytes(policy)).hexdigest()
    scope = PlaybookScope("financial_invoice_filing", "1.0", "invoice-filing:" + digest,
                          (InvoiceFiling.capability,))
    if find_spec("pypdf") is None:
        raise RuntimeError("financial PDF reader unavailable")
    with ExitStack() as cleanup:
        promotions = SQLitePlaybookAutonomyApprovalStore(promotion_db, read_only=True)
        cleanup.callback(promotions.close)
        approval = promotions.find_scope_approved(
            playbook_id=scope.playbook_id, playbook_version=scope.playbook_version,
            policy_id=scope.policy_id, required_capabilities=scope.required_action_capabilities)
        if not approval or approval.allowed_capabilities != scope.required_action_capabilities:
            raise PermissionError("exact approved invoice policy required")

        # Use the dedicated finance writer's existing trusted mount. Its bank
        # folder, schedule and enable switch never control invoice operations.
        writer = load_config(CONFIG)
        tenant = service["microsoft_tenant_id"]
        role, secret = Path(writer["role_id_path"]), Path(writer["secret_id_path"])
        if (sha256(state._canonical_event_bytes(writer)).hexdigest() != cfg["writer_config_sha256"]
                or writer["drive_id"] != cfg["drive_id"] or writer["tenant_id"] != tenant
                or writer["openbao_url"] != openbao_url or not role.is_file() or not secret.is_file()
                or policy["canonical_invoice"].get("provider_readback_ref")
                != f"sharepoint:drive:{cfg['drive_id']}:folder:{cfg['root_id']}"):
            raise PermissionError("dedicated accounting writer does not match approved destination")
        runtime = build_microsoft_sharepoint_runtime(
            boundary_db=Path(writer["boundary_snapshot"]), read_only_boundary=True,
            openbao_url=openbao_url, role_id_path=role, secret_id_path=secret, transport=transport)
        cleanup.callback(runtime.store.close)
        boundary = runtime.files.tokens.boundaries.find_active_for_external_tenant(
            provider="microsoft_sharepoint", external_tenant_id=tenant)
        if (boundary is None or boundary.profile != "sharepoint-write"
                or boundary.status.value != "validated" or boundary.client_id != reads.client_id
                or not boundary.service_principal_id or not boundary.application_id
                or boundary.application_id != cfg["writer_application_id"]
                or not cfg["site_id"] or boundary.external_scope_ids != (cfg["site_id"],)):
            raise PermissionError("dedicated SharePoint writer binding required")
        # Keep the observe factory and read-only SharePoint provider unchanged.
        actions = GovernedAutonomyActionPort(
            request_factory=AutonomousRequestFactory(
                principal=factory.principal, authority=factory.authority,
                capabilities=factory.capabilities, approvals=factory.approvals,
                execution_ledger=factory.execution_ledger, promotion_store=promotions),
            orchestrator=reads.orchestrator, promotion_store=promotions, client_id=reads.client_id)
        context = ConnectorContext(
            correlation_id=scope.policy_id, principal_id=service["subject_id"], organization_id="aot",
            client_id=reads.client_id, capability="microsoft_graph.mail.attachment.hash.read",
            mode="observe", requester_kind="service")
        filing = InvoiceFiling(mail=mail, mail_context=context, files=runtime.files,
            policy_sha256=digest, actions=actions, scope=scope, audit=audit,
            policy_path=policy_path, state=state, vendor_review=vendor_review,
            document_duplicate_checker=document_duplicate_checker,
            attachment_verifier=attachment_verifier)
        _register(filing, factory.capabilities, providers, invokers, now)
        cleanup.pop_all()
        return filing
