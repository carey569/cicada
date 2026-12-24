"""evolution 应用层端口（全部 async；不依赖任何框架或其它领域）。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from ..domain.model import (
    EvolutionEntry,
    EvolutionImportance,
    EvolutionMechanism,
    EvolutionStatus,
    Feedback,
    Guideline,
    GuidelineScope,
    GuidelineStatus,
    Reflection,
    ReflectionPeriod,
)

DETECT_FEEDBACK_JOB = "evolution.detect_feedback"
REFLECT_DAILY_JOB = "evolution.reflect_daily"

DAILY_NOTIFY_SETTING_KEY = "evolution.daily_reflection_notify"


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """当前 UTC 时间。"""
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
        """追加事件。"""
        ...


class UserSettings(Protocol):
    """用户设置读写（时区、每日小结推送开关）。"""

    async def timezone(self) -> ZoneInfo:
        """用户时区。"""
        ...

    async def daily_reflection_notify(self) -> bool:
        """是否开启每日小结推送（默认 False）。"""
        ...

    async def set_daily_reflection_notify(self, enabled: bool) -> None:
        """保存每日小结推送开关。"""
        ...


class FeedbackRepository(Protocol):
    """``feedback`` 表仓储。"""

    async def add(self, feedback: Feedback) -> Feedback:
        """写入一条反馈。"""
        ...

    async def list_all(self) -> list[Feedback]:
        """导出全部反馈。"""
        ...


class GuidelineRepository(Protocol):
    """``guidelines`` 表仓储。"""

    async def add(self, guideline: Guideline) -> Guideline:
        """插入一条准则。"""
        ...

    async def get(self, guideline_id: int, *, for_update: bool = False) -> Guideline:
        """按 ID 查询；不存在抛 ``GuidelineNotFoundError``。"""
        ...

    async def find(self, guideline_id: int, *, for_update: bool = False) -> Guideline | None:
        """按 ID 查询；不存在返回 None。"""
        ...

    async def save(self, guideline: Guideline) -> None:
        """更新准则。"""
        ...

    async def list_by_status(self, status: GuidelineStatus | None = None) -> list[Guideline]:
        """按状态列出准则（全部或指定状态）。"""
        ...

    async def list_active_by_scopes(self, scopes: Sequence[GuidelineScope]) -> list[Guideline]:
        """按作用范围列出全部生效准则（按 ``activated_at`` 升序）。"""
        ...

    async def count_active(self) -> int:
        """统计当前生效准则总数。"""
        ...


class EvolutionRepository(Protocol):
    """``evolutions`` 表仓储。"""

    async def add(self, entry: EvolutionEntry) -> EvolutionEntry:
        """插入一条进化日志。"""
        ...

    async def get(self, evolution_id: int, *, for_update: bool = False) -> EvolutionEntry:
        """按 ID 查询；不存在抛 ``EvolutionNotFoundError``。"""
        ...

    async def save(self, entry: EvolutionEntry) -> None:
        """更新状态与时间字段。"""
        ...

    async def list_page(
        self,
        *,
        mechanism: EvolutionMechanism | None = None,
        importance: EvolutionImportance | None = None,
        status: EvolutionStatus | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[EvolutionEntry], int]:
        """分页列出进化日志（倒序）。"""
        ...

    async def applied_after(
        self, target_type: str, target_id: str, after: datetime
    ) -> list[EvolutionEntry]:
        """查找同一目标在 ``after`` 之后已生效且未回滚的变更（用于回滚冲突检测）。"""
        ...

    async def has_recent_suppression(self, suppress_key: str, since: datetime) -> bool:
        """近 30 天内是否已被拒绝或回滚过相同提议。"""
        ...

    async def list_all(self) -> list[EvolutionEntry]:
        """导出全部进化日志。"""
        ...


class ReflectionRepository(Protocol):
    """``reflections`` 表仓储。"""

    async def upsert(self, reflection: Reflection) -> Reflection:
        """按 ``(period, period_start)`` 写入或更新反思。"""
        ...

    async def get(self, reflection_id: int) -> Reflection:
        """按 ID 查询；不存在抛 ``ReflectionNotFoundError``。"""
        ...

    async def list_page(
        self, *, period: ReflectionPeriod | None = None, page: int = 1, page_size: int = 20
    ) -> tuple[list[Reflection], int]:
        """分页列出反思（倒序）。"""
        ...

    async def list_all(self) -> list[Reflection]:
        """导出全部反思。"""
        ...


class UnitOfWork(Protocol):
    """evolution 事务单元。"""

    @property
    def feedback(self) -> FeedbackRepository: ...
    @property
    def guidelines(self) -> GuidelineRepository: ...
    @property
    def evolutions(self) -> EvolutionRepository: ...
    @property
    def reflections(self) -> ReflectionRepository: ...
    @property
    def events(self) -> EventLog: ...

    async def __aenter__(self) -> "UnitOfWork": ...
    async def __aexit__(self, *exc_info: object) -> None: ...
    async def commit(self) -> None: ...
    async def rollback(self) -> None: ...


class _UoWCallable(Protocol):
    def __call__(self) -> UnitOfWork: ...


type UnitOfWorkFactory = _UoWCallable


# ---------------------------------------------------------------------------
# 模型端口
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FeedbackClassification:
    """反馈分类模型输出（§3.1）。"""

    kind: str  # none | correction_fact | correction_behavior | instruction | praise
    statement: str | None
    scope: str | None  # chat | capture | reminder | global | None
    confidence: float


class FeedbackClassifier(Protocol):
    """识别用户消息是否属于事实纠正或行为指令。"""

    async def classify(self, *, assistant_answer: str, user_message: str) -> FeedbackClassification:
        """调用 ``fast`` 角色分类。"""
        ...


@dataclass(frozen=True)
class GuidelineCheckResult:
    """准则冲突 / 重复检查结果。"""

    status: str  # new | duplicate | conflict
    target_id: int | None = None


class GuidelineConflictChecker(Protocol):
    """检查新准则是否与同 scope 已有准则重复或冲突。"""

    async def check(
        self, *, scope: GuidelineScope, content: str, existing: Sequence[Guideline]
    ) -> GuidelineCheckResult:
        """调用 ``fast`` 角色检查。"""
        ...


@dataclass(frozen=True)
class DailyReflectionDraft:
    """每日小结模型输出（§3.5）。"""

    summary_md: str
    tomorrow: tuple[str, ...]
    question: str | None


class DailyReflectionWriter(Protocol):
    """生成每日小结。"""

    async def write(
        self,
        *,
        day: date,
        guidelines: Sequence[str],
        records_digest: str,
        reminders_digest: str,
        conversations_digest: str,
        memory_changes: str,
    ) -> DailyReflectionDraft:
        """调用 ``reflect`` 角色撰写 300 字以内每日小结。"""
        ...


# ---------------------------------------------------------------------------
# 跨领域端口
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TurnPairInfo:
    """来自 assistant 的相邻两轮对话文本。"""

    turn_id: str
    conversation_id: str
    user_text: str
    previous_turn_id: str | None
    previous_answer: str | None


class ConversationSource(Protocol):
    """读取会话轮次与今日会话摘要。"""

    async def turn_pair(self, conversation_id: int, turn_id: int) -> TurnPairInfo | None:
        """读取某轮及其上一轮回答。"""
        ...

    async def recent_conversations(self, since: datetime, until: datetime) -> list[tuple[str, str]]:
        """读取时间窗内有活动的会话标题和时间。"""
        ...


class MemoryBridge(Protocol):
    """跨领域调用 memory 的写入、回滚与今日变化查询。"""

    async def remember_fact(
        self, content: str, *, source_type: str, source_id: str, quote: str
    ) -> str | None:
        """写入固定记忆，返回新记忆 ID。"""
        ...

    async def revert_memory(
        self,
        action: str,
        target_id: str,
        before: Mapping[str, object] | None,
        after: Mapping[str, object] | None,
    ) -> None:
        """回滚一条 memory.* 进化日志。"""
        ...

    async def apply_pinned_proposal(self, target_id: str, after: Mapping[str, object]) -> None:
        """应用用户批准的固定记忆更新提议。"""
        ...

    async def rollback_profile(self, target_version: int | None) -> None:
        """回滚画像到指定版本。"""
        ...

    async def changed_since(self, since: datetime, until: datetime) -> list[str]:
        """今日新增或变更的记忆摘要列表。"""
        ...


class DailyDataBridge(Protocol):
    """跨领域收集每日小结原料并发布 insight 记录与推送。"""

    async def records_between(self, since: datetime, until: datetime) -> list[tuple[str, str, str]]:
        """返回 ``[(id, title, summary)]``。"""
        ...

    async def reminders_summary(
        self, day_start: datetime, day_end: datetime, tomorrow_end: datetime
    ) -> tuple[list[str], list[str]]:
        """返回 ``(今日提醒摘要, 明日提醒列表)``。"""
        ...

    async def publish_insight(
        self, *, title: str, body_md: str, captured_at: datetime
    ) -> int | None:
        """把反思发布为 ``kind = insight`` 的可检索记录。"""
        ...

    async def notify_daily(self, *, title: str, body: str, reflection_id: int) -> bool:
        """发送每日小结 Web Push（``data.kind = "insight"``）。"""
        ...
