"""平台表：settings、jobs、events、files，唤醒函数与触发器，pgvector 扩展。

各领域的第一份迁移把 down_revision 指向这里（形成多个分支），升级统一用 ``alembic upgrade heads``。
DDL 见平台层详细设计 §5.4、§6、§8、§9。

Revision ID: 0001_platform
Revises:
Create Date: 2026-12-07 11:52:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_platform"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    # 唤醒函数：触发器调用它向 worker 发通知；各领域（如 reminders）的触发器也用它。
    op.execute(
        """
        CREATE FUNCTION notify_wakeup() RETURNS trigger AS $$
        BEGIN
          PERFORM pg_notify('cicada_wakeup', TG_TABLE_NAME);
          RETURN NULL;
        END $$ LANGUAGE plpgsql
        """
    )

    op.execute(
        """
        CREATE TABLE settings (
          key        text PRIMARY KEY,
          value      jsonb NOT NULL,
          updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # user.timezone 改动后 worker 要按新时区重算定时项。
    op.execute(
        """
        CREATE TRIGGER settings_wakeup
          AFTER INSERT OR UPDATE ON settings
          FOR EACH ROW WHEN (NEW.key = 'user.timezone')
          EXECUTE FUNCTION notify_wakeup()
        """
    )

    op.execute(
        """
        CREATE TABLE jobs (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          type         text NOT NULL,
          payload      jsonb NOT NULL DEFAULT '{}'::jsonb,
          status       text NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
          priority     smallint NOT NULL DEFAULT 0,
          attempts     integer NOT NULL DEFAULT 0,
          max_attempts integer NOT NULL DEFAULT 5,
          run_after    timestamptz NOT NULL DEFAULT now(),
          locked_at    timestamptz,
          locked_by    text,
          dedupe_key   text,
          last_error   text,
          created_at   timestamptz NOT NULL DEFAULT now(),
          updated_at   timestamptz NOT NULL DEFAULT now(),
          finished_at  timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX jobs_ready_idx ON jobs (priority DESC, run_after, id) WHERE status = 'queued'"
    )
    op.execute(
        "CREATE UNIQUE INDEX jobs_dedupe_idx ON jobs (type, dedupe_key) "
        "WHERE dedupe_key IS NOT NULL AND status IN ('queued', 'running')"
    )
    op.execute("CREATE INDEX jobs_running_idx ON jobs (locked_at) WHERE status = 'running'")
    # 只有「出现了新的待执行任务」才唤醒 worker；worker 认领、完成任务不会唤醒自己。
    op.execute(
        """
        CREATE TRIGGER jobs_wakeup
          AFTER INSERT OR UPDATE OF run_after, status ON jobs
          FOR EACH ROW WHEN (NEW.status = 'queued')
          EXECUTE FUNCTION notify_wakeup()
        """
    )

    op.execute(
        r"""
        CREATE TABLE events (
          id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          type         text NOT NULL CHECK (type ~ '^[a-z]+\.[a-z_]+\.[a-z_]+$'),
          subject_type text NOT NULL,
          subject_id   text NOT NULL,
          data         jsonb NOT NULL DEFAULT '{}'::jsonb,
          request_id   text,
          created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX events_type_created_idx ON events (type, created_at DESC)")
    op.execute(
        "CREATE INDEX events_subject_idx ON events (subject_type, subject_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE FUNCTION events_append_only() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'events 只能追加，不能修改';
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER events_no_update BEFORE UPDATE ON events
          FOR EACH ROW EXECUTE FUNCTION events_append_only()
        """
    )

    op.execute(
        """
        CREATE TABLE files (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          sha256        text NOT NULL UNIQUE,
          mime          text NOT NULL,
          size          bigint NOT NULL,
          storage_path  text NOT NULL,
          original_name text,
          status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'attached')),
          created_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX files_pending_idx ON files (created_at) WHERE status = 'pending'")


def downgrade() -> None:
    """降级（保留 vector 扩展，其它领域可能还在用）。"""
    op.execute("DROP TABLE IF EXISTS files")
    op.execute("DROP TABLE IF EXISTS events")
    op.execute("DROP FUNCTION IF EXISTS events_append_only()")
    op.execute("DROP TABLE IF EXISTS jobs")
    op.execute("DROP TABLE IF EXISTS settings")
    op.execute("DROP FUNCTION IF EXISTS notify_wakeup()")
