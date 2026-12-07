"""用量记录（真实数据库）：写 llm_calls、记录失败不影响调用、月度汇总的时区边界。"""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from cicada.platform.db import Database
from cicada.platform.llm.config import load_models_config
from cicada.platform.llm.router import ModelRouter
from cicada.platform.llm.types import CallContext, ChatRequest, UserMessage
from cicada.platform.llm.usage import (
    LlmCall,
    SqlUsageRecorder,
    UsageStatsReader,
    month_range,
)
from tests.fakes import FakeClock

BACKEND = Path(__file__).resolve().parents[2]
FAKE_CONFIG = BACKEND / "config" / "models.fake.yaml"


def fake_router(database: Database, clock: FakeClock) -> ModelRouter:
    config = load_models_config(FAKE_CONFIG, {}).config
    return ModelRouter(config, SqlUsageRecorder(database.session_factory), clock=clock)


def call_at(
    created_at: datetime, *, role: str = "agent", kind: str = "chat", **fields: object
) -> LlmCall:
    values: dict[str, object] = {
        "kind": kind,
        "role": role,
        "purpose": "test",
        "provider": "fake",
        "model": "fake-chat",
        "status": "ok",
        "latency_ms": 10,
        "peak": False,
        "created_at": created_at,
        "cost_cny": Decimal("0.100000"),
        "input_tokens": 100,
        "cache_hit_tokens": 60,
        "output_tokens": 10,
    }
    values.update(fields)
    return LlmCall(**values)  # type: ignore[arg-type]


async def test_router_writes_llm_calls(database: Database) -> None:
    clock = FakeClock(datetime(2026, 12, 7, 2, 0, tzinfo=UTC))  # 北京时间周一 10:00，高峰
    router = fake_router(database, clock)
    ctx = CallContext(
        purpose="assistant.step",
        conversation_id=11,
        turn_id=22,
        step=3,
        subject_type="conversation",
        subject_id="11",
    )
    await router.chat("agent").complete(ChatRequest(messages=(UserMessage("你好"),)), ctx)
    await router.asr().transcribe(b"x" * 10, "ogg_opus", CallContext(purpose="records.transcribe"))
    await router.aclose()
    async with database.transaction() as session:
        rows = (await session.execute(text("SELECT * FROM llm_calls ORDER BY id"))).mappings().all()
    chat, asr = rows
    assert chat["kind"] == "chat"
    assert chat["role"] == "agent"
    assert chat["purpose"] == "assistant.step"
    assert (chat["conversation_id"], chat["turn_id"], chat["step"]) == (11, 22, 3)
    assert (chat["subject_type"], chat["subject_id"]) == ("conversation", "11")
    assert chat["status"] == "ok"
    assert chat["finish_reason"] == "stop"
    assert chat["peak"] is True
    assert chat["input_tokens"] > 0
    assert chat["cost_cny"] > 0
    assert chat["created_at"] == clock.now()
    assert chat["provider_request_id"] == "fake-1"
    assert asr["kind"] == "asr"
    assert asr["audio_ms"] == 1000
    assert asr["cost_cny"] == Decimal("0.001250")  # 1 秒 × 4.5 元/小时


async def test_recorder_failure_does_not_break_the_call(caplog: pytest.LogCaptureFixture) -> None:
    broken = Database("postgresql+asyncpg://cicada:cicada@127.0.0.1:1/nowhere")
    try:
        router = fake_router(broken, FakeClock(datetime(2026, 12, 7, tzinfo=UTC)))
        result = await router.chat("fast").complete(
            ChatRequest(messages=(UserMessage("你好"),)), CallContext(purpose="t")
        )
        assert result.message.content
        assert "记录模型调用失败" in caplog.text
        await router.aclose()
    finally:
        await broken.dispose()


async def test_error_text_is_truncated(database: Database) -> None:
    recorder = SqlUsageRecorder(database.session_factory)
    await recorder.record(
        call_at(
            datetime(2026, 12, 7, tzinfo=UTC), status="error", error="错" * 5000, error_code="X"
        )
    )
    async with database.transaction() as session:
        error = (await session.execute(text("SELECT error FROM llm_calls"))).scalar_one()
    assert len(error) == 1000


def test_month_range_uses_user_timezone() -> None:
    span = month_range("2026-12", "Asia/Shanghai", datetime(2026, 1, 1, tzinfo=UTC))
    assert span.start_utc == datetime(2026, 11, 30, 16, 0, tzinfo=UTC)
    assert span.end_utc == datetime(2026, 12, 31, 16, 0, tzinfo=UTC)
    # 不给月份时取用户时区下的当月：UTC 11-30 17:00 已经是北京时间 12 月 1 日
    assert (
        month_range(None, "Asia/Shanghai", datetime(2026, 11, 30, 17, tzinfo=UTC)).month
        == "2026-12"
    )
    with pytest.raises(ValueError, match="YYYY-MM"):
        month_range("2026-13", "Asia/Shanghai", datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(ValueError, match="YYYY-MM"):
        month_range("202612", "Asia/Shanghai", datetime(2026, 1, 1, tzinfo=UTC))


async def test_monthly_summary_timezone_boundaries(database: Database) -> None:
    recorder = SqlUsageRecorder(database.session_factory)
    tz = "Asia/Shanghai"
    # 北京时间 11-30 23:59：算 11 月
    await recorder.record(call_at(datetime(2026, 11, 30, 15, 59, tzinfo=UTC)))
    # 北京时间 12-01 00:30：算 12 月（UTC 还是 11-30）
    await recorder.record(call_at(datetime(2026, 11, 30, 16, 30, tzinfo=UTC)))
    await recorder.record(
        call_at(datetime(2026, 12, 5, 3, 0, tzinfo=UTC), status="error", cost_cny=Decimal(0))
    )
    await recorder.record(
        call_at(
            datetime(2026, 12, 5, 4, 0, tzinfo=UTC),
            role="embedding",
            kind="embedding",
            input_tokens=500,
            cache_hit_tokens=None,
            output_tokens=None,
            cost_cny=Decimal("0.000145"),
        )
    )
    await recorder.record(
        call_at(
            datetime(2026, 12, 5, 5, 0, tzinfo=UTC),
            role="asr",
            kind="asr",
            input_tokens=None,
            cache_hit_tokens=None,
            output_tokens=None,
            audio_ms=90_500,
            cost_cny=Decimal("0.113125"),
        )
    )
    # 北京时间 2027-01-01 00:00：算 1 月
    await recorder.record(call_at(datetime(2026, 12, 31, 16, 0, tzinfo=UTC)))

    reader = UsageStatsReader(database.session_factory)
    now = datetime(2026, 12, 7, tzinfo=UTC)
    usage = await reader.monthly(month_range("2026-12", tz, now), tz)
    by_role = {(r.role, r.kind): r for r in usage.by_role}
    agent = by_role[("agent", "chat")]
    assert (agent.calls, agent.errors) == (2, 1)
    assert agent.input_tokens == 200
    assert agent.cache_hit_tokens == 120
    assert agent.cost == Decimal("0.100000")
    assert by_role[("asr", "asr")].audio_ms == 90_500
    assert by_role[("embedding", "embedding")].input_tokens == 500
    assert usage.total_cost == Decimal("0.213270")
    assert usage.cache_hit_rate == 0.6  # 只算对话类
    assert [(d.day, d.cost) for d in usage.daily] == [
        (date(2026, 12, 1), Decimal("0.100000")),
        (date(2026, 12, 5), Decimal("0.113270")),
    ]
    november = await reader.monthly(month_range("2026-11", tz, now), tz)
    assert sum(r.calls for r in november.by_role) == 1
    empty = await reader.monthly(month_range("2025-01", tz, now), tz)
    assert empty.by_role == []
    assert empty.cache_hit_rate is None
    assert empty.total_cost == 0
