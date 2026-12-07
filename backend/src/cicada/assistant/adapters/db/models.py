"""assistant 的 ORM 模型：``conversations``、``turns``、``messages``。表由迁移 ``0007_assistant`` 创建
（DDL 以迁移为准，含 ``messages`` 的只追加触发器）。"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from cicada.platform.db import Base
from cicada.platform.jsonvalue import JsonValue


class ConversationRow(Base):
    """``conversations``：会话。"""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("title_source IN ('none', 'draft', 'auto', 'user')", name="title_source"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    title_source: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"))
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    model_params: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    context_start_turn_id: Mapped[int | None] = mapped_column(BigInteger)
    last_turn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "conversations_recent_idx",
    ConversationRow.last_turn_at.desc().nulls_last(),
    postgresql_where=ConversationRow.deleted_at.is_(None),
)


class TurnRow(Base):
    """``turns``：轮次。"""

    __tablename__ = "turns"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed', 'cancelled')", name="status"),
        CheckConstraint(
            "stop_reason IN ('final', 'max_steps', 'length', 'empty', 'model_error', "
            "'internal_error', 'interrupted', 'cancelled')",
            name="stop_reason",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    stop_reason: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    tools_digest: Mapped[str] = mapped_column(Text, nullable=False)
    usage: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    citations: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    reminder_refs: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error_code: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    heartbeat_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


Index(
    "turns_one_running",
    TurnRow.conversation_id,
    unique=True,
    postgresql_where=TurnRow.status == "running",
)
Index(
    "turns_idempotency",
    TurnRow.conversation_id,
    TurnRow.idempotency_key,
    unique=True,
    postgresql_where=TurnRow.idempotency_key.is_not(None),
)
Index("turns_conversation_idx", TurnRow.conversation_id, TurnRow.id)


class MessageRow(Base):
    """``messages``：会话日志（只追加，触发器禁止修改和删除）。"""

    __tablename__ = "messages"
    __table_args__ = (CheckConstraint("role IN ('user', 'assistant', 'tool')", name="role"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("conversations.id"), nullable=False
    )
    turn_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("turns.id"), nullable=False)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    reasoning_content: Mapped[str | None] = mapped_column(Text)
    tool_calls: Mapped[JsonValue | None] = mapped_column(JSONB(none_as_null=True))
    tool_call_id: Mapped[str | None] = mapped_column(Text)
    usage: Mapped[JsonValue | None] = mapped_column(JSONB(none_as_null=True))
    meta: Mapped[JsonValue] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("messages_conversation_idx", MessageRow.conversation_id, MessageRow.id)
Index("messages_turn_idx", MessageRow.turn_id, MessageRow.id)
