"""Source-only Root signed timer transaction negative/positive tests.

No Root, Docker, systemd, signed approval, provider, or production mutations.
"""
from pathlib import Path
import os
import json
from types import SimpleNamespace

import pytest

from tools import owner_objective_root_breaker_timer_release as native
from test_root_breaker_timer_release_contract import plan


def test_native_action_catalogue_has_only_fixed_profile():
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_current_scope as current
    from tools import owner_objective_root_worker as worker
    items, closure = current.anchor_source_declarations(
        Path("tools/owner_objective_maintenance_anchor.py").read_bytes(),
        current.ANCHOR_FILES)
    selection = [row for row in items if row["action_id"] == native.ACTION]
    assert len(selection) == 1
    assert selection[0]["scope_schema_id"] == native.SCHEMA
    assert selection[0]["component_id"] == native.COMPONENT
    assert selection[0]["capability_name"] == native.CONTRACT[0]
    assert selection[0]["capability_version"] == native.CONTRACT[1]
    assert native.IMPLEMENTATION in closure
    assert native.INSTALLER in closure
    assert native.ACTION in worker.PRODUCTION_ACTION_SCOPES
    implementation, review, handoff = anchor.production_handler(
        native.ACTION, native.SCHEMA)
    assert implementation is native
    assert review is native.review_activation
    assert handoff is native.dispatch_activation_handoff
    with pytest.raises(PermissionError):
        anchor.production_handler("EXECUTE-ARBITRARY-ROOT", native.SCHEMA)


def test_user_systemd_only_exact_timer_operations(monkeypatch):
    seen = []
    monkeypatch.setattr(native.install, "run", lambda *args, **kwargs:
                        seen.append((args, kwargs)) or b"ok")
    assert native._user_systemd("daemon-reload") == b"ok"
    assert native._user_systemd("enable", native.UNITS[1]) == b"ok"
    assert native._user_systemd("disable", native.UNITS[1]) == b"ok"
    assert native._user_systemd("show", native.UNITS[1]) == b"ok"
    for args, names in (("start", (native.UNITS[1],)),
                        ("enable", (native.UNITS[0],)),
                        ("stop", (native.UNITS[1],)),
                        ("daemon-reload", (native.UNITS[1],)),
                        ("show", ("unreviewed.service",))):
        with pytest.raises(PermissionError):
            native._user_systemd(args, *names)
    assert len(seen) == 4
    assert all("/usr/sbin/runuser" in args and
               "XDG_RUNTIME_DIR=/run/user/1000" in args and
               "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus" in args
               for args, _ in seen)


def test_exact_user_unit_create_read_remove_and_foreign_edit_denial(
    monkeypatch, tmp_path
):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(native, "USER_UNITS", tmp_path)
    monkeypatch.setattr(native, "USER_UID", os.getuid())
    monkeypatch.setattr(native, "USER_GID", os.getgid())
    unit = native.UNITS[0]
    payload = b"[Unit]\nDescription=Review only\n"
    native._create_unit(unit, payload)
    target = tmp_path / unit
    assert native._unit_read(unit, payload)
    assert target.stat().st_mode & 0o777 == 0o600
    with pytest.raises(PermissionError, match="TARGET_ALREADY_PRESENT"):
        native._create_unit(unit, payload)
    target.write_bytes(b"foreign mutation")
    with pytest.raises(PermissionError):
        native._remove_unit_if_original(unit, payload)
    assert target.read_bytes() == b"foreign mutation"
    target.unlink()
    target.symlink_to(tmp_path / "missing")
    with pytest.raises(PermissionError):
        native._remove_unit_if_original(unit, payload)
    target.unlink()
    native._create_unit(unit, payload)
    native._remove_unit_if_original(unit, payload)
    assert not target.exists()


def _fake_host(candidate, ref, events, *, failure=False):
    fake = SimpleNamespace(
        _held=True,
        plan=candidate,
        _own_reference=ref,
    )
    fake.exact_held_before = lambda plan: (
        events.append("preflight") or
        {name: (name + "-fixed").encode() for name in native.UNITS})
    fake._record = lambda plan, kind, row: events.append(
        (kind, row.get("status"), row.get("original_signed_teams_claim")))
    fake._immutable_intent = lambda plan, ref: {
        "original_signed_teams_claim": ref,
        "scope_sha256": plan.digest,
    }
    fake._protected_after = lambda plan: events.append("peers") or {
        "lkg_revision": "b" * 40, "breaker_state": "open"}
    fake._rollback_exact = lambda plan, reference, source: (
        events.append("rollback") or "recovery_timer_exact_rollback_verified")
    fake._path = lambda plan, suffix: Path("/nonexistent/jason-root-timer-tests/" +
                                            plan.digest + "." + suffix + ".json")
    return fake


def test_exact_original_signed_intent_precedes_any_write(monkeypatch):
    candidate = plan()
    reference = {"claim_id": "claim-original"}
    events = []
    fake = _fake_host(candidate, reference, events)
    desired = {native.DESIRED_STATE: candidate.desired_before,
               native.p.NATIVE_POLICY: candidate.native_binding_before}

    def write_root(path, before, after, mode):
        assert path in desired and mode == 0o600
        assert desired[path] == before
        events.append("write-" + ("desired" if path == native.DESIRED_STATE
                                 else "native-pin"))
        desired[path] = after

    def read_root(path, uid, mode, **kwargs):
        assert path in desired
        return desired[path]

    monkeypatch.setattr(native.install, "write_root", write_root)
    monkeypatch.setattr(native.install, "read", read_root)
    monkeypatch.setattr(native, "_create_unit", lambda name, blob:
                        events.append("stage-" + name))
    monkeypatch.setattr(native, "_user_systemd", lambda action, *args:
                        events.append((action, args)) or b"")
    status = {"LoadState": "loaded", "ActiveState": "active",
              "UnitFileState": "enabled",
              "FragmentPath": str(native.USER_UNITS / native.UNITS[1])}
    monkeypatch.setattr(native, "_verified_active_timer", lambda: status)
    monkeypatch.setattr(native, "_unit_read", lambda name, blob: True)
    outcome = native.RootRecoveryTimerNativeHost.activate_signed(
        fake, candidate, reference)
    assert outcome == "recovery_timer_activation_verified"
    assert events[0] == "preflight"
    assert events[1][0] == "intent" and events[1][2] == reference
    assert events[2:4] == ["write-desired", "write-native-pin"]
    assert events[-1][0] == "result"
    assert desired[native.DESIRED_STATE] == candidate.desired_after
    assert desired[native.p.NATIVE_POLICY] == candidate.native_binding_after


def test_failed_stage_does_not_claim_success(monkeypatch):
    candidate = plan()
    reference = {"claim_id": "claim-original"}
    events = []
    fake = _fake_host(candidate, reference, events)
    desired = {"raw": candidate.desired_before}
    monkeypatch.setattr(native.install, "write_root", lambda path, before, after, mode:
                        desired.update(raw=after) or events.append("policy-write"))
    monkeypatch.setattr(native, "_create_unit", lambda name, raw:
                        (_ for _ in ()).throw(OSError("test write failure")))
    with pytest.raises(OSError, match="test write failure"):
        native.RootRecoveryTimerNativeHost.activate_signed(
            fake, candidate, reference)
    assert events[0] == "preflight"
    assert events[1][0] == "intent"
    assert events[-1] == "rollback"
    assert not any(isinstance(item, tuple) and item[0] == "result"
                   for item in events)


def test_original_signer_is_required_before_any_handoff(monkeypatch):
    # Even an apparently matching scope can never be a mutable source of
    # authority: first gate must be exact independent generation admission.
    with pytest.raises(PermissionError, match="EXACT_PINNED_SOURCE_CLOSURE"):
        native.dispatch_activation_handoff(
            {"files_sha256": {}},
            {"scope_sha256": "f" * 64, "reference": {"claim_id": "forged"}})
