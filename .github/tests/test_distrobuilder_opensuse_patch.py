import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from patch_distrobuilder_opensuse import patch_opensuse


class OpenSUSEPatchTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.source = Path(self.tempdir.name) / "opensuse-http.go"
        self.source.write_text(
            'package sources\nimport (\n\t"errors"\n\t"github.com/antchfx/htmlquery"\n)\n'
            'func (s *opensuse) getTarballName(u *url.URL, release, arch string) (string, error) { return "", nil }\n'
            'func (s *opensuse) validateURL(u url.URL, tarball string) bool { return false }\n'
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def test_patch_is_safe_and_idempotent(self):
        patch_opensuse(self.source)
        patched = self.source.read_text()
        self.assertIn("hosted-json-mirror-index", patched)
        self.assertIn('"encoding/json"', patched)
        self.assertNotIn("htmlquery", patched)
        self.assertIn("indexURL := *u", patched)
        self.assertIn('strings.TrimSuffix(indexURL.Path, "/") + "/"', patched)
        patch_opensuse(self.source)
        self.assertEqual(self.source.read_text(), patched)

    def test_unrecognized_source_is_rejected(self):
        self.source.write_text("package sources\n")
        with self.assertRaises(ValueError):
            patch_opensuse(self.source)


if __name__ == "__main__":
    unittest.main()
