"""Shared canonical DB and signed callback; disposable native port only.

No live Root directory, provider, signing credential or authority is changed.
The installed native worker must separately enforce the complete profile,
exact Root card, current grants and one-use native execution.
"""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from kernel.capabilities import CapabilityLifecycle, CapabilityRisk
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from jason_runtime.native_approval_boundary import NativeApprovalBoundary, requires_native_enrollment
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile
from test_universal_plan_issuance import Delivery, RegisteredCapabilities, identity
from test_universal_teams_approval_runtime import setup, NOW, signed, click

NATIVE = "synthetic.native.maintain"
PROFILE = "a"*64


class Registry(RegisteredCapabilities):
    active = True
    native = True
    def get_current(self, *, capability_name, allow_pilot):
        cap = super().get_current(capability_name=capability_name, allow_pilot=allow_pilot)
        if capability_name == NATIVE:
            cap.version = "2.0.0"
            cap.risk_level = CapabilityRisk.CRITICAL
            cap.metadata = {"native_objective": "true"} if self.native else {}
            if not self.active:
                cap.lifecycle_status = CapabilityLifecycle.PILOT
        return cap


class DisposableRoot:
    """Recording boundary; production Root verification is independently tested."""
    def __init__(self):
        self.staged = {}
        self.delivered = {}
        self.admitted = {}
        self.admit_attempts = 0
        self.failure = None

    def stage(self, *, proposal, requests, pending):
        assert pending.authorized_approver_ids == ("approver-a",)
        assert tuple(r.capability_name for r in requests) == (NATIVE,)
        assert requests[0].arguments["native_profile_sha256"] == PROFILE
        self.staged[proposal.approval_id] = proposal.plan_fingerprint
        return {"approval_id": proposal.approval_id, "plan_fingerprint": proposal.plan_fingerprint,
                "card_instance_challenge": "b"*48}

    def call(self, operation, *, approval_id, signed_envelope=None):
        assert approval_id in self.staged
        if operation == "deliver":
            assert approval_id not in self.delivered
            self.delivered[approval_id] = "real-fixture-message-"+approval_id
            return {"approval_id":approval_id, "provider_message_id":self.delivered[approval_id]}
        assert operation == "admit" and approval_id in self.delivered
        self.admit_attempts += 1
        if self.failure:
            raise self.failure
        assert signed_envelope["interaction"]["selections"] == {"card_challenge":"b"*48}
        assert signed_envelope["interaction"]["approval_id"] == approval_id
        previous = self.admitted.setdefault(approval_id, signed_envelope)
        assert previous == signed_envelope
        return {"approval_id":approval_id,"owner_decision_recorded":True,
                "plan_fingerprint":self.staged[approval_id]}

    def record_delivery(self, *, approval_id, receipt):
        assert receipt.channel_reference_id == self.delivered[approval_id]
        return {"approval_id":approval_id,"delivery_recorded":True}


def native_env(tmp_path, *, exact_hashes=False):
    env = setup(tmp_path)
    env.identities.put(IdentityRecord("worker","service","org"))
    for subject in ("worker","approver-a"):
        env.grants.put(AuthorityGrant("native-"+subject,subject,NATIVE,"org",None,
            PermissionMode.EXECUTE,approval_required=subject=="worker"))
    request = OrchestrationRequest("native-exec","native-corr","worker","org",
        NATIVE,"2.0.0","deterministic",OrchestrationMode.EXECUTE,False,False,"critical",
        DataHandlingPolicy("internal",False,retention_allowed=True),
        ExecutionBudget(Decimal("0"),maximum_attempts=1),
        arguments={"native_profile_sha256":PROFILE,"component_id":"controlled-native-fixture"},
        requester_kind="service",permission_mode="execute")
    if exact_hashes:
        request=replace(request,arguments={**request.arguments,"candidate_sha":"b"*40,
            "scope_sha256":"c"*64,"manifest_sha256":"d"*64,"rollback_sha":"e"*40})
    doc=json.loads(env.policy.read_text());org=doc["organizations"]["org"]
    org["role_members"]["owner"]=["approver-a"]
    org["capability_roles"][NATIVE]=["owner"]
    org.update(production_allowed=True,max_risk=3,
        service_requesters={"worker":{"microsoft_tenant_id":"tenant","maximum_plan_steps":2}},
        request_allowlist=[{"principal_id":"worker","capability":NATIVE,"permission_mode":"execute",
            "client_id":None,"arguments_sha256":sha256(json.dumps(dict(request.arguments),
                sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()},
            {"principal_id":"requester-a","capability":"synthetic.resource.read",
             "permission_mode":"observe","client_id":"client",
             "arguments_sha256":sha256(b'{"resource_id":"controlled-test"}').hexdigest()}])
    env.policy.write_text(json.dumps(doc))
    registry=Registry()
    policy=UniversalApprovalPolicyFile(env.policy,capabilities=registry)
    root=DisposableRoot()
    native=NativeApprovalBoundary(root,lambda:NOW)
    ordinary=Delivery()
    env.handler=replace(env.handler,policy=policy,native_boundary=native)
    env.handler.plan_runner.policy=policy
    issuer=UniversalPlanIssuer(env.handler,policy,env.handler.service.teams_flow.resume_bridge.authority,
        registry,env.bindings,ordinary,clock=lambda:NOW,
        approval_id_factory=lambda:"planapproval-native-fixture",native_boundary=native)
    env.handler=replace(env.handler,issuer=issuer)
    env.handler.plan_runner.native_handoff_recovery=env.handler.recover_native_handoffs
    return env,root,ordinary,request,issuer,registry


def issue(issuer, request):
    return issuer.submit_service_plan(requests=(request,),principal=AutonomousPrincipal("worker","org"),
        title="Reviewed native fixture",summary="No production effect in this test.",production=True)


def test_one_canonical_service_routes_native_and_ordinary_cards_separately(tmp_path):
    env,root,ordinary,request,issuer,registry=native_env(tmp_path)
    result=issue(issuer,request);identifier=result["approval_id"]
    assert result["delivery_reference"]==root.delivered[identifier]
    assert not ordinary.requests and not env.provider.calls
    proposal=env.handler.proposals.require(identifier)
    assert click(env,signed(env,proposal))["plan_status"]=="queued"
    assert identifier in root.admitted
    assert env.handler.plan_runner.tick()
    assert env.handler.requests.progress(identifier)["state"]=="completed"
    assert len(env.provider.calls)==1
    # Same issuer, same canonical database, different route; ordinary
    # ticket/provider-style requests must not accidentally enter Root.
    ordinary_request=replace(request,execution_id="ordinary-exec",correlation_id="ordinary-corr",
        principal_id="requester-a",requester_kind="human",capability_name="synthetic.resource.read",
        capability_version="1.0",risk="low",arguments={"resource_id":"controlled-test"},
        client_id="client",permission_mode="observe")
    ordinary_issuer=replace(issuer,approval_id_factory=lambda:"planapproval-ordinary-fixture")
    out=ordinary_issuer.submit_plan(requests=(ordinary_request,),identity=identity(),
        title="Ordinary request",summary="Reviewed ordinary action",production=False)
    assert len(ordinary.requests)==1 and len(root.delivered)==1
    assert env.handler.requests.contains(out["approval_id"])
    assert len(env.provider.calls)==1


def test_transient_native_admission_reuses_original_signed_decision(tmp_path):
    env,root,ordinary,request,issuer,_=native_env(tmp_path)
    identifier=issue(issuer,request)["approval_id"]
    proposal=env.handler.proposals.require(identifier)
    envelope=signed(env,proposal)
    root.failure=TimeoutError("disposable native transport interrupted")
    result=click(env,envelope)
    assert result["plan_status"]=="decision_handoff_pending"
    assert env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier) is None
    assert not env.provider.calls
    assert len(env.handler.requests.pending_objective_handoffs(prefix=identifier))==1
    root.failure=None
    assert env.handler.plan_runner.tick()
    assert root.admit_attempts==2 and root.admitted[identifier]==envelope
    assert len(root.delivered)==1 and len(env.provider.calls)==1
    assert env.handler.requests.progress(identifier)["state"]=="completed"
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)


@pytest.mark.parametrize("decision, status", [("deny", "denied"), ("request_changes", "changes_requested")])
def test_native_denial_does_not_admit_or_execute(tmp_path, decision, status):
    env,root,_,request,issuer,_=native_env(tmp_path)
    identifier=issue(issuer,request)["approval_id"]
    proposal = env.handler.proposals.require(identifier)
    result = click(env, signed(env, proposal, decision=decision))
    assert result["approval_status"] == status
    with pytest.raises(PermissionError, match="no longer pending"):
        click(env, signed(env, proposal, nonce="later-approval"))
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)
    assert root.admit_attempts==0
    env.handler.plan_runner.tick()
    assert not env.provider.calls


def test_native_gate_denial_never_falls_back_to_canonical_only(tmp_path):
    env,root,_,request,issuer,_=native_env(tmp_path)
    identifier=issue(issuer,request)["approval_id"]
    root.failure=PermissionError("native exact scope changed")
    with pytest.raises(PermissionError):
        click(env,signed(env,env.handler.proposals.require(identifier)))
    assert not env.provider.calls
    assert env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier) is None
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)


@pytest.mark.parametrize("fault",["no_boundary","missing_marker","removed_contract","pilot","mixed_profile","mixed_route"])
def test_native_route_cannot_silently_fall_back(tmp_path,fault):
    env,root,ordinary,request,issuer,registry=native_env(tmp_path)
    if fault=="no_boundary":
        with pytest.raises(PermissionError,match="not installed"):
            issue(replace(issuer,native_boundary=None),request)
    else:
        steps=(request,)
        if fault=="missing_marker":
            steps=(replace(request,arguments={}),)
        elif fault=="removed_contract":registry.native=False
        elif fault=="pilot":registry.active=False
        elif fault=="mixed_profile":
            steps+=(replace(request,arguments={**request.arguments,"native_profile_sha256":"c"*64}),)
        else:
            steps+=(replace(request,capability_name="synthetic.resource.read",
                            capability_version="1.0",arguments={}),)
        with pytest.raises(PermissionError):
            requires_native_enrollment(steps,registry)
    assert not root.delivered and not ordinary.requests


def test_changed_native_registration_blocks_original_callback(tmp_path):
    env,root,_,request,issuer,registry=native_env(tmp_path)
    identifier=issue(issuer,request)["approval_id"]
    registry.native=False
    with pytest.raises(PermissionError,match="registered profile"):
        click(env,signed(env,env.handler.proposals.require(identifier)))
    assert root.admit_attempts==0 and not env.provider.calls


def test_expired_unaccepted_callback_is_not_reauthenticated(tmp_path):
    env,root,_,request,issuer,_=native_env(tmp_path)
    identifier=issue(issuer,request)["approval_id"]
    root.failure=TimeoutError("interrupted")
    click(env,signed(env,env.handler.proposals.require(identifier)))
    root.failure=None
    later=NOW+timedelta(minutes=5)
    env.handler=replace(env.handler,clock=lambda:later,
        evidence_verifier=replace(env.handler.evidence_verifier,clock=lambda:later))
    assert env.handler.recover_native_handoffs()
    assert root.admit_attempts==1 and not env.provider.calls
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)
    assert env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier) is None


@pytest.mark.parametrize("verified",[True,False])
def test_indeterminate_native_after_expiry_recovers_only_existing_receipt(tmp_path,verified):
    from orchestrator.execution_plan import ExecutionPlan
    env,root,ordinary,request,issuer,registry=native_env(tmp_path)
    parent=issue(issuer,request)["approval_id"]
    proposal=env.handler.proposals.require(parent)
    assert click(env,signed(env,proposal))["plan_status"]=="queued"
    runner=env.handler.plan_runner
    ledger=runner.execution_ledger
    original=runner.requests.steps(parent)[0]
    child="planstep-"+sha256((parent+"|"+original.execution_id+"|"+proposal.plan_fingerprint).encode()).hexdigest()
    accepted=env.handler.service.teams_flow.approval_service.repository.accepted_decision(parent)
    reservation=ledger.reserve_approved_plan_step(approval_id=child,parent_approval_id=parent,
        plan_fingerprint=proposal.plan_fingerprint,request=original,
        expires_at=min(accepted.expires_at,proposal.scope.expires_at))
    claimed=replace(original,approval_id=child,idempotency_key=reservation.idempotency_key)
    plan=ExecutionPlan(principal_id=original.principal_id,organization_id=original.organization_id,
        client_id=original.client_id,canonical_capability=original.capability_name,
        selected_provider_id="jason_owner_objective_root",provider_capability=original.capability_name,
        action_method="LOCAL_ROOT_QUEUE",resource_type="native_objective",
        resource_identifier=original.arguments["component_id"],normalized_path="/owner-objectives/"+parent+"/steps/0",
        normalized_payload=dict(original.arguments))
    ledger.authorize_execution_plan(claimed,plan)
    runner.requests.record_progress(parent,state="indeterminate",now=NOW,current_execution_id=original.execution_id,
                                    reason_code="native_readback_required")
    runner.clock=lambda:proposal.scope.expires_at+timedelta(seconds=30)
    runner.native_plan_selector=lambda steps:requires_native_enrollment(steps,registry)
    receipts=[]
    def readback(actual):
        assert actual==claimed
        receipts.append(actual.approval_id)
        return {"status":"verified","approval_id":parent} if verified else None
    runner.historical_native_receipt=readback
    assert runner.tick()
    assert receipts==[child]
    assert runner.requests.progress(parent)["state"]==("completed" if verified else "indeterminate")
    assert ledger.evidence(child)["state"]==("succeeded" if verified else "consumed")
    assert not env.provider.calls and len(root.delivered)==1 and root.admit_attempts==1


@pytest.mark.parametrize("terminal",["verified_not_started","verified_rolled_back","failed_before_effects"])
@pytest.mark.parametrize("crash",["none","after_ledger","after_step"])
def test_native_terminal_receipt_closes_consumed_step_without_replay(tmp_path,monkeypatch,crash,terminal):
    from orchestrator.execution_plan import ExecutionPlan
    env,root,ordinary,request,issuer,registry=native_env(tmp_path,exact_hashes=True)
    parent=issue(issuer,request)["approval_id"]
    proposal=env.handler.proposals.require(parent)
    assert click(env,signed(env,proposal))["plan_status"]=="queued"
    runner=env.handler.plan_runner
    ledger=runner.execution_ledger
    original=runner.requests.steps(parent)[0]
    child="planstep-"+sha256((parent+"|"+original.execution_id+"|"+proposal.plan_fingerprint).encode()).hexdigest()
    accepted=env.handler.service.teams_flow.approval_service.repository.accepted_decision(parent)
    reservation=ledger.reserve_approved_plan_step(approval_id=child,parent_approval_id=parent,
        plan_fingerprint=proposal.plan_fingerprint,request=original,
        expires_at=min(accepted.expires_at,proposal.scope.expires_at))
    claimed=replace(original,approval_id=child,idempotency_key=reservation.idempotency_key)
    plan=ExecutionPlan(principal_id=original.principal_id,organization_id=original.organization_id,
        client_id=original.client_id,canonical_capability=original.capability_name,
        selected_provider_id="jason_owner_objective_root",provider_capability=original.capability_name,
        action_method="LOCAL_ROOT_QUEUE",resource_type="native_objective",
        resource_identifier=original.arguments["component_id"],normalized_path="/owner-objectives/"+parent+"/steps/0",
        normalized_payload=dict(original.arguments))
    ledger.authorize_execution_plan(claimed,plan)
    later = (NOW+timedelta(seconds=30) if terminal == "failed_before_effects"
             else proposal.scope.expires_at+timedelta(seconds=30))
    runner.clock=lambda:later
    runner.requests.record_progress(parent,state="indeterminate",now=NOW,
        current_execution_id=original.execution_id,reason_code="native_readback_required")
    runner.native_plan_selector=lambda steps:requires_native_enrollment(steps,registry)
    receipt=dict(status="verified_not_started",approval_id=parent,plan_fingerprint=proposal.plan_fingerprint,
        step_index=0,claim_id="f"*64,scope_expires_at=proposal.scope.expires_at.isoformat(),
        verified_at=later.isoformat(),**{k:original.arguments[k] for k in
            ("candidate_sha","scope_sha256","manifest_sha256")})
    if terminal=="verified_rolled_back":
        receipt.update(status=terminal,native_result_sha256="a"*64)
        receipt.pop("scope_expires_at")
    elif terminal == "failed_before_effects":
        receipt["native_result_sha256"] = "a"*64
        assert later < proposal.scope.expires_at
    runner.historical_native_receipt=lambda actual: receipt if actual==claimed else pytest.fail("changed claim")
    # Unknown or changed no-effect evidence must not touch the retained ledger.
    for key,value in (("scope_sha256","0"*64),("verified_at",(NOW-timedelta(days=1)).isoformat()),("plan_fingerprint","0"*64)):
        with pytest.raises(PermissionError):
            ledger.reconcile_consumed_no_effect(claimed,output={**receipt,key:value},
                parent_approval_id=parent,plan_fingerprint=proposal.plan_fingerprint)
    assert ledger.evidence(child)["state"]=="consumed"
    if crash in ("after_ledger","after_step"):
        result=ledger.reconcile_consumed_no_effect(claimed,output=receipt,
            parent_approval_id=parent,plan_fingerprint=proposal.plan_fingerprint)
        if crash=="after_step":
            runner.requests.record_step_result(parent,result,now=later)
    assert runner.tick()
    expected_reason = ("native_verified_rolled_back" if terminal == "verified_rolled_back" else
                       "native_verified_not_started" if terminal == "failed_before_effects" else
                       "native_expired_verified_not_started")
    assert runner.requests.progress(parent)["reason_code"] == expected_reason
    assert runner.requests.progress(parent)["state"]=="blocked"
    assert runner.requests.step_result(parent,original.execution_id)["status"]=="failed"
    evidence=ledger.evidence(child)
    assert evidence["state"]=="failed" and json.loads(evidence["result_json"])["output"]==receipt
    assert not env.provider.calls and len(root.delivered)==1 and root.admit_attempts==1


def test_native_independent_handoff_quiets_repeated_20_second_polls_and_preserves_ordinary_work():
    """Only the already claimed external Root handoff pauses; no other approval queue does."""
    from jason_runtime.universal_plan_continuation import UniversalPlanContinuationMaintenance
    from datetime import datetime, timezone
    approval = "planapproval-pending-root"
    ordinary = "planapproval-ordinary"
    now = [NOW]
    expires_at = NOW + timedelta(minutes=10)
    progress = {
        approval: {"state": "indeterminate", "updated_at": NOW.isoformat(),
                   "reason_code": "native_independent_handoff_pending"},
        ordinary: {"state": "indeterminate", "updated_at": NOW.isoformat(),
                   "reason_code": "historical_verified_receipt_pending"},
    }
    class Requests:
        def candidate_ids(self, *, limit=32, include_indeterminate=False):
            return (approval, ordinary) if include_indeterminate else ()
        def progress(self, approval_id):
            return progress[approval_id]
        def steps(self, approval_id):
            return ("root",) if approval_id == approval else ("ordinary",)
    runner = UniversalPlanContinuationMaintenance(
        service=None, proposals=SimpleNamespace(require=lambda _: SimpleNamespace(
            scope=SimpleNamespace(expires_at=expires_at))),
        requests=Requests(), continuation=None, policy=None, execution_ledger=None,
        clock=lambda: now[0], native_plan_selector=lambda steps: steps == ("root",),
        historical_native_receipt=lambda _: None,
        readonly_recovery_selector=lambda steps: steps == ("ordinary",),
        historical_readonly_receipt=lambda _: None)
    attempted = []
    runner.process = attempted.append
    for seconds in range(20, 600, 20):
        now[0] = NOW + timedelta(seconds=seconds)
        assert runner.tick() is True
        assert attempted[-1] == ordinary
        assert approval not in attempted
    # A persisted exact expiry, not a fresh vote or a new Root request,
    # permits one historical recovery pass after the independent window.
    now[0] = expires_at + timedelta(seconds=20)
    assert runner.tick() is True
    assert attempted[-1] == approval
    assert attempted.count(approval) == 1


def test_native_pending_handoff_result_persists_distinct_nonretry_reason(tmp_path):
    env, root, ordinary, request, issuer, registry = native_env(tmp_path)
    approval = issue(issuer, request)["approval_id"]
    assert click(env, signed(env, env.handler.proposals.require(approval)))["plan_status"] == "queued"
    runner = env.handler.plan_runner
    invoked = []
    def pending_execute(**kwargs):
        invoked.append(kwargs["approval_id"])
        return SimpleNamespace(reason_codes=("provider_outcome_indeterminate",),
                               error_code="NATIVE_INDEPENDENT_HANDOFF_PENDING",
                               status=SimpleNamespace(value="failed"))
    runner.continuation = SimpleNamespace(execute=pending_execute)
    runner.native_plan_selector = lambda steps: requires_native_enrollment(steps, registry)
    runner.historical_native_receipt = lambda _: pytest.fail("no historical readback before expiry")
    assert runner.tick() is True
    assert len(invoked) == 1
    assert runner.requests.progress(approval)["reason_code"] == "native_independent_handoff_pending"
    for seconds in range(20, 120, 20):
        runner.clock = lambda seconds=seconds: NOW + timedelta(seconds=seconds)
        assert runner.tick() is False
    assert len(invoked) == 1
    assert len(root.delivered) == 1


@pytest.mark.parametrize("decision, terminal", [("approve", "completed"), ("deny", "denied")])
def test_late_delivery_error_does_not_erase_terminal_result(tmp_path, decision, terminal):
    env, root, ordinary, request, issuer, _ = native_env(tmp_path)
    def lost_ack(*, approval_id, receipt):
        proposal = env.handler.proposals.require(approval_id)
        click(env, signed(env, proposal, decision=decision))
        env.handler.plan_runner.tick()
        assert env.handler.requests.progress(approval_id)["state"] == terminal
        raise TimeoutError("lost delivery acknowledgement")
    root.record_delivery = lost_ack
    with pytest.raises(TimeoutError):
        issue(issuer, request)
    identifier, = root.delivered
    assert env.handler.requests.progress(identifier)["state"] == terminal
    assert len(env.provider.calls) == int(decision == "approve") and not ordinary.requests


def test_same_native_identifier_cannot_replace_stored_material(tmp_path):
    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    with pytest.raises(PermissionError, match="stored plan material changed"):
        issue(issuer, replace(request, execution_id="different-step"))
    assert env.handler.requests.require(identifier).execution_id == request.execution_id
    assert len(root.delivered) == 1 and not env.provider.calls


@pytest.mark.parametrize("fault", ["none", "changed_step", "wrong_card"])
def test_callback_checks_one_snapshot_on_each_side_of_live_authorization(tmp_path, monkeypatch, fault):
    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    proposal = env.handler.proposals.require(identifier)
    envelope = signed(env, proposal)
    reads = []
    original = env.handler.requests._payload
    def read(approval_id):
        reads.append(approval_id)
        data = original(approval_id)
        if fault == "changed_step" and len(reads) == 2:
            data["requests"][0]["arguments"]["component_id"] = "different-component"
        return data
    monkeypatch.setattr(env.handler.requests, "_payload", read)
    if fault == "wrong_card":
        monkeypatch.setattr(env.handler.proposals, "require",
                            lambda _: replace(proposal, approval_id="planapproval-different"))
    if fault == "none":
        assert click(env, envelope)["plan_status"] == "queued"
        assert root.admit_attempts == 1
    else:
        with pytest.raises(PermissionError):
            click(env, envelope)
        assert root.admit_attempts == 0
        assert env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier) is None
    assert reads == ([] if fault == "wrong_card" else [identifier, identifier])
    assert not env.provider.calls


def test_identical_callback_and_recovery_share_one_pending_admission(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    proposal = env.handler.proposals.require(identifier)
    envelope = signed(env, proposal)
    entered, release = Event(), Event()
    original = root.call

    def pause(operation, **kwargs):
        if operation == "admit":
            assert not entered.is_set(), "duplicate admission"
            entered.set()
            assert release.wait(10)
        return original(operation, **kwargs)

    monkeypatch.setattr(root, "call", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(click, env, envelope)
        try:
            assert entered.wait(5)
            duplicate = click(env, envelope)
            assert duplicate["plan_status"] == "decision_handoff_pending"
            assert not duplicate["executed"]
            assert not env.handler.recover_native_handoffs()
            with pytest.raises(PermissionError, match="handoff changed"):
                click(env, signed(env, proposal, nonce="different-signed-nonce"))
            assert not env.provider.calls and not root.admitted
        finally:
            release.set()
        assert first.result(5)["plan_status"] == "queued"
    with pytest.raises(PermissionError):
        click(env, envelope)
    assert root.admit_attempts == 1 and len(root.delivered) == 1
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls) == 1


def test_retained_evidence_must_still_match_after_admission(tmp_path, monkeypatch):
    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    proposal = env.handler.proposals.require(identifier)
    envelope = signed(env, proposal)
    monkeypatch.setattr(env.handler.requests, "transport_evidence", lambda _: {**envelope, "nonce": "changed"})
    with pytest.raises(PermissionError, match="evidence changed"):
        click(env, envelope)
    assert root.admit_attempts == 1
    assert env.handler.service.teams_flow.approval_service.repository.accepted_decision(identifier) is None
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)
    assert not env.provider.calls


@pytest.mark.parametrize("delay", ["before_admission", "during_admission"])
def test_callback_expiring_during_handoff_cannot_grant_a_plan(tmp_path, monkeypatch, delay):
    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    envelope = signed(env, env.handler.proposals.require(identifier))
    now = [NOW]
    verifier = replace(env.handler.evidence_verifier, clock=lambda: now[0])
    service = replace(env.handler.service, teams_flow=replace(
        env.handler.service.teams_flow, token_verifier=verifier))
    env.handler = replace(env.handler, service=service, evidence_verifier=verifier, clock=lambda: now[0])
    target, method = ((env.handler.requests, "retain_objective_handoff")
                      if delay == "before_admission" else (root, "call"))
    original = getattr(target, method)

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        now[0] += timedelta(seconds=90)
        return result

    monkeypatch.setattr(target, method, delayed)
    with pytest.raises(PermissionError, match="expired"):
        click(env, envelope)
    assert root.admit_attempts == (0 if delay == "before_admission" else 1)
    assert service.teams_flow.approval_service.repository.accepted_decision(identifier) is None
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)
    assert not env.provider.calls


def test_denial_during_admission_ends_recovery(tmp_path, monkeypatch):
    env, root, _, request, issuer, _ = native_env(tmp_path)
    identifier = issue(issuer, request)["approval_id"]
    proposal = env.handler.proposals.require(identifier)
    original = root.call

    def deny_while_waiting(*args, **kwargs):
        denial = signed(env, proposal, decision="deny", nonce="other-decision")
        assert click(env, denial)["approval_status"] == "denied"
        return original(*args, **kwargs)

    monkeypatch.setattr(root, "call", deny_while_waiting)
    with pytest.raises(ValueError, match="no longer pending"):
        click(env, signed(env, proposal))
    assert not env.handler.requests.pending_objective_handoffs(prefix=identifier)
    assert not env.handler.recover_native_handoffs()
    assert root.admit_attempts == 1 and not env.provider.calls
