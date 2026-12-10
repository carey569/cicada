"""``create_reminder`` / ``update_reminder`` 的结果里列出每个提前提醒，已经过去的标出来。"""

from datetime import UTC, datetime

from cicada.assistant.app.ports import ReminderView
from cicada.assistant.app.tools.reminders import reminder_payload

NOW = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)


def test_payload_lists_notices_and_marks_passed() -> None:
    view = ReminderView(
        reminder_id="5",
        title="老婆生日",
        note=None,
        status="active",
        fire_at=datetime(2026, 12, 10, 0, 0, tzinfo=UTC),
        next_fire_at=datetime(2027, 1, 5, 0, 0, tzinfo=UTC),
        rrule="FREQ=YEARLY;RSCALE=CHINESE;BYMONTH=11;BYMONTHDAY=28",
        advance=("P30D", "P7D"),
        next_notice_at=datetime(2026, 12, 29, 0, 0, tzinfo=UTC),
        notices=(
            ("P30D", datetime(2026, 12, 6, 0, 0, tzinfo=UTC)),
            ("P7D", datetime(2026, 12, 29, 0, 0, tzinfo=UTC)),
        ),
    )
    payload = reminder_payload(view, "Asia/Shanghai", NOW)
    assert payload["advance"] == [
        {"lead": "P30D", "at": "2026-12-06 08:00 星期日", "passed": True},
        {"lead": "P7D", "at": "2026-12-29 08:00 星期二", "passed": False},
    ]
    assert payload["nextNoticeAt"] == "2026-12-29 08:00 星期二"
    assert payload["nextFireAt"] == "2027-01-05 08:00 星期二"


def test_payload_without_notices_lists_leads_only() -> None:
    view = ReminderView(
        reminder_id="6",
        title="交房租",
        note=None,
        status="done",
        fire_at=NOW,
        next_fire_at=None,
        rrule=None,
        advance=("P1D",),
    )
    assert reminder_payload(view, "Asia/Shanghai", NOW)["advance"] == [{"lead": "P1D"}]
