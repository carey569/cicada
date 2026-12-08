"""模型无关的中性类型：消息、工具、流式事件、调用结果、用量、转写结果。

适配器负责把它们翻译成各家协议的格式；领域适配器只和这些类型打交道。
"""

from dataclasses import dataclass
from typing import Any, Literal

ChatRoleName = Literal["agent", "fast", "vision", "reflect"]
"""对话类角色。"""
RoleName = Literal["agent", "fast", "vision", "reflect", "embedding", "asr"]
"""全部角色。"""
CHAT_ROLES: tuple[ChatRoleName, ...] = ("agent", "fast", "vision", "reflect")
ALL_ROLES: tuple[RoleName, ...] = ("agent", "fast", "vision", "reflect", "embedding", "asr")

ImageMime = Literal["image/jpeg", "image/png", "image/gif", "image/webp"]
AudioFormat = Literal["ogg_opus", "wav", "mp3"]


@dataclass(frozen=True)
class TextPart:
    """用户消息里的一段文字。"""

    text: str


@dataclass(frozen=True)
class ImagePart:
    """用户消息里的一张图片（base64 内联发送）。"""

    data: bytes
    mime: ImageMime
    detail: Literal["auto", "low", "high"] | None = None
    """None：不发送，用服务端默认。"""


ContentPart = TextPart | ImagePart


@dataclass(frozen=True)
class ToolCall:
    """模型发起的一次工具调用。"""

    id: str
    name: str
    arguments: str
    """模型给出的 JSON 字符串，原样保存、原样回传；解析和校验由调用方做。"""


@dataclass(frozen=True)
class SystemMessage:
    """系统消息。"""

    content: str


@dataclass(frozen=True)
class UserMessage:
    """用户消息：纯文本，或文字和图片组成的多段内容。"""

    content: str | tuple[ContentPart, ...]


@dataclass(frozen=True)
class AssistantMessage:
    """助手消息。写进会话日志时 ``content``、``reasoning_content``、``tool_calls`` 都原样保留。"""

    content: str | None
    reasoning_content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()


@dataclass(frozen=True)
class ToolMessage:
    """工具结果。"""

    tool_call_id: str
    content: str


Message = SystemMessage | UserMessage | AssistantMessage | ToolMessage


@dataclass(frozen=True)
class ToolSpec:
    """工具定义。"""

    name: str
    description: str
    parameters: dict[str, Any]
    """JSON Schema；由调用方保证每次生成的内容和键顺序一致（前缀缓存）。"""


@dataclass(frozen=True)
class ChatRequest:
    """一次对话请求。"""

    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...] = ()
    tool_choice: Literal["auto", "none"] = "auto"
    response_format: Literal["text", "json_object"] = "text"
    max_output_tokens: int | None = None
    """None：用角色配置。"""


@dataclass(frozen=True)
class Usage:
    """一次调用的用量。"""

    input_tokens: int | None = None
    cache_hit_tokens: int | None = None
    output_tokens: int | None = None
    """含思考 token（OpenAI 协议的 completion_tokens）。"""
    reasoning_tokens: int | None = None
    """服务商返回才有，只用于分析，不重复计费。"""


FinishReason = Literal["stop", "tool_calls", "length", "content_filter", "other"]


@dataclass(frozen=True)
class ChatResult:
    """一次对话调用的完整结果。"""

    message: AssistantMessage
    finish_reason: FinishReason
    usage: Usage
    provider: str
    model: str
    latency_ms: int
    provider_request_id: str | None = None


# ---- 流式事件 ----


@dataclass(frozen=True)
class ReasoningDelta:
    """思考内容的增量。"""

    text: str


@dataclass(frozen=True)
class TextDelta:
    """回答正文的增量。"""

    text: str


@dataclass(frozen=True)
class ToolCallStarted:
    """工具调用的名字已经到达（参数可能还没完整）。"""

    index: int
    call_id: str
    name: str


@dataclass(frozen=True)
class ToolCallReady:
    """工具调用的参数已完整（流结束后统一发出）。"""

    call: ToolCall


@dataclass(frozen=True)
class Completed:
    """最后一个事件。"""

    result: ChatResult


ChatEvent = ReasoningDelta | TextDelta | ToolCallStarted | ToolCallReady | Completed


# ---- 调用上下文：只用于记账，不发给模型 ----


@dataclass(frozen=True)
class CallContext:
    """调用上下文，写进 ``llm_calls``。"""

    purpose: str
    """``<领域>.<用途>``，如 ``assistant.step``、``records.enrich``、``records.embed``。"""
    conversation_id: int | None = None
    turn_id: int | None = None
    step: int | None = None
    subject_type: str | None = None
    subject_id: str | None = None


# ---- 嵌入与转写 ----


@dataclass(frozen=True)
class Utterance:
    """转写结果里的一句。"""

    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True)
class Transcript:
    """转写结果。"""

    text: str
    """静音时为空字符串。"""
    duration_ms: int
    """音频时长；服务商不返回时为 0（路由层用调用方给的时长补上）。"""
    utterances: tuple[Utterance, ...] = ()
    """带时间戳的分句；服务商不给时间戳时为空。"""
    provider_log_id: str | None = None
    usage: Usage | None = None
    """按 token 计费的服务（``openai-chat-audio``）返回的用量；按时长计费的为 None。"""


@dataclass(frozen=True)
class AudioInputSpec:
    """语音模型对输入音频的要求（来自 ``models.yaml`` 的 ``asr`` 声明）。"""

    formats: tuple[AudioFormat, ...]
    """支持的格式，按优先顺序（调用方转码时取第一个自己能产出的）。"""
    max_seconds: int | None = None
    """单次请求的音频时长上限。"""
    max_bytes: int | None = None
    """单次请求的音频大小上限。"""
    segment_seconds: int | None = None
    """更长的音频由调用方切成不超过这么长的段逐段转写；None 表示不用切。"""


# ---- 模型信息 ----


@dataclass(frozen=True)
class ModelCapabilities:
    """模型能力（来自 ``models.yaml``）。"""

    chat: bool = False
    tools: bool = False
    vision: bool = False
    thinking: bool = False
    json_mode: bool = False
    json_schema: bool = False
    strict_tools: bool = False
    embedding: bool = False
    asr: bool = False


@dataclass(frozen=True)
class ModelInfo:
    """绑定角色的模型的信息（供写入 ``conversations.provider/model`` 等）。"""

    role: RoleName
    provider: str
    model: str
    capabilities: ModelCapabilities
    thinking: bool = False
    dimensions: int | None = None
    """仅嵌入。"""

    @property
    def embed_model_id(self) -> str:
        """``<provider>/<model>@<dim>``，records 写 ``chunks.embed_model`` 时用。"""
        return f"{self.provider}/{self.model}@{self.dimensions}"
