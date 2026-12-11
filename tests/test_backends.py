"""后端接口与基准实现的测试。"""

import hashlib
import unittest

from md5fp.backends import (
    PythonBackend,
    available_backends,
    get_backend,
    register_backend,
)
from md5fp.backends.base import Backend


class PythonBackendTests(unittest.TestCase):
    def test_matches_hashlib(self):
        backend = PythonBackend()
        for data in (b"", b"hello", bytes(range(256)) * 3):
            self.assertEqual(
                backend.digest_hex(data), hashlib.md5(data).hexdigest()
            )

    def test_batch_matches_single(self):
        backend = PythonBackend()
        batch = [b"a", b"b", b"c", b""]
        self.assertEqual(
            backend.digest_hex_many(batch),
            [backend.digest_hex(item) for item in batch],
        )


class RegistryTests(unittest.TestCase):
    def test_available_backends_contains_python(self):
        self.assertIn("python", available_backends())

    def test_get_backend_auto_and_named(self):
        self.assertIsInstance(get_backend("auto"), PythonBackend)
        self.assertIsInstance(get_backend("python"), PythonBackend)

    def test_get_backend_is_cached(self):
        self.assertIs(get_backend("python"), get_backend("python"))

    def test_unknown_backend_raises(self):
        with self.assertRaises(ValueError):
            get_backend("does-not-exist")

    def test_register_requires_name(self):
        class Nameless(Backend):
            def digest_hex(self, data: bytes) -> str:  # pragma: no cover
                return ""

        with self.assertRaises(ValueError):
            register_backend(Nameless)


if __name__ == "__main__":
    unittest.main()
