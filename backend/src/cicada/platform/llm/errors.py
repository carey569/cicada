"""模型层的异常。SDK 和 httpx 的异常都在适配器里转换成这些类型，不漏出 platform/llm。

领域适配器再把它们转换成领域异常（例如 assistant 把 ``LLMError`` 转成 ``MODEL_UNAVAILABLE``）；
worker 按 ``retryable`` 决定任务是否退避重试。
"""

from collections.abc import Sequence


class ModelsConfigError(ValueError):
    """``models.yaml`` 读取或校验失败；进程应当启动失败。"""

    def __init__(self, problems: Sequence[str], *, path: str | None = None) -> None:
        self.problems = list(problems)
        where = f"（{path}）" if path else ""
        lines = "\n".join(f"  - {p}" for p in self.problems)
        super().__init__(f"模型配置不正确{where}：\n{lines}")


class LLMError(Exception):
    """模型调用失败的基类。"""

    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str | None = None,
        status: int | None = None,
        provider_request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.model = model
        self.status = status
        self.provider_request_id = provider_request_id


class ProviderUnavailableError(LLMError):
    """网络错误、超时、5xx；重试后仍失败。"""

    retryable = True


class RateLimitedError(LLMError):
    """429。"""

    retryable = True

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str | None = None,
        status: int | None = 429,
        provider_request_id: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(
            message,
            provider=provider,
            model=model,
            status=status,
            provider_request_id=provider_request_id,
        )
        self.retry_after = retry_after


class ProviderAuthError(LLMError):
    """401、402、403：密钥、权限或余额问题。"""


class ModelNotFoundError(LLMError):
    """404：模型名不存在或已下线。"""


class BadRequestError(LLMError):
    """400、422：通常是我们的 bug。"""


class ContextTooLongError(BadRequestError):
    """400：输入超过了模型的上下文长度（调用方应缩短历史后重试）。"""


class ContentRefusedError(LLMError):
    """``finish_reason = content_filter``。"""


class OutputTruncatedError(LLMError):
    """``complete()`` 时 ``finish_reason = length``。"""


class StructuredOutputError(LLMError):
    """结构化输出两次都不合格。"""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str | None = None,
        raw: str | None = None,
        errors: str = "",
    ) -> None:
        super().__init__(message, provider=provider, model=model)
        self.raw = raw
        self.errors = errors


class CapabilityError(LLMError):
    """请求用了模型不支持的能力，没有发出。"""


class TranscriptionError(LLMError):
    """语音转写失败的基类。"""


class AudioFormatError(TranscriptionError):
    """音频格式不对，不重试。"""


class AudioInputError(TranscriptionError):
    """空音频、超长、超大，不重试。"""
