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

from .native_approval_boundary import CONTRACTS

PREFIX = "planapproval-objective-"
TTL = 600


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
    parser.add_argument("--scope-sha256", required=True)
    parser.add_argument("--request-id", required=True)
    args = parser.parse_args()
    from .composition import RuntimeSettings, build_runtime_application
    from .maintenance_process import http_runtime_settings
    app = build_runtime_application(http_runtime_settings(RuntimeSettings.from_env()))
    print(json.dumps(issue(app, component=args.component, scope=args.scope_sha256,
                           request_id=args.request_id), sort_keys=True, default=str))


if __name__ == "__main__":
    main()
