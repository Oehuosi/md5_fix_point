"""P-0005 多后端吞吐基准框架。

当前只注册了 Python 后端；C/C++/Rust 标量、CPU 向量指令与 GPU
（NVIDIA CUDA、AMD HIP/ROCm、OpenCL）后端实现后，会按同一接口接入，
无需修改本模块。

对每个后端测量三件事：

1. **正确性**：``Backend.validate`` 与标准库 ``hashlib`` 逐字节对拍；
2. **单条吞吐**：反复调用 ``digest_hex``；
3. **批量吞吐**：反复调用 ``digest_hex_many``（向量化后端的主要收益点）。

输入是一组固定的 32 字节 ASCII hex 串（默认 1024 个），循环使用。
这保证比较的是后端本身的吞吐，而不是候选生成的开销。
"""

from __future__ import annotations

import time
from typing import Iterable, Optional, Sequence

from .backends import available_backends, get_backend

__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_TRIALS",
    "benchmark_backend",
    "run_bench",
]

DEFAULT_TRIALS = 1_000_000
DEFAULT_BATCH_SIZE = 4096
SAMPLE_INPUTS = 1024


def _sample_inputs(count: int = SAMPLE_INPUTS) -> list[bytes]:
    return [f"{i:032x}".encode("ascii") for i in range(count)]


def _measure_single(digest_hex, inputs: Sequence[bytes], trials: int) -> float:
    n = len(inputs)
    started = time.perf_counter()
    for i in range(trials):
        digest_hex(inputs[i % n])
    return time.perf_counter() - started


def _measure_batch(digest_many, inputs: Sequence[bytes], trials: int, batch_size: int) -> float:
    n = len(inputs)
    started = time.perf_counter()
    done = 0
    while done < trials:
        size = min(batch_size, trials - done)
        batch = [inputs[(done + j) % n] for j in range(size)]
        digest_many(batch)
        done += size
    return time.perf_counter() - started


def _measure_index(
    backend,
    mode: str,
    trials: int,
    *,
    compact: bool,
    chunk: int | None = None,
) -> float:
    if chunk is None:
        chunk = int(getattr(backend, "preferred_batch_size", None) or (1 << 20))
    started = time.perf_counter()
    done = 0
    while done < trials:
        size = min(chunk, trials - done)
        if compact:
            backend.index_scores_compact(done, size, mode, 0, 32)
        else:
            backend.index_scores(done, size, mode, 0)
        done += size
    return time.perf_counter() - started


def benchmark_backend(
    backend,
    *,
    trials: int = DEFAULT_TRIALS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    index_trials: Optional[int] = None,
) -> dict:
    """测量单个后端，返回一条可落盘的记录。"""
    if trials <= 0:
        raise ValueError("trials 必须为正")
    if batch_size <= 0:
        raise ValueError("batch_size 必须为正")
    if index_trials is None:
        index_trials = trials
    if index_trials <= 0:
        raise ValueError("index_trials 必须为正")

    inputs = _sample_inputs()
    correct = backend.validate(inputs)

    single_seconds = _measure_single(backend.digest_hex, inputs, trials)
    batch_seconds = _measure_batch(backend.digest_hex_many, inputs, trials, batch_size)

    index = None
    if getattr(backend, "supports_index_scores", False):
        counter_seconds = _measure_index(
            backend, "counter", index_trials, compact=False
        )
        splitmix_seconds = _measure_index(
            backend, "splitmix", index_trials, compact=False
        )
        index = {
            "trials": index_trials,
            "counter_mhps": round(index_trials / counter_seconds / 1e6, 3),
            "splitmix_mhps": round(index_trials / splitmix_seconds / 1e6, 3),
        }
        if getattr(backend, "supports_index_scores_compact", False):
            compact_counter_seconds = _measure_index(
                backend, "counter", index_trials, compact=True
            )
            compact_splitmix_seconds = _measure_index(
                backend, "splitmix", index_trials, compact=True
            )
            index["compact_counter_mhps"] = round(
                index_trials / compact_counter_seconds / 1e6, 3
            )
            index["compact_splitmix_mhps"] = round(
                index_trials / compact_splitmix_seconds / 1e6, 3
            )

    record = {
        "schema": 1,
        "kind": "backend_bench",
        "backend": backend.name,
        "device": backend.device,
        "description": backend.description,
        "supports_batch": backend.supports_batch,
        "supports_index_scores": backend.supports_index_scores,
        "supports_index_scores_compact": backend.supports_index_scores_compact,
        "correct": correct,
        "trials": trials,
        "batch_size": batch_size,
        "sample_inputs": len(inputs),
        "single_seconds": round(single_seconds, 6),
        "batch_seconds": round(batch_seconds, 6),
        "single_per_second": round(trials / single_seconds, 1),
        "batch_per_second": round(trials / batch_seconds, 1),
        "single_mhps": round(trials / single_seconds / 1e6, 3),
        "batch_mhps": round(trials / batch_seconds / 1e6, 3),
    }
    if index is not None:
        record["index"] = index
    return record


def run_bench(
    names: Optional[Iterable[str]] = None,
    *,
    trials: int = DEFAULT_TRIALS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    index_trials: Optional[int] = None,
) -> list[dict]:
    """对一组后端跑基准；``names`` 为空时跑所有可用后端。"""
    selected = list(names) if names is not None else available_backends()
    return [
        benchmark_backend(
            get_backend(name),
            trials=trials,
            batch_size=batch_size,
            index_trials=index_trials,
        )
        for name in selected
    ]
