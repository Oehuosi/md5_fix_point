"""结果落盘的测试。"""

import tempfile
import unittest
from pathlib import Path

from md5fp.results import RESULT_SCHEMA, ResultWriter, read_results


class ResultWriterTests(unittest.TestCase):
    def test_write_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            with ResultWriter(path) as writer:
                writer.write({"kind": "prefix_hit", "score": 5})
                writer.write({"kind": "prefix_hit", "score": 6})

            records = list(read_results(path))
            self.assertEqual(len(records), 2)
            self.assertEqual([r["score"] for r in records], [5, 6])
            for record in records:
                self.assertEqual(record["schema"], RESULT_SCHEMA)
                self.assertIn("timestamp", record)

    def test_appends_across_writers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            with ResultWriter(path) as writer:
                writer.write({"n": 1})
            with ResultWriter(path) as writer:
                writer.write({"n": 2})

            self.assertEqual([r["n"] for r in read_results(path)], [1, 2])

    def test_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs" / "deep" / "results.jsonl"
            with ResultWriter(path) as writer:
                writer.write({"n": 1})
            self.assertTrue(path.is_file())

    def test_unicode_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            with ResultWriter(path) as writer:
                writer.write({"note": "中文记录"})
            (record,) = list(read_results(path))
            self.assertEqual(record["note"], "中文记录")


if __name__ == "__main__":
    unittest.main()
