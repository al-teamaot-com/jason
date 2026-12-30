from copy import deepcopy
from hashlib import sha256
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import scoped_backport_controller_upgrade as upgrade
from tools.scoped_backport_release import ScopedBackportDenied


def make_plan(*, prior=b"previous controller", pinned=True):
    policy = dict.fromkeys(upgrade.REUSABLE_POLICY_FIELDS)
    policy.update(
        schema_version="3.0",
        per_release_review_required=True,
        file_sha256={"host": sha256(prior).hexdigest() if pinned else "0" * 64},
    )
    return upgrade.plan_upgrade("a" * 40, "b" * 40, prior, b"previous controller",
                                b"new controller", json.dumps(policy, sort_keys=True).encode())


def make_activation_scope(monkeypatch, *, transition="original"):
    """Disposable code artifacts stand in for the independently trusted pins."""
    from tools import scoped_backport_controller_upgrade_root as native
    controllers = {
        "original": (b"reviewed controller before", b"reviewed bounded writer activation"),
        "finance": (b"independently admitted finance controller",
                    b"same finance controller plus bounded writer activation"),
    }
    monkeypatch.setattr(upgrade, "IT_GLUE_CONTROLLER_TRANSITIONS", frozenset(
        (sha256(before).hexdigest(), sha256(after).hexdigest())
        for before, after in controllers.values()))
    before, after = controllers[transition]
    policy = dict.fromkeys(upgrade.REUSABLE_POLICY_FIELDS)
    policy.update(schema_version="3.0", per_release_review_required=True,
                  file_sha256={"host": sha256(before).hexdigest(), "other": "preserved"})
    plan = upgrade.plan_upgrade("a"*40, "b"*40, before, before, after, json.dumps(policy).encode())
    descriptor = (Path(__file__).resolve().parents[2] / upgrade.IT_GLUE_ACTIVATION_SOURCE).read_bytes()
    blobs = {plan.candidate_sha: descriptor, plan.rollback_sha: None}
    calls = []
    def git(*args):
        calls.append(args)
        if args[0] == "ls-tree":
            assert args[1] == "-z" and args[3:] == ("--", upgrade.IT_GLUE_ACTIVATION_SOURCE)
            return b"" if blobs[args[2]] is None else (
                "100644 blob "+"f"*40+"\t"+upgrade.IT_GLUE_ACTIVATION_SOURCE+"\x00").encode()
        if args[0] == "show":
            rev, path = args[1].split(":", 1)
            assert path == upgrade.IT_GLUE_ACTIVATION_SOURCE
            return blobs[rev]
        raise AssertionError(args)
    monkeypatch.setattr(native, "git", git)
    monkeypatch.setattr(native, "read_retired_release_policy", lambda: "e"*64)
    monkeypatch.setattr(native, "require_normal_deployment_enabled", lambda *_: None)
    manifest = {"release_id": "release-"+"a"*16}
    scope = native.maintenance_scope(plan, "c"*40, "d"*40, manifest)
    return SimpleNamespace(plan=plan, scope=scope, manifest=manifest,
                           blobs=blobs, calls=calls, descriptor=descriptor, controllers=controllers)


def test_scope_changes_only_controller_pin_and_preserves_rollback():
    plan = make_plan()
    old, new = map(json.loads, (plan.files[1].before, plan.files[1].after))
    expected = deepcopy(old)
    expected["file_sha256"]["host"] = sha256(plan.files[0].after).hexdigest()
    assert new == expected
    assert plan.scope()["files"][1]["before_sha256"] == sha256(plan.files[1].before).hexdigest()


def test_finite_activation_pins_match_the_reviewed_repository_artifacts():
    repo = Path(__file__).resolve().parents[2]
    assert upgrade.IT_GLUE_CONTROLLER_TRANSITIONS == frozenset({
        (upgrade.IT_GLUE_CONTROLLER_BEFORE_SHA256, upgrade.IT_GLUE_CONTROLLER_AFTER_SHA256),
        (upgrade.IT_GLUE_CONTROLLER_FINANCE_BEFORE_SHA256, upgrade.IT_GLUE_CONTROLLER_FINANCE_AFTER_SHA256),
    })
    raw = (repo / upgrade.IT_GLUE_ACTIVATION_SOURCE).read_bytes()
    assert sha256(raw).hexdigest() == upgrade.IT_GLUE_ACTIVATION_SHA256
    assert json.loads(raw) == {"schema_version": "1.0", "provider": "it_glue_write",
        "profile": "governed-records-crud-v5", "enabled": True}


@pytest.mark.parametrize("transition", ["original", "finance"])
def test_native_scope_derives_the_case_from_exact_source_and_code(monkeypatch, transition):
    c = make_activation_scope(monkeypatch, transition=transition)
    assert upgrade.activation_extension(c.scope) is True
    assert c.scope["maintenance_case"] == upgrade.IT_GLUE_ACTIVATION_CASE
    assert c.scope["activation_descriptor_sha256"] == sha256(c.descriptor).hexdigest()
    old, new = map(json.loads, (c.plan.files[1].before, c.plan.files[1].after))
    assert new == dict(old, file_sha256={**old["file_sha256"], "host": sha256(c.plan.files[0].after).hexdigest()})
    assert c.calls == [("ls-tree", "-z", c.plan.rollback_sha, "--", upgrade.IT_GLUE_ACTIVATION_SOURCE),
        ("ls-tree", "-z", c.plan.candidate_sha, "--", upgrade.IT_GLUE_ACTIVATION_SOURCE),
        ("show", c.plan.candidate_sha+":"+upgrade.IT_GLUE_ACTIVATION_SOURCE)]


@pytest.mark.parametrize("change", ["unknown_case", "missing_case", "missing_descriptor", "descriptor_hash",
    "before", "after", "extra_file", "path", "mode", "policy_path", "policy_mode", "extra_scope"])
def test_activation_scope_cannot_bless_unknown_or_incomplete_effects(monkeypatch, change):
    scope = deepcopy(make_activation_scope(monkeypatch).scope)
    if change == "unknown_case": scope["maintenance_case"] = "any-policy"
    elif change == "missing_case": scope.pop("maintenance_case")
    elif change == "missing_descriptor": scope.pop("activation_descriptor_sha256")
    elif change == "descriptor_hash": scope["activation_descriptor_sha256"] = "0"*64
    elif change in ("before", "after"): scope["files"][0][change+"_sha256"] = "0"*64
    elif change == "extra_file": scope["files"].append(dict(scope["files"][0]))
    elif change == "path": scope["files"][0]["path"] = "/unrelated"
    elif change == "mode": scope["files"][0]["mode"] = "0777"
    elif change == "policy_path": scope["files"][1]["path"] = "/unrelated-policy"
    elif change == "policy_mode": scope["files"][1]["mode"] = "0644"
    else: scope["allow_arbitrary_policy"] = True
    with pytest.raises(ScopedBackportDenied, match="CONTROLLER_ACTIVATION"):
        upgrade.activation_extension(scope)


@pytest.mark.parametrize("transition", ["original", "finance"])
def test_known_activation_images_cannot_be_relabelled_as_legacy_repair(monkeypatch, transition):
    scope = deepcopy(make_activation_scope(monkeypatch, transition=transition).scope)
    scope.pop("maintenance_case")
    scope.pop("activation_descriptor_sha256")
    with pytest.raises(ScopedBackportDenied, match="DISCLOSURE_REQUIRED"):
        upgrade.activation_extension(scope)


@pytest.mark.parametrize("transition,other", [("original", "finance"), ("finance", "original")])
def test_activation_admits_ordered_pairs_never_the_cross_product(monkeypatch, transition, other):
    from dataclasses import replace
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch, transition=transition)
    other_after = c.controllers[other][1]
    scope = deepcopy(c.scope)
    scope["files"][0]["after_sha256"] = sha256(other_after).hexdigest()
    with pytest.raises(ScopedBackportDenied, match="CONTROLLER_ACTIVATION_SCOPE_DENIED"):
        upgrade.activation_extension(scope)
    plan = replace(c.plan, files=(replace(c.plan.files[0], after=other_after), c.plan.files[1]))
    with pytest.raises(ScopedBackportDenied, match="CONTROLLER_ACTIVATION_SCOPE_DENIED"):
        native.maintenance_scope(plan, "c"*40, "d"*40, c.manifest)


@pytest.mark.parametrize("change", ["missing", "changed", "preexisting", "host", "rollback"])
def test_native_planner_rejects_declaration_or_code_drift(monkeypatch, change):
    from dataclasses import replace
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch)
    plan = c.plan
    if change == "missing": c.blobs[plan.candidate_sha] = None
    elif change == "changed": c.blobs[plan.candidate_sha] += b"\n"
    elif change == "preexisting": c.blobs[plan.rollback_sha] = c.descriptor + b"\n"
    elif change == "host": plan = replace(plan, files=(replace(plan.files[0], after=plan.files[0].after+b"!"), plan.files[1]))
    else: plan = replace(plan, files=(replace(plan.files[0], before=plan.files[0].before+b"!"), plan.files[1]))
    with pytest.raises(ScopedBackportDenied, match="CONTROLLER_ACTIVATION"):
        native.maintenance_scope(plan, "c"*40, "d"*40, c.manifest)


@pytest.mark.parametrize("transition", ["original", "finance"])
def test_exact_activation_allows_unchanged_inert_descriptor_on_main(monkeypatch, transition):
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch, transition=transition)
    c.blobs[c.plan.rollback_sha] = c.descriptor
    scope = native.maintenance_scope(c.plan, "c"*40, "d"*40, c.manifest)
    assert scope == c.scope
    assert upgrade.activation_extension(scope) is True


def test_legacy_repair_scope_is_not_extended_when_declaration_is_unchanged(monkeypatch):
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch)
    c.blobs[c.plan.candidate_sha] = None
    plan = make_plan()
    expected = dict(plan.scope(), installer_sha="c"*40, reviewed_sha="d"*40,
        prior_release_id=c.manifest["release_id"], release_policy_sha256="e"*64)
    assert native.maintenance_scope(plan, "c"*40, "d"*40, c.manifest) == expected
    assert upgrade.activation_extension(expected) is False


def test_activation_extension_cannot_enter_bearer_apply(monkeypatch):
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch)
    monkeypatch.setattr(native, "_apply_native", lambda *_args, **_kw: pytest.fail("legacy apply reached transaction"))
    with pytest.raises(ScopedBackportDenied, match="ORIGINAL_TEAMS_REQUIRED"):
        native.apply(c.plan, c.scope, {}, None, c.manifest)


@pytest.mark.parametrize("entry", [b"120000 blob ", b"100755 blob ", b"160000 commit ", b"100644 tree "])
def test_activation_declaration_requires_regular_git_blob(monkeypatch, entry):
    from tools import scoped_backport_controller_upgrade_root as native
    raw = entry + b"f"*40 + b"\t" + upgrade.IT_GLUE_ACTIVATION_SOURCE.encode() + b"\x00"
    calls = []
    def git(*args):
        calls.append(args)
        assert args[0] == "ls-tree"
        return raw
    monkeypatch.setattr(native, "git", git)
    with pytest.raises(ScopedBackportDenied, match="SOURCE_INVENTORY"):
        native.activation_descriptor("a"*40)
    assert len(calls) == 1


def test_activation_recovery_rejects_a_bearer_style_intent_before_effects(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from tools import scoped_backport_controller_upgrade_root as native
    c = make_activation_scope(monkeypatch)
    monkeypatch.setattr(native, "LEDGER", tmp_path)
    monkeypatch.setattr(native.live, "IndependentHostGuard", lambda: SimpleNamespace(host_release_transaction=nullcontext))
    monkeypatch.setattr(native.live, "root_directory", lambda _: None)
    monkeypatch.setattr(native.live, "root_json", lambda *_a, **_k: {"scope": c.scope,
        "scope_sha256": native.digest(c.scope), "approval_id": "owner-mcp-"+"1"*32})
    monkeypatch.setattr(native, "consumption_path", lambda *_: pytest.fail("legacy consumption used"))
    monkeypatch.setattr(native, "set_triggers", lambda *_: pytest.fail("recovery changed listeners"))
    with pytest.raises(ScopedBackportDenied, match="ORIGINAL_TEAMS_REQUIRED"):
        native.recover("c"*40, "d"*40, c.plan.candidate_sha, c.plan.rollback_sha, native.digest(c.scope))


@pytest.mark.parametrize("args", [{"prior": b"foreign"}, {"pinned": False}])
def test_foreign_controller_or_policy_denied(args):
    with pytest.raises(ScopedBackportDenied):
        make_plan(**args)


@pytest.mark.parametrize("fault", ["claim", "second_replace", "verify", None])
def test_upgrade_and_rollback_with_disposable_files(tmp_path, fault):
    plan = make_plan()
    paths = {file.path: tmp_path / file.path.name for file in plan.files}
    for file in plan.files:
        paths[file.path].write_bytes(file.before)
    calls = []

    def claim(received):
        assert received.scope_sha256 == plan.scope_sha256
        assert all(paths[file.path].read_bytes() == file.before for file in plan.files)
        calls.append("claim")
        if fault == "claim":
            raise RuntimeError("approval denied")

    def replace(path, before, after, mode):
        assert paths[path].read_bytes() == before
        if fault == "second_replace" and path == upgrade.POLICY:
            raise RuntimeError("second write interrupted")
        paths[path].write_bytes(after)

    def restore(changes):
        for path, before, after, mode in reversed(changes):
            actual = paths[path].read_bytes()
            assert actual in (before, after)
            paths[path].write_bytes(before)

    def verify(received, rolled_back):
        assert received == plan
        for file in plan.files:
            assert paths[file.path].read_bytes() == (file.before if rolled_back else file.after)
        if fault == "verify" and not rolled_back:
            raise RuntimeError("verification failed")

    def run():
        upgrade.apply_under_held_transaction(
            plan, revalidate=lambda: plan, consume_and_record_rollback=claim,
            replace=replace, restore=restore, verify=verify,
        )

    if fault:
        with pytest.raises(RuntimeError):
            run()
    else:
        run()
    assert calls == ["claim"]
    assert all(paths[file.path].read_bytes() == (file.before if fault else file.after)
               for file in plan.files)


@pytest.mark.parametrize("fault", ["approval", "quiescence", "replacement", None])
def test_root_adapter_checks_scope_and_restores_listeners(monkeypatch, tmp_path, fault):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from tools import scoped_backport_controller_upgrade_root as root

    plan = make_plan()
    manifest = {"release_id": "prior"}
    scope = dict(plan.scope(), installer_sha="c" * 40, reviewed_sha="d" * 40)
    approval_id = "owner-mcp-" + "3" * 32
    ledger = tmp_path / "ledger"
    consumed = tmp_path / "consumed.json"
    listener = "active"
    contents = {item.path: item.before for item in plan.files}
    host = SimpleNamespace(
        release_lock=lambda _: nullcontext(),
        snapshot_protected=lambda: {"core": "same"},
        verify_protected_unchanged=lambda protected: protected == {"core": "same"},
    )

    def authorize(*args):
        if fault == "approval":
            raise PermissionError("denied")
        return approval_id

    def triggers(command):
        nonlocal listener
        listener = "active" if command == "start" else "inactive"

    def check_workers():
        assert listener == "inactive"
        if fault == "quiescence":
            raise RuntimeError("busy")

    def replace(path, before, after, mode):
        assert listener == "inactive" and consumed.is_file() and contents[path] == before
        if fault == "replacement" and path == upgrade.POLICY:
            raise RuntimeError("write interrupted")
        contents[path] = after

    def restore(changes):
        assert listener == "inactive"
        for path, before, after, _ in reversed(changes):
            assert contents[path] in (before, after)
            contents[path] = before

    def verify(current, rolled_back):
        assert listener == "active"
        assert all(contents[f.path] == (f.before if rolled_back else f.after) for f in current.files)

    monkeypatch.setattr(root, "LEDGER", ledger)
    monkeypatch.setattr(root, "state", lambda _: listener)
    monkeypatch.setattr(root, "terminal_offer", lambda: (host, manifest))
    monkeypatch.setattr(root, "make_plan", lambda *_: plan)
    monkeypatch.setattr(root, "maintenance_scope", lambda *_: scope)
    monkeypatch.setattr(root, "verify_decision", authorize)
    monkeypatch.setattr(root, "consumption_path", lambda _: consumed)
    monkeypatch.setattr(root, "set_triggers", triggers)
    monkeypatch.setattr(root, "check_workers", check_workers)
    monkeypatch.setattr(root, "atomic_exact_root_file", replace)
    monkeypatch.setattr(root, "restore_attempted_root_files", restore)
    monkeypatch.setattr(root, "verify_files", verify)
    monkeypatch.setattr(root.live.readback, "verify_live", lambda: None)
    monkeypatch.setattr(root.live, "root_directory", lambda path: path.is_dir())
    monkeypatch.setattr(root.live, "atomic_root_json", lambda path, data: path.write_text(json.dumps(data)))

    if fault:
        with pytest.raises((PermissionError, RuntimeError)):
            root.apply(plan, scope, {}, host, manifest)
    else:
        root.apply(plan, scope, {}, host, manifest)

    assert listener == "active"
    assert consumed.exists() == (fault != "approval")
    assert all(contents[f.path] == (f.before if fault else f.after) for f in plan.files)


@pytest.mark.parametrize("prior", ["pending", "foreign", "verified", "rolled_back"])
def test_maintenance_inspects_prior_transaction_without_scheduling(tmp_path, monkeypatch, prior):
    from types import SimpleNamespace
    from tools import scoped_backport_controller_upgrade_root as root

    manifest = dict(schema_version="3.0", release_id="prior", scope_sha256="a" * 64,
                    release_policy_sha256="b" * 64)
    path = tmp_path / "journal.json"
    host = SimpleNamespace(_journal_path=lambda _: path)
    monkeypatch.setattr(root.dispatcher, "load_installed", lambda: (host, manifest, {}))
    monkeypatch.setattr(root.dispatcher, "scheduled_approved",
                        lambda *args: pytest.fail("maintenance dispatched a release"))
    monkeypatch.setattr(root, "require_normal_deployment_enabled", lambda *args: None)
    monkeypatch.setattr(root.dispatcher, "AUTH", tmp_path)
    monkeypatch.setattr(root.live, "root_json", lambda p: json.loads(p.read_bytes()))
    if prior != "pending":
        path.write_text(json.dumps({
            "release_id": "prior", "manifest_sha256": root.digest(manifest),
            "scope_sha256": "foreign" if prior == "foreign" else manifest["scope_sha256"],
            "outcome": "production_components_verified" if prior == "verified" else "rollback_verified",
        }))
    checked = []
    monkeypatch.setattr(root, "verify_successful_predecessor", lambda *args: checked.append(args))
    if prior in ("rolled_back", "verified"):
        assert root.terminal_offer() == (host, manifest)
        assert len(checked) == int(prior == "verified")
    else:
        with pytest.raises(ScopedBackportDenied, match={
            "pending": "ACTIVE_RELEASE", "foreign": "SCOPE_MISMATCH",

        }[prior]):
            root.terminal_offer()


@pytest.mark.parametrize("change", ["none", "host", "image", "revision", "id", "configuration", "scope"])
def test_verified_prior_requires_live_evidence(monkeypatch, change):
    from tools import scoped_backport_controller_upgrade_root as root

    manifest = {"release_id": "prior", "scope_sha256": "scope", "release_policy_sha256": "policy",
                "targets": [{"name": "runtime"}], "protected_services": []}
    prior = dict(manifest, manifest_sha256=root.digest(manifest), host_revision="host",
                 components={"runtime": {"container_id": "old", "image_id": "image", "revision": "revision"}})
    current = deepcopy(prior)
    row = current["components"]["runtime"]
    row["container_id"] = "reconciled"
    if change in ("image", "revision"):
        row[{"image": "image_id", "revision": "revision"}[change]] = "changed"
    if change == "host":
        current["host_revision"] = "changed"
    if change == "scope":
        current["scope_sha256"] = "changed"
    monkeypatch.setattr(root.live.readback, "verify_live", lambda: current)
    monkeypatch.setattr(root.live.readback, "validate", lambda value: value)
    monkeypatch.setattr(root.live, "required_container",
                        lambda name: {"Id": "changed" if change == "id" else "reconciled"})
    monkeypatch.setattr(root.live, "config_fingerprint", lambda item: "changed" if change == "configuration" else "hash")
    journal = dict(proposed_readback=prior, mutation_attempted=True, original_configs={"runtime": "hash"},
                   protected_before={})
    if change == "none":
        root.verify_successful_predecessor(manifest, journal)
    else:
        with pytest.raises(ScopedBackportDenied):
            root.verify_successful_predecessor(manifest, journal)


@pytest.mark.parametrize("change", ["none", "peer_config", "peer_image", "peer_identity",
                                      "peer_snapshot_missing", "foreign_target", "missing_target"])
def test_verified_scoped_predecessor_checks_unchanged_peers(monkeypatch, change):
    from tools import scoped_backport_controller_upgrade_root as root
    manifest = {"release_id": "prior", "scope_sha256": "scope", "release_policy_sha256": "policy",
                "targets": [{"name": "runtime"}], "protected_services": ["gateway"]}
    prior = dict(manifest, manifest_sha256=root.digest(manifest), host_revision="host", components={
        "runtime": {"container_id": "target-before-boot", "image_id": "runtime-image", "revision": "runtime-rev"},
        "gateway": {"container_id": "peer-before-boot", "image_id": "gateway-image", "revision": "gateway-rev"},
    })
    current = deepcopy(prior)
    current["components"]["runtime"]["container_id"] = "target-live"
    current["components"]["gateway"]["container_id"] = "peer-live"
    journal = dict(proposed_readback=prior, mutation_attempted=True,
                   original_configs={"runtime": "runtime-old-hash"}, candidate_configs={"runtime": "runtime-new-hash"},
                   protected_before={"gateway": {"id": "peer-before-boot", "image": "gateway-image", "running": True,
                                                 "status": "running", "oom": False, "configuration_sha256": "gateway-hash"}})
    items = {"runtime": {"Id": "target-live", "fingerprint": "runtime-new-hash"},
             "gateway": {"Id": "peer-live", "fingerprint": "gateway-hash"}}
    if change == "peer_config": items["gateway"]["fingerprint"] = "foreign"
    elif change == "peer_image": journal["protected_before"]["gateway"]["image"] = "foreign"
    elif change == "peer_identity": journal["protected_before"]["gateway"]["id"] = "foreign"
    elif change == "peer_snapshot_missing": journal["protected_before"].clear()
    elif change == "foreign_target": journal["candidate_configs"]["gateway"] = "gateway-hash"
    elif change == "missing_target": journal["candidate_configs"].clear()
    monkeypatch.setattr(root.live.readback, "verify_live", lambda: current)
    monkeypatch.setattr(root.live.readback, "validate", lambda value: value)
    monkeypatch.setattr(root.live, "required_container", lambda name: items[name])
    monkeypatch.setattr(root.live, "config_fingerprint", lambda item: item["fingerprint"])
    if change == "none":
        root.verify_successful_predecessor(manifest, journal)
    else:
        with pytest.raises(ScopedBackportDenied):
            root.verify_successful_predecessor(manifest, journal)


def test_helper_only_changes_native_pin_and_requires_matching_dependency(monkeypatch):
    from tools import scoped_backport_controller_upgrade_root as root
    from tools import pmv4_objective_controller_upgrade as binding
    policy = json.loads(make_plan().files[1].before)
    policy["file_sha256"]["native_deploy"] = sha256(b"old").hexdigest()
    old = json.dumps(policy).encode()
    data = {upgrade.NATIVE: b"old", upgrade.POLICY: old}
    monkeypatch.setattr(root.live, "verify_installed_policy", lambda: policy)
    monkeypatch.setattr(root.live, "exact_file", lambda path, **kw: data[path])
    monkeypatch.setattr(root.live, "trusted_bytes", lambda path: b"projection")
    src = {"a"*40+":tools/deploy_live_container.py": b"new",
           "b"*40+":tools/deploy_live_container.py": b"old",
           "a"*40+":tools/pmv4_mcp_projection.py": b"projection"}
    monkeypatch.setattr(root, "git", lambda op, ref: src[ref])
    plan = root.make_plan("a"*40, "b"*40, helper=True)
    assert [f.path for f in plan.files] == [upgrade.NATIVE, upgrade.POLICY]
    expected = deepcopy(policy)
    expected["file_sha256"]["native_deploy"] = sha256(b"new").hexdigest()
    assert json.loads(plan.files[1].after) == expected
    assert plan.files[1].before == old
    scope = dict(plan.scope(), installer_sha="c"*40, reviewed_sha="d"*40,
                 release_policy_sha256="e"*64, prior_release_id="release-"+"f"*16)
    assert scope["action"] == upgrade.HELPER_ACTION
    assert binding.profile_for(scope, "f"*64).expected_steps()[0]["arguments"]["scope_sha256"] == root.digest(scope)
    with pytest.raises(PermissionError):
        binding.profile_for(scope, "f"*64, contract_version=binding.FINANCE_VERSION)
    with pytest.raises(ScopedBackportDenied, match="TEAMS_REQUIRED"):
        root.apply(plan, scope, None, None, None)
    scope["files"][0]["path"] = str(upgrade.INSTALLED)
    with pytest.raises(PermissionError):
        binding.profile_for(scope, "f"*64)
    data[upgrade.NATIVE] = b"other"
    with pytest.raises(ScopedBackportDenied, match="ROLLBACK_MISMATCH"):
        root.make_plan("a"*40, "b"*40, helper=True)
    src["a"*40+":tools/pmv4_mcp_projection.py"] = b"different"
    with pytest.raises(ScopedBackportDenied, match="PROJECTION_MISMATCH"):
        root.make_plan("a"*40, "b"*40, helper=True)


def test_unchanged_descriptor_cannot_hide_new_host_activation(monkeypatch):
    from tools import scoped_backport_controller_upgrade_root as native
    from tools import pmv4_objective_controller_upgrade as binding
    c = make_activation_scope(monkeypatch)
    main_host = (Path(__file__).resolve().parents[2] / 'tools/scoped_backport_coordinated_host.py').read_bytes()
    assert b'it_glue_release_bindings' in main_host
    repo = Path(__file__).resolve().parents[2]
    old_host = subprocess.check_output(["git", "-C", str(repo), "show",
        "9801571003a8004ee37741b93f2f96d8adae6984:tools/scoped_backport_coordinated_host.py"])
    assert sha256(old_host).hexdigest() == upgrade.IT_GLUE_CONTROLLER_BEFORE_SHA256
    policy = json.loads(c.plan.files[-1].before)
    policy["file_sha256"]["host"] = sha256(old_host).hexdigest()
    plan = upgrade.plan_upgrade(c.plan.candidate_sha, c.plan.rollback_sha,
                                old_host, old_host, main_host, json.dumps(policy).encode())
    c.blobs[plan.rollback_sha] = c.descriptor
    with pytest.raises(PermissionError):
        scope = native.maintenance_scope(plan, 'c'*40, 'd'*40, c.manifest)
        binding.profile_for(scope, '1'*64)
