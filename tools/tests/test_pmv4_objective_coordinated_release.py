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
        self.journal = dict(d, manifest_sha256=digest(m), scope_sha256=m["scope_sha256"])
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
        self.journal["outcome"] = outcome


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
