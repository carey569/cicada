"""模型层：llm_calls（每次模型调用的用量与费用）。

DDL 见模型层详细设计 §9.1。只追加，不更新、不删除。

Revision ID: 0002_llm
Revises: 0001_platform
Create Date: 2026-12-07 13:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_llm"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("llm",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE llm_calls (
          id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          kind                text NOT NULL CHECK (kind IN ('chat', 'embedding', 'asr')),
          role                text NOT NULL
                              CHECK (role IN ('agent', 'fast', 'vision', 'reflect', 'embedding', 'asr')),
          purpose             text NOT NULL,
          provider            text NOT NULL,
          model               text NOT NULL,
          conversation_id     bigint,
          turn_id             bigint,
          step                smallint,
          subject_type        text,
          subject_id          text,
          status              text NOT NULL CHECK (status IN ('ok', 'error')),
          finish_reason       text,
          input_tokens        integer,
          cache_hit_tokens    integer,
          output_tokens       integer,
          reasoning_tokens    integer,
          audio_ms            integer,
          latency_ms          integer NOT NULL,
          ttft_ms             integer,
          peak                boolean NOT NULL,
          cost_cny            numeric(12, 6) NOT NULL DEFAULT 0,
          request_id          text,
          provider_request_id text,
          error_code          text,
          error               text,
          created_at          timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX llm_calls_created_at_idx ON llm_calls (created_at)")
    op.execute(
        "CREATE INDEX llm_calls_conversation_idx ON llm_calls (conversation_id, turn_id) "
        "WHERE conversation_id IS NOT NULL"
    )


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE llm_calls")
