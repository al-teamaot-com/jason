"""Fixed publication probe consumes the real normal-worker binding factory."""
from copy import deepcopy
import json

import pytest

from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from jason_runtime.json_registered_ticket_worker import default_registered_ticket_bindings
from test_owner_objective_json_policy import (
    REPO, inactive_readback, run_selection_probe, selection_args, semantic_bindings,
)
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_json_policy as j


def selected_binding(playbook_id, *, enabled=True):
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates" /
                         (playbook_id + ".v1.json")).read_bytes())
    binding = next(binding for binding in default_registered_ticket_bindings()
                   if binding.playbook_id == playbook_id)
    context = dict(target_type="ticket", legacy_ticket_hold="true")
    if playbook_id == "gpt_insights_tech_assist":
        context["creator_resource_id"] = "123"
    target = "143305" if playbook_id == "unsupported_triage_human_review" else "99"
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "client_id": "10", "target_id": target,
        "allowed_read_capabilities": sorted(binding.read_capabilities),
        "enabled": enabled, "selector_context": context}]}
    bind_document(policy, payload)
    return payload, policy


def bind_document(policy, payload):
    document = validate_playbook_document(payload)
    policy["entries"][0].update(playbook_id=document.playbook_id,
        version=document.version, fingerprint=document.fingerprint)
    return document


@pytest.mark.parametrize("playbook_id", ["gpt_insights_tech_assist", "unsupported_triage_human_review"])
@pytest.mark.parametrize("consumer,worker,accepted", [
    ("jason-runtime", True, True), ("jason-runtime", False, False),
    ("jason-mcp-pilot", False, True),
])
def test_real_installed_binding_and_actual_worker_flag_control_enablement(
        tmp_path, playbook_id, consumer, worker, accepted):
    payload, policy = selected_binding(playbook_id)
    result = run_selection_probe(tmp_path, payload, policy, consumer=consumer, worker=worker)
    if not accepted:
        assert result.returncode != 0 and result.stdout == b""
        return
    assert result.returncode == 0, result.stderr.decode()
    proof = json.loads(result.stdout)
    selected = policy["entries"][0]
    assert proof["bindings_sha256"] == semantic_bindings(policy)[1]
    assert proof["ticket_holds"] == {selected["target_id"]: int(selected["client_id"])}
    # A successful publication proof is not registry activation or acceptance.
    store = SQLitePlaybookRegistry(tmp_path / "probe-registry.sqlite", read_only=True)
    try:
        assert store.get(selected["playbook_id"], selected["version"]).state == "draft"
    finally:
        store.close()


@pytest.mark.parametrize("defect", [
    "extra_context", "invalid_creator", "missing_hold", "different_reads",
    "missing_document_read", "missing_document_write", "extra_document_write",
])
def test_binding_context_and_exact_declared_read_write_sets_cannot_be_substituted(tmp_path, defect):
    payload, policy = selected_binding("gpt_insights_tech_assist")
    entry = policy["entries"][0]
    if defect == "extra_context":
        entry["selector_context"]["unreviewed_mode"] = "enabled"
    elif defect == "invalid_creator":
        entry["selector_context"]["creator_resource_id"] = "0"
    elif defect == "missing_hold":
        del entry["selector_context"]["legacy_ticket_hold"]
    elif defect == "different_reads":
        entry["allowed_read_capabilities"].remove("endpoint.device.read")
    elif defect == "missing_document_read":
        for step in payload["steps"]:
            if step.get("capability") == "endpoint.device.read":
                step["capability"] = "service.ticket.search"
    elif defect == "missing_document_write":
        for step in payload["steps"]:
            if step.get("capability") == "service.ticket.note.create":
                step["capability"] = "service.ticket.note.update"
    elif defect == "extra_document_write":
        for step in payload["steps"]:
            if step.get("capability") == "service.ticket.note.update":
                step["capability"] = "service.ticket.update"
    bind_document(policy, payload)
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode != 0 and result.stdout == b""


@pytest.mark.parametrize("enabled", [False, True])
def test_valid_unknown_ticket_binding_stays_held_and_cannot_be_enabled(tmp_path, enabled):
    payload, policy = selected_binding("gpt_insights_tech_assist", enabled=enabled)
    payload["playbook"]["id"] = "unconnected_registered_ticket"
    bind_document(policy, payload)
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    if enabled:
        assert result.returncode != 0 and result.stdout == b""
    else:
        assert result.returncode == 0, result.stderr.decode()
        proof = json.loads(result.stdout)
        assert proof["ticket_holds"] == {"99": 10}
        assert proof["bindings"][0]["enabled"] is False


def test_enabled_shared_binding_still_requires_prior_publication_and_exact_owner_diff(tmp_path):
    payload, policy = selected_binding("gpt_insights_tech_assist")
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode == 0, result.stderr.decode()
    proof = json.loads(result.stdout)
    initial = selection_args()
    initial["selection_policy"] = policy
    initial["evidence"]["selection_after"] = proof
    with pytest.raises(PermissionError, match="INITIAL_SELECTION_DISABLED"):
        j.build_selection_plan(**initial)

    args = selection_args(initial=False)
    before = deepcopy(policy)
    before["entries"][0]["enabled"] = False
    args["selection_policy"] = policy
    args["observed"][j.SELECTION_POLICY] = j.policy_bytes(before)
    args["evidence"]["selection_before"] = j.selection_validation(before, proof["versions"])
    args["evidence"]["selection_after"] = proof
    digest = json.loads(args["observed"][p.CONFIG])["policy_digest"]
    args["evidence"]["consumer_baselines"] = {
        name: inactive_readback(before, digest) for name in j.CONSUMERS}
    plan = j.build_selection_plan(**args)
    reviewed = j.profile(plan)
    entry = policy["entries"][0]
    assert plan.grants == () and len(plan.files) == 1
    for text in (entry["playbook_id"], entry["version"], entry["fingerprint"],
            "client=10", "target=99", "enabled=false -> true", '"legacy_ticket_hold":"true"'):
        assert text in reviewed.impact
