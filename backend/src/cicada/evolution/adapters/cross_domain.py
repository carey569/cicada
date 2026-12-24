"""evolution 跨领域适配器（运行期通过 ExportRegistry 调用其它领域用例）。"""

import logging
from collections.abc import Awaitable, Mapping
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cicada.evolution.app.ports import DAILY_NOTIFY_SETTING_KEY, TurnPairInfo
from cicada.memory.app.manage_memories import RememberCommand
from cicada.memory.domain.model import MemoryCreatedBy, MemoryKind, SourceRef
from cicada.notifications.app.send_notification import SendNotificationCommand
from cicada.platform.modules import ExportRegistry
from cicada.platform.settings_store import SettingsStore
from cicada.records.app.capture_insight import CaptureInsightCommand
from cicada.records.app.ports import RecordListQuery

logger = logging.getLogger(__name__)


class EvolutionUserSettings:
    """读写时区和每日小结推送开关。"""

    def __init__(self, store: SettingsStore) -> None:
        self._store = store

    async def timezone(self) -> ZoneInfo:
        """用户时区。"""
        name = await self._store.timezone_name()
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("Asia/Shanghai")

    async def daily_reflection_notify(self) -> bool:
        """每日小结推送开关（默认关）。"""
        val = await self._store.get(DAILY_NOTIFY_SETTING_KEY)
        return bool(val) if isinstance(val, bool) else False

    async def set_daily_reflection_notify(self, enabled: bool) -> None:
        """更新每日小结推送开关。"""
        await self._store.set(DAILY_NOTIFY_SETTING_KEY, enabled)


class AssistantConversationBridge:
    """经 ``assistant`` 导出读取轮次对与今日会话摘要。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def turn_pair(self, conversation_id: int, turn_id: int) -> TurnPairInfo | None:
        """读取指定轮次和上一轮回答。"""
        fn = self._exports.get("assistant", "turn_pair")
        if not callable(fn):
            return None
        res = fn(conversation_id, turn_id)
        if not isinstance(res, Awaitable):
            return None
        raw = await res
        if raw is None:
            return None
        return TurnPairInfo(
            turn_id=str(getattr(raw, "turn_id", turn_id)),
            conversation_id=str(getattr(raw, "conversation_id", conversation_id)),
            user_text=str(getattr(raw, "user_text", "")),
            previous_turn_id=getattr(raw, "previous_turn_id", None),
            previous_answer=getattr(raw, "previous_answer", None),
        )

    async def recent_conversations(self, since: datetime, until: datetime) -> list[tuple[str, str]]:
        """读取时间窗内活跃的会话。"""
        fn = self._exports.get("assistant", "recent_conversations_digest")
        if not callable(fn):
            return []
        res = fn(since, until)
        if not isinstance(res, Awaitable):
            return []
        items = await res
        return [(str(a), str(b)) for a, b in items]


class MemoryDomainBridge:
    """经 ``memory`` 导出执行固定记忆写入、记忆/画像回滚与变化查询。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def remember_fact(
        self, content: str, *, source_type: str, source_id: str, quote: str
    ) -> str | None:
        """将纠正后的事实写入固定记忆。"""
        fn = self._exports.get("memory", "remember")
        if not callable(fn):
            return None
        res = fn(
            RememberCommand(
                content=content,
                kind=MemoryKind.FACT,
                source_refs=(SourceRef(source_type, source_id, quote),),
                created_by=MemoryCreatedBy.FEEDBACK,
            )
        )
        if not isinstance(res, Awaitable):
            return None
        saved = await res
        mem = getattr(saved, "memory", None)
        return str(getattr(mem, "id", "")) if mem is not None else None

    async def revert_memory(
        self,
        action: str,
        target_id: str,
        before: Mapping[str, object] | None,
        after: Mapping[str, object] | None,
    ) -> None:
        """回滚一条 memory.* 变更。"""
        reverter = self._exports.get("memory", "revert_memory")
        revert_fn = getattr(reverter, "revert", None)
        if callable(revert_fn):
            res = revert_fn(action, target_id, before, after)
            if isinstance(res, Awaitable):
                await res

    async def apply_pinned_proposal(self, target_id: str, after: Mapping[str, object]) -> None:
        """批准固定记忆更新提议。"""
        reverter = self._exports.get("memory", "revert_memory")
        apply_fn = getattr(reverter, "apply_pinned_proposal", None)
        if callable(apply_fn):
            res = apply_fn(target_id, after)
            if isinstance(res, Awaitable):
                await res

    async def rollback_profile(self, target_version: int | None) -> None:
        """回滚画像到指定版本。"""
        fn = self._exports.get("memory", "rollback_profile")
        if callable(fn):
            res = fn(target_version)
            if isinstance(res, Awaitable):
                await res

    async def changed_since(self, since: datetime, until: datetime) -> list[str]:
        """查询时间窗内新增或变更的记忆。"""
        fn = self._exports.get("memory", "list_changed")
        if not callable(fn):
            return []
        res = fn(since, until)
        if not isinstance(res, Awaitable):
            return []
        items = await res
        return [str(getattr(m, "content", "")) for m in items if getattr(m, "content", "")]


class DailyDataAdapter:
    """每日小结数据收集（records / reminders）与发布（insight 记录 / Web Push）。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def records_between(self, since: datetime, until: datetime) -> list[tuple[str, str, str]]:
        """列出时间窗内的非 insight 记录。"""
        fn = self._exports.get("records", "list_records")
        if not callable(fn):
            return []
        res = fn(RecordListQuery(since=since, until=until, page=1, page_size=50))
        if not isinstance(res, Awaitable):
            return []
        page = await res
        out: list[tuple[str, str, str]] = []
        for view in getattr(page, "items", ()):
            rec = getattr(view, "record", view)
            kind = str(getattr(getattr(rec, "kind", ""), "value", getattr(rec, "kind", "")))
            if kind == "insight":
                continue
            rid = str(getattr(rec, "id", ""))
            title = str(getattr(rec, "title", "") or getattr(rec, "raw_text", "")[:40])
            summary = str(getattr(rec, "summary", "") or "")
            if rid:
                out.append((rid, title, summary))
        return out

    async def reminders_summary(
        self, day_start: datetime, day_end: datetime, tomorrow_end: datetime
    ) -> tuple[list[str], list[str]]:
        """汇总今日提醒状态与明日提醒。"""
        fn = self._exports.get("reminders", "list_reminders")
        if not callable(fn):
            return [], []
        try:
            res = fn()
            if not isinstance(res, Awaitable):
                return [], []
            reminders = await res
        except Exception:
            return [], []
        today_list: list[str] = []
        tomorrow_list: list[str] = []
        items = getattr(reminders, "items", reminders)
        for rem in items if isinstance(items, list | tuple) else ():
            title = str(getattr(rem, "title", ""))
            status = str(getattr(getattr(rem, "status", ""), "value", getattr(rem, "status", "")))
            when = getattr(rem, "next_fire_at", None) or getattr(rem, "fire_at", None)
            if not isinstance(when, datetime) or not title:
                continue
            if day_start <= when < day_end:
                today_list.append(f"{title}（{status}）")
            elif day_end <= when < tomorrow_end and status == "active":
                tomorrow_list.append(title)
        return today_list[:20], tomorrow_list[:20]

    async def publish_insight(
        self, *, title: str, body_md: str, captured_at: datetime
    ) -> int | None:
        """将每日小结发布为 ``kind = insight`` 记录。"""
        fn = self._exports.get("records", "capture_insight")
        if not callable(fn):
            return None
        try:
            res = fn(
                CaptureInsightCommand(
                    title=title, body_md=body_md, tags=("回顾", "每日小结"), captured_at=captured_at
                )
            )
            if isinstance(res, Awaitable):
                return int(await res)
        except Exception:
            logger.warning("发布 insight 记录失败", exc_info=True)
        return None

    async def notify_daily(self, *, title: str, body: str, reflection_id: int) -> bool:
        """发送每日小结 Web Push（``data.kind = "insight"``）。"""
        sender = self._exports.get("notifications", "send_notification")
        if not callable(sender):
            return False
        try:
            payload = SendNotificationCommand(
                title=title,
                body=body,
                url=f"/settings/reflections/{reflection_id}",
                tag=f"reflection-{reflection_id}",
                data={"kind": "insight", "reflectionId": str(reflection_id)},
            )
            res = sender(payload)
            if isinstance(res, Awaitable):
                report = await res
                return int(getattr(report, "delivered", 0)) > 0
        except Exception:
            logger.warning("发送每日小结推送失败", exc_info=True)
        return False
