"""适配器共用的重试：只重试 ``retryable`` 的错误（网络、超时、429、5xx），指数退避加抖动。

第 n 次重试前等 ``base_delay × 2^(n-1)`` 秒，再加 0–30% 的随机抖动；429 带 ``Retry-After``
时按它等（最多 30 秒）。次数上限取 provider 的 ``max_retries``。
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from cicada.platform.llm.errors import LLMError, RateLimitedError

logger = logging.getLogger(__name__)

type Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class RetryPolicy:
    """重试参数。``sleep``、``jitter`` 可以在测试里替换。"""

    max_retries: int = 2
    base_delay: float = 0.5
    max_retry_after: float = 30.0
    sleep: Sleep | None = None
    """None：``asyncio.sleep``。"""
    jitter: Callable[[], float] | None = None
    """返回 [0, 1) 的随机数；None：``random.random``。"""

    def delay_for(self, attempt: int, err: LLMError) -> float:
        """第 ``attempt``（从 1 开始）次重试前要等多久。"""
        if isinstance(err, RateLimitedError) and err.retry_after is not None:
            return max(0.0, min(err.retry_after, self.max_retry_after))
        backoff = self.base_delay * 2.0 ** (attempt - 1)
        jitter = self.jitter() if self.jitter is not None else random.random()  # noqa: S311  退避抖动，不涉及安全
        return backoff * (1 + 0.3 * jitter)


async def call_with_retry[T](
    operation: Callable[[], Awaitable[T]], policy: RetryPolicy, *, what: str
) -> T:
    """执行 ``operation``，遇到可重试的 ``LLMError`` 时按策略重试。

    Args:
        operation: 一次尝试；失败时必须抛已经转换好的 ``LLMError``。
        policy: 重试参数。
        what: 写进日志的说明（如 ``deepseek/deepseek-flash chat``）。
    """
    attempt = 0
    while True:
        try:
            return await operation()
        except LLMError as err:
            if not err.retryable or attempt >= policy.max_retries:
                raise
            attempt += 1
            delay = policy.delay_for(attempt, err)
            logger.warning(
                "%s 失败（%s），%.2f 秒后第 %s 次重试",
                what,
                type(err).__name__,
                delay,
                attempt,
            )
            await (policy.sleep or asyncio.sleep)(delay)
