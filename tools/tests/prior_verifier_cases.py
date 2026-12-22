"""Child process only. Use the independently reconstructed prior modules."""
from pathlib import Path
from types import SimpleNamespace
import json

import pytest

from administrator_history_fixture import history, synthetic_pair, NATIVE
from test_owner_objective_anchor_successor import case, make_private_host, p, s
from tools import owner_objective_prior_verifier as v
from tools import owner_objective_root_worker as worker


@pytest.mark.parametrize("fault", ["proof", "pins", "missing", "drift", "recheck"])
def test_separate_prior_review_and_recovery(case, tmp_path, monkeypatch, history, fault):
    root = Path.cwd() / "prior"
    for module in (s, s.install, worker, p):
        assert Path(module.__file__).resolve().is_relative_to(root)
    _, names = s.source_declarations((root / s.ENTRY).read_bytes())
    original = {n: (root.parent / "original" / n).read_bytes() for n in names}
    source = {n: (root / n).read_bytes() for n in names}
    assert v.source_digest(original) == v.BASE_MAP and v.source_digest(source) == v.VERIFIER_MAP
    assert b"class AnchorSuccessorHost(install.RefreshHost)" in original[v.SUCCESSOR]
    assert s.install._NATIVE_MATCH in s.install.REFRESH_PROBE
    observed = []

    def observe(probe, own):
        # Only simulate the read-only OS probe's return. The real prior
        # observer must validate all private receipts on every invocation.
        assert probe == s.install._MAINTENANCE_PROBE
        observed.append(json.loads(own) is not None)
        return p.canonical(dict(staged_release=NATIVE, effective=history.current,
            history=history.journal_hash, own_plan_records=(
                {"status": "indeterminate"} if observed[-1] else None)))

    data = SimpleNamespace(bootstrap=original, source=source, observe=observe)
    if fault == "missing":
        del history.files[history.paths[-1]]
        with pytest.raises(PermissionError):
            make_private_host(case, tmp_path, monkeypatch, prior=data)
        assert observed == [False] and not p.ANCHOR_HANDOFF.exists()
        return
    x = make_private_host(case, tmp_path, monkeypatch, prior=data)
    assert x.plan.evidence["native"]["administrator_history_sha256"]
    assert observed == [False]
    if fault == "drift":
        history.files[history.paths[-1]] += b" "
        with pytest.raises(PermissionError):
            x.dispatch()
        assert observed[-1] and not x.log
        return
    if fault == "recheck":
        del history.files[history.paths[0]]
        with pytest.raises(PermissionError):
            x.hosts[0]._unchanged(x.plan)
        return
    ref = x.decision.retained(x.plan)[0]
    x.fault[0] = "candidate-proof" if fault == "proof" else "write:active.json"
    result = x.dispatch()
    assert result["status"] == "verified_rolled_back" and result["claim_id"] == ref["claim_id"]
    assert len(observed) >= 5 and all(observed[1:])
    assert p.ANCHOR_CONFIG.read_bytes() == x.plan.before_pins
    assert x.states[p.UNITS[1]] == "active" and not p.ANCHOR_HANDOFF.exists()
    assert not (p.LEDGER / (x.plan.digest + ".ready.json")).exists()
    assert x.dispatch() is None
