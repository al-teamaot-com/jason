"""Exercise the real durable shared engine with a previously unseen registration.

Only the final provider boundary is substituted. These tests prove configuration
and policy behavior, not real customer actions or live deployment.
"""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import json

import pytest

from autonomous_remediation.autonomous_principal import AutonomousPrincipal
from kernel.capabilities import (CapabilityApproval, CapabilityLifecycle, CapabilityRisk,
    CapabilityRegistryService, InMemoryCapabilityRegistry)
from kernel.identity_authority import AuthorityGrant, IdentityRecord, PermissionMode
from orchestrator.provider_mutation_capability_catalog import autotask_mutation_capability_definitions
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile
from jason_runtime.universal_approval_pilot import settings_defaults
from test_universal_service_plan_issuance import service_env
from test_universal_teams_approval_runtime import NOW, signed, click
from test_universal_plan_issuance import identity


FIRST = 'novel.resource.change'
SECOND = 'unseen.record.reconcile'


def cap(name, **changes):
    base = autotask_mutation_capability_definitions(now=NOW)[0]
    value = replace(base, capability_name=name, lifecycle_status=CapabilityLifecycle.ACTIVE,
        display_name='Review registered record change', risk_level=CapabilityRisk.MEDIUM,
        metadata={'write_capability':'true','read_only':'false','resource_types':'reviewed_record',
                  'operation':'change'}, client_isolation_required=True)
    return replace(value, **changes)


def policy_doc():
    return {'schema_version':'2.0','policy_version':'test-v2','enabled':True,
        'organizations':{'org':{
        'role_members':{'supervisor':['approver-a','approver-b']},
        'class_roles':{'owner':['supervisor']},'disabled_principals':[],
        'max_risk':2,'production_allowed':True,'request_retention_allowed':True,'max_ttl_seconds':1800,
        'routes':[{'id':'reviewed-records','approval_classes':['owner'],'risk_levels':['medium'],
                   'data_classifications':['internal'],'permission_modes':['execute'],
                   'registry_metadata':{'resource_types':['reviewed_record'],'operation':['change']},
                   'requester_kinds':['human','service']}],
        'service_requesters':{'worker':{'microsoft_tenant_id':'tenant','maximum_plan_steps':4,
                            'route_ids':['reviewed-records'],'client_ids':['client']}}}}}


def write_policy(path, doc):
    other=path.with_suffix('.replacement')
    other.write_text(json.dumps(doc))
    other.chmod(0o600)
    other.replace(path)


def setup_registry(tmp_path, *, second=True):
    env, delivery, old, request = service_env(tmp_path)
    registry=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    registry.register(cap(FIRST))
    if second:
        registry.register(cap(SECOND))
    for capability in (FIRST, SECOND):
        for actor in ('worker','requester-a','approver-a','approver-b'):
            env.grants.put(AuthorityGrant(capability+'-'+actor,actor,capability,
                'org','client',PermissionMode.EXECUTE,approval_required=actor in {'worker','requester-a'}))
    write_policy(env.policy,policy_doc())
    # Recompose existing handler and worker against the same durable stores.
    from jason_runtime.universal_teams_approval import build_universal_teams_approval_runtime
    h=build_universal_teams_approval_runtime(mode='enforced', database_path=tmp_path/'plans.db',
        policy_path=env.policy,bindings=env.bindings,identities=env.identities,grants=env.grants,
        formal_approvals=env.approvals,authority=old.authority,
        authenticator=env.handler.evidence_verifier.authenticator,
        allowed_machine_identities=frozenset({'registered-gateway'}),orchestrator=env.provider,
        governed_execution_ledger=env.execution_ledger,clock=lambda:NOW,capabilities=registry)
    issuer=replace(old,handler=h,policy=h.policy,capabilities=registry)
    env.handler=replace(h,issuer=issuer)
    request=replace(request,capability_name=FIRST,permission_mode='execute',
                    arguments={'record_id':'previously-unseen-target','change':'reviewed'},
                    risk='low')
    return env, delivery, issuer, request, registry


def issue(issuer, *requests, production=True):
    return issuer.submit_service_plan(requests=requests,principal=AutonomousPrincipal('worker','org'),
        title='Review work',summary='Review exact registered operations',production=production,ttl_seconds=1800)


def test_one_vote_for_unseen_capabilities_and_exact_arguments_without_hash_allowlist(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    second=replace(request,execution_id='second',capability_name=SECOND,
                   arguments={'record_id':'another-unseen-target','change':'reviewed'})
    assert issue(issuer,request,second)['status']=='awaiting_approval'
    assert len(delivery.requests)==1 and not env.provider.calls
    plan=env.handler.proposals.require('planapproval-issued')
    steps=env.handler.requests.steps(plan.approval_id)
    assert [s.capability_name for s in steps]==[FIRST,SECOND]
    assert all(s.risk=='medium' and s.capability_version=='1.0' for s in steps)
    assert all(any(x.startswith('approval-contract-sha256:') for x in s.policy_ids) for s in steps)
    assert click(env,signed(env,plan))['plan_status']=='queued'
    assert env.handler.plan_runner.tick()
    assert [r.arguments for r in env.provider.calls]==[request.arguments,second.arguments]
    assert all(r.principal_id=='worker' for r in env.provider.calls)
    assert env.handler.requests.progress(plan.approval_id)['state']=='completed'
    assert not env.handler.plan_runner.tick()
    assert len(env.provider.calls)==2


def test_config_only_change_adds_a_different_registered_route_without_rebuild(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path,second=False)
    registry.register(cap(SECOND, metadata={'write_capability':'true','read_only':'false',
                                           'resource_types':'new_category','operation':'change'}))
    second=replace(request,capability_name=SECOND)
    with pytest.raises(PermissionError,match='route'):
        issue(issuer,second)
    doc=policy_doc()
    doc['organizations']['org']['routes'][0]['registry_metadata']['resource_types'].append('new_category')
    doc['policy_version']='test-v3'
    write_policy(env.policy,doc)
    assert issue(issuer,second)['delivered']
    assert len(delivery.requests)==1


@pytest.mark.parametrize('change,match',[
    ({'capability_name':'unknown.resource.change'},'active registered'),
    ({'client_id':'another-client'},'route and client'),
    ({'requester_kind':'human'},'workload plan requester'),
    ({'permission_mode':'administer'},'workload plan requester'),
    ({'permission_mode':'observe'},'read-only'),
    ({'capability_version':'9.0'},'outside reviewed'),
    ({'policy_ids':('approval-contract-sha256:'+'0'*64,)},'own approval contract'),
])
def test_invalid_scope_fails_before_delivery(tmp_path,change,match):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    with pytest.raises(PermissionError,match=match):
        issue(issuer,replace(request,**change))
    assert not delivery.requests and not env.provider.calls


def test_nonproduction_cannot_disguise_a_mutation(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    with pytest.raises(PermissionError,match='nonproduction'):
        issue(issuer,request,production=False)
    assert not delivery.requests


@pytest.mark.parametrize('phase',['before_click','after_click'])
def test_registry_contract_change_blocks_the_same_approval(tmp_path,phase):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    issue(issuer,request)
    plan=env.handler.proposals.require('planapproval-issued')
    if phase=='after_click':
        click(env,signed(env,plan))
    registry.register(cap(FIRST,version='2.0'))
    if phase=='before_click':
        with pytest.raises(PermissionError):
            click(env,signed(env,plan))
    else:
        env.handler.plan_runner.tick()
        assert env.handler.requests.progress(plan.approval_id)['state']=='blocked'
    assert not env.provider.calls


def test_configuration_is_not_a_grant_and_denial_remains_terminal(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    for actor in ('approver-a','approver-b'):
        env.grants.revoke(FIRST+'-'+actor)
    with pytest.raises(PermissionError,match='authority'):
        issue(issuer,request)
    assert not delivery.requests
    env.grants.put(AuthorityGrant('new-exact-reviewer','approver-b',FIRST,'org','client',
                                   PermissionMode.EXECUTE))
    issue(issuer,request)
    assert delivery.requests[0].authorized_approver_ids==('approver-b',)
    plan=env.handler.proposals.require('planapproval-issued')
    click(env,signed(env,plan,approver='approver-b',decision='deny'))
    env.handler.plan_runner.tick()
    assert not env.provider.calls


def test_signed_decision_cannot_survive_policy_reload(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    issue(issuer,request)
    plan=env.handler.proposals.require('planapproval-issued')
    doc=policy_doc();doc['policy_version']='new-policy';doc['organizations']['org']['disabled_principals']=['approver-a']
    write_policy(env.policy,doc)
    with pytest.raises(PermissionError,match='policy'):
        click(env,signed(env,plan))
    assert not env.provider.calls


def test_ambiguity_blocks_delivery(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    doc=policy_doc();routes=doc['organizations']['org']['routes']
    routes.append(dict(routes[0],id='also-matches'))
    write_policy(env.policy,doc)
    with pytest.raises(PermissionError,match='unique'):
        issue(issuer,request)
    assert not delivery.requests


def test_human_request_uses_real_binding_and_same_approval_service(tmp_path):
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    human=replace(request,principal_id='requester-a',requester_kind='human')
    with pytest.raises(PermissionError,match='binding'):
        issuer.submit_plan(requests=(replace(human,client_id='another-client'),),identity=identity(),
                           title='Review',summary='Exact change',production=True)
    assert issuer.submit_plan(requests=(human,),identity=identity(),title='Review',
                              summary='Exact change',production=True)['delivered']
    assert len(delivery.requests)==1


def test_persistent_configuration_not_tied_to_pilot_expiration(tmp_path):
    path=tmp_path/'universal-approval-policy.json'
    write_policy(path,policy_doc())
    env={'JASON_SOURCE_REVISION':'a'*40}
    assert settings_defaults(env,tmp_path,now=NOW+timedelta(days=100),persistent_policy=path)==('enforced',str(path))
    assert settings_defaults({**env,'JASON_UNIVERSAL_APPROVAL_MODE':'off'},tmp_path,persistent_policy=path)[0]=='off'
    assert settings_defaults({**env,'JASON_MCP_RESOURCE_URL':'local'},tmp_path,persistent_policy=path)[0]=='off'
    doc=policy_doc();doc['enabled']=False;write_policy(path,doc)
    assert settings_defaults(env,tmp_path,persistent_policy=path)==('off',str(path))
    path.write_text('{"schema_version":"2.0","schema_version":"1.0"}')
    with pytest.raises(ValueError,match='duplicate'):
        settings_defaults(env,tmp_path,persistent_policy=path)
    path.unlink()
    path.symlink_to(tmp_path/'missing')
    with pytest.raises(ValueError,match='symlink'):
        settings_defaults(env,tmp_path,persistent_policy=path)


def test_registry_status_uses_shared_completion_notification(tmp_path):
    from test_universal_plan_status import Sender,maintenance
    Sender.calls=[]; Sender.fail=False
    env, delivery, issuer, request, registry=setup_registry(tmp_path)
    issue(issuer,request)
    plan=env.handler.proposals.require('planapproval-issued')
    click(env,signed(env,plan))
    assert env.handler.plan_runner.tick()
    assert maintenance(env).tick()
    assert [r for r,_ in Sender.calls]==[('approver-a',)]
    assert 'finished successfully' in Sender.calls[0][1]
    assert not maintenance(env).tick()


def test_one_time_policy_migration_keeps_existing_db_and_never_restores_missing_file(tmp_path):
    import hashlib,sqlite3
    from jason_runtime.universal_approval_pilot import initialize_registry_policy,REGISTRY_POLICY_SEED
    source=tmp_path/'source';source.mkdir(mode=0o700)
    authority=tmp_path/'authority';authority.mkdir(mode=0o700)
    policy=authority/'universal-approval-policy.json'
    seed=source/REGISTRY_POLICY_SEED
    write_policy(seed,policy_doc())
    db=tmp_path/'approval.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE prior_approvals (id TEXT)')
        conn.execute("INSERT INTO prior_approvals VALUES ('immutable')")
    db.chmod(0o600)
    env={'JASON_SOURCE_REVISION':'a'*40}
    assert initialize_registry_policy({},source,persistent_policy=policy,database_path=db)=='not_selected'
    assert initialize_registry_policy(env,source,persistent_policy=policy,database_path=db)=='installed'
    assert policy.read_bytes()==seed.read_bytes() and policy.stat().st_mode & 0o777==0o600
    doc=policy_doc();doc['policy_version']='operator-edited';write_policy(policy,doc)
    assert initialize_registry_policy(env,source,persistent_policy=policy,database_path=db)=='already_initialized'
    assert json.loads(policy.read_text())['policy_version']=='operator-edited'
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT id FROM prior_approvals').fetchall()==[('immutable',)]
        assert conn.execute('SELECT state,source_sha256,effective_sha256 FROM universal_approval_policy_initialization').fetchall()==[
            ('installed',hashlib.sha256(seed.read_bytes()).hexdigest(),hashlib.sha256(seed.read_bytes()).hexdigest())]
    policy.unlink()
    assert initialize_registry_policy(env,source,persistent_policy=policy,database_path=db)=='missing_after_initialization'
    assert not policy.exists()
    assert settings_defaults(env,source,persistent_policy=policy)==('off',str(policy))


def test_one_time_policy_migration_preserves_preexisting_operator_policy(tmp_path):
    import sqlite3
    from jason_runtime.universal_approval_pilot import initialize_registry_policy,REGISTRY_POLICY_SEED
    source=tmp_path/'source';source.mkdir(mode=0o700)
    authority=tmp_path/'authority';authority.mkdir(mode=0o700)
    policy=authority/'universal-approval-policy.json'
    write_policy(source/REGISTRY_POLICY_SEED,policy_doc())
    doc=policy_doc();doc['policy_version']='existing-reviewed';write_policy(policy,doc)
    db=tmp_path/'approval.db'
    with sqlite3.connect(db):pass
    db.chmod(0o600)
    before=policy.read_bytes()
    assert initialize_registry_policy({'JASON_SOURCE_REVISION':'a'*40},source,persistent_policy=policy,database_path=db)=='existing_preserved'
    assert policy.read_bytes()==before


def test_initial_source_policy_uses_existing_registry_facts_not_action_names(tmp_path):
    from jason_runtime.universal_approval_pilot import CONFIG, REGISTRY_POLICY_SEED
    from jason_runtime.autotask_ticket_update import _ticket_update_definition
    from jason_runtime.autotask_internal_note import _internal_note_definition
    from jason_runtime.autotask_managed_note_update import _definition as note_update
    from jason_runtime.autotask_ticket_create import _ticket_create_definition
    from jason_runtime.autotask_procurement import _definitions as procurement
    from jason_runtime.datto_alert_resolution import _capability_definition as alert_resolution
    from jason_runtime.registry_approval_policy import resolve_route
    source=json.loads((CONFIG/REGISTRY_POLICY_SEED).read_bytes())
    p=tmp_path/'policy.json';write_policy(p,source)
    registry=CapabilityRegistryService(registry=InMemoryCapabilityRegistry())
    ordinary=[_ticket_update_definition(now=NOW),_internal_note_definition(now=NOW),
              note_update(now=NOW),_ticket_create_definition(now=NOW)]
    excluded=[*procurement(NOW),alert_resolution(now=NOW)]
    for definition in ordinary+excluded:
        registry.register(replace(definition,lifecycle_status=CapabilityLifecycle.ACTIVE))
    policy=UniversalApprovalPolicyFile(p,clock=lambda:NOW,capabilities=registry)
    for definition in ordinary:
        _,route=resolve_route(policy.for_organization('aot'),registry,definition.capability_name,'execute')
        assert route['id']=='service-management-records'
    for definition in excluded:
        with pytest.raises(PermissionError):
            resolve_route(policy.for_organization('aot'),registry,definition.capability_name,'execute')


def test_source_seed_does_not_create_a_new_database_or_activate_without_existing_storage(tmp_path):
    from jason_runtime.universal_approval_pilot import initialize_registry_policy,REGISTRY_POLICY_SEED
    write_policy(tmp_path/REGISTRY_POLICY_SEED,policy_doc())
    policy=tmp_path/'persistent.json'
    db=tmp_path/'missing.db'
    env={'JASON_SOURCE_REVISION':'a'*40}
    assert initialize_registry_policy(env,tmp_path,persistent_policy=policy,database_path=db)=='existing_database_unavailable'
    assert not db.exists() and not policy.exists()
    assert settings_defaults(env,tmp_path,persistent_policy=policy)==('off',str(policy))


def entra_origin():
    from types import SimpleNamespace
    return SimpleNamespace(authentication_assurance='entra-oauth-bearer',
                           microsoft_tenant_id='tenant', microsoft_object_id='object-requester-a')


def issue_from_origin(issuer, request, origin):
    return issuer.submit_plan(
        requests=(request,), identity=origin,
        title='Review registered action', summary='Exact requested operation',
        production=True, ttl_seconds=1800)


def test_entra_origin_requests_teams_decision_and_continues_exact_action_once(tmp_path):
    env, delivery, issuer, request, _ = setup_registry(tmp_path)
    request = replace(request, principal_id='requester-a', requester_kind='human')
    result = issue_from_origin(issuer, request, entra_origin())
    assert result['status'] == 'awaiting_approval' and result['delivered']
    pending = delivery.requests[0]
    assert pending.requested_by == 'requester-a'
    assert pending.metadata['requester_authentication_assurance'] == 'entra-oauth-bearer'
    assert pending.authorized_approver_ids == ('approver-a', 'approver-b')
    assert not env.provider.calls
    assert env.approvals.get(pending.approval_id) is None
    assert env.handler.requests.progress(pending.approval_id)['state'] == 'awaiting_approval'
    plan = env.handler.proposals.require(pending.approval_id)
    with pytest.raises(PermissionError):
        click(env, signed(env, plan), signed_envelope=None)
    assert not env.provider.calls
    assert click(env, signed(env, plan))['plan_status'] == 'queued'
    assert env.handler.plan_runner.tick()
    assert env.handler.requests.progress(plan.approval_id)['state'] == 'completed'
    assert len(env.provider.calls) == 1
    assert env.provider.calls[0].arguments == request.arguments
    assert env.provider.calls[0].principal_id == request.principal_id
    context = issuer.authority.contexts.get_context(env.provider.calls[0].authority_context_id)
    assert context.authentication_assurance == 'entra-oauth-bearer'
    assert not env.handler.plan_runner.tick()
    assert len(env.provider.calls) == 1


@pytest.mark.parametrize('fault', ['unknown_assurance', 'wrong_tenant', 'wrong_subject',
    'inactive_subject', 'foreign_client', 'foreign_org', 'service_requester'])
def test_untrusted_or_mismatched_origin_cannot_issue_approval(tmp_path, fault):
    env, delivery, issuer, request, _ = setup_registry(tmp_path)
    request = replace(request, principal_id='requester-a', requester_kind='human')
    origin = entra_origin()
    if fault == 'unknown_assurance':
        origin.authentication_assurance = 'caller-asserted'
    elif fault == 'wrong_tenant':
        origin.microsoft_tenant_id = 'foreign'
    elif fault == 'wrong_subject':
        origin.microsoft_object_id = 'object-approver-a'
    elif fault == 'inactive_subject':
        env.identities.put(IdentityRecord('requester-a', 'human', 'org', status='disabled'))
    elif fault == 'foreign_client':
        request = replace(request, client_id='foreign')
    elif fault == 'foreign_org':
        request = replace(request, organization_id='foreign')
    elif fault == 'service_requester':
        request = replace(request, requester_kind='service')
    with pytest.raises(PermissionError):
        issue_from_origin(issuer, request, origin)
    assert not delivery.requests and not env.provider.calls


def test_entra_origin_signed_teams_denial_never_executes(tmp_path):
    env, delivery, issuer, request, _ = setup_registry(tmp_path)
    request = replace(request, principal_id='requester-a', requester_kind='human')
    result = issue_from_origin(issuer, request, entra_origin())
    plan = env.handler.proposals.require(result['approval_id'])
    assert click(env, signed(env, plan, decision='deny'))['approval_status'] == 'denied'
    env.handler.plan_runner.tick()
    assert not env.provider.calls


def test_request_cannot_supply_its_own_approval_origin(tmp_path):
    env, delivery, issuer, request, _ = setup_registry(tmp_path)
    request = replace(request, principal_id='requester-a', requester_kind='human',
                      policy_ids=('approval-requester-origin:entra-oauth-bearer',))
    with pytest.raises(PermissionError, match='own approval requester origin'):
        issue_from_origin(issuer, request, identity())
    assert not delivery.requests and not env.provider.calls


def test_owner_only_signed_teams_self_approval_is_explicit_and_exact(tmp_path):
    """The sole Owner can sign their own action, but not bypass Teams or JKD."""
    from jason_runtime.registry_approval_policy import route_candidates
    env, delivery, issuer, request, registry = setup_registry(tmp_path, second=False)
    doc = policy_doc()
    org = doc['organizations']['org']
    org['role_members']['supervisor'] = ['requester-a']
    org['routes'][0]['requester_kinds'] = ['human']
    human = replace(request, principal_id='requester-a', requester_kind='human')
    write_policy(env.policy, doc)
    with pytest.raises(PermissionError, match='approver'):
        issuer.submit_plan(requests=(human,), identity=identity(),
                           title='Exact action', summary='Signed Teams decision', production=True)
    assert not delivery.requests and not env.provider.calls

    doc['organizations']['org']['routes'][0]['owner_self_approval'] = True
    write_policy(env.policy, doc)
    route = doc['organizations']['org']['routes'][0]
    assert route_candidates(org, route, 'requester-a') == ('requester-a',)
    assert route_candidates(org, route, 'approver-b') == ('requester-a',)
    issued = issuer.submit_plan(requests=(human,), identity=identity(),
                                title='Exact action', summary='Signed Teams decision', production=True)
    assert issued['status'] == 'awaiting_approval'
    assert len(delivery.requests) == 1 and not env.provider.calls
    plan = env.handler.proposals.require(issued['approval_id'])
    assert click(env, signed(env, plan, approver='requester-a'))['plan_status'] == 'queued'
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls) == 1
    assert env.provider.calls[0].principal_id == 'requester-a'
    assert not env.handler.plan_runner.tick()
    assert len(env.provider.calls) == 1


@pytest.mark.parametrize('invalid', [
    {'owner_self_approval': 'true'},
    {'owner_self_approval': 1},
    {'owner_self_approval': True, 'approval_classes': ['other']},
    {'owner_self_approval': True, 'requester_kinds': ['human', 'service']},
])
def test_owner_self_approval_rejects_unreviewed_policy_shapes(tmp_path, invalid):
    from jason_runtime.registry_approval_policy import validate_document
    doc = policy_doc()
    doc['organizations']['org']['routes'][0].update(invalid)
    with pytest.raises(ValueError):
        validate_document(doc)


def test_owner_self_approval_cannot_be_reused_after_route_revocation(tmp_path):
    env, delivery, issuer, request, _ = setup_registry(tmp_path, second=False)
    policy = policy_doc()
    org = policy['organizations']['org']
    org['role_members']['supervisor'] = ['requester-a']
    route = org['routes'][0]
    route['requester_kinds'] = ['human']
    route['owner_self_approval'] = True
    write_policy(env.policy, policy)
    human = replace(request, principal_id='requester-a', requester_kind='human')
    issued = issuer.submit_plan(requests=(human,), identity=identity(),
                                title='Review', summary='Exact change', production=True)
    assert issued['status'] == 'awaiting_approval'
    del route['owner_self_approval']
    write_policy(env.policy, policy)
    plan = env.handler.proposals.require(issued['approval_id'])
    with pytest.raises(PermissionError):
        click(env, signed(env, plan, approver='requester-a'))
    assert not env.provider.calls


def test_owner_self_approval_rejects_multistep_self_grant(tmp_path):
    env, delivery, issuer, request, _ = setup_registry(tmp_path, second=True)
    policy = policy_doc()
    org = policy['organizations']['org']
    org['role_members']['supervisor'] = ['requester-a']
    route = org['routes'][0]
    route['requester_kinds'] = ['human']
    route['owner_self_approval'] = True
    write_policy(env.policy, policy)
    first = replace(request, principal_id='requester-a', requester_kind='human')
    second = replace(first, execution_id='second', capability_name=SECOND,
                     arguments={'record_id': 'another-target', 'change': 'reviewed'})
    issued = issuer.submit_plan(requests=(first, second), identity=identity(),
                                title='Review', summary='Exact changes', production=True)
    plan = env.handler.proposals.require(issued['approval_id'])
    with pytest.raises(PermissionError, match='requester cannot approve'):
        click(env, signed(env, plan, approver='requester-a'))
    assert not env.provider.calls


def test_human_mcp_worker_thread_issues_signed_owner_teams_plan(tmp_path):
    """Real durable issuer is constructed on main then called on MCP worker."""
    from concurrent.futures import ThreadPoolExecutor
    env, delivery, issuer, request, _ = setup_registry(tmp_path, second=False)
    doc = policy_doc()
    org = doc['organizations']['org']
    org['role_members']['supervisor'] = ['requester-a']
    org['routes'][0]['requester_kinds'] = ['human']
    org['routes'][0]['owner_self_approval'] = True
    write_policy(env.policy, doc)
    human = replace(request, principal_id='requester-a', requester_kind='human')
    with ThreadPoolExecutor(max_workers=1) as workers:
        issued = workers.submit(
            issuer.submit_plan, requests=(human,), identity=identity(),
            title='Exact action', summary='Signed Teams decision', production=True,
        ).result(timeout=10)
    assert issued['status'] == 'awaiting_approval'
    assert len(delivery.requests) == 1 and not env.provider.calls
    plan = env.handler.proposals.require(issued['approval_id'])
    assert click(env, signed(env, plan, approver='requester-a'))['plan_status'] == 'queued'
    assert env.handler.plan_runner.tick()
    assert len(env.provider.calls) == 1
