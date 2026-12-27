"""Opt-in, synthetic Linux mount-namespace test; never touches host credentials."""
import os
import shutil
import subprocess
import sys
import textwrap
import unittest


@unittest.skipUnless(os.environ.get('JASON_TEST_BIND_MOUNTS') == '1',
                     'requires an explicitly enabled disposable mount namespace')
class BindMountSemantics(unittest.TestCase):
    def test_host_readback_against_real_synthetic_bind_mounts(self):
        unshare = shutil.which('unshare')
        if unshare is None:
            self.skipTest('unshare unavailable')
        fixture = textwrap.dedent('''
            import os, subprocess, tempfile
            from pathlib import Path
            from types import SimpleNamespace
            from unittest.mock import patch
            from tools import jason_boot_recovery as boot
            def command(*args):
                subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            command('mount','--make-rprivate','/')
            with tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                source, runtime, mcp, saved, new=(root/n for n in ('source','runtime','mcp','saved','new'))
                role, role_runtime, role_mcp, role_new=(root/n for n in ('role','role-runtime','role-mcp','role-new'))
                source.write_text('synthetic-old'); source.chmod(0o640)
                role.write_text('synthetic-role'); role.chmod(0o640)
                role_runtime.touch(); role_mcp.touch()
                runtime.touch(); mcp.touch(); os.link(source,saved)
                ids={boot.RUNTIME_CONTAINER:'a'*64,boot.MCP_CONTAINER:'b'*64}
                targets={ids[boot.RUNTIME_CONTAINER]:runtime,ids[boot.MCP_CONTAINER]:mcp}
                role_targets={ids[boot.RUNTIME_CONTAINER]:role_runtime,ids[boot.MCP_CONTAINER]:role_mcp}
                def inspected(component):
                    return {'Name':'/'+component,'Id':ids[component],'Image':'sha256:'+'c'*64,
                            'State':{'Running':True,'Pid':os.getpid(),'StartedAt':'synthetic'},
                            'Mounts':[{'Source':str(source),'Destination':boot.DNSFILTER_SECRET_DESTINATION,
                                       'Type':'bind','RW':False},
                                      {'Source':str(role),'Destination':boot.DNSFILTER_ROLE_DESTINATION,
                                       'Type':'bind','RW':False}]}
                real_lstat=os.lstat
                def synthetic_lstat(path):
                    s=real_lstat(path)
                    if str(path) not in (str(source),str(role)) and not str(path).startswith('/proc/'+str(os.getpid())+'/root/'):
                        return s
                    # The fixture maps one user and group, so represent the
                    # production source GID as metadata while retaining the
                    # actual kernel-reported device, inode, mode and times.
                    return SimpleNamespace(st_dev=s.st_dev,st_ino=s.st_ino,st_mode=s.st_mode,
                        st_uid=s.st_uid,st_gid=1000,st_size=s.st_size,
                        st_mtime_ns=s.st_mtime_ns,st_ctime_ns=s.st_ctime_ns)
                def check(expected):
                    actual=[]
                    for c in (boot.RUNTIME_CONTAINER,boot.MCP_CONTAINER):
                        with patch.object(boot,'DNSFILTER_SECRET_DESTINATION',str(targets[ids[c]])), \\
                             patch.object(boot,'DNSFILTER_ROLE_DESTINATION',str(role_targets[ids[c]])):
                            actual.append(boot.dnsfilter_credential_mount_current(c,ids[c]))
                    actual=tuple(actual)
                    assert actual==expected,(actual,expected)
                for dest in (runtime,mcp): command('mount','--bind',str(source),str(dest))
                for dest in (role_runtime,role_mcp): command('mount','--bind',str(role),str(dest))
                try:
                    with patch.object(boot,'DNSFILTER_SECRET_SOURCE',source), \\
                         patch.object(boot,'DNSFILTER_ROLE_SOURCE',role), \\
                         patch.object(boot,'inspect_container',side_effect=inspected), \\
                         patch.object(boot.os,'lstat',side_effect=synthetic_lstat):
                        check((True,True))
                        new.write_text('synthetic-new'); new.chmod(0o640); os.replace(new,source)
                        check((False,False))
                        command('umount',str(runtime)); command('mount','--bind',str(source),str(runtime))
                        check((True,False))
                        os.replace(saved,source)
                        command('umount',str(runtime)); command('mount','--bind',str(source),str(runtime))
                        check((True,True))
                        role_new.write_text('synthetic-new-role'); role_new.chmod(0o640); os.replace(role_new,role)
                        check((False,False))
                        command('umount',str(role_runtime)); command('mount','--bind',str(role),str(role_runtime))
                        check((True,False))
                        command('umount',str(role_mcp)); command('mount','--bind',str(role),str(role_mcp))
                        check((True,True))
                finally:
                    for dest in (runtime,mcp,role_runtime,role_mcp): command('umount',str(dest))
            print('HOST_READBACK_FIXTURE=PASS')
        ''')
        result = subprocess.run([unshare,'--user','--map-root-user','--mount',
                                 sys.executable,'-B','-c',fixture],
                                env={'PATH':os.defpath,'LANG':'C.UTF-8'},
                                capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('HOST_READBACK_FIXTURE=PASS',result.stdout)

    def test_replacement_partial_remount_and_rollback(self):
        unshare = shutil.which('unshare')
        if unshare is None:
            self.skipTest('unshare unavailable')
        fixture = textwrap.dedent('''
            import os, subprocess, tempfile
            from pathlib import Path
            from tools.provider_secret_lifecycle import mounted_file_matches_source
            def command(*args):
                subprocess.run(args, check=True, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, text=True)
            def identity(path):
                info=os.stat(path)
                return info.st_dev, info.st_ino
            command('mount', '--make-rprivate', '/')
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, runtime, mcp = (root / n for n in ('source', 'runtime', 'mcp'))
                saved, new = root / 'saved', root / 'new'
                source.write_text('OLD'); runtime.touch(); mcp.touch()
                os.link(source, saved)
                for target in (runtime, mcp): command('mount', '--bind', str(source), str(target))
                try:
                    assert mounted_file_matches_source(source, runtime)
                    assert mounted_file_matches_source(source, mcp)
                    new.write_text('NEW'); os.replace(new, source)
                    assert (source.read_text(),runtime.read_text(),mcp.read_text()) == ('NEW','OLD','OLD')
                    assert identity(runtime) == identity(mcp) != identity(source)
                    assert not mounted_file_matches_source(source, runtime)
                    assert not mounted_file_matches_source(source, mcp)
                    command('umount',str(runtime)); command('mount','--bind',str(source),str(runtime))
                    assert (source.read_text(),runtime.read_text(),mcp.read_text()) == ('NEW','NEW','OLD')
                    assert identity(source) == identity(runtime) != identity(mcp)
                    assert mounted_file_matches_source(source, runtime)
                    assert not mounted_file_matches_source(source, mcp)
                    os.replace(saved, source)
                    command('umount',str(runtime)); command('mount','--bind',str(source),str(runtime))
                    assert (source.read_text(),runtime.read_text(),mcp.read_text()) == ('OLD','OLD','OLD')
                    assert identity(source) == identity(runtime) == identity(mcp)
                    assert mounted_file_matches_source(source, runtime)
                    assert mounted_file_matches_source(source, mcp)
                    new.write_text('NEW'); os.replace(new, source)
                    for target in (runtime, mcp):
                        command('umount',str(target)); command('mount','--bind',str(source),str(target))
                    assert (source.read_text(),runtime.read_text(),mcp.read_text()) == ('NEW','NEW','NEW')
                    assert identity(source) == identity(runtime) == identity(mcp)
                finally:
                    for target in (runtime, mcp): command('umount',str(target))
            print('SYNTHETIC_BIND_MOUNT_FIXTURE=PASS')
        ''')
        result = subprocess.run([unshare, '--user', '--map-root-user', '--mount',
                                 sys.executable, '-B', '-c', fixture],
                                env={'PATH':os.defpath, 'LANG':'C.UTF-8'},
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('SYNTHETIC_BIND_MOUNT_FIXTURE=PASS', result.stdout)


if __name__ == '__main__': unittest.main()
