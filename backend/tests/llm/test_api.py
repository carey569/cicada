"""``GET /api/v1/usage-stats``（HTTP 层，统一响应体、camelCase、错误码）。"""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from cicada.platform.config import Settings
from cicada.platform.db import Database
from cicada.platform.llm.module import build
from cicada.platform.llm.usage import LlmCall, SqlUsageRecorder
from cicada.platform.settings_store import SettingsStore
from tests.conftest import ClientFactory

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_startup_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """关掉后台的远程检查：它会实际嵌入一次 "ping" 并记账，干扰本月的统计。"""
    monkeypatch.setenv("CICADA_LLM_STARTUP_CHECK", "false")


def fake_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"models_config": BACKEND / "config" / "models.fake.yaml"})


async def seed(database: Database) -> None:
    recorder = SqlUsageRecorder(database.session_factory)
    common = {
        "purpose": "test",
        "provider": "fake",
        "status": "ok",
        "latency_ms": 5,
        "peak": False,
    }
    await recorder.record(
        LlmCall(
            kind="chat",
            role="agent",
            model="fake-chat",
            created_at=datetime(2026, 12, 3, 4, 0, tzinfo=UTC),
            cost_cny=Decimal("1.5"),
            input_tokens=1000,
            cache_hit_tokens=830,
            output_tokens=100,
            reasoning_tokens=40,
            **common,  # type: ignore[arg-type]
        )
    )
    await recorder.record(
        LlmCall(
            kind="asr",
            role="asr",
            model="fake-asr",
            created_at=datetime(2026, 12, 4, 4, 0, tzinfo=UTC),
            cost_cny=Decimal("0.25"),
            audio_ms=200_000,
            **common,  # type: ignore[arg-type]
        )
    )


async def test_usage_stats_for_month(
    client_factory: ClientFactory, settings: Settings, database: Database
) -> None:
    await seed(database)
    async with client_factory([build], settings_override=fake_settings(settings)) as client:
        response = await client.get("/api/v1/usage-stats", params={"month": "2026-12"})
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == "OK"
    assert body["requestId"]
    data = body["data"]
    assert data["month"] == "2026-12"
    assert data["timezone"] == "Asia/Shanghai"
    assert data["currency"] == "CNY"
    assert data["totalCost"] == "1.750000"
    assert data["cacheHitRate"] == 0.83
    agent, asr = data["byRole"]
    assert agent == {
        "role": "agent",
        "kind": "chat",
        "calls": 1,
        "errors": 0,
        "inputTokens": 1000,
        "cacheHitTokens": 830,
        "outputTokens": 100,
        "reasoningTokens": 40,
        "audioSeconds": 0,
        "cost": "1.500000",
    }
    assert asr["audioSeconds"] == 200
    assert asr["cost"] == "0.250000"
    assert data["daily"] == [
        {"date": "2026-12-03", "cost": "1.500000"},
        {"date": "2026-12-04", "cost": "0.250000"},
    ]
    roles = [s["role"] for s in data["modelStatus"]]
    assert roles == ["agent", "fast", "vision", "reflect", "embedding", "asr"]
    status = data["modelStatus"][0]
    assert status["provider"] == "fake"
    assert status["model"] == "fake-chat"
    assert status["status"] == "unchecked"
    assert "checkedAt" in status


async def test_usage_stats_defaults_to_current_month_in_user_timezone(
    client_factory: ClientFactory, settings: Settings, database: Database
) -> None:
    await SettingsStore(database.session_factory).set("user.timezone", "America/New_York")
    async with client_factory([build], settings_override=fake_settings(settings)) as client:
        response = await client.get("/api/v1/usage-stats")
    data = response.json()["data"]
    expected = datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m")
    assert data["month"] == expected
    assert data["timezone"] == "America/New_York"
    assert data["byRole"] == []
    assert data["daily"] == []
    assert data["totalCost"] == "0.000000"
    assert data["cacheHitRate"] is None


async def test_usage_stats_rejects_bad_month(
    client_factory: ClientFactory, settings: Settings
) -> None:
    async with client_factory([build], settings_override=fake_settings(settings)) as client:
        for month in ("2026-13", "2026-1", "abc"):
            response = await client.get("/api/v1/usage-stats", params={"month": month})
            assert response.status_code == 400
            assert response.json()["code"] == "INVALID_ARGUMENT"


async def test_startup_check_updates_model_status(
    client_factory: ClientFactory,
    settings: Settings,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CICADA_LLM_STARTUP_CHECK", "true")
    async with client_factory([build], settings_override=fake_settings(settings)) as client:
        for _ in range(50):
            response = await client.get("/api/v1/usage-stats")
            statuses = {s["status"] for s in response.json()["data"]["modelStatus"]}
            if statuses == {"ok"}:
                break
            await asyncio.sleep(0.02)
    assert statuses == {"ok"}
    embedding = next(r for r in response.json()["data"]["byRole"] if r["role"] == "embedding")
    assert embedding["calls"] == 1  # 启动检查实际嵌入了一次 "ping"，照常记账
