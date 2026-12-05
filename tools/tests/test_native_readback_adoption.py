"""Source-only safety checks for the existing native two-file adoption route."""
from copy import deepcopy
import json
import pytest
from tools import pmv4_e_engineering_manager_install as native


def case(monkeypatch):
    original = b"original-reader"
    monkeypatch.setattr(native, "READBACK_ADOPTION_BEFORE_SHA", native.digest(original))
    previous = (original, 0, 0, 0o644)
    policy = {"schema_version":"3.0","per_release_review_required":True,
              "source_sha":"a" * 40,
              "file_sha256":{"readback":native.digest(original),
                             "host":"b" * 64,"desired_state":"c" * 64},
              "allowed_targets":["jason-mcp-pilot"]}
    pinned=(native.canon(policy),0,0,0o600)
    candidate=b"import os\n"+b"# evaluated new reader\n"*60
    return previous,pinned,candidate,policy


def verified_live(release_component="jason-mcp-pilot"):
    revisions={"jason-runtime":"a"*40,"jason-mcp-pilot":"b"*40,
               "jason-teams-gateway":"c"*40}
    return {"schema_version":"3.0","status":"verified_component_release",
            "release_id":"release-"+revisions[release_component][:16],
            "components":{name:{"revision":revision,
                      "image_id":"sha256:"+"d"*64,"container_id":"e"*64}
                      for name,revision in revisions.items()}}


def test_exact_two_file_adoption_preserves_every_unrelated_policy_field(monkeypatch):
    before,pinned,source,policy=case(monkeypatch)
    new_reader,new_policy=native.native_readback_adoption_images(before,pinned,source)
    assert new_reader==(source,0,0,0o644)
    assert new_policy[1:]==(0,0,0o600)
    expected=deepcopy(policy)
    expected["file_sha256"]["readback"]=native.digest(source)
    assert json.loads(new_policy[0])==expected
    assert json.loads(pinned[0])==policy


@pytest.mark.parametrize("tamper",["reader_hash","reader_mode","policy_hash",
                                    "policy_mode","policy_schema","policy_authority",
                                    "candidate_same","candidate_empty"])
def test_invalid_source_or_original_custody_fails_closed(monkeypatch,tamper):
    before,pinned,source,policy=case(monkeypatch)
    if tamper=="reader_hash":before=(b"foreign",*before[1:])
    elif tamper=="reader_mode":before=(before[0],0,0,0o666)
    elif tamper=="policy_hash":
        policy["file_sha256"]["readback"]="f"*64
        pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="policy_mode":pinned=(pinned[0],0,0,0o644)
    elif tamper=="policy_schema":
        policy["schema_version"]="2.0";pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="policy_authority":
        policy["per_release_review_required"]=False
        pinned=(native.canon(policy),*pinned[1:])
    elif tamper=="candidate_same":source=before[0]
    elif tamper=="candidate_empty":source=b""
    with pytest.raises(PermissionError,match="READBACK_ADOPTION"):
        native.native_readback_adoption_images(before,pinned,source)


def test_existing_owner_challenge_receives_exact_candidate_and_rollback(monkeypatch,tmp_path,capsys):
    """Preflight scope must be the same one passed to the installed Owner signer."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    before_reader,before_policy,new_reader,_=case(monkeypatch)
    candidate="c"*40
    monkeypatch.setattr(native,"READBACK_ADOPTION_LEDGER",tmp_path/"ledger")
    monkeypatch.setattr(native,"snapshot",lambda target: (
        before_reader if target==native.READBACK_ADOPTION_TARGET else before_policy))
    monkeypatch.setattr(native,"source_review",lambda *a,**k: {
        "tools/scoped_backport_component_readback.py":new_reader})
    live=verified_live()
    p={"command":lambda *a,**k:native.canon(live)}
    n={"locks":lambda:nullcontext()}
    args=SimpleNamespace(candidate=candidate,recover=False,apply=False,scope_sha=None)
    native.run_native_readback_adoption(args,n,p)
    preflight=json.loads(capsys.readouterr().out)
    assert preflight["status"]=="exact_native_readback_adoption_preflight_passed"
    scope=preflight["scope"]
    assert scope["policy"]=={"candidate_sha":candidate,
                              "rollback_sha":"a"*40}
    assert scope["installation_targets"]==[
        str(native.READBACK_ADOPTION_TARGET),str(native.COORDINATED_POLICY)]
    assert preflight["scope_sha256"]==native.digest(native.canon(scope))
    class OwnerBoundaryReached(Exception):pass
    def require_owner_contract(signed):
        # These are exact keys accessed by the installed Root Owner challenge.
        assert signed["action"]==native.READBACK_ADOPTION_ACTION
        assert signed["policy"]["candidate_sha"]==candidate
        assert signed["policy"]["rollback_sha"]=="a"*40
        assert signed["installation_targets"]==scope["installation_targets"]
        assert native.digest(native.canon(signed))==preflight["scope_sha256"]
        raise OwnerBoundaryReached()
    n["owner"]=require_owner_contract
    args.apply=True
    args.scope_sha=preflight["scope_sha256"]
    with pytest.raises(OwnerBoundaryReached):
        native.run_native_readback_adoption(args,n,p)


@pytest.mark.parametrize("fail_after_switch",[False,True])
def test_native_adoption_exact_lifecycle_and_rollback(monkeypatch,tmp_path,capsys,fail_after_switch):
    """Exercise the exact Owner handoff, protected directory creation, switch and rollback."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    import stat
    before_reader,before_policy,new_reader,_=case(monkeypatch)
    candidate="c"*40
    base=tmp_path/"root-custodied"
    base.mkdir(mode=0o700)
    ledger_root=base/"readback-adoption"
    monkeypatch.setattr(native,"READBACK_ADOPTION_LEDGER",ledger_root)
    files={native.READBACK_ADOPTION_TARGET:before_reader,
           native.COORDINATED_POLICY:before_policy}
    def read_snapshot(path):return files[path]
    def switch_file(path,before,after,rename):
        assert files[path]==before
        files[path]=after
    monkeypatch.setattr(native,"snapshot",read_snapshot)
    monkeypatch.setattr(native,"replace_exact",switch_file)
    monkeypatch.setattr(native,"cleanup_staged",lambda *a:None)
    monkeypatch.setattr(native,"source_review",lambda *a,**k: {
        "tools/scoped_backport_component_readback.py":new_reader})
    live=verified_live()
    def command(argv,timeout):
        # The first command verifies source policy and current live readback.
        if "print(json.dumps" in argv[-1]:return native.canon(live)
        if fail_after_switch:raise PermissionError("injected installed-policy denial")
        return b""
    saved=[]
    def exact_dir(path,mode):
        assert path.is_dir() and stat.S_IMODE(path.stat().st_mode)==mode
    def exact_write(path,data,mode):
        assert not path.exists() and path.parent.is_dir()
        with path.open("xb") as fh:fh.write(data)
        path.chmod(mode)
        saved.append(path)
    n={"locks":lambda:nullcontext(),"owner":lambda s: (
        "bee80bdc-ffb0-4c50-b453-c09d4d411f5f" if s["policy"]["candidate_sha"]==candidate
        and s["policy"]["rollback_sha"]=="a"*40 else None),
       "directory":exact_dir,"sync_dir":lambda d:None,"write":exact_write,
       "rename_noreplace":lambda *a:None}
    p={"command":command,"rename_noreplace":lambda *a:None}
    args=SimpleNamespace(candidate=candidate,recover=False,apply=False,scope_sha=None)
    native.run_native_readback_adoption(args,n,p)
    preflight=json.loads(capsys.readouterr().out)
    args.apply=True
    args.scope_sha=preflight["scope_sha256"]
    if fail_after_switch:
        with pytest.raises(PermissionError,match="installed-policy denial"):
            native.run_native_readback_adoption(args,n,p)
        assert files[native.READBACK_ADOPTION_TARGET]==before_reader
        assert files[native.COORDINATED_POLICY]==before_policy
        expected_status="readback_adoption_rollback_verified"
    else:
        native.run_native_readback_adoption(args,n,p)
        final=json.loads(capsys.readouterr().out)
        expected_reader,expected_policy=native.native_readback_adoption_images(
            before_reader,before_policy,new_reader)
        assert files[native.READBACK_ADOPTION_TARGET]==expected_reader
        assert files[native.COORDINATED_POLICY]==expected_policy
        assert final["status"]=="native_readback_adoption_verified"
        expected_status="native_readback_adoption_verified"
    assert ledger_root.is_dir() and (ledger_root/candidate).is_dir()
    receipt=json.loads((ledger_root/candidate/"result.json").read_bytes())
    assert receipt["status"]==expected_status
    assert receipt["scope_sha256"]==preflight["scope_sha256"]
    assert {p.name for p in saved}=={
        "before-reader.py","before-policy.json","approval.json","result.json"}


def test_second_exact_adoption_uses_verified_installed_predecessor():
    assert native.READBACK_ADOPTION_BEFORE_SHA == (
        "f0f75ff698bce9c5a82e97b4b9b33f37b90f8c70a1e389b1ad250b9478beb596")

@pytest.mark.parametrize("lineage",["jason-runtime","jason-mcp-pilot"])
def test_current_root_bound_component_lineages_admitted(monkeypatch,tmp_path,capsys,lineage):
    from contextlib import nullcontext
    from types import SimpleNamespace
    before,pinned,source,_=case(monkeypatch)
    monkeypatch.setattr(native,"READBACK_ADOPTION_LEDGER",tmp_path/"ledger")
    monkeypatch.setattr(native,"snapshot",lambda target: (
        before if target==native.READBACK_ADOPTION_TARGET else pinned))
    monkeypatch.setattr(native,"source_review",lambda *a,**k: {
        "tools/scoped_backport_component_readback.py":source})
    live=verified_live(lineage)
    def invoke(argv,*a):
        assert "h.verify_installed_policy()" in argv[-1]
        assert "h.readback.verify_live()" in argv[-1]
        return native.canon(live)
    native.run_native_readback_adoption(
        SimpleNamespace(candidate="c"*40,recover=False,apply=False,scope_sha=None),
        {"locks":lambda:nullcontext()},{"command":invoke})
    result=json.loads(capsys.readouterr().out)
    assert result["status"]=="exact_native_readback_adoption_preflight_passed"
    assert result["scope"]["preserved_component_sha256"]==native.digest(native.canon(live))


@pytest.mark.parametrize("tamper",[
    "unbound_release","teams_release","missing_component","invalid_revision",
    "foreign_status","missing_schema"])
def test_native_adoption_denies_unbound_or_invalid_component_receipt(
        monkeypatch,tmp_path,tamper):
    from contextlib import nullcontext
    from types import SimpleNamespace
    before,pinned,source,_=case(monkeypatch)
    monkeypatch.setattr(native,"READBACK_ADOPTION_LEDGER",tmp_path/"ledger")
    monkeypatch.setattr(native,"snapshot",lambda target: (
        before if target==native.READBACK_ADOPTION_TARGET else pinned))
    monkeypatch.setattr(native,"source_review",lambda *a,**k: {
        "tools/scoped_backport_component_readback.py":source})
    live=verified_live()
    if tamper=="unbound_release":
        live["release_id"]="release-"+"f"*16
    elif tamper=="teams_release":
        live["release_id"]="release-"+live["components"]["jason-teams-gateway"]["revision"][:16]
    elif tamper=="missing_component":
        del live["components"]["jason-runtime"]
    elif tamper=="invalid_revision":
        live["components"]["jason-mcp-pilot"]["revision"]="not-a-sha"
    elif tamper=="foreign_status":
        live["status"]="unverified_component_release"
    elif tamper=="missing_schema":
        live.pop("schema_version")
    with pytest.raises(PermissionError,match="READBACK_ADOPTION"):
        native.run_native_readback_adoption(
            SimpleNamespace(candidate="c"*40,recover=False,apply=False,scope_sha=None),
            {"locks":lambda:nullcontext()},
            {"command":lambda *a,**k:native.canon(live)})
