"""Disposable integration rehearsal; no trusted host or production effects."""
import hashlib
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import tools
from tools import owner_objective_root_worker as worker
from tools.pmv4_teams_objective_admission import ReviewedNativeProfile


class CombinedRootRehearsal(unittest.TestCase):
    def test_only_reviewed_sharepoint_action_is_added(self):
        self.assertEqual(worker.PRODUCTION_ACTION_SCOPES.get('INSTALL-EXACT-SHAREPOINT-READER'),
                         'sharepoint-reader-native-release-v1')
        self.assertFalse(any('DNSFILTER' in action for action in worker.PRODUCTION_ACTION_SCOPES))

    def test_unregistered_dnsfilter_action_is_denied(self):
        profile=ReviewedNativeProfile(
            component_id='coordinated-release', policy_digest='a'*64,
            title='fixture', impact='none', exclusions='production', steps=({
                'capability_name':'release.production.native.promote',
                'capability_version':'2.0.0',
                'arguments':{'component_id':'coordinated-release','candidate_sha':'1'*40,
                             'rollback_sha':'2'*40,'scope_sha256':'b'*64,'manifest_sha256':'c'*64},
            },))
        offer={'profile':profile.material(),'profile_sha256':profile.sha256,
               'scope':{'action':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                        'scope_schema_id':'dnsfilter-identity-recovery-v1'}}
        native=types.ModuleType('tools.scoped_backport_release'); native.digest=lambda x:'fixture'
        with patch.dict('sys.modules',{'tools.scoped_backport_release':native}):
            with self.assertRaisesRegex(PermissionError,'OBJECTIVE_EXACT_PRODUCTION_V2_OFFER'):
                worker.TicketCoreProductionObjective(offer,{'policy_digest':'a'*64,
                    'production_release_contract_version':'2.0.0'})

    def test_queue_drains_two_synthetic_packets_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); spool=root/'spool'; private=root/'private'
            private.mkdir(mode=0o700); spool.mkdir(mode=0o700)
            for name,mode in (('requests',0o700),('results',0o755),('processed',0o700)):
                (spool/name).mkdir(mode=mode); (spool/name).chmod(mode)
            for n in (1,2):
                raw=json.dumps({'fixture':n},sort_keys=True).encode()
                path=spool/'requests'/(hashlib.sha256(raw).hexdigest()+'.json')
                path.write_bytes(raw); path.chmod(0o600)
            calls=[]
            def process(message,config,context):
                calls.append(message['fixture']); return {'accepted':message['fixture']}
            context=(None,None,None,None,lambda obj:json.dumps(obj,sort_keys=True).encode())
            with patch.object(worker,'process',side_effect=process), \
                 patch('builtins.print'):
                self.assertTrue(worker.drain_one({},context,spool=spool,private=private,
                                                 request_uid=os.getuid(),result_uid=os.getuid()))
                self.assertFalse(worker.drain_one({},context,spool=spool,private=private,
                                                  request_uid=os.getuid(),result_uid=os.getuid()))
            self.assertCountEqual(calls,[1,2])
            self.assertEqual(len(list((spool/'requests').iterdir())),0)
            self.assertEqual(len(list((spool/'results').iterdir())),2)
            self.assertEqual(len(list((spool/'processed').iterdir())),2)

    def test_finance_profile_mismatch_denies_before_native_read(self):
        controller=types.ModuleType('tools.pmv4_objective_controller_upgrade')
        controller.FINANCE_VERSION='fixture-v2'
        profile=Mock(); profile.material.return_value={'expected':'fixture'}; profile.sha256='a'*64
        controller.profile_for=Mock(return_value=profile)
        native=types.ModuleType('tools.scoped_backport_controller_upgrade_root')
        native.attempt_paths=Mock()
        offered={'scope':{},'profile':{'unexpected':'fixture'},'profile_sha256':'a'*64}
        store=Mock()
        modules={'tools.pmv4_objective_controller_upgrade':controller,
                 'tools.scoped_backport_controller_upgrade_root':native}
        with patch.dict('sys.modules',modules), \
             patch.object(tools,'pmv4_objective_controller_upgrade',controller,create=True), \
             patch.object(tools,'scoped_backport_controller_upgrade_root',native,create=True):
            with self.assertRaisesRegex(PermissionError,'OBJECTIVE_RETAINED_FINANCE_PROFILE'):
                worker._require_completed_finance_review(offered,{'policy_digest':'b'*64},store,None,())
        native.attempt_paths.assert_not_called()
        store.require_review_replaceable.assert_not_called()

    def test_runtime_preserves_historical_finance_guard_without_fresh_action(self):
        store=Mock()
        offer={'scope':{'fixture':'scope'},
               'profile':{'policy_digest':'a'*64,
                          'steps':[{'capability_version':'2.0.0'}]}}
        store.reviewed_offer.return_value=offer
        store_mod=types.ModuleType('tools.pmv4_teams_objective_store')
        store_mod.RootObjectiveStore=Mock(return_value=store)
        live=types.ModuleType('tools.scoped_backport_coordinated_host')
        live.verify_installed_policy=Mock(); live.exact_file=Mock()
        release=types.ModuleType('tools.pmv4_objective_coordinated_release')
        release.CoordinatedReleaseObjective=Mock()
        controller=types.ModuleType('tools.pmv4_objective_controller_upgrade')
        controller.ControllerUpgradeObjective=Mock()
        modules={'tools.pmv4_teams_objective_store':store_mod,
                 'tools.scoped_backport_coordinated_host':live,
                 'tools.pmv4_objective_coordinated_release':release,
                 'tools.pmv4_objective_controller_upgrade':controller}
        config={'operations':['coordinated-controller'],'controller_reviewed_offers':True,
                'controller_contract_version':'1.0.0','policy_digest':'a'*64}
        expected={'contracts':[]}
        with patch.dict('sys.modules',modules), \
             patch.object(tools,'scoped_backport_coordinated_host',live,create=True), \
             patch.object(worker,'current_registration',return_value=expected), \
             patch.object(worker,'root_read',return_value=json.dumps(expected).encode()), \
             patch.object(worker,'current_policy'), \
             patch.object(worker,'_require_completed_finance_review') as historical:
            _store,actions,_ports,_native,_canonical=worker.current_runtime(
                config,{},None,(),recover_interrupted=False)
        historical.assert_called_once_with(offer,config,store,None,())
        controller.ControllerUpgradeObjective.assert_not_called()
        self.assertEqual(actions.profiles,())


if __name__ == '__main__': unittest.main()
