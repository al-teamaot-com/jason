"""Native enrollment in the existing universal plan service.

Root owns exact reviewed profiles, card delivery, original decision
verification, one-use claims and readback. The normal canonical plan DB
and Central Orchestrator remain the only business approval and
continuation path. No signing credential, new approval endpoint or grant.
"""
from dataclasses import dataclass
import re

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
