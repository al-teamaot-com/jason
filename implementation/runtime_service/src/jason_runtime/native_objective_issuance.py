"""Internal issuance of a reviewed native objective using the canonical plan service.

A request selects an already reviewed Root scope; it never supplies executable
arguments or authorizes a mutation. No independent approval database or worker.
"""
from __future__ import annotations

import argparse
import base64
import binascii
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
import re
import sys

from kernel.capabilities import CapabilityLifecycle

from .native_approval_boundary import (
    CONTRACTS, MAINTENANCE_V2, MAINTENANCE_V2_SCOPES, MAINTENANCE_ANCHOR_SUCCESSOR, JSON_SELECTION_PUBLICATION,
    PRODUCTION_V2, PRODUCTION_V2_SCOPES, EXTERNAL_JSON_SELECTION_PUBLICATION,
    ROOT_JSON_POLICY_PUBLICATION,
    admitted_component_contract, admitted_component_selector, read_registration,
    validate_reviewed_contract_arguments, RELEASE_OPERATIONS, release_components,
)

PREFIX = "planapproval-objective-"
TTL = 600
FIRST_TRUST_V1 = ("ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
                  "initial-independent-anchor-admission-v1")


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
                    or boundary.policy_digest != registration["policy_digest"]
                    or boundary.release_components != (release_components(registration["release_components"])
                        if "release_components" in registration else ())):
                raise PermissionError("native approval composition differs from trusted registration")
        release_contracts = tuple(item for item in registered if item[0] == contract[0])
        if not release_contracts:
            if release_evidence:
                raise PermissionError("native release capability has no trusted registration")
            return False
        if len(release_contracts) != 1:
            raise PermissionError("native release registration is ambiguous")
        if (boundary is None or capabilities is None
                or getattr(issuer, "capabilities", None) is not capabilities):
            raise PermissionError("registered native release approval composition unavailable")
        contract = admitted_component_contract(boundary, "coordinated-release")
        if contract != release_contracts[0]:
            raise PermissionError("native release version differs from trusted registration")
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
    contract = admitted_component_contract(boundary, component)
    if not isinstance(scope, str) or not re.fullmatch(r"[0-9a-f]{64}", scope):
        raise PermissionError("exact registered native objective scope required")
    result = boundary.client.call("review", component_id=component)
    return _validate_review(boundary, component, contract, scope, result)


def _validate_review(boundary, component, contract, scope, result):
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
        if ((step["capability_name"], step["capability_version"]) != contract
                or args["scope_sha256"] != scope or args["component_id"] != component
                or "native_profile_sha256" in args):
            raise PermissionError("reviewed native operation or scope changed")
        validate_reviewed_contract_arguments(contract, args)
        if component not in CONTRACTS and (
                args.get("action_id"), args.get("scope_schema_id")) != admitted_component_selector(boundary, component):
            raise PermissionError("reviewed release operation differs from enrolled component")
        expected.append({**step, "arguments": {**args, "native_profile_sha256": digest}})
    if result["expected_steps"] != expected:
        raise PermissionError("native profile step bindings changed")
    return p, digest, expected


def review_maintenance_anchor(app):
    """Observe the retained successor profile once. Never prepare or issue it."""
    component = "approval-infrastructure"
    handler = getattr(app, "universal_approval_handler", None)
    boundary = getattr(getattr(handler, "issuer", None), "native_boundary", None)
    readback = getattr(app, "native_approval_readback", None)
    if (boundary is None or not callable(readback)
            or boundary.requester_identity_id != "jason-autonomy-worker"
            or admitted_component_contract(boundary, component) != MAINTENANCE_V2):
        raise PermissionError("MAINTENANCE_V2_NOT_REGISTERED")
    before = readback()
    if before.get("status") != "ready" or before.get("workflow_ready") is not True:
        raise PermissionError("MAINTENANCE_V2_NOT_READY")
    # Root resolves its own current profile and runs its existing preflight.
    # No caller-selected scope, command, approval request or fallback.
    result = boundary.client.call("review", component_id=component)
    step, = result["profile"]["steps"]
    args = step["arguments"]
    scope = args["scope_sha256"]
    _, digest, _ = _validate_review(boundary, component, MAINTENANCE_V2, scope, result)
    if ((args["action_id"], args["scope_schema_id"]) != MAINTENANCE_ANCHOR_SUCCESSOR
            or args["manifest_sha256"] != scope or readback() != before):
        raise PermissionError("MAINTENANCE_ANCHOR_REVIEW_CHANGED")
    return {"status": "reviewed_not_approved", "read_only": True, "profile_sha256": digest,
            **{key: args[key] for key in ("action_id", "scope_schema_id", "component_id",
                                          "candidate_sha", "rollback_sha", "scope_sha256", "manifest_sha256")}}


def _selection_policy_material(value):
    """Validate only the existing typed document; no path, publication or authority."""
    from .json_registered_shadow import ReviewedShadowPolicyFile, JsonShadowBoundaryError
    from .owner_objective_root_client import encoded
    if not isinstance(value, dict):
        raise PermissionError("exact JSON selection policy mapping required")
    try:
        raw = encoded(value)
        entries = ReviewedShadowPolicyFile.parse_bytes(raw)
        ReviewedShadowPolicyFile.ticket_holds(entries)
    except (TypeError, ValueError, UnicodeError, RecursionError, JsonShadowBoundaryError) as exc:
        raise PermissionError("exact bounded JSON selection policy required") from exc
    # A detached copy prevents a caller from changing material during Root review.
    return json.loads(raw), sha256(raw).hexdigest()


def _root_policy_material(value):
    """Bounded reviewed JSON bundle; Root selects the registered destination.

    This parser grants no path or authority. Source/target, live policy parser,
    signed Owner plan, independent admission and effect remain Root-owned.
    """
    from .owner_objective_root_client import encoded
    if (not isinstance(value, dict)
            or set(value) != {"policy_id", "manifest_b64", "disabled_b64", "enabled_b64"}
            or not isinstance(value["policy_id"], str)
            or not re.fullmatch(r"[a-z][a-z0-9._-]{2,95}", value["policy_id"])):
        raise PermissionError("root policy requires exact reviewed bundle")
    try:
        raw = encoded(value)
        if not 0 < len(raw) <= 65536:
            raise ValueError("bounded raw policy bundle")
        materials = {}
        for field in ("manifest_b64", "disabled_b64", "enabled_b64"):
            item = value[field]
            if not isinstance(item, str) or not 0 < len(item) <= 180000:
                raise ValueError("bounded Base64 material")
            material = base64.b64decode(item, validate=True)
            if not 0 < len(material) <= 131072:
                raise ValueError("bounded policy bytes")
            materials[field] = material
        meta = json.loads(materials["manifest_b64"])
        if not isinstance(meta, dict):
            raise ValueError("exact reviewed policy manifest")
        meta_policy = meta["policy"]
        enabled_digest_field = (
            "enabled_sha256"
            if meta.get("schema_version") == "jason-autotask-owner-group-activation-review-v1"
            else "enabled_pilot_sha256"
        )
        if (not isinstance(meta_policy, dict)
                or meta.get("execution_approval_required") is not True
                or meta.get("independent_exact_signed_owner_evidence_required") is not True
                or meta.get("standing_authority") is not False
                or meta_policy.get("disabled_sha256") != sha256(materials["disabled_b64"]).hexdigest()
                or meta_policy.get(enabled_digest_field) != sha256(materials["enabled_b64"]).hexdigest()):
            raise ValueError("exact reviewed policy manifest")
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError,
            binascii.Error) as exc:
        raise PermissionError("root policy requires exact bounded reviewed manifest") from exc
    return json.loads(raw), sha256(raw).hexdigest()


def _root_policy_stdin():
    """Read only a reviewed bundle with duplicate-key and size rejection."""
    raw = getattr(sys.stdin, "buffer", sys.stdin).read(65537)
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not 0 < len(raw) <= 65536:
        raise PermissionError("root policy input exceeds exact bound")
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("duplicate policy key")
            out[key] = value
        return out
    try:
        doc = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise PermissionError("root policy input is not unique JSON") from exc
    selected, _ = _root_policy_material(doc)
    return selected


def _selection_policy_stdin():
    from .json_registered_shadow import ReviewedShadowPolicyFile, JsonShadowBoundaryError
    raw = getattr(sys.stdin, "buffer", sys.stdin).read(ReviewedShadowPolicyFile.MAX_BYTES + 1)
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    try:
        entries = ReviewedShadowPolicyFile.parse_bytes(raw)
        ReviewedShadowPolicyFile.ticket_holds(entries)
    except (TypeError, ValueError, UnicodeError, JsonShadowBoundaryError) as exc:
        raise PermissionError("exact bounded JSON selection policy required on standard input") from exc
    return json.loads(raw)


def prepare_review(app, *, component, candidate, reviewed, rollback, action_id=None, scope_schema_id=None,
                   selection_policy=None):
    """Request Root-owned review only; no card, approval or action is issued."""
    handler = app.universal_approval_handler
    issuer = handler.issuer if handler else None
    boundary = issuer.native_boundary if issuer else None
    if (boundary is None
            or boundary.requester_identity_id != "jason-autonomy-worker"
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value)
                   for value in (candidate, reviewed, rollback))):
        raise PermissionError("registered exact native review required")
    contract = admitted_component_contract(boundary, component)
    selectors = {}
    if action_id is not None or scope_schema_id is not None:
        allowed = ((contract == MAINTENANCE_V2 and isinstance(action_id, str)
                    and MAINTENANCE_V2_SCOPES.get(action_id) == scope_schema_id)
                   or (contract == PRODUCTION_V2 and isinstance(action_id, str)
                       and ((component == "coordinated-release" and PRODUCTION_V2_SCOPES.get(action_id) == scope_schema_id)
                            or (component not in CONTRACTS and (action_id, scope_schema_id)
                                == admitted_component_selector(boundary, component))))
                   or (contract == CONTRACTS["approval-infrastructure"]
                       and component == "approval-infrastructure"
                       and (action_id, scope_schema_id) == FIRST_TRUST_V1))
        if not allowed or not isinstance(action_id, str) or not isinstance(scope_schema_id, str):
            raise PermissionError("independently admitted exact native review selector required")
        selectors = {"action_id": action_id, "scope_schema_id": scope_schema_id}
    elif contract == MAINTENANCE_V2:
        # The legacy selector means closure refresh; omission cannot enroll authority.
        action_id = "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE"
        scope_schema_id = MAINTENANCE_V2_SCOPES[action_id]
    elif contract == PRODUCTION_V2:
        raise PermissionError("production review requires an exact explicit admitted selector")
    selection_digest = None
    publication_contract = {
        JSON_SELECTION_PUBLICATION: MAINTENANCE_V2,
        EXTERNAL_JSON_SELECTION_PUBLICATION: PRODUCTION_V2,
        ROOT_JSON_POLICY_PUBLICATION: PRODUCTION_V2,
    }.get((action_id, scope_schema_id))
    if publication_contract is not None:
        if contract != publication_contract or not selectors or selection_policy is None:
            raise PermissionError("publication requires an explicit admitted selector and exact selection policy")
        material = (_root_policy_material if (action_id, scope_schema_id)
                    == ROOT_JSON_POLICY_PUBLICATION else _selection_policy_material)
        selected, selection_digest = material(selection_policy)
        selectors["selection_policy"] = selected
    elif selection_policy is not None:
        raise PermissionError("selection policy is only allowed for exact JSON selection publication")
    result = boundary.client.call("prepare", component_id=component,
        candidate_sha=candidate, reviewed_sha=reviewed, rollback_sha=rollback, **selectors)
    profile = result["profile"]
    scope = profile["steps"][0]["arguments"]["scope_sha256"]
    actual, digest, expected = review(boundary, component, scope)
    if (actual != profile or result["profile_sha256"] != digest
            or result["expected_steps"] != expected
            or any(s["arguments"]["candidate_sha"] != candidate
                   or s["arguments"]["rollback_sha"] != rollback for s in expected)
            or (contract in (MAINTENANCE_V2, PRODUCTION_V2) and any(
                s["arguments"]["action_id"] != action_id
                or s["arguments"]["scope_schema_id"] != scope_schema_id for s in expected))
            or (selection_digest is not None and any(
                s["arguments"].get("selection_policy_sha256") != selection_digest for s in expected))):
        raise PermissionError("prepared native review changed")
    return {"status": "reviewed_not_approved", "component_id": component,
            "scope_sha256": scope, "profile_sha256": digest, "profile": profile,
            **({"selection_policy_sha256": selection_digest} if selection_digest is not None else {})}


def request_reviewed(app, *, component, candidate):
    """Select the current exact Root-reviewed operation, without approving it.

    Used by authenticated request origins; the canonical issuer independently
    checks the service requester, installed contract, grants, policy, expiry
    and reviewed scope. No legacy signer or caller-supplied decision.
    """
    handler = getattr(app,"universal_approval_handler",None)
    issuer = getattr(handler,"issuer",None)
    boundary = getattr(issuer,"native_boundary",None)
    if (boundary is None
            or not isinstance(candidate,str) or not re.fullmatch(r"[0-9a-f]{40}",candidate)):
        raise PermissionError("exact registered reviewed native candidate required")
    admitted_component_contract(boundary, component)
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
    if not isinstance(scope, str) or not re.fullmatch(r"[0-9a-f]{64}", scope):
        raise PermissionError("exact native component and scope required")
    admitted_component_contract(boundary, component)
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
    parser.add_argument("--component", required=True, help="Exact component from installed Root registration")
    parser.add_argument("--scope-sha256")
    parser.add_argument("--request-id")
    parser.add_argument("--prepare-review", action="store_true")
    parser.add_argument("--candidate-sha")
    parser.add_argument("--reviewed-sha")
    parser.add_argument("--rollback-sha")
    generic_scopes = dict(RELEASE_OPERATIONS.values())
    named_scopes = {**MAINTENANCE_V2_SCOPES, **PRODUCTION_V2_SCOPES, **generic_scopes,
                    FIRST_TRUST_V1[0]: FIRST_TRUST_V1[1]}
    parser.add_argument("--action-id", choices=tuple(named_scopes))
    parser.add_argument("--scope-schema-id", choices=tuple(named_scopes.values()))
    parser.add_argument("--selection-policy-stdin", action="store_true",
        help="Read the bounded typed selection policy only for exact publication review.")
    args = parser.parse_args()
    if args.prepare_review:
        if (args.scope_sha256 or args.request_id or
                not all((args.candidate_sha, args.reviewed_sha, args.rollback_sha))
                or bool(args.action_id) != bool(args.scope_schema_id)):
            parser.error("review requires candidate, reviewed and rollback SHA only")
        if args.action_id is not None:
            component_scopes = ({**MAINTENANCE_V2_SCOPES,
                                 FIRST_TRUST_V1[0]: FIRST_TRUST_V1[1]}
                                if args.component == "approval-infrastructure"
                                else PRODUCTION_V2_SCOPES if args.component == "coordinated-release"
                                else generic_scopes if args.component not in CONTRACTS else {})
            if component_scopes.get(args.action_id) != args.scope_schema_id:
                parser.error("review action and schema must belong to the exact component")
        publication = (args.action_id, args.scope_schema_id) in (
            JSON_SELECTION_PUBLICATION, EXTERNAL_JSON_SELECTION_PUBLICATION,
            ROOT_JSON_POLICY_PUBLICATION)
        if args.selection_policy_stdin != publication:
            parser.error("exact selection publication review requires --selection-policy-stdin only for its typed action")
    elif (not args.scope_sha256 or not args.request_id or
            any((args.candidate_sha, args.reviewed_sha, args.rollback_sha,
                 args.action_id, args.scope_schema_id, args.selection_policy_stdin))):
        parser.error("issuance requires exact scope and stable request ID only")
    selection_policy = ((
        _root_policy_stdin() if (args.action_id, args.scope_schema_id) ==
        ROOT_JSON_POLICY_PUBLICATION else _selection_policy_stdin())
        if args.selection_policy_stdin else None)
    from .composition import RuntimeSettings, build_runtime_application
    from .maintenance_process import http_runtime_settings
    app = build_runtime_application(http_runtime_settings(RuntimeSettings.from_env()))
    if args.prepare_review:
        result = prepare_review(app, component=args.component, candidate=args.candidate_sha,
                                reviewed=args.reviewed_sha, rollback=args.rollback_sha,
                                action_id=args.action_id, scope_schema_id=args.scope_schema_id,
                                selection_policy=selection_policy)
    else:
        result = issue(app, component=args.component, scope=args.scope_sha256,
                       request_id=args.request_id)
    print(json.dumps(result, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
