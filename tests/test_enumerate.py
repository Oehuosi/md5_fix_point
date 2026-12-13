"""前缀枚举搜索的测试。"""

import unittest

from md5fp.results import ResultWriter, read_results
from md5fp.search import EnumerateConfig, candidate, run_enumerate


class CandidateTests(unittest.TestCase):
    def test_counter_mode(self):
        self.assertEqual(candidate(0, "counter"), "0" * 32)
        self.assertEqual(candidate(1, "counter"), "0" * 31 + "1")
        self.assertEqual(
            candidate(255, "counter"), "0" * 30 + "ff"
        )

    def test_splitmix_is_deterministic(self):
        self.assertEqual(candidate(12345, "splitmix", 7), candidate(12345, "splitmix", 7))

    def test_splitmix_is_injective_on_sample(self):
        values = {candidate(i, "splitmix", 20261209) for i in range(5000)}
        self.assertEqual(len(values), 5000)

    def test_splitmix_differs_by_seed(self):
        self.assertNotEqual(candidate(0, "splitmix", 1), candidate(0, "splitmix", 2))

    def test_out_of_range_raises(self):
        with self.assertRaises(IndexError):
            candidate(-1)
        with self.assertRaises(IndexError):
            candidate(1 << 128)

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            candidate(0, "nope")


class ConfigTests(unittest.TestCase):
    def test_roundtrip(self):
        config = EnumerateConfig(target_k=10, start_index=5, max_trials=1000)
        self.assertEqual(EnumerateConfig.from_dict(config.to_dict()), config)

    def test_invalid_target(self):
        with self.assertRaises(ValueError):
            EnumerateConfig(target_k=0)
        with self.assertRaises(ValueError):
            EnumerateConfig(target_k=33)


class RunTests(unittest.TestCase):
    def test_finds_low_target(self):
        # k=2 即 8 bit 前缀，期望 2^8=256 次命中；上限给足必中。
        config = EnumerateConfig(target_k=2, max_trials=200_000)
        summary = run_enumerate(config)
        self.assertTrue(summary["hit"])
        self.assertGreaterEqual(summary["best_score"], 2)
        self.assertEqual(
            len(summary["best_input"]), 32
        )

    def test_max_trials_respected_when_no_hit(self):
        # k=8 在 500 次内几乎不可能命中。
        config = EnumerateConfig(target_k=8, max_trials=500)
        summary = run_enumerate(config)
        self.assertFalse(summary["hit"])
        self.assertEqual(summary["trials"], 500)
        self.assertEqual(summary["next_index"], 500)

    def test_resume_matches_one_shot(self):
        one_shot = run_enumerate(EnumerateConfig(target_k=30, max_trials=1000))

        first = run_enumerate(EnumerateConfig(target_k=30, max_trials=400))
        self.assertFalse(first["hit"])
        second = run_enumerate(
            EnumerateConfig(target_k=30, start_index=first["next_index"], max_trials=600),
            resume_state=first,
        )

        self.assertEqual(second["trials"], one_shot["trials"])
        self.assertEqual(second["best_score"], one_shot["best_score"])
        self.assertEqual(second["best_input"], one_shot["best_input"])
        self.assertEqual(second["best_digest"], one_shot["best_digest"])

    def test_batch_matches_single(self):
        common = dict(target_k=2, max_trials=20000, mode="counter")
        single = run_enumerate(EnumerateConfig(batch_size=1, **common))
        batched = run_enumerate(EnumerateConfig(batch_size=4096, **common))
        for key in (
            "hit",
            "trials",
            "next_index",
            "best_score",
            "best_input",
            "best_digest",
        ):
            self.assertEqual(single[key], batched[key], key)

    def test_batch_resume_matches_one_shot(self):
        one_shot = run_enumerate(
            EnumerateConfig(target_k=30, max_trials=5000, batch_size=4096)
        )
        first = run_enumerate(
            EnumerateConfig(target_k=30, max_trials=2000, batch_size=4096)
        )
        second = run_enumerate(
            EnumerateConfig(
                target_k=30,
                start_index=first["next_index"],
                max_trials=3000,
                batch_size=4096,
            ),
            resume_state=first,
        )
        for key in ("trials", "next_index", "best_score", "best_input", "best_digest"):
            self.assertEqual(one_shot[key], second[key], key)

    def test_writes_hit_record(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "results.jsonl"
            with ResultWriter(out) as writer:
                run_enumerate(
                    EnumerateConfig(target_k=2, max_trials=200_000),
                    result_writer=writer,
                )
            records = list(read_results(out))
            kinds = [r["kind"] for r in records]
            self.assertIn("prefix_hit", kinds)
            self.assertIn("enumerate_summary", kinds)
            hit = next(r for r in records if r["kind"] == "prefix_hit")
            self.assertGreaterEqual(hit["score"], 2)


if __name__ == "__main__":
    unittest.main()
