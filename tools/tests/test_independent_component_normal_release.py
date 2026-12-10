"""Current-policy component adapter: legacy Root pins must remain unchanged."""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from implementation.kernel.signed_owner_release import canonical
from tools import independent_component_release as old
from tools import independent_component_normal_release as normal
from tools.tests.test_independent_component_release import fixture as legacy_fixture, Host
from tools.tests.test_independent_component_host_adapter import (
    host as legacy_host, FakeRunner)


def setup(tmp_path):
    root, m = legacy_fixture(tmp_path)
    release_policy = b'{"production_freeze":false,"release_approval_channel":"signed_teams_owner_only","schema_version":"1.0"}'
    (root / "control/normal-release-policy.json").write_bytes(release_policy)
    (root / "control/production-deployment-freeze").unlink()
    m["schema_version"] = "2.0"
    m.pop("freeze_sha256")
    m["release_policy_sha256"] = sha256(release_policy).hexdigest()
    scope = {k: m[k] for k in old.SCOPE_FIELDS}
    m["scope_sha256"] = sha256(canonical(scope)).hexdigest()
    bundle = root / "releases" / m["candidate_sha"]
    (bundle / "manifest.json").write_text(json.dumps(m))
    (bundle / "scope.json").write_text(json.dumps(scope))
    return root,m


def reference():
    return dict(approval_id="planapproval-objective-"+"4"*32,
                plan_fingerprint="5"*64, step_index=0,
                claim_id="6"*64, owner_evidence_sha256="7"*64)


def controller(root,h,verification=None):
    return normal.NormalComponentController(
        root=root,host_transaction=h.host_transaction,
        freeze_transaction=h.freeze_transaction,
        verify_protected=h.protected,verify_source_and_ci=h.source,
        verify_image=h.image,observe_component=h.observe,
        activate_component=h.activate,restore_component=h.restore,
        verify_component=h.verify_component,production=False,
        trusted_public_key=None,
        teams_verify=verification if verification is not None
        else lambda m,ref,*,historical: ref)


def test_legacy_controller_remains_original_hash_and_strict_schema():
    p=Path(old.__file__)
    assert sha256(p.read_bytes()).hexdigest()=="1e6f981344f6bfb87977f2d3f4c5e76875447efd78aba03a8968ba94240bd4c7"
    assert sha256(Path(__import__("tools.independent_component_host_adapter",fromlist=["x"]).__file__).read_bytes()).hexdigest()=="36f667fd53c2410a902772d3fae7cec7b08f89f99d71f71009c5a8f8029dedce"


def test_normal_manifest_reuses_scoped_boundary_and_only_root_policy(tmp_path):
    root,m=setup(tmp_path)
    normal.manifest_valid(m)
    old.validate_scope(m,{k:m[k] for k in old.SCOPE_FIELDS})
    assert normal.policy_bytes(production=False,root=root)
    with pytest.raises(old.ComponentReleaseDenied,match="SCHEMA"):
        changed=dict(m,schema_version="1.0")
        normal.manifest_valid(changed)


def test_requires_native_verifier_and_rejects_mismatched_original_claim(tmp_path):
    root,m=setup(tmp_path)
    h=Host()
    with pytest.raises(old.ComponentReleaseDenied,match="SIGNED_TEAMS_ROOT_HANDLER"):
        normal.NormalComponentController(
            root=root,host_transaction=h.host_transaction,
            freeze_transaction=h.freeze_transaction,verify_protected=h.protected,
            verify_source_and_ci=h.source,verify_image=h.image,
            observe_component=h.observe,activate_component=h.activate,
            restore_component=h.restore,verify_component=h.verify_component,
            production=False,teams_verify=None)
    assert list((root/"receipts").iterdir())==[]
    bad=controller(root,h,lambda m,ref,*,historical: dict(ref,claim_id="8"*64))
    with pytest.raises(old.ComponentReleaseDenied,match="SIGNED_TEAMS_CLAIM_CHANGED"):
        bad.promote(m,reference())
    assert h.installed is None


def test_signed_teams_one_component_acceptance_and_no_freeze_file(tmp_path):
    root,m=setup(tmp_path)
    h=Host()
    h.verified=[]
    def verify(m,ref,*,historical):
        h.verified.append(historical)
        return ref
    c=controller(root,h,verify)
    result=c.promote(m,reference())
    assert result["status"]=="component_accepted"
    assert h.verified==[False]
    assert h.installed==m["candidate_sha"]
    journal=json.loads(next((root/"receipts").iterdir()).read_text())
    assert journal["authority_kind"]=="verified_original_teams_plan"
    assert journal["teams_claim"]==reference()
    assert "signed_owner_proof" not in journal and "freeze_sha256" not in journal
    assert not (root/"control/production-deployment-freeze").exists()
    with pytest.raises(old.ComponentReleaseDenied,match="ROLLBACK_NOT_CURRENT"):
        c.promote(m,reference())


def test_signed_teams_failure_rollback_uses_retained_claim_only(tmp_path):
    root,m=setup(tmp_path)
    h=Host()
    h.fail_acceptance=True
    h.fail_restore=True
    history=[]
    c=controller(root,h,lambda m,ref,*,historical: (
        history.append(historical) or ref))
    with pytest.raises(old.ComponentReleaseDenied,match="COMPONENT_NORMAL_ACCEPTANCE"):
        c.promote(m,reference())
    journal=json.loads(next((root/"receipts").iterdir()).read_text())
    assert journal["state"]=="started" and journal["teams_claim"]==reference()
    h.fail_acceptance=False
    h.fail_restore=False
    assert c.recover_interrupted_rollback()["status"]=="component_rollback_verified"
    assert history==[False,True]
    assert h.installed is None


def test_policy_drift_and_broken_required_peer_fail_before_mutation(tmp_path):
    root,m=setup(tmp_path)
    h=Host()
    (root/"control/normal-release-policy.json").write_text(
        '{"production_freeze":true,"release_approval_channel":"signed_teams_owner_only","schema_version":"1.0"}')
    with pytest.raises(old.ComponentReleaseDenied,match="ROOT_POLICY"):
        controller(root,h).promote(m,reference())
    assert h.installed is None
    policy=b'{"production_freeze":false,"release_approval_channel":"signed_teams_owner_only","schema_version":"1.0"}'
    (root/"control/normal-release-policy.json").write_bytes(policy)
    def protected():
        peers=h.protected()
        peers["jason-runtime"]["running"]=False
        return peers
    c=normal.NormalComponentController(
        root=root,host_transaction=h.host_transaction,
        freeze_transaction=h.freeze_transaction,verify_protected=protected,
        verify_source_and_ci=h.source,verify_image=h.image,
        observe_component=h.observe,activate_component=h.activate,
        restore_component=h.restore,verify_component=h.verify_component,
        production=False,teams_verify=lambda m,ref,*,historical:ref)
    with pytest.raises(old.ComponentReleaseDenied,match="PROTECTED_HEALTH"):
        c.promote(m,reference())


def test_optional_shadow_stopped_state_preserved(tmp_path):
    root,m=setup(tmp_path)
    h=Host()
    def protected():
        peers=h.protected()
        peers["jason-pmv4-shadow-gateway"]["running"]=False
        peers["jason-pmv4-shadow-gateway"]["health"]="unhealthy"
        return peers
    c=normal.NormalComponentController(
        root=root,host_transaction=h.host_transaction,
        freeze_transaction=h.freeze_transaction,verify_protected=protected,
        verify_source_and_ci=h.source,verify_image=h.image,
        observe_component=h.observe,activate_component=h.activate,
        restore_component=h.restore,verify_component=h.verify_component,
        production=False,teams_verify=lambda m,ref,*,historical:ref)
    assert c.promote(m,reference())["status"]=="component_accepted"
    assert "jason-pmv4-shadow-gateway" not in h.call_log


def test_host_normal_policy_unchanged_across_transaction(tmp_path):
    runner=FakeRunner()
    host=legacy_host(tmp_path,runner)
    policy=tmp_path/"control/normal-release-policy.json"
    policy.parent.mkdir()
    raw=b'{"production_freeze":false,"release_approval_channel":"signed_teams_owner_only","schema_version":"1.0"}'
    policy.write_bytes(raw)
    normal_host=normal.NormalComponentHost(
        production=False, runner=runner,host_guard=host.host_guard,
        profile_path=host.profile_path,ci_path=host.ci_path)
    with normal_host.freeze_transaction(sha256(raw).hexdigest()):
        assert policy.read_bytes()==raw
    with pytest.raises(old.ComponentReleaseDenied,match="HOST_POLICY_CHANGED"):
        with normal_host.freeze_transaction(sha256(raw).hexdigest()):
            policy.write_bytes(raw+b" ")


# Exercise the actual canonical Root store and cryptographic gateway verifier.
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools.pmv4_teams_objective_admission import TeamsObjectiveDenied
from test_pmv4_teams_objective_admission import case, NOW


class NativeHost(Host):
    def __init__(self, component="financial-statements"):
        super().__init__()
        self.component, self.locked = component, False

    def _profile(self, component):
        if component != self.component:
            raise old.ComponentReleaseDenied("COMPONENT_HOST_PROFILE_NOT_APPROVED")
        return {"project": "jason-" + component, "service": component}

    source_and_ci = Host.source

    @contextmanager
    def host_transaction(self):
        with super().host_transaction():
            self.locked = True
            try:
                yield
            finally:
                self.locked = False


@pytest.fixture
def native_case(tmp_path, case):
    enrolled, envelope, sign, verify = case
    root, manifest = setup(tmp_path)
    host = NativeHost()
    private = tmp_path / "native-store"
    private.mkdir(mode=0o700)
    store = RootObjectiveStore(root=private, production=False)
    options = dict(
        store=store, authenticator=verify.ports["authenticator"],
        allowed_machine_identities=verify.ports["allowed_machine_identities"],
        production=False, host=host, root=root)
    action = normal.IndependentComponentObjective(manifest, "b" * 64, **options)
    profile = action.profile
    material = deepcopy(enrolled["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0],
                             "principal_id": "jason-autonomy-worker"}]
    material["scope"]["allowed_capabilities"] = [normal.CAPABILITY]
    material["scope"]["expires_at"] = (NOW + timedelta(minutes=10)).isoformat()
    ports = {**verify.ports, "allowed_components": frozenset({manifest["component_id"]}),
             "registered_profiles": (profile,)}
    registry = {key: ports[key] for key in
                ("policy_digest", "allowed_components", "registered_profiles")}
    aid = enrolled["approval_id"]
    staged = store.stage(approval_id=aid, material=material,
        at=NOW-timedelta(seconds=10), native_preflight=lambda _: action.preflight(
            step_index=0, after_attempt=False),
        allowed_requesters=frozenset({"jason-autonomy-worker"}), **registry)
    store.record_delivery(approval_id=aid,
        provider_message_id=enrolled["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    args = dict(approval_id=aid, step_index=0, signed_envelope=envelope, at=NOW,
                verify_ports=ports, native_preflight=lambda *a: True)
    claim = store.claim(**args)

    def reauthorize():
        assert host.locked
        return store.claim(**args, readback_only=True)

    return dict(root=root, manifest=manifest, host=host, store=store, action=action,
                options=options, claim=claim, args=args, reauthorize=reauthorize)


def test_native_component_preparation_maps_scope_and_manifest_explicitly(native_case):
    c = native_case
    m = c["manifest"]
    scope, profile = normal.prepare_reviewed_scope(
        component_id=m["component_id"], candidate_sha=m["candidate_sha"],
        reviewed_sha=m["candidate_sha"], rollback_sha=m["rollback_sha"],
        policy_digest="b" * 64, **c["options"])
    assert old.digest(old.canonical(scope)) == m["scope_sha256"]
    assert old.digest(old.canonical(m)) != m["scope_sha256"]
    row = c["store"].retain_reviewed_offer(scope=scope, profile=profile, at=NOW)
    loaded = normal.load_reviewed_offer(row, "b" * 64, **c["options"])
    assert loaded.profile == c["action"].profile
    assert c["host"].installed is None
    with pytest.raises(old.ComponentReleaseDenied, match="RETAINED_NATIVE_SCOPE"):
        normal.load_reviewed_offer({**row, "scope": m}, "b" * 64, **c["options"])
    with pytest.raises(old.ComponentReleaseDenied, match="RETAINED_OFFER_CHANGED"):
        bad = deepcopy(row)
        bad["profile"]["steps"][0]["arguments"]["manifest_sha256"] = "9" * 64
        normal.load_reviewed_offer(bad, "b" * 64, **c["options"])


def test_native_component_original_signed_claim_reaches_canonical_terminal(native_case):
    c = native_case
    action, host, store, claim = (c[k] for k in ("action", "host", "store", "claim"))
    assert action.prove_unattempted(claim) is True
    action.execute(claim, reauthorize=c["reauthorize"])
    assert action.prove_unattempted(claim) is False
    outcome = store.complete_from_native_readback(
        approval_id=claim["approval_id"], step_index=0, native_readback=action.readback)
    assert outcome["status"] == "verified"
    assert store.status(approval_id=claim["approval_id"])["state"] == "verified_complete"
    assert action.readback(claim) == outcome
    assert action.readback(claim) == outcome
    duplicate = store.claim(**c["args"], readback_only=True)
    assert duplicate["already_verified"] is True
    assert host.call_log.count("activate") == 1
    assert not (c["root"] / "control/production-deployment-freeze").exists()


@pytest.mark.parametrize("fault", ["expired", "revoked", "foreign_profile", "changed_claim",
                                  "forged_original_signature", "unenrolled_component"])
def test_native_component_authorization_faults_never_reach_effects(native_case, fault):
    c = native_case
    action, host, store, claim = (c[k] for k in ("action", "host", "store", "claim"))
    reauthorize = c["reauthorize"]
    if fault == "expired":
        reauthorize = lambda: store.claim(**{**c["args"], "at": NOW+timedelta(days=1)},
                                         readback_only=True)
    elif fault == "revoked":
        store.revoke_from_root(approval_id=claim["approval_id"],
                               verified_revocation_sha256="5" * 64)
    elif fault == "foreign_profile":
        claim = deepcopy(claim)
        claim["step_material"]["arguments"]["native_profile_sha256"] = "1" * 64
    elif fault == "changed_claim":
        reauthorize = lambda: {**claim, "claim_id": "9" * 64}
    elif fault == "forged_original_signature":
        path = store._plan(claim["approval_id"]) / "verified-decision.json"
        record = store._read(path)
        record["signed_envelope"]["signature"] = "not-a-signature"
        path.write_text(json.dumps(record))
    else:
        host.component = "unrelated-enrolled-component"
        with pytest.raises(old.ComponentReleaseDenied, match="PROFILE_NOT_APPROVED"):
            normal.IndependentComponentObjective(c["manifest"], "b" * 64, **c["options"])
        return
    with pytest.raises(PermissionError):
        action.execute(claim, reauthorize=reauthorize)
    assert host.installed is None and "activate" not in host.call_log
    assert list((c["root"] / "receipts").iterdir()) == []


def test_native_component_before_effects_failure_reuses_unchanged_live_claim(native_case):
    c = native_case
    c["host"].busy = True
    with pytest.raises(old.ComponentReleaseDenied, match="HOST_RELEASE_BUSY"):
        c["action"].execute(c["claim"], reauthorize=c["reauthorize"])
    c["host"].busy = False
    assert c["action"].prove_unattempted(c["claim"]) is True
    c["action"].execute(c["claim"], reauthorize=c["reauthorize"])
    assert c["host"].call_log.count("activate") == 1


def test_native_component_interruption_uses_original_historical_claim_for_rollback(native_case):
    c = native_case
    host, action, claim = (c[k] for k in ("host", "action", "claim"))
    host.fail_acceptance = host.fail_restore = True
    with pytest.raises(old.ComponentReleaseDenied, match="ACCEPTANCE"):
        action.execute(claim, reauthorize=c["reauthorize"])
    before = host.call_log.count("restore")
    with pytest.raises(old.ComponentReleaseDenied, match="NOT_TERMINAL"):
        action.readback(claim)
    assert host.call_log.count("restore") == before  # observation has no effects
    host.fail_restore = host.fail_acceptance = False
    with pytest.raises(TeamsObjectiveDenied, match="EXPIRED"):
        c["store"].claim(**{**c["args"], "at": NOW+timedelta(days=1)}, readback_only=True)
    assert action.recover_interrupted()["status"] == "component_rollback_verified"
    outcome = action.readback(claim)
    assert outcome["status"] == "verified_rolled_back"
    assert len(outcome["native_result_sha256"]) == 64
    assert host.installed is None and host.call_log.count("activate") == 1


def test_providerless_bundle_uses_original_validator(tmp_path):
    root, m = setup(tmp_path)
    bundle = root / "releases" / m["candidate_sha"]
    m["provider_scope"] = {key: ("none" if key == "provider" else "")
                           for key in old.PROVIDER_FIELDS}
    m["boundary_sha256"] = "0" * 64
    (bundle / "boundary.sqlite3").unlink()
    scope = {key: m[key] for key in old.SCOPE_FIELDS}
    m["scope_sha256"] = old.digest(old.canonical(scope))
    (bundle / "scope.json").write_text(json.dumps(scope))
    (bundle / "manifest.json").write_text(json.dumps(m))
    assert controller(root, Host()).promote(m, reference())["status"] == "component_accepted"


@pytest.mark.parametrize("prior_schema", ["1.0", "2.0"])
def test_prior_component_bundle_is_validated_before_new_effects(tmp_path, prior_schema):
    import shutil
    root, m = setup(tmp_path)
    candidate = root / "releases" / m["candidate_sha"]
    previous = root / "releases" / ("b" * 40)
    shutil.copytree(candidate, previous)
    prior = dict(m, candidate_sha="b" * 40)
    if prior_schema == "1.0":
        prior["schema_version"] = "1.0"
        prior["freeze_sha256"] = prior.pop("release_policy_sha256")
    prior_scope = {key: prior[key] for key in old.SCOPE_FIELDS}
    prior["scope_sha256"] = old.digest(old.canonical(prior_scope))
    (previous / "scope.json").write_text(json.dumps(prior_scope))
    (previous / "manifest.json").write_text(json.dumps(prior))
    m["rollback_sha"] = prior["candidate_sha"]
    m["rollback_mode"] = "restore-prior-component-only"
    scope = {key: m[key] for key in old.SCOPE_FIELDS}
    m["scope_sha256"] = old.digest(old.canonical(scope))
    (candidate / "scope.json").write_text(json.dumps(scope))
    (candidate / "manifest.json").write_text(json.dumps(m))
    (root / "active" / (m["component_id"] + ".json")).write_text(json.dumps({
        "component_id": m["component_id"], "candidate_sha": prior["candidate_sha"],
        "manifest_sha256": old.digest(old.canonical(prior))}))
    host = Host()
    host.installed = prior["candidate_sha"]
    c = controller(root, host)
    c.readiness(m)
    (previous / "config.json").write_text('{"changed":"unreviewed rollback"}')
    with pytest.raises(old.ComponentReleaseDenied, match="BUNDLE_DRIFT"):
        c.promote(m, reference())
    assert "activate" not in host.call_log


@pytest.mark.parametrize("fault", [
    None, "wrong_image_same_source", "config_mount", "environment",
    "writable_configuration", "network", "security",
])
def test_normal_host_verifies_exact_live_image_configuration_and_isolation(tmp_path, fault):
    from types import SimpleNamespace

    class LiveRunner(FakeRunner):
        def __call__(self, args, **kwargs):
            if "config" in args:
                result = super().__call__(args, **kwargs)
                self.desired = json.loads(result.stdout)
                service = self.desired["services"]["financial-statements"]
                service["environment"] = {"JASON_SUPPORTED_SETTING": "reviewed"}
                service["security_opt"] = ["no-new-privileges:true"]
                return SimpleNamespace(returncode=0, stdout=json.dumps(self.desired))
            if "ps" in args:
                return SimpleNamespace(returncode=0, stdout="single-component-id\n")
            if "image" in args:
                return SimpleNamespace(returncode=0, stdout=json.dumps([{
                    "Id": "sha256:" + "f" * 64, "Config": {"Env": []}}]))
            if "inspect" in args:
                service = self.desired["services"]["financial-statements"]
                row = {
                    "Image": service["image"],
                    "Config": {"User": "1000:1000", "Env": ["JASON_SUPPORTED_SETTING=reviewed"],
                        "Labels": {"com.docker.compose.project": "jason-financial-statements",
                                   "com.docker.compose.service": "financial-statements",
                                   "com.aot.jason.source_revision": "a" * 40}},
                    "HostConfig": {"ReadonlyRootfs": True, "Privileged": False,
                                   "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges:true"]},
                    "State": {"Running": True, "Health": {"Status": "healthy"}},
                    "Mounts": [{"Type": "bind", "Source": v["source"],
                                "Destination": v["target"], "RW": not v["read_only"]}
                               for v in service["volumes"]],
                    "NetworkSettings": {"Networks": {"jason-core": {}}},
                }
                if fault == "wrong_image_same_source":
                    row["Image"] = "sha256:" + "9" * 64
                elif fault == "config_mount":
                    row["Mounts"][0]["Source"] = "/unreviewed/config.json"
                elif fault == "environment":
                    row["Config"]["Env"] = ["JASON_SUPPORTED_SETTING=unreviewed"]
                elif fault == "writable_configuration":
                    row["Mounts"][0]["RW"] = True
                elif fault == "network":
                    row["NetworkSettings"]["Networks"]["other-network"] = {}
                elif fault == "security":
                    row["HostConfig"]["Privileged"] = True
                return SimpleNamespace(returncode=0, stdout=json.dumps([row]))
            return super().__call__(args, **kwargs)

    runner = LiveRunner()
    old_host = legacy_host(tmp_path, runner)
    host = normal.NormalComponentHost(
        production=False, runner=runner, host_guard=old_host.host_guard,
        profile_path=old_host.profile_path, ci_path=old_host.ci_path)
    root, manifest = setup(tmp_path / "bundle")
    bundle = root / "releases" / manifest["candidate_sha"]
    if fault is None:
        assert host.verify_component(bundle, manifest) is True
    else:
        with pytest.raises(old.ComponentReleaseDenied, match="LIVE_"):
            host.verify_component(bundle, manifest)


def test_native_component_terminal_rollback_settles_once_in_existing_store(native_case):
    c = native_case
    host, action, claim = (c[key] for key in ("host", "action", "claim"))
    host.fail_acceptance = True
    with pytest.raises(old.ComponentReleaseDenied, match="ACCEPTANCE"):
        action.execute(claim, reauthorize=c["reauthorize"])
    host.fail_acceptance = False
    def finish():
        return c["store"].complete_from_native_readback(
            approval_id=claim["approval_id"], step_index=0, native_readback=action.readback)
    first = finish()
    assert first["status"] == "verified_rolled_back"
    assert finish() == first
    assert c["store"].status(approval_id=claim["approval_id"])["state"] == "verified_rolled_back"
    ports = c["args"]["verify_ports"]
    assert c["store"].historical_native_claim(
        approval_id=claim["approval_id"], step_index=0,
        signed_envelope=c["args"]["signed_envelope"], authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])[1] == first
    assert host.call_log.count("activate") == 1 and host.call_log.count("restore") == 1


def test_native_component_readback_rejects_changed_active_manifest_digest(native_case):
    c = native_case
    c["action"].execute(c["claim"], reauthorize=c["reauthorize"])
    path = c["root"] / "active" / (c["manifest"]["component_id"] + ".json")
    active = json.loads(path.read_text())
    active["manifest_sha256"] = "9" * 64
    path.write_text(json.dumps(active))
    with pytest.raises(old.ComponentReleaseDenied, match="ACTIVE_MANIFEST_CHANGED"):
        c["action"].readback(c["claim"])


def test_other_prepared_component_cannot_recover_another_components_transaction(native_case):
    c = native_case
    host, action, claim = (c[key] for key in ("host", "action", "claim"))
    host.fail_acceptance = host.fail_restore = True
    with pytest.raises(old.ComponentReleaseDenied, match="ACCEPTANCE"):
        action.execute(claim, reauthorize=c["reauthorize"])
    other = deepcopy(c["manifest"])
    other.update(component_id="second-component", compose_project="jason-second-component",
                 compose_service="second-component", candidate_sha="b" * 40)
    other["scope_sha256"] = old.digest(old.canonical(
        {key: other[key] for key in old.SCOPE_FIELDS}))
    other_host = NativeHost("second-component")
    independent = normal.IndependentComponentObjective(
        other, "b" * 64, **{**c["options"], "host": other_host})
    assert independent.recover_interrupted() == {
        "status": "other_component_pending", "production_mutation": False}
    assert "restore" not in other_host.call_log
    host.fail_acceptance = host.fail_restore = False
    assert action.recover_interrupted()["status"] == "component_rollback_verified"


def test_two_configured_components_use_same_worker_store_and_release_path(tmp_path, case, monkeypatch):
    """Disposable source acceptance; no Docker, provider calls or real approval."""
    import shutil
    from datetime import datetime
    from tools import owner_objective_root_worker as worker
    from implementation.kernel.native_release_selection import release_components
    original_enrollment, envelope, sign, verify = case
    root, first = setup(tmp_path / "first")
    second = deepcopy(first)
    second.update(component_id="second-component", compose_project="jason-second-component",
                  compose_service="second-component", candidate_sha="b" * 40)
    bundle = root / "releases" / second["candidate_sha"]
    shutil.copytree(root / "releases" / first["candidate_sha"], bundle)
    compose = (bundle / "compose.yaml").read_bytes().replace(
        b"financial-statements", b"second-component")
    (bundle / "compose.yaml").write_bytes(compose)
    second["compose_sha256"] = sha256(compose).hexdigest()
    scope = {key: second[key] for key in old.SCOPE_FIELDS}
    second["scope_sha256"] = old.digest(old.canonical(scope))
    (bundle / "scope.json").write_text(json.dumps(scope))
    (bundle / "manifest.json").write_text(json.dumps(second))
    private = tmp_path / "objectives"
    private.mkdir(mode=0o700)
    store = RootObjectiveStore(root=private, production=False)
    manifests = (first, second)
    hosts = {m["component_id"]: NativeHost(m["component_id"]) for m in manifests}
    options = dict(store=store, authenticator=verify.ports["authenticator"],
                   allowed_machine_identities=verify.ports["allowed_machine_identities"],
                   production=False, root=root)
    actions = []
    code_before = Path(normal.__file__).read_bytes()
    # Both candidates prepare before either candidate changes the host.
    for m in manifests:
        scope, profile = normal.prepare_reviewed_scope(
            component_id=m["component_id"], candidate_sha=m["candidate_sha"],
            reviewed_sha=m["candidate_sha"], rollback_sha=m["rollback_sha"],
            policy_digest="b" * 64, host=hosts[m["component_id"]], **options)
        offer = store.retain_reviewed_offer(scope=scope, profile=profile, at=NOW)
        actions.append(normal.load_reviewed_offer(
            offer, "b" * 64, host=hosts[m["component_id"]], **options))
    rows = [{"component_id": m["component_id"], "operation_type": "independent-component"}
            for m in manifests]
    config = dict(source_sha="c" * 40, policy_digest="b" * 64,
        requester_identity_id="jason-autonomy-worker", operations=["coordinated-release"],
        production_release_contract_version="2.0.0", release_components=rows,
        tenant_id="f7054323-d52b-4863-8c2f-1898f0b6077c",
        owner_oid="bee80bdc-ffb0-4c50-b453-c09d4d411f5f",
        owner_identity_id="person-entra-bee80bdcffb04c50b453c09d4d411f5f",
        activation_path=str(tmp_path / "activation.json"))
    assert worker.registered_release_components(config) == release_components(rows)
    registered = worker.RegisteredNativeOperations(tuple(
        worker.NativeOperationBinding(action.profile, action) for action in actions))
    ports = {**verify.ports, "allowed_components": frozenset(hosts),
             "registered_profiles": registered.profiles}
    registry = {key: ports[key] for key in
                ("policy_digest", "allowed_components", "registered_profiles")}
    context = store, registered, ports, {}, old.canonical
    activation = Path(config["activation_path"])
    activation.write_text(json.dumps({"ready": True, "source_sha": config["source_sha"]}))
    def root_read(path, *args, **kwargs):
        assert Path(path) == activation
        return activation.read_bytes()
    monkeypatch.setattr(worker, "root_read", root_read)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(worker, "datetime", Clock)
    for i, action in enumerate(actions, 1):
        aid = "planapproval-objective-" + str(i) * 32
        material = deepcopy(original_enrollment["material"])
        material["requests"] = [{**material["requests"][0],
            **action.profile.expected_steps()[0], "principal_id": "jason-autonomy-worker",
            "execution_id": "configured-release-" + str(i)}]
        material["scope"].update(plan_id="plan-" + aid, allowed_capabilities=[normal.CAPABILITY],
                                 expires_at=(NOW+timedelta(minutes=10)).isoformat())
        staged = worker.process(dict(schema_version="1.0", operation="stage",
            approval_id=aid, material=material), config, context)
        provider_message = "disposable-provider-message-" + str(i)
        store.record_delivery(approval_id=aid, provider_message_id=provider_message, **registry)
        envelope["message_id"] = "disposable-signed-click-" + str(i)
        envelope["interaction"].update(
            approval_id=aid, callback_reply_to_id=provider_message,
            channel_response_id=envelope["message_id"],
            selections={"card_challenge": staged["card_instance_challenge"]})
        sign()
        signed = deepcopy(envelope)
        request = dict(schema_version="1.0", operation="execute", approval_id=aid,
                       step_index=0, signed_envelope=signed, observation_id="a" * 32)
        outcome = worker.process(request, config, context)
        assert outcome["status"] == "verified"
        assert worker.process({**request, "operation": "readback"}, config, context) == outcome
        assert worker.process({**request, "operation": "receipt"}, config, context) == outcome
        assert worker.process(dict(schema_version="1.0", operation="status",
            approval_id=aid, observation_id="b" * 32), config, context)["state"] == "verified_complete"
    assert Path(normal.__file__).read_bytes() == code_before
    assert all(host.installed == m["candidate_sha"]
               and host.call_log.count("activate") == 1
               for m in manifests for host in (hosts[m["component_id"]],))
    assert config["production_release_contract_version"] == "2.0.0"


def test_fixed_native_loader_reaches_production_constructors_without_relocating_originals(
        tmp_path, monkeypatch):
    """Exercise installed-layout imports using disposable custody substitutes."""
    import importlib
    import os
    import stat
    import sys
    from types import SimpleNamespace
    from tools import owner_objective_root_worker as worker
    from tools import pmv4_host_release_guard as shared_guard

    repo = Path(__file__).resolve().parents[2]
    native = tmp_path / "native"
    trusted = tmp_path / "worker"
    originals = (
        "implementation/kernel/signed_owner_release.py",
        "tools/independent_component_release.py",
        "tools/independent_component_host_adapter.py",
    )
    workers = (
        "tools/independent_component_control_install_root.py",
        "tools/independent_component_normal_release.py",
        "implementation/kernel/native_release_selection.py",
    )
    paths = set()
    for base, names in ((native, originals), (trusted, workers)):
        for name in names:
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((repo / name).read_bytes())
            path.chmod(0o444)
            paths.add(path)
    profile_base = tmp_path / "profile"
    profile_base.mkdir()
    fixture_host = legacy_host(profile_base, FakeRunner())
    profile = fixture_host.profile_path
    profile.chmod(0o444)
    directories = {native, native / "tools", native / "implementation",
                   native / "implementation/kernel", *native.parents}
    original_lstat = Path.lstat
    def root_custody(path):
        value = original_lstat(path)
        if path in directories or path in paths or path == profile:
            fields = list(value)
            fields[4] = fields[5] = 0
            if path in directories:
                fields[0] &= ~0o022
            return os.stat_result(fields)
        return value
    monkeypatch.setattr(Path, "lstat", root_custody)
    def root_read(path, *args, **kwargs):
        path = Path(path)
        assert path in paths and stat.S_IMODE(path.stat().st_mode) == 0o444
        return path.read_bytes()
    monkeypatch.setattr(worker, "root_read", root_read)
    monkeypatch.setattr(worker, "TRUSTED", trusted)
    def native_path(value, *args):
        if str(value) == "/opt/jason/independent-component-release/trusted":
            return native
        return Path(value, *args)
    monkeypatch.setattr(worker, "Path", native_path)
    # Clear only the modules whose installed identities the production loader
    # owns. Restore the current test imports automatically on fixture exit.
    for name in (*originals, "tools/independent_component_normal_release.py"):
        module_name = name[:-3].replace("/", ".")
        parent_name, attribute = module_name.rsplit(".", 1)
        parent = importlib.import_module(parent_name)
        monkeypatch.delattr(parent, attribute, raising=False)
        monkeypatch.delitem(sys.modules, module_name, raising=False)
    files = {name: sha256((trusted / name).read_bytes()).hexdigest() for name in workers}
    config = dict(operations=["coordinated-release"],
        production_release_contract_version="2.0.0",
        release_components=[{"component_id": "financial-statements",
                             "operation_type": "independent-component"}])
    worker.load_independent_native_sources(config, files)
    loaded = worker.load_verified(
        trusted / workers[1], "tools.independent_component_normal_release", files[workers[1]])
    controller_module = sys.modules["tools.independent_component_release"]
    host_module = sys.modules["tools.independent_component_host_adapter"]
    assert loaded.original is controller_module
    assert loaded.IndependentComponentHost is host_module.IndependentComponentHost
    assert Path(controller_module.__file__) == native / originals[1]
    assert Path(host_module.__file__) == native / originals[2]
    assert sys.modules["tools.pmv4_host_release_guard"] is shared_guard

    # Substitute only installed filesystem locations/custody. Run the real
    # production=True constructors, retaining their exact-identity conditions.
    monkeypatch.setattr(loaded.os, "geteuid", lambda: 0)
    monkeypatch.setattr(controller_module, "TRUSTED_SOURCE", native / originals[1])
    monkeypatch.setattr(controller_module, "PRODUCTION_ROOT", tmp_path / "state")
    monkeypatch.setattr(host_module, "INSTALLED_ADAPTER", native / originals[2])
    monkeypatch.setattr(host_module, "HOST_POLICY", profile)
    monkeypatch.setattr(host_module, "CI_EVIDENCE", profile_base / "ci.json")
    monkeypatch.setattr(loaded, "ROOT_MODULE", trusted / workers[1])
    monkeypatch.setattr(shared_guard, "select_trusted_ticket_ledger",
                        lambda: shared_guard.STAGE_C_LEDGER)
    host = loaded.NormalComponentHost(
        production=True, profile_path=profile, ci_path=profile_base / "ci.json")
    assert host.production is True and isinstance(host.host_guard, shared_guard.IndependentHostGuard)
    controller = loaded.NormalComponentController(
        root=tmp_path / "state", production=True, teams_verify=lambda *a, **k: None,
        host_transaction=host.host_transaction, freeze_transaction=host.freeze_transaction,
        verify_protected=host.protected, verify_source_and_ci=host.source_and_ci,
        verify_image=host.image, observe_component=host.observe,
        activate_component=host.activate, restore_component=host.restore,
        verify_component=host.verify_component)
    assert controller.production is True
    # A copied controller at the worker location cannot acquire production
    # identity, even if its content hash matches the immutable native source.
    copied_host = trusted / originals[2]
    copied_host.write_bytes((native / originals[2]).read_bytes())
    copied_host.chmod(0o444)
    paths.add(copied_host)
    monkeypatch.setattr(host_module, "__file__", str(copied_host))
    with pytest.raises(controller_module.ComponentReleaseDenied, match="ROOT_INSTALL_REQUIRED"):
        loaded.NormalComponentHost(
            production=True, profile_path=profile, ci_path=profile_base / "ci.json")
    with pytest.raises(PermissionError, match="MODULE_IDENTITY"):
        worker.load_independent_native_sources(config, files)
