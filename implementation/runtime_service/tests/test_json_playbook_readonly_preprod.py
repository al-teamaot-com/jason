"""Isolated preproduction composition: real existing observe port, fake provider.

No production registry, Ticket Core service, root policy, release or provider
write is touched by this test.
"""
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from jason_runtime.json_playbook_readonly_preprod import (
    build_json_readonly_preprod_pilot, PILOT_ID, PILOT_VERSION,
)
from tests.test_json_governed_shadow_integration import (
    FakeGovernedObserve, NOW,
)

ROOT = Path(__file__).resolve().parents[3]
FACT_POLICY_PATH = ROOT / "docs/playbooks/json/migration/fact_source_policies/drmm_recent_alert_readonly_shadow_pilot.v1.json"


def reviewed_fact_sources():
    raw = json.loads(FACT_POLICY_PATH.read_text())
    assert raw["playbook_id"] == PILOT_ID
    assert raw["version"] == PILOT_VERSION
    from jason_runtime.json_playbook_readonly_preprod import PILOT_FINGERPRINT, PILOT_READS
    assert raw["expected_fingerprint"] == PILOT_FINGERPRINT
    assert raw["direct_provider_access"] is False
    assert raw["authorization_grant"] is False
    assert set(raw["fact_sources"].values()) <= PILOT_READS
    return raw["fact_sources"]
CANDIDATE = ROOT / "docs/playbooks/json/migration/candidates/drmm_recent_alert_readonly_shadow_pilot.v1.json"


class ExactFactory:
    def __init__(self):
        self.calls = []

    def build_observe(self, **kwargs):
        self.calls.append(dict(kwargs))
        return SimpleNamespace(**kwargs, execution_id="fixture-execution", correlation_id="fixture-correlation")


class FakeCentralOrchestrator:
    def __init__(self, case):
        self.provider = FakeGovernedObserve(case=case)
        self.calls = []

    def execute(self, request):
        self.calls.append(request)
        assert request.client_id == "company-1"
        assert request.policy_id == "json-migration-readonly-preprod-v1"
        output = self.provider.execute(request.capability_name, request.arguments)
        return SimpleNamespace(
            status=SimpleNamespace(value=output["status"]),
            stage=SimpleNamespace(value="completed"),
            capability_name=request.capability_name,
            provider_id="synthetic-only",
            reason_codes=(), error_code=None,
            correlation_id=request.correlation_id, execution_id=request.execution_id,
            output=output["evidence"],
        )


def prep(tmp_path):
    document = json.loads(CANDIDATE.read_text())
    store = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3")
    result = store.stage(document, actor="isolated-test-only")
    assert result.state == "draft"
    store.close()


def compose(tmp_path, *, case):
    factory = ExactFactory()
    orchestrator = FakeCentralOrchestrator(case)
    runner = build_json_readonly_preprod_pilot(
        enabled=True, isolated_root=tmp_path, client_id="company-1",
        request_factory=factory, orchestrator=orchestrator,
        clock=lambda: NOW, fact_sources=reviewed_fact_sources(),
    )
    return runner, factory, orchestrator


def execute(runner):
    return runner.run(
        run_id="isolated-preprod-proof", client_id="company-1",
        target_id="alert-1",
        trusted_seed={"client_id": "company-1", "target_id": "alert-1"},
    )


@pytest.mark.parametrize("case,expected,reads", [
    ("unsupported", "unsupported_class", 1),
    ("old", "outside_window", 1),
    ("offline", "waiting_offline", 2),
    ("active", "active_detections", 4),
    ("healthy", "healthy_observed", 4),
])
def test_exact_staged_draft_real_governed_observe_composition(
    tmp_path, case, expected, reads,
):
    prep(tmp_path)
    runner, factory, orchestrator = compose(tmp_path, case=case)
    try:
        result = execute(runner)
        assert runner.fact_sources == reviewed_fact_sources()
        assert result.status == "completed_readonly"
        assert result.step_id == expected
        assert len(factory.calls) == reads
        assert len(orchestrator.calls) == reads
        assert not orchestrator.provider.mutations
        assert all(call["client_id"] == "company-1" for call in factory.calls)
        assert all(call["policy_id"] == "json-migration-readonly-preprod-v1"
                   for call in factory.calls)
        before = len(orchestrator.calls)
        assert execute(runner) == result
        assert len(orchestrator.calls) == before
    finally:
        runner.state.close()
    store = SQLitePlaybookRegistry(
        tmp_path / "isolated-json-playbooks.sqlite3", read_only=True)
    try:
        assert store.get(PILOT_ID, PILOT_VERSION).state == "draft"
        assert store.active(PILOT_ID) is None
        assert store.generation() == 1
    finally:
        store.close()


def test_disabled_preprod_composition_never_touches_disk_or_port(tmp_path):
    absent = tmp_path / "does-not-exist"
    assert build_json_readonly_preprod_pilot(
        enabled=False, isolated_root=absent, client_id="company-1",
        request_factory=None, orchestrator=None, clock=lambda: NOW,
    ) is None
    assert not absent.exists()


def test_isolated_registry_missing_rejected_without_any_execution(tmp_path):
    factory = ExactFactory()
    orchestrator = FakeCentralOrchestrator("healthy")
    with pytest.raises(JsonShadowBoundaryError, match="REGISTRY_MISSING"):
        build_json_readonly_preprod_pilot(
            enabled=True, isolated_root=tmp_path, client_id="company-1",
            request_factory=factory, orchestrator=orchestrator, clock=lambda: NOW,
        )
    assert not factory.calls
    assert not orchestrator.calls


def test_wrong_immutable_pilot_version_or_schema_content_rejected(tmp_path):
    payload = json.loads(CANDIDATE.read_text())
    payload["expected_state"]["only_authoritative_health_classification"] = False
    registry = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3")
    registry.stage(payload, actor="isolated-test")
    registry.close()
    factory = ExactFactory()
    orchestrator = FakeCentralOrchestrator("healthy")
    with pytest.raises(JsonShadowBoundaryError, match="FINGERPRINT_CHANGED"):
        build_json_readonly_preprod_pilot(
            enabled=True, isolated_root=tmp_path, client_id="company-1",
            request_factory=factory, orchestrator=orchestrator, clock=lambda: NOW,
        )
    assert not factory.calls
    assert not orchestrator.calls


def test_active_pilot_rejected_even_in_isolated_registry(tmp_path):
    prep(tmp_path)
    store = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3")
    entry = store.get(PILOT_ID, PILOT_VERSION)
    store.activate(PILOT_ID, PILOT_VERSION, actor="synthetic-owner",
                   expected_fingerprint=entry.document.fingerprint)
    store.close()
    with pytest.raises(JsonShadowBoundaryError, match="MUST_REMAIN_DRAFT"):
        build_json_readonly_preprod_pilot(
            enabled=True, isolated_root=tmp_path, client_id="company-1",
            request_factory=ExactFactory(),
            orchestrator=FakeCentralOrchestrator("healthy"), clock=lambda: NOW,
        )


def test_same_run_cross_company_or_modified_source_blocked(tmp_path):
    prep(tmp_path)
    runner, factory, orchestrator = compose(tmp_path, case="healthy")
    try:
        execute(runner)
        with pytest.raises(JsonShadowBoundaryError, match="CLIENT_SCOPE_UNVERIFIED"):
            runner.run(run_id="isolated-preprod-proof", client_id="other-company",
                       target_id="alert-1",
                       trusted_seed={"client_id": "other-company",
                                     "target_id": "alert-1"})
    finally:
        runner.state.close()
    assert not orchestrator.provider.mutations


def mixed_compose(tmp_path, *, reads=None, planning=True, approved=False,
                  changed_request=None):
    from datetime import timedelta
    from autonomous_remediation.playbook_autonomy_approval import (
        PlaybookAutonomyApproval, SQLitePlaybookAutonomyApprovalStore,
    )
    from autonomous_remediation.json_shadow_facts import reduce_daily_drmm_alert
    from jason_runtime.json_playbook_readonly_preprod import build_json_readonly_preprod_candidate
    from tests.test_json_governed_shadow_integration import READS
    raw=json.loads((ROOT / "docs/playbooks/json/migration/candidates/drmm_recent_alert_reconciliation.v1.json").read_text())
    registry=SQLitePlaybookRegistry(tmp_path/"isolated-json-playbooks.sqlite3")
    try:
        staged=registry.stage(raw,actor="synthetic-only")
    finally:
        registry.close()
    factory=ExactFactory()
    if changed_request is not None:
        original=factory.build_observe
        def changed(**kwargs):
            request=original(**kwargs)
            setattr(request,changed_request,None)
            return request
        factory.build_observe=changed
    orchestrator=FakeCentralOrchestrator("healthy")
    promotion=None
    if approved:
        promotion=SQLitePlaybookAutonomyApprovalStore(tmp_path/"synthetic-promotions.sqlite3")
        promotion.put(PlaybookAutonomyApproval(
            approval_id="synthetic-only-never-production",
            playbook_id=staged.document.playbook_id,
            playbook_version=staged.document.version,
            policy_id=f"playbook-autonomy:{staged.document.playbook_id}",
            allowed_capabilities=tuple(sorted(
                s["capability"] for s in raw["steps"] if s["type"]=="remediation")),
            approved_by="synthetic-test", approved_at=NOW-timedelta(hours=1),
            expires_at=NOW+timedelta(hours=1),
        ))
    try:
        runner=build_json_readonly_preprod_candidate(
            enabled=True,isolated_root=tmp_path,client_id="company-1",
            request_factory=factory,orchestrator=orchestrator,clock=lambda:NOW,
            playbook_id=staged.document.playbook_id,
            version=staged.document.version,expected_fingerprint=staged.document.fingerprint,
            allowed_read_capabilities=READS if reads is None else reads,
            normalize=lambda cap,res,facts: reduce_daily_drmm_alert(cap,res,facts,at=NOW),
            allow_mutation_planning=planning,promotion_store=promotion,
            promotion_fact_name="exact_reconciliation_owner_promotion_verified" if promotion else None,
        )
    except Exception:
        if promotion: promotion.close()
        raise
    return runner,factory,orchestrator,promotion


def test_mixed_candidate_with_exact_promotion_stops_at_mutation(tmp_path):
    runner,factory,orchestrator,promotion=mixed_compose(tmp_path,approved=True)
    try:
        result=execute(runner)
        assert result.status=="blocked_mutation"
        assert result.step_id=="resolve_alert"
        assert result.history[-1]["result"]=="NO_MUTATION_IN_SHADOW"
        assert len(factory.calls)==len(orchestrator.calls)==4
        assert orchestrator.provider.mutations==[]
        assert execute(runner)==result
        assert len(orchestrator.calls)==4
    finally:
        runner.state.close()
        promotion.close()


def test_mixed_document_still_denied_in_original_readonly_mode(tmp_path):
    with pytest.raises(JsonShadowBoundaryError,match="PREPROD_PILOT_READ_SCOPE_CHANGED"):
        mixed_compose(tmp_path,planning=False)


@pytest.mark.parametrize("change",["extra_write","missing_read"])
def test_mixed_planner_rejects_changed_independent_read_scope(tmp_path,change):
    from tests.test_json_governed_shadow_integration import READS
    reads=(READS|{"endpoint.alert.resolve"} if change=="extra_write"
           else READS-{"endpoint.device.read"})
    with pytest.raises(JsonShadowBoundaryError,match="PREPROD_PILOT_READ_SCOPE_CHANGED"):
        mixed_compose(tmp_path,reads=frozenset(reads))


@pytest.mark.parametrize("field",["client_id","capability_name","arguments"])
def test_bound_read_request_cannot_lose_scope_before_provider(tmp_path,field):
    runner,factory,orchestrator,promotion=mixed_compose(tmp_path,changed_request=field)
    try:
        result=execute(runner)
        assert result.status=="failed_closed"
        assert len(factory.calls)==1 and orchestrator.calls==[]
    finally:
        runner.state.close()


def test_registered_runtime_uses_active_versions_and_exact_scope_without_rebuild(tmp_path):
    from dataclasses import replace
    from jason_runtime.json_registered_shadow import (
        RegisteredJsonShadowRuntime, ReviewedShadowSelection,
    )
    from autonomous_remediation.json_shadow_facts import reduce_daily_drmm_alert
    from jason_runtime.json_playbook_readonly_preprod import PILOT_READS
    raw = json.loads(CANDIDATE.read_text())
    db = tmp_path / "registry.sqlite3"
    registry = SQLitePlaybookRegistry(db)
    first = registry.stage(raw, actor="synthetic-only")
    factory = ExactFactory()
    provider = FakeCentralOrchestrator("healthy")
    runtime = RegisteredJsonShadowRuntime(
        registry_path=db, state_path=tmp_path/"runs.sqlite3",
        request_factory=factory, orchestrator=provider, clock=lambda: NOW)
    selection = ReviewedShadowSelection(
        PILOT_ID, first.document.version, first.document.fingerprint,
        "company-1", "alert-1", PILOT_READS)
    def run(sel=selection, run_id="first", enabled=True, verify=lambda *_: True):
        return runtime.run(enabled=enabled, selection=sel, run_id=run_id,
            normalize=lambda cap,res,facts:reduce_daily_drmm_alert(cap,res,facts,at=NOW),
            verify_selector=verify)
    try:
        assert run(enabled=False) is None
        assert run() is None
        assert factory.calls == provider.calls == []
        registry.activate(PILOT_ID, selection.version, actor="synthetic-owner",
                          expected_fingerprint=selection.fingerprint)
        initial=run()
        assert initial.status=="completed_readonly" and initial.step_id=="healthy_observed"
        before=len(provider.calls)
        assert run()==initial and len(provider.calls)==before
        raw["playbook"]["version"]="0.1.1-registered-test"
        raw["playbook"]["name"]+=" (test successor)"
        second=registry.stage(raw,actor="synthetic-only")
        registry.activate(PILOT_ID,second.document.version,actor="synthetic-owner",
                          expected_fingerprint=second.document.fingerprint)
        with pytest.raises(JsonShadowBoundaryError,match="REVIEW_CHANGED"):
            run()
        reviewed=replace(selection,version=second.document.version,
                         fingerprint=second.document.fingerprint)
        with pytest.raises(JsonShadowBoundaryError,match="RUN_RESUME_IDENTITY_OR_VERSION_CHANGED"):
            run(reviewed)
        assert len(provider.calls)==before
        updated=run(reviewed,"second")
        assert updated.fingerprint==second.document.fingerprint
        assert updated.status=="completed_readonly"
        count=len(provider.calls)
        denied=run(reviewed,"selector-denied",verify=lambda *_:False)
        assert denied.status=="failed_closed" and len(provider.calls)==count
        registry.retire(PILOT_ID,actor="synthetic-owner")
        assert run(reviewed,"second") is None
        assert len(provider.calls)==count
        registry.activate(PILOT_ID,reviewed.version,actor="synthetic-owner",
                          expected_fingerprint=reviewed.fingerprint)
        with pytest.raises(JsonShadowBoundaryError,match="RUN_RESUME_ENTRY_IDENTITY_CHANGED"):
            run(reviewed,"second")
        assert len(provider.calls)==count
        assert provider.provider.mutations==[]
    finally:
        registry.close()


def test_registered_runtime_rejects_active_version_outside_read_envelope(tmp_path):
    from jason_runtime.json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowSelection
    from jason_runtime.json_playbook_readonly_preprod import PILOT_READS
    raw=json.loads(CANDIDATE.read_text())
    db=tmp_path/"registry.sqlite3"
    registry=SQLitePlaybookRegistry(db)
    doc=registry.stage(raw,actor="synthetic-only").document
    registry.activate(doc.playbook_id,doc.version,actor="synthetic-owner")
    factory=ExactFactory()
    provider=FakeCentralOrchestrator("healthy")
    runtime=RegisteredJsonShadowRuntime(registry_path=db,state_path=tmp_path/"runs.sqlite3",
        request_factory=factory,orchestrator=provider,clock=lambda:NOW)
    try:
        selection=ReviewedShadowSelection(doc.playbook_id,doc.version,doc.fingerprint,
            "company-1","alert-1",PILOT_READS-{"endpoint.device.read"})
        with pytest.raises(JsonShadowBoundaryError,match="READ_SCOPE_CHANGED"):
            runtime.run(enabled=True,selection=selection,run_id="scope-change",
                        normalize=lambda *_:{},verify_selector=lambda *_:True)
        assert factory.calls==provider.calls==[]
    finally:registry.close()


def test_registered_runtime_discards_read_if_active_version_retires_during_call(tmp_path):
    from jason_runtime.json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowSelection
    from jason_runtime.json_playbook_readonly_preprod import PILOT_READS
    raw=json.loads(CANDIDATE.read_text())
    db=tmp_path/"registry.sqlite3"
    registry=SQLitePlaybookRegistry(db)
    doc=registry.stage(raw,actor="synthetic-only").document
    registry.activate(doc.playbook_id,doc.version,actor="synthetic-owner")
    factory=ExactFactory()
    provider=FakeCentralOrchestrator("healthy")
    original=provider.execute
    def retiring(request):
        result=original(request)
        registry.retire(doc.playbook_id,actor="synthetic-owner")
        return result
    provider.execute=retiring
    runtime=RegisteredJsonShadowRuntime(registry_path=db,state_path=tmp_path/"runs.sqlite3",
        request_factory=factory,orchestrator=provider,clock=lambda:NOW)
    try:
        selection=ReviewedShadowSelection(doc.playbook_id,doc.version,doc.fingerprint,
            "company-1","alert-1",PILOT_READS)
        with pytest.raises(JsonShadowBoundaryError,match="RETIRED"):
            runtime.run(enabled=True,selection=selection,run_id="retired-in-flight",
                        normalize=lambda *_:pytest.fail("retired result normalized"),
                        verify_selector=lambda *_:True)
        assert len(provider.calls)==1 and provider.provider.mutations==[]
    finally:registry.close()
