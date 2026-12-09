"""引用（详细设计 §8）：在文字流里识别 ``[#id]``，补全标题和片段，同一轮同一记录只发一次。

- 规范写法 ``[#123]``；兼容 ``[#123, #456]``、``[#123、#456]``，以及模型偶尔写出的全角形式
  ``【#123】``、``［#123］``、``[＃123]``。
- 增量可能把一个引用切成两半，所以保留未闭合的尾部（最长 64 字符）和下一个增量一起判断；
  步骤结束时 ``flush()``。
- 补全顺序：本轮工具结果里出现过的记录 → ``RecordSearch.get`` → 都没有就不发，计入 ``invalid``。
"""

import logging
import re
from collections.abc import Iterable

from ...domain.model import CitationRef
from ..ports import RecordNotFound, RecordSearch

logger = logging.getLogger(__name__)

_OPEN = "[【［"
_CLOSE = "]】］"
CITATION_RE = re.compile(r"[\[【［]([#＃]\d+(?:\s*[,，、]\s*[#＃]\d+)*)[\]】］]")
_ID_RE = re.compile(r"[#＃](\d+)")
MAX_PENDING = 64
"""未闭合的尾部最多保留多少字符。"""
SNIPPET_CHARS = 120
"""从正文补全片段时取多少字。"""


def citation_ids(text: str) -> list[str]:
    """一段完整文字里引用的记录 ID（按出现顺序，不去重）。"""
    return [rid for match in CITATION_RE.finditer(text) for rid in _ID_RE.findall(match.group(1))]


def display_title(title: str | None, snippet: str, record_id: str) -> str:
    """卡片标题：没有标题时用片段开头，再没有就是「记录 #id」。"""
    if title and title.strip():
        return title.strip()
    excerpt = " ".join(snippet.split())[:30]
    return excerpt or f"记录 #{record_id}"


class RecordResolver:
    """按 ID 找记录的标题和片段：先查本轮工具结果，再查 ``RecordSearch``。"""

    def __init__(self, search: RecordSearch | None) -> None:
        self._search = search
        self._known: dict[str, CitationRef] = {}

    def remember(self, records: Iterable[CitationRef]) -> None:
        """登记工具结果里出现的记录（后出现的覆盖先出现的）。"""
        for ref in records:
            self._known[ref.record_id] = ref

    async def resolve(self, record_id: str) -> CitationRef | None:
        """找不到返回 None。"""
        known = self._known.get(record_id)
        if known is not None:
            return known
        if self._search is None:
            return None
        try:
            content = await self._search.get(record_id, 0, SNIPPET_CHARS)
        except RecordNotFound:
            return None
        except Exception:
            logger.warning("补全引用 #%s 失败", record_id, exc_info=True)
            return None
        snippet = content.text[:SNIPPET_CHARS]
        ref = CitationRef(
            record_id=content.record_id,
            kind=content.kind,
            title=display_title(content.title, snippet, content.record_id),
            snippet=snippet,
            created_at=content.created_at,
        )
        self._known[record_id] = ref
        return ref


class CitationTracker:
    """在文字流里识别引用；同一轮同一 ID 只产出一次。"""

    def __init__(self, resolver: RecordResolver) -> None:
        self._resolver = resolver
        self._pending = ""
        self._seen: set[str] = set()
        self.found: list[CitationRef] = []
        """本轮发出的引用（按发出顺序）。"""
        self.invalid = 0
        """引用了、但查不到的 ID 个数。"""

    async def feed(self, delta: str) -> list[CitationRef]:
        """送入一段增量，返回新识别出的引用。"""
        buffer = self._pending + delta
        refs, rest = await self._scan(buffer)
        self._pending = _unclosed_tail(rest)
        return refs

    async def flush(self) -> list[CitationRef]:
        """一步结束：处理剩下的尾部（未闭合的部分直接丢弃）。"""
        buffer, self._pending = self._pending, ""
        refs, _ = await self._scan(buffer)
        return refs

    async def _scan(self, buffer: str) -> tuple[list[CitationRef], str]:
        refs: list[CitationRef] = []
        end = 0
        for match in CITATION_RE.finditer(buffer):
            end = match.end()
            for record_id in _ID_RE.findall(match.group(1)):
                if record_id in self._seen:
                    continue
                self._seen.add(record_id)
                ref = await self._resolver.resolve(record_id)
                if ref is None:
                    self.invalid += 1
                    continue
                self.found.append(ref)
                refs.append(ref)
        return refs, buffer[end:]


def _unclosed_tail(text: str) -> str:
    """最后一个还没闭合的左括号（``[``、``【``、``［``）开始的部分（太长就丢弃）。"""
    start = max(text.rfind(ch) for ch in _OPEN)
    if start == -1 or any(ch in text[start:] for ch in _CLOSE):
        return ""
    tail = text[start:]
    return tail if len(tail) <= MAX_PENDING else ""
