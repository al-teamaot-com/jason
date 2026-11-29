"""Internal issuance of a reviewed native objective using the canonical plan service.

A request selects an already reviewed Root scope; it never supplies executable
arguments or authorizes a mutation. No independent approval database or worker.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
import re

from kernel.capabilities import CapabilityLifecycle

from .native_approval_boundary import CONTRACTS, read_registration

PREFIX = "planapproval-objective-"
TTL = 600


def requires_native_release_approval(app):
    """Select the installed release contract without weakening a broken boundary.

    An ordinary shared approval handler does not enroll native releases. Read the
    existing trusted registration afresh, including when composition disabled a
    drifted native boundary, before allowing the existing Owner proof route.
    """
    registration = read_registration()
    contract = CONTRACTS["coordinated-release"]
    handler = getattr(app, "universal_approval_handler", None)
    issuer = getattr(handler, "issuer", None)
    issuer_handler = getattr(issuer, "handler", None)
    boundary = getattr(issuer, "native_boundary", None)
    boundaries = tuple(getattr(value, "native_boundary", None)
                       for value in (handler, issuer, issuer_handler))
    capabilities = getattr(app, "capabilities", None)
    registries = (capabilities, getattr(issuer, "capabilities", None))
    try:
        records = tuple(cap for registry in registries if registry is not None
                        for cap in registry.list_all())
        native = tuple(cap for cap in records
                       if cap.metadata.get("native_objective") == "true")
        release_evidence = any(cap.capability_name == contract[0] for cap in records)
        if registration is None:
            if any(value is not None for value in boundaries) or native or release_evidence:
                raise PermissionError("native approval evidence has no trusted registration")
            return False
        registered = tuple(tuple(item) for item in registration["contracts"])
        if any((cap.capability_name, cap.version) not in registered for cap in native):
            raise PermissionError("native capability differs from trusted registration")
        if any(value is not None for value in boundaries):
            if (boundary is None or any(value is not boundary for value in boundaries)
                    or boundary.contracts != registered
                    or boundary.requester_identity_id != registration["requester_identity_id"]
                    or boundary.policy_digest != registration["policy_digest"]):
                raise PermissionError("native approval composition differs from trusted registration")
        if contract not in registered:
            if release_evidence:
                raise PermissionError("native release capability has no trusted registration")
            return False
        if (boundary is None or capabilities is None
                or getattr(issuer, "capabilities", None) is not capabilities):
            raise PermissionError("registered native release approval composition unavailable")
        capability = capabilities.get_current(capability_name=contract[0], allow_pilot=True)
        if ((capability.capability_name, capability.version) != contract
                or capability.lifecycle_status is not CapabilityLifecycle.ACTIVE
                or capability.metadata.get("native_objective") != "true"):
            raise PermissionError("registered native release capability is not active and exact")
        policies = tuple(getattr(value, "policy", None)
                         for value in (handler, issuer, issuer_handler))
        checked = set()
        for policy in policies:
            if policy is None:
                raise PermissionError("registered native release approval policy unavailable")
            if id(policy) not in checked:
                if policy.digest() != registration["policy_digest"]:
                    raise PermissionError("registered native release approval policy changed")
                checked.add(id(policy))
    except (AttributeError, LookupError, TypeError) as exc:
        raise PermissionError("registered native release approval composition invalid") from exc
    return True


def review(boundary, component, scope):
    if (component not in CONTRACTS or CONTRACTS[component] not in boundary.contracts
            or not re.fullmatch(r"[0-9a-f]{64}", scope)):
        raise PermissionError("exact registered native objective scope required")
    result = boundary.client.call("review", component_id=component)
    p = result["profile"]
    digest = sha256(json.dumps(p, sort_keys=True, separators=(",", ":"),
                              allow_nan=False).encode()).hexdigest()
    if (result["profile_sha256"] != digest or p["component_id"] != component
            or p["policy_digest"] != boundary.policy_digest
            or not 1 <= len(p["steps"]) <= 12 or p["maximum_lifetime_seconds"] < TTL):
        raise PermissionError("native profile or policy changed")
    expected = []
    for step in p["steps"]:
        args = step["arguments"]
        if ((step["capability_name"], step["capability_version"]) != CONTRACTS[component]
                or args["scope_sha256"] != scope or args["component_id"] != component
                or "native_profile_sha256" in args):
            raise PermissionError("reviewed native operation or scope changed")
        expected.append({**step, "arguments": {**args, "native_profile_sha256": digest}})
    if result["expected_steps"] != expected:
        raise PermissionError("native profile step bindings changed")
    return p, digest, expected


def prepare_review(app, *, component, candidate, reviewed, rollback):
    """Request Root-owned review only; no card, approval or action is issued."""
    handler = app.universal_approval_handler
    issuer = handler.issuer if handler else None
    boundary = issuer.native_boundary if issuer else None
    if (boundary is None or component not in CONTRACTS
            or CONTRACTS[component] not in boundary.contracts
            or boundary.requester_identity_id != "jason-autonomy-worker"
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value)
                   for value in (candidate, reviewed, rollback))):
        raise PermissionError("registered exact native review required")
    result = boundary.client.call("prepare", component_id=component,
        candidate_sha=candidate, reviewed_sha=reviewed, rollback_sha=rollback)
    profile = result["profile"]
    scope = profile["steps"][0]["arguments"]["scope_sha256"]
    actual, digest, expected = review(boundary, component, scope)
    if (actual != profile or result["profile_sha256"] != digest
            or result["expected_steps"] != expected
            or any(s["arguments"]["candidate_sha"] != candidate
                   or s["arguments"]["rollback_sha"] != rollback for s in expected)):
        raise PermissionError("prepared native review changed")
    return {"status": "reviewed_not_approved", "component_id": component,
            "scope_sha256": scope, "profile_sha256": digest, "profile": profile}


def request_reviewed(app, *, component, candidate):
    """Select the current exact Root-reviewed operation, without approving it.

    Used by authenticated request origins; the canonical issuer independently
    checks the service requester, installed contract, grants, policy, expiry
    and reviewed scope. No legacy signer or caller-supplied decision.
    """
    handler = getattr(app,"universal_approval_handler",None)
    issuer = getattr(handler,"issuer",None)
    boundary = getattr(issuer,"native_boundary",None)
    if (boundary is None or component not in CONTRACTS
            or CONTRACTS[component] not in boundary.contracts
            or not isinstance(candidate,str) or not re.fullmatch(r"[0-9a-f]{40}",candidate)):
        raise PermissionError("exact registered reviewed native candidate required")
    observed = boundary.client.call("review",component_id=component)
    try:
        profile = observed["profile"]
        scope = profile["steps"][0]["arguments"]["scope_sha256"]
    except (KeyError,IndexError,TypeError) as exc:
        raise PermissionError("exact native review missing") from exc
    actual,digest,steps = review(boundary,component,scope)
    if (actual != profile or observed["profile_sha256"] != digest
            or observed["expected_steps"] != steps
            or any(s["arguments"]["candidate_sha"] != candidate for s in steps)):
        raise PermissionError("requested candidate does not match current Root review")
    # Repeated requests for the exact same scope return the retained status.
    # An expired/unknown effect is not a reason to mint another approval ID.
    return issue(app,component=component,scope=scope,request_id=scope[:32])


def issue(app, *, component, scope, request_id):
    from autonomous_remediation.autonomous_principal import AutonomousPrincipal
    from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
    from orchestrator.contracts import OrchestrationMode, OrchestrationRequest

    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise ValueError("exact stable request ID required")
    handler = app.universal_approval_handler
    issuer = handler.issuer if handler else None
    boundary = issuer.native_boundary if issuer else None
    if boundary is None or boundary.requester_identity_id != "jason-autonomy-worker":
        raise PermissionError("installed native approval boundary unavailable")
    approval_id = PREFIX + request_id
    if not re.fullmatch(r"[0-9a-f]{64}", scope) or component not in CONTRACTS:
        raise PermissionError("exact native component and scope required")
    progress = handler.requests.progress(approval_id)
    if progress is not None:
        retained = handler.requests.steps(approval_id)
        if not retained or any(s.arguments.get("component_id") != component
                               or s.arguments.get("scope_sha256") != scope for s in retained):
            raise PermissionError("native objective request ID belongs to a different scope")
        return {"approval_id": approval_id, "status": progress["state"], "reissued": False}
    pending = handler.service.teams_flow.approval_service.repository.get(approval_id)
    if pending is not None:
        retained = handler.requests.steps(approval_id)
        if not retained or any(s.arguments.get("component_id") != component
                               or s.arguments.get("scope_sha256") != scope for s in retained):
            raise PermissionError("native objective request ID belongs to a different scope")
        return {"approval_id": approval_id, "status": pending.status.value, "reissued": False}
    profile, digest, steps = review(boundary, component, scope)
    now = issuer.clock()
    issued = handler.requests.objective_submission(
        approval_id=approval_id, template_id=component + ":" + digest, now=now,
        prefix=PREFIX, maximum_active=2, ttl_seconds=TTL)
    if now >= issued + timedelta(seconds=TTL):
        raise PermissionError("reviewed native request expired")
    principal = boundary.requester_identity_id
    requests = tuple(OrchestrationRequest(
        execution_id=approval_id + "-" + str(i), correlation_id=approval_id,
        principal_id=principal, organization_id="aot", capability_name=step["capability_name"],
        capability_version=step["capability_version"], requested_mode="deterministic",
        orchestration_mode=OrchestrationMode.EXECUTE, authority_allowed=False,
        approval_present=False, risk="critical",
        data_handling=DataHandlingPolicy("internal", False, retention_allowed=True),
        budget=ExecutionBudget(Decimal("0"), maximum_attempts=1),
        arguments=step["arguments"], client_id=None, permission_mode="execute",
        requester_kind="service", principal_attributes={"workload": principal},
        ) for i, step in enumerate(steps))
    return replace(issuer, approval_id_factory=lambda: approval_id, clock=lambda: issued).submit_service_plan(
        requests=requests, principal=AutonomousPrincipal(principal, "aot"),
        title=profile["title"], summary=profile["impact"], production=True, ttl_seconds=TTL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--component", choices=tuple(CONTRACTS), required=True)
    parser.add_argument("--scope-sha256")
    parser.add_argument("--request-id")
    parser.add_argument("--prepare-review", action="store_true")
    parser.add_argument("--candidate-sha")
    parser.add_argument("--reviewed-sha")
    parser.add_argument("--rollback-sha")
    args = parser.parse_args()
    if args.prepare_review:
        if (args.scope_sha256 or args.request_id or
                not all((args.candidate_sha, args.reviewed_sha, args.rollback_sha))):
            parser.error("review requires candidate, reviewed and rollback SHA only")
    elif (not args.scope_sha256 or not args.request_id or
            any((args.candidate_sha, args.reviewed_sha, args.rollback_sha))):
        parser.error("issuance requires exact scope and stable request ID only")
    from .composition import RuntimeSettings, build_runtime_application
    from .maintenance_process import http_runtime_settings
    app = build_runtime_application(http_runtime_settings(RuntimeSettings.from_env()))
    if args.prepare_review:
        result = prepare_review(app, component=args.component, candidate=args.candidate_sha,
                                reviewed=args.reviewed_sha, rollback=args.rollback_sha)
    else:
        result = issue(app, component=args.component, scope=args.scope_sha256,
                       request_id=args.request_id)
    print(json.dumps(result, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
