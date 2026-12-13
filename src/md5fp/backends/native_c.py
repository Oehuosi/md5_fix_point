"""C 标量后端（共享库 + ctypes）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeCBackend"]


class NativeCBackend(NativeBackend):
    name = "native_c"
    description = "C99 标量实现（libmd5fp_c，共享库 + ctypes）"
    device = "cpu"
    priority = 10
    supports_batch = True
    library_stem = "md5fp_c"
