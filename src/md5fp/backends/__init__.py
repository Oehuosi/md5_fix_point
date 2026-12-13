"""后端注册表、选择与校验。

``auto`` 选择规则：在可用后端中按 ``priority`` 从高到低取第一个，
同优先级按名字排序，保证选择结果确定。
"""

from __future__ import annotations

from functools import lru_cache

from .base import Backend
from .python import PythonBackend

__all__ = [
    "Backend",
    "PythonBackend",
    "available_backends",
    "backend_infos",
    "get_backend",
    "register_backend",
    "validate_backend",
]

_REGISTRY: dict[str, type[Backend]] = {
    PythonBackend.name: PythonBackend,
}


def register_backend(cls: type[Backend]) -> type[Backend]:
    """注册一个后端类（也可用作装饰器）。"""
    if not getattr(cls, "name", None) or cls.name == "base":
        raise ValueError("后端类必须有唯一的 name 属性")
    _REGISTRY[cls.name] = cls
    _resolve.cache_clear()
    get_backend.cache_clear()
    return cls


def available_backends() -> list[str]:
    """返回当前环境可用的后端名（已排序）。"""
    return sorted(name for name, cls in _REGISTRY.items() if cls.is_available())


def backend_infos() -> list[dict]:
    """返回所有可用后端的元数据，按名字排序。"""
    return [
        cls().info()
        for name, cls in sorted(_REGISTRY.items())
        if cls.is_available()
    ]


def _auto_candidates() -> list[type[Backend]]:
    candidates = [cls for cls in _REGISTRY.values() if cls.is_available()]
    candidates.sort(key=lambda cls: (-cls.priority, cls.name))
    return candidates


@lru_cache(maxsize=None)
def _resolve(name: str) -> type[Backend]:
    if name == "auto":
        candidates = _auto_candidates()
        if not candidates:
            raise RuntimeError("没有可用的计算后端")
        return candidates[0]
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


def validate_backend(name: str = "auto", samples=None) -> bool:
    """校验指定后端与标准库逐字节一致。"""
    return get_backend(name).validate(samples)


def _register_native_backends() -> None:
    """把已构建的原生共享库注册为后端；找不到库时静默跳过。"""
    for module_name, class_name in (
        ("native_c", "NativeCBackend"),
        ("native_cpp", "NativeCppBackend"),
        ("native_rust", "NativeRustBackend"),
    ):
        try:
            module = __import__(f"{__name__}.{module_name}", fromlist=[class_name])
            backend_cls = getattr(module, class_name)
        except Exception:  # pragma: no cover - 导入失败时不影响其他后端
            continue
        if backend_cls.is_available():
            _REGISTRY[backend_cls.name] = backend_cls


def _register_opencl_backend() -> None:
    """若 OpenCL 运行时与设备可用，注册 ``opencl`` 后端。"""
    try:
        from .opencl import OpenCLBackend
    except Exception:  # pragma: no cover - 导入失败时静默跳过
        return
    if OpenCLBackend.is_available():
        _REGISTRY[OpenCLBackend.name] = OpenCLBackend


def _register_vulkan_backend() -> None:
    """若 Vulkan shim 可用，注册 ``vulkan`` 后端。"""
    try:
        from .vulkan import VulkanBackend
    except Exception:  # pragma: no cover - 导入失败时静默跳过
        return
    if VulkanBackend.is_available():
        _REGISTRY[VulkanBackend.name] = VulkanBackend


_register_native_backends()
_register_opencl_backend()
_register_vulkan_backend()
