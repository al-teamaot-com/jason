"""Signed Teams claim through the native release transaction, using disposable fixtures."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import tempfile

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_scoped_backport_coordinated import FakeHost, normal_manifest, normal_profile
from tools import pmv4_objective_coordinated_release as binding
from tools import scoped_backport_coordinated as co
from tools.pmv4_teams_objective_admission import plan_digest, TeamsObjectiveDenied
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools.scoped_backport_release import ScopedBackportDenied, digest


@pytest.fixture
def release_case(case):
    original, envelope, sign, verify = case
    m = normal_manifest()
    p = normal_profile(m)
    adapter = binding.CoordinatedReleaseObjective(m, p, "b" * 64)
    profile = adapter.profile
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0]}]
    material["scope"]["allowed_capabilities"] = [co.TEAMS_RELEASE_CAPABILITY]
    material["scope"]["expires_at"] = (NOW + timedelta(minutes=10)).isoformat()
    ports = {**verify.ports, "allowed_components": frozenset({co.TEAMS_RELEASE_COMPONENT}),
             "registered_profiles": (profile,)}
    registry = {k: ports[k] for k in ("policy_digest", "allowed_components", "registered_profiles")}
    with tempfile.TemporaryDirectory(prefix="native-release-teams-", dir="/tmp") as temp:
        store = RootObjectiveStore(root=Path(temp), production=False)
        aid = original["approval_id"]
        staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
            allowed_requesters=frozenset({"jason-release-manager"}),
            native_preflight=lambda _: True, **registry)
        store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
        envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
        sign()
        args = dict(approval_id=aid, step_index=0, signed_envelope=envelope,
                    at=NOW, verify_ports=ports, native_preflight=lambda *a: True)
        claim = store.claim(**args)
        yield store, m, p, adapter, claim, args


class TeamsHost(FakeHost):
    def __init__(self, store, m, claim, failures=()):
        super().__init__(m, None, failures)
        self.directory = store.root / claim["approval_id"]
        self.journal = {}
    def verify_teams_claim(self, m, reference):
        assert self.locked
        return co.retained_teams_claim(reference,
            read_record=lambda name: __import__("json").loads((self.directory / name).read_text()),
            capability=co.TEAMS_RELEASE_CAPABILITY, arguments=co.teams_release_arguments(m))
    def record_intent(self,m,d,b):
        super().record_intent(m,d,b)
        self.journal = dict(d, manifest_sha256=digest(m), scope_sha256=m["scope_sha256"],
            protected_before=dict(b), previous_readback={"release_id": "original"},
            mutation_attempted=False, status="intent_durable_no_mutation")
    def consume_teams_claim(self,m,r):
        self.verify_teams_claim(m,r)
        self.event("teams_consume")
        self.consumed.add(r["approval_id"])
    def consume_owner_proof(self,*a):
        pytest.fail("Legacy bearer consumption must not be used")
    def owner_public_key(self):
        pytest.fail("Legacy bearer verifier must not be used")
    def _require_current_staged_scope(self):
        assert self.locked
    def _journal(self,m):
        return self.journal
    def authorization_consumed(self,m,journal):
        self.verify_teams_claim(m,journal["teams_claim"])
        return journal["approval_id"] in self.consumed
    def record_outcome(self,m,outcome,error=""):
        super().record_outcome(m,outcome,error)
        self.journal.update(outcome=outcome,status="outcome_recorded")
    def promote_exact_target(self,m,t):
        self.journal["mutation_attempted"] = True
        return super().promote_exact_target(m,t)


def test_native_release_signed_claim_and_verified_completion(release_case,monkeypatch):
    store,m,p,adapter,claim,args = release_case
    h = TeamsHost(store,m,claim)
    monkeypatch.setattr(adapter,"_offer",lambda **kw:(h,m,p))
    def reauthorize():
        assert h.locked
        return store.claim(**args,readback_only=True)
    adapter.execute(claim,reauthorize=reauthorize)
    assert h.outcomes == ["production_components_verified"]
    assert h.events.count("teams_consume") == 1
    readbacks=[]
    def verify(m,journal):
        assert h.locked and h.frozen
        readbacks.append(journal)
    monkeypatch.setattr(binding.maintenance,"verify_successful_predecessor",verify)
    store.complete_from_native_readback(approval_id=claim["approval_id"],step_index=0,
                                         native_readback=adapter.readback)
    assert readbacks
    assert store.status(approval_id=claim["approval_id"])["state"]=="verified_complete"


@pytest.mark.parametrize("fault",["revoked","changed","rollback","retained_tamper"])
def test_native_release_fails_closed_or_restores_original(release_case,fault):
    store,m,p,adapter,claim,args = release_case
    failures=("promote_"+m["targets"][-1]["name"],) if fault=="rollback" else ()
    h=TeamsHost(store,m,claim,failures)
    if fault=="revoked":
        store.revoke_from_root(approval_id=claim["approval_id"],verified_revocation_sha256="5"*64)
    if fault=="retained_tamper":
        path=h.directory/"delivery.json"
        import json
        delivery=json.loads(path.read_text())
        delivery["provider_message_id"]="changed"
        path.write_text(json.dumps(delivery))
    def reauthorize():
        assert h.locked
        if fault=="changed":
            return {**claim,"claim_id":"9"*64}
        return store.claim(**args,readback_only=True)
    with pytest.raises((TeamsObjectiveDenied,ScopedBackportDenied,RuntimeError)):
        co.governed_promote_teams(m,p,host=h,original_claim=claim,reauthorize=reauthorize)
    assert h.live=={t["name"]:t["rollback_image"] for t in m["targets"]}
    assert h.frozen
    if fault!="rollback":
        assert not h.consumed


def test_historical_receipt_is_read_only_and_bound_to_original_claim(release_case,monkeypatch):
    store,m,p,adapter,claim,args=release_case
    ports=args["verify_ports"]
    read=dict(approval_id=claim["approval_id"],step_index=0,
              signed_envelope=args["signed_envelope"],authenticator=ports["authenticator"],
              allowed_machine_identities=ports["allowed_machine_identities"])
    before={f.name:f.read_bytes() for f in (store.root/claim["approval_id"]).glob("*.json")}
    retained,outcome=store.historical_native_claim(**read)
    assert retained=={k:v for k,v in claim.items() if k!="already_verified"} and outcome is None
    assert before=={f.name:f.read_bytes() for f in (store.root/claim["approval_id"]).glob("*.json")}
    h=TeamsHost(store,m,claim)
    monkeypatch.setattr(adapter,"_offer",lambda **kw:(h,m,p))
    adapter.execute(claim,reauthorize=lambda:store.claim(**args,readback_only=True))
    monkeypatch.setattr(binding.maintenance,"verify_successful_predecessor",lambda *a:None)
    verified=store.complete_from_native_readback(approval_id=claim["approval_id"],step_index=0,
                                                  native_readback=adapter.readback)
    # After expiry, authorization to execute is gone, but the historical
    # proof of the already completed effect remains readable.
    with pytest.raises(TeamsObjectiveDenied):
        store.claim(**{**args,"at":NOW+timedelta(days=1)},readback_only=True)
    assert store.historical_native_claim(**read)==(retained,verified)
    bad=deepcopy(read["signed_envelope"])
    bad["interaction"]["selections"]["card_challenge"]="0"*48
    with pytest.raises(TeamsObjectiveDenied):
        store.historical_native_claim(**{**read,"signed_envelope":bad})
    assert h.events.count("teams_consume")==1


@pytest.mark.parametrize("fault",["absent","journal","symlink","missing_parent","changed_live","foreign_claim","other_authority"])
def test_no_intent_proof_requires_trusted_absence_and_original_live_scope(release_case,monkeypatch,tmp_path,fault):
    import json
    store,m,p,adapter,claim,args=release_case
    host=TeamsHost(store,m,claim)
    tx=tmp_path/"transactions"; tx.mkdir()
    journal=tx/(m["release_id"]+".json")
    auth=tmp_path/"auth";(auth/"owner-approvals").mkdir(parents=True)
    if fault=="journal":
        journal.write_text("{}")
    if fault=="symlink":
        journal.symlink_to(tx/"missing")
    if fault=="missing_parent":
        tx.rmdir()
    if fault=="other_authority":
        (auth/"owner-approvals"/journal.name).touch()
    monkeypatch.setattr(binding.dispatcher,"AUTH",auth)
    monkeypatch.setattr(adapter,"_offer",lambda **kw:(host,m,p))
    monkeypatch.setattr(host,"_journal_path",lambda _:journal,raising=False)
    def custody(path):
        assert host.locked
        if not path.is_dir():
            raise PermissionError("untrusted journal custody")
    monkeypatch.setattr(binding.live,"trusted_directory",custody)
    monkeypatch.setattr(binding.live,"root_directory",custody)
    def observe():
        assert host.locked
        return {"release_id":"previous-release"}
    monkeypatch.setattr(binding.live.readback,"verify_live",observe)
    monkeypatch.setattr(binding.live,"required_container",lambda name:{"name":name})
    monkeypatch.setattr(binding.live,"exact_original",lambda row,target:
        fault!="changed_live" and row["name"]==target["name"])
    monkeypatch.setattr(binding.live,"inspect_container",lambda name:None)
    monkeypatch.setattr(host,"_rollback_name",lambda name,m:name+"-retained",raising=False)
    if fault=="foreign_claim":
        claim={**claim,"claim_id":"f"*64}
    if fault in ("journal","symlink"):
        assert adapter.prove_unattempted(claim) is False
    elif fault=="absent":
        assert adapter.prove_unattempted(claim) is True
    else:
        with pytest.raises(PermissionError):
            adapter.prove_unattempted(claim)
    assert not host.consumed and not host.outcomes
    assert host.live=={t["name"]:t["rollback_image"] for t in m["targets"]}


def test_expired_unattempted_claim_retains_failure_and_never_reopens(release_case,monkeypatch):
    store,m,p,adapter,claim,args=release_case
    aid=claim["approval_id"]
    scope=store._enrollment(store._plan(aid))["material"]["scope"]
    from datetime import datetime
    expired=datetime.fromisoformat(scope["expires_at"])+timedelta(seconds=1)
    proof=[]
    def no_effect(c):
        proof.append(c)
        return True
    kwargs=dict(approval_id=aid,step_index=0,native_proof=no_effect)
    assert store.complete_expired_unattempted(at=NOW,**kwargs) is None
    assert proof==[]
    assert store.complete_expired_unattempted(at=expired,**{**kwargs,"native_proof":lambda _:False}) is None
    assert store.status(approval_id=aid)["state"]=="indeterminate"
    record=store.complete_expired_unattempted(at=expired,**kwargs)
    assert record["status"]=="verified_not_started"
    assert record["claim_id"]==claim["claim_id"] and record["scope_sha256"]==m["scope_sha256"]
    assert store.complete_expired_unattempted(at=expired+timedelta(minutes=1),**kwargs)==record
    assert len(proof)==1
    assert store.status(approval_id=aid)["state"]=="verified_not_started"
    ports=args["verify_ports"]
    retained,outcome=store.historical_native_claim(approval_id=aid,step_index=0,
        signed_envelope=args["signed_envelope"],authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    assert retained["claim_id"]==claim["claim_id"] and outcome==record
    # Even an unexpected wall-clock rollback cannot reopen a terminal claim.
    with pytest.raises(TeamsObjectiveDenied,match="TERMINAL_NO_EFFECT"):
        store.claim(**args,readback_only=True)
    with pytest.raises(TeamsObjectiveDenied,match="TERMINAL_NO_EFFECT"):
        store.complete_from_native_readback(approval_id=aid,step_index=0,
                                             native_readback=lambda c:pytest.fail("readback executed"))


@pytest.mark.parametrize("failure", ["before_effects", "during_effects", "interrupted"])
def test_consumed_native_failure_settles_original_plan_without_replay(release_case, monkeypatch, failure):
    from types import SimpleNamespace
    store, m, p, adapter, claim, args = release_case
    fault = ("enter_freeze" if failure == "before_effects" else
             "promote_" + m["targets"][-1]["name"] if failure == "during_effects" else "verify_steady")
    host = TeamsHost(store, m, claim, (fault,))
    monkeypatch.setattr(adapter, "_offer", lambda **kw: (host, m, p))
    monkeypatch.setattr(host, "_frozen", lambda _: host.frozen or pytest.fail("policy changed"), raising=False)
    monkeypatch.setattr(binding.live.readback, "read", lambda: host.journal["previous_readback"])
    monkeypatch.setattr(binding.live.readback, "verify_live", lambda: {"release_id": "original"})
    monkeypatch.setattr(binding, "datetime", SimpleNamespace(now=lambda _: NOW+timedelta(seconds=5)))
    with pytest.raises(RuntimeError):
        adapter.execute(claim, reauthorize=lambda: store.claim(**args, readback_only=True))
    if failure == "interrupted":
        assert host.journal["outcome"] == "recovery_required"
        monkeypatch.setattr(host, "_bound", lambda _: None, raising=False)
        # Run the EXISTING host recovery algorithm on disposable native ports.
        recovered = binding.live.CoordinatedHost.recover(host, m)
        assert recovered["status"] == "interrupted_rollback_verified_breaker_open"
        assert host.breaker
    expected = "verified_not_started" if failure == "before_effects" else "verified_rolled_back"
    native_before = deepcopy(host.journal)
    mutations_before = [event for event in host.events if event.startswith(("promote_", "restore_", "teams_consume"))]
    decision_before = (host.directory/"verified-decision.json").read_bytes()
    store = RootObjectiveStore(root=store.root, production=False)
    outcome = store.complete_from_native_readback(approval_id=claim["approval_id"], step_index=0,
        native_readback=adapter.readback)
    assert outcome["status"] == expected
    assert outcome["native_result_sha256"] == digest(native_before)
    assert outcome["verified_at"] == (NOW+timedelta(seconds=5)).isoformat()
    assert store.status(approval_id=claim["approval_id"])["state"] == expected
    assert store.status(approval_id=claim["approval_id"])["completed_steps"] == 0
    ports = args["verify_ports"]
    read = dict(approval_id=claim["approval_id"], step_index=0,
        signed_envelope=args["signed_envelope"], authenticator=ports["authenticator"],
        allowed_machine_identities=ports["allowed_machine_identities"])
    for _ in range(3):
        assert store.historical_native_claim(**read)[1] == outcome
    with pytest.raises(TeamsObjectiveDenied, match="TERMINAL_NO_EFFECT"):
        store.claim(**args, readback_only=True)
    assert (host.directory/"verified-decision.json").read_bytes() == decision_before
    assert host.journal == native_before
    assert [event for event in host.events if event.startswith(("promote_", "restore_", "teams_consume"))] == mutations_before
    assert host.events.count("teams_consume") == 1
    assert host.live == {t["name"]: t["rollback_image"] for t in m["targets"]}


@pytest.mark.parametrize("fault", ["unresolved", "changed_claim", "unconsumed", "changed_live", "changed_peers", "changed_readback", "missing_live_readback", "mutation_claimed_no_effect"])
def test_native_terminal_readback_requires_exact_original_state(release_case, monkeypatch, fault):
    store, m, p, adapter, claim, args = release_case
    host = TeamsHost(store, m, claim, ("enter_freeze",))
    monkeypatch.setattr(adapter, "_offer", lambda **kw: (host, m, p))
    monkeypatch.setattr(host, "_frozen", lambda _: host.frozen or pytest.fail("policy changed"), raising=False)
    monkeypatch.setattr(binding.live.readback, "read", lambda: host.journal["previous_readback"])
    monkeypatch.setattr(binding.live.readback, "verify_live", lambda: {"release_id": "original"})
    with pytest.raises(RuntimeError):
        adapter.execute(claim, reauthorize=lambda: store.claim(**args, readback_only=True))
    if fault == "unresolved": host.journal["outcome"] = "recovery_required"
    elif fault == "changed_claim": host.journal["teams_claim"] = {**host.journal["teams_claim"], "claim_id": "0"*64}
    elif fault == "unconsumed": host.consumed.clear()
    elif fault == "changed_live": host.live[m["targets"][0]["name"]] = "foreign"
    elif fault == "changed_peers": host.peers[next(iter(host.peers))] = "changed"
    elif fault == "changed_readback": monkeypatch.setattr(binding.live.readback, "read", lambda: {"release_id": "foreign"})
    elif fault == "missing_live_readback": monkeypatch.setattr(binding.live.readback, "verify_live", lambda: None)
    elif fault == "mutation_claimed_no_effect": host.journal["mutation_attempted"] = True
    with pytest.raises((PermissionError, AssertionError)):
        store.complete_from_native_readback(approval_id=claim["approval_id"], step_index=0,
            native_readback=adapter.readback)
    assert store.status(approval_id=claim["approval_id"])["state"] == "indeterminate"
    assert not list(host.directory.glob("not-started-*.json"))
    assert not list(host.directory.glob("rolled-back-*.json"))
