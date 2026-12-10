"""reminders 的 ORM 模型：``reminders``、``reminder_fires``。

表由迁移 ``0005_reminders`` 创建，``0009_reminder_advance`` 加了提前提醒的列（DDL 以迁移为准）。
"""

from datetime import datetime

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import conv

from cicada.platform.db import Base


class ReminderRow(Base):
    """``reminders``：提醒。"""

    __tablename__ = "reminders"
    __table_args__ = (
        CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="title"),
        CheckConstraint("note IS NULL OR char_length(note) <= 2000", name="note"),
        CheckConstraint(
            "status IN ('active', 'fired', 'missed', 'done', 'cancelled')", name="status"
        ),
        CheckConstraint("source IN ('chat', 'capture', 'manual')", name="source"),
        CheckConstraint(
            "(status = 'active') = (next_fire_at IS NOT NULL)",
            name=conv("reminders_next_fire_iff_active"),
        ),
        CheckConstraint(
            "(snooze_until IS NULL) = (snoozed_occurrence_at IS NULL)",
            name=conv("reminders_snooze_pair"),
        ),
        CheckConstraint("cardinality(advance_minutes) <= 5", name="advance_minutes"),
        CheckConstraint(
            "notice_at IS NULL OR status = 'active'", name=conv("reminders_notice_only_active")
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(Text, nullable=False)
    anchor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rrule: Mapped[str | None] = mapped_column(Text)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snooze_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snoozed_occurrence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_fire_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_record_id: Mapped[int | None] = mapped_column(BigInteger)
    source_message_id: Mapped[int | None] = mapped_column(BigInteger)
    fire_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    snooze_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    advance_minutes: Mapped[list[int]] = mapped_column(
        ARRAY(Integer), nullable=False, server_default=text("'{}'")
    )
    notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "reminders_next_fire_idx",
    ReminderRow.next_fire_at,
    postgresql_where=ReminderRow.status == "active",
)
Index("reminders_status_due_idx", ReminderRow.status, ReminderRow.due_at)
Index(
    "reminders_source_record_idx",
    ReminderRow.source_record_id,
    postgresql_where=ReminderRow.source_record_id.is_not(None),
)


class ReminderFireRow(Base):
    """``reminder_fires``：每次触发（推送、推迟的那次、错过）和你的处理。"""

    __tablename__ = "reminder_fires"
    __table_args__ = (
        CheckConstraint("kind IN ('scheduled', 'snoozed', 'missed', 'advance')", name="kind"),
        CheckConstraint(
            "delivery_status IN ('pending', 'sent', 'failed', 'skipped')", name="delivery_status"
        ),
        CheckConstraint("ack_action IN ('complete', 'snooze')", name="ack_action"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    reminder_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("reminders.id"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    occurrence_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    late_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    delivery_status: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    ack_action: Mapped[str | None] = mapped_column(Text)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lead_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index(
    "reminder_fires_advance_uniq",
    ReminderFireRow.reminder_id,
    ReminderFireRow.occurrence_at,
    ReminderFireRow.lead_seconds,
    unique=True,
    postgresql_where=ReminderFireRow.kind == "advance",
)
Index(
    "reminder_fires_scheduled_uniq",
    ReminderFireRow.reminder_id,
    ReminderFireRow.occurrence_at,
    unique=True,
    postgresql_where=ReminderFireRow.kind == "scheduled",
)
Index(
    "reminder_fires_pending_idx",
    ReminderFireRow.fired_at,
    postgresql_where=ReminderFireRow.delivery_status == "pending",
)
Index(
    "reminder_fires_reminder_idx",
    ReminderFireRow.reminder_id,
    ReminderFireRow.fired_at.desc(),
)
