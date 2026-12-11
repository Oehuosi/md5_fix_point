"""周期轨搜索。

从种子出发反复迭代 ``f``，观测迭代结构：

- 轨道尾部长度 ``tail``：进入环之前走过的不同节点数；
- 环长 ``cycle``：环上的节点数；
- 轨道上观测到的最大公共前缀分数。

随机映射理论（详见 ``docs/THEORY.md``）：典型轨道长度为
``sqrt(pi * N / 2)``，其中 ``N = 2^128``；环上出现长度 1 的环
（即不动点）的概率约为 ``1/sqrt(N) = 2^-64``。

因此**周期轨搜索在"找不动点"上并不比暴力枚举快**——它只是换了一种
遍历方式，总代价仍是 ``N`` 量级。它真正的价值是：

1. O(1) 内存（Brent 算法）即可观测迭代结构；
2. 可以自然地分布式、可中断；
3. 能顺带得到环长分布这类统计观测。

这一点在 ``docs/EXPERIMENTS.md`` 中记为已知负面结论，不应被"再试一次
周期轨也许更快"的直觉推翻。
"""

from __future__ import annotations

from typing import Callable, Optional

from ..backends import get_backend
from ..core import common_prefix, f, require_hex32

__all__ = ["OrbitTooLong", "find_cycle", "orbit_report", "walk_prefix"]


class OrbitTooLong(RuntimeError):
    """在 ``max_steps`` 步内没有检测到环。"""

    def __init__(self, max_steps: int) -> None:
        super().__init__(f"在 {max_steps} 步内未检测到环")
        self.max_steps = max_steps


def find_cycle(
    step: Callable[[object], object],
    x0: object,
    max_steps: Optional[int] = None,
) -> tuple[int, int, int]:
    """用 Brent 算法在 O(1) 内存下测出轨道结构。

    返回 ``(tail, cycle, steps)``：``tail`` 是进入环之前的节点数，
    ``cycle`` 是环长，``steps`` 是实际调用 ``step`` 的总次数。

    ``step`` 需对 ``x0`` 所在的状态空间封闭；可以是任意可比较对象
    （字符串、整数均可），便于用玩具映射做单元测试。
    """
    if max_steps is not None and max_steps <= 0:
        raise ValueError("max_steps 必须为正")

    power = 1
    lam = 1
    tortoise = x0
    hare = step(x0)
    steps = 1
    while tortoise != hare:
        if max_steps is not None and steps >= max_steps:
            raise OrbitTooLong(max_steps)
        if power == lam:
            tortoise = hare
            power *= 2
            lam = 0
        hare = step(hare)
        lam += 1
        steps += 1

    # 第二阶段：求 tail（mu）
    tortoise = x0
    hare = x0
    for _ in range(lam):
        hare = step(hare)
    tail = 0
    while tortoise != hare:
        tortoise = step(tortoise)
        hare = step(hare)
        tail += 1
        steps += 1
        if max_steps is not None and steps >= max_steps:
            raise OrbitTooLong(max_steps)

    return tail, lam, steps


def walk_prefix(
    seed: str,
    steps: int,
    *,
    backend=None,
) -> dict:
    """沿真实 MD5 轨道走 ``steps`` 步，返回途中观测到的最大前缀分数。"""
    require_hex32(seed)
    best_score = -1
    best_input: Optional[str] = None
    best_digest: Optional[str] = None
    x = seed
    for _ in range(max(0, steps)):
        y = f(x, backend=backend)
        score = common_prefix(x, y)
        if score > best_score:
            best_score, best_input, best_digest = score, x, y
        x = y
    return {
        "score": best_score,
        "input": best_input,
        "digest": best_digest,
    }


def orbit_report(
    seed: str,
    *,
    max_steps: int = 10_000_000,
    prefix_steps: int = 100_000,
    backend=None,
    result_writer=None,
) -> dict:
    """对给定种子做一次结构观测，返回可落盘的记录。

    若在 ``max_steps`` 内没检测到环，抛出 :class:`OrbitTooLong`，
    由调用方决定如何记录这一"未收敛"结果。
    """
    require_hex32(seed)
    backend = backend or get_backend()
    step = lambda value: f(value, backend=backend)  # noqa: E731 - 闭包更直观
    tail, cycle, steps = find_cycle(step, seed, max_steps)

    observed = walk_prefix(seed, prefix_steps, backend=backend)
    record = {
        "kind": "orbit_report",
        "seed": seed,
        "tail": tail,
        "cycle": cycle,
        "steps": steps,
        "cycle_is_fixed_point": cycle == 1,
        "prefix_steps_observed": prefix_steps,
        "max_prefix_score": observed["score"],
        "max_prefix_input": observed["input"],
        "max_prefix_digest": observed["digest"],
    }
    if result_writer is not None:
        result_writer.write(record)
    return record
