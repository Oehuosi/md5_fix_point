"""C 后端（标量 + 8 路 multi-buffer + AVX2，共享库 + ctypes）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeCBackend"]


class NativeCBackend(NativeBackend):
    name = "native_c"
    description = "C99 标量 + 8 路 multi-buffer + AVX2/AVX-512（libmd5fp_c）"
    device = "cpu"
    priority = 20
    supports_batch = True
    library_stem = "md5fp_c"
