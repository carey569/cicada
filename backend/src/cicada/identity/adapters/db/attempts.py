"""``LoginAttemptRepository`` 的实现：``login_attempts`` 表。"""

from datetime import datetime
from typing import cast

from sqlalchemy import CursorResult, delete, insert, text
from sqlalchemy.ext.asyncio import AsyncSession

from cicada.identity.adapters.db.models import LoginAttemptRow
from cicada.identity.domain.throttle import AttemptStats, ThrottlePolicy

_STATS_SQL = text(
    """
    WITH last_ok AS (
      SELECT max(created_at) AS at FROM login_attempts
      WHERE client_ip = CAST(:ip AS inet) AND succeeded
    ),
    ip_fail AS (
      SELECT a.created_at FROM login_attempts a, last_ok
      WHERE a.client_ip = CAST(:ip AS inet) AND NOT a.succeeded
        AND a.created_at > :hour_ago
        AND (last_ok.at IS NULL OR a.created_at > last_ok.at)
    )
    SELECT
      (SELECT count(*) FROM ip_fail WHERE created_at > :minute_ago) AS failures_1m,
      (SELECT min(created_at) FROM ip_fail WHERE created_at > :minute_ago) AS oldest_1m,
      (SELECT count(*) FROM ip_fail) AS failures_1h,
      (SELECT max(created_at) FROM ip_fail) AS last_failure,
      (SELECT count(*) FROM login_attempts
         WHERE NOT succeeded AND created_at > :hour_ago) AS global_failures_1h
    """
)


class SqlLoginAttemptRepository:
    """登录尝试记录；绑定在 UoW 的 session 上。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def stats(self, client_ip: str, now: datetime) -> AttemptStats:
        """限流统计；该 IP 只统计最近一次成功登录之后的失败。"""
        row = (
            await self._session.execute(
                _STATS_SQL,
                {
                    "ip": client_ip,
                    "minute_ago": now - ThrottlePolicy.MINUTE_WINDOW,
                    "hour_ago": now - ThrottlePolicy.HOUR_WINDOW,
                },
            )
        ).one()
        return AttemptStats(
            ip_failures_1m=int(row.failures_1m),
            ip_oldest_failure_1m=row.oldest_1m,
            ip_failures_1h=int(row.failures_1h),
            ip_last_failure_at=row.last_failure,
            global_failures_1h=int(row.global_failures_1h),
        )

    async def record(
        self, client_ip: str, user_agent: str | None, *, succeeded: bool, at: datetime
    ) -> None:
        """记一次尝试（User-Agent 截到 512 个字符）。"""
        await self._session.execute(
            insert(LoginAttemptRow).values(
                client_ip=client_ip,
                user_agent=user_agent[:512] if user_agent else None,
                succeeded=succeeded,
                created_at=at,
            )
        )

    async def purge_before(self, cutoff: datetime) -> int:
        """删除 ``cutoff`` 之前的记录。"""
        result = await self._session.execute(
            delete(LoginAttemptRow).where(LoginAttemptRow.created_at < cutoff)
        )
        return int(cast(CursorResult[tuple[()]], result).rowcount)
