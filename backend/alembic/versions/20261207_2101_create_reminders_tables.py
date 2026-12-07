"""reminders 的表：reminders、reminder_fires，以及唤醒 worker 的触发器（提醒与推送详细设计 §3）。

触发器复用平台迁移里的 ``notify_wakeup()``，SQL 与总方案 §4.9 一致。

Revision ID: 0005_reminders
Revises: 0001_platform
Create Date: 2026-12-07 21:01:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_reminders"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("reminders",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE reminders (
          id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          title                 text NOT NULL,
          note                  text,
          status                text NOT NULL,
          timezone              text NOT NULL,
          anchor_at             timestamptz NOT NULL,
          rrule                 text,
          due_at                timestamptz,
          snooze_until          timestamptz,
          snoozed_occurrence_at timestamptz,
          next_fire_at          timestamptz,
          source                text NOT NULL,
          source_record_id      bigint,          -- 不建外键：records 属于另一个领域，且记录是软删除
          source_message_id     bigint,          -- 同上
          fire_count            integer NOT NULL DEFAULT 0,
          snooze_count          integer NOT NULL DEFAULT 0,
          last_fired_at         timestamptz,
          completed_at          timestamptz,
          cancelled_at          timestamptz,
          created_at            timestamptz NOT NULL DEFAULT now(),
          updated_at            timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT reminders_title_check CHECK (char_length(title) BETWEEN 1 AND 200),
          CONSTRAINT reminders_note_check CHECK (note IS NULL OR char_length(note) <= 2000),
          CONSTRAINT reminders_status_check
            CHECK (status IN ('active', 'fired', 'missed', 'done', 'cancelled')),
          CONSTRAINT reminders_source_check CHECK (source IN ('chat', 'capture', 'manual')),
          CONSTRAINT reminders_next_fire_iff_active
            CHECK ((status = 'active') = (next_fire_at IS NOT NULL)),
          CONSTRAINT reminders_snooze_pair
            CHECK ((snooze_until IS NULL) = (snoozed_occurrence_at IS NULL))
        )
        """
    )
    # worker 找最近一个要处理的提醒、认领到点的提醒
    op.execute(
        "CREATE INDEX reminders_next_fire_idx ON reminders (next_fire_at) WHERE status = 'active'"
    )
    # 提醒页分组列表
    op.execute("CREATE INDEX reminders_status_due_idx ON reminders (status, due_at)")
    # 记录卡片上展示 / 撤销由这条记录识别出的提醒；删除记录时连带取消
    op.execute(
        "CREATE INDEX reminders_source_record_idx ON reminders (source_record_id) "
        "WHERE source_record_id IS NOT NULL"
    )
    op.execute(
        """
        CREATE TRIGGER reminders_wakeup
          AFTER INSERT OR DELETE OR UPDATE OF next_fire_at, status ON reminders
          FOR EACH STATEMENT EXECUTE FUNCTION notify_wakeup()
        """
    )

    op.execute(
        """
        CREATE TABLE reminder_fires (
          id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          reminder_id           bigint NOT NULL,
          kind                  text NOT NULL,
          occurrence_at         timestamptz NOT NULL,   -- 这一次的计划时间
          fired_at              timestamptz NOT NULL,   -- 实际处理时间
          late_seconds          integer NOT NULL DEFAULT 0,
          skipped_count         integer NOT NULL DEFAULT 0,
          delivery_status       text NOT NULL,
          delivery_attempted_at timestamptz,            -- 防止多个 worker 重复补投
          delivered             integer NOT NULL DEFAULT 0,  -- 成功送达的设备数
          failed                integer NOT NULL DEFAULT 0,  -- 失败的设备数
          ack_action            text,
          acked_at              timestamptz,
          created_at            timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT reminder_fires_reminder_id_fkey
            FOREIGN KEY (reminder_id) REFERENCES reminders (id),
          CONSTRAINT reminder_fires_kind_check CHECK (kind IN ('scheduled', 'snoozed', 'missed')),
          CONSTRAINT reminder_fires_delivery_status_check
            CHECK (delivery_status IN ('pending', 'sent', 'failed', 'skipped')),
          CONSTRAINT reminder_fires_ack_action_check
            CHECK (ack_action IN ('complete', 'snooze'))
        )
        """
    )
    # 同一个提醒的同一次计划时间只会有一条「计划触发」记录：重复触发的最后一道防线
    op.execute(
        "CREATE UNIQUE INDEX reminder_fires_scheduled_uniq "
        "ON reminder_fires (reminder_id, occurrence_at) WHERE kind = 'scheduled'"
    )
    op.execute(
        "CREATE INDEX reminder_fires_pending_idx "
        "ON reminder_fires (fired_at) WHERE delivery_status = 'pending'"
    )
    op.execute(
        "CREATE INDEX reminder_fires_reminder_idx ON reminder_fires (reminder_id, fired_at DESC)"
    )


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE IF EXISTS reminder_fires")
    op.execute("DROP TRIGGER IF EXISTS reminders_wakeup ON reminders")
    op.execute("DROP TABLE IF EXISTS reminders")
