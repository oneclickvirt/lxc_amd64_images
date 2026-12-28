import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import legacy_cgroup as compat
import hosted_image_test as runtime


@patch.dict(os.environ, GITHUB_REPOSITORY='oneclickvirt/lxc_amd64_images', RUNNER_ENVIRONMENT='github-hosted')
class LegacyCgroupTests(unittest.TestCase):
    def test_only_the_exact_archives_and_their_repository_are_eligible(self):
        name = 'centos_7_7_x86_64_cloud.tar.xz'
        with patch.object(Path, 'exists', return_value=True):
            self.assertTrue(compat.needs_legacy_host(name))
            for other in [name.replace('_7_7_', '_8_8_'), name + '.old',
                          '../' + name, 'fedora-36-default_20220622_amd64.tar.xz']:
                self.assertFalse(compat.needs_legacy_host(other))
            with patch.dict(os.environ, GITHUB_REPOSITORY='example/images'):
                self.assertFalse(compat.needs_legacy_host(name))
            with patch.dict(os.environ, RUNNER_ENVIRONMENT='self-hosted'), self.assertRaises(RuntimeError):
                compat.validate(Path(name))
        with patch.object(Path, 'exists', return_value=False):
            self.assertFalse(compat.needs_legacy_host(name))

    def test_only_published_first_boot_timeout_can_request_a_comparison(self):
        path = Path(next(iter(compat.ARCHIVES)))
        with patch.object(sys, 'argv', ['suite', '--file', str(path)]), \
             patch.object(runtime, 'unpack', return_value=(path, path)), \
             patch.object(runtime, 'native_test') as native, \
             patch.object(compat, 'needs_legacy_host', return_value=True), \
             patch.object(compat, 'validate') as validate, \
             patch.dict(os.environ, OCV_CHECK_LEGACY_CGROUP=''):
            native.side_effect = runtime.InitialGuestTimeout()
            with self.assertRaises(runtime.InitialGuestTimeout):
                runtime.main()
            os.environ['OCV_CHECK_LEGACY_CGROUP'] = '1'
            native.side_effect = RuntimeError('reboot failed')
            with self.assertRaisesRegex(RuntimeError, 'reboot'):
                runtime.main()
            validate.assert_not_called()
            native.side_effect = runtime.InitialGuestTimeout()
            runtime.main()
            validate.assert_called_once_with(path)
            validate.side_effect = RuntimeError('compatibility guest failed')
            with self.assertRaisesRegex(RuntimeError, 'compatibility guest failed'):
                runtime.main()

    @patch('legacy_cgroup.needs_legacy_host', return_value=True)
    @patch('hosted_image_test.kvm_available', return_value=True)
    @patch('legacy_cgroup.subprocess.Popen')
    @patch('legacy_cgroup.subprocess.run')
    def test_guest_failure_stops_vm_and_removes_keys(self, run, popen, *_):
        name = 'centos_7_7_x86_64_default.tar.xz'
        with patch('legacy_cgroup.os.uname') as uname, patch('hosted_image_test.firmware', return_value=[]):
            uname.return_value.machine = 'aarch64' if '_arm64_' in name else 'x86_64'
            self.exercise_vm(run, popen, name)

    def exercise_vm(self, run, popen, name):
        def command(args, cwd, env, **kwargs):
            self.assertNotIn('GH_TOKEN', env)
            self.assertNotIn('GITHUB_TOKEN', env)
            if args[0] == 'ssh-keygen':
                for suffix in ('', '.pub'):
                    (cwd / (args[-1] + suffix)).write_text('fixture')
            if args[0] == 'cloud-localds':
                cloud = json.loads((cwd/'user-data').read_text().splitlines()[1])
                self.assertFalse(cloud['ssh_pwauth'])
                self.assertIn('systemd.unified_cgroup_hierarchy=0', cloud['write_files'][0]['content'])
            if args[0] == 'ssh':
                self.assertIn('StrictHostKeyChecking=yes', args)
                if 'python3 -u' in args[-1]:
                    self.assertIn(b'native_test(folder, metadata, rootfs', kwargs['input'])
                    raise subprocess.CalledProcessError(1, args)
        run.side_effect = command
        popen.return_value.poll.return_value = None
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, RUNNER_TEMP=tmp, GH_TOKEN='test'):
            with self.assertRaises(subprocess.CalledProcessError):
                compat.validate(Path(name))
            self.assertEqual(list(Path(tmp).iterdir()), [])
        self.assertTrue(any(call.args[0][0] == 'sha256sum' for call in run.call_args_list))
        self.assertIn('hostfwd=tcp:127.0.0.1:', ' '.join(popen.call_args.args[0]))
        popen.return_value.terminate.assert_called_once()
        popen.return_value.wait.assert_called_once()
