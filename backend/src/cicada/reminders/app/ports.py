"""reminders 的端口：仓储、重复规则计算、通知、时钟、用户偏好、事件日志、事务。"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, Self

from ..domain.model import (
    FireId,
    RecurrenceWindow,
    Reminder,
    ReminderFire,
    ReminderId,
    ReminderStatus,
)

type ReminderGroup = Literal["upcoming", "recurring", "attention", "history"]
type Urgency = Literal["very-low", "low", "normal", "high"]


@dataclass(frozen=True)
class ReminderQuery:
    """列表查询（详细设计 §4.7）。

    Attributes:
        group: 提醒页的分组；为空时按 ``statuses`` 和时间范围过滤（assistant 的工具用）。
        statuses: 只要这些状态（与 ``group`` 同时给出时两个条件都要满足）。
        due_from: 有效时间（``next_fire_at``，没有时取 ``due_at``）不早于它。
        due_to: 有效时间早于它。
        source_record_id: 只要由这条记录识别出的提醒。
    """

    group: ReminderGroup | None = None
    statuses: tuple[ReminderStatus, ...] = ()
    due_from: datetime | None = None
    due_to: datetime | None = None
    source_record_id: int | None = None
    page: int = 1
    page_size: int = 20


class ReminderRepository(Protocol):
    """``reminders``、``reminder_fires`` 表。"""

    async def add(self, reminder: Reminder) -> Reminder:
        """插入并返回带 ID 的提醒。"""
        ...

    async def get(self, reminder_id: ReminderId, *, for_update: bool = False) -> Reminder:
        """按 ID 取；不存在抛 ``ReminderNotFoundError``。"""
        ...

    async def save(self, reminder: Reminder) -> None:
        """保存修改。"""
        ...

    async def query(self, query: ReminderQuery) -> tuple[list[Reminder], int]:
        """分页列表和总数。"""
        ...

    async def list_cancellable_for_record(self, record_id: int) -> list[Reminder]:
        """由这条记录识别出、还没触发过的提醒（``active`` 且 ``fire_count = 0``），加行锁。"""
        ...

    async def claim_due(self, now: datetime, limit: int) -> list[Reminder]:
        """``status='active' AND next_fire_at <= now``，按 ``next_fire_at`` 排序，``FOR UPDATE SKIP LOCKED``。"""
        ...

    async def next_fire_at(self) -> datetime | None:
        """``SELECT min(next_fire_at) FROM reminders WHERE status = 'active'``。"""
        ...

    async def add_fire(self, fire: ReminderFire) -> ReminderFire | None:
        """插入触发记录；同一提醒同一计划时间的「计划触发」已存在时返回 None（唯一索引兜底）。"""
        ...

    async def get_fire(self, fire_id: FireId, *, for_update: bool = False) -> ReminderFire | None:
        """按 ID 取触发记录；不存在返回 None。"""
        ...

    async def latest_unacked_fire(
        self, reminder_id: ReminderId, since: datetime
    ) -> ReminderFire | None:
        """``since`` 之后最后一条还没处理的触发记录，加行锁。"""
        ...

    async def recent_fires(self, reminder_id: ReminderId, limit: int) -> list[ReminderFire]:
        """最近的触发记录（新的在前）。"""
        ...

    async def save_fire(self, fire: ReminderFire) -> None:
        """保存触发记录的修改。"""
        ...

    async def claim_stale_pending_fires(
        self, older_than: datetime, limit: int
    ) -> list[ReminderFire]:
        """``delivery_status='pending'`` 且 ``delivery_attempted_at`` 为空或早于 ``older_than``，
        ``FOR UPDATE SKIP LOCKED``。"""
        ...


class RecurrenceCalculator(Protocol):
    """按重复规则算时间（dateutil 不是标准库，放在端口后面）。"""

    async def validate(self, rule: str, anchor_at: datetime, timezone: str, now: datetime) -> None:
        """不合法时抛 ``InvalidRecurrenceError``（带给人看的原因）。"""
        ...

    async def first_due(
        self, rule: str, anchor_at: datetime, timezone: str, not_before: datetime
    ) -> datetime | None:
        """第一个不早于 ``not_before`` 的计划时间；没有返回 None。"""
        ...

    async def window(
        self, rule: str, anchor_at: datetime, timezone: str, due_at: datetime, now: datetime
    ) -> RecurrenceWindow:
        """``[due_at, now]`` 区间的最后一次、跳过的次数、now 之后的下一次。"""
        ...


@dataclass(frozen=True)
class NotificationAction:
    """通知按钮。"""

    action: str
    title: str


@dataclass(frozen=True)
class Notification:
    """reminders 要发的一条通知（不依赖 notifications 的类型）。"""

    title: str
    body: str
    url: str
    tag: str
    kind: str
    reminder_id: str | None
    fire_id: str | None
    actions: tuple[NotificationAction, ...]
    ttl_seconds: int
    urgency: Urgency


@dataclass(frozen=True)
class DeliveryReport:
    """发送结果：送达设备数、失败设备数、因失效被删除的订阅数。"""

    delivered: int
    failed: int
    removed: int


class Notifier(Protocol):
    """发送通知。"""

    async def notify(self, notification: Notification) -> DeliveryReport:
        """发送；推送服务的失败体现在返回值里。"""
        ...


class Clock(Protocol):
    """时钟。"""

    def now(self) -> datetime:
        """带时区的 UTC 时间。"""
        ...


class UserPreferences(Protocol):
    """用户偏好（由 settings 表的 ``user.timezone`` 提供）。"""

    async def timezone_name(self) -> str:
        """用户时区的 IANA 名称。"""
        ...


class EventLog(Protocol):
    """事件日志（与业务数据同一事务）。"""

    async def append(
        self,
        type: str,
        subject_type: str,
        subject_id: str,
        data: Mapping[str, object] | None = None,
    ) -> None:
        """追加一条事件。"""
        ...


class UnitOfWork(Protocol):
    """一次事务。"""

    @property
    def reminders(self) -> ReminderRepository:
        """提醒仓储。"""
        ...

    @property
    def events(self) -> EventLog:
        """事件日志。"""
        ...

    async def __aenter__(self) -> Self:
        """开始事务。"""
        ...

    async def __aexit__(self, *exc_info: object) -> None:
        """未提交的修改全部回滚。"""
        ...

    async def commit(self) -> None:
        """提交。"""
        ...


type UnitOfWorkFactory = Callable[[], UnitOfWork]

SUBJECT_TYPE = "reminder"
