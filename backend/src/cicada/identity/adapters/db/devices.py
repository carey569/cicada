"""``DeviceTokenRepository`` 的实现：``device_tokens`` 表。"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.identity.adapters.db.models import DeviceTokenRow
from cicada.identity.domain.devices import DeviceScope, DeviceToken


def _to_domain(row: DeviceTokenRow) -> DeviceToken:
    return DeviceToken(
        id=row.id,
        name=row.name,
        token_hash=row.token_hash,
        scope=DeviceScope(row.scope),
        session_epoch=row.session_epoch,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        idle_alerted_at=row.idle_alerted_at,
        photo_sync_enabled=row.photo_sync_enabled,
        photo_sync_seen_at=row.photo_sync_seen_at,
    )


class SqlDeviceTokenRepository:
    """设备令牌。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, device: DeviceToken) -> DeviceToken:
        """新建，返回带 ID 的对象。"""
        row = DeviceTokenRow(
            name=device.name,
            token_hash=device.token_hash,
            scope=device.scope.value,
            session_epoch=device.session_epoch,
            created_at=device.created_at,
            last_used_at=device.last_used_at,
            revoked_at=device.revoked_at,
            idle_alerted_at=device.idle_alerted_at,
            photo_sync_enabled=device.photo_sync_enabled,
            photo_sync_seen_at=device.photo_sync_seen_at,
        )
        self._session.add(row)
        await self._session.flush()
        return _to_domain(row)

    async def find(self, device_id: int, *, for_update: bool = False) -> DeviceToken | None:
        """按 ID 取（含已撤销的）。"""
        stmt = select(DeviceTokenRow).where(DeviceTokenRow.id == device_id)
        if for_update:
            stmt = stmt.with_for_update()
        row = (await self._session.execute(stmt)).scalar_one_or_none()
        return None if row is None else _to_domain(row)

    async def find_by_hash(self, token_hash: str) -> DeviceToken | None:
        """按令牌哈希取（含已撤销的）。"""
        row = (
            await self._session.execute(
                select(DeviceTokenRow).where(DeviceTokenRow.token_hash == token_hash)
            )
        ).scalar_one_or_none()
        return None if row is None else _to_domain(row)

    async def list_unrevoked(self) -> list[DeviceToken]:
        """没被撤销的，按签发时间倒序。"""
        rows = (
            await self._session.execute(
                select(DeviceTokenRow)
                .where(DeviceTokenRow.revoked_at.is_(None))
                .order_by(DeviceTokenRow.created_at.desc(), DeviceTokenRow.id.desc())
            )
        ).scalars()
        return [_to_domain(r) for r in rows]

    async def save(self, device: DeviceToken) -> None:
        """保存使用时间、撤销时间、提醒时间和相册同步状态。"""
        if device.id is None:
            raise ValueError("设备还没有 ID")
        await self._session.execute(
            update(DeviceTokenRow)
            .where(DeviceTokenRow.id == device.id)
            .values(
                last_used_at=device.last_used_at,
                revoked_at=device.revoked_at,
                idle_alerted_at=device.idle_alerted_at,
                photo_sync_enabled=device.photo_sync_enabled,
                photo_sync_seen_at=device.photo_sync_seen_at,
            )
        )
