"""Durable ordinary request intake; real decisions, disposable provider boundary."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from orchestrator.approval_delivery import ApprovalDeliveryReceipt
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.teams_plan_request_repository import PlanRequestRepository
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile
from test_universal_plan_issuance import RegisteredCapabilities, identity
from test_universal_teams_approval_runtime import setup, NOW, click, signed, rebuild


class Delivery:
    def __init__(self, *, clock=lambda: NOW, fail=False):
        self.requests=[]
        self.clock=clock
        self.fail=fail

    def deliver(self, request):
        self.requests.append(request)
        if self.fail:
            raise OSError('synthetic response lost after provider accepted card')
        return ApprovalDeliveryReceipt('microsoft_teams','message-'+uuid4().hex,self.clock())


def attach(env, *, clock=lambda: NOW, delivery=None):
    # Exercise the existing concrete-plan ledger at the substituted provider edge.
    if not getattr(env.provider,'records_durable_outcome',False):
        from orchestrator.execution_plan import ExecutionPlan
        from orchestrator.contracts import OrchestrationResult, OrchestrationStatus, ExecutionStage
        original_execute=env.provider.execute
        def execute(bound):
            plan=ExecutionPlan(principal_id=bound.principal_id,organization_id=bound.organization_id,
                client_id=bound.client_id,canonical_capability=bound.capability_name,
                selected_provider_id='controlled-provider',provider_capability='controlled.read',
                action_method='GET',resource_type='controlled-resource',resource_identifier='controlled-test',
                normalized_path='/controlled/read',normalized_payload={},material_parameters={},symbolic_resolutions={})
            env.execution_ledger.authorize_execution_plan(bound,plan)
            original_execute(bound)
            result=OrchestrationResult(bound.execution_id,bound.correlation_id,bound.capability_name,
                OrchestrationStatus.SUCCEEDED,ExecutionStage.COMPLETED,('controlled_success',),None)
            env.execution_ledger.complete(bound,result)
            return result
        env.provider.execute=execute
        env.provider.records_durable_outcome=True
    delivery=delivery or Delivery(clock=clock)
    issuer=UniversalPlanIssuer(env.handler,UniversalApprovalPolicyFile(env.policy),
        env.handler.service.teams_flow.resume_bridge.authority,RegisteredCapabilities(),
        env.bindings,delivery,clock=clock)
    env.handler=replace(env.handler,issuer=issuer)
    return delivery,issuer


def request(*, actor='requester-a', target='controlled-test'):
    return OrchestrationRequest('execution-'+uuid4().hex,'correlation-'+uuid4().hex,
        actor,'org','synthetic.resource.read',None,'deterministic',OrchestrationMode.EXECUTE,
        False,False,'low',DataHandlingPolicy('internal',False),ExecutionBudget(Decimal('0')),
        arguments={'resource_id':target},client_id='client',permission_mode='observe')


def submit(issuer, *, key=None, actor='requester-a', target='controlled-test'):
    evidence=replace(identity(),microsoft_object_id='object-'+actor)
    return issuer.submit_plan(requests=(request(actor=actor,target=target),),identity=evidence,
        title='Exact ordinary request',summary='One bounded controlled action',
        production=False,reuse_intent=True,request_key=key)


def decide(env, result, decision='approve'):
    proposal=env.handler.proposals.require(result['approval_id'])
    return click(env,signed(env,proposal,decision=decision))


def test_retries_and_restart_keep_one_card_one_provider_dispatch(tmp_path):
    env=setup(tmp_path);delivery,issuer=attach(env)
    first=submit(issuer)
    assert first['delivered'] and len(delivery.requests)==1 and not env.provider.calls
    assert submit(issuer)['approval_id']==first['approval_id']
    env.handler=rebuild(env,tmp_path)
    restarted_delivery,issuer=attach(env)
    retained=submit(issuer)
    assert retained['retained'] and retained['approval_id']==first['approval_id']
    assert not restarted_delivery.requests
    decide(env,retained)
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls)==1
    assert submit(issuer)['status']=='completed'
    assert not env.handler.plan_runner.tick()
    assert len(env.provider.calls)==1 and not restarted_delivery.requests


def test_delivery_unknown_survives_restart_without_second_send(tmp_path):
    env=setup(tmp_path);delivery,issuer=attach(env,delivery=Delivery(fail=True))
    first=submit(issuer,key='first-business-operation')
    assert first['status']=='blocked' and first['retained']
    assert len(delivery.requests)==1
    env.handler=rebuild(env,tmp_path);new_delivery,issuer=attach(env)
    retry=submit(issuer,key='first-business-operation')
    assert retry['approval_id']==first['approval_id'] and retry['status']=='blocked'
    assert not new_delivery.requests
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='attempted-duplicate')
    with pytest.raises(PermissionError,match='delivery remains unverified'):
        decide(env,first)
    assert not env.provider.calls and not new_delivery.requests


def test_provider_indeterminate_cannot_renew_even_after_expiry(tmp_path,monkeypatch):
    env=setup(tmp_path);delivery,issuer=attach(env)
    first=submit(issuer);decide(env,first)
    def lose_result(*args,**kwargs):
        raise OSError('synthetic durable receipt failure after provider execution')
    monkeypatch.setattr(env.handler.requests,'record_step_result',lose_result)
    assert env.handler.plan_runner.tick() and len(env.provider.calls)==1
    assert env.handler.requests.progress(first['approval_id'])['state']=='indeterminate'
    env.handler=rebuild(env,tmp_path)
    late=NOW+timedelta(hours=2)
    new_delivery,issuer=attach(env,clock=lambda:late)
    assert submit(issuer)['status']=='indeterminate'
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='fresh-key-does-not-approve')
    assert not env.handler.plan_runner.tick()
    assert len(env.provider.calls)==1 and not new_delivery.requests


@pytest.mark.parametrize('terminal',['completed','denied','expired'])
def test_explicit_new_operation_requires_proved_terminal_and_new_decision(tmp_path,terminal):
    env=setup(tmp_path);delivery,issuer=attach(env)
    first=submit(issuer,key='operation-one')
    if terminal=='completed':
        decide(env,first);assert env.handler.plan_runner.tick()
    elif terminal=='denied':
        decide(env,first,'deny')
    else:
        later=NOW+timedelta(minutes=31)
        issuer=replace(issuer,clock=lambda:later,delivery=Delivery(clock=lambda:later))
    calls=len(env.provider.calls)
    assert submit(issuer)['approval_id']==first['approval_id']
    assert submit(issuer,key='operation-one')['approval_id']==first['approval_id']
    renewed=submit(issuer,key='operation-two')
    assert renewed['approval_id']!=first['approval_id'] and renewed['delivered']
    assert len(env.provider.calls)==calls  # Provenance is never an approval flag.
    assert submit(issuer)['approval_id']==renewed['approval_id']
    assert submit(issuer,key='operation-two')['approval_id']==renewed['approval_id']
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='operation-three')
    if terminal!='expired':
        decide(env,renewed)
        env.handler.plan_runner.process(renewed['approval_id'])
        assert len(env.provider.calls)==calls+1
        env.handler.plan_runner.tick()  # A prior denied receipt may still need local acknowledgement.
        assert len(env.provider.calls)==calls+1


def test_same_key_cannot_change_intent_and_keys_are_actor_scoped(tmp_path):
    env=setup(tmp_path);delivery,issuer=attach(env)
    first=submit(issuer,key='same-readable-key')
    with pytest.raises(PermissionError,match='KEY_INTENT_OR_REVIEW_CHANGED'):
        submit(issuer,key='same-readable-key',target='different-target')
    other=submit(issuer,key='same-readable-key',actor='requester-b')
    assert other['approval_id']!=first['approval_id']
    assert submit(issuer,key='same-readable-key',actor='requester-b')['approval_id']==other['approval_id']
    assert len(delivery.requests)==2 and not env.provider.calls


def test_false_terminal_progress_without_receipt_does_not_permit_renewal(tmp_path):
    env=setup(tmp_path);delivery,issuer=attach(env)
    first=submit(issuer)
    env.handler.requests.record_progress(first['approval_id'],state='completed',now=NOW)
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='another-operation')
    assert len(delivery.requests)==1 and not env.provider.calls


def test_interruption_before_publication_retains_the_single_reservation(tmp_path,monkeypatch):
    env=setup(tmp_path);delivery,issuer=attach(env)
    def stop(*args,**kwargs):
        raise SystemExit('synthetic interruption before immutable plan publication')
    monkeypatch.setattr(env.handler.requests,'store',stop)
    with pytest.raises(SystemExit):submit(issuer)
    env.handler=rebuild(env,tmp_path);new_delivery,issuer=attach(env)
    retained=submit(issuer)
    assert retained['status']=='blocked' and retained['reason_code']=='request_submission_incomplete'
    assert not delivery.requests and not new_delivery.requests and not env.provider.calls
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='cannot-hide-incomplete-request')


def test_simultaneous_intake_reserves_exactly_once(tmp_path):
    repo=PlanRequestRepository(tmp_path/'plans.db',current_policy_digest='d'*64)
    def claim(_):
        return repo.reserve_request_intent(intent_fingerprint='a'*64,review_fingerprint='b'*64,
            requester_namespace='c'*64,request_key='same-operation',now=NOW,terminal_check=lambda _:False)
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(claim,range(4)))
    assert len({r[0] for r in results})==1 and sum(r[2] for r in results)==1
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        repo.reserve_request_intent(intent_fingerprint='a'*64,review_fingerprint='b'*64,
            requester_namespace='c'*64,request_key='different-operation',now=NOW,terminal_check=lambda _:False)


@pytest.mark.parametrize('key',['','has spaces','x'*129,True,42])
def test_request_key_is_bounded_provenance(tmp_path,key):
    env=setup(tmp_path);delivery,issuer=attach(env)
    with pytest.raises(ValueError,match='provenance'):
        submit(issuer,key=key)
    assert not delivery.requests and not env.provider.calls


def legacy_reservation(env, *, state='reserved'):
    from orchestrator.execution_plan import ExecutionPlan
    from orchestrator.contracts import OrchestrationResult, OrchestrationStatus, ExecutionStage
    raw=request()
    reservation=env.execution_ledger.reserve_approval(principal_id=raw.principal_id,
        organization_id=raw.organization_id,client_id=raw.client_id,
        capability_name=raw.capability_name,arguments=raw.arguments,request_id=raw.execution_id)
    bound=replace(raw,approval_id=reservation.approval_id,idempotency_key=reservation.idempotency_key)
    if state!='reserved':
        plan=ExecutionPlan(principal_id=raw.principal_id,organization_id=raw.organization_id,
            client_id=raw.client_id,canonical_capability=raw.capability_name,
            selected_provider_id='controlled-provider',provider_capability='controlled.read',
            action_method='GET',resource_type='controlled-resource',resource_identifier='controlled-test',
            normalized_path='/controlled/read',normalized_payload={},material_parameters={},symbolic_resolutions={})
        env.execution_ledger.authorize_execution_plan(bound,plan)
    if state=='succeeded':
        result=OrchestrationResult(bound.execution_id,bound.correlation_id,bound.capability_name,
            OrchestrationStatus.SUCCEEDED,ExecutionStage.COMPLETED,('controlled_success',),None)
        env.execution_ledger.complete(bound,result)
    elif state=='failed':
        env.execution_ledger.fail(bound,reason='unknown legacy failure')
    return reservation


@pytest.mark.parametrize('state',['reserved','consumed','failed'])
def test_existing_legacy_intent_fence_is_not_bypassed_by_empty_new_intake(tmp_path,state):
    env=setup(tmp_path);delivery,issuer=attach(env)
    reservation=legacy_reservation(env,state=state)
    before=env.execution_ledger.evidence(reservation.approval_id)
    for key in (None,'cannot-bypass-legacy'):
        with pytest.raises(PermissionError,match='LEGACY_INTENT_UNSETTLED'):
            submit(issuer,key=key)
    assert env.execution_ledger.evidence(reservation.approval_id)==before
    assert not delivery.requests and not env.provider.calls


def test_expired_legacy_consumed_intent_remains_held(tmp_path):
    env=setup(tmp_path);reservation=legacy_reservation(env,state='consumed')
    later=NOW+timedelta(hours=2)
    ledger=replace(env.execution_ledger,clock=lambda:later)
    env.handler.plan_runner.execution_ledger=ledger
    delivery,issuer=attach(env,clock=lambda:later)
    with pytest.raises(PermissionError,match='LEGACY_INTENT_UNSETTLED'):
        submit(issuer,key='expiry-is-not-reconciliation')
    assert ledger.evidence(reservation.approval_id)['state']=='consumed'
    assert not delivery.requests


def test_expired_never_consumed_legacy_reservation_proves_no_effect(tmp_path):
    env=setup(tmp_path);reservation=legacy_reservation(env)
    later=NOW+timedelta(minutes=6)
    ledger=replace(env.execution_ledger,clock=lambda:later)
    env.handler.plan_runner.execution_ledger=ledger
    delivery,issuer=attach(env,clock=lambda:later)
    result=submit(issuer)
    assert result['delivered'] and len(delivery.requests)==1
    assert ledger.evidence(reservation.approval_id)['state']=='reserved' and not env.provider.calls


def test_successful_legacy_operation_needs_explicit_new_provenance(tmp_path):
    env=setup(tmp_path);reservation=legacy_reservation(env,state='succeeded')
    delivery,issuer=attach(env)
    with pytest.raises(PermissionError,match='LEGACY_TERMINAL_RENEWAL_REQUIRED'):
        submit(issuer)
    fresh=submit(issuer,key='deliberate-new-operation')
    assert fresh['delivered'] and len(delivery.requests)==1 and not env.provider.calls
    assert env.execution_ledger.evidence(reservation.approval_id)['state']=='succeeded'


def test_existing_unindexed_canonical_plan_is_adopted_before_new_intake(tmp_path):
    env=setup(tmp_path);delivery,issuer=attach(env)
    old=issuer.submit_plan(requests=(request(),),identity=identity(),
        title='Exact ordinary request',summary='One bounded controlled action',production=False)
    assert submit(issuer)['approval_id']==old['approval_id']
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='new-key-cannot-hide-old-card')
    assert len(delivery.requests)==1 and not env.provider.calls
    decide(env,old);env.handler.plan_runner.process(old['approval_id'])
    renewed=submit(issuer,key='deliberate-followup')
    assert renewed['approval_id']!=old['approval_id'] and len(delivery.requests)==2
    assert len(env.provider.calls)==1


def test_expired_unpublished_reservation_can_only_renew_explicitly_after_original_deadline(tmp_path,monkeypatch):
    env=setup(tmp_path);delivery,issuer=attach(env)
    def stop(*args,**kwargs):raise SystemExit('synthetic stop before publication')
    monkeypatch.setattr(env.handler.requests,'store',stop)
    with pytest.raises(SystemExit):submit(issuer,key='original')
    env.handler=rebuild(env,tmp_path)
    too_soon=NOW+timedelta(minutes=6)
    _,early=attach(env,clock=lambda:too_soon)
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        early.submit_plan(requests=(request(),),identity=identity(),title='Exact ordinary request',
            summary='One bounded controlled action',production=False,reuse_intent=True,
            request_key='shorter-ttl-does-not-shorten-old-deadline',ttl_seconds=60)
    later=NOW+timedelta(minutes=31)
    new_delivery,late=attach(env,clock=lambda:later)
    assert submit(late,key='original')['status']=='blocked'
    renewed=submit(late,key='explicit-renewal')
    assert renewed['delivered'] and len(new_delivery.requests)==1
    assert submit(late,key='original')['status']=='blocked'
    assert not env.provider.calls and not delivery.requests


def test_unpublished_orphan_with_any_child_claim_remains_held(tmp_path,monkeypatch):
    env=setup(tmp_path);_,issuer=attach(env)
    def stop(*args,**kwargs):raise SystemExit('synthetic stop before publication')
    monkeypatch.setattr(env.handler.requests,'store',stop)
    with pytest.raises(SystemExit):submit(issuer,key='original')
    original=submit(issuer,key='original')
    parent=original['approval_id'];raw=request()
    env.execution_ledger.reserve_approved_plan_step(approval_id='planstep-'+'a'*64,
        parent_approval_id=parent,plan_fingerprint='b'*64,request=raw,
        expires_at=NOW+timedelta(minutes=30))
    env.handler=rebuild(env,tmp_path)
    delivery,late=attach(env,clock=lambda:NOW+timedelta(hours=1))
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(late,key='cannot-ignore-child-claim')
    assert not delivery.requests and not env.provider.calls


def test_stale_original_creator_cannot_send_after_retained_deadline(tmp_path,monkeypatch):
    env=setup(tmp_path);current=[NOW]
    delivery,issuer=attach(env,clock=lambda:current[0])
    store=env.handler.requests.store
    def pause_after_publication(*args,**kwargs):
        store(*args,**kwargs)
        current[0]=NOW+timedelta(minutes=31)
    monkeypatch.setattr(env.handler.requests,'store',pause_after_publication)
    expired=submit(issuer,key='original')
    assert expired['status']=='expired' and not delivery.requests
    assert env.handler.service.teams_flow.approval_service.repository.get(expired['approval_id']) is None
    renewed=submit(issuer,key='renewed-after-no-effect')
    assert renewed['delivered'] and len(delivery.requests)==1 and not env.provider.calls
    assert submit(issuer,key='original')['approval_id']==expired['approval_id']
    assert len(delivery.requests)==1


@pytest.mark.parametrize('old_target,new_target',[(True,1),(1,1.0)])
def test_preexisting_plan_adoption_preserves_canonical_json_type_identity(tmp_path,old_target,new_target):
    env=setup(tmp_path);delivery,issuer=attach(env)
    old=issuer.submit_plan(requests=(request(target=old_target),),identity=identity(),
        title='Prior typed action',summary='Existing retained action',production=False)
    different=submit(issuer,target=new_target)
    assert different['approval_id']!=old['approval_id'] and different['delivered']
    assert len(delivery.requests)==2 and not env.provider.calls


@pytest.mark.parametrize('change',['capability_version','policy','presentation'])
def test_unindexed_predecessor_cannot_be_adopted_as_a_changed_review(tmp_path,change):
    import json
    env=setup(tmp_path);delivery,issuer=attach(env)
    old=issuer.submit_plan(requests=(request(),),identity=identity(),
        title='Exact ordinary request',summary='One bounded controlled action',production=False)
    if change=='capability_version':
        class UpdatedCapabilities(RegisteredCapabilities):
            def get_current(self,**kw):
                cap=super().get_current(**kw);cap.version='2.0';return cap
        issuer=replace(issuer,capabilities=UpdatedCapabilities())
    elif change=='policy':
        document=json.loads(env.policy.read_text())
        document['organizations']['org']['max_ttl_seconds']=3600
        env.policy.write_text(json.dumps(document))
    else:
        with pytest.raises(PermissionError,match='REVIEW_CHANGED_RENEWAL_REQUIRED'):
            issuer.submit_plan(requests=(request(),),identity=identity(),title='Changed current review',
                summary='One bounded controlled action',production=False,reuse_intent=True)
        assert len(delivery.requests)==1
        return
    with pytest.raises(PermissionError,match='REVIEW_CHANGED_RENEWAL_REQUIRED'):
        submit(issuer)
    with pytest.raises(PermissionError,match='PRIOR_OUTCOME_NOT_TERMINAL'):
        submit(issuer,key='changed-review-cannot-replace-pending')
    assert len(delivery.requests)==1 and not env.provider.calls
