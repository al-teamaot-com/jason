"""Exact JSON lifecycle and finite autonomy decisions through the existing Teams plan.

The local provider can only change the existing JSON registry or existing
promotion store. It cannot publish Root policy, grant provider authority, call a
provider, or mark a migration accepted. Absent enrollment remains disabled.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from typing import Callable

from autonomous_remediation.governed_local_state import canonical
from autonomous_remediation.playbook_autonomy_approval import PlaybookAutonomyApproval
from kernel.capabilities import CapabilityApproval, CapabilityLifecycle, CapabilityRisk
from kernel.execution_providers import ProviderApproval, ProviderHealth, ProviderLifecycle
from kernel.owner_authorization_policy import read_policy as read_owner_policy
from orchestrator.execution_plan import ExecutionPlan, PreparedExecutionPlan
from orchestrator.service import InvocationResult, ProviderOutcomeIndeterminate
from .autonomous_repair_deployment import _apply_capability, _provider
from .registry_approval_policy import contract_token
from .signed_owner_plan_context import SignedOwnerPlanContext

CAPABILITY = "playbook.json.manage"
PROVIDER = "jason_json_playbook_admin"
POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/json-playbook-admin-actions.json")
SELECTION_POLICY_PATH = Path("/etc/jason-owner-release/coordinated-readback/registered-json-selection-policy.json")
OPERATIONS = frozenset({"activate", "retire", "promote", "revoke_promotion"})
_FIELDS = {"operation", "playbook_id", "version", "fingerprint", "before",
           "enrollment_policy_sha256", "selections", "target_contracts",
           "promotion", "promotion_before", "reason"}


def _digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _text(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not any(c in value for c in ("*", "?", "[", "]"))
            and not any(ord(c) < 32 for c in value))


def _time(value):
    if not isinstance(value, str):
        raise PermissionError("canonical timezone-aware promotion time required")
    try:
        result = datetime.fromisoformat(value)
    except ValueError as exc:
        raise PermissionError("canonical promotion time required") from exc
    if result.tzinfo is None or result.isoformat() != value:
        raise PermissionError("canonical timezone-aware promotion time required")
    return result


@dataclass(frozen=True)
class JsonPlaybookAdminPolicy:
    document: dict

    @property
    def enabled(self):
        return self.document["enabled"]

    @property
    def digest(self):
        return _digest(self.document)


def validate_policy(document):
    fields = {"schema_version", "policy_version", "enabled", "organization_id",
              "maximum_promotion_seconds", "allowed_lifecycles"}
    if (not isinstance(document, dict) or set(document) != fields
            or document["schema_version"] != "1.0"
            or not _text(document["policy_version"]) or not _text(document["organization_id"])
            or type(document["enabled"]) is not bool
            or type(document["maximum_promotion_seconds"]) is not int
            or not 60 <= document["maximum_promotion_seconds"] <= 86400
            or not isinstance(document["allowed_lifecycles"], list)
            or not document["allowed_lifecycles"]
            or len(set(document["allowed_lifecycles"])) != len(document["allowed_lifecycles"])
            or set(document["allowed_lifecycles"]) - {"pilot", "production"}):
        raise PermissionError("invalid JSON administrative activation policy")
    return JsonPlaybookAdminPolicy(json.loads(canonical(document)))


def load_installed_policy():
    """Read only the fixed independently installed Root policy, without fallback."""
    try:
        for parent in POLICY_PATH.parents:
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError("untrusted JSON administrative policy directory")
        fd = os.open(POLICY_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            link = POLICY_PATH.lstat()
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != 0 or before.st_gid != 0
                    or stat.S_IMODE(before.st_mode) != 0o444 or before.st_nlink != 1
                    or (before.st_dev, before.st_ino) != (link.st_dev, link.st_ino)
                    or not 0 < before.st_size <= 32768):
                raise PermissionError("untrusted JSON administrative policy")
            raw = stream.read(32769)
            after = os.fstat(stream.fileno())
        if (len(raw) != before.st_size or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
            raise PermissionError("JSON administrative policy changed during read")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise PermissionError("duplicate JSON administrative policy key")
                result[key] = value
            return result
        return validate_policy(json.loads(raw, object_pairs_hook=unique))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        raise PermissionError("JSON administrative policy unavailable or invalid") from exc


def installed_selections():
    from .json_registered_shadow import ReviewedShadowPolicyFile
    policy = ReviewedShadowPolicyFile(SELECTION_POLICY_PATH)
    policy.legacy_ticket_holds()
    return policy.entries()


def register_actions(*, capabilities, providers, now, policy):
    if not isinstance(policy, JsonPlaybookAdminPolicy) or not policy.enabled:
        return False
    if (CAPABILITY in {c.capability_name for c in capabilities.list_all()}
            or PROVIDER in {p.provider_id for p in providers.list_all()}):
        raise PermissionError("JSON administrative registration overlaps an existing registry entry")
    prototype = _apply_capability(now)
    capabilities.register(replace(prototype, capability_name=CAPABILITY, version="1.0.0",
        display_name="Manage exact JSON playbook lifecycle and finite promotion",
        lifecycle_status=CapabilityLifecycle.ACTIVE, risk_level=CapabilityRisk.CRITICAL,
        business_purpose="Apply one original signed Owner decision to an immutable selected JSON version.",
        approval=CapabilityApproval(required=True, approver_classes=("owner",)),
        timeout_seconds=10, maximum_attempts=1, idempotency_key_required=True,
        input_schema_reference="schema://jason/json-playbook/manage/1.0",
        output_schema_reference="schema://jason/json-playbook/management-receipt/1.0",
        failure_behavior="Deny changed source, selected scope, signed decision, current authority or exact before-state.",
        evidence=replace(prototype.evidence,
            requirements=("original signed Owner Teams decision", "exact immutable version and before-state",
                          "consumed concrete plan"),
            verification_requirements=("atomic domain receipt", "independent exact state readback")),
        metadata={"provider_neutral": "true", "read_only": "false", "write_capability": "true",
                  "resource_types": "json_playbook", "operation": "manage",
                  "mcp_action_enabled": "false", "json_playbook_admin": "true"}))
    prototype_provider = _provider(now)
    providers.register(replace(prototype_provider, provider_id=PROVIDER,
        display_name="Jason existing JSON registry and promotion stores",
        lifecycle_status=ProviderLifecycle.AVAILABLE, health_status=ProviderHealth.HEALTHY,
        approval_status=ProviderApproval.APPROVED, capabilities=frozenset({CAPABILITY}),
        limits=replace(prototype_provider.limits, maximum_execution_seconds=10)))
    return True


@dataclass(frozen=True)
class JsonPlaybookAdminInvoker:
    handler: Callable
    authority: object
    registry: object
    autonomy_store: object
    execution_ledger: object
    capabilities: object
    policy_loader: Callable = load_installed_policy
    owner_loader: Callable = read_owner_policy
    selection_loader: Callable = installed_selections
    clock: Callable = lambda: datetime.now(timezone.utc)

    def _context(self, request, *, historical=False):
        return SignedOwnerPlanContext(self.handler, self.execution_ledger, self.owner_loader,
            self.authority, self.clock).verify(request, historical=historical)

    def _selections(self, document):
        result = []
        for entry in self.selection_loader():
            selected = entry.selection
            if selected.playbook_id != document.playbook_id:
                continue
            if selected.version != document.version or selected.fingerprint != document.fingerprint:
                raise PermissionError("another selected version would be changed by this activation")
            result.append({"playbook_id": selected.playbook_id, "version": selected.version,
                "fingerprint": selected.fingerprint, "client_id": selected.client_id,
                "target_id": selected.target_id, "enabled": entry.enabled,
                "allowed_read_capabilities": sorted(selected.allowed_read_capabilities),
                "selector_context": dict(entry.selector_context)})
        if not result:
            raise PermissionError("an independently published exact Root selection is required")
        return sorted(result, key=lambda item: (item["client_id"], item["target_id"]))

    def _contracts(self, document):
        result = {}
        for name in document.capabilities:
            capability = self.capabilities.get_current(capability_name=name, allow_pilot=False)
            if (capability.lifecycle_status is not CapabilityLifecycle.ACTIVE
                    or capability.risk_level is CapabilityRisk.CRITICAL
                    or capability.metadata.get("native_objective") == "true"
                    or name in {CAPABILITY, "authority.grant.create", "authority.grant.revoke"}):
                raise PermissionError("JSON administrative promotion cannot create administrative or native authority")
            result[name] = contract_token(capability)
        return result

    @staticmethod
    def _writes(document):
        return sorted({step["capability"] for step in document.payload["steps"]
            if step.get("type") in {"remediation", "document"} and step.get("capability")})

    def _candidate(self, request, *, historical=False):
        args = dict(request.arguments)
        policy = self.policy_loader()
        owner = self.owner_loader()
        if (not isinstance(policy, JsonPlaybookAdminPolicy) or not policy.enabled
                or set(args) != _FIELDS or args["operation"] not in OPERATIONS
                or args["enrollment_policy_sha256"] != policy.digest
                or request.capability_name != CAPABILITY or request.capability_version != "1.0.0"
                or request.client_id is not None or request.permission_mode != "execute"
                or request.requester_kind != "service" or not owner.enabled
                or request.organization_id != owner.organization
                or policy.document["organization_id"] != owner.organization):
            raise PermissionError("exact enrolled JSON administrative service request required")
        if any(not _text(args[key]) for key in ("playbook_id", "version")):
            raise PermissionError("exact playbook and version required")
        stored = self.registry.get(args["playbook_id"], args["version"])
        if stored is None or stored.document.fingerprint != args["fingerprint"]:
            raise PermissionError("exact staged immutable document is unavailable or changed")
        document = stored.document
        operation = args["operation"]
        if not isinstance(args["before"], dict) or set(args["before"]) != {"target", "active"}:
            raise PermissionError("exact registry before-state required")
        if operation in {"activate", "promote"}:
            if (document.lifecycle not in policy.document["allowed_lifecycles"]
                    or not isinstance(args["selections"], list) or not args["selections"]
                    or not isinstance(args["target_contracts"], dict)
                    or set(args["target_contracts"]) != set(document.capabilities)):
                raise PermissionError("reviewed JSON selection and exact capability contracts required")
            if not historical and (args["selections"] != self._selections(document)
                                   or args["target_contracts"] != self._contracts(document)):
                raise PermissionError("reviewed selection or capability contract changed")
        elif args["selections"] != [] or args["target_contracts"] != {}:
            raise PermissionError("removal cannot add a selection or capability")
        if operation in {"activate", "retire"}:
            if args["promotion"] is not None or args["promotion_before"] is not None or args["reason"] is not None:
                raise PermissionError("lifecycle action cannot carry a hidden promotion")
        elif operation == "promote":
            promotion = args["promotion"]
            keys = {"approval_id", "policy_id", "allowed_capabilities", "effective_from", "effective_until"}
            if not isinstance(promotion, dict) or set(promotion) != keys or args["reason"] is not None:
                raise PermissionError("exact finite promotion material required")
            start, end = _time(promotion["effective_from"]), _time(promotion["effective_until"])
            if (promotion["policy_id"] != "playbook-autonomy:" + document.playbook_id
                    or promotion["allowed_capabilities"] != self._writes(document)
                    or not promotion["allowed_capabilities"] or not isinstance(args["promotion_before"], list)
                    or end <= start or (end - start).total_seconds() > policy.document["maximum_promotion_seconds"]):
                raise PermissionError("promotion must bind this exact JSON version, writes and finite duration")
            material = {key: value for key, value in promotion.items() if key != "approval_id"}
            material.update(playbook_id=document.playbook_id, version=document.version,
                fingerprint=document.fingerprint, organization_id=request.organization_id)
            if promotion["approval_id"] != "pbauto_teams_" + _digest(material):
                raise PermissionError("promotion identifier does not match approved material")
            if not historical and not start <= self.clock() < end:
                raise PermissionError("finite promotion is not currently effective")
        else:
            if (not isinstance(args["promotion"], dict) or not isinstance(args["promotion_before"], list)
                    or not _text(args["reason"])):
                raise PermissionError("exact existing promotion and revocation reason required")
            record = self.autonomy_store._decode(canonical(args["promotion"]))
            if (record.playbook_id != document.playbook_id or record.playbook_version != document.version
                    or record.status != "approved"):
                raise PermissionError("revocation must bind the exact existing approval")
        return document

    def _check_before(self, request):
        args = request.arguments
        if self.registry.lifecycle_binding(args["playbook_id"], args["version"]) != args["before"]:
            raise PermissionError("JSON lifecycle changed since the exact approval request")
        operation = args["operation"]
        target = args["before"]["target"]
        if operation == "activate" and target["state"] == "active":
            raise PermissionError("JSON version is already active; no lifecycle change required")
        if operation == "retire" and (target["state"] != "active" or args["before"]["active"] != target):
            raise PermissionError("retirement must bind the exact currently active JSON version")
        if operation in {"promote", "revoke_promotion"}:
            promotion = args["promotion"]
            scope = self.autonomy_store.scope_binding(playbook_id=args["playbook_id"],
                playbook_version=args["version"], policy_id=promotion["policy_id"])
            if scope != args["promotion_before"]:
                raise PermissionError("exact promotion scope changed since review")
            if operation == "promote":
                if target["state"] not in {"draft", "active"}:
                    raise PermissionError("new promotion requires a staged or active JSON version")
                if any(item["status"] == "approved" and
                       (item["expires_at"] is None or self.clock() < _time(item["expires_at"])) for item in scope):
                    raise PermissionError("an active approval already occupies this exact JSON scope")
            elif self.autonomy_store.get(promotion["approval_id"]) != self.autonomy_store._decode(canonical(promotion)):
                raise PermissionError("exact approval to revoke changed")

    def _plan(self, request):
        args = request.arguments
        return ExecutionPlan(principal_id=request.principal_id, organization_id=request.organization_id,
            client_id=None, canonical_capability=CAPABILITY, selected_provider_id=PROVIDER,
            provider_capability=CAPABILITY, action_method="LOCAL_JSON_PLAYBOOK_STATE",
            resource_type="json_playbook", resource_identifier=args["playbook_id"] + "@" + args["version"],
            normalized_path="/json-playbooks/" + args["playbook_id"] + "/" + args["version"],
            normalized_payload=dict(args))

    def _proof(self, request, parent, accepted):
        return {"execution_id": request.execution_id, "child_approval_id": request.approval_id,
            "parent_approval_id": parent, "plan_fingerprint": self.handler().proposals.require(parent).plan_fingerprint,
            "execution_plan_fingerprint": self._plan(request).fingerprint,
            "authentication_evidence_hash": accepted.authentication_evidence_hash,
            "requester_id": request.principal_id, "owner_id": accepted.decided_by,
            "operation": request.arguments["operation"], "arguments_sha256": _digest(dict(request.arguments))}

    def prepare_execution_plan(self, *, request, resolution):
        if resolution.selected_provider_id != PROVIDER:
            raise PermissionError("unregistered JSON administrative provider")
        self._context(request)
        self._candidate(request)
        self._check_before(request)
        return PreparedExecutionPlan(self._plan(request))

    def invoke_execution_plan(self, *, request, resolution, prepared):
        expected = self.prepare_execution_plan(request=request, resolution=resolution)
        if prepared.plan.fingerprint != expected.plan.fingerprint:
            raise PermissionError("prepared JSON management plan changed")
        self.execution_ledger.verify_execution_plan(request, expected.plan)
        parent, accepted = self._context(request)
        self._candidate(request)
        args = request.arguments
        operation = args["operation"]
        proof = self._proof(request, parent, accepted)
        if operation == "activate":
            self.registry.activate(args["playbook_id"], args["version"], actor=accepted.decided_by,
                expected_fingerprint=args["fingerprint"], governed_context=proof, expected_before=args["before"])
        elif operation == "retire":
            self.registry.retire(args["playbook_id"], actor=accepted.decided_by,
                governed_context=proof, expected_before=args["before"])
        else:
            now = self.clock()
            material = args["promotion"]
            prior = None
            if operation == "promote":
                record = PlaybookAutonomyApproval(approval_id=material["approval_id"],
                    playbook_id=args["playbook_id"], playbook_version=args["version"],
                    policy_id=material["policy_id"], allowed_capabilities=tuple(material["allowed_capabilities"]),
                    approved_by=accepted.decided_by, approved_at=accepted.decided_at,
                    expires_at=_time(material["effective_until"]))
            else:
                prior = self.autonomy_store._decode(canonical(material))
                record = replace(prior, status="revoked", revoked_by=accepted.decided_by,
                    revoked_at=now, revoke_reason=args["reason"])
            # Registry and promotions live in existing separate SQLite stores.
            # Hold the registry writer lock while rechecking and committing the
            # promotion; all such code uses registry -> promotion lock order.
            # A crash can leave only the atomic promotion effect/receipt. Recovery
            # reads that original receipt and never replays or extends permission.
            with self.registry._atomic_change():
                self._context(request)
                self._candidate(request)
                self._check_before(request)
                self.autonomy_store.apply_governed(record=record, expected_record=prior,
                    expected_scope=args["promotion_before"], governed_context=proof, now=now)
                output = self._readback(request, parent, accepted)
            return InvocationResult(output=output, attempts=1)
        return InvocationResult(output=self._readback(request, parent, accepted), attempts=1)

    def _readback(self, request, parent, accepted):
        args = request.arguments
        operation = args["operation"]
        proof = self._proof(request, parent, accepted)
        if operation in {"activate", "retire"}:
            receipt = self.registry.governed_lifecycle_receipt(request.execution_id)
            if (receipt is None or receipt.get("proof") != proof or receipt.get("before") != args["before"]
                    or receipt.get("after") != self.registry.lifecycle_binding(args["playbook_id"], args["version"])):
                raise ProviderOutcomeIndeterminate("atomic JSON lifecycle receipt or current state does not match")
            target = receipt["after"]["target"]
            if (target["state"] != ("active" if operation == "activate" else "retired")
                    or (operation == "activate" and (receipt["after"]["active"] != target
                                                     or target["activated_by"] != accepted.decided_by))
                    or (operation == "retire" and receipt["after"]["active"] is not None)):
                raise ProviderOutcomeIndeterminate("exact JSON lifecycle effect was not observed")
        else:
            receipt = self.autonomy_store.governed_receipt(request.execution_id)
            prior = None if operation == "promote" else args["promotion"]
            if (receipt is None or receipt.get("proof") != proof
                    or receipt.get("before") != {"record": prior, "scope": args["promotion_before"]}):
                raise ProviderOutcomeIndeterminate("atomic promotion receipt does not bind the signed plan")
            record = self.autonomy_store.get(args["promotion"]["approval_id"])
            if record is None:
                raise ProviderOutcomeIndeterminate("exact promotion record is absent")
            current = {"record": json.loads(self.autonomy_store._encode(record)),
                "scope": self.autonomy_store.scope_binding(playbook_id=record.playbook_id,
                    playbook_version=record.playbook_version, policy_id=record.policy_id)}
            if receipt.get("after") != current:
                raise ProviderOutcomeIndeterminate("promotion changed after the recorded effect")
            if operation == "promote":
                material = args["promotion"]
                expected = PlaybookAutonomyApproval(material["approval_id"], args["playbook_id"],
                    args["version"], material["policy_id"], tuple(material["allowed_capabilities"]),
                    accepted.decided_by, accepted.decided_at, _time(material["effective_until"]))
                if record != expected:
                    raise ProviderOutcomeIndeterminate("promotion effect differs from exact approved material")
            else:
                original = self.autonomy_store._decode(canonical(prior))
                if (record.status != "revoked" or record.revoked_by != accepted.decided_by
                        or record.revoke_reason != args["reason"] or record.revoked_at is None
                        or not accepted.decided_at <= record.revoked_at <= self.clock()
                        or replace(record, status=original.status, revoked_by=original.revoked_by,
                            revoked_at=original.revoked_at, revoke_reason=original.revoke_reason) != original):
                    raise ProviderOutcomeIndeterminate("exact approval revocation was not observed")
        return {"status": "verified", "operation": operation, "playbook_id": args["playbook_id"],
            "version": args["version"], "fingerprint": args["fingerprint"],
            "approval_id": parent, "execution_id": request.execution_id,
            "receipt_sha256": _digest(receipt), "verified_at": self.clock().isoformat(),
            "provider_authority_changed": False, "operational_acceptance_changed": False}

    def readback(self, request):
        parent, accepted = self._context(request)
        self._candidate(request, historical=True)
        self.execution_ledger.verify_execution_plan(request, self._plan(request))
        return self._readback(request, parent, accepted)

    def historical_receipt(self, request):
        """Resolve only an already committed exact effect; never renew or dispatch."""
        from .universal_plan_continuation import HistoricalReadOnlyReceipt
        parent, accepted = self._context(request, historical=True)
        self._candidate(request, historical=True)
        plan = self._plan(request)
        evidence = self.execution_ledger.evidence(request.approval_id)
        if (evidence.get("execution_id") != request.execution_id
                or evidence.get("correlation_id") != request.correlation_id
                or evidence.get("execution_plan_fingerprint") != plan.fingerprint
                or json.loads(evidence.get("execution_plan_json") or "{}") != plan.canonical_material()):
            raise PermissionError("historical JSON receipt lacks the exact consumed concrete plan")
        try:
            output = self._readback(request, parent, accepted)
        except ProviderOutcomeIndeterminate:
            return None
        return HistoricalReadOnlyReceipt(parent_approval_id=parent, child_approval_id=request.approval_id,
            execution_id=request.execution_id, plan_fingerprint=self.handler().proposals.require(parent).plan_fingerprint,
            execution_plan_fingerprint=plan.fingerprint, output=output)

    def invoke(self, **kwargs):
        raise PermissionError("original signed consumed concrete plan required")


@dataclass(frozen=True)
class JsonPlaybookAdminWorkflow:
    issuer: object
    invoker: JsonPlaybookAdminInvoker
    principal: object
    clock: Callable = lambda: datetime.now(timezone.utc)

    def _material(self, operation, playbook_id, version, *, expected_fingerprint=None,
                  duration_seconds=1800, promotion=None, reason=None):
        policy = self.invoker.policy_loader()
        if not isinstance(policy, JsonPlaybookAdminPolicy) or not policy.enabled:
            raise PermissionError("JSON administrative approval route is not enrolled")
        stored = self.invoker.registry.get(playbook_id, version)
        if stored is None or (expected_fingerprint is not None and stored.document.fingerprint != expected_fingerprint):
            raise PermissionError("exact staged immutable JSON version required")
        document = stored.document
        args = {"operation": operation, "playbook_id": playbook_id, "version": version,
            "fingerprint": document.fingerprint, "before": self.invoker.registry.lifecycle_binding(playbook_id, version),
            "enrollment_policy_sha256": policy.digest,
            "selections": self.invoker._selections(document) if operation in {"activate", "promote"} else [],
            "target_contracts": self.invoker._contracts(document) if operation in {"activate", "promote"} else {},
            "promotion": None, "promotion_before": None, "reason": reason}
        if operation == "promote":
            if type(duration_seconds) is not int or not 60 <= duration_seconds <= policy.document["maximum_promotion_seconds"]:
                raise PermissionError("finite promotion duration exceeds the enrolled boundary")
            start = self.clock()
            material = {"policy_id": "playbook-autonomy:" + playbook_id,
                "allowed_capabilities": self.invoker._writes(document),
                "effective_from": start.isoformat(),
                "effective_until": (start + timedelta(seconds=duration_seconds)).isoformat()}
            identity = {**material, "playbook_id": playbook_id, "version": version,
                "fingerprint": document.fingerprint, "organization_id": self.principal.organization_id}
            args["promotion"] = {**material, "approval_id": "pbauto_teams_" + _digest(identity)}
        elif operation == "revoke_promotion":
            args["promotion"] = json.loads(self.invoker.autonomy_store._encode(promotion))
        if args["promotion"] is not None:
            args["promotion_before"] = self.invoker.autonomy_store.scope_binding(
                playbook_id=playbook_id, playbook_version=version, policy_id=args["promotion"]["policy_id"])
        return args

    def _submit(self, materials):
        from decimal import Decimal
        from uuid import uuid4
        from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
        from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
        if not isinstance(materials, tuple) or not 1 <= len(materials) <= 2:
            raise PermissionError("one exact JSON change or its promotion and activation pair required")
        requests = []
        for material in materials:
            identifier = "json-playbook-admin-" + uuid4().hex
            request = OrchestrationRequest(execution_id=identifier, correlation_id=identifier,
                principal_id=self.principal.principal_id, organization_id=self.principal.organization_id,
                capability_name=CAPABILITY, capability_version="1.0.0", requested_mode="deterministic",
                orchestration_mode=OrchestrationMode.EXECUTE, authority_allowed=False, approval_present=False,
                risk="critical", data_handling=DataHandlingPolicy("internal", False, retention_allowed=True),
                budget=ExecutionBudget(Decimal("0"), maximum_attempts=1), arguments=material,
                client_id=None, requester_kind="service", permission_mode="execute", idempotency_key=identifier)
            self.invoker._candidate(request)
            self.invoker._check_before(request)
            requests.append(request)
        first = materials[0]
        if any((m["playbook_id"], m["version"], m["fingerprint"]) !=
               (first["playbook_id"], first["version"], first["fingerprint"]) for m in materials):
            raise PermissionError("a combined JSON plan must concern one exact immutable version")
        operations = [m["operation"] for m in materials]
        if len(operations) == 2 and operations != ["promote", "activate"]:
            raise PermissionError("only promotion then activation may be combined")
        targets = ", ".join(f'{x["client_id"]}/{x["target_id"]}' for x in first["selections"]) or "removal only"
        active = first["before"]["active"]
        prior = "none" if active is None else active["version"] + " SHA256 " + active["fingerprint"]
        summary = (f'{", ".join(operations)} {first["playbook_id"]}@{first["version"]}; '
                   f'SHA256 {first["fingerprint"]}; prior active {prior}; client/target {targets}')
        for material in materials:
            if material["promotion"] is not None:
                promotion = material["promotion"]
                summary += ("; exact writes " + ", ".join(promotion["allowed_capabilities"])
                    + "; promotion " + promotion["approval_id"]
                    + "; expires " + (promotion.get("effective_until") or str(promotion.get("expires_at"))))
            if material["reason"]:
                summary += "; reason " + material["reason"]
        if any(m["operation"] == "promote" for m in materials):
            summary += "; permission covers this version's listed writes; Root selection separately limits current targets"
        if len(summary) > 1200:
            raise PermissionError("exact JSON scope exceeds the shared approval card review size")
        policy = self.issuer.policy.for_organization(self.principal.organization_id)
        result = self.issuer.submit_service_plan(requests=tuple(requests), principal=self.principal,
            title="Review exact JSON playbook change", summary=summary, production=True,
            ttl_seconds=min(1800, policy["max_ttl_seconds"]))
        return {**result, "playbook_id": first["playbook_id"], "version": first["version"],
            "fingerprint": first["fingerprint"], "requested_operations": operations,
            "registry_changed": False, "promotion_changed": False}

    def activate(self, *, playbook_id, version, expected_fingerprint=None):
        return self._submit((self._material("activate", playbook_id, version,
            expected_fingerprint=expected_fingerprint),))

    def retire(self, *, playbook_id):
        current = self.invoker.registry.active(playbook_id)
        if current is None:
            raise PermissionError("an exact currently active JSON version is required")
        return self._submit((self._material("retire", playbook_id, current.document.version),))

    def promote(self, *, playbook_id, version, duration_seconds=1800):
        return self._submit((self._material("promote", playbook_id, version,
            duration_seconds=duration_seconds),))

    def revoke_promotion(self, *, approval_id, reason="owner_revoked"):
        record = self.invoker.autonomy_store.get(approval_id)
        if record is None or record.status != "approved":
            raise PermissionError("an exact existing approval is required")
        return self._submit((self._material("revoke_promotion", record.playbook_id,
            record.playbook_version, promotion=record, reason=reason),))

    def promote_and_activate(self, *, playbook_id, version, duration_seconds=1800, expected_fingerprint=None):
        return self._submit((
            self._material("promote", playbook_id, version, duration_seconds=duration_seconds,
                expected_fingerprint=expected_fingerprint),
            self._material("activate", playbook_id, version, expected_fingerprint=expected_fingerprint)))
