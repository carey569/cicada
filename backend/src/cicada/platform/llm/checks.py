"""发请求之前的能力和输入检查：不满足直接抛异常，不发请求、不记账。"""

from cicada.platform.llm.config import AsrSpec
from cicada.platform.llm.errors import AudioFormatError, AudioInputError, CapabilityError
from cicada.platform.llm.openai_completions.mapping import strict_schema_problems
from cicada.platform.llm.types import (
    AudioFormat,
    ChatRequest,
    ImagePart,
    ModelCapabilities,
    UserMessage,
)

MAX_IMAGE_BYTES = 20 * 1024 * 1024
"""单张图片 base64 之前的上限（DeepSeek 内联图片上限 32 MiB、整个请求 48 MiB）。"""


def _images(req: ChatRequest) -> list[ImagePart]:
    images: list[ImagePart] = []
    for message in req.messages:
        if isinstance(message, UserMessage) and not isinstance(message.content, str):
            images += [p for p in message.content if isinstance(p, ImagePart)]
    return images


def check_chat_request(
    req: ChatRequest, caps: ModelCapabilities, *, provider: str, model: str
) -> None:
    """检查请求用到的能力模型是否都支持。

    Raises:
        CapabilityError: 模型不支持对话、图片、工具或 JSON 模式；图片过大；严格模式的 schema 不合规。
    """

    def fail(message: str) -> CapabilityError:
        return CapabilityError(message, provider=provider, model=model)

    if not caps.chat:
        raise fail("模型不支持对话")
    images = _images(req)
    if images and not caps.vision:
        raise fail("模型不支持图片输入")
    for image in images:
        if len(image.data) > MAX_IMAGE_BYTES:
            raise fail(f"图片 {len(image.data)} 字节，超过上限 {MAX_IMAGE_BYTES} 字节")
    if req.tools and not caps.tools:
        raise fail("模型不支持工具调用")
    if req.response_format == "json_object" and not caps.json_mode:
        raise fail("模型不支持 JSON 模式")
    if req.tools and caps.strict_tools:
        for tool in req.tools:
            problems = strict_schema_problems(tool.parameters)
            if problems:
                raise fail(f"工具 {tool.name} 的参数 schema 不满足严格模式：{'；'.join(problems)}")


def check_audio_input(
    audio: bytes,
    fmt: AudioFormat,
    spec: AsrSpec | None,
    *,
    provider: str,
    model: str,
    duration_ms: int | None = None,
) -> None:
    """检查音频格式、大小和时长（调用方给了时长才检查）。

    Raises:
        AudioInputError: 空音频、超过大小或时长上限。
        AudioFormatError: 格式不在模型声明的 ``formats`` 里。
    """
    if not audio:
        raise AudioInputError("音频是空的", provider=provider, model=model)
    if spec is None:
        return
    if fmt not in spec.formats:
        raise AudioFormatError(
            f"不支持的音频格式 {fmt}（支持 {', '.join(spec.formats)}）",
            provider=provider,
            model=model,
        )
    if len(audio) > spec.max_bytes:
        raise AudioInputError(
            f"音频 {len(audio)} 字节，超过上限 {spec.max_bytes} 字节",
            provider=provider,
            model=model,
        )
    if duration_ms is not None and duration_ms > spec.max_seconds * 1000:
        raise AudioInputError(
            f"音频 {duration_ms / 1000:.1f} 秒，超过单次上限 {spec.max_seconds} 秒",
            provider=provider,
            model=model,
        )
