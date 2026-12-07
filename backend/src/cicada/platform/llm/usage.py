"""用量记录与月度汇总（模型层详细设计 §9）。

- 每次真正发出的请求记一条 ``llm_calls``，用 platform 自己的短事务插入，不参与业务的 UnitOfWork。
- 记录失败只打告警日志，不影响业务调用的结果。
- ``error`` 只写异常类型和服务商返回的错误说明，不写请求内容。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cicada.platform.llm.pricing import ZERO, CallKind
from cicada.platform.llm.types import RoleName

logger = logging.getLogger(__name__)

_RECORD_TIMEOUT_SECONDS = 5.0
ERROR_TEXT_LIMIT = 1000


@dataclass(frozen=True)
class LlmCall:
    """``llm_calls`` 的一行。"""

    kind: CallKind
    role: RoleName
    purpose: str
    provider: str
    model: str
    status: Literal["ok", "error"]
    latency_ms: int
    peak: bool
    created_at: datetime
    """调用开始时刻（UTC）。"""
    cost_cny: Decimal = ZERO
    conversation_id: int | None = None
    turn_id: int | None = None
    step: int | None = None
    subject_type: str | None = None
    subject_id: str | None = None
    finish_reason: str | None = None
    input_tokens: int | None = None
    cache_hit_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    audio_ms: int | None = None
    ttft_ms: int | None = None
    request_id: str | None = None
    provider_request_id: str | None = None
    error_code: str | None = None
    error: str | None = None


class UsageRecorder(Protocol):
    """写 ``llm_calls`` 的端口。实现不能抛异常（失败只记日志）。"""

    async def record(self, call: LlmCall) -> None:
        """记一条调用。"""
        ...


_INSERT_SQL = text(
    """
    INSERT INTO llm_calls (
      kind, role, purpose, provider, model, conversation_id, turn_id, step, subject_type,
      subject_id, status, finish_reason, input_tokens, cache_hit_tokens, output_tokens,
      reasoning_tokens, audio_ms, latency_ms, ttft_ms, peak, cost_cny, request_id,
      provider_request_id, error_code, error, created_at
    ) VALUES (
      :kind, :role, :purpose, :provider, :model, :conversation_id, :turn_id, :step, :subject_type,
      :subject_id, :status, :finish_reason, :input_tokens, :cache_hit_tokens, :output_tokens,
      :reasoning_tokens, :audio_ms, :latency_ms, :ttft_ms, :peak, :cost_cny, :request_id,
      :provider_request_id, :error_code, :error, :created_at
    )
    """
)


class SqlUsageRecorder:
    """把调用记录插入 ``llm_calls``（每条一个短事务）。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def record(self, call: LlmCall) -> None:
        """插入一条；失败只打告警日志。"""
        params = asdict(call)
        if params["error"] is not None:
            params["error"] = str(params["error"])[:ERROR_TEXT_LIMIT]
        try:
            async with (
                asyncio.timeout(_RECORD_TIMEOUT_SECONDS),
                self._session_factory() as session,
                session.begin(),
            ):
                await session.execute(_INSERT_SQL, params)
        except (SQLAlchemyError, OSError):
            logger.warning(
                "记录模型调用失败（%s %s/%s）",
                call.purpose,
                call.provider,
                call.model,
                exc_info=True,
            )


@dataclass
class InMemoryUsageRecorder:
    """测试和 fake 路由用：把调用记录留在内存里。"""

    calls: list[LlmCall] = field(default_factory=list)

    async def record(self, call: LlmCall) -> None:
        """记下。"""
        self.calls.append(call)


# ---------------------------------------------------------------------------
# 月度汇总
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RoleUsage:
    """一个角色（+ 调用类型）一个月的用量。"""

    role: str
    kind: str
    calls: int
    errors: int
    input_tokens: int
    cache_hit_tokens: int
    output_tokens: int
    reasoning_tokens: int
    audio_ms: int
    cost: Decimal


@dataclass(frozen=True)
class DailyCost:
    """一天的花费（日期按用户时区）。"""

    day: date
    cost: Decimal


@dataclass(frozen=True)
class MonthlyUsage:
    """一个月的汇总。"""

    month: str
    timezone: str
    by_role: Sequence[RoleUsage]
    daily: Sequence[DailyCost]

    @property
    def total_cost(self) -> Decimal:
        """总花费。"""
        return sum((r.cost for r in self.by_role), ZERO)

    @property
    def cache_hit_rate(self) -> float | None:
        """对话类调用的缓存命中率；没有数据时为 None。"""
        chat = [r for r in self.by_role if r.kind == "chat"]
        total_in = sum(r.input_tokens for r in chat)
        if total_in <= 0:
            return None
        return round(sum(r.cache_hit_tokens for r in chat) / total_in, 4)


@dataclass(frozen=True)
class MonthRange:
    """一个自然月（按用户时区）在 UTC 下的起止。"""

    month: str
    start_utc: datetime
    end_utc: datetime


def month_range(month: str | None, timezone: str, now: datetime) -> MonthRange:
    """把 ``YYYY-MM``（None 表示 ``now`` 所在的月）按用户时区换算成 UTC 的左闭右开区间。

    Raises:
        ValueError: 月份格式不对。
    """
    tz = ZoneInfo(timezone)
    if month is None:
        local_now = now.astimezone(tz)
        year, mon = local_now.year, local_now.month
    else:
        parts = month.split("-")
        if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
            raise ValueError(f"月份格式应为 YYYY-MM：{month}")
        year, mon = int(parts[0]), int(parts[1])
        if not 1 <= mon <= 12:
            raise ValueError(f"月份格式应为 YYYY-MM：{month}")
    start = datetime(year, mon, 1, tzinfo=tz)
    end = (
        datetime(year + 1, 1, 1, tzinfo=tz) if mon == 12 else datetime(year, mon + 1, 1, tzinfo=tz)
    )
    return MonthRange(
        month=f"{year:04d}-{mon:02d}",
        start_utc=start.astimezone(UTC),
        end_utc=end.astimezone(UTC),
    )


_BY_ROLE_SQL = text(
    """
    SELECT role, kind,
           count(*)                                 AS calls,
           count(*) FILTER (WHERE status = 'error') AS errors,
           coalesce(sum(input_tokens), 0)           AS input_tokens,
           coalesce(sum(cache_hit_tokens), 0)       AS cache_hit_tokens,
           coalesce(sum(output_tokens), 0)          AS output_tokens,
           coalesce(sum(reasoning_tokens), 0)       AS reasoning_tokens,
           coalesce(sum(audio_ms), 0)               AS audio_ms,
           coalesce(sum(cost_cny), 0)               AS cost_cny
    FROM llm_calls
    WHERE created_at >= :start_utc AND created_at < :end_utc
    GROUP BY role, kind
    ORDER BY role, kind
    """
)

_DAILY_SQL = text(
    """
    SELECT (created_at AT TIME ZONE :tz)::date AS day, coalesce(sum(cost_cny), 0) AS cost_cny
    FROM llm_calls
    WHERE created_at >= :start_utc AND created_at < :end_utc
    GROUP BY day
    ORDER BY day
    """
)


class UsageStatsReader:
    """读 ``llm_calls`` 的月度汇总。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def monthly(self, span: MonthRange, timezone: str) -> MonthlyUsage:
        """按角色汇总和按天的花费。"""
        params = {"start_utc": span.start_utc, "end_utc": span.end_utc}
        async with self._session_factory() as session:
            by_role = [
                RoleUsage(
                    role=str(row.role),
                    kind=str(row.kind),
                    calls=int(row.calls),
                    errors=int(row.errors),
                    input_tokens=int(row.input_tokens),
                    cache_hit_tokens=int(row.cache_hit_tokens),
                    output_tokens=int(row.output_tokens),
                    reasoning_tokens=int(row.reasoning_tokens),
                    audio_ms=int(row.audio_ms),
                    cost=Decimal(row.cost_cny),
                )
                for row in await session.execute(_BY_ROLE_SQL, params)
            ]
            daily = [
                DailyCost(day=row.day, cost=Decimal(row.cost_cny))
                for row in await session.execute(_DAILY_SQL, {**params, "tz": timezone})
            ]
        return MonthlyUsage(month=span.month, timezone=timezone, by_role=by_role, daily=daily)


@dataclass(frozen=True)
class UsageReport:
    """``GET /usage-stats`` 的内容。"""

    usage: MonthlyUsage
    currency: str


class UsageStatsService:
    """月度汇总：月份边界按用户时区（``user.timezone``）计算，再换成 UTC 查询。"""

    def __init__(
        self,
        reader: UsageStatsReader,
        *,
        currency: str,
        now: Callable[[], datetime],
        timezone_name: Callable[[], Awaitable[str]],
    ) -> None:
        self._reader = reader
        self._currency = currency
        self._now = now
        self._timezone_name = timezone_name

    async def monthly(self, month: str | None) -> UsageReport:
        """一个月的汇总；``month`` 为 None 时取用户时区下的当月。

        Raises:
            ValueError: 月份格式不对。
        """
        timezone = await self._timezone_name()
        span = month_range(month, timezone, self._now())
        return UsageReport(
            usage=await self._reader.monthly(span, timezone), currency=self._currency
        )
