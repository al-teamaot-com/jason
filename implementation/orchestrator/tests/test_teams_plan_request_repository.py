from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sqlite3
import json
import pytest
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
from orchestrator.approval_plan_scope import ApprovedPlanScope
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
from orchestrator.teams_plan_grant_bridge import ServerOwnedPlanProposal
from orchestrator.teams_plan_request_repository import PlanRequestRepository, plan_fingerprint

NOW = datetime(2026, 10, 16, tzinfo=timezone.utc)


def fixture(tmp_path, *, retention=True):
    request = OrchestrationRequest('execution', 'correlation', 'requester', 'org', 'test.read', None,
        'observe', OrchestrationMode.EXECUTE, False, False, 'low',
        DataHandlingPolicy('internal', False, retention_allowed=retention), ExecutionBudget(Decimal('0')),
        arguments={'resource_id':'known-test-device'}, client_id='client')
    scope = ApprovedPlanScope('plan', 'org', 'policy-v1', frozenset({'test.read'}),
        frozenset({'client'}), 0, False, NOW+timedelta(minutes=30))
    repo = PlanRequestRepository(tmp_path/'plans.db', current_policy_digest='policy-v1')
    return repo, request, scope


def proposal(request, scope):
    return ServerOwnedPlanProposal('planapproval-test', 'org', 'client', 'requester', 'test.read',
                                   plan_fingerprint((request,), scope), scope)


def test_request_roundtrip_binds_material_and_discards_old_execution_context(tmp_path):
    repo, request, scope = fixture(tmp_path)
    request = replace(request, authority_allowed=True, authority_context_id='expired-context', approval_present=True)
    plan = proposal(request, scope)
    repo.store(plan, (request,), now=NOW)
    restored = repo.require(plan.approval_id)
    assert restored.arguments == request.arguments
    assert restored.budget == request.budget
    assert restored.authority_context_id is None and restored.authority_allowed is False
    assert restored.approval_present is False
    repo.verify_proposal(plan)


def test_retention_without_explicit_policy_rejected(tmp_path):
    repo, request, scope = fixture(tmp_path, retention=False)
    with pytest.raises(PermissionError, match='retention'):
        proposal(request, scope)


@pytest.mark.parametrize('arguments', [ {'password':'not-a-real-password'}, {'nested':{'access_token':'secret'}}, {'header':'Bearer not-a-real-token'} ])
def test_credential_bearing_material_never_persisted(tmp_path, arguments):
    repo, request, scope = fixture(tmp_path)
    with pytest.raises(ValueError, match='credential'):
        proposal(replace(request, arguments=arguments), scope)


def test_tampered_target_and_policy_drift_rejected(tmp_path):
    repo, request, scope = fixture(tmp_path)
    plan = proposal(request, scope)
    repo.store(plan, (request,), now=NOW)
    with sqlite3.connect(repo.path) as db:
        payload = json.loads(db.execute('SELECT material_json FROM universal_plan_requests').fetchone()[0])
        payload['requests'][0]['arguments']['resource_id'] = 'different-device'
        db.execute('UPDATE universal_plan_requests SET material_json=?', (json.dumps(payload),))
    with pytest.raises(PermissionError, match='changed'):
        repo.verify_proposal(plan)
    changed = PlanRequestRepository(repo.path, current_policy_digest='policy-v2')
    with pytest.raises(PermissionError, match='policy'):
        changed.require(plan.approval_id)


def test_plan_cannot_smuggle_extra_capabilities(tmp_path):
    repo, request, scope = fixture(tmp_path)
    scope = replace(scope, allowed_capabilities=frozenset({'test.read','production.release'}))
    plan = proposal(request, scope)
    with pytest.raises(PermissionError, match='exactly'):
        repo.store(plan, (request,), now=NOW)


def test_multi_step_manifest_has_one_bound_fingerprint(tmp_path):
    repo, request, scope = fixture(tmp_path)
    second = replace(request, execution_id='execution-verify', capability_name='test.verify')
    scope = replace(scope, allowed_capabilities=frozenset({'test.read','test.verify'}))
    plan = replace(proposal(request, scope), plan_fingerprint=plan_fingerprint((request,second), scope))
    repo.store(plan,(request,second),now=NOW)
    assert len(repo.steps(plan.approval_id)) == 2
    repo.verify_proposal(plan)
    with pytest.raises(sqlite3.IntegrityError):
        repo.store(plan,(request,second),now=NOW)


def test_policy_is_refreshed_after_runtime_construction(tmp_path):
    repo, request, scope = fixture(tmp_path)
    policy = ['policy-v1']
    repo = PlanRequestRepository(repo.path,current_policy_digest=lambda:policy[0])
    plan = proposal(request,scope)
    repo.store(plan,(request,),now=NOW)
    policy[0] = 'policy-v2'
    with pytest.raises(PermissionError,match='policy'):
        repo.verify_proposal(plan)


@pytest.mark.parametrize('state,reason', [
    ('running', None), ('completed', None), ('denied', 'denied'),
    ('indeterminate', 'step_execution_OSError'),
    ('blocked', 'step_reauthorization_PermissionError'),
    ('blocked', None),
])
def test_late_approval_acknowledgement_preserves_execution_progress(tmp_path, state, reason):
    repo, _, _ = fixture(tmp_path)
    repo.record_progress('approval', state=state, now=NOW, completed_steps=1,
                         current_execution_id='execution', reason_code=reason)
    before = repo.progress('approval')
    repo.record_progress('approval', state='approved', now=NOW+timedelta(seconds=2))
    assert repo.progress('approval') == before


@pytest.mark.parametrize('prior_state', ['awaiting_approval', 'approved'])
def test_pending_approval_can_still_enter_execution_queue(tmp_path, prior_state):
    repo, _, _ = fixture(tmp_path)
    repo.record_progress('approval', state=prior_state, now=NOW)
    repo.record_progress('approval', state='approved', now=NOW+timedelta(seconds=1))
    assert repo.progress('approval')['state'] == 'approved'


def test_authenticated_approval_can_resume_after_partial_delivery_failure(tmp_path):
    repo, _, _ = fixture(tmp_path)
    repo.record_progress('approval', state='blocked', now=NOW,
                         reason_code='approval_delivery_RuntimeError')
    repo.record_progress('approval', state='approved', now=NOW+timedelta(seconds=1))
    assert repo.progress('approval')['state'] == 'approved'


def original_first_trust_revocation_case(tmp_path):
    """A disposable original signed-plan state; no real Root authority."""
    repo, request, scope = fixture(tmp_path)
    name='release.approval.maintenance.refresh'
    request=replace(request,capability_name=name,client_id=None,
                    arguments={'component_id':'approval-infrastructure',
                               'action_id':'ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR',
                               'scope_schema_id':'initial-independent-anchor-admission-v1',
                               'scope_sha256':'f'*64})
    scope=replace(scope,allowed_capabilities=frozenset({name}),
                  allowed_clients=frozenset(),production_allowed=True)
    aid='planapproval-objective-'+'a'*32
    plan=ServerOwnedPlanProposal(aid,'org',None,'requester',name,
                                 plan_fingerprint((request,),scope),scope)
    repo.store(plan,(request,),now=NOW)
    with sqlite3.connect(repo.path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS approval_decision_receipts '
                   '(approval_id TEXT PRIMARY KEY)')
    repo.objective_submission(approval_id=aid,template_id='approval-infrastructure',
                              now=NOW,prefix='planapproval-objective-',maximum_active=2,
                              ttl_seconds=1800)
    repo.record_progress(aid,state='indeterminate',now=NOW+timedelta(minutes=1),
                         reason_code='native_verified_receipt_pending')
    with sqlite3.connect(repo.path) as db:
        db.execute('INSERT INTO approval_decision_receipts VALUES (?)',(aid,))
    status=dict(approval_id=aid,plan_fingerprint=plan.plan_fingerprint,
                completed_steps=0,total_steps=1,state='revoked',
                verified_revocation_sha256='5'*64)
    return repo,plan,status


def test_native_root_terminal_releases_one_exact_original_slot_without_false_deny(tmp_path):
    repo,plan,status=original_first_trust_revocation_case(tmp_path)
    now=NOW+timedelta(hours=2)
    before=repo.objective_submission_ids(prefix='planapproval-objective-',now=now,ttl_seconds=1800)
    assert before==(plan.approval_id,)
    proof=repo.reconcile_original_root_revocation(plan.approval_id,native_status=status,now=now)
    assert proof['state']=='revoked' and proof['root_revocation_sha256']=='5'*64
    assert proof['reason_code']=='native_root_verified_unclaimed_revocation'
    assert repo.objective_submission_ids(prefix='planapproval-objective-',now=now,ttl_seconds=1800)==()
    assert repo.reconcile_original_root_revocation(plan.approval_id,native_status=status,now=now)==proof
    # A late acknowledgement or failed continuation cannot resurrect authority.
    for later in ('approved','blocked','indeterminate'):
        repo.record_progress(plan.approval_id,state=later,now=now+timedelta(seconds=1))
        assert repo.progress(plan.approval_id)==proof
    assert repo.candidate_ids(include_indeterminate=True)==()


@pytest.mark.parametrize('fault',[
    'wrong_id','wrong_fingerprint','wrong_status','wrong_proof','claimed_count',
    'wrong_step_count','future_time','missing_decision','existing_step_result',
    'changed_original_action','original_not_indeterminate',
])
def test_root_terminal_canonical_readback_rejects_unsupported_or_changed_evidence(tmp_path,fault):
    repo,plan,status=original_first_trust_revocation_case(tmp_path)
    now=NOW+timedelta(hours=2)
    if fault=='wrong_id':status['approval_id']='planapproval-objective-'+'b'*32
    elif fault=='wrong_fingerprint':status['plan_fingerprint']='b'*64
    elif fault=='wrong_status':status['state']='awaiting_step'
    elif fault=='wrong_proof':status['verified_revocation_sha256']='not-digest'
    elif fault=='claimed_count':status['completed_steps']=1
    elif fault=='wrong_step_count':status['total_steps']=2
    elif fault=='future_time':now=NOW
    elif fault=='missing_decision':
        with sqlite3.connect(repo.path) as db:
            db.execute('DELETE FROM approval_decision_receipts WHERE approval_id=?',(plan.approval_id,))
    elif fault=='existing_step_result':
        with sqlite3.connect(repo.path) as db:
            db.execute('INSERT INTO universal_plan_step_results VALUES (?,?,?)',
                       (plan.approval_id,'execution','{}'))
    elif fault=='changed_original_action':
        with sqlite3.connect(repo.path) as db:
            material=json.loads(db.execute('SELECT material_json FROM universal_plan_requests '
                        'WHERE approval_id=?',(plan.approval_id,)).fetchone()[0])
            material['requests'][0]['arguments']['action_id']='OTHER-ACTION'
            db.execute('UPDATE universal_plan_requests SET material_json=? WHERE approval_id=?',
                       (json.dumps(material),plan.approval_id))
    elif fault=='original_not_indeterminate':
        repo.record_progress(plan.approval_id,state='completed',now=NOW+timedelta(seconds=2))
    with pytest.raises(PermissionError):
        repo.reconcile_original_root_revocation(plan.approval_id,native_status=status,now=now)
    assert repo.progress(plan.approval_id)['state']!='revoked'
