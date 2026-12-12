"""纯 Python 后端：标准库 ``hashlib``，单线程标量实现。

这是当前唯一实现，也是所有其他后端的行为基准（golden reference）：
任何新后端都必须与它逐字节一致，并由 ``Backend.validate`` 与
``tests/test_backends.py`` 校验。
"""

from __future__ import annotations

from ..core import md5_hex
from .base import Backend

__all__ = ["PythonBackend"]


class PythonBackend(Backend):
    name = "python"
    description = "标准库 hashlib，单线程标量实现（基准实现）"
    device = "cpu"
    priority = 0
    supports_batch = False

    def digest_hex(self, data: bytes) -> str:
        return md5_hex(data)
