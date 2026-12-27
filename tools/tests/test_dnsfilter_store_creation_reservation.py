"""Disposable Root-store DNSFilter creation reservations; no provider calls."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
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


class SignedCreationReservation(TestCase):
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
        arguments = {'component_id':'native-maintenance', 'candidate_sha':'c'*40,
                     'rollback_sha':'d'*40, 'scope_sha256':'e'*64, 'manifest_sha256':'f'*64,
                     'action_id':'RECOVER-EXACT-DNSFILTER-IDENTITY',
                     'scope_schema_id':'dnsfilter-identity-recovery-v1'}
        profile = admission.ReviewedNativeProfile(
            'native-maintenance', 'b'*64, 'Recover DNSFilter identity',
            'Recover only the approved identity', 'No unrelated operations',
            ({'capability_name':capability, 'capability_version':'1.0.0',
              'arguments':arguments},), maximum_lifetime_seconds=3600)
        scope = ApprovedPlanScope('plan-'+approval, 'aot', 'b'*64,
            frozenset({capability}), frozenset(), 3, True, now + timedelta(minutes=30))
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
                 'policy_digest':'b'*64, 'allowed_components':frozenset({'native-maintenance'}),
                 'current_owner_identity':lambda tenant, oid:'person-entra-'+oid.replace('-', ''),
                 'registered_profiles':(profile,)}
        with TemporaryDirectory(prefix='dnsfilter-signed-', dir='/tmp') as temp:
            store = RootObjectiveStore(root=Path(temp), production=False)
            enrollment = store.stage(approval_id=approval, material=material,
                at=now-timedelta(seconds=10), policy_digest='b'*64,
                allowed_components=frozenset({'native-maintenance'}),
                allowed_requesters=frozenset({'jason-release-manager'}),
                registered_profiles=(profile,), native_preflight=lambda _:True)
            store.record_delivery(approval_id=approval, provider_message_id='actual-provider-message-1',
                policy_digest='b'*64, allowed_components=frozenset({'native-maintenance'}),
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


if __name__ == '__main__':
    main()
