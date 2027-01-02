"""Dormant INF-015 worker admission; trusted startup only, no environment loader.

No grants are minted here. Exact current retained OBSERVE grants are required before
resolving credentials, each provider effect, and releasing evidence. In-flight reads
cannot be recalled; a later denial discards the response and forbids subsequent calls.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
import re
import urllib.request

from connectors.aws.roles_anywhere_read import (
    CAPABILITIES, INVOICE_SUMMARY, LOGICAL_SECRET, SECRET_FIELDS, WorkerReadProfile,
    WorkerAwsInventoryConnector, dormant_worker_connector,
)
from connectors.core.contracts import ConnectorContext, ConnectorRequest, ConnectorResult
from connectors.core.openbao_secrets import OpenBaoSecretResolver
from kernel.capabilities import CapabilityLifecycle
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from kernel.identity_authority import (
    AuthorityOutcome, ContextValidationRequest, ExecutionContextValidator, PermissionMode,
    SQLiteIdentityAuthorityStore,
)
from orchestrator.contracts import OrchestrationMode
from orchestrator.information_authorization import (
    InformationAction, InformationAuthorizationDecision, InformationAuthorizationEnvelope,
    InformationHandlingClass,
)
from orchestrator.provider_read_capability_catalog import _provider, _read_capability
from orchestrator.service import InvocationResult

PROVIDER = "aws_roles_anywhere_read"
SECRET_PATH = "secret/data/connectors/aws/production/read-only"


def _require(ok: bool) -> None:
    if not ok:
        raise PermissionError("AWS_READ_AUTHORITY_UNVERIFIED")


@dataclass(frozen=True, slots=True)
class AwsReadAdmission:
    profile: WorkerReadProfile
    expected_profile_sha256: str
    organization_id: str
    role_id_path: Path
    secret_id_path: Path

    def __post_init__(self):
        _require(type(self.profile) is WorkerReadProfile
                 and isinstance(self.expected_profile_sha256, str)
                 and re.fullmatch(r"[0-9a-f]{64}", self.expected_profile_sha256) is not None
                 and self.organization_id == "aot"
                 and isinstance(self.role_id_path, Path) and self.role_id_path.is_absolute()
                 and isinstance(self.secret_id_path, Path) and self.secret_id_path.is_absolute()
                 and self.role_id_path != self.secret_id_path)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _resolver(admission: AwsReadAdmission, base_url: str):
    # Only from trusted startup settings. Fixed explicit map, never ambient default
    # resolver or shared SES credentials. Proxy and redirects disabled.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    return OpenBaoSecretResolver(
        base_url=base_url, role_id_path=admission.role_id_path,
        secret_id_path=admission.secret_id_path,
        mappings={LOGICAL_SECRET: SECRET_PATH},
        allowed_fields={LOGICAL_SECRET: SECRET_FIELDS}, opener=opener.open,
    )


def _current_authority(store, request, *, clock=lambda: datetime.now(timezone.utc)):
    """Capture exact context and matched grants, return fresh readback callback."""
    _require(type(store) is SQLiteIdentityAuthorityStore and request.authority_context_id
             and request.authority_allowed is True and request.permission_mode == "observe")
    validator = ExecutionContextValidator(contexts=store, clock=clock)
    query = ContextValidationRequest(
        context_id=request.authority_context_id, correlation_id=request.correlation_id,
        principal_id=request.principal_id, organization_id=request.organization_id,
        client_id=request.client_id, capability=request.capability_name,
        requested_mode=PermissionMode.OBSERVE,
    )

    def snapshot():
        now = clock()
        _require(now.tzinfo is not None and now.utcoffset() is not None)
        validated = validator.validate(query)
        ctx = validated.context
        _require(validated.valid and ctx is not None
                 and ctx.requested_mode is PermissionMode.OBSERVE
                 and ctx.maximum_mode is PermissionMode.OBSERVE
                 and ctx.outcome is AuthorityOutcome.ALLOWED
                 and ctx.issued_at.tzinfo is not None and ctx.issued_at.utcoffset() is not None
                 and ctx.expires_at.tzinfo is not None and ctx.expires_at.utcoffset() is not None
                 and ctx.issued_at <= now < ctx.expires_at
                 and ctx.approval_required is False and ctx.matched_grants
                 and len(set(ctx.matched_grants)) == len(ctx.matched_grants))
        identity = store.get_identity(request.principal_id)
        _require(identity is not None and identity.status == "active"
                 and identity.organization_id == request.organization_id
                 and identity.identity_type == request.requester_kind)
        grants = tuple(store.get_grant(gid) for gid in ctx.matched_grants)
        for gid, grant in zip(ctx.matched_grants, grants):
            _require(grant is not None and grant.grant_id == gid
                     and grant.status == "active" and grant.approval_required is False
                     and grant.permission is PermissionMode.OBSERVE
                     and grant.subject_id in (request.principal_id, f"organization:{request.organization_id}")
                     and grant.capability == request.capability_name
                     and grant.organization_id == request.organization_id
                     and grant.client_id == request.client_id
                     and (grant.effective_from is None or grant.effective_from <= now)
                     and (grant.effective_until is None or now < grant.effective_until))
        again = validator.validate(query)
        _require(again.valid and again.context == ctx)
        return ctx, identity, grants

    original = snapshot()

    def check():
        _require(snapshot() == original)

    return check


@dataclass(frozen=True, slots=True)
class AwsReadInvoker:
    admission: AwsReadAdmission
    store: SQLiteIdentityAuthorityStore
    secrets: OpenBaoSecretResolver

    def invoke(self, *, request, resolution):
        p = self.admission.profile
        _require(resolution.selected_provider_id == PROVIDER
                 and resolution.capability_name == request.capability_name
                 and resolution.execution_id == request.execution_id
                 and resolution.correlation_id == request.correlation_id
                 and request.capability_name in p.capabilities
                 and request.organization_id == self.admission.organization_id
                 and request.client_id == p.client_id
                 and p.policy_id in request.policy_ids
                 and request.orchestration_mode is OrchestrationMode.EXECUTE
                 and request.requested_mode == "deterministic"
                 and request.permission_mode == "observe"
                 and type(request.arguments) is dict and "region" in request.arguments
                 and request.arguments["region"] == request.region)
        checked = _current_authority(self.store, request)
        checked()
        # Fresh connector and callback per invocation, never a cached grant or session.
        connector = WorkerAwsInventoryConnector(p, self.admission.expected_profile_sha256,
                                                self.secrets, authority_check=checked)
        result = connector.execute(ConnectorRequest(
            context=ConnectorContext(
                correlation_id=request.correlation_id, principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=request.client_id,
                capability=request.capability_name, mode=request.permission_mode,
                policy_ids=request.policy_ids, requester_kind=request.requester_kind,
            ), arguments=request.arguments,
        ))
        checked()
        _require(type(result) is ConnectorResult and result.capability == request.capability_name
                 and result.provider == "aws" and result.coverage_complete is True)
        classification = InformationHandlingClass.METADATA_ONLY
        if request.capability_name == INVOICE_SUMMARY:
            # Release only the validated count for the pinned month.
            data = result.data
            _require(set(data) == {"year", "month", "summary_count"}
                     and all(type(v) is int for v in data.values())
                     and (data["year"], data["month"]) == p.invoice_period
                     and data["summary_count"] >= 0)
            classification = InformationHandlingClass.RELEASABLE
        auth = InformationAuthorizationEnvelope(
            handling_class=classification,
            decisions={action: InformationAuthorizationDecision(
                action=action, allowed=True, reason_code="AWS_EXACT_CURRENT_SCOPE",
                handling_class=classification, policy_ids=(p.policy_id,),
                authorization_basis=("exact_current_observe_grants", "bounded_worker_profile"),
            ) for action in InformationAction},
            source_provider=PROVIDER, source_resource_type=request.capability_name,
            source_scope="exact_aws_account_client",
        )
        return InvocationResult(output=dict(result.data), information_authorization=auth)


def register_aws_read_runtime(*, admission: AwsReadAdmission | None, maintenance_profile: str,
                              capabilities, providers, invokers, authority_store, now, openbao_url):
    if admission is None:
        return False
    _require(type(admission) is AwsReadAdmission and maintenance_profile in ("all", "auxiliary")
             and type(authority_store) is SQLiteIdentityAuthorityStore)
    if not admission.profile.enabled:
        return False
    resolver = _resolver(admission, openbao_url)
    _require(dormant_worker_connector(admission.profile, expected_profile_sha256=admission.expected_profile_sha256, secrets=resolver) is not None)
    names = frozenset(admission.profile.capabilities)
    _require(bool(names) and names <= frozenset(CAPABILITIES))
    _require(not names.intersection(c.capability_name for c in capabilities.list_all())
             and not any(p.provider_id == PROVIDER for p in providers.list_all())
             and not names.intersection(invokers.registered_capabilities()))

    definitions = []
    for name in sorted(names):
        base = _read_capability(now=now, capability_name=name, display_name=name,
            business_purpose=("Count single-account buyer summaries for one closed month."
                              if name == INVOICE_SUMMARY else "Bound AWS resource metadata inventory only."),
            resource_types=name,
            operation="list", selector_keys="", fact_hints="AWS exact inventory",
            authoritative_change_sources=("AWS API reference",),
            client_isolation_required=admission.profile.client_id is not None)
        definitions.append(replace(base, lifecycle_status=CapabilityLifecycle.ACTIVE,
            maximum_attempts=1, metadata={**base.metadata, "provider_neutral": "false"}))
    provider = _provider(now=now, provider_id=PROVIDER, display_name="AWS roles anywhere read",
                         capabilities=names, authority="explicit_account_scope",
                         vendor_change_sources=("AWS API reference",))
    provider = replace(provider, lifecycle_status=ProviderLifecycle.AVAILABLE,
                       health_status=ProviderHealth.HEALTHY, approval_status=ProviderApproval.APPROVED,
                       regions=frozenset(admission.profile.allowed_regions),
                       metadata={**provider.metadata, "activation_state": "trusted_startup_admission"})
    invoker = AwsReadInvoker(admission, authority_store, resolver)
    for item in definitions:
        capabilities.register(item)
    providers.register(provider)
    for name in names:
        invokers.register(name, invoker)
    return True
