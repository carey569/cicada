"""系统提示片段和上下文提供者（详细设计 §4.4）。

- 片段按 ``order`` 拼接，之间空一行，渲染结果存进 ``turns.system_prompt``，整轮不变。片段的输出只能依赖
  「每天最多变一次」的数据，不能含时间戳、随机数、计数器，否则每轮都缓存未命中。
- 预留顺序：``base`` 0、``profile`` 100（Phase 1）、``guidelines`` 200（Phase 1）、``skills`` 300（Phase 4）。
- 上下文提供者的输出拼成用户消息开头的 ``<context>`` 块（§3.2），会被写进会话日志。
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ...domain.model import ConversationId


@dataclass(frozen=True)
class PromptInput:
    """渲染系统提示和注入块时可用的信息。"""

    conversation_id: ConversationId
    now: datetime
    """本轮开始的时间（UTC）。"""
    timezone: str
    """用户时区（IANA 名称）。"""
    user_text: str


class PromptFragment(Protocol):
    """系统提示的一个片段。"""

    @property
    def key(self) -> str:
        """``base``、``profile``、``guidelines``、``skills``。"""
        ...

    @property
    def order(self) -> int:
        """越小越靠前。"""
        ...

    async def render(self, prompt: PromptInput) -> str | None:
        """None 表示本轮不出现。"""
        ...


class ContextProvider(Protocol):
    """往 ``<context>`` 注入块里加内容。"""

    @property
    def key(self) -> str:
        """``clock``、``memory_recall``……"""
        ...

    @property
    def order(self) -> int:
        """越小越靠前。"""
        ...

    async def lines(self, prompt: PromptInput) -> list[str]:
        """注入的若干行；空列表表示本轮没有内容。"""
        ...


async def render_system_prompt(fragments: Sequence[PromptFragment], prompt: PromptInput) -> str:
    """按 ``order``（同序按 key）拼接片段，之间空一行。"""
    parts: list[str] = []
    for fragment in sorted(fragments, key=lambda f: (f.order, f.key)):
        text = await fragment.render(prompt)
        if text and text.strip():
            parts.append(text.strip())
    return "\n\n".join(parts)


async def render_user_message(providers: Sequence[ContextProvider], prompt: PromptInput) -> str:
    """注入块 + 用户原话；没有注入内容时就是用户原话。"""
    lines: list[str] = []
    for provider in sorted(providers, key=lambda p: (p.order, p.key)):
        lines += await provider.lines(prompt)
    if not lines:
        return prompt.user_text
    block = "\n".join(lines)
    return f"<context>\n{block}\n</context>\n\n{prompt.user_text}"
