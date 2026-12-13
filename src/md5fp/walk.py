#!/usr/bin/env python3
"""单核有序暴力遍历接口（边缘设备友好）。

设计目标
--------
- **单线程、单进程、低内存**：只占一个物理核，适合在边缘设备上长期运行；
- **有序**：counter 模式，索引 i 直接映射为 32 位零填充 hex，严格递增，
  等价于字典序；
- **任意起点**：``--start`` 接受 32 位 hex 或整数索引，可从空间中任意一点开始；
- **区间**：``--end``（不含）便于把整个空间切分给多台设备；
- **可恢复**：状态文件原子写；``--resume`` 从 ``next_index`` 继续；
- **可观测**：状态文件记录进度/状态/吞吐，结果文件只追加
  ``score >= target_k`` 的命中；
- **可独立部署**：本文件只依赖标准库，可单独拷贝到设备上运行::

      python3 md5fp_walk.py --start 0 --end 100000000 --target-k 8 \
          --status status.json --results results.jsonl

它同时被 ``md5fp walk`` 子命令复用。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import signal
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DOMAIN_BITS = 128
DOMAIN_SIZE = 1 << DOMAIN_BITS
SCHEMA = 1

_STOP = [False]
_STARTED_AT: Optional[str] = None


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_point(value: str) -> int:
    """把 32 位 hex 或整数（十进制/0x/0o/0b）解析为索引。

    注意：恰好 32 个 ``[0-9a-f]`` 字符的字符串会被当作十六进制。
    十进制请使用 ``0d`` 以外的方式避免歧义，建议直接写 ``0x``。
    """
    if value is None:
        raise ValueError("缺少坐标")
    text = value.strip().lower()
    if len(text) == 32 and all(ch in "0123456789abcdef" for ch in text):
        index = int(text, 16)
    else:
        try:
            index = int(text, 0)
        except ValueError:
            index = int(text, 10)
    if not 0 <= index <= DOMAIN_SIZE:
        raise ValueError(f"坐标超出范围 [0, 2^128]：{value!r}")
    return index


def index_to_hex(index: int) -> str:
    return index.to_bytes(16, "big").hex()


def common_prefix(a: str, b: str) -> int:
    n = 0
    for ca, cb in zip(a, b):
        if ca != cb:
            break
        n += 1
    return n


class AtomicJSON:
    """原子写入的 JSON 文件（临时文件 + ``os.replace``）。"""

    def __init__(self, path) -> None:
        self.path = Path(path)

    def try_load(self) -> Optional[dict]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def save(self, payload: dict) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)
        return payload


class ResultLog:
    """追加写的 JSONL 结果文件。"""

    def __init__(self, path, *, fsync: bool = True) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a", encoding="utf-8")
        self._fsync = fsync

    def write(self, record: dict) -> None:
        payload = {"schema": SCHEMA, "timestamp": _utc_now(), **record}
        self._handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        self._handle.write("\n")
        self._handle.flush()
        if self._fsync:
            os.fsync(self._handle.fileno())

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()


class _HashlibBackend:
    """内置的零依赖后端（默认）。"""

    name = "python"
    supports_batch = False

    def __init__(self) -> None:
        try:
            hashlib.md5(b"", usedforsecurity=False)
            self._func = lambda data: hashlib.md5(data, usedforsecurity=False).hexdigest()
        except TypeError:  # pragma: no cover - 老实现
            self._func = lambda data: hashlib.md5(data).hexdigest()

    def digest_hex(self, data: bytes) -> str:
        return self._func(data)

    def digest_hex_many(self, batch) -> list[str]:
        return [self._func(item) for item in batch]


def _load_backend(name: str, module_spec: Optional[str]):
    """解析后端。

    - ``--backend-module module:Class``：加载任意实现了 ``digest_hex`` 的对象；
    - ``--backend python``：内置 hashlib（单文件、零依赖）；
    - ``--backend auto|<name>``：尝试从已安装的 ``md5fp`` 加载；
      ``auto`` 在未安装时回退到内置实现。
    """
    if module_spec:
        module_name, _, class_name = module_spec.partition(":")
        if not module_name or not class_name:
            raise ValueError("--backend-module 需要 module:ClassName 形式")
        module = importlib.import_module(module_name)
        backend = getattr(module, class_name)()
        if not hasattr(backend, "digest_hex"):
            raise TypeError(f"{module_spec} 没有 digest_hex 方法")
        return backend
    if name == "python":
        return _HashlibBackend()
    try:
        from md5fp.backends import get_backend
    except Exception as exc:  # md5fp 未安装
        if name == "auto":
            return _HashlibBackend()
        raise RuntimeError(
            f"无法加载后端 {name!r}（{exc}）；可改用 --backend-module module:ClassName"
        ) from exc
    return get_backend(name)


def _install_signal_handlers() -> None:
    def _handler(signum, frame):  # noqa: ARG001 - signal 回调签名
        _STOP[0] = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):  # 非主线程等情况
            pass


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """把 walk 的参数挂到给定 parser 上（供 cli.py 复用）。"""
    parser.add_argument("--start", type=str, default=None, help="起点：32 位 hex 或整数索引")
    parser.add_argument("--end", type=str, default=None, help="终点（不含）：32 位 hex 或整数索引")
    parser.add_argument("--target-k", type=int, default=32, help="命中阈值（1..32，默认 32）")
    parser.add_argument("--status", type=str, default="status.json", help="状态文件路径")
    parser.add_argument("--results", type=str, default="results.jsonl", help="结果 JSONL 路径")
    parser.add_argument("--resume", action="store_true", help="从状态文件的 next_index 继续")
    parser.add_argument("--stop-on-hit", action="store_true", help="命中目标后停止")
    parser.add_argument("--max-trials", type=int, default=None, help="本次运行最多尝试次数")
    parser.add_argument(
        "--flush-every",
        type=int,
        default=0,
        help="每多少次尝试写一次状态；0=只按时间（默认，减少落盘开销）",
    )
    parser.add_argument("--flush-seconds", type=float, default=5.0, help="每隔多少秒写一次状态")
    parser.add_argument(
        "--backend",
        default="python",
        help="python（内置、零依赖） | auto | 已注册后端名（需安装 md5fp）",
    )
    parser.add_argument(
        "--backend-module",
        default=None,
        help="自定义后端：module:ClassName（对象需实现 digest_hex）",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=0,
        help="批量大小；0=自动（支持批量的后端用 4096，否则逐项）",
    )
    parser.add_argument("--quiet", action="store_true", help="不打印进度")


def _status_payload(
    *,
    args,
    state: str,
    reason: Optional[str],
    start_index: int,
    end_index: int,
    next_index: int,
    trials: int,
    hits: int,
    best_score: int,
    best_input: Optional[str],
    best_digest: Optional[str],
    started_at: str,
    run_started: float,
) -> dict:
    elapsed = max(0.0, time.perf_counter() - run_started)
    return {
        "schema": SCHEMA,
        "state": state,
        "reason": reason,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "target_k": args.target_k,
        "backend": getattr(args, "backend", None),
        "batch_size": getattr(args, "batch_size", None),
        "start_index": start_index,
        "start_hex": index_to_hex(start_index),
        "end_index": end_index if end_index < DOMAIN_SIZE else None,
        "end_hex": index_to_hex(end_index) if end_index < DOMAIN_SIZE else None,
        "next_index": next_index,
        "next_hex": index_to_hex(next_index) if next_index < DOMAIN_SIZE else None,
        "trials": trials,
        "hits": hits,
        "best_score": best_score,
        "best_input": best_input,
        "best_digest": best_digest,
        "started_at": started_at,
        "updated_at": _utc_now(),
        "elapsed_seconds": round(elapsed, 3),
        "trials_per_second": round(trials / elapsed, 1) if elapsed > 0 else None,
    }


def run_from_namespace(args) -> int:
    """执行一次遍历，返回进程退出码。"""
    global _STARTED_AT

    if not 1 <= args.target_k <= 32:
        print("--target-k 必须在 1..32 之间", file=sys.stderr)
        return 2

    status_file = AtomicJSON(args.status)
    previous = status_file.try_load() if args.resume else None

    if previous and previous.get("next_index") is not None:
        start_index = int(previous["next_index"])
        trials = int(previous.get("trials", 0))
        hits = int(previous.get("hits", 0))
        best_score = int(previous.get("best_score", -1))
        best_input = previous.get("best_input")
        best_digest = previous.get("best_digest")
        started_at = previous.get("started_at") or _utc_now()
        original_start = int(previous.get("start_index", start_index))
    else:
        if args.start is None:
            print("需要 --start，或提供可恢复的 --resume 状态文件", file=sys.stderr)
            return 2
        start_index = parse_point(args.start)
        trials = hits = 0
        best_score = -1
        best_input = best_digest = None
        started_at = _utc_now()
        original_start = start_index

    try:
        end_index = parse_point(args.end) if args.end is not None else DOMAIN_SIZE
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if end_index < start_index:
        print("--end 不能小于起点", file=sys.stderr)
        return 2

    _STARTED_AT = started_at
    _STOP[0] = False
    _install_signal_handlers()

    try:
        backend = _load_backend(args.backend, args.backend_module)
    except Exception as exc:  # noqa: BLE001 - 启动期错误直接报告
        print(f"后端加载失败：{exc}", file=sys.stderr)
        return 2
    digest_hex = backend.digest_hex
    digest_hex_many = getattr(backend, "digest_hex_many", None)
    if getattr(backend, "name", None):
        args.backend = backend.name  # 状态文件记录实际使用的后端

    requested_batch = getattr(args, "batch_size", 0)
    if requested_batch > 0:
        batch_size = requested_batch
    elif getattr(backend, "preferred_batch_size", None):
        batch_size = int(backend.preferred_batch_size)
    elif getattr(backend, "supports_batch", False) or getattr(
        backend, "supports_index_scores", False
    ):
        batch_size = 4096
    else:
        batch_size = 1
    if batch_size > 1 and digest_hex_many is None:
        batch_size = 1
    args.batch_size = batch_size  # 状态文件记录实际批量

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

    base_trials = trials
    run_started = time.perf_counter()
    last_flush_trials = trials
    last_flush_time = run_started

    results = ResultLog(args.results)
    index = start_index
    state = "running"
    reason = None

    # 初始状态，便于监控立即看到
    status_file.save(
        _status_payload(
            args=args, state=state, reason=None,
            start_index=original_start, end_index=end_index, next_index=index,
            trials=trials, hits=hits, best_score=best_score,
            best_input=best_input, best_digest=best_digest,
            started_at=started_at, run_started=run_started,
        )
    )

    flush_every = max(0, args.flush_every)
    flush_seconds = max(0.0, args.flush_seconds)

    try:
        if batch_size == 1:
            while index < end_index:
                if _STOP[0]:
                    state, reason = "paused", "signal"
                    break
                if args.max_trials is not None and trials - base_trials >= args.max_trials:
                    state, reason = "paused", "max_trials"
                    break

                text = index.to_bytes(16, "big").hex()
                digest = digest_hex(text.encode("ascii"))
                score = common_prefix(text, digest) if text[0] == digest[0] else 0

                if score > best_score:
                    best_score, best_input, best_digest = score, text, digest

                if score >= args.target_k:
                    hits += 1
                    results.write(
                        {
                            "kind": "hit",
                            "score": score,
                            "input": text,
                            "digest": digest,
                            "index": index,
                            "index_hex": text,
                            "batch_size": batch_size,
                        }
                    )
                    if args.stop_on_hit:
                        index += 1
                        trials += 1
                        state, reason = "completed", "hit"
                        break

                index += 1
                trials += 1

                flush_due = bool(
                    flush_every and trials - last_flush_trials >= flush_every
                )
                if not flush_due and flush_seconds and (trials & 0xFFFF) == 0:
                    flush_due = time.perf_counter() - last_flush_time >= flush_seconds
                if flush_due:
                    payload = _status_payload(
                        args=args, state="running", reason=None,
                        start_index=original_start, end_index=end_index, next_index=index,
                        trials=trials, hits=hits, best_score=best_score,
                        best_input=best_input, best_digest=best_digest,
                        started_at=started_at, run_started=run_started,
                    )
                    status_file.save(payload)
                    if not args.quiet:
                        print(
                            f"trials={trials} next={index_to_hex(index)} "
                            f"rate={payload['trials_per_second']} hits={hits}",
                            file=sys.stderr,
                            flush=True,
                        )
                    last_flush_trials = trials
                    last_flush_time = time.perf_counter()
            else:
                state, reason = "completed", "end"
        else:
            while index < end_index:
                if _STOP[0]:
                    state, reason = "paused", "signal"
                    break

                remaining = None
                if args.max_trials is not None:
                    remaining = args.max_trials - (trials - base_trials)
                    if remaining <= 0:
                        state, reason = "paused", "max_trials"
                        break

                size = min(batch_size, end_index - index)
                if remaining is not None:
                    size = min(size, remaining)

                batch_items = []
                if (
                    compact_many is not None
                    and prefetch_batches > 1
                    and size == batch_size
                ):
                    available = min(
                        prefetch_batches, (end_index - index) // batch_size
                    )
                    if remaining is not None:
                        available = min(available, remaining // batch_size)
                    if available > 1:
                        many = compact_many(
                            index,
                            batch_size,
                            available,
                            "counter",
                            0,
                            args.target_k,
                        )
                        batch_items = [
                            (
                                index + i * batch_size,
                                batch_size,
                                batch_max,
                                scores,
                                None,
                                None,
                            )
                            for i, (batch_max, scores) in enumerate(many)
                        ]

                if not batch_items:
                    base = index
                    texts = None
                    digests = None
                    scores = None
                    batch_best = None
                    if compact_index_scores is not None:
                        batch_best, scores = compact_index_scores(
                            base, size, "counter", 0, args.target_k
                        )
                    elif use_index_scores:
                        scores = index_scores(base, size, "counter", 0)

                    if batch_best is None and (scores is None or len(scores) != size):
                        texts = [
                            (base + offset).to_bytes(16, "big").hex()
                            for offset in range(size)
                        ]
                        digests = digest_hex_many(
                            [text.encode("ascii") for text in texts]
                        )
                        if len(digests) != size:
                            raise RuntimeError(
                                f"后端 {args.backend} 的 digest_hex_many 返回 "
                                f"{len(digests)} 个结果，期望 {size}"
                            )
                        scores = [
                            common_prefix(text, digest) if text[0] == digest[0] else 0
                            for text, digest in zip(texts, digests)
                        ]
                    if batch_best is None:
                        batch_best = max(scores)
                    batch_items = [
                        (base, size, batch_best, scores, texts, digests)
                    ]

                stop_outer = False
                for base, size, batch_best, scores, texts, digests in batch_items:
                    if _STOP[0]:
                        state, reason = "paused", "signal"
                        stop_outer = True
                        break

                    first_hit = None
                    if batch_best >= args.target_k:
                        first_hit = next(
                            offset
                            for offset in range(size)
                            if scores[offset] >= args.target_k
                        )

                    if first_hit is not None and args.stop_on_hit:
                        processed = first_hit + 1
                        prefix_best = max(scores[:processed])
                        if prefix_best > best_score:
                            best_score = prefix_best
                            best_offset = scores.index(prefix_best)
                            if texts is not None:
                                best_input = texts[best_offset]
                                best_digest = digests[best_offset]
                            else:
                                best_input = index_to_hex(base + best_offset)
                                best_digest = digest_hex(
                                    best_input.encode("ascii")
                                )

                        if texts is not None:
                            text = texts[first_hit]
                            digest = digests[first_hit]
                        else:
                            text = index_to_hex(base + first_hit)
                            digest = digest_hex(text.encode("ascii"))
                        hits += 1
                        results.write(
                            {
                                "kind": "hit",
                                "score": scores[first_hit],
                                "input": text,
                                "digest": digest,
                                "index": base + first_hit,
                                "index_hex": text,
                                "batch_size": batch_size,
                            }
                        )
                        index = base + processed
                        trials += processed
                        state, reason = "completed", "hit"
                        stop_outer = True
                        break

                    if batch_best > best_score:
                        if scores is None:
                            scores = index_scores(base, size, "counter", 0)
                        best_score = batch_best
                        best_offset = scores.index(batch_best)
                        if texts is not None:
                            best_input = texts[best_offset]
                            best_digest = digests[best_offset]
                        else:
                            best_input = index_to_hex(base + best_offset)
                            best_digest = digest_hex(best_input.encode("ascii"))

                    if first_hit is not None:
                        hit_offsets = [
                            offset
                            for offset in range(size)
                            if scores[offset] >= args.target_k
                        ]
                        for offset in hit_offsets:
                            if texts is not None:
                                text = texts[offset]
                                digest = digests[offset]
                            else:
                                text = index_to_hex(base + offset)
                                digest = digest_hex(text.encode("ascii"))
                            results.write(
                                {
                                    "kind": "hit",
                                    "score": scores[offset],
                                    "input": text,
                                    "digest": digest,
                                    "index": base + offset,
                                    "index_hex": text,
                                    "batch_size": batch_size,
                                }
                            )
                        hits += len(hit_offsets)

                    index = base + size
                    trials += size

                    flush_due = bool(
                        flush_every and trials - last_flush_trials >= flush_every
                    )
                    if not flush_due and flush_seconds:
                        flush_due = (
                            time.perf_counter() - last_flush_time >= flush_seconds
                        )
                    if flush_due:
                        payload = _status_payload(
                            args=args, state="running", reason=None,
                            start_index=original_start, end_index=end_index,
                            next_index=index, trials=trials, hits=hits,
                            best_score=best_score, best_input=best_input,
                            best_digest=best_digest, started_at=started_at,
                            run_started=run_started,
                        )
                        status_file.save(payload)
                        if not args.quiet:
                            print(
                                f"trials={trials} next={index_to_hex(index)} "
                                f"rate={payload['trials_per_second']} hits={hits}",
                                file=sys.stderr,
                                flush=True,
                            )
                        last_flush_trials = trials
                        last_flush_time = time.perf_counter()

                    if (
                        args.max_trials is not None
                        and trials - base_trials >= args.max_trials
                    ):
                        state, reason = "paused", "max_trials"
                        stop_outer = True
                        break

                if stop_outer:
                    break
            else:
                state, reason = "completed", "end"

    except Exception as exc:  # noqa: BLE001 - 记录后继续抛出
        state, reason = "error", f"{type(exc).__name__}: {exc}"
        raise
    finally:
        payload = _status_payload(
            args=args, state=state, reason=reason,
            start_index=original_start, end_index=end_index, next_index=index,
            trials=trials, hits=hits, best_score=best_score,
            best_input=best_input, best_digest=best_digest,
            started_at=started_at, run_started=run_started,
        )
        status_file.save(payload)
        results.write(
            {
                "kind": "summary",
                "state": state,
                "reason": reason,
                "start_index": original_start,
                "start_hex": index_to_hex(original_start),
                "next_index": index,
                "next_hex": index_to_hex(index) if index < DOMAIN_SIZE else None,
                "end_index": end_index if end_index < DOMAIN_SIZE else None,
                "trials": trials,
                "hits": hits,
                "best_score": best_score,
                "best_input": best_input,
                "best_digest": best_digest,
                "elapsed_seconds": round(time.perf_counter() - run_started, 3),
            }
        )
        results.close()

    if not args.quiet:
        print(
            f"{state} ({reason}): trials={trials} hits={hits} "
            f"best={best_score} next={index_to_hex(index)}",
            file=sys.stderr,
            flush=True,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="md5fp_walk.py",
        description="单核有序暴力遍历接口（边缘设备友好，仅标准库）",
    )
    add_arguments(parser)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    return run_from_namespace(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
