"""Disposable Root-store DNSFilter creation reservations; no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from contextlib import nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from tools.pmv4_teams_objective_admission import TeamsObjectiveDenied, VerifiedTeamsObjective
from tools.pmv4_teams_objective_store import RootObjectiveStore, _atomic_json
import tools.pmv4_teams_objective_store as objective_store


class CreationReservation(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory(prefix='dnsfilter-objective-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = RootObjectiveStore(root=self.root, production=False)
        self.approval = 'planapproval-' + '1' * 32
        self.plan = self.root / self.approval
        self.plan.mkdir(mode=0o700)
        self.now = datetime.now(timezone.utc)
        self.decision = VerifiedTeamsObjective(self.approval, 'a'*64, 'owner', 'identity',
                                               'b'*64, self.now, self.now)
        self.step = {'capability_name': 'identity.dnsfilter.recover', 'capability_version': '1.0.0',
                     'arguments': {'action_id': 'RECOVER-EXACT-DNSFILTER-IDENTITY',
                                   'scope_schema_id': 'dnsfilter-identity-recovery-v1',
                                   'candidate_sha': '1'*40, 'rollback_sha': '2'*40,
                                   'native_profile_sha256': '3'*64,
                                   'native_verifier_sha256': '6'*64,
                                   'source_evidence_sha256': '7'*64,
                                   'scope_sha256': 'c'*64, 'manifest_sha256': 'd'*64}}
        self.claim = {'approval_id': self.approval, 'step_index': 0,
                      'plan_fingerprint': self.decision.plan_fingerprint,
                      'owner_evidence_sha256': self.decision.evidence_sha256,
                      'claim_id': self.decision.claim_id(0, self.step), 'step_material': self.step}
        _atomic_json(self.plan/'claim-0.json', self.claim)
        _atomic_json(self.plan/'verified-decision.json', {'synthetic': True})
        self.decision_patch = patch.object(self.store, '_decision', return_value=self.decision)
        self.decision_patch.start()
        self.addCleanup(self.decision_patch.stop)
        enrollment = {'material': {'requests': [deepcopy(self.step)]}}
        self.enrollment_patch = patch.object(self.store, '_enrollment', return_value=enrollment)
        self.enrollment_patch.start()
        self.addCleanup(self.enrollment_patch.stop)
        self.measure_patch = patch('tools.provider_secret_lifecycle._dnsfilter_source_evidence',
                                   return_value=('7'*64, {}))
        self.measure = self.measure_patch.start()
        self.addCleanup(self.measure_patch.stop)

    def reserve(self, preflight=lambda _: True):
        return self.store.reserve_dnsfilter_identity_creation(
            approval_id=self.approval, step_index=0, signed_envelope={}, at=self.now,
            verify_ports={}, native_preflight=preflight)

    def test_reservation_persists_and_restart_cannot_issue_twice(self):
        intent = self.reserve()
        self.assertEqual(intent['status'], 'creation_reserved_outcome_unknown')
        self.assertEqual(self.store._read(self.plan/'dnsfilter-create-intent-0.json'), intent)
        self.store = RootObjectiveStore(root=self.root, production=False)
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_CREATION_ALREADY_RESERVED'):
            self.reserve()

    def test_concurrent_creators_get_one_reservation(self):
        def attempt(_):
            try:
                self.reserve()
                return 'reserved'
            except TeamsObjectiveDenied:
                return 'denied'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), ['denied', 'reserved'])

    def test_rejected_authority_and_preflight_denied_without_reservation(self):
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_NATIVE_PREFLIGHT'):
            self.reserve(preflight=lambda _: False)
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())
        self.store._decision = lambda *args, **kwargs: (_ for _ in ()).throw(TeamsObjectiveDenied('REVOKED'))
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'REVOKED'):
            self.reserve()
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())

    def test_changed_claim_material_denied(self):
        self.claim['step_material']['arguments']['action_id'] = 'OTHER'
        (self.plan/'claim-0.json').unlink()
        _atomic_json(self.plan/'claim-0.json', self.claim)
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_EXACT_CLAIM_REQUIRED'):
            self.reserve()
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())

    def test_missing_source_evidence_denies_reservation(self):
        self.step['arguments'].pop('source_evidence_sha256')
        self.claim['claim_id'] = self.decision.claim_id(0, self.step)
        (self.plan/'claim-0.json').unlink()
        _atomic_json(self.plan/'claim-0.json', self.claim)
        self.enrollment_patch.stop()
        self.enrollment_patch = patch.object(self.store, '_enrollment',
            return_value={'material': {'requests': [deepcopy(self.step)]}})
        self.enrollment_patch.start()
        self.addCleanup(self.enrollment_patch.stop)
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_EXACT_CLAIM_REQUIRED'):
            self.reserve()
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())

    def test_independent_source_evidence_mismatch_denies_reservation(self):
        self.measure.return_value = ('8'*64, {})
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_SOURCE_EVIDENCE_CHANGED'):
            self.reserve()
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())

    def test_post_rename_fsync_failure_cannot_allow_replay(self):
        actual_fsync = objective_store.os.fsync
        calls = []
        def fsync(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError('synthetic directory sync failure')
            return actual_fsync(fd)
        with patch.object(objective_store.os, 'fsync', side_effect=fsync):
            with self.assertRaisesRegex(OSError, 'synthetic'):
                self.reserve()
        self.assertTrue((self.plan/'dnsfilter-create-intent-0.json').exists())
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_CREATION_ALREADY_RESERVED'):
            self.reserve()

    def test_interruption_after_synthetic_creation_does_not_create_twice(self):
        created = []
        def attempt():
            self.reserve()
            created.append('synthetic-identity')
            raise RuntimeError('synthetic interruption after creation')
        with self.assertRaisesRegex(RuntimeError, 'synthetic interruption'):
            attempt()
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_CREATION_ALREADY_RESERVED'):
            attempt()
        self.assertEqual(created, ['synthetic-identity'])

    def test_terminal_or_rejected_authority_does_not_reserve(self):
        _atomic_json(self.plan/'rolled-back-0.json', {'status':'synthetic'})
        with self.assertRaisesRegex(TeamsObjectiveDenied, 'DNSFILTER_CLAIM_TERMINAL'):
            self.reserve()
        self.assertFalse((self.plan/'dnsfilter-create-intent-0.json').exists())


class CreationToCustody(TestCase):
    def setUp(self):
        from tools import jason_boot_recovery as boot, provider_secret_lifecycle as lifecycle
        self.lifecycle = lifecycle
        self.case = CreationReservation('test_reservation_persists_and_restart_cannot_issue_twice')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.directory = self.case.root/'credentials'
        self.directory.mkdir(mode=0o700)
        spec = dict(lifecycle.base.PROVIDERS['dnsfilter'], credential_dir=self.directory,
                    credential_uid=os.getuid(), credential_gid=os.getgid(),
                    credential_dir_mode=0o700, credential_file_mode=0o600)
        provider = patch.dict(lifecycle.base.PROVIDERS, {'dnsfilter': spec})
        provider.start(); self.addCleanup(provider.stop)
        lock = patch.object(boot, 'runtime_recovery_transaction', side_effect=nullcontext)
        lock.start(); self.addCleanup(lock.stop)

    def create(self, reauthorize=None):
        claim = self.case.claim
        return self.lifecycle._create_dnsfilter_identity_once(
            store=self.case.store, claim=claim, signed_envelope={}, verify_ports={},
            native_preflight=lambda _: True,
            reauthorize=reauthorize or (lambda: dict(claim, already_verified=False)),
            issuer_token='synthetic-issuer-token')

    def test_one_creation_is_retained_and_never_revokes(self):
        with patch.object(self.lifecycle, '_new_secret_id', return_value=('synthetic-id', 'synthetic-accessor')) as create, \
             patch.object(self.lifecycle, '_revoke_secret_id_accessor', side_effect=AssertionError('revocation')):
            result = self.create()
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'CREATION_ALREADY_RESERVED'):
                self.create()
        self.assertEqual(result['status'], 'identity_retained_unverified')
        self.assertFalse(result['old_identity_revoked'])
        self.assertEqual(create.call_count, 1)
        retained = next(self.directory.glob('.dnsfilter-recovery-*-generated'))
        self.assertEqual(retained.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(retained.read_text())['secret_id'], 'synthetic-id')
        self.assertNotIn('synthetic-id', str(result))

    def test_interruption_after_creation_cannot_create_again(self):
        with patch.object(self.lifecycle, '_new_secret_id', return_value=('synthetic-id', 'synthetic-accessor')) as create, \
             patch.object(self.lifecycle, '_dnsfilter_custody', side_effect=OSError('synthetic interruption')):
            with self.assertRaisesRegex(OSError, 'synthetic interruption'):
                self.create()
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'CREATION_ALREADY_RESERVED'):
                self.create()
        self.assertEqual(create.call_count, 1)
        self.assertFalse(list(self.directory.glob('.dnsfilter-recovery-*-generated')))

    def test_uncertain_issuer_failure_is_sanitized_and_never_retried(self):
        with patch.object(self.lifecycle, '_new_secret_id', side_effect=RuntimeError('sensitive synthetic response')) as create:
            with self.assertRaisesRegex(self.lifecycle.LifecycleError, '^DNSFILTER_CREATION_OUTCOME_UNKNOWN$'):
                self.create()
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'CREATION_ALREADY_RESERVED'):
                self.create()
        self.assertEqual(create.call_count, 1)

    def test_real_issuer_helper_uses_only_fixed_dnsfilter_endpoint(self):
        response = {'data': {'secret_id': 'synthetic-id', 'secret_id_accessor': 'synthetic-accessor'}}
        with patch.object(self.lifecycle.base, 'api_request', return_value=response) as request:
            result = self.create()
        self.assertEqual(result['status'], 'identity_retained_unverified')
        self.assertEqual(request.call_count, 1)
        args, kwargs = request.call_args
        self.assertEqual(args[0], self.lifecycle.base.DEFAULT_ADDRESS)
        self.assertEqual(args[1], 'auth/approle/role/jason-dnsfilter-read/secret-id')
        self.assertEqual(kwargs['method'], 'POST')
        self.assertEqual(kwargs['token'], 'synthetic-issuer-token')

    def test_changed_claim_denied_before_reservation_or_issuance(self):
        with patch.object(self.lifecycle, '_new_secret_id') as create:
            with self.assertRaisesRegex(self.lifecycle.LifecycleError, 'CLAIM_CHANGED'):
                self.create(reauthorize=lambda: dict(self.case.claim, claim_id='f'*64))
        create.assert_not_called()
        self.assertFalse((self.case.plan/'dnsfilter-create-intent-0.json').exists())

    def test_production_store_cannot_use_caller_supplied_issuer(self):
        self.case.store.production = True
        with patch.object(self.lifecycle, '_new_secret_id') as create:
            with self.assertRaisesRegex(self.lifecycle.LifecycleError, 'ISSUER_AUTHORITY_NOT_ESTABLISHED'):
                self.create()
        create.assert_not_called()
        self.assertFalse((self.case.plan/'dnsfilter-create-intent-0.json').exists())

    def test_changed_authority_after_reservation_never_issues(self):
        checks = []
        def changed():
            checks.append(True)
            return dict(self.case.claim, claim_id=('f'*64 if len(checks) > 1 else self.case.claim['claim_id']))
        with patch.object(self.lifecycle, '_new_secret_id') as create:
            with self.assertRaisesRegex(self.lifecycle.LifecycleError, 'CLAIM_CHANGED'):
                self.create(reauthorize=changed)
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'CREATION_ALREADY_RESERVED'):
                self.create()
        create.assert_not_called()

    def test_changed_authority_after_issuance_leaves_outcome_unknown(self):
        checks = []
        def changed():
            checks.append(True)
            return dict(self.case.claim, claim_id=('f'*64 if len(checks) > 2 else self.case.claim['claim_id']))
        with patch.object(self.lifecycle, '_new_secret_id', return_value=('synthetic-id', 'synthetic-accessor')) as create:
            with self.assertRaisesRegex(self.lifecycle.LifecycleError, 'CLAIM_CHANGED'):
                self.create(reauthorize=changed)
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'CREATION_ALREADY_RESERVED'):
                self.create()
        self.assertEqual(create.call_count, 1)
        self.assertFalse(list(self.directory.glob('.dnsfilter-recovery-*-generated')))


class SignedCreationReservation(TestCase):
    def setUp(self):
        measurement = patch('tools.provider_secret_lifecycle._dnsfilter_source_evidence',
                            return_value=('7'*64, {}))
        measurement.start()
        self.addCleanup(measurement.stop)

    def test_real_signed_original_plan_binds_the_reservation(self):
        import base64
        from datetime import timedelta
        from decimal import Decimal
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from jason_openclaw.signed_transport import Ed25519TransportAuthenticator, canonical_signed_payload
        from kernel.execution_policy import DataHandlingPolicy, ExecutionBudget
        from orchestrator.approval_plan_scope import ApprovedPlanScope
        from orchestrator.contracts import OrchestrationMode, OrchestrationRequest
        from orchestrator.teams_plan_request_repository import request_material, scope_material
        from tools import pmv4_teams_objective_admission as admission

        now = datetime(2026, 11, 21, 4, 0, tzinfo=timezone.utc)
        approval = 'planapproval-' + 'a' * 32
        capability = 'identity.dnsfilter.recover'
        from tools.dnsfilter_boot_inspection_profile import build_recovery_profile
        _, profile = build_recovery_profile(candidate_sha='c'*40,rollback_sha='d'*40,
            policy_digest='b'*64,native_verifier_sha256='6'*64,source_evidence_sha256='7'*64,
            runtime_container_id='1'*64,mcp_container_id='2'*64)
        arguments=profile.material()['steps'][0]['arguments']
        scope = ApprovedPlanScope('plan-'+approval, 'aot', 'b'*64,
            frozenset({capability}), frozenset(), 3, True, now + timedelta(minutes=10))
        request = OrchestrationRequest('native-step-0', 'objective-test', 'jason-release-manager',
            'aot', capability, '1.0.0', 'deterministic', OrchestrationMode.EXECUTE,
            False, False, 'critical', DataHandlingPolicy('internal', False, retention_allowed=True),
            ExecutionBudget(Decimal('0')), arguments=profile.expected_steps()[0]['arguments'],
            client_id=None, permission_mode='execute', requester_kind='service')
        material = {'requests':[request_material(request)], 'scope':scope_material(scope)}
        private = Ed25519PrivateKey.generate()
        public = private.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        authenticator = Ed25519TransportAuthenticator({'gateway': public}, {'gateway':'registered-gateway'})
        ports = {'authenticator':authenticator, 'allowed_machine_identities':frozenset({'registered-gateway'}),
                 'policy_digest':'b'*64, 'allowed_components':frozenset({'dnsfilter-identity-recovery'}),
                 'current_owner_identity':lambda tenant, oid:'person-entra-'+oid.replace('-', ''),
                 'registered_profiles':(profile,)}
        with TemporaryDirectory(prefix='dnsfilter-signed-', dir='/tmp') as temp:
            store = RootObjectiveStore(root=Path(temp), production=False)
            enrollment = store.stage(approval_id=approval, material=material,
                at=now-timedelta(seconds=10), policy_digest='b'*64,
                allowed_components=frozenset({'dnsfilter-identity-recovery'}),
                allowed_requesters=frozenset({'jason-release-manager'}),
                registered_profiles=(profile,), native_preflight=lambda _:True)
            store.record_delivery(approval_id=approval, provider_message_id='actual-provider-message-1',
                policy_digest='b'*64, allowed_components=frozenset({'dnsfilter-identity-recovery'}),
                registered_profiles=(profile,))
            envelope = {'kind':'conversation.turn', 'channel':'msteams', 'key_id':'gateway',
                'issued_at':now.isoformat(), 'expires_at':(now+timedelta(seconds=90)).isoformat(),
                'transport_identity':{'microsoft_tenant_id':admission.TENANT,
                    'microsoft_object_id':admission.LICENSED_OWNER,
                    'authentication_assurance':'botframework-authenticated'},
                'message_id':'actual-click-1', 'conversation_id':'owner-conversation',
                'interaction':{'kind':'approval.submit', 'approval_id':approval, 'decision':'approve',
                    'channel_response_id':'actual-click-1',
                    'selections':{'card_challenge':enrollment['card_instance_challenge']},
                    'callback_reply_to_id':'actual-provider-message-1'}}
            envelope['signature'] = base64.b64encode(private.sign(canonical_signed_payload(envelope))).decode()
            claim = store.claim(approval_id=approval, step_index=0, signed_envelope=envelope,
                at=now, verify_ports=ports, native_preflight=lambda *_:True)
            altered = deepcopy(envelope)
            altered['interaction']['decision'] = 'deny'
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'ORIGINAL_DECISION_CHANGED'):
                store.reserve_dnsfilter_identity_creation(approval_id=approval, step_index=0,
                    signed_envelope=altered, at=now, verify_ports=ports, native_preflight=lambda _:True)
            with self.assertRaisesRegex(TeamsObjectiveDenied, 'PLAN_EXPIRED'):
                store.reserve_dnsfilter_identity_creation(approval_id=approval, step_index=0,
                    signed_envelope=envelope, at=now+timedelta(hours=1),
                    verify_ports=ports, native_preflight=lambda _:True)
            self.assertFalse((Path(temp)/approval/'dnsfilter-create-intent-0.json').exists())
            intent = store.reserve_dnsfilter_identity_creation(approval_id=approval, step_index=0,
                signed_envelope=envelope, at=now, verify_ports=ports, native_preflight=lambda _:True)
            self.assertEqual(intent['claim_id'], claim['claim_id'])
            self.assertEqual(intent['scope_sha256'], arguments['scope_sha256'])
            self.assertEqual(intent['native_profile_sha256'], profile.sha256)
            self.assertEqual(intent['owner_evidence_sha256'], claim['owner_evidence_sha256'])
            from contextlib import nullcontext
            from tools import jason_boot_recovery as boot, provider_secret_lifecycle as lifecycle
            directory=Path(temp)/'synthetic-credentials'
            directory.mkdir(mode=0o700)
            source=directory/'secret-id'
            source.write_text('synthetic-secret\n')
            role=directory/'role-id'; role.write_text('synthetic-role\n')
            spec=dict(lifecycle.base.PROVIDERS['dnsfilter'],credential_dir=directory)
            def reauthorize():
                return store.claim(approval_id=approval,step_index=0,signed_envelope=envelope,
                    at=now,verify_ports=ports,native_preflight=lambda *_:True,readback_only=True)
            with patch.dict(lifecycle.base.PROVIDERS,{'dnsfilter':spec}), \
                 patch.object(boot,'DNSFILTER_SECRET_SOURCE',source), \
                 patch.object(boot,'DNSFILTER_ROLE_SOURCE',role), \
                 patch.object(boot,'runtime_recovery_transaction',return_value=nullcontext()), \
                 patch.object(boot,'dnsfilter_credential_mount_current',return_value=True):
                recorded=lifecycle.record_dnsfilter_mount_observation(
                    store=store,claim=claim,reauthorize=reauthorize)
                checked=lifecycle.verify_dnsfilter_mount_observation(
                    store=store,claim=claim,reauthorize=reauthorize)
                readback=store.inspect_dnsfilter_mount_receipt(
                    approval_id=approval,step_index=0,signed_envelope=envelope,
                    authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                receipt_path=Path(temp)/approval/'dnsfilter-mount-observation-0.json'
                receipt_raw=receipt_path.read_bytes()
                tampered=json.loads(receipt_raw); tampered['terminal']=True
                receipt_path.write_text(json.dumps(tampered))
                with patch.object(boot,'inspect_dnsfilter_mount_receipt_under_plan_lock') as verifier:
                    with self.assertRaisesRegex(TeamsObjectiveDenied,'NATIVE_MOUNT_RECEIPT_SCOPE'):
                        store.inspect_dnsfilter_mount_receipt(
                            approval_id=approval,step_index=0,signed_envelope=envelope,
                            authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                    verifier.assert_not_called()
                receipt_path.write_bytes(receipt_raw)
                with self.assertRaises(TypeError):
                    store.inspect_dnsfilter_mount_receipt(
                        approval_id=approval,step_index=0,signed_envelope=envelope,
                        authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}),
                        native_inspection=lambda *_:True)
                from tools import owner_objective_root_worker as worker
                class ReadOnlyHandler:
                    def preflight(self, **kwargs): return False
                    def execute(self, *args, **kwargs): raise AssertionError('unexpected mutation')
                    def readback(self, *args): raise AssertionError('unexpected terminal readback')
                handler=ReadOnlyHandler()
                registry=worker.RegisteredNativeOperations((worker.NativeOperationBinding(profile,handler),))
                message={'schema_version':'1.0','operation':'receipt','approval_id':approval,
                         'step_index':0,'signed_envelope':envelope,'observation_id':'1'*32}
                config={'activation_path':'/unused','source_sha':'source'}
                with patch.object(worker,'root_read',return_value=b'{"ready":true,"source_sha":"source"}'):
                    worker_readback=worker.process(message,config,(store,registry,ports,None,admission.canonical))
                    empty=worker.RegisteredNativeOperations((),allow_empty=True)
                    with self.assertRaisesRegex(PermissionError,'NATIVE_PROFILE_REGISTRY'):
                        worker.process(message,config,(store,empty,{**ports,'registered_profiles':()},None,
                                                       admission.canonical))
                with patch.object(boot,'inspect_dnsfilter_mount_receipt_under_plan_lock',return_value=False):
                    with self.assertRaisesRegex(TeamsObjectiveDenied,'NATIVE_MOUNT_RECEIPT_UNVERIFIED'):
                        store.inspect_dnsfilter_mount_receipt(
                            approval_id=approval,step_index=0,signed_envelope=envelope,
                            authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                with self.assertRaisesRegex(TeamsObjectiveDenied,'ORIGINAL_DECISION_CHANGED'):
                    store.inspect_dnsfilter_mount_receipt(
                        approval_id=approval,step_index=0,signed_envelope=altered,
                        authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                store.production=True
                try:
                    with self.assertRaisesRegex(TeamsObjectiveDenied,'NATIVE_VERIFIER_CUSTODY'):
                        store.inspect_dnsfilter_mount_receipt(
                            approval_id=approval,step_index=0,signed_envelope=envelope,
                            authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                    from tools import dnsfilter_boot_controller_measurement as measurement
                    trusted='/usr/local/lib/jason/owner-objective/trusted/'
                    files={'tools/jason_boot_recovery.py':'6'*64,
                           'tools/dnsfilter_boot_controller_measurement.py':'7'*64,
                           'tools/owner_objective_root_worker.py':'8'*64}
                    with patch.object(worker,'__file__',trusted+'tools/owner_objective_root_worker.py'), \
                         patch.object(boot,'__file__',trusted+'tools/jason_boot_recovery.py'), \
                         patch.object(measurement,'__file__',trusted+'tools/dnsfilter_boot_controller_measurement.py'), \
                         patch.object(worker,'root_read',return_value=b'{}'), \
                         patch.object(worker,'verify_code_closure',return_value=files), \
                         patch.object(measurement,'inspect_boot_controller',return_value={'sha256':'6'*64}) as measured, \
                         patch.object(worker,'anchor_call',side_effect=PermissionError('not admitted')) as anchor_admission, \
                         patch.object(boot,'inspect_dnsfilter_mount_receipt_under_plan_lock') as verifier:
                        measured.return_value={'sha256':'f'*64}
                        with self.assertRaisesRegex(TeamsObjectiveDenied,'NATIVE_VERIFIER_INSTALLED'):
                            store.inspect_dnsfilter_mount_receipt(
                                approval_id=approval,step_index=0,signed_envelope=envelope,
                                authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                        anchor_admission.assert_not_called()
                        measured.return_value={'sha256':'6'*64}
                        with self.assertRaisesRegex(PermissionError,'not admitted'):
                            store.inspect_dnsfilter_mount_receipt(
                                approval_id=approval,step_index=0,signed_envelope=envelope,
                                authenticator=authenticator,allowed_machine_identities=frozenset({'registered-gateway'}))
                        verifier.assert_not_called()
                finally:
                    store.production=False
            self.assertEqual(recorded['status'],'mount_observation_recorded_nonterminal')
            self.assertEqual(checked['status'],'mount_observation_rechecked_nonterminal')
            self.assertEqual(readback['status'],'dnsfilter_mount_receipt_rechecked_nonterminal')
            self.assertEqual(worker_readback['status'],'dnsfilter_mount_receipt_rechecked_nonterminal')
            self.assertEqual(store.status(approval_id=approval)['state'],'indeterminate')


if __name__ == '__main__':
    main()
