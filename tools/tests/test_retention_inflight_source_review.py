"""Protected-main continuity on exact reviewed source, no provider calls."""
import subprocess
from pathlib import Path
from types import SimpleNamespace
import pytest
from tools import pmv4_e_engineering_manager_install as manager


def run(*args,cwd=None):
    return subprocess.check_output(["/usr/bin/git",*map(str,args)],cwd=cwd)


def setup_checkout(tmp_path,monkeypatch,*,protected_change=False):
    repo=tmp_path/"repository";repo.mkdir()
    run('init','-q',repo)
    run('config','user.email','test@example.invalid',cwd=repo)
    run('config','user.name','Review Fixture',cwd=repo)
    run('remote','add','origin','https://github.com/al-teamaot-com/jason.git',cwd=repo)
    upstream=Path(__file__).resolve().parents[2]
    for name in manager.RETENTION_SOURCE_FILES:
        target=repo/name;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((upstream/name).read_bytes())
    run('add','.','-A',cwd=repo)
    run('commit','-q','-m','Signed baseline fixture',cwd=repo)
    original=run('rev-parse','HEAD',cwd=repo).decode().strip()
    checkout=tmp_path/"exact-source"
    run('worktree','add','-q','--detach',checkout,original,cwd=repo)
    if protected_change:
        file=repo/'tools/rollback_retention_native.py'
        file.write_bytes(file.read_bytes()+b'\n# deliberate protected change\n')
    else:
        file=repo/'docs/parallel-unrelated.md'
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text('Unrelated documentation addition\n')
    run('add','.','-A',cwd=repo)
    run('commit','-q','-m','Parallel change',cwd=repo)
    latest=run('rev-parse','HEAD',cwd=repo).decode().strip()
    monkeypatch.setattr(manager,'REPO',checkout)
    checked=[]
    def git(repo,*args):
        return run('-C',repo,*args)
    def ci(revision):
        checked.append(revision)
        return {'candidate_sha':revision,'protected_main':latest,
                'protected_main_ancestor':True,'required_ci_passed':True}
    helper={'load_pinned_attestor':lambda *a,**k:{'verify_ci':ci},
            'paginate_required_checks':lambda *a,**k:None,'SOURCE':tmp_path/'fixture-ci'}
    def command(args,**kwargs):
        if args[-3:] == ['/usr/bin/git','ls-remote','https://github.com/al-teamaot-com/jason.git']:
            raise AssertionError('git ref argument omitted')
        assert args[-4:]==['/usr/bin/git','ls-remote',
                             'https://github.com/al-teamaot-com/jason.git','refs/heads/main']
        return (latest+'\trefs/heads/main\n').encode()
    p={'git':git,'NATIVE':tmp_path/'native',
       'native_code':lambda *a,**kw:helper,
       'command':command,'USER':[],
       'read':lambda path,uid,source=False:Path(path).read_bytes()}
    return SimpleNamespace(p=p,original=original,latest=latest,checked=checked)


def test_unrelated_main_merge_preserves_only_inflight_review(tmp_path,monkeypatch):
    x=setup_checkout(tmp_path,monkeypatch)
    with pytest.raises(PermissionError,match='CURRENT_MAIN_CI_NOT_EXACT'):
        manager.source_review(x.original,x.p,source_files=manager.RETENTION_SOURCE_FILES,
                              operation_profile='rollback-retention-v1')
    result=manager.source_review(x.original,x.p,source_files=manager.RETENTION_SOURCE_FILES,
        operation_profile='rollback-retention-v1',inflight_continuation=True)
    assert set(result)==manager.RETENTION_SOURCE_FILES
    assert x.checked[-2:]==[x.original,x.latest]


def test_inflight_review_denies_newly_changed_protected_files(tmp_path,monkeypatch):
    x=setup_checkout(tmp_path,monkeypatch,protected_change=True)
    with pytest.raises(PermissionError,match='SOURCE_CONTINUITY_REVIEWED_FILES_CHANGED'):
        manager.source_review(x.original,x.p,source_files=manager.RETENTION_SOURCE_FILES,
            operation_profile='rollback-retention-v1',inflight_continuation=True)


def test_continuation_never_expands_other_source_review_profiles(monkeypatch):
    with pytest.raises(PermissionError,match='UNAUTHORIZED_SOURCE_CONTINUATION'):
        manager.source_review('a'*40,{'git':lambda *args:pytest.fail('No Git read allowed')},
            operation_profile='engineering-retirement-v1',inflight_continuation=True)
