"""One fixed Root action, signed intent, provider-readback and exact rollback."""
from copy import deepcopy

import pytest

from tools import owner_objective_sharepoint_release as root
from tools import sharepoint_install_package as package
from tools.tests.test_sharepoint_install_package import baseline, container


def scope():
    return package.native_release_review_scope(
        source_sha="c" * 40, baseline=baseline(),
        runtime_before=container(), grafana_before=container(),
        root_policy_before={
            "schema_version": "1.0",
            "allowed_running_containers": ["prior"],
            "allowed_system_units": ["prior.timer"],
        },
        candidate_runtime_image="sha256:" + "d" * 64,
        candidate_sidecar_image="sha256:" + "e" * 64,
    )


REFERENCE = {
    "approval_id": "planapproval-" + "a" * 32,
    "plan_fingerprint": "b" * 64,
    "step_index": 0,
    "claim_id": "c" * 64,
    "owner_evidence_sha256": "d" * 64,
}


class PrivateRootPort:
    """Exact fixed-native port fixture; not a production command executor."""
    def __init__(self, signed_scope, reference):
        self.plan = root.intent_material(signed_scope, reference)
        self.scope = signed_scope
        self.reference = reference
        self.admitted = True
        self.states = {s: "original" for s in root.STEPS}
        self.events = []
        self.intent = None
        self.fail_step = None
        self.fail_after_effect = False
        self.foreign_step = None

    def original_intent(self):
        return self.intent

    def independently_admitted_action(self, action, schema):
        return self.admitted and (action, schema) == (root.ACTION, root.SCHEMA)

    def signed_original_owner_claim(self, reference):
        return reference == self.reference

    def exact_root_scope_current(self, scope):
        return scope == self.scope

    def private_before_images_sealed(self, scope):
        return scope == self.scope

    def source_ci_and_images_verified(self, scope):
        return scope == self.scope

    def protected_services_quiescent(self):
        return True

    def retain_immutable_intent(self, value):
        assert self.intent is None
        self.intent = deepcopy(value)
        self.events.append("intent")

    def original_intent(self):
        return deepcopy(self.intent)

    def check_original_root_generation(self):
        self.events.append("root_generation")

    def current_step_is_original(self, step):
        return self.states[step] == "original"

    def apply_exact(self, step, scope):
        assert self.intent == self.plan
        assert scope == self.scope
        self.events.append("apply:" + step)
        if step == self.fail_step and not self.fail_after_effect:
            raise RuntimeError("failed before effect")
        self.states[step] = "installed"
        if step == self.fail_step and self.fail_after_effect:
            raise RuntimeError("lost response after effect")

    def inspect_exact(self, step):
        return "foreign" if step == self.foreign_step else self.states[step]

    def undo_exact(self, step, scope):
        assert scope == self.scope
        self.events.append("undo:" + step)
        self.states[step] = "original"

    def record_forward_exact(self, step, digest):
        assert len(digest) == 64
        self.events.append("forward:" + step)

    def record_rollback_exact(self, step, digest):
        assert len(digest) == 64
        self.events.append("reverse:" + step)

    def verify_preserved_shared_state(self, categories):
        assert categories == root.PRESERVE_ON_ROLLBACK
        self.events.append("shared_preserved")

    def verify_protected_peers_and_drift(self):
        self.events.append("peers_healthy")


def test_native_root_action_exact_scope_does_not_claim_approval():
    sample = scope()
    assert root.validate_scope(sample) == sample
    assert root.intent_material(sample, REFERENCE)["steps"] == list(root.STEPS)
    assert root.intent_material(sample, REFERENCE)[
        "shared_state_restore_forbidden"] == sorted(root.PRESERVE_ON_ROLLBACK)
    assert sample["native_release_admitted"] is False
    assert sample["production_ready"] is False
    assert sample["provider_financial_writes"] is False
    bad = deepcopy(sample)
    bad["exact_site_url"] = "https://other.sharepoint.com"
    with pytest.raises(PermissionError):
        root.validate_scope(bad)


def test_exact_signed_native_transaction_and_audited_readback():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    result = root.transact_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_native_release_verified"
    assert all(state == "installed" for state in port.states.values())
    assert port.events[0] == "intent"
    assert port.events.index("intent") < port.events.index("apply:root_policy")
    assert port.events.count("peers_healthy") == 1


@pytest.mark.parametrize("index", range(len(root.STEPS)))
@pytest.mark.parametrize("after", (True, False))
def test_native_failure_rolls_back_exact_completed_prefix(index, after):
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.fail_step = root.STEPS[index]
    port.fail_after_effect = after
    with pytest.raises(RuntimeError):
        root.transact_exact(sample, REFERENCE, io=port)
    assert all(state == "original" for state in port.states.values())
    undone = [x.removeprefix("undo:") for x in port.events if x.startswith("undo:")]
    length = index + (1 if after else 0)
    assert undone == list(reversed(root.STEPS[:length]))
    assert "shared_preserved" in port.events
    assert "peers_healthy" in port.events


def test_unadmitted_action_and_invalid_original_claim_never_create_intent():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.admitted = False
    with pytest.raises(PermissionError, match="EXACT_SIGNED_ROOT_PRECONDITION"):
        root.transact_exact(sample, REFERENCE, io=port)
    assert port.events == []
    port.admitted = True
    bad = dict(REFERENCE, claim_id="f" * 64)
    with pytest.raises(PermissionError, match="EXACT_SIGNED_ROOT_PRECONDITION"):
        root.transact_exact(sample, bad, io=port)
    assert port.events == []


def test_unknown_host_state_stops_recovery_without_overwriting_foreign():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    port.states["root_policy"] = "installed"
    port.foreign_step = "root_policy"
    with pytest.raises(PermissionError, match="FOREIGN_CHANGE_REQUIRES_ESCALATION"):
        root.rollback_exact(sample, REFERENCE, io=port,
                            completed_steps=("root_policy",))
    assert port.states["root_policy"] == "installed"
    assert not any(e.startswith("undo:") for e in port.events)


def test_recovery_denies_duplicate_nonprefix_and_changed_claim():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for steps in (
        ("runtime_reader",),
        ("root_policy", "root_policy"),
        ("root_policy", "discovery_timer"),
    ):
        with pytest.raises(PermissionError, match="RETAINED_FORWARD_STEPS_CHANGED"):
            root.rollback_exact(sample, REFERENCE, io=port,
                                completed_steps=steps)
    wrong = dict(REFERENCE, plan_fingerprint="f" * 64)
    with pytest.raises(PermissionError, match="ORIGINAL_SIGNED_INTENT_CHANGED"):
        root.rollback_exact(sample, wrong, io=port,
                            completed_steps=tuple())


def test_existing_root_without_signed_generation_denies_registration():
    sample = scope()
    with pytest.raises(PermissionError):
        root.admission({"files_sha256": {}})
    port = PrivateRootPort(sample, REFERENCE)
    with pytest.raises(PermissionError):
        root.signed_reference({"approval_id": "yes"})


def test_existing_signed_teams_profile_is_one_exact_native_step():
    reviewed = scope()
    plan = root.SignedSharePointPlan(
        source_sha=reviewed["source_sha"],
        reviewed_sha=reviewed["source_sha"],
        rollback_sha=reviewed["rollback_sha"],
        owner_policy=b'{"owner":"review-fixture"}',
        native_config=(
            '{"production_release_contract_version":"2.0.0",'
            '"operations":["coordinated-release"],'
            '"policy_digest":"' + "d" * 64 + '"}'
        ).encode(),
        reviewed_scope=reviewed,
    )
    signed = root.profile(plan)
    args = signed.expected_steps()[0]["arguments"]
    assert signed.component_id == "coordinated-release"
    assert signed.maximum_lifetime_seconds == 900
    assert len(signed.steps) == 1
    assert args["candidate_sha"] == reviewed["source_sha"]
    assert args["rollback_sha"] == reviewed["rollback_sha"]
    assert args["scope_sha256"] == plan.digest
    assert args["manifest_sha256"] == plan.digest
    assert (args["action_id"], args["scope_schema_id"]) == (
        root.ACTION, root.SCHEMA)
    assert root.SignedSharePointDecision._contract == root.CONTRACT
    assert plan.scope()["standing_root_authority"] is False
    bad = root.SignedSharePointPlan(
        source_sha="f" * 40, reviewed_sha=plan.reviewed_sha,
        rollback_sha=plan.rollback_sha, owner_policy=plan.owner_policy,
        native_config=plan.native_config, reviewed_scope=plan.reviewed_scope)
    with pytest.raises(PermissionError, match="EXACT_REVIEWED_SOURCE"):
        root.profile(bad)


@pytest.mark.parametrize("completed", range(len(root.STEPS) + 1))
def test_lost_original_teams_outcome_recovery_never_replays_applies(completed):
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for step in root.STEPS[:completed]:
        port.states[step] = "installed"
    port.final_acceptance_valid = lambda scope, reference: False
    result = root.recover_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_exact_rollback_verified"
    assert all(x == "original" for x in port.states.values())
    assert not any(e.startswith("apply:") for e in port.events)


def test_full_source_pinned_acceptance_recovery_only_completes_after_live_proof():
    sample = scope()
    port = PrivateRootPort(sample, REFERENCE)
    port.intent = root.intent_material(sample, REFERENCE)
    for step in root.STEPS:
        port.states[step] = "installed"
    port.final_acceptance_valid = lambda scope, reference: (
        scope == sample and reference == REFERENCE)
    result = root.recover_exact(sample, REFERENCE, io=port)
    assert result["status"] == "sharepoint_native_release_verified"
    assert result["recovered_from_original_intent"] is True
    assert not any(x.startswith("apply:") or x.startswith("undo:")
                   for x in port.events)


def test_recovery_denies_foreign_or_nonprefix_without_mutation():
    sample = scope()
    for state in ("foreign", "installed"):
        port = PrivateRootPort(sample, REFERENCE)
        port.intent = root.intent_material(sample, REFERENCE)
        port.states[root.STEPS[-1]] = state
        with pytest.raises(PermissionError):
            root.recover_exact(sample, REFERENCE, io=port)
        assert not any(x.startswith("apply:") or x.startswith("undo:")
                       for x in port.events)


def test_root_admission_has_no_eligible_card_without_fixed_native_host(monkeypatch):
    # This is deliberately a source-only/root-ineligible generation until
    # separately signed native host effects are independently reviewed.
    from tools import owner_objective_maintenance_anchor as anchor
    from types import SimpleNamespace
    monkeypatch.setattr(anchor, "verify_anchor",
                        lambda: ({"files_sha256": {root.IMPLEMENTATION: "a" * 64}}, None))
    monkeypatch.setattr(root, "admission", lambda pins: {
        "action_id": root.ACTION,
        "scope_schema_id": root.SCHEMA,
    })
    monkeypatch.setattr(anchor, "verify_review_source", lambda *a: None)
    with pytest.raises(PermissionError, match="EXACT_HOST_EFFECT_ADMISSION_REQUIRED"):
        root.review_activation("c" * 40, "c" * 40, "a" * 40)
    assert root.exact_before_scope({
        "action": root.ACTION, "scope_schema_id": root.SCHEMA}) is False
    with pytest.raises(PermissionError, match="EXACT_HOST_EFFECT_ADMISSION_REQUIRED"):
        root.dispatch_activation_handoff(
            {"files_sha256": {root.IMPLEMENTATION: "a" * 64}},
            {"scope_sha256": "d" * 64, "reference": REFERENCE},
        )
