"""assistant 访问 memory 与 evolution 导出的跨领域适配器（运行期按名字查找）。"""

from collections.abc import Awaitable, Sequence

from cicada.assistant.app.ports import (
    MemorySearchHit,
    ProfileSnapshot,
    RememberedMemory,
)
from cicada.memory.app.manage_memories import RememberCommand
from cicada.memory.domain.model import MemoryCreatedBy, MemoryKind
from cicada.platform.modules import ExportRegistry


class MemoryAdapter:
    """实现 ``ProfileProvider``、``MemorySearch``、``MemoryWriter``。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def current(self) -> ProfileSnapshot | None:
        """读取最新版用户画像。"""
        getter = self._exports.get("memory", "get_profile")
        if not callable(getter):
            return None
        res = getter()
        if not isinstance(res, Awaitable):
            return None
        profile = await res
        content_md = str(getattr(profile, "content_md", "") or "")
        version = int(getattr(profile, "version", 0) or 0)
        if not content_md.strip():
            return None
        return ProfileSnapshot(version=version, content_md=content_md)

    async def search(
        self, query: str, *, kinds: Sequence[str] | None = None, limit: int = 8
    ) -> list[MemorySearchHit]:
        """语义检索记忆。"""
        searcher = self._exports.get("memory", "search_memories")
        if not callable(searcher):
            return []
        parsed_kinds = [MemoryKind(k) for k in kinds] if kinds else None
        res = searcher(query, kinds=parsed_kinds, limit=limit, exclude_sensitive=True)
        if not isinstance(res, Awaitable):
            return []
        hits = await res
        out: list[MemorySearchHit] = []
        for item in hits:
            mem = getattr(item, "memory", None)
            if mem is None:
                continue
            out.append(
                MemorySearchHit(
                    memory_id=str(getattr(mem, "id", "")),
                    kind=str(getattr(getattr(mem, "kind", ""), "value", "")),
                    content=str(getattr(mem, "content", "")),
                    confidence=float(getattr(mem, "confidence", 0.0)),
                    pinned=bool(getattr(mem, "pinned", False)),
                    valid_from=getattr(mem, "valid_from", None),
                )
            )
        return out

    async def remember(self, content: str, *, kind: str) -> RememberedMemory:
        """写入固定记忆。"""
        writer = self._exports.get("memory", "remember")
        if not callable(writer):
            return RememberedMemory(memory_id="", content=content)
        res = writer(
            RememberCommand(content=content, kind=MemoryKind(kind), created_by=MemoryCreatedBy.USER)
        )
        if not isinstance(res, Awaitable):
            return RememberedMemory(memory_id="", content=content)
        saved = await res
        mem = getattr(saved, "memory", None)
        superseded = getattr(saved, "superseded_ids", ())
        return RememberedMemory(
            memory_id=str(getattr(mem, "id", "")),
            content=str(getattr(mem, "content", content)),
            superseded_ids=tuple(str(i) for i in superseded),
        )


class GuidelinesAdapter:
    """实现 ``GuidelineProvider``。"""

    def __init__(self, exports: ExportRegistry) -> None:
        self._exports = exports

    async def active(self, scopes: Sequence[str]) -> list[str]:
        """读取指定范围的生效准则。"""
        getter = self._exports.get("evolution", "active_guidelines")
        if not callable(getter):
            return []
        res = getter(tuple(scopes))
        if not isinstance(res, Awaitable):
            return []
        lines = await res
        return [str(x) for x in lines]
