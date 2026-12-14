"""高峰判定与费用计算（模型层详细设计 §9.3）。

- 高峰判定取调用**开始**时刻，换算到 ``pricing.timezone``（北京时间）；节假日不算高峰；
  时段左闭右开（``09:00 ≤ t < 12:00``）。价格表没有 ``schedule`` 时一律按 ``flat`` 计价。
- 费用用 ``Decimal`` 计算，保留 6 位小数。没有用量或没有价格时记 0。
- 计价方式看价格表的 ``unit``：``per_audio_hour`` 按音频时长（火山引擎极速版）；``per_million_tokens``
  按 token，语音转写也可以按 token 计（火山方舟的对话模型转写：输入含音频 token，输出是转写文字）。
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from cicada.platform.llm.config import WEEKDAYS, ModelsConfig, PriceSet, Pricing, PricingTable
from cicada.platform.llm.types import Usage

CallKind = Literal["chat", "embedding", "asr"]

_MILLION = Decimal(1_000_000)
_MS_PER_HOUR = Decimal(3_600_000)
COST_QUANTUM = Decimal("0.000001")
ZERO = Decimal("0.000000")


def is_peak(at: datetime, table: PricingTable | None, pricing: Pricing) -> bool:
    """``at``（带时区）是否落在 ``table`` 引用的高峰时段内。"""
    if table is None or table.schedule is None:
        return False
    if at.tzinfo is None:
        raise ValueError("高峰判定需要带时区的时间")
    local = at.astimezone(ZoneInfo(pricing.timezone))
    if local.date() in pricing.holidays:
        return False
    weekday = WEEKDAYS[local.weekday()]
    moment = local.time().replace(tzinfo=None)
    return any(
        weekday in window.days and window.start <= moment < window.end
        for window in pricing.peak_schedules.get(table.schedule, [])
    )


def next_off_peak(at: datetime, table: PricingTable | None, pricing: Pricing) -> datetime:
    """``at`` 不在高峰时返回 ``at``；在高峰时返回所在高峰时段结束的时刻（相邻的时段一并跳过）。

    用来把可以晚点做的模型调用（如补传的历史照片）排到非高峰时段。返回值与 ``at`` 同时区。
    """
    if at.tzinfo is None:
        raise ValueError("高峰判定需要带时区的时间")
    if table is None or table.schedule is None:
        return at
    zone = ZoneInfo(pricing.timezone)
    windows = pricing.peak_schedules.get(table.schedule, [])
    moment = at
    for _ in range(len(windows) + 1):
        if not is_peak(moment, table, pricing):
            return moment
        local = moment.astimezone(zone)
        weekday = WEEKDAYS[local.weekday()]
        now_time = local.time().replace(tzinfo=None)
        end = max(
            window.end
            for window in windows
            if weekday in window.days and window.start <= now_time < window.end
        )
        moment = datetime.combine(local.date(), end, tzinfo=zone).astimezone(at.tzinfo)
    return moment


def _prices(table: PricingTable, peak: bool) -> PriceSet | None:
    if table.schedule is None:
        return table.flat
    return table.peak if peak else table.off_peak


def _price(value: Decimal | None) -> Decimal:
    return value if value is not None else Decimal(0)


def compute_cost(
    kind: CallKind,
    table: PricingTable | None,
    *,
    peak: bool,
    usage: Usage | None = None,
    audio_ms: int | None = None,
) -> Decimal:
    """计算一次调用的费用（元，6 位小数）。

    Args:
        kind: 调用类型。
        table: 模型的价格表；None 表示没有配置价格，费用记 0。
        peak: 是否高峰（不分时段的表忽略）。
        usage: token 用量（对话、嵌入、按 token 计费的语音转写）。
        audio_ms: 语音时长（毫秒，``per_audio_hour`` 的表用）。
    """
    if table is None:
        return ZERO
    prices = _prices(table, peak)
    if prices is None:
        return ZERO
    if table.unit == "per_audio_hour":
        if not audio_ms:
            return ZERO
        cost = Decimal(audio_ms) / _MS_PER_HOUR * _price(prices.audio_hour)
    elif usage is None:
        return ZERO
    elif kind == "embedding":
        cost = Decimal(usage.input_tokens or 0) * _price(prices.input) / _MILLION
    else:
        total_in = usage.input_tokens or 0
        hit = min(usage.cache_hit_tokens or 0, total_in)
        miss_price = _price(
            prices.input_cache_miss if prices.input_cache_miss is not None else prices.input
        )
        hit_price = prices.input_cache_hit if prices.input_cache_hit is not None else miss_price
        cost = (
            Decimal(hit) * hit_price
            + Decimal(total_in - hit) * miss_price
            + Decimal(usage.output_tokens or 0) * _price(prices.output)
        ) / _MILLION
    return cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


class PriceBook:
    """按 provider + 模型查价格表，判定高峰、计算费用。"""

    def __init__(self, config: ModelsConfig) -> None:
        self._config = config

    @property
    def pricing(self) -> Pricing:
        """价格配置。"""
        return self._config.pricing

    def table_for(self, provider: str, model: str) -> PricingTable | None:
        """模型的价格表；没有配置时为 None。"""
        spec = self._config.providers.get(provider)
        if spec is None or model not in spec.models:
            return None
        key = spec.models[model].pricing
        return self._config.pricing.tables.get(key) if key is not None else None

    def is_peak(self, provider: str, model: str, at: datetime) -> bool:
        """调用开始时刻是否处于该模型的高峰时段。"""
        return is_peak(at, self.table_for(provider, model), self._config.pricing)

    def next_off_peak(self, provider: str, model: str, at: datetime) -> datetime:
        """从 ``at`` 起该模型最早的非高峰时刻（``at`` 不在高峰时就是 ``at``）。"""
        return next_off_peak(at, self.table_for(provider, model), self._config.pricing)

    def cost(
        self,
        provider: str,
        model: str,
        kind: CallKind,
        *,
        peak: bool,
        usage: Usage | None = None,
        audio_ms: int | None = None,
    ) -> Decimal:
        """一次调用的费用。"""
        return compute_cost(
            kind, self.table_for(provider, model), peak=peak, usage=usage, audio_ms=audio_ms
        )
