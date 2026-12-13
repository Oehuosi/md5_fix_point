"""原生标量后端的正确性测试（未构建共享库时自动跳过）。"""

import hashlib
import unittest

from md5fp.backends import available_backends, get_backend
from md5fp.backends.native_c import NativeCBackend
from md5fp.backends.native_cpp import NativeCppBackend
from md5fp.backends.native_rust import NativeRustBackend

SAMPLES = [
    b"",
    b"hello",
    b"abc",
    b"a" * 55,
    b"a" * 56,
    b"a" * 57,
    b"a" * 64,
    b"a" * 1000,
    bytes(range(256)),
]

NATIVE = [
    cls for cls in (NativeCBackend, NativeCppBackend, NativeRustBackend) if cls.is_available()
]


@unittest.skipUnless(NATIVE, "原生共享库未构建（运行 python native/build.py）")
class NativeBackendTests(unittest.TestCase):
    def test_matches_hashlib(self):
        for cls in NATIVE:
            backend = cls()
            for data in SAMPLES:
                with self.subTest(backend=backend.name, length=len(data)):
                    self.assertEqual(
                        backend.digest_hex(data), hashlib.md5(data).hexdigest()
                    )

    def test_validate(self):
        for cls in NATIVE:
            self.assertTrue(cls().validate(), cls.name)

    def test_output_shape(self):
        for cls in NATIVE:
            result = cls().digest_hex(b"hello")
            self.assertIsInstance(result, str)
            self.assertEqual(len(result), 32)
            self.assertTrue(all(ch in "0123456789abcdef" for ch in result))

    def test_registered_in_available(self):
        names = available_backends()
        for cls in NATIVE:
            self.assertIn(cls.name, names)

    def test_auto_prefers_native_when_built(self):
        # 原生后端 priority 更高；构建后 auto 应选中其中之一。
        self.assertNotEqual(get_backend("auto").name, "python")

    def test_index_scores_all_impls(self):
        import os

        from md5fp.core import common_prefix
        from md5fp.search.enumerate import candidate

        starts = [0, 2**64 - 3, 2**128 - 30]
        for impl in ("scalar", "multibuffer", "avx2", "avx512"):
            os.environ["MD5FP_IMPL"] = impl
            try:
                for cls in NATIVE:
                    backend = cls()
                    for mode in ("counter", "splitmix"):
                        for start in starts:
                            got = backend.index_scores(start, 30, mode, 7)
                            expected = []
                            for i in range(30):
                                text = candidate(start + i, mode, 7)
                                expected.append(
                                    common_prefix(
                                        text,
                                        backend.digest_hex(text.encode("ascii")),
                                    )
                                )
                            with self.subTest(
                                backend=backend.name, impl=impl, mode=mode, start=start
                            ):
                                self.assertEqual(got, expected)
            finally:
                os.environ.pop("MD5FP_IMPL", None)

    def test_index_scores_matches_manual(self):
        from md5fp.core import common_prefix
        from md5fp.search.enumerate import candidate

        starts = [0, 1, 2**64 - 3, 2**128 - 3]
        for cls in NATIVE:
            backend = cls()
            with self.subTest(backend=backend.name):
                self.assertTrue(backend.supports_index_scores)
            for mode in ("counter", "splitmix"):
                for start in starts:
                    count = 3
                    got = backend.index_scores(start, count, mode, seed=7)
                    expected = []
                    for i in range(count):
                        text = candidate(start + i, mode, 7)
                        expected.append(
                            common_prefix(
                                text, backend.digest_hex(text.encode("ascii"))
                            )
                        )
                    with self.subTest(backend=backend.name, mode=mode, start=start):
                        self.assertEqual(got, expected)

    def test_score_many_matches_manual(self):
        from md5fp.core import common_prefix

        texts = [f"{i:032x}" for i in range(500)] + ["a" * 32]
        for cls in NATIVE:
            backend = cls()
            expected = [
                common_prefix(text, backend.digest_hex(text.encode("ascii")))
                for text in texts
            ]
            with self.subTest(backend=backend.name):
                self.assertEqual(backend.score_many(texts), expected)

    def test_batch_matches_single(self):
        for cls in NATIVE:
            backend = cls()
            same_length = [f"{i:032x}".encode("ascii") for i in range(257)]
            with self.subTest(backend=backend.name, case="same_length"):
                self.assertEqual(
                    backend.digest_hex_many(same_length),
                    [backend.digest_hex(item) for item in same_length],
                )
            mixed = [b"", b"a", b"hello", b"a" * 100]
            with self.subTest(backend=backend.name, case="mixed_lengths"):
                self.assertEqual(
                    backend.digest_hex_many(mixed),
                    [backend.digest_hex(item) for item in mixed],
                )
            with self.subTest(backend=backend.name, case="zero_length"):
                self.assertEqual(
                    backend.digest_hex_many([b"", b""]),
                    [backend.digest_hex(b""), backend.digest_hex(b"")],
                )


if __name__ == "__main__":
    unittest.main()
