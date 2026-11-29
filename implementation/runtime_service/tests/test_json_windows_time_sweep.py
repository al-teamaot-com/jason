"""Isolated source-only full Windows Time read-only sweep parity acceptance."""
from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from autonomous_remediation.json_shadow_integration import JsonShadowBoundaryError
from autonomous_remediation.playbook_store import SQLitePlaybookRegistry
from jason_runtime.json_windows_time_sweep import WindowsTimeJsonIsolatedSweep
from jason_runtime.windows_time_source_shadow import (
    SQLiteWindowsTimeSourceShadowState, WindowsTimeSourceShadowMaintenance,
)
from implementation.runtime_service.tests.test_windows_time_source_shadow import (
    Reads, Audit, NOW, ALERT, time_alert,
)

ROOT = Path(__file__).resolve().parents[3]
CANDIDATE = ROOT / "docs/playbooks/json/migration/candidates/windows_time_source.v1.json"


class ExactObserveFactory:
    def __init__(self):
        self.calls = []

    def build_observe(self, **kwargs):
        self.calls.append(dict(kwargs))
        assert kwargs["client_id"] == "riggins-company"
        assert kwargs["policy_id"] == "json-migration-readonly-preprod-v1"
        return SimpleNamespace(**kwargs, execution_id="fixture-execution", correlation_id="fixture-correlation")


class SyntheticOrchestrator:
    def __init__(self, provider):
        self.provider = provider

    def execute(self, request):
        output = self.provider.execute(request.capability_name, request.arguments)
        return SimpleNamespace(
            status=SimpleNamespace(value=output["status"]),
            stage=SimpleNamespace(value="completed"),
            capability_name=request.capability_name,
            provider_id="source-only-synthetic",
            reason_codes=(), error_code=None,
            correlation_id=request.correlation_id, execution_id=request.execution_id,
            output=output["evidence"],
        )


def build_json(tmp_path, provider, *, clock=lambda: NOW, max_alerts=40):
    tmp_path.mkdir(parents=True, exist_ok=True)
    registry = SQLitePlaybookRegistry(tmp_path / "isolated-json-playbooks.sqlite3")
    registry.stage(json.loads(CANDIDATE.read_text()),
                   actor="source-only-isolated-acceptance")
    registry.close()
    persistence = SQLiteWindowsTimeSourceShadowState(
        tmp_path / "legacy-compatible-classification.sqlite3"
    )
    audit = Audit()
    factory = ExactObserveFactory()
    runner = WindowsTimeJsonIsolatedSweep(
        isolated_root=tmp_path, client_id="riggins-company",
        verified_site="Riggins Company",
        request_factory=factory,
        orchestrator=SyntheticOrchestrator(provider),
        state=persistence, clock=clock,
        max_alerts_per_sweep=max_alerts,
        audit=audit,
    )
    return runner, persistence, factory, audit


@pytest.mark.parametrize("case,current,history,online", [
    ("one_current", [time_alert()], (), True),
    ("recurring", [time_alert()], (
        time_alert("old-1", age_days=2),
        time_alert("old-2", age_days=8),
    ), True),
    ("offline", [time_alert()], (), False),
    ("unrelated", [
        dict(time_alert(), diagnostics="Unrelated monitor")
    ], (), True),
    ("empty", [], (), True),
    ("two_alerts", [time_alert(), time_alert("alert-2")], (), True),
])
def test_json_sweep_summary_and_audit_reconcile_actual_legacy_worker(
    tmp_path, case, current, history, online,
):
    original = Reads(current, history, online=online)
    (tmp_path / "legacy").mkdir(exist_ok=True)
    legacy_state = SQLiteWindowsTimeSourceShadowState(
        tmp_path / "legacy" / "existing-time-state.sqlite3"
    )
    legacy_audit = Audit()
    legacy = WindowsTimeSourceShadowMaintenance(
        reads=original, state=legacy_state, now=lambda: NOW,
        audit=legacy_audit,
    )
    expected = legacy.run_once(now=NOW)
    provider = Reads(current, history, online=online)
    json_sweep, state, factory, audit = build_json(tmp_path / "json", provider)
    try:
        actual = json_sweep.run_once(now=NOW)
        assert actual == expected
        assert audit.events == legacy_audit.events
        assert actual["mutations"] == 0
        assert state.last_run_at() == legacy_state.last_run_at() == NOW
        assert len(factory.calls) >= 1
        assert all(request["client_id"] == "riggins-company" for request in factory.calls)
        assert all(capability in {
            "management.alert.search", "endpoint.device.read",
            "endpoint.alert.history.search",
        } for capability, _ in provider.calls)
        before = len(provider.calls)
        assert json_sweep.tick() is False
        assert len(provider.calls) == before
        assert legacy.tick() is False
    finally:
        state.close()
        legacy_state.close()


def test_json_sweep_restart_15_minute_cadence_matches_legacy(tmp_path):
    at = [NOW]
    provider = Reads([time_alert()])
    runner, state, factory, audit = build_json(
        tmp_path / "json", provider, clock=lambda: at[0],
    )
    try:
        assert runner.tick() is True
        assert runner.tick() is False
        count = len(factory.calls)
    finally:
        state.close()
    at[0] += timedelta(minutes=14)
    persisted = SQLiteWindowsTimeSourceShadowState(
        tmp_path / "json" / "legacy-compatible-classification.sqlite3"
    )
    later = WindowsTimeJsonIsolatedSweep(
        isolated_root=tmp_path / "json",
        client_id="riggins-company", verified_site="Riggins Company",
        request_factory=factory, orchestrator=SyntheticOrchestrator(provider),
        state=persisted, clock=lambda: at[0], audit=audit,
    )
    try:
        assert later.tick() is False
        assert len(factory.calls) == count
        at[0] += timedelta(minutes=1)
        assert later.tick() is True
        # Old exact source+fingerprint still present; no duplicate change.
        assert len(audit.events) == 2
        assert audit.events[-1][1]["changed"] is False
        assert persisted.last_run_at() == at[0]
    finally:
        persisted.close()


def test_untrusted_site_does_not_mutate_and_is_inconclusive(tmp_path):
    alert = time_alert()
    alert["alertSourceInfo"]["siteName"] = "Different Customer"
    provider = Reads([alert])
    runner, state, factory, audit = build_json(tmp_path / "json", provider)
    try:
        summary = runner.run_once(now=NOW)
        assert summary["matched"] == 1
        assert summary["inconclusive"] == 1
        assert summary["identified"] == summary["mutations"] == 0
        assert audit.events == []
        assert [c for c, _ in provider.calls] == ["management.alert.search"]
    finally:
        state.close()


def test_duplicate_alert_uid_does_not_double_project(tmp_path):
    provider = Reads([time_alert(), time_alert()])
    runner, state, factory, audit = build_json(tmp_path / "json", provider)
    try:
        summary = runner.run_once(now=NOW)
        assert summary["matched"] == 2
        assert summary["identified"] == 0
        assert summary["inconclusive"] >= 1
        assert summary["mutations"] == 0
        assert audit.events == []
    finally:
        state.close()


def test_limit_rejects_large_alert_batch_instead_of_truncating(tmp_path):
    provider = Reads([time_alert(), time_alert("alert-2")])
    runner, state, factory, audit = build_json(
        tmp_path / "json", provider, max_alerts=1,
    )
    try:
        with pytest.raises(JsonShadowBoundaryError, match="ALERT_BATCH_LIMIT"):
            runner.run_once(now=NOW)
        assert audit.events == []
        assert state.last_run_at() is None
    finally:
        state.close()


def test_changed_source_after_next_due_reclassifies_not_reuses_stale_checkpoint(tmp_path):
    at = [NOW]
    provider = Reads([time_alert()], online=True)
    runner, state, factory, audit = build_json(
        tmp_path / "json", provider, clock=lambda: at[0],
    )
    try:
        first = runner.run_once(now=at[0])
        assert first["identified"] == 1
        assert first["changed"] == 1
        assert audit.events[-1][1]["classification"] == "CURRENT_TIME_SOURCE_MISMATCH"
        provider.online = False
        at[0] += timedelta(minutes=15)
        second = runner.run_once(now=at[0])
        assert second["identified"] == 1
        assert second["changed"] == 1
        assert second["waiting_device_access"] == 1
        assert audit.events[-1][1]["classification"] == "WAITING_DEVICE_ACCESS"
        assert state.last_run_at() == at[0]
        assert second["mutations"] == 0
    finally:
        state.close()


@pytest.mark.parametrize("case,online,history", [
    ("current", True, ()),
    ("recurring", True, (time_alert("old-1",age_days=2),time_alert("old-2",age_days=3))),
    ("waiting", False, ()),
])
def test_existing_cadence_worker_consumes_registry_selected_json_without_second_scheduler(
        tmp_path,case,online,history):
    from dataclasses import replace
    from jason_runtime.json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowSelection
    from jason_runtime.json_windows_time_sweep import RegisteredWindowsTimeClassifier, ReviewedTimeSourceScope
    from jason_runtime.json_windows_time_preprod import READ_CAPABILITIES
    from implementation.runtime_service.tests.test_windows_time_source_shadow import DEVICE
    db=tmp_path/"registry.sqlite3"
    registry=SQLitePlaybookRegistry(db)
    raw=json.loads(CANDIDATE.read_text())
    doc=registry.stage(raw,actor="synthetic-only").document
    registry.activate(doc.playbook_id,doc.version,actor="synthetic-owner",
                      expected_fingerprint=doc.fingerprint)
    selection=ReviewedShadowSelection(doc.playbook_id,doc.version,doc.fingerprint,
        "riggins-company",ALERT,READ_CAPABILITIES)
    reviewed=[ReviewedTimeSourceScope(selection,"Riggins Company",DEVICE,"CR412LT")]
    factory=ExactObserveFactory()
    scoped_provider=Reads([time_alert()],history,online=online)
    discovery=Reads([time_alert()],history,online=online)
    legacy=Reads([time_alert()],history,online=online)
    legacy_state=SQLiteWindowsTimeSourceShadowState(tmp_path/"legacy.sqlite3")
    audit=Audit()
    legacy_audit=Audit()
    state=SQLiteWindowsTimeSourceShadowState(tmp_path/"same-worker-state.sqlite3")
    runtime=RegisteredJsonShadowRuntime(registry_path=db,state_path=tmp_path/"json-runs.sqlite3",
        request_factory=factory,orchestrator=SyntheticOrchestrator(scoped_provider),clock=lambda:NOW)
    classifier=RegisteredWindowsTimeClassifier(runtime=runtime,
        selection_for_alert=lambda uid:reviewed[0] if uid==ALERT else None,audit=audit)
    service=WindowsTimeSourceShadowMaintenance(reads=discovery,state=state,
        now=lambda:NOW,audit=audit,registered_classifier=classifier)
    old=WindowsTimeSourceShadowMaintenance(reads=legacy,state=legacy_state,
        now=lambda:NOW,audit=legacy_audit)
    try:
        assert service.run_once(now=NOW)==old.run_once(now=NOW)
        assert audit.events==legacy_audit.events
        assert discovery.calls==[("management.alert.search",{"status":"open"})]
        assert len(factory.calls)==(3 if online else 2)
        assert all(x["client_id"]=="riggins-company" for x in factory.calls)
        assert service.tick() is False
        # Registry retirement does not let the old selected alert silently
        # revert to the legacy handler, or trigger a second provider read.
        registry.retire(doc.playbook_id,actor="synthetic-owner")
        count=len(scoped_provider.calls)
        summary=service.run_once(now=NOW+timedelta(minutes=15))
        assert summary["matched"]==1 and summary["identified"]==0
        assert summary["inconclusive"]==1 and summary["mutations"]==0
        assert len(scoped_provider.calls)==count
        assert all(c[0]=="management.alert.search" for c in discovery.calls)
    finally:
        registry.close()
        state.close()
        legacy_state.close()


def _registered_policy_row(doc, *, enabled=True):
    from implementation.runtime_service.tests.test_windows_time_source_shadow import DEVICE
    return {
        "playbook_id": doc.playbook_id, "version": doc.version,
        "fingerprint": doc.fingerprint, "client_id": "riggins-company",
        "target_id": ALERT, "enabled": enabled,
        "allowed_read_capabilities": sorted(doc.capabilities),
        "selector_context": {"site_name": "Riggins Company", "device_uid": DEVICE,
                             "hostname": "CR412LT"},
    }


def _publish_reviewed_test_policy(path, rows):
    # Only this disposable test directory simulates Root-published policy.
    # No live policy, credential or identity grant is written.
    candidate = path.with_suffix(".new")
    candidate.write_text(json.dumps({"schema_version": "1.0",
        "organization_id": "aot", "entries": rows}))
    candidate.chmod(0o444)
    candidate.replace(path)


def test_configured_existing_worker_reloads_and_denies_disabled_scope_without_fallback(
        tmp_path, monkeypatch):
    import os
    from jason_runtime import windows_time_source_shadow_composition as composition
    from jason_runtime import json_registered_shadow as registered
    from jason_runtime.windows_time_source_shadow import WindowsTimeSourceShadowMaintenance

    registry_path = tmp_path / "registry.sqlite3"
    registry = SQLitePlaybookRegistry(registry_path)
    doc = registry.stage(json.loads(CANDIDATE.read_text()), actor="synthetic-only").document
    registry.activate(doc.playbook_id, doc.version, actor="synthetic-owner",
                      expected_fingerprint=doc.fingerprint)
    policy_path = tmp_path / "policy.json"
    row = _registered_policy_row(doc)
    _publish_reviewed_test_policy(policy_path, [row])
    original_reader = registered.ReviewedShadowPolicyFile
    monkeypatch.setattr(registered, "ReviewedShadowPolicyFile",
                       lambda path: original_reader(path, trusted_uid=os.geteuid()))
    calls = []
    class Factory:
        def __init__(self, **kwargs):
            pass
        def build_observe(self, **kwargs):
            calls.append(dict(kwargs))
            return SimpleNamespace(**kwargs, execution_id="fixture-execution", correlation_id="fixture-correlation")
    monkeypatch.setattr(composition, "AutonomousRequestFactory", Factory)
    provider = Reads([time_alert()], online=True)
    service = composition.build_windows_time_source_shadow_maintenance(
        enabled=True, identity_authority=object(), capabilities=object(),
        approvals=object(), execution_ledger=object(),
        orchestrator=SyntheticOrchestrator(provider),
        state_db=tmp_path/"existing-state.sqlite3", promotion_db=tmp_path/"promotions.sqlite3",
        registered_policy_path=policy_path, registered_registry_path=registry_path,
        registered_state_db=tmp_path/"registered-runs.sqlite3", audit=Audit())
    try:
        assert isinstance(service, WindowsTimeSourceShadowMaintenance)
        assert service.registered_classifier is not None
        assert service.run_once(now=NOW)["identified"] == 1
        assert [x["client_id"] for x in calls] == [None] + ["riggins-company"]*3
        # A normal policy reload does not create a scheduler or rebuild the
        # existing factory. Disabled selected targets are held, not sent
        # back to the legacy classifier.
        _publish_reviewed_test_policy(policy_path, [dict(row,enabled=False)])
        calls.clear()
        summary = service.run_once(now=NOW+timedelta(minutes=15))
        assert summary["inconclusive"] == 1 and summary["identified"] == 0
        assert [x["client_id"] for x in calls] == [None]
        _publish_reviewed_test_policy(policy_path, [row])
        calls.clear()
        assert service.run_once(now=NOW+timedelta(minutes=30))["identified"] == 1
        assert [x["client_id"] for x in calls] == [None] + ["riggins-company"]*3
        # Missing configured policy is a denial; no silent legacy fallback.
        policy_path.unlink()
        calls.clear()
        assert service.run_once(now=NOW+timedelta(minutes=45))["inconclusive"] == 1
        assert [x["client_id"] for x in calls] == [None]
    finally:
        service.state.close()
        registry.close()


@pytest.mark.parametrize("defect", ["duplicate_target", "duplicate_key", "symlink",
                                    "writable", "parent_writable", "unknown_key",
                                    "invalid_capability", "non_boolean"])
def test_reviewed_policy_fails_closed_for_untrusted_input(tmp_path, defect):
    import os
    from jason_runtime.json_registered_shadow import ReviewedShadowPolicyFile
    from autonomous_remediation.playbook_document import validate_playbook_document
    doc = validate_playbook_document(json.loads(CANDIDATE.read_text()))
    row = _registered_policy_row(doc)
    path = tmp_path/"policy.json"
    _publish_reviewed_test_policy(path,[row])
    if defect == "duplicate_target":
        _publish_reviewed_test_policy(path,[row,row])
    elif defect == "duplicate_key":
        path.chmod(0o600)
        path.write_text(path.read_text().replace('"organization_id": "aot"',
            '"organization_id": "aot", "organization_id": "aot"'))
        path.chmod(0o444)
    elif defect == "symlink":
        path.rename(tmp_path/"real.json")
        path.symlink_to(tmp_path/"real.json")
    elif defect == "writable":
        path.chmod(0o644)
    elif defect == "parent_writable":
        tmp_path.chmod(0o777)
    elif defect == "unknown_key":
        _publish_reviewed_test_policy(path,[dict(row,caller_approval=True)])
    elif defect == "invalid_capability":
        _publish_reviewed_test_policy(path,[dict(row,allowed_read_capabilities=["*"])])
    else:
        _publish_reviewed_test_policy(path,[dict(row,enabled=1)])
    try:
        with pytest.raises(JsonShadowBoundaryError, match="REGISTERED_SHADOW_POLICY_"):
            ReviewedShadowPolicyFile(path,trusted_uid=os.geteuid()).entries()
    finally:
        tmp_path.chmod(0o700)


def test_policy_revoked_during_provider_read_never_projects_or_runs_legacy(tmp_path):
    import os
    from jason_runtime.json_registered_shadow import RegisteredJsonShadowRuntime, ReviewedShadowPolicyFile
    from jason_runtime.json_windows_time_sweep import RegisteredWindowsTimeClassifier, reviewed_time_scope_from_policy
    registry=SQLitePlaybookRegistry(tmp_path/"registry.sqlite3")
    doc=registry.stage(json.loads(CANDIDATE.read_text()),actor="synthetic-only").document
    registry.activate(doc.playbook_id,doc.version,actor="synthetic-owner",
                      expected_fingerprint=doc.fingerprint)
    path=tmp_path/"policy.json"
    row=_registered_policy_row(doc)
    _publish_reviewed_test_policy(path,[row])
    policy=ReviewedShadowPolicyFile(path,trusted_uid=os.geteuid())
    factory=ExactObserveFactory()
    provider=Reads([time_alert()],online=True)
    original=provider.execute
    def revoked(cap,args):
        response=original(cap,args)
        _publish_reviewed_test_policy(path,[dict(row,enabled=False)])
        return response
    provider.execute=revoked
    runtime=RegisteredJsonShadowRuntime(registry_path=tmp_path/"registry.sqlite3",
        state_path=tmp_path/"runs.sqlite3",request_factory=factory,
        orchestrator=SyntheticOrchestrator(provider),clock=lambda:NOW)
    discovery=Reads([time_alert()])
    svc=WindowsTimeSourceShadowMaintenance(reads=discovery,
        state=SQLiteWindowsTimeSourceShadowState(tmp_path/"existing.sqlite3"),
        now=lambda:NOW, audit=Audit(),registered_classifier=RegisteredWindowsTimeClassifier(
            runtime=runtime,selection_for_alert=lambda uid:reviewed_time_scope_from_policy(policy,uid)))
    try:
        result=svc.run_once(now=NOW)
        assert result["identified"]==0 and result["inconclusive"]==1 and result["mutations"]==0
        assert len(provider.calls)==1
        assert discovery.calls==[("management.alert.search",{"status":"open"})]
    finally:
        svc.state.close()
        registry.close()
