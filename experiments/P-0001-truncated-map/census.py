#!/usr/bin/env python3
"""P-0001：截断映射的全图统计。

定义

    f_d(x) = MD5(ascii(x)) 的前 d 个（或后 d 个）十六进制字符

其中 x 取遍 {0-9a-f}^d，共 n = 16^d 个节点。本脚本完整枚举函数图，
统计不动点、环长分布、尾长与轨道长度，并与随机映射理论对比。

只依赖标准库。内存与时间（本机 1.9 M/s 估算）：

    d=5  n=1.05e6   约 0.1 GiB   秒级
    d=6  n=1.68e7   约 0.2 GiB   十几秒
    d=7  n=2.68e8   约 3.2 GiB   数分钟

用法：

    python census.py --d 5 --variant prefix --run-dir runs/P-0001-d5
    python census.py --d 7 --variant suffix --pad-to 32 --run-dir runs/P-0001-d7s
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
import time
from array import array
from pathlib import Path

try:  # 已安装 md5fp 时复用其 manifest
    from md5fp.manifest import collect_manifest, write_manifest
except Exception:  # pragma: no cover - 独立运行时的退化路径
    collect_manifest = None
    write_manifest = None


def _typecode() -> str:
    """选择至少 4 字节的无符号整数类型。"""
    return "I" if array("I").itemsize >= 4 else "L"


def build_successor(d: int, variant: str, pad_to: int = 0) -> tuple[array, float]:
    """构建后继数组 succ[i] = int(f_d(x_i), 16)。"""
    n = 16 ** d
    succ = array(_typecode(), [0]) * n
    md5 = hashlib.md5
    fmt = f"0{d}x"
    prefix = variant == "prefix"

    started = time.perf_counter()
    for i in range(n):
        data = format(i, fmt).encode("ascii")
        if pad_to:
            data = data.ljust(pad_to, b"0")
        digest = md5(data).hexdigest()
        succ[i] = int(digest[:d], 16) if prefix else int(digest[-d:], 16)
    return succ, time.perf_counter() - started


def analyse(succ: array, n: int) -> tuple[dict, float]:
    """线性扫描函数图，统计不动点、环长、尾长、轨道长度。"""
    code = _typecode()
    state = bytearray(n)  # 0=未访问 1=当前路径 2=已完成
    tail = array(code, [0]) * n
    cyc = array(code, [0]) * n

    cycle_hist: dict[int, int] = {}
    tail_bucket: dict[int, int] = {}
    rho_bucket: dict[int, int] = {}
    fixed = n_cycles = cyclic_nodes = 0
    sum_tail = sum_rho = 0
    max_tail = max_rho = 0

    path: list[int] = []
    pos: dict[int, int] = {}

    started = time.perf_counter()
    for start in range(n):
        if state[start]:
            continue
        path.clear()
        pos.clear()
        v = start
        while state[v] == 0:
            state[v] = 1
            pos[v] = len(path)
            path.append(v)
            v = succ[v]

        if state[v] == 1:  # 在当前路径上遇到环
            p = pos[v]
            length = len(path) - p
            cycle_hist[length] = cycle_hist.get(length, 0) + 1
            if length == 1:
                fixed += 1
            n_cycles += 1
            cyclic_nodes += length
            for idx in range(len(path) - 1, -1, -1):
                node = path[idx]
                tail[node] = 0 if idx >= p else tail[succ[node]] + 1
                cyc[node] = length
                state[node] = 2
        else:  # 接入已完成的路径
            length = cyc[v]
            base = tail[v]
            total = len(path)
            for idx in range(total - 1, -1, -1):
                node = path[idx]
                tail[node] = base + (total - idx)
                cyc[node] = length
                state[node] = 2

        for node in path:
            t = tail[node]
            r = t + cyc[node]
            sum_tail += t
            sum_rho += r
            if t > max_tail:
                max_tail = t
            if r > max_rho:
                max_rho = r
            b = t.bit_length()
            tail_bucket[b] = tail_bucket.get(b, 0) + 1
            b = r.bit_length()
            rho_bucket[b] = rho_bucket.get(b, 0) + 1

    stats = {
        "fixed_points": fixed,
        "cycles": n_cycles,
        "cyclic_nodes": cyclic_nodes,
        "mean_tail": sum_tail / n,
        "max_tail": max_tail,
        "mean_rho": sum_rho / n,
        "max_rho": max_rho,
        "cycle_lengths": sorted([length, count] for length, count in cycle_hist.items()),
        "tail_buckets": {str(k): v for k, v in sorted(tail_bucket.items())},
        "rho_buckets": {str(k): v for k, v in sorted(rho_bucket.items())},
    }
    return stats, time.perf_counter() - started


def theory(d: int) -> dict:
    """随机映射模型下的理论预测值。

    注意：这些是**期望值**，单个随机映射的实现会有与均值同阶的涨落
    （循环节点总数由最大的几个环主导），因此不能用单次实现直接判定
    "偏离随机"。要比较就必须用 ``random_control`` 做集合对照。
    """
    n = 16 ** d
    rho = math.sqrt(math.pi * n / 2)
    return {
        "fixed_points": 1.0,
        "cycles": 0.5 * math.log(n),
        "cyclic_nodes": rho,
        "mean_tail": math.sqrt(math.pi * n / 8),
        "mean_rho": rho,
    }


def _summarize(vals: list[float], observed: float) -> dict:
    ordered = sorted(vals)
    rank = sum(1 for v in ordered if v <= observed) / len(ordered) * 100
    return {
        "mean": round(statistics.mean(ordered), 3),
        "sd": round(statistics.stdev(ordered), 3) if len(ordered) > 1 else 0.0,
        "min": round(ordered[0], 3),
        "max": round(ordered[-1], 3),
        "observed": round(observed, 3),
        "percentile": round(rank, 1),
    }


def random_control(
    d: int,
    trials: int,
    seed: int,
    md5_stats: dict | None = None,
    start: int = 0,
) -> dict:
    """与同样大小的均匀随机映射做集合对照。

    第 ``t`` 个随机映射使用 ``random.Random(seed + t)``，``t`` 为**全局**
    试验编号。因此可以按 ``[start, start+trials)`` 分片并行运行，合并后
    与顺序运行完全等价。

    ``md5_stats`` 为 ``None`` 时（分片模式）只返回原始值，不做百分位汇总。
    """
    n = 16 ** d
    bits = 4 * d
    cyc_vals: list[float] = []
    rho_vals: list[float] = []
    for t in range(start, start + trials):
        rng = random.Random(seed + t)
        succ = array(_typecode(), (rng.getrandbits(bits) for _ in range(n)))
        stats, _ = analyse(succ, n)
        cyc_vals.append(stats["cyclic_nodes"])
        rho_vals.append(stats["mean_rho"])
    result: dict = {
        "trials": trials,
        "start": start,
        "seed": seed,
        "cyclic_nodes_values": cyc_vals,
        "mean_rho_values": rho_vals,
    }
    if md5_stats is not None:
        result["cyclic_nodes"] = _summarize(cyc_vals, md5_stats["cyclic_nodes"])
        result["mean_rho"] = _summarize(rho_vals, md5_stats["mean_rho"])
    return result


def _write_manifest(run_dir: Path, params: dict) -> None:
    path = run_dir / "manifest.json"
    if path.exists():
        return
    if write_manifest is not None and collect_manifest is not None:
        write_manifest(path, collect_manifest(params=params))
        return
    payload = {"schema": 1, "params": params, "note": "md5fp 未安装，使用最小清单"}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P-0001 截断映射全图统计")
    parser.add_argument("--d", type=int, required=True, help="十六进制位数（建议 5/6/7）")
    parser.add_argument(
        "--variant", choices=["prefix", "suffix"], default="prefix", help="取摘要的前/后 d 位"
    )
    parser.add_argument("--pad-to", type=int, default=0, help="把输入补齐到该字节数（0=不补）")
    parser.add_argument(
        "--random-trials",
        type=int,
        default=0,
        help="均匀随机映射对照的样本数（0=不做；建议 d=5 用 100、d=6 用 20）",
    )
    parser.add_argument("--random-seed", type=int, default=0, help="随机对照的基准种子")
    parser.add_argument(
        "--random-only",
        action="store_true",
        help="只跑随机对照（分片模式），不做 MD5 census；配合 --random-start 并行",
    )
    parser.add_argument(
        "--random-start",
        type=int,
        default=0,
        help="分片模式下的全局试验起始编号（第 t 个映射用 Random(seed+t)）",
    )
    parser.add_argument("--run-dir", type=Path, default=None, help="实验产物目录")
    parser.add_argument("--out", type=Path, default=None, help="结果 JSONL 路径")
    args = parser.parse_args(argv)

    if args.d < 1:
        parser.error("--d 必须 >= 1")

    n = 16 ** args.d
    params = {
        "experiment": "P-0001",
        "d": args.d,
        "n": n,
        "variant": args.variant,
        "pad_to": args.pad_to,
        "random_trials": args.random_trials,
        "random_seed": args.random_seed,
        "random_start": args.random_start,
        "random_only": args.random_only,
    }

    out = args.out
    if args.run_dir is not None:
        args.run_dir.mkdir(parents=True, exist_ok=True)
        _write_manifest(args.run_dir, params)
        if out is None:
            out = args.run_dir / "results.jsonl"

    if args.random_only:
        if args.random_trials <= 0:
            parser.error("--random-only 需要 --random-trials > 0")
        print(
            f"只跑随机对照：d={args.d} trials={args.random_trials} "
            f"start={args.random_start} seed={args.random_seed}",
            file=sys.stderr,
        )
        record = {
            "schema": 1,
            "kind": "random_control_shard",
            **params,
            "random_control": random_control(
                args.d, args.random_trials, args.random_seed, None, args.random_start
            ),
        }
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 0

    print(f"构建 {n} 个节点的后继数组（d={args.d}, {args.variant}）...", file=sys.stderr)
    succ, build_seconds = build_successor(args.d, args.variant, args.pad_to)

    print("扫描函数图...", file=sys.stderr)
    stats, scan_seconds = analyse(succ, n)

    record = {
        "schema": 1,
        "kind": "truncated_map_census",
        **params,
        "build_seconds": round(build_seconds, 3),
        "scan_seconds": round(scan_seconds, 3),
        "theory": theory(args.d),
        **stats,
    }

    if args.random_trials > 0:
        print(f"随机映射对照（{args.random_trials} 次）...", file=sys.stderr)
        record["random_control"] = random_control(
            args.d, args.random_trials, args.random_seed, stats, args.random_start
        )

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    print(json.dumps(record, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
