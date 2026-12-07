"""模块组装：导出、错误码、截止时间来源、构建顺序。"""

import pytest

from cicada.bootstrap import build_runtime
from cicada.notifications.module import build as build_notifications
from cicada.platform.config import Settings
from cicada.platform.modules import CLI_NOTIFY, MissingExportError, OpsNotifier
from cicada.reminders.app.cancel_reminders_for_record import CancelRemindersForRecord
from cicada.reminders.app.create_reminder import CreateReminder
from cicada.reminders.module import build as build_reminders


def test_modules_wire_together(settings: Settings) -> None:
    runtime = build_runtime(
        settings, process="worker", builders=[build_notifications, build_reminders]
    )
    exports = runtime.exports
    assert isinstance(exports.require("reminders", "create_reminder", object), CreateReminder)
    assert isinstance(
        exports.require("reminders", "cancel_reminders_for_record", object),
        CancelRemindersForRecord,
    )
    for name in (
        "update_reminder",
        "cancel_reminder",
        "list_reminders",
        "get_reminder",
        "complete_reminder",
        "snooze_reminder",
    ):
        assert exports.get("reminders", name) is not None
    [(_, notifier)] = exports.find(CLI_NOTIFY)
    assert isinstance(notifier, OpsNotifier)
    assert exports.get("notifications", "cli.rotate_vapid") is not None
    assert [s.name for s in runtime.deadline_sources()] == ["reminders"]
    codes = {info.code: info.status for info in runtime.errors.codes()}
    assert codes["REMINDER_NOT_FOUND"] == 404
    assert codes["REMINDER_IN_PAST"] == 400
    assert codes["REMINDER_INVALID_RRULE"] == 400
    assert codes["REMINDER_NOT_ACTIVE"] == 409
    assert codes["PUSH_SUBSCRIPTION_NOT_FOUND"] == 404
    assert codes["PUSH_NOT_CONFIGURED"] == 503
    paths = {route.path for router in runtime.routers() for route in router.routes}  # type: ignore[attr-defined]
    assert {
        "/reminders",
        "/reminders/{reminder_id}",
        "/reminders/{reminder_id}/complete",
        "/reminders/{reminder_id}/snooze",
        "/push-subscriptions",
        "/push-subscriptions/vapid-public-key",
        "/push-subscriptions/test",
        "/push-subscriptions/{subscription_id}",
    } <= paths


def test_reminders_needs_notifications_first(settings: Settings) -> None:
    with pytest.raises(MissingExportError):
        build_runtime(settings, process="api", builders=[build_reminders, build_notifications])
