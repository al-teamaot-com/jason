"""Pure contract tests; do not exercise Root, systemd, approvals or provider writes."""
import json
from dataclasses import replace

import pytest

from tools import owner_objective_root_breaker_timer_release as subject


BEFORE = json.dumps({
    "schema_version": "1.0",
    "allowed_user_units": ["existing-health.timer"],
    "required_user_units": ["required-watchdog.timer"],
    "allowed_system_units": ["existing-root.service"],
}, sort_keys=True).encode()


def plan():
    return subject.RecoveryTimerPlan(
        source_sha="a" * 40,
        reviewed_sha="a" * 40,
        rollback_sha="b" * 40,
        owner_policy=b'{"policy":"test"}',
        native_config=b'{"policy_digest":"' + b"c" * 64 + b'"}',
        desired_before=BEFORE,
        desired_after=subject.exact_policy_after(BEFORE),
        source_sha256={
            subject.INSTALLER: "1" * 64,
            subject.MANAGER: "2" * 64,
            **{subject.UNITS_ROOT + unit: str(i) * 64
               for i, unit in enumerate(subject.UNITS, start=3)},
        },
        root_snapshot={"breaker_id": "d" * 64, "state": "open", "attempts": 0},
        peer_snapshot={"jason-runtime": {"id": "e" * 64}},
    )


def test_exact_policy_adds_only_optional_recovery_pair():
    after = subject.exact_policy_after(BEFORE)
    data = json.loads(after)
    assert data["allowed_user_units"] == [
        "existing-health.timer",
        *sorted(subject.UNITS),
    ]
    assert data["required_user_units"] == ["required-watchdog.timer"]
    assert data["allowed_system_units"] == ["existing-root.service"]
    assert subject.optional_recovery_delta(BEFORE, after)


@pytest.mark.parametrize("mutation", [
    lambda doc: doc.update(required_user_units=["new-required.timer"]),
    lambda doc: doc.update(allowed_system_units=["*"]),
    lambda doc: doc.update(allowed_user_units=["existing-health.timer", "*"]),
    lambda doc: doc.update(allowed_user_units=["existing-health.timer", "different.timer"]),
    lambda doc: doc.update(allowed_user_units=["existing-health.timer", subject.UNITS[0]]),
    lambda doc: doc.update(allowed_user_units=["existing-health.timer", subject.UNITS[0],
                                                subject.UNITS[1], "other.timer"]),
])
def test_policy_rejects_other_changes(mutation):
    data = json.loads(subject.exact_policy_after(BEFORE))
    mutation(data)
    assert not subject.optional_recovery_delta(BEFORE, json.dumps(data).encode())


def test_policy_rejects_incomplete_existing_recovery_pair_and_duplicates():
    for allowed in (
        ["existing-health.timer", subject.UNITS[0]],
        ["existing-health.timer", "existing-health.timer"],
    ):
        before = json.dumps({**json.loads(BEFORE), "allowed_user_units": allowed}).encode()
        with pytest.raises(PermissionError):
            subject.exact_policy_after(before)


def test_profile_is_exact_signed_teams_one_step_no_generic_root_command():
    candidate = plan()
    result = subject.profile(candidate)
    assert result.component_id == "coordinated-release"
    assert len(result.expected_steps()) == 1
    step = result.expected_steps()[0]
    assert step["capability_name"] == "release.production.native.promote"
    assert step["capability_version"] == "2.0.0"
    assert step["arguments"]["action_id"] == subject.ACTION
    assert step["arguments"]["scope_sha256"] == candidate.digest
    assert "command" not in str(result.material()).lower()
    scope = candidate.scope()
    assert scope["automatic_attempt_counters_reset"] is False
    assert scope["provider_mutations_allowed"] is False
    assert scope["standing_root_authority"] is False
    assert scope["application_component_replacement"] is False
    assert scope["breakers_directly_mutated"] is False


def test_tampered_scope_changes_exact_signed_fingerprint():
    original = plan()
    altered = replace(original, desired_after=b'{"allowed_user_units":["*"]}')
    assert original.digest != altered.digest
    assert subject.profile(original).sha256 != subject.profile(altered).sha256


def test_unadmitted_native_generation_denied():
    with pytest.raises(PermissionError):
        subject.admission({"files_sha256": {}})
