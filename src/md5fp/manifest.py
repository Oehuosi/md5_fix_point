"""运行清单（manifest）。

每一次实验都应该留下足以复现它的元数据：代码版本、Python 版本、平台、
命令行、参数、时间。本模块负责收集这些信息并原子写入 ``manifest.json``。

清单只描述"这次运行是怎么开始的"，不随断点续跑变化；续跑的游标在
:mod:`md5fp.checkpoint` 里。
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

__all__ = [
    "MANIFEST_SCHEMA",
    "collect_manifest",
    "new_run_id",
    "write_manifest",
]

MANIFEST_SCHEMA = 1


def _git(*args: str) -> Optional[str]:
    """执行只读 git 命令；失败时返回 ``None``。"""
    try:
        result = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def new_run_id(prefix: str = "run") -> str:
    """生成按时间排序的运行 ID，例如 ``run-20261210T093001.123456Z``。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return f"{prefix}-{stamp}"


def collect_manifest(
    *,
    params: Optional[dict] = None,
    extra: Optional[dict] = None,
) -> dict:
    """收集当前运行环境的元数据。"""
    from . import __version__

    dirty = _git("status", "--porcelain")
    return {
        "schema": MANIFEST_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "md5fp_version": __version__,
        "python_version": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or None,
        "argv": list(sys.argv),
        "cwd": os.getcwd(),
        "git_commit": _git("rev-parse", "HEAD"),
        "git_branch": _git("rev-parse", "--abbrev-ref", "HEAD"),
        "git_dirty": bool(dirty) if dirty is not None else None,
        "params": params or {},
        "extra": extra or {},
    }


def write_manifest(path, manifest: dict) -> dict:
    """原子写入清单文件（临时文件 + ``os.replace``）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    payload = dict(manifest)
    payload.setdefault("schema", MANIFEST_SCHEMA)
    payload.setdefault("created_at", datetime.now(timezone.utc).isoformat())
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)
    return payload
