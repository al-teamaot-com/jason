"""All nineteen exact source candidates: isolated draft-only registry acceptance.

Exercises the *existing* PMv4 immutable JSON registry, interpreter, and
source/legacy write authority contract with no production component or
provider access. It is NOT a claim of full legacy behavior parity.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pytest

from implementation.autonomous_remediation.playbook_document import (
    validate_playbook_document,
)
from implementation.autonomous_remediation.playbook_runtime import JsonPlaybookInterpreter
from implementation.autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from tools.legacy_json_acceptance_ledger import ROOT, build


CASES = tuple(build()["entries"])


@pytest.mark.parametrize("record", CASES, ids=lambda x:x["id"])
def test_source_schema_graph_semantics_capability_and_no_shadow_authority(record):
    document = json.loads((ROOT / record["json_source_path"]).read_text())
    parsed = validate_playbook_document(document)
    assert parsed.playbook_id == record["id"]
    assert parsed.fingerprint == record["json_fingerprint"]
    assert document["scope"]["direct_provider_access"] is False
    assert parsed.autonomy_activation == "shadow"
    assert document["migration"]["production_activation_authorized"] is False
    assert document["migration"].get("accepted_for_execution", False) is False
    steps = {step["id"]: step for step in document["steps"]}
    interpreter = JsonPlaybookInterpreter(parsed)
    for step in document["steps"]:
        if step["type"] == "remediation":
            assert step["approval_required"] is True
            assert step["capability"] in record["source_legacy_allowed_write_capabilities"]
            assert step["verification_step"] in steps
            assert 1 <= step["retry"]["max_attempts"] <= 10
        if step["type"] == "decision":
            try:
                default = interpreter.instruction(step_id=step["id"], facts={})
            except KeyError as exc:
                assert "PLAYBOOK_REQUIRED_FACT_MISSING" in str(exc)
            else:
                assert default.step_id in steps
                assert default.step_type != "remediation"
    assert not record["full_legacy_parity_pass"]
    assert not record["isolated_live_provider_shadow_pass"]


def test_all_19_versions_stage_exactly_once_in_private_draft_registry_and_survive_restart(tmp_path):
    path = tmp_path / "isolated-draft-only-registry.sqlite3"
    store = SQLitePlaybookRegistry(path)
    seen = {}
    try:
        for record in CASES:
            document = json.loads((ROOT / record["json_source_path"]).read_text())
            entry = store.stage(document, actor="isolated-source-acceptance-only")
            assert entry.state == "draft"
            assert entry.document.fingerprint == record["json_fingerprint"]
            seen[record["id"]] = entry.document
        assert store.generation() == 19
        assert len(store.lifecycle_events()) == 19
        assert all(row["event_type"] == "staged" for row in store.lifecycle_events())
        assert store.active_snapshot()[1] == ()
        for record in CASES:
            document = json.loads((ROOT / record["json_source_path"]).read_text())
            store.stage(document, actor="isolated-source-acceptance-only")
        assert store.generation() == 19
    finally:
        store.close()
    reopened = SQLitePlaybookRegistry(path, read_only=True)
    try:
        assert reopened.generation() == 19
        assert reopened.active_snapshot()[1] == ()
        assert len(reopened.list_all()) == 19
        for record in CASES:
            entry = reopened.get(record["id"], record["json_version"])
            assert entry.state == "draft"
            assert entry.document.fingerprint == record["json_fingerprint"]
    finally:
        reopened.close()


@pytest.mark.parametrize("record", CASES, ids=lambda x:x["id"])
def test_mutating_source_cannot_dispatch_from_unbound_default_interpreter(record):
    raw = json.loads((ROOT / record["json_source_path"]).read_text())
    j = JsonPlaybookInterpreter(validate_playbook_document(raw))
    actions = [s for s in raw["steps"] if s["type"] == "remediation"]
    assert all(s["approval_classification"] in {
        "modifying", "disruptive", "non_destructive", "read_only"
    } for s in actions)
    for step in actions:
        with pytest.raises(KeyError, match="PLAYBOOK_REQUIRED_FACT_MISSING"):
            j.instruction(step_id=step["id"], facts={})


def test_source_acceptance_reconciliation_is_complete_but_zero_fully_accepted():
    report = build()
    assert report["verified_inventory"] == report["canonical_json_source_artifacts"] == 19
    assert report["detailed_candidates"] == 19
    assert report["structural_unaccepted_drafts"] == 0
    assert report["fully_accepted_migrations"] == 0
    assert all(entry["unresolved_gaps"] for entry in report["entries"])
    assert all(entry["no_legacy_registry_mutation_authority_expansion"]
               for entry in report["entries"])
    assert all(not entry["production_json_activated"]
               and not entry["legacy_retired"]
               for entry in report["entries"])


@pytest.mark.parametrize("record", CASES, ids=lambda x:x["id"])
def test_every_canonical_candidate_enters_existing_governed_read_composition(
        tmp_path, record):
    """Actual immutable documents, exact entry read, denied synthetic provider.

    This proves the common planning constructor/entry selector path, not a
    positive provider observation, full behavioral parity, or execution grant.
    """
    from types import SimpleNamespace
    from datetime import datetime, timezone
    from jason_runtime.json_playbook_readonly_preprod import (
        build_json_readonly_preprod_candidate,
    )
    raw = json.loads((ROOT / record["json_source_path"]).read_text())
    catalog = json.loads((ROOT / "docs/playbooks/json/migration/live-capability-snapshot-20261119.json").read_text())
    by_name = {c["name"]: c for c in catalog["items"]}
    reads = frozenset(c for c in raw["autonomy"]["allowed_capabilities"]
                      if by_name[c]["write_capability"] is False)
    assert all(by_name[c]["lifecycle"] == "active" for c in reads)
    assert not reads.intersection(record["source_declared_write_capabilities"])
    db = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3")
    try:
        db.stage(raw, actor="synthetic-isolated-entry-test")
    finally:
        db.close()
    entry = next(s for s in raw["steps"]
                 if s["id"] == raw["state_model"]["entry_step"])
    selectors = {
        "service.ticket.read": ("101", {"ticket_id": "101"}),
        "service.ticket.search": ("101", {"resource_id": 101, "page_size": 2}),
        "endpoint.device.read": ("device-1", {"resource_id": "device-1"}),
        "management.alert.search": ("alert-1", {"status": "open"}),
    }
    target, expected = selectors[entry["capability"]]
    class Factory:
        def __init__(self):
            self.calls = []
        def build_observe(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(**kwargs, execution_id="fixture-execution", correlation_id="fixture-correlation")
    class ProviderDenied:
        def __init__(self):
            self.calls = []
        def execute(self, request):
            self.calls.append(request)
            assert request.client_id == "isolated-company"
            assert request.capability_name == entry["capability"]
            assert request.arguments == expected
            return SimpleNamespace(
                status=SimpleNamespace(value="denied"),
                stage=SimpleNamespace(value="completed"),
                capability_name=request.capability_name,
                provider_id="synthetic-never-production",
                reason_codes=("synthetic_denial",), error_code="TEST_DENIAL",
                correlation_id=request.correlation_id, execution_id=request.execution_id, output={},
            )
    normalizer_calls = []
    def no_normalize(*args):
        normalizer_calls.append(True)
        raise AssertionError("denied provider response must never become a fact")
    factory = Factory()
    provider = ProviderDenied()
    runner = build_json_readonly_preprod_candidate(
        enabled=True, isolated_root=tmp_path, client_id="isolated-company",
        request_factory=factory, orchestrator=provider,
        clock=lambda: datetime.now(timezone.utc),
        playbook_id=record["id"], version=record["json_version"],
        expected_fingerprint=record["json_fingerprint"],
        allowed_read_capabilities=reads, normalize=no_normalize,
        allow_mutation_planning=True,
    )
    try:
        result = runner.run(
            run_id="isolated-entry", client_id="isolated-company", target_id=target,
            trusted_seed={"client_id": "isolated-company", "target_id": target},
        )
        assert result.status == "failed_closed"
        assert len(factory.calls) == len(provider.calls) == 1
        observed = provider.calls[0]
        assert observed.client_id == "isolated-company"
        assert observed.capability_name == entry["capability"]
        assert observed.arguments == expected
        assert normalizer_calls == []
        assert result.history[-1]["step_id"] == entry["id"]
        again = runner.run(
            run_id="isolated-entry", client_id="isolated-company", target_id=target,
            trusted_seed={"client_id": "isolated-company", "target_id": target},
        )
        assert again == result
        assert len(provider.calls) == 1
    finally:
        runner.state.close()
    db = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3", read_only=True)
    try:
        assert db.generation() == 1
        assert db.active_snapshot()[1] == ()
    finally:
        db.close()
