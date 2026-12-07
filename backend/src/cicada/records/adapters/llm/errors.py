"""模型层异常 → records 流水线错误。"""

from cicada.platform.llm import (
    AudioFormatError,
    AudioInputError,
    LLMError,
    ModelNotFoundError,
    ProviderAuthError,
)
from cicada.records.app.errors import (
    PermanentProcessingError,
    ProcessingError,
    TransientProcessingError,
)

PROCESSING_FAILED = "RECORD_PROCESSING_FAILED"


def translate_llm_error(err: LLMError) -> ProcessingError:
    """可重试的（网络、5xx、限流）和配置问题（密钥、模型名，修好后能恢复）按临时错误；其它按永久错误。"""
    if isinstance(err, AudioFormatError):
        return PermanentProcessingError("UNSUPPORTED_MEDIA_TYPE", "录音格式不支持")
    if isinstance(err, AudioInputError):
        return PermanentProcessingError("AUDIO_TOO_LONG", err.message)
    if err.retryable or isinstance(err, ProviderAuthError | ModelNotFoundError):
        return TransientProcessingError(f"模型服务暂时不可用：{err.message}")
    return PermanentProcessingError(PROCESSING_FAILED, err.message)
