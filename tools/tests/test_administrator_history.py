"""Disposable evidence only. No real identities, issuer, provider, Docker or Root operations."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from test_staged_helper_review import staged, release_case, case, offer, put
from tools import owner_objective_current_install as install
from tools import owner_objective_root_worker as worker
from tools import scoped_backport_controller_upgrade_root as root
from tools.scoped_backport_release import ScopedBackportDenied

from administrator_history_fixture import (
    IDS, NATIVE, digest, fingerprint, history, raw, synthetic_pair,
)


def test_pair_is_exact():
    assert worker.maintenance_pair(NATIVE, IDS[-1])
    for wrong in (None, "../bad", IDS[0], IDS[-1]+" ", IDS[-1].upper()):
        assert not worker.maintenance_pair(NATIVE, wrong)
        assert not worker.maintenance_pair(wrong, IDS[-1])


@pytest.mark.parametrize("fault", [
    None, "missing0", "missing1", "missing2", "missing3", "prefix0", "prefix1", "prefix2",
    "journal", "id", "live", "directory", "symlink", "duplicate", "owner_message_id",
    "owner_entra_id", "owner_message_url", "content", "packet_sha256", "owner_message_time",
    "owner_decision_channel", "native_eligibility_not_claimed", "native_approval_registration_verified",
    "status", "kind", "schema_version", "release_id", "previous_release_id", "previous_readback_sha256",
    "manifest_sha256", "root_component_readback_sha256", "original_component_readback",
    "new_components", "original_components", "original_policy_hashes", "replacement_policy_hashes",
    "protected_source_prs", "protected_peers",
])
def test_private_history(history, fault):
    h = history
    name = h.paths[-1]
    original = deepcopy(h.files)
    def verify():
        return worker.verified_maintenance_history(NATIVE if fault != "id" else IDS[0], h.journal_hash, h.current)
    if fault is None:
        first = verify()
        assert h.files == original and len(first) == 64 and verify() == first
        h.files[name] += b" "
        assert verify() != first  # reviewed evidence changes even for different serialization
        return
    if fault.startswith("missing"):
        del h.files[h.paths[int(fault[-1])]]
    elif fault.startswith("prefix"):
        h.files[h.paths[int(fault[-1])]] += b" "
    elif fault == "journal":
        h.journal_hash = "0"*64
    elif fault == "live":
        h.current["components"].clear()
    elif fault == "directory":
        h.root.lstat.return_value.st_mode = 0o40755
    elif fault == "symlink":
        h.root.resolve.return_value = "elsewhere"
    elif fault == "duplicate":
        h.files[name] = b'{"status":"rolled_back",' + h.files[name][1:]
    elif fault != "id":
        old = h.final[fault]
        h.final[fault] = {} if isinstance(old, dict) else False if isinstance(old, bool) else "altered"
        h.files[name] = raw(h.final)
    with pytest.raises((PermissionError, FileNotFoundError)):
        verify()


def test_sealed_observation_binds_history_and_preserves_regular_probes(history, monkeypatch):
    compile(install._MAINTENANCE_PROBE, "<maintenance>", "exec")
    assert install._NATIVE_MATCH in install.REFRESH_PROBE
    assert "history=history" not in install.INITIAL_READONLY_NATIVE_PROBE
    assert not issubclass(install.EnrollmentHost, install.MaintenanceRefreshHost)
    host = object.__new__(install.MaintenanceRefreshHost)
    def observe(probe):
        assert probe == install._MAINTENANCE_PROBE
        return dict(staged_release=NATIVE, effective=history.current, history=history.journal_hash)
    monkeypatch.setattr(host, "_observe_native", observe)
    result = host.native_observation()
    assert result["administrator_history_sha256"] == worker.verified_maintenance_history(
        NATIVE, history.journal_hash, history.current)
    del history.files[history.paths[-1]]
    with pytest.raises(PermissionError, match="MAINTENANCE_COMPONENT_HISTORY_MISMATCH"):
        host.native_observation()


@pytest.mark.parametrize("fault", [None, "pending", "decision", "receipt", "journal", "drift", "ordinary"])
def test_history_bound_only_to_exact_helper(staged, monkeypatch, fault):
    s = staged
    for item in s.items.values():
        item["State"]["OOMKilled"] = False
    m = dict(s.m, release_id=NATIVE)
    s.current["release_id"] = IDS[-1]
    active = dict(manifest=m, profile={}, review_source_sha=s.host.active_review_sha)
    monkeypatch.setattr(root.dispatcher, "load_installed", lambda: (s.host, m, {}))
    monkeypatch.setattr(root.live, "active_staged_offer", lambda: active)
    path = s.host._journal_path(m)
    j = dict(s.journal, release_id=NATIVE, manifest_sha256=digest(m), scope_sha256=m["scope_sha256"])
    if fault == "journal":
        j["outcome"] = "rollback_verified"
    put(path, j)
    if fault == "pending":
        put(s.auth/"requests"/"pending.json", {})
    monkeypatch.setattr(worker, "root_read", lambda p, mode, maximum: p.read_bytes())
    checks = []
    def history(rid, journal_hash, current):
        assert rid == NATIVE and journal_hash == fingerprint(path.read_bytes()) and current == s.current
        checks.append("history")
        if fault == "receipt":
            raise PermissionError
        if fault == "drift":
            s.current["manifest_sha256"] = "f"*64
        return "1"*64
    def decision(manifest, journal):
        assert manifest == m and journal == j
        checks.append("decision")
        if fault == "decision":
            raise PermissionError
    monkeypatch.setattr(worker, "verified_maintenance_history", history)
    monkeypatch.setattr(root, "_prior_decision", decision)
    if fault is not None:
        with pytest.raises((PermissionError, ScopedBackportDenied)):
            root.review_baseline(helper=fault != "ordinary")
        if fault == "ordinary":
            assert not checks
        return
    host, manifest, baseline = root.review_baseline(helper=True)
    assert host is s.host and manifest == m and checks == ["history", "decision"]
    peers = {n: root.live.peer_snapshot(s.items[n], n) for n in s.current["components"]}
    assert baseline == dict(prior_release_id=IDS[-1], offer_sha256=digest(active),
                            peer_snapshot_sha256=digest(peers),
                            administrator_history_sha256="1"*64, readback_sha256=digest(s.current))
    s.items["jason-runtime"]["Config"]["Env"].append("CHANGED=1")
    assert root.review_baseline(helper=True)[2] != baseline


@pytest.mark.parametrize("mode", ["same", "history", "rollback", "failed", "pending", "changed", "wrong_scope"])
def test_maintenance_probe_preserves_journal_branches(mode):
    import hashlib
    probe = install._MAINTENANCE_PROBE
    prefix = probe[probe.index("host,m,p=d.load_installed()"):probe.index("cfg=json.loads(w.root_read")]
    manifest = dict(release_id=NATIVE, scope_sha256="a"*64, targets=[dict(name="runtime")])
    journal = dict(release_id=NATIVE, scope_sha256=manifest["scope_sha256"], manifest_sha256=digest(manifest),
                   outcome={"rollback":"rollback_verified", "failed":"failed_before_mutation",
                            "pending":"pending"}.get(mode, "production_components_verified"))
    if mode == "wrong_scope":
        journal["scope_sha256"] = "b"*64
    live = MagicMock()
    live.readback.verify_live.return_value = dict(release_id=NATIVE if mode == "same" else IDS[-1])
    live.digest.side_effect = digest
    live.root_json.return_value = journal
    env = dict(d=SimpleNamespace(load_installed=lambda: (MagicMock(), manifest, {})), l=live,
               w=SimpleNamespace(root_read=lambda *a, **kw: raw({} if mode == "changed" else journal)),
               json=json, hashlib=hashlib)
    if mode in ("pending", "wrong_scope", "changed"):
        with pytest.raises((AssertionError, PermissionError)):
            exec(prefix, env)
        return
    exec(prefix, env)
    assert env["history"] == (digest(journal) if mode == "history" else None)
    assert live.exact_original.call_count == int(mode in ("rollback", "failed"))


def test_fixed_history_predecessor_is_not_caller_selected(history):
    assert worker.maintenance_history_predecessor(history.current) == NATIVE
    with pytest.raises(PermissionError, match="HISTORY_MISMATCH"):
        worker.maintenance_history_predecessor(dict(history.current, release_id=IDS[0]))
    first = json.loads(history.files[history.paths[0]])
    first["previous_release_id"] = "release-"+"f"*16
    history.files[history.paths[0]] = raw(first)
    with pytest.raises(PermissionError, match="HISTORY_MISMATCH"):
        worker.maintenance_history_predecessor(history.current)


@pytest.mark.parametrize("fault", [None, "wrong_history", "missing_offer", "missing_journal",
    "unverified", "signature", "pending", "active_journal", "target_drift", "peer_drift", "pointer"])
def test_unsigned_fixed_closure_uses_original_signed_history_only(staged, monkeypatch, fault):
    from test_controller_dependency_closure import dependency_plan
    from tools import pmv4_objective_controller_upgrade as binding
    s = staged
    s.current["release_id"] = "release-" + "8"*16
    assert s.current["release_id"] not in worker._HISTORY_IDS
    monkeypatch.setattr(worker, "_HISTORY_LIVE", digest(s.current))
    for item in s.items.values():
        item["State"]["OOMKilled"] = False
    calls = []
    def pred(current):
        assert current == s.current
        if fault == "wrong_history":
            raise PermissionError("history pair")
        return s.prior["release_id"]
    def history_check(native_id, sha, current):
        assert native_id == s.prior["release_id"] and sha == fingerprint(s.path.read_bytes())
        assert current == s.current
        calls.append("history")
        if fault == "unverified":
            raise PermissionError("history mismatch")
        return "1"*64
    original_read = worker.root_read
    monkeypatch.setattr(worker, "maintenance_history_predecessor", pred)
    monkeypatch.setattr(worker, "verified_maintenance_history", history_check)
    def read(path, *args, **kw):
        if path == s.path:
            return path.read_bytes()
        return original_read(path, *args, **kw)
    monkeypatch.setattr(worker, "root_read", read)
    if fault == "missing_offer":
        (root.live.PRIVATE/"offers"/s.path.name).unlink()
    if fault == "missing_journal":
        s.path.unlink()
    if fault == "signature":
        f = s.plan/"verified-decision.json"
        row = json.loads(f.read_text()); row["signed_envelope"]["signature"] = "a"*88
        put(f,row)
    if fault == "pending":
        put(s.auth/"requests"/"pending.json",{})
    if fault == "active_journal":
        put(s.candidate, s.journal)
    if fault == "target_drift":
        s.items["jason-runtime"]["Image"] = "sha256:"+"f"*64
    if fault == "peer_drift":
        s.items["jason-mcp-pilot"]["State"]["OOMKilled"] = True
    if fault == "pointer":
        s.host.active_review_sha = "f"*40
    if fault is not None:
        with pytest.raises((PermissionError, ScopedBackportDenied, FileNotFoundError)):
            root.review_baseline(closure_schema=root.upgrade.DEPENDENCY_CLOSURE)
        return
    before = {p:p.read_bytes() for p in s.auth.rglob("*") if p.is_file()}
    host, manifest, baseline = root.review_baseline(closure_schema=root.upgrade.DEPENDENCY_CLOSURE)
    assert host is s.host and manifest == s.m and calls == ["history"]
    assert baseline["administrator_history_sha256"] == "1"*64
    assert baseline["prior_release_id"] == s.current["release_id"]
    plan = dependency_plan()
    scope = root.maintenance_scope(plan,"c"*40,"a"*40,manifest,baseline)
    assert scope["staged_baseline"] == baseline
    assert binding.profile_for(scope,"7"*64).expected_steps()[0]["arguments"]["scope_sha256"] == digest(scope)
    assert {p:p.read_bytes() for p in s.auth.rglob("*") if p.is_file()} == before
    with pytest.raises(ScopedBackportDenied, match="ACTIVE_RELEASE"):
        root.review_baseline()
    with pytest.raises(ScopedBackportDenied, match="LIVE_RECEIPT_REQUIRED"):
        root.review_baseline(helper=True)


@pytest.mark.parametrize("fault", ["extra", "history", "prior", "missing", "wrong_action", "finance"])
def test_staged_closure_scope_requires_exact_historical_commitments(fault, monkeypatch):
    monkeypatch.setattr(worker, "_HISTORY_LIVE", "3"*64)
    from test_controller_dependency_closure import dependency_plan, scope_for
    from tools import pmv4_objective_controller_upgrade as binding
    scope = scope_for(dependency_plan())
    scope["staged_baseline"] = dict(prior_release_id=scope["prior_release_id"],
        offer_sha256="1"*64, receipt_sha256="2"*64, readback_sha256="3"*64,
        administrator_history_sha256="4"*64, peer_snapshot_sha256="5"*64)
    binding.profile_for(scope, "7"*64)
    if fault == "extra": scope["staged_baseline"]["selected_path"] = "/tmp"
    if fault == "history": scope["staged_baseline"]["administrator_history_sha256"] = "x"
    if fault == "prior": scope["staged_baseline"]["prior_release_id"] = IDS[-1]
    if fault == "missing": scope["staged_baseline"].pop("peer_snapshot_sha256")
    if fault == "wrong_action": scope["action"] = root.upgrade.HELPER_ACTION
    with pytest.raises(PermissionError):
        binding.profile_for(scope,"7"*64,contract_version=binding.FINANCE_VERSION if fault=="finance" else binding.VERSION)


@pytest.mark.parametrize("fault", [None, "missing_journal", "changed_journal", "wrong_live", "same_stage", "active_intent"])
def test_unsigned_stage_binds_its_distinct_authenticated_history(history, monkeypatch, fault):
    from tools import owner_objective_current_install_plan as plan
    host = object.__new__(install.MaintenanceRefreshHost)
    host.p = plan
    host._bind_unsigned_history = True
    staged = "release-" + "9"*16
    current = deepcopy(history.current)
    if fault == "wrong_live":
        current["release_id"] = staged
    observed = dict(staged_release=NATIVE if fault == "same_stage" else staged,
                    effective=current, history=None,
                    native_intent_present=fault == "active_intent")
    monkeypatch.setattr(host, "_observe_native", lambda probe: dict(observed))
    journal = raw(dict(release_id=NATIVE, outcome="production_components_verified", mutation_attempted=True))
    reads = []
    def read(path, uid, mode, maximum):
        assert path == install.REPO.parent / "transactions" / (NATIVE + ".json")
        assert (uid, mode, maximum) == (0, 0o600, 16384)
        reads.append(path)
        if fault == "missing_journal":
            raise FileNotFoundError(path)
        return journal + b" " if fault == "changed_journal" else journal
    monkeypatch.setattr(install, "read", read)
    if fault in ("missing_journal", "changed_journal", "same_stage"):
        with pytest.raises((FileNotFoundError, PermissionError)):
            host.native_observation()
        return
    result = host.native_observation()
    if fault in ("wrong_live", "active_intent"):
        assert not reads and "administrator_history_sha256" not in result
        return
    assert result["staged_release"] == staged
    assert result["administrator_history_predecessor"] == NATIVE
    assert result["administrator_history_sha256"] == worker.verified_maintenance_history(
        NATIVE, history.journal_hash, current)
    assert result["native_intent_present"] is False and len(reads) == 1


def test_unsigned_history_preserves_successor_observation(history, monkeypatch):
    from tools import owner_objective_anchor_successor as successor
    from tools import owner_objective_current_install_plan as plan
    observed = dict(staged_release="release-" + "9"*16, effective=history.current,
                    native_intent_present=False)
    def unexpected_read(*args, **kwargs):
        pytest.fail("successor must not resolve separate-stage history")
    monkeypatch.setattr(install, "read", unexpected_read)
    for host_type in (install.MaintenanceRefreshHost, successor.AnchorSuccessorHost):
        host = object.__new__(host_type)
        host.p = plan
        monkeypatch.setattr(host, "_observe_native", lambda probe: dict(observed, history=None))
        assert host.native_observation() == observed
