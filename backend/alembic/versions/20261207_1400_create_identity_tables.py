"""identity：login_attempts 表（登录限流、审计）。

密码哈希、JWT 密钥、会话纪元存在平台的 ``settings`` 表（键 ``identity.*``），不建新表。
DDL 见鉴权与安全详细设计 §2.2。

Revision ID: 0003_identity
Revises: 0001_platform
Create Date: 2026-12-07 14:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_identity"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("identity",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE login_attempts (
          id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          client_ip   inet        NOT NULL,
          user_agent  text,
          succeeded   boolean     NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX login_attempts_ip_time_idx ON login_attempts (client_ip, created_at DESC)"
    )
    op.execute("CREATE INDEX login_attempts_time_idx ON login_attempts (created_at DESC)")


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE IF EXISTS login_attempts")
