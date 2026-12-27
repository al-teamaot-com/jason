"""Synthetic failures; no provider, Root, secrets, or production access."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import patch

from tools import it_glue_approle_recovery as recovery


class StageUncertaintyTests(unittest.TestCase):
    def test_existing_valid_identity_is_not_replaced(self):
        calls=[]
        def call(_api,path,**kwargs):
            calls.append(path)
            if path.endswith('/role-id'): return {'data':{'role_id':'fixture-role'}}
            raise AssertionError('unexpected fixture call')
        role=recovery.SecretFile(Path('/fixture-role'),'fixture-role',0o600,0,0)
        old=recovery.SecretFile(Path('/fixture-source'),'fixture-old',0o600,0,0)
        with patch.object(recovery,'_call',side_effect=call), \
             patch.object(recovery,'_api_readback',return_value=True), \
             patch.object(recovery,'_write_private') as stage:
            result=recovery.rotate_once(None,admin_token='fixture-token',role=role,old=old)
        self.assertEqual(result['status'],'already_valid')
        stage.assert_not_called()
        self.assertFalse(any(path.endswith('/secret-id') for path in calls))

    def test_valid_replacement_is_staged_without_old_revocation(self):
        calls=[]
        def call(_api,path,**kwargs):
            calls.append(path)
            if path.endswith('/role-id'): return {'data':{'role_id':'fixture-role'}}
            if path.endswith('/secret-id'): return {'data':{'secret_id':'fixture-new','secret_id_accessor':'fixture-accessor'}}
            raise AssertionError('unexpected fixture call')
        role=recovery.SecretFile(Path('/fixture-role'),'fixture-role',0o600,0,0)
        old=recovery.SecretFile(Path('/fixture-source'),'fixture-old',0o600,0,0)
        new=recovery.SecretFile(old.path,'fixture-new',0o600,0,0)
        with patch.object(recovery,'_call',side_effect=call), \
             patch.object(recovery,'_api_readback',side_effect=[False,True]), \
             patch.object(recovery,'_write_private') as stage, \
             patch.object(recovery,'_protected',return_value=new):
            result=recovery.rotate_once(None,admin_token='fixture-token',role=role,old=old)
        stage.assert_called_once_with(old,'fixture-new')
        self.assertEqual(result['status'],'source_rotated')
        self.assertTrue(result['old_identity_revocation_deferred'])
        self.assertFalse(any(path.endswith('/secret-id-accessor/destroy') for path in calls))

    def test_ambiguous_write_failure_keeps_replacement_unrevoked(self):
        for replaced in (False, True):
            with self.subTest(replaced=replaced):
                calls=[]; state={'source':'fixture-old'}
                def call(_api, path, **kwargs):
                    calls.append(path)
                    if path.endswith('/role-id'):
                        return {'data':{'role_id':'fixture-role'}}
                    if path.endswith('/secret-id'):
                        return {'data':{'secret_id':'fixture-new',
                                        'secret_id_accessor':'fixture-accessor'}}
                    if path.endswith('/secret-id-accessor/destroy'):
                        return {}
                    raise AssertionError('unexpected fixture call')
                def stage(_old, new):
                    if replaced: state['source']=new
                    raise OSError('fixture error that must not be exposed')
                role=recovery.SecretFile(Path('/fixture-role'),'fixture-role',0o600,0,0)
                old=recovery.SecretFile(Path('/fixture-source'),'fixture-old',0o600,0,0)
                with patch.object(recovery,'_call',side_effect=call), \
                     patch.object(recovery,'_api_readback',side_effect=[False,True]), \
                     patch.object(recovery,'_write_private',side_effect=stage):
                    with self.assertRaisesRegex(recovery.ItGlueIdentityError,
                                                'SOURCE_STAGE_OUTCOME_UNCERTAIN') as result:
                        recovery.rotate_once(None,admin_token='fixture-token',role=role,old=old)
                self.assertNotIn('fixture error',str(result.exception))
                self.assertEqual(state['source'],'fixture-new' if replaced else 'fixture-old')
                self.assertFalse(any(path.endswith('/secret-id-accessor/destroy') for path in calls))

    def test_invalid_replacement_is_revoked_before_any_stage(self):
        calls=[]
        def call(_api,path,**kwargs):
            calls.append(path)
            if path.endswith('/role-id'): return {'data':{'role_id':'fixture-role'}}
            if path.endswith('/secret-id'):
                return {'data':{'secret_id':'fixture-new','secret_id_accessor':'fixture-accessor'}}
            if path.endswith('/secret-id-accessor/destroy'): return {}
            raise AssertionError('unexpected fixture call')
        role=recovery.SecretFile(Path('/fixture-role'),'fixture-role',0o600,0,0)
        old=recovery.SecretFile(Path('/fixture-source'),'fixture-old',0o600,0,0)
        with patch.object(recovery,'_call',side_effect=call), \
             patch.object(recovery,'_api_readback',side_effect=[False,False]), \
             patch.object(recovery,'_write_private') as stage:
            with self.assertRaisesRegex(recovery.ItGlueIdentityError,'NEW_APPROLE_LOGIN_OR_KV_DENIED'):
                recovery.rotate_once(None,admin_token='fixture-token',role=role,old=old)
        stage.assert_not_called()
        self.assertTrue(any(path.endswith('/secret-id-accessor/destroy') for path in calls))

    @unittest.skipUnless(os.environ.get('JASON_TEST_USER_NAMESPACE') == '1',
                         'requires an explicitly enabled disposable user namespace')
    def test_actual_replace_then_fsync_failure_keeps_identity(self):
        unshare=shutil.which('unshare')
        if not unshare: self.skipTest('unshare unavailable')
        fixture=textwrap.dedent('''
            import json, os, stat, tempfile
            from pathlib import Path
            from unittest.mock import patch
            from tools import it_glue_approle_recovery as m
            calls=[]
            def call(_api,path,**kwargs):
                calls.append(path)
                if path.endswith('/role-id'): return {'data':{'role_id':'fixture-role'}}
                if path.endswith('/secret-id'): return {'data':{'secret_id':'fixture-new','secret_id_accessor':'fixture-accessor'}}
                if path.endswith('/secret-id-accessor/destroy'): return {}
                raise AssertionError('unexpected fixture call')
            original_fsync=os.fsync
            def fsync(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('fixture directory fsync failure')
                return original_fsync(fd)
            with tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/'identity'; path.write_text('fixture-old'); path.chmod(0o600)
                m.RECEIPT_DIR=Path(folder)/'receipts'
                claim=m._claim('a'*40,'fixture-approval')
                old=m._protected(path)
                role=m.SecretFile(Path('/fixture-role'),'fixture-role',0o600,0,0)
                with patch.object(m,'_call',side_effect=call), patch.object(m,'_api_readback',side_effect=[False,True]), patch.object(m.os,'fsync',side_effect=fsync):
                    try: m.rotate_once(None,admin_token='fixture-token',role=role,old=old)
                    except m.ItGlueIdentityError as error: assert str(error)=='SOURCE_STAGE_OUTCOME_UNCERTAIN'
                    else: raise AssertionError('expected failure')
                assert path.read_text().strip()=='fixture-new'
                assert not any(p.endswith('/secret-id-accessor/destroy') for p in calls)
                assert json.loads(claim.read_text())['status']=='claimed'
                try: m._claim('a'*40,'fixture-approval')
                except FileExistsError: pass
                else: raise AssertionError('duplicate claim was allowed')
            print('SYNTHETIC_POST_REPLACE_FSYNC=PASS')
        ''')
        result=subprocess.run([unshare,'--user','--map-root-user',sys.executable,'-B','-c',fixture],
                              env={'PATH':os.defpath,'LANG':'C.UTF-8'},
                              capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('SYNTHETIC_POST_REPLACE_FSYNC=PASS',result.stdout)


if __name__ == '__main__': unittest.main()
