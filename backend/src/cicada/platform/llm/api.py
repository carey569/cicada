"""``GET /api/v1/usage-stats``：模型调用量、花费和各角色的模型状态（模型层详细设计 §9.4）。

用量统计属于运维信息，不属于任何业务领域，路由放在 platform/llm（共用约定第 10 节第 15 条）。
需要登录（由鉴权中间件统一保证）。
"""

import datetime as dt
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from cicada.platform.api import ApiError, ApiModel, ApiResponse, ok
from cicada.platform.llm.health import ModelHealth, RoleStatus
from cicada.platform.llm.pricing import COST_QUANTUM
from cicada.platform.llm.usage import UsageReport, UsageStatsService

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


def _money(value: Decimal) -> str:
    return str(value.quantize(COST_QUANTUM))


class RoleUsageOut(ApiModel):
    """一个角色（+ 调用类型）本月的用量。"""

    role: str = Field(description="角色：agent、fast、vision、reflect、embedding、asr")
    kind: str = Field(description="调用类型：chat、embedding、asr")
    calls: int = Field(description="调用次数（每次真正发出的请求算一次）")
    errors: int = Field(description="失败次数")
    input_tokens: int
    cache_hit_tokens: int
    output_tokens: int = Field(description="输出 token，含思考 token")
    reasoning_tokens: int
    audio_seconds: int = Field(description="语音时长（秒）")
    cost: str = Field(description="花费（元），Decimal 字符串")


class DailyCostOut(ApiModel):
    """一天的花费。"""

    date: dt.date = Field(description="日期（用户时区）")
    cost: str = Field(description="花费（元），Decimal 字符串")


class ModelStatusOut(ApiModel):
    """一个角色的模型状态（来自启动检查和最近一次真实调用）。"""

    role: str
    provider: str
    model: str
    status: RoleStatus = Field(
        description="ok、unchecked、model_missing、unreachable、auth_failed、dimension_mismatch"
    )
    checked_at: dt.datetime | None = Field(description="最近一次更新状态的时间")
    detail: str | None = Field(None, description="出错时的说明")


class UsageStatsOut(ApiModel):
    """一个月的模型调用量和花费。"""

    month: str = Field(description="YYYY-MM")
    timezone: str = Field(description="月份和日期按这个时区划分（user.timezone）")
    currency: str
    total_cost: str = Field(description="本月总花费（元），Decimal 字符串")
    cache_hit_rate: float | None = Field(description="对话类调用的缓存命中率；没有数据时为 null")
    by_role: list[RoleUsageOut]
    daily: list[DailyCostOut]
    model_status: list[ModelStatusOut]


def to_out(report: UsageReport, health: ModelHealth) -> UsageStatsOut:
    """汇总结果 → 响应模型。"""
    usage = report.usage
    return UsageStatsOut(
        month=usage.month,
        timezone=usage.timezone,
        currency=report.currency,
        total_cost=_money(usage.total_cost),
        cache_hit_rate=usage.cache_hit_rate,
        by_role=[
            RoleUsageOut(
                role=r.role,
                kind=r.kind,
                calls=r.calls,
                errors=r.errors,
                input_tokens=r.input_tokens,
                cache_hit_tokens=r.cache_hit_tokens,
                output_tokens=r.output_tokens,
                reasoning_tokens=r.reasoning_tokens,
                audio_seconds=round(r.audio_ms / 1000),
                cost=_money(r.cost),
            )
            for r in usage.by_role
        ],
        daily=[DailyCostOut(date=d.day, cost=_money(d.cost)) for d in usage.daily],
        model_status=[
            ModelStatusOut(
                role=h.role,
                provider=h.provider,
                model=h.model,
                status=h.status,
                checked_at=h.checked_at,
                detail=h.detail,
            )
            for h in health.snapshot()
        ],
    )


def build_usage_router(service: UsageStatsService, health: ModelHealth) -> APIRouter:
    """``/usage-stats`` 路由（组合根统一加 ``/api/v1`` 前缀）。"""
    router = APIRouter(prefix="/usage-stats", tags=["usage"])

    @router.get(
        "",
        response_model=ApiResponse[UsageStatsOut],
        summary="模型调用量和花费",
        description="按月汇总（月份边界按用户时区），并返回各角色的模型状态。",
    )
    async def get_usage_stats(
        month: Annotated[
            str | None,
            Query(pattern=MONTH_PATTERN, description="月份 YYYY-MM；默认当月（用户时区）"),
        ] = None,
    ) -> JSONResponse:
        try:
            report = await service.monthly(month)
        except ValueError as err:
            raise ApiError(400, "INVALID_ARGUMENT", str(err)) from err
        return ok(to_out(report, health))

    return router
