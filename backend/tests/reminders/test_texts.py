"""重复规则的中文描述、推送标题与正文（详细设计 §4.10）。"""

from datetime import UTC, datetime, timedelta

import pytest

from cicada.reminders.domain.model import DeliveryStatus, FireKind, Reminder, ReminderFire
from cicada.reminders.domain.notice import describe_lateness, reminder_notice
from cicada.reminders.domain.recurrence_label import CUSTOM_LABEL, describe_recurrence

ANCHOR = datetime(2026, 12, 7, 1, 30, tzinfo=UTC)  # 北京时间周一 09:30


@pytest.mark.parametrize(
    ("rule", "label"),
    [
        (None, None),
        ("FREQ=DAILY", "每天 09:30"),
        ("FREQ=DAILY;INTERVAL=2", "每 2 天 09:30"),
        ("FREQ=WEEKLY", "每周一 09:30"),
        ("FREQ=WEEKLY;BYDAY=WE,MO", "每周一、三 09:30"),
        ("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "每 2 周的周五 09:30"),
        ("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", "每个工作日 09:30"),
        ("FREQ=WEEKLY;BYDAY=MO;BYHOUR=8;BYMINUTE=0", "每周一 08:00"),
        ("FREQ=MONTHLY;BYMONTHDAY=1", "每月 1 日 09:30"),
        ("FREQ=MONTHLY", "每月 7 日 09:30"),
        ("FREQ=YEARLY;BYMONTH=3;BYMONTHDAY=8", "每年 3 月 8 日 09:30"),
        ("FREQ=HOURLY", "每小时"),
        ("FREQ=MINUTELY;INTERVAL=30", "每 30 分钟"),
        ("FREQ=DAILY;COUNT=5", "每天 09:30"),
        ("FREQ=MONTHLY;BYDAY=1MO", CUSTOM_LABEL),
        ("FREQ=DAILY;BYHOUR=9,21", CUSTOM_LABEL),
        ("FREQ=YEARLY;BYWEEKNO=20", CUSTOM_LABEL),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=2", "每年农历十一月初二 09:30"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=1;BYHOUR=8", "每年农历正月初一 08:30"),
        (
            "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=4L;BYMONTHDAY=8;SKIP=OMIT",
            "每年农历闰四月初八 09:30",
        ),
        (
            "FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=8;BYMONTHDAY=15,21,30",
            "每年农历八月十五、廿一、三十 09:30",
        ),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=20", "每年农历腊月二十 09:30"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=-1", "每年除夕 09:30"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=12;BYMONTHDAY=-2", "每年农历腊月倒数第 2 天 09:30"),
        (
            "FREQ=YEARLY;INTERVAL=2;RSCALE=CHINESE;BYMONTH=1,7;BYMONTHDAY=15",
            "每 2 年农历正月、七月的十五 09:30",
        ),
        ("FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1,15", "每月农历初一、十五 09:30"),
        ("FREQ=MONTHLY;INTERVAL=3;RSCALE=CHINESE;BYMONTHDAY=10", "每 3 个月的农历初十 09:30"),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTHDAY=15", CUSTOM_LABEL),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=13;BYMONTHDAY=1", CUSTOM_LABEL),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=31", CUSTOM_LABEL),
        ("FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=1;BYMONTHDAY=X", CUSTOM_LABEL),
        ("FREQ=MONTHLY;RSCALE=CHINESE;BYMONTHDAY=1;BYDAY=MO", CUSTOM_LABEL),
        ("FREQ=WEEKLY;RSCALE=CHINESE;BYMONTHDAY=1", CUSTOM_LABEL),
        ("FREQ=YEARLY;RSCALE=HEBREW;BYMONTH=1;BYMONTHDAY=1", CUSTOM_LABEL),
    ],
)
def test_describe_recurrence(rule: str | None, label: str | None) -> None:
    assert describe_recurrence(rule, ANCHOR, "Asia/Shanghai") == label


@pytest.mark.parametrize(
    ("late", "text"),
    [
        (timedelta(minutes=1), None),
        (timedelta(minutes=2), None),
        (timedelta(minutes=5), "迟到 5 分钟"),
        (timedelta(minutes=60), "迟到 60 分钟"),
        (timedelta(hours=3), "迟到 3 小时 0 分钟"),
        (timedelta(hours=2, minutes=5, seconds=30), "迟到 2 小时 5 分钟"),
    ],
)
def test_describe_lateness(late: timedelta, text: str | None) -> None:
    assert describe_lateness(late) == text


def make(title: str, rrule: str | None, record: int | None) -> Reminder:
    reminder = Reminder.new(
        title=title,
        note=None,
        timezone="Asia/Shanghai",
        anchor_at=ANCHOR,
        rrule=rrule,
        first_due=ANCHOR,
        source="capture" if record else "manual",
        source_record_id=record,
        source_message_id=None,
        now=ANCHOR,
    )
    reminder.id = 45
    return reminder


def fire(late_seconds: int) -> ReminderFire:
    return ReminderFire(
        id=901,
        reminder_id=45,
        kind=FireKind.SCHEDULED,
        occurrence_at=ANCHOR,
        fired_at=ANCHOR + timedelta(seconds=late_seconds),
        late_seconds=late_seconds,
        skipped_count=0,
        delivery_status=DeliveryStatus.PENDING,
    )


def test_notice_on_time_from_record() -> None:
    notice = reminder_notice(make("给妈妈打电话", None, 123), fire(60))
    assert notice.title == "提醒：给妈妈打电话"
    assert notice.body == "09:30 · 来自记录 #123"


def test_notice_late_recurring() -> None:
    notice = reminder_notice(make("周会", "FREQ=WEEKLY;BYDAY=MO", None), fire(3 * 3600))
    assert notice.body == "09:30 · 迟到 3 小时 0 分钟 · 每周一 09:30"


def test_notice_title_is_truncated() -> None:
    notice = reminder_notice(make("很" * 100, None, None), fire(0))
    assert len(notice.title) == 60
    assert notice.title.endswith("…")
