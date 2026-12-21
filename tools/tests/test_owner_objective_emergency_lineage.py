"""Disposable, fail-closed proof for the existing three-file Root recovery lineage.

This tests reviewed *source* only. It never opens the live Root ledger or
turns a historical ChatGPT emergency exception into a signed Teams approval.
"""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tools import owner_objective_current_install as host
from tools import owner_objective_current_install_plan as plan


@pytest.fixture
def emergency(tmp_path, monkeypatch):
    ledger = tmp_path / "original-native-ledger"
    root = tmp_path / "emergency"
    ledger.mkdir()
    root.mkdir(mode=0o700)
    monkeypatch.setattr(plan, "LEDGER", ledger)
    monkeypatch.setattr(host, "ROOT_EMERGENCY_LINEAGE", root)
    monkeypatch.setattr(host, "root_dir", lambda _: None)
    reads = []

    def local_read(path, uid, mode, **kwargs):
        path = Path(path)
        reads.append((path, uid, mode))
        if path.parent in (ledger, root):
            assert (uid, mode) == (0, 0o400)
        return path.read_bytes()

    monkeypatch.setattr(host, "read", local_read)
    before_source, after_source = "a" * 40, "b" * 40
    targets = {plan.CONFIG, plan.REGISTRATION,
               plan.TRUSTED / "tools/owner_objective_root_worker.py"}
    original = {p: b"unchanged" + str(p).encode() for p in plan.REFRESH_TARGETS}
    original[plan.CONFIG] = plan.canonical({"source_sha": before_source})
    observed = dict(original)
    observed[plan.CONFIG] = plan.canonical({"source_sha": after_source})
    for p in targets - {plan.CONFIG}:
        observed[p] = b"emergency-after" + str(p).encode()

    scope = {
        "action": plan.REFRESH_ACTION, "source_sha": before_source,
        "files": [
            {"path": str(p), "after_sha256": plan.hash_bytes(raw)}
            for p, raw in original.items()
        ],
    }
    key = plan.hash_bytes(plan.canonical(scope))
    native_intent = {
        "scope": scope, "scope_sha256": key, "owner_oid": plan.OWNER_OID,
        "authority_kind": "verified_original_teams_plan",
        "teams_claim": {
            "approval_id": "planapproval-objective-" + "1" * 32,
            "plan_fingerprint": "2" * 64,
            "step_index": 0,
            "claim_id": "3" * 64,
            "owner_evidence_sha256": "4" * 64,
        },
    }
    native_result = {"scope_sha256": key, "status": "refresh_verified"}
    intent_file = ledger / (key + ".intent.json")
    result_file = ledger / (key + ".result.json")
    intent_file.write_bytes(plan.canonical(native_intent))
    result_file.write_bytes(plan.canonical(native_result))
    repair_intent = {
        "approval_channel": "authenticated ChatGPT Owner explicit one-time emergency exception",
        "created_at_utc": "2026-12-09T04:19:21+00:00",
        "kind": "owner_approved_one_time_out_of_band_root_recovery",
        "native_signed_receipt": False,
        "no_provider_mutation": True,
        "no_service_restart": True,
        "previous_source_sha": before_source,
        "source_sha": after_source,
        "targets": [
            {"path": str(p), "uid": 0, "mode": oct(plan.REFRESH_TARGETS[p][1]),
             "before_sha256": plan.hash_bytes(original[p]),
             "after_sha256": plan.hash_bytes(observed[p])}
            for p in sorted(targets)
        ],
    }
    repair_result = {
        "completed_at_utc": "2026-12-09T04:19:22+00:00",
        "native_signed_receipt": False,
        "rollback_preimages_retained": True,
        "source_sha": after_source,
        "status": "installed_and_native_verified",
    }
    (root / "intent.json").write_bytes(plan.canonical(repair_intent))
    (root / "result.json").write_bytes(plan.canonical(repair_result))
    return dict(root=root, ledger=ledger, key=key, observed=observed,
                original=original, intent=native_intent,
                repair_intent=repair_intent, repair_result=repair_result,
                native_intent_path=intent_file, native_result_path=result_file,
                reads=reads)


def write_repair(case, kind, body):
    (case["root"] / (kind + ".json")).write_bytes(plan.canonical(body))


def test_exact_signed_native_parent_plus_unsigned_emergency_is_only_a_readback(emergency):
    case = emergency
    h = host.RefreshHost(plan, "c" * 40, "c" * 40)
    with pytest.raises(PermissionError, match="REFRESH_EXACT_PREDECESSOR"):
        h.predecessor(case["observed"])
    assert h.predecessor(case["observed"], allow_emergency=True) == case["key"]
    expected = {
        str(case["root"] / (n + ".json")): plan.hash_bytes(
            (case["root"] / (n + ".json")).read_bytes())
        for n in ("intent", "result")
    }
    assert h._verified_emergency_lineage_hashes == expected
    assert all(read[1:] == (0, 0o400) for read in case["reads"])
    assert case["repair_intent"]["native_signed_receipt"] is False
    assert case["repair_result"]["native_signed_receipt"] is False


@pytest.mark.parametrize("bad", [
    "wrong_kind", "wrong_channel", "signed_claim_faked", "service_restart",
    "provider_mutation", "wrong_source", "wrong_parent", "missing_target",
    "extra_target", "wrong_mode", "wrong_before", "wrong_after",
    "missing_rollback", "bad_status", "bad_result_source", "time_reversed",
    "unrelated_protected_file", "native_unsigned", "native_bad_result",
    "native_bad_scope", "native_missing_result", "native_duplicate",
    "native_bad_reference",
])
def test_bad_or_fabricated_recovery_cannot_create_a_predecessor(emergency, bad):
    case = emergency
    intent, outcome = deepcopy(case["repair_intent"]), deepcopy(case["repair_result"])
    if bad == "wrong_kind":
        intent["kind"] = "operator_override"
    elif bad == "wrong_channel":
        intent["approval_channel"] = "unspecified"
    elif bad == "signed_claim_faked":
        intent["native_signed_receipt"] = True
    elif bad == "service_restart":
        intent["no_service_restart"] = False
    elif bad == "provider_mutation":
        intent["no_provider_mutation"] = False
    elif bad == "wrong_source":
        intent["source_sha"] = "c" * 40
    elif bad == "wrong_parent":
        intent["previous_source_sha"] = "c" * 40
    elif bad == "missing_target":
        intent["targets"].pop()
    elif bad == "extra_target":
        intent["targets"].append(dict(intent["targets"][0]))
    elif bad == "wrong_mode":
        intent["targets"][0]["mode"] = "0o777"
    elif bad == "wrong_before":
        intent["targets"][0]["before_sha256"] = "f" * 64
    elif bad == "wrong_after":
        intent["targets"][0]["after_sha256"] = "f" * 64
    elif bad == "missing_rollback":
        outcome["rollback_preimages_retained"] = False
    elif bad == "bad_status":
        outcome["status"] = "running"
    elif bad == "bad_result_source":
        outcome["source_sha"] = "c" * 40
    elif bad == "time_reversed":
        outcome["completed_at_utc"] = "2026-12-09T04:19:00+00:00"
    elif bad == "unrelated_protected_file":
        other = next(p for p in case["observed"]
                     if p not in {plan.CONFIG, plan.REGISTRATION,
                         plan.TRUSTED / "tools/owner_objective_root_worker.py"})
        case["observed"][other] = b"foreign"
    elif bad.startswith("native_"):
        row = deepcopy(case["intent"])
        if bad == "native_unsigned":
            row["authority_kind"] = "unverified"
        elif bad == "native_bad_reference":
            row["teams_claim"] = {"original": "not_a_valid_signed_reference"}
        elif bad == "native_bad_scope":
            row["scope_sha256"] = "f" * 64
        elif bad == "native_duplicate":
            row["scope"]["reviewed_sha"] = "a" * 40
            new_key = plan.hash_bytes(plan.canonical(row["scope"]))
            row["scope_sha256"] = new_key
            (case["ledger"] / (new_key + ".intent.json")).write_bytes(plan.canonical(row))
            (case["ledger"] / (new_key + ".result.json")).write_bytes(
                plan.canonical({"scope_sha256": new_key, "status": "refresh_verified"}))
        elif bad == "native_bad_result":
            case["native_result_path"].write_bytes(
                plan.canonical({"scope_sha256": case["key"], "status": "unauthorized"}))
        elif bad == "native_missing_result":
            case["native_result_path"].unlink()
        if bad in ("native_unsigned", "native_bad_scope", "native_bad_reference"):
            case["native_intent_path"].write_bytes(plan.canonical(row))
    write_repair(case, "intent", intent)
    write_repair(case, "result", outcome)
    with pytest.raises((PermissionError, FileNotFoundError, KeyError, ValueError)):
        host.RefreshHost(plan, "c" * 40, "c" * 40).predecessor(
            case["observed"], allow_emergency=True)


def test_no_emergency_bypass_if_normal_native_predecessor_matches(emergency):
    case = emergency
    case["observed"] = dict(case["original"])
    h = host.RefreshHost(plan, "c" * 40, "c" * 40)
    assert h.predecessor(case["observed"], allow_emergency=True) == case["key"]
    assert h._verified_emergency_lineage_hashes == {}



def test_signed_plan_preserves_and_rechecks_both_emergency_file_hashes(emergency):
    from types import SimpleNamespace
    case = emergency
    h = host.RefreshHost(plan, "c" * 40, "c" * 40)
    assert h.predecessor(case["observed"], allow_emergency=True) == case["key"]
    bound = SimpleNamespace(evidence={
        "enrollment_records": {},
        "prior_initial_results": {},
        "unchanged_files": h._verified_emergency_lineage_hashes,
        "freeze_sha256": "f" * 64,
    })
    only_read = SimpleNamespace(p=plan, _freeze=lambda *, retained: "f" * 64,
                                _owner=lambda _: None)
    host.InitialAnchorHost._protected(only_read, bound)
    assert len(bound.evidence["unchanged_files"]) == 2
    path = case["root"] / "result.json"
    path.write_bytes(b"tampered")
    with pytest.raises(PermissionError, match="INITIAL_PROTECTED_AUTHORITY_CHANGED"):
        host.InitialAnchorHost._protected(only_read, bound)


@pytest.fixture
def policy_change(emergency, monkeypatch):
    from types import SimpleNamespace
    case = emergency
    old, new = plan.hash_bytes(b"prior"), plan.hash_bytes(b"current")
    policy = case["root"] / "policy.json"
    policy.write_bytes(b"current")
    monkeypatch.setattr(plan, "APPROVAL_POLICY", policy)
    # Separate policy from the fixture's protected ledger reader.
    reader = host.read
    def local(path, uid, mode, **kw):
        if path == policy:
            assert (uid, mode) == (1000, 0o600)
            return policy.read_bytes()
        return reader(path, uid, mode, **kw)
    monkeypatch.setattr(host, "read", local)
    before, after = {"policy": old}, {"policy": new}
    for path in (plan.CONFIG, plan.REGISTRATION):
        data = dict(source_sha="b"*40, policy_digest=old, enabled=True, name=path.name)
        before[path.name] = plan.hash_bytes(plan.canonical(data))
        data["policy_digest"] = new
        case["observed"][path] = plan.canonical(data)
        after[path.name] = plan.hash_bytes(case["observed"][path])
        target = next(t for t in case["repair_intent"]["targets"] if t["path"] == str(path))
        target["after_sha256"] = before[path.name]
    write_repair(case, "intent", case["repair_intent"])
    folder = case["root"].parent / "audit"
    folder.mkdir(mode=0o700)
    path = folder / "release-test-administrator-led.json"
    monkeypatch.setattr(host, "ADMIN_AUDIT", path)
    monkeypatch.setattr(host, "ADMIN_MESSAGE_SHA256", plan.hash_bytes(b"test-message"))
    lstat = Path.lstat
    def metadata(f):
        if f == folder:
            return SimpleNamespace(st_mode=0o40700, st_uid=0, st_gid=0)
        return lstat(f)
    monkeypatch.setattr(Path, "lstat", metadata)
    audit = dict(release_id="release-test", packet_sha256=host.ADMIN_PACKET_SHA256,
                 owner_entra_id=plan.OWNER_OID, owner_message_id="test-message",
                 native_eligibility_not_claimed=True, native_approval_registration_verified=True,
                 status="deployed_pending_provider_write_canary",
                 original_policy_hashes=before, replacement_policy_hashes=after)
    def seal():
        path.write_bytes(plan.canonical(audit))
        path.chmod(0o600)
        monkeypatch.setattr(host, "ADMIN_AUDIT_SHA256", plan.hash_bytes(path.read_bytes()))
    seal()
    return case, audit, path, seal


def test_policy_transition_is_history_only_and_rechecked(policy_change):
    from types import SimpleNamespace
    case, _, path, _ = policy_change
    h = host.RefreshHost(plan, "c"*40, "c"*40)
    with pytest.raises(PermissionError, match="REFRESH_EXACT_PREDECESSOR"):
        h.predecessor(case["observed"])
    assert h.predecessor(case["observed"], allow_emergency=True) == case["key"]
    hashes = h._verified_emergency_lineage_hashes
    assert hashes[str(path)] == host.ADMIN_AUDIT_SHA256 and len(hashes) == 3
    bound = SimpleNamespace(evidence=dict(enrollment_records={}, prior_initial_results={},
                                         unchanged_files=hashes, freeze_sha256="f"*64))
    probe = SimpleNamespace(p=plan, _freeze=lambda *, retained: "f"*64, _owner=lambda _: None)
    host.InitialAnchorHost._protected(probe, bound)
    path.write_bytes(b"changed")
    with pytest.raises(PermissionError, match="ADMIN_AUDIT_PIN"):
        host.InitialAnchorHost._protected(probe, bound)


@pytest.mark.parametrize("fault", [
    "missing", "mode", "tamper", "worker", "policy", "extra_change", "old", "new", "parent",
    "owner_entra_id", "owner_message_id", "packet_sha256", "release_id", "status",
    "native_eligibility_not_claimed", "native_approval_registration_verified",
])
def test_policy_history_rejects_changed_evidence(policy_change, fault):
    case, audit, path, seal = policy_change
    if fault == "missing":
        path.unlink()
    elif fault == "mode":
        path.chmod(0o644)
    elif fault == "tamper":
        path.write_bytes(b"changed")
    elif fault == "worker":
        case["observed"][plan.TRUSTED / "tools/owner_objective_root_worker.py"] += b"!"
    elif fault == "policy":
        plan.APPROVAL_POLICY.write_bytes(b"changed")
    elif fault == "parent":
        case["native_result_path"].unlink()
    else:
        if fault == "extra_change":
            changed = case["observed"][plan.CONFIG].replace(b"true", b"false")
            case["observed"][plan.CONFIG] = changed
            audit["replacement_policy_hashes"][plan.CONFIG.name] = plan.hash_bytes(changed)
        elif fault in ("old", "new"):
            key = "original_policy_hashes" if fault == "old" else "replacement_policy_hashes"
            audit[key][plan.REGISTRATION.name] = "0"*64
        else:
            audit[fault] = "different" if isinstance(audit[fault], str) else False
        seal()
    with pytest.raises((PermissionError, FileNotFoundError)):
        host.RefreshHost(plan, "c"*40, "c"*40).predecessor(case["observed"], allow_emergency=True)

def test_initial_history_scope():
    assert host._NATIVE_MATCH in host.REFRESH_PROBE
    assert "verify_component_history" not in host.REFRESH_PROBE
    for probe in (host.INITIAL_READONLY_NATIVE_PROBE, host.INITIAL_PROTECTED_NATIVE_PROBE):
        compile(probe, "<probe>", "exec")
        assert probe.startswith(host._INITIAL_HISTORY)
        assert probe.count(": verify_component_history()") == 1


@pytest.mark.parametrize("fault", [
    None, "directory", "journal", "missing", "changed", "previous", "prior", "live", "pin",
])
def test_initial_component_history(fault):
    import hashlib
    import re
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    encode, digest = plan.canonical, plan.hash_bytes
    folder = MagicMock()
    folder.resolve.return_value = folder
    folder.lstat.return_value = SimpleNamespace(st_mode=0o40755 if fault == "directory" else 0o40700,
                                               st_uid=0, st_gid=0)
    folder.__truediv__.side_effect = str
    journal = {"outcome": "production_components_verified"}
    files = {"journal": encode(journal)}
    states = [{"release_id": rid, "manifest_sha256": digest(rid.encode())}
              for rid in ("native", "release-53dc118dd77b76ac", "release-d81b7d2c66974408",
                          "release-449ddb77c7ff9521")]
    rows = []
    for i, state in enumerate(states[1:], 1):
        rid = state["release_id"]
        previous = digest(encode(states[i-1]))
        packet = digest(str(i).encode())
        record = dict(state, native_eligibility_not_claimed=True)
        if i == 1:
            record.update(previous_release_id="native", previous_readback_sha256=previous,
                          root_component_readback_sha256=digest(encode(state)),
                          owner_message_id=i, packet_sha256=packet)
        else:
            if i == 2 and fault == "previous":
                previous = "wrong"
            record.update(original_readback_sha256=previous, review_packet_sha256=packet,
                          owner_teams_message_id=i)
            if i == 3:
                record.update(original_component_readback=states[1 if fault == "prior" else 2],
                              new_readback_sha256=digest(encode(state)))
        name = rid + "-administrator-led.json"
        files[name] = encode(record)
        rows.append([rid, digest(files[name]), packet, str(i), previous, state["manifest_sha256"]])
        if i == 2 and fault == "missing":
            del files[name]
        if i == 2 and fault == "changed":
            files[name] += b" "
    live = encode(states[-1])
    proof = ["native", digest(files["journal"]), rows, digest(live)]
    if fault == "journal":
        files["journal"] += b" "
    if fault == "live":
        live += b" "

    def read(path, mode, maximum):
        assert mode == 0o600
        return files[path]

    scope = dict(hashlib=hashlib, json=json, Path=lambda _: folder, w=SimpleNamespace(root_read=read),
                 l=SimpleNamespace(readback=SimpleNamespace(READBACK="live", _root_read=lambda _: live)),
                 journal="journal", j=journal, m=states[0], effective=states[-1])
    source = host._INITIAL_HISTORY
    if fault != "pin":
        source = re.sub(r"== '[0-9a-f]{64}'", "== '" + digest(encode(proof)) + "'", source)
    exec(source, scope)
    if fault is None:
        scope["verify_component_history"]()
    else:
        with pytest.raises(KeyError if fault == "missing" else PermissionError):
            scope["verify_component_history"]()
