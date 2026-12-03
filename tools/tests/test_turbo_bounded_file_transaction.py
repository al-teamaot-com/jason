"""Seven fixed Root assets only: exact transition and deterministic reverse."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from tools import owner_objective_bounded_engineering_release as native


def resources():
    paths=native.bounded_target_order()
    before={path:None for path in paths}
    before[native.manager.BOUNDED_REVIEW_WORKER]=(
        b'current safe worker',1000,1000,0o700)
    after={path:(bytes([65+i])*60,
                 1000 if path==native.manager.BOUNDED_REVIEW_WORKER else 0,
                 1000 if path==native.manager.BOUNDED_REVIEW_WORKER else 0,
                 0o700 if path==native.manager.BOUNDED_REVIEW_WORKER
                 else 0o644 if path.suffix in ('.timer','.service')
                 else 0o444)
           for i,path in enumerate(paths)}
    return before,after


def fake_held_io(initial,fail_after=None):
    disk=deepcopy(initial)
    log=[]
    def snapshot(path):
        return disk[path]
    def atomic_replace(path,expected,value):
        assert disk[path]==expected
        if fail_after is not None and len(log)>=fail_after:
            raise OSError('SIMULATED_ATOMIC_WRITE_FAILURE')
        disk[path]=value
        log.append(path)
    return disk,log,snapshot,atomic_replace


def test_exact_transaction_and_idempotent_retained_recovery_without_extra_paths():
    before,after=resources()
    disk,log,snapshot,write=fake_held_io(before)
    changed=native.transition_bounded_image_set(
        before=before,after=after,snapshot=snapshot,
        atomic_replace=write)
    assert tuple(changed)==native.bounded_target_order()
    assert disk==after
    assert len(log)==7
    assert native.transition_bounded_image_set(
        before=before,after=after,snapshot=snapshot,atomic_replace=write,
        recovering=True)==()
    assert len(log)==7
    reversed_files=native.rollback_bounded_image_set(
        before=before,after=after,snapshot=snapshot,atomic_replace=write)
    assert tuple(reversed_files)==tuple(reversed(native.bounded_target_order()))
    assert disk==before
    assert native.rollback_bounded_image_set(
        before=before,after=after,snapshot=snapshot,atomic_replace=write)==()


@pytest.mark.parametrize('fail_after',range(7))
def test_every_premature_write_failure_has_exact_reviewed_rollback(fail_after):
    before,after=resources()
    disk,log,snapshot,write=fake_held_io(before,fail_after)
    with pytest.raises(OSError,match='SIMULATED'):
        native.transition_bounded_image_set(
            before=before,after=after,snapshot=snapshot,atomic_replace=write)
    assert len(log)==fail_after
    restore=lambda path,old,new:disk.__setitem__(path,new)
    changed=native.rollback_bounded_image_set(
        before=before,after=after,snapshot=snapshot,
        atomic_replace=restore)
    assert len(changed)==fail_after
    assert disk==before


def test_interrupted_authorized_transaction_may_only_resume_existing_reviewed_images():
    before,after=resources()
    disk,log,snapshot,write=fake_held_io(before)
    disk[native.bounded_target_order()[0]]=after[native.bounded_target_order()[0]]
    disk[native.bounded_target_order()[1]]=after[native.bounded_target_order()[1]]
    with pytest.raises(PermissionError,match='FOREIGN_BOUND_TRANSACTION_BEFORE'):
        native.transition_bounded_image_set(
            before=before,after=after,snapshot=snapshot,atomic_replace=write)
    changed=native.transition_bounded_image_set(
        before=before,after=after,snapshot=snapshot,atomic_replace=write,
        recovering=True)
    assert len(changed)==5
    assert disk==after


def test_unapproved_extra_root_target_denied_before_any_mutation():
    before,after=resources()
    disk,log,snapshot,write=fake_held_io(before)
    before['/etc/foreign']=None
    with pytest.raises(PermissionError,match='EXACT_BOUND_TRANSACTION_IMAGE_SET'):
        native.transition_bounded_image_set(
            before=before,after=after,snapshot=snapshot,atomic_replace=write)
    assert not log and len(disk)==7
    del before['/etc/foreign']
    after['/etc/foreign']='changed'
    with pytest.raises(PermissionError,match='EXACT_ROOT_ROLLBACK_IMAGE_SET'):
        native.rollback_bounded_image_set(
            before=before,after=after,snapshot=snapshot,atomic_replace=write)
    assert not log


@pytest.mark.parametrize('path_offset',[0,1,4,6])
def test_foreign_root_file_denies_any_rollback_recovery(path_offset):
    before,after=resources()
    disk,log,snapshot,write=fake_held_io(before)
    disk[native.bounded_target_order()[path_offset]]=b'foreign change'
    with pytest.raises(PermissionError,match='FOREIGN_BOUND_TRANSACTION_ROLLBACK'):
        native.rollback_bounded_image_set(
            before=before,after=after,snapshot=snapshot,atomic_replace=write)
    assert not log
