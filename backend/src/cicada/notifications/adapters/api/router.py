"""推送订阅接口：``/api/v1/push-subscriptions``。"""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Header, Path, status
from fastapi.responses import JSONResponse

from cicada.notifications.app.get_vapid_public_key import GetVapidPublicKey
from cicada.notifications.app.list_subscriptions import ListSubscriptions
from cicada.notifications.app.send_test_notification import (
    SendTestNotification,
    SendTestNotificationCommand,
)
from cicada.notifications.app.subscribe import Subscribe
from cicada.notifications.app.unsubscribe import Unsubscribe
from cicada.platform.api import ApiResponse, Page, PageParams, ok, page_params

from .schemas import (
    PushTestIn,
    PushTestOut,
    SubscribeIn,
    SubscribeOut,
    SubscriptionOut,
    VapidPublicKeyOut,
)

_MAX_ID = 2**63 - 1
type SubscriptionIdPath = Annotated[int, Path(ge=1, le=_MAX_ID, description="订阅 ID")]


def build_router(
    *,
    get_public_key: GetVapidPublicKey,
    list_subscriptions: ListSubscriptions,
    subscribe: Subscribe,
    unsubscribe: Unsubscribe,
    send_test: SendTestNotification,
) -> APIRouter:
    """创建路由（用例由 ``module.build`` 注入）。"""
    router = APIRouter(prefix="/push-subscriptions", tags=["push-subscriptions"])

    @router.get(
        "/vapid-public-key",
        summary="取 VAPID 公钥",
        response_model=ApiResponse[VapidPublicKeyOut],
    )
    async def get_vapid_public_key() -> JSONResponse:
        return ok(VapidPublicKeyOut(public_key=await get_public_key()))

    @router.get(
        "",
        summary="列出已订阅推送的设备",
        response_model=ApiResponse[Page[SubscriptionOut]],
    )
    async def list_all(params: Annotated[PageParams, Depends(page_params)]) -> JSONResponse:
        views = await list_subscriptions()
        items = [SubscriptionOut.from_view(v) for v in views]
        page_items = items[params.offset : params.offset + params.limit]
        return ok(
            Page[SubscriptionOut](
                items=page_items, total=len(items), page=params.page, page_size=params.page_size
            )
        )

    @router.post(
        "",
        summary="订阅推送（按 endpoint 去重：已存在时更新并返回 200，新建返回 201）",
        response_model=ApiResponse[SubscribeOut],
        status_code=status.HTTP_201_CREATED,
    )
    async def create(
        body: SubscribeIn,
        user_agent: Annotated[str | None, Header(include_in_schema=False)] = None,
    ) -> JSONResponse:
        result = await subscribe(body.to_command(user_agent))
        out = SubscribeOut(
            id=str(result.subscription.id),
            device_label=result.subscription.device_label,
            created_at=result.subscription.created_at,
        )
        return ok(out, status_code=201 if result.created else 200)

    @router.delete(
        "/{subscription_id}",
        summary="取消订阅",
        response_model=ApiResponse[None],
    )
    async def remove(subscription_id: SubscriptionIdPath) -> JSONResponse:
        await unsubscribe(subscription_id)
        return ok(None)

    @router.post(
        "/test",
        summary="发送测试推送（可只发给一台设备）",
        response_model=ApiResponse[PushTestOut],
    )
    async def test_push(body: Annotated[PushTestIn | None, Body()] = None) -> JSONResponse:
        target = None
        if body is not None and body.subscription_id is not None:
            target = int(body.subscription_id)
        report = await send_test(SendTestNotificationCommand(subscription_id=target))
        return ok(PushTestOut.from_report(report))

    return router
