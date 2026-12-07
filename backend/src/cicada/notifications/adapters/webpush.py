"""``PushSender`` 的 pywebpush 实现。

pywebpush 是同步库（基于 requests），放在 ``asyncio.to_thread`` 里调用，不阻塞事件循环。
第三方异常都转换成 ``PushResult``，不往外抛。
"""

import asyncio
import email.utils
import logging
from datetime import UTC, datetime
from typing import Any

import requests
from py_vapid import Vapid02  # type: ignore[import-untyped]  # py-vapid 没有类型信息
from pywebpush import WebPushException, webpush  # type: ignore[import-untyped]  # 同上

from cicada.notifications.app.ports import PushResult, Urgency
from cicada.notifications.domain.model import PushSubscription, VapidKeys

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 10.0
_MAX_ERROR_BODY = 200


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    """解析 ``Retry-After``：秒数或 HTTP 日期。"""
    if value is None or not value.strip():
        return None
    value = value.strip()
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - (now or datetime.now(UTC))).total_seconds(), 0.0)


def _error_from_exception(err: WebPushException) -> PushResult:
    response: Any = err.response
    status = getattr(response, "status_code", None) if response is not None else None
    if not isinstance(status, int):
        return PushResult(ok=False, status_code=None, gone=False, retry_after=None, error=str(err))
    reason = getattr(response, "reason", "") or ""
    body = ""
    try:
        body = str(response.text or "")[:_MAX_ERROR_BODY]
    except (AttributeError, UnicodeDecodeError):
        body = ""
    retry_after = None
    headers = getattr(response, "headers", None)
    if headers is not None and (status == 429 or status >= 500):
        retry_after = parse_retry_after(headers.get("Retry-After"))
    message = f"{status} {reason}".strip()
    if body:
        message = f"{message}: {body}"
    return PushResult(
        ok=False,
        status_code=status,
        gone=status in (404, 410),
        retry_after=retry_after,
        error=message,
    )


class PyWebPushSender:
    """用 pywebpush 发送（aes128gcm 加密，VAPID 签名）。"""

    def __init__(self, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout_seconds
        self._signers: dict[str, Any] = {}

    def _signer(self, vapid: VapidKeys) -> Any:
        # 直接传 Vapid 对象：传字符串时 pywebpush 会先把它当文件路径检查。
        signer = self._signers.get(vapid.private_key)
        if signer is None:
            signer = Vapid02.from_raw(vapid.private_key.encode("ascii"))
            self._signers = {vapid.private_key: signer}
        return signer

    async def send(
        self,
        subscription: PushSubscription,
        payload: bytes,
        *,
        vapid: VapidKeys,
        ttl: int,
        urgency: Urgency,
        topic: str | None,
    ) -> PushResult:
        """发送一条推送。"""
        headers: dict[str, str | int | float] = {"Urgency": urgency}
        if topic:
            headers["Topic"] = topic
        try:
            response = await asyncio.to_thread(
                webpush,
                subscription_info={
                    "endpoint": subscription.endpoint,
                    "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                },
                data=payload,
                vapid_private_key=self._signer(vapid),
                vapid_claims={"sub": vapid.subject},  # pywebpush 会往里补 aud、exp，每次新建
                ttl=ttl,
                headers=headers,
                timeout=self._timeout,
            )
        except WebPushException as err:
            result = _error_from_exception(err)
            logger.info("推送失败 %s: %s", result.status_code, result.error)
            return result
        except requests.RequestException as err:
            logger.info("推送网络错误: %s", type(err).__name__)
            return PushResult(
                ok=False, status_code=None, gone=False, retry_after=None, error=f"网络错误: {err}"
            )
        status = getattr(response, "status_code", 201)
        return PushResult(
            ok=True,
            status_code=status if isinstance(status, int) else 201,
            gone=False,
            retry_after=None,
            error=None,
        )
