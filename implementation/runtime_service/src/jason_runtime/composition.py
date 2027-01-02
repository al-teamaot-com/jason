from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Mapping

from usage_ledger.ledger import SQLiteUsageLedger

from decision_memory.resolution_service import ResolutionMemoryService
from decision_memory.resolution_sqlite import SQLiteResolutionMemoryStore
from reflection import ReflectionService, SQLiteReflectionStore

from connectors.core.contracts import ConnectorContext
from connectors.src.jason_connectors.approval_requests import (
    ApprovalRequestService,
    SQLiteApprovalRequestRepository,
)
from connectors.core.http_transport import UrlLibJsonHttpTransport
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from connectors.datto_edr.connector import DattoEdrConnector
from connectors.datto_rmm.connector import DattoRmmConnector
from connectors.datto_rmm.capability_manifest import build_datto_rmm_manifest
from connectors.microsoft_graph.sharepoint_manifest import build_sharepoint_read_manifest
from connectors.dnsfilter.connector import DnsFilterConnector
from connectors.dnsfilter.mcp_connector import DnsFilterMcpConnector
from connectors.darkwebid.connector import DarkWebIdConnector
from connectors.dnsfilter.mcp_oauth import DnsFilterMcpOAuthStore
from jason_runtime.microsoft_group_admin_activation import (
    register_group_admin_from_env, ensure_group_admin_owner_authority,
)
from jason_runtime.microsoft_group_admin import (
    build_microsoft_group_admin_openbao_invoker,
    register_microsoft_group_admin_invoker,
)
from jason_runtime.dnsfilter_mcp_mutation import (
    build_dnsfilter_mcp_mutation_invoker,
    register_dnsfilter_mcp_mutation_invokers,
    register_dnsfilter_mcp_mutation_runtime_foundation,
)
from jason_runtime.it_glue_record_management import (
    current_msa_write_gate_from_environment,
    build_it_glue_write_invoker,
    register_it_glue_write_foundation,
    register_it_glue_write_invoker,
)
from connectors.kyocera_kfs.connector import KyoceraKfsConnector
from connectors.backup_net.connector import (
    BACKUP_NET_FULL_ACCESS_SECRET,
    BACKUP_NET_READONLY_SECRET,
    BackupNetConnector,
)
from jason_cap_007.kernel_registration import register_email_send
from jason_cap_007.service import CAPABILITY_NAME as EMAIL_CAPABILITY_NAME
from jason_cap_007.service import EmailSendPolicy, GovernedEmailSendInvoker
from jason_cap_007.ses import AwsSesConfig, AwsSesTransport
from jason_openclaw.conversation_ingress import GovernedOpenClawTeamsConversationIngress
from jason_openclaw.key_registry import FileBackedTrustedKeyRegistry
from jason_openclaw.runtime import SQLiteReplayStore
from jason_openclaw.security_audit import SQLiteIngressSecurityAudit
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_policy import CostEstimator, ExecutionPolicyEngine, InMemoryPricingRegistry
from kernel.execution_providers import (
    ExecutionProviderRegistryService,
    InMemoryExecutionProviderRegistry,
)
from kernel.client_boundaries import (
    SQLiteClientBoundaryRepository,
    SQLiteClientBoundaryStore,
)
from kernel.identity_authority import (
    ExecutionContextValidator,
    IdentityAuthorityService,
    SQLiteApprovalRepository,
    SQLiteAuthorityGrantRepository,
    SQLiteIdentityAuthorityStore,
    SQLiteIdentityRepository,
)
from kernel.resolution import GovernedCapabilityResolutionEngine
from orchestrator.authority import JKD001OrchestrationContextEnforcer
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker
from orchestrator.conversation_action_intent import (
    ChainedConversationIntentResolver,
    GovernedActionConversationIntentResolver,
)
from orchestrator.canonical_fact_vocabulary import DEFAULT_CANONICAL_FACT_VOCABULARY
from orchestrator.conversation_resource_intent import (
    GovernedResourceConversationIntentResolver,
    ReasonedResourceInquiryInterpreter,
)
from orchestrator.governed_semantic_coverage import GovernedSemanticCoverageIntentResolver
from orchestrator.grounded_semantic_resource_interpreter import (
    GroundedSemanticResourceInquiryInterpreter,
)
from orchestrator.conversation_response import GovernedTeamsConversationResponseRenderer
from orchestrator.event_store import SQLiteOrchestrationEventStore
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.ollama_action_reasoning import OllamaActionIntentReasoner
from orchestrator.openai_semantic_intent_translation import (
    OpenAISemanticIntentTranslator,
)
from orchestrator.openai_reasoning import OpenAIStructuredJsonClient
from orchestrator.model_runtime_adapter import (
    ModelRuntimeAdapter,
    openai_structured_output_compatible_schema,
    openai_structured_output_restore_optional_values,
    ollama_extended_generation_schema,
    validate_extended_local_result,
)
from orchestrator.ollama_semantic_intent_planning import OllamaSemanticIntentPlanningReasoner
from orchestrator.planning_context_reader import GovernedPlanningContextReaderAdapter
from orchestrator.planning_context_views import GovernedPlanningContextCatalog
from orchestrator.semantic_intent_planning_loop import (
    BoundedSemanticIntentPlanningLoop,
    IntentPlanningBudget,
)
from orchestrator.ollama_reasoning import (
    OllamaResourceEvidenceReasoner,
    OllamaResourceInquiryReasoner,
    OllamaStructuredJsonClient,
)
from orchestrator.integration_broker import IntegrationBroker
from orchestrator.resource_capability_catalog import (
    DATTO_EDR_PROVIDER,
    DATTO_RMM_PROVIDER,
    ENDPOINT_SECURITY_DETECTION_READ,
    ENDPOINT_SECURITY_DETECTION_SEARCH,
    ENDPOINT_SECURITY_POLICY_READ,
    ENDPOINT_SECURITY_QUARANTINE_SEARCH,
    ENDPOINT_SECURITY_SCAN_HISTORY_SEARCH,
    ENDPOINT_SECURITY_STATUS_READ,
    ENDPOINT_ALERT_SEARCH,
    ENDPOINT_ALERT_HISTORY_SEARCH,
    ENDPOINT_AUDIT_READ,
    ENDPOINT_DEVICE_READ,
    ENDPOINT_DEVICE_SEARCH,
    ENDPOINT_SOFTWARE_SEARCH,
    ENDPOINT_PATCH_SEARCH,
    MANAGEMENT_ALERT_SEARCH,
    MANAGEMENT_SITE_SEARCH,
    register_endpoint_resource_foundation,
)
from orchestrator.resource_evidence import (
    GovernedResourceEvidenceInterpreter,
    GovernedTeamsResourceResponseRenderer,
)
from orchestrator.backup_capability_catalog import (
    BACKUP_BACKUPIQ_ALERT_SEARCH,
    BACKUP_ENDPOINT_ASSET_READ,
    BACKUP_ENDPOINT_ASSET_SEARCH,
    BACKUP_ENDPOINT_BACKUP_SEARCH,
    BACKUP_NET_PROVIDER,
    register_backup_resource_foundation,
)
from orchestrator.darkwebid_capability_catalog import (
    CREDENTIAL_EXPOSURE_ORGANIZATION_READ,
    CREDENTIAL_EXPOSURE_ORGANIZATION_SEARCH,
    DARKWEBID_PROVIDER,
    register_darkwebid_resource_foundation,
)
from orchestrator.dns_protection_capability_catalog import (
    DNSFILTER_MCP_PROVIDER,
    DNSFILTER_PROVIDER,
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
    register_dns_protection_foundation,
)
from orchestrator.print_capability_catalog import (
    KYOCERA_KFS_PROVIDER,
    PRINT_ALERT_SEARCH,
    PRINT_DEVICE_READ,
    PRINT_DEVICE_SEARCH,
    PRINT_METER_READ,
    PRINT_METER_HISTORY_SEARCH,
    PRINT_METER_USAGE_READ,
    PRINT_METER_USAGE_SEARCH,
    PRINT_FLEET_USAGE_RANK,
    PRINT_SUPPLIES_READ,
    register_print_resource_foundation,
)
from orchestrator.resource_inquiry import GovernedResourceInquiryPlanner
from orchestrator.semantic_fact_resolver import DEFAULT_SEMANTIC_FACT_RESOLVER
from orchestrator.semantic_fact_reasoning import OllamaSemanticFactReasoner
from orchestrator.semantic_mapping_registry import JsonSemanticMappingRegistryLoader
from orchestrator.provider_read_authority import GovernedProviderReadAuthorityMatcher
from .aot_operational_read_authority import (
    configured_aot_technician_diagnostic_read,
    ensure_aot_technician_read_authority,
)
from .aot_routine_write_authority import (
    configured_aot_routine_autotask_write,
    ensure_aot_routine_autotask_write_authority,
)
from .aot_staff_internal_note_authority import (
    configured_aot_staff_internal_note_write,
    ensure_aot_staff_internal_note_authority,
)
from orchestrator.resource_reasoner import MetadataResourceCapabilityReasoner
from orchestrator.service import CentralOrchestrator
from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger
from orchestrator.system_registry_resource import (
    GovernedSystemRegistryCapabilityInvoker,
    SYSTEM_REGISTRY_READ,
    SYSTEM_REGISTRY_SEARCH,
    SYSTEM_REGISTRY_TRACE,
    load_production_system_registry,
    register_system_registry_resource_foundation,
)
from orchestrator.teams_conversation_continuation import (
    SQLiteTeamsConversationContinuationStore,
)
from orchestrator.teams_conversation_flow import TeamsConversationFlow
from orchestrator.teams_identity_binding import JasonTeamsIdentityBinder
from orchestrator.teams_identity_binding_sqlite import (
    AuthorityIdentityRecordReader,
    AutoEnrollingMicrosoftIdentityBindingStore,
    DirectoryEnrichedMicrosoftIdentityBindingResolver,
    SQLiteMicrosoftIdentityBindingStore,
)
from orchestrator.teams_request_factory import GovernedTeamsOrchestrationRequestFactory

from .autonomous_completion_notification import (
    build_deployment_notification_maintenance,
    build_release_manager_owner_notification_maintenance,
    build_self_heal_escalation_notification_maintenance,
    build_work_lifecycle_notification_maintenance,
    build_invoker as build_autonomous_completion_invoker,
    build_notifier as build_autonomous_completion_notifier,
    ensure_authority as ensure_autonomous_completion_authority,
    register_foundation as register_autonomous_completion_foundation,
    register_invoker as register_autonomous_completion_invoker,
)
from .autonomous_repair_deployment import (
    DEPLOYMENT_REPAIR_APPLY,
    DEPLOYMENT_REPAIR_STATUS,
    build_autonomous_repair_deployment_invoker,
    ensure_autonomous_repair_authority,
    register_autonomous_repair_deployment_foundation,
    register_autonomous_repair_deployment_invokers,
)
from .autonomous_repair_maintenance import (
    build_autonomous_repair_deployment_maintenance,
)
from .support_repair_reasoning import (
    LOCAL_ENGINEERING_MAX_PROMPT_BYTES, build_support_repair_reasoning_maintenance,
)
from .configured_reasoning import compose_engineering_reasoner
from .autotask_ticket_create import (
    build_autotask_ticket_create_invoker,
    register_autotask_ticket_create_invoker,
    register_autotask_ticket_create_runtime_foundation,
)
from .autotask_internal_note import (
    SERVICE_TICKET_NOTE_CREATE,
    build_autotask_internal_note_invoker,
    register_autotask_internal_note_invoker,
    register_autotask_internal_note_runtime_foundation,
)
from .autotask_managed_note_update import (
    build_autotask_managed_note_update_invoker,
    register_autotask_managed_note_update_invoker,
    register_autotask_managed_note_update_runtime_foundation,
)
from .autotask_client_notification import (
    build_autotask_client_notification_invoker,
    register_autotask_client_notification_invoker,
    register_autotask_client_notification_runtime_foundation,
)
from .autotask_ticket_update import (
    build_autotask_ticket_update_invoker,
    register_autotask_ticket_update_invoker,
    register_autotask_ticket_update_runtime_foundation,
)
from .autotask_procurement import (
    AUTOTASK_PROCUREMENT_PROFILE,
    AUTOTASK_PROCUREMENT_PROFILE_ENV,
    owner_generic_enabled,
    AutotaskOwnerGroupSubjectResolver,
    ensure_owner_group_autotask_authority,
    build_autotask_procurement_invoker,
    register_autotask_procurement_invoker,
    register_autotask_procurement_runtime_foundation,
)
from .autotask_company_classification_update import (
    register_foundation as register_company_classification_foundation,
    build_invoker as build_company_classification_invoker,
    register_invoker as register_company_classification_invoker,
)
from .autotask_company_outbound_opt_in_update import (
    register_autotask_company_outbound_opt_in_foundation,
    build_autotask_company_outbound_opt_in_invoker,
    register_autotask_company_outbound_opt_in_invoker,
)
from .autotask_company_udf_admin import (
    register_autotask_company_udf_admin_foundation,
    build_autotask_company_udf_admin_invoker,
    register_autotask_company_udf_admin_invoker,
)
from .autotask_ticket_attachment import (
    build_autotask_ticket_attachment_invoker,
    register_autotask_ticket_attachment_invoker,
    register_autotask_ticket_attachment_runtime_foundation,
)
from .cap007 import Cap007EventAudit, Cap007OpenBaoSecretBroker
from .conversation_experience_cutover import (
    ConversationExperienceCutoverSettings,
    select_conversation_experience_flow,
)
from .dynamic_conversation_cutover import (
    DynamicConversationCutoverSettings,
    select_teams_conversation_flow,
)
from .datto_component_execution import (
    build_datto_component_execution_invoker,
    register_datto_component_execution_invoker,
    register_datto_component_execution_runtime_foundation,
)
from .datto_powershell_read import (
    build_datto_powershell_read_invoker,
    register_datto_powershell_read_invoker,
    register_datto_powershell_read_runtime_foundation,
)
from .teams_message_send import (
    CAPABILITY as TEAMS_MESSAGE_SEND,
    build_invoker as build_teams_message_send_invoker,
    configured_teams_message_send,
    ensure_authority as ensure_teams_message_send_authority,
    register_foundation as register_teams_message_send_foundation,
)
from .pm_v2_runtime import (
    PM_V2_CONTROL,
    PM_V2_STATUS,
    build_pm_v2_runtime_invoker,
    register_pm_v2_runtime_foundation,
)
from .procurement_web_read import (
    CAPABILITY as PROCUREMENT_WEB_PRODUCT_READ,
    PROFILE as PROCUREMENT_WEB_READ_PROFILE,
    PROFILE_ENV as PROCUREMENT_WEB_READ_PROFILE_ENV,
    build_invoker as build_procurement_web_read_invoker,
    register_foundation as register_procurement_web_read_foundation,
)
from .datto_alert_resolution import (
    build_datto_alert_resolution_invoker,
    register_datto_alert_resolution_invoker,
    register_datto_alert_resolution_runtime_foundation,
)
from .datto_edr_scan_execution import (
    build_datto_edr_scan_invoker,
    register_datto_edr_scan_invoker,
    register_datto_edr_scan_runtime_foundation,
)
from .datto_site_variable_management import (
    build_site_variable_invoker,
    register_site_variable_invokers,
    register_site_variable_runtime_foundation,
)
from .http import RuntimeHttpApplication
from .kfs_meter_history import (
    GovernedKfsMeterHistoryInvoker,
    KfsMeterHistoryStore,
    ensure_meter_history_read_authority,
)
from .procurement_billing_audit_maintenance import (
    GovernedBillingAuditReadPort,
    HardwareBillingAuditMaintenance,
    TeamsGatewayBillingAuditSender,
    ensure_billing_audit_read_authority,
)
from .procurement_supervisor_policy import SupervisorSpendingPolicy
from .procurement_approval_maintenance import ProcurementApprovalMaintenance
from .teams_workflow_configuration import select_teams_workflow_source
from .parts_inventory_lifecycle import SQLitePartsLifecycleLedger
from .procurement_inventory_billing import (
    HardwareBillingDispositionFlow,
    SQLiteBillingLeakageStore,
)
from .procurement_teams_flow import (
    ApprovalInteractionDispatcher,
    OwnerOnlyProcurementAuthority,
    ConfiguredProcurementApprovalAuthority,
    ProcurementApprovalInteractionFlow,
    ProcurementTeamsFlow,
    ProcurementWorkerExecutor,
    SQLiteProcurementSubmissionStore,
    ensure_procurement_read_authority,
    ensure_procurement_worker_authority,
)
from .autonomy_shadow_composition import build_autonomy_shadow_maintenance
from .autonomy_targeted_wake_runtime import TicketAttentionRelay
from .autonomy_worker_composition import build_autonomy_worker_maintenance
from .autonomy_teams_notification_maintenance import TicketOwnerNotificationMaintenance
from .autonomy_worker_runtime import SQLiteOperationalWorkStore
from .daily_drmm_alert_reconciliation_composition import build_daily_drmm_alert_reconciliation_maintenance
from .windows_time_source_shadow_composition import build_windows_time_source_shadow_maintenance
from .autonomy_targeted_wake_runtime import CompositeAutonomyMaintenance
from .datto_component_approval_registry import approval_owner_identities
from .playbook_autonomy_review import (
    OwnerOnlyPlaybookAutonomyAuthority,
    PlaybookAutonomyApprovalInteractionFlow,
    PlaybookAutonomyReviewMaintenance,
    TeamsGatewayPlaybookApprovalSender,
    load_playbook_owner_approval_policy,
)
from autonomous_remediation.playbook_autonomy_approval import SQLitePlaybookAutonomyApprovalStore
from autonomous_remediation.playbook_autonomy_review import PlaybookAutonomyReviewService
from .microsoft_directory import build_microsoft_directory_runtime
from .provider_reads import (
    build_provider_read_invoker,
    register_provider_read_invokers,
    register_provider_read_runtime_foundation,
)
from .resolution_memory_manifest import build_resolution_memory_manifest
from .resolution_memory_runtime import (
    RESOLUTION_MEMORY_READ,
    RESOLUTION_MEMORY_SUMMARY,
    RESOLUTION_MEMORY_SEARCH,
    GovernedResolutionMemoryCapabilityInvoker,
    register_resolution_memory_runtime_foundation,
)
from .reflection_manifest import build_reflection_manifest
from .reflection_runtime import (
    REFLECTION_CANDIDATE_READ,
    REFLECTION_CANDIDATE_REVIEW,
    REFLECTION_CANDIDATE_SEARCH,
    REFLECTION_CORRECTION_RECORD,
    REFLECTION_SUMMARY,
    GovernedReflectionCapabilityInvoker,
    ReflectionCollectingAuditSink,
    register_reflection_runtime_foundation,
)
from .return_path import OpenClawReturnPathConversationIngress, OpenClawReturnPathTransport
from .constant_contact_reads import (
    build_read_invoker as build_constant_contact_read_invoker,
    register_read_invokers as register_constant_contact_read_invokers,
    register_runtime_foundation as register_constant_contact_runtime_foundation,
)
from .constant_contact_activation import apply_import_from_env as activate_constant_contact_import
from .constant_contact_import_runtime import (
    build_import_invoker as build_constant_contact_import_invoker,
    register_import_invoker as register_constant_contact_import_invoker,
)
from .sharepoint_read_activation import register_sharepoint_runtime_foundation
from .sharepoint_reads import build_sharepoint_read_invoker, register_sharepoint_read_invokers
from .microsoft_sharepoint import require_validated_sharepoint_service_boundary

from .quickbooks_reads import (
    build_quickbooks_read_invoker,
    register_quickbooks_read_invokers,
    register_quickbooks_runtime_foundation,
)


def _effective_registered_json_shadow_policy() -> Path | None:
    """Preserve explicit configuration, otherwise select the existing fixed Root file."""
    from .json_playbook_admin import SELECTION_POLICY_PATH
    key = "JASON_REGISTERED_JSON_SHADOW_POLICY"
    if key in os.environ:
        return Path(os.environ[key]) if os.environ[key] else None
    return SELECTION_POLICY_PATH if os.path.lexists(SELECTION_POLICY_PATH) else None


def _bind_local_action_recovery(runner, action_invokers):
    """One read-only recovery map admits mixed local plans without replacing other ports."""
    if not action_invokers:
        return
    bound = dict(action_invokers)
    previous_selector = runner.readonly_recovery_selector
    previous_receipt = runner.historical_readonly_receipt
    previous_readback = runner.indeterminate_readback

    def selected(steps):
        if steps and all(step.capability_name in bound for step in steps):
            return True
        return bool(previous_selector is not None and previous_selector(steps))

    def historical(request):
        invoker = bound.get(request.capability_name)
        if invoker is not None:
            return invoker.historical_receipt(request)
        return previous_receipt(request) if previous_receipt is not None else None

    def readback(request):
        invoker = bound.get(request.capability_name)
        if invoker is not None:
            return invoker.readback(request)
        if previous_readback is None:
            raise PermissionError("no independent readback for this approved plan")
        return previous_readback(request)

    runner.readonly_recovery_selector = selected
    runner.historical_readonly_receipt = historical
    runner.indeterminate_readback = readback


def _compose_json_playbook_admin(*, settings, handler, authority, capabilities,
                                 providers, execution_ledger, invokers, now):
    from . import json_playbook_admin as admin
    from .json_playbook_admin_readback import build_json_admin_readback
    policy = admin.load_installed_policy()
    workflow = None
    action_invokers = {}
    selection_path = settings.registered_json_shadow_policy

    def selections():
        if selection_path != admin.SELECTION_POLICY_PATH:
            raise PermissionError("this consumer has not loaded the fixed Root JSON selection")
        return admin.installed_selections()

    if policy is not None and policy.enabled:
        if selection_path is not None and selection_path != admin.SELECTION_POLICY_PATH:
            raise PermissionError("JSON administration and worker selection paths conflict")
        if (handler is None or handler.issuer is None
                or settings.universal_approval_mode != "enforced"):
            raise PermissionError("JSON administration requires the existing enforced Teams service")
        from kernel.owner_authorization_policy import read_policy as read_owner_policy
        if not read_owner_policy().enabled:
            raise PermissionError("canonical Owner policy is not enabled")
        from autonomous_remediation.autonomous_principal import AutonomousPrincipal
        from .json_playbook_admin_stores import JsonAdminRegistry, JsonAdminPromotions
        admin.register_actions(capabilities=capabilities, providers=providers, now=now, policy=policy)
        registry = JsonAdminRegistry(settings.registered_json_shadow_registry)
        promotions = JsonAdminPromotions(settings.autonomy_promotion_db)
        invoker = admin.JsonPlaybookAdminInvoker(lambda: handler, authority, registry,
            promotions, execution_ledger, capabilities, policy_loader=admin.load_installed_policy,
            owner_loader=read_owner_policy, selection_loader=selections)
        invokers.register(admin.CAPABILITY, invoker)
        action_invokers[admin.CAPABILITY] = invoker
        workflow = admin.JsonPlaybookAdminWorkflow(handler.issuer, invoker, AutonomousPrincipal())
    readback = build_json_admin_readback(policy=policy, workflow=workflow,
        capabilities=capabilities, handler=handler, selection_path=selection_path,
        selection_loader=selections, registry_path=settings.registered_json_shadow_registry,
        promotion_db=settings.autonomy_promotion_db, policy_loader=admin.load_installed_policy)
    return workflow, readback, action_invokers


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    authority_db: Path
    bindings_db: Path
    continuation_db: Path
    replay_db: Path
    security_audit_db: Path
    orchestration_events_db: Path
    trusted_keys_registry: Path
    openbao_url: str
    openbao_role_id_path: Path
    openbao_secret_id_path: Path
    ollama_url: str
    ollama_model: str
    allowed_machine_identities: frozenset[str]
    governed_execution_db: Path = Path("/var/lib/jason/openclaw/governed-execution.sqlite3")
    datto_edr_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/datto-edr/role_id"
    )
    datto_edr_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/datto-edr/secret_id"
    )
    model_usage_db: Path = Path("/var/lib/jason/openclaw/model-usage.sqlite3")
    resolution_memory_db: Path = Path(
        "/var/lib/jason/openclaw/resolution-memory.sqlite3"
    )
    ticket_work_claims_path: Path = Path("/var/lib/jason/openclaw/ticket-work-claims.json")
    # When omitted by tests/custom composition, colocate reflection with the
    # configured orchestration event store. from_env() still supplies the
    # explicit production path under /var/lib/jason/openclaw.
    reflection_db: Path | None = None
    semantic_planner_enabled: bool = False
    hosted_semantics_enabled: bool = False
    hosted_conversation_enabled: bool = False
    openai_semantic_model: str = "gpt-5-nano"
    openai_conversation_model: str = "gpt-5-nano"
    openai_pricing_model: str = "gpt-5-nano"
    openai_input_cost_per_million_tokens: Decimal = Decimal("0.75")
    openai_cached_input_cost_per_million_tokens: Decimal = Decimal("0.075")
    openai_output_cost_per_million_tokens: Decimal = Decimal("4.50")
    openai_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/openai/role_id"
    )
    openai_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/openai/secret_id"
    )
    microsoft_boundary_db: Path | None = None
    kfs_enabled: bool = False
    kfs_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/kyocera-kfs/role_id"
    )
    kfs_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/kyocera-kfs/secret_id"
    )
    kfs_history_host: str = "jason-kfs-postgres"
    kfs_history_port: int = 5432
    kfs_history_database: str = "kfs_collector"
    kfs_history_user: str = "kfs_reader"
    kfs_history_password_file: Path = Path(
        "/run/jason-secrets/kfs-history/password"
    )
    backup_net_enabled: bool = False
    backup_net_access_profile: str = "read_only"
    backup_net_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/backup-net/role_id"
    )
    backup_net_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/backup-net/secret_id"
    )
    backup_net_full_access_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/backup-net-full-access/role_id"
    )
    backup_net_full_access_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/backup-net-full-access/secret_id"
    )
    dnsfilter_enabled: bool = False
    dnsfilter_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/dnsfilter/role_id"
    )
    dnsfilter_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/dnsfilter/secret_id"
    )
    darkwebid_enabled: bool = False
    darkwebid_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/darkwebid/role_id"
    )
    darkwebid_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/darkwebid/secret_id"
    )
    dnsfilter_mcp_enabled: bool = False
    dnsfilter_mcp_oauth_db: Path = Path(
        "/var/lib/jason/openclaw/dnsfilter-mcp/oauth.sqlite3"
    )
    constant_contact_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/constant-contact/role_id"
    )
    constant_contact_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/constant-contact/secret_id"
    )
    constant_contact_oauth_db: Path = Path(
        "/var/lib/jason/openclaw/constant-contact/oauth.sqlite3"
    )
    constant_contact_import_work_db: Path = Path(
        "/var/lib/jason/openclaw/constant-contact/import-work.sqlite3"
    )
    constant_contact_import_claims_db: Path = Path(
        "/var/lib/jason/openclaw/constant-contact/import-claims.sqlite3"
    )
    constant_contact_account_binding_path: Path = Path(
        "/run/jason-secrets/constant-contact/approved-account.json"
    )
    quickbooks_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/quickbooks/role_id"
    )
    quickbooks_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/quickbooks/secret_id"
    )
    quickbooks_oauth_db: Path = Path(
        "/var/lib/jason/openclaw/quickbooks/oauth.sqlite3"
    )
    microsoft_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/microsoft-graph/role_id"
    )
    microsoft_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/microsoft-graph/secret_id"
    )
    autotask_write_openbao_role_id_path: Path = Path(
        "/run/jason-secrets/openbao/autotask-write/role_id"
    )
    autotask_write_openbao_secret_id_path: Path = Path(
        "/run/jason-secrets/openbao/autotask-write/secret_id"
    )
    ses_openbao_role_id_path: Path = Path("/run/jason-secrets/openbao/aws-ses/role_id")
    ses_openbao_secret_id_path: Path = Path("/run/jason-secrets/openbao/aws-ses/secret_id")
    ses_region: str = "us-east-1"
    ses_default_sender: str = "jason@teamaot.com"
    dynamic_conversation_enabled: bool = False
    conversation_experience_enabled: bool = False
    dynamic_conversation_context_db: Path = Path(
        "/var/lib/jason/openclaw/dynamic-conversation-context.sqlite3"
    )
    dynamic_conversation_context_ttl_seconds: int = 3600
    autonomy_shadow_enabled: bool = False
    autonomy_shadow_db: Path = Path(
        "/var/lib/jason/openclaw/autonomy-shadow.sqlite3"
    )
    autonomy_promotion_db: Path = Path(
        "/var/lib/jason/openclaw/playbook-autonomy.sqlite3"
    )
    autonomy_targeted_wake_db: Path = Path(
        "/var/lib/jason/openclaw/autonomy-targeted-wakes.sqlite3"
    )
    autonomy_playbook_registry: Path = Path(
        "/app/implementation/autonomous_remediation/playbook_registry.json"
    )
    autonomy_owned_autotask_resource_ids: tuple[int, ...] = ()
    autonomy_max_active_work_items: int = 2
    autonomy_shadow_interval_seconds: int = 1800
    autonomy_shadow_failure_retry_seconds: int = 300
    autonomy_targeted_wake_retry_seconds: int = 300
    autonomy_worker_enabled: bool = False
    # Source-only migration seam. Historical installations default to the
    # embedded owner until a separately governed external worker is ready.
    ticket_worker_hosting: str = "embedded"
    autonomy_worker_db: Path = Path(
        "/var/lib/jason/openclaw/autonomy-operational-work.sqlite3"
    )
    autonomy_worker_interval_seconds: int = 60
    drmm_recent_alert_reconciliation_enabled: bool = False
    drmm_recent_alert_reconciliation_db: Path = Path(
        "/var/lib/jason/openclaw/drmm-recent-alert-reconciliation.sqlite3"
    )
    drmm_recent_alert_reconciliation_lookback_hours: int = 24
    drmm_recent_alert_reconciliation_cadence_hours: int = 24
    windows_time_source_shadow_enabled: bool = False
    windows_time_source_shadow_db: Path = Path(
        "/var/lib/jason/openclaw/windows-time-source-shadow.sqlite3"
    )
    windows_time_source_shadow_cadence_minutes: int = 15
    # Root-governed, optional registry selection. Default preserves the
    # current worker and does not mount or activate another scheduler.
    registered_json_shadow_policy: Path | None = None
    registered_json_shadow_registry: Path = Path("/var/lib/jason/openclaw/json-playbooks.sqlite3")
    registered_json_shadow_state_db: Path = Path("/var/lib/jason/openclaw/registered-json-shadow.sqlite3")
    autonomy_review_enabled: bool = False
    # The HTTP process must accept authenticated approval responses even
    # when scheduled review generation runs only in the maintenance child.
    playbook_approval_ingress_enabled: bool = False
    # Local 0600 owner-reviewed AOT pilot policy. Absent means the existing
    # independently configured owner allowlist stays in force.
    playbook_owner_approval_policy: Path = Path(
        "/var/lib/jason/authority/playbook-owner-approval-policy.json"
    )
    autonomy_review_db: Path = Path(
        "/var/lib/jason/openclaw/playbook-autonomy-review.sqlite3"
    )
    autonomy_review_interval_seconds: int = 300
    autonomy_review_audit_path: Path = Path(
        "/var/lib/jason/openclaw/autonomy-promotion-admin.jsonl"
    )
    support_repair_autonomy_enabled: bool = False
    support_repair_spool: Path = Path(
        "/var/lib/jason/openclaw/support-repair"
    )
    teams_gateway_internal_url: str = "http://jason-teams-gateway:3979"
    teams_proactive_token_file: Path = Path(
        "/run/jason-secrets/teams-proactive-gateway/token"
    )
    procurement_submissions_db: Path = Path(
        "/var/lib/jason/openclaw/procurement/submissions.sqlite3"
    )
    procurement_approvals_db: Path = Path(
        "/var/lib/jason/openclaw/procurement/approvals.sqlite3"
    )
    # Explicit opt-in: missing/unreviewed supervisor policy never silently grants
    # staff purchasing authority. Existing Autotask UDF + owner approval remains.
    procurement_supervisor_policy_path: Path | None = None
    procurement_parts_evidence_db: Path = Path(
        '/var/lib/jason/openclaw/procurement/parts-lifecycle.sqlite3'
    )
    procurement_billing_audit_db: Path = Path(
        "/var/lib/jason/openclaw/procurement/billing-audit.sqlite3"
    )
    procurement_inventory_location_id: int = 1
    universal_approval_mode: str = "off"
    universal_approval_worker_enabled: bool = True
    universal_approval_db: Path = Path("/var/lib/jason/openclaw/universal-approvals.sqlite3")
    universal_approval_policy: Path = Path("/var/lib/jason/authority/universal-approval-policy.json")
    # Separate, opt-in AOT owner-only release/CCC mobile pilot. This never
    # borrows broad Datto/procurement owner roles or auto-enables Universal.
    release_mobile_approval_mode: str = "off"
    release_mobile_approval_worker_enabled: bool = True
    release_mobile_approval_policy: Path = Path("/var/lib/jason/authority/mobile-release-approval-policy.json")
    release_mobile_approval_db: Path = Path("/var/lib/jason/openclaw/mobile-release-approvals.sqlite3")
    release_mobile_state_root: Path = Path("/var/lib/jason/openclaw/release-manager")
    release_mobile_interval_seconds: int = 300
    # Nonexecuting owner Teams acceptance pilot. Disabled independently of
    # normal-risk mobile release approval and Universal approval modes.
    owner_uat_mode: str = "off"
    owner_uat_worker_enabled: bool = False
    owner_uat_session_id: str = ""
    owner_uat_coordinated_release_id: str = ""
    owner_uat_component: str = "jason-runtime"
    owner_uat_campaign_expires_at: str = ""
    host: str = "0.0.0.0"
    port: int = 8080

    @classmethod
    def from_env(cls) -> "RuntimeSettings":
        allowed = frozenset(
            item.strip()
            for item in os.getenv(
                "JASON_ALLOWED_OPENCLAW_MACHINE_IDENTITIES",
                "svc-openclaw-gateway",
            ).split(",")
            if item.strip()
        )
        from .universal_approval_pilot import settings_defaults
        pilot_mode, pilot_policy = settings_defaults(os.environ)
        settings = cls(
            authority_db=Path(os.getenv("JASON_AUTHORITY_DB", "/var/lib/jason/authority/authority.sqlite3")),
            bindings_db=Path(
                os.getenv(
                    "JASON_TEAMS_IDENTITY_BINDINGS_DB",
                    "/var/lib/jason/openclaw/teams-identity-bindings.sqlite3",
                )
            ),
            continuation_db=Path(
                os.getenv(
                    "JASON_TEAMS_CONTINUATION_DB",
                    "/var/lib/jason/openclaw/teams-conversation-continuation.sqlite3",
                )
            ),
            replay_db=Path(os.getenv("JASON_REPLAY_DB", "/var/lib/jason/openclaw/replay.sqlite3")),
            security_audit_db=Path(
                os.getenv(
                    "JASON_SECURITY_AUDIT_DB",
                    "/var/lib/jason/openclaw/security-audit.sqlite3",
                )
            ),
            orchestration_events_db=Path(
                os.getenv(
                    "JASON_ORCHESTRATION_EVENTS_DB",
                    "/var/lib/jason/openclaw/orchestration-events.sqlite3",
                )
            ),
            governed_execution_db=Path(
                os.getenv(
                    "JASON_GOVERNED_EXECUTION_DB",
                    "/var/lib/jason/openclaw/governed-execution.sqlite3",
                )
            ),
            model_usage_db=Path(
                os.getenv(
                    "JASON_MODEL_USAGE_DB",
                    "/var/lib/jason/openclaw/model-usage.sqlite3",
                )
            ),
            resolution_memory_db=Path(
                os.getenv(
                    "JASON_RESOLUTION_MEMORY_DB",
                    "/var/lib/jason/openclaw/resolution-memory.sqlite3",
                )
            ),
            ticket_work_claims_path=Path(os.getenv("JASON_TICKET_WORK_CLAIMS_PATH",
                "/var/lib/jason/openclaw/ticket-work-claims.json")),
            reflection_db=Path(
                os.getenv(
                    "JASON_REFLECTION_DB",
                    "/var/lib/jason/openclaw/reflection.sqlite3",
                )
            ),
            trusted_keys_registry=Path(
                os.getenv(
                    "JASON_TRUSTED_KEYS_REGISTRY",
                    "/var/lib/jason/openclaw/trusted-keys/registry.json",
                )
            ),
            openbao_url=os.getenv("JASON_OPENBAO_URL", "http://openbao:8200").strip(),
            openbao_role_id_path=Path(
                os.getenv("JASON_OPENBAO_ROLE_ID_PATH", "/run/jason-secrets/openbao/role_id")
            ),
            openbao_secret_id_path=Path(
                os.getenv("JASON_OPENBAO_SECRET_ID_PATH", "/run/jason-secrets/openbao/secret_id")
            ),
            datto_edr_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_DATTO_EDR_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/datto-edr/role_id",
                )
            ),
            datto_edr_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_DATTO_EDR_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/datto-edr/secret_id",
                )
            ),
            ollama_url=os.getenv("JASON_OLLAMA_URL", "http://jason-ollama:11434").strip(),
            ollama_model=os.getenv("JASON_OLLAMA_MODEL", "").strip(),
            semantic_planner_enabled=os.getenv(
                "JASON_SEMANTIC_PLANNER_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            hosted_semantics_enabled=os.getenv(
                "JASON_HOSTED_SEMANTICS_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            hosted_conversation_enabled=os.getenv(
                "JASON_HOSTED_CONVERSATION_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            openai_semantic_model=os.getenv(
                "JASON_OPENAI_SEMANTIC_MODEL", "gpt-5-nano"
            ).strip(),
            openai_conversation_model=os.getenv(
                "JASON_OPENAI_CONVERSATION_MODEL", "gpt-5-nano"
            ).strip(),
            openai_pricing_model=os.getenv(
                "JASON_OPENAI_PRICING_MODEL", "gpt-5-nano"
            ).strip(),
            openai_input_cost_per_million_tokens=Decimal(
                os.getenv("JASON_OPENAI_INPUT_COST_PER_MILLION", "0.75")
            ),
            openai_cached_input_cost_per_million_tokens=Decimal(
                os.getenv("JASON_OPENAI_CACHED_INPUT_COST_PER_MILLION", "0.075")
            ),
            openai_output_cost_per_million_tokens=Decimal(
                os.getenv("JASON_OPENAI_OUTPUT_COST_PER_MILLION", "4.50")
            ),
            openai_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_OPENAI_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/openai/role_id",
                )
            ),
            openai_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_OPENAI_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/openai/secret_id",
                )
            ),
            allowed_machine_identities=allowed,
            microsoft_boundary_db=Path(
                os.getenv(
                    "JASON_MICROSOFT_BOUNDARY_DB",
                    "/var/lib/jason/authority/client-boundaries.sqlite3",
                )
            ),
            kfs_enabled=os.getenv("JASON_KFS_ENABLED", "false").strip().lower()
            in {"1", "true", "yes", "on"},
            kfs_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_KFS_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/kyocera-kfs/role_id",
                )
            ),
            kfs_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_KFS_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/kyocera-kfs/secret_id",
                )
            ),
            kfs_history_host=os.getenv(
                "JASON_KFS_HISTORY_HOST", "jason-kfs-postgres"
            ).strip(),
            kfs_history_port=int(os.getenv("JASON_KFS_HISTORY_PORT", "5432")),
            kfs_history_database=os.getenv(
                "JASON_KFS_HISTORY_DATABASE", "kfs_collector"
            ).strip(),
            kfs_history_user=os.getenv(
                "JASON_KFS_HISTORY_USER", "kfs_reader"
            ).strip(),
            kfs_history_password_file=Path(
                os.getenv(
                    "JASON_KFS_HISTORY_PASSWORD_FILE",
                    "/run/jason-secrets/kfs-history/password",
                )
            ),
            backup_net_enabled=os.getenv(
                "JASON_BACKUP_NET_ENABLED", "false"
            ).strip().lower() in {"1", "true", "yes", "on"},
            backup_net_access_profile=os.getenv(
                "JASON_BACKUP_NET_ACCESS_PROFILE", "read_only"
            ).strip().lower(),
            backup_net_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_BACKUP_NET_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/backup-net/role_id",
                )
            ),
            backup_net_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_BACKUP_NET_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/backup-net/secret_id",
                )
            ),
            backup_net_full_access_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_BACKUP_NET_FULL_ACCESS_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/backup-net-full-access/role_id",
                )
            ),
            backup_net_full_access_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_BACKUP_NET_FULL_ACCESS_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/backup-net-full-access/secret_id",
                )
            ),
            dnsfilter_enabled=os.getenv(
                "JASON_DNSFILTER_ENABLED", "false"
            ).strip().lower() in {"1", "true", "yes", "on"},
            dnsfilter_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_DNSFILTER_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/dnsfilter/role_id",
                )
            ),
            dnsfilter_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_DNSFILTER_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/dnsfilter/secret_id",
                )
            ),
            darkwebid_enabled=os.getenv(
                "JASON_DARKWEBID_ENABLED", "false"
            ).strip().lower() in {"1", "true", "yes", "on"},
            darkwebid_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_DARKWEBID_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/darkwebid/role_id",
                )
            ),
            darkwebid_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_DARKWEBID_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/darkwebid/secret_id",
                )
            ),
            dnsfilter_mcp_enabled=os.getenv(
                "JASON_DNSFILTER_MCP_ENABLED", "false"
            ).strip().lower() in {"1", "true", "yes", "on"},
            dnsfilter_mcp_oauth_db=Path(
                os.getenv(
                    "JASON_DNSFILTER_MCP_OAUTH_DB",
                    "/var/lib/jason/openclaw/dnsfilter-mcp/oauth.sqlite3",
                )
            ),
            constant_contact_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/constant-contact/role_id",
                )
            ),
            constant_contact_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/constant-contact/secret_id",
                )
            ),
            constant_contact_oauth_db=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_OAUTH_DB",
                    "/var/lib/jason/openclaw/constant-contact/oauth.sqlite3",
                )
            ),
            constant_contact_import_work_db=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_IMPORT_WORK_DB",
                    "/var/lib/jason/openclaw/constant-contact/import-work.sqlite3",
                )
            ),
            constant_contact_import_claims_db=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_IMPORT_CLAIMS_DB",
                    "/var/lib/jason/openclaw/constant-contact/import-claims.sqlite3",
                )
            ),
            constant_contact_account_binding_path=Path(
                os.getenv(
                    "JASON_CONSTANT_CONTACT_ACCOUNT_BINDING_PATH",
                    "/run/jason-secrets/constant-contact/approved-account.json",
                )
            ),
            quickbooks_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_QUICKBOOKS_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/quickbooks/role_id",
                )
            ),
            quickbooks_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_QUICKBOOKS_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/quickbooks/secret_id",
                )
            ),
            quickbooks_oauth_db=Path(
                os.getenv(
                    "JASON_QUICKBOOKS_OAUTH_DB",
                    "/var/lib/jason/openclaw/quickbooks/oauth.sqlite3",
                )
            ),
            microsoft_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_MICROSOFT_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/microsoft-graph/role_id",
                )
            ),
            microsoft_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_MICROSOFT_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/microsoft-graph/secret_id",
                )
            ),
            autotask_write_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_AUTOTASK_WRITE_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/autotask-write/role_id",
                )
            ),
            autotask_write_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_AUTOTASK_WRITE_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/autotask-write/secret_id",
                )
            ),
            ses_openbao_role_id_path=Path(
                os.getenv(
                    "JASON_SES_OPENBAO_ROLE_ID_PATH",
                    "/run/jason-secrets/openbao/aws-ses/role_id",
                )
            ),
            ses_openbao_secret_id_path=Path(
                os.getenv(
                    "JASON_SES_OPENBAO_SECRET_ID_PATH",
                    "/run/jason-secrets/openbao/aws-ses/secret_id",
                )
            ),
            ses_region=os.getenv("JASON_SES_REGION", "us-east-1").strip(),
            ses_default_sender=os.getenv(
                "JASON_SES_DEFAULT_SENDER", "jason@teamaot.com"
            ).strip(),
            dynamic_conversation_enabled=os.getenv(
                "JASON_DYNAMIC_CONVERSATION_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            conversation_experience_enabled=os.getenv(
                "JASON_CONVERSATION_EXPERIENCE_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            dynamic_conversation_context_db=Path(
                os.getenv(
                    "JASON_DYNAMIC_CONVERSATION_CONTEXT_DB",
                    "/var/lib/jason/openclaw/dynamic-conversation-context.sqlite3",
                )
            ),
            dynamic_conversation_context_ttl_seconds=int(
                os.getenv("JASON_DYNAMIC_CONVERSATION_CONTEXT_TTL_SECONDS", "3600")
            ),
            autonomy_shadow_enabled=os.getenv(
                "JASON_AUTONOMY_SHADOW_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            autonomy_shadow_db=Path(
                os.getenv(
                    "JASON_AUTONOMY_SHADOW_DB",
                    "/var/lib/jason/openclaw/autonomy-shadow.sqlite3",
                )
            ),
            autonomy_promotion_db=Path(
                os.getenv(
                    "JASON_AUTONOMY_PROMOTION_DB",
                    "/var/lib/jason/openclaw/playbook-autonomy.sqlite3",
                )
            ),
            autonomy_targeted_wake_db=Path(
                os.getenv(
                    "JASON_AUTONOMY_TARGETED_WAKE_DB",
                    "/var/lib/jason/openclaw/autonomy-targeted-wakes.sqlite3",
                )
            ),
            autonomy_playbook_registry=Path(
                os.getenv(
                    "JASON_AUTONOMY_PLAYBOOK_REGISTRY",
                    "/app/implementation/autonomous_remediation/playbook_registry.json",
                )
            ),
            autonomy_owned_autotask_resource_ids=tuple(
                int(item.strip())
                for item in os.getenv(
                    "JASON_AUTONOMY_OWNED_AUTOTASK_RESOURCE_IDS", ""
                ).split(",")
                if item.strip()
            ),
            autonomy_max_active_work_items=int(
                os.getenv("JASON_AUTONOMY_MAX_ACTIVE_WORK_ITEMS", "2")
            ),
            autonomy_shadow_interval_seconds=int(
                os.getenv("JASON_AUTONOMY_SHADOW_INTERVAL_SECONDS", "1800")
            ),
            autonomy_shadow_failure_retry_seconds=int(
                os.getenv("JASON_AUTONOMY_SHADOW_FAILURE_RETRY_SECONDS", "300")
            ),
            autonomy_targeted_wake_retry_seconds=int(
                os.getenv("JASON_AUTONOMY_TARGETED_WAKE_RETRY_SECONDS", "300")
            ),
            autonomy_worker_enabled=os.getenv(
                "JASON_AUTONOMY_WORKER_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            ticket_worker_hosting=os.getenv(
                "JASON_TICKET_WORKER_HOSTING", "embedded"
            ).strip().casefold(),
            autonomy_worker_db=Path(
                os.getenv(
                    "JASON_AUTONOMY_WORKER_DB",
                    "/var/lib/jason/openclaw/autonomy-operational-work.sqlite3",
                )
            ),
            autonomy_worker_interval_seconds=int(
                os.getenv("JASON_AUTONOMY_WORKER_INTERVAL_SECONDS", "60")
            ),
            drmm_recent_alert_reconciliation_enabled=os.getenv(
                "JASON_DRMM_RECENT_ALERT_RECONCILIATION_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            drmm_recent_alert_reconciliation_db=Path(
                os.getenv(
                    "JASON_DRMM_RECENT_ALERT_RECONCILIATION_DB",
                    "/var/lib/jason/openclaw/drmm-recent-alert-reconciliation.sqlite3",
                )
            ),
            drmm_recent_alert_reconciliation_lookback_hours=int(
                os.getenv("JASON_DRMM_RECENT_ALERT_RECONCILIATION_LOOKBACK_HOURS", "24")
            ),
            drmm_recent_alert_reconciliation_cadence_hours=int(
                os.getenv("JASON_DRMM_RECENT_ALERT_RECONCILIATION_CADENCE_HOURS", "24")
            ),
            windows_time_source_shadow_enabled=os.getenv(
                "JASON_WINDOWS_TIME_SOURCE_SHADOW_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            windows_time_source_shadow_db=Path(
                os.getenv(
                    "JASON_WINDOWS_TIME_SOURCE_SHADOW_DB",
                    "/var/lib/jason/openclaw/windows-time-source-shadow.sqlite3",
                )
            ),
            windows_time_source_shadow_cadence_minutes=int(
                os.getenv("JASON_WINDOWS_TIME_SOURCE_SHADOW_CADENCE_MINUTES", "15")
            ),
            registered_json_shadow_policy=_effective_registered_json_shadow_policy(),
            registered_json_shadow_registry=Path(os.getenv(
                "JASON_JSON_PLAYBOOK_DB", "/var/lib/jason/openclaw/json-playbooks.sqlite3")),
            registered_json_shadow_state_db=Path(os.getenv(
                "JASON_REGISTERED_JSON_SHADOW_STATE_DB",
                "/var/lib/jason/openclaw/registered-json-shadow.sqlite3")),
            autonomy_review_enabled=os.getenv(
                "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            autonomy_review_db=Path(
                os.getenv(
                    "JASON_PLAYBOOK_AUTONOMY_REVIEW_DB",
                    "/var/lib/jason/openclaw/playbook-autonomy-review.sqlite3",
                )
            ),
            autonomy_review_interval_seconds=int(
                os.getenv("JASON_PLAYBOOK_AUTONOMY_REVIEW_INTERVAL_SECONDS", "300")
            ),
            autonomy_review_audit_path=Path(
                os.getenv(
                    "JASON_PLAYBOOK_AUTONOMY_REVIEW_AUDIT",
                    "/var/lib/jason/openclaw/autonomy-promotion-admin.jsonl",
                )
            ),
            support_repair_autonomy_enabled=os.getenv(
                "JASON_SUPPORT_REPAIR_AUTONOMY_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            support_repair_spool=Path(
                os.getenv(
                    "JASON_SUPPORT_REPAIR_SPOOL",
                    "/var/lib/jason/openclaw/support-repair",
                )
            ),
            teams_gateway_internal_url=os.getenv(
                "JASON_TEAMS_GATEWAY_INTERNAL_URL", "http://jason-teams-gateway:3979"
            ).strip(),
            teams_proactive_token_file=Path(
                os.getenv(
                    "JASON_TEAMS_PROACTIVE_TOKEN_FILE",
                    "/run/jason-secrets/teams-proactive-gateway/token",
                )
            ),
            procurement_submissions_db=Path(
                os.getenv(
                    "JASON_PROCUREMENT_SUBMISSIONS_DB",
                    "/var/lib/jason/openclaw/procurement/submissions.sqlite3",
                )
            ),
            procurement_approvals_db=Path(
                os.getenv(
                    "JASON_PROCUREMENT_APPROVALS_DB",
                    "/var/lib/jason/openclaw/procurement/approvals.sqlite3",
                )
            ),
            procurement_billing_audit_db=Path(
                os.getenv(
                    "JASON_PROCUREMENT_BILLING_AUDIT_DB",
                    "/var/lib/jason/openclaw/procurement/billing-audit.sqlite3",
                )
            ),
            procurement_supervisor_policy_path=(
                Path(os.environ['JASON_PROCUREMENT_SUPERVISOR_POLICY_PATH'])
                if os.getenv('JASON_PROCUREMENT_SUPERVISOR_POLICY_PATH','').strip()
                else None
            ),
            procurement_parts_evidence_db=Path(os.getenv(
                'JASON_PROCUREMENT_PARTS_EVIDENCE_DB',
                '/var/lib/jason/openclaw/procurement/parts-lifecycle.sqlite3')),
            universal_approval_mode=pilot_mode,
            universal_approval_worker_enabled=os.getenv(
                "JASON_UNIVERSAL_APPROVAL_WORKER_ENABLED", "true"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            universal_approval_db=Path(os.getenv("JASON_UNIVERSAL_APPROVAL_DB", "/var/lib/jason/openclaw/universal-approvals.sqlite3")),
            universal_approval_policy=Path(pilot_policy),
            release_mobile_approval_mode=os.getenv("JASON_RELEASE_MOBILE_APPROVAL_MODE", "off").strip().lower(),
            release_mobile_approval_worker_enabled=os.getenv(
                "JASON_RELEASE_MOBILE_APPROVAL_WORKER_ENABLED", "true"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            release_mobile_approval_policy=Path(os.getenv(
                "JASON_RELEASE_MOBILE_APPROVAL_POLICY",
                "/var/lib/jason/authority/mobile-release-approval-policy.json",
            )),
            release_mobile_approval_db=Path(os.getenv(
                "JASON_RELEASE_MOBILE_APPROVAL_DB",
                "/var/lib/jason/openclaw/mobile-release-approvals.sqlite3",
            )),
            release_mobile_state_root=Path(os.getenv(
                "JASON_RELEASE_MOBILE_STATE_ROOT",
                "/var/lib/jason/openclaw/release-manager",
            )),
            release_mobile_interval_seconds=int(os.getenv(
                "JASON_RELEASE_MOBILE_INTERVAL_SECONDS", "300"
            )),
            owner_uat_mode=os.getenv("JASON_OWNER_UAT_MODE", "off").strip().lower(),
            owner_uat_worker_enabled=os.getenv(
                "JASON_OWNER_UAT_WORKER_ENABLED", "false"
            ).strip().casefold() in {"1", "true", "yes", "on"},
            owner_uat_session_id=os.getenv("JASON_OWNER_UAT_SESSION_ID", "").strip(),
            owner_uat_coordinated_release_id=os.getenv("JASON_OWNER_UAT_COORDINATED_RELEASE_ID", "").strip(),
            owner_uat_component=os.getenv("JASON_OWNER_UAT_COMPONENT", "jason-runtime").strip(),
            owner_uat_campaign_expires_at=os.getenv("JASON_OWNER_UAT_CAMPAIGN_EXPIRES_AT", "").strip(),
            procurement_inventory_location_id=int(
                os.getenv("JASON_PROCUREMENT_INVENTORY_LOCATION_ID", "1")
            ),
            host=os.getenv("JASON_RUNTIME_HOST", "0.0.0.0").strip(),
            port=int(os.getenv("JASON_RUNTIME_PORT", "8080")),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        # Owner decision, 2026-11-11; reaffirmed 2026-11-26.
        # In this runtime revision both legacy hosted flags instantiate a
        # metered OpenAI API client. They are not subscription authentication.
        # Reject before opening authority stores or resolving credentials.
        if self.hosted_semantics_enabled or self.hosted_conversation_enabled:
            raise ValueError("PAID_AI_API_PROHIBITED: direct hosted API reasoning is not authorized")
        if self.universal_approval_mode not in {"off", "enforced"}:
            raise ValueError("JASON_UNIVERSAL_APPROVAL_MODE must be off or enforced")
        if self.release_mobile_approval_mode not in {
            "off", "owner_only_pilot", "owner_reviewed", "admin_approver_separated"
        }:
            raise ValueError("unsupported JASON_RELEASE_MOBILE_APPROVAL_MODE")
        if self.release_mobile_interval_seconds < 60:
            raise ValueError("mobile release approval scans require at least a 60-second interval")
        if self.owner_uat_mode not in {"off", "nonexecuting_test_only"}:
            raise ValueError("JASON_OWNER_UAT_MODE must be off or nonexecuting_test_only")
        if self.owner_uat_coordinated_release_id and self.owner_uat_worker_enabled and self.owner_uat_component != "jason-runtime":
            raise ValueError("only Runtime may issue coordinated Owner UAT requests")
        if self.owner_uat_worker_enabled and self.owner_uat_mode != "nonexecuting_test_only":
            raise ValueError("owner UAT worker requires test-only mode")
        if self.owner_uat_mode == "nonexecuting_test_only":
            from .universal_interaction.owner_uat import SESSION_ID
            if SESSION_ID.fullmatch(self.owner_uat_session_id) is None:
                raise ValueError("owner UAT requires bounded unique session identifier")
        if not self.ollama_model:
            raise ValueError("JASON_OLLAMA_MODEL is required")
        if self.procurement_inventory_location_id < 1:
            raise ValueError("JASON_PROCUREMENT_INVENTORY_LOCATION_ID must be positive")
        if not 1 <= self.autonomy_max_active_work_items <= 100:
            raise ValueError(
                "JASON_AUTONOMY_MAX_ACTIVE_WORK_ITEMS must be between 1 and 100"
            )
        if self.autonomy_shadow_interval_seconds < 60:
            raise ValueError(
                "JASON_AUTONOMY_SHADOW_INTERVAL_SECONDS must be at least 60"
            )
        if not (
            60
            <= self.autonomy_shadow_failure_retry_seconds
            <= self.autonomy_shadow_interval_seconds
        ):
            raise ValueError(
                "JASON_AUTONOMY_SHADOW_FAILURE_RETRY_SECONDS must be between "
                "60 and the shadow interval"
            )
        if self.autonomy_targeted_wake_retry_seconds < 60:
            raise ValueError(
                "JASON_AUTONOMY_TARGETED_WAKE_RETRY_SECONDS must be at least 60"
            )
        if self.ticket_worker_hosting not in {"embedded", "external"}:
            raise ValueError("JASON_TICKET_WORKER_HOSTING must be embedded or external")
        if self.autonomy_worker_interval_seconds < 30:
            raise ValueError(
                "JASON_AUTONOMY_WORKER_INTERVAL_SECONDS must be at least 30"
            )
        if not 1 <= self.drmm_recent_alert_reconciliation_lookback_hours <= 168:
            raise ValueError("JASON_DRMM_RECENT_ALERT_RECONCILIATION_LOOKBACK_HOURS must be 1..168")
        if self.drmm_recent_alert_reconciliation_cadence_hours < 1:
            raise ValueError("JASON_DRMM_RECENT_ALERT_RECONCILIATION_CADENCE_HOURS must be at least 1")
        if self.windows_time_source_shadow_cadence_minutes < 1:
            raise ValueError("JASON_WINDOWS_TIME_SOURCE_SHADOW_CADENCE_MINUTES must be at least 1")
        if self.autonomy_review_interval_seconds < 60:
            raise ValueError(
                "JASON_PLAYBOOK_AUTONOMY_REVIEW_INTERVAL_SECONDS must be at least 60"
            )
        if not self.teams_gateway_internal_url:
            raise ValueError("JASON_TEAMS_GATEWAY_INTERNAL_URL must be non-empty")
        if any(value < 1 for value in self.autonomy_owned_autotask_resource_ids):
            raise ValueError(
                "JASON_AUTONOMY_OWNED_AUTOTASK_RESOURCE_IDS must contain "
                "positive integers"
            )
        if self.hosted_semantics_enabled and not self.openai_semantic_model:
            raise ValueError(
                "JASON_OPENAI_SEMANTIC_MODEL is required when hosted semantics are enabled"
            )
        if self.hosted_conversation_enabled and not self.openai_conversation_model:
            raise ValueError(
                "JASON_OPENAI_CONVERSATION_MODEL is required when hosted conversation is enabled"
            )
        if self.hosted_conversation_enabled and not self.dynamic_conversation_enabled:
            raise ValueError(
                "hosted conversation requires JASON_DYNAMIC_CONVERSATION_ENABLED=true"
            )
        hosted_models = {
            model
            for enabled, model in (
                (self.hosted_semantics_enabled, self.openai_semantic_model),
                (self.hosted_conversation_enabled, self.openai_conversation_model),
            )
            if enabled
        }
        if hosted_models and hosted_models != {self.openai_pricing_model}:
            raise ValueError(
                "OpenAI pricing model must match every enabled hosted model"
            )
        if any(
            value < 0
            for value in (
                self.openai_input_cost_per_million_tokens,
                self.openai_cached_input_cost_per_million_tokens,
                self.openai_output_cost_per_million_tokens,
            )
        ):
            raise ValueError("OpenAI token pricing values must be non-negative")
        if not self.openbao_url or not self.ollama_url:
            raise ValueError("runtime provider service URLs must be non-empty")
        if not self.allowed_machine_identities:
            raise ValueError("at least one allowed OpenClaw machine identity is required")
        if not self.ses_region:
            raise ValueError("JASON_SES_REGION is required")
        if not self.ses_default_sender:
            raise ValueError("JASON_SES_DEFAULT_SENDER is required")
        if self.backup_net_access_profile not in {"read_only", "full_access"}:
            raise ValueError(
                "JASON_BACKUP_NET_ACCESS_PROFILE must be read_only or full_access"
            )
        if self.dynamic_conversation_context_ttl_seconds < 60 or self.dynamic_conversation_context_ttl_seconds > 86400:
            raise ValueError(
                "dynamic conversation context ttl must be between 60 and 86400 seconds"
            )
        if not str(self.dynamic_conversation_context_db).strip():
            raise ValueError("dynamic conversation context db path is required")
        if not str(self.resolution_memory_db).strip():
            raise ValueError("resolution memory db path is required")
        if not self.host:
            raise ValueError("runtime host is required")
        if not (0 < self.port < 65536):
            raise ValueError("runtime port is invalid")


def build_disabled_semantic_intent_planner(
    *,
    settings: RuntimeSettings,
    client: OllamaStructuredJsonClient,
    context_catalog: GovernedPlanningContextCatalog,
) -> BoundedSemanticIntentPlanningLoop | None:
    """Compose the semantic planner only when explicitly enabled."""
    if not settings.semantic_planner_enabled:
        return None
    reasoner = OllamaSemanticIntentPlanningReasoner(client=client)
    reader = GovernedPlanningContextReaderAdapter(catalog=context_catalog)
    return BoundedSemanticIntentPlanningLoop(
        reasoner=reasoner,
        context_reader=reader,
        budget=IntentPlanningBudget(max_iterations=6, max_context_requests=6),
    )


@dataclass(frozen=True, slots=True)
class ConnectorEventAudit:
    events: SQLiteOrchestrationEventStore

    def record(self, event_type: str, context: ConnectorContext, details: Mapping[str, Any]) -> None:
        stage = "invoking" if event_type.endswith("requested") else "completed"
        self.events.append(
            event_type,
            {
                "execution_id": f"connector:{context.correlation_id}",
                "correlation_id": context.correlation_id,
                "organization_id": context.organization_id,
                "principal_id": context.principal_id,
                "capability_name": context.capability,
                "stage": stage,
                "client_id": context.client_id,
                "permission_mode": context.mode,
                "details": dict(details),
            },
        )


def _resource_language_contract(
    capabilities: CapabilityRegistryService,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    resource_types: set[str] = set()
    selector_keys: set[str] = set()
    fact_hints: set[str] = set()
    for capability in capabilities.list_all():
        metadata = capability.metadata
        if metadata.get("provider_neutral", "false").lower() != "true":
            continue
        if metadata.get("read_only", "false").lower() != "true":
            continue
        resource_types.update(
            item.strip() for item in metadata.get("resource_types", "").split(",") if item.strip()
        )
        selector_keys.update(
            item.strip() for item in metadata.get("selector_keys", "").split(",") if item.strip()
        )
        fact_hints.update(
            item.strip() for item in metadata.get("fact_hints", "").split(",") if item.strip()
        )
    return tuple(sorted(resource_types)), tuple(sorted(selector_keys)), tuple(sorted(fact_hints))


def _deterministic_resource_contracts(
    capabilities: CapabilityRegistryService,
) -> tuple[Mapping[str, Any], ...]:
    contracts: list[Mapping[str, Any]] = []
    for capability in capabilities.list_all():
        metadata = capability.metadata
        if metadata.get("provider_neutral", "false").lower() != "true":
            continue
        if metadata.get("read_only", "false").lower() != "true":
            continue
        resource_types = tuple(
            item.strip() for item in metadata.get("resource_types", "").split(",") if item.strip()
        )
        selector_keys = tuple(
            item.strip() for item in metadata.get("selector_keys", "").split(",") if item.strip()
        )
        fact_hints = tuple(
            item.strip()
            for item in metadata.get("inquiry_hints", metadata.get("fact_hints", "")).split(",")
            if item.strip()
        )
        collection_fact = metadata.get("collection_fact", "").strip()
        canonical_facts = tuple(
            item.strip() for item in metadata.get("canonical_facts", "").split(",") if item.strip()
        )
        declared_selector_required = str(
            metadata.get(
                "selector_required",
                "",
            )
        ).strip().casefold()

        if declared_selector_required in {
            "true",
            "false",
        }:
            selector_required = (
                declared_selector_required
                == "true"
            )
        else:
            selector_required = any(
                item in resource_types
                for item in (
                    "endpoint",
                    "endpoint_alert",
                    "endpoint_audit",
                    "endpoint_software",
                )
            )
        contracts.append(
            {
                "capability_name": capability.capability_name,
                "resource_types": resource_types,
                "selector_keys": selector_keys,
                "fact_hints": fact_hints,
                "canonical_facts": canonical_facts,
                "collection_fact": collection_fact,
                "selector_required": selector_required,
            }
        )
    return tuple(contracts)


@dataclass(frozen=True, slots=True)
class TicketWorkerComponentRuntime:
    """No HTTP, Teams ingress, approval listener or PM auxiliary lifecycle.

    This bounded component is only the ticket worker and its governed ports.
    It is NOT itself an installation/authorization/credential projection.
    """
    maintenance: Any


def _shadow_processes_targeted_wakes(settings: RuntimeSettings) -> bool:
    """Only historical embedded hosting may leave targeted wakes to shadow."""
    return (
        settings.ticket_worker_hosting == "embedded"
        and not settings.autonomy_worker_enabled
    )


def build_runtime_application(settings: RuntimeSettings, *, maintenance_profile: str = "all",
                              health_probe=None, universal_approval_handler=None,
        teams_workflow_approval_handlers: Mapping[str, Any] | None = None,
        native_approval_boundary=None, attachment_verifier=None, aws_read_admission=None
        ) -> RuntimeHttpApplication | TicketWorkerComponentRuntime:
    import json
    settings.validate()
    if maintenance_profile not in {"all", "ticket_worker", "auxiliary"}:
        raise ValueError("unknown maintenance profile")
    if maintenance_profile == "ticket_worker" and native_approval_boundary is not None:
        raise PermissionError("native objectives cannot be hosted in protected Ticket Core")
    if maintenance_profile == "ticket_worker" and aws_read_admission is not None:
        raise PermissionError("AWS read admission cannot be hosted in protected Ticket Core")

    if (native_approval_boundary is None and maintenance_profile != "ticket_worker"
            and settings.universal_approval_mode == "enforced"):
        from .native_approval_boundary import load_installed_native_boundary
        # Drift in the optional native registration must fail closed for native
        # execution, not stop ordinary ticket and approval HTTP traffic.
        try:
            native_approval_boundary = load_installed_native_boundary(settings)
        except (OSError, ValueError, PermissionError, TypeError):
            import logging
            logging.getLogger(__name__).error("Native objective registration unavailable; native execution disabled")

    authority_store = SQLiteIdentityAuthorityStore(settings.authority_db)
    approval_repository = SQLiteApprovalRepository(authority_store)
    context_validator = ExecutionContextValidator(contexts=authority_store)
    http_transport = UrlLibJsonHttpTransport()

    microsoft_boundary_db = settings.microsoft_boundary_db or settings.authority_db.with_name(
        "client-boundaries.sqlite3"
    )
    microsoft_directory = build_microsoft_directory_runtime(
        boundary_db=microsoft_boundary_db,
        openbao_url=settings.openbao_url,
        role_id_path=settings.microsoft_openbao_role_id_path,
        secret_id_path=settings.microsoft_openbao_secret_id_path,
        transport=http_transport,
    )

    durable_bindings = SQLiteMicrosoftIdentityBindingStore(settings.bindings_db)
    bindings = AutoEnrollingMicrosoftIdentityBindingStore(
        bindings=durable_bindings,
        directory=microsoft_directory.directory,
        authority_store=authority_store,
        allowed_domains=frozenset(
            item.strip().casefold()
            for item in os.getenv(
                "JASON_TEAMS_AUTOENROLL_DOMAINS",
                "teamaot.com,teamaom.com",
            ).split(",")
            if item.strip()
        ),
    )
    identity_binder = JasonTeamsIdentityBinder(
        bindings=bindings,
        identities=AuthorityIdentityRecordReader(authority_store),
        directory=microsoft_directory.directory,
    )
    source_authorization_bindings = (
        DirectoryEnrichedMicrosoftIdentityBindingResolver(
            bindings=bindings,
            directory=microsoft_directory.directory,
        )
    )

    capabilities = CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers = ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    now = datetime.now(timezone.utc)
    register_endpoint_resource_foundation(capabilities=capabilities, providers=providers, now=now)
    register_system_registry_resource_foundation(capabilities=capabilities, providers=providers, now=now)
    register_resolution_memory_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_reflection_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_print_resource_foundation(
        capabilities=capabilities,
        providers=providers,
        now=datetime.now(timezone.utc),
        enabled=settings.kfs_enabled,
    )
    register_backup_resource_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
        enabled=settings.backup_net_enabled,
    )
    register_dns_protection_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
        enabled=settings.dnsfilter_enabled,
        mcp_enabled=settings.dnsfilter_mcp_enabled,
    )
    register_darkwebid_resource_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
        enabled=settings.darkwebid_enabled,
    )
    dnsfilter_mutation_activation = (
        register_dnsfilter_mcp_mutation_runtime_foundation(
            capabilities=capabilities,
            providers=providers,
            now=now,
        )
    )
    group_admin_activation = register_group_admin_from_env(
        capabilities=capabilities, providers=providers, now=now,
    )
    register_email_send(capabilities=capabilities, providers=providers)
    constant_contact_activation = register_constant_contact_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    constant_contact_import_activation = activate_constant_contact_import(
        capabilities=capabilities, providers=providers,
        read_enabled=constant_contact_activation.enabled,
    )
    if constant_contact_import_activation.enabled and settings.universal_approval_mode != "enforced":
        raise RuntimeError("Constant Contact imports require the trusted universal approval service")
    quickbooks_activation = register_quickbooks_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )

    # Separately governed SharePoint foundation is strictly opt-in.
    # Unset profile performs no registry, provider or filesystem changes.
    sharepoint_profile = os.getenv("JASON_SHAREPOINT_READER_PROFILE", "").strip()
    sharepoint_boundary_db = Path(os.getenv(
        "JASON_SHAREPOINT_BOUNDARY_DB", str(microsoft_boundary_db)))
    sharepoint_state_db = Path(os.getenv(
        "JASON_SHAREPOINT_SITE_ACCESS_DB",
        "/var/lib/jason/sharepoint/sites.sqlite3"))
    sharepoint_role_id = Path(os.getenv(
        "JASON_SHAREPOINT_OPENBAO_ROLE_ID_PATH",
        "/run/jason-secrets/openbao/sharepoint/role-id"))
    sharepoint_secret_id = Path(os.getenv(
        "JASON_SHAREPOINT_OPENBAO_SECRET_ID_PATH",
        "/run/jason-secrets/openbao/sharepoint/secret-id"))
    sharepoint_tenant = os.getenv("JASON_SHAREPOINT_AOT_TENANT_ID", "").strip()
    # The same explicitly enabled financial policy is used in both HTTP and
    # auxiliary processes. A missing provider must leave the check required,
    # not silently allow a document to continue through procurement.
    finance_policy_path = os.getenv("JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH", "").strip()
    finance_effective_policy = None
    duplicate_switch = os.getenv("JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED", "") == "true"
    document_duplicate_required = duplicate_switch
    duplicate_workloads = frozenset()
    validation_sites = None
    validation_scope_current = None
    if maintenance_profile != "ticket_worker" and finance_policy_path:
        try:
            path = Path(finance_policy_path)
            if not path.is_absolute() or not path.is_file():
                raise ValueError("financial policy mount unavailable")
            raw_finance_policy = json.loads(path.read_text())
            if not isinstance(raw_finance_policy, Mapping):
                raise ValueError("financial policy must be an object")
            raw_duplicate = raw_finance_policy.get("document_duplicate_check", {})
            policy_requires_duplicate = (
                raw_finance_policy.get("enabled") is True
                and isinstance(raw_duplicate, Mapping)
                and raw_duplicate.get("enabled") is True)
            document_duplicate_required = document_duplicate_required or policy_requires_duplicate
            from .financial_document_discovery import validate_policy, finance_service_scope, document_validation_sites
            finance_effective_policy = validate_policy(raw_finance_policy)
            validation_sites = document_validation_sites(finance_effective_policy)
            if validation_sites:
                def validation_scope_current():
                    try:
                        return json.loads(Path(finance_policy_path).read_text()) == raw_finance_policy
                    except (OSError, ValueError, TypeError):
                        return False
            if policy_requires_duplicate or validation_sites:
                finance_service_scope(finance_effective_policy)
                service = finance_effective_policy["service_identity"]
                if (service["microsoft_tenant_id"] == sharepoint_tenant
                        and ((duplicate_switch and policy_requires_duplicate) or
                             (validation_sites and not document_duplicate_required))):
                    duplicate_workloads = frozenset({service["subject_id"]})
        except (OSError, ValueError, KeyError, TypeError, PermissionError):
            import logging
            logging.getLogger(__name__).error("Financial document policy unavailable or invalid")
    sharepoint_boundary_approved = False
    if sharepoint_profile and sharepoint_boundary_db.is_file() and sharepoint_tenant:
        sharepoint_boundaries = SQLiteClientBoundaryRepository(
            SQLiteClientBoundaryStore(sharepoint_boundary_db))
        try:
            require_validated_sharepoint_service_boundary(
                boundaries=sharepoint_boundaries, tenant_id=sharepoint_tenant,
                expected_client_id="client-aot-internal",
                expected_domain="teamaot.com",
            )
            sharepoint_boundary_approved = True
        except (PermissionError, ValueError):
            sharepoint_boundary_approved = False
    sharepoint_active = register_sharepoint_runtime_foundation(
        capabilities=capabilities, providers=providers, now=now,
        app_boundary_approved=sharepoint_boundary_approved,
        app_credential_present=(sharepoint_role_id.is_file() and
                                sharepoint_secret_id.is_file()),
        site_registry_present=sharepoint_state_db.is_file(),
    )

    integration_broker = IntegrationBroker(
        capabilities=capabilities,
        providers=providers,
    )
    integration_broker.register(
        build_datto_rmm_manifest()
    )
    integration_broker.register(
        build_resolution_memory_manifest()
    )
    integration_broker.register(
        build_reflection_manifest()
    )
    if sharepoint_active:
        integration_broker.register(build_sharepoint_read_manifest())

    register_provider_read_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        integration_broker=integration_broker,
        now=now,
        attachment_document_facts_enabled=bool(finance_effective_policy and
            (finance_effective_policy.get("enabled") is True or validation_sites) and
            (finance_effective_policy.get("attachment_identification") or {}).get("enabled") is True),
    )
    it_glue_write_activation = register_it_glue_write_foundation(
        capabilities=capabilities, providers=providers, now=now,
    )
    autonomous_completion_notifications_enabled = register_autonomous_completion_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    autonomous_repair_deployment_activation = (
        register_autonomous_repair_deployment_foundation(
            capabilities=capabilities,
            providers=providers,
            now=now,
        )
    )
    register_autotask_ticket_create_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_internal_note_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_managed_note_update_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_client_notification_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_ticket_update_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_procurement_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_company_classification_foundation(
        capabilities=capabilities, providers=providers, now=now,
    )
    register_autotask_company_outbound_opt_in_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_company_udf_admin_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_autotask_ticket_attachment_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_datto_component_execution_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_datto_powershell_read_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_teams_message_send_foundation(
        capabilities=capabilities, providers=providers, now=now,
    )
    register_pm_v2_runtime_foundation(
        capabilities=capabilities, providers=providers, now=now,
    )
    register_procurement_web_read_foundation(
        capabilities=capabilities, providers=providers, now=now,
    )
    register_datto_alert_resolution_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_datto_edr_scan_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )
    register_site_variable_runtime_foundation(
        capabilities=capabilities,
        providers=providers,
        now=now,
    )

    identity_repository = SQLiteIdentityRepository(authority_store)
    routine_autotask_write_enabled = configured_aot_routine_autotask_write()
    staff_internal_note_enabled = configured_aot_staff_internal_note_write()
    privileged_admin_principals = frozenset()
    if settings.release_mobile_approval_mode == "admin_approver_separated":
        from uuid import UUID
        from .mobile_release_approval import read_mobile_release_policy
        privileged_policy = read_mobile_release_policy(
            settings.release_mobile_approval_policy
        )
        if (
            privileged_policy.schema_version not in {"4.0", "4.1"}
            or privileged_policy.admin_approver_binding is None
            or privileged_policy.regular_requester_binding is None
        ):
            raise PermissionError("privileged admin separation requires V4 approval policy")
        privileged_admin_principals = frozenset({
            "person-entra-" + UUID(
                privileged_policy.admin_approver_binding[1]
            ).hex,
        })
    identity_authority = IdentityAuthorityService(
        identities=identity_repository,
        grants=SQLiteAuthorityGrantRepository(authority_store),
        approvals=approval_repository,
        contexts=authority_store,
        audit=authority_store,
        group_subject_resolver=AutotaskOwnerGroupSubjectResolver(
            reader=microsoft_directory.owner_groups,
            bindings=bindings,
        ),
        capability_matcher=GovernedProviderReadAuthorityMatcher(
            capabilities=capabilities, providers=providers,
            identities=identity_repository,
            routine_write_enabled=routine_autotask_write_enabled,
            internal_note_write_enabled=staff_internal_note_enabled,
            technician_diagnostic_read_enabled=configured_aot_technician_diagnostic_read(),
            privileged_admin_principal_ids=privileged_admin_principals,
        ),
    )
    # Mandatory standing observe policy. Authenticated AOT human staff receive
    # operational reads across approved registered providers; write pathways,
    # client isolation, source information authorization and audit are intact.
    ensure_aot_technician_read_authority(identity_authority)
    ensure_aot_routine_autotask_write_authority(
        identity_authority, enabled=routine_autotask_write_enabled,
    )
    ensure_owner_group_autotask_authority(
        identity_authority, enabled=owner_generic_enabled(),
    )
    ensure_aot_staff_internal_note_authority(
        identity_authority, enabled=staff_internal_note_enabled,
    )
    ensure_group_admin_owner_authority(
        identity_authority, enabled=group_admin_activation.enabled,
    )
    ensure_teams_message_send_authority(
        identity_authority, enabled=configured_teams_message_send(),
    )
    ensure_meter_history_read_authority(
        identity_authority,
        enabled=settings.kfs_enabled,
    )
    ensure_procurement_read_authority(
        identity_authority,
        enabled=(
            os.getenv(PROCUREMENT_WEB_READ_PROFILE_ENV, "").strip().casefold()
            == PROCUREMENT_WEB_READ_PROFILE
        ),
    )

    if autonomous_repair_deployment_activation.enabled:
        ensure_autonomous_repair_authority(identity_authority)

    if autonomous_completion_notifications_enabled:
        ensure_autonomous_completion_authority(identity_authority)


    ollama_client = OllamaStructuredJsonClient(
        transport=http_transport,
        model=settings.ollama_model,
        base_url=settings.ollama_url,
    )

    # Keep the ordinary conversation model and budget unchanged. An advanced
    # local model is an explicit deployment setting, not an external fallback.
    extended_local_model = os.getenv("JASON_EXTENDED_OLLAMA_MODEL", "").strip() or settings.ollama_model
    local_structured_client = ModelRuntimeAdapter(
        client=OllamaStructuredJsonClient(
            transport=http_transport,
            model=extended_local_model,
            base_url=settings.ollama_url,
            timeout_seconds=180.0,
            output_token_limit=4096,
            context_tokens=32768,
        ),
        schema_adapter=ollama_extended_generation_schema,
        result_adapter=validate_extended_local_result,
    )

    model_usage_ledger = None
    openai_api_key = None
    if settings.hosted_semantics_enabled or settings.hosted_conversation_enabled:
        model_usage_ledger = SQLiteUsageLedger(settings.model_usage_db)
        semantic_secret_resolver = OpenBaoSecretResolver(
            base_url=settings.openbao_url,
            role_id_path=settings.openai_openbao_role_id_path,
            secret_id_path=settings.openai_openbao_secret_id_path,
        )
        semantic_secret_values = dict(
            semantic_secret_resolver.resolve(
                "openai.semantic_intent",
                ConnectorContext(
                    correlation_id="runtime-openai-bootstrap",
                    principal_id="jason-runtime",
                    organization_id="aot",
                    client_id=None,
                    capability="conversation.reason",
                    mode="observe",
                ),
            )
        )
        try:
            openai_api_key = str(semantic_secret_values["api_key"]).strip()
            if not openai_api_key:
                raise ValueError("OpenAI API key resolved empty")
        finally:
            semantic_secret_values.clear()

    hosted_conversation_client = None
    if settings.hosted_conversation_enabled:
        if openai_api_key is None or model_usage_ledger is None:
            raise RuntimeError("hosted conversation dependencies were not composed")
        hosted_conversation_client = ModelRuntimeAdapter(
            client=OpenAIStructuredJsonClient(
                api_key=openai_api_key,
                transport=http_transport,
                model=settings.openai_conversation_model,
                usage_ledger=model_usage_ledger,
                input_cost_per_million_tokens=settings.openai_input_cost_per_million_tokens,
                cached_input_cost_per_million_tokens=settings.openai_cached_input_cost_per_million_tokens,
                output_cost_per_million_tokens=settings.openai_output_cost_per_million_tokens,
            ),
            schema_adapter=openai_structured_output_compatible_schema,
            result_adapter=openai_structured_output_restore_optional_values,
        )

    intent_resolver = None
    if not settings.dynamic_conversation_enabled:
        semantic_mapping_path = (
            Path(__file__).resolve().parents[4]
            / "config"
            / "semantic_mappings"
            / "approved.json"
        )
        semantic_mapping_registry = JsonSemanticMappingRegistryLoader(semantic_mapping_path).load()

        resource_types, selector_keys, fact_hints = _resource_language_contract(capabilities)
        action_intent_resolver = GovernedActionConversationIntentResolver(
            registry=capabilities,
            reasoner=OllamaActionIntentReasoner(ollama_client),
        )

        hosted_semantic_translator = None
        if settings.hosted_semantics_enabled:
            if openai_api_key is None or model_usage_ledger is None:
                raise RuntimeError("hosted semantic dependencies were not composed")
            hosted_semantic_translator = OpenAISemanticIntentTranslator(
                api_key=openai_api_key,
                transport=http_transport,
                model=settings.openai_semantic_model,
                usage_ledger=model_usage_ledger,
                input_cost_per_million_tokens=settings.openai_input_cost_per_million_tokens,
                cached_input_cost_per_million_tokens=settings.openai_cached_input_cost_per_million_tokens,
                output_cost_per_million_tokens=settings.openai_output_cost_per_million_tokens,
            )

        resource_intent_resolver = GovernedResourceConversationIntentResolver(
            interpreter=GroundedSemanticResourceInquiryInterpreter(
                contracts=_deterministic_resource_contracts(capabilities),
                fallback=ReasonedResourceInquiryInterpreter(
                    reasoner=OllamaResourceInquiryReasoner(
                        ollama_client,
                        resource_types=resource_types,
                        selector_keys=selector_keys,
                        fact_hints=fact_hints,
                    ),
                    fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
                    fact_resolver=DEFAULT_SEMANTIC_FACT_RESOLVER,
                ),
                fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
                semantic_intent_translator=hosted_semantic_translator,
                semantic_fact_reasoner=OllamaSemanticFactReasoner(
                    ollama_client,
                    fact_resolver=DEFAULT_SEMANTIC_FACT_RESOLVER,
                ),
                fact_resolver=DEFAULT_SEMANTIC_FACT_RESOLVER,
            ),
            planner=GovernedResourceInquiryPlanner(
                registry=capabilities,
                reasoner=MetadataResourceCapabilityReasoner(
                    semantic_mapping_registry=semantic_mapping_registry,
                ),
                semantic_mapping_registry=semantic_mapping_registry,
            ),
        )
        governed_resource_intent_resolver = GovernedSemanticCoverageIntentResolver(
            delegate=resource_intent_resolver,
            capabilities=capabilities,
            fact_resolver=DEFAULT_SEMANTIC_FACT_RESOLVER,
            semantic_mapping_registry=semantic_mapping_registry,
        )
        intent_resolver = ChainedConversationIntentResolver(
            resolvers=(governed_resource_intent_resolver, action_intent_resolver)
        )

    orchestration_events = SQLiteOrchestrationEventStore(settings.orchestration_events_db)
    openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.openbao_role_id_path,
        secret_id_path=settings.openbao_secret_id_path,
    )
    datto = DattoRmmConnector(
        secrets=openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    datto_edr_openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.datto_edr_openbao_role_id_path,
        secret_id_path=settings.datto_edr_openbao_secret_id_path,
    )
    datto_edr = DattoEdrConnector(
        secrets=datto_edr_openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    datto_invoker = GovernedConnectorCapabilityInvoker(
        connectors={
            DATTO_RMM_PROVIDER: datto,
            DATTO_EDR_PROVIDER: datto_edr,
        },
        provider_capability_map={
            (DATTO_RMM_PROVIDER, ENDPOINT_DEVICE_SEARCH): "datto_rmm.device.search",
            (DATTO_RMM_PROVIDER, ENDPOINT_DEVICE_READ): "datto_rmm.device.get",
            (DATTO_RMM_PROVIDER, ENDPOINT_ALERT_SEARCH): "datto_rmm.device.alerts.open",
            (DATTO_RMM_PROVIDER, ENDPOINT_ALERT_HISTORY_SEARCH): "datto_rmm.device.alerts.resolved",
            (DATTO_RMM_PROVIDER, ENDPOINT_AUDIT_READ): "datto_rmm.device.audit.get",
            (DATTO_RMM_PROVIDER, ENDPOINT_SOFTWARE_SEARCH): "datto_rmm.device.software.list",
            (DATTO_RMM_PROVIDER, ENDPOINT_PATCH_SEARCH): "datto_rmm.device.patches.list",
            (DATTO_RMM_PROVIDER, MANAGEMENT_ALERT_SEARCH): "datto_rmm.account.alerts.open",
            (DATTO_RMM_PROVIDER, MANAGEMENT_SITE_SEARCH): "datto_rmm.site.search",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_STATUS_READ): "datto_edr.endpoint.status.read",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_DETECTION_SEARCH): "datto_edr.alert.search",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_DETECTION_READ): "datto_edr.alert.read",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_POLICY_READ): "datto_edr.policy.search",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_SCAN_HISTORY_SEARCH): "datto_edr.scan_history.search",
            (DATTO_EDR_PROVIDER, ENDPOINT_SECURITY_QUARANTINE_SEARCH): "datto_edr.quarantine.search",
        },
    )
    ticket_attention_relay = TicketAttentionRelay()
    # Share the exact authorized mailbox connector only inside the auxiliary process.
    finance_mail = []
    provider_read_invoker = build_provider_read_invoker(
        on_mailbox_ready=finance_mail.append if maintenance_profile == "auxiliary" else None,
        secrets=openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        # Source reads must share the SAME authenticated, authority-bound
        # Microsoft/Jason resolver as the other governed runtime paths.
        # A new environment-derived resolver can lose requester identity
        # and turn all Autotask reads into service-only denials.
        bindings=source_authorization_bindings,
    )
    constant_contact_read_invoker = (
        build_constant_contact_read_invoker(
            openbao_url=settings.openbao_url,
            role_id_path=settings.constant_contact_openbao_role_id_path,
            secret_id_path=settings.constant_contact_openbao_secret_id_path,
            oauth_db=settings.constant_contact_oauth_db,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
            bindings=source_authorization_bindings,
        )
        if constant_contact_activation.enabled
        else None
    )
    constant_contact_import_invoker = (
        build_constant_contact_import_invoker(
            openbao_url=settings.openbao_url,
            role_id_path=settings.constant_contact_openbao_role_id_path,
            secret_id_path=settings.constant_contact_openbao_secret_id_path,
            oauth_db=settings.constant_contact_oauth_db,
            work_db=settings.constant_contact_import_work_db,
            claims_db=settings.constant_contact_import_claims_db,
            account_binding_path=settings.constant_contact_account_binding_path,
            transport=http_transport,
            bindings=source_authorization_bindings,
            universal_handler=lambda: universal_approval_handler,
        )
        if constant_contact_import_activation.enabled
        else None
    )
    quickbooks_read_invoker = (
        build_quickbooks_read_invoker(
            openbao_url=settings.openbao_url,
            role_id_path=settings.quickbooks_openbao_role_id_path,
            secret_id_path=settings.quickbooks_openbao_secret_id_path,
            oauth_db=settings.quickbooks_oauth_db,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
            bindings=source_authorization_bindings,
            environment=quickbooks_activation.environment or "sandbox",
        )
        if quickbooks_activation.enabled
        else None
    )
    # Dormant unless the separately authorized exact AOT pilot profile is active.
    # Existing Microsoft directory identity and ticket/core composition stay intact.
    microsoft_group_admin_invoker = (
        build_microsoft_group_admin_openbao_invoker(
            boundaries=SQLiteClientBoundaryRepository(microsoft_directory.store),
            openbao_url=settings.openbao_url,
            read_role_id_path=Path("/run/jason-secrets/openbao/microsoft-group-read/role_id"),
            read_secret_id_path=Path("/run/jason-secrets/openbao/microsoft-group-read/secret_id"),
            write_role_id_path=Path("/run/jason-secrets/openbao/microsoft-group-write/role_id"),
            write_secret_id_path=Path("/run/jason-secrets/openbao/microsoft-group-write/secret_id"),
            transport=http_transport,
            entitlement=None,  # exact active Owner/AOT pilot policy, never broad default
            audit=ConnectorEventAudit(orchestration_events),
        )
        if group_admin_activation.enabled
        else None
    )
    sharepoint_read_invoker = (
        build_sharepoint_read_invoker(
            boundary_db=sharepoint_boundary_db,
            state_db=sharepoint_state_db,
            openbao_url=settings.openbao_url,
            role_id_path=sharepoint_role_id,
            secret_id_path=sharepoint_secret_id,
            tenant_id=sharepoint_tenant,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
            approved_owner_ids=frozenset(approval_owner_identities()),
            original_identity_bindings=source_authorization_bindings,
            approved_duplicate_workloads=duplicate_workloads,
            approved_duplicate_site_ids=validation_sites,
            validation_scope_current=validation_scope_current,
        )
        if sharepoint_active else None
    )
    ticket_create_invoker = build_autotask_ticket_create_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
        ticket_attention=ticket_attention_relay.notify,
    )
    internal_note_invoker = build_autotask_internal_note_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    managed_note_update_invoker = build_autotask_managed_note_update_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    client_notification_invoker = build_autotask_client_notification_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    ticket_update_invoker = build_autotask_ticket_update_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
        ticket_attention=ticket_attention_relay.notify,
    )
    procurement_invoker = build_autotask_procurement_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    company_classification_invoker = build_company_classification_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport, audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    company_outbound_optin_invoker = build_autotask_company_outbound_opt_in_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    company_udf_admin_invoker = build_autotask_company_udf_admin_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    ticket_attachment_invoker = build_autotask_ticket_attachment_invoker(
        openbao_url=settings.openbao_url,
        role_id_path=settings.autotask_write_openbao_role_id_path,
        secret_id_path=settings.autotask_write_openbao_secret_id_path,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        bindings=source_authorization_bindings,
    )
    datto_component_execution_invoker = (
        build_datto_component_execution_invoker(
            openbao_url=settings.openbao_url,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
        )
    )
    datto_powershell_read_invoker = build_datto_powershell_read_invoker(
        openbao_url=settings.openbao_url,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    datto_alert_resolution_invoker = build_datto_alert_resolution_invoker(
        openbao_url=settings.openbao_url,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    site_variable_invoker = build_site_variable_invoker(
        openbao_url=settings.openbao_url,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    system_registry_invoker = GovernedSystemRegistryCapabilityInvoker(
        registry=load_production_system_registry()
    )

    resolution_memory_store = SQLiteResolutionMemoryStore(
        str(settings.resolution_memory_db)
    )
    resolution_memory_service = ResolutionMemoryService(
        store=resolution_memory_store
    )
    resolution_memory_service.initialize()
    resolution_memory_invoker = GovernedResolutionMemoryCapabilityInvoker(
        service=resolution_memory_service
    )

    reflection_db = settings.reflection_db or settings.orchestration_events_db.with_name(
        "reflection.sqlite3"
    )
    reflection_store = SQLiteReflectionStore(reflection_db)
    reflection_service = ReflectionService(reflection_store)
    reflection_invoker = GovernedReflectionCapabilityInvoker(
        service=reflection_service
    )

    kfs_openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.kfs_openbao_role_id_path,
        secret_id_path=settings.kfs_openbao_secret_id_path,
    )
    kfs = KyoceraKfsConnector(
        secrets=kfs_openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    kfs_history_invoker = GovernedKfsMeterHistoryInvoker(
        store=KfsMeterHistoryStore(
            host=settings.kfs_history_host,
            port=settings.kfs_history_port,
            database=settings.kfs_history_database,
            user=settings.kfs_history_user,
            password_file=settings.kfs_history_password_file,
        )
    )
    kfs_invoker = GovernedConnectorCapabilityInvoker(
        connectors={KYOCERA_KFS_PROVIDER: kfs},
        provider_capability_map={
            (KYOCERA_KFS_PROVIDER, PRINT_DEVICE_SEARCH): "kyocera_kfs.device.search",
            (KYOCERA_KFS_PROVIDER, PRINT_DEVICE_READ): "kyocera_kfs.device.get",
            (KYOCERA_KFS_PROVIDER, PRINT_METER_READ): "kyocera_kfs.meters.get",
            (KYOCERA_KFS_PROVIDER, PRINT_SUPPLIES_READ): "kyocera_kfs.supplies.get",
            (KYOCERA_KFS_PROVIDER, PRINT_ALERT_SEARCH): "kyocera_kfs.alerts.list",
        },
    )

    provider_boundary_store = SQLiteClientBoundaryStore(microsoft_boundary_db)
    provider_boundaries = SQLiteClientBoundaryRepository(provider_boundary_store)
    datto_edr_scan_invoker = build_datto_edr_scan_invoker(
        openbao_url=settings.openbao_url,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        boundaries=provider_boundaries,
    )
    it_glue_msa_verifier = (
        current_msa_write_gate_from_environment(
            openbao_url=settings.openbao_url,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
            boundaries=provider_boundaries,
        )
        if it_glue_write_activation.enabled
        else None
    )
    it_glue_write_invoker = (
        build_it_glue_write_invoker(
            openbao_url=settings.openbao_url,
            transport=http_transport,
            audit=ConnectorEventAudit(orchestration_events),
            bindings=source_authorization_bindings,
            boundaries=provider_boundaries,
            msa_verifier=it_glue_msa_verifier,
        )
        if it_glue_write_activation.enabled
        else None
    )
    if settings.backup_net_access_profile == "full_access":
        backup_net_role_id_path = (
            settings.backup_net_full_access_openbao_role_id_path
        )
        backup_net_secret_id_path = (
            settings.backup_net_full_access_openbao_secret_id_path
        )
        backup_net_logical_secret = BACKUP_NET_FULL_ACCESS_SECRET
    else:
        backup_net_role_id_path = settings.backup_net_openbao_role_id_path
        backup_net_secret_id_path = settings.backup_net_openbao_secret_id_path
        backup_net_logical_secret = BACKUP_NET_READONLY_SECRET
    backup_net_openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=backup_net_role_id_path,
        secret_id_path=backup_net_secret_id_path,
    )
    backup_net = BackupNetConnector(
        secrets=backup_net_openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        boundaries=provider_boundaries,
        logical_secret=backup_net_logical_secret,
    )
    backup_net_invoker = GovernedConnectorCapabilityInvoker(
        connectors={BACKUP_NET_PROVIDER: backup_net},
        provider_capability_map={
            (BACKUP_NET_PROVIDER, BACKUP_ENDPOINT_ASSET_SEARCH): "backup_net.endpoint_asset.search",
            (BACKUP_NET_PROVIDER, BACKUP_ENDPOINT_ASSET_READ): "backup_net.endpoint_asset.read",
            (BACKUP_NET_PROVIDER, BACKUP_ENDPOINT_BACKUP_SEARCH): "backup_net.backup.search",
            (BACKUP_NET_PROVIDER, BACKUP_BACKUPIQ_ALERT_SEARCH): "backup_net.backupiq_alert.search",
        },
    )

    dnsfilter_openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.dnsfilter_openbao_role_id_path,
        secret_id_path=settings.dnsfilter_openbao_secret_id_path,
    )
    dnsfilter = DnsFilterConnector(
        secrets=dnsfilter_openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
        boundaries=provider_boundaries,
    )
    dnsfilter_invoker = GovernedConnectorCapabilityInvoker(
        connectors={DNSFILTER_PROVIDER: dnsfilter},
        provider_capability_map={
            (DNSFILTER_PROVIDER, DNS_PROTECTION_ORGANIZATION_READ): "dnsfilter.organization.read",
            (DNSFILTER_PROVIDER, DNS_PROTECTION_SITE_SEARCH): "dnsfilter.network.search",
            (DNSFILTER_PROVIDER, DNS_PROTECTION_POLICY_SEARCH): "dnsfilter.policy.search",
            (DNSFILTER_PROVIDER, DNS_PROTECTION_AGENT_SEARCH): "dnsfilter.user_agent.search",
            (DNSFILTER_PROVIDER, DNS_PROTECTION_AGENT_COUNTS_READ): "dnsfilter.user_agent.counts",
        },
    )

    darkwebid_openbao = OpenBaoSecretResolver(
        base_url=settings.openbao_url,
        role_id_path=settings.darkwebid_openbao_role_id_path,
        secret_id_path=settings.darkwebid_openbao_secret_id_path,
    )
    darkwebid = DarkWebIdConnector(
        secrets=darkwebid_openbao,
        transport=http_transport,
        audit=ConnectorEventAudit(orchestration_events),
    )
    darkwebid_invoker = GovernedConnectorCapabilityInvoker(
        connectors={DARKWEBID_PROVIDER: darkwebid},
        provider_capability_map={
            (DARKWEBID_PROVIDER, CREDENTIAL_EXPOSURE_ORGANIZATION_SEARCH): "darkwebid.organization.search",
            (DARKWEBID_PROVIDER, CREDENTIAL_EXPOSURE_ORGANIZATION_READ): "darkwebid.organization.read",
        },
    )

    dnsfilter_mcp_oauth = DnsFilterMcpOAuthStore(
        settings.dnsfilter_mcp_oauth_db
    )
    dnsfilter_mcp = DnsFilterMcpConnector(
        oauth_store=dnsfilter_mcp_oauth,
        audit=ConnectorEventAudit(orchestration_events),
        boundaries=provider_boundaries,
    )
    dnsfilter_mcp_invoker = GovernedConnectorCapabilityInvoker(
        connectors={DNSFILTER_MCP_PROVIDER: dnsfilter_mcp},
        provider_capability_map={
            (DNSFILTER_MCP_PROVIDER, DNS_INVESTIGATION_QUERY_SEARCH): "dnsfilter_mcp.query_logs.search",
            (DNSFILTER_MCP_PROVIDER, DNS_INVESTIGATION_QUERY_EXPLAIN): "dnsfilter_mcp.query_decision.explain",
            (DNSFILTER_MCP_PROVIDER, DNS_INVESTIGATION_BLOCKED_TRAFFIC_SEARCH): "dnsfilter_mcp.blocked_traffic.search",
            (DNSFILTER_MCP_PROVIDER, DNS_INVESTIGATION_ANOMALY_SEARCH): "dnsfilter_mcp.traffic_anomalies.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_AGENT_STALE_SEARCH): "dnsfilter_mcp.stale_agents.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_AGENT_VERSION_REPORT): "dnsfilter_mcp.agent_version.report",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_AGENT_DUPLICATE_SEARCH): "dnsfilter_mcp.duplicate_agents.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_SITE_DRIFT_SEARCH): "dnsfilter_mcp.site_policy_drift.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_POLICY_CATEGORY_SEARCH): "dnsfilter_mcp.policy_category.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_UNBLOCK_REQUEST_SEARCH): "dnsfilter_mcp.unblock_requests.search",
            (DNSFILTER_MCP_PROVIDER, DNS_PROTECTION_UNBLOCK_REQUEST_COUNT_READ): "dnsfilter_mcp.unblock_requests.count",
        },
    )
    dnsfilter_mcp_mutation_invoker = None
    if dnsfilter_mutation_activation.enabled:
        dnsfilter_mcp_mutation_invoker = build_dnsfilter_mcp_mutation_invoker(
            oauth_store=dnsfilter_mcp_oauth,
            audit=ConnectorEventAudit(orchestration_events),
            boundaries=provider_boundaries,
        )

    email_secret_broker = Cap007OpenBaoSecretBroker.build(
        base_url=settings.openbao_url,
        role_id_path=settings.ses_openbao_role_id_path,
        secret_id_path=settings.ses_openbao_secret_id_path,
    )
    email_invoker = GovernedEmailSendInvoker(
        secrets=email_secret_broker,
        transport=AwsSesTransport(config=AwsSesConfig(region_name=settings.ses_region)),
        policy=EmailSendPolicy(
            default_sender=settings.ses_default_sender,
            allowed_senders=(settings.ses_default_sender,),
            allow_bcc=False,
            max_recipients=25,
        ),
        audit=Cap007EventAudit(orchestration_events),
    )

    autonomous_repair_deployment_invoker = (
        build_autonomous_repair_deployment_invoker()
        if autonomous_repair_deployment_activation.enabled
        else None
    )
    autonomous_completion_invoker = (
        build_autonomous_completion_invoker(bindings=bindings)
        if autonomous_completion_notifications_enabled
        else None
    )

    invokers = CapabilityInvokerRegistry()
    if aws_read_admission is not None:
        from .aws_read_activation import register_aws_read_runtime
        register_aws_read_runtime(admission=aws_read_admission, maintenance_profile=maintenance_profile,
            capabilities=capabilities, providers=providers, invokers=invokers,
            authority_store=authority_store, now=now, openbao_url=settings.openbao_url)
    invokers.register(ENDPOINT_DEVICE_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_DEVICE_READ, datto_invoker)
    invokers.register(ENDPOINT_ALERT_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_ALERT_HISTORY_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_AUDIT_READ, datto_invoker)
    invokers.register(ENDPOINT_SOFTWARE_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_PATCH_SEARCH, datto_invoker)
    invokers.register(MANAGEMENT_ALERT_SEARCH, datto_invoker)
    invokers.register(MANAGEMENT_SITE_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_STATUS_READ, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_DETECTION_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_DETECTION_READ, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_POLICY_READ, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_SCAN_HISTORY_SEARCH, datto_invoker)
    invokers.register(ENDPOINT_SECURITY_QUARANTINE_SEARCH, datto_invoker)
    register_provider_read_invokers(
        invokers=invokers,
        invoker=provider_read_invoker,
    )
    if it_glue_write_invoker is not None:
        register_it_glue_write_invoker(
            invokers=invokers, invoker=it_glue_write_invoker,
        )
    if constant_contact_read_invoker is not None:
        register_constant_contact_read_invokers(
            invokers=invokers,
            invoker=constant_contact_read_invoker,
        )
    if constant_contact_import_invoker is not None:
        register_constant_contact_import_invoker(
            invokers=invokers, invoker=constant_contact_import_invoker,
        )
    if quickbooks_read_invoker is not None:
        register_quickbooks_read_invokers(
            invokers=invokers,
            invoker=quickbooks_read_invoker,
        )
    if microsoft_group_admin_invoker is not None:
        register_microsoft_group_admin_invoker(
            invokers=invokers,
            invoker=microsoft_group_admin_invoker,
        )
    if sharepoint_read_invoker is not None:
        register_sharepoint_read_invokers(
            invokers=invokers,
            invoker=sharepoint_read_invoker,
        )
    register_autotask_ticket_create_invoker(
        invokers=invokers,
        invoker=ticket_create_invoker,
    )
    register_autotask_internal_note_invoker(
        invokers=invokers,
        invoker=internal_note_invoker,
    )
    register_autotask_managed_note_update_invoker(
        invokers=invokers,
        invoker=managed_note_update_invoker,
    )
    register_autotask_client_notification_invoker(
        invokers=invokers,
        invoker=client_notification_invoker,
    )
    register_autotask_ticket_update_invoker(
        invokers=invokers,
        invoker=ticket_update_invoker,
    )
    register_autotask_procurement_invoker(
        invokers=invokers,
        invoker=procurement_invoker,
    )
    register_company_classification_invoker(
        invokers=invokers, invoker=company_classification_invoker,
    )
    register_autotask_company_outbound_opt_in_invoker(
        invokers=invokers,
        invoker=company_outbound_optin_invoker,
    )
    register_autotask_company_udf_admin_invoker(
        invokers=invokers,
        invoker=company_udf_admin_invoker,
    )
    register_autotask_ticket_attachment_invoker(
        invokers=invokers,
        invoker=ticket_attachment_invoker,
    )
    register_datto_component_execution_invoker(
        invokers=invokers,
        invoker=datto_component_execution_invoker,
    )
    register_datto_powershell_read_invoker(
        invokers=invokers,
        invoker=datto_powershell_read_invoker,
    )
    invokers.register(TEAMS_MESSAGE_SEND, build_teams_message_send_invoker())
    pm_v2_invoker = build_pm_v2_runtime_invoker()
    invokers.register(PM_V2_STATUS, pm_v2_invoker)
    invokers.register(PM_V2_CONTROL, pm_v2_invoker)
    invokers.register(
        PROCUREMENT_WEB_PRODUCT_READ,
        build_procurement_web_read_invoker(),
    )
    register_datto_alert_resolution_invoker(
        invokers=invokers,
        invoker=datto_alert_resolution_invoker,
    )
    register_datto_edr_scan_invoker(
        invokers=invokers,
        invoker=datto_edr_scan_invoker,
    )
    register_site_variable_invokers(
        invokers=invokers,
        invoker=site_variable_invoker,
    )
    invokers.register(SYSTEM_REGISTRY_SEARCH, system_registry_invoker)
    invokers.register(SYSTEM_REGISTRY_READ, system_registry_invoker)
    invokers.register(SYSTEM_REGISTRY_TRACE, system_registry_invoker)
    invokers.register(RESOLUTION_MEMORY_SEARCH, resolution_memory_invoker)
    invokers.register(RESOLUTION_MEMORY_READ, resolution_memory_invoker)
    invokers.register(RESOLUTION_MEMORY_SUMMARY, resolution_memory_invoker)
    invokers.register(REFLECTION_SUMMARY, reflection_invoker)
    invokers.register(REFLECTION_CANDIDATE_SEARCH, reflection_invoker)
    invokers.register(REFLECTION_CANDIDATE_READ, reflection_invoker)
    invokers.register(REFLECTION_CORRECTION_RECORD, reflection_invoker)
    invokers.register(REFLECTION_CANDIDATE_REVIEW, reflection_invoker)
    invokers.register(PRINT_DEVICE_SEARCH, kfs_invoker)
    invokers.register(PRINT_DEVICE_READ, kfs_invoker)
    invokers.register(PRINT_METER_READ, kfs_invoker)
    invokers.register(PRINT_METER_HISTORY_SEARCH, kfs_history_invoker)
    invokers.register(PRINT_METER_USAGE_READ, kfs_history_invoker)
    invokers.register(PRINT_METER_USAGE_SEARCH, kfs_history_invoker)
    invokers.register(PRINT_FLEET_USAGE_RANK, kfs_history_invoker)
    invokers.register(PRINT_SUPPLIES_READ, kfs_invoker)
    invokers.register(PRINT_ALERT_SEARCH, kfs_invoker)
    invokers.register(BACKUP_ENDPOINT_ASSET_SEARCH, backup_net_invoker)
    invokers.register(BACKUP_ENDPOINT_ASSET_READ, backup_net_invoker)
    invokers.register(BACKUP_ENDPOINT_BACKUP_SEARCH, backup_net_invoker)
    invokers.register(BACKUP_BACKUPIQ_ALERT_SEARCH, backup_net_invoker)
    invokers.register(DNS_PROTECTION_ORGANIZATION_READ, dnsfilter_invoker)
    invokers.register(DNS_PROTECTION_SITE_SEARCH, dnsfilter_invoker)
    invokers.register(DNS_PROTECTION_POLICY_SEARCH, dnsfilter_invoker)
    invokers.register(DNS_PROTECTION_AGENT_SEARCH, dnsfilter_invoker)
    invokers.register(DNS_PROTECTION_AGENT_COUNTS_READ, dnsfilter_invoker)
    invokers.register(CREDENTIAL_EXPOSURE_ORGANIZATION_SEARCH, darkwebid_invoker)
    invokers.register(CREDENTIAL_EXPOSURE_ORGANIZATION_READ, darkwebid_invoker)
    invokers.register(DNS_INVESTIGATION_QUERY_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_INVESTIGATION_QUERY_EXPLAIN, dnsfilter_mcp_invoker)
    invokers.register(DNS_INVESTIGATION_BLOCKED_TRAFFIC_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_INVESTIGATION_ANOMALY_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_AGENT_STALE_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_AGENT_VERSION_REPORT, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_AGENT_DUPLICATE_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_SITE_DRIFT_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_POLICY_CATEGORY_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_UNBLOCK_REQUEST_SEARCH, dnsfilter_mcp_invoker)
    invokers.register(DNS_PROTECTION_UNBLOCK_REQUEST_COUNT_READ, dnsfilter_mcp_invoker)
    if dnsfilter_mcp_mutation_invoker is not None:
        register_dnsfilter_mcp_mutation_invokers(
            invokers=invokers,
            invoker=dnsfilter_mcp_mutation_invoker,
            capability_names=dnsfilter_mutation_activation.capability_names,
        )
    if autonomous_repair_deployment_invoker is not None:
        register_autonomous_repair_deployment_invokers(
            invokers=invokers,
            invoker=autonomous_repair_deployment_invoker,
        )
    if autonomous_completion_invoker is not None:
        register_autonomous_completion_invoker(
            invokers=invokers,
            invoker=autonomous_completion_invoker,
        )
    invokers.register(EMAIL_CAPABILITY_NAME, email_invoker)

    policy = ExecutionPolicyEngine(cost_estimator=CostEstimator(InMemoryPricingRegistry()))
    resolution = GovernedCapabilityResolutionEngine(
        capabilities=capabilities,
        providers=providers,
        policy=policy,
    )
    governed_execution_ledger = SQLiteGovernedExecutionLedger(str(settings.governed_execution_db))
    governed_execution_ledger.initialize()
    reflection_audit = ReflectionCollectingAuditSink(
        delegate=orchestration_events,
        service=reflection_service,
    )
    orchestrator = CentralOrchestrator(
        resolution=resolution,
        invoker=invokers,
        audit=reflection_audit,
        authority_context=JKD001OrchestrationContextEnforcer(context_validator),
        require_authority_context=True,
        governed_execution_ledger=governed_execution_ledger,
    )

    if maintenance_profile == "ticket_worker":
        # Stage C component seam: build only the existing governed Ticket Core
        # worker. Do NOT create the HTTP ingress/replay/continuation, Teams
        # approval services, client-question HTTP flow, PM release watchers,
        # procurement mailboxes, or auxiliary processes in this worker child.
        # Its provider/orchestrator dependencies above remain governed and
        # must be isolated separately before any production C cutover.
        if not settings.autonomy_worker_enabled:
            raise RuntimeError("TICKET_CORE_WORKER_PROFILE_DISABLED")
        worker_completion_notifier = build_autonomous_completion_notifier(
            enabled=autonomous_completion_notifications_enabled,
            identity_authority=identity_authority,
            capabilities=capabilities,
            approvals=approval_repository,
            execution_ledger=governed_execution_ledger,
            orchestrator=orchestrator,
            promotion_db=settings.autonomy_promotion_db,
        )
        worker_maintenance = build_autonomy_worker_maintenance(
            enabled=True,
            identity_authority=identity_authority,
            capabilities=capabilities,
            approvals=approval_repository,
            execution_ledger=governed_execution_ledger,
            orchestrator=orchestrator,
            work_db=settings.autonomy_worker_db,
            promotion_db=settings.autonomy_promotion_db,
            targeted_wake_db=settings.autonomy_targeted_wake_db,
            owned_autotask_resource_ids=settings.autonomy_owned_autotask_resource_ids,
            max_active_work_items=settings.autonomy_max_active_work_items,
            interval_seconds=settings.autonomy_worker_interval_seconds,
            targeted_wake_retry_seconds=settings.autonomy_targeted_wake_retry_seconds,
            audit=reflection_audit,
            completion_notifier=worker_completion_notifier,
            registered_policy_path=settings.registered_json_shadow_policy,
            registered_registry_path=settings.registered_json_shadow_registry,
        )
        ticket_attention_relay.bind(worker_maintenance)
        return TicketWorkerComponentRuntime(maintenance=worker_maintenance)

    resource_response_renderer = GovernedTeamsResourceResponseRenderer(
        interpreter=GovernedResourceEvidenceInterpreter(
            reasoner=OllamaResourceEvidenceReasoner(
                ollama_client,
                fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
            ),
            fact_vocabulary=DEFAULT_CANONICAL_FACT_VOCABULARY,
        )
    )
    response_renderer = GovernedTeamsConversationResponseRenderer(
        resource_renderer=resource_response_renderer
    )
    return_transport = OpenClawReturnPathTransport()
    continuation_store = SQLiteTeamsConversationContinuationStore(
        settings.continuation_db,
        ttl_seconds=1200,
    )
    # Normal startup composes real authenticated/durable ports when explicitly
    # activated. Activation never creates approver or requester authority grants.
    from .universal_teams_approval import build_universal_teams_approval_runtime
    trusted_keys = FileBackedTrustedKeyRegistry(settings.trusted_keys_registry)
    teams_authenticator = trusted_keys.build_authenticator()
    workflow_configuration = select_teams_workflow_source(
        os.getenv('JASON_TEAMS_WORKFLOW_POLICY_PATH', ''))
    if workflow_configuration is not None:
        workflow_configuration.load()  # explicit invalid configuration fails closed
    if universal_approval_handler is None:
        universal_approval_handler = build_universal_teams_approval_runtime(
            mode=settings.universal_approval_mode,
            database_path=settings.universal_approval_db,
            policy_path=settings.universal_approval_policy,
            bindings=durable_bindings,
            identities=SQLiteIdentityRepository(authority_store),
            grants=SQLiteAuthorityGrantRepository(authority_store),
            formal_approvals=approval_repository,
            authority=identity_authority,
            authenticator=teams_authenticator,
            allowed_machine_identities=settings.allowed_machine_identities,
            orchestrator=orchestrator,
            governed_execution_ledger=governed_execution_ledger,
            capabilities=capabilities,
        )
    workflow_approval_routes = dict(teams_workflow_approval_handlers or {})
    duplicate_checker = None
    document_validation_checker = None
    if (document_duplicate_required or validation_sites) and sharepoint_active and duplicate_workloads:
        try:
            # Reuse the already installed site switches and the existing
            # service identity. Do not grant provider or authority access.
            import sqlite3
            with sqlite3.connect(sharepoint_state_db.as_uri() + "?mode=ro", uri=True) as db:
                site_tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                    "('sharepoint_sites','sharepoint_site_audit','sharepoint_discovery_runs')")}
            if site_tables != {"sharepoint_sites", "sharepoint_site_audit", "sharepoint_discovery_runs"}:
                raise ValueError("existing SharePoint site registry incomplete")
            from connectors.microsoft_graph.site_access_registry import SharePointSiteAccess
            from .autonomy_shadow_runtime import GovernedAutonomyReadPort
            from .sharepoint_duplicate_check import GovernedSharePointDuplicateCheck
            from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
            service = finance_effective_policy["service_identity"]
            duplicate_requests = AutonomousRequestFactory(
                principal=AutonomousPrincipal(principal_id=service["subject_id"], organization_id="aot"),
                authority=identity_authority, capabilities=capabilities, approvals=approval_repository,
                execution_ledger=governed_execution_ledger, promotion_store=None)
            duplicate_reads = GovernedAutonomyReadPort(
                request_factory=duplicate_requests, orchestrator=orchestrator, client_id=None,
                policy_id="aot-document-duplicate-check-v1")
            cfg = finance_effective_policy["document_duplicate_check"]
            checker = GovernedSharePointDuplicateCheck(
                registry=SharePointSiteAccess(str(sharepoint_state_db), tenant_id=sharepoint_tenant),
                reads=duplicate_reads, max_discovery_age_seconds=cfg["max_discovery_age_seconds"],
                max_items=cfg["max_items"], max_depth=cfg["max_depth"],
                approved_site_ids=validation_sites,
                validation_scope_current=validation_scope_current,
                attachment_reads=GovernedAutonomyReadPort(
                    request_factory=duplicate_requests, orchestrator=orchestrator,
                    client_id=service["client_id"], policy_id="aot-financial-document-discovery-read-v1")
                if validation_sites else None)
            if validation_sites:
                document_validation_checker = checker
            else:
                duplicate_checker = checker
        except (OSError, ValueError, KeyError, TypeError, PermissionError, sqlite3.Error):
            import logging
            logging.getLogger(__name__).error("SharePoint duplicate check is required but unavailable")

    vendor_approval_service = None
    if (finance_effective_policy is not None
            and finance_effective_policy.get("enabled") is True
            and finance_effective_policy.get("vendor_review", {}).get("enabled") is True
            and workflow_configuration is not None and universal_approval_handler is not None
            and settings.universal_approval_mode == "enforced"):
        from .financial_vendor_review import CAPABILITY as VENDOR_REVIEW_CAPABILITY, PREFIX as VENDOR_REVIEW_PREFIX
        from .financial_vendor_review import RecipientApprovalAuthority
        from .teams_communication_service import ExistingTeamsApprovalReceiptHandler
        from .universal_teams_approval import SignedTeamsApprovalEvidenceVerifier
        if VENDOR_REVIEW_PREFIX in workflow_approval_routes:
            raise ValueError("duplicate reserved vendor approval route")
        try:
            shared_requests = universal_approval_handler.service.teams_flow.approval_service.repository
            if not all(callable(getattr(shared_requests, method, None)) for method in
                       ("get", "put", "list_all", "transition_pending", "accepted_decision")):
                raise ValueError("canonical approval repository unavailable")
            vendor_approval_service = ApprovalRequestService(
                repository=shared_requests,
                authority=RecipientApprovalAuthority(SQLiteIdentityRepository(authority_store)))
            workflow_approval_routes[VENDOR_REVIEW_PREFIX] = ExistingTeamsApprovalReceiptHandler(
                bindings=durable_bindings, identities=SQLiteIdentityRepository(authority_store),
                approval_service=vendor_approval_service,
                allowed_capabilities=frozenset({VENDOR_REVIEW_CAPABILITY}),
                approval_prefix=VENDOR_REVIEW_PREFIX,
                signed_verifier=SignedTeamsApprovalEvidenceVerifier(
                    authenticator=teams_authenticator,
                    allowed_machine_identities=settings.allowed_machine_identities,
                    allowed_approval_prefixes=(VENDOR_REVIEW_PREFIX,),
                    allowed_selection_keys=frozenset({"card_challenge"})))
        except (AttributeError, ValueError, TypeError):
            vendor_approval_service = None
            import logging
            logging.getLogger(__name__).error("Vendor confirmation requires the existing approval repository")
    native_invoker = None
    if native_approval_boundary is not None:
        # This is an internal composition port for a separately reviewed,
        # installed native consumer. Configuration or request fields alone
        # must not create the port or authority.
        from .native_approval_boundary import NativeApprovalBoundary
        if (not isinstance(native_approval_boundary, NativeApprovalBoundary)
                or universal_approval_handler is None
                or settings.universal_approval_mode != "enforced"):
            raise PermissionError("native approval requires the canonical enforced approval service")
    if universal_approval_handler is not None and settings.universal_approval_mode == "enforced":
        from dataclasses import replace as replace_dataclass
        from .universal_plan_issuance import UniversalPlanIssuer, ExistingTeamsApprovalDelivery
        from .universal_teams_approval import UniversalApprovalPolicyFile
        from orchestrator.ticket_work_claim_store import TicketWorkClaimStore
        from .ticket_work_closeout import TicketWorkCloseout
        universal_approval_handler.plan_runner.ticket_closeout = TicketWorkCloseout(
            claims=TicketWorkClaimStore(settings.ticket_work_claims_path),
            resolutions=resolution_memory_service, requests=universal_approval_handler.requests,
            execution_ledger=governed_execution_ledger)
        if native_approval_boundary is not None:
            from .owner_objective_capabilities import register_native_objective_actions, ObjectiveRootInvoker
            register_native_objective_actions(capabilities=capabilities, providers=providers,
                now=now, contracts=native_approval_boundary.contracts)
            native_invoker = ObjectiveRootInvoker(lambda: universal_approval_handler,
                native_approval_boundary.client, governed_execution_ledger, native_registry=capabilities)
            for name, _ in native_approval_boundary.contracts:
                invokers.register(name, native_invoker)
            previous_readback = universal_approval_handler.plan_runner.indeterminate_readback
            def shared_readback(request):
                # A retained native binding may never fall back to an ordinary provider.
                from .native_approval_boundary import requires_native_enrollment
                if requires_native_enrollment((request,), capabilities):
                    return native_invoker.readback(request)
                if previous_readback is None:
                    raise PermissionError("no registered independent readback for ordinary plan")
                return previous_readback(request)
            universal_approval_handler.plan_runner.indeterminate_readback = shared_readback
            from .native_approval_boundary import requires_native_enrollment
            universal_approval_handler.plan_runner.native_plan_selector = (
                lambda steps: requires_native_enrollment(steps,capabilities))
            universal_approval_handler.plan_runner.historical_native_receipt = native_invoker.historical_receipt
            universal_approval_handler = replace_dataclass(universal_approval_handler,
                native_boundary=native_approval_boundary)
        universal_approval_handler = replace_dataclass(universal_approval_handler,
            issuer=UniversalPlanIssuer(
                handler=universal_approval_handler, native_boundary=native_approval_boundary,
                policy=(universal_approval_handler.policy or UniversalApprovalPolicyFile(
                    settings.universal_approval_policy, capabilities=capabilities)),
                authority=identity_authority, capabilities=capabilities, bindings=durable_bindings,
                delivery=ExistingTeamsApprovalDelivery(
                    gateway_url=settings.teams_gateway_internal_url,
                    token_file=settings.teams_proactive_token_file,
                    bindings=durable_bindings,
                    workflow_configuration=workflow_configuration,
                ),
            ),
        )
        if native_approval_boundary is not None:
            universal_approval_handler.plan_runner.native_handoff_recovery = (
                universal_approval_handler.recover_native_handoffs)
    local_action_invokers = {}
    authority_grant_workflow = None
    from .authority_grant_actions import (
        load_installed_policy, register_actions, AuthorityGrantInvoker, AuthorityGrantWorkflow, ACTIONS,
    )
    authority_action_policy = load_installed_policy()
    if authority_action_policy is not None and authority_action_policy.enabled:
        if (universal_approval_handler is None or universal_approval_handler.issuer is None
                or settings.universal_approval_mode != "enforced"):
            raise PermissionError("authority enrollment requires the existing enforced Teams service")
        from kernel.owner_authorization_policy import read_policy as read_owner_policy
        owner_policy = read_owner_policy()
        if not owner_policy.enabled:
            raise PermissionError("canonical Owner policy is not enabled")
        register_actions(capabilities=capabilities, providers=providers, now=now, policy=authority_action_policy)
        grant_invoker = AuthorityGrantInvoker(lambda: universal_approval_handler,
            identity_authority, capabilities, governed_execution_ledger)
        for name in ACTIONS:
            invokers.register(name, grant_invoker)
        local_action_invokers.update({name: grant_invoker for name in ACTIONS})
        from autonomous_remediation.autonomous_principal import AutonomousPrincipal
        authority_grant_workflow = AuthorityGrantWorkflow(universal_approval_handler.issuer,
            grant_invoker, AutonomousPrincipal())
    from .authority_grant_readback import build_enrollment_readback
    authority_grant_enrollment_readback = build_enrollment_readback(
        policy=authority_action_policy, workflow=authority_grant_workflow,
        capabilities=capabilities, handler=universal_approval_handler)
    json_playbook_admin_workflow, json_playbook_admin_readback, json_action_invokers = (
        _compose_json_playbook_admin(settings=settings, handler=universal_approval_handler,
            authority=identity_authority, capabilities=capabilities, providers=providers,
            execution_ledger=governed_execution_ledger, invokers=invokers, now=now))
    local_action_invokers.update(json_action_invokers)
    from .client_boundary_enrollment_policy import compose_enrollment
    boundary_enrollment_workflow, boundary_enrollment_readback, boundary_action_invokers = (
        compose_enrollment(boundary_db=microsoft_boundary_db, native_boundary=native_approval_boundary,
            handler=universal_approval_handler, authority=identity_authority,
            capabilities=capabilities, providers=providers, approvals=approval_repository,
            execution_ledger=governed_execution_ledger, invokers=invokers,
            orchestrator=orchestrator, now=now, approval_mode=settings.universal_approval_mode))
    local_action_invokers.update(boundary_action_invokers)
    if universal_approval_handler is not None:
        _bind_local_action_recovery(universal_approval_handler.plan_runner, local_action_invokers)
    constant_contact_import_workflow = None
    if constant_contact_import_invoker is not None:
        from .constant_contact_import_workflow import ConstantContactImportWorkflow
        if universal_approval_handler is None or universal_approval_handler.issuer is None:
            raise RuntimeError("Constant Contact pilot requires canonical plan issuance")
        source_import_connector = constant_contact_import_invoker.connector
        if source_import_connector is None:
            raise RuntimeError("Constant Contact pilot provider adapter unavailable")
        constant_contact_import_workflow = ConstantContactImportWorkflow(
            connector=source_import_connector,
            work_store=source_import_connector.work_store,
            issuer=universal_approval_handler.issuer,
        )
    constant_contact_reconciliation_worker = None
    if constant_contact_import_invoker is not None:
        from connectors.constant_contact.import_reconcile import ConstantContactReadbackWorker
        source_import_connector = constant_contact_import_invoker.connector
        constant_contact_reconciliation_worker = ConstantContactReadbackWorker(
            work_store=source_import_connector.work_store,
            claims=source_import_connector.claims,
            connector=source_import_connector,
        )
    request_factory = GovernedTeamsOrchestrationRequestFactory(
        authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        approval_requester=universal_approval_handler,
    )

    legacy_flow = None
    if not settings.dynamic_conversation_enabled:
        if intent_resolver is None:
            raise RuntimeError("legacy conversation resolver was not composed")
        legacy_flow = TeamsConversationFlow(
            identity_binder=identity_binder,
            intent_resolver=intent_resolver,
            request_factory=request_factory,
            orchestrator=orchestrator,
            response_renderer=response_renderer,
            transport=return_transport,
            continuation_store=continuation_store,
        )

    flow = select_teams_conversation_flow(
        settings=DynamicConversationCutoverSettings(
            enabled=settings.dynamic_conversation_enabled,
            context_db=settings.dynamic_conversation_context_db,
            context_ttl_seconds=settings.dynamic_conversation_context_ttl_seconds,
        ),
        legacy_flow=legacy_flow,
        capabilities=capabilities,
        structured_client=hosted_conversation_client or ollama_client,
        identity_binder=identity_binder,
        request_factory=request_factory,
        orchestrator=orchestrator,
        response_renderer=response_renderer,
        transport=return_transport,
        continuation_store=continuation_store,
    )

    flow = select_conversation_experience_flow(
        settings=ConversationExperienceCutoverSettings(
            enabled=settings.conversation_experience_enabled,
            context_db=settings.dynamic_conversation_context_db,
            context_ttl_seconds=settings.dynamic_conversation_context_ttl_seconds,
            experience_models=(
                tuple(
                    item.strip()
                    for item in os.getenv(
                        "JASON_CONVERSATION_EXPERIENCE_MODELS",
                        "",
                    ).split(",")
                )
                if os.getenv(
                    "JASON_CONVERSATION_EXPERIENCE_MODELS",
                    "",
                ).strip()
                else ()
            ),
            work_models=(
                tuple(
                    item.strip()
                    for item in os.getenv(
                        "JASON_CONVERSATION_WORK_MODELS",
                        "",
                    ).split(",")
                )
                if os.getenv(
                    "JASON_CONVERSATION_WORK_MODELS",
                    "",
                ).strip()
                else ()
            ),
            reasoning_timeout_seconds=float(
                os.getenv(
                    "JASON_CONVERSATION_REASONING_TIMEOUT_SECONDS",
                    "90",
                )
            ),
            max_specialized_reads_per_need=int(
                os.getenv(
                    "JASON_CONVERSATION_MAX_SPECIALIZED_READS_PER_NEED",
                    "8",
                )
            ),
        ),
        fallback_flow=flow,
        capabilities=capabilities,
        providers=providers,
        ollama_url=settings.ollama_url,
        default_ollama_model=settings.ollama_model,
        identity_binder=identity_binder,
        request_factory=request_factory,
        orchestrator=orchestrator,
        transport=return_transport,
        http_transport=http_transport,
        structured_client=ollama_client,
        integration_broker=integration_broker,
        investigation_client=local_structured_client,
        query_structured_client=local_structured_client,
    )

    playbook_approval_flow = None
    playbook_review_maintenance = None
    if settings.autonomy_review_enabled or settings.playbook_approval_ingress_enabled:
        owner_policy = load_playbook_owner_approval_policy(
            path=settings.playbook_owner_approval_policy,
            legacy_owner_identity_ids=approval_owner_identities(),
        )
        owner_ids = owner_policy.owner_identity_ids
        playbook_promotion_store = SQLitePlaybookAutonomyApprovalStore(
            settings.autonomy_promotion_db
        )
        playbook_review_repository = SQLiteApprovalRequestRepository(
            settings.autonomy_review_db
        )
        playbook_review_service = PlaybookAutonomyReviewService(
            registry_path=settings.autonomy_playbook_registry,
            promotion_store=playbook_promotion_store,
            owner_identity_ids=owner_ids,
            audit_path=settings.autonomy_review_audit_path,
        )
        playbook_approval_service = ApprovalRequestService(
            repository=playbook_review_repository,
            authority=OwnerOnlyPlaybookAutonomyAuthority(
                owner_ids, allowed_requested_modes=owner_policy.allowed_requested_modes
            ),
        )
        playbook_approval_flow = PlaybookAutonomyApprovalInteractionFlow(
            bindings=bindings,
            approval_service=playbook_approval_service,
            review_service=playbook_review_service,
        )
        if settings.autonomy_review_enabled:
            playbook_approval_sender = TeamsGatewayPlaybookApprovalSender(
                gateway_url=settings.teams_gateway_internal_url,
                token_file=settings.teams_proactive_token_file,
                bindings=bindings,
                owner_identity_ids=owner_ids,
                workflow_configuration=workflow_configuration,
            )
            playbook_review_maintenance = PlaybookAutonomyReviewMaintenance(
                enabled=True,
                registry_path=settings.autonomy_playbook_registry,
                request_repository=playbook_review_repository,
                approval_service=playbook_approval_service,
                review_service=playbook_review_service,
                sender=playbook_approval_sender,
                promotion_store=playbook_promotion_store,
                interval_seconds=settings.autonomy_review_interval_seconds,
            )

    procurement_teams_flow = None
    procurement_approval_flow = None
    billing_disposition_flow = None
    procurement_billing_audit_maintenance = None
    procurement_approval_maintenance = None
    procurement_enabled = (
        os.getenv(AUTOTASK_PROCUREMENT_PROFILE_ENV, "").strip().casefold()
        == AUTOTASK_PROCUREMENT_PROFILE
        and os.getenv(PROCUREMENT_WEB_READ_PROFILE_ENV, "").strip().casefold()
        == PROCUREMENT_WEB_READ_PROFILE
    )
    if procurement_enabled:
        ensure_procurement_worker_authority(identity_authority, enabled=True)
        procurement_owner_ids = approval_owner_identities()
        supervisor_policy = (
            SupervisorSpendingPolicy.load(settings.procurement_supervisor_policy_path)
            if settings.procurement_supervisor_policy_path is not None
            else None
        )
        supervisor_approver_ids = (
            supervisor_policy.allowed_approver_ids if supervisor_policy is not None
            else frozenset()
        )
        # Exactly the same canonical ApprovalRequestService, signed Teams
        # callback and release-style card sender. Authorization remains scoped
        # to this purchase request's authenticated approver identity list.
        procurement_approval_recipient_ids = tuple(sorted(
            set(procurement_owner_ids) | set(supervisor_approver_ids)))
        procurement_submission_store = SQLiteProcurementSubmissionStore(
            settings.procurement_submissions_db
        )
        procurement_approval_repository = SQLiteApprovalRequestRepository(
            settings.procurement_approvals_db
        )
        procurement_approval_service = ApprovalRequestService(
            repository=procurement_approval_repository,
            authority=(
                ConfiguredProcurementApprovalAuthority(frozenset(procurement_approval_recipient_ids))
                if supervisor_policy is not None else
                OwnerOnlyProcurementAuthority(frozenset(procurement_owner_ids))
            ),
        )
        procurement_approval_sender = TeamsGatewayPlaybookApprovalSender(
            gateway_url=settings.teams_gateway_internal_url,
            token_file=settings.teams_proactive_token_file,
            bindings=bindings,
            owner_identity_ids=procurement_approval_recipient_ids,
            workflow_configuration=workflow_configuration,
        )
        procurement_worker = ProcurementWorkerExecutor(
            authority=identity_authority,
            capabilities=capabilities,
            approvals=approval_repository,
            execution_ledger=governed_execution_ledger,
            orchestrator=orchestrator,
        )
        procurement_teams_flow = ProcurementTeamsFlow(
            identity_binder=identity_binder,
            request_factory=request_factory,
            orchestrator=orchestrator,
            store=procurement_submission_store,
            worker=procurement_worker,
            approval_service=procurement_approval_service,
            approval_sender=procurement_approval_sender,
            owner_ids=tuple(procurement_owner_ids),
            supervisor_policy=supervisor_policy,
            workflow_configuration=workflow_configuration,
            parts_ledger=SQLitePartsLifecycleLedger(settings.procurement_parts_evidence_db),
            structured_client=hosted_conversation_client or ollama_client,
            inventory_location_id=settings.procurement_inventory_location_id,
            document_duplicate_checker=duplicate_checker,
            document_duplicate_check_required=document_duplicate_required,
        )
        from .universal_teams_approval import SignedTeamsApprovalEvidenceVerifier
        procurement_approval_flow = ProcurementApprovalInteractionFlow(
            bindings=durable_bindings,
            approval_service=procurement_approval_service,
            submissions=procurement_submission_store,
            processor=procurement_teams_flow,
            signed_verifier=SignedTeamsApprovalEvidenceVerifier(
                authenticator=teams_authenticator,
                allowed_machine_identities=settings.allowed_machine_identities,
                allowed_approval_prefixes=('procapproval-',),
                allowed_selection_keys=frozenset({'card_challenge'}),
            ),
            identities=SQLiteIdentityRepository(authority_store),
        )
        procurement_approval_maintenance = ProcurementApprovalMaintenance(
            approval_service=procurement_approval_service,
            submissions=procurement_submission_store,
            processor=procurement_teams_flow,
            sender=procurement_approval_sender,
            workflow_configuration=workflow_configuration,
        )
        billing_audit_store = SQLiteBillingLeakageStore(
            settings.procurement_billing_audit_db
        )
        billing_disposition_flow = HardwareBillingDispositionFlow(
            bindings=bindings,
            store=billing_audit_store,
            procurement_submissions=procurement_submission_store,
        )
        ensure_billing_audit_read_authority(identity_authority, enabled=True)
        procurement_billing_audit_maintenance = HardwareBillingAuditMaintenance(
            submissions=procurement_submission_store,
            cases=billing_audit_store,
            reads=GovernedBillingAuditReadPort(
                authority=identity_authority,
                capabilities=capabilities,
                orchestrator=orchestrator,
            ),
            notifications=TeamsGatewayBillingAuditSender(
                gateway_url=settings.teams_gateway_internal_url,
                token_file=settings.teams_proactive_token_file,
                bindings=bindings,
            ),
            actions=procurement_worker,
        )

    # The auxiliary discovery worker remains read-only unless an independent
    # owner promotion binds the exact filing policy and dedicated writer.
    financial_mail_discovery_maintenance = None
    if maintenance_profile == "auxiliary":
        finance_state_path = os.getenv("JASON_FINANCIAL_STATEMENT_STATE_DB", "").strip()
        if finance_policy_path and finance_state_path:
            try:
                if not (Path(finance_policy_path).is_absolute()
                        and Path(finance_state_path).is_absolute()
                        and Path(finance_policy_path).is_file()
                        and Path(finance_state_path).is_file()):
                    raise ValueError("existing finance policy/audit mounts are unavailable")
                # Attach to the already provisioned financial statement audit.
                # Do not create a new SQLite schema or reuse an unrelated DB.
                import sqlite3
                with sqlite3.connect(Path(finance_state_path).as_uri() + "?mode=ro", uri=True) as db:
                    present = {row[0] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                        "('financial_statement_events','financial_statement_runs')"
                    )}
                if present != {"financial_statement_events", "financial_statement_runs"}:
                    raise ValueError("existing financial audit schema not installed")
                import json
                from .financial_document_discovery import validate_policy
                from .financial_document_discovery_maintenance import (
                    FinancialDocumentDiscoveryMaintenance,
                    reviewed_mapping_evidence, verified_canonical_invoice_destination,
                )
                from .financial_statement_maintenance import SQLiteFinancialStatementState
                from .autonomy_shadow_runtime import (
                    GovernedAutonomyReadPort, GovernedMailboxAttachmentVerifier,
                )
                from autonomous_remediation.autonomous_principal import (
                    AutonomousPrincipal, AutonomousRequestFactory,
                )
                finance_policy = validate_policy(json.loads(Path(finance_policy_path).read_text()))
                service = finance_policy.get("service_identity")
                if not isinstance(service, Mapping):
                    raise ValueError("exact financial mail service identity is absent")
                finance_requests = AutonomousRequestFactory(
                    principal=AutonomousPrincipal(
                        principal_id=service["subject_id"], organization_id="aot"),
                    authority=identity_authority, capabilities=capabilities,
                    approvals=approval_repository,
                    execution_ledger=governed_execution_ledger,
                    promotion_store=None,  # observe-only; no write/promotions
                )
                finance_state = SQLiteFinancialStatementState(finance_state_path)
                finance_reads = GovernedAutonomyReadPort(
                    request_factory=finance_requests, orchestrator=orchestrator,
                    client_id=service["client_id"],
                    policy_id="aot-financial-document-discovery-read-v1")
                # The existing exact client-bound observe port supplies native
                # Graph attachment evidence. The optional injected verifier is
                # retained for independently composed/tested trusted adapters.
                finance_attachment_verifier = (
                    attachment_verifier if attachment_verifier is not None else
                    GovernedMailboxAttachmentVerifier(finance_reads)
                )
                vendor_review = None
                if (finance_policy.get("vendor_review", {}).get("enabled") is True
                        and vendor_approval_service is not None):
                    from communication.audience.engine import AudiencePolicyEngine
                    from .financial_vendor_review import (
                        RecipientVendorReview, RecipientVendorRouteAuthority,
                        RecipientVendorSendAuthority, revalidate_vendor_source,
                    )
                    from .teams_communication_service import ExistingTeamsGatewayTransport, JasonTeamsCommunicationService
                    from .universal_interaction.service import (
                        ExistingApprovalGuard, OrchestrationInteractionJournal, UniversalInteractionService,
                    )
                    from .universal_interaction.teams import ExistingTeamsInteractionAdapter
                    def current_finance_policy():
                        return validate_policy(json.loads(Path(finance_policy_path).read_text()))
                    vendor_sender = JasonTeamsCommunicationService(
                        transport=ExistingTeamsGatewayTransport(
                            gateway_url=settings.teams_gateway_internal_url,
                            token_file=settings.teams_proactive_token_file),
                        bindings=durable_bindings, identities=SQLiteIdentityRepository(authority_store),
                        workflow_authority=RecipientVendorSendAuthority(current_finance_policy),
                        approval_requests=vendor_approval_service.repository, audience=AudiencePolicyEngine())
                    vendor_interactions = UniversalInteractionService(
                        authority=RecipientVendorRouteAuthority(vendor_approval_service, current_finance_policy),
                        channels={"teams": ExistingTeamsInteractionAdapter(
                            sender=vendor_sender, approval_callbacks_registered=True)},
                        audit=OrchestrationInteractionJournal(orchestration_events),
                        approvals=ExistingApprovalGuard(vendor_approval_service.repository),
                        approval_dispatch_enabled=True)
                    vendor_review = RecipientVendorReview(
                        approvals=vendor_approval_service, interactions=vendor_interactions,
                        bindings=durable_bindings, identities=SQLiteIdentityRepository(authority_store),
                        configuration=workflow_configuration,
                        revalidate_source=lambda candidate, policy: revalidate_vendor_source(
                            finance_reads, candidate, policy, finance_attachment_verifier))
                filing = None
                filing_config = finance_policy.get("invoice_filing", {})
                if isinstance(filing_config, Mapping) and filing_config.get("enabled") is True:
                    try:
                        from .financial_invoice_runtime import bind_invoice_filing
                        filing = bind_invoice_filing(
                            policy=finance_policy, policy_path=Path(finance_policy_path),
                            state=finance_state, reads=finance_reads,
                            mail=finance_mail[0] if len(finance_mail) == 1 else None,
                            promotion_db=settings.autonomy_promotion_db,
                            providers=providers, invokers=invokers, audit=orchestration_events,
                            transport=http_transport, openbao_url=settings.openbao_url, now=now,
                            vendor_review=vendor_review, document_duplicate_checker=duplicate_checker,
                            attachment_verifier=finance_attachment_verifier)
                    except Exception:
                        # Continue discovery. The consumer refuses to report filing
                        # success without the complete, authorized runtime binding.
                        import logging
                        logging.getLogger(__name__).error("Financial invoice filing activation refused")
                financial_mail_discovery_maintenance = FinancialDocumentDiscoveryMaintenance(
                    reads=finance_reads, policy_path=Path(finance_policy_path),
                    state=finance_state, invoice_filing=filing, vendor_review=vendor_review,
                    verify_mapping_evidence=reviewed_mapping_evidence,
                    verify_canonical_destination=verified_canonical_invoice_destination,
                )
            except (OSError, ValueError, KeyError, TypeError, PermissionError):
                # Do not crash Teams, QuickBooks, or ticket maintenance because
                # the optional finance reader lacks installed trust/evidence.
                import logging
                logging.getLogger(__name__).error(
                    "Finance mail discovery activation refused: configuration or prior audit unavailable"
                )

    release_mobile_flow = None
    release_mobile_maintenance = None
    if settings.release_mobile_approval_mode in {
        "owner_only_pilot", "owner_reviewed", "admin_approver_separated"
    }:
        from .mobile_release_approval import (
            MobileReleaseApprovalFlow, MobileReleaseApprovalMaintenance,
            MobileReleaseOwnerAuthority, MobileReleaseSignedEvidenceStore,
            read_mobile_release_policy,
        )
        from .universal_teams_approval import SignedTeamsApprovalEvidenceVerifier
        owner_policy = read_mobile_release_policy(settings.release_mobile_approval_policy)
        if settings.release_mobile_approval_mode == "owner_only_pilot":
            if owner_policy.schema_version != "1.0":
                raise PermissionError("active release approval mode and reviewed policy version do not match")
        elif settings.release_mobile_approval_mode == "admin_approver_separated":
            if owner_policy.schema_version not in {"4.0", "4.1"}:
                raise PermissionError("admin-separated release mode requires reviewed V4 policy")
        elif owner_policy.schema_version not in {"2.0", "3.0", "3.1", "3.2"}:
            raise PermissionError("active release approval mode and reviewed policy version do not match")
        expected_version = owner_policy.schema_version
        # V4/V4.1 never use mutable email or a symbolic Owner alias for
        # release decisions. Card delivery and the signed callback both bind
        # to the precise Entra object selected by the versioned policy.
        exact_owner_binding = expected_version in {"3.2", "4.0", "4.1"}
        owner_fallback = {} if exact_owner_binding else {"person-al": "al@teamaot.com"}
        # V4.1 delivers to the licensed Owner Teams account. The admin
        # remains independently privileged for administrative capabilities.
        target_binding = (
            owner_policy.teams_owner_binding if expected_version == "3.2"
            else owner_policy.regular_requester_binding if expected_version == "4.1"
            else owner_policy.admin_approver_binding
        )
        owner_entra_bindings = (
            {owner_policy.owner_identity_ids[0]: target_binding}
            if exact_owner_binding else {}
        )
        release_repo = SQLiteApprovalRequestRepository(settings.release_mobile_approval_db)
        release_approval_service = ApprovalRequestService(
            release_repo, MobileReleaseOwnerAuthority(settings.release_mobile_approval_policy),
        )
        release_mobile_flow = MobileReleaseApprovalFlow(
            approvals=release_approval_service,
            requests=release_repo,
            policy_path=settings.release_mobile_approval_policy,
            state_root=settings.release_mobile_state_root,
            bindings=durable_bindings,
            identities=SQLiteIdentityRepository(authority_store),
            signed_verifier=SignedTeamsApprovalEvidenceVerifier(
                authenticator=teams_authenticator,
                allowed_machine_identities=settings.allowed_machine_identities,
                allowed_approval_prefixes=("relapproval-",),
                allowed_selection_keys=(frozenset({"card_challenge"}) if expected_version in {"2.0", "3.0", "3.2", "4.0", "4.1"}
                                        else frozenset()),
            ),
            signed_evidence=MobileReleaseSignedEvidenceStore(settings.release_mobile_approval_db),
            required_policy_version=expected_version,
            owner_identity_email_fallbacks=owner_fallback,
        )
        # V3.1 uses independently authenticated, signed MCP Owner decisions.
        # Keep the legacy Teams callback flow for compatibility, but do not
        # emit new mandatory Teams release cards or run its approval scanner.
        if settings.release_mobile_approval_worker_enabled and expected_version != "3.1":
            release_mobile_maintenance = MobileReleaseApprovalMaintenance(
                enabled=True,
                policy_path=settings.release_mobile_approval_policy,
                state_root=settings.release_mobile_state_root,
                requests=release_repo,
                approvals=release_approval_service,
                sender=TeamsGatewayPlaybookApprovalSender(
                    gateway_url=settings.teams_gateway_internal_url,
                    token_file=settings.teams_proactive_token_file,
                    bindings=durable_bindings,
                    owner_identity_ids=owner_policy.owner_identity_ids,
                    owner_identity_email_fallbacks=owner_fallback,
                    owner_identity_entra_bindings=owner_entra_bindings,
                    workflow_configuration=workflow_configuration,
                ),
                interval_seconds=settings.release_mobile_interval_seconds,
                required_policy_version=expected_version,
            )

    # Owner acceptance: an explicitly gated, one-time NONEXECUTING Teams card.
    # There is no provider execution/host approval consumer for its capability.
    # Off by default; it never changes release/procurement/playbook behavior.
    owner_uat_maintenance = None
    if settings.owner_uat_mode == "nonexecuting_test_only":
        from communication.audience.engine import AudiencePolicyEngine
        from .teams_communication_service import (
            ExistingTeamsGatewayTransport, JasonTeamsCommunicationService,
        )
        from .universal_interaction.service import (
            ExistingApprovalGuard, OrchestrationInteractionJournal,
            UniversalInteractionService,
        )
        from .universal_interaction.teams import ExistingTeamsInteractionAdapter
        from .universal_interaction.owner_uat import (
            APPROVAL_PREFIX as OWNER_UAT_PREFIX,
            OwnerUatAuthority, OwnerUatDecisionFlow, OwnerUatIssuer,
            OwnerUatMaintenance, OwnerUatReleaseGate, OwnerUatRouteAuthority,
            OwnerUatWorkflowSendAuthority,
        )
        from .universal_teams_approval import SignedTeamsApprovalEvidenceVerifier

        if OWNER_UAT_PREFIX in workflow_approval_routes:
            raise ValueError("duplicate reserved owner UAT approval route")
        owner_uat_repository = SQLiteApprovalRequestRepository(
            settings.release_mobile_approval_db
        )
        owner_uat_approval_service = ApprovalRequestService(
            owner_uat_repository, OwnerUatAuthority(),
        )
        owner_uat_release_gate = OwnerUatReleaseGate(
            state_root=Path("/var/lib/jason/openclaw/release-manager"),
            source_revision=os.getenv("JASON_SOURCE_REVISION", ""),
            coordinated_release_id=settings.owner_uat_coordinated_release_id,
            component=settings.owner_uat_component,
            campaign_expires_at=settings.owner_uat_campaign_expires_at,
        )
        owner_uat_flow = OwnerUatDecisionFlow(
            approvals=owner_uat_approval_service,
            signed_verifier=SignedTeamsApprovalEvidenceVerifier(
                authenticator=teams_authenticator,
                allowed_machine_identities=settings.allowed_machine_identities,
                allowed_approval_prefixes=(OWNER_UAT_PREFIX,),
            ),
            bindings=durable_bindings,
            identities=SQLiteIdentityRepository(authority_store),
            enabled=True,
            chatgpt_ready=(owner_uat_release_gate.ready
                           if settings.owner_uat_coordinated_release_id
                           and settings.owner_uat_component == "jason-mcp-pilot" else None),
        )
        workflow_approval_routes[OWNER_UAT_PREFIX] = owner_uat_flow
        owner_uat_sender = JasonTeamsCommunicationService(
            transport=ExistingTeamsGatewayTransport(
                gateway_url=settings.teams_gateway_internal_url,
                token_file=settings.teams_proactive_token_file,
            ),
            bindings=durable_bindings,
            identities=SQLiteIdentityRepository(authority_store),
            workflow_authority=OwnerUatWorkflowSendAuthority(),
            approval_requests=owner_uat_repository,
            audience=AudiencePolicyEngine(),
        )
        owner_uat_core = UniversalInteractionService(
            authority=OwnerUatRouteAuthority(),
            channels={"teams": ExistingTeamsInteractionAdapter(
                sender=owner_uat_sender,
                approval_callbacks_registered=True,
            )},
            audit=OrchestrationInteractionJournal(orchestration_events),
            approvals=ExistingApprovalGuard(owner_uat_repository),
            approval_dispatch_enabled=True,
        )
        if settings.owner_uat_worker_enabled:
            owner_uat_maintenance = OwnerUatMaintenance(
                issuer=OwnerUatIssuer(
                    requests=owner_uat_approval_service,
                    universal_interactions=owner_uat_core,
                    enabled=True,
                ),
                session_id=settings.owner_uat_session_id,
                enabled=True,
                release_ready=lambda: (owner_uat_release_gate.ready()
                                       and owner_uat_flow.recipient_ready()),
                include_chatgpt_fallback=bool(settings.owner_uat_coordinated_release_id),
            )

    approval_interaction_flow = ApprovalInteractionDispatcher(
        procurement=procurement_approval_flow,
        fallback=playbook_approval_flow,
        universal=universal_approval_handler,
        mobile_release=release_mobile_flow,
        workflow_routes=workflow_approval_routes,
    )

    duplicate_gate = None
    if duplicate_checker is not None:
        from .sharepoint_duplicate_check import TeamsDocumentDuplicateGate
        duplicate_gate = TeamsDocumentDuplicateGate(identity_binder=identity_binder, duplicates=duplicate_checker)
    governed_ingress = GovernedOpenClawTeamsConversationIngress(
        authenticator=teams_authenticator,
        replay=SQLiteReplayStore(settings.replay_db),
        audit=SQLiteIngressSecurityAudit(settings.security_audit_db),
        flow=flow,
        allowed_machine_identities=settings.allowed_machine_identities,
        approval_flow=approval_interaction_flow,
        procurement_flow=procurement_teams_flow,
        billing_disposition_flow=billing_disposition_flow,
        document_duplicate_gate=duplicate_gate,
        document_duplicate_check_required=document_duplicate_required,
    )
    shadow_autonomy_maintenance = build_autonomy_shadow_maintenance(
        enabled=settings.autonomy_shadow_enabled,
        identity_authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        execution_ledger=governed_execution_ledger,
        orchestrator=orchestrator,
        shadow_db=settings.autonomy_shadow_db,
        promotion_db=settings.autonomy_promotion_db,
        playbook_registry=settings.autonomy_playbook_registry,
        targeted_wake_db=settings.autonomy_targeted_wake_db,
        owned_autotask_resource_ids=settings.autonomy_owned_autotask_resource_ids,
        max_active_work_items=settings.autonomy_max_active_work_items,
        interval_seconds=settings.autonomy_shadow_interval_seconds,
        failure_retry_seconds=settings.autonomy_shadow_failure_retry_seconds,
        targeted_wake_retry_seconds=settings.autonomy_targeted_wake_retry_seconds,
        process_targeted_wakes=_shadow_processes_targeted_wakes(settings),
    )
    autonomous_completion_notifier = build_autonomous_completion_notifier(
        enabled=autonomous_completion_notifications_enabled,
        identity_authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        execution_ledger=governed_execution_ledger,
        orchestrator=orchestrator,
        promotion_db=settings.autonomy_promotion_db,
    )
    autonomous_work_lifecycle_notification_maintenance = (
        build_work_lifecycle_notification_maintenance(
            notifier=autonomous_completion_notifier,
        )
    )
    autonomous_deployment_completion_notification_maintenance = (
        build_deployment_notification_maintenance(
            notifier=autonomous_completion_notifier,
        )
    )
    release_manager_owner_notification_maintenance = (
        build_release_manager_owner_notification_maintenance(
            notifier=autonomous_completion_notifier,
        )
    )
    self_heal_escalation_notification_maintenance = (
        build_self_heal_escalation_notification_maintenance(
            notifier=autonomous_completion_notifier,
        )
    )
    support_repair_reasoning_maintenance = build_support_repair_reasoning_maintenance(
        enabled=settings.support_repair_autonomy_enabled,
        structured_client=(
            compose_engineering_reasoner(
                local_structured_client, spool=settings.support_repair_spool, environment=os.environ,
            ) if settings.support_repair_autonomy_enabled else local_structured_client
        ),
        fallback_structured_client=None,
        spool=settings.support_repair_spool,
        local_prompt_max_bytes=LOCAL_ENGINEERING_MAX_PROMPT_BYTES,
    )
    autonomous_repair_deployment_maintenance = (
        build_autonomous_repair_deployment_maintenance(
            enabled=autonomous_repair_deployment_activation.enabled,
            identity_authority=identity_authority,
            capabilities=capabilities,
            approvals=approval_repository,
            execution_ledger=governed_execution_ledger,
            orchestrator=orchestrator,
            promotion_db=settings.autonomy_promotion_db,
            interval_seconds=int(
                os.getenv("JASON_AUTONOMOUS_REPAIR_INTERVAL_SECONDS", "300")
            ),
        )
    )
    operational_autonomy_maintenance = build_autonomy_worker_maintenance(
        enabled=settings.autonomy_worker_enabled,
        identity_authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        execution_ledger=governed_execution_ledger,
        orchestrator=orchestrator,
        work_db=settings.autonomy_worker_db,
        promotion_db=settings.autonomy_promotion_db,
        targeted_wake_db=settings.autonomy_targeted_wake_db,
        owned_autotask_resource_ids=settings.autonomy_owned_autotask_resource_ids,
        max_active_work_items=settings.autonomy_max_active_work_items,
        interval_seconds=settings.autonomy_worker_interval_seconds,
        targeted_wake_retry_seconds=settings.autonomy_targeted_wake_retry_seconds,
        audit=reflection_audit,
        completion_notifier=autonomous_completion_notifier,
        registered_policy_path=settings.registered_json_shadow_policy,
        registered_registry_path=settings.registered_json_shadow_registry,
    )
    drmm_recent_alert_reconciliation_maintenance = build_daily_drmm_alert_reconciliation_maintenance(
        enabled=settings.drmm_recent_alert_reconciliation_enabled,
        identity_authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        execution_ledger=governed_execution_ledger,
        orchestrator=orchestrator,
        state_db=settings.drmm_recent_alert_reconciliation_db,
        promotion_db=settings.autonomy_promotion_db,
        lookback_hours=settings.drmm_recent_alert_reconciliation_lookback_hours,
        cadence_hours=settings.drmm_recent_alert_reconciliation_cadence_hours,
        audit=reflection_audit,
    )
    windows_time_source_shadow_maintenance = build_windows_time_source_shadow_maintenance(
        enabled=settings.windows_time_source_shadow_enabled,
        identity_authority=identity_authority,
        capabilities=capabilities,
        approvals=approval_repository,
        execution_ledger=governed_execution_ledger,
        orchestrator=orchestrator,
        state_db=settings.windows_time_source_shadow_db,
        promotion_db=settings.autonomy_promotion_db,
        cadence_minutes=settings.windows_time_source_shadow_cadence_minutes,
        audit=reflection_audit,
        registered_policy_path=settings.registered_json_shadow_policy,
        registered_registry_path=settings.registered_json_shadow_registry,
        registered_state_db=settings.registered_json_shadow_state_db,
    )
    universal_plan_maintenance = (
        getattr(universal_approval_handler, "plan_runner", None)
        if settings.universal_approval_worker_enabled else None
    )
    universal_plan_status_maintenance = None
    if universal_plan_maintenance is not None:
        from .universal_plan_status import UniversalPlanStatusMaintenance
        universal_plan_status_maintenance = UniversalPlanStatusMaintenance(
            handler=universal_approval_handler, bindings=durable_bindings,
            identities=SQLiteIdentityRepository(authority_store),
            sender_factory=TeamsGatewayPlaybookApprovalSender,
            gateway_url=settings.teams_gateway_internal_url,
            token_file=settings.teams_proactive_token_file,
        )
    # The ticket worker only persists Teams intents. Auxiliary is a separate
    # supervised runtime process; slow Teams providers must never delay ticket
    # discovery, admission, readback verification or scan heartbeats.
    from .json_registered_shadow import reviewed_ticket_hold_loader
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
    ticket_hold_read_factory = AutonomousRequestFactory(
        principal=AutonomousPrincipal(), authority=identity_authority, capabilities=capabilities,
        approvals=approval_repository, execution_ledger=governed_execution_ledger, promotion_store=None)
    ticket_owner_notification_maintenance = (
        TicketOwnerNotificationMaintenance(
            store=SQLiteOperationalWorkStore(settings.autonomy_worker_db),
            notifier=autonomous_completion_notifier,
            audit=reflection_audit,
            interval_seconds=15,
            legacy_ticket_holds=reviewed_ticket_hold_loader(
                settings.registered_json_shadow_policy,
                split_store_path=settings.autonomy_worker_db.with_name("ticket-split.sqlite3"),
                registry_path=settings.registered_json_shadow_registry,
                request_factory=ticket_hold_read_factory, orchestrator=orchestrator),
        )
        # Auxiliary settings disable ticket admission, not owner-notification delivery.
        if maintenance_profile != "ticket_worker"
        and (maintenance_profile == "auxiliary" or settings.autonomy_worker_enabled)
        and autonomous_completion_notifier is not None
        else None
    )
    if maintenance_profile == "ticket_worker":
        autonomy_maintenance = CompositeAutonomyMaintenance(operational_autonomy_maintenance)
    elif maintenance_profile == "auxiliary":
        autonomy_maintenance = CompositeAutonomyMaintenance(
            ticket_owner_notification_maintenance,
            release_mobile_maintenance,
            owner_uat_maintenance,
            universal_plan_maintenance,
            universal_plan_status_maintenance,
            playbook_review_maintenance,
            autonomous_work_lifecycle_notification_maintenance,
            autonomous_deployment_completion_notification_maintenance,
            release_manager_owner_notification_maintenance,
            self_heal_escalation_notification_maintenance,
            support_repair_reasoning_maintenance,
            autonomous_repair_deployment_maintenance,
            drmm_recent_alert_reconciliation_maintenance,
            procurement_billing_audit_maintenance,
            procurement_approval_maintenance,
            financial_mail_discovery_maintenance,
            windows_time_source_shadow_maintenance,
            shadow_autonomy_maintenance,
        )
    else:
        autonomy_maintenance = CompositeAutonomyMaintenance(
            ticket_owner_notification_maintenance,
            release_mobile_maintenance,
            owner_uat_maintenance,
            universal_plan_maintenance,
            universal_plan_status_maintenance,
            playbook_review_maintenance,
            autonomous_work_lifecycle_notification_maintenance,
            autonomous_deployment_completion_notification_maintenance,
            release_manager_owner_notification_maintenance,
            self_heal_escalation_notification_maintenance,
            support_repair_reasoning_maintenance,
            autonomous_repair_deployment_maintenance,
            operational_autonomy_maintenance,
            drmm_recent_alert_reconciliation_maintenance,
            procurement_billing_audit_maintenance,
            procurement_approval_maintenance,
            windows_time_source_shadow_maintenance,
            shadow_autonomy_maintenance,
        )
    ticket_attention_relay.bind(autonomy_maintenance)

    from .native_approval_boundary import build_native_approval_readback
    native_approval_readback = build_native_approval_readback(
        boundary=native_approval_boundary, capabilities=capabilities,
        handler=universal_approval_handler, invoker=native_invoker)
    return RuntimeHttpApplication(
        ingress=OpenClawReturnPathConversationIngress(
            ingress=governed_ingress,
            transport=return_transport,
        ),
        conversation_reasoning_client=hosted_conversation_client or ollama_client,
        governed_orchestrator=orchestrator,
        universal_approval_handler=universal_approval_handler,
        native_approval_readback=native_approval_readback,
        authority_grant_workflow=authority_grant_workflow,
        authority_grant_enrollment_readback=authority_grant_enrollment_readback,
        client_boundary_enrollment_workflow=boundary_enrollment_workflow,
        client_boundary_enrollment_readback=boundary_enrollment_readback,
        json_playbook_admin_workflow=json_playbook_admin_workflow,
        json_playbook_admin_enrollment_readback=json_playbook_admin_readback,
        constant_contact_import_workflow=constant_contact_import_workflow,
        constant_contact_reconciliation_worker=constant_contact_reconciliation_worker,
        identity_authority=identity_authority,
        capabilities=capabilities,
        microsoft_identity_bindings=bindings,
        microsoft_user_directory=microsoft_directory.directory,
        microsoft_owner_group_reader=microsoft_directory.owner_groups,
        maintenance=autonomy_maintenance,
        health_probe=health_probe,
        document_validation_checker=document_validation_checker,
    )
