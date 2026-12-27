from pathlib import Path
import unittest

import yaml


class MirrorTriggers(unittest.TestCase):
    def test_workflow_run_tracks_actual_release_producers(self):
        workflows = Path(__file__).resolve().parents[1] / 'workflows'
        mirror = yaml.safe_load((workflows / 'dufs-release-sync.yml').read_text())
        subscribed = set(mirror['on']['workflow_run']['workflows'])
        producers = set()
        for path in workflows.glob('*.yml'):
            workflow = yaml.safe_load(path.read_text())
            if path.stem in ('hosted-build', 'repair-hostkeys') or any(
                    job.get('uses') == './.github/workflows/hosted-build.yml'
                    for job in workflow['jobs'].values()):
                producers.add(workflow['name'])
        self.assertIn('oracle x86_64', producers)
        self.assertEqual(producers, subscribed)
