"""``llm_calls`` 的 ORM 定义。

表由迁移 ``0002_llm`` 创建（DDL 以迁移为准）；这里的定义让 ``Base.metadata`` 包含这张表，
``alembic revision --autogenerate`` 和 ``alembic check`` 不会误判。读写用参数化的 SQL 文本。
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from cicada.platform.db import Base


class LlmCallRow(Base):
    """``llm_calls``：每次真正发出的模型请求一条（只追加）。"""

    __tablename__ = "llm_calls"
    __table_args__ = (
        CheckConstraint("kind IN ('chat', 'embedding', 'asr')", name="kind"),
        CheckConstraint(
            "role IN ('agent', 'fast', 'vision', 'reflect', 'embedding', 'asr')", name="role"
        ),
        CheckConstraint("status IN ('ok', 'error')", name="status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[int | None] = mapped_column(BigInteger)
    turn_id: Mapped[int | None] = mapped_column(BigInteger)
    step: Mapped[int | None] = mapped_column(SmallInteger)
    subject_type: Mapped[str | None] = mapped_column(Text)
    subject_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    finish_reason: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_hit_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_tokens: Mapped[int | None] = mapped_column(Integer)
    audio_ms: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    ttft_ms: Mapped[int | None] = mapped_column(Integer)
    peak: Mapped[bool] = mapped_column(Boolean, nullable=False)
    cost_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    request_id: Mapped[str | None] = mapped_column(Text)
    provider_request_id: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("llm_calls_created_at_idx", LlmCallRow.created_at)
Index(
    "llm_calls_conversation_idx",
    LlmCallRow.conversation_id,
    LlmCallRow.turn_id,
    postgresql_where=LlmCallRow.conversation_id.is_not(None),
)
