"""notifications 模块的组装：路由、错误码、导出的用例和命令行扩展。

导出（``ctx.exports`` 里模块名 ``notifications``）：

- ``send_notification``：``SendNotification``，``await send(SendNotificationCommand) -> DeliveryReport``；
  reminders 的 ``Notifier`` 适配器用它。
- ``cli.notify``：``OpsNotifyCommand``，``async (*, title: str, body: str) -> CommandReport``。
- ``cli.rotate_vapid``：``RotateVapidCommand``，``async () -> CommandReport``（命令行入口待集成）。

必须排在 reminders 前面构建。
"""

import logging

from pydantic_settings import BaseSettings, SettingsConfigDict

from cicada.notifications.adapters.api.errors import ERROR_CODES
from cicada.notifications.adapters.api.router import build_router
from cicada.notifications.adapters.cli import OpsNotifyCommand, RotateVapidCommand
from cicada.notifications.adapters.db.uow import NotificationsUnitOfWork
from cicada.notifications.adapters.endpoint_guard import PublicEndpointGuard
from cicada.notifications.adapters.vapid import SettingsVapidKeyStore
from cicada.notifications.adapters.webpush import PyWebPushSender
from cicada.notifications.app.dispatch import PushDispatcher
from cicada.notifications.app.get_vapid_public_key import GetVapidPublicKey
from cicada.notifications.app.list_subscriptions import ListSubscriptions
from cicada.notifications.app.ports import Clock, PushSender, Sleep
from cicada.notifications.app.rotate_vapid_keys import RotateVapidKeys
from cicada.notifications.app.send_notification import SendNotification
from cicada.notifications.app.send_ops_notification import SendOpsNotification
from cicada.notifications.app.send_test_notification import SendTestNotification
from cicada.notifications.app.subscribe import Subscribe
from cicada.notifications.app.unsubscribe import Unsubscribe
from cicada.notifications.domain.errors import PushNotConfiguredError
from cicada.platform.modules import CLI_NOTIFY, BuildContext, DomainModule, ModuleBuilder
from cicada.platform.security.ssrf import Resolver, system_resolver

logger = logging.getLogger(__name__)

MODULE_NAME = "notifications"
EXPORT_SEND_NOTIFICATION = "send_notification"
EXPORT_CLI_ROTATE_VAPID = "cli.rotate_vapid"


class NotificationsSettings(BaseSettings):
    """notifications 自己的配置（环境变量前缀 ``CICADA_``）。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_", env_file=".env", extra="ignore")

    vapid_subject: str | None = None
    """``mailto:you@example.com`` 或 https 地址；没配时用 ``CICADA_PUBLIC_ORIGIN``（须为 https）。"""
    push_timeout_seconds: float = 10.0
    """单次推送请求超时。"""
    push_max_subscriptions: int = 20
    """订阅数上限，超出时删除最久没成功的一条。"""


def make_builder(
    *,
    settings: NotificationsSettings | None = None,
    sender: PushSender | None = None,
    resolver: Resolver | None = None,
    clock: Clock | None = None,
    sleep: Sleep | None = None,
) -> ModuleBuilder:
    """返回 ``build`` 函数；测试可以替换推送发送、DNS 解析、时钟和重试等待。"""

    def build(ctx: BuildContext) -> DomainModule:
        cfg = settings or NotificationsSettings()
        clk = clock or ctx.clock

        def uow() -> NotificationsUnitOfWork:
            return NotificationsUnitOfWork(ctx.database.session_factory)

        vapid = SettingsVapidKeyStore(
            ctx.settings_store, [cfg.vapid_subject, ctx.settings.public_origin]
        )
        push_sender = sender or PyWebPushSender(timeout_seconds=cfg.push_timeout_seconds)
        dispatcher = PushDispatcher(uow, push_sender, clk, sleep=sleep)
        send = SendNotification(dispatcher, vapid)
        get_public_key = GetVapidPublicKey(vapid)
        router = build_router(
            get_public_key=get_public_key,
            list_subscriptions=ListSubscriptions(uow),
            subscribe=Subscribe(
                uow,
                PublicEndpointGuard(resolver or system_resolver),
                clk,
                max_subscriptions=cfg.push_max_subscriptions,
            ),
            unsubscribe=Unsubscribe(uow),
            send_test=SendTestNotification(dispatcher, vapid),
        )

        async def ensure_vapid_keys() -> None:
            try:
                await vapid.get_or_create()
            except PushNotConfiguredError as err:
                logger.warning("%s", err)

        return DomainModule(
            name=MODULE_NAME,
            routers=[router],
            error_codes=ERROR_CODES,
            exports={
                EXPORT_SEND_NOTIFICATION: send,
                CLI_NOTIFY: OpsNotifyCommand(SendOpsNotification(send)),
                EXPORT_CLI_ROTATE_VAPID: RotateVapidCommand(RotateVapidKeys(uow, vapid)),
            },
            on_startup=[ensure_vapid_keys] if ctx.process == "api" else [],
        )

    return build


def build(ctx: BuildContext) -> DomainModule:
    """``MODULE_BUILDERS`` 用的构建函数。"""
    return make_builder()(ctx)
