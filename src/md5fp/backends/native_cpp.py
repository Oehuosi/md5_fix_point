"""C++ 标量后端（用 C++ 编译器编译同一份 C 核心，C ABI 不变）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeCppBackend"]


class NativeCppBackend(NativeBackend):
    name = "native_cpp"
    description = "C++ 编译的标量实现（libmd5fp_cpp，与 C 共用核心）"
    device = "cpu"
    priority = 11
    supports_batch = True
    library_stem = "md5fp_cpp"
