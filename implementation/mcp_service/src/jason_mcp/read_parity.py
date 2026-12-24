"""Mask one exact read per independently signed requester in a short-lived review.

The installed case selects the fixture only. It grants no authority. No caller
may submit an identity, permission claim, result, provider or target selector.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from uuid import UUID

from connectors.autotask.impersonating_connector import (
    AUTOTASK_AUTH_MODE_IMPERSONATED, autotask_requester_authorization_mode, verify_review_resource,
)
from orchestrator.provider_read_capability_catalog import (
    AUTOTASK_PROVIDER, SERVICE_CONTRACT_READ, SERVICE_RESOURCE_SEARCH,
    SERVICE_TICKET_TIME_ENTRY_SEARCH,
)
from orchestrator.provider_read_parity_diagnostic import (
    BoundReadPort, RESTRICTED_OUTCOMES, compare_observations, observe_governed_read,
)
from orchestrator.teams_identity_binding_sqlite import DirectoryEnrichedMicrosoftIdentityBindingResolver
from .production_read_acceptance import ROOT, _private_json


def _case(capability):
    case = _private_json(ROOT / "read-parity.json")
    required = {"nonce", "issued_at", "expires_at", "capability", "company_id",
                "record_id", "restricted_oid", "restricted_resource_id",
                "restricted_user_type", "owner_resource_id"}
    if capability == SERVICE_TICKET_TIME_ENTRY_SEARCH:
        required |= {"ticket_id", "billable_control_id"}
    elif capability != SERVICE_CONTRACT_READ:
        raise ValueError
    if (not case or set(case) != required or case["capability"] != capability
            or not re.fullmatch("[0-9a-f]{32}", case["nonce"])
            or str(UUID(case["restricted_oid"])) != case["restricted_oid"]
            or case["owner_resource_id"] == case["restricted_resource_id"]
            or any(type(case[k]) is not int or case[k] <= 0 for k in required
                   if k not in {"nonce", "restricted_oid", "capability", "billable_control_id"})
            or not case["issued_at"] <= time.time() < case["expires_at"] <= case["issued_at"] + 900):
        raise ValueError
    return case


def _bound_subject(app, policy, oid):
    principal = "person-entra-" + UUID(oid).hex
    # Calling .find() on an unknown object can auto-enroll. The reverse
    # lookup requires one already active binding and never provisions one.
    binding = app.microsoft_identity_bindings.find_active_by_jason_identity(
        jason_identity_id=principal)
    identity = app.identity_authority.identities.get(principal)
    if (not binding or binding.status != "active" or binding.client_id is not None
            or binding.microsoft_tenant_id != policy.tenant or binding.microsoft_object_id != oid
            or binding.jason_identity_id != principal
            or not identity or identity.status != "active" or identity.identity_type != "human"
            or identity.identity_id != principal or identity.organization_id != policy.organization):
        raise PermissionError
    return principal


def _verify_resource(app, read, principal, constraints):
    binding = DirectoryEnrichedMicrosoftIdentityBindingResolver(
        bindings=app.microsoft_identity_bindings, directory=app.microsoft_user_directory,
    ).find_active_by_jason_identity(jason_identity_id=principal)
    if not binding or not binding.email_address:
        raise PermissionError
    result = read(SERVICE_RESOURCE_SEARCH, {"email": binding.email_address, "page_size": 2})
    if (result.get("provider") != AUTOTASK_PROVIDER or result.get("capability") != SERVICE_RESOURCE_SEARCH
            or result.get("status") != "succeeded" or result.get("error_code") is not None):
        raise PermissionError
    verify_review_resource(result["evidence"]["data"], constraints, binding.email_address)


def run(capability, arguments):
    """Return a fixed acknowledgement to the participant. Only the Owner sees classifications."""
    from . import server

    unavailable = {"status": "unavailable", "permission_parity": "not_proven"}
    try:
        if set(arguments) != {"read_parity_diagnostic"} or arguments["read_parity_diagnostic"] is not True:
            return unavailable
        case = _case(capability)
        policy = server._configured_jason_owner_policy()
        claims = server.get_access_token().claims
        if (not policy or not policy.enabled or policy.tenant != server.JASON_ENTRA_TENANT_ID
                or claims.get("tid") != policy.tenant
                or case["restricted_oid"] in {policy.owner_oid, policy.microsoft_admin_oid}
                or claims.get("oid") not in {policy.owner_oid, case["restricted_oid"]}):
            return unavailable
        app = server._runtime()
        owner = _bound_subject(app, policy, policy.owner_oid)
        staff = _bound_subject(app, policy, case["restricted_oid"])
        restricted = claims["oid"] == case["restricted_oid"]
        if owner != policy.owner_principal or staff == owner:
            return unavailable
        if not restricted and server._licensed_jason_owner(policy) != (owner, policy.organization):
            return unavailable
        principal = staff if restricted else owner
        audit = app.identity_authority.audit
        mode = autotask_requester_authorization_mode()
        digest = hashlib.sha256(json.dumps(
            [policy.tenant, owner, mode, case], sort_keys=True).encode()).hexdigest()

        def event(subject, outcome):
            return dict(event_type="read.parity.observed", correlation_id="parity:" + digest,
                        principal_id=subject, organization_id=policy.organization, capability=capability,
                        outcome=outcome, reason_codes=("MASKED_READ_OBSERVATION_V1",))

        def seen(subject, outcome):
            return audit.contains_authority_audit(event(subject, outcome)) is True

        verified = seen(owner, "record_observed")
        prior = [x for x in RESTRICTED_OUTCOMES if seen(staff, x)]
        if restricted and (not verified or prior):
            return unavailable
        if not restricted and seen(owner, "inconclusive"):
            return {"status": "inconclusive", "permission_parity": "not_proven"}
        if not restricted and verified:
            if len(prior) == 1:
                return dict(status="compared", **compare_observations("record_observed", prior[0]))
            if prior:
                return unavailable
            return {"status": "awaiting_participant", "permission_parity": "not_proven"}

        native = capability == SERVICE_TICKET_TIME_ENTRY_SEARCH and mode == AUTOTASK_AUTH_MODE_IMPERSONATED
        expected = case["restricted_resource_id" if restricted else "owner_resource_id"]
        constraints = {"parity_resource_id": str(expected)}
        if restricted:
            constraints["parity_user_type"] = str(case["restricted_user_type"])

        def read(name, args):
            if (_case(capability) != case or mode != autotask_requester_authorization_mode()
                    or not server._dynamic_read_capability_allowed(name)):
                raise PermissionError
            return server._governed_read_for_bound_subject(
                principal=principal, organization=policy.organization, assurance="entra-oauth-bearer",
                client_id=None, capability_name=name, arguments=args,
                parity_constraints=constraints if native else {})

        # In native mode the connector checks the exact resource and role
        # as part of its existing authenticated mapping, before querying labor.
        if not native:
            _verify_resource(app, read, principal, constraints)
        args = {"company_id": case["company_id"]}
        if capability == SERVICE_CONTRACT_READ:
            args["resource_id"] = case["record_id"]
        else:
            args.update(ticket_id=case["ticket_id"], page_size=20)
        try:
            observation = observe_governed_read(
                port=BoundReadPort(principal, read), restricted=restricted,
                capability_name=capability, provider_id=AUTOTASK_PROVIDER, arguments=args,
                expected_record_id=case["record_id"], capability_registry=app.capabilities,
                restricted_resource_id=case["restricted_resource_id"],
                billable_control_id=case.get("billable_control_id"))
        except Exception:
            observation = "inconclusive"
        if (_case(capability) != case or autotask_requester_authorization_mode() != mode
                or _bound_subject(app, policy, claims["oid"]) != principal):
            return unavailable
        audit.append_authority_audit(**event(principal, observation))
        if not seen(principal, observation):
            return unavailable
        if restricted:
            return {"status": "recorded"}
        return {"status": "awaiting_participant" if observation == "record_observed" else "inconclusive",
                "permission_parity": "not_proven"}
    except Exception:
        # Never forward provider text, raw claims, error details or scope to the caller.
        return unavailable
