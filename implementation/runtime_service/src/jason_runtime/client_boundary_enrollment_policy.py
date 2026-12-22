"""Fixed independently installed policy and fresh evidence for client boundary enrollment.

The first supported evidence adapter is Datto EDR. The generic signed action
does not know provider selectors, and this module cannot grant itself access.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from typing import Mapping

from kernel.client_boundaries import BoundaryStatus
from kernel.client_boundaries.enrollment import WholeOrganizationMapping


POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/client-boundary-enrollment.json")
_CAPS = ("service.company.search", "endpoint.device.read", "endpoint.security.status.read")


def _text(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not any(c in value for c in "*?[]/\\") and not any(ord(c) < 32 for c in value))


@dataclass(frozen=True)
class DattoEdrProofScope:
    canonical_tenant_id: str
    company_id: int
    company_name: str
    site_id: str
    site_name: str
    resource_id: str
    agent_id: str
    hostname: str
    edr_org_name: str

    def __post_init__(self):
        if type(self.company_id) is not int or self.company_id < 0:
            raise ValueError("exact nonnegative Autotask company identifier required")
        if any(not _text(value) for key, value in asdict(self).items() if key != "company_id"):
            raise ValueError("exact non-wildcard provider proof selectors required")


@dataclass(frozen=True)
class EnrollmentPolicy:
    policy_version: str
    enabled: bool
    mapping: WholeOrganizationMapping
    proof: DattoEdrProofScope

    @property
    def digest(self):
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":"),
                                 allow_nan=False).encode()).hexdigest()


def validate_policy(document):
    if (not isinstance(document, dict) or set(document) != {"schema_version", "policy_version", "enabled", "mapping", "proof"}
            or document["schema_version"] != "1.0" or not _text(document["policy_version"])
            or type(document["enabled"]) is not bool):
        raise PermissionError("invalid exact boundary enrollment policy")
    try:
        mapping = WholeOrganizationMapping(**document["mapping"])
        proof = DattoEdrProofScope(**document["proof"])
    except (TypeError, ValueError) as exc:
        raise PermissionError("invalid exact enrollment mapping or proof scope") from exc
    if mapping.provider != "datto_edr":
        raise PermissionError("no admitted evidence adapter for this provider")
    return EnrollmentPolicy(document["policy_version"], document["enabled"], mapping, proof)


def load_installed_policy():
    """Same Root-custodied readback directory as existing signed local actions."""
    try:
        for parent in POLICY_PATH.parents:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError("untrusted boundary enrollment policy directory")
        fd = os.open(POLICY_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info, link = os.fstat(stream.fileno()), POLICY_PATH.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
                    or stat.S_IMODE(info.st_mode) != 0o444 or info.st_nlink != 1
                    or (info.st_dev, info.st_ino) != (link.st_dev, link.st_ino)
                    or not 0 < info.st_size <= 32768):
                raise PermissionError("untrusted boundary enrollment policy")
            raw = stream.read(32769)
        if len(raw) != info.st_size:
            raise PermissionError("boundary enrollment policy changed while reading")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise PermissionError("duplicate policy key")
                result[key] = value
            return result
        return validate_policy(json.loads(raw, object_pairs_hook=unique))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        raise PermissionError("boundary enrollment policy unavailable or invalid") from exc


def enrollment_company_scope(client_id: str) -> tuple[int, str] | None:
    """Resolve the exact client from the existing root-owned proof policy."""
    policy = load_installed_policy()
    if policy is None or not policy.enabled or policy.mapping.client_id != client_id:
        return None
    return policy.proof.company_id, policy.proof.company_name


def _record(result, capability, provider, provider_capability):
    if (not isinstance(result, Mapping) or result.get("status") != "succeeded"
            or result.get("stage") != "completed" or result.get("capability") != capability
            or result.get("provider") != provider or not result.get("correlation_id")
            or not isinstance(result.get("evidence"), Mapping)):
        raise PermissionError("governed provider proof unavailable or changed")
    evidence = result["evidence"]
    if (evidence.get("provider") != provider
            or evidence.get("provider_capability") != provider_capability):
        raise PermissionError("provider proof provenance mismatch")
    return evidence


def _alias(row, keys):
    values = {str(row[key]) for key in keys if row.get(key) not in (None, "")}
    if len(values) != 1:
        raise PermissionError("provider proof identity missing or ambiguous")
    return next(iter(values))


class DattoEdrMappingVerifier:
    """Use existing authorized service Observe port and canonical read-only repository."""
    def __init__(self, *, current_policy, reads, open_reader):
        self.current_policy, self.reads, self.open_reader = current_policy, reads, open_reader

    def __call__(self, mapping):
        policy = self.current_policy()
        if not isinstance(policy, EnrollmentPolicy) or not policy.enabled or policy.mapping != mapping:
            raise PermissionError("independently admitted provider evidence scope changed")
        p = policy.proof
        with self.open_reader() as (boundaries, _):
            canonical = boundaries.find_active_for_client(client_id=mapping.client_id, provider="microsoft_graph")
            reverse = boundaries.find_active_for_external_tenant(provider="microsoft_graph", external_tenant_id=p.canonical_tenant_id)
            if (canonical is None or canonical != reverse or canonical.status is not BoundaryStatus.VALIDATED
                    or canonical.validated_at is None or canonical.offboarded_at is not None
                    or canonical.external_scope_ids or canonical.primary_domain != mapping.primary_domain
                    or canonical.external_tenant_id != p.canonical_tenant_id):
                raise PermissionError("canonical client reference is not independently validated")
        company = _record(self.reads.execute(_CAPS[0], {"name": p.company_name, "page_size": 2}),
                          _CAPS[0], "autotask", "autotask.company.search").get("data")
        rows = company.get("items") if isinstance(company, Mapping) else None
        page = company.get("pageDetails") if isinstance(company, Mapping) else None
        if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], Mapping)
                or (isinstance(page, Mapping) and page.get("nextPageUrl"))
                or type(rows[0].get("id")) is not int or rows[0]["id"] != p.company_id
                or rows[0].get("companyName") != p.company_name or rows[0].get("isActive") is not True):
            raise PermissionError("Autotask company identity is not exact and active")
        rmm = _record(self.reads.execute(_CAPS[1], {"resource_id": p.resource_id}),
                      _CAPS[1], "datto_rmm", "datto_rmm.device.get").get("record")
        if (not isinstance(rmm, Mapping) or _alias(rmm, ("resource_id", "uid", "deviceUid")) != p.resource_id
                or _alias(rmm, ("hostname", "hostName", "name")).casefold() != p.hostname.casefold()
                or _alias(rmm, ("siteUid", "site_uid", "site_id")) != p.site_id
                or _alias(rmm, ("siteName", "site_name", "site")) != p.site_name
                or any(str(rmm[k]) != str(p.company_id) for k in ("companyID", "company_id")
                       if rmm.get(k) is not None)):
            raise PermissionError("Datto RMM endpoint/client site identity changed")
        edr = _record(self.reads.execute(_CAPS[2], {"resource_id": p.resource_id}),
                      _CAPS[2], "datto_edr", "datto_edr.endpoint.status.read").get("data")
        matches = edr.get("resource_matches") if isinstance(edr, Mapping) else None
        if (not isinstance(matches, list) or len(matches) != 1 or edr.get("match_count") != 1
                or edr.get("resolved") is not True or not isinstance(matches[0], Mapping)):
            raise PermissionError("Datto EDR identity is not unique")
        row = matches[0]
        if (row.get("resource_id") != p.resource_id or row.get("agent_id") != p.agent_id
                or str(row.get("hostname", "")).casefold() != p.hostname.casefold()
                or row.get("organization_id") != mapping.external_tenant_id
                or row.get("organization_name") != p.edr_org_name or row.get("active") is not True
                or row.get("authorized") is not True):
            raise PermissionError("Datto EDR provider organization or agent identity changed")
        if self.current_policy() != policy:
            raise PermissionError("enrollment policy changed during live proof")
        return mapping


def compose_enrollment(*, boundary_db, native_boundary, handler, authority, capabilities,
                       providers, approvals, execution_ledger, invokers, orchestrator, now,
                       approval_mode):
    """Compose only after exact independently installed configuration is admitted.

    No source registration is itself permission to write. The existing signed
    Teams route, actual service authority, and existing DB custody remain
    independently enforced; no permission or mount changes are made here.
    """
    from contextlib import contextmanager
    from kernel.capabilities import CapabilityLifecycle
    from kernel.client_boundaries import (SQLiteClientBoundaryStore,
        SQLiteClientBoundaryRepository, SQLiteOnboardingTransactionRepository)
    from kernel.owner_authorization_policy import read_policy as read_owner_policy
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal, AutonomousRequestFactory
    from .autonomy_shadow_runtime import GovernedAutonomyReadPort
    from .client_boundary_enrollment import (CAPABILITY, BoundaryEnrollmentInvoker,
        BoundaryEnrollmentWorkflow, register_action)

    def disabled(reason):
        return None, lambda: {"status": "disabled", "reason": reason}, {}

    try:
        installed = load_installed_policy()
    except (PermissionError, OSError, ValueError):
        return disabled("policy_invalid")
    if installed is None or not installed.enabled:
        return disabled("not_independently_admitted")
    try:
        owner_enabled = read_owner_policy().enabled
    except (PermissionError, OSError, ValueError):
        owner_enabled = False
    if (native_boundary is None or handler is None or handler.issuer is None
            or approval_mode != "enforced" or not owner_enabled
            or Path(boundary_db) != Path("/var/lib/jason/authority/client-boundaries.sqlite3")):
        return disabled("protected_route_or_store_unavailable")

    def current_policy():
        policy = load_installed_policy()
        return policy if policy == installed and policy.enabled else None

    @contextmanager
    def reader():
        store = SQLiteClientBoundaryStore(boundary_db, read_only=True)
        try:
            yield SQLiteClientBoundaryRepository(store), SQLiteOnboardingTransactionRepository(store)
        finally:
            store.close()

    @contextmanager
    def writer():
        if current_policy() is None:
            raise PermissionError("independent boundary policy changed")
        store = SQLiteClientBoundaryStore(boundary_db, existing_only=True)
        try:
            yield SQLiteClientBoundaryRepository(store)
        finally:
            store.close()

    principal = AutonomousPrincipal()
    requests = AutonomousRequestFactory(principal=principal, authority=authority,
        capabilities=capabilities, approvals=approvals, execution_ledger=execution_ledger,
        promotion_store=None)
    reads = GovernedAutonomyReadPort(request_factory=requests, orchestrator=orchestrator,
        client_id=installed.mapping.client_id, policy_id="client-boundary-enrollment-proof-v1")

    class ActiveObservePort:
        def execute(self, capability, arguments):
            if capability not in _CAPS:
                raise PermissionError("undeclared boundary proof read")
            cap = capabilities.get_current(capability_name=capability, allow_pilot=False)
            if (cap.lifecycle_status is not CapabilityLifecycle.ACTIVE or cap.approval.required
                    or cap.metadata.get("read_only") != "true"):
                raise PermissionError("active observe-only proof capability required")
            return reads.execute(capability, arguments)

    verifier = DattoEdrMappingVerifier(current_policy=current_policy,
        reads=ActiveObservePort(), open_reader=reader)
    invoker = BoundaryEnrollmentInvoker(handler=lambda: handler, authority=authority,
        execution_ledger=execution_ledger, owner_loader=read_owner_policy,
        admitted_scope=lambda: installed.mapping if current_policy() is not None else None,
        verify_live_mapping=verifier, open_reader=reader, open_writer=writer,
        admitted_policy_digest=lambda: installed.digest if current_policy() is not None else None)
    register_action(capabilities=capabilities, providers=providers, now=now,
                    admitted_scope=installed.mapping)
    invokers.register(CAPABILITY, invoker)
    workflow = BoundaryEnrollmentWorkflow(handler.issuer, invoker, principal)

    def readback():
        try:
            ready = current_policy() is not None
        except (PermissionError, OSError, ValueError):
            ready = False
        return {"status": "registered" if ready else "disabled",
                "policy_sha256": installed.digest, "writes_require_signed_owner_plan": True}
    return workflow, readback, {CAPABILITY: invoker}
