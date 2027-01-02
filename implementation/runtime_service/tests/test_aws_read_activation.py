"""Offline exact admission/retained-grant regressions; no network or credentials."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import json

import pytest

from connectors.aws import roles_anywhere_read as w
from connectors.aws.credential_binding import AwsCredentialBinding, AwsRoleBinding
from kernel.capabilities import CapabilityRegistryService, InMemoryCapabilityRegistry
from kernel.execution_providers import ExecutionProviderRegistryService, InMemoryExecutionProviderRegistry
from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget, ExecutionPolicyEngine, CostEstimator, InMemoryPricingRegistry
from kernel.identity_authority import (
    IdentityAuthorityService, SQLiteIdentityAuthorityStore, SQLiteIdentityRepository,
    SQLiteAuthorityGrantRepository, SQLiteApprovalRepository, IdentityRecord,
    AuthorityRequest, AuthorityGrant, AuthorityOutcome, PermissionMode, ExecutionContextValidator,
)
from kernel.resolution import GovernedCapabilityResolutionEngine
from orchestrator.authority import JKD001OrchestrationContextEnforcer
from orchestrator.contracts import OrchestrationMode, OrchestrationRequest, OrchestrationStatus
from orchestrator.invokers import CapabilityInvokerRegistry
from orchestrator.service import CentralOrchestrator
from jason_runtime import aws_read_activation as a

NAME = 'aws.ec2.instances.list'
ACCOUNT = '123456789012'
PRINCIPAL = 'svc-synthetic'
CLIENT = 'client-synthetic'
POLICY = 'synthetic-aws-profile'
REGION = 'us-east-1'


def profile():
    return w.WorkerReadProfile(True,
        AwsCredentialBinding(ACCOUNT, None, AwsRoleBinding(w.LOGICAL_SECRET,
            f'arn:aws:iam::{ACCOUNT}:role/SyntheticRead', session_name_prefix='7b')),
        f'arn:aws:rolesanywhere:{REGION}:{ACCOUNT}:trust-anchor/11111111-1111-1111-1111-111111111111',
        f'arn:aws:rolesanywhere:{REGION}:{ACCOUNT}:profile/22222222-2222-2222-2222-222222222222',
        REGION, '7b', 'a'*64, 'b'*64, CLIENT, POLICY,
        frozenset({NAME}), frozenset({REGION}))


def admission(p=None):
    p = p or profile()
    return a.AwsReadAdmission(p,p.digest,'aot',Path('/synthetic/role-id'),Path('/synthetic/secret-id'))


class Audit:
    def append(self, *args): pass


@pytest.fixture
def setup(tmp_path, request):
    capability = getattr(request, "param", NAME)
    store=SQLiteIdentityAuthorityStore(tmp_path/'authority.db')
    store.put_identity(IdentityRecord(PRINCIPAL,'service','aot'))
    grant=AuthorityGrant('g',PRINCIPAL,capability,'aot',CLIENT,PermissionMode.OBSERVE)
    store.put_grant(grant)
    authority=IdentityAuthorityService(identities=SQLiteIdentityRepository(store),
        grants=SQLiteAuthorityGrantRepository(store),approvals=SQLiteApprovalRepository(store),contexts=store)
    decision=authority.evaluate(AuthorityRequest('r','corr',PRINCIPAL,'aot',CLIENT,capability,
        PermissionMode.OBSERVE,'synthetic-verified'))
    assert decision.outcome is AuthorityOutcome.ALLOWED
    request=OrchestrationRequest(execution_id='exec',correlation_id='corr',principal_id=PRINCIPAL,
        organization_id='aot',client_id=CLIENT,capability_name=capability,capability_version='1.0',
        requested_mode='deterministic',orchestration_mode=OrchestrationMode.EXECUTE,
        authority_allowed=True,approval_present=False,risk='low',
        data_handling=DataHandlingPolicy('internal',False),budget=ExecutionBudget(Decimal(0)),
        arguments={'region':REGION},region=REGION,policy_ids=(POLICY,),requester_kind='service',
        authority_context_id=decision.execution_context.context_id)
    caps=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    providers=ExecutionProviderRegistryService(registry=InMemoryExecutionProviderRegistry())
    invokers=CapabilityInvokerRegistry()
    yield store,grant,request,caps,providers,invokers
    store.close()


def register(setup, admitted=None, maintenance='all'):
    store,_,_,caps,providers,invokers=setup
    return a.register_aws_read_runtime(admission=admitted,maintenance_profile=maintenance,
        capabilities=caps,providers=providers,invokers=invokers,authority_store=store,
        now=datetime.now(timezone.utc),openbao_url='http://synthetic-openbao.invalid')


def orchestrator(setup):
    store,_,_,caps,providers,invokers=setup
    return CentralOrchestrator(resolution=GovernedCapabilityResolutionEngine(capabilities=caps,providers=providers,
        policy=ExecutionPolicyEngine(cost_estimator=CostEstimator(InMemoryPricingRegistry()))),
        invoker=invokers,audit=Audit(),authority_context=JKD001OrchestrationContextEnforcer(ExecutionContextValidator(store)),
        require_authority_context=True)


def test_default_absent_and_no_env_bypass(setup,monkeypatch):
    monkeypatch.setenv('JASON_AWS_READ_ENABLED','true')
    monkeypatch.setattr(a,'_resolver',lambda *args:pytest.fail('resolver constructed without admission'))
    assert not register(setup)
    assert not setup[3].list_all() and not setup[4].list_all() and not setup[5].registered_capabilities()
    assert not register(setup,admission(replace(profile(),enabled=False)))
    with pytest.raises(PermissionError): register(setup,admission(),maintenance='ticket_worker')


def test_wrong_profile_digest_denied_before_registration(setup):
    with pytest.raises(PermissionError):register(setup,replace(admission(),expected_profile_sha256='f'*64))
    assert not setup[3].list_all() and not setup[4].list_all()


def test_exact_registration_metadata_and_resolver(setup):
    assert register(setup,admission())
    cap=setup[3].get(capability_name=NAME,version='1.0')
    provider=setup[4].get(a.PROVIDER)
    assert cap.metadata['provider_neutral']=='false' and cap.maximum_attempts==1
    assert provider.capabilities=={NAME} and provider.limits.maximum_execution_seconds==60
    assert setup[5].registered_capabilities()==(NAME,)
    assert all('invoice' not in name for name in setup[5].registered_capabilities())
    resolver=setup[5].snapshot()[NAME].secrets
    assert resolver._mappings=={w.LOGICAL_SECRET:a.SECRET_PATH}
    assert resolver._allowed_fields=={w.LOGICAL_SECRET:w.SECRET_FIELDS}


def fake_chain(setup,monkeypatch,when=None,invoice_response=None):
    store,_,_,*_=setup; calls=[]
    def revoke_at(stage):
        calls.append(stage)
        if stage==when:store.revoke_grant('g')
    def resolve(self,*args):revoke_at('resolve');return {}
    monkeypatch.setattr(a.OpenBaoSecretResolver,'resolve',resolve)
    monkeypatch.setattr(w,'_worker_pem',lambda *args:(b'cert',b'key'))
    def helper(*args):revoke_at('helper');return json.dumps({'Version':1,'AccessKeyId':'ASIA'+'A'*16,
          'SecretAccessKey':'A'*40,'SessionToken':'T'*100,
          'Expiration':(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()}).encode()
    monkeypatch.setattr(w,'_credential_process',helper)
    class Client:
        def get_caller_identity(self):revoke_at('sts');return {'Account':ACCOUNT,'Arn':f'arn:aws:sts::{ACCOUNT}:assumed-role/SyntheticRead/7b'}
        def list_invoice_summaries(self, **kwargs):
            revoke_at("invoice")
            calls.append(kwargs)
            return invoice_response
        def describe_instances(self):revoke_at('ec2');return {'Reservations':[]}
        def close(self): pass
    monkeypatch.setattr(w,'_sdk_client',lambda *args:Client())
    return calls


def test_actual_orchestrator_complete_and_retained_grant(setup,monkeypatch):
    calls=fake_chain(setup,monkeypatch)
    assert register(setup,admission())
    result=orchestrator(setup).execute(setup[2])
    assert result.status is OrchestrationStatus.SUCCEEDED,(result.reason_codes,result.error_code)
    assert calls==['resolve','helper','sts','ec2'] and result.output['records']==()


@pytest.mark.parametrize('when,expected',[(None,[]),('resolve',['resolve']),('helper',['resolve','helper']),
    ('sts',['resolve','helper','sts']),('ec2',['resolve','helper','sts','ec2'])])
def test_actual_orchestrator_current_grant_revocation(setup,monkeypatch,when,expected):
    store,_,request,*_=setup
    calls=fake_chain(setup,monkeypatch,when)
    assert register(setup,admission())
    if when is None:store.revoke_grant('g')
    result=orchestrator(setup).execute(request)
    assert result.status is not OrchestrationStatus.SUCCEEDED and not result.output
    assert calls==expected


@pytest.mark.parametrize('field,value',[('status','revoked'),('permission',PermissionMode.EXECUTE),
    ('subject_id','foreign-subject'),('client_id','foreign-client'),('organization_id','foreign-org'),
    ('capability','aws.*'),('approval_required',True)])
def test_current_grant_exact_not_broadened(setup,field,value):
    store,grant,request,*_=setup
    store.put_grant(replace(grant,**{field:value}))
    with pytest.raises(PermissionError):a._current_authority(store,request)


def test_context_revoked_or_expired(setup):
    store,_,request,*_=setup
    check=a._current_authority(store,request)
    store.revoke_context(request.authority_context_id,revoked_at=datetime.now(timezone.utc),reason='synthetic')
    with pytest.raises(PermissionError):check()


@pytest.mark.parametrize('field,value',[('client_id','foreign-client'),('organization_id','foreign-org'),
    ('policy_ids',('foreign-policy',)),('arguments',{'region':'us-west-2'}),
    ('region','us-west-2'),('arguments',{'region':REGION,'action':'DeleteVolume'})])
def test_exact_scope_invalid_no_credential(setup,monkeypatch,field,value):
    calls=fake_chain(setup,monkeypatch)
    assert register(setup,admission())
    result=orchestrator(setup).execute(replace(setup[2],**{field:value}))
    assert result.status is not OrchestrationStatus.SUCCEEDED and not result.output and calls==[]


def test_current_grant_expired_missing_inactive_and_changed_context(setup):
    store,grant,request,*_=setup
    check=a._current_authority(store,request)
    store.put_grant(replace(grant,effective_until=datetime.now(timezone.utc)-timedelta(seconds=1)))
    with pytest.raises(PermissionError):check()
    store.put_grant(grant)
    store.put_identity(IdentityRecord(PRINCIPAL,'service','aot','disabled'))
    with pytest.raises(PermissionError):check()
    store.put_identity(IdentityRecord(PRINCIPAL,'service','aot'))
    store.connection.execute('DELETE FROM authority_grants WHERE grant_id=?',('g',));store.connection.commit()
    with pytest.raises(PermissionError):check()
    store.put_grant(grant)
    ctx=store.get_context(request.authority_context_id)
    store.put_context(replace(ctx,expires_at=ctx.expires_at+timedelta(seconds=1)))
    with pytest.raises(PermissionError):check()


def test_composition_default_and_ticket_core_deny(tmp_path,monkeypatch):
    from jason_runtime.composition import build_runtime_application
    from test_composition import _settings
    settings=_settings(tmp_path)
    monkeypatch.setenv('JASON_AWS_READ_ENABLED','true')
    monkeypatch.setattr(a,'_resolver',lambda *a:pytest.fail('default resolver startup'))
    application=build_runtime_application(settings)
    assert not any(c.capability_name in w.CAPABILITIES for c in application.capabilities.list_all())
    with pytest.raises(PermissionError,match='protected Ticket Core'):
        build_runtime_application(settings,maintenance_profile='ticket_worker',aws_read_admission=admission())


@pytest.mark.parametrize('field,value',[('issued_at',datetime.now(timezone.utc)+timedelta(minutes=1)),
                                       ('outcome',AuthorityOutcome.ALLOWED_LIMITED)])
def test_future_or_limited_context_denied_before_credentials(setup,monkeypatch,field,value):
    store,_,request,*_=setup
    calls=fake_chain(setup,monkeypatch)
    assert register(setup,admission())
    ctx=store.get_context(request.authority_context_id)
    store.put_context(replace(ctx,**{field:value}))
    result=orchestrator(setup).execute(request)
    assert result.status is not OrchestrationStatus.SUCCEEDED and not result.output and calls==[]


def billing_profile():
    return replace(profile(), capabilities=frozenset({w.INVOICE_SUMMARY}), invoice_period=(2025, 7))


def test_invoice_profile_is_dedicated_and_pinned():
    p = billing_profile()
    assert p.digest != replace(p, invoice_period=(2025, 8)).digest
    assert p.operations == {(w.AwsService.INVOICING, "ListInvoiceSummaries")}
    for changes in (dict(invoice_period=None), dict(invoice_period=(2025, True)),
                    dict(capabilities=frozenset({NAME, w.INVOICE_SUMMARY})),
                    dict(capabilities=frozenset({NAME})),
                    dict(allowed_regions=frozenset({REGION, 'us-west-2'}))):
        with pytest.raises(w.RolesAnywhereDenied):
            replace(p, **changes).validate()


@pytest.mark.parametrize("setup", [w.INVOICE_SUMMARY], indirect=True)
@pytest.mark.parametrize("case", ["complete", "empty", "different_month", "wrong_account",
                                  "consolidated", "pagination", "revoked", "future", "extra"])
def test_invoice_observe(setup, monkeypatch, case):
    p = billing_profile()
    args = dict(region=REGION, year=2025, month=7)
    period = {"Year": 2025, "Month": 7}
    row = dict(AccountId=ACCOUNT, ReceiverRole="BUYER", InvoiceId="PRIVATE",
               InvoiceType="INVOICE", BillingPeriod=period, BillSourceAccounts=[ACCOUNT],
               BillSourceAccountsTotalCount=1, InvoicePDF="never-release")
    response = {"InvoiceSummaries": [] if case == "empty" else [row]}
    if case == "different_month":
        args["month"] = 8
    if case == "wrong_account":
        row["AccountId"] = "999999999999"
    if case == "consolidated":
        row["BillSourceAccountsTotalCount"] = 2
    if case == "pagination":
        response["NextToken"] = "more"
    if case == "future":
        p = replace(p, invoice_period=(9999, 7))
        args["year"] = 9999
    if case == "extra":
        args["account_id"] = ACCOUNT
    calls = fake_chain(setup, monkeypatch, "invoice" if case == "revoked" else None, response)
    assert register(setup, admission(p))
    result = orchestrator(setup).execute(replace(setup[2], arguments=args))
    if case in ("complete", "empty"):
        assert result.status is OrchestrationStatus.SUCCEEDED, (result.reason_codes, result.error_code)
        assert result.output == dict(year=2025, month=7, summary_count=int(case == "complete"))
    else:
        assert result.status is not OrchestrationStatus.SUCCEEDED and not result.output
    if case in ("different_month", "future", "extra"):
        assert not calls
    else:
        assert calls == ["resolve", "helper", "sts", "invoice", {
            "Selector": {"ResourceType": "ACCOUNT_ID", "Value": ACCOUNT},
            "Filter": {"BillingPeriod": period, "ReceiverRole": "BUYER"}}]
