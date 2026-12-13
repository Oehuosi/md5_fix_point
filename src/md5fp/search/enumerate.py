"""前缀枚举搜索。

目标：寻找 ``x ∈ H``，使 ``prefix_score(x) >= k``，即 ``x`` 与其 MD5
输出至少有 ``k`` 个十六进制字符相同。在随机函数模型下，每个随机候选
命中的概率为 ``16^-k = 2^(-4k)``，因此期望需要 ``16^k = 2^(4k)`` 次计算。

枚举流按索引确定性生成：第 ``i`` 个候选只由 ``(i, mode, seed)`` 决定，
与运行过程无关。这样断点续跑只需保存 ``next_index``，任何人用同样的
参数重跑都能复现同一条候选序列。

两种模式：

- ``counter``：第 i 个候选就是 ``i`` 的 32 位零填充十六进制表示，
  覆盖整个 H，且完全没有重复。
- ``splitmix``：用 splitmix64 对 ``i`` 做双射混淆，得到"看起来随机"
  但依然无重复、可按下标直接复现的序列。默认使用这一种。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Callable, Optional

from ..backends import get_backend
from ..core import DOMAIN_SIZE, common_prefix, require_hex32

__all__ = ["EnumerateConfig", "candidate", "run_enumerate"]

_MASK64 = (1 << 64) - 1


def _splitmix64(x: int) -> int:
    """splitmix64 混淆函数（在 64 位上可逆）。"""
    x = (x + 0x9E3779B97F4A7C15) & _MASK64
    z = x
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return z ^ (z >> 31)


def candidate(index: int, mode: str = "splitmix", seed: int = 0) -> str:
    """返回第 ``index`` 个候选串。

    ``splitmix`` 模式下这是一个双射，因此 ``index ∈ [0, 2^128)`` 恰好
    覆盖 H 且不会重复。
    """
    if not 0 <= index < DOMAIN_SIZE:
        raise IndexError(f"index 超出定义域：[0, 2^128)，收到 {index}")
    # to_bytes(...).hex() 与 f"{value:032x}" 输出完全相同，
    # 但前者快约 1.8 倍（见 docs/EXPERIMENTS.md 的 P-0004 标定）。
    if mode == "counter":
        return index.to_bytes(16, "big").hex()
    if mode == "splitmix":
        hi = ((index >> 64) ^ (seed & _MASK64)) & _MASK64
        lo = index & _MASK64
        value = (_splitmix64(hi) << 64) | _splitmix64(lo)
        return value.to_bytes(16, "big").hex()
    raise ValueError(f"未知枚举模式 {mode!r}（可选：counter、splitmix）")


@dataclass
class EnumerateConfig:
    """一次枚举搜索的完整参数；可安全序列化进检查点。"""

    target_k: int
    start_index: int = 0
    max_trials: Optional[int] = None
    mode: str = "splitmix"
    seed: int = 0
    checkpoint_every: int = 100_000
    batch_size: int = 0  # 0 = 自动（支持批量的后端用 4096，否则逐项）

    def __post_init__(self) -> None:
        if not 1 <= self.target_k <= 32:
            raise ValueError("target_k 必须在 1..32 之间")
        if self.start_index < 0:
            raise ValueError("start_index 不能为负")
        if self.max_trials is not None and self.max_trials < 0:
            raise ValueError("max_trials 不能为负")
        if self.batch_size < 0:
            raise ValueError("batch_size 不能为负")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "EnumerateConfig":
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})


def run_enumerate(
    config: EnumerateConfig,
    *,
    backend=None,
    checkpoint=None,
    result_writer=None,
    progress: Optional[Callable[[dict], None]] = None,
    resume_state: Optional[dict] = None,
) -> dict:
    """执行一次前缀枚举，返回结果摘要（同时也是一条可落盘记录）。

    参数
    ----
    backend
        计算后端；``None`` 表示默认后端。
    checkpoint
        :class:`md5fp.checkpoint.Checkpoint` 实例；每隔
        ``config.checkpoint_every`` 次尝试保存一次进度。
    result_writer
        :class:`md5fp.results.ResultWriter` 实例；命中目标时写一条
        ``prefix_hit`` 记录，结束时写一条 ``enumerate_summary``。
    progress
        进度回调，接收当前状态字典；只在保存检查点时调用。
    """
    backend = backend or get_backend()
    resume_state = resume_state or {}
    index = config.start_index
    trials = int(resume_state.get("trials", 0))  # 跨续跑累计
    run_trials = 0  # 本次调用内新增
    best_score = int(resume_state.get("best_score", -1))
    best_input: Optional[str] = resume_state.get("best_input")
    best_digest: Optional[str] = resume_state.get("best_digest")
    started = time.perf_counter()

    # 热循环优化：把属性查找与模式判断提到循环外。
    digest_hex = backend.digest_hex
    target_k = config.target_k
    max_trials = config.max_trials
    checkpoint_every = config.checkpoint_every
    seed_mask = config.seed & _MASK64

    if config.mode == "counter":

        def make_text(i: int) -> str:
            return i.to_bytes(16, "big").hex()

    elif config.mode == "splitmix":

        def make_text(i: int) -> str:
            hi = ((i >> 64) ^ seed_mask) & _MASK64
            lo = i & _MASK64
            value = (_splitmix64(hi) << 64) | _splitmix64(lo)
            return value.to_bytes(16, "big").hex()

    else:
        raise ValueError(
            f"未知枚举模式 {config.mode!r}（可选：counter、splitmix）"
        )

    def snapshot(*, hit: bool) -> dict:
        return {
            "kind": "enumerate_summary",
            "search": "enumerate",
            "config": config.to_dict(),
            "start_index": config.start_index,
            "next_index": index,
            "trials": trials,
            "run_trials": run_trials,
            "batch_size": batch_size,
            "hit": hit,
            "best_score": best_score,
            "best_input": best_input,
            "best_digest": best_digest,
            "elapsed_seconds": round(time.perf_counter() - started, 6),
        }

    hit = False
    stop = DOMAIN_SIZE
    if max_trials is not None:
        stop = min(stop, index + max_trials)
    cp = common_prefix

    batch_size = config.batch_size
    if batch_size <= 0:
        preferred = getattr(backend, "preferred_batch_size", None)
        if preferred:
            batch_size = int(preferred)
        elif getattr(backend, "supports_batch", False) or getattr(
            backend, "supports_index_scores", False
        ):
            batch_size = 4096
        else:
            batch_size = 1

    # 大批次（GPU）下，默认 10 万次的检查点会变成每个批次都 fsync；
    # 把有效间隔放大到 256 个批次（约 1 秒 GPU 工作），崩溃最多损失
    # 约 256 个批次。
    effective_checkpoint_every = checkpoint_every
    if checkpoint_every and batch_size > checkpoint_every:
        effective_checkpoint_every = batch_size * 256

    index_scores = getattr(backend, "index_scores", None)
    use_index_scores = bool(
        getattr(backend, "supports_index_scores", False) and index_scores is not None
    )
    compact_index_scores = (
        getattr(backend, "index_scores_compact", None)
        if use_index_scores
        and getattr(backend, "supports_index_scores_compact", False)
        else None
    )

    compact_many = (
        getattr(backend, "index_scores_compact_many", None)
        if compact_index_scores is not None
        else None
    )
    prefetch_batches = int(getattr(backend, "prefetch_batches", 1) or 1)

    if batch_size > 1:
        while index < stop:
            size = min(batch_size, stop - index)
            batch_items = []
            if (
                compact_many is not None
                and prefetch_batches > 1
                and size == batch_size
            ):
                available = min(prefetch_batches, (stop - index) // batch_size)
                if available > 1:
                    many = compact_many(
                        index,
                        batch_size,
                        available,
                        config.mode,
                        config.seed,
                        target_k,
                    )
                    batch_items = [
                        (
                            index + i * batch_size,
                            batch_size,
                            batch_max,
                            scores,
                            None,
                        )
                        for i, (batch_max, scores) in enumerate(many)
                    ]

            if not batch_items:
                base = index
                texts = None
                scores = None
                batch_best = None
                if compact_index_scores is not None:
                    batch_best, scores = compact_index_scores(
                        base, size, config.mode, config.seed, target_k
                    )
                elif use_index_scores:
                    scores = index_scores(base, size, config.mode, config.seed)

                if batch_best is None and (
                    scores is None or len(scores) != size
                ):
                    texts = [
                        make_text(base + offset) for offset in range(size)
                    ]
                    scores = backend.score_many(texts, target_k)
                if batch_best is None and len(scores) != size:
                    raise RuntimeError(
                        f"后端 {backend.name} 返回 {len(scores)} 个分数，期望 {size}"
                    )
                if batch_best is None:
                    batch_best = max(scores)
                batch_items = [(base, size, batch_best, scores, texts)]

            for base, size, batch_best, scores, texts in batch_items:
                if batch_best >= target_k:
                    hit_offset = next(
                        offset
                        for offset in range(size)
                        if scores[offset] >= target_k
                    )
                    processed = hit_offset + 1
                    prefix_best = max(scores[:processed])
                    if prefix_best > best_score:
                        best_score = prefix_best
                        best_offset = scores.index(prefix_best)
                        text = (
                            texts[best_offset]
                            if texts is not None
                            else make_text(base + best_offset)
                        )
                        best_input = text
                        best_digest = digest_hex(text.encode("ascii"))

                    text = (
                        texts[hit_offset]
                        if texts is not None
                        else make_text(base + hit_offset)
                    )
                    index = base + processed
                    trials += processed
                    run_trials += processed
                    hit = True
                    if result_writer is not None:
                        result_writer.write(
                            {
                                "kind": "prefix_hit",
                                "target_k": config.target_k,
                                "score": scores[hit_offset],
                                "input": text,
                                "digest": digest_hex(text.encode("ascii")),
                                "index": base + hit_offset,
                                "mode": config.mode,
                                "seed": config.seed,
                                "batch_size": batch_size,
                            }
                        )
                    break

                if batch_best > best_score:
                    if scores is None:
                        # compact 路径只回传了最大值；best 提升不频繁，按需取整批。
                        scores = index_scores(
                            base, size, config.mode, config.seed
                        )
                    best_score = batch_best
                    best_offset = scores.index(batch_best)
                    text = (
                        texts[best_offset]
                        if texts is not None
                        else make_text(base + best_offset)
                    )
                    best_input = text
                    best_digest = digest_hex(text.encode("ascii"))

                previous_run_trials = run_trials
                index = base + size
                trials += size
                run_trials += size

                if (
                    checkpoint is not None
                    and effective_checkpoint_every
                    and previous_run_trials // effective_checkpoint_every
                    != run_trials // effective_checkpoint_every
                ):
                    state = {
                        "kind": "enumerate",
                        "config": config.to_dict(),
                        "next_index": index,
                        "trials": trials,
                        "run_trials": run_trials,
                        "best_score": best_score,
                        "best_input": best_input,
                        "best_digest": best_digest,
                        "batch_size": batch_size,
                    }
                    checkpoint.save(state)
                    if progress is not None:
                        progress(state)

            if hit:
                break

    else:
        while index < stop:
            text = make_text(index)
            digest = digest_hex(text.encode("ascii"))
            # 快速路径：首字符不同时公共前缀必为 0，省去逐字符比较。
            # 逐字符比较只占约 1/16 的迭代，整体吞吐因此接近翻倍。
            score = cp(text, digest) if text[0] == digest[0] else 0

            if score > best_score:
                best_score, best_input, best_digest = score, text, digest

            index += 1
            trials += 1
            run_trials += 1

            if score >= target_k:
                hit = True
                if result_writer is not None:
                    result_writer.write(
                        {
                            "kind": "prefix_hit",
                            "target_k": config.target_k,
                            "score": score,
                            "input": text,
                            "digest": digest,
                            "index": index - 1,
                            "mode": config.mode,
                            "seed": config.seed,
                            "batch_size": 1,
                        }
                    )
                break

            if (
                checkpoint is not None
                and checkpoint_every
                and run_trials % effective_checkpoint_every == 0
            ):
                state = {
                    "kind": "enumerate",
                    "config": config.to_dict(),
                    "next_index": index,
                    "trials": trials,
                    "run_trials": run_trials,
                    "best_score": best_score,
                    "best_input": best_input,
                    "best_digest": best_digest,
                    "batch_size": 1,
                }
                checkpoint.save(state)
                if progress is not None:
                    progress(state)

    summary = snapshot(hit=hit)
    if checkpoint is not None:
        checkpoint.save(
            {
                "kind": "enumerate",
                "config": config.to_dict(),
                "next_index": index,
                "trials": trials,
                "run_trials": run_trials,
                "best_score": best_score,
                "best_input": best_input,
                "best_digest": best_digest,
                "batch_size": batch_size,
                "finished": True,
            }
        )
    if result_writer is not None:
        result_writer.write(summary)
    return summary


def verify_candidate(text: str) -> int:  # pragma: no cover - 便捷函数
    """校验单个候选并返回其分数（用于手工核对结果）。"""
    require_hex32(text)
    from ..core import f

    return common_prefix(text, f(text))
