import importlib.util
import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("engineering_supervisor", TOOLS / "engineering_supervisor.py")
supervisor = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = supervisor
spec.loader.exec_module(supervisor)


def write(spool, name, value):
    spool.mkdir(exist_ok=True)
    (spool / name).write_text(json.dumps(value))


def test_supervisor_reports_internal_stall_and_tracks_forward_progress(tmp_path):
    write(tmp_path, "state.json", {"items": {
        "SUPPORT-OPS-054": {"phase": "blocked", "reason": "Missing exact source excerpt"},
        "SUPPORT-OPS-999": {"phase": "complete"},
    }})
    write(tmp_path, "development-state.json", {"items": {
        "DEV-1459": {"phase": "blocked", "reason": "development reasoning failed: HTTP transport failed"},
    }})
    write(tmp_path, "todo-intake-state.json", {
        "active_development_items": 0, "active_support_repairs": 0,
        "engineering_capacity": 3,
        "downstream_commitments": {
            "outstanding_count": 7,
            "items": [
                {"id": "TODO-OPS-002", "phase": "development_blocked",
                 "reason": "Datto API details and credentials unavailable"},
                {"id": "TODO-OPS-001", "phase": "waiting_operational_acceptance",
                 "reason": "Production acceptance required"},
            ],
        },
    })
    first = supervisor.build_snapshot(tmp_path)
    assert first["status"] == "degraded"
    assert first["reason"] == "internal_recovery_needed"
    assert first["category_counts"]["recoverable_source"] == 1
    assert first["category_counts"]["recoverable_transport"] == 1
    assert first["category_counts"]["external_dependency"] == 1
    assert first["category_counts"]["acceptance"] == 1
    assert first["unchanged_cycles"] == 0
    second = supervisor.build_snapshot(tmp_path, first)
    assert second["unchanged_cycles"] == 1
    supervisor.atomic_write(tmp_path / "engineering-supervisor-state.json", second)
    assert (tmp_path / "engineering-supervisor-state.json").stat().st_mode & 0o777 == 0o600
    write(tmp_path, "development-state.json", {"items": {
        "DEV-1459": {"phase": "diagnosing"},
    }})
    changed = supervisor.build_snapshot(tmp_path, second)
    assert changed["unchanged_cycles"] == 0


def test_supervisor_detects_real_model_turn_without_phase_change(tmp_path):
    write(tmp_path, "state.json", {"items": {
        "SUPPORT-OPS-054": {"phase": "implementing", "reasoning_request_id": "a" * 64},
        "SUPPORT-OPS-077": {"phase": "blocked", "reason": "old closed historical"},
    }, "support_state_mismatches": {"support_open_issue_not_open": ["SUPPORT-OPS-077"]}})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {
        "active_development_items": 1, "active_support_repairs": 0,
        "engineering_capacity": 2, "downstream_commitments": {"outstanding_count": 1},
    })
    first = supervisor.build_snapshot(tmp_path)
    assert first["status"] == "healthy"
    assert not any(i["id"] == "SUPPORT-OPS-077" for i in first["items"])
    second = supervisor.build_snapshot(tmp_path, first)
    assert second["unchanged_cycles"] == 1
    write(tmp_path, "state.json", {"items": {
        "SUPPORT-OPS-054": {"phase": "implementing", "reasoning_request_id": "b" * 64},
    }})
    third = supervisor.build_snapshot(tmp_path, second)
    assert third["unchanged_cycles"] == 0


def test_supervisor_fails_closed_on_bad_work_inventory(tmp_path):
    write(tmp_path, "state.json", {"items": []})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {"downstream_commitments": {}})
    with pytest.raises(ValueError, match="inventory"):
        supervisor.build_snapshot(tmp_path)


def test_supervisor_does_not_turn_genuine_authority_hold_into_recovery():
    phase = "development_blocked"
    assert supervisor.classify(phase, "Credential needed for client API", lane="approved_todo")[0] == "external_dependency"
    assert supervisor.classify(phase, "Do not begin until prerequisite fixed", lane="approved_todo")[0] == "dependency_hold"
    assert supervisor.classify(phase, "Owner approval required", lane="approved_todo")[0] == "human_authority"
    assert supervisor.classify("pr_ready", "", lane="development")[0] == "integration_review"


def test_evidence_budget_exhaustion_reports_actionable_verified_upgrade_not_generic_triage():
    from engineering_supervisor import classify
    category, action = classify(
        "blocked", "EvidenceToolError: source evidence turn budget exhausted",
        lane="support",
    )
    assert category == "recoverable_source"
    assert action == "native_worker_verify_source_upgrade_or_escalate"


def test_rollback_worktree_mismatch_is_recoverable_only_by_native_verified_worker():
    from engineering_supervisor import classify
    category, action = classify(
        'blocked', 'WorkerError: recovery worktree does not match its pinned branch',
        lane='support',
    )
    assert category == 'recoverable_source'
    assert action == 'native_worker_verify_rollback_interruption_or_escalate'



def test_supervisor_reports_todo_identity_conflict_without_inventing_worker_authority(tmp_path):
    write(tmp_path, "state.json", {"items": {}})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {
        "active_development_items": 0, "active_support_repairs": 0,
        "engineering_capacity": 3,
        "downstream_commitments": {"outstanding_count": 0, "items": []},
        "identity_conflicts": {
            "TODO-OPS-013": {
                "status": "quarantined",
                "new_work_authorized": False,
                "issue_numbers": [1459, 1500],
                "next_gate": "reconcile_exact_issue_scope_and_owner_authority",
            }
        },
    })
    snapshot = supervisor.build_snapshot(tmp_path)
    assert snapshot["status"] == "degraded"
    assert snapshot["reason"] == "external_or_governed_gate"
    assert snapshot["identity_conflict_count"] == 1
    assert snapshot["category_counts"]["human_authority"] == 1
    item = next(row for row in snapshot["items"] if row["id"] == "TODO-OPS-013")
    assert item["lane"] == "todo_identity"
    assert item["next_action"] == "reconcile_exact_issue_scope_and_owner_authority"
    assert supervisor.build_snapshot(tmp_path, snapshot)["unchanged_cycles"] == 1


def test_supervisor_fails_closed_on_malformed_todo_quarantine(tmp_path):
    write(tmp_path, "state.json", {"items": {}})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {
        "downstream_commitments": {"outstanding_count": 0, "items": []},
        "identity_conflicts": {"TODO-OPS-013": {
            "status": "quarantined", "issue_numbers": [1459, 1500],
            "new_work_authorized": True,
        }},
    })
    with pytest.raises(ValueError, match="quarantined TODO"):
        supervisor.build_snapshot(tmp_path)



def test_exhausted_development_handoff_is_not_retryable_transport(tmp_path):
    write(tmp_path, "state.json", {"items": {}})
    write(tmp_path, "development-state.json", {"items": {
        "DEV-1196": {
            "phase": "blocked",
            "reason": "development edit reasoning failed: HTTP transport failed with status 400",
            "blocker_class": "internal_retry_exhausted",
            "recovery_support_issue_raised": "SUPPORT-DEV-1196",
            "recovery_handoff_intake": {"status": "awaiting_governed_repair"},
        }
    }})
    write(tmp_path, "todo-intake-state.json", {
        "active_support_repairs": 0, "active_development_items": 0,
        "engineering_capacity": 3,
        "downstream_commitments": {"outstanding_count": 1, "items": []},
    })
    snapshot = supervisor.build_snapshot(tmp_path)
    assert snapshot["status"] == "degraded"
    assert snapshot["reason"] == "external_or_governed_gate"
    assert snapshot["category_counts"] == {"governed_repair_handoff": 1}
    item = snapshot["items"][0]
    assert item["next_action"] == "advance_existing_governed_support_repair"
    assert item["related_support_item"] == "SUPPORT-DEV-1196"
    assert supervisor.build_snapshot(tmp_path, snapshot)["unchanged_cycles"] == 1


def test_exhausted_development_without_handoff_needs_triage_not_unbounded_retries(tmp_path):
    write(tmp_path, "state.json", {"items": {}})
    write(tmp_path, "development-state.json", {"items": {
        "DEV-1446": {
            "phase": "blocked",
            "reason": "development reasoning failed: HTTP transport failed",
            "blocker_class": "internal_retry_exhausted",
        }
    }})
    write(tmp_path, "todo-intake-state.json", {
        "active_support_repairs": 0, "active_development_items": 0,
        "engineering_capacity": 3,
        "downstream_commitments": {"outstanding_count": 1, "items": []},
    })
    snapshot = supervisor.build_snapshot(tmp_path)
    assert snapshot["status"] == "degraded"
    assert snapshot["reason"] == "external_or_governed_gate"
    assert snapshot["category_counts"] == {"needs_triage": 1}
    assert snapshot["items"][0]["next_action"] == "complete_native_exhausted_recovery_handoff"

def test_supervisor_preserves_identity_hold_at_real_inventory_size(tmp_path):
    write(tmp_path, "state.json", {"items": {
        f"SUPPORT-OPS-{n}": {"phase": "blocked", "reason": "historical repair"}
        for n in range(1, 201)
    }})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {
        "downstream_commitments": {"outstanding_count": 1, "items": [
            {"id": "TODO-OPS-013", "phase": "waiting_development_start"}
        ]},
        "identity_conflicts": {"TODO-OPS-013": {
            "status": "quarantined", "issue_numbers": [1459,1500],
            "new_work_authorized": False,
        }},
    })
    snapshot=supervisor.build_snapshot(tmp_path)
    assert snapshot["items_truncated"] is True
    assert len(snapshot["items"]) == 150
    assert snapshot["items"][0]["id"] == "TODO-OPS-013"
    assert snapshot["items"][0]["lane"] == "todo_identity"
    assert snapshot["items"][0]["category"] == "human_authority"
    assert snapshot["identity_conflict_count"] == 1


def test_critical_support_routes_are_not_hidden_by_truncated_inventory(tmp_path):
    rows = {f"SUPPORT-AUTO-{n:012X}": {"phase": "blocked", "reason": "Missing source excerpt"}
            for n in range(180)}
    rows["SUPPORT-OPS-054"] = {"phase": "blocked", "reason": "EvidenceToolError: source evidence turn budget exhausted"}
    write(tmp_path, "state.json", {"items": rows})
    write(tmp_path, "development-state.json", {"items": {}})
    write(tmp_path, "todo-intake-state.json", {
        "engineering_capacity": 3, "downstream_commitments": {"outstanding_count": 1},
    })
    snap = supervisor.build_snapshot(tmp_path)
    assert snap["items_truncated"] is True
    assert snap["support_blocker_routes"]["SUPPORT-OPS-054"]["category"] == "recoverable_source"
    blocker = {"critical_support_blocker": {
        "reason": "critical_support_stalled", "blocked_count": 1, "unadmitted_count": 0,
        "blocked_items": ["SUPPORT-OPS-054"], "unadmitted_items": [],
    }}
    assert supervisor.critical_support_disposition(blocker, snap) == "recoverable"
    for n in range(3):
        write(tmp_path, "development-state.json", {"items": {
            "DEV-1234": {"phase": "implementing", "reasoning_request_id": str(n)}
        }})
        snap = supervisor.build_snapshot(tmp_path, prior=snap)
    assert snap["unchanged_cycles"] == 0
    assert snap["support_blocker_routes"]["SUPPORT-OPS-054"]["unchanged_cycles"] == 3
    assert supervisor.critical_support_disposition(blocker, snap) == "diagnostic_review"
    snap["support_blocker_routes"]["SUPPORT-OPS-054"]["category"] = "human_authority"
    assert supervisor.critical_support_disposition(blocker, snap) == "external"
    blocker["critical_support_blocker"]["blocked_items"] = [{}]
    assert supervisor.critical_support_disposition(blocker, snap) == "diagnostic_review"

def test_malformed_p0_audit_reaches_supervisor_and_pipeline(monkeypatch, tmp_path):
    from tools import engineering_pipeline, support_repair_host_worker

    audit_id = "SUPPORT-INVALID-ISSUE-900001"
    monkeypatch.setattr(support_repair_host_worker, "gh_json", lambda args, cwd: [
        {"number": 900001, "title": "P0 SUPPORT-OPS-INVALID: unassigned support incident"},
    ])
    monkeypatch.setattr(engineering_pipeline, "canonical_support_rows", lambda repo: "")
    issues = support_repair_host_worker.open_support_issue_records(tmp_path)
    state = {"items": {}}
    assert support_repair_host_worker.audit_support_admission(
        issues, [], state, event_root=tmp_path,
    ) == [audit_id]
    write(tmp_path, "state.json", state)
    write(tmp_path, "development-state.json", {})
    write(tmp_path, "todo-intake-state.json", {})

    snapshot = supervisor.build_snapshot(tmp_path)
    assert snapshot["items"] == []
    assert snapshot["support_blocker_routes"] == {audit_id: {
        "category": "needs_triage",
        "next_action": "reconcile_canonical_support_admission",
        "issue_number": 900001,
        "unchanged_cycles": 0,
    }}
    assert engineering_pipeline.blocked_critical_support(tmp_path, tmp_path) == {
        "reason": "critical_support_stalled",
        "blocked_count": 0,
        "blocked_items": [],
        "unadmitted_count": 1,
        "unadmitted_items": [audit_id],
    }


@pytest.mark.parametrize(("suffix", "entry"), [
    pytest.param("900001", None, id="missing-entry"),
    pytest.param("900001", [900001], id="non-mapping-entry"),
    pytest.param("900001", {"reason": "Malformed title"}, id="missing-numbers"),
    pytest.param("900001", {"issue_numbers": 900001, "reason": "Malformed title"}, id="non-list"),
    pytest.param("900001", {"issue_numbers": [900002], "reason": "Malformed title"}, id="wrong-number"),
    pytest.param("0900001", {"issue_numbers": [900001], "reason": "Malformed title"}, id="nonmatching-id"),
    pytest.param("True", {"issue_numbers": [True], "reason": "Malformed title"}, id="boolean"),
    pytest.param("0", {"issue_numbers": [0], "reason": "Malformed title"}, id="zero"),
    pytest.param("-1", {"issue_numbers": [-1], "reason": "Malformed title"}, id="negative"),
    pytest.param("900001", {"issue_numbers": [900001, 900002], "reason": "Malformed title"}, id="multiple"),
    pytest.param("900001", {"issue_numbers": [900001], "reason": " \t"}, id="blank-reason"),
    pytest.param("900001", {"issue_numbers": [900001], "reason": 1}, id="non-string-reason"),
])
def test_supervisor_rejects_uncorroborated_malformed_p0(suffix, entry, tmp_path):
    audit_id = f"SUPPORT-INVALID-ISSUE-{suffix}"
    write(tmp_path, "state.json", {"admission_audit": {
        "unadmitted_p0": [audit_id],
        "invalid_issue_identities": {} if entry is None else {audit_id: entry},
    }})
    write(tmp_path, "development-state.json", {})
    write(tmp_path, "todo-intake-state.json", {})

    with pytest.raises(ValueError, match="invalid unadmitted support identity"):
        supervisor.build_snapshot(tmp_path)


def test_supervisor_preserves_canonical_p0_admission_routes(tmp_path):
    write(tmp_path, "state.json", {"admission_audit": {
        "unadmitted_p0": ["SUPPORT-OPS-054", "SUPPORT-OPS-055"],
        "identity_conflicts": {"SUPPORT-OPS-055": [101, 102]},
    }})
    write(tmp_path, "development-state.json", {})
    write(tmp_path, "todo-intake-state.json", {})

    assert supervisor.build_snapshot(tmp_path)["support_blocker_routes"] == {
        "SUPPORT-OPS-054": {
            "category": "needs_triage",
            "next_action": "reconcile_canonical_support_admission",
            "unchanged_cycles": 0,
        },
        "SUPPORT-OPS-055": {
            "category": "human_authority",
            "next_action": "reconcile_exact_issue_scope_and_owner_authority",
            "unchanged_cycles": 0,
        },
    }


def test_retired_paid_credit_failure_routes_to_local_recovery():
    from tools.engineering_supervisor import classify
    assert classify("blocked","Hosted reasoning blocked: credit_balance_exhausted; Owner action: restore_provider_credits",lane="support")==(
        "recoverable_transport","native_worker_verify_non_metered_reasoning_then_readmit")
