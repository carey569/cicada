"""各角色的模型健康状态（内存中）。

启动时的远程检查和每次真实调用的成功 / 失败都会更新它；``GET /usage-stats`` 的 ``modelStatus``
从这里取。不做定时重新检查（worker 不轮询）。
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from cicada.platform.llm.types import RoleName

RoleStatus = Literal[
    "ok", "unchecked", "model_missing", "unreachable", "auth_failed", "dimension_mismatch"
]
HEALTHY_STATUSES: frozenset[RoleStatus] = frozenset({"ok", "unchecked"})


@dataclass(frozen=True)
class RoleHealth:
    """一个角色的状态。"""

    role: RoleName
    provider: str
    model: str
    status: RoleStatus
    checked_at: datetime | None = None
    detail: str | None = None


class ModelHealth:
    """各角色的状态表。"""

    def __init__(
        self,
        roles: dict[RoleName, tuple[str, str]],
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Args:
        roles: 角色 → (provider, model)。
        now: 时间来源（带时区）；None 时用系统 UTC 时间。
        """
        self._now = now or (lambda: datetime.now(UTC))
        self._state: dict[RoleName, RoleHealth] = {
            role: RoleHealth(role=role, provider=provider, model=model, status="unchecked")
            for role, (provider, model) in roles.items()
        }

    def set(self, role: RoleName, status: RoleStatus, detail: str | None = None) -> None:
        """更新一个角色的状态。"""
        current = self._state[role]
        self._state[role] = RoleHealth(
            role=role,
            provider=current.provider,
            model=current.model,
            status=status,
            checked_at=self._now(),
            detail=detail,
        )

    def get(self, role: RoleName) -> RoleHealth:
        """一个角色的状态。"""
        return self._state[role]

    def snapshot(self) -> list[RoleHealth]:
        """全部角色的状态（按配置顺序）。"""
        return list(self._state.values())
