"""流水线和外部服务的错误（不对外暴露为接口错误，写进记录的 ``error``）。

适配器把第三方异常（模型层、抓取、ffmpeg）转换成这里的类型，用例按类型决定重试还是失败。
"""


class ProcessingError(Exception):
    """外部服务或加工步骤失败的基类。"""


class TransientProcessingError(ProcessingError):
    """超时、5xx、限流、网络错误：还有次数就退回 ``pending`` 等任务队列重试。"""


class PermanentProcessingError(ProcessingError):
    """再试也不会好：音频解不开、超长、文件损坏、模型输出不合格。

    Attributes:
        code: 写进记录 ``error.code`` 的错误码（如 ``AUDIO_TOO_LONG``）。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LinkFetchError(ProcessingError):
    """网页抓取失败。

    Attributes:
        blocked: 被 SSRF 规则拦截（不可重试，警告 ``link_fetch_blocked``）。
        transient: 值得稍后重试（超时、连接失败、5xx、429）。
    """

    def __init__(self, message: str, *, blocked: bool = False, transient: bool = False) -> None:
        super().__init__(message)
        self.blocked = blocked
        self.transient = transient


class ReminderRejectedError(Exception):
    """reminders 拒绝创建提醒（时间已过、RRULE 非法、提醒服务不可用等），消息是给人看的原因。"""


class DuplicateIdempotencyKeyError(Exception):
    """并发请求用同一个 ``Idempotency-Key`` 插入（唯一约束冲突），用例重新读取后决定重放或冲突。"""
