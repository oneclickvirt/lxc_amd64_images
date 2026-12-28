from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from published_image_suite import matrix


class ExactAssets(unittest.TestCase):
    def setUp(self):
        self.names = ['centos_7_7_x86_64_cloud.tar.xz', 'fedora_40_40_x86_64_cloud.tar.xz',
                      'oracle_7_7_arm64_default.tar.xz', 'debian_12_bookworm_amd64_default_kvm.zip']
        self.assets = [dict(name=name, tag='release', size=128) for name in self.names]

    def test_bounded_exact_selection_does_not_expand_to_suite(self):
        value = matrix(self.assets, 'lxc_amd64_images', 'smoke', 'container', '  '.join(self.names[:2]))
        self.assertEqual([item['image'] for item in value['include']], self.names[:2])

    def test_partial_or_ambiguous_selection_fails(self):
        first, _, arm, vm = self.names
        for image in [' ', first + ' missing.tar.xz', first + ' ' + arm, first + ' ' + vm,
                      first + ' ' + first, '../' + first, ' '.join(str(i) for i in range(33))]:
            with self.subTest(image=image), self.assertRaises(ValueError):
                matrix(self.assets, 'lxc_amd64_images', 'smoke', 'container', image)

    def test_mixed_architecture_vm_retest_uses_correct_runners(self):
        other = self.names[-1].replace('amd64', 'arm64')
        items = self.assets + [dict(name=other, tag='release', size=128)]
        value = matrix(items, 'fixture', 'smoke', 'vm', other + ' ' + self.names[-1])
        self.assertEqual([item['runner'] for item in value['include']], ['ubuntu-24.04', 'ubuntu-24.04-arm'])
