"""``api: fake`` 的假 provider：本地开发、端到端测试和各领域的测试用，不需要任何密钥、不联网。

行为是确定的、可预测的：

**对话**（``FakeChatProvider``，没有注入脚本时按下面的规则回答）

- 没有工具：回复「（模拟回答）」加最后一条用户消息的摘录。
- 有工具：
  1. 用户消息包含「提醒」且有 ``create_reminder`` 工具 → 调用它，参数
     ``{"title": 消息正文, "fire_at": 当前时间 + 1 小时（ISO 8601，带时区）}``；
  2. 否则有 ``search_records`` 工具 → 用用户消息作为 ``query`` 调用一次；
  3. 拿到工具结果后给出回答：引用工具结果里出现的第一个记录 id，写成 ``[#id]``
     （从结果文本里匹配 ``"id": "数字"`` 或 ``#数字``）；没有记录就说没找到。
     上一步调用的是 ``create_reminder`` 时回答「已设置提醒」。
- 角色开了思考时带一小段固定的 ``reasoning_content``；流式时回答切成几段增量。
- 最后一条用户消息含 ``【慢】`` 时放慢：非流式调用（含结构化输出）先等 ``2 × slow_delay`` 秒，
  流式的每段正文之前等 ``slow_delay`` 秒。端到端测试用它看到「处理中」和「停止生成」。
- 结构化输出：按传入的 Pydantic 模型生成一个合法实例（见 ``structured.sample_instance``）。

**嵌入**（``FakeEmbeddingProvider``）：文本的哈希生成确定的单位向量（默认 1024 维）；
同样的文本得到同样的向量，相似的文本不一定相似。查询和文档用同样的算法（不加查询说明）。

**语音转写**（``FakeTranscriptionProvider``）：返回「（模拟转写）<音频字节数> 字节」，带一条分句。

**注入脚本**：``FakeChatProvider.script([...])`` 按顺序返回预设的回复，用完后回到上面的规则：

- ``str``：一条文字回复（结构化输出时就是原始输出，可以故意给空白或坏 JSON 测重试）；
- ``ToolCall`` 或 ``list[ToolCall]``：一次（或并行的几次）工具调用；
- ``dict`` / ``BaseModel``：序列化成 JSON 作为回复（结构化输出用）；
- ``FakeReply``：完全控制正文、思考、工具调用、``finish_reason`` 和用量；
- 异常实例：这一次调用抛出它（例如 ``ProviderUnavailableError(...)``）。
"""

import asyncio
import hashlib
import json
import math
import re
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Self

from pydantic import BaseModel

from cicada.platform.llm.config import AsrRoleConfig, ChatRoleConfig, EmbeddingRoleConfig
from cicada.platform.llm.providers import EmbeddingBatch
from cicada.platform.llm.structured import last_user_text, sample_instance
from cicada.platform.llm.types import (
    AssistantMessage,
    AudioFormat,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    FinishReason,
    Message,
    ReasoningDelta,
    SystemMessage,
    TextDelta,
    TextPart,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolMessage,
    Transcript,
    Usage,
    UserMessage,
    Utterance,
)

FAKE_ANSWER_PREFIX = "（模拟回答）"
FAKE_REASONING = "（模拟思考）先理解用户的问题，再决定是否需要调用工具。"
FAKE_TRANSCRIPT_PREFIX = "（模拟转写）"
FAKE_TRANSCRIPT_DURATION_MS = 1000
REMINDER_TOOL = "create_reminder"
SEARCH_TOOL = "search_records"
_EXCERPT_CHARS = 50
_STREAM_PIECES = 4
SLOW_MARKER = "【慢】"
"""最后一条用户消息含这个标记时 fake 放慢输出（端到端测试用）。"""
DEFAULT_SLOW_DELAY = 1.5
"""放慢时流式每段正文前的等待秒数；非流式调用等两倍。"""
_RECORD_ID_RE = re.compile(r'"(?:id|recordId|record_id)"\s*:\s*"?(\d+)"?|#(\d+)')


def _excerpt(text: str, limit: int = _EXCERPT_CHARS) -> str:
    return " ".join(text.split())[:limit]


def make_tool_call(
    name: str, arguments: Mapping[str, object] | str, call_id: str | None = None
) -> ToolCall:
    """构造一个工具调用（参数可以是 dict，会序列化成 JSON）。"""
    args = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    return ToolCall(id=call_id or f"call_{name}", name=name, arguments=args)


@dataclass(frozen=True)
class FakeReply:
    """一条预设回复。``finish_reason`` 为 None 时按有没有工具调用取 ``tool_calls`` / ``stop``；
    ``reasoning`` 为 None 时，开了思考的角色用固定的思考文字。"""

    text: str | None = None
    reasoning: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: FinishReason | None = None
    usage: Usage | None = None


type ScriptItem = (
    str
    | ToolCall
    | Sequence[ToolCall]
    | FakeReply
    | Mapping[str, object]
    | BaseModel
    | BaseException
)


def _to_reply(item: ScriptItem) -> FakeReply | BaseException:
    if isinstance(item, BaseException | FakeReply):
        return item
    if isinstance(item, str):
        return FakeReply(text=item)
    if isinstance(item, ToolCall):
        return FakeReply(tool_calls=(item,))
    if isinstance(item, BaseModel):
        return FakeReply(text=item.model_dump_json(by_alias=True))
    if isinstance(item, Mapping):
        return FakeReply(text=json.dumps(dict(item), ensure_ascii=False))
    if isinstance(item, Sequence):
        calls = tuple(c for c in item if isinstance(c, ToolCall))
        if len(calls) == len(item):
            return FakeReply(tool_calls=calls)
    raise TypeError(f"不支持的脚本项：{item!r}")


@dataclass(frozen=True)
class FakeChatCall:
    """``FakeChatProvider`` 收到的一次调用（测试里断言请求内容用）。"""

    request: ChatRequest
    role: ChatRoleConfig
    mode: Literal["stream", "complete"]
    output_schema: type[BaseModel] | None = None


def _message_chars(message: Message) -> int:
    if isinstance(message, SystemMessage | ToolMessage):
        return len(message.content)
    if isinstance(message, UserMessage):
        if isinstance(message.content, str):
            return len(message.content)
        return sum(len(p.text) if isinstance(p, TextPart) else 256 for p in message.content)
    return len(message.content or "") + sum(len(c.arguments) for c in message.tool_calls)


def _split(text: str, pieces: int = _STREAM_PIECES) -> list[str]:
    size = max(1, math.ceil(len(text) / pieces))
    return [text[i : i + size] for i in range(0, len(text), size)]


class FakeChatProvider:
    """确定性的对话 provider，可以注入脚本。"""

    def __init__(
        self,
        name: str = "fake",
        *,
        now: Callable[[], datetime] | None = None,
        models: Sequence[str] = ("fake-chat",),
        slow_delay: float = DEFAULT_SLOW_DELAY,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.name = name
        self._now = now or (lambda: datetime.now(UTC))
        self._slow_delay = slow_delay
        self._sleep = sleep
        self._models = list(models)
        self._script: deque[FakeReply | BaseException] = deque()
        self._counter = 0
        self.calls: list[FakeChatCall] = []
        """收到的全部调用（按顺序）。"""

    # ---- 脚本 ----

    def script(self, items: Iterable[ScriptItem]) -> Self:
        """追加预设回复，按顺序一次调用用掉一条；用完后回到默认规则。返回自身，便于链式调用。"""
        self._script.extend(_to_reply(item) for item in items)
        return self

    @property
    def pending(self) -> int:
        """还没用掉的脚本条数。"""
        return len(self._script)

    def reset(self) -> None:
        """清空脚本和调用记录。"""
        self._script.clear()
        self.calls.clear()

    @property
    def requests(self) -> list[ChatRequest]:
        """收到的全部请求。"""
        return [c.request for c in self.calls]

    # ---- 默认规则 ----

    def _new_call(self, name: str, arguments: Mapping[str, object]) -> ToolCall:
        self._counter += 1
        return make_tool_call(name, arguments, f"fake_call_{self._counter}")

    @staticmethod
    def _answer_from_tools(messages: Sequence[Message]) -> str:
        results: list[ToolMessage] = []
        names: dict[str, str] = {}
        for message in reversed(messages):
            if isinstance(message, ToolMessage):
                results.insert(0, message)
            elif isinstance(message, AssistantMessage):
                names = {c.id: c.name for c in message.tool_calls}
                break
        called = {names.get(r.tool_call_id, "") for r in results}
        if REMINDER_TOOL in called:
            return f"{FAKE_ANSWER_PREFIX}好的，已经帮你设好提醒。"
        for result in results:
            match = _RECORD_ID_RE.search(result.content)
            if match:
                record_id = match.group(1) or match.group(2)
                return f"{FAKE_ANSWER_PREFIX}根据你的记录 [#{record_id}]，找到了相关内容。"
        return f"{FAKE_ANSWER_PREFIX}没有找到相关的记录。"

    def _default_reply(self, req: ChatRequest, output_schema: type[BaseModel] | None) -> FakeReply:
        user_text = last_user_text(req.messages)
        if output_schema is not None:
            instance = sample_instance(output_schema, user_text, self._now())
            return FakeReply(text=instance.model_dump_json(by_alias=True))
        if req.response_format == "json_object":
            return FakeReply(text="{}")
        conversation = [m for m in req.messages if not isinstance(m, SystemMessage)]
        if conversation and isinstance(conversation[-1], ToolMessage):
            return FakeReply(text=self._answer_from_tools(conversation))
        tools = {t.name for t in req.tools} if req.tool_choice != "none" else set()
        if REMINDER_TOOL in tools and "提醒" in user_text:
            fire_at = (self._now() + timedelta(hours=1)).isoformat(timespec="seconds")
            return FakeReply(
                tool_calls=(
                    self._new_call(REMINDER_TOOL, {"title": user_text, "fire_at": fire_at}),
                )
            )
        if SEARCH_TOOL in tools:
            return FakeReply(tool_calls=(self._new_call(SEARCH_TOOL, {"query": user_text}),))
        return FakeReply(text=f"{FAKE_ANSWER_PREFIX}{_excerpt(user_text)}")

    def _next(
        self,
        req: ChatRequest,
        role: ChatRoleConfig,
        mode: Literal["stream", "complete"],
        output_schema: type[BaseModel] | None,
    ) -> ChatResult:
        self.calls.append(FakeChatCall(req, role, mode, output_schema))
        item = self._script.popleft() if self._script else self._default_reply(req, output_schema)
        if isinstance(item, BaseException):
            raise item
        reasoning = item.reasoning
        if reasoning is None and role.thinking:
            reasoning = FAKE_REASONING
        message = AssistantMessage(
            content=item.text or None, reasoning_content=reasoning, tool_calls=item.tool_calls
        )
        finish: FinishReason = item.finish_reason or ("tool_calls" if item.tool_calls else "stop")
        usage = item.usage or Usage(
            input_tokens=sum(_message_chars(m) for m in req.messages),
            cache_hit_tokens=0,
            output_tokens=_message_chars(message) + len(reasoning or ""),
            reasoning_tokens=len(reasoning) if reasoning else None,
        )
        return ChatResult(
            message=message,
            finish_reason=finish,
            usage=usage,
            provider=self.name,
            model=role.model,
            latency_ms=0,
            provider_request_id=f"fake-{len(self.calls)}",
        )

    # ---- ChatProvider ----

    @staticmethod
    def _is_slow(req: ChatRequest) -> bool:
        return SLOW_MARKER in last_user_text(req.messages)

    async def complete(
        self,
        req: ChatRequest,
        role: ChatRoleConfig,
        *,
        output_schema: type[BaseModel] | None = None,
    ) -> ChatResult:
        """非流式调用。"""
        if self._is_slow(req):
            await self._sleep(self._slow_delay * 2)
        return self._next(req, role, "complete", output_schema)

    async def stream(self, req: ChatRequest, role: ChatRoleConfig) -> AsyncGenerator[ChatEvent]:
        """流式调用：思考 → 正文（切成几段）→ 工具调用 → ``Completed``。"""
        result = self._next(req, role, "stream", None)
        message = result.message
        if message.reasoning_content:
            for piece in _split(message.reasoning_content, 2):
                yield ReasoningDelta(piece)
        slow = self._is_slow(req)
        if message.content:
            for piece in _split(message.content):
                if slow:
                    await self._sleep(self._slow_delay)
                yield TextDelta(piece)
        for index, call in enumerate(message.tool_calls):
            yield ToolCallStarted(index, call.id, call.name)
        for call in message.tool_calls:
            yield ToolCallReady(call)
        yield Completed(result)

    async def list_models(self) -> list[str] | None:
        """声明的模型名。"""
        return list(self._models)

    async def aclose(self) -> None:
        """无事可做。"""


def fake_vector(text: str, dimensions: int = 1024) -> list[float]:
    """文本的哈希 → 确定的单位向量。"""
    values: list[float] = []
    counter = 0
    while len(values) < dimensions:
        digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
        values += [int.from_bytes(digest[i : i + 4], "big") / 2**31 - 1.0 for i in range(0, 32, 4)]
        counter += 1
    values = values[:dimensions]
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]


class FakeEmbeddingProvider:
    """确定性的嵌入 provider。脚本项：向量列表（一批的结果）或异常实例。"""

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self._script: deque[list[list[float]] | BaseException] = deque()
        self.calls: list[tuple[list[str], bool]] = []
        """收到的全部调用：(文本列表, 是否查询)。"""

    def script(self, items: Iterable[list[list[float]] | BaseException]) -> Self:
        """追加预设结果。"""
        self._script.extend(items)
        return self

    async def embed(
        self, texts: Sequence[str], role: EmbeddingRoleConfig, *, is_query: bool
    ) -> EmbeddingBatch:
        """嵌入一批文本。"""
        self.calls.append((list(texts), is_query))
        if self._script:
            item = self._script.popleft()
            if isinstance(item, BaseException):
                raise item
            vectors = item
        else:
            vectors = [fake_vector(t, role.dimensions) for t in texts]
        return EmbeddingBatch(
            vectors=vectors,
            usage=Usage(input_tokens=sum(len(t) for t in texts)),
            provider_request_id=f"fake-embed-{len(self.calls)}",
        )

    async def aclose(self) -> None:
        """无事可做。"""


class FakeTranscriptionProvider:
    """固定输出的语音转写 provider。脚本项：``Transcript`` 或异常实例。"""

    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self._script: deque[Transcript | BaseException] = deque()
        self.calls: list[tuple[int, AudioFormat]] = []
        """收到的全部调用：(音频字节数, 格式)。"""

    def script(self, items: Iterable[Transcript | BaseException]) -> Self:
        """追加预设结果。"""
        self._script.extend(items)
        return self

    async def transcribe(self, audio: bytes, fmt: AudioFormat, role: AsrRoleConfig) -> Transcript:
        """「（模拟转写）<字节数> 字节」，带一条分句。"""
        self.calls.append((len(audio), fmt))
        if self._script:
            item = self._script.popleft()
            if isinstance(item, BaseException):
                raise item
            return item
        text = f"{FAKE_TRANSCRIPT_PREFIX}{len(audio)} 字节"
        return Transcript(
            text=text,
            duration_ms=FAKE_TRANSCRIPT_DURATION_MS,
            utterances=(Utterance(start_ms=0, end_ms=FAKE_TRANSCRIPT_DURATION_MS, text=text),),
            provider_log_id=f"fake-asr-{len(self.calls)}",
        )

    async def aclose(self) -> None:
        """无事可做。"""
