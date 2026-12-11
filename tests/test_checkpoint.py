"""检查点的测试。"""

import tempfile
import unittest
from pathlib import Path

from md5fp.checkpoint import CHECKPOINT_SCHEMA, Checkpoint


class CheckpointTests(unittest.TestCase):
    def test_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp = Checkpoint(Path(tmp) / "state.json")
            self.assertFalse(cp.exists)
            cp.save({"next_index": 123, "best_score": 7})
            self.assertTrue(cp.exists)

            state = cp.load()
            self.assertEqual(state["next_index"], 123)
            self.assertEqual(state["best_score"], 7)
            self.assertEqual(state["schema"], CHECKPOINT_SCHEMA)
            self.assertIn("updated_at", state)

    def test_atomic_write_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            cp = Checkpoint(path)
            cp.save({"a": 1})
            cp.save({"a": 2})
            leftovers = [p.name for p in Path(tmp).iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])
            self.assertEqual(cp.load()["a"], 2)

    def test_try_load_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp = Checkpoint(Path(tmp) / "absent.json")
            self.assertIsNone(cp.try_load())

    def test_load_missing_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp = Checkpoint(Path(tmp) / "absent.json")
            with self.assertRaises(FileNotFoundError):
                cp.load()

    def test_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp = Checkpoint(Path(tmp) / "state.json")
            cp.save({"a": 1})
            cp.clear()
            self.assertFalse(cp.exists)
            cp.clear()  # 再次清除不应报错

    def test_creates_parent_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp = Checkpoint(Path(tmp) / "nested" / "deep" / "state.json")
            cp.save({"a": 1})
            self.assertTrue(cp.exists)


if __name__ == "__main__":
    unittest.main()
