"""Phase 1 自进化表（memory、evolution）与 records/assistant 扩展列。

详细设计见 ``docs/design/2026-12-07-self-evolution-detailed-design.md``。

Revision ID: 0014_phase1_memory_evolution
Revises: 0013_device_tokens_app_scope
Create Date: 2026-12-24 15:50:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014_phase1_memory_evolution"
down_revision: str | Sequence[str] | None = "0013_device_tokens_app_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级：扩展 records/conversations/turns，新建 memory 与 evolution 的全部 Phase 1 表。"""
    op.execute(
        """
        ALTER TABLE records
          DROP CONSTRAINT records_kind_check,
          ADD CONSTRAINT records_kind_check
            CHECK (kind IN ('text', 'link', 'audio', 'image', 'file', 'insight')),
          DROP CONSTRAINT records_origin_check,
          ADD CONSTRAINT records_origin_check
            CHECK (origin IN ('capture', 'chat', 'photo_sync', 'reflection'))
        """
    )

    op.execute("ALTER TABLE conversations ADD COLUMN context_summary text")
    op.execute("ALTER TABLE turns ADD COLUMN fragments jsonb NOT NULL DEFAULT '{}'::jsonb")

    op.execute(
        """
        CREATE TABLE memories (
          id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          kind             text NOT NULL
                           CHECK (kind IN ('fact','preference','goal','person','habit_pattern','value')),
          section          text NOT NULL
                           CHECK (section IN ('basic','work','relations','health','interests','goals','preferences','values')),
          subject          text,
          content          text NOT NULL,
          embedding        vector(1024) NOT NULL,
          embed_model      text NOT NULL,
          confidence       real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
          importance       smallint NOT NULL CHECK (importance BETWEEN 1 AND 5),
          status           text NOT NULL DEFAULT 'active'
                           CHECK (status IN ('active','dormant','superseded','retracted')),
          pinned           boolean NOT NULL DEFAULT false,
          sensitive        boolean NOT NULL DEFAULT false,
          source_refs      jsonb NOT NULL DEFAULT '[]'::jsonb,
          valid_from       date,
          valid_to         date,
          superseded_by    bigint REFERENCES memories(id),
          access_count     integer NOT NULL DEFAULT 0,
          last_accessed_at timestamptz,
          created_by       text NOT NULL CHECK (created_by IN ('extractor','user','feedback')),
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX memories_embedding_hnsw ON memories USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute(
        "CREATE INDEX memories_active_section ON memories (section, importance DESC) "
        "WHERE status = 'active'"
    )
    op.execute("CREATE INDEX memories_status ON memories (status)")

    op.execute(
        """
        CREATE TABLE memory_cursors (
          source_type   text NOT NULL CHECK (source_type IN ('conversation')),
          source_id     bigint NOT NULL,
          last_turn_id  text NOT NULL,
          updated_at    timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (source_type, source_id)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE profile_versions (
          id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          version           integer NOT NULL UNIQUE,
          sections          jsonb NOT NULL,
          content_md        text NOT NULL,
          diff_md           text,
          reason            text NOT NULL,
          created_by        text NOT NULL
                            CHECK (created_by IN ('nightly','user_edit','rollback','proposal')),
          based_on_version  integer,
          created_at        timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    op.execute(
        """
        CREATE TABLE feedback (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          target_type   text NOT NULL
                        CHECK (target_type IN ('message','record','reminder','memory','profile','guideline','skill','skill_run','reflection')),
          target_id     text NOT NULL,
          kind          text NOT NULL
                        CHECK (kind IN ('thumb','correction','instruction','edit','undo','retry_question','snooze_pattern','unused')),
          value         smallint CHECK (value IN (-1, 0, 1)),
          comment       text,
          signal        text NOT NULL CHECK (signal IN ('explicit','implicit')),
          detected_by   text NOT NULL CHECK (detected_by IN ('ui','rule','llm')),
          context       jsonb NOT NULL DEFAULT '{}'::jsonb,
          handled_at    timestamptz,
          created_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX feedback_unhandled ON feedback (created_at) WHERE handled_at IS NULL")
    op.execute("CREATE INDEX feedback_target ON feedback (target_type, target_id)")

    op.execute(
        """
        CREATE TABLE guidelines (
          id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          scope          text NOT NULL
                         CHECK (scope IN ('global','chat','capture','reminder','reflection','decision')),
          content        text NOT NULL,
          source         text NOT NULL CHECK (source IN ('user_instruction','feedback_cluster','manual')),
          status         text NOT NULL CHECK (status IN ('proposed','active','retired','rejected')),
          supersedes_id  bigint REFERENCES guidelines(id),
          evidence       jsonb NOT NULL DEFAULT '[]'::jsonb,
          created_at     timestamptz NOT NULL DEFAULT now(),
          activated_at   timestamptz,
          retired_at     timestamptz
        )
        """
    )
    op.execute("CREATE INDEX guidelines_active ON guidelines (scope) WHERE status = 'active'")

    op.execute(
        """
        CREATE TABLE evolutions (
          id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          mechanism       text NOT NULL
                          CHECK (mechanism IN ('memory','profile','guideline','param','reflection','skill')),
          action          text NOT NULL,
          target_type     text NOT NULL,
          target_id       text NOT NULL,
          before          jsonb,
          after           jsonb,
          reason          text NOT NULL,
          evidence        jsonb NOT NULL DEFAULT '[]'::jsonb,
          status          text NOT NULL CHECK (status IN ('proposed','applied','rejected','rolled_back')),
          importance      text NOT NULL CHECK (importance IN ('minor','major')),
          rollback_of     bigint REFERENCES evolutions(id),
          suppress_key    text,
          created_at      timestamptz NOT NULL DEFAULT now(),
          applied_at      timestamptz,
          resolved_at     timestamptz
        )
        """
    )
    op.execute("CREATE INDEX evolutions_list ON evolutions (importance, created_at DESC)")
    op.execute(
        "CREATE INDEX evolutions_target ON evolutions (target_type, target_id, created_at DESC)"
    )
    op.execute("CREATE INDEX evolutions_suppress ON evolutions (suppress_key, created_at DESC)")

    op.execute(
        """
        CREATE TABLE reflections (
          id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          period        text NOT NULL CHECK (period IN ('daily','weekly','monthly')),
          period_start  date NOT NULL,
          period_end    date NOT NULL,
          content_md    text NOT NULL,
          highlights    jsonb NOT NULL DEFAULT '{}'::jsonb,
          record_id     bigint,
          notified      boolean NOT NULL DEFAULT false,
          created_at    timestamptz NOT NULL DEFAULT now(),
          UNIQUE (period, period_start)
        )
        """
    )


def downgrade() -> None:
    """降级：删除 Phase 1 表与新增列。"""
    op.execute("DROP TABLE IF EXISTS reflections")
    op.execute("DROP TABLE IF EXISTS evolutions")
    op.execute("DROP TABLE IF EXISTS guidelines")
    op.execute("DROP TABLE IF EXISTS feedback")
    op.execute("DROP TABLE IF EXISTS profile_versions")
    op.execute("DROP TABLE IF EXISTS memory_cursors")
    op.execute("DROP TABLE IF EXISTS memories")
    op.execute("ALTER TABLE turns DROP COLUMN IF EXISTS fragments")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS context_summary")
    op.execute("DELETE FROM records WHERE kind = 'insight'")
    op.execute("UPDATE records SET origin = 'capture' WHERE origin = 'reflection'")
    op.execute(
        """
        ALTER TABLE records
          DROP CONSTRAINT records_kind_check,
          ADD CONSTRAINT records_kind_check
            CHECK (kind IN ('text', 'link', 'audio', 'image', 'file')),
          DROP CONSTRAINT records_origin_check,
          ADD CONSTRAINT records_origin_check
            CHECK (origin IN ('capture', 'chat', 'photo_sync'))
        """
    )
