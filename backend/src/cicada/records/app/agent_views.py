"""给 assistant 用的结果类型（records 与 assistant 共同遵守的导出契约）。

只用标准库类型。assistant 的适配器可以 import 这个模块；assistant 的 app 层只依赖自己的端口。
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RecordReminderView:
    """由记录创建的一条提醒（加工时自动创建，或用户采纳建议创建）及其当前状态。"""

    reminder_id: int
    title: str
    status: str | None
    """``active``、``fired``、``missed``、``done``、``cancelled``；reminders 不可用时为 None。"""
    fire_at: datetime
    """第一次提醒的时间（aware UTC）。"""
    next_fire_at: datetime | None
    """下一次要提醒的时间（aware UTC）；只有 ``active`` 时有值。"""
    rrule: str | None
    auto: bool
    """True：记录加工时自动创建；False：用户采纳建议创建。"""


@dataclass(frozen=True)
class RecordHitView:
    """检索命中的一条记录。"""

    record_id: int
    kind: str
    """``text``、``link``、``audio``、``image``、``file``。"""
    title: str | None
    snippet: str
    """命中片段，纯文本，不超过 300 字。"""
    created_at: datetime
    """记下的时间（aware UTC）。"""
    score: float
    reminders: tuple[RecordReminderView, ...] = ()
    """由这条记录创建的提醒。"""


@dataclass(frozen=True)
class RecordContentView:
    """一条记录的一段正文。"""

    record_id: int
    kind: str
    title: str | None
    text: str
    """从 ``offset`` 开始的正文片段。"""
    offset: int
    """按字符（码点）计。"""
    next_offset: int | None
    """还有下一段时给出。"""
    total_chars: int
    created_at: datetime
    source_url: str | None
    reminders: tuple[RecordReminderView, ...] = ()
    """由这条记录创建的提醒。"""
    note: str = ""
    """附言和用户后来补充的内容。"""


@dataclass(frozen=True)
class RecordRefView:
    """新建记录的引用。"""

    record_id: int
    kind: str
    title: str | None
