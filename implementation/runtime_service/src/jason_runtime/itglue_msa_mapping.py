"""Owner-reviewed IT Glue mapping for active Autotask MSA clients.

No new provider connector: data comes from existing Jason governed read
capabilities. No write occurs until an exact externally approved action
is supplied, then the canonical client-boundary repository is used.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from threading import RLock
from typing import Any, Callable, Mapping, Protocol

from kernel.client_boundaries import BoundaryStatus, ClientBoundary, ClientBoundaryRepository

_DIGITS = re.compile(r"^[1-9][0-9]{0,14}$")
_NAME = re.compile(r"\bMSA\b", re.IGNORECASE)


class MsaMappingError(ValueError):
    pass


class GovernedInventoryReader(Protocol):
    def company(self, company_id: int) -> Mapping[str, Any]: ...
    def contracts(self, company_id: int) -> list[Mapping[str, Any]]: ...
    def search_companies(self, name: str) -> list[int]: ...
    def itglue_organization(self, org_id: int) -> Mapping[str, Any]: ...


class MappingAudit(Protocol):
    def record(self, event: str, values: Mapping[str, Any]) -> None: ...


class ExactMappingApproval(Protocol):
    def approved(self, *, actor: str, scope_sha256: str, approval_reference: str,
                 company_id: int, itglue_org_id: int) -> bool: ...


@dataclass(frozen=True)
class MsaPolicy:
    contract_categories: frozenset[int]
    contract_types: frozenset[int]
    company_types: frozenset[int]
    active_statuses: frozenset[int]
    eligible_company_udf_statuses: frozenset[str]
    require_msa_name: bool = False
    max_contracts_per_company: int = 100
    preview_lifetime_seconds: int = 600

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "MsaPolicy":
        if set(data) != {
            "contract_categories", "contract_types", "company_types", "active_statuses",
            "eligible_company_udf_statuses", "require_msa_name",
            "max_contracts_per_company", "preview_lifetime_seconds",
        }:
            raise MsaMappingError("MSA_POLICY_SCHEMA_MISMATCH")
        def ids(field):
            raw = data[field]
            if not isinstance(raw, list) or not 1 <= len(raw) <= 20:
                raise MsaMappingError("MSA_POLICY_VALUES_INVALID")
            if any(type(x) is not int or x < 0 for x in raw):
                raise MsaMappingError("MSA_POLICY_VALUES_INVALID")
            return frozenset(raw)
        statuses = data["eligible_company_udf_statuses"]
        if (not isinstance(statuses, list) or not 1 <= len(statuses) <= 10
                or any(not isinstance(x, str) or not x.strip()
                       or len(x) > 60 for x in statuses)):
            raise MsaMappingError("MSA_POLICY_COMPANY_STATUS_VALUES_INVALID")
        company_states = frozenset(x.strip().casefold() for x in statuses)
        if (len(company_states) != len(statuses)
                or any(x in {"credit hold", "inactive", "on hold", "suspended"}
                       for x in company_states)):
            raise MsaMappingError("MSA_POLICY_COMPANY_STATUS_UNSAFE")
        if type(data["require_msa_name"]) is not bool:
            raise MsaMappingError("MSA_POLICY_NAME_RULE_INVALID")
        limit, lifetime = data["max_contracts_per_company"], data["preview_lifetime_seconds"]
        if type(limit) is not int or not 1 <= limit <= 500:
            raise MsaMappingError("MSA_POLICY_LIMIT_INVALID")
        if type(lifetime) is not int or not 30 <= lifetime <= 900:
            raise MsaMappingError("MSA_POLICY_LIFETIME_INVALID")
        return cls(ids("contract_categories"), ids("contract_types"),
                   ids("company_types"), ids("active_statuses"),
                   company_states, data["require_msa_name"], limit, lifetime)


def _id(value: Any, label: str) -> int:
    if type(value) is bool or not _DIGITS.fullmatch(str(value)):
        raise MsaMappingError("MSA_" + label + "_INVALID")
    return int(value)


def _stamp(value: Any) -> date:
    if not isinstance(value, str):
        raise MsaMappingError("MSA_CONTRACT_DATE_UNKNOWN")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError as exc:
        raise MsaMappingError("MSA_CONTRACT_DATE_INVALID") from exc


def _normalized_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise MsaMappingError("MSA_" + label + "_INVALID")
    return " ".join(value.split())


def _canonical_hash(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(dict(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class _Preview:
    actor: str
    company_id: int
    itglue_org_id: int
    scope: Mapping[str, Any]
    scope_sha256: str
    created_at: datetime


class GovernedMsaMapping:
    def __init__(self, *, inventory: GovernedInventoryReader,
                 boundaries: ClientBoundaryRepository, audit: MappingAudit,
                 approval: ExactMappingApproval, policy: MsaPolicy,
                 now: Callable[[], datetime] | None = None):
        if any(x is None for x in (inventory, boundaries, audit, approval, policy)):
            raise MsaMappingError("MSA_DEPENDENCY_REQUIRED")
        self.inventory, self.boundaries = inventory, boundaries
        self.audit, self.approval, self.policy = audit, approval, policy
        self.now = now or (lambda: datetime.now(timezone.utc))
        self._lock = RLock()
        self._previews: dict[str, _Preview] = {}

    def eligibility(self, company_id: Any) -> dict[str, Any]:
        company_id = _id(company_id, "COMPANY_ID")
        company = self.inventory.company(company_id)
        if (not isinstance(company, Mapping)
                or type(company.get("id")) is not int or company["id"] != company_id):
            raise MsaMappingError("MSA_AUTOTASK_COMPANY_ID_UNVERIFIED")
        if (company.get("isActive") is not True
                or company.get("companyType") not in self.policy.company_types
                or company.get("creditHold") is True):
            raise MsaMappingError("MSA_COMPANY_NOT_ACTIVE_MANAGED_CUSTOMER")
        name = _normalized_name(company.get("companyName"), "COMPANY_NAME")
        # Live provider readback confirms AOT's Autotask "Status" UDF
        # distinguishes "Active" from "Credit Hold" (including C&B). The
        # top-level creditHold field is absent from the Company API. Treat
        # only an explicitly allowlisted present Status UDF as a positive
        # provider-attested status. Missing/unknown/hold always fails closed.
        if re.search(r"\bcredit[ -]?hold\b", name, re.I):
            raise MsaMappingError("MSA_COMPANY_CREDIT_HOLD")
        udf_status = company.get("accountStatus")
        if (not isinstance(udf_status, str) or not udf_status.strip()
                or udf_status.strip().casefold()
                    not in self.policy.eligible_company_udf_statuses):
            raise MsaMappingError("MSA_COMPANY_ACCOUNT_STATUS_UDF_UNVERIFIED")
        company_number = company.get("companyNumber")
        if not isinstance(company_number, str) or not company_number.strip():
            raise MsaMappingError("MSA_AUTOTASK_PSA_COMPANY_NUMBER_MISSING")
        company_number = company_number.strip()
        contracts = self.inventory.contracts(company_id)
        if not isinstance(contracts, list) or len(contracts) > self.policy.max_contracts_per_company:
            raise MsaMappingError("MSA_CONTRACT_INVENTORY_INCOMPLETE")
        today = self.now().date()
        matching = []
        for c in contracts:
            if not isinstance(c, Mapping) or type(c.get("id")) is not int:
                raise MsaMappingError("MSA_CONTRACT_ITEM_INVALID")
            if c.get("companyID") != company_id:
                raise MsaMappingError("MSA_CROSS_CLIENT_CONTRACT_DENIED")
            if (c.get("contractCategory") not in self.policy.contract_categories
                    or c.get("contractType") not in self.policy.contract_types
                    or c.get("status") not in self.policy.active_statuses):
                continue
            title = _normalized_name(c.get("contractName"), "CONTRACT_NAME")
            if self.policy.require_msa_name and not _NAME.search(title):
                continue
            if not (_stamp(c.get("startDate")) <= today <= _stamp(c.get("endDate"))):
                continue
            matching.append({
                "contract_id": c["id"], "contract_name": title,
                "end_date": _stamp(c.get("endDate")).isoformat(),
            })
        if not matching:
            raise MsaMappingError("MSA_NO_CURRENT_ELIGIBLE_CONTRACT")
        return {
            "company_id": company_id, "company_name": name,
            "psa_company_number": company_number,
            "msa_contracts": sorted(matching, key=lambda c: c["contract_id"]),
            "credit_hold_independently_verified": True,
            "credit_hold_verification_source": "autotask_company_status_udf",
            "eligible": True,
        }

    def search_eligible(self, name: str) -> list[dict[str, Any]]:
        if not isinstance(name, str) or not 3 <= len(name.strip()) <= 100:
            raise MsaMappingError("MSA_COMPANY_SEARCH_TERM_INVALID")
        results = self.inventory.search_companies(name.strip())
        if not isinstance(results, list) or len(results) > 25:
            raise MsaMappingError("MSA_COMPANY_SEARCH_INCOMPLETE")
        return self.list_eligible(tuple(_id(x, "COMPANY_ID") for x in results))

    def list_eligible(self, candidate_company_ids: tuple[int, ...] = ()) -> list[dict[str, Any]]:
        """List only explicitly scoped candidate companies; never global enumerate."""
        if not isinstance(candidate_company_ids, tuple) or len(candidate_company_ids) > 100:
            raise MsaMappingError("MSA_CANDIDATE_SCOPE_INVALID")
        ids = sorted({_id(value, "COMPANY_ID") for value in candidate_company_ids})
        result = []
        for cid in ids:
            try:
                candidate = self.eligibility(cid)
            except MsaMappingError:
                # Only active MSA clients belong in this customer-mapping page.
                # Direct searches for ineligible IDs return a denied eligibility
                # result; they must not appear as possible mapping candidates.
                continue
            existing = self.boundaries.find_active_for_client(
                client_id=str(cid), provider="it_glue",
            )
            candidate["status"] = ("mapped" if existing and existing.status is BoundaryStatus.VALIDATED
                                   else "unmapped")
            candidate["mapped_itglue_id"] = (
                existing.external_tenant_id if existing and
                existing.status is BoundaryStatus.VALIDATED else None)
            result.append(candidate)
        return result

    def _scope(self, company_id: int, org_id: int, actor: str) -> dict[str, Any]:
        client = self.eligibility(company_id)
        record = self.inventory.itglue_organization(org_id)
        if (not isinstance(record, Mapping) or
                str(record.get("id")) != str(org_id)):
            raise MsaMappingError("MSA_ITGLUE_ORGANIZATION_ID_UNVERIFIED")
        attrs = record.get("attributes")
        if not isinstance(attrs, Mapping):
            raise MsaMappingError("MSA_ITGLUE_ORGANIZATION_ATTRIBUTES_UNKNOWN")
        name = _normalized_name(attrs.get("name"), "ITGLUE_NAME")
        if str(attrs.get("organization-status-name", "")).casefold() != "active":
            raise MsaMappingError("MSA_ITGLUE_ORGANIZATION_NOT_ACTIVE")
        # Provider-native PSA synchronization links IT Glue short-name to the
        # Autotask companyNumber, not the Autotask API's internal company id.
        # This independent exact identifier check is required even for a
        # manually reviewed match; names alone are insufficient authority.
        if (attrs.get("psa-integration") != "enabled"
                or attrs.get("sync-active") is not True
                or str(attrs.get("short-name") or "").strip()
                    != client["psa_company_number"]):
            raise MsaMappingError("MSA_ITGLUE_PSA_LINK_NOT_VERIFIED")
        if (self.boundaries.find_active_for_client(
                client_id=str(company_id), provider="it_glue") is not None or
            self.boundaries.find_active_for_external_tenant(
                provider="it_glue", external_tenant_id=str(org_id)) is not None):
            raise MsaMappingError("MSA_MAPPING_ALREADY_EXISTS")
        return {
            "provider": "it_glue", "actor": actor,
            "company_id": company_id, "company_name": client["company_name"],
            "psa_company_number": client["psa_company_number"],
            "credit_hold_independently_verified":
                client["credit_hold_independently_verified"],
            "msa_contracts": client["msa_contracts"],
            "itglue_org_id": org_id, "itglue_org_name": name,
            "itglue_psa_company_number": attrs["short-name"],
            "mapping_before": "none",
        }

    def exact_source_scope(self, *, actor: str, company_id: Any,
                           itglue_org_id: Any) -> tuple[dict[str, Any], str]:
        """Fresh read-only plan material; never grants or records a mapping.

        This is the same source check used by the Grafana review/confirm
        path. It does not mint ephemeral UI tokens, approvals or provider
        authority. The existing J-102 ledger binds its SHA-256 fingerprint
        over two separate provider reads before a one-shot mutation.
        """
        owner = _normalized_name(actor, "ACTOR").casefold()
        client = _id(company_id, "COMPANY_ID")
        organization = _id(itglue_org_id, "ITGLUE_ID")
        with self._lock:
            scope = self._scope(client, organization, owner)
            return scope, _canonical_hash(scope)

    def preview(self, *, actor: str, company_id: Any,
                itglue_org_id: Any) -> dict[str, Any]:
        actor = _normalized_name(actor, "ACTOR").casefold()
        cid, oid = _id(company_id, "COMPANY_ID"), _id(itglue_org_id, "ITGLUE_ID")
        with self._lock:
            scope = self._scope(cid, oid, actor)
            stamp = self.now()
            key = secrets.token_urlsafe(32)
            digest = _canonical_hash(scope)
            self._previews[key] = _Preview(actor, cid, oid, scope, digest, stamp)
        return {
            "review_token": key, "scope_sha256": digest,
            "expires_at": (stamp + timedelta(seconds=self.policy.preview_lifetime_seconds)).isoformat(),
            "company_id": cid, "company_name": scope["company_name"],
            "itglue_org_id": oid, "itglue_org_name": scope["itglue_org_name"],
            "psa_company_number": scope["psa_company_number"],
            "credit_hold_independently_verified":
                scope["credit_hold_independently_verified"],
            "msa_contracts": scope["msa_contracts"],
            "required_confirmation": f"MATCH {cid} TO {oid}",
            "status": "review_required",
        }

    def confirm(self, *, actor: str, review_token: str, scope_sha256: str,
                confirmation: str, approval_reference: str) -> dict[str, Any]:
        actor = _normalized_name(actor, "ACTOR").casefold()
        if not isinstance(review_token, str) or len(review_token) > 256:
            raise MsaMappingError("MSA_REVIEW_TOKEN_INVALID")
        if not isinstance(scope_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", scope_sha256):
            raise MsaMappingError("MSA_SCOPE_DIGEST_INVALID")
        reason = _normalized_name(approval_reference, "APPROVAL_REFERENCE")
        if len(reason) < 8:
            raise MsaMappingError("MSA_APPROVAL_REFERENCE_REQUIRED")
        with self._lock:
            prior = self._previews.pop(review_token, None)
            if prior is None or prior.actor != actor:
                raise PermissionError("MSA_PREVIEW_NOT_AUTHORIZED")
            if self.now() > prior.created_at + timedelta(seconds=self.policy.preview_lifetime_seconds):
                raise MsaMappingError("MSA_PREVIEW_EXPIRED")
            if scope_sha256 != prior.scope_sha256:
                raise PermissionError("MSA_EXACT_SCOPE_CHANGED")
            if confirmation != f"MATCH {prior.company_id} TO {prior.itglue_org_id}":
                raise PermissionError("MSA_EXPLICIT_MATCH_CONFIRMATION_REQUIRED")
            scope = self._scope(prior.company_id, prior.itglue_org_id, actor)
            if _canonical_hash(scope) != scope_sha256:
                raise MsaMappingError("MSA_SOURCE_CHANGED_REPREVIEW_REQUIRED")
            if scope["credit_hold_independently_verified"] is not True:
                # An MSA is necessary but not sufficient for a governed mapping.
                # Missing billing status must never silently count as clear.
                raise PermissionError("MSA_INDEPENDENT_CREDIT_HOLD_CLEARANCE_REQUIRED")
            if self.approval.approved(actor=actor, scope_sha256=scope_sha256,
                                      approval_reference=reason,
                                      company_id=prior.company_id,
                                      itglue_org_id=prior.itglue_org_id) is not True:
                raise PermissionError("MSA_EXACT_GOVERNED_APPROVAL_REQUIRED")
            now = self.now()
            boundary = ClientBoundary(
                id="bnd_itglue_" + secrets.token_hex(16),
                client_id=str(prior.company_id), provider="it_glue",
                external_tenant_id=str(prior.itglue_org_id),
                primary_domain="", profile="manual-msa-reviewed-v1",
                application_id="jason-itglue", status=BoundaryStatus.VALIDATED,
                consent_transaction_id="manual-not-oauth-" + secrets.token_hex(16),
                created_at=now, consented_at=None, validated_at=now,
            )
            self.audit.record("client_boundary.mapping.requested", {
                "actor": actor, "scope_sha256": scope_sha256,
                "company_id": prior.company_id, "itglue_org_id": prior.itglue_org_id,
                "approval_reference": reason,
            })
            self.boundaries.add(boundary)
            actual = self.boundaries.find_active_for_client(
                client_id=boundary.client_id, provider="it_glue")
            reverse = self.boundaries.find_active_for_external_tenant(
                provider="it_glue", external_tenant_id=boundary.external_tenant_id)
            if (actual is None or reverse is None or actual.id != boundary.id
                    or reverse.id != boundary.id
                    or actual.status is not BoundaryStatus.VALIDATED):
                raise RuntimeError("MSA_BOUNDARY_PROVIDER_READBACK_FAILED")
            self.audit.record("client_boundary.mapping.verified", {
                "actor": actor, "scope_sha256": scope_sha256,
                "company_id": prior.company_id, "itglue_org_id": prior.itglue_org_id,
                "boundary_id": boundary.id,
            })
        return {
            "status": "verified", "company_id": prior.company_id,
            "itglue_org_id": prior.itglue_org_id,
            "boundary_id": boundary.id, "scope_sha256": scope_sha256,
        }




@dataclass(frozen=True)
class MsaEligibleBoundaryReader:
    """Fail-closed runtime read adapter for mapped MSA customer boundaries.

    A validated boundary alone is NOT continuing proof of an active MSA.
    Pass this adapter to the existing IT Glue write authority so every future
    governed invocation must revalidate the latest exact client's contract
    before a previously established mapping is considered usable. Internal
    AOT access, if needed, is a separately reviewed scope, not a customer MSA.
    """

    boundaries: ClientBoundaryRepository
    eligibility: GovernedMsaMapping

    def _current_provider_link(self, boundary: ClientBoundary) -> bool:
        try:
            company = self.eligibility.eligibility(_id(
                boundary.client_id, "COMPANY_ID"))
            if company["credit_hold_independently_verified"] is not True:
                return False
            organization = self.eligibility.inventory.itglue_organization(
                _id(boundary.external_tenant_id, "ITGLUE_ID"))
            attributes = organization.get("attributes")
            if (str(organization.get("id")) != boundary.external_tenant_id
                    or not isinstance(attributes, Mapping)):
                return False
            return (
                str(attributes.get("organization-status-name", "")).casefold()
                == "active"
                and attributes.get("psa-integration") == "enabled"
                and attributes.get("sync-active") is True
                and str(attributes.get("short-name") or "").strip()
                == company["psa_company_number"]
            )
        except (MsaMappingError, ValueError, PermissionError):
            return False

    def verified_msa_client(self, *, client_id: str,
                            itglue_org_id: int) -> bool:
        """Exact, fresh positive proof for the existing IT Glue J-102 authority.

        This is the same read-time MSA/PSA gate used for the Grafana mapping
        view, not a new provider adapter or a caller-controllable flag.
        """
        if (not isinstance(client_id, str) or not _DIGITS.fullmatch(client_id)
                or type(itglue_org_id) is not int or itglue_org_id < 1):
            return False
        value = self.boundaries.find_active_for_client(
            client_id=client_id, provider="it_glue",
        )
        if (value is None or value.status is not BoundaryStatus.VALIDATED
                or value.client_id != client_id
                or value.external_tenant_id != str(itglue_org_id)):
            return False
        reverse = self.boundaries.find_active_for_external_tenant(
            provider="it_glue", external_tenant_id=str(itglue_org_id),
        )
        if (reverse is None or reverse.id != value.id
                or reverse.client_id != client_id
                or reverse.status is not BoundaryStatus.VALIDATED):
            return False
        return self._current_provider_link(value)

    def find_active_for_client(self, *, client_id: str, provider: str):
        if provider != "it_glue":
            return None
        value = self.boundaries.find_active_for_client(
            client_id=client_id, provider=provider,
        )
        if value is None or value.status is not BoundaryStatus.VALIDATED:
            return None
        return value if self._current_provider_link(value) else None

    def find_active_for_external_tenant(self, *, provider: str, external_tenant_id: str):
        if provider != "it_glue":
            return None
        value = self.boundaries.find_active_for_external_tenant(
            provider=provider, external_tenant_id=external_tenant_id,
        )
        if value is None or value.status is not BoundaryStatus.VALIDATED:
            return None
        return value if self._current_provider_link(value) else None
