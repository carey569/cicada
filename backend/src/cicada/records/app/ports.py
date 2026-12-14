"""records 的端口（``Protocol``）和端口上传递的数据类型（frozen dataclass）。

适配器按结构匹配实现这些端口（详细设计 §4；新增 ``AudioTranscoder``、``Tokenizer``、
``ReminderScheduler``、``ReminderLookup``、``UserContext``、``Clock``）。
"""

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol, Self
from zoneinfo import ZoneInfo

from ..domain.albums import (
    Album,
    AlbumId,
    AlbumPhoto,
    PhotoForPlanning,
    PhotoState,
    ProposedAlbum,
)
from ..domain.chunking import Chunk
from ..domain.model import (
    AlbumRef,
    FileId,
    ProcessingStatus,
    Record,
    RecordId,
    RecordKind,
    RecordOrigin,
    ReminderIntent,
)
from ..domain.ranking import ChunkHit

# ---------------------------------------------------------------------------
# 仓储与事务
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecordListQuery:
    """时间线 / 库列表的过滤和分页（不带搜索词）。"""

    kinds: tuple[RecordKind, ...] = ()
    tags: tuple[str, ...] = ()
    since: datetime | None = None
    until: datetime | None = None
    statuses: tuple[ProcessingStatus, ...] = ()
    exclude_origins: tuple[RecordOrigin, ...] = ()
    page: int = 1
    page_size: int = 20


@dataclass(frozen=True)
class RecordPage:
    """一页记录和总数。"""

    items: list[Record]
    total: int


@dataclass(frozen=True)
class TagCount:
    """标签词表的一项。"""

    tag: str
    count: int


@dataclass(frozen=True)
class ChunkForReindex:
    """重建索引时读出的一块（带所属记录的标题、标签、摘要）。"""

    chunk_id: int
    record_id: RecordId
    idx: int
    text: str
    title: str | None
    tags: tuple[str, ...]
    summary: str | None
    album: AlbumRef | None = None
    """所在相册（标签分词里带上相册名和摘要）。"""


@dataclass(frozen=True)
class ChunkEmbedding:
    """重算出的向量。"""

    chunk_id: int
    embedding: tuple[float, ...]
    embed_model: str


@dataclass(frozen=True)
class ChunkTokens:
    """重算出的分词。"""

    chunk_id: int
    label_tokens: tuple[str, ...]
    text_tokens: tuple[str, ...]


class RecordRepository(Protocol):
    """``records``、``chunks`` 两张表。"""

    async def add(self, record: Record) -> Record:
        """插入并返回带 ID 的记录。

        Raises:
            DuplicateIdempotencyKeyError: ``idempotency_key`` 已存在（并发重复提交）。
        """
        ...

    async def get(self, record_id: RecordId, *, for_update: bool = False) -> Record:
        """按 ID 取未删除的记录。

        Raises:
            RecordNotFoundError: 不存在或已删除。
        """
        ...

    async def find(self, record_id: RecordId, *, for_update: bool = False) -> Record | None:
        """按 ID 取（含已删除的）；不存在返回 None。流水线用它发现「处理中被删除」。"""
        ...

    async def find_by_idempotency_key(self, key: str) -> Record | None:
        """按幂等键找（含已删除的）。"""
        ...

    async def find_latest_by_file(self, file_id: FileId) -> Record | None:
        """引用这个文件、未删除的最新一条记录（重复上传检测）。"""
        ...

    async def find_deleted_by_file(self, file_id: FileId) -> Record | None:
        """引用这个文件、已删除的最新一条记录（相册同步：删过的照片不再同步）。"""
        ...

    async def known_idempotency_keys(self, keys: Sequence[str]) -> set[str]:
        """这些幂等键里已经有记录的（含已删除的）。"""
        ...

    async def save(self, record: Record) -> None:
        """保存修改（``updated_at`` 由仓储写入）。"""
        ...

    async def list_page(self, query: RecordListQuery) -> RecordPage:
        """按 ``captured_at DESC, id DESC`` 分页（只含未删除的）。"""
        ...

    async def get_many(self, record_ids: Sequence[RecordId]) -> dict[RecordId, Record]:
        """批量取未删除的记录。"""
        ...

    async def replace_chunks(self, record: Record, chunks: Sequence[Chunk]) -> None:
        """整体替换一条记录的分块（``kind``、``captured_at`` 冗余写入）。"""
        ...

    async def delete_chunks(self, record_id: RecordId) -> None:
        """删除一条记录的全部分块。"""
        ...

    async def update_head_chunk_labels(
        self, record_id: RecordId, label_tokens: Sequence[str]
    ) -> None:
        """改标题、标签后重算第 0 块的 A 权重分词（正文分词和向量不变）。"""
        ...

    async def tag_vocabulary(self, limit: int = 100) -> list[TagCount]:
        """已有标签，按使用次数降序。"""
        ...

    async def chunks_needing_reindex(
        self, embed_model: str, after_id: int, limit: int
    ) -> list[ChunkForReindex]:
        """``embed_model`` 不是当前模型（含空向量）、ID 大于 ``after_id`` 的分块，按 ID 升序。"""
        ...

    async def update_chunk_embeddings(self, rows: Sequence[ChunkEmbedding]) -> None:
        """批量写回向量。"""
        ...

    async def clear_embedding_warnings(self, embed_model: str) -> int:
        """全部分块都已是当前模型的记录，去掉 ``embedding_failed`` 警告；返回条数。"""
        ...

    async def chunks_after(self, after_id: int, limit: int) -> list[ChunkForReindex]:
        """ID 大于 ``after_id`` 的分块（重建分词用），按 ID 升序。"""
        ...

    async def update_chunk_tokens(self, rows: Sequence[ChunkTokens]) -> None:
        """批量重写 ``search_tsv``。"""
        ...

    async def attach_file(self, file_id: FileId) -> None:
        """在本事务里把文件标成已挂接（平台的文件存储才不会把它当未挂接文件清理）。"""
        ...

    async def purge_deleted(self, before: datetime) -> tuple[int, list[FileId]]:
        """物理删除 ``deleted_at < before`` 的记录（分块级联删除），返回条数和它们引用过的文件 ID。"""
        ...

    async def is_file_referenced(self, file_id: FileId) -> bool:
        """还有没有记录（含未过期的已删除记录）引用这个文件（``file_id`` 或 ``meta.web.fileId``）。"""
        ...

    async def all_for_export(self) -> list[Record]:
        """全部未删除的记录，按 ``captured_at``、``id`` 升序（数据导出用）。"""
        ...


@dataclass(frozen=True)
class CandidateAlbum:
    """交给模型的候选相册：新照片可以加进去。"""

    id: AlbumId
    title: str
    summary: str
    started_at: datetime
    ended_at: datetime
    photo_count: int
    sample_titles: tuple[str, ...]
    """前几张照片的标题。"""


class AlbumRepository(Protocol):
    """``albums``、``album_photos`` 两张表（照片相册设计 §3）。只读写未删除的记录对应的照片。"""

    async def unregistered_images(self, limit: int) -> list[Record]:
        """还没有 ``album_photos`` 行、已加工完成、未删除的图片记录，按记下时间升序。"""
        ...

    async def register(self, record_id: RecordId, shot_at: datetime, dhash: int | None) -> None:
        """登记一张新照片（``state = new``）；已经登记过的不变。"""
        ...

    async def open_photos(
        self,
        state: PhotoState,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[PhotoForPlanning]:
        """某个状态（``new`` 或 ``loose``）的照片，可按 ``shot_at`` 范围过滤，按时间升序。"""
        ...

    async def candidate_albums(
        self, since: datetime, until: datetime, limit: int
    ) -> list[CandidateAlbum]:
        """时间范围和 ``[since, until]`` 有重叠的相册，按结束时间倒序。"""
        ...

    async def get(self, album_id: AlbumId, *, for_update: bool = False) -> Album:
        """按 ID 取。

        Raises:
            AlbumNotFoundError: 不存在。
        """
        ...

    async def add(self, album: Album) -> Album:
        """插入并返回带 ID 的相册。"""
        ...

    async def save(self, album: Album) -> None:
        """保存标题、摘要、时间范围（``updated_at`` 由仓储写入）。"""
        ...

    async def delete(self, album_id: AlbumId) -> None:
        """删除相册（调用前照片都已经移出）。"""
        ...

    async def assign(self, album_id: AlbumId, record_ids: Sequence[RecordId]) -> list[RecordId]:
        """把 ``new`` / ``loose`` 的照片放进相册；返回实际放进去的（其它状态的不动）。"""
        ...

    async def mark_loose(self, record_ids: Sequence[RecordId]) -> None:
        """``new`` / ``loose`` 的照片改为 ``loose``（模型看过，没归组）。"""
        ...

    async def exclude(self, record_ids: Sequence[RecordId]) -> None:
        """改为 ``excluded``，移出相册，清掉重复标记（用户移出、解散）。"""
        ...

    async def set_duplicates(self, duplicates: Mapping[RecordId, RecordId | None]) -> None:
        """写回重复标记。"""
        ...

    async def photo(self, record_id: RecordId) -> AlbumPhoto | None:
        """一张照片的整理信息；没登记或记录已删除时为 None。"""
        ...

    async def members(self, album_id: AlbumId) -> list[AlbumPhoto]:
        """相册里的照片（未删除的记录），按拍摄时间升序，带记录标题。"""
        ...

    async def empty_albums(self) -> list[AlbumId]:
        """没有任何未删除照片的相册。"""
        ...

    async def list_page(self, page: int, page_size: int) -> tuple[list[Album], int]:
        """按结束时间倒序分页，返回这一页和总数。"""
        ...

    async def organizing(self) -> bool:
        """整理任务是否在排队或执行。"""
        ...


class JobQueue(Protocol):
    """任务队列（与记录写在同一个事务里）。"""

    async def enqueue(
        self,
        type: str,
        payload: Mapping[str, object],
        *,
        run_after: datetime | None = None,
        dedupe_key: str | None = None,
        priority: int = 0,
        max_attempts: int | None = None,
    ) -> int | None:
        """入队；同类型同去重键已有任务在排队或执行时返回 None。"""
        ...


class EventLog(Protocol):
    """事件日志（与记录写在同一个事务里）。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


class UnitOfWork(Protocol):
    """一次事务：退出时未提交的修改全部回滚。"""

    @property
    def records(self) -> RecordRepository:
        """记录仓储。"""
        ...

    @property
    def albums(self) -> AlbumRepository:
        """相册仓储。"""
        ...

    @property
    def jobs(self) -> JobQueue:
        """任务队列。"""
        ...

    @property
    def events(self) -> EventLog:
        """事件日志。"""
        ...

    async def __aenter__(self) -> Self:
        """开始事务。"""
        ...

    async def __aexit__(self, *exc_info: object) -> None:
        """回滚未提交的修改。"""
        ...

    async def commit(self) -> None:
        """提交。"""
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]


# ---------------------------------------------------------------------------
# 文件
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredUpload:
    """已存好的上传文件（按 sha256 去重）。"""

    file_id: FileId
    sha256: str
    mime: str
    """按文件头识别出的真实类型（文本为 ``text/plain`` / ``text/markdown``）。"""
    size: int
    name: str | None


class FileStore(Protocol):
    """包装平台层的文件存储。"""

    async def save_upload(
        self, stream: AsyncIterator[bytes], *, filename: str | None, max_bytes: int
    ) -> StoredUpload:
        """边收边检查（大小、真实类型白名单）边写盘。

        Raises:
            FileTooLargeError: 超过上限（含解压后超限）。
            UnsupportedMediaTypeError: 类型不在白名单。
        """
        ...

    async def save_fetched(self, data: bytes, *, filename: str | None, mime: str) -> StoredUpload:
        """保存抓取到的文件（链接指向的 PDF）。"""
        ...

    async def read(self, file_id: FileId) -> bytes:
        """读出全部内容。

        Raises:
            RecordFileMissingError: 文件记录或磁盘文件不存在。
        """
        ...

    async def local_path(self, file_id: FileId) -> Path:
        """磁盘路径（给 ffmpeg、下载用）。

        Raises:
            RecordFileMissingError: 文件记录或磁盘文件不存在。
        """
        ...

    async def sha256(self, file_id: FileId) -> str:
        """文件的 sha256（数据导出时作文件名）。

        Raises:
            RecordFileMissingError: 文件记录不存在。
        """
        ...

    async def delete(self, file_id: FileId) -> bool:
        """删除文件记录和磁盘文件。"""
        ...


# ---------------------------------------------------------------------------
# 正文提取
# ---------------------------------------------------------------------------


AudioFormat = Literal["ogg_opus", "mp3", "wav"]
"""转码后的音频格式（``ogg_opus`` 是 Ogg 封装的 Opus）。"""


@dataclass(frozen=True)
class AudioRequirements:
    """语音转写服务对输入音频的要求（来自 ASR 模型的配置）。"""

    formats: tuple[AudioFormat, ...]
    """支持的格式，按优先顺序；转码时取第一个转码器也能产出的。"""
    segment_seconds: int | None = None
    """更长的音频切成不超过这么长的段，逐段转写后拼接；None 表示不切。"""


@dataclass(frozen=True)
class AudioSegment:
    """转码后的一段音频。"""

    data: bytes
    start_ms: int
    """这一段在整段录音里的起点。"""
    duration_ms: int | None
    """读不到时为 None。"""


@dataclass(frozen=True)
class TranscodedAudio:
    """转码结果（16 kHz 单声道）：一段，或按时长切开的几段。"""

    format: AudioFormat
    segments: tuple[AudioSegment, ...]
    duration_seconds: float | None
    """整段的时长；读不到时为 None。"""


class AudioTranscoder(Protocol):
    """ffmpeg 转码。"""

    @property
    def formats(self) -> tuple[AudioFormat, ...]:
        """能产出的格式。"""
        ...

    async def transcode(
        self,
        src: Path,
        *,
        fmt: AudioFormat,
        max_seconds: int,
        segment_seconds: int | None = None,
    ) -> TranscodedAudio:
        """转成 16 kHz 单声道的 ``fmt``，最多处理 ``max_seconds`` 秒；时长超过 ``segment_seconds``
        时切成不超过这么长的几段。

        Raises:
            PermanentProcessingError: 解码失败（``UNSUPPORTED_MEDIA_TYPE``）。
            TransientProcessingError: 超时。
        """
        ...


@dataclass(frozen=True)
class TranscriptSegment:
    """转写稿的一句。"""

    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class Transcript:
    """转写结果；静音时 ``text`` 为空。"""

    text: str
    duration_ms: int
    utterances: tuple[TranscriptSegment, ...] = ()
    log_id: str | None = None


class Transcriber(Protocol):
    """语音转写（``asr`` 角色）。"""

    @property
    def requirements(self) -> AudioRequirements:
        """对输入音频的要求（格式、切段长度）。"""
        ...

    async def transcribe(
        self,
        audio: bytes,
        fmt: AudioFormat,
        *,
        record_id: RecordId,
        duration_ms: int | None = None,
    ) -> Transcript:
        """转写一段音频（``fmt`` 取自 ``requirements.formats``）。

        Args:
            audio: 转码后的音频。
            fmt: 音频格式。
            record_id: 记账用。
            duration_ms: 这一段的时长（转写服务不返回时长时用它）。

        Raises:
            TransientProcessingError: 服务暂时不可用。
            PermanentProcessingError: 格式不对等不会好的错误。
        """
        ...


@dataclass(frozen=True)
class WebPage:
    """抓取并抽取出正文的网页（或纯文本）。"""

    final_url: str
    text: str
    title: str | None = None
    site_name: str | None = None
    author: str | None = None
    published_at: str | None = None
    canonical_url: str | None = None


@dataclass(frozen=True)
class WebFile:
    """链接指向的文件（PDF），已存入文件存储。"""

    final_url: str
    file: StoredUpload
    data: bytes


class WebPageFetcher(Protocol):
    """抓取链接（SSRF 检查 + trafilatura）。"""

    async def fetch(self, url: str) -> WebPage | WebFile:
        """抓取。

        Raises:
            LinkFetchError: 被拦截、超时、4xx/5xx、内容类型不支持、正文为空等。
        """
        ...


@dataclass(frozen=True)
class ImageReading:
    """图片识别结果。"""

    ocr_text: str
    description: str
    image_type: str


class ImageReader(Protocol):
    """图片 OCR 和描述（``vision`` 角色）。"""

    async def read(
        self, image: bytes, mime: str, *, record_id: RecordId, page_hint: int | None = None
    ) -> ImageReading:
        """识别一张图片（适配器负责预处理：旋转、缩放、去 EXIF）。

        Raises:
            TransientProcessingError: 服务暂时不可用。
            PermanentProcessingError: 图片打不开、模型拒绝、输出不合格。
        """
        ...


@dataclass(frozen=True)
class DocumentPage:
    """文档的一页（PDF）；``text`` 是抽出的文字。"""

    page: int
    text: str


@dataclass(frozen=True)
class ParsedDocument:
    """解析结果。

    Attributes:
        format: ``pdf``、``docx``、``plain``。
        text: 全文（PDF 时为空，用 ``pages``）。
        pages: PDF 每页文字。
        encrypted: PDF 加密且空密码打不开。
    """

    format: Literal["pdf", "docx", "plain"]
    text: str = ""
    pages: tuple[DocumentPage, ...] = ()
    encrypted: bool = False


class DocumentParser(Protocol):
    """PDF / DOCX / 纯文本解析（在线程里执行）。"""

    async def parse(self, data: bytes, mime: str) -> ParsedDocument:
        """解析。

        Raises:
            PermanentProcessingError: 文件损坏。
        """
        ...

    async def render_pages(self, data: bytes, pages: Sequence[int]) -> list[bytes]:
        """把 PDF 的这些页（从 1 开始）渲染成 JPEG（长边不超过 2048 像素）。"""
        ...


# ---------------------------------------------------------------------------
# 加工、向量、分词、检索
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EnrichmentRequest:
    """加工的输入（详细设计 §7.1）。"""

    kind: RecordKind
    note: str
    content: str
    content_total_chars: int
    now_local: datetime
    timezone: str
    tag_vocabulary: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Enrichment:
    """加工的输出（适配器已做 JSON 校验，用例再做业务校验）。"""

    title: str
    summary: str
    tags: list[str]
    reminder_intents: list[ReminderIntent] = field(default_factory=list)


class Enricher(Protocol):
    """标题、摘要、标签、提醒意图（``fast`` 角色）。"""

    async def enrich(self, req: EnrichmentRequest, *, record_id: RecordId) -> Enrichment:
        """加工一条记录。

        Raises:
            TransientProcessingError: 服务暂时不可用。
            PermanentProcessingError: 输出两次都不合格、模型拒绝。
        """
        ...


class Embedder(Protocol):
    """向量化（``embedding`` 角色）。"""

    @property
    def model_id(self) -> str:
        """模型 ID（写进 ``chunks.embed_model``），如 ``venus/qwen/text-embedding-v4@1024``。"""
        ...

    async def embed_documents(
        self, texts: Sequence[str], *, record_id: RecordId | None = None
    ) -> list[list[float]]:
        """嵌入文档（原样发送）。

        Raises:
            TransientProcessingError: 服务不可用或返回维度不对。
        """
        ...

    async def embed_query(self, text: str) -> list[float]:
        """嵌入查询（适配器加查询说明）。

        Raises:
            TransientProcessingError: 服务不可用。
        """
        ...


class Tokenizer(Protocol):
    """中文分词（jieba）。"""

    async def for_index(self, text: str) -> list[str]:
        """索引分词（搜索引擎模式）。"""
        ...

    async def for_query(self, text: str) -> list[str]:
        """查询分词（精确模式）。"""
        ...

    async def add_words(self, words: Sequence[str]) -> None:
        """把新标签加进词典，以后能作为整词命中。"""
        ...


@dataclass(frozen=True)
class SearchFilter:
    """两路召回共用的过滤条件（标签会被修改，不在这里过滤）。"""

    kinds: tuple[RecordKind, ...] = ()
    since: datetime | None = None
    until: datetime | None = None


class SearchIndex(Protocol):
    """两路召回（SQL）。"""

    async def vector_candidates(
        self, vector: Sequence[float], embed_model: str, f: SearchFilter, limit: int
    ) -> list[ChunkHit]:
        """向量召回，``score`` 是余弦相似度，按相似度降序。"""
        ...

    async def keyword_candidates(
        self, tokens: Sequence[str], f: SearchFilter, limit: int
    ) -> list[ChunkHit]:
        """关键词召回，``score`` 是 ``ts_rank_cd``，按它降序。"""
        ...


# ---------------------------------------------------------------------------
# 跨领域：提醒
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduledReminder:
    """reminders 创建出的提醒。"""

    reminder_id: int
    title: str
    fire_at: datetime
    rrule: str | None
    status: str
    next_fire_at: datetime | None


@dataclass(frozen=True)
class LinkedReminder:
    """由某条记录创建的提醒的当前状态（来自 reminders）。"""

    reminder_id: int
    title: str
    status: str
    """``active``、``fired``、``missed``、``done``、``cancelled``。"""
    fire_at: datetime
    next_fire_at: datetime | None
    rrule: str | None


class ReminderScheduler(Protocol):
    """创建 / 取消由记录识别出的提醒（``source='capture'``）。"""

    async def schedule(
        self, intent: ReminderIntent, source_record_id: RecordId
    ) -> ScheduledReminder:
        """创建提醒。

        Raises:
            ReminderRejectedError: reminders 拒绝（时间已过、RRULE 非法、服务不可用）。
        """
        ...

    async def cancel_for_record(self, record_id: RecordId) -> int:
        """取消由这条记录识别出、还没触发的提醒；返回取消的条数。"""
        ...


class ReminderLookup(Protocol):
    """查询由记录创建的提醒的当前状态，以及提醒建议采纳后第一次提醒的时间。"""

    async def for_records(
        self, record_ids: Sequence[RecordId]
    ) -> dict[RecordId, list[LinkedReminder]]:
        """按记录分组；查不到（或 reminders 不可用）的记录不在结果里。"""
        ...

    async def first_fire_times(self, intents: Sequence[ReminderIntent]) -> list[datetime | None]:
        """逐条按 reminders 的规则算出创建后第一次提醒的时间（不创建）。

        农历日期以规则为准，不用模型换算的 ``fire_at``。规则无效、已经没有未来的时间或 reminders
        不可用时为 None。
        """
        ...


# ---------------------------------------------------------------------------
# 其它
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 照片相册
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PhotoInspection:
    """从原文件读出的信息。"""

    dhash: int | None
    """64 位差值哈希（有符号，能直接存 bigint）；图片打不开时为 None。"""
    taken_at: datetime | None
    """EXIF 里的拍摄时间（带时区）；没有时为 None。"""


class PhotoInspector(Protocol):
    """算 dHash、读 EXIF 拍摄时间（不读 GPS）。"""

    async def inspect(self, data: bytes, *, zone: ZoneInfo) -> PhotoInspection:
        """检查一张图片；EXIF 没写时区时按 ``zone`` 解释。不抛异常，读不出的项为 None。"""
        ...


class ThumbnailMaker(Protocol):
    """缩略图（长边 480 像素的 JPEG，按文件缓存）。"""

    async def thumbnail(self, file_id: FileId) -> Path | None:
        """返回缩略图路径，没有就先生成；原文件丢失或打不开时返回 None。"""
        ...


@dataclass(frozen=True)
class PlanningRequest:
    """一批照片的分组请求。"""

    sessions: tuple[tuple[PhotoForPlanning, ...], ...]
    """按时间切好的段。"""
    albums: tuple[CandidateAlbum, ...]
    timezone: str


class AlbumPlanner(Protocol):
    """让模型把一批照片按「同一件事」分组（``reflect`` 角色）。"""

    async def plan(self, req: PlanningRequest) -> list[ProposedAlbum]:
        """分组（未校验）。

        Raises:
            TransientProcessingError: 服务暂时不可用。
            PermanentProcessingError: 输出两次都不合格、模型拒绝回答。
        """
        ...


class UserContext(Protocol):
    """用户偏好（``settings`` 表里的 ``user.timezone``）。"""

    async def timezone(self) -> ZoneInfo:
        """用户时区。"""
        ...


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """带时区的当前 UTC 时间。"""
        ...


class OffPeakPlanner(Protocol):
    """模型调用的高峰时段：可以晚点做的加工（补传的历史照片）排到非高峰。"""

    def next_off_peak(self, at: datetime) -> datetime:
        """从 ``at`` 起识别图片的模型最早的非高峰时刻（``at`` 不在高峰时就是 ``at``）。"""
        ...


SUBJECT_TYPE = "record"
PROCESS_JOB = "records.process"
REINDEX_JOB = "records.reindex"
ORGANIZE_ALBUMS_JOB = "records.organize_albums"
ORGANIZE_ALBUMS_DEDUPE_KEY = "organize"
ALBUM_SUBJECT_TYPE = "album"


def process_dedupe_key(record_id: RecordId) -> str:
    """``records.process`` 的去重键：同一条记录只排一个任务。"""
    return f"record:{record_id}"
