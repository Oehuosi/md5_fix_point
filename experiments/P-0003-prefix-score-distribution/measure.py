#!/usr/bin/env python3
"""P-0003：前缀分数分布检验。

对均匀随机（counter/splitmix 打散）的候选 x，统计 s(x)（与 MD5 输出的
公共前缀长度）的分布，检验

    P(s(x) >= k) = 16^{-k} = 2^{-4k}

这是"找到 k 位自匹配的期望次数 = 2^{4k}"这一成本模型的地基。
后缀模式用于检测是否存在方向性偏差。

只依赖标准库（独立运行时不需要安装 md5fp）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from pathlib import Path

try:
    from md5fp.manifest import collect_manifest, write_manifest
except Exception:  # pragma: no cover
    collect_manifest = None
    write_manifest = None

_MASK64 = (1 << 64) - 1


def _splitmix64(x: int) -> int:
    x = (x + 0x9E3779B97F4A7C15) & _MASK64
    z = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return z ^ (z >> 31)


def candidate(index: int, mode: str, seed: int) -> str:
    """与 md5fp.search.enumerate.candidate 保持一致。"""
    if mode == "counter":
        return index.to_bytes(16, "big").hex()
    if mode == "splitmix":
        hi = ((index >> 64) ^ (seed & _MASK64)) & _MASK64
        lo = index & _MASK64
        value = (_splitmix64(hi) << 64) | _splitmix64(lo)
        return value.to_bytes(16, "big").hex()
    raise ValueError(mode)


def common_prefix(a: str, b: str) -> int:
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


def measure(n: int, mode: str, seed: int, variant: str, k_max: int) -> tuple[list[int], float]:
    """扫描 n 个候选，返回分数直方图 hist[0..32] 与耗时。"""
    hist = [0] * 33
    md5 = hashlib.md5
    prefix = variant == "prefix"

    started = time.perf_counter()
    for index in range(n):
        text = candidate(index, mode, seed)
        digest = md5(text.encode("ascii")).hexdigest()
        score = (
            common_prefix(text, digest)
            if prefix
            else common_prefix(text[::-1], digest[::-1])
        )
        hist[score] += 1
    return hist, time.perf_counter() - started


def summarise(hist: list[int], n: int, k_max: int) -> list[dict]:
    rows = []
    total = sum(hist)
    for k in range(1, k_max + 1):
        observed = sum(hist[k:])
        p = 16.0 ** (-k)
        expected = n * p
        var = n * p * (1 - p)
        z = (observed - expected) / math.sqrt(var) if var > 0 else 0.0
        p_two = math.erfc(abs(z) / math.sqrt(2))
        rate = observed / total if total else 0.0
        ci = 1.96 * math.sqrt(rate * (1 - rate) / total) if total else 0.0
        rows.append(
            {
                "k": k,
                "observed": observed,
                "expected": round(expected, 3),
                "observed_rate": rate,
                "expected_rate": p,
                "ci95": [round(rate - ci, 10), round(rate + ci, 10)],
                "z": round(z, 3),
                "p_two_sided": p_two,
                "low_power": expected < 100,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P-0003 前缀分数分布检验")
    parser.add_argument("--n", type=int, default=10_000_000, help="候选数")
    parser.add_argument("--mode", choices=["counter", "splitmix"], default="counter")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--variant", choices=["prefix", "suffix"], default="prefix")
    parser.add_argument("--k-max", type=int, default=6)
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    params = {
        "experiment": "P-0003",
        "n": args.n,
        "mode": args.mode,
        "seed": args.seed,
        "variant": args.variant,
        "k_max": args.k_max,
    }

    out = args.out
    if args.run_dir is not None:
        args.run_dir.mkdir(parents=True, exist_ok=True)
        if write_manifest is not None and collect_manifest is not None:
            path = args.run_dir / "manifest.json"
            if not path.exists():
                write_manifest(path, collect_manifest(params=params))
        if out is None:
            out = args.run_dir / "results.jsonl"

    hist, elapsed = measure(args.n, args.mode, args.seed, args.variant, args.k_max)
    rows = summarise(hist, args.n, args.k_max)

    record = {
        "schema": 1,
        "kind": "prefix_score_distribution",
        **params,
        "elapsed_seconds": round(elapsed, 3),
        "trials_per_second": round(args.n / elapsed, 1),
        "hist": hist,
        "tests": rows,
    }

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
