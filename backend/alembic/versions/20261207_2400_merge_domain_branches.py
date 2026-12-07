"""合并各领域的迁移分支。

各领域开发时各自从 ``0001_platform`` 分出迁移分支；这里合并成一个 head，之后的迁移都接在它后面。

Revision ID: 0008_merge_domains
Revises: 0002_llm, 0003_identity, 0004_notifications, 0005_reminders, 0006_records, 0007_assistant
Create Date: 2026-12-07
"""

from collections.abc import Sequence

revision: str = "0008_merge_domains"
down_revision: str | Sequence[str] | None = (
    "0002_llm",
    "0003_identity",
    "0004_notifications",
    "0005_reminders",
    "0006_records",
    "0007_assistant",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """只合并分支，没有结构变化。"""


def downgrade() -> None:
    """只合并分支，没有结构变化。"""
