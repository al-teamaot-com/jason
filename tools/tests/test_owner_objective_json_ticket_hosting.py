"""Runtime/MCP publication cannot claim holds in a separate external worker."""
import json
import subprocess

import pytest

from test_owner_objective_json_policy import (
    REPO, case, integrated_host, run_selection_probe, selection_fixture,
)
from test_owner_objective_json_binding_probe import selected_binding
from autonomous_remediation.playbook_document import validate_playbook_document
from tools import owner_objective_json_policy as j
from tools import owner_objective_current_install_plan as p


@pytest.mark.parametrize("playbook_id", [
    "jason_activity_log", "gpt_insights_tech_assist", "unsupported_triage_human_review",
])
@pytest.mark.parametrize("enabled", [False, True])
def test_external_worker_true_never_proves_ticket_enablement_or_disabled_hold(
        tmp_path, monkeypatch, playbook_id, enabled):
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    if playbook_id == "jason_activity_log":
        payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/jason_activity_log.v1.json").read_bytes())
        policy, _ = selection_fixture()
        policy["entries"][0]["enabled"] = enabled
    else:
        payload, policy = selected_binding(playbook_id, enabled=enabled)
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode != 0 and result.stdout == b""
    assert b"JSON_POLICY_TICKET_CONSUMER_OUTSIDE_RELOAD_SCOPE" in result.stderr


@pytest.mark.parametrize("hosting", ["", "auto"])
def test_ambiguous_hosting_cannot_claim_a_ticket_hold(tmp_path, monkeypatch, hosting):
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", hosting)
    payload, policy = selected_binding("gpt_insights_tech_assist", enabled=False)
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode != 0 and result.stdout == b""


def test_external_hosting_can_represent_disabled_non_ticket_selection_without_holds(tmp_path, monkeypatch):
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    payload = json.loads((REPO / "docs/playbooks/json/migration/candidates/backupiq_endpoint_backup.v1.json").read_bytes())
    doc = validate_playbook_document(payload)
    reads = {step["capability"] for step in doc.payload["steps"]
             if step.get("type") in {"diagnostic", "verification"} and step.get("capability")}
    policy = {"schema_version": "1.0", "organization_id": "aot", "entries": [{
        "playbook_id": doc.playbook_id, "version": doc.version, "fingerprint": doc.fingerprint,
        "client_id": "10", "target_id": "device-1", "allowed_read_capabilities": sorted(reads),
        "enabled": False, "selector_context": {"target_type": "endpoint"}}]}
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode == 0, result.stderr.decode()
    assert json.loads(result.stdout)["ticket_holds"] == {}


def test_empty_policy_probe_makes_no_ticket_consumer_claim(tmp_path, monkeypatch):
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    payload, policy = selected_binding("gpt_insights_tech_assist", enabled=False)
    policy["entries"] = []
    result = run_selection_probe(tmp_path, payload, policy, worker=True)
    assert result.returncode == 0, result.stderr.decode()
    proof = json.loads(result.stdout)
    assert proof["ticket_holds"] == {} and proof["bindings"] == []


def test_external_hosting_detected_after_review_denies_original_handoff_before_any_effect(
        integrated_host, monkeypatch):
    x = integrated_host
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    monkeypatch.setenv("JASON_AUTONOMY_WORKER_ENABLED", "true")
    with pytest.raises(subprocess.CalledProcessError) as exc:
        x.dispatch()
    assert b"JSON_POLICY_TICKET_CONSUMER_OUTSIDE_RELOAD_SCOPE" in exc.value.stderr
    assert x.log == [] and list(p.LEDGER.iterdir()) == []
    assert p.ANCHOR_HANDOFF.exists() and x.decision.retained(x.plan)[1] is None


@pytest.mark.parametrize("integrated_host", ["admin"], indirect=True)
def test_removing_prior_ticket_holds_cannot_skip_external_consumer_review(integrated_host, monkeypatch):
    x = integrated_host
    monkeypatch.setenv("JASON_TICKET_WORKER_HOSTING", "external")
    monkeypatch.setenv("JASON_AUTONOMY_WORKER_ENABLED", "true")
    # This fixture has an already-published disabled held selection. The new
    # empty policy would have no holds; exact prior proof must still deny it.
    proposed = {"schema_version": "1.0", "organization_id": "aot", "entries": []}
    host = j.SelectionPublicationHost(x.plan.source_sha, x.plan.reviewed_sha)
    with pytest.raises(subprocess.CalledProcessError) as exc:
        host.inspect(proposed)
    assert b"JSON_POLICY_TICKET_CONSUMER_OUTSIDE_RELOAD_SCOPE" in exc.value.stderr
    assert x.log == [] and list(p.LEDGER.iterdir()) == []
