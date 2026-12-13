"""md5fp pool：进程级多后端分片协调器。

把索引空间 ``[start, end)`` 按权重切给多个 worker，每个 worker 是一个
独立的 ``md5fp walk`` 进程，可以绑定不同的后端（CPU/GPU/NPU）。

- **互不重叠**：区间左闭右开，覆盖完整；
- **按权重分配**：权重可来自 P-0005 的实测吞吐；
- **可恢复**：worker 使用 ``walk`` 的状态文件，``--resume`` 从各自断点继续；
- **可汇总**：按 index 去重合并所有命中，写出 ``merged-results.jsonl`` 与
  ``pool-status.json``。

目录布局::

    <run-dir>/
      plan.json
      pool-status.json
      merged-results.jsonl
      workers/
        w0/{status.json,results.jsonl,worker.log}
        w1/...
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from .backends import available_backends
from .core import DOMAIN_SIZE

__all__ = [
    "build_plan",
    "launch",
    "merge",
    "parse_workers",
    "run_pool",
    "split_range",
]

SCHEMA = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _hex(index: int) -> str:
    return f"{index:032x}"


def parse_workers(specs: Iterable[str]) -> list[dict]:
    """解析 ``backend[:weight]`` 列表；为空时使用所有可用后端。"""
    specs = list(specs)
    if not specs:
        return [{"backend": name, "weight": 1} for name in available_backends()]

    workers = []
    for spec in specs:
        backend, _, weight_text = spec.partition(":")
        backend = backend.strip()
        if not backend:
            raise ValueError(f"无效的 worker 规格：{spec!r}")
        weight = int(weight_text) if weight_text.strip() else 1
        if weight <= 0:
            raise ValueError(f"权重必须为正：{spec!r}")
        workers.append({"backend": backend, "weight": weight})

    available = set(available_backends())
    missing = sorted({w["backend"] for w in workers if w["backend"] not in available})
    if missing:
        raise ValueError(
            f"后端不可用：{', '.join(missing)}；可用：{', '.join(sorted(available))}"
        )
    return workers


def split_range(start: int, end: int, weights: list[int]) -> list[tuple[int, int, int]]:
    """按权重把 ``[start, end)`` 切成互不重叠、完整覆盖的区间。

    返回 ``(worker_index, lo, hi)``；极小区间可能让某些 worker 分不到，
    被跳过的 worker 不会出现在结果里。
    """
    total = end - start
    if total <= 0:
        return []
    weight_sum = sum(weights)
    bounds = [start]
    accumulated = 0
    for weight in weights:
        accumulated += weight
        bounds.append(start + (total * accumulated) // weight_sum)

    segments = []
    for i in range(len(weights)):
        lo, hi = bounds[i], bounds[i + 1]
        if hi > lo:  # 极小区间可能塌缩，跳过空段
            segments.append((i, lo, hi))
    return segments


def build_plan(
    start: int,
    end: int,
    target_k: int,
    workers: list[dict],
) -> dict:
    """生成分片计划。"""
    if not 1 <= target_k <= 32:
        raise ValueError("target_k 必须在 1..32 之间")
    if end < start:
        raise ValueError("end 不能小于 start")

    segments = split_range(start, end, [w["weight"] for w in workers])
    entries = []
    for index, (_worker_index, lo, hi) in enumerate(segments):
        spec = workers[_worker_index]
        entries.append(
            {
                "name": f"w{index}",
                "backend": spec["backend"],
                "weight": spec["weight"],
                "start_index": str(lo),
                "end_index": str(hi),
                "start_hex": _hex(lo),
                "end_hex": _hex(hi) if hi < DOMAIN_SIZE else None,
            }
        )
    return {
        "schema": SCHEMA,
        "kind": "pool_plan",
        "created_at": _utc_now(),
        "start_index": str(start),
        "end_index": str(end),
        "target_k": target_k,
        "workers": entries,
    }


def _child_env() -> dict:
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1])
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = src + (os.pathsep + existing if existing else "")
    return env


def _worker_command(
    plan: dict,
    entry: dict,
    worker_dir: Path,
    *,
    resume: bool,
    worker_max_trials: Optional[int],
    stop_on_hit: bool = False,
    flush_every: Optional[int] = None,
    flush_seconds: Optional[float] = None,
) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "md5fp",
        "walk",
        "--start",
        entry["start_hex"],
        "--target-k",
        str(plan["target_k"]),
        "--backend",
        entry["backend"],
        "--status",
        str(worker_dir / "status.json"),
        "--results",
        str(worker_dir / "results.jsonl"),
        "--quiet",
    ]
    if entry.get("end_hex") is not None:
        command += ["--end", entry["end_hex"]]
    if resume:
        command.append("--resume")
    if worker_max_trials is not None:
        command += ["--max-trials", str(worker_max_trials)]
    if stop_on_hit:
        command.append("--stop-on-hit")
    if flush_every is not None:
        command += ["--flush-every", str(flush_every)]
    if flush_seconds is not None:
        command += ["--flush-seconds", str(flush_seconds)]
    return command


def _first_hit_in_results(path: Path) -> Optional[dict]:
    """读取 worker 结果文件中的第一条命中；文件不存在或行未写完时返回 None。"""
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("kind") == "hit":
                    return record
    except (FileNotFoundError, OSError):
        return None
    return None


def launch(
    plan: dict,
    run_dir,
    *,
    resume: bool = False,
    max_concurrent: int = 0,
    worker_max_trials: Optional[int] = None,
    stop_on_hit: bool = False,
    flush_every: Optional[int] = None,
    flush_seconds: Optional[float] = None,
) -> list[dict]:
    """并发启动所有 worker，返回各自的退出码与命令。

    ``stop_on_hit=True`` 时给每个 worker 传 ``--stop-on-hit``，并由协调器
    监视结果文件：任一 worker 写出命中后，立即向其余 worker 发送 SIGTERM，
    让它们走 ``walk`` 的信号处理路径保存状态。
    """
    run_dir = Path(run_dir).resolve()
    workers_dir = run_dir / "workers"
    workers_dir.mkdir(parents=True, exist_ok=True)
    env = _child_env()

    processes: dict[str, subprocess.Popen] = {}
    processes_lock = threading.Lock()
    stop_event = threading.Event()
    done_event = threading.Event()

    def run_one(entry: dict) -> dict:
        worker_dir = workers_dir / entry["name"]
        worker_dir.mkdir(parents=True, exist_ok=True)
        command = _worker_command(
            plan,
            entry,
            worker_dir,
            resume=resume,
            worker_max_trials=worker_max_trials,
            stop_on_hit=stop_on_hit,
            flush_every=flush_every,
            flush_seconds=flush_seconds,
        )
        if stop_event.is_set():
            # 命中已经由其他 worker 产生，本 worker 不再启动。
            _atomic_json(
                worker_dir / "status.json",
                {
                    "schema": SCHEMA,
                    "kind": "walk_status",
                    "state": "skipped",
                    "reason": "stop_on_hit",
                    "start_index": int(entry["start_index"]),
                    "end_index": int(entry["end_index"]),
                    "next_index": int(entry["start_index"]),
                    "trials": 0,
                    "hits": 0,
                },
            )
            return {
                "name": entry["name"],
                "backend": entry["backend"],
                "returncode": None,
                "command": command,
                "skipped": True,
            }

        with (worker_dir / "worker.log").open("a", encoding="utf-8") as log:
            process = subprocess.Popen(
                command,
                stdout=log,
                stderr=log,
                env=env,
                cwd=run_dir,
            )
            with processes_lock:
                processes[entry["name"]] = process
            if stop_event.is_set() and process.poll() is None:
                process.terminate()
            returncode = process.wait()
        with processes_lock:
            processes.pop(entry["name"], None)
        return {
            "name": entry["name"],
            "backend": entry["backend"],
            "returncode": returncode,
            "command": command,
        }

    def monitor() -> None:
        while not done_event.is_set():
            for entry in plan["workers"]:
                record = _first_hit_in_results(
                    workers_dir / entry["name"] / "results.jsonl"
                )
                if record is None:
                    continue
                stop_event.set()
                with processes_lock:
                    running = list(processes.values())
                for process in running:
                    if process.poll() is None:
                        try:
                            process.terminate()
                        except OSError:
                            pass
                return
            time.sleep(0.05)

    monitor_thread = None
    if stop_on_hit:
        monitor_thread = threading.Thread(
            target=monitor, name="pool-hit-monitor", daemon=True
        )
        monitor_thread.start()

    limit = max_concurrent if max_concurrent > 0 else max(1, len(plan["workers"]))
    results = []
    try:
        with ThreadPoolExecutor(max_workers=limit) as executor:
            futures = [executor.submit(run_one, entry) for entry in plan["workers"]]
            for future in as_completed(futures):
                results.append(future.result())
    finally:
        done_event.set()
        if monitor_thread is not None:
            monitor_thread.join(timeout=1.0)
    results.sort(key=lambda item: item["name"])
    return results


def _read_jsonl(path: Path) -> Iterable[dict]:
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def merge(plan: dict, run_dir, *, stop_on_hit: bool = False) -> dict:
    """合并所有 worker 的状态与命中，写出 ``merged-results.jsonl``。

    ``stop_on_hit=True`` 且至少有一个命中时，pool 视为已完成（原因为 ``hit``），
    即使部分 worker 因提前终止而没有覆盖完整区间。
    """
    run_dir = Path(run_dir).resolve()
    workers_dir = run_dir / "workers"

    hits: dict[int, dict] = {}
    workers_status = []
    processed = 0

    for entry in plan["workers"]:
        worker_dir = workers_dir / entry["name"]
        status = None
        status_path = worker_dir / "status.json"
        if status_path.is_file():
            status = json.loads(status_path.read_text(encoding="utf-8"))

        for record in _read_jsonl(worker_dir / "results.jsonl"):
            if record.get("kind") != "hit":
                continue
            index = int(record["index"])
            if index not in hits:
                merged = dict(record)
                merged["pool_worker"] = entry["name"]
                hits[index] = merged

        start = int(entry["start_index"])
        end = int(entry["end_index"])
        next_index = start
        if status and status.get("next_index") is not None:
            next_index = min(end, max(start, int(status["next_index"])))
        processed += next_index - start
        workers_status.append(
            {
                "name": entry["name"],
                "backend": entry["backend"],
                "start_index": entry["start_index"],
                "end_index": entry["end_index"],
                "next_index": str(next_index),
                "state": (status or {}).get("state", "missing"),
                "reason": (status or {}).get("reason"),
                "trials": (status or {}).get("trials", 0),
                "hits": (status or {}).get("hits", 0),
                "done": next_index >= end,
            }
        )

    merged_path = run_dir / "merged-results.jsonl"
    with merged_path.open("w", encoding="utf-8") as handle:
        for index in sorted(hits):
            handle.write(json.dumps(hits[index], ensure_ascii=False, sort_keys=True))
            handle.write("\n")

    total = int(plan["end_index"]) - int(plan["start_index"])
    stopped_on_hit = bool(stop_on_hit and hits)
    if stopped_on_hit:
        state, reason = "completed", "hit"
    elif all(item["done"] for item in workers_status):
        state, reason = "completed", "end"
    elif any(item["state"] in ("error", "missing") for item in workers_status):
        state, reason = "failed", "worker_error"
    else:
        state, reason = "partial", "incomplete"

    payload = {
        "schema": SCHEMA,
        "kind": "pool_status",
        "state": state,
        "reason": reason,
        "stopped_on_hit": stopped_on_hit,
        "updated_at": _utc_now(),
        "target_k": plan["target_k"],
        "start_index": plan["start_index"],
        "end_index": plan["end_index"],
        "workers": workers_status,
        "coverage": {
            "processed": processed,
            "total": total,
            "fraction": round(processed / total, 6) if total else 1.0,
        },
        "merged_hits": len(hits),
        "merged_results": str(merged_path),
    }
    _atomic_json(run_dir / "pool-status.json", payload)
    return payload


def run_pool(
    *,
    start: Optional[int],
    end: int,
    target_k: int,
    worker_specs: Iterable[str],
    run_dir,
    plan_only: bool = False,
    merge_only: bool = False,
    resume: bool = False,
    max_concurrent: int = 0,
    worker_max_trials: Optional[int] = None,
    stop_on_hit: bool = False,
    flush_every: Optional[int] = None,
    flush_seconds: Optional[float] = None,
) -> dict:
    """执行一次 pool：计划 → 启动 → 合并。"""
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    plan_path = run_dir / "plan.json"

    if merge_only or (resume and plan_path.is_file()):
        if not plan_path.is_file():
            raise FileNotFoundError("没有可复用的 plan.json")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    else:
        if start is None:
            raise ValueError("需要 --start")
        workers = parse_workers(worker_specs)
        plan = build_plan(start, end, target_k, workers)
        _atomic_json(plan_path, plan)

    if plan_only:
        return (
            merge(plan, run_dir, stop_on_hit=stop_on_hit)
            if (run_dir / "workers").is_dir()
            else plan
        )

    if not merge_only:
        launch(
            plan,
            run_dir,
            resume=resume,
            max_concurrent=max_concurrent,
            worker_max_trials=worker_max_trials,
            stop_on_hit=stop_on_hit,
            flush_every=flush_every,
            flush_seconds=flush_seconds,
        )
    return merge(plan, run_dir, stop_on_hit=stop_on_hit)
