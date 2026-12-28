"""Run the archive and selection logic against small disposable fixtures."""
from pathlib import Path
import io
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from image_ssh_identity import FEDORA_PRESET, FEDORA_POLICY
from repair_image_hostkeys import repair_tar, inventory
from repair_leap import install_ssh, resolver_mountpoint, ensure_wicked_network
from repair_published_selection import select


class RetainedRepairTests(unittest.TestCase):
    def test_leap_cloud_repair_restores_first_boot_network_and_preserves_custom_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'opensuse_15.6_15.6_arm64_cloud.tar.xz'
            dst = Path(tmp) / 'patched.tar.xz'
            nic = 'etc/sysconfig/network/ifcfg-eth0'
            local = 'usr/lib/systemd/system/cloud-init-local.service'
            disabled = 'etc/cloud/cloud-init.disabled'
            for custom in (None, b"BOOTPROTO='static'"):
                files = {disabled: b'', local: b'unit', 'usr/lib/systemd/system/wicked.service': b'unit',
                         'usr/lib/os-release': b'ID="opensuse-leap"\nVERSION_ID="15.6"\n'}
                if custom:
                    files[nic] = custom
                with tarfile.open(src, 'w:xz') as archive:
                    for name, data in files.items():
                        entry = tarfile.TarInfo('./' + name)
                        entry.size = len(data)
                        archive.addfile(entry, io.BytesIO(data))
                repair_tar(src, dst)
                with tarfile.open(dst, 'r:xz') as archive:
                    self.assertNotIn('./' + disabled, archive.getnames())
                    self.assertEqual(archive.extractfile('./' + nic).read(),
                                     custom or b"STARTMODE='auto'\nBOOTPROTO='dhcp'\n")
                    link = archive.getmember('./etc/systemd/system/cloud-init.target.wants/cloud-init-local.service')
                    self.assertEqual(link.linkname, '/' + local)
            other = src.with_name(src.name.replace('15.6', '15.5'))
            src.rename(other)
            with self.assertRaisesRegex(ValueError, 'identity'):
                repair_tar(other, dst)

    def test_leap_source_refresh_reapplies_one_scoped_dhcp_hook(self):
        from image_source_compat import leap_container_dhcp, verify
        document = {}
        leap_container_dhcp(document)
        leap_container_dhcp(document)
        hook, = document['actions']
        self.assertEqual(hook['releases'], ['15.4', '15.5', '15.6'])
        self.assertEqual(hook['types'], ['container'])
        current = verify((Path(__file__).resolve().parents[2] / 'images_yaml/opensuse.yaml').read_text())
        self.assertIn(hook, current['actions'])

    def test_group_variants_only_within_the_same_publication_lock(self):
        names = ['fedora_40_40_x86_64_cloud.tar.xz', 'fedora_40_40_x86_64_default.tar.xz',
                 'fedora_37_37_x86_64_cloud.tar.xz']
        assets = [dict(name=n, state='uploaded', tag='fedora', size=10) for n in names]
        rows = select(assets, ' '.join(names))['include']
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['image'], ' '.join(names[:2]))
        self.assertEqual(rows[0]['runner'], 'ubuntu-24.04')
        self.assertEqual(rows[1]['image'], names[-1])
        for invalid in ('', '../' + names[0], names[0] + ';id', names[0].replace('.tar.xz', '_kvm.zip'),
                        names[0] + ' ' + names[0], names[0].replace('.tar.xz', '.zip'), names[0].replace('x86_64', 'arm64')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                select([dict(assets[0], name=invalid)], invalid)
        for extra in (dict(distro='debian'), dict(architecture='arm64'), dict(exact_release='99')):
            with self.assertRaises(ValueError):
                select(assets, names[0], **extra)
        for items in ([], [dict(assets[0], tag='processed')], [assets[0]] * 2,
                      [dict(assets[0], size=0)], [dict(assets[0], state='new')]):
            with self.assertRaises(ValueError):
                select(items, names[0])

    def test_resolver_restored_after_success_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'image'
            resolver = root / 'etc/resolv.conf'
            resolver.parent.mkdir(parents=True)
            for original in ('missing', 'empty', 'regular', 'link'):
                for fail in (True, False):
                    with self.subTest(original=original, fail=fail):
                        if original == 'link':
                            resolver.symlink_to('/var/run/netconfig/resolv.conf')
                        elif original != 'missing':
                            resolver.write_text('' if original == 'empty' else 'old dns')
                            resolver.chmod(0o640)
                        before = resolver.lstat() if original != 'missing' else None
                        try:
                            with resolver_mountpoint(root):
                                self.assertFalse(resolver.is_symlink())
                                self.assertEqual(resolver.read_bytes(), b'')
                                if fail:
                                    raise RuntimeError('package failed')
                        except RuntimeError as error:
                            self.assertTrue(fail)
                            self.assertEqual(str(error), 'package failed')
                        if original == 'missing':
                            self.assertFalse(resolver.exists() or resolver.is_symlink())
                        else:
                            self.assertEqual(resolver.lstat().st_ino, before.st_ino)
                            self.assertEqual(resolver.lstat().st_mode, before.st_mode)
                            if original == 'link':
                                self.assertEqual(str(resolver.readlink()), '/var/run/netconfig/resolv.conf')
                            else:
                                self.assertEqual(resolver.read_text(), '' if original == 'empty' else 'old dns')
                            resolver.unlink()
            resolver.parent.rmdir()
            resolver.parent.symlink_to(tmp)
            with self.assertRaises(ValueError), resolver_mountpoint(root):
                self.fail('followed an external directory')

    def test_raw_wicked_dhcp_only_repairs_missing_interfaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'image'
            network = root / 'etc/sysconfig/network'
            network.mkdir(parents=True)
            cfg = network / 'ifcfg-eth0'
            ensure_wicked_network(root)
            self.assertFalse(cfg.exists())
            service = root / 'usr/lib/systemd/system/wicked.service'
            service.parent.mkdir(parents=True)
            service.touch()
            ensure_wicked_network(root)
            self.assertEqual(cfg.read_text(), "STARTMODE='auto'\nBOOTPROTO='dhcp'\n")
            cfg.write_text('existing')
            ensure_wicked_network(root)
            self.assertEqual(cfg.read_text(), 'existing')
            cfg.unlink()
            cfg.symlink_to(Path(tmp) / 'outside')
            with self.assertRaises(ValueError):
                ensure_wicked_network(root)
            self.assertFalse((Path(tmp) / 'outside').exists())
            cfg.unlink()
            network.rmdir()
            network.symlink_to(tmp)
            with self.assertRaises(ValueError):
                ensure_wicked_network(root)
            self.assertFalse((Path(tmp) / 'ifcfg-eth0').exists())

    def test_leap_package_install_requires_exact_image_identity_and_signed_repository(self):
        with tempfile.TemporaryDirectory() as tmp, patch('repair_leap.subprocess.run') as run:
            root = Path(tmp)
            name = 'opensuse_15.6_15.6_x86_64_default.tar.xz'
            for ignored in (name.replace('15.6', '16.0'), name.replace('default', 'cloud'),
                            name.replace('opensuse', 'fedora'), name.replace('.tar.xz', '_kvm.zip')):
                install_ssh(root, ignored)
            release = root / 'usr/lib/os-release'
            release.parent.mkdir(parents=True)
            release.write_text('ID=opensuse-leap\nVERSION_ID=15.4\n')
            with self.assertRaises(ValueError):
                install_ssh(root, name)
            run.assert_not_called()
            release.write_text('ID="opensuse-leap"\nVERSION_ID="15.6"\n')

            (root / 'etc').mkdir()

            def inspect(command, **options):
                index = command.index('/etc/resolv.conf')
                self.assertEqual(command[index-1:index+2], ['--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf'])
                self.assertTrue((root / 'etc/resolv.conf').is_file())
                self.assertEqual(command[0], 'bwrap')
                self.assertIn('--clearenv', command)
                repo = Path(command[command.index('/etc/zypp/repos.d') - 1]) / 'oss.repo'
                self.assertIn('baseurl=https://download.opensuse.org/distribution/leap/15.6/repo/oss/', repo.read_text())
                self.assertIn('repo_gpgcheck=1\npkg_gpgcheck=1', repo.read_text())
                self.assertIn('systemctl --root=/ enable sshd.service', command[-1])
                self.assertTrue(options['check'])
                self.assertNotIn('GH_TOKEN', options['env'])
            run.side_effect = inspect
            install_ssh(root, name)
            run.assert_called_once()

    def test_fedora_cloud_and_default_preserve_unrelated_files_and_generate_keys(self):
        for fedora, cloud in [(True, True), (True, False), (False, True)]:
            with self.subTest(fedora=fedora, cloud=cloud), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = root / ('image_cloud.tar.xz' if cloud else 'image_default.tar.xz')
                dst = root / 'new.tar.xz'
                disabled = 'etc/cloud/cloud-init.disabled'
                socket = 'etc/systemd/system/sockets.target.wants/sshd.socket'
                link = 'etc/systemd/system/cloud-init.target.wants/cloud-init-local.service'
                unit = 'usr/lib/systemd/system/cloud-init-local.service'
                names = ['usr/lib/systemd/system/sshd.service', 'usr/bin/ssh-keygen', unit,
                         disabled, socket, 'etc/ssh/ssh_host_rsa_key']
                if fedora:
                    names.append('etc/fedora-release')
                with tarfile.open(src, 'w:xz') as archive:
                    for name in names:
                        archive.addfile(tarfile.TarInfo('./' + name))
                self.assertEqual(repair_tar(src, dst), 1)
                entries = inventory(dst)
                self.assertEqual(FEDORA_PRESET in entries, fedora)
                self.assertEqual(socket in entries, not fedora)
                self.assertEqual(disabled in entries, not (fedora and cloud))
                self.assertEqual(link in entries, fedora and cloud)
                self.assertIn('etc/systemd/system/image-ssh-hostkeys.service', entries)
                if fedora and cloud:
                    with tarfile.open(dst) as archive:
                        self.assertEqual(archive.getmember('./' + link).linkname, '/' + unit)
                        self.assertEqual(archive.extractfile('./' + FEDORA_PRESET).read(), FEDORA_POLICY.encode())
                dst.replace(src)
                self.assertEqual(repair_tar(src, dst), 0)
                self.assertEqual(entries, inventory(dst))
