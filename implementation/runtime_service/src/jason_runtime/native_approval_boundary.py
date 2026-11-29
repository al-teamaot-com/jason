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


def parse_registration(raw):
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "ready",
            "source_sha", "policy_digest", "requester_identity_id", "contracts"}
            or data["schema_version"] != "2.0" or data["ready"] is not True
            or data["requester_identity_id"] != "jason-autonomy-worker"
            or not re.fullmatch(r"[0-9a-f]{40}", data["source_sha"])
            or not re.fullmatch(r"[0-9a-f]{64}", data["policy_digest"])
            or not isinstance(data["contracts"], list) or not data["contracts"]
            or any(not isinstance(x, list) or tuple(x) not in CONTRACTS.values()
                   for x in data["contracts"])
            or len({tuple(x) for x in data["contracts"]}) != len(data["contracts"])):
        raise PermissionError("invalid native objective registration")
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
        data["requester_identity_id"], data["policy_digest"])
