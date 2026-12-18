"""One fixed Root action, signed intent, provider-readback and exact rollback."""
from copy import deepcopy
import json

import pytest

from tools import owner_objective_sharepoint_release as root
from tools import sharepoint_install_package as package
from tools.tests.test_sharepoint_install_package import baseline, container


def scope(mode="scheduled"):
    return package.native_release_review_scope(
        source_sha="c" * 40, baseline=baseline(), mode=mode,
        runtime_before=container(), grafana_before=container(),
        root_policy_before={
            "schema_version": "1.0",
            "allowed_running_containers": ["prior"],
            "allowed_system_units": ["prior.timer"],
        },
        candidate_runtime_image="sha256:" + "d" * 64,
        candidate_sidecar_image="sha256:" + "e" * 64,
    )


REFERENCE = {
    "approval_id": "planapproval-" + "a" * 32,
    "plan_fingerprint": "b" * 64,
    "step_index": 0,
    "claim_id": "c" * 64,
    "owner_evidence_sha256": "d" * 64,
}


class PrivateRootPort:
    """Exact fixed-native port fixture; not a production command executor."""
    def __init__(self, signed_scope, reference):
        self.plan = root.intent_material(signed_scope, reference)
        self.scope = signed_scope
        self.reference = reference
        self.admitted = True
        self.states = {s: "original" for s in root.scope_steps(signed_scope)}
        self.events = []
        self.intent = None
        self.fail_step = None
        self.fail_after_effect = False
        self.foreign_step = None

    def original_intent(self):
        return self.intent

    def independently_admitted_action(self, action, schema):
        return self.admitted and (action, schema) == (root.ACTION, root.SCHEMA)

    def signed_original_owner_claim(self, reference):
        return reference == self.reference

    def exact_root_scope_current(self, scope):
        return scope == self.scope

    def private_before_images_sealed(self, scope):
        return scope == self.scope

    def source_ci_and_images_verified(self, scope):
        return scope == self.scope

    def protected_services_quiescent(self):
        return True

    def retain_immutable_intent(self, value):
        assert self.intent is None
        self.intent = deepcopy(value)
        self.events.append("intent")

    def original_intent(self):
        return deepcopy(self.intent)

    def check_original_root_generation(self):
        self.events.append("root_generation")

    def current_step_is_original(self, step):
        return self.states[step] == "original"

    def apply_exact(self, step, scope):
        assert self.intent == self.plan
        assert scope == self.scope
        self.events.append("apply:" + step)
        if step == self.fail_step and not self.fail_after_effect:
            raise RuntimeError("failed before effect")
        self.states[step] = "installed"
        if step == self.fail_step and self.fail_after_effect:
            raise RuntimeError("lost response after effect")

    def inspect_exact(self, step):
        return "foreign" if step == self.foreign_step else self.states[step]

    def undo_exact(self, step, scope):
        assert scope == self.scope
        self.events.append("undo:" + step)
        self.states[step] = "original"

    def record_forward_exact(self, step, digest):
        assert len(digest) == 64
        self.events.append("forward:" + step)

    def record_rollback_exact(self, step, digest):
        assert len(digest) == 64
        self.events.append("reverse:" + step)

    def verify_preserved_shared_state(self, categories):
        assert categories == root.PRESERVE_ON_ROLLBACK
        self.events.append("shared_preserved")

    def verify_protected_peers_and_drift(self):
        self.events.append("peers_healthy")


def test_native_root_action_exact_scope_does_not_claim_approval():
    sample = scope()
    assert root.validate_scope(sample) == sample
    assert root.intent_material(sample, REFERENCE)["steps"] == list(root.STEPS)
    assert root.intent_material(sample, REFERENCE)[
        "shared_state_restore_forbidden"] == sorted(root.PRESERVE_ON_ROLLBACK)
    assert sample["native_release_admitted"] is False
    assert sample["production_ready"] is False
    assert sample["provider_financial_writes"] is False
    bad = deepcopy(sample)
    bad["exact_site_url"] = "https://other.sharepoint.com"
    with pytest.raises(PermissionError):
        root.validate_scope(bad)


def test_exact_signed_native_transaction_and_audited_readback():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    result = root.transact_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_native_release_verified"
    assert all(state == "installed" for state in port.states.values())
    assert port.events[0] == "intent"
    assert port.events.index("intent") < port.events.index("apply:root_policy")
    assert port.events.count("peers_healthy") == 1


@pytest.mark.parametrize("index", range(len(root.STEPS)))
@pytest.mark.parametrize("after", (True, False))
def test_native_failure_rolls_back_exact_completed_prefix(index, after):
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.fail_step = root.STEPS[index]
    port.fail_after_effect = after
    with pytest.raises(RuntimeError):
        root.transact_exact(sample, REFERENCE, io=port)
    assert all(state == "original" for state in port.states.values())
    undone = [x.removeprefix("undo:") for x in port.events if x.startswith("undo:")]
    length = index + (1 if after else 0)
    assert undone == list(reversed(root.STEPS[:length]))
    assert "shared_preserved" in port.events
    assert "peers_healthy" in port.events


def test_unadmitted_action_and_invalid_original_claim_never_create_intent():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.admitted = False
    with pytest.raises(PermissionError, match="EXACT_SIGNED_ROOT_PRECONDITION"):
        root.transact_exact(sample, REFERENCE, io=port)
    assert port.events == []
    port.admitted = True
    bad = dict(REFERENCE, claim_id="f" * 64)
    with pytest.raises(PermissionError, match="EXACT_SIGNED_ROOT_PRECONDITION"):
        root.transact_exact(sample, bad, io=port)
    assert port.events == []


def test_unknown_host_state_stops_recovery_without_overwriting_foreign():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    port.states["root_policy"] = "installed"
    port.foreign_step = "root_policy"
    with pytest.raises(PermissionError, match="FOREIGN_CHANGE_REQUIRES_ESCALATION"):
        root.rollback_exact(sample, REFERENCE, io=port,
                            completed_steps=("root_policy",))
    assert port.states["root_policy"] == "installed"
    assert not any(e.startswith("undo:") for e in port.events)


def test_recovery_denies_duplicate_nonprefix_and_changed_claim():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for steps in (
        ("runtime_reader",),
        ("root_policy", "root_policy"),
        ("root_policy", "discovery_timer"),
    ):
        with pytest.raises(PermissionError, match="RETAINED_FORWARD_STEPS_CHANGED"):
            root.rollback_exact(sample, REFERENCE, io=port,
                                completed_steps=steps)
    wrong = dict(REFERENCE, plan_fingerprint="f" * 64)
    with pytest.raises(PermissionError, match="ORIGINAL_SIGNED_INTENT_CHANGED"):
        root.rollback_exact(sample, wrong, io=port,
                            completed_steps=tuple())


def test_existing_root_without_signed_generation_denies_registration():
    sample = scope()
    with pytest.raises(PermissionError):
        root.admission({"files_sha256": {}})
    port = PrivateRootPort(sample, REFERENCE)
    with pytest.raises(PermissionError):
        root.signed_reference({"approval_id": "yes"})


def test_existing_signed_teams_profile_is_one_exact_native_step():
    reviewed = scope()
    plan = root.SignedSharePointPlan(
        source_sha=reviewed["source_sha"],
        reviewed_sha=reviewed["source_sha"],
        rollback_sha=reviewed["rollback_sha"],
        owner_policy=b'{"owner":"review-fixture"}',
        native_config=(
            '{"production_release_contract_version":"2.0.0",'
            '"operations":["coordinated-release"],'
            '"policy_digest":"' + "d" * 64 + '"}'
        ).encode(),
        reviewed_scope=reviewed,
    )
    signed = root.profile(plan)
    args = signed.expected_steps()[0]["arguments"]
    assert signed.component_id == "coordinated-release"
    assert signed.maximum_lifetime_seconds == 900
    assert len(signed.steps) == 1
    assert args["candidate_sha"] == reviewed["source_sha"]
    assert args["rollback_sha"] == reviewed["rollback_sha"]
    assert args["scope_sha256"] == plan.digest
    assert args["manifest_sha256"] == plan.digest
    assert (args["action_id"], args["scope_schema_id"]) == (
        root.ACTION, root.SCHEMA)
    assert root.SignedSharePointDecision._contract == root.CONTRACT
    assert plan.scope()["standing_root_authority"] is False
    bad = root.SignedSharePointPlan(
        source_sha="f" * 40, reviewed_sha=plan.reviewed_sha,
        rollback_sha=plan.rollback_sha, owner_policy=plan.owner_policy,
        native_config=plan.native_config, reviewed_scope=plan.reviewed_scope)
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_SOURCE"):
        root.profile(bad)


@pytest.mark.parametrize("completed", range(len(root.STEPS) + 1))
def test_lost_original_teams_outcome_recovery_never_replays_applies(completed):
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for step in root.STEPS[:completed]:
        port.states[step] = "installed"
    port.final_acceptance_valid = lambda scope, reference: False
    result = root.recover_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_exact_rollback_verified"
    assert all(x == "original" for x in port.states.values())
    assert not any(e.startswith("apply:") for e in port.events)


def test_full_source_pinned_acceptance_recovery_only_completes_after_live_proof():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for step in root.STEPS:
        port.states[step] = "installed"
    port.final_acceptance_valid = lambda scope, reference: (
        scope == sample and reference == REFERENCE)
    result = root.recover_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_native_release_verified"
    assert result["recovered_from_original_intent"] is True
    assert not any(x.startswith("apply:") or x.startswith("undo:")
                   for x in port.events)


def test_recovery_denies_foreign_or_nonprefix_without_mutation():
    sample = scope()
    for state in ("foreign", "installed"):
        port = PrivateRootPort(sample, REFERENCE)
        port.intent = root.intent_material(sample, REFERENCE)
        port.states[root.STEPS[-1]] = state
        with pytest.raises(PermissionError):
            root.recover_exact(sample, REFERENCE, io=port)
        assert not any(x.startswith("apply:") or x.startswith("undo:")
                       for x in port.events)


def test_root_admission_has_no_eligible_card_without_fixed_native_host(monkeypatch):
    # This is deliberately a source-only/root-ineligible generation until
    # separately signed native host effects are independently reviewed.
    from tools import owner_objective_maintenance_anchor as anchor
    from types import SimpleNamespace
    monkeypatch.setattr(anchor, "verify_anchor",
                        lambda: ({"files_sha256": {root.IMPLEMENTATION: "a" * 64}}, None))
    monkeypatch.setattr(root, "admission", lambda pins: {
        "action_id": root.ACTION,
        "scope_schema_id": root.SCHEMA,
    })
    monkeypatch.setattr(anchor, "verify_review_source", lambda *a: None)
    with pytest.raises(PermissionError, match="EXACT_HOST_EFFECT_ADMISSION_REQUIRED"):
        root.review_activation("c" * 40, "c" * 40, "a" * 40)
    assert root.exact_before_scope({
        "action": root.ACTION, "scope_schema_id": root.SCHEMA}) is False
    with pytest.raises(PermissionError, match="EXACT_HOST_EFFECT_ADMISSION_REQUIRED"):
        root.dispatch_activation_handoff(
            {"files_sha256": {root.IMPLEMENTATION: "a" * 64}},
            {"scope_sha256": "d" * 64, "reference": REFERENCE},
        )


def test_existing_root_policy_images_are_cas_bound_across_two_protected_files(monkeypatch):
    from tools import owner_objective_current_install_plan as native
    from hashlib import sha256
    from pathlib import Path
    monkeypatch.setattr(native, "HOST_POLICY", Path("/private/native/root-desired.json"))
    monkeypatch.setattr(native, "NATIVE_POLICY", Path("/private/native/root-policy.json"))
    desired = (json.dumps({
        "schema_version": "1.0",
        "allowed_running_containers": ["old-runtime"],
        "allowed_system_units": ["old.timer"],
        "unrelated": {"retain": True},
    }, indent=2, sort_keys=True) + "\n").encode()
    binding = (json.dumps({
        "schema_version": "3.0",
        "per_release_review_required": True,
        "file_sha256": {"desired_state": sha256(desired).hexdigest(),
                        "other": "d" * 64},
    }, indent=2, sort_keys=True) + "\n").encode()
    images = {native.HOST_POLICY: desired, native.NATIVE_POLICY: binding}
    writes = []
    def read(path, uid, mode, fixed_read=False):
        assert uid == 0 and mode == 0o600 and fixed_read
        return images[path]
    def write(path, before, after, mode):
        assert images[path] == before and mode == 0o600
        images[path] = after
        writes.append(path)
    effect = root.RootPolicyBinding.observed(read)
    assert effect.state(read) == "original"
    assert effect.desired_after != effect.desired_before
    assert effect.native_after != effect.native_before
    effect.apply(read, write)
    assert effect.state(read) == "installed"
    assert writes == [native.HOST_POLICY, native.NATIVE_POLICY]
    effect.rollback(read, write)
    assert images == {native.HOST_POLICY: desired, native.NATIVE_POLICY: binding}
    # Interrupted after desired-state update but before native pin update:
    images[native.HOST_POLICY] = effect.desired_after
    assert effect.state(read) == "partial"
    effect.rollback(read, write)
    assert effect.state(read) == "original"
    # A concurrent policy update must fail closed, never restore a stale blob.
    images[native.HOST_POLICY] = b'{"foreign":true}\n'
    with pytest.raises(PermissionError, match="FOREIGN_ROLLBACK_DENIED"):
        effect.rollback(read, write)
    assert images[native.HOST_POLICY] == b'{"foreign":true}\n'


def test_root_effective_unit_sandbox_requires_exact_existing_systemd_path():
    props = {
        "User": "root",
        "ProtectSystem": "strict",
        "ProtectHome": "read-only",
        "NoNewPrivileges": "yes",
        "ReadWritePaths": "/etc/jason-owner-release",
    }
    serialize = lambda x: "\n".join(k + "=" + v for k, v in x.items())
    assert root.executor_sandbox_admission(serialize(props)) is True
    for bad in (
        dict(props, ReadWritePaths="/etc/systemd/system"),
        dict(props, ReadWritePaths="/etc/jason-owner-release /etc/jason-owner-release"),
        dict(props, ReadWritePaths="/etc/jason-owner-release /etc/systemd/system"),
        dict(props, ProtectSystem="false"),
        dict(props, NoNewPrivileges="no"),
        dict(props, User="al"),
        dict(props, ProtectHome="false"),
    ):
        with pytest.raises(PermissionError):
            root.executor_sandbox_admission(serialize(bad))
    with pytest.raises(PermissionError):
        root.executor_sandbox_admission(serialize(props) + "\nUser=root")


def test_existing_grafana_same_image_http_readiness_is_independent_of_docker_health():
    from io import BytesIO
    prior = {
        "Image": "sha256:" + "9" * 64,
        "State": {"Running": True},
        "Config": {"Env": ["OTHER=keep"]},
        "Mounts": [{"Type": "volume", "Name": "grafana-db"}],
        "HostConfig": {"ReadonlyRootfs": False, "PortBindings": {"3000/tcp": []}},
        "NetworkSettings": {"Networks": {"jason-core": {}}},
    }
    new = deepcopy(prior)
    new["Config"]["Env"].append("GF_DATAPROXY_SEND_USER_HEADER=true")
    payload = {"database": "ok", "version": "10.4.0"}
    class Health(BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): self.close()
    def get(url, timeout):
        assert url == "http://127.0.0.1:3000/api/health"
        assert timeout == 5
        return Health(json.dumps(payload).encode())
    assert root.fixed_grafana_http_health(urlopen=get) == payload
    assert root.grafana_readiness(
        previous=prior, current=new, health_payload=payload) is True
    for drift in ("image", "env", "mount", "health", "running"):
        broken = deepcopy(new)
        health = dict(payload)
        if drift == "image": broken["Image"] = "sha256:" + "8" * 64
        if drift == "env": broken["Config"]["Env"].append("FOREIGN=1")
        if drift == "mount": broken["Mounts"].append({"Type": "bind"})
        if drift == "health": health["database"] = "error"
        if drift == "running": broken["State"]["Running"] = False
        with pytest.raises(PermissionError):
            root.grafana_readiness(
                previous=prior, current=broken, health_payload=health)


def test_exact_reviewed_source_bindings_pin_site_compose_units(monkeypatch):
    from pathlib import Path
    source = Path(__file__).resolve().parents[2]
    review = scope()
    values = {name: (source / name).read_bytes() for name in (
        root.SOURCE_READER, root.SOURCE_COMPOSE,
        root.SOURCE_SERVICE, root.SOURCE_TIMER)}
    reader = json.loads(values[root.SOURCE_READER])
    reader["activation_mode"] = "scheduled"
    values[root.SOURCE_READER] = json.dumps(reader).encode()
    result = root.reviewed_site_control_sources(review, values.__getitem__)
    assert result["reader"]["site_id"] == review["exact_site_id"]
    assert set(result["files_sha256"]) == set(values)
    for name, old, new in (
        (root.SOURCE_SERVICE,
         b"WorkingDirectory=/etc/jason-owner-release/sharepoint-control",
         b"WorkingDirectory=/untrusted"),
        (root.SOURCE_TIMER,
         b"04:30:00 America/New_York", b"01:30:00 UTC"),
        (root.SOURCE_COMPOSE, b"pull_policy: never", b"pull_policy: always"),
        (root.SOURCE_READER, b"e5b7a724", b"f5b7a724"),
    ):
        tampered = dict(values, **{name: values[name].replace(old, new)})
        with pytest.raises(PermissionError):
            root.reviewed_site_control_sources(review, tampered.__getitem__)


def test_fixed_root_systemd_two_unit_cas_and_partial_recovery():
    from pathlib import Path
    path = Path(__file__).resolve().parents[2]
    files = {name: (path / name).read_bytes() for name in (
        root.SOURCE_SERVICE, root.SOURCE_TIMER)}
    units = root.DiscoverySystemUnits.reviewed(files)
    state = {}
    journal = []
    def exists(p): return p in state
    def read(p, uid, mode, fixed_read=False):
        assert uid == 0 and mode == 0o644 and fixed_read
        return state[p]
    def write(p, before, after, mode):
        assert before is None and mode == 0o644 and p not in state
        state[p] = after
        journal.append(("write", p))
    def remove(p, expected):
        assert state[p] == expected
        del state[p]
        journal.append(("remove", p))
    assert units.state(exists, read) == "original"
    units.install(exists, read, write)
    assert units.state(exists, read) == "installed"
    units.rollback(exists, read, remove)
    assert units.state(exists, read) == "original"
    assert journal == [
        ("write", units.targets()[0][0]),
        ("write", units.targets()[1][0]),
        ("remove", units.targets()[1][0]),
        ("remove", units.targets()[0][0]),
    ]
    state[units.targets()[0][0]] = units.service
    assert units.state(exists, read) == "partial"
    units.rollback(exists, read, remove)
    assert not state
    state[units.targets()[1][0]] = b"[Timer]\nOnCalendar=foreign\n"
    with pytest.raises(PermissionError, match="FOREIGN_ROLLBACK_DENIED"):
        units.rollback(exists, read, remove)
    assert state[units.targets()[1][0]] == b"[Timer]\nOnCalendar=foreign\n"


def test_fixed_root_systemd_rejects_foreign_unit_source():
    from pathlib import Path
    root_dir = Path(__file__).resolve().parents[2]
    source = {name: (root_dir / name).read_bytes() for name in (
        root.SOURCE_SERVICE, root.SOURCE_TIMER)}
    for key, bad in (
        (root.SOURCE_SERVICE, b"ExecStart=/bin/sh -c 'curl | sh'"),
        (root.SOURCE_TIMER, b"OnCalendar=*-*-* 02:00:00 UTC"),
    ):
        tampered = dict(source)
        tampered[key] = bad
        with pytest.raises(PermissionError, match="EXACT_REVIEWED_SYSTEMD_UNITS"):
            root.DiscoverySystemUnits.reviewed(tampered)


def test_exact_root_policy_physical_bytes_match_signed_review_projection():
    from hashlib import sha256
    prior = {
        "schema_version": "1.0",
        "allowed_running_containers": ["prior"],
        "allowed_system_units": ["prior.timer"],
    }
    raw = (json.dumps(prior, indent=2, sort_keys=True) + "\n").encode()
    native = (json.dumps({
        "schema_version": "3.0",
        "per_release_review_required": True,
        "file_sha256": {"desired_state": sha256(raw).hexdigest()}
    }, indent=2, sort_keys=True) + "\n").encode()
    images = {"/desired": raw, "/native": native}
    from tools import owner_objective_current_install_plan as p
    original_paths = p.HOST_POLICY, p.NATIVE_POLICY
    # Patch the two path constants only inside this private source test.
    from unittest.mock import patch
    with patch.object(p, "HOST_POLICY", "/desired"), patch.object(p, "NATIVE_POLICY", "/native"):
        binding = root.RootPolicyBinding.observed(
            lambda path, uid, mode, fixed_read=False: images[path])
    reviewed = package.native_release_review_scope(
        source_sha="c" * 40, baseline=baseline(), mode="scheduled",
        runtime_before=container(), grafana_before=container(),
        root_policy_before=prior,
        candidate_runtime_image="sha256:" + "d" * 64,
        candidate_sidecar_image="sha256:" + "e" * 64)
    assert binding.signed_policy_matches(reviewed) is True
    bad = deepcopy(reviewed)
    bad["before_sha256"]["root_policy_canonical"] = "0" * 64
    with pytest.raises(PermissionError, match="ROOT_BYTES_DO_NOT_MATCH"):
        binding.signed_policy_matches(bad)
    assert original_paths[0] != original_paths[1]


def test_existing_systemd_manager_links_only_exact_source_units_then_timer_last():
    from pathlib import Path
    source = Path(__file__).resolve().parents[2]
    files = {name: (source / name).read_bytes() for name in (
        root.SOURCE_SERVICE, root.SOURCE_TIMER)}
    units = root.DiscoverySystemUnits.reviewed(files)
    names = root.ROOT_SYSTEM_UNITS
    installed = {}
    actions = []
    def status(name):
        if name not in installed:
            return {"LoadState": "not-found", "ActiveState": "inactive",
                    "UnitFileState": "", "FragmentPath": ""}
        return {"LoadState": "loaded", "ActiveState": installed[name]["active"],
                "UnitFileState": installed[name]["state"],
                "FragmentPath": installed[name]["path"]}
    def systemctl(*args):
        actions.append(args)
        verb = args[0]
        if verb == "show":
            assert args[1] in names
            value = status(args[1])
            return "\n".join(k + "=" + v for k, v in value.items()).encode()
        if verb == "link":
            assert args[1:] == tuple(str(p) for p, _ in units.targets())
            assert not installed
            for name, (path, _) in zip(names, units.targets()):
                installed[name] = dict(path=str(path), state="linked", active="inactive")
        elif verb == "enable":
            assert args == ("enable", "--now", names[1])
            installed[names[1]].update(state="enabled", active="active")
        elif verb == "disable":
            assert args in (("disable", "--now", names[1]), ("disable", names[0]))
            installed.pop(args[-1], None)
        elif verb == "daemon-reload":
            assert args == ("daemon-reload",)
        else: raise AssertionError(args)
        return b""
    host = root.FixedLinkedDiscoverySystemd(units, systemctl)
    assert host.absent()
    host.link_only()
    assert host.linked()
    host.enable_timer_last()
    assert host.status(names[1])["ActiveState"] == "active"
    host.disable_and_unlink_exact()
    assert host.absent()
    writes = [args for args in actions if args[0] != "show"]
    assert writes == [
        ("link", *(str(p) for p, _ in units.targets())),
        ("enable", "--now", names[1]),
        ("disable", "--now", names[1]),
        ("disable", names[0]),
        ("daemon-reload",),
    ]
    # A foreign systemd unit cannot be disabled or unlinked by this release.
    installed[names[0]] = dict(path="/foreign", state="enabled", active="active")
    n = len(actions)
    with pytest.raises(PermissionError, match="FOREIGN_SYSTEMD_UNIT"):
        host.disable_and_unlink_exact()
    assert [v for v in actions[n:] if v[0] != "show"] == []


def test_fixed_sharepoint_sidecar_resolves_one_immutable_isolated_compose_and_exact_rollback():
    image = "sha256:" + "9" * 64
    source = "c" * 40
    sidecar = root.FixedSharePointSidecar(image, source)
    resolved = {
        "services": {"sharepoint-site-control": {
            "image": image,
            "container_name": "jason-sharepoint-site-control",
            "user": "1000:1000",
            "read_only": True, "pull_policy": "never",
            "privileged": False, "ports": [], "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "volumes": [
                {"type": "bind", "source": "/protected/boundary.sqlite3",
                 "target": "/run/jason-boundaries/clients.sqlite3", "read_only": True},
                {"type": "bind", "source": "/protected/approle",
                 "target": "/run/jason-secrets/openbao/sharepoint", "read_only": True},
                {"type": "bind", "source": "/protected/control-token",
                 "target": "/run/jason-secrets/sharepoint-control", "read_only": True},
                {"type": "volume", "source": "jason-sharepoint-site-state",
                 "target": "/var/lib/jason/sharepoint", "read_only": False},
            ],
        }},
        "networks": {
            "core": {"external": True, "name": "jason-core"},
            "observability": {"external": True, "name": "jason-observability"},
        },
    }
    observed = {}
    calls = []
    def inspect(name):
        assert name == "jason-sharepoint-site-control"
        return deepcopy(observed) if observed else None
    def run(*command):
        calls.append(command)
        if "compose" in command:
            assert command[:6] == sidecar.compose_args()
            assert command[-5:] == ("up", "-d", "--no-deps", "--pull", "never", "sharepoint-site-control")[-5:]
            observed.update({
                "Name": "/jason-sharepoint-site-control",
                "Id": "8" * 64, "Image": image,
                "Config": {"Labels": {
                    "com.docker.compose.project": "jason-sharepoint-site-control",
                    "com.docker.compose.service": "sharepoint-site-control"}},
                "State": {"Running": True},
            })
        else:
            assert command == ("/usr/bin/docker", "rm", "-f", "8" * 64)
            observed.clear()
    assert sidecar.resolve(resolved)
    assert sidecar.state(inspect) == "original"
    assert sidecar.image_attested(lambda name: {
        "Id": image, "Config": {"Labels": {
            "org.opencontainers.image.revision": source,
        }}}) is True
    with pytest.raises(PermissionError, match="IMAGE_SOURCE_NOT_ATTESTED"):
        sidecar.image_attested(lambda name: {
            "Id": image, "Config": {"Labels": {
                "org.opencontainers.image.revision": "f" * 40,
            }}})
    sidecar.install(inspect=inspect, run=run, compose_config=resolved,
                    image_inspect=lambda name: {
                        "Id": image, "Config": {"Labels": {
                            "org.opencontainers.image.revision": source}}})
    assert sidecar.state(inspect) == "installed"
    sidecar.rollback(inspect=inspect, run=run)
    assert sidecar.state(inspect) == "original"
    assert len(calls) == 2
    for mutation in ("image", "security_opt", "volumes", "networks", "ports"):
        candidate = deepcopy(resolved)
        if mutation == "image":
            candidate["services"]["sharepoint-site-control"]["image"] = "sha256:" + "7" * 64
        elif mutation == "security_opt":
            candidate["services"]["sharepoint-site-control"]["security_opt"] = []
        elif mutation == "volumes":
            candidate["services"]["sharepoint-site-control"]["volumes"].append({
                "type":"bind", "source":"/foreign", "target":"/foreign"})
        elif mutation == "networks":
            candidate["networks"]["other"] = {"external": True, "name": "foreign"}
        else:
            candidate["services"]["sharepoint-site-control"]["ports"] = ["9582:9582"]
        with pytest.raises(PermissionError):
            sidecar.resolve(candidate)
    observed.update({
        "Name": "/jason-sharepoint-site-control",
        "Id": "8" * 64, "Image": "sha256:" + "7" * 64,
        "Config": {"Labels": {}},
        "State": {"Running": True},
    })
    with pytest.raises(PermissionError, match="FOREIGN_ROLLBACK"):
        sidecar.rollback(inspect=inspect, run=run)
    assert observed["Id"] == "8" * 64


def test_fixed_runtime_sharepoint_adds_only_reviewed_volume_env_and_exact_rollback_slot():
    from tools import deploy_live_container as native
    img = "sha256:" + "d" * 64
    source = "c" * 40
    scope_hash = "a" * 64
    plan = root.FixedSharePointRuntime(img, source, scope_hash)
    args = plan.reviewed_arguments()
    assert args[:6] == [
        "--live", "jason-runtime", "--image", img,
        "--rollback", "jason-runtime-rollback-objective-" + scope_hash[:16]]
    assert "--preserve-exact-process" in args
    assert "--health-runtime" in args
    assert "--add-readonly-bind" in args
    assert "--release-scope-sha256" in args
    calls = []
    lifecycle = native.DeploymentLifecycle(
        before_original_stop=lambda:None, after_candidate_start=lambda:None,
        before_rollback_stop=lambda:None,
        after_original_restore=lambda:None,
        caller_owns_rollback=True, caller_owns_readiness=True)
    def fake_deploy(options, *, lifecycle, trusted_named_volumes):
        calls.append((options, trusted_named_volumes))
        assert trusted_named_volumes == ((
            "jason-sharepoint-site-state", "/var/lib/jason/sharepoint", False),)
        return 0
    def image_inspect(value):
        assert value == img
        return {"Id": img, "Config": {"Labels": {
            "org.opencontainers.image.revision": source}}}
    assert plan.clone_with_existing_native_lifecycle(
        deploy=fake_deploy, lifecycle=lifecycle,
        image_inspect=image_inspect) == 0
    assert calls[0][0] == args
    with pytest.raises(PermissionError, match="SOURCE_PINNED_RUNTIME"):
        plan.clone_with_existing_native_lifecycle(
            deploy=fake_deploy, lifecycle=lifecycle,
            image_inspect=lambda value: {
                "Id": img, "Config":{"Labels":{
                    "org.opencontainers.image.revision":"f"*40}}})
    assert len(calls) == 1
    unsafe_lifecycle = native.DeploymentLifecycle(
        lambda:None,lambda:None,lambda:None,lambda:None)
    with pytest.raises(PermissionError, match="EXACT_NATIVE_RETAINED"):
        plan.clone_with_existing_native_lifecycle(
            deploy=fake_deploy, lifecycle=unsafe_lifecycle,
            image_inspect=image_inspect)


def test_grafana_native_same_image_retained_clone_requires_actual_image_and_readback():
    from tools import deploy_live_container as native
    original_image = "sha256:" + "7" * 64
    m = root.FixedSharePointGrafana(original_image, "c"*40, "f"*64)
    args = m.reviewed_arguments()
    assert args[:6] == [
        "--live", "jason-grafana", "--image", original_image,
        "--rollback", "jason-grafana-rollback-objective-" + "f"*16]
    assert ("GF_DATAPROXY_SEND_USER_HEADER=true" in args
            and args.count("--set-env") == 1)
    assert "--preserve-exact-process" in args
    lc = native.DeploymentLifecycle(
        lambda:None,lambda:None,lambda:None,lambda:None,
        caller_owns_rollback=True,caller_owns_readiness=True)
    record = {"Image": original_image, "State":{"Running":True}}
    seen = []
    def deploy(args, lifecycle):
        seen.append(list(args))
        assert lifecycle is lc
        return 0
    assert m.clone_with_existing_native_lifecycle(
        deploy=deploy,lifecycle=lc,
        current_inspect=lambda name:record,
        local_image_inspect=lambda image:{"Id":original_image}) is record
    assert seen == [args]
    for changed in (
        {"Image":"sha256:"+"8"*64, "State":{"Running":True}},
        {"Image":original_image, "State":{"Running":False}},
    ):
        with pytest.raises(PermissionError, match="GRAFANA_ORIGINAL_IMAGE_CHANGED"):
            m.clone_with_existing_native_lifecycle(
                deploy=deploy,lifecycle=lc,
                current_inspect=lambda name:changed,
                local_image_inspect=lambda image:{"Id":original_image})
    assert seen == [args]

def test_manual_scope_has_no_timer_or_grafana_effect_and_requires_live_acceptance():
    sample = scope("manual")
    assert root.scope_steps(sample) == root.MANUAL_STEPS
    assert "discovery_timer" not in root.MANUAL_STEPS
    assert "grafana_controls" not in root.MANUAL_STEPS
    assert root.intent_material(sample, REFERENCE)["steps"] == list(root.MANUAL_STEPS)
    for change in (
        {"activation_mode": "scheduled"},
        {"discovery_timer": "*-*-* 04:30:00 America/New_York"},
        {"root_policy_additions": {"allowed_running_containers": [package.CONTAINER],
                                  "allowed_system_units": [package.TIMER]}},
    ):
        invalid = dict(sample, **change)
        with pytest.raises(PermissionError):
            root.validate_scope(invalid)
    port = PrivateRootPort(sample, REFERENCE)
    port.final_acceptance_valid = lambda scope, reference: False
    with pytest.raises(PermissionError, match="MANUAL_READER_LIVE_ACCEPTANCE_REQUIRED"):
        root.transact_exact(sample, REFERENCE, io=port)
    assert set(port.states.values()) == {"original"}
    assert "apply:discovery_timer" not in port.events
    assert "apply:grafana_controls" not in port.events
    port = PrivateRootPort(sample, REFERENCE)
    port.final_acceptance_valid = lambda scope, reference: True
    result = root.transact_exact(sample, REFERENCE, io=port)
    assert result["steps"] == list(root.MANUAL_STEPS)
    assert set(port.states.values()) == {"installed"}


def test_manual_reader_scope_is_bound_to_exact_configuration():
    from pathlib import Path
    source = Path(__file__).resolve().parents[2]
    values = {name: (source / name).read_bytes() for name in (
        root.SOURCE_READER, root.SOURCE_COMPOSE, root.SOURCE_SERVICE, root.SOURCE_TIMER)}
    assert root.reviewed_site_control_sources(scope("manual"), values.__getitem__)["reader"]["activation_mode"] == "manual"
    with pytest.raises(PermissionError, match="REVIEWED_AOT_SITE_CONFIG"):
        root.reviewed_site_control_sources(scope("scheduled"), values.__getitem__)

def test_manual_discovery_uses_existing_exact_nonroot_sidecar_only():
    review = scope("manual")
    sidecar = root.FixedSharePointSidecar(review["candidate_sidecar_image"], review["source_sha"])
    item = {"Name": "/jason-sharepoint-site-control", "Id": "8" * 64,
            "Image": sidecar.image_id, "State": {"Running": True},
            "Config": {"Labels": {"com.docker.compose.project": "jason-sharepoint-site-control",
                                  "com.docker.compose.service": "sharepoint-site-control"}}}
    calls = []
    def capture(*args):
        calls.append(args)
        return "SHAREPOINT_DISCOVERY_SUCCEEDED sites_seen=2"
    kwargs = dict(inspect=lambda name: deepcopy(item), capture=capture,
                  image_inspect=lambda image: {"Id": image, "Config": {"Labels": {
                      "org.opencontainers.image.revision": sidecar.source_sha}}})
    assert sidecar.discover_once(review, **kwargs)
    assert calls == [("/usr/bin/docker", "exec", "--user", "1000:1000", item["Id"],
                      "python", "/app/tools/sharepoint_site_access_service.py", "discover")]
    with pytest.raises(PermissionError, match="EXACT_MANUAL_DISCOVERY_SCOPE"):
        sidecar.discover_once(scope("scheduled"), **kwargs)
    with pytest.raises(PermissionError, match="MANUAL_DISCOVERY_READBACK_REQUIRED"):
        sidecar.discover_once(review, **dict(kwargs, capture=lambda *args: "unverified"))


def test_manual_root_policy_binding_preserves_every_existing_unit():
    from tools import owner_objective_current_install_plan as p
    from hashlib import sha256
    prior = {"schema_version": "1.0", "allowed_running_containers": ["prior"],
             "allowed_system_units": ["prior.timer"]}
    raw = (json.dumps(prior, indent=2, sort_keys=True) + "\n").encode()
    native = (json.dumps({"schema_version": "3.0", "per_release_review_required": True,
              "file_sha256": {"desired_state": sha256(raw).hexdigest()}},
              indent=2, sort_keys=True) + "\n").encode()
    images = {p.HOST_POLICY: raw, p.NATIVE_POLICY: native}
    binding = root.RootPolicyBinding.observed(
        lambda path, uid, mode, fixed_read=False: images[path], mode="manual")
    assert binding.signed_policy_matches(scope("manual"))
    assert json.loads(binding.desired_after)["allowed_system_units"] == prior["allowed_system_units"]
    with pytest.raises(PermissionError):
        binding.signed_policy_matches(scope("scheduled"))


def test_exact_site_receipt_binds_original_signed_plan_and_cas():
    review = scope("manual")
    plan = root.SignedSharePointPlan(
        source_sha=review["source_sha"], reviewed_sha=review["source_sha"],
        rollback_sha=review["rollback_sha"], owner_policy=b'{}',
        native_config=b'{}', reviewed_scope=review)
    reader = dict(package.READER)
    before = {"site_id": review["exact_site_id"], "site_url": review["exact_site_url"],
              "revision": 1, "enabled": False, "enabled_site_count": 0}
    receipt = json.loads(root.exact_site_receipt(plan, REFERENCE, reader, before))
    assert receipt["scope_sha256"] == plan.digest
    assert receipt["original_claim"] == REFERENCE
    assert receipt["enabled"] is True and receipt["expected_revision"] == 1
    installed = dict(before, revision=2, enabled=True, enabled_site_count=1)
    rollback = json.loads(root.exact_site_receipt(plan, REFERENCE, reader, installed, rollback=True))
    assert rollback["scope_sha256"] == plan.digest and rollback["enabled"] is False
    assert rollback["expected_revision"] == 2
    with pytest.raises(PermissionError):
        root.exact_site_receipt(plan, REFERENCE, reader, dict(before, enabled_site_count=1))


def test_fixed_sidecar_site_readback_pins_exact_image_container_and_site():
    review = scope("manual")
    sidecar = root.FixedSharePointSidecar(review["candidate_sidecar_image"], review["source_sha"])
    container = {"Name": "/jason-sharepoint-site-control", "Id": "8" * 64,
                 "Image": sidecar.image_id, "State": {"Running": True},
                 "Config": {"Labels": {"com.docker.compose.project": "jason-sharepoint-site-control",
                                       "com.docker.compose.service": "sharepoint-site-control"}}}
    value = {"site_id": review["exact_site_id"], "site_url": review["exact_site_url"],
             "revision": 1, "enabled": False, "enabled_site_count": 0}
    calls = []
    def capture(*args):
        calls.append(args)
        return json.dumps(value)
    kwargs = dict(inspect=lambda name: deepcopy(container), capture=capture,
                  image_inspect=lambda image: {"Id": image, "Config": {"Labels": {
                      "org.opencontainers.image.revision": sidecar.source_sha}}})
    assert sidecar.site_readback(review, **kwargs) == value
    assert calls[-1][-1] == "root-site-status"
    assert sidecar.site_readback(review, **kwargs, apply_original_root_receipt=True) == value
    assert calls[-1][-1] == "apply-root-site-decision"
    value["enabled_site_count"] = 1
    with pytest.raises(PermissionError, match="ONLY_EXACT_ACCOUNTING_SITE"):
        sidecar.site_readback(review, **kwargs)
