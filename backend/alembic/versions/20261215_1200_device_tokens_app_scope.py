"""设备令牌加 ``app`` 权限（iPhone 原生 App），以及「同步停了」只看相册同步用的两列。

iPhone 原生 App 设计 §3.1、§3.2。

Revision ID: 0013_device_tokens_app_scope
Revises: 0012_device_tokens
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0013_device_tokens_app_scope"
down_revision: str | Sequence[str] | None = "0012_device_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级：已有的令牌都只能同步照片，算开着同步，同步时间取最后使用时间。"""
    op.execute(
        """
        ALTER TABLE device_tokens
          ADD COLUMN photo_sync_enabled boolean NOT NULL DEFAULT false,
          ADD COLUMN photo_sync_seen_at timestamptz,
          DROP CONSTRAINT device_tokens_scope_check,
          ADD CONSTRAINT device_tokens_scope_check CHECK (scope IN ('photo_sync', 'app'))
        """
    )
    op.execute(
        """
        UPDATE device_tokens
        SET photo_sync_enabled = (scope = 'photo_sync'), photo_sync_seen_at = last_used_at
        """
    )


def downgrade() -> None:
    """降级：App 令牌没有对应的旧权限，直接删掉。"""
    op.execute("DELETE FROM device_tokens WHERE scope = 'app'")
    op.execute(
        """
        ALTER TABLE device_tokens
          DROP COLUMN photo_sync_enabled,
          DROP COLUMN photo_sync_seen_at,
          DROP CONSTRAINT device_tokens_scope_check,
          ADD CONSTRAINT device_tokens_scope_check CHECK (scope IN ('photo_sync'))
        """
    )
