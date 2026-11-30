"""Source-only contract checks for exact signed Root JSON policy activation."""
import base64
from hashlib import sha256
import json
from pathlib import Path

import pytest

from tools import owner_objective_root_json_policy as domain
from tools.owner_objective_current_scope import ANCHOR_FILES, anchor_source_declarations

BASE = Path(__file__).resolve().parents[1]
DEST = "/etc/jason-owner-release/coordinated-readback/teams-workflow-policy-v1.json"


def encoded(raw):
    return base64.b64encode(raw).decode()


def fixture():
    disabled, enabled = b'{"enabled":false}', b'{"enabled":true}'
    meta = dict(
        schema_version="jason-universal-teams-policy-activation-review-v1",
        execution_approval_required=True,
        independent_exact_signed_owner_evidence_required=True,
        standing_authority=False,
        provider_writes_prior_to_approval_allowed=False,
        allowed_running_service_to_restart_only_if_approved="jason-runtime",
        policy=dict(destination=DEST, required_uid=0, required_gid=0,
                    required_mode="0444", internal_canary_only=True,
                    approval_authority_is_not_modified=True,
                    disabled_sha256=sha256(disabled).hexdigest(),
                    enabled_pilot_sha256=sha256(enabled).hexdigest()))
    registry = dict(schema_version="1.0", policies=[
        dict(policy_id="teams.workflow", target=DEST, consumer="jason-runtime",
             validator="teams.workflow.v1", maximum_bytes=131072,
             protected_services=["jason-mcp-pilot", "jason-teams-gateway",
                                 "jason-pmv4-ticket-core", "openbao"])])
    bundle = dict(policy_id="teams.workflow",
                  manifest_b64=encoded(json.dumps(meta).encode()),
                  disabled_b64=encoded(disabled), enabled_b64=encoded(enabled))
    return registry, bundle


def test_root_registration_is_bounded_and_independently_selected():
    registry, bundle = fixture()
    selection = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    assert selection["target"] == DEST
    assert domain.reviewed_bundle(selection, bundle).registration.consumer == "jason-runtime"
    with pytest.raises(PermissionError, match="UNREGISTERED"):
        domain.exact_registry(json.dumps(registry).encode(), "forged.policy")


@pytest.mark.parametrize("field,value", [
    ("standing_authority", True),
    ("provider_writes_prior_to_approval_allowed", True),
    ("independent_exact_signed_owner_evidence_required", False),
    ("allowed_running_service_to_restart_only_if_approved", "jason-teams-gateway"),
])
def test_reviewed_manifest_rejects_authority_or_scope_weakening(field, value):
    registry, bundle = fixture()
    entry = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    manifest = json.loads(base64.b64decode(bundle["manifest_b64"]))
    manifest[field] = value
    bundle["manifest_b64"] = encoded(json.dumps(manifest).encode())
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.reviewed_bundle(entry, bundle)


def test_manifest_exact_bytes_must_match_disabled_and_enabled():
    registry, bundle = fixture()
    entry = domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    bundle["enabled_b64"] = encoded(b'{"enabled":false}')
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.reviewed_bundle(entry, bundle)


def test_unknown_keys_and_foreign_path_denied():
    registry, bundle = fixture()
    registry["policies"][0]["target"] = "policy.json"
    with pytest.raises(PermissionError, match="FIXED_ROOT_POLICY_DIRECTORY"):
        domain.exact_registry(json.dumps(registry).encode(), "teams.workflow")
    registry, bundle = fixture()
    bundle["root_command"] = "id"
    with pytest.raises(PermissionError, match="EXACT_BUNDLE"):
        domain.reviewed_bundle(registry["policies"][0], bundle)


def test_source_declarations_pin_new_action_and_implementation():
    entry = (BASE / "tools/owner_objective_maintenance_anchor.py").read_bytes()
    actions, files = anchor_source_declarations(entry, ANCHOR_FILES)
    pair = (domain.ACTION, domain.SCHEMA)
    assert pair in {(x["action_id"], x["scope_schema_id"]) for x in actions}
    assert domain.IMPLEMENTATION in files
    assert domain.PRIMITIVE in files
    assert len(files) <= 64
    assert len(actions) <= 12


def test_reviewed_plan_binds_the_entire_bundle_to_unchangeable_scope():
    reg, bundle = fixture()
    row = reg["policies"][0]
    cfg = json.dumps({"policy_digest": "d" * 64}).encode()
    plan = domain.RootJsonPolicyPlan(
        source_sha="a"*40, reviewed_sha="b"*40, rollback_sha="c"*40,
        registry=row, bundle=bundle, owner_policy=b'{"owner":true}',
        native_config=cfg, observed={"services": {"jason-runtime": {"healthy": True}}})
    profile = domain.profile(plan)
    assert profile.steps[0]["arguments"]["scope_sha256"] == plan.digest
    assert profile.steps[0]["arguments"]["selection_policy_sha256"] == sha256(
        json.dumps(bundle, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    bad = json.loads(json.dumps(bundle))
    bad["enabled_b64"] = encoded(b'{"enabled":false}')
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_MANIFEST"):
        domain.RootJsonPolicyPlan(
            source_sha="a"*40, reviewed_sha="b"*40, rollback_sha="c"*40,
            registry=row, bundle=bad, owner_policy=b'{"owner":true}',
            native_config=cfg, observed={}).scope()


def test_interrupted_enabled_file_restores_disabled_without_second_restart(monkeypatch):
    """Retained original claim may recover, but cannot spend a second restart."""
    reg, bundle = fixture()
    r = reg["policies"][0]
    plan = domain.RootJsonPolicyPlan(
        "a"*40, "b"*40, "c"*40, r, bundle, b'{"owner":true}',
        b'{"policy_digest":"test"}', {"services": {"jason-runtime": {"healthy": True}}})
    review = plan.review()
    claim = {"claim_id": "f"*64}
    state = {"file": review.enabled, "writes": [], "receipts": []}

    class Host:
        _held = True
        _own_reference = claim
        def _admission(self, plan, *, execution):
            assert execution is True
        def _path(self, plan, which):
            return Path("/mock/ledger/" + which + ".json")
        def _services(self, registration):
            return plan.observed["services"]
        def _effective(self, plan, name):
            return sha256(state["file"]).hexdigest()
        def _receipt(self, plan, typ, claim_id, payload):
            state["receipts"].append((typ, claim_id, payload))
        def _restart(self, *args):
            raise AssertionError("REPLAYED_RESTART")

    def read(path, *_args, **_kwargs):
        assert str(path).endswith("intent.json")
        return json.dumps({"status": "intent",
            "original_signed_claim": claim,
            "native_scope_sha256": plan.digest}).encode()

    def replace(path, *, before, after, maximum):
        assert state["file"] == before
        state["writes"].append((before, after))
        state["file"] = after

    monkeypatch.setattr(domain.install, "read", read)
    monkeypatch.setattr(domain.os.path, "lexists", lambda path: False)
    monkeypatch.setattr(domain.root_json, "_verified_existing",
                        lambda *args, **kwargs: state["file"])
    monkeypatch.setattr(domain.root_json, "_atomic_root_file", replace)

    outcome = domain._recover_policy(plan, Host(), claim)
    assert outcome == "disabled_rollback_verified"
    assert state["file"] == review.disabled
    assert state["writes"] == [(review.enabled, review.disabled)]
    assert len(state["receipts"]) == 1
    assert state["receipts"][0][2]["status"] == "disabled_rollback_verified"


def test_interrupted_unknown_file_fails_without_replacement(monkeypatch):
    reg, bundle = fixture()
    plan = domain.RootJsonPolicyPlan(
        "a"*40, "b"*40, "c"*40, reg["policies"][0], bundle,
        b'{"owner":true}', b'{"policy_digest":"test"}',
        {"services": {"jason-runtime": {"healthy": True}}})
    claim = {"claim_id": "e"*64}

    class Host:
        _held = True
        _own_reference = claim
        def _admission(self, plan, *, execution):
            assert execution
        def _path(self, plan, which):
            return Path("/mock/ledger/" + which + ".json")

    def read(*args, **kwargs):
        return json.dumps({"status": "intent",
                           "original_signed_claim": claim,
                           "native_scope_sha256": plan.digest}).encode()

    monkeypatch.setattr(domain.install, "read", read)
    monkeypatch.setattr(domain.os.path, "lexists", lambda path: False)
    monkeypatch.setattr(domain.root_json, "_verified_existing",
                        lambda *args, **kwargs: b"alien foreign file")
    with pytest.raises(PermissionError, match="UNSAFE_INTERRUPTED_POLICY"):
        domain._recover_policy(plan, Host(), claim)


def test_worker_requires_independently_admitted_exact_production_v2(monkeypatch):
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    from tools.scoped_backport_release import digest
    pair = worker.ROOT_JSON_PUBLICATION
    scope = dict(action=pair[0], scope_schema_id=pair[1],
                 selection_policy_sha256="e" * 64, source_sha="a"*40,
                 reviewed_sha="b"*40, rollback_sha="c"*40)
    args = dict(component_id="coordinated-release",
                candidate_sha="a"*40, rollback_sha="c"*40,
                scope_sha256=digest(scope), manifest_sha256=digest(scope),
                action_id=pair[0], scope_schema_id=pair[1],
                selection_policy_sha256=scope["selection_policy_sha256"])
    profile = ReviewedNativeProfile(
        "coordinated-release", "d"*64, "Exact synthetic policy review",
        "One approved internal notification workflow", "No provider writes",
        (dict(capability_name="release.production.native.promote",
              capability_version="2.0.0", arguments=args),),
        maximum_lifetime_seconds=900)
    offer = dict(scope=scope, profile=profile.material(),
                 profile_sha256=profile.sha256)
    expected = dict(action_id=pair[0], scope_schema_id=pair[1],
                    capability_name="release.production.native.promote",
                    capability_version="2.0.0")
    calls = []
    def anchor_call(operation, *args):
        calls.append((operation, args))
        return expected
    monkeypatch.setattr(worker, "anchor_call", anchor_call)
    cfg = dict(production_release_contract_version="2.0.0",
               policy_digest="d"*64)
    action = worker.TicketCoreProductionObjective(offer, cfg)
    assert action.profile.sha256 == profile.sha256
    assert calls == [("production-admission", pair)]
    with pytest.raises(PermissionError, match="OBJECTIVE_EXACT_PRODUCTION_V2_OFFER"):
        worker.TicketCoreProductionObjective(offer,
            dict(cfg, production_release_contract_version="1.0.0"))
    assert calls == [("production-admission", pair)]
    changed = json.loads(json.dumps(offer))
    changed["scope"]["selection_policy_sha256"] = "f" * 64
    with pytest.raises(PermissionError):
        worker.TicketCoreProductionObjective(changed, cfg)
