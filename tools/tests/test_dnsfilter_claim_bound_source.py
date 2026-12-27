"""Claim-bound DNSFilter source staging with disposable synthetic credentials."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import unittest

from tools import provider_secret_lifecycle as lifecycle
from tools import jason_boot_recovery as boot
from tools.pmv4_teams_objective_store import RootObjectiveStore, _atomic_json
from tools.pmv4_teams_objective_admission import TeamsObjectiveDenied


class ClaimBoundSource(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='dnsfilter-stage-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store_dir = root/'objectives'; self.store_dir.mkdir(mode=0o700)
        self.credential_dir = root/'credentials'; self.credential_dir.mkdir(mode=0o700)
        self.source = self.credential_dir/'secret-id'
        self.source.write_text('synthetic-old\n'); self.source.chmod(0o600)
        role = self.credential_dir/'role-id'; role.write_text('synthetic-role\n'); role.chmod(0o600)
        role_patch = patch.object(boot, 'DNSFILTER_ROLE_SOURCE', role)
        role_patch.start(); self.addCleanup(role_patch.stop)
        self.store = RootObjectiveStore(root=self.store_dir, production=False)
        self.approval = 'planapproval-'+'1'*32
        plan = self.store_dir/self.approval; plan.mkdir(mode=0o700)
        args = {'action_id':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                'scope_schema_id':'dnsfilter-identity-recovery-v1', 'candidate_sha':'1'*40,
                'rollback_sha':'2'*40, 'native_profile_sha256':'3'*64,
                'native_verifier_sha256':'6'*64,
                'scope_sha256':'4'*64, 'manifest_sha256':'5'*64,
                'runtime_container_id':'d'*64, 'mcp_container_id':'e'*64}
        self.claim = {'approval_id':self.approval, 'step_index':0, 'claim_id':'a'*64,
                      'plan_fingerprint':'b'*64, 'owner_evidence_sha256':'c'*64,
                      'step_material':{'capability_name':'identity.dnsfilter.recover',
                                       'capability_version':'1.0.0','arguments':args}}
        intent = {'schema_version':'1.0','approval_id':self.approval,'step_index':0,
                  'claim_id':'a'*64,'plan_fingerprint':'b'*64,'owner_evidence_sha256':'c'*64,
                  'capability_name':'identity.dnsfilter.recover','capability_version':'1.0.0',
                  **{k:v for k,v in args.items() if k not in ('runtime_container_id','mcp_container_id')},
                  'status':'creation_reserved_outcome_unknown'}
        _atomic_json(plan/'claim-0.json',self.claim)
        _atomic_json(plan/'dnsfilter-create-intent-0.json',intent)
        spec = dict(lifecycle.base.PROVIDERS['dnsfilter'], credential_dir=self.credential_dir,
                    credential_uid=os.getuid(), credential_gid=os.getgid(),
                    credential_dir_mode=0o700, credential_file_mode=0o600)
        self.spec_patch = patch.dict(lifecycle.base.PROVIDERS, {'dnsfilter':spec})
        self.spec_patch.start(); self.addCleanup(self.spec_patch.stop)
        self.lock_held = False
        @contextmanager
        def lock():
            self.assertFalse(self.lock_held)
            self.lock_held = True
            try: yield
            finally: self.lock_held = False
        self.lock_patch = patch.object(boot, 'runtime_recovery_transaction', side_effect=lock)
        self.lock_patch.start(); self.addCleanup(self.lock_patch.stop)
        self.validation_calls = []
        def validate(**kwargs):
            self.assertTrue(self.lock_held)
            self.validation_calls.append(kwargs['secret_id'])
            return True
        self.validation_patch = patch.object(lifecycle, 'verify_dnsfilter_replacement', side_effect=validate)
        self.validation_patch.start(); self.addCleanup(self.validation_patch.stop)
        self.auth_calls = 0

    def reauthorize(self):
        self.assertTrue(self.lock_held)
        self.auth_calls += 1
        return {**self.claim, 'already_verified':False, 'readback_only':True}

    def inode(self):
        info = self.source.stat()
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def stage(self, **kwargs):
        return lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
            reauthorize=self.reauthorize, expected_source_identity=self.inode(), **kwargs)

    def custody(self, generated=None):
        with boot.runtime_recovery_transaction():
            return lifecycle._dnsfilter_custody(self.store, self.claim, self.reauthorize, generated)

    def test_generated_custody_survives_cold_store_and_denies_overwrite(self):
        generated = ('synthetic-secret-id', 'synthetic-accessor')
        result = self.custody(generated)
        self.assertEqual((result['secret_id'], result['accessor']), generated)
        retained = next(self.credential_dir.glob('.dnsfilter-recovery-*-generated'))
        self.assertEqual(retained.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            self.custody(('other-secret', 'other-accessor'))
        self.store = RootObjectiveStore(root=self.store_dir, production=False)
        self.assertEqual(self.custody(), result)
        self.assertEqual(self.source.read_text(), 'synthetic-old\n')

    def test_cold_store_stages_only_retained_generated_identity(self):
        with boot.runtime_recovery_transaction():
            digest, _ = lifecycle._dnsfilter_source_evidence(self.claim['step_material']['arguments'])
        self.claim['step_material']['arguments']['source_evidence_sha256'] = digest
        (self.store_dir/self.approval/'claim-0.json').unlink()
        _atomic_json(self.store_dir/self.approval/'claim-0.json', self.claim)
        self.custody(('synthetic-new', 'synthetic-accessor'))
        self.store = RootObjectiveStore(root=self.store_dir, production=False)
        with patch.object(lifecycle, '_new_secret_id', side_effect=AssertionError('duplicate creation')), \
             patch.object(lifecycle, '_revoke_secret_id_accessor', side_effect=AssertionError('revocation')):
            result = self.stage(use_retained_identity=True)
        self.assertEqual(result['status'], 'source_staged_unverified')
        self.assertEqual(self.source.read_text(), 'synthetic-new\n')
        self.assertEqual(self.validation_calls, ['synthetic-new'])

    def test_cold_stage_denies_source_evidence_drift(self):
        with boot.runtime_recovery_transaction():
            digest, _ = lifecycle._dnsfilter_source_evidence(self.claim['step_material']['arguments'])
        self.claim['step_material']['arguments']['source_evidence_sha256'] = digest
        (self.store_dir/self.approval/'claim-0.json').unlink()
        _atomic_json(self.store_dir/self.approval/'claim-0.json', self.claim)
        self.custody(('synthetic-new', 'synthetic-accessor'))
        (self.credential_dir/'role-id').write_text('different-synthetic-role\n')
        with self.assertRaisesRegex(lifecycle.LifecycleError, 'SOURCE_EVIDENCE_CHANGED'):
            self.stage(use_retained_identity=True)
        self.assertEqual(self.source.read_text(), 'synthetic-old\n')

    def test_generated_custody_interrupted_writes_fail_closed(self):
        for fail_at in (1, 2):
            with self.subTest(fsync=fail_at):
                case = ClaimBoundSource('test_stage_and_conditional_restore_never_claim_service_rollback')
                case.setUp()
                try:
                    actual_fsync = os.fsync
                    count = []
                    def fail(fd):
                        count.append(fd)
                        if len(count) == fail_at:
                            raise OSError('synthetic custody sync failure')
                        return actual_fsync(fd)
                    with patch.object(lifecycle.os, 'fsync', side_effect=fail), \
                         patch.object(lifecycle, '_new_secret_id', side_effect=AssertionError('duplicate creation')), \
                         patch.object(lifecycle, '_revoke_secret_id_accessor', side_effect=AssertionError('revocation')):
                        with self.assertRaisesRegex(OSError, 'synthetic custody'):
                            case.custody(('synthetic-secret-id', 'synthetic-accessor'))
                        with self.assertRaises(FileExistsError):
                            case.custody(('other-secret', 'other-accessor'))
                        case.store = RootObjectiveStore(root=case.store_dir, production=False)
                        self.assertEqual(case.custody()['accessor'], 'synthetic-accessor')
                finally:
                    case.doCleanups()

    def test_generated_custody_rejects_partial_and_wrong_claim(self):
        path = self.credential_dir / ('.dnsfilter-recovery-' + self.claim['claim_id'] + '-generated')
        path.write_text('{'); path.chmod(0o600)
        with self.assertRaisesRegex(lifecycle.LifecycleError, 'CUSTODY_INVALID'):
            self.custody()
        path.write_text('{"schema_version":"1.0","claim_id":"wrong",'
                        '"secret_id":"synthetic","accessor":"synthetic"}')
        with self.assertRaisesRegex(lifecycle.LifecycleError, 'CUSTODY_INVALID'):
            self.custody()

    def test_generated_custody_rejects_untrusted_file_and_changed_claim(self):
        self.custody(('synthetic-new', 'synthetic-accessor'))
        path = next(self.credential_dir.glob('.dnsfilter-recovery-*-generated'))
        path.chmod(0o644)
        with self.assertRaisesRegex(lifecycle.LifecycleError, 'CUSTODY_INVALID'):
            self.custody()
        path.unlink()
        path.symlink_to(self.source)
        with self.assertRaises(OSError):
            self.custody()
        with boot.runtime_recovery_transaction():
            with self.assertRaisesRegex(lifecycle.LifecycleError, 'CLAIM_CHANGED'):
                lifecycle._dnsfilter_custody(self.store, self.claim,
                    lambda: dict(self.claim, claim_id='f'*64))

    def test_snapshot_sync_interruptions_resume_without_duplicate_creation(self):
        for fail_at in (1, 2, 3, 4):
            with self.subTest(fsync=fail_at):
                case = ClaimBoundSource('test_stage_and_conditional_restore_never_claim_service_rollback')
                case.setUp()
                try:
                    actual_fsync = os.fsync
                    count = []
                    def fail(fd):
                        count.append(fd)
                        if len(count) == fail_at:
                            raise OSError('synthetic snapshot sync failure')
                        return actual_fsync(fd)
                    with patch.object(lifecycle.os, 'fsync', side_effect=fail):
                        with self.assertRaisesRegex(OSError, 'synthetic snapshot'):
                            case.stage(replacement='synthetic-new')
                    case.store = RootObjectiveStore(root=case.store_dir, production=False)
                    with patch.object(lifecycle, '_new_secret_id', side_effect=AssertionError('duplicate creation')), \
                         patch.object(lifecycle, '_revoke_secret_id_accessor', side_effect=AssertionError('revocation')):
                        result = case.stage(replacement='synthetic-new')
                    self.assertEqual(result['status'], 'source_staged_unverified')
                    self.assertEqual(case.source.read_text(), 'synthetic-new\n')
                finally:
                    case.doCleanups()
    def test_stage_and_conditional_restore_never_claim_service_rollback(self):
        result = self.stage(replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-new\n')
        self.assertEqual(result['status'],'source_staged_unverified')
        self.assertFalse(result['old_identity_revoked'])
        self.assertFalse(result['component_mounts_verified'])
        snapshot = list(self.credential_dir.glob('.dnsfilter-recovery-*-before'))
        self.assertEqual(len(snapshot),1)
        self.assertEqual(snapshot[0].stat().st_mode & 0o777,0o600)
        self.assertEqual(snapshot[0].read_text(),'synthetic-old\n')
        result = self.stage(rollback=True)
        self.assertEqual(self.source.read_text(),'synthetic-old\n')
        self.assertEqual(result['status'],'source_restored_unverified')
        self.assertEqual(self.validation_calls,['synthetic-new','synthetic-old'])
        self.assertFalse(self.lock_held)

    def test_both_mounts_read_under_original_claim_and_host_lock(self):
        ids = {boot.RUNTIME_CONTAINER:'a'*64, boot.MCP_CONTAINER:'b'*64}
        seen = []
        def observe(component, identity):
            self.assertTrue(self.lock_held)
            seen.append((component,identity))
            return component == boot.RUNTIME_CONTAINER
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',side_effect=observe):
            result = lifecycle.read_dnsfilter_mounts_from_claim(
                store=self.store, claim=self.claim, reauthorize=self.reauthorize,
                expected_source_identity=self.inode(), expected_container_ids=ids)
        self.assertEqual(result['status'],'mounts_not_current')
        self.assertTrue(result['runtime_current'])
        self.assertFalse(result['mcp_current'])
        self.assertFalse(result['native_receipt_verified'])
        self.assertFalse(result['old_identity_revoked'])
        self.assertEqual(seen,[(boot.RUNTIME_CONTAINER,'a'*64),(boot.MCP_CONTAINER,'b'*64)])

    def test_mount_readback_denies_source_drift_and_changed_claim(self):
        ids = {boot.RUNTIME_CONTAINER:'a'*64, boot.MCP_CONTAINER:'b'*64}
        changed = []
        def drift(component, identity):
            if not changed:
                other = self.credential_dir/'foreign'
                other.write_text('foreign\n'); other.replace(self.source)
                changed.append(True)
            return True
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',side_effect=drift):
            with self.assertRaisesRegex(lifecycle.LifecycleError,'SOURCE_IDENTITY_CHANGED'):
                lifecycle.read_dnsfilter_mounts_from_claim(
                    store=self.store, claim=self.claim, reauthorize=self.reauthorize,
                    expected_source_identity=self.inode(), expected_container_ids=ids)
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source):
            with self.assertRaisesRegex(lifecycle.LifecycleError,'CLAIM_CHANGED'):
                lifecycle.read_dnsfilter_mounts_from_claim(
                    store=self.store, claim=self.claim,
                    reauthorize=lambda:dict(self.claim,claim_id='f'*64),
                    expected_source_identity=self.inode(), expected_container_ids=ids)

    def test_mount_receipt_reobserves_claimed_components_without_terminal_success(self):
        seen=[]
        def observe(component, identity):
            self.assertTrue(self.lock_held)
            seen.append((component,identity))
            return True
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',side_effect=observe):
            recorded=lifecycle.record_dnsfilter_mount_observation(
                store=self.store,claim=self.claim,reauthorize=self.reauthorize)
            checked=lifecycle.verify_dnsfilter_mount_observation(
                store=self.store,claim=self.claim,reauthorize=self.reauthorize)
        self.assertEqual(recorded['status'],'mount_observation_recorded_nonterminal')
        self.assertEqual(checked['status'],'mount_observation_rechecked_nonterminal')
        self.assertEqual(seen,[(boot.RUNTIME_CONTAINER,'d'*64),(boot.MCP_CONTAINER,'e'*64)]*2)
        self.assertFalse((self.store_dir/self.approval/'outcome-0.json').exists())

    def test_plan_lock_reentry_fails_closed_without_deadlock_or_mutation(self):
        plan=self.store_dir/self.approval
        with self.store._locked(plan):
            with self.assertRaisesRegex(TeamsObjectiveDenied,'ROOT_PLAN_BUSY'):
                self.stage(replacement='synthetic-new')
            with self.assertRaisesRegex(TeamsObjectiveDenied,'ROOT_PLAN_BUSY'):
                with self.store._locked(plan,nonblocking=True):
                    pass
            self.assertEqual(self.auth_calls,0)
            self.assertEqual(self.source.read_text(),'synthetic-old\n')
        with self.store._locked(plan,nonblocking=True):
            pass

    def test_existing_native_completion_callback_cannot_deadlock_on_plan_lock(self):
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True):
            with self.assertRaisesRegex(TeamsObjectiveDenied,'ROOT_PLAN_BUSY'):
                self.store.complete_from_native_readback(
                    approval_id=self.approval,step_index=0,
                    native_readback=lambda claim: lifecycle.verify_dnsfilter_mount_observation(
                        store=self.store,claim=claim,reauthorize=self.reauthorize))
        self.assertFalse((self.store_dir/self.approval/'outcome-0.json').exists())

    def test_real_plan_and_host_lock_contention_fails_without_deadlock(self):
        from tools.pmv4_host_release_guard import IndependentHostGuard, HostGateDenied
        old=self.store_dir/'old-host.lock'; new=self.store_dir/'new-host.lock'
        old.touch(mode=0o600); new.touch(mode=0o600)
        host_a=IndependentHostGuard(old_lock=old,new_lock=new,production=False)
        host_b=IndependentHostGuard(old_lock=old,new_lock=new,production=False)
        host_ready=threading.Event(); plan_ready=threading.Event(); events=[]; errors=[]
        def host_first():
            try:
                with host_a.host_release_transaction():
                    host_ready.set()
                    if not plan_ready.wait(2): raise AssertionError('plan lock not acquired')
                    with self.store._locked(self.store_dir/self.approval):
                        events.append('host_then_plan')
            except BaseException as exc:
                errors.append(exc)
        def plan_first():
            try:
                if not host_ready.wait(2): raise AssertionError('host lock not acquired')
                with self.store._locked(self.store_dir/self.approval):
                    plan_ready.set()
                    try:
                        with host_b.host_release_transaction():
                            raise AssertionError('unexpected host lock acquisition')
                    except HostGateDenied as exc:
                        if str(exc) != 'PMV4_HOST_TRANSACTION_BUSY': raise
                        events.append('plan_then_host_denied')
            except BaseException as exc:
                errors.append(exc)
        threads=[threading.Thread(target=host_first,daemon=True),
                 threading.Thread(target=plan_first,daemon=True)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(4)
        self.assertFalse(any(thread.is_alive() for thread in threads),'lock contention did not resolve')
        self.assertEqual(errors,[])
        self.assertCountEqual(events,['plan_then_host_denied','host_then_plan'])

    def test_mount_receipt_denies_mismatch_and_changed_source(self):
        path=self.store_dir/self.approval/'dnsfilter-mount-observation-0.json'
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=False):
            with self.assertRaisesRegex(lifecycle.LifecycleError,'MOUNT_NOT_CURRENT'):
                lifecycle.record_dnsfilter_mount_observation(
                    store=self.store,claim=self.claim,reauthorize=self.reauthorize)
        self.assertFalse(path.exists())
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True):
            lifecycle.record_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                        reauthorize=self.reauthorize)
            self.source.write_text('synthetic-odd\n')
            with self.assertRaisesRegex(lifecycle.LifecycleError,'MOUNT_OBSERVATION_CHANGED'):
                lifecycle.verify_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                            reauthorize=self.reauthorize)

    def test_mount_receipt_rejects_role_source_drift(self):
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True):
            lifecycle.record_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                        reauthorize=self.reauthorize)
            (self.credential_dir/'role-id').write_text('synthetic-other-role\n')
            with self.assertRaisesRegex(lifecycle.LifecycleError,'MOUNT_OBSERVATION_CHANGED'):
                lifecycle.verify_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                            reauthorize=self.reauthorize)

    def test_mount_receipt_denies_tampering_and_changed_claim(self):
        import json
        path=self.store_dir/self.approval/'dnsfilter-mount-observation-0.json'
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True):
            lifecycle.record_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                        reauthorize=self.reauthorize)
            receipt=json.loads(path.read_text())
            receipt['claim_id']='f'*64
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(lifecycle.LifecycleError,'MOUNT_OBSERVATION_CHANGED'):
                lifecycle.verify_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                            reauthorize=self.reauthorize)

    def test_ambiguous_receipt_write_is_reobserved_and_fsynced_before_reuse(self):
        path=self.store_dir/self.approval/'dnsfilter-mount-observation-0.json'
        actual_fsync=os.fsync
        calls=[]
        def fail_directory(fd):
            calls.append(fd)
            if len(calls)==2: raise OSError('synthetic receipt directory sync failure')
            return actual_fsync(fd)
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True), \
             patch.object(lifecycle.os,'fsync',side_effect=fail_directory):
            with self.assertRaisesRegex(OSError,'synthetic receipt'):
                lifecycle.record_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                             reauthorize=self.reauthorize)
        self.assertTrue(path.exists())
        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',self.source), \
             patch.object(boot,'dnsfilter_credential_mount_current',return_value=True) as observed, \
             patch.object(lifecycle.os,'fsync',wraps=actual_fsync) as synced:
            result=lifecycle.record_dnsfilter_mount_observation(store=self.store,claim=self.claim,
                                                                reauthorize=self.reauthorize)
        self.assertEqual(result['status'],'mount_observation_recorded_nonterminal')
        self.assertEqual(observed.call_count,2)
        self.assertEqual(synced.call_count,2)

    def test_invalid_replacement_or_old_identity_cannot_replace_source(self):
        lifecycle.verify_dnsfilter_replacement.side_effect = lambda **_: False
        with self.assertRaisesRegex(lifecycle.LifecycleError,'NOT_VERIFIED'):
            self.stage(replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-old\n')
        lifecycle.verify_dnsfilter_replacement.side_effect = lambda **_: True
        self.stage(replacement='synthetic-new')
        lifecycle.verify_dnsfilter_replacement.side_effect = lambda **_: False
        with self.assertRaisesRegex(lifecycle.LifecycleError,'NOT_VERIFIED'):
            self.stage(rollback=True)
        self.assertEqual(self.source.read_text(),'synthetic-new\n')

    def test_foreign_source_and_reauthorization_denied(self):
        stale = self.inode()
        self.source.write_text('foreign\n')
        with self.assertRaisesRegex(lifecycle.LifecycleError,'SOURCE_IDENTITY_CHANGED'):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=self.reauthorize, expected_source_identity=stale, replacement='synthetic-new')
        with self.assertRaisesRegex(lifecycle.LifecycleError,'CLAIM_CHANGED'):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=lambda:dict(self.claim,claim_id='f'*64), expected_source_identity=self.inode(),
                replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'foreign\n')

    def test_same_inode_and_size_modified_source_is_rejected(self):
        stale = self.inode()
        self.source.write_text('synthetic-odd\n')
        current = self.inode()
        self.assertEqual(stale[:3],current[:3])
        self.assertNotEqual(stale,current)
        with self.assertRaisesRegex(lifecycle.LifecycleError,'SOURCE_IDENTITY_CHANGED'):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=self.reauthorize, expected_source_identity=stale, replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-odd\n')

    def test_external_source_change_blocks_rollback(self):
        self.stage(replacement='synthetic-new')
        self.source.write_text('foreign\n')
        with self.assertRaisesRegex(lifecycle.LifecycleError,'SOURCE_CHANGED'):
            self.stage(rollback=True)
        self.assertEqual(self.source.read_text(),'foreign\n')

    def test_changed_claim_after_snapshot_blocks_replacement(self):
        def revoked():
            current = self.reauthorize()
            if self.auth_calls == 4:
                current['claim_id'] = 'f'*64
            return current
        with self.assertRaisesRegex(lifecycle.LifecycleError,'CLAIM_CHANGED'):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=revoked, expected_source_identity=self.inode(), replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-old\n')
        self.assertTrue(list(self.credential_dir.glob('.dnsfilter-recovery-*-before')))

    def test_changed_retained_candidate_blocks_replacement(self):
        def changed():
            current = self.reauthorize()
            if self.auth_calls == 3:
                candidate = next(self.credential_dir.glob('.dnsfilter-recovery-*-candidate'))
                candidate.write_text('foreign\n')
            return current
        with self.assertRaisesRegex(lifecycle.LifecycleError,'RETAINED_IDENTITY_CHANGED'):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=changed, expected_source_identity=self.inode(), replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-old\n')

    def test_failure_after_replace_retains_snapshots_for_conditional_restore(self):
        real_fsync = os.fsync
        def fail_after_replace(fd):
            if self.source.read_bytes() == b'synthetic-new\n':
                raise OSError('synthetic directory sync failure')
            return real_fsync(fd)
        with patch.object(lifecycle.os,'fsync',side_effect=fail_after_replace):
            with self.assertRaisesRegex(OSError,'synthetic'):
                self.stage(replacement='synthetic-new')
        self.assertEqual(self.source.read_text(),'synthetic-new\n')
        self.assertTrue(list(self.credential_dir.glob('.dnsfilter-recovery-*-before')))
        self.assertTrue(list(self.credential_dir.glob('.dnsfilter-recovery-*-candidate')))
        result = self.stage(rollback=True)
        self.assertEqual(result['status'],'source_restored_unverified')
        self.assertEqual(self.source.read_text(),'synthetic-old\n')

    def test_each_durable_write_failure_never_revokes_or_claims_success(self):
        for fail_at in range(1, 8):
            with self.subTest(fsync=fail_at):
                case = ClaimBoundSource('test_stage_and_conditional_restore_never_claim_service_rollback')
                case.setUp()
                try:
                    actual_fsync = os.fsync
                    count = []
                    def fail_selected(fd):
                        count.append(fd)
                        if len(count) == fail_at:
                            raise OSError('synthetic sync failure')
                        return actual_fsync(fd)
                    with patch.object(lifecycle.os,'fsync',side_effect=fail_selected), \
                         patch.object(lifecycle,'_revoke_secret_id_accessor',
                                      side_effect=AssertionError('unexpected revocation')) as revoke:
                        with self.assertRaisesRegex(OSError,'synthetic sync failure'):
                            case.stage(replacement='synthetic-new')
                        revoke.assert_not_called()
                    self.assertEqual(case.source.read_text(),
                        'synthetic-new\n' if fail_at == 7 else 'synthetic-old\n')
                    if fail_at == 7:
                        restored = case.stage(rollback=True)
                        self.assertEqual(restored['status'],'source_restored_unverified')
                        self.assertEqual(case.source.read_text(),'synthetic-old\n')
                finally:
                    case.doCleanups()

    def test_symlink_or_unsafe_mode_denied(self):
        self.source.chmod(0o644)
        with self.assertRaisesRegex(lifecycle.LifecycleError,'FILE_INVALID'):
            self.stage(replacement='synthetic-new')
        self.source.unlink(); self.source.symlink_to(self.credential_dir/'role-id')
        with self.assertRaises(OSError):
            lifecycle.stage_dnsfilter_source_from_claim(store=self.store, claim=self.claim,
                reauthorize=self.reauthorize, expected_source_identity=(0,0,0,0,0), replacement='synthetic-new')


@unittest.skipUnless(os.environ.get('JASON_TEST_BIND_MOUNTS') == '1',
                     'requires explicitly enabled disposable mount namespace')
class InterruptedMountIntegration(TestCase):
    def test_source_and_each_mount_interruption_restore_without_claiming_completion(self):
        unshare = shutil.which('unshare')
        if unshare is None:
            self.skipTest('unshare unavailable')
        script = textwrap.dedent('''
            import os, subprocess
            from pathlib import Path
            from types import SimpleNamespace
            from unittest.mock import patch
            from tools import provider_secret_lifecycle as lifecycle
            from tools import jason_boot_recovery as boot
            from tools.pmv4_teams_objective_store import RootObjectiveStore
            from tools.tests.test_dnsfilter_claim_bound_source import ClaimBoundSource
            def command(*args):
                subprocess.run(args,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            command('mount','--make-rprivate','/')
            for interruption in ('source','runtime','mcp','verified'):
                case=ClaimBoundSource('test_stage_and_conditional_restore_never_claim_service_rollback')
                case.setUp()
                runtime=case.credential_dir/'synthetic-runtime-mount'
                mcp=case.credential_dir/'synthetic-mcp-mount'
                runtime.touch(); mcp.touch()
                role=case.credential_dir/'role-id'
                role_runtime=case.credential_dir/'synthetic-runtime-role'; role_runtime.touch()
                role_mcp=case.credential_dir/'synthetic-mcp-role'; role_mcp.touch()
                for target in (role_runtime,role_mcp): command('mount','--bind',str(role),str(target))
                for target in (runtime,mcp): command('mount','--bind',str(case.source),str(target))
                try:
                    with patch.object(lifecycle,'_revoke_secret_id_accessor',
                                      side_effect=AssertionError('premature revocation')):
                        staged=case.stage(replacement='synthetic-new')
                        assert staged['status']=='source_staged_unverified'
                        assert not lifecycle.mounted_file_matches_source(case.source,runtime)
                        assert not lifecycle.mounted_file_matches_source(case.source,mcp)
                        if interruption in ('runtime','mcp','verified'):
                            command('umount',str(runtime)); command('mount','--bind',str(case.source),str(runtime))
                            assert lifecycle.mounted_file_matches_source(case.source,runtime)
                            assert not lifecycle.mounted_file_matches_source(case.source,mcp)
                        if interruption in ('mcp','verified'):
                            command('umount',str(mcp)); command('mount','--bind',str(case.source),str(mcp))
                            assert lifecycle.mounted_file_matches_source(case.source,runtime)
                            assert lifecycle.mounted_file_matches_source(case.source,mcp)
                        targets={boot.RUNTIME_CONTAINER:runtime,boot.MCP_CONTAINER:mcp}
                        role_targets={boot.RUNTIME_CONTAINER:role_runtime,boot.MCP_CONTAINER:role_mcp}
                        ids={boot.RUNTIME_CONTAINER:'d'*64,boot.MCP_CONTAINER:'e'*64}
                        actual_mount_check=boot.dnsfilter_credential_mount_current
                        def inspect(component):
                            return {'Name':'/'+component,'Id':ids[component],
                                'Image':'sha256:'+'c'*64,
                                'State':{'Running':True,'Pid':os.getpid(),'StartedAt':'synthetic'},
                                'Mounts':[{'Source':str(case.source),
                                    'Destination':boot.DNSFILTER_SECRET_DESTINATION,'Type':'bind','RW':False},
                                    {'Source':str(role),'Destination':boot.DNSFILTER_ROLE_DESTINATION,
                                     'Type':'bind','RW':False}]}
                        real_lstat=os.lstat
                        def synthetic_lstat(path):
                            s=real_lstat(path)
                            if str(path) not in (str(case.source),str(role)) and not str(path).startswith('/proc/'+str(os.getpid())+'/root/'):
                                return s
                            # The one-ID user namespace cannot map production UID/GID metadata.
                            return SimpleNamespace(st_dev=s.st_dev,st_ino=s.st_ino,
                                st_mode=(s.st_mode & ~0o777)|0o640,st_uid=0,st_gid=1000,
                                st_size=s.st_size,st_mtime_ns=s.st_mtime_ns,st_ctime_ns=s.st_ctime_ns)
                        def actual_component_mount(component,identity):
                            with patch.object(boot,'DNSFILTER_SECRET_DESTINATION',str(targets[component])), \\
                                 patch.object(boot,'DNSFILTER_ROLE_DESTINATION',str(role_targets[component])):
                                return actual_mount_check(component,identity)
                        with patch.object(boot,'DNSFILTER_SECRET_SOURCE',case.source), \\
                             patch.object(boot,'DNSFILTER_ROLE_SOURCE',role), \\
                             patch.object(boot,'inspect_container',side_effect=inspect), \\
                             patch.object(boot,'dnsfilter_credential_mount_current',side_effect=actual_component_mount), \\
                             patch.object(boot.os,'lstat',side_effect=synthetic_lstat):
                            if interruption in ('mcp','verified'):
                                recorded=lifecycle.record_dnsfilter_mount_observation(
                                    store=case.store,claim=case.claim,reauthorize=case.reauthorize)
                                checked=lifecycle.verify_dnsfilter_mount_observation(
                                    store=case.store,claim=case.claim,reauthorize=case.reauthorize)
                                assert recorded['status']=='mount_observation_recorded_nonterminal'
                                assert checked['status']=='mount_observation_rechecked_nonterminal'
                            else:
                                try:
                                    lifecycle.record_dnsfilter_mount_observation(
                                        store=case.store,claim=case.claim,reauthorize=case.reauthorize)
                                except lifecycle.LifecycleError as exc:
                                    assert 'MOUNT_NOT_CURRENT' in str(exc)
                                else: raise AssertionError('stale mount accepted')
                        # Reconstruct the existing store as a cold-start fixture.
                        case.store=RootObjectiveStore(root=case.store_dir,production=False)
                        restored=case.stage(rollback=True)
                        assert restored['status']=='source_restored_unverified'
                        assert not restored['old_identity_revoked']
                        assert not restored['component_mounts_verified']
                        for target in (runtime,mcp):
                            command('umount',str(target)); command('mount','--bind',str(case.source),str(target))
                            assert lifecycle.mounted_file_matches_source(case.source,target)
                        assert case.source.read_text()=='synthetic-old\\n'
                finally:
                    for target in (runtime,mcp,role_runtime,role_mcp): command('umount',str(target))
                    case.doCleanups()
            print('CLAIM_BOUND_INTERRUPTION_FIXTURE=PASS')
        ''')
        env = {'PATH':os.defpath, 'LANG':'C.UTF-8', 'PYTHONPATH':os.environ.get('PYTHONPATH','')}
        result = subprocess.run([unshare,'--user','--map-root-user','--mount',sys.executable,'-B','-c',script],
                                env=env,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('CLAIM_BOUND_INTERRUPTION_FIXTURE=PASS',result.stdout)


if __name__ == '__main__': main()
