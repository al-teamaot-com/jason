"""Reusable, reviewed read-fact lineage; synthetic, read-only, no action port."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

import pytest

from autonomous_remediation.playbook_document import validate_playbook_document
from autonomous_remediation.json_shadow_integration import (
    GovernedJsonShadowIntegration, JsonShadowBoundaryError, SQLiteJsonShadowState,
)
from autonomous_remediation.json_shadow_facts import reduce_daily_drmm_alert
from tests.test_json_governed_shadow_integration import (
    CANDIDATE, FakeGovernedObserve, NOW, READS,
)

FACT_POLICY = (Path(__file__).resolve().parents[1] /
    "docs/playbooks/json/migration/fact_source_policies/drmm_recent_alert_readonly_shadow_pilot.v1.json")
REVIEWED_FACT_SOURCES = json.loads(FACT_POLICY.read_text())["fact_sources"]


def build(tmp_path, *, policy=REVIEWED_FACT_SOURCES, case="healthy", state_path=None):
    raw = json.loads(CANDIDATE.read_text())
    doc = validate_playbook_document(raw)
    port = FakeGovernedObserve(case=case)
    state = SQLiteJsonShadowState(state_path or tmp_path / "fact-provenance.sqlite3")
    runner = GovernedJsonShadowIntegration(
        document=doc, state=state, read_port=port, read_capabilities=READS,
        normalize=lambda cap, result, facts: reduce_daily_drmm_alert(cap, result, facts, at=NOW),
        clock=lambda: NOW, fact_sources=policy,
    )
    return runner, port, state


def run(runner, *, max_steps=100):
    return runner.run(
        run_id="exact-run", client_id="company-1", target_id="alert-1",
        trusted_seed={"client_id": "company-1", "target_id": "alert-1"},
        max_steps=max_steps,
    )


def test_exact_read_fact_claims_persist_hash_only_and_no_execution(tmp_path):
    runner, port, state = build(tmp_path)
    try:
        result = run(runner)
        assert result.status == "completed_readonly"
        assert result.step_id == "skip_no_mutation"
        assert not port.mutations
        reads = [row for row in result.history if row.get("result") == "governed_read_normalized"]
        assert len(reads) == 4
        assert all(re.fullmatch(r"[0-9a-f]{64}", row["provider_evidence_sha256"])
                   for row in reads)
        assert all(re.fullmatch(r"[0-9a-f]{64}", row["selector_sha256"])
                   for row in reads)
        assert reads[0]["capability"] == "management.alert.search"
        assert "alert_uid" in reads[0]["fact_names"]
        assert all(REVIEWED_FACT_SOURCES[name] == row["capability"]
                   for row in reads for name in row["fact_names"])
        saved = state.get("exact-run")
        assert saved is not None
        assert "alertSourceInfo" not in saved["history_json"]
        assert json.loads(saved["facts_json"])["_read_fact_policy_sha256"]
        assert len(port.calls) == 4
        assert run(runner) == result
        assert len(port.calls) == 4
    finally:
        state.close()


@pytest.mark.parametrize("claim", [
    {"exact_endpoint_online": True},
    {"unauthorized_healthy_override": True},
    {"exact_reconciliation_owner_promotion_verified": True},
    {"client_id": "company-1"},
])
def test_wrong_source_unreviewed_or_approval_claim_fail_closed(tmp_path, claim):
    runner, port, state = build(tmp_path)
    try:
        runner.normalize = lambda *_: claim
        first = run(runner)
        assert first.status == "failed_closed"
        assert len(port.calls) == 1
        assert first.history[-1]["result"] == "JsonShadowBoundaryError"
        assert run(runner) == first
        assert len(port.calls) == 1
        assert not port.mutations
    finally:
        state.close()


@pytest.mark.parametrize("change", [
    {"exact_endpoint_online": "endpoint.alert.resolve"},
    {"exact_endpoint_online": "management.alert.search"},
    {"exact_reconciliation_owner_promotion_verified": "management.alert.search"},
    {"client_id": "management.alert.search"},
    {"_registry_activation_binding": "management.alert.search"},
    {"": "management.alert.search"},
    {"exact_endpoint_online": 1},
])
def test_unreviewed_fact_policy_rejected_before_reads(tmp_path, change):
    policy = {**REVIEWED_FACT_SOURCES, **change}
    # A contract is immutable for the source/capability it declares.
    if change == {"exact_endpoint_online": "management.alert.search"}:
        # A syntactically valid remapping must be rejected on resume, not at
        # constructor time, because the port could legitimately change ownership.
        runner, port, state = build(tmp_path, policy=policy)
        state.close()
        assert not port.calls
        return
    with pytest.raises(JsonShadowBoundaryError):
        build(tmp_path, policy=policy)


def test_reviewed_policy_changes_cannot_inherit_prior_checkpoint(tmp_path):
    runner, port, state = build(tmp_path)
    first = run(runner, max_steps=1)
    assert first.status == "step_budget_exhausted"
    assert len(port.calls) == 1
    state.close()
    changed = dict(REVIEWED_FACT_SOURCES)
    changed["exact_endpoint_online"] = "management.alert.search"
    resumed, newer_port, resumed_state = build(tmp_path, policy=changed)
    try:
        with pytest.raises(JsonShadowBoundaryError, match="RUN_RESUME_ENTRY_IDENTITY_CHANGED"):
            run(resumed)
        assert not newer_port.calls
    finally:
        resumed_state.close()


def test_matching_policy_restarts_from_existing_authoritative_read(tmp_path):
    runner, port, state = build(tmp_path)
    assert run(runner, max_steps=1).status == "step_budget_exhausted"
    assert len(port.calls) == 1
    state.close()
    resumed, new_port, resumed_state = build(tmp_path)
    try:
        result = run(resumed)
        assert result.status == "completed_readonly"
        assert len(new_port.calls) == 3
        assert len([r for r in result.history if r.get("result") == "governed_read_normalized"]) == 4
    finally:
        resumed_state.close()


def test_removing_contract_cannot_resume_previously_reviewed_facts(tmp_path):
    runner, port, state = build(tmp_path)
    assert run(runner, max_steps=1).status == "step_budget_exhausted"
    assert len(port.calls) == 1
    state.close()
    resumed, port2, state2 = build(tmp_path, policy=None)
    try:
        with pytest.raises(JsonShadowBoundaryError, match="RUN_RESUME_ENTRY_IDENTITY_CHANGED"):
            run(resumed)
        assert port2.calls == []
    finally:
        state2.close()


def test_reviewed_source_map_cannot_be_mutated_midrun(tmp_path):
    runner, port, state = build(tmp_path)
    try:
        with pytest.raises(TypeError):
            runner.fact_sources["exact_endpoint_online"] = "management.alert.search"
        assert run(runner).status == "completed_readonly"
        assert len(port.calls) == 4
    finally:
        state.close()
