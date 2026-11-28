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
