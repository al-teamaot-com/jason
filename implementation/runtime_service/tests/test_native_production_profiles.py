"""The shared native transport cannot turn a reviewed production action into another."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from jason_runtime import native_objective_issuance as issue
from jason_runtime.native_approval_boundary import (
    NativeApprovalBoundary, PRODUCTION_V2, MAINTENANCE_V2,
    TICKET_CORE_PRODUCTION_RELEASE, JSON_REGISTRY_ALIGNMENT,
    EXTERNAL_JSON_SELECTION_PUBLICATION, validate_reviewed_contract_arguments,
)

POLICY = {"schema_version": "1.0", "organization_id": "aot", "entries": []}
PAIRS = (TICKET_CORE_PRODUCTION_RELEASE, JSON_REGISTRY_ALIGNMENT, EXTERNAL_JSON_SELECTION_PUBLICATION)


def material(pair, *, same_source=False):
    args = dict(component_id="coordinated-release", candidate_sha="a"*40,
        rollback_sha=("a" if same_source else "b")*40,
        scope_sha256="c"*64, manifest_sha256="c"*64, action_id=pair[0], scope_schema_id=pair[1])
    if pair == EXTERNAL_JSON_SELECTION_PUBLICATION:
        args["selection_policy_sha256"] = sha256(json.dumps(POLICY, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()
    return args


def application(pair, *, contract=PRODUCTION_V2, same_source=False, damage=None):
    args = material(pair, same_source=same_source)
    if damage:
        damage(args)
    profile = dict(component_id="coordinated-release", policy_digest="d"*64,
        title="Exact reviewed production action", impact="One bounded synthetic reviewed scope",
        exclusions="No trust, authority or provider action", maximum_lifetime_seconds=900,
        steps=[dict(capability_name=contract[0], capability_version=contract[1], arguments=args)])
    fingerprint = sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    result = dict(profile=profile, profile_sha256=fingerprint,
        expected_steps=[{**profile["steps"][0], "arguments": {**args, "native_profile_sha256": fingerprint}}])
    calls = []
    def call(operation, **payload):
        calls.append((operation, deepcopy(payload)))
        return deepcopy(result)
    boundary = NativeApprovalBoundary(SimpleNamespace(call=call), lambda: datetime.now(timezone.utc),
                                      (contract,), "jason-autonomy-worker", "d"*64)
    return SimpleNamespace(universal_approval_handler=SimpleNamespace(
        issuer=SimpleNamespace(native_boundary=boundary))), calls


def prepare(app, pair, *, same_source=False, **changes):
    args = dict(component="coordinated-release", candidate="a"*40, reviewed="e"*40,
        rollback=("a" if same_source else "b")*40, action_id=pair[0], scope_schema_id=pair[1])
    if pair == EXTERNAL_JSON_SELECTION_PUBLICATION:
        args["selection_policy"] = deepcopy(POLICY)
    args.update(changes)
    return issue.prepare_review(app, **args)


@pytest.mark.parametrize("pair", PAIRS)
def test_exact_prepare_review_never_issues_or_executes(pair):
    app, calls = application(pair)
    result = prepare(app, pair)
    assert result["status"] == "reviewed_not_approved"
    assert [op for op, _ in calls] == ["prepare", "review"]
    assert (calls[0][1]["action_id"], calls[0][1]["scope_schema_id"]) == pair
    if pair == EXTERNAL_JSON_SELECTION_PUBLICATION:
        assert calls[0][1]["selection_policy"] == POLICY
        assert "selection_policy" not in result["profile"]["steps"][0]["arguments"]
        assert result["selection_policy_sha256"] == material(pair)["selection_policy_sha256"]
    else:
        assert "selection_policy" not in calls[0][1]


@pytest.mark.parametrize("pair", PAIRS)
@pytest.mark.parametrize("contract", [("release.production.native.promote", "1.0.0"), MAINTENANCE_V2])
def test_prior_contracts_cannot_select_new_production_actions(pair, contract):
    app, calls = application(pair, contract=contract)
    with pytest.raises(PermissionError):
        prepare(app, pair)
    assert not calls


@pytest.mark.parametrize("pair", (JSON_REGISTRY_ALIGNMENT, EXTERNAL_JSON_SELECTION_PUBLICATION))
def test_same_source_is_allowed_only_for_exact_data_or_configuration_profile(pair):
    app, calls = application(pair, same_source=True)
    assert prepare(app, pair, same_source=True)["status"] == "reviewed_not_approved"
    args = material(TICKET_CORE_PRODUCTION_RELEASE, same_source=True)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(PRODUCTION_V2, args)


@pytest.mark.parametrize("pair", PAIRS)
@pytest.mark.parametrize("field,value", [
    ("component_id", "approval-infrastructure"), ("action_id", "CALLER-PRODUCTION-ACTION"),
    ("scope_schema_id", "caller-schema-v1"), ("manifest_sha256", "f"*64),
    ("path", "/caller/payload"), ("selection_policy", POLICY),
])
def test_returned_scope_cannot_add_paths_or_substitute_other_action(pair, field, value):
    app, _ = application(pair, damage=lambda args: args.update({field: value}))
    with pytest.raises(PermissionError):
        prepare(app, pair)


@pytest.mark.parametrize("pair", (TICKET_CORE_PRODUCTION_RELEASE, JSON_REGISTRY_ALIGNMENT))
def test_only_external_publication_carries_private_selection_payload(pair):
    app, calls = application(pair)
    with pytest.raises(PermissionError):
        prepare(app, pair, selection_policy=POLICY)
    assert not calls
    args = material(pair)
    args["selection_policy_sha256"] = "f"*64
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(PRODUCTION_V2, args)


@pytest.mark.parametrize("damage", [
    lambda args: args.pop("selection_policy_sha256"),
    lambda args: args.update(selection_policy_sha256="f"*64),
    lambda args: args.update(selection_policy_sha256="not-a-digest"),
])
def test_publication_cannot_omit_or_substitute_requested_policy_digest(damage):
    app, _ = application(EXTERNAL_JSON_SELECTION_PUBLICATION, damage=damage)
    with pytest.raises(PermissionError):
        prepare(app, EXTERNAL_JSON_SELECTION_PUBLICATION)


def test_missing_external_publication_payload_denied_before_root():
    app, calls = application(EXTERNAL_JSON_SELECTION_PUBLICATION)
    with pytest.raises(PermissionError):
        prepare(app, EXTERNAL_JSON_SELECTION_PUBLICATION, selection_policy=None)
    assert not calls


def cli_fixture(monkeypatch, pair, *, changes=(), payload=None):
    import io
    import sys
    from types import ModuleType
    app, calls = application(pair)
    constructed = []
    composition = ModuleType("jason_runtime.composition")
    composition.RuntimeSettings = SimpleNamespace(from_env=lambda: "private-test-settings")
    def build(settings):
        constructed.append(settings)
        return app
    composition.build_runtime_application = build
    maintenance = ModuleType("jason_runtime.maintenance_process")
    maintenance.http_runtime_settings = lambda settings: ("http-only", settings)
    monkeypatch.setitem(sys.modules, "jason_runtime.composition", composition)
    monkeypatch.setitem(sys.modules, "jason_runtime.maintenance_process", maintenance)
    args = ["native_objective_issuance", "--component", "coordinated-release", "--prepare-review",
            "--candidate-sha", "a"*40, "--reviewed-sha", "e"*40, "--rollback-sha", "b"*40,
            "--action-id", pair[0], "--scope-schema-id", pair[1]]
    if pair == EXTERNAL_JSON_SELECTION_PUBLICATION:
        args.append("--selection-policy-stdin")
    args.extend(changes)
    monkeypatch.setattr(sys, "argv", args)
    raw = json.dumps(POLICY).encode() if payload is None else payload
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    return calls, constructed


@pytest.mark.parametrize("pair", PAIRS)
def test_actual_cli_reaches_exact_prepare_and_review_without_issuance(monkeypatch, capsys, pair):
    calls, constructed = cli_fixture(monkeypatch, pair)
    issue.main()
    value = json.loads(capsys.readouterr().out)
    assert value["status"] == "reviewed_not_approved"
    assert constructed == [("http-only", "private-test-settings")]
    assert [op for op, _ in calls] == ["prepare", "review"]
    assert (calls[0][1]["action_id"], calls[0][1]["scope_schema_id"]) == pair


@pytest.mark.parametrize("changes", [
    ("--component", "approval-infrastructure"),
    ("--scope-schema-id", "json-registry-consumer-alignment-v1"),
    ("--action-id", "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS"),
])
def test_cli_cross_component_or_scope_fails_before_application_construction(monkeypatch, changes):
    calls, constructed = cli_fixture(monkeypatch, EXTERNAL_JSON_SELECTION_PUBLICATION, changes=changes)
    with pytest.raises(SystemExit) as error:
        issue.main()
    assert error.value.code == 2
    assert not constructed and not calls


def test_cli_bad_private_policy_fails_before_application_construction(monkeypatch):
    calls, constructed = cli_fixture(monkeypatch, EXTERNAL_JSON_SELECTION_PUBLICATION, payload=b"x"*131073)
    with pytest.raises(PermissionError):
        issue.main()
    assert not constructed and not calls
