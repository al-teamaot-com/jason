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
