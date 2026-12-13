"""命令行入口。

用法概览::

    md5fp digest "hello"                     # 计算任意字符串的 MD5
    md5fp score 54db1011d76dc70a0a9df3ff3e0b390f
    md5fp enumerate --k 10 --max-trials 2000000 --out runs/enum.jsonl
    md5fp orbit --seed 54db1011d76dc70a0a9df3ff3e0b390f --max-steps 100000
    md5fp backends
    md5fp self-check

所有会写文件的命令都接受 ``--out``（JSONL 结果）与 ``--checkpoint``
（断点续跑），配合 ``--resume`` 即可从上次中断处继续。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import __version__
from . import pool as pool_module
from . import walk as walk_module
from .backends import available_backends, backend_infos, get_backend
from .bench import DEFAULT_BATCH_SIZE, DEFAULT_TRIALS, run_bench
from .checkpoint import Checkpoint
from .core import DOMAIN_SIZE, f, is_fixed_point, prefix_score, require_hex32
from .manifest import collect_manifest, write_manifest
from .results import ResultWriter
from .search.enumerate import EnumerateConfig, run_enumerate
from .search.orbit import OrbitTooLong, orbit_report

#: 已知的公开纪录，用来自检链路是否正确。
#: 这些字符串来自 docs/PRIOR_ART.md，本地均已复核。
KNOWN_RECORDS = [
    (
        "54db1011d76dc70a0a9df3ff3e0b390f",
        "54db1011d76d137956603122ad86d762",
        12,
        "Thomas Egense, 2015（12 位）",
    ),
    (
        "4b43057c630442cee0f28d8cb828f2ac",
        "4b43057c630443e287ab2bbb72af534a",
        13,
        "solveathome self-match #8329（13 位）",
    ),
]


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="md5fp",
        description="MD5 不动点研究工具：32 位 hex 域上的自引用结构搜索与观测。",
    )
    parser.add_argument("--version", action="version", version=f"md5fp {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_digest = sub.add_parser("digest", help="计算任意字符串的 MD5 hexdigest")
    p_digest.add_argument("text", help="待计算的字符串（按 UTF-8 编码）")
    p_digest.add_argument("--backend", default="auto")

    p_score = sub.add_parser(
        "score", help="计算 32 位 hex 串与其自身 MD5 的公共前缀长度"
    )
    p_score.add_argument("value", help="32 位小写十六进制字符串")
    p_score.add_argument("--backend", default="auto")

    p_enum = sub.add_parser("enumerate", help="前缀枚举搜索")
    p_enum.add_argument("--k", type=int, required=True, help="目标公共前缀长度（1..32）")
    p_enum.add_argument("--start", type=int, default=0, help="起始索引（默认 0）")
    p_enum.add_argument("--max-trials", type=int, default=None, help="最多尝试次数")
    p_enum.add_argument(
        "--mode", choices=["splitmix", "counter"], default="splitmix", help="候选序列模式"
    )
    p_enum.add_argument("--seed", type=int, default=0, help="splitmix 模式的混淆种子")
    p_enum.add_argument(
        "--checkpoint", type=str, default=None, help="检查点文件路径"
    )
    p_enum.add_argument(
        "--checkpoint-every", type=int, default=100_000, help="每多少次尝试保存一次检查点"
    )
    p_enum.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="批量大小；0=自动（支持批量的后端用 4096，否则逐项）",
    )
    p_enum.add_argument("--resume", action="store_true", help="从检查点继续")
    p_enum.add_argument(
        "--run-dir",
        type=str,
        default=None,
        help="实验产物目录：自动创建、写 manifest.json，并作为 out/checkpoint 的默认位置",
    )
    p_enum.add_argument("--out", type=str, default=None, help="结果 JSONL 路径")
    p_enum.add_argument("--backend", default="auto")

    p_orbit = sub.add_parser("orbit", help="周期轨结构观测")
    p_orbit.add_argument("--seed", required=True, help="32 位 hex 起点")
    p_orbit.add_argument("--max-steps", type=int, default=10_000_000, help="检测环的上限步数")
    p_orbit.add_argument(
        "--prefix-steps", type=int, default=100_000, help="沿途统计前缀分数的步数窗口"
    )
    p_orbit.add_argument(
        "--run-dir",
        type=str,
        default=None,
        help="实验产物目录：自动创建、写 manifest.json，并作为 out 的默认位置",
    )
    p_orbit.add_argument("--out", type=str, default=None, help="结果 JSONL 路径")
    p_orbit.add_argument("--backend", default="auto")

    p_walk = sub.add_parser("walk", help="单核有序暴力遍历（边缘设备接口）")
    walk_module.add_arguments(p_walk)

    p_pool = sub.add_parser("pool", help="进程级多后端分片协调器")
    p_pool.add_argument("--start", default=None, help="起点：32 位 hex 或整数索引")
    p_pool.add_argument("--end", default=None, help="终点（不含）；缺省到 2^128")
    p_pool.add_argument("--target-k", type=int, default=32, help="命中阈值（1..32）")
    p_pool.add_argument(
        "--worker",
        action="append",
        default=[],
        help="worker 规格 backend[:weight]，可重复；缺省用所有可用后端",
    )
    p_pool.add_argument("--run-dir", default=None, help="pool 产物目录")
    p_pool.add_argument("--plan-only", action="store_true", help="只生成计划，不启动")
    p_pool.add_argument("--merge-only", action="store_true", help="只合并已有结果")
    p_pool.add_argument("--resume", action="store_true", help="从已有 plan 与 worker 状态续跑")
    p_pool.add_argument("--max-concurrent", type=int, default=0, help="同时运行的 worker 数")
    p_pool.add_argument(
        "--worker-max-trials", type=int, default=None, help="每个 worker 本次最多尝试次数"
    )
    p_pool.add_argument(
        "--stop-on-hit",
        action="store_true",
        help="任一 worker 命中后终止所有 worker（结果仍会完整合并）",
    )
    p_pool.add_argument(
        "--worker-flush-every",
        type=int,
        default=0,
        help="worker 每多少次尝试写状态；0=只按时间（默认，降低落盘开销）",
    )
    p_pool.add_argument(
        "--worker-flush-seconds",
        type=float,
        default=5.0,
        help="worker 至少每隔多少秒写一次状态（默认 5）",
    )

    p_bench = sub.add_parser("bench", help="多后端吞吐基准（P-0005）")
    p_bench.add_argument("--backend", default="all", help="all 或后端名")
    p_bench.add_argument("--trials", type=int, default=DEFAULT_TRIALS)
    p_bench.add_argument(
        "--index-trials",
        type=int,
        default=None,
        help="index_scores 的尝试次数；缺省与 --trials 相同",
    )
    p_bench.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    p_bench.add_argument("--run-dir", type=str, default=None)
    p_bench.add_argument("--out", type=str, default=None)

    sub.add_parser("backends", help="列出可用计算后端")
    sub.add_parser("self-check", help="用已知公开纪录验证链路")
    return parser


def _cmd_digest(args: argparse.Namespace) -> int:
    backend = get_backend(args.backend)
    print(backend.digest_hex(args.text.encode("utf-8")))
    return 0


def _cmd_score(args: argparse.Namespace) -> int:
    require_hex32(args.value)
    backend = get_backend(args.backend)
    digest = backend.digest_hex(args.value.encode("ascii"))
    _print_json(
        {
            "input": args.value,
            "digest": digest,
            "score": prefix_score(args.value, digest=digest),
            "is_fixed_point": digest == args.value,
        }
    )
    return 0


def _cmd_enumerate(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    run_dir = Path(args.run_dir) if args.run_dir else None
    out_path = Path(args.out) if args.out else None
    ckpt_path = Path(args.checkpoint) if args.checkpoint else None
    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        if out_path is None:
            out_path = run_dir / "results.jsonl"
        if ckpt_path is None:
            ckpt_path = run_dir / "checkpoint.json"

    checkpoint = Checkpoint(ckpt_path) if ckpt_path else None
    start = args.start
    resume_state: Optional[dict] = None

    if args.resume:
        if checkpoint is None:
            parser.error("--resume 需要同时指定 --checkpoint 或 --run-dir")
        state = checkpoint.try_load()
        if state:
            start = int(state.get("next_index", start))
            resume_state = state

    config = EnumerateConfig(
        target_k=args.k,
        start_index=start,
        max_trials=args.max_trials,
        mode=args.mode,
        seed=args.seed,
        checkpoint_every=args.checkpoint_every,
        batch_size=args.batch_size,
    )
    if run_dir is not None:
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.exists():
            write_manifest(
                manifest_path,
                collect_manifest(
                    params={
                        "search": "enumerate",
                        "target_k": args.k,
                        "mode": args.mode,
                        "seed": args.seed,
                    }
                ),
            )
    backend = get_backend(args.backend)

    writer = ResultWriter(out_path) if out_path else None
    try:
        summary = run_enumerate(
            config,
            backend=backend,
            checkpoint=checkpoint,
            result_writer=writer,
            resume_state=resume_state,
        )
    finally:
        if writer is not None:
            writer.close()

    _print_json(summary)
    return 0


def _cmd_orbit(args: argparse.Namespace) -> int:
    require_hex32(args.seed)
    run_dir = Path(args.run_dir) if args.run_dir else None
    out_path = Path(args.out) if args.out else None
    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        if out_path is None:
            out_path = run_dir / "results.jsonl"
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.exists():
            write_manifest(
                manifest_path,
                collect_manifest(
                    params={
                        "search": "orbit",
                        "seed": args.seed,
                        "max_steps": args.max_steps,
                        "prefix_steps": args.prefix_steps,
                    }
                ),
            )
    backend = get_backend(args.backend)
    writer = ResultWriter(out_path) if out_path else None
    try:
        try:
            record = orbit_report(
                args.seed,
                max_steps=args.max_steps,
                prefix_steps=args.prefix_steps,
                backend=backend,
                result_writer=writer,
            )
        except OrbitTooLong as exc:
            record = {
                "kind": "orbit_unconverged",
                "seed": args.seed,
                "max_steps": exc.max_steps,
            }
            if writer is not None:
                writer.write(record)
    finally:
        if writer is not None:
            writer.close()

    _print_json(record)
    return 0


def _cmd_pool(args: argparse.Namespace) -> int:
    if args.run_dir:
        run_dir = Path(args.run_dir)
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        run_dir = Path("runs") / f"pool-{stamp}"

    try:
        start = walk_module.parse_point(args.start) if args.start is not None else None
        end = walk_module.parse_point(args.end) if args.end is not None else DOMAIN_SIZE
        status = pool_module.run_pool(
            start=start,
            end=end,
            target_k=args.target_k,
            worker_specs=args.worker,
            run_dir=run_dir,
            plan_only=args.plan_only,
            merge_only=args.merge_only,
            resume=args.resume,
            max_concurrent=args.max_concurrent,
            worker_max_trials=args.worker_max_trials,
            stop_on_hit=args.stop_on_hit,
            flush_every=args.worker_flush_every,
            flush_seconds=args.worker_flush_seconds,
        )
    except (ValueError, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 2

    _print_json(status)
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir) if args.run_dir else None
    out_path = Path(args.out) if args.out else None
    if run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        if out_path is None:
            out_path = run_dir / "results.jsonl"
        manifest_path = run_dir / "manifest.json"
        if not manifest_path.exists():
            write_manifest(
                manifest_path,
                collect_manifest(
                    params={
                        "command": "bench",
                        "backend": args.backend,
                        "trials": args.trials,
                        "batch_size": args.batch_size,
                    }
                ),
            )

    names = available_backends() if args.backend == "all" else [args.backend]
    records = run_bench(
        names,
        trials=args.trials,
        batch_size=args.batch_size,
        index_trials=args.index_trials,
    )

    if out_path is not None:
        with ResultWriter(out_path) as writer:
            for record in records:
                writer.write(record)

    _print_json({"records": records})
    return 0


def _cmd_backends(_: argparse.Namespace) -> int:
    _print_json({"available": available_backends(), "backends": backend_infos()})
    return 0


def _cmd_self_check(_: argparse.Namespace) -> int:
    print(f"定义域大小 2^{DOMAIN_SIZE.bit_length() - 1} = {DOMAIN_SIZE}")
    ok = True
    for text, expected_digest, expected_score, note in KNOWN_RECORDS:
        digest = f(text)
        score = prefix_score(text, digest=digest)
        good = digest == expected_digest and score == expected_score
        ok = ok and good
        status = "OK  " if good else "FAIL"
        print(f"{status} score={score:2d}  {text} -> {digest}  ({note})")
    fixed = "4b43057c630442cee0f28d8cb828f2ac"
    if is_fixed_point(fixed):  # pragma: no cover - 极端情况下才会成立
        print("警告：已知纪录串被判为不动点，链路可能有误")
        ok = False
    return 0 if ok else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "digest":
        return _cmd_digest(args)
    if args.command == "score":
        return _cmd_score(args)
    if args.command == "enumerate":
        return _cmd_enumerate(args, parser)
    if args.command == "orbit":
        return _cmd_orbit(args)
    if args.command == "walk":
        return walk_module.run_from_namespace(args)
    if args.command == "bench":
        return _cmd_bench(args)
    if args.command == "pool":
        return _cmd_pool(args)
    if args.command == "backends":
        return _cmd_backends(args)
    if args.command == "self-check":
        return _cmd_self_check(args)

    parser.error(f"未知命令 {args.command!r}")  # pragma: no cover
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
