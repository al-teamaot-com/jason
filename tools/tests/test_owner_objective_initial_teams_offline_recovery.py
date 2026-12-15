"""Recovery with only original Root proof; no fresh source/Teams vote."""
import json
from pathlib import Path
from types import SimpleNamespace
from copy import deepcopy

import pytest

from tools import owner_objective_current_install as installer
from tools import owner_objective_current_install_plan as original
from tools import owner_objective_initial_anchor_teams as signed
from test_owner_objective_initial_anchor_signed_teams_review import case as original_case


def retained(original_case,monkeypatch):
    plan,profile,store,claim,seen,opts=original_case
    ref=signed.retained_original_claim(**opts)
    row=signed.teams_initial_anchor_intent(
        plan=plan,reference=ref,accepted_at="2026-12-03T10:05:00+00:00")
    raw=original.canonical(row)
    calls=[]
    def verifier(candidate,reviewed,*,initial_anchor,
                 recovery_scope,recovery_approval_id,original_signed_recovery):
        calls.append(dict(candidate=candidate,reviewed=reviewed,
            initial_anchor=initial_anchor,recovery_scope=recovery_scope,
            recovery_approval_id=recovery_approval_id,
            original_signed_recovery=original_signed_recovery))
        return SimpleNamespace(ANCHOR=original.ANCHOR,
                               LEDGER=original.LEDGER)
    monkeypatch.setattr(installer,"verify_bundle",verifier)
    monkeypatch.setattr(installer,"read",lambda path,*args,**kwargs:raw)
    monkeypatch.setattr(signed,"require_installed_signed_teams_only_channel",
                        lambda:"d"*64)
    return plan,ref,row,calls


def test_original_signed_source_recovers_without_git_or_new_teams_vote(
    original_case,monkeypatch
):
    plan,ref,row,calls=retained(original_case,monkeypatch)
    evidence=signed.sealed_initial_source_recovery(
        candidate_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        scope_sha256=plan.digest,approval_id=ref["approval_id"])
    assert evidence=={
        "schema_version":"sealed-root-initial-teams-v1",
        "action_id":original.INITIAL_ANCHOR_ACTION,
        "scope_schema_id":original.INITIAL_ANCHOR_SCHEMA,
        "component_id":"approval-infrastructure",
        "capability_name":signed.CONTRACT[0],
        "capability_version":signed.CONTRACT[1],
        "candidate_sha":plan.source_sha,
        "reviewed_sha":plan.reviewed_sha,
        "root_policy_sha256":"d"*64,
    }
    assert calls==[dict(candidate=plan.source_sha,reviewed=plan.reviewed_sha,
        initial_anchor=True,recovery_scope=plan.digest,
        recovery_approval_id=ref["approval_id"],
        original_signed_recovery=True)]


@pytest.mark.parametrize('fault',[
    'source','review','scope','approval','legacy_instead','before_hash',
])
def test_original_root_recovery_denies_foreign_claim_source_or_images(
    original_case,monkeypatch,fault
):
    plan,ref,row,calls=retained(original_case,monkeypatch)
    args=dict(candidate_sha=plan.source_sha,reviewed_sha=plan.reviewed_sha,
        scope_sha256=plan.digest,approval_id=ref["approval_id"])
    if fault=="source":args["candidate_sha"]="0"*40
    elif fault=="review":args["reviewed_sha"]="0"*40
    elif fault=="scope":args["scope_sha256"]="0"*64
    elif fault=="approval":args["approval_id"]="planapproval-"+'e'*32
    elif fault=="legacy_instead":args["approval_id"]="owner-mcp-"+'e'*32
    elif fault=="before_hash":
        changed=deepcopy(row)
        changed["images"][0]["after"]="WFhY"
        monkeypatch.setattr(installer,"read",lambda *a,**kw:
                            original.canonical(changed))
    with pytest.raises((PermissionError,ValueError,KeyError)):
        signed.sealed_initial_source_recovery(**args)


def test_recovery_verifies_original_sealed_bundle_not_current_implementation(monkeypatch, request):
    """Real bundle verifier: old signed SHA cannot match new recovery source.

    Disposable files/ledger and inert fake Git responses; never touches UID0.
    """
    import hashlib
    import tempfile
    import shutil
    from types import SimpleNamespace
    root = Path(tempfile.mkdtemp(prefix="jason-root-bundle-test-"))
    root.chmod(0o755)  # Test fake root only, satisfy existing traversal gate.
    request.addfinalizer(lambda: shutil.rmtree(root))
    current_sha, historical_sha = "f" * 40, "a" * 40
    current = root / ("first-trust-stage-" + current_sha[:12])
    historical = root / ("first-trust-stage-" + historical_sha[:12])
    descriptor = (b'ANCHOR_ENTRY="tools/anchor.py"\nANCHOR_FILES=()\n'
                  b'TRUSTED_FILES=("tools/one.py",)\n'
                  b'def anchor_source_declarations(raw, files):\n'
                  b'    return None, ("tools/one.py",)\n')
    expected = {"tools/owner_objective_current_scope.py":descriptor,
                "tools/one.py":b"original signed source"}
    for stage in (current,historical):
        (stage/"tools").mkdir(parents=True)
        for name, raw in expected.items():
            (stage/name).write_bytes(raw)
    (current/"tools/one.py").write_bytes(b"new reviewed source")
    scope = {"source_sha":historical_sha,"reviewed_sha":historical_sha}
    digest = hashlib.sha256(original.canonical(scope)).hexdigest()
    approval = "planapproval-objective-" + "a" * 32
    intent = dict(authority_kind="verified_original_teams_initial_anchor",
                  original_claim={"approval_id":approval},
                  original_legacy_mcp_proof_reused=False,
                  provider_writes=False, prior_enrollment_changes_allowed=False,
                  standing_authority=False, scope=scope,scope_sha256=digest,
                  owner_oid="bee80bdc-ffb0-4c50-b453-c09d4d411f5f")
    monkeypatch.setattr(installer,"BUNDLE",current)
    monkeypatch.setattr(installer,"BOOTSTRAP_FILES",
                        ("tools/owner_objective_current_scope.py",))
    monkeypatch.setattr(installer,"root_dir",lambda path: None)
    monkeypatch.setattr(installer,"os",SimpleNamespace(geteuid=lambda:0))
    monkeypatch.setattr(installer,"sys",SimpleNamespace(
        flags=SimpleNamespace(isolated=True),dont_write_bytecode=True,path=[],modules={}))
    import sys
    monkeypatch.setattr(sys,"dont_write_bytecode",True)
    def git(*argv):
        if argv==("remote","get-url","origin"):
            return b"https://github.com/al-teamaot-com/jason.git\n"
        if argv[0]=="rev-parse":
            return b"original-tree\n"
        if argv[0]=="show":
            assert argv[1].startswith(historical_sha+":")
            return expected[argv[1].split(":",1)[1]] if argv[1].split(":",1)[1] in expected else b"anchor"
        raise AssertionError(argv)
    monkeypatch.setattr(installer,"git",git)
    def read(path,uid,mode,maximum=1_000_000,empty=False,*,fixed_read=False):
        if path.name==approval+".initial-teams-consumed.json":
            return original.canonical(intent)
        return path.read_bytes()
    monkeypatch.setattr(installer,"read",read)
    kwargs=dict(initial_anchor=True,recovery_scope=digest,
                recovery_approval_id=approval)
    # The unchanged legacy verifier reproduces the production failure.
    with pytest.raises(PermissionError,match="BOOTSTRAP_SOURCE"):
        installer.verify_bundle(historical_sha,historical_sha,**kwargs)
    # Correct historical source selection is independently constrained to the
    # original signed scope; the current verified installer still runs.
    got=installer.verify_bundle(historical_sha,historical_sha,
                                original_signed_recovery=True,**kwargs)
    assert got is original
    # Changing a single historical file fails closed before any Root effect.
    (historical/"tools/one.py").write_bytes(b"tampered")
    with pytest.raises(PermissionError,match="BOOTSTRAP_SOURCE"):
        installer.verify_bundle(historical_sha,historical_sha,
                                original_signed_recovery=True,**kwargs)
    for forbidden in (
        dict(recovery_scope=None),dict(recovery_approval_id="owner-mcp-"+"b"*32),
        dict(initial_anchor=False),
    ):
        with pytest.raises(PermissionError,match="EXACT_ORIGINAL_SIGNED_RECOVERY_ONLY"):
            installer.verify_bundle(historical_sha,historical_sha,
                                    original_signed_recovery=True,**dict(kwargs,**forbidden))
