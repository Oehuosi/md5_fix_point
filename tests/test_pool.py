"""进程级多后端分片协调器的测试。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from md5fp.cli import main as cli_main
from md5fp.pool import _worker_command, build_plan, merge, parse_workers, split_range


def run_cli(*argv):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = cli_main(list(argv))
    return code, buffer.getvalue()


class SplitRangeTests(unittest.TestCase):
    def test_equal_split(self):
        self.assertEqual(split_range(0, 100, [1, 1]), [(0, 0, 50), (1, 50, 100)])

    def test_weighted_split(self):
        self.assertEqual(split_range(0, 100, [3, 1]), [(0, 0, 75), (1, 75, 100)])

    def test_covers_range_without_overlap(self):
        segments = split_range(0, 1000, [2, 3, 5])
        self.assertEqual(segments[0][1], 0)
        self.assertEqual(segments[-1][2], 1000)
        for (_, _, hi), (_, lo, _) in zip(segments, segments[1:]):
            self.assertEqual(hi, lo)

    def test_tiny_range_skips_empty_workers(self):
        segments = split_range(0, 2, [1, 1, 1])
        self.assertEqual(segments, [(1, 0, 1), (2, 1, 2)])

    def test_zero_range(self):
        self.assertEqual(split_range(5, 5, [1, 1]), [])


class PlanTests(unittest.TestCase):
    def test_plan_structure(self):
        plan = build_plan(
            0,
            100,
            4,
            [{"backend": "python", "weight": 3}, {"backend": "python", "weight": 1}],
        )
        self.assertEqual(plan["target_k"], 4)
        self.assertEqual(len(plan["workers"]), 2)
        self.assertEqual(plan["workers"][0]["end_index"], "75")
        self.assertEqual(plan["workers"][1]["start_index"], "75")
        self.assertEqual(plan["workers"][1]["end_index"], "100")

    def test_plan_large_domain(self):
        plan = build_plan(
            0,
            2**128,
            8,
            [{"backend": "python", "weight": 1}, {"backend": "python", "weight": 3}],
        )
        self.assertEqual(int(plan["workers"][0]["end_index"]), 2**126)
        self.assertIsNone(plan["workers"][-1]["end_hex"])

    def test_parse_workers_default_and_weight(self):
        self.assertIn("python", [w["backend"] for w in parse_workers([])])
        self.assertEqual(parse_workers(["python:2"])[0]["weight"], 2)

    def test_parse_workers_invalid(self):
        with self.assertRaises(ValueError):
            parse_workers(["does-not-exist:1"])
        with self.assertRaises(ValueError):
            parse_workers(["python:0"])


class PoolRunTests(unittest.TestCase):
    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = run_cli(
                "pool",
                "--start", "0",
                "--end", "20000",
                "--target-k", "2",
                "--worker", "python:1",
                "--worker", "python:1",
                "--run-dir", tmp,
            )
            self.assertEqual(code, 0)

            plan = json.loads((Path(tmp) / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(len(plan["workers"]), 2)
            self.assertEqual(int(plan["workers"][0]["start_index"]), 0)
            self.assertEqual(int(plan["workers"][-1]["end_index"]), 20000)
            self.assertEqual(
                plan["workers"][0]["end_index"], plan["workers"][1]["start_index"]
            )

            status = json.loads((Path(tmp) / "pool-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["coverage"]["processed"], 20000)

            records = [
                json.loads(line)
                for line in (Path(tmp) / "merged-results.jsonl").read_text(
                    encoding="utf-8"
                ).splitlines()
                if line.strip()
            ]
            self.assertTrue(records)
            self.assertTrue(all(r["kind"] == "hit" for r in records))
            self.assertEqual(len({int(r["index"]) for r in records}), len(records))

    def test_plan_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = run_cli(
                "pool",
                "--start", "0",
                "--end", "100",
                "--worker", "python:1",
                "--run-dir", tmp,
                "--plan-only",
            )
            self.assertEqual(code, 0)
            self.assertTrue((Path(tmp) / "plan.json").is_file())
            self.assertFalse((Path(tmp) / "workers").exists())

    def test_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = run_cli(
                "pool",
                "--start", "0",
                "--end", "20000",
                "--target-k", "2",
                "--worker", "python:1",
                "--worker", "python:1",
                "--run-dir", tmp,
                "--worker-max-trials", "100",
            )
            self.assertEqual(code, 0)
            status = json.loads((Path(tmp) / "pool-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "partial")
            self.assertLess(status["coverage"]["processed"], 20000)

            code, _ = run_cli(
                "pool",
                "--resume",
                "--run-dir", tmp,
                "--worker-max-trials", "20000",
            )
            self.assertEqual(code, 0)
            status = json.loads((Path(tmp) / "pool-status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["coverage"]["processed"], 20000)

    def test_merge_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli(
                "pool",
                "--start", "0",
                "--end", "5000",
                "--target-k", "2",
                "--worker", "python:1",
                "--run-dir", tmp,
            )
            merged = Path(tmp) / "merged-results.jsonl"
            self.assertTrue(merged.is_file())
            merged.unlink()

            code, _ = run_cli("pool", "--merge-only", "--run-dir", tmp)
            self.assertEqual(code, 0)
            self.assertTrue(merged.is_file())

    def test_invalid_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = run_cli(
                "pool",
                "--start", "0",
                "--end", "10",
                "--worker", "does-not-exist:1",
                "--run-dir", tmp,
            )
            self.assertEqual(code, 2)


class StopOnHitTests(unittest.TestCase):
    def test_worker_command_passes_flag(self):
        plan = build_plan(0, 100, 4, [{"backend": "python", "weight": 1}])
        with tempfile.TemporaryDirectory() as tmp:
            command = _worker_command(
                plan,
                plan["workers"][0],
                Path(tmp),
                resume=False,
                worker_max_trials=None,
                stop_on_hit=True,
                flush_every=0,
                flush_seconds=5.0,
            )
        self.assertIn("--stop-on-hit", command)
        self.assertIn("--flush-every", command)
        self.assertIn("--flush-seconds", command)

    def test_merge_marks_completed_on_hit(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            plan = build_plan(
                0,
                1000,
                2,
                [{"backend": "python", "weight": 1}, {"backend": "python", "weight": 1}],
            )
            first, second = plan["workers"]
            first_dir = run_dir / "workers" / first["name"]
            second_dir = run_dir / "workers" / second["name"]
            first_dir.mkdir(parents=True)
            second_dir.mkdir(parents=True)
            (first_dir / "status.json").write_text(
                json.dumps({
                    "state": "completed",
                    "reason": "hit",
                    "next_index": int(first["start_index"]) + 10,
                    "trials": 10,
                    "hits": 1,
                }),
                encoding="utf-8",
            )
            with (first_dir / "results.jsonl").open("w", encoding="utf-8") as handle:
                handle.write(json.dumps({
                    "kind": "hit",
                    "score": 2,
                    "index": int(first["start_index"]) + 9,
                    "input": "00",
                }))
                handle.write("\n")
            (second_dir / "status.json").write_text(
                json.dumps({
                    "state": "skipped",
                    "reason": "stop_on_hit",
                    "next_index": int(second["start_index"]),
                    "trials": 0,
                    "hits": 0,
                }),
                encoding="utf-8",
            )

            status = merge(plan, run_dir, stop_on_hit=True)
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["reason"], "hit")
            self.assertTrue(status["stopped_on_hit"])
            self.assertEqual(status["merged_hits"], 1)
            self.assertLess(status["coverage"]["processed"], 1000)

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, _ = run_cli(
                "pool",
                "--start", "0",
                "--end", "2000",
                "--target-k", "1",
                "--worker", "python:1",
                "--worker", "python:1",
                "--run-dir", tmp,
                "--stop-on-hit",
            )
            self.assertEqual(code, 0)
            status = json.loads(
                (Path(tmp) / "pool-status.json").read_text(encoding="utf-8")
            )
            self.assertEqual(status["state"], "completed")
            self.assertEqual(status["reason"], "hit")
            self.assertTrue(status["stopped_on_hit"])
            self.assertGreaterEqual(status["merged_hits"], 1)


if __name__ == "__main__":
    unittest.main()
