"""Typed initial Owner proof keeps the existing journal pause/recovery boundary.

The installer's signed-proof tests own cryptographic verification. These tests
use the real private SQLite journal and verify that its adapter cannot substitute
another evidence kind, rebind an accepted reference, or act after its trusted
original-proof callback rejects the retained evidence.
"""
from copy import deepcopy
from datetime import timedelta

import pytest

from tools import owner_objective_current_install as install
from tools import owner_objective_current_install_plan as p
from test_owner_objective_initial_anchor_host import initial_host  # noqa: F401
from tools import owner_objective_journal_admission as j
from test_owner_objective_journal_admission import PrivateJournal, before_material

SCOPE = "e" * 64


def owner_reference():
    return dict(authority_kind="authenticated_owner_exact_release",
        approval_id="owner-mcp-" + "a" * 32,
        action_id=p.INITIAL_ANCHOR_ACTION, scope_schema_id=p.INITIAL_ANCHOR_SCHEMA,
        scope_sha256=SCOPE, manifest_sha256="b" * 64, owner_evidence_sha256="c" * 64)


def teams_reference():
    return dict(approval_id="planapproval-" + "a" * 32, plan_fingerprint="b" * 64,
                step_index=0, claim_id="c" * 64, owner_evidence_sha256="d" * 64)


@pytest.mark.parametrize("field,value", [
    ("authority_kind", "authenticated_owner"),
    ("authority_kind", "teams"),
    ("approval_id", "planapproval-" + "a" * 32),
    ("approval_id", "owner-mcp-" + "A" * 32),
    ("action_id", "UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR"),
    ("scope_schema_id", "maintenance-anchor-successor-v1"),
    ("scope_sha256", "f" * 64),
    ("manifest_sha256", "b" * 63),
    ("owner_evidence_sha256", "c" * 63),
    ("owner_evidence_sha256", True),
    ("approved", True),
])
def test_changed_typed_reference_is_rejected_before_journal_access(monkeypatch, field, value):
    reference = owner_reference()
    reference[field] = value
    monkeypatch.setattr(j, "_JournalHost", lambda: pytest.fail("invalid reference accessed the journal"))
    with pytest.raises((PermissionError, ValueError, TypeError)):
        j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=reference,
            before=before_material(), require_original_claim=lambda: None)


@pytest.fixture
def initial_journal(tmp_path, monkeypatch):
    host = PrivateJournal(tmp_path / "journal")
    monkeypatch.setattr(j, "_JournalHost", lambda: host)
    before = j.inspect_before()
    state = {"valid": True, "checks": 0}
    def verify_original():
        state["checks"] += 1
        if not state["valid"]:
            raise PermissionError("original authenticated Owner proof changed")
    adapter = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=owner_reference(),
        before=before, require_original_claim=verify_original)
    yield host, adapter, before, state
    adapter.close()


def test_typed_owner_reference_retained_with_actual_sql_pause_and_resume(initial_journal):
    host, adapter, before, state = initial_journal
    host.admitted()
    outcome = host.event("orchestration.capability.completed", event_id="original-provider-result")
    host.on_wait = lambda: (host.append(outcome), setattr(host, "on_wait", None))
    proof = adapter.arm_and_drain()
    assert proof["state"]["reservation_count"] == proof["state"]["pending_outcomes"] == 0
    retained = host.load(SCOPE)
    assert retained["owner_release_claim"] == owner_reference()
    assert "teams_claim" not in retained
    assert state["checks"] > 0 and host.events == ["pause"]
    assert adapter.resume()["barriers"] == before["barriers"]
    assert adapter.assert_restored()["status"] == "original_admission_restored"
    assert host.events == ["pause", "resume"]


@pytest.mark.parametrize("phase", ["before_pause", "before_resume", "after_process_restart"])
def test_original_owner_callback_is_required_before_every_effect(initial_journal, phase):
    host, adapter, before, state = initial_journal
    if phase != "before_pause":
        adapter.arm_and_drain()
    if phase == "after_process_restart":
        adapter.close()
        adapter = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=owner_reference(),
            before=before, require_original_claim=adapter.require_original_claim)
    events, journal = list(host.events), deepcopy(host.state())
    state["valid"] = False
    with pytest.raises(PermissionError, match="original authenticated Owner proof changed"):
        adapter.arm_and_drain() if phase == "before_pause" else adapter.resume()
    assert host.events == events and host.state() == journal
    adapter.close()


@pytest.mark.parametrize("phase", ["armed", "resumed"])
def test_exact_owner_reference_recovers_after_sql_effect_before_receipt(initial_journal, phase):
    host, adapter, before, state = initial_journal
    if phase == "resumed":
        adapter.arm_and_drain()
    host.fail_save = phase
    with pytest.raises(RuntimeError, match="crash"):
        adapter.arm_and_drain() if phase == "armed" else adapter.resume()
    adapter.close()
    recovered = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=owner_reference(),
        before=before, require_original_claim=adapter.require_original_claim)
    if phase == "armed":
        assert recovered.arm_and_drain()["status"] == "admitted_work_drained"
    assert recovered.resume()["status"] == "original_admission_restored"
    assert host.load(SCOPE)["owner_release_claim"] == owner_reference()
    # A lost receipt retries the same compare-and-swap; it must not create a new cycle.
    expected = ["pause", "pause", "resume"] if phase == "armed" else ["pause", "resume", "resume"]
    assert state["checks"] > 0 and host.events == expected
    assert host.load(SCOPE)["cycle"] == 1 and host.state()["barriers"] == before["barriers"]
    recovered.close()


@pytest.mark.parametrize("field", ["approval_id", "manifest_sha256", "owner_evidence_sha256"])
def test_fresh_looking_other_owner_evidence_cannot_resume_an_original_pause(initial_journal, field):
    host, adapter, before, _ = initial_journal
    adapter.arm_and_drain(); adapter.close()
    changed = owner_reference()
    changed[field] = "owner-mcp-" + "f" * 32 if field == "approval_id" else "f" * 64
    replacement = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=changed,
        before=before, require_original_claim=lambda: None)
    paused = deepcopy(host.state())
    with pytest.raises(PermissionError, match="ORIGINAL_RETAINED_STATE"):
        replacement.resume()
    assert host.events == ["pause"] and host.state() == paused
    replacement.close()


@pytest.mark.parametrize("first_kind", ["owner", "teams"])
def test_teams_and_owner_proof_kinds_cannot_exchange_retained_pause(initial_journal, first_kind):
    host, owner, before, _ = initial_journal
    teams = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=teams_reference(),
        before=before, require_original_claim=lambda: None)
    first, second = (owner, teams) if first_kind == "owner" else (teams, owner)
    first.arm_and_drain(); first.close()
    expected_key = "owner_release_claim" if first_kind == "owner" else "teams_claim"
    assert host.load(SCOPE)[expected_key] == first.reference
    paused = deepcopy(host.state())
    with pytest.raises(PermissionError, match="RETAINED_STATE_SCHEMA"):
        second.resume()
    assert host.events == ["pause"] and host.state() == paused
    second.close()


def test_legacy_teams_token_is_byte_compatible(initial_journal):
    _, owner, before, _ = initial_journal
    teams = j.RetainedJournalAdmission(scope_sha256=SCOPE, reference=teams_reference(),
        before=before, require_original_claim=lambda: None)
    original = j._hash(dict(scope_sha256=SCOPE, teams_claim=teams_reference(), cycle=1))
    assert teams._token() == original
    assert owner._token() != original
    teams.close()


@pytest.mark.parametrize("boundary",["consume","file","ready_before","ready_after","result_after"])
def test_original_signed_transaction_recovers_after_interruption_and_expiry(initial_host,monkeypatch,boundary):
    case=initial_host;aid,_=case.issue()
    original=install.write_root
    fired=[False]
    target=next(file.path for file in case.plan.files if file.before is None and p.ANCHOR in file.path.parents)
    def fail(path,before,after,mode):
        match=(boundary=="consume" and path==case.host._consumed(aid) or boundary=="file" and path==target
            or boundary.startswith("ready") and path==case.host._path(case.plan,"initial-ready")
            or boundary=="result_after" and path==case.host._path(case.plan,"result"))
        if match and not fired[0] and boundary=="ready_before":
            fired[0]=True;raise RuntimeError("lost before ready")
        original(path,before,after,mode)
        if match and not fired[0]:fired[0]=True;raise RuntimeError("lost after durable boundary")
    monkeypatch.setattr(install,"write_root",fail)
    with pytest.raises(RuntimeError):case.host.apply_initial(case.plan,aid)
    assert fired[0]
    case.now[0]+=timedelta(hours=1)
    if boundary == "ready_after":
        # A stopped consumer would load any changed registration on restart.
        case.states["jason-mcp-pilot"]["running"] = False
        original_registration = p.REGISTRATION.read_bytes()
        case.put(p.REGISTRATION, original_registration + b" ", 0o444)
        effects, history = list(case.effects), deepcopy(case.disk.saved)
        with pytest.raises(PermissionError, match="INITIAL_FILE_READBACK"):
            install.InitialAnchorHost(p, case.plan.source_sha, case.plan.reviewed_sha).recover_initial(aid)
        assert case.effects == effects and case.disk.saved == history
        assert not case.states["jason-mcp-pilot"]["running"]
        assert not case.host._path(case.plan, "result").exists()
        case.put(p.REGISTRATION, original_registration, 0o444)
    recovered=install.InitialAnchorHost(p,case.plan.source_sha,case.plan.reviewed_sha)
    expected="initial_anchor_admission_verified" if boundary in ("ready_after","result_after") else "initial_anchor_admission_rollback_verified"
    assert recovered.recover_initial(aid)==expected
    assert all((file.path.read_bytes() if file.path.exists() else None)==(file.after if expected.endswith("admission_verified") else file.before)
               for file in case.plan.files)
    assert case.disk.saved["phase"]=="resumed" and not p.INITIAL_ANCHOR_OFFER.exists()
