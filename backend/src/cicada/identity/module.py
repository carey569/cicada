"""identity 模块的组装：``build(ctx) -> DomainModule``。

- 路由：``POST /auth/login``、``POST /auth/logout``、``GET /auth/me``；设备令牌 ``/devices``。
- 定时任务：每天 10:00 检查开着自动同步的设备，超过 3 天没同步就推送提醒（``identity.alert_idle_devices``）。
- 中间件：``SessionMiddleware``（全局鉴权 + CSRF），其它领域的路由不用做任何事就受保护；
  ``/photo-sync/`` 下的接口只认设备令牌。
- 导出：``cli.set_password``（``cicada set-password``）、``cli.revoke_sessions``（``cicada revoke-sessions``）。
- 启动钩子（只在 API 进程）：加载 JWT 密钥（``CICADA_JWT_SECRET`` 优先，否则读 / 生成 ``settings``）。
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.middleware import Middleware

from cicada.identity.adapters.api.cookies import SessionCookie
from cicada.identity.adapters.api.csrf import CsrfPolicy
from cicada.identity.adapters.api.devices import build_devices_router
from cicada.identity.adapters.api.errors import ERROR_CODES
from cicada.identity.adapters.api.middleware import SessionMiddleware
from cicada.identity.adapters.api.router import build_router
from cicada.identity.adapters.cli import (
    CLI_REVOKE_SESSIONS,
    PasswordSetterCommand,
    RevokeSessionsCommand,
)
from cicada.identity.adapters.crypto.argon2_hasher import Argon2PasswordHasher
from cicada.identity.adapters.crypto.jwt_issuer import MIN_SECRET_LENGTH, JwtTokenIssuer
from cicada.identity.adapters.db.credential_store import SqlSessionEpochReader, load_jwt_secret
from cicada.identity.adapters.db.uow import IdentityUnitOfWork
from cicada.identity.adapters.notifications import NotificationsDeviceAlerts
from cicada.identity.app.devices import (
    AlertIdleDevices,
    IssueDeviceToken,
    ListDevices,
    RevokeDevice,
    SetPhotoSync,
    VerifyDeviceToken,
)
from cicada.identity.app.login import Login
from cicada.identity.app.logout import Logout
from cicada.identity.app.ports import Clock, DeviceAlerts, PasswordHasher
from cicada.identity.app.reauthenticate import Reauthenticate
from cicada.identity.app.set_password import SetPassword
from cicada.identity.app.verify_session import VerifySession
from cicada.platform.jobs import JobContext, JobHandler
from cicada.platform.modules import CLI_SET_PASSWORD, BuildContext, DomainModule
from cicada.platform.wakeup import CronEntry

MODULE_NAME = "identity"
ALERT_IDLE_DEVICES_JOB = "identity.alert_idle_devices"
ALERT_IDLE_DEVICES_CRON = "0 10 * * *"
"""每天上午 10 点（用户时区）：白天收到提醒才看得到。"""


class IdentitySettings(BaseSettings):
    """identity 自己的配置（环境变量前缀 ``CICADA_``，变量名按鉴权与安全设计第 12 节）。"""

    model_config = SettingsConfigDict(env_prefix="CICADA_", env_file=".env", extra="ignore")

    jwt_secret: SecretStr | None = None
    """``CICADA_JWT_SECRET``：设置后优先使用（至少 32 个字符）；留空时用 ``settings`` 里自动生成的。"""
    cookie_secure: bool = True
    """``CICADA_COOKIE_SECURE``：只在本地 http 开发时设为 false（Cookie 名去掉 ``__Host-``、不带 Secure）。"""

    @field_validator("jwt_secret", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("jwt_secret")
    @classmethod
    def _check_length(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"CICADA_JWT_SECRET 至少需要 {MIN_SECRET_LENGTH} 个字符")
        return value


def check_cookie_config(config: IdentitySettings, public_origin: str) -> None:
    """生产配置校验：对外地址是 https 时不允许关闭 Secure Cookie。

    Raises:
        ValueError: ``CICADA_COOKIE_SECURE=false`` 且 ``CICADA_PUBLIC_ORIGIN`` 是 https。
    """
    if not config.cookie_secure and urlsplit(public_origin).scheme == "https":
        raise ValueError(
            "CICADA_COOKIE_SECURE=false 只能用于本地 http 开发；CICADA_PUBLIC_ORIGIN 是 https 时必须为 true"
        )


def build(ctx: BuildContext) -> DomainModule:
    """identity 模块（配置从环境变量读取）。"""
    return build_identity(ctx, IdentitySettings())


def build_identity(
    ctx: BuildContext,
    config: IdentitySettings,
    *,
    hasher: PasswordHasher | None = None,
    clock: Clock | None = None,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    alerts: DeviceAlerts | None = None,
) -> DomainModule:
    """组装 identity 模块。

    Args:
        ctx: 平台服务。
        config: identity 配置。
        hasher: 密码哈希器；None 时用 argon2 默认参数（测试里传低成本参数）。
        clock: 时钟；None 时用 ``ctx.clock``（测试里传假时钟）。
        sleep: 全局减速时的等待函数；None 时用 ``asyncio.sleep``。
        alerts: 「同步停了」提醒的发送；None 时推送到手机（测试里传替身）。
    """
    check_cookie_config(config, ctx.settings.public_origin)
    clock = clock or ctx.clock
    hasher = hasher or Argon2PasswordHasher()

    def uow() -> IdentityUnitOfWork:
        return IdentityUnitOfWork(ctx.database.session_factory)

    tokens = JwtTokenIssuer(clock)
    login = Login(uow, hasher, tokens, clock, sleep=sleep or asyncio.sleep)
    logout = Logout(uow)
    set_password = SetPassword(uow, hasher)
    epochs = SqlSessionEpochReader(ctx.database.session_factory)
    verify = VerifySession(tokens, epochs, clock)
    verify_device = VerifyDeviceToken(uow, epochs, clock)
    revoke_device = RevokeDevice(uow, clock)
    alert_idle = AlertIdleDevices(
        uow, epochs, clock, alerts or NotificationsDeviceAlerts(ctx.exports)
    )

    async def run_alert_idle(_job: JobContext) -> None:
        await alert_idle()

    cookie = SessionCookie(secure=config.cookie_secure)
    csrf = CsrfPolicy(ctx.settings.public_origin)
    override = config.jwt_secret.get_secret_value() if config.jwt_secret is not None else None

    async def load_secret() -> None:
        tokens.set_secret(await load_jwt_secret(ctx.settings_store, override))

    return DomainModule(
        name=MODULE_NAME,
        routers=[
            build_router(
                login=login,
                logout=logout,
                revoke_device=revoke_device,
                cookie=cookie,
                timezone=ctx.settings_store.timezone_name,
            ),
            build_devices_router(
                issue=IssueDeviceToken(login, uow, clock),
                list_devices=ListDevices(uow, epochs, clock),
                revoke=revoke_device,
                set_photo_sync=SetPhotoSync(uow, clock),
            ),
        ],
        error_codes=ERROR_CODES,
        job_handlers=[
            JobHandler(
                type=ALERT_IDLE_DEVICES_JOB,
                run=run_alert_idle,
                timeout=timedelta(minutes=5),
                max_attempts=3,
            )
        ],
        cron_entries=[
            CronEntry(
                name=ALERT_IDLE_DEVICES_JOB,
                schedule=ALERT_IDLE_DEVICES_CRON,
                job_type=ALERT_IDLE_DEVICES_JOB,
            )
        ],
        middlewares=[
            Middleware(
                SessionMiddleware,
                verify=verify,
                cookie=cookie,
                csrf=csrf,
                verify_device=verify_device,
            )
        ],
        exports={
            CLI_SET_PASSWORD: PasswordSetterCommand(set_password),
            CLI_REVOKE_SESSIONS: RevokeSessionsCommand(logout),
            "auth.reauthenticate": Reauthenticate(login),
        },
        on_startup=[load_secret] if ctx.process == "api" else [],
    )
