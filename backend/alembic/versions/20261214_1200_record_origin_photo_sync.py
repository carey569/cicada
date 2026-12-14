"""记录来源增加 ``photo_sync``（iPhone 相册自动同步）。

iOS 相册同步设计 §3.2。

Revision ID: 0011_record_origin_photo_sync
Revises: 0010_photo_albums
Create Date: 2026-12-14 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_record_origin_photo_sync"
down_revision: str | Sequence[str] | None = "0010_photo_albums"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        ALTER TABLE records
          DROP CONSTRAINT records_origin_check,
          ADD CONSTRAINT records_origin_check CHECK (origin IN ('capture', 'chat', 'photo_sync'))
        """
    )


def downgrade() -> None:
    """降级：同步来的照片改记为 ``capture``（记录本身保留）。"""
    op.execute("UPDATE records SET origin = 'capture' WHERE origin = 'photo_sync'")
    op.execute(
        """
        ALTER TABLE records
          DROP CONSTRAINT records_origin_check,
          ADD CONSTRAINT records_origin_check CHECK (origin IN ('capture', 'chat'))
        """
    )
