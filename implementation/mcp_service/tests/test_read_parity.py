"""Synthetic identities and provider. Exercise the actual read tool, bindings, JKD-001 and audit."""
import json
import time
from types import SimpleNamespace as NS
from uuid import UUID

import pytest
from jason_mcp import read_parity, server
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from kernel.identity_authority.durable import (
    SQLiteApprovalRepository, SQLiteAuthorityGrantRepository, SQLiteIdentityAuthorityStore,
    SQLiteIdentityRepository,
)
from kernel.identity_authority.service import IdentityAuthorityService
from kernel.owner_authorization_policy import OwnerPolicy
from orchestrator.provider_read_capability_catalog import (
    SERVICE_COMPANY_READ, SERVICE_CONTRACT_READ as CONTRACT, SERVICE_RESOURCE_SEARCH,
    SERVICE_TICKET_TIME_ENTRY_SEARCH as TIME,
)
from orchestrator.teams_identity_binding import MicrosoftIdentityBinding
from orchestrator.teams_identity_binding_sqlite import SQLiteMicrosoftIdentityBindingStore

OWNER, STAFF, ADMIN, OTHER = (str(UUID(int=i)) for i in range(1, 5))
TENANT = str(UUID(int=10))
MARKER = {"read_parity_diagnostic": True}
PRIVATE = "must-never-appear-in-response-or-audit"


def subject(oid):
    return "person-entra-" + UUID(oid).hex


def page(*rows, more=False):
    return {"items": list(rows),
            "jasonPagination": {"pagesFetched": 1, "itemCount": len(rows),
                                "requestedMaxRecords": 20, "requestedLimitSatisfied": False},
            "pageDetails": {"count": len(rows), **({"nextPageUrl": PRIVATE} if more else {})}}


def entry(rid, nonbillable, resource=12, ticket=41):
    return {"ticketID": ticket, "id": rid, "isNonBillable": nonbillable,
            "resourceID": resource, "internalNotes": PRIVATE}


@pytest.fixture
def review(monkeypatch, tmp_path):
    db = SQLiteIdentityAuthorityStore(tmp_path / "test.sqlite")
    bindings = SQLiteMicrosoftIdentityBindingStore(tmp_path / "bindings.sqlite")
    authority = IdentityAuthorityService(
        identities=SQLiteIdentityRepository(db), grants=SQLiteAuthorityGrantRepository(db),
        approvals=SQLiteApprovalRepository(db), contexts=db, audit=db,
    )
    caps = (SERVICE_RESOURCE_SEARCH, SERVICE_COMPANY_READ, CONTRACT, TIME)
    for oid in (OWNER, STAFF):
        principal = subject(oid)
        bindings.put(MicrosoftIdentityBinding(TENANT, oid, principal))
        authority.identities.put(IdentityRecord(identity_id=principal, identity_type="human",
                                                 organization_id="aot", status="active"))
        for cap in caps:
            authority.grants.put(AuthorityGrant(
                grant_id=principal + cap, subject_id=principal, capability=cap,
                organization_id="aot", client_id=None, permission=PermissionMode.OBSERVE,
                approval_required=False, status="active"))
    policy = OwnerPolicy(True, "aot", TENANT, OWNER, subject(OWNER), ADMIN)
    monkeypatch.setattr(server, "JASON_ENTRA_TENANT_ID", TENANT)
    monkeypatch.setattr(server, "_configured_jason_owner_policy", lambda: policy)
    monkeypatch.setattr(server, "approval_owner_identities", lambda: {subject(OWNER)})
    monkeypatch.setattr(server, "_auto_enroll_aot_member", lambda **kw: pytest.fail("auto-enrollment"))
    token = NS(claims={})
    monkeypatch.setattr(server, "get_access_token", lambda: token)
    monkeypatch.setattr(read_parity, "ROOT", tmp_path)
    monkeypatch.setattr(server, "_dynamic_read_capability_allowed", lambda name: name in caps)
    now = int(time.time())
    state = NS(
        case={"issued_at": now-1, "expires_at": now+600, "nonce": "1"*32, "capability": CONTRACT,
              "company_id": 31, "record_id": 51, "restricted_oid": STAFF,
              "restricted_resource_id": 13, "restricted_user_type": 6, "owner_resource_id": 12},
        calls=[], result="denied", response=page(), active=True, duplicate=False, company=31,
        db=db, bindings=bindings, authority=authority, user_type=6, license_type=1,
        positive=page(entry(51, True), entry(52, False)),
    )

    def execute(request):
        state.calls.append(request)
        principal = request.principal_id
        cap = request.capability_name
        assert principal == subject(token.claims["oid"]) and request.permission_mode == "observe"
        assert request.authority_context_id and request.requester_kind == "human"
        restricted = principal == subject(STAFF)
        status, data = "succeeded", None
        if cap == SERVICE_RESOURCE_SEARCH:
            row = {"id": 13 if restricted else 12, "userType": state.user_type, "isActive": state.active,
                   "email": request.arguments["email"], "licenseType": state.license_type}
            data = page(row, row) if state.duplicate else page(row)
        elif cap == SERVICE_COMPANY_READ:
            data = {"item": {"id": state.company}}
        else:
            assert request.client_id == "31" and request.arguments["company_id"] == 31
            if restricted:
                if state.result == "exception":
                    raise RuntimeError(PRIVATE)
                status = state.result
                data = state.response if status == "succeeded" else None
            elif cap == CONTRACT:
                data = page({"id": 51, "companyID": 31, "details": PRIVATE})
            else:
                data = state.positive
        return NS(status=NS(value=status), stage=NS(value="complete"), capability_name=cap,
                  provider_id="autotask", correlation_id=request.correlation_id, reason_codes=[PRIVATE],
                  error_code=PRIVATE if status == "failed" else None, output={} if data is None else {"data": data})

    service = NS(execute=execute)
    registry = NS(get_current=lambda **kw: NS(lifecycle_status=NS(value="active"),
                  metadata={"read_only": "true", "provider_neutral": "true"}))
    directory = NS(resolve_email=lambda **kw: kw["microsoft_object_id"] + "@example.invalid")
    app = NS(identity_authority=authority, microsoft_identity_bindings=bindings, capabilities=registry,
             microsoft_user_directory=directory, governed_orchestrator=service)
    monkeypatch.setattr(server, "_runtime", lambda: app)

    def run(oid, args=MARKER, tenant=TENANT):
        token.claims = {"tid": tenant, "oid": oid}
        path = tmp_path / "read-parity.json"
        path.write_text(json.dumps(state.case))
        path.chmod(0o600)
        result = server.execute_read_capability(state.case["capability"], dict(args))
        assert PRIVATE not in repr(result)
        assert PRIVATE not in repr(db.connection.execute("SELECT * FROM authority_audit").fetchall())
        return result

    state.run = run
    state.app = app
    return state


@pytest.mark.parametrize("status,data,expected", [
    ("denied", None, "denied"), ("failed", None, "inconclusive"),
    ("exception", None, "inconclusive"), ("succeeded", page(), "not_observed_in_bounded_result"),
    ("succeeded", page({"companyID": 31, "id": 51, "details": PRIVATE}), "record_visible"),
    ("succeeded", page({"companyID": 32, "id": 51}), "inconclusive"),
])
def test_two_sessions_only_owner_observes_and_no_replay(review, status, data, expected):
    review.result, review.response = status, data
    assert review.run(STAFF)["status"] == "unavailable"
    assert review.run(OWNER)["status"] == "awaiting_participant"
    assert review.run(STAFF) == {"status": "recorded"}
    assert review.run(OWNER) == {"status": "compared", "authorized_observation": "record_observed",
                                 "restricted_observation": expected, "permission_parity": "not_proven"}
    assert review.run(STAFF)["status"] == "unavailable"
    assert [r.principal_id for r in review.calls if r.capability_name == CONTRACT] == [
        subject(OWNER), subject(STAFF)]


@pytest.mark.parametrize("response,expected", [
    (page(entry(52, False)), "control_visible_target_absent"),
    (page(entry(52, False), entry(51, True)), "record_visible"),
    (page(entry(52, False), entry(53, True)), "unexpected_visibility"),
    (page(entry(52, False), entry(53, True, 13)), "control_visible_target_absent"),
    (page(entry(52, False), more=True), "inconclusive"), (page(), "inconclusive"),
    (page(entry(52, False, ticket=42)), "inconclusive"),
    (page(entry(52, False), entry(52, False)), "inconclusive"),
    (page(entry(52, None)), "inconclusive"), (page(entry(53, False)), "inconclusive"),
])
def test_time_control_and_field_restriction(review, response, expected):
    review.case.update(capability=TIME, ticket_id=41, billable_control_id=52)
    review.result, review.response = "succeeded", response
    assert review.run(OWNER)["status"] == "awaiting_participant"
    assert review.run(STAFF) == {"status": "recorded"}
    result = review.run(OWNER)
    assert result["restricted_observation"] == expected
    assert result["permission_parity"] == "not_proven"
    assert all(r.arguments == {"company_id": 31, "ticket_id": 41, "page_size": 20}
               for r in review.calls if r.capability_name == TIME)


@pytest.mark.parametrize("target", [entry(51, True, 13), entry(51, False), entry(51, True, ticket=40)])
def test_invalid_positive_or_own_nonbillable_never_starts_test(review, target):
    review.case.update(capability=TIME, ticket_id=41, billable_control_id=52)
    review.positive = page(target, entry(52, False))
    assert review.run(OWNER)["status"] == "inconclusive"
    assert review.run(STAFF)["status"] == "unavailable"


def test_unavailable_subject_cannot_enroll_or_submit_assertions(review):
    assert review.run(OTHER)["status"] == "unavailable"
    assert review.run(ADMIN)["status"] == "unavailable"
    assert review.run(OWNER, tenant=OTHER)["status"] == "unavailable"
    assert review.run(OWNER, {**MARKER, "principal_id": subject(STAFF)})["status"] == "unavailable"
    assert review.run(OWNER, {**MARKER, "company_id": 42})["status"] == "unavailable"
    review.case["expires_at"] -= 700
    assert review.run(OWNER)["status"] == "unavailable"
    assert not review.calls


@pytest.mark.parametrize("change", [{"license_type": 7}, {"active": False}, {"duplicate": True}, {"user_type": 5}])
def test_resource_drift_blocks_target(review, change):
    assert review.run(OWNER)["status"] == "awaiting_participant"
    vars(review).update(change)
    assert review.run(STAFF)["status"] == "unavailable"
    assert len([r for r in review.calls if r.capability_name == CONTRACT]) == 1


def test_receipt_cannot_follow_case_change_or_revocation(review):
    assert review.run(OWNER)["status"] == "awaiting_participant"
    review.case["record_id"] = 61
    assert review.run(STAFF)["status"] == "unavailable"
    review.case["record_id"] = 51
    review.bindings.put(MicrosoftIdentityBinding(TENANT, STAFF, subject(STAFF), client_id="31"))
    assert review.run(STAFF)["status"] == "unavailable"
    assert review.run(OWNER)["status"] == "unavailable"


def test_local_denial_is_not_provider_denial(review):
    review.case.update(capability=TIME, ticket_id=41, billable_control_id=None)
    assert review.run(OWNER)["status"] == "awaiting_participant"
    review.authority.grants.revoke(subject(STAFF) + TIME)
    assert review.run(STAFF) == {"status": "recorded"}
    assert review.run(OWNER)["restricted_observation"] == "local_denial"
    assert len([r for r in review.calls if r.capability_name == TIME]) == 1


def test_missing_receipt_store_prevents_read(review, monkeypatch):
    monkeypatch.setattr(review.db, "contains_authority_audit", None)
    assert review.run(OWNER)["status"] == "unavailable"
    assert not review.calls


def test_no_pair_across_auth_modes(review, monkeypatch):
    monkeypatch.setenv("JASON_AUTOTASK_REQUESTER_AUTH_MODE", "jason_managed")
    assert review.run(OWNER)["status"] == "awaiting_participant"
    monkeypatch.setenv("JASON_AUTOTASK_REQUESTER_AUTH_MODE", "impersonated")
    assert review.run(STAFF)["status"] == "unavailable"


def test_unproven_control_page_cannot_prove_filtering(review):
    review.case.update(capability=TIME, ticket_id=41, billable_control_id=52)
    assert review.run(OWNER)["status"] == "awaiting_participant"
    review.result, review.response = "succeeded", page(entry(52, False))
    review.response["jasonPagination"]["pagesFetched"] = 2
    assert review.run(STAFF) == {"status": "recorded"}
    assert review.run(OWNER)["restricted_observation"] == "inconclusive"


def test_no_case_or_untrusted_case_never_falls_through_to_ordinary_read(review, monkeypatch):
    monkeypatch.setattr(read_parity, "_private_json", lambda *_: None)
    assert review.run(OWNER)["status"] == "unavailable"
    assert not review.calls


def test_duplicate_binding_rejected_before_read(review):
    review.bindings.put(MicrosoftIdentityBinding(TENANT, OTHER, subject(STAFF)))
    assert review.run(OWNER)["status"] == "unavailable"
    assert not review.calls


@pytest.mark.parametrize("capability,mode", [
    (CONTRACT, "managed"), (TIME, "managed"), (TIME, "unproven"),
    (TIME, "filtered"), (TIME, "overexposed"), (TIME, "changed_role"),
])
def test_runtime_orchestrator_and_connector_with_synthetic_transport(review, monkeypatch, capability, mode):
    from orchestrator.tests.test_provider_read_central_orchestrator import (
        _Audit, _Secrets, _activate_in_memory, _foundation, _orchestrator,
    )

    monkeypatch.setenv("JASON_AUTOTASK_REQUESTER_AUTH_MODE", "jason_managed")
    monkeypatch.delenv("JASON_AUTOTASK_TIME_ENTRY_NATIVE_READ_PROVEN", raising=False)
    if mode != "managed":
        monkeypatch.setenv("JASON_AUTOTASK_REQUESTER_AUTH_MODE", "impersonated")
        if mode != "unproven":
            # Local test process only, matching the existing labor connector tests.
            # No real credential resolver, transport, service or persistent flag.
            monkeypatch.setenv("JASON_AUTOTASK_TIME_ENTRY_NATIVE_READ_PROVEN", "verified")
    caps, providers = _foundation()
    for name in (SERVICE_RESOURCE_SEARCH, SERVICE_COMPANY_READ, capability):
        _activate_in_memory(caps, providers, provider_id="autotask", capability_name=name)
    calls = []
    labor_subjects = []

    def request(*, url, method, params=None, **kwargs):
        calls.append(url.split("/")[-2:])
        if method != "GET":
            pytest.fail("unexpected provider write")
        if url.endswith("/zoneInformation"):
            return {"url": "https://example.autotask.invalid/atservicesrest"}
        if url.endswith("/Resources/query"):
            email = json.loads(params["search"])["filter"][0]["value"]
            return {"items": [{"id": 12 if email.startswith(OWNER) else 13, "email": email,
                               "isActive": True, "licenseType": 1, "userType": 9 if mode == "changed_role" else 6}]}
        if url.endswith("/Tickets/query"):
            return {"items": [{"id": 41, "companyID": 31}]}
        if url.endswith("/TimeEntries/query"):
            assert json.loads(params["search"]) == {
                "filter": [{"field": "ticketID", "value": 41, "op": "eq"}], "MaxRecords": 20}
            current = kwargs["headers"]["ImpersonationResourceId"]
            labor_subjects.append(current)
            rows = [entry(52, False)]
            if current == "12" or mode == "overexposed":
                rows.append(entry(51, True))
            return {"items": rows, "pageDetails": {"count": len(rows)}}
        if url.endswith("/Companies/31"):
            return {"item": {"id": 31}}
        if url.endswith("/Contracts/query"):
            assert {c["field"]: c["value"] for c in json.loads(params["search"])["filter"]} == {
                "companyID": 31, "id": 51}
            # Service account sees the record even when the person should not.
            return {"items": [{"id": 51, "companyID": 31, "internalNotes": PRIVATE}]}
        pytest.fail("unexpected endpoint or unproven labor request")

    audit = _Audit()
    review.app.capabilities = caps
    for oid in (OWNER, STAFF):
        review.bindings.put(MicrosoftIdentityBinding(
            TENANT, oid, subject(oid), email_address=oid + "@example.invalid"))
    review.app.governed_orchestrator = _orchestrator(
        caps, providers, _Secrets(), NS(request=request), audit, bindings=review.bindings)
    if capability == TIME:
        review.case.update(capability=TIME, ticket_id=41, billable_control_id=52)
        if mode in {"managed", "unproven"}:
            assert review.run(OWNER)["status"] == "inconclusive"
            assert review.run(STAFF)["status"] == "unavailable"
            assert any(x[0] == "Companies" for x in calls)
            assert not any("TimeEntries" in x for x in calls)
        else:
            assert review.run(OWNER)["status"] == "awaiting_participant", calls
            assert review.run(STAFF) == {"status": "recorded"}
            assert review.run(OWNER)["restricted_observation"] == {
                "filtered": "control_visible_target_absent", "overexposed": "record_visible",
                "changed_role": "inconclusive",
            }[mode]
            assert labor_subjects == (["12"] if mode == "changed_role" else ["12", "13"])
    else:
        assert review.run(OWNER)["status"] == "awaiting_participant", calls
        assert review.run(STAFF) == {"status": "recorded"}
        assert review.run(OWNER)["restricted_observation"] == "record_visible"
        assert calls.count(["Contracts", "query"]) == 2
    assert PRIVATE not in repr(audit.orchestration_events + audit.connector_events)
