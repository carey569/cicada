"""用例：每日小结生成与查询（自进化详细设计 §3.5）。"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from ..domain.errors import InvalidEvolutionError
from ..domain.model import Reflection, ReflectionPeriod
from .guidelines import ListActiveGuidelines
from .ports import (
    Clock,
    ConversationSource,
    DailyDataBridge,
    DailyReflectionWriter,
    MemoryBridge,
    UnitOfWorkFactory,
    UserSettings,
)


@dataclass(frozen=True)
class ReflectionPage:
    """回顾列表一页。"""

    items: tuple[Reflection, ...]
    total: int
    page: int
    page_size: int


@dataclass(frozen=True)
class ReflectionSettings:
    """反思推送配置。"""

    daily_notify: bool


class ReflectDaily:
    """任务 ``evolution.reflect_daily``（每天 22:30）：汇总今日记录/提醒/对话/记忆，写每日小结。"""

    def __init__(
        self,
        *,
        uow: UnitOfWorkFactory,
        writer: DailyReflectionWriter,
        guidelines: ListActiveGuidelines,
        data: DailyDataBridge,
        conversations: ConversationSource,
        memory: MemoryBridge,
        settings: UserSettings,
        clock: Clock,
    ) -> None:
        self._uow = uow
        self._writer = writer
        self._guidelines = guidelines
        self._data = data
        self._conversations = conversations
        self._memory = memory
        self._settings = settings
        self._clock = clock

    async def __call__(self, target_day: date | None = None) -> Reflection | None:
        """执行每日小结；当天没有任何活动且没有明日提醒时跳过。"""
        zone = await self._settings.timezone()
        now = self._clock.now()
        day = target_day or now.astimezone(zone).date()

        start_local = datetime.combine(day, time.min, tzinfo=zone)
        end_local = start_local + timedelta(days=1)
        tomorrow_end_local = end_local + timedelta(days=1)
        since = start_local.astimezone(UTC)
        until = end_local.astimezone(UTC)
        tomorrow_until = tomorrow_end_local.astimezone(UTC)

        records = await self._data.records_between(since, until)
        today_reminders, tomorrow_reminders = await self._data.reminders_summary(
            since, until, tomorrow_until
        )
        convs = await self._conversations.recent_conversations(since, until)
        mem_changes = await self._memory.changed_since(since, until)

        if not records and not today_reminders and not convs and not tomorrow_reminders:
            return None

        records_digest = (
            "\n".join(
                f"- [#{rid}] {title}" + (f"：{summary}" if summary else "")
                for rid, title, summary in records
            )
            or "（今日无记录）"
        )
        reminders_digest = (
            "今日提醒：\n"
            + ("\n".join(f"- {r}" for r in today_reminders) or "（无）")
            + "\n明日提醒：\n"
            + ("\n".join(f"- {r}" for r in tomorrow_reminders) or "（无）")
        )
        convs_digest = (
            "\n".join(f"- {title}（{ts}）" for title, ts in convs) or "（今日无问答对话）"
        )
        mem_digest = "\n".join(f"- {line}" for line in mem_changes) or "（无）"

        rules = await self._guidelines(("global", "reflection"))
        draft = await self._writer.write(
            day=day,
            guidelines=rules,
            records_digest=records_digest,
            reminders_digest=reminders_digest,
            conversations_digest=convs_digest,
            memory_changes=mem_digest,
        )

        title = f"{day.isoformat()} 每日小结"
        body_parts = [draft.summary_md.strip()]
        if draft.tomorrow:
            body_parts.append("**明日提醒**\n" + "\n".join(f"- {item}" for item in draft.tomorrow))
        if draft.question and draft.question.strip():
            body_parts.append(f"**今日一问**\n{draft.question.strip()}")
        full_md = "\n\n".join(p for p in body_parts if p)

        record_id = await self._data.publish_insight(title=title, body_md=full_md, captured_at=now)
        highlights: dict[str, object] = {
            "tomorrow": list(draft.tomorrow),
            "question": draft.question,
            "recordCount": len(records),
            "conversationCount": len(convs),
        }

        async with self._uow() as uow:
            saved = await uow.reflections.upsert(
                Reflection(
                    id=None,
                    period=ReflectionPeriod.DAILY,
                    period_start=day,
                    period_end=day,
                    content_md=full_md,
                    highlights=highlights,
                    record_id=record_id,
                    notified=False,
                    created_at=now,
                )
            )
            assert saved.id is not None  # noqa: S101
            await uow.events.append(
                "evolution.reflection.created",
                "reflection",
                str(saved.id),
                {"period": "daily", "date": day.isoformat(), "recordId": str(record_id or "")},
            )
            await uow.commit()

        # §3.5：推送默认关；打开后当天 ≥ 3 条记录或有提醒时才推。
        notify_enabled = await self._settings.daily_reflection_notify()
        should_push = notify_enabled and (
            len(records) >= 3 or bool(today_reminders) or bool(tomorrow_reminders)
        )
        if should_push and saved.id is not None:
            preview = draft.summary_md.strip().replace("\n", " ")[:120]
            sent = await self._data.notify_daily(title=title, body=preview, reflection_id=saved.id)
            if sent:
                async with self._uow() as uow:
                    saved = await uow.reflections.upsert(
                        Reflection(
                            id=saved.id,
                            period=saved.period,
                            period_start=saved.period_start,
                            period_end=saved.period_end,
                            content_md=saved.content_md,
                            highlights=saved.highlights,
                            record_id=saved.record_id,
                            notified=True,
                            created_at=saved.created_at,
                        )
                    )
                    await uow.commit()
        return saved


class ListReflections:
    """分页列出回顾。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(
        self, *, period: ReflectionPeriod | None = None, page: int = 1, page_size: int = 20
    ) -> ReflectionPage:
        """执行。"""
        if page < 1 or page_size < 1:
            raise InvalidEvolutionError("分页参数不正确")
        async with self._uow() as uow:
            items, total = await uow.reflections.list_page(
                period=period, page=page, page_size=page_size
            )
        return ReflectionPage(items=tuple(items), total=total, page=page, page_size=page_size)


class GetReflection:
    """读取单篇回顾详情。"""

    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    async def __call__(self, reflection_id: int) -> Reflection:
        """执行。"""
        async with self._uow() as uow:
            return await uow.reflections.get(reflection_id)


class GetReflectionSettings:
    """读取每日小结推送开关。"""

    def __init__(self, settings: UserSettings) -> None:
        self._settings = settings

    async def __call__(self) -> ReflectionSettings:
        """执行。"""
        return ReflectionSettings(daily_notify=await self._settings.daily_reflection_notify())


class UpdateReflectionSettings:
    """开关每日小结推送。"""

    def __init__(self, settings: UserSettings) -> None:
        self._settings = settings

    async def __call__(self, *, daily_notify: bool) -> ReflectionSettings:
        """执行。"""
        await self._settings.set_daily_reflection_notify(daily_notify)
        return ReflectionSettings(daily_notify=daily_notify)
