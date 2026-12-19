#!/usr/bin/env python3
"""campaign 社区协作遍历的本地客户端与校验工具。

典型用法（状态目录建议指向 ``campaign-state`` 分支的 worktree）::

    python campaign/tool.py status --state-dir ../md5fp-state/campaign
    python campaign/tool.py run --state-dir ../md5fp-state/campaign \\
        --owner my-node --backend opencl --target-k 10
    python campaign/tool.py validate --state-dir ../md5fp-state/campaign
    python campaign/tool.py validate --base-dir base/campaign --head-dir head/campaign

零第三方依赖，仅标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

try:  # 包内导入（python -m campaign.tool）
    from . import protocol as P
except ImportError:  # 直接运行脚本（python campaign/tool.py）
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import protocol as P  # type: ignore

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WALK_SCRIPT = REPO_ROOT / "src" / "md5fp" / "walk.py"


def default_owner() -> str:
    env = os.environ.get("CAMPAIGN_OWNER")
    if env:
        return env
    try:
        host = socket.gethostname()
    except OSError:
        host = ""
    return host or "node"


def parse_index_arg(text: str) -> int:
    value = text.strip().lower()
    if value == "1" + "0" * 32:
        return P.DOMAIN_SIZE
    if len(value) == 32 and all(ch in "0123456789abcdef" for ch in value):
        index = int(value, 16)
    else:
        try:
            index = int(value, 0)
        except ValueError:
            index = int(value, 10)
    if not (0 <= index <= P.DOMAIN_SIZE):
        raise P.ValidationError(f"索引超出范围: {text!r}")
    return index


def parse_shard_arg(text: str, shard_bits: int) -> int:
    value = text.strip().lower()
    width = P.shard_hex_width(shard_bits)
    if len(value) == width and all(ch in "0123456789abcdef" for ch in value):
        return int(value, 16)
    try:
        shard_id = int(value, 0)
    except ValueError:
        raise P.ValidationError(f"非法 shard: {text!r}") from None
    if shard_id < 0 or shard_id >= P.shard_count(shard_bits):
        raise P.ValidationError(f"shard 超出范围: {text!r}")
    return shard_id


def safe_owner(owner: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", owner).strip("._")
    return cleaned[:48] or "node"


def best_from_status(status: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(status, dict):
        return None
    score = status.get("best_score")
    input_hex = status.get("best_input")
    digest = status.get("best_digest")
    if not isinstance(score, int) or isinstance(score, bool) or score <= 0:
        return None
    try:
        return P.make_best(score, input_hex, digest)
    except P.ValidationError:
        return None


def read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        data = P.load_json(path)
    except P.ValidationError:
        return None
    return data if isinstance(data, dict) else None


def copy_walk_results(
    state_root: Path,
    results_jsonl: Path,
    *,
    shard_hex: str,
    owner: str,
    backend: str,
    target_k: int,
) -> int:
    """把 walk 的命中结果写成独立的 campaign 结果文件，返回新增数量。"""
    if not results_jsonl.exists():
        return 0
    added = 0
    seen: set[tuple[str, str]] = set()
    with results_jsonl.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict) or entry.get("kind") != "hit":
                continue
            input_hex = entry.get("input")
            digest = entry.get("digest")
            score = entry.get("score")
            if not isinstance(input_hex, str) or not isinstance(digest, str):
                continue
            if not isinstance(score, int) or isinstance(score, bool):
                continue
            if score < target_k:
                continue
            key = ("prefix_match", input_hex)
            if key in seen:
                continue
            seen.add(key)
            index_value = entry.get("index")
            index = index_value if isinstance(index_value, int) and not isinstance(index_value, bool) else None
            try:
                record = P.make_result_record(
                    "prefix_match",
                    input_hex=input_hex,
                    digest=digest,
                    owner=owner,
                    backend=backend,
                    shard=shard_hex,
                    index=index,
                    target_k=target_k,
                    score=score,
                )
                _, created = P.write_result(state_root, record)
                added += int(created)
                if score == 32:
                    fixed = P.make_result_record(
                        "fixed_point",
                        input_hex=input_hex,
                        digest=digest,
                        owner=owner,
                        backend=backend,
                        shard=shard_hex,
                        index=index,
                    )
                    _, created_fixed = P.write_result(state_root, fixed)
                    added += int(created_fixed)
            except P.CampaignError as exc:
                print(f"[warn] 忽略无法校验的结果 {input_hex}: {exc}", file=sys.stderr)
    return added


def run_hook(
    hook: str | None,
    *,
    action: str,
    owner: str,
    shard: str,
    state_root: Path,
) -> None:
    if not hook:
        return
    env = dict(os.environ)
    env.update(
        {
            "CAMPAIGN_OWNER": owner,
            "CAMPAIGN_SHARD": shard,
            "CAMPAIGN_ACTION": action,
            "CAMPAIGN_STATE_DIR": str(state_root),
        }
    )
    try:
        completed = subprocess.run(hook, shell=True, env=env, check=False)
        if completed.returncode != 0:
            print(
                f"[warn] hook({action}) 返回码 {completed.returncode}",
                file=sys.stderr,
            )
    except OSError as exc:
        print(f"[warn] hook({action}) 执行失败: {exc}", file=sys.stderr)


def _status_next_index(status: dict[str, Any] | None, default: int) -> int:
    if not isinstance(status, dict):
        return default
    value = status.get("next_index")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return default


def _terminate_child(child: subprocess.Popen[Any], timeout: float = 15.0) -> None:
    if child.poll() is not None:
        return
    try:
        child.terminate()
    except OSError:
        return
    try:
        child.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            child.kill()
        except OSError:
            pass
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def cmd_run(args: argparse.Namespace) -> int:
    state_root = Path(args.state_dir).resolve()
    state_root.mkdir(parents=True, exist_ok=True)
    owner = P.validate_owner(args.owner)
    target_k = args.target_k
    if not (1 <= target_k <= 32):
        print("--target-k 必须在 1..32 之间", file=sys.stderr)
        return 2
    if args.heartbeat_seconds <= 0 or args.lease_seconds <= 0:
        print("heartbeat/lease 必须为正数", file=sys.stderr)
        return 2
    if args.heartbeat_seconds >= args.lease_seconds:
        print("心跳间隔必须小于租约时长，否则会周期性丢租约", file=sys.stderr)
        return 2

    try:
        if args.shard is not None:
            shard_id = parse_shard_arg(args.shard, args.shard_bits)
            existing = P.load_state(state_root, shard_id, args.shard_bits)
            now = P._as_utc(None)
            if (
                existing is not None
                and existing["status"] == "claimed"
                and existing["owner"] == owner
                and P.parse_time(existing["lease_until"]) > now
            ):
                claim = existing
            else:
                claim = P.claim_shard(
                    state_root,
                    owner,
                    shard=shard_id,
                    shard_bits=args.shard_bits,
                    lease_seconds=int(args.lease_seconds),
                )
        else:
            claim = P.claim_shard(
                state_root,
                owner,
                policy=args.policy,
                shard_bits=args.shard_bits,
                lease_seconds=int(args.lease_seconds),
                resume_own=True,
            )
    except P.CampaignError as exc:
        print(f"[error] 领取分片失败: {exc}", file=sys.stderr)
        return 1

    shard_bits = claim["shard_bits"]
    shard_hex = claim["shard"]
    shard_id = P.parse_shard_text(shard_hex, shard_bits)
    shard_start, end = P.shard_range(shard_id, shard_bits)
    state_next = P.parse_index(claim["next_index"], allow_domain_end=True)

    run_dir = Path(args.runs_dir).resolve() / f"campaign-{safe_owner(owner)}-{shard_hex}"
    run_dir.mkdir(parents=True, exist_ok=True)
    local_status_path = run_dir / "status.json"
    local_results_path = run_dir / "results.jsonl"

    local_status = read_json_if_exists(local_status_path)
    start_index = state_next
    local_next = _status_next_index(local_status, state_next)
    if shard_start <= local_next <= end and local_next > start_index:
        start_index = local_next

    walk_script = Path(args.walk_script).resolve()
    if not walk_script.exists():
        print(f"[error] 找不到 walk 脚本: {walk_script}", file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "action": "claimed",
                "owner": owner,
                "shard": shard_hex,
                "shard_bits": shard_bits,
                "start": P.format_index(shard_start),
                "end": P.format_bound(end),
                "next_index": P.format_bound(start_index) if start_index == P.DOMAIN_SIZE else P.format_index(start_index),
                "run_dir": str(run_dir),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )

    stop = {"requested": False}

    def _on_signal(signum: int, frame: Any) -> None:  # noqa: ARG001
        stop["requested"] = True

    old_handlers: dict[int, Any] = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    child: subprocess.Popen[Any] | None = None
    last_heartbeat = time.monotonic()
    exit_code = 0
    lease_lost = False
    last_known_next = start_index

    try:
        if start_index >= end:
            finish = P.finish_shard(
                state_root,
                shard_id,
                owner,
                shard_bits=shard_bits,
                best=best_from_status(local_status),
                backend=args.backend,
            )
            copy_walk_results(
                state_root,
                local_results_path,
                shard_hex=shard_hex,
                owner=owner,
                backend=args.backend,
                target_k=target_k,
            )
            run_hook(args.hook, action="finish", owner=owner, shard=shard_hex, state_root=state_root)
            print(json.dumps({"action": "finished", "shard": finish["shard"]}, ensure_ascii=False))
            return 0

        command = [
            sys.executable,
            str(walk_script),
            "--start",
            hex(start_index),
            "--end",
            hex(end),
            "--target-k",
            str(target_k),
            "--status",
            str(local_status_path),
            "--results",
            str(local_results_path),
            "--backend",
            args.backend,
            "--quiet",
        ]
        if args.batch_size is not None:
            command.extend(["--batch-size", str(args.batch_size)])
        child = subprocess.Popen(command)

        while True:
            if stop["requested"]:
                _terminate_child(child)
                break
            try:
                child.wait(timeout=max(0.05, args.poll_seconds))
            except subprocess.TimeoutExpired:
                pass
            if child.poll() is not None:
                break
            elapsed = time.monotonic() - last_heartbeat
            if elapsed >= args.heartbeat_seconds:
                status = read_json_if_exists(local_status_path)
                next_index = _status_next_index(status, last_known_next)
                if next_index < state_next:
                    next_index = state_next
                if next_index > end:
                    next_index = end
                last_known_next = next_index
                try:
                    P.heartbeat_shard(
                        state_root,
                        shard_id,
                        owner,
                        next_index,
                        shard_bits=shard_bits,
                        lease_seconds=int(args.lease_seconds),
                        best=best_from_status(status),
                        backend=args.backend,
                    )
                except P.LeaseLost as exc:
                    lease_lost = True
                    print(f"[error] 租约丢失: {exc}", file=sys.stderr)
                    _terminate_child(child)
                    break
                except P.CampaignError as exc:
                    print(f"[warn] 心跳失败（状态未更新）: {exc}", file=sys.stderr)
                else:
                    copy_walk_results(
                        state_root,
                        local_results_path,
                        shard_hex=shard_hex,
                        owner=owner,
                        backend=args.backend,
                        target_k=target_k,
                    )
                    run_hook(
                        args.hook,
                        action="heartbeat",
                        owner=owner,
                        shard=shard_hex,
                        state_root=state_root,
                    )
                last_heartbeat = time.monotonic()

        status = read_json_if_exists(local_status_path)
        next_index = _status_next_index(status, last_known_next)
        if next_index < state_next:
            next_index = state_next
        if next_index > end:
            next_index = end
        if next_index < last_known_next:
            next_index = last_known_next
        best = best_from_status(status)

        if lease_lost:
            exit_code = 1
        elif stop["requested"]:
            try:
                P.release_shard(
                    state_root,
                    shard_id,
                    owner,
                    shard_bits=shard_bits,
                    next_index=next_index,
                    best=best,
                    backend=args.backend,
                )
            except P.CampaignError as exc:
                print(f"[warn] 释放分片失败: {exc}", file=sys.stderr)
            copy_walk_results(
                state_root,
                local_results_path,
                shard_hex=shard_hex,
                owner=owner,
                backend=args.backend,
                target_k=target_k,
            )
            run_hook(args.hook, action="release", owner=owner, shard=shard_hex, state_root=state_root)
            print(json.dumps({"action": "released", "shard": shard_hex, "next_index": next_index}))
            exit_code = 130
        elif next_index >= end:
            try:
                P.finish_shard(
                    state_root,
                    shard_id,
                    owner,
                    shard_bits=shard_bits,
                    best=best,
                    backend=args.backend,
                )
                action_result = {"action": "finished", "shard": shard_hex}
            except P.CampaignError as exc:
                print(f"[error] 标记完成失败: {exc}", file=sys.stderr)
                exit_code = 1
                action_result = None
            copy_walk_results(
                state_root,
                local_results_path,
                shard_hex=shard_hex,
                owner=owner,
                backend=args.backend,
                target_k=target_k,
            )
            if action_result is not None:
                run_hook(args.hook, action="finish", owner=owner, shard=shard_hex, state_root=state_root)
                print(json.dumps(action_result, ensure_ascii=False))
        else:
            # walk 未跑完（异常退出等）：保进度并释放，允许其他节点续跑。
            try:
                P.release_shard(
                    state_root,
                    shard_id,
                    owner,
                    shard_bits=shard_bits,
                    next_index=next_index,
                    best=best,
                    backend=args.backend,
                )
            except P.CampaignError as exc:
                print(f"[warn] 释放分片失败: {exc}", file=sys.stderr)
            copy_walk_results(
                state_root,
                local_results_path,
                shard_hex=shard_hex,
                owner=owner,
                backend=args.backend,
                target_k=target_k,
            )
            run_hook(args.hook, action="release", owner=owner, shard=shard_hex, state_root=state_root)
            print(json.dumps({"action": "released", "shard": shard_hex, "next_index": next_index}))
            exit_code = int(child.returncode or 1) if child is not None else 1
    finally:
        if child is not None and child.poll() is None:
            _terminate_child(child)
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    return exit_code


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------

def cmd_status(args: argparse.Namespace) -> int:
    report = P.status_report(
        Path(args.state_dir),
        shard_bits=args.shard_bits,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 1 if report["errors"] else 0
    counts = report["counts"]
    print(
        f"done={counts['done']} claimed={counts['claimed']} "
        f"expired={counts['expired']} released={counts['released']} "
        f"results={report['results']['total']}"
    )
    nxt = report["next_candidate"]
    if nxt:
        print(f"next_candidate shard={nxt['shard']} [{nxt['start']}, {nxt['end']})")
    for item in report["claimed"]:
        print(
            f"  claimed shard={item['shard']} owner={item['owner']} "
            f"next={item['next_index']} lease_until={item['lease_until']}"
        )
    for item in report["expired"]:
        print(
            f"  expired shard={item['shard']} owner={item['owner']} "
            f"next={item['next_index']} lease_until={item['lease_until']}"
        )
    for item in report["released"]:
        print(f"  released shard={item['shard']} owner={item['owner']} next={item['next_index']}")
    for item in report["coverage"]:
        print(
            f"  done {item['first_shard']}..{item['last_shard']} "
            f"({item['shards']} shards) [{item['start']}, {item['end']})"
        )
    for error in report["errors"]:
        print(f"[error] {error}", file=sys.stderr)
    return 1 if report["errors"] else 0


def _best_args(args: argparse.Namespace) -> dict[str, Any] | None:
    score = getattr(args, "best_score", None)
    if score is None:
        return None
    return P.make_best(score, args.best_input, args.best_digest)


def cmd_claim(args: argparse.Namespace) -> int:
    try:
        shard_id = (
            parse_shard_arg(args.shard, args.shard_bits) if args.shard is not None else None
        )
        record = P.claim_shard(
            Path(args.state_dir),
            P.validate_owner(args.owner),
            policy=args.policy,
            shard=shard_id,
            shard_bits=args.shard_bits,
            lease_seconds=int(args.lease_seconds),
            resume_own=args.resume_own,
        )
    except P.CampaignError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_heartbeat(args: argparse.Namespace) -> int:
    try:
        shard_id = parse_shard_arg(args.shard, args.shard_bits)
        record = P.heartbeat_shard(
            Path(args.state_dir),
            shard_id,
            P.validate_owner(args.owner),
            parse_index_arg(args.next_index),
            shard_bits=args.shard_bits,
            lease_seconds=int(args.lease_seconds),
            best=_best_args(args),
            backend=args.backend,
        )
    except P.CampaignError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    try:
        shard_id = parse_shard_arg(args.shard, args.shard_bits)
        next_index = parse_index_arg(args.next_index) if args.next_index is not None else None
        record = P.release_shard(
            Path(args.state_dir),
            shard_id,
            P.validate_owner(args.owner),
            shard_bits=args.shard_bits,
            next_index=next_index,
            best=_best_args(args),
            backend=args.backend,
        )
    except P.CampaignError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    try:
        shard_id = parse_shard_arg(args.shard, args.shard_bits)
        record = P.finish_shard(
            Path(args.state_dir),
            shard_id,
            P.validate_owner(args.owner),
            shard_bits=args.shard_bits,
            best=_best_args(args),
            backend=args.backend,
        )
    except P.CampaignError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    if args.base_root or args.head_root:
        if not (args.base_root and args.head_root):
            print("--base-root 与 --head-root 必须同时提供", file=sys.stderr)
            return 2
        base_root = Path(args.base_root)
        head_root = Path(args.head_root)
        if args.allow_code_sync:
            errors = []
        else:
            errors = P.validate_repo_paths(base_root, head_root)
        errors.extend(
            P.validate_proposal(base_root / "campaign", head_root / "campaign")
        )
    elif args.base_dir or args.head_dir:
        if not (args.base_dir and args.head_dir):
            print("--base-dir 与 --head-dir 必须同时提供", file=sys.stderr)
            return 2
        errors = P.validate_proposal(Path(args.base_dir), Path(args.head_dir))
    else:
        errors = P.validate_state_root_errors(
            Path(args.state_dir),
            shard_bits=args.shard_bits,
        )
    if errors:
        for error in errors:
            print(f"[error] {error}", file=sys.stderr)
        return 1
    print("OK")
    return 0


def add_common_state_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state-dir", default="campaign", help="campaign 状态根目录")
    parser.add_argument(
        "--shard-bits",
        type=int,
        default=P.DEFAULT_SHARD_BITS,
        help=f"分片位宽（默认 {P.DEFAULT_SHARD_BITS}）",
    )


def add_best_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--best-score", type=int, default=None, help="当前 best 分数")
    parser.add_argument("--best-input", default=None, help="当前 best 输入（32 hex）")
    parser.add_argument("--best-digest", default=None, help="当前 best 摘要（32 hex）")
    parser.add_argument("--backend", default=None, help="后端名称（仅记录）")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MD5 不动点社区协作遍历（campaign）工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="查看当前状态摘要")
    add_common_state_args(p_status)
    p_status.add_argument("--json", action="store_true", help="输出完整 JSON")
    p_status.set_defaults(func=cmd_status)

    p_claim = sub.add_parser("claim", help="领取一个分片")
    add_common_state_args(p_claim)
    p_claim.add_argument("--owner", default=default_owner())
    p_claim.add_argument("--policy", choices=("lowest", "random"), default="lowest")
    p_claim.add_argument("--shard", default=None)
    p_claim.add_argument("--lease-seconds", type=int, default=P.DEFAULT_LEASE_SECONDS)
    p_claim.add_argument("--resume-own", action="store_true", help="优先续用自己已有的有效领取")
    p_claim.set_defaults(func=cmd_claim)

    p_hb = sub.add_parser("heartbeat", help="续租并更新进度")
    add_common_state_args(p_hb)
    p_hb.add_argument("--owner", default=default_owner())
    p_hb.add_argument("--shard", required=True)
    p_hb.add_argument("--next-index", required=True)
    p_hb.add_argument("--lease-seconds", type=int, default=P.DEFAULT_LEASE_SECONDS)
    add_best_args(p_hb)
    p_hb.set_defaults(func=cmd_heartbeat)

    p_rel = sub.add_parser("release", help="释放分片并保留进度")
    add_common_state_args(p_rel)
    p_rel.add_argument("--owner", default=default_owner())
    p_rel.add_argument("--shard", required=True)
    p_rel.add_argument("--next-index", default=None)
    add_best_args(p_rel)
    p_rel.set_defaults(func=cmd_release)

    p_fin = sub.add_parser("finish", help="标记分片完成")
    add_common_state_args(p_fin)
    p_fin.add_argument("--owner", default=default_owner())
    p_fin.add_argument("--shard", required=True)
    add_best_args(p_fin)
    p_fin.set_defaults(func=cmd_finish)

    p_run = sub.add_parser("run", help="领取/续跑一个分片，运行 walk 并维护心跳")
    add_common_state_args(p_run)
    p_run.add_argument("--owner", default=default_owner())
    p_run.add_argument("--policy", choices=("lowest", "random"), default="lowest")
    p_run.add_argument("--shard", default=None, help="指定分片；缺省按策略/续用自己的领取")
    p_run.add_argument("--lease-seconds", type=int, default=P.DEFAULT_LEASE_SECONDS)
    p_run.add_argument("--heartbeat-seconds", type=float, default=P.DEFAULT_HEARTBEAT_SECONDS)
    p_run.add_argument("--target-k", type=int, default=10, help="前缀自匹配命中阈值")
    p_run.add_argument("--backend", default="python", help="传给 walk.py 的后端")
    p_run.add_argument("--batch-size", type=int, default=None)
    p_run.add_argument("--walk-script", default=str(DEFAULT_WALK_SCRIPT))
    p_run.add_argument("--runs-dir", default=str(REPO_ROOT / "runs"))
    p_run.add_argument("--poll-seconds", type=float, default=1.0)
    p_run.add_argument(
        "--hook",
        default=None,
        help="状态更新后执行的外部命令（可用环境变量 CAMPAIGN_ACTION/SHARD/OWNER/STATE_DIR）",
    )
    p_run.set_defaults(func=cmd_run)

    p_val = sub.add_parser("validate", help="校验单个状态根，或校验 base->head 提案")
    add_common_state_args(p_val)
    p_val.add_argument("--base-dir", default=None, help="base 的 campaign 数据目录")
    p_val.add_argument("--head-dir", default=None, help="head 的 campaign 数据目录")
    p_val.add_argument("--base-root", default=None, help="base 仓库根目录（含路径范围校验）")
    p_val.add_argument("--head-root", default=None, help="head 仓库根目录（含路径范围校验）")
    p_val.add_argument(
        "--allow-code-sync",
        action="store_true",
        help="仅用于 main -> campaign-state 的维护者代码同步 PR：跳过路径范围限制",
    )
    p_val.set_defaults(func=cmd_validate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
