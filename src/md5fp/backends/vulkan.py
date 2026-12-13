"""Vulkan compute 后端（ctypes 加载 native/vulkan 的 C shim）。

C shim 负责 Vulkan 实例/设备/管线/描述符/命令缓冲，GLSL 内核在设备上完成
counter/splitmix → MD5 → 前缀比较，并按 workgroup 归约出局部最大值。
Python 侧只做参数校验与结果搬运。

构建：``python native/build.py --only vulkan``（需要 ``libvulkan-dev``、
``glslangValidator``、``spirv-opt``）。产物在 ``native/build/``，不提交。
"""

from __future__ import annotations

import ctypes
from typing import Optional

from .base import Backend
from .native import load_library
from .python import PythonBackend

__all__ = ["VulkanBackend", "vulkan_available"]

_MASK64 = (1 << 64) - 1
_DOMAIN_SIZE = 1 << 128


def _load():
    library = load_library("md5fp_vulkan")
    if library is None:
        return None
    library.md5fp_vulkan_available.argtypes = []
    library.md5fp_vulkan_available.restype = ctypes.c_int
    library.md5fp_vulkan_device_name.argtypes = []
    library.md5fp_vulkan_device_name.restype = ctypes.c_char_p
    library.md5fp_vulkan_last_error.argtypes = []
    library.md5fp_vulkan_last_error.restype = ctypes.c_char_p
    library.md5fp_vulkan_run.argtypes = [
        ctypes.c_uint64,
        ctypes.c_uint64,
        ctypes.c_uint64,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.POINTER(ctypes.c_int),
    ]
    library.md5fp_vulkan_run.restype = ctypes.c_int
    library.md5fp_vulkan_read_scores.argtypes = [
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.c_uint64,
    ]
    library.md5fp_vulkan_read_scores.restype = ctypes.c_int
    library.md5fp_vulkan_run_many.argtypes = [
        ctypes.c_uint64,
        ctypes.c_uint64,
        ctypes.c_uint64,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
    ]
    library.md5fp_vulkan_run_many.restype = ctypes.c_int
    library.md5fp_vulkan_read_scores_slot.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.c_uint64,
    ]
    library.md5fp_vulkan_read_scores_slot.restype = ctypes.c_int
    return library


def vulkan_available() -> bool:
    library = _load()
    return bool(library is not None and library.md5fp_vulkan_available())


class VulkanBackend(Backend):
    """Vulkan compute 后端（RADV / 目标 GPU）。"""

    name = "vulkan"
    description = "Vulkan compute GPU 后端（index_scores：counter/splitmix + MD5 + 前缀比较）"
    device = "gpu"
    # 实测略低于 OpenCL；显式 --backend vulkan 可用，auto 仍优先 OpenCL。
    priority = 39
    supports_batch = False
    supports_index_scores = True
    supports_index_scores_compact = True
    preferred_batch_size = 1 << 23
    prefetch_batches = 8

    @classmethod
    def is_available(cls) -> bool:
        return vulkan_available()

    def __init__(self) -> None:
        library = _load()
        if library is None or not library.md5fp_vulkan_available():
            raise RuntimeError("Vulkan 后端不可用；请先构建 native/build/libmd5fp_vulkan.so")
        self._lib = library
        self._reference = PythonBackend()
        self._device_name = library.md5fp_vulkan_device_name().decode("utf-8", "replace")

    def digest_hex(self, data: bytes) -> str:
        return self._reference.digest_hex(data)

    def _prepare(self, start_index: int, count: int, mode: str):
        count = int(count)
        start_index = int(start_index)
        if count < 0:
            raise ValueError("count 不能为负")
        if start_index < 0 or start_index + count > _DOMAIN_SIZE:
            raise ValueError("索引区间超出定义域 [0, 2^128)")
        mode_id = {"counter": 0, "splitmix": 1}.get(mode)
        if mode_id is None:
            raise ValueError(f"未知枚举模式 {mode!r}（可选：counter、splitmix）")
        return count, start_index, mode_id

    def _run(self, start_index: int, count: int, mode_id: int, seed: int) -> int:
        max_score = ctypes.c_int()
        status = self._lib.md5fp_vulkan_run(
            (start_index >> 64) & _MASK64,
            start_index & _MASK64,
            seed & _MASK64,
            mode_id,
            count,
            ctypes.byref(max_score),
        )
        if status != 0:
            error = self._lib.md5fp_vulkan_last_error().decode("utf-8", "replace")
            raise RuntimeError(f"Vulkan run 失败：{error}")
        return int(max_score.value)

    def _read_scores_slot(self, slot: int, count: int) -> bytes:
        out = (ctypes.c_ubyte * count)()
        status = self._lib.md5fp_vulkan_read_scores_slot(slot, out, count)
        if status != 0:
            error = self._lib.md5fp_vulkan_last_error().decode(
                "utf-8", "replace"
            )
            raise RuntimeError(f"Vulkan read_scores_slot 失败：{error}")
        return bytes(out)

    def _read_scores(self, count: int) -> bytes:
        out = (ctypes.c_ubyte * count)()
        status = self._lib.md5fp_vulkan_read_scores(out, count)
        if status != 0:
            error = self._lib.md5fp_vulkan_last_error().decode("utf-8", "replace")
            raise RuntimeError(f"Vulkan read_scores 失败：{error}")
        return bytes(out)

    def index_scores(
        self, start_index: int, count: int, mode: str, seed: int = 0
    ) -> bytes:
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        if count == 0:
            return b""
        self._run(start_index, count, mode_id, seed)
        return self._read_scores(count)

    def index_scores_compact(
        self,
        start_index: int,
        count: int,
        mode: str,
        seed: int = 0,
        target_k: int = 32,
    ) -> tuple[int, bytes | None]:
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        if not 1 <= target_k <= 32:
            raise ValueError("target_k 必须在 1..32 之间")
        if count == 0:
            return 0, b""
        batch_max = self._run(start_index, count, mode_id, seed)
        if batch_max < target_k:
            return batch_max, None
        return batch_max, self._read_scores(count)

    def index_scores_compact_many(
        self,
        start_index: int,
        count: int,
        batches: int,
        mode: str,
        seed: int = 0,
        target_k: int = 32,
    ) -> list[tuple[int, bytes | None]]:
        count, start_index, mode_id = self._prepare(start_index, count, mode)
        batches = int(batches)
        if batches < 1:
            raise ValueError("batches 必须为正")
        if not 1 <= target_k <= 32:
            raise ValueError("target_k 必须在 1..32 之间")
        if count == 0:
            return [(0, b"") for _ in range(batches)]
        if start_index + count * batches > _DOMAIN_SIZE:
            raise ValueError("索引区间超出定义域 [0, 2^128)")
        max_scores = (ctypes.c_int * batches)()
        status = self._lib.md5fp_vulkan_run_many(
            (start_index >> 64) & _MASK64,
            start_index & _MASK64,
            seed & _MASK64,
            mode_id,
            count,
            batches,
            max_scores,
        )
        if status != 0:
            error = self._lib.md5fp_vulkan_last_error().decode(
                "utf-8", "replace"
            )
            raise RuntimeError(f"Vulkan run_many 失败：{error}")
        results = []
        for slot in range(batches):
            batch_max = int(max_scores[slot])
            scores = (
                self._read_scores_slot(slot, count)
                if batch_max >= target_k
                else None
            )
            results.append((batch_max, scores))
        return results

    def info(self) -> dict:
        payload = super().info()
        payload.update(
            {
                "vulkan_device": self._device_name,
                "vulkan_driver": "RADV",
            }
        )
        return payload
