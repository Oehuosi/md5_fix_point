"""campaign 状态机、结果校验器与 PR 提案校验。

设计约束：
- 运行时零第三方依赖，仅标准库；
- 状态文件一一对应被触碰过的分片，不预分配整个定义域；
- 时间一律使用带时区的 UTC ISO 8601 字符串；
- 任何写入都先经过校验，再以原子替换落盘。

详细契约见 ``campaign/CONTRACTS.md``。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

# ---------------------------------------------------------------------------
# 常量与分片几何
# ---------------------------------------------------------------------------

STATE_SCHEMA = 1
RESULT_SCHEMA = 1
STATUS_SCHEMA = 1

DEFAULT_SHARD_BITS = 40
SHARD_SIZE = 1 << DEFAULT_SHARD_BITS
DOMAIN_BITS = 128
DOMAIN_SIZE = 1 << DOMAIN_BITS
SHARD_COUNT = 1 << (DOMAIN_BITS - DEFAULT_SHARD_BITS)

DEFAULT_HEARTBEAT_SECONDS = 2 * 3600
DEFAULT_LEASE_SECONDS = 6 * 3600

# 分片位宽必须让分片 id 至少能拆成目录前缀 + 文件名；默认 40 位对应 22 个 hex。
MIN_SHARD_BITS = 1
MAX_SHARD_BITS = 116

HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
HEX_RE = re.compile(r"^[0-9a-f]+$")
OWNER_MAX_LEN = 128
TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
RESULT_TYPES: dict[str, Callable[[dict[str, Any]], None]] = {}


class CampaignError(Exception):
    """campaign 协议的基类异常。"""


class ValidationError(CampaignError):
    """状态或结果记录不符合契约。"""


class ClaimError(CampaignError):
    """没有可领取的分片，或指定分片不可领取。"""


class LeaseLost(CampaignError):
    """当前节点已经失去分片租约。"""


class UnsupportedResultType(CampaignError):
    """结果类型未在注册表中定义。"""


# ---------------------------------------------------------------------------
# 时间与基础编码
# ---------------------------------------------------------------------------

def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def format_time(value: datetime | None = None) -> str:
    return _as_utc(value).isoformat(timespec="seconds")


def parse_time(text: str) -> datetime:
    if not isinstance(text, str) or not text:
        raise ValidationError("时间必须是 ISO 8601 字符串")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError(f"非法时间: {text!r}") from exc
    return _as_utc(parsed)


def format_index(value: int) -> str:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError("index 必须是整数")
    if value < 0 or value >= DOMAIN_SIZE:
        raise ValidationError(f"index 超出 128 位定义域: {value}")
    return f"{value:032x}"


def format_bound(value: int) -> str:
    """区间的右端点；允许 2^128，用 33 个 hex 字符表示。"""
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError("bound 必须是整数")
    if value < 0 or value > DOMAIN_SIZE:
        raise ValidationError(f"bound 超出定义域: {value}")
    if value == DOMAIN_SIZE:
        return "1" + "0" * 32
    return f"{value:032x}"


def parse_index(text: str, *, allow_domain_end: bool = False) -> int:
    if not isinstance(text, str):
        raise ValidationError("十六进制索引必须是字符串")
    if allow_domain_end and text == "1" + "0" * 32:
        return DOMAIN_SIZE
    if not HEX32_RE.fullmatch(text):
        raise ValidationError(f"索引必须是 32 位小写十六进制: {text!r}")
    return int(text, 16)


def parse_shard_text(text: str, shard_bits: int) -> int:
    if not isinstance(text, str):
        raise ValidationError("shard 必须是十六进制字符串")
    width = shard_hex_width(shard_bits)
    if len(text) != width or not HEX_RE.fullmatch(text):
        raise ValidationError(f"shard 必须是 {width} 位小写十六进制: {text!r}")
    value = int(text, 16)
    if value >= shard_count(shard_bits):
        raise ValidationError(f"shard 超出范围: {text!r}")
    return value


def shard_bits_checked(shard_bits: int) -> int:
    if not isinstance(shard_bits, int) or isinstance(shard_bits, bool):
        raise ValidationError("shard_bits 必须是整数")
    if not (MIN_SHARD_BITS <= shard_bits <= MAX_SHARD_BITS):
        raise ValidationError(
            f"shard_bits 必须在 [{MIN_SHARD_BITS}, {MAX_SHARD_BITS}] 内，收到 {shard_bits}"
        )
    return shard_bits


def shard_count(shard_bits: int = DEFAULT_SHARD_BITS) -> int:
    return 1 << (DOMAIN_BITS - shard_bits_checked(shard_bits))


def shard_size(shard_bits: int = DEFAULT_SHARD_BITS) -> int:
    shard_bits_checked(shard_bits)
    return 1 << shard_bits


def shard_hex_width(shard_bits: int = DEFAULT_SHARD_BITS) -> int:
    return (DOMAIN_BITS - shard_bits_checked(shard_bits) + 3) // 4


def shard_to_hex(shard_id: int, shard_bits: int = DEFAULT_SHARD_BITS) -> str:
    if not isinstance(shard_id, int) or isinstance(shard_id, bool):
        raise ValidationError("shard_id 必须是整数")
    if shard_id < 0 or shard_id >= shard_count(shard_bits):
        raise ValidationError(f"shard_id 超出范围: {shard_id}")
    return f"{shard_id:0{shard_hex_width(shard_bits)}x}"


def shard_id_for_index(index: int, shard_bits: int = DEFAULT_SHARD_BITS) -> int:
    if not isinstance(index, int) or isinstance(index, bool):
        raise ValidationError("index 必须是整数")
    if index < 0 or index >= DOMAIN_SIZE:
        raise ValidationError(f"index 超出定义域: {index}")
    return index >> shard_bits_checked(shard_bits)


def shard_range(shard_id: int, shard_bits: int = DEFAULT_SHARD_BITS) -> tuple[int, int]:
    if shard_id < 0 or shard_id >= shard_count(shard_bits):
        raise ValidationError(f"shard_id 超出范围: {shard_id}")
    start = shard_id << shard_bits
    end = (shard_id + 1) << shard_bits
    return start, end


def state_path(
    state_root: str | os.PathLike[str],
    shard_id: int,
    shard_bits: int = DEFAULT_SHARD_BITS,
) -> Path:
    text = shard_to_hex(shard_id, shard_bits)
    return Path(state_root) / "state" / "shards" / text[:2] / (text[2:] + ".json")


def result_path(state_root: str | os.PathLike[str], result_type: str, input_hex: str) -> Path:
    if not TYPE_RE.fullmatch(result_type):
        raise ValidationError(f"非法结果类型: {result_type!r}")
    validate_hex32(input_hex, "input")
    return Path(state_root) / "results" / result_type / (input_hex + ".json")


def validate_hex32(text: Any, name: str) -> str:
    if not isinstance(text, str) or not HEX32_RE.fullmatch(text):
        raise ValidationError(f"{name} 必须是 32 位小写十六进制字符串")
    return text


def validate_owner(owner: Any) -> str:
    if not isinstance(owner, str) or not owner.strip():
        raise ValidationError("owner 必须是非空字符串")
    if len(owner) > OWNER_MAX_LEN:
        raise ValidationError(f"owner 长度不能超过 {OWNER_MAX_LEN}")
    if any(ord(ch) < 32 or ch in "\r\n" for ch in owner):
        raise ValidationError("owner 不能包含控制字符")
    return owner


# ---------------------------------------------------------------------------
# MD5 与前缀分数
# ---------------------------------------------------------------------------

def md5_hex(text: str) -> str:
    """对 32 位 ASCII hex 文本求 MD5 hexdigest。"""
    return hashlib.md5(text.encode("ascii")).hexdigest()


def common_prefix(a: str, b: str) -> int:
    n = 0
    for left, right in zip(a, b):
        if left != right:
            break
        n += 1
    return n


# ---------------------------------------------------------------------------
# 原子写入与本地分片锁
# ---------------------------------------------------------------------------

def atomic_write_json(path: str | os.PathLike[str], payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


@contextmanager
def _shard_lock(
    state_root: str | os.PathLike[str],
    shard_id: int,
    shard_bits: int = DEFAULT_SHARD_BITS,
) -> Iterator[None]:
    """本地进程间互斥锁；Git 层面的冲突由 PR 校验与重试解决。"""
    lock_dir = Path(state_root) / "state" / ".locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_file = lock_dir / (shard_to_hex(shard_id, shard_bits) + ".lock")
    handle = open(lock_file, "a+", encoding="utf-8")
    fcntl_module = None
    try:
        try:
            import fcntl as fcntl_module  # type: ignore
            fcntl_module.flock(handle.fileno(), fcntl_module.LOCK_EX)
        except ImportError:
            fcntl_module = None
        yield
    finally:
        if fcntl_module is not None:
            try:
                fcntl_module.flock(handle.fileno(), fcntl_module.LOCK_UN)
            except OSError:
                pass
        handle.close()


def load_json(path: str | os.PathLike[str]) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"无法读取 JSON {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"JSON 顶层必须是对象: {path}")
    return data


# ---------------------------------------------------------------------------
# 状态记录
# ---------------------------------------------------------------------------

def _validate_best(best: Any) -> dict[str, Any] | None:
    if best is None:
        return None
    if not isinstance(best, dict):
        raise ValidationError("best 必须是对象或 null")
    score = best.get("score")
    if not isinstance(score, int) or isinstance(score, bool) or not (0 <= score <= 32):
        raise ValidationError("best.score 必须是 0..32 的整数")
    input_hex = best.get("input")
    digest = best.get("digest")
    if score == 0 and input_hex is None and digest is None:
        return best
    validate_hex32(input_hex, "best.input")
    validate_hex32(digest, "best.digest")
    actual_digest = md5_hex(input_hex)
    if digest != actual_digest:
        raise ValidationError("best.digest 与 MD5(best.input) 不一致")
    actual_score = common_prefix(input_hex, digest)
    if score != actual_score:
        raise ValidationError("best.score 与公共前缀长度不一致")
    return best


def _best_score(best: Any) -> int:
    if not isinstance(best, dict):
        return 0
    score = best.get("score")
    if isinstance(score, int) and not isinstance(score, bool):
        return score
    return 0


def _merge_best(existing: Any, incoming: Any) -> dict[str, Any] | None:
    _validate_best(existing)
    _validate_best(incoming)
    if incoming is None:
        return existing
    if existing is None or _best_score(incoming) > _best_score(existing):
        return incoming
    return existing


def make_best(score: int, input_hex: str | None, digest: str | None) -> dict[str, Any] | None:
    if score <= 0:
        return None
    best = {"score": score, "input": input_hex, "digest": digest}
    _validate_best(best)
    return best


def validate_state_record(
    record: Any,
    *,
    expected_shard_bits: int | None = None,
    expected_shard_id: int | None = None,
) -> dict[str, Any]:
    if not isinstance(record, dict):
        raise ValidationError("状态记录必须是 JSON 对象")
    if record.get("schema") != STATE_SCHEMA:
        raise ValidationError(f"状态 schema 必须为 {STATE_SCHEMA}")
    if record.get("kind") != "campaign_shard":
        raise ValidationError("状态 kind 必须为 campaign_shard")

    shard_bits = record.get("shard_bits", DEFAULT_SHARD_BITS)
    shard_bits_checked(shard_bits)
    if expected_shard_bits is not None and shard_bits != expected_shard_bits:
        raise ValidationError(
            f"shard_bits 不匹配: 期望 {expected_shard_bits}，收到 {shard_bits}"
        )

    shard_text = record.get("shard")
    shard_id = parse_shard_text(shard_text, shard_bits)
    if expected_shard_id is not None and shard_id != expected_shard_id:
        raise ValidationError(
            f"shard 字段与路径不一致: 期望 {expected_shard_id}，收到 {shard_id}"
        )

    start_expected, end_expected = shard_range(shard_id, shard_bits)
    start = parse_index(record.get("start"))
    end = parse_index(record.get("end"), allow_domain_end=True)
    if start != start_expected or end != end_expected:
        raise ValidationError("start/end 与 shard/shard_bits 不一致")

    next_index = parse_index(record.get("next_index"), allow_domain_end=True)
    if next_index < start or next_index > end:
        raise ValidationError("next_index 超出分片区间")

    status = record.get("status")
    if status not in ("claimed", "done", "released"):
        raise ValidationError(f"非法状态: {status!r}")

    validate_owner(record.get("owner"))
    parse_time(record.get("updated_at"))

    if status == "claimed":
        if "lease_until" not in record or record.get("lease_until") is None:
            raise ValidationError("claimed 状态必须包含 lease_until")
        lease_until = parse_time(record["lease_until"])
        if lease_until <= parse_time(record["updated_at"]):
            raise ValidationError("claimed 状态的 lease_until 必须晚于 updated_at")
    elif status == "done":
        if next_index != end:
            raise ValidationError("done 状态的 next_index 必须等于 end")
        if record.get("lease_until") is not None:
            parse_time(record["lease_until"])
    else:  # released
        if record.get("lease_until") is not None:
            parse_time(record["lease_until"])

    if "backend" in record and record["backend"] is not None:
        if not isinstance(record["backend"], str):
            raise ValidationError("backend 必须是字符串")
    _validate_best(record.get("best"))
    return record


def load_state_file(
    path: str | os.PathLike[str],
    *,
    expected_shard_bits: int | None = None,
) -> dict[str, Any]:
    record = load_json(path)
    validate_state_record(record, expected_shard_bits=expected_shard_bits)
    # 路径必须与记录内的 shard/shard_bits 一致。
    shard_bits = record.get("shard_bits", DEFAULT_SHARD_BITS)
    shard_id = parse_shard_text(record["shard"], shard_bits)
    expected_path = state_path(Path(path).parents[3], shard_id, shard_bits)
    if Path(path).resolve() != expected_path.resolve():
        raise ValidationError(f"状态文件路径与 shard 不一致: {path}")
    return record


def load_state(
    state_root: str | os.PathLike[str],
    shard_id: int,
    shard_bits: int = DEFAULT_SHARD_BITS,
) -> dict[str, Any] | None:
    path = state_path(state_root, shard_id, shard_bits)
    if not path.exists():
        return None
    return load_state_file(path, expected_shard_bits=shard_bits)


def iter_state_files(state_root: str | os.PathLike[str]) -> Iterator[Path]:
    root = Path(state_root) / "state" / "shards"
    if not root.exists():
        return
    yield from sorted(root.glob("*/*.json"))


def _lease_expired(record: dict[str, Any], now: datetime) -> bool:
    if record.get("status") != "claimed":
        return False
    return parse_time(record["lease_until"]) <= now


def _is_eligible(record: dict[str, Any] | None, now: datetime) -> bool:
    if record is None:
        return True
    status = record["status"]
    if status == "released":
        return True
    if status == "claimed":
        return parse_time(record["lease_until"]) <= now
    return False


def find_owned_claim(
    state_root: str | os.PathLike[str],
    owner: str,
    *,
    shard_bits: int = DEFAULT_SHARD_BITS,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    validate_owner(owner)
    now_dt = _as_utc(now)
    matches: list[dict[str, Any]] = []
    for path in iter_state_files(state_root):
        try:
            record = load_state_file(path, expected_shard_bits=shard_bits)
        except ValidationError:
            continue
        if record["status"] != "claimed":
            continue
        if record["owner"] != owner:
            continue
        if parse_time(record["lease_until"]) <= now_dt:
            continue
        matches.append(record)
    if not matches:
        return None
    matches.sort(key=lambda rec: parse_shard_text(rec["shard"], shard_bits))
    return matches[0]


def _claim_under_lock(
    state_root: str | os.PathLike[str],
    shard_id: int,
    shard_bits: int,
    owner: str,
    lease_seconds: int,
    now: datetime,
) -> dict[str, Any]:
    path = state_path(state_root, shard_id, shard_bits)
    existing = load_state(state_root, shard_id, shard_bits)
    if not _is_eligible(existing, now):
        raise ClaimError(f"分片 {shard_to_hex(shard_id, shard_bits)} 当前不可领取")

    start, end = shard_range(shard_id, shard_bits)
    if existing is None:
        next_index = start
        best = None
    else:
        next_index = parse_index(existing["next_index"], allow_domain_end=True)
        if next_index < start or next_index > end:
            raise ValidationError("已有状态的 next_index 越界")
        best = existing.get("best")

    record: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "kind": "campaign_shard",
        "shard": shard_to_hex(shard_id, shard_bits),
        "shard_bits": shard_bits,
        "start": format_index(start),
        "end": format_bound(end),
        "next_index": format_bound(next_index) if next_index == DOMAIN_SIZE else format_index(next_index),
        "status": "claimed",
        "owner": owner,
        "updated_at": format_time(now),
        "lease_until": format_time(now + timedelta(seconds=lease_seconds)),
    }
    if best is not None:
        record["best"] = best
    validate_state_record(record, expected_shard_bits=shard_bits, expected_shard_id=shard_id)
    atomic_write_json(path, record)
    return record


def _lease_seconds_checked(value: int) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValidationError("lease_seconds 必须是正整数")
    return value


def claim_shard(
    state_root: str | os.PathLike[str],
    owner: str,
    *,
    policy: str = "lowest",
    shard: int | None = None,
    shard_bits: int = DEFAULT_SHARD_BITS,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
    resume_own: bool = False,
    max_random_attempts: int = 10000,
) -> dict[str, Any]:
    """领取一个分片；允许非顺序选择，不预分配全空间。

    policy:
    - ``lowest``：从 shard 0 起找第一个空闲/已释放/租约过期的分片；
    - ``random``：在全体分片 id 中随机探测，适合分散社区节点负载。
    """
    validate_owner(owner)
    shard_bits_checked(shard_bits)
    _lease_seconds_checked(lease_seconds)
    now_dt = _as_utc(now)

    if resume_own:
        owned = find_owned_claim(state_root, owner, shard_bits=shard_bits, now=now_dt)
        if owned is not None:
            shard_id = parse_shard_text(owned["shard"], shard_bits)
            with _shard_lock(state_root, shard_id, shard_bits):
                current = load_state(state_root, shard_id, shard_bits)
                if (
                    current is not None
                    and current["status"] == "claimed"
                    and current["owner"] == owner
                    and parse_time(current["lease_until"]) > now_dt
                ):
                    return current

    if shard is not None:
        shard_bits_checked(shard_bits)
        if isinstance(shard, str):
            shard_id = parse_shard_text(shard, shard_bits)
        else:
            if not isinstance(shard, int) or isinstance(shard, bool):
                raise ValidationError("shard 必须是整数或十六进制字符串")
            if shard < 0 or shard >= shard_count(shard_bits):
                raise ValidationError(f"shard 超出范围: {shard}")
            shard_id = shard
        with _shard_lock(state_root, shard_id, shard_bits):
            return _claim_under_lock(
                state_root, shard_id, shard_bits, owner, lease_seconds, now_dt
            )

    if policy == "lowest":
        total = shard_count(shard_bits)
        for shard_id in range(total):
            path = state_path(state_root, shard_id, shard_bits)
            if not path.exists():
                with _shard_lock(state_root, shard_id, shard_bits):
                    current = load_state(state_root, shard_id, shard_bits)
                    if _is_eligible(current, now_dt):
                        return _claim_under_lock(
                            state_root, shard_id, shard_bits, owner, lease_seconds, now_dt
                        )
                continue
            with _shard_lock(state_root, shard_id, shard_bits):
                current = load_state(state_root, shard_id, shard_bits)
                if _is_eligible(current, now_dt):
                    return _claim_under_lock(
                        state_root, shard_id, shard_bits, owner, lease_seconds, now_dt
                    )
        raise ClaimError("所有分片都已完成或正在被占用")

    if policy == "random":
        rng = random.SystemRandom()
        total = shard_count(shard_bits)
        for _ in range(max_random_attempts):
            shard_id = rng.randrange(total)
            with _shard_lock(state_root, shard_id, shard_bits):
                current = load_state(state_root, shard_id, shard_bits)
                if _is_eligible(current, now_dt):
                    return _claim_under_lock(
                        state_root, shard_id, shard_bits, owner, lease_seconds, now_dt
                    )
        raise ClaimError("随机策略在尝试上限内没有找到可领取分片")

    raise ValidationError(f"未知分片选择策略: {policy!r}")


def heartbeat_shard(
    state_root: str | os.PathLike[str],
    shard_id: int,
    owner: str,
    next_index: int,
    *,
    shard_bits: int = DEFAULT_SHARD_BITS,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: datetime | None = None,
    best: dict[str, Any] | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    validate_owner(owner)
    shard_bits_checked(shard_bits)
    _lease_seconds_checked(lease_seconds)
    now_dt = _as_utc(now)
    with _shard_lock(state_root, shard_id, shard_bits):
        record = load_state(state_root, shard_id, shard_bits)
        if record is None:
            raise LeaseLost("分片状态不存在")
        if record["status"] != "claimed" or record["owner"] != owner:
            raise LeaseLost("分片已不属于当前 owner")
        if parse_time(record["lease_until"]) <= now_dt:
            raise LeaseLost("租约已经过期")
        start, end = shard_range(shard_id, shard_bits)
        current_next = parse_index(record["next_index"])
        if not isinstance(next_index, int) or isinstance(next_index, bool):
            raise ValidationError("next_index 必须是整数")
        if next_index < start or next_index > end:
            raise ValidationError("next_index 超出分片区间")
        if next_index < current_next:
            raise ValidationError("next_index 不能回退")
        new_best = _merge_best(record.get("best"), best)
        record["next_index"] = format_bound(next_index) if next_index == DOMAIN_SIZE else format_index(next_index)
        record["updated_at"] = format_time(now_dt)
        record["lease_until"] = format_time(now_dt + timedelta(seconds=lease_seconds))
        if new_best is not None:
            record["best"] = new_best
        if backend is not None:
            record["backend"] = backend
        validate_state_record(record, expected_shard_bits=shard_bits, expected_shard_id=shard_id)
        atomic_write_json(state_path(state_root, shard_id, shard_bits), record)
        return record


def finish_shard(
    state_root: str | os.PathLike[str],
    shard_id: int,
    owner: str,
    *,
    shard_bits: int = DEFAULT_SHARD_BITS,
    now: datetime | None = None,
    best: dict[str, Any] | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    validate_owner(owner)
    shard_bits_checked(shard_bits)
    now_dt = _as_utc(now)
    with _shard_lock(state_root, shard_id, shard_bits):
        record = load_state(state_root, shard_id, shard_bits)
        if record is None:
            raise LeaseLost("分片状态不存在")
        if record["status"] != "claimed" or record["owner"] != owner:
            raise LeaseLost("分片已不属于当前 owner，无法标记完成")
        _, end = shard_range(shard_id, shard_bits)
        new_best = _merge_best(record.get("best"), best)
        record["status"] = "done"
        record["next_index"] = format_bound(end) if end == DOMAIN_SIZE else format_index(end)
        record["updated_at"] = format_time(now_dt)
        record["finished_at"] = format_time(now_dt)
        record.pop("lease_until", None)
        if new_best is not None:
            record["best"] = new_best
        if backend is not None:
            record["backend"] = backend
        validate_state_record(record, expected_shard_bits=shard_bits, expected_shard_id=shard_id)
        atomic_write_json(state_path(state_root, shard_id, shard_bits), record)
        return record


def release_shard(
    state_root: str | os.PathLike[str],
    shard_id: int,
    owner: str,
    *,
    shard_bits: int = DEFAULT_SHARD_BITS,
    now: datetime | None = None,
    next_index: int | None = None,
    best: dict[str, Any] | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    validate_owner(owner)
    shard_bits_checked(shard_bits)
    now_dt = _as_utc(now)
    with _shard_lock(state_root, shard_id, shard_bits):
        record = load_state(state_root, shard_id, shard_bits)
        if record is None:
            raise LeaseLost("分片状态不存在")
        if record["status"] != "claimed" or record["owner"] != owner:
            raise LeaseLost("分片已不属于当前 owner，无法释放")
        start, end = shard_range(shard_id, shard_bits)
        current_next = parse_index(record["next_index"])
        if next_index is None:
            next_index = current_next
        if not isinstance(next_index, int) or isinstance(next_index, bool):
            raise ValidationError("next_index 必须是整数")
        if next_index < start or next_index > end or next_index < current_next:
            raise ValidationError("释放时的 next_index 必须在 [当前进度, end] 内")
        new_best = _merge_best(record.get("best"), best)
        record["status"] = "released"
        record["next_index"] = format_bound(next_index) if next_index == DOMAIN_SIZE else format_index(next_index)
        record["updated_at"] = format_time(now_dt)
        record["released_at"] = format_time(now_dt)
        record.pop("lease_until", None)
        if new_best is not None:
            record["best"] = new_best
        if backend is not None:
            record["backend"] = backend
        validate_state_record(record, expected_shard_bits=shard_bits, expected_shard_id=shard_id)
        atomic_write_json(state_path(state_root, shard_id, shard_bits), record)
        return record


# ---------------------------------------------------------------------------
# 结果记录与校验器
# ---------------------------------------------------------------------------

def _require_common_result(record: dict[str, Any]) -> tuple[str, str, str]:
    if not isinstance(record, dict):
        raise ValidationError("结果记录必须是 JSON 对象")
    if record.get("schema") != RESULT_SCHEMA:
        raise ValidationError(f"结果 schema 必须为 {RESULT_SCHEMA}")
    if record.get("kind") != "campaign_result":
        raise ValidationError("结果 kind 必须为 campaign_result")
    result_type = record.get("type")
    if not isinstance(result_type, str) or not TYPE_RE.fullmatch(result_type):
        raise ValidationError("结果 type 非法")
    input_hex = validate_hex32(record.get("input"), "input")
    digest = validate_hex32(record.get("digest"), "digest")
    validate_owner(record.get("owner"))
    parse_time(record.get("timestamp"))
    if "backend" in record and record["backend"] is not None:
        if not isinstance(record["backend"], str):
            raise ValidationError("backend 必须是字符串")
    if "shard" in record and record["shard"] is not None:
        if not isinstance(record["shard"], str) or not re.fullmatch(r"[0-9a-f]{1,64}", record["shard"]):
            raise ValidationError("shard 字段格式非法")
    if "index_hex" in record and record["index_hex"] is not None:
        validate_hex32(record["index_hex"], "index_hex")
    actual = md5_hex(input_hex)
    if digest != actual:
        raise ValidationError("digest 与 MD5(input) 不一致")
    return result_type, input_hex, digest


def _verify_prefix_match(record: dict[str, Any]) -> None:
    _, input_hex, digest = _require_common_result(record)
    target_k = record.get("target_k")
    score = record.get("score")
    for name, value in (("target_k", target_k), ("score", score)):
        if not isinstance(value, int) or isinstance(value, bool) or not (0 <= value <= 32):
            raise ValidationError(f"{name} 必须是 0..32 的整数")
    if target_k < 1:
        raise ValidationError("target_k 必须 >= 1")
    actual_score = common_prefix(input_hex, digest)
    if score != actual_score:
        raise ValidationError("score 与公共前缀长度不一致")
    if score < target_k:
        raise ValidationError("score 未达到 target_k")


def _verify_fixed_point(record: dict[str, Any]) -> None:
    _, input_hex, digest = _require_common_result(record)
    if input_hex != digest:
        raise ValidationError("fixed_point 要求 input == digest")


def _verify_digest_equals_reverse(record: dict[str, Any]) -> None:
    _, input_hex, digest = _require_common_result(record)
    if digest != input_hex[::-1]:
        raise ValidationError("digest_equals_reverse 要求 digest == reverse(input)")


def register_result_type(name: str, verifier: Callable[[dict[str, Any]], None]) -> None:
    if not isinstance(name, str) or not TYPE_RE.fullmatch(name):
        raise ValidationError(f"非法结果类型名: {name!r}")
    if not callable(verifier):
        raise ValidationError("verifier 必须可调用")
    RESULT_TYPES[name] = verifier


def validate_result_record(record: dict[str, Any]) -> dict[str, Any]:
    result_type, _, _ = _require_common_result(record)
    verifier = RESULT_TYPES.get(result_type)
    if verifier is None:
        raise UnsupportedResultType(f"未知结果类型: {result_type!r}")
    verifier(record)
    return record


register_result_type("prefix_match", _verify_prefix_match)
register_result_type("fixed_point", _verify_fixed_point)
register_result_type("digest_equals_reverse", _verify_digest_equals_reverse)


def make_result_record(
    result_type: str,
    *,
    input_hex: str,
    digest: str | None = None,
    owner: str,
    backend: str | None = None,
    shard: str | None = None,
    index: int | None = None,
    timestamp: datetime | None = None,
    **extra: Any,
) -> dict[str, Any]:
    validate_hex32(input_hex, "input")
    digest_value = md5_hex(input_hex) if digest is None else validate_hex32(digest, "digest")
    record: dict[str, Any] = {
        "schema": RESULT_SCHEMA,
        "kind": "campaign_result",
        "type": result_type,
        "input": input_hex,
        "digest": digest_value,
        "owner": owner,
        "timestamp": format_time(timestamp),
    }
    if backend is not None:
        record["backend"] = backend
    if shard is not None:
        record["shard"] = shard
    if index is not None:
        record["index_hex"] = format_index(index)
    record.update(extra)
    validate_result_record(record)
    return record


def write_result(
    state_root: str | os.PathLike[str],
    record: dict[str, Any],
) -> tuple[Path, bool]:
    """写入结果；同一 (type, input) 只保留第一份，返回 (路径, 是否新建)。"""
    validate_result_record(record)
    path = result_path(state_root, record["type"], record["input"])
    if path.exists():
        existing = load_result_file(path)
        if existing["type"] != record["type"] or existing["input"] != record["input"]:
            raise ValidationError(f"结果路径冲突: {path}")
        return path, False
    atomic_write_json(path, record)
    return path, True


def load_result_file(path: str | os.PathLike[str]) -> dict[str, Any]:
    record = load_json(path)
    validate_result_record(record)
    result_type = record["type"]
    input_hex = record["input"]
    expected = result_path(Path(path).parents[2], result_type, input_hex)
    if Path(path).resolve() != expected.resolve():
        raise ValidationError(f"结果文件路径与记录不一致: {path}")
    return record


def iter_result_files(state_root: str | os.PathLike[str]) -> Iterator[Path]:
    root = Path(state_root) / "results"
    if not root.exists():
        return
    yield from sorted(root.glob("*/*.json"))


def scan_result_errors(state_root: str | os.PathLike[str]) -> list[str]:
    errors: list[str] = []
    for path in iter_result_files(state_root):
        try:
            load_result_file(path)
        except CampaignError as exc:
            errors.append(f"{path}: {exc}")
    return errors


# ---------------------------------------------------------------------------
# 状态根/提案校验与状态报告
# ---------------------------------------------------------------------------

def validate_state_root_errors(
    state_root: str | os.PathLike[str],
    *,
    shard_bits: int | None = None,
) -> list[str]:
    errors: list[str] = []
    for path in iter_state_files(state_root):
        try:
            load_state_file(path, expected_shard_bits=shard_bits)
        except CampaignError as exc:
            errors.append(f"{path}: {exc}")
    errors.extend(scan_result_errors(state_root))
    return errors


def _same_best_ok(base_best: Any, head_best: Any) -> bool:
    base_score = _best_score(base_best)
    head_score = _best_score(head_best)
    if head_score < base_score:
        return False
    if head_score == base_score and base_score > 0:
        if not isinstance(head_best, dict) or not isinstance(base_best, dict):
            return False
        return (
            head_best.get("input") == base_best.get("input")
            and head_best.get("digest") == base_best.get("digest")
        )
    return True


def _next_index(record: dict[str, Any]) -> int:
    return parse_index(record["next_index"], allow_domain_end=True)


def validate_proposal(
    base_root: str | os.PathLike[str],
    head_root: str | os.PathLike[str],
    *,
    now: datetime | None = None,
) -> list[str]:
    """校验 base -> head 的状态/结果增量是否满足契约。

    返回错误列表；空列表表示提案合法。
    """
    errors: list[str] = []
    now_dt = _as_utc(now)

    head_states: dict[str, dict[str, Any]] = {}
    base_states: dict[str, dict[str, Any]] = {}

    def _collect(root: str | os.PathLike[str], label: str) -> dict[str, dict[str, Any]]:
        collected: dict[str, dict[str, Any]] = {}
        for path in iter_state_files(root):
            rel = path.relative_to(Path(root) / "state" / "shards").as_posix()
            try:
                collected[rel] = load_state_file(path)
            except CampaignError as exc:
                errors.append(f"{label} 状态非法 {rel}: {exc}")
        return collected

    base_states = _collect(base_root, "base")
    head_states = _collect(head_root, "head")

    for rel, base_rec in base_states.items():
        head_rec = head_states.get(rel)
        if head_rec is None:
            errors.append(f"不允许删除状态文件: {rel}")
            continue
        if base_rec == head_rec:
            continue
        if base_rec["status"] == "done":
            errors.append(f"done 状态不可修改: {rel}")
            continue
        if base_rec["status"] == "claimed":
            if head_rec["owner"] == base_rec["owner"]:
                if _next_index(head_rec) < _next_index(base_rec):
                    errors.append(f"next_index 回退: {rel}")
                if head_rec["status"] == "done" and _next_index(head_rec) != parse_index(
                    head_rec["end"], allow_domain_end=True
                ):
                    errors.append(f"done 状态 next_index 必须等于 end: {rel}")
                if not _same_best_ok(base_rec.get("best"), head_rec.get("best")):
                    errors.append(f"best 不得回退或被替换: {rel}")
            else:
                if not _lease_expired(base_rec, now_dt):
                    errors.append(f"租约未过期，不能由其他 owner 接管: {rel}")
                else:
                    if head_rec["status"] != "claimed":
                        errors.append(f"接管后的状态必须是 claimed: {rel}")
                    if _next_index(head_rec) < _next_index(base_rec):
                        errors.append(f"接管时 next_index 回退: {rel}")
                    if not _same_best_ok(base_rec.get("best"), head_rec.get("best")):
                        errors.append(f"接管时 best 回退或被替换: {rel}")
        elif base_rec["status"] == "released":
            if head_rec["status"] != "claimed":
                errors.append(f"released 分片只能被重新领取为 claimed: {rel}")
            if _next_index(head_rec) < _next_index(base_rec):
                errors.append(f"重新领取时 next_index 回退: {rel}")
            if not _same_best_ok(base_rec.get("best"), head_rec.get("best")):
                errors.append(f"重新领取时 best 回退或被替换: {rel}")
        else:
            errors.append(f"未知 base 状态: {rel}")

    for rel, head_rec in head_states.items():
        if rel in base_states:
            continue
        if head_rec["status"] not in ("claimed", "done"):
            errors.append(f"新增状态必须是 claimed 或 done: {rel}")
        if head_rec["status"] == "done" and _next_index(head_rec) != parse_index(
            head_rec["end"], allow_domain_end=True
        ):
            errors.append(f"新增 done 状态 next_index 必须等于 end: {rel}")

    # 结果：只允许新增，不允许修改或删除。
    base_results: dict[str, dict[str, Any]] = {}
    head_results: dict[str, dict[str, Any]] = {}
    for label, root, bucket in (
        ("base", base_root, base_results),
        ("head", head_root, head_results),
    ):
        for path in iter_result_files(root):
            rel = path.relative_to(Path(root) / "results").as_posix()
            try:
                bucket[rel] = load_result_file(path)
            except CampaignError as exc:
                errors.append(f"{label} 结果非法 {rel}: {exc}")
    for rel, base_rec in base_results.items():
        if rel not in head_results:
            errors.append(f"不允许删除结果文件: {rel}")
        elif head_results[rel] != base_rec:
            errors.append(f"结果文件不可修改: {rel}")

    return errors


ALLOWED_STATE_PR_RE = re.compile(
    r"^campaign/state/shards/[0-9a-f]{2}/[0-9a-f]+\.json$"
)
ALLOWED_RESULT_PR_RE = re.compile(
    r"^campaign/results/[a-z][a-z0-9_]*/[0-9a-f]{32}\.json$"
)


def _tree_snapshot(root: str | os.PathLike[str]) -> dict[str, tuple[str, object]]:
    """对仓库树做只读快照，用于校验 PR 只改动允许的数据路径。"""
    base = Path(root)
    if not base.is_dir():
        raise ValidationError(f"目录不存在: {root}")
    snapshot: dict[str, tuple[str, object]] = {}
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = sorted(
            name for name in dirnames if name not in (".git", ".locks", "__pycache__")
        )
        for name in sorted(filenames):
            path = Path(dirpath) / name
            rel = path.relative_to(base).as_posix()
            if rel == ".git" or rel.endswith(".pyc"):
                continue
            try:
                st = path.lstat()
            except OSError as exc:
                raise ValidationError(f"无法读取 {rel}: {exc}") from exc
            if stat.S_ISLNK(st.st_mode):
                snapshot[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                digest = hashlib.sha256()
                try:
                    with open(path, "rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                except OSError as exc:
                    raise ValidationError(f"无法读取 {rel}: {exc}") from exc
                snapshot[rel] = ("file", digest.hexdigest())
            else:
                snapshot[rel] = ("other", st.st_mode)
    return snapshot


def validate_repo_paths(
    base_root: str | os.PathLike[str],
    head_root: str | os.PathLike[str],
) -> list[str]:
    """校验 base -> head 整个仓库的改动路径是否全部位于 campaign 数据目录。

    允许：``campaign/state/shards/<2hex>/<hex>.json`` 与
    ``campaign/results/<type>/<32hex>.json``。
    其他任何新增/修改/删除（代码、文档、workflow、配置等）都会被拒绝。
    """
    errors: list[str] = []
    try:
        base = _tree_snapshot(base_root)
        head = _tree_snapshot(head_root)
    except ValidationError as exc:
        return [str(exc)]
    changed = sorted(
        (set(base) ^ set(head))
        | {path for path in set(base) & set(head) if base[path] != head[path]}
    )
    for rel in changed:
        if ALLOWED_STATE_PR_RE.fullmatch(rel):
            continue
        if ALLOWED_RESULT_PR_RE.fullmatch(rel):
            continue
        errors.append(f"PR 不允许修改 campaign 数据目录之外的路径: {rel}")
    return errors


def status_report(
    state_root: str | os.PathLike[str],
    *,
    shard_bits: int = DEFAULT_SHARD_BITS,
    now: datetime | None = None,
) -> dict[str, Any]:
    shard_bits_checked(shard_bits)
    now_dt = _as_utc(now)
    counts = {"done": 0, "claimed": 0, "expired": 0, "released": 0}
    claimed_active: list[dict[str, Any]] = []
    claimed_expired: list[dict[str, Any]] = []
    released: list[dict[str, Any]] = []
    done_shards: list[int] = []
    errors: list[str] = []
    seen_ids: set[int] = set()

    for path in iter_state_files(state_root):
        try:
            record = load_state_file(path, expected_shard_bits=shard_bits)
        except CampaignError as exc:
            errors.append(f"{path}: {exc}")
            continue
        shard_id = parse_shard_text(record["shard"], shard_bits)
        seen_ids.add(shard_id)
        status = record["status"]
        summary = {
            "shard": record["shard"],
            "status": status,
            "owner": record["owner"],
            "next_index": record["next_index"],
            "start": record["start"],
            "end": record["end"],
            "updated_at": record["updated_at"],
        }
        if status == "claimed":
            if parse_time(record["lease_until"]) <= now_dt:
                counts["expired"] += 1
                summary["lease_until"] = record["lease_until"]
                claimed_expired.append(summary)
            else:
                counts["claimed"] += 1
                summary["lease_until"] = record["lease_until"]
                claimed_active.append(summary)
        elif status == "released":
            counts["released"] += 1
            released.append(summary)
        else:
            counts["done"] += 1
            done_shards.append(shard_id)

    done_shards.sort()
    coverage: list[dict[str, Any]] = []
    if done_shards:
        run_start = prev = done_shards[0]
        for sid in done_shards[1:]:
            if sid == prev + 1:
                prev = sid
                continue
            start, end = shard_range(run_start, shard_bits)
            coverage.append(
                {
                    "first_shard": shard_to_hex(run_start, shard_bits),
                    "last_shard": shard_to_hex(prev, shard_bits),
                    "start": format_index(start),
                    "end": format_bound(end),
                    "shards": prev - run_start + 1,
                }
            )
            run_start = prev = sid
        start, end = shard_range(run_start, shard_bits)
        coverage.append(
            {
                "first_shard": shard_to_hex(run_start, shard_bits),
                "last_shard": shard_to_hex(prev, shard_bits),
                "start": format_index(start),
                "end": format_bound(end),
                "shards": prev - run_start + 1,
            }
        )

    # 最低可领取分片：跳过 done 与有效 claimed，遇到缺失/released/expired 即返回。
    next_candidate = None
    active_ids = {
        shard_id
        for shard_id, summary in (
            (parse_shard_text(item["shard"], shard_bits), item)
            for item in claimed_active
        )
    }
    released_or_expired = {
        parse_shard_text(item["shard"], shard_bits) for item in released + claimed_expired
    }
    done_set = set(done_shards)
    total = shard_count(shard_bits)
    sid = 0
    while sid < total:
        if sid in released_or_expired or (sid not in done_set and sid not in active_ids):
            start, end = shard_range(sid, shard_bits)
            next_candidate = {
                "shard": shard_to_hex(sid, shard_bits),
                "start": format_index(start),
                "end": format_bound(end),
            }
            break
        sid += 1

    result_counts: dict[str, int] = {}
    result_errors = scan_result_errors(state_root)
    for path in iter_result_files(state_root):
        try:
            record = load_result_file(path)
        except CampaignError:
            continue
        result_counts[record["type"]] = result_counts.get(record["type"], 0) + 1

    return {
        "schema": STATUS_SCHEMA,
        "kind": "campaign_status",
        "generated_at": format_time(now_dt),
        "shard_bits": shard_bits,
        "counts": counts,
        "done_shards": [shard_to_hex(sid, shard_bits) for sid in done_shards],
        "coverage": coverage,
        "claimed": claimed_active,
        "expired": claimed_expired,
        "released": released,
        "next_candidate": next_candidate,
        "results": {"total": sum(result_counts.values()), "by_type": result_counts},
        "errors": errors + result_errors,
    }
