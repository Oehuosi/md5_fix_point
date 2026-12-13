"""单核有序遍历接口的测试。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from md5fp import walk


def _native_rust_available():
    try:
        from md5fp.backends.native_rust import NativeRustBackend

        return NativeRustBackend.is_available()
    except Exception:
        return False


NATIVE_RUST = _native_rust_available()


def read_jsonl(path):
    with Path(path).open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class PointTests(unittest.TestCase):
    def test_parse_hex(self):
        self.assertEqual(walk.parse_point("0" * 32), 0)
        self.assertEqual(walk.parse_point("0" * 31 + "1"), 1)
        self.assertEqual(walk.parse_point("f" * 32), 2**128 - 1)

    def test_parse_decimal_and_prefixed(self):
        self.assertEqual(walk.parse_point("16"), 16)
        self.assertEqual(walk.parse_point("0x10"), 16)
        self.assertEqual(walk.parse_point("0b1010"), 10)

    def test_parse_out_of_range(self):
        with self.assertRaises(ValueError):
            walk.parse_point(str(2**128 + 1))
        with self.assertRaises(ValueError):
            walk.parse_point("-1")

    def test_index_hex_roundtrip(self):
        for i in (0, 1, 12345, 2**128 - 1):
            self.assertEqual(walk.parse_point(walk.index_to_hex(i)), i)
        self.assertEqual(walk.index_to_hex(2**128 - 1), "f" * 32)

    def test_common_prefix(self):
        self.assertEqual(walk.common_prefix("abc", "abc"), 3)
        self.assertEqual(walk.common_prefix("abc", "abd"), 2)
        self.assertEqual(walk.common_prefix("abc", "xbc"), 0)


class RunTests(unittest.TestCase):
    def _args(self, tmp, **overrides):
        argv = [
            "--status", str(Path(tmp) / "status.json"),
            "--results", str(Path(tmp) / "results.jsonl"),
            "--quiet",
        ]
        for key, value in overrides.items():
            if value is True:
                argv.append(f"--{key.replace('_', '-')}")
            elif value is not None:
                argv.extend([f"--{key.replace('_', '-')}", str(value)])
        return walk.build_parser().parse_args(argv)

    def test_completes_and_records_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="0", end="50000", target_k="1")
            self.assertEqual(walk.run_from_namespace(args), 0)

            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["reason"], "end")
            self.assertEqual(status["next_index"], 50000)
            self.assertEqual(status["trials"], 50000)
            self.assertGreaterEqual(status["hits"], 1)
            self.assertIn("trials_per_second", status)
            self.assertEqual(status["start_index"], 0)

            records = read_jsonl(Path(tmp) / "results.jsonl")
            hits = [r for r in records if r["kind"] == "hit"]
            summaries = [r for r in records if r["kind"] == "summary"]
            self.assertEqual(len(summaries), 1)
            self.assertGreaterEqual(len(hits), 1)
            self.assertTrue(all(r["score"] >= 1 for r in hits))

    def test_end_is_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="100", end="100", target_k="32")
            self.assertEqual(walk.run_from_namespace(args), 0)
            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["trials"], 0)
            self.assertEqual(status["next_index"], 100)
            self.assertEqual(status["state"], "completed")

    def test_max_trials_pauses_and_resume_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._args(
                tmp, start="0", end="100000", target_k="32", max_trials="1000"
            )
            walk.run_from_namespace(first)
            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "paused")
            self.assertEqual(status["reason"], "max_trials")
            self.assertEqual(status["next_index"], 1000)
            self.assertEqual(status["trials"], 1000)

            second = self._args(
                tmp, end="2000", target_k="32", max_trials="1000", resume=True
            )
            walk.run_from_namespace(second)
            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["next_index"], 2000)
            self.assertEqual(status["trials"], 2000)
            self.assertEqual(status["state"], "completed")

    def test_batch_matches_single(self):
        with tempfile.TemporaryDirectory() as tmp_a, tempfile.TemporaryDirectory() as tmp_b:
            single = self._args(
                tmp_a, start="0", end="30000", target_k="2", batch_size="1"
            )
            batched = self._args(
                tmp_b, start="0", end="30000", target_k="2", batch_size="4096"
            )
            walk.run_from_namespace(single)
            walk.run_from_namespace(batched)

            sa = json.loads((Path(tmp_a) / "status.json").read_text(encoding="utf-8"))
            sb = json.loads((Path(tmp_b) / "status.json").read_text(encoding="utf-8"))
            for key in (
                "state",
                "next_index",
                "trials",
                "hits",
                "best_score",
                "best_input",
                "best_digest",
            ):
                self.assertEqual(sa[key], sb[key], key)

            hits_a = [
                r["index"]
                for r in read_jsonl(Path(tmp_a) / "results.jsonl")
                if r["kind"] == "hit"
            ]
            hits_b = [
                r["index"]
                for r in read_jsonl(Path(tmp_b) / "results.jsonl")
                if r["kind"] == "hit"
            ]
            self.assertEqual(hits_a, hits_b)

    @unittest.skipUnless(NATIVE_RUST, "native_rust 未构建")
    def test_batch_native_matches_python(self):
        with tempfile.TemporaryDirectory() as tmp_py, tempfile.TemporaryDirectory() as tmp_native:
            python_args = self._args(
                tmp_py, start="0", end="20000", target_k="2"
            )
            native_args = self._args(
                tmp_native,
                start="0",
                end="20000",
                target_k="2",
                backend="native_rust",
                batch_size="4096",
            )
            walk.run_from_namespace(python_args)
            walk.run_from_namespace(native_args)

            sp = json.loads((Path(tmp_py) / "status.json").read_text(encoding="utf-8"))
            sn = json.loads((Path(tmp_native) / "status.json").read_text(encoding="utf-8"))
            for key in ("next_index", "trials", "hits", "best_score", "best_input"):
                self.assertEqual(sp[key], sn[key], key)

            hp = [
                r["index"]
                for r in read_jsonl(Path(tmp_py) / "results.jsonl")
                if r["kind"] == "hit"
            ]
            hn = [
                r["index"]
                for r in read_jsonl(Path(tmp_native) / "results.jsonl")
                if r["kind"] == "hit"
            ]
            self.assertEqual(hp, hn)

    def test_batch_resume_matches_one_shot(self):
        with (
            tempfile.TemporaryDirectory() as tmp_one,
            tempfile.TemporaryDirectory() as tmp_resume,
        ):
            one = self._args(
                tmp_one, start="0", end="20000", target_k="2", batch_size="4096"
            )
            walk.run_from_namespace(one)

            first = self._args(
                tmp_resume,
                start="0",
                end="20000",
                target_k="2",
                batch_size="4096",
                max_trials="100",
            )
            walk.run_from_namespace(first)
            status = json.loads(
                (Path(tmp_resume) / "status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(status["state"], "paused")

            second = self._args(
                tmp_resume,
                end="20000",
                target_k="2",
                batch_size="4096",
                max_trials="20000",
                resume=True,
            )
            walk.run_from_namespace(second)

            sa = json.loads((Path(tmp_one) / "status.json").read_text(encoding="utf-8"))
            sb = json.loads((Path(tmp_resume) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(sb["state"], "completed")
            for key in ("next_index", "trials", "hits", "best_score"):
                self.assertEqual(sa[key], sb[key], key)

    def test_stop_on_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(
                tmp, start="0", end="1000000", target_k="1", stop_on_hit=True
            )
            walk.run_from_namespace(args)
            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["reason"], "hit")
            self.assertEqual(status["hits"], 1)
            self.assertLess(status["next_index"], 1000000)

    def test_results_contain_only_hits(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="0", end="20000", target_k="2")
            walk.run_from_namespace(args)
            records = read_jsonl(Path(tmp) / "results.jsonl")
            non_summary = [r for r in records if r["kind"] != "summary"]
            self.assertTrue(non_summary)
            self.assertTrue(all(r["kind"] == "hit" and r["score"] >= 2 for r in non_summary))

    def test_rejects_missing_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, end="100")
            self.assertEqual(walk.run_from_namespace(args), 2)

    def test_rejects_bad_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="100", end="50")
            self.assertEqual(walk.run_from_namespace(args), 2)

    def test_rejects_bad_target_k(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="0", end="10", target_k="0")
            self.assertEqual(walk.run_from_namespace(args), 2)


class BackendOptionTests(unittest.TestCase):
    def _args(self, tmp, **overrides):
        argv = [
            "--status", str(Path(tmp) / "status.json"),
            "--results", str(Path(tmp) / "results.jsonl"),
            "--quiet",
        ]
        for key, value in overrides.items():
            if value is True:
                argv.append(f"--{key.replace('_', '-')}")
            elif value is not None:
                argv.extend([f"--{key.replace('_', '-')}", str(value)])
        return walk.build_parser().parse_args(argv)

    def test_status_records_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="0", end="100", target_k="32")
            self.assertEqual(walk.run_from_namespace(args), 0)
            status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["backend"], "python")

    def test_backend_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / "custom_backend.py"
            module.write_text(
                "import hashlib\n"
                "class CustomBackend:\n"
                "    name = 'custom'\n"
                "    def digest_hex(self, data):\n"
                "        return hashlib.md5(data).hexdigest()\n",
                encoding="utf-8",
            )
            sys.path.insert(0, tmp)
            try:
                args = self._args(
                    tmp,
                    start="0",
                    end="1000",
                    target_k="1",
                    backend_module="custom_backend:CustomBackend",
                )
                self.assertEqual(walk.run_from_namespace(args), 0)
                status = json.loads((Path(tmp) / "status.json").read_text(encoding="utf-8"))
                self.assertEqual(status["next_index"], 1000)
                self.assertEqual(status["backend"], "custom")
            finally:
                sys.path.remove(tmp)

    def test_unknown_backend_returns_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp, start="0", end="10", backend="does-not-exist")
            self.assertEqual(walk.run_from_namespace(args), 2)


class CliIntegrationTests(unittest.TestCase):
    def test_md5fp_walk_subcommand(self):
        from md5fp.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            code = main(
                [
                    "walk",
                    "--start", "0",
                    "--end", "2000",
                    "--target-k", "1",
                    "--status", str(Path(tmp) / "s.json"),
                    "--results", str(Path(tmp) / "r.jsonl"),
                    "--quiet",
                ]
            )
            self.assertEqual(code, 0)
            status = json.loads((Path(tmp) / "s.json").read_text(encoding="utf-8"))
            self.assertEqual(status["next_index"], 2000)


if __name__ == "__main__":
    unittest.main()
