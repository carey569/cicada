"""identity 的 ORM 模型：``login_attempts``（DDL 以迁移 ``0003_identity`` 为准）、
``device_tokens``（迁移 ``0012_device_tokens``）。

密码哈希、JWT 密钥、会话纪元存在平台的 ``settings`` 表里，见 ``credential_store.py``。
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    Text,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from cicada.platform.db import Base


class LoginAttemptRow(Base):
    """一次登录尝试。保留 90 天，登录成功时顺手清理更早的。"""

    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    client_ip: Mapped[str] = mapped_column(INET, nullable=False)
    user_agent: Mapped[str | None] = mapped_column(Text)
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


Index("login_attempts_ip_time_idx", LoginAttemptRow.client_ip, LoginAttemptRow.created_at.desc())
Index("login_attempts_time_idx", LoginAttemptRow.created_at.desc())


class DeviceTokenRow(Base):
    """一个设备令牌（只存令牌的 sha256）。"""

    __tablename__ = "device_tokens"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 64", name="name"),
        CheckConstraint("scope IN ('photo_sync', 'app')", name="scope"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    session_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idle_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    photo_sync_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    photo_sync_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
