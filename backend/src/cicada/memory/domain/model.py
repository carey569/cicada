"""memory 领域模型：``Memory``（长期记忆）与 ``ProfileVersion``（用户画像版本）。

只依赖标准库（自进化详细设计 §2.1、§2.5、§2.7）。
"""

import difflib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from .errors import InvalidMemoryError, PinnedMemoryError, ProfileSectionNotFoundError

type MemoryId = int

MAX_MEMORY_CHARS = 500
MAX_SUBJECT_CHARS = 60
MAX_SOURCE_REFS = 10
MAX_QUOTE_CHARS = 120
MAX_PROFILE_SECTION_CHARS = 2000


class MemoryKind(StrEnum):
    """记忆类型。"""

    FACT = "fact"
    PREFERENCE = "preference"
    GOAL = "goal"
    PERSON = "person"
    HABIT_PATTERN = "habit_pattern"
    VALUE = "value"


class MemoryStatus(StrEnum):
    """记忆状态。"""

    ACTIVE = "active"
    DORMANT = "dormant"
    SUPERSEDED = "superseded"
    RETRACTED = "retracted"


class MemoryCreatedBy(StrEnum):
    """记忆创建来源。"""

    EXTRACTOR = "extractor"
    USER = "user"
    FEEDBACK = "feedback"


class ProfileCreatedBy(StrEnum):
    """画像版本创建来源。"""

    NIGHTLY = "nightly"
    USER_EDIT = "user_edit"
    ROLLBACK = "rollback"
    PROPOSAL = "proposal"


@dataclass(frozen=True)
class ProfileSectionSpec:
    """固定画像章节定义。"""

    key: str
    title: str
    max_chars: int


PROFILE_SECTIONS: tuple[ProfileSectionSpec, ...] = (
    ProfileSectionSpec("basic", "基本信息", 150),
    ProfileSectionSpec("work", "工作与项目", 200),
    ProfileSectionSpec("relations", "家庭与人际", 200),
    ProfileSectionSpec("health", "健康与作息", 200),
    ProfileSectionSpec("interests", "兴趣", 200),
    ProfileSectionSpec("goals", "目标", 200),
    ProfileSectionSpec("preferences", "偏好与沟通风格", 200),
    ProfileSectionSpec("values", "价值观与决策倾向", 200),
)
PROFILE_SECTION_KEYS: frozenset[str] = frozenset(s.key for s in PROFILE_SECTIONS)
PROFILE_SECTION_BY_KEY: dict[str, ProfileSectionSpec] = {s.key: s for s in PROFILE_SECTIONS}

_DEFAULT_SECTION_BY_KIND: dict[MemoryKind, str] = {
    MemoryKind.FACT: "basic",
    MemoryKind.PREFERENCE: "preferences",
    MemoryKind.GOAL: "goals",
    MemoryKind.PERSON: "relations",
    MemoryKind.HABIT_PATTERN: "health",
    MemoryKind.VALUE: "values",
}


def default_section_for_kind(kind: MemoryKind) -> str:
    """根据记忆类型返回默认画像章节 key。"""
    return _DEFAULT_SECTION_BY_KIND[kind]


def validate_section_key(section: str) -> str:
    """校验并返回合法的画像章节 key。"""
    if section not in PROFILE_SECTION_KEYS:
        raise ProfileSectionNotFoundError(section)
    return section


@dataclass(frozen=True)
class SourceRef:
    """一条记忆的证据来源。"""

    type: str  # "record" | "message" | "feedback"
    id: str
    quote: str = ""

    def normalized(self) -> "SourceRef":
        """截断过长引文并清理空白。"""
        return SourceRef(
            type=self.type.strip(),
            id=str(self.id).strip(),
            quote=" ".join(self.quote.split())[:MAX_QUOTE_CHARS],
        )


def _clean_content(text: str) -> str:
    cleaned = " ".join(text.split())
    if not cleaned:
        raise InvalidMemoryError("记忆内容不能为空")
    if len(cleaned) > MAX_MEMORY_CHARS:
        raise InvalidMemoryError(f"记忆内容不能超过 {MAX_MEMORY_CHARS} 字")
    return cleaned


def _clean_subject(subject: str | None) -> str | None:
    if subject is None:
        return None
    cleaned = " ".join(subject.split())[:MAX_SUBJECT_CHARS]
    return cleaned or None


def _validate_importance(importance: int) -> int:
    if not 1 <= importance <= 5:
        raise InvalidMemoryError("importance 必须在 1 到 5 之间")
    return importance


def _validate_confidence(confidence: float) -> float:
    if not 0.0 <= confidence <= 1.0:
        raise InvalidMemoryError("confidence 必须在 0 到 1 之间")
    return float(confidence)


@dataclass
class Memory:
    """关于用户的长期记忆实体。"""

    id: MemoryId | None
    kind: MemoryKind
    section: str
    content: str
    confidence: float
    importance: int
    status: MemoryStatus = MemoryStatus.ACTIVE
    pinned: bool = False
    sensitive: bool = False
    subject: str | None = None
    source_refs: list[SourceRef] = field(default_factory=list)
    valid_from: date | None = None
    valid_to: date | None = None
    superseded_by: MemoryId | None = None
    access_count: int = 0
    last_accessed_at: datetime | None = None
    created_by: MemoryCreatedBy = MemoryCreatedBy.EXTRACTOR
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def create(
        cls,
        *,
        kind: MemoryKind,
        content: str,
        section: str | None = None,
        subject: str | None = None,
        confidence: float = 0.8,
        importance: int = 3,
        pinned: bool = False,
        sensitive: bool = False,
        source_refs: Sequence[SourceRef] = (),
        valid_from: date | None = None,
        created_by: MemoryCreatedBy = MemoryCreatedBy.EXTRACTOR,
        now: datetime | None = None,
    ) -> "Memory":
        """新建一条 active 记忆。"""
        sec = validate_section_key(section or default_section_for_kind(kind))
        eff_conf = 1.0 if pinned else _validate_confidence(confidence)
        mem = cls(
            id=None,
            kind=kind,
            section=sec,
            content=_clean_content(content),
            confidence=eff_conf,
            importance=_validate_importance(importance),
            status=MemoryStatus.ACTIVE,
            pinned=pinned,
            sensitive=sensitive,
            subject=_clean_subject(subject),
            source_refs=[],
            valid_from=valid_from,
            created_by=created_by,
            created_at=now,
            updated_at=now,
        )
        for ref in source_refs:
            mem.add_ref(ref)
        return mem

    def add_ref(self, ref: SourceRef) -> None:
        """附加一条证据（同 type+id 去重，最多保留 10 条）。"""
        norm = ref.normalized()
        if not norm.type or not norm.id:
            return
        for existing in self.source_refs:
            if existing.type == norm.type and existing.id == norm.id:
                return
        self.source_refs.append(norm)
        if len(self.source_refs) > MAX_SOURCE_REFS:
            self.source_refs = self.source_refs[-MAX_SOURCE_REFS:]

    def merge_evidence(
        self,
        new_content: str | None,
        new_confidence: float,
        ref: SourceRef | None,
        *,
        now: datetime,
    ) -> None:
        """补充证据并按规则融合内容和置信度；固定记忆只加证据，不改内容。"""
        if ref is not None:
            self.add_ref(ref)
        if self.status is MemoryStatus.DORMANT:
            self.status = MemoryStatus.ACTIVE
        self.updated_at = now
        if self.pinned:
            return
        if new_content is not None:
            self.content = _clean_content(new_content)
        c_new = _validate_confidence(new_confidence)
        self.confidence = min(0.99, 1.0 - (1.0 - self.confidence) * (1.0 - c_new))

    def supersede(self, by_id: MemoryId, on: date, *, now: datetime, force: bool = False) -> None:
        """被新记忆取代；自动流程不能取代固定记忆（``force=True`` 仅限用户明确指令）。"""
        if self.pinned and not force:
            raise PinnedMemoryError(self.id)
        self.status = MemoryStatus.SUPERSEDED
        self.superseded_by = by_id
        self.valid_to = on
        self.updated_at = now

    def retract(self, *, now: datetime) -> None:
        """删除 / 撤回（软删除为 retracted）。"""
        self.status = MemoryStatus.RETRACTED
        self.updated_at = now

    def restore_active(self, *, now: datetime) -> None:
        """从 superseded / retracted / dormant 恢复为 active（用于回滚或用户确认）。"""
        self.status = MemoryStatus.ACTIVE
        self.superseded_by = None
        self.valid_to = None
        self.updated_at = now

    def confirm(self, *, now: datetime) -> None:
        """用户确认：恢复 active 并设为固定记忆。"""
        if self.status is MemoryStatus.DORMANT:
            self.status = MemoryStatus.ACTIVE
        self.pinned = True
        self.confidence = 1.0
        self.updated_at = now

    def edit_by_user(
        self,
        *,
        content: str | None = None,
        kind: MemoryKind | None = None,
        section: str | None = None,
        subject: str | None = None,
        importance: int | None = None,
        pinned: bool | None = None,
        now: datetime,
    ) -> None:
        """用户手动编辑；改动内容时自动固定。"""
        if content is not None:
            self.content = _clean_content(content)
            if pinned is None:
                self.pinned = True
        if kind is not None:
            self.kind = kind
        if section is not None:
            self.section = validate_section_key(section)
        if subject is not None:
            self.subject = _clean_subject(subject)
        if importance is not None:
            self.importance = _validate_importance(importance)
        if pinned is not None:
            self.pinned = pinned
        if self.pinned:
            self.confidence = 1.0
        self.updated_at = now

    def remove_source_ref(self, source_type: str, source_id: str, *, now: datetime) -> bool:
        """移除指定来源；如果这是非固定记忆的唯一来源，则将其标为 retracted 并返回 True。"""
        before = len(self.source_refs)
        self.source_refs = [
            r for r in self.source_refs if not (r.type == source_type and r.id == source_id)
        ]
        if len(self.source_refs) == before:
            return False
        self.updated_at = now
        if not self.source_refs and not self.pinned and self.status is MemoryStatus.ACTIVE:
            self.status = MemoryStatus.RETRACTED
            return True
        return False

    def record_access(self, now: datetime) -> None:
        """被问答检索命中时累加访问计数。"""
        self.access_count += 1
        self.last_accessed_at = now


# ---------------------------------------------------------------------------
# 画像
# ---------------------------------------------------------------------------

_MEM_CITE_RE = re.compile(r"\[m:(\d+)\]")
_EMPTY_SECTION_MARKERS = frozenset({"", "（暂无）", "(暂无)", "暂无"})


@dataclass(frozen=True)
class ProfileItem:
    """画像某一节里的单条要点及依据的记忆 ID。"""

    text: str
    memory_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProfileSection:
    """画像的一节。"""

    key: str
    title: str
    body: str
    locked: bool = False
    memory_ids: tuple[int, ...] = ()

    @property
    def is_empty(self) -> bool:
        """这一节是否没有实际内容。"""
        return self.body.strip() in _EMPTY_SECTION_MARKERS

    def items(self) -> list[ProfileItem]:
        """解析要点列表（供前端展示每条要点与依据记忆）。"""
        return parse_profile_items(self.body)


@dataclass(frozen=True)
class ProfileVersion:
    """用户画像的一个不可变版本。"""

    id: int | None
    version: int
    sections: tuple[ProfileSection, ...]
    content_md: str
    diff_md: str | None
    reason: str
    created_by: ProfileCreatedBy
    based_on_version: int | None
    created_at: datetime

    def section(self, key: str) -> ProfileSection | None:
        """按 key 取章节。"""
        for sec in self.sections:
            if sec.key == key:
                return sec
        return None


def empty_profile_sections() -> tuple[ProfileSection, ...]:
    """8 个空白画像章节。"""
    return tuple(ProfileSection(s.key, s.title, "（暂无）", False, ()) for s in PROFILE_SECTIONS)


def parse_profile_items(body: str) -> list[ProfileItem]:
    """把一节 Markdown 要点解析成 ``ProfileItem`` 列表（剥离 ``[m:id]`` 记进 ``memory_ids``）。"""
    stripped = body.strip()
    if stripped in _EMPTY_SECTION_MARKERS:
        return []
    items: list[ProfileItem] = []
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(("- ", "* ", "• ")):
            line = line[2:].strip()
        ids = tuple(dict.fromkeys(_MEM_CITE_RE.findall(line)))
        clean = _MEM_CITE_RE.sub("", line)
        clean = " ".join(clean.split()).strip()
        if clean and clean not in _EMPTY_SECTION_MARKERS:
            items.append(ProfileItem(text=clean, memory_ids=ids))
    return items


def strip_memory_citations(body: str) -> str:
    """去掉 ``[m:id]`` 标记，生成干净的 Markdown（供注入系统提示）。"""
    stripped = body.strip()
    if stripped in _EMPTY_SECTION_MARKERS:
        return ""
    lines: list[str] = []
    for raw_line in stripped.splitlines():
        line = _MEM_CITE_RE.sub("", raw_line).rstrip()
        line = re.sub(r"\s{2,}", " ", line)
        if line.strip():
            lines.append(line)
    return "\n".join(lines)


def render_profile_markdown(sections: Sequence[ProfileSection]) -> str:
    """把非空画像章节渲染成 Markdown（系统提示与导出用）。"""
    parts: list[str] = []
    for sec in sections:
        cleaned = strip_memory_citations(sec.body)
        if not cleaned:
            continue
        parts.append(f"### {sec.title}\n{cleaned}")
    return "\n\n".join(parts)


def validate_generated_section_body(body: str, allowed_memory_ids: Iterable[int]) -> bool:
    """校验模型生成的画像章节：非空时每条要点都必须带有效的 ``[m:id]`` 引用。"""
    stripped = body.strip()
    if stripped in _EMPTY_SECTION_MARKERS:
        return True
    allowed = {str(mid) for mid in allowed_memory_ids}
    lines = [line.strip() for line in stripped.splitlines() if line.strip()]
    if not lines:
        return True
    for line in lines:
        cites = _MEM_CITE_RE.findall(line)
        if not cites or any(cid not in allowed for cid in cites):
            return False
    return True


def compute_profile_diff(
    old_sections: Sequence[ProfileSection] | None,
    new_sections: Sequence[ProfileSection],
) -> str | None:
    """用 ``unified_diff`` 生成新旧画像差异；无变化时返回 None。"""
    old_md = render_profile_markdown(old_sections) if old_sections else ""
    new_md = render_profile_markdown(new_sections)
    if old_md == new_md:
        return None
    diff_lines = list(
        difflib.unified_diff(
            old_md.splitlines(),
            new_md.splitlines(),
            fromfile="上一版",
            tofile="新版",
            lineterm="",
        )
    )
    return "\n".join(diff_lines) if diff_lines else None
