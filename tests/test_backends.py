"""后端接口与基准实现的测试。"""

import hashlib
import unittest

from md5fp import backends as backends_module
from md5fp.backends import (
    PythonBackend,
    available_backends,
    backend_infos,
    get_backend,
    register_backend,
    validate_backend,
)
from md5fp.backends.base import Backend, common_prefix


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
        auto = get_backend("auto")
        self.assertIn(auto.name, available_backends())
        if available_backends() == ["python"]:
            self.assertIsInstance(auto, PythonBackend)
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


class MetadataTests(unittest.TestCase):
    def test_python_info(self):
        info = PythonBackend().info()
        self.assertEqual(info["name"], "python")
        self.assertEqual(info["device"], "cpu")
        self.assertIn("priority", info)
        self.assertIn("supports_batch", info)

    def test_backend_infos(self):
        names = [info["name"] for info in backend_infos()]
        self.assertIn("python", names)

    def test_validate_backend(self):
        self.assertTrue(validate_backend("python"))

    def test_score_many_matches_per_item(self):
        backend = PythonBackend()
        texts = [
            "0" * 32,
            "0" * 31 + "1",
            "a" * 32,
            "0123456789abcdef0123456789abcdef",
        ]
        expected = [
            common_prefix(text, backend.digest_hex(text.encode("ascii")))
            for text in texts
        ]
        self.assertEqual(backend.score_many(texts), expected)

    def test_score_many_handles_empty_and_mixed(self):
        backend = PythonBackend()
        texts = ["", "a", "a" * 32]
        expected = [
            common_prefix(text, backend.digest_hex(text.encode("ascii")))
            for text in texts
        ]
        self.assertEqual(backend.score_many(texts), expected)


class AutoSelectionTests(unittest.TestCase):
    def test_auto_prefers_higher_priority(self):
        class HighPriority(Backend):
            name = "test-high-priority"
            priority = 999

            def digest_hex(self, data: bytes) -> str:
                return hashlib.md5(data).hexdigest()

        register_backend(HighPriority)
        try:
            self.assertEqual(get_backend("auto").name, "test-high-priority")
        finally:
            backends_module._REGISTRY.pop("test-high-priority", None)
            backends_module._resolve.cache_clear()
            get_backend.cache_clear()


if __name__ == "__main__":
    unittest.main()
