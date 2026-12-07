"""平台的 ORM 表定义：settings、jobs、events、files。

表由迁移 ``0001_platform`` 创建（DDL 以迁移为准）；这里的定义让 ``Base.metadata`` 包含平台表，
其它领域用 ``alembic revision --autogenerate`` 时不会误生成删除平台表的语句。
平台代码读写这些表时多用参数化的 SQL 文本（SKIP LOCKED、部分索引上的 ON CONFLICT 等）。
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from cicada.platform.db import Base
from cicada.platform.jsonvalue import JsonValue


class SettingRow(Base):
    """``settings``：键值配置。"""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JobRow(Base):
    """``jobs``：任务队列。"""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="status"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'queued'"))
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("5"))
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "jobs_ready_idx",
    JobRow.priority.desc(),
    JobRow.run_after,
    JobRow.id,
    postgresql_where=JobRow.status == "queued",
)
Index(
    "jobs_dedupe_idx",
    JobRow.type,
    JobRow.dedupe_key,
    unique=True,
    postgresql_where=text("dedupe_key IS NOT NULL AND status IN ('queued', 'running')"),
)
Index("jobs_running_idx", JobRow.locked_at, postgresql_where=JobRow.status == "running")


class EventRow(Base):
    """``events``：事件日志（只追加）。"""

    __tablename__ = "events"
    __table_args__ = (CheckConstraint("type ~ '^[a-z]+\\.[a-z_]+\\.[a-z_]+$'", name="type"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_type: Mapped[str] = mapped_column(Text, nullable=False)
    subject_id: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("events_type_created_idx", EventRow.type, EventRow.created_at.desc())
Index("events_subject_idx", EventRow.subject_type, EventRow.subject_id, EventRow.created_at.desc())


class FileRow(Base):
    """``files``：文件元数据；文件内容在 ``<data_dir>/files`` 下。"""

    __tablename__ = "files"
    __table_args__ = (CheckConstraint("status IN ('pending', 'attached')", name="status"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    original_name: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("files_pending_idx", FileRow.created_at, postgresql_where=FileRow.status == "pending")
