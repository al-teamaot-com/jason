"""MCP Owner-group guard: authenticated human + live Graph membership only.

Synthetic identity/read-only test doubles; no provider access or privilege writes.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jason_mcp import server, owner_policy
from jason_runtime import autotask_owner_group_policy as group_policy_module
from orchestrator.provider_mutation_capability_catalog import SERVICE_ENTITY_MUTATE

ROOT = Path(__file__).resolve().parents[3]
USER_OID = "994f50a3-e413-4131-a8fb-fe89a6a76801"
PRINCIPAL = "person-entra-" + USER_OID.replace("-", "")


class GroupReader:
    def __init__(self):
        self.member = True
        self.active_user = True
        self.display_name = "AOT_Jason_Owners"
        self.calls = 0

    def read_group(self, *, tenant_id, group_id):
        self.calls += 1
        assert tenant_id == self.tenant
        assert group_id == self.group_id
        return {
            "id": group_id, "displayName": self.display_name,
            "securityEnabled": True, "mailEnabled": False,
            "isAssignableToRole": False, "onPremisesSyncEnabled": False,
            "groupTypes": [],
        }

    def read_user(self, *, tenant_id, user_id):
        self.calls += 1
        assert tenant_id == self.tenant and user_id == USER_OID
        return {"id": USER_OID, "accountEnabled": self.active_user}

    def is_member(self, *, tenant_id, group_id, user_id):
        self.calls += 1
        assert tenant_id == self.tenant
        assert group_id == self.group_id and user_id == USER_OID
        return self.member


@pytest.fixture
def current(monkeypatch):
    p = owner_policy.validate_policy(json.loads(
        (ROOT / "config/jason-owner-authorization-profile.json").read_text()
    ))
    gp = group_policy_module.validate_group_policy(json.loads(
        (ROOT / "config/autotask-owner-group-authority.json").read_text()
    ))
    monkeypatch.setattr(group_policy_module, "read_group_policy", lambda: gp)
    reader = GroupReader()
    reader.tenant = p.tenant
    reader.group_id = gp.owner_group_oid
    token = SimpleNamespace(claims={"tid": p.tenant, "oid": USER_OID})
    binding = SimpleNamespace(status="active", client_id=None,
                              jason_identity_id=PRINCIPAL)
    identity = SimpleNamespace(status="active", identity_id=PRINCIPAL,
                               identity_type="human", organization_id="aot")
    state = SimpleNamespace(principal=PRINCIPAL, client_id=None)
    app = SimpleNamespace(
        microsoft_identity_bindings=SimpleNamespace(find=lambda **_: binding),
        identity_authority=SimpleNamespace(
            identities=SimpleNamespace(get=lambda _: identity),
        ),
        microsoft_owner_group_reader=reader,
    )
    def not_canonical():
        raise PermissionError("not the individual Owner")
    monkeypatch.setattr(server, "_licensed_jason_owner", not_canonical)
    monkeypatch.setattr(server, "_configured_jason_owner_policy", lambda: p)
    monkeypatch.setattr(server, "_runtime", lambda: app)
    monkeypatch.setattr(server, "get_access_token", lambda: token)
    monkeypatch.setattr(server, "JASON_ENTRA_TENANT_ID", p.tenant)
    monkeypatch.setattr(server, "_authenticated_write_identity",
                        lambda: (state.principal, "aot",
                                 "entra-oauth-bearer", state.client_id))
    return SimpleNamespace(p=p, gp=gp, reader=reader, token=token,
                           binding=binding, identity=identity, app=app, state=state)


def test_live_direct_group_membership_is_accepted(current):
    assert server._verified_autotask_owner_principal() == (
        PRINCIPAL, "aot", ("group:entra:" + current.gp.owner_group_oid,),
    )
    assert current.reader.calls == 3


def test_token_group_claim_cannot_substitute_for_live_membership(current):
    current.token.claims["groups"] = [current.gp.owner_group_oid]
    current.reader.member = False
    with pytest.raises(PermissionError, match="MEMBERSHIP_DENIED"):
        server._verified_autotask_owner_principal()


@pytest.mark.parametrize("change", [
    "disable_user", "rename_group", "scope_to_client", "bad_binding",
    "inactive_identity", "wrong_tenant", "wrong_user_claim", "remove_reader",
])
def test_bad_group_or_identity_denied_before_provider(current, monkeypatch, change):
    if change == "disable_user":
        current.reader.active_user = False
    elif change == "rename_group":
        current.reader.display_name = "Lookalike"
    elif change == "scope_to_client":
        current.state.client_id = "customer-7"
    elif change == "bad_binding":
        current.binding.jason_identity_id = "different-principal"
    elif change == "inactive_identity":
        current.identity.status = "disabled"
    elif change == "wrong_tenant":
        current.token.claims["tid"] = "00000000-0000-4000-8000-000000000000"
    elif change == "wrong_user_claim":
        current.token.claims["oid"] = "11111111-1111-4111-8111-111111111111"
    elif change == "remove_reader":
        current.app.microsoft_owner_group_reader = None
    monkeypatch.setattr(
        server, "_governed_execute",
        lambda **_: pytest.fail("unverified actor reached provider execution"),
    )
    result = server.execute_governed_capability(
        SERVICE_ENTITY_MUTATE,
        {"operation_id": "Tickets_Query", "payload": {"filter": []}},
    )
    assert result["status"] == "denied"
    assert result["executed"] is False


def test_revoked_membership_prevents_full_owner_response(current):
    current.reader.member = False
    output = {
        "data": {"providerResponse": {"items": [{"id": 1, "name": "private"}]},
                 "jasonVerification": {"readbackVerified": True}},
    }
    projected = server._project_action_result(SERVICE_ENTITY_MUTATE, output)
    assert "provider_response" not in projected
    assert projected["provider_response_denied"] == "owner_identity_not_verified"


def test_canonical_individual_owner_remains_authorized_without_group_lookup(current, monkeypatch):
    monkeypatch.setattr(
        server, "_licensed_jason_owner",
        lambda: (current.p.owner_principal, current.p.organization),
    )
    current.reader.member = False
    principal, org, groups = server._verified_autotask_owner_principal()
    assert principal == current.p.owner_principal
    assert org == "aot" and groups == ()
    assert current.reader.calls == 0


def test_group_member_reads_only_the_exact_completed_teams_result(current, tmp_path, monkeypatch):
    """Reuse a real SQLite ledger and a distinct group member. No provider is available."""
    from dataclasses import replace
    from datetime import datetime, timedelta, timezone
    from hashlib import sha256
    from orchestrator.contracts import ExecutionStage, OrchestrationResult, OrchestrationStatus
    from orchestrator.execution_plan import ExecutionPlan
    from orchestrator.governed_execution_ledger import SQLiteGovernedExecutionLedger

    ledger = SQLiteGovernedExecutionLedger(str(tmp_path / "ledger.db"))
    ledger.initialize()
    approval_id, digest = "planapproval-test", "c" * 64
    proposal = SimpleNamespace(approval_id=approval_id, plan_fingerprint=digest)
    child = "planstep-" + sha256(f"{approval_id}|original|{digest}".encode()).hexdigest()
    saved = []

    def retained(*, request, **kwargs):
        if not saved:
            original = replace(request, execution_id="original")
            saved.append(original)
            reservation = ledger.reserve_approved_plan_step(
                approval_id=child, parent_approval_id=approval_id, plan_fingerprint=digest,
                request=original, expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            approved = replace(original, approval_id=child, idempotency_key=reservation.idempotency_key)
            ledger.authorize_execution_plan(approved, ExecutionPlan(
                PRINCIPAL, "aot", None, SERVICE_ENTITY_MUTATE, "autotask_procurement",
                "autotask.entity.mutate", "GET", "widgets", "7", "/V1.0/Widgets/7"))
            ledger.complete(approved, OrchestrationResult(
                "original", request.correlation_id, SERVICE_ENTITY_MUTATE,
                OrchestrationStatus.SUCCEEDED, ExecutionStage.COMPLETED, ("verified",), None,
                output={"data": {"providerResponse": {"id": 7, "secret": "private"},
                                 "jasonVerification": {"readbackVerified": True,
                                                       "providerAccepted": True}}}))
        return dict(approval_id=approval_id, retained=True, status="completed")

    current.app.universal_approval_handler = SimpleNamespace(
        request_approval=retained, proposals=SimpleNamespace(require=lambda _: proposal),
        requests=SimpleNamespace(verify_proposal=lambda _: None, steps=lambda _: tuple(saved),
                                 step_result=lambda *_: {"status": "succeeded"}),
        plan_runner=SimpleNamespace(execution_ledger=ledger))
    monkeypatch.setattr(server, "_authenticated_microsoft_transport_identity",
                        lambda: (current.p.tenant, USER_OID))

    def check(target):
        return server._request_shared_teams_approval(
            current.app, capability_name=SERVICE_ENTITY_MUTATE, principal=PRINCIPAL,
            organization="aot", client_id=None, execution_id="lookup", correlation_id="check",
            arguments={"operation_id": "Widgets_QueryItem", "path_arguments": {"id": target}},
            risk="high", policy_ids=())

    result = check(7)
    assert result["status"] == "completed" and not result["executed"]
    assert result["result"]["provider_response"] == {"id": 7, "secret": "[protected credential]"}
    assert result["result"]["provider_accepted"] is True
    assert current.reader.calls >= 3
    assert check(8)["status"] == "indeterminate"
    current.reader.member = False
    denied = check(7)
    assert denied["status"] == "indeterminate" and "result" not in denied
    assert ledger.evidence(child)["state"] == "succeeded"
