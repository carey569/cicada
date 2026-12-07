"""identity 的 ORM 模型：``login_attempts``（DDL 以迁移 ``0003_identity`` 为准）。

密码哈希、JWT 密钥、会话纪元存在平台的 ``settings`` 表里，见 ``credential_store.py``。
"""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Identity, Index, Text, func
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
