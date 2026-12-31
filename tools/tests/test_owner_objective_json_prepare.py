"""Existing Root prepare transport retains exact typed JSON scope, never authority.

Private Root store and a bounded independently-admitted anchor port only. These
tests never instantiate a production application, send a card, or grant access.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from test_owner_objective_json_policy import admin_args, selection_args
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_json_policy as j
from tools import owner_objective_root_worker as worker
from tools.pmv4_teams_objective_store import RootObjectiveStore


BASE_PAIRS = (
    ("REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE", "native-approval-closure-v2"),
    ("ENROLL-EXACT-FINITE-CLIENT-AUTHORITY", "authority-enrollment-v1"),
)


def catalogue(*extra):
    return dict(schema_version="1.0", capability_name=j.CONTRACT[0],
        capability_version="2.0.0", anchor_source_sha="3" * 40,
        actions=[dict(action_id=action, scope_schema_id=schema, title="Exact reviewed action")
                 for action, schema in (*BASE_PAIRS, *extra)])


def offer(plan):
    profile = j.profile(plan)
    return dict(scope=plan.scope(), profile=profile.material(), profile_sha256=profile.sha256)


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    plan = j.build_selection_plan(**selection_args())
    cfg = json.loads(plan.baselines[p.CONFIG])
    store_path = tmp_path / "private-root-store"
    store_path.mkdir(mode=0o700)
    store = RootObjectiveStore(root=store_path, production=False)
    state = dict(plan=plan, offer=offer(plan), admitted=catalogue(
        (j.SELECTION_ACTION, j.SELECTION_SCHEMA), (j.ADMIN_ACTION, j.ADMIN_SCHEMA)), calls=[])

    def read(path, *args, **kwargs):
        assert Path(path) == Path(cfg["activation_path"])
        return p.canonical(p.registration_for(cfg))

    def anchor(operation, *args, **kwargs):
        state["calls"].append((operation, args, deepcopy(kwargs)))
        if operation == "maintenance-catalogue":
            assert not args and not kwargs
            return deepcopy(state["admitted"])
        assert operation == "review-action"
        assert args[2:] == (plan.source_sha, plan.reviewed_sha, cfg["source_sha"])
        return deepcopy(state["offer"])

    monkeypatch.setattr(worker, "root_read", read)
    monkeypatch.setattr(worker, "anchor_call", anchor)
    ports = dict(registered_profiles=(), policy_digest=cfg["policy_digest"],
        current_owner_identity=lambda tenant, oid: cfg["owner_identity_id"],
        allowed_components=frozenset({j.COMPONENT}))
    context = (store, worker.RegisteredNativeOperations((), allow_empty=True), ports, None, p.canonical)
    message = dict(schema_version="1.0", operation="prepare", observation_id="1" * 32,
        component_id=j.COMPONENT, candidate_sha=plan.source_sha, reviewed_sha=plan.reviewed_sha,
        rollback_sha=cfg["source_sha"], action_id=j.SELECTION_ACTION, scope_schema_id=j.SELECTION_SCHEMA,
        selection_policy=deepcopy(selection_args()["selection_policy"]))
    return SimpleNamespace(plan=plan, cfg=cfg, store=store, state=state, ports=ports,
        context=context, message=message, call=lambda msg=None: worker.process(
            message if msg is None else msg, cfg, context))


def test_existing_prepare_retains_exact_private_policy_and_review_only(prepared):
    f = prepared
    original = deepcopy(f.message["selection_policy"])
    result = f.call()
    row = f.store.reviewed_offer(j.COMPONENT)
    assert row["scope"] == f.plan.scope()
    assert row["scope"]["selection_policy"] == original
    assert result["profile"] == row["profile"]
    assert result["profile_sha256"] == j.profile(f.plan).sha256
    args = result["expected_steps"][0]["arguments"]
    assert args["selection_policy_sha256"] == p.hash_bytes(j.policy_bytes(original))
    assert args["native_profile_sha256"] == result["profile_sha256"]
    review = [row for row in f.state["calls"] if row[0] == "review-action"]
    assert len(review) == 1 and review[0][1][:2] == (j.SELECTION_ACTION, j.SELECTION_SCHEMA)
    assert review[0][2] == {"selection_policy": original}
    # Changing caller-owned memory cannot change the retained offer or its hash.
    f.message["selection_policy"]["entries"][0]["enabled"] = True
    restarted = RootObjectiveStore(root=f.store.root, production=False)
    assert restarted.reviewed_offer(j.COMPONENT) == row
    assert not list(f.store.root.glob("planapproval-*"))
    assert not list(f.store.root.glob("*handoff*"))
    assert {path.name for path in f.store.root.iterdir()} == {
        "review-approval-infrastructure.json",
        "review-approval-infrastructure-" + result["profile_sha256"] + ".json"}


def test_maintenance_receipt_index_follows_retention_and_never_replays(prepared, tmp_path, monkeypatch):
    f = prepared
    requests, results = tmp_path / "requests", tmp_path / "results"
    for directory, mode in ((requests, 0o700), (results, 0o755), (tmp_path / "processed", 0o700)):
        directory.mkdir()
        directory.chmod(mode)
    monkeypatch.setattr(worker, "CURRENT_RESULTS", results)
    pointer = results / "maintenance-review.json"

    def submit(observation, message=f.message, context=f.context):
        raw = p.canonical({**message, "observation_id": observation * 32})
        name = p.hash_bytes(raw) + ".json"
        (requests / name).write_bytes(raw)
        (requests / name).chmod(0o600)
        assert worker.drain_one(f.cfg, context, spool=tmp_path, private=f.store.root,
            request_uid=os.geteuid(), result_uid=os.geteuid(), results_directory=results)
        return json.loads((results / name).read_bytes())

    first = submit("1")
    assert first["status"] == "succeeded"
    assert pointer.stat().st_mode & 0o777 == 0o444
    assert json.loads(pointer.read_bytes()) == dict(source_sha=f.cfg["source_sha"],
        request_id=first["request_id"], profile_sha256=first["result"]["profile_sha256"])
    second = submit("2")
    assert json.loads(pointer.read_bytes())["request_id"] == second["request_id"]
    assert submit("1") == first
    assert json.loads(pointer.read_bytes())["request_id"] == second["request_id"]

    # An older retained offer may have no public reference. Only a successful
    # ordinary worker review can restore it without preparing a replacement.
    pointer.unlink()
    offer = f.store.reviewed_offer(j.COMPONENT)
    handler = worker.ApprovalInfrastructureObjective(offer, f.cfg)
    operations = worker.RegisteredNativeOperations((worker.NativeOperationBinding(handler.profile, handler),))
    context = (f.store, operations, {**f.ports, "registered_profiles": operations.profiles}, None, p.canonical)
    review = dict(schema_version="1.0", operation="review", component_id=j.COMPONENT)
    monkeypatch.setattr(handler, "preflight", lambda **kw: False)
    assert submit("4", review, context)["status"] == "denied" and not pointer.exists()
    monkeypatch.setattr(handler, "preflight", lambda **kw: True)
    restored = submit("5", review, context)
    assert restored["status"] == "succeeded"
    assert json.loads(pointer.read_bytes())["request_id"] == restored["request_id"]
    assert f.store.reviewed_offer(j.COMPONENT) == offer

    def interrupted(**kwargs):
        assert not pointer.exists()
        raise OSError("interrupted replacement")
    monkeypatch.setattr(f.store, "retain_reviewed_offer", interrupted)
    assert submit("3")["status"] == "denied"
    assert not pointer.exists() and not list(f.store.root.glob("planapproval-*"))


def test_prepared_owner_profile_names_complete_exact_selection_change(prepared):
    f = prepared
    impact = f.call()["profile"]["impact"]
    selected = f.message["selection_policy"]["entries"][0]
    scope = f.store.reviewed_offer(j.COMPONENT)["scope"]
    assert scope["selection_before"] is None
    assert scope["selection_policy"] == f.message["selection_policy"]
    assert scope["selection_after"]["bindings"] == [{**selected,
        "allowed_read_capabilities": sorted(selected["allowed_read_capabilities"])}]
    assert impact.startswith("Publish selection; reload the same Runtime/MCP containers. "
        + "ADD playbook=" + selected["playbook_id"]
        + " client=" + selected["client_id"] + " target=" + selected["target_id"] + ": ")
    for label, value in (("version", selected["version"]), ("fingerprint", selected["fingerprint"]),
            ("enabled", False), ("reads", sorted(selected["allowed_read_capabilities"])),
            ("context", selected["selector_context"])):
        assert label + "=" + json.dumps(value, sort_keys=True, separators=(",", ":")) in impact
    assert '"legacy_ticket_hold":"true"' in impact
    assert '"creator_resource_id":"123"' in impact
    assert len(impact) <= 800


def test_admin_prepare_uses_separate_payload_free_typed_scope(prepared):
    f = prepared
    plan = j.build_admin_plan(**admin_args())
    f.state["offer"] = offer(plan)
    msg = {key: value for key, value in f.message.items() if key != "selection_policy"}
    msg.update(action_id=j.ADMIN_ACTION, scope_schema_id=j.ADMIN_SCHEMA)
    result = f.call(msg)
    args = result["expected_steps"][0]["arguments"]
    assert "selection_policy_sha256" not in args
    assert f.store.reviewed_offer(j.COMPONENT)["scope"] == plan.scope()
    assert [row[2] for row in f.state["calls"] if row[0] == "review-action"] == [{}]
    assert not list(f.store.root.glob("planapproval-*"))


@pytest.mark.parametrize("change", ["missing_payload", "payload_other_action", "payload_other_component",
    "v1_contract", "unadmitted_action", "inactive_owner", "half_selector"])
def test_prepare_denies_unadmitted_or_inexact_request_before_review(prepared, change):
    f = prepared
    msg = deepcopy(f.message)
    if change == "missing_payload":
        del msg["selection_policy"]
    elif change == "payload_other_action":
        msg.update(action_id=j.ADMIN_ACTION, scope_schema_id=j.ADMIN_SCHEMA)
    elif change == "payload_other_component":
        msg["component_id"] = "coordinated-controller"
    elif change == "v1_contract":
        f.cfg["maintenance_contract_version"] = "1.0.0"
    elif change == "unadmitted_action":
        f.state["admitted"] = catalogue()
    elif change == "inactive_owner":
        f.ports["current_owner_identity"] = lambda *args: None
    elif change == "half_selector":
        del msg["scope_schema_id"]
    with pytest.raises(PermissionError):
        f.call(msg)
    assert not [row for row in f.state["calls"] if row[0] != "maintenance-catalogue"]
    assert not list(f.store.root.iterdir())


def test_prepare_denies_a_different_valid_returned_selection(prepared):
    f = prepared
    args = selection_args()
    args["selection_policy"]["entries"][0]["selector_context"]["max_actions"] = "7"
    args["evidence"]["selection_after"] = j.selection_validation(
        args["selection_policy"], args["evidence"]["selection_after"]["versions"])
    f.state["offer"] = offer(j.build_selection_plan(**args))
    with pytest.raises(PermissionError, match="PREPARE_SELECTION_CHANGED"):
        f.call()
    assert not list(f.store.root.iterdir())


def test_prepare_denies_substituted_admin_scope(prepared):
    f = prepared
    f.state["offer"] = offer(j.build_admin_plan(**admin_args()))
    with pytest.raises(PermissionError, match="PREPARE_SELECTED_ACTION_CHANGED"):
        f.call()
    assert not list(f.store.root.iterdir())


def test_existing_anchor_port_uses_stdin_and_fixed_isolated_entry(monkeypatch):
    observed = []
    selected = selection_args()["selection_policy"]
    selected["entries"][0]["selector_context"]["review_note"] = "révision"
    def run(argv, **kwargs):
        observed.append((argv, kwargs))
        return SimpleNamespace(returncode=0, stdout=b'{"reviewed":true}')
    monkeypatch.setattr(subprocess, "run", run)
    args = (j.SELECTION_ACTION, j.SELECTION_SCHEMA, "1" * 40, "2" * 40, "3" * 40)
    assert worker.anchor_call("review-action", *args, selection_policy=selected) == {"reviewed": True}
    argv, kwargs = observed[0]
    assert argv == ["/usr/bin/python3", "-I", "-B", str(worker.ANCHOR_ENTRY), "review-action", *args]
    assert kwargs == dict(cwd="/", capture_output=True, timeout=180, input=j.policy_bytes(selected))
    assert b"r\xc3\xa9vision" in kwargs["input"]
    assert not any("review_note" in token or "révision" in token for token in argv)


@pytest.mark.parametrize("change", ["wrong_operation", "wrong_pair", "oversized", "not_mapping"])
def test_anchor_port_never_starts_a_process_for_invalid_payload(monkeypatch, change):
    selected = selection_args()["selection_policy"]
    operation = "review-action"
    args = (j.SELECTION_ACTION, j.SELECTION_SCHEMA, "1" * 40, "2" * 40, "3" * 40)
    if change == "wrong_operation":
        operation = "preflight"
    elif change == "wrong_pair":
        args = (j.ADMIN_ACTION, j.ADMIN_SCHEMA, *args[2:])
    elif change == "oversized":
        selected["entries"][0]["selector_context"]["review_note"] = "x" * 131073
    else:
        selected = []
    def unexpected(*args, **kwargs):
        pytest.fail("inexact selection payload reached the independent entry")
    monkeypatch.setattr(subprocess, "run", unexpected)
    with pytest.raises(PermissionError):
        worker.anchor_call(operation, *args, selection_policy=selected)
