"""后端注册表与选择逻辑。"""

from __future__ import annotations

from functools import lru_cache

from .base import Backend
from .python import PythonBackend

__all__ = [
    "Backend",
    "PythonBackend",
    "available_backends",
    "get_backend",
    "register_backend",
]

_REGISTRY: dict[str, type[Backend]] = {
    PythonBackend.name: PythonBackend,
}

#: ``--backend auto`` 时按优先级尝试的后端；初版只有 Python。
_AUTO_PRIORITY = ("python",)


def register_backend(cls: type[Backend]) -> type[Backend]:
    """注册一个后端类（也可用作装饰器）。"""
    if not getattr(cls, "name", None) or cls.name == "base":
        raise ValueError("后端类必须有唯一的 name 属性")
    _REGISTRY[cls.name] = cls
    return cls


def available_backends() -> list[str]:
    """返回当前环境可用的后端名（已排序）。"""
    get_backend.cache_clear()
    return sorted(
        name for name, cls in _REGISTRY.items() if cls.is_available()
    )


@lru_cache(maxsize=None)
def _resolve(name: str) -> type[Backend]:
    if name == "auto":
        for candidate in _AUTO_PRIORITY:
            cls = _REGISTRY.get(candidate)
            if cls is not None and cls.is_available():
                return cls
        raise RuntimeError("没有可用的计算后端")
    try:
        cls = _REGISTRY[name]
    except KeyError:
        raise ValueError(
            f"未知后端 {name!r}；可用：{', '.join(available_backends())}"
        ) from None
    if not cls.is_available():
        raise RuntimeError(f"后端 {name!r} 在当前环境不可用")
    return cls


@lru_cache(maxsize=None)
def get_backend(name: str = "auto") -> Backend:
    """按名字取后端实例（带缓存）。``auto`` 选取优先级最高的可用后端。"""
    return _resolve(name)()
