"""照片相册：records.taken_at、albums、album_photos。

照片相册设计 §2、§3（docs/design/2026-12-11-photo-albums-design.md）。

Revision ID: 0010_photo_albums
Revises: 0009_reminder_advance
Create Date: 2026-12-11 12:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_photo_albums"
down_revision: str | Sequence[str] | None = "0009_reminder_advance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute("ALTER TABLE records ADD COLUMN taken_at timestamptz")
    op.execute(
        """
        CREATE TABLE albums (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          title         text NOT NULL,
          summary       text NOT NULL DEFAULT '',
          title_by_user boolean NOT NULL DEFAULT false,
          started_at    timestamptz NOT NULL,
          ended_at      timestamptz NOT NULL,
          created_at    timestamptz NOT NULL DEFAULT now(),
          updated_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX albums_span_idx ON albums (ended_at DESC, id DESC)")
    op.execute(
        """
        CREATE TABLE album_photos (
          record_id    bigint PRIMARY KEY
                       CONSTRAINT album_photos_record_id_fkey REFERENCES records(id) ON DELETE CASCADE,
          album_id     bigint CONSTRAINT album_photos_album_id_fkey REFERENCES albums(id),
          state        text NOT NULL,
          shot_at      timestamptz NOT NULL,
          dhash        bigint,
          duplicate_of bigint
                       CONSTRAINT album_photos_duplicate_of_fkey REFERENCES records(id) ON DELETE SET NULL,
          updated_at   timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT album_photos_state_check
            CHECK (state IN ('new', 'loose', 'grouped', 'excluded')),
          CONSTRAINT album_photos_grouped_check CHECK ((state = 'grouped') = (album_id IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX album_photos_album_idx ON album_photos (album_id, shot_at) "
        "WHERE album_id IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX album_photos_open_idx ON album_photos (shot_at) "
        "WHERE state IN ('new', 'loose')"
    )


def downgrade() -> None:
    """降级：删掉相册和拍摄时间（记录里的 meta.album 留着无害）。"""
    op.execute("DROP TABLE IF EXISTS album_photos")
    op.execute("DROP TABLE IF EXISTS albums")
    op.execute("ALTER TABLE records DROP COLUMN IF EXISTS taken_at")
