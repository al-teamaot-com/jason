"""Post-retirement bounded engineering unit plan is inert until signed Root release."""
import copy
import json
from pathlib import Path

import pytest

from tools import pmv4_e_engineering_manager_install as m

REPO=Path(__file__).resolve().parents[2]


def inputs():
    profile=json.loads((REPO/'config/operations/engineering-bounded-admission-v1.json').read_text())
    sources={name:(REPO/name).read_bytes()
             for name in m.BOUNDED_REVIEW_UNITS.values()}
    observed={name:None for name in m.BOUNDED_REVIEW_UNITS}
    guard_source=(REPO/'tools/pmv4_e_bounded_review_guard.py').read_bytes()
    previous={'status':'source_only_postpause_review_not_production_eligible',
              'root_engineering_retirement_preserved':True,
              'original_owner_pause_retired':True,
              'native_installation_route_available':False,
              'production_authority':False,'provider_writes':False}
    return {
        'postpause_review':previous,'bounded_profile':profile,
        'unit_sources':sources,'existing_units':observed,
        'worker_before':b'print("before")\n',
        'worker_after':b'print("after")\n',
        'bounded_guard_source':guard_source,
        'bounded_guard_before':None,
    }


def test_inert_unit_plan_preserves_root_retirement_and_has_no_grant():
    kw=inputs()
    before=copy.deepcopy(kw)
    r=m.build_inert_bounded_engineering_unit_plan(**kw)
    assert kw==before
    assert r['status']=='source_only_disabled_unit_plan_not_root_eligible'
    assert r['stage']=='inert_disabled_only'
    assert r['enable_timer'] is False
    assert r['root_successor_installed'] is False
    assert r['actual_scheduled_cycles_verified']==0
    assert r['root_signed_owner_release_required'] is True
    assert r['production_authority'] is False
    assert r['provider_writes'] is False
    assert r['restart_services'] is False
    assert r['scope_sha256']==m.digest(m.canon({
        key:value for key,value in r.items() if key!='scope_sha256'}))
    assert sorted(r['before'])==sorted(r['after'])
    assert all(value is None for value in r['before'].values())
    assert '/usr/local/lib/jason/pmv4-e-engineering-manager/bounded_review_guard.py' in r['before']
    assert all(name.startswith('/etc/systemd/system/jason-bounded-engineering-review.')
               or name.endswith('/bounded_review_guard.py') for name in r['before'])


@pytest.mark.parametrize('fault',[
    'extra_target','foreign_existing_unit','wrong_profile_mode','multiple_items',
    'broader_phases','source_merge_allowed','production_release_allowed',
    'bad_cycles','bool_cycles','enable_rootless_prod','reinstall_old_timer',
    'missing_root_guard','removed_uid','staged_unit_enabled',
    'extra_execstart','command_preexec','worker_unchanged','worker_blank',
    'foreign_resume_evidence','root_approval_expanded','missing_unit',
    'timer_persistent','override_unit_name','prior_guard_exists',
    'missing_socket_mask','wrong_socket_mask','mask_reset',
    'mutable_guard','bypass_existing_root_manager',
])
def test_inert_plan_rejects_foreign_or_executable_scope(fault):
    kw=inputs()
    service=m.BOUNDED_REVIEW_UNITS['jason-bounded-engineering-review.service']
    timer=m.BOUNDED_REVIEW_UNITS['jason-bounded-engineering-review.timer']
    if fault=='extra_target':
        kw['existing_units']['jason-rogue.timer']=None
    elif fault=='foreign_existing_unit':
        kw['existing_units']['jason-bounded-engineering-review.timer']=b'exists'
    elif fault=='wrong_profile_mode':
        kw['bounded_profile']['mode']='execute'
    elif fault=='multiple_items':
        kw['bounded_profile']['allowed_support_items'].append('SUPPORT-OPS-055')
    elif fault=='broader_phases':
        kw['bounded_profile']['allowed_phases'].append('implementing')
    elif fault=='source_merge_allowed':
        kw['bounded_profile']['source_merge_allowed']=True
    elif fault=='production_release_allowed':
        kw['bounded_profile']['production_release_allowed']=True
    elif fault=='bad_cycles':
        kw['bounded_profile']['max_scheduled_cycles']=3
    elif fault=='bool_cycles':
        kw['bounded_profile']['max_scheduled_cycles']=True
    elif fault=='enable_rootless_prod':
        kw['unit_sources'][service]=kw['unit_sources'][service].replace(
            b'unix:///run/user/1000/docker.sock',b'unix:///var/run/docker.sock')
    elif fault=='reinstall_old_timer':
        kw['unit_sources'][timer]+=b'jason-pmv4-engineering.timer\n'
    elif fault=='missing_root_guard':
        kw['unit_sources'][service]=kw['unit_sources'][service].replace(
            b'bounded_review_guard.py --require-bounded-review',b'bounded_review_guard.py --status')
    elif fault=='removed_uid':
        kw['unit_sources'][service]=kw['unit_sources'][service].replace(
            b'User=al',b'User=root')
    elif fault=='staged_unit_enabled':
        kw['unit_sources'][timer]+=b'[Install]\nWantedBy=timers.target\n'
    elif fault=='extra_execstart':
        kw['unit_sources'][service]+=b'ExecStart=/bin/true\n'
    elif fault=='command_preexec':
        kw['unit_sources'][service]+=b'ExecStartPre=/bin/true\n'
    elif fault=='worker_unchanged':
        kw['worker_after']=kw['worker_before']
    elif fault=='worker_blank':
        kw['worker_after']=b''
    elif fault=='foreign_resume_evidence':
        kw['postpause_review']['root_engineering_retirement_preserved']=False
    elif fault=='root_approval_expanded':
        kw['postpause_review']['production_authority']=True
    elif fault=='missing_unit':
        del kw['unit_sources'][timer]
    elif fault=='timer_persistent':
        kw['unit_sources'][timer]=kw['unit_sources'][timer].replace(
            b'Persistent=false',b'Persistent=true')
    elif fault=='override_unit_name':
        kw['unit_sources'][timer]=kw['unit_sources'][timer].replace(
            b'jason-bounded-engineering-review.service',b'jason-pmv4-engineering.service')
    elif fault=='missing_socket_mask':
        kw['unit_sources'][service]=kw['unit_sources'][service].replace(
            b'InaccessiblePaths=/run/docker.sock\n',b'')
    elif fault=='wrong_socket_mask':
        kw['unit_sources'][service]=kw['unit_sources'][service].replace(
            b'InaccessiblePaths=/run/docker.sock',b'InaccessiblePaths=/tmp')
    elif fault=='mask_reset':
        kw['unit_sources'][service]+=b'InaccessiblePaths=\n'
    elif fault=='prior_guard_exists':
        kw['bounded_guard_before']=b'foreign'
    elif fault=='mutable_guard':
        kw['bounded_guard_source']=b'bad'
    elif fault=='bypass_existing_root_manager':
        kw['bounded_guard_source']=kw['bounded_guard_source'].replace(
            b'base=runpy.run_path(str(base_source))',
            b'base={"status":lambda:{"status":"verified_system_manager"}}')
    with pytest.raises((PermissionError,ValueError,TypeError,KeyError)):
        m.build_inert_bounded_engineering_unit_plan(**kw)


@pytest.mark.parametrize("socket,mode", [
    ("/run/docker.sock", "read"),
    ("/run/docker.sock", "write"),
    ("/var/run/docker.sock", "read"),
    ("/var/run/docker.sock", "write"),
])
def test_bounded_guard_rejects_effective_production_socket_access(monkeypatch,socket,mode):
    from tools import pmv4_e_bounded_review_guard as guard
    import os
    selected = os.R_OK if mode == "read" else os.W_OK
    monkeypatch.setattr(guard.os,"access",lambda path, check: path == socket and check == selected)
    with pytest.raises(PermissionError,match="BOUNDED_PRODUCTION_DOCKER_SOCKET_ACCESS"):
        guard.require_no_production_docker_socket()

def test_bounded_guard_accepts_unreachable_production_socket(monkeypatch):
    from tools import pmv4_e_bounded_review_guard as guard
    monkeypatch.setattr(guard.os,"access",lambda path, check: False)
    guard.require_no_production_docker_socket()
