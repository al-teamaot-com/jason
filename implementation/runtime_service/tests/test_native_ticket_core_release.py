"""The existing prepare transport admits only the installed production@2 pair."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from jason_runtime import native_objective_issuance as issue
from jason_runtime.native_approval_boundary import (
    NativeApprovalBoundary, PRODUCTION_V2, TICKET_CORE_PRODUCTION_RELEASE,
    MAINTENANCE_V2, parse_registration, validate_reviewed_contract_arguments,
)


def arguments():
    return dict(component_id="coordinated-release", candidate_sha="a"*40, rollback_sha="b"*40,
        scope_sha256="c"*64, manifest_sha256="c"*64,
        action_id=TICKET_CORE_PRODUCTION_RELEASE[0], scope_schema_id=TICKET_CORE_PRODUCTION_RELEASE[1])


def application(*, contract=PRODUCTION_V2, damage=None):
    args = arguments()
    if damage:
        damage(args)
    profile = dict(component_id="coordinated-release", policy_digest="d"*64,
        title="Release exact Ticket Core", impact="Exact synthetic replacement with original-container rollback",
        exclusions="No grants or provider credentials", maximum_lifetime_seconds=900,
        steps=[dict(capability_name=contract[0], capability_version=contract[1], arguments=args)])
    fingerprint = sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    result = dict(profile=profile, profile_sha256=fingerprint,
        expected_steps=[{**profile["steps"][0], "arguments": {**args, "native_profile_sha256": fingerprint}}])
    calls = []
    def call(operation, **payload):
        calls.append((operation, payload))
        return deepcopy(result)
    boundary = NativeApprovalBoundary(SimpleNamespace(call=call), lambda: datetime.now(timezone.utc),
                                      (contract,), "jason-autonomy-worker", "d"*64)
    return SimpleNamespace(universal_approval_handler=SimpleNamespace(
        issuer=SimpleNamespace(native_boundary=boundary))), calls


def prepare(app, **changes):
    values = dict(component="coordinated-release", candidate="a"*40, reviewed="e"*40, rollback="b"*40,
                  action_id=TICKET_CORE_PRODUCTION_RELEASE[0], scope_schema_id=TICKET_CORE_PRODUCTION_RELEASE[1])
    values.update(changes)
    return issue.prepare_review(app, **values)


def test_reachable_exact_existing_prepare_then_review_without_issuing_approval():
    app, calls = application()
    result = prepare(app)
    assert result["status"] == "reviewed_not_approved"
    assert [op for op, _ in calls] == ["prepare", "review"]
    assert calls[0][1] == dict(component_id="coordinated-release", candidate_sha="a"*40,
        reviewed_sha="e"*40, rollback_sha="b"*40, action_id=TICKET_CORE_PRODUCTION_RELEASE[0],
        scope_schema_id=TICKET_CORE_PRODUCTION_RELEASE[1])
    assert result["profile"]["steps"][0]["capability_version"] == "2.0.0"


@pytest.mark.parametrize("contract", [("release.production.native.promote", "1.0.0"), MAINTENANCE_V2])
def test_old_or_maintenance_contract_cannot_request_ticket_core_review(contract):
    app, calls = application(contract=contract)
    with pytest.raises(PermissionError):
        prepare(app)
    assert calls == []


@pytest.mark.parametrize("change", [
    {"action_id": None, "scope_schema_id": None},
    {"action_id": "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE"},
    {"scope_schema_id": "native-approval-closure-v2"},
    {"selection_policy": {"schema_version": "1.0", "organization_id": "aot", "entries": []}},
])
def test_omitted_changed_or_payload_scope_is_denied_before_root(change):
    app, calls = application()
    with pytest.raises(PermissionError):
        prepare(app, **change)
    assert calls == []


@pytest.mark.parametrize("field,value", [
    ("component_id", "approval-infrastructure"), ("action_id", "RELEASE-OTHER"),
    ("manifest_sha256", "f"*64), ("rollback_sha", "a"*40),
    ("scope_schema_id", "authority-enrollment-v1"), ("path", "/caller/root-code"),
    ("selection_policy_sha256", "f"*64),
])
def test_returned_root_profile_cannot_substitute_scope_or_trust_material(field, value):
    app, calls = application(damage=lambda args: args.update({field: value}))
    with pytest.raises(PermissionError):
        prepare(app)
    assert [op for op, _ in calls] == ["prepare", "review"]


def test_registration_requires_exact_single_current_production_version():
    value = dict(schema_version="2.0", ready=True, source_sha="a"*40, policy_digest="b"*64,
                 requester_identity_id="jason-autonomy-worker", contracts=[list(PRODUCTION_V2)])
    assert parse_registration(json.dumps(value)) == value
    value["contracts"].append(["release.production.native.promote", "1.0.0"])
    with pytest.raises(PermissionError):
        parse_registration(json.dumps(value))
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(("release.production.native.promote", "1.0.0"), arguments())
