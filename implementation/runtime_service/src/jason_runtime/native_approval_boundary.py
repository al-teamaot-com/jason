"""Native enrollment in the existing universal plan service.

Root owns exact reviewed profiles, card delivery, original decision
verification, one-use claims and readback. The normal canonical plan DB
and Central Orchestrator remain the only business approval and
continuation path. No signing credential, new approval endpoint or grant.
"""
from dataclasses import dataclass
import re
import json
import os
from pathlib import Path
import stat
from datetime import datetime, timezone

from kernel.capabilities import CapabilityLifecycle
from kernel.native_release_selection import (
    RELEASE_OPERATIONS, PRODUCTION_CONTRACT, release_components, release_selector, component_rows,
)

from orchestrator.approval_delivery import ApprovalDeliveryReceipt


def requires_native_enrollment(steps, capabilities):
    """Derive routing from registered contracts and immutable plan material.

    An argument can never opt an ordinary capability into native execution.
    Conversely a native contract (or its retained profile binding) cannot
    fall back to ordinary delivery after a registry/configuration change.
    """
    flags = []
    for step in steps:
        args = step.arguments
        bound = "native_profile_sha256" in args
        registered = False
        if capabilities is not None:
            cap = capabilities.get_current(capability_name=step.capability_name,
                                           allow_pilot=True)
            registered = cap.metadata.get("native_objective") == "true"
            if registered and (cap.lifecycle_status is not CapabilityLifecycle.ACTIVE
                               or cap.capability_name != step.capability_name
                               or cap.version != step.capability_version):
                raise PermissionError("native capability contract is not active and exact")
        if bound or registered:
            if (not registered or not bound or
                    type(args["native_profile_sha256"]) is not str or
                    re.fullmatch(r"[0-9a-f]{64}", args["native_profile_sha256"]) is None):
                raise PermissionError("native plan requires current exact registered profile")
            if (step.requester_kind != "service" or step.permission_mode != "execute"
                    or step.client_id is not None or step.risk != "critical"):
                raise PermissionError("native objective requester or authority scope changed")
        flags.append(registered)
    if any(flags) and not all(flags):
        raise PermissionError("native and ordinary steps require separately reviewed plans")
    if any(flags) and len({s.arguments["native_profile_sha256"] for s in steps}) != 1:
        raise PermissionError("native plan must match one exact reviewed profile")
    return any(flags)


@dataclass(frozen=True, slots=True)
class NativeApprovalBoundary:
    """Transport adapter to the already governed native enrollment consumer."""
    client: object
    clock: object
    contracts: tuple[tuple[str, str], ...] = ()
    requester_identity_id: str | None = None
    policy_digest: str | None = None
    # Registration actually loaded by this retained application, not current disk state.
    source_sha: str | None = None
    release_components: tuple[tuple[str, str], ...] = ()

    def stage(self, *, proposal, requests, pending):
        if len(pending.authorized_approver_ids) != 1:
            raise PermissionError("native enrollment requires one exact authorized Owner")
        return self.client.stage(proposal=proposal, requests=requests, pending=pending)

    def deliver(self, request):
        result = self.client.call("deliver", approval_id=request.approval_id)
        message = result.get("provider_message_id")
        if (result.get("approval_id") != request.approval_id
                or type(message) is not str or not message
                or message.startswith("accepted:") or any(c.isspace() for c in message)):
            raise PermissionError("native delivery is not independently verified")
        return ApprovalDeliveryReceipt("microsoft_teams", message, self.clock())

    def record_delivery(self, *, approval_id, receipt):
        result = self.client.record_delivery(approval_id=approval_id, receipt=receipt)
        if (result.get("approval_id") != approval_id
                or result.get("delivery_recorded") is not True):
            raise PermissionError("native delivery was not confirmed")

    def admit(self, *, proposal, signed_envelope):
        result = self.client.call("admit", approval_id=proposal.approval_id,
                                  signed_envelope=signed_envelope)
        if (result.get("approval_id") != proposal.approval_id
                or result.get("plan_fingerprint") != proposal.plan_fingerprint
                or result.get("owner_decision_recorded") is not True):
            raise PermissionError("native original decision did not match exact plan")
        return result

# These are fixed deployment ports, not request-selected paths. The result
# directory and registration are on the existing Root-owned read-only mount.
REGISTRATION = Path("/etc/jason-owner-release/coordinated-readback/owner-objective-registration.json")
RESULTS = REGISTRATION.parent / "owner-objective-results"
SPOOL = Path("/var/lib/jason/authority/owner-objective-inbox")
CONTRACTS = {
    "coordinated-release": ("release.production.native.promote", "1.0.0"),
    "coordinated-controller": ("release.controller.maintenance.upgrade", "1.0.0"),
    "approval-infrastructure": ("release.approval.maintenance.refresh", "1.0.0"),
}
# Source support is not admission. Only the installed Root-custodied registration
# may replace the existing maintenance contract with this separately reviewed one.
MAINTENANCE_V2 = ("release.approval.maintenance.refresh", "2.0.0")
PRODUCTION_V2 = ("release.production.native.promote", "2.0.0")
TICKET_CORE_PRODUCTION_RELEASE = (
    "RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", "ticket-core-policy-consumer-release-v1")
JSON_REGISTRY_ALIGNMENT = (
    "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS", "json-registry-consumer-alignment-v1")
EXTERNAL_JSON_SELECTION_PUBLICATION = (
    "PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION", "external-ticket-json-selection-v1")
ROOT_JSON_POLICY_PUBLICATION = (
    "PUBLISH-EXACT-ROOT-JSON-POLICY", "root-json-policy-publication-v1")
BOUNDED_ENGINEERING_ACTIVATION = (
    "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW",
    "bounded-engineering-activation-v1")
PRODUCTION_V2_SCOPES = dict((
    TICKET_CORE_PRODUCTION_RELEASE, JSON_REGISTRY_ALIGNMENT,
    EXTERNAL_JSON_SELECTION_PUBLICATION, ROOT_JSON_POLICY_PUBLICATION,
    BOUNDED_ENGINEERING_ACTIVATION))
PRODUCTION_SAME_SOURCE_ACTIONS = frozenset({
    JSON_REGISTRY_ALIGNMENT[0], EXTERNAL_JSON_SELECTION_PUBLICATION[0],
    ROOT_JSON_POLICY_PUBLICATION[0]})
SUPPORTED_CONTRACTS = frozenset((*CONTRACTS.values(), MAINTENANCE_V2, PRODUCTION_V2))
JSON_SELECTION_PUBLICATION = (
    "PUBLISH-EXACT-REGISTERED-JSON-SELECTION", "registered-json-selection-v1")
MAINTENANCE_ANCHOR_SUCCESSOR = (
    "UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR", "maintenance-anchor-successor-v1")
JSON_PLAYBOOK_ADMIN_ENROLLMENT = (
    "ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION", "json-playbook-admin-enrollment-v1")
ISOLATED_PARTNER_PILOT = (
    "LAUNCH-EXACT-ISOLATED-PARTNER-PILOT", "isolated-partner-pilot-launch-v1")
MAINTENANCE_V2_SCOPES = {
    ISOLATED_PARTNER_PILOT[0]: ISOLATED_PARTNER_PILOT[1],
    "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY": "authority-enrollment-v1",
    "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE": "native-approval-closure-v2",
    JSON_SELECTION_PUBLICATION[0]: JSON_SELECTION_PUBLICATION[1],
    MAINTENANCE_ANCHOR_SUCCESSOR[0]: MAINTENANCE_ANCHOR_SUCCESSOR[1],
    JSON_PLAYBOOK_ADMIN_ENROLLMENT[0]: JSON_PLAYBOOK_ADMIN_ENROLLMENT[1],
}
# Exact policy/data enrollment can have effects without changing source revision.
# Code refresh and independent-anchor replacement retain distinct rollback source.
MAINTENANCE_SAME_SOURCE_ACTIONS = frozenset({
    "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", JSON_SELECTION_PUBLICATION[0],
    JSON_PLAYBOOK_ADMIN_ENROLLMENT[0],
})


def admitted_component_contract(boundary, component):
    if component in CONTRACTS:
        name = CONTRACTS[component][0]
    else:
        release_selector(boundary.release_components, component)
        name = PRODUCTION_CONTRACT[0]
    matches = tuple(c for c in boundary.contracts if c[0] == name)
    if len(matches) != 1 or matches[0] not in SUPPORTED_CONTRACTS:
        raise PermissionError("one independently admitted native contract required")
    if component not in CONTRACTS and matches[0] != PRODUCTION_CONTRACT:
        raise PermissionError("enrolled release requires the exact production contract")
    return matches[0]


def admitted_component_selector(boundary, component):
    return release_selector(boundary.release_components, component)


def validate_reviewed_contract_arguments(contract, arguments):
    if (contract == PRODUCTION_V2 and isinstance(arguments, dict)
            and (arguments.get("action_id"), arguments.get("scope_schema_id"))
                in RELEASE_OPERATIONS.values()):
        fields = {"component_id", "candidate_sha", "rollback_sha", "scope_sha256",
                  "manifest_sha256", "release_policy_sha256", "action_id", "scope_schema_id"}
        if (set(arguments) != fields or not all(isinstance(v, str) for v in arguments.values())
                or not re.fullmatch(r"[a-z][a-z0-9-]{2,63}", arguments["component_id"])
                or arguments["component_id"] in CONTRACTS
                or any(re.fullmatch(r"[0-9a-f]{40}", arguments[k]) is None
                       for k in ("candidate_sha", "rollback_sha"))
                or arguments["candidate_sha"] == arguments["rollback_sha"]
                or any(re.fullmatch(r"[0-9a-f]{64}", arguments[k]) is None
                       for k in ("scope_sha256", "manifest_sha256", "release_policy_sha256"))):
            raise PermissionError("exact enrolled production operation required")
        return
    if contract == PRODUCTION_V2:
        fields = {"component_id", "candidate_sha", "rollback_sha", "scope_sha256", "manifest_sha256",
                  "action_id", "scope_schema_id"}
        publication = (isinstance(arguments, dict) and
            (arguments.get("action_id"), arguments.get("scope_schema_id")) in (
                EXTERNAL_JSON_SELECTION_PUBLICATION, ROOT_JSON_POLICY_PUBLICATION))
        if publication:
            fields.add("selection_policy_sha256")
        if (not isinstance(arguments, dict) or set(arguments) != fields
                or not all(isinstance(value, str) for value in arguments.values())
                or arguments.get("component_id") != "coordinated-release"
                or PRODUCTION_V2_SCOPES.get(arguments.get("action_id")) != arguments.get("scope_schema_id")
                or any(re.fullmatch(r"[0-9a-f]{40}", arguments[key]) is None
                       for key in ("candidate_sha", "rollback_sha"))
                or (arguments["candidate_sha"] == arguments["rollback_sha"]
                    and arguments["action_id"] not in PRODUCTION_SAME_SOURCE_ACTIONS)
                or any(re.fullmatch(r"[0-9a-f]{64}", arguments[key]) is None
                       for key in ("scope_sha256", "manifest_sha256"))
                or (publication and re.fullmatch(r"[0-9a-f]{64}", arguments["selection_policy_sha256"]) is None)
                or arguments["manifest_sha256"] != arguments["scope_sha256"]):
            raise PermissionError("exact independently admitted production action and scope required")
        return
    if contract != MAINTENANCE_V2:
        # Exact one-use first-trust V1 registration only. This is NOT a
        # generic v1 action or authority expansion: the independently sealed
        # Root first-trust source supplies the profile and original signed
        # Teams decision. Every other typed V1 action still fails closed.
        if (contract == CONTRACTS["approval-infrastructure"]
                and isinstance(arguments, dict)
                and (arguments.get("action_id"), arguments.get("scope_schema_id")) ==
                    ("ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                     "initial-independent-anchor-admission-v1")):
            fields = {"component_id", "candidate_sha", "rollback_sha",
                      "scope_sha256", "manifest_sha256",
                      "action_id", "scope_schema_id"}
            if (set(arguments) != fields
                    or arguments["component_id"] != "approval-infrastructure"
                    or any(not isinstance(arguments[k], str) for k in fields)
                    or any(re.fullmatch(r"[0-9a-f]{40}",arguments[k]) is None
                           for k in ("candidate_sha", "rollback_sha"))
                    or arguments["candidate_sha"] == arguments["rollback_sha"]
                    or any(re.fullmatch(r"[0-9a-f]{64}",arguments[k]) is None
                           for k in ("scope_sha256", "manifest_sha256"))):
                raise PermissionError("exact original signed Teams first-trust V1 scope required")
            return
        if any(key in arguments for key in ("action_id", "scope_schema_id",
                                            "selection_policy", "selection_policy_sha256")):
            raise PermissionError("versioned maintenance scope requires independent v2 admission")
        return
    fields = {"component_id", "candidate_sha", "rollback_sha", "scope_sha256",
              "manifest_sha256", "action_id", "scope_schema_id"}
    publication = (isinstance(arguments, dict) and
        (arguments.get("action_id"), arguments.get("scope_schema_id")) == JSON_SELECTION_PUBLICATION)
    if publication:
        fields.add("selection_policy_sha256")
    if (not isinstance(arguments, dict) or set(arguments) != fields
            or not all(isinstance(value, str) for value in arguments.values())
            or arguments["component_id"] != "approval-infrastructure"
            or MAINTENANCE_V2_SCOPES.get(arguments["action_id"]) != arguments["scope_schema_id"]
            or any(not isinstance(arguments[k], str) or re.fullmatch(r"[0-9a-f]{40}", arguments[k]) is None
                   for k in ("candidate_sha", "rollback_sha"))
            or any(not isinstance(arguments[k], str) or re.fullmatch(r"[0-9a-f]{64}", arguments[k]) is None
                   for k in ("scope_sha256", "manifest_sha256"))
            or (publication and re.fullmatch(r"[0-9a-f]{64}", arguments["selection_policy_sha256"]) is None)
            or (arguments["candidate_sha"] == arguments["rollback_sha"]
                and arguments["action_id"] not in MAINTENANCE_SAME_SOURCE_ACTIONS)):
        raise PermissionError("exact reviewed v2 maintenance action and scope required")


def parse_registration(raw):
    data = json.loads(raw)
    fields = {"schema_version", "ready", "source_sha", "policy_digest", "requester_identity_id", "contracts"}
    if isinstance(data, dict) and data.get("schema_version") == "3.0":
        fields.add("release_components")
    if (not isinstance(data, dict) or set(data) != fields
            or data["schema_version"] not in ("2.0", "3.0") or data["ready"] is not True
            or data["requester_identity_id"] != "jason-autonomy-worker"
            or not re.fullmatch(r"[0-9a-f]{40}", data["source_sha"])
            or not re.fullmatch(r"[0-9a-f]{64}", data["policy_digest"])
            or not isinstance(data["contracts"], list) or not data["contracts"]
            or any(not isinstance(x, list) or tuple(x) not in SUPPORTED_CONTRACTS
                   for x in data["contracts"])
            or len({x[0] for x in data["contracts"]}) != len(data["contracts"])):
        raise PermissionError("invalid native objective registration")
    if data["schema_version"] == "3.0":
        release_components(data["release_components"])
        if list(PRODUCTION_CONTRACT) not in data["contracts"]:
            raise PermissionError("component registration requires admitted production contract")
    return data


def read_registration(path=REGISTRATION, *, uid=0):
    # Root custody is checked on the opened file; a symlink is never treated
    # as an absent registration. Ordinary deployments with no file stay off.
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                or info.st_gid != uid or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o444
                or not 0 < info.st_size <= 4096):
            raise PermissionError("untrusted native objective registration")
        raw = stream.read(4097)
        if len(raw) != info.st_size:
            raise PermissionError("native objective registration changed")
    return parse_registration(raw)


def load_installed_native_boundary(settings):
    data = read_registration()
    if data is None:
        return None
    from .universal_teams_approval import UniversalApprovalPolicyFile
    from .owner_objective_root_client import ObjectiveRootClient
    if (settings.universal_approval_mode != "enforced"
            or settings.universal_approval_policy != Path("/var/lib/jason/authority/universal-approval-policy.json")
            or settings.universal_approval_db != Path("/var/lib/jason/openclaw/universal-approvals.sqlite3")
            or settings.authority_db != Path("/var/lib/jason/authority/authority.sqlite3")
            or settings.bindings_db != Path("/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3")
            or UniversalApprovalPolicyFile(settings.universal_approval_policy).digest() != data["policy_digest"]):
        raise PermissionError("native objective requires the current canonical approval policy and stores")
    return NativeApprovalBoundary(ObjectiveRootClient(SPOOL, results_directory=RESULTS),
        lambda: datetime.now(timezone.utc),
        tuple(tuple(x) for x in data["contracts"]),
        data["requester_identity_id"], data["policy_digest"], data["source_sha"],
        release_components(data["release_components"]) if "release_components" in data else ())


def build_native_approval_readback(*, boundary, capabilities, handler, invoker,
                                   registration_loader=None):
    """Read-only comparison of this application's loaded native ports and disk.

    Composition supplies retained objects. A health request never loads another
    boundary, composes another application, issues a plan or invokes Root.
    This is readiness evidence, not authority or proof of an executed action.
    """
    from .registry_approval_policy import contract_token

    registration_loader = registration_loader or read_registration
    loaded = {
        "source_sha": boundary.source_sha if boundary is not None else None,
        "policy_digest": boundary.policy_digest if boundary is not None else None,
        "requester_identity_id": boundary.requester_identity_id if boundary is not None else None,
        "contracts": tuple(boundary.contracts) if boundary is not None else (),
        "release_components": tuple(boundary.release_components) if boundary is not None else (),
    }
    issuer = handler.issuer if handler is not None else None

    def registered():
        # Include unexpected current native contracts so they cannot disappear
        # from the readiness comparison. Preserve the exact registration order.
        names = [name for name, _ in loaded["contracts"]]
        extras = {cap.capability_name for cap in capabilities.list_all()
                  if cap.metadata.get("native_objective") == "true"
                  and cap.lifecycle_status is CapabilityLifecycle.ACTIVE} - set(names)
        result, tokens = [], []
        for name in names + sorted(extras):
            cap = capabilities.get_current(capability_name=name, allow_pilot=False)
            if (cap.lifecycle_status is not CapabilityLifecycle.ACTIVE
                    or cap.metadata.get("native_objective") != "true"):
                raise PermissionError("current native contract is no longer active")
            result.append([name, cap.version])
            tokens.append(contract_token(cap))
        return result, tokens

    try:
        _, loaded_tokens = registered()
        loaded_approval = issuer.policy.digest() if issuer is not None else None
    except (PermissionError, ValueError, TypeError, LookupError, AttributeError, OSError):
        loaded_tokens, loaded_approval = None, None

    def readback():
        result = {
            "schema_version": "1.0", "status": "drifted", "process_id": os.getpid(),
            "loaded_source_sha": loaded["source_sha"], "current_source_sha": None,
            "loaded_policy_digest": loaded["policy_digest"], "current_policy_digest": None,
            "loaded_requester_identity_id": loaded["requester_identity_id"],
            "current_requester_identity_id": None,
            "loaded_contracts": [list(item) for item in loaded["contracts"]],
            "current_contracts": [], "registered_contracts": [],
            "loaded_release_components": component_rows(loaded["release_components"]),
            "current_release_components": [],
            "loaded_approval_policy_digest": loaded_approval,
            "current_approval_policy_digest": None, "workflow_ready": False,
        }
        try:
            current = registration_loader()
            if current is not None:
                for name in ("source_sha", "policy_digest", "requester_identity_id", "contracts"):
                    result["current_" + name] = current[name]
                result["current_release_components"] = current.get("release_components", [])
            result["registered_contracts"], tokens = registered()
            if boundary is None:
                if current is None and not result["registered_contracts"] and invoker is None:
                    result["status"] = "inactive"
                return result
            result["current_approval_policy_digest"] = issuer.policy.digest() if issuer is not None else None
            result["workflow_ready"] = bool(
                handler is not None and issuer is not None and invoker is not None
                and handler.issuer is issuer and handler.native_boundary is boundary
                and issuer.native_boundary is boundary and issuer.capabilities is capabilities
                and invoker.handler() is handler and invoker.native_registry is capabilities
                and invoker.root_client is boundary.client
                and callable(handler.plan_runner.native_plan_selector)
                and handler.plan_runner.historical_native_receipt == invoker.historical_receipt
                and handler.plan_runner.native_handoff_recovery == handler.recover_native_handoffs
            )
            if (not result["workflow_ready"] or current is None or loaded_tokens is None
                    or not loaded["contracts"] or not loaded["source_sha"]
                    or tokens != loaded_tokens
                    or result["registered_contracts"] != result["loaded_contracts"]
                    or result["current_contracts"] != result["loaded_contracts"]
                    or result["current_release_components"] != result["loaded_release_components"]
                    or boundary.release_components != loaded["release_components"]
                    or any(result["current_" + name] != loaded[name]
                           for name in ("source_sha", "policy_digest", "requester_identity_id"))
                    or any(getattr(boundary, name) != loaded[name]
                           for name in ("source_sha", "policy_digest", "requester_identity_id", "contracts"))
                    or loaded_approval != loaded["policy_digest"]
                    or result["current_approval_policy_digest"] != loaded_approval):
                return result
            result["status"] = "ready"
        except (PermissionError, ValueError, TypeError, LookupError, AttributeError, OSError):
            # Registration, policy or a live registry port can drift while the
            # ordinary service stays available. Never promote cached readiness.
            pass
        return result

    return readback
