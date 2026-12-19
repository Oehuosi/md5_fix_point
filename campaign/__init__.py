"""社区协作遍历（campaign）协议与工具包。

只使用标准库，既可被主仓库代码导入，也可独立以脚本方式运行。
契约文档见 ``campaign/README.md`` 与 ``campaign/CONTRACTS.md``。
"""

from .protocol import (
    DEFAULT_HEARTBEAT_SECONDS,
    DEFAULT_LEASE_SECONDS,
    DEFAULT_SHARD_BITS,
    DOMAIN_SIZE,
    SHARD_COUNT,
    SHARD_SIZE,
)

__all__ = [
    "DEFAULT_HEARTBEAT_SECONDS",
    "DEFAULT_LEASE_SECONDS",
    "DEFAULT_SHARD_BITS",
    "DOMAIN_SIZE",
    "SHARD_COUNT",
    "SHARD_SIZE",
]
