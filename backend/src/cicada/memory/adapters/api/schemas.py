"""memory 与 profile 接口的 Pydantic 请求 / 响应模型（camelCase，ID 为字符串）。"""

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from cicada.memory.domain.model import (
    Memory,
    MemoryKind,
    ProfileSection,
    ProfileVersion,
    SourceRef,
)
from cicada.platform.api import ApiModel

type MemoryKindLiteral = Literal["fact", "preference", "goal", "person", "habit_pattern", "value"]
type MemoryStatusLiteral = Literal["active", "dormant", "superseded", "retracted"]
type ProfileSectionKeyLiteral = Literal[
    "basic", "work", "relations", "health", "interests", "goals", "preferences", "values"
]


class SourceRefOut(ApiModel):
    """证据来源。"""

    type: str
    id: str
    quote: str

    @classmethod
    def from_domain(cls, ref: SourceRef) -> "SourceRefOut":
        """领域 → DTO。"""
        return cls(type=ref.type, id=ref.id, quote=ref.quote)


class MemoryOut(ApiModel):
    """一条长期记忆。"""

    id: str
    kind: str
    section: str
    subject: str | None
    content: str
    confidence: float
    importance: int
    status: str
    pinned: bool
    sensitive: bool
    source_refs: list[SourceRefOut]
    valid_from: date | None
    valid_to: date | None
    superseded_by: str | None
    access_count: int
    last_accessed_at: datetime | None
    created_by: str
    created_at: datetime | None
    updated_at: datetime | None

    @classmethod
    def from_domain(cls, m: Memory) -> "MemoryOut":
        """领域 → DTO。"""
        return cls(
            id=str(m.id or 0),
            kind=m.kind.value,
            section=m.section,
            subject=m.subject,
            content=m.content,
            confidence=round(m.confidence, 4),
            importance=m.importance,
            status=m.status.value,
            pinned=m.pinned,
            sensitive=m.sensitive,
            source_refs=[SourceRefOut.from_domain(r) for r in m.source_refs],
            valid_from=m.valid_from,
            valid_to=m.valid_to,
            superseded_by=str(m.superseded_by) if m.superseded_by is not None else None,
            access_count=m.access_count,
            last_accessed_at=m.last_accessed_at,
            created_by=m.created_by.value,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )


class CreateMemoryIn(ApiModel):
    """手动新建一条记忆。"""

    content: str = Field(min_length=1, max_length=500, description="一句话记忆内容")
    kind: MemoryKindLiteral = "fact"
    section: ProfileSectionKeyLiteral | None = None
    subject: str | None = Field(default=None, max_length=60)
    importance: int = Field(default=4, ge=1, le=5)
    pinned: bool = True
    valid_from: date | None = None

    def kind_enum(self) -> MemoryKind:
        """转枚举。"""
        return MemoryKind(self.kind)


class UpdateMemoryIn(ApiModel):
    """编辑一条记忆。"""

    content: str | None = Field(default=None, min_length=1, max_length=500)
    kind: MemoryKindLiteral | None = None
    section: ProfileSectionKeyLiteral | None = None
    subject: str | None = Field(default=None, max_length=60)
    importance: int | None = Field(default=None, ge=1, le=5)
    pinned: bool | None = None


class ProfileItemOut(ApiModel):
    """画像某一节里的单条要点。"""

    text: str
    memory_ids: list[str]


class ProfileSectionOut(ApiModel):
    """画像的一节。"""

    key: str
    title: str
    body: str
    locked: bool
    items: list[ProfileItemOut]

    @classmethod
    def from_domain(cls, sec: ProfileSection) -> "ProfileSectionOut":
        """领域 → DTO。"""
        return cls(
            key=sec.key,
            title=sec.title,
            body=sec.body,
            locked=sec.locked,
            items=[
                ProfileItemOut(text=it.text, memory_ids=list(it.memory_ids)) for it in sec.items()
            ],
        )


class ProfileOut(ApiModel):
    """当前用户画像。"""

    id: str | None
    version: int
    created_at: datetime
    created_by: str
    reason: str
    diff_md: str | None
    sections: list[ProfileSectionOut]

    @classmethod
    def from_domain(cls, ver: ProfileVersion) -> "ProfileOut":
        """领域 → DTO。"""
        return cls(
            id=str(ver.id) if ver.id is not None else None,
            version=ver.version,
            created_at=ver.created_at,
            created_by=ver.created_by.value,
            reason=ver.reason,
            diff_md=ver.diff_md,
            sections=[ProfileSectionOut.from_domain(s) for s in ver.sections],
        )


class ProfileVersionSummaryOut(ApiModel):
    """画像历史版本列表项。"""

    id: str
    version: int
    created_at: datetime
    created_by: str
    reason: str
    based_on_version: int | None
    diff_md: str | None

    @classmethod
    def from_domain(cls, ver: ProfileVersion) -> "ProfileVersionSummaryOut":
        """领域 → DTO。"""
        return cls(
            id=str(ver.id or 0),
            version=ver.version,
            created_at=ver.created_at,
            created_by=ver.created_by.value,
            reason=ver.reason,
            based_on_version=ver.based_on_version,
            diff_md=ver.diff_md,
        )


class EditProfileSectionIn(ApiModel):
    """编辑某一节画像。"""

    body: str = Field(max_length=2000, description="要点 Markdown")
    base_version: int = Field(ge=0, description="乐观锁版本号（初始空白画像为 0）")


class EditProfileSectionOut(ApiModel):
    """编辑或解锁某一节后的结果。"""

    version: int
    section_key: str
    locked: bool
