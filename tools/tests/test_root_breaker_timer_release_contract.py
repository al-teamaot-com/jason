"""Pure contract tests; do not exercise Root, systemd, approvals or provider writes."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from tools import owner_objective_root_breaker_timer_release as subject


BEFORE = json.dumps({
    "schema_version": "1.0",
    "allowed_user_units": ["existing-health.timer"],
    "required_user_units": ["required-watchdog.timer"],
    "allowed_system_units": ["existing-root.service"],
    "required_system_units": [],
}, sort_keys=True).encode()


def native_before():
    from hashlib import sha256
    return json.dumps({
        "schema_version": "3.0",
        "per_release_review_required": True,
        "file_sha256": {
            "desired_state": sha256(BEFORE).hexdigest(),
            "host": "d"*64,
        },
        "source_sha": "e"*40,
    }, indent=2, sort_keys=True).encode() + b"\n"


def plan():
    source_pin = native_before()
    return subject.RecoveryTimerPlan(
        source_sha="a" * 40,
        reviewed_sha="a" * 40,
        rollback_sha="b" * 40,
        owner_policy=b'{"policy":"test"}',
        native_config=json.dumps({
            "policy_digest": "c" * 64, "owner_oid": "test-owner",
            "owner_identity_id": "test-subject", "tenant_id": "test-tenant",
            "production_release_contract_version": "2.0.0",
            "operations": ["coordinated-release"],
        }).encode(),
        desired_before=BEFORE,
        desired_after=subject.exact_policy_after(BEFORE),
        native_binding_before=source_pin,
        native_binding_after=subject.exact_native_desired_pin_after(
            source_pin, BEFORE, subject.exact_policy_after(BEFORE)),
        source_sha256={
            subject.INSTALLER: "1" * 64,
            subject.MANAGER: "2" * 64,
            **{subject.UNITS_ROOT + unit: str(i) * 64
               for i, unit in enumerate(subject.UNITS, start=3)},
        },
        root_snapshot={"breaker_id": "d" * 64, "state": "open", "attempts": 0},
        peer_snapshot={name: {"id": "e" * 64, "image": "sha256:" + "f" * 64} for name in subject.PEERS},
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


def test_after_image_matches_existing_root_policy_migrator_exactly():
    # An authenticated Teams approval signs bytes, not semantic JSON.
    # The independently maintained migration writer must emit identical bytes.
    from hashlib import sha256
    from tools import protected_root_policy_migration as native_writer

    planned = subject.exact_policy_after(BEFORE)
    delta = {field: frozenset() for field in native_writer.UNIT_FIELDS}
    delta["allowed_user_units"] = subject.PAIR
    actual = native_writer._overlay_policy(json.loads(BEFORE), delta)
    assert planned == actual
    assert planned.endswith(b"\n")
    assert b"\n  " in planned
    assert sha256(planned).hexdigest() == sha256(actual).hexdigest()


def test_scope_rejects_semantically_equivalent_different_policy_bytes():
    reviewed = plan()
    same_json_different_bytes = json.dumps(
        json.loads(reviewed.desired_after), separators=(",", ":"), sort_keys=True,
    ).encode()
    assert json.loads(same_json_different_bytes) == json.loads(reviewed.desired_after)
    assert same_json_different_bytes != reviewed.desired_after
    assert replace(reviewed, desired_after=same_json_different_bytes).digest != reviewed.digest
    with pytest.raises(PermissionError, match="EXACT_BYTES"):
        subject.validate_reviewed_plan(
            replace(reviewed, desired_after=same_json_different_bytes)
        )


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


def test_owner_teams_card_discloses_exact_two_protected_policy_images():
    view = subject.profile(plan()).material()
    assert "two optional recovery units" in view["impact"]
    assert "separate coordinated native policy" in view["impact"]
    assert "SHA-256 pin" in view["impact"]
    assert "BOTH original protected policy byte-images" in view["exclusions"]


def test_tampered_scope_changes_exact_signed_fingerprint():
    original = plan()
    altered = replace(original, desired_after=b'{"allowed_user_units":["*"]}')
    assert original.digest != altered.digest
    assert subject.profile(original).sha256 != subject.profile(altered).sha256


def test_unadmitted_native_generation_denied():
    with pytest.raises(PermissionError):
        subject.admission({"files_sha256": {}})


def test_live_review_requires_registered_owner_policy(monkeypatch):
    from tools import owner_objective_authority_enrollment as owner
    policy = SimpleNamespace(owner_oid="test-owner", owner_principal="test-subject", tenant="test-tenant")
    monkeypatch.setattr(owner, "owner_from", lambda raw: policy)
    assert subject.validate_reviewed_plan(plan()) == plan()
    altered = replace(plan(), peer_snapshot={"jason-runtime": {"id": "f" * 64}})
    with pytest.raises(PermissionError):
        subject.validate_reviewed_plan(altered)
    altered = replace(plan(), desired_after=b'{"allowed_user_units":["*"]}')
    with pytest.raises(PermissionError):
        subject.validate_reviewed_plan(altered)


def test_executor_fails_closed_until_signed_native_handler_admitted():
    with pytest.raises(PermissionError, match="EXACT_PINNED_SOURCE_CLOSURE"):
        subject.dispatch_activation_handoff({}, {"scope_sha256": "a" * 64, "reference": {"fake": True}})


def test_root_executor_user_unit_permission_only_for_narrow_governed_surface():
    lines = [
        "User=root",
        "ProtectHome=read-only",
        "ProtectSystem=strict",
        "NoNewPrivileges=yes",
        "ReadWritePaths=/etc/jason-owner-release /home/al/.config/systemd/user /etc/jason/release-readback-recovery",
    ]
    assert subject.reviewed_executor_user_unit_write_scope("\n".join(lines))
    for item in (
        "ReadWritePaths=/etc/jason-owner-release",
        "ReadWritePaths=/etc/jason-owner-release /home",
        "ReadWritePaths=/etc/jason-owner-release /home/al",
        "ReadWritePaths=/etc/jason-owner-release /home/al/.config/systemd/user",
        "ReadWritePaths=/etc/jason-owner-release /home/al/.config/systemd/user /etc/jason",
        "ReadWritePaths=/etc/jason-owner-release /home/al/.config/systemd/user /etc/jason/release-readback-recovery /home",
        "ReadWritePaths=/etc/jason-owner-release /home/al/.config/systemd/user /etc/jason/release-readback-recovery /home/al/.config/systemd/user",
    ):
        assert not subject.reviewed_executor_user_unit_write_scope(
            "\n".join(lines[:-1] + [item]))
    assert not subject.reviewed_executor_user_unit_write_scope(
        "\n".join(lines).replace("NoNewPrivileges=yes", "NoNewPrivileges=no"))
    assert not subject.reviewed_executor_user_unit_write_scope(
        "\n".join(lines).replace("User=root", "User=al"))


def test_only_one_existing_native_root_pin_changes_with_desired_state():
    from hashlib import sha256
    from tools import rollback_retention_native as existing
    prior = native_before()
    planned = plan()
    applied = subject.exact_native_desired_pin_after(
        prior, planned.desired_before, planned.desired_after)
    assert applied == existing.capacity_binding_image(
        prior, sha256(BEFORE).hexdigest(),
        sha256(planned.desired_after).hexdigest())
    p = json.loads(prior)
    q = json.loads(applied)
    assert p["source_sha"] == q["source_sha"]
    assert p["file_sha256"]["host"] == q["file_sha256"]["host"]
    assert p["file_sha256"]["desired_state"] != q["file_sha256"]["desired_state"]
    tampered = replace(planned, native_binding_after=b'{"file_sha256":{}}')
    with pytest.raises(PermissionError, match="NATIVE_PIN_EXACT_BYTES"):
        subject.validate_reviewed_plan(tampered)


def test_root_executor_installer_unit_source_has_only_two_reviewed_exceptions():
    from pathlib import Path
    unit = (Path(__file__).resolve().parents[2] /
            "infrastructure/jason-owner-objective/current-mode/"
            "jason-owner-objective-executor.service").read_text()
    paths = [line.split("=", 1)[1] for line in unit.splitlines()
             if line.startswith("ReadWritePaths=")]
    assert len(paths) == 4
    assert paths[-1].split() == [
        str(subject.USER_UNITS), str(subject.DESIRED_STATE.parent)]
    assert "ProtectHome=read-only" in unit
    assert "ProtectSystem=strict" in unit
    assert "NoNewPrivileges=yes" in unit
    assert "AmbientCapabilities=CAP_SETUID" in unit
