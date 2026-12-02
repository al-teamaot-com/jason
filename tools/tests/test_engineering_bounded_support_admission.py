"""Bound one existing support worker to a Root-owned diagnosis-only admission."""
import importlib.util
import json
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[1] / 'support_repair_host_worker.py'
SPEC = importlib.util.spec_from_file_location('bounded_support_worker', MODULE)
worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker)
CONFIG = Path(__file__).resolve().parents[2] / 'config/operations/engineering-bounded-admission-v1.json'


def profile():
    return json.loads(CONFIG.read_text())


def test_exact_versioned_bounded_review_is_not_a_release():
    x=worker.validate_bounded_admission_profile(profile())
    assert x['allowed_support_items']==['SUPPORT-OPS-054']
    assert x['max_active']==1
    assert x['allowed_phases']==['identified','diagnosing','bounded_readmission_waiting']
    assert x['max_scheduled_cycles']==2
    assert all(x[k] is False for k in (
        'source_publication_allowed','source_merge_allowed',
        'provider_writes_allowed','production_release_allowed',
    ))


@pytest.mark.parametrize('key,bad', [
    ('mode','execute'),('schema_version','2.0'),
    ('allowed_support_items',[]),('allowed_support_items',['SUPPORT-OPS-054','SUPPORT-OPS-055']),
    ('allowed_support_items',['bad']),('allowed_support_items',['SUPPORT-OPS-054','SUPPORT-OPS-054']),
    ('max_active',0),('max_active',2),('max_active',True),
    ('allowed_phases',['identified','diagnosing','implementing']),
    ('max_scheduled_cycles',1),('max_scheduled_cycles',3),('max_scheduled_cycles',True),
    ('source_publication_allowed',True),('source_merge_allowed',True),
    ('provider_writes_allowed',True),('production_release_allowed',True),
])
def test_scope_changes_denied(key,bad):
    x=profile()
    x[key]=bad
    with pytest.raises(worker.WorkerError):
        worker.validate_bounded_admission_profile(x)


def test_foreign_policy_key_and_nonroot_files_are_denied(tmp_path):
    x=profile()
    x['full_source_queue']=True
    with pytest.raises(worker.WorkerError):
        worker.validate_bounded_admission_profile(x)
    p=tmp_path/'bounded-admission.json'
    p.write_text(json.dumps(profile()))
    with pytest.raises(worker.WorkerError,match='ROOT_PATH_REQUIRED'):
        worker.load_root_bounded_admission(p)


def test_first_bounded_cycle_queues_only_one_diagnostic_reasoning(tmp_path,monkeypatch):
    item={'id':'SUPPORT-OPS-054','title':'P0 support','evidence':'e'}
    record={'phase':'identified'}
    calls=[]
    monkeypatch.setattr(worker,'ensure_worktree',lambda *args,**kwargs:tmp_path)
    monkeypatch.setattr(worker,'run',lambda *args,**kwargs:'repair/support-ops-054')
    monkeypatch.setattr(worker,'queue_reasoning',lambda *args,**kwargs:calls.append(kwargs) or 'r'*64)
    monkeypatch.setattr(worker,'commit_and_pr',lambda *args,**kwargs:pytest.fail('PR publication not allowed'))
    monkeypatch.setattr(worker,'apply_and_validate_candidate',lambda *args,**kwargs:pytest.fail('source edits not allowed'))
    worker.bounded_diagnosis_step(
        repo=tmp_path,spool=tmp_path,item=item,record=record,gate=object(),repair_policy={})
    assert record['phase']=='diagnosing'
    assert len(calls)==1
    assert calls[0]['kind']=='search_plan'
    assert calls[0]['context']['bounded_diagnosis'] is True
    assert calls[0]['item']['id']=='SUPPORT-OPS-054'
    assert record['reasoning_request_id']=='r'*64


def test_second_cycle_reads_evidence_without_pr_merge_or_code_edits(tmp_path,monkeypatch):
    item={'id':'SUPPORT-OPS-054','title':'P0 support','evidence':'e'}
    record={'phase':'diagnosing','reasoning_request_id':'r'*64}
    monkeypatch.setattr(worker,'ensure_worktree',lambda *args,**kwargs:tmp_path)
    monkeypatch.setattr(worker,'run',lambda *args,**kwargs:'repair/support-ops-054')
    monkeypatch.setattr(worker,'reasoning_response',lambda *args,**kwargs:{
        'status':'succeeded','result':{'search_terms':['example'], 'edits':[{'path':'README.md'}]}})
    monkeypatch.setattr(worker,'safe_search',lambda *args,**kwargs:[{'path':'README.md','content':'evidence'}])
    monkeypatch.setattr(worker,'commit_and_pr',lambda *args,**kwargs:pytest.fail('PR creation denied'))
    monkeypatch.setattr(worker,'apply_and_validate_candidate',lambda *args,**kwargs:pytest.fail('code edit denied'))
    worker.bounded_diagnosis_step(
        repo=tmp_path,spool=tmp_path,item=item,record=record,gate=object(),repair_policy={})
    assert record['phase']=='bounded_review_complete'
    assert record['bounded_review']['evidence_count']==1
    assert record['bounded_review']['source_merge_allowed'] is False


@pytest.mark.parametrize('phase',[
    'implementing','pr_validating','merged_waiting_deployment',
    'production_verifying','closure_validating','complete','blocked',
])
def test_bounded_lifecycle_holds_all_nondiagnostic_phases(tmp_path,monkeypatch,phase):
    record={'phase':phase,'pr_number':2936}
    monkeypatch.setattr(worker,'run',lambda *args,**kwargs:pytest.fail('command not allowed'))
    monkeypatch.setattr(worker,'ensure_worktree',lambda *args,**kwargs:pytest.fail('mutation not allowed'))
    worker.bounded_diagnosis_step(
        repo=tmp_path,spool=tmp_path,item={'id':'SUPPORT-OPS-054'},
        record=record,gate=object(),repair_policy={})
    assert record['phase']==phase
    assert record['bounded_review']['status']=='non_diagnostic_phase_held'


def test_reasoning_rejection_is_never_treated_as_approval(tmp_path,monkeypatch):
    record={'phase':'diagnosing','reasoning_request_id':'a'*64}
    monkeypatch.setattr(worker,'ensure_worktree',lambda *args,**kwargs:tmp_path)
    monkeypatch.setattr(worker,'run',lambda *args,**kwargs:'repair/support-ops-054')
    monkeypatch.setattr(worker,'reasoning_response',lambda *args,**kwargs:{
        'status':'succeeded','result':{'blocked_reason':'approval not available'}})
    worker.bounded_diagnosis_step(
        repo=tmp_path,spool=tmp_path,item={'id':'SUPPORT-OPS-054'},record=record,
        gate=object(),repair_policy={})
    assert record['phase']=='blocked'
    assert record['reason']=='approval not available'


def test_bounded_two_real_cycle_claims_then_idempotent_stop():
    state={'items':{}}
    x=profile()
    assert worker.claim_bounded_review_cycle(state,x) is True
    assert state['bounded_recovery_cycle']['claimed']==1
    assert worker.claim_bounded_review_cycle(state,x) is True
    assert state['bounded_recovery_cycle']['claimed']==2
    assert worker.claim_bounded_review_cycle(state,x) is False
    assert state['bounded_recovery_cycle']['claimed']==2


def test_bounded_claim_rejects_modified_budget_and_profile():
    state={}
    original=profile()
    worker.claim_bounded_review_cycle(state,original)
    changed=dict(original)
    changed['allowed_support_items']=['SUPPORT-OPS-055']
    with pytest.raises(worker.WorkerError,match='CYCLE_LEDGER'):
        worker.claim_bounded_review_cycle(state,changed)
    state['bounded_recovery_cycle']['claimed']=-1
    with pytest.raises(worker.WorkerError,match='CYCLE_LEDGER'):
        worker.claim_bounded_review_cycle(state,original)
    state['bounded_recovery_cycle']['claimed']=True
    with pytest.raises(worker.WorkerError,match='CYCLE_LEDGER'):
        worker.claim_bounded_review_cycle(state,original)


def test_full_bounded_main_never_reconciles_unrelated_active_pr(tmp_path, monkeypatch):
    """Two bounded cycles run against one ID; third stops before GitHub I/O."""
    import copy
    from types import SimpleNamespace
    x=profile()
    state={
        'items':{
            'SUPPORT-OPS-054':{'phase':'identified','attempts':0},
            'SUPPORT-OPS-055':{'phase':'pr_validating','pr_number':2900,'marker':'untouched'},
        },
        'admission_audit':{'status':'previous_global_audit_must_remain'},
        'support_state_mismatches':{'previous':True},
    }
    original_other=copy.deepcopy(state['items']['SUPPORT-OPS-055'])
    actions=[]
    monkeypatch.setattr(worker.sys,'argv',[
        'support_repair_host_worker.py','--repo',str(tmp_path),
        '--spool',str(tmp_path),'--bounded-review',
    ])
    monkeypatch.setattr(worker.os,'getuid',lambda:1000)
    monkeypatch.setattr(worker.os,'geteuid',lambda:1000)
    monkeypatch.setattr(worker,'load_root_bounded_admission',lambda path:x)
    monkeypatch.setattr(worker,'load_state',lambda p:state)
    monkeypatch.setattr(worker,'save_state',lambda path,data:actions.append(('saved',data['bounded_recovery_cycle']['claimed'])))
    def fake_run(args,**kwargs):
        assert args[:2] in (['git','fetch'],['git','show']), ('UNBOUNDED_COMMAND',args)
        actions.append(('git_read',args[1]))
        if args[:2]==['git','show']:
            return '''| ID | Priority | Status | Item | Current blocker / evidence | Acceptance criteria |
| --- | --- | --- | --- | --- | --- |
| SUPPORT-OPS-054 | P0 | Open | Target | e | a |
| SUPPORT-OPS-055 | P0 | Open | Unrelated | e | a |
'''
        return ''
    monkeypatch.setattr(worker,'run',fake_run)
    monkeypatch.setattr(worker,'load_self_heal_incidents',lambda:[])
    monkeypatch.setattr(worker,'load_development_recovery_incidents',lambda spool:[])
    monkeypatch.setattr(worker,'open_support_issue_records',lambda repo:{
        'SUPPORT-OPS-054':{
            'title':'Target','priority':'P0','issue_count':1,
            'issue_numbers':[1304]},
        'SUPPORT-OPS-055':{
            'title':'Unrelated','priority':'P0','issue_count':1,
            'issue_numbers':[1305]},
    })
    monkeypatch.setattr(worker,'open_prs',lambda repo:[{
        'number':2900,'title':'Unrelated','headRefName':'unrelated-branch',
        'body':'- Support item: SUPPORT-OPS-055',
    }])
    monkeypatch.setattr(worker,'load_gate',lambda repo:SimpleNamespace(
        load_json=lambda path:{}))
    names=[
        'readmit_recovered_reasoning',
        'readmit_after_verified_transport_recovery',
        'readmit_after_verified_local_reasoning',
        'readmit_verified_stale_clean_source',
        'readmit_missing_support_source_context',
        'readmit_verified_evidence_starvation_after_upgrade',
        'resume_verified_recovery_interrupted_by_rollback',
        'readmit_verified_malformed_source_symbol_after_upgrade',
        'readmit_verified_legacy_search_shape_after_upgrade',
        'reassess_model_scope_blocks','readmit_preserved_anchor_failure',
    ]
    for name in names:
        monkeypatch.setattr(worker,name,lambda *args,**kwargs:[])
    monkeypatch.setattr(
        worker,'bounded_diagnosis_step',
        lambda *,repo,spool,item,record,gate,repair_policy:
            (actions.append(('bounded_item',item['id'])),
             record.update(phase='diagnosing')))
    monkeypatch.setattr(worker,'sync_support_lifecycle_notification',
                        lambda *args,**kwargs:None)
    monkeypatch.setattr(worker,'commit_and_pr',
                        lambda *args,**kwargs:pytest.fail('FORBIDDEN_PR_CREATE'))
    monkeypatch.setattr(worker,'apply_and_validate_candidate',
                        lambda *args,**kwargs:pytest.fail('FORBIDDEN_CODE_EDIT'))
    assert worker.main()==0
    assert worker.main()==0
    read_count=sum(kind=='git_read' for kind,_ in actions)
    assert read_count==4
    assert state['bounded_recovery_cycle']['claimed']==2
    assert worker.main()==0
    assert sum(kind=='git_read' for kind,_ in actions)==read_count
    assert [name for kind,name in actions if kind=='bounded_item']==[
        'SUPPORT-OPS-054','SUPPORT-OPS-054']
    assert state['items']['SUPPORT-OPS-055']==original_other
    assert state['admission_audit']=={
        'status':'previous_global_audit_must_remain'}
    assert state['support_state_mismatches']=={'previous':True}
    assert state['bounded_admission_audit']['status']=='healthy'


def test_verified_readmission_waits_for_same_exact_response_without_edit(tmp_path, monkeypatch):
    record={
        'phase':'bounded_readmission_waiting',
        'reasoning_request_id':'c'*64,
        'evidence_upgrade_recovery_request_id':'c'*64,
    }
    item={'id':'SUPPORT-OPS-054','title':'P0 support'}
    monkeypatch.setattr(worker,'ensure_worktree',
                        lambda *args,**kwargs:pytest.fail('no new branch'))
    monkeypatch.setattr(worker,'run',
                        lambda *args,**kwargs:pytest.fail('no process'))
    monkeypatch.setattr(worker,'commit_and_pr',
                        lambda *args,**kwargs:pytest.fail('no source PR'))
    monkeypatch.setattr(worker,'apply_and_validate_candidate',
                        lambda *args,**kwargs:pytest.fail('no writes'))
    monkeypatch.setattr(worker,'reasoning_response',lambda *args,**kwargs:None)
    worker.bounded_diagnosis_step(repo=tmp_path,spool=tmp_path,item=item,
                                 record=record,gate=object(),repair_policy={})
    assert record['phase']=='bounded_readmission_waiting'
    assert record['bounded_review']['status']=='awaiting_verified_source_reasoning'

    monkeypatch.setattr(worker,'reasoning_response',lambda *args,**kwargs:{
        'status':'succeeded','request_id':'c'*64,'support_item':'SUPPORT-OPS-054',
        'result':{'edits':[{'path':'danger'}],'test_paths':['fake']},
    })
    worker.bounded_diagnosis_step(repo=tmp_path,spool=tmp_path,item=item,
                                 record=record,gate=object(),repair_policy={})
    assert record['phase']=='bounded_review_complete'
    assert record['bounded_review']['suggested_edit_count']==1
    assert record['bounded_review']['source_merge_allowed'] is False
    assert record['bounded_review']['production_release_allowed'] is False


@pytest.mark.parametrize('fault',[
    'changed_request','wrong_support_id','failed_reasoning','invalid_result',
])
def test_readmission_denies_inconsistent_or_unverified_result(tmp_path, monkeypatch,fault):
    record={
        'phase':'bounded_readmission_waiting',
        'reasoning_request_id':'a'*64,
        'evidence_upgrade_recovery_request_id':'a'*64,
    }
    if fault=='changed_request':
        record['evidence_upgrade_recovery_request_id']='b'*64
    response={
        'status':'succeeded','request_id':'a'*64,
        'support_item':'SUPPORT-OPS-054','result':{'edits':[]},
    }
    if fault=='wrong_support_id':response['support_item']='SUPPORT-OPS-055'
    if fault=='failed_reasoning':response['status']='failed'
    if fault=='invalid_result':response['result']=['not','structured']
    monkeypatch.setattr(worker,'reasoning_response',lambda *args,**kwargs:response)
    with pytest.raises(worker.WorkerError):
        worker.bounded_diagnosis_step(
            repo=tmp_path,spool=tmp_path,item={'id':'SUPPORT-OPS-054'},
            record=record,gate=object(),repair_policy={})
    assert record['phase']=='bounded_readmission_waiting'
