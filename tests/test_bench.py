"""多后端基准框架的测试。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from md5fp.backends import PythonBackend
from md5fp.bench import benchmark_backend, run_bench


class BenchmarkTests(unittest.TestCase):
    def test_python_backend_record(self):
        record = benchmark_backend(PythonBackend(), trials=2000, batch_size=256)
        self.assertEqual(record["kind"], "backend_bench")
        self.assertEqual(record["backend"], "python")
        self.assertTrue(record["correct"])
        self.assertEqual(record["trials"], 2000)
        self.assertEqual(record["batch_size"], 256)
        self.assertGreater(record["single_per_second"], 0)
        self.assertGreater(record["batch_per_second"], 0)

    def test_run_bench_selection(self):
        records = run_bench(["python"], trials=1000)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["backend"], "python")

    def test_invalid_parameters(self):
        with self.assertRaises(ValueError):
            benchmark_backend(PythonBackend(), trials=0)
        with self.assertRaises(ValueError):
            benchmark_backend(PythonBackend(), trials=10, batch_size=0)


class BenchCliTests(unittest.TestCase):
    def test_bench_cli_writes_run_dir(self):
        from md5fp.cli import main

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "bench"
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(
                    [
                        "bench",
                        "--backend", "python",
                        "--trials", "1000",
                        "--batch-size", "128",
                        "--run-dir", str(run_dir),
                    ]
                )
            self.assertEqual(code, 0)
            payload = json.loads(buffer.getvalue())
            self.assertEqual(payload["records"][0]["backend"], "python")
            self.assertTrue((run_dir / "manifest.json").is_file())
            self.assertTrue((run_dir / "results.jsonl").is_file())

            with (run_dir / "results.jsonl").open(encoding="utf-8") as handle:
                records = [json.loads(line) for line in handle if line.strip()]
            self.assertEqual(records[0]["kind"], "backend_bench")
            self.assertTrue(records[0]["correct"])


if __name__ == "__main__":
    unittest.main()
