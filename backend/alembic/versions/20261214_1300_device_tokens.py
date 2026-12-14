"""设备令牌 ``device_tokens``（iPhone 相册同步 App 用登录密码换取，只存 sha256）。

iOS 相册同步设计 §3.1。

Revision ID: 0012_device_tokens
Revises: 0011_record_origin_photo_sync
Create Date: 2026-12-14 13:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_device_tokens"
down_revision: str | Sequence[str] | None = "0011_record_origin_photo_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE device_tokens (
          id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          name           text NOT NULL,
          token_hash     text NOT NULL CONSTRAINT device_tokens_token_hash_key UNIQUE,
          scope          text NOT NULL,
          session_epoch  integer NOT NULL,
          created_at     timestamptz NOT NULL DEFAULT now(),
          last_used_at   timestamptz,
          revoked_at     timestamptz,
          idle_alerted_at timestamptz,
          CONSTRAINT device_tokens_name_check CHECK (char_length(name) BETWEEN 1 AND 64),
          CONSTRAINT device_tokens_scope_check CHECK (scope IN ('photo_sync'))
        )
        """
    )


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE device_tokens")
