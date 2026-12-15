"""用例：设备令牌的签发、校验、列出、撤销和相册同步开关（iOS 相册同步设计 §3.1，原生 App 设计 §3）。"""

import logging
import secrets
from dataclasses import dataclass
from datetime import datetime

from cicada.identity.app.login import Login, LoginCommand
from cicada.identity.app.ports import (
    Clock,
    DeviceAlerts,
    SessionEpochReader,
    TokenFactory,
    UnitOfWorkFactory,
)
from cicada.identity.domain.devices import DeviceScope, DeviceToken, clean_name, hash_token
from cicada.identity.domain.errors import DeviceNotFoundError, DeviceTokenInvalidError

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "cdt_"  # noqa: S105  令牌的固定前缀，不是密钥
"""设备令牌的前缀，方便在日志、密钥扫描里认出来。"""
DEVICE_SUBJECT = "device"


def new_device_token() -> str:
    """新的设备令牌明文（256 位随机数）。"""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


@dataclass(frozen=True)
class DeviceView:
    """给接口返回的设备信息（不含令牌）。"""

    id: int
    name: str
    scope: DeviceScope
    created_at: datetime
    last_used_at: datetime | None
    photo_sync_enabled: bool
    photo_sync_seen_at: datetime | None


def _view(device: DeviceToken) -> DeviceView:
    assert device.id is not None  # noqa: S101  存过库的设备一定有 ID
    return DeviceView(
        id=device.id,
        name=device.name,
        scope=device.scope,
        created_at=device.created_at,
        last_used_at=device.last_used_at,
        photo_sync_enabled=device.photo_sync_enabled,
        photo_sync_seen_at=device.photo_sync_seen_at,
    )


@dataclass(frozen=True)
class IssueDeviceCommand:
    """用登录密码换设备令牌。"""

    password: str
    name: str
    client_ip: str
    user_agent: str | None
    scope: DeviceScope = DeviceScope.PHOTO_SYNC


@dataclass(frozen=True)
class IssuedDevice:
    """签发结果：令牌明文只出现这一次。"""

    device: DeviceView
    token: str


class IssueDeviceToken:
    """校验密码（和网页登录共用限流和尝试记录），再签发令牌。"""

    def __init__(
        self,
        login: Login,
        uow: UnitOfWorkFactory,
        clock: Clock,
        *,
        tokens: TokenFactory = new_device_token,
    ) -> None:
        self._login = login
        self._uow = uow
        self._clock = clock
        self._tokens = tokens

    async def __call__(self, cmd: IssueDeviceCommand) -> IssuedDevice:
        """执行。

        Raises:
            InvalidDeviceNameError: 设备名不合格（在校验密码之前检查）。
            LoginThrottledError: 该 IP 失败次数过多。
            PasswordNotSetError: 还没有设置过密码。
            LoginFailedError: 密码不正确。
        """
        name = clean_name(cmd.name)
        result = await self._login(
            LoginCommand(password=cmd.password, client_ip=cmd.client_ip, user_agent=cmd.user_agent)
        )
        token = self._tokens()
        device = DeviceToken.issue(name, token, cmd.scope, result.session.epoch, self._clock.now())
        async with self._uow() as uow:
            added = await uow.devices.add(device)
            await uow.events.append(
                "identity.device.created",
                DEVICE_SUBJECT,
                str(added.id),
                {"name": added.name, "scope": added.scope.value},
            )
            await uow.commit()
        logger.info("签发设备令牌 %s（%s）", added.id, added.scope.value)
        return IssuedDevice(_view(added), token)


@dataclass(frozen=True)
class VerifiedDevice:
    """通过校验的设备。"""

    id: int
    name: str
    scope: DeviceScope


class VerifyDeviceToken:
    """鉴权中间件在带设备令牌的每个请求上调用：查令牌、检查纪元、有效期和权限，必要时记下使用时间。"""

    def __init__(self, uow: UnitOfWorkFactory, epochs: SessionEpochReader, clock: Clock) -> None:
        self._uow = uow
        self._epochs = epochs
        self._clock = clock

    async def __call__(self, token: str, scope: DeviceScope) -> VerifiedDevice:
        """校验。

        Raises:
            DeviceTokenInvalidError: 令牌不存在、已撤销、纪元已变、30 天没用过，或没有这个权限。
        """
        token_hash = hash_token(token)
        async with self._uow() as uow:
            device = await uow.devices.find_by_hash(token_hash)
        epoch = await self._epochs.current_epoch()
        now = self._clock.now()
        if device is None or device.id is None or not device.allows(scope, epoch, now):
            raise DeviceTokenInvalidError
        photo_sync = scope is DeviceScope.PHOTO_SYNC
        if device.touch(now, photo_sync=photo_sync):
            async with self._uow() as uow:
                current = await uow.devices.find(device.id, for_update=True)
                if current is not None and current.touch(now, photo_sync=photo_sync):
                    await uow.devices.save(current)
                    await uow.commit()
        return VerifiedDevice(device.id, device.name, device.scope)


class ListDevices:
    """有效的设备（没撤销、签发后没有「让所有设备下线」过、30 天内用过）。"""

    def __init__(self, uow: UnitOfWorkFactory, epochs: SessionEpochReader, clock: Clock) -> None:
        self._uow = uow
        self._epochs = epochs
        self._clock = clock

    async def __call__(self) -> list[DeviceView]:
        """执行。"""
        epoch = await self._epochs.current_epoch()
        now = self._clock.now()
        async with self._uow() as uow:
            devices = await uow.devices.list_unrevoked()
        return [_view(d) for d in devices if d.is_usable(epoch, now)]


@dataclass(frozen=True)
class SetPhotoSyncCommand:
    """App 报告「自动同步」开关的状态。"""

    device_id: int
    enabled: bool


class SetPhotoSync:
    """记下 App 的「自动同步」开关：只有开着才提醒「同步停了」。"""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: SetPhotoSyncCommand) -> DeviceView:
        """执行。

        Raises:
            DeviceNotFoundError: 不存在或已撤销。
        """
        async with self._uow() as uow:
            device = await uow.devices.find(cmd.device_id, for_update=True)
            if device is None or device.revoked_at is not None:
                raise DeviceNotFoundError
            if device.photo_sync_enabled != cmd.enabled:
                device.set_photo_sync(cmd.enabled, self._clock.now())
                await uow.devices.save(device)
                await uow.events.append(
                    "identity.device.photo_sync_changed",
                    DEVICE_SUBJECT,
                    str(cmd.device_id),
                    {"enabled": cmd.enabled},
                )
                await uow.commit()
        logger.info("设备 %s 的相册同步：%s", cmd.device_id, "开" if cmd.enabled else "关")
        return _view(device)


class RevokeDevice:
    """撤销一个设备的令牌。"""

    def __init__(self, uow: UnitOfWorkFactory, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, device_id: int) -> None:
        """执行。

        Raises:
            DeviceNotFoundError: 不存在或已撤销。
        """
        async with self._uow() as uow:
            device = await uow.devices.find(device_id, for_update=True)
            if device is None or device.revoked_at is not None:
                raise DeviceNotFoundError
            device.revoke(self._clock.now())
            await uow.devices.save(device)
            await uow.events.append(
                "identity.device.revoked", DEVICE_SUBJECT, str(device_id), {"name": device.name}
            )
            await uow.commit()
        logger.info("撤销设备令牌 %s", device_id)


IDLE_ALERT_TITLE = "Cicada 同步停了"


def idle_alert_body(name: str, days: int) -> str:
    """「同步停了」提醒的正文。"""
    return (
        f"「{name}」已经 {days} 天没有同步照片。可能是 App 的签名过期了（免费签名 7 天要用 Xcode "
        "重新安装一次），或者 App 在多任务界面被划掉了，打开 App 看看。不再用这台设备的话，"
        "可以在「我」页撤销它；不想再同步照片的话，在 App 里关掉「自动同步」。"
    )


class AlertIdleDevices:
    """每天检查一次：开着自动同步的设备超过 3 天没同步就推送提醒（定时任务调用）。"""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        epochs: SessionEpochReader,
        clock: Clock,
        alerts: DeviceAlerts,
    ) -> None:
        self._uow = uow
        self._epochs = epochs
        self._clock = clock
        self._alerts = alerts

    async def __call__(self) -> int:
        """执行，返回提醒了几台设备。推送发不出去的设备不记提醒时间，下次再试。"""
        now = self._clock.now()
        epoch = await self._epochs.current_epoch()
        async with self._uow() as uow:
            devices = await uow.devices.list_unrevoked()
        alerted = 0
        for device in devices:
            if device.id is None or not device.needs_idle_alert(now, epoch):
                continue
            days = device.idle_days(now)
            # 推送是外部调用，不放在事务里
            if not await self._alerts.send(
                title=IDLE_ALERT_TITLE, body=idle_alert_body(device.name, days)
            ):
                logger.warning("设备 %s 已经 %s 天没同步，提醒没有送达", device.id, days)
                continue
            async with self._uow() as uow:
                current = await uow.devices.find(device.id, for_update=True)
                if current is None or not current.needs_idle_alert(now, epoch):
                    continue
                current.mark_idle_alerted(now)
                await uow.devices.save(current)
                await uow.events.append(
                    "identity.device.idle_alerted", DEVICE_SUBJECT, str(device.id), {"days": days}
                )
                await uow.commit()
            alerted += 1
            logger.info("设备 %s 已经 %s 天没同步，已推送提醒", device.id, days)
        return alerted
