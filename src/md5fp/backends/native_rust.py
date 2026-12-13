"""Rust 后端（标量 + 8 路 multi-buffer + AVX2，cdylib + ctypes，无第三方 crate）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeRustBackend"]


class NativeRustBackend(NativeBackend):
    name = "native_rust"
    description = "Rust 标量 + 8 路 multi-buffer + AVX2/AVX-512（libmd5fp_rust）"
    device = "cpu"
    priority = 30
    supports_batch = True
    library_stem = "md5fp_rust"
