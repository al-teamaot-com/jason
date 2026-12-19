from decimal import Decimal

import pytest

from connectors.core.contracts import (
    ConnectorCredentialUnavailableError,
    ConnectorTransportError,
    RequesterAuthorizationUnproven,
)
from connectors.core.openbao_secrets import (
    OpenBaoAuthenticationError,
    OpenBaoSecretResolutionError,
    OpenBaoTransportError,
)
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from kernel.resolution import (
    CapabilityResolutionResult,
    CapabilityResolutionStatus,
    ResolutionOutcome,
)
from orchestrator import (
    CentralOrchestrator,
    OrchestrationMode,
    OrchestrationRequest,
    OrchestrationStatus,
)


class Resolution:
    def resolve(self, request):
        return CapabilityResolutionResult(
            execution_id=request.execution_id,
            correlation_id=request.correlation_id,
            capability_name=request.capability_name,
            capability_version="1.0.0",
            outcome=ResolutionOutcome.RESOLVED,
            capability_status=CapabilityResolutionStatus.RESOLVED_CURRENT,
            reason_codes=("resolved",),
            eligible_provider_ids=("provider-1",),
            selected_provider_id="provider-1",
        )


class FailingInvoker:
    def __init__(self, error):
        self.error = error

    def invoke(self, *, request, resolution):
        del request, resolution
        raise self.error


class Audit:
    def __init__(self):
        self.events = []

    def append(self, event_type, payload):
        self.events.append((event_type, dict(payload)))


def _request():
    return OrchestrationRequest(
        execution_id="exec-safe-failure",
        correlation_id="corr-safe-failure",
        principal_id="person-al",
        organization_id="aot",
        capability_name="autotask.ticket.search",
        capability_version=None,
        requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,
        approval_present=False,
        risk="low",
        data_handling=DataHandlingPolicy(
            classification="internal",
            hosted_processing_allowed=False,
        ),
        budget=ExecutionBudget(maximum_estimated_cost=Decimal("0")),
        arguments={"ticket_number": "T1"},
    )


@pytest.mark.parametrize(
    ("error", "expected_code"),
    (
        (
            RequesterAuthorizationUnproven("sensitive authorization details"),
            "REQUESTER_AUTHORIZATION_UNPROVEN",
        ),
        (
            ConnectorCredentialUnavailableError("RoleID file is unavailable."),
            "CONNECTOR_CREDENTIAL_UNAVAILABLE",
        ),
        (
            OpenBaoAuthenticationError("OpenBao AppRole authentication failed."),
            "OPENBAO_AUTH_FAILED",
        ),
        (
            OpenBaoSecretResolutionError("OpenBao secret resolution failed."),
            "OPENBAO_SECRET_RESOLUTION_FAILED",
        ),
        (
            OpenBaoTransportError("OpenBao transport failed."),
            "OPENBAO_TRANSPORT_FAILURE",
        ),
        (
            ConnectorTransportError("HTTP failure", status_code=401),
            "PROVIDER_HTTP_STATUS_401",
        ),
        (
            ConnectorTransportError("transport failure"),
            "PROVIDER_TRANSPORT_FAILURE",
        ),
    ),
)
def test_safe_failure_code_survives_orchestration_without_exception_text(
    error,
    expected_code,
):
    audit = Audit()
    result = CentralOrchestrator(
        resolution=Resolution(),
        invoker=FailingInvoker(error),
        audit=audit,
    ).execute(_request())

    assert result.status is OrchestrationStatus.FAILED
    assert result.error_code == expected_code
    assert result.reason_codes == ("capability_invocation_failed",)
    assert expected_code in repr(audit.events)
    assert str(error) not in repr(result) + repr(audit.events)


def test_graph_failure_audit_keeps_only_safe_machine_diagnostics():
    from dataclasses import replace
    trace = "a1234567-1234-4567-89ab-0123456789ab"

    class GraphResolution(Resolution):
        def resolve(self, request):
            return replace(
                super().resolve(request),
                selected_provider_id="microsoft_graph",
                eligible_provider_ids=("microsoft_graph",),
            )

    audit = Audit()
    failure = ConnectorTransportError(
        "private provider exception", status_code=400, service="graph.microsoft.com",
        provider_error_code="ErrorInvalidIdMalformed", provider_trace_id=trace,
        provider_error_message="private invoice contents", request_kind="binary",
    )
    result = CentralOrchestrator(
        resolution=GraphResolution(), invoker=FailingInvoker(failure), audit=audit,
    ).execute(replace(_request(), capability_name="communication.mail.attachment.hash.read"))
    event = next(p for name, p in audit.events if name == "orchestration.capability.failed")
    assert result.error_code == "PROVIDER_HTTP_STATUS_400"
    assert result.status is OrchestrationStatus.FAILED
    assert event["provider_error_code"] == "ErrorInvalidIdMalformed"
    assert event["provider_trace_id"] == trace
    assert event["provider_request_kind"] == "binary"
    assert "private" not in repr(audit.events)
    assert "private" not in repr(result)
    assert trace not in repr(result)


def test_graph_failure_diagnostics_do_not_persist_untrusted_fields():
    from orchestrator.service import _provider_failure_audit_fields
    failure = ConnectorTransportError(
        "private", status_code=400, service="graph.microsoft.com",
        provider_error_code="untrusted-sensitive-value", provider_trace_id="not-a-uuid-private",
        provider_error_message="private message", request_kind="private-unknown",
    )
    assert _provider_failure_audit_fields(failure, "microsoft_graph") == {
        "provider_error_code": "unclassified",
    }
    assert _provider_failure_audit_fields(failure, "quickbooks") == {}
