"""加工流水线阶段 3：标题、摘要、标签、提醒意图（详细设计 §7）。

适配器负责 JSON 校验；这里负责用例层的业务校验、标签复用、提醒意图分组和兜底结果。
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from ..domain.model import (
    Record,
    RecordKind,
    RecordWarning,
    normalize_tags,
    reuse_vocabulary,
)
from ..domain.reminder_rules import ReminderPlan, plan_reminders
from .config import RecordsConfig
from .ports import Enrichment, EnrichmentRequest

MAX_TITLE_CHARS = 30
MAX_TAGS = 5
SUMMARY_MIN_CONTENT = 300
ELISION = "\n……（中略）……\n"


@dataclass(frozen=True)
class EnrichmentOutcome:
    """校验后要写进记录的加工结果。"""

    title: str
    summary: str
    tags: list[str]
    plan: ReminderPlan = field(default_factory=ReminderPlan)
    warnings: list[str] = field(default_factory=list)


def excerpt_for_model(content: str, head: int, tail: int) -> str:
    """正文太长时只给模型看开头和结尾，中间用「……（中略）……」连接。"""
    if len(content) <= head + tail:
        return content
    return content[:head] + ELISION + content[-tail:]


def build_request(
    record: Record,
    *,
    vocabulary: Sequence[str],
    now_local: datetime,
    timezone: str,
    config: RecordsConfig,
) -> EnrichmentRequest | None:
    """组装加工请求；附言和正文都为空（静音、只存文件且无附言）时返回 None，不调用模型。"""
    note = record.note().strip()
    if record.kind is RecordKind.TEXT:
        content = (record.content if record.content is not None else record.raw_text).strip()
    else:
        content = (record.content or "").strip()
    if not note and not content:
        return None
    return EnrichmentRequest(
        kind=record.kind,
        note=note,
        content=excerpt_for_model(content, config.enrich_head_chars, config.enrich_tail_chars),
        content_total_chars=len(content),
        now_local=now_local,
        timezone=timezone,
        tag_vocabulary=list(vocabulary),
    )


def fallback_outcome(record: Record, *, failed: bool) -> EnrichmentOutcome:
    """兜底：标题取可检索文本第一行；没有摘要、标签和提醒意图。失败时加 ``enrich_failed``。"""
    return EnrichmentOutcome(
        title=record.fallback_title(),
        summary="",
        tags=[],
        warnings=[RecordWarning.ENRICH_FAILED] if failed else [],
    )


def validate_enrichment(
    record: Record,
    enrichment: Enrichment,
    *,
    vocabulary: Sequence[str],
    now: datetime,
    config: RecordsConfig,
) -> EnrichmentOutcome:
    """用例层校验：标题长度、短正文不要摘要、标签规范化和复用、提醒意图分组。"""
    title = " ".join(enrichment.title.split())[:MAX_TITLE_CHARS] or record.fallback_title()
    content = record.content if record.content is not None else record.raw_text
    summary = "" if len(content) <= SUMMARY_MIN_CONTENT else enrichment.summary.strip()
    tags = reuse_vocabulary(normalize_tags(enrichment.tags), vocabulary)[:MAX_TAGS]
    plan = plan_reminders(
        record.kind,
        enrichment.reminder_intents,
        now=now,
        policy=config.reminder_policy,
        already_created=[r.fingerprint for r in record.reminders_created],
    )
    return EnrichmentOutcome(title=title, summary=summary, tags=tags, plan=plan)
