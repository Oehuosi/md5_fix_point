"""周期轨搜索的测试（用玩具映射验证 Brent 算法）。"""

import unittest

from md5fp.search import OrbitTooLong, find_cycle, orbit_report, walk_prefix

RECORD_12 = "54db1011d76dc70a0a9df3ff3e0b390f"


class FindCycleTests(unittest.TestCase):
    def test_pure_cycle(self):
        # 0 -> 3 -> 6 -> 9 -> 2 -> 5 -> 8 -> 1 -> 4 -> 7 -> 0：纯环，无尾。
        tail, cycle, _ = find_cycle(lambda x: (x + 3) % 10, 0)
        self.assertEqual((tail, cycle), (0, 10))

    def test_tail_then_fixed_point(self):
        # 5 -> 2 -> 1 -> 0 -> 0：尾长 3，环长 1。
        tail, cycle, _ = find_cycle(lambda x: x // 2, 5)
        self.assertEqual((tail, cycle), (3, 1))

    def test_immediate_fixed_point(self):
        tail, cycle, _ = find_cycle(lambda x: x, 42)
        self.assertEqual((tail, cycle), (0, 1))

    def test_max_steps_raises_for_divergent_orbit(self):
        with self.assertRaises(OrbitTooLong):
            find_cycle(lambda x: x + 1, 0, max_steps=100)

    def test_invalid_max_steps(self):
        with self.assertRaises(ValueError):
            find_cycle(lambda x: x, 0, max_steps=0)


class RealMd5OrbitTests(unittest.TestCase):
    def test_walk_prefix_returns_valid_shape(self):
        result = walk_prefix(RECORD_12, 200)
        self.assertGreaterEqual(result["score"], 0)
        self.assertEqual(len(result["input"]), 32)
        self.assertEqual(len(result["digest"]), 32)

    def test_orbit_report_unconverged_within_budget(self):
        # 真实 MD5 轨道不可能在 1000 步内成环。
        with self.assertRaises(OrbitTooLong):
            orbit_report(RECORD_12, max_steps=1000, prefix_steps=10)

    def test_orbit_report_rejects_non_hex32(self):
        with self.assertRaises(ValueError):
            orbit_report("hello", max_steps=10)


if __name__ == "__main__":
    unittest.main()
