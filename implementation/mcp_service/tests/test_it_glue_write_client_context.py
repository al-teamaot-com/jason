"""MCP client selection reaches real authority and the existing approval handoff.

Authentication and delivery are fixtures; no provider call or real approval is
made. Authority grant evaluation is the production implementation.
"""
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from jason_mcp import server
from jason_runtime.it_glue_record_management import _definition
from connectors.it_glue.governed_record_write import CRUD_PROFILE_VALUE, PROFILE_ENV
from kernel.identity_authority import (
    AuthorityGrant, IdentityAuthorityService, IdentityRecord, PermissionMode,
    InMemoryApprovalRepository, InMemoryAuthorityGrantRepository, InMemoryIdentityRepository,
)


CAPABILITY = "documentation.document.update"
CLIENT = "client-aot-internal"


def runtime(monkeypatch, *, capability_name=CAPABILITY, grant_client=CLIENT,
            permission=PermissionMode.EXECUTE, grant_capability=None,
            bound_client=None, with_grant=True, metadata_change=None):
    monkeypatch.setenv(PROFILE_ENV, CRUD_PROFILE_VALUE)
    capability = _definition(now=datetime.now(timezone.utc), name=capability_name)
    if metadata_change is not None:
        capability = replace(capability, metadata=metadata_change)
    identities, grants, approvals = (InMemoryIdentityRepository(),
        InMemoryAuthorityGrantRepository(), InMemoryApprovalRepository())
    identities.put(IdentityRecord("verified-requester", "human", "aot"))
    if with_grant:
        grants.put(AuthorityGrant("exact-grant", "verified-requester",
            grant_capability or capability_name, "aot", grant_client,
            permission, approval_required=True))
    authority = IdentityAuthorityService(identities, grants, approvals)
    requests, pending = [], []

    def evaluate(request):
        requests.append(request)
        return authority.evaluate(request)

    class ApprovalHandler:
        def request_approval(self, *, request, identity, reuse_intent, request_key):
            pending.append(request)
            return {"approval_id": "disposable-approval-request", "delivered": True}

    app = SimpleNamespace(
        capabilities=SimpleNamespace(get_current=lambda **_: capability),
        identity_authority=SimpleNamespace(evaluate=evaluate),
        universal_approval_handler=ApprovalHandler(),
        governed_orchestrator=SimpleNamespace(execute=lambda _: pytest.fail("approval is still pending")),
    )
    monkeypatch.setattr(server, "_runtime", lambda: app)
    monkeypatch.setattr(server, "_authenticated_write_identity", lambda: (
        "verified-requester", "aot", "entra-oauth-bearer", bound_client))
    monkeypatch.setattr(server, "_authenticated_microsoft_transport_identity", lambda: (
        "verified-tenant", "verified-object"))
    return capability, requests, pending, grants


def arguments(**extra):
    return {"resource_id": 101, "name": "Disposable updated document",
            "request_id": "disposable-update-0001", "jason_client_id": CLIENT, **extra}


def test_unscoped_requester_selects_exact_granted_client_and_scope_reaches_plan(monkeypatch):
    _, requests, pending, grants = runtime(monkeypatch)
    before = dict(grants.records)
    supplied = arguments()
    result = server._governed_execute(capability_name=CAPABILITY, arguments=supplied)
    assert result["status"] == "awaiting_approval" and result["executed"] is False
    assert requests[0].client_id == pending[0].client_id == CLIENT
    assert requests[0].requested_mode is PermissionMode.EXECUTE
    assert pending[0].capability_name == CAPABILITY
    assert pending[0].principal_id == "verified-requester"
    assert pending[0].permission_mode == "execute"
    assert pending[0].approval_present is False
    assert pending[0].arguments == {k: v for k, v in supplied.items() if k != "jason_client_id"}
    assert supplied["jason_client_id"] == CLIENT
    assert grants.records == before  # Selection cannot create or alter a grant.


@pytest.mark.parametrize("settings,reason", [
    ({"with_grant": False}, "NO_MATCHING_AUTHORITY_GRANT"),
    ({"permission": PermissionMode.OBSERVE}, "AUTHORITY_MODE_EXCEEDED"),
    ({"grant_capability": "documentation.document.read"}, "NO_MATCHING_AUTHORITY_GRANT"),
    ({"grant_client": "other-client"}, "NO_MATCHING_AUTHORITY_GRANT"),
    ({"grant_client": None}, "NO_MATCHING_AUTHORITY_GRANT"),
])
def test_selector_never_turns_read_or_other_client_authority_into_write(monkeypatch, settings, reason):
    _, requests, pending, _ = runtime(monkeypatch, **settings)
    result = server._governed_execute(capability_name=CAPABILITY, arguments=arguments())
    assert result["status"] == "denied"
    assert reason in result["reason_codes"]
    assert requests[0].client_id == CLIENT and not pending


@pytest.mark.parametrize("selector", [None, "", " client-aot-internal", "*", "../client", 81])
def test_missing_or_ambiguous_client_selector_rejected_before_authority(monkeypatch, selector):
    _, requests, pending, _ = runtime(monkeypatch)
    data = arguments(jason_client_id=selector)
    if selector is None:
        data.pop("jason_client_id")
    result = server._governed_execute(capability_name=CAPABILITY, arguments=data)
    assert result["error_code"] == "EXACT_CLIENT_CONTEXT_REQUIRED"
    assert not requests and not pending


def test_client_bound_requester_cannot_escape_its_binding(monkeypatch):
    _, requests, pending, _ = runtime(monkeypatch, bound_client="other-client")
    result = server._governed_execute(capability_name=CAPABILITY, arguments=arguments())
    assert result["reason_codes"] == ["BOUND_CLIENT_CONTEXT_MISMATCH"]
    assert not requests and not pending


def test_matching_bound_client_preserves_authority_and_approval_scope(monkeypatch):
    _, requests, pending, _ = runtime(monkeypatch, bound_client=CLIENT)
    result = server._governed_execute(capability_name=CAPABILITY, arguments=arguments())
    assert result["status"] == "awaiting_approval"
    assert requests[0].client_id == pending[0].client_id == CLIENT


def test_schema_request_remains_account_scoped_and_client_grant_cannot_authorize(monkeypatch):
    name = "documentation.flexible.asset.type.update"
    _, requests, pending, _ = runtime(monkeypatch, capability_name=name, grant_client=CLIENT)
    result = server._governed_execute(capability_name=name,
        arguments={"resource_id": 42, "attributes": {"description": "Disposable"},
                   "request_id": "disposable-schema-0001"})
    assert result["status"] == "denied" and not pending
    assert requests[0].client_id is None


def test_account_schema_grant_preserves_none_in_approval_scope(monkeypatch):
    name = "documentation.flexible.asset.type.update"
    _, requests, pending, _ = runtime(monkeypatch, capability_name=name, grant_client=None)
    result = server._governed_execute(capability_name=name,
        arguments={"resource_id": 42, "attributes": {"description": "Disposable"},
                   "request_id": "disposable-schema-0002"})
    assert result["status"] == "awaiting_approval"
    assert requests[0].client_id is None and pending[0].client_id is None


def test_registry_opt_in_is_required_caller_field_cannot_select_scope(monkeypatch):
    _, requests, pending, _ = runtime(monkeypatch, grant_client=None,
        metadata_change={"mcp_action_enabled": "true"})
    result = server._governed_execute(capability_name=CAPABILITY, arguments=arguments())
    assert result["status"] == "awaiting_approval"
    assert requests[0].client_id is None and pending[0].client_id is None
    # Existing non-opted-in argument validation is unchanged; selector has no authority effect.
    assert pending[0].arguments["jason_client_id"] == CLIENT


def test_unknown_registry_selector_fails_closed(monkeypatch):
    _, requests, pending, _ = runtime(monkeypatch,
        metadata_change={"mcp_action_enabled": "true", "client_context_selector": "organization_id"})
    result = server._governed_execute(capability_name=CAPABILITY, arguments=arguments())
    assert result["error_code"] == "CLIENT_CONTEXT_SELECTOR_NOT_SUPPORTED"
    assert not requests and not pending
