"""MD5 不动点问题的核心原语。

本项目研究的对象是一个有限集合上的映射：

    H = {0-9a-f}^32        （32 位小写十六进制字符串，|H| = 2^128）
    f: H -> H,  f(x) = hexdigest(MD5(x.encode("ascii")))

之所以把定义域限制在 H 上，是因为 MD5 的输出天然就是 16 字节摘要的
32 位小写 hex 表示；只有在这个集合里，"不动点" f(x) = x 才是一个
定义良好的可枚举命题。

本模块只提供最小原语：映射 f、公共前缀评分、不动点判定。
搜索算法（enumerate / orbit）与本模块解耦，计算后端通过
:mod:`md5fp.backends` 替换。
"""

from __future__ import annotations

import hashlib
import re
from typing import Optional

__all__ = [
    "DOMAIN_BITS",
    "DOMAIN_SIZE",
    "HEX_LENGTH",
    "common_prefix",
    "f",
    "is_fixed_point",
    "is_hex32",
    "md5_hex",
    "prefix_score",
    "require_hex32",
]

DOMAIN_BITS = 128
DOMAIN_SIZE = 1 << DOMAIN_BITS
HEX_LENGTH = 32

_HEX32 = re.compile(r"\A[0-9a-f]{32}\Z")


def is_hex32(value: object) -> bool:
    """判断 ``value`` 是否是 32 位小写十六进制字符串（H 的成员）。"""
    return isinstance(value, str) and _HEX32.match(value) is not None


def require_hex32(value: str) -> str:
    """校验并返回 ``value``；不合法时抛 :class:`ValueError`。"""
    if not is_hex32(value):
        raise ValueError(
            f"期望 32 位小写十六进制字符串，实际得到 {value!r}"
        )
    return value


def md5_hex(data: bytes) -> str:
    """对字节串取 MD5，返回 32 位小写 hexdigest。

    优先使用 ``usedforsecurity=False``，以便在 FIPS 模式的 OpenSSL 下
    依然可用；不支持该关键字的老实现会回退到普通调用。
    """
    try:
        return hashlib.md5(data, usedforsecurity=False).hexdigest()
    except TypeError:  # 某些 hashlib 实现不接受该关键字
        return hashlib.md5(data).hexdigest()


def f(x: str, backend=None) -> str:
    """H 上的映射：``x -> hexdigest(MD5(ascii(x)))``。

    ``backend`` 为 ``None`` 时使用默认 Python 后端。
    """
    require_hex32(x)
    if backend is None:
        from .backends import get_backend

        backend = get_backend()
    return backend.digest_hex(x.encode("ascii"))


def common_prefix(a: str, b: str) -> int:
    """返回两个字符串的公共前缀长度（按字符计）。"""
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


def prefix_score(x: str, digest: Optional[str] = None, backend=None) -> int:
    """``x`` 与其 MD5 输出的公共前缀 hex 字符数（0..32）。

    这个数就是 README 与 docs 中反复出现的 "score"，也是
    solveathome 那条 self-match 赛道的计分方式。
    """
    require_hex32(x)
    d = f(x, backend=backend) if digest is None else digest
    return common_prefix(x, d)


def is_fixed_point(x: str, backend=None) -> bool:
    """判断 ``x`` 是否是 MD5 不动点（f(x) == x）。"""
    require_hex32(x)
    return f(x, backend=backend) == x
