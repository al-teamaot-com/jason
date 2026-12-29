"""Only exact, privately retained JSON selection review crosses existing prepare."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from jason_runtime.native_approval_boundary import (
    JSON_SELECTION_PUBLICATION, MAINTENANCE_V2, NativeApprovalBoundary,
    MAINTENANCE_ANCHOR_SUCCESSOR, JSON_PLAYBOOK_ADMIN_ENROLLMENT, ISOLATED_PARTNER_PILOT,
    validate_reviewed_contract_arguments)
from jason_runtime import native_objective_issuance as issuance
from jason_runtime.owner_objective_root_client import ObjectiveRootClient, encoded

ACTION, SCHEMA = JSON_SELECTION_PUBLICATION


def selection():
    return {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": "fixture_activity", "version": "1.0.0", "fingerprint": "a" * 64,
        "client_id": "10", "target_id": "100", "enabled": False,
        "allowed_read_capabilities": ["service.ticket.search"],
        "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true"}}]}


def arguments(value):
    return dict(component_id="approval-infrastructure", candidate_sha="a" * 40, rollback_sha="b" * 40,
        scope_sha256="c" * 64, manifest_sha256="d" * 64, action_id=ACTION, scope_schema_id=SCHEMA,
        selection_policy_sha256=sha256(encoded(value)).hexdigest())


def boundary(value=None, *, version="2.0.0", alter=None):
    value = selection() if value is None else value
    args = arguments(value)
    if alter:
        alter(args)
    profile = dict(component_id="approval-infrastructure", policy_digest="e" * 64,
        title="Review exact selection change", impact="Fixture 10/100: disabled; ticket hold enabled; fixture_activity@1.0.0",
        exclusions="No action grants, activation or provider execution", maximum_lifetime_seconds=900,
        steps=[dict(capability_name=MAINTENANCE_V2[0], capability_version=version, arguments=args)])
    digest = sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    result = dict(profile=profile, profile_sha256=digest, expected_steps=[{
        **profile["steps"][0], "arguments": {**args, "native_profile_sha256": digest}}])
    calls = []
    def call(operation, **payload):
        assert operation in {"prepare", "review"}
        calls.append((operation, payload))
        return deepcopy(result)
    port = NativeApprovalBoundary(SimpleNamespace(call=call), lambda: datetime.now(timezone.utc),
        ((MAINTENANCE_V2[0], version),), "jason-autonomy-worker", "e" * 64)
    return SimpleNamespace(universal_approval_handler=SimpleNamespace(issuer=SimpleNamespace(native_boundary=port))), calls


def prepare(app, **overrides):
    kwargs = dict(component="approval-infrastructure", candidate="a" * 40, reviewed="f" * 40,
        rollback="b" * 40, action_id=ACTION, scope_schema_id=SCHEMA, selection_policy=selection())
    return issuance.prepare_review(app, **{**kwargs, **overrides})


def test_exact_selection_is_privately_forwarded_and_bound_without_card_or_effect():
    value = selection()
    value["entries"][0]["selector_context"]["description"] = "Synthetic café"
    app, calls = boundary(value)
    result = prepare(app, selection_policy=value)
    assert result["status"] == "reviewed_not_approved"
    assert result["selection_policy_sha256"] == sha256(encoded(value)).hexdigest()
    assert [call[0] for call in calls] == ["prepare", "review"]
    assert calls[0][1]["selection_policy"] == value and calls[0][1]["selection_policy"] is not value
    assert calls[1] == ("review", {"component_id": "approval-infrastructure"})
    step = result["profile"]["steps"][0]
    assert step["arguments"]["selection_policy_sha256"] == result["selection_policy_sha256"]
    assert "selection_policy" not in step["arguments"]
    assert "10/100" in result["profile"]["impact"] and "ticket hold" in result["profile"]["impact"]


@pytest.mark.parametrize("change", ["missing", "list", "extra_root", "extra_entry", "invalid_hold", "cross_tenant", "oversize"])
def test_malformed_selection_is_rejected_before_any_root_request(change):
    value = selection()
    if change == "missing": value = None
    elif change == "list": value = []
    elif change == "extra_root": value["path"] = "/caller/chosen"
    elif change == "extra_entry": value["entries"][0]["grant"] = {"permission": "execute"}
    elif change == "invalid_hold": value["entries"][0]["selector_context"]["legacy_ticket_hold"] = "false"
    elif change == "cross_tenant": value["organization_id"] = "other"
    else:
        value["entries"] = [{**deepcopy(value["entries"][0]), "target_id": str(100 + index),
            "selector_context": {"target_type": "ticket", "legacy_ticket_hold": "true",
                **{"fact_" + str(i): "x" * 128 for i in range(14)}}} for index in range(100)]
        assert len(encoded(value)) > 131072
    app, calls = boundary()
    with pytest.raises(PermissionError):
        prepare(app, selection_policy=value)
    assert not calls


@pytest.mark.parametrize("version,action,schema", [
    ("1.0.0", ACTION, SCHEMA),
    ("2.0.0", None, None),
    ("2.0.0", "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    ("2.0.0", "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
    ("2.0.0", *MAINTENANCE_ANCHOR_SUCCESSOR),
    ("2.0.0", *JSON_PLAYBOOK_ADMIN_ENROLLMENT),
    ("2.0.0", ACTION, "authority-enrollment-v1"),
])
def test_payload_cannot_select_another_or_unadmitted_action(version, action, schema):
    app, calls = boundary(version=version)
    with pytest.raises(PermissionError):
        prepare(app, action_id=action, scope_schema_id=schema)
    assert not calls


@pytest.mark.parametrize("damage", ["missing_hash", "wrong_hash", "bad_hash", "raw_policy", "wrong_action"])
def test_root_review_cannot_substitute_or_hide_selection_material(damage):
    def alter(args):
        if damage == "missing_hash": del args["selection_policy_sha256"]
        elif damage == "wrong_hash": args["selection_policy_sha256"] = "f" * 64
        elif damage == "bad_hash": args["selection_policy_sha256"] = "unbound"
        elif damage == "raw_policy": args["selection_policy"] = selection()
        else:
            args["action_id"], args["scope_schema_id"] = "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"
    app, calls = boundary(alter=alter)
    with pytest.raises(PermissionError):
        prepare(app)
    assert [call[0] for call in calls] == ["prepare", "review"]


def test_exact_payload_hash_preserves_array_order_instead_of_substituting_health_digest():
    value = selection()
    value["entries"].append({**deepcopy(value["entries"][0]), "target_id": "101"})
    app, _ = boundary(value)
    result = prepare(app, selection_policy=value)
    assert result["selection_policy_sha256"] == sha256(encoded(value)).hexdigest()
    value["entries"].reverse()
    with pytest.raises(PermissionError, match="changed"):
        prepare(app, selection_policy=value)


@pytest.mark.parametrize("version,action,schema", [
    ("1.0.0", None, None),
    ("2.0.0", "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    ("2.0.0", "REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
    ("2.0.0", *MAINTENANCE_ANCHOR_SUCCESSOR),
    ("2.0.0", *JSON_PLAYBOOK_ADMIN_ENROLLMENT),
])
def test_other_signed_native_actions_reject_the_publication_hash(version, action, schema):
    args = arguments(selection())
    if action is None:
        del args["action_id"]; del args["scope_schema_id"]
    else:
        args.update(action_id=action, scope_schema_id=schema)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments((MAINTENANCE_V2[0], version), args)


def cli_args():
    return ["native-objective-issuance", "--component", "approval-infrastructure", "--prepare-review",
        "--candidate-sha", "a" * 40, "--reviewed-sha", "f" * 40, "--rollback-sha", "b" * 40,
        "--action-id", ACTION, "--scope-schema-id", SCHEMA, "--selection-policy-stdin"]


def test_existing_cli_reads_private_bounded_standard_input_for_prepare_only(monkeypatch, capsys):
    from jason_runtime import composition, maintenance_process
    app, calls = boundary()
    monkeypatch.setattr(issuance.sys, "argv", cli_args())
    monkeypatch.setattr(issuance.sys, "stdin", io.TextIOWrapper(io.BytesIO(encoded(selection()))))
    monkeypatch.setattr(composition.RuntimeSettings, "from_env", lambda: object())
    monkeypatch.setattr(maintenance_process, "http_runtime_settings", lambda settings: settings)
    monkeypatch.setattr(composition, "build_runtime_application", lambda settings: app)
    issuance.main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "reviewed_not_approved"
    assert result["selection_policy_sha256"] == sha256(encoded(selection())).hexdigest()
    assert [call[0] for call in calls] == ["prepare", "review"]


@pytest.mark.parametrize("case", ["missing_input_flag", "wrong_action", "issue_with_payload", "issue_with_selector"])
def test_cli_cannot_smuggle_selection_or_selectors_into_other_operations(monkeypatch, case):
    from jason_runtime import composition
    argv = cli_args()
    if case == "missing_input_flag": argv.remove("--selection-policy-stdin")
    elif case == "wrong_action":
        argv[argv.index(ACTION)] = "ENROLL-EXACT-FINITE-CLIENT-AUTHORITY"
        argv[argv.index(SCHEMA)] = "authority-enrollment-v1"
    else:
        argv = ["native-objective-issuance", "--component", "approval-infrastructure",
            "--scope-sha256", "c" * 64, "--request-id", "a" * 32]
        argv += ["--selection-policy-stdin"] if case == "issue_with_payload" else ["--action-id", ACTION, "--scope-schema-id", SCHEMA]
    monkeypatch.setattr(issuance.sys, "argv", argv)
    monkeypatch.setattr(composition, "build_runtime_application", lambda settings: pytest.fail("must reject before runtime"))
    with pytest.raises(SystemExit) as caught:
        issuance.main()
    assert caught.value.code == 2


@pytest.mark.parametrize("raw", [b'{"schema_version":"1.0","schema_version":"1.0","organization_id":"aot","entries":[]}',
                                  b"x" * 131073])
def test_cli_raw_duplicate_keys_and_size_fail_before_composition(monkeypatch, raw):
    from jason_runtime import composition
    monkeypatch.setattr(issuance.sys, "argv", cli_args())
    monkeypatch.setattr(issuance.sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    monkeypatch.setattr(composition, "build_runtime_application", lambda settings: pytest.fail("must reject before runtime"))
    with pytest.raises(PermissionError):
        issuance.main()


def test_existing_overall_root_transport_size_bound_is_unchanged_and_precedes_spool_write(tmp_path):
    client = ObjectiveRootClient(tmp_path / "missing-spool")
    with pytest.raises(ValueError, match="size bound"):
        client.call("prepare", selection_policy={"oversize": "x" * 196609})
    assert not client.spool.exists()


@pytest.mark.parametrize("pair", [MAINTENANCE_ANCHOR_SUCCESSOR, JSON_PLAYBOOK_ADMIN_ENROLLMENT, ISOLATED_PARTNER_PILOT])
@pytest.mark.parametrize("version", ["1.0.0", "2.0.0"])
def test_payload_free_source_selectors_still_require_independently_admitted_version_and_exact_root_reply(pair, version):
    action, schema = pair
    def alter(args):
        args.pop("selection_policy_sha256")
        args.update(action_id=action, scope_schema_id=schema)
    app, calls = boundary(version=version, alter=alter)
    if version == "1.0.0":
        with pytest.raises(PermissionError):
            prepare(app, action_id=action, scope_schema_id=schema, selection_policy=None)
        assert not calls
        return
    result = prepare(app, action_id=action, scope_schema_id=schema, selection_policy=None)
    assert result["status"] == "reviewed_not_approved"
    assert "selection_policy_sha256" not in result
    assert "selection_policy" not in calls[0][1]
    assert [call[0] for call in calls] == ["prepare", "review"]
    with pytest.raises(PermissionError, match="changed"):
        prepare(app, action_id="ENROLL-EXACT-FINITE-CLIENT-AUTHORITY",
            scope_schema_id="authority-enrollment-v1", selection_policy=None)


@pytest.mark.parametrize("pair", [
    ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
    JSON_PLAYBOOK_ADMIN_ENROLLMENT, JSON_SELECTION_PUBLICATION,
])
def test_same_reviewed_source_can_prepare_exact_enrollment_or_data_publication(pair):
    action, schema = pair
    def alter(args):
        if pair != JSON_SELECTION_PUBLICATION:
            args.pop("selection_policy_sha256")
        args.update(action_id=action, scope_schema_id=schema, rollback_sha="a" * 40)
    app, calls = boundary(alter=alter)
    result = prepare(app, action_id=action, scope_schema_id=schema, rollback="a" * 40,
        selection_policy=selection() if pair == JSON_SELECTION_PUBLICATION else None)
    assert result["status"] == "reviewed_not_approved"
    assert len(calls) == 2


@pytest.mark.parametrize("pair", [MAINTENANCE_ANCHOR_SUCCESSOR, ISOLATED_PARTNER_PILOT,
    ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2")])
def test_code_replacement_still_requires_distinct_rollback_source(pair):
    args = arguments(selection())
    args.pop("selection_policy_sha256")
    args.update(action_id=pair[0], scope_schema_id=pair[1], rollback_sha="a" * 40)
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(MAINTENANCE_V2, args)

@pytest.mark.parametrize("damage", ["wrong_schema", "wrong_component", "raw_command", "raw_manifest", "same_revision", "wrong_version"])
def test_isolated_partner_pilot_issuer_never_accepts_unbound_scope(damage):
    args = arguments(selection())
    args.pop("selection_policy_sha256")
    args.update(action_id=ISOLATED_PARTNER_PILOT[0], scope_schema_id=ISOLATED_PARTNER_PILOT[1])
    validate_reviewed_contract_arguments(MAINTENANCE_V2, args)
    contract = MAINTENANCE_V2
    if damage == "wrong_schema": args["scope_schema_id"] = "authority-enrollment-v1"
    elif damage == "wrong_component": args["component_id"] = "coordinated-release"
    elif damage == "raw_command": args["command"] = "fixture"
    elif damage == "raw_manifest": args["runtime_manifest"] = {}
    elif damage == "same_revision": args["rollback_sha"] = args["candidate_sha"]
    else: contract = (MAINTENANCE_V2[0], "1.0.0")
    with pytest.raises(PermissionError):
        validate_reviewed_contract_arguments(contract, args)
