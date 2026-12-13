"""C++ 后端（用 C++ 编译器编译同一份 C 核心：multi-buffer + AVX2）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeCppBackend"]


class NativeCppBackend(NativeBackend):
    name = "native_cpp"
    description = "C++ 编译（与 C 共用核心：multi-buffer + AVX2/AVX-512）"
    device = "cpu"
    priority = 15
    supports_batch = True
    library_stem = "md5fp_cpp"
