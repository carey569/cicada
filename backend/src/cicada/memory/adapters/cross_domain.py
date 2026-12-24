"""memory 跨领域与用户设置适配器（调用导出用例，不跨领域写表）。"""

import logging
from collections.abc import Awaitable
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cicada.memory.app.ports import (
    ConversationTurnText,
    EvolutionLogEntry,
    SourceRecord,
)
from cicada.platform.modules import ExportRegistry
from cicada.platform.settings_store import SettingsStore

logger = logging.getLogger(__name__)


class SettingsUserContext:
    """从平台 ``settings`` 表读取用户时区。"""

    def __init__(self, store: SettingsStore) -> None:
        self._store = store

    async def timezone(self) -> ZoneInfo:
        """返回用户时区，默认 ``Asia/Shanghai``。"""
        name = await self._store.timezone_name()
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("Asia/Shanghai")


class RecordsSourceAdapter:
    """经 ``records.get_record`` 导出读取单条记录内容。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def get(self, record_id: int) -> SourceRecord | None:
        """不存在或已删除返回 None。"""
        getter = self._exports.get("records", "get_record")
        if not callable(getter):
            return None
        try:
            res = getter(record_id)
            if not isinstance(res, Awaitable):
                return None
            detail = await res
        except Exception:
            return None
        rec = getattr(detail, "record", None)
        if rec is None:
            return None
        kind_obj = getattr(rec, "kind", "")
        kind_val = str(getattr(kind_obj, "value", kind_obj))
        captured_at = getattr(rec, "captured_at", None)
        if not isinstance(captured_at, datetime):
            return None
        return SourceRecord(
            id=int(getattr(rec, "id", record_id)),
            kind=kind_val,
            title=str(getattr(rec, "title", "") or ""),
            summary=str(getattr(rec, "summary", "") or ""),
            note=str(getattr(rec, "note", "") or ""),
            content=str(getattr(detail, "content", "") or ""),
            captured_at=captured_at,
        )


class AssistantConversationAdapter:
    """经 ``assistant.turns_after`` 导出读取增量完成的轮次。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def turns_after(
        self, conversation_id: int, after_turn_id: str | None
    ) -> list[ConversationTurnText]:
        """按时间从旧到新返回已完成的轮次。"""
        reader = self._exports.get("assistant", "turns_after")
        if not callable(reader):
            return []
        res = reader(conversation_id, after_turn_id)
        if not isinstance(res, Awaitable):
            return []
        raw_turns = await res
        result: list[ConversationTurnText] = []
        for item in raw_turns:
            tid = str(getattr(item, "turn_id", ""))
            user_text = str(getattr(item, "user_text", ""))
            answer = str(getattr(item, "answer", ""))
            finished_at = getattr(item, "finished_at", None)
            if tid and isinstance(finished_at, datetime):
                result.append(
                    ConversationTurnText(
                        turn_id=tid, user_text=user_text, answer=answer, finished_at=finished_at
                    )
                )
        return result


class EvolutionLoggerAdapter:
    """经 ``evolution.log_evolution`` 导出把记忆 / 画像变化写入进化日志。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def log(self, entry: EvolutionLogEntry) -> None:
        """evolution 模块未装配或调用失败时只记日志，不中断主流程。"""
        writer = self._exports.get("evolution", "log_evolution")
        if not callable(writer):
            return
        try:
            res = writer(
                mechanism=entry.mechanism,
                action=entry.action,
                target_type=entry.target_type,
                target_id=entry.target_id,
                before=entry.before,
                after=entry.after,
                reason=entry.reason,
                evidence=entry.evidence,
                status=entry.status,
                importance=entry.importance,
                suppress_key=entry.suppress_key,
            )
            if isinstance(res, Awaitable):
                await res
        except Exception:
            logger.warning("写入进化日志失败：%s", entry.action, exc_info=True)
