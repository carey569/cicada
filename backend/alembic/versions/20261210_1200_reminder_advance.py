"""提醒的提前提醒：reminders.advance_minutes、notice_at，reminder_fires.lead_seconds 和 kind 'advance'。

提醒与推送详细设计 §2.8。

Revision ID: 0009_reminder_advance
Revises: 0008_merge_domains
Create Date: 2026-12-10 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_reminder_advance"
down_revision: str | Sequence[str] | None = "0008_merge_domains"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        ALTER TABLE reminders
          ADD COLUMN advance_minutes integer[] NOT NULL DEFAULT '{}',
          ADD COLUMN notice_at timestamptz,
          ADD CONSTRAINT reminders_advance_minutes_check CHECK (cardinality(advance_minutes) <= 5),
          ADD CONSTRAINT reminders_notice_only_active CHECK (notice_at IS NULL OR status = 'active')
        """
    )
    op.execute(
        """
        ALTER TABLE reminder_fires
          ADD COLUMN lead_seconds integer NOT NULL DEFAULT 0,
          DROP CONSTRAINT reminder_fires_kind_check,
          ADD CONSTRAINT reminder_fires_kind_check
            CHECK (kind IN ('scheduled', 'snoozed', 'missed', 'advance'))
        """
    )
    # 同一次计划时间的同一个提前量只发一次
    op.execute(
        "CREATE UNIQUE INDEX reminder_fires_advance_uniq "
        "ON reminder_fires (reminder_id, occurrence_at, lead_seconds) WHERE kind = 'advance'"
    )


def downgrade() -> None:
    """降级：删掉提前提醒的触发记录和列。"""
    op.execute("DROP INDEX IF EXISTS reminder_fires_advance_uniq")
    op.execute("DELETE FROM reminder_fires WHERE kind = 'advance'")
    op.execute(
        """
        ALTER TABLE reminder_fires
          DROP CONSTRAINT reminder_fires_kind_check,
          ADD CONSTRAINT reminder_fires_kind_check CHECK (kind IN ('scheduled', 'snoozed', 'missed')),
          DROP COLUMN lead_seconds
        """
    )
    op.execute(
        """
        ALTER TABLE reminders
          DROP CONSTRAINT reminders_notice_only_active,
          DROP CONSTRAINT reminders_advance_minutes_check,
          DROP COLUMN notice_at,
          DROP COLUMN advance_minutes
        """
    )
