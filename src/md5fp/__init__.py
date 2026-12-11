"""md5fp —— MD5 不动点的理论、可复现实验与多后端搜索基础设施。

核心对象是 32 位小写十六进制串集合 H = {0-9a-f}^32（|H| = 2^128）
上的映射 f(x) = hexdigest(MD5(x))。本包提供：

- :mod:`md5fp.core`       —— 映射 f、公共前缀评分、不动点判定
- :mod:`md5fp.backends`   —— 可替换的计算后端（初版为纯 Python）
- :mod:`md5fp.search`     —— 前缀枚举搜索与周期轨搜索
- :mod:`md5fp.checkpoint` —— 断点续跑
- :mod:`md5fp.results`    —— 结构化结果落盘（JSONL）
- :mod:`md5fp.cli`        —— 命令行入口
"""

from .core import (
    DOMAIN_BITS,
    DOMAIN_SIZE,
    HEX_LENGTH,
    common_prefix,
    f,
    is_fixed_point,
    is_hex32,
    prefix_score,
)

__all__ = [
    "DOMAIN_BITS",
    "DOMAIN_SIZE",
    "HEX_LENGTH",
    "common_prefix",
    "f",
    "is_fixed_point",
    "is_hex32",
    "prefix_score",
]

__version__ = "0.1.0"
