"""Disposable evidence only. No real identities, issuer, provider, Docker or Root operations."""
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from test_staged_helper_review import staged, release_case, case, offer, put
from tools import owner_objective_current_install as install
from tools import owner_objective_root_worker as worker
from tools import scoped_backport_controller_upgrade_root as root
from tools.scoped_backport_release import ScopedBackportDenied

NATIVE = "release-" + "0"*16
IDS = ["release-" + str(i)*16 for i in range(1, 5)]


@pytest.fixture(autouse=True)
def synthetic_pair(monkeypatch):
    monkeypatch.setattr(worker, "_HISTORY_PAIR", fingerprint((NATIVE + ":" + IDS[-1]).encode()))
    monkeypatch.setattr(worker, "_HISTORY_IDS", tuple(IDS[:-1]))


def test_pair_is_exact():
    assert worker.maintenance_pair(NATIVE, IDS[-1])
    for wrong in (None, "../bad", IDS[0], IDS[-1]+" ", IDS[-1].upper()):
        assert not worker.maintenance_pair(NATIVE, wrong)
        assert not worker.maintenance_pair(wrong, IDS[-1])


def raw(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode()


def digest(value):
    return fingerprint(raw(value))


def fingerprint(data):
    return sha256(data).hexdigest()


@pytest.fixture
def history(monkeypatch):
    folder = MagicMock()
    folder.resolve.return_value = folder
    folder.lstat.return_value = SimpleNamespace(st_mode=0o40700, st_uid=0, st_gid=0)
    folder.__truediv__.side_effect = str
    monkeypatch.setattr(worker, "_HISTORY_ROOT", folder)
    journal = dict(release_id=NATIVE, outcome="production_components_verified", mutation_attempted=True)
    states = [dict(release_id=i, manifest_sha256=digest([i]), scope_sha256=digest([i]),
                   components={"runtime": {"container_id": str(n)}}) for n,i in enumerate([NATIVE]+IDS)]
    for state in states:
        state["components"]["jason-teams-gateway"] = dict(container_id="same", image_id="same")
    files, rows = {}, []
    paths = [i + "-administrator-led.json" for i in IDS]
    for i, rid in enumerate(IDS):
        prior, active = states[i:i+2]
        record = dict(release_id=rid, manifest_sha256=active["manifest_sha256"],
                      native_eligibility_not_claimed=True)
        packet, message = digest([i]), str(i)
        if i in (0, 3):
            record.update(previous_release_id=prior["release_id"], previous_readback_sha256=digest(prior),
                          packet_sha256=packet, owner_message_id=message,
                          root_component_readback_sha256=digest(active))
        else:
            record.update(original_readback_sha256=digest(prior), review_packet_sha256=packet,
                          owner_teams_message_id=message, original_component_readback=prior,
                          new_readback_sha256=digest(active))
        if i == 3:
            decision = dict(owner_entra_id="test", owner_message_url="test", owner_message_id=message,
                            owner_message_time="test", owner_decision_channel="Microsoft Teams",
                            packet_sha256=packet, release_id=rid, content="test decision")
            record.update(decision)
            record.update(kind="administrator-led", schema_version="1.0",
                status="deployed_pending_provider_write_canary", native_approval_registration_verified=True,
                original_component_readback=prior, original_components=prior["components"],
                protected_peers={"jason-teams-gateway": dict(id="same", image="same", running=True,
                                                            oom=False, status="running")},
                new_components=active["components"], original_policy_hashes={"policy":"old"},
                replacement_policy_hashes={"policy":"new"}, protected_source_prs=[1])
        files[paths[i]] = raw(record)
        rows.append([rid, fingerprint(files[paths[i]]), packet, message, digest(prior), record["manifest_sha256"]])
    def read(path, mode, maximum):
        assert mode == 0o600 and maximum == 262144
        if path not in files:
            raise FileNotFoundError
        return files[path]
    monkeypatch.setattr(worker, "root_read", read)
    journal_hash = digest(journal)
    monkeypatch.setattr(worker, "_HISTORY_PREFIX", digest([NATIVE, journal_hash, rows[:3], digest(states[3])]))
    monkeypatch.setattr(worker, "_HISTORY_DECISION", digest(decision))
    monkeypatch.setattr(worker, "_HISTORY_POLICY", digest([{"policy":{"before":"old","after":"new"}},[1]]))
    monkeypatch.setattr(worker, "_HISTORY_LIVE", digest(states[-1]))
    return SimpleNamespace(current=states[-1], paths=paths, files=files, root=folder,
                           journal_hash=journal_hash, final=record)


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
