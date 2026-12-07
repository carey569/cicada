"""登录限流的判定规则（输入是仓储查出的统计数）。

| 条件 | 结果 |
|---|---|
| 同一 IP 最近 1 分钟失败 ≥ 5 次 | 拒绝，等到窗口内最早一次失败满 1 分钟 |
| 同一 IP 最近 1 小时失败 ≥ 20 次 | 拒绝，直到最后一次失败后满 15 分钟 |
| 所有 IP 合计最近 1 小时失败 ≥ 100 次 | 放行，但每次登录先等几秒（只减速、不锁人） |

同一 IP 的统计只算该 IP 最近一次成功登录之后的失败（由仓储按此口径统计）。
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class AttemptStats:
    """限流需要的统计数。

    Attributes:
        ip_failures_1m: 该 IP 最近 1 分钟的失败次数。
        ip_oldest_failure_1m: 该 IP 最近 1 分钟内最早一次失败的时间。
        ip_failures_1h: 该 IP 最近 1 小时的失败次数。
        ip_last_failure_at: 该 IP 最近 1 小时内最后一次失败的时间。
        global_failures_1h: 所有 IP 最近 1 小时的失败次数。
    """

    ip_failures_1m: int = 0
    ip_oldest_failure_1m: datetime | None = None
    ip_failures_1h: int = 0
    ip_last_failure_at: datetime | None = None
    global_failures_1h: int = 0


@dataclass(frozen=True)
class ThrottleDecision:
    """限流判定结果。

    Attributes:
        allowed: 是否放行这次登录。
        retry_after_seconds: 拒绝时，多少秒后可以再试。
        slow_down: 放行但要先等一会儿（全局失败过多时）。
    """

    allowed: bool
    retry_after_seconds: int = 0
    slow_down: bool = False


class ThrottlePolicy:
    """登录限流规则。"""

    MINUTE_WINDOW = timedelta(minutes=1)
    HOUR_WINDOW = timedelta(hours=1)
    IP_PER_MINUTE = 5
    IP_PER_HOUR = 20
    IP_HOUR_LOCK = timedelta(minutes=15)
    GLOBAL_PER_HOUR = 100
    SLOW_DOWN_SECONDS = 3.0

    @classmethod
    def decide(cls, stats: AttemptStats, now: datetime) -> ThrottleDecision:
        """根据统计数判定这次登录是否放行。"""
        waits: list[timedelta] = []
        if stats.ip_failures_1m >= cls.IP_PER_MINUTE and stats.ip_oldest_failure_1m is not None:
            waits.append(stats.ip_oldest_failure_1m + cls.MINUTE_WINDOW - now)
        if stats.ip_failures_1h >= cls.IP_PER_HOUR and stats.ip_last_failure_at is not None:
            waits.append(stats.ip_last_failure_at + cls.IP_HOUR_LOCK - now)
        positive = [wait for wait in waits if wait > timedelta(0)]
        if positive:
            seconds = max(1, math.ceil(max(positive).total_seconds()))
            return ThrottleDecision(allowed=False, retry_after_seconds=seconds)
        return ThrottleDecision(
            allowed=True, slow_down=stats.global_failures_1h >= cls.GLOBAL_PER_HOUR
        )
