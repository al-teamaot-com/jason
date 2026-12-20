from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from connectors.core.contracts import (
    AuditSink,
    ConnectorAuthorizationError,
    ConnectorContext,
    ConnectorError,
    ConnectorRequest,
    ConnectorResult,
    HttpTransport,
    SecretResolver,
)
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from kernel.client_boundaries import BoundaryStatus, ClientBoundaryRepository
from kernel.capabilities import (
    CapabilityApproval,
    CapabilityDefinition,
    CapabilityEvidence,
    CapabilityLifecycle,
    CapabilityRegistryService,
    CapabilityRisk,
    CapabilityStewardship,
    IdempotencyBehavior,
)
from kernel.execution_providers import (
    ExecutionProvider,
    ExecutionProviderRegistryService,
    ProviderApproval,
    ProviderFeatures,
    ProviderHealth,
    ProviderLifecycle,
    ProviderLimits,
    ProviderStewardship,
    ProviderType,
)
from orchestrator.connector_invoker import GovernedConnectorCapabilityInvoker, ProviderPreparedExecution
from orchestrator.execution_plan import normalize_provider_relative_path
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.service import CapabilityInvoker


ENDPOINT_SECURITY_SCAN_START = "endpoint.security.scan.start"
DATTO_EDR_SCAN_PROVIDER = "datto_edr_scan_execution"
DATTO_EDR_PROVIDER_CAPABILITY = "datto_edr.scan.start"
DATTO_EDR_EXECUTION_LOGICAL_SECRET = "datto_edr.execution"

DATTO_EDR_SCAN_PROFILE_ENV = "JASON_DATTO_EDR_SCAN_MCP_PROFILE"
DATTO_EDR_SCAN_PROFILE = "owner-av-scan-v1"
DATTO_EDR_TECHNICIAN_SCAN_PROFILE = "technician-av-scan-v2"
DATTO_EDR_BOUNDARY_PROVIDER = "datto_edr"

DEFAULT_ROLE_ID_PATH = Path("/run/jason-secrets/openbao/datto-edr/role_id")
DEFAULT_SECRET_ID_PATH = Path("/run/jason-secrets/openbao/datto-edr/secret_id")

_PROVIDER_CAPABILITY_MAP = {
    (DATTO_EDR_SCAN_PROVIDER, ENDPOINT_SECURITY_SCAN_START):
        DATTO_EDR_PROVIDER_CAPABILITY,
}

_FORENSIC_FALSE = {
    "process": False,
    "module": False,
    "driver": False,
    "memory": False,
    "account": False,
    "artifact": False,
    "autostart": False,
    "application": False,
    "network": False,
}


class DattoEdrScanActivationError(RuntimeError):
    pass


class DattoEdrScanVerificationError(ConnectorError):
    error_code = "DATTO_EDR_SCAN_VERIFICATION_FAILED"


class DattoEdrScanRateLimitedError(ConnectorError):
    error_code = "DATTO_EDR_SCAN_RATE_LIMITED"


@dataclass(frozen=True, slots=True)
class DattoEdrScanActivationState:
    profile: str
    enabled: bool
    provider_ids: tuple[str, ...]
    capability_names: tuple[str, ...]


def _configured_scan_profile() -> str:
    profile = os.getenv(DATTO_EDR_SCAN_PROFILE_ENV, "").strip().casefold()
    if profile and profile not in {DATTO_EDR_SCAN_PROFILE, DATTO_EDR_TECHNICIAN_SCAN_PROFILE}:
        raise DattoEdrScanActivationError("unsupported Datto EDR scan MCP profile")
    return profile


def _capability_definition(*, now: datetime, scoped: bool = False) -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_name=ENDPOINT_SECURITY_SCAN_START,
        version="1.0",
        display_name="Start Datto AV Scan",
        lifecycle_status=CapabilityLifecycle.BUILDING,
        business_purpose=(
            "Start one provider-native Datto AV Quick or Full scan on one exact "
            "EDR agent and verify the provider accepted the bounded request."
        ),
        owner_service="Jason Governed Actions",
        architectural_capability_ids=frozenset({"JAC-005", "JAC-006", "JAC-013"}),
        risk_level=CapabilityRisk.MEDIUM,
        data_classifications=frozenset({"internal"}),
        permitted_execution_modes=frozenset({"deterministic"}),
        input_schema_reference="schema://jason/endpoint-security-scan-start/1.0",
        output_schema_reference="schema://jason/endpoint-security-scan-start-result/1.0",
        invoking_roles=frozenset({"orchestrator"}),
        approval=CapabilityApproval(
            required=True, approver_classes=("technician",) if scoped else ("owner",),
        ),
        evidence=CapabilityEvidence(
            required=True,
            requirements=(
                "authenticated requester identity",
                "exact endpoint UID",
                "exact EDR agent ID",
                "exact scan type",
                "pre-scan agent status read",
                "provider scan request result",
            ),
            verification_requirements=(
                "agent belongs to exact endpoint UID",
                *(("provider organization matches the validated exact client boundary",) if scoped else ()),
                "Datto AV is licensed and enabled",
                "no AV scan is already in progress",
                "last AV scan is at least one hour old",
                "one provider scan request is issued",
            ),
        ),
        dependencies=frozenset({
            "identity.authorization.resolve",
            "governance.action.evaluate",
            "endpoint.security.status.read",
            "endpoint.security.scan.history.search",
        }),
        idempotency_behavior=IdempotencyBehavior.CONDITIONALLY_IDEMPOTENT,
        idempotency_key_required=True,
        timeout_seconds=30,
        maximum_attempts=1,
        failure_behavior=(
            "Fail closed without agent substitution, endpoint substitution, scan "
            "type substitution, retry, or direct-provider fallback."
        ),
        tenant_isolation_required=True,
        client_isolation_required=scoped,
        stewardship=CapabilityStewardship(
            steward="technology-steward",
            business_justification=(
                "Allow Jason to verify AV remediation with provider-native scans."
            ),
            review_interval_days=30,
            retirement_criteria=(
                "Exact agent/device identity cannot be verified.",
                "Datto scan route or one-hour provider guard changes.",
            ),
            authoritative_change_sources=(
                "Datto EDR application client contract",
                "Datto AV documentation",
            ),
            last_reviewed_at=now,
            operational_owner="AOT IT Operations",
            approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "provider_neutral": "true",
            "read_only": "false",
            "write_capability": "true",
            "resource_types": "endpoint_security,endpoint",
            "operation": "scan_start",
            "selector_keys": ("jason_client_id,resource_id,agent_id,scan_type" if scoped
                              else "resource_id,agent_id,scan_type"),
            "mcp_action_enabled": "true",
            "mcp_tool_name": "execute_governed_capability",
            "conversation_authenticated_imperative_is_approval": "false" if scoped else "true",
            "pilot_scope": ("exact_client_validated_edr_organization" if scoped
                            else "aot_exact_endpoint_exact_agent"),
            **({"client_context_selector": "jason_client_id",
                "scan_approval_policy": "authenticated_technician_per_run"} if scoped else {}),
            "logical_secret": DATTO_EDR_EXECUTION_LOGICAL_SECRET,
            "activation_state": "datto_edr_scan_source_only_not_activated",
        },
    )


def _provider(*, now: datetime) -> ExecutionProvider:
    return ExecutionProvider(
        provider_id=DATTO_EDR_SCAN_PROVIDER,
        display_name="Datto EDR Governed AV Scan",
        provider_type=ProviderType.EXTERNAL_CONNECTOR,
        lifecycle_status=ProviderLifecycle.PLANNED,
        health_status=ProviderHealth.UNKNOWN,
        approval_status=ProviderApproval.PILOT,
        execution_modes=frozenset({"deterministic"}),
        capabilities=frozenset({ENDPOINT_SECURITY_SCAN_START}),
        supported_classifications=frozenset({"internal"}),
        regions=frozenset(),
        limits=ProviderLimits(
            maximum_concurrent_executions=1,
            maximum_requests_per_minute=2,
            maximum_execution_seconds=30,
        ),
        features=ProviderFeatures(structured_output=True),
        pricing_profile_id="zero-cost-foundation",
        stewardship=ProviderStewardship(
            technology_steward="technology-steward",
            business_justification="Start exact Datto AV scans through governance.",
            review_interval_days=30,
            last_reviewed_at=now,
            retirement_criteria=("Provider scan contract changes.",),
            vendor_change_sources=("Datto EDR application client contract",),
            operational_owner="AOT IT Operations",
            approval_owner="AOT Owner",
        ),
        created_at=now,
        metadata={
            "connector_id": "datto_edr",
            "resource_authority": "endpoint_security",
            "write_capability": "true",
            "mutation_scope": "exact_agent_av_scan_only",
            "activation_state": "datto_edr_scan_source_only_not_activated",
        },
    )


def register_datto_edr_scan_runtime_foundation(
    *,
    capabilities: CapabilityRegistryService,
    providers: ExecutionProviderRegistryService,
    now: datetime,
) -> DattoEdrScanActivationState:
    profile = _configured_scan_profile()
    capabilities.register(_capability_definition(
        now=now, scoped=profile == DATTO_EDR_TECHNICIAN_SCAN_PROFILE))
    providers.register(_provider(now=now))
    if not profile:
        return DattoEdrScanActivationState("", False, (), ())
    capabilities.set_lifecycle(
        capability_name=ENDPOINT_SECURITY_SCAN_START,
        version="1.0",
        lifecycle_status=CapabilityLifecycle.ACTIVE,
    )
    providers.set_approval(
        provider_id=DATTO_EDR_SCAN_PROVIDER,
        approval_status=ProviderApproval.APPROVED,
    )
    providers.set_health(
        provider_id=DATTO_EDR_SCAN_PROVIDER,
        health_status=ProviderHealth.HEALTHY,
    )
    providers.set_lifecycle(
        provider_id=DATTO_EDR_SCAN_PROVIDER,
        lifecycle_status=ProviderLifecycle.AVAILABLE,
    )
    return DattoEdrScanActivationState(
        profile,
        True,
        (DATTO_EDR_SCAN_PROVIDER,),
        (ENDPOINT_SECURITY_SCAN_START,),
    )


def _parse_utc(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class _PreparedDattoEdrScan:
    request: ConnectorRequest
    resource_id: str
    agent_id: str
    scan_type: str
    task_name: str
    path: str
    payload: Mapping[str, Any]
    api_url: str
    api_token: str
    client_organization_id: str | None = None


class DattoEdrScanConnector:
    provider_name = "datto_edr"
    capabilities = frozenset({DATTO_EDR_PROVIDER_CAPABILITY})

    def __init__(
        self,
        *,
        secrets: SecretResolver,
        transport: HttpTransport,
        audit: AuditSink,
        boundaries: ClientBoundaryRepository | None = None,
        scoped: bool = False,
    ) -> None:
        self._secrets = secrets
        self._transport = transport
        self._audit = audit
        self._boundaries = boundaries
        self._scoped = scoped

    def _client_organization_id(self, context: ConnectorContext) -> str | None:
        if not self._scoped:
            return None
        client_id = context.client_id
        if context.organization_id != "aot" or not client_id or self._boundaries is None:
            raise ConnectorAuthorizationError("DATTO_EDR_EXACT_CLIENT_BOUNDARY_REQUIRED")
        boundary = self._boundaries.find_active_for_client(
            client_id=client_id, provider=DATTO_EDR_BOUNDARY_PROVIDER)
        if (boundary is None or boundary.status != BoundaryStatus.VALIDATED
                or boundary.client_id != client_id or boundary.provider != DATTO_EDR_BOUNDARY_PROVIDER
                or boundary.validated_at is None or not boundary.external_tenant_id.strip()
                or boundary.external_scope_ids):
            # Only independently validated whole-organization boundaries are
            # supported. A location-scoped mapping must not widen to the org.
            raise ConnectorAuthorizationError("DATTO_EDR_VALIDATED_ORGANIZATION_BOUNDARY_REQUIRED")
        reverse = self._boundaries.find_active_for_external_tenant(
            provider=DATTO_EDR_BOUNDARY_PROVIDER,
            external_tenant_id=boundary.external_tenant_id)
        if (reverse is None or reverse.id != boundary.id or reverse.client_id != client_id
                or reverse.status != BoundaryStatus.VALIDATED):
            raise ConnectorAuthorizationError("DATTO_EDR_ORGANIZATION_BOUNDARY_CONFLICT")
        return boundary.external_tenant_id

    def prepare_governed_execution(
        self, request: ConnectorRequest
    ) -> ProviderPreparedExecution:
        if request.context.capability != DATTO_EDR_PROVIDER_CAPABILITY:
            raise ConnectorAuthorizationError("connector exposes only Datto AV scan start")
        if request.context.mode != "execute":
            raise ConnectorAuthorizationError("Datto AV scan requires execute mode")

        resource_id = str(request.arguments.get("resource_id") or "").strip()
        agent_id = str(request.arguments.get("agent_id") or "").strip()
        scan_type = str(request.arguments.get("scan_type") or "").strip().casefold()
        if not resource_id or not agent_id:
            raise ValueError("resource_id and agent_id are required")
        if scan_type not in {"quick", "full"}:
            raise ValueError("scan_type must be quick or full")
        if set(request.arguments) - {"resource_id", "agent_id", "scan_type"}:
            raise ValueError("unsupported Datto EDR scan arguments")

        client_organization_id = self._client_organization_id(request.context)
        credentials = self._secrets.resolve(
            DATTO_EDR_EXECUTION_LOGICAL_SECRET, request.context
        )
        api_url = str(credentials.get("api_url") or "").rstrip("/")
        api_token = str(credentials.get("api_token") or "")
        if not api_url or not api_token:
            raise ValueError("Datto EDR credential is incomplete")

        where = {"id": agent_id}
        if client_organization_id is not None:
            where["organizationId"] = client_organization_id
        filter_json = json.dumps(
            {"where": where, "limit": 2},
            separators=(",", ":"),
        )
        before = self._transport.request(
            method="GET",
            url=f"{api_url}/AgentDetails",
            headers={"Accept": "application/json"},
            params={"filter": filter_json, "access_token": api_token},
            json=None,
            timeout_seconds=10.0,
        )
        if not isinstance(before, list) or len(before) != 1 or not isinstance(before[0], Mapping):
            raise DattoEdrScanVerificationError("agent pre-read was not exactly one object")
        agent = before[0]
        if str(agent.get("id") or "") != agent_id:
            raise DattoEdrScanVerificationError("agent pre-read ID mismatch")
        if str(agent.get("deviceId") or "") != resource_id:
            raise DattoEdrScanVerificationError("agent pre-read device UID mismatch")
        if client_organization_id is not None and str(agent.get("organizationId") or "") != client_organization_id:
            raise DattoEdrScanVerificationError("agent pre-read client organization mismatch")
        if agent.get("hasAvLicense") is not True or agent.get("dattoAvEnabled") is not True:
            raise DattoEdrScanVerificationError("Datto AV is not licensed and enabled")
        if str(agent.get("scanStatus") or "").casefold() == "in-progress":
            raise DattoEdrScanVerificationError("Datto AV scan is already in progress")

        last_scan = _parse_utc(agent.get("lastAvScanTime"))
        if last_scan is not None:
            age_seconds = (datetime.now(timezone.utc) - last_scan).total_seconds()
            if age_seconds < 3600:
                raise DattoEdrScanRateLimitedError(
                    "Datto AV one-hour scan interval has not elapsed"
                )

        options = {
            "diskScan": True,
            "quickScan": scan_type == "quick",
            "fullScan": scan_type == "full",
            "forensicScan": False,
            **_FORENSIC_FALSE,
            "installed": True,
        }
        task_name = "Scan - AV Quick" if scan_type == "quick" else "Scan - AV Full"
        payload = {
            "where": {"and": [{"id": [agent_id]}]},
            "options": options,
            "taskName": task_name,
        }
        path = "/agents/scan"
        return ProviderPreparedExecution(
            provider_capability=request.context.capability,
            action_method="POST",
            resource_type="endpoint_security_agent",
            resource_identifier=agent_id,
            normalized_path=path,
            payload=payload,
            parameters={
                "resource_id": resource_id,
                "agent_id": agent_id,
                "scan_type": scan_type,
                **({"client_id": request.context.client_id,
                    "edr_organization_id": client_organization_id}
                   if client_organization_id is not None else {}),
            },
            symbolic_resolutions={},
            opaque=_PreparedDattoEdrScan(
                request=request,
                resource_id=resource_id,
                agent_id=agent_id,
                scan_type=scan_type,
                task_name=task_name,
                path=path,
                payload=payload,
                api_url=api_url,
                api_token=api_token,
                client_organization_id=client_organization_id,
            ),
        )

    def execute_governed_execution(
        self, prepared_execution: ProviderPreparedExecution
    ) -> ConnectorResult:
        opaque = prepared_execution.opaque
        if not isinstance(opaque, _PreparedDattoEdrScan):
            raise PermissionError("invalid Datto EDR scan prepared execution")
        request = opaque.request
        if prepared_execution.provider_capability != request.context.capability:
            raise PermissionError("prepared Datto EDR capability changed")
        if str(prepared_execution.action_method).strip().upper() != "POST":
            raise PermissionError("prepared Datto EDR scan method changed")
        if normalize_provider_relative_path(opaque.path) != normalize_provider_relative_path(prepared_execution.normalized_path):
            raise PermissionError("prepared Datto EDR scan path changed")
        if opaque.agent_id != str(prepared_execution.resource_identifier or ""):
            raise PermissionError("prepared Datto EDR scan target changed")
        if dict(opaque.payload) != dict(prepared_execution.payload):
            raise PermissionError("prepared Datto EDR scan payload changed")
        expected_parameters = {
            "resource_id": opaque.resource_id,
            "agent_id": opaque.agent_id,
            "scan_type": opaque.scan_type,
        }
        current_organization_id = self._client_organization_id(request.context)
        if current_organization_id != opaque.client_organization_id:
            raise ConnectorAuthorizationError("DATTO_EDR_ORGANIZATION_BOUNDARY_CHANGED")
        if current_organization_id is not None:
            expected_parameters.update({"client_id": request.context.client_id,
                                        "edr_organization_id": current_organization_id})
        if expected_parameters != dict(prepared_execution.parameters):
            raise PermissionError("prepared Datto EDR scan parameters changed")

        self._audit.record(
            "connector.mutation.requested",
            request.context,
            {
                "provider": self.provider_name,
                "operation": opaque.path,
                "scan_type": opaque.scan_type,
                "exact_agent": True,
            },
        )
        response = self._transport.request(
            method="POST",
            url=f"{opaque.api_url}{opaque.path}",
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            params={"access_token": opaque.api_token},
            json=opaque.payload,
            timeout_seconds=20.0,
        )
        self._audit.record(
            "connector.mutation.completed",
            request.context,
            {
                "provider": self.provider_name,
                "operation": opaque.path,
                "provider_attempts": 1,
            },
        )
        task_id = ""
        if isinstance(response, Mapping):
            task_id = str(response.get("id") or response.get("taskId") or "").strip()
        return ConnectorResult(
            capability=request.context.capability,
            provider=self.provider_name,
            data={
                "status": "accepted",
                "resource_id": opaque.resource_id,
                "agent_id": opaque.agent_id,
                "scan_type": opaque.scan_type,
                "task_name": opaque.task_name,
                "task_id": task_id or None,
                "provider_accepted": True,
                "readback_required": True,
            },
            evidence_ids=(
                f"datto-edr:agent:{opaque.agent_id}:scan:{opaque.scan_type}",
            ),
        )

    def execute(self, request: ConnectorRequest) -> ConnectorResult:
        return self.execute_governed_execution(self.prepare_governed_execution(request))


def build_datto_edr_scan_invoker(
    *,
    openbao_url: str,
    transport: HttpTransport,
    audit: AuditSink,
    boundaries: ClientBoundaryRepository | None = None,
) -> CapabilityInvoker:
    scoped = _configured_scan_profile() == DATTO_EDR_TECHNICIAN_SCAN_PROFILE
    if scoped and boundaries is None:
        raise DattoEdrScanActivationError("technician scan profile requires the existing client boundary repository")
    secrets = OpenBaoSecretResolver(
        base_url=openbao_url,
        role_id_path=DEFAULT_ROLE_ID_PATH,
        secret_id_path=DEFAULT_SECRET_ID_PATH,
    )
    connector = DattoEdrScanConnector(
        secrets=secrets,
        transport=transport,
        audit=audit,
        boundaries=boundaries,
        scoped=scoped,
    )
    return GovernedConnectorCapabilityInvoker(
        connectors={DATTO_EDR_SCAN_PROVIDER: connector},
        provider_capability_map=_PROVIDER_CAPABILITY_MAP,
        default_maximum_execution_seconds=30.0,
    )


def register_datto_edr_scan_invoker(
    *,
    invokers: CapabilityInvokerRegistry,
    invoker: CapabilityInvoker,
) -> None:
    invokers.register(ENDPOINT_SECURITY_SCAN_START, invoker)
