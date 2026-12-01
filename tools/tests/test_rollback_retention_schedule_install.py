from copy import deepcopy
import json
from unittest.mock import Mock
import pytest
from tools import rollback_retention_schedule_install as s


def fixture():
    paths={k:v[0] for k,v in s.REPLACE.items()}
    pins={k:s.raw_digest(k.encode()) for k in paths}
    original={"schema_version":"3.0","source_sha":"a"*40,"file_sha256":{**pins,"other":"b"*64}}
    values={s.POLICY:(json.dumps(original).encode(),0,0,0o600)}
    values.update({paths[k]:(k.encode(),0,0,0o444) for k in paths})
    code={v[1]:("reviewed-"+k).encode() for k,v in {**s.NEW,**s.REPLACE}.items()}
    calls=[]
    def replace(path,before,after,_):
        assert values.get(path)==before
        calls.append(path)
        if after is None:values.pop(path,None)
        else:values[path]=after
    ops={"snapshot":lambda p:values.get(p),"image":lambda raw,uid,mode:(raw,uid,uid,mode),
         "replace_exact":replace,"cleanup_staged":lambda *_:None}
    return original,values,code,calls,ops


def test_projection_preserves_base_pins_and_adds_exact_assessment_artifacts():
    policy,values,code,calls,ops=fixture()
    before,after=s.project_images(policy,code,ops)
    assert not calls
    assert all(before[v[0]] is None for v in s.NEW.values())
    updated=json.loads(after[s.POLICY][0])
    assert updated["source_sha"]==policy["source_sha"]
    assert updated["file_sha256"]["other"]==policy["file_sha256"]["other"]
    assert set(updated["file_sha256"])==set(policy["file_sha256"])|set(s.NEW)
    assert all(updated["file_sha256"][k]==s.raw_digest(code[v[1]]) for k,v in {**s.NEW,**s.REPLACE}.items())
    s.replace_images(before,after,ops,{"rename_noreplace":None})
    assert calls[-1]==s.POLICY
    assert all(values.get(k)==v for k,v in after.items())
    s.replace_images(before,after,ops,{"rename_noreplace":None},restore=True)
    assert all(values.get(k)==v for k,v in before.items())


def test_unknown_file_prevents_any_replacement_and_partial_exact_can_restore():
    policy,values,code,calls,ops=fixture()
    before,after=s.project_images(policy,code,ops)
    first=next(iter(s.NEW.values()))[0]
    values[first]=after[first]
    other=next(iter(s.REPLACE.values()))[0]
    values[other]=(b"foreign",0,0,0o444)
    with pytest.raises(PermissionError,match="FOREIGN_FILE"):
        s.replace_images(before,after,ops,{"rename_noreplace":None},restore=True)
    assert not calls and values[first]==after[first]
    values[other]=before[other]
    s.replace_images(before,after,ops,{"rename_noreplace":None},restore=True)
    assert all(values.get(k)==v for k,v in before.items())


def test_projection_cannot_overwrite_foreign_new_artifact_or_old_pin():
    policy,values,code,calls,ops=fixture()
    first=next(iter(s.NEW.values()))[0]
    values[first]=(b"foreign",0,0,0o444)
    with pytest.raises(PermissionError,match="NEW_FILE_EXISTS"):
        s.project_images(policy,code,ops)
    values.pop(first)
    other=next(iter(s.REPLACE.values()))[0]
    values[other]=(b"changed",0,0,0o444)
    with pytest.raises(PermissionError,match="PRIOR_FILE"):
        s.project_images(policy,code,ops)


def test_existing_pinned_retention_native_upgrades_only_changed_file_and_its_pin():
    policy,values,code,calls,ops=fixture()
    old_install={k:('installed-'+k).encode() for k in s.NEW}
    for key,(path,_) in s.NEW.items():
        values[path]=(old_install[key],0,0,0o444)
        policy['file_sha256'][key]=s.raw_digest(old_install[key])
    values[s.POLICY]=(json.dumps(policy).encode(),0,0,0o600)
    # Main contains unrelated reviewed controller changes; the existing
    # retention upgrade must not install them or change their native pins.
    for key,(path,source) in s.REPLACE.items():
        assert code[source] != values[path][0]
    for key,(path,_) in s.NEW.items():
        if key != 'retention_review_native':
            code[s.NEW[key][1]]=old_install[key]
    before,after=s.project_images(policy,code,ops)
    changed=[k for k in before if before[k]!=after[k]]
    assert set(changed)=={s.NEW['retention_review_native'][0],s.POLICY}
    for path,_ in s.REPLACE.values():
        assert before[path] == after[path] == values[path]
    assert json.loads(after[s.POLICY][0])['file_sha256']=={
        **policy['file_sha256'], 'retention_review_native':s.raw_digest(code[s.NEW['retention_review_native'][1]])}
    s.replace_images(before,after,ops,{'rename_noreplace':None})
    assert calls==[s.NEW['retention_review_native'][0],s.POLICY]
    s.replace_images(before,after,ops,{'rename_noreplace':None},restore=True)
    assert set(values)==set(before) and all(values[key]==before[key] for key in before)


def test_existing_pinned_upgrade_fails_closed_for_partial_or_modified_modules():
    policy,values,code,calls,ops=fixture()
    first=next(iter(s.NEW))
    policy['file_sha256'][first]=s.raw_digest(b'old')
    values[s.NEW[first][0]]=(b'old',0,0,0o444)
    values[s.POLICY]=(json.dumps(policy).encode(),0,0,0o600)
    with pytest.raises(PermissionError,match='PRIOR_CLOSURE'):
        s.project_images(policy,code,ops)
    for key,(path,_) in s.NEW.items():
        policy['file_sha256'][key]=s.raw_digest(b'old-'+key.encode())
        values[path]=(b'old-'+key.encode(),0,0,0o444)
    values[s.POLICY]=(json.dumps(policy).encode(),0,0,0o600)
    values[s.NEW[first][0]]=(b'foreign',0,0,0o444)
    with pytest.raises(PermissionError,match='PRIOR_FILE'):
        s.project_images(policy,code,ops)
    assert not calls


def test_postowner_transient_readback_recovers_without_second_authentication():
    failures=["ENGINEERING_MANAGER_INSTALL_PIPELINE_READBACK_NOT_CLEAN",
              "PMV4_PROTECTED_PRODUCTION_BREAKER_OPEN",
              "PMV4_PRODUCTION_DRIFT_NOT_CLEAR"]
    clock=[0.0]
    attempts=[]
    sleeps=[]
    def check():
        attempts.append(clock[0])
        if failures:
            raise PermissionError(failures.pop(0))
        return {'status':'exact_immutable_owner_receipt_verified'}
    def sleep(seconds):
        sleeps.append(seconds)
        clock[0]+=seconds
    assert s.continue_once_authenticated_with_healthy_gate(check,
        clock=lambda:clock[0],sleep=sleep,maximum_seconds=120)=={
        'status':'exact_immutable_owner_receipt_verified'}
    assert len(attempts)==4 and len(sleeps)==3 and all(x==10 for x in sleeps)


@pytest.mark.parametrize('error',["RETENTION_SCHEDULER_APPROVED_SCOPE_CHANGED",
    "ENGINEERING_MANAGER_INSTALL_APPROVED_SOURCE_CHANGED",
    "PMV4_COORDINATED_HOST_ANCHOR_DRIFT",
    "RETENTION_SCHEDULER_INSTALLED_CODE_CHANGED",
    "RETENTION_SCHEDULER_TARGET_SET",
    "ENGINEERING_MANAGER_INSTALL_CURRENT_MAIN_CI_NOT_EXACT",
    "unexpected unsafe error",
])
def test_postowner_never_retries_other_denials(error):
    times=[]
    def check():
        times.append(True)
        raise PermissionError(error)
    with pytest.raises(PermissionError,match=error):
        s.continue_once_authenticated_with_healthy_gate(check,
            clock=lambda:0,sleep=lambda _:pytest.fail('Unsafe retry'))
    assert times==[True]


def test_postowner_retry_window_exhausts_without_reauth_or_weakened_gate():
    clock=[0.0]
    calls=[]
    def check():
        calls.append(clock[0])
        raise PermissionError('ENGINEERING_MANAGER_INSTALL_PIPELINE_READBACK_NOT_CLEAN')
    def sleep(seconds):
        clock[0]+=seconds
    with pytest.raises(PermissionError,match='PIPELINE_READBACK_NOT_CLEAN'):
        s.continue_once_authenticated_with_healthy_gate(check,
            clock=lambda:clock[0],sleep=sleep,maximum_seconds=16)
    assert calls==[0,10,16]


def test_postowner_rejects_excessive_windows_and_missing_callback():
    for span in (0,-1,1201,1.5,None):
        with pytest.raises(PermissionError,match='POST_OWNER_RETRY_BOUNDS'):
            s.continue_once_authenticated_with_healthy_gate(lambda:True,maximum_seconds=span)
    with pytest.raises(PermissionError,match='POST_OWNER_RETRY_BOUNDS'):
        s.continue_once_authenticated_with_healthy_gate(None)


def test_authenticated_retry_is_only_after_exact_owner_proof_and_before_root_receipt():
    from pathlib import Path
    source=Path(s.__file__).read_text()
    before=source.index('actor=n["owner"](scope)')
    owner=source.index('need(actor==OWNER,"OWNER_IDENTITY")',before)
    retry=source.index('continue_once_authenticated_with_healthy_gate(finalize_approved_scope_only_when_healthy)',owner)
    receipt=source.index('retention["immutable_record"](n,record/"approval.json",signed)',owner)
    assert before<owner<receipt<retry
    assert 'need(make_scope(guard)==scope,"APPROVED_SCOPE_CHANGED")' in source[owner:retry]
    assert 'need(verify_source()==code,"APPROVED_SOURCE_CHANGED")' in source[owner:retry]
    assert 'wait_fresh()' in source[owner:retry]
    assert source.count('actor=n["owner"](scope)')==1
