"""Governed transaction boundary with fake local filesystem, never production."""
from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import owner_objective_bounded_engineering_release as native
from tools.tests.test_turbo_bounded_file_transaction import resources
from tools.tests.test_turbo_bounded_native_objective import valid_signed_images


def host_environment(monkeypatch,*,fail_after=None,fail_at=None):
    before,after=resources()
    disk=deepcopy(before)
    events=[]
    from tools import owner_objective_maintenance_anchor as anchor
    monkeypatch.setattr(anchor,'verify_review_source',
                        lambda *args,**kwargs:events.append(
                            ('review','protected_main_ci')))
    host=object.__new__(native.BoundedReviewNativeHost)
    host.plan=SimpleNamespace(digest='a'*64,source_sha='b'*40,reviewed_sha='d'*40)
    host._held=True
    host._own_reference={'claim_id':'c'*64}
    host._journal_adapter=None
    reference=host._own_reference
    intent={
        'scope_sha256':host.plan.digest,
        'original_signed_claim':reference,
        'protected_peers_before':{},
    }
    def record(plan,suffix,payload):
        if fail_at=='journal' and suffix=='intent':
            raise OSError('SIMULATED_JOURNAL_WRITE_FAILURE')
        events.append(('record',suffix))
        if suffix=='intent':
            intent.update(payload)
    def systemctl(*args):
        events.append(('systemctl',' '.join(args)))
        if fail_at=='start' and args[:2]==('start','jason-bounded-engineering-review.timer'):
            raise OSError('SIMULATED_TIMER_START_FAILURE')
        return b''
    def write(path,bef,aft):
        events.append(('write',str(path)))
        if disk[path]!=bef:
            raise ValueError('CAS_FAILED')
        if fail_after is not None and len([x for x in events if x[0]=='write'])>fail_after:
            raise OSError('SIMULATED_SOURCE_WRITE_FAILURE')
        disk[path]=aft
    monkeypatch.setattr(host,'_io_before',lambda plan:before)
    monkeypatch.setattr(host,'_signed_after',lambda *args,**kwargs:after)
    monkeypatch.setattr(host,'_signed_images_intent',lambda *args,**kwargs:intent)
    monkeypatch.setattr(host,'_record',record)
    monkeypatch.setattr(host,'_path',lambda plan,suffix:Path('/var/fake')/(suffix+'.json'))
    monkeypatch.setattr(native.install,'read',lambda path,*args,**kwargs:native.canonical(intent))
    monkeypatch.setattr(host,'_root_policy_parent',
                        lambda:events.append(('create','policy_dir')))
    monkeypatch.setattr(host,'_stop_owned_timer_and_service',
                        lambda:events.append(('stop','only_bounded_units')))
    monkeypatch.setattr(host,'_restore_policy_parent',
                        lambda plan:events.append(('remove','policy_dir')))
    monkeypatch.setattr(native.manager,'snapshot',lambda path:disk[path])
    monkeypatch.setattr(host,'_write',write)
    monkeypatch.setattr(host,'_installed_timer',
                        lambda *,active:events.append(('timer_probe',active)) or {
                            'ActiveState':'active' if active else 'inactive'})
    monkeypatch.setattr(host,'_verify_after',
                        lambda *args,**kwargs:events.append(('verify','after')) or {
                            'status':'bounded_engineering_activation_verified',
                            'scope_sha256':host.plan.digest,
                            'source_sha':host.plan.source_sha})
    monkeypatch.setattr(native.install,'systemctl',systemctl)
    monkeypatch.setattr(native.os.path,'lexists',
                        lambda path: True if str(path).endswith('intent.json') else False)
    return host,reference,before,after,disk,events


def test_signed_native_release_durable_intent_before_any_root_or_timer_mutation(monkeypatch):
    host,reference,before,after,disk,events=host_environment(monkeypatch)
    result=host.deploy(host.plan,reference)
    assert result['status']=='bounded_engineering_activation_verified'
    assert disk==after
    assert events[0]==('review','protected_main_ci')
    assert events[1]==('record','intent')
    assert events[2]==('create','policy_dir')
    assert events[-1]==('record','result')
    assert events.index(('systemctl','start jason-bounded-engineering-review.timer'))            > events.index(('write',str(native.manager.BOUNDED_REVIEW_RECEIPT)))


def test_unsaved_original_teams_intent_denies_first_root_mutation(monkeypatch):
    host,reference,before,after,disk,events=host_environment(
        monkeypatch,fail_at='journal')
    with pytest.raises(OSError,match='SIMULATED_JOURNAL'):
        host.deploy(host.plan,reference)
    assert disk==before
    assert not [event for event in events if event[0] in (
        'write','systemctl','create')]


@pytest.mark.parametrize('fail_after',range(7))
def test_atomic_source_install_failure_rolls_back_all_original_images(
    monkeypatch,fail_after
):
    host,reference,before,after,disk,events=host_environment(
        monkeypatch,fail_after=fail_after)
    # Simulate write error only on forward progress, not Root rollback.
    original=host._write
    rollback_state={'restoring':False}
    def bounded_write(path,bef,aft):
        if aft==before[path]:
            disk[path]=aft
            events.append(('restore',str(path)))
        else:
            original(path,bef,aft)
    monkeypatch.setattr(host,'_write',bounded_write)
    with pytest.raises(OSError,match='SIMULATED_SOURCE_WRITE'):
        host.deploy(host.plan,reference)
    assert disk==before
    assert ('record','rollback') in events
    assert ('remove','policy_dir') in events


def test_timer_activation_failure_after_all_source_files_still_rolls_back(
    monkeypatch
):
    host,reference,before,after,disk,events=host_environment(
        monkeypatch,fail_at='start')
    original=host._write
    def bounded_write(path,bef,aft):
        if aft==before[path]:
            disk[path]=aft
            events.append(('restore',str(path)))
        else:
            original(path,bef,aft)
    monkeypatch.setattr(host,'_write',bounded_write)
    with pytest.raises(OSError,match='SIMULATED_TIMER_START'):
        host.deploy(host.plan,reference)
    assert disk==before
    assert ('record','rollback') in events
    assert ('remove','policy_dir') in events
    assert ('record','result') not in events


def test_stop_on_failure_scopes_exactly_new_bounded_units(monkeypatch):
    host=object.__new__(native.BoundedReviewNativeHost)
    host._held=True
    statuses={
        'jason-bounded-engineering-review.timer':{
            'LoadState':'loaded','ActiveState':'active'},
        'jason-bounded-engineering-review.service':{
            'LoadState':'not-found','ActiveState':'inactive'},
    }
    operations=[]
    monkeypatch.setattr(host,'_status_systemd',lambda name:statuses[name])
    def record(*args):
        operations.append(args)
        statuses[args[1]]['ActiveState']='inactive'
    monkeypatch.setattr(native.install,'systemctl',record)
    host._stop_owned_timer_and_service()
    assert operations==[('stop','jason-bounded-engineering-review.timer')]
    statuses['jason-bounded-engineering-review.service']['LoadState']='foreign'
    with pytest.raises(PermissionError,match='FOREIGN_SYSTEMD_UNIT'):
        host._stop_owned_timer_and_service()


def test_stale_protected_main_ci_denied_before_root_intent(monkeypatch):
    host,reference,before,after,disk,events=host_environment(monkeypatch)
    from tools import owner_objective_maintenance_anchor as anchor
    def denied(*args,**kwargs):
        raise PermissionError('PROTECTED_CI_NOT_CURRENT')
    monkeypatch.setattr(anchor,'verify_review_source',denied)
    with pytest.raises(PermissionError,match='PROTECTED_CI_NOT_CURRENT'):
        host.deploy(host.plan,reference)
    assert disk==before
    assert not [row for row in events if row[0] in ('record','write','create')]
