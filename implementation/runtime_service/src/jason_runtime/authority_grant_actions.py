"""Exact finite authority changes through the existing signed Teams plan service.

Dormant without the independently installed Root-custodied activation policy.
Registration creates no identities, grants, approval routes, or human decisions.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Callable

from kernel.capabilities import CapabilityApproval, CapabilityLifecycle, CapabilityRisk
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from kernel.identity_authority import AuthorityGrant, AuthorityOutcome, AuthorityRequest, PermissionMode
from kernel.owner_authorization_policy import read_policy as read_owner_policy
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.service import InvocationResult, ProviderOutcomeIndeterminate
from .autonomous_repair_deployment import _apply_capability, _provider
from .registry_approval_policy import contract_token

CREATE = "authority.grant.create"
REVOKE = "authority.grant.revoke"
ACTIONS = (CREATE, REVOKE)
PROVIDER = "jason_authority_grants"
POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/authority-grant-actions.json")
_FIELDS = {"subject_id", "capability", "client_id", "permission", "approval_required",
           "effective_from", "effective_until", "target_contract", "enrollment_policy_sha256"}
_RISK = {"low": 0, "medium": 1, "high": 2}


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _text(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not any(c in value for c in ("*", "?", "[", "]"))
            and not any(ord(c) < 32 for c in value))


def _time(value):
    if not isinstance(value, str):
        raise PermissionError("exact timezone-aware grant times required")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise PermissionError("invalid grant time") from exc
    if parsed.tzinfo is None or parsed.isoformat() != value:
        raise PermissionError("canonical timezone-aware grant time required")
    return parsed


@dataclass(frozen=True)
class GrantActionPolicy:
    document: dict

    @property
    def digest(self):
        return hashlib.sha256(_json(self.document).encode()).hexdigest()

    @property
    def enabled(self):
        return self.document["enabled"]

    def allows(self, cap, permission, subject_kind):
        if (not self.enabled or subject_kind not in self.document["subject_kinds"]
                or cap.capability_name in ACTIONS
                or cap.risk_level.value not in _RISK
                or cap.metadata.get("native_objective") == "true"
                or cap.lifecycle_status is not CapabilityLifecycle.ACTIVE):
            return False
        if permission == "observe" and cap.metadata.get("read_only") != "true":
            return False
        if permission == "execute" and cap.metadata.get("write_capability") != "true":
            return False
        return any(rule["permission"] == permission
                   and cap.risk_level.value in rule["risk_levels"]
                   and all(cap.metadata.get(k) in values for k, values in rule["registry_metadata"].items())
                   for rule in self.document["target_routes"])


def validate_policy(document):
    fields = {"schema_version", "policy_version", "enabled", "maximum_grant_seconds",
              "subject_kinds", "target_routes"}
    if (not isinstance(document, dict) or set(document) != fields
            or document["schema_version"] != "1.0" or not _text(document["policy_version"])
            or type(document["enabled"]) is not bool
            or type(document["maximum_grant_seconds"]) is not int
            or not 60 <= document["maximum_grant_seconds"] <= 86400
            or not isinstance(document["subject_kinds"], list)
            or not document["subject_kinds"]
            or set(document["subject_kinds"]) - {"service", "human"}
            or not isinstance(document["target_routes"], list)
            or not 1 <= len(document["target_routes"]) <= 32):
        raise PermissionError("invalid authority action activation policy")
    for rule in document["target_routes"]:
        if (not isinstance(rule, dict) or set(rule) != {"permission", "risk_levels", "registry_metadata"}
                or rule["permission"] not in {"observe", "execute"}
                or not isinstance(rule["risk_levels"], list) or not rule["risk_levels"]
                or set(rule["risk_levels"]) - set(_RISK)
                or not isinstance(rule["registry_metadata"], dict)
                or not 1 <= len(rule["registry_metadata"]) <= 32):
            raise PermissionError("invalid authority target route")
        for field, values in rule["registry_metadata"].items():
            if not _text(field) or not isinstance(values, list) or not values or not all(_text(x) for x in values):
                raise PermissionError("exact registry metadata selectors required")
    return GrantActionPolicy(json.loads(_json(document)))


def load_installed_policy():
    """Fixed existing readback directory, no environment/request-selected policy."""
    try:
        for parent in POLICY_PATH.parents:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError("untrusted authority action policy directory")
        fd = os.open(POLICY_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            link = POLICY_PATH.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 0
                    or stat.S_IMODE(info.st_mode) != 0o444 or info.st_nlink != 1
                    or (info.st_dev, info.st_ino) != (link.st_dev, link.st_ino)
                    or not 0 < info.st_size <= 32768):
                raise PermissionError("untrusted authority action policy")
            raw = stream.read(32769)
        if len(raw) != info.st_size:
            raise PermissionError("authority action policy changed during read")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise PermissionError("duplicate authority action policy key")
                result[key] = value
            return result
        return validate_policy(json.loads(raw, object_pairs_hook=unique))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        raise PermissionError("authority action policy unavailable or invalid") from exc


def register_actions(*, capabilities, providers, now, policy):
    if not isinstance(policy, GrantActionPolicy) or not policy.enabled:
        return False
    if ({c.capability_name for c in capabilities.list_all()} & set(ACTIONS)
            or PROVIDER in {p.provider_id for p in providers.list_all()}):
        raise PermissionError("authority action registration overlaps existing registry")
    prototype = _apply_capability(now)
    for name in ACTIONS:
        capabilities.register(replace(prototype, capability_name=name, version="1.0.0",
            display_name="Create exact finite authority grant" if name == CREATE else "Revoke exact authority grant",
            lifecycle_status=CapabilityLifecycle.ACTIVE, risk_level=CapabilityRisk.CRITICAL,
            business_purpose="Apply one exact finite grant decision through the original signed Owner Teams plan.",
            approval=CapabilityApproval(required=True, approver_classes=("owner",)),
            timeout_seconds=10, maximum_attempts=1, idempotency_key_required=True,
            input_schema_reference="schema://jason/authority-grant/exact/1.0",
            output_schema_reference="schema://jason/authority-grant/readback/1.0",
            failure_behavior="Deny absent signed Owner evidence, changed scope, authority, policy or target contract.",
            evidence=replace(prototype.evidence,
                requirements=("original signed Owner Teams decision", "exact finite client grant", "consumed plan reservation"),
                verification_requirements=("independent current grant readback", "atomic authority audit")),
            metadata={"provider_neutral": "true", "read_only": "false", "write_capability": "true",
                      "resource_types": "authority_grant", "operation": name.rsplit(".", 1)[1],
                      "mcp_action_enabled": "false", "authority_enrollment": "true"}))
    provider = _provider(now)
    providers.register(replace(provider, provider_id=PROVIDER, display_name="Jason exact authority grant store",
        lifecycle_status=ProviderLifecycle.AVAILABLE, health_status=ProviderHealth.HEALTHY,
        approval_status=ProviderApproval.APPROVED, capabilities=frozenset(ACTIONS),
        limits=replace(provider.limits, maximum_execution_seconds=10)))
    return True


@dataclass(frozen=True)
class AuthorityGrantInvoker:
    handler: Callable
    authority: object
    capabilities: object
    execution_ledger: object
    policy_loader: Callable = load_installed_policy
    owner_loader: Callable = read_owner_policy
    clock: Callable = lambda: datetime.now(timezone.utc)

    def _candidate(self, request, *, historical=False):
        policy = self.policy_loader()
        args = dict(request.arguments)
        if (not isinstance(policy, GrantActionPolicy) or not policy.enabled
                or set(args) != _FIELDS or args["enrollment_policy_sha256"] != policy.digest
                or request.capability_name not in ACTIONS or request.capability_version != "1.0.0"
                or request.client_id is not None or request.permission_mode != "execute"
                or request.requester_kind != "service"):
            raise PermissionError("exact active authority action policy and service request required")
        if any(not _text(args[k]) for k in ("subject_id", "capability", "client_id")):
            raise PermissionError("exact subject, capability and nonempty client required")
        if args["permission"] not in {"observe", "execute"} or type(args["approval_required"]) is not bool:
            raise PermissionError("only Observe or approval-required Execute is supported")
        if args["permission"] == "execute" and args["approval_required"] is not True:
            raise PermissionError("Execute always requires subsequent exact execution approval")
        owner = self.owner_loader()
        if not owner.enabled or request.organization_id != owner.organization:
            raise PermissionError("current canonical Owner organization required")
        start, end = _time(args["effective_from"]), _time(args["effective_until"])
        now = self.clock()
        if now.tzinfo is None or end <= start:
            raise PermissionError("finite timezone-aware grant duration required")
        material = {k: args[k] for k in _FIELDS if k not in {"target_contract", "enrollment_policy_sha256"}}
        material["organization_id"] = request.organization_id
        fingerprint = hashlib.sha256(_json(material).encode()).hexdigest()
        candidate = AuthorityGrant(grant_id="grant_teams_" + fingerprint, subject_id=args["subject_id"],
            capability=args["capability"], organization_id=request.organization_id, client_id=args["client_id"],
            permission=PermissionMode(args["permission"]), approval_required=args["approval_required"],
            effective_from=start, effective_until=end, status="active")
        if request.capability_name == REVOKE:
            current = self.authority.grants.get(candidate.grant_id)
            if (current is None or current.status not in {"active", "revoked"}
                    or replace(current, status="active") != candidate
                    or args["target_contract"] != "existing-grant-sha256:" + fingerprint):
                raise PermissionError("revocation must bind the exact existing finite grant")
            # Removal cannot be blocked by target retirement, subject disablement,
            # grant expiry or tighter create policy. It creates no new authority.
            return candidate
        if not historical:
            subject = self.authority.identities.get(args["subject_id"])
            if (subject is None or subject.status != "active" or subject.organization_id != request.organization_id
                    or subject.identity_id == owner.owner_principal):
                raise PermissionError("active same-organization non-Owner target subject required")
            cap = self.capabilities.get_current(capability_name=args["capability"], allow_pilot=False)
            if (not policy.allows(cap, args["permission"], subject.identity_type)
                    or contract_token(cap) != args["target_contract"]):
                raise PermissionError("target capability is outside the reviewed contract and enrollment boundary")
            if (not start <= now < end
                    or (end - start).total_seconds() > policy.document["maximum_grant_seconds"]):
                raise PermissionError("grant is expired, not yet effective, or outside finite approved duration")
        return candidate

    def _context(self, request, *, historical=False):
        h = self.handler()
        evidence = self.execution_ledger.evidence(request.approval_id or "")
        if ((not historical and (not request.authority_allowed or not request.authority_context_id))
                or evidence is None or not evidence.get("parent_approval_id")
                or evidence.get("state") not in ({"consumed", "succeeded"} if historical else {"reserved", "consumed"})
                or evidence.get("request_id") != request.execution_id
                or evidence.get("idempotency_key") != request.idempotency_key):
            raise PermissionError("current authority and original exact child reservation required")
        parent = evidence["parent_approval_id"]
        proposal = h.proposals.require(parent)
        h.requests.verify_proposal(proposal)
        if (evidence.get("approved_plan_fingerprint") != proposal.plan_fingerprint
                or (not historical and self.clock() >= proposal.scope.expires_at)):
            raise PermissionError("approved plan scope changed or expired")
        originals = [s for s in h.requests.steps(parent) if s.execution_id == request.execution_id]
        if len(originals) != 1:
            raise PermissionError("request must be exactly one retained approved plan step")
        original = originals[0]
        fields = ("correlation_id", "capability_name", "capability_version", "principal_id",
                  "requester_kind", "organization_id", "client_id", "permission_mode", "risk",
                  "requested_mode", "orchestration_mode", "policy_ids", "data_handling", "budget")
        if any(getattr(request, f) != getattr(original, f) for f in fields) or dict(request.arguments) != dict(original.arguments):
            raise PermissionError("authority action differs from the retained approved request")
        accepted = h.service.teams_flow.approval_service.repository.accepted_decision(parent)
        owner = self.owner_loader()
        if (accepted is None or accepted.status != "approved" or accepted.channel != "microsoft_teams"
                or accepted.decided_by != owner.owner_principal or not owner.enabled
                or accepted.organization_id != owner.organization or accepted.client_id is not None
                or accepted.requested_by != request.principal_id
                or (not historical and self.clock() >= accepted.expires_at)):
            raise PermissionError("original current canonical Owner Teams decision required")
        receipt = h.service.ledger.decision_receipt(parent)
        if (receipt is None or receipt["revoked_at"] is not None
                or receipt["plan_fingerprint"] != proposal.plan_fingerprint
                or receipt["approver_identity_id"] != accepted.decided_by):
            raise PermissionError("original bounded plan decision is absent, revoked or changed")
        signed = h.requests.transport_evidence(accepted.authentication_evidence_hash)
        verifier = replace(h.evidence_verifier, clock=lambda: accepted.decided_at)
        token = _json(signed)
        _, parsed = verifier.parse(token)
        principal = verifier.verify(token)
        interaction = parsed.approval_submit
        if (principal.tenant_id != owner.tenant or principal.object_id != owner.owner_oid
                or principal.authentication_evidence_hash != accepted.authentication_evidence_hash
                or interaction.approval_id != parent or interaction.decision != "approve"
                or interaction.channel_response_id != accepted.channel_response_id):
            raise PermissionError("signed Teams evidence does not bind this exact Owner decision")
        actor = h.service.teams_flow.ingress.accept_verified_interaction(
            principal=principal, payload={"approval_id": parent, "decision": "approve",
                "organization_id": request.organization_id, "channel_response_id": accepted.channel_response_id},
            decided_at=accepted.decided_at)
        if actor.approver_identity_id != owner.owner_principal:
            raise PermissionError("Owner Microsoft binding changed")
        h.policy.assert_request_allowed(original, required=True, pinned=True)
        checker = h.service.teams_flow.approval_service.authority
        if not checker.can_approve(approver_identity_id=owner.owner_principal,
                organization_id=request.organization_id, client_id=None,
                capability=request.capability_name, requested_mode="execute"):
            raise PermissionError("Owner authority for this operation was revoked")
        if not historical:
            decision = self.authority.evaluate(AuthorityRequest(request_id=request.execution_id,
                correlation_id=request.correlation_id, principal_id=request.principal_id,
                organization_id=request.organization_id, client_id=None, capability=request.capability_name,
                requested_mode=PermissionMode.EXECUTE, authentication_assurance="workload_identity",
                approval_id=request.approval_id))
            if decision.outcome is not AuthorityOutcome.ALLOWED:
                raise PermissionError("requester authority for this exact action is no longer valid")
        return parent, accepted

    def _plan(self, request, candidate):
        return ExecutionPlan(principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=None, canonical_capability=request.capability_name, selected_provider_id=PROVIDER,
            provider_capability=request.capability_name, action_method="LOCAL_AUTHORITY_STORE",
            resource_type="authority_grant", resource_identifier=candidate.grant_id,
            normalized_path="/authority/grants/" + candidate.grant_id,
            normalized_payload=dict(request.arguments))

    def prepare_execution_plan(self, *, request, resolution):
        if resolution.selected_provider_id != PROVIDER:
            raise PermissionError("unregistered authority provider")
        self._context(request)
        return PreparedExecutionPlan(self._plan(request, self._candidate(request)))

    def invoke_execution_plan(self, *, request, resolution, prepared):
        expected = self.prepare_execution_plan(request=request, resolution=resolution)
        if prepared.plan.fingerprint != expected.plan.fingerprint:
            raise PermissionError("prepared authority action changed")
        self.execution_ledger.verify_execution_plan(request, expected.plan)
        parent, accepted = self._context(request)
        candidate = self._candidate(request)
        target = candidate if request.capability_name == CREATE else replace(candidate, status="revoked")
        operation = getattr(self.authority.grants, "compare_and_set", None)
        if not callable(operation):
            raise PermissionError("atomic exact grant mutation and audit are unavailable")
        changed = operation(expected=None if request.capability_name == CREATE else candidate, record=target,
            audit_event=self._audit_event(request, candidate, parent, accepted))
        output = self._readback(request, target, parent)
        return InvocationResult(output={**output, "idempotent": not changed}, attempts=1)

    def _readback(self, request, expected, parent):
        current = self.authority.grants.get(expected.grant_id)
        if current != expected:
            raise ProviderOutcomeIndeterminate("exact authority grant readback does not match approved result")
        return {"status": "verified", "grant_id": current.grant_id, "status_after": current.status,
                "subject_id": current.subject_id, "capability": current.capability,
                "organization_id": current.organization_id, "client_id": current.client_id,
                "permission": current.permission.value, "approval_required": current.approval_required,
                "effective_from": current.effective_from.isoformat(), "effective_until": current.effective_until.isoformat(),
                "effective_now": (current.status == "active" and current.effective_from <= self.clock() < current.effective_until),
                "approval_id": parent, "execution_id": request.execution_id,
                "verified_at": self.clock().isoformat()}

    def readback(self, request):
        parent, _ = self._context(request)
        candidate = self._candidate(request)
        self.execution_ledger.verify_execution_plan(request, self._plan(request, candidate))
        return self._readback(request, candidate if request.capability_name == CREATE else replace(candidate, status="revoked"), parent)

    def historical_receipt(self, request):
        """Read a committed exact effect after interruption; never dispatch or extend."""
        from .universal_plan_continuation import HistoricalReadOnlyReceipt
        parent, accepted = self._context(request, historical=True)
        candidate = self._candidate(request, historical=True)
        plan = self._plan(request, candidate)
        evidence = self.execution_ledger.evidence(request.approval_id)
        proposal = self.handler().proposals.require(parent)
        if (evidence.get("execution_id") != request.execution_id
                or evidence.get("correlation_id") != request.correlation_id
                or evidence.get("execution_plan_fingerprint") != plan.fingerprint
                or json.loads(evidence.get("execution_plan_json") or "{}") != plan.canonical_material()):
            raise PermissionError("historical grant receipt lacks its exact consumed concrete plan")
        event = self._audit_event(request, candidate, parent, accepted)
        checker = getattr(self.authority.grants, "contains_audit", None)
        if not callable(checker) or not checker(event):
            return None
        target = candidate if request.capability_name == CREATE else replace(candidate, status="revoked")
        try:
            output = self._readback(request, target, parent)
        except ProviderOutcomeIndeterminate:
            return None
        return HistoricalReadOnlyReceipt(parent_approval_id=parent, child_approval_id=request.approval_id,
            execution_id=request.execution_id, plan_fingerprint=proposal.plan_fingerprint,
            execution_plan_fingerprint=plan.fingerprint, output=output)

    @staticmethod
    def _audit_event(request, candidate, parent, accepted):
        return {"event_type": "authority.grant.created" if request.capability_name == CREATE else "authority.grant.revoked",
            "correlation_id": request.correlation_id, "principal_id": accepted.decided_by,
            "organization_id": request.organization_id, "capability": candidate.capability, "outcome": "succeeded",
            "reason_codes": ("SIGNED_OWNER_TEAMS_PLAN", "PARENT_APPROVAL:" + parent,
                "CHILD_APPROVAL:" + request.approval_id, "GRANT_ID:" + candidate.grant_id,
                "AUTHENTICATION_EVIDENCE:" + accepted.authentication_evidence_hash)}

    def invoke(self, **kwargs):
        raise PermissionError("canonical prepared consumed execution plan required")


@dataclass(frozen=True)
class AuthorityGrantWorkflow:
    """Reusable internal request port; decisions remain in the existing Teams service."""
    issuer: object
    invoker: AuthorityGrantInvoker
    principal: object
    clock: Callable = lambda: datetime.now(timezone.utc)

    def _submit(self, action, material):
        return self._submit_batch(((action, material),))

    def _submit_batch(self, entries):
        from decimal import Decimal
        from uuid import uuid4
        from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
        from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
        if not isinstance(entries, tuple) or not 1 <= len(entries) <= 32:
            raise PermissionError("one to 32 exact authority changes are required")
        requests, candidates, seen = [], [], set()
        for action, material in entries:
            request_id = "authority-grant-" + uuid4().hex
            request = OrchestrationRequest(execution_id=request_id, correlation_id=request_id,
                principal_id=self.principal.principal_id, organization_id=self.principal.organization_id,
                capability_name=action, capability_version="1.0.0", requested_mode="deterministic",
                orchestration_mode=OrchestrationMode.EXECUTE, authority_allowed=False, approval_present=False,
                risk="critical", data_handling=DataHandlingPolicy("internal", False, retention_allowed=True),
                budget=ExecutionBudget(Decimal("0"), maximum_attempts=1), arguments=material,
                client_id=None, requester_kind="service", permission_mode="execute", idempotency_key=request_id)
            candidate = self.invoker._candidate(request)
            key = (candidate.subject_id, candidate.capability, candidate.client_id, candidate.permission.value)
            if key in seen:
                raise PermissionError("duplicate grant scope in one approval plan")
            seen.add(key)
            requests.append(request)
            candidates.append(candidate)
        # Display every material effect; do not truncate/hide a grant from review.
        summary = "; ".join(
            f"{('Create' if request.capability_name == CREATE else 'Revoke')} {item.permission.value} "
            f"{item.capability} for {item.subject_id}, client {item.client_id}, until {item.effective_until.isoformat()}, "
            f"execution approval {'required' if item.approval_required else 'not required'}"
            for request, item in zip(requests, candidates))
        if len(summary) > 1200:
            raise PermissionError("exact batch exceeds shared approval card review size")
        policy = self.issuer.policy.for_organization(self.principal.organization_id)
        result = self.issuer.submit_service_plan(requests=tuple(requests), principal=self.principal,
            title="Review finite client authority changes", summary=summary, production=True,
            ttl_seconds=min(1800, policy["max_ttl_seconds"]))
        return {**result, "grant_id": candidates[0].grant_id, "grant_ids": [c.grant_id for c in candidates],
                "authority_changed": False, "target_client_id": candidates[0].client_id,
                "effective_until": candidates[0].effective_until.isoformat()}

    def create(self, *, subject_id, capability, permission="execute", approval_required=True,
               client_id=None, duration_seconds=None, additional_grants=None):
        first = {"subject_id": subject_id, "capability": capability, "permission": permission,
                 "approval_required": approval_required, "client_id": client_id, "duration_seconds": duration_seconds}
        if additional_grants is not None and (not isinstance(additional_grants, list) or len(additional_grants) > 31):
            raise PermissionError("additional grants must be a bounded list of at most 31 exact entries")
        values = [first, *(additional_grants or [])]
        policy = self.invoker.policy_loader()
        if not isinstance(policy, GrantActionPolicy) or not policy.enabled:
            raise PermissionError("authority approval route is not enrolled")
        from datetime import timedelta
        now = self.clock()
        entries = []
        allowed = set(first)
        for entry in values:
            if (not isinstance(entry, dict) or set(entry) - allowed
                    or not {"subject_id", "capability", "client_id"} <= set(entry)):
                raise PermissionError("every grant requires explicit subject, capability and client")
            duration = entry.get("duration_seconds")
            duration = policy.document["maximum_grant_seconds"] if duration is None else duration
            if type(duration) is not int or not 60 <= duration <= policy.document["maximum_grant_seconds"]:
                raise PermissionError("finite grant duration exceeds the reviewed enrollment policy")
            cap = self.invoker.capabilities.get_current(capability_name=entry["capability"], allow_pilot=False)
            entries.append((CREATE, {"subject_id": entry["subject_id"], "capability": entry["capability"],
                "client_id": entry["client_id"], "permission": entry.get("permission", "execute"),
                "approval_required": entry.get("approval_required", True),
                "effective_from": now.isoformat(), "effective_until": (now + timedelta(seconds=duration)).isoformat(),
                "target_contract": contract_token(cap), "enrollment_policy_sha256": policy.digest}))
        return self._submit_batch(tuple(entries))

    def revoke(self, *, grant_id):
        policy = self.invoker.policy_loader()
        current = self.invoker.authority.grants.get(grant_id)
        if (not isinstance(policy, GrantActionPolicy) or not policy.enabled or current is None
                or not grant_id.startswith("grant_teams_") or current.status != "active"
                or current.effective_from is None or current.effective_until is None):
            raise PermissionError("an active finite grant from the signed Teams enrollment route is required")
        material = {"subject_id": current.subject_id, "capability": current.capability,
            "client_id": current.client_id, "permission": current.permission.value,
            "approval_required": current.approval_required,
            "effective_from": current.effective_from.isoformat(), "effective_until": current.effective_until.isoformat(),
            "target_contract": "existing-grant-sha256:" + grant_id.removeprefix("grant_teams_"),
            "enrollment_policy_sha256": policy.digest}
        check = {k: material[k] for k in _FIELDS if k not in {"target_contract", "enrollment_policy_sha256"}}
        check["organization_id"] = current.organization_id
        if "grant_teams_" + hashlib.sha256(_json(check).encode()).hexdigest() != grant_id:
            raise PermissionError("existing grant identifier does not match its exact material")
        return self._submit(REVOKE, material)
