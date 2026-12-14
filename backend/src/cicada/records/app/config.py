"""用例用到的限制和参数（由 ``module.py`` 从 ``CICADA_RECORDS_*`` 配置转换后注入）。"""

from dataclasses import dataclass, field
from datetime import timedelta

from ..domain.chunking import ChunkingParams
from ..domain.reminder_rules import ReminderPolicy

MB = 1024 * 1024


@dataclass(frozen=True)
class RecordsConfig:
    """records 的限制和参数（详细设计 §11）。"""

    max_text_chars: int = 50_000
    max_file_bytes: int = 50 * MB
    max_audio_seconds: int = 1200
    audio_transcode_seconds: int = 1260
    """转码时最多处理多少秒（超长音频不必全部转码，转完再判断是否超过上限）。"""
    max_content_chars: int = 1_000_000
    pdf_ocr_max_pages: int = 20
    vision_concurrency: int = 3
    duplicate_upload_window: timedelta = timedelta(minutes=10)
    future_capture_tolerance: timedelta = timedelta(minutes=5)
    """客户端给的记下时间比服务器快超过这么多，按服务器时间算。"""
    reminder_policy: ReminderPolicy = field(default_factory=ReminderPolicy)
    chunking: ChunkingParams = field(default_factory=ChunkingParams)
    embed_batch_size: int = 32
    enrich_head_chars: int = 7000
    enrich_tail_chars: int = 1000
    tag_vocabulary_size: int = 100
    search_candidates: int = 30
    search_rrf_k: int = 60
    search_min_similarity: float = 0.3
    search_max_results: int = 100
    process_max_attempts: int = 5
    deleted_retention: timedelta = timedelta(days=30)
    """删除记录后原文件保留多久（之后由每日维护清理）。"""
    reindex_batch_size: int = 200
    albums_max_photos_per_run: int = 600
    """每一轮整理最多登记多少张新照片。"""
    albums_max_rounds_per_run: int = 10
    """一次整理任务最多连续整理几轮（补传几千张历史照片时一晚整理完，多出的留给下一次）。"""
    albums_batch_size: int = 150
    """每次交给模型的最多照片数。"""
    albums_loose_window: timedelta = timedelta(days=3)
    """零散照片离新照片多近时再给模型看一次。"""
    albums_candidate_window: timedelta = timedelta(days=3)
    """已有相册的时间范围离这批照片多近时作为候选。"""
    albums_max_candidates: int = 20
    albums_register_chunk: int = 50
    """登记新照片时每多少张提交一次。"""
