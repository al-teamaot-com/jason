"""Real issuer -> authenticated callback -> persisted worker; no live provider writes."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
import json

import pytest

from kernel.capabilities import CapabilityLifecycle,CapabilityRisk
from orchestrator.teams_conversation_flow import BoundConversationPrincipal, ConversationIntent, TeamsConversationPrincipalEvidence, ConversationGuidanceRequiredError
from orchestrator.teams_request_factory import GovernedTeamsOrchestrationRequestFactory, ConversationAuthorityError
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile
from jason_runtime.universal_plan_issuance import UniversalPlanIssuer,ExistingTeamsApprovalDelivery
from test_universal_teams_approval_runtime import setup,NOW,click,signed,seed,grant_verification_step


class RegisteredCapabilities:
    def get_current(self,*,capability_name,allow_pilot):
        return SimpleNamespace(capability_name=capability_name,version='1.0',
            lifecycle_status=CapabilityLifecycle.ACTIVE,risk_level=CapabilityRisk.LOW,
            permitted_execution_modes=frozenset({'deterministic'}),idempotency_key_required=True,metadata={})


class Delivery:
    def __init__(self): self.requests=[]
    def deliver(self,request):
        from orchestrator.approval_delivery import ApprovalDeliveryReceipt
        self.requests.append(request)
        return ApprovalDeliveryReceipt('microsoft_teams','message-1,message-2',NOW)


def identity():
    return TeamsConversationPrincipalEvidence('tenant','object-requester-a','botframework-authenticated',
                                              'requester-conversation','requester-message')


def with_issuer(env):
    delivery=Delivery()
    issuer=UniversalPlanIssuer(env.handler,UniversalApprovalPolicyFile(env.policy),
        env.handler.service.teams_flow.resume_bridge.authority,RegisteredCapabilities(),env.bindings,delivery,
        clock=lambda:NOW,approval_id_factory=lambda:'planapproval-issued')
    env.handler=replace(env.handler,issuer=issuer)
    return delivery,issuer


def test_normal_factory_sends_real_approval_and_never_executes_before_click(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler,
        execution_id_factory=lambda:'normal-execution',clock=lambda:NOW)
    intent=ConversationIntent('synthetic.resource.read',{'resource_id':'controlled-test'})
    with pytest.raises(ConversationGuidanceRequiredError,match='universal_approval_requested') as caught:
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=intent,identity=identity(),correlation_id='normal-correlation')
    assert 'Approval sent' in caught.value.guidance_text
    assert len(delivery.requests)==1 and not env.provider.calls
    pending=delivery.requests[0]
    assert pending.authorized_approver_ids==('approver-a','approver-b')
    assert pending.expires_at==NOW+timedelta(minutes=30)
    plan=env.handler.proposals.require(pending.approval_id)
    assert plan.scope.expires_at==pending.expires_at
    assert env.handler.requests.require(pending.approval_id).capability_version=='1.0'
    assert env.handler.requests.require(pending.approval_id).data_handling.retention_allowed
    assert click(env,signed(env,plan))['status']=='completed'
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls)==1
    assert env.handler.requests.progress(pending.approval_id)['state']=='completed'


def test_requester_without_jkd_grant_cannot_trigger_delivery(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    with pytest.raises(ConversationAuthorityError):
        factory.build(principal=BoundConversationPrincipal('outsider','wrong-org','client'),
            intent=ConversationIntent('synthetic.resource.read'),identity=identity(),correlation_id='corr')
    assert not delivery.requests


def test_standing_authority_read_does_not_get_unnecessary_approval(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    evidence=replace(identity(),microsoft_object_id='object-approver-a')
    result=factory.build(principal=BoundConversationPrincipal('approver-a','org','client'),
        intent=ConversationIntent('synthetic.resource.read'),identity=evidence,correlation_id='corr')
    assert result.authority_allowed
    assert not delivery.requests and not env.provider.calls


def test_explicit_retention_policy_required_before_card_delivery(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    policy=json.loads(env.policy.read_text());policy['organizations']['org']['request_retention_allowed']=False
    env.policy.write_text(json.dumps(policy))
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    with pytest.raises(PermissionError,match='retention'):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read'),identity=identity(),correlation_id='corr')
    assert not delivery.requests


def test_embedded_secret_cannot_be_retained_or_sent_to_approver(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    with pytest.raises(ValueError,match='credential'):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read',{'password':'synthetic'}),identity=identity(),correlation_id='corr')
    assert not delivery.requests


def test_partial_delivery_is_not_reported_as_success(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    class Sender:
        def __init__(self,**kwargs): pass
        def send(self,request):return ('only-one-message',)
    channel=ExistingTeamsApprovalDelivery('http://synthetic-gateway',tmp_path/'no-token-needed',env.bindings,Sender,lambda:NOW)
    issuer=replace(issuer,delivery=channel)
    env.handler=replace(env.handler,issuer=issuer)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    with pytest.raises(RuntimeError,match='every selected recipient'):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read'),identity=identity(),correlation_id='corr')
    assert env.handler.requests.progress('planapproval-issued')['reason_code']=='approval_delivery_RuntimeError'
    assert not env.provider.calls


def test_actual_adaptive_card_actions_are_accepted_by_actual_gateway_parser(tmp_path):
    from pathlib import Path
    import subprocess
    from connectors.microsoft_graph.teams_approval_channel import render_approval_card
    from jason_runtime.playbook_autonomy_review import TeamsGatewayPlaybookApprovalSender
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(authority=issuer.authority,
        capabilities=RegisteredCapabilities(),approval_requester=env.handler)
    with pytest.raises(ConversationGuidanceRequiredError):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read'),identity=identity(),correlation_id='corr')
    card=TeamsGatewayPlaybookApprovalSender._adaptive_card(render_approval_card(delivery.requests[0]))
    values=[a['data'] for a in card['actions']]
    assert all(set(v)=={'approval_id','decision','card_challenge'} for v in values)
    root=Path(__file__).resolve().parents[3]
    module=(root/'infrastructure/jason-teams-gateway/approval-submit.mjs')
    # Python is installed under implementation/runtime_service/tests; resolve repository root.
    if not module.exists():
        root=root.parent;module=root/'infrastructure/jason-teams-gateway/approval-submit.mjs'
    script='import { parseApprovalSubmit } from '+json.dumps(module.as_uri())+'; let s=""; for await (const c of process.stdin) s+=c; const a=JSON.parse(s).map(parseApprovalSubmit); if(a.some(x=>x===null)) process.exit(7); console.log(JSON.stringify(a));'
    result=subprocess.run(['node','--input-type=module','-e',script],input=json.dumps(values),
        capture_output=True,text=True,timeout=10,check=True)
    parsed=json.loads(result.stdout)
    assert [v['decision'] for v in parsed]==['approve','deny','request_changes']
    assert all(set(v['selections']) == {'card_challenge'} for v in parsed)
    issued = delivery.requests[0]
    assert all(v['selections']['card_challenge'] ==
               issued.metadata['card_instance_challenge'] for v in parsed)



def test_real_universal_issuer_card_challenge_is_unique_and_bound_to_metadata(tmp_path):
    from connectors.microsoft_graph.teams_approval_channel import render_approval_card
    import hashlib
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),
        approval_requester=env.handler)
    with pytest.raises(ConversationGuidanceRequiredError):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read',{'resource_id':'controlled-test'}),
            identity=identity(),correlation_id='new-bound-card')
    issued=delivery.requests[0]
    challenge=issued.metadata['card_instance_challenge']
    assert len(challenge)==48 and all(c in '0123456789abcdef' for c in challenge)
    assert issued.metadata['card_instance_challenge_sha256']==hashlib.sha256(
        challenge.encode('ascii')).hexdigest()
    rendered=render_approval_card(issued)
    assert rendered.card_instance_challenge==challenge
    assert not env.provider.calls



@pytest.mark.parametrize('returned', [
    ('accepted:synthetic-1','provider-msg-2'),
    ('provider-msg-1','accepted:synthetic-2'),
    ('accepted:synthetic-1','accepted:synthetic-2'),
    ('provider-msg-1','provider-msg-1'),
    ('','provider-msg-2'),
    (None,'provider-msg-2'),
])
def test_unverified_gateway_receipt_never_claims_general_plan_delivery(tmp_path,returned):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    class Sender:
        def __init__(self,**kwargs):pass
        def send(self,request):return returned
    channel=ExistingTeamsApprovalDelivery('http://synthetic-gateway',
        tmp_path/'no-token-needed',env.bindings,Sender,lambda:NOW)
    issuer=replace(issuer,delivery=channel)
    env.handler=replace(env.handler,issuer=issuer)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),
        approval_requester=env.handler)
    with pytest.raises(RuntimeError,match='message ID is unverified'):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read'),identity=identity(),
            correlation_id='corr')
    progress=env.handler.requests.progress('planapproval-issued')
    assert progress['state']=='blocked'
    assert progress['reason_code']=='approval_delivery_RuntimeError'
    assert not env.provider.calls
    assert env.approvals.get('planapproval-issued') is None
    # Even if a real card surfaced despite an unknown send result and its
    # gateway callback is validly signed, do not grant execution from it.
    plan=env.handler.proposals.require('planapproval-issued')
    with pytest.raises(PermissionError,match='delivery remains unverified'):
        click(env,signed(env,plan))
    assert env.handler.requests.progress('planapproval-issued')['state']=='blocked'
    assert env.approvals.get('planapproval-issued') is None
    from orchestrator.approval_audit import ApprovalAuditEventType
    events=env.handler.service.teams_flow.audit.sink.list_for_approval(
        approval_id='planapproval-issued',organization_id='org')
    assert ApprovalAuditEventType.DELIVERY_RECORDED not in [e.event_type for e in events]
    assert ApprovalAuditEventType.PROCESSING_FAILED in [e.event_type for e in events]


def test_verified_provider_ids_preserve_general_plan_delivery(tmp_path):
    env=setup(tmp_path);delivery,issuer=with_issuer(env)
    class Sender:
        def __init__(self,**kwargs):pass
        def send(self,request):return ('provider-msg-1','provider-msg-2')
    channel=ExistingTeamsApprovalDelivery('http://synthetic-gateway',
        tmp_path/'no-token-needed',env.bindings,Sender,lambda:NOW)
    issuer=replace(issuer,delivery=channel)
    env.handler=replace(env.handler,issuer=issuer)
    factory=GovernedTeamsOrchestrationRequestFactory(
        authority=issuer.authority,capabilities=RegisteredCapabilities(),
        approval_requester=env.handler)
    with pytest.raises(ConversationGuidanceRequiredError,match='universal_approval_requested'):
        factory.build(principal=BoundConversationPrincipal('requester-a','org','client'),
            intent=ConversationIntent('synthetic.resource.read'),
            identity=identity(),correlation_id='verified-provider')
    from orchestrator.approval_audit import ApprovalAuditEventType
    events=env.handler.service.teams_flow.audit.sink.list_for_approval(
        approval_id='planapproval-issued',organization_id='org')
    assert ApprovalAuditEventType.DELIVERY_RECORDED in [e.event_type for e in events]
    assert env.handler.requests.progress('planapproval-issued')['state']=='awaiting_approval'


def selected_client_env(tmp_path, monkeypatch, *, bound_client=None, capability_changes=None):
    """Real registered IT Glue contract and durable approval path; simulated provider."""
    from decimal import Decimal
    from connectors.it_glue.governed_record_write import PROFILE_ENV, CRUD_PROFILE_VALUE
    from jason_runtime.it_glue_record_management import _definition
    from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime
    from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
    from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
    from kernel.identity_authority import AuthorityGrant, PermissionMode
    from orchestrator.contracts import OrchestrationMode, OrchestrationRequest

    monkeypatch.setenv(PROFILE_ENV, CRUD_PROFILE_VALUE)
    env=setup(tmp_path)
    binding=env.bindings.find(microsoft_tenant_id='tenant',microsoft_object_id='object-requester-a')
    env.bindings.put(replace(binding,client_id=bound_client))
    capability=replace(_definition(now=NOW,name='documentation.document.update'),
                       lifecycle_status=CapabilityLifecycle.ACTIVE)
    if capability_changes:
        capability=replace(capability,**capability_changes)
    registry=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    registry.register(capability)
    for actor in ('requester-a','approver-a','approver-b'):
        env.grants.put(AuthorityGrant('selected-'+actor,actor,capability.capability_name,
            'org','client',PermissionMode.EXECUTE,approval_required=actor=='requester-a'))
    env.policy.write_text(json.dumps({'schema_version':'2.0','policy_version':'selected-client-test',
        'enabled':True,'organizations':{'org':{
        'role_members':{'reviewer':['approver-a','approver-b']},
        'class_roles':{'owner':['reviewer']},'disabled_principals':[],
        'max_risk':1,'production_allowed':True,'request_retention_allowed':True,'max_ttl_seconds':1800,
        'routes':[{'id':'document-update','approval_classes':['owner'],'risk_levels':['medium'],
            'data_classifications':['internal'],'permission_modes':['execute'],
            'registry_metadata':{'resource_types':['documentation_document'],'operation':['update']},
            'requester_kinds':['human']}], 'service_requesters':{}}}}))
    env.policy.chmod(0o600)
    authority=env.handler.service.teams_flow.resume_bridge.authority
    handler=build_universal_teams_approval_runtime(mode='enforced',database_path=tmp_path/'plans.db',
        policy_path=env.policy,bindings=env.bindings,identities=env.identities,grants=env.grants,
        formal_approvals=env.approvals,authority=authority,
        authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({'registered-gateway'}),orchestrator=env.provider,
        governed_execution_ledger=env.execution_ledger,clock=lambda:NOW,capabilities=registry)
    delivery=Delivery()
    issuer=UniversalPlanIssuer(handler,handler.policy,authority,registry,env.bindings,delivery,
        clock=lambda:NOW,approval_id_factory=lambda:'planapproval-issued')
    env.handler=replace(handler,issuer=issuer)
    request=OrchestrationRequest('selected-execution','selected-correlation','requester-a','org',
        capability.capability_name,None,'deterministic',OrchestrationMode.EXECUTE,False,False,'medium',
        DataHandlingPolicy('internal',False),ExecutionBudget(Decimal('0')),
        arguments={'resource_id':101,'name':'Disposable updated document','request_id':'disposable-1'},
        client_id='client',permission_mode='execute')
    return env,delivery,issuer,request,registry


def issue_selected_client(issuer, *requests, evidence=None):
    return issuer.submit_plan(requests=requests,
        identity=evidence or replace(identity(),authentication_assurance='entra-oauth-bearer'),
        title='Review disposable document update',summary='One exact simulated document change.',
        production=True)


@pytest.mark.parametrize('bound_client', [None, 'client'])
def test_selected_client_reaches_real_issuer_signed_callback_and_worker(tmp_path,monkeypatch,bound_client):
    from kernel.identity_authority import AuthorityOutcome, AuthorityRequest, PermissionMode
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch,bound_client=bound_client)
    binding_before=env.bindings.find(microsoft_tenant_id='tenant',microsoft_object_id='object-requester-a')
    grants_before=env.grants.list_for_subject('requester-a')
    decision=issuer.authority.evaluate(AuthorityRequest(request.execution_id,request.correlation_id,
        request.principal_id,request.organization_id,request.client_id,request.capability_name,
        PermissionMode.EXECUTE,'entra-oauth-bearer'))
    assert decision.outcome is AuthorityOutcome.APPROVAL_REQUIRED
    assert issue_selected_client(issuer,request)['status']=='awaiting_approval'
    pending=delivery.requests[0]
    assert pending.client_id=='client' and not env.provider.calls
    proposal=env.handler.proposals.require(pending.approval_id)
    assert proposal.scope.allowed_clients==frozenset({'client'})
    assert env.handler.requests.require(pending.approval_id).client_id=='client'
    assert click(env,signed(env,proposal))['plan_status']=='queued'
    assert not env.provider.calls
    assert env.handler.plan_runner.tick()
    assert env.handler.requests.progress(pending.approval_id)['state']=='completed'
    assert len(env.provider.calls)==1
    executed=env.provider.calls[0]
    context=issuer.authority.contexts.get_context(executed.authority_context_id)
    assert executed.arguments==request.arguments and executed.client_id=='client'
    assert context.client_id=='client' and context.principal_id=='requester-a'
    assert context.authentication_assurance=='entra-oauth-bearer'
    assert env.bindings.find(microsoft_tenant_id='tenant',microsoft_object_id='object-requester-a')==binding_before
    assert env.grants.list_for_subject('requester-a')==grants_before


@pytest.mark.parametrize('capability_changes', [
    {'metadata':{}},
    {'metadata':{'client_context_selector':'organization_id'}},
    {'client_isolation_required':False},
])
def test_unscoped_client_selection_requires_trusted_registry_opt_in(tmp_path,monkeypatch,capability_changes):
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch,
        capability_changes=capability_changes)
    with pytest.raises(PermissionError,match='client binding'):
        issue_selected_client(issuer,request)
    assert not delivery.requests and not env.provider.calls


def test_client_bound_requester_cannot_select_another_granted_client(tmp_path,monkeypatch):
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch,bound_client='other-client')
    with pytest.raises(PermissionError,match='client binding'):
        issue_selected_client(issuer,request)
    assert not delivery.requests and not env.provider.calls


@pytest.mark.parametrize('client', ['', '*', '../client', ' client', 'c'*129, 81])
def test_unscoped_selection_requires_one_bounded_exact_client(tmp_path,monkeypatch,client):
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch)
    with pytest.raises(PermissionError,match='client binding'):
        issue_selected_client(issuer,replace(request,client_id=client))
    assert not delivery.requests and not env.provider.calls


@pytest.mark.parametrize('grant_changes', [
    {'client_id':None}, {'client_id':'other-client'}, {'permission':'observe'},
    {'capability':'documentation.document.read'}, {'status':'revoked'},
])
def test_selected_client_requires_exact_current_execute_grant(tmp_path,monkeypatch,grant_changes):
    from kernel.identity_authority import PermissionMode
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch)
    changes=dict(grant_changes)
    if 'permission' in changes:
        changes['permission']=PermissionMode(changes['permission'])
    env.grants.put(replace(env.grants.get('selected-requester-a'),**changes))
    with pytest.raises(PermissionError,match='authority'):
        issue_selected_client(issuer,request)
    assert not delivery.requests and not env.provider.calls


@pytest.mark.parametrize('phase', ['before_click', 'after_click'])
def test_selected_client_authority_is_rechecked_at_callback_and_execution(tmp_path,monkeypatch,phase):
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch)
    issue_selected_client(issuer,request)
    proposal=env.handler.proposals.require(delivery.requests[0].approval_id)
    if phase=='after_click':
        click(env,signed(env,proposal))
    env.grants.revoke('selected-requester-a')
    if phase=='before_click':
        with pytest.raises(PermissionError,match='execution authority'):
            click(env,signed(env,proposal))
    else:
        assert env.handler.plan_runner.tick()
        assert env.handler.requests.progress(proposal.approval_id)['state']=='blocked'
    assert not env.provider.calls


@pytest.mark.parametrize('change', ['disabled_binding','wrong_object','wrong_principal','disabled_identity','service_identity','service_request'])
def test_client_selection_keeps_current_authenticated_human_binding(tmp_path,monkeypatch,change):
    env,delivery,issuer,request,_=selected_client_env(tmp_path,monkeypatch)
    evidence=replace(identity(),authentication_assurance='entra-oauth-bearer')
    binding=env.bindings.find(microsoft_tenant_id='tenant',microsoft_object_id='object-requester-a')
    if change=='disabled_binding':
        env.bindings.put(replace(binding,status='disabled'))
    elif change=='wrong_object':
        evidence=replace(evidence,microsoft_object_id='unbound-object')
    elif change=='wrong_principal':
        request=replace(request,principal_id='requester-b')
    elif change in {'disabled_identity','service_identity'}:
        record=env.identities.get('requester-a')
        env.identities.put(replace(record,**({'status':'disabled'} if change=='disabled_identity' else {'identity_type':'service'})))
    else:
        request=replace(request,requester_kind='service')
    with pytest.raises(PermissionError,match='binding'):
        issue_selected_client(issuer,request,evidence=evidence)
    assert not delivery.requests and not env.provider.calls
