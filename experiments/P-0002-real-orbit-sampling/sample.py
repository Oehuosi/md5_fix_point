#!/usr/bin/env python3
"""P-0002：真实 MD5 轨道的抽样观测。

从多个独立种子出发迭代 f(x)=MD5(x)，记录"最大公共前缀分数"随步数的增长。

随机函数模型下，前 t 步中观测到的最大分数应约为 log_16(t)：
每多 16 步，期望多匹配一位。本脚本不做环检测（真实轨道在可观测步数内
几乎不可能成环），只做前缀观测。

只依赖标准库。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path

try:
    from md5fp.manifest import collect_manifest, write_manifest
except Exception:  # pragma: no cover
    collect_manifest = None
    write_manifest = None


def common_prefix(a: str, b: str) -> int:
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


def seed_for(i: int) -> str:
    """确定性地生成第 i 个 32 位 hex 种子。"""
    return hashlib.sha256(f"md5fp-P-0002-{i}".encode("ascii")).hexdigest()[:32]


def run_seed(seed: str, steps: int) -> list[tuple[int, int]]:
    """迭代 steps 步，返回分数创新高的 (step, score) 序列。"""
    md5 = hashlib.md5
    x = seed
    best = -1
    improvements: list[tuple[int, int]] = []
    for step in range(1, steps + 1):
        y = md5(x.encode("ascii")).hexdigest()
        score = common_prefix(x, y)
        if score > best:
            best = score
            improvements.append((step, score))
        x = y
    return improvements


def max_by_window(improvements: list[tuple[int, int]], windows: list[int]) -> dict:
    result = {}
    for w in windows:
        best = -1
        for step, score in improvements:
            if step <= w and score > best:
                best = score
        result[str(w)] = best
    return result


def histogram(values: list[int]) -> dict:
    hist: dict[int, int] = {}
    for v in values:
        hist[v] = hist.get(v, 0) + 1
    return {str(k): hist[k] for k in sorted(hist)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P-0002 真实轨道前缀抽样")
    parser.add_argument("--seeds", type=int, default=100)
    parser.add_argument("--steps", type=int, default=1_000_000)
    parser.add_argument("--windows", default="1000,10000,100000,1000000")
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    windows = [int(w) for w in args.windows.split(",") if w.strip()]
    params = {
        "experiment": "P-0002",
        "seeds": args.seeds,
        "steps": args.steps,
        "windows": windows,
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

    per_seed = []
    overall = []
    per_window: dict[str, list[int]] = {str(w): [] for w in windows}
    started = time.perf_counter()

    for i in range(args.seeds):
        seed = seed_for(i)
        improvements = run_seed(seed, args.steps)
        final_step, final_score = improvements[-1]
        windowed = max_by_window(improvements, windows)
        per_seed.append(
            {
                "index": i,
                "seed": seed,
                "max_score": final_score,
                "max_score_step": final_step,
                "windows": windowed,
            }
        )
        overall.append(final_score)
        for key, value in windowed.items():
            per_window[key].append(value)
        if (i + 1) % 20 == 0:
            print(f"  {i + 1}/{args.seeds} done", file=sys.stderr, flush=True)

    elapsed = time.perf_counter() - started

    window_stats = {}
    for w in windows:
        key = str(w)
        vals = per_window[key]
        window_stats[key] = {
            "mean": round(statistics.mean(vals), 3),
            "hist": histogram(vals),
            "theory_log16": round(math.log(w, 16), 3),
        }

    record = {
        "schema": 1,
        "kind": "orbit_prefix_sampling",
        **params,
        "elapsed_seconds": round(elapsed, 3),
        "steps_per_second": round(args.seeds * args.steps / elapsed, 1),
        "max_score_hist": histogram(overall),
        "window_stats": window_stats,
        "per_seed": per_seed,
    }

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    summary = {k: v for k, v in record.items() if k != "per_seed"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
