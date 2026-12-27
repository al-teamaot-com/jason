"""Direct lifecycle rotation must not strand DNSFilter file bind mounts."""
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch
from pathlib import Path
import tempfile
from tools import provider_secret_lifecycle as lifecycle


class DirectDNSFilterRotation(unittest.TestCase):
    def test_dnsfilter_denied_before_inspection_or_effects(self):
        with patch.object(lifecycle, '_credential_state', side_effect=AssertionError('unexpected access')):
            with self.assertRaises(lifecycle.LifecycleError):
                lifecycle.rotate_identity(address='http://invalid', admin_token='synthetic', provider='dnsfilter')

    def test_cli_denies_without_requesting_administrative_credentials(self):
        with patch.object(lifecycle.getpass, 'getpass', side_effect=AssertionError('unexpected prompt')):
            with self.assertRaisesRegex(SystemExit, 'governed recovery'):
                lifecycle.main(['rotate-identity', 'dnsfilter'])

    def test_check_only_reports_denial(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(lifecycle.main(['rotate-identity', 'dnsfilter', '--check-only']), 1)
        self.assertIn('"status": "denied"', output.getvalue())

    def test_other_provider_keeps_existing_path(self):
        with patch.object(lifecycle, '_credential_state', return_value={'artifacts_complete': False}) as state:
            with self.assertRaisesRegex(lifecycle.LifecycleError, 'incomplete'):
                lifecycle.rotate_identity(address='http://invalid', admin_token='synthetic', provider='datto_rmm')
        state.assert_called_once_with('datto_rmm')

    def test_other_provider_rotation_still_completes(self):
        with patch.object(lifecycle, '_credential_state', return_value={'artifacts_complete': True}), \
             patch.object(lifecycle, '_metadata', return_value={'secret_id_accessor': 'old'}), \
             patch.object(lifecycle.base, 'configure_read_approle'), \
             patch.object(lifecycle, '_new_secret_id', return_value=('new-secret', 'new-accessor')), \
             patch.object(lifecycle, '_atomic_private_file'), \
             patch.object(lifecycle, '_write_rotation_metadata'), \
             patch.object(lifecycle, '_revoke_secret_id_accessor') as revoke:
            result = lifecycle.rotate_identity(address='http://invalid', admin_token='synthetic', provider='datto_rmm')
        self.assertEqual(result['status'], 'pass')
        self.assertEqual(revoke.call_args.kwargs['accessor'], 'old')


class MountedFileIdentity(unittest.TestCase):
    def test_inode_required_and_symlinks_and_missing_files_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, other, link = (root / name for name in ('source', 'other', 'link'))
            source.write_text('synthetic')
            other.write_text('synthetic')
            link.symlink_to(source)
            self.assertTrue(lifecycle.mounted_file_matches_source(source, source))
            self.assertFalse(lifecycle.mounted_file_matches_source(source, other))
            self.assertFalse(lifecycle.mounted_file_matches_source(source, link))
            self.assertFalse(lifecycle.mounted_file_matches_source(link, source))
            self.assertFalse(lifecycle.mounted_file_matches_source(source, root / 'missing'))
            self.assertFalse(lifecycle.mounted_file_matches_source(root, root))

    def test_replaced_path_is_denied(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, replacement = root / 'source', root / 'replacement'
            source.write_text('synthetic')
            replacement.write_text('replacement')
            original = lifecycle.os.stat
            def changed_path(path, **kwargs):
                replacement.replace(source)
                return original(path, **kwargs)
            with patch.object(lifecycle.os, 'stat', side_effect=changed_path):
                self.assertFalse(lifecycle.mounted_file_matches_source(source, source))


class ReplacementVerification(unittest.TestCase):
    def test_scoped_read_succeeds_only_after_login_and_self_revocation(self):
        calls = []
        def request(address, path, **kwargs):
            calls.append((path, kwargs))
            if path == 'auth/approle/login':
                return {'auth': {'client_token':'synthetic-token'}}
            if path == 'secret/data/connectors/dnsfilter/production/read-only':
                return {'data': {'data': {'api_key':'synthetic-key'}}}
            if path == 'auth/token/revoke-self':
                return {}
            raise AssertionError('unexpected endpoint')
        with patch.object(lifecycle.base, 'api_request', side_effect=request):
            self.assertTrue(lifecycle.verify_dnsfilter_replacement(
                address='http://invalid', role_id='synthetic-role', secret_id='synthetic-secret'))
        self.assertEqual([row[0] for row in calls], [
            'auth/approle/login', 'secret/data/connectors/dnsfilter/production/read-only',
            'auth/token/revoke-self'])
        self.assertEqual(calls[2][1]['token'], 'synthetic-token')

    def test_failed_or_uncertain_read_and_cleanup_fail_closed(self):
        for failing in ('login', 'missing-key', 'read', 'revoke'):
            calls = []
            def request(address, path, **kwargs):
                calls.append(path)
                if path == 'auth/approle/login':
                    if failing == 'login': raise RuntimeError('synthetic')
                    return {'auth': {'client_token':'synthetic-token'}}
                if path == 'auth/token/revoke-self':
                    if failing == 'revoke': raise RuntimeError('synthetic')
                    return {}
                if failing == 'read': raise RuntimeError('synthetic')
                return {'data': {'data': {} if failing == 'missing-key' else {'api_key':'synthetic'}}}
            with self.subTest(failing=failing), patch.object(lifecycle.base, 'api_request', side_effect=request):
                self.assertFalse(lifecycle.verify_dnsfilter_replacement(
                    address='http://invalid', role_id='synthetic-role', secret_id='synthetic-secret'))
                if failing != 'login': self.assertEqual(calls[-1], 'auth/token/revoke-self')

    def test_invalid_identity_makes_no_api_call(self):
        with patch.object(lifecycle.base, 'api_request', side_effect=AssertionError('unexpected')) as api:
            self.assertFalse(lifecycle.verify_dnsfilter_replacement(
                address='http://invalid', role_id='', secret_id='synthetic-secret'))
        api.assert_not_called()


if __name__ == '__main__':
    unittest.main()
