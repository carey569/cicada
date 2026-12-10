"""``ReminderRepository`` 的 SQLAlchemy 实现。

只做 ORM 行 ↔ 领域对象的转换和查询；状态怎么变由 ``Reminder`` 的方法决定。
保存时只写有变化的列：``reminders_wakeup`` 触发器是 ``UPDATE OF next_fire_at, status``，
只改标题不会唤醒 worker。
"""

from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.reminders.app.ports import ReminderQuery
from cicada.reminders.domain.errors import ReminderNotFoundError
from cicada.reminders.domain.model import (
    AckAction,
    DeliveryStatus,
    FireId,
    FireKind,
    Reminder,
    ReminderFire,
    ReminderId,
    ReminderSource,
    ReminderStatus,
)

from .models import ReminderFireRow, ReminderRow

_REMINDER_FIELDS = (
    "title",
    "note",
    "timezone",
    "anchor_at",
    "rrule",
    "due_at",
    "snooze_until",
    "snoozed_occurrence_at",
    "next_fire_at",
    "source",
    "source_record_id",
    "source_message_id",
    "fire_count",
    "snooze_count",
    "last_fired_at",
    "completed_at",
    "cancelled_at",
    "notice_at",
)
_FIRE_MUTABLE_FIELDS = (
    "delivery_attempted_at",
    "delivered",
    "failed",
    "acked_at",
)
_OPEN = (ReminderStatus.FIRED.value, ReminderStatus.MISSED.value)
_FINISHED = (ReminderStatus.DONE.value, ReminderStatus.CANCELLED.value)


def _source(value: str) -> ReminderSource:
    if value == "chat":
        return "chat"
    if value == "capture":
        return "capture"
    return "manual"


def _to_reminder(row: ReminderRow) -> Reminder:
    return Reminder(
        id=row.id,
        title=row.title,
        note=row.note,
        status=ReminderStatus(row.status),
        timezone=row.timezone,
        anchor_at=row.anchor_at,
        rrule=row.rrule,
        due_at=row.due_at,
        snooze_until=row.snooze_until,
        snoozed_occurrence_at=row.snoozed_occurrence_at,
        next_fire_at=row.next_fire_at,
        source=_source(row.source),
        source_record_id=row.source_record_id,
        source_message_id=row.source_message_id,
        fire_count=row.fire_count,
        snooze_count=row.snooze_count,
        last_fired_at=row.last_fired_at,
        completed_at=row.completed_at,
        cancelled_at=row.cancelled_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        advance=tuple(timedelta(minutes=m) for m in row.advance_minutes or ()),
        notice_at=row.notice_at,
    )


def _apply_reminder(row: ReminderRow, reminder: Reminder) -> None:
    for name in _REMINDER_FIELDS:
        setattr(row, name, getattr(reminder, name))
    row.status = reminder.status.value
    minutes = [int(a.total_seconds() // 60) for a in reminder.advance]
    if row.advance_minutes != minutes:
        row.advance_minutes = minutes
    if reminder.created_at is not None:
        row.created_at = reminder.created_at
    if reminder.updated_at is not None:
        row.updated_at = reminder.updated_at


def _to_fire(row: ReminderFireRow) -> ReminderFire:
    return ReminderFire(
        id=row.id,
        reminder_id=row.reminder_id,
        kind=FireKind(row.kind),
        occurrence_at=row.occurrence_at,
        fired_at=row.fired_at,
        late_seconds=row.late_seconds,
        skipped_count=row.skipped_count,
        delivery_status=DeliveryStatus(row.delivery_status),
        delivery_attempted_at=row.delivery_attempted_at,
        delivered=row.delivered,
        failed=row.failed,
        ack_action=None if row.ack_action is None else AckAction(row.ack_action),
        acked_at=row.acked_at,
        lead_seconds=row.lead_seconds,
    )


def _effective_time() -> ColumnElement[datetime]:
    """列表按时间过滤、排序用的「有效时间」：``next_fire_at``，没有时取 ``due_at``。"""
    return func.coalesce(ReminderRow.next_fire_at, ReminderRow.due_at)


def _filtered(query: ReminderQuery) -> Select[ReminderRow]:
    stmt = select(ReminderRow)
    conditions: list[ColumnElement[bool]] = []
    if query.group == "attention":
        conditions += [ReminderRow.rrule.is_(None), ReminderRow.status.in_(_OPEN)]
    elif query.group == "upcoming":
        conditions += [ReminderRow.rrule.is_(None), ReminderRow.status == "active"]
    elif query.group == "recurring":
        conditions += [ReminderRow.rrule.is_not(None), ReminderRow.status == "active"]
    elif query.group == "history":
        conditions.append(ReminderRow.status.in_(_FINISHED))
    if query.statuses:
        conditions.append(ReminderRow.status.in_([s.value for s in query.statuses]))
    if query.due_from is not None:
        conditions.append(_effective_time() >= query.due_from)
    if query.due_to is not None:
        conditions.append(_effective_time() < query.due_to)
    if query.source_record_id is not None:
        conditions.append(ReminderRow.source_record_id == query.source_record_id)
    if conditions:
        stmt = stmt.where(and_(*conditions))
    return stmt


def _ordered(stmt: Select[ReminderRow], query: ReminderQuery) -> Select[ReminderRow]:
    if query.group in ("upcoming", "recurring"):
        return stmt.order_by(ReminderRow.next_fire_at.asc(), ReminderRow.id.asc())
    if query.group == "attention":
        return stmt.order_by(ReminderRow.due_at.asc(), ReminderRow.id.asc())
    if query.group == "history":
        return stmt.order_by(ReminderRow.updated_at.desc(), ReminderRow.id.desc())
    return stmt.order_by(_effective_time().asc().nulls_last(), ReminderRow.id.asc())


class SqlReminderRepository:
    """绑定在 UnitOfWork 的 session 上。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reminder: Reminder) -> Reminder:
        """插入。"""
        row = ReminderRow()
        _apply_reminder(row, reminder)
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _to_reminder(row)

    async def get(self, reminder_id: ReminderId, *, for_update: bool = False) -> Reminder:
        """按 ID 取；不存在抛 ``ReminderNotFoundError``。"""
        stmt = select(ReminderRow).where(ReminderRow.id == reminder_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (
            await self._session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one_or_none()
        if row is None:
            raise ReminderNotFoundError(reminder_id)
        return _to_reminder(row)

    async def save(self, reminder: Reminder) -> None:
        """保存修改（只写有变化的列）。"""
        if reminder.id is None:
            raise ValueError("保存前提醒必须有 ID")
        row = await self._session.get(ReminderRow, reminder.id)
        if row is None:
            raise ReminderNotFoundError(reminder.id)
        _apply_reminder(row, reminder)
        await self._session.flush()

    async def query(self, query: ReminderQuery) -> tuple[list[Reminder], int]:
        """分页列表和总数。"""
        base = _filtered(query)
        total = await self._session.scalar(select(func.count()).select_from(base.subquery()))
        rows = await self._session.scalars(
            _ordered(base, query).offset((query.page - 1) * query.page_size).limit(query.page_size)
        )
        return [_to_reminder(r) for r in rows], int(total or 0)

    async def list_cancellable_for_record(self, record_id: int) -> list[Reminder]:
        """由这条记录识别出、还没触发过的提醒（加行锁）。"""
        rows = await self._session.scalars(
            select(ReminderRow)
            .where(
                ReminderRow.source_record_id == record_id,
                ReminderRow.status == ReminderStatus.ACTIVE.value,
                ReminderRow.fire_count == 0,
            )
            .order_by(ReminderRow.id)
            .with_for_update()
        )
        return [_to_reminder(r) for r in rows]

    async def claim_due(self, now: datetime, limit: int) -> list[Reminder]:
        """认领到点的提醒：``FOR UPDATE SKIP LOCKED``，别的 worker 会跳过它们。"""
        rows = await self._session.scalars(
            select(ReminderRow)
            .where(
                ReminderRow.status == ReminderStatus.ACTIVE.value,
                ReminderRow.next_fire_at <= now,
            )
            .order_by(ReminderRow.next_fire_at, ReminderRow.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return [_to_reminder(r) for r in rows]

    async def next_fire_at(self) -> datetime | None:
        """最近一个要处理的时间。"""
        value: datetime | None = await self._session.scalar(
            select(func.min(ReminderRow.next_fire_at)).where(
                ReminderRow.status == ReminderStatus.ACTIVE.value
            )
        )
        return value

    async def add_fire(self, fire: ReminderFire) -> ReminderFire | None:
        """插入触发记录；「计划触发」「提前提醒」重复时（唯一索引冲突）不插入，返回 None。"""
        values = {
            "reminder_id": fire.reminder_id,
            "kind": fire.kind.value,
            "occurrence_at": fire.occurrence_at,
            "fired_at": fire.fired_at,
            "late_seconds": fire.late_seconds,
            "skipped_count": fire.skipped_count,
            "delivery_status": fire.delivery_status.value,
            "delivery_attempted_at": fire.delivery_attempted_at,
            "delivered": fire.delivered,
            "failed": fire.failed,
            "ack_action": None if fire.ack_action is None else fire.ack_action.value,
            "acked_at": fire.acked_at,
            "lead_seconds": fire.lead_seconds,
        }
        # 字面量谓词才能匹配部分唯一索引（绑定参数不行）
        if fire.kind is FireKind.ADVANCE:
            conflict = (
                insert(ReminderFireRow)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=[
                        ReminderFireRow.reminder_id,
                        ReminderFireRow.occurrence_at,
                        ReminderFireRow.lead_seconds,
                    ],
                    index_where=text("kind = 'advance'"),
                )
            )
        else:
            conflict = (
                insert(ReminderFireRow)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=[ReminderFireRow.reminder_id, ReminderFireRow.occurrence_at],
                    index_where=text("kind = 'scheduled'"),
                )
            )
        stmt = conflict.returning(ReminderFireRow.id)
        new_id = (await self._session.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            return None
        row = await self._session.get(ReminderFireRow, new_id)
        return None if row is None else _to_fire(row)

    async def get_fire(self, fire_id: FireId, *, for_update: bool = False) -> ReminderFire | None:
        """按 ID 取触发记录。"""
        stmt = select(ReminderFireRow).where(ReminderFireRow.id == fire_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (
            await self._session.execute(stmt.execution_options(populate_existing=True))
        ).scalar_one_or_none()
        return None if row is None else _to_fire(row)

    async def latest_unacked_fire(
        self, reminder_id: ReminderId, since: datetime
    ) -> ReminderFire | None:
        """``since`` 之后最后一条还没处理的触发（加行锁）。"""
        row = await self._session.scalar(
            select(ReminderFireRow)
            .where(
                ReminderFireRow.reminder_id == reminder_id,
                ReminderFireRow.fired_at >= since,
                ReminderFireRow.ack_action.is_(None),
            )
            .order_by(ReminderFireRow.fired_at.desc(), ReminderFireRow.id.desc())
            .limit(1)
            .with_for_update()
        )
        return None if row is None else _to_fire(row)

    async def recent_fires(self, reminder_id: ReminderId, limit: int) -> list[ReminderFire]:
        """最近的触发记录（新的在前）。"""
        rows = await self._session.scalars(
            select(ReminderFireRow)
            .where(ReminderFireRow.reminder_id == reminder_id)
            .order_by(ReminderFireRow.fired_at.desc(), ReminderFireRow.id.desc())
            .limit(limit)
        )
        return [_to_fire(r) for r in rows]

    async def save_fire(self, fire: ReminderFire) -> None:
        """保存触发记录的修改（投递状态、你的处理）。"""
        if fire.id is None:
            raise ValueError("保存前触发记录必须有 ID")
        row = await self._session.get(ReminderFireRow, fire.id)
        if row is None:
            raise ValueError(f"触发记录 {fire.id} 不存在")
        for name in _FIRE_MUTABLE_FIELDS:
            setattr(row, name, getattr(fire, name))
        row.delivery_status = fire.delivery_status.value
        row.ack_action = None if fire.ack_action is None else fire.ack_action.value
        await self._session.flush()

    async def claim_stale_pending_fires(
        self, older_than: datetime, limit: int
    ) -> list[ReminderFire]:
        """认领崩溃后留下的 pending 触发（``FOR UPDATE SKIP LOCKED``）。"""
        rows = await self._session.scalars(
            select(ReminderFireRow)
            .where(
                ReminderFireRow.delivery_status == DeliveryStatus.PENDING.value,
                or_(
                    ReminderFireRow.delivery_attempted_at.is_(None),
                    ReminderFireRow.delivery_attempted_at < older_than,
                ),
            )
            .order_by(ReminderFireRow.fired_at, ReminderFireRow.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return [_to_fire(r) for r in rows]
