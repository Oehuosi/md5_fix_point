"""原生标量后端的公共加载逻辑（ctypes）。

C / C++ / Rust 共享库都导出同一个 C ABI::

    void md5fp_md5_hex(const uint8_t *data, size_t len, char out[33]);

本模块负责按平台拼出库名、在若干位置查找并加载。查找顺序：

1. 环境变量 ``MD5FP_NATIVE_DIR`` 指向的目录；
2. 源码仓库的 ``native/build/``；
3. ``sys.prefix/lib``；
4. 当前目录；
5. 交给系统动态链接器（``LD_LIBRARY_PATH`` 等）。
"""

from __future__ import annotations

import ctypes
import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .base import Backend

__all__ = ["NativeBackend", "library_filename", "load_library"]

_MASK64 = (1 << 64) - 1
_LIB_CACHE: dict[str, Optional[ctypes.CDLL]] = {}


def library_filename(stem: str) -> str:
    if sys.platform == "darwin":
        return f"lib{stem}.dylib"
    if os.name == "nt":
        return f"{stem}.dll"
    return f"lib{stem}.so"


def _candidate_paths(name: str):
    env_dir = os.environ.get("MD5FP_NATIVE_DIR")
    if env_dir:
        yield Path(env_dir) / name
    yield Path(__file__).resolve().parents[3] / "native" / "build" / name
    yield Path(sys.prefix) / "lib" / name
    yield Path.cwd() / name


@lru_cache(maxsize=None)
def _load(stem: str) -> Optional[ctypes.CDLL]:
    name = library_filename(stem)
    for path in _candidate_paths(name):
        if path.is_file():
            try:
                return ctypes.CDLL(str(path))
            except OSError:
                continue
    try:
        return ctypes.CDLL(name)
    except OSError:
        return None


def load_library(stem: str) -> Optional[ctypes.CDLL]:
    """按名字加载共享库；找不到时返回 ``None``。"""
    return _load(stem)


class NativeBackend(Backend):
    """通过 ctypes 调用原生 ``md5fp_md5_hex`` 的后端基类。"""

    library_stem = ""

    def __init__(self) -> None:
        library = _load(self.library_stem)
        if library is None:
            raise RuntimeError(
                f"未找到 {library_filename(self.library_stem)}；"
                "请先运行 python native/build.py"
            )
        self._library = library
        function = library.md5fp_md5_hex
        function.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p]
        function.restype = None
        self._function = function

        batch = library.md5fp_md5_hex_batch
        batch.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_char),
        ]
        batch.restype = None
        self._batch_function = batch

        scores = library.md5fp_scores_batch
        scores.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_ubyte),
        ]
        scores.restype = None
        self._scores_function = scores

        self._index_scores_function = None
        self.supports_index_scores = False
        try:
            index_scores = library.md5fp_index_scores_batch
        except AttributeError:
            pass
        else:
            index_scores.argtypes = [
                ctypes.c_uint64,
                ctypes.c_uint64,
                ctypes.c_uint64,
                ctypes.c_uint32,
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_ubyte),
            ]
            index_scores.restype = None
            self._index_scores_function = index_scores
            self.supports_index_scores = True

        self.has_avx2 = False
        try:
            has_avx2 = library.md5fp_has_avx2
        except AttributeError:
            pass
        else:
            has_avx2.argtypes = []
            has_avx2.restype = ctypes.c_int
            self.has_avx2 = bool(has_avx2())

        self.has_avx512 = False
        try:
            has_avx512 = library.md5fp_has_avx512
        except AttributeError:
            pass
        else:
            has_avx512.argtypes = []
            has_avx512.restype = ctypes.c_int
            self.has_avx512 = bool(has_avx512())

        # 单线程搜索路径复用同一缓冲区；不要跨线程共享同一个实例。
        self._out = ctypes.create_string_buffer(33)

    def digest_hex(self, data: bytes) -> str:
        self._function(data, len(data), self._out)
        return self._out.value.decode("ascii")

    def digest_hex_many(self, batch) -> list[str]:
        items = list(batch)
        if not items:
            return []
        length = len(items[0])
        if any(len(item) != length for item in items):
            return [self.digest_hex(item) for item in items]

        count = len(items)
        data = b"".join(items)
        out = (ctypes.c_char * (count * 32))()
        self._batch_function(data, count, length, out)
        raw = bytes(out)
        return [raw[i * 32:(i + 1) * 32].decode("ascii") for i in range(count)]

    def score_many(self, texts, target_k: int = 32) -> list[int]:
        """融合批量评分：在原生库里直接完成 MD5 + 前缀比较。"""
        items = list(texts)
        if not items:
            return []
        length = len(items[0])
        if any(len(item) != length for item in items):
            return super().score_many(items, target_k)

        count = len(items)
        data = b"".join(item.encode("ascii") for item in items)
        out = (ctypes.c_ubyte * count)()
        self._scores_function(data, count, length, out)
        return list(out)

    def index_scores(self, start_index: int, count: int, mode: str, seed: int = 0):
        """在原生侧完成"索引 → 候选 → MD5 → 分数"。

        返回 ``count`` 个分数；后端不支持时返回 ``None``。
        """
        if self._index_scores_function is None or count <= 0:
            return None
        mode_id = {"counter": 0, "splitmix": 1}.get(mode)
        if mode_id is None:
            return None

        hi = (start_index >> 64) & _MASK64
        lo = start_index & _MASK64
        out = (ctypes.c_ubyte * count)()
        self._index_scores_function(hi, lo, seed & _MASK64, mode_id, count, out)
        return list(out)

    def info(self) -> dict:
        payload = super().info()
        payload["has_avx2"] = self.has_avx2
        payload["has_avx512"] = self.has_avx512
        return payload

    @classmethod
    def is_available(cls) -> bool:
        return _load(cls.library_stem) is not None
