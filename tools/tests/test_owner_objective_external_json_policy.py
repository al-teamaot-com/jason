"""Exact signed external publication and recovery using private state only."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_pmv4_teams_objective_admission import case, NOW
from test_owner_objective_authority_enrollment import plan_args as authority_args
from test_owner_objective_json_policy import selection_fixture, inactive_readback
from tools import owner_objective_external_json_policy as e
from tools import owner_objective_json_policy as j
from tools import owner_objective_current_install_plan as p
from tools import owner_objective_maintenance_anchor as anchor
from tools import owner_objective_anchor_successor as successor
from tools.pmv4_teams_objective_store import RootObjectiveStore
from jason_runtime.json_registered_ticket_worker import default_registered_ticket_bindings

EMPTY = dict(schema_version="1.0", organization_id="aot", entries=[])


def journal_before():
    from test_owner_objective_journal_admission import before_material
    return before_material()


def plan_args():
    previous = authority_args()
    cfg = json.loads(previous["observed"][p.CONFIG])
    cfg["production_release_contract_version"] = "2.0.0"
    policy, versions = selection_fixture()
    validation = dict(selection_before=j.selection_validation(EMPTY, []),
        selection_after=j.selection_validation(policy, versions), authority_bindings=[],
        claim_guard={"99": dict(client_id=10, pending=False, split=False, evidence_sha256="d"*64)},
        registered_bindings=[dict(playbook_id=b.playbook_id, read_capabilities=sorted(b.read_capabilities),
            action_capabilities=sorted(b.action_capabilities)) for b in default_registered_ticket_bindings()],
        delegated_playbook_ids=["jason_activity_log", "vulscan_multi_device_split"])
    validation["registered_bindings"].sort(key=lambda row: row["playbook_id"])
    health = inactive_readback(EMPTY, cfg["policy_digest"])
    health.update(registry_path=str(e.REGISTRY), promotion_db=str(e.ticket.PROMOTION_DB))
    consumers = {name: dict(container_id=str(i+1)*64, image_id="sha256:"+str(i+1)*64,
        config_sha256="f"*64, revision_sha="1"*40) for i, name in enumerate(e.CONSUMERS)}
    child = dict(status="ready", hosting="external", worker_enabled=True, source_revision="1"*40,
        work_db=str(e.ticket.WORK_DB), promotion_db=str(e.ticket.PROMOTION_DB), registry_path=str(e.REGISTRY),
        effective_selection_path=str(e.POLICY), required_selection_path=str(e.POLICY),
        selection_status="ready", selection_bindings_sha256=validation["selection_before"]["bindings_sha256"],
        selection_count=0, binding_catalogue=validation["registered_bindings"],
        delegated_playbook_ids=validation["delegated_playbook_ids"], ticket_holds=[],
        held_ticket_count=0, ticket_holds_sha256=e._hash([]), process=dict(pid=11, start_ticks=123, boot_id="private-boot"))
    evidence = dict(consumers=consumers,
        consumer_processes={name: dict(pid=200+i, started_at=NOW.isoformat()) for i, name in enumerate(e.CONSUMERS)},
        canonical_files={path: dict(device=2, inode=100+i, uid=1000, gid=1000) for i, path in enumerate(
            (str(e.REGISTRY), str(e.ticket.WORK_DB), str(e.ticket.PROMOTION_DB)))},
        protected_peers={name: dict(container_id=str(i+4)*64, image_id="sha256:"+str(i+4)*64,
            config_sha256="e"*64, running=name != "jason-pmv4-shadow-gateway") for i, name in enumerate(e.PEERS)},
        freeze_sha256="f"*64, journal_admission=journal_before(), validation=validation,
        baseline_health={name: deepcopy(health) for name in e.CONSUMERS[:2]},
        baseline_worker=dict(child_readback=child, exclusive_owner=dict(
            container_id=consumers[e.ticket.CONTAINER]["container_id"], lock_inode=501, lock_owner_pid=1001)),
        owner_lock_inode=501)
    return dict(source_sha="1"*40, reviewed_sha="2"*40, rollback_sha=cfg["source_sha"],
        owner_policy=previous["owner_policy"], native_config=p.canonical(cfg),
        before=p.canonical(EMPTY), selection_policy=policy, evidence=evidence)


def pins():
    actions, files = successor.source_declarations(Path(anchor.__file__).read_bytes())
    return dict(schema_version="3.0", source_sha="d"*40, generation_id="bootstrap",
        bootstrap_sha256="c"*64, files_sha256={name: "e"*64 for name in files}, admitted_actions=list(actions))


def make_signed(case, tmp_path, *, args=None):
    plan = e.build_plan(**(plan_args() if args is None else args))
    profile = e.profile(plan)
    original, envelope, sign, verifier = case
    material = deepcopy(original["material"])
    material["requests"] = [{**material["requests"][0], **profile.expected_steps()[0], "principal_id": p.SERVICE}]
    material["scope"].update(policy_digest=profile.policy_digest, allowed_capabilities=[e.CONTRACT[0]],
                             expires_at=(NOW+timedelta(minutes=10)).isoformat())
    ports = {**verifier.ports, "policy_digest": profile.policy_digest,
             "allowed_components": frozenset({e.COMPONENT}), "registered_profiles": (profile,)}
    registry = {key: ports[key] for key in ("policy_digest", "allowed_components", "registered_profiles")}
    root = tmp_path/"root"
    root.mkdir(mode=0o700)
    store = RootObjectiveStore(root=root, production=False)
    aid = original["approval_id"]
    store.retain_reviewed_offer(scope=plan.scope(), profile=profile, at=NOW-timedelta(seconds=20))
    staged = store.stage(approval_id=aid, material=material, at=NOW-timedelta(seconds=10),
        allowed_requesters=frozenset({p.SERVICE}), native_preflight=lambda _: True, **registry)
    store.record_delivery(approval_id=aid, provider_message_id=original["provider_message_id"], **registry)
    envelope["interaction"]["selections"]["card_challenge"] = staged["card_instance_challenge"]
    sign()
    store.claim(approval_id=aid, step_index=0, signed_envelope=envelope, at=NOW,
                verify_ports=ports, native_preflight=lambda *args: True)
    clock = [NOW]
    decision = e.SignedExternalJsonSelectionDecision(store=store, approval_id=aid,
        signed_envelope=envelope, verify_ports=ports, clock=lambda: clock[0])
    return plan, decision, clock, ports


@pytest.fixture
def signed(case, tmp_path):
    return make_signed(case, tmp_path)


class PrivateHost:
    """Private OS ports; the real signed Root decision and transaction are unchanged."""
    def __init__(self, root, plan):
        self.root, self.plan = root, plan
        root.mkdir(exist_ok=True)
        self.policy = root/"policy.json"
        if not self.policy.exists():
            self.policy.write_bytes(plan.before)
        self.events = []
        self.paused = False
        self.armed = False
        self.restarted = False
        self.locked = False
        self.decision = None
        self.bad_readback = False
        self.before_changed = False
        self.pending = False

    def boundary_pins(self, **kwargs):
        return pins()

    @contextmanager
    def lock(self):
        assert not self.locked
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def _path(self, plan, suffix):
        return self.root / (plan.digest + "." + suffix + ".json")

    def inspect(self, policy):
        assert policy == json.loads(self.plan.after) and self.policy.read_bytes() == self.plan.before
        return self.plan

    def inspect_for_teams(self, plan, reference):
        assert self.policy.read_bytes() == plan.before
        if self.before_changed:
            raise PermissionError("current scope changed")
        return plan

    def bind_original(self, decision, reference):
        self.decision, self.reference = decision, reference

    def guard(self):
        assert self.locked
        assert self.decision.retained(self.plan) == (self.reference, None)

    def retain_intent(self, row):
        self.guard()
        self._path(self.plan, "intent").write_bytes(p.canonical(row))
        self.events.append("intent")

    def arm_and_drain(self, plan, reference, *, forward=False):
        self.guard()
        self.events.append("arm-and-drain")
        self.armed = True
        if self.pending:
            raise PermissionError("original provider outcome unresolved")

    def revalidate_quiescent(self, plan, reference):
        self.guard()
        assert self.armed
        self.events.append("local-fence-and-current-claims")

    def pause_consumers(self, plan, reference, *, forward=False):
        self.guard()
        assert self.armed
        self.events.append("stop-same-three")
        self.paused = True

    def apply_policy(self, plan, reference):
        self.guard()
        assert self.armed and self.paused and self.policy.read_bytes() == plan.before
        self.policy.write_bytes(plan.after)
        self.events.append("publish")

    def restore_policy(self, plan, reference):
        self.guard()
        assert self.armed and self.paused
        assert self.policy.read_bytes() in (plan.before, plan.after)
        self.policy.write_bytes(plan.before)
        self.events.append("restore-policy")

    def retain_applied(self, plan, reference):
        self.guard()
        (self.root/"applied").write_text(plan.digest)

    def applied_retained(self, plan, reference):
        return (self.root/"applied").exists()

    def resume_consumers(self, plan, reference, *, forward=False):
        self.guard()
        assert self.armed
        self.paused, self.restarted = False, True
        self.events.append("start-same-three")

    def restore_admission(self, plan, reference, *, forward=False):
        self.guard()
        self.armed = False
        self.events.append("restore-admission")

    def verify_loaded(self, plan, reference, *, after):
        self.guard()
        if not self.restarted or self.paused or self.armed:
            raise PermissionError("actual consumer has not restarted and resumed")
        if after and self.bad_readback:
            raise PermissionError("actual child has not consumed selection")
        semantic = plan.evidence["validation"]["selection_after" if after else "selection_before"]
        health = deepcopy(plan.evidence["baseline_health"])
        for row in health.values():
            row["selection_bindings_sha256"] = semantic["bindings_sha256"]
        worker = deepcopy(plan.evidence["baseline_worker"])
        child = worker["child_readback"]
        holds = sorted([int(k), v] for k, v in semantic["ticket_holds"].items())
        child.update(selection_bindings_sha256=semantic["bindings_sha256"], selection_count=len(semantic["bindings"]),
            ticket_holds=holds, held_ticket_count=len(holds), ticket_holds_sha256=e._hash(holds),
            process=dict(child["process"], start_ticks=child["process"]["start_ticks"]+10))
        self.events.append("verify-after" if after else "verify-before")
        return e.verify_readbacks(plan, health, worker, after=after)

    def verify_restored(self, plan, reference):
        return self.verify_loaded(plan, reference, after=False)

    def record_result(self, plan, reference, status, proof):
        self.guard()
        self._path(plan, "result").write_bytes(p.canonical(dict(status=status, scope_sha256=plan.digest,
                                                              teams_claim=reference, readback=proof)))

    def terminal_result(self, plan, reference):
        path = self._path(plan, "result")
        if not path.exists():
            return None
        value = json.loads(path.read_bytes())
        assert value["scope_sha256"] == plan.digest and value["teams_claim"] == reference
        e.verify_readbacks(plan, value["readback"]["health"], value["readback"]["worker"], after=value["status"] == e.RESULT)
        return value["status"]

    def native_readback(self, plan, reference):
        assert self.terminal_result(plan, reference) == e.RESULT
        return e.a.native_receipt(plan, reference)


def test_scope_discloses_exact_tickets_versions_context_and_three_consumer_barrier():
    plan = e.build_plan(**plan_args())
    scope, profile = plan.scope(), e.profile(plan)
    assert scope["selection_policy_sha256"] == sha256(plan.after).hexdigest()
    assert scope["selection_before_sha256"] == sha256(plan.before).hexdigest()
    assert scope["same_container_reload"] == list(e.CONSUMERS)
    assert scope["changes_authority"] is scope["changes_images"] is scope["operational_acceptance"] is False
    assert scope["journal_admission"]["kind"] == "temporary-global-governed-admission-pause"
    for text in ("client=10", "target=99", plan.evidence["validation"]["selection_after"]["bindings"][0]["fingerprint"],
                 "legacy_ticket_hold", "creator_resource_id", "service.ticket.search"):
        assert text in profile.impact
    e.admission(pins())


def test_original_real_signed_claim_publishes_once_and_closes_from_loaded_receipt(signed, tmp_path):
    plan, decision, clock, _ = signed
    host = PrivateHost(tmp_path/"host", plan)
    result = e.transact(plan, host=host, decision=decision)
    assert result["status"] == "verified"
    assert host.events.count("publish") == 1
    assert host.policy.read_bytes() == plan.after and not host.armed
    assert host.events.index("local-fence-and-current-claims") < host.events.index("stop-same-three")
    assert host.events.index("restore-admission") < host.events.index("verify-after")
    clock[0] += timedelta(days=1)
    previous = list(host.events)
    assert e.recover(json.loads(host._path(plan, "intent").read_bytes()), host=host, decision=decision) == result
    assert host.events == previous


def test_failed_actual_consumption_rearms_before_rollback_and_retains_exact_disabled_before(signed, tmp_path):
    plan, decision, _, _ = signed
    host = PrivateHost(tmp_path/"host", plan)
    host.bad_readback = True
    with pytest.raises(PermissionError, match="actual child"):
        e.transact(plan, host=host, decision=decision)
    assert host.policy.read_bytes() == plan.before
    assert host.events.count("publish") == 1 and host.events.count("arm-and-drain") == 2
    rollback_start = host.events.index("restore-admission") + 1
    assert host.events[rollback_start:rollback_start+3] == ["arm-and-drain", "stop-same-three", "restore-policy"]
    assert host.terminal_result(plan, decision.retained(plan)[0]) == e.ROLLED_BACK


@pytest.mark.parametrize("phase", ["intent", "drained", "stopped", "published", "applied", "resumed", "verified"])
def test_cold_recovery_of_each_interrupted_phase_never_republishes(signed, tmp_path, phase):
    plan, decision, clock, _ = signed
    host = PrivateHost(tmp_path/"host", plan)
    with host.lock():
        ref = decision.authorize(plan, boundary_pins=host.boundary_pins(),
            native_preflight=lambda value: host.inspect_for_teams(plan, value) == plan)
        host.bind_original(decision, ref)
        host.retain_intent(e.retained_intent(plan, ref))
        if phase != "intent":
            host.arm_and_drain(plan, ref)
        if phase not in ("intent", "drained"):
            host.pause_consumers(plan, ref)
        if phase not in ("intent", "drained", "stopped"):
            host.apply_policy(plan, ref)
        if phase in ("applied", "resumed", "verified"):
            host.retain_applied(plan, ref)
        if phase in ("resumed", "verified"):
            host.resume_consumers(plan, ref)
            host.restore_admission(plan, ref)
        if phase == "verified":
            proof = host.verify_loaded(plan, ref, after=True)
            host.record_result(plan, ref, e.RESULT, proof)
    original_publishes = host.events.count("publish")
    clock[0] += timedelta(days=1)
    result = e.recover(json.loads(host._path(plan, "intent").read_bytes()), host=host, decision=decision)
    assert host.events.count("publish") == original_publishes
    assert result["status"] in ("verified", e.ROLLED_BACK)
    assert host.policy.read_bytes() == (plan.after if result["status"] == "verified" else plan.before)


@pytest.mark.parametrize("damage", ["policy", "claim", "digest"])
def test_retained_original_policy_and_claim_tampering_cannot_recover(signed, tmp_path, damage):
    plan, decision, _, _ = signed
    ref, _ = decision.retained(plan)
    row = e.retained_intent(plan, ref)
    if damage == "policy":
        row["scope"]["selection_policy"]["entries"][0]["target_id"] = "100"
    elif damage == "claim":
        row["teams_claim"]["claim_id"] = "0"*64
    else:
        row["scope_sha256"] = "0"*64
    host = PrivateHost(tmp_path/"host", plan)
    with pytest.raises((PermissionError, AssertionError)):
        e.recover(row, host=host, decision=decision)
    assert host.events == [] and host.policy.read_bytes() == plan.before


@pytest.mark.parametrize("damage", ["registry", "promotion", "missing-core", "old-process", "hold", "catalogue"])
def test_actual_consumer_or_dynamic_hold_proof_cannot_be_substituted(damage):
    plan = e.build_plan(**plan_args())
    health, worker = deepcopy(plan.evidence["baseline_health"]), deepcopy(plan.evidence["baseline_worker"])
    if damage == "registry": health[e.CONSUMERS[0]]["registry_path"] = "/different"
    if damage == "promotion": health[e.CONSUMERS[1]]["promotion_db"] = "/different"
    if damage == "missing-core": worker["exclusive_owner"]["container_id"] = "0"*64
    if damage == "hold": worker["child_readback"]["ticket_holds"] = [[99, 11]]
    if damage == "catalogue": worker["child_readback"]["binding_catalogue"] = []
    with pytest.raises(PermissionError):
        e.verify_readbacks(plan, health, worker, after=False, fresh=damage == "old-process")


def test_oversized_owner_transition_is_denied_without_truncating_context():
    args = plan_args()
    policy, records = ordinary_policy("vulscan_multi_device_split")
    policy["entries"].append(dict(deepcopy(policy["entries"][0]), target_id="8871"))
    args["selection_policy"] = policy
    args["evidence"]["validation"].update(selection_after=j.selection_validation(policy, records),
        claim_guard={str(target): dict(client_id=1158, pending=False, split=False, evidence_sha256="d"*64)
                     for target in (8870, 8871)})
    plan = e.build_plan(**args)
    with pytest.raises(PermissionError, match="OWNER_REVIEW_TOO_LARGE"):
        e.profile(plan)


def test_actual_handoff_dispatcher_uses_original_queue_offer_and_consumed_claim(signed, tmp_path, monkeypatch):
    from datetime import datetime
    plan, decision, _, ports = signed
    ledger = tmp_path/"private-ledger"
    ledger.mkdir()
    handoff = tmp_path/"handoff.json"
    reference, _ = decision.retained(plan)
    body = dict(scope_sha256=plan.digest, reference=reference)
    handoff.write_bytes(p.canonical(body))
    monkeypatch.setattr(p, "LEDGER", ledger)
    monkeypatch.setattr(p, "ANCHOR_HANDOFF", handoff)
    monkeypatch.setattr(anchor, "context", lambda *args: (None, decision.store, None))
    def read_private(path, *args, **kwargs):
        path = Path(path)
        assert path.is_relative_to(tmp_path)
        return path.read_bytes()
    monkeypatch.setattr(e.install, "read", read_private)
    monkeypatch.setattr(e.install, "sync", lambda path: None)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(e, "datetime", Clock)
    hosts = []
    def factory(candidate, reviewed):
        assert (candidate, reviewed) == (plan.source_sha, plan.reviewed_sha)
        host = PrivateHost(ledger, plan)
        hosts.append(host)
        return host
    context = lambda current, boundary: (decision.store, ports)
    result = e.dispatch_publication_handoff(pins(), body, host_factory=factory, context_factory=context)
    assert result["status"] == "verified" and not handoff.exists()
    assert hosts[0].events.count("publish") == 1
    # Lost caller response recreates only the same original retained handoff.
    handoff.write_bytes(p.canonical(body))
    again = e.dispatch_publication_handoff(pins(), body, host_factory=factory, context_factory=context)
    assert again == result and hosts[1].events == [] and not handoff.exists()


NORMAL_TICKET_PATHS = (
    "jason_activity_log", "vulscan_multi_device_split", "gpt_insights_tech_assist",
    "offline_ticket_context_augmentation", "unsupported_triage_human_review",
)


def ordinary_policy(playbook_id):
    """Actual immutable candidate, normal selector and complete read scope; private IDs."""
    from autonomous_remediation.playbook_document import validate_playbook_document
    from jason_runtime import json_activity_worker as activity, json_vulscan_worker as split
    from jason_runtime.json_external_selection_validation import ParsedPolicy, _supported
    root = Path(__file__).resolve().parents[2]
    doc = validate_playbook_document(json.loads((root / "docs/playbooks/json/migration/candidates" /
                                               (playbook_id + ".v1.json")).read_bytes()))
    bindings = {binding.playbook_id: binding for binding in default_registered_ticket_bindings()}
    if playbook_id in bindings:
        reads, writes = bindings[playbook_id].read_capabilities, bindings[playbook_id].action_capabilities
    else:
        writes = activity.WRITES if playbook_id == "jason_activity_log" else split.WRITES
        reads = frozenset(doc.capabilities) - writes
    assert set(doc.capabilities) == set(reads) | set(writes)
    context = dict(target_type="ticket", legacy_ticket_hold="true")
    if playbook_id in ("jason_activity_log", "gpt_insights_tech_assist", "offline_ticket_context_augmentation"):
        context["creator_resource_id"] = "29687282"
    if playbook_id == "jason_activity_log":
        context["max_actions"] = "8"
    if playbook_id == "vulscan_multi_device_split":
        context.update(source_ticket_number="T20261129.0001",
            site_uids='["00000000-0000-4000-8000-000000000001"]',
            source_queue_ids="[29682438,29683300]", allowed_assignees="[null,29683312]",
            jason_queue_id="29683300", new_status_id="1", in_progress_status_id="2",
            complete_status_id="5", remote_support_billing_id="8", jason_creator_id="29687282")
    row = dict(playbook_id=doc.playbook_id, version=doc.version, fingerprint=doc.fingerprint,
        client_id="1158", target_id="8870", allowed_read_capabilities=sorted(reads),
        enabled=False, selector_context=context)
    policy = dict(EMPTY, entries=[row])
    parsed = ParsedPolicy(p.canonical(policy))
    _supported(parsed)  # Real normal-worker context validation, including the UUID/ID widths.
    records = [dict(playbook_id=doc.playbook_id, version=doc.version, fingerprint=doc.fingerprint,
                    created_by="synthetic-only", created_at=NOW.isoformat())]
    return policy, records


def transition_plan(playbook_id, operation):
    policy, records = ordinary_policy(playbook_id)
    before, after = deepcopy(EMPTY), deepcopy(policy)
    if operation == "remove":
        before, after = deepcopy(policy), deepcopy(EMPTY)
    elif operation in ("enable", "change"):
        before = deepcopy(policy)
        if operation == "enable":
            after["entries"][0]["enabled"] = True
        else:
            context = after["entries"][0]["selector_context"]
            key = "source_ticket_number" if playbook_id == "vulscan_multi_device_split" else "creator_resource_id"
            context[key] = "T20261129.0002" if key == "source_ticket_number" else "29687283"
    args = plan_args()
    args.update(before=p.canonical(before), selection_policy=after)
    proof = args["evidence"]["validation"]
    proof.update(selection_before=j.selection_validation(before, records if before["entries"] else []),
        selection_after=j.selection_validation(after, records if after["entries"] else []),
        claim_guard={"8870": dict(client_id=1158, pending=False, split=False, evidence_sha256="d"*64)})
    if operation == "enable":
        row = after["entries"][0]
        proof["authority_bindings"] = [dict(
            **{key: row[key] for key in ("playbook_id", "version", "client_id", "target_id", "fingerprint")},
            activated_by="synthetic-owner", activated_at=NOW.isoformat(), promotion=dict(
                approval_id="synthetic-finite-promotion", approved_at=NOW.isoformat(),
                expires_at=(NOW+timedelta(minutes=10)).isoformat(), record_sha256="b"*64))]
    for health in args["evidence"]["baseline_health"].values():
        health["selection_bindings_sha256"] = proof["selection_before"]["bindings_sha256"]
    child = args["evidence"]["baseline_worker"]["child_readback"]
    holds = sorted([int(k), v] for k, v in proof["selection_before"]["ticket_holds"].items())
    child.update(selection_bindings_sha256=proof["selection_before"]["bindings_sha256"],
        selection_count=len(before["entries"]), ticket_holds=holds, held_ticket_count=len(holds),
        ticket_holds_sha256=e._hash(holds))
    return e.build_plan(**args)


def assert_complete_review(profile, rows):
    text = profile.impact
    for row in rows:
        assert "playbook="+row["playbook_id"] in text
        assert "client="+row["client_id"] in text and "target="+row["target_id"] in text
        assert row["version"] in text and row["fingerprint"] in text
        for capability in row["allowed_read_capabilities"]:
            assert j.policy_bytes(capability).decode() in text
        for name, value in row["selector_context"].items():
            assert j.policy_bytes(name).decode()+":" in text
            assert j.policy_bytes(value).decode() in text
    assert "version=" in text and "fingerprint=" in text and "enabled=" in text
    assert "reads=" in text and "context=" in text
    assert len(text) <= 800
    assert profile.material()  # The unchanged native/card-facing limits also accept it.


@pytest.mark.parametrize("playbook_id", NORMAL_TICKET_PATHS)
@pytest.mark.parametrize("operation", ["add", "remove", "enable"])
def test_real_single_binding_complete_owner_review_fits_existing_budget(playbook_id, operation):
    plan = transition_plan(playbook_id, operation)
    profile = e.profile(plan)
    rows = [*plan.evidence["validation"]["selection_before"]["bindings"],
            *plan.evidence["validation"]["selection_after"]["bindings"]]
    assert_complete_review(profile, rows)
    verb = {"add": "ADD", "remove": "REMOVE", "enable": "CHANGE"}[operation]
    assert " "+verb+" playbook=" in profile.impact
    if operation == "enable":
        assert "enabled=false -> true" in profile.impact
    else:
        assert "null ->" not in profile.impact and "-> null" not in profile.impact


@pytest.mark.parametrize("playbook_id", NORMAL_TICKET_PATHS[:-1])
def test_complete_owner_context_change_shows_both_values_and_unchanged_scope(playbook_id):
    plan = transition_plan(playbook_id, "change")
    profile = e.profile(plan)
    before = plan.evidence["validation"]["selection_before"]["bindings"][0]
    after = plan.evidence["validation"]["selection_after"]["bindings"][0]
    assert_complete_review(profile, [before, after])
    changed = [key for key in before["selector_context"]
               if before["selector_context"][key] != after["selector_context"][key]]
    assert len(changed) == 1
    key = changed[0]
    expected = j.policy_bytes(before["selector_context"][key]).decode()+" -> "+j.policy_bytes(after["selector_context"][key]).decode()
    assert expected in profile.impact


class ActualRestartHost(e.ExternalJsonSelectionHost):
    """Production restart/retention methods, with only private filesystem/Docker ports."""
    def __init__(self, plan, decision, rows):
        self.plan, self.rows, self.events = plan, rows, []
        self._decision, self._admission, self._held = decision, None, False
        self._own_reference = decision.retained(plan)[0]
        self.fail_next_start = None
        self.clock = NOW

    def boundary_pins(self, **kwargs):
        return pins()

    @contextmanager
    def lock(self):
        assert not self._held
        self._held = True
        try:
            yield
        finally:
            self._held = False
            if self._admission is not None:
                self._admission.close()
                self._admission = None

    def _consumer(self, name):
        assert name in e.CONSUMERS
        return deepcopy(self.rows[name])

    def _freeze(self):
        return self.plan.evidence["freeze_sha256"]

    def _files(self, path):
        assert path == str(e.REGISTRY)
        return deepcopy(self.plan.evidence["canonical_files"])

    def _peers(self):
        return deepcopy(self.plan.evidence["protected_peers"])

    def _docker(self, *args, **kwargs):
        command, identifier = args[0], args[-1]
        names = [name for name, row in self.rows.items() if row["Id"] == identifier]
        assert len(names) == 1 and command in ("stop", "start")
        name = names[0]
        state = self.rows[name]["State"]
        self.events.append((command, name))
        if command == "stop":
            state.update(Running=False, Pid=0)
            return b""
        failure = self.fail_next_start if name == e.ticket.CONTAINER else None
        if name == e.ticket.CONTAINER:
            self.fail_next_start = None
        if failure == "before":
            raise TimeoutError("private start response lost before effect")
        self.clock += timedelta(seconds=10)
        state.update(Running=failure != "dies", Pid=0 if failure == "dies" else 3000+len(self.events),
                     StartedAt=self.clock.isoformat())
        if failure == "after":
            state.update(Running=False, Pid=0)
            raise TimeoutError("private start response lost after child died")
        if failure == "after-running":
            raise TimeoutError("private start response lost with child running")
        return b""


@pytest.fixture
def actual_restart(case, tmp_path, monkeypatch, request):
    from datetime import datetime
    from tools import owner_objective_journal_admission as barrier
    from test_owner_objective_journal_admission import PrivateJournal
    native = PrivateJournal(tmp_path/"private-journal")
    monkeypatch.setattr(barrier, "_JournalHost", lambda: native)
    args = plan_args()
    retired = None
    if getattr(request, "param", False):
        from test_owner_objective_ticket_core_release import private_retired_boundary
        retired = private_retired_boundary(monkeypatch, tmp_path)
        args["evidence"]["release_policy_sha256"] = "d"*64
        args["evidence"].pop("freeze_sha256")
    args["evidence"]["journal_admission"] = barrier.inspect_before()
    rows = {}
    for i, name in enumerate(e.CONSUMERS):
        rows[name] = dict(Id=str(i+1)*64, Image="sha256:"+str(i+1)*64,
            Config=dict(Labels={"com.teamaot.jason.source_revision": "1"*40}), HostConfig={}, Mounts=[],
            State=dict(Running=True, Pid=200+i, StartedAt=(NOW-timedelta(hours=1)).isoformat()))
        args["evidence"]["consumers"][name] = e.ExternalJsonSelectionHost._identity(rows[name])
        args["evidence"]["consumer_processes"][name] = dict(pid=200+i, started_at=rows[name]["State"]["StartedAt"])
    plan, decision, clock, _ = make_signed(case, tmp_path, args=args)
    host = ActualRestartHost(plan, decision, rows)
    ledger = tmp_path/"private-ledger"
    ledger.mkdir()
    monkeypatch.setattr(p, "LEDGER", ledger)
    files = {e.POLICY: tmp_path/"fixed-policy.json", p.CONFIG: tmp_path/"native.json",
             p.OWNER_POLICY: tmp_path/"owner.json"}
    for path, raw in ((e.POLICY, plan.before), (p.CONFIG, plan.native_config), (p.OWNER_POLICY, plan.owner_policy)):
        files[path].write_bytes(raw)
    def target(path):
        result = files.get(Path(path), Path(path))
        assert result.is_relative_to(tmp_path)
        return result
    def read(path, *args, **kwargs):
        return target(path).read_bytes()
    def write(path, before, after, mode):
        actual = target(path)
        assert (actual.read_bytes() if actual.exists() else None) == before
        pending = actual.with_name(actual.name+".pending")
        pending.write_bytes(after)
        pending.chmod(mode)
        pending.replace(actual)
    monkeypatch.setattr(e.install, "read", read)
    monkeypatch.setattr(e.install, "write_root", write)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return host.clock
    monkeypatch.setattr(e, "datetime", Clock)
    original_producers = native.producers
    def producers(before, *, require_running=False):
        result = original_producers(before)
        for name, item in result.items():
            item["running"] = rows[name]["State"]["Running"]
            if require_running and not item["running"]:
                raise PermissionError("private required producer is stopped")
        return result
    native.producers = producers
    def ticket_owner():
        state = rows[e.ticket.CONTAINER]["State"]
        if not state["Running"]:
            raise PermissionError("private stopped child has no exclusive live owner")
        return dict(container_id=rows[e.ticket.CONTAINER]["Id"], lock_owner_pid=state["Pid"],
            container_init_pid=state["Pid"], lock_inode=501, start_ticks=state["Pid"]*100,
            boot_id="fixture-boot", container_started_at=state["StartedAt"])
    native.ticket_owner = ticket_owner
    yield SimpleNamespace(host=host, native=native, plan=plan, decision=decision, clock=clock,
                          reference=host._own_reference, policy=files[e.POLICY], ledger=ledger, retired=retired)
    native.close()


def prepare_actual_pause(c):
    h, plan, ref = c.host, c.plan, c.reference
    h.retain_intent(e.retained_intent(plan, ref))
    h.arm_and_drain(plan, ref)
    h.pause_consumers(plan, ref)
    h.apply_policy(plan, ref)
    return h, plan, ref


@pytest.mark.parametrize("failure", ["dies", "after"])
def test_actual_failed_new_child_can_restore_only_behind_continuous_original_pause(actual_restart, failure):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.fail_next_start = failure
        with pytest.raises((PermissionError, TimeoutError)):
            h.resume_consumers(plan, ref)
        assert not h.rows[e.ticket.CONTAINER]["State"]["Running"]
        assert c.native.load(plan.digest)["phase"] == "fenced"
        # Simulate a cold host instance: only real SQLite/Root-retained records survive.
        h._admission.close()
        h._admission = None
        c.clock[0] += timedelta(days=1)  # Original claim recovery remains signed after expiry.
        h.arm_and_drain(plan, ref)
        h.pause_consumers(plan, ref)
        h.restore_policy(plan, ref)
        h.resume_consumers(plan, ref)
        h.restore_admission(plan, ref)
        assert c.policy.read_bytes() == plan.before
        assert all(row["State"]["Running"] for row in h.rows.values())
        assert c.native.load(plan.digest)["phase"] == "resumed"
        assert len(list(c.ledger.glob(plan.digest+".restart-intent-*.json"))) == 2


def test_actual_lost_start_before_effect_reuses_original_intent_without_ambiguous_receipt(actual_restart):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.fail_next_start = "before"
        with pytest.raises(TimeoutError):
            h.resume_consumers(plan, ref)
        intent = list(c.ledger.glob(plan.digest+".restart-intent-*.json"))
        assert len(intent) == 1
        original = intent[0].read_bytes()
        h.arm_and_drain(plan, ref)
        h.resume_consumers(plan, ref)
        assert intent[0].read_bytes() == original
        assert len(list(c.ledger.glob(plan.digest+".restart-intent-*.json"))) == 1


def test_actual_admission_resume_precludes_stopped_new_child_exemption(actual_restart):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.resume_consumers(plan, ref)
        h.restore_admission(plan, ref)
        h.rows[e.ticket.CONTAINER]["State"].update(Running=False, Pid=0)
        with pytest.raises(PermissionError, match="STOPPED_CHILD_REQUIRES_ORIGINAL_FENCE"):
            h.arm_and_drain(plan, ref)
        assert c.policy.read_bytes() == plan.after
        assert c.native.load(plan.digest)["phase"] == "drained"


@pytest.mark.parametrize("damage", ["claim", "scope", "before-process", "future-start", "observed-process", "policy", "container"])
def test_actual_stopped_restart_cannot_borrow_changed_original_proof(actual_restart, damage):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.fail_next_start = "dies"
        with pytest.raises(PermissionError):
            h.resume_consumers(plan, ref)
        path = next(c.ledger.glob(plan.digest+".restart-intent-*.json"))
        value = json.loads(path.read_bytes())
        if damage == "claim": value["teams_claim"]["claim_id"] = "0"*64
        if damage == "scope": value["scope_sha256"] = "0"*64
        if damage == "before-process": value["before_process"]["container_id"] = "0"*64
        if damage in ("claim", "scope", "before-process"):
            path.chmod(0o600)
            path.write_bytes(p.canonical(value))
            path.chmod(0o400)
        if damage == "future-start":
            h.rows[e.ticket.CONTAINER]["State"]["StartedAt"] = (h.clock+timedelta(minutes=1)).isoformat()
        if damage == "observed-process":
            observed = next(c.ledger.glob(plan.digest+".restart-observed-*.json"))
            row = json.loads(observed.read_bytes())
            row["process"]["started_at"] = (NOW-timedelta(days=1)).isoformat()
            observed.chmod(0o600)
            observed.write_bytes(p.canonical(row))
            observed.chmod(0o400)
        if damage == "policy":
            c.policy.chmod(0o600)
            c.policy.write_bytes(p.canonical(dict(EMPTY, organization_id="foreign")))
            c.policy.chmod(0o444)
        if damage == "container": h.rows[e.ticket.CONTAINER]["Id"] = "0"*64
        before_events = list(h.events)
        with pytest.raises(PermissionError):
            h.arm_and_drain(plan, ref)
        assert h.events == before_events


def test_actual_stopped_original_without_fence_is_never_exempted(actual_restart):
    c = actual_restart
    with c.host.lock():
        c.host.retain_intent(e.retained_intent(c.plan, c.reference))
        c.host.rows[e.ticket.CONTAINER]["State"].update(Running=False, Pid=0)
        with pytest.raises(PermissionError, match="REVIEWED_PRODUCER_BEFORE_CHANGED|STOPPED_CHILD_REQUIRES_ORIGINAL_FENCE"):
            c.host.arm_and_drain(c.plan, c.reference)
        assert c.policy.read_bytes() == c.plan.before and not c.host.events


@pytest.mark.parametrize("stopped", ["jason-pmv4-shadow-gateway", *[name for name in e.PEERS if name != "jason-pmv4-shadow-gateway"]])
def test_actual_peer_observation_preserves_only_intentionally_stopped_shadow(stopped):
    rows = {name: dict(Id=str(i+1)*64, Image="sha256:"+str(i+1)*64,
        Config={}, HostConfig={}, Mounts=[], State=dict(Running=name != stopped))
        for i, name in enumerate(e.PEERS)}
    host = SimpleNamespace(_container=lambda name: deepcopy(rows[name]),
                           _identity=e.ExternalJsonSelectionHost._identity)
    if stopped == "jason-pmv4-shadow-gateway":
        observed = e.ExternalJsonSelectionHost._peers(host)
        assert observed[stopped]["running"] is False
        assert all(value["running"] for name, value in observed.items() if name != stopped)
    else:
        with pytest.raises(PermissionError, match="REQUIRED_PROTECTED_PEER_RUNNING"):
            e.ExternalJsonSelectionHost._peers(host)


def test_actual_result_write_rechecks_original_policy_custody_immediately(actual_restart):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        c.policy.chmod(0o600)
        c.policy.write_bytes(p.canonical(dict(EMPTY, organization_id="foreign")))
        c.policy.chmod(0o444)
        with pytest.raises(PermissionError, match="FOREIGN_POLICY_CHANGE"):
            h.record_result(plan, ref, e.RESULT, {})
        assert not h._path(plan, "result").exists()


@pytest.mark.parametrize("fresh_scan", [True, False])
def test_actual_running_same_cycle_replacement_requires_its_own_new_scan(actual_restart, fresh_scan):
    c = actual_restart
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        original = deepcopy(c.native.load(plan.digest)["history"][-1]["observed"])
        h.fail_next_start = "after-running"
        with pytest.raises(TimeoutError, match="child running"):
            h.resume_consumers(plan, ref)
        assert h.rows[e.ticket.CONTAINER]["State"]["Running"]
        assert not list(c.ledger.glob(plan.digest+".restart-observed-*.json"))
        # Root restart receipt and the consumer response were lost. The exact
        # retained intent may identify the child, but its predecessor's failed
        # scan must not prove the new running child has finished local work.
        h._admission.close()
        h._admission = None
        normal_scan = c.native.ticket_scan
        calls = []
        def scan():
            calls.append(True)
            return normal_scan() if fresh_scan and len(calls) > 1 else deepcopy(original["scan"])
        c.native.ticket_scan = scan
        if fresh_scan:
            h.arm_and_drain(plan, ref)
            current = c.native.load(plan.digest)["history"][-1]["observed"]
            assert current["ticket_owner"]["container_started_at"] == h.rows[e.ticket.CONTAINER]["State"]["StartedAt"]
            assert current["ticket_owner"] != original["ticket_owner"]
            assert current["scan"]["last_started_at"] > current["confirmed_fence_at"]
            assert len(calls) >= 2
        else:
            before_events = list(h.events)
            with pytest.raises(PermissionError, match="LOCAL_PROJECTION_NOT_PROVEN_COMPLETE"):
                h.arm_and_drain(plan, ref)
            assert h.events == before_events and c.policy.read_bytes() == plan.after
            assert c.native.load(plan.digest)["phase"] == "fencing"


@pytest.fixture
def actual_mcp_readiness(actual_restart, monkeypatch):
    """Actual domain and shared health validator; only private transport/OS observations."""
    c = actual_restart
    h, plan = c.host, c.plan
    c.probes, c.failure = [], None
    h.candidate, h.reviewed = plan.source_sha, plan.reviewed_sha
    h.guard = SimpleNamespace(host_mutation_quiescent=lambda: True)
    for name, row in h.rows.items():
        row["Name"] = "/"+name
        if name == "jason-mcp-pilot":
            row["State"].pop("Health", None)
        else:
            row["State"]["Health"] = {"Status": "healthy"}
    monkeypatch.setattr(anchor, "context", lambda *args: (None, c.decision.store, None))
    def source_gate(module, candidate, reviewed):
        assert module is p and (candidate, reviewed) == (plan.source_sha, plan.reviewed_sha)
    monkeypatch.setattr(anchor, "verify_review_source", source_gate)
    def validation(before, after):
        assert (before, after) == (plan.before, plan.after)
        return deepcopy(plan.evidence["validation"])
    h._validation = validation
    def semantic():
        after = c.policy.read_bytes() == plan.after
        return plan.evidence["validation"]["selection_after" if after else "selection_before"], after
    def admin_health(name):
        value = deepcopy(plan.evidence["baseline_health"][name])
        selection, _ = semantic()
        value["selection_bindings_sha256"] = selection["bindings_sha256"]
        if name == "jason-mcp-pilot":
            if c.failure == "policy": value["selection_bindings_sha256"] = "0"*64
            if c.failure == "registry": value["registry_path"] = "/unapproved/registry.sqlite3"
            if c.failure == "promotion": value["promotion_db"] = "/unapproved/promotion.sqlite3"
        return value
    def loaded():
        worker = deepcopy(plan.evidence["baseline_worker"])
        child = worker["child_readback"]
        selection, after = semantic()
        holds = sorted([int(key), value] for key, value in selection["ticket_holds"].items())
        if c.failure == "hold": holds = []
        child.update(selection_bindings_sha256=selection["bindings_sha256"],
            selection_count=len(selection["bindings"]), ticket_holds=holds,
            ticket_holds_sha256=e._hash(holds), held_ticket_count=len(holds))
        if after:
            child["process"]["start_ticks"] += 10
        return child, worker["exclusive_owner"]
    h._loaded = loaded
    docker = h._docker
    def transport(*args, **kwargs):
        if args[0] != "exec":
            return docker(*args, **kwargs)
        if e.a.MCP_HEALTH_PROGRAM in args:
            assert args[:4] == ("exec", "--user", "1000:1000", h.rows["jason-mcp-pilot"]["Id"])
            c.probes.append(("mcp-http", args[3]))
            if c.failure == "http":
                raise OSError("private MCP loopback health endpoint unavailable")
            payload = dict(status="ok", service="jason-mcp", mcp_path="/mcp",
                mode="governed-read-plus-actions", write_tools_enabled=True,
                write_capabilities=["playbook.json.manage"])
            if c.failure == "invalid-http": payload["status"] = "down"
            if c.failure == "process": h.rows["jason-mcp-pilot"]["State"]["Pid"] += 1
            return p.canonical(payload)
        assert e.selection._HEALTH_CODE in args and args[3] in e.CONSUMERS[:2]
        c.probes.append(("admin-readback", args[3]))
        return p.canonical(admin_health(args[3]))
    h._docker = transport
    # Exercise the existing retry/denial path without sleeping for real minutes.
    elapsed = [0]
    def wait(seconds): elapsed[0] += 180
    monkeypatch.setattr(e, "time", SimpleNamespace(monotonic=lambda: elapsed[0], sleep=wait))
    return c


@pytest.mark.parametrize("docker_health", ["absent", "null"])
def test_actual_inspect_accepts_mcp_without_docker_health_only_with_full_readback(actual_mcp_readiness, docker_health):
    c = actual_mcp_readiness
    if docker_health == "null": c.host.rows["jason-mcp-pilot"]["State"]["Health"] = None
    actual = c.host.inspect(json.loads(c.plan.after))
    assert actual.evidence["validation"] == c.plan.evidence["validation"]
    assert actual.evidence["baseline_health"]["jason-mcp-pilot"]["registry_path"] == str(e.REGISTRY)
    assert ("mcp-http", c.host.rows["jason-mcp-pilot"]["Id"]) in c.probes
    assert ("admin-readback", "jason-mcp-pilot") in c.probes
    assert c.host.events == []


@pytest.mark.parametrize("docker_health", ["absent", "null"])
def test_actual_loaded_proof_accepts_mcp_without_docker_health(actual_mcp_readiness, docker_health):
    c = actual_mcp_readiness
    if docker_health == "null": c.host.rows["jason-mcp-pilot"]["State"]["Health"] = None
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.resume_consumers(plan, ref)
        h.restore_admission(plan, ref)
        proof = h.verify_loaded(plan, ref, after=True)
        assert proof["worker"]["child_readback"]["ticket_holds"] == [[99, 10]]
        assert proof["health"]["jason-mcp-pilot"]["selection_bindings_sha256"] == plan.evidence["validation"]["selection_after"]["bindings_sha256"]
        assert ("mcp-http", h.rows["jason-mcp-pilot"]["Id"]) in c.probes
        assert ("admin-readback", "jason-mcp-pilot") in c.probes


@pytest.mark.parametrize("failure", ["http", "invalid-http", "process", "policy", "registry", "promotion"])
def test_actual_inspect_denies_missing_mcp_http_or_changed_readback(actual_mcp_readiness, failure):
    c = actual_mcp_readiness
    c.failure = failure
    with pytest.raises((PermissionError, OSError)):
        c.host.inspect(json.loads(c.plan.after))
    assert c.host.events == []


@pytest.mark.parametrize("failure", ["http", "invalid-http", "process", "policy", "registry", "promotion", "hold"])
def test_actual_loaded_proof_still_denies_mcp_http_process_and_full_scope_failures(actual_mcp_readiness, failure):
    c = actual_mcp_readiness
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        h.resume_consumers(plan, ref)
        h.restore_admission(plan, ref)
        c.failure = failure
        events = list(h.events)
        with pytest.raises(PermissionError, match="ACTUAL_CONSUMER_READBACK_TIMEOUT"):
            h.verify_loaded(plan, ref, after=True)
        assert h.events == events
        assert not h._path(plan, "result").exists()


@pytest.mark.parametrize("name", ["jason-runtime", "jason-pmv4-ticket-core"])
@pytest.mark.parametrize("health", [None, {"Status": "unhealthy"}])
def test_actual_inspect_keeps_runtime_and_ticket_core_docker_health_required(actual_mcp_readiness, name, health):
    c = actual_mcp_readiness
    c.host.rows[name]["State"]["Health"] = health
    with pytest.raises(PermissionError, match="ACTUAL_CONSUMER_HEALTH"):
        c.host.inspect(json.loads(c.plan.after))
    assert c.host.events == []



def aligned_consumer_row(name, *, policy_value):
    """Private Docker metadata with the real fixed store and mount contract."""
    env = {
        e.ticket.REGISTRY_ENV: str(e.REGISTRY),
        "JASON_AUTONOMY_PROMOTION_DB": str(e.ticket.PROMOTION_DB),
        "JASON_AUTONOMY_WORKER_DB": str(e.ticket.WORK_DB),
        "JASON_TICKET_WORKER_HOSTING": "external",
    }
    if policy_value is not None:
        env[e.ticket.POLICY_ENV] = policy_value
    mounts = [("bind", str(path), str(path), True) for path in
        sorted({e.REGISTRY.parent, e.ticket.WORK_DB.parent, e.ticket.PROMOTION_DB.parent})]
    mounts.append(e.ticket.READBACK_MOUNT)
    return dict(Name="/"+name, Id="1"*64, Image="sha256:"+"2"*64,
        Config=dict(Env=[key+"="+value for key, value in env.items()],
            Labels={"com.teamaot.jason.source_revision": "1"*40}),
        HostConfig={}, Mounts=[dict(Type=t, Source=s, Destination=d, RW=rw) for t,s,d,rw in mounts],
        State=dict(Running=True, Pid=201, StartedAt=NOW.isoformat(), Health={"Status":"healthy"}))


@pytest.mark.parametrize("name", e.CONSUMERS[:2])
@pytest.mark.parametrize("explicit", [False, True])
def test_admin_consumer_preserves_absent_or_explicit_fixed_policy_setting(name, explicit):
    row = aligned_consumer_row(name, policy_value=str(e.POLICY) if explicit else None)
    host = object.__new__(e.ExternalJsonSelectionHost)
    def container(requested):
        assert requested == name
        return deepcopy(row)
    host._container = container
    before = deepcopy(row)
    assert host._consumer(name) == before
    assert row == before
    assert (e.ticket.POLICY_ENV in e.ticket.environment(row)) is explicit


@pytest.mark.parametrize("name", e.CONSUMERS)
@pytest.mark.parametrize("value", ["", "/unapproved/selection.json"])
def test_no_consumer_can_substitute_an_explicit_empty_or_foreign_policy(name, value):
    host = object.__new__(e.ExternalJsonSelectionHost)
    host._container = lambda requested: aligned_consumer_row(requested, policy_value=value)
    with pytest.raises(PermissionError, match="ALIGNED_ACTUAL_CONSUMERS"):
        host._consumer(name)


def test_ticket_core_cannot_inherit_the_admin_absent_setting_exception():
    host = object.__new__(e.ExternalJsonSelectionHost)
    host._container = lambda name: aligned_consumer_row(name, policy_value=None)
    with pytest.raises(PermissionError, match="ALIGNED_ACTUAL_CONSUMERS"):
        host._consumer(e.ticket.CONTAINER)


@pytest.fixture
def actual_admin_fixed_defaults(actual_mcp_readiness):
    c = actual_mcp_readiness
    h = c.host
    old_consumer = h._consumer
    for name in e.CONSUMERS[:2]:
        metadata = aligned_consumer_row(name, policy_value=None)
        h.rows[name]["Config"]["Env"] = metadata["Config"]["Env"]
        h.rows[name]["Mounts"] = metadata["Mounts"]
    h._container = lambda name: deepcopy(h.rows[name])
    def consumer(name):
        if name in e.CONSUMERS[:2]:
            return e.ExternalJsonSelectionHost._consumer(h, name)
        return old_consumer(name)
    h._consumer = consumer
    return c


def test_actual_inspect_accepts_admin_defaults_only_with_fixed_loaded_policy(actual_admin_fixed_defaults):
    c = actual_admin_fixed_defaults
    before = deepcopy(c.host.rows)
    plan = c.host.inspect(json.loads(c.plan.after))
    for name in e.CONSUMERS[:2]:
        assert e.ticket.POLICY_ENV not in e.ticket.environment(c.host.rows[name])
        health = plan.evidence["baseline_health"][name]
        assert health["selection_status"] == "ready"
        assert health["effective_selection_path"] == health["required_selection_path"] == str(e.POLICY)
        assert ("admin-readback", name) in c.probes
    c.host._same_consumers(plan, running=True)
    assert c.host.rows == before and c.host.events == []


@pytest.mark.parametrize("name", e.CONSUMERS[:2])
@pytest.mark.parametrize("path", [None, "/unapproved/selection.json"])
def test_absent_admin_setting_never_substitutes_for_actual_fixed_path_readback(
        actual_admin_fixed_defaults, name, path):
    c = actual_admin_fixed_defaults
    original = c.host._health
    def health(consumer):
        value = original(consumer)
        if consumer == name:
            value["effective_selection_path"] = path
        return value
    c.host._health = health
    with pytest.raises(PermissionError, match="ACTUAL_ADMIN_POLICY_AND_STORES"):
        c.host.inspect(json.loads(c.plan.after))
    assert c.host.events == []


@pytest.mark.parametrize("key", [e.ticket.REGISTRY_ENV,
    "JASON_AUTONOMY_PROMOTION_DB", "JASON_AUTONOMY_WORKER_DB"])
def test_admin_policy_default_does_not_relax_other_fixed_store_settings(key):
    row = aligned_consumer_row("jason-runtime", policy_value=None)
    row["Config"]["Env"] = [value for value in row["Config"]["Env"] if not value.startswith(key+"=")]
    host = object.__new__(e.ExternalJsonSelectionHost)
    host._container = lambda name: deepcopy(row)
    with pytest.raises(PermissionError, match="ALIGNED_ACTUAL_CONSUMERS"):
        host._consumer("jason-runtime")


@pytest.mark.parametrize("actual_restart", [True], indirect=True)
def test_retired_publication_retains_disabled_first_hold_and_original_rollback(actual_restart, monkeypatch):
    c = actual_restart
    assert c.plan.scope()["global_freeze"] == "retired-normal-release-policy-preserved"
    assert c.plan.evidence["release_policy_sha256"] == "d"*64
    assert "freeze_sha256" not in c.plan.evidence
    after = json.loads(c.plan.after)
    assert len(after["entries"]) == 1 and after["entries"][0]["enabled"] is False
    assert after["entries"][0]["selector_context"]["legacy_ticket_hold"] == "true"
    with c.host.lock():
        h, plan, ref = prepare_actual_pause(c)
        assert e.restore_intent(e.retained_intent(plan, ref)) == (plan, ref)
        assert c.policy.read_bytes() == plan.after
        h.fail_next_start = "dies"
        with pytest.raises((TimeoutError, PermissionError)):
            h.resume_consumers(plan, ref)
        # New unrelated policy hash must stop recovery, not waive the check.
        original_events = list(h.events)
        c.retired["digest"] = "e"*64
        with pytest.raises(PermissionError, match="PROTECTED_BASELINE_CHANGED"):
            h.arm_and_drain(plan, ref)
        assert h.events == original_events and c.policy.read_bytes() == plan.after
        c.retired["digest"] = "d"*64
        c.retired["frozen"] = True
        with pytest.raises(PermissionError, match="CONFIGURED_FREEZE_ACTIVE"):
            h.resume_consumers(plan, ref, forward=True)
        assert h.events == original_events
        h.arm_and_drain(plan, ref)
        h.pause_consumers(plan, ref)
        h.restore_policy(plan, ref)
        h.resume_consumers(plan, ref)
        h.restore_admission(plan, ref)
        assert c.policy.read_bytes() == plan.before
        assert c.native.load(plan.digest)["phase"] == "resumed"
