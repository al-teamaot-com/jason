"""No-provider tests for previously Owner-approved native retention recovery."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import pytest
from tools import rollback_retention_native as n


@pytest.fixture
def pending(tmp_path,monkeypatch):
    source='a'*40;current='b'*40;release='release-'+'c'*16
    target={'id':'d'*64,'name':'jason-mcp-pilot-rollback-20261111T153501Z'}
    names=[target['name']]+['retained-'+str(i) for i in range(5)]
    before=sorted(names);after=sorted(x for x in names if x!=target['name'])
    files={'tools/rollback_retention_native.py':b'old executor',
           'tools/pmv4_e_engineering_manager_install.py':b'old manager',
           'config/operations/rollback-retention-v2.json':b'old policy'}
    hashes={k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
    manifest_hash='e'*64
    scope={'action':n.ACTION,'release_id':release,'manifest_sha256':manifest_hash,
           'release_scope_sha256':'9'*64,
           'policy':{'candidate_sha':source},
           'image_or_volume_removal_allowed':False,'provider_writes':False,
           'historical_sibling_successors':{'references_by_target':{target['id']:[{'record':'old'}]}},
           'retention_policy':{'schema_version':'2.0','cold_restore_required':True},
           'cold_restore_rehearsal':{'container_start_allowed':False},
           'plan':{'maximum':len(before),'before_names':before,'after_names':after,
                   'before_ids':{target['name']:target['id']},
                   'retirements':[{'target':target}]},
           'source_files_sha256':hashes}
    when=datetime.now(timezone.utc).isoformat()
    approval={'scope':scope,'scope_sha256':n.digest(scope),'owner_oid':n.OWNER_OID,
              'approved_at':when}
    ledger=tmp_path/'ledger';record=ledger/source/release;record.mkdir(parents=True)
    archive=tmp_path/'archive';child=archive/source/release/target['id'];child.mkdir(parents=True)
    (record/'approval.json').write_bytes(n.canonical(approval))
    monkeypatch.setattr(n,'LEDGER',ledger)
    monkeypatch.setattr(n,'ARCHIVE',archive)
    monkeypatch.setattr(n,'private_directory',lambda path,native,**kwargs:None)
    monkeypatch.setattr(n,'read',lambda path,**kwargs:Path(path).read_bytes())
    def command(args):
        if args[-4]=='merge-base':return b''
        if args[-2]=='show':
            path=args[-1].partition(':')[-1]
            return files[path]
        raise AssertionError('unreviewed Git instruction: '+repr(args))
    p={'RETENTION_SOURCE_FILES':frozenset(files),
       'USER':['runuser','-u','al','--'],'REPO':tmp_path,'command':command}
    return SimpleNamespace(source=source,current=current,release=release,
      manifest_hash=manifest_hash,
      target=target,files=files,scope=scope,approval=approval,record=record,archive=archive,
      path=record/'approval.json',command=command,p=p,ledger=ledger,root=tmp_path)


def test_root_pending_approval_exactly_reused_and_archive_intact(pending):
    x=pending
    value=n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))
    assert value['original_source_sha']==x.source
    assert value['original_scope_sha256']==x.approval['scope_sha256']
    assert value['original_approval_sha256']==n.digest(x.approval)
    assert value['target_name']==x.target['name']
    assert value['archive_target_directory_present'] is True
    assert value['existing_retirement_approval_reused_after_exact_refresh'] is True
    assert x.path.read_bytes()==n.canonical(x.approval)


def test_pending_no_root_ledger_returns_no_false_authority(pending,monkeypatch):
    monkeypatch.setattr(n,'LEDGER',pending.root/'missing')
    assert n.pending_exact_retention_recovery(pending.p,pending.release,pending.current,manifest_sha256=pending.manifest_hash,
        expected_source_files=set(pending.files)) is None


@pytest.mark.parametrize('fault,pattern',[
    ('wrong_owner','RECOVERY_ORIGINAL_APPROVAL_INVALID'),
    ('tampered_scope_digest','RECOVERY_ORIGINAL_APPROVAL_INVALID'),
    ('expired','RECOVERY_ORIGINAL_APPROVAL_INVALID'),
    ('wrong_release','RECOVERY_ORIGINAL_APPROVAL_INVALID'),
    ('enabled_image_removal','RECOVERY_ORIGINAL_APPROVAL_INVALID'),
    ('two_targets','RECOVERY_OLD_SCOPE_NOT_BOUNDED'),
    ('wrong_after_names','RECOVERY_OLD_SCOPE_NOT_BOUNDED'),
    ('source_hash_wrong','RECOVERY_HISTORICAL_SOURCE_CHANGED'),
    ('archived_target_missing','RECOVERY_ARCHIVE_TARGET_MISSING'),
    ('archive_foreign_child','RECOVERY_ARCHIVE_UNEXPECTED_TARGET'),
    ('unrelated_old_pending','RECOVERY_AMBIGUOUS_PENDING_SCOPES'),
])
def test_pending_scope_cannot_be_implicitly_changed(pending,fault,pattern):
    x=pending
    if fault=='wrong_owner': x.approval['owner_oid']='foreign'
    elif fault=='tampered_scope_digest':x.approval['scope_sha256']='f'*64
    elif fault=='expired':x.approval['approved_at']=(datetime.now(timezone.utc)-timedelta(hours=9)).isoformat()
    elif fault=='wrong_release':x.scope['release_id']='release-'+'e'*16
    elif fault=='enabled_image_removal':x.scope['image_or_volume_removal_allowed']=True
    elif fault=='two_targets':x.scope['plan']['retirements'].append(deepcopy(x.scope['plan']['retirements'][0]))
    elif fault=='wrong_after_names':x.scope['plan']['after_names']=[y for y in x.scope['plan']['before_names'] if y!=x.target['name']][1:]
    elif fault=='source_hash_wrong':x.files['tools/rollback_retention_native.py']=b'changed executor bytes'
    elif fault=='archived_target_missing':(x.archive/x.source/x.release/x.target['id']).rmdir()
    elif fault=='archive_foreign_child':(x.archive/x.source/x.release/'rogue').mkdir()
    elif fault=='unrelated_old_pending':
        other=x.ledger/('e'*40)/x.release
        other.mkdir(parents=True);(other/'approval.json').write_bytes(n.canonical(x.approval))
    if fault in {'wrong_release','enabled_image_removal','two_targets','wrong_after_names'}:
        x.approval['scope_sha256']=n.digest(x.scope)
    x.path.write_bytes(n.canonical(x.approval))
    with pytest.raises(PermissionError,match=pattern):
        n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))


def test_terminal_record_does_not_create_new_recovery_authority(pending):
    (pending.record/'result.json').write_bytes(b'{"status":"already_terminal"}')
    assert n.pending_exact_retention_recovery(pending.p,pending.release,pending.current,manifest_sha256=pending.manifest_hash,
        expected_source_files=set(pending.files)) is None


def test_old_candidate_must_be_ancestor_of_new_signed_candidate(pending):
    x=pending
    def reject(args):
        raise PermissionError('OLD_SOURCE_NOT_ANCESTOR')
    x.p['command']=reject
    with pytest.raises(PermissionError,match='OLD_SOURCE_NOT_ANCESTOR'):
        n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))


def test_old_source_is_not_automatically_approved_as_its_own_revision(pending):
    x=pending
    with pytest.raises(PermissionError,match='RECOVERY_MUST_USE_ORIGINAL_SCOPE'):
        n.pending_exact_retention_recovery(x.p,x.release,x.source,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))


def test_old_approval_cannot_be_reused_after_target_becomes_terminal(pending):
    x=pending
    (x.record/'result.json').write_bytes(n.canonical({'status':'historical_rollback_capacity_verified'}))
    assert n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files)) is None


def test_root_upgrade_explicitly_authorizes_only_original_pending_scope(pending,monkeypatch):
    from tools import scoped_backport_coordinated_host as installed_host
    x=pending
    binding=n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))
    new_source={'tools/rollback_retention_native.py':b'new reviewed executor',
                'tools/pmv4_e_engineering_manager_install.py':b'new reviewed manager',
                'config/operations/rollback-retention-v2.json':b'old policy'}
    sha={key:hashlib.sha256(value).hexdigest() for key,value in new_source.items()}
    scope={'action':'INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW',
           'release_id':x.release,'policy':{'candidate_sha':x.current},
           'source_files_sha256':{**sha,'tools/rollback_retention_schedule_install.py':'e'*64},
           'approved_inflight_retention':binding,
           'retirement_authorized':False,'provider_writes':False}
    approval={'scope':scope,'scope_sha256':n.digest(scope),'owner_oid':n.OWNER_OID}
    root=x.root/'scheduler';record=root/x.current/x.release;record.mkdir(parents=True)
    (record/'approval.json').write_bytes(n.canonical(approval))
    (record/'installed.json').write_bytes(n.canonical({
        'status':'retention_native_upgrade_pending_timer_verification',
        'scope_sha256':approval['scope_sha256'],'release_id':x.release}))
    native_path=x.root/'installed'/'tools'/'rollback_retention_native.py'
    native_path.parent.mkdir(parents=True)
    native_path.write_bytes(new_source['tools/rollback_retention_native.py'])
    monkeypatch.setattr(n,'SCHEDULER_LEDGER',root)
    monkeypatch.setattr(n,'INSTALL',x.root/'installed')
    monkeypatch.setattr(installed_host,'verify_installed_policy',
        lambda:{'file_sha256':{'retention_review_native':sha['tools/rollback_retention_native.py']}})
    old=n.verify_recovery_refresh(x.p,{},x.current,x.release,binding,sha)
    assert old==approval['scope_sha256']

    # A new executor must never acquire scope by changing the old binding.
    wrong=deepcopy(binding);wrong['target_id']='f'*64
    with pytest.raises(PermissionError,match='RECOVERY_EXECUTOR_APPROVAL_NOT_BOUND'):
        n.verify_recovery_refresh(x.p,{},x.current,x.release,wrong,sha)

    # An absent or foreign installed module cannot rescue any old approval.
    native_path.write_bytes(b'foreign code')
    with pytest.raises(PermissionError,match='RECOVERY_EXECUTOR_ROOT_PIN_MISMATCH'):
        n.verify_recovery_refresh(x.p,{},x.current,x.release,binding,sha)


def test_root_refresh_must_be_separately_signed_and_installed(pending,monkeypatch):
    x=pending
    root=x.root/'scheduler';record=root/x.current/x.release;record.mkdir(parents=True)
    monkeypatch.setattr(n,'SCHEDULER_LEDGER',root)
    binding=n.pending_exact_retention_recovery(x.p,x.release,x.current,manifest_sha256=x.manifest_hash,
        expected_source_files=set(x.files))
    scope={'action':'INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW',
           'release_id':x.release,'policy':{'candidate_sha':x.current},
           'approved_inflight_retention':binding,'source_files_sha256':{},
           'retirement_authorized':False,'provider_writes':False}
    value={'scope':scope,'scope_sha256':n.digest(scope),'owner_oid':'wrong'}
    (record/'approval.json').write_bytes(n.canonical(value))
    with pytest.raises(PermissionError,match='RECOVERY_EXECUTOR_APPROVAL_NOT_BOUND'):
        n.verify_recovery_refresh(x.p,{},x.current,x.release,binding,{})


def test_type_gated_resume_never_restarts_entra_owner_proof():
    src=(Path(__file__).resolve().parents[1]/'rollback_retention_native.py').read_text()
    manager=(Path(__file__).resolve().parents[1]/'pmv4_e_engineering_manager_install.py').read_text()
    assert 'a.retention_resume_source is None or' in manager
    assert 'a.rollback_retention and a.resume and a.retained_sibling_successor' in manager
    assert 'EXACT_EXISTING_OWNER_RETIREMENT_APPROVAL_REUSED=' in src
    assert 'verify_recovery_refresh(p,n,args.candidate,args.release_id' in src
    assert 'pending_exact_retention_recovery(p,args.release_id,args.candidate,' in src
    assert 'RETENTION_RECOVERY_EXACT_OLD_APPROVAL_ONLY' in manager


def test_native_root_runner_supplies_source_closure_without_internal_p_key(pending):
    """The deployed parallel runner owns Git/CI ports, not manager source sets."""
    x=pending
    x.p.pop('RETENTION_SOURCE_FILES',None)
    assert 'RETENTION_SOURCE_FILES' not in x.p
    binding=n.pending_exact_retention_recovery(x.p,x.release,x.current,
        manifest_sha256=x.manifest_hash,expected_source_files=set(x.files))
    assert binding['original_scope_sha256']==x.approval['scope_sha256']
    with pytest.raises(PermissionError,match='RECOVERY_SOURCE_HASH_SCHEMA'):
        n.pending_exact_retention_recovery(x.p,x.release,x.current,
            manifest_sha256=x.manifest_hash,
            expected_source_files=set(x.files)|{'tools/foreign.py'})


def test_scheduler_uses_manager_profile_difference_not_parallel_runner_state():
    from tools import pmv4_e_engineering_manager_install as manager
    expected=set(manager.RETENTION_SCHEDULER_SOURCE_FILES)-{
        'tools/rollback_retention_schedule_install.py',
        'tools/scoped_backport_coordinated_host.py',
        'tools/scoped_backport_coordinated_root.py',
    }
    assert expected==set(manager.RETENTION_SOURCE_FILES)
    from tools import rollback_retention_schedule_install as scheduler
    import inspect
    source=inspect.getsource(scheduler.run_action)
    assert 'expected_source_files=set(source_pins)-{' in source
    assert 'manifest_sha256=digest(manifest)' in source


def _scheduler_reference(x, monkeypatch):
    root=x.root/'scheduler';record=root/x.current/x.release;record.mkdir(parents=True)
    monkeypatch.setattr(n,'SCHEDULER_LEDGER',root)
    binding=n.pending_exact_retention_recovery(x.p,x.release,x.current,
        manifest_sha256=x.manifest_hash,expected_source_files=set(x.files))
    scope={'schema_version':'1.0','action':'INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW',
           'release_id':x.release,'policy':{'candidate_sha':x.current},
           'manifest_sha256':x.manifest_hash,'release_scope_sha256':x.scope['release_scope_sha256'],
           'approved_inflight_retention':deepcopy(binding),'existing_review_upgrade':True,
           'rollback_authorized':True,**{k:False for k in (
               'queue_cutover','production_release_approved','provider_writes',
               'retirement_authorized','standing_authority','runtime_or_mcp_restart_allowed')}}
    approval={'scope':scope,'scope_sha256':n.digest(scope),'owner_oid':n.OWNER_OID}
    path=record/'approval.json';path.write_bytes(n.canonical(approval))
    return root, path, approval, binding


def test_only_exact_verified_recovery_binding_is_nonoperative_metadata(pending,monkeypatch):
    from tools import rollback_retention_plan as p
    x=pending;root,path,approval,binding=_scheduler_reference(x,monkeypatch)
    old=x.path.read_bytes();refresh=path.read_bytes()
    for candidate in ('1'*40,'2'*40):
        record=root/candidate/x.release;record.mkdir(parents=True)
        prior=deepcopy(approval);prior['scope']['policy']['candidate_sha']=candidate
        prior['scope_sha256']=n.digest(prior['scope']);(record/'approval.json').write_bytes(n.canonical(prior))
    assert n.scan_references(vars(p),[x.target],roots=(root,),current_record=x.record)=={x.target['id']}
    assert n.scan_references(vars(p),[x.target],roots=(root,),current_record=x.record,
                             recovery_binding=binding)==set()
    assert n.scan_references(vars(p),[x.target],roots=(root,),current_record=None,
                             recovery_binding=binding)=={x.target['id']}
    assert x.path.read_bytes()==old and path.read_bytes()==refresh
    (root/'foreign.json').write_bytes(n.canonical({'container':x.target['id']}))
    assert n.scan_references(vars(p),[x.target],roots=(root,),current_record=x.record,
                             recovery_binding=binding)=={x.target['id']}


@pytest.mark.parametrize('fault',['wrong_owner','scope_digest','foreign_binding','other_authority',
    'other_reference','foreign_source','wrong_release','wrong_manifest','wrong_release_scope',
    'not_upgrade','terminal_original','expired_original','changed_original'])
def test_recovery_reference_classification_fails_closed(pending,monkeypatch,fault):
    from tools import rollback_retention_plan as p
    x=pending;root,path,a,binding=_scheduler_reference(x,monkeypatch);s=a['scope']
    if fault=='wrong_owner':a['owner_oid']='foreign'
    elif fault=='foreign_binding':s['approved_inflight_retention']['original_approval_sha256']='f'*64
    elif fault=='other_authority':s['provider_writes']=True
    elif fault=='other_reference':s['operative_rollback']=x.target['name']
    elif fault=='foreign_source':s['policy']['candidate_sha']='f'*40
    elif fault=='wrong_release':s['release_id']='release-'+'f'*16
    elif fault=='wrong_manifest':s['manifest_sha256']='f'*64
    elif fault=='wrong_release_scope':s['release_scope_sha256']='f'*64
    elif fault=='not_upgrade':s['existing_review_upgrade']=False
    elif fault=='terminal_original':(x.record/'result.json').write_bytes(b'{}')
    elif fault=='expired_original':monkeypatch.setattr(n,'now',lambda:datetime.fromisoformat(x.approval['approved_at'])+timedelta(hours=9))
    elif fault=='changed_original':
        x.approval['approved_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        x.path.write_bytes(n.canonical(x.approval))
    a['scope_sha256']='f'*64 if fault=='scope_digest' else n.digest(s)
    path.write_bytes(n.canonical(a))
    assert n.scan_references(vars(p),[x.target],roots=(root,),current_record=x.record,
                             recovery_binding=binding)=={x.target['id']}


def _aborted_successor(pending,monkeypatch):
    x=pending
    x.scope['installation_targets']=[x.target['name']]
    x.scope['historical_sibling_successors']={
        'version':'1.0','mode':'terminal-root-history-replaced-by-exact-cold-archive',
        'references_by_target':{x.target['id']:[{'record':'historical-predecessor'}]},
        'original_ids_recreated':False,'root_cold_restore_before_retirement':True,
        'requires_fresh_owner_scope':True}
    x.approval['scope_sha256']=n.digest(x.scope)
    x.path.write_bytes(n.canonical(x.approval))
    root,path,approval,binding=_scheduler_reference(x,monkeypatch)
    result={'schema_version':'1.0','scope_sha256':x.approval['scope_sha256'],
            'release_id':x.release,'status':'historical_rollback_retention_aborted_before_removal',
            'approval_sha256':n.digest(x.approval),
            'verified_original_ids_sha256':n.digest(x.scope['plan']['before_ids']),
            'removed':0,'provider_writes':False,'production_release_approved':False}
    result_path=x.record/'result.json'
    result_path.write_bytes(n.canonical(result))
    monkeypatch.setattr(n,'now',lambda:datetime.fromisoformat(x.approval['approved_at'])+timedelta(hours=9))
    return x,root,path,approval,binding,result_path,result


def test_expired_attempt_terminal_metadata_no_longer_blocks_fresh_exact_successor(pending,monkeypatch):
    from tools import rollback_retention_plan as p
    x,root,path,approval,binding,result_path,result=_aborted_successor(pending,monkeypatch)
    original=x.path.read_bytes(); terminal=result_path.read_bytes(); scheduler=path.read_bytes()
    roots=(x.ledger,root)
    assert n.scan_references(vars(p),[x.target],roots=roots)=={x.target['id']}
    proposal={}
    assert n.scan_references(vars(p),[x.target],roots=roots,historical_successor_review=proposal)==set()
    # Aborted records supply no verified retained-sibling predecessor and
    # cannot authorize retirement; the fresh planner still requires those.
    assert proposal=={}
    assert n.pending_exact_retention_recovery(x.p,x.release,x.current,
        manifest_sha256=x.manifest_hash,expected_source_files=set(x.files)) is None
    assert x.path.read_bytes()==original and result_path.read_bytes()==terminal and path.read_bytes()==scheduler
    (root/'foreign.json').write_bytes(n.canonical({'operative_id':x.target['id']}))
    assert n.scan_references(vars(p),[x.target],roots=roots,historical_successor_review={})=={x.target['id']}


@pytest.mark.parametrize('fault',['pending','completed_removal','wrong_owner','wrong_scope_digest',
    'foreign_binding','foreign_manifest','foreign_release_scope','wrong_source','provider_write',
    'retirement_authority','other_reference','archive_missing','result_tampered','foreign_proof_value',
    'foreign_proof_key'])
def test_terminal_aborted_metadata_classification_fails_closed(pending,monkeypatch,fault):
    from tools import rollback_retention_plan as p
    x,root,path,a,binding,result_path,result=_aborted_successor(pending,monkeypatch)
    s=a['scope']
    roots=(root,)
    if fault=='pending':result_path.unlink()
    elif fault=='completed_removal':
        result['status']='historical_rollback_capacity_verified'
        result_path.write_bytes(n.canonical(result))
    elif fault=='wrong_owner':a['owner_oid']='foreign'
    elif fault=='foreign_binding':s['approved_inflight_retention']['original_approval_sha256']='f'*64
    elif fault=='foreign_manifest':s['manifest_sha256']='f'*64
    elif fault=='foreign_release_scope':s['release_scope_sha256']='f'*64
    elif fault=='wrong_source':s['policy']['candidate_sha']='f'*40
    elif fault=='provider_write':s['provider_writes']=True
    elif fault=='retirement_authority':s['retirement_authorized']=True
    elif fault=='other_reference':s['operative_rollback']=x.target['name']
    elif fault=='archive_missing':
        (x.archive/x.source/x.release/x.target['id']).rmdir()
    elif fault=='result_tampered':
        result['removed']=1
        result_path.write_bytes(n.canonical(result))
    elif fault in ('foreign_proof_value','foreign_proof_key'):
        refs=x.scope['historical_sibling_successors']['references_by_target']
        if fault=='foreign_proof_value':refs[x.target['id']].append({'foreign':x.target['name']})
        else:refs['foreign-'+x.target['id']]=[{'record':'unrelated'}]
        x.approval['scope_sha256']=n.digest(x.scope)
        result['scope_sha256']=x.approval['scope_sha256']
        result['approval_sha256']=n.digest(x.approval)
        x.path.write_bytes(n.canonical(x.approval))
        result_path.write_bytes(n.canonical(result))
        roots=(x.ledger,)
    a['scope_sha256']='f'*64 if fault=='wrong_scope_digest' else n.digest(s)
    path.write_bytes(n.canonical(a))
    if fault=='result_tampered':
        with pytest.raises(PermissionError,match='ABORTED_RETENTION_RECEIPT'):
            n.scan_references(vars(p),[x.target],roots=roots,historical_successor_review={})
    # The fixture mocks native directory custody; make missing archive fail
    # as it does through the real private_directory() port.
    elif fault=='archive_missing':
        monkeypatch.setattr(n,'private_directory',lambda path,native,**kwargs:
            n.need(Path(path).is_dir(),'PRIVATE_DIRECTORY_CUSTODY'))
        with pytest.raises(PermissionError,match='PRIVATE_DIRECTORY_CUSTODY'):
            n.scan_references(vars(p),[x.target],roots=roots,historical_successor_review={})
    else:
        assert n.scan_references(vars(p),[x.target],roots=roots,historical_successor_review={})=={x.target['id']}
