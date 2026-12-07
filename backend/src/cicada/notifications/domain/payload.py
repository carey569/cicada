"""Web Push 载荷：严格按共用约定第 7 节。

```json
{"title": "...", "body": "...", "url": "/reminders/45", "tag": "reminder-45",
 "data": {"kind": "reminder", "reminderId": "45", "fireId": "901"},
 "actions": [{"action": "complete", "title": "完成"}]}
```
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .errors import InvalidPushMessageError

MAX_PAYLOAD_BYTES = 3 * 1024
"""Web Push 加密后上限约 4 KB，明文 JSON 留出余量。"""

KNOWN_KINDS = frozenset(
    {
        "reminder",
        "reminder-missed",
        "test",
        "ops",
        "insight",
        "skill-proposal",
        "skill-result",
        "habit",
        "decision-review",
    }
)
"""共用约定第 7 节登记的 ``data.kind`` 取值。新增取值先改共用约定，再加到这里。"""

_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ELLIPSIS = "…"


def topic_for(tag: str) -> str | None:
    """RFC 8030 的 ``Topic`` 头：只含 base64url 字符、不超过 32 个字符；不满足时不带 topic。"""
    return tag if _TOPIC_RE.fullmatch(tag) else None


@dataclass(frozen=True)
class PushAction:
    """通知上的按钮（iOS 不显示）。"""

    action: str
    title: str


@dataclass(frozen=True)
class PushMessage:
    """一条推送的内容。构造时校验，``encode()`` 得到 UTF-8 JSON 载荷。"""

    title: str
    body: str
    url: str
    tag: str
    data: Mapping[str, str]
    actions: tuple[PushAction, ...] = field(default=())

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise InvalidPushMessageError("推送标题不能为空")
        kind = self.data.get("kind")
        if kind is None:
            raise InvalidPushMessageError("推送 data 必须包含 kind")
        if kind not in KNOWN_KINDS:
            raise InvalidPushMessageError(f"未登记的推送类型: {kind}")
        if not self.url.startswith("/") or self.url.startswith("//"):
            raise InvalidPushMessageError("推送链接必须是站内路径（以 / 开头）")
        if not self.tag:
            raise InvalidPushMessageError("推送 tag 不能为空")
        for action in self.actions:
            if not action.action or not action.title:
                raise InvalidPushMessageError("通知按钮的 action 和 title 不能为空")

    @property
    def kind(self) -> str:
        """``data.kind``。"""
        return self.data["kind"]

    def _document(self, title: str, body: str) -> dict[str, object]:
        return {
            "title": title,
            "body": body,
            "url": self.url,
            "tag": self.tag,
            "data": dict(self.data),
            "actions": [{"action": a.action, "title": a.title} for a in self.actions],
        }

    def _encoded(self, title: str, body: str) -> bytes:
        return json.dumps(
            self._document(title, body), ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")

    def encode(self, max_bytes: int = MAX_PAYLOAD_BYTES) -> bytes:
        """编码成 JSON 载荷；超过 ``max_bytes`` 时先截断正文，仍然超长再截断标题。

        Raises:
            InvalidPushMessageError: 标题和正文都截断后仍然超长（data 太大）。
        """
        payload = self._encoded(self.title, self.body)
        if len(payload) <= max_bytes:
            return payload
        body = _shrink(self.body, lambda text: len(self._encoded(self.title, text)) <= max_bytes)
        if body is not None:
            return self._encoded(self.title, body)
        title = _shrink(self.title, lambda text: len(self._encoded(text, "")) <= max_bytes)
        if title is None or not title:
            raise InvalidPushMessageError("推送内容过大")
        return self._encoded(title, "")


def _shrink(text: str, fits: Callable[[str], bool]) -> str | None:
    """找到能放下的最长前缀（加省略号）；空串也放不下时返回 None。"""
    if not fits(""):
        return None
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(text[:mid] + _ELLIPSIS):
            low = mid
        else:
            high = mid - 1
    return text[:low] + _ELLIPSIS if low else ""
