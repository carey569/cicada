"""assistant 的表：conversations、turns、messages，以及 messages 的只追加触发器（问答 agent 详细设计 §2.3）。

相对详细设计的变化：轮次状态和结束原因加了 ``cancelled``（「停止生成」，共用约定第 11 节第 3 条）；
``messages`` 加了按轮次取消息的索引。

Revision ID: 0007_assistant
Revises: 0001_platform
Create Date: 2026-12-07 23:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007_assistant"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("assistant",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute(
        """
        CREATE TABLE conversations (
          id                     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          title                  text,
          title_source           text NOT NULL DEFAULT 'none',
          provider               text NOT NULL,
          model                  text NOT NULL,
          model_params           jsonb NOT NULL DEFAULT '{}'::jsonb,
          context_start_turn_id  bigint,
          last_turn_at           timestamptz,
          created_at             timestamptz NOT NULL DEFAULT now(),
          updated_at             timestamptz NOT NULL DEFAULT now(),
          deleted_at             timestamptz,
          CONSTRAINT conversations_title_source_check
            CHECK (title_source IN ('none', 'draft', 'auto', 'user'))
        )
        """
    )
    op.execute(
        "CREATE INDEX conversations_recent_idx ON conversations "
        "(last_turn_at DESC NULLS LAST) WHERE deleted_at IS NULL"
    )

    op.execute(
        """
        CREATE TABLE turns (
          id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          conversation_id  bigint NOT NULL,
          status           text NOT NULL,
          stop_reason      text,
          idempotency_key  text,
          steps            integer NOT NULL DEFAULT 0,
          system_prompt    text NOT NULL,
          tools_digest     text NOT NULL,
          usage            jsonb NOT NULL DEFAULT '{}'::jsonb,
          citations        jsonb NOT NULL DEFAULT '[]'::jsonb,
          reminder_refs    jsonb NOT NULL DEFAULT '[]'::jsonb,
          error_code       text,
          error_message    text,
          started_at       timestamptz NOT NULL DEFAULT now(),
          heartbeat_at     timestamptz NOT NULL DEFAULT now(),
          finished_at      timestamptz,
          CONSTRAINT turns_conversation_id_fkey
            FOREIGN KEY (conversation_id) REFERENCES conversations (id),
          CONSTRAINT turns_status_check
            CHECK (status IN ('running', 'completed', 'failed', 'cancelled')),
          CONSTRAINT turns_stop_reason_check
            CHECK (stop_reason IN ('final', 'max_steps', 'length', 'empty', 'model_error',
                                   'internal_error', 'interrupted', 'cancelled'))
        )
        """
    )
    # 同一会话同一时刻只能有一个进行中的轮次：靠数据库保证，并发请求不会穿透
    op.execute(
        "CREATE UNIQUE INDEX turns_one_running ON turns (conversation_id) WHERE status = 'running'"
    )
    op.execute(
        "CREATE UNIQUE INDEX turns_idempotency ON turns (conversation_id, idempotency_key) "
        "WHERE idempotency_key IS NOT NULL"
    )
    op.execute("CREATE INDEX turns_conversation_idx ON turns (conversation_id, id)")

    op.execute(
        """
        CREATE TABLE messages (
          id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          conversation_id    bigint NOT NULL,
          turn_id            bigint NOT NULL,
          step               integer NOT NULL,
          role               text NOT NULL,
          content            jsonb NOT NULL,
          reasoning_content  text,
          tool_calls         jsonb,
          tool_call_id       text,
          usage              jsonb,
          meta               jsonb NOT NULL DEFAULT '{}'::jsonb,
          created_at         timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT messages_conversation_id_fkey
            FOREIGN KEY (conversation_id) REFERENCES conversations (id),
          CONSTRAINT messages_turn_id_fkey FOREIGN KEY (turn_id) REFERENCES turns (id),
          CONSTRAINT messages_role_check CHECK (role IN ('user', 'assistant', 'tool'))
        )
        """
    )
    op.execute("CREATE INDEX messages_conversation_idx ON messages (conversation_id, id)")
    op.execute("CREATE INDEX messages_turn_idx ON messages (turn_id, id)")

    # 只追加：禁止修改和删除（TRUNCATE 不受影响，测试清库和以后的受控维护命令用它）
    op.execute(
        """
        CREATE FUNCTION messages_append_only() RETURNS trigger AS $$
        BEGIN
          RAISE EXCEPTION 'messages is append-only';
        END $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER messages_no_update BEFORE UPDATE OR DELETE ON messages
          FOR EACH ROW EXECUTE FUNCTION messages_append_only()
        """
    )


def downgrade() -> None:
    """降级。"""
    op.execute("DROP TABLE IF EXISTS messages")
    op.execute("DROP FUNCTION IF EXISTS messages_append_only()")
    op.execute("DROP TABLE IF EXISTS turns")
    op.execute("DROP TABLE IF EXISTS conversations")
