"""Provider-free exact review of a future post-retirement engineering recovery.

No Root admission, Owner authorization, systemd change, or worker installation.
"""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from tools import pmv4_e_engineering_manager_guard as g
from tools import pmv4_e_engineering_manager_install as m


def reviewed_inputs(tmp_path, monkeypatch):
    worker_root = tmp_path / "workers"
    worker_root.mkdir()
    monkeypatch.setattr(m, "LIB", worker_root)
    monkeypatch.setattr(g, "RESUME_WORKER_ROOT", worker_root)
    old = {
        name: ("VALUE = 1  # " + name + "\n").encode()
        for name in sorted(g.WORKER_REPLACEMENT_ARTIFACTS)
    }
    source = {
        "tools/" + name: data.replace(b"= 1", b"= 2")
        for name, data in old.items()
    }
    predecessor = {
        "schema_version": "1.1",
        "action": g.PIPELINE_ACTION,
        "status": "accepted",
        "candidate_sha": "a" * 40,
        "rollback_sha": g.LKG,
        "predecessor_candidate_sha": g.POST_RETIREMENT_MANAGER_PREDECESSOR,
        "predecessor_receipt_sha256": "b" * 64,
        "scope_sha256": "c" * 64,
        "approval_sha256": "d" * 64,
        "stage_e_sha256": g.STAGE_E_SHA256,
        "parallel_result_sha256": g.PARALLEL_RESULT,
        "effective_policy_sha256": "e" * 64,
        "guard_sha256": "f" * 64,
        "unit_sha256": {name: "1" * 64 for name in g.UNITS},
        "artifact_sha256": {
            name: pinned or "2" * 64 for name, pinned in g.ARTIFACTS.items()
        },
        "pipeline_artifact_sha256": {
            name: "3" * 64 for name in g.CLOSED_LOOP_PIPELINE_ARTIFACTS
        },
        "engineering_source_sha": g.PIPELINE_SOURCE_SHA,
        "accepted_at": datetime.now(timezone.utc).isoformat(),
    }
    predecessor["artifact_sha256"]["owner_approved_development_worker.py"] = (
        g.POST_RETIREMENT_OWNER_WORKER_SHA256
    )
    predecessor["pipeline_artifact_sha256"].update({
        name: m.digest(data) for name, data in old.items()
    })
    original_raw = m.canon(predecessor)
    retired = {
        "schema_version": "1.0",
        "action": g.RETIREMENT_ACTION,
        "state": "accepted",
        "candidate_sha": "7" * 40,
        "predecessor_candidate_sha": predecessor["candidate_sha"],
        "predecessor_receipt_sha256": m.digest(original_raw),
        "scope_sha256": "8" * 64,
        "approval_sha256": "9" * 64,
        "effective_policy_sha256": "a" * 64,
        "guard_sha256": "b" * 64,
        "unit_sha256": {name: "c" * 64 for name in g.RETAINED},
        "artifact_sha256": dict(predecessor["artifact_sha256"]),
        "accepted_at": datetime.now(timezone.utc).isoformat(),
    }
    retired_raw = m.canon(retired)
    pause_raw = m.canon({
        "schema_version": "1.0",
        "status": "paused_by_owner",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "scope_sha256": "d" * 64,
        "scope": {
            "action": "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE",
            "preserves_timer": "jason-pmv4-engineering.timer",
            "stops": "jason-pmv4-engineering.service future scheduled starts",
        },
        "recovery": "Only exact receipt may be retired through governed recovery",
    })
    observed = {m.RECEIPT: m.image(original_raw, 0, 0o444)}
    for name, data in old.items():
        path = worker_root / name
        path.write_bytes(data)
        path.chmod(0o700)
        observed[path] = m.image(data, 1000, 0o700)
    worker_profile = {
        "schema_version": "1.0",
        "mode": "plan_only",
        "source_sha": "4" * 40,
        "predecessor_candidate_sha": predecessor["candidate_sha"],
        "predecessor_receipt_sha256": m.digest(original_raw),
        "required_scheduled_cycles": 2,
        "workers": {
            name: {
                "before_sha256": m.digest(data),
                "after_sha256": m.digest(source["tools/" + name]),
            }
            for name, data in old.items()
        },
    }
    worker_plan = m.build_worker_replacement_plan(
        profile=worker_profile,
        observed=observed,
        source_sha=worker_profile["source_sha"],
        source_files=source,
    )
    policy = {
        "schema_version": "1.0",
        "mode": "review_only",
        "source_sha": worker_profile["source_sha"],
        "retirement_candidate_sha": retired["candidate_sha"],
        "retirement_receipt_sha256": m.digest(retired_raw),
        "owner_pause_sha256": m.digest(pause_raw),
        "worker_plan_scope_sha256": worker_plan["scope_sha256"],
        "selected_workers": sorted(old),
        "required_scheduled_cycles": 2,
        "restore_retired_units": False,
        "activate_workers": False,
        "production_authority": False,
        "provider_writes": False,
        "requires_exact_signed_owner_release": True,
    }
    return {
        "profile": policy,
        "worker_profile": worker_profile,
        "observed": observed,
        "retirement_image": m.image(retired_raw, 0, 0o444),
        "pause_image": m.image(pause_raw, 1000, 0o600),
        "source_sha": worker_profile["source_sha"],
        "source_files": source,
    }


def test_retired_worker_review_preserves_pause_retirement_and_originals(
    tmp_path, monkeypatch
):
    inputs = reviewed_inputs(tmp_path, monkeypatch)
    before = deepcopy(inputs)
    monkeypatch.setattr(m, "native", lambda: pytest.fail("native Root invoked"))
    result = m.build_retired_engineering_resume_review(**inputs)
    assert inputs == before
    assert result["status"] == "source_review_only_not_production_eligible"
    assert result["prior_retirement_remains_accepted"]
    assert result["owner_pause_remains_effective"]
    assert result["native_installation_route_available"] is False
    assert result["production_authority"] is False
    assert result["provider_writes"] is False
    assert result["apply_authorized"] is False
    assert result["selected_workers"] == sorted(g.WORKER_REPLACEMENT_ARTIFACTS)
    assert result["review_sha256"] == m.digest(m.canon({
        k: v for k, v in result.items() if k != "review_sha256"
    }))
    for target, image in inputs["observed"].items():
        if target != m.RECEIPT:
            assert target.read_bytes() == image[0]


@pytest.mark.parametrize("field,bad", [
    ("mode", "apply"),
    ("schema_version", "2.0"),
    ("source_sha", "e" * 40),
    ("retirement_candidate_sha", "6" * 40),
    ("retirement_receipt_sha256", "f" * 64),
    ("owner_pause_sha256", "0" * 64),
    ("worker_plan_scope_sha256", "0" * 64),
    ("selected_workers", ["support_repair_host_worker.py"]),
    ("required_scheduled_cycles", 1),
    ("required_scheduled_cycles", True),
    ("restore_retired_units", True),
    ("activate_workers", True),
    ("production_authority", True),
    ("provider_writes", True),
    ("requires_exact_signed_owner_release", False),
])
def test_review_denies_policy_or_authority_expansion(tmp_path, monkeypatch, field, bad):
    inputs = reviewed_inputs(tmp_path, monkeypatch)
    inputs["profile"][field] = bad
    with pytest.raises((PermissionError, ValueError, TypeError)):
        m.build_retired_engineering_resume_review(**inputs)


@pytest.mark.parametrize("fault", [
    "extra_policy", "retirement_bytes", "retirement_mode",
    "pause_bytes", "pause_mode", "pause_owner", "original_receipt",
    "source_bytes", "worker_mode", "missing_worker", "wrong_source_sha",
])
def test_review_denies_foreign_or_incomplete_live_evidence(tmp_path, monkeypatch, fault):
    inputs = reviewed_inputs(tmp_path, monkeypatch)
    if fault == "extra_policy":
        inputs["profile"]["foreign_grant"] = True
    elif fault == "retirement_bytes":
        value = inputs["retirement_image"]
        inputs["retirement_image"] = m.image(value[0] + b"\n", 0, 0o444)
    elif fault == "retirement_mode":
        value = inputs["retirement_image"]
        inputs["retirement_image"] = m.image(value[0], 0, 0o600)
    elif fault == "pause_bytes":
        value = inputs["pause_image"]
        inputs["pause_image"] = m.image(value[0] + b"\n", 1000, 0o600)
    elif fault == "pause_mode":
        value = inputs["pause_image"]
        inputs["pause_image"] = m.image(value[0], 1000, 0o644)
    elif fault == "pause_owner":
        value = inputs["pause_image"]
        inputs["pause_image"] = m.image(value[0], 0, 0o600)
    elif fault == "original_receipt":
        inputs["observed"][m.RECEIPT] = m.image(b"{}", 0, 0o444)
    elif fault == "source_bytes":
        inputs["source_files"]["tools/engineering_supervisor.py"] += b"# drift"
    elif fault == "worker_mode":
        name = "engineering_supervisor.py"
        target = m.LIB / name
        inputs["observed"][target] = m.image(
            inputs["observed"][target][0], 1000, 0o777
        )
    elif fault == "missing_worker":
        name = "support_repair_host_worker.py"
        del inputs["observed"][m.LIB / name]
    elif fault == "wrong_source_sha":
        inputs["source_sha"] = "f" * 40
    with pytest.raises((PermissionError, ValueError, TypeError, KeyError)):
        m.build_retired_engineering_resume_review(**inputs)
