"""计算后端接口。

后端只负责一件事：给定字节串，返回 32 位小写 hexdigest。
把这件事抽象出来的目的，是让搜索逻辑与具体实现解耦——初版是纯
Python（hashlib），未来可以按同样的接口接入 C/Rust 标量实现、
x86 AVX2、ARM NEON、RISC-V RVV，以及各类 GPU。

子类最少只需实现 :meth:`Backend.digest_hex`；
批量接口 :meth:`Backend.digest_hex_many` 默认退化为逐个调用，
向量化后端可以覆写它来获得吞吐提升。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Sequence

__all__ = ["Backend"]


class Backend(ABC):
    """MD5 摘要后端的抽象基类。"""

    #: 后端的短名，用于 ``--backend`` 选择。
    name: ClassVar[str] = "base"
    #: 人类可读的一句话说明。
    description: ClassVar[str] = ""

    @classmethod
    def is_available(cls) -> bool:
        """当前环境是否可用。默认为可用。"""
        return True

    @abstractmethod
    def digest_hex(self, data: bytes) -> str:
        """返回 ``data`` 的 32 位小写 MD5 hexdigest。"""

    def digest_hex_many(self, batch: Sequence[bytes]) -> list[str]:
        """批量版本；默认逐个调用，供向量化后端覆写。"""
        return [self.digest_hex(item) for item in batch]

    def __repr__(self) -> str:  # pragma: no cover - 仅用于调试展示
        return f"<{type(self).__name__} name={self.name!r}>"
