"""memory 应用层端口（全部 async；不依赖任何框架或其它领域）。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from ..domain.model import (
    Memory,
    MemoryId,
    MemoryKind,
    MemoryStatus,
    ProfileCreatedBy,
    ProfileSection,
    ProfileSectionSpec,
    ProfileVersion,
)
from ..domain.rules import SimilarMemory

SUBJECT_MEMORY = "memory"
SUBJECT_PROFILE = "profile"

EXTRACT_RECORD_JOB = "memory.extract_record"
EXTRACT_CONVERSATION_JOB = "memory.extract_conversation"
SOURCE_DELETED_JOB = "memory.on_source_deleted"
PROFILE_REBUILD_JOB = "memory.profile_rebuild"


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """当前 UTC 时间。"""
        ...


class UserContext(Protocol):
    """读取用户时区。"""

    async def timezone(self) -> ZoneInfo:
        """用户时区。"""
        ...


class EventLog(Protocol):
    """写事件日志。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


@dataclass(frozen=True)
class MemoryQuery:
    """记忆列表筛选条件。"""

    q: str | None = None
    kind: MemoryKind | None = None
    section: str | None = None
    status: MemoryStatus | None = None
    page: int = 1
    page_size: int = 20


class MemoryRepository(Protocol):
    """记忆仓储。"""

    async def add(self, memory: Memory, embedding: Sequence[float], embed_model: str) -> Memory:
        """插入新记忆并返回带 ID 的实体。"""
        ...

    async def get(self, memory_id: MemoryId, *, for_update: bool = False) -> Memory:
        """读取一条记忆；不存在抛 ``MemoryNotFoundError``。"""
        ...

    async def find(self, memory_id: MemoryId, *, for_update: bool = False) -> Memory | None:
        """读取一条记忆；不存在返回 None。"""
        ...

    async def save(
        self,
        memory: Memory,
        *,
        embedding: Sequence[float] | None = None,
        embed_model: str | None = None,
    ) -> None:
        """保存记忆修改；传了 ``embedding`` 时同步更新向量。"""
        ...

    async def find_similar(
        self,
        embedding: Sequence[float],
        *,
        statuses: Sequence[MemoryStatus],
        limit: int = 5,
        min_similarity: float = 0.75,
        subject: str | None = None,
        kinds: Sequence[MemoryKind] | None = None,
        exclude_sensitive: bool = False,
    ) -> list[SimilarMemory]:
        """按余弦相似度检索最相近的记忆。"""
        ...

    async def list_page(self, query: MemoryQuery) -> tuple[list[Memory], int]:
        """分页列出记忆（按 pinned DESC, importance DESC, updated_at DESC）。"""
        ...

    async def list_active_by_section(
        self, section: str, *, limit: int = 40, exclude_sensitive: bool = True
    ) -> list[Memory]:
        """列出某个画像章节的 active 记忆。"""
        ...

    async def list_by_source(self, source_type: str, source_id: str) -> list[Memory]:
        """找出引用了指定来源的全部记忆。"""
        ...

    async def list_all(self) -> list[Memory]:
        """导出全部记忆（按 ID 升序）。"""
        ...

    async def list_changed_since(self, since: datetime, until: datetime) -> list[Memory]:
        """列出时间窗口内新增或更新的记忆（每日小结用）。"""
        ...


class MemoryCursorRepository(Protocol):
    """会话抽取进度游标。"""

    async def get_last_turn_id(self, conversation_id: int) -> str | None:
        """读取该会话已抽取到的最后轮次 ID。"""
        ...

    async def set_last_turn_id(
        self, conversation_id: int, last_turn_id: str, now: datetime
    ) -> None:
        """更新该会话的抽取游标。"""
        ...


class ProfileRepository(Protocol):
    """画像版本仓储。"""

    async def latest(self) -> ProfileVersion | None:
        """最新版画像；还没有时返回 None。"""
        ...

    async def get_by_id(self, version_id: int) -> ProfileVersion | None:
        """按主键 ID 读取画像版本。"""
        ...

    async def get_by_version(self, version: int) -> ProfileVersion | None:
        """按版本号读取画像版本。"""
        ...

    async def list_versions(
        self, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[ProfileVersion], int]:
        """分页列出画像历史版本（倒序）。"""
        ...

    async def list_all(self) -> list[ProfileVersion]:
        """导出全部画像版本（升序）。"""
        ...

    async def add_version(
        self,
        *,
        sections: Sequence[ProfileSection],
        content_md: str,
        diff_md: str | None,
        reason: str,
        created_by: ProfileCreatedBy,
        based_on_version: int | None,
        now: datetime,
    ) -> ProfileVersion:
        """写入新版本画像（版本号自增）。"""
        ...


class UnitOfWork(Protocol):
    """memory 事务单元。"""

    @property
    def memories(self) -> MemoryRepository: ...
    @property
    def cursors(self) -> MemoryCursorRepository: ...
    @property
    def profiles(self) -> ProfileRepository: ...
    @property
    def events(self) -> EventLog: ...

    async def __aenter__(self) -> "UnitOfWork": ...
    async def __aexit__(self, *exc_info: object) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


type UnitOfWorkFactory = "type[UnitOfWork] | _UoWCallable"


class _UoWCallable(Protocol):
    def __call__(self) -> UnitOfWork: ...


# ---------------------------------------------------------------------------
# 模型端口
# ---------------------------------------------------------------------------


class Embedder(Protocol):
    """向量化端口。"""

    @property
    def model_id(self) -> str:
        """当前嵌入模型名。"""
        ...

    async def embed_document(self, text: str) -> list[float]:
        """向量化一条记忆文本。"""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """向量化查询语句。"""
        ...


@dataclass(frozen=True)
class MemoryCandidate:
    """抽取模型产出的单条候选记忆。"""

    kind: MemoryKind
    section: str
    content: str
    confidence: float
    importance: int
    subject: str | None = None
    evidence: str = ""
    valid_from: date | None = None


class MemoryExtractor(Protocol):
    """从记录或对话文本中抽取记忆候选。"""

    async def extract(
        self,
        *,
        source_type: str,
        source_id: str,
        created_at: str,
        today: str,
        timezone: str,
        text: str,
    ) -> list[MemoryCandidate]:
        """抽取最多 8 条候选。"""
        ...


@dataclass(frozen=True)
class ConsolidationVerdict:
    """合并模型的判断结果。"""

    op: str  # ADD | MERGE | SUPERSEDE | NOOP
    target_id: int | None
    merged_content: str | None
    reason: str


class ConsolidationJudge(Protocol):
    """判断候选记忆与相似记忆的合并操作。"""

    async def judge(
        self,
        *,
        existing: Sequence[Memory],
        candidate: MemoryCandidate,
        source_time: str,
    ) -> ConsolidationVerdict:
        """返回 ADD / MERGE / SUPERSEDE / NOOP。"""
        ...


class ProfileWriter(Protocol):
    """根据章节记忆生成画像要点。"""

    async def write_section(
        self,
        section: ProfileSectionSpec,
        memories: Sequence[Memory],
    ) -> str:
        """返回带 ``[m:id]`` 标注的要点列表，或 ``（暂无）``。"""
        ...


# ---------------------------------------------------------------------------
# 跨领域端口
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceRecord:
    """从 records 读取的一条记录摘要。"""

    id: int
    kind: str
    title: str
    summary: str
    note: str
    content: str
    captured_at: datetime


class RecordSource(Protocol):
    """读取记录内容（跨领域调用 records）。"""

    async def get(self, record_id: int) -> SourceRecord | None:
        """不存在或已删除返回 None。"""
        ...


@dataclass(frozen=True)
class ConversationTurnText:
    """从 assistant 读取的一轮问答文本。"""

    turn_id: str
    user_text: str
    answer: str
    finished_at: datetime


class ConversationSource(Protocol):
    """读取会话增量轮次（跨领域调用 assistant）。"""

    async def turns_after(
        self, conversation_id: int, after_turn_id: str | None
    ) -> list[ConversationTurnText]:
        """按时间从旧到新返回已完成的轮次。"""
        ...


@dataclass(frozen=True)
class EvolutionLogEntry:
    """写入 evolution 日志的一条记录。"""

    mechanism: str
    action: str
    target_type: str
    target_id: str
    before: Mapping[str, object] | None
    after: Mapping[str, object] | None
    reason: str
    evidence: Sequence[Mapping[str, str]] = ()
    status: str = "applied"
    importance: str = "minor"
    suppress_key: str | None = None


class EvolutionLogger(Protocol):
    """把记忆 / 画像变化写入进化日志（evolution 模块未装配时为空操作）。"""

    async def log(self, entry: EvolutionLogEntry) -> None:
        """记录一条进化日志或提议。"""
        ...
