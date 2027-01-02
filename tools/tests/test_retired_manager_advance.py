"""Bounded, immutable successor-chain contract for the existing Root manager."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import pytest

from tools import pmv4_e_engineering_manager_guard as guard
from tools import pmv4_e_engineering_manager_install as native


def blob(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return sha256(value if isinstance(value, bytes) else blob(value)).hexdigest()


def accepted_fixture():
    parent = {"candidate_sha": "a" * 40, "artifact_sha256": {
        "release_manager_host_runner.py": digest(b"retired runner"),
        "pmv4_e_engineering_manager_client.py": digest(b"retired client"),
    }}
    raw = blob(parent)
    first = {
        "schema_version": "1.0", "action": guard.MANAGER_REFRESH_ACTION,
        "state": "accepted", "candidate_sha": "1" * 40,
        "retirement_candidate_sha": parent["candidate_sha"],
        "retirement_receipt_sha256": digest(raw),
        "scope_sha256": "b" * 64, "approval_sha256": "c" * 64,
        "guard_sha256": digest(b"first guard"),
        "runner_sha256": digest(b"first runner"),
        "previous_runner_sha256": parent["artifact_sha256"]["release_manager_host_runner.py"],
        "client_sha256": digest(b"first client"),
        "previous_client_sha256": parent["artifact_sha256"]["pmv4_e_engineering_manager_client.py"],
        "owner_oid": "d71192cf-87e3-40ac-b8a5-9006c8126644",
        "accepted_at": "2026-12-01T00:00:00+00:00",
        "rollback_authorized": True, "provider_writes": False,
        "production_authority": False,
    }
    second = {
        **first, "schema_version": "2.0", "candidate_sha": "2" * 40,
        "predecessor_candidate_sha": first["candidate_sha"],
        "predecessor_receipt_sha256": digest(first),
        "previous_runner_sha256": first["runner_sha256"],
        "previous_client_sha256": first["client_sha256"],
        "runner_sha256": digest(b"second runner"),
        "client_sha256": digest(b"second client"),
        "guard_sha256": digest(b"second guard"),
    }
    third = {
        **second, "candidate_sha": "3" * 40,
        "predecessor_candidate_sha": second["candidate_sha"],
        "predecessor_receipt_sha256": digest(second),
        "previous_runner_sha256": second["runner_sha256"],
        "previous_client_sha256": second["client_sha256"],
        "runner_sha256": digest(b"third runner"),
        "client_sha256": digest(b"third client"),
        "guard_sha256": digest(b"third guard"),
    }
    return parent, raw, first, second, third


def read_chain(tmp_path, monkeypatch, entries):
    parent, raw, first, second, third = accepted_fixture()
    initial = tmp_path / "accepted.json"
    directory = tmp_path / "advances"
    initial.write_bytes(blob(first))
    if entries is not None:
        directory.mkdir()
        for name, value in entries.items():
            (directory / (name + ".json")).write_bytes(blob(value))
    monkeypatch.setattr(guard, "MANAGER_REFRESH", initial)
    monkeypatch.setattr(guard, "MANAGER_ADVANCES", directory)
    monkeypatch.setattr(guard, "read", lambda path, uid, mode=None: Path(path).read_bytes())
    monkeypatch.setattr(guard, "root_directory", lambda path: None)
    return guard.accepted_manager_refresh(parent, raw)


def test_first_immutable_accepted_receipt_stays_usable(monkeypatch, tmp_path):
    assert read_chain(tmp_path, monkeypatch, None)["candidate_sha"] == "1" * 40


def test_multiple_independently_accepted_successors_are_linear(monkeypatch, tmp_path):
    _, _, _, second, third = accepted_fixture()
    assert read_chain(tmp_path, monkeypatch,
        {third["candidate_sha"]: third, second["candidate_sha"]: second}) == third


@pytest.mark.parametrize("fault", ["bad_predecessor", "fork", "gap", "authority", "wrong_hash", "future", "wrong_path"])
def test_unsafe_or_ambiguous_successor_chain_fails_closed(tmp_path, monkeypatch, fault):
    _, _, first, second, third = accepted_fixture()
    entries = {second["candidate_sha"]: second}
    if fault == "bad_predecessor":
        entries = {second["candidate_sha"]: dict(second, predecessor_receipt_sha256="f"*64)}
    elif fault == "fork":
        other = dict(second, candidate_sha="4"*40, runner_sha256=digest(b"other runner"), client_sha256=digest(b"other client"))
        entries[other["candidate_sha"]] = other
    elif fault == "gap":
        entries = {third["candidate_sha"]: third}
    elif fault == "authority":
        entries = {second["candidate_sha"]: dict(second, production_authority=True)}
    elif fault == "wrong_hash":
        entries = {second["candidate_sha"]: dict(second, previous_runner_sha256="e"*64)}
    elif fault == "future":
        entries = {second["candidate_sha"]: dict(second, accepted_at="2999-01-01T00:00:00+00:00")}
    elif fault == "wrong_path":
        entries = {"9"*40: second}
    with pytest.raises((PermissionError, ValueError, KeyError)):
        read_chain(tmp_path, monkeypatch, entries)


def test_receipt_validation_denies_mismatched_prior_and_noop_advance():
    parent, raw, first, second, _ = accepted_fixture()
    assert guard.validate_manager_advance(second, first, blob(first), parent, raw) == second
    # Either controller or its routing client can advance independently.
    assert guard.validate_manager_advance(
        dict(second, runner_sha256=first["runner_sha256"]),
        first, blob(first), parent, raw)["candidate_sha"] == second["candidate_sha"]
    assert guard.validate_manager_advance(
        dict(second, client_sha256=first["client_sha256"]),
        first, blob(first), parent, raw)["candidate_sha"] == second["candidate_sha"]
    for change in (dict(second, predecessor_candidate_sha="9"*40),
                   dict(second, runner_sha256=first["runner_sha256"],
                        client_sha256=first["client_sha256"])):
        with pytest.raises(PermissionError):
            guard.validate_manager_advance(change, first, blob(first), parent, raw)


def test_controller_only_advance_has_exact_new_pins_without_routing_change():
    parent, raw, first, second, _ = accepted_fixture()
    unchanged = dict(second,
        runner_sha256=first["runner_sha256"],
        client_sha256=first["client_sha256"],
        advance_kind="pinned_controller_only",
        previous_host_sha256="a"*64,
        host_sha256="b"*64,
        previous_coordinator_sha256="c"*64,
        coordinator_sha256="d"*64)
    assert guard.validate_manager_advance(unchanged, first, blob(first), parent, raw) == unchanged
    coordinator_only = dict(unchanged, host_sha256=unchanged["previous_host_sha256"])
    assert guard.validate_manager_advance(
        coordinator_only, first, blob(first), parent, raw) == coordinator_only
    for mutation in ("same_coordinator", "both_unchanged", "bad_hash",
                     "remove_field", "arbitrary", "route_change"):
        altered = dict(unchanged)
        if mutation == "same_coordinator":
            altered["coordinator_sha256"] = altered["previous_coordinator_sha256"]
        if mutation == "both_unchanged":
            altered["host_sha256"] = altered["previous_host_sha256"]
            altered["coordinator_sha256"] = altered["previous_coordinator_sha256"]
        if mutation == "bad_hash":
            altered["coordinator_sha256"] = "0"
        if mutation == "remove_field":
            del altered["previous_host_sha256"]
        if mutation == "arbitrary":
            altered["provider_writes"] = True
        if mutation == "route_change":
            altered["client_sha256"] = "1"*64
        with pytest.raises(PermissionError, match="RETIRED_MANAGER_ADVANCE_SCOPE"):
            guard.validate_manager_advance(altered, first, blob(first), parent, raw)


def test_legacy_advance_receipt_schema_is_not_extended():
    parent, raw, first, second, _ = accepted_fixture()
    assert guard.validate_manager_advance(second, first, blob(first), parent, raw) == second
    for mutation in ("kind", "foreign_pin"):
        altered=dict(second)
        if mutation == "kind":
            altered["advance_kind"] = "pinned_controller_only"
        else:
            altered["host_sha256"] = "b"*64
        with pytest.raises(PermissionError, match="RETIRED_MANAGER_ADVANCE_SCOPE"):
            guard.validate_manager_advance(altered, first, blob(first), parent, raw)


def test_native_successor_reuses_original_transaction_surface():
    obj = native.RetiredManagerAdvance("8"*40, {}, {}, {
        "tools/pmv4_e_engineering_manager_guard.py": Path(
            native.__file__).with_name("pmv4_e_engineering_manager_guard.py").read_bytes()})
    assert obj.receipt_path == native.MANAGER_ADVANCES / ("8"*40+".json")
    assert obj.directory == native.STATE / ("refresh-"+"8"*40)
    assert obj.LISTENERS == native.RetiredManagerRefresh.LISTENERS
    original = native.RetiredManagerRefresh("8"*40, {}, {}, {
        "tools/pmv4_e_engineering_manager_guard.py":Path(native.__file__).with_name(
            "pmv4_e_engineering_manager_guard.py").read_bytes()})
    assert set(original.targets()) < set(obj.targets())
    assert set(obj.targets()) - set(original.targets()) == {
        native.COORDINATED_NORMAL_OWNER_PROOF, native.NATIVE_NORMAL_OWNER_PROOF,
        native.NATIVE_RELEASE_HOST_RECONCILER, native.COORDINATED_NATIVE_DISPATCH,
        native.COORDINATED_COORDINATOR}


def test_native_advance_preflight_reuses_exact_accepted_scope(monkeypatch):
    from test_retired_manager_refresh import fixture as first_fixture
    initial, snapshots, records, owner = first_fixture(monkeypatch)
    obj = native.RetiredManagerAdvance.__new__(native.RetiredManagerAdvance)
    obj.__dict__.update(initial.__dict__)
    obj.receipt_path = native.MANAGER_ADVANCES / (obj.candidate + ".json")
    old_guard = records[native.ROOT / "manager_guard.py"]
    old_runner = snapshots[native.LIB / "release_manager_host_runner.py"][0]
    old_client = snapshots[native.LIB / native.CLIENT][0]
    first = {
        "schema_version": "1.0", "action": guard.MANAGER_REFRESH_ACTION,
        "state": "accepted", "candidate_sha": "1"*40,
        "guard_sha256": digest(old_guard),
        "runner_sha256": digest(old_runner),
        "client_sha256": digest(old_client),
    }
    records[native.RETIRED_MANAGER_REFRESH] = blob(first)
    historical = native.ROOT / "releases" / first["candidate_sha"] / "tools"
    records[historical / "release_manager_host_runner.py"] = old_runner
    records[historical / native.CLIENT] = old_client
    proof_before = b"previous signed kernel proof"
    dispatch_before = b"previous root coordinated dispatcher"
    coordinator_before = b"previous pinned root coordinated controller"
    snapshots[native.COORDINATED_COORDINATOR] = native.image(
        coordinator_before, 0, 0o444)
    obj.code["tools/scoped_backport_coordinated.py"] = b"reviewed exact bounded observe root coordinator"
    snapshots[native.COORDINATED_NORMAL_OWNER_PROOF] = native.image(
        proof_before, 0, 0o444)
    snapshots[native.NATIVE_NORMAL_OWNER_PROOF] = native.image(
        proof_before, 0, 0o644)
    snapshots[native.NATIVE_RELEASE_HOST_RECONCILER] = native.image(
        b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' +
        digest(proof_before).encode() + b'"', 0, 0o755)
    snapshots[native.COORDINATED_NATIVE_DISPATCH] = native.image(
        dispatch_before, 0, 0o444)
    obj.code["implementation/kernel/signed_owner_release_v2.py"] = b"new safe shared policy"
    obj.code["tools/scoped_backport_coordinated_root.py"] = b"new root dispatch"
    obj.code["tools/release_manager_host_runner.py"] += (
        b'NATIVE_NORMAL_OWNER_PROOF_SHA256 = "' +
        digest(obj.code["implementation/kernel/signed_owner_release_v2.py"]).encode() + b'"')
    obj.code["tools/release_host_reconcile_worker.py"] = (
        b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' +
        digest(obj.code["implementation/kernel/signed_owner_release_v2.py"]).encode() + b'"')
    obj.code["tools/install_release_host_reconciler.py"] = (
        b'NORMAL_VERIFIER_SHA256 = "' +
        digest(obj.code["implementation/kernel/signed_owner_release_v2.py"]).encode() + b'"')
    prior_policy = json.loads(snapshots[native.COORDINATED_POLICY][0])
    prior_policy["file_sha256"]["normal_owner_proof"] = digest(proof_before)
    prior_policy["file_sha256"]["dispatch"] = digest(dispatch_before)
    prior_policy["file_sha256"]["coordinator"] = digest(coordinator_before)
    snapshots[native.COORDINATED_POLICY] = native.image(blob(prior_policy), 0, 0o600)
    obj.g["accepted_manager_refresh"] = lambda *args: first
    obj.g["validate_manager_advance"] = guard.validate_manager_advance
    obj.manager_proof = lambda: {
        "status": "verified_system_manager", "engineering_retired": True,
        "operational_ready": True, "system_timers": [native.TIMERS[1]],
        "production_authority": False,
        "candidate_sha": "c"*40, "controller_successor_sha": first["candidate_sha"],
        "artifact_sources": {
            "release_manager_host_runner.py": {"sha256": digest(old_runner)},
            native.CLIENT: {"sha256": digest(old_client)},
            "jason_self_heal_watchdog.py": {"sha256": "e"*64},
        },
    }
    scope = obj.inspect_refresh()
    assert scope["predecessor_candidate_sha"] == first["candidate_sha"]
    assert scope["predecessor_receipt_sha256"] == digest(blob(first))
    assert scope["production_authority"] is False
    assert scope["provider_writes"] is False
    assert str(obj.receipt_path) in scope["installation_targets"]
    assert str(native.COORDINATED_COORDINATOR) in scope["installation_targets"]
    assert scope["new_coordinator_sha256"] == digest(obj.code["tools/scoped_backport_coordinated.py"])
    old_coordinator = snapshots[native.COORDINATED_COORDINATOR]
    assert scope["before"][str(native.COORDINATED_COORDINATOR)] != scope["after"][str(native.COORDINATED_COORDINATOR)]
    # A foreign coordinator cannot be silently sealed into a new Root receipt.
    snapshots[native.COORDINATED_COORDINATOR] = native.image(
        b"foreign root coordinator", 0, 0o444)
    with pytest.raises(PermissionError, match="PINNED_CLOSURE_DRIFT:coordinator"):
        obj.inspect_refresh()
    snapshots[native.COORDINATED_COORDINATOR] = old_coordinator
    obj.approval_bytes = b"original validated owner approval"
    row = json.loads(obj.receipt_from_approval(
        "2026-12-01T00:00:00+00:00", owner, digest(scope)))
    assert row["schema_version"] == "2.0"
    assert row["predecessor_receipt_sha256"] == scope["predecessor_receipt_sha256"]
    assert row["previous_runner_sha256"] == digest(old_runner)
    assert row["runner_sha256"] == digest(obj.code["tools/release_manager_host_runner.py"])
    # Subsequent controller-only updates must not replace unchanged Root
    # proof files, dispatcher, or host reconciliation worker.
    current_proof = obj.code["implementation/kernel/signed_owner_release_v2.py"]
    obj.code["implementation/kernel/signed_owner_release_v2.py"] = proof_before
    obj.code["tools/scoped_backport_coordinated_root.py"] = dispatch_before
    obj.code["tools/release_host_reconcile_worker.py"] = (
        b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' + digest(proof_before).encode() + b'"')
    obj.code["tools/install_release_host_reconciler.py"] = (
        b'NORMAL_VERIFIER_SHA256 = "' + digest(proof_before).encode() + b'"')
    obj.code["tools/release_manager_host_runner.py"] = obj.code[
        "tools/release_manager_host_runner.py"].replace(
            digest(current_proof).encode(), digest(proof_before).encode())
    later = obj.inspect_refresh()
    for path in (native.COORDINATED_NORMAL_OWNER_PROOF,
                 native.NATIVE_NORMAL_OWNER_PROOF,
                 native.NATIVE_RELEASE_HOST_RECONCILER,
                 native.COORDINATED_NATIVE_DISPATCH):
        assert later["before"][str(path)] == later["after"][str(path)]
    assert later["before"][str(native.LIB/"release_manager_host_runner.py")] !=            later["after"][str(native.LIB/"release_manager_host_runner.py")]

    # Rehearse a host+coordinator-only advance in this existing native
    # transaction: the accepted release runner and client are byte-identical
    # to source. The signed receipt must bind the independent controller pins.
    old_runner = obj.code["tools/release_manager_host_runner.py"]
    old_client = obj.code["tools/" + native.CLIENT]
    snapshots[native.LIB / "release_manager_host_runner.py"] = native.image(
        old_runner, 1000, 0o755)
    snapshots[native.LIB / native.CLIENT] = native.image(old_client, 1000, 0o600)
    records[historical / "release_manager_host_runner.py"] = old_runner
    records[historical / native.CLIENT] = old_client
    first["runner_sha256"] = digest(old_runner)
    first["client_sha256"] = digest(old_client)
    records[native.RETIRED_MANAGER_REFRESH] = blob(first)
    mail_scope = obj.inspect_refresh()
    assert mail_scope["advance_kind"] == "pinned_controller_only"
    assert mail_scope["old_runner_sha256"] == mail_scope["new_runner_sha256"]
    assert mail_scope["old_client_sha256"] == mail_scope["new_client_sha256"]
    for path in (native.LIB / "release_manager_host_runner.py",
                 native.LIB / native.CLIENT,
                 native.COORDINATED_NORMAL_OWNER_PROOF,
                 native.COORDINATED_NATIVE_DISPATCH,
                 native.NATIVE_RELEASE_HOST_RECONCILER):
        assert mail_scope["before"][str(path)] == mail_scope["after"][str(path)]
    obj.approval_bytes = b"exact signed controller-only owner approval"
    receipt = json.loads(obj.receipt_from_approval(
        "2026-12-07T00:00:00+00:00", owner, digest(mail_scope)))
    assert receipt["advance_kind"] == "pinned_controller_only"
    assert receipt["host_sha256"] == mail_scope["new_host_sha256"]
    assert receipt["coordinator_sha256"] == mail_scope["new_coordinator_sha256"]
    assert receipt["previous_host_sha256"] == mail_scope["old_host_sha256"]
    assert receipt["previous_coordinator_sha256"] == mail_scope["old_coordinator_sha256"]
    old_reviewed_coordinator = obj.code["tools/scoped_backport_coordinated.py"]
    obj.code["tools/scoped_backport_coordinated.py"] = coordinator_before
    with pytest.raises(PermissionError, match="RETIRED_MANAGER_CONTROLLER_ONLY_SCOPE"):
        obj.inspect_refresh()
    obj.code["tools/scoped_backport_coordinated.py"] = old_reviewed_coordinator
    old_reviewed_host = obj.code["tools/scoped_backport_coordinated_host.py"]
    obj.code["tools/scoped_backport_coordinated_host.py"] = snapshots[native.COORDINATED_HOST][0]
    coordinator_only_scope = obj.inspect_refresh()
    assert coordinator_only_scope["advance_kind"] == "pinned_controller_only"
    assert (coordinator_only_scope["old_host_sha256"]
            == coordinator_only_scope["new_host_sha256"])
    assert (coordinator_only_scope["old_coordinator_sha256"]
            != coordinator_only_scope["new_coordinator_sha256"])
    obj.code["tools/scoped_backport_coordinated.py"] = coordinator_before
    with pytest.raises(PermissionError, match="RETIRED_MANAGER_CONTROLLER_ONLY_SCOPE"):
        obj.inspect_refresh()
    obj.code["tools/scoped_backport_coordinated.py"] = old_reviewed_coordinator
    obj.code["tools/scoped_backport_coordinated_host.py"] = old_reviewed_host

    # The actual Jason Root reconciler still uses only the legacy v1 proof;
    # no unrelated Root worker bytes may be replaced or v2 pin injected.
    legacy_root_worker = (
        b'ROOT_OWNER_PROOF_VERIFIER = Path("/usr/local/lib/jason/owner_signed_release.py")\n'
    )
    snapshots[native.NATIVE_RELEASE_HOST_RECONCILER] = native.image(
        legacy_root_worker, 0, 0o755)
    legacy_scope = obj.inspect_refresh()
    target = str(native.NATIVE_RELEASE_HOST_RECONCILER)
    assert legacy_scope["before"][target] == legacy_scope["after"][target]

    # A real v2 consumer without its expected verifier pin remains denied.
    snapshots[native.NATIVE_RELEASE_HOST_RECONCILER] = native.image(
        legacy_root_worker + b'from owner_signed_release_v2.py import unsafe\n',
        0, 0o755)
    with pytest.raises(PermissionError, match="ROOT_RECONCILER_FOREIGN_PIN"):
        obj.inspect_refresh()
    # An incorrect v2 pin is also denied rather than treated as legacy.
    snapshots[native.NATIVE_RELEASE_HOST_RECONCILER] = native.image(
        legacy_root_worker + b'ROOT_OWNER_PROOF_SUCCESSOR_SHA256 = "' + b'0'*64 + b'"\n',
        0, 0o755)
    with pytest.raises(PermissionError, match="ROOT_RECONCILER_FOREIGN_PIN"):
        obj.inspect_refresh()


def test_independent_root_host_accepts_only_linear_approved_advance(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tools import scoped_backport_coordinated_host as host
    old = "a"*40
    retired = "c"*40
    first = "1"*40
    second = "2"*40
    old_watchdog = b"unchanged watchdog"
    old_worker = b"unchanged worker"
    legacy = {"candidate_sha":old,"artifact_sha256":{
        "jason_self_heal_watchdog.py":digest(old_watchdog)}}
    raw_legacy = blob(legacy)
    retirement = {"action":"RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG",
        "state":"accepted","candidate_sha":retired,
        "predecessor_candidate_sha":old,
        "predecessor_receipt_sha256":digest(raw_legacy),
        "artifact_sha256":{
            "jason_self_heal_watchdog.py":digest(old_watchdog),
            "owner_approved_development_worker.py":digest(old_worker),
            "release_manager_host_runner.py":digest(b"original runner"),
        },"guard_sha256":digest(b"original guard")}
    raw_retired = blob(retirement)
    refresh = {"schema_version":"1.0",
        "action":"MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER",
        "state":"accepted","candidate_sha":first,
        "retirement_candidate_sha":retired,
        "retirement_receipt_sha256":digest(raw_retired),
        "previous_runner_sha256":digest(b"original runner"),
        "runner_sha256":digest(b"first runner"),
        "client_sha256":digest(b"first client"),
        "guard_sha256":digest(b"first guard"),
        "rollback_authorized":True,"provider_writes":False,
        "production_authority":False}
    raw_refresh = blob(refresh)
    next_guard = b"second signed guard"
    next_runner = b"second signed runner"
    advance = {"schema_version":"2.0","action":refresh["action"],
        "state":"accepted","candidate_sha":second,
        "predecessor_candidate_sha":first,
        "predecessor_receipt_sha256":digest(raw_refresh),
        "retirement_candidate_sha":retired,
        "retirement_receipt_sha256":digest(raw_retired),
        "scope_sha256":"f"*64,"approval_sha256":"e"*64,
        "guard_sha256":digest(next_guard),
        "runner_sha256":digest(next_runner),
        "previous_runner_sha256":refresh["runner_sha256"],
        "client_sha256":digest(b"second signed client"),
        "previous_client_sha256":refresh["client_sha256"],
        "owner_oid":"d71192cf-87e3-40ac-b8a5-9006c8126644",
        "accepted_at":"2026-12-01T00:00:00+00:00",
        "rollback_authorized":True,"provider_writes":False,
        "production_authority":False}
    manager_receipt=tmp_path/"manager.json"
    retirement_path=tmp_path/"retirement.json"
    advances=tmp_path/"release-manager-controller-advances"
    advances.mkdir()
    next_file=advances/(second+".json")
    next_file.write_bytes(blob(advance))
    monkeypatch.setattr(host,"MANAGER_RECEIPT",manager_receipt)
    monkeypatch.setattr(host,"MANAGER_RETIREMENT",retirement_path)
    custody=[]
    monkeypatch.setattr(host,"root_directory",
                        lambda path,*,mode=0o700:custody.append((path,mode)))
    refresh_path=manager_receipt.with_name("release-manager-controller-successor-accepted.json")
    saved=host.MANAGER_ROOT/"releases"/retired/"tools"
    legacy_root=host.MANAGER_ROOT/"releases"/old/"tools"
    data={manager_receipt:raw_legacy, retirement_path:raw_retired,
        refresh_path:raw_refresh, next_file:blob(advance),
        host.MANAGER_GUARD:next_guard,
        saved/"jason_self_heal_watchdog.py":old_watchdog,
        saved/"owner_approved_development_worker.py":old_worker,
        legacy_root/"jason_self_heal_watchdog.py":old_watchdog}
    monkeypatch.setattr(host,"trusted_bytes",lambda path,*a,**kw:data[path])
    status={"status":"verified_system_manager","candidate_sha":retired,
        "operational_ready":True,"production_authority":False,
        "engineering_retired":True,"system_timers":["jason-self-heal-watchdog.timer"],
        "controller_successor_sha":second,
        "artifact_sources":{
            "jason_self_heal_watchdog.py":{
                "source":str(saved/"jason_self_heal_watchdog.py"),
                "sha256":digest(old_watchdog)},
            "owner_approved_development_worker.py":{
                "source":str(saved/"owner_approved_development_worker.py"),
                "sha256":digest(old_worker)},
            "release_manager_host_runner.py":{"sha256":digest(next_runner)}}}
    monkeypatch.setattr(host,"run",lambda *a,**kw:SimpleNamespace(stdout=blob(status)))
    assert host.verified_manager_artifacts()["jason_self_heal_watchdog.py"][0] == \
        legacy_root/"jason_self_heal_watchdog.py"
    # Native controller installer creates this Root-owned immutable history
    # directory 0755. The Root verifier must enforce that same exact mode.
    assert (advances,0o755) in custody
    changed=dict(advance, predecessor_receipt_sha256="0"*64)
    data[next_file]=blob(changed)
    with pytest.raises(PermissionError):
        host.verified_manager_artifacts()

    # The Root advance installer and manager guard already accept this exact
    # signed controller-only receipt. The independent coordinated host must
    # accept the *same* immutable lineage, or its post-install Python proof
    # exits nonzero and rolls back the otherwise valid native transaction.
    pinned = dict(
        advance,
        runner_sha256=refresh["runner_sha256"],
        client_sha256=refresh["client_sha256"],
        advance_kind="pinned_controller_only",
        previous_host_sha256="a" * 64,
        host_sha256="b" * 64,
        previous_coordinator_sha256="c" * 64,
        coordinator_sha256="d" * 64,
    )
    status["artifact_sources"]["release_manager_host_runner.py"]["sha256"] = refresh["runner_sha256"]
    data[next_file] = blob(pinned)
    data[host.MANAGER_GUARD] = next_guard
    # Both independently pinned readers must agree on the SAME one-use
    # signed receipt; a future one-sided change must fail these regressions.
    assert guard.validate_manager_advance(
        pinned, refresh, raw_refresh, retirement, raw_retired
    ) == pinned
    assert host.verified_manager_artifacts()["jason_self_heal_watchdog.py"][0] == \
        legacy_root/"jason_self_heal_watchdog.py"

    # Exact coordinator-only maintenance is independently accepted, with
    # the unchanged host digest still bound to the signed historical receipt.
    coordinator_only = dict(pinned, host_sha256=pinned["previous_host_sha256"])
    data[next_file] = blob(coordinator_only)
    assert guard.validate_manager_advance(
        coordinator_only, refresh, raw_refresh, retirement, raw_retired
    ) == coordinator_only
    assert host.verified_manager_artifacts()["jason_self_heal_watchdog.py"][0] == \
        legacy_root/"jason_self_heal_watchdog.py"

    for mutation in (
        "unchanged_coordinator", "both_unchanged", "malformed_pin",
        "missing_pin", "foreign_key", "mixed_routing",
    ):
        tampered = dict(pinned)
        if mutation == "unchanged_coordinator":
            tampered["coordinator_sha256"] = tampered["previous_coordinator_sha256"]
        elif mutation == "both_unchanged":
            tampered["host_sha256"] = tampered["previous_host_sha256"]
            tampered["coordinator_sha256"] = tampered["previous_coordinator_sha256"]
        elif mutation == "malformed_pin":
            tampered["host_sha256"] = "bad"
        elif mutation == "missing_pin":
            del tampered["previous_coordinator_sha256"]
        elif mutation == "foreign_key":
            tampered["unreviewed_role"] = "Mail.Send"
        elif mutation == "mixed_routing":
            tampered["client_sha256"] = digest(b"unauthorized new client")
        data[next_file] = blob(tampered)
        with pytest.raises(PermissionError):
            guard.validate_manager_advance(
                tampered, refresh, raw_refresh, retirement, raw_retired
            )
        with pytest.raises(PermissionError):
            host.verified_manager_artifacts()
    data[next_file] = blob(pinned)
    # Retain the historical exact receipt contract; arbitrary new fields
    # cannot be attached to a genuine runner/client successor.
    historical_extra = dict(advance, host_sha256="b" * 64)
    data[next_file] = blob(historical_extra)
    status["artifact_sources"]["release_manager_host_runner.py"]["sha256"] = digest(next_runner)
    with pytest.raises(PermissionError):
        host.verified_manager_artifacts()


@pytest.mark.parametrize("owner,mode,allowed", [
    (0, 0o755, True),
    (0, 0o700, False),
    (0, 0o777, False),
    (1000, 0o755, False),
])
def test_accepted_controller_history_directory_requires_exact_root_0755(owner, mode, allowed):
    """An immutable public receipt history is not a private transaction dir."""
    import stat
    from types import SimpleNamespace
    from tools.scoped_backport_native_host import root_directory
    from tools.scoped_backport_release import ScopedBackportDenied

    class SyntheticDirectory:
        def is_symlink(self):
            return False

        def is_dir(self):
            return True

        def stat(self):
            return SimpleNamespace(st_uid=owner, st_mode=stat.S_IFDIR | mode)

    if allowed:
        assert root_directory(SyntheticDirectory(), mode=0o755) is None
    else:
        with pytest.raises(ScopedBackportDenied, match="ROOT_STATE_DIRECTORY_OWNER_MODE"):
            root_directory(SyntheticDirectory(), mode=0o755)

def test_retired_controller_cutover_waits_for_existing_request_to_exit(monkeypatch):
    """No restart, no request cancellation: wait only for in-flight Root work."""
    from tools import pmv4_e_engineering_manager_install as native
    inst=object.__new__(native.RetiredManagerAdvance)
    states={
        native.SERVICES[1]: [
            {"LoadState":"loaded","UnitFileState":"static","ActiveState":"inactive","MainPID":"0"}
        ],
        "jason-scoped-backport-requests.service":[
            {"LoadState":"loaded","UnitFileState":"static","ActiveState":"active","MainPID":"345"},
            {"LoadState":"loaded","UnitFileState":"static","ActiveState":"deactivating","MainPID":"345"},
            {"LoadState":"loaded","UnitFileState":"static","ActiveState":"inactive","MainPID":"0"},
        ],
        "jason-scoped-backport-recovery.service":[
            {"LoadState":"loaded","UnitFileState":"static","ActiveState":"inactive","MainPID":"0"}
        ],
    }
    observed=[]
    def read(name, _user):
        observed.append(name)
        return states[name].pop(0)
    monkeypatch.setattr(inst,"properties",read)
    sleeps=[]
    monkeypatch.setattr(native.time,"sleep",lambda seconds:sleeps.append(seconds))
    monkeypatch.setattr(native.time,"monotonic",lambda:100.0)
    inst.wait_quiescent_readers()
    assert sleeps==[2,2]
    assert observed.count("jason-scoped-backport-requests.service")==3
    assert observed[-1]=="jason-scoped-backport-recovery.service"


def test_retired_controller_cutover_rejects_persistent_or_foreign_worker(monkeypatch):
    from tools import pmv4_e_engineering_manager_install as native
    inst=object.__new__(native.RetiredManagerAdvance)
    inactive={"LoadState":"loaded","UnitFileState":"static","ActiveState":"inactive","MainPID":"0"}
    busy={"LoadState":"loaded","UnitFileState":"static","ActiveState":"active","MainPID":"345"}
    monkeypatch.setattr(native.time,"sleep",lambda seconds:None)
    for state, times in [
        (busy,iter([100.0, 110.0, 200.0])),
        ({**busy,"UnitFileState":"enabled"},iter([100.0,110.0])),
        ({**busy,"LoadState":"masked"},iter([100.0,110.0]))
    ]:
        monkeypatch.setattr(native.time,"monotonic",lambda:next(times))
        monkeypatch.setattr(inst,"properties",lambda name,_user:(
            inactive if name==native.SERVICES[1]
            else state if name=="jason-scoped-backport-requests.service"
            else inactive
        ))
        with pytest.raises(PermissionError,match="RETIRED_MANAGER_RELEASE_SERVICE_BUSY_DURING_CUTOVER"):
            inst.wait_quiescent_readers()


def test_retired_controller_cutover_does_not_accept_inactive_nonzero_pid(monkeypatch):
    from tools import pmv4_e_engineering_manager_install as native
    inst=object.__new__(native.RetiredManagerAdvance)
    inactive={"LoadState":"loaded","UnitFileState":"static","ActiveState":"inactive","MainPID":"0"}
    stale={**inactive,"MainPID":"345"}
    monkeypatch.setattr(native.time,"monotonic",lambda:100.0)
    monkeypatch.setattr(inst,"properties",lambda name,_user:(
        inactive if name==native.SERVICES[1] else stale
    ))
    with pytest.raises(PermissionError,match="RETIRED_MANAGER_RELEASE_SERVICE_BUSY_DURING_CUTOVER"):
        inst.wait_quiescent_readers()

def test_signed_controller_rechecks_exact_scope_after_scheduled_recovery_tick(monkeypatch):
    """Natural idle must lead back to the SAME signed scope, not skip a gate."""
    from tools import pmv4_e_engineering_manager_install as native
    obj=object.__new__(native.RetiredManagerAdvance)
    scope={"advance_kind":"pinned_controller_only","scope_sha256":"f"*64}
    states=[
        {"LoadState":"loaded","UnitFileState":"static","ActiveState":"active","MainPID":"931"},
        {"LoadState":"loaded","UnitFileState":"static","ActiveState":"deactivating","MainPID":"931"},
    ]
    def confirm():
        nonlocal checks
        checks+=1
        if checks<=2:
            raise PermissionError(
                "ENGINEERING_MANAGER_INSTALL_RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:"
                "jason-scoped-backport-recovery.service"
            )
        return scope
    checks=0
    monkeypatch.setattr(obj,"properties",lambda name,user:(
        states.pop(0) if name=="jason-scoped-backport-recovery.service" and not user
        else pytest.fail("Unexpected Root service access")
    ))
    sleeps=[]
    monkeypatch.setattr(native.time,"sleep",lambda s:sleeps.append(s))
    monkeypatch.setattr(native.time,"monotonic",lambda:100.0)
    assert obj.wait_signed_controller_service_idle(confirm) is scope
    assert checks==3 and sleeps==[2,2]


def test_signed_controller_busy_retry_denies_unsafe_states_and_scope_changes(monkeypatch):
    from tools import pmv4_e_engineering_manager_install as native
    obj=object.__new__(native.RetiredManagerAdvance)
    name="jason-scoped-backport-recovery.service"
    busy_error="ENGINEERING_MANAGER_INSTALL_RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:"+name
    active={"LoadState":"loaded","UnitFileState":"static","ActiveState":"active","MainPID":"931"}
    monkeypatch.setattr(native.time,"sleep",lambda s:None)
    for bad, clocks in (
        ({**active,"UnitFileState":"enabled"},iter([10.0, 11.0])),
        ({**active,"LoadState":"masked"},iter([10.0, 11.0])),
        ({**active,"ActiveState":"failed"},iter([10.0, 11.0])),
        (active,iter([10.0, 120.0])),
    ):
        monkeypatch.setattr(native.time,"monotonic",lambda:next(clocks))
        monkeypatch.setattr(obj,"properties",lambda unit,user:(
            bad if unit==name and not user else pytest.fail("unexpected unit")
        ))
        with pytest.raises(PermissionError):
            obj.wait_signed_controller_service_idle(lambda:(
                (_ for _ in ()).throw(PermissionError(busy_error))
            ))
    monkeypatch.setattr(native.time,"monotonic",lambda:10.0)
    monkeypatch.setattr(obj,"properties",lambda unit,user:(
        pytest.fail("unexpected unit access")
    ))
    for unexpected in (
        "ENGINEERING_MANAGER_INSTALL_SCOPE_CHANGED_AFTER_OWNER_APPROVAL",
        "ENGINEERING_MANAGER_INSTALL_RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:"
            "jason-teams-gateway.service",
    ):
        with pytest.raises(PermissionError,match=unexpected):
            obj.wait_signed_controller_service_idle(lambda msg=unexpected:(
                (_ for _ in ()).throw(PermissionError(msg))
            ))


def test_signed_controller_resume_rechecks_unchanged_unit_health(monkeypatch):
    from tools import pmv4_e_engineering_manager_install as native
    obj=object.__new__(native.RetiredManagerAdvance)
    obj.scope={"advance_kind":"pinned_controller_only"}
    obj.LISTENERS=("jason-scoped-backport-requests.path",)
    operations=[]
    monkeypatch.setattr(obj,"systemctl",lambda args:operations.append(tuple(args)))
    healthy_calls=[]
    def check():
        healthy_calls.append(True)
        if len(healthy_calls)==1:
            raise PermissionError(
                "ENGINEERING_MANAGER_INSTALL_RETIRED_MANAGER_RELEASE_TRANSACTION_BUSY:"
                "jason-scoped-backport-recovery.service"
            )
    monkeypatch.setattr(obj,"control_timers",check)
    monkeypatch.setattr(obj,"properties",lambda name,user:(
        {"LoadState":"loaded","UnitFileState":"static","ActiveState":"deactivating"}
    ))
    monkeypatch.setattr(native.time,"sleep",lambda s:None)
    monkeypatch.setattr(native.time,"monotonic",lambda:10.0)
    obj.resume_timers()
    assert operations==[
        ("start","jason-scoped-backport-requests.path"),
        ("start",native.TIMERS[1])
    ]
    assert len(healthy_calls)==2


def _advance_recovery_source_fixture():
    """Exact source closure fixture; no live CI, provider or Root access."""
    candidate = "a" * 40
    names = native.RETIRED_MANAGER_ADVANCE_SOURCES
    files = {name: b"synthetic reviewed bytes" for name in names}
    files["tools/pmv4_e_engineering_manager_install.py"] = Path(native.__file__).read_bytes()

    def git(repo, *args):
        assert repo == native.REPO
        replies = {
            ("rev-parse", "HEAD"): candidate.encode(),
            ("status", "--porcelain", "--untracked-files=all"): b"",
            ("remote", "get-url", "origin"): b"https://github.com/al-teamaot-com/jason.git",
            ("rev-parse", "--is-shallow-repository"): b"false",
        }
        if args in replies:
            return replies[args]
        assert len(args) == 2 and args[0] == "show" and args[1].startswith(candidate + ":")
        return files[args[1].split(":", 1)[1]]

    def read(path, uid, **kwargs):
        assert uid == 1000 and kwargs == {"source": True}
        return files[str(path.relative_to(native.REPO))]

    return candidate, names, files, {"git": git, "read": read}


def test_exact_advance_recovery_source_profile():
    candidate, names, files, ports = _advance_recovery_source_fixture()
    assert native.source_review(candidate, ports, recovery=True, source_files=names,
                                operation_profile="retired-manager-advance-v2") == files


@pytest.mark.parametrize("kind", ["missing_source", "foreign_profile", "retention_recovery", "supporting_file"])
def test_advance_source_recovery_does_not_admit_other_profiles(kind):
    candidate, names, _, ports = _advance_recovery_source_fixture()
    kwargs = dict(recovery=True, source_files=names, operation_profile="retired-manager-advance-v2")
    if kind == "missing_source":
        kwargs["source_files"] = names - {"tools/scoped_backport_coordinated.py"}
    elif kind == "foreign_profile":
        kwargs["operation_profile"] = "unknown-advance"
    elif kind == "retention_recovery":
        kwargs.update(source_files=native.RETENTION_SOURCE_FILES, operation_profile="rollback-retention-v1")
    else:
        kwargs["supporting_files"] = frozenset({"docs/foreign.md"})
    with pytest.raises(PermissionError, match="RETENTION_SOURCE_PROFILE"):
        native.source_review(candidate, ports, **kwargs)


def test_advance_recovery_still_requires_exact_checked_out_bytes():
    candidate, names, _, ports = _advance_recovery_source_fixture()
    read = ports["read"]
    ports["read"] = lambda path, uid, **kw: (
        b"changed" if path.name == "scoped_backport_coordinated.py" else read(path, uid, **kw))
    with pytest.raises(PermissionError, match="SOURCE_BYTES_CHANGED"):
        native.source_review(candidate, ports, recovery=True, source_files=names,
                             operation_profile="retired-manager-advance-v2")


def test_recover_cli_dispatches_exact_existing_advance_after_source_review(monkeypatch, capsys):
    import os
    import sys
    candidate, _, files, ports = _advance_recovery_source_fixture()
    events = []
    monkeypatch.setattr(native, "native", lambda: ({"synthetic": True}, ports))
    original_lexists = os.path.lexists
    monkeypatch.setattr(native.os.path, "lexists", lambda path:
                       True if path == native.RETIRED_MANAGER_REFRESH else original_lexists(path))

    class Advance:
        def __init__(self, source, n, p, code):
            assert source == candidate and n == {"synthetic": True} and p is ports and code == files
            events.append("reviewed")
        def recover(self):
            events.append("retained_recover")
            return {"status": "synthetic_existing_recovery"}

    monkeypatch.setattr(native, "RetiredManagerAdvance", Advance)
    monkeypatch.setattr(native, "RetiredManagerRefresh",
                        lambda *_: pytest.fail("first-refresh path must not run"))
    monkeypatch.setattr(sys, "argv", ["installer", "--candidate", candidate,
                                     "--retired-manager-refresh", "--recover"])
    native.main()
    assert events == ["reviewed", "retained_recover"]
    assert json.loads(capsys.readouterr().out) == {"status": "synthetic_existing_recovery"}


@pytest.mark.parametrize("terminal", ["result.json", "rollback.json"])
def test_advance_recovery_still_rejects_existing_terminal_receipt(tmp_path, terminal):
    # Exercise the actual inherited rollback guard with an otherwise exact
    # retained Owner/source binding. No host lock, service or image operation
    # may be reached once a terminal result/rollback already exists.
    candidate = "a" * 40
    owner = "d71192cf-87e3-40ac-b8a5-9006c8126644"
    obj = native.RetiredManagerAdvance.__new__(native.RetiredManagerAdvance)
    obj.candidate = candidate
    obj.directory = tmp_path
    obj.receipt_path = tmp_path / "accepted.json"
    obj.code = {native.OWNER_PROFILE_SOURCE: b"synthetic exact reviewed owner policy"}
    obj.required_owner_oid = lambda: owner
    target = tmp_path / "existing-target"
    obj.targets = lambda: {target}
    scope = {
        "policy": {"candidate_sha": candidate},
        "required_owner_oid": owner,
        "owner_policy_sha256": native.digest(obj.code[native.OWNER_PROFILE_SOURCE]),
        "source_sha256": {k: native.digest(v) for k, v in obj.code.items()},
        "installation_targets": [str(target), str(obj.receipt_path)],
    }
    record = {
        "schema_version": "1.0", "action": native.RETIRED_MANAGER_REFRESH_ACTION,
        "scope": scope, "scope_sha256": native.digest(native.canon(scope)),
        "owner_oid": owner, "approved_at": "2027-01-01T00:00:00+00:00",
        "before_images": {}, "after_images": {},
    }
    obj.p = {"read": lambda path, *_: native.canon(record)
             if path == obj.directory / "approval.json" else pytest.fail("unexpected recovery read")}
    obj.n = {"locks": lambda: pytest.fail("terminal attempt must not acquire mutation locks")}
    (tmp_path / terminal).write_bytes(b"synthetic retained terminal")
    with pytest.raises(PermissionError, match="RETIRED_MANAGER_COMPLETED_ATTEMPT_NOT_RECOVERABLE"):
        obj.recover()
