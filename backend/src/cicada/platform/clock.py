"""统一的 UTC 时间来源。

各领域在自己的 ``app/ports.py`` 里定义 ``Clock`` 端口（``def now(self) -> datetime``），
组合根注入这里的 ``SystemClock``；测试里换成固定时间的假时钟。
"""

from datetime import UTC, datetime
from typing import Protocol


def utcnow() -> datetime:
    """返回带时区的当前 UTC 时间。"""
    return datetime.now(UTC)


class Clock(Protocol):
    """平台组件使用的时钟端口。"""

    def now(self) -> datetime:
        """返回带时区的当前 UTC 时间。"""
        ...


class SystemClock:
    """读取系统时间的时钟。"""

    def now(self) -> datetime:
        """返回带时区的当前 UTC 时间。"""
        return utcnow()
