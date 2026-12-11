"""核心原语的测试。"""

import hashlib
import unittest

from md5fp import core

# 公开纪录（docs/PRIOR_ART.md 中有出处）
RECORD_12 = "54db1011d76dc70a0a9df3ff3e0b390f"
RECORD_12_DIGEST = "54db1011d76d137956603122ad86d762"
RECORD_13 = "4b43057c630442cee0f28d8cb828f2ac"
RECORD_13_DIGEST = "4b43057c630443e287ab2bbb72af534a"


class CoreTests(unittest.TestCase):
    def test_domain_constants(self):
        self.assertEqual(core.DOMAIN_BITS, 128)
        self.assertEqual(core.DOMAIN_SIZE, 1 << 128)
        self.assertEqual(core.HEX_LENGTH, 32)

    def test_is_hex32(self):
        self.assertTrue(core.is_hex32(RECORD_12))
        self.assertTrue(core.is_hex32("0" * 32))
        self.assertFalse(core.is_hex32("0" * 31))
        self.assertFalse(core.is_hex32("0" * 33))
        self.assertFalse(core.is_hex32(RECORD_12.upper()))
        self.assertFalse(core.is_hex32("g" * 32))
        self.assertFalse(core.is_hex32(None))

    def test_require_hex32_raises(self):
        with self.assertRaises(ValueError):
            core.require_hex32("not-a-hash")
        self.assertEqual(core.require_hex32(RECORD_12), RECORD_12)

    def test_md5_hex_matches_hashlib(self):
        for data in (b"", b"hello", bytes(range(256))):
            self.assertEqual(core.md5_hex(data), hashlib.md5(data).hexdigest())

    def test_f_known_values(self):
        self.assertEqual(core.f(RECORD_12), RECORD_12_DIGEST)
        self.assertEqual(core.f(RECORD_13), RECORD_13_DIGEST)

    def test_f_rejects_non_hex32(self):
        with self.assertRaises(ValueError):
            core.f("hello")

    def test_common_prefix(self):
        self.assertEqual(core.common_prefix("abc", "abc"), 3)
        self.assertEqual(core.common_prefix("abc", "abd"), 2)
        self.assertEqual(core.common_prefix("abc", "xbc"), 0)
        self.assertEqual(core.common_prefix("abc", "abcd"), 3)

    def test_prefix_scores_match_records(self):
        self.assertEqual(core.prefix_score(RECORD_12), 12)
        self.assertEqual(core.prefix_score(RECORD_13), 13)

    def test_prefix_score_accepts_precomputed_digest(self):
        self.assertEqual(
            core.prefix_score(RECORD_13, digest=RECORD_13_DIGEST), 13
        )

    def test_records_are_not_fixed_points(self):
        self.assertFalse(core.is_fixed_point(RECORD_12))
        self.assertFalse(core.is_fixed_point(RECORD_13))

    def test_fixed_point_detection(self):
        # 构造一个必然是不动点的输入是不现实的（那正是本项目要解决的事），
        # 这里只验证判定的方向性：f(x) != x 时必须返回 False。
        self.assertFalse(core.is_fixed_point("0" * 32))


if __name__ == "__main__":
    unittest.main()
