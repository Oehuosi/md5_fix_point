"""Rust 标量后端（cdylib + ctypes，无第三方 crate）。"""

from __future__ import annotations

from .native import NativeBackend

__all__ = ["NativeRustBackend"]


class NativeRustBackend(NativeBackend):
    name = "native_rust"
    description = "Rust 标量实现（libmd5fp_rust，cdylib，无第三方 crate）"
    device = "cpu"
    priority = 12
    supports_batch = True
    library_stem = "md5fp_rust"
