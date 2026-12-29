"""高峰判定（按北京时间）与费用计算。"""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from cicada.platform.llm.pricing import PriceBook, compute_cost, is_peak, next_off_peak
from cicada.platform.llm.types import Usage
from tests.llm.support import (
    ARK_MODEL,
    VOLC_REALTIME_MODEL,
    ark_raw_config,
    load,
    raw_config,
    volc_realtime_raw_config,
)

BEIJING = timezone(timedelta(hours=8))
CONFIG = load()
TABLE = CONFIG.pricing.tables["deepseek-flash"]


def beijing(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """2026 年 12 月某天的北京时间（12 月 9 日是周三，12 月 12 日是周六）。"""
    return datetime(2026, 12, day, hour, minute, second, tzinfo=BEIJING)


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (beijing(9, 8, 59, 59), False),
        (beijing(9, 9, 0, 0), True),
        (beijing(9, 11, 59, 59), True),
        (beijing(9, 12, 0, 0), False),
        (beijing(9, 13, 59, 59), False),
        (beijing(9, 14, 0, 0), True),
        (beijing(9, 17, 59, 59), True),
        (beijing(9, 18, 0, 0), False),
        (beijing(12, 10, 0, 0), False),  # 周六
        (beijing(13, 15, 0, 0), False),  # 周日
    ],
)
def test_peak_boundaries(moment: datetime, expected: bool) -> None:
    assert is_peak(moment, TABLE, CONFIG.pricing) is expected


def test_peak_is_judged_in_beijing_time_not_utc() -> None:
    # UTC 周二 01:30 = 北京周二 09:30：高峰
    assert is_peak(datetime(2026, 12, 8, 1, 30, tzinfo=UTC), TABLE, CONFIG.pricing) is True
    # UTC 周五 23:30 = 北京周六 07:30：跨日到周六，不是高峰
    assert is_peak(datetime(2026, 12, 11, 23, 30, tzinfo=UTC), TABLE, CONFIG.pricing) is False
    # UTC 周日 22:00 = 北京周一 06:00：还没到高峰
    assert is_peak(datetime(2026, 12, 13, 22, 0, tzinfo=UTC), TABLE, CONFIG.pricing) is False
    # UTC 周日 18:00（周一北京 02:00）之后、UTC 周一 01:00 = 北京周一 09:00：高峰
    assert is_peak(datetime(2026, 12, 14, 1, 0, tzinfo=UTC), TABLE, CONFIG.pricing) is True


@pytest.mark.parametrize(
    ("moment", "expected"),
    [
        (beijing(9, 8, 59), beijing(9, 8, 59)),  # 不在高峰：原样返回
        (beijing(9, 9, 0), beijing(9, 12, 0)),
        (beijing(9, 11, 59, 59), beijing(9, 12, 0)),
        (beijing(9, 14, 30), beijing(9, 18, 0)),
        (beijing(12, 10, 0), beijing(12, 10, 0)),  # 周六
    ],
)
def test_next_off_peak(moment: datetime, expected: datetime) -> None:
    assert next_off_peak(moment, TABLE, CONFIG.pricing) == expected


def test_next_off_peak_keeps_timezone_and_skips_adjacent_windows() -> None:
    raw = raw_config()
    raw["pricing"]["peak_schedules"]["deepseek"].append(
        {"days": ["wed"], "start": "12:00", "end": "13:00"}
    )
    config = load(raw)
    table = config.pricing.tables["deepseek-flash"]
    utc_moment = beijing(9, 10).astimezone(UTC)
    result = next_off_peak(utc_moment, table, config.pricing)
    assert result == beijing(9, 13)
    assert result.tzinfo is UTC
    flat = CONFIG.pricing.tables["qwen3-embedding-8b"]
    assert next_off_peak(beijing(9, 10), flat, CONFIG.pricing) == beijing(9, 10)


def test_holiday_is_off_peak() -> None:
    raw = raw_config()
    raw["pricing"]["holidays"] = [date(2027, 1, 1)]
    config = load(raw)
    table = config.pricing.tables["deepseek-flash"]
    friday_new_year = datetime(2027, 1, 1, 10, 0, tzinfo=BEIJING)
    assert is_peak(friday_new_year, table, config.pricing) is False
    assert is_peak(friday_new_year + timedelta(days=3), table, config.pricing) is True  # 周一


def test_flat_table_and_missing_table_are_never_peak() -> None:
    flat = CONFIG.pricing.tables["qwen3-embedding-8b"]
    assert is_peak(beijing(9, 10), flat, CONFIG.pricing) is False
    assert is_peak(beijing(9, 10), None, CONFIG.pricing) is False


def test_chat_cost_with_cache_hits() -> None:
    usage = Usage(input_tokens=1_000_000, cache_hit_tokens=600_000, output_tokens=100_000)
    # 非高峰：60 万 × 0.02 + 40 万 × 1 + 10 万 × 4 = 0.012 + 0.4 + 0.4
    assert compute_cost("chat", TABLE, peak=False, usage=usage) == Decimal("0.812000")
    # 高峰价格翻倍
    assert compute_cost("chat", TABLE, peak=True, usage=usage) == Decimal("1.624000")


def test_chat_cost_without_cache_field_counts_all_as_miss() -> None:
    usage = Usage(input_tokens=1_000_000, cache_hit_tokens=None, output_tokens=0)
    assert compute_cost("chat", TABLE, peak=False, usage=usage) == Decimal("1.000000")


def test_cost_rounds_to_six_decimals() -> None:
    usage = Usage(input_tokens=1, cache_hit_tokens=0, output_tokens=1)
    assert compute_cost("chat", TABLE, peak=False, usage=usage) == Decimal("0.000005")


def test_embedding_and_asr_cost() -> None:
    book = PriceBook(CONFIG)
    assert book.cost(
        "siliconflow",
        "Qwen/Qwen3-Embedding-8B",
        "embedding",
        peak=False,
        usage=Usage(input_tokens=2_000_000),
    ) == Decimal("0.580000")
    assert book.cost(
        "volcengine-asr", "bigmodel", "asr", peak=False, audio_ms=3_600_000
    ) == Decimal("4.500000")
    assert book.cost("volcengine-asr", "bigmodel", "asr", peak=False, audio_ms=600_000) == Decimal(
        "0.750000"
    )


def test_volc_realtime_asr_cost() -> None:
    """豆包流式语音识别 2.0 按音频时长计费（1 元/小时）。"""
    book = PriceBook(load(volc_realtime_raw_config()))
    assert book.cost(
        "volcengine-asr-realtime", VOLC_REALTIME_MODEL, "asr", peak=False, audio_ms=3_600_000
    ) == Decimal("1.000000")
    assert book.cost(
        "volcengine-asr-realtime", VOLC_REALTIME_MODEL, "asr", peak=True, audio_ms=180_000
    ) == Decimal("0.050000")


def test_token_priced_asr_cost() -> None:
    """火山方舟的转写按 token 计费：时长不参与计算，没有用量记 0。"""
    book = PriceBook(load(ark_raw_config()))
    usage = Usage(input_tokens=1_000_000, cache_hit_tokens=0, output_tokens=500_000)
    assert book.cost("ark", ARK_MODEL, "asr", peak=True, usage=usage, audio_ms=60_000) == Decimal(
        "1.200000"
    )  # 1M × 0.2 + 0.5M × 2
    assert book.cost("ark", ARK_MODEL, "asr", peak=False, audio_ms=60_000) == 0


def test_no_pricing_or_no_usage_costs_zero() -> None:
    raw = raw_config()
    del raw["providers"]["deepseek"]["models"]["deepseek-flash"]["pricing"]
    book = PriceBook(load(raw))
    usage = Usage(input_tokens=1000, output_tokens=1000)
    assert book.cost("deepseek", "deepseek-flash", "chat", peak=True, usage=usage) == 0
    assert compute_cost("chat", TABLE, peak=True, usage=None) == 0
    assert compute_cost("asr", CONFIG.pricing.tables["volc-asr-flash"], peak=False) == 0


def test_price_book_peak_lookup() -> None:
    book = PriceBook(CONFIG)
    assert book.is_peak("deepseek", "deepseek-flash", beijing(9, 10)) is True
    assert book.is_peak("siliconflow", "Qwen/Qwen3-Embedding-8B", beijing(9, 10)) is False
    assert book.is_peak("nope", "x", beijing(9, 10)) is False
