"""引用和提醒快照的 JSON 形式（``turns.citations``、``turns.reminder_refs``、导出文件）：
字段与 SSE ``citation`` / ``reminder`` 事件的 data 一致（camelCase，时间是 UTC 的 RFC 3339）。
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from ..domain.model import CitationRef, ReminderRef, Usage


def rfc3339(value: datetime) -> str:
    """UTC 的 RFC 3339（``Z`` 结尾）。"""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_rfc3339(value: object) -> datetime | None:
    """读回时间；不是合法时间时返回 None。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def citation_to_json(ref: CitationRef) -> dict[str, object]:
    """``{recordId, kind, title, snippet, createdAt}``。"""
    return {
        "recordId": ref.record_id,
        "kind": ref.kind,
        "title": ref.title,
        "snippet": ref.snippet,
        "createdAt": rfc3339(ref.created_at),
    }


def citation_from_json(data: Mapping[str, object]) -> CitationRef | None:
    """读回快照；缺字段时返回 None。"""
    created = parse_rfc3339(data.get("createdAt"))
    record_id = data.get("recordId")
    if created is None or not isinstance(record_id, str):
        return None
    return CitationRef(
        record_id=record_id,
        kind=str(data.get("kind") or ""),
        title=str(data.get("title") or ""),
        snippet=str(data.get("snippet") or ""),
        created_at=created,
    )


def reminder_to_json(ref: ReminderRef) -> dict[str, object]:
    """``{reminderId, title, nextFireAt, rrule}``。"""
    return {
        "reminderId": ref.reminder_id,
        "title": ref.title,
        "nextFireAt": None if ref.next_fire_at is None else rfc3339(ref.next_fire_at),
        "rrule": ref.rrule,
    }


def reminder_from_json(data: Mapping[str, object]) -> ReminderRef | None:
    """读回快照；缺字段时返回 None。"""
    reminder_id = data.get("reminderId")
    if not isinstance(reminder_id, str):
        return None
    rrule = data.get("rrule")
    return ReminderRef(
        reminder_id=reminder_id,
        title=str(data.get("title") or ""),
        next_fire_at=parse_rfc3339(data.get("nextFireAt")),
        rrule=rrule if isinstance(rrule, str) else None,
    )


def usage_to_json(usage: Usage, last_input_tokens: int | None = None) -> dict[str, object]:
    """``turns.usage`` / ``messages.usage``。"""
    data: dict[str, object] = {
        "inputTokens": usage.input_tokens,
        "cacheHitTokens": usage.cache_hit_tokens,
        "outputTokens": usage.output_tokens,
        "reasoningTokens": usage.reasoning_tokens,
    }
    if last_input_tokens is not None:
        data["lastInputTokens"] = last_input_tokens
    return data


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def usage_from_json(data: Mapping[str, object] | None) -> tuple[Usage, int]:
    """读回 (用量, 最后一次请求的输入 token 数)。"""
    if not data:
        return Usage(), 0
    usage = Usage(
        input_tokens=_int(data.get("inputTokens")),
        cache_hit_tokens=_int(data.get("cacheHitTokens")),
        output_tokens=_int(data.get("outputTokens")),
        reasoning_tokens=_int(data.get("reasoningTokens")),
    )
    return usage, _int(data.get("lastInputTokens"))
