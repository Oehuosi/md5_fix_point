"""Vulkan 后端的正确性测试（shim 不可用时整体跳过）。"""

import unittest

from md5fp.core import prefix_score
from md5fp.search.enumerate import candidate

try:
    from md5fp.backends.vulkan import VulkanBackend, vulkan_available
except Exception:  # pragma: no cover - 导入期错误
    VulkanBackend = None
    vulkan_available = lambda: False  # noqa: E731


@unittest.skipUnless(VulkanBackend is not None and vulkan_available(), "Vulkan 不可用")
class VulkanBackendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = VulkanBackend()

    def expected(self, start, count, mode, seed=0):
        return [
            prefix_score(candidate(start + offset, mode, seed))
            for offset in range(count)
        ]

    def test_digest_matches_hashlib(self):
        self.assertTrue(self.backend.validate())

    def test_index_scores_counter(self):
        start = 123456789
        count = 1000
        self.assertEqual(
            list(self.backend.index_scores(start, count, "counter")),
            self.expected(start, count, "counter"),
        )

    def test_index_scores_splitmix(self):
        start = 987654321
        count = 1000
        seed = 0xDEADBEEF
        self.assertEqual(
            list(self.backend.index_scores(start, count, "splitmix", seed)),
            self.expected(start, count, "splitmix", seed),
        )

    def test_index_scores_crosses_64bit_boundary(self):
        start = (1 << 64) - 37
        count = 256
        self.assertEqual(
            list(self.backend.index_scores(start, count, "counter")),
            self.expected(start, count, "counter"),
        )
        self.assertEqual(
            list(self.backend.index_scores(start, count, "splitmix", 123)),
            self.expected(start, count, "splitmix", 123),
        )

    def test_index_scores_near_domain_end(self):
        start = (1 << 128) - 256
        count = 256
        self.assertEqual(
            list(self.backend.index_scores(start, count, "counter")),
            self.expected(start, count, "counter"),
        )

    def test_index_scores_compact_no_hit(self):
        start = 123456789
        count = 4096
        scores = list(self.backend.index_scores(start, count, "counter"))
        batch_max, returned = self.backend.index_scores_compact(
            start, count, "counter", 0, 32
        )
        self.assertEqual(batch_max, max(scores))
        self.assertIsNone(returned)

    def test_index_scores_compact_hit(self):
        start = 0
        count = 4096
        scores = list(self.backend.index_scores(start, count, "counter"))
        self.assertGreaterEqual(max(scores), 1)
        batch_max, returned = self.backend.index_scores_compact(
            start, count, "counter", 0, 1
        )
        self.assertEqual(batch_max, max(scores))
        self.assertEqual(list(returned), scores)

    def test_index_scores_compact_many(self):
        start = 123456
        count = 512
        batches = 3
        many = self.backend.index_scores_compact_many(
            start, count, batches, "counter", 0, 1
        )
        single = [
            self.backend.index_scores_compact(
                start + i * count, count, "counter", 0, 1
            )
            for i in range(batches)
        ]
        self.assertEqual(many, single)

    def test_index_scores_compact_empty(self):
        self.assertEqual(self.backend.index_scores_compact(0, 0, "counter"), (0, b""))

    def test_index_scores_rejects_bad_arguments(self):
        with self.assertRaises(ValueError):
            self.backend.index_scores(-1, 10, "counter")
        with self.assertRaises(ValueError):
            self.backend.index_scores((1 << 128) - 1, 2, "counter")
        with self.assertRaises(ValueError):
            self.backend.index_scores(0, 10, "unknown")
        self.assertEqual(self.backend.index_scores(0, 0, "counter"), b"")

    def test_info(self):
        info = self.backend.info()
        self.assertEqual(info["name"], "vulkan")
        self.assertEqual(info["device"], "gpu")
        self.assertTrue(info["supports_index_scores_compact"])


if __name__ == "__main__":
    unittest.main()
