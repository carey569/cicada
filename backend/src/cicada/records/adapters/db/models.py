"""records 的 ORM 模型：``records``、``chunks``（迁移 ``0006_records``），``albums``、``album_photos``
（迁移 ``0010_photo_albums``，同时给 records 加了 ``taken_at``）。DDL 以迁移为准。"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from cicada.platform.db import Base
from cicada.platform.jsonvalue import JsonValue
from cicada.platform.tables import FileRow

EMBEDDING_DIMENSIONS = 1024


class RecordRow(Base):
    """``records``：一条记录（原文不可变；软删除）。"""

    __tablename__ = "records"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('text', 'link', 'audio', 'image', 'file', 'insight')", name="kind"
        ),
        CheckConstraint("origin IN ('capture', 'chat', 'photo_sync', 'reflection')", name="origin"),
        CheckConstraint(
            "content_source IN ('raw', 'web', 'asr', 'ocr', 'pdf_text', 'docx', 'plain')",
            name="content_source",
        ),
        CheckConstraint("status IN ('pending', 'processing', 'ready', 'failed')", name="status"),
        CheckConstraint("kind <> 'link' OR source_url IS NOT NULL", name="link_url"),
        CheckConstraint(
            "kind NOT IN ('audio', 'image', 'file') OR file_id IS NOT NULL", name="file_ref"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'capture'"))
    raw_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    source_url: Mapped[str | None] = mapped_column(Text)
    # 直接引用 FileRow（而不是字符串 "files.id"）：保证 files 表注册进同一个 metadata，
    # 否则 API 进程（不加载迁移环境）在 flush 时解析不了这个外键
    file_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(FileRow.id))
    content: Mapped[str | None] = mapped_column(Text)
    content_source: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    title_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    tags_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    error: Mapped[JsonValue | None] = mapped_column(JSONB)
    warnings: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'")
    )
    process_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    meta: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "records_timeline_idx",
    RecordRow.captured_at.desc(),
    RecordRow.id.desc(),
    postgresql_where=RecordRow.deleted_at.is_(None),
)
Index(
    "records_kind_timeline_idx",
    RecordRow.kind,
    RecordRow.captured_at.desc(),
    postgresql_where=RecordRow.deleted_at.is_(None),
)
Index(
    "records_tags_idx",
    RecordRow.tags,
    postgresql_using="gin",
    postgresql_where=RecordRow.deleted_at.is_(None),
)
Index(
    "records_unfinished_idx",
    RecordRow.status,
    postgresql_where=text("status <> 'ready' AND deleted_at IS NULL"),
)
Index(
    "records_file_idx",
    RecordRow.file_id,
    RecordRow.created_at.desc(),
    postgresql_where=RecordRow.file_id.is_not(None),
)
Index(
    "records_deleted_idx",
    RecordRow.deleted_at,
    postgresql_where=RecordRow.deleted_at.is_not(None),
)


class ChunkRow(Base):
    """``chunks``：记录的分块（派生数据；``kind``、``captured_at`` 冗余自记录，便于就地过滤）。"""

    __tablename__ = "chunks"
    __table_args__ = (UniqueConstraint("record_id", "idx"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    record_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("records.id", ondelete="CASCADE"), nullable=False
    )
    idx: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    embed_model: Mapped[str | None] = mapped_column(Text)
    search_tsv: Mapped[str] = mapped_column(TSVECTOR, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index(
    "chunks_embedding_hnsw",
    ChunkRow.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)
Index("chunks_search_tsv_gin", ChunkRow.search_tsv, postgresql_using="gin")
Index("chunks_reindex_idx", ChunkRow.embed_model, ChunkRow.id)


class AlbumRow(Base):
    """``albums``：照片相册（照片相册设计 §3）。"""

    __tablename__ = "albums"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    title_by_user: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AlbumPhotoRow(Base):
    """``album_photos``：参与整理的每张图片一行（没有行的是还没整理过的新照片）。"""

    __tablename__ = "album_photos"
    __table_args__ = (
        CheckConstraint("state IN ('new', 'loose', 'grouped', 'excluded')", name="state"),
        CheckConstraint("(state = 'grouped') = (album_id IS NOT NULL)", name="grouped"),
    )

    record_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey(RecordRow.id, ondelete="CASCADE"), primary_key=True
    )
    album_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey(AlbumRow.id))
    state: Mapped[str] = mapped_column(Text, nullable=False)
    shot_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dhash: Mapped[int | None] = mapped_column(BigInteger)
    duplicate_of: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey(RecordRow.id, ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
