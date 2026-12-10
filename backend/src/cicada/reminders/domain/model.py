"""reminders 领域模型：提醒的状态流转、推迟、到点触发与推进，触发记录。

状态（详细设计 §2.2）：``active`` 等待到点（含推迟中）；``fired`` 单次提醒已推送、等你处理；
``missed`` 单次提醒到点时已迟到超过 24 小时、没有推送；``done`` 已完成或重复系列自然结束；
``cancelled`` 已取消。重复提醒只会处于 ``active``、``done``、``cancelled``。

``next_fire_at`` 只由 ``Reminder._recompute`` 写入：``active`` 时为下一次要处理的时间（含提前提醒），
其它状态为空。

提前提醒（``advance``，2026-12-10 增加）：每一次计划时间之前再提醒几次，例如生日前 30 天、7 天。
``notice_at`` 是当前这一次（``due_at``）还没发的、最早的那次提前提醒；它不改变状态，
单次提醒发完提前提醒仍是 ``active``，等计划时间到了才 ``fired``。
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import (
    InvalidReminderError,
    ReminderInPastError,
    ReminderNotActiveError,
)

type ReminderId = int
type FireId = int
type ReminderSource = Literal["chat", "capture", "manual"]

REMINDER_SOURCES: tuple[ReminderSource, ...] = ("chat", "capture", "manual")

MISSED_AFTER = timedelta(hours=24)
"""迟到超过它就算错过，不推送。"""
LATE_NOTE_AFTER = timedelta(minutes=2)
"""迟到超过它，推送正文注明「迟到 x 分钟」。"""
PAST_TOLERANCE = timedelta(seconds=60)
"""单次提醒的时间早于现在不超过它时视为「现在」（容忍模型和时钟的误差）。"""
TITLE_MAX_LENGTH = 200
NOTE_MAX_LENGTH = 2000
SKIPPED_CAP = 10_000
"""停机很久时被跳过的次数最多记到这么多（近似值）。"""
ADVANCE_MAX_COUNT = 5
ADVANCE_MIN = timedelta(minutes=1)
ADVANCE_MAX = timedelta(days=366)


class ReminderStatus(StrEnum):
    """提醒状态。"""

    ACTIVE = "active"
    FIRED = "fired"
    MISSED = "missed"
    DONE = "done"
    CANCELLED = "cancelled"


class FireKind(StrEnum):
    """一次触发的类型：计划的那次、推迟的那次、错过、提前提醒。"""

    SCHEDULED = "scheduled"
    SNOOZED = "snoozed"
    MISSED = "missed"
    ADVANCE = "advance"


class DeliveryStatus(StrEnum):
    """触发记录的投递状态（``pending`` 兼作发件箱，崩溃后补投）。"""

    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"


class AckAction(StrEnum):
    """你对一次触发的处理。"""

    COMPLETE = "complete"
    SNOOZE = "snooze"


def require_aware(value: datetime, field: str) -> datetime:
    """要求带时区，返回 UTC 时间。

    Raises:
        InvalidReminderError: 没有时区。
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise InvalidReminderError(f"{field} 必须带时区")
    return value.astimezone(UTC)


def validate_timezone(name: str) -> str:
    """校验 IANA 时区名。

    Raises:
        InvalidReminderError: 时区名无效。
    """
    name = name.strip()
    if not name:
        raise InvalidReminderError("时区不能为空")
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as err:
        raise InvalidReminderError(f"无效的时区: {name}") from err
    return name


def normalize_title(title: str) -> str:
    """去首尾空白，长度 1–200。"""
    title = title.strip()
    if not title:
        raise InvalidReminderError("提醒标题不能为空")
    if len(title) > TITLE_MAX_LENGTH:
        raise InvalidReminderError(f"提醒标题不能超过 {TITLE_MAX_LENGTH} 字")
    return title


def normalize_note(note: str | None) -> str | None:
    """去首尾空白，空串视为没有备注，最长 2000 字。"""
    if note is None:
        return None
    note = note.strip()
    if len(note) > NOTE_MAX_LENGTH:
        raise InvalidReminderError(f"备注不能超过 {NOTE_MAX_LENGTH} 字")
    return note or None


def normalize_rrule(rule: str | None) -> str | None:
    """规范化 RRULE 文本：去空白、转大写、去掉可选的 ``RRULE:`` 前缀；空串视为不重复。"""
    if rule is None:
        return None
    rule = rule.strip().upper()
    if rule.startswith("RRULE:"):
        rule = rule[len("RRULE:") :].strip()
    return rule or None


def normalize_advance(values: Iterable[timedelta]) -> tuple[timedelta, ...]:
    """提前量：去重，从大到小排（最早的那次在前）；每个 1 分钟到 366 天、整分钟，最多 5 个。

    Raises:
        InvalidReminderError: 超出范围、不是整分钟或超过 5 个。
    """
    result: list[timedelta] = []
    for value in values:
        if not ADVANCE_MIN <= value <= ADVANCE_MAX:
            raise InvalidReminderError("提前量要在 1 分钟到 366 天之间")
        if value.total_seconds() % 60:
            raise InvalidReminderError("提前量要是整分钟")
        if value not in result:
            result.append(value)
    if len(result) > ADVANCE_MAX_COUNT:
        raise InvalidReminderError(f"提前提醒最多 {ADVANCE_MAX_COUNT} 个")
    return tuple(sorted(result, reverse=True))


def is_lunar_rule(rule: str | None) -> bool:
    """规则里有 ``RSCALE``（农历）。"""
    if rule is None:
        return False
    return any(chunk.partition("=")[0].strip().upper() == "RSCALE" for chunk in rule.split(";"))


def lunar_anchor(anchor_at: datetime, rule: str | None, timezone: str, now: datetime) -> datetime:
    """农历规则的日期由规则算出，``anchor_at`` 只用来定钟点和下限。

    调用方（模型）自己换算的农历日期常常不准；算晚了会把今年那次跳过。所以 ``anchor_at`` 晚于现在时，
    挪到今天的同一个钟点；其它情况原样返回。
    """
    if not is_lunar_rule(rule) or anchor_at <= now:
        return anchor_at
    zone = ZoneInfo(timezone)
    local = anchor_at.astimezone(zone)
    today = now.astimezone(zone).date()
    return datetime.combine(today, local.timetz().replace(tzinfo=None), tzinfo=zone).astimezone(UTC)


def _check_not_past(fire_at: datetime, now: datetime) -> None:
    if fire_at < now - PAST_TOLERANCE:
        raise ReminderInPastError("提醒时间已经过了")


@dataclass(frozen=True)
class RecurrenceWindow:
    """重复提醒到点时，应用层用 ``RecurrenceCalculator`` 算出、交给领域对象的区间信息。

    Attributes:
        latest_due: ``[due_at, now]`` 区间里最晚的一次计划时间（含 ``due_at`` 本身）。
        skipped: 区间里比 ``latest_due`` 更早、被跳过的次数。
        next_after_now: 严格晚于 now 的下一次；None 表示系列结束。
    """

    latest_due: datetime | None
    skipped: int
    next_after_now: datetime | None


@dataclass(frozen=True)
class FireOutcome:
    """一次 ``fire`` 的结果。

    Attributes:
        kind: 计划的那次 / 推迟的那次 / 错过。
        occurrence_at: 这一次对应的计划时间（推迟的那次为被推迟的那次计划时间）。
        late: 实际处理时间比应该响的时间晚了多久。
        skipped: 停机期间被跳过、不再补发的更早的次数。
        deliver: 是否推送（错过时为 False）。
        lead: 提前提醒提前了多久（``kind`` 为 ADVANCE 时）；其它为 None。
    """

    kind: FireKind
    occurrence_at: datetime
    late: timedelta
    skipped: int
    deliver: bool
    lead: timedelta | None = None

    @property
    def late_seconds(self) -> int:
        """迟到秒数（不小于 0）。"""
        return max(int(self.late.total_seconds()), 0)

    def as_event_data(self, fire_id: FireId | None) -> dict[str, object]:
        """``reminders.reminder.fired`` / ``.missed`` 事件的 data。"""
        data: dict[str, object] = {
            "fireId": None if fire_id is None else str(fire_id),
            "occurrenceAt": self.occurrence_at.isoformat(),
            "skipped": min(self.skipped, SKIPPED_CAP),
        }
        if self.deliver:
            data["kind"] = self.kind.value
            data["lateSeconds"] = self.late_seconds
        if self.lead is not None:
            data["kind"] = self.kind.value
            data["leadSeconds"] = int(self.lead.total_seconds())
        return data


@dataclass
class Reminder:
    """一条提醒（单次或重复）。"""

    id: ReminderId | None
    title: str
    note: str | None
    status: ReminderStatus
    timezone: str
    anchor_at: datetime
    rrule: str | None
    due_at: datetime | None
    snooze_until: datetime | None
    snoozed_occurrence_at: datetime | None
    next_fire_at: datetime | None
    source: ReminderSource
    source_record_id: int | None
    source_message_id: int | None
    fire_count: int = 0
    snooze_count: int = 0
    last_fired_at: datetime | None = None
    completed_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    advance: tuple[timedelta, ...] = ()
    notice_at: datetime | None = None

    # ------------------------------------------------------------------ 构造

    @classmethod
    def new(
        cls,
        *,
        title: str,
        note: str | None,
        timezone: str,
        anchor_at: datetime,
        rrule: str | None,
        first_due: datetime | None,
        source: ReminderSource,
        source_record_id: int | None,
        source_message_id: int | None,
        now: datetime,
        advance: Iterable[timedelta] = (),
    ) -> "Reminder":
        """新建提醒。

        Args:
            first_due: 重复提醒传第一个不早于 now 的计划时间；单次提醒忽略（取 ``anchor_at``）。
            advance: 提前量（如 30 天、7 天）；已经过去的提前提醒不再发。

        Raises:
            InvalidReminderError: 标题、备注、时区、来源不合法，时间没带时区。
            ReminderInPastError: 单次提醒早于现在 60 秒以上；重复规则没有未来的次数。
        """
        if source not in REMINDER_SOURCES:
            raise InvalidReminderError(f"未知的提醒来源: {source}")
        anchor_at = require_aware(anchor_at, "fireAt")
        now = require_aware(now, "now")
        rrule = normalize_rrule(rrule)
        due = cls._first_due(anchor_at, rrule, first_due, now)
        reminder = cls(
            id=None,
            title=normalize_title(title),
            note=normalize_note(note),
            status=ReminderStatus.ACTIVE,
            timezone=validate_timezone(timezone),
            anchor_at=anchor_at,
            rrule=rrule,
            due_at=due,
            snooze_until=None,
            snoozed_occurrence_at=None,
            next_fire_at=None,
            source=source,
            source_record_id=source_record_id,
            source_message_id=source_message_id,
            created_at=now,
            updated_at=now,
            advance=normalize_advance(advance),
        )
        reminder.notice_at = reminder._next_notice(due, now)
        reminder._recompute()
        return reminder

    @staticmethod
    def _first_due(
        anchor_at: datetime, rrule: str | None, first_due: datetime | None, now: datetime
    ) -> datetime:
        if rrule is None:
            _check_not_past(anchor_at, now)
            return anchor_at
        if first_due is None:
            raise ReminderInPastError("重复规则已经没有未来的提醒时间")
        return require_aware(first_due, "first_due")

    # ------------------------------------------------------------------ 查询

    @property
    def recurring(self) -> bool:
        """是否是重复提醒。"""
        return self.rrule is not None

    @property
    def is_open(self) -> bool:
        """还没完成、没取消（含已推送待处理、错过）。"""
        return self.status in (ReminderStatus.ACTIVE, ReminderStatus.FIRED, ReminderStatus.MISSED)

    @property
    def next_reminder_at(self) -> datetime | None:
        """下一次正式提醒的时间（含推迟，不含提前提醒），给人看的「下次」；不在 active 时为空。"""
        if self.status is not ReminderStatus.ACTIVE:
            return None
        if not self.recurring and self.snooze_until is not None:
            # 单次提醒的 due_at 那次已经响过，推迟中只等推迟时间。
            return self.snooze_until
        candidates = [t for t in (self.due_at, self.snooze_until) if t is not None]
        return min(candidates) if candidates else None

    @property
    def snoozed(self) -> bool:
        """是否在推迟中。"""
        return self.snooze_until is not None

    def is_snooze_due(self, now: datetime) -> bool:
        """推迟的那一次是否到点，且早于（或等于）下一次计划时间。"""
        if self.snooze_until is None or self.snooze_until > now:
            return False
        return self.due_at is None or self.snooze_until <= self.due_at

    @property
    def can_snooze_without_fire(self) -> bool:
        """单次提醒在已推送 / 错过 / 推迟中时，没有触发记录也能推迟。"""
        if self.recurring:
            return False
        return self.status in (ReminderStatus.FIRED, ReminderStatus.MISSED) or (
            self.status is ReminderStatus.ACTIVE and self.snoozed
        )

    # ------------------------------------------------------------------ 到点

    def fire(self, now: datetime, window: RecurrenceWindow | None) -> FireOutcome:
        """到点处理（详细设计 §2.4）。

        Args:
            now: 当前时间。
            window: 重复提醒的计划那次到点时必须提供；单次提醒、推迟那次到点时传 None。

        Raises:
            ReminderNotActiveError: 不在 ``active`` 状态或还没到点。
        """
        if self.status is not ReminderStatus.ACTIVE or self.next_fire_at is None:
            raise ReminderNotActiveError("提醒不在等待触发的状态")
        if self.next_fire_at > now:
            raise ReminderNotActiveError("提醒还没到点")
        if self.is_notice_due(now):
            outcome = self._fire_notice(now)
        elif not self.recurring:
            outcome = self._fire_single(now)
        elif self.is_snooze_due(now):
            outcome = self._fire_snoozed_occurrence(now)
        else:
            if window is None:
                raise ValueError("重复提醒的计划那次到点需要 RecurrenceWindow")
            outcome = self._fire_scheduled_occurrence(now, window)
        self.updated_at = now
        self._recompute()
        return outcome

    def is_notice_due(self, now: datetime) -> bool:
        """提前提醒到点，且是最早要处理的那件事。

        正式那次也到了时不发（没发的提前提醒不再补）；推迟的那次更早时先处理推迟。
        """
        if self.notice_at is None or self.notice_at > now:
            return False
        if self.due_at is not None and self.due_at <= now:
            return False
        return self.snooze_until is None or self.notice_at <= self.snooze_until

    def _fire_notice(self, now: datetime) -> FireOutcome:
        """发提前提醒：停机错过了好几次时只发最近的一次；不改状态，算出下一次提前提醒。"""
        due, first = self.due_at, self.notice_at
        if due is None or first is None:  # pragma: no cover  调用前已检查
            raise ValueError("没有待发的提前提醒")
        passed = [t for t in self._notice_times(due) if first <= t <= now]
        latest = passed[-1] if passed else first
        late = max(now - latest, timedelta(0))
        self.notice_at = self._next_notice(due, now)
        return FireOutcome(
            FireKind.ADVANCE,
            due,
            late,
            max(len(passed) - 1, 0),
            late <= MISSED_AFTER,
            lead=due - latest,
        )

    def _notice_times(self, occurrence: datetime) -> list[datetime]:
        """某一次计划时间的全部提前提醒时间（从早到晚）。"""
        return [occurrence - lead for lead in self.advance]

    def _next_notice(self, occurrence: datetime | None, after: datetime) -> datetime | None:
        """``occurrence`` 的提前提醒里，晚于 ``after`` 的最早一次。"""
        if occurrence is None:
            return None
        return next((t for t in self._notice_times(occurrence) if t > after), None)

    def _fire_single(self, now: datetime) -> FireOutcome:
        if self.snooze_until is not None:
            kind, planned = FireKind.SNOOZED, self.snooze_until
            occurrence = self.snoozed_occurrence_at or self.snooze_until
        else:
            if self.due_at is None:  # pragma: no cover  单次提醒一定有 due_at
                raise ValueError("单次提醒缺少 due_at")
            kind, planned, occurrence = FireKind.SCHEDULED, self.due_at, self.due_at
        late = max(now - planned, timedelta(0))
        deliver = late <= MISSED_AFTER
        self._clear_snooze()
        if deliver:
            self.status = ReminderStatus.FIRED
            self._mark_fired(now)
        else:
            self.status = ReminderStatus.MISSED
        return FireOutcome(kind if deliver else FireKind.MISSED, occurrence, late, 0, deliver)

    def _fire_snoozed_occurrence(self, now: datetime) -> FireOutcome:
        planned = self.snooze_until
        if planned is None:  # pragma: no cover  调用前已检查
            raise ValueError("没有推迟")
        occurrence = self.snoozed_occurrence_at or planned
        late = max(now - planned, timedelta(0))
        deliver = late <= MISSED_AFTER
        self._clear_snooze()  # due_at 不变
        if deliver:
            self._mark_fired(now)
        return FireOutcome(
            FireKind.SNOOZED if deliver else FireKind.MISSED, occurrence, late, 0, deliver
        )

    def _fire_scheduled_occurrence(self, now: datetime, window: RecurrenceWindow) -> FireOutcome:
        latest = window.latest_due or self.due_at
        if latest is None:  # pragma: no cover  active 的重复提醒一定有 due_at
            raise ValueError("重复提醒缺少 due_at")
        if window.next_after_now is not None and window.next_after_now <= now:
            raise ValueError("next_after_now 必须晚于 now")
        late = max(now - latest, timedelta(0))
        deliver = late <= MISSED_AFTER
        # 新的一次已经到了：还没到点的旧推迟作废，以新的一次为准。
        self._clear_snooze()
        if deliver:
            self._mark_fired(now)
        self.due_at = window.next_after_now
        self.notice_at = self._next_notice(self.due_at, now)
        if self.due_at is None:
            self.status = ReminderStatus.DONE  # 系列自然结束（UNTIL / COUNT 用完）
            self.completed_at = now
        return FireOutcome(
            FireKind.SCHEDULED if deliver else FireKind.MISSED,
            latest,
            late,
            window.skipped,
            deliver,
        )

    def _mark_fired(self, now: datetime) -> None:
        self.fire_count += 1
        self.last_fired_at = now

    # ------------------------------------------------------------------ 你的操作

    def snooze(self, until: datetime, now: datetime, occurrence_at: datetime) -> None:
        """推迟（详细设计 §2.3）。

        Args:
            until: 推迟到的时间，必须晚于 now。
            now: 当前时间。
            occurrence_at: 被推迟的是哪一次（那次触发的计划时间）。

        Raises:
            ReminderNotActiveError: 已完成 / 已取消；单次提醒还没到点。
            InvalidReminderError: 推迟时间不晚于现在。
        """
        until = require_aware(until, "until")
        if self.status in (ReminderStatus.DONE, ReminderStatus.CANCELLED):
            raise ReminderNotActiveError("提醒已经完成或取消，不能推迟")
        if not self.recurring and not self.can_snooze_without_fire:
            raise ReminderNotActiveError("还没到点的提醒请直接修改时间")
        if until <= now:
            raise InvalidReminderError("推迟时间必须晚于现在")
        self.snooze_until = until
        self.snoozed_occurrence_at = require_aware(occurrence_at, "occurrence_at")
        self.snooze_count += 1
        if not self.recurring:
            self.status = ReminderStatus.ACTIVE
        self.updated_at = now
        self._recompute()

    def complete(self, now: datetime) -> bool:
        """完成单次提醒（还没到点也可以：提前做完了）。

        Returns:
            是否有变化；已经完成的再完成一次返回 False。

        Raises:
            ReminderNotActiveError: 已取消。
            ValueError: 重复提醒（用 ``complete_occurrence``）。
        """
        if self.recurring:
            raise ValueError("重复提醒用 complete_occurrence 完成某一次")
        if self.status is ReminderStatus.DONE:
            return False
        if self.status is ReminderStatus.CANCELLED:
            raise ReminderNotActiveError("提醒已取消")
        self.status = ReminderStatus.DONE
        self.completed_at = now
        self._clear_snooze()
        self.updated_at = now
        self._recompute()
        return True

    def complete_occurrence(self, occurrence_at: datetime, now: datetime) -> None:
        """完成重复提醒的某一次：不改状态；如果推迟的正是这一次，清空推迟。

        Raises:
            ReminderNotActiveError: 已取消。
        """
        if self.status is ReminderStatus.CANCELLED:
            raise ReminderNotActiveError("提醒已取消")
        if self.snoozed_occurrence_at is not None and self.snoozed_occurrence_at == occurrence_at:
            self._clear_snooze()
            self._recompute()
        self.updated_at = now

    def cancel(self, now: datetime) -> bool:
        """取消（重复提醒结束整个系列）。

        Returns:
            是否有变化；已取消的再取消返回 False。

        Raises:
            ReminderNotActiveError: 已完成。
        """
        if self.status is ReminderStatus.CANCELLED:
            return False
        if self.status is ReminderStatus.DONE:
            raise ReminderNotActiveError("提醒已经完成，不能取消")
        self.status = ReminderStatus.CANCELLED
        self.cancelled_at = now
        self._clear_snooze()
        self.updated_at = now
        self._recompute()
        return True

    def reschedule(
        self,
        *,
        anchor_at: datetime,
        rrule: str | None,
        timezone: str,
        first_due: datetime | None,
        now: datetime,
    ) -> None:
        """修改时间或重复规则：清空推迟，回到 ``active``。

        Args:
            first_due: 重复提醒传第一个不早于 now 的计划时间；单次提醒忽略。

        Raises:
            ReminderNotActiveError: 已完成 / 已取消。
            ReminderInPastError: 单次提醒早于现在 60 秒以上；重复规则没有未来的次数。
            InvalidReminderError: 时区无效、时间没带时区。
        """
        if self.status in (ReminderStatus.DONE, ReminderStatus.CANCELLED):
            raise ReminderNotActiveError("已完成或已取消的提醒不能修改时间")
        anchor_at = require_aware(anchor_at, "fireAt")
        rrule = normalize_rrule(rrule)
        due = self._first_due(anchor_at, rrule, first_due, now)
        self.timezone = validate_timezone(timezone)
        self.anchor_at = anchor_at
        self.rrule = rrule
        self.due_at = due
        self._clear_snooze()
        self.status = ReminderStatus.ACTIVE
        self.notice_at = self._next_notice(due, now)
        self.updated_at = now
        self._recompute()

    def set_advance(self, advance: Iterable[timedelta], now: datetime) -> None:
        """改提前量（已取消的不能改）；当前这一次已经过去的提前提醒不再补发。"""
        self._require_not_cancelled()
        self.advance = normalize_advance(advance)
        pending = self.status is ReminderStatus.ACTIVE and (self.recurring or not self.snoozed)
        self.notice_at = self._next_notice(self.due_at, now) if pending else None
        self.updated_at = now
        self._recompute()

    def rename(self, title: str, now: datetime) -> None:
        """改标题（已取消的不能改）。"""
        self._require_not_cancelled()
        self.title = normalize_title(title)
        self.updated_at = now

    def set_note(self, note: str | None, now: datetime) -> None:
        """改备注；None 或空串表示清空。"""
        self._require_not_cancelled()
        self.note = normalize_note(note)
        self.updated_at = now

    def set_display_timezone(self, timezone: str, now: datetime) -> None:
        """单次提醒只改显示时区（绝对时间不变）。"""
        self._require_not_cancelled()
        self.timezone = validate_timezone(timezone)
        self.updated_at = now

    def _require_not_cancelled(self) -> None:
        if self.status is ReminderStatus.CANCELLED:
            raise ReminderNotActiveError("提醒已取消，不能修改")

    # ------------------------------------------------------------------ 内部

    def _clear_snooze(self) -> None:
        self.snooze_until = None
        self.snoozed_occurrence_at = None

    def _recompute(self) -> None:
        """根据 status、due_at、snooze_until、notice_at 重新算 next_fire_at；唯一写它的地方。"""
        if self.status is not ReminderStatus.ACTIVE:
            self.next_fire_at = None
            self.notice_at = None
            return
        main = self.next_reminder_at
        if main is None:
            raise ValueError("active 的提醒必须有 due_at 或 snooze_until")
        self.next_fire_at = main if self.notice_at is None else min(main, self.notice_at)


@dataclass
class ReminderFire:
    """一次触发（``reminder_fires`` 的一行）：推送、推迟的那次、错过，以及你的处理。"""

    id: FireId | None
    reminder_id: ReminderId
    kind: FireKind
    occurrence_at: datetime
    fired_at: datetime
    late_seconds: int
    skipped_count: int
    delivery_status: DeliveryStatus
    delivery_attempted_at: datetime | None = None
    delivered: int = 0
    failed: int = 0
    ack_action: AckAction | None = None
    acked_at: datetime | None = None
    lead_seconds: int = 0
    """提前提醒提前了多少秒；其它触发为 0。"""

    @classmethod
    def from_outcome(
        cls, reminder_id: ReminderId, outcome: FireOutcome, now: datetime
    ) -> "ReminderFire":
        """由 ``FireOutcome`` 生成触发记录：要推送的先记为 ``pending``（发件箱），错过的记为 ``skipped``。"""
        return cls(
            id=None,
            reminder_id=reminder_id,
            kind=outcome.kind,
            occurrence_at=outcome.occurrence_at,
            fired_at=now,
            late_seconds=outcome.late_seconds,
            skipped_count=min(outcome.skipped, SKIPPED_CAP),
            delivery_status=DeliveryStatus.PENDING if outcome.deliver else DeliveryStatus.SKIPPED,
            # 正在投递：标上尝试时间，别的 worker 2 分钟内不会补投它。
            delivery_attempted_at=now if outcome.deliver else None,
            lead_seconds=0 if outcome.lead is None else int(outcome.lead.total_seconds()),
        )

    def is_stale(self, now: datetime) -> bool:
        """触发已超过 24 小时，不再补投。"""
        return self.fired_at < now - MISSED_AFTER

    def start_attempt(self, now: datetime) -> None:
        """补投前标记尝试时间。"""
        self.delivery_attempted_at = now

    def record_delivery(self, delivered: int, failed: int) -> None:
        """写回投递结果：至少送达一台设备为 ``sent``，否则 ``failed``。"""
        self.delivered = delivered
        self.failed = failed
        self.delivery_status = DeliveryStatus.SENT if delivered > 0 else DeliveryStatus.FAILED

    def give_up(self) -> None:
        """放弃投递（超过 24 小时，或提醒已经取消 / 完成）。"""
        self.delivery_status = DeliveryStatus.FAILED

    def acknowledge(self, action: AckAction, now: datetime) -> bool:
        """记下你对这一次的处理。

        Returns:
            是否有变化；同一个动作再做一次返回 False（通知按钮点两次时幂等）。

        Raises:
            ReminderNotActiveError: 这一次已经完成，不能再推迟。
        """
        if self.ack_action is action:
            return False
        if self.ack_action is AckAction.COMPLETE and action is AckAction.SNOOZE:
            raise ReminderNotActiveError("这一次提醒已经完成，不能再推迟")
        self.ack_action = action
        self.acked_at = now
        return True
