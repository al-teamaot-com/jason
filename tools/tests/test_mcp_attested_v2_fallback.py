"""Source-bound recovery of missing MCP builder base from immutable V2 LKG."""
import subprocess
from pathlib import Path
from unittest.mock import patch
import pytest
import release_manager_host_runner as m

ORIGINAL = "jason-mcp:generic-governed-8f1e864947a2"
REV = "c43e88e072c0b35c5b342d5e712fe34565b3e0cd"
DIGEST = "sha256:013c3f6dc5ef566978960f026b475264c0e358fe3c8e86564986b017bcc3449d"
RUNTIME = "sha256:66606ecec03a094ac9de2dc794a6c063698f2e6e6d088e890fabbb479e0b18d7"
GENERIC = "sha256:d709ca54b66d41e22bd1f67782cd5f6d681c4337bffb359b632523762a27788a"
RECOVERY = "jason-mcp:attested-v2-c43e88e072c0-013c3f6dc5ef"


def missing(image):
    raise subprocess.CalledProcessError(1, ["docker", "inspect", image])


def control(state="closed", digest=DIGEST):
    return {"schema_version":"1.0",
            "circuit_breaker":{"state":state},
            "last_known_good":{"manifest":{
                "complete":True,"revision":REV,"mcp_image_id":digest,
                "runtime_image_id":RUNTIME}}}


def test_existing_immutable_generic_base_requires_no_fallback():
    with patch.object(m, "image_id", return_value=GENERIC) as image, \
         patch.object(m, "_read_protected_snapshot",
                      side_effect=AssertionError("root fallback not applicable")):
        ref, digest = m.verified_mcp_preproduction_base(Path("/tmp"))
    assert ref == ORIGINAL
    assert digest == GENERIC
    image.assert_called_once_with(ORIGINAL)


@pytest.mark.parametrize("state,digest", [
    ("open", DIGEST),
    ("closed", "sha256:" + "f"*64),
])
def test_fallback_denied_until_closed_breaker_and_exact_root_lkg(state, digest):
    with patch.object(m, "image_id", side_effect=missing), \
         patch.object(m, "_read_protected_snapshot", return_value=control(state,digest)), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="no root-attested V2"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


def test_fallback_uses_pinned_digest_only_and_does_not_rewrite_original_base():
    def identify(ref):
        if ref == ORIGINAL or ref == RECOVERY:
            return missing(ref)
        if ref == DIGEST:
            return DIGEST
        raise AssertionError("unexpected image lookup "+ref)
    calls = []
    exists = {"new":False}
    def inspector(ref):
        if ref == RECOVERY and exists["new"]:
            return DIGEST
        return identify(ref)
    def tag(args):
        assert args == ["docker","tag",DIGEST,RECOVERY]
        calls.append(args)
        exists["new"]=True
    with patch.object(m, "image_id", side_effect=inspector), \
         patch.object(m, "_read_protected_snapshot", return_value=control()), \
         patch.object(m, "live_production_alignment", return_value={"mcp_revision":REV}), \
         patch.object(m, "live_mcp", return_value={"image_id":DIGEST}), \
         patch.object(m, "live_runtime", return_value={"image_id":RUNTIME}), \
         patch.object(m, "run", side_effect=tag):
        ref, digest = m.verified_mcp_preproduction_base(Path("/tmp"))
    assert (ref,digest) == (RECOVERY,DIGEST)
    assert len(calls)==1


def test_fallback_rejects_a_replaced_attested_tag():
    def image(ref):
        if ref == ORIGINAL:
            return missing(ref)
        if ref == DIGEST:
            return DIGEST
        if ref == RECOVERY:
            return "sha256:"+ "e"*64
        raise AssertionError(ref)
    with patch.object(m, "image_id", side_effect=image), \
         patch.object(m, "_read_protected_snapshot", return_value=control()), \
         patch.object(m, "live_production_alignment", return_value={"mcp_revision":REV}), \
         patch.object(m, "live_mcp", return_value={"image_id":DIGEST}), \
         patch.object(m, "live_runtime", return_value={"image_id":RUNTIME}), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="was replaced"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


def test_fallback_cannot_use_unpinned_live_mcp_image():
    with patch.object(m, "image_id", side_effect=missing), \
         patch.object(m, "_read_protected_snapshot", return_value=control()), \
         patch.object(m, "live_production_alignment", return_value={"mcp_revision":REV}), \
         patch.object(m, "live_mcp", return_value={"image_id":"sha256:"+"7"*64}), \
         patch.object(m, "live_runtime", return_value={"image_id":RUNTIME}), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="differs from live"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


def test_source_never_forged_historical_base_tag():
    source=(Path(__file__).resolve().parents[1]/"release_manager_host_runner.py").read_text()
    assert "docker\", \"tag\", known_image, recovery" in source
    assert 'recovery = "jason-mcp:attested-v2-' in source
    assert 'verified_mcp_preproduction_base(state_root)' in source
    assert 'return canonical, canonical_observed' in source


def test_canonical_tag_substitution_is_rejected():
    with patch.object(m, "image_id", return_value="sha256:" + "c"*64), \
         patch.object(m, "_read_protected_snapshot") as snapshot:
        with pytest.raises(m.ReleaseManagerError, match="differs from pinned"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    snapshot.assert_not_called()


def test_root_runtime_digest_substitution_denied():
    with patch.object(m, "image_id", side_effect=missing), \
         patch.object(m, "_read_protected_snapshot",
                      return_value={**control(), "last_known_good":{"manifest":{
                          "complete":True,"revision":REV,"mcp_image_id":DIGEST,
                          "runtime_image_id":"sha256:"+"0"*64}}}), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="no root-attested V2"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


CURRENT_SHA = "e" * 40
CURRENT_MCP = "sha256:" + "b" * 64
CURRENT_RUNTIME = "sha256:" + "c" * 64
CURRENT_TAG = "jason-mcp:attested-lkg-" + CURRENT_SHA[:12] + "-" + CURRENT_MCP[7:19]


def current_control(*, state="closed", revalidated=True, mcp_id=CURRENT_MCP,
                    runtime_id=CURRENT_RUNTIME, mode="owner_reviewed"):
    return {
        "circuit_breaker": {
            "state": state,
            "revalidated_revision": CURRENT_SHA if revalidated else "a"*40,
        },
        "last_known_good": {"manifest": {
            "complete": True, "revision": CURRENT_SHA,
            "mcp_image_id": mcp_id, "runtime_image_id": runtime_id,
            "mobile_release_approval_mode": mode,
        }},
    }


def test_current_production_lkg_mcp_is_exact_pinned_preproduction_base():
    tagged = {"yes": False}
    changes = []

    def inspect(ref):
        if ref == ORIGINAL:
            raise subprocess.CalledProcessError(1, ["docker", "inspect", ref])
        if ref == CURRENT_TAG:
            if not tagged["yes"]:
                raise subprocess.CalledProcessError(1, ["docker", "inspect", ref])
            return CURRENT_MCP
        if ref in {CURRENT_MCP, CURRENT_RUNTIME}:
            return ref
        raise AssertionError("unexpected Docker image reference: " + ref)

    def tag(command):
        assert command == ["docker", "tag", CURRENT_MCP, CURRENT_TAG]
        tagged["yes"] = True
        changes.append(command)

    with patch.object(m, "image_id", side_effect=inspect), \
         patch.object(m, "_read_protected_snapshot", return_value=current_control()), \
         patch.object(m, "live_production_alignment", return_value={
             "mcp_revision": CURRENT_SHA, "runtime_revision": CURRENT_SHA,
         }), \
         patch.object(m, "live_mcp", return_value={"image_id": CURRENT_MCP}), \
         patch.object(m, "live_runtime", return_value={"image_id": CURRENT_RUNTIME}), \
         patch.object(m, "run", side_effect=tag):
        ref, digest = m.verified_mcp_preproduction_base(Path("/tmp"))

    assert (ref, digest) == (CURRENT_TAG, CURRENT_MCP)
    assert changes == [["docker", "tag", CURRENT_MCP, CURRENT_TAG]]


@pytest.mark.parametrize("change", [
    {"state": "open"}, {"revalidated": False},
    {"mcp_id": "invalid"}, {"runtime_id": "invalid"},
    {"mode": "teams_only"},
])
def test_current_production_base_requires_verified_closed_owner_lkg(change):
    with patch.object(m, "image_id", side_effect=missing), \
         patch.object(m, "_read_protected_snapshot",
                      return_value=current_control(**change)), \
         patch.object(m, "live_mcp") as mcp_read, \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mcp_read.assert_not_called()
    mutation.assert_not_called()


@pytest.mark.parametrize("variant", ["wrong_current_mcp", "wrong_current_runtime", "wrong_alignment"])
def test_current_base_refuses_protected_vs_live_mismatch(variant):
    mcp_id = "sha256:" + "d" * 64 if variant == "wrong_current_mcp" else CURRENT_MCP
    runtime_id = "sha256:" + "d" * 64 if variant == "wrong_current_runtime" else CURRENT_RUNTIME
    align = {
        "mcp_revision": "a" * 40 if variant == "wrong_alignment" else CURRENT_SHA,
        "runtime_revision": CURRENT_SHA,
    }
    def inspect(ref):
        if ref == ORIGINAL:
            raise subprocess.CalledProcessError(1, ["docker", "inspect", ref])
        if ref in {CURRENT_MCP, CURRENT_RUNTIME}:
            return ref
        raise AssertionError(ref)
    with patch.object(m, "image_id", side_effect=inspect), \
         patch.object(m, "_read_protected_snapshot", return_value=current_control()), \
         patch.object(m, "live_production_alignment", return_value=align), \
         patch.object(m, "live_mcp", return_value={"image_id": mcp_id}), \
         patch.object(m, "live_runtime", return_value={"image_id": runtime_id}), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="differs from live"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


def test_current_lkg_attested_tag_substitution_fail_closed():
    def inspect(ref):
        if ref == ORIGINAL:
            raise subprocess.CalledProcessError(1, ["docker", "inspect", ref])
        if ref == CURRENT_TAG:
            return "sha256:" + "f"*64
        if ref in {CURRENT_MCP, CURRENT_RUNTIME}:
            return ref
        raise AssertionError(ref)
    with patch.object(m, "image_id", side_effect=inspect), \
         patch.object(m, "_read_protected_snapshot", return_value=current_control()), \
         patch.object(m, "live_production_alignment", return_value={
             "mcp_revision": CURRENT_SHA, "runtime_revision": CURRENT_SHA,
         }), \
         patch.object(m, "live_mcp", return_value={"image_id": CURRENT_MCP}), \
         patch.object(m, "live_runtime", return_value={"image_id": CURRENT_RUNTIME}), \
         patch.object(m, "run") as mutation:
        with pytest.raises(m.ReleaseManagerError, match="tag was replaced"):
            m.verified_mcp_preproduction_base(Path("/tmp"))
    mutation.assert_not_called()


def scoped_receipt(anchor="a"*40):
    return {
        "schema_version":"3.0","status":"verified_component_release",
        "host_revision":anchor,"release_id":"release-"+"b"*16,
        "scope_sha256":"1"*64,"manifest_sha256":"2"*64,
        "release_policy_sha256":"3"*64,
        "components":{
            name:{"revision":revision,"image_id":"sha256:"+image*64,
                  "container_id":container*64}
            for name,revision,image,container in (
                ("jason-runtime","b"*40,"4","5"),
                ("jason-mcp-pilot","c"*40,"6","7"),
                ("jason-teams-gateway","d"*40,"8","9"),
            )
        }
    }


def scoped_control(anchor="a"*40):
    return {"circuit_breaker":{"state":"closed","revalidated_revision":anchor},
            "last_known_good":{"manifest":{
                "complete":True,"revision":anchor,
                "mcp_image_id":"sha256:"+"f"*64,
                "runtime_image_id":"sha256:"+"e"*64,
                "mobile_release_approval_mode":"owner_reviewed",
            }}}


def scoped_live(receipt):
    for name, row in receipt["components"].items():
        yield name, [{
            "Name":"/"+name,"Id":row["container_id"],"Image":row["image_id"],
            "Config":{"Labels":{
                "org.opencontainers.image.revision":row["revision"],
                "com.teamaot.jason.source_revision":row["revision"],
            }},
            "State":{"Running":True,
                     "Health":{"Status":"healthy"} if name=="jason-runtime" else {}},
        }]


def test_current_signed_component_base_accepts_independent_revisions(
        tmp_path, monkeypatch):
    anchor="a"*40
    receipt=scoped_receipt(anchor)
    root=tmp_path/anchor
    root.mkdir()
    current=tmp_path/"current"
    current.symlink_to(root,target_is_directory=True)
    monkeypatch.setattr(m,"COORDINATED_HOST_CURRENT",current)
    monkeypatch.setattr(m,"_root_custodied_component_readback",lambda:receipt)
    running=dict(scoped_live(receipt))
    image_id=receipt["components"]["jason-mcp-pilot"]["image_id"]
    tag="jason-mcp:attested-component-"+"c"*12+"-"+"6"*12
    tagged={"present":False}
    calls=[]
    def inspect_image(ref):
        if ref==tag and not tagged["present"]:
            return missing(ref)
        return image_id if ref==tag else ref
    def call_native(args):
        assert args==["docker","tag",image_id,tag]
        tagged["present"]=True
        calls.append(args)
    def source_info(args):
        assert args[:4]==["docker","inspect","--type","container"]
        return __import__("json").dumps(running[args[-1]])
    with patch.object(m,"image_id",side_effect=inspect_image), \
         patch.object(m,"output",side_effect=source_info), \
         patch.object(m,"run",side_effect=call_native):
        result=m._verified_scoped_mcp_base(m.DEFAULT_STATE,scoped_control(anchor))
    assert result==(tag,image_id)
    assert calls==[["docker","tag",image_id,tag]]
    assert receipt["components"]["jason-runtime"]["revision"] != receipt["components"]["jason-mcp-pilot"]["revision"]
    assert scoped_control(anchor)["last_known_good"]["manifest"]["mcp_image_id"] != image_id


@pytest.mark.parametrize("tamper,denial",[
    ("breaker_open","breaker"),
    ("host_anchor","breaker"),
    ("record_revoked","not accepted"),
    ("mcp_identity","differs from live"),
    ("runtime_source","differs from live"),
])
def test_signed_component_base_denies_foreign_or_revoked_state(tmp_path,monkeypatch,tamper,denial):
    anchor="a"*40
    receipt=scoped_receipt(anchor)
    root=tmp_path/anchor
    root.mkdir()
    current=tmp_path/"current"
    current.symlink_to(root,target_is_directory=True)
    monkeypatch.setattr(m,"COORDINATED_HOST_CURRENT",current)
    monkeypatch.setattr(m,"_root_custodied_component_readback",lambda:receipt)
    running=dict(scoped_live(receipt))
    control=scoped_control(anchor)
    if tamper=="breaker_open":control["circuit_breaker"]["state"]="open"
    if tamper=="host_anchor":receipt["host_revision"]="e"*40
    if tamper=="record_revoked":receipt["status"]="withdrawn"
    if tamper=="mcp_identity":running["jason-mcp-pilot"][0]["Id"]="0"*64
    if tamper=="runtime_source":
        running["jason-runtime"][0]["Config"]["Labels"]["org.opencontainers.image.revision"]="0"*40
    def read(args):
        assert args[:4]==["docker","inspect","--type","container"]
        return __import__("json").dumps(running[args[-1]])
    with patch.object(m,"image_id",side_effect=lambda ref:ref), \
         patch.object(m,"output",side_effect=read), \
         patch.object(m,"run") as mutation:
        with pytest.raises(m.ReleaseManagerError,match=denial):
            m._verified_scoped_mcp_base(m.DEFAULT_STATE,control)
    mutation.assert_not_called()


def test_component_base_rejects_substituted_tag(tmp_path,monkeypatch):
    receipt=scoped_receipt()
    anchor="a"*40
    folder=tmp_path/anchor
    folder.mkdir()
    link=tmp_path/"current"
    link.symlink_to(folder,target_is_directory=True)
    monkeypatch.setattr(m,"COORDINATED_HOST_CURRENT",link)
    monkeypatch.setattr(m,"_root_custodied_component_readback",lambda:receipt)
    live=dict(scoped_live(receipt))
    digest=receipt["components"]["jason-mcp-pilot"]["image_id"]
    def inspected(ref):
        return "sha256:"+"0"*64 if ref.startswith("jason-mcp:attested-component-") else ref
    with patch.object(m,"output",side_effect=lambda c:__import__("json").dumps(live[c[-1]])), \
         patch.object(m,"image_id",side_effect=inspected), \
         patch.object(m,"run") as mutation:
        with pytest.raises(m.ReleaseManagerError,match="was substituted"):
            m._verified_scoped_mcp_base(m.DEFAULT_STATE,scoped_control())
    mutation.assert_not_called()


def test_component_base_file_custody_deny_foreign_writer(tmp_path,monkeypatch):
    file=tmp_path/"component.json"
    file.write_text(__import__("json").dumps(scoped_receipt()))
    monkeypatch.setattr(m,"COORDINATED_COMPONENT_READBACK",file)
    with pytest.raises(m.ReleaseManagerError,match="custody mismatch"):
        m._root_custodied_component_readback()


def test_component_base_not_used_by_legacy_nonproduction_test_root():
    with patch.object(m,"_root_custodied_component_readback",
                      side_effect=AssertionError("root receipt not in test root")):
        assert m._verified_scoped_mcp_base(Path("/tmp"),scoped_control()) is None
