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
