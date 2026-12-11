"""断点续跑。

部署机可能被抢占、超时或主动中断，因此每一轮搜索都必须能把进度
落盘，并在重启后从断点继续，且续跑结果与"一口气跑完"完全一致。

检查点格式是单个 UTF-8 JSON 文件；写入采用"临时文件 + ``os.replace``"
的原子替换，避免中断时留下半个文件。真正的确定性来自搜索本身——
候选序列由 ``(index, mode, seed)`` 唯一确定，检查点只记录
``next_index`` 等游标。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

__all__ = ["Checkpoint", "CHECKPOINT_SCHEMA"]

CHECKPOINT_SCHEMA = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Checkpoint:
    """一个 JSON 检查点文件的读写封装。"""

    def __init__(self, path) -> None:
        self.path = Path(path)

    @property
    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> dict:
        """读取检查点；文件不存在时抛 :class:`FileNotFoundError`。"""
        with self.path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def try_load(self) -> Optional[dict]:
        """读取检查点；不存在时返回 ``None``。"""
        try:
            return self.load()
        except FileNotFoundError:
            return None

    def save(self, state: dict) -> dict:
        """原子地写入检查点，返回实际落盘的完整内容。"""
        payload = dict(state)
        payload.setdefault("schema", CHECKPOINT_SCHEMA)
        payload["updated_at"] = _utc_now()

        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)
        return payload

    def clear(self) -> None:
        """删除检查点（不存在则忽略）。"""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
