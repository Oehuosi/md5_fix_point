"""命令行入口的测试。"""

import hashlib
import io
import json
import unittest
from contextlib import redirect_stdout

from md5fp.cli import KNOWN_RECORDS, main


def run_cli(*argv):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = main(list(argv))
    return code, buffer.getvalue()


class CliTests(unittest.TestCase):
    def test_digest(self):
        code, out = run_cli("digest", "hello")
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), hashlib.md5(b"hello").hexdigest())

    def test_score_known_record(self):
        text, _, expected, _ = KNOWN_RECORDS[1]
        code, out = run_cli("score", text)
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["score"], expected)
        self.assertFalse(payload["is_fixed_point"])

    def test_self_check_passes(self):
        code, out = run_cli("self-check")
        self.assertEqual(code, 0)
        self.assertIn("OK", out)
        self.assertNotIn("FAIL", out)

    def test_backends_lists_python(self):
        code, out = run_cli("backends")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("python", payload["available"])

    def test_enumerate_low_target_finds_hit(self):
        code, out = run_cli("enumerate", "--k", "2", "--max-trials", "200000")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["hit"])
        self.assertGreaterEqual(payload["best_score"], 2)

    def test_enumerate_run_dir_writes_manifest(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "E-9000"
            code, _ = run_cli(
                "enumerate",
                "--k",
                "2",
                "--max-trials",
                "200000",
                "--run-dir",
                str(run_dir),
            )
            self.assertEqual(code, 0)
            self.assertTrue((run_dir / "manifest.json").is_file())
            self.assertTrue((run_dir / "results.jsonl").is_file())
            self.assertTrue((run_dir / "checkpoint.json").is_file())
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["params"]["target_k"], 2)
            self.assertEqual(manifest["params"]["search"], "enumerate")

    def test_version_flag(self):
        import contextlib

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            with self.assertRaises(SystemExit) as ctx:
                main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("md5fp", buffer.getvalue())


if __name__ == "__main__":
    unittest.main()
