"""Fixed DNSFilter mount readback; synthetic containers and files only."""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from tools import jason_boot_recovery as boot


class DNSFilterMountReadback(TestCase):
    def setUp(self):
        self.cid = 'a'*64
        self.info = {'Name':'/jason-runtime', 'Id':self.cid, 'Image':'sha256:'+'b'*64,
                     'State':{'Running':True, 'Pid':123, 'StartedAt':'synthetic'},
                     'Mounts':[{'Source':str(boot.DNSFILTER_SECRET_SOURCE),
                                'Destination':boot.DNSFILTER_SECRET_DESTINATION,
                                'Type':'bind', 'RW':False},
                               {'Source':str(boot.DNSFILTER_ROLE_SOURCE),
                                'Destination':boot.DNSFILTER_ROLE_DESTINATION,
                                'Type':'bind', 'RW':False}]}
        self.stat = SimpleNamespace(st_dev=7, st_ino=8, st_mode=0o100640, st_uid=0,
                                    st_gid=1000, st_size=10, st_mtime_ns=11, st_ctime_ns=12)
        self.stat_patch = patch.object(boot.os, 'lstat', return_value=self.stat)
        self.inspect_patch = patch.object(boot, 'inspect_container', return_value=self.info)
        self.run_patch = patch.object(boot, 'run', return_value=SimpleNamespace(returncode=0))
        for p in (self.stat_patch, self.inspect_patch, self.run_patch):
            p.start(); self.addCleanup(p.stop)

    def test_exact_container_and_actual_probe_required(self):
        self.assertTrue(boot.dnsfilter_credential_mount_current('jason-runtime', self.cid))
        mounted = Path('/proc/123/root') / boot.DNSFILTER_SECRET_DESTINATION.lstrip('/')
        self.assertIn(mounted, [call.args[0] for call in boot.os.lstat.call_args_list])
        self.assertIn(Path('/proc/123/root') / boot.DNSFILTER_ROLE_DESTINATION.lstrip('/'),
                      [call.args[0] for call in boot.os.lstat.call_args_list])
        boot.run.assert_not_called()
        self.assertEqual(boot.inspect_container.call_count, 4)

    def test_stale_inode_reports_not_current(self):
        stale = SimpleNamespace(**{**vars(self.stat), 'st_ino':9})
        boot.os.lstat.side_effect = [self.stat, stale, self.stat, stale]
        self.assertFalse(boot.dnsfilter_credential_mount_current('jason-runtime', self.cid))

    def test_untrusted_component_or_mount_is_denied(self):
        with self.assertRaises(boot.RecoveryError):
            boot.dnsfilter_credential_mount_current('other', self.cid)
        for change in ({'RW':True}, {'Source':'/wrong'}, {'Destination':'/wrong'}, {'Type':'volume'}):
            original = dict(self.info['Mounts'][0]); self.info['Mounts'][0].update(change)
            with self.assertRaises(boot.RecoveryError):
                boot.dnsfilter_credential_mount_current('jason-runtime', self.cid)
            self.info['Mounts'][0] = original
        boot.run.assert_not_called()

    def test_duplicate_mount_and_identity_drift_are_denied(self):
        self.info['Mounts'].append(dict(self.info['Mounts'][0]))
        with self.assertRaises(boot.RecoveryError):
            boot.dnsfilter_credential_mount_current('jason-runtime', self.cid)
        self.info['Mounts'].pop()
        changed = dict(self.info, State=dict(self.info['State'], Pid=999))
        boot.inspect_container.side_effect = [self.info, changed]
        with self.assertRaises(boot.RecoveryError):
            boot.dnsfilter_credential_mount_current('jason-runtime', self.cid)

    def test_missing_mount_and_source_drift_fail_closed(self):
        boot.os.lstat.side_effect = [self.stat, OSError('synthetic mount error')]
        with self.assertRaises(OSError):
            boot.dnsfilter_credential_mount_current('jason-runtime', self.cid)
        changed = SimpleNamespace(**{**vars(self.stat), 'st_ino':9})
        boot.os.lstat.side_effect = [self.stat, self.stat, changed]
        with self.assertRaises(boot.RecoveryError):
            boot.dnsfilter_credential_mount_current('jason-runtime', self.cid)


if __name__ == '__main__':
    main()
