"""Read-only proof from the application actually serving the existing health route.

Capture registration at composition; never compose another application for a probe.
The independent enrollment host separately pins the container image and authority
store. These public fingerprints contain no grant material or Owner identity.
"""
from __future__ import annotations

import os
from .authority_grant_actions import ACTIONS, load_installed_policy
from .registry_approval_policy import contract_token, resolve_route


def build_enrollment_readback(*, policy, workflow, capabilities, handler,
                              policy_loader=load_installed_policy, actions=ACTIONS):
    loaded_policy = policy.digest if policy is not None else None
    enabled = policy is not None and policy.enabled
    issuer = handler.issuer if handler is not None else None
    loaded_approval = issuer.policy.digest() if issuer is not None else None
    native = issuer.native_boundary if issuer is not None else None
    loaded_native = native.policy_digest if native is not None else None

    def contracts():
        result = []
        for name in actions:
            cap = capabilities.get_current(capability_name=name, allow_pilot=False)
            result.append({"name": name, "version": cap.version,
                           "contract_token": contract_token(cap)})
        return result

    loaded_contracts = contracts() if enabled else []

    def readback():
        result = {"schema_version": "1.0", "status": "drifted",
            "loaded_policy_sha256": loaded_policy, "current_policy_sha256": None,
            "loaded_approval_policy_sha256": loaded_approval,
            "current_approval_policy_sha256": None, "native_policy_sha256": loaded_native,
            "contracts": [], "workflow_ready": False, "process_id": os.getpid()}
        try:
            current = policy_loader()
            result["current_policy_sha256"] = current.digest if current is not None else None
            result["current_approval_policy_sha256"] = issuer.policy.digest() if issuer is not None else None
            if not enabled:
                if (workflow is None and result["current_policy_sha256"] == loaded_policy
                        and (current is None or not current.enabled)):
                    result["status"] = "inactive"
                return result
            result["contracts"] = contracts()
            result["workflow_ready"] = bool(workflow is not None and issuer is not None
                and workflow.issuer is issuer and workflow.invoker.handler() is handler
                and workflow.invoker.capabilities is capabilities)
            if (not result["workflow_ready"] or current is None or not current.enabled
                    or result["current_policy_sha256"] != loaded_policy
                    or result["current_approval_policy_sha256"] != loaded_approval
                    or loaded_native != loaded_approval or native is None
                    or issuer.native_boundary is not native or native.policy_digest != loaded_native
                    or result["contracts"] != loaded_contracts):
                return result
            organization = issuer.policy.for_organization(workflow.principal.organization_id)
            requester = organization.get("service_requesters", {}).get(workflow.principal.principal_id)
            if not isinstance(requester, dict) or None not in requester.get("client_ids", []):
                return result
            for name in actions:
                _, route = resolve_route(organization, capabilities, name, "execute")
                if route["id"] not in requester.get("route_ids", []):
                    return result
            result["status"] = "ready"
        except (PermissionError, ValueError, TypeError, LookupError, AttributeError, OSError):
            # A missing/changed current file or contract cannot restore cached readiness.
            pass
        return result

    return readback
