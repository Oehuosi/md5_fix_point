"""结构化结果落盘（JSONL）。

每条记录是独立的一行 JSON，追加写入，便于：

- 进程被中断后仍保留已产生的结果；
- 用 ``jq`` / ``pandas`` 直接读取分析；
- 后续整理进 ``docs/EXPERIMENTS.md``。

记录本身不自带语义约定，但推荐包含 ``kind`` 字段区分类型
（``prefix_hit`` / ``enumerate_summary`` / ``orbit_report`` 等）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

__all__ = ["RESULT_SCHEMA", "ResultWriter", "read_results"]

RESULT_SCHEMA = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ResultWriter:
    """向 JSONL 文件追加结果记录。"""

    def __init__(self, path, *, fsync: bool = True) -> None:
        self.path = Path(path)
        self.fsync = fsync
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 以追加模式持有句柄；close() 或上下文管理器退出时关闭。
        self._handle = self.path.open("a", encoding="utf-8")

    def write(self, record: dict) -> dict:
        """写入一条记录，自动补充 ``schema`` 与 ``timestamp``。"""
        payload = {"schema": RESULT_SCHEMA, **record}
        payload.setdefault("timestamp", _utc_now())
        self._handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        self._handle.write("\n")
        self._handle.flush()
        if self.fsync:
            os.fsync(self._handle.fileno())
        return payload

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()

    def __enter__(self) -> "ResultWriter":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def read_results(path) -> Iterable[dict]:
    """逐行读取结果文件，产出字典。"""
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)
