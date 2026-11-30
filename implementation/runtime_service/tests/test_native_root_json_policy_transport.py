"""Existing native approval route for a Root-reviewed policy (no additional issuer)."""
import base64
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from types import SimpleNamespace

import pytest

from jason_runtime import native_objective_issuance as issuance
from jason_runtime.native_approval_boundary import (
    NativeApprovalBoundary, ROOT_JSON_POLICY_PUBLICATION, PRODUCTION_V2,
    validate_reviewed_contract_arguments)
from jason_runtime.owner_objective_root_client import encoded

ACTION, SCHEMA = ROOT_JSON_POLICY_PUBLICATION


def bundle():
    disabled = b'{"enabled":false}'
    enabled = b'{"enabled":true}'
    manifest = dict(
        schema_version="jason-universal-teams-policy-activation-review-v1",
        execution_approval_required=True,
        independent_exact_signed_owner_evidence_required=True,
        standing_authority=False,
        policy=dict(disabled_sha256=sha256(disabled).hexdigest(),
                    enabled_pilot_sha256=sha256(enabled).hexdigest()))
    b64 = lambda raw: base64.b64encode(raw).decode()
    return dict(policy_id="teams.workflow", manifest_b64=b64(encoded(manifest)),
                disabled_b64=b64(disabled), enabled_b64=b64(enabled))


def args(value):
    return dict(component_id="coordinated-release", candidate_sha="a"*40,
                rollback_sha="a"*40, scope_sha256="c"*64, manifest_sha256="c"*64,
                action_id=ACTION, scope_schema_id=SCHEMA,
                selection_policy_sha256=sha256(encoded(value)).hexdigest())


def app_fixture(value):
    material = args(value)
    profile = dict(component_id="coordinated-release", policy_digest="d"*64,
                   title="Reviewed Root JSON policy",
                   impact="One signed internal policy activation",
                   exclusions="No additional grant or uncontrolled restart",
                   maximum_lifetime_seconds=900,
                   steps=[dict(capability_name=PRODUCTION_V2[0],
                               capability_version=PRODUCTION_V2[1],
                               arguments=material)])
    digest = sha256(encoded(profile)).hexdigest()
    response = dict(profile=profile, profile_sha256=digest,
                    expected_steps=[{**profile["steps"][0],
                                     "arguments": dict(material, native_profile_sha256=digest)}])
    calls = []
    def call(operation, **payload):
        assert operation in ("prepare", "review")
        calls.append((operation, payload))
        return deepcopy(response)
    boundary = NativeApprovalBoundary(SimpleNamespace(call=call),
        lambda: datetime.now(timezone.utc), (PRODUCTION_V2,),
        "jason-autonomy-worker", "d"*64)
    handler = SimpleNamespace(issuer=SimpleNamespace(native_boundary=boundary))
    return SimpleNamespace(universal_approval_handler=handler), calls


def test_exact_root_policy_review_uses_same_native_plan_transport():
    reviewed = bundle()
    app, calls = app_fixture(reviewed)
    result = issuance.prepare_review(app, component="coordinated-release",
        candidate="a"*40, reviewed="b"*40, rollback="a"*40,
        action_id=ACTION, scope_schema_id=SCHEMA, selection_policy=reviewed)
    assert result["status"] == "reviewed_not_approved"
    assert result["selection_policy_sha256"] == sha256(encoded(reviewed)).hexdigest()
    assert [entry[0] for entry in calls] == ["prepare", "review"]
    assert calls[0][1]["selection_policy"] == reviewed
    assert calls[0][1]["selection_policy"] is not reviewed
    assert calls[1][1] == {"component_id": "coordinated-release"}
    assert "selection_policy" not in result["profile"]["steps"][0]["arguments"]


@pytest.mark.parametrize("mode", ["missing", "root_command", "changed_hash",
                                  "missing_approval", "wrong_size", "not_mapping"])
def test_bundle_is_rejected_before_any_root_prepare(mode):
    value = bundle()
    if mode == "missing":
        del value["manifest_b64"]
    elif mode == "root_command":
        value["command"] = "id"
    elif mode == "changed_hash":
        value["enabled_b64"] = value["disabled_b64"]
    elif mode == "missing_approval":
        manifest = json.loads(base64.b64decode(value["manifest_b64"]))
        manifest["independent_exact_signed_owner_evidence_required"] = False
        value["manifest_b64"] = base64.b64encode(encoded(manifest)).decode()
    elif mode == "wrong_size":
        value["manifest_b64"] = "e" * 180001
    else:
        value = []
    app, calls = app_fixture(bundle())
    with pytest.raises(PermissionError):
        issuance.prepare_review(app, component="coordinated-release",
            candidate="a"*40, reviewed="b"*40, rollback="a"*40,
            action_id=ACTION, scope_schema_id=SCHEMA, selection_policy=value)
    assert calls == []


def test_native_contract_requires_explicit_v2_and_exact_bundle_digest():
    value = bundle()
    material = args(value)
    validate_reviewed_contract_arguments(PRODUCTION_V2, material)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(("release.production.native.promote", "1.0.0"), material)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(PRODUCTION_V2,
            dict(material, selection_policy_sha256="not-hex"))


def test_root_bundle_stdin_checks_duplicate_json_and_size(monkeypatch):
    valid = encoded(bundle())
    monkeypatch.setattr(issuance.sys, "stdin", io.TextIOWrapper(io.BytesIO(valid)))
    assert issuance._root_policy_stdin() == bundle()
    double = valid[:-1] + b', "policy_id":"teams.workflow"}'
    monkeypatch.setattr(issuance.sys, "stdin", io.TextIOWrapper(io.BytesIO(double)))
    with pytest.raises(PermissionError, match="unique JSON"):
        issuance._root_policy_stdin()
    monkeypatch.setattr(issuance.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"x"*65537)))
    with pytest.raises(PermissionError, match="exceeds exact bound"):
        issuance._root_policy_stdin()


def test_root_publication_payload_does_not_select_unrelated_native_action():
    value = bundle()
    app, calls = app_fixture(value)
    with pytest.raises(PermissionError):
        issuance.prepare_review(app, component="coordinated-release",
            candidate="a"*40, reviewed="b"*40, rollback="a"*40,
            action_id="RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER",
            scope_schema_id="ticket-core-policy-consumer-release-v1",
            selection_policy=value)
    assert calls == []



def test_runtime_health_exposes_only_passive_native_contract_readback():
    from jason_runtime.http import RuntimeHttpApplication

    calls = []
    def observe():
        calls.append("read")
        return {"schema_version": "1.0", "status": "ready",
                "workflow_ready": True, "loaded_contracts": [["release.production.native.promote", "1.0.0"]]}
    app = RuntimeHttpApplication(ingress=None, native_approval_readback=observe)
    response = app.dispatch(method="GET", path="/healthz", headers={}, body=b"")
    assert response.status_code == 200
    assert response.body["native_approval"]["status"] == "ready"
    assert calls == ["read"]
    assert "native_approval" not in RuntimeHttpApplication(
        ingress=None).dispatch(method="GET", path="/healthz", headers={}, body=b"").body
