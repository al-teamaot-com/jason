"""Private Root review retention and fixed native action routing; no live effect."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_owner_objective_ticket_core_release import plan_args
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_root_worker as worker
from tools import owner_objective_maintenance_anchor as anchor
from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
from tools.pmv4_teams_objective_store import RootObjectiveStore
from tools.scoped_backport_release import digest

CORE = ("RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", "ticket-core-policy-consumer-release-v1")
ALIGN = ("ALIGN-EXACT-JSON-REGISTRY-CONSUMERS", "json-registry-consumer-alignment-v1")
PUBLISH = worker.PRODUCTION_PUBLICATION
POLICY = {"schema_version": "1.0", "organization_id": "aot", "entries": []}


def fixture(tmp_path, monkeypatch, pair=PUBLISH):
    cfg = json.loads(plan_args()["native_config"])
    cfg["source_sha"] = "9"*40
    rollback = "3"*40 if pair == CORE else "1"*40
    scope = dict(action=pair[0], scope_schema_id=pair[1], source_sha="1"*40,
                 reviewed_sha="2"*40, rollback_sha=rollback)
    args = dict(component_id="coordinated-release", candidate_sha="1"*40, rollback_sha=rollback,
                action_id=pair[0], scope_schema_id=pair[1])
    if pair == PUBLISH:
        scope["selection_policy"] = deepcopy(POLICY)
        scope["selection_policy_sha256"] = digest(POLICY)
        args["selection_policy_sha256"] = digest(POLICY)
    args.update(scope_sha256=digest(scope), manifest_sha256=digest(scope))
    profile = ReviewedNativeProfile("coordinated-release", cfg["policy_digest"],
        "Exact synthetic production review", "An independently reviewed bounded private scope",
        "No card, approval or execution", (dict(capability_name="release.production.native.promote",
            capability_version="2.0.0", arguments=args),), maximum_lifetime_seconds=900)
    root = tmp_path / "private"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    actions = worker.RegisteredNativeOperations((), allow_empty=True)
    ports = dict(registered_profiles=actions.profiles, policy_digest=cfg["policy_digest"],
                 current_owner_identity=lambda *args: cfg["owner_identity_id"])
    monkeypatch.setattr(worker, "root_read", lambda path: p.canonical(
        dict(ready=True, source_sha=cfg["source_sha"])))
    offer = dict(scope=scope, profile=profile.material(), profile_sha256=profile.sha256)
    state = dict(offer=offer, admitted=pair, calls=[])
    def call(operation, *values, **kwargs):
        state["calls"].append((operation, values, deepcopy(kwargs)))
        if operation == "production-admission":
            return dict(action_id=state["admitted"][0], scope_schema_id=state["admitted"][1],
                capability_name="release.production.native.promote", capability_version="2.0.0")
        assert operation == "review-production"
        assert values[:2] == pair
        assert values[2:] == (scope["source_sha"], scope["reviewed_sha"], scope["rollback_sha"])
        assert kwargs == ({"selection_policy": POLICY} if pair == PUBLISH else {})
        return deepcopy(state["offer"])
    monkeypatch.setattr(worker, "anchor_call", call)
    message = dict(schema_version="1.0", operation="prepare", observation_id="0"*32,
        component_id="coordinated-release", candidate_sha=scope["source_sha"],
        reviewed_sha=scope["reviewed_sha"], rollback_sha=scope["rollback_sha"],
        action_id=pair[0], scope_schema_id=pair[1])
    if pair == PUBLISH:
        message["selection_policy"] = deepcopy(POLICY)
    context = (store, actions, ports, {}, p.canonical)
    return SimpleNamespace(cfg=cfg, store=store, message=message, state=state,
        context=context, profile=profile, call=lambda value=None: worker.process(
            message if value is None else value, cfg, context))


@pytest.mark.parametrize("pair", (ALIGN, PUBLISH))
def test_prepare_retains_exact_private_offer_without_authority_or_effect(tmp_path, monkeypatch, pair):
    f = fixture(tmp_path, monkeypatch, pair)
    result = f.call()
    retained = f.store.reviewed_offer("coordinated-release")
    assert retained["scope"] == f.state["offer"]["scope"]
    assert result["expected_steps"] == list(f.profile.expected_steps())
    assert [row[0] for row in f.state["calls"]] == ["review-production", "production-admission"]
    assert not list(f.store.root.glob("planapproval-*"))
    assert not list(f.store.root.glob("*handoff*"))
    if pair == PUBLISH:
        f.message["selection_policy"]["entries"].append({"untrusted": True})
        assert f.store.reviewed_offer("coordinated-release") == retained


@pytest.mark.parametrize("change", [
    {"scope_schema_id": "ticket-core-policy-consumer-release-v1"},
    {"component_id": "coordinated-controller"},
    {"path": "/caller/native-handler"},
    {"selection_policy": None},
    {"action_id": "ALIGN-EXACT-JSON-REGISTRY-CONSUMERS"},
])
def test_bad_prepare_cannot_retain_or_dispatch_scope(tmp_path, monkeypatch, change):
    f = fixture(tmp_path, monkeypatch)
    message = {**f.message, **change}
    with pytest.raises(PermissionError):
        f.call(message)
    assert f.store.reviewed_offer("coordinated-release") is None
    assert f.state["calls"] == []


def test_old_contract_or_changed_owner_cannot_prepare(tmp_path, monkeypatch):
    f = fixture(tmp_path, monkeypatch)
    f.cfg["production_release_contract_version"] = "1.0.0"
    with pytest.raises(PermissionError):
        f.call()
    f.cfg["production_release_contract_version"] = "2.0.0"
    f.context[2]["current_owner_identity"] = lambda *args: None
    with pytest.raises(PermissionError):
        f.call()
    assert f.state["calls"] == []


def test_another_independently_admitted_action_is_not_this_action(tmp_path, monkeypatch):
    f = fixture(tmp_path, monkeypatch)
    f.state["admitted"] = ALIGN
    with pytest.raises(PermissionError):
        f.call()
    assert f.store.reviewed_offer("coordinated-release") is None


def test_prepared_policy_digest_must_equal_the_requested_private_payload(tmp_path, monkeypatch):
    f = fixture(tmp_path, monkeypatch)
    changed = deepcopy(f.state["offer"])
    changed["scope"]["selection_policy"] = {"schema_version": "1.0", "organization_id": "other", "entries": []}
    changed["scope"]["selection_policy_sha256"] = digest(changed["scope"]["selection_policy"])
    step = changed["profile"]["steps"][0]
    step["arguments"]["selection_policy_sha256"] = changed["scope"]["selection_policy_sha256"]
    step["arguments"]["scope_sha256"] = step["arguments"]["manifest_sha256"] = digest(changed["scope"])
    profile = ReviewedNativeProfile(**{**changed["profile"], "steps": tuple(changed["profile"]["steps"])})
    changed["profile_sha256"] = profile.sha256
    f.state["offer"] = changed
    with pytest.raises(PermissionError):
        f.call()
    assert f.store.reviewed_offer("coordinated-release") is None


@pytest.mark.parametrize("pair", [
    ("CALLER-COMMAND", "caller-command-v1"),
    (PUBLISH[0], ALIGN[1]), (ALIGN[0], PUBLISH[1]),
    ("RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER", PUBLISH[1]),
])
def test_fixed_anchor_rejects_unknown_or_crossed_module_selector(pair):
    with pytest.raises(PermissionError):
        anchor.production_handler(*pair)


@pytest.mark.parametrize("pair", (CORE, ALIGN, PUBLISH))
def test_exact_production_handler_reauthorizes_and_retains_one_handoff(tmp_path, monkeypatch, pair):
    """Exercise the real inherited execute path, not a stub production handler."""
    f = fixture(tmp_path, monkeypatch, pair)
    retained = f.state["offer"]
    handler = worker.TicketCoreProductionObjective(retained, f.cfg)
    monkeypatch.setattr(worker, "PRIVATE", f.store.root)
    handoff = f.store.root / "maintenance-handoff.json"
    reference = dict(approval_id="planapproval-objective-"+"a"*32, step_index=0,
        plan_fingerprint="b"*64, claim_id="c"*64, owner_evidence_sha256="d"*64)
    claim = dict(reference, step_material=f.profile.expected_steps()[0])
    calls = []
    def reauthorize():
        calls.append(claim["claim_id"])
        return claim
    with pytest.raises(PermissionError, match="CLAIM_CHANGED"):
        handler.execute(dict(claim, claim_id="e"*64), reauthorize=reauthorize)
    assert not handoff.exists()
    with pytest.raises(PermissionError, match="HANDOFF_PENDING"):
        handler.execute(claim, reauthorize=reauthorize)
    expected = dict(scope_sha256=f.profile.steps[0]["arguments"]["scope_sha256"], reference=reference)
    assert json.loads(handoff.read_bytes()) == expected
    assert handoff.stat().st_mode & 0o777 == 0o400
    original_inode = handoff.stat().st_ino
    monkeypatch.setattr(worker, "root_read", lambda path, mode: path.read_bytes())
    with pytest.raises(PermissionError, match="HANDOFF_PENDING"):
        handler.execute(claim, reauthorize=reauthorize)
    assert json.loads(handoff.read_bytes()) == expected and handoff.stat().st_ino == original_inode
    assert calls == ["c"*64]*3
