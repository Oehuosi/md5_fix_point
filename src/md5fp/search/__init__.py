"""搜索算法。

- :mod:`md5fp.search.enumerate` —— 前缀枚举搜索（找 k 位自匹配）
- :mod:`md5fp.search.orbit`     —— 周期轨搜索（观测迭代结构）

注意两者的定位差异见 ``docs/THEORY.md``：周期轨搜索在"找不动点"上
并不比枚举快，它提供的是 O(1) 内存下的结构观测能力。
"""

from .enumerate import EnumerateConfig, candidate, run_enumerate
from .orbit import OrbitTooLong, find_cycle, orbit_report, walk_prefix

__all__ = [
    "EnumerateConfig",
    "OrbitTooLong",
    "candidate",
    "find_cycle",
    "orbit_report",
    "run_enumerate",
    "walk_prefix",
]
