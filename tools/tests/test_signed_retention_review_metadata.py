"""Root-only administrative approval references cannot grant deletion authority."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import pytest

from tools import rollback_retention_native as n, rollback_retention_plan as planner


@pytest.fixture
def reviewed(tmp_path,monkeypatch):
    source='a'*40; current='b'*40; release='release-'+'c'*16
    target={'name':'jason-mcp-pilot-rollback-20261111T153501Z','id':'d'*64}
    old_scope={'action':n.ACTION,'policy':{'candidate_sha':source},
        'release_id':release,'manifest_sha256':'e'*64,
        'image_or_volume_removal_allowed':False,'provider_writes':False,
        'source_files_sha256':{'tools/rollback_retention_native.py':'f'*64},
        'plan':{'retirements':[{'target':target}],
                'before_ids':{target['name']:target['id']}}}
    old_approval={'owner_oid':n.OWNER_OID,'approved_at':'2026-12-01T17:04:08+00:00',
                  'scope':old_scope,'scope_sha256':n.digest(old_scope)}
    old_record=tmp_path/'ledger'/source/release;old_record.mkdir(parents=True)
    (old_record/'approval.json').write_bytes(n.canonical(old_approval))
    link={'version':'1.0','mode':'exact-pending-retention-source-continuation',
        'original_source_sha':source,'original_scope_sha256':old_approval['scope_sha256'],
        'original_approval_sha256':n.digest(old_approval),
        'manifest_sha256':old_scope['manifest_sha256'],
        'approved_at':old_approval['approved_at'],
        'source_files_sha256':old_scope['source_files_sha256'],
        'target_id':target['id'],'target_name':target['name'],
        'new_authenticated_approval_required_for_executor_revision':True,
        'existing_retirement_approval_reused_after_exact_refresh':True}
    scopes=[];paths=[]
    for candidate in (current,'f'*40,'9'*40):
        scope={'action':'INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW',
            'policy':{'candidate_sha':candidate},'release_id':release,
            'approved_inflight_retention':deepcopy(link),
            'retirement_authorized':False,'production_release_approved':False,
            'provider_writes':False,'standing_authority':False,
            'runtime_or_mcp_restart_allowed':False}
        approval={'scope':scope,'scope_sha256':n.digest(scope),'owner_oid':n.OWNER_OID}
        folder=tmp_path/'scheduler'/candidate/release;folder.mkdir(parents=True)
        path=folder/'approval.json';path.write_bytes(n.canonical(approval))
        scopes.append(approval);paths.append(path)
    monkeypatch.setattr(n,'LEDGER',tmp_path/'ledger')
    monkeypatch.setattr(n,'SCHEDULER_LEDGER',tmp_path/'scheduler')
    monkeypatch.setattr(n,'private_directory',lambda *args,**kwargs:None)
    def private_test_read(path,*,private=False,**kwargs):
        # The broad reference scanner reads metadata normally; the new exact
        # signed exception must re-read its approval proofs as private.
        if private:
            assert Path(path).name=='approval.json'
        return Path(path).read_bytes()
    monkeypatch.setattr(n,'read',private_test_read)
    return SimpleNamespace(target=target,old_record=old_record,scopes=scopes,
                           paths=paths,root=tmp_path,scheduler=tmp_path/'scheduler')


def scan(reviewed,*,with_continuation=True):
    return n.scan_references(vars(planner),[reviewed.target],
        roots=(reviewed.root/'ledger',reviewed.scheduler),
        current_record=reviewed.old_record,
        historical_successor_review={} if with_continuation else None)


def test_three_independently_signed_code_review_links_are_nonoperative(reviewed):
    assert scan(reviewed)==set()
    assert scan(reviewed,with_continuation=False)=={reviewed.target['id']}
    assert n.scan_references(vars(planner),[reviewed.target],
        roots=(reviewed.root/'ledger',reviewed.scheduler))=={reviewed.target['id']}


@pytest.mark.parametrize('fault',[
    'wrong_owner','incorrect_signed_digest','retirement_authorized',
    'provider_writes','production_authorized','standing_authority',
    'runtime_restart','wrong_original_scope','wrong_original_approval',
    'wrong_original_source','changed_target_name','extra_operative_reference',
    'wrong_candidate_source', 'false_original_reuse',
])
def test_forged_or_widened_review_still_blocks_removal(reviewed,fault):
    approval=deepcopy(reviewed.scopes[0]);scope=approval['scope'];link=scope['approved_inflight_retention']
    if fault=='wrong_owner':approval['owner_oid']='foreign-principal'
    elif fault=='incorrect_signed_digest':approval['scope_sha256']='0'*64
    elif fault=='retirement_authorized':scope['retirement_authorized']=True
    elif fault=='provider_writes':scope['provider_writes']=True
    elif fault=='production_authorized':scope['production_release_approved']=True
    elif fault=='standing_authority':scope['standing_authority']=True
    elif fault=='runtime_restart':scope['runtime_or_mcp_restart_allowed']=True
    elif fault=='wrong_original_scope':link['original_scope_sha256']='0'*64
    elif fault=='wrong_original_approval':link['original_approval_sha256']='0'*64
    elif fault=='wrong_original_source':link['original_source_sha']='f'*40
    elif fault=='changed_target_name':link['target_name']='other-rollback'
    elif fault=='extra_operative_reference':scope['unrelated_execution']={'target_id':reviewed.target['id']}
    elif fault=='wrong_candidate_source':scope['policy']['candidate_sha']='e'*40
    elif fault=='false_original_reuse':link['existing_retirement_approval_reused_after_exact_refresh']=False
    if fault not in ('incorrect_signed_digest','wrong_owner'):
        approval['scope_sha256']=n.digest(scope)
    reviewed.paths[0].write_bytes(n.canonical(approval))
    assert scan(reviewed)=={reviewed.target['id']}


def test_fake_approval_outside_sealed_scheduler_ledger_is_not_exempt(reviewed):
    foreign=reviewed.root/'foreign.json'
    foreign.write_bytes(n.canonical(reviewed.scopes[0]))
    assert n.scan_references(vars(planner),[reviewed.target],
        roots=(reviewed.root/'ledger',reviewed.scheduler,foreign.parent),
        current_record=reviewed.old_record,historical_successor_review={})=={reviewed.target['id']}


def test_root_directory_custody_deny_is_not_reinterpreted_as_metadata(reviewed,monkeypatch):
    def deny(*args,**kwargs):
        raise PermissionError('PRIVATE_DIRECTORY_CUSTODY')
    monkeypatch.setattr(n,'private_directory',deny)
    with pytest.raises(PermissionError,match='PRIVATE_DIRECTORY_CUSTODY'):
        scan(reviewed)
