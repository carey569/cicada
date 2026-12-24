"""evolution 领域模型与纯规则：反馈、准则、进化日志与回滚、定期反思（自进化详细设计 §3）。"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from .errors import (
    EvolutionNotProposedError,
    EvolutionNotRollbackableError,
    InvalidEvolutionError,
)

MAX_ACTIVE_GUIDELINES = 30
MAX_GUIDELINE_CHARS = 300
MAX_FEEDBACK_COMMENT_CHARS = 500
SUPPRESS_DAYS = 30


class FeedbackTargetType(StrEnum):
    """反馈作用的对象类型。"""

    MESSAGE = "message"
    RECORD = "record"
    REMINDER = "reminder"
    MEMORY = "memory"
    PROFILE = "profile"
    GUIDELINE = "guideline"
    SKILL = "skill"
    SKILL_RUN = "skill_run"
    REFLECTION = "reflection"


class FeedbackKind(StrEnum):
    """反馈种类。"""

    THUMB = "thumb"
    CORRECTION = "correction"
    INSTRUCTION = "instruction"
    EDIT = "edit"
    UNDO = "undo"
    RETRY_QUESTION = "retry_question"
    SNOOZE_PATTERN = "snooze_pattern"
    UNUSED = "unused"


class FeedbackSignal(StrEnum):
    """显式 / 隐式。"""

    EXPLICIT = "explicit"
    IMPLICIT = "implicit"


class FeedbackDetector(StrEnum):
    """识别来源。"""

    UI = "ui"
    RULE = "rule"
    LLM = "llm"


@dataclass(frozen=True)
class Feedback:
    """一条用户反馈。"""

    id: int | None
    target_type: FeedbackTargetType
    target_id: str
    kind: FeedbackKind
    value: int | None
    comment: str | None
    signal: FeedbackSignal
    detected_by: FeedbackDetector
    context: Mapping[str, object] = field(default_factory=dict)
    handled_at: datetime | None = None
    created_at: datetime | None = None

    @classmethod
    def thumb(
        cls,
        *,
        target_type: FeedbackTargetType,
        target_id: str,
        value: int,
        comment: str | None = None,
        now: datetime,
    ) -> "Feedback":
        """构造一条 UI 点赞 / 点踩反馈。"""
        if value not in (-1, 1):
            raise InvalidEvolutionError("thumb 的 value 只能是 1 或 -1")
        clean_id = target_id.strip()
        if not clean_id:
            raise InvalidEvolutionError("targetId 不能为空")
        clean_comment = (
            comment.strip()[:MAX_FEEDBACK_COMMENT_CHARS] if comment and comment.strip() else None
        )
        return cls(
            id=None,
            target_type=target_type,
            target_id=clean_id,
            kind=FeedbackKind.THUMB,
            value=value,
            comment=clean_comment,
            signal=FeedbackSignal.EXPLICIT,
            detected_by=FeedbackDetector.UI,
            created_at=now,
        )


# ---------------------------------------------------------------------------
# 规则初筛（§3.1）
# ---------------------------------------------------------------------------

_FEEDBACK_KEYWORDS = (
    "不对",
    "不是",
    "错了",
    "搞错",
    "应该是",
    "其实是",
    "以后",
    "每次",
    "总是",
    "别再",
    "不要再",
    "记住",
    "太长",
    "太短",
    "简短",
    "详细点",
    "默认",
)

_EXPLICIT_INSTRUCTION_KEYWORDS = ("以后", "每次", "都", "总是", "一律", "默认", "别再", "不要再")


def looks_like_feedback_candidate(user_text: str) -> bool:
    """规则初筛：含纠正/指令词或紧跟在回答后的短消息（≤ 40 字）才调用分类模型。"""
    cleaned = user_text.strip()
    if not cleaned:
        return False
    if len(cleaned) <= 40:
        return True
    return any(kw in cleaned for kw in _FEEDBACK_KEYWORDS)


def should_auto_activate_instruction(user_text: str, confidence: float) -> bool:
    """明确说法 + 分类置信度 ≥ 0.8 时准则直接生效，其余生成待确认提议。"""
    if confidence < 0.8:
        return False
    return any(kw in user_text for kw in _EXPLICIT_INSTRUCTION_KEYWORDS)


# ---------------------------------------------------------------------------
# 准则（§3.2）
# ---------------------------------------------------------------------------


class GuidelineScope(StrEnum):
    """准则作用范围。"""

    GLOBAL = "global"
    CHAT = "chat"
    CAPTURE = "capture"
    REMINDER = "reminder"
    REFLECTION = "reflection"
    DECISION = "decision"


class GuidelineSource(StrEnum):
    """准则来源。"""

    USER_INSTRUCTION = "user_instruction"
    FEEDBACK_CLUSTER = "feedback_cluster"
    MANUAL = "manual"


class GuidelineStatus(StrEnum):
    """准则状态。"""

    PROPOSED = "proposed"
    ACTIVE = "active"
    RETIRED = "retired"
    REJECTED = "rejected"


@dataclass
class Guideline:
    """一条给系统执行的行为准则。"""

    id: int | None
    scope: GuidelineScope
    content: str
    source: GuidelineSource
    status: GuidelineStatus
    supersedes_id: int | None = None
    evidence: list[dict[str, str]] = field(default_factory=list)
    created_at: datetime | None = None
    activated_at: datetime | None = None
    retired_at: datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        scope: GuidelineScope,
        content: str,
        source: GuidelineSource,
        active: bool,
        supersedes_id: int | None = None,
        evidence: list[dict[str, str]] | None = None,
        now: datetime,
    ) -> "Guideline":
        """创建准则（生效或待确认提议）。"""
        cleaned = " ".join(content.split())
        if not cleaned:
            raise InvalidEvolutionError("准则内容不能为空")
        if len(cleaned) > MAX_GUIDELINE_CHARS:
            raise InvalidEvolutionError(f"准则内容不能超过 {MAX_GUIDELINE_CHARS} 字")
        return cls(
            id=None,
            scope=scope,
            content=cleaned,
            source=source,
            status=GuidelineStatus.ACTIVE if active else GuidelineStatus.PROPOSED,
            supersedes_id=supersedes_id,
            evidence=list(evidence or ()),
            created_at=now,
            activated_at=now if active else None,
        )

    def activate(self, now: datetime) -> None:
        """启用准则。"""
        self.status = GuidelineStatus.ACTIVE
        self.activated_at = now
        self.retired_at = None

    def retire(self, now: datetime) -> None:
        """停用准则。"""
        self.status = GuidelineStatus.RETIRED
        self.retired_at = now

    def reject(self, now: datetime) -> None:
        """拒绝提议。"""
        self.status = GuidelineStatus.REJECTED
        self.retired_at = now

    def update_content(self, content: str) -> None:
        """修改内容。"""
        cleaned = " ".join(content.split())
        if not cleaned:
            raise InvalidEvolutionError("准则内容不能为空")
        if len(cleaned) > MAX_GUIDELINE_CHARS:
            raise InvalidEvolutionError(f"准则内容不能超过 {MAX_GUIDELINE_CHARS} 字")
        self.content = cleaned


# ---------------------------------------------------------------------------
# 进化日志与回滚（§3.4）
# ---------------------------------------------------------------------------


class EvolutionMechanism(StrEnum):
    """进化机制分类。"""

    MEMORY = "memory"
    PROFILE = "profile"
    GUIDELINE = "guideline"
    PARAM = "param"
    REFLECTION = "reflection"
    SKILL = "skill"


class EvolutionStatus(StrEnum):
    """进化日志状态。"""

    PROPOSED = "proposed"
    APPLIED = "applied"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"


class EvolutionImportance(StrEnum):
    """进化日志重要级别。"""

    MINOR = "minor"
    MAJOR = "major"


ROLLBACKABLE_ACTIONS: frozenset[str] = frozenset(
    {
        "memory.added",
        "memory.updated",
        "memory.superseded",
        "memory.update_pinned",
        "profile.updated",
        "guideline.activated",
        "guideline.retired",
    }
)


@dataclass
class EvolutionEntry:
    """一条进化日志或待确认提议。"""

    id: int | None
    mechanism: EvolutionMechanism
    action: str
    target_type: str
    target_id: str
    before: dict[str, object] | None
    after: dict[str, object] | None
    reason: str
    evidence: list[dict[str, str]]
    status: EvolutionStatus
    importance: EvolutionImportance
    rollback_of: int | None = None
    suppress_key: str | None = None
    created_at: datetime | None = None
    applied_at: datetime | None = None
    resolved_at: datetime | None = None

    @property
    def rollbackable(self) -> bool:
        """当前条目是否支持回滚。"""
        return (
            self.status is EvolutionStatus.APPLIED
            and self.rollback_of is None
            and self.action in ROLLBACKABLE_ACTIONS
        )

    def ensure_rollbackable(self) -> None:
        """校验能否回滚。"""
        if self.id is None:
            raise EvolutionNotRollbackableError(0)
        if self.status is not EvolutionStatus.APPLIED:
            raise EvolutionNotRollbackableError(self.id, "只有已生效的变更才能回滚")
        if self.rollback_of is not None:
            raise EvolutionNotRollbackableError(self.id, "回滚记录本身不能再次回滚")
        if self.action not in ROLLBACKABLE_ACTIONS:
            raise EvolutionNotRollbackableError(self.id, f"动作 {self.action} 暂不支持回滚")

    def ensure_proposed(self) -> None:
        """校验是否为待确认提议。"""
        if self.status is not EvolutionStatus.PROPOSED:
            raise EvolutionNotProposedError(self.id or 0)

    def mark_rolled_back(self, now: datetime) -> None:
        """标记原条目已回滚。"""
        self.status = EvolutionStatus.ROLLED_BACK
        self.resolved_at = now

    def mark_applied(self, now: datetime) -> None:
        """批准提议后标为已生效。"""
        self.status = EvolutionStatus.APPLIED
        self.applied_at = now
        self.resolved_at = now

    def mark_rejected(self, now: datetime) -> None:
        """拒绝提议。"""
        self.status = EvolutionStatus.REJECTED
        self.resolved_at = now

    def reverse_entry(self, now: datetime) -> "EvolutionEntry":
        """生成对应的回滚日志记录。"""
        return EvolutionEntry(
            id=None,
            mechanism=self.mechanism,
            action=f"{self.action}.rollback",
            target_type=self.target_type,
            target_id=self.target_id,
            before=self.after,
            after=self.before,
            reason=f"回滚 #{self.id}：{self.reason}",
            evidence=[],
            status=EvolutionStatus.APPLIED,
            importance=self.importance,
            rollback_of=self.id,
            suppress_key=self.suppress_key,
            created_at=now,
            applied_at=now,
        )

    def summary(self) -> str:
        """给人看的单行摘要。"""
        after = self.after or {}
        before = self.before or {}
        if self.action == "memory.added":
            return f"新增记忆：{after.get('content', '')}"
        if self.action == "memory.updated":
            return f"更新记忆：{after.get('content', '')}"
        if self.action == "memory.superseded":
            return f"更新旧记忆为：{after.get('content', '')}"
        if self.action == "memory.update_pinned":
            return f"提议更新固定记忆：{after.get('content', '')}"
        if self.action == "profile.updated":
            return f"更新用户画像至 v{after.get('version', '')}"
        if self.action == "guideline.activated":
            return f"启用准则：{after.get('content', '')}"
        if self.action == "guideline.retired":
            return f"停用准则：{before.get('content', '')}"
        if self.action == "guideline.proposed":
            return f"提议新增准则：{after.get('content', '')}"
        if self.action.endswith(".rollback"):
            return self.reason
        return f"{self.action}：{self.reason}"


# ---------------------------------------------------------------------------
# 定期反思（§3.5）
# ---------------------------------------------------------------------------


class ReflectionPeriod(StrEnum):
    """反思周期。"""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


@dataclass(frozen=True)
class Reflection:
    """一篇每日小结 / 周回顾 / 月度回顾。"""

    id: int | None
    period: ReflectionPeriod
    period_start: date
    period_end: date
    content_md: str
    highlights: dict[str, object]
    record_id: int | None
    notified: bool
    created_at: datetime
