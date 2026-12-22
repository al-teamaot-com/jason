"""Config-first normal release channel update on the existing native Owner boundary.

No production Root files, Docker socket, Teams messages or systemd mutations.
"""
from contextlib import nullcontext
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from implementation.kernel import signed_owner_release_v2 as proof
from tools import pmv4_e_engineering_manager_install as native


def original(channel="signed_teams_owner_only", *, freeze=False, **unknown):
    row={"schema_version":"1.0","production_freeze":freeze}
    if channel is not None:
        row["release_approval_channel"]=channel
    row.update(unknown)
    return native.canon(row)


def candidate():
    return (Path(__file__).resolve().parents[2] / native.RELEASE_CHANNEL_POLICY_SOURCE).read_bytes()


@pytest.mark.parametrize("old,updated", [
    (original(freeze=True),candidate()),
    (original(channel="legacy_oauth_owner"),candidate()),
    (original(channel="unexpected"),candidate()),
    (original(),original()),
    (original(),original(freeze=True,channel="signed_teams_owner_only")),
    (original(),original(channel="signed_teams_owner_only")),
    (original(),original(channel="legacy_oauth_owner",unreviewed=True)),
])
def test_only_reviewed_channel_transition_allowed(old, updated):
    with pytest.raises((PermissionError,proof.OwnerReleaseProofDenied),match="NORMAL_CHANNEL|DEPLOYMENT_CONFIG"):
        native.normal_release_channel_images(
            native.image(old,0,0o644),updated,proof._configured_deployment)


@pytest.mark.parametrize("uid,gid,mode", [(1000,1000,0o644),(0,0,0o666),(0,1000,0o644),(0,0,0o600)])
def test_wrong_original_custody_fails_closed(uid,gid,mode):
    with pytest.raises(PermissionError,match="NORMAL_CHANNEL_ORIGINAL_CUSTODY"):
        native.normal_release_channel_images(
            (original(),uid,gid,mode),candidate(),proof._configured_deployment)


def test_owner_candidate_passes_shared_parser_preserves_freeze():
    before=native.image(original(),0,0o644)
    after=native.normal_release_channel_images(before,candidate(),proof._configured_deployment)
    assert after==(candidate(),0,0,0o644)
    assert json.loads(after[0])=={"schema_version":"1.0","production_freeze":False,
                                 "release_approval_channel":"legacy_oauth_owner"}


def fixture(monkeypatch,tmp_path):
    cfg=tmp_path/"normal-release-channel"
    monkeypatch.setattr(native,"RELEASE_CHANNEL_POLICY_TARGET",cfg)
    ledger=tmp_path/"ledger"
    monkeypatch.setattr(native,"RELEASE_CHANNEL_POLICY_LEDGER",ledger)
    source_file=Path(native.__file__).resolve().parents[1]/"implementation/kernel/signed_owner_release_v2.py"
    proof_raw=source_file.read_bytes()
    owner_policy={"schema_version":"1.0","enabled":True,
                  "policy_id":"aot-jason-owner-exact-entra-v1",
                  "approval_per_exact_action":True,
                  "microsoft_admin_jason_owner_authority":False,
                  "jason_owner_object_id":"11111111-2222-3333-4444-555555555555",
                  "microsoft_admin_object_id":"99999999-aaaa-bbbb-cccc-dddddddddddd"}
    launcher_raw=(Path(__file__).resolve().parents[2] /
                  native.ROOT_FIRST_TRUST_LAUNCHER_SOURCE).read_bytes()
    historical_launcher=b"historical pinned first-trust Root entry\n"
    monkeypatch.setattr(native,"ROOT_FIRST_TRUST_LAUNCHER_PREVIOUS_SHA256",
                        native.digest(historical_launcher))
    code={
        native.ROOT_FIRST_TRUST_LAUNCHER_SOURCE:launcher_raw,
        "implementation/kernel/signed_owner_release_v2.py":proof_raw,
        "config/jason-owner-authorization-profile.json":native.canon(owner_policy),
        native.RELEASE_CHANNEL_POLICY_SOURCE:candidate(),
        "tools/pmv4_e_engineering_manager_install.py":b"reviewed source",
    }
    monkeypatch.setattr(native,"source_review",lambda *a,**kw:dict(code))
    files={
        cfg:native.image(original(),0,0o644),
        native.ROOT_FIRST_TRUST_LAUNCHER_TARGET:native.image(historical_launcher,0,0o444),
        native.COORDINATED_NORMAL_OWNER_PROOF:native.image(proof_raw,0,0o444),
        native.NATIVE_NORMAL_OWNER_PROOF:native.image(proof_raw,0,0o644),
        native.COORDINATED_POLICY:native.image(native.canon({
            "file_sha256":{"normal_owner_proof":native.digest(proof_raw)}}),0,0o600),
    }
    monkeypatch.setattr(native,"snapshot",lambda path:files.get(path))
    monkeypatch.setattr(native,"normal_release_channel_health",
                        lambda p:{"lkg":native.LKG,"breaker":"closed","drift":"pass"})
    monkeypatch.setattr(native,"normal_release_channel_installed_reader",
                        lambda p:proof._configured_deployment(files[cfg][0]).get(
                            "release_approval_channel","legacy_oauth_owner"))
    def switch(path,old,new,_):
        if files.get(path)!=old:raise PermissionError("foreign Root bytes")
        files[path]=new
    monkeypatch.setattr(native,"replace_exact",switch)
    monkeypatch.setattr(native,"cleanup_staged",lambda *args:None)
    def write(path,raw,mode):
        assert not path.exists()
        path.write_bytes(raw);path.chmod(mode)
    def read(path,uid,mode=None,*args):
        if str(path).endswith("auto-promotion-incident-hold"):return b"original-incident-hold"
        return Path(path).read_bytes()
    p={"read":read,"rename_noreplace":lambda *a:None}
    n={"locks":nullcontext,"owner":lambda scope:owner_policy["jason_owner_object_id"],
       "directory":lambda path,mode:None,"sync_dir":lambda path:None,
       "write":write}
    args=SimpleNamespace(candidate="c"*40,apply=False,recover=False,scope_sha=None)
    return args,n,p,files,cfg,ledger


def test_preflight_same_full_scope_reaches_real_owner_boundary(monkeypatch,tmp_path,capsys):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    native.run_normal_release_channel_policy(args,n,p)
    d=json.loads(capsys.readouterr().out)
    assert d["status"]=="normal_release_channel_exact_preflight_passed"
    scope=d["scope"]
    assert d["scope_sha256"]==native.digest(native.canon(scope))
    assert scope["policy"]=={"candidate_sha":args.candidate,"rollback_sha":native.LKG}
    assert scope["provider_writes"] is False and scope["production_release_approved"] is False
    assert scope["service_restarts_allowed"] is False
    assert scope["installation_targets"]==[
        str(cfg),str(native.ROOT_FIRST_TRUST_LAUNCHER_TARGET)]
    assert scope["root_launcher"]["after"]["sha256"]==native.digest(
        (Path(__file__).resolve().parents[2] /
         native.ROOT_FIRST_TRUST_LAUNCHER_SOURCE).read_bytes())
    assert files[cfg][0]==original()
    assert not ledger.exists()
    class OwnerBoundary(Exception):pass
    def owner(s):
        assert s==scope
        assert native.digest(native.canon(s))==d["scope_sha256"]
        raise OwnerBoundary()
    n["owner"]=owner
    args.apply=True;args.scope_sha=d["scope_sha256"]
    with pytest.raises(OwnerBoundary):
        native.run_normal_release_channel_policy(args,n,p)
    assert files[cfg][0]==original()
    assert not ledger.exists()


def test_exact_approved_policy_publish_and_replay_denial(monkeypatch,tmp_path,capsys):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    native.run_normal_release_channel_policy(args,n,p)
    preflight=json.loads(capsys.readouterr().out)
    args.apply=True;args.scope_sha=preflight["scope_sha256"]
    native.run_normal_release_channel_policy(args,n,p)
    result=json.loads(capsys.readouterr().out)
    assert result["status"]=="normal_release_channel_activated_verified"
    assert files[cfg][0]==candidate()
    assert files[native.ROOT_FIRST_TRUST_LAUNCHER_TARGET][0]==(
        Path(__file__).resolve().parents[2]/native.ROOT_FIRST_TRUST_LAUNCHER_SOURCE).read_bytes()
    assert json.loads((ledger/args.candidate/"result.json").read_bytes())["status"]=="normal_release_channel_activated_verified"
    assert (ledger/args.candidate/"before-deployment.json").read_bytes()==original()
    approved=json.loads((ledger/args.candidate/"approval.json").read_bytes())
    assert approved["scope"]==preflight["scope"]
    with pytest.raises(PermissionError,match="NORMAL_CHANNEL_ALREADY_ATTEMPTED"):
        native.run_normal_release_channel_policy(args,n,p)


@pytest.mark.parametrize("fault",["scope","wrong_owner","changed_after_owner","bad_installed_proof",
                                     "wrong_root_readback","host_rejects_after_switch"])
def test_wrong_owner_scope_race_or_foreign_state_cannot_promote(monkeypatch,tmp_path,capsys,fault):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    native.run_normal_release_channel_policy(args,n,p)
    preflight=json.loads(capsys.readouterr().out)
    args.apply=True;args.scope_sha=preflight["scope_sha256"]
    if fault=="scope":args.scope_sha="0"*64
    if fault=="wrong_owner":n["owner"]=lambda s:"99999999-aaaa-bbbb-cccc-dddddddddddd"
    if fault=="changed_after_owner":
        original_owner=n["owner"]
        def owner(s):
            files[cfg]=native.image(original(freeze=True),0,0o644)
            return original_owner(s)
        n["owner"]=owner
    if fault=="bad_installed_proof":
        files[native.NATIVE_NORMAL_OWNER_PROOF]=native.image(b"foreign proof",0,0o644)
    if fault=="wrong_root_readback":
        monkeypatch.setattr(native,"normal_release_channel_installed_reader",
                            lambda p:"legacy_oauth_owner")
    if fault=="host_rejects_after_switch":
        normal=native.normal_release_channel_installed_reader
        monkeypatch.setattr(native,"normal_release_channel_installed_reader",
                            lambda p:("signed_teams_owner_only" if files[cfg][0]==candidate() else normal(p)))
    with pytest.raises((PermissionError,KeyError),match="NORMAL_CHANNEL"):
        native.run_normal_release_channel_policy(args,n,p)
    assert files[cfg][0] in (original(),original(freeze=True))
    if fault=="host_rejects_after_switch":
        result=json.loads((ledger/args.candidate/"result.json").read_bytes())
        assert result["status"]=="normal_release_channel_rollback_verified"


def test_signed_exact_interrupted_transaction_can_only_rollback(monkeypatch,tmp_path,capsys):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    native.run_normal_release_channel_policy(args,n,p)
    d=json.loads(capsys.readouterr().out)
    args.apply=True;args.scope_sha=d["scope_sha256"]
    original_switch=native.replace_exact
    def interrupted(path,before,after,rename):
        original_switch(path,before,after,rename)
        raise KeyboardInterrupt("simulated interruption")
    monkeypatch.setattr(native,"replace_exact",interrupted)
    # A forced exit before the guarded except could leave the staged exact
    # approved after-image. Recovery may only restore the sealed before-image.
    with pytest.raises((KeyboardInterrupt,PermissionError)):
        native.run_normal_release_channel_policy(args,n,p)
    monkeypatch.setattr(native,"replace_exact",original_switch)
    args.apply=False;args.recover=True
    # If the safe local try/except already restored, recovery is still bounded.
    native.run_normal_release_channel_policy(args,n,p)
    final=json.loads(capsys.readouterr().out)
    assert final["status"]=="normal_release_channel_rollback_verified"
    assert files[cfg][0]==original()
    assert files[native.ROOT_FIRST_TRUST_LAUNCHER_TARGET][0] == b"historical pinned first-trust Root entry\n"
    assert json.loads((ledger/args.candidate/"result.json").read_bytes())["status"]=="normal_release_channel_rollback_verified"


def test_canonical_owner_policy_disallows_admin_identity():
    config=Path(__file__).resolve().parents[2]/native.OWNER_PROFILE_SOURCE
    code={native.OWNER_PROFILE_SOURCE:config.read_bytes()}
    owner=native.normal_release_channel_owner_oid(code)
    assert owner!=json.loads(config.read_bytes())["microsoft_admin_object_id"]
    bad=json.loads(config.read_bytes())
    bad["microsoft_admin_jason_owner_authority"]=True
    with pytest.raises(PermissionError,match="NORMAL_CHANNEL_LICENSED_OWNER_POLICY"):
        native.normal_release_channel_owner_oid({native.OWNER_PROFILE_SOURCE:native.canon(bad)})


def test_foreign_root_launcher_denied_before_owner_or_policy_write(monkeypatch,tmp_path,capsys):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    launcher=native.ROOT_FIRST_TRUST_LAUNCHER_TARGET
    files[launcher]=native.image(b"untrusted modified launcher",0,0o444)
    n["owner"]=lambda _:pytest.fail("bad source reached licensed Owner sign-in")
    with pytest.raises(PermissionError,match="NORMAL_CHANNEL_ORIGINAL_LAUNCHER_CHANGED"):
        native.run_normal_release_channel_policy(args,n,p)
    assert files[cfg][0]==original()
    assert not ledger.exists()


def test_first_trust_and_policy_both_rollback_if_second_write_fails(
    monkeypatch,tmp_path,capsys
):
    args,n,p,files,cfg,ledger=fixture(monkeypatch,tmp_path)
    native.run_normal_release_channel_policy(args,n,p)
    scope=json.loads(capsys.readouterr().out)["scope_sha256"]
    args.apply=True;args.scope_sha=scope
    switch=native.replace_exact
    def fail_policy(path,before,after,rename):
        if path==cfg:
            raise PermissionError("SECOND_FIXED_TARGET_FAILED")
        return switch(path,before,after,rename)
    monkeypatch.setattr(native,"replace_exact",fail_policy)
    with pytest.raises(PermissionError,match="SECOND_FIXED_TARGET_FAILED"):
        native.run_normal_release_channel_policy(args,n,p)
    assert files[cfg][0]==original()
    assert files[native.ROOT_FIRST_TRUST_LAUNCHER_TARGET][0] == b"historical pinned first-trust Root entry\n"
    result=json.loads((ledger/args.candidate/"result.json").read_text())
    assert result["status"]=="normal_release_channel_rollback_verified"
