"""records 的表：records、chunks（记录与检索详细设计 §3）。

``files`` 表由平台迁移创建，这里只引用。向量列 ``vector(1024)``，HNSW 索引用余弦距离；
关键词检索用应用层 jieba 分词后 ``to_tsvector('simple', ...)`` 写进 ``search_tsv``。

Revision ID: 0006_records
Revises: 0001_platform
Create Date: 2026-12-07 22:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006_records"
down_revision: str | Sequence[str] | None = "0001_platform"
branch_labels: str | Sequence[str] | None = ("records",)
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """升级。"""
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        CREATE TABLE records (
          id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          kind             text NOT NULL,
          origin           text NOT NULL DEFAULT 'capture',
          raw_text         text NOT NULL DEFAULT '',
          source_url       text,
          file_id          bigint CONSTRAINT records_file_id_fkey REFERENCES files(id),
          content          text,
          content_source   text,
          title            text,
          summary          text,
          tags             text[] NOT NULL DEFAULT '{}',
          title_by_user    boolean NOT NULL DEFAULT false,
          tags_by_user     boolean NOT NULL DEFAULT false,
          status           text NOT NULL DEFAULT 'pending',
          error            jsonb,
          warnings         text[] NOT NULL DEFAULT '{}',
          process_attempts integer NOT NULL DEFAULT 0,
          meta             jsonb NOT NULL DEFAULT '{}'::jsonb,
          idempotency_key  text CONSTRAINT records_idempotency_key_key UNIQUE,
          captured_at      timestamptz NOT NULL DEFAULT now(),
          processed_at     timestamptz,
          created_at       timestamptz NOT NULL DEFAULT now(),
          updated_at       timestamptz NOT NULL DEFAULT now(),
          deleted_at       timestamptz,
          CONSTRAINT records_kind_check
            CHECK (kind IN ('text', 'link', 'audio', 'image', 'file')),
          CONSTRAINT records_origin_check CHECK (origin IN ('capture', 'chat')),
          CONSTRAINT records_content_source_check
            CHECK (content_source IN ('raw', 'web', 'asr', 'ocr', 'pdf_text', 'docx', 'plain')),
          CONSTRAINT records_status_check
            CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
          CONSTRAINT records_link_url_check CHECK (kind <> 'link' OR source_url IS NOT NULL),
          CONSTRAINT records_file_ref_check
            CHECK (kind NOT IN ('audio', 'image', 'file') OR file_id IS NOT NULL)
        )
        """
    )
    # 时间线（「记」页、「库」页默认排序）
    op.execute(
        "CREATE INDEX records_timeline_idx ON records (captured_at DESC, id DESC) "
        "WHERE deleted_at IS NULL"
    )
    # 按类型筛选
    op.execute(
        "CREATE INDEX records_kind_timeline_idx ON records (kind, captured_at DESC) "
        "WHERE deleted_at IS NULL"
    )
    # 按标签筛选、统计标签词表
    op.execute("CREATE INDEX records_tags_idx ON records USING gin (tags) WHERE deleted_at IS NULL")
    # 找未完成的记录
    op.execute(
        "CREATE INDEX records_unfinished_idx ON records (status) "
        "WHERE status <> 'ready' AND deleted_at IS NULL"
    )
    # 重复上传检测、文件引用检查
    op.execute(
        "CREATE INDEX records_file_idx ON records (file_id, created_at DESC) "
        "WHERE file_id IS NOT NULL"
    )
    # 每日维护：清理删除超过 30 天的记录
    op.execute(
        "CREATE INDEX records_deleted_idx ON records (deleted_at) WHERE deleted_at IS NOT NULL"
    )

    op.execute(
        """
        CREATE TABLE chunks (
          id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          record_id   bigint NOT NULL
                      CONSTRAINT chunks_record_id_fkey REFERENCES records(id) ON DELETE CASCADE,
          idx         integer NOT NULL,
          text        text NOT NULL,
          char_start  integer NOT NULL,
          char_end    integer NOT NULL,
          kind        text NOT NULL,
          captured_at timestamptz NOT NULL,
          embedding   vector(1024),
          embed_model text,
          search_tsv  tsvector NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT chunks_record_id_idx_key UNIQUE (record_id, idx)
        )
        """
    )
    op.execute(
        "CREATE INDEX chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute("CREATE INDEX chunks_search_tsv_gin ON chunks USING gin (search_tsv)")
    op.execute("CREATE INDEX chunks_reindex_idx ON chunks (embed_model, id)")


def downgrade() -> None:
    """降级（保留 vector 扩展，其它领域可能还在用）。"""
    op.execute("DROP TABLE IF EXISTS chunks")
    op.execute("DROP TABLE IF EXISTS records")
