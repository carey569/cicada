"""记录接口响应模型校验（含 reflection 来源的 insight 记录）。"""

from datetime import UTC, datetime

from cicada.records.adapters.api.schemas import RecordOut
from cicada.records.app.views import RecordView
from cicada.records.domain.model import ProcessingStatus, RecordKind, RecordOrigin


def test_record_out_accepts_reflection_insight() -> None:
    """每日回顾生成的 insight/reflection 记录应能正常序列化为 RecordOut。"""
    now = datetime(2026, 12, 27, 14, 30, tzinfo=UTC)
    view = RecordView(
        id=42,
        kind=RecordKind.INSIGHT,
        origin=RecordOrigin.REFLECTION,
        raw_text="# 今日小结",
        note="",
        source_url=None,
        has_file=False,
        file=None,
        title="2026-12-27 每日回顾",
        summary="今日共记下 3 条内容",
        tags=["每日回顾"],
        status=ProcessingStatus.READY,
        warnings=[],
        error=None,
        retryable=False,
        reminders=[],
        reminder_suggestions=[],
        captured_at=now,
        created_at=now,
        processed_at=now,
        taken_at=None,
        album=None,
    )
    out = RecordOut.from_view(view)
    assert out.kind == "insight"
    assert out.origin == "reflection"
