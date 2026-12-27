from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.github/scripts'))
from image_source_compat import opensuse_https, verify


class RepositoryTransport(unittest.TestCase):
    def test_refresh_keeps_signatures_and_does_not_redirect_other_mirrors(self):
        definition = {'actions': []}
        opensuse_https(definition)
        opensuse_https(definition)
        self.assertEqual(len(definition['actions']), 1)
        hook = definition['actions'][0]
        self.assertEqual(hook['trigger'], 'post-unpack')
        self.assertIn(hook, verify((ROOT / 'images_yaml/opensuse.yaml').read_text())['actions'])
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / 'test.repo'
            original = ('baseurl=http://download.opensuse.org/tumbleweed/repo/oss/\n'
                        'baseurl=http://cdn.opensuse.org/repo/\ngpgcheck=1\n'
                        'baseurl=http://mirror.example.org/\n')
            repo.write_text(original)
            script = hook['action'].replace('/etc/zypp/repos.d', tmp).replace('sed -i -E', "sed -i.bak -E")
            for _ in range(2):
                subprocess.run(['sh', '-ec', script], check=True)
            self.assertEqual(repo.read_text(), original.replace('http:', 'https:', 2))
