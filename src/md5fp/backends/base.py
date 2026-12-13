"""计算后端接口。

后端只负责一件事：给定字节串，返回 32 位小写 hexdigest。
把这件事抽象出来的目的，是让搜索逻辑与具体实现解耦——当前是纯
Python（hashlib），未来可以按同样的接口接入 C/Rust 标量实现、
x86 AVX2、ARM NEON、RISC-V RVV，以及各类 GPU。

设计要点
--------
- **最小契约**：子类只需实现 :meth:`Backend.digest_hex`；
- **能力声明**：``priority``/``device``/``supports_batch`` 供 ``auto`` 选择与
  ``bench`` 展示；
- **批量接口**：``digest_hex_many`` 与 ``score_many`` 默认逐步退化，
  向量化后端可以覆写它们以获得吞吐提升；
- **自校验**：``validate`` 用标准库 ``hashlib`` 对拍，任何新后端必须先通过它。
"""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from typing import ClassVar, Sequence

__all__ = ["Backend", "common_prefix"]


def common_prefix(a: str, b: str) -> int:
    """两个字符串的公共前缀长度。"""
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


def _reference_md5(data: bytes) -> str:
    """标准库参考实现（FIPS 兼容）。"""
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()
    except TypeError:  # pragma: no cover - 老实现不支持该关键字
        return hashlib.md5(data).hexdigest()


class Backend(ABC):
    """MD5 摘要后端的抽象基类。"""

    #: 后端的短名，用于 ``--backend`` 选择。
    name: ClassVar[str] = "base"
    #: 人类可读的一句话说明。
    description: ClassVar[str] = ""
    #: 设备类别：``cpu`` / ``gpu`` / ``accelerator``。
    device: ClassVar[str] = "cpu"
    #: ``auto`` 选择时的优先级，越大越优先。
    priority: ClassVar[int] = 0
    #: 是否实现了真正的批量路径（否则 ``digest_hex_many`` 只是循环）。
    supports_batch: ClassVar[bool] = False
    #: 是否实现了 ``index_scores``（索引区间直接评分）。
    supports_index_scores: ClassVar[bool] = False
    #: 是否实现了 ``index_scores_compact``（GPU 批内最大值）。
    supports_index_scores_compact: ClassVar[bool] = False
    #: 自动批量大小的提示；``None`` 表示按 ``supports_batch`` 推断（4096 或 1）。
    #: GPU 后端通常需要更大的批次来摊薄 kernel 启动与传输开销。
    preferred_batch_size: ClassVar[int | None] = None

    @classmethod
    def is_available(cls) -> bool:
        """当前环境是否可用。默认为可用。"""
        return True

    @abstractmethod
    def digest_hex(self, data: bytes) -> str:
        """返回 ``data`` 的 32 位小写 MD5 hexdigest。"""

    def digest_hex_many(self, batch: Sequence[bytes]) -> list[str]:
        """批量摘要；默认逐个调用，供向量化后端覆写。"""
        return [self.digest_hex(item) for item in batch]

    def score_many(self, texts: Sequence[str], target_k: int = 32) -> list[int]:
        """对一批 32 位 hex 候选计算公共前缀分数。

        默认实现：批量摘要 + 首字符快速路径。GPU/SIMD 后端可以覆写它，
        把"生成候选 → 摘要 → 比较"融合在一起。

        ``target_k`` 目前只作为提示，便于后端提前短路；结果必须与逐项计算一致。
        """
        digests = self.digest_hex_many([text.encode("ascii") for text in texts])
        return [
            common_prefix(text, digest) if text and text[0] == digest[0] else 0
            for text, digest in zip(texts, digests)
        ]

    def index_scores(
        self, start_index: int, count: int, mode: str, seed: int = 0
    ) -> Sequence[int] | None:
        """可选：直接对索引区间评分，返回 ``count`` 个分数。

        默认不支持，返回 ``None``；原生/向量化后端可覆写它，把
        "生成候选 → 摘要 → 比较"融合在一起。返回值可以是 ``list[int]``
        或 ``bytes``（GPU 后端用 ``bytes`` 避免逐元素 Python 转换）。
        """
        return None

    def index_scores_compact(
        self,
        start_index: int,
        count: int,
        mode: str,
        seed: int = 0,
        target_k: int = 32,
    ) -> tuple[int, Sequence[int] | None] | None:
        """可选：只回传批内最大分数，命中时才回传整批分数。

        返回 ``(batch_max, scores)``；``batch_max < target_k`` 时 ``scores``
        为 ``None``，避免把整批分数搬到主机再逐项求最大值。默认不支持，
        返回 ``None``；GPU 后端可覆写。
        """
        return None

    def validate(self, samples: Sequence[bytes] | None = None) -> bool:
        """与标准库 ``hashlib`` 对拍，确认逐字节一致。

        ``samples`` 为空时使用一组确定性的 32 位 hex 输入。
        """
        if samples is None:
            samples = [f"{i:032x}".encode("ascii") for i in range(0, 1000, 7)]
        return all(self.digest_hex(item) == _reference_md5(item) for item in samples)

    def info(self) -> dict:
        """后端元数据，供 ``md5fp backends`` 与 ``bench`` 使用。"""
        return {
            "name": self.name,
            "description": self.description,
            "device": self.device,
            "priority": self.priority,
            "supports_batch": self.supports_batch,
            "supports_index_scores": self.supports_index_scores,
            "supports_index_scores_compact": self.supports_index_scores_compact,
            "prefetch_batches": getattr(self, "prefetch_batches", 1),
            "preferred_batch_size": self.preferred_batch_size,
            "available": self.is_available(),
        }

    def __repr__(self) -> str:  # pragma: no cover - 仅用于调试展示
        return f"<{type(self).__name__} name={self.name!r} device={self.device!r}>"
