"""notifications 的表：push_subscriptions（提醒与推送详细设计 §3）。

Revision ID: 0004_notifications
Revises: 0001_platform
Create Date: 2026-12-07 21:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_notifications"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("notifications",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE push_subscriptions (
          id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          endpoint         text NOT NULL,
          p256dh           text NOT NULL,
          auth             text NOT NULL,
          expiration_time  timestamptz,
          user_agent       text,
          device_label     text,
          failure_count    integer NOT NULL DEFAULT 0,
          last_ok_at       timestamptz,
          last_error_at    timestamptz,
          last_error       text,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT push_subscriptions_endpoint_key UNIQUE (endpoint)
        )
        """
    )


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE IF EXISTS push_subscriptions")
