"""运行清单的测试。"""

import json
import tempfile
import unittest
from pathlib import Path

from md5fp.manifest import (
    MANIFEST_SCHEMA,
    collect_manifest,
    new_run_id,
    write_manifest,
)


class ManifestTests(unittest.TestCase):
    def test_collect_has_required_keys(self):
        manifest = collect_manifest(params={"k": 10})
        for key in (
            "schema",
            "created_at",
            "md5fp_version",
            "python_version",
            "platform",
            "argv",
            "cwd",
            "params",
        ):
            self.assertIn(key, manifest)
        self.assertEqual(manifest["schema"], MANIFEST_SCHEMA)
        self.assertEqual(manifest["params"], {"k": 10})

    def test_write_roundtrip_and_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "manifest.json"
            write_manifest(path, collect_manifest(params={"a": 1}))
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["params"], {"a": 1})
            leftovers = [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_write_fills_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "manifest.json"
            payload = write_manifest(path, {"params": {}})
            self.assertEqual(payload["schema"], MANIFEST_SCHEMA)
            self.assertIn("created_at", payload)

    def test_new_run_id_is_sortable_prefix(self):
        run_id = new_run_id("E-0006")
        self.assertTrue(run_id.startswith("E-0006-"))
        self.assertRegex(run_id, r"^E-0006-\d{8}T\d{6}\.\d+Z$")


if __name__ == "__main__":
    unittest.main()
